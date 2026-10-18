import base64
import contextlib
import copy
import hashlib
import io
import json
from pathlib import Path
import sqlite3
import tempfile
import threading
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

from snaparchive.app import config, flush_notifications, run_account, safe_error
from snaparchive.archive import Archive, writer_lock
from snaparchive.extract import ExtractionError, extract, media_identity, page_props, username
from snaparchive.http import DownloadError, HTTPClient, atomic_json, validate_url

PNG = base64.b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jZ1kAAAAASUVORK5CYII=')


def snap(sid='snap-one',url='https://cf-st.sc-cdn.net/d/one?token=first'):
    return {'snapId':{'value':sid},'snapMediaType':0,'timestampInSec':{'value':'1700000000'},
            'snapUrls':{'mediaUrl':url,'overlayUrl':None}}


def props():
    return {'userProfile':{'$case':'publicProfileInfo','publicProfileInfo':{'username':'tester','title':'Test','relatedAccountsInfo':[{'username':'other'}]}},
            'story':{'snapList':[snap()]},'curatedHighlights':[], 'spotlightHighlights':[],
            'curatedHighlightsCursor':'','spotlightHighlightsCursor':''}


def html(data):
    return '<script type="application/json" data-x="yes" id="__NEXT_DATA__">'+json.dumps({'props':{'pageProps':data}})+'</script>'


class Response(io.BytesIO):
    def __init__(self,data=PNG,length=None):
        super().__init__(data)
        self.url='https://cf-st.sc-cdn.net/d/one'
        self.headers={'Content-Length':str(len(data) if length is None else length)}
        self.status=200


class ExtractTests(unittest.TestCase):
    def test_profile_link_and_case(self):
        self.assertEqual(username('https://www.snapchat.com/@Tester/?locale=en'),'tester')
        self.assertEqual(username('@Tester'),'tester')

    def test_non_snapchat_and_traversal_rejected(self):
        for value in ['https://evil.example/add/tester','../foo','https://www.snapchat.com/@tester/spotlight/id','https://www.snapchat.com.evil.example/@tester']:
            with self.assertRaises(ExtractionError):username(value)

    def test_next_data_attribute_order(self):
        self.assertEqual(page_props(html(props())),props())

    def test_challenge_is_failure(self):
        with self.assertRaises(ExtractionError):page_props('<html>Sign in</html>')

    def test_null_story_is_valid_empty(self):
        p=props();p['story']=None
        self.assertEqual(extract(p,'tester').items,[])

    def test_missing_schema_is_failure(self):
        p=props()
        for k in ['story','curatedHighlights','spotlightHighlights']:p.pop(k)
        with self.assertRaises(ExtractionError):extract(p,'tester')

    def test_returned_username_mismatch(self):
        with self.assertRaises(ExtractionError):extract(props(),'someone')

    def test_three_surfaces_and_unrelated_content_excluded(self):
        p=props();p['curatedHighlights']=[{'highlightId':{'value':'album-1'},'snapList':[snap('saved')]}]
        p['spotlightHighlights']=[{'snapList':[snap('spot')]}]
        p['recommendations']={'snapList':[snap('unrelated')]}
        p['lenses']=[{'snapList':[snap('lens')]}]
        result=extract(p,'tester')
        self.assertEqual([i.category for i in result.items],['Stories','SavedStories','Spotlight'])
        self.assertNotIn('relatedAccountsInfo',result.profile)
        self.assertEqual(result.counts['saved_collections'],1)

    def test_blank_id_uses_stable_path_not_expiring_query(self):
        a=snap('', 'https://cf-st.sc-cdn.net/d/same.400.IRZXSOY?token=1')
        b=snap('', 'https://cf-st.sc-cdn.net/d/same.400.IRZXSOY?token=2')
        c=snap('', 'https://cf-st.sc-cdn.net/d/other.400.IRZXSOY?token=2')
        self.assertEqual(media_identity(a),media_identity(b))
        self.assertNotEqual(media_identity(a),media_identity(c))

    def test_cursor_reported_as_unverified_coverage(self):
        p=props();p['spotlightHighlightsCursor']='opaque-cursor'
        result=extract(p,'tester')
        self.assertTrue(result.summary()['has_more']['Spotlight'])
        self.assertIn('pagination is not implemented',result.warnings[0])

    def test_category_filter(self):
        self.assertEqual(extract(props(),'tester',['Spotlight']).items,[])

    def test_unavailable_spotlight_slots_reported(self):
        p=props();p['spotlightHighlights']=[{'storyId':None,'snapList':[]}]
        result=extract(p,'tester')
        self.assertEqual(result.counts['unavailable_spotlight_entries'],1)
        self.assertIn('no downloadable media',result.warnings[0])

    def test_spotlight_metadata_matched_by_id_not_position(self):
        p=props();p['spotlightHighlights']=[{'snapList':[snap('wanted')]}]
        p['spotlightStoryMetadata']=[{'oneLinkParams':{'deepLinkUrl':'https://www.snapchat.com/spotlight/unrelated'},'description':'wrong'},
                                    {'oneLinkParams':{'deepLinkUrl':'https://www.snapchat.com/spotlight/wanted'},'description':'correct'}]
        result=extract(p,'tester')
        self.assertEqual(result.items[1].metadata['spotlight']['description'],'correct')


class ArchiveTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name)
        self.archive=Archive(self.root);self.item=extract(props(),'tester').items[0]

    def tearDown(self):
        self.archive.close();self.temp.cleanup()

    def client(self,data=None):
        client=HTTPClient(delay=(0,0),retries=1)
        client.text=lambda _:html(props() if data is None else data)
        return client

    def run_cycle(self,client=None,**kwargs):
        with contextlib.redirect_stdout(io.StringIO()), patch('snaparchive.http.urlopen',side_effect=lambda *a,**k:Response()):
            return run_account(self.archive,client or self.client(),'tester',['Stories','SavedStories','Spotlight'],**kwargs)

    def test_download_then_restart_skips_completed(self):
        first=self.run_cycle();self.assertEqual(first['downloaded'],1)
        self.archive.close();self.archive=Archive(self.root)
        second=self.run_cycle();self.assertEqual(second['downloaded'],0);self.assertEqual(second['skipped'],1)
        self.assertTrue(self.archive.valid(self.item.key,True))
        self.assertEqual(len(list(self.root.rglob('*.png'))),1)

    def test_failed_transfer_is_retryable_not_completed(self):
        client=self.client();client.download=lambda *_:(_ for _ in ()).throw(DownloadError('HTTP 403'))
        first=self.run_cycle(client);self.assertEqual(first['failed'],1)
        self.assertEqual(self.archive.row(self.item.key)['status'],'failed')
        self.assertEqual(self.run_cycle()['downloaded'],1)

    def test_missing_file_redownloaded(self):
        self.run_cycle();row=self.archive.row(self.item.key);(self.root/row['path']).unlink()
        self.assertEqual(self.run_cycle()['downloaded'],1)

    def test_truncated_file_redownloaded(self):
        self.run_cycle();row=self.archive.row(self.item.key);(self.root/row['path']).write_bytes(PNG[:10])
        self.assertEqual(self.run_cycle()['downloaded'],1)

    def test_same_size_corruption_detected_by_audit(self):
        self.run_cycle();row=self.archive.row(self.item.key);(self.root/row['path']).write_bytes(b'x'*len(PNG))
        self.assertFalse(self.archive.valid(self.item.key,True))

    def test_expiring_url_refreshed_but_completion_preserved(self):
        self.run_cycle();p=props();p['story']['snapList'][0]['snapUrls']['mediaUrl']='https://cf-st.sc-cdn.net/d/one?token=second'
        result=self.run_cycle(self.client(p));self.assertEqual(result['skipped'],1)
        self.assertIn('token=second',self.archive.row(self.item.key)['metadata'])

    def test_duplicate_story_highlight_one_file_two_placements(self):
        p=props();p['curatedHighlights']=[{'highlightId':{'value':'collection'},'snapList':[snap()]}]
        result=self.run_cycle(self.client(p));self.assertEqual(result['downloaded'],1)
        self.assertEqual(self.archive.db.execute('SELECT count(*) FROM placements').fetchone()[0],2)
        self.assertIn('/Stories/',self.archive.row(self.item.key)['path'])

    def test_limit_leaves_other_items_pending(self):
        p=props();p['story']['snapList'].append(snap('two','https://cf-st.sc-cdn.net/d/two'))
        result=self.run_cycle(self.client(p),limit=1)
        self.assertEqual(result['deferred'],1)
        self.assertEqual(self.archive.db.execute("SELECT count(*) FROM media WHERE status='pending'").fetchone()[0],1)

    def test_notifications_only_on_successful_save_and_failure_delivery_retained(self):
        self.run_cycle(webhook_enabled=True)
        self.run_cycle(webhook_enabled=True)
        self.assertEqual(self.archive.status()['pending_notifications'],1)
        hook='https://discord.com/api/webhooks/1/secret'
        with patch('snaparchive.app.urlopen',side_effect=URLError('offline')),contextlib.redirect_stdout(io.StringIO()):
            flush_notifications(self.archive,hook)
        self.assertEqual(self.archive.status()['pending_notifications'],1)
        with patch('snaparchive.app.urlopen',side_effect=lambda *a,**k:Response()):flush_notifications(self.archive,hook)
        self.assertEqual(self.archive.status()['pending_notifications'],0)

    def test_writer_lock_and_release(self):
        path=self.root/'lock'
        with writer_lock(path):
            with self.assertRaises(RuntimeError):
                with writer_lock(path):pass
        with writer_lock(path):pass

    def test_read_only_status_while_writer_active(self):
        self.run_cycle()
        with writer_lock(self.root/'writer.lock'):
            reader=Archive(self.root,read_only=True)
            try:
                self.assertEqual(reader.status()['media'][0]['count'],1)
                with self.assertRaises(sqlite3.OperationalError):reader.db.execute('DELETE FROM media')
            finally:reader.close()

    def test_restart_marks_running_check_interrupted(self):
        self.archive.start_run('tester');self.archive.recover_runs()
        self.assertEqual(self.archive.status()['recent_runs'][0]['status'],'interrupted')

    def test_interruption_is_not_completion(self):
        client=self.client();client.download=lambda *_:(_ for _ in ()).throw(InterruptedError('stop'))
        with self.assertRaises(InterruptedError):self.run_cycle(client)
        self.assertEqual(self.archive.row(self.item.key)['status'],'pending')
        self.assertEqual(self.archive.status()['recent_runs'][0]['status'],'interrupted')


class HTTPTests(unittest.TestCase):
    def test_html_and_truncation_not_committed(self):
        with tempfile.TemporaryDirectory() as d:
            for data,length in [(b'<html>login</html>',None),(PNG,len(PNG)+1),(b'',None)]:
                with patch('snaparchive.http.urlopen',side_effect=lambda *a,**k:Response(data,length)):
                    with self.assertRaises(DownloadError):HTTPClient(delay=(0,0),retries=1).download('https://cf-st.sc-cdn.net/d/one',Path(d)/'out')
                self.assertFalse(list(Path(d).iterdir()))

    def test_rate_limit_retry_after_respected(self):
        error=HTTPError('https://cf-st.sc-cdn.net/d/one',429,'rate limit',{'Retry-After':'31'},None)
        client=HTTPClient(delay=(0,0),retries=2);client.sleep=lambda n:waits.append(n);waits=[]
        with patch('snaparchive.http.urlopen',side_effect=[error,Response(b'ok')]):self.assertEqual(client.text('https://cf-st.sc-cdn.net/d/one'),'ok')
        self.assertIn(31,waits)

    def test_unapproved_hosts_and_schemes_rejected(self):
        for url in ['http://cf-st.sc-cdn.net/d/a','https://localhost/a','https://sc-cdn.net.evil.example/a','https://user:pass@cf-st.sc-cdn.net/d/a']:
            with self.assertRaises(DownloadError):validate_url(url)

    def test_secret_redaction(self):
        self.assertNotIn('SECRET',safe_error(ValueError('failed https://discord.com/api/webhooks/SECRET')))

    def test_config_relative_root_and_validation(self):
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/'config.json';atomic_json(path,{'usernames':['Tester','tester']})
            cfg=config(path);self.assertEqual(cfg['usernames'],['tester']);self.assertEqual(cfg['archive_dir'],Path(d)/'data')
            atomic_json(path,{'retries':0})
            with self.assertRaises(ValueError):config(path)


from urllib.error import URLError

if __name__=='__main__':unittest.main()
