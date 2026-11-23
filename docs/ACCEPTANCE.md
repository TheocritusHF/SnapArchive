# Operator acceptance record

Repository candidate: 0.6.3. On 2026-11-18, the reader-only repair (2026-11-18.1) restored discovery for two public profiles on the operator's existing Windows installation. The clean standalone test below was separate from that repair.

## Standalone Windows source prerelease

On 2026-11-23 the operator ran a clean Docker Desktop checkout of `16dd2d22bd164339d326e5e1fa5eb72953e116d7` with a new archive and Discord delivery disabled.

- [x] Docker build and bounded download passed. The archive reported version 0.6.3 and three completed media records.
- [x] Read-only audit passed: SQLite integrity was OK, all three referenced media files matched, and there were no invalid files. This sample contained no retained originals.
- [x] Copied-drive restore verification passed: v2 snapshot, configuration verified, SQLite integrity OK, all three copied media files matched, no writer started or notifications sent. This verifies the isolated test copy; it does not establish backup coverage for the production archive.
- [x] Regression and Docker smoke passed on the tested code in [GitHub run 45238758795](https://github.com/TheocritusHF/SnapArchive/actions/runs/45238758795).
- [x] MIT license selected and documented; copyright notice is in LICENSE.
- [ ] Verify GitHub checks, the source ZIP and checksum on the final tagged source.
- [ ] Review source provenance and GitHub material that will become public, including historical Actions logs and artifacts.

## Optional Discord and production validation

- [ ] Candidate doctor output separately confirms the expected pinned yt-dlp version in production.
- [ ] Actual new Story batch reaches creator and Snapchat New Stories channels with visible attachments; no TikTok media-channel copy.
- [ ] Saved Stories, Spotlight and upgrades appear under the intended daily summary policies.
- [ ] Restart with buffered Stories preserves the oldest timestamp and does not repeat delivered destinations. Do not create messages solely for testing.
- [ ] Confirm complete production media, metadata and retained-original backup coverage.

Record sanitized results only. The standalone test does not qualify the optional Discord host or a production migration.
