"""Build source-only release ZIP from a clean licensed Git checkout; no publication."""
import argparse
import ast
import hashlib
from pathlib import Path
import subprocess
import sys
import re
import zipfile

from check_repository import ROOT, problems, tracked


def build(root, output):
    if not (root/'LICENSE').is_file():
        raise ValueError('Owner must choose and commit LICENSE before a public release artifact is built.')
    dirty=subprocess.run(['git','status','--porcelain','--untracked-files=normal'],cwd=root,capture_output=True,text=True,check=True)
    if dirty.stdout.strip(): raise ValueError('Release requires a clean committed working tree.')
    names=tracked(root)
    if 'LICENSE' not in names: raise ValueError('LICENSE must be tracked.')
    def committed(name):
        return subprocess.run(['git','show','HEAD:'+name],cwd=root,capture_output=True,check=True).stdout
    tree=ast.parse(committed('snaparchive/__init__.py').decode('utf-8'))
    versions=[node.value.value for node in tree.body if isinstance(node,ast.Assign)
              and any(isinstance(t,ast.Name) and t.id=='__version__' for t in node.targets)
              and isinstance(node.value,ast.Constant) and isinstance(node.value.value,str)]
    if len(versions)!=1 or not re.fullmatch(r'[0-9]+\.[0-9]+\.[0-9]+',versions[0]):
        raise ValueError('Committed application version is missing or invalid.')
    version=versions[0]
    output=Path(output).resolve();output.mkdir(parents=True,exist_ok=True)
    target=output/f'SnapArchive-{version}.zip'
    if target.exists(): raise FileExistsError(target)
    for name in names:
        path=root/name
        if path.is_symlink() or problems(name,committed(name)): raise ValueError('Unsafe release source member: '+name)
    try:
        with zipfile.ZipFile(target,'x',zipfile.ZIP_DEFLATED) as archive:
            for name in names: archive.writestr(f'SnapArchive-{version}/'+name,committed(name))
    except BaseException:
        target.unlink(missing_ok=True);raise
    digest=hashlib.sha256(target.read_bytes()).hexdigest()
    checksum=target.with_suffix('.sha256')
    checksum.write_text(digest+'  '+target.name+'\n',encoding='ascii')
    print(target)
    return target


def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--output',default='dist')
    args=parser.parse_args()
    try: build(ROOT,args.output)
    except (ValueError,OSError,subprocess.CalledProcessError) as error: print('STOP: '+str(error));return 1
    return 0


if __name__=='__main__': raise SystemExit(main())
