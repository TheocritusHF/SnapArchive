"""Persistent grouping across account checks; clocks never advance by sleeping."""
from contextlib import contextmanager
from dataclasses import replace
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sqlite3
import subprocess
import unittest
from unittest.mock import patch

import test_discord_control as helpers
from snaparchive.app import config, apply_reload
from snaparchive.control import Control
from snaparchive.extract import extract
from test_snaparchive import PNG, props


class StoryBufferTests(unittest.TestCase):
    def setUp(self):
        helpers.ControlTests.setUp(self)
        self.control.story_buffer_seconds=1800
        self.archive.story_buffer_seconds=1800
        self.sequence=0

    tearDown=helpers.ControlTests.tearDown
    add=helpers.ControlTests.add
    events=helpers.ControlTests.events

    @contextmanager
    def clock(self,timestamp):
        stamp=datetime.fromtimestamp(timestamp,timezone.utc).isoformat()
        with patch('snaparchive.archive.now',return_value=stamp),patch('snaparchive.control.now',return_value=stamp),patch('snaparchive.control.time.time',return_value=timestamp):
            yield

    def stories(self,count,user='tester',size=None,failed=0):
        rid=self.archive.start_run(user)
        keys=[]
        for _ in range(count):
            self.sequence+=1
            identity=f'{user}-{self.sequence}'
            key=hashlib.sha256(identity.encode()).hexdigest()
            item=replace(extract(props(),'tester').items[0],username=user,key=key,identity=identity)
            self.archive.discover([item])
            path=self.root/'media'/user/(key+'.png')
            path.parent.mkdir(parents=True,exist_ok=True)
            data=PNG if size is None else PNG+b'\0'*(size-len(PNG))
            path.write_bytes(data)
            self.archive.complete(item,path,len(data),hashlib.sha256(data).hexdigest())
            keys.append(key)
        self.archive.finish_run(rid,'partial',{'username':user,'checked_at':'fixture','downloaded':count,'failed':failed,'status':'partial'})
        return keys

    def status(self,scope='guild:123'):
        return self.control.dispatch('GET','/v1/status',{'scope':[scope]}, {})

    def ack(self,event):
        self.control.dispatch('POST','/v1/ack',{}, {'id':event['id']})

    def test_combines_two_checks_at_ten_and_preserves_all_attachment_access(self):
        with self.clock(100000):
            self.add();first=self.stories(6)
            self.assertEqual(self.events(),[])
            self.assertEqual(self.status()['buffered_story_items'],6)
        with self.clock(100300):
            second=self.stories(4)
            events=self.events()
            self.assertEqual(len(events),1)
            event=events[0]
            self.assertTrue(event['body']['story_buffered'])
            self.assertEqual([m['key'] for m in event['body']['media']],first+second)
            for key in first+second:self.assertEqual(self.control.media_file(event['id'],key),PNG)
            self.assertEqual(self.events()[0]['id'],event['id'])
            self.assertEqual(self.archive.db.execute('SELECT COUNT(*) FROM discord_story_items').fetchone()[0],10)
            self.ack(event)
            self.assertEqual(self.events(),[])

    def test_reload_updates_active_timer_without_resetting_download_times(self):
        with self.clock(100000):
            self.add();self.stories(2)
            self.assertEqual(self.events(),[])
        before=[tuple(r) for r in self.archive.db.execute('SELECT key,downloaded_at FROM discord_story_items')]
        apply_reload({'usernames':['tester'],'story_notification_buffer_seconds':600},self.archive,self.control)
        self.assertEqual(self.control.story_buffer_seconds,600)
        self.assertEqual(self.archive.story_buffer_seconds,600)
        self.assertEqual(before,[tuple(r) for r in self.archive.db.execute('SELECT key,downloaded_at FROM discord_story_items')])
        with self.clock(100601):
            self.assertEqual(len(self.events()[0]['body']['media']),2)

    def test_reload_does_not_replay_partly_delivered_event(self):
        with self.clock(100000):
            self.add();self.stories(10)
            event=self.events()[0]
            self.control.dispatch('POST','/v1/delivered',{}, {'id':event['id'],'channel_id':'456'})
            apply_reload({'usernames':['tester'],'story_notification_buffer_seconds':0},self.archive,self.control)
            pending=self.events()[0]
            self.assertEqual(pending['id'],event['id'])
            self.assertEqual(pending['delivered_channels'],['456'])

    def test_fair_worker_buffers_all_stories_and_keeps_saved_items_quiet(self):
        from snaparchive.app import DEFAULTS
        from snaparchive.scheduler import FairScheduler
        from snaparchive.http import HTTPClient
        from test_priorities import fixture
        cfg={**DEFAULTS,'archive_dir':self.root,'usernames':['tester','other'],
             'request_delay_seconds':[0,0],'story_notification_buffer_seconds':1800}
        scheduler=FairScheduler(self.archive,HTTPClient((0,0),1),cfg,self.control)
        def discover(client,user,categories):return fixture(user,stories=12 if user=='tester' else 3,saved=4)
        def download(client,item,root):
            path=root/'media'/item.username/(item.key+'.png');path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(PNG)
            return path,len(PNG),hashlib.sha256(PNG).hexdigest()
        with self.clock(100000):self.add();self.add(username='other',channel_id='999')
        with patch('snaparchive.app.snapshot',discover),patch('snaparchive.app.download_item',download):
            for n in range(40):
                with self.clock(100001+n):scheduler.step()
        with self.clock(100050):
            events=self.events()
            media=[m for event in events for m in event['body'].get('media',[])]
            self.assertEqual(len(media),10)
            self.assertEqual({m['category'] for m in media},{'Stories'})
            self.assertEqual(len({m['key'] for m in media}),10)
            self.assertEqual(self.status()['buffered_story_items'],5)
            saved=[e for e in events if e['body'].get('kind')=='savedstories']
            self.assertEqual(sum(e['body']['saved_stories'] for e in saved),8)
            for event in events:self.ack(event)
            self.assertEqual(self.events(),[])

    def test_timeout_uses_first_download_not_ingestion_or_latest_arrival(self):
        with self.clock(100000):self.add();self.stories(1)
        with self.clock(100900):self.assertEqual(self.events(),[])
        with self.clock(101799):
            self.stories(2)
            self.assertEqual(self.events(),[])
        with self.clock(101800):
            events=self.events()
            self.assertEqual(len(events),1)
            self.assertEqual(len(events[0]['body']['media']),3)

    def test_deadline_flushes_a_completed_file_before_the_account_check_finishes(self):
        with self.clock(100000):
            self.add()
            rid=self.archive.start_run('tester')
            item=extract(props(),'tester').items[0]
            self.archive.discover([item])
            path=self.root/'media/tester/unfinished-check.png'
            path.parent.mkdir(parents=True,exist_ok=True)
            path.write_bytes(PNG)
            self.archive.complete(item,path,len(PNG),hashlib.sha256(PNG).hexdigest())
            self.assertEqual(self.events(),[])
        with self.clock(101800):
            event=self.events()[0]
            self.assertEqual(self.control.media_file(event['id'],item.key),PNG)
            self.assertEqual(self.archive.db.execute('SELECT status FROM runs WHERE id=?',(rid,)).fetchone()[0],'running')
            self.ack(event)
            self.archive.finish_run(rid,'partial',{'username':'tester','checked_at':'fixture','downloaded':1,'failed':0,'status':'partial'})
            self.assertEqual(self.events(),[])

    def test_eleventh_item_keeps_original_timer_after_first_ten_are_sent(self):
        with self.clock(100000):
            self.add();self.stories(11)
            first=self.events()[0]
            self.assertEqual(len(first['body']['media']),10)
            self.ack(first)
            self.assertEqual(self.events(),[])
            self.assertEqual(self.status()['buffered_story_items'],1)
        with self.clock(101800):self.assertEqual(len(self.events()[0]['body']['media']),1)

    def test_initial_active_story_check_uses_the_same_buffer_without_a_duplicate_bulk_summary(self):
        with self.clock(100000):
            self.add();self.stories(26)
            events=self.events()
            self.assertEqual([len(e['body']['media']) for e in events],[10,10])
            self.assertFalse(any(e['body']['bulk'] for e in events))
            for event in events:self.ack(event)
            self.assertEqual(self.events(),[])
        with self.clock(101800):self.assertEqual(len(self.events()[0]['body']['media']),6)

    def test_legacy_mixed_event_does_not_queue_saved_counts_twice_during_buffer_transfer(self):
        self.archive.story_buffer_seconds=0  # Reproduce a pre-buffer source event.
        with self.clock(100000):
            self.add();self.stories(1)
            event=self.archive.db.execute('SELECT * FROM discord_events').fetchone()
            body=json.loads(event['body']);body['saved_stories']=2
            with self.archive.db:self.archive.db.execute('UPDATE discord_events SET body=? WHERE id=?',(json.dumps(body),event['id']))
            self.control.dispatch('POST','/v1/saved-queue',{}, {'id':event['id'],'channel_id':'456'})
            self.assertEqual(self.events(),[])
            self.assertEqual(self.archive.db.execute('SELECT SUM(saved) FROM discord_saved_items').fetchone()[0],2)
            self.assertEqual(self.status()['buffered_story_items'],1)

    def test_partially_delivered_legacy_event_keeps_its_id_and_delivery_records(self):
        self.archive.story_buffer_seconds=0
        with self.clock(100000):
            self.add();self.stories(1)
            event=self.archive.db.execute('SELECT * FROM discord_events').fetchone()
            self.control.dispatch('POST','/v1/delivered',{}, {'id':event['id'],'channel_id':'456'})
            pending=self.events()[0]
            self.assertEqual(pending['id'],event['id'])
            self.assertEqual(pending['delivered_channels'],['456'])
            self.assertEqual(self.status()['buffered_story_items'],0)

    def test_size_limit_splits_earned_group_without_losing_any_of_ten_files(self):
        with self.clock(100000):
            self.add();self.stories(9,size=3*1024*1024)
            self.assertEqual(self.events(),[])
        with self.clock(100100):
            self.stories(1,size=3*1024*1024)
            events=self.events()
            self.assertEqual([len(e['body']['media']) for e in events],[8,2])
            self.assertEqual(sum(m['bytes'] for m in events[0]['body']['media']),24*1024*1024)
            self.assertEqual(sum(len(e['body']['media']) for e in events),10)

    def test_large_unattachable_files_wait_for_timeout_and_remain_archived(self):
        with self.clock(100000):
            self.add();keys=self.stories(1,size=21*1024*1024)
            self.assertEqual(self.events(),[])
        with self.clock(101800):
            event=self.events()[0]
            self.assertEqual(event['body']['media'][0]['key'],keys[0])
            self.assertTrue(self.archive.valid(keys[0],verify_hash=True))

    def test_accounts_and_server_scopes_do_not_combine_buffers(self):
        with self.clock(100000):
            self.add();self.add(scope='guild:222',channel_id='333')
            self.add(username='other')
            self.stories(6);self.stories(6,user='other')
            self.assertEqual(self.events(),[])
            self.assertEqual(self.status()['buffered_story_items'],12)
            self.assertEqual(self.status('guild:222')['buffered_story_items'],6)
        with self.clock(100100):
            self.stories(4)
            events=self.events()
            self.assertEqual({e['scope'] for e in events},{'guild:123','guild:222'})
            self.assertEqual({e['body']['username'] for e in events},{'tester'})
            self.assertEqual(self.status()['buffered_story_items'],6)

    def test_restart_backup_and_destination_change_keep_deadline_and_media(self):
        with self.clock(100000):
            self.add();self.stories(3);self.assertEqual(self.events(),[])
        snapshot=self.root/'buffer-backup.sqlite3'
        with sqlite3.connect(snapshot) as target:self.archive.db.backup(target)
        with sqlite3.connect(snapshot) as restored:
            self.assertEqual(restored.execute('PRAGMA integrity_check').fetchone()[0],'ok')
            self.assertEqual(restored.execute('SELECT MIN(downloaded_at),COUNT(*) FROM discord_story_items').fetchone(),(100000.0,3))
        restarted=Control(self.root,self.wake,self.stop,['tester'],story_buffer_seconds=1800)
        with self.clock(101000):
            self.add(channel_id='999')
            self.assertEqual(restarted.dispatch('GET','/v1/events',{}, {})['events'],[])
        with self.clock(101800):
            events=restarted.dispatch('GET','/v1/events',{}, {})['events']
            self.assertEqual(events[0]['channel_id'],'999')
            self.assertEqual(len(events[0]['body']['media']),3)
        restarted.close()

    def test_removing_watch_cancels_buffer_without_deleting_archived_files(self):
        with self.clock(100000):
            self.add();keys=self.stories(3);self.events()
            self.control.dispatch('DELETE','/v1/watch',{},self.ctx)
        with self.clock(101800):self.assertEqual(self.events(),[])
        self.assertEqual(self.archive.db.execute('SELECT COUNT(*) FROM discord_story_items').fetchone()[0],0)
        for key in keys:self.assertTrue(self.archive.valid(key,verify_hash=True))

    def test_check_errors_are_reported_while_story_media_waits(self):
        with self.clock(100000):
            self.add();self.stories(2,failed=1)
            events=self.events()
            self.assertEqual(len(events),1)
            self.assertEqual(events[0]['body']['kind'],'check_error')
            self.assertEqual(events[0]['body']['media'],[])
            self.assertEqual(events[0]['body']['failed'],1)
            self.assertEqual(self.status()['buffered_story_items'],2)

    def test_disabling_buffer_releases_existing_held_items(self):
        with self.clock(100000):
            self.add();self.stories(2);self.assertEqual(self.events(),[])
            self.control.story_buffer_seconds=0
            self.assertEqual(len(self.events()[0]['body']['media']),2)

    def test_default_three_hour_timer_holds_short_batches_and_releases_ten_immediately(self):
        default_control=Control(self.root,self.wake,self.stop,['tester'])
        self.assertEqual(default_control.story_buffer_seconds,10800)
        self.control.story_buffer_seconds=default_control.story_buffer_seconds
        self.archive.story_buffer_seconds=default_control.story_buffer_seconds
        default_control.close()
        with self.clock(100000):
            self.add();self.stories(2);self.assertEqual(self.events(),[])
        with self.clock(101800):self.assertEqual(self.events(),[])
        with self.clock(110799):self.assertEqual(self.events(),[])
        with self.clock(110800):
            self.assertEqual(len(self.events()[0]['body']['media']),2)
        with self.clock(120000):
            self.stories(10)
            self.assertEqual(len(self.events()[-1]['body']['media']),10)

    def test_custom_timer_configuration_accepts_zero_and_rejects_invalid_values(self):
        path=self.root/'config.json'
        path.write_text('{}')
        self.assertEqual(config(path)['story_notification_buffer_seconds'],10800)
        for value in [0,600,3600,10800]:
            path.write_text(json.dumps({'story_notification_buffer_seconds':value}))
            self.assertEqual(config(path)['story_notification_buffer_seconds'],value)
        for value in [-1,True,'1800',86401]:
            path.write_text(json.dumps({'story_notification_buffer_seconds':value}))
            with self.assertRaises(ValueError):config(path)

    @unittest.skipUnless(helpers.BRIDGE.is_file(),'Bridge module absent')
    def test_real_api_delivers_ten_cross_check_files_to_creator_and_story_mirror(self):
        token='d'*32
        self.control.start(token,'127.0.0.1',0)
        script=f"""
import {{createApi,deliverEvents}} from {json.dumps(helpers.BRIDGE.as_uri())};
const api=createApi({{SNAPARCHIVE_API_URL:'http://127.0.0.1:{self.control.server.server_port}',SNAPARCHIVE_API_TOKEN:'{token}'}});
const sent=[];
const client={{channels:{{fetch:async id=>({{id,guildId:'123',isTextBased:()=>true,send:async p=>{{
 if(p.files.length!==10 || !p.files.every(f=>Buffer.isBuffer(f.attachment))) throw new Error('Missing native attachments');
 if(!p.content.includes('Buffered Story update.')) throw new Error('Missing buffer label');
 sent.push(id);
}}}})}}}};
await deliverEvents({{client,api,env:{{SNAPARCHIVE_STORIES_CHANNEL_ID:'777'}}}});
console.log(JSON.stringify(sent));
"""
        with self.clock(100000):
            self.add();self.stories(6)
            result=subprocess.run(['node','--input-type=module','-e',script],capture_output=True,text=True,timeout=20)
            self.assertEqual(result.returncode,0,result.stderr)
            self.assertEqual(json.loads(result.stdout),[])
        with self.clock(100300):
            self.stories(4)
            result=subprocess.run(['node','--input-type=module','-e',script],capture_output=True,text=True,timeout=20)
            self.assertEqual(result.returncode,0,result.stderr)
            self.assertEqual(json.loads(result.stdout),['456','777'])
            self.assertEqual(self.events(),[])
