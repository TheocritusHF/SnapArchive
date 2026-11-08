# TikTok integration audit and proposed PR

Reviewed 2026-11-08 against TheocritusHF/tiktok-dlp main `abbe638b8bc0329ac480cf1db7087a124c938eb2` (package 1.1.0). This is the same head cited in the later October standalone assessment. It is not a snapshot of the operator's Windows runtime or unpublished Instagram changes. No remote branch, commit, PR or production host change is made by this audit.

## Recommended boundary

SnapArchive owns the Python archive engine in its own repository. The optional TikTok integration owns host command/lifecycle hooks, private Compose wiring and compatibility tests against a declared API/service version. Retain independent containers and databases; share only the existing Discord client through private API v1. Do not copy Python source into the TikTok platform store, merge database identities or overwrite whole client/index/config files.

## Current compatibility evidence

A fresh npm-ci installation uses the actual lockfile (discord.js 14.26.4 and overridden undici 6.27.0). The host exports canManageWatches and discordScopeFromInteraction. The existing slash-command list has no Snapchat name collision. Seven offline contract checks exercised the real host helpers with the candidate bridge: authorized guild/DM scope, unauthorized denial before API access and Snapchat-only Story routing. No Discord login or send was performed.

The baseline test results and dependency audit are recorded in the external handoff report. They do not establish a deployed/merged integration. An npm security audit reports outstanding advisory groups in the host's locked dependencies; review that separately before approving an integration release. It is outside the standalone Python runtime's dependency set.

## Proposed focused PR

| File/area in TikTok repository | Required change |
|---|---|
| src/discord/client.js | Add optional Snapchat dispatch with existing permission/scope helpers; start one bridge after clientReady. Preserve all current handlers and media rendering. |
| src/discord/register-commands.js | Append the Snapchat command when integration is configured; preserve the full existing global command list. |
| src/index.js | Own bridge stop/drain before Discord destruction; test cancellation with an in-flight send/receipt. The current bridge cancels future polls but does not promise draining of an active poll. |
| docker-compose.yml plus optional overlay/profile | Explicitly forward API origin/token and Snapchat channels; leave TikTok/Instagram settings intact. No published API port; a non-internal-only outbound network is needed for Snapchat HTTPS. |
| integration/service declaration | Use a reviewed released SnapArchive image digest/version or deliberate development build context. No such published image is claimed yet. |
| host test suite | Disabled integration has no API requests, commands do not collide, guild/DM permissions hold, failure isolation and shutdown draining work, and existing channel mappings remain unchanged. |
| operations/docs | Copy archive state with a verified backup; keep current backup task until replacement is verified; retire old source mounts explicitly during a future image cutover. |

Choose adapter ownership before merging: either a TikTok-owned small v1 client with its own tests, or a verified versioned adapter artifact from SnapArchive. Do not silently maintain two independently edited copies. The reference adapter lives here until that ownership decision is implemented.

## Deployment and release gates

First finish the standalone private repository and live acceptance. Then refresh the host review if main or local runtime changes. Prepare a draft PR on a feature branch, using optional configuration disabled by default. Run exact-lockfile tests with integration off/on and Docker validation. Preserve creator-channel delivery receipts and dedicated Snapchat Story routing; Saved Stories/Spotlight/upgrades remain quiet daily summaries. Scope and delivery cannot be inferred from a generic /watch platform entry without additional design.

This file is a concrete PR plan, not a ready-to-apply production patch. A standalone Discord host, generic multi-platform watch integration and Rewind visibility are separate work.
