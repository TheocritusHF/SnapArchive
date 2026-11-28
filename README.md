# SnapArchive

Local archiving for logged-out public Snapchat Stories, Saved Stories and Spotlight. Python, SQLite and Docker; Discord is optional. **0.6.4 is a candidate prerelease.** No claim of complete historical coverage or original-upload quality is made.

## Features

- One writer, persistent account schedules and work queues, fair turns across accounts, and priority for actual Stories.
- Atomic downloads, stable media identities, retained photo originals and exact-hash manual quality approval.
- Separate `data/media` and mirrored `data/metadata` trees.
- Read-only audits, online SQLite state snapshots, isolated backup verification and runtime health/progress.
- Optional private Discord bridge: ten Story attachments or three hours; quiet daily summaries for saved content and upgrades.

Existing installations affected by public-page discovery failures can use the [targeted reader repair](docs/DISCOVERY-COMPATIBILITY.md).

## New installation: Windows + Docker Desktop

Use a **new folder and a unique Compose project name**, separate from any production project or data directory. Install Docker Desktop and start it. Open PowerShell in the new checkout:

```powershell
$ErrorActionPreference = 'Stop'
if (-not (Test-Path -LiteralPath '.\.env')) {
    $project = 'snaparchive-' + [guid]::NewGuid().ToString('N').Substring(0, 12)
    "COMPOSE_PROJECT_NAME=$project" | Set-Content -LiteralPath '.\.env' -Encoding ascii
}
if (-not (Test-Path -LiteralPath '.\config.json')) {
    Copy-Item -LiteralPath '.\config.example.json' -Destination '.\config.json'
}
notepad .\config.json
```

If you supplied your own `.env`, give it a unique `COMPOSE_PROJECT_NAME` before starting this new install. Keep that name for later commands in the same project. A shell-level `COMPOSE_PROJECT_NAME` or an explicit `-p` takes precedence. Add public usernames to the `usernames` array, for example `["example_creator"]`. The default photo-upgrade budget is zero. Save the file, then:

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
docker compose up -d
if ($LASTEXITCODE -ne 0) { throw 'Worker start failed.' }
```

Open `data/media` to inspect the saved files. `restart: unless-stopped` restarts an existing container when Docker starts; also enable Docker Desktop's sign-in startup. It cannot run while the PC is asleep/off. Linux/macOS use the same Compose commands with their shell's exit-code checks. Native Python setup is in [docs/SETUP.md](docs/SETUP.md).

**Existing installations:** do not copy this repository over a working archive. Inspect the installed version and source hashes before planning an update. Keep existing configuration, data, Compose overrides, subscriptions and tokens. If an older stock installation used the fixed project name `snaparchive`, preserve that name explicitly in its own `.env` or with `-p snaparchive` when deliberately upgrading that deployment. Do not use that name for your test copy.

## Native package

From a separate checkout with Python 3.12 and FFmpeg installed, `python -m pip install .` installs the `snaparchive` CLI. Run `snaparchive --version` to check it. The distribution name is a working name; no PyPI publication or namespace ownership is claimed.

## Operation

```powershell
docker compose exec -T snaparchive python -m snaparchive health
docker compose exec -T snaparchive python -m snaparchive status
docker compose logs --since 10m --tail 30 snaparchive
```

`starting`/`recovery` can take time when retained originals are verified. A fresh heartbeat plus increasing progress is different from a stalled worker. `waiting` can be healthy. Successful discovery does not mean complete historical coverage.

Configuration reloads between work units. The default discovery interval is 900 seconds. A transfer, FFmpeg operation or server backoff already in progress is not preempted. Do not run a second writer on the same data directory.

To share a version and health summary without watched handles, paths, settings, or raw error strings, run `docker compose exec -T snaparchive python -m snaparchive support-report`. Use `doctor`, `status` and logs locally; their output may contain private details.

## Documentation

- [Configuration and CLI](docs/CONFIGURATION.md)
- [Backups, verification and recovery](docs/BACKUP-RESTORE.md)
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
