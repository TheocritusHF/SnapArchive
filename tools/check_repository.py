"""Inspect tracked source paths and common secret patterns without printing values."""
import argparse
from pathlib import Path, PurePosixPath
import re
import subprocess

ROOT = Path(__file__).resolve().parents[1]
PATTERNS = [
    re.compile(rb'-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----'),
    re.compile(rb'\bgh[pousr]_[A-Za-z0-9]{30,}\b'),
    re.compile(rb'\bgithub_pat_[A-Za-z0-9_]{50,}\b'),
    re.compile(rb'https://(?:canary\.|ptb\.)?discord(?:app)?\.com/api/webhooks/\d{15,22}/[A-Za-z0-9_-]{25,}'),
    re.compile(rb'\b[MNO][A-Za-z0-9_-]{20,30}\.[A-Za-z0-9_-]{6}\.[A-Za-z0-9_-]{25,}\b'),
    re.compile(rb'\bAKIA[A-Z0-9]{16}\b'),
]


def tracked(root=ROOT):
    result = subprocess.run(['git', 'ls-files', '-z'], cwd=root, capture_output=True, check=True)
    return [name.decode('utf-8') for name in result.stdout.split(b'\0') if name]


def problems(name, raw):
    path = PurePosixPath(name)
    issues = []
    if (path.is_absolute() or '..' in path.parts or
        any(part in {'data', 'downloads', 'backups', '.venv', 'node_modules', '__pycache__', '.git'} for part in path.parts) or
        path.name in {'config.json','config.reference.json','cookies.txt','cookies.json','credentials.json','secrets.json'} or
        (path.name.startswith('.env') and path.name != '.env.example') or
        path.name in {'compose.override.yaml', 'compose.override.yml'} or
        re.search(r'\.(?:sqlite3?|db)(?:-(?:wal|shm|journal))?$',path.name,re.I) or
        path.suffix.lower() in {'.pem', '.key', '.pfx', '.p12', '.bundle', '.zip', '.pyc'}):
        issues.append('private/runtime/generated path')
    if len(raw)>2*1024*1024: issues.append('unexpected large source file')
    if any(pattern.search(raw) for pattern in PATTERNS): issues.append('credential pattern; inspect privately')
    return issues


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--staged',action='store_true',help='Inspect index bytes rather than working-tree bytes')
    args=parser.parse_args()
    failures=[]
    names=tracked()
    if not names: raise SystemExit('No tracked source files; stage the clean source first.')
    for name in names:
        path=ROOT/name
        if path.is_symlink():
            failures.append((name,['symbolic link not allowed in release source']));continue
        if args.staged:
            raw=subprocess.run(['git','show',':'+name],cwd=ROOT,capture_output=True,check=True).stdout
        else:
            raw=path.read_bytes()
        found=problems(name,raw)
        if found: failures.append((name,found))
    for name,found in failures: print(name+': '+', '.join(found))
    if failures: return 1
    print(f'PASS: {len(names)} tracked source files; no banned paths or matched credential patterns. Manual review still required.')
    return 0


if __name__=='__main__': raise SystemExit(main())
