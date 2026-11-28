import contextlib
import io
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from snaparchive.archive import Archive
from snaparchive.health import RuntimeState
from snaparchive.maintenance import backup, verify_backup
from test_repository_tools import check_repository


class ReleaseAuditTests(unittest.TestCase):
    def test_empty_snapshot_cannot_verify_a_missing_media_root(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);data=root/'data';archive=Archive(data);archive.close()
            target=root/'snapshot';backup(data,target)
            with self.assertRaisesRegex(ValueError,'existing directory'):
                verify_backup(target,root/'missing-copy')
            self.assertEqual(verify_backup(target,data)['media_files_checked'],0)
            self.assertEqual(verify_backup(target)['mode'],'state_only')

    def test_backup_verifier_rejects_changed_configuration_reference(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);state=root/'data';a=Archive(state);a.close()
            config=root/'config.json';config.write_text('{"usernames":[]}')
            target=root/'snapshot';backup(state,target,config)
            (target/'config.reference.json').write_text('{"usernames":["someone"]}')
            with self.assertRaises(ValueError):verify_backup(target)

    def test_failed_config_copy_does_not_publish_a_completed_manifest(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);a=Archive(root/'data');a.close()
            target=root/'snapshot'
            with self.assertRaises(FileNotFoundError):backup(root/'data',target,root/'missing-config.json')
            self.assertFalse((target/'manifest.json').exists())

    def test_legacy_backup_is_supported_without_claiming_config_verification(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);a=Archive(root/'data');a.close()
            target=root/'snapshot';backup(root/'data',target)
            manifest=target/'manifest.json';value=json.loads(manifest.read_text())
            value['format']='snaparchive-state-backup-v1'
            value.pop('configuration_included');value.pop('configuration_sha256')
            manifest.write_text(json.dumps(value))
            self.assertEqual(verify_backup(target)['restore_test'],'passed')
            self.assertFalse(verify_backup(target)['configuration_verified'])

    def test_incomplete_backup_manifests_fail_with_a_controlled_error(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);a=Archive(root/'data');a.close()
            target=root/'snapshot';backup(root/'data',target)
            manifest=target/'manifest.json';original=json.loads(manifest.read_text())
            for key in ['inspection','database_sha256']:
                changed=dict(original);changed.pop(key);manifest.write_text(json.dumps(changed))
                with self.subTest(key=key),self.assertRaises(ValueError):verify_backup(target)

    def test_sqlite_sidecars_and_backup_configuration_are_not_publishable_source(self):
        for name in ['archive.sqlite3-wal','state.db-shm','state.db-journal','config.reference.json','snaparchive.sqlite','cookies.txt']:
            with self.subTest(name=name):self.assertTrue(check_repository.problems(name,b'private fixture'))

    def test_leaving_recovery_clears_obsolete_progress_and_wait_details(self):
        with tempfile.TemporaryDirectory() as folder:
            runtime=RuntimeState(folder)
            try:
                runtime.update('recovery',processed=3,total=9,attempt=2,wait_seconds=90,expected_until=9999999999)
                runtime.update('waiting',ready=True)
                value=runtime.snapshot()
                for key in ['processed','total','attempt','wait_seconds','expected_until']:self.assertNotIn(key,value)
            finally:runtime.close()

    def test_recovery_reports_the_final_record_as_processed(self):
        with tempfile.TemporaryDirectory() as folder:
            a=Archive(folder);events=[]
            try:
                source={'path':'media/source.jpg','bytes':1,'sha256':'a'*64}
                target={'path':'media/target.jpg','bytes':1,'sha256':'b'*64}
                a.begin_photo_upgrade('c'*64,source,target,{})
                a.progress=lambda stage,**fields:events.append(fields)
                a.recover_photo_upgrades()
                self.assertEqual(events[-1],{'processed':1,'total':1})
            finally:a.close()

    def test_capabilities_report_version_without_touching_archive_or_queues(self):
        from snaparchive.control import Control
        from snaparchive import __version__
        with tempfile.TemporaryDirectory() as folder:
            control=Control(folder,threading.Event(),threading.Event(),[])
            with patch.object(control,'connect',side_effect=AssertionError('capabilities must not open state')):
                result=control.dispatch('GET','/v1/capabilities',{}, {})
            self.assertEqual(result['api_version'],1)
            self.assertEqual(result['application_version'],__version__)
            self.assertEqual(result['limits']['attachments'],10)

    def test_continuously_due_discovery_does_not_starve_a_queued_story(self):
        from snaparchive.app import DEFAULTS
        from snaparchive.scheduler import FairScheduler
        from snaparchive.http import HTTPClient
        from test_priorities import fixture
        from test_snaparchive import Response
        with tempfile.TemporaryDirectory() as folder:
            archive=Archive(folder)
            try:
                cfg={**DEFAULTS,'archive_dir':Path(folder),'usernames':['alpha'],'request_delay_seconds':[0,0]}
                scheduler=FairScheduler(archive,HTTPClient((0,0),1),cfg)
                with patch('snaparchive.app.snapshot',return_value=fixture('alpha',stories=1)),contextlib.redirect_stdout(io.StringIO()):
                    scheduler.step()
                    with patch.object(scheduler,'due',return_value=[(0,'alpha',0)]),patch('snaparchive.http.urlopen',side_effect=lambda *a,**k:Response()):
                        scheduler.step()
                count=archive.db.execute("SELECT COUNT(*) FROM media WHERE status='completed'").fetchone()[0]
                self.assertEqual(count,1)
            finally:archive.close()
