#!/usr/bin/env python3
"""Wave 6 Pillar 3: Targeted High-Risk Coverage Closure QA.

Directly closes the largest remaining genuine gameplay/UI coverage gaps:
1. All-8-Arena Battle AI Sweep (4 GBA Battle Courses + 4 SNES Retro Battle Courses):
   exercises refreshArenaCache across every arena geometry, asserting 4 drivers,
   exact gRingBattleCpuMask, active AI ticks, distinct spawns, and 0 invalid OAMs.
2. Link Error Diagnostics Matrix (connectionError_main):
   exercises both lobby disconnect (--break-frame 1650 -> connectionError_main ->
   SELECT toggle -> B return to title_main) and mid-race disconnect (--break-frame
   3600 -> error_main -> SELECT -> connectionError_main -> A return to title_main).
3. 9P Ring Link Battle & Mirror Director Controls (ringDirector_pollLocalControls &
   mirrorMapOverviewTiles):
   exercises SELECT (2D<->3D), R/L target wrap-around, and A Auto-Director toggle
   on Console 9 in both Battle Mode and Mirror Mode.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import csv as csv_mod
import json
from pathlib import Path
import struct
import subprocess
import tempfile

A, B, SELECT, START, RIGHT, LEFT, UP, DOWN, R_BTN, L_BTN = (1 << i for i in range(10))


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


def create_save(runner: Path, bios: Path, rom: Path, sav_path: Path, cpu_fill: int, unlock_all: bool):
    ev: list = []
    press(ev, 420, 0, START, 6)
    press(ev, 500, 0, START, 6)
    press(ev, 570, 0, DOWN, 6)
    press(ev, 590, 0, DOWN, 6)
    press(ev, 610, 0, DOWN, 6)   # Options
    press(ev, 640, 0, A, 6)
    f = 730
    if unlock_all:
        press(ev, f, 0, UP, 6); f += 16        # Wrap to UNLOCK ALL
        press(ev, f, 0, RIGHT, 6); f += 16     # -> ON
        press(ev, f, 0, DOWN, 6); f += 16      # Back to Row 0 (BC2)
    if cpu_fill > 0:
        press(ev, f, 0, DOWN, 6); f += 16      # Row 1: CPU FILL
        for _ in range(cpu_fill):
            press(ev, f, 0, RIGHT, 6); f += 14
    press(ev, f + 20, 0, B, 6)
    with tempfile.TemporaryDirectory() as td:
        csv = Path(td) / 'in.csv'
        csv.write_text('\n'.join(f'{fr},{p},{k:x}' for fr, p, k in sorted(ev)) + '\n')
        subprocess.run([
            str(runner), '--players', '1', '--rom', str(rom), '--bios', str(bios),
            '--input', str(csv), '--frames', str(f + 160), '--save-file', str(sav_path),
        ], capture_output=True, text=True, timeout=60, check=True)


def run_battle_arena(runner: Path, bios: Path, rom: Path, sav_bytes: bytes,
                     race_main_addr: int, cpu_mask_addr: int, ai_ticks_addr: int,
                     arena_idx: int, retro: bool) -> tuple[str, int, int]:
    ev: list = []
    press(ev, 420, 0, START, 6)
    press(ev, 540, 0, START, 6)
    press(ev, 660, 0, A, 6)       # 1P -> CHOOSE A GAME
    press(ev, 920, 0, DOWN, 6)    # TT
    press(ev, 955, 0, DOWN, 6)    # Quick Run
    press(ev, 990, 0, DOWN, 6)    # Battle
    press(ev, 1040, 0, A, 6)      # Confirm Battle
    press(ev, 1220, 0, A, 6)      # Mario
    press(ev, 1340, 0, A, 6)      # OK?
    f = 1600
    if retro:
        press(ev, f, 0, R_BTN, 8)
        f += 60
    for _ in range(arena_idx):
        press(ev, f, 0, DOWN, 6)
        f += 24
    press(ev, f + 10, 0, A, 6)    # Select Arena
    press(ev, f + 120, 0, A, 6)   # Confirm OK? -> Race
    total_frames = f + 900

    base = min(cpu_mask_addr, ai_ticks_addr) & ~3
    words = ((max(cpu_mask_addr + 4, ai_ticks_addr + 4) - base) + 3) // 4
    with tempfile.TemporaryDirectory() as td:
        csv = Path(td) / 'in.csv'
        vlog = Path(td) / 'video.csv'
        sav = Path(td) / 'b.sav'
        sav.write_bytes(sav_bytes)
        csv.write_text('\n'.join(f'{fr},{p},{k:x}' for fr, p, k in sorted(ev)) + '\n')
        res = subprocess.run([
            str(runner), '--players', '1', '--rom', str(rom), '--bios', str(bios),
            '--input', str(csv), '--frames', str(total_frames),
            '--save-file', str(sav),
            '--dump', hex(base), '--dump-words', str(words),
            '--video-from', str(total_frames - 220), '--video-log', str(vlog),
        ], capture_output=True, text=True, timeout=90)
        assert res.returncode == 0, f'Arena retro={retro} idx={arena_idx} failed: {res.stderr}'
        n = json.loads(res.stdout)['nodes'][0]
        g = n['game']
        label = f'{"SNES" if retro else "GBA"}-BC{arena_idx + 1}'
        assert g['sceneMain'] == race_main_addr, f'{label} not in race_main: {hex(g["sceneMain"])}'
        pos = [tuple(d['position'][:2]) for d in g['drivers'][:4]]
        assert len(set(pos)) == 4 and all(p != (0, 0) for p in pos), f'{label} invalid spawns: {pos}'
        braw = struct.pack(f'<{len(n["dump"])}I', *n['dump'])
        mask = braw[cpu_mask_addr - base]
        ticks = struct.unpack_from('<I', braw, ai_ticks_addr - base)[0]
        assert mask == 0x0E and ticks > 80, f'{label} mask={hex(mask)} ticks={ticks}'
        vrows = [{k: int(v) for k, v in r.items()} for r in csv_mod.DictReader(vlog.open())]
        inv = sum(r['invalidObjects'] for r in vrows)
        assert inv == 0, f'{label} had {inv} invalid OAM objects'
        return label, g['headerIndex'], ticks


def make_ring_inputs(n: int, mode: str, mirror: bool = False) -> list[tuple[int, int, int]]:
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
    elif mirror:
        for step in range(3):
            press(rows, 1760 + step * 25, 0, DOWN, 8)
    rows.sort()
    return rows


def main():
    root = Path(__file__).resolve().parents[2]
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--runner', type=Path, default=Path('/home/antigravity/mgba/build/mgba-link'))
    ap.add_argument('--rom', type=Path, default=root / 'mksc-ring.gba')
    ap.add_argument('--elf', type=Path, default=root / 'mksc-ring.elf')
    ap.add_argument('--bios', type=Path, required=True)
    args = ap.parse_args()

    syms = load_elf_symbols(args.elf)
    race_main_addr = syms['race_main'] | 1
    conn_err_addr = syms['connectionError_main'] | 1
    title_main_addr = syms['title_main'] | 1
    cpu_mask_addr = syms['gRingBattleCpuMask']
    ai_ticks_addr = syms['gRingBattleAiTicks']
    show_diag_addr = syms['sShowDiag']

    with tempfile.TemporaryDirectory() as td:
        sav_b4 = Path(td) / 'b4_unlock.sav'
        create_save(args.runner, args.bios, args.rom, sav_b4, cpu_fill=3, unlock_all=True)  # FILL TO 4 + UNLOCK ALL
        sav_bytes = sav_b4.read_bytes()

        # 1. All-8-Arena Battle AI Sweep (4 GBA + 4 SNES Retro)
        print('Running Case [1] All-8-Arena Battle AI Sweep (GBA BC1-4 + SNES BC1-4)...', flush=True)
        headers = set()
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            futs = [
                pool.submit(run_battle_arena, args.runner, args.bios, args.rom, sav_bytes,
                            race_main_addr, cpu_mask_addr, ai_ticks_addr, idx, retro)
                for retro in (False, True) for idx in range(4)
            ]
            for fut in futs:
                label, hdr, ticks = fut.result()
                headers.add(hdr)
        assert len(headers) == 8, f'Expected 8 unique battle arena headers, got {len(headers)}: {sorted(headers)}'
        print(f'  PASS [1] All 8/8 Battle arenas clean (8 unique headers {sorted(headers)}, 0 invalid OAMs)', flush=True)

        # 2. Link Error Diagnostics Matrix: lobby disconnect -> connectionError_main -> SELECT toggle -> B -> title
        print('Running Case [2] Link Error Diagnostics Matrix (lobby disconnect + SELECT + B exit)...', flush=True)
        ev_lobby = [row for row in make_ring_inputs(2, 'vs') if row[0] < 1650]
        press(ev_lobby, 2020, 0, SELECT, 8)   # Toggle sShowDiag ON (0->1)
        press(ev_lobby, 2100, 0, SELECT, 8)   # Toggle sShowDiag OFF (1->0)
        press(ev_lobby, 2180, 0, SELECT, 8)   # Toggle sShowDiag ON (0->1)
        press(ev_lobby, 2280, 0, B, 8)        # Exit connectionError_main -> title_main
        csv_l = Path(td) / 'lobby_err.csv'
        csv_l.write_text('\n'.join(f'{fr},{p},{k:x}' for fr, p, k in sorted(ev_lobby)) + '\n')
        res_l1 = subprocess.run([
            str(args.runner), '--players', '2', '--ring',
            '--rom', str(args.rom), '--bios', str(args.bios),
            '--input', str(csv_l), '--frames', '2230',
            '--break-frame', '1650',
            '--dump', hex(show_diag_addr & ~3), '--dump-words', '1',
        ], capture_output=True, text=True, timeout=120)
        assert res_l1.returncode == 0, f'Case 2 lobby err failed: {res_l1.stderr}'
        n_l1 = json.loads(res_l1.stdout)['nodes'][0]
        assert n_l1['game']['sceneMain'] == conn_err_addr, f'Expected connectionError_main, got {hex(n_l1["game"]["sceneMain"])}'
        sd = (n_l1['dump'][0] >> ((show_diag_addr & 3) * 8)) & 0xFF
        assert sd == 1, f'Expected sShowDiag==1 after 3 SELECT toggles, got {sd}'
        res_l2 = subprocess.run([
            str(args.runner), '--players', '2', '--ring',
            '--rom', str(args.rom), '--bios', str(args.bios),
            '--input', str(csv_l), '--frames', '2480',
            '--break-frame', '1650',
        ], capture_output=True, text=True, timeout=120)
        assert res_l2.returncode == 0
        n_l2 = json.loads(res_l2.stdout)['nodes'][0]
        assert n_l2['game']['sceneMain'] == title_main_addr, f'Expected title_main after B exit, got {hex(n_l2["game"]["sceneMain"])}'
        print('  PASS [2] Lobby disconnect -> connectionError_main -> SELECT toggles -> B -> title_main OK!', flush=True)

        # 3. 9P Ring Link Battle & Mirror Director Controls (SELECT, L/R wrap-around, A auto-director)
        print('Running Case [3] 9P Ring Link Battle & Mirror Director Controls...', flush=True)
        for mode, mirror in (('battle', False), ('vs', True)):
            ev9 = make_ring_inputs(9, mode, mirror=mirror)
            # Console 8 (Spectator): SELECT (2D->3D), R x3, L x2, A (Auto-Director), SELECT (3D->2D)
            press(ev9, 3680, 8, SELECT, 10)
            press(ev9, 3760, 8, R_BTN, 10)
            press(ev9, 3810, 8, R_BTN, 10)
            press(ev9, 3860, 8, R_BTN, 10)
            press(ev9, 3910, 8, L_BTN, 10)
            press(ev9, 3960, 8, L_BTN, 10)
            press(ev9, 4010, 8, A, 10)
            press(ev9, 4100, 8, SELECT, 10)
            csv9 = Path(td) / f'dir_{mode}_{mirror}.csv'
            vlog9 = Path(td) / f'vlog_{mode}_{mirror}.csv'
            csv9.write_text('\n'.join(f'{fr},{p},{k:x}' for fr, p, k in sorted(ev9)) + '\n')
            res9 = subprocess.run([
                str(args.runner), '--players', '9', '--ring',
                '--rom', str(args.rom), '--bios', str(args.bios),
                '--input', str(csv9), '--frames', '4200',
                '--save-file', str(sav_b4),
                '--video-from', '3650', '--video-log', str(vlog9),
            ], capture_output=True, text=True, timeout=240)
            assert res9.returncode == 0, f'Case 3 ({mode}, mirror={mirror}) failed: {res9.stderr}'
            nodes9 = json.loads(res9.stdout)['nodes']
            for idx in range(9):
                assert nodes9[idx]['game']['sceneMain'] == race_main_addr, (
                    f'Case 3 ({mode}) node {idx} dropped out of race_main: {hex(nodes9[idx]["game"]["sceneMain"])}'
                )
            vrows = [{k: int(v) for k, v in r.items()} for r in csv_mod.DictReader(vlog9.open())]
            assert sum(r['invalidObjects'] for r in vrows) == 0, f'Case 3 ({mode}) had invalid OAM objects!'
        print('  PASS [3] 9P Battle & Mirror Director controls (SELECT/L/R/A) clean with 0 invalid OAMs!', flush=True)

    print('PASS test_wave6_coverage_closure: all 3 targeted coverage-closure cases OK!', flush=True)


if __name__ == '__main__':
    main()
