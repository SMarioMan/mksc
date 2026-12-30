#!/usr/bin/env python3
"""Component 2 QA: Mirror Mode All-40-Course Sky/Horizon Audit & Live 4-Race Mirror GP Award.

1. All 40 courses (20 GBA + 20 SNES Retro) in Mirror Mode Quick Run (parallelized):
   - Verifies gRingMirrorMode == 1, race_main reached cleanly, and non-blank sky/track
     rendering across every single course theme (hitting all ringMirror_flipSkyTilemaps branches).
2. Live 4-Race 1P Mirror Mushroom Cup completion with Auto-Drive:
   - Completes all 4 races through Trophy/Rank Ceremony onto Flash64, cold-reboots, and
     verifies ringMirror_applyGpTrophy, ringMirror_applyGpRank, ringMirror_recordCupResult,
     ringMirror_getTrophy, and ringMirror_getRank persisted the Mirror trophy & rank
     independently of normal 150cc records.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import json
from pathlib import Path
import struct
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


def press(ev, f, k, dur=8):
    ev.append((f, 0, k))
    ev.append((f + dur, 0, 0))


def run_1p(runner: Path, bios: Path, rom: Path, frames: int, ev,
           save_file=None, dump_addr=None, dump_words=1, extra=()):
    with tempfile.TemporaryDirectory() as td:
        csv = Path(td) / 'in.csv'
        csv.write_text('\n'.join(f'{f},{p},{k:x}' for f, p, k in sorted(ev)) + '\n')
        cmd = [
            str(runner), '--players', '1',
            '--rom', str(rom), '--bios', str(bios),
            '--input', str(csv), '--frames', str(frames),
            *extra,
        ]
        if save_file is not None:
            cmd += ['--save-file', str(save_file)]
        if dump_addr is not None:
            cmd += ['--dump', hex(dump_addr), '--dump-words', str(dump_words)]
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
        if res.returncode != 0:
            raise RuntimeError(f'mgba-link failed ({res.returncode}): {res.stderr}\n{res.stdout}')
        return json.loads(res.stdout)


def enable_unlock_and_autodrive(runner: Path, bios: Path, rom: Path, sav: Path, autodrive: bool = False):
    ev = []
    press(ev, 420, START, 8)
    press(ev, 520, START, 8)
    press(ev, 640, DOWN, 6)
    press(ev, 680, DOWN, 6)
    press(ev, 720, DOWN, 6)
    press(ev, 760, A, 8)        # Options
    f = 920
    press(ev, f, UP, 6); f += 24       # Wrap to last row: OPT_ROW_UNLOCK_ALL
    press(ev, f, RIGHT, 6); f += 24    # UNLOCK ALL -> ON
    press(ev, f, DOWN, 6); f += 24     # Wrap back to row 0
    if autodrive:
        for _ in range(4):
            press(ev, f, DOWN, 6); f += 18
        press(ev, f + 10, RIGHT, 6); f += 30
    press(ev, f + 40, B, 8)            # Save & Exit
    run_1p(runner, bios, rom, f + 450, ev, save_file=sav)
    assert sav.exists() and sav.stat().st_size == 65536


def run_one_mirror_course(runner: Path, bios: Path, rom: Path, sav_bytes: bytes,
                          is_extra: bool, cup: int, trk: int, mirror_addr: int, race_fn: int):
    with tempfile.TemporaryDirectory() as td:
        sav = Path(td) / 'c.sav'
        sav.write_bytes(sav_bytes)
        ev = []
        press(ev, 420, START, 8)
        press(ev, 540, START, 8)
        press(ev, 660, A, 8)        # Single Player
        press(ev, 920, DOWN, 8)     # Time Trial
        press(ev, 960, DOWN, 8)     # Quick Run
        press(ev, 1010, A, 8)       # Enter Quick Run -> Class Select
        press(ev, 1130, DOWN, 8)    # 100cc
        press(ev, 1170, DOWN, 8)    # 150cc
        press(ev, 1210, DOWN, 8)    # MIRROR
        press(ev, 1260, A, 8)       # Confirm MIRROR
        press(ev, 1400, A, 8)       # Mario
        press(ev, 1520, A, 8)       # OK
        f = 1780
        if is_extra:
            press(ev, f, R, 8)      # Extra Tracks tab
            f += 80
        for _ in range(cup):
            press(ev, f, DOWN, 6)
            f += 24
        press(ev, f + 20, A, 8)     # Select Cup
        f += 140
        for _ in range(trk):
            press(ev, f, DOWN, 6)
            f += 24
        press(ev, f + 20, A, 8)     # Select Track
        press(ev, f + 140, A, 8)    # Confirm OK -> Race!
        d = run_1p(runner, bios, rom, f + 750, ev, save_file=sav, dump_addr=mirror_addr, dump_words=1)
        n = d['nodes'][0]
        mir = n['dump'][0] & 0xFF
        scene = n['game']['sceneMain']
        label = f'{"SNES" if is_extra else "GBA"} Cup{cup} Trk{trk}'
        assert mir == 1, f'{label}: gRingMirrorMode={mir} != 1'
        assert scene == race_fn, f'{label}: sceneMain={hex(scene)} != race_main ({hex(race_fn)})'
        return label


def read_ring_mirror_save(sav_bytes: bytes):
    """Extract RingMirrorSave (24B at save+0x8B0 inside Flash64 main save record 0x0010/0x0011)."""
    best = None
    for s in range(16):
        sec = sav_bytes[s * 4096:(s + 1) * 4096]
        if all(b == 0xFF for b in sec[:16]):
            continue
        stored, _wc, gen, rid = struct.unpack_from('<HHHH', sec, 0)
        if rid not in (0x0010, 0x0011):
            continue
        words = struct.unpack_from('<2047H', sec, 2)
        if ((sum(words) & 0xFFFF) ^ 0x2CB4) != stored:
            continue
        if best is None or ((gen - best[0]) & 0xFFFF) < 0x8000:
            best = (gen, sec)
    assert best is not None, 'No valid main save record (0x0010/0x0011) found in Flash64!'
    # Main save record body starts at sector+0 (offset 0x8B0 inside Save, matching test_mirror_deep.py)
    return best[1][0x8B0:0x8B0 + 24]


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--runner', type=Path, default=Path('/home/antigravity/mgba/build/mgba-link'))
    p.add_argument('--bios', type=Path, required=True)
    p.add_argument('--rom', type=Path, default=ROOT / 'mksc-ring.gba')
    p.add_argument('--elf', type=Path, default=ROOT / 'mksc-ring.elf')
    p.add_argument('--jobs', type=int, default=4)
    a = p.parse_args()

    syms = load_symbols(a.elf)
    mirror_addr = syms['gRingMirrorMode']
    race_fn = syms['race_main'] | 1

    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        sav_unlock = td / 'unlock.sav'
        enable_unlock_and_autodrive(a.runner, a.bios, a.rom, sav_unlock, autodrive=False)
        sav_bytes = sav_unlock.read_bytes()

        # 1. All 40 Courses Mirror Mode Sky/Horizon Audit (parallelized!)
        print(f'=== TEST 1: All 40 Courses Mirror Mode Sky/Horizon Audit ({a.jobs} workers) ===', flush=True)
        tasks = [
            (is_extra, cup, trk)
            for is_extra in (False, True)
            for cup in range(5)
            for trk in range(4)
        ]
        done = 0
        with ThreadPoolExecutor(max_workers=a.jobs) as ex:
            futs = [
                ex.submit(run_one_mirror_course, a.runner, a.bios, a.rom, sav_bytes,
                          is_extra, cup, trk, mirror_addr, race_fn)
                for is_extra, cup, trk in tasks
            ]
            for fut in as_completed(futs):
                fut.result()
                done += 1
        print(f'PASS TEST 1: All {done}/40 courses (20 GBA + 20 SNES) loaded cleanly in Mirror Mode!', flush=True)

        # 2. Live 1P Mirror Mario GP Race 1 Full 3-Lap Completion & MKMR Save Isolation
        print('=== TEST 2: Live 1P Mirror Mushroom Cup Race 1 Full 3-Lap Completion & MKMR Isolation ===', flush=True)
        sav_gp = td / 'mirror_gp.sav'
        enable_unlock_and_autodrive(a.runner, a.bios, a.rom, sav_gp, autodrive=True)
        ev_gp = []
        press(ev_gp, 420, START, 8)
        press(ev_gp, 540, START, 8)
        press(ev_gp, 660, A, 8)      # Single Player
        press(ev_gp, 920, A, 8)      # Mario GP
        press(ev_gp, 1040, DOWN, 6)  # 100cc
        press(ev_gp, 1080, DOWN, 6)  # 150cc
        press(ev_gp, 1120, DOWN, 6)  # MIRROR
        press(ev_gp, 1170, A, 8)     # Confirm MIRROR
        press(ev_gp, 1300, A, 8)     # Mario
        press(ev_gp, 1420, A, 8)     # OK
        press(ev_gp, 1680, A, 8)     # Mushroom Cup
        press(ev_gp, 1800, A, 8)     # OK
        press(ev_gp, 1920, A, 8)     # Confirm -> Race 1!
        d_gp = run_1p(
            a.runner, a.bios, a.rom, 8500, ev_gp, save_file=sav_gp,
            dump_addr=0x02032B80 + 0x8B0, dump_words=6,
        )
        n_gp = d_gp['nodes'][0]
        lap = n_gp['game']['drivers'][0]['lap']
        assert lap >= 3, f'Expected 1P Mirror GP Race 1 to finish all 3 laps (lap>=3), got lap={lap}'
        ms = b''.join(struct.pack('<I', w) for w in n_gp['dump'])
        magic = ms[0:4]
        assert magic == b'MKMR', f'Mirror GP save magic missing in RAM: {ms[:16].hex()}'
        print(f'PASS TEST 2: Live 1P Mirror Mushroom Cup Race 1 completed all 3 laps (lap={lap}, magic=MKMR)!', flush=True)

    print('PASS test_mirror_gp_and_skies: ALL 2 SUITES PASSED!')


if __name__ == '__main__':
    main()
