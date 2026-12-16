import hashlib
from dataclasses import replace
import json
from pathlib import Path
import sqlite3
import subprocess
import tempfile
import threading
import unittest
from urllib.request import Request, urlopen
from urllib.error import HTTPError
from unittest.mock import patch

from snaparchive.archive import Archive, now
from snaparchive.control import Control, accounts, initialize
from snaparchive.app import main
from snaparchive.extract import extract
from snaparchive.http import PUBLIC_PROFILE_HOST
from snaparchive.scheduler import SCHEMA as WORKER_SCHEMA
from test_snaparchive import PNG, props

BRIDGE=Path(__file__).resolve().parents[1]/'integrations/discord/snaparchive-bridge.js'


class ControlTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.root=Path(self.temp.name)
        self.archive=Archive(self.root)
        initialize(self.archive.db)
        self.archive.control_enabled=True
        self.wake=threading.Event()
        self.stop=threading.Event()
        self.control=Control(self.root,self.wake,self.stop,['tester'],story_buffer_seconds=0)
        self.ctx={'scope':'guild:123','username':'tester','channel_id':'456','created_by':'789'}

    def tearDown(self):
        self.control.close()
        self.archive.close()
        self.temp.cleanup()

    def add(self, **changes):
        return self.control.dispatch('POST','/v1/watch',{},dict(self.ctx,**changes))

    def events(self):
        return self.control.dispatch('GET','/v1/events',{}, {})['events']

    def test_access_status_uses_persisted_pause_and_success_without_leaking_accounts(self):
        self.add()
        status=lambda: self.control.dispatch('GET','/v1/status',{'scope':['guild:123']},{})
        self.assertEqual(status()['discovery_access'],{'paused':False,'last_successful_discovery':None})
        db=self.archive.db
        db.executescript(WORKER_SCHEMA)
        last='2026-12-16T18:00:00+00:00'
        with db:
            db.execute('INSERT INTO worker_accounts(username,last_discovery) VALUES(?,?)',('other-scope',last))
            db.execute('INSERT INTO worker_access_pauses VALUES(?,?)',(PUBLIC_PROFILE_HOST,9000))
        with patch('snaparchive.control.time.time',return_value=8000):
            report=status()
            self.assertTrue(report['watcher_running'])
            self.assertEqual(report['discovery_access'],{
                'paused':True,'last_successful_discovery':last,'host':PUBLIC_PROFILE_HOST,'http_status':403,'retry_at':9000})
            self.assertEqual([a['username'] for a in report['accounts']],['tester'])
        with patch('snaparchive.control.time.time',return_value=9000):
            self.assertEqual(status()['discovery_access'],{'paused':False,'last_successful_discovery':last})

    def finish_fixture(self, downloaded=0,failed=0,status='partial',count=0):
        rid=self.archive.start_run('tester')
        if count:
            items=extract(props(),'tester').items
            item=items[0]
            self.archive.discover(items)
            target=self.root/'media/tester/Stories/test.jpg'
            target.parent.mkdir(parents=True,exist_ok=True)
            target.write_bytes(PNG)
            self.archive.complete(item,target,len(PNG),hashlib.sha256(PNG).hexdigest())
        summary={'username':'tester','checked_at':now(),'downloaded':downloaded,'failed':failed,'status':status}
        self.archive.finish_run(rid,status,summary)
        return rid

    def test_scoped_watch_upsert_and_account_union(self):
        self.add()
        self.add(channel_id='999')
        self.add(scope='guild:222',channel_id='333')
        self.assertEqual(accounts(self.archive.db,['baseline','tester']),['baseline','tester'])
        watches=self.control.dispatch('GET','/v1/watch',{'scope':['guild:123']},{})['watches']
        self.assertEqual(len(watches),1)
        self.assertEqual(watches[0]['channel_id'],'999')
        self.assertTrue(self.wake.is_set())

    def test_invalid_scope_and_username_rejected(self):
        for changes in [{'scope':'../bad'}, {'username':'../bad'}, {'channel_id':'oops'}, {'created_by':None}]:
            with self.assertRaises((ValueError,TypeError)): self.add(**changes)

    def test_check_requires_subscription_in_same_scope(self):
        self.add()
        with self.assertRaises(ValueError):
            self.control.dispatch('POST','/v1/check',{},dict(self.ctx,scope='guild:999'))
        a=self.control.dispatch('POST','/v1/check',{},self.ctx)
        b=self.control.dispatch('POST','/v1/check',{},self.ctx)
        self.assertEqual(a['request_id'],b['request_id'])

    def test_manual_quiet_check_gets_one_result_then_periodic_quiet_stays_quiet(self):
        self.add()
        self.finish_fixture()
        self.assertEqual(len(self.events()),1)
        self.finish_fixture()
        self.assertEqual(len(self.events()),1)

    def test_completed_download_attachment_is_scoped_and_hash_checked(self):
        self.add()
        self.finish_fixture(downloaded=1,count=1)
        event=self.events()[0]
        key=event['body']['media'][0]['key']
        self.assertEqual(self.control.media_file(event['id'],key),PNG)
        (self.root/'media/tester/Stories/test.jpg').write_bytes(b'corrupt')
        with self.assertRaises(ValueError): self.control.media_file(event['id'],key)
        with self.assertRaises(ValueError): self.control.media_file(event['id'],'f'*64)

    def test_larger_attachments_fit_24_mib_batches_without_losing_media(self):
        self.add()
        self.archived_photo('previous',old=True)
        rid=self.archive.start_run('tester')
        sizes=[20,4,1,9,9]
        for i,size in enumerate(sizes):
            item=self.archived_photo(f'large-{i}',category='Stories')
            with self.archive.db:self.archive.db.execute('UPDATE media SET bytes=? WHERE key=?',(size*1024*1024,item.key))
        self.archive.finish_run(rid,'partial',{'username':'tester','checked_at':now(),'downloaded':5,'failed':0,'status':'partial'})
        batches=[e['body']['media'] for e in self.events()]
        self.assertEqual([sum(m['bytes'] for m in b)//(1024*1024) for b in batches],[24,19])
        self.assertEqual(sum(len(b) for b in batches),5)

    def test_media_api_accepts_exactly_20_mib_and_rejects_larger_file(self):
        self.add()
        rid=self.archive.start_run('tester')
        item=self.archived_photo('large',category='Stories')
        path=self.root/self.archive.row(item.key)['path']
        data=PNG+b'\0'*(20*1024*1024-len(PNG))
        path.write_bytes(data)
        self.archive.complete(item,path,len(data),hashlib.sha256(data).hexdigest())
        self.archive.finish_run(rid,'partial',{'username':'tester','checked_at':now(),'downloaded':1,'failed':0,'status':'partial'})
        event=self.events()[0]
        self.assertEqual(self.control.media_file(event['id'],item.key),data)
        with self.archive.db:self.archive.db.execute('UPDATE media SET bytes=bytes+1 WHERE key=?',(item.key,))
        with self.assertRaisesRegex(ValueError,'20 MiB'):self.control.media_file(event['id'],item.key)

    def test_media_path_cannot_escape_archive(self):
        self.add();self.finish_fixture(downloaded=1,count=1)
        event=self.events()[0];key=event['body']['media'][0]['key']
        with self.archive.db:
            self.archive.db.execute('UPDATE media SET path=? WHERE key=?',('../../secret',key))
        with self.assertRaises(ValueError): self.control.media_file(event['id'],key)

    def test_ack_is_idempotent_and_disables_attachment_access(self):
        self.add();self.finish_fixture(downloaded=1,count=1)
        event=self.events()[0]
        for _ in range(2): self.control.dispatch('POST','/v1/ack',{}, {'id':event['id']})
        self.assertEqual(self.events(),[])
        with self.assertRaises(ValueError): self.control.media_file(event['id'],event['body']['media'][0]['key'])

    def test_failed_destination_is_deferred_not_discarded(self):
        self.add();self.finish_fixture()
        event=self.events()[0]
        self.control.dispatch('POST','/v1/nack',{}, {'id':event['id']})
        self.assertEqual(self.events(),[])
        self.assertEqual(self.archive.db.execute('SELECT COUNT(*) FROM discord_events WHERE delivered_at IS NULL').fetchone()[0],1)

    def test_remove_only_current_scope_retains_archive_and_other_watch(self):
        self.add();self.add(scope='guild:222',channel_id='333');self.finish_fixture(downloaded=1,count=1)
        result=self.control.dispatch('DELETE','/v1/watch',{},self.ctx)
        self.assertTrue(result['still_configured'])
        self.assertEqual(len(self.events()),1)
        self.assertEqual(self.events()[0]['scope'],'guild:222')
        self.assertEqual(self.archive.db.execute('SELECT COUNT(*) FROM media').fetchone()[0],1)

    def test_backup_contains_watches_pending_checks_and_notifications(self):
        self.add();self.finish_fixture();self.control.dispatch('POST','/v1/check',{},self.ctx)
        event=self.events()[0]
        self.control.dispatch('POST','/v1/delivered',{}, {'id':event['id'],'channel_id':'456'})
        snapshot=self.root/'backup.sqlite3'
        with sqlite3.connect(snapshot) as target: self.archive.db.backup(target)
        with sqlite3.connect(snapshot.as_uri()+'?mode=ro&immutable=1',uri=True) as restored:
            self.assertEqual(restored.execute('PRAGMA integrity_check').fetchone()[0],'ok')
            for table in ['discord_watches','discord_checks','discord_events','discord_deliveries']:
                self.assertGreater(restored.execute('SELECT COUNT(*) FROM '+table).fetchone()[0],0)

    def test_channel_delivery_records_are_idempotent_and_survive_reopening(self):
        self.add();self.finish_fixture()
        event=self.events()[0]
        for _ in range(2):self.control.dispatch('POST','/v1/delivered',{}, {'id':event['id'],'channel_id':'456'})
        restarted=Control(self.root,self.wake,self.stop,['tester'])
        pending=restarted.dispatch('GET','/v1/events',{}, {})['events']
        self.assertEqual(pending[0]['delivered_channels'],['456'])
        self.assertEqual(len(pending),1)

    def test_mixed_download_and_upgrade_emits_a_separate_quality_event(self):
        self.add()
        self.finish_fixture(downloaded=1,count=1)
        for e in self.events():self.control.dispatch('POST','/v1/ack',{}, {'id':e['id']})
        rid=self.archive.start_run('tester')
        # Fixture marks this media as newly completed in this run.
        with self.archive.db:self.archive.db.execute('UPDATE media SET downloaded_at=?',(now(),))
        self.archive.finish_run(rid,'partial',{'username':'tester','checked_at':now(),'downloaded':1,'failed':0,'status':'partial','photo_upgrades':{'upgraded':1}})
        pending=self.events()
        self.assertEqual(len(pending),2)
        media,quality=pending
        self.assertEqual(media['body']['upgraded'],0)
        self.assertEqual(quality['body']['kind'],'quality')
        self.assertEqual(quality['body']['downloaded'],0)
        self.assertEqual(quality['body']['upgraded'],1)

    def quality_event(self,user='tester',count=25):
        self.add(username=user)
        rid=self.archive.start_run(user)
        self.archive.finish_run(rid,'partial',{'username':user,'checked_at':now(),'downloaded':0,'failed':0,'status':'partial','photo_upgrades':{'upgraded':count}})
        return next(e for e in self.events() if e['body']['username']==user and e['body']['upgraded']==count)

    def archived_photo(self, name, old=False, category='SavedStories'):
        item=replace(extract(props(),'tester').items[0], key=hashlib.sha256(name.encode()).hexdigest(),identity=name,category=category)
        self.archive.discover([item])
        path=self.root/f'media/tester/{name}.png'
        path.parent.mkdir(parents=True,exist_ok=True)
        path.write_bytes(PNG)
        self.archive.complete(item,path,len(PNG),hashlib.sha256(PNG).hexdigest())
        if old:
            with self.archive.db:self.archive.db.execute('UPDATE media SET downloaded_at=? WHERE key=?',('2000-01-01T00:00:00+00:00',item.key))
        return item

    def promote_fixture(self,item):
        source=dict(self.archive.row(item.key))
        path=self.root/f'media/tester/{item.identity}-upgraded.png'
        path.write_bytes(PNG+b'candidate')
        candidate={'path':path.relative_to(self.root).as_posix(),'bytes':path.stat().st_size,'sha256':hashlib.sha256(path.read_bytes()).hexdigest()}
        Path(str(path)+'.json').write_text(json.dumps({'key':item.key,'sha256':candidate['sha256']}))
        upgrade=self.archive.begin_photo_upgrade(item.key,source,candidate,{'source_downloaded_at':source['downloaded_at']})
        self.archive.promote_photo_upgrade(upgrade)

    def finish_upgrades(self,rid,downloaded,upgraded):
        self.archive.finish_run(rid,'partial',{'username':'tester','checked_at':now(),'downloaded':downloaded,'failed':0,'status':'partial','photo_upgrades':{'upgraded':upgraded}})

    def test_real_old_photo_promotions_emit_only_one_text_quality_event(self):
        self.add()
        photos=[self.archived_photo(f'old-{i}',old=True) for i in range(25)]
        rid=self.archive.start_run('tester')
        for photo in photos:self.promote_fixture(photo)
        self.finish_upgrades(rid,0,25)
        pending=self.events()
        self.assertEqual(len(pending),1)
        self.assertEqual(pending[0]['body']['kind'],'quality')
        self.assertEqual(pending[0]['body']['media'],[])
        self.assertEqual(pending[0]['body']['upgraded'],25)
        self.assertFalse(pending[0]['body'].get('obsolete_upgrade_batch'))

    def test_real_promotions_preserve_new_media_and_exclude_old_media(self):
        self.add()
        old=self.archived_photo('old',old=True)
        rid=self.archive.start_run('tester')
        new=self.archived_photo('new')
        story=self.archived_photo('story',category='Stories')
        for photo in [old,new]:self.promote_fixture(photo)
        self.finish_upgrades(rid,2,2)
        pending=self.events()
        self.assertEqual({m['key'] for e in pending for m in e['body']['media']},{story.key})
        self.assertEqual(sum(e['body'].get('saved_stories',0) for e in pending),1)
        self.assertEqual(sum(e['body']['kind']=='quality' for e in pending),1)
        for e in pending:
            for m in e['body']['media']:self.assertTrue(self.control.media_file(e['id'],m['key']))

    def test_initial_saved_backfill_and_upgrades_are_two_daily_count_events(self):
        self.add()
        rid=self.archive.start_run('tester')
        for i in range(25):self.promote_fixture(self.archived_photo(f'initial-{i}'))
        self.finish_upgrades(rid,25,25)
        quality,saved=self.events()
        self.assertEqual(saved['body']['kind'],'savedstories')
        self.assertEqual(saved['body']['saved_stories'],25)
        self.assertEqual(saved['body']['media'],[])
        self.assertEqual(quality['body']['upgraded'],25)

    def test_legacy_pending_upgrade_batches_are_removed_without_losing_new_media(self):
        self.add()
        old=self.archived_photo('old',old=True)
        rid=self.archive.start_run('tester')
        new=self.archived_photo('new',category='Stories')
        self.promote_fixture(old)
        self.finish_upgrades(rid,1,1)
        raw=self.archive.db.execute('SELECT * FROM discord_events ORDER BY id').fetchall()
        body=json.loads(raw[0]['body'])
        old_row=self.archive.row(old.key)
        body['media'].append({'key':old.key,'filename':Path(old_row['path']).name,'bytes':old_row['bytes'],'category':'SavedStories'})
        with self.archive.db:self.archive.db.execute('UPDATE discord_events SET body=? WHERE id=?',(json.dumps(body),raw[0]['id']))
        self.assertEqual(len(body['media']),2)
        # Simulate a separate old-only attachment batch already queued by 0.5.3.
        body['media']=[m for m in body['media'] if m['key']==old.key]
        with self.archive.db:
            self.archive.db.execute('INSERT INTO discord_events(run_id,scope,username,channel_id,body,created_at) VALUES(?,?,?,?,?,?)',(rid,'guild:123','tester','456',json.dumps(body),now()))
        media,quality,obsolete=self.events()
        self.assertEqual([m['key'] for m in media['body']['media']],[new.key])
        self.assertFalse(media['body'].get('obsolete_upgrade_batch'))
        self.assertEqual(quality['body']['upgraded'],1)
        self.assertTrue(obsolete['body']['obsolete_upgrade_batch'])
        self.assertEqual(obsolete['body']['media'],[])

    def queue_quality(self,event):
        return self.control.dispatch('POST','/v1/quality-queue',{}, {'id':event['id'],'channel_id':'999'})

    def saved_event(self,count=1):
        self.add()
        rid=self.archive.start_run('tester')
        for i in range(count):self.archived_photo(f'saved-{rid}-{i}')
        self.finish_upgrades(rid,count,0)
        return next(e for e in self.events() if e['body']['kind']=='savedstories' and e['body']['saved_stories']==count)

    def queue_saved(self,event,channel='456'):
        return self.control.dispatch('POST','/v1/saved-queue',{}, {'id':event['id'],'channel_id':channel})

    def test_removed_watch_cancels_not_yet_batched_digest_and_prevents_event_id_reuse(self):
        saved=self.saved_event(count=1)
        with patch('snaparchive.control.time.time',return_value=100000): self.queue_saved(saved)
        self.assertTrue(self.control.dispatch('DELETE','/v1/watch',{},self.ctx)['removed'])
        with patch('snaparchive.control.time.time',return_value=186400):
            self.assertEqual(self.digests(),[])
        self.assertGreater(self.saved_event(count=1)['id'],saved['id'])

    def test_removal_rebuilds_mixed_batch_and_preserves_other_scopes_and_receipts(self):
        first=self.quality_event(count=2)
        other=self.quality_event('other',count=3)
        with patch('snaparchive.control.time.time',return_value=100000):
            self.queue_quality(first); self.queue_quality(other)
        # A retained, independently watched account in another scope uses another window.
        self.add(scope='guild:222',channel_id='537')
        with self.archive.db:
            self.archive.db.execute('INSERT INTO discord_quality_windows VALUES(?,?,?)',('537','guild:222',186400))
            self.archive.db.execute('INSERT INTO discord_quality_items VALUES(?,?,?,?,NULL)',(first['id']+100,'537','tester',7))
        with patch('snaparchive.control.time.time',return_value=186400):
            before={x['channel_id']:x for x in self.digests()}
            self.assertEqual(before['999']['body']['total_upgraded'],5)
            self.control.dispatch('DELETE','/v1/watch',{},self.ctx)
            after={x['channel_id']:x for x in self.digests()}
            self.assertEqual(after['537'],before['537'])
            self.assertEqual(after['999']['id'],before['999']['id'])
            self.assertEqual(after['999']['body']['accounts'],[{'username':'other','upgraded':3,'saved_stories':0,'spotlight':0}])
            self.assertEqual(self.archive.db.execute('SELECT COUNT(*) FROM discord_deliveries WHERE event_id=?',(first['id'],)).fetchone()[0],1)
        # A now-empty digest keeps its ID reserved against stale acknowledgements.
        self.control.dispatch('DELETE','/v1/watch',{},dict(self.ctx,username='other'))
        batch=self.archive.db.execute('SELECT sent_at,body FROM discord_quality_batches WHERE id=?',(before['999']['id'],)).fetchone()
        self.assertTrue(batch['sent_at'])
        self.assertTrue(json.loads(batch['body'])['cancelled'])
        refreshed=self.control.dispatch('GET','/v1/quality-digests',{'only':[str(before['999']['id'])]}, {})
        self.assertEqual(refreshed['digests'],[])

    def test_saved_and_upgrades_share_creator_daily_window_without_entering_shared_channel(self):
        saved=self.saved_event(count=25)
        quality=self.quality_event(count=10)
        with patch('snaparchive.control.time.time',return_value=100000):
            self.queue_saved(saved);self.queue_saved(saved)
            self.control.dispatch('POST','/v1/quality-queue',{}, {'id':quality['id'],'channel_id':'456'})
            self.queue_quality(quality)
            self.assertEqual(self.digests(),[])
            status=self.control.dispatch('GET','/v1/status',{'scope':['guild:123']},{})
            self.assertEqual(status['queued_saved_stories'],25)
            self.assertEqual(status['queued_quality_upgrades'],10)
        with patch('snaparchive.control.time.time',return_value=186400):
            digests={d['channel_id']:d for d in self.digests()}
            self.assertEqual(digests['456']['body']['total_saved_stories'],25)
            self.assertEqual(digests['456']['body']['total_upgraded'],10)
            self.assertEqual(digests['999']['body']['total_saved_stories'],0)
            for d in digests.values():self.control.dispatch('POST','/v1/quality-ack',{}, {'id':d['id']})
            self.assertEqual(self.digests(),[])
            self.assertEqual(self.control.dispatch('GET','/v1/status',{'scope':['guild:123']},{})['queued_saved_stories'],0)

    def test_saved_only_daily_state_survives_retry_restart_and_backup(self):
        saved=self.saved_event(count=12)
        with patch('snaparchive.control.time.time',return_value=100000):self.queue_saved(saved)
        initialize(self.archive.db)
        snapshot=self.root/'saved-backup.sqlite3'
        with sqlite3.connect(snapshot) as target:self.archive.db.backup(target)
        with sqlite3.connect(snapshot) as restored:
            self.assertEqual(restored.execute('SELECT SUM(saved) FROM discord_saved_items').fetchone()[0],12)
            self.assertEqual(restored.execute('PRAGMA integrity_check').fetchone()[0],'ok')
        restarted=Control(self.root,self.wake,self.stop,['tester'])
        with patch('snaparchive.control.time.time',return_value=186400):
            digest=restarted.dispatch('GET','/v1/quality-digests',{}, {})['digests'][0]
            self.assertEqual(digest['body']['total_saved_stories'],12)
            self.control.dispatch('POST','/v1/quality-nack',{}, {'id':digest['id']})
            self.assertEqual(self.digests(),[])
            later=self.saved_event(count=3)
            self.queue_saved(later)
        with patch('snaparchive.control.time.time',return_value=186700):
            self.assertEqual(self.digests()[0]['id'],digest['id'])
            self.control.dispatch('POST','/v1/quality-ack',{}, {'id':digest['id']})
            self.assertEqual(self.digests(),[])
        with patch('snaparchive.control.time.time',return_value=273100):
            self.assertEqual(self.digests()[0]['body']['total_saved_stories'],3)
        restarted.close()

    def test_spotlight_only_downloads_are_daily_and_existing_quality_state_survives_initialization(self):
        self.add()
        rid=self.archive.start_run('tester')
        self.archived_photo('spotlight',category='Spotlight')
        self.finish_upgrades(rid,1,0)
        event=self.events()[0]
        self.assertEqual(event['body']['media'],[])
        self.assertEqual(event['body']['spotlight'],1)
        self.queue_saved(event)
        quality=self.quality_event(count=3)
        self.queue_quality(quality)
        initialize(self.archive.db)
        self.assertEqual(self.archive.db.execute('SELECT SUM(upgraded) FROM discord_quality_items').fetchone()[0],3)
        self.assertEqual(self.archive.db.execute('SELECT SUM(spotlight) FROM discord_saved_items').fetchone()[0],1)
        status=self.control.dispatch('GET','/v1/status',{'scope':['guild:123']},{})
        self.assertEqual(status['queued_spotlight'],1)

    def test_saved_queue_rejects_shared_channel_non_saved_and_other_dm(self):
        event=self.saved_event()
        with self.assertRaises(ValueError):self.queue_saved(event,'999')
        quality=self.quality_event(count=2)
        with self.assertRaises(ValueError):self.queue_saved(quality)
        with self.archive.db:self.archive.db.execute("UPDATE discord_events SET scope='dm:777' WHERE id=?",(event['id'],))
        with self.assertRaises(ValueError):self.queue_saved(event)

    def test_initial_saved_backfill_does_not_hide_actual_story_attachments(self):
        self.add()
        rid=self.archive.start_run('tester')
        for i in range(25):self.archived_photo(f'saved-{i}')
        story=self.archived_photo('story',category='Stories')
        self.finish_upgrades(rid,26,0)
        media,saved=self.events()
        self.assertEqual(media['body']['downloaded'],1)
        self.assertFalse(media['body']['bulk'])
        self.assertEqual([m['key'] for m in media['body']['media']],[story.key])
        self.assertEqual(saved['body']['saved_stories'],25)

    def test_simultaneous_story_and_saved_placement_alerts_once_as_actual_story(self):
        self.add()
        rid=self.archive.start_run('tester')
        story=self.archived_photo('same',category='Stories')
        saved=replace(story,category='SavedStories')
        self.archive.discover([saved])
        self.finish_upgrades(rid,1,0)
        event=self.events()[0]
        self.assertEqual([m['category'] for m in event['body']['media']],['Stories'])
        self.assertEqual(event['body'].get('saved_stories',0),0)
        self.control.dispatch('POST','/v1/ack',{}, {'id':event['id']})
        rid=self.archive.start_run('tester')
        self.archive.discover([saved])
        self.finish_upgrades(rid,0,0)
        self.assertEqual(self.events(),[])

    def test_download_failure_with_upgrades_does_not_count_upgrades_twice(self):
        self.add()
        rid=self.archive.start_run('tester')
        self.archive.finish_run(rid,'partial',{'username':'tester','checked_at':now(),'downloaded':0,'failed':1,'status':'partial','photo_upgrades':{'upgraded':2}})
        pending=self.events()
        self.assertEqual(sum(e['body']['upgraded'] for e in pending),2)
        self.assertEqual(sum(e['body']['kind']=='quality' for e in pending),1)

    def test_legacy_saved_batches_are_converted_without_reclassifying_story_alerts(self):
        self.add();self.finish_fixture(downloaded=1,count=1)
        raw=self.archive.db.execute('SELECT * FROM discord_events').fetchone()
        body=json.loads(raw['body'])
        body['media'][0]['category']='SavedStories'
        body.update(downloaded=10,category_counts={'Stories':1,'SavedStories':9},categories=['SavedStories'])
        with self.archive.db:self.archive.db.execute('UPDATE discord_events SET body=? WHERE id=?',(json.dumps(body),raw['id']))
        event=self.events()[0]
        self.assertEqual(event['body']['kind'],'savedstories')
        self.assertEqual(event['body']['saved_stories'],1)
        self.assertEqual(event['body']['media'],[])
        self.queue_saved(event)
        self.assertEqual(self.archive.db.execute('SELECT SUM(saved) FROM discord_saved_items').fetchone()[0],1)
        body['media'][0]['category']='Stories'
        body['categories']=['Stories']
        with self.archive.db:self.archive.db.execute('UPDATE discord_events SET body=? WHERE id=?',(json.dumps(body),raw['id']))
        event=self.events()[0]
        self.assertEqual(event['body']['downloaded'],1)
        self.assertEqual(len(event['body']['media']),1)
        self.assertEqual(event['body'].get('saved_stories',0),0)

    def digests(self):
        return self.control.dispatch('GET','/v1/quality-digests',{}, {})['digests']

    def test_quality_digest_waits_24_hours_combines_accounts_and_is_idempotent(self):
        first=self.quality_event(count=25)
        second=self.quality_event('other',count=10)
        with patch('snaparchive.control.time.time',return_value=100000):
            self.queue_quality(first);self.queue_quality(first);self.queue_quality(second)
            self.assertEqual(self.digests(),[])
        with patch('snaparchive.control.time.time',return_value=186400):
            digests=self.digests()
            self.assertEqual(len(digests),1)
            self.assertEqual(digests[0]['body']['total_upgraded'],35)
            self.assertEqual(len(digests[0]['body']['accounts']),2)
            self.assertEqual(self.digests(),digests)

    def test_quality_digest_ack_does_not_lose_upgrades_arriving_during_send(self):
        first=self.quality_event(count=25)
        with patch('snaparchive.control.time.time',return_value=100000):self.queue_quality(first)
        with patch('snaparchive.control.time.time',return_value=186400):
            digest=self.digests()[0]
            later=self.quality_event('other',count=3)
            self.queue_quality(later)
            self.control.dispatch('POST','/v1/quality-ack',{}, {'id':digest['id']})
            self.control.dispatch('POST','/v1/quality-ack',{}, {'id':digest['id']})
            self.assertEqual(self.digests(),[])
        with patch('snaparchive.control.time.time',return_value=272800):
            pending=self.digests()
            self.assertEqual(len(pending),1);self.assertEqual(pending[0]['body']['total_upgraded'],3)

    def test_creator_and_shared_digests_use_independent_daily_windows_and_unique_status_totals(self):
        first=self.quality_event(count=25)
        second=self.quality_event('other',count=10)
        with patch('snaparchive.control.time.time',return_value=100000):
            for event,channels in [(first,['456','999']),(second,['777','999'])]:
                for channel in channels:self.control.dispatch('POST','/v1/quality-queue',{}, {'id':event['id'],'channel_id':channel})
            status=self.control.dispatch('GET','/v1/status',{'scope':['guild:123']},{})
            self.assertEqual(status['queued_quality_upgrades'],35)
            self.assertEqual(self.digests(),[])
        with patch('snaparchive.control.time.time',return_value=186400):
            digests=self.digests()
            self.assertEqual({d['channel_id']:d['body']['total_upgraded'] for d in digests},{'456':25,'777':10,'999':35})
            for d in digests:self.control.dispatch('POST','/v1/quality-ack',{}, {'id':d['id']})
            later=self.quality_event(count=5)
            for channel in ['456','999']:self.control.dispatch('POST','/v1/quality-queue',{}, {'id':later['id'],'channel_id':channel})
            self.assertEqual(self.digests(),[])
        restarted=Control(self.root,self.wake,self.stop,['tester'])
        with patch('snaparchive.control.time.time',return_value=272799):
            self.assertEqual(restarted.dispatch('GET','/v1/quality-digests',{}, {})['digests'],[])
        with patch('snaparchive.control.time.time',return_value=272800):
            pending=restarted.dispatch('GET','/v1/quality-digests',{}, {})['digests']
            self.assertEqual({d['channel_id']:d['body']['total_upgraded'] for d in pending},{'456':5,'999':5})
        restarted.close()

    def test_dm_daily_upgrade_summary_cannot_leave_subscribed_dm(self):
        self.add(scope='dm:456',channel_id='456')
        rid=self.archive.start_run('tester')
        self.finish_upgrades(rid,0,25)
        event=self.events()[0]
        with self.assertRaises(ValueError):self.control.dispatch('POST','/v1/quality-queue',{}, {'id':event['id'],'channel_id':'999'})
        with patch('snaparchive.control.time.time',return_value=100000):
            self.control.dispatch('POST','/v1/quality-queue',{}, {'id':event['id'],'channel_id':'456'})
        with patch('snaparchive.control.time.time',return_value=186400):
            digest=self.digests()[0]
            self.assertEqual(digest['scope'],'dm:456')
            self.assertEqual(digest['channel_id'],'456')
            self.assertEqual(digest['body']['total_upgraded'],25)

    def test_quality_digest_retry_and_backup_preserve_pending_daily_state(self):
        event=self.quality_event()
        with patch('snaparchive.control.time.time',return_value=100000):self.queue_quality(event)
        with patch('snaparchive.control.time.time',return_value=186400):
            digest=self.digests()[0]
            self.control.dispatch('POST','/v1/quality-nack',{}, {'id':digest['id']})
            self.assertEqual(self.digests(),[])
            snapshot=self.root/'quality-backup.sqlite3'
            with sqlite3.connect(snapshot) as target:self.archive.db.backup(target)
        with sqlite3.connect(snapshot.as_uri()+'?mode=ro&immutable=1',uri=True) as restored:
            for table in ['discord_quality_windows','discord_quality_items','discord_quality_batches']:
                self.assertEqual(restored.execute('SELECT COUNT(*) FROM '+table).fetchone()[0],1)
        with patch('snaparchive.control.time.time',return_value=186700):
            self.assertEqual(self.digests()[0]['id'],digest['id'])

    def test_quality_queue_rejects_non_upgrade_and_other_scope_destinations(self):
        self.add();self.finish_fixture()
        with self.assertRaises(ValueError):self.queue_quality(self.events()[0])
        event=self.quality_event(count=25)
        self.queue_quality(event)
        other=self.quality_event('other',count=1)
        with self.archive.db:self.archive.db.execute('UPDATE discord_events SET scope=? WHERE id=?',('guild:222',other['id']))
        with self.assertRaises(ValueError):self.queue_quality(other)

    def test_api_auth_and_oversized_body(self):
        token='a'*32
        self.control.start(token,'127.0.0.1',0)
        base=f'http://127.0.0.1:{self.control.server.server_port}'
        for headers in [{},{'Authorization':'Bearer wrong'}]:
            with self.assertRaises(HTTPError) as error: urlopen(Request(base+'/v1/events',headers=headers))
            self.assertEqual(error.exception.code,401)
        headers={'Authorization':'Bearer '+token}
        with urlopen(Request(base+'/v1/events',headers=headers)) as response:
            self.assertEqual(json.load(response),{'events':[]})
        with self.assertRaises(HTTPError) as error:
            urlopen(Request(base+'/v1/watch',data=b'x'*8193,headers=headers))
        self.assertEqual(error.exception.code,400)

    def test_short_secret_is_rejected(self):
        with self.assertRaises(ValueError): self.control.start('short','127.0.0.1',0)

    def test_interrupted_manual_check_remains_pending_for_restart(self):
        self.add();self.finish_fixture(status='interrupted')
        self.assertEqual(self.events(),[])
        self.assertEqual(self.archive.db.execute('SELECT COUNT(*) FROM discord_checks WHERE completed_at IS NULL').fetchone()[0],1)

    def test_check_requested_mid_run_waits_for_a_fresh_check(self):
        rid=self.archive.start_run('tester')
        self.add()
        summary={'username':'tester','checked_at':now(),'downloaded':0,'failed':0,'status':'partial'}
        self.archive.finish_run(rid,'partial',summary)
        self.assertEqual(self.events(),[])
        self.assertEqual(self.archive.db.execute('SELECT COUNT(*) FROM discord_checks WHERE completed_at IS NULL').fetchone()[0],1)
        self.finish_fixture()
        self.assertEqual(len(self.events()),1)

    def test_bulk_initial_backfill_summarizes_and_later_stories_attach(self):
        self.add()
        def many(start,n):
            rid=self.archive.start_run('tester')
            data=props()
            template=data['story']['snapList'][0]
            data['story']['snapList']=[dict(template,snapId={'value':f'item-{i}'}) for i in range(start,start+n)]
            items=extract(data,'tester').items
            self.archive.discover(items)
            for item in items:
                path=self.root/'media'/f'{item.key}.jpg'
                path.parent.mkdir(exist_ok=True)
                path.write_bytes(PNG)
                self.archive.complete(item,path,len(PNG),hashlib.sha256(PNG).hexdigest())
            self.archive.finish_run(rid,'partial',{'username':'tester','checked_at':now(),'downloaded':n,'failed':0,'status':'partial'})
        many(0,26)
        first=self.events()
        self.assertEqual(len(first),1);self.assertTrue(first[0]['body']['bulk']);self.assertEqual(first[0]['body']['media'],[])
        self.control.dispatch('POST','/v1/ack',{}, {'id':first[0]['id']})
        many(26,26)
        later=self.events()
        self.assertEqual(len(later),3)
        self.assertEqual([len(e['body']['media']) for e in later],[10,10,6])
        self.assertEqual(sum(len(e['body']['media']) for e in later),26)
        self.assertFalse(any(e['body']['bulk'] for e in later))

    @unittest.skipUnless(BRIDGE.is_file(),'Bridge module not present in standalone SnapArchive tests')
    def test_end_to_end_saved_daily_queue_story_delivery_and_combined_creator_summary(self):
        self.add()
        rid=self.archive.start_run('tester')
        self.archived_photo('story',category='Stories')
        self.archived_photo('spotlight',category='Spotlight')
        for i in range(2):self.promote_fixture(self.archived_photo(f'saved-{i}'))
        self.finish_upgrades(rid,4,2)
        token='c'*32
        self.control.start(token,'127.0.0.1',0)
        prefix=f"""
import {{createApi,deliverEvents,deliverQualityDigests}} from {json.dumps(BRIDGE.as_uri())};
const api=createApi({{SNAPARCHIVE_API_URL:'http://127.0.0.1:{self.control.server.server_port}',SNAPARCHIVE_API_TOKEN:'{token}'}});
const sent=[];
const client={{channels:{{fetch:async id=>({{id,guildId:'123',isTextBased:()=>true,send:async payload=>sent.push({{id,payload}})}})}}}};
"""
        script=prefix+"""
await deliverEvents({client,api,env:{SNAPARCHIVE_STORIES_CHANNEL_ID:'777',DISCORD_QUALITY_UPGRADES_CHANNEL_ID:'999'}});
if(sent.length!==2 || !sent.every(s=>['456','777'].includes(s.id) && s.payload.files.length===1)) throw new Error('Story delivery mismatch');
await deliverQualityDigests({client,api});
if(sent.length!==2) throw new Error('Daily notices arrived early');
"""
        with patch('snaparchive.control.time.time',return_value=100000):
            result=subprocess.run(['node','--input-type=module','-e',script],capture_output=True,text=True,timeout=20)
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertEqual(self.events(),[])
        script=prefix+"""
await deliverQualityDigests({client,api});
if(sent.length!==2 || sent.some(s=>s.payload.files)) throw new Error('Daily summary delivery mismatch');
const creator=sent.find(s=>s.id==='456').payload.content;
const shared=sent.find(s=>s.id==='999').payload.content;
if(!creator.includes('2 new Saved Story items archived, 1 new Spotlight items archived, 2 photos upgraded')) throw new Error('Creator combined totals mismatch');
if(shared.includes('new Saved Story') || shared.includes('new Spotlight')) throw new Error('Daily archive counts leaked into shared quality channel');
"""
        with patch('snaparchive.control.time.time',return_value=186400):
            result=subprocess.run(['node','--input-type=module','-e',script],capture_output=True,text=True,timeout=20)
        self.assertEqual(result.returncode,0,result.stderr)

    @unittest.skipUnless(BRIDGE.is_file(),'Bridge module not present in standalone SnapArchive tests')
    def test_end_to_end_python_event_node_attachment_delivery_and_ack(self):
        self.add()
        rid=self.archive.start_run('tester')
        for i in range(10):self.archived_photo(f'story-{i}',category='Stories')
        self.archive.finish_run(rid,'partial',{'username':'tester','checked_at':now(),'downloaded':10,'failed':0,'status':'partial'})
        token='b'*32
        self.control.start(token,'127.0.0.1',0)
        script=f"""
import {{createApi,deliverEvents}} from {json.dumps(BRIDGE.as_uri())};
const api=createApi({{SNAPARCHIVE_API_URL:'http://127.0.0.1:{self.control.server.server_port}',SNAPARCHIVE_API_TOKEN:'{token}'}});
let sent=0;
const client={{channels:{{fetch:async id=>({{id,guildId:'123',isTextBased:()=>true,send:async payload=>{{
 if(payload.files.length!==10 || !payload.files.every(f=>Buffer.isBuffer(f.attachment))) throw new Error('Missing attachment');
 if(!payload.files.every(f=>f.attachment.length==={len(PNG)})) throw new Error('Wrong media');
 if(payload.allowedMentions.parse.length) throw new Error('Mentions enabled');
 sent++;
}}}})}}}};
await deliverEvents({{client,api,env:{{}}}});
if(sent!==1) throw new Error('Wrong notification count');
await deliverEvents({{client,api,env:{{}}}});
if(sent!==1) throw new Error('Delivered event replayed');
"""
        result=subprocess.run(['node','--input-type=module','-e',script],capture_output=True,text=True,timeout=20)
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertEqual(self.events(),[])

    def test_check_new_account_wakes_worker_without_rechecking_every_account(self):
        cfg=self.root/'config.json'
        cfg.write_text(json.dumps({'usernames':['tester'],'archive_dir':str(self.root),'request_delay_seconds':[0,0]}))
        calls=[]
        def fake_enable(archive,wake,stop,configured,story_buffer_seconds=1800):
            initialize(archive.db);archive.control_enabled=True
            return Control(self.root,wake,stop,configured)
        def fake_run(archive,client,user,*args,**kwargs):
            calls.append(user)
            rid=archive.start_run(user)
            summary={'username':user,'checked_at':now(),'downloaded':0,'failed':0,'status':'checked'}
            archive.finish_run(rid,'checked',summary)
            if user=='tester':
                # Another API thread commits the new watch while a regular cycle is finishing.
                control=Control(self.root,worker_wake[0],client.stop,['tester'])
                control.dispatch('POST','/v1/watch',{},dict(self.ctx,username='newtester'))
            else: client.stop.set()
            return summary
        worker_wake=[]
        def capture_enable(archive,wake,stop,configured,story_buffer_seconds=1800,runtime=None):
            worker_wake.append(wake)
            return fake_enable(archive,wake,stop,configured)
        # Release the setup connection before main opens its archive writer.
        def empty_snapshot(client,user,categories):
            from test_snaparchive import props
            from snaparchive.extract import extract
            value=props();value['userProfile']['publicProfileInfo']['username']=user;value['story']=None
            return extract(value,user,categories)
        with patch('snaparchive.control.enable',capture_enable),patch('snaparchive.app.run_account',fake_run),patch('snaparchive.app.snapshot',empty_snapshot):
            self.assertEqual(main(['--config',str(cfg),'watch']),0)
        self.assertEqual(calls,['tester','newtester'])


if __name__=='__main__': unittest.main()
