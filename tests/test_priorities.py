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
from types import SimpleNamespace
from unittest.mock import patch
from urllib.request import Request
from urllib.error import HTTPError

from snaparchive.app import main, run_account, DEFAULTS
from snaparchive.archive import Archive
from snaparchive.extract import extract, ExtractionError
from snaparchive.http import HTTPClient, InvalidMediaError, LocalStorageError, PublicProfileAccessDenied, TransientTransferError, SafeRedirect
from snaparchive.health import evaluate, RuntimeState
from snaparchive.maintenance import backup, verify_backup, inspect
from snaparchive.scheduler import FairScheduler
from snaparchive.diagnostics import record
from test_snaparchive import props, snap, Response, PNG


def fixture(user,stories=0,saved=0):
    value=props()
    value['userProfile']['publicProfileInfo']['username']=user
    value['story']={'snapList':[snap(user+'-story-'+str(n)) for n in range(stories)]} if stories else None
    value['curatedHighlights']=[{'highlightId':{'value':'album'},'snapList':[snap(user+'-saved-'+str(n)) for n in range(saved)]}] if saved else []
    return extract(value,user)


class CorrectnessTests(unittest.TestCase):
    def test_nested_schema_changes_are_explicit_failures(self):
        variants=[]
        for field,value in [('userProfile',[]),('story',[]),('curatedHighlights',{}),('spotlightHighlights',['bad'])]:
            changed=props();changed[field]=value;variants.append(changed)
        changed=props();changed['userProfile']['publicProfileInfo']=[];variants.append(changed)
        changed=props();changed['story']['snapList']={};variants.append(changed)
        changed=props();changed['story']['snapList'][0]['snapUrls']=[];variants.append(changed)
        changed=props();changed['userProfile']['publicProfileInfo'].pop('username');variants.append(changed)
        for value in variants:
            with self.subTest(value=value),self.assertRaises(ExtractionError):extract(value,'tester')

    def test_unexpected_account_shape_does_not_stop_following_account(self):
        with tempfile.TemporaryDirectory() as folder:
            archive=Archive(folder)
            try:
                with patch('snaparchive.app.snapshot',side_effect=[AttributeError('private value'),fixture('other')]),contextlib.redirect_stdout(io.StringIO()):
                    first=run_account(archive,None,'tester',DEFAULTS['categories'])
                    second=run_account(archive,None,'other',DEFAULTS['categories'])
                self.assertEqual((first['status'],second['status']),('failed','checked'))
                self.assertNotIn('private value',first['error'])
            finally:archive.close()

    def test_truncated_then_valid_retries_and_publishes_only_complete_bytes(self):
        with tempfile.TemporaryDirectory() as folder:
            with patch('snaparchive.http.urlopen',side_effect=[Response(PNG,length=999),Response(PNG)]) as request,patch.object(HTTPClient,'sleep'):
                path,size,digest=HTTPClient((0,0),4).download('https://cf-st.sc-cdn.net/d/a',Path(folder)/'photo')
            self.assertEqual(request.call_count,2)
            self.assertEqual(path.read_bytes(),PNG)
            self.assertFalse(list(Path(folder).glob('*.part')))

    def test_repeated_truncation_respects_budget_without_publishing(self):
        with tempfile.TemporaryDirectory() as folder:
            with patch('snaparchive.http.urlopen',side_effect=lambda *a,**k:Response(PNG,length=999)) as request,patch.object(HTTPClient,'sleep'):
                with self.assertRaises(TransientTransferError) as error:
                    HTTPClient((0,0),3).download('https://cf-st.sc-cdn.net/d/a',Path(folder)/'photo')
            self.assertEqual((request.call_count,error.exception.attempts),(3,3))
            self.assertEqual(list(Path(folder).iterdir()),[])

    def test_invalid_html_does_not_use_retry_budget(self):
        with tempfile.TemporaryDirectory() as folder:
            with patch('snaparchive.http.urlopen',side_effect=lambda *a,**k:Response(b'<html>challenge</html>')) as request:
                with self.assertRaises(InvalidMediaError):HTTPClient((0,0),4).download('https://cf-st.sc-cdn.net/d/a',Path(folder)/'photo')
            self.assertEqual(request.call_count,1)

    def test_local_write_failure_is_not_retried_as_network_error(self):
        with tempfile.TemporaryDirectory() as folder:
            with patch('snaparchive.http.urlopen',side_effect=lambda *a,**k:Response(PNG)) as request,patch('snaparchive.http.private_open',side_effect=PermissionError('private path')):
                with self.assertRaises(LocalStorageError):HTTPClient((0,0),4).download('https://cf-st.sc-cdn.net/d/a',Path(folder)/'photo')
            self.assertEqual(request.call_count,1)

    def test_forbidden_redirect_is_rejected_before_followup_request(self):
        request=Request('https://www.snapchat.com/@tester')
        with patch('urllib.request.HTTPRedirectHandler.redirect_request') as follow:
            with self.assertRaises(InvalidMediaError):SafeRedirect().redirect_request(request,None,302,'',{},'http://127.0.0.1/private')
        follow.assert_not_called()

    def test_shutdown_before_first_request_sends_nothing(self):
        stopped=threading.Event();stopped.set()
        with patch('snaparchive.http.urlopen') as request:
            with self.assertRaises(InterruptedError):HTTPClient((0,0),4,stop=stopped).text('https://www.snapchat.com/@tester')
        request.assert_not_called()

    def test_retry_after_is_honored_without_earlier_retry(self):
        error=HTTPError('https://www.snapchat.com/@tester',429,'rate limited',{'Retry-After':'600'},None)
        with patch('snaparchive.http.urlopen',side_effect=[error,Response(b'valid page')]),patch.object(HTTPClient,'sleep') as wait:
            self.assertEqual(HTTPClient((0,0),2).text('https://www.snapchat.com/@tester'),'valid page')
        self.assertIn(600,[call.args[0] for call in wait.call_args_list])

    def test_profile_denial_has_no_fallback_request_and_honors_longer_pause(self):
        url='https://www.snapchat.com/@tester'
        denial=HTTPError(url,403,'Forbidden',{'Retry-After':'7200'},None)
        with patch('snaparchive.http.urlopen',side_effect=denial) as request:
            with self.assertRaises(PublicProfileAccessDenied) as result:
                HTTPClient((0,0),4).text(url)
        self.assertEqual(request.call_count,1)
        self.assertTrue(request.call_args.args[0].get_header('User-agent').startswith('SnapArchive/'))
        self.assertEqual(result.exception.retry_after,7200)

    def test_probe_does_not_check_further_profiles_after_host_denial(self):
        with tempfile.TemporaryDirectory() as folder:
            config=Path(folder)/'config.json'
            config.write_text('{}')
            with patch('snaparchive.app.snapshot',side_effect=PublicProfileAccessDenied()) as discover:
                with contextlib.redirect_stdout(io.StringIO()):
                    self.assertEqual(main(['--config',str(config),'probe','alpha','zulu']),1)
            self.assertEqual(discover.call_count,1)
            self.assertFalse((Path(folder)/'data').exists())


class SequentialPauseTests(unittest.TestCase):
    def setUp(self):
        folder=tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.config=Path(folder.name)/'config.json'
        self.root=self.config.parent/'data'
        self.config.write_text(json.dumps({'usernames':['alpha','zulu']}))
        self.clock=1000
        clock=SimpleNamespace(time=lambda:self.clock,monotonic=lambda:self.clock)
        for target,replacement in [('snaparchive.app.time',clock),('snaparchive.scheduler.time',clock)]:
            mock=patch(target,replacement)
            mock.start()
            self.addCleanup(mock.stop)
        env=patch.dict('os.environ',{'SNAPARCHIVE_DISCORD_WEBHOOK':'','SNAPARCHIVE_API_TOKEN':''})
        env.start()
        self.addCleanup(env.stop)

    def cli(self,command):
        out=io.StringIO()
        with contextlib.redirect_stdout(out),patch('snaparchive.app.signal.signal'):
            code=main(['--config',str(self.config),command])
        return code,[json.loads(line) for line in out.getvalue().splitlines() if line.startswith('{')]

    def test_once_halts_on_denial_and_new_process_honors_pause_until_expiry(self):
        with patch('snaparchive.app.snapshot',side_effect=PublicProfileAccessDenied(7200)) as discover:
            code,lines=self.cli('once')
        self.assertEqual(code,1)
        self.assertEqual([call.args[1] for call in discover.call_args_list],['alpha'])
        self.assertEqual(lines[0]['discovery']['paused_until'],8200)
        self.assertEqual(lines[-1]['status'],'access_paused')

        self.clock=8199
        with patch('snaparchive.app.snapshot') as discover:
            code,lines=self.cli('once')
        discover.assert_not_called()
        self.assertEqual((code,lines[-1]['discovery']['paused_until']),(1,8200))
        with contextlib.closing(sqlite3.connect(self.root/'archive.sqlite3')) as db:
            self.assertEqual(db.execute('SELECT username,status FROM runs').fetchall(),[('alpha','failed')])

        self.clock=8200
        with patch('snaparchive.app.snapshot',side_effect=lambda _,user,categories:fixture(user)) as discover:
            code,lines=self.cli('once')
        self.assertEqual(code,0)
        self.assertEqual([call.args[1] for call in discover.call_args_list],['alpha','zulu'])
        self.assertEqual([line['status'] for line in lines],['checked','checked'])

    def test_legacy_webhook_waits_through_retry_and_keeps_notification_flushing_separate(self):
        stop=threading.Event()
        events=SimpleNamespace(Event=lambda:next(event_iter))
        event_iter=iter((stop,threading.Event()))
        history=[]
        def discover(_,user,categories):
            history.append((self.clock,user))
            if len(history)==1:
                raise PublicProfileAccessDenied(3700)
            if user=='zulu':
                stop.set()
            return fixture(user)
        def wait(delay):
            self.clock+=delay
            return stop.is_set()
        with patch.dict('os.environ',{'SNAPARCHIVE_DISCORD_WEBHOOK':'synthetic'}), \
                patch('snaparchive.app.threading',events),patch.object(stop,'wait',side_effect=wait), \
                patch('snaparchive.app.snapshot',side_effect=discover),patch('snaparchive.app.flush_notifications') as flush, \
                patch('snaparchive.health.RuntimeState') as state:
            code,lines=self.cli('watch')
        self.assertEqual(code,0)
        self.assertEqual(history,[(1000,'alpha'),(4700,'alpha'),(4700,'zulu')])
        self.assertTrue(any(line.get('status')=='access_paused' for line in lines))
        self.assertTrue(any(call.args==('access_paused',) and call.kwargs['next_due']==4700
                            for call in state.return_value.update.call_args_list))
        self.assertEqual({call.args[1] for call in flush.call_args_list},{'synthetic'})
        self.assertGreater(flush.call_count,2)


class WorkerTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name)
        self.archive=Archive(self.root)
        self.cfg={**DEFAULTS,'archive_dir':self.root,'usernames':['alpha','zulu'],'request_delay_seconds':[0,0]}
        self.scheduler=FairScheduler(self.archive,HTTPClient((0,0),1),self.cfg)
        self.trace=[]
        def discover(client,user,categories):
            self.trace.append(('discover',user))
            return fixture(user,stories=1 if user=='zulu' else 0,saved=20 if user=='alpha' else 0)
        def download(client,item,root):
            self.trace.append(('download',item.username))
            path=root/'media'/item.username/(item.key+'.png');path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(PNG)
            return path,len(PNG),hashlib.sha256(PNG).hexdigest()
        self.patches=[patch('snaparchive.app.snapshot',discover),patch('snaparchive.app.download_item',download),contextlib.redirect_stdout(io.StringIO())]
        for item in self.patches:item.__enter__()

    def tearDown(self):
        for item in reversed(self.patches):item.__exit__(None,None,None)
        self.archive.close();self.temp.cleanup()

    def test_all_due_accounts_discovered_before_backfill_and_live_story_first(self):
        for _ in range(3):self.scheduler.step()
        self.assertEqual(self.trace,[('discover','alpha'),('discover','zulu'),('download','zulu')])
        self.assertEqual(self.scheduler.queue('alpha')['archive'],20)

    def test_new_due_discovery_preempts_remaining_backfill(self):
        for _ in range(4):self.scheduler.step()
        self.archive.db.execute("UPDATE worker_accounts SET next_due=0 WHERE username='zulu'");self.archive.db.commit()
        self.scheduler.step()
        self.assertEqual(self.trace[-1],('discover','zulu'))

    def test_queue_and_due_times_survive_archive_restart(self):
        for _ in range(4):self.scheduler.step()
        before=self.scheduler.queue()
        self.archive.close();self.archive=Archive(self.root)
        self.scheduler=FairScheduler(self.archive,HTTPClient((0,0),1),self.cfg)
        self.assertEqual(before,self.scheduler.queue())
        self.assertFalse(self.scheduler.due())
        self.scheduler.step()
        self.assertEqual(self.scheduler.queue()['archive'],before['archive']-1)

    def test_removed_watch_keeps_data_but_stops_new_requests(self):
        self.scheduler.step();self.scheduler.step()
        self.cfg['usernames']=['zulu']
        for _ in range(3):self.scheduler.step()
        self.assertFalse(any(t==('download','alpha') for t in self.trace))
        self.assertEqual(self.scheduler.queue('alpha')['archive'],20)

    def test_schema_failure_does_not_prevent_other_discovery(self):
        original=self.scheduler.refresh
        with patch('snaparchive.app.snapshot',side_effect=[ExtractionError('Schema changed at story: expected object'),fixture('zulu')]):
            self.scheduler.step();self.scheduler.step()
        rows=self.archive.db.execute('SELECT username,status FROM runs ORDER BY id').fetchall()
        self.assertEqual([(r[0],r[1]) for r in rows],[('alpha','failed'),('zulu','checked')])

    def test_profile_denial_preserves_queued_work_and_pauses_across_restart(self):
        self.scheduler.step()  # Discover alpha's backfill without taking it off the queue.
        before=self.scheduler.queue()
        with patch('snaparchive.app.snapshot',side_effect=PublicProfileAccessDenied()) as discover:
            self.assertTrue(self.scheduler.step())
            self.assertEqual(discover.call_args.args[1],'zulu')
            self.archive.close();self.archive=Archive(self.root)
            self.scheduler=FairScheduler(self.archive,HTTPClient((0,0),1),self.cfg)
            self.assertFalse(self.scheduler.step())
            self.assertEqual(discover.call_count,1)
            self.assertEqual(self.scheduler.queue(),before)
            self.assertFalse(any(action=='download' for action,_ in self.trace))
        with self.archive.db:
            self.archive.db.execute('UPDATE worker_access_pauses SET resume_at=0')
            self.archive.db.execute("UPDATE worker_accounts SET next_due=0 WHERE username='zulu'")
        self.assertTrue(self.scheduler.step())
        self.assertEqual(self.trace[-1],('discover','zulu'))

    def test_profile_persistence_failure_is_contained_to_one_account(self):
        original=record
        def diagnostic(root,user,**kwargs):
            if user=='alpha':raise PermissionError('private filename')
            return original(root,user,**kwargs)
        with patch('snaparchive.scheduler.record',diagnostic):
            self.scheduler.step();self.scheduler.step()
        row=self.archive.db.execute("SELECT last_error FROM worker_accounts WHERE username='alpha'").fetchone()
        self.assertIn('PermissionError',row[0])
        self.assertNotIn('private filename',row[0])
        self.assertIn(('discover','zulu'),self.trace)

    def test_saved_backfills_take_round_robin_account_turns(self):
        with patch('snaparchive.app.snapshot',side_effect=lambda client,user,categories:fixture(user,saved=3)):
            for _ in range(6):self.scheduler.step()
        downloads=[u for action,u in self.trace if action=='download']
        self.assertEqual(downloads,['alpha','zulu','alpha','zulu'])

    def test_zero_upgrade_setting_immediately_holds_existing_upgrade_work(self):
        for _ in range(2):self.scheduler.step()
        item=fixture('alpha',saved=1).items[0]
        self.archive.db.execute("INSERT INTO worker_tasks VALUES(?,?,'upgrade',?,0)",('alpha',item.key,json.dumps(item.to_dict())))
        self.archive.db.execute("UPDATE worker_accounts SET upgrade_remaining=25 WHERE username='alpha'");self.archive.db.commit()
        self.cfg['photo_upgrades_per_check']=0
        for _ in range(4):self.assertNotEqual(self.scheduler.choose()['kind'],'upgrade')

    def test_category_change_holds_queued_saved_work(self):
        self.scheduler.step();self.scheduler.step()
        self.cfg['categories']=['Stories']
        self.scheduler.step()
        self.assertIsNone(self.scheduler.choose())
        self.assertEqual(self.scheduler.queue('alpha')['archive'],20)


class HealthAndMaintenanceTests(unittest.TestCase):
    def test_health_distinguishes_startup_wait_backoff_stall_and_dead_heartbeat(self):
        value={'heartbeat_at':1000,'last_progress_at':1000,'ready':False,'stage':'recovery'}
        self.assertEqual(evaluate(value,1001)['state'],'starting')
        value.update(ready=True,stage='waiting',expected_until=2000)
        self.assertEqual(evaluate(value,1010)['state'],'waiting')
        value.update(stage='backoff')
        self.assertEqual(evaluate(value,1010)['state'],'backoff')
        value.update(heartbeat_at=2200)
        self.assertEqual(evaluate(value,2201)['state'],'stalled')
        self.assertEqual(evaluate(value,2400)['state'],'unresponsive')

    def test_online_backup_and_isolated_verification_do_not_recover_or_send(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);archive=Archive(root/'data')
            item=fixture('tester',stories=1).items[0];archive.discover([item])
            media=archive.root/'media/photo.png';media.parent.mkdir();media.write_bytes(PNG)
            archive.complete(item,media,len(PNG),hashlib.sha256(PNG).hexdigest())
            before=[tuple(r) for r in archive.db.execute('SELECT * FROM media')]
            try:
                result=backup(archive.root,root/'backup')
                self.assertFalse(result['media_included'])
                self.assertEqual(verify_backup(root/'backup')['media_files_checked'],0)
                checked=verify_backup(root/'backup',archive.root,sample=1)
                self.assertEqual((checked['restore_test'],checked['media_files_checked']),('passed',1))
                self.assertFalse(checked['notifications_sent']);self.assertFalse(checked['writer_started'])
                media.write_bytes(b'damaged')
                self.assertEqual(verify_backup(root/'backup',archive.root,sample=1)['restore_test'],'failed')
                inspected=inspect(archive.root,files=True)
                self.assertEqual(len(inspected['invalid_files']),1)
                self.assertEqual(before,[tuple(r) for r in archive.db.execute('SELECT * FROM media')])
            finally:archive.close()

    def test_backup_tampering_and_overwrite_are_refused(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);archive=Archive(root/'data');archive.close()
            backup(root/'data',root/'backup')
            with self.assertRaises(ValueError):backup(root/'data',root/'backup')
            path=root/'backup/archive.sqlite3';path.write_bytes(path.read_bytes()+b'tamper')
            with self.assertRaises(ValueError):verify_backup(root/'backup')

    def test_diagnostics_are_bounded_and_exclude_urls_and_tokens(self):
        with tempfile.TemporaryDirectory() as folder:
            for n in range(5):record(folder,'tester',error=RuntimeError('https://private.example/?token=secret'),limit=3)
            files=list((Path(folder)/'diagnostics/tester').glob('*.json'))
            self.assertEqual(len(files),3)
            self.assertNotIn('secret',''.join(p.read_text() for p in files))

    def test_health_route_never_opens_database_or_prepares_notification_batches(self):
        from snaparchive.control import Control
        with tempfile.TemporaryDirectory() as folder:
            control=Control(folder,threading.Event(),threading.Event(),[])
            with patch.object(control,'connect',side_effect=AssertionError('health must not open SQLite')):
                self.assertEqual(control.dispatch('GET','/v1/health',{}, {})['state'],'untracked')


if __name__=='__main__':unittest.main()
