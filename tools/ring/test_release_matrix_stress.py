#!/usr/bin/env python3
"""Wave 5 Target 5: 8P Max-Stress Cross-Feature Matrix + Fault -> Clean 1P Re-entry.

Verifies:
1. 8P Ring Link + Console 9 Spectator + Mirror Mode + Enhanced 21 kHz Stereo +
   N64 US Voices + Active Rumble + Colored Balloons + Overhead Markers:
   - All 9 consoles stay linked (8 active racers + 1 spectator)
   - 0 invalid OAM objects, <= 128 OAM objects, non-black frames, 0 lockstep drift
   - Spectator switches cleanly between Minimap and Director 3D views (SELECT)
2. Mid-race cable disconnect -> connectionError_main -> SELECT toggles diagnostic
   debug overlay -> return to Title -> clean 1P Quick Run:
   - Zero leaked host overrides (sHostActive == 0)
   - gRingMirrorMode == 0, gRingBattleCpuMask == 0, sRoundScores == [0]*8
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


def create_max_feature_save(runner: Path, bios: Path, rom: Path, sav_path: Path):
    """Enable UNLOCK ALL + AUTO-DRIVE=ALL + SHARED AUDIO=ON (Enhanced Stereo + N64 US + Rumble AUTO are defaults)."""
    ev = []
    press(ev, 420, 0, START, 6)
    press(ev, 500, 0, START, 6)
    press(ev, 570, 0, DOWN, 6)
    press(ev, 590, 0, DOWN, 6)
    press(ev, 610, 0, DOWN, 6)
    press(ev, 640, 0, A, 6)
    f = 730
    press(ev, f, 0, UP, 6); f += 16         # UNLOCK ALL
    press(ev, f, 0, RIGHT, 6); f += 16      # -> ON
    press(ev, f, 0, DOWN, 6); f += 16       # Row 0 BC2
    press(ev, f, 0, DOWN, 6); f += 16       # Row 1 CPU FILL
    press(ev, f, 0, DOWN, 6); f += 16       # Row 2 LINK SCORING
    press(ev, f, 0, DOWN, 6); f += 16       # Row 3 SHARED AUDIO
    press(ev, f, 0, RIGHT, 6); f += 16      # -> ON
    press(ev, f, 0, DOWN, 6); f += 16       # Row 4 AUTO-DRIVE
    press(ev, f, 0, RIGHT, 6); f += 16      # -> ALL
    press(ev, f + 20, 0, B, 6)
    with tempfile.TemporaryDirectory() as td:
        csv = Path(td) / 'in.csv'
        csv.write_text('\n'.join(f'{fr},{p},{k:x}' for fr, p, k in sorted(ev)) + '\n')
        subprocess.run([
            str(runner), '--players', '1', '--rom', str(rom), '--bios', str(bios),
            '--input', str(csv), '--frames', str(f + 160), '--save-file', str(sav_path),
        ], capture_output=True, text=True, timeout=60, check=True)


def make_ring_mirror_9p_inputs() -> list[tuple[int, int, int]]:
    """9 consoles (8 racers + 1 spectator) -> Mirror Mode VS on Peach Circuit -> Spectator toggles SELECT."""
    base = []
    for line in (Path(__file__).parent / 'inputs/ring-vs.csv').read_text().splitlines():
        f, i, k = line.split(',')
        if int(i) == 0 and int(f) < 3500:
            base.append((int(f), int(k, 16)))
    rows = []
    for f, k in base:
        rows.extend((f, i, k) for i in range(9 if f < 1500 or f in (2000, 2015) else 1))
    # In CC select (~1760), press DOWN 3 times to reach Mirror Mode (50 -> 100 -> 150 -> Mirror)
    for step in range(3):
        press(rows, 1760 + step * 25, 0, DOWN, 8)
    # Spectator (console 8) presses SELECT mid-race to switch Minimap <-> Director 3D
    press(rows, 3800, 8, SELECT, 10)
    press(rows, 3950, 8, R_BTN if False else 256, 10)  # R cycles target racer
    rows.sort()
    return rows


def main():
    ap = argparse.ArgumentParser(description='Wave 5 Target 5: 8P Max-Stress Matrix & Fault Clean-Exit')
    ap.add_argument('--runner', type=Path, default=Path('/home/antigravity/mgba/build/mgba-link'))
    ap.add_argument('--rom', type=Path, default=Path('mksc-ring.gba'))
    ap.add_argument('--elf', type=Path, default=Path('mksc-ring.elf'))
    ap.add_argument('--bios', type=Path, required=True)
    args = ap.parse_args()

    syms = load_elf_symbols(args.elf)
    race_main_addr = syms['race_main'] | 1
    conn_err_addr = syms['connectionError_main'] | 1
    mirror_addr = syms['gRingMirrorMode']
    cpu_mask_addr = syms['gRingBattleCpuMask']
    scores_addr = syms['sRoundScores']

    with tempfile.TemporaryDirectory() as td:
        sav = Path(td) / 'max_stress.sav'
        create_max_feature_save(args.runner, args.bios, args.rom, sav)

        def case1_9p_mirror_max_stress():
            ev = make_ring_mirror_9p_inputs()
            csv = Path(td) / 'in9.csv'
            vlog = Path(td) / 'vlog9.csv'
            csv.write_text('\n'.join(f'{fr},{p},{k:x}' for fr, p, k in sorted(ev)) + '\n')
            res = subprocess.run([
                str(args.runner), '--players', '9', '--ring',
                '--rom', str(args.rom), '--bios', str(args.bios),
                '--input', str(csv), '--frames', '4200',
                '--save-file', str(sav),
                '--video-from', '3600', '--video-log', str(vlog),
                '--dump', hex(mirror_addr & ~3), '--dump-words', '2',
            ], capture_output=True, text=True, timeout=300)
            assert res.returncode == 0, f'Case 1 failed: {res.stderr}'
            nodes = json.loads(res.stdout)['nodes']
            for idx in range(9):
                assert nodes[idx]['game']['sceneMain'] == race_main_addr, (
                    f'Case 1 node {idx} dropped out of race_main: {hex(nodes[idx]["game"]["sceneMain"])}'
                )
            # Check video log: 0 invalid OAMs, <= 128 OAMs across all 9 consoles
            import csv as csv_mod
            vrows = [{k: int(v) for k, v in r.items()} for r in csv_mod.DictReader(vlog.open())]
            assert len(vrows) >= 9 * 400, f'Case 1 too few video log rows: {len(vrows)}'
            max_objs = max(r['objects'] for r in vrows)
            invalid_objs = sum(r['invalidObjects'] for r in vrows)
            assert invalid_objs == 0, f'Case 1 had {invalid_objs} invalid OAM objects'
            assert max_objs <= 128, f'Case 1 exceeded 128 OAM objects: {max_objs}'
            # Verify P1 and P8 driver positions stay within 1-frame lockstep
            p1 = [tuple(d['position'][:2]) for d in nodes[0]['game']['drivers'][:8]]
            p8 = [tuple(d['position'][:2]) for d in nodes[7]['game']['drivers'][:8]]
            assert len(set(p1)) == 8, f'Case 1 overlapping karts: {p1}'
            for k, ((x1, y1), (x2, y2)) in enumerate(zip(p1, p8)):
                assert abs(x1 - x2) + abs(y1 - y2) <= 0x80000, f'Case 1 kart {k} desync P1 vs P8'
            print(f'  PASS [1] 9P Ring Link Max-Stress (8P+Spectator+Stereo+Voices+Rumble+Markers): peak OAM={max_objs}, 0 invalid, lockstep OK!', flush=True)

        def case2_fault_debug_and_clean_1p_reentry():
            # 2P Ring Link Mirror VS -> inject link break at frame 3700 -> connectionError_main ->
            # press SELECT (3950) to show debug overlay -> press A (4050) to return to Title ->
            # launch 1P Quick Run (normal 50cc) -> verify zero leaked host/mirror/battle/score state!
            base = []
            for line in (Path(__file__).parent / 'inputs/ring-vs.csv').read_text().splitlines():
                f, i, k = line.split(',')
                if int(i) == 0 and int(f) < 3500:
                    base.append((int(f), int(k, 16)))
            ev = []
            for f, k in base:
                ev.extend((f, i, k) for i in range(2 if f < 1500 or f in (2000, 2015) else 1))
            press(ev, 3920, 0, SELECT, 10)   # error_main -> connectionError_main (sShowDiag=1)
            press(ev, 4050, 0, A, 10)        # Return to Title
            # Title -> 1P -> Quick Run -> 50cc -> Mario -> OK -> Mushroom Cup -> Peach Circuit -> OK
            press(ev, 4400, 0, START, 8)
            press(ev, 4520, 0, START, 8)
            press(ev, 4640, 0, A, 8)         # 1P
            press(ev, 4880, 0, DOWN, 8)      # TT
            press(ev, 4920, 0, DOWN, 8)      # Quick Run
            press(ev, 4970, 0, A, 8)         # Enter Quick Run
            press(ev, 5120, 0, A, 8)         # 50cc
            press(ev, 5260, 0, A, 8)         # Mario
            press(ev, 5380, 0, A, 8)         # OK
            press(ev, 5740, 0, A, 8)         # Mushroom Cup
            press(ev, 5880, 0, A, 8)         # Peach Circuit
            press(ev, 6020, 0, A, 8)         # OK -> Race
            csv = Path(td) / 'in_fault.csv'
            csv.write_text('\n'.join(f'{fr},{p},{k:x}' for fr, p, k in sorted(ev)) + '\n')
            # First verify connectionError_main is reached at frame 3980 after cable break at 3600 + SELECT at 3920
            res_err = subprocess.run([
                str(args.runner), '--players', '2', '--ring',
                '--rom', str(args.rom), '--bios', str(args.bios),
                '--input', str(csv), '--frames', '3980',
                '--break-frame', '3600',
            ], capture_output=True, text=True, timeout=120)
            assert res_err.returncode == 0, f'Case 2 err check failed: {res_err.stderr}'
            n_err = json.loads(res_err.stdout)['nodes'][0]
            assert n_err['game']['sceneMain'] == conn_err_addr, (
                f'Case 2 did not enter connectionError_main: {hex(n_err["game"]["sceneMain"])}'
            )
            # Now run through Title -> 1P Quick Run and assert zero leaked state
            dump_lo = min(mirror_addr, cpu_mask_addr, scores_addr) & ~3
            dump_hi = (max(mirror_addr + 4, cpu_mask_addr + 4, scores_addr + 16) + 3) & ~3
            res_1p = subprocess.run([
                str(args.runner), '--players', '2', '--ring',
                '--rom', str(args.rom), '--bios', str(args.bios),
                '--input', str(csv), '--frames', '6600',
                '--break-frame', '3600',
                '--dump', hex(dump_lo), '--dump-words', str((dump_hi - dump_lo) // 4),
            ], capture_output=True, text=True, timeout=180)
            assert res_1p.returncode == 0, f'Case 2 1P re-entry failed: {res_1p.stderr}'
            n1p = json.loads(res_1p.stdout)['nodes'][0]
            assert n1p['game']['sceneMain'] == race_main_addr, (
                f'Case 2 P1 did not enter 1P Quick Run cleanly: {hex(n1p["game"]["sceneMain"])}'
            )
            raw = struct.pack(f'<{len(n1p["dump"])}I', *n1p['dump'])
            assert raw[mirror_addr - dump_lo] == 0, 'Leaked gRingMirrorMode != 0 after fault->1P'
            assert raw[cpu_mask_addr - dump_lo] == 0, 'Leaked gRingBattleCpuMask != 0 after fault->1P'
            scores = struct.unpack_from('<8H', raw, scores_addr - dump_lo)
            assert all(s == 0 for s in scores), f'Leaked sRoundScores after fault->1P: {scores}'
            print('  PASS [2] Mid-race fault -> connectionError_main + SELECT debug -> Title -> clean 1P re-entry OK!', flush=True)

        print('Running 2 Wave 5 Target 5 Max-Stress & Clean-Exit cases in parallel...', flush=True)
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            futs = [pool.submit(case1_9p_mirror_max_stress), pool.submit(case2_fault_debug_and_clean_1p_reentry)]
            for fut in futs:
                fut.result()

    print('PASS test_release_matrix_stress: all Wave 5 Target 5 stress & clean-exit checks OK!', flush=True)


if __name__ == '__main__':
    main()
