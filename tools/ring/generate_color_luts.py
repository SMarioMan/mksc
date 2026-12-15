#!/usr/bin/env python3
"""Generate 32,768-entry RGB555 -> RGB555 lookup tables for GBP and DS color profiles.

Bit-identical to mapGBP() and mapDS() previously computed at runtime in src/ringColor.c,
reducing full 512-color palette transforms from ~79,000 cycles to ~4,000 cycles (and
~1,500 cycles when dirty-checked).
"""
import argparse
import struct
from pathlib import Path

LIN_DS = (
    0, 0, 0, 1, 1, 2, 4, 6,
    8, 11, 14, 18, 23, 28, 34, 40,
    47, 55, 64, 73, 84, 95, 107, 120,
    133, 148, 163, 180, 197, 216, 235, 256,
)
ENC_DS = (
    0, 2, 3, 4, 5, 5, 6, 6, 6, 7, 7, 7, 8, 8, 8, 9,
    9, 9, 9, 10, 10, 10, 10, 10, 11, 11, 11, 11, 11, 12, 12, 12,
    12, 12, 12, 13, 13, 13, 13, 13, 13, 13, 14, 14, 14, 14, 14, 14,
    14, 15, 15, 15, 15, 15, 15, 15, 16, 16, 16, 16, 16, 16, 16, 16,
    17, 17, 17, 17, 17, 17, 17, 17, 17, 18, 18, 18, 18, 18, 18, 18,
    18, 18, 18, 19, 19, 19, 19, 19, 19, 19, 19, 19, 19, 20, 20, 20,
    20, 20, 20, 20, 20, 20, 20, 20, 21, 21, 21, 21, 21, 21, 21, 21,
    21, 21, 21, 22, 22, 22, 22, 22, 22, 22, 22, 22, 22, 22, 22, 23,
    23, 23, 23, 23, 23, 23, 23, 23, 23, 23, 23, 23, 24, 24, 24, 24,
    24, 24, 24, 24, 24, 24, 24, 24, 24, 25, 25, 25, 25, 25, 25, 25,
    25, 25, 25, 25, 25, 25, 25, 26, 26, 26, 26, 26, 26, 26, 26, 26,
    26, 26, 26, 26, 26, 26, 27, 27, 27, 27, 27, 27, 27, 27, 27, 27,
    27, 27, 27, 27, 27, 28, 28, 28, 28, 28, 28, 28, 28, 28, 28, 28,
    28, 28, 28, 28, 28, 29, 29, 29, 29, 29, 29, 29, 29, 29, 29, 29,
    29, 29, 29, 29, 29, 29, 30, 30, 30, 30, 30, 30, 30, 30, 30, 30,
    30, 30, 30, 30, 30, 30, 30, 30, 31, 31, 31, 31, 31, 31, 31, 31,
    31,
)

LIN_GBP = (
    0, 0, 0, 0, 1, 2, 3, 4,
    6, 8, 11, 15, 18, 23, 28, 34,
    41, 48, 56, 65, 75, 86, 98, 110,
    124, 139, 155, 172, 190, 209, 229, 251,
)
ENC_GBP = ENC_DS


def map_gbp(c: int) -> int:
    if c == 0:
        return 0
    r = LIN_GBP[c & 31]
    g = LIN_GBP[(c >> 5) & 31]
    b = LIN_GBP[(c >> 10) & 31]
    ro = (27 * r + 5 * g + 16) >> 5
    go = (5 * r + 54 * g + 5 * b + 32) >> 6
    bo = (5 * r + 9 * g + 50 * b + 32) >> 6
    return ENC_GBP[ro] | (ENC_GBP[go] << 5) | (ENC_GBP[bo] << 10)


def map_ds(c: int) -> int:
    if c == 0:
        return 0
    r = LIN_DS[c & 31]
    g = LIN_DS[(c >> 5) & 31]
    b = LIN_DS[(c >> 10) & 31]
    ro = (28 * r + 4 * g + 16) >> 5
    go = (2 * r + 30 * g + 16) >> 5
    bo = (2 * r + 4 * g + 26 * b + 16) >> 5
    return ENC_DS[ro] | (ENC_DS[go] << 5) | (ENC_DS[bo] << 10)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--output-dir', required=True, type=Path)
    a = p.parse_args()
    a.output_dir.mkdir(parents=True, exist_ok=True)
    gbp = struct.pack('<32768H', *(map_gbp(c) for c in range(32768)))
    ds = struct.pack('<32768H', *(map_ds(c) for c in range(32768)))
    for name, data in (('ringColorLutGBP.bin', gbp), ('ringColorLutDS.bin', ds)):
        out = a.output_dir / name
        if not out.exists() or out.read_bytes() != data:
            out.write_bytes(data)


if __name__ == '__main__':
    main()
