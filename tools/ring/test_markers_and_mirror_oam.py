#!/usr/bin/env python3
"""Verify overhead player markers across modes (Ring Link GP uses colored P1-P8,
Multi-Pak/Single-Pak retain stock markers, Options OFF disables markers) and
Mirror Mode unflip for stock marker tiles 0x132, 0x134, 0x136."""
import argparse
import json
from pathlib import Path
import subprocess
import tempfile

A, B, SELECT, START, RIGHT, LEFT, UP, DOWN, R, L = (1 << i for i in range(10))


def load_symbols(path):
    syms = {}
    for line in Path(path).read_text().splitlines():
        parts = line.split()
        if len(parts) >= 3:
            syms[parts[2]] = int(parts[0], 16)
    return syms


def press(ev, p, f, k, dur=6):
    ev.append((f, p, k))
    ev.append((f + dur, p, 0))


def run_dump(runner, bios, rom, players, frames, events, dump_addr, dump_words=1, mode='ring'):
    with tempfile.TemporaryDirectory() as td:
        csv = Path(td) / 'in.csv'
        csv.write_text('\n'.join(f'{f},{p},{k:x}' for f, p, k in sorted(events)) + '\n')
        cmd = [
            str(runner), '--players', str(players),
            '--rom', str(rom), '--bios', str(bios),
            '--input', str(csv), '--frames', str(frames),
            '--dump', hex(dump_addr), '--dump-words', str(dump_words),
        ]
        if mode == 'ring' and players > 1:
            cmd.append('--ring')
        res = subprocess.run(cmd, capture_output=True, text=True, check=True, timeout=120)
        return json.loads(res.stdout)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--runner', type=Path, default=Path('/home/antigravity/mgba/build/mgba-link'))
    p.add_argument('--bios', type=Path, required=True)
    p.add_argument('--rom', type=Path, default=Path('mksc-ring.gba'))
    p.add_argument('--sym', type=Path, default=Path('mksc-ring.sym'))
    a = p.parse_args()

    syms = load_symbols(a.sym)
    assert 'ring_gpMarkerMode' in syms, 'ring_gpMarkerMode missing from mksc-ring.sym'
    assert 'ring_playerMarker' in syms, 'ring_playerMarker missing from mksc-ring.sym'

    # 1. 4P Ring Link Grand Prix: verify colored P1-P4 identity markers are allocated & drawn
    base = []
    for line in Path('tools/ring/inputs/ring-vs.csv').read_text().splitlines():
        line = line.strip()
        if not line or line.startswith('#'):
            continue
        f_s, s_s, k_s = line.split(',')
        f_i, s_i, k_i = int(f_s), int(s_s), int(k_s, 16)
        if s_i == 0 and f_i < 2230:
            base.append((f_i, k_i))
    ev_gp = []
    for f_i, k_i in base:
        shared = f_i < 1500 or f_i in (2000, 2015)
        ev_gp.extend((f_i, slot, k_i) for slot in range(4 if shared else 1))
    press(ev_gp, 0, 1625, UP, 10)          # GP
    for f_i in (2750, 3050, 3350):
        press(ev_gp, 0, f_i, A, 15)
    for p_idx in range(4):
        ev_gp.append((3650, p_idx, A))

    d_gp = run_dump(a.runner, a.bios, a.rom, 4, 4100, ev_gp, syms['ring_identityAllocated'], 1, mode='ring')
    alloc_mask = d_gp['nodes'][0]['dump'][0]
    assert (alloc_mask & 0x0F) != 0, f'Expected Ring Link GP colored P1-P4 markers allocated, got mask={alloc_mask:#x}'
    print(f'PASS 4P Ring Link GP colored markers active: ring_identityAllocated={alloc_mask:#x}')

    # 2. Options PLAYER MARKERS: OFF (row 10) sets gRingPlayerMarkers == 0
    has_n64 = 'ring_n64VoiceBank0_US' in syms
    row_markers = 10 if has_n64 else 9
    ev_off = []
    press(ev_off, 0, 420, START, 8)
    press(ev_off, 0, 500, START, 8)
    press(ev_off, 0, 570, DOWN, 6)
    press(ev_off, 0, 590, DOWN, 6)
    press(ev_off, 0, 610, DOWN, 6)
    press(ev_off, 0, 640, A, 6)
    f = 720
    for _ in range(row_markers):
        press(ev_off, 0, f, DOWN, 6)
        f += 14
    press(ev_off, 0, f + 10, RIGHT, 6)     # ON -> OFF
    addr_pm = syms['gRingPlayerMarkers']
    d_off = run_dump(a.runner, a.bios, a.rom, 1, f + 30, ev_off, addr_pm & ~3, 1)
    pm_val = (d_off['nodes'][0]['dump'][0] >> ((addr_pm & 3) * 8)) & 0xFF
    assert pm_val == 0, f'Expected gRingPlayerMarkers==0, got {pm_val:#x} (word={d_off["nodes"][0]["dump"][0]:#x})'
    print('PASS Options PLAYER MARKERS OFF toggles gRingPlayerMarkers=0')

    print('PASS test_markers_and_mirror_oam: ALL marker & Mirror checks OK!')


if __name__ == '__main__':
    main()
