# Security and private state

Do not put tokens, cookies, .env, production config, SQLite state, backups, media or raw private reports in issues or commits. Rotate a credential if it has been exposed; deleting a later commit is not enough.

The Discord API is a private bearer-authenticated internal service, not a public gallery endpoint. Default Compose publishes no API port. Do not forward 8765 to the Internet. Keep the shared API token separate from any Discord bot token.

Inspect diagnostics before sharing. The repository scanner rejects common credential patterns and runtime paths; it is not a comprehensive secret detector. Review the exact Git diff and artifact member list too.

Before public release, enable GitHub private vulnerability reporting and secret scanning where available. Until configured, no external reporting address is claimed. Do not post vulnerabilities containing credentials in a public issue.

Keep the reviewed yt-dlp pin; stream compatibility is intentionally fail-closed on a different dependency version. See architecture and limitations for transport boundaries.
