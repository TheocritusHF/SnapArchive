---
name: Bug report
about: Report a reproducible SnapArchive problem without private data
title: ''
labels: bug
---

Version / Python or Docker / operating system:

Command or action:

Expected and observed behavior:

Share-safe support report and a reproduction with synthetic data if possible:

- Docker: `docker compose exec -T snaparchive python -m snaparchive support-report` (`docker compose run --rm --no-deps snaparchive python -m snaparchive support-report` if the worker is stopped).
- Native: `python -m snaparchive support-report`.

Do not upload `.env`, tokens, cookies, private config, database, backups, media, `doctor`/`status`, raw logs, pages, or signed URLs. For vulnerabilities use the [private reporting instructions](https://github.com/TheocritusHF/SnapArchive/blob/main/SECURITY.md).
