# Optional Discord adapter

This directory contains the existing SnapArchive bridge and its offline tests. It is **not** a standalone Discord bot and does not contain a bot token or the TikTok application's source. Archiving without Discord works independently.

Existing integrated installations should retain their installed bridge, client hooks, command registration and private Compose network. This repository preparation does not install changes into the host application. New failure labels and bounded daily summaries live in the candidate adapter and require a reviewed host update to take effect. Never copy a generic client.js over a customized host project.

For a new host, integration requires explicit application work: register `snapchatCommand` alongside existing commands (do not replace the whole command list); dispatch `/snapchat` to `handleSnapchat` using the host's watch-management permissions and guild/DM scope; call `startSnaparchiveBridge(client)` after Discord readiness. The host owns login/shutdown. The bridge owns no second bot token. Test command permissions and channel ownership before enabling delivery.

Required private environment:

| Variable | Process | Meaning |
|---|---|---|
| SNAPARCHIVE_API_TOKEN | Python and Node | Same random bearer secret, at least 32 letters/digits/_/- |
| SNAPARCHIVE_API_URL | Node | Private Python origin, e.g. http://snaparchive-api:8765 |
| SNAPARCHIVE_STORIES_CHANNEL_ID | Node | Dedicated Snapchat New Stories channel |
| SNAPARCHIVE_QUALITY_CHANNEL_ID | Node, optional | Shared upgrade digest channel; existing DISCORD_QUALITY_UPGRADES_CHANNEL_ID is fallback |

Python API host/port defaults are 0.0.0.0:8765 inside its container, enabled only when the token is present. Pass it explicitly through a private local Compose override/environment; default standalone Compose does not enable it. Put both services on a shared private Docker network with the snaparchive-api alias. Publish no host port. Keep tokens out of compose examples, Git and issue reports.

Set a distinct Snapchat Stories channel. Existing DISCORD_NEW_STORIES_CHANNEL_ID / DISCORD_NEW_VIDEOS_CHANNEL_ID identify TikTok destinations and are not Snapchat fallbacks. Each guild/DM subscription retains its creator channel. New Stories use native attachments (up to ten, 20 MiB/file and 24 MiB/message); three-hour buffering is configured in Python. Saved Stories/Spotlight use daily text summaries. Successful photo upgrades contribute to daily summaries and may use the existing shared quality channel. Original media stays local regardless of attachment limits. Snapchat URLs are wrapped to avoid automatic previews.

Per-destination receipts reduce replay across restarts. A crash between a successful Discord send and recording the receipt can still duplicate a delivery; exactly-once behavior across two services is not promised. API failures leave events pending. Removing a subscription cancels its queued alerts and unsent daily summary entries for that scope, retaining other subscriptions, archive files and config-based watches. A 0.6.4 bridge rechecks the summary before sending when the worker supports it. A send already in flight can still finish; this action cannot recall a Discord message.

The text-only legacy Discord webhook setting is a different compatibility mode: it does not provide native attachments, slash commands or the fair native-discord scheduling path. It should not be described as equivalent to this adapter.

Run tests with `node --test test/*.test.mjs` from this directory. An independent Discord host is on the roadmap; there is no one-click installation into an arbitrary Discord bot yet.
