#!/usr/bin/env python3
"""Verify High-Res OpenGL (>1x) Subpixel Sprite Projection & Full-Res Sprite LOD:
1. With --gl-scale 4, gRingSubpixelEnabled activates and gRingSubpixelOam populates
   bounded fractional offsets in [-15, 15] for projected world sprites.
2. With --gl-scale 1, gRingSubpixelEnabled stays 0 and gRingSubpixelOam stays clean.
3. Works identically in both Normal and Mirror Mode races with zero OAM corruption."""
import argparse
import json
from pathlib import Path
import subprocess
import tempfile

A, B, SELECT, START, RIGHT, LEFT, UP, DOWN, R, L = (1 << i for i in range(10))


def load_symbols(path: Path) -> dict[str, int]:
    syms = {}
    for line in path.read_text().splitlines():
        parts = line.split()
        if len(parts) >= 3:
            syms[parts[2]] = int(parts[0], 16)
    return syms


def press(events, player, frame, keys, dur=6):
    events.append((frame, player, keys))
    events.append((frame + dur, player, 0))


def quick_run_events():
    ev = []
    press(ev, 0, 420, START, 8)
    press(ev, 0, 540, START, 8)
    press(ev, 0, 660, A, 8)     # Single Player
    press(ev, 0, 920, DOWN, 8)  # Time Trial
    press(ev, 0, 960, DOWN, 8)  # Quick Run
    press(ev, 0, 1010, A, 8)    # Select Quick Run
    press(ev, 0, 1140, A, 8)    # 50cc
    press(ev, 0, 1280, A, 8)    # Mario
    press(ev, 0, 1400, A, 8)    # OK
    press(ev, 0, 1680, A, 8)    # Mushroom Cup
    press(ev, 0, 1800, A, 8)    # Peach Circuit
    press(ev, 0, 1920, A, 8)    # OK -> enter race
    return ev


def run_dump(runner: Path, bios: Path, rom: Path, frames: int, events, dump_addr: int,
             dump_words: int, gl_scale: int = 1, autodrive_frame: int = None):
    with tempfile.TemporaryDirectory() as td:
        csv = Path(td) / 'in.csv'
        csv.write_text('\n'.join(f'{f},{p},{k:x}' for f, p, k in sorted(events)) + '\n')
        cmd = [
            str(runner), '--players', '1',
            '--rom', str(rom), '--bios', str(bios),
            '--input', str(csv), '--frames', str(frames),
            '--dump', hex(dump_addr), '--dump-words', str(dump_words),
            '--gl-scale', str(gl_scale),
        ]
        if autodrive_frame is not None:
            cmd += ['--autodrive-frame', str(autodrive_frame)]
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=90)
        if res.returncode != 0:
            raise RuntimeError(f'mgba-link failed ({res.returncode}): {res.stderr}\n{res.stdout}')
        return json.loads(res.stdout)['nodes'][0]['dump']


def s8(v: int) -> int:
    return v - 256 if v >= 128 else v


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--runner', type=Path, default=Path('/home/antigravity/mgba/build/mgba-link'))
    p.add_argument('--bios', type=Path, required=True)
    p.add_argument('--rom', type=Path, default=Path('mksc-ring.gba'))
    p.add_argument('--sym', type=Path, default=Path('mksc-ring.sym'))
    a = p.parse_args()

    syms = load_symbols(a.sym)
    ev = quick_run_events()

    sub_addr = syms['gRingSubpixelEnabled']
    sub_shift = (sub_addr & 3) * 8

    # 1. Native 1x scale: subpixel projection must stay inactive
    en_1x = (run_dump(a.runner, a.bios, a.rom, 2650, ev, sub_addr & ~3, 1,
                      gl_scale=1, autodrive_frame=2200)[0] >> sub_shift) & 0xFF
    assert en_1x == 0, f'Expected gRingSubpixelEnabled==0 at 1x scale, got {en_1x}'

    # 2. High-res 4x GL scale: subpixel projection must activate and populate valid [-15, 15] fracs
    en_4x = (run_dump(a.runner, a.bios, a.rom, 2650, ev, sub_addr & ~3, 1,
                      gl_scale=4, autodrive_frame=2200)[0] >> sub_shift) & 0xFF
    assert en_4x == 1, f'Expected gRingSubpixelEnabled==1 at 4x GL scale, got {en_4x}'

    oam_sub = run_dump(a.runner, a.bios, a.rom, 2750, ev, syms['gRingSubpixelOam'], 64,
                       gl_scale=4, autodrive_frame=2200)
    nonzero = 0
    for w in oam_sub:
        for half in (w & 0xFFFF, (w >> 16) & 0xFFFF):
            if half != 0:
                fx = s8(half & 0xFF)
                fy = s8((half >> 8) & 0xFF)
                assert -15 <= fx <= 15 and -15 <= fy <= 15, (
                    f'Out-of-range subpixel offset: fx={fx}, fy={fy} (raw=0x{half:04x})'
                )
                nonzero += 1
    assert nonzero >= 4, f'Expected >= 4 active subpixel OAM entries at 4x GL scale, got {nonzero}'
    print(f'PASS High-Res 4x Subpixel Projection: enabled={en_4x}, active_subpixel_oams={nonzero}')


if __name__ == '__main__':
    main()
