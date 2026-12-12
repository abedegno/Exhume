"""Closed current input snapshots and project-relative paths for JVM builds."""
import hashlib,json
from pathlib import Path,PurePosixPath


def sha(data):return hashlib.sha256(data).hexdigest()


def regular(path):
    path=Path(path)
    if path.is_symlink() or not path.is_file():raise ValueError('Expected regular file: '+str(path))
    return path.read_bytes()


def local(root,name):
    if not isinstance(name,str) or not name or any(c in name for c in ['\\','\0']) or PurePosixPath(name).is_absolute() or any(p in {'','.','..'} for p in name.split('/')):raise ValueError('Unsafe project path')
    path=Path(root)/name
    for parent in [path,*path.parents]:
        if parent==root:break
        if parent.is_symlink():raise ValueError('Linked project path')
    return path


def tree(path):
    path=Path(path)
    if path.is_symlink():raise ValueError('Linked input tree')
    if path.is_file():return {path:regular(path)}
    if not path.is_dir():raise ValueError('Missing input tree: '+str(path))
    result={}
    for p in path.rglob('*'):
        if p.is_symlink():raise ValueError('Linked input')
        if p.is_file():result[p]=regular(p)
        elif not p.is_dir():raise ValueError('Special input')
    return result


def pin_path(row):
    if not isinstance(row,dict) or set(row)!={'path','sha256'} or not isinstance(row['path'],str):raise ValueError('Expected file path and sha256 pin')
    path=Path(row['path'])
    if not path.is_absolute() or path.is_symlink():raise ValueError('Pinned paths must be absolute regular files')
    return path.resolve()


def verify_pin(row):
    path=pin_path(row)
    if sha(regular(path))!=row['sha256']:raise ValueError('Pinned input changed: '+str(path))
    return path


def atomic(path,data):
    temporary=path.with_name(path.name+'.tmp');created=False
    try:
        with temporary.open('xb') as out:
            created=True;out.write(data)
        temporary.replace(path)
    finally:
        if created:temporary.unlink(missing_ok=True)
