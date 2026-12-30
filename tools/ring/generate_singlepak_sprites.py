#!/usr/bin/env python3
"""Generate GBA BIOS LZ77-compressed 16 KiB Single-Pak kart sprite sheets at build time.

Reconstitutes the exact 32-sprite (16,384-byte) _0806FABC layout from data/characterTiles.bin
for all 8 characters (Mario, Luigi, Bowser, Toad, DK, Peach, Wario, Yoshi) so Single-Pak
can play as any character (not just Yoshi) with zero ROM assets committed to git.
"""
import argparse
import struct
from pathlib import Path


# Relative offsets inside each character's 0x16000-byte bank in data/characterTiles.bin
# matching the exact 32 x 512-byte sprite layout of stock _0806FABC (Yoshi).
SPRITE_OFFSETS = [
    0x00000, 0x00200, 0x00400, 0x00600,
    0x02000, 0x02200, 0x02400, 0x02600,
    0x04000, 0x04200, 0x04C00, 0x04E00,
    0x09000, 0x09200, 0x09400, 0x09600,
    0x0B000, 0x0B200, 0x0B400, 0x0B600,
    0x0C000, 0x0C200, 0x0C400, 0x0C600,
    0x11000, 0x11800, 0x12200, 0x13400,
    0x13C00, 0x14000, 0x14200, 0x14400,
]

CHAR_STRIDE = 0x16000


def lz77_compress_vram(data: bytes) -> bytes:
    """Fast GBA BIOS 0x10 LZ77 compressor (VRAM-safe: min distance >= 2)."""
    n = len(data)
    out = bytearray(struct.pack('<I', 0x10 | (n << 8)))
    # Hash table mapping 3-byte sequences to their most recent positions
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
                    for prev in reversed(cands[-16:]):
                        dist = pos - prev
                        if dist < 2 or dist > 4096:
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


def build_char_sheet(char_tiles: bytes, char_id: int) -> bytes:
    base = char_id * CHAR_STRIDE
    sheet = bytearray()
    for off in SPRITE_OFFSETS:
        chunk = char_tiles[base + off:base + off + 512]
        assert len(chunk) == 512
        sheet += chunk
    assert len(sheet) == 16384
    return bytes(sheet)


def build_per_frame_archive(char_tiles: bytes, char_id: int) -> bytes:
    """Build a 4-byte-aligned per-frame LZ77 archive for one character:
      u16 frameOff[19] (38B + 2B pad = 40B): offsets of 18 frames + total end
      Frames 0..5:   Mipmap 0 (64x64, 2048B each, 6 angles)
      Frames 6..11:  Mipmap 1 (32x32,  512B each, 6 angles)
      Frames 12..17: Mipmap 2 (16x16,  128B each, 6 angles)
    Each frame is a standalone GBA BIOS LZ77UnCompVram (0x10) stream, 4-byte aligned.
    """
    sheet = build_char_sheet(char_tiles, char_id)
    raw_frames = [sheet[i * 2048:(i + 1) * 2048] for i in range(6)]
    raw_frames += [sheet[0x3000 + i * 512:0x3000 + (i + 1) * 512] for i in range(6)]
    raw_frames += [sheet[0x3C00 + i * 128:0x3C00 + (i + 1) * 128] for i in range(6)]

    comp_frames = []
    for rf in raw_frames:
        c = lz77_compress_vram(rf)
        assert lz77_decompress(c) == rf, f'LZ77 round-trip failed for char {char_id}'
        assert (len(c) & 3) == 0
        comp_frames.append(c)

    header_size = 40  # 19 * u16 (38B) + 2B pad
    offs = []
    cur = header_size
    for c in comp_frames:
        offs.append(cur)
        cur += len(c)
    offs.append(cur)

    out = bytearray(struct.pack('<19HH', *offs, 0))
    for c in comp_frames:
        out += c
    return bytes(out)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--char-tiles', type=Path, default=Path('data/characterTiles.bin'))
    p.add_argument('--output', type=Path, required=True)
    args = p.parse_args()

    ct = args.char_tiles.read_bytes()
    args.output.mkdir(parents=True, exist_ok=True)

    inc_lines = [
        '.ifdef MKSC_RING',
        '    .section .rodata',
        '    .align 2',
        '    .global ring_singlePakFrameSheets',
        'ring_singlePakFrameSheets:',
    ]
    for ch in range(8):
        inc_lines.append(f'    .4byte ring_singlePakFrameSheet_{ch}')

    sizes = []
    for ch in range(8):
        blob = build_per_frame_archive(ct, ch)
        sizes.append(len(blob))
        out_file = args.output / f'singlepak-frames-{ch}.bin'
        if not out_file.exists() or out_file.read_bytes() != blob:
            out_file.write_bytes(blob)

    inc_lines += [
        '    .align 2',
        '    .global ring_singlePakFrameSizes',
        'ring_singlePakFrameSizes:',
    ]
    for sz in sizes:
        inc_lines.append(f'    .4byte {sz}')

    for ch in range(8):
        inc_lines += [
            '    .align 2',
            f'ring_singlePakFrameSheet_{ch}:',
            f'    .incbin "build-ring/singlepak-frames-{ch}.bin"',
        ]

    inc_lines += ['    .align 2', '.endif', '']
    inc_path = args.output / 'singlepak-chars.inc'
    inc_text = '\n'.join(inc_lines)
    if not inc_path.exists() or inc_path.read_text() != inc_text:
        inc_path.write_text(inc_text)
    print(f'Generated 8 per-frame Single-Pak full-res sheets: sizes={sizes} (total={sum(sizes)}B)')


if __name__ == '__main__':
    main()
