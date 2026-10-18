import contextlib
import hashlib
import io
import json
from pathlib import Path
import shutil
import subprocess
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from snaparchive.app import config, main, run_account
from snaparchive.metadata import sidecar_path
from snaparchive.archive import Archive
from snaparchive.http import DownloadError, HTTPClient
from snaparchive.quality import upgrade_photo, upgrade_saved_photos
from test_quality import saved_photos
from test_snaparchive import Response, html, props, snap


class PhotoUpgradeTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name)
        self.archive=Archive(self.root);self.item=saved_photos().items[0]
        self.archive.discover([self.item]);self.source=self.root/'media'/'photo.jpg';self.source.parent.mkdir()
        self.source.write_bytes(b'original photo bytes');self.original_hash=hashlib.sha256(self.source.read_bytes()).hexdigest()
        self.archive.complete(self.item,self.source,self.source.stat().st_size,self.original_hash)
        Path(str(self.source)+'.json').write_text('original sidecar')

    def tearDown(self):
        self.archive.close();self.temp.cleanup()

    def upgraded(self, score=.98, error=None):
        def inspect(path,*args):
            return {'path':path.name,'bytes':path.stat().st_size,'sha256':hashlib.sha256(path.read_bytes()).hexdigest(),'width':720,'height':1280}
        def measure(client,url,stem):
            if error:raise error
            p=stem.with_suffix('.jpg');p.write_bytes(b'larger photo bytes')
            return {'path':p.name,'bytes':p.stat().st_size,'sha256':hashlib.sha256(p.read_bytes()).hexdigest(),'width':1242,'height':2208}
        return contextlib.ExitStack(),inspect,measure

    def perform(self, score=.98, error=None, batch=False, retry=False):
        stack,inspect,measure=self.upgraded(error=error)
        with stack:
            stack.enter_context(patch('snaparchive.quality.inspect_photo',side_effect=inspect))
            stack.enter_context(patch('snaparchive.quality.measure',side_effect=measure))
            stack.enter_context(patch('snaparchive.quality.similarity',return_value=score))
            stack.enter_context(patch('snaparchive.quality.shutil.which',return_value='/test/bin'))
            stack.enter_context(contextlib.redirect_stdout(io.StringIO()))
            return upgrade_saved_photos(self.archive,None,[self.item],3,retry) if batch else upgrade_photo(self.archive,None,self.item)

    def test_success_preserves_original_sidecar_identity_count_and_hash_audit(self):
        before=dict(self.archive.row(self.item.key));result=self.perform()
        self.assertEqual(result['status'],'upgraded');after=self.archive.row(self.item.key)
        self.assertEqual((after['key'],after['identity']),(before['key'],before['identity']))
        self.assertEqual(self.archive.db.execute('SELECT count(*) FROM media').fetchone()[0],1)
        self.assertEqual(self.source.read_bytes(),b'original photo bytes')
        self.assertEqual(Path(str(self.source)+'.json').read_text(),'original sidecar')
        self.assertNotEqual(after['path'],before['path']);self.assertTrue(self.archive.valid(self.item.key,True))
        self.assertEqual(self.archive.audit_originals(),{'originals_checked':1,'invalid_originals':[]})

    def test_repeat_does_not_download_or_change_identity(self):
        self.perform();row=dict(self.archive.row(self.item.key))
        with patch('snaparchive.quality.measure',side_effect=AssertionError('must not download')):
            self.assertEqual(upgrade_photo(self.archive,None,self.item)['status'],'already_upgraded')
        self.assertEqual(dict(self.archive.row(self.item.key)),row)

    def test_failed_download_preserves_original_completion(self):
        row=dict(self.archive.row(self.item.key))
        result=self.perform(error=DownloadError('Network failure'),batch=True)
        self.assertEqual(result['failed'],1);self.assertEqual(dict(self.archive.row(self.item.key)),row)
        self.assertTrue(self.archive.valid(self.item.key,True));self.assertFalse(list((self.root/'quality-staging').glob('*')))

    def test_rejected_similarity_and_unavailable_do_not_promote(self):
        self.assertEqual(self.perform(score=.3)['status'],'review_required')
        for code in (404,410):
            self.assertEqual(self.perform(error=DownloadError(f'HTTP {code} from cf-st.sc-cdn.net'))['status'],'unavailable')
        self.assertEqual(self.archive.row(self.item.key)['path'],'media/photo.jpg')
        self.assertEqual(self.archive.db.execute('SELECT count(*) FROM photo_upgrades').fetchone()[0],0)

    def test_pending_commit_recovers_after_restart(self):
        with patch.object(self.archive,'promote_photo_upgrade',side_effect=RuntimeError('simulated stop')):
            with self.assertRaises(RuntimeError):self.perform()
        self.assertEqual(self.archive.latest_photo_upgrade(self.item.key)['status'],'pending')
        self.assertEqual(self.archive.row(self.item.key)['path'],'media/photo.jpg')
        self.archive.close();self.archive=Archive(self.root)
        self.assertEqual(self.archive.latest_photo_upgrade(self.item.key)['status'],'completed')
        self.assertTrue(self.archive.valid(self.item.key,True));self.assertTrue(self.source.is_file())

    def test_pending_with_missing_candidate_keeps_original(self):
        with patch.object(self.archive,'promote_photo_upgrade',side_effect=RuntimeError('stop')):
            with self.assertRaises(RuntimeError):self.perform()
        journal=self.archive.latest_photo_upgrade(self.item.key);(self.root/journal['target_path']).unlink()
        self.archive.close();self.archive=Archive(self.root)
        self.assertEqual(self.archive.latest_photo_upgrade(self.item.key)['status'],'not_committed')
        self.assertEqual(self.archive.row(self.item.key)['path'],'media/photo.jpg');self.assertTrue(self.archive.valid(self.item.key,True))

    def test_database_commit_failure_rolls_back_active_path_and_recovers(self):
        self.archive.db.executescript("""CREATE TRIGGER reject_photo_commit BEFORE UPDATE OF status ON photo_upgrades
            WHEN NEW.status='completed' BEGIN SELECT RAISE(ABORT,'simulated commit failure'); END;""")
        with self.assertRaises(sqlite3.IntegrityError):self.perform()
        self.assertEqual(self.archive.row(self.item.key)['path'],'media/photo.jpg')
        self.assertEqual(self.archive.latest_photo_upgrade(self.item.key)['status'],'pending')
        self.archive.db.execute('DROP TRIGGER reject_photo_commit');self.archive.db.commit()
        self.archive.close();self.archive=Archive(self.root)
        self.assertEqual(self.archive.latest_photo_upgrade(self.item.key)['status'],'completed')
        self.assertTrue(self.archive.valid(self.item.key,True))

    def test_pending_invalid_sidecar_does_not_promote(self):
        with patch.object(self.archive,'promote_photo_upgrade',side_effect=RuntimeError('stop')):
            with self.assertRaises(RuntimeError):self.perform()
        journal=self.archive.latest_photo_upgrade(self.item.key)
        sidecar_path(self.root,self.root/journal['target_path']).write_text('[]')
        self.archive.close();self.archive=Archive(self.root)
        self.assertEqual(self.archive.latest_photo_upgrade(self.item.key)['status'],'not_committed')
        self.assertEqual(self.archive.row(self.item.key)['path'],'media/photo.jpg');self.assertTrue(self.archive.valid(self.item.key,True))

    def test_corrupted_completed_candidate_restores_original_on_reopen(self):
        self.perform();row=self.archive.row(self.item.key);p=self.root/row['path'];p.write_bytes(b'x'*row['bytes'])
        self.archive.close();self.archive=Archive(self.root)
        self.assertEqual(self.archive.row(self.item.key)['path'],'media/photo.jpg')
        self.assertTrue(self.archive.valid(self.item.key,True))
        self.assertEqual(self.archive.latest_photo_upgrade(self.item.key)['status'],'restored_original')
        self.assertEqual(self.archive.photo_recovery[0]['status'],'restored_original')

    def test_corrupted_original_is_reported_without_damaging_good_upgrade(self):
        self.perform();self.source.write_bytes(b'x'*self.source.stat().st_size)
        self.assertTrue(self.archive.valid(self.item.key,True))
        self.assertEqual(len(self.archive.audit_originals()['invalid_originals']),1)

    def test_unavailable_cooldown_advances_and_explicit_retry_overrides(self):
        a=self.perform(error=DownloadError('HTTP 404 from cf-st.sc-cdn.net'),batch=True)
        self.assertEqual(a['unavailable'],1)
        a=self.perform(batch=True);self.assertEqual((a['cooldown'],a['attempted']),(1,0))
        a=self.perform(batch=True,retry=True);self.assertEqual(a['upgraded'],1)

    def test_monitor_budget_is_optional_and_uses_upgrade_results(self):
        r=saved_photos();r.items=[self.item]
        with contextlib.redirect_stdout(io.StringIO()),patch('snaparchive.quality.upgrade_saved_photos') as upgraded:
            a=run_account(self.archive,None,'tester',['SavedStories'],snapshot_result=r)
            upgraded.assert_not_called();self.assertNotIn('photo_upgrades',a)
            upgraded.return_value={'upgraded':1,'failed':0,'original_invalid':0}
            a=run_account(self.archive,None,'tester',['SavedStories'],snapshot_result=r,photo_upgrade_budget=3)
            self.assertEqual(a['photo_upgrades']['upgraded'],1);self.assertEqual(a['skipped'],1)

    def test_config_budget_validation_and_default(self):
        p=self.root/'config.json';p.write_text('{}');self.assertEqual(config(p)['photo_upgrades_per_check'],0)
        for value in [-1,26,True,'3']:
            p.write_text(json.dumps({'photo_upgrades_per_check':value}))
            with self.assertRaises(ValueError):config(p)

    @unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'),'FFmpeg required')
    def test_real_cli_upgrade_and_repeat_with_blank_snap_id(self):
        images=[]
        for name,size in [('small','64x96'),('large','128x192')]:
            f=self.root/(name+'.jpg')
            subprocess.run(['ffmpeg','-v','error','-f','lavfi','-i','color=c=blue:s='+size,'-frames:v','1','-threads','1',str(f)],check=True,timeout=30)
            images.append(f.read_bytes())
        self.source.write_bytes(images[0]);self.archive.complete(self.item,self.source,len(images[0]),hashlib.sha256(images[0]).hexdigest())
        cfg=self.root/'config.json';cfg.write_text(json.dumps({'archive_dir':str(self.root),'request_delay_seconds':[0,0],'retries':1}))
        self.archive.close()
        p=props();p['story']=None;p['curatedHighlights']=[{'snapList':[snap('',self.item.url)]}]
        with patch('snaparchive.app.HTTPClient.text',return_value=html(p)),patch('snaparchive.http.urlopen',return_value=Response(images[1])) as download,contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(main(['--config',str(cfg),'upgrade-photos','tester','--limit','1']),0)
            self.assertEqual(main(['--config',str(cfg),'upgrade-photos','tester','--limit','1']),0)
            self.assertEqual(download.call_count,1)
        self.archive=Archive(self.root)
        self.assertTrue(self.archive.valid(self.item.key,True));self.assertEqual(self.source.read_bytes(),images[0])


if __name__=='__main__':unittest.main()
