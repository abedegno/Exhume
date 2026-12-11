"""Create a BINOBJ-compatible 16-bit OMF object from user-supplied data.

    python3 profiles/turbo-pascal/tools/tpbinobj.py INPUT OUTPUT --symbol PublicName

This implements a single CODE segment, one public symbol at offset zero and
1024-byte LEDATA records, as used for linked BGI drivers. No vendor bytes ship
with Exhume. The supported input size is 0..65535 bytes; 64K BIG segments and
other historical BINOBJ variants are outside this writer's scope.
"""
from __future__ import annotations
import argparse
import hashlib
from pathlib import Path
import re
import struct


def binary_object(data: bytes, symbol: str) -> bytes:
    if not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]{0,254}', symbol):
        raise ValueError('Public symbol must be an ASCII identifier of 1..255 characters')
    if len(data) > 65535:
        raise ValueError('Binary input must fit a 16-bit segment (at most 65535 bytes)')
    name = symbol.upper().encode('ascii')

    def record(kind, body):
        raw = struct.pack('<BH', kind, len(body) + 1) + body
        return raw + bytes([(-sum(raw)) & 255])

    result = record(0x80, b'\x02::') + record(0x96, b'\0\x04CODE\0')
    result += record(0x98, b'\x28' + struct.pack('<H', len(data)) + b'\x02\x01\x01')
    result += record(0x90, b'\0\x01' + bytes([len(name)]) + name + b'\0\0\0')
    for offset in range(0, len(data), 1024):
        result += record(0xa0, b'\x01' + struct.pack('<H', offset) + data[offset:offset + 1024])
    return result + record(0x8a, b'\0')


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('input', type=Path)
    parser.add_argument('output', type=Path)
    parser.add_argument('--symbol', required=True)
    parser.add_argument('--sha256', help='Required SHA-256 of the generated object, if known')
    args = parser.parse_args(argv)
    try:
        result = binary_object(args.input.read_bytes(), args.symbol)
        digest = hashlib.sha256(result).hexdigest()
        if args.sha256 and digest != args.sha256.lower():
            raise ValueError('Generated object SHA-256 differs from the expected value')
        if args.input.resolve() == args.output.resolve():
            raise ValueError('Input and output must be different files')
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_bytes(result)
    except (OSError, ValueError) as error:
        parser.error(str(error))
    print(f'{args.output}: {len(result)} bytes; SHA-256 {digest}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
