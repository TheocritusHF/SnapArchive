"""Restricted HLS adapter for the exact yt-dlp release in requirements.txt.

No global yt-dlp registry or installed dependency is modified. Unsupported
streams fail closed rather than handing remote URLs to an external process.
"""
import re
import time

from .http import InvalidMediaError, validate_url


def guarded_downloader(client, options):
    import yt_dlp
    from yt_dlp.downloader.hls import HlsFD
    from yt_dlp.downloader.http import HttpFD
    from yt_dlp.networking._urllib import UrllibRH, RedirectHandler
    from yt_dlp.utils import determine_protocol
    from yt_dlp.version import __version__

    if __version__ != '2026.08.19':
        raise InvalidMediaError('Streaming transport requires the reviewed yt-dlp version')

    class GuardedRedirect(RedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            validate_url(newurl)
            client.pace()
            return super().redirect_request(req, fp, code, msg, headers, newurl)

    class GuardedUrllibRH(UrllibRH):
        def _create_instance(self, *args, **kwargs):
            opener = super()._create_instance(*args, **kwargs)
            # urllib selects handlers by their registered method order. Add a
            # lower-order guard so the dependency's default cannot run first.
            guard = GuardedRedirect()
            guard.handler_order = 100
            opener.add_handler(guard)
            return opener

        def _send(self, request):
            validate_url(request.url)
            client.pace()
            client.report('stream_request', expected_until=time.time()+client.timeout+5)
            return super()._send(request)

    class GuardedHLS(HlsFD):
        def real_download(self, filename, info):
            manifest = info.get('hls_media_playlist_data')
            if manifest is None:
                with self.ydl.urlopen(self._prepare_url(info, info['url'])) as response:
                    raw = response.read(16*1024*1024+1)
                    if len(raw) > 16*1024*1024:
                        raise InvalidMediaError('Streaming manifest exceeds size limit')
                    manifest = raw.decode('utf-8', 'strict')
            # Reject encryption/live/unsupported features before HlsFD can
            # silently fall back to FFmpeg's independent networking stack.
            if (not self.can_download(manifest, info) or
                    re.search(r'#EXT-X-(?:SESSION-)?KEY:.*?METHOD=(?!NONE(?:,|$))', manifest) or
                    '#EXT-X-ENDLIST' not in manifest):
                raise InvalidMediaError('Unsupported or encrypted HLS; external network fallback is disabled')
            return super().real_download(filename, {**info, 'hls_media_playlist_data': manifest})

    class GuardedYDL(yt_dlp.YoutubeDL):
        def urlopen(self, request):
            # Validate before YoutubeDL normalizes credentials into headers.
            url = request if isinstance(request, str) else getattr(request, 'url', None) or getattr(request, 'full_url', '')
            validate_url(url)
            return super().urlopen(request)

        def build_request_director(self, handlers, preferences=None):
            # Do not select requests/curl/impersonation handlers even when the
            # user's Python environment happens to have them installed.
            return super().build_request_director([GuardedUrllibRH], [])

        def dl(self, name, info, subtitle=False, test=False):
            if info.get('is_live') or info.get('section_start') or info.get('section_end') or test:
                raise InvalidMediaError('Only complete finite public streams are supported')
            protocol = determine_protocol(info)
            if protocol in {'m3u8', 'm3u8_native'}:
                downloader = GuardedHLS(self, self.params)
            elif protocol in {'http', 'https'}:
                downloader = HttpFD(self, self.params)
            else:
                raise InvalidMediaError('Unsupported streaming protocol; external downloaders are disabled')
            for hook in self._progress_hooks:
                downloader.add_progress_hook(hook)
            request_info = dict(info)
            request_info.setdefault('http_headers', self._calc_headers(request_info))
            return downloader.download(name, request_info, subtitle)

    class QuietLogger:
        # The caller reports controlled errors. Keep dependency trace/log text
        # off stdout and stderr because it can contain signed source URLs.
        def debug(self, message): pass
        def info(self, message): pass
        def warning(self, message): pass
        def error(self, message): pass

    return GuardedYDL({**options, 'logger':QuietLogger(), 'external_downloader': {'default': 'native'},
                       'enable_file_urls': False, 'skip_unavailable_fragments': False,
                       'proxy': '', 'cachedir': False, 'usenetrc': False,
                       'postprocessor_args': {'ffmpeg_i': ['-protocol_whitelist', 'file,pipe']}})
