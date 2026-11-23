# Backup and restore verification

State-only backups are small; they **do not contain the downloaded media or separated JSON sidecars**. Preserve the entire data directory through your full/cloud backup as well. Private databases/configs/snapshots must never be committed to Git.

A state snapshot can still include usernames, source URLs, Discord identifiers and the copied configuration. SnapArchive creates new backup folders and files with private POSIX modes where supported. Existing permissions, Windows ACLs, copies made by other tools and access on a shared backup drive are the operator's responsibility. Do not share the snapshot or its manifest to troubleshoot an issue.

New snapshots use manifest format v2 and verify the copied configuration reference as well as the database. The completion manifest is written last. Legacy v1 snapshots remain readable; their configuration is explicitly reported as unverified. An older application may not understand v2 snapshots; keep the matching verification tools when rolling source back.

## Online state snapshot

The worker may stay running. From the project folder in PowerShell:

```powershell
$ErrorActionPreference = 'Stop'
$stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
$containerBackup = "/app/data/backups/state-$stamp"
docker compose exec -T snaparchive python -m snaparchive backup --output $containerBackup
if ($LASTEXITCODE -ne 0) { throw 'Snapshot failed.' }
docker compose exec -T snaparchive python -m snaparchive verify-backup $containerBackup --media-root /app/data --sample 5
if ($LASTEXITCODE -ne 0) { throw 'Snapshot verification failed.' }
```

This checks SQLite integrity, required structure, references and sampled bytes against the existing media tree. It does not prove that a second backup of the media exists. Use `--sample 0` for all referenced media/originals; this can take a long time. Copy the completed snapshot folder to your backup disk and verify that copied folder too, not only the local source.

Existing scheduled backup scripts can continue using SQLite's online backup API. A full database snapshot includes additive worker and Discord tables. Test a fresh scheduled copy after an upgrade; no script is silently replaced by this repository.

## Isolated verification of a copied snapshot

Use the same built image but mount the chosen snapshot read-only at `/restore` and source media read-only at `/app/data`. Never start watch/once over the restored data. Example (replace the backup folder):

```powershell
$backup = 'D:\Backups\SnapArchive\state-YYYYMMDD-HHMMSS'
$mediaRoot = Join-Path (Get-Location) 'data'
docker compose run --rm --no-deps -v "${backup}:/restore:ro" -v "${mediaRoot}:/app/data:ro" snaparchive python -m snaparchive verify-backup /restore --media-root /app/data --sample 5
if ($LASTEXITCODE -ne 0) { throw 'Copied snapshot verification failed.' }
```

For your earlier scheduled backups containing only archive.sqlite3 (no new manifest), use `inspect` against an isolated copied data directory/config rather than `verify-backup`. Do not invent a manifest to make an old backup pass.

## Actual restore

Verification is not an automatic production restore. Stop the worker and Discord delivery client, preserve the current data/config/source, and prepare the restore in a separate folder. Restore a matching database, media, metadata and private configuration; preserve delivery state to avoid duplicate alerts. Avoid mixing a restored database with unrelated live WAL/SHM files. Inspect hashes and version compatibility before deliberately switching Compose to the restored folder. Keep the prior installation available for rollback. A source-only rollback does not roll back archive state.

When checking a snapshot produced by 0.6.2, expect `backup_format: snaparchive-state-backup-v2`. `configuration_verified: true` means the copied reference config matched its manifest. Legacy/no-config snapshots can pass state verification with configuration_verified false; that is not a full deployment restore. Missing or malformed manifest structure fails explicitly.
