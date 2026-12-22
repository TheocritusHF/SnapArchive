# Storage, upgrades and rollback

Use this guide for a **standalone Docker Compose installation** moving to a [reviewed release](https://github.com/TheocritusHF/SnapArchive/releases). Test against a copy first. A custom Discord/TikTok integration, modified schema, older install layout, or unknown source needs a separate review of its actual Compose files, mounts and bridge. The [legacy reader repair](DISCOVERY-COMPATIBILITY.md) is a different, narrower operation.

## Find the running project and archive

From the old project folder, using the same Compose options that started it, inspect the local output. The example below assumes one stock `compose.yaml` and any automatically loaded override. If you normally pass `-p`, `-f` or `--env-file`, keep using those options for the old project. Do not post the full Compose output because it may contain secrets.

```powershell
$raw = docker compose config --format json
if ($LASTEXITCODE -ne 0) { throw 'Could not resolve the live Compose setup.' }
$current = $raw | ConvertFrom-Json
$project = $current.name
"Resolved image: $($current.services.snaparchive.image)"
$current.services.snaparchive.volumes | Select-Object type,source,target,read_only
"Compose project: $project"
docker compose ps -a snaparchive
docker compose exec -T snaparchive python -m snaparchive doctor
```

Record the actual project name, service, application version, host source for `/app/data`, and host config mounted at `/app/config.json`. Use [Inspect-Installed.ps1](../tools/Inspect-Installed.ps1) locally if you need to distinguish customized builds. Keep the old source, `.env`, overrides and tokens protected. Save and verify a state snapshot plus a matching media/metadata copy as described in [Backup and restore](BACKUP-RESTORE.md).

If your project is using a temporary access-test image, include the same override files when inspecting it. Keep the test image and override for rollback. For the replacement, resolve the proposed Compose configuration before starting; verify the image and the two config/data mounts. A host mount at `/app/snaparchive` (or a parent such as `/app`) can hide the new image's code. Do not carry it into an image-based upgrade. Confirm the running version with `doctor` after starting. To see the new Discord status wording, update the separately installed SnapArchive bridge as well. The worker and bridge can be updated independently; no slash command or routing change is required.

## Move the host data directory without changing the container path

For stock Docker, `"archive_dir": "./data"` resolves to `/app/data` inside the container. A Windows drive path in the JSON does not mount that drive. An unmounted internal path can put data in a container layer that disappears when it is replaced.

Stop all writers (and pause any optional delivery adapter) before copying the archive. Keep the old folder and data intact. In the destination project, use a local `compose.override.yaml` beside `compose.yaml`. If one exists, merge this change into it instead of replacing it. Example for Windows; replace the `source` with your existing, verified directory on the host:

```yaml
services:
  snaparchive:
    volumes:
      - type: bind
        source: 'D:/Archives/SnapArchive/data'
        target: /app/data
        bind:
          create_host_path: false
```

On Linux/macOS use the absolute host path, such as `/srv/snaparchive/data`. Compose replaces the original volume entry with the same target; keep `/app/config.json` mounted read-only. Require the destination to exist so a typo cannot create an empty archive. Inspect the resolved mounts using the preceding command before starting. With a non-root container, verify the selected UID/GID can read the configuration and write to the new data directory.

## Rehearse, then switch a stock installation

1. **Rehearsal:** extract the verified release into a new folder. Give it a unique test Compose project name. Prepare an independent working copy of the snapshot, media and metadata as in [Actual restore](BACKUP-RESTORE.md#actual-restore). Use the candidate image to run `doctor` and `audit` against that copy; verify the app version, database integrity and expected file counts. Avoid starting live subscriptions or notification delivery as part of the rehearsal.
2. **Cutover preparation:** use a second fresh checkout of the release for production, with its own `config.json` copied privately from the current install. Preserve its categories/settings and use `/app/data` as above. Set the production mount in a local override to the verified host data root. For an upgrade without relocation, that is the **same host data folder** the old project used. Keep the original project files intact. If a fixed image rollback matters, record and retain the old image by ID/tag before building the replacement.
3. **Stop the old worker:** from the old folder and with its original Compose flags, run `docker compose stop snaparchive`. Check the exit code and `docker compose ps -a snaparchive`. Also stop any one-off writer or separate instance using that data. Pause a customized bridge and qualify it separately.
4. **Build and verify the replacement:** from the new production checkout, set `$project` to the recorded production Compose name, then run the block below. It uses `-p` so shell or `.env` values cannot silently change the project. Compare both printed host mount sources to your plan. Require the `doctor` version and the archive audit counts to match your expectations. These commands do not start the persistent writer.

```powershell
if (-not $project) { throw 'Set $project to the recorded production Compose name.' }
docker compose -p $project config --quiet
if ($LASTEXITCODE -ne 0) { throw 'Invalid replacement Compose configuration.' }
$raw = docker compose -p $project config --format json
if ($LASTEXITCODE -ne 0) { throw 'Could not resolve replacement mounts.' }
($raw | ConvertFrom-Json).services.snaparchive.volumes | Select-Object type,source,target,read_only
# Confirm the mount sources above before continuing with the build and audit.
```

```powershell
docker compose -p $project build snaparchive
if ($LASTEXITCODE -ne 0) { throw 'Replacement image build failed.' }
docker compose -p $project run --rm --no-deps snaparchive python -m snaparchive doctor
if ($LASTEXITCODE -ne 0) { throw 'Replacement doctor failed.' }
docker compose -p $project run --rm --no-deps snaparchive python -m snaparchive audit
if ($LASTEXITCODE -ne 0) { throw 'Replacement audit failed. Keep the writer stopped.' }
```

5. **Start and monitor:** only after those checks, from the replacement folder run `docker compose -p $project up -d --no-build --no-deps snaparchive`. Check `docker compose -p $project ps`, then `docker compose -p $project exec -T snaparchive python -m snaparchive health` and `status`. Recovery can take time. Confirm the expected archive counts, then wait for successful account discovery. Resume a compatible adapter only after reviewing its connections and pending alerts. Update backup/scheduled task paths if the checkout or mount moved, and verify a fresh scheduled copy.

## Roll back

If verification fails before starting the replacement, leave it stopped. If it has already started, stop it from the replacement folder with the **same** `-p` name and pause delivery. Preserve the current state before another change. Return to the old source and old config/overrides; validate its mount with the same project name. Rebuild from the old sources or select its previously retained image, then start only the old service and check `doctor`, `health`, and `status`. Avoid `down -v`, deleting the database, or pruning the retained image.

A source rollback does not rewind downloads, SQLite, or notification state. If the old code cannot read the current state, first rehearse a matching backup restore; do not overwrite the current live directory or combine two database timelines. A restored snapshot can contain work and alerts that already ran after its creation.
