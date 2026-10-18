"""Local HTTP fixtures only; production URL validation is never relaxed in code."""
import contextlib
import io
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import tempfile
import threading
import unittest
from unittest.mock import patch
from urllib.parse import urlsplit

from snaparchive.http import HTTPClient, InvalidMediaError, validate_url
from snaparchive.streams import guarded_downloader


@contextlib.contextmanager
def server(routes):
    hits = []
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_): pass
        def do_GET(self):
            hits.append(self.path)
            code, headers, body = routes[self.path]
            self.send_response(code)
            for key, value in headers.items(): self.send_header(key, value)
            self.end_headers()
            self.wfile.write(body)
    http = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    thread = threading.Thread(target=http.serve_forever, daemon=True)
    thread.start()
    try: yield f'http://127.0.0.1:{http.server_port}', hits
    finally:
        http.shutdown(); http.server_close(); thread.join(timeout=2)


class StreamGuardTests(unittest.TestCase):
    def options(self, folder):
        return {'quiet': True, 'no_warnings': True, 'noprogress': True,
                'outtmpl': folder+'/media.%(ext)s', 'retries': 0,
                'fragment_retries': 0, 'socket_timeout': 2,
                'concurrent_fragment_downloads': 1}

    def test_first_request_and_handler_selection_are_guarded(self):
        with tempfile.TemporaryDirectory() as folder:
            with guarded_downloader(HTTPClient((0,0),1),self.options(folder)) as ydl:
                self.assertEqual(list(ydl._request_director.handlers), ['GuardedUrllib'])
                for url in ['http://127.0.0.1/private', 'file:///private',
                            'https://example.com/private', 'https://user:secret@sc-cdn.net/a']:
                    with self.subTest(url=url), self.assertRaises(Exception): ydl.urlopen(url)

    def test_different_dependency_version_is_rejected(self):
        with patch('yt_dlp.version.__version__', '2099.01.01'):
            with self.assertRaises(InvalidMediaError): guarded_downloader(HTTPClient(), {})

    def test_forbidden_redirect_master_segment_map_and_key_never_reached(self):
        with server({'/blocked':(200,{},b'not media')}) as (forbidden,hits):
            variants={
                'redirect':(302,{'Location':forbidden+'/blocked'},b''),
                'master':(200,{},f'#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=100000\n{forbidden}/blocked\n'.encode()),
                'segment':(200,{},f'#EXTM3U\n#EXT-X-TARGETDURATION:1\n#EXTINF:1,\n{forbidden}/blocked\n#EXT-X-ENDLIST\n'.encode()),
                'map':(200,{},f'#EXTM3U\n#EXT-X-VERSION:7\n#EXT-X-TARGETDURATION:1\n#EXT-X-MAP:URI="{forbidden}/blocked"\n#EXTINF:1,\nlocal.ts\n#EXT-X-ENDLIST\n'.encode()),
                'key':(200,{},f'#EXTM3U\n#EXT-X-TARGETDURATION:1\n#EXT-X-KEY:METHOD=AES-128,URI="{forbidden}/blocked"\n#EXTINF:1,\nlocal.ts\n#EXT-X-ENDLIST\n'.encode()),
            }
            for label, response in variants.items():
                with self.subTest(label=label),server({'/sample.m3u8':response}) as (allowed,_):
                    def fixture_policy(url):
                        if urlsplit(url).netloc==urlsplit(allowed).netloc: return
                        validate_url(url)
                    with tempfile.TemporaryDirectory() as folder,patch('snaparchive.streams.validate_url',fixture_policy):
                        with patch('yt_dlp.downloader.external.FFmpegFD.real_download',side_effect=AssertionError('external networking used')) as external:
                            with guarded_downloader(HTTPClient((0,0),1),self.options(folder)) as ydl:
                                with contextlib.redirect_stderr(io.StringIO()),self.assertRaises(Exception):
                                    ydl.extract_info(allowed+'/sample.m3u8',download=True)
                            external.assert_not_called()
                    self.assertEqual(hits,[])

    def test_live_and_non_native_protocols_cannot_launch_external_downloaders(self):
        with tempfile.TemporaryDirectory() as folder,guarded_downloader(HTTPClient((0,0),1),self.options(folder)) as ydl:
            for info in [{'url':'https://sc-cdn.net/stream','protocol':'rtmp'},
                         {'url':'https://sc-cdn.net/a.m3u8','is_live':True},
                         {'url':'https://sc-cdn.net/a.m3u8','section_start':1}]:
                with self.subTest(info=info),self.assertRaises(InvalidMediaError): ydl.dl(folder+'/media',info)
