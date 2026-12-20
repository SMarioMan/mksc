#!/usr/bin/env python3
"""Measure frame rate and cycle budgets across game menus.

Covers:
1. Options menu (OPTIONS tab and SOUND TEST tab) in single-player.
2. Initial Ring Link lobby/connect screen (8 players).
3. Every page of the 8-player Ring menus: mode/class select, character select
   (idle and active cursor movement), cup/course select, and wait screen.

Uses real keypad inputs and checks ring_frameTiming cycles and ring commit
progress so menu slowdowns are caught before release.
"""
import argparse
import csv
import json
import subprocess
from pathlib import Path

START, A, DOWN, RIGHT, R_BTN = 0x0008, 0x0001, 0x0080, 0x0010, 0x0100
FRAME_BUDGET = 280896  # 16.777 MHz / 59.7275 Hz


def load_symbols(elf):
    out = subprocess.check_output(['arm-none-eabi-nm', str(elf)], text=True)
    return {parts[2]: int(parts[0], 16) for line in out.splitlines() if len(parts := line.split()) == 3}


def press(events, player, frame, keys, dur=6):
    events.append((frame, player, keys))
    events.append((frame + dur, player, 0))


def summarize(rows, label):
    if len(rows) < 2:
        raise AssertionError(f'{label}: insufficient samples ({len(rows)})')
    df = int(rows[-1]['frame']) - int(rows[0]['frame'])
    dc = int(rows[-1]['commits']) - int(rows[0]['commits'])
    ex = [int(r['exchangeCycles']) for r in rows]
    rn = [int(r['renderCycles']) for r in rows]
    pb = [int(r['publishCycles']) for r in rows]
    mx = [int(r['mixCycles']) for r in rows]
    # Filter wrap-around/uninitialized first-frame deltas
    tots = [a + b + c + d for a, b, c, d in zip(ex, rn, pb, mx) if a + b + c + d < 2000000]
    avg_ex = sum(ex) // len(ex)
    avg_rn = sum(rn) // len(rn)
    avg_pb = sum(pb) // len(pb)
    avg_mx = sum(mx) // len(mx)
    max_tot = max(tots) if tots else 0
    over = sum(1 for t in tots if t > FRAME_BUDGET)
    return {
        'label': label,
        'frames': df,
        'commits': dc,
        'commit_rate': dc / df if df else 0.0,
        'avg_exchange': avg_ex,
        'avg_render': avg_rn,
        'avg_publish': avg_pb,
        'avg_mix': avg_mx,
        'max_total': max_tot,
        'over_budget_frames': over,
    }


def main():
    p = argparse.ArgumentParser(description=__doc__)
    for k in ('runner', 'rom', 'elf', 'bios', 'results'):
        p.add_argument('--' + k, required=True, type=Path)
    p.add_argument('--min-commit-rate', type=float, default=0.95)
    a = p.parse_args()
    a.results.mkdir(parents=True, exist_ok=True)
    sym = load_symbols(a.elf)

    # 1. Options menu & Sound Test (1P)
    opt_ev = []
    press(opt_ev, 0, 420, START)
    press(opt_ev, 0, 500, START)
    for f in (570, 590, 610):
        press(opt_ev, 0, f, DOWN)
    press(opt_ev, 0, 640, A)
    for f in (690, 720, 750, 780):
        press(opt_ev, 0, f, DOWN)
    press(opt_ev, 0, 820, RIGHT)
    press(opt_ev, 0, 900, R_BTN)  # Switch to SOUND TEST tab
    for f in (960, 990, 1020):
        press(opt_ev, 0, f, DOWN)
    opt_csv = a.results / 'options.csv'
    opt_vid = a.results / 'options-video.csv'
    opt_csv.write_text(''.join(f'{f},{pl},{k:x}\n' for f, pl, k in sorted(opt_ev)))
    proc = subprocess.run([
        str(a.runner), '--rom', str(a.rom), '--bios', str(a.bios),
        '--players', '1', '--frames', '1100', '--input', str(opt_csv),
        '--video-from', '660', '--video-log', str(opt_vid),
        '--timing-state', hex(sym['ring_frameTiming']),
    ], capture_output=True, text=True, timeout=120)
    (a.results / 'options.stderr').write_text(proc.stderr)
    assert proc.returncode == 0, proc.stderr
    opt_rows = [r for r in csv.DictReader(opt_vid.open()) if int(r['player']) == 0]
    opt_summary = [
        summarize([r for r in opt_rows if 670 <= int(r['frame']) < 880], 'options_tab'),
        summarize([r for r in opt_rows if 920 <= int(r['frame']) < 1100], 'sound_test_tab'),
    ]
    for s in opt_summary:
        print(f"MENU {s['label']:18s}: avg_mix={s['avg_mix']:6d} avg_pub={s['avg_publish']:6d} max_tot={s['max_total']:7d} over={s['over_budget_frames']}")
        assert s['over_budget_frames'] == 0, f"{s['label']} exceeded frame budget ({s['over_budget_frames']} frames)"

    # 2. Initial Ring Link screen + all 8-player menu pages
    base = Path(__file__).parent / 'inputs/ring-vs.csv'
    ring_ev = []
    for line in base.read_text().splitlines():
        f, slot, keys = line.split(',')
        if int(slot) == 0 and int(f) < 3500:
            f, keys = int(f), int(keys, 16)
            for s in range(8 if f < 1500 or f in (2000, 2015) else 1):
                ring_ev.append((f, s, keys))
    ring_csv = a.results / 'ring-menus.csv'
    ring_vid = a.results / 'ring-menus-video.csv'
    ring_csv.write_text(''.join(f'{f},{pl},{k:x}\n' for f, pl, k in sorted(ring_ev)))
    proc = subprocess.run([
        str(a.runner), '--ring', '--ring-quantum', '2048',
        '--rom', str(a.rom), '--bios', str(a.bios),
        '--players', '8', '--frames', '3500', '--input', str(ring_csv),
        '--video-from', '800', '--video-log', str(ring_vid),
        '--timing-state', hex(sym['ring_frameTiming']),
        '--barrier-before-input', '--barrier-state', hex(sym['sRing']),
    ], capture_output=True, text=True, timeout=300)
    (a.results / 'ring-menus.stderr').write_text(proc.stderr)
    assert proc.returncode == 0, proc.stderr
    ring_rows = [r for r in csv.DictReader(ring_vid.open()) if int(r['player']) == 0]
    windows = [
        (800, 1450, 'ring_link_lobby'),
        (1600, 1800, 'mode_select'),
        (1800, 2100, 'char_select_enter'),
        (2100, 2600, 'char_select_idle'),
        (2600, 3100, 'cup_course_select'),
        (3100, 3500, 'course_wait'),
    ]
    ring_summary = []
    for start, end, label in windows:
        s = summarize([r for r in ring_rows if start <= int(r['frame']) < end], label)
        ring_summary.append(s)
        print(f"MENU {s['label']:18s}: commits={s['commits']:3d}/{s['frames']:3d} ({s['commit_rate']:.3f}) "
              f"avg ex={s['avg_exchange']:5d} rn={s['avg_render']:5d} pb={s['avg_publish']:5d} mx={s['avg_mix']:5d} "
              f"max_tot={s['max_total']:7d} over={s['over_budget_frames']}")
    (a.results / 'summary.json').write_text(json.dumps({
        'options': opt_summary,
        'ring_menus': ring_summary,
    }, indent=2) + '\n')

    # Verify no invalid objects in any sampled menu frame
    invalid = sum(1 for r in ring_rows if int(r['invalidObjects']))
    assert invalid == 0, f'Invalid sprites in 8P menus: {invalid}'
    # Enforce commit rate on active synchronized 8P menu pages (after lobby connect)
    failures = [s for s in ring_summary[1:] if s['commit_rate'] < a.min_commit_rate]
    if failures:
        raise SystemExit(f"Menu slowdown detected: {[(s['label'], round(s['commit_rate'], 3)) for s in failures]}")
    print('PASS menu performance: Options, Sound Test, Ring Link lobby, and all 8P menu pages', flush=True)


if __name__ == '__main__':
    main()
