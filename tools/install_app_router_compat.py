"""Hash-guarded reader-only hotfix for known installed 0.6.0--0.6.2 sources.

No config, database, media, Discord code or version label is replaced. Apply and
rollback require a stopped SnapArchive service; dry run is the default.
"""
import argparse
import ast
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import uuid

ROOT = Path(__file__).resolve().parents[1]
COMPAT_VERSION = '2026-11-18.1'
BASE_EXTRACT = {'de2e066c9fa38cb3a5062e41c8d0dfd2f11b6565a8482d85f778fbfcb0cb2824'}
BASE_ARCHIVE = {'dfb4ec5825fdba1af63eef383a543ab30f65b031a25323dccd648e687d5066c7',
                '52f21f57ce8c3b1749fcae81dc29aef714c5d56f271ad1dc7358630f5bdeb7db'}
BEFORE = '''            for item in items:
                self.notification_categories.setdefault(item.key,set()).add(item.category)'''
AFTER = '''            for item in items:
                if item.metadata.get('page_format') == 'public_app_router':
                    from .app_router import retain_archived_metadata
                    retain_archived_metadata(item, self.row(item.key))
                self.notification_categories.setdefault(item.key,set()).add(item.category)'''
FILES = ('snaparchive/app_router.py', 'snaparchive/archive.py', 'snaparchive/extract.py')


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def canonical(raw):
    return raw.decode('utf-8-sig').replace('\r\n', '\n').encode('utf-8')


def version(project):
    tree = ast.parse((project / 'snaparchive/__init__.py').read_text(encoding='utf-8-sig'))
    values = [node.value.value for node in tree.body if isinstance(node, ast.Assign)
              and any(isinstance(target, ast.Name) and target.id == '__version__' for target in node.targets)
              and isinstance(node.value, ast.Constant) and isinstance(node.value.value, str)]
    if len(values) != 1:
        raise ValueError('Installed application version cannot be read safely')
    return values[0]


def stopped(project):
    result = subprocess.run(['docker', 'compose', 'ps', '--status', 'running', '--services', 'snaparchive'],
                            cwd=project, capture_output=True, text=True, timeout=30)
    if result.returncode:
        raise RuntimeError('Could not verify stopped service; run docker compose stop snaparchive first')
    if 'snaparchive' in result.stdout.splitlines():
        raise RuntimeError('SnapArchive is running; stop only its service before applying or rolling back')


def atomic_write(path, raw):
    handle, name = tempfile.mkstemp(prefix=path.name + '.', suffix='.tmp', dir=path.parent)
    try:
        with os.fdopen(handle, 'wb') as stream:
            stream.write(raw); stream.flush(); os.fsync(stream.fileno())
        os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)


def reader_smoke(project):
    code = r'''
import json,sys
sys.dont_write_bytecode=True
sys.path.insert(0,sys.argv[1])
from snaparchive.extract import page_props,extract,ExtractionError
from snaparchive.app_router import COMPAT_VERSION
models={
 '0':['$','$Lff',None,{'username':'tester','variant':'public','publicProfile':{'username':'tester'},'children':'$L1'}],
 '1':['$','$Lff',None,{'content':{'all':{},'stories':{'itemCount':0,'panel':'$L2'},'spotlight':{'itemCount':0,'panel':'$L2'}}}],
 '2':['$','$Lff',None,{'items':[]}]}
text=''.join(k+':'+json.dumps(v)+'\n' for k,v in models.items())
html='<script>self.__next_f.push('+json.dumps([1,text])+')</script>'
assert not extract(page_props(html),'tester').items
try:page_props('<html>Sign in</html>')
except ExtractionError:pass
else:raise AssertionError('Challenge was accepted')
assert COMPAT_VERSION=='2026-11-18.1'
print(json.dumps({'reader_self_test':'passed','compat_version':COMPAT_VERSION,'database_opened':False,'network_requests':0}))
'''
    with tempfile.TemporaryDirectory() as folder:
        result = subprocess.run([sys.executable, '-c', code, str(project)], cwd=folder,
                                capture_output=True, text=True, timeout=30)
    if result.returncode:
        raise RuntimeError('Reader self-test failed: ' + result.stderr[-800:])
    return json.loads(result.stdout)


def plan(project):
    project = Path(project).resolve()
    if not (project / 'config.json').is_file() or not any((project / name).is_file() for name in
            ('compose.yaml', 'compose.yml', 'docker-compose.yml', 'docker-compose.yaml')):
        raise ValueError('Expected the installed SnapArchive project with config.json and a Compose file')
    if (project / 'snaparchive').is_symlink() or (project / 'snaparchive').resolve().parent != project:
        raise ValueError('Installed package directory must be inside the selected project')
    if any((project / name).is_symlink() for name in FILES):
        raise ValueError('Source-file symbolic links require manual review')
    installed = version(project)
    targets = {name: canonical((ROOT / name).read_bytes()) for name in ('snaparchive/app_router.py', 'snaparchive/extract.py')}
    for name, raw in targets.items():
        compile(raw.decode(), name, 'exec')
    original = {name: (project / name).read_bytes() if (project / name).is_file() else None for name in FILES}
    if original['snaparchive/archive.py'] is None or original['snaparchive/extract.py'] is None:
        raise ValueError('Installed archive.py or extract.py is missing; no files changed')
    archive = canonical(original['snaparchive/archive.py'])
    extracted = canonical(original['snaparchive/extract.py'])
    if (extracted == targets['snaparchive/extract.py'] and
            original['snaparchive/app_router.py'] is not None and
            canonical(original['snaparchive/app_router.py']) == targets['snaparchive/app_router.py'] and
            AFTER.encode() in archive):
        return project, installed, original, {}, True
    if installed not in {'0.6.0', '0.6.1', '0.6.2'}:
        raise ValueError('Unrecognized installed version; no files changed. Share doctor and source fingerprints')
    if digest(extracted) not in BASE_EXTRACT or digest(archive) not in BASE_ARCHIVE:
        raise ValueError('Installed reader/archive source differs from reviewed baselines; no files changed')
    if original['snaparchive/app_router.py'] is not None:
        raise ValueError('An existing App Router module needs review; no files changed')
    if archive.count(BEFORE.encode()) != 1:
        raise ValueError('Archive metadata retention insertion point changed; no files changed')
    targets['snaparchive/archive.py'] = archive.replace(BEFORE.encode(), AFTER.encode(), 1)
    compile(targets['snaparchive/archive.py'].decode(), 'archive.py', 'exec')
    # Qualify payload before touching any installed source. No imported package
    # dependencies, SQLite, config contents or public network are needed.
    with tempfile.TemporaryDirectory() as folder:
        package = Path(folder) / 'snaparchive'; package.mkdir()
        (package / '__init__.py').write_text('')
        for name in ('snaparchive/extract.py', 'snaparchive/app_router.py'):
            (Path(folder) / name).write_bytes(targets[name])
        reader_smoke(Path(folder))
    return project, installed, original, targets, False


def install(project, apply=False):
    project, installed, original, targets, complete = plan(project)
    if complete:
        return {'status': 'already_installed', 'installed_application_version': installed,
                'compat_version': COMPAT_VERSION, 'files_changed': False, **reader_smoke(project)}
    if not apply:
        return {'status': 'dry_run_passed', 'installed_application_version': installed,
                'compat_version': COMPAT_VERSION, 'files': list(FILES), 'project_modified': False,
                'next': 'Make the existing automatic backup, stop snaparchive, then rerun with --apply'}
    stopped(project)
    stamp = datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S') + '-' + uuid.uuid4().hex[:8]
    backup = project.parent / ('SnapArchive-before-AppRouter-' + stamp)
    backup.mkdir()
    manifest = {'format': 'snaparchive-reader-hotfix-backup-v1', 'project': str(project),
                'compat_version': COMPAT_VERSION, 'application_version': installed, 'files': {}}
    for name in FILES:
        raw = original[name]
        manifest['files'][name] = {'present': raw is not None, 'sha256': digest(raw) if raw is not None else None,
                                   'installed_sha256': digest(targets[name])}
        if raw is not None:
            path = backup / name; path.parent.mkdir(parents=True, exist_ok=True); path.write_bytes(raw)
            if digest(path.read_bytes()) != digest(raw):
                raise RuntimeError('Source backup verification failed; installed files have not changed')
    (backup / 'manifest.json').write_text(json.dumps(manifest, indent=2))
    try:
        for name in FILES:
            atomic_write(project / name, targets[name])
        checked = reader_smoke(project)
    except BaseException:
        for name in FILES:
            if original[name] is None:
                (project / name).unlink(missing_ok=True)
            else:
                atomic_write(project / name, original[name])
        raise
    return {'status': 'installed', 'compat_version': COMPAT_VERSION, 'rollback_backup': str(backup),
            'installed_application_version': installed, 'application_version_changed': False,
            'config_modified': False, 'database_opened': False, 'media_modified': False, **checked,
            'next': 'Rebuild only snaparchive, verify the reader in its image, then start that service'}


def rollback(project, backup):
    project, backup = Path(project).resolve(), Path(backup).resolve()
    manifest = json.loads((backup / 'manifest.json').read_text())
    if (manifest.get('format') != 'snaparchive-reader-hotfix-backup-v1' or
            manifest.get('project') != str(project) or set(manifest.get('files', {})) != set(FILES)):
        raise ValueError('Rollback manifest does not match this project')
    originals = {}
    for name in FILES:
        info = manifest['files'][name]
        if digest((project / name).read_bytes()) != info['installed_sha256']:
            raise ValueError('Current reader source changed since installation; refusing to overwrite it')
        raw = (backup / name).read_bytes() if info['present'] else None
        if raw is not None and digest(raw) != info['sha256']:
            raise ValueError('Rollback backup differs from its verified manifest')
        originals[name] = raw
    stopped(project)
    for name in reversed(FILES):
        if originals[name] is None:
            (project / name).unlink()
        else:
            atomic_write(project / name, originals[name])
    return {'status': 'rolled_back', 'source_only': True, 'database_opened': False,
            'next': 'Rebuild snaparchive before starting it again'}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--project', required=True)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--apply', action='store_true')
    mode.add_argument('--rollback', metavar='BACKUP_FOLDER')
    args = parser.parse_args()
    try:
        result = rollback(args.project, args.rollback) if args.rollback else install(args.project, args.apply)
        print(json.dumps(result, indent=2)); return 0
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
        print('STOP: ' + str(error)); return 1


if __name__ == '__main__': raise SystemExit(main())
