"""Build source-only release ZIP from a clean licensed Git checkout; no publication."""
import argparse
import ast
import hashlib
from pathlib import Path
import subprocess
import re
import zipfile

from check_repository import MANIFEST, ROOT, git_bytes, manifest_problems, problems, source_type


def release_sources(root):
    members={}
    for row in git_bytes(root,'ls-tree','-rz','HEAD').split(b'\x00'):
        if not row:
            continue
        header,name=row.split(b'\t',1)
        mode,kind,oid=header.split()
        name=name.decode('utf-8')
        if mode not in {b'100644',b'100755'} or kind!=b'blob':
            raise ValueError('Unsafe Git release member: '+name)
        raw=git_bytes(root,'cat-file','blob',oid.decode())
        if problems(name,raw) or source_type(name,raw):
            raise ValueError('Unsafe release source member: '+name)
        members[name]=(int(mode,8),raw)
    if 'LICENSE' not in members:
        raise ValueError('LICENSE must be tracked.')
    if MANIFEST not in members:
        raise ValueError('Release requires committed release-files.txt.')
    manifest_issues=manifest_problems(members,members[MANIFEST][1])
    if manifest_issues:
        raise ValueError('Release manifest differs from committed paths: '+ '; '.join(manifest_issues))
    if 'snaparchive/__init__.py' not in members:
        raise ValueError('Application version source is missing.')
    tree=ast.parse(members['snaparchive/__init__.py'][1].decode('utf-8'))
    versions=[node.value.value for node in tree.body if isinstance(node,ast.Assign)
              and any(isinstance(t,ast.Name) and t.id=='__version__' for t in node.targets)
              and isinstance(node.value,ast.Constant) and isinstance(node.value.value,str)]
    if len(versions)!=1 or not re.fullmatch(r'[0-9]+\.[0-9]+\.[0-9]+',versions[0]):
        raise ValueError('Committed application version is missing or invalid.')
    return versions[0],members


def file_digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream,'sha256').hexdigest()


def build(root, output):
    if not (root/'LICENSE').is_file():
        raise ValueError('Owner must choose and commit LICENSE before a public release artifact is built.')
    if git_bytes(root,'status','--porcelain','--untracked-files=normal').strip():
        raise ValueError('Release requires a clean committed working tree.')
    version,members=release_sources(root)
    output=Path(output).resolve();output.mkdir(parents=True,exist_ok=True)
    target=output/f'SnapArchive-{version}.zip'
    if target.exists(): raise FileExistsError(target)
    try:
        with zipfile.ZipFile(target,'x',zipfile.ZIP_DEFLATED) as archive:
            for name,(mode,raw) in sorted(members.items()):
                entry=zipfile.ZipInfo(f'SnapArchive-{version}/'+name)
                entry.create_system=3
                entry.external_attr=mode << 16
                archive.writestr(entry,raw,compress_type=zipfile.ZIP_DEFLATED)
    except BaseException:
        target.unlink(missing_ok=True);raise
    digest=file_digest(target)
    checksum=target.with_suffix('.sha256')
    checksum.write_bytes(f'{digest}  {target.name}\n'.encode('ascii'))
    print(target)
    return target


def verify(root, target):
    target=Path(target)
    version,members=release_sources(root)
    if target.name!=f'SnapArchive-{version}.zip':
        raise ValueError('Source ZIP name does not match the checked-out version.')
    digest=file_digest(target)
    if target.with_suffix('.sha256').read_text('ascii').split()!=[digest,target.name]:
        raise ValueError('Source ZIP checksum does not match its sidecar.')
    expected={f'SnapArchive-{version}/'+n:data for n,(_,data) in members.items()}
    with zipfile.ZipFile(target) as archive:
        if sorted(archive.namelist())!=sorted(expected):
            raise ValueError('Source ZIP has missing, unexpected or duplicate member names.')
        for entry in archive.infolist():
            raw=expected[entry.filename]
            if entry.file_size!=len(raw) or archive.read(entry)!=raw:
                raise ValueError('Source ZIP differs from committed member: '+entry.filename)
    return len(expected),digest


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    mode=parser.add_mutually_exclusive_group()
    mode.add_argument('--output',default='dist')
    mode.add_argument('--verify',metavar='SOURCE_ZIP',help='Verify ZIP and sibling checksum against the current Git commit')
    args=parser.parse_args()
    try:
        if args.verify:
            count,digest=verify(ROOT,args.verify)
            print(f'PASS: {count} committed files matched; SHA-256 {digest}')
        else:
            build(ROOT,args.output)
    except (ValueError,OSError,SyntaxError,zipfile.BadZipFile,subprocess.CalledProcessError) as error:
        print('STOP: '+str(error));return 1
    return 0


if __name__=='__main__': raise SystemExit(main())
