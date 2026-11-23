"""Create private state without changing permissions on existing files."""
import os
from pathlib import Path
import re


def private_dir(path, *, exist_ok=True):
    path = Path(path)
    if not path.parent.exists():
        private_dir(path.parent)
    path.mkdir(mode=0o700, exist_ok=exist_ok)
    return path


def private_open(path, mode):
    def opener(name, flags):
        return os.open(name, flags | getattr(os, 'O_NOFOLLOW', 0), 0o600)
    return open(path, mode, opener=opener)


def ensure_private_file(path):
    try:
        with private_open(path, 'xb'):
            pass
    except FileExistsError:
        pass


def redact_error(value):
    value = re.sub(r'https?://[^\s"\']+', '[URL omitted]', str(value), flags=re.IGNORECASE)
    value = re.sub(r'\b(?:Bearer\s+|(?:SNAPARCHIVE_API_TOKEN|SNAPARCHIVE_DISCORD_WEBHOOK|DISCORD_TOKEN|GITHUB_TOKEN|Authorization)\s*[:=]\s*(?:["\']?Bearer\s+)?["\']?)[^\s,;"\']+',
                   '[credential omitted]', value, flags=re.IGNORECASE)
    value = re.sub(r'\b(?:gh[pousr]_[A-Za-z0-9_]{20,}|github_pat_[A-Za-z0-9_]{30,}|[MNO][A-Za-z0-9_-]{20,30}\.[A-Za-z0-9_-]{6}\.[A-Za-z0-9_-]{25,})\b',
                   '[credential omitted]', value)
    return value[:500]
