"""Read bounded public App Router data; never execute page JavaScript.

Only owner-scoped Story/Spotlight panels are adapted to the legacy extractor.
Transport references are followed on demand, not recursively deserialized into
arbitrary Python objects. Tagged, related-account and lens panels are ignored.
"""
import json
import re
from urllib.parse import urlsplit

from .extract import ExtractionError, username

COMPAT_VERSION = '2026-11-18.1'
MAX_BYTES = 16 * 1024 * 1024
MAX_RECORDS = 20000
MAX_NODES = 100000
MAX_DEPTH = 80
REFERENCE = re.compile(r'^\$(?:L)?([0-9a-f]+)(?::(.+))?$')


class Flight:
    def __init__(self, chunks):
        try:
            raw = ''.join(chunks).encode('utf-8')
        except UnicodeError:
            raise ExtractionError('App Router text encoding is invalid') from None
        if len(raw) > MAX_BYTES:
            raise ExtractionError('App Router data exceeds size limit')
        self.models = {}
        cursor = 0
        records = 0
        while cursor < len(raw):
            match = re.match(rb'([0-9a-f]*):', raw[cursor:cursor + 32])
            if not match:
                raise ExtractionError('App Router record framing is invalid')
            ident = match[1].decode('ascii')
            cursor += match.end()
            records += 1
            if records > MAX_RECORDS:
                raise ExtractionError('App Router record limit exceeded')
            if raw[cursor:cursor + 1] == b'T':
                # Text rows use a hexadecimal UTF-8 byte count, not newline
                # framing. Skipping them by lines can mistake embedded text
                # for a new model and poison reference lookup.
                length = re.match(rb'T([0-9a-f]+),', raw[cursor:cursor + 24])
                if not length:
                    raise ExtractionError('App Router text row is malformed')
                start = cursor + length.end()
                end = start + int(length[1], 16)
                if end > len(raw):
                    raise ExtractionError('App Router text row is incomplete')
                try:
                    value = raw[start:end].decode('utf-8')
                except UnicodeError:
                    raise ExtractionError('App Router text row encoding is invalid') from None
                cursor = end
            else:
                end = raw.find(b'\n', cursor)
                if end < 0:
                    raise ExtractionError('App Router row is incomplete')
                payload = raw[cursor:end]
                cursor = end + 1
                if not payload:
                    raise ExtractionError('App Router row is empty')
                if payload[:1] not in b'[{}"-0123456789ntf':
                    # Imports, hints, debug/error and symbol records are not
                    # application data. They are never evaluated or imported.
                    if payload[:1] in b'IHDENWPRXr':
                        continue
                    raise ExtractionError('Unsupported App Router record type')
                try:
                    value = json.loads(payload)
                except (ValueError, UnicodeError, RecursionError):
                    raise ExtractionError('App Router JSON row is malformed') from None
            if not ident or ident in self.models:
                raise ExtractionError('App Router model identity is invalid or duplicated')
            self.models[ident] = value
            if cursor < len(raw) and raw[cursor:cursor + 1] == b'\n':
                cursor += 1

    def resolve(self, value, trail=()):
        if value == '$undefined':
            return None
        if not isinstance(value, str):
            return value
        if value.startswith('$$'):
            return value[1:]
        ref = REFERENCE.fullmatch(value)
        if not ref:
            return value
        if value in trail or len(trail) >= MAX_DEPTH:
            raise ExtractionError('App Router reference cycle or depth limit')
        if ref[1] not in self.models:
            raise ExtractionError('App Router required reference is missing')
        result = self.models[ref[1]]
        for part in ref[2].split(':') if ref[2] else []:
            result = self.resolve(result, trail + (value,))
            if isinstance(result, list):
                if part == 'props' and len(result) == 4 and result[0] == '$':
                    result = result[3]
                elif part.isdigit() and int(part) < len(result):
                    result = result[int(part)]
                else:
                    raise ExtractionError('App Router reference path is invalid')
            elif isinstance(result, dict) and part in result:
                result = result[part]
            else:
                raise ExtractionError('App Router reference path is missing')
        return self.resolve(result, trail + (value,))

    def find(self, roots, predicate, follow=False):
        found, seen, stack = [], set(), [(v, 0) for v in roots]
        count = 0
        while stack:
            value, depth = stack.pop()
            count += 1
            if depth > MAX_DEPTH or count > MAX_NODES:
                raise ExtractionError('App Router structure limit exceeded')
            if follow and isinstance(value, str):
                ref = REFERENCE.fullmatch(value)
                if ref and ref[1] in self.models:
                    value = self.resolve(value)
            if not isinstance(value, (dict, list)) or id(value) in seen:
                continue
            seen.add(id(value))
            if isinstance(value, dict):
                if predicate(value):
                    found.append(value)
                    continue
                stack.extend((v, depth + 1) for k, v in value.items()
                             if k not in {'dangerouslySetInnerHTML', 'publicProfile', 'relatedAccounts'})
            else:
                stack.extend((v, depth + 1) for v in value)
        return found

    def obj(self, value, label):
        value = self.resolve(value)
        if not isinstance(value, dict):
            raise ExtractionError('App Router ' + label + ': expected object')
        return value

    def array(self, value, label):
        value = self.resolve(value)
        if not isinstance(value, list):
            raise ExtractionError('App Router ' + label + ': expected list')
        return value

    def text(self, value, label, optional=False):
        value = self.resolve(value)
        if optional and (value is None or value == ''):
            return ''
        if not isinstance(value, str) or not value:
            raise ExtractionError('App Router ' + label + ': expected text')
        return value

    def panel(self, value):
        value = self.array(value, 'panel')
        if len(value) != 4 or value[0] != '$':
            raise ExtractionError('App Router panel element changed')
        props = self.obj(value[3], 'panel props')
        return self.array(props.get('items'), 'panel items')


def _path(value):
    parsed = urlsplit(value)
    if parsed.scheme or parsed.netloc:
        if (parsed.scheme != 'https' or parsed.hostname not in {'www.snapchat.com', 'snapchat.com'}
                or parsed.username or parsed.password or parsed.port not in {None, 443}):
            raise ExtractionError('App Router content link is outside Snapchat')
    elif not value.startswith('/') or value.startswith('//'):
        raise ExtractionError('App Router content link is not a public path')
    return parsed.path.rstrip('/')


def _media_url(value):
    parsed = urlsplit(value)
    host = (parsed.hostname or '').lower()
    if (parsed.scheme != 'https' or parsed.username or parsed.password or parsed.port not in {None, 443}
            or not any(host == d or host.endswith('.' + d) for d in ('snapchat.com', 'sc-cdn.net', 'snapchat.net'))):
        raise ExtractionError('App Router media URL is outside supported HTTPS hosts')
    return value


def profile_props(chunks):
    flight = Flight(chunks)
    owners = flight.find(flight.models.values(), lambda v: 'publicProfile' in v and 'variant' in v and 'username' in v)
    if len(owners) != 1:
        raise ExtractionError('App Router public profile is missing or ambiguous')
    owner = owners[0]
    if flight.resolve(owner['variant']) != 'public':
        raise ExtractionError('App Router profile is not public')
    profile = flight.obj(owner['publicProfile'], 'public profile')
    handle = username(flight.text(owner['username'], 'username'))
    if username(flight.text(profile.get('username'), 'profile username')) != handle:
        raise ExtractionError('App Router profile owner differs from page owner')
    if flight.resolve(profile.get('ageGated')) is True:
        raise ExtractionError('App Router profile requires age-gated access')
    content = flight.find([owner.get('children')], lambda v: isinstance(v.get('content'), dict)
                          and all(k in v['content'] for k in ('all', 'stories', 'spotlight')), follow=True)
    if len(content) != 1:
        raise ExtractionError('App Router owner content panels are missing or ambiguous')
    tabs = content[0]['content']
    clean_profile = {k: v for k, v in profile.items() if k not in {'relatedAccounts', 'relatedAccountsInfo'}}
    result = {'userProfile': {'$case': 'publicProfileInfo', 'publicProfileInfo': clean_profile},
              'story': None, 'curatedHighlights': [], 'spotlightHighlights': [],
              'curatedHighlightsCursor': '', 'spotlightHighlightsCursor': '',
              '_snaparchive_page_format': 'public_app_router',
              '_snaparchive_unavailable_story_playback': {'Stories': 0, 'SavedStories': 0},
              '_snaparchive_warnings': ['Public App Router snapshot; historical pagination is unverified.',
                  'App Router Story playback does not expose per-Snap publication times; newly saved Story files may be undated.']}
    seen = set()
    for tab in ('stories', 'spotlight'):
        descriptor = flight.obj(tabs[tab], tab + ' descriptor')
        declared = flight.resolve(descriptor.get('itemCount'))
        if isinstance(declared, bool) or not isinstance(declared, int) or declared < 0:
            raise ExtractionError('App Router panel item count changed')
        rows = flight.panel(descriptor.get('panel'))
        if declared < len(rows) or (declared and not rows):
            raise ExtractionError('App Router panel is inconsistent or incomplete')
        if declared > len(rows):
            result['_snaparchive_warnings'].append('App Router ' + tab + ' panel exposes only part of its listed content.')
        for value in rows:
            row = flight.obj(value, 'content row')
            tile = flight.obj(row.get('tile'), 'content tile')
            playback = flight.resolve(row.get('playback'))
            kind = flight.text(tile.get('contentType'), 'content type')
            href = _path(flight.text(tile.get('href'), 'content link'))
            expected = re.escape(handle)
            if tab == 'stories':
                match = re.fullmatch('/@' + expected + r'/highlight/([A-Za-z0-9_-]{1,128})', href, re.I)
                live = re.fullmatch('/@' + expected + r'/([A-Za-z0-9_-]{16,256})', href, re.I)
                if kind == 'story' and match:
                    category, collection = 'SavedStories', match[1]
                elif kind == 'live_story' and live:
                    category, collection = 'Stories', 'current'
                else:
                    raise ExtractionError('App Router Story link/type does not identify the profile owner')
                ident = (category, collection)
                if ident in seen:
                    raise ExtractionError('App Router Story collection is duplicated')
                seen.add(ident)
                if not isinstance(playback, dict):
                    # An owner-verified tile can be listed without a readable
                    # playback object. Do not infer URLs or discard other tiles.
                    result['_snaparchive_unavailable_story_playback'][category] += 1
                    if category == 'SavedStories':
                        result['curatedHighlights'].append({'highlightId': {'value': collection}, 'snapList': []})
                    continue
                if flight.resolve(playback.get('kind')) != 'story':
                    raise ExtractionError('App Router Story playback type changed')
                sequence = flight.obj(playback.get('sequence'), 'Story sequence')
                items = flight.array(sequence.get('items'), 'Story items')
                snaps = []
                for item in items:
                    item = flight.obj(item, 'Story item')
                    media_kind = flight.resolve(item.get('kind'))
                    if media_kind not in {'image', 'video'}:
                        raise ExtractionError('Unsupported App Router Story media kind')
                    src = _media_url(flight.text(item.get('src'), 'Story media'))
                    # Legacy public snaps used CDN-path identity. UI item UUIDs
                    # are not archive IDs and would redownload existing media.
                    snaps.append({'snapUrls': {'mediaUrl': src}, 'snapMediaType': 0 if media_kind == 'image' else 1})
                story = {'storyTitle': flight.text(playback.get('title'), 'Story title', optional=True),
                         'snapList': snaps, 'highlightId': {'value': collection}}
                if category == 'Stories':
                    result['story'] = story
                else:
                    result['curatedHighlights'].append(story)
            else:
                match = re.fullmatch(r'/(?:@([^/]+)/)?spotlight/([A-Za-z0-9_-]{16,256})', href)
                if kind != 'spotlight' or not match:
                    raise ExtractionError('App Router Spotlight link/type changed')
                if match[1] and username(match[1]) != handle:
                    raise ExtractionError('App Router Spotlight belongs to a different creator')
                if playback is None:
                    # Listed clips without downloadable public playback remain
                    # unavailable entries, not a whole-account discovery error.
                    if not match[1]:
                        raise ExtractionError('App Router unavailable Spotlight owner is unverified')
                    result['spotlightHighlights'].append({'storyId': {'value': match[2]}, 'snapList': []})
                    continue
                playback = flight.obj(playback, 'Spotlight playback')
                if flight.resolve(playback.get('kind')) != 'spotlight':
                    raise ExtractionError('App Router Spotlight playback type changed')
                video = flight.obj(playback.get('video'), 'Spotlight video')
                if ((match[1] and username(match[1]) != handle)
                        or username(flight.text(video.get('postingUsername'), 'Spotlight owner')) != handle):
                    raise ExtractionError('App Router Spotlight belongs to a different creator')
                if flight.text(video.get('rawSnapId'), 'Spotlight ID') != match[2]:
                    raise ExtractionError('App Router Spotlight ID differs from its link')
                src = flight.text(video.get('videoUrl'), 'Spotlight media', optional=True)
                snap_list = []
                if src:
                    timestamp = flight.resolve(video.get('uploadTimestampMs'))
                    if isinstance(timestamp, bool) or not isinstance(timestamp, (str, int)) or not str(timestamp).isdigit():
                        raise ExtractionError('App Router Spotlight publication time changed')
                    snap_list = [{'snapUrls': {'mediaUrl': _media_url(src)}, 'snapMediaType': 1,
                                  'timestampInSec': {'value': str(int(timestamp) // 1000)}}]
                if ('Spotlight', match[2]) in seen:
                    raise ExtractionError('App Router Spotlight is duplicated')
                seen.add(('Spotlight', match[2]))
                result['spotlightHighlights'].append({'storyId': {'value': match[2]}, 'snapList': snap_list})
    return result


def retain_archived_metadata(item, row):
    """Keep previously recorded per-Snap details absent from public UI data.

    Called only for matching already-completed identities. Existing file paths,
    hashes, publication times, overlay evidence and rich sidecars are retained.
    New transport URLs can refresh; UI UUIDs never replace archive identity.
    """
    if not row or row['status'] != 'completed':
        return
    previous = json.loads(row['metadata'])
    if not isinstance(previous, dict) or previous.get('key') != item.key or previous.get('username') != item.username:
        raise ExtractionError('Archived metadata identity is inconsistent')
    if item.timestamp is None:
        item.timestamp = previous.get('timestamp')
    if item.overlay_url is None:
        item.overlay_url = previous.get('overlay_url')
    old = previous.get('metadata') or {}
    current = item.metadata
    metadata = {**old, **current}
    metadata['snap'] = {**old.get('snap', {}), **current.get('snap', {})}
    metadata['snap']['snapUrls'] = {**old.get('snap', {}).get('snapUrls', {}),
                                    **current.get('snap', {}).get('snapUrls', {})}
    if metadata.get('story_id') is None and old.get('story_id') is not None:
        metadata['story_id'] = old['story_id']
    item.metadata = metadata
