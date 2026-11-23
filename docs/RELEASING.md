# Version and release procedure

Use application semantic versions. Before 1.0, minor changes may alter supported interfaces; document them. Patch updates preserve state identity/configuration unless explicitly stated. Keep yt-dlp pinned and review dependency changes separately. Tag a reviewed release `vX.Y.Z` only after tests and live checks; tag creation does not publish an artifact automatically.

1. Choose/record LICENSE and validate source provenance. Confirm README and THIRD-PARTY notices.
2. Update snaparchive/__init__.py and CHANGELOG. Preserve additive database compatibility or document a reversible migration.
3. Review changes to `release-files.txt` as an explicit source inventory. Run `python tools/check_repository.py --history` from a full checkout and `python tools/run_checks.py` plus `python tools/check_installed_cli.py` after installing the package.
4. Confirm GitHub CI and Docker smoke build pass. Local preparation cannot claim a remote workflow ran.
5. Complete `docs/ACCEPTANCE.md` against the operator's deployment and copied backup. Record date/version and sanitized outcomes.
6. Commit, create an annotated version tag, then run `python tools/package_release.py --output dist`.
7. Alternatively run the manual **Package reviewed source** GitHub workflow for that existing tag. It reruns tests, requires matching application/tag versions and LICENSE, and uploads an artifact without publishing a release.
8. Download and inspect the exact ZIP that will be published. From the tagged checkout, run `python tools/package_release.py --verify PATH_TO_SOURCE_ZIP` with the sibling .sha256 file beside it. This checks the checksum, exact member list and each committed file's bytes. The release packager refuses missing LICENSE, uncommitted changes, unexpected tracked paths, and binary/runtime files. The manifest includes the synthetic example config only.
9. Draft a GitHub release manually with change summary, installation/upgrade/rollback instructions, ZIP and checksum. Inspect it before publishing. CI deliberately has no write token or automatic publication step.

Before changing visibility, review the project's history, branches, PR content and retained Actions logs/artifacts, confirm private security reporting and secret scanning settings where available, and decide whether intended use is authorized under Snap's terms. Leave the draft private if these decisions are unresolved. Keep older reviewed tags intact when retesting a patch release.

Runbook rollback: use the checked installer source backup while the worker is stopped. Preserve current database/media and additive tables. A Git tag is a source version, not a snapshot of production state. Never use `git clean -fdx` or a hard reset in the production archive folder.

Workflows use immutable action commit IDs verified from official repositories. Dependabot proposes updates; review behavior before merging. No paid service or credentials are needed for the synthetic tests, but GitHub Actions usage depends on the account plan/settings.
