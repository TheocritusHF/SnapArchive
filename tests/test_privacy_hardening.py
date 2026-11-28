import io
import json
import os
from pathlib import Path
import stat
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

from snaparchive.app import main, safe_error
from snaparchive.archive import Archive
from snaparchive.http import HTTPClient, InvalidMediaError, atomic_json
from snaparchive.maintenance import backup, verify_backup
from test_snaparchive import PNG


class PrivacyTests(unittest.TestCase):
    def test_new_archive_and_backup_are_private_without_changing_an_existing_root(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp)
            cfg=root/'config.json'
            cfg.write_text('{"usernames":["example_creator"]}')
            mask=os.umask(0o022)
            try:
                data=root/'nested'/'archive'
                archive=Archive(data)
                archive.close()
                atomic_json(data/'metadata'/'public-reference.json',{'test':'synthetic'})
                out=root/'out'/'snapshot'
                backup(data,out,cfg)
                self.assertTrue(verify_backup(out)['configuration_verified'])
                if os.name=='posix':
                    for path in (data.parent,data,out.parent,out,data/'metadata'):
                        self.assertEqual(stat.S_IMODE(path.stat().st_mode),0o700,path)
                    for path in [data/'archive.sqlite3',data/'metadata'/'public-reference.json',*out.iterdir()]:
                        self.assertEqual(stat.S_IMODE(path.stat().st_mode),0o600,path)
                    existing=root/'existing'; existing.mkdir(mode=0o750)
                    Archive(existing).close()
                    self.assertEqual(stat.S_IMODE(existing.stat().st_mode),0o750)
            finally:
                os.umask(mask)

    def test_support_report_never_prints_config_values_or_raw_runtime_fields(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp)/'private_path_marker'
            root.mkdir()
            cfg=root/'config.json'
            cfg.write_text('{"usernames":["private_watch_name"]}')
            data=root/'data'
            atomic_json(data/'runtime.json',{'ready':True,'heartbeat_at':99999999999,'last_progress_at':99999999999,
                        'active_account':'private_watch_name','stage':'private_runtime_label','token':'synthetic_secret'})
            for expected in ('valid','invalid_or_unreadable','missing'):
                capture=io.StringIO()
                with redirect_stdout(capture):
                    self.assertEqual(main(['--config',str(cfg),'support-report']),0)
                raw=capture.getvalue()
                record=json.loads(raw)
                self.assertEqual(record['configuration'],expected)
                self.assertEqual(record['format'],'snaparchive-support-v1')
                for marker in ('private_path_marker','private_watch_name','private_runtime_label','synthetic_secret','token'):
                    self.assertNotIn(marker,raw)
                if expected=='valid':
                    cfg.write_text('{"synthetic_secret":"unexpected"}')
                elif expected=='invalid_or_unreadable':
                    cfg.unlink()

    def test_error_hides_urls_and_explicit_authorization_values(self):
        message=safe_error(ValueError('HTTPs://example.invalid/redacted Bearer fixture_auth_value SNAPARCHIVE_API_TOKEN=fixture_token_value'))
        for value in ('example.invalid','fixture_auth_value','fixture_token_value'):
            self.assertNotIn(value,message)
        self.assertIn('omitted',message)

    def test_download_byte_limit_covers_declared_and_unknown_lengths(self):
        client=HTTPClient(delay=(0,0))
        class Response(io.BytesIO):
            headers={}
            def read1(self, size):
                return self.read(min(size,2))
        with tempfile.TemporaryDirectory() as temp, patch('snaparchive.http.MAX_MEDIA_BYTES',len(PNG)):
            stem=Path(temp)/'item'
            def consume(data, headers):
                response=Response(data)
                response.headers=headers
                return lambda _,reader:reader(response)
            for headers in ({},{'Content-Length':str(len(PNG)+1)}):
                with patch.object(client,'request',consume(PNG+b'x',headers)):
                    with self.assertRaisesRegex(InvalidMediaError,'size limit'):
                        client.download('https://cdn.snapchat.com/fixture',stem)
                self.assertEqual(list(Path(temp).iterdir()),[])
            with patch.object(client,'request',consume(PNG,{})):
                saved,count,_=client.download('https://cdn.snapchat.com/fixture',stem)
            self.assertEqual(count,len(PNG))
            self.assertEqual(saved.read_bytes(),PNG)
