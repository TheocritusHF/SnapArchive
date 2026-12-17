"""Extract only the requested creator's public media from Snapchat page data."""
from dataclasses import asdict, dataclass, field
from html.parser import HTMLParser
from urllib.parse import urlsplit
import hashlib
import json
import re
import copy


class ExtractionError(ValueError):
    pass


def object_value(value, path, nullable=False):
    if value is None and nullable:
        return {}
    if not isinstance(value, dict):
        raise ExtractionError(f'Schema changed at {path}: expected object')
    return value


def list_value(value, path):
    if value is None:
        return []
    if not isinstance(value, list):
        raise ExtractionError(f'Schema changed at {path}: expected list')
    return value


def validate_story(story, path):
    story = object_value(story, path)
    for index, snap in enumerate(list_value(story.get('snapList'), path+'.snapList')):
        current=f'{path}.snapList[{index}]'
        snap=object_value(snap,current)
        urls=object_value(snap.get('snapUrls'),current+'.snapUrls',nullable=True)
        for field in ('mediaUrl','overlayUrl'):
            value=scalar(urls.get(field))
            if value is not None and not isinstance(value,str):
                raise ExtractionError(f'Schema changed at {current}.snapUrls.{field}: expected string')
        for field in ('snapId','timestampInSec'):
            value=scalar(snap.get(field))
            if value is not None and (isinstance(value,bool) or not isinstance(value,(str,int))):
                raise ExtractionError(f'Schema changed at {current}.{field}: expected scalar')
    return story


def validate_profile_schema(props):
    props=object_value(props,'pageProps')
    wrapper=object_value(props.get('userProfile'),'userProfile')
    case=wrapper.get('$case')
    if not isinstance(case,str):
        raise ExtractionError('Schema changed at userProfile.$case: expected profile discriminator')
    profile=object_value(wrapper.get(case),'userProfile.'+case)
    if not isinstance(profile.get('username'),str) or not profile['username'].strip():
        raise ExtractionError('Creator identity missing at userProfile.'+case+'.username')
    if props.get('story') is not None:
        validate_story(props['story'],'story')
    for field in ('curatedHighlights','spotlightHighlights'):
        for index,story in enumerate(list_value(props.get(field),field)):
            validate_story(story,f'{field}[{index}]')
    for index,row in enumerate(list_value(props.get('spotlightStoryMetadata'),'spotlightStoryMetadata')):
        row=object_value(row,f'spotlightStoryMetadata[{index}]')
        for field in ('videoMetadata','oneLinkParams'):
            object_value(row.get(field),f'spotlightStoryMetadata[{index}].{field}',nullable=True)
        link=(row.get('oneLinkParams') or {}).get('deepLinkUrl','')
        if not isinstance(link,str):
            raise ExtractionError('Schema changed at spotlightStoryMetadata.oneLinkParams.deepLinkUrl')
    return props


def scalar(value, default=None):
    if isinstance(value, dict):
        value = value.get("value", default)
    return default if value is None else value


def username(value):
    value = value.strip()
    if "://" in value:
        parsed = urlsplit(value)
        if parsed.scheme != "https" or parsed.hostname not in {"snapchat.com", "www.snapchat.com", "story.snapchat.com"}:
            raise ExtractionError("Use a Snapchat profile URL or username")
        match = re.fullmatch(r"/(?:@|add/|s/)([^/]+)/?", parsed.path)
        if not match:
            raise ExtractionError("This version accepts profile links; use the creator's username for individual Story/Spotlight links")
        value = match[1]
    value = value.lstrip("@").lower()
    if not re.fullmatch(r"[a-z][a-z0-9_.-]{1,30}[a-z0-9]", value):
        raise ExtractionError("Invalid Snapchat username")
    return value


class PageJSON(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=False)
        self.active = False
        self.chunks = []
        self.flight_chunks = []
        self.script_active = False
        self.script_chunks = []

    def handle_starttag(self, tag, attrs):
        if tag == "script":
            self.script_active = True
            self.script_chunks = []
            if dict(attrs).get("id") == "__NEXT_DATA__":
                self.active = True

    def handle_data(self, data):
        if self.active:
            self.chunks.append(data)
        if self.script_active:
            self.script_chunks.append(data)

    def handle_endtag(self, tag):
        if tag == "script":
            self.active = False
            self.script_active = False
            source = ''.join(self.script_chunks)
            match = re.fullmatch(r'\s*self\.__next_f\.push\((.*)\)\s*;?\s*', source, re.S)
            if match:
                try:
                    chunk = json.loads(match[1])
                except (ValueError, RecursionError):
                    raise ExtractionError('App Router script payload is malformed') from None
                if isinstance(chunk, list) and len(chunk) == 2 and type(chunk[0]) is int and chunk[0] == 1 and isinstance(chunk[1], str):
                    self.flight_chunks.append(chunk[1])
                elif isinstance(chunk, list) and chunk and chunk[0] not in {0, 2}:
                    raise ExtractionError('Unsupported App Router script payload')


def page_props(html):
    parser = PageJSON()
    parser.feed(html)
    if not parser.chunks and parser.flight_chunks:
        from .app_router import profile_props
        return profile_props(parser.flight_chunks)
    try:
        props = json.loads("".join(parser.chunks))["props"]["pageProps"]
    except (ValueError, KeyError, TypeError, RecursionError) as exc:
        raise ExtractionError("Public page data missing or changed; possible challenge/login page. This is not an empty successful scrape.") from exc
    if not isinstance(props, dict):
        raise ExtractionError("Invalid public page data")
    return props


def media_identity(snap):
    snap_id = scalar(snap.get("snapId"))
    if snap_id:
        return "snap:" + str(snap_id)
    url = scalar((snap.get("snapUrls") or {}).get("mediaUrl"))
    if url:
        # Signed query parameters expire/change; they are not an item's identity.
        parsed = urlsplit(url)
        return "cdn:" + hashlib.sha256(((parsed.hostname or "") + parsed.path).encode()).hexdigest()
    return None


def spotlight_link(value, requested_username):
    """Normalize a direct public clip URL, never a profile/feed or redirect link."""
    owner = username(requested_username)
    parsed = urlsplit(value.strip())
    if (parsed.scheme != "https" or parsed.hostname not in {"snapchat.com", "www.snapchat.com"}
            or parsed.username or parsed.password or parsed.port not in {None, 443}):
        raise ExtractionError("Use a direct HTTPS Snapchat Spotlight link")
    match = re.fullmatch(r"/(?:@([^/]+)/)?spotlight/([A-Za-z0-9_-]{16,256})/?", parsed.path)
    if not match:
        raise ExtractionError("Use /spotlight/CLIP_ID or /@USERNAME/spotlight/CLIP_ID")
    if match[1] and username(match[1]) != owner:
        raise ExtractionError("Spotlight link names a different creator")
    return "https://www.snapchat.com/spotlight/" + match[2], match[2]


def creator_username(metadata):
    if not isinstance(metadata, dict):
        return ""
    video = metadata.get("videoMetadata") or {}
    if not isinstance(video, dict):
        return ""
    wrapper = video.get("creator") or {}
    if not isinstance(wrapper, dict):
        return ""
    creator = wrapper.get(wrapper.get("$case"), {}) or {}
    if not isinstance(creator, dict):
        return ""
    return str(creator.get("username") or "").lower()


def extract_spotlight(props, requested_username, requested_id):
    """Select the exact clip and verify its owner; the page also includes recommendations."""
    props=object_value(props,'pageProps')
    owner = username(requested_username)
    if props.get("restricted"):
        raise ExtractionError("Spotlight is restricted on the public website")
    if "temporary placeholder" in str(object_value(props.get('pageMetadata'),'pageMetadata',nullable=True).get("description", "")).lower():
        raise ExtractionError("Snapchat returned placeholder content")
    feed = props.get("spotlightFeed") or {}
    if not isinstance(feed, dict) or not isinstance(feed.get("spotlightStories", []), list):
        raise ExtractionError("Spotlight feed schema changed")
    rows = feed.get("spotlightStories") or []
    for row in rows:
        row=object_value(row,'spotlightFeed.spotlightStories[]')
        story = row.get("story") or {}
        if not isinstance(story, dict) or not isinstance(story.get("snapList", []), list):
            raise ExtractionError("Spotlight story schema changed")
        matches = [s for s in story.get("snapList") or []
                   if isinstance(s, dict) and scalar(s.get("snapId")) == requested_id]
        if not matches and scalar(story.get("storyId")) != requested_id:
            continue
        metadata = row.get("metadata") or {}
        if creator_username(metadata) != owner:
            raise ExtractionError("Spotlight creator is missing or differs from requested username")
        selected = copy.deepcopy(story)
        selected["snapList"] = matches
        video = metadata.get("videoMetadata") or {}
        if not matches and video.get("contentUrl"):
            selected["snapList"] = [metadata_snap(requested_id, video)]
        data = {"userProfile": {"$case": "publicProfileInfo", "publicProfileInfo": {"username": owner}},
                "story": None, "spotlightHighlights": [selected],
                "spotlightStoryMetadata": [{**metadata, "snapId": requested_id}]}
        result = extract(data, owner, ("Spotlight",))
        if not result.items:
            raise ExtractionError("Requested Spotlight has no downloadable public media")
        result.coverage = "individual_public_spotlight"
        return result
    raise ExtractionError("Requested Spotlight is absent; refusing to download recommended clips")


def metadata_snap(sid, video):
    try:
        timestamp = str(int(video.get("uploadDateMs", 0)) // 1000)
    except (ValueError, TypeError):
        timestamp = None
    return {"snapId": {"value": sid}, "snapMediaType": 1,
            "timestampInSec": {"value": timestamp}, "snapUrls": {"mediaUrl": video["contentUrl"]}}


@dataclass
class Media:
    key: str
    username: str
    identity: str
    category: str
    collection: str
    url: str
    timestamp: int | None
    media_type: int | None
    overlay_url: str | None = None
    metadata: dict = field(default_factory=dict)

    def to_dict(self):
        return asdict(self)


@dataclass
class Snapshot:
    username: str
    profile: dict
    items: list[Media]
    counts: dict
    cursors: dict
    warnings: list[str]
    coverage: str = "public_page_snapshot"

    def summary(self):
        history = {"complete":False,"scope":self.coverage,
                   "pagination_verified":False,"cursors_exposed":{k:bool(v) for k,v in self.cursors.items()}}
        gaps = {category:self.counts[key] for category,key in STORY_PLAYBACK_COUNTS.items() if self.counts.get(key,0)}
        if gaps:
            history["unavailable_story_playback"] = gaps
        return {"username": self.username, "counts": self.counts,
                "coverage": self.coverage, "has_more": {k: bool(v) for k, v in self.cursors.items()},
                "warnings": self.warnings,
                "discovery": {"outcome":"succeeded"},
                "history": history}


STORY_PLAYBACK_COUNTS = {'Stories': 'unavailable_story_entries', 'SavedStories': 'unavailable_saved_story_entries'}


def extract(props, requested_username, categories=("Stories", "SavedStories", "Spotlight")):
    validate_profile_schema(props)
    owner = username(requested_username)
    profile_wrapper = props.get("userProfile") or {}
    profile = profile_wrapper.get(profile_wrapper.get("$case"), {}) or {}
    if not profile:
        raise ExtractionError("Profile unavailable or not exposed by Snapchat's public website")
    actual_owner = profile.get("username")
    if actual_owner and actual_owner.lower() != owner:
        raise ExtractionError("Returned creator differs from requested username")
    if "story" not in props and not any(k in props for k in ("curatedHighlights", "spotlightHighlights")):
        raise ExtractionError("Content schema missing; refusing to report a successful empty check")
    counts = {"Stories": 0, "SavedStories": 0, "Spotlight": 0, "saved_collections": 0,
              "spotlight_entries": len(props.get("spotlightHighlights") or []), "unavailable_spotlight_entries": 0}
    items = []
    warnings = list(props.get('_snaparchive_warnings') or [])
    gaps = props.get('_snaparchive_unavailable_story_playback')
    if props.get('_snaparchive_page_format') == 'public_app_router' and isinstance(gaps,dict):
        for category,key in STORY_PLAYBACK_COUNTS.items():
            count = gaps.get(category)
            if category in categories and type(count) is int and count > 0:
                counts[key] = count
                warnings.append(f"{category}: {count} listed App Router entries have no readable public playback")
    metadata = {}
    for row in props.get("spotlightStoryMetadata") or []:
        if not isinstance(row, dict):
            continue
        sid = scalar(row.get("snapId"))
        if not sid:
            link = (row.get("oneLinkParams") or {}).get("deepLinkUrl", "")
            match = re.search(r"/spotlight/([^/?#]+)", link)
            sid = match[1] if match else None
        if sid:
            metadata[str(sid)] = row
    spotlights = copy.deepcopy(props.get("spotlightHighlights") or [])
    recovered = 0
    for sid, row in metadata.items():
        video = row.get("videoMetadata") or {}
        if not video.get("contentUrl") or creator_username(row) != owner:
            continue
        present = False
        for story in spotlights:
            for snap in story.get("snapList") or []:
                if scalar(snap.get("snapId")) == sid:
                    present = True
                    urls = snap.setdefault("snapUrls", {})
                    if not scalar(urls.get("mediaUrl")):
                        urls["mediaUrl"] = video["contentUrl"]
                        recovered += 1
            if not story.get("snapList") and scalar(story.get("storyId")) == sid:
                story["snapList"] = [metadata_snap(sid, video)]
                present = True
                recovered += 1
        if not present:
            spotlights.append({"storyId": {"value": sid}, "snapList": [metadata_snap(sid, video)]})
            recovered += 1
    counts["spotlight_metadata_recovered"] = recovered if "Spotlight" in categories else 0
    if profile_wrapper.get("$case") != "publicProfileInfo":
        warnings.append("The public website did not expose a Public Profile; friends-only content is not accessible")

    def add(story, category, collection):
        if category not in categories or not isinstance(story, dict):
            return
        for index, snap in enumerate(story.get("snapList") or []):
            if not isinstance(snap, dict):
                warnings.append("Unrecognized snap entry")
                continue
            identity = media_identity(snap)
            url = scalar((snap.get("snapUrls") or {}).get("mediaUrl"))
            if not identity or not url:
                warnings.append(f"{category}: a snap lacks a stable identity or media URL")
                continue
            try:
                timestamp = int(scalar(snap.get("timestampInSec")))
            except (ValueError, TypeError):
                timestamp = None
            key = hashlib.sha256((owner + ":" + identity).encode()).hexdigest()
            details = {"snap": snap, "collection_title": scalar(story.get("storyTitle"), ""),
                       "story_id": scalar(story.get("storyId")), "index": index}
            if props.get('_snaparchive_page_format') == 'public_app_router':
                details['page_format'] = 'public_app_router'
            sid = scalar(snap.get("snapId"))
            if sid and str(sid) in metadata:
                details["spotlight"] = metadata[str(sid)]
            items.append(Media(key, owner, identity, category, str(collection), str(url), timestamp,
                               snap.get("snapMediaType"), scalar((snap.get("snapUrls") or {}).get("overlayUrl")), details))
            counts[category] += 1

    add(props.get("story"), "Stories", "current")
    for story in props.get("curatedHighlights") or []:
        cid = scalar(story.get("highlightId")) or scalar(story.get("storyId"))
        if not cid:
            urls = [scalar((s.get("snapUrls") or {}).get("mediaUrl"), "").split("?")[0]
                    for s in story.get("snapList") or []]
            cid = "collection-" + hashlib.sha256(json.dumps(urls).encode()).hexdigest()[:16]
        add(story, "SavedStories", cid)
        counts["saved_collections"] += 1
    for story in spotlights:
        if not story.get("snapList"):
            counts["unavailable_spotlight_entries"] += 1
            continue
        add(story, "Spotlight", "posts")
    if counts["unavailable_spotlight_entries"] and "Spotlight" in categories:
        warnings.append(f"Spotlight: {counts['unavailable_spotlight_entries']} listed entries expose no downloadable media")
    cursors = {"SavedStories": props.get("curatedHighlightsCursor") or "",
               "Spotlight": props.get("spotlightHighlightsCursor") or ""}
    for category, cursor in cursors.items():
        if cursor and category in categories:
            warnings.append(f"{category}: Snapchat supplied a cursor; pagination is not implemented. Older items may be missing.")
    warnings = list(dict.fromkeys(warnings))
    # Related accounts, recommendations, lenses and tagged posts are deliberately
    # outside this traversal; recursive extraction could archive unrelated people.
    return Snapshot(owner, {k: v for k, v in profile.items() if k != "relatedAccountsInfo"},
                    items, counts, cursors, warnings)
