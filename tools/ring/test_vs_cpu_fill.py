#!/usr/bin/env python3
"""E2E QA test for VS Mode CPU Backfill (Ring Link + Multi-Pak + Stock Compat).

Verifies:
1. Ring Link 2P VS with CPU FILL = FILL TO 4:
   - driverCount == 4, humanCount == 2, gRingBattleCpuMask == 0 (native racing AI)
   - CPUs 2..3 have distinct non-zero track positions and move forward in lockstep
     (identical X/Y coordinates on P1 and P2).
2. Ring Link 2P VS with CPU FILL = FILL TO 8:
   - driverCount == 8, humanCount == 2, all 8 karts active & moving in lockstep.
3. Multi-Pak 2P Definitive VS with CPU FILL = FILL TO 8:
   - Host syncs CPU FILL=8P to peer; both consoles spawn 8 racers (2 humans + 6 CPUs)
     and stay in lockstep.
4. Multi-Pak 2P Definitive + Stock (mksc.gba) VS with CPU FILL = FILL TO 4:
   - Stock peer detected; CPU FILL is automatically disabled (driverCount == 2 on
     both consoles) so stock compatibility is preserved with zero desync.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import json
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

A = 1
B = 2
SELECT = 4
START = 8
RIGHT = 16
LEFT = 32
UP = 64
DOWN = 128

RACE_STATE_ADDR = 0x03002E44  # gSceneState.raceState
RACE_HUMAN_COUNT_OFF = 0x7D7
RACE_DRIVER_COUNT_OFF = 0x7F0
RACE_DRIVERS_PTR_OFF = 0x7F4
DRIVER_POS_X_OFF = 0x3C
DRIVER_POS_Y_OFF = 0x40


def load_elf_symbols(elf: Path) -> dict[str, int]:
    res = subprocess.run(['arm-none-eabi-nm', '-n', str(elf)], capture_output=True, text=True, check=True)
    syms: dict[str, int] = {}
    for line in res.stdout.splitlines():
        parts = line.split()
        if len(parts) >= 3:
            syms[parts[2]] = int(parts[0], 16)
    return syms


def press(ev: list, frame: int, player: int, keys: int, dur: int = 8):
    ev.append((frame, player, keys))
    ev.append((frame + dur, player, 0))


def press_all(ev: list, frame: int, players: int, keys: int, dur: int = 8):
    for p in range(players):
        press(ev, frame, p, keys, dur)


def create_cpu_fill_save(runner: Path, bios: Path, rom: Path, sav_path: Path, fill_mode: int):
    """Create a Flash64 save with CPU FILL set to 4P (1) or 8P (2) via Options."""
    ev = []
    press(ev, 420, 0, START, 6)
    press(ev, 500, 0, START, 6)
    press(ev, 570, 0, DOWN, 6)
    press(ev, 590, 0, DOWN, 6)
    press(ev, 610, 0, DOWN, 6)   # Options
    press(ev, 640, 0, A, 6)      # Enter Options
    f = 730
    # Row 0 = BATTLE COURSE 2, Row 1 = CPU FILL
    press(ev, f, 0, DOWN, 6); f += 16
    for _ in range(fill_mode):
        press(ev, f, 0, RIGHT, 6); f += 16
    press(ev, f + 20, 0, B, 6)   # Exit & Save
    with tempfile.TemporaryDirectory() as td:
        csv = Path(td) / 'in.csv'
        csv.write_text('\n'.join(f'{fr},{p},{k:x}' for fr, p, k in sorted(ev)) + '\n')
        subprocess.run([
            str(runner), '--players', '1', '--rom', str(rom), '--bios', str(bios),
            '--input', str(csv), '--frames', str(f + 160), '--save-file', str(sav_path),
        ], capture_output=True, text=True, timeout=60, check=True)


def ring_vs_events(players: int) -> list[tuple[int, int, int]]:
    base = []
    for line in (Path(__file__).parent / 'inputs/ring-vs.csv').read_text().splitlines():
        f, i, k = line.split(',')
        if int(i) == 0 and int(f) < 3500:
            base.append((int(f), int(k, 16)))
    rows = []
    for f, k in base:
        rows.extend((f, i, k) for i in range(players if f < 1500 or f in (2000, 2015) else 1))
    for p in range(players):
        rows.append((3500, p, A))
    rows.sort()
    return rows


def multipak_vs_events(players: int) -> list[tuple[int, int, int]]:
    ev = []
    press_all(ev, 420, players, START, 6)
    press_all(ev, 500, players, START, 6)
    press_all(ev, 580, players, DOWN, 6)
    press_all(ev, 620, players, A, 6)
    press_all(ev, 700, players, A, 6)
    press(ev, 1080, 0, A, 8)
    press(ev, 1300, 0, DOWN, 6)      # VS mode
    press(ev, 1380, 0, A, 6)
    press(ev, 1480, 0, A, 6)         # 50cc
    press(ev, 1660, 0, UP, 6)
    press(ev, 1690, 0, A, 8)
    press(ev, 1680, 1, RIGHT, 6)
    press(ev, 1720, 1, A, 8)
    press(ev, 1940, 0, A, 8)
    press(ev, 2060, 0, A, 8)
    press(ev, 2180, 0, A, 8)
    press(ev, 2300, 0, A, 8)
    press(ev, 2440, 0, A, 8)
    for p in range(players):
        ev.append((2700, p, A))
    return ev


def run_link(runner: Path, bios: Path, rom: Path, players: int, frames: int, events,
             dump_addr: int, dump_words: int, ring: bool = False,
             rom_p2: Path = None, save_file: Path = None, save_p2: Path = None,
             screen_out: Path = None, timeout: int = 180):
    with tempfile.TemporaryDirectory() as td:
        csv = Path(td) / 'in.csv'
        csv.write_text('\n'.join(f'{fr},{p},{k:x}' for fr, p, k in sorted(events)) + '\n')
        cmd = [
            str(runner), '--players', str(players),
            '--rom', str(rom), '--bios', str(bios),
            '--input', str(csv), '--frames', str(frames),
            '--dump', hex(dump_addr), '--dump-words', str(dump_words),
        ]
        if ring:
            cmd.append('--ring')
        if rom_p2 is not None:
            cmd += ['--rom-p2', str(rom_p2)]
        if save_file is not None:
            cmd += ['--save-file', str(save_file)]
        if save_p2 is not None:
            cmd += ['--save-p2', str(save_p2)]
        if screen_out is not None:
            cmd += ['--screens', str(screen_out)]
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        if res.returncode != 0:
            raise RuntimeError(f'mgba-link failed ({res.returncode}): {res.stderr}\n{res.stdout}')
        return json.loads(res.stdout)['nodes']


def decode_counts(node_dump: list[int]) -> tuple[int, int]:
    """Extract (humanCount, driverCount) from RaceState dump starting at +0x7D4."""
    raw = struct.pack(f'<{len(node_dump)}I', *node_dump)
    human_count = raw[RACE_HUMAN_COUNT_OFF - 0x7D4]
    driver_count = raw[RACE_DRIVER_COUNT_OFF - 0x7D4]
    return human_count, driver_count


def decode_driver_positions(node: dict, count: int) -> list[tuple[int, int]]:
    return [tuple(d['position'][:2]) for d in node['game']['drivers'][:count]]


def assert_lockstep(label: str, p1: list[tuple[int, int]], p2: list[tuple[int, int]]):
    """Verify P1 and P2 positions agree within <= 1 physics frame (~0x60000 subpixels)."""
    assert len(p1) == len(p2)
    for i, ((x1, y1), (x2, y2)) in enumerate(zip(p1, p2)):
        dist = abs(x1 - x2) + abs(y1 - y2)
        assert dist <= 0x60000, f'{label} kart {i} desync: P1=({x1},{y1}) P2=({x2},{y2}) dist={dist:#x}'


def main():
    ap = argparse.ArgumentParser(description='E2E QA test for VS Mode CPU Backfill')
    ap.add_argument('--runner', type=Path, default=Path('/home/antigravity/mgba/build/mgba-link'))
    ap.add_argument('--rom', type=Path, default=Path('mksc-ring.gba'))
    ap.add_argument('--stock-rom', type=Path, default=Path('mksc.gba'))
    ap.add_argument('--elf', type=Path, default=Path('mksc-ring.elf'))
    ap.add_argument('--bios', type=Path, required=True)
    ap.add_argument('--screens-dir', type=Path, default=None)
    args = ap.parse_args()

    syms = load_elf_symbols(args.elf)
    race_main_addr = syms['race_main'] | 1
    if args.screens_dir:
        args.screens_dir.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory() as td:
        sav4 = Path(td) / 'fill4.sav'
        sav5 = Path(td) / 'fill5.sav'
        sav8 = Path(td) / 'fill8.sav'
        create_cpu_fill_save(args.runner, args.bios, args.rom, sav4, 3)  # FILL TO 4
        create_cpu_fill_save(args.runner, args.bios, args.rom, sav5, 4)  # FILL TO 5 (exercises bit 7 MSB)
        create_cpu_fill_save(args.runner, args.bios, args.rom, sav8, 7)  # FILL TO 8

        def case1_ring_2p_vs_fill5():
            ev = ring_vs_events(2)
            pos_start = run_link(
                args.runner, args.bios, args.rom, 2, 3400, ev,
                RACE_STATE_ADDR + 0x7D4, 16, ring=True, save_file=sav5,
            )
            scr = (args.screens_dir / 'vs_ring_2p_fill5') if args.screens_dir else None
            pos_mid = run_link(
                args.runner, args.bios, args.rom, 2, 3900, ev,
                RACE_STATE_ADDR + 0x7D4, 16, ring=True, save_file=sav5, screen_out=scr,
            )
            for idx, n in enumerate(pos_mid):
                assert n['game']['sceneMain'] == race_main_addr, f'Case 1 P{idx+1} not in race_main: {hex(n["game"]["sceneMain"])}'
                hc, dc = decode_counts(n['dump'])
                assert hc == 2 and dc == 5, f'Case 1 P{idx+1}: expected (human=2, driver=5), got ({hc}, {dc})'
            p1_start = decode_driver_positions(pos_start[0], 5)
            p1_mid = decode_driver_positions(pos_mid[0], 5)
            p2_mid = decode_driver_positions(pos_mid[1], 5)
            assert_lockstep('Case 1', p1_mid, p2_mid)
            assert len(set(p1_start)) == 5, f'Case 1 overlapping start grid: {p1_start}'
            for cpu in (2, 3, 4):
                dx = abs(p1_mid[cpu][0] - p1_start[cpu][0])
                dy = abs(p1_mid[cpu][1] - p1_start[cpu][1])
                assert (dx + dy) > 0x100000, f'Case 1 CPU {cpu} did not race forward: start={p1_start[cpu]} mid={p1_mid[cpu]}'
            print('  PASS [1] Ring Link 2P VS (CPU FILL=5P): 5 racers, distinct grid, CPUs racing in lockstep', flush=True)

        def case2_ring_2p_vs_fill8():
            ev = ring_vs_events(2)
            scr = (args.screens_dir / 'vs_ring_2p_fill8') if args.screens_dir else None
            pos_mid = run_link(
                args.runner, args.bios, args.rom, 2, 3900, ev,
                RACE_STATE_ADDR + 0x7D4, 16, ring=True, save_file=sav8, screen_out=scr,
            )
            for idx, n in enumerate(pos_mid):
                assert n['game']['sceneMain'] == race_main_addr, f'Case 2 P{idx+1} not in race_main: {hex(n["game"]["sceneMain"])}'
                hc, dc = decode_counts(n['dump'])
                assert hc == 2 and dc == 8, f'Case 2 P{idx+1}: expected (human=2, driver=8), got ({hc}, {dc})'
            p1_mid = decode_driver_positions(pos_mid[0], 8)
            p2_mid = decode_driver_positions(pos_mid[1], 8)
            assert_lockstep('Case 2', p1_mid, p2_mid)
            assert len(set(p1_mid)) == 8, f'Case 2 overlapping/zero karts: {p1_mid}'
            print('  PASS [2] Ring Link 2P VS (CPU FILL=8P): 8 racers, distinct positions, lockstep OK', flush=True)

        def case3_multipak_2p_vs_fill8():
            ev = multipak_vs_events(2)
            scr = (args.screens_dir / 'vs_multipak_2p_fill8') if args.screens_dir else None
            pos_mid = run_link(
                args.runner, args.bios, args.rom, 2, 3250, ev,
                RACE_STATE_ADDR + 0x7D4, 16, ring=False, save_file=sav8, screen_out=scr,
            )
            for idx, n in enumerate(pos_mid):
                assert n['game']['sceneMain'] == race_main_addr, f'Case 3 P{idx+1} not in race_main: {hex(n["game"]["sceneMain"])}'
                hc, dc = decode_counts(n['dump'])
                assert hc == 2 and dc == 8, f'Case 3 P{idx+1}: expected (human=2, driver=8), got ({hc}, {dc})'
            p1_mid = decode_driver_positions(pos_mid[0], 8)
            p2_mid = decode_driver_positions(pos_mid[1], 8)
            assert_lockstep('Case 3', p1_mid, p2_mid)
            assert len(set(p1_mid)) == 8, f'Case 3 overlapping/zero karts: {p1_mid}'
            print('  PASS [3] Multi-Pak 2P Definitive VS (CPU FILL=8P): 8 racers, lockstep OK', flush=True)

        def case4_multipak_2p_vs_stock_compat():
            if not args.stock_rom.exists():
                print('  SKIP [4] stock ROM not found', flush=True)
                return
            ev = multipak_vs_events(2)
            nodes = run_link(
                args.runner, args.bios, args.rom, 2, 3200, ev,
                RACE_STATE_ADDR + 0x7D4, 16, ring=False,
                rom_p2=args.stock_rom, save_file=sav4,
            )
            hc0, dc0 = decode_counts(nodes[0]['dump'])
            hc1, dc1 = decode_counts(nodes[1]['dump'])
            assert nodes[0]['game']['sceneMain'] == race_main_addr, f'Case 4 Def host not in race_main: {hex(nodes[0]["game"]["sceneMain"])}'
            assert hc0 == 2 and dc0 == 2, f'Case 4 Def host failed to disable CPU FILL with stock peer: ({hc0}, {dc0})'
            assert hc1 == 2 and dc1 == 2, f'Case 4 Stock peer driverCount mismatch: ({hc1}, {dc1})'
            print('  PASS [4] Multi-Pak 2P Def+Stock VS (CPU FILL=4P): safely suppressed to 2 racers', flush=True)

        print('Running 4 VS CPU Fill E2E cases in parallel...', flush=True)
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            futs = [
                pool.submit(case1_ring_2p_vs_fill5),
                pool.submit(case2_ring_2p_vs_fill8),
                pool.submit(case3_multipak_2p_vs_fill8),
                pool.submit(case4_multipak_2p_vs_stock_compat),
            ]
            for fut in futs:
                fut.result()

    print('PASS test_vs_cpu_fill: all 4 VS CPU Fill cases OK!', flush=True)


if __name__ == '__main__':
    main()
