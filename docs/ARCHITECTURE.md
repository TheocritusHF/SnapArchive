# Architecture

The Python process owns one SQLite writer. Config plus optional Discord subscriptions determine watched accounts. Successful discovery refreshes persistent queued media URLs. Due discovery is prioritized before the next single download or upgrade; weighted work classes and account rotation prevent a large initial archive from monopolizing all turns.

Media identity and placement are separate from transfer URLs. Completed media, original-photo journals, work queues, Story buffers and per-destination Discord receipts persist in the same database. Runtime heartbeat is a separate small JSON file, allowing health inspection while startup recovery is busy.

The optional Node bridge is a client of the authenticated private Python API. It does not own another archive database or start a second Snapchat worker. TikTok handlers and channels are outside this repository. Discord attachment buffers retain oldest download times and destination receipts.

## Streaming guard retained from candidate 0.6.1

`streams.py` wraps the pinned yt-dlp 2026.08.19 release without altering its installed files/global registry. It selects one guarded urllib handler, checks initial/nested URLs before requests, checks redirects before follow-up, and uses the shared pacing/shutdown event. Only finite native HLS and HTTP transfers are accepted. Encrypted/live/unsupported streams fail rather than delegating remote URLs to FFmpeg. Missing fragments cannot silently become a completed archive. FFmpeg input protocols for local postprocessing are limited to file and pipe.

This guard intentionally reduces supported stream variants. It does not add login, live-stream recording, DASH support or decryption. Dependency changes require rerunning the transport suite; a mismatched yt-dlp version fails the streaming path. The adapter uses dependency internals and therefore stays explicitly pinned.

This is an application URL boundary, not an OS/network sandbox or a complete DNS-rebinding defense. The domain policy allows Snapchat and its supported CDN subdomains. Native streaming has its own bounded retry behavior; it does not promise identical Retry-After/backoff semantics to the ordinary direct HTTP client. One in-flight request/FFmpeg operation is not preempted by a newly due account.

## Health and summaries in 0.6.2

Health-stage changes discard obsolete counters, attempts and deadlines. Recovery reports a final processed total. Daily Discord text is bounded to one message with omitted-account counts and full aggregate totals. Failure notices carry their check time and distinguish failed discovery from unattempted downloads. These changes do not reduce failure-alert frequency or alter routing.

Under continuously overdue discovery, 0.6.2 allows one eligible queued transfer after at most one account-count sweep. The normal default still checks due accounts first. This prevents indefinite transfer starvation, not long request/backoff latency. The counter is in-memory; queues and account deadlines remain persistent.
