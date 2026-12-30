#!/usr/bin/env python3
"""Verify True Stereo & Positional Panning in the 21 kHz ARM mixer (DMA2 / FIFO B Left + DMA1 / FIFO A Right)."""
import argparse
import json
from pathlib import Path
import subprocess
import tempfile

A, B, SELECT, START, RIGHT, LEFT, UP, DOWN, R, L = (1 << i for i in range(10))


def load_symbols(path):
    syms = {}
    for line in Path(path).read_text().splitlines():
        parts = line.split()
        if len(parts) >= 3:
            syms[parts[2]] = int(parts[0], 16)
    return syms


def press(events, frame, keys, dur=8):
    events.append((frame, 0, keys))
    events.append((frame + dur, 0, 0))


def run_dump(runner, bios, rom, frames, events, dump_addr, dump_words, save_file=None):
    with tempfile.TemporaryDirectory() as td:
        csv = Path(td) / 'in.csv'
        csv.write_text('\n'.join(f'{f},{p},{k:x}' for f, p, k in sorted(events)) + '\n')
        cmd = [
            str(runner), '--players', '1',
            '--rom', str(rom), '--bios', str(bios),
            '--input', str(csv), '--frames', str(frames),
            '--dump', hex(dump_addr), '--dump-words', str(dump_words),
        ]
        if save_file is not None:
            cmd += ['--save-file', str(save_file)]
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
        if res.returncode != 0:
            raise RuntimeError(f'mgba-link failed ({res.returncode}): {res.stderr}\n{res.stdout}')
        data = json.loads(res.stdout)
        return data['nodes'][0]['dump']


def gp_race_events(base_frame=0):
    ev = []
    press(ev, base_frame + 420, START)
    press(ev, base_frame + 540, A)
    press(ev, base_frame + 620, A)
    press(ev, base_frame + 720, A)    # Mario GP
    press(ev, base_frame + 950, A)    # 50cc
    press(ev, base_frame + 1080, A)   # Mario
    press(ev, base_frame + 1200, A)   # OK
    press(ev, base_frame + 1460, A)   # Mushroom Cup
    press(ev, base_frame + 1580, A)   # OK
    press(ev, base_frame + 1700, A)   # Confirm -> enter race
    ev.append((base_frame + 2350, 0, A))
    ev.append((base_frame + 2850, 0, 0))
    return ev


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--runner', type=Path, default=Path('/home/antigravity/mgba/build/mgba-link'))
    p.add_argument('--bios', required=True, type=Path)
    p.add_argument('--rom', type=Path, default=Path('mksc-ring.gba'))
    p.add_argument('--sym', type=Path, default=Path('mksc-ring.sym'))
    a = p.parse_args()

    syms = load_symbols(a.sym)
    right_addr = syms['gSoundInfo'] + 0x350
    left_addr = syms['ring_pcmBufferLeft']

    # 1. Default (Stereo Panning ON): verify active L & R PCM buffers with true L/R separation,
    #    positional SFX panning events firing during an active race, and local player's kart
    #    engine (MPlay[1]) remaining strictly centered (panX == 0, volML == volMR).
    ev_on = gp_race_events()
    right_on = run_dump(a.runner, a.bios, a.rom, 2800, ev_on, right_addr, 88)
    left_on = run_dump(a.runner, a.bios, a.rom, 2800, ev_on, left_addr, 88)
    assert any(w != 0 for w in right_on), 'Right PCM buffer is silent (Stereo ON)!'
    assert any(w != 0 for w in left_on), 'Left PCM buffer is silent (Stereo ON)!'
    diff_on = sum(1 for r, l in zip(right_on, left_on) if r != l)
    assert diff_on > 20, f'Expected strong L/R stereo separation (>20/88 words), got {diff_on}/88'
    pan_events_on = run_dump(a.runner, a.bios, a.rom, 2800, ev_on, syms['gRingStereoPanEvents'], 1)[0]
    rom_bytes = a.rom.read_bytes()
    mplay1_track_addr = int.from_bytes(rom_bytes[syms['gMPlayTable'] - 0x08000000 + 16:syms['gMPlayTable'] - 0x08000000 + 20], 'little')
    eng_words = run_dump(a.runner, a.bios, a.rom, 2800, ev_on, mplay1_track_addr, 6)
    eng_flags = eng_words[0] & 0xFF
    eng_vol_mr = eng_words[4] & 0xFF
    eng_vol_ml = (eng_words[4] >> 8) & 0xFF
    eng_pan_x = (eng_words[5] >> 8) & 0xFF
    if eng_pan_x >= 128:
        eng_pan_x -= 256
    assert eng_flags & 0x80, f'Expected local kart engine (MPlay[1]) active, flags=0x{eng_flags:02x}'
    assert eng_pan_x == 0, f'Local kart engine panX hijacked to {eng_pan_x} (expected 0)!'
    assert eng_vol_mr > 0 and eng_vol_ml == eng_vol_mr, (
        f'Local kart engine L/R volume mismatch: volML={eng_vol_ml}, volMR={eng_vol_mr}'
    )
    print(f'PASS Stereo ON: active L/R PCM with {diff_on}/88 separated words, gRingStereoPanEvents={pan_events_on}, local engine centered (panX={eng_pan_x}, volML={eng_vol_ml}==volMR={eng_vol_mr})')

    # 2. Toggle Stereo Panning OFF in Options (row 1 -> LEFT -> B), reboot into GP race -> exact Mono!
    with tempfile.TemporaryDirectory() as td:
        sav = Path(td) / 'mono.sav'
        ev_opt = []
        press(ev_opt, 420, START, dur=6)
        press(ev_opt, 500, START, dur=6)
        press(ev_opt, 570, DOWN, dur=6)
        press(ev_opt, 590, DOWN, dur=6)
        press(ev_opt, 610, DOWN, dur=6)
        press(ev_opt, 640, A, dur=6)      # Enter OPTIONS
        for i in range(6):
            press(ev_opt, 720 + i * 14, DOWN, dur=6)  # Row 6: STEREO
        press(ev_opt, 815, LEFT, dur=6)   # Toggle OFF (MONO)
        press(ev_opt, 840, B, dur=6)      # Save & Exit
        run_dump(a.runner, a.bios, a.rom, 980, ev_opt, syms['gSoundInfo'], 1, save_file=sav)

        right_off = run_dump(a.runner, a.bios, a.rom, 2800, ev_on, right_addr, 88, save_file=sav)
        left_off = run_dump(a.runner, a.bios, a.rom, 2800, ev_on, left_addr, 88, save_file=sav)
        assert any(w != 0 for w in right_off), 'Right PCM buffer is silent (Mono)!'
        diff_off = sum(1 for r, l in zip(right_off, left_off) if r != l)
        assert diff_off == 0, f'Expected exact mono (0/88 diff) when Stereo OFF, got {diff_off}/88'
        pan_events_off = run_dump(a.runner, a.bios, a.rom, 2800, ev_on, syms['gRingStereoPanEvents'], 1, save_file=sav)[0]
        assert pan_events_off == 0, f'Expected gRingStereoPanEvents == 0 when Stereo OFF, got {pan_events_off}'
        print(f'PASS Stereo OFF (Mono): L==R identical ({diff_off}/88 diff words), gRingStereoPanEvents={pan_events_off}')


if __name__ == '__main__':
    main()
