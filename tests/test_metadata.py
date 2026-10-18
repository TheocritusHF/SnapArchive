import contextlib
import hashlib
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from snaparchive.app import download_item, main
from snaparchive.archive import Archive, writer_lock
from snaparchive.http import atomic_json
from snaparchive.metadata import migrate_sidecars, sidecar_path
from snaparchive.quality import commit_photo_upgrade
from test_quality import saved_photos


class MetadataTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.item = saved_photos().items[0]
        self.archive = Archive(self.root)
        self.archive.discover([self.item])
        self.media = self.root / 'media' / self.item.username / 'SavedStories' / 'collection' / 'photo.jpg'
        self.media.parent.mkdir(parents=True)
        self.media.write_bytes(b'untouched media')
        self.digest = hashlib.sha256(self.media.read_bytes()).hexdigest()
        self.archive.complete(self.item, self.media, self.media.stat().st_size, self.digest)
        self.legacy = Path(str(self.media) + '.json')
        self.raw = json.dumps({'key': self.item.key, 'sha256': self.digest, 'caption': 'hello \u00e6'}, ensure_ascii=False).encode()
        self.legacy.write_bytes(self.raw)
        self.archive.db.execute('PRAGMA wal_checkpoint(TRUNCATE)')
        self.db_before = (self.root / 'archive.sqlite3').read_bytes()

    def tearDown(self):
        self.archive.close()
        self.temp.cleanup()

    def test_preview_changes_no_files_or_database(self):
        before = {p.relative_to(self.root): p.read_bytes() for p in self.root.rglob('*') if p.is_file()}
        result = migrate_sidecars(self.root)
        self.assertEqual((result['ready'], result['moved'], result['issues']), (1, 0, []))
        self.assertEqual(before, {p.relative_to(self.root): p.read_bytes() for p in self.root.rglob('*') if p.is_file()})

    def test_move_repeat_reverse_preserves_bytes_media_and_database(self):
        target = sidecar_path(self.root, self.media)
        expected = self.root / 'metadata' / self.item.username / 'SavedStories' / 'collection' / 'photo.jpg.json'
        self.assertEqual(target, expected)
        result = migrate_sidecars(self.root, apply=True)
        self.assertEqual((result['moved'], result['issues']), (1, []))
        self.assertFalse(self.legacy.exists())
        self.assertEqual(target.read_bytes(), self.raw)
        self.assertEqual(migrate_sidecars(self.root, apply=True)['found'], 0)
        self.assertTrue(self.archive.valid(self.item.key, True))
        self.assertEqual((self.root / 'archive.sqlite3').read_bytes(), self.db_before)
        self.assertEqual(migrate_sidecars(self.root, restore_adjacent=True)['ready'], 1)
        result = migrate_sidecars(self.root, apply=True, restore_adjacent=True)
        self.assertEqual(result['moved'], 1)
        self.assertEqual(self.legacy.read_bytes(), self.raw)
        self.assertFalse(target.exists())
        self.assertEqual(self.media.read_bytes(), b'untouched media')

    def test_conflict_is_never_overwritten(self):
        target = sidecar_path(self.root, self.media)
        target.parent.mkdir(parents=True)
        target.write_bytes(b'other metadata')
        result = migrate_sidecars(self.root, apply=True)
        self.assertEqual(len(result['issues']), 1)
        self.assertEqual(target.read_bytes(), b'other metadata')
        self.assertEqual(self.legacy.read_bytes(), self.raw)

    def test_interrupted_after_publish_is_resumable(self):
        real_unlink = Path.unlink
        def fail_legacy(path, *args, **kwargs):
            if path == self.legacy:
                raise PermissionError('simulated interrupted cleanup')
            return real_unlink(path, *args, **kwargs)
        with patch.object(Path, 'unlink', fail_legacy):
            result = migrate_sidecars(self.root, apply=True)
        self.assertEqual(len(result['issues']), 1)
        self.assertEqual(sidecar_path(self.root, self.media).read_bytes(), self.raw)
        self.assertTrue(self.legacy.exists())
        result = migrate_sidecars(self.root, apply=True)
        self.assertEqual(result['identical_legacy_removed'], 1)
        self.assertFalse(result['issues'])

    def test_copy_failure_retains_legacy_and_cleans_temporary_file(self):
        with patch('snaparchive.metadata.os.link', side_effect=OSError('simulated filesystem failure')):
            result = migrate_sidecars(self.root, apply=True)
        self.assertEqual(len(result['issues']), 1)
        self.assertEqual(self.legacy.read_bytes(), self.raw)
        self.assertFalse(sidecar_path(self.root, self.media).exists())
        self.assertFalse(list((self.root / 'metadata').rglob('*.tmp')))

    def test_unknown_invalid_and_mismatched_json_are_retained(self):
        unknown = self.media.parent / 'notes.json'
        unknown.write_text('{}')
        for raw in [b'not JSON', b'[]', json.dumps({'key': self.item.key, 'sha256': 'wrong'}).encode()]:
            self.legacy.write_bytes(raw)
            result = migrate_sidecars(self.root, apply=True)
            self.assertEqual(len(result['issues']), 2)
            self.assertEqual(self.legacy.read_bytes(), raw)
            self.assertTrue(unknown.exists())

    @unittest.skipUnless(hasattr(os, 'symlink'), 'symlink support required')
    def test_symlinks_and_traversal_cannot_escape_archive(self):
        with tempfile.TemporaryDirectory() as other:
            (self.root / 'metadata').symlink_to(other, target_is_directory=True)
            with self.assertRaises(ValueError):
                sidecar_path(self.root, self.media)
            with self.assertRaises(ValueError):
                sidecar_path(self.root, self.root / 'media' / '..' / 'escape.jpg')
            with self.assertRaises(ValueError):
                sidecar_path(self.root, Path(other) / 'outside.jpg')

    def test_future_download_writes_only_separate_metadata(self):
        class Client:
            def download(_, url, stem):
                path = stem.with_suffix('.jpg')
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(b'new photo')
                return path, 9, hashlib.sha256(b'new photo').hexdigest()
        with patch('snaparchive.app.check_decodable', return_value={'validation': 'test'}):
            media, size, digest = download_item(Client(), self.item, self.root)
        self.assertFalse(Path(str(media) + '.json').exists())
        value = json.loads(sidecar_path(self.root, media).read_text())
        self.assertEqual((value['key'], value['sha256'], value['bytes']), (self.item.key, digest, size))

    def pending_upgrade(self):
        candidate_file = self.root / 'candidate.jpg'
        candidate_file.write_bytes(b'upgraded image')
        row = self.archive.row(self.item.key)
        source = {'path': row['path'], 'bytes': row['bytes'], 'sha256': row['sha256']}
        candidate = {'bytes': candidate_file.stat().st_size,
                     'sha256': hashlib.sha256(candidate_file.read_bytes()).hexdigest(), 'width': 1242, 'height': 2208}
        with patch.object(self.archive, 'promote_photo_upgrade', side_effect=RuntimeError('stop before commit')):
            with self.assertRaises(RuntimeError):
                commit_photo_upgrade(self.archive, self.item, row, source, candidate, candidate_file, self.item.url, .99)
        return self.archive.latest_photo_upgrade(self.item.key)

    def reopen_and_check_upgrade(self):
        self.archive.close()
        self.archive = Archive(self.root)
        self.assertEqual(self.archive.latest_photo_upgrade(self.item.key)['status'], 'completed')
        self.assertTrue(self.archive.valid(self.item.key, True))
        self.assertEqual(self.archive.audit_originals()['invalid_originals'], [])

    def test_pending_upgrade_recovers_with_new_metadata(self):
        self.pending_upgrade()
        self.reopen_and_check_upgrade()

    def test_pending_legacy_upgrade_recovers_before_migration(self):
        upgrade = self.pending_upgrade()
        target = self.root / upgrade['target_path']
        sidecar_path(self.root, target).replace(Path(str(target) + '.json'))
        self.reopen_and_check_upgrade()

    def test_pending_legacy_upgrade_recovers_after_migration_without_changing_db(self):
        upgrade = self.pending_upgrade()
        target = self.root / upgrade['target_path']
        sidecar_path(self.root, target).replace(Path(str(target) + '.json'))
        before = [tuple(row) for row in self.archive.db.execute('SELECT * FROM photo_upgrades')]
        result = migrate_sidecars(self.root, apply=True)
        self.assertEqual((result['moved'], result['issues']), (2, []))
        self.assertEqual(before, [tuple(row) for row in self.archive.db.execute('SELECT * FROM photo_upgrades')])
        self.reopen_and_check_upgrade()

    def test_cli_is_offline_and_does_not_recover_pending_database_rows(self):
        self.pending_upgrade()
        config = self.root / 'config.json'
        config.write_text(json.dumps({'archive_dir': str(self.root)}))
        with patch('snaparchive.app.HTTPClient', side_effect=AssertionError('network not allowed')), contextlib.redirect_stdout(io.StringIO()) as output:
            self.assertEqual(main(['--config', str(config), 'migrate-metadata']), 0)
        self.assertEqual(json.loads(output.getvalue())['mode'], 'preview')
        self.assertEqual(self.archive.latest_photo_upgrade(self.item.key)['status'], 'pending')

    def test_cli_refuses_concurrent_writer(self):
        config = self.root / 'config.json'
        config.write_text(json.dumps({'archive_dir': str(self.root)}))
        with writer_lock(self.root / 'writer.lock'), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(main(['--config', str(config), 'migrate-metadata', '--apply']), 1)
        self.assertTrue(self.legacy.exists())


if __name__ == '__main__':
    unittest.main()
