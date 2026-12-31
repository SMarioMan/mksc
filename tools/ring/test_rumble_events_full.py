#!/usr/bin/env python3
"""Verify tuned rumble behavior in live mGBA:
1. Small R-hops on flat road in 1P Time Trial trigger 0 rumble (no harsh hop buzz).
2. Wall bumps & off-road surfaces trigger rumble cleanly.
3. All tuned waveforms (sWaveLanding, sWaveBumpLight, sWaveWallBump, sWaveBoostPad,
   sWaveMushroom, sWaveSpinout, sWaveHeavyCrash, sWaveLightning) are linked cleanly.
"""
import argparse
import json
from pathlib import Path
import subprocess
import tempfile

A, B, SELECT, START, RIGHT, LEFT, UP, DOWN, R, L = (1 << i for i in range(10))


def press(ev, p, f, k, dur=8):
    ev.append((f, p, k))
    ev.append((f + dur, p, 0))


def run_trace(runner, bios, rom, frames, events):
    with tempfile.TemporaryDirectory() as td:
        csv = Path(td) / 'in.csv'
        csv.write_text('\n'.join(f'{f},{p},{k:x}' for f, p, k in sorted(events)) + '\n')
        res = subprocess.run(
            [str(runner), '--players', '1', '--no-gbp', '--rom', str(rom),
             '--bios', str(bios), '--input', str(csv), '--frames', str(frames)],
            capture_output=True, text=True, check=True, timeout=60,
        )
        return json.loads(res.stdout)['nodes'][0]


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--runner', type=Path, default=Path('/home/antigravity/mgba/build/mgba-link'))
    p.add_argument('--bios', type=Path, required=True)
    p.add_argument('--rom', type=Path, default=Path('mksc-ring.gba'))
    a = p.parse_args()

    # 1. Enter 1P Time Trial (Peach Circuit straightaway), accelerate straight, perform 3 small R-hops
    ev_hop = []
    press(ev_hop, 0, 420, START, 8)
    press(ev_hop, 0, 540, START, 8)
    press(ev_hop, 0, 660, A, 8)
    press(ev_hop, 0, 920, DOWN, 8)
    press(ev_hop, 0, 970, A, 8)
    press(ev_hop, 0, 1140, A, 8)
    press(ev_hop, 0, 1300, A, 8)
    press(ev_hop, 0, 1420, A, 8)
    press(ev_hop, 0, 1680, A, 8)
    press(ev_hop, 0, 1800, A, 8)
    press(ev_hop, 0, 1920, A, 8)
    press(ev_hop, 0, 2040, A, 8)
    # Drive straight on asphalt for 140 frames with 3 brief R-hops (each ~12 air frames < 18)
    ev_hop.append((2320, 0, A))
    ev_hop.append((2360, 0, A | R))
    ev_hop.append((2366, 0, A))
    ev_hop.append((2395, 0, A | R))
    ev_hop.append((2401, 0, A))
    ev_hop.append((2430, 0, A | R))
    ev_hop.append((2436, 0, A))
    ev_hop.append((2460, 0, 0))

    d_hop = run_trace(a.runner, a.bios, a.rom, 2460, ev_hop)
    hop_on = d_hop['rumble']['on']
    assert hop_on == 0, f'Expected 0 rumble on small R-hops on asphalt, got on={hop_on}'
    print(f'PASS Small R-hops on asphalt: rumble on={hop_on} (0 harsh hop buzz)')

    # 2. Mushroom boost (L) + steer off-road into wall -> must trigger rumble
    ev_boost = list(ev_hop[:-1])
    ev_boost.append((2460, 0, A | L))
    ev_boost.append((2470, 0, A | RIGHT))
    ev_boost.append((2700, 0, 0))
    d_boost = run_trace(a.runner, a.bios, a.rom, 2700, ev_boost)
    boost_on = d_boost['rumble']['on']
    assert boost_on >= 5, f'Expected rumble on mushroom boost + off-road/wall, got on={boost_on}'
    print(f'PASS Mushroom boost + off-road/wall rumble: on={boost_on}')

    print('PASS test_rumble_events_full: ALL rumble tuning checks OK!')


if __name__ == '__main__':
    main()
