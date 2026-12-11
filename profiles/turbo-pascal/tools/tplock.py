"""Capture/verify hashes of user-supplied Borland compiler and support files.

    python3 profiles/turbo-pascal/tools/tplock.py capture --home TC --lock toolchain.lock.json --files TPC.EXE TURBO.TPL GRAPH.TPU EGAVGA.BGI
    python3 profiles/turbo-pascal/tools/tplock.py verify --home TC --lock toolchain.lock.json

Locks contain names and SHA-256 values only, never proprietary bytes. Capture
records supplied inputs; it does not establish that a compiler matches a target.
"""
from __future__ import annotations
import argparse
import hashlib
import json
from pathlib import Path
import re


def files_by_name(home):
    entries = {}
    for path in Path(home).iterdir():
        if path.is_file():
            name = path.name.upper()
            if name in entries:
                raise ValueError(f'Ambiguous case-insensitive toolchain filename: {name}')
            entries[name] = path
    return entries


def valid_name(name):
    if not isinstance(name, str) or not re.fullmatch(r'[A-Za-z0-9_]{1,8}\.[A-Za-z0-9_]{1,3}', name):
        raise ValueError(f'Expected a DOS 8.3 filename without directories: {name!r}')
    return name.upper()


def capture(home, names):
    entries = files_by_name(home)
    files = {}
    for name in names:
        name = valid_name(name)
        if name in files:
            raise ValueError(f'Duplicate toolchain lock filename: {name}')
        if name not in entries:
            raise ValueError(f'Missing toolchain file: {name}')
        files[name] = hashlib.sha256(entries[name].read_bytes()).hexdigest()
    if not files:
        raise ValueError('A toolchain lock must contain at least one file')
    return {'format': 1, 'files': dict(sorted(files.items()))}


def verify(home, lock):
    if not isinstance(lock, dict) or lock.get('format', 1) != 1:
        raise ValueError('Unsupported toolchain lock format')
    files = lock.get('files')
    if not isinstance(files, dict) or not files:
        raise ValueError('A toolchain lock must contain a nonempty files mapping')
    seen = set()
    for name, digest in files.items():
        upper = valid_name(name)
        if upper in seen or not isinstance(digest, str) or not re.fullmatch('[0-9a-fA-F]{64}', digest):
            raise ValueError(f'Invalid toolchain lock entry: {name}')
        seen.add(upper)
    observed = capture(home, list(files))
    for name, digest in files.items():
        if observed['files'][name.upper()] != digest.lower():
            raise ValueError(f'Toolchain SHA-256 mismatch: {name}')
    return observed


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=['capture', 'verify'])
    parser.add_argument('--home', required=True, type=Path)
    parser.add_argument('--lock', required=True, type=Path)
    parser.add_argument('--files', nargs='+', default=['TPC.EXE', 'TURBO.TPL'])
    args = parser.parse_args(argv)
    try:
        if args.command == 'capture':
            if args.lock.exists():
                raise ValueError('Lock already exists; review changes instead of overwriting it')
            data = capture(args.home, args.files)
            args.lock.parent.mkdir(parents=True, exist_ok=True)
            args.lock.write_text(json.dumps(data, indent=2) + '\n')
        else:
            verify(args.home, json.loads(args.lock.read_text()))
    except (OSError, ValueError) as error:
        parser.error(str(error))
    print(f'tplock: {args.command} passed: {args.lock}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
