# SnapArchive 0.6.5

- Public profile requests identify the application. On a 403 from the Snapchat public profile host, the normal and legacy webhook workers and `once` share a saved pause for this archive. Queued work survives a restart. Discovery can resume after at least an hour, or later if the response asks for a longer wait. `once` reports `access_paused` and exits nonzero if it cannot run.
- With the updated Discord adapter, `/snapchat status` shows a refusal and retry time separately from worker health, plus the last successful discovery. Story buffering, summaries, routes and completed archives are unchanged.
- A listed, owner-verified public Story with no readable playback no longer blocks the rest of the profile. The check records the gap without attempting to fetch that Story.
- The package carries forward the documentation, backup verification, and Discord reply fixes since 0.6.4. See [Changes](../CHANGELOG.md).

Use the verified source ZIP and SHA-256 sidecar for an isolated rehearsal. Follow [setup](SETUP.md) for a new install or [upgrading](UPGRADING.md) for an existing one. Replace a customized bot's SnapArchive bridge separately to get the new status text. Check [acceptance](ACCEPTANCE.md) for remaining release checks.

A provider can still refuse automated access. The public page snapshot does not establish historical completeness.
