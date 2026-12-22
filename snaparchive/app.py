from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import Request, urlopen
from urllib.error import HTTPError, URLError
import argparse
import hashlib
import json
import os
import re
import shutil
import signal
import sqlite3
import subprocess
import threading
import time
import sys

from . import __version__
from .archive import Archive, now, writer_lock
from .extract import ExtractionError, extract, extract_spotlight, page_props, spotlight_link, username
from .http import (DownloadError, HTTPClient, InvalidMediaError, PublicProfileAccessDenied, MAX_MEDIA_BYTES, MAX_TRANSFER_SECONDS,
                   atomic_json, media_extension, validate_url)
from .metadata import sidecar_path
from .privacy import private_dir, redact_error
from .scheduler import PROFILE_PAUSE_SCHEMA, active_profile_pause, profile_pause_details, remember_profile_pause

DEFAULTS = {"usernames": [], "categories": ["Stories", "SavedStories", "Spotlight"],
            "archive_dir": "./data", "poll_interval_seconds": 900,
            "request_delay_seconds": [2, 5], "retries": 4, "timeout_seconds": 30,
            "photo_upgrades_per_check": 0, "story_notification_buffer_seconds": 10800}


def config(path):
    path = Path(path).resolve()
    loaded = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(loaded, dict):
        raise ValueError("Configuration must be a JSON object")
    unknown = set(loaded) - set(DEFAULTS)
    if unknown:
        raise ValueError("Unknown configuration fields: " + ", ".join(sorted(unknown)))
    result = {**DEFAULTS, **loaded}
    if not isinstance(result["usernames"], list) or not all(isinstance(x, str) for x in result["usernames"]):
        raise ValueError("usernames must be a list of strings")
    result["usernames"] = list(dict.fromkeys(username(x) for x in result["usernames"]))
    if not isinstance(result["categories"], list) or not result["categories"] or set(result["categories"]) - {"Stories", "SavedStories", "Spotlight"}:
        raise ValueError("categories must contain Stories, SavedStories and/or Spotlight")
    for key, minimum, maximum in [("poll_interval_seconds",60,86400*30), ("retries",1,10), ("timeout_seconds",5,300), ("story_notification_buffer_seconds",0,86400)]:
        value = result[key]
        if isinstance(value, bool) or not isinstance(value, int) or not minimum <= value <= maximum:
            raise ValueError(f"{key} must be an integer between {minimum} and {maximum}")
    budget=result['photo_upgrades_per_check']
    if isinstance(budget,bool) or not isinstance(budget,int) or not 0<=budget<=25:
        raise ValueError('photo_upgrades_per_check must be an integer between 0 and 25')
    delay = result["request_delay_seconds"]
    if not isinstance(delay, list) or len(delay) != 2 or not all(isinstance(x, (int,float)) and not isinstance(x,bool) and 0 <= x <= 300 for x in delay) or delay[0] > delay[1]:
        raise ValueError("request_delay_seconds must be [minimum, maximum] between 0 and 300")
    if not isinstance(result["archive_dir"], str) or not result["archive_dir"]:
        raise ValueError("archive_dir must be a folder path")
    root = Path(result["archive_dir"])
    result["archive_dir"] = (path.parent / root).resolve() if not root.is_absolute() else root.resolve()
    return result


def safe_error(exc):
    return redact_error(exc)


def snapshot(client, user, categories):
    return extract(page_props(client.text(f"https://www.snapchat.com/@{user}")), user, categories)


def stem_for(root, item):
    collection = re.sub(r"[^a-zA-Z0-9_-]", "_", item.collection)[:64] or "collection"
    try:
        prefix = datetime.fromtimestamp(item.timestamp, timezone.utc).strftime("%Y-%m-%d_%H-%M-%S") if item.timestamp else "undated"
    except (OverflowError, OSError, ValueError):
        prefix = "undated"
    return root / "media" / item.username / item.category / collection / (prefix + "_" + item.key[:32])


def check_decodable(path):
    executable = shutil.which("ffprobe")
    if not executable:
        return {"validation": "signature_and_size"}
    result = subprocess.run([executable, "-v", "error", "-protocol_whitelist", "file,pipe", "-show_entries", "stream=codec_type,codec_name,width,height:format=duration",
                             "-of", "json", str(path)], capture_output=True, text=True, timeout=60)
    if result.returncode:
        raise DownloadError("ffprobe could not read downloaded media")
    data = json.loads(result.stdout)
    if not any(s.get("codec_type") == "video" for s in data.get("streams", [])):
        raise DownloadError("Downloaded file has no image/video stream")
    return {"validation": "ffprobe", **data}


def download_stream(client, item, stem):
    # Only used for an actual manifest URL returned by the public page.
    # No guesswork about undocumented mobile formats or quality URL variants.
    validate_url(item.url)
    try:
        import yt_dlp
    except ImportError:
        raise DownloadError("Stream requires yt-dlp; run the setup script") from None
    staging = stem.parent / ("stream_" + item.key[:32])
    private_dir(staging)
    client.pace()
    deadline=time.monotonic()+MAX_TRANSFER_SECONDS
    def check_budget():
        if time.monotonic() >= deadline:
            raise InvalidMediaError('Stream transfer exceeded its time limit')
        if sum(file.stat().st_size for file in staging.iterdir() if file.is_file()) > MAX_MEDIA_BYTES:
            raise InvalidMediaError('Stream exceeds the per-file staging limit')
    def progress(_):
        if client.stop and client.stop.is_set():
            raise InterruptedError("Stopping")
        check_budget()
    try:
        from .streams import guarded_downloader
        check_budget()
        with guarded_downloader(client, {"quiet": True, "no_warnings": True, "noplaylist": True,
                              "format": "bv*+ba/b", "merge_output_format": "mp4",
                              "outtmpl": str(staging / "media.%(ext)s"), "socket_timeout": client.timeout,
                              "retries": client.retries, "fragment_retries": client.retries,
                              "concurrent_fragment_downloads": 1, "progress_hooks": [progress]}) as ydl:
            ydl.extract_info(item.url, download=True)
        check_budget()
        files = [p for p in staging.glob("media.*") if p.suffix in {".mp4", ".webm", ".mkv"}]
        if len(files) != 1:
            raise DownloadError("Stream download did not produce one completed file")
        with files[0].open("rb") as f:
            media_extension(f.read(64))
        check_decodable(files[0])
        target = stem.with_suffix(files[0].suffix)
        size = files[0].stat().st_size
        with files[0].open("rb") as f:
            digest = hashlib.file_digest(f,"sha256").hexdigest()
        if os.name == 'posix':
            files[0].chmod(0o600)
        os.replace(files[0],target)
        return target,size,digest
    except yt_dlp.utils.DownloadError as exc:
        if client.stop and client.stop.is_set():
            raise InterruptedError("Stopping") from None
        raise DownloadError("Stream downloader failed: " + safe_error(exc)) from None
    finally:
        shutil.rmtree(staging, ignore_errors=True)


def download_item(client, item, root):
    stem = stem_for(root, item)
    if urlsplit(item.url).path.lower().endswith(".m3u8"):
        path,size,digest = download_stream(client,item,stem)
    else:
        path,size,digest = client.download(item.url,stem)
    validation = check_decodable(path)
    atomic_json(sidecar_path(root, path), {**item.to_dict(), "downloaded_at": now(),
                "bytes": size, "sha256": digest, "media_info": validation,
                "quality_source": "media URL exposed by Snapchat's public website"})
    return path,size,digest


def run_account(archive, client, user, categories, limit=None, webhook_enabled=False, snapshot_result=None, photo_upgrade_budget=0, queued_remaining=0, work_kind=None, work_queue=None):
    run_id = archive.start_run(user)
    summary = {"username": user,"checked_at":now(),"downloaded":0,"skipped":0,"failed":0,"deferred":0}
    status = "failed"
    try:
        snap = snapshot_result if snapshot_result is not None else snapshot(client,user,categories)
        summary.update(snap.summary())
        if snap.coverage == "public_page_snapshot":
            atomic_json(archive.root / "profiles" / (user + ".json"), {"checked_at":now(),"profile":snap.profile,**snap.summary()})
        archive.discover(snap.items)
        # The first occurrence determines placement: current Stories take priority.
        seen = set()
        unique_items = []
        for item in snap.items:
            if item.key not in seen:
                seen.add(item.key)
                unique_items.append(item)
        attempted = 0
        for item in unique_items:
            if archive.valid(item.key):
                summary["skipped"] += 1
                continue
            if limit is not None and attempted >= limit:
                summary["deferred"] += 1
                continue
            attempted += 1
            try:
                path,size,digest = download_item(client,item,archive.root)
                archive.complete(item,path,size,digest)
                summary["downloaded"] += 1
                print(f"[saved] {user}/{item.category}: {path.name}", flush=True)
            except InterruptedError:
                raise
            except (DownloadError,OSError,ValueError,subprocess.SubprocessError) as exc:
                error = safe_error(exc)
                archive.fail(item.key,error)
                summary["failed"] += 1
                kind=getattr(exc,'kind','validation_or_storage')
                failures=summary.setdefault('failure_kinds',{})
                failures[kind]=failures.get(kind,0)+1
                summary['last_transfer_attempts']=getattr(exc,'attempts',1)
                print(f"[download-failed] {user}: {error}",flush=True)
        if photo_upgrade_budget:
            from .quality import upgrade_saved_photos
            try:
                summary['photo_upgrades']=upgrade_saved_photos(archive,client,unique_items,photo_upgrade_budget)
                if summary['photo_upgrades']['failed'] or summary['photo_upgrades']['original_invalid']:
                    summary['warnings'].append('Some photo upgrades failed verification; existing archive state was preserved')
            except (DownloadError,OSError,ValueError) as exc:
                if isinstance(exc,InterruptedError):
                    raise
                summary['warnings'].append('Photo upgrades unavailable: '+safe_error(exc))
        summary["overlays_exposed"] = sum(bool(i.overlay_url) for i in unique_items)
        if summary["overlays_exposed"]:
            summary["warnings"].append("Separate overlays exist; their URLs are preserved in metadata but compositing/downloading overlays is not implemented")
        status = "partial" if (summary["failed"] or summary["deferred"] or summary["warnings"]) else "checked"
    except InterruptedError:
        status = "interrupted"
        summary["error"] = "Stopped before the check completed"
        raise
    except (DownloadError,ExtractionError,OSError,ValueError) as exc:
        summary["error"] = safe_error(exc)
        summary['discovery']={'outcome':'failed','error_type':type(exc).__name__}
        if isinstance(exc,PublicProfileAccessDenied):
            summary['discovery'].update(remember_profile_pause(archive.db,exc))
        print(f"[account-failed] {user}: {summary['error']}",flush=True)
    except (AttributeError,TypeError,KeyError,IndexError) as exc:
        summary['error']='Unexpected account data failure ('+type(exc).__name__+'); other accounts continue'
        summary['discovery']={'outcome':'failed','error_type':type(exc).__name__}
        print(f"[account-failed] {user}: {summary['error']}",flush=True)
    finally:
        summary['deferred']+=queued_remaining
        if work_kind:
            summary['work_kind']=work_kind
            summary['queue']={**(work_queue or {'downloads_remaining':queued_remaining}),'delivery':'independently queued'}
        summary["status"] = status
        summary['downloads']={'outcome':'not_started' if (summary.get('discovery') or {}).get('outcome')=='failed' and not summary['downloaded'] and not summary['failed'] else 'failed' if summary['failed'] else ('queued' if summary['deferred'] else 'healthy'),
                              'failed':summary['failed'],'deferred':summary['deferred']}
        archive.finish_run(run_id,status,summary,notify=webhook_enabled and (summary["downloaded"] > 0 or status == "failed" or summary["failed"] > 0 or (summary.get('photo_upgrades') or {}).get('upgraded',0)>0))
        print(json.dumps(summary,ensure_ascii=False),flush=True)
    return summary


def apply_reload(cfg,archive,control,client=None):
    archive.story_buffer_seconds=cfg['story_notification_buffer_seconds']
    if control:
        control.configured=tuple(cfg['usernames'])
        control.story_buffer_seconds=cfg['story_notification_buffer_seconds']
    if client:
        client.delay=cfg['request_delay_seconds']
        client.retries=cfg['retries']
        client.timeout=cfg['timeout_seconds']


def watch_fair(archive,client,cfg,config_path,control,wake,stop,runtime):
    from .scheduler import FairScheduler
    scheduler=FairScheduler(archive,client,cfg,control,runtime)
    initial_root=cfg['archive_dir']
    reload_at=0
    while not stop.is_set():
        if time.monotonic()>=reload_at:
            try:
                updated=config(config_path)
                if updated['archive_dir']!=initial_root:
                    raise ValueError('Restart the program to change archive_dir')
                apply_reload(updated,archive,control,client)
                cfg=updated
                scheduler.cfg=cfg
            except (ValueError,OSError) as error:
                print('[config] '+safe_error(error)+'; retaining previous settings',flush=True)
            reload_at=time.monotonic()+5
        active=scheduler.step()
        flush_notifications(archive,os.environ.get('SNAPARCHIVE_DISCORD_WEBHOOK',''))
        if not active:
            wake.wait(1)
            wake.clear()
    return 0


def flush_notifications(archive, webhook):
    if not webhook:
        return
    p=urlsplit(webhook)
    if p.scheme != "https" or p.hostname not in {"discord.com","discordapp.com"} or not p.path.startswith("/api/webhooks/") or p.username or p.password:
        raise ValueError("SNAPARCHIVE_DISCORD_WEBHOOK must be a Discord HTTPS webhook URL")
    for row in archive.db.execute("SELECT * FROM outbox WHERE sent_at IS NULL ORDER BY id LIMIT 10").fetchall():
        body=json.loads(row["body"])
        message=f"SnapArchive @{body['username']}: {body['downloaded']} saved, {body['failed']} download failures. Status: {body['status']}."
        if (body.get('photo_upgrades') or {}).get('upgraded'):
            message+=f" {body['photo_upgrades']['upgraded']} photos upgraded; originals retained."
        payload=json.dumps({"content":message,"allowed_mentions":{"parse":[]}}).encode()
        with archive.db:
            archive.db.execute("UPDATE outbox SET attempts=attempts+1 WHERE id=?",(row["id"],))
        try:
            with urlopen(Request(webhook,data=payload,headers={"Content-Type":"application/json"}),timeout=15) as response:
                if response.status not in {200,204}:
                    raise DownloadError("Unexpected notification response")
            with archive.db:
                archive.db.execute("UPDATE outbox SET sent_at=? WHERE id=?",(now(),row["id"]))
        except (HTTPError,URLError,TimeoutError,DownloadError,OSError):
            print("[notification-pending] Discord delivery failed; retained for the next run",flush=True)
            break


def main(argv=None):
    parser=argparse.ArgumentParser(description="SnapArchive: public Snapchat Stories, saved Stories and Spotlight monitor")
    parser.add_argument("--config",default="config.json")
    parser.add_argument("--version",action="version",version=__version__)
    sub=parser.add_subparsers(dest="command",required=True)
    probe=sub.add_parser("probe",help="Read-only public discovery; no archive writes or downloads")
    probe.add_argument("usernames",nargs="*")
    once=sub.add_parser("once",help="One download/check cycle")
    once.add_argument("--limit",type=int,help="Maximum attempted downloads per account, useful for first test")
    direct=sub.add_parser("import-spotlight",help="Archive exact public Spotlight links with creator verification")
    direct.add_argument("username",help="Creator whose clips may be archived")
    direct.add_argument("urls",nargs="+",help="Direct /spotlight/ID or /@USERNAME/spotlight/ID links")
    direct.add_argument("--probe",action="store_true",help="Read-only link check; no archive writes or media downloads")
    quality=sub.add_parser("quality-test",help="Test larger public saved-photo candidates in a separate folder; preserve archive")
    quality.add_argument("username")
    quality.add_argument("--limit",type=int,default=3,help="Photos to compare, 1-25; defaults to 3 across separate collections")
    upgrade=sub.add_parser('upgrade-photos',help='Upgrade archived saved photos; retain originals and stable keys')
    upgrade.add_argument('username')
    bounds=upgrade.add_mutually_exclusive_group()
    bounds.add_argument('--limit',type=int,default=3,help='Maximum new attempts, default 3; already upgraded photos are skipped')
    bounds.add_argument('--all',action='store_true',help='Attempt every eligible archived photo')
    upgrade.add_argument('--retry',action='store_true',help='Ignore cooldowns for previously unavailable or failed candidates')
    approve=sub.add_parser('approve-photo',help='Adopt one manually reviewed local photo pair; retain original')
    approve.add_argument('username')
    approve.add_argument('review_dir',help='Existing quality-test folder inside the archive')
    approve.add_argument('--key',required=True)
    approve.add_argument('--published-sha256',required=True)
    approve.add_argument('--candidate-sha256',required=True)
    sub.add_parser("watch",help="Monitor; reload usernames/settings each cycle")
    sub.add_parser("status",help="Show archive counts and run history")
    audit=sub.add_parser("audit",help="Read-only file/hash audit; use --repair to recover/flag damaged state")
    audit.add_argument('--repair',action='store_true',help='Allow upgrade recovery and flag invalid media for rediscovery')
    sub.add_parser("doctor",help="Local configuration/dependency checks, no network")
    sub.add_parser("support-report",help="Share-safe version and health summary, no paths or accounts")
    sub.add_parser('health',help='Read liveness/readiness and recent worker progress without touching SQLite')
    inspect=sub.add_parser('inspect',help='Read-only database inspection; optionally verify media')
    inspect.add_argument('--files',action='store_true')
    inspect.add_argument('--deep',action='store_true',help='Full FFmpeg decode in addition to hashes')
    backup=sub.add_parser('backup',help='Online SQLite state backup; media and sidecars are not included')
    backup.add_argument('--output',required=True,help='New destination folder')
    verify=sub.add_parser('verify-backup',help='Isolated state/optional-media verification; never starts a writer or notifications')
    verify.add_argument('folder')
    verify.add_argument('--media-root')
    verify.add_argument('--sample',type=int,default=0,help='Sample per media/original class; zero verifies all when media-root is provided')
    metadata=sub.add_parser('migrate-metadata',help='Preview moving legacy media JSON to metadata; offline and no database changes')
    metadata.add_argument('--apply',action='store_true',help='Move verified sidecars; default only previews')
    metadata.add_argument('--restore-adjacent',action='store_true',help='Reverse the move before restoring older program code')
    args=parser.parse_args(argv)
    stop=threading.Event()
    signal.signal(signal.SIGTERM,lambda *_:stop.set())
    signal.signal(signal.SIGINT,lambda *_:stop.set())
    try:
        if args.command=='support-report':
            from .diagnostics import support_report
            print(json.dumps(support_report(args.config, config),indent=2))
            return 0
        cfg=config(args.config)
        if args.command=='health':
            from .health import inspect_health
            value=inspect_health(cfg['archive_dir'])
            print(json.dumps(value,indent=2))
            return 0 if value['healthy'] else 1
        if args.command in {'inspect','backup','verify-backup'} or (args.command=='audit' and not args.repair):
            from . import maintenance
            def progress(done,total):
                print(f'[audit] Verified {done}/{total} referenced files',file=sys.stderr,flush=True)
            if args.command=='backup':
                result=maintenance.backup(cfg['archive_dir'],args.output,args.config)
            elif args.command=='verify-backup':
                if args.sample<0:
                    raise ValueError('--sample must be nonnegative')
                result=maintenance.verify_backup(args.folder,args.media_root,args.sample)
            else:
                result=maintenance.inspect(cfg['archive_dir'],files=args.command=='audit' or args.files,
                                           deep=getattr(args,'deep',False),progress=progress)
                if args.command=='audit':
                    failures=result['invalid_files']
                    result.update(checked=result['completed_media_records'],
                                  invalid=[r['key'] for r in failures if r['kind']=='media'],
                                  originals_checked=result['original_records'],
                                  invalid_originals=[r for r in failures if r['kind']=='original'],photo_recovery=[])
            print(json.dumps(result,indent=2))
            return 1 if result.get('invalid_files') else 0
        if args.command=="doctor":
            try:
                from yt_dlp.version import __version__ as ytdlp_version
            except ImportError:
                ytdlp_version=None
            print(json.dumps({"version":__version__,"usernames":cfg["usernames"],"archive_dir":str(cfg["archive_dir"]),
                  "yt_dlp":ytdlp_version,"ffprobe":bool(shutil.which("ffprobe")),"ffmpeg":bool(shutil.which("ffmpeg")),
                  "photo_upgrades_per_check":cfg['photo_upgrades_per_check'],
                  "story_notification_buffer_seconds":cfg['story_notification_buffer_seconds'],
                  "media_metadata_dir":str(cfg['archive_dir'] / 'metadata'),
                  "scope":"logged-out public content","pagination":"not implemented"},indent=2))
            return 0
        if args.command=='migrate-metadata':
            from .metadata import migrate_sidecars
            last_report=[0]
            def migration_progress(value):
                if time.monotonic()-last_report[0]>=5:
                    print(f"[metadata] Scanned {value['found']} JSON files; {value['ready']} eligible; {value['moved']} moved; {len(value['issues'])} issues",file=sys.stderr,flush=True)
                    last_report[0]=time.monotonic()
            try:
                with writer_lock(cfg['archive_dir'] / 'writer.lock'):
                    result=migrate_sidecars(cfg['archive_dir'],apply=args.apply,stop=stop,restore_adjacent=args.restore_adjacent,progress=migration_progress)
            except InterruptedError:
                print('[stopped] Metadata migration interrupted; rerun to continue')
                return 130
            print(json.dumps(result,indent=2))
            return 1 if result['issues'] else 0
        if args.command=="once" and args.limit is not None and args.limit<1:
            raise ValueError("--limit must be at least 1")
        if args.command=='upgrade-photos' and args.limit<1:
            raise ValueError('--limit must be at least 1')
        if args.command=="quality-test":
            from .quality import quality_trial
            if not 1<=args.limit<=25:
                raise ValueError("--limit must be between 1 and 25")
            owner=username(args.username)
            client=HTTPClient(cfg["request_delay_seconds"],cfg["retries"],cfg["timeout_seconds"],stop)
            result=quality_trial(client,snapshot(client,owner,["SavedStories"]),cfg["archive_dir"],args.limit)
            return 1 if result["failed"] else 0
        if args.command=="probe":
            users=list(dict.fromkeys(username(u) for u in args.usernames)) or cfg["usernames"]
            if not users:
                raise ValueError("Add a username or pass it after probe")
            client=HTTPClient(cfg["request_delay_seconds"],cfg["retries"],cfg["timeout_seconds"],stop)
            failed=False
            for user in users:
                try:
                    print(json.dumps(snapshot(client,user,cfg["categories"]).summary(),indent=2))
                except (DownloadError,ExtractionError) as exc:
                    failed=True
                    print(json.dumps({"username":user,"error":safe_error(exc)}))
                    if isinstance(exc,PublicProfileAccessDenied):
                        break  # Do not test another profile after the site refuses access.
            return 1 if failed else 0
        if args.command=="status":
            if not (cfg["archive_dir"] / "archive.sqlite3").exists():
                print(json.dumps({"media":[],"recent_runs":[],"pending_notifications":0}))
                return 0
            archive=Archive(cfg["archive_dir"],read_only=True)
            try:
                print(json.dumps(archive.status(),indent=2))
                return 0
            finally:
                archive.close()
        if args.command=="import-spotlight":
            owner=username(args.username)
            links=list(dict.fromkeys(spotlight_link(u,owner) for u in args.urls))
            client=HTTPClient(cfg["request_delay_seconds"],cfg["retries"],cfg["timeout_seconds"],stop)
            if args.probe:
                failed=False
                for url,sid in links:
                    try:
                        result=extract_spotlight(page_props(client.text(url)),owner,sid)
                        print(json.dumps({"clip_id":sid,**result.summary()},indent=2))
                    except (DownloadError,ExtractionError) as exc:
                        failed=True
                        print(json.dumps({"clip_id":sid,"error":safe_error(exc)}))
                return 1 if failed else 0
            with writer_lock(cfg["archive_dir"] / "writer.lock"):
                archive=Archive(cfg["archive_dir"])
                try:
                    archive.recover_runs()
                    failed=False
                    for url,sid in links:
                        try:
                            result=extract_spotlight(page_props(client.text(url)),owner,sid)
                            summary=run_account(archive,client,owner,["Spotlight"],snapshot_result=result)
                            failed=failed or bool(summary["failed"]) or summary["status"]=="failed"
                        except (DownloadError,ExtractionError) as exc:
                            failed=True
                            print(json.dumps({"clip_id":sid,"error":safe_error(exc)}))
                    return 1 if failed else 0
                finally:
                    archive.close()
        with writer_lock(cfg["archive_dir"] / "writer.lock"):
            from .health import RuntimeState
            runtime=RuntimeState(cfg['archive_dir']) if args.command=='watch' else None
            try:
                archive=Archive(cfg["archive_dir"],progress=runtime.update if runtime else None)
            except BaseException:
                if runtime:
                    runtime.close()
                raise
            control=None
            try:
                if args.command=="audit":
                    keys=[r[0] for r in archive.db.execute("SELECT key FROM media WHERE status='completed'")]
                    invalid=[k for k in keys if not archive.valid(k,verify_hash=True)]
                    originals=archive.audit_originals()
                    print(json.dumps({"checked":len(keys),"invalid":invalid,**originals,'photo_recovery':archive.photo_recovery},indent=2))
                    # Flag invalid files so the next discovery can repair them.
                    for key in invalid:
                        archive.fail(key,"File missing, truncated or checksum mismatch; rediscover to repair")
                    return 1 if invalid or originals['invalid_originals'] else 0
                if args.command=='upgrade-photos':
                    from .quality import upgrade_saved_photos
                    owner=username(args.username)
                    client=HTTPClient(cfg['request_delay_seconds'],cfg['retries'],cfg['timeout_seconds'],stop)
                    current=snapshot(client,owner,['SavedStories'])
                    archive.discover(current.items)
                    result=upgrade_saved_photos(archive,client,current.items,None if args.all else args.limit,args.retry)
                    print(json.dumps({'username':owner,**result,'originals_retained':True,'identity_keys_changed':False}))
                    return 1 if result['failed'] or result['original_invalid'] else 0
                if args.command=='approve-photo':
                    from .quality import approve_photo
                    owner=username(args.username)
                    try:
                        result=approve_photo(archive,owner,args.review_dir,args.key,args.published_sha256,args.candidate_sha256)
                    except (DownloadError,subprocess.SubprocessError) as exc:
                        raise ValueError(safe_error(exc)) from exc
                    print(json.dumps({'username':owner,'key':args.key,**result,'originals_retained':True,'identity_keys_changed':False}))
                    return 0
                wake=threading.Event()
                if args.command=='watch':
                    from .control import enable
                    control=enable(archive,wake,stop,cfg['usernames'],story_buffer_seconds=cfg['story_notification_buffer_seconds'],runtime=runtime)
                if not cfg["usernames"] and not control:
                    raise ValueError("Add usernames to config.json before starting downloads")
                archive.recover_runs()
                if args.command=='watch':
                    runtime.update('ready',ready=True)
                    if not os.environ.get('SNAPARCHIVE_DISCORD_WEBHOOK',''):
                        client=HTTPClient(cfg['request_delay_seconds'],cfg['retries'],cfg['timeout_seconds'],stop,progress=runtime.update)
                        return watch_fair(archive,client,cfg,args.config,control,wake,stop,runtime)
                    print('[watch] Legacy webhook summaries retain the sequential compatibility scheduler',flush=True)
                archive.db.execute(PROFILE_PAUSE_SCHEMA)
                initial_root=cfg["archive_dir"]
                next_poll=0
                while not stop.is_set():
                    wake.clear()
                    regular=time.monotonic()>=next_poll
                    webhook=os.environ.get("SNAPARCHIVE_DISCORD_WEBHOOK","")
                    resume_at=active_profile_pause(archive.db,time.time())
                    results=[]
                    flush_notifications(archive,webhook)
                    if resume_at is None:
                        if control:
                            from .control import accounts
                            targets=accounts(archive.db,cfg['usernames']) if regular else [r[0] for r in archive.db.execute('SELECT DISTINCT username FROM discord_checks WHERE completed_at IS NULL ORDER BY id')]
                        else:
                            targets=cfg['usernames']
                        client=HTTPClient(cfg["request_delay_seconds"],cfg["retries"],cfg["timeout_seconds"],stop,progress=runtime.update if runtime else None)
                        for user in targets:
                            if stop.is_set():
                                break
                            if runtime:
                                runtime.update('account_check',active_account=user,expected_until=time.time()+300)
                            result=run_account(archive,client,user,cfg["categories"],getattr(args,"limit",None),bool(webhook),photo_upgrade_budget=cfg['photo_upgrades_per_check'])
                            results.append(result)
                            resume_at=result.get('discovery',{}).get('paused_until')
                            if resume_at is not None:
                                break
                        flush_notifications(archive,webhook)
                    heartbeat={"checked_at":now(),"results":results}
                    if resume_at is not None:
                        pause_status={'status':'access_paused','discovery':{'outcome':'paused',**profile_pause_details(resume_at)}}
                        heartbeat.update(pause_status)
                        print(json.dumps(pause_status),flush=True)
                    atomic_json(archive.root / "heartbeat.json",heartbeat)
                    if args.command=="once":
                        return 1 if resume_at is not None or any(r['status']=='failed' or r['failed'] for r in results) else 0
                    if resume_at is not None:
                        # Queued Discord checks stay pending until a regular sweep can resume.
                        next_poll=0
                        wait=max(0,resume_at-time.time())
                        if runtime:
                            runtime.update('access_paused',active_account=None,next_due=resume_at,expected_until=resume_at,wait_seconds=wait)
                        if stop.wait(min(wait,cfg['poll_interval_seconds'])):
                            break
                    else:
                        if regular:
                            next_poll=time.monotonic()+cfg['poll_interval_seconds']
                        if runtime:
                            runtime.update('waiting',active_account=None,expected_until=time.time()+cfg['poll_interval_seconds'])
                        print(f"[watch] Next check in {cfg['poll_interval_seconds']} seconds",flush=True)
                        if control:
                            while not stop.is_set() and not wake.is_set() and time.monotonic()<next_poll:
                                stop.wait(min(1,max(0,next_poll-time.monotonic())))
                        elif stop.wait(cfg["poll_interval_seconds"]):
                            break
                    try:
                        new_cfg=config(args.config)
                        if new_cfg["archive_dir"]!=initial_root:
                            raise ValueError("Restart the program to change archive_dir")
                        cfg=new_cfg
                        if control:
                            control.configured=tuple(cfg['usernames'])
                            control.story_buffer_seconds=cfg['story_notification_buffer_seconds']
                            archive.story_buffer_seconds=cfg['story_notification_buffer_seconds']
                    except (ValueError,OSError) as exc:
                        print(f"[config] {safe_error(exc)}; retaining previous settings",flush=True)
                return 0
            finally:
                if control:
                    control.close()
                archive.close()
                if runtime:
                    runtime.close()
    except InterruptedError:
        print("[stopped] Finished files remain archived; unfinished items are retried on the next check")
        return 0
    except (ValueError,OSError,RuntimeError,sqlite3.Error) as exc:
        print("[error] "+safe_error(exc))
        return 1
