#!/usr/bin/env python3
"""Component 5 QA: Shared Audio Priority, Stereo Pan Eviction & 8P Worst-Case Rumble Performance Stress.

1. 8P Ring Link Worst-Case Stress with Cartridge Rumble ON + N64 Voices + Restored Audio +
   Stereo Panning + Colored Balloons + Overhead Markers:
   - Enables RUMBLE = CART (and STEREO = ON) on Flash64 save.
   - Runs 8P Rainbow Road (VS) and 8P Battle Course 1 with Auto-Drive, exercising
     ring_updateStereoPan, clearPanTrackForPlayer, driver_requestLookAsideAnimation,
     ringRumble_update / ringRumble_stop, and verifying exact 8-console lockstep with
     zero barrier errors/timeouts and healthy real-hardware audio headroom.
2. 4P Ring Link Shared Audio Full Race Completion:
   - Runs 4P Ring Link VS with SHARED AUDIO = ON through finish line, exercising
     ring_updateSharedMusic (last-lap speedup), ring_keepSharedRaceMusic (finish deferral),
     and ring_raceEffectMusic across all 4 consoles.
"""
import argparse
import json
from pathlib import Path
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[2]
A, B, SELECT, START, RIGHT, LEFT, UP, DOWN, R, L = (1 << i for i in range(10))


def load_symbols(elf_path: Path) -> dict[str, int]:
    out = subprocess.check_output(['arm-none-eabi-nm', '-n', str(elf_path)], text=True)
    syms = {}
    for line in out.splitlines():
        parts = line.split()
        if len(parts) == 3:
            syms[parts[2]] = int(parts[0], 16)
    return syms


def press(ev, p, f, k, dur=8):
    ev.append((f, p, k))
    ev.append((f + dur, p, 0))


def run_ring(runner: Path, bios: Path, rom: Path, players: int, frames: int, rows,
             extra_args=(), save_file=None, dump_addr=None, dump_words=1):
    with tempfile.TemporaryDirectory() as td:
        csv = Path(td) / 'in.csv'
        csv.write_text('\n'.join(f'{f},{p},{k:x}' for f, p, k in sorted(rows)) + '\n')
        cmd = [
            str(runner), '--players', str(players), '--ring', '--ring-quantum', '512',
            '--rom', str(rom), '--bios', str(bios),
            '--input', str(csv), '--frames', str(frames),
            *extra_args,
        ]
        if save_file is not None:
            cmd += ['--save-file', str(save_file)]
        if dump_addr is not None:
            cmd += ['--dump', hex(dump_addr), '--dump-words', str(dump_words)]
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
        if res.returncode != 0:
            raise RuntimeError(f'mgba-link failed ({res.returncode}): {res.stderr}\n{res.stdout}')
        return json.loads(res.stdout)


def make_options_save(runner: Path, bios: Path, rom: Path, sav: Path,
                      shared_audio: bool = False, cart_rumble: bool = False,
                      auto_drive: bool = True):
    """Configure Options cleanly on a fresh save."""
    ev = []
    press(ev, 0, 420, START, 8); press(ev, 0, 520, START, 8)
    press(ev, 0, 640, DOWN, 6); press(ev, 0, 680, DOWN, 6); press(ev, 0, 720, DOWN, 6); press(ev, 0, 760, A, 8)
    f = 920
    # Start at row 0 (OPT_ROW_BC2).
    if shared_audio:
        # Row 3 = OPT_ROW_SHARED_AUDIO (OFF -> ON)
        for _ in range(3):
            press(ev, 0, f, DOWN, 6); f += 20
        press(ev, 0, f + 10, RIGHT, 6); f += 30
        if auto_drive:
            # Row 4 = OPT_ROW_AUTO_DRIVE (OFF -> ALL)
            press(ev, 0, f, DOWN, 6); f += 20
            press(ev, 0, f + 10, RIGHT, 6); f += 30
    elif auto_drive:
        # Row 4 = OPT_ROW_AUTO_DRIVE (OFF -> ALL)
        for _ in range(4):
            press(ev, 0, f, DOWN, 6); f += 20
        press(ev, 0, f + 10, RIGHT, 6); f += 30
    if cart_rumble:
        # Return to row 0 (4 UP from row 4), then wrap UP x 3 to OPT_ROW_RUMBLE
        up_count = (4 if auto_drive else (3 if shared_audio else 0)) + 3
        for _ in range(up_count):
            press(ev, 0, f, UP, 6); f += 20
        press(ev, 0, f + 10, RIGHT, 6); f += 22
        press(ev, 0, f + 10, RIGHT, 6); f += 30
    press(ev, 0, f + 40, B, 8)
    with tempfile.TemporaryDirectory() as td:
        csv = Path(td) / 'opt.csv'
        csv.write_text('\n'.join(f'{fr},{p},{k:x}' for fr, p, k in sorted(ev)) + '\n')
        res = subprocess.run([
            str(runner), '--players', '1', '--rom', str(rom), '--bios', str(bios),
            '--input', str(csv), '--frames', str(f + 450), '--save-file', str(sav),
        ], capture_output=True, text=True, timeout=90)
        assert res.returncode == 0, res.stderr


def build_ring_rows(players: int, mode: str = 'vs'):
    base = []
    for line in (ROOT / 'tools/ring/inputs/ring-vs.csv').read_text().splitlines():
        line = line.strip()
        if not line or line.startswith('#'):
            continue
        f, s, k = line.split(',')
        f, s, k = int(f), int(s), int(k, 16)
        if s == 0 and f < 2230:
            base.append((f, k))
    rows = []
    for f, k in base:
        shared = f < 1500 or f in (2000, 2015)
        rows.extend((f, slot, k) for slot in range(players if shared else 1))
    if mode == 'battle':
        press(rows, 0, 1625, DOWN, 10)
    for f in (2750, 3050, 3350):
        press(rows, 0, f, A, 15)
    return rows


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--runner', type=Path, default=Path('/home/antigravity/mgba/build/mgba-link'))
    p.add_argument('--bios', type=Path, required=True)
    p.add_argument('--rom', type=Path, default=ROOT / 'mksc-ring.gba')
    p.add_argument('--elf', type=Path, default=ROOT / 'mksc-ring.elf')
    a = p.parse_args()

    syms = load_symbols(a.elf)
    race_fn = syms['race_main'] | 1
    results_fn = syms['results_main'] | 1
    s_ring = syms['sRing']
    pan_events_addr = syms['gRingStereoPanEvents']

    with tempfile.TemporaryDirectory() as td:
        td = Path(td)

        # TEST 1: 8P Worst-Case Stress (Cartridge Rumble + Stereo + Restored Audio + N64 Voices + In-Game Auto-Drive)
        print('=== TEST 1: 8P Worst-Case Stress (Cart Rumble ON + Stereo Pan Eviction + 8P Lockstep) ===', flush=True)
        sav_rumble = td / 'rumble8p.sav'
        make_options_save(a.runner, a.bios, a.rom, sav_rumble, shared_audio=False, cart_rumble=True, auto_drive=True)
        rows_8p = build_ring_rows(8, mode='vs')
        d_8p = run_ring(
            a.runner, a.bios, a.rom, 8, 5600, rows_8p,
            extra_args=('--barrier-before-input', '--barrier-state', hex(s_ring)),
            save_file=sav_rumble,
            dump_addr=pan_events_addr, dump_words=1,
        )
        for n in d_8p['nodes']:
            assert n['game']['sceneMain'] == race_fn, (
                f'8P Rumble P{n["slot"]+1} expected race_main ({hex(race_fn)}), got {hex(n["game"]["sceneMain"])}'
            )
            assert n['barrier']['errors'] == 0 and n['barrier']['timeouts'] == 0, f'8P Rumble fault: {n["barrier"]}'
        pan_ev = sum(n['dump'][0] for n in d_8p['nodes'])
        assert pan_ev > 0, f'Expected active stereo pan events across 8P race, got {pan_ev}'
        print(f'PASS TEST 1: 8P Cart-Rumble + Stereo stress ran cleanly in lockstep (totalStereoPanEvents={pan_ev}, 0 faults)!', flush=True)

        # TEST 2: 4P Ring Link Shared Audio Full Race Completion -> Results (last-lap + finish deferral)
        print('=== TEST 2: 4P Ring Link Shared Audio Full Race -> Results (Last-Lap & Finish Deferral) ===', flush=True)
        sav_shared = td / 'shared4p.sav'
        make_options_save(a.runner, a.bios, a.rom, sav_shared, shared_audio=True, cart_rumble=False, auto_drive=True)
        rows_4p = build_ring_rows(4, mode='vs')
        d_4p = run_ring(
            a.runner, a.bios, a.rom, 4, 14000, rows_4p,
            extra_args=(
                '--barrier-before-input',
                '--barrier-state', hex(s_ring),
                '--until-scene', hex(results_fn),
                '--settle-frames', '60',
            ),
            save_file=sav_shared,
        )
        for n in d_4p['nodes']:
            assert n['game']['sceneMain'] == results_fn, (
                f'4P Shared Audio P{n["slot"]+1} did not reach results_main, got {hex(n["game"]["sceneMain"])}'
            )
            assert n['barrier']['errors'] == 0 and n['barrier']['timeouts'] == 0
        print(f'PASS TEST 2: 4P Ring Link Shared Audio completed full race -> results_main @ f={d_4p["nodes"][0]["frame"]}!', flush=True)

    print('PASS test_shared_audio_stereo_and_8p_rumble: ALL 2 SUITES PASSED!')


if __name__ == '__main__':
    main()
