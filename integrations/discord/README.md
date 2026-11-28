# Optional Discord adapter

This directory contains the existing SnapArchive bridge and its offline tests. It is **not** a standalone Discord bot and does not contain a bot token or the TikTok application's source. Archiving without Discord works independently.

Existing integrated installations should retain their installed bridge, client hooks, command registration and private Compose network until a reviewed host update. The source release does not replace any host files or set up Discord for you. Never copy a generic `client.js` over a customized host project. The [TikTok integration plan](../../docs/TIKTOK-INTEGRATION.md) is a historical design, not an installer.

For a new host, integration requires explicit application work: register `snapchatCommand` alongside existing commands (do not replace the whole command list); dispatch `/snapchat` to `handleSnapchat` using the host's watch-management permissions and guild/DM scope; call `startSnaparchiveBridge(client)` after Discord readiness. The host owns login/shutdown. The bridge owns no second bot token. Test command permissions and channel ownership before enabling delivery.

Required private environment:

| Variable | Process | Meaning |
|---|---|---|
| SNAPARCHIVE_API_TOKEN | Python and Node | Same random bearer secret, at least 32 letters/digits/_/- |
| SNAPARCHIVE_API_URL | Node | Private Python origin, e.g. http://snaparchive-api:8765 |
| SNAPARCHIVE_STORIES_CHANNEL_ID | Node, optional | Dedicated Snapchat New Stories mirror channel |
| SNAPARCHIVE_QUALITY_CHANNEL_ID | Node, optional | Shared upgrade digest channel; existing DISCORD_QUALITY_UPGRADES_CHANNEL_ID is fallback |

Python API host/port defaults are `0.0.0.0:8765` inside its container, enabled only when the token is present. Pass it explicitly through a private local Compose override/environment; default standalone Compose does not enable it. Put both services on a shared Docker network limited to trusted containers, with the `snaparchive-api` alias. Keep the worker's outbound HTTPS network, and publish no API host port. Keep tokens out of public examples, Git and issue reports. A bearer token grants control of delivery and access to pending media; share it only with the trusted host.

Before registering commands or allowing alerts, test authenticated `GET /v1/health` and `GET /v1/capabilities` from the host container. They do not prepare delivery batches; `GET /v1/events` does. The host must supply permission and scope checks, own Discord login and shutdown, and retain the bridge's stop function. That stop function cancels future polls; it does not drain an in-flight send. See the [API contract](../../docs/API.md).

## Commands

After the host registers `/snapchat`, use the commands below with the host's watch-management permission. Replace `example_creator` with an authorized public profile. For a guild watch, run `add` **in the creator channel** where you want its alerts.

| Command | Effect |
|---|---|
| `/snapchat add username:example_creator` | Add or update the current server/DM watch; queue discovery. Existing media stays archived. |
| `/snapchat list` | List watches for this server or DM and their destinations. |
| `/snapchat check username:example_creator` | Queue discovery; it does not bypass the Story buffer or daily summary interval. |
| `/snapchat status` | Show discovery and delivery progress, including buffered items and pending notices. |
| `/snapchat remove username:example_creator` | Stop the current server/DM subscription; keep media and any config-based watch. |

## Where notifications go

| Content | Creator channel | Additional channel | Timing |
|---|---|---|---|
| Newly archived current Stories | Text plus eligible attachments | Dedicated Snapchat New Stories, if set for the same server | When ten eligible attachments are ready or three hours pass from the first download by default. |
| Newly archived Saved Stories and Spotlight | Text counts | None | Rolling daily summary; no attachment backlog. |
| Successful photo upgrades | Text counts | Optional shared quality channel in the same server | Rolling daily summary, not one notification per file. |
| Failed checks or transfers | Diagnostic notice when emitted | None | Separate from the daily summaries. Check `/snapchat status` if you see a failure. |

The first discovery can queue a large local backfill. Saved Stories and Spotlight still go to daily counts; current Stories follow the usual buffer, even while the rest of the archive is being saved. A DM watch delivers only to its DM. Use a separate Snapchat Stories channel; `DISCORD_NEW_STORIES_CHANNEL_ID` and `DISCORD_NEW_VIDEOS_CHANNEL_ID` are TikTok destinations and are not Snapchat fallbacks.

The adapter caps each message at ten attachments, 20 MiB per file and 24 MiB combined. A group can arrive in multiple messages; oversized files stay local. Discord may impose a lower limit or reject a send, in which case the destination may remain pending. Snapchat URLs are wrapped to avoid automatic previews. Check that the bot can view the intended channels, send messages and attach files. Daily summaries use rolling windows, not a fixed local send time.

Per-destination receipts reduce replay across restarts. A crash between a successful Discord send and recording the receipt can still duplicate a delivery; exactly-once behavior across two services is not promised. API failures leave events pending. Removing a subscription cancels its queued alerts and unsent daily summary entries for that scope, retaining other subscriptions, archive files and config-based watches. A 0.6.4 bridge rechecks the summary before sending when the worker supports it. A send already in flight can still finish; this action cannot recall a Discord message.

The text-only legacy Discord webhook setting is a different compatibility mode: it does not provide native attachments, slash commands or the fair native-discord scheduling path. It should not be described as equivalent to this adapter.

Run tests with `node --test test/*.test.mjs` from this directory. An independent Discord host is on the roadmap; there is no one-click installation into an arbitrary Discord bot yet.
