"""Installer transaction guards using synthetic source and isolated folders."""
import importlib.util
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('reader_installer', ROOT / 'tools/install_app_router_compat.py')
installer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(installer)


class ReaderInstallerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.project = Path(self.temp.name) / 'installed'
        package = self.project / 'snaparchive'; package.mkdir(parents=True)
        (package / '__init__.py').write_text('__version__="0.6.0"\n')
        # Source baseline hashes are replaced only in the fixture. The real
        # installer accepts the independently rehearsed production hashes.
        old_archive = b'class Archive:\n    def discover(self, items):\n' + installer.BEFORE.encode() + b'\n'
        old_extract = b'# synthetic reviewed reader baseline\n'
        (package / 'archive.py').write_bytes(old_archive)
        (package / 'extract.py').write_bytes(old_extract)
        (self.project / 'config.json').write_text('{"keep":"private settings"}')
        (self.project / 'compose.yaml').write_text('services: {}')
        (self.project / 'data').mkdir()
        (self.project / 'data' / 'sentinel.bin').write_bytes(b'archive state and media are not changed')
        self.before = self.files()
        self.patches = [patch.object(installer, 'BASE_ARCHIVE', {installer.digest(old_archive)}),
                        patch.object(installer, 'BASE_EXTRACT', {installer.digest(old_extract)})]
        for p in self.patches: p.start()

    def tearDown(self):
        for p in reversed(self.patches): p.stop()
        self.temp.cleanup()

    def files(self):
        return {p.relative_to(self.project).as_posix(): p.read_bytes()
                for p in self.project.rglob('*') if p.is_file()}

    def test_dry_run_does_not_write_project_or_query_docker(self):
        with patch.object(installer, 'stopped') as stop:
            result = installer.install(self.project)
        stop.assert_not_called()
        self.assertEqual(result['status'], 'dry_run_passed')
        self.assertEqual(self.files(), self.before)

    def test_apply_is_idempotent_and_exact_rollback_retains_private_state(self):
        with patch.object(installer, 'stopped'):
            result = installer.install(self.project, True)
            self.assertEqual(installer.install(self.project, True)['status'], 'already_installed')
            self.assertEqual(installer.version(self.project), '0.6.0')
            self.assertEqual(installer.rollback(self.project, result['rollback_backup'])['status'], 'rolled_back')
        self.assertEqual(self.files(), self.before)

    def test_unknown_reader_drift_refused_without_changes(self):
        (self.project / 'snaparchive/extract.py').write_text('# another version')
        before = self.files()
        with self.assertRaisesRegex(ValueError, 'differs'):
            installer.install(self.project, True)
        self.assertEqual(self.files(), before)

    def test_running_service_prevents_source_writes(self):
        with patch.object(installer, 'stopped', side_effect=RuntimeError('running')):
            with self.assertRaisesRegex(RuntimeError, 'running'):
                installer.install(self.project, True)
        self.assertEqual(self.files(), self.before)

    def test_mid_apply_failure_restores_every_original_byte(self):
        write = installer.atomic_write; count = 0
        def fail_once(path, raw):
            nonlocal count
            count += 1
            if count == 2: raise OSError('simulated interruption')
            write(path, raw)
        with patch.object(installer, 'stopped'), patch.object(installer, 'atomic_write', fail_once):
            with self.assertRaisesRegex(OSError, 'simulated'):
                installer.install(self.project, True)
        self.assertEqual(self.files(), self.before)

    def test_rollback_refuses_later_source_edits(self):
        with patch.object(installer, 'stopped'):
            result = installer.install(self.project, True)
            (self.project / 'snaparchive/extract.py').write_text('# a later edit')
            before = self.files()
            with self.assertRaisesRegex(ValueError, 'changed since installation'):
                installer.rollback(self.project, result['rollback_backup'])
        self.assertEqual(self.files(), before)

    def test_existing_unknown_app_router_module_is_not_overwritten(self):
        (self.project / 'snaparchive/app_router.py').write_text('# custom module')
        before = self.files()
        with self.assertRaisesRegex(ValueError, 'existing App Router'):
            installer.install(self.project, True)
        self.assertEqual(self.files(), before)


if __name__ == '__main__': unittest.main()
