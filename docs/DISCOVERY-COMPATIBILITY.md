# Public-page discovery compatibility repair

Snapchat public profiles can now use App Router/Flight data instead of the legacy __NEXT_DATA__ block. The old reader fails explicitly on these pages. This repair reads bounded public JSON model/text rows and references without running JavaScript. It selects the verified creator's Story and Spotlight panels and retains the legacy format as well.

The change was reproduced on public profile pages on 2026-11-18. Three bounded profile probes subsequently succeeded, including current Stories, Saved Stories and Spotlight; one temporary current-Story photo passed signature and ffprobe validation. No real archive or Discord notifications were used in those probes. Synthetic fixtures cover creator isolation, reference/framing limits, incomplete/invalid responses, stable identity and existing completed-item retention. The installer was rehearsed against actual reviewed 0.6.0 and 0.6.2 source baselines with exact rollback. The operator later confirmed the repaired reader in their Windows Docker deployment; see the [acceptance record](ACCEPTANCE.md).

## Targeted existing-installation repair

Use tools/install_app_router_compat.py from this reviewed fix checkout, passing --project with the existing production directory. Dry run is the default. It accepts known 0.6.0--0.6.2 extract.py/archive.py hashes, validates the payload offline, creates a verified source rollback folder before apply and refuses to change unexpected sources. Apply and rollback require a stopped SnapArchive service. Existing config, state, media, Discord bridge and application version label are not replaced. The compatibility reader reports version **2026-11-18.1** independently of the base application version.

1. Clone this fix into a new review folder using the authenticated GitHub CLI. Do not clone over production.
2. Run the installer without --apply and confirm dry_run_passed. If it stops on a version/hash mismatch, share that output and the installed doctor result; do not remove the guard.
3. Run the existing automatic backup script while the services are still running. Require a successful exit.
4. Stop only the production snaparchive service.
5. Rerun the installer with --apply. Save its rollback_backup path. It creates a backup of the three affected code files, separate from the existing full/state backup.
6. Rebuild only snaparchive, verify the compatibility reader inside a one-off image/container, then start that service with docker compose up -d --no-build --no-deps snaparchive.
7. Allow recovery to finish and check discovery/container logs and /snapchat status. A reader-only repair leaves the base doctor version unchanged; this does not mean the reader failed to install.

An example sequence after obtaining the fix checkout:

```powershell
$ErrorActionPreference = 'Stop'
$snap = Join-Path $env:USERPROFILE 'Downloads\SnapArchive-test-v0.1.0\SnapArchive-test'
$fix = Join-Path $env:USERPROFILE 'CreatorArchive\Source\SnapArchive-Discovery-Fix-20261118'
$installer = Join-Path $fix 'tools\install_app_router_compat.py'
py -3.14 $installer --project $snap
if ($LASTEXITCODE -ne 0) { throw 'Compatibility check stopped; share the output.' }
powershell.exe -NoProfile -NonInteractive -ExecutionPolicy Bypass -File (Join-Path $env:USERPROFILE 'CreatorArchive\BackupTools\CreatorArchive-small-backup.ps1')
if ($LASTEXITCODE -ne 0) { throw 'Backup failed; stop here.' }
Set-Location $snap
docker compose stop snaparchive
if ($LASTEXITCODE -ne 0) { throw 'Could not stop SnapArchive.' }
py -3.14 $installer --project $snap --apply
if ($LASTEXITCODE -ne 0) { throw 'Repair stopped; share the output before continuing.' }
docker compose build snaparchive
if ($LASTEXITCODE -ne 0) { throw 'Build failed; keep SnapArchive stopped and inspect the error.' }
docker compose run --rm --no-deps snaparchive python -c "from snaparchive.app_router import COMPAT_VERSION; print('Reader compatibility:', COMPAT_VERSION)"
if ($LASTEXITCODE -ne 0) { throw 'Reader module is missing from the container.' }
docker compose up -d --no-build --no-deps snaparchive
if ($LASTEXITCODE -ne 0) { throw 'SnapArchive start failed.' }
docker compose logs --since 5m --tail 30 snaparchive
```

If rollback is needed, stop snaparchive, run the same installer with --project PATH --rollback BACKUP_FOLDER, rebuild snaparchive and start that service. Rollback verifies current installed/backup hashes before restoring only code; it refuses to overwrite later source edits. No source rollback restores or rewinds archive state.

## Expected behavior and limitations

- Existing media keys use legacy CDN-path identity; UI UUIDs do not become new IDs. Previously completed matching items retain their files, timestamps, overlay evidence and richer metadata.
- The UI no longer supplies individual Story publication times. Newly discovered items without prior metadata are undated. The repair does not fabricate times from a collection's date or from display duration.
- More Saved Story collections may be exposed than before, causing a backfill. Those items continue through daily summaries, not immediate Story attachment batches. Actual current Stories retain the 10-attachment/three-hour policy.
- A public snapshot, absent cursors or extra collections do not prove complete history. Listed Spotlight entries without playback remain explicitly unavailable.
- Login/challenge/age-gated pages, unexpected owner data and malformed/incomplete streams remain failures. Individual Spotlight pages without the supported owner/profile panels still need separate support; this repair targets the public-profile discovery outage.
