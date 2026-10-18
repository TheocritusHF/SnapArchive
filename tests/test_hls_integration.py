"""Optional local integration test: real FFmpeg HLS -> yt-dlp -> validated archive file."""
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import importlib.util
import shutil
import subprocess
import tempfile
import threading
import unittest
from unittest.mock import patch

from snaparchive.app import check_decodable, download_stream
from snaparchive.extract import Media
from snaparchive.http import HTTPClient


class QuietHandler(SimpleHTTPRequestHandler):
    def log_message(self, *_):
        pass


@unittest.skipUnless(importlib.util.find_spec('yt_dlp') and shutil.which('ffmpeg') and shutil.which('ffprobe'),
                     'Optional HLS integration requires yt-dlp, FFmpeg and ffprobe')
class HLSTest(unittest.TestCase):
    def test_manifest_download_is_decodable(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);source=root/'source';source.mkdir()
            subprocess.run(['ffmpeg','-v','error','-f','lavfi','-i','testsrc=size=64x64:rate=10',
                            '-f','lavfi','-i','sine=frequency=440','-t','1','-c:v','libx264','-pix_fmt','yuv420p',
                            '-c:a','aac','-hls_time','1','-hls_list_size','0',str(source/'sample.m3u8')],check=True,timeout=30)
            server=ThreadingHTTPServer(('127.0.0.1',0),partial(QuietHandler,directory=str(source)))
            thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
            url=f'http://127.0.0.1:{server.server_port}/sample.m3u8'
            item=Media('a'*64,'tester','snap:stream','Stories','current',url,None,1)
            try:
                # Test-only relaxation for our local fixture; production host checks remain enabled.
                with patch('snaparchive.app.validate_url',lambda u:None), patch('snaparchive.streams.validate_url',lambda u:None):
                    path,size,digest=download_stream(HTTPClient(delay=(0,0),retries=1),item,root/'output'/'file')
                self.assertGreater(size,0);self.assertEqual(len(digest),64)
                self.assertEqual(check_decodable(path)['streams'][0]['width'],64)
                self.assertFalse(list((root/'output').glob('stream_*')))
            finally:
                server.shutdown();server.server_close();thread.join(timeout=2)
