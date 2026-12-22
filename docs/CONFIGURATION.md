# Configuration and commands

Copy `config.example.json` to ignored `config.json`. Unknown keys are rejected.

| Setting | Default | Meaning |
|---|---|---|
| usernames | [] | Public handles; duplicates normalized |
| categories | Stories, SavedStories, Spotlight | Categories to discover |
| archive_dir | ./data | Relative to config file, or an absolute path **in the running OS/container** |
| poll_interval_seconds | 900 | Per-account discovery interval; 60–2592000 |
| request_delay_seconds | [2,5] | Random request spacing: `[minimum, maximum]`, each 0–300 seconds |
| retries | 4 | Direct HTTP attempt budget; 1–10 |
| timeout_seconds | 30 | Socket timeout; 5–300 |
| photo_upgrades_per_check | 0 | Saved-photo candidate budget per discovery, 0–25; zero pauses automatic upgrades |
| story_notification_buffer_seconds | 10800 | Native Discord Story hold from the first download, 0–86400; zero disables the timed hold |

Keep `archive_dir` as `./data` in the stock Docker project: `config.json` is mounted at `/app/config.json` and only `/app/data` is persisted by the stock service. To use a different disk, change the **host bind mount** using the [storage guide](UPGRADING.md#move-the-host-data-directory-without-changing-the-container-path). A native install can use a host path directly. Compose reads its project `.env`; native Python uses the process environment and does not read a Compose `.env` file.

The worker combines config usernames with Discord subscriptions. Removing a Discord subscription does not remove a config username. CLI/config category policy applies globally; a per-account pause/scope interface is future work. A zero upgrade budget holds queued upgrades; other changes take effect at subsequent discovery. Timer changes preserve original download times.

The global `--config` option goes **before** the command. Use paths visible to the process:

```text
python -m snaparchive --config /path/to/config.json doctor
docker compose exec -T snaparchive python -m snaparchive --config /app/config.json status
docker compose run --rm --no-deps snaparchive python -m snaparchive --config /app/config.json audit
```

`exec` runs a command in the running container. `run` creates a one-off container; specify the command so you do not start a second `watch` accidentally. Read-only commands such as `audit` can run without a worker. Run offline writer operations only after stopping every writer that shares the same archive. An audit of a changing archive is not a consistent backup rehearsal.

| Command | Effect |
|---|---|
| doctor | Config/version/dependency presence; no downloads; does not prove connectivity |
| probe USER | Public discovery without archive writes |
| once --limit N | One pass over `usernames` in the config; no positional username. At most N download attempts per account, excluding skips, discovery and separately enabled photo upgrades; stop the worker first |
| watch | Persistent fair worker |
| status / health | Archive/queue summary / cheap heartbeat and readiness |
| inspect | Read-only SQLite integrity and metadata |
| inspect --files / --deep | Add file hashes / full FFmpeg decoding |
| audit | Read-only file/hash audit |
| audit --repair | Explicit recovery/flagging; stop writer first |
| backup --output NEW_FOLDER | Online state-only snapshot plus manifest/config reference |
| verify-backup FOLDER | Read-only snapshot verification |
| verify-backup FOLDER --media-root ROOT --sample N | Add N current media and N retained originals; zero means all |
| migrate-metadata | Preview old adjacent JSON migration; requires the writer lock |
| migrate-metadata --apply | Move only verified legacy JSON; stop writer first |
| quality-test USER --limit 3 | Downloads comparison pairs into `data/quality-tests`; does not adopt candidates |
| upgrade-photos USER --limit 25 | Verified photo upgrade with retained original; stop writer first |
| approve-photo --help | Confirm one locally reviewed photo using its exact key and both SHA-256 hashes; stop the worker first |
| import-spotlight USER URL --probe | Exact requested clip and owner check |

A config reload does not start a new writer or reset notification delivery receipts. Do not delete the database to retry a problem.

### Changes that need care

- `audit` is read-only. `audit --repair` can perform photo recovery and mark invalid media for a future rediscovery. Verify a backup before allowing it; stop the worker first. It does not guarantee the source is still available to redownload.
- To move legacy adjacent JSON, stop the worker, back up state and media/metadata, run `migrate-metadata` first, and review the reported issues before `migrate-metadata --apply`. Run `audit` and inspect the new metadata tree afterward. `--restore-adjacent` with `--apply` reverses the verified move for code that needs the old layout.
- `quality-test` is for manual visual review. It does not prove original upload quality. Keep the comparison folder local. `approve-photo` requires the review folder, key, published SHA-256 and candidate SHA-256; a different file must be reviewed afresh. Upgrading retains the prior file.

### Troubleshooting

| Symptom | What to check |
|---|---|
| `no configuration file provided` or missing `config.json` | Open the folder with `compose.yaml` and `config.example.json`; copy the example before first use. If Docker created a `config.json` directory, inspect it first, then replace that empty directory with the file. |
| `doctor` exits zero but `ffmpeg` or `ffprobe` is `false` | The check reports presence; it does not require the tools. In Docker rebuild the intended service image. For native installs, put both tools on `PATH`. |
| Zero downloads and audit checked zero | A profile can be valid but have no exposed media. Verify discovery with `probe`; for a new-install smoke test use an authorized profile with downloadable public media. An existing archive may legitimately skip previously saved items. |
| `partial` or `discovery failed` | `partial` can mean deferred items or unverified history. `discovery failed` indicates a problem before downloads, even if download failures show zero. Observe the account status and retry normally; a login/challenge is not evidence of an empty account or deleted content. |
| `starting` / `recovery` | Check whether the heartbeat is fresh and progress is increasing. `waiting` can be normal; use `status` separately to see account discovery and queue results. |
| `access_paused` after HTTP 403 | The public profile host refused access. Both worker modes and `once` respect a saved pause across accounts in the same archive for at least an hour, or longer if Snapchat sent a longer `Retry-After`. Queued work survives a restart. `once` exits 1 while paused and reports the earliest retry as Unix seconds in `discovery.paused_until`. Leave the pause in place before trying again. |
| The worker did not pick up a config edit | Validate the JSON with `doctor` locally. Verify the container sees the intended file; if the bind-mounted file was replaced rather than edited in place, recreate the service with the same project and mounts. The database keeps the queues. |
| Local files but no Discord alert yet | Check [Discord routing and timing](../integrations/discord/README.md#where-notifications-go), including buffering, the destination and the private API health. A successful download does not prove Discord delivery. |

For a public bug report use `docker compose exec -T snaparchive python -m snaparchive support-report` while running, or `docker compose run --rm --no-deps snaparchive python -m snaparchive support-report` while stopped. Share only the allowlisted report and a sanitized description, not `doctor`, `status`, raw Compose output or logs.
