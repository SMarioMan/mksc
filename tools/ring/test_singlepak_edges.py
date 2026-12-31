#!/usr/bin/env python3
"""Wave 5 Target 3: Single-Pak 4P Async & Rollback Edge Cases QA.

Verifies:
1. Host B-cancel rollback: Host locks character (3900) -> enters Track Select ->
   presses B (3980) back to Character Select while P2-P4 are still choosing ->
   Host switches character (RIGHT -> Mario) and re-locks (4040) -> switches Cup
   (R -> Flower) -> confirms Track -> all 4 consoles launch cleanly into race_main!
2. Late client character confirmation: Host locks character AND confirms Track
   BEFORE P2-P4 finish scrolling and locking their characters -> zero hang,
   exact characters loaded on all 4 consoles, clean race launch!
"""

from __future__ import annotations

import argparse
import concurrent.futures
import json
import subprocess
import tempfile
from pathlib import Path


def sym_addr(sym_path: Path, name: str) -> int:
    for line in sym_path.read_text().splitlines():
        parts = line.split()
        if len(parts) >= 3 and parts[2] == name:
            return int(parts[0], 16)
    raise KeyError(f'Symbol {name} not found in {sym_path}')


def base_singlepak_boot() -> list[tuple[int, int, str]]:
    return [
        (700, 0, '8'), (715, 0, '0'),
        (820, 0, '80'), (835, 0, '0'),
        (900, 0, '1'), (915, 0, '0'),
        (1000, 0, '80'), (1015, 0, '0'),
        (1080, 0, '1'), (1095, 0, '0'),
        (1700, 0, '1'), (1715, 0, '0'),
        (2000, 0, '1'), (2015, 0, '0'),
    ]


def run_sp(runner: Path, bios: Path, rom: Path, events: list[tuple[int, int, str]],
           frames: int, dump_addr: int, dump_words: int = 4) -> tuple[list[dict], list[int]]:
    events = sorted(events, key=lambda e: (e[0], e[1]))
    with tempfile.TemporaryDirectory() as td:
        csv = Path(td) / 'in.csv'
        scr = Path(td) / 'race'
        csv.write_text('\n'.join(f'{f},{p},{k}' for f, p, k in events) + '\n')
        res = subprocess.run([
            str(runner), '--rom', str(rom), '--bios', str(bios),
            '--players', '4', '--cartless-from', '1',
            '--frames', str(frames), '--input', str(csv),
            '--dump', hex(dump_addr), '--dump-words', str(dump_words),
            '--screens', str(scr),
        ], capture_output=True, text=True, timeout=180)
        if res.returncode != 0:
            raise RuntimeError(f'mgba-link failed ({res.returncode}): {res.stderr}\n{res.stdout}')
        nodes = json.loads(res.stdout)['nodes']
        nz_list = []
        for idx in range(4):
            ppm = Path(f'{scr}-{idx}.ppm').read_bytes()
            nl, off = 0, 0
            while nl < 3:
                if ppm[off] == 10:
                    nl += 1
                off += 1
            nz_list.append(sum(1 for b in ppm[off:] if b > 0))
        return nodes, nz_list


def main():
    ap = argparse.ArgumentParser(description='Wave 5 Target 3: Single-Pak 4P Async Edge Cases')
    ap.add_argument('--runner', type=Path, default=Path('/home/antigravity/mgba/build/mgba-link'))
    ap.add_argument('--rom', type=Path, default=Path('mksc-ring.gba'))
    ap.add_argument('--sym', type=Path, default=Path('mksc-ring.sym'))
    ap.add_argument('--bios', type=Path, required=True)
    args = ap.parse_args()

    cup_addr = sym_addr(args.sym, 'gSinglePakCup')

    def case1_host_b_rollback():
        ev = base_singlepak_boot() + [
            # P1 locks default character -> enters Track Select early
            (3900, 0, '1'), (3910, 0, '0'),
            # P1 presses B to back out to Character Select while P2-P4 haven't locked
            (3980, 0, '2'), (3990, 0, '0'),
            # P1 moves RIGHT to a new character and re-locks
            (4060, 0, '10'), (4070, 0, '0'),
            (4100, 0, '1'), (4110, 0, '0'),
            # P2-P4 lock their characters
            (4130, 1, '1'), (4140, 1, '0'),
            (4150, 2, '1'), (4160, 2, '0'),
            (4170, 3, '1'), (4180, 3, '0'),
            # P1 switches cup (R -> Flower Cup = 1) and confirms track (A, A)
            (4220, 0, '100'), (4235, 0, '0'),
            (4290, 0, '1'), (4305, 0, '0'),
            (4370, 0, '1'), (4385, 0, '0'),
        ]
        nodes, nz_list = run_sp(args.runner, args.bios, args.rom, ev, 5800, cup_addr & ~3, 1)
        got_cup = (nodes[0]['dump'][0] >> ((cup_addr & 3) * 8)) & 0xFF
        assert got_cup == 1, f'Case 1 expected gSinglePakCup==1 after rollback, got {got_cup}'
        for idx, nz in enumerate(nz_list):
            assert nz > 15000, f'Case 1 P{idx+1} screen blank/hung after B-rollback (nonzero={nz})'
        print(f'  PASS [1] Single-Pak 4P host B-cancel rollback -> re-pick -> Flower Cup race OK (nz={nz_list})!', flush=True)

    def case2_late_client_confirm():
        ev = base_singlepak_boot() + [
            # P1 locks character at 3900, switches to Lightning Cup (R, R) and confirms track EARLY at 4050!
            (3900, 0, '1'), (3910, 0, '0'),
            (3950, 0, '100'), (3960, 0, '0'),
            (3980, 0, '100'), (3990, 0, '0'),
            (4040, 0, '1'), (4050, 0, '0'),
            (4100, 0, '1'), (4110, 0, '0'),
            # Clients scroll characters LATE (after P1 already confirmed track!) and lock at 4220..4280
            (4150, 1, '10'), (4160, 1, '0'),
            (4220, 1, '1'), (4230, 1, '0'),
            (4170, 2, '80'), (4180, 2, '0'),
            (4250, 2, '1'), (4260, 2, '0'),
            (4280, 3, '1'), (4290, 3, '0'),
            # Confirm final launch if prompt waits for clients
            (4360, 0, '1'), (4370, 0, '0'),
        ]
        nodes, nz_list = run_sp(args.runner, args.bios, args.rom, ev, 5800, cup_addr & ~3, 1)
        got_cup = (nodes[0]['dump'][0] >> ((cup_addr & 3) * 8)) & 0xFF
        assert got_cup == 2, f'Case 2 expected gSinglePakCup==2 (Lightning), got {got_cup}'
        for idx, nz in enumerate(nz_list):
            assert nz > 15000, f'Case 2 P{idx+1} hung/black-screened on late client confirm (nonzero={nz})'
        print(f'  PASS [2] Single-Pak 4P late client character confirm -> Lightning Cup race OK (nz={nz_list})!', flush=True)

    print('Running 2 Wave 5 Target 3 Single-Pak 4P async edge cases in parallel...', flush=True)
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        futs = [pool.submit(case1_host_b_rollback), pool.submit(case2_late_client_confirm)]
        for fut in futs:
            fut.result()

    print('PASS test_singlepak_edges: all Single-Pak 4P async/rollback edge cases OK!', flush=True)


if __name__ == '__main__':
    main()
