"""One paced writer, persistent work and round-robin turns between accounts.

Discovery is always checked before the next individual download/upgrade. Work
classes use a weighted rotation, so a backfill or continuous Story traffic does
not consume every turn. Existing completed media is verified by audit, rather
than stat'ing the entire archive before every one-file turn.
"""
import contextlib
import io
import json
import time

from .archive import now
from .extract import Media, Snapshot
from .diagnostics import record
from .http import atomic_json, DownloadError, PUBLIC_PROFILE_HOST, PublicProfileAccessDenied


def eligible_photo(item):
    from .quality import photo_candidate
    try:
        return photo_candidate(item)
    except DownloadError:
        return None

PROFILE_PAUSE_SCHEMA = 'CREATE TABLE IF NOT EXISTS worker_access_pauses (host TEXT PRIMARY KEY,resume_at REAL NOT NULL);'

SCHEMA='''
CREATE TABLE IF NOT EXISTS worker_accounts (
 username TEXT PRIMARY KEY,next_due REAL NOT NULL DEFAULT 0,
 snapshot TEXT,upgrade_remaining INTEGER NOT NULL DEFAULT 0,
 manual_through INTEGER NOT NULL DEFAULT 0,last_discovery TEXT,last_error TEXT);
CREATE TABLE IF NOT EXISTS worker_tasks (
 username TEXT NOT NULL,key TEXT NOT NULL,kind TEXT NOT NULL,
 item TEXT NOT NULL,retry_at REAL NOT NULL DEFAULT 0,
 PRIMARY KEY(username,key,kind));
CREATE INDEX IF NOT EXISTS worker_tasks_due ON worker_tasks(kind,retry_at,username);
CREATE TABLE IF NOT EXISTS worker_turns (kind TEXT PRIMARY KEY,last_username TEXT NOT NULL);
''' + PROFILE_PAUSE_SCHEMA


def active_profile_pause(db, timestamp):
    row=db.execute('SELECT resume_at FROM worker_access_pauses WHERE host=? AND resume_at>?',
                   (PUBLIC_PROFILE_HOST,timestamp)).fetchone()
    return row[0] if row else None


def profile_pause_details(resume_at):
    return {'host':PUBLIC_PROFILE_HOST,'http_status':403,'paused_until':resume_at}


def remember_profile_pause(db, denial):
    timestamp=time.time()
    with db:
        db.execute(PROFILE_PAUSE_SCHEMA)
        db.execute('INSERT INTO worker_access_pauses VALUES(?,?) ON CONFLICT(host) DO UPDATE SET resume_at=MAX(resume_at,excluded.resume_at)',
                   (PUBLIC_PROFILE_HOST,timestamp+denial.retry_after))
        return profile_pause_details(active_profile_pause(db,timestamp))


class FairScheduler:
    classes=('Stories','archive','Stories','upgrade')

    def __init__(self,archive,client,cfg,control=None,runtime=None):
        self.archive,self.client,self.cfg=archive,client,cfg
        self.control,self.runtime=control,runtime
        archive.db.executescript(SCHEMA)
        self.cursor=0
        self.discovery_streak=0

    def progress(self,stage,**fields):
        if self.runtime:
            self.runtime.update(stage,**fields)

    def users(self):
        if self.control:
            from .control import accounts
            return accounts(self.archive.db,self.cfg['usernames'])
        return self.cfg['usernames']

    def due(self):
        db=self.archive.db
        users=self.users()
        with db:
            db.executemany('INSERT OR IGNORE INTO worker_accounts(username) VALUES(?)',[(u,) for u in users])
        manual={}
        if self.control:
            manual={r[0]:r[1] for r in db.execute('SELECT username,MAX(id) FROM discord_checks WHERE completed_at IS NULL GROUP BY username')}
        timestamp=time.time()
        candidates=[]
        for user in users:
            row=db.execute('SELECT * FROM worker_accounts WHERE username=?',(user,)).fetchone()
            if row['next_due']<=timestamp or manual.get(user,0)>row['manual_through']:
                candidates.append((row['next_due'],user,manual.get(user,0)))
        return sorted(candidates)

    def refresh(self,user,manual_through=0):
        from .app import snapshot, run_account, safe_error
        archive,db=self.archive,self.archive.db
        self.progress('discovery',active_account=user,expected_until=time.time()+self.client.timeout+30)
        try:
            found=snapshot(self.client,user,self.cfg['categories'])
        except InterruptedError:
            raise
        except (ValueError,RuntimeError,OSError,AttributeError,TypeError,KeyError,IndexError) as error:
            # The normal account path records a real failed discovery, not a false
            # empty success. It must not make another HTTP request here.
            summary={'username':user,'checked_at':now(),'downloaded':0,'skipped':0,'failed':0,'deferred':0,
                     'status':'failed','discovery':{'outcome':'failed','error_type':type(error).__name__},
                     'downloads':{'outcome':'not_started','failed':0,'deferred':0},
                     'error':safe_error(error) if isinstance(error,(ValueError,RuntimeError,OSError)) else 'Unexpected account data shape ('+type(error).__name__+')'}
            if isinstance(error,PublicProfileAccessDenied):
                summary['discovery'].update(remember_profile_pause(db,error))
            run=archive.start_run(user)
            archive.finish_run(run,'failed',summary)
            try:
                record(archive.root,user,error=error)
            except OSError:
                pass
            with db:
                db.execute('UPDATE worker_accounts SET next_due=?,manual_through=?,last_error=? WHERE username=?',
                           (time.time()+self.cfg['poll_interval_seconds'],manual_through,summary['error'],user))
            print(json.dumps(summary),flush=True)
            return
        record(archive.root,user,snapshot=found)
        archive.discover(found.items)
        if found.coverage=='public_page_snapshot':
            atomic_json(archive.root/'profiles'/(user+'.json'),{'checked_at':now(),'profile':found.profile,**found.summary()})
        seen=set()
        with db:
            for item in found.items:
                if item.key in seen:
                    continue
                seen.add(item.key)
                row=archive.row(item.key)
                completed=row is not None and row['status']=='completed'
                kind='Stories' if item.category=='Stories' else 'archive'
                if not completed:
                    # Promotion to current Stories keeps its real classification.
                    db.execute("DELETE FROM worker_tasks WHERE username=? AND key=? AND kind IN ('Stories','archive') AND kind<>?",(user,item.key,kind))
                    db.execute('INSERT INTO worker_tasks VALUES(?,?,?,?,0) ON CONFLICT(username,key,kind) DO UPDATE SET item=excluded.item',
                               (user,item.key,kind,json.dumps(item.to_dict())))
                elif eligible_photo(item) and not archive.photo_check_deferred(item.key):
                    upgrade=archive.latest_photo_upgrade(item.key)
                    if not upgrade or upgrade['status']!='completed' or upgrade['target_path']!=row['path']:
                        db.execute("INSERT INTO worker_tasks VALUES(?,?,'upgrade',?,0) ON CONFLICT(username,key,kind) DO UPDATE SET item=excluded.item",(user,item.key,json.dumps(item.to_dict())))
            db.execute('UPDATE worker_accounts SET next_due=?,snapshot=?,upgrade_remaining=?,manual_through=?,last_discovery=?,last_error=NULL WHERE username=?',
                       (time.time()+self.cfg['poll_interval_seconds'],json.dumps({'profile':found.profile,**found.summary()}),
                        self.cfg['photo_upgrades_per_check'],manual_through,now(),user))
        self.progress('discovery_complete',last_successful_discovery=now(),active_account=user)
        if not db.execute("SELECT 1 FROM worker_tasks WHERE username=? AND retry_at<=? AND (kind<>'upgrade' OR ? > 0)",
                          (user,time.time(),self.cfg['photo_upgrades_per_check'])).fetchone():
            quiet=Snapshot(user,found.profile,[],found.counts,found.cursors,found.warnings,found.coverage)
            with contextlib.redirect_stdout(io.StringIO()):
                run_account(archive,self.client,user,self.cfg['categories'],snapshot_result=quiet)
        print(json.dumps({'username':user,'discovery':'succeeded','history_complete':False,
                          'work_queue':self.queue(user),'next_discovery_at':self.next_due(user)}),flush=True)

    def next_due(self,user):
        row=self.archive.db.execute('SELECT next_due FROM worker_accounts WHERE username=?',(user,)).fetchone()
        return row[0] if row else time.time()

    def queue(self,user=None):
        where,args=(' WHERE username=?',(user,)) if user else ('',())
        return {r[0]:r[1] for r in self.archive.db.execute('SELECT kind,COUNT(*) FROM worker_tasks'+where+' GROUP BY kind',args)}

    def choose(self):
        db=self.archive.db
        users=set(self.users())
        for offset in range(len(self.classes)):
            kind=self.classes[(self.cursor+offset)%len(self.classes)]
            if kind=='upgrade' and not self.cfg['photo_upgrades_per_check']:
                continue
            rows=db.execute("SELECT t.* FROM worker_tasks t JOIN worker_accounts a ON a.username=t.username WHERE t.kind=? AND t.retry_at<=? AND (t.kind<>'upgrade' OR a.upgrade_remaining>0) ORDER BY t.username,t.key",(kind,time.time())).fetchall()
            rows=[r for r in rows if r['username'] in users and json.loads(r['item'])['category'] in self.cfg['categories']]
            if not rows:
                continue
            prior=db.execute('SELECT last_username FROM worker_turns WHERE kind=?',(kind,)).fetchone()
            last=prior[0] if prior else ''
            chosen=next((r for r in rows if r['username']>last),rows[0])
            self.cursor=(self.cursor+offset+1)%len(self.classes)
            with db:
                db.execute('INSERT INTO worker_turns VALUES(?,?) ON CONFLICT(kind) DO UPDATE SET last_username=excluded.last_username',(kind,chosen['username']))
            return chosen
        return None

    def step(self):
        from .app import run_account
        timestamp=time.time()
        resume_at=active_profile_pause(self.archive.db,timestamp)
        if resume_at is not None:
            self.progress('access_paused',active_account=None,next_due=resume_at,expected_until=resume_at,
                          wait_seconds=resume_at-timestamp,work_queue=self.queue())
            return False
        due=self.due()
        # Normally all due discovery goes first. If polling remains overdue
        # continuously (many slow accounts / very short intervals), give one
        # eligible transfer a turn after at most one account-count sweep.
        task=self.choose() if due and self.discovery_streak>=max(1,len(self.users())) else None
        if due and task is None:
            self.discovery_streak+=1
            _,user,manual=due[0]
            try:
                self.refresh(user,manual)
            except InterruptedError:
                raise
            except (ValueError,DownloadError,OSError,AttributeError,TypeError,KeyError,IndexError) as error:
                # Contains failures in profile/diagnostic persistence too. SQLite
                # transaction failures remain fatal rather than being hidden.
                summary={'username':user,'checked_at':now(),'downloaded':0,'skipped':0,'failed':0,'deferred':0,
                         'status':'failed','error':'Account processing failed ('+type(error).__name__+')',
                         'discovery':{'outcome':'failed','error_type':type(error).__name__}}
                run=self.archive.start_run(user)
                self.archive.finish_run(run,'failed',summary)
                with self.archive.db:
                    self.archive.db.execute('UPDATE worker_accounts SET next_due=?,manual_through=?,last_error=? WHERE username=?',
                                            (time.time()+self.cfg['poll_interval_seconds'],manual,summary['error'],user))
                print(json.dumps(summary),flush=True)
            return True
        task=task if task is not None else self.choose()
        if task is None:
            next_due=min((self.next_due(u) for u in self.users()),default=time.time()+60)
            self.progress('waiting',active_account=None,next_due=next_due,expected_until=next_due,work_queue=self.queue())
            return False
        self.discovery_streak=0
        user,key,kind=task['username'],task['key'],task['kind']
        self.progress('photo_upgrade' if kind=='upgrade' else 'download',active_account=user,work_queue=self.queue(user),expected_until=time.time()+300)
        item=Media(**json.loads(task['item']))
        state=json.loads(self.archive.db.execute('SELECT snapshot FROM worker_accounts WHERE username=?',(user,)).fetchone()[0])
        cursors={k:'exposed' if v else '' for k,v in state['has_more'].items()}
        current=Snapshot(user,state['profile'],[item],state['counts'],cursors,state['warnings'],state['coverage'])
        queued=self.queue(user)
        remaining=sum(count for category,count in queued.items() if category!='upgrade')-(kind!='upgrade')
        queue_state={'downloads_remaining':max(0,remaining),'upgrades_remaining':max(0,queued.get('upgrade',0)-(kind=='upgrade'))}
        result=run_account(self.archive,self.client,user,self.cfg['categories'],snapshot_result=current,
                           photo_upgrade_budget=1 if kind=='upgrade' else 0,queued_remaining=max(0,remaining),work_kind=kind,work_queue=queue_state)
        with self.archive.db:
            if result['failed'] or result['status']=='failed':
                self.archive.db.execute('UPDATE worker_tasks SET retry_at=? WHERE username=? AND key=? AND kind=?',
                                        (time.time()+self.cfg['poll_interval_seconds'],user,key,kind))
            else:
                self.archive.db.execute('DELETE FROM worker_tasks WHERE username=? AND key=? AND kind=?',(user,key,kind))
            if kind=='upgrade':
                self.archive.db.execute('UPDATE worker_accounts SET upgrade_remaining=MAX(0,upgrade_remaining-1) WHERE username=?',(user,))
            elif result['downloaded'] and eligible_photo(item):
                self.archive.db.execute("INSERT OR IGNORE INTO worker_tasks VALUES(?,?,'upgrade',?,0)",(user,key,json.dumps(item.to_dict())))
        self.progress('work_complete',active_account=user,work_queue=self.queue(user),expected_until=time.time()+120)
        return True
