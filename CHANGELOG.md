# Changes

## 0.6.5 — release candidate

- Identify public page requests as SnapArchive. An HTTP 403 from the public profile host pauses profile discovery and archive work across accounts in the normal worker, legacy webhook worker, and `once`. The pause lasts at least an hour and survives restarts. `once` exits nonzero while paused; a diagnostic probe stops at the first refusal.
- Show the discovery pause, earliest retry, and last successful discovery in Discord status separately from worker liveness. The status reply does not change notifications or routing.
- Keep reading an owner-verified public profile when a Story tile has no readable playback object. Report the affected Story or Saved Story collection separately and archive the other verified items as usual.
- Document the exact download, first-run success checks, persistent Docker storage, independent backup verification, safe diagnostics, upgrades and Discord routing.
- Clarify the Discord adapter's add/check replies to describe buffered Stories and daily summaries.
- Reject a nonexistent media root during backup verification, even when an archive has no media records.

## 0.6.4 — published source prerelease

- Give fresh Docker checkouts separate Compose project names, document preserving the existing name on upgrades, and support an optional Linux container UID/GID.
- Create private archive files and backups without relaxing existing permissions. Add allowlisted `support-report` output for public bug reports.
- Cancel unsent Discord daily summaries when a watch is removed. Preserve other watches, archived files and receipt identities.
- Bound media transfers and restrict the protocols used by local decoders. Keep the reviewed yt-dlp pin.
- Require an exact source inventory and audit reachable Git history before packaging.

## 0.6.3 — public-page compatibility candidate

- Add the MIT license for SnapArchive source and documentation and declare it in the package metadata.

- Read the new public App Router/Flight profile format alongside legacy `__NEXT_DATA__`, using bounded JSON data and lazy references without executing JavaScript.
- Select only the verified profile owner's Story and Spotlight panels; ignore tagged/related/lens panels. Preserve current Story versus Saved Story categorization.
- Keep legacy CDN-path archive identities instead of adopting new UI UUIDs. Retain previously recorded per-Snap timestamps, overlay evidence and metadata for completed matching items.
- Keep unavailable Spotlight entries explicit. Do not infer complete history or fabricate pagination cursors.
- The new UI playback data lacks per-Snap Story publication times; genuinely new Story files may be undated. Previously archived paths and metadata are retained.
- No database schema, notification policy or configuration migration. A separate hash-guarded reader-only hotfix can patch known 0.6.0–0.6.2 reader baselines without relabeling the installed application.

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
