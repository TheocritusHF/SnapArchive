"""Run the complete offline/localhost suite; missing tools or skipped tests fail."""
import importlib.util
from pathlib import Path
import shutil
import subprocess
import sys
import unittest

ROOT=Path(__file__).resolve().parents[1]


def main():
    missing=[name for name in ['ffmpeg','ffprobe','node'] if not shutil.which(name)]
    if not importlib.util.find_spec('yt_dlp'): missing.append('yt_dlp')
    if missing: raise SystemExit('Missing full-suite dependencies: '+', '.join(missing))
    sys.path.insert(0,str(ROOT))
    sys.path.insert(0,str(ROOT/'tests'))
    suite=unittest.defaultTestLoader.discover(str(ROOT/'tests'))
    result=unittest.TextTestRunner(verbosity=1).run(suite)
    if not result.wasSuccessful() or result.skipped:
        print('Full validation fails if any test is skipped.')
        return 1
    files=sorted((ROOT/'integrations/discord/test').glob('*.test.mjs'))
    return subprocess.run(['node','--test',*[str(path) for path in files]],cwd=ROOT).returncode


if __name__=='__main__': raise SystemExit(main())
