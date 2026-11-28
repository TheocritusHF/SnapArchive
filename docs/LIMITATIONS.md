# Known limitations

- Logged-out public content only. No private feeds, credential automation or browser impersonation.
- Pagination is unverified. Observed cursors or a successful profile check do not prove historical completeness.
- Unavailable Spotlight entries are not treated as downloadable clips. Exact target/owner checks reject substituted recommendations.
- Higher-resolution saved-photo candidates are not proof of original upload quality; originals are retained. Automatic similarity threshold remains 0.95.
- Username changes/reused handles need a future verified stable-ID mapping; existing media is not rekeyed.
- The default delivery buffer can delay a short batch for three hours. Daily summaries are rolling windows, not a configurable local calendar schedule.
- Attachment limits may split batches or leave oversized media local. No unlimited-size Discord upload is promised.
- No standalone Discord bot host is provided yet. The adapter can reuse a compatible existing client; it does not automatically integrate any arbitrary TikTok project.
- State snapshots exclude media/JSON. A verified state snapshot alone cannot reconstruct the files.
- Streaming 0.6.1 supports finite unencrypted native HLS and HTTP only; unsupported formats are rejected rather than using external networking.
- An isolated Windows Docker Desktop download, audit and copied-drive verification passed for v0.6.4. See the [acceptance record](ACCEPTANCE.md). Production migration and actual Discord delivery require separate verification; local tests use synthetic/localhost fixtures.
- Native transport checks and secret-pattern checks are scoped safeguards, not a claim of complete security review.

Compose defaults to root for compatibility and disables privilege escalation. Linux operators can opt into a non-root UID/GID; mounts must already be accessible to it. No hardened prebuilt public image is claimed. Direct transfers have a 512 MiB per-file ceiling and check elapsed time at read boundaries. HLS checks elapsed time and a 512 MiB staging budget while it progresses; transient fragment/remux files count against that budget. These are per-transfer limits, not a total disk quota. Socket timeouts and local decode timeouts are separate. Tests do not establish power-loss recovery on Windows mounts, complete history, exactly-once Discord delivery, or uninterrupted discovery during platform challenges. Short polling across many slow accounts can keep discovery overdue. The worker allows an eligible transfer after one account-count discovery sweep, preventing indefinite starvation, but does not guarantee a fixed latency. Use the default interval and monitor queues.


## Public App Router compatibility

Snapchat now also serves public profiles through App Router/Flight data. The reader supports bounded text/model rows, lazy/property references and owner-scoped Story/Spotlight panels. It does not execute scripts, bypass login/challenge/age restrictions, or infer that an absent/malformed panel is an empty successful scrape. Related, tagged and lens panels remain excluded. Individual Spotlight routes without the supported owner/profile panel structure still fail explicitly.

The UI omits per-Snap publication times for Story sequences. New unarchived items use undated filenames; previously completed matching items keep their recorded timestamps, rich metadata, overlay evidence and file paths. Stable legacy CDN-path identities remain in use, rather than new UI UUIDs. Existing signed-query refreshes do not create new identities. A changed actual CDN path can still identify a different source, as before.

More Saved Story collections can be exposed than in the old page format. This can schedule a backfill; saved content continues through quiet daily summaries. Neither a larger snapshot nor missing cursors proves complete historical coverage. Listed Spotlight entries without public playback are reported unavailable.
