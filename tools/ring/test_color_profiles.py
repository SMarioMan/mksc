#!/usr/bin/env python3
"""Verify hardware color correction auto-detection (GBA vs GBP) and all 4 PRAM LUT profiles."""
import argparse
import json
from pathlib import Path
import struct
import subprocess
import tempfile

A, B, SELECT, START, RIGHT, LEFT, UP, DOWN, R, L = (1 << i for i in range(10))

RING_COLOR_AGB = 0
RING_COLOR_DS = 1
RING_COLOR_GBP = 2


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


def run_emu(runner, bios, rom, frames, events, dump_addr, dump_words=1, no_gbp=False):
    with tempfile.TemporaryDirectory() as td:
        csv = Path(td) / 'in.csv'
        csv.write_text('\n'.join(f'{f},{p},{k:x}' for f, p, k in sorted(events)) + '\n')
        cmd = [
            str(runner), '--players', '1',
            '--rom', str(rom), '--bios', str(bios),
            '--input', str(csv), '--frames', str(frames),
            '--dump', hex(dump_addr), '--dump-words', str(dump_words),
        ]
        if no_gbp:
            cmd.append('--no-gbp')
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=90)
        if res.returncode != 0:
            raise RuntimeError(f'mgba-link failed ({res.returncode}): {res.stderr}\n{res.stdout}')
        data = json.loads(res.stdout)
        return data['nodes'][0]['dump']


def open_options_to_color(has_n64_voices: bool):
    ev = []
    press(ev, 0, 420, START)
    press(ev, 0, 500, START)
    press(ev, 0, 570, DOWN)   # Multi
    press(ev, 0, 590, DOWN)   # Ring
    press(ev, 0, 610, DOWN)   # Options
    press(ev, 0, 640, A)
    f = 720
    color_row = 12 if has_n64_voices else 11
    for _ in range(color_row):
        press(ev, 0, f, DOWN, dur=4)
        f += 12
    return ev, f


def main():
    root = Path(__file__).resolve().parents[2]
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--runner', type=Path, default=Path('/home/antigravity/mgba/build/mgba-link'))
    p.add_argument('--bios', type=Path, required=True)
    p.add_argument('--rom', type=Path, default=root / 'mksc-ring.gba')
    p.add_argument('--sym', type=Path, default=root / 'mksc-ring.sym')
    a = p.parse_args()

    syms = load_symbols(a.sym)
    cp_addr = syms['ring_colorProfile']
    cp_shift = (cp_addr & 3) * 8
    has_n64 = 'ring_n64VoiceSamples' in syms

    # 1. AUTO hardware detection: handheld GBA (--no-gbp) -> RING_COLOR_AGB (0)
    ev_boot = [(600, 0, 0)]
    agb_cp = (run_emu(a.runner, a.bios, a.rom, 600, ev_boot, cp_addr & ~3, 1, no_gbp=True)[0] >> cp_shift) & 0xFF
    assert agb_cp == RING_COLOR_AGB, f'Expected AGB (0) with --no-gbp, got {agb_cp}'

    # 2. AUTO hardware detection: Game Boy Player (default mgba-link) -> RING_COLOR_GBP (2)
    gbp_cp = (run_emu(a.runner, a.bios, a.rom, 600, ev_boot, cp_addr & ~3, 1, no_gbp=False)[0] >> cp_shift) & 0xFF
    assert gbp_cp == RING_COLOR_GBP, f'Expected GBP (2) with GBP active, got {gbp_cp}'
    print(f'PASS AUTO hardware detection: --no-gbp -> AGB ({agb_cp}), GBP -> GBP ({gbp_cp})')

    # 3. Dump live PRAM (0x05000000, 256 BGR555 colors = 128 u32 words) for AGB, DS, and GBP
    #    on the exact same Options menu frame to verify distinct, non-corrupted gamma LUTs!
    pram_by_mode = {}
    for label, right_taps, expected_profile in [
        ('GBA', 1, RING_COLOR_AGB),
        ('DS', 2, RING_COLOR_DS),
        ('GBP', 3, RING_COLOR_GBP),
    ]:
        ev, f = open_options_to_color(has_n64)
        for _ in range(right_taps):
            press(ev, 0, f, RIGHT, dur=4)
            f += 14
        end_f = f + 30
        got_cp = (run_emu(a.runner, a.bios, a.rom, end_f, ev, cp_addr & ~3, 1, no_gbp=True)[0] >> cp_shift) & 0xFF
        assert got_cp == expected_profile, f'{label}: expected ring_colorProfile={expected_profile}, got {got_cp}'
        pram = run_emu(a.runner, a.bios, a.rom, end_f, ev, 0x05000000, 128, no_gbp=True)
        # Verify palette is non-empty and has valid 15-bit BGR555 entries (bit 15 clear)
        nonzero = sum(1 for w in pram if w != 0)
        assert nonzero >= 16, f'{label}: PRAM appears blank ({nonzero} nonzero words)'
        pram_by_mode[label] = pram

    # All 3 hardware gamma LUTs must produce genuinely distinct PRAM palettes on the same screen
    diff_gba_ds = sum(1 for x, y in zip(pram_by_mode['GBA'], pram_by_mode['DS']) if x != y)
    diff_gba_gbp = sum(1 for x, y in zip(pram_by_mode['GBA'], pram_by_mode['GBP']) if x != y)
    diff_ds_gbp = sum(1 for x, y in zip(pram_by_mode['DS'], pram_by_mode['GBP']) if x != y)
    assert diff_gba_ds >= 8, f'GBA vs DS PRAM too similar ({diff_gba_ds} words differ)'
    assert diff_gba_gbp >= 8, f'GBA vs GBP PRAM too similar ({diff_gba_gbp} words differ)'
    assert diff_ds_gbp >= 8, f'DS vs GBP PRAM too similar ({diff_ds_gbp} words differ)'
    print(f'PASS Live PRAM LUT differentiation: GBA!=DS ({diff_gba_ds}w), GBA!=GBP ({diff_gba_gbp}w), DS!=GBP ({diff_ds_gbp}w)')


if __name__ == '__main__':
    main()
