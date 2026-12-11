"""Validate the captured EGALo (BIOS 0Eh, 640x200) palette oracle.

    python3 profiles/turbo-pascal/tools/tppalette.py profiles/turbo-pascal/examples/port-contracts/ega200-palette.csv

This decoder is deliberately mode-specific. Do not apply it to 350-line EGA
modes, whose intensity wiring differs. The CSV is driver readback, not output
from this conversion function.
"""
from __future__ import annotations
import argparse
import csv
from pathlib import Path


def egalo_rgb(value):
    if not isinstance(value, int) or not 0 <= value <= 63:
        raise ValueError('EGALo palette register input must be 0..63')
    intensity = 85 if value & 16 else 0
    red = (170 if value & 4 else 0) + intensity
    green = (170 if value & 2 else 0) + intensity
    blue = (170 if value & 1 else 0) + intensity
    if value & 0x17 == 6:
        green = 85
    return red, green, blue


def verify_oracle(path):
    rows = list(csv.reader(Path(path).read_text().splitlines()))
    if len(rows) != 66 or rows[0] != ['mode', '14'] or rows[1] != ['input', 'attribute', 'red', 'green', 'blue']:
        raise ValueError('Expected BIOS 0Eh, a palette header and all 64 inputs')
    seen = set()
    for row in rows[2:]:
        if len(row) != 5:
            raise ValueError('Malformed palette row')
        value, attribute, red, green, blue = map(int, row)
        if value in seen or value != attribute or not all(0 <= c <= 63 for c in [red, green, blue]):
            raise ValueError('Invalid palette input, attribute or DAC values')
        observed = tuple(c * 255 // 63 for c in (red, green, blue))
        if observed != egalo_rgb(value):
            raise ValueError(f'EGALo color mismatch at register input {value}')
        seen.add(value)
    if seen != set(range(64)):
        raise ValueError('Missing palette inputs')
    return len(seen)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('oracle', type=Path)
    args = parser.parse_args(argv)
    try:
        count = verify_oracle(args.oracle)
    except (ValueError, OSError) as error:
        parser.error(str(error))
    print(f'PASS: {count} palette inputs match the original EGALo driver readback')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
