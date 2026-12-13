#!/usr/bin/env python3
"""Generate authentic 64x48 (48-tile) 4bpp LZ77 art + 16-color palette for the Mirror Mode CC medallion.

Matches the exact visual language, cel-shading, disc palette, composition,
and chunky Mario Kart display lettering of the native 50cc/100cc/150cc badges,
with a faithful Mario Kart: Double Dash!! ornate golden wall mirror + eyes.
"""
import argparse
import math
from pathlib import Path

# 16-color GBA RGB555 palette:
# Exact native MKSC blue medallion disc colors (from _080B3D90) + warm
# cel-shaded gold/amber/crimson for the ornate mirror frame & MIRROR text,
# bright white/icy-cyan mirror glass, and emerald green crest gem.
PALETTE = [
    0x0000,  # 0 transparent
    0x7FFF,  # 1 pure white (mirror glass & eye shine)
    0x7FBD,  # 2 pale icy cyan (mirror sheen)
    0x7ED4,  # 3 soft sky blue (mirror glass lower reflection)
    0x5FFF,  # 4 bright cream-yellow (gold highlight & text top)
    0x1B7F,  # 5 vivid golden yellow (gold body & text main)
    0x021F,  # 6 rich warm orange (gold shade & text bottom bevel)
    0x00D8,  # 7 deep burnt orange-brown (gold deep shadow)
    0x1B64,  # 8 emerald green crest gem
    0xFFDD,  # 9 native MKSC disc bright cyan-white edge
    0xFF4D,  # 10 native MKSC disc bright cyan crescent
    0xFEEE,  # 11 native MKSC disc sky-blue transition
    0xFA4D,  # 12 native MKSC medallion body blue
    0x718A,  # 13 native MKSC medallion mid-shadow
    0x6507,  # 14 native MKSC medallion dark bevel / drop shadow
    0x4820,  # 15 native MKSC dark navy outline & Mario eyes
]

# Chunky, bold, playful Mario Kart display glyphs (11px tall, proportional widths,
# rounded corners & flared legs matching 50cc/100cc/150cc and MARIO GP lettering).
GLYPHS = {
    'M': [
        "111000111",
        "111101111",
        "111111111",
        "111111111",
        "111010111",
        "111010111",
        "111000111",
        "111000111",
        "111000111",
        "111000111",
        "111000111",
    ],
    'I': [
        "11111",
        "11111",
        "01110",
        "01110",
        "01110",
        "01110",
        "01110",
        "01110",
        "01110",
        "11111",
        "11111",
    ],
    'R': [
        "1111110",
        "1111111",
        "1110011",
        "1110011",
        "1111111",
        "1111110",
        "1111100",
        "1110110",
        "1110111",
        "1110011",
        "1110011",
    ],
    'O': [
        "01111100",
        "11111110",
        "11100111",
        "11100111",
        "11100111",
        "11100111",
        "11100111",
        "11100111",
        "11100111",
        "01111110",
        "00111100",
    ],
}

# Bold, chunky 34x31 ornate golden wall mirror faithful to Mario Kart: Double Dash!!
# Scrolled baroque corners that hug the curved frame, emerald crest gem on top,
# gleaming white/cyan glass, and two centered classic vertical Mario oval eyes.
MIRROR_SPRITE = [
    ".............OOOOOOOO.............",
    "...........OOHHGGGGHHBO...........",
    "....OOOO..OHGGEEEEEEGGHO..OOOO....",
    "...OHHGHBOHGHEEEEEEEGGABOHGHGBO...",
    "..OHHGGGGHHGGGGGGGGGGGGABHGGGABO..",
    "..OHGGAAHGGGGGGGGGGGGGGAAHGGGABO..",
    "..OHGGBOHHGGWWWWWWWWCCGGAAOHGABO..",
    "...OABBOAHGWWWWWWWWWWWCGAOOHGBO...",
    "....OO.OAHWWWWWWWWWWCWCCAO.OAO....",
    ".......OAGWWWWWWWWWCWWWCAO..O.....",
    ".......OAGWWWWWWWCWWWWWCBO........",
    ".......OAGWWWCWWWWWWWWWCBO........",
    ".......OAGWWCWKKKWWWKKKCBO........",
    ".......OAGWWCWKWKWWWKWWKBO........",
    ".......OAGWWCWKKKWWCKKKKBO........",
    ".......OAGWWCWKKKWWWKKKKBO........",
    ".......OAGWWWWKKKWWWKKKSBO........",
    ".......OAGWWWWWWWWWWWWCSBO........",
    ".......OAGWWWWWWWWWCCSSWBO........",
    ".......OAGWWWWWWWWCCSSWWBO........",
    "......OAHGWWWWWWWCCSSWWWBO........",
    ".....OHHGGWWWWWWCCSSWWWWBBO.......",
    "....OHHGGAAWWWWCCSSWWWWGGABO......",
    "...OHGGAAHGGSSWWWWWWWWGGABBO......",
    "...OHGGBOAHGGGGGGGGGGGGABOABO.....",
    "...OABBBOHHGGGGGGGGGGGGABBABO.....",
    "....OABBBHGGGGGGGGGGGGABBBBO......",
    ".....OOOOBHHGGGGGGGGAAABOOO.......",
    ".........OOBBBBBBBBBBBBOO.........",
]

SPRITE_MAP = {
    'O': 15, 'H': 4, 'G': 5, 'A': 6, 'B': 7,
    'E': 8, 'W': 1, 'C': 2, 'S': 3, 'K': 15,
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

    # 1. Exact native MKSC blue circular medallion disc (matching 50cc/100cc/150cc crescent & bevel)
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
            # Match native bright cyan left crescent & dark blue right bevel
            if nx < -0.58 or (r > 0.80 and (-0.75 * nx - 0.50 * ny) > 0.20):
                px[y][x] = 10
            elif r > 0.82 and (0.75 * nx + 0.50 * ny) > 0.35:
                px[y][x] = 14
            elif r > 0.78 and (0.75 * nx + 0.50 * ny) > 0.05:
                px[y][x] = 13
            elif nx < -0.42 and r > 0.68:
                px[y][x] = 11
            else:
                px[y][x] = 12

    # 2. Blit MKDD ornate wall mirror centered at x=15, y=4 with native-style drop shadow
    mx0, my0 = 15, 4
    sh = len(MIRROR_SPRITE)
    sw = len(MIRROR_SPRITE[0])
    for sy in range(sh):
        for sx in range(sw):
            if MIRROR_SPRITE[sy][sx] != '.':
                dx, dy = mx0 + sx + 3, my0 + sy + 2
                if 0 <= dx < w and 0 <= dy < h and px[dy][dx] in (10, 11, 12, 13):
                    px[dy][dx] = 14
    for sy in range(sh):
        for sx in range(sw):
            ch = MIRROR_SPRITE[sy][sx]
            if ch != '.':
                px[my0 + sy][mx0 + sx] = SPRITE_MAP[ch]

    # 3. Bold, chunky proportional "MIRROR" display text across bottom (rows 33..45),
    # with slight playful vertical stagger & cel-shaded 2-tone fill matching 50/100/150cc.
    word = "MIRROR"
    y_offsets = [0, 1, 0, 1, 0, 1]  # subtle Nintendo playful baseline bounce
    advances = [10, 6, 8, 8, 9, 7]
    total_w = sum(advances)  # 48px -> centered at x0 = 8
    text_mask = [[0] * w for _ in range(h)]
    text_row = [[0] * w for _ in range(h)]
    gx = (w - total_w) // 2
    y_base = 33
    for idx, ch in enumerate(word):
        g = GLYPHS[ch]
        gy = y_base + y_offsets[idx]
        for ry_i, row in enumerate(g):
            for rx_i, bit in enumerate(row):
                if bit == '1' and 0 <= gx + rx_i < w and 0 <= gy + ry_i < h:
                    text_mask[gy + ry_i][gx + rx_i] = 1
                    text_row[gy + ry_i][gx + rx_i] = ry_i
        gx += advances[idx]

    # Bold dark navy outline + 1px bottom-right drop shadow (tight, overlapping letters like 150cc)
    for y in range(1, h - 1):
        for x in range(1, w - 1):
            if text_mask[y][x]:
                continue
            if any(text_mask[y + dy][x + dx] for dy in (-1, 0, 1) for dx in (-1, 0, 1)):
                px[y][x] = 15
            elif y >= 2 and x >= 2 and text_mask[y - 2][x - 1]:
                px[y][x] = 15

    # Clean cel-shaded 3-tone Nintendo display fill (bright gold top, vivid yellow-gold body, warm orange bottom)
    for y in range(h):
        for x in range(w):
            if text_mask[y][x]:
                r = text_row[y][x]
                if r <= 1:
                    px[y][x] = 4  # crisp top highlight
                elif r <= 7:
                    px[y][x] = 5  # clean bold yellow-gold body
                else:
                    px[y][x] = 6  # warm orange bottom bevel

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
