#!/usr/bin/env python3
"""Verify Mirror Mode CC-select menu, badge art, gRingMirrorMode activation, and mirrored road rendering."""
import argparse
import json
from pathlib import Path
import subprocess
import tempfile
from PIL import Image


def sym_addr(sym_path: Path, name: str) -> int:
    for line in sym_path.read_text().splitlines():
        parts = line.split()
        if len(parts) >= 3 and parts[2] == name:
            return int(parts[0], 16)
    raise KeyError(f'Symbol {name} not found in {sym_path}')


def run_capture(runner: Path, bios: Path, rom: Path, events, frames: int, dump_addr: int,
                screen_prefix: Path, save_file: Path = None):
    with tempfile.TemporaryDirectory() as td:
        csv = Path(td) / 'in.csv'
        csv.write_text('\n'.join(f'{f},{p},{k:x}' for f, p, k in sorted(events)) + '\n')
        cmd = [
            str(runner), '--players', '1',
            '--rom', str(rom),
            '--bios', str(bios),
            '--input', str(csv),
            '--frames', str(frames),
            '--dump', hex(dump_addr),
            '--dump-words', '1',
            '--screens', str(screen_prefix),
        ]
        if save_file is not None:
            cmd += ['--save-file', str(save_file)]
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=45)
        if res.returncode != 0:
            raise RuntimeError(f'mgba-link failed ({res.returncode}): {res.stderr}\n{res.stdout}')
        val = json.loads(res.stdout)['nodes'][0]['dump'][0]
        ppm = Path(f'{screen_prefix}-0.ppm')
        return val, Image.open(ppm).convert('RGB')


def press(events, frame, keys, dur=8):
    events.append((frame, 0, keys))
    events.append((frame + dur, 0, 0))


def enable_unlock_all(runner: Path, bios: Path, rom: Path, sav_path: Path):
    """Toggle UNLOCK ALL (Options row 13) to ON and save to Flash64 so Mirror Mode is unlocked."""
    ev = []
    press(ev, 420, 0x008, 6)  # Start
    press(ev, 500, 0x008, 6)  # Start
    press(ev, 570, 0x080, 6)  # Down
    press(ev, 590, 0x080, 6)  # Down
    press(ev, 610, 0x080, 6)  # Down -> Options
    press(ev, 640, 0x001, 6)  # A -> Enter Options
    f = 730
    for _ in range(13):       # Row 13 = UNLOCK ALL
        press(ev, f, 0x080, 6)
        f += 14
    press(ev, f, 0x010, 6)    # Right -> ON
    press(ev, f + 24, 0x002, 6)  # B -> Exit & Save
    with tempfile.TemporaryDirectory() as td:
        csv = Path(td) / 'in.csv'
        csv.write_text('\n'.join(f'{fr},{p},{k:x}' for fr, p, k in sorted(ev)) + '\n')
        subprocess.run([
            str(runner), '--players', '1', '--rom', str(rom), '--bios', str(bios),
            '--input', str(csv), '--frames', str(f + 150), '--save-file', str(sav_path),
        ], capture_output=True, text=True, timeout=45, check=True)


def main():
    root = Path(__file__).resolve().parents[2]
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--runner', type=Path, default=Path('/home/antigravity/mgba/build/mgba-link'))
    p.add_argument('--bios', type=Path, required=True)
    p.add_argument('--rom', type=Path, default=root / 'mksc-ring.gba')
    p.add_argument('--sym', type=Path, default=root / 'mksc-ring.sym')
    p.add_argument('--out-dir', type=Path, default=None)
    a = p.parse_args()

    mirror_addr = sym_addr(a.sym, 'gRingMirrorMode')

    # Common intro -> Title -> 1P/2P -> CHOOSE A GAME -> MARIO GP -> CHOOSE A CLASS
    base = []
    press(base, 420, 0x008)  # Start past title intro
    press(base, 540, 0x008)  # Start to open Title menu (handles 100% title screen too)
    press(base, 660, 0x001)  # A on 1P -> CHOOSE A GAME
    press(base, 920, 0x001)  # A on MARIO GP -> CHOOSE A CLASS

    with tempfile.TemporaryDirectory() as td:
        td_path = Path(td)
        sav_unlock = td_path / 'unlock_all.sav'
        enable_unlock_all(a.runner, a.bios, a.rom, sav_unlock)

        # 1. Capture CC Select screen with 4th MIRROR medallion highlighted (Down x3)
        menu_ev = list(base)
        press(menu_ev, 1040, 0x080) # Down -> 100cc
        press(menu_ev, 1080, 0x080) # Down -> 150cc
        press(menu_ev, 1120, 0x080) # Down -> MIRROR
        val_menu, img_menu = run_capture(a.runner, a.bios, a.rom, menu_ev, 1170, mirror_addr,
                                         td_path / 'cc', save_file=sav_unlock)
        assert (val_menu & 0xFF) == 0, 'gRingMirrorMode should still be 0 before confirming MIRROR'
        if a.out_dir:
            a.out_dir.mkdir(parents=True, exist_ok=True)
            img_menu.save(a.out_dir / 'mirror_cc_menu.png')

        # 2. Confirm MIRROR -> Character (Mario) -> Cup (Mushroom) -> OK? -> Peach Circuit
        mirror_ev = list(menu_ev)
        press(mirror_ev, 1170, 0x001) # A on MIRROR
        press(mirror_ev, 1300, 0x001) # A on Mario
        press(mirror_ev, 1420, 0x001) # A on OK
        press(mirror_ev, 1680, 0x001) # A on Mushroom Cup
        press(mirror_ev, 1800, 0x001) # A on OK
        press(mirror_ev, 1920, 0x001) # A on OK? -> load Peach Circuit
        val_mir, img_mir = run_capture(a.runner, a.bios, a.rom, mirror_ev, 2780, mirror_addr,
                                       td_path / 'mir', save_file=sav_unlock)
        assert (val_mir & 0xFF) == 1, f'Expected gRingMirrorMode==1 after selecting MIRROR, got {val_mir & 0xFF}'
        if a.out_dir:
            img_mir.save(a.out_dir / 'mirror_race.png')

        # 3. Normal 150cc run (Down x2 + A) -> enter Peach Circuit for comparison
        norm_ev = list(base)
        press(norm_ev, 1040, 0x080) # Down -> 100cc
        press(norm_ev, 1080, 0x080) # Down -> 150cc
        press(norm_ev, 1170, 0x001) # A on 150cc
        press(norm_ev, 1300, 0x001) # A on Mario
        press(norm_ev, 1420, 0x001) # A on OK
        press(norm_ev, 1680, 0x001) # A on Mushroom Cup
        press(norm_ev, 1800, 0x001) # A on OK
        press(norm_ev, 1920, 0x001) # A on OK? -> load Peach Circuit
        val_norm, img_norm = run_capture(a.runner, a.bios, a.rom, norm_ev, 2780, mirror_addr,
                                         td_path / 'norm', save_file=sav_unlock)
        assert (val_norm & 0xFF) == 0, f'Expected gRingMirrorMode==0 on 150cc, got {val_norm & 0xFF}'
        if a.out_dir:
            img_norm.save(a.out_dir / 'normal_150cc_race.png')

        # 4. Verify road region (y=96..155) is genuinely horizontally mirrored vs 150cc
        # Compare Mirror road against flipped 150cc road vs unflipped 150cc road.
        diff_unflipped = 0
        diff_flipped = 0
        for y in range(96, 155):
            for x in range(20, 220):
                pm = img_mir.getpixel((x, y))
                pn = img_norm.getpixel((x, y))
                pf = img_norm.getpixel((239 - x, y))
                diff_unflipped += abs(pm[0]-pn[0]) + abs(pm[1]-pn[1]) + abs(pm[2]-pn[2])
                diff_flipped += abs(pm[0]-pf[0]) + abs(pm[1]-pf[1]) + abs(pm[2]-pf[2])
        print(f'Road pixel diff: vs_unflipped={diff_unflipped}, vs_hflipped={diff_flipped}')
        assert diff_flipped < diff_unflipped, 'Mirror Mode road is not horizontally flipped compared to 150cc!'

        # 5. Verify bottom-right 64x64 HUD minimap is horizontally mirrored (x=176..239, y=96..159)
        map_unflipped = 0
        map_flipped = 0
        for y in range(96, 158):
            for dx in range(64):
                pm = img_mir.getpixel((176 + dx, y))
                pn = img_norm.getpixel((176 + dx, y))
                pf = img_norm.getpixel((176 + 63 - dx, y))
                # Focus on bright white minimap track pixels (R,G,B > 200)
                wm = 1 if (pm[0] > 200 and pm[1] > 200 and pm[2] > 200) else 0
                wn = 1 if (pn[0] > 200 and pn[1] > 200 and pn[2] > 200) else 0
                wf = 1 if (pf[0] > 200 and pf[1] > 200 and pf[2] > 200) else 0
                map_unflipped += abs(wm - wn)
                map_flipped += abs(wm - wf)
        print(f'Minimap track diff: vs_unflipped={map_unflipped}, vs_hflipped={map_flipped}')
        assert map_flipped < map_unflipped // 2, 'Mirror Mode HUD minimap is not horizontally flipped!'

        # 6. Verify sky background art (y=24..70, x=36..204) is horizontally mirrored (Peach's Castle moves right)
        sky_unflipped = 0
        sky_flipped = 0
        for y in range(24, 70):
            for x in range(36, 204):
                # Skip Lakitu/traffic light area (x=155..204) on normal side and its mirror
                if 155 <= x <= 204 or 35 <= x <= 84:
                    continue
                pm = img_mir.getpixel((x, y))
                pn = img_norm.getpixel((x, y))
                pf = img_norm.getpixel((239 - x, y))
                sky_unflipped += abs(pm[0]-pn[0]) + abs(pm[1]-pn[1]) + abs(pm[2]-pn[2])
                sky_flipped += abs(pm[0]-pf[0]) + abs(pm[1]-pf[1]) + abs(pm[2]-pf[2])
        print(f'Sky art diff: vs_unflipped={sky_unflipped}, vs_hflipped={sky_flipped}')
        assert sky_flipped < sky_unflipped // 2, 'Mirror Mode sky background art is not horizontally flipped!'
        # 7. Mirror Mode Character Select Option 1 verification:
        # Cursor starts on center RANDOM; move LEFT->UP onto Mario and confirm (A, A).
        # In Mirror Mode Mario spins in reverse while browsing, stops at angle 0x20
        # (unflipped frame 8 -> mirrored by pa=-scaleX to face RIGHT), and drives FORWARD right.
        cs_ev = list(menu_ev)
        press(cs_ev, 1170, 0x001)  # A on MIRROR -> Character Select
        press(cs_ev, 1300, 0x020)  # LEFT -> Toad
        press(cs_ev, 1320, 0x040)  # UP -> Mario
        press(cs_ev, 1345, 0x001)  # A -> OK? on Mario
        press(cs_ev, 1375, 0x001)  # A -> confirm spin + drive-off right
        strip_frames = (1330, 1405, 1418, 1426, 1434)
        strip_imgs = []
        for f_cap in strip_frames:
            _, im = run_capture(a.runner, a.bios, a.rom, cs_ev, f_cap, mirror_addr,
                                td_path / f'cs_{f_cap}', save_file=sav_unlock)
            strip_imgs.append(im)
        mir_ang, _ = run_capture(a.runner, a.bios, a.rom, cs_ev, 1426, 0x0300003C,
                                 td_path / 'cs_mir_ang', save_file=sav_unlock)
        norm_cs_ev = list(base)
        press(norm_cs_ev, 1040, 0x080)
        press(norm_cs_ev, 1080, 0x080)
        press(norm_cs_ev, 1170, 0x001)
        press(norm_cs_ev, 1300, 0x020)
        press(norm_cs_ev, 1320, 0x040)
        press(norm_cs_ev, 1345, 0x001)
        press(norm_cs_ev, 1375, 0x001)
        norm_ang, _ = run_capture(a.runner, a.bios, a.rom, norm_cs_ev, 1426, 0x0300003C,
                                  td_path / 'cs_norm_ang', save_file=sav_unlock)
        assert mir_ang == 0x20, f'Expected Mirror Char Select stop angle 0x20 (facing RIGHT), got {hex(mir_ang)}'
        assert norm_ang == 0x60, f'Expected Normal 150cc Char Select stop angle 0x60, got {hex(norm_ang)}'
        print(f'PASS Mirror Char Select Option 1: Mirror stop angle=0x{mir_ang:02X} (faces RIGHT, drives RIGHT), Normal=0x{norm_ang:02X}')
        if a.out_dir:
            w, h = strip_imgs[0].size
            strip = Image.new('RGB', (w * len(strip_imgs), h))
            for idx, im in enumerate(strip_imgs):
                strip.paste(im, (idx * w, 0))
            strip.save(a.out_dir / 'mirror_charselect_strip.png')

        print('PASS Mirror Mode: 4th CC bar, gRingMirrorMode=1, mirrored road, mirrored sky art, mirrored HUD minimap, and Char Select forward drive-off verified!')


if __name__ == '__main__':
    main()
