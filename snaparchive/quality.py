"""Opt-in public photo variant experiments, isolated from the main archive."""
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit
import json
import re
import shutil
import subprocess
import uuid
import hashlib
import os

from .http import DownloadError, atomic_json, validate_url
from .extract import Media
from .metadata import sidecar_path
from .privacy import ensure_private_file, private_dir, redact_error


def commit_photo_upgrade(archive, item, row, source, candidate, candidate_file,
                         candidate_url, score, approval=None):
    """Journal adoption of a verified staged file, retaining the original."""
    source_file = archive.root / row['path']
    target = source_file.with_name(source_file.stem+'-quality1023-'+uuid.uuid4().hex[:8]+candidate_file.suffix)
    os.replace(candidate_file, target)
    candidate['path'] = target.relative_to(archive.root).as_posix()
    details = {'source': source, 'candidate': candidate, 'candidate_url': candidate_url,
               'ssim_at_published_size': score, 'source_downloaded_at': row['downloaded_at']}
    if approval is not None:
        details['manual_approval'] = approval
    atomic_json(sidecar_path(archive.root, target), {**item.to_dict(), 'downloaded_at': datetime.now(timezone.utc).isoformat(),
        'bytes': candidate['bytes'], 'sha256': candidate['sha256'],
        'quality_source': 'manually reviewed public saved-photo format 1023' if approval else 'validated public saved-photo format 1023',
        'media_info': {'validation': 'ffprobe_and_manual_review' if approval else 'ffprobe_and_ssim',
                       'streams': [{'codec_type': 'video', 'width': candidate['width'], 'height': candidate['height']}]},
        'photo_upgrade': details})
    upgrade_id = archive.begin_photo_upgrade(item.key, source, candidate, details)
    archive.promote_photo_upgrade(upgrade_id)
    return {'status': 'upgraded', **details}


def photo_candidate(item):
    """One format observed on public pages; not a general quality API."""
    if item.category != "SavedStories" or item.media_type != 0 or item.overlay_url:
        return None
    validate_url(item.url)
    url = urlsplit(item.url)
    if not (url.hostname == "sc-cdn.net" or url.hostname.endswith(".sc-cdn.net")):
        return None
    match = re.fullmatch(r"/([di])/([A-Za-z0-9_-]+)\.400\.([A-Za-z0-9_-]+)", url.path)
    if not match:
        return None
    return urlunsplit(url._replace(path=url.path.replace(".400.", ".1023."), query="", fragment=""))


def measure(client, url, stem):
    path, size, digest = client.download(url, stem)
    return inspect_photo(path, size, digest)


def inspect_photo(path, size=None, digest=None):
    path = Path(path)
    size = path.stat().st_size if size is None else size
    if digest is None:
        with path.open('rb') as f:
            digest = hashlib.file_digest(f,'sha256').hexdigest()
    # These trials compare still photos, not previews, animations or video.
    if path.suffix not in {".jpg", ".png", ".webp"}:
        raise DownloadError("Quality candidate is not a supported still image")
    probe = subprocess.run([shutil.which("ffprobe"), "-v", "error", "-protocol_whitelist", "file,pipe", "-show_entries",
                            "stream=codec_type,codec_name,width,height", "-of", "json", str(path)],
                           capture_output=True, text=True, timeout=60)
    if probe.returncode:
        raise DownloadError("ffprobe could not read the photo")
    streams = json.loads(probe.stdout).get("streams", [])
    if len(streams) != 1 or streams[0].get("codec_name") not in {"mjpeg", "png", "webp"}:
        raise DownloadError("Expected one still-image stream")
    width, height = streams[0].get("width", 0), streams[0].get("height", 0)
    if not width or not height:
        raise DownloadError("Photo dimensions are unavailable")
    return {"path": path.name, "bytes": size, "sha256": digest, "width": width, "height": height}


def upgrade_photo(archive, client, item):
    candidate_url = photo_candidate(item)
    if not candidate_url:
        return {'status':'ineligible'}
    previous = archive.latest_photo_upgrade(item.key)
    row = archive.row(item.key)
    if previous and previous['status']=='completed' and row and row['path']==previous['target_path'] and archive.valid(item.key,True):
        return {'status':'already_upgraded'}
    if not archive.valid(item.key,True):
        return {'status':'original_invalid'}
    source = inspect_photo(archive.root / row['path'])
    source['path'] = row['path']
    staging = archive.root / 'quality-staging' / uuid.uuid4().hex
    private_dir(staging, exist_ok=False)
    try:
        try:
            candidate = measure(client,candidate_url,staging/'candidate')
        except DownloadError as exc:
            if str(exc).startswith(('HTTP 404 ','HTTP 410 ')):
                return {'status':'unavailable'}
            raise
        candidate_file = staging / candidate['path']
        candidate['path'] = candidate_file.relative_to(archive.root).as_posix()
        aspect_ok = abs((candidate['width']/candidate['height'])/(source['width']/source['height'])-1)<=.01
        larger = (candidate['width']>=source['width'] and candidate['height']>=source['height']
                  and candidate['width']*candidate['height']>source['width']*source['height'])
        if not aspect_ok or not larger:
            return {'status':'no_improvement'}
        score = similarity(archive.root,source,candidate)
        if score < .95:
            return {'status':'review_required','ssim_at_published_size':score}
        return commit_photo_upgrade(archive, item, row, source, candidate,
                                    candidate_file, candidate_url, score)
    finally:
        shutil.rmtree(staging,ignore_errors=True)


def approve_photo(archive, owner, review_dir, key, published_sha256, candidate_sha256):
    """Adopt one explicitly reviewed pair. No network or automatic threshold change."""
    for value in (key, published_sha256, candidate_sha256):
        if not re.fullmatch(r'[0-9a-f]{64}', value):
            raise ValueError('Approval requires a full lowercase key and two SHA-256 hashes')
    if not shutil.which('ffmpeg') or not shutil.which('ffprobe'):
        raise ValueError('Photo approval requires FFmpeg and ffprobe')
    review_dir = Path(review_dir).resolve()
    allowed = (archive.root / 'quality-tests' / owner).resolve()
    if not allowed.is_relative_to(archive.root.resolve()) or not review_dir.is_relative_to(allowed) or review_dir == allowed:
        raise ValueError('Review folder must be inside quality-tests for this username')

    def review_file(name):
        if not isinstance(name, str) or Path(name).name != name or name in {'.', '..'}:
            raise ValueError('Review file must be a filename inside the review folder')
        path = (review_dir / name).resolve()
        if not path.is_relative_to(review_dir) or not path.is_file():
            raise ValueError('Review file missing or outside its review folder')
        return path

    report = json.loads(review_file('report.json').read_text(encoding='utf-8'))
    if not isinstance(report, dict) or report.get('username') != owner:
        raise ValueError('Review report username does not match')
    results = report.get('results')
    if not isinstance(results, list):
        raise ValueError('Review report results are invalid')
    matches = [r for r in results if isinstance(r, dict) and r.get('key') == key]
    if len(matches) != 1 or matches[0].get('status') not in {'review_required', 'higher_resolution_candidate'}:
        raise ValueError('Report must contain exactly one reviewable photo with this key')
    reviewed = matches[0]
    measured = {}
    for role, digest in (('published', published_sha256), ('candidate', candidate_sha256)):
        entry = reviewed.get(role)
        if not isinstance(entry, dict) or entry.get('sha256') != digest:
            raise ValueError('Approval hash does not match the review report: '+role)
        path = review_file(entry.get('path'))
        info = inspect_photo(path)
        if any(info.get(field) != entry.get(field) for field in ('sha256', 'bytes', 'width', 'height')):
            raise ValueError('Review file changed or differs from report: '+role)
        measured[role] = (path, info)
    row = archive.row(key)
    if not row or row['username'] != owner or row['status'] != 'completed':
        raise ValueError('Photo is not completed in this username archive')
    try:
        item = Media(**json.loads(row['metadata']))
    except (TypeError, ValueError) as exc:
        raise ValueError('Archived photo metadata is invalid') from exc
    candidate_url = photo_candidate(item)
    if (item.key != key or item.username != owner or not candidate_url or
            reviewed.get('candidate_url') != candidate_url or
            reviewed.get('identity') != item.identity or reviewed.get('collection') != item.collection):
        raise ValueError('Review report does not describe this archived saved photo')
    previous = archive.latest_photo_upgrade(key)
    if (previous and previous['status'] == 'completed' and row['path'] == previous['target_path'] and
            row['sha256'] == candidate_sha256 and previous['source_sha256'] == published_sha256 and
            archive.valid(key, True) and archive.file_valid(previous['source_path'], previous['source_bytes'], published_sha256)):
        return {'status': 'already_upgraded'}
    if row['sha256'] != published_sha256 or not archive.valid(key, True):
        raise ValueError('Archived original does not match the reviewed published photo')
    source = inspect_photo(archive.root / row['path'])
    source['path'] = row['path']
    candidate_file, candidate = measured['candidate']
    aspect_ok = abs((candidate['width']/candidate['height'])/(source['width']/source['height'])-1) <= .01
    larger = candidate['width'] >= source['width'] and candidate['height'] >= source['height'] and candidate['width']*candidate['height'] > source['width']*source['height']
    if not aspect_ok or not larger:
        raise ValueError('Reviewed candidate must be larger with the same aspect ratio')
    staging = archive.root / 'quality-staging' / uuid.uuid4().hex
    private_dir(staging, exist_ok=False)
    try:
        staged = staging / ('candidate'+candidate_file.suffix)
        ensure_private_file(staged)
        shutil.copyfile(candidate_file, staged)
        candidate = inspect_photo(staged)
        if candidate['sha256'] != candidate_sha256:
            raise ValueError('Candidate changed while copying; approval cancelled')
        candidate['path'] = staged.relative_to(archive.root).as_posix()
        score = similarity(archive.root, source, candidate)
        approval = {'approved_at': datetime.now(timezone.utc).isoformat(), 'review_run': review_dir.name,
                    'published_sha256': published_sha256, 'candidate_sha256': candidate_sha256,
                    'automatic_ssim_threshold': .95}
        return commit_photo_upgrade(archive, item, row, source, candidate, staged, candidate_url, score, approval)
    finally:
        shutil.rmtree(staging, ignore_errors=True)


def upgrade_saved_photos(archive,client,items,limit=3,retry=False):
    if limit is not None and limit < 1:
        raise ValueError('Photo upgrade limit must be at least 1')
    if not shutil.which('ffmpeg') or not shutil.which('ffprobe'):
        raise DownloadError('Photo upgrades require FFmpeg and ffprobe')
    summary={'eligible':0,'attempted':0,'upgraded':0,'already_upgraded':0,'not_archived':0,
             'unavailable':0,'no_improvement':0,'review_required':0,'original_invalid':0,'failed':0,'deferred':0,'cooldown':0}
    seen=set()
    for item in items:
        if item.key in seen or not photo_candidate(item):
            continue
        seen.add(item.key); summary['eligible']+=1
        row=archive.row(item.key)
        if not row or row['status']!='completed':
            summary['not_archived']+=1; continue
        previous=archive.latest_photo_upgrade(item.key)
        if previous and previous['status']=='completed' and row['path']==previous['target_path'] and archive.valid(item.key,True):
            summary['already_upgraded']+=1; continue
        if not retry and archive.photo_check_deferred(item.key):
            summary['cooldown']+=1; continue
        if limit is not None and summary['attempted']>=limit:
            summary['deferred']+=1; continue
        summary['attempted']+=1
        try:
            result=upgrade_photo(archive,client,item)
            summary[result['status']]+=1
            if result['status']!='upgraded':
                archive.record_photo_check(item.key,result['status'])
            print(json.dumps({'key':item.key,'photo_upgrade':result['status'],
                'source_dimensions':[result['source']['width'],result['source']['height']] if 'source' in result else None,
                'candidate_dimensions':[result['candidate']['width'],result['candidate']['height']] if 'candidate' in result else None}),flush=True)
        except InterruptedError:
            raise
        except (DownloadError,OSError,ValueError,RuntimeError,subprocess.SubprocessError) as exc:
            summary['failed']+=1
            archive.record_photo_check(item.key,'failed')
            print(json.dumps({'key':item.key,'photo_upgrade':'failed','error':redact_error(exc)[:300]}),flush=True)
            # Never mark the valid published photo failed because an upgrade failed.
    return summary


def similarity(root, published, candidate):
    width, height = published["width"], published["height"]
    # JPEG decode is full range. Implicit format/scale conversions can leave
    # the two branches in different ranges on different FFmpeg builds. Force
    # both comparison frames into the same range; never modify stored images.
    normalize = "in_range=auto:out_range=tv,format=yuv420p,setsar=1"
    command = [shutil.which("ffmpeg"), "-nostdin", "-v", "info",
               "-protocol_whitelist", "file,pipe", "-i", str(root / published["path"]),
               "-protocol_whitelist", "file,pipe", "-i", str(root / candidate["path"]), "-filter_complex",
               f"[0:v]scale=iw:ih:{normalize}[a];[1:v]scale={width}:{height}:flags=lanczos:{normalize}[b];[a][b]ssim",
               "-frames:v", "1", "-f", "null", "-"]
    result = subprocess.run(command, capture_output=True, text=True, timeout=60)
    match = re.search(r"All:([0-9.]+)", result.stderr)
    if result.returncode or not match:
        raise DownloadError("Photo similarity comparison failed")
    return float(match[1])


def quality_trial(client, snapshot, archive_root, limit=3):
    if not 1 <= limit <= 25:
        raise ValueError("--limit must be between 1 and 25")
    if not shutil.which("ffprobe") or not shutil.which("ffmpeg"):
        raise DownloadError("quality-test requires FFmpeg and ffprobe; both are included in Docker")
    eligible = [(item, photo_candidate(item)) for item in snapshot.items]
    eligible = [(item, url) for item, url in eligible if url]
    # Sample separate collections first, then fill from remaining photos.
    chosen, seen_keys, seen_collections = [], set(), set()
    for distinct in (True, False):
        for item, url in eligible:
            if item.key in seen_keys or (distinct and item.collection in seen_collections):
                continue
            chosen.append((item, url)); seen_keys.add(item.key); seen_collections.add(item.collection)
            if len(chosen) >= limit:
                break
        if len(chosen) >= limit:
            break
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid.uuid4().hex[:8]
    root = Path(archive_root) / "quality-tests" / snapshot.username / stamp
    private_dir(root, exist_ok=False)
    report = {"username": snapshot.username, "checked_at": datetime.now(timezone.utc).isoformat(),
              "eligible_photos": len({i.key for i, _ in eligible}), "checked": 0,
              "higher_resolution_candidates": 0, "unavailable": 0, "failed": 0,
              "output": str(root), "archived_media_modified": False, "database_modified": False, "results": [],
              "scope": "SavedStories photo format 400 -> 1023 only; higher dimensions do not prove original upload quality"}
    for item, url in chosen:
        row = {"key": item.key, "identity": item.identity, "collection": item.collection,
               "timestamp": item.timestamp, "published_url": item.url, "candidate_url": url}
        try:
            row["published"] = measure(client, item.url, root / (item.key[:32] + "-published"))
            try:
                row["candidate"] = measure(client, url, root / (item.key[:32] + "-1023"))
            except DownloadError as exc:
                if str(exc).startswith("HTTP 404 ") or str(exc).startswith("HTTP 410 "):
                    row["status"] = "candidate_unavailable"; report["unavailable"] += 1
                else:
                    raise
            if "candidate" in row:
                a, b = row["published"], row["candidate"]
                aspect_ok = abs((b["width"] / b["height"]) / (a["width"] / a["height"]) - 1) <= .01
                row["same_aspect_ratio"] = aspect_ok
                if aspect_ok:
                    row["ssim_at_published_size"] = similarity(root, a, b)
                larger = b["width"] >= a["width"] and b["height"] >= a["height"] and b["width"] * b["height"] > a["width"] * a["height"]
                if aspect_ok and row.get("ssim_at_published_size", 0) >= .95 and larger:
                    row["status"] = "higher_resolution_candidate"; report["higher_resolution_candidates"] += 1
                elif a["sha256"] == b["sha256"]:
                    row["status"] = "identical"
                else:
                    row["status"] = "review_required"
        except (DownloadError, OSError, ValueError, subprocess.SubprocessError) as exc:
            if isinstance(exc, InterruptedError):
                raise
            # Do not expose URL parameters in console errors.
            row["status"] = "failed"; row["error"] = re.sub(r"https?://[^\s]+", "[URL omitted]", str(exc))[:300]
            report["failed"] += 1
        report["checked"] += 1; report["results"].append(row)
        atomic_json(root / "report.json", report)
        print(json.dumps({"key": item.key, "status": row["status"],
                          "published": row.get("published"), "candidate": row.get("candidate"),
                          "ssim_at_published_size": row.get("ssim_at_published_size")}), flush=True)
    atomic_json(root / "report.json", report)
    print(json.dumps({k: v for k, v in report.items() if k != "results"}), flush=True)
    return report
