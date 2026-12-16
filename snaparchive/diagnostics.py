"""Bounded structural discovery records and an allowlisted support report."""
import hashlib
import json
from pathlib import Path
import re
import shutil
import sys
import time

from . import __version__
from .http import atomic_json
from .privacy import redact_error

SUPPORT_STATES = frozenset('startup starting waiting ready working stopped unresponsive stalled unavailable recovery discovery discovery_complete transfer stream_request request pacing backoff access_paused download photo_upgrade work_complete account_check'.split())


def support_report(path, load_config):
    """Never echo input strings, identifiers, environment values or raw errors."""
    try:
        cfg = load_config(path)
        config_state = 'valid'
    except FileNotFoundError:
        cfg, config_state = None, 'missing'
    except (OSError, ValueError, TypeError, OverflowError, RecursionError):
        cfg, config_state = None, 'invalid_or_unreadable'
    state, healthy = 'unavailable', False
    if cfg:
        from .health import inspect_health
        try:
            health = inspect_health(cfg['archive_dir'])
            raw = health.get('state')
            state = raw if isinstance(raw, str) and raw in SUPPORT_STATES else 'working'
            healthy = health.get('healthy') is True
        except (OSError, ValueError, TypeError, AttributeError, OverflowError, RecursionError):
            pass
    try:
        from yt_dlp.version import __version__ as yt_dlp_version
        if not re.fullmatch(r'[0-9.]{1,32}', yt_dlp_version):
            yt_dlp_version = 'unrecognized'
    except (ImportError, TypeError):
        yt_dlp_version = None
    platform = 'windows' if sys.platform == 'win32' else 'macos' if sys.platform == 'darwin' else 'linux' if sys.platform.startswith('linux') else 'other'
    return {'format':'snaparchive-support-v1','version':__version__,'platform':platform,
            'python':'.'.join(map(str,sys.version_info[:3])),'yt_dlp':yt_dlp_version,
            'ffmpeg':bool(shutil.which('ffmpeg')),'ffprobe':bool(shutil.which('ffprobe')),
            'configuration':config_state,'worker_state':state,'worker_healthy':healthy}


def record(root,owner,snapshot=None,error=None,limit=20):
    directory=Path(root)/'diagnostics'/owner
    timestamp=time.time_ns()
    value={'application_version':__version__,'username':owner,'recorded_at_ns':timestamp,
           'outcome':'failed' if error else 'succeeded'}
    if error:
        # Controlled schema failures contain only schema paths and expected types.
        from .extract import ExtractionError
        value['error_type']=type(error).__name__
        if isinstance(error,ExtractionError):
            value['schema_error']=redact_error(error)[:300]
        value['signature']=hashlib.sha256((value['error_type']+value.get('schema_error','')).encode()).hexdigest()[:16]
    else:
        value.update(counts=snapshot.counts,coverage=snapshot.coverage,
                     cursor_categories=[k for k,v in snapshot.cursors.items() if v])
        previous=sorted(directory.glob('*.json'))
        if previous:
            try:
                before=json.loads(previous[-1].read_text())
                value['count_changes']={k:n-before.get('counts',{}).get(k,0) for k,n in snapshot.counts.items()}
            except (OSError,ValueError,TypeError):
                pass
    atomic_json(directory/(str(timestamp)+'.json'),value)
    for old in sorted(directory.glob('*.json'))[:-limit]:
        old.unlink()
    return value
