#!/usr/bin/env python3
"""Generate 8-bpp player labels, native balloon silhouettes and minimap dots.

Labels, dots and balloon bodies/outlines use only nonzero multiples of 16.
Those OBJ palette entries are transparent in every native 4-bpp sprite, leaving
kart palettes intact. Balloons (Battle only) also index the native balloon
palette that Battle keeps in OBJ bank 1 (entries 17..31) for native shading.
"""
import argparse
import ast
import hashlib
from pathlib import Path
import struct

root = Path(__file__).resolve().parents[2]
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('--rom', type=Path, default=root / 'baserom.gba')
parser.add_argument('--output', type=Path, default=root / 'build-ring' / 'ringIdentityArt.h')
args = parser.parse_args()
rom = args.rom.read_bytes()
assert hashlib.sha1(rom).hexdigest() == '9d327c030c3e2d9007990518594f70c3340ac56f'
font_tree = ast.parse((Path(__file__).parent / 'font.py').read_text())
font_node = next(node.value for node in font_tree.body if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == 'rows' for t in node.targets))
font = {ast.literal_eval(key): ast.literal_eval(value) for key, value in zip(font_node.keys, font_node.values) if isinstance(value, ast.List)}

def lz(offset):
    size = int.from_bytes(rom[offset+1:offset+4], 'little')
    assert rom[offset] == 0x10
    result, offset = bytearray(), offset + 4
    while len(result) < size:
        flags = rom[offset]; offset += 1
        for bit in range(7, -1, -1):
            if len(result) >= size:break
            if flags & (1 << bit):
                a,b=rom[offset:offset+2];offset+=2
                for _ in range((a>>4)+3):result.append(result[-(((a&15)<<8|b)+1)])
            else:result.append(rom[offset]);offset+=1
    assert len(result)==size
    return result

native = lz(0x6D06C)[0x200:0x280]
# Native 16x16 world balloon (tile 0x9C, OBJ palette bank 4):
# 2 inner rim/halo, 3 lit body, 4 shaded body, 5 white glint, 7 knot, 14 white outline/string.
used = {native[i] >> s & 15 for i in range(len(native)) for s in (0, 4)} - {0}
assert used == {2, 3, 4, 5, 7, 14}, used

hud_native = lz(0x6D12C)[0x100:0x140]
hud_used = {hud_native[i] >> s & 15 for i in range(len(hud_native)) for s in (0, 4)} - {0}
assert hud_used == {1, 2, 9, 11, 12, 15}, hud_used

# Palette-zero slots for P2..P8 shaded crescent & knot (world) / outline (HUD);
# 160 stays black (label shadow, P8).
BALLOON_OUTLINE_SLOTS = [None, 144, 176, 192, 208, 224, 240, 160]

def tiled(pixels):
    height,width=len(pixels),len(pixels[0])
    return bytes(pixels[y+row][x+col] for y in range(0,height,8) for x in range(0,width,8) for row in range(8) for col in range(8))

markers=[]
for player in range(8):
    pixels=[[0]*16 for _ in range(8)]
    for start,letter in ((2,'P'),(8,str(player+1))):
        for y,row in enumerate(font[letter]):
            for x,bit in enumerate(row):
                if bit=='1' and y+1<8 and start+x+1<16:pixels[y+1][start+x+1]=160
        for y,row in enumerate(font[letter]):
            for x,bit in enumerate(row):
                if bit=='1':pixels[y][start+x]=16*(player+1)
    markers.append(tiled(pixels))

balloons=[]
for player in range(8):
    # Battle uses the native 16x16 world balloon sprite with OBJ palette bank 4.
    # An 8-bpp sprite can index bank 4 directly via (64 + native index).
    # P1 is 100% pixel- and palette-identical to the native red world balloon.
    # P2..P8 preserve the native crisp white outer rim/string (64+14) and white
    # specular glint (64+5), while recoloring the body (16*(p+1)) and shaded
    # lower-right crescent/knot (spare palette-zero slot).
    shade = BALLOON_OUTLINE_SLOTS[player]
    pixels=[[0]*16 for _ in range(16)]
    for y in range(16):
        for x in range(16):
            tx, ty = x // 8, y // 8
            pixel = native[(ty*2+tx)*32 + (y&7)*4 + (x&7)//2] >> ((x&1)*4) & 15
            if not pixel: continue
            if player == 0: pixels[y][x] = 64 + pixel
            elif pixel in (5, 14): pixels[y][x] = 64 + pixel
            elif pixel in (2, 3): pixels[y][x] = 16 * (player + 1)
            else: pixels[y][x] = shade
    balloons.append(tiled(pixels))

hud_balloons=[]
for player in range(8):
    # HUD balloon icons (8x16, OBJ palette bank 1) stay distinct from world balloons.
    outline = BALLOON_OUTLINE_SLOTS[player]
    pixels=[[0]*8 for _ in range(16)]
    for y in range(16):
        for x in range(8):
            pixel = hud_native[(y//8)*32+(y&7)*4+x//2] >> ((x&1)*4) & 15
            if not pixel: continue
            if player == 0: pixels[y][x] = 16 + pixel
            elif pixel in (1, 2): pixels[y][x] = 16 + 1
            elif pixel == 15: pixels[y][x] = 16 + 15
            elif pixel == 12: pixels[y][x] = outline
            else: pixels[y][x] = 16 * (player + 1)
    hud_balloons.append(tiled(pixels))

dots=[]
for player in range(8):
    pixels=[[0]*8 for _ in range(8)]
    for y in range(2):
        for x in range(2):pixels[y][x]=16*(player+1)
    dots.append(tiled(pixels))

def emit_array(text, name, count, group, label):
    text.append(f'static const u16 {name}[8][{count}] ALIGNED(4) = {{')
    for idx, data in enumerate(group):
        text.append(f'    {{ /* {label} {idx+1} */')
        words = struct.unpack('<' + 'H' * (len(data) // 2), data)
        assert len(words) == count
        for offset in range(0, len(words), 8):
            text.append('        ' + ','.join(f'0x{word:04X}' for word in words[offset:offset+8]) + ',')
        text.append('    },')
    text.append('};')

text=['/* Generated by tools/ring/generate_identity_art.py; 8-bpp, tile order. */']
emit_array(text, 'sIdentityMarkerArt', 64, markers, 'P')
emit_array(text, 'sIdentityBalloonArt', 128, balloons, 'world balloon')
emit_array(text, 'sIdentityHudArt', 64, hud_balloons, 'hud balloon')
emit_array(text, 'sIdentityDotArt', 32, dots, 'dot')
text.append('static const u16* const sIdentityArt[32] = {')
text.append('    ' + ','.join(f'sIdentityMarkerArt[{i}]' for i in range(8)) + ',')
text.append('    ' + ','.join(f'sIdentityBalloonArt[{i}]' for i in range(8)) + ',')
text.append('    ' + ','.join(f'sIdentityHudArt[{i}]' for i in range(8)) + ',')
text.append('    ' + ','.join(f'sIdentityDotArt[{i}]' for i in range(8)) + ',')
text.append('};')
args.output.parent.mkdir(parents=True, exist_ok=True)
args.output.write_text('\n'.join(text)+'\n')
print(f'Generated 32 identity graphics (16x16 world balloons + 8x16 HUD icons) to {args.output}')
