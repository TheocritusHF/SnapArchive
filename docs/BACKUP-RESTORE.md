# Backup and restore verification

State-only backups are small; they **do not contain the downloaded media or separated JSON sidecars**. Preserve the entire data directory through your full/cloud backup as well. Private databases/configs/snapshots must never be committed to Git.

A state snapshot can still include usernames, source URLs, Discord identifiers and the copied configuration. SnapArchive creates new backup folders and files with private POSIX modes where supported. Existing permissions, Windows ACLs, copies made by other tools and access on a shared backup drive are the operator's responsibility. Do not share the snapshot or its manifest to troubleshoot an issue.

New snapshots use manifest format v2 and verify the copied configuration reference as well as the database. The completion manifest is written last. Legacy v1 snapshots remain readable; their configuration is explicitly reported as unverified. An older application may not understand v2 snapshots; keep the matching verification tools when rolling source back.

## Online state snapshot

The worker may stay running. This assumes the stock Docker mount (`data` on the host, `/app/data` in the container). From the project folder in PowerShell:

```powershell
$ErrorActionPreference = 'Stop'
$stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
$containerBackup = "/app/data/backups/state-$stamp"
docker compose exec -T snaparchive python -m snaparchive backup --output $containerBackup
if ($LASTEXITCODE -ne 0) { throw 'Snapshot failed.' }
docker compose exec -T snaparchive python -m snaparchive verify-backup $containerBackup
if ($LASTEXITCODE -ne 0) { throw 'Snapshot verification failed.' }
```

This is **state-only** verification: expect `restore_test: "passed"`, `mode: "state_only"`, `configuration_verified: true` for a v2 snapshot made by this command, and `media_files_checked: 0`. Copy the entire completed snapshot folder to your backup disk. To verify that copy, mount it read-only and run `verify-backup /restore` without `--media-root`:

```powershell
$backup = (Resolve-Path -LiteralPath (Read-Host 'Folder on backup drive containing manifest.json')).Path
docker compose run --rm --no-deps -v "${backup}:/restore:ro" snaparchive python -m snaparchive verify-backup /restore
if ($LASTEXITCODE -ne 0) { throw 'Copied state verification failed.' }
```

`tools/Verify-Backup.ps1` copies state and also samples files in the **existing** media tree. It does not copy media or prove that you have a second copy. Avoid copying a live `archive.sqlite3` file by itself; use the online SQLite backup above.

Existing scheduled backup scripts can continue using SQLite's online backup API. A full database snapshot includes additive worker and Discord tables. Test a fresh scheduled copy after an upgrade; no script is silently replaced by this repository.

## Rehearse a restore from an independent copy

1. Stop the SnapArchive worker and pause its optional Discord delivery client. Wait for any one-off writer to finish. Take a fresh snapshot from the stopped project using `docker compose run --rm --no-deps snaparchive python -m snaparchive backup --output /app/data/backups/restore-rehearsal` (choose a new destination name). Require a successful exit and a `manifest.json`.
2. While writers are still stopped, copy the whole snapshot folder to your backup disk. Also copy `data/media` and `data/metadata` into an independent `backup-data` folder on that disk. Keep the subfolder names, including retained originals within `media` and any legacy adjacent JSON. Keep the project source, private configuration, and any additional local data you need, such as quality review files, in the protected backup too. Do not copy unrelated WAL/SHM files into the snapshot. Resume the original worker after the matching copies are complete.
3. From a checkout built at the same version, run the following one-off verifier. Both paths must point to the **backup disk**, not the current archive. The second path must contain `media` for an archive which has downloaded files. Neither mount becomes a live archive.

```powershell
$backup = (Resolve-Path -LiteralPath (Read-Host 'Copied snapshot folder containing manifest.json')).Path
$copiedData = (Resolve-Path -LiteralPath (Read-Host 'Copied data folder containing media and metadata')).Path
if (-not (Test-Path -LiteralPath (Join-Path $backup 'manifest.json') -PathType Leaf) -or
    -not (Test-Path -LiteralPath (Join-Path $copiedData 'media') -PathType Container)) {
    throw 'Choose the copied snapshot and copied media folders on the backup disk.'
}
docker compose run --rm --no-deps -v "${backup}:/restore:ro" -v "${copiedData}:/restore-data:ro" snaparchive python -m snaparchive verify-backup /restore --media-root /restore-data --sample 0
if ($LASTEXITCODE -ne 0) { throw 'Copied snapshot verification failed.' }
```

Expect `restore_test: "passed"`, `mode: "state_and_media"`, `configuration_verified: true`, `invalid_files: []`, `writer_started: false`, and `notifications_sent: false`. `media_files_checked` should equal `completed_media_records + original_records` and should be nonzero if you expected files. `--sample 0` reads every referenced media file and retained original; it can take time. A passed empty archive checks no files.

**Check the copied metadata separately.** `verify-backup` checks media hashes and database metadata, not JSON sidecars on disk. Use your backup tool's file verification or compare a SHA-256 inventory keyed by relative path for the source and copied `metadata` trees, including missing and extra paths. Do this while the source is stable or compare against a manifest captured when you made the copy. Include legacy adjacent JSON in that check if present. A missing `metadata` folder is only expected if the source had none.

For your earlier scheduled backups containing only archive.sqlite3 (no new manifest), use `inspect` against an isolated copied data directory/config rather than `verify-backup`. Do not invent a manifest to make an old backup pass.

## Actual restore

Verification never starts a live restore. Keep the verified backup untouched and prepare another working copy before changing production:

1. Use the matching source release in a new project with a unique Compose name. Copy `config.reference.json` from the verified snapshot to that checkout as `config.json`. For stock Docker, keep `archive_dir` set to `./data`. Do not copy the production `.env`, bridge token, webhook, or Compose override into the restore test.
2. Create `data` under the new checkout. Copy the snapshot database into it as `data/archive.sqlite3`, next to the backed-up `data/media` and `data/metadata` trees. Preserve that database's delivery tables. Do not mix in WAL/SHM files from a live installation. Check the resolved mounts and build the matching image.
3. In that isolated project, run `docker compose run --rm --no-deps snaparchive python -m snaparchive audit` and check the file counts/integrity output. This is read-only. Do not run `watch` or `once` just to verify a restore.
4. Only when you intend to cut over, stop the original worker and pause its Discord delivery client. Preserve the current source, mounts and configuration. Verify that production Compose now uses the restored directory, then start exactly one worker. Reconnect delivery only after reviewing pending alerts and buffered stories; a snapshot taken before a delivery can replay it. See [upgrades and rollback](UPGRADING.md).

For new snapshots from 0.6.2 and later, expect `backup_format: "snaparchive-state-backup-v2"`. `configuration_verified: true` means the copied reference config matched its manifest. Legacy or no-config snapshots can pass state verification with `configuration_verified: false`; that is not a full deployment restore. Missing or malformed manifest structure fails explicitly.
