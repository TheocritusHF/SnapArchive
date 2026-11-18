# SnapArchive

Local archiving for logged-out public Snapchat Stories, Saved Stories and Spotlight. Python, SQLite and Docker; Discord is optional. **0.6.3 is a candidate release.** No claim of complete historical coverage or original-upload quality is made.

## Features

- One writer, persistent account schedules and work queues, fair turns across accounts, and priority for actual Stories.
- Atomic downloads, stable media identities, retained photo originals and exact-hash manual quality approval.
- Separate `data/media` and mirrored `data/metadata` trees.
- Read-only audits, online SQLite state snapshots, isolated backup verification and runtime health/progress.
- Optional private Discord bridge: ten Story attachments or three hours; quiet daily summaries for saved content and upgrades.

Existing installations affected by public-page discovery failures can use the [targeted reader repair](docs/DISCOVERY-COMPATIBILITY.md).

## New installation: Windows + Docker Desktop

Use a **new folder**, not a production project or its data directory. Install Docker Desktop and start it. Open PowerShell in this repository:

```powershell
$ErrorActionPreference = 'Stop'
if (-not (Test-Path -LiteralPath '.\config.json')) {
    Copy-Item -LiteralPath '.\config.example.json' -Destination '.\config.json'
}
notepad .\config.json
```

Add public usernames to the `usernames` array, for example `["example_creator"]`. This example is illustrative; choose your own account. The default photo-upgrade budget is zero. Save the file, then:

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

**Existing installations:** do not copy this repository over a working archive. Inspect the installed version and source hashes before planning an update. This preparation bundle is a source checkout, not a production installer. Keep existing configuration, data, Compose overrides, subscriptions and tokens.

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

## License status

A project license has **not yet been selected** by the owner. This private preparation package does not grant an open-source license. Do not describe it as an open-source release or publish release artifacts until `docs/LICENSE-DECISION.md` is resolved. Third-party software retains its own terms; see [THIRD-PARTY.md](THIRD-PARTY.md).

SnapArchive is independent of Snap Inc. Use the archive only for content you are entitled to save. It does not log in or access private accounts.
