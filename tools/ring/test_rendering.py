#!/usr/bin/env python3
"""Check consecutive BIOS-backed frames, including eight karts in one view.

Stationary Vs. preserves the eight-place grid so natural occlusion/movement
cannot masquerade as flicker. The native character menu checks the native local cursor
while its background animates. All interaction uses the hardware keypad.
"""
import argparse
import csv
import hashlib
import json
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).parent))
from ringsyms import ring_state_addr, runner_symbol_args, color_profiles
import subprocess

p = argparse.ArgumentParser(description=__doc__)
for name in ('runner', 'rom', 'bios', 'results'):
    p.add_argument('--' + name, required=True, type=Path)
a = p.parse_args()
assert hashlib.sha1(a.bios.read_bytes()).hexdigest() == '300c20df6731a33952ded8c436f7f186d25d3492'
a.results.mkdir(parents=True, exist_ok=True)
data = a.rom.read_bytes()
rom = a.results / (hashlib.sha256(data).hexdigest() + '.gba')
if not rom.exists():
    rom.write_bytes(data)
base = []
for line in (Path(__file__).parent / 'inputs/ring-vs.csv').read_text().splitlines():
    frame, slot, keys = line.split(',')
    if int(slot) == 0 and int(frame) < 3500:
        base.append((int(frame), int(keys, 16)))

for case in ('menu', 'vs', 'battle'):
    rows = []
    for frame, keys in base:
        if case == 'battle' and frame in (2500,2515):
            continue
        if case == 'menu' and frame >= 1950:
            continue
        shared = frame < 1500 or frame in (2000, 2015)
        rows.extend((frame, slot, keys) for slot in range(8 if shared else 1))
    if case == 'battle':
        rows.extend([(1625, 0, 128), (1635, 0, 0)])
    inputs = a.results / (case + '.csv')
    inputs.write_text(''.join(f'{f},{s},{k:x}\n' for f, s, k in sorted(rows)))
    video = a.results / (case + '-video.csv')
    first, last = (2100, 2400) if case == 'menu' else (4000, 4700)
    proc = subprocess.run([str(a.runner), *runner_symbol_args(a.rom),'--ring', '--ring-quantum', '512', '--rom', str(rom), '--bios', str(a.bios),
                           '--players', '8', '--frames', str(last), '--input', str(inputs),
                           '--video-log', str(video), '--video-from', str(first),
                           '--dump', ring_state_addr(a.rom), '--barrier-before-input', '--barrier-state', ring_state_addr(a.rom),
                           '--screens', str(a.results / case)],
                          capture_output=True, text=True, timeout=300)
    (a.results / (case + '.json')).write_text(proc.stdout)
    (a.results / (case + '.stderr')).write_text(proc.stderr)
    assert proc.returncode == 0, proc.stderr
    state = json.loads(proc.stdout)
    assert not state['collisions']
    assert all(n['dump'][22:24] == [0, 0] for n in state['nodes'])
    frames = [{k: int(v) for k, v in row.items()} for row in csv.DictReader(video.open())]
    frames = [row for row in frames if row['frame'] < last]
    assert len(frames) == (last - first) * 8, len(frames)
    assert all(not row['invalidObjects'] for row in frames)
    if case == 'menu':
        # sExtraCursorPalette (ringLink.c), mapped through the active colour
        # profile LUT (mGBA presents as a Game Boy Player).
        cursor_colors = [0x7F75,0x79A4,0x4082,0x573F,0x09DF,0x00B1,0x7FF6,0x6300,0x3160,
                         0x7EFD,0x78F3,0x444A,0x7FFF,0]
        expected_hashes = set()
        for lut in color_profiles(a.rom).values():
            expected_hash = 2166136261
            for color in cursor_colors:
                expected_hash = ((expected_hash ^ lut(color)) * 16777619) & 0xFFFFFFFF
            expected_hashes.add(expected_hash)
        assert len({row['cursorPaletteHash'] for row in frames}) == 1, 'Extended cursors borrowed changing portrait colors'
        assert frames[0]['cursorPaletteHash'] in expected_hashes, 'Extended cursor palette changed'
        assert all(row['dispcnt'] & 7 in (0,1) for row in frames)
        assert all(row['menuCursors'] == (16 if row['player'] >= 4 else 1 << row['player']) for row in frames), 'The native local cursor disappeared or another player cursor leaked into this view'
        print(f'PASS native menu: one correctly indexed native local cursor in each of {len(frames)} completed frames', flush=True)
    elif case == 'vs':
        rear = [row for row in frames if row['player'] == 7]
        assert all(all(row[f'kart{i}'] == 1 for i in range(8)) for row in rear), 'A kart disappeared from the stationary grid'
        assert all(row['markers'] == 7 for row in rear), 'An opponent lost its identity marker'
        for node in state['nodes']:
            hud = node['game']['hud']
            assert all(hud['kartPalettesMatch']), 'A native kart palette was overwritten'
            assert hud['minimapTiles'] == list(range(0xB100, 0xB140)), 'Native minimap tiles were erased'
            sky = [64484, 1057, 2114, 5251, 7332, 9445, 13672, 15753,
                   51794, 53908, 56022, 58136, 60250, 62364, 64478, 0]
            # Raw ROM colours on AGB; GBP/DS profiles store LUT-mapped colours.
            assert hud['skyPalette'] in [sky] + [[lut(c) for c in sky] for name, lut in color_profiles(a.rom).items()
                                                 if name != 'agb'], 'Peach Circuit sky palette changed'
            assert all(row == list(range(0xD080 + [0, 1, 3, 2][i] * 4, 0xD084 + [0, 1, 3, 2][i] * 4))
                       for i, row in enumerate(hud['portraits'])), 'Native four-portrait HUD changed'
        for player in range(8):
            road = [row['skyRoadPixels'] for row in frames if row['player'] == player]
            assert max(road) < 100, ('Road covers the Peach Circuit sky', player, max(road))
        textures = state['nodes'][7]['game']['drivers']
        assert all(d['graphicsMatch'] for d in textures), 'A kart VRAM bank differs from its native texture'
        assert len({d['graphicsSource'] for d in textures}) == 8, 'Distinct characters share a texture slot'
        print(f'PASS Vs.: all eight karts and seven identity markers in each of {len(rear)} consecutive frames', flush=True)
    else:
        assert all(row[f"kart{row['player']}"] for row in frames), 'A stationary local Battle kart disappeared'
        assert all(row['balloonForeignPixels'] == 0 for row in frames), 'A restored world balloon had foreign palette pixels'
        assert all(all(d['balloons'] == 3 for d in n['game']['drivers']) for n in state['nodes']), 'A Battle driver lost initial balloons'
        print(f'PASS Battle: {len(frames)} valid sprite frames with all local karts and restored balloons present', flush=True)
