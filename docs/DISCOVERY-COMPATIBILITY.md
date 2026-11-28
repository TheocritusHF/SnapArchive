# Public-page discovery compatibility repair

This is the historical reader-only repair for reviewed older builds. New installs should use the [published prerelease](https://github.com/TheocritusHF/SnapArchive/releases/tag/v0.6.4). For a full update, start with [storage, upgrades and rollback](UPGRADING.md). Do not apply this repair to v0.6.4.

Snapchat public profiles can now use App Router/Flight data instead of the legacy __NEXT_DATA__ block. The old reader fails explicitly on these pages. This repair reads bounded public JSON model/text rows and references without running JavaScript. It selects the verified creator's Story and Spotlight panels and retains the legacy format as well.

The change was reproduced on public profile pages on 2026-11-18. Three bounded profile probes subsequently succeeded, including current Stories, Saved Stories and Spotlight; one temporary current-Story photo passed signature and ffprobe validation. No real archive or Discord notifications were used in those probes. Synthetic fixtures cover creator isolation, reference/framing limits, incomplete/invalid responses, stable identity and existing completed-item retention. The installer was rehearsed against actual reviewed 0.6.0 and 0.6.2 source baselines with exact rollback. The operator later confirmed the repaired reader in their Windows Docker deployment; see the [acceptance record](ACCEPTANCE.md).

## Targeted existing-installation repair

Use tools/install_app_router_compat.py from this reviewed fix checkout, passing --project with the existing production directory. Dry run is the default. It accepts known 0.6.0--0.6.2 extract.py/archive.py hashes, validates the payload offline, creates a verified source rollback folder before apply and refuses to change unexpected sources. Apply and rollback require a stopped SnapArchive service. Existing config, state, media, Discord bridge and application version label are not replaced. The compatibility reader reports version **2026-11-18.1** independently of the base application version.

1. Get the reviewed source containing this installer in a new review folder. Do not clone or extract over production.
2. Run the installer without `--apply` and confirm `dry_run_passed`. If it stops on a version/hash mismatch, preserve the guard. For a public report, describe the failure without paths, handles or raw output and use `support-report` if the installed version provides it.
3. Make and verify a backup of state, configuration, media and metadata using your deployment's existing backup procedure. Do not copy a live SQLite file by itself. For current backup guidance see [Backup and restore](BACKUP-RESTORE.md).
4. Stop only the production snaparchive service.
5. Rerun the installer with --apply. Save its rollback_backup path. It creates a backup of the three affected code files, separate from the existing full/state backup.
6. Rebuild only snaparchive, verify the compatibility reader inside a one-off image/container, then start that service with docker compose up -d --no-build --no-deps snaparchive.
7. Allow recovery to finish and check discovery/container logs and /snapchat status. A reader-only repair leaves the base doctor version unchanged; this does not mean the reader failed to install.

An example sequence after obtaining the fix checkout. Make the verified backup described above **before** continuing from the dry run to the stop and apply steps.

```powershell
$ErrorActionPreference = 'Stop'
$snap = (Resolve-Path -LiteralPath (Read-Host 'Installed SnapArchive project folder')).Path
$fix = (Resolve-Path -LiteralPath (Read-Host 'Separate reviewed repair checkout')).Path
$installer = Join-Path $fix 'tools\install_app_router_compat.py'
py -3.12 $installer --project $snap
if ($LASTEXITCODE -ne 0) { throw 'Compatibility check stopped. Review the local output.' }
```

Continue only once the backup is verified and you have confirmed the correct Compose project. If you normally run with `-p`, `-f` or `--env-file`, use those same options here.

```powershell
Set-Location $snap
docker compose stop snaparchive
if ($LASTEXITCODE -ne 0) { throw 'Could not stop SnapArchive.' }
py -3.12 $installer --project $snap --apply
if ($LASTEXITCODE -ne 0) { throw 'Repair stopped. Review the local output before continuing.' }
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
