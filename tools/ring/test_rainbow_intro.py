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
    intro_hdr = struct.unpack_from('<I', rom_bytes, song_tbl_off + 36 * 8)[0]
    loop_hdr = struct.unpack_from('<I', rom_bytes, song_tbl_off + 28 * 8)[0]
    # gMPlayTable[0].info points to gMPlayInfo_BGM (first word is songHeader)
    mplay_tbl_off = syms['gMPlayTable'] - 0x08000000
    bgm_info_addr = struct.unpack_from('<I', rom_bytes, mplay_tbl_off)[0]

    # P1 enables Shared Audio + Unlock All in Options, then P1+P2 enter Ring Link VS -> Special Cup -> Rainbow Road!
    ev = []
    press(ev, 0, 420, START)
    press(ev, 0, 500, START)
    press(ev, 0, 570, DOWN)
    press(ev, 0, 590, DOWN)
    press(ev, 0, 610, DOWN)
    press(ev, 0, 640, A)       # OPTIONS
    for f in (740, 758, 776, 794, 812):
        press(ev, 0, f, DOWN)  # Row 5: SHARED AUDIO
    press(ev, 0, 830, RIGHT)   # Shared Audio -> ON
    press(ev, 0, 848, DOWN)    # Row 6: UNLOCK ALL
    press(ev, 0, 866, RIGHT)   # Unlock All -> ON
    press(ev, 0, 895, B)       # Save & exit to Title

    # P1: Title -> Multi -> Ring Link (60fps cadence matching test_options.py)
    press(ev, 0, 1120, START)
    press(ev, 0, 1200, START)
    press(ev, 0, 1270, DOWN)
    press(ev, 0, 1295, A)
    press(ev, 0, 1340, DOWN)
    press(ev, 0, 1360, DOWN)
    press(ev, 0, 1385, A)
    # P2: Title -> Multi -> Ring Link
    press(ev, 1, 420, START)
    press(ev, 1, 500, START)
    press(ev, 1, 570, DOWN)
    press(ev, 1, 595, A)
    press(ev, 1, 640, DOWN)
    press(ev, 1, 660, DOWN)
    press(ev, 1, 685, A)

    # P1 starts Ring Link -> VS (default) -> 50cc -> Char -> Special Cup -> Rainbow Road!
    press(ev, 0, 1620, START)
    press(ev, 0, 2100, A)      # Confirm VS
    press(ev, 0, 2250, A)      # Confirm 50cc
    press(ev, 1, 2390, RIGHT)  # P2 -> Luigi
    press(ev, 0, 2430, A)      # P1 char
    press(ev, 1, 2430, A)      # P2 char
    press(ev, 0, 2550, A)      # P1 OK
    press(ev, 1, 2550, A)      # P2 OK
    # Special Cup = cup 4 (4x DOWN from Mushroom Cup)
    for idx, f in enumerate((2860, 2890, 2920, 2950)):
        press(ev, 0, f, DOWN)
    press(ev, 0, 2990, A)      # Enter Special Cup tracks
    # Rainbow Road = track 3 (3x DOWN)
    for idx, f in enumerate((3040, 3070, 3100)):
        press(ev, 0, f, DOWN)
    press(ev, 0, 3140, A)      # Select Rainbow Road
    press(ev, 0, 3240, A)      # Confirm -> load Rainbow Road!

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

    # Sample right after countdown fanfare (~4320) when Rainbow Road lead-in intro (song 36) is playing,
    # then later (~4950) when it transitions to looping Rainbow Road (song 28).
    hdr_intro, track_idx = sample_bgm(4320)
    hdr_loop, _ = sample_bgm(4950)
    assert hdr_intro == intro_hdr, (
        f'Expected Rainbow Road lead-in intro (song 36, hdr={hex(intro_hdr)}) at frame 4320, '
        f'got {hex(hdr_intro)} (headerIdx={track_idx})')
    assert hdr_loop == loop_hdr, (
        f'Expected Rainbow Road main loop (song 28, hdr={hex(loop_hdr)}) at frame 4950, got {hex(hdr_loop)}')
    print(f'PASS Rainbow Road Lead-In Intro Music (Ring Link Shared Audio): intro={hex(hdr_intro)} (song 36) -> loop={hex(hdr_loop)} (song 28)!')


if __name__ == '__main__':
    main()
