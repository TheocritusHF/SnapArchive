# Changes

## 0.6.1 — candidate, not a public release

- Restrict yt-dlp initial/nested requests and redirects to the Snapchat HTTPS URL policy.
- Remove external network fallback for unsupported/encrypted/live HLS; reject incomplete fragment downloads.
- Add generated-HLS and blocked-destination fixtures; keep dependency version explicitly reviewed.
- Prepare standalone source, optional Discord adapter, ignored private state, build-context exclusions, tests, CI, release packaging, documentation and issue templates.
- Update native setup to the tested Python 3.12 runtime.
- No configuration/media/database/notification-routing migration. Existing 0.6.0 remains the deployed baseline until the operator installs the separate checked update.

## 0.6.0

Schema/account isolation, persistent fair scheduling, reload consistency, direct-transfer classification/redirect checks, heartbeat/progress, independent status dimensions, read-only audit/online backup verification and bounded diagnostics. Native extraction retained after the offline gallery-dl compatibility comparison. Separate JSON metadata layout from 0.5.11 retained.
