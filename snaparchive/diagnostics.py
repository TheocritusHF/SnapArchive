"""Bounded structural discovery records, without content URLs or tokens."""
import hashlib
from pathlib import Path
import time

from . import __version__
from .http import atomic_json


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
            value['schema_error']=str(error)[:300]
        value['signature']=hashlib.sha256((value['error_type']+value.get('schema_error','')).encode()).hexdigest()[:16]
    else:
        value.update(counts=snapshot.counts,coverage=snapshot.coverage,
                     cursor_categories=[k for k,v in snapshot.cursors.items() if v])
        previous=sorted(directory.glob('*.json'))
        if previous:
            import json
            try:
                before=json.loads(previous[-1].read_text())
                value['count_changes']={k:n-before.get('counts',{}).get(k,0) for k,n in snapshot.counts.items()}
            except (OSError,ValueError,TypeError):
                pass
    atomic_json(directory/(str(timestamp)+'.json'),value)
    for old in sorted(directory.glob('*.json'))[:-limit]:
        old.unlink()
    return value
