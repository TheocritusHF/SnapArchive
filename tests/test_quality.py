import contextlib
import copy
import hashlib
import io
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from snaparchive.app import main
from snaparchive.extract import extract
from snaparchive.http import DownloadError, HTTPClient
from snaparchive.quality import photo_candidate, quality_trial, similarity
from test_snaparchive import props, snap, Response, html


def saved_photos():
    p=props();p['story']=None
    p['curatedHighlights']=[{'highlightId':{'value':'album-a'},'snapList':[
        snap('', 'https://cf-st.sc-cdn.net/d/photo_a.400.IRZXSOY?mo=original'),
        snap('second','https://cf-st.sc-cdn.net/d/photo_b.400.IRZXSOY')]},
        {'highlightId':{'value':'album-b'},'snapList':[
        snap('third','https://cf-st.sc-cdn.net/d/photo_c.400.IRZXSOY')]}]
    return extract(p,'tester')


class QualityTests(unittest.TestCase):
    def test_variant_keeps_source_identity_and_excludes_other_media(self):
        item=saved_photos().items[0];before=item.to_dict()
        self.assertEqual(photo_candidate(item),'https://cf-st.sc-cdn.net/d/photo_a.1023.IRZXSOY')
        self.assertEqual(before,item.to_dict())
        for key,value in [('media_type',1),('category','Spotlight'),('overlay_url','https://cf-st.sc-cdn.net/overlay')]:
            changed=copy.copy(item);setattr(changed,key,value);self.assertIsNone(photo_candidate(changed))
        for url in ['https://cf-st.sc-cdn.net/d/other.1023.IRZXSOY',
                    'https://www.snapchat.com/d/other.400.IRZXSOY',
                    'https://cf-st.sc-cdn.net/d/other.400.IRZXSOY/extra']:
            changed=copy.copy(item);changed.url=url;self.assertIsNone(photo_candidate(changed))

    def run_trial(self, root, score=.98, candidate_error=None, limit=1):
        count=0
        def measured(client,url,stem):
            nonlocal count
            count+=1
            if '.1023.' in url and candidate_error:raise candidate_error
            large='.1023.' in url
            return {'path':stem.name+'.jpg','bytes':200 if large else 100,
                    'sha256':('b' if large else 'a')*64,'width':1242 if large else 720,'height':2208 if large else 1280}
        with patch('snaparchive.quality.shutil.which',return_value='/test/bin'), \
             patch('snaparchive.quality.measure',side_effect=measured), \
             patch('snaparchive.quality.similarity',return_value=score),contextlib.redirect_stdout(io.StringIO()):
            return quality_trial(None,saved_photos(),root,limit)

    def test_report_is_isolated_and_existing_files_and_database_preserved(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);original=root/'media'/'old.jpg';original.parent.mkdir();original.write_bytes(b'original')
            db=root/'archive.sqlite3';db.write_bytes(b'existing state')
            old={f:hashlib.sha256(f.read_bytes()).hexdigest() for f in [original,db]}
            r=self.run_trial(root,limit=2)
            self.assertEqual(r['higher_resolution_candidates'],2)
            self.assertEqual([v['collection'] for v in r['results']],['album-a','album-b'])
            self.assertEqual(r['results'][0]['key'],saved_photos().items[0].key)
            self.assertEqual(old,{f:hashlib.sha256(f.read_bytes()).hexdigest() for f in old})
            self.assertTrue((Path(r['output'])/'report.json').is_file())
            self.assertFalse(r['archived_media_modified']);self.assertFalse(r['database_modified'])

    def test_larger_but_different_content_requires_review(self):
        with tempfile.TemporaryDirectory() as d:
            r=self.run_trial(d,score=.5)
            self.assertEqual(r['higher_resolution_candidates'],0)
            self.assertEqual(r['results'][0]['status'],'review_required')

    def test_expected_404_is_unavailable_and_network_failure_is_failed(self):
        with tempfile.TemporaryDirectory() as d:
            r=self.run_trial(d,candidate_error=DownloadError('HTTP 404 from cf-st.sc-cdn.net'))
            self.assertEqual((r['unavailable'],r['failed']),(1,0))
            r=self.run_trial(d,candidate_error=DownloadError('Network failure'))
            self.assertEqual((r['unavailable'],r['failed']),(0,1))

    def test_limit_and_dependencies_fail_before_output(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)/'new'
            for limit in [0,26]:
                with self.assertRaises(ValueError):quality_trial(None,saved_photos(),root,limit)
            with patch('snaparchive.quality.shutil.which',return_value=None),self.assertRaises(DownloadError):
                quality_trial(None,saved_photos(),root)
            self.assertFalse(root.exists())

    @unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'),'Requires FFmpeg and ffprobe')
    def test_letterboxed_jpegs_compare_consistently_across_scale_range_defaults(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            candidate=root/'candidate.jpg';published=root/'published.jpg'
            subprocess.run(['ffmpeg','-v','error','-f','lavfi','-i',
                            'color=c=black:s=320x568,drawbox=x=0:y=200:w=320:h=168:color=blue:t=fill,drawgrid=w=40:h=40:t=2:c=white',
                            '-frames:v','1','-q:v','2','-threads','1',str(candidate)],check=True,timeout=30)
            subprocess.run(['ffmpeg','-v','error','-i',str(candidate),'-vf','scale=160:284:flags=lanczos',
                            '-frames:v','1','-q:v','2','-threads','1',str(published)],check=True,timeout=30)
            actual_run=subprocess.run
            # Reproduce a scaler that retains full range unless requested
            # otherwise. Compare using real FFmpeg, rather than a mocked SSIM.
            def retaining_full_range(command, **kwargs):
                command=list(command)
                graph_index=command.index('-filter_complex')+1
                graph=command[graph_index]
                if 'out_range=' not in graph:
                    graph=graph.replace(':flags=lanczos,',':flags=lanczos:out_range=pc,')
                command[graph_index]=graph
                return actual_run(command,**kwargs)
            a={'path':published.name,'width':160,'height':284}
            b={'path':candidate.name,'width':320,'height':568}
            for run in (actual_run,retaining_full_range):
                with self.subTest(scaler=run.__name__),patch('snaparchive.quality.subprocess.run',side_effect=run):
                    self.assertGreaterEqual(similarity(root,a,b),.95)

    @unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'),'Requires FFmpeg and ffprobe')
    def test_normalized_comparison_still_rejects_different_content(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            for name,size,color in [('published','160x284','blue'),('candidate','320x568','red')]:
                subprocess.run(['ffmpeg','-v','error','-f','lavfi','-i','color=c='+color+':s='+size,
                                '-frames:v','1','-threads','1',str(root/(name+'.jpg'))],check=True,timeout=30)
            self.assertLess(similarity(root,{'path':'published.jpg','width':160,'height':284},
                                       {'path':'candidate.jpg','width':320,'height':568}),.95)

    @unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'),'Requires FFmpeg and ffprobe')
    def test_real_photo_probe_and_similarity_through_cli(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);images=[]
            for name,size in [('published','64x96'),('candidate','128x192')]:
                f=root/(name+'.jpg')
                subprocess.run(['ffmpeg','-v','error','-f','lavfi','-i','color=c=blue:s='+size,
                                '-frames:v','1','-threads','1',str(f)],check=True,timeout=30)
                images.append(f.read_bytes())
            cfg=root/'config.json';cfg.write_text(json.dumps({'archive_dir':'data','request_delay_seconds':[0,0],'retries':1}))
            p=props();p['story']=None;p['curatedHighlights']=[{'snapList':[snap('', 'https://cf-st.sc-cdn.net/d/one.400.IRZXSOY')]}]
            with patch('snaparchive.app.HTTPClient.text',return_value=html(p)), \
                 patch('snaparchive.http.urlopen',side_effect=[Response(images[0]),Response(images[1])]), \
                 contextlib.redirect_stdout(io.StringIO()):
                code=main(['--config',str(cfg),'quality-test','tester','--limit','1'])
            self.assertEqual(code,0)
            self.assertFalse((root/'data'/'archive.sqlite3').exists())
            self.assertFalse((root/'data'/'media').exists())
            report=json.loads(next((root/'data'/'quality-tests').rglob('report.json')).read_text())
            self.assertEqual(report['higher_resolution_candidates'],1)
            self.assertEqual(report['results'][0]['candidate']['width'],128)


if __name__=='__main__':unittest.main()
