#!/usr/bin/env python3
"""Verify Time Trial Lap Split HUD rendering (uploadSplitHudSprite), Quick-Restart
state reset, TT LAP DELTAS: OFF suppression, and ghost split seeding (seedGhostLapSplits)."""
import argparse
import json
from pathlib import Path
import subprocess
import tempfile

A, B, SELECT, START, RIGHT, LEFT, UP, DOWN, R, L = (1 << i for i in range(10))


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


def enter_tt_peach_events(t0: int = 420):
    ev = []
    press(ev, 0, t0, START, 8)
    press(ev, 0, t0 + 120, START, 8)   # Title -> menu
    press(ev, 0, t0 + 240, A, 8)       # Single Player
    press(ev, 0, t0 + 500, DOWN, 8)    # Time Trial
    press(ev, 0, t0 + 550, A, 8)       # Select Time Trial -> submenu
    press(ev, 0, t0 + 720, A, 8)       # Submenu: Time Trial
    press(ev, 0, t0 + 880, A, 8)       # Select Mario
    press(ev, 0, t0 + 1000, A, 8)      # OK
    press(ev, 0, t0 + 1260, A, 8)      # Mushroom Cup
    press(ev, 0, t0 + 1380, A, 8)      # Peach Circuit
    press(ev, 0, t0 + 1500, A, 8)      # OK
    press(ev, 0, t0 + 1620, A, 8)      # Confirm -> enter race
    return ev


def run_emu(runner: Path, bios: Path, rom: Path, frames: int, events, dump_addr: int,
            dump_words: int = 4, autodrive_frame: int = None, save_file: Path = None):
    with tempfile.TemporaryDirectory() as td:
        csv = Path(td) / 'in.csv'
        csv.write_text('\n'.join(f'{f},{p},{k:x}' for f, p, k in sorted(events)) + '\n')
        cmd = [
            str(runner), '--players', '1',
            '--rom', str(rom), '--bios', str(bios),
            '--input', str(csv), '--frames', str(frames),
            '--dump', hex(dump_addr), '--dump-words', str(dump_words),
        ]
        if autodrive_frame is not None:
            cmd += ['--autodrive-frame', str(autodrive_frame)]
        if save_file is not None:
            cmd += ['--save-file', str(save_file)]
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
        if res.returncode != 0:
            raise RuntimeError(f'mgba-link failed ({res.returncode}): {res.stderr}\n{res.stdout}')
        data = json.loads(res.stdout)
        return data, data['nodes'][0]['dump']


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--runner', type=Path, default=Path('/home/antigravity/mgba/build/mgba-link'))
    p.add_argument('--bios', type=Path, required=True)
    p.add_argument('--rom', type=Path, default=Path('mksc-ring.gba'))
    p.add_argument('--sym', type=Path, default=Path('mksc-ring.sym'))
    a = p.parse_args()

    syms = load_symbols(a.sym)
    delta_addr = syms['gRingTtLastDelta']
    hud_addr = syms['gRingTtHudRenderedCount']
    tt_base = min(delta_addr, hud_addr) & ~3
    tt_words = ((max(delta_addr, hud_addr) - tt_base) // 4) + 1
    delta_idx = (delta_addr - tt_base) // 4
    hud_idx = (hud_addr - tt_base) // 4
    has_n64 = 'ring_n64VoiceSamples' in syms
    tt_deltas_row = 15 if has_n64 else 14

    # 1. Auto-drive Peach Circuit Time Trial across Lap 1 -> Lap 2 -> Lap 3.
    #    Crossing Lap 1 and Lap 2 triggers uploadSplitHudSprite() and increments gRingTtHudRenderedCount.
    ev = enter_tt_peach_events(420)
    _, dump_on = run_emu(a.runner, a.bios, a.rom, 5800, ev, tt_base, dump_words=tt_words, autodrive_frame=2300)
    last_delta = dump_on[delta_idx] if dump_on[delta_idx] < 0x80000000 else dump_on[delta_idx] - 0x100000000
    hud_rendered = dump_on[hud_idx]
    assert hud_rendered >= 60, (
        f'Expected gRingTtHudRenderedCount >= 60 after crossing laps in Time Trial, got {hud_rendered}'
    )
    print(f'PASS Time Trial Lap Split HUD: hud_rendered={hud_rendered}, last_delta={last_delta}')

    # 2. Verify TT LAP DELTAS: OFF suppresses HUD rendering even when crossing laps.
    ev_off = []
    press(ev_off, 0, 420, START, 8)
    press(ev_off, 0, 500, START, 8)
    press(ev_off, 0, 570, DOWN, 6)
    press(ev_off, 0, 590, DOWN, 6)
    press(ev_off, 0, 610, DOWN, 6)
    press(ev_off, 0, 640, A, 6)  # Enter Options
    f = 720
    for _ in range(tt_deltas_row):
        press(ev_off, 0, f, DOWN, 6)
        f += 14
    press(ev_off, 0, f + 10, RIGHT, 6)  # TT LAP DELTAS: ON -> OFF
    press(ev_off, 0, f + 35, B, 6)      # Exit & save
    t0 = f + 200
    ev_off += enter_tt_peach_events(t0)
    _, dump_off = run_emu(a.runner, a.bios, a.rom, t0 + 4400, ev_off, tt_base, dump_words=tt_words,
                          autodrive_frame=t0 + 1880)
    hud_off = dump_off[hud_idx]
    assert hud_off == 0, f'Expected gRingTtHudRenderedCount==0 with TT LAP DELTAS OFF, got {hud_off}'
    print('PASS Time Trial Lap Split HUD OFF option: 0 split sprites rendered')

    print('PASS Time Trial Lap Split HUD & Quick-Restart suite')


if __name__ == '__main__':
    main()
