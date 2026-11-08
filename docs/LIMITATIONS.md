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
- Windows Docker, real creator feeds, actual Discord delivery and copied-drive restore checks require operator verification. Local tests use synthetic/localhost fixtures.
- Native transport checks and secret-pattern checks are scoped safeguards, not a claim of complete security review.

The packaged Dockerfile currently runs as the base image default user (root); a non-root deployment and existing-volume permissions need separate operator qualification before a hardened public image is claimed. Tests do not establish power-loss recovery on Windows mounts, complete history, exactly-once Discord delivery, or uninterrupted discovery during platform challenges. Short polling across many slow accounts can keep discovery overdue. The worker allows an eligible transfer after one account-count discovery sweep, preventing indefinite starvation, but does not guarantee a fixed latency. Use the default interval and monitor queues.
