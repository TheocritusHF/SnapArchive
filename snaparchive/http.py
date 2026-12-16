"""Serial, paced HTTP requests with explicit failures and atomic downloads."""
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request, build_opener, HTTPRedirectHandler
import gzip
import hashlib
import http.client
import json
import os
import random
import time
import io
import math
import tempfile

from . import __version__
from .privacy import private_dir, private_open

MAX_MEDIA_BYTES = 512 * 1024 * 1024
MAX_TRANSFER_SECONDS = 300
PUBLIC_PAGE_USER_AGENT = f"SnapArchive/{__version__} (+https://github.com/TheocritusHF/SnapArchive)"
PUBLIC_PROFILE_HOST = "www.snapchat.com"


class DownloadError(RuntimeError):
    kind = 'download'

    def __init__(self, message, attempts=1):
        super().__init__(message)
        self.attempts=attempts


class TransientTransferError(DownloadError):
    kind='transient_transfer'


class InvalidMediaError(DownloadError):
    kind='invalid_response'


class LocalStorageError(DownloadError):
    kind='local_storage'


class SourceUnavailable(DownloadError):
    kind='unavailable'


class RateLimited(DownloadError):
    kind='rate_limited'


class PublicProfileAccessDenied(DownloadError):
    kind = 'access_denied'

    def __init__(self, retry_after=0, attempts=1):
        super().__init__(f"HTTP 403 from {PUBLIC_PROFILE_HOST}", attempts=attempts)
        self.retry_after = max(3600, retry_after)


class SafeRedirect(HTTPRedirectHandler):
    def redirect_request(self, request, response, code, message, headers, new_url):
        validate_url(new_url)  # Runs before urllib sends the follow-up request.
        return super().redirect_request(request,response,code,message,headers,new_url)


urlopen = build_opener(SafeRedirect()).open


def validate_url(url):
    p = urlsplit(url)
    host = (p.hostname or "").lower()
    if p.scheme != "https" or p.username or p.password or p.port not in {None, 443}:
        raise InvalidMediaError("Only HTTPS Snapchat media URLs are supported")
    if not any(host == d or host.endswith("." + d) for d in ("snapchat.com", "sc-cdn.net", "snapchat.net")):
        raise InvalidMediaError("Unsupported media host; inspect the public page before adding a new host")


def media_extension(head):
    if head.startswith(b"\xff\xd8\xff"):
        return ".jpg"
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png"
    if head.startswith((b"GIF87a", b"GIF89a")):
        return ".gif"
    if head.startswith(b"RIFF") and head[8:12] == b"WEBP":
        return ".webp"
    if len(head) >= 12 and head[4:8] == b"ftyp":
        return ".mp4"
    if head.startswith(b"\x1a\x45\xdf\xa3"):
        return ".webm"
    raise InvalidMediaError("Response is not recognized image/video media; refusing to archive it as completed")


def atomic_json(path, data):
    path = Path(path)
    private_dir(path.parent)
    temp = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                         prefix=path.name+".", suffix=".tmp", delete=False) as f:
            temp = Path(f.name)
            json.dump(data, f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(temp, path)
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)


class HTTPClient:
    def __init__(self, delay=(2, 5), retries=4, timeout=30, stop=None, progress=None):
        self.delay = delay
        self.retries = retries
        self.timeout = timeout
        self.stop = stop
        self.last_request = 0
        self.progress=progress

    def report(self, stage, **fields):
        if self.progress:
            self.progress(stage,**fields)

    def sleep(self, seconds):
        if self.stop:
            if self.stop.wait(seconds):
                raise InterruptedError("Stopping")
        else:
            time.sleep(seconds)

    def pace(self):
        if self.stop and self.stop.is_set():
            raise InterruptedError('Stopping')
        if self.last_request:
            delay=max(0, random.uniform(*self.delay) - (time.monotonic() - self.last_request))
            self.report('pacing',wait_seconds=delay,expected_until=time.time()+delay)
            self.sleep(delay)
        self.last_request = time.monotonic()

    def request(self, url, consume, *, public_page=False):
        validate_url(url)
        # Public page requests identify this client. Keep the existing media
        # transfer path separate from this discovery-only change.
        user_agent = PUBLIC_PAGE_USER_AGENT if public_page else "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
        for attempt in range(self.retries):
            self.pace()
            self.report('request',attempt=attempt+1,expected_until=time.time()+self.timeout+5)
            try:
                with urlopen(Request(url, headers={"User-Agent": user_agent,
                                                  "Accept-Encoding": "identity"}), timeout=self.timeout) as response:
                    validate_url(response.url)
                    return consume(response)
            except HTTPError as exc:
                code = exc.code
                wait = 5 * 2**attempt
                retry_after = exc.headers.get("Retry-After")
                if retry_after:
                    try:
                        seconds=float(retry_after)
                        if not math.isfinite(seconds):raise ValueError()
                        wait = max(wait, seconds)
                    except ValueError:
                        try:
                            wait = max(wait, (parsedate_to_datetime(retry_after) - datetime.now(timezone.utc)).total_seconds())
                        except (ValueError, TypeError):
                            pass
                exc.close()
                if code == 403 and public_page and urlsplit(exc.geturl() or url).hostname == PUBLIC_PROFILE_HOST:
                    raise PublicProfileAccessDenied(wait, attempts=attempt+1) from None
                if code not in {429, 500, 502, 503, 504} or attempt + 1 == self.retries:
                    error=SourceUnavailable if code in {404,410} else RateLimited if code==429 else TransientTransferError if code>=500 else DownloadError
                    raise error(f"HTTP {code} from {urlsplit(url).hostname}",attempts=attempt+1) from None
            except TransientTransferError as exc:
                if attempt+1==self.retries:
                    exc.attempts=attempt+1
                    raise
                wait=5*2**attempt
            except (URLError, TimeoutError, OSError, http.client.HTTPException) as exc:
                if isinstance(exc, InterruptedError):
                    raise
                if attempt + 1 == self.retries:
                    raise TransientTransferError(f"Network/transfer failure from {urlsplit(url).hostname} ({type(exc).__name__})",attempts=attempt+1) from None
                wait = 5 * 2**attempt
            self.report('backoff',attempt=attempt+1,wait_seconds=wait,expected_until=time.time()+wait)
            self.sleep(wait)  # Honor valid Retry-After; waiting remains interruptible.
        raise DownloadError("Request failed")

    def text(self, url):
        def read(response):
            if self.stop and self.stop.is_set():
                raise InterruptedError('Stopping')
            raw = response.read(16 * 1024 * 1024 + 1)
            if len(raw) > 16 * 1024 * 1024:
                raise DownloadError("Page exceeds size limit")
            if response.headers.get("Content-Encoding") == "gzip":
                try:
                    with gzip.GzipFile(fileobj=io.BytesIO(raw)) as compressed:
                        raw=compressed.read(16*1024*1024+1)
                except EOFError:
                    raise TransientTransferError('Compressed page response truncated') from None
                if len(raw)>16*1024*1024:
                    raise InvalidMediaError('Decoded page exceeds size limit')
            try:
                return raw.decode("utf-8")
            except UnicodeError:
                raise InvalidMediaError('Public page response is not valid UTF-8') from None
        return self.request(url, read, public_page=True)

    def download(self, url, stem):
        stem = Path(stem)
        try:
            private_dir(stem.parent)
        except OSError as exc:
            raise LocalStorageError('Local media directory unavailable ('+type(exc).__name__+')') from exc
        temp = stem.with_suffix(".part")
        def consume(response):
            length = response.headers.get("Content-Length")
            try:
                expected=int(length) if length is not None else None
            except ValueError:
                raise InvalidMediaError('Invalid response Content-Length') from None
            if expected is not None and not 0 <= expected <= MAX_MEDIA_BYTES:
                raise InvalidMediaError('Media response exceeds the per-file size limit')
            digest = hashlib.sha256()
            size = 0
            head = b""
            deadline = time.monotonic() + MAX_TRANSFER_SECONDS
            # Prefer one buffered read so the deadline is checked even when a
            # server does not fill a complete application-size chunk at once.
            read = getattr(response, 'read1', response.read)
            try:
                # A stale staging file can predate private defaults. Replace it.
                temp.unlink(missing_ok=True)
                with private_open(temp, "xb") as f:
                    while True:
                        if self.stop and self.stop.is_set():
                            raise InterruptedError('Stopping')
                        if time.monotonic() >= deadline:
                            raise InvalidMediaError('Media transfer exceeded its time limit')
                        try:
                            chunk=read(128*1024)
                        except (OSError,http.client.HTTPException) as exc:
                            raise TransientTransferError('Media response interrupted ('+type(exc).__name__+')') from exc
                        if not chunk:
                            break
                        if size + len(chunk) > MAX_MEDIA_BYTES:
                            raise InvalidMediaError('Media response exceeds the per-file size limit')
                        if len(head) < 64:
                            head+=chunk[:64-len(head)]
                        digest.update(chunk)
                        f.write(chunk)
                        size+=len(chunk)
                        self.report('transfer',bytes_received=size,expected_until=time.time()+self.timeout+5)
                    f.flush()
                    os.fsync(f.fileno())
            except InterruptedError:
                raise
            except OSError as exc:
                raise LocalStorageError('Local media write failed ('+type(exc).__name__+')') from exc
            if size == 0 or (expected is not None and expected != size):
                raise TransientTransferError("Empty or truncated media response")
            ext = media_extension(head)
            target = stem.with_suffix(ext)
            try:
                os.replace(temp, target)
            except OSError as exc:
                raise LocalStorageError('Local media publication failed ('+type(exc).__name__+')') from exc
            return target, size, digest.hexdigest()
        try:
            return self.request(url, consume)
        finally:
            try:
                temp.unlink(missing_ok=True)
            except OSError:
                pass  # Preserve the original failure; a later attempt truncates this staging file.
