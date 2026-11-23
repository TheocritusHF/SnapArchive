"""Inspect tracked source paths and common secret patterns without printing values."""
import argparse
from pathlib import Path, PurePosixPath
import re
import subprocess

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = 'release-files.txt'
JSON_FILES = {'config.example.json', 'integrations/discord/package.json'}
YAML_FILES = {'compose.yaml', '.github/dependabot.yml', '.github/workflows/checks.yml', '.github/workflows/package.yml'}
PLAIN_FILES = {'.dockerignore','.gitattributes','.gitignore','Dockerfile','LICENSE'}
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
        path.name in {'compose.override.yaml', 'compose.override.yml', 'docker-compose.override.yaml', 'docker-compose.override.yml'} or
        re.search(r'\.(?:sqlite3?|db)(?:-(?:wal|shm|journal))?$',path.name,re.I) or
        path.suffix.lower() in {'.pem', '.key', '.pfx', '.p12', '.bundle', '.zip', '.pyc'}):
        issues.append('private/runtime/generated path')
    if len(raw)>2*1024*1024: issues.append('unexpected large source file')
    if any(pattern.search(raw) for pattern in PATTERNS): issues.append('credential pattern; inspect privately')
    return issues


def source_type(name, raw):
    path = PurePosixPath(name)
    if (name not in PLAIN_FILES | JSON_FILES | YAML_FILES
            and path.suffix.lower() not in {'.md','.py','.mjs','.js','.ps1','.toml','.txt'}):
        return ['unapproved release file type']
    try:
        if '\x00' in raw.decode('utf-8'):
            return ['binary contents in a release source file']
    except UnicodeDecodeError:
        return ['non-UTF-8 contents in a release source file']
    return []


def manifest_problems(names, raw):
    listed = raw.decode('utf-8').splitlines()
    if listed != sorted(set(listed)) or MANIFEST not in listed:
        return ['release-files.txt must be sorted, unique and list itself']
    missing = sorted(set(listed)-set(names))
    unexpected = sorted(set(names)-set(listed))
    return ([f'unlisted tracked file: {name}' for name in unexpected]
            + [f'manifest lists a missing file: {name}' for name in missing])


def git_bytes(root,*args):
    return subprocess.run(['git',*args],cwd=root,capture_output=True,check=True).stdout


def audit_history(root=ROOT):
    if git_bytes(root,'rev-parse','--is-shallow-repository').strip()!=b'false':
        raise ValueError('History audit requires a full Git checkout')
    refs=git_bytes(root,'rev-list','--all','HEAD').split()
    seen=set()
    findings=[]
    for commit in refs:
        for entry in git_bytes(root,'ls-tree','-rz',commit.decode()).split(b'\x00'):
            if not entry:
                continue
            fields,name=entry.split(b'\t',1)
            mode,kind,oid=fields.split()
            if (name,oid) in seen:
                continue
            seen.add((name,oid))
            name=name.decode('utf-8')
            if mode not in {b'100644',b'100755'} or kind!=b'blob':
                issues=['unexpected Git file type']
            else:
                blob=git_bytes(root,'cat-file','blob',oid.decode())
                issues=problems(name,blob)+source_type(name,blob)
            if issues:
                findings.append((f'{commit.decode()[:12]}:{name}',issues))
    return len(refs),len(seen),findings


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--staged',action='store_true',help='Inspect index bytes rather than working-tree bytes')
    parser.add_argument('--history',action='store_true',help='Also inspect every locally reachable Git commit')
    args=parser.parse_args()
    failures=[]
    names=tracked()
    if not names: raise SystemExit('No tracked source files; stage the clean source first.')
    def read(name):
        return git_bytes(ROOT,'show',':'+name) if args.staged else (ROOT/name).read_bytes()
    if MANIFEST not in names:
        failures.append((MANIFEST,['tracked release manifest is missing']))
    else:
        failures.extend((MANIFEST,[issue]) for issue in manifest_problems(names,read(MANIFEST)))
    for name in names:
        path=ROOT/name
        if path.is_symlink():
            failures.append((name,['symbolic link not allowed in release source']));continue
        raw=read(name)
        found=problems(name,raw)+source_type(name,raw)
        if found: failures.append((name,found))
    if args.history:
        try:
            commits,pairs,historical=audit_history()
            failures.extend(historical)
            print(f'History reviewed: {commits} commits, {pairs} distinct path/blob entries.')
        except ValueError as error:
            failures.append(('history',[str(error)]))
    for name,found in failures: print(name+': '+', '.join(found))
    if failures: return 1
    print(f'PASS: {len(names)} tracked source files; no banned paths or matched credential patterns. Manual review still required.')
    return 0


if __name__=='__main__': raise SystemExit(main())
