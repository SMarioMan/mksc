#!/usr/bin/env python3
"""Verify 9th-Console Dot-Only 2D Map View and 3D Broadcast / Director Mode with zero desync."""
import argparse
import json
from pathlib import Path
import subprocess
import tempfile
from PIL import Image
from ringsyms import ring_state_addr

A, B, SELECT, START, RIGHT, LEFT, UP, DOWN, R, L = (1 << i for i in range(10))


def load_symbols(path):
    syms = {}
    for line in Path(path).read_text().splitlines():
        parts = line.split()
        if len(parts) >= 3:
            syms[parts[2]] = int(parts[0], 16)
    return syms


def press(rows, slot, frame, keys, dur=6):
    rows.append((frame, slot, keys))
    rows.append((frame + dur, slot, 0))


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--runner', type=Path, default=Path('/home/antigravity/mgba/build/mgba-link'))
    p.add_argument('--bios', required=True, type=Path)
    p.add_argument('--rom', type=Path, default=Path('mksc-ring.gba'))
    p.add_argument('--sym', type=Path, default=Path('mksc-ring.sym'))
    p.add_argument('--preview-dir', type=Path, default=None)
    a = p.parse_args()

    root = Path(__file__).resolve().parents[2]
    syms = load_symbols(a.sym)
    dir_addr = min(syms['gRingDirector3D'], syms['gRingDirectorTarget'], syms['gRingDirectorAuto']) & ~3
    dir_words = ((max(syms['gRingDirector3D'], syms['gRingDirectorTarget'], syms['gRingDirectorAuto']) - dir_addr) // 4) + 1
    s_ring_addr = ring_state_addr(a.rom)

    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        out_dir = a.preview_dir or td
        out_dir.mkdir(parents=True, exist_ok=True)

        # Generate exact 8-player VS inputs via test_game.py --inputs-only
        subprocess.run(['python3', str(root / 'tools/ring/test_game.py'), '--inputs-only',
                        '--results', str(td / 'inputs'), '--players', '8', '--modes', 'vs'],
                       check=True, capture_output=True)
        base_rows = [tuple(int(v, 16 if i == 2 else 10) for i, v in enumerate(line.split(',')))
                     for line in (td / 'inputs/vs-8.csv').read_text().splitlines()]
        # Clone Console 0's Ring lobby entry inputs (<1500) to Console 8 (9th console)
        base_rows += [(frame, 8, keys) for frame, src, keys in list(base_rows) if src == 0 and frame < 1500]

        def run9(frames, extra_rows, screen_prefix=None):
            rows = list(base_rows) + list(extra_rows)
            csv_path = td / f'in_{frames}.csv'
            csv_path.write_text(''.join(f'{f},{s},{k:x}\n' for f, s, k in sorted(rows)))
            cmd = [
                str(a.runner), '--ring', '--ring-quantum', '2048', '--players', '9',
                '--rom', str(a.rom), '--bios', str(a.bios),
                '--frames', str(frames), '--input', str(csv_path),
                '--autodrive-frame', '3500',
                '--barrier-before-input', '--barrier-state', s_ring_addr,
                '--watch', '0x04000000',
                '--dump', hex(dir_addr), '--dump-words', str(dir_words),
            ]
            if screen_prefix is not None:
                cmd += ['--screens', str(screen_prefix)]
            res = subprocess.run(cmd, capture_output=True, text=True, timeout=240)
            assert res.returncode == 0, f'mgba-link failed: {res.stderr}'
            return json.loads(res.stdout)

        def read_director(node):
            # Read bytes gRingDirector3D, gRingDirectorTarget, gRingDirectorAuto from dump
            raw = b''.join(w.to_bytes(4, 'little') for w in node['dump'])
            off_3d = syms['gRingDirector3D'] - dir_addr
            off_tgt = syms['gRingDirectorTarget'] - dir_addr
            off_auto = syms['gRingDirectorAuto'] - dir_addr
            return raw[off_3d], raw[off_tgt], raw[off_auto]

        # 1. Default 2D Dot-Only Map View at frame 3700
        d_map = run9(3700, [], screen_prefix=out_dir / 'dir_2d')
        Image.open(out_dir / 'dir_2d-8.ppm').save(out_dir / 'director_2d_dots.png')
        mon = d_map['nodes'][8]
        d3d, tgt, auto = read_director(mon)
        assert d3d == 0 and (mon['watch'] & 0xFFFF) == 0x1441, (
            f'Expected 2D Map View (3D=0, DISPCNT=0x1441), got 3D={d3d}, DISPCNT={hex(mon["watch"] & 0xFFFF)}')
        print('PASS Console 9 Dot-Only 2D Map View: DISPCNT=0x1441')

        # 2. Press SELECT (3720) -> 3D Director Mode, R (3780), R (3820) -> target=2, A (3860) -> Auto ON
        ex3d = []
        press(ex3d, 8, 3720, SELECT)
        press(ex3d, 8, 3780, R)
        press(ex3d, 8, 3820, R)
        press(ex3d, 8, 3860, A)
        d_3d = run9(4100, ex3d, screen_prefix=out_dir / 'dir_3d')
        Image.open(out_dir / 'dir_3d-8.ppm').save(out_dir / 'director_3d.png')
        mon3 = d_3d['nodes'][8]
        d3d, tgt, auto = read_director(mon3)
        assert d3d == 1, f'Expected 3D Director Mode active (1), got {d3d}'
        assert auto == 1, f'Expected Auto-Director active (1), got {auto}'
        assert (mon3['watch'] & 0xFFFF) != 0x1441, 'Expected 3D race DISPCNT (not 2D map 0x1441)'
        # Verify ZERO DESYNC across all 9 consoles!
        ref_state = [(dr['position'], dr['lap']) for dr in d_3d['nodes'][0]['game']['drivers'][:8]]
        for idx, node in enumerate(d_3d['nodes']):
            st = [(dr['position'], dr['lap']) for dr in node['game']['drivers'][:8]]
            assert st == ref_state, f'DESYNC on console {idx} during 3D Director Mode!'
        print(f'PASS Console 9 3D Broadcast/Director Mode: 3D={d3d}, target={tgt}, auto={auto}, DISPCNT={hex(mon3["watch"] & 0xFFFF)}, ZERO desync across all 9 consoles!')

        # 3. Press SELECT again (4120) -> cleanly restore 2D Dot-Only Map View!
        ex_back = list(ex3d)
        press(ex_back, 8, 4120, SELECT)
        d_back = run9(4250, ex_back)
        mon_b = d_back['nodes'][8]
        d3d_b, _, _ = read_director(mon_b)
        assert d3d_b == 0 and (mon_b['watch'] & 0xFFFF) == 0x1441, (
            f'Expected clean return to 2D Map View, got 3D={d3d_b}, DISPCNT={hex(mon_b["watch"] & 0xFFFF)}')
        print('PASS Console 9 3D -> 2D Map toggle back: DISPCNT=0x1441')


if __name__ == '__main__':
    main()
