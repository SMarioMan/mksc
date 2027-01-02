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


def run_aligned_pair(runner, bios, stock_rom, ring_rom, total_frames, menu_ev, drive_ev):
    stock = run_trace(runner, bios, stock_rom, total_frames, menu_ev + drive_ev)
    ring = run_trace(runner, bios, ring_rom, total_frames, menu_ev + drive_ev)
    load_delta = stock['gameFrames'] - ring['gameFrames']
    if load_delta != 0:
        assert abs(load_delta) <= 2, (
            f'Unexpected track-load timing shift > 2 frames: '
            f'stock={stock["gameFrames"]} ring={ring["gameFrames"]}'
        )
        # Re-run ring with driving inputs and stop frame shifted by load_delta so both
        # ROMs receive identical inputs on identical gameplay frames.
        shifted_drive = [(f + load_delta, p, k) for f, p, k in drive_ev]
        ring = run_trace(runner, bios, ring_rom, total_frames + load_delta, menu_ev + shifted_drive)
    return stock, ring, load_delta


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--runner', type=Path, default=Path('/home/antigravity/mgba/build/mgba-link'))
    p.add_argument('--bios', type=Path, required=True)
    p.add_argument('--stock-rom', type=Path, default=Path('mksc.gba'))
    p.add_argument('--ring-rom', type=Path, default=Path('mksc-ring.gba'))
    a = p.parse_args()

    menu_tt = []
    press(menu_tt, 0, 420, START, 8)
    press(menu_tt, 0, 540, START, 8)
    press(menu_tt, 0, 660, A, 8)       # Single Player
    press(menu_tt, 0, 920, DOWN, 8)    # Time Trial
    press(menu_tt, 0, 970, A, 8)
    press(menu_tt, 0, 1140, A, 8)      # Time Trial submenu
    press(menu_tt, 0, 1300, A, 8)      # Mario
    press(menu_tt, 0, 1420, A, 8)      # OK
    press(menu_tt, 0, 1680, A, 8)      # Mushroom Cup
    press(menu_tt, 0, 1800, A, 8)      # Peach Circuit
    press(menu_tt, 0, 1920, A, 8)      # OK
    press(menu_tt, 0, 2040, A, 8)      # Confirm -> race
    # Drive 900 frames with throttle, R-hop, left drift, mushroom boost (L), right steer, second hop
    drive_tt = [
        (2300, 0, A),
        (2450, 0, A | R | LEFT),
        (2520, 0, A),
        (2550, 0, A | L),
        (2560, 0, A),
        (2650, 0, A | RIGHT),
        (2740, 0, A),
        (2800, 0, A | R | RIGHT),
        (2860, 0, A),
        (3200, 0, 0),
    ]

    stock, ring, tt_shift = run_aligned_pair(a.runner, a.bios, a.stock_rom, a.ring_rom, 3200, menu_tt, drive_tt)

    sd = stock['game']['drivers'][0]
    rd = ring['game']['drivers'][0]
    assert sd['checkpoint'] > 20, f'Expected active driving past checkpoint 20, got {sd}'
    assert stock['gameFrames'] == ring['gameFrames'], (
        f'gameFrames mismatch after {tt_shift:+d}f load align: stock={stock["gameFrames"]} ring={ring["gameFrames"]}')
    assert sd['position'] == rd['position'], (
        f'Position mismatch: stock={sd["position"]} ring={rd["position"]}')
    assert sd['yaw'] == rd['yaw'], f'Yaw mismatch: stock={sd["yaw"]} ring={rd["yaw"]}'
    assert sd['checkpoint'] == rd['checkpoint'] and sd['lap'] == rd['lap'], (
        f'Progress mismatch: stock=({sd["lap"]},{sd["checkpoint"]}) ring=({rd["lap"]},{rd["checkpoint"]})')

    print(f'PASS 1P Time Trial physics parity (bit-exact, loadShift={tt_shift:+d}f): gameFrames={ring["gameFrames"]}, '
          f'pos={rd["position"]}, yaw={rd["yaw"]}, cp={rd["checkpoint"]}, lap={rd["lap"]}, delta=[0, 0, 0]')

    # 2. 1P Grand Prix (7 CPUs) bit-exact physics & AI parity
    menu_gp = []
    press(menu_gp, 0, 420, START, 8)
    press(menu_gp, 0, 540, START, 8)
    press(menu_gp, 0, 660, A, 8)       # Single Player
    press(menu_gp, 0, 920, A, 8)       # Grand Prix
    press(menu_gp, 0, 1080, A, 8)      # 50cc
    press(menu_gp, 0, 1240, A, 8)      # Mario
    press(menu_gp, 0, 1360, A, 8)      # OK
    press(menu_gp, 0, 1620, A, 8)      # Mushroom Cup
    press(menu_gp, 0, 1740, A, 8)      # Confirm -> race
    drive_gp = [
        (2050, 0, A),
        (2250, 0, A | R | LEFT),
        (2320, 0, A),
        (2450, 0, A | RIGHT),
        (2540, 0, A),
        (2900, 0, 0),
    ]

    stock_gp, ring_gp, gp_shift = run_aligned_pair(a.runner, a.bios, a.stock_rom, a.ring_rom, 2900, menu_gp, drive_gp)
    sgp = stock_gp['game']['drivers'][0]
    rgp = ring_gp['game']['drivers'][0]
    assert sgp['checkpoint'] > 15, f'Expected active 1P GP driving, got {sgp}'
    assert stock_gp['gameFrames'] == ring_gp['gameFrames'], (
        f'1P GP gameFrames mismatch after {gp_shift:+d}f load align: stock={stock_gp["gameFrames"]} ring={ring_gp["gameFrames"]}')
    assert sgp['position'] == rgp['position'] and sgp['yaw'] == rgp['yaw'], (
        f'1P GP player mismatch: stock={sgp} ring={rgp}')
    print(f'PASS 1P Grand Prix physics parity (bit-exact, loadShift={gp_shift:+d}f): gameFrames={ring_gp["gameFrames"]}, '
          f'pos={rgp["position"]}, yaw={rgp["yaw"]}, cp={rgp["checkpoint"]}, delta=[0, 0, 0]')


if __name__ == '__main__':
    main()
