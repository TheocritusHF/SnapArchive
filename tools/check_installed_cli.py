"""Rehearse an installed CLI outside its checkout using temporary local state."""
import argparse
import json
import os
from pathlib import Path
import secrets
import shutil
import subprocess
import sys
import tempfile
import time


def check(executable):
    executable=str(Path(executable).absolute())
    with tempfile.TemporaryDirectory() as folder:
        root=Path(folder);cfg=root/'config.json';data=root/'data'
        cfg.write_text(json.dumps({'usernames':[],'archive_dir':str(data),'request_delay_seconds':[0,0]}))
        command=[executable,'--config',str(cfg)]
        env={key:value for key,value in os.environ.items() if not key.startswith('SNAPARCHIVE_')}
        empty=subprocess.run(command+['watch'],cwd=folder,env=env,capture_output=True,text=True,timeout=20)
        if empty.returncode==0 or 'Add usernames' not in empty.stdout:
            raise RuntimeError('Empty archive-only configuration was not rejected clearly')
        env.update(SNAPARCHIVE_API_TOKEN=secrets.token_urlsafe(32),SNAPARCHIVE_API_HOST='127.0.0.1',SNAPARCHIVE_API_PORT='0')
        worker=subprocess.Popen(command+['watch'],cwd=folder,env=env,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
        try:
            ready=None
            for _ in range(75):
                if worker.poll() is not None:raise RuntimeError('Temporary worker stopped before readiness')
                path=data/'runtime.json'
                if path.exists():
                    ready=json.loads(path.read_text())
                    if ready.get('ready') and not ready.get('stopped'):break
                time.sleep(.2)
            if not ready or not ready.get('ready'):raise RuntimeError('Temporary worker did not become ready')
            health=subprocess.run(command+['health'],cwd=folder,capture_output=True,text=True,check=True,timeout=10)
            if not json.loads(health.stdout)['healthy']:raise RuntimeError('Temporary worker is not healthy')
            worker.terminate();worker.communicate(timeout=12)
            if worker.returncode!=0 or not json.loads((data/'runtime.json').read_text())['stopped']:
                raise RuntimeError('Temporary worker did not stop cleanly')
            target=root/'snapshot'
            subprocess.run(command+['backup','--output',str(target)],cwd=folder,capture_output=True,text=True,check=True,timeout=20)
            verified=subprocess.run(command+['verify-backup',str(target)],cwd=folder,capture_output=True,text=True,check=True,timeout=20)
            if not json.loads(verified.stdout)['configuration_verified']:raise RuntimeError('Configuration was not verified')
            (target/'config.reference.json').write_text('{}')
            bad=subprocess.run(command+['verify-backup',str(target)],cwd=folder,capture_output=True,text=True,timeout=20)
            if bad.returncode==0 or 'configuration differs' not in bad.stdout:
                raise RuntimeError('Changed configuration reference was not rejected')
            version=subprocess.run([executable,'--version'],cwd=folder,capture_output=True,text=True,check=True,timeout=10).stdout.strip()
            return {'status':'passed','application_version':version,'installed_outside_checkout':True,
                    'worker_start_health_stop':'passed','backup_config_verification':'passed',
                    'no_subscriptions':True,'media_downloaded':False,'notifications_sent':False}
        finally:
            if worker.poll() is None:worker.kill();worker.communicate(timeout=5)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--cli',default=shutil.which('snaparchive') or str(Path(sys.executable).parent/('snaparchive.exe' if os.name=='nt' else 'snaparchive')))
    args=parser.parse_args()
    print(json.dumps(check(args.cli)))


if __name__=='__main__':main()
