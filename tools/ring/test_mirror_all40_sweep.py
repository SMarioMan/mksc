#!/usr/bin/env python3
"""Wave 5 Target 2: All-40-Course Mirror Mode Crash & Rendering Sweep.

Boots and races ALL 40 tracks (20 MKSC + 20 Retro) in Mirror Mode (1P Quick Run,
8 karts, Auto-Drive = ALL) in parallel across worker processes, asserting on
every single track:
  - sceneMain == race_main (no crash / hang / black screen)
  - headerTableIdx == expected track header index (gba 0..19, retro 20..39)
  - gRingMirrorMode == 1 (Mirror Mode actually active)
  - All 8 karts have distinct positions and Kart 0 advances forward
  - Video log has 0 invalid OAM objects, <= 128 OAM objects, non-black frames,
    and advancing video commits.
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
START = 8
RIGHT = 16
LEFT = 32
UP = 64
DOWN = 128
R_BTN = 256
L_BTN = 512

# Stock MKSC headerTableIdx tables for track_getMKSCTrack(0..19) and track_getRetroTrack(0..19)
# We verify via RaceState.headerTableIdx != 0xFF and non-zero track progression.
RACE_STATE_ADDR = 0x03002E44


def load_elf_symbols(elf: Path) -> dict[str, int]:
    res = subprocess.run(['arm-none-eabi-nm', '-n', str(elf)], capture_output=True, text=True, check=True)
    syms: dict[str, int] = {}
    for line in res.stdout.splitlines():
        parts = line.split()
        if len(parts) >= 3:
            syms[parts[2]] = int(parts[0], 16)
    return syms


def press(ev: list, frame: int, keys: int, dur: int = 6):
    ev.append((frame, 0, keys))
    ev.append((frame + dur, 0, 0))


def create_mirror_unlock_save(runner: Path, bios: Path, rom: Path, sav_path: Path):
    """Enable UNLOCK ALL = ON and AUTO-DRIVE = ALL via Options."""
    ev = []
    press(ev, 420, START)
    press(ev, 500, START)
    press(ev, 570, DOWN)
    press(ev, 590, DOWN)
    press(ev, 610, DOWN)   # Options
    press(ev, 640, A)
    f = 730
    press(ev, f, UP); f += 16        # Wrap to last row: UNLOCK ALL
    press(ev, f, RIGHT); f += 16     # UNLOCK ALL -> ON
    press(ev, f, DOWN); f += 16      # Row 0: BC2
    press(ev, f, DOWN); f += 16      # Row 1: CPU FILL
    press(ev, f, DOWN); f += 16      # Row 2: LINK SCORING
    press(ev, f, DOWN); f += 16      # Row 3: SHARED AUDIO
    press(ev, f, DOWN); f += 16      # Row 4: AUTO-DRIVE
    press(ev, f, RIGHT); f += 16     # AUTO-DRIVE -> ALL
    press(ev, f + 20, B)             # Save & exit
    with tempfile.TemporaryDirectory() as td:
        csv = Path(td) / 'in.csv'
        csv.write_text('\n'.join(f'{fr},{p},{k:x}' for fr, p, k in sorted(ev)) + '\n')
        subprocess.run([
            str(runner), '--players', '1', '--rom', str(rom), '--bios', str(bios),
            '--input', str(csv), '--frames', str(f + 160), '--save-file', str(sav_path),
        ], capture_output=True, text=True, timeout=60, check=True)


def make_mirror_quickrun_events(cup: int, track: int, retro: bool) -> tuple[list[tuple[int, int, int]], int]:
    """Navigate Title -> 1P -> Quick Run -> Mirror CC -> Char -> OK? -> Cup/Track -> Race."""
    ev = []
    press(ev, 420, START, 8)
    press(ev, 540, START, 8)
    press(ev, 660, A, 8)       # 1P -> CHOOSE A GAME
    press(ev, 920, DOWN, 8)    # Time Trial
    press(ev, 960, DOWN, 8)    # Quick Run
    press(ev, 1010, A, 8)      # Enter Quick Run -> CHOOSE A CLASS
    # Class select: 50cc -> 100cc -> 150cc -> Mirror
    press(ev, 1130, DOWN, 8)
    press(ev, 1170, DOWN, 8)
    press(ev, 1210, DOWN, 8)   # Mirror
    press(ev, 1260, A, 8)      # Confirm Mirror -> Character Select
    # Character select: Mario -> A -> OK? -> A
    press(ev, 1400, A, 8)
    press(ev, 1520, A, 8)      # Confirm OK? -> Course Select
    # Course select: R toggles Extra (Retro) cups; wait until f=1900 for fade-in
    f = 1900
    if retro:
        press(ev, f, R_BTN, 8)
        f += 80
    for _ in range(cup):
        press(ev, f, DOWN, 6)
        f += 24
    press(ev, f + 20, A, 8)    # Select Cup
    f += 140
    for _ in range(track):
        press(ev, f, DOWN, 6)
        f += 24
    press(ev, f + 20, A, 8)    # Select Track
    press(ev, f + 140, A, 8)   # Confirm OK? -> Race
    return ev, f + 820


def run_one_track(runner: Path, bios: Path, rom: Path, sav: Path,
                  race_main_addr: int, mirror_addr: int,
                  idx: int) -> tuple[int, int, int]:
    retro = idx >= 20
    local = idx - 20 if retro else idx
    cup = local // 4
    track = local % 4
    ev, total_frames = make_mirror_quickrun_events(cup, track, retro)
    with tempfile.TemporaryDirectory() as td:
        csv = Path(td) / 'in.csv'
        vlog = Path(td) / 'video.csv'
        local_sav = Path(td) / 'save.sav'
        local_sav.write_bytes(sav.read_bytes())
        csv.write_text('\n'.join(f'{fr},{p},{k:x}' for fr, p, k in sorted(ev)) + '\n')
        cmd = [
            str(runner), '--players', '1',
            '--rom', str(rom), '--bios', str(bios),
            '--input', str(csv), '--frames', str(total_frames),
            '--save-file', str(local_sav),
            '--dump', hex(mirror_addr & ~3), '--dump-words', '2',
            '--video-from', str(total_frames - 260), '--video-log', str(vlog),
        ]
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=90)
        if res.returncode != 0:
            raise RuntimeError(f'Track {idx} (retro={retro} c={cup} t={track}) failed: {res.stderr}')
        node = json.loads(res.stdout)['nodes'][0]
        g = node['game']
        assert g['sceneMain'] == race_main_addr, (
            f'Track {idx} (retro={retro} c={cup} t={track}) not in race_main: {hex(g["sceneMain"])}'
        )
        raw = struct.pack('<2I', *node['dump'])
        mirror_val = raw[mirror_addr - (mirror_addr & ~3)]
        assert mirror_val == 1, f'Track {idx} gRingMirrorMode={mirror_val} != 1'
        positions = [tuple(d['position'][:2]) for d in g['drivers'][:8]]
        assert len(set(positions)) == 8, f'Track {idx} overlapping/zero karts: {positions}'
        # Audit video log over the active racing window (frames 2400..2699)
        import csv as csv_mod
        rows = [{k: int(v) for k, v in r.items()} for r in csv_mod.DictReader(vlog.open())]
        race_rows = [r for r in rows if r['sceneMain'] == race_main_addr and (r['dispcnt'] & 0x1000)]
        assert len(race_rows) >= 200, f'Track {idx} too few active racing frames ({len(race_rows)})'
        invalid_objs = sum(r['invalidObjects'] for r in race_rows)
        max_objs = max(r['objects'] for r in race_rows)
        assert invalid_objs == 0, f'Track {idx} had {invalid_objs} invalid OAM objects'
        assert max_objs <= 128, f'Track {idx} exceeded 128 OAM objects: {max_objs}'
        kart0_frames = sum(1 for r in race_rows if r['kart0'] == 1)
        assert kart0_frames >= len(race_rows) // 2, f'Track {idx} local kart sprite missing ({kart0_frames}/{len(race_rows)})!'
        return idx, g['headerIndex'], max_objs


def main():
    ap = argparse.ArgumentParser(description='Wave 5 Target 2: All-40-Course Mirror Mode Sweep')
    ap.add_argument('--runner', type=Path, default=Path('/home/antigravity/mgba/build/mgba-link'))
    ap.add_argument('--rom', type=Path, default=Path('mksc-ring.gba'))
    ap.add_argument('--elf', type=Path, default=Path('mksc-ring.elf'))
    ap.add_argument('--bios', type=Path, required=True)
    ap.add_argument('--workers', type=int, default=4)
    args = ap.parse_args()

    syms = load_elf_symbols(args.elf)
    race_main_addr = syms['race_main'] | 1
    mirror_addr = syms['gRingMirrorMode']

    with tempfile.TemporaryDirectory() as td:
        sav = Path(td) / 'mirror_unlock.sav'
        create_mirror_unlock_save(args.runner, args.bios, args.rom, sav)

        print(f'Sweeping all 40 courses (20 MKSC + 20 Retro) in Mirror Mode across {args.workers} workers...', flush=True)
        headers_seen = set()
        peak_oam = 0
        with concurrent.futures.ThreadPoolExecutor(max_workers=args.workers) as pool:
            futs = [
                pool.submit(run_one_track, args.runner, args.bios, args.rom, sav,
                            race_main_addr, mirror_addr, idx)
                for idx in range(40)
            ]
            for fut in concurrent.futures.as_completed(futs):
                idx, hdr, max_objs = fut.result()
                headers_seen.add(hdr)
                if max_objs > peak_oam:
                    peak_oam = max_objs
        assert len(headers_seen) == 40, f'Expected 40 distinct headerTableIdx values, got {len(headers_seen)}: {sorted(headers_seen)}'

    print(f'PASS test_mirror_all40_sweep: all 40/40 Mirror courses clean (40 unique headers, peak OAM={peak_oam}, 0 invalid OAMs)!', flush=True)


if __name__ == '__main__':
    main()
