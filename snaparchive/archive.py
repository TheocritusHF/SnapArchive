"""Transactional archive state; stable identities; single writer; notifications outbox."""
from contextlib import contextmanager
from datetime import datetime, timezone, timedelta
from pathlib import Path
import hashlib
import json
import os
import sqlite3
from .metadata import sidecar_candidates
from .privacy import ensure_private_file, private_dir, private_open


def now():
    return datetime.now(timezone.utc).isoformat()


@contextmanager
def writer_lock(path):
    path = Path(path)
    private_dir(path.parent)
    with private_open(path, "a+b") as f:
        f.seek(0)
        if not f.read(1):
            f.write(b"0")
            f.flush()
        f.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise RuntimeError("Another SnapArchive process is using this state folder") from None
        try:
            yield
        finally:
            f.seek(0)
            if os.name == "nt":
                msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(f.fileno(), fcntl.LOCK_UN)


class Archive:
    def __init__(self, root, read_only=False, progress=None):
        self.root = Path(root).resolve()
        self.progress=progress
        self.photo_recovery = []
        self.notification_categories = {}
        self.notification_run_id = None
        if read_only:
            uri = (self.root / "archive.sqlite3").as_uri() + "?mode=ro"
            self.db = sqlite3.connect(uri, uri=True)
            self.db.row_factory = sqlite3.Row
            return
        private_dir(self.root)
        ensure_private_file(self.root / "archive.sqlite3")
        self.db = sqlite3.connect(self.root / "archive.sqlite3")
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA synchronous=FULL")
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS media (
              key TEXT PRIMARY KEY, username TEXT NOT NULL, identity TEXT NOT NULL,
              status TEXT NOT NULL DEFAULT 'pending', path TEXT, bytes INTEGER,
              sha256 TEXT, metadata TEXT NOT NULL, first_seen TEXT NOT NULL,
              last_seen TEXT NOT NULL, downloaded_at TEXT, error TEXT);
            CREATE TABLE IF NOT EXISTS placements (
              key TEXT NOT NULL, category TEXT NOT NULL, collection TEXT NOT NULL,
              PRIMARY KEY(key, category, collection));
            CREATE TABLE IF NOT EXISTS runs (
              id INTEGER PRIMARY KEY, username TEXT NOT NULL, started_at TEXT NOT NULL,
              finished_at TEXT, status TEXT NOT NULL, summary TEXT);
            CREATE TABLE IF NOT EXISTS outbox (
              id INTEGER PRIMARY KEY, body TEXT NOT NULL, sent_at TEXT, attempts INTEGER DEFAULT 0);
            CREATE TABLE IF NOT EXISTS photo_upgrades (
              id INTEGER PRIMARY KEY, key TEXT NOT NULL, status TEXT NOT NULL,
              source_path TEXT NOT NULL, source_bytes INTEGER NOT NULL, source_sha256 TEXT NOT NULL,
              target_path TEXT NOT NULL, target_bytes INTEGER NOT NULL, target_sha256 TEXT NOT NULL,
              details TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
            CREATE INDEX IF NOT EXISTS photo_upgrades_key ON photo_upgrades(key,id);
            CREATE TABLE IF NOT EXISTS photo_quality_checks (
              key TEXT PRIMARY KEY, status TEXT NOT NULL, next_check_at TEXT NOT NULL);
            CREATE INDEX IF NOT EXISTS media_account_downloaded ON media(username,status,downloaded_at);
        """)
        self.recover_photo_upgrades()

    def close(self):
        self.db.close()

    def discover(self, items):
        timestamp = now()
        with self.db:
            for item in items:
                if item.metadata.get('page_format') == 'public_app_router':
                    from .app_router import retain_archived_metadata
                    retain_archived_metadata(item, self.row(item.key))
                self.notification_categories.setdefault(item.key,set()).add(item.category)
                self.db.execute("""INSERT INTO media(key,username,identity,metadata,first_seen,last_seen)
                  VALUES(?,?,?,?,?,?) ON CONFLICT(key) DO UPDATE SET metadata=excluded.metadata,last_seen=excluded.last_seen""",
                  (item.key,item.username,item.identity,json.dumps(item.to_dict()),timestamp,timestamp))
                self.db.execute("INSERT OR IGNORE INTO placements VALUES(?,?,?)", (item.key,item.category,item.collection))

    def row(self, key):
        return self.db.execute("SELECT * FROM media WHERE key=?", (key,)).fetchone()

    def valid(self, key, verify_hash=False):
        row = self.row(key)
        if not row or row["status"] != "completed" or not row["path"]:
            return False
        path = self.root / row["path"]
        if not path.is_file() or path.stat().st_size != row["bytes"]:
            return False
        if verify_hash:
            with path.open("rb") as f:
                digest = hashlib.file_digest(f, "sha256").hexdigest()
            return digest == row["sha256"]
        return True

    def complete(self, item, path, size, digest):
        relative = Path(path).resolve().relative_to(self.root).as_posix()
        with self.db:
            self.db.execute("UPDATE media SET status='completed',path=?,bytes=?,sha256=?,downloaded_at=?,error=NULL WHERE key=?",
                            (relative,size,digest,now(),item.key))
            if getattr(self,'control_enabled',False) and getattr(self,'story_buffer_seconds',0) and self.notification_run_id:
                from .control import buffer_completed_story
                buffer_completed_story(self.db,self.notification_run_id,item,relative,size,self.notification_categories)

    def fail(self, key, error):
        with self.db:
            self.db.execute("UPDATE media SET status='failed',error=? WHERE key=?", (error,key))

    def file_valid(self, relative, size, digest):
        try:
            path = (self.root / relative).resolve()
            path.relative_to(self.root)
            if not path.is_file() or path.stat().st_size != size:
                return False
            with path.open("rb") as f:
                return hashlib.file_digest(f, "sha256").hexdigest() == digest
        except (OSError, ValueError):
            return False

    def latest_photo_upgrade(self, key):
        return self.db.execute("SELECT * FROM photo_upgrades WHERE key=? ORDER BY id DESC LIMIT 1", (key,)).fetchone()

    def photo_check_deferred(self, key):
        row = self.db.execute('SELECT next_check_at FROM photo_quality_checks WHERE key=?',(key,)).fetchone()
        return bool(row and row['next_check_at'] > now())

    def record_photo_check(self, key, status):
        # Do not repeatedly block a batch with the same absent or rejected variant.
        delay = 3600 if status in {'failed','original_invalid'} else 7*86400
        next_check = (datetime.now(timezone.utc)+timedelta(seconds=delay)).isoformat()
        with self.db:
            self.db.execute('INSERT INTO photo_quality_checks VALUES(?,?,?) ON CONFLICT(key) DO UPDATE SET status=excluded.status,next_check_at=excluded.next_check_at',
                            (key,status,next_check))

    def begin_photo_upgrade(self, key, source, target, details):
        with self.db:
            return self.db.execute("""INSERT INTO photo_upgrades
                (key,status,source_path,source_bytes,source_sha256,target_path,target_bytes,target_sha256,details,created_at,updated_at)
                VALUES(?,'pending',?,?,?,?,?,?,?,?,?)""",
                (key,source['path'],source['bytes'],source['sha256'],target['path'],target['bytes'],target['sha256'],
                 json.dumps(details),now(),now())).lastrowid

    def promote_photo_upgrade(self, upgrade_id):
        upgrade = self.db.execute("SELECT * FROM photo_upgrades WHERE id=?", (upgrade_id,)).fetchone()
        if not upgrade or upgrade['status'] != 'pending':
            raise RuntimeError("Photo upgrade is not pending")
        if not self.file_valid(upgrade['source_path'],upgrade['source_bytes'],upgrade['source_sha256']):
            raise RuntimeError("Retained original failed verification; upgrade not committed")
        if not self.file_valid(upgrade['target_path'],upgrade['target_bytes'],upgrade['target_sha256']):
            raise RuntimeError("Photo candidate failed verification; upgrade not committed")
        verified = False
        for sidecar in sidecar_candidates(self.root, self.root / upgrade['target_path']):
            try:
                metadata = json.loads(sidecar.read_text(encoding='utf-8'))
                if isinstance(metadata,dict) and metadata.get('sha256') == upgrade['target_sha256'] and metadata.get('key') == upgrade['key']:
                    verified = True
                    break
            except (OSError,ValueError):
                continue
        if not verified:
            raise RuntimeError("Photo candidate sidecar failed verification; upgrade not committed") from None
        with self.db:
            result = self.db.execute("""UPDATE media SET path=?,bytes=?,sha256=?,downloaded_at=?,error=NULL
                WHERE key=? AND path=? AND sha256=? AND status='completed'""",
                (upgrade['target_path'],upgrade['target_bytes'],upgrade['target_sha256'],now(),upgrade['key'],
                 upgrade['source_path'],upgrade['source_sha256']))
            if result.rowcount != 1:
                raise RuntimeError("Archive item changed during the photo upgrade")
            self.db.execute("UPDATE photo_upgrades SET status='completed',updated_at=? WHERE id=?",(now(),upgrade_id))

    def recover_photo_upgrades(self):
        """Resume a durable intent, or restore the retained source after candidate damage."""
        rows = self.db.execute("SELECT * FROM photo_upgrades WHERE status IN ('pending','completed') ORDER BY id").fetchall()
        for index,upgrade in enumerate(rows):
            if self.progress:
                self.progress('recovery',processed=index,total=len(rows))
            active = self.row(upgrade['key'])
            if not active:
                continue
            if upgrade['status'] == 'pending':
                try:
                    self.promote_photo_upgrade(upgrade['id'])
                    self.photo_recovery.append({'key':upgrade['key'],'status':'completed_pending_upgrade'})
                    continue
                except RuntimeError:
                    with self.db:
                        self.db.execute("UPDATE photo_upgrades SET status='not_committed',updated_at=? WHERE id=?",(now(),upgrade['id']))
                    continue
            if active['path'] != upgrade['target_path']:
                with self.db:
                    self.db.execute("UPDATE photo_upgrades SET status='superseded',updated_at=? WHERE id=?",(now(),upgrade['id']))
                continue
            if self.file_valid(upgrade['target_path'],upgrade['target_bytes'],upgrade['target_sha256']):
                continue
            if self.file_valid(upgrade['source_path'],upgrade['source_bytes'],upgrade['source_sha256']):
                with self.db:
                    self.db.execute("UPDATE media SET status='completed',path=?,bytes=?,sha256=?,error=NULL WHERE key=?",
                        (upgrade['source_path'],upgrade['source_bytes'],upgrade['source_sha256'],upgrade['key']))
                    self.db.execute("UPDATE photo_upgrades SET status='restored_original',updated_at=? WHERE id=?",(now(),upgrade['id']))
                self.photo_recovery.append({'key':upgrade['key'],'status':'restored_original'})

        if self.progress:
            self.progress('recovery',processed=len(rows),total=len(rows))

    def audit_originals(self):
        rows = self.db.execute("SELECT DISTINCT key,source_path,source_bytes,source_sha256 FROM photo_upgrades").fetchall()
        invalid = [{'key':r['key'],'path':r['source_path']} for r in rows
                   if not self.file_valid(r['source_path'],r['source_bytes'],r['source_sha256'])]
        return {'originals_checked':len(rows),'invalid_originals':invalid}

    def start_run(self, user):
        self.notification_categories = {}
        with self.db:
            self.notification_run_id=self.db.execute("INSERT INTO runs(username,started_at,status) VALUES(?,?,'running')", (user,now())).lastrowid
            return self.notification_run_id

    def finish_run(self, run_id, status, summary, notify=False):
        with self.db:
            self.db.execute("UPDATE runs SET finished_at=?,status=?,summary=? WHERE id=?", (now(),status,json.dumps(summary),run_id))
            if notify:
                self.db.execute("INSERT INTO outbox(body) VALUES(?)", (json.dumps(summary),))
            if getattr(self, 'control_enabled', False):
                from .control import enqueue_run
                enqueue_run(self.db, run_id, summary, self.notification_categories,story_buffer=bool(getattr(self,'story_buffer_seconds',0)))

    def recover_runs(self):
        with self.db:
            self.db.execute("UPDATE runs SET status='interrupted',finished_at=? WHERE status='running'", (now(),))

    def status(self):
        result={"media": [dict(r) for r in self.db.execute("SELECT username,status,count(*) AS count FROM media GROUP BY username,status")],
                "recent_runs": [dict(r) for r in self.db.execute("SELECT id,username,started_at,finished_at,status,summary FROM runs ORDER BY id DESC LIMIT 10")],
                "pending_notifications": self.db.execute("SELECT count(*) FROM outbox WHERE sent_at IS NULL").fetchone()[0]}
        if self.db.execute("SELECT 1 FROM sqlite_master WHERE name='worker_tasks'").fetchone():
            result['work_queue']=[dict(r) for r in self.db.execute('SELECT username,kind,COUNT(*) AS count,MIN(retry_at) AS next_retry FROM worker_tasks GROUP BY username,kind')]
            result['discovery_schedule']=[dict(r) for r in self.db.execute('SELECT username,next_due,last_discovery,last_error,upgrade_remaining FROM worker_accounts ORDER BY username')]
        from .health import inspect_health
        result['worker_health']=inspect_health(self.root)
        return result
