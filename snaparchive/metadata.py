"""Separate media sidecars and a bounded, offline migration of legacy sidecars."""
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import tempfile

from .privacy import private_dir


def checked_path(root, path):
    """Reject traversal and symlinks instead of moving files through them."""
    root = Path(root).resolve()
    path = Path(path)
    path = path if path.is_absolute() else root / path
    relative = path.relative_to(root)
    if '..' in relative.parts:
        raise ValueError('Metadata path escapes archive')
    current = root
    for part in relative.parts:
        current = current / part
        if current.is_symlink():
            raise ValueError('Metadata migration does not follow symbolic links')
    return path


def sidecar_path(root, media_path):
    root = Path(root).resolve()
    media_path = checked_path(root, media_path)
    relative = media_path.relative_to(root / 'media')
    return checked_path(root, root / 'metadata' / (relative.as_posix() + '.json'))


def sidecar_candidates(root, media_path):
    """New layout first; retain support for archives not yet migrated."""
    return (sidecar_path(root, media_path), checked_path(root, str(media_path) + '.json'))


def _digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def migrate_sidecars(root, apply=False, stop=None, restore_adjacent=False, progress=None):
    """Caller holds writer.lock. Read SQLite only; never move media or overwrite JSON.

    Only sidecars whose key/hash match a database media or upgrade record qualify.
    Unrecognized JSON and any conflicting destination remain untouched. A verified
    temporary copy is published without replacement before the legacy name is removed.
    """
    root = Path(root).resolve()
    known = {}
    database = checked_path(root, root / 'archive.sqlite3')
    db = sqlite3.connect(database.as_uri() + '?mode=ro', uri=True)
    try:
        for path, key, digest in db.execute('SELECT path,key,sha256 FROM media WHERE path IS NOT NULL'):
            known.setdefault(path, set()).add((key, digest))
        for key, source, source_hash, target, target_hash in db.execute(
                'SELECT key,source_path,source_sha256,target_path,target_sha256 FROM photo_upgrades'):
            known.setdefault(source, set()).add((key, source_hash))
            known.setdefault(target, set()).add((key, target_hash))
    finally:
        db.close()
    result = {'mode': 'apply' if apply else 'preview',
              'direction': 'restore_adjacent' if restore_adjacent else 'separate_metadata',
              'found': 0, 'ready': 0,
              'moved': 0, 'identical_legacy_removed': 0, 'issues': [],
              'media_modified': False, 'database_modified': False}
    media_root = checked_path(root, root / ('metadata' if restore_adjacent else 'media'))
    if not media_root.exists():
        return result

    def fail_walk(error):
        raise error

    # Validate each shared directory once during this locked operation, rather
    # than repeating every ancestor stat for every JSON on Windows bind mounts.
    checked_directories=set()
    def safe(path):
        path=Path(path)
        relative=path.relative_to(root)
        if '..' in relative.parts:
            raise ValueError('Metadata path escapes archive')
        if path.parent not in checked_directories:
            checked_path(root,path.parent)
            checked_directories.add(path.parent)
        if path.is_symlink():
            raise ValueError('Metadata migration does not follow symbolic links')
        return path

    for directory, dirs, files in os.walk(media_root, followlinks=False, onerror=fail_walk):
        for name in list(dirs):
            if (Path(directory) / name).is_symlink():
                result['issues'].append({'path': (Path(directory) / name).relative_to(root).as_posix(),
                                         'reason': 'symlink directory skipped'})
                dirs.remove(name)
        for name in sorted(files):
            if not name.lower().endswith('.json'):
                continue
            if stop and stop.is_set():
                raise InterruptedError('Metadata migration interrupted; rerun to continue')
            source = Path(directory) / name
            result['found'] += 1
            if progress:
                progress(result)
            temporary = None
            try:
                safe(source)
                if restore_adjacent:
                    media = safe(root / 'media' / str(source.relative_to(root / 'metadata'))[:-5])
                else:
                    media = safe(str(source)[:-5])
                relative = media.relative_to(root).as_posix()
                if relative not in known or not media.is_file():
                    raise ValueError('not a recognized archived-media sidecar; left in place')
                raw = source.read_bytes()
                value = json.loads(raw)
                if not isinstance(value, dict) or (value.get('key'), value.get('sha256')) not in known[relative]:
                    raise ValueError('sidecar key/hash does not match database; left in place')
                target = safe(str(media)+'.json') if restore_adjacent else safe(root/'metadata'/(media.relative_to(root/'media').as_posix()+'.json'))
                existed = target.exists()
                if existed and (not target.is_file() or target.read_bytes() != raw):
                    raise ValueError('different metadata already exists; neither file overwritten')
                result['ready'] += 1
                if not apply:
                    continue
                digest = hashlib.sha256(raw).hexdigest()
                if not existed:
                    private_dir(target.parent)
                    descriptor, temp_name = tempfile.mkstemp(prefix='.sidecar-', suffix='.tmp', dir=target.parent)
                    temporary = Path(temp_name)
                    with os.fdopen(descriptor, 'wb') as stream:
                        stream.write(raw)
                        stream.flush()
                        os.fsync(stream.fileno())
                    if _digest(temporary) != digest:
                        raise ValueError('metadata copy checksum failed; legacy file retained')
                    # Atomic, no-replacement publication. If unsupported on a special
                    # filesystem, fail safely with the legacy file still present.
                    os.link(temporary, target)
                if _digest(target) != digest or _digest(source) != digest:
                    raise ValueError('metadata changed during copy; legacy file retained')
                source.unlink()
                result['identical_legacy_removed' if existed else 'moved'] += 1
            except (OSError, ValueError, TypeError) as error:
                result['issues'].append({'path': source.relative_to(root).as_posix(), 'reason': str(error)})
            finally:
                if temporary is not None:
                    temporary.unlink(missing_ok=True)
    return result
