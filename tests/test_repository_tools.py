import importlib.util
import hashlib
from pathlib import Path
import subprocess
import tempfile
import unittest
import zipfile
import sys

TOOLS=Path(__file__).resolve().parents[1]/'tools'
sys.path.insert(0,str(TOOLS))
import check_repository
import package_release


class RepositoryTests(unittest.TestCase):
    def test_private_paths_and_credential_patterns_are_rejected(self):
        for name in ['config.json','.env','data/runtime.json','x/archive.sqlite3','backups/save.json','x/private.pem']:
            with self.subTest(name=name): self.assertTrue(check_repository.problems(name,b'{}'))
        secret=b'ghp_'+b'x'*36
        self.assertTrue(check_repository.problems('example.py',secret))
        for name in ['config.example.json','.env.example','snaparchive/metadata.py']:
            self.assertFalse(check_repository.problems(name,b'{}'))
        for name in ['diagnostic.json','photo.jpg','docker-compose.override.yaml']:
            self.assertTrue(check_repository.source_type(name,b'{}'))
        self.assertTrue(check_repository.source_type('note.md',b'\0'))

    def test_public_packager_refuses_unlicensed_or_dirty_tree_and_excludes_ignored_data(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder)/'repo';root.mkdir();out=Path(folder)/'out'
            def git(*args):
                return subprocess.run(['git',*args],cwd=root,capture_output=True,check=True)
            git('init','-b','main')
            with self.assertRaises(ValueError): package_release.build(root,out)
            (root/'LICENSE').write_text('Synthetic test license. Not the project license.')
            (root/'.gitignore').write_text('data/\nconfig.json\n')
            (root/'data').mkdir();(root/'data/secret.txt').write_text('private fixture')
            (root/'config.json').write_text('private fixture')
            (root/'README.md').write_text('Synthetic source fixture')
            (root/'snaparchive').mkdir()
            (root/'snaparchive/__init__.py').write_text('__version__ = "9.8.7"\n')
            (root/'release-files.txt').write_text('.gitignore\nLICENSE\nREADME.md\nrelease-files.txt\nsnaparchive/__init__.py\n')
            git('add','LICENSE','.gitignore','README.md','release-files.txt','snaparchive/__init__.py')
            with self.assertRaises(ValueError): package_release.build(root,out)
            git('-c','user.name=Fixture','-c','user.email=fixture@example.invalid','commit','-m','Synthetic release fixture')
            path=package_release.build(root,out)
            with zipfile.ZipFile(path) as archive:
                names=archive.namelist()
            self.assertEqual(path.name,'SnapArchive-9.8.7.zip')
            self.assertEqual(len(names),5)
            self.assertFalse(any('secret' in name or name.endswith('/config.json') for name in names))
            self.assertTrue(path.with_suffix('.sha256').is_file())
            self.assertEqual(package_release.verify(root,path)[0],5)
            with zipfile.ZipFile(path,'a') as archive:
                archive.writestr('SnapArchive-9.8.7/extra.txt','synthetic extra')
            path.with_suffix('.sha256').write_text(f'{hashlib.sha256(path.read_bytes()).hexdigest()}  {path.name}\n')
            with self.assertRaisesRegex(ValueError,'unexpected or duplicate'):
                package_release.verify(root,path)
            (root/'private-notes.md').write_text('Synthetic removed export fixture')
            git('add','private-notes.md')
            git('-c','user.name=Fixture','-c','user.email=fixture@example.invalid','commit','-m','Accidental export fixture')
            with self.assertRaisesRegex(ValueError,'unlisted tracked file'):
                package_release.build(root,Path(folder)/'second')

    def test_history_checks_a_secret_even_after_file_is_deleted(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder)
            def git(*args): return check_repository.git_bytes(root,*args)
            git('init','-b','main')
            name='old.md'
            (root/name).write_text('ghp_'+'x'*36)
            git('add',name)
            git('-c','user.name=Fixture','-c','user.email=fixture@example.invalid','commit','-m','Old synthetic fixture')
            git('rm',name)
            git('-c','user.name=Fixture','-c','user.email=fixture@example.invalid','commit','-m','Remove old fixture')
            _,_,issues=check_repository.audit_history(root)
            self.assertEqual(len(issues),1)
            self.assertTrue(issues[0][0].endswith(':old.md'))
