# Contributing

Use a separate checkout and temporary data. Never commit credentials, real profile page dumps, signed CDN URLs, archives, downloaded creator media or personal configuration. Use small synthetic fixtures and generated local media. Preserve stable keys, retained originals, one-writer locking, exact-owner checks and per-destination notification receipts.

Install Python 3.12, FFmpeg/ffprobe and Node 22 or 24. Install `requirements.txt` and install the local package with `python -m pip install --no-deps .`, then run:

```text
python tools/check_repository.py
python tools/run_checks.py
python tools/check_installed_cli.py
```

The full runner refuses missing media tools/dependencies and fails skipped Python tests. It runs Python and optional-bridge tests without real service requests. Dependency updates require reviewing internal transport compatibility and the generated-HLS plus blocked-URL tests.

Use a topic branch and a pull request. Describe the trigger, behavior, tests and compatibility risks. Do not lower quality approval thresholds or introduce destructive repair/retention behavior without an explicit design. Submit only changes you are authorized to share under the [MIT License](LICENSE) and disclose any third-party material and its terms.
