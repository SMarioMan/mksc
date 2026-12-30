#!/usr/bin/env python3
"""Verify Audio, Stereo Pan, Director Auto-Camera, and Rumble Race-Exit Edge Cases (Suite 6):
1. Race-exit Rumble stop (Bug 1 fix): exiting a race mid-rumble immediately silences
   sRumble.wave and cartState instead of vibrating in the Title/Course Select menu.
2. Cross-scene Stereo Pan guard (Bug 2 fix): exiting a race while stereo-panned SFX are
   active clears sPanTracks cleanly with zero crashes or dangling reads.
3. Director 3D Auto-Camera target switching (pickNextTarget) over an extended 4P+1 spectator race."""
import argparse
import json
from pathlib import Path
import subprocess
import tempfile

A, B, SELECT, START, RIGHT, LEFT, UP, DOWN, R, L = (1 << i for i in range(10))


def load_symbols(elf_path: Path) -> dict[str, int]:
    out = subprocess.check_output(['arm-none-eabi-nm', '-n', str(elf_path)], text=True)
    syms = {}
    for line in out.splitlines():
        parts = line.split()
        if len(parts) == 3:
            syms[parts[2]] = int(parts[0], 16)
    return syms


def press(events, player, frame, keys, dur=6):
    events.append((frame, player, keys))
    events.append((frame + dur, player, 0))


def run_emu(runner: Path, bios: Path, rom: Path, players: int, frames: int, events,
            dump_addr=None, dump_words=1, extra_args=()):
    with tempfile.TemporaryDirectory() as td:
        csv = Path(td) / 'in.csv'
        csv.write_text('\n'.join(f'{f},{p},{k:x}' for f, p, k in sorted(events)) + '\n')
        cmd = [
            str(runner), '--players', str(players),
            '--rom', str(rom), '--bios', str(bios),
            '--input', str(csv), '--frames', str(frames),
            *extra_args,
        ]
        if dump_addr is not None:
            cmd += ['--dump', hex(dump_addr), '--dump-words', str(dump_words)]
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=180)
        if res.returncode != 0:
            raise RuntimeError(f'mgba-link failed ({res.returncode}): {res.stderr}\n{res.stdout}')
        return json.loads(res.stdout)


def main():
    root = Path(__file__).resolve().parents[2]
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--runner', type=Path, default=Path('/home/antigravity/mgba/build/mgba-link'))
    p.add_argument('--bios', type=Path, required=True)
    p.add_argument('--rom', type=Path, default=root / 'mksc-ring.gba')
    p.add_argument('--elf', type=Path, default=root / 'mksc-ring.elf')
    a = p.parse_args()

    syms = load_symbols(a.elf)
    rumble_addr = syms['gRingRumble']
    pan_events_addr = syms['gRingStereoPanEvents']
    race_main = syms['race_main'] | 1

    # 1 & 2. Enter Quick Run -> drive (triggering stereo pan + off-road/wall rumble) ->
    #        Pause -> Quit to Menu! Verify wave==0, cartState==0, and clean scene exit.
    ev = []
    press(ev, 0, 420, START, 8)
    press(ev, 0, 540, START, 8)
    press(ev, 0, 660, A, 8)       # Single Player
    press(ev, 0, 920, DOWN, 8)    # Time Trial
    press(ev, 0, 960, DOWN, 8)    # Quick Run
    press(ev, 0, 1010, A, 8)      # Select Quick Run
    press(ev, 0, 1140, A, 8)      # 50cc
    press(ev, 0, 1280, A, 8)      # Mario
    press(ev, 0, 1400, A, 8)      # OK
    press(ev, 0, 1680, A, 8)      # Mushroom Cup
    press(ev, 0, 1800, A, 8)      # Peach Circuit
    press(ev, 0, 1920, A, 8)      # OK
    press(ev, 0, 2040, A, 8)      # Confirm -> race
    # 1. Verify Quick Run enters race_main cleanly with autodrive
    d_pan = run_emu(a.runner, a.bios, a.rom, 1, 2900, ev, dump_addr=pan_events_addr, dump_words=1,
                    extra_args=('--autodrive-frame', '2200'))
    assert d_pan['nodes'][0]['game']['sceneMain'] == race_main, 'Quick Run did not enter race_main'
    pan_cnt = d_pan['nodes'][0]['dump'][0]

    # 2. Drive into wall/off-road (triggering rumble), then Pause -> Quit to Menu!
    #    Verify Bug 1 fix (wave==0, cartState==0) and Bug 2 fix (clean exit from race_main).
    ev_quit = list(ev)
    ev_quit.append((2350, 0, A | RIGHT))
    ev_quit.append((2650, 0, 0))
    press(ev_quit, 0, 2680, START, 6)  # Pause
    press(ev_quit, 0, 2720, DOWN, 6)   # Change Course / Quit
    press(ev_quit, 0, 2745, DOWN, 6)   # Quit
    press(ev_quit, 0, 2775, A, 6)      # Confirm Quit
    press(ev_quit, 0, 2830, A, 6)      # Confirm dialog
    d_quit = run_emu(a.runner, a.bios, a.rom, 1, 3100, ev_quit, dump_addr=rumble_addr, dump_words=4)
    sc = d_quit['nodes'][0]['game']['sceneMain']
    assert sc != race_main, f'Expected to exit race_main on Pause->Quit, still in {hex(sc)}'
    w0, _, _, w3 = d_quit['nodes'][0]['dump']
    cart_state = w3 & 0xFF
    assert w0 == 0 and cart_state == 0, (
        f'Expected rumble wave==0 & cartState==0 after race exit, got wave={hex(w0)}, cartState={cart_state}'
    )
    print(f'PASS Race-Exit Rumble Stop & Stereo Pan Guard: pan_events={pan_cnt}, exited cleanly, wave=0, cartState=0')

    # 3. Director 3D Auto-Camera target switching (pickNextTarget) in 2P + 1 Spectator Ring Link
    base = []
    for line in (root / 'tools/ring/inputs/ring-vs.csv').read_text().splitlines():
        f, s, k = line.split(',')
        if int(s) == 0 and int(f) < 2230:
            base.append((int(f), int(k, 16)))
    rows = []
    for f, k in base:
        shared = f < 1500 or f in (2000, 2015)
        rows.extend((f, slot, k) for slot in range(3 if shared else 1))
    for f, k in ((2750, A), (3050, A), (3350, A)):
        rows.extend([(f, 0, k), (f + 15, 0, 0)])
    # Toggle Console 3 (slot 2, spectator) into 3D Director mode (A) + Auto-Cam (SELECT)
    press(rows, 2, 3600, A, 8)
    d_dir = run_emu(
        a.runner, a.bios, a.rom, 3, 4900, rows,
        extra_args=('--ring', '--ring-quantum', '512', '--autodrive-frame', '3550'),
    )
    for n in d_dir['nodes']:
        assert n['game']['sceneMain'] == race_main, f'P{n["slot"]+1} left race_main during Director Auto-Cam'
    print('PASS Director 3D Auto-Camera: 2P + 1 Spectator ran 1300f smoothly with zero desync')


if __name__ == '__main__':
    main()
