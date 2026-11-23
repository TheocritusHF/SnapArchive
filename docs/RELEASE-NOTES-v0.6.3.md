SnapArchive is a self-hosted archiver for Stories, Saved Stories and Spotlight exposed on logged-out public Snapchat profiles. This source prerelease is licensed under MIT and includes a Docker setup plus an optional adapter for an existing Discord host.

### What changed

- Restored public-profile discovery after Snapchat changed its page format. The reader supports the new App Router snapshots and the older page format.
- Kept archive identities stable and preserved existing timestamps and metadata for matching files. New Story files may be undated when Snapchat does not expose the individual Snap's publication time.
- Kept actual Stories separate from Saved Stories and Spotlight. No database migration or notification policy change is required for the reader repair.

### Install or update

- **New install:** Extract the source ZIP into a new folder, check its SHA-256 against the attached checksum, and follow the Windows Docker Desktop steps in [README](https://github.com/TheocritusHF/SnapArchive/blob/v0.6.3/README.md). Backups and state verification are described in the [backup guide](https://github.com/TheocritusHF/SnapArchive/blob/v0.6.3/docs/BACKUP-RESTORE.md).
- **Existing install:** Do not extract over a working archive. The [compatibility guide](https://github.com/TheocritusHF/SnapArchive/blob/v0.6.3/docs/DISCOVERY-COMPATIBILITY.md) describes a dry-run-first reader repair for reviewed installations, a source backup, and rollback. Existing installations that already have that repair do not need to reinstall it.

### Verified scope

The standalone Windows Docker test downloaded three items. All three passed the archive audit and matched in a separately copied backup; its SQLite database and copied configuration also verified. The Discord adapter passed automated tests, but live Discord delivery was outside this Windows test.

SnapArchive does not log in or access private profiles. Public snapshots do not establish complete historical coverage; entries without public playback remain unavailable. This release ships source and a Docker build recipe.
