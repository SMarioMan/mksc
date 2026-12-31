#!/usr/bin/env python3
"""Wave 5 Target 1: VS & Battle CPU Fill (2..8) Finish, Ranking & Lifecycle QA.

Verifies:
1. Ring Link 2P VS (FILL TO 5): both humans finish -> race ends promptly without
   waiting on slow CPUs -> results_main displays all 5 rows (2 player-colored
   humans + 3 grey CPUs) with exact Modern Scoring sum (10+8+6+4+3 = 31).
2. Ring Link 2P Battle (FILL TO 5) with all humans eliminated (aliveHumans == 0,
   3 CPUs still alive with balloons 3, 1, 2): round ends automatically after the
   75-frame grace period and ranks surviving CPUs descending by balloon count!
3. 1P Battle across new CPU FILL targets (2=1v1, 3, 5, 7): exact driverCount,
   gRingBattleCpuMask, distinct spawns, and active Battle AI ticks.
4. Multi-Pak 2P Definitive VS (FILL TO 4): reaches results_main cleanly with
   4 valid BG0 score rows.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import json
import struct
import subprocess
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

RACE_STATE_ADDR = 0x03002E44
RACE_HUMAN_COUNT_OFF = 0x7D7
RACE_DRIVER_COUNT_OFF = 0x7F0
DRIVERS_BASE = 0x03002E20 + 0x0D78
DRIVER_STRIDE = 0x1A0
DRIVER_BALLOONS_OFF = 0x17D


def load_elf_symbols(elf: Path) -> dict[str, int]:
    res = subprocess.run(['arm-none-eabi-nm', '-n', str(elf)], capture_output=True, text=True, check=True)
    syms: dict[str, int] = {}
    for line in res.stdout.splitlines():
        parts = line.split()
        if len(parts) >= 3:
            syms[parts[2]] = int(parts[0], 16)
    return syms


def press(ev: list, frame: int, player: int, keys: int, dur: int = 6):
    ev.append((frame, player, keys))
    ev.append((frame + dur, player, 0))


def press_all(ev: list, frame: int, players: int, keys: int, dur: int = 6):
    for p in range(players):
        press(ev, frame, p, keys, dur)


def create_save(runner: Path, bios: Path, rom: Path, sav_path: Path, fill_mode: int, auto_drive: bool = False):
    """Configure CPU FILL (0..7) and optional AUTO-DRIVE=ALL via Options."""
    ev = []
    press(ev, 420, 0, START, 6)
    press(ev, 500, 0, START, 6)
    press(ev, 570, 0, DOWN, 6)
    press(ev, 590, 0, DOWN, 6)
    press(ev, 610, 0, DOWN, 6)   # Options
    press(ev, 640, 0, A, 6)
    f = 730
    # Row 0 = BC2, Row 1 = CPU FILL
    press(ev, f, 0, DOWN, 6); f += 16
    for _ in range(fill_mode):
        press(ev, f, 0, RIGHT, 6); f += 16
    if auto_drive:
        # Row 2 = LINK SCORING, Row 3 = SHARED AUDIO, Row 4 = AUTO-DRIVE
        press(ev, f, 0, DOWN, 6); f += 16
        press(ev, f, 0, DOWN, 6); f += 16
        press(ev, f, 0, DOWN, 6); f += 16
        press(ev, f, 0, RIGHT, 6); f += 16  # AUTO-DRIVE = ALL
    press(ev, f + 20, 0, B, 6)   # Save & exit
    with tempfile.TemporaryDirectory() as td:
        csv = Path(td) / 'in.csv'
        csv.write_text('\n'.join(f'{fr},{p},{k:x}' for fr, p, k in sorted(ev)) + '\n')
        subprocess.run([
            str(runner), '--players', '1', '--rom', str(rom), '--bios', str(bios),
            '--input', str(csv), '--frames', str(f + 160), '--save-file', str(sav_path),
        ], capture_output=True, text=True, timeout=60, check=True)


def make_ring_inputs(n: int, mode: str) -> list[tuple[int, int, int]]:
    base = []
    for line in (Path(__file__).parent / 'inputs/ring-vs.csv').read_text().splitlines():
        f, i, k = line.split(',')
        if int(i) == 0 and int(f) < 3500:
            base.append((int(f), int(k, 16)))
    rows = []
    for f, k in base:
        if mode == 'battle' and f in (2500, 2515):
            continue
        rows.extend((f, i, k) for i in range(n if f < 1500 or f in (2000, 2015) else 1))
    if mode == 'battle':
        rows.extend([(1625, 0, DOWN), (1635, 0, 0)])  # VS -> Battle
        for step in range(3):
            rows.extend([(2600 + step * 40, 0, DOWN), (2620 + step * 40, 0, 0)])
    rows.sort()
    return rows


def make_multipak_vs_inputs(players: int) -> list[tuple[int, int, int]]:
    ev = []
    press_all(ev, 420, players, START, 6)
    press_all(ev, 500, players, START, 6)
    press_all(ev, 580, players, DOWN, 6)
    press_all(ev, 620, players, A, 6)
    press_all(ev, 700, players, A, 6)
    press(ev, 1080, 0, A, 8)
    press(ev, 1300, 0, DOWN, 6)   # VS
    press(ev, 1380, 0, A, 6)
    press(ev, 1480, 0, A, 6)      # 50cc
    press(ev, 1660, 0, UP, 6)
    press(ev, 1690, 0, A, 8)
    press(ev, 1680, 1, RIGHT, 6)
    press(ev, 1720, 1, A, 8)
    press(ev, 1940, 0, A, 8)
    press(ev, 2060, 0, A, 8)
    press(ev, 2180, 0, A, 8)
    press(ev, 2300, 0, A, 8)
    press(ev, 2440, 0, A, 8)
    return ev


def make_1p_battle_inputs() -> list[tuple[int, int, int]]:
    ev = []
    press(ev, 420, 0, START, 6)
    press(ev, 540, 0, START, 6)
    press(ev, 660, 0, A, 6)       # 1P -> CHOOSE A GAME
    press(ev, 920, 0, DOWN, 6)    # TT
    press(ev, 955, 0, DOWN, 6)    # Quick Run
    press(ev, 990, 0, DOWN, 6)    # Battle
    press(ev, 1040, 0, A, 6)      # Confirm Battle
    press(ev, 1220, 0, A, 6)      # Mario
    press(ev, 1340, 0, A, 6)      # OK
    press(ev, 1600, 0, A, 6)      # Battle Course 1
    press(ev, 1720, 0, A, 6)      # OK -> enter Battle
    return ev


def run_link(runner: Path, bios: Path, rom: Path, players: int, frames: int, events,
             dump_addr: int, dump_words: int, ring: bool = False,
             save_file: Path = None, until_scene: int = None, barrier_state: int = None,
             settle: int = 0, pokes: list[str] = None, screen_png: Path = None,
             timeout: int = 240):
    with tempfile.TemporaryDirectory() as td:
        csv = Path(td) / 'in.csv'
        csv.write_text('\n'.join(f'{fr},{p},{k:x}' for fr, p, k in sorted(events)) + '\n')
        scr_prefix = Path(td) / 'scr'
        cmd = [
            str(runner), '--players', str(players),
            '--rom', str(rom), '--bios', str(bios),
            '--input', str(csv), '--frames', str(frames),
            '--dump', hex(dump_addr), '--dump-words', str(dump_words),
        ]
        if ring:
            cmd.append('--ring')
        if save_file is not None:
            cmd += ['--save-file', str(save_file)]
        if until_scene is not None:
            cmd += ['--until-scene', hex(until_scene)]
            if barrier_state is not None:
                cmd += ['--barrier-state', hex(barrier_state)]
            if settle:
                cmd += ['--settle-frames', str(settle)]
        for pk in (pokes or []):
            cmd += ['--poke', pk]
        if screen_png is not None:
            cmd += ['--screens', str(scr_prefix)]
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        if res.returncode != 0:
            raise RuntimeError(f'mgba-link failed ({res.returncode}): {res.stderr}\n{res.stdout}')
        if screen_png is not None:
            from PIL import Image
            ppm = Path(f'{scr_prefix}-0.ppm')
            if ppm.exists():
                screen_png.parent.mkdir(parents=True, exist_ok=True)
                Image.open(ppm).save(screen_png)
        return json.loads(res.stdout)['nodes']


def decode_bg0_row_score(bg0_words: list[int], row: int) -> int:
    raw = struct.pack(f'<{len(bg0_words)}I', *bg0_words)
    entries = struct.unpack(f'<{len(bg0_words) * 2}H', raw)
    r_top = (3 + row * 2) * 32
    r_bot = (4 + row * 2) * 32
    digits = []
    for col in (21, 22, 23, 24):
        t_top = entries[r_top + col] & 0x3FF
        t_bot = entries[r_bot + col] & 0x3FF
        if col in (21, 22) and t_top == 0 and t_bot == 0:
            assert not digits, f'Row {row} col {col}: blank after non-blank digit'
            continue
        if 0x180 <= t_top <= 0x189:
            t_top -= 0x80
            t_bot -= 0x80
        assert 0x100 <= t_top <= 0x109, f'Row {row} col {col}: non-digit tile {hex(t_top)}'
        assert t_bot == t_top + 0x20, f'Row {row} col {col}: bot tile mismatch'
        digits.append(t_top - 0x100)
    assert len(digits) >= 2
    val = 0
    for d in digits:
        val = val * 10 + d
    return val


def main():
    ap = argparse.ArgumentParser(description='Wave 5 Target 1: CPU Fill Lifecycle QA')
    ap.add_argument('--runner', type=Path, default=Path('/home/antigravity/mgba/build/mgba-link'))
    ap.add_argument('--rom', type=Path, default=Path('mksc-ring.gba'))
    ap.add_argument('--elf', type=Path, default=Path('mksc-ring.elf'))
    ap.add_argument('--bios', type=Path, required=True)
    ap.add_argument('--screens-dir', type=Path, default=None)
    args = ap.parse_args()

    syms = load_elf_symbols(args.elf)
    race_main_addr = syms['race_main'] | 1
    results_scene = syms['results_main'] | 1
    s_ring = syms['sRing']
    s_places = syms['sPlaces']
    cpu_mask_addr = syms['gRingBattleCpuMask']
    ai_ticks_addr = syms['gRingBattleAiTicks']

    with tempfile.TemporaryDirectory() as td:
        sav_vs5_auto = Path(td) / 'vs5_auto.sav'
        sav_vs4_auto = Path(td) / 'vs4_auto.sav'
        sav_b5 = Path(td) / 'b5.sav'
        create_save(args.runner, args.bios, args.rom, sav_vs5_auto, 4, auto_drive=True)   # FILL TO 5 + Auto-Drive
        create_save(args.runner, args.bios, args.rom, sav_vs4_auto, 3, auto_drive=True)   # FILL TO 4 + Auto-Drive
        create_save(args.runner, args.bios, args.rom, sav_b5, 4, auto_drive=False)        # FILL TO 5

        def case1_ring_2p_vs_fill5_finish():
            ev = make_ring_inputs(2, 'vs')
            scr = (args.screens_dir / 'vs_ring_2p_fill5_results.png') if args.screens_dir else None
            nodes = run_link(
                args.runner, args.bios, args.rom, 2, 26000, ev,
                0x06003800, 384, ring=True, save_file=sav_vs5_auto,
                until_scene=results_scene, barrier_state=s_ring, settle=90, screen_png=scr,
            )
            for idx, n in enumerate(nodes):
                assert n['game']['sceneMain'] == results_scene, f'Case 1 P{idx+1} not in results_main'
            scores = [decode_bg0_row_score(nodes[0]['dump'], r) for r in range(5)]
            assert sum(scores) == 31, f'Case 1 expected 5P Modern sum 31 (10+8+6+4+3), got {scores} (sum={sum(scores)})'
            print(f'  PASS [1] Ring 2P VS (FILL TO 5) finish -> results_main: 5 rows {scores} (sum=31)', flush=True)

        def case2_ring_2p_battle_fill5_all_humans_out():
            ev = make_ring_inputs(2, 'battle')
            # At frame 3700 (active Battle), eliminate both humans (balloons=0) and set the 3 CPUs'
            # balloons to: CPU2=1, CPU3=3, CPU4=2 -> expected top-3 ranking: [3, 4, 2]!
            # Note: field106_0x17d is byte at +0x17D (aligned word at +0x17C, byte 1).
            def balloon_poke(frame: int, slot: int, balloons: int) -> str:
                word_addr = DRIVERS_BASE + slot * DRIVER_STRIDE + 0x17C
                return f'{frame}:{hex(word_addr)}:{hex(balloons << 8)}'
            pokes = [
                balloon_poke(3700, 0, 0),  # Human P1 eliminated
                balloon_poke(3700, 1, 0),  # Human P2 eliminated
                balloon_poke(3700, 2, 1),  # CPU 2: 1 balloon (3rd)
                balloon_poke(3700, 3, 3),  # CPU 3: 3 balloons (1st)
                balloon_poke(3700, 4, 2),  # CPU 4: 2 balloons (2nd)
            ]
            nodes = run_link(
                args.runner, args.bios, args.rom, 2, 4300, ev,
                s_places, 2, ring=True, save_file=sav_b5,
                until_scene=results_scene, barrier_state=s_ring, settle=30, pokes=pokes,
            )
            for idx, n in enumerate(nodes):
                assert n['game']['sceneMain'] == results_scene, f'Case 2 P{idx+1} did not exit Battle on aliveHumans==0'
            places = list(struct.pack('<2I', *nodes[0]['dump'])[:5])
            assert places[:3] == [3, 4, 2], f'Case 2 surviving CPUs not ranked by balloons [3,4,2]: got {places}'
            assert sorted(places[3:5]) == [0, 1], f'Case 2 eliminated humans not in places 4-5: got {places}'
            print(f'  PASS [2] Ring 2P Battle (FILL TO 5) aliveHumans==0: auto-ended & ranked CPUs by balloons {places}', flush=True)

        def case3_1p_battle_odd_and_1v1_fills():
            ev = make_1p_battle_inputs()
            for fill_mode, target in ((1, 2), (2, 3), (4, 5), (6, 7)):
                sav = Path(td) / f'b1p_{target}.sav'
                create_save(args.runner, args.bios, args.rom, sav, fill_mode)
                # Dump counts + cpuMask/aiTicks after countdown (frame 2500)
                nodes = run_link(
                    args.runner, args.bios, args.rom, 1, 2500, ev,
                    RACE_STATE_ADDR + 0x7D4, 16, ring=False, save_file=sav,
                )
                n = nodes[0]
                assert n['game']['sceneMain'] == race_main_addr, f'Case 3 target={target} not in race_main'
                raw = struct.pack(f'<{len(n["dump"])}I', *n['dump'])
                hc = raw[RACE_HUMAN_COUNT_OFF - 0x7D4]
                dc = raw[RACE_DRIVER_COUNT_OFF - 0x7D4]
                assert hc == 1 and dc == target, f'Case 3 target={target}: got (human={hc}, driver={dc})'
                positions = [tuple(d['position'][:2]) for d in n['game']['drivers'][:target]]
                assert len(set(positions)) == target, f'Case 3 target={target} overlapping karts: {positions}'
                # Also verify gRingBattleCpuMask & gRingBattleAiTicks
                base = min(cpu_mask_addr, ai_ticks_addr) & ~3
                words = ((max(cpu_mask_addr + 4, ai_ticks_addr + 4) - base) + 3) // 4
                n2 = run_link(
                    args.runner, args.bios, args.rom, 1, 2500, ev,
                    base, words, ring=False, save_file=sav,
                )[0]
                braw = struct.pack(f'<{len(n2["dump"])}I', *n2['dump'])
                mask = braw[cpu_mask_addr - base]
                ticks = struct.unpack_from('<I', braw, ai_ticks_addr - base)[0]
                exp_mask = ((1 << target) - 1) & ~1
                assert mask == exp_mask and ticks > 100, f'Case 3 target={target}: mask={hex(mask)} exp={hex(exp_mask)} ticks={ticks}'
            print('  PASS [3] 1P Battle CPU FILL targets 2 (1v1), 3, 5, 7: exact counts, masks, spawns & AI ticks', flush=True)

        def case4_multipak_2p_vs_fill4_finish():
            ev = make_multipak_vs_inputs(2)
            nodes = run_link(
                args.runner, args.bios, args.rom, 2, 15500, ev,
                0x06003800, 384, ring=False, save_file=sav_vs4_auto,
            )
            for idx, n in enumerate(nodes):
                assert n['game']['sceneMain'] == results_scene, f'Case 4 P{idx+1} not in results_main'
            scores = [decode_bg0_row_score(nodes[0]['dump'], r) for r in range(4)]
            assert sum(scores) == 28, f'Case 4 expected 4P Modern sum 28 (10+8+6+4), got {scores} (sum={sum(scores)})'
            print(f'  PASS [4] Multi-Pak 2P VS (FILL TO 4) finish -> results_main: 4 rows {scores} (sum=28)', flush=True)

        print('Running 4 Wave 5 Target 1 CPU Fill Lifecycle cases in parallel...', flush=True)
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            futs = [
                pool.submit(case1_ring_2p_vs_fill5_finish),
                pool.submit(case2_ring_2p_battle_fill5_all_humans_out),
                pool.submit(case3_1p_battle_odd_and_1v1_fills),
                pool.submit(case4_multipak_2p_vs_fill4_finish),
            ]
            for fut in futs:
                fut.result()

    print('PASS test_cpu_fill_lifecycle: all 4 CPU Fill lifecycle cases OK!', flush=True)


if __name__ == '__main__':
    main()
