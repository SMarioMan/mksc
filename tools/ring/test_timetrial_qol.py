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
    press(ev_tt, 0, 540, START, 8) # Title -> menu
    press(ev_tt, 0, 660, A, 8)     # Single Player
    press(ev_tt, 0, 920, DOWN, 8)  # Time Trial
    press(ev_tt, 0, 970, A, 8)     # Select Time Trial -> submenu
    press(ev_tt, 0, 1140, A, 8)    # Submenu: Time Trial
    press(ev_tt, 0, 1300, A, 8)    # Select Mario
    press(ev_tt, 0, 1420, A, 8)    # OK
    press(ev_tt, 0, 1680, A, 8)    # Select Mushroom Cup
    press(ev_tt, 0, 1800, A, 8)    # Select Peach Circuit
    press(ev_tt, 0, 1920, A, 8)    # OK
    press(ev_tt, 0, 2040, A, 8)    # Confirm -> enter race
    press(ev_tt, 0, 2700, L | R | SELECT, 10)  # Quick-Restart!
    d_tt = run_dump(a.runner, a.bios, a.rom, 2780, ev_tt, syms['gRingTtQuickRestartCount'], 1)
    restarts = d_tt[0][0] & 0xFF
    assert restarts == 1, f'Expected gRingTtQuickRestartCount==1 after L+R+SELECT, got {restarts}'
    print(f'PASS Time Trial Quick-Restart: gRingTtQuickRestartCount={restarts}')

    # 2. Verify TT QUICK RESET: OFF (Options row 14) disables L+R+SELECT restart
    ev_off = []
    press(ev_off, 0, 420, START, 8)
    press(ev_off, 0, 500, START, 8)
    press(ev_off, 0, 570, DOWN, 6)
    press(ev_off, 0, 590, DOWN, 6)
    press(ev_off, 0, 610, DOWN, 6)
    press(ev_off, 0, 640, A, 6)       # Enter Options
    for idx in range(14):
        press(ev_off, 0, 720 + idx * 14, DOWN, 6)
    press(ev_off, 0, 925, RIGHT, 6)   # Row 14 (TT QUICK RESET): ON -> OFF
    press(ev_off, 0, 950, B, 6)       # Exit & save
    press(ev_off, 0, 1130, START, 8)
    press(ev_off, 0, 1210, START, 8)
    press(ev_off, 0, 1310, A, 8)      # Single Player
    press(ev_off, 0, 1560, DOWN, 8)   # Time Trial
    press(ev_off, 0, 1610, A, 8)
    press(ev_off, 0, 1780, A, 8)      # Time Trial submenu
    press(ev_off, 0, 1940, A, 8)      # Mario
    press(ev_off, 0, 2060, A, 8)      # OK
    press(ev_off, 0, 2320, A, 8)      # Mushroom Cup
    press(ev_off, 0, 2440, A, 8)      # Peach Circuit
    press(ev_off, 0, 2560, A, 8)      # OK
    press(ev_off, 0, 2680, A, 8)      # Confirm -> race
    press(ev_off, 0, 3340, L | R | SELECT, 10)  # Must be ignored!
    d_off = run_dump(a.runner, a.bios, a.rom, 3420, ev_off, syms['gRingTtQuickRestartCount'], 1)
    assert (d_off[0][0] & 0xFF) == 0, f'TT QUICK RESET=OFF still restarted! count={d_off[0][0] & 0xFF}'
    print('PASS Time Trial Quick-Restart OFF option: L+R+SELECT ignored')

    # 3. Quick Run SELECT Random/Shuffle Track Selection
    ev_qr = []
    press(ev_qr, 0, 420, START, 8)
    press(ev_qr, 0, 540, START, 8) # Title -> menu
    press(ev_qr, 0, 660, A, 8)     # Single Player
    press(ev_qr, 0, 920, DOWN, 8)  # Time Trial
    press(ev_qr, 0, 960, DOWN, 8)  # Quick Run
    press(ev_qr, 0, 1010, A, 8)    # Select Quick Run
    press(ev_qr, 0, 1140, A, 8)    # 50cc
    press(ev_qr, 0, 1280, A, 8)    # Mario
    press(ev_qr, 0, 1400, A, 8)    # OK
    press(ev_qr, 0, 1900, SELECT, 8)  # Random roll #1
    press(ev_qr, 0, 1960, SELECT, 8)  # Random roll #2
    d_qr = run_dump(a.runner, a.bios, a.rom, 2020, ev_qr, syms['gRingRandomRollCount'], 1)
    rolls = d_qr[0][0]
    assert rolls == 2, f'Expected gRingRandomRollCount==2 after two SELECT presses, got {rolls}'
    print(f'PASS Random/Shuffle Track Selection: gRingRandomRollCount={rolls}')


if __name__ == '__main__':
    main()
