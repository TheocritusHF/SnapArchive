# Configuration and commands

Copy `config.example.json` to ignored `config.json`. Unknown keys are rejected.

| Setting | Default | Meaning |
|---|---|---|
| usernames | [] | Public handles; duplicates normalized |
| categories | Stories, SavedStories, Spotlight | Categories to discover |
| archive_dir | ./data | Relative to config file, or absolute path |
| poll_interval_seconds | 900 | Per-account discovery interval; 60–2592000 |
| request_delay_seconds | [2,5] | Random request spacing in seconds |
| retries | 4 | Direct HTTP attempt budget; 1–10 |
| timeout_seconds | 30 | Socket timeout; 5–300 |
| photo_upgrades_per_check | 0 | Saved-photo candidate budget per discovery, maximum 25 |
| story_notification_buffer_seconds | 10800 | Native Discord maximum Story hold, 0–86400 |

The worker combines config usernames with Discord subscriptions. Removing a Discord subscription does not remove a config username. CLI/config category policy applies globally; a per-account pause/scope interface is future work. A zero upgrade budget holds queued upgrades; other changes take effect at subsequent discovery. Timer changes preserve original download times.

Use `python -m snaparchive --config PATH COMMAND`; the global config option goes before the command. In Docker prefix it with `docker compose exec -T snaparchive` when the worker is running. Use a one-off `docker compose run --rm --no-deps snaparchive` for offline writer operations only after stopping the worker.

| Command | Effect |
|---|---|
| doctor | Config/version/dependency presence; no downloads; does not prove connectivity |
| probe USER | Public discovery without archive writes |
| once --limit N | One bounded download/check pass; writer lock required |
| watch | Persistent fair worker |
| status / health | Archive/queue summary / cheap heartbeat and readiness |
| inspect | Read-only SQLite integrity and metadata |
| inspect --files / --deep | Add file hashes / full FFmpeg decoding |
| audit | Read-only file/hash audit |
| audit --repair | Explicit recovery/flagging; stop writer first |
| backup --output NEW_FOLDER | Online state-only snapshot plus manifest/config reference |
| verify-backup FOLDER | Read-only snapshot verification |
| verify-backup FOLDER --media-root ROOT --sample N | Add N current media and N retained originals; zero means all |
| migrate-metadata | Preview old adjacent JSON migration |
| migrate-metadata --apply | Move only verified legacy JSON; stop writer first |
| quality-test USER --limit 3 | Isolated comparison without adopting candidates |
| upgrade-photos USER --limit 25 | Verified photo upgrade with retained original; stop writer first |
| approve-photo --help | Exact-hash manual approval options |
| import-spotlight USER URL --probe | Exact requested clip and owner check |

A config reload does not start a new writer or reset notification delivery receipts. Do not delete the database to retry a problem.
