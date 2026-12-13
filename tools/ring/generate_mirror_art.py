#!/usr/bin/env python3
"""Generate authentic 64x48 (48-tile) 4bpp LZ77 art + 16-color palette for the Mirror Mode CC medallion.

Matches the exact native 50cc/100cc/150cc blue circular disc, drop shadow,
and bold outlined typography, featuring a Mario Kart: Double Dash!!-inspired
ornate gold-framed hand mirror with glossy diagonal reflection streaks.
"""
import argparse
import math
from pathlib import Path
import struct

# 16-color GBA RGB555 palette:
# Matches the native 50cc/100cc/150cc blue medallion disc (indices 9..15) so
# all four CC medallions look cohesive, with a gold/amber mirror frame (4..7)
# and bright white/icy-cyan mirror glass + shine (1..3, 8).
PALETTE = [
    0x0000,  # 0 transparent
    0x7FFF,  # 1 pure white (mirror shine & highlight)
    0x7FBC,  # 2 pale icy cyan (mirror glass bright)
    0x7F14,  # 3 sky cyan (mirror glass mid)
    0x63DF,  # 4 bright gold highlight (frame & text top)
    0x22DF,  # 5 warm gold (frame & text mid)
    0x01FF,  # 6 rich amber-orange (frame shade & text lower)
    0x001B,  # 7 deep red-bronze (frame shadow & text bottom)
    0x7E4E,  # 8 deeper mirror glass shade
    0xFFDC,  # 9 native MKSC disc bright highlight
    0xFF4D,  # 10 native MKSC disc cyan rim
    0xFEEE,  # 11 native MKSC disc cyan-blue transition
    0xFA4D,  # 12 native MKSC medallion body blue
    0x718A,  # 13 native MKSC medallion mid-shadow
    0x6507,  # 14 native MKSC medallion dark bevel / drop shadow
    0x4820,  # 15 native MKSC dark navy outline
]

GLYPHS = {
    'M': [
        "1100011",
        "1110111",
        "1111111",
        "1101011",
        "1100011",
        "1100011",
        "1100011",
        "1100011",
        "1100011",
        "1100011",
    ],
    'I': [
        "1111111",
        "1111111",
        "0011100",
        "0011100",
        "0011100",
        "0011100",
        "0011100",
        "0011100",
        "1111111",
        "1111111",
    ],
    'R': [
        "1111110",
        "1111111",
        "1100011",
        "1100011",
        "1111110",
        "1111100",
        "1101110",
        "1100111",
        "1100011",
        "1100011",
    ],
    'O': [
        "0111110",
        "1111111",
        "1100011",
        "1100011",
        "1100011",
        "1100011",
        "1100011",
        "1100011",
        "1111111",
        "0111110",
    ],
}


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


def render_pixels():
    w, h = 64, 48
    px = [[0] * w for _ in range(h)]

    # 1. Exact native MKSC circular blue medallion disc (matches 50cc/100cc/150cc: rx=30.5, ry=30.5)
    cx, cy = 31.5, 23.5
    rx, ry = 30.5, 30.5
    for y in range(h):
        for x in range(w):
            nx = (x - cx) / rx
            ny = (y - cy) / ry
            r2 = nx * nx + ny * ny
            if r2 > 1.0:
                continue
            r = math.sqrt(r2)
            light = -0.65 * nx - 0.65 * ny
            if r > 0.80:
                if light > 0.15:
                    px[y][x] = 10
                elif light > -0.20:
                    px[y][x] = 11
                elif light > -0.50:
                    px[y][x] = 13
                else:
                    px[y][x] = 14
            else:
                if light > 0.45:
                    px[y][x] = 11
                elif light > -0.35:
                    px[y][x] = 12
                else:
                    px[y][x] = 13

    # 2. Mario Kart: Double Dash!!-inspired tilted ornate hand mirror (top-center)
    # Tilted ~-28 deg: oval mirror head centered at (34, 16), handle extending down-left to (19, 28)
    angle = math.radians(-28.0)
    ca, sa = math.cos(angle), math.sin(angle)
    mx, my = 34.5, 16.0
    # Classify every pixel: 0=none, 1=frame, 2=glass, 3=handle
    mirror_part = [[0] * w for _ in range(h)]
    for y in range(2, 34):
        for x in range(10, 56):
            dx = x - mx
            dy = y - my
            # Rotate into mirror-local coords (u along short axis, v along handle axis)
            u = dx * ca - dy * sa
            v = dx * sa + dy * ca
            # Oval mirror head: semi-axes a=11.5 (width), b=13.5 (height)
            e_outer = (u / 11.5) ** 2 + (v / 13.5) ** 2
            e_inner = (u / 8.0) ** 2 + (v / 9.8) ** 2
            if e_inner <= 1.0:
                mirror_part[y][x] = 2  # reflective glass
            elif e_outer <= 1.0:
                mirror_part[y][x] = 1  # ornate gold rim
            # Ornate handle extending along +v (down-left in screen space)
            elif 12.0 <= v <= 21.5:
                # Tapered handle with rounded pommel at v~20
                half_w = 2.6 if v < 18.0 else 3.4 - abs(v - 19.5) * 0.8
                if abs(u) <= max(1.2, half_w):
                    mirror_part[y][x] = 3

    # Cast subtle native-style drop shadow on the blue disc (+3px right, +2px down)
    for y in range(h):
        for x in range(w):
            sx, sy = x - 3, y - 2
            if 0 <= sx < w and 0 <= sy < h and mirror_part[sy][sx] and px[y][x] in (9, 10, 11, 12):
                px[y][x] = 14

    # 1px dark navy outline around the hand mirror
    for y in range(1, h - 1):
        for x in range(1, w - 1):
            if mirror_part[y][x]:
                continue
            if any(mirror_part[y + dy][x + dx] for dy in (-1, 0, 1) for dx in (-1, 0, 1)):
                px[y][x] = 15

    # Paint mirror rim, handle, and glossy glass with diagonal reflection streaks
    for y in range(h):
        for x in range(w):
            part = mirror_part[y][x]
            if part == 1 or part == 3:
                # Gold metallic shading (top-left lit)
                lit = (mx - x) * 0.5 + (my - y) * 0.7
                if lit > 5.0:
                    px[y][x] = 4
                elif lit > -1.0:
                    px[y][x] = 5
                elif lit > -7.0:
                    px[y][x] = 6
                else:
                    px[y][x] = 7
            elif part == 2:
                # Glossy mirror glass with two crisp diagonal white reflection bands
                diag = (x - mx) + (y - my)
                if -7.5 <= diag <= -4.5 or 0.5 <= diag <= 2.2:
                    px[y][x] = 1  # pure white reflection streak
                elif diag < -1.5:
                    px[y][x] = 2  # pale icy cyan
                elif diag < 5.5:
                    px[y][x] = 3  # sky cyan
                else:
                    px[y][x] = 8  # deeper reflective blue

    # Add a crisp 4-point sparkle on the upper-left mirror rim (classic Nintendo polish)
    sp_x, sp_y = 26, 9
    for dx, dy in ((0, 0), (-1, 0), (1, 0), (0, -1), (0, 1), (-2, 0), (2, 0), (0, -2), (0, 2)):
        px[sp_y + dy][sp_x + dx] = 1

    # 3. Bold "MIRROR" text across bottom (rows 33..42), matching 50cc/100cc/150cc typography
    word = "MIRROR"
    text_mask = [[0] * w for _ in range(h)]
    x0 = 8
    y0 = 33
    for idx, ch in enumerate(word):
        g = GLYPHS[ch]
        gx = x0 + idx * 8
        for ry_i, row in enumerate(g):
            for rx_i, bit in enumerate(row):
                if bit == '1' and 0 <= gx + rx_i < w and 0 <= y0 + ry_i < h:
                    text_mask[y0 + ry_i][gx + rx_i] = 1

    # 1px dark navy outline + drop shadow
    for y in range(1, h - 1):
        for x in range(1, w - 1):
            if text_mask[y][x]:
                continue
            if any(text_mask[y + dy][x + dx] for dy in (-1, 0, 1) for dx in (-1, 0, 1)):
                px[y][x] = 15
            elif y >= 2 and x >= 2 and text_mask[y - 2][x - 1]:
                px[y][x] = 15

    # Gleaming gold-to-amber gradient inside text (progression from 50cc pale -> 100cc gold -> 150cc red-orange -> MIRROR bright gold/white)
    grad = [1, 4, 4, 5, 5, 5, 6, 6, 7, 7]
    for y in range(y0, y0 + 10):
        c = grad[y - y0]
        for x in range(w):
            if text_mask[y][x]:
                px[y][x] = c

    return px


def to_4bpp_tiles(px) -> bytes:
    out = bytearray()
    for ty in range(6):
        for tx in range(8):
            for row in range(8):
                y = ty * 8 + row
                for col in range(0, 8, 2):
                    x = tx * 8 + col
                    out.append((px[y][x] & 0x0F) | ((px[y][x + 1] & 0x0F) << 4))
    assert len(out) == 1536
    return bytes(out)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--output', type=Path, required=True)
    p.add_argument('--preview', type=Path, default=None)
    a = p.parse_args()

    px = render_pixels()
    raw = to_4bpp_tiles(px)
    comp = lz77_compress(raw)

    lines = [
        '/* Generated by tools/ring/generate_mirror_art.py (64x48 4bpp LZ77 + RGB555 palette). */',
        f'static const u8 sRingMirrorBadgeArt[{len(comp)}] ALIGNED(4) = {{',
    ]
    for i in range(0, len(comp), 16):
        lines.append('    ' + ', '.join(f'0x{b:02X}' for b in comp[i:i + 16]) + ',')
    lines.append('};')
    lines.append('static const u16 sRingMirrorBadgePalette[16] ALIGNED(4) = {')
    lines.append('    ' + ', '.join(f'0x{c:04X}' for c in PALETTE) + ',')
    lines.append('};')

    a.output.parent.mkdir(parents=True, exist_ok=True)
    a.output.write_text('\n'.join(lines) + '\n')

    if a.preview:
        from PIL import Image
        img = Image.new('RGBA', (64, 48), (0, 0, 0, 0))
        for y in range(48):
            for x in range(64):
                ci = px[y][x]
                if ci == 0:
                    continue
                c = PALETTE[ci]
                r = ((c >> 0) & 31) * 255 // 31
                g = ((c >> 5) & 31) * 255 // 31
                b = ((c >> 10) & 31) * 255 // 31
                img.putpixel((x, y), (r, g, b, 255))
        img.resize((256, 192), Image.NEAREST).save(a.preview)
    print(f'Generated Mirror badge art ({len(comp)}B LZ77) to {a.output}')


if __name__ == '__main__':
    main()
