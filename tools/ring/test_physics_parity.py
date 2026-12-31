#!/usr/bin/env python3
"""Verify bit-exact 1P physics parity between stock mksc.gba and Definitive mksc-ring.gba."""
import argparse
import json
from pathlib import Path
import subprocess
import tempfile

A, B, SELECT, START, RIGHT, LEFT, UP, DOWN, R, L = (1 << i for i in range(10))


def press(ev, player, frame, keys, dur=8):
    ev.append((frame, player, keys))
    ev.append((frame + dur, player, 0))


def run_trace(runner, bios, rom, frames, events):
    with tempfile.TemporaryDirectory() as td:
        csv = Path(td) / 'in.csv'
        csv.write_text('\n'.join(f'{f},{p},{k:x}' for f, p, k in sorted(events)) + '\n')
        res = subprocess.run(
            [str(runner), '--players', '1', '--rom', str(rom),
             '--bios', str(bios), '--input', str(csv), '--frames', str(frames)],
            capture_output=True, text=True, check=True, timeout=60,
        )
        return json.loads(res.stdout)['nodes'][0]


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--runner', type=Path, default=Path('/home/antigravity/mgba/build/mgba-link'))
    p.add_argument('--bios', type=Path, required=True)
    p.add_argument('--stock-rom', type=Path, default=Path('mksc.gba'))
    p.add_argument('--ring-rom', type=Path, default=Path('mksc-ring.gba'))
    a = p.parse_args()

    ev = []
    press(ev, 0, 420, START, 8)
    press(ev, 0, 540, START, 8)
    press(ev, 0, 660, A, 8)       # Single Player
    press(ev, 0, 920, DOWN, 8)    # Time Trial
    press(ev, 0, 970, A, 8)
    press(ev, 0, 1140, A, 8)      # Time Trial submenu
    press(ev, 0, 1300, A, 8)      # Mario
    press(ev, 0, 1420, A, 8)      # OK
    press(ev, 0, 1680, A, 8)      # Mushroom Cup
    press(ev, 0, 1800, A, 8)      # Peach Circuit
    press(ev, 0, 1920, A, 8)      # OK
    press(ev, 0, 2040, A, 8)      # Confirm -> race
    # Drive 900 frames with throttle, R-hop, left drift, mushroom boost (L), right steer, second hop
    ev.append((2300, 0, A))
    ev.append((2450, 0, A | R | LEFT))
    ev.append((2520, 0, A))
    ev.append((2550, 0, A | L))
    ev.append((2560, 0, A))
    ev.append((2650, 0, A | RIGHT))
    ev.append((2740, 0, A))
    ev.append((2800, 0, A | R | RIGHT))
    ev.append((2860, 0, A))
    ev.append((3200, 0, 0))

    stock = run_trace(a.runner, a.bios, a.stock_rom, 3200, ev)
    ring = run_trace(a.runner, a.bios, a.ring_rom, 3200, ev)

    sd = stock['game']['drivers'][0]
    rd = ring['game']['drivers'][0]
    assert sd['checkpoint'] > 20, f'Expected active driving past checkpoint 20, got {sd}'
    assert stock['gameFrames'] == ring['gameFrames'], (
        f'gameFrames mismatch: stock={stock["gameFrames"]} ring={ring["gameFrames"]}')
    assert sd['position'] == rd['position'], (
        f'Position mismatch: stock={sd["position"]} ring={rd["position"]}')
    assert sd['yaw'] == rd['yaw'], f'Yaw mismatch: stock={sd["yaw"]} ring={rd["yaw"]}'
    assert sd['checkpoint'] == rd['checkpoint'] and sd['lap'] == rd['lap'], (
        f'Progress mismatch: stock=({sd["lap"]},{sd["checkpoint"]}) ring=({rd["lap"]},{rd["checkpoint"]})')

    print(f'PASS 1P Time Trial physics parity (bit-exact): gameFrames={ring["gameFrames"]}, '
          f'pos={rd["position"]}, yaw={rd["yaw"]}, cp={rd["checkpoint"]}, lap={rd["lap"]}, delta=[0, 0, 0]')


if __name__ == '__main__':
    main()
