# SnapArchive

Local archiving for logged-out public Snapchat Stories, Saved Stories and Spotlight. Python, SQLite and Docker; Discord is optional. **[v0.6.4 is the published source prerelease](https://github.com/TheocritusHF/SnapArchive/releases/tag/v0.6.4).** No claim of complete historical coverage or original-upload quality is made. Use only where you have permission for the automated access and the content.

## Features

- One writer, persistent account schedules and work queues, fair turns across accounts, and priority for actual Stories.
- Atomic downloads, stable media identities, retained photo originals and exact-hash manual quality approval.
- Separate `data/media` and mirrored `data/metadata` trees.
- Read-only audits, online SQLite state snapshots, isolated backup verification and runtime health/progress.
- Optional private Discord bridge: ten Story attachments or three hours; quiet daily summaries for saved content and upgrades.

## New installation: Windows + Docker Desktop

Install and start Docker Desktop. From the [v0.6.4 release](https://github.com/TheocritusHF/SnapArchive/releases/tag/v0.6.4), download the custom **`SnapArchive-0.6.4.zip`** and **`SnapArchive-0.6.4.sha256`** to Downloads. Use the named ZIP, not GitHub's automatically generated “Source code (zip)” attachment. Use a new folder, separate from existing projects and archives.

In PowerShell, verify the download and enter the extracted folder:

```powershell
$downloads = Join-Path $env:USERPROFILE 'Downloads'
$zip = Join-Path $downloads 'SnapArchive-0.6.4.zip'
$checksum = Join-Path $downloads 'SnapArchive-0.6.4.sha256'
$entry = (Get-Content -LiteralPath $checksum -Raw -ErrorAction Stop).Trim() -split '\s+'
if ($entry.Count -ne 2 -or $entry[0] -notmatch '^[a-f0-9]{64}$' -or
    $entry[1] -ne (Split-Path -Leaf $zip)) { throw 'Unexpected checksum file.' }
$hash = (Get-FileHash -LiteralPath $zip -Algorithm SHA256 -ErrorAction Stop).Hash
if ($hash -ne $entry[0]) { throw 'ZIP checksum mismatch. Download both files again.' }
$folder = Join-Path $downloads ('SnapArchive-install-' + [guid]::NewGuid().ToString('N').Substring(0,8))
Expand-Archive -LiteralPath $zip -DestinationPath $folder -ErrorAction Stop
Set-Location -LiteralPath (Join-Path $folder 'SnapArchive-0.6.4') -ErrorAction Stop
```

If you prefer Git, use `git clone --branch v0.6.4 https://github.com/TheocritusHF/SnapArchive.git snaparchive-v064` in a folder of your choice, then `Set-Location .\snaparchive-v064`.

From the folder containing `compose.yaml` and `config.example.json`, prepare a unique Compose project and local configuration:

```powershell
$ErrorActionPreference = 'Stop'
if (-not (Test-Path -LiteralPath '.\compose.yaml' -PathType Leaf) -or
    -not (Test-Path -LiteralPath '.\config.example.json' -PathType Leaf)) {
    throw 'Open PowerShell in the extracted SnapArchive source folder first.'
}
if ($env:COMPOSE_PROJECT_NAME) { throw 'Use a fresh shell without an existing COMPOSE_PROJECT_NAME.' }
docker compose version
if ($LASTEXITCODE -ne 0) { throw 'Install or repair Docker Desktop with Compose v2.' }
if (-not (Test-Path -LiteralPath '.\.env')) {
    $project = 'snaparchive-' + [guid]::NewGuid().ToString('N').Substring(0, 12)
    "COMPOSE_PROJECT_NAME=$project" | Set-Content -LiteralPath '.\.env' -Encoding ascii
}
if (-not (Test-Path -LiteralPath '.\config.json')) {
    Copy-Item -LiteralPath '.\config.example.json' -Destination '.\config.json'
}
notepad .\config.json
```

If you supplied your own `.env`, give it a unique `COMPOSE_PROJECT_NAME`. Keep that name for later commands in this project. Set `"usernames": ["example_creator"]` in `config.json`, replacing the placeholder with **one** public account you are authorized to archive and that has downloadable media. Keep `"archive_dir": "./data"` for stock Docker. The default photo-upgrade budget is zero. Save the JSON, close the editor, and run a bounded test:

```powershell
docker compose config --quiet
if ($LASTEXITCODE -ne 0) { throw 'Compose configuration failed.' }
docker compose build
if ($LASTEXITCODE -ne 0) { throw 'Build failed.' }
docker compose run --rm --no-deps snaparchive python -m snaparchive doctor
if ($LASTEXITCODE -ne 0) { throw 'Doctor failed.' }
docker compose run --rm --no-deps snaparchive python -m snaparchive once --limit 3
if ($LASTEXITCODE -ne 0) { throw 'Download check failed; inspect its output.' }
docker compose run --rm --no-deps snaparchive python -m snaparchive audit
if ($LASTEXITCODE -ne 0) { throw 'Audit found a problem.' }
```

Check the output before starting the worker:

- `doctor`: version `0.6.4`, intended username, `/app/data`, and `ffmpeg` plus `ffprobe` both `true`. This is a local check, not a test of Snapchat connectivity.
- `once`: discovery succeeded, at least one new file saved, and zero failures. `--limit 3` limits *attempted downloads per account*, not discovery. `partial` is expected when there are deferred items or limits on historical coverage.
- `audit`: `sqlite_integrity: "ok"`, at least one file checked, and empty invalid-media and invalid-original lists. Zero files checked can pass but does not test a download. If the profile is empty, use `probe` to confirm what is exposed or test with a different authorized account.

Open `data/media` to inspect the files. When ready for ongoing downloads, start the worker. The test's three-item limit **does not** apply to `watch`; it can backfill the visible archive for your configured accounts.

```powershell
docker compose up -d snaparchive
if ($LASTEXITCODE -ne 0) { throw 'Worker start failed.' }
```

With `restart: unless-stopped`, Docker can start the existing container again when it starts. To do that after signing into Windows, enable Docker Desktop's sign-in startup. It cannot run while the PC is asleep or off. Linux/macOS Compose and native Python setup are in [the setup guide](docs/SETUP.md).

**Existing installations:** follow the [upgrade and rollback guide](docs/UPGRADING.md). Do not extract the ZIP over your current install. The [legacy reader repair](docs/DISCOVERY-COMPATIBILITY.md) applies only to specific older builds with matching source hashes.

## Native package

From a separate checkout with Python 3.12 and FFmpeg installed, `python -m pip install .` installs the `snaparchive` CLI. Run `snaparchive --version` to check it. The distribution name is a working name; no PyPI publication or namespace ownership is claimed.

## Operation

```powershell
docker compose exec -T snaparchive python -m snaparchive health
docker compose exec -T snaparchive python -m snaparchive status
docker compose logs --since 10m --tail 30 snaparchive
```

`health` checks the worker, not individual accounts. `starting`/`recovery` can take time when retained originals are verified; a fresh heartbeat plus increasing progress is different from a stall. `waiting` can be healthy while a profile's discovery is failing. Use `status` for account results and queued work. Successful discovery does not mean complete historical coverage. See [troubleshooting](docs/CONFIGURATION.md#troubleshooting).

Configuration reloads between work units. The default discovery interval is 900 seconds. A transfer, FFmpeg operation or server backoff already in progress is not preempted. Do not run a second writer on the same data directory.

To share a version and health summary without watched handles, paths, settings, or raw error strings, run `docker compose exec -T snaparchive python -m snaparchive support-report`. Use `doctor`, `status` and logs locally; their output may contain private details.

## Documentation

- [Configuration and CLI](docs/CONFIGURATION.md)
- [Backups, verification and recovery](docs/BACKUP-RESTORE.md)
- [Storage relocation, upgrades and rollback](docs/UPGRADING.md)
- [Optional Discord integration](integrations/discord/README.md)
- [Private API contract](docs/API.md)
- [Architecture and transport boundaries](docs/ARCHITECTURE.md)
- [Known limitations](docs/LIMITATIONS.md)
- [2026-11-08 source audit](docs/AUDIT-2026-11-08.md)
- [Roadmap](ROADMAP.md), [changes](CHANGELOG.md), [release procedure](docs/RELEASING.md)
- [Contributing and tests](CONTRIBUTING.md), [security](SECURITY.md)

## License

SnapArchive's code and documentation are available under the [MIT License](LICENSE). Third-party software retains its own terms; see [THIRD-PARTY.md](THIRD-PARTY.md).

SnapArchive is independent of Snap Inc. It does not log in or access private accounts. Public availability and this software license do not grant permission to automate access or copy content. Review [Snap's Terms of Service](https://www.snap.com/terms) and use the tool only where you have authorization for both the automated access and the content.
