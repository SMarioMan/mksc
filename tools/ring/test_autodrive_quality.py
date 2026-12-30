#!/usr/bin/env python3
"""Benchmark & verify in-ROM Auto-Drive quality across characters (light/medium/heavy
handling stats) and challenging 150cc tracks (walls, narrow edges, ice, hairpins).

Measures discrete wall hits, fall-offs/drownings, off-road frames, laps completed,
and race finish frames via gRingAutoDriveStats."""
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import json
from pathlib import Path
import subprocess
import tempfile

A, B, SELECT, START, RIGHT, LEFT, UP, DOWN, R, L = (1 << i for i in range(10))

# Character grid in MKSC Time Trial:
# Row 0: Mario(0), Luigi(1), Peach(2), Toad(3)
# Row 1: Yoshi(4), DK(5),    Wario(6), Bowser(7)
CHARACTERS = {
    'Mario':  (0, 0),
    'Luigi':  (0, 1),
    'Peach':  (0, 2),
    'Toad':   (0, 3),
    'Yoshi':  (1, 0),
    'DK':     (1, 1),
    'Wario':  (1, 2),
    'Bowser': (1, 3),
}

# Cups: Mushroom(0), Flower(1), Lightning(2), Star(3), Special(4)
# Courses within each cup: 0..3
COURSES = {
    'Peach Circuit':   (0, 0),
    'Bowser Castle 1': (0, 2),
    'Sky Garden':      (2, 1),
    'Snow Land':       (3, 0),
    'Ribbon Road':     (3, 1),
    'Lakeside Park':   (4, 0),
    'Bowser Castle 4': (4, 2),
    'Rainbow Road':    (4, 3),
}

DEFAULT_CASES = [
    # (character, course, max_frames)
    ('Toad',   'Peach Circuit',   7500),
    ('Bowser', 'Peach Circuit',   7500),
    ('Toad',   'Bowser Castle 1', 8500),
    ('Mario',  'Bowser Castle 1', 8500),
    ('Bowser', 'Bowser Castle 1', 8500),
    ('Toad',   'Sky Garden',      8500),
    ('Bowser', 'Sky Garden',      8500),
    ('Toad',   'Snow Land',       8500),
    ('Bowser', 'Snow Land',       8500),
    ('Wario',  'Ribbon Road',     9000),
    ('Toad',   'Rainbow Road',    9500),
    ('Mario',  'Rainbow Road',    9500),
    ('DK',     'Rainbow Road',    9500),
    ('Bowser', 'Rainbow Road',    9500),
]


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


def build_tt_events(char_name: str, course_name: str, has_n64: bool) -> list[tuple[int, int, int]]:
    """Enable AUTO-DRIVE: ALL and UNLOCK ALL in Options, then enter Time Trial
    for the requested character and course."""
    ev = []
    # Title -> Options (4th item down: 1P, MP, Ring, Options)
    press(ev, 0, 420, START, 8)
    press(ev, 0, 500, START, 8)
    press(ev, 0, 570, DOWN, 6)
    press(ev, 0, 590, DOWN, 6)
    press(ev, 0, 610, DOWN, 6)
    press(ev, 0, 640, A, 6)

    # Row 0 -> UP wraps to last row (UNLOCK ALL) regardless of optional rows
    f = 720
    press(ev, 0, f, UP, 6)
    f += 16
    press(ev, 0, f, RIGHT, 6)  # UNLOCK ALL: OFF -> ON
    f += 16

    # DOWN wraps back to row 0, then 4x DOWN reaches AUTO-DRIVE (row 4 with JP_BC2=1)
    for _ in range(5):
        press(ev, 0, f, DOWN, 6)
        f += 14
    press(ev, 0, f + 6, RIGHT, 6)   # OFF -> ALL
    press(ev, 0, f + 28, B, 6)      # Exit & save
    f += 40

    # Title -> Single Player -> Time Trial -> Time Trial
    t0 = f + 240
    press(ev, 0, t0, START, 8)
    press(ev, 0, t0 + 120, START, 8)
    press(ev, 0, t0 + 240, A, 8)       # Single Player
    press(ev, 0, t0 + 500, DOWN, 8)    # Time Trial
    press(ev, 0, t0 + 560, A, 8)       # Select Time Trial
    press(ev, 0, t0 + 740, A, 8)       # Submenu: Time Trial

    # Character select (wait for slide-in before moving cursor)
    row, col = CHARACTERS[char_name]
    cf = t0 + 1000
    if row:
        press(ev, 0, cf, DOWN, 6)
        cf += 20
    for _ in range(col):
        press(ev, 0, cf, RIGHT, 6)
        cf += 20
    press(ev, 0, cf + 20, A, 8)        # Pick character
    press(ev, 0, cf + 140, A, 8)       # OK

    # Cup select
    cup, track = COURSES[course_name]
    uf = cf + 420
    for _ in range(cup):
        press(ev, 0, uf, RIGHT, 6)
        uf += 22
    press(ev, 0, uf + 20, A, 8)        # Pick cup

    # Course select
    tf = uf + 150
    for _ in range(track):
        press(ev, 0, tf, DOWN, 6)
        tf += 20
    press(ev, 0, tf + 20, A, 8)        # Pick course
    press(ev, 0, tf + 140, A, 8)       # OK
    press(ev, 0, tf + 260, A, 8)       # Confirm -> enter race
    return ev


def run_case(runner: Path, bios: Path, rom: Path, stats_addr: int, has_n64: bool,
             char_name: str, course_name: str, max_frames: int) -> dict:
    ev = build_tt_events(char_name, course_name, has_n64)
    with tempfile.TemporaryDirectory() as td:
        csv = Path(td) / 'in.csv'
        csv.write_text('\n'.join(f'{f},{p},{k:x}' for f, p, k in sorted(ev)) + '\n')
        cmd = [
            str(runner), '--players', '1',
            '--rom', str(rom), '--bios', str(bios),
            '--input', str(csv), '--frames', str(max_frames),
            '--dump', hex(stats_addr), '--dump-words', '6',
        ]
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=180)
        if res.returncode != 0:
            raise RuntimeError(f'mgba-link failed ({res.returncode}): {res.stderr}\n{res.stdout}')
        data = json.loads(res.stdout)
        d = data['nodes'][0]['dump']
        last_lap = d[4] & 0xFFFF
        finish_frames = (d[4] >> 16) & 0xFFFF
        return {
            'char': char_name,
            'course': course_name,
            'frames_driven': d[0],
            'wall_hits': d[1],
            'fall_offs': d[2],
            'off_road': d[3],
            'last_lap': last_lap - 127 if last_lap >= 128 else last_lap,
            'finish_frames': finish_frames,
        }


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--runner', type=Path, default=Path('/home/antigravity/mgba/build/mgba-link'))
    p.add_argument('--bios', type=Path, required=True)
    p.add_argument('--rom', type=Path, default=Path('mksc-ring.gba'))
    p.add_argument('--sym', type=Path, default=Path('mksc-ring.sym'))
    p.add_argument('--jobs', type=int, default=4)
    p.add_argument('--benchmark', action='store_true', help='Print table only, do not assert thresholds')
    a = p.parse_args()

    syms = load_symbols(a.sym)
    stats_addr = syms['gRingAutoDriveStats']
    has_n64 = 'ring_n64VoiceSamples' in syms

    results = []
    with ThreadPoolExecutor(max_workers=a.jobs) as pool:
        futs = {
            pool.submit(run_case, a.runner, a.bios, a.rom, stats_addr, has_n64, ch, cr, mf): (i, ch, cr)
            for i, (ch, cr, mf) in enumerate(DEFAULT_CASES)
        }
        ordered = [None] * len(DEFAULT_CASES)
        for fut in as_completed(futs):
            i, _, _ = futs[fut]
            ordered[i] = fut.result()
        results = ordered

    print(f"{'Character':<8} {'Course':<17} {'Driven':>6} {'Walls':>5} {'Falls':>5} {'OffRd':>5} {'Lap':>3} {'Finish':>6}")
    print('-' * 66)
    tot_walls = 0
    tot_falls = 0
    tot_off = 0
    finished_cnt = 0
    for r in results:
        tot_walls += r['wall_hits']
        tot_falls += r['fall_offs']
        tot_off += r['off_road']
        if r['finish_frames'] > 0:
            finished_cnt += 1
        fin_str = str(r['finish_frames']) if r['finish_frames'] > 0 else 'DNF'
        print(
            f"{r['char']:<8} {r['course']:<17} {r['frames_driven']:>6} "
            f"{r['wall_hits']:>5} {r['fall_offs']:>5} {r['off_road']:>5} "
            f"{r['last_lap']:>3} {fin_str:>6}"
        )
    print('-' * 66)
    print(f"TOTALS: cases={len(results)}, finished={finished_cnt}/{len(results)}, "
          f"wall_hits={tot_walls}, fall_offs={tot_falls}, off_road={tot_off}")

    if not a.benchmark:
        for r in results:
            assert r['frames_driven'] >= 3500, f"Auto-drive did not run for {r}"
            assert r['last_lap'] >= 2 or r['finish_frames'] > 0, (
                f"Expected at least Lap 2 for {r['char']} on {r['course']}, got {r}"
            )
            if r['course'] == 'Rainbow Road':
                assert r['wall_hits'] <= 2, f"Too many Rainbow Road wall hits: {r}"
                assert r['fall_offs'] <= 6, f"Too many Rainbow Road fall-offs: {r}"
            elif r['course'] == 'Ribbon Road':
                assert r['wall_hits'] <= 12, f"Too many Ribbon Road wall hits: {r}"
                assert r['fall_offs'] == 0, f"Unexpected Ribbon Road fall-off: {r}"
            elif r['course'] == 'Sky Garden':
                assert r['wall_hits'] <= 2, f"Too many Sky Garden wall hits: {r}"
                assert r['fall_offs'] <= 2, f"Too many Sky Garden fall-offs: {r}"
            else:
                assert r['wall_hits'] <= 3, f"Too many wall hits for {r['char']} on {r['course']}: {r}"
                assert r['fall_offs'] == 0, f"Unexpected fall-off for {r['char']} on {r['course']}: {r}"
        assert tot_walls <= 20, f"Total wall hits too high: {tot_walls}"
        assert tot_falls <= 26, f"Total fall-offs too high: {tot_falls}"
        print("PASS Auto-Drive Quality suite")


if __name__ == '__main__':
    main()
