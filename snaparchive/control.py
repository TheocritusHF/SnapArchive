"""Private Discord bridge API. State is included in archive.sqlite3 backups."""
from contextlib import closing
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit, parse_qs
import hashlib
import hmac
import json
import os
import re
import sqlite3
import threading
import time

from .archive import now
from .extract import username
from .http import PUBLIC_PROFILE_HOST
from .scheduler import active_profile_pause

ATTACHMENT_LIMIT = 20 * 1024 * 1024
MESSAGE_ATTACHMENT_BUDGET = 24 * 1024 * 1024

SCHEMA = """
CREATE TABLE IF NOT EXISTS discord_watches (
 scope TEXT NOT NULL, username TEXT NOT NULL, channel_id TEXT NOT NULL,
 created_by TEXT NOT NULL, created_at TEXT NOT NULL, PRIMARY KEY(scope,username));
CREATE TABLE IF NOT EXISTS discord_checks (
 id INTEGER PRIMARY KEY, scope TEXT NOT NULL, username TEXT NOT NULL,
 requested_at TEXT NOT NULL, completed_at TEXT);
CREATE TABLE IF NOT EXISTS discord_events (
 id INTEGER PRIMARY KEY, run_id INTEGER NOT NULL, scope TEXT NOT NULL,
 username TEXT NOT NULL, channel_id TEXT NOT NULL, body TEXT NOT NULL,
 created_at TEXT NOT NULL, delivered_at TEXT, retry_after REAL NOT NULL DEFAULT 0);
CREATE INDEX IF NOT EXISTS discord_events_pending ON discord_events(delivered_at,id);
CREATE TABLE IF NOT EXISTS discord_deliveries (
 event_id INTEGER NOT NULL, channel_id TEXT NOT NULL, sent_at TEXT NOT NULL,
 PRIMARY KEY(event_id,channel_id));
CREATE TABLE IF NOT EXISTS discord_quality_windows (
 channel_id TEXT PRIMARY KEY, scope TEXT NOT NULL, next_due REAL NOT NULL);
CREATE TABLE IF NOT EXISTS discord_quality_items (
 event_id INTEGER NOT NULL, channel_id TEXT NOT NULL, username TEXT NOT NULL,
 upgraded INTEGER NOT NULL, batch_id INTEGER, PRIMARY KEY(event_id,channel_id));
CREATE TABLE IF NOT EXISTS discord_quality_batches (
 id INTEGER PRIMARY KEY, channel_id TEXT NOT NULL, scope TEXT NOT NULL,
 body TEXT NOT NULL, created_at TEXT NOT NULL, sent_at TEXT, retry_after REAL NOT NULL DEFAULT 0);
CREATE UNIQUE INDEX IF NOT EXISTS discord_quality_active ON discord_quality_batches(channel_id) WHERE sent_at IS NULL;
CREATE TABLE IF NOT EXISTS discord_saved_items (
 event_id INTEGER NOT NULL, channel_id TEXT NOT NULL, username TEXT NOT NULL,
 saved INTEGER NOT NULL, spotlight INTEGER NOT NULL, batch_id INTEGER, PRIMARY KEY(event_id,channel_id));
CREATE TABLE IF NOT EXISTS discord_story_items (
 id INTEGER PRIMARY KEY, scope TEXT NOT NULL, username TEXT NOT NULL,
 channel_id TEXT NOT NULL, key TEXT NOT NULL, item TEXT NOT NULL,
 downloaded_at REAL NOT NULL, run_id INTEGER NOT NULL, batch_id INTEGER,
 UNIQUE(scope,username,key));
CREATE INDEX IF NOT EXISTS discord_story_pending ON discord_story_items(batch_id,scope,username,channel_id);
"""


def initialize(db):
    db.executescript(SCHEMA)


def accounts(db, configured):
    return list(dict.fromkeys([*configured, *(r[0] for r in db.execute(
        'SELECT DISTINCT username FROM discord_watches ORDER BY username'))]))


def notification_download_time(db, row):
    """An upgraded file is new media only if its retained source was new."""
    upgrade = db.execute("SELECT details FROM photo_upgrades WHERE key=? AND target_path=? AND status='completed' ORDER BY id DESC LIMIT 1",
                         (row['key'], row['path'])).fetchone()
    if upgrade:
        source_time = json.loads(upgrade['details']).get('source_downloaded_at')
        if isinstance(source_time, str) and source_time:
            return source_time
    return row['downloaded_at']


def pending_event_body(db, row):
    """Remove old upgraded attachments from events queued by earlier versions."""
    body = json.loads(row['body'])
    started = db.execute('SELECT started_at FROM runs WHERE id=?', (row['run_id'],)).fetchone()[0]
    original = body.get('media') or []
    kept = []
    for item in original:
        media = db.execute('SELECT key,path,downloaded_at FROM media WHERE key=?', (item['key'],)).fetchone()
        if media is None or notification_download_time(db, media) >= started:
            kept.append(item)
    if len(kept) != len(original):
        body['media'] = kept
        body['categories'] = sorted({item['category'] for item in kept})
        if not kept:
            body['obsolete_upgrade_batch'] = True
    # Convert still-pending attachment notifications created by older versions.
    saved = [item for item in kept if item['category']=='SavedStories']
    saved_count = len(saved)
    spotlight_count = sum(item['category']=='Spotlight' for item in kept)
    counts = dict(body.get('category_counts') or {})
    if body.get('bulk') and body.get('downloaded',0)>0:
        saved_count = counts.get('SavedStories',0)
        spotlight_count = counts.get('Spotlight',0)
    if saved_count or spotlight_count:
        body['saved_stories'] = saved_count
        body['spotlight'] = spotlight_count
        body['media'] = [item for item in kept if item['category']=='Stories']
        body['categories'] = [category for category in body.get('categories',[]) if category=='Stories']
        if not body['media'] and not body['categories']:
            body['kind'] = 'savedstories'
    if counts.get('SavedStories') or counts.get('Spotlight'):
        body['downloaded'] = max(0,body['downloaded']-counts.get('SavedStories',0)-counts.get('Spotlight',0))
        counts['SavedStories'] = 0
        counts['Spotlight'] = 0
        body['category_counts'] = counts
    return body


def story_item(db, row):
    item=json.loads(row['item'])
    current=db.execute("SELECT path,bytes FROM media WHERE key=? AND status='completed'",(row['key'],)).fetchone()
    if current:
        item.update(filename=Path(current['path']).name,bytes=current['bytes'])
    return item


def buffer_completed_story(db, run_id, item, path, size, current_categories):
    """Register an actual Story at download commit, without waiting for backfill."""
    if 'Stories' not in current_categories.get(item.key,set()):
        return
    started=db.execute('SELECT started_at FROM runs WHERE id=?',(run_id,)).fetchone()[0]
    for watch in db.execute('SELECT * FROM discord_watches WHERE username=?',(item.username,)).fetchall():
        if watch['created_at']>started:
            continue
        metadata={'key':item.key,'filename':Path(path).name,'bytes':size,'category':'Stories'}
        source=db.execute('SELECT key,path,downloaded_at FROM media WHERE key=?',(item.key,)).fetchone()
        downloaded=datetime.fromisoformat(notification_download_time(db,source)).timestamp()
        db.execute('INSERT OR IGNORE INTO discord_story_items(scope,username,channel_id,key,item,downloaded_at,run_id) VALUES(?,?,?,?,?,?,?)',
                   (watch['scope'],item.username,watch['channel_id'],item.key,json.dumps(metadata),downloaded,run_id))


def prepare_story_events(db, seconds):
    """Transfer fresh events into a durable buffer and release eligible groups."""
    timestamp=time.time()
    error_groups=set()
    if seconds:
        for event in db.execute('SELECT * FROM discord_events WHERE delivered_at IS NULL ORDER BY id').fetchall():
            body=pending_event_body(db,event)
            if body.get('bulk') or body.get('story_buffered') or body.get('obsolete_upgrade_batch'):
                continue
            stories=[m for m in body.get('media',[]) if m['category']=='Stories']
            if not stories or db.execute('SELECT 1 FROM discord_deliveries WHERE event_id=?',(event['id'],)).fetchone():
                continue  # Preserve already-partially-delivered events and their retry records.
            for item in stories:
                source=db.execute('SELECT key,path,downloaded_at FROM media WHERE key=?',(item['key'],)).fetchone()
                downloaded=datetime.fromisoformat(notification_download_time(db,source) if source else event['created_at']).timestamp()
                db.execute('INSERT OR IGNORE INTO discord_story_items(scope,username,channel_id,key,item,downloaded_at,run_id) VALUES(?,?,?,?,?,?,?)',
                           (event['scope'],event['username'],event['channel_id'],item['key'],json.dumps(item),downloaded,event['run_id']))
            # Legacy mixed events must retain their daily counts and check errors.
            if (body.get('saved_stories') or body.get('spotlight')) and not db.execute(
                    'SELECT 1 FROM discord_saved_items WHERE event_id=? AND channel_id=?',(event['id'],event['channel_id'])).fetchone():
                daily=dict(body,kind='savedstories',media=[],categories=[],category_counts={},downloaded=0,
                           failed=0,upgrade_failed=0,upgraded=0,bulk=False,batch=1,batches=1)
                db.execute('INSERT INTO discord_events(run_id,scope,username,channel_id,body,created_at) VALUES(?,?,?,?,?,?)',
                           (event['run_id'],event['scope'],event['username'],event['channel_id'],json.dumps(daily),now()))
            error_group=(event['run_id'],event['scope'],event['username'])
            if (body.get('failed') or body.get('upgrade_failed') or body.get('status')=='failed') and error_group not in error_groups:
                error_groups.add(error_group)
                notice=dict(body,kind='check_error',media=[],categories=[],category_counts={},downloaded=0,
                            saved_stories=0,spotlight=0,upgraded=0,bulk=False,batch=1,batches=1)
                db.execute('INSERT INTO discord_events(run_id,scope,username,channel_id,body,created_at) VALUES(?,?,?,?,?,?)',
                           (event['run_id'],event['scope'],event['username'],event['channel_id'],json.dumps(notice),now()))
            db.execute('UPDATE discord_events SET delivered_at=? WHERE id=?',(now(),event['id']))

    groups=db.execute('SELECT DISTINCT scope,username,channel_id FROM discord_story_items WHERE batch_id IS NULL').fetchall()
    for group in groups:
        rows=db.execute('SELECT * FROM discord_story_items WHERE batch_id IS NULL AND scope=? AND username=? AND channel_id=? ORDER BY downloaded_at,id',
                        (group['scope'],group['username'],group['channel_id'])).fetchall()
        entries=[(row,story_item(db,row)) for row in rows]
        expired=timestamp>=rows[0]['downloaded_at']+seconds
        while entries:
            eligible=sum(item['bytes']<=ATTACHMENT_LIMIT for _,item in entries)
            if eligible<10 and not expired:
                break
            logical=[]
            attached=0
            while entries and attached<10:
                entry=entries.pop(0)
                logical.append(entry)
                attached+=entry[1]['bytes']<=ATTACHMENT_LIMIT
            # Release each earned ten-file group; Discord size limits may split it.
            chunks=[]
            chunk=[]
            size=0
            for entry in logical:
                weight=entry[1]['bytes'] if entry[1]['bytes']<=ATTACHMENT_LIMIT else 0
                if chunk and size+weight>MESSAGE_ATTACHMENT_BUDGET:
                    chunks.append(chunk)
                    chunk=[]
                    size=0
                chunk.append(entry)
                size+=weight
            if chunk:
                chunks.append(chunk)
            for chunk in chunks:
                items=[item for _,item in chunk]
                body={'username':group['username'],'kind':'media','story_buffered':True,
                      'downloaded':len(items),'failed':0,'status':'checked','upgraded':0,'upgrade_failed':0,
                      'bulk':False,'batch':1,'batches':1,'media':items,'categories':['Stories'],
                      'category_counts':{'Stories':len(items)},'checked_at':now()}
                run_id=min(row['run_id'] for row,_ in chunk)
                event_id=db.execute('INSERT INTO discord_events(run_id,scope,username,channel_id,body,created_at) VALUES(?,?,?,?,?,?)',
                                    (run_id,group['scope'],group['username'],group['channel_id'],json.dumps(body),now())).lastrowid
                db.executemany('UPDATE discord_story_items SET batch_id=? WHERE id=?',[(event_id,row['id']) for row,_ in chunk])


def enqueue_run(db, run_id, summary, current_categories=None, story_buffer=False):
    """Called within the same transaction that completes the archive run."""
    if summary['status']=='interrupted':
        return  # Pending manual checks survive shutdown and resume on restart.
    user = summary['username']
    watches = db.execute('SELECT * FROM discord_watches WHERE username=?', (user,)).fetchall()
    if not watches:
        return
    started = db.execute('SELECT started_at FROM runs WHERE id=?', (run_id,)).fetchone()[0]
    manual = db.execute('SELECT DISTINCT scope FROM discord_checks WHERE username=? AND completed_at IS NULL AND requested_at<=?',
                        (user,started)).fetchall()
    manual_scopes = {r[0] for r in manual}
    upgrades = summary.get('photo_upgrades') or {}
    meaningful = (summary['downloaded'] or summary['failed'] or summary['status'] == 'failed'
                  or upgrades.get('upgraded') or upgrades.get('failed') or upgrades.get('original_invalid'))
    media = []
    prior = db.execute("SELECT COUNT(*) FROM media WHERE username=? AND status='completed' AND downloaded_at<?",(user,started)).fetchone()[0]
    rows = db.execute("SELECT key,path,bytes,sha256,metadata,downloaded_at FROM media WHERE username=? AND status='completed' AND downloaded_at>=? ORDER BY downloaded_at,key", (user,started)).fetchall()
    for row in rows:
        if notification_download_time(db, row) < started:
            prior += 1
            continue
        item = json.loads(row['metadata'])
        category = item['category']
        seen_categories = (current_categories or {}).get(row['key'],set())
        if 'Stories' in seen_categories:
            category = 'Stories'
        elif 'SavedStories' in seen_categories:
            category = 'SavedStories'
        media.append({'key': row['key'], 'filename': Path(row['path']).name,
                      'bytes': row['bytes'], 'category': category})
    saved = [item for item in media if item['category']=='SavedStories']
    spotlight = [item for item in media if item['category']=='Spotlight']
    media = [item for item in media if item['category']=='Stories']
    # Saved Stories have one daily count event, regardless of backfill size.
    # First immediate-media backfills are summarized rather than flooding Discord.
    bulk = len(media) > 20 and not prior and not story_buffer
    batches = []
    if media and not bulk:
        for category in ('Stories','SavedStories','Spotlight'):
            grouped=[m for m in media if m['category']==category]
            batch=[]
            size=0
            for item in grouped:
                if batch and (len(batch)>=10 or size+item['bytes']>MESSAGE_ATTACHMENT_BUDGET):
                    batches.append(batch)
                    batch=[]
                    size=0
                batch.append(item)
                size+=item['bytes']
            if batch:
                batches.append(batch)
    else:
        batches=[[]]
    for watch in watches:
        if not meaningful and watch['scope'] not in manual_scopes:
            continue
        # A subscription created mid-download does not replay that in-progress run.
        if watch['created_at'] > started and watch['scope'] not in manual_scopes:
            continue
        result_needed = (media or summary['failed'] or summary['status']=='failed'
                         or upgrades.get('failed') or upgrades.get('original_invalid')
                         or (watch['scope'] in manual_scopes and not saved and not spotlight and not upgrades.get('upgraded')))
        event_batches=[(batch,False) for batch in batches] if result_needed else []
        if upgrades.get('upgraded'):
            event_batches.append(([],True))
        for index, (batch,quality_only) in enumerate(event_batches):
            body = {'username': user, 'downloaded': max(0,summary['downloaded']-len(saved)-len(spotlight)),
                    'failed': summary['failed'], 'status': summary['status'],
                    'upgraded': upgrades.get('upgraded', 0), 'upgrade_failed': upgrades.get('failed', 0),
                    'bulk': bulk, 'batch': index+1, 'batches': len(batches), 'media': batch,
                    'checked_at': summary['checked_at'], 'error': summary.get('error')}
            body['discovery']=summary.get('discovery')
            body['downloads']=summary.get('downloads')
            body['categories']=sorted({m['category'] for m in media}) if bulk else sorted({m['category'] for m in batch})
            body['category_counts']={category:sum(m['category']==category for m in media) for category in ('Stories','SavedStories','Spotlight')}
            body['kind']='quality' if quality_only else 'media'
            if quality_only:
                body.update(downloaded=0,failed=0,bulk=False,batch=1,batches=1,categories=[])
            else:
                body['upgraded']=0
                if media:
                    body['upgrade_failed']=0
            db.execute('INSERT INTO discord_events(run_id,scope,username,channel_id,body,created_at) VALUES(?,?,?,?,?,?)',
                       (run_id, watch['scope'], user, watch['channel_id'], json.dumps(body), now()))
        if saved or spotlight:
            body = {'username':user,'kind':'savedstories','saved_stories':len(saved),'spotlight':len(spotlight),
                    'downloaded':0,'failed':0,'status':summary['status'],'upgraded':0,
                    'upgrade_failed':0,'bulk':False,'batch':1,'batches':1,'media':[],
                    'categories':[],'category_counts':{},'checked_at':summary['checked_at']}
            db.execute('INSERT INTO discord_events(run_id,scope,username,channel_id,body,created_at) VALUES(?,?,?,?,?,?)',
                       (run_id,watch['scope'],user,watch['channel_id'],json.dumps(body),now()))
    db.execute('UPDATE discord_checks SET completed_at=? WHERE username=? AND completed_at IS NULL AND requested_at<=?', (now(), user,started))


def valid_scope(value):
    if not isinstance(value, str) or not re.fullmatch(r'(?:guild|dm):[0-9]{1,22}', value):
        raise ValueError('Invalid Discord scope')
    return value


def snowflake(value):
    if not isinstance(value, str) or not re.fullmatch(r'[0-9]{1,22}', value):
        raise ValueError('Invalid Discord ID')
    return value


def digest_items(db, channel, batch=None):
    return db.execute('SELECT event_id,username,upgraded,0 AS saved,0 AS spotlight FROM discord_quality_items WHERE channel_id=? AND batch_id IS ? '
                      'UNION ALL SELECT event_id,username,0 AS upgraded,saved,spotlight FROM discord_saved_items WHERE channel_id=? AND batch_id IS ? ORDER BY event_id',
                      (channel,batch,channel,batch)).fetchall()


def digest_summary(items):
    totals={}
    for item in items:
        total=totals.setdefault(item['username'],{'upgraded':0,'saved_stories':0,'spotlight':0})
        total['upgraded']+=item['upgraded']
        total['saved_stories']+=item['saved']
        total['spotlight']+=item['spotlight']
    return {'total_upgraded':sum(total['upgraded'] for total in totals.values()),
            'total_saved_stories':sum(total['saved_stories'] for total in totals.values()),
            'total_spotlight':sum(total['spotlight'] for total in totals.values()),
            'accounts':[{'username':user,**total} for user,total in sorted(totals.items())],
            'interval_hours':24,'originals_retained':True}


def cancel_watch_digests(db, scope, user):
    """Remove one watch from queued summaries and rebuild unsent batches in place."""
    affected=set()
    for table in ('discord_quality_items','discord_saved_items'):
        selected=f"""FROM {table} AS item
                     WHERE item.username=? AND item.channel_id IN
                       (SELECT channel_id FROM discord_quality_windows WHERE scope=?)
                     AND (item.batch_id IS NULL OR item.batch_id IN
                       (SELECT id FROM discord_quality_batches WHERE scope=? AND sent_at IS NULL))"""
        args=(user,scope,scope)
        affected.update((r[0],r[1]) for r in db.execute('SELECT channel_id,batch_id '+selected,args) if r[1] is not None)
        db.execute('DELETE '+selected,args)
    for channel,batch in sorted(affected):
        items=digest_items(db,channel,batch)
        summary=digest_summary(items)
        # Keep an empty tombstone so a stale receipt cannot be reused for a new batch.
        if not items:
            summary['cancelled']=True
        db.execute('UPDATE discord_quality_batches SET body=?,sent_at=? WHERE id=? AND sent_at IS NULL',
                   (json.dumps(summary),None if items else now(),batch))


def reconcile_removed_watch_digests(db):
    for row in db.execute("""SELECT DISTINCT scope,username FROM (
          SELECT w.scope,i.username,i.batch_id FROM discord_quality_items i JOIN discord_quality_windows w USING(channel_id)
          UNION ALL
          SELECT w.scope,i.username,i.batch_id FROM discord_saved_items i JOIN discord_quality_windows w USING(channel_id)
        ) AS pending
        WHERE (batch_id IS NULL OR batch_id IN (SELECT id FROM discord_quality_batches WHERE sent_at IS NULL))
          AND NOT EXISTS (SELECT 1 FROM discord_watches w WHERE w.scope=pending.scope AND w.username=pending.username)""").fetchall():
        cancel_watch_digests(db,*row)


class Control:
    def __init__(self, root, wake, stop, configured, story_buffer_seconds=10800, runtime=None):
        self.root = Path(root).resolve()
        self.wake, self.stop = wake, stop
        self.configured = tuple(configured)
        self.server = None
        self.story_buffer_seconds=story_buffer_seconds
        self.runtime=runtime

    def connect(self):
        db = sqlite3.connect(self.root / 'archive.sqlite3', timeout=30)
        db.row_factory = sqlite3.Row
        return db

    def dispatch(self, method, path, query, body):
        if path=='/v1/capabilities' and method=='GET':
            from . import __version__
            return {'api_version':1,'application_version':__version__,
                    'capabilities':['watches','checks','status','health','story_buffer','daily_summaries','destination_receipts'],
                    'limits':{'attachments':10,'attachment_bytes':ATTACHMENT_LIMIT,'message_bytes':MESSAGE_ATTACHMENT_BUDGET}}
        if path=='/v1/health' and method=='GET':
            return self.runtime.snapshot() if self.runtime else {'ready':False,'healthy':False,'state':'untracked'}
        with closing(self.connect()) as db, db:
            if path == '/v1/watch':
                scope = valid_scope(body.get('scope') if method != 'GET' else query.get('scope', [''])[0])
                if method == 'GET':
                    return {'watches': [dict(r) for r in db.execute('SELECT username,channel_id,created_at FROM discord_watches WHERE scope=? ORDER BY username', (scope,))]}
                user = username(body.get('username', ''))
                if method == 'POST':
                    channel = snowflake(body.get('channel_id'))
                    creator = snowflake(body.get('created_by'))
                    if db.execute('SELECT COUNT(DISTINCT username) FROM discord_watches').fetchone()[0] >= 50 and not db.execute('SELECT 1 FROM discord_watches WHERE username=?', (user,)).fetchone():
                        raise ValueError('Watch limit reached (50 accounts)')
                    db.execute('INSERT INTO discord_watches VALUES(?,?,?,?,?) ON CONFLICT(scope,username) DO UPDATE SET channel_id=excluded.channel_id',
                               (scope, user, channel, creator, now()))
                    db.execute('UPDATE discord_events SET channel_id=?,retry_after=0 WHERE scope=? AND username=? AND delivered_at IS NULL', (channel,scope,user))
                    db.execute('UPDATE discord_story_items SET channel_id=? WHERE scope=? AND username=? AND (batch_id IS NULL OR batch_id IN (SELECT id FROM discord_events WHERE delivered_at IS NULL))',(channel,scope,user))
                    pending = db.execute('SELECT 1 FROM discord_checks WHERE scope=? AND username=? AND completed_at IS NULL', (scope,user)).fetchone()
                    if not pending:
                        db.execute('INSERT INTO discord_checks(scope,username,requested_at) VALUES(?,?,?)', (scope,user,now()))
                    db.commit()
                    self.wake.set()
                    return {'username': user, 'watching': True, 'check_queued': True}
                if method == 'DELETE':
                    removed = db.execute('DELETE FROM discord_watches WHERE scope=? AND username=?', (scope,user)).rowcount
                    cancel_watch_digests(db,scope,user)
                    db.execute('DELETE FROM discord_checks WHERE scope=? AND username=? AND completed_at IS NULL', (scope,user))
                    db.execute('DELETE FROM discord_story_items WHERE scope=? AND username=? AND (batch_id IS NULL OR batch_id NOT IN (SELECT id FROM discord_events WHERE delivered_at IS NOT NULL))',(scope,user))
                    # Reserve old event IDs so partially delivered receipts never apply to new watches.
                    db.execute('UPDATE discord_events SET delivered_at=? WHERE scope=? AND username=? AND delivered_at IS NULL', (now(),scope,user))
                    return {'username': user, 'removed': bool(removed), 'still_configured': user in self.configured}
            if path == '/v1/check' and method == 'POST':
                scope, user = valid_scope(body.get('scope')), username(body.get('username', ''))
                if not db.execute('SELECT 1 FROM discord_watches WHERE scope=? AND username=?', (scope,user)).fetchone():
                    raise ValueError('Add this account to your Snapchat watches first')
                row = db.execute('SELECT id FROM discord_checks WHERE scope=? AND username=? AND completed_at IS NULL', (scope,user)).fetchone()
                if not row:
                    request_id = db.execute('INSERT INTO discord_checks(scope,username,requested_at) VALUES(?,?,?)', (scope,user,now())).lastrowid
                else:
                    request_id = row[0]
                db.commit()
                self.wake.set()
                return {'queued': True, 'request_id': request_id, 'username': user}
            if path == '/v1/status' and method == 'GET':
                scope = valid_scope(query.get('scope', [''])[0])
                watches = db.execute('SELECT username FROM discord_watches WHERE scope=? ORDER BY username', (scope,)).fetchall()
                worker_tables={r[0] for r in db.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' AND name IN ('worker_accounts','worker_tasks','worker_access_pauses')")}
                health=self.runtime.snapshot() if self.runtime else {'state':'untracked'}
                retry_at=active_profile_pause(db,time.time()) if 'worker_access_pauses' in worker_tables else None
                last_success=db.execute('SELECT MAX(last_discovery) FROM worker_accounts').fetchone()[0] if 'worker_accounts' in worker_tables else None
                discovery_access={'paused':retry_at is not None,
                                  'last_successful_discovery':last_success or health.get('last_successful_discovery')}
                if retry_at is not None:
                    discovery_access.update(host=PUBLIC_PROFILE_HOST,http_status=403,retry_at=retry_at)
                result = []
                for watch in watches:
                    user = watch[0]
                    last = db.execute('SELECT finished_at,status,summary FROM runs WHERE username=? ORDER BY id DESC LIMIT 1', (user,)).fetchone()
                    count = db.execute("SELECT COUNT(*) FROM media WHERE username=? AND status='completed'", (user,)).fetchone()[0]
                    result.append({'username':user, 'archived':count, 'last_run':dict(last) if last else None})
                    result[-1]['buffered_stories']=db.execute('SELECT COUNT(*) FROM discord_story_items WHERE scope=? AND username=? AND batch_id IS NULL',(scope,user)).fetchone()[0]
                    if last and last['summary']:
                        details=json.loads(last['summary'])
                        result[-1].update(discovery=details.get('discovery'),history=details.get('history'),downloads=details.get('downloads'))
                    if 'worker_tasks' in worker_tables:
                        result[-1]['work_queue']=[dict(r) for r in db.execute('SELECT kind,COUNT(*) AS count FROM worker_tasks WHERE username=? GROUP BY kind',(user,))]
                    if 'worker_accounts' in worker_tables:
                        scheduled=db.execute('SELECT last_discovery,last_error,next_due,snapshot FROM worker_accounts WHERE username=?',(user,)).fetchone()
                        if scheduled:
                            result[-1]['next_discovery_at']=scheduled['next_due']
                            if scheduled['last_error']:
                                result[-1]['discovery']={'outcome':'failed','error':scheduled['last_error']}
                            elif scheduled['last_discovery']:
                                result[-1]['discovery']={'outcome':'succeeded','checked_at':scheduled['last_discovery']}
                            if scheduled['snapshot']:
                                result[-1]['history']=json.loads(scheduled['snapshot']).get('history')
                    result[-1]['quality_cooldowns']=db.execute('SELECT COUNT(*) FROM photo_quality_checks c JOIN media m ON m.key=c.key WHERE m.username=? AND c.next_check_at>?',(user,now())).fetchone()[0]
                    oldest=db.execute('SELECT MIN(downloaded_at) FROM discord_story_items WHERE scope=? AND username=? AND batch_id IS NULL',(scope,user)).fetchone()[0]
                    result[-1]['oldest_story_due_at']=oldest+self.story_buffer_seconds if oldest is not None else None
                return {'watcher_running': not self.stop.is_set(), 'accounts':result,
                        'worker_health':health,'discovery_access':discovery_access,
                        'story_buffer_seconds':self.story_buffer_seconds,
                        'buffered_story_items':db.execute('SELECT COUNT(*) FROM discord_story_items WHERE scope=? AND batch_id IS NULL',(scope,)).fetchone()[0],
                        'queued_quality_upgrades':db.execute('SELECT COALESCE(SUM(upgraded),0) FROM (SELECT i.event_id,MAX(i.upgraded) AS upgraded FROM discord_quality_items i JOIN discord_quality_windows w ON w.channel_id=i.channel_id LEFT JOIN discord_quality_batches b ON b.id=i.batch_id WHERE w.scope=? AND (i.batch_id IS NULL OR b.sent_at IS NULL) GROUP BY i.event_id)',(scope,)).fetchone()[0],
                        'queued_saved_stories':db.execute('SELECT COALESCE(SUM(i.saved),0) FROM discord_saved_items i JOIN discord_quality_windows w ON w.channel_id=i.channel_id LEFT JOIN discord_quality_batches b ON b.id=i.batch_id WHERE w.scope=? AND (i.batch_id IS NULL OR b.sent_at IS NULL)',(scope,)).fetchone()[0],
                        'queued_spotlight':db.execute('SELECT COALESCE(SUM(i.spotlight),0) FROM discord_saved_items i JOIN discord_quality_windows w ON w.channel_id=i.channel_id LEFT JOIN discord_quality_batches b ON b.id=i.batch_id WHERE w.scope=? AND (i.batch_id IS NULL OR b.sent_at IS NULL)',(scope,)).fetchone()[0],
                        'pending_notifications':db.execute('SELECT COUNT(*) FROM discord_events WHERE scope=? AND delivered_at IS NULL',(scope,)).fetchone()[0]}
            if path == '/v1/events' and method == 'GET':
                db.execute('BEGIN IMMEDIATE')
                prepare_story_events(db,self.story_buffer_seconds)
                return {'events':[{'id':r['id'], 'scope':r['scope'], 'channel_id':r['channel_id'], 'body':pending_event_body(db,r),
                                  'delivered_channels':[d[0] for d in db.execute('SELECT channel_id FROM discord_deliveries WHERE event_id=?',(r['id'],))]}
                                  for r in db.execute("SELECT * FROM discord_events WHERE delivered_at IS NULL AND retry_after<=CAST(strftime('%s','now') AS INTEGER) ORDER BY id LIMIT 10")]}
            if path == '/v1/saved-queue' and method == 'POST':
                event_id=body.get('id')
                channel=snowflake(body.get('channel_id'))
                if type(event_id) is not int or event_id<1:
                    raise ValueError('Invalid event ID')
                event=db.execute('SELECT * FROM discord_events WHERE id=? AND delivered_at IS NULL',(event_id,)).fetchone()
                if not event or channel!=event['channel_id']:
                    raise ValueError('Saved Stories belong only in the subscribed creator channel')
                summary=pending_event_body(db,event)
                count=summary.get('saved_stories',0)
                spotlight_count=summary.get('spotlight',0)
                if type(count) is not int or type(spotlight_count) is not int or min(count,spotlight_count)<0 or count+spotlight_count<1:
                    raise ValueError('No new Saved Stories or Spotlight in this event')
                scope=event['scope']
                if scope.startswith('dm:') and channel!=scope[3:]:
                    raise ValueError('Digest must remain in the subscribed DM')
                existing=db.execute('SELECT scope FROM discord_quality_windows WHERE channel_id=?',(channel,)).fetchone()
                if existing and existing[0]!=scope:
                    raise ValueError('Digest channel scope differs')
                db.execute('INSERT OR IGNORE INTO discord_quality_windows VALUES(?,?,?)',(channel,scope,time.time()+86400))
                db.execute('INSERT OR IGNORE INTO discord_saved_items VALUES(?,?,?,?,?,NULL)',(event_id,channel,event['username'],count,spotlight_count))
                return {'queued':True,'digest_interval_hours':24}
            if path == '/v1/quality-queue' and method == 'POST':
                event_id=body.get('id')
                channel=snowflake(body.get('channel_id'))
                if type(event_id) is not int or event_id<1:
                    raise ValueError('Invalid event ID')
                event=db.execute('SELECT scope,body FROM discord_events WHERE id=? AND delivered_at IS NULL',(event_id,)).fetchone()
                if not event:
                    raise ValueError('A pending upgrade event is required')
                if event['scope'].startswith('dm:') and channel!=event['scope'][3:]:
                    raise ValueError('Digest must remain in the subscribed DM')
                summary=json.loads(event['body'])
                upgraded=summary.get('upgraded',0)
                if type(upgraded) is not int or upgraded<1 or summary.get('media'):
                    raise ValueError('Only successful quality upgrades belong in the digest')
                scope=event['scope']
                existing=db.execute('SELECT scope FROM discord_quality_windows WHERE channel_id=?',(channel,)).fetchone()
                if existing and existing[0]!=scope:
                    raise ValueError('Digest channel scope differs')
                db.execute('INSERT OR IGNORE INTO discord_quality_windows VALUES(?,?,?)',(channel,scope,time.time()+86400))
                db.execute('INSERT OR IGNORE INTO discord_quality_items VALUES(?,?,?,?,NULL)',(event_id,channel,summary['username'],upgraded))
                # Scheduling and destination acknowledgment are committed together.
                db.execute('INSERT OR IGNORE INTO discord_deliveries VALUES(?,?,?)',(event_id,channel,now()))
                return {'queued':True,'digest_interval_hours':24}
            if path == '/v1/quality-digests' and method == 'GET':
                if 'only' in query:
                    choice=query['only']
                    if len(choice)!=1 or not re.fullmatch(r'[1-9][0-9]{0,17}',choice[0]):
                        raise ValueError('Invalid digest ID')
                    row=db.execute('SELECT * FROM discord_quality_batches WHERE id=? AND sent_at IS NULL AND retry_after<=?',
                                   (int(choice[0]),time.time())).fetchone()
                    return {'digests':([{'id':row['id'],'channel_id':row['channel_id'],'scope':row['scope'],'body':json.loads(row['body'])}] if row else [])}
                db.execute('BEGIN IMMEDIATE')
                timestamp=time.time()
                for window in db.execute('SELECT * FROM discord_quality_windows WHERE next_due<=?',(timestamp,)).fetchall():
                    channel=window['channel_id']
                    if db.execute('SELECT 1 FROM discord_quality_batches WHERE channel_id=? AND sent_at IS NULL',(channel,)).fetchone():
                        continue
                    items=digest_items(db,channel)
                    if not items:
                        continue
                    summary=digest_summary(items)
                    batch_id=db.execute('INSERT INTO discord_quality_batches(channel_id,scope,body,created_at) VALUES(?,?,?,?)',
                                        (channel,window['scope'],json.dumps(summary),now())).lastrowid
                    db.execute('UPDATE discord_quality_items SET batch_id=? WHERE channel_id=? AND batch_id IS NULL',(batch_id,channel))
                    db.execute('UPDATE discord_saved_items SET batch_id=? WHERE channel_id=? AND batch_id IS NULL',(batch_id,channel))
                return {'digest_refresh':True,'digests':[{'id':r['id'],'channel_id':r['channel_id'],'scope':r['scope'],'body':json.loads(r['body'])}
                                   for r in db.execute('SELECT * FROM discord_quality_batches WHERE sent_at IS NULL AND retry_after<=? ORDER BY id LIMIT 10',(timestamp,))]}
            if path in {'/v1/quality-ack','/v1/quality-nack'} and method == 'POST':
                batch_id=body.get('id')
                if type(batch_id) is not int or batch_id<1:
                    raise ValueError('Invalid digest ID')
                batch=db.execute('SELECT channel_id,sent_at FROM discord_quality_batches WHERE id=?',(batch_id,)).fetchone()
                if not batch:
                    raise ValueError('Unknown digest')
                if path.endswith('nack'):
                    db.execute('UPDATE discord_quality_batches SET retry_after=? WHERE id=? AND sent_at IS NULL',(time.time()+300,batch_id))
                elif not batch['sent_at']:
                    db.execute('UPDATE discord_quality_batches SET sent_at=? WHERE id=?',(now(),batch_id))
                    db.execute('UPDATE discord_quality_windows SET next_due=? WHERE channel_id=?',(time.time()+86400,batch['channel_id']))
                return {'recorded':True}
            if path == '/v1/delivered' and method == 'POST':
                event_id=body.get('id')
                channel=snowflake(body.get('channel_id'))
                if type(event_id) is not int or event_id<1 or not db.execute('SELECT 1 FROM discord_events WHERE id=? AND delivered_at IS NULL',(event_id,)).fetchone():
                    raise ValueError('Invalid pending event')
                db.execute('INSERT OR IGNORE INTO discord_deliveries VALUES(?,?,?)',(event_id,channel,now()))
                return {'recorded':True}
            if path == '/v1/nack' and method == 'POST':
                event_id=body.get('id')
                if type(event_id) is not int or event_id < 1:
                    raise ValueError('Invalid event ID')
                db.execute("UPDATE discord_events SET retry_after=CAST(strftime('%s','now') AS INTEGER)+300 WHERE id=? AND delivered_at IS NULL",(event_id,))
                return {'retry_in_seconds':300}
            if path == '/v1/ack' and method == 'POST':
                event_id = body.get('id')
                if type(event_id) is not int or event_id < 1:
                    raise ValueError('Invalid event ID')
                db.execute('UPDATE discord_events SET delivered_at=COALESCE(delivered_at,?) WHERE id=?',(now(),event_id))
                return {'acknowledged':True}
        raise ValueError('Unknown API operation')

    def media_file(self, event_id, key):
        with closing(self.connect()) as db:
            event = db.execute('SELECT body FROM discord_events WHERE id=? AND delivered_at IS NULL', (event_id,)).fetchone()
            if not event or key not in {m['key'] for m in json.loads(event[0])['media']}:
                raise ValueError('Media not in pending event')
            row = db.execute("SELECT path,bytes,sha256 FROM media WHERE key=? AND status='completed'", (key,)).fetchone()
            if not row or row['bytes'] > ATTACHMENT_LIMIT:
                raise ValueError('Attachment unavailable or larger than 20 MiB')
            path = (self.root / row['path']).resolve()
            if not path.is_relative_to(self.root / 'media'):
                raise ValueError('Invalid media path')
            data = path.read_bytes()
            if len(data) != row['bytes'] or hashlib.sha256(data).hexdigest() != row['sha256']:
                raise ValueError('Attachment failed integrity check')
            return data

    def start(self, token, host='0.0.0.0', port=8765):
        if len(token) < 32 or not re.fullmatch(r'[A-Za-z0-9_-]+', token):
            raise ValueError('SNAPARCHIVE_API_TOKEN must contain at least 32 random letters/digits/_/-')
        control = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass  # URLs, authorization headers and media IDs are never logged.

            def handle_api(self):
                if not hmac.compare_digest(self.headers.get('Authorization','').encode('utf-8'), ('Bearer '+token).encode('utf-8')):
                    self.respond(401, {'error':'Unauthorized'})
                    return
                try:
                    parsed = urlsplit(self.path)
                    length = int(self.headers.get('Content-Length','0'))
                    if length < 0 or length > 8192 or self.headers.get('Transfer-Encoding'):
                        raise ValueError('Invalid request body')
                    body = json.loads(self.rfile.read(length)) if length else {}
                    if not isinstance(body,dict):
                        raise ValueError('Request must be a JSON object')
                    match = re.fullmatch(r'/v1/media/([0-9]+)/([a-f0-9]{64})', parsed.path)
                    if self.command == 'GET' and match:
                        data = control.media_file(int(match[1]),match[2])
                        self.send_response(200)
                        self.send_header('Content-Type','application/octet-stream')
                        self.send_header('Content-Length',str(len(data)))
                        self.end_headers()
                        self.wfile.write(data)
                        return
                    result = control.dispatch(self.command, parsed.path, parse_qs(parsed.query), body)
                    self.respond(200,result)
                except (ValueError,TypeError,AttributeError,UnicodeError):
                    self.respond(400,{'error':'Invalid request or operation; check account and watch scope'})
                except (OSError,sqlite3.Error):
                    self.respond(503,{'error':'Archive temporarily unavailable; retry later'})

            def respond(self, status, value):
                data=json.dumps(value).encode()
                self.send_response(status)
                self.send_header('Content-Type','application/json')
                self.send_header('Content-Length',str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            do_GET = do_POST = do_DELETE = handle_api

            def setup(self):
                super().setup()
                self.connection.settimeout(10)

        self.server = ThreadingHTTPServer((host,port), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def close(self):
        if self.server:
            self.server.shutdown()
            self.server.server_close()
            self.thread.join(timeout=2)


def enable(archive, wake, stop, configured, story_buffer_seconds=10800, runtime=None):
    token = os.environ.get('SNAPARCHIVE_API_TOKEN','')
    if not token:
        return None
    initialize(archive.db)
    with archive.db:
        reconcile_removed_watch_digests(archive.db)
    archive.control_enabled = True
    archive.story_buffer_seconds=story_buffer_seconds
    result = Control(archive.root,wake,stop,configured,story_buffer_seconds,runtime)
    result.start(token, os.environ.get('SNAPARCHIVE_API_HOST','0.0.0.0'),
                 int(os.environ.get('SNAPARCHIVE_API_PORT','8765')))
    return result
