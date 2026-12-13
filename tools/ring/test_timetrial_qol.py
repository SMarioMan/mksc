#!/usr/bin/env python3
"""Verify Time Trial L+R+SELECT Quick-Restart and SELECT Random/Shuffle Track Selection."""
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


def press(events, player, frame, keys, dur=6):
    events.append((frame, player, keys))
    events.append((frame + dur, player, 0))


def run_dump(runner, bios, rom, frames, events, dump_addr, dump_words=1):
    with tempfile.TemporaryDirectory() as td:
        csv = Path(td) / 'in.csv'
        csv.write_text('\n'.join(f'{f},{p},{k:x}' for f, p, k in sorted(events)) + '\n')
        cmd = [
            str(runner), '--players', '1',
            '--rom', str(rom), '--bios', str(bios),
            '--input', str(csv), '--frames', str(frames),
            '--dump', hex(dump_addr), '--dump-words', str(dump_words),
        ]
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
        if res.returncode != 0:
            raise RuntimeError(f'mgba-link failed ({res.returncode}): {res.stderr}\n{res.stdout}')
        data = json.loads(res.stdout)
        return [n['dump'] for n in data['nodes']]


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--runner', type=Path, default=Path('/home/antigravity/mgba/build/mgba-link'))
    p.add_argument('--bios', required=True, type=Path)
    p.add_argument('--rom', type=Path, default=Path('mksc-ring.gba'))
    p.add_argument('--sym', type=Path, default=Path('mksc-ring.sym'))
    a = p.parse_args()

    syms = load_symbols(a.sym)

    # 1. Time Trial L+R+SELECT Quick-Restart
    ev_tt = []
    press(ev_tt, 0, 420, START, 8)
    press(ev_tt, 0, 540, A, 8)     # Title -> menu
    press(ev_tt, 0, 620, A, 8)     # Single Player
    press(ev_tt, 0, 720, DOWN, 8)  # Time Trial
    press(ev_tt, 0, 760, A, 8)     # Select Time Trial
    press(ev_tt, 0, 900, A, 8)     # Select Mario
    press(ev_tt, 0, 1020, A, 8)    # OK
    press(ev_tt, 0, 1260, A, 8)    # Select Mushroom Cup
    press(ev_tt, 0, 1380, A, 8)    # Select Peach Circuit
    press(ev_tt, 0, 1500, A, 8)    # Select track
    press(ev_tt, 0, 1620, A, 8)    # OK
    press(ev_tt, 0, 1740, A, 8)    # Confirm -> enter race
    press(ev_tt, 0, 2220, L | R | SELECT, 10)  # Quick-Restart!
    d_tt = run_dump(a.runner, a.bios, a.rom, 2300, ev_tt, syms['gRingTtQuickRestartCount'], 1)
    restarts = d_tt[0][0] & 0xFF
    assert restarts == 1, f'Expected gRingTtQuickRestartCount==1 after L+R+SELECT, got {restarts}'
    print(f'PASS Time Trial Quick-Restart: gRingTtQuickRestartCount={restarts}')

    # 2. Quick Run SELECT Random/Shuffle Track Selection
    ev_qr = []
    press(ev_qr, 0, 420, START, 8)
    press(ev_qr, 0, 540, A, 8)     # Title -> menu
    press(ev_qr, 0, 620, A, 8)     # Single Player
    press(ev_qr, 0, 720, DOWN, 8)  # Time Trial
    press(ev_qr, 0, 760, DOWN, 8)  # Quick Run
    press(ev_qr, 0, 800, A, 8)     # Select Quick Run
    press(ev_qr, 0, 920, A, 8)     # 50cc
    press(ev_qr, 0, 1060, A, 8)    # Mario
    press(ev_qr, 0, 1180, A, 8)    # OK
    press(ev_qr, 0, 1500, SELECT, 8)  # Random roll #1
    press(ev_qr, 0, 1560, SELECT, 8)  # Random roll #2
    d_qr = run_dump(a.runner, a.bios, a.rom, 1620, ev_qr, syms['gRingRandomRollCount'], 1)
    rolls = d_qr[0][0]
    assert rolls == 2, f'Expected gRingRandomRollCount==2 after two SELECT presses, got {rolls}'
    print(f'PASS Random/Shuffle Track Selection: gRingRandomRollCount={rolls}')


if __name__ == '__main__':
    main()
