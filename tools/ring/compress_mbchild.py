#!/usr/bin/env python3
"""Compress data/mbChild.bin[:0x35800] with GBA BIOS 0x10 LZ77 for RING=1 ROMs.

Stock Single-Pak DMA3 (0x8400D600 = 0xD600 words = 219,136 bytes = 0x35800)
copies only the first 0x35800 bytes of mbChild.bin into EWRAM 0x02002000..0x020377FF
(bytes 0x35800..0x38000 are trailing 0xFF padding). Compressing strictly the first
0x35800 bytes lets BIOS LZ77UnCompWram reproduce the exact EWRAM image while saving
~76 KiB of ROM space.
"""
import argparse
import struct
from pathlib import Path

MBCHILD_DMA_SIZE = 0x35800  # 0xD600 * 4 bytes


def lz77_compress_wram(data: bytes) -> bytes:
    """Fast GBA BIOS 0x10 LZ77 compressor (WRAM-safe: min distance >= 1)."""
    n = len(data)
    out = bytearray(struct.pack('<I', 0x10 | (n << 8)))
    buckets = {}
    pos = 0
    while pos < n:
        flag_pos = len(out)
        out.append(0)
        flags = 0
        for bit in range(7, -1, -1):
            if pos >= n:
                break
            best_len = 0
            best_dist = 0
            if pos + 3 <= n:
                key = data[pos:pos + 3]
                cands = buckets.get(key)
                if cands:
                    max_l = min(18, n - pos)
                    for prev in reversed(cands[-24:]):
                        dist = pos - prev
                        if dist > 4096:
                            break
                        if dist < 1:
                            continue
                        l = 3
                        while l < max_l and data[prev + l] == data[pos + l]:
                            l += 1
                        if l > best_len:
                            best_len = l
                            best_dist = dist
                            if l == max_l:
                                break
            if best_len >= 3:
                flags |= (1 << bit)
                d = best_dist - 1
                out.append(((best_len - 3) << 4) | (d >> 8))
                out.append(d & 0xFF)
                for k in range(best_len):
                    if pos + k + 3 <= n:
                        kk = data[pos + k:pos + k + 3]
                        buckets.setdefault(kk, []).append(pos + k)
                pos += best_len
            else:
                if pos + 3 <= n:
                    kk = data[pos:pos + 3]
                    buckets.setdefault(kk, []).append(pos)
                out.append(data[pos])
                pos += 1
        out[flag_pos] = flags
    while len(out) & 3:
        out.append(0)
    return bytes(out)


def lz77_decompress(buf: bytes) -> bytes:
    assert buf[0] == 0x10
    size = int.from_bytes(buf[1:4], 'little')
    out = bytearray()
    at = 4
    while len(out) < size:
        fl = buf[at]
        at += 1
        for bit in range(7, -1, -1):
            if fl & (1 << bit):
                l = (buf[at] >> 4) + 3
                d = (((buf[at] & 15) << 8) | buf[at + 1]) + 1
                at += 2
                for _ in range(l):
                    out.append(out[-d])
            else:
                out.append(buf[at])
                at += 1
            if len(out) >= size:
                break
    return bytes(out)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input', required=True, type=Path)
    parser.add_argument('--output', required=True, type=Path)
    args = parser.parse_args()

    raw = args.input.read_bytes()
    assert len(raw) >= MBCHILD_DMA_SIZE
    assert all(b == 0xFF for b in raw[MBCHILD_DMA_SIZE:]), 'Unexpected non-FF bytes past 0x35800 in mbChild.bin'
    payload = raw[:MBCHILD_DMA_SIZE]
    comp = lz77_compress_wram(payload)
    assert lz77_decompress(comp) == payload, 'mbChild LZ77 round-trip verification failed'

    args.output.parent.mkdir(parents=True, exist_ok=True)
    if not args.output.exists() or args.output.read_bytes() != comp:
        args.output.write_bytes(comp)
    print(f'Compressed mbChild.bin: {len(raw)} B -> {len(comp)} B (saved {len(raw) - len(comp)} B)')


if __name__ == '__main__':
    main()
