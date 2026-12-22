"""Read-only inspection, online state backup and isolated restore verification."""
from contextlib import closing
import hashlib
import json
from pathlib import Path, PurePosixPath
import re
import shutil
import sqlite3
import subprocess

from . import __version__
from .archive import now
from .http import atomic_json
from .privacy import ensure_private_file, private_dir

REQUIRED={'media','placements','runs','photo_upgrades','photo_quality_checks','outbox'}


def connect(path):
    db=sqlite3.connect(Path(path).resolve().as_uri()+'?mode=ro',uri=True,timeout=30)
    db.row_factory=sqlite3.Row
    db.execute('PRAGMA query_only=ON')
    return db


def relative_media(path):
    if not isinstance(path,str):
        raise ValueError('Archived-media path must be text')
    p=PurePosixPath(path)
    if p.is_absolute() or '..' in p.parts or not p.parts or p.parts[0]!='media' or '\\' in path or ':' in path:
        raise ValueError('Invalid archived-media path in database')
    return p


def references(db):
    result=[]
    for row in db.execute("SELECT key,path,bytes,sha256,metadata FROM media WHERE status='completed' ORDER BY key"):
        relative_media(row['path'])
        value=json.loads(row['metadata'])
        if (not isinstance(value,dict) or value.get('key')!=row['key'] or
                type(row['bytes']) is not int or row['bytes']<=0 or not re.fullmatch('[a-f0-9]{64}',row['sha256'] or '')):
            raise ValueError('Invalid completed media metadata')
        result.append({'key':row['key'],'path':row['path'],'bytes':row['bytes'],'sha256':row['sha256'],'kind':'media'})
    for row in db.execute('SELECT DISTINCT key,source_path,source_bytes,source_sha256 FROM photo_upgrades ORDER BY key,source_path'):
        relative_media(row['source_path'])
        if type(row['source_bytes']) is not int or row['source_bytes']<=0 or not re.fullmatch('[a-f0-9]{64}',row['source_sha256'] or ''):
            raise ValueError('Invalid retained-original metadata')
        result.append({'key':row['key'],'path':row['source_path'],'bytes':row['source_bytes'],'sha256':row['source_sha256'],'kind':'original'})
    for row in db.execute('SELECT target_path,target_sha256,details FROM photo_upgrades'):
        relative_media(row['target_path'])
        if not re.fullmatch('[a-f0-9]{64}',row['target_sha256'] or '') or not isinstance(json.loads(row['details']),dict):
            raise ValueError('Invalid photo-upgrade journal metadata')
    return result


def database_info(path):
    with closing(connect(path)) as db:
        if db.execute('PRAGMA integrity_check').fetchone()[0]!='ok':
            raise ValueError('SQLite integrity check failed')
        tables={r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if not REQUIRED<=tables:
            raise ValueError('Required archive tables missing')
        refs=references(db)
        optional={'worker_tasks','worker_accounts','worker_turns','worker_access_pauses','discord_watches','discord_checks','discord_events',
                  'discord_deliveries','discord_story_items','discord_saved_items','discord_quality_items','discord_quality_batches','discord_quality_windows'}
        counts={table:db.execute('SELECT COUNT(*) FROM "'+table+'"').fetchone()[0] for table in sorted(REQUIRED|(optional&tables))}
        return {'sqlite_integrity':'ok','application_version':__version__,
                'schema_version':db.execute('PRAGMA user_version').fetchone()[0],
                'table_counts':counts,'completed_media_records':sum(r['kind']=='media' for r in refs),
                'original_records':sum(r['kind']=='original' for r in refs),'media_metadata_valid':True,
                'database_opened_read_only':True,'references':refs}


def verify_files(root,refs,deep=False,progress=None):
    root=Path(root).resolve()
    invalid=[]
    for index,ref in enumerate(refs):
        if progress and (index%100==0 or index+1==len(refs)):
            progress(index+1,len(refs))
        try:
            relative_media(ref['path'])
            path=(root/ref['path']).resolve()
            path.relative_to(root/'media')
            if path.stat().st_size!=ref['bytes']:
                raise ValueError('missing or size mismatch')
            with path.open('rb') as stream:
                if hashlib.file_digest(stream,'sha256').hexdigest()!=ref['sha256']:
                    raise ValueError('checksum mismatch')
            if deep:
                if not shutil.which('ffmpeg'):
                    raise ValueError('Deep inspection requires FFmpeg')
                decoded=subprocess.run(['ffmpeg','-nostdin','-v','error','-xerror','-protocol_whitelist','file,pipe','-i',str(path),'-f','null','-'],capture_output=True,timeout=300)
                if decoded.returncode:
                    raise ValueError('full media decode failed')
        except (OSError,ValueError,subprocess.SubprocessError) as error:
            invalid.append({'key':ref['key'],'path':ref['path'],'kind':ref['kind'],'reason':type(error).__name__+': '+str(error)[:200]})
    return {'media_files_checked':len(refs),'invalid_files':invalid,'deep_decode':deep}


def inspect(root,files=False,deep=False,progress=None):
    result=database_info(Path(root)/'archive.sqlite3')
    refs=result.pop('references')
    result.update(verify_files(root,refs,deep,progress) if files or deep else {'media_files_checked':0,'invalid_files':[],'deep_decode':False})
    result['database_modified']=False
    return result


def backup(root,destination,config_path=None):
    root,destination=Path(root).resolve(),Path(destination).resolve()
    if destination.exists():
        raise ValueError('Backup destination must be a new folder')
    private_dir(destination, exist_ok=False)
    target=destination/'archive.sqlite3'
    ensure_private_file(target)
    with closing(connect(root/'archive.sqlite3')) as source, closing(sqlite3.connect(target)) as snapshot:
        source.backup(snapshot,pages=256,sleep=.05)
    info=database_info(target)
    with target.open('rb') as stream:
        digest=hashlib.file_digest(stream,'sha256').hexdigest()
    # Publish the completion manifest only after every promised file exists.
    config_hash=None
    if config_path:
        copied=destination/'config.reference.json'
        ensure_private_file(copied)
        shutil.copyfile(config_path,copied)
        with copied.open('rb') as stream:
            config_hash=hashlib.file_digest(stream,'sha256').hexdigest()
    manifest={'format':'snaparchive-state-backup-v2','completed_at':now(),'source_application_version':__version__,
              'database_sha256':digest,'media_included':False,'metadata_sidecars_included':False,
              'configuration_included':bool(config_path),'configuration_sha256':config_hash,
              'inspection':info,'verification_only':True}
    atomic_json(destination/'manifest.json',manifest)
    return {'backup':str(destination),'sqlite_integrity':'ok','completed_media_records':info['completed_media_records'],
            'media_included':False,'metadata_sidecars_included':False,'notifications_sent':False}


def verify_backup(folder,media_root=None,sample=0):
    folder=Path(folder).resolve()
    if media_root is not None and not Path(media_root).is_dir():
        raise ValueError('Media root must be an existing directory')
    manifest=json.loads((folder/'manifest.json').read_text())
    if not isinstance(manifest,dict) or manifest.get('format') not in {'snaparchive-state-backup-v1','snaparchive-state-backup-v2'} or manifest.get('media_included') is not False:
        raise ValueError('Unsupported backup manifest')
    declared=manifest.get('inspection')
    expected_database=manifest.get('database_sha256')
    if (not isinstance(declared,dict) or not isinstance(declared.get('references'),list) or
            not isinstance(expected_database,str) or not re.fullmatch('[a-f0-9]{64}',expected_database)):
        raise ValueError('Backup manifest structure is incomplete or invalid')
    config_verified=False
    if manifest['format']=='snaparchive-state-backup-v2':
        if type(manifest.get('configuration_included')) is not bool:
            raise ValueError('Backup configuration declaration is invalid')
        if manifest['configuration_included']:
            expected=manifest.get('configuration_sha256')
            if not isinstance(expected,str) or not re.fullmatch('[a-f0-9]{64}',expected):
                raise ValueError('Backup configuration digest is missing or invalid')
            with (folder/'config.reference.json').open('rb') as stream:
                if hashlib.file_digest(stream,'sha256').hexdigest()!=expected:
                    raise ValueError('Backup configuration differs from its manifest')
            config_verified=True
    target=folder/'archive.sqlite3'
    with target.open('rb') as stream:
        if hashlib.file_digest(stream,'sha256').hexdigest()!=expected_database:
            raise ValueError('Backup database differs from its manifest')
    info=database_info(target)
    refs=info.pop('references')
    if refs!=declared['references']:
        raise ValueError('Backup references differ from manifest')
    chosen=[]
    if media_root is not None:
        for kind in ('media','original'):
            group=[r for r in refs if r['kind']==kind]
            if sample<=0 or len(group)<=sample:
                chosen.extend(group)
            else:
                chosen.extend(group[(n*(len(group)-1))//max(1,sample-1)] for n in range(sample))
    result={'restore_test':'passed','mode':'state_and_media' if media_root is not None else 'state_only',
            'backup_format':manifest['format'],'configuration_verified':config_verified,
            'notifications_sent':False,'writer_started':False,'database_opened_read_only':True,**info,
            **(verify_files(media_root,chosen) if media_root is not None else {'media_files_checked':0,'invalid_files':[]})}
    if result['invalid_files']:
        result['restore_test']='failed'
    return result
