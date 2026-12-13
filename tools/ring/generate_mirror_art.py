#!/usr/bin/env python3
"""Convert 64x48 16-color indexed data/mirrorBadge.png into GBA 4bpp LZ77 + RGB555 palette."""
import argparse
from pathlib import Path
from PIL import Image


def lz77_compress(data: bytes) -> bytes:
    """Valid GBA BIOS LZ77 (type 0x10) compressor."""
    n = len(data)
    out = bytearray([0x10, n & 0xFF, (n >> 8) & 0xFF, (n >> 16) & 0xFF])
    pos = 0
    while pos < n:
        flag_pos = len(out)
        out.append(0)
        flags = 0
        for bit in range(7, -1, -1):
            if pos >= n:
                break
            best_len = 0
            best_disp = 0
            start = max(0, pos - 4096)
            max_len = min(18, n - pos)
            if max_len >= 3:
                for cand in range(pos - 1, start - 1, -1):
                    if data[cand] != data[pos]:
                        continue
                    l = 1
                    while l < max_len and data[cand + l] == data[pos + l]:
                        l += 1
                    if l > best_len:
                        best_len = l
                        best_disp = pos - cand - 1
                        if best_len == max_len:
                            break
            if best_len >= 3:
                flags |= 1 << bit
                out.append(((best_len - 3) << 4) | ((best_disp >> 8) & 0x0F))
                out.append(best_disp & 0xFF)
                pos += best_len
            else:
                out.append(data[pos])
                pos += 1
        out[flag_pos] = flags
    while len(out) & 3:
        out.append(0)
    return bytes(out)


def main():
    root = Path(__file__).resolve().parents[2]
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--input', type=Path, default=root / 'data' / 'mirrorBadge.png')
    p.add_argument('--output', type=Path, required=True)
    a = p.parse_args()

    img = Image.open(a.input)
    assert img.mode == 'P' and img.size == (64, 48), f'Expected 64x48 indexed PNG, got {img.mode} {img.size}'
    pal_rgb = img.getpalette()[:16 * 3]
    palette = [0]
    for i in range(1, 16):
        r, g, b = pal_rgb[i * 3:i * 3 + 3]
        palette.append(((r >> 3) & 31) | (((g >> 3) & 31) << 5) | (((b >> 3) & 31) << 10))

    px = img.load()
    raw = bytearray()
    for ty in range(6):
        for tx in range(8):
            for row in range(8):
                y = ty * 8 + row
                for col in range(0, 8, 2):
                    x = tx * 8 + col
                    raw.append((px[x, y] & 0x0F) | ((px[x + 1, y] & 0x0F) << 4))
    assert len(raw) == 1536
    comp = lz77_compress(bytes(raw))

    lines = [
        f'/* Generated from {a.input.name} by tools/ring/generate_mirror_art.py (64x48 4bpp LZ77 + RGB555). */',
        f'static const u8 sRingMirrorBadgeArt[{len(comp)}] ALIGNED(4) = {{',
    ]
    for i in range(0, len(comp), 16):
        lines.append('    ' + ', '.join(f'0x{b:02X}' for b in comp[i:i + 16]) + ',')
    lines.append('};')
    lines.append('static const u16 sRingMirrorBadgePalette[16] ALIGNED(4) = {')
    lines.append('    ' + ', '.join(f'0x{c:04X}' for c in palette) + ',')
    lines.append('};')

    a.output.parent.mkdir(parents=True, exist_ok=True)
    a.output.write_text('\n'.join(lines) + '\n')
    print(f'Encoded {a.input.name} ({len(comp)}B LZ77) -> {a.output}')


if __name__ == '__main__':
    main()
