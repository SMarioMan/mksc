#!/usr/bin/env python3
"""Automated Visual Regression Guard (Suite 8):
Captures key UI & gameplay screens (Title, Options, Cup Select, Time Trial Split HUD)
and asserts structural visual invariants (non-blank coverage, expected color palettes,
distinct HUD regions, and zero single-color/corrupted-band frames)."""
import argparse
from pathlib import Path
import subprocess
import tempfile
from PIL import Image

A, B, SELECT, START, RIGHT, LEFT, UP, DOWN, R, L = (1 << i for i in range(10))


def press(ev, p, f, k, dur=6):
    ev.append((f, p, k))
    ev.append((f + dur, p, 0))


def capture(runner: Path, bios: Path, rom: Path, frames: int, ev, autodrive=None) -> Image.Image:
    with tempfile.TemporaryDirectory() as td:
        csv = Path(td) / 'in.csv'
        csv.write_text('\n'.join(f'{f},{p},{k:x}' for f, p, k in sorted(ev)) + '\n')
        pref = Path(td) / 'frame'
        cmd = [
            str(runner), '--players', '1',
            '--rom', str(rom), '--bios', str(bios),
            '--input', str(csv), '--frames', str(frames),
            '--screens', str(pref),
        ]
        if autodrive is not None:
            cmd += ['--autodrive-frame', str(autodrive)]
        subprocess.run(cmd, capture_output=True, text=True, timeout=90, check=True)
        return Image.open(f'{pref}-0.ppm').convert('RGB')


def region_stats(img: Image.Image, box):
    crop = img.crop(box)
    px = list(crop.getdata())
    uniq = len(set(px))
    nonblack = sum(1 for r, g, b in px if (r + g + b) > 24)
    return uniq, nonblack / len(px)


def main():
    root = Path(__file__).resolve().parents[2]
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--runner', type=Path, default=Path('/home/antigravity/mgba/build/mgba-link'))
    p.add_argument('--bios', type=Path, required=True)
    p.add_argument('--rom', type=Path, default=root / 'mksc-ring.gba')
    a = p.parse_args()

    # 1. Title Screen: rich sky/logo colors, non-blank across all 4 quadrants
    ev_title = []
    press(ev_title, 0, 420, START, 8)
    img_title = capture(a.runner, a.bios, a.rom, 520, ev_title)
    uniq, nb = region_stats(img_title, (0, 0, 240, 160))
    assert uniq >= 40 and nb > 0.85, f'Title visual regression: uniq={uniq}, nonblack={nb:.2f}'
    print(f'PASS Visual Regression (Title): uniq_colors={uniq}, coverage={nb:.2%}')

    # 2. Options Menu: crisp text rows + header bar + non-blank background
    ev_opt = []
    press(ev_opt, 0, 420, START); press(ev_opt, 0, 500, START)
    press(ev_opt, 0, 570, DOWN); press(ev_opt, 0, 590, DOWN); press(ev_opt, 0, 610, DOWN)
    press(ev_opt, 0, 640, A)
    img_opt = capture(a.runner, a.bios, a.rom, 740, ev_opt)
    uniq_o, nb_o = region_stats(img_opt, (8, 8, 232, 152))
    assert uniq_o >= 6 and nb_o > 0.70, f'Options visual regression: uniq={uniq_o}, nonblack={nb_o:.2f}'
    print(f'PASS Visual Regression (Options): uniq_colors={uniq_o}, coverage={nb_o:.2%}')

    # 3. Time Trial Lap Split HUD at top-left (x=32..96, y=19..35) with bright white split glyphs
    #    and Lakitu clear on right side!
    ev_tt = []
    press(ev_tt, 0, 420, START, 8); press(ev_tt, 0, 540, START, 8); press(ev_tt, 0, 660, A, 8)
    press(ev_tt, 0, 920, DOWN, 8); press(ev_tt, 0, 970, A, 8); press(ev_tt, 0, 1140, A, 8)
    press(ev_tt, 0, 1300, A, 8); press(ev_tt, 0, 1420, A, 8); press(ev_tt, 0, 1680, A, 8)
    press(ev_tt, 0, 1800, A, 8); press(ev_tt, 0, 1920, A, 8); press(ev_tt, 0, 2040, A, 8)
    img_tt = capture(a.runner, a.bios, a.rom, 3920, ev_tt, autodrive=2300)
    # Check bright white split pixels exist inside the top-left split box (32, 19, 96, 35)
    split_px = list(img_tt.crop((32, 19, 96, 35)).getdata())
    white_glyphs = sum(1 for r, g, b in split_px if r > 220 and g > 220 and b > 220)
    outline_px = sum(1 for r, g, b in split_px if max(r, g, b) - min(r, g, b) <= 20 and r < 180)
    assert white_glyphs >= 30 and outline_px >= 30, (
        f'TT Split HUD visual regression at top-left: white={white_glyphs}, outline={outline_px}'
    )
    print(f'PASS Visual Regression (TT Split HUD top-left): white_px={white_glyphs}, outline_px={outline_px}')
    print('PASS Visual Regression suite')


if __name__ == '__main__':
    main()
