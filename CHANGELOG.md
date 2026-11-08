# Changes

## 0.6.2 — audit candidate, not a public release

- Verify copied configuration in new v2 state backup manifests; publish the completion manifest last. Read legacy v1 snapshots without claiming their configuration is verified.
- Reject additional private configuration and SQLite journal files from source publication. Package committed version/source bytes rather than a cached Python import.
- Clear obsolete health-stage fields and report the final recovery count accurately.
- Distinguish discovery failures from file-download counts in optional Discord notices; bound large daily text summaries to one message while retaining aggregate totals. Notification cadence and routing remain unchanged.
- Add a cheap authenticated API capability endpoint, native Python install metadata and Docker health-check configuration.
- Bound consecutive discovery sweeps under continuous overload so queued transfers receive turns.
- No archive identity or database schema migration. Existing installed version is unconfirmed; this source preparation does not deploy it.

## 0.6.1 — candidate, not a public release

- Restrict yt-dlp initial/nested requests and redirects to the Snapchat HTTPS URL policy.
- Remove external network fallback for unsupported/encrypted/live HLS; reject incomplete fragment downloads.
- Add generated-HLS and blocked-destination fixtures; keep dependency version explicitly reviewed.
- Prepare standalone source, optional Discord adapter, ignored private state, build-context exclusions, tests, CI, release packaging, documentation and issue templates.
- Update native setup to the tested Python 3.12 runtime.
- No configuration/media/database/notification-routing migration. Existing 0.6.0 remains the deployed baseline until the operator installs the separate checked update.

## 0.6.0

Schema/account isolation, persistent fair scheduling, reload consistency, direct-transfer classification/redirect checks, heartbeat/progress, independent status dimensions, read-only audit/online backup verification and bounded diagnostics. Native extraction retained after the offline gallery-dl compatibility comparison. Separate JSON metadata layout from 0.5.11 retained.
