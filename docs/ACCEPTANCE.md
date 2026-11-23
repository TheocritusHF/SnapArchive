# Operator acceptance record

Repository candidate: 0.6.4. The earlier reader repair (2026-11-18.1) restored discovery for two public profiles on the operator's existing Windows installation. The 0.6.3 standalone test below was separate from that repair.

## Gates for 0.6.4

- [ ] Run the clean download, audit and separate-drive restore test on Windows Docker Desktop against the final candidate, using the README defaults. Start two uniquely named test checkouts if possible and verify they point to separate data folders.
- [ ] Check regression and Docker smoke jobs on the exact release tag, including non-root Linux data permissions and project isolation.
- [ ] Verify the exact uploaded ZIP against its checksum and tagged member bytes. Review the current GitHub visibility and reporting settings, and decide whether the intended use is authorized for publication.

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
