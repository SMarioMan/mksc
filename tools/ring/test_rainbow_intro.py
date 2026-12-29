#!/usr/bin/env python3
"""Verify Rainbow Road lead-in intro music (SONG_COURSE_RAINBOW_INTRO = 36) plays in Ring Link shared-audio mode."""
import argparse
import json
from pathlib import Path
import struct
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


def press(ev, p, frame, keys, dur=6):
    ev.append((frame, p, keys))
    ev.append((frame + dur, p, 0))


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--runner', type=Path, default=Path('/home/antigravity/mgba/build/mgba-link'))
    p.add_argument('--bios', required=True, type=Path)
    p.add_argument('--rom', type=Path, default=Path('mksc-ring.gba'))
    p.add_argument('--sym', type=Path, default=Path('mksc-ring.sym'))
    a = p.parse_args()

    syms = load_symbols(a.sym)
    rom_bytes = a.rom.read_bytes()
    # gSongTable entry size is 8 bytes: u32 header, u16 ms, u16 me
    song_tbl_off = syms['gSongTable'] - 0x08000000
    intro_hdrs = {struct.unpack_from('<I', rom_bytes, song_tbl_off + 36 * 8)[0]}
    loop_hdrs = {struct.unpack_from('<I', rom_bytes, song_tbl_off + 28 * 8)[0]}
    if 'ring_restoredSongTable' in syms:
        rt_off = syms['ring_restoredSongTable'] - 0x08000000
        intro_hdrs.add(struct.unpack_from('<I', rom_bytes, rt_off + 36 * 8)[0])
        loop_hdrs.add(struct.unpack_from('<I', rom_bytes, rt_off + 28 * 8)[0])
    # gMPlayTable[0].info points to gMPlayInfo_BGM (first word is songHeader)
    mplay_tbl_off = syms['gMPlayTable'] - 0x08000000
    bgm_info_addr = struct.unpack_from('<I', rom_bytes, mplay_tbl_off)[0]

    # P1 enables Shared Audio (row 3) + Unlock All (row 18/19) in Options, then P1+P2 enter Ring Link VS -> Special Cup -> Rainbow Road!
    has_n64 = 'ring_n64VoiceSamples' in syms
    ev = []
    press(ev, 0, 420, START)
    press(ev, 0, 500, START)
    press(ev, 0, 570, DOWN)
    press(ev, 0, 590, DOWN)
    press(ev, 0, 610, DOWN)
    press(ev, 0, 640, A)       # OPTIONS
    f = 740
    for _ in range(3):
        press(ev, 0, f, DOWN)  # Row 3: SHARED AUDIO
        f += 18
    press(ev, 0, f, RIGHT)     # Shared Audio -> ON
    f += 20
    unlock_delta = 16 if has_n64 else 15
    for _ in range(unlock_delta):
        press(ev, 0, f, DOWN)  # Row 18/19: UNLOCK ALL
        f += 16
    press(ev, 0, f, RIGHT)     # Unlock All -> ON
    press(ev, 0, f + 30, B)    # Save & exit to Title

    # P1: Title -> Multi -> Ring Link
    t1 = f + 240
    press(ev, 0, t1, START)
    press(ev, 0, t1 + 80, START)
    press(ev, 0, t1 + 150, DOWN)
    press(ev, 0, t1 + 175, A)
    press(ev, 0, t1 + 220, DOWN)
    press(ev, 0, t1 + 240, DOWN)
    press(ev, 0, t1 + 265, A)
    # P2: Title -> Multi -> Ring Link
    press(ev, 1, 420, START)
    press(ev, 1, 500, START)
    press(ev, 1, 570, DOWN)
    press(ev, 1, 595, A)
    press(ev, 1, 640, DOWN)
    press(ev, 1, 660, DOWN)
    press(ev, 1, 685, A)

    # P1 starts Ring Link -> VS (default) -> 50cc -> Char -> Special Cup -> Rainbow Road!
    s = t1 + 500
    press(ev, 0, s, START)
    press(ev, 0, s + 480, A)      # Confirm VS
    press(ev, 0, s + 630, A)      # Confirm 50cc
    press(ev, 1, s + 770, RIGHT)  # P2 -> Luigi
    press(ev, 0, s + 810, A)      # P1 char
    press(ev, 1, s + 810, A)      # P2 char
    press(ev, 0, s + 930, A)      # P1 OK
    press(ev, 1, s + 930, A)      # P2 OK
    # Special Cup = cup 4 (4x DOWN from Mushroom Cup)
    for idx in range(4):
        press(ev, 0, s + 1240 + idx * 30, DOWN)
    press(ev, 0, s + 1370, A)     # Enter Special Cup tracks
    # Rainbow Road = track 3 (3x DOWN)
    for idx in range(3):
        press(ev, 0, s + 1420 + idx * 30, DOWN)
    press(ev, 0, s + 1520, A)     # Select Rainbow Road
    press(ev, 0, s + 1620, A)     # Confirm -> load Rainbow Road!

    def sample_bgm(frame):
        with tempfile.TemporaryDirectory() as td:
            csv = Path(td) / 'in.csv'
            csv.write_text('\n'.join(f'{f},{pl},{k:x}' for f, pl, k in sorted(ev)) + '\n')
            cmd = [
                str(a.runner), '--players', '2', '--ring',
                '--rom', str(a.rom), '--bios', str(a.bios),
                '--input', str(csv), '--frames', str(frame),
                '--dump', hex(bgm_info_addr), '--dump-words', '2',
            ]
            res = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
            assert res.returncode == 0, res.stderr
            data = json.loads(res.stdout)
            return data['nodes'][0]['dump'][0], data['nodes'][0]['game']['headerIndex']

    # Sample right after countdown fanfare when Rainbow Road lead-in intro (song 36) is playing,
    # then later when it transitions to looping Rainbow Road (song 28).
    hdr_intro, track_idx = sample_bgm(s + 2700)
    hdr_loop, _ = sample_bgm(s + 3330)
    assert hdr_intro in intro_hdrs, (
        f'Expected Rainbow Road lead-in intro (song 36, hdr in {[hex(x) for x in intro_hdrs]}) at frame {s + 2700}, '
        f'got {hex(hdr_intro)} (headerIdx={track_idx})')
    assert hdr_loop in loop_hdrs, (
        f'Expected Rainbow Road main loop (song 28, hdr in {[hex(x) for x in loop_hdrs]}) at frame {s + 3330}, got {hex(hdr_loop)}')
    print(f'PASS Rainbow Road Lead-In Intro Music (Ring Link Shared Audio): intro={hex(hdr_intro)} (song 36) -> loop={hex(hdr_loop)} (song 28)!')


if __name__ == '__main__':
    main()
