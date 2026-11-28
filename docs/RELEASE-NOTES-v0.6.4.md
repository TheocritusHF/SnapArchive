SnapArchive 0.6.4 is a source prerelease for authorized archiving of media exposed on logged-out public Snapchat profiles. It adds safer local defaults while preserving existing archive identities and files.

- Fresh Docker setups receive their own project name. Existing operators should preserve their current Compose project name when upgrading.
- New archive state and backups use private POSIX modes where supported. Windows and copied backups still depend on the destination's access controls.
- The `support-report` command produces a share-safe summary. Keep raw logs, manifests and configuration local.
- Removing a Discord watch cancels its unsent summaries in that scope. The current adapter checks for cancellation again before dispatch.
- Media transfers are bounded, and local decoders use a restricted protocol list. No runtime dependency pin was changed.
- The source ZIP uses an explicit file inventory and the release checks scan reachable Git history.

The standalone Windows Docker Desktop test saved and audited three files, then verified the state and media from a copy on a separate drive. Historical coverage remains unverified. The optional Discord adapter and production upgrades are outside that test.

Download `SnapArchive-0.6.4.zip` and `SnapArchive-0.6.4.sha256`, then follow the [current installation guide](https://github.com/TheocritusHF/SnapArchive#new-installation-windows--docker-desktop). Existing users should follow the [backup and restore guide](https://github.com/TheocritusHF/SnapArchive/blob/main/docs/BACKUP-RESTORE.md) and the [storage, upgrade and rollback guide](https://github.com/TheocritusHF/SnapArchive/blob/main/docs/UPGRADING.md) before changing their installation. See [acceptance](https://github.com/TheocritusHF/SnapArchive/blob/main/docs/ACCEPTANCE.md) for the release checks. The [original tagged README](https://github.com/TheocritusHF/SnapArchive/blob/v0.6.4/README.md) remains available.
