#!/usr/bin/env python3
"""Verify Battle Mode Auto-Drive does not idle in corners and actively pops balloons."""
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


def run_battle(runner, bios, rom, players, frames, events):
    with tempfile.TemporaryDirectory() as td:
        csv = Path(td) / 'in.csv'
        csv.write_text('\n'.join(f'{f},{p},{k:x}' for f, p, k in sorted(events)) + '\n')
        cmd = [
            str(runner), '--players', str(players),
            '--rom', str(rom), '--bios', str(bios),
            '--input', str(csv), '--frames', str(frames),
        ]
        if players > 1:
            cmd.extend(['--mode', 'ring'])
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=180)
        if res.returncode != 0:
            raise RuntimeError(f'mgba-link failed ({res.returncode}): {res.stderr}\n{res.stdout}')
        return json.loads(res.stdout)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--runner', type=Path, default=Path('/home/antigravity/mgba/build/mgba-link'))
    p.add_argument('--bios', type=Path, required=True)
    p.add_argument('--rom', type=Path, default=Path('mksc-ring.gba'))
    p.add_argument('--sym', type=Path, default=Path('mksc-ring.sym'))
    a = p.parse_args()

    # Enable AUTO-DRIVE: ALL in Options (row 4), then enter 1P Battle Mode (4 karts)
    ev = []
    press(ev, 0, 420, START, 8)
    press(ev, 0, 500, START, 8)
    press(ev, 0, 570, DOWN, 6)
    press(ev, 0, 590, DOWN, 6)
    press(ev, 0, 610, DOWN, 6)
    press(ev, 0, 640, A, 6)        # Options
    f = 720
    for _ in range(4):             # Row 4 = AUTO-DRIVE
        press(ev, 0, f, DOWN, 6)
        f += 14
    press(ev, 0, f + 10, RIGHT, 6) # OFF -> ALL
    press(ev, 0, f + 35, B, 6)     # Save & exit to Title

    t0 = f + 200
    press(ev, 0, t0, START, 8)
    press(ev, 0, t0 + 80, START, 8)
    press(ev, 0, t0 + 180, A, 8)       # Single Player
    press(ev, 0, t0 + 420, DOWN, 6)    # TT
    press(ev, 0, t0 + 440, DOWN, 6)    # QR
    press(ev, 0, t0 + 460, DOWN, 6)    # Battle
    press(ev, 0, t0 + 490, A, 8)       # Enter Battle
    press(ev, 0, t0 + 640, A, 8)       # Mario
    press(ev, 0, t0 + 760, A, 8)       # OK
    press(ev, 0, t0 + 1020, A, 8)      # Battle Course 1
    press(ev, 0, t0 + 1140, A, 8)      # Confirm -> Battle starts around t0+1400

    # Sample at two points 1800 frames apart to verify active movement & balloon combat
    d1 = run_battle(a.runner, a.bios, a.rom, 1, t0 + 1800, ev)['nodes'][0]
    d2 = run_battle(a.runner, a.bios, a.rom, 1, t0 + 4200, ev)['nodes'][0]

    dr1 = [d for d in d1['game']['drivers'] if d['address'] != 0]
    dr2 = [d for d in d2['game']['drivers'] if d['address'] != 0]
    assert len(dr1) == 4 and len(dr2) == 4, f'Expected 4 battle drivers, got {len(dr1)} / {len(dr2)}'

    moved = 0
    for a_d, b_d in zip(dr1, dr2):
        dx = abs(b_d['position'][0] - a_d['position'][0]) >> 16
        dy = abs(b_d['position'][1] - a_d['position'][1]) >> 16
        if dx + dy > 24:
            moved += 1
    b1 = sum(d['balloons'] for d in dr1)
    b2 = sum(d['balloons'] for d in dr2)
    assert moved >= 3, f'Battle Auto-Drive karts stalled in corners: only {moved}/4 moved significantly'
    assert b2 < b1 or d2['game']['sceneMain'] != d1['game']['sceneMain'], (
        f'Expected Battle Auto-Drive combat to pop balloons (balloons {b1} -> {b2})')
    print(f'PASS Battle Auto-Drive active combat: {moved}/4 karts actively moving, balloons {b1} -> {b2}')


if __name__ == '__main__':
    main()
