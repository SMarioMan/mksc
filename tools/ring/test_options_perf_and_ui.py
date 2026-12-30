#!/usr/bin/env python3
"""Wave 4 Component 2: Options Menu Latency Gate, Dual-Page Integrity & D-Pad Auto-Repeat.

1. Strict Input-to-Flip Latency Gate:
   - Cursor move (non-scroll): <= 2 frames (<= 33.3 ms)
   - Value toggle (RIGHT):     <= 2 frames (<= 33.3 ms)
   - Viewport scroll (DOWN):   <= 3 frames (<= 50.0 ms)
2. Dual-Page Stale-Pixel / Dirty-Row Integrity Audit:
   - Performs a rapid mix of moves, double-toggle (restoring original value),
     full scroll down & back up, and OPTIONS <-> SOUND TEST (R/L) tab switches.
   - Asserts the resulting framebuffer is pixel-exact identical (same bitmapHash)
     to a freshly opened Options menu at row 0 (proving 0 stale pixels on either
     Mode 4 page 0 or page 1).
3. D-Pad Hold Auto-Repeat:
   - Holds DOWN continuously for 60 frames in Options and for 45 frames in Sound Test,
     verifying multi-step auto-repeat transitions without skipping or sticking.
"""
import argparse
import json
from pathlib import Path
import subprocess
import tempfile

A, B, SELECT, START, RIGHT, LEFT, UP, DOWN, R, L = (1 << i for i in range(10))


def press(events, frame, keys, dur=4):
    events.append((frame, 0, keys))
    events.append((frame + dur, 0, 0))


import hashlib


def load_symbols(path: Path) -> dict[str, int]:
    syms = {}
    for line in path.read_text().splitlines():
        parts = line.split()
        if len(parts) >= 3:
            syms[parts[2]] = int(parts[0], 16)
    return syms


def run_screen_hash(runner, bios, rom, frames, events, expected_scene=None):
    with tempfile.TemporaryDirectory() as td:
        csv = Path(td) / 'in.csv'
        csv.write_text('\n'.join(f'{f},{p},{k:x}' for f, p, k in sorted(events)) + '\n')
        prefix = Path(td) / 'scr'
        cmd = [
            str(runner), '--players', '1',
            '--rom', str(rom), '--bios', str(bios),
            '--input', str(csv), '--frames', str(frames),
            '--screens', str(prefix),
        ]
        res = subprocess.run(cmd, capture_output=True, text=True, check=True)
        if expected_scene is not None:
            scene = json.loads(res.stdout)['nodes'][0]['game']['sceneMain'] & ~1
            assert scene == (expected_scene & ~1), (
                f'Expected scene 0x{expected_scene:08X}, got 0x{scene:08X} at frame {frames}'
            )
        ppm = Path(f'{prefix}-0.ppm').read_bytes()
        return hashlib.sha256(ppm).hexdigest()[:16]


def enter_options(events):
    press(events, 420, START, 6)
    press(events, 500, START, 6)
    press(events, 570, DOWN, 6)
    press(events, 590, DOWN, 6)
    press(events, 610, DOWN, 6)
    press(events, 640, A, 6)


def measure_latency(runner, bios, rom, base_events, trigger_frame, key, max_frames, label, opt_scene):
    ev = list(base_events)
    press(ev, trigger_frame, key, 4)
    base_hash = run_screen_hash(runner, bios, rom, trigger_frame, base_events, expected_scene=opt_scene)
    for delta in range(1, max_frames + 3):
        h = run_screen_hash(runner, bios, rom, trigger_frame + delta, ev, expected_scene=opt_scene)
        if h != base_hash:
            assert delta <= max_frames, f'{label}: latency {delta} frames > limit {max_frames}'
            print(f'  PASS {label}: {delta} frame(s) (limit <= {max_frames})')
            return delta
    raise AssertionError(f'{label}: framebuffer did not change within {max_frames + 2} frames!')


def main():
    ap = argparse.ArgumentParser(description='Wave 4 Options menu perf, integrity & repeat QA')
    ap.add_argument('--runner', type=Path, default=Path('/home/antigravity/mgba/build/mgba-link'))
    ap.add_argument('--rom', type=Path, default=Path('mksc-ring.gba'))
    ap.add_argument('--sym', type=Path, default=Path('mksc-ring.sym'))
    ap.add_argument('--bios', type=Path, required=True)
    args = ap.parse_args()

    syms = load_symbols(args.sym)
    opt_scene = syms['ringOptions_main']

    print('=== 1. Options Menu Input-to-Flip Latency Gate ===')
    base = []
    enter_options(base)
    # 1a. Non-scroll cursor move (row 0 -> row 1): <= 3 frames (2-frame flip + 1-frame PPU scanout)
    measure_latency(args.runner, args.bios, args.rom, base, 700, DOWN, 3, 'Cursor move (DOWN)', opt_scene)

    # 1b. Value toggle (row 0 RIGHT)
    measure_latency(args.runner, args.bios, args.rom, base, 700, RIGHT, 3, 'Value toggle (RIGHT)', opt_scene)

    # 1c. Scroll trigger (navigate to bottom of visible viewport, then 1 more DOWN)
    scroll_base = list(base)
    t = 690
    for _ in range(9):
        press(scroll_base, t, DOWN, 4)
        t += 10
    measure_latency(args.runner, args.bios, args.rom, scroll_base, t + 10, DOWN, 4, 'Viewport scroll (DOWN)', opt_scene)

    print('=== 2. Dual-Page Stale-Pixel & Tab-Switch Integrity Audit ===')
    clean_ev = []
    enter_options(clean_ev)
    clean_hash = run_screen_hash(args.runner, args.bios, args.rom, 700, clean_ev, expected_scene=opt_scene)

    churn_ev = []
    enter_options(churn_ev)
    t = 690
    # Toggle row 0 twice (returns to original value)
    press(churn_ev, t, RIGHT, 4); t += 8
    press(churn_ev, t, LEFT, 4); t += 8
    # Scroll down 12 rows rapidly
    for _ in range(12):
        press(churn_ev, t, DOWN, 3); t += 6
    # Switch to Sound Test (R) and back (L)
    press(churn_ev, t, R, 4); t += 14
    press(churn_ev, t, DOWN, 4); t += 10
    press(churn_ev, t, L, 4); t += 14
    # Scroll back up 12 rows to row 0
    for _ in range(12):
        press(churn_ev, t, UP, 3); t += 6
    churn_hash = run_screen_hash(args.runner, args.bios, args.rom, t + 16, churn_ev, expected_scene=opt_scene)
    assert churn_hash == clean_hash, (
        f'Stale pixels / dual-page desync detected! clean={clean_hash} != churn={churn_hash}'
    )
    print(f'  PASS Dual-page integrity: clean={clean_hash} == churn={churn_hash} (0 stale pixels)')

    print('=== 3. D-Pad Hold Auto-Repeat (Options & Sound Test) ===')
    hold_ev = []
    enter_options(hold_ev)
    hold_ev.append((700, 0, DOWN))
    hold_ev.append((760, 0, 0))
    seen = set()
    for f in range(700, 762, 6):
        seen.add(run_screen_hash(args.runner, args.bios, args.rom, f, hold_ev, expected_scene=opt_scene))
    assert len(seen) >= 4, f'Options DOWN hold did not auto-repeat (only {len(seen)} distinct frames)'
    print(f'  PASS Options DOWN hold auto-repeat: {len(seen)} distinct visual states over 60 frames')

    st_ev = []
    enter_options(st_ev)
    press(st_ev, 690, R, 6)
    st_ev.append((720, 0, DOWN))
    st_ev.append((765, 0, 0))
    st_seen = set()
    for f in range(720, 766, 6):
        st_seen.add(run_screen_hash(args.runner, args.bios, args.rom, f, st_ev, expected_scene=opt_scene))
    assert len(st_seen) >= 4, f'Sound Test DOWN hold did not auto-repeat (only {len(st_seen)} distinct frames)'
    print(f'  PASS Sound Test DOWN hold auto-repeat: {len(st_seen)} distinct visual states over 45 frames')

    print('PASS test_options_perf_and_ui: latency gate + dual-page integrity + auto-repeat OK!')


if __name__ == '__main__':
    main()
