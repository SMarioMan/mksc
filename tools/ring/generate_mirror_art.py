#!/usr/bin/env python3
"""Generate authentic 64x48 (48-tile) 4bpp LZ77 art + 16-color palette for the Mirror Mode CC medallion.

Faithful to the official Mario Kart: Double Dash!! Mirror Mode emblem
(ornate golden framed wall mirror with scrolled corners, green top crest gem,
glossy white/sky-blue glass, and classic vertical Mario eyes), rendered on
MKSC's exact native blue circular medallion disc with drop shadow.
"""
import argparse
import math
from pathlib import Path

# 16-color GBA RGB555 palette:
# 0: transparent
# 1..3: glossy mirror glass (pure white, pale icy cyan, soft sky blue)
# 4..7: ornate gold frame & bold MIRROR text (bright gold highlight -> gold -> amber -> deep bronze)
# 8: emerald green crest gem (matching MKDD's green jewel on top of the mirror frame)
# 9..15: exact native MKSC blue medallion disc colors (from _080B3D90) + dark navy outline/eyes
PALETTE = [
    0x0000,  # 0 transparent
    0x7FFF,  # 1 pure white (mirror glass & eye shine)
    0x7FBD,  # 2 pale icy cyan (mirror sheen)
    0x7F14,  # 3 soft sky blue (mirror glass lower reflection)
    0x63FF,  # 4 bright pale gold highlight (frame & text top)
    0x235F,  # 5 vivid golden yellow (frame & text mid)
    0x021E,  # 6 rich warm orange-gold (frame shade & text lower)
    0x0116,  # 7 deep bronze-brown (frame shadow & text bottom)
    0x1B44,  # 8 emerald green gem on top crest
    0xFFDC,  # 9 native MKSC disc bright highlight
    0xFF4D,  # 10 native MKSC disc cyan rim
    0xFEEE,  # 11 native MKSC disc cyan-blue transition
    0xFA4D,  # 12 native MKSC medallion body blue
    0x718A,  # 13 native MKSC medallion mid-shadow
    0x6507,  # 14 native MKSC medallion dark bevel / drop shadow
    0x4820,  # 15 native MKSC dark navy outline & Mario eyes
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

# Hand-crafted 28x31 sprite for the MKDD ornate framed wall mirror with eyes.
# Legend:
#   '.' = transparent
#   'O' = dark outline (15)
#   'H' = bright gold highlight (4)
#   'G' = gold body (5)
#   'A' = amber gold shade (6)
#   'B' = deep bronze shadow (7)
#   'E' = emerald green crest gem (8)
#   'W' = pure white glass (1)
#   'C' = pale icy cyan sheen (2)
#   'S' = soft sky-blue reflection (3)
#   'K' = dark eye (15)
MIRROR_SPRITE = [
    "............OOOOOO............",
    "..........OOHHGGHHBO..........",
    "..OOOOO..OHHGEEEEGHBO..OOOOO..",
    ".OHHGGHBOHGGHEEEGGABBOHGGHGBO.",
    "OHHGGGGGGHGGGGGGGGGGABHGGGGABO",
    "OHGGAAHGGGGGGGGGGGGGGAAHGGGABO",
    ".OHGGBOHHWWWWWWWWWWCCAOOHGGABO",
    "..OABBOAHWWWWWWWWWCWCAOOHGGBO.",
    "...OO.OAHWWWWWWWWCWWCAOOABOO..",
    "......OAGWWWWWWWCWWWCAO..OO...",
    "......OAGWWWCWWWWWWWCBO.......",
    "......OAGWWCWWKKWWKKCBO.......",
    "......OAGWWCWWKWKWKWKBO.......",
    "......OAGWWCWWKKWCKKKBO.......",
    "......OAGWWCWWKKWWKKKBO.......",
    "......OAGWWWWKKWWKKWSBO.......",
    "......OAGWWWWWWWWWWCSBO.......",
    "......OAGWWWWWWWCCSSWBO.......",
    "......OAGWWWWWWCCSSWWBO.......",
    "......OAGWWWWWCCSSWWWBO.......",
    ".....OAHGWWWWCSSWWWWWBBO......",
    "....OHHGGWWWCSSWWWWWWGABO.....",
    "...OHGGAAHSSWWWWWWWWGGABBO....",
    "...OHGGBOAHGGGGGGGGGGABOABO...",
    "...OABBBOHHGGGGGGGGGGABBABO...",
    "....OABBBHGGGGGGGGGGABBBBO....",
    ".....OOOOBHGGGGGGGGABOOOO.....",
    ".........OOBBBBBBBBOO.........",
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

    # 1. Exact native MKSC circular blue medallion disc (rx=30.5, ry=30.5)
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

    # 2. Blit MKDD ornate wall mirror centered at x=17, y=4 with native-style drop shadow
    mx0, my0 = 17, 4
    sh = len(MIRROR_SPRITE)
    sw = len(MIRROR_SPRITE[0])
    # Drop shadow (+3px right, +2px down) on disc pixels
    for sy in range(sh):
        for sx in range(sw):
            if MIRROR_SPRITE[sy][sx] != '.':
                dx, dy = mx0 + sx + 3, my0 + sy + 2
                if 0 <= dx < w and 0 <= dy < h and px[dy][dx] in (10, 11, 12, 13):
                    px[dy][dx] = 14
    # Foreground mirror sprite
    for sy in range(sh):
        for sx in range(sw):
            ch = MIRROR_SPRITE[sy][sx]
            if ch != '.':
                px[my0 + sy][mx0 + sx] = SPRITE_MAP[ch]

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

    # Warm yellow -> gold -> orange gradient matching MKDD's MIRROR logo and MKSC's CC text
    grad = [4, 4, 5, 5, 5, 6, 6, 6, 7, 7]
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
