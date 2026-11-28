# Security and private state

## Reporting a vulnerability

Open the repository's [Security → Advisories page](https://github.com/TheocritusHF/SnapArchive/security/advisories). If **Report a vulnerability** is available when signed in, use it to contact the maintainer privately. If it is unavailable, do not publish reproduction details; an ordinary issue may ask for a private contact route without describing the vulnerability. Include the affected version and a minimal synthetic example in a private report. Never attach credentials or archive data, even to that report.

## Sharing diagnostics

Do not put tokens, cookies, .env, production config, SQLite state, backups, media or raw private reports in issues or commits. Rotate a credential if it has been exposed; deleting a later commit is not enough.

The Discord API is a private bearer-authenticated internal service, not a public gallery endpoint. Default Compose publishes no API port. Do not forward 8765 to the Internet. Keep the shared API token separate from any Discord bot token.

For public issues, use `docker compose exec -T snaparchive python -m snaparchive support-report` from the running Docker project, or `python -m snaparchive support-report` for native installs. This allowlisted report excludes watched handles, paths, identifiers, environment values, and raw errors. Keep ordinary logs, `doctor`, `status`, backup manifests and media sidecars private unless you redact them yourself. Sidecars and pending archive records can contain source URLs and metadata, and backups can contain the watch list and Discord delivery state.

New state directories and files created by SnapArchive use private POSIX permissions where supported. The app does not change permissions on existing folders, inherited Windows ACLs, or copied backups. Limit local access to the config, archive and backup disks. On Windows use NTFS permissions for the intended account; do not assume POSIX modes on Docker Desktop bind mounts will enforce Windows access.

The release checks use an explicit source manifest and inspect reachable Git history for common credential patterns and private paths. These are safeguards; review the exact Git diff and release ZIP as well.

Keep the reviewed yt-dlp pin; stream compatibility is intentionally fail-closed on a different dependency version. See architecture and limitations for transport boundaries.
