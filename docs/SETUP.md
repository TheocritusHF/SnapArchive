# Native setup and isolated testing

Docker is the primary deployment path. The tested native runtime is Python 3.12 with FFmpeg and ffprobe on PATH. The optional Discord bridge tests use Node 22 or 24. No gallery-dl installation is required.

On Windows, from this new checkout:

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\Setup.ps1
```

This creates `.venv` using Python 3.12 and never changes the system execution policy. Install FFmpeg separately and ensure `ffmpeg -version` and `ffprobe -version` succeed. Edit config.json, then use `.\.venv\Scripts\python.exe -m snaparchive doctor`, `probe USER`, `once --limit 3` and `watch`.

On Linux/macOS, use Python 3.12 to create `.venv`, install `requirements.txt`, install FFmpeg through the OS package manager and copy config.example.json to config.json. Run `python -m snaparchive --help` from the repository root. Relative archive_dir paths resolve against the config file, not the shell working directory.

Tests use temporary folders and synthetic pages/media. The HLS test hosts generated media on localhost with a test-only URL policy. Production URL checks remain HTTPS-only. Never point a test at the production data directory.

The 0.6.2 source also has Python install metadata. From an isolated checkout use `python -m pip install .`, then `snaparchive --version`. The archive CLI works outside the checkout when given an explicit `--config` path. Native CLI startup/shutdown was rehearsed on Linux with an empty localhost API service and temporary state, not on Windows. A bare archive-only configuration with no usernames is rejected clearly; configure a username or a private subscription host before watch mode.

Compose now includes a cheap health check with a ten-minute startup grace period. Docker health state does not automatically restart an unhealthy process; inspect logs/progress. Startup recovery can outlast the grace period for a very large or slow archive.
