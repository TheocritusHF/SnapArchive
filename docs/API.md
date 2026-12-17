# Private API v1

The API is enabled only when SNAPARCHIVE_API_TOKEN is configured. Every HTTP endpoint, including health/capabilities/media, requires `Authorization: Bearer <shared service token>`. Keep the token out of Git/logs. Default standalone Compose publishes no port. Only the trusted Discord host should call this API; it is not a multi-tenant/public user API.

`GET /v1/capabilities` (0.6.2+) reports API version 1, application version, feature names and attachment limits without opening SQLite or preparing delivery batches. `GET /v1/health` is likewise cheap and read-only. The existing adapter remains compatible without calling capabilities. Older v1 services may not have the capability endpoint; a future host should negotiate that deliberately rather than assume a 404 means an empty archive.

| Endpoint | Purpose |
|---|---|
| GET /v1/watch?scope=... | List a guild/DM subscription scope |
| POST /v1/watch | Add/update a scoped subscription and queue discovery |
| DELETE /v1/watch | Remove a scoped subscription; retain media/config watches |
| POST /v1/check | Queue discovery for a subscribed account |
| GET /v1/status?scope=... | Counts, latest run, discovery/queue/health and notification buffers |
| GET /v1/events | Prepare/fetch pending ready deliveries; not a passive health endpoint |
| GET /v1/media/EVENT_ID/MEDIA_KEY | Bytes for a pending event, with containment/hash checks |
| POST /v1/ack, /v1/nack, /v1/delivered | Delivery completion/retry/per-channel receipts |
| POST /v1/quality-queue, /v1/saved-queue | Accumulate successful-upgrade/saved-content daily counts |
| GET /v1/quality-digests | Prepare/fetch ready daily summaries |
| POST /v1/quality-ack, /v1/quality-nack | Daily summary completion/retry |

Scopes are `guild:ID` or `dm:CHANNEL_ID`. The host supplies and verifies Discord management permission, guild/DM context and channel ownership; the bearer credential is a trusted service credential, not per-user authorization. Write bodies are bounded to 8192 bytes and unsupported body shapes are rejected.

Replies use 400 for invalid requests, 401 for invalid service credentials and 503 for unavailable state. Do not infer deletion from a failed page/discovery or from an unavailable media URL. Unknown endpoints currently return 400, not a structured version-negotiation error. Request IDs, a richer error schema and independent Discord-host lifecycle are future work.

New event fields `discovery` and `downloads` are additive. Updated adapters label unattempted transfers correctly; old adapters still understand the original status/count fields. New backup manifest v2 is separate from API v1; older backup verifiers may not read it.

In 0.6.5, `/v1/status` adds `discovery_access` alongside `worker_health`. It has `paused` and `last_successful_discovery` (UTC ISO timestamp or null). An active pause also has `host`, `http_status` and `retry_at` (Unix seconds, earliest next attempt). It describes worker-wide access without naming accounts outside the requested scope. A live worker can still have discovery paused; an expired pause does not establish that discovery recovered.

An App Router snapshot with listed but unreadable Story playback reports counts by requested category under `history.unavailable_story_playback`. `Stories` counts the current Story tile; `SavedStories` counts affected collections. The rest of the verified snapshot remains usable.

When the digest list includes `digest_refresh: true`, the bridge can call `GET /v1/quality-digests?only=ID` just before sending. The response has an empty digest list if the batch is no longer pending or was cancelled after a watch was removed. This reduces stale delivery but cannot recall a message Discord already received.

This document describes the current implementation, not an exactly-once delivery guarantee. Tests use fake Discord channels and local HTTP fixtures; live destination checks remain operator work.
