"""Cheap liveness heartbeat and independently timestamped useful progress."""
import json
import os
from pathlib import Path
import threading
import time

from .http import atomic_json


def evaluate(value, timestamp=None):
    timestamp=time.time() if timestamp is None else timestamp
    result=dict(value)
    result['heartbeat_fresh']=timestamp-value.get('heartbeat_at',0)<20
    expected=max(value.get('expected_until',0),value.get('last_progress_at',0)+120)
    result['stalled']=bool(result['heartbeat_fresh'] and not value.get('stopped') and timestamp>expected+30)
    result['state']='stopped' if value.get('stopped') else 'unresponsive' if not result['heartbeat_fresh'] else 'stalled' if result['stalled'] else 'starting' if not value.get('ready') else value.get('stage','working')
    result['healthy']=bool(result['heartbeat_fresh'] and value.get('ready') and not result['stalled'] and not value.get('stopped'))
    return result


class RuntimeState:
    def __init__(self,root):
        self.path=Path(root)/'runtime.json'
        timestamp=time.time()
        self.value={'pid':os.getpid(),'started_at':timestamp,'ready':False,'stage':'startup',
                    'stage_started_at':timestamp,'last_progress_at':timestamp,'heartbeat_at':timestamp,
                    'last_successful_discovery':None,'active_account':None,'stopped':False}
        self.lock=threading.Lock()
        self.closed=threading.Event()
        self.thread=threading.Thread(target=self._beat,daemon=True)
        self._write()
        self.thread.start()

    def update(self,stage=None,**fields):
        with self.lock:
            timestamp=time.time()
            if stage is not None and stage!=self.value['stage']:
                for key in ('expected_until','attempt','wait_seconds','processed','total','next_due','work_queue'):
                    self.value.pop(key,None)
                self.value.update(stage=stage,stage_started_at=timestamp)
            self.value.update(fields,last_progress_at=timestamp)

    def snapshot(self):
        with self.lock:
            return evaluate(self.value)

    def _write(self):
        with self.lock:
            self.value['heartbeat_at']=time.time()
            atomic_json(self.path,self.value)

    def _beat(self):
        while not self.closed.wait(5):
            try:
                self._write()
            except OSError:
                # Liveness expires visibly if the state filesystem stops working.
                pass

    def close(self):
        self.closed.set()
        self.thread.join(timeout=6)
        self.update('stopped',ready=False,stopped=True)
        self._write()


def inspect_health(root):
    try:
        return evaluate(json.loads((Path(root)/'runtime.json').read_text()))
    except (OSError,ValueError):
        return {'healthy':False,'ready':False,'state':'unavailable','heartbeat_fresh':False}
