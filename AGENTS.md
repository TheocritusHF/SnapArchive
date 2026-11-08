# SnapArchive development

Work in a separate source checkout with temporary data. Preserve stable media identity, retained originals, the single-writer lock, metadata separation and per-destination notification receipts. Use synthetic fixtures and generated local media in tests; do not send real Discord messages as part of ordinary checks.

Keep archive-only operation independent of Discord/TikTok. Respect the reviewed yt-dlp pin; transport changes need the real local HLS and blocked-destination tests. Never commit personal configuration, database journals, tokens, cookies, downloaded media or raw public-page captures.

Run `python tools/check_repository.py` after staging intended source and `python tools/run_checks.py` with the documented dependencies. Record unavailable Windows/Docker/live checks honestly. Use a feature branch for further work; production folders are not a development checkout.

The project license has not been selected. Keep the public-release license decision explicit. Git preparation does not deploy changes or publish releases.
