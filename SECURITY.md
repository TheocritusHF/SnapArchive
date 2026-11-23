# Security and private state

Do not put tokens, cookies, .env, production config, SQLite state, backups, media or raw private reports in issues or commits. Rotate a credential if it has been exposed; deleting a later commit is not enough.

The Discord API is a private bearer-authenticated internal service, not a public gallery endpoint. Default Compose publishes no API port. Do not forward 8765 to the Internet. Keep the shared API token separate from any Discord bot token.

For public issues, use `python -m snaparchive support-report` (run inside the container for a Docker install). This allowlisted report excludes watched handles, paths, identifiers, environment values, and raw errors. Keep ordinary logs, `doctor`, `status`, backup manifests and media sidecars private unless you redact them yourself. Sidecars and pending archive records can contain source URLs and metadata, and backups can contain the watch list and Discord delivery state.

New state directories and files created by SnapArchive use private POSIX permissions where supported. The app does not change permissions on existing folders, inherited Windows ACLs, or copied backups. Limit local access to the config, archive and backup disks. On Windows use NTFS permissions for the intended account; do not assume POSIX modes on Docker Desktop bind mounts will enforce Windows access.

The release checks use an explicit source manifest and inspect reachable Git history for common credential patterns and private paths. These are safeguards; review the exact Git diff and release ZIP as well.

Before public release, enable GitHub private vulnerability reporting and secret scanning where available. Until configured, no external reporting address is claimed. Do not post vulnerabilities containing credentials in a public issue.

Keep the reviewed yt-dlp pin; stream compatibility is intentionally fail-closed on a different dependency version. See architecture and limitations for transport boundaries.
