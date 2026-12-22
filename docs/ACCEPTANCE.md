# Operator acceptance record

Published source prerelease: [v0.6.4](https://github.com/TheocritusHF/SnapArchive/releases/tag/v0.6.4), 2026-11-28. The earlier reader repair (2026-11-18.1) restored discovery for two public profiles on the operator's existing Windows installation. The 0.6.3 standalone test below was separate from that repair.

## Gates for 0.6.5

An isolated predecessor build restored live discovery for the operator, and the operator's fallback archive state passed restore verification. This is prior evidence for the transport fix, not acceptance of the exact release candidate.

- [ ] Confirm regression and Docker smoke on the reviewed GitHub commit.
- [ ] Rehearse on Windows Docker Desktop with a fresh archive: authorized live discovery, a bounded download, and audit and copied-backup verification.
- [ ] Inspect the exact draft assets and verify the uploaded ZIP against the release tag before publishing.

## Gates for 0.6.4

- [x] Run the clean download, audit and separate-drive restore test on Windows Docker Desktop in an isolated project. Two independent stock project names and mounts were verified separately by Linux Docker CI.
- [x] [Regression and Docker smoke passed on the exact release tag](https://github.com/TheocritusHF/SnapArchive/actions/runs/46119147089), including non-root Linux data permissions and project isolation.
- [x] The uploaded ZIP was downloaded without authentication and matched its SHA-256 sidecar and all 85 tagged files. ZIP SHA-256: `df43dc4a94176685f11d6e3ea27d65e0797ad9e5a0cb6527d0e4c94aaecb73fb`.
- [x] Public repository and published prerelease were verified without authentication. See [security and private reporting](../SECURITY.md) for current reporting guidance. This verification does not assess authorization for another operator's use.

## Standalone Windows 0.6.4 test

On 2026-11-28 the operator tested `7cea4ab610ccb4ae127705e6c94d6e828cceb658` with a fresh archive in a uniquely named Docker Desktop project. The source tree was identical when merged in [PR #8](https://github.com/TheocritusHF/SnapArchive/pull/8). The regression and Docker smoke jobs passed on [merged main](https://github.com/TheocritusHF/SnapArchive/actions/runs/46117026484), including isolation of two stock checkouts and private SQLite permissions on a non-root Linux mount.

- [x] Build and bounded download: discovery succeeded, three files saved, zero download failures. The result was partial because of the download limit and unverified history coverage.
- [x] Read-only audit: SQLite integrity OK; three referenced files checked, zero invalid files, no originals in this sample.
- [x] Restore verification from a separate-drive copy: v2 state snapshot and media; configuration verified, SQLite integrity OK, three media files matched, no writer started or notifications sent.

This test used an isolated archive. It did not test a production migration, historical completeness, or live Discord delivery.

## Standalone Windows source prerelease

On 2026-11-23 the operator ran a clean Docker Desktop checkout of `16dd2d22bd164339d326e5e1fa5eb72953e116d7` with a new archive and Discord delivery disabled.

- [x] Docker build and bounded download passed. The archive reported version 0.6.3 and three completed media records.
- [x] Read-only audit passed: SQLite integrity was OK, all three referenced media files matched, and there were no invalid files. This sample contained no retained originals.
- [x] Copied-drive restore verification passed: v2 snapshot, configuration verified, SQLite integrity OK, all three copied media files matched, no writer started or notifications sent. This verifies the isolated test copy; it does not establish backup coverage for the production archive.
- [x] Regression and Docker smoke passed on the tested code in [GitHub run 45238758795](https://github.com/TheocritusHF/SnapArchive/actions/runs/45238758795).
- [x] MIT license selected and documented; copyright notice is in LICENSE.

## Optional Discord and production validation

- [ ] Candidate doctor output separately confirms the expected pinned yt-dlp version in production.
- [ ] Actual new Story batch reaches creator and Snapchat New Stories channels with visible attachments; no TikTok media-channel copy.
- [ ] Saved Stories, Spotlight and upgrades appear under the intended daily summary policies.
- [ ] Restart with buffered Stories preserves the oldest timestamp and does not repeat delivered destinations. Do not create messages solely for testing.
- [ ] Confirm complete production media, metadata and retained-original backup coverage.

Record sanitized results only. The standalone test does not qualify the optional Discord host or a production migration.
