import contextlib
import hashlib
import io
import json
from pathlib import Path
import shutil
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from snaparchive.app import main
from snaparchive.metadata import sidecar_path
from snaparchive.archive import Archive, writer_lock
from snaparchive.quality import approve_photo, photo_candidate
from test_quality import saved_photos


class PhotoApprovalTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.archive = Archive(self.root)
        self.item = saved_photos().items[0]
        self.archive.discover([self.item])
        self.source = self.root / 'media' / 'photo.jpg'
        self.source.parent.mkdir()
        self.source.write_bytes(b'original photo')
        self.original_hash = hashlib.sha256(self.source.read_bytes()).hexdigest()
        self.archive.complete(self.item, self.source, self.source.stat().st_size, self.original_hash)
        Path(str(self.source)+'.json').write_text('retained sidecar')
        self.review = self.root / 'quality-tests' / 'tester' / 'review-run'
        self.review.mkdir(parents=True)
        (self.review / 'published.jpg').write_bytes(self.source.read_bytes())
        (self.review / 'candidate.jpg').write_bytes(b'larger reviewed photo')
        self.candidate_hash = hashlib.sha256((self.review / 'candidate.jpg').read_bytes()).hexdigest()
        self.report = {'username': 'tester', 'results': [{
            'key': self.item.key, 'identity': self.item.identity, 'collection': self.item.collection,
            'status': 'review_required', 'candidate_url': photo_candidate(self.item),
            'published': self.inspect(self.review / 'published.jpg'),
            'candidate': self.inspect(self.review / 'candidate.jpg')}]}
        self.save_report()

    def tearDown(self):
        self.archive.close()
        self.temp.cleanup()

    def inspect(self, path):
        path = Path(path)
        small = path.name in {'photo.jpg', 'published.jpg'}
        return {'path': path.name, 'bytes': path.stat().st_size,
                'sha256': hashlib.sha256(path.read_bytes()).hexdigest(),
                'width': 720 if small else 1242, 'height': 1280 if small else 2208}

    def save_report(self):
        (self.review / 'report.json').write_text(json.dumps(self.report))

    def approve(self, **changes):
        values = dict(owner='tester', review_dir=self.review, key=self.item.key,
                      published_sha256=self.original_hash, candidate_sha256=self.candidate_hash)
        values.update(changes)
        with patch('snaparchive.quality.inspect_photo', side_effect=self.inspect), \
             patch('snaparchive.quality.similarity', return_value=.948881), \
             patch('snaparchive.quality.shutil.which', return_value='/test/bin'):
            return approve_photo(self.archive, **values)

    def assert_original_active(self):
        self.assertEqual(self.archive.row(self.item.key)['sha256'], self.original_hash)
        self.assertTrue(self.archive.valid(self.item.key, True))

    def test_reviewed_low_score_adoption_preserves_files_identity_and_audits(self):
        before = {p.name: p.read_bytes() for p in self.review.iterdir()}
        result = self.approve()
        self.assertEqual(result['status'], 'upgraded')
        self.assertEqual(result['ssim_at_published_size'], .948881)
        self.assertEqual(result['manual_approval']['candidate_sha256'], self.candidate_hash)
        self.assertEqual(result['manual_approval']['automatic_ssim_threshold'], .95)
        self.assertEqual(self.archive.row(self.item.key)['identity'], self.item.identity)
        self.assertEqual(self.archive.db.execute('SELECT count(*) FROM media').fetchone()[0], 1)
        self.assertTrue(self.archive.valid(self.item.key, True))
        self.assertEqual(self.source.read_bytes(), b'original photo')
        self.assertEqual(Path(str(self.source)+'.json').read_text(), 'retained sidecar')
        self.assertEqual(before, {p.name: p.read_bytes() for p in self.review.iterdir()})
        self.assertEqual(self.archive.audit_originals(), {'originals_checked': 1, 'invalid_originals': []})
        sidecar = json.loads(sidecar_path(self.root,self.root / self.archive.row(self.item.key)['path']).read_text())
        self.assertEqual(sidecar['media_info']['validation'], 'ffprobe_and_manual_review')
        self.assertEqual(sidecar['photo_upgrade']['manual_approval'], result['manual_approval'])

    def test_repeat_skips_without_another_journal_or_file(self):
        self.approve()
        files = list((self.root / 'media').iterdir())
        self.assertEqual(self.approve()['status'], 'already_upgraded')
        self.assertEqual(files, list((self.root / 'media').iterdir()))
        self.assertEqual(self.archive.db.execute('SELECT count(*) FROM photo_upgrades').fetchone()[0], 1)

    def test_bad_key_hash_owner_or_folder_rejected(self):
        for changes in ({'key': 'a'*64}, {'key': 'short'}, {'published_sha256': 'a'*64},
                        {'candidate_sha256': 'b'*64}, {'owner': 'other'}, {'review_dir': self.root}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.approve(**changes)
            self.assert_original_active()

    def test_report_identity_and_url_must_match_archive(self):
        row = self.report['results'][0]
        for name, value in (('identity', 'different'), ('collection', 'other'),
                            ('candidate_url', 'https://cf-st.sc-cdn.net/d/other.1023.IRZXSOY')):
            old = row[name]; row[name] = value; self.save_report()
            with self.subTest(name=name), self.assertRaises(ValueError): self.approve()
            self.assert_original_active()
            row[name] = old

    def test_report_ambiguity_and_wrong_username_rejected(self):
        self.report['results'].append(dict(self.report['results'][0])); self.save_report()
        with self.assertRaises(ValueError): self.approve()
        self.report['results'].pop(); self.report['username'] = 'other'; self.save_report()
        with self.assertRaises(ValueError): self.approve()
        self.assert_original_active()

    def test_changed_review_files_rejected(self):
        for filename in ('candidate.jpg', 'published.jpg'):
            path = self.review / filename; original = path.read_bytes(); path.write_bytes(b'changed')
            with self.subTest(filename=filename), self.assertRaises(ValueError): self.approve()
            self.assert_original_active(); path.write_bytes(original)

    def test_changed_archive_original_rejected(self):
        self.source.write_bytes(b'corrupted original')
        with self.assertRaises(ValueError): self.approve()
        self.assertEqual(self.archive.db.execute('SELECT count(*) FROM photo_upgrades').fetchone()[0], 0)

    def test_path_traversal_and_symlink_escape_rejected(self):
        entry = self.report['results'][0]['candidate']
        entry['path'] = '../../media/photo.jpg'; self.save_report()
        with self.assertRaises(ValueError): self.approve()
        external = self.root / 'external.jpg'; external.write_bytes(b'larger reviewed photo')
        (self.review / 'escape.jpg').symlink_to(external)
        entry['path'] = 'escape.jpg'; self.save_report()
        with self.assertRaises(ValueError): self.approve()
        self.assert_original_active()

    def test_geometry_still_required(self):
        self.report['results'][0]['candidate']['height'] = 2400; self.save_report()
        base_inspect = self.inspect
        def changed(path):
            info = base_inspect(path)
            if Path(path).name == 'candidate.jpg': info['height'] = 2400
            return info
        with patch.object(self, 'inspect', side_effect=changed), self.assertRaises(ValueError): self.approve()
        self.assert_original_active()

    def test_copy_change_cancelled_before_journal(self):
        def changed_copy(source, destination): Path(destination).write_bytes(b'changed during copy')
        with patch('snaparchive.quality.shutil.copyfile', side_effect=changed_copy), self.assertRaises(ValueError):
            self.approve()
        self.assert_original_active()
        self.assertEqual(self.archive.db.execute('SELECT count(*) FROM photo_upgrades').fetchone()[0], 0)

    def test_missing_dependency_rejected(self):
        with patch('snaparchive.quality.shutil.which', return_value=None), self.assertRaises(ValueError):
            approve_photo(self.archive, 'tester', self.review, self.item.key, self.original_hash, self.candidate_hash)
        self.assert_original_active()

    def test_pending_adoption_recovers_on_reopen(self):
        with patch.object(self.archive, 'promote_photo_upgrade', side_effect=sqlite3.OperationalError('interrupted')):
            with self.assertRaises(sqlite3.OperationalError): self.approve()
        self.assert_original_active()
        self.archive.close(); self.archive = Archive(self.root)
        self.assertEqual(self.archive.row(self.item.key)['sha256'], self.candidate_hash)
        self.assertTrue(self.archive.valid(self.item.key, True))
        self.assertEqual(self.archive.audit_originals()['invalid_originals'], [])
        self.assertEqual(self.approve()['status'], 'already_upgraded')

    def test_damaged_adopted_file_restores_retained_original(self):
        self.approve()
        active = self.root / self.archive.row(self.item.key)['path']
        active.write_bytes(b'damaged candidate')
        self.archive.close(); self.archive = Archive(self.root)
        self.assert_original_active()
        self.assertEqual(self.archive.photo_recovery[0]['status'], 'restored_original')
        self.assertEqual(self.archive.audit_originals()['invalid_originals'], [])

    def test_cli_is_offline_and_respects_writer_lock(self):
        cfg = self.root / 'config.json'
        cfg.write_text(json.dumps({'archive_dir': str(self.root), 'usernames': ['tester']}))
        command = ['--config', str(cfg), 'approve-photo', 'tester', str(self.review), '--key', self.item.key,
                   '--published-sha256', self.original_hash, '--candidate-sha256', self.candidate_hash]
        with patch('snaparchive.app.HTTPClient', side_effect=AssertionError('must stay offline')), \
             contextlib.redirect_stdout(io.StringIO()), writer_lock(self.root / 'writer.lock'):
            self.assertEqual(main(command), 1)
        self.assert_original_active()
        with patch('snaparchive.app.HTTPClient', side_effect=AssertionError('must stay offline')), \
             patch('snaparchive.quality.inspect_photo', side_effect=self.inspect), \
             patch('snaparchive.quality.similarity', return_value=.948881), \
             patch('snaparchive.quality.shutil.which', return_value='/test/bin'), \
             contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(main(command), 0)
            self.assertEqual(main(command), 0)
        self.assertTrue(self.archive.valid(self.item.key, True))


if __name__ == '__main__':
    unittest.main()
