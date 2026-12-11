"""Check LAYOUT.PAS output against explicit synthetic DOS-format bytes.

    python3 profiles/turbo-pascal/tools/tplayout.py /path/to/LAYOUT.DAT

The expected bytes are independent of host struct packing and of the compiler
used to build the Pascal fixture. This verifies only the example record, not
an arbitrary program's records or arithmetic semantics.
"""
import argparse
from pathlib import Path

EXPECTED = bytes.fromhex('0650415343414c00000000072efb04030201631415161718ff')


def verify_bytes(data):
    if data != EXPECTED:
        raise ValueError(f'Pascal layout fixture differs from the explicit 25-byte DOS record (got {len(data)} bytes)')


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('record', type=Path)
    args = parser.parse_args(argv)
    try:
        verify_bytes(args.record.read_bytes())
    except (OSError, ValueError) as error:
        parser.error(str(error))
    print('PASS: short string, integer widths, little endian, variant views and packed file record')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
