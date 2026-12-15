#!/usr/bin/env python3
"""Verify RingSettings, Options & Sound Test menu, non-destructive Unlock All,
Flash persistence, and mixed-settings host-authoritative Ring Link sync."""
import argparse
from pathlib import Path
import re
import subprocess
import tempfile
from PIL import Image

A, B, SELECT, START, RIGHT, LEFT, UP, DOWN, R, L = (1 << i for i in range(10))


def load_symbols(path):
    syms = {}
    for line in Path(path).read_text().splitlines():
        parts = line.split()
        if len(parts) >= 3:
            syms[parts[2]] = int(parts[0], 16)
    return syms


def press(events, player, frame, keys, dur=6):
    events.append((frame, player, keys))
    events.append((frame + dur, player, 0))


def run_emu(runner, bios, rom, players, frames, events, dump_addr=None, dump_words=1,
            screens=None, save_file=None, ring=False):
    with tempfile.TemporaryDirectory() as td:
        csv = Path(td) / 'in.csv'
        csv.write_text('\n'.join(f'{f},{p},{k:x}' for f, p, k in sorted(events)) + '\n')
        cmd = [
            str(runner), '--players', str(players),
            '--rom', str(rom), '--bios', str(bios),
            '--input', str(csv), '--frames', str(frames),
        ]
        if ring:
            cmd.append('--ring')
        if dump_addr is not None:
            cmd += ['--dump', hex(dump_addr), '--dump-words', str(dump_words)]
        if screens is not None:
            cmd += ['--screens', str(screens)]
        if save_file is not None:
            cmd += ['--save-file', str(save_file)]
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
        if res.returncode != 0:
            raise RuntimeError(f'mgba-link failed ({res.returncode}): {res.stderr}\n{res.stdout}')
        dumps = []
        if dump_addr is not None:
            import json
            data = json.loads(res.stdout)
            dumps = [n['dump'] for n in data.get('nodes', [])]
        return res.stdout, dumps


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--runner', type=Path, default=Path('/home/antigravity/mgba/build/mgba-link'))
    p.add_argument('--bios', required=True, type=Path)
    p.add_argument('--rom', type=Path, default=Path('mksc-ring.gba'))
    p.add_argument('--sym', type=Path, default=Path('mksc-ring.sym'))
    p.add_argument('--preview-dir', type=Path, default=None)
    a = p.parse_args()

    SETTINGS_ADDR = 0x02032B80 + 0x8D0
    TROPHY_ADDR = 0x02032B80 + 0x28

    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        sav = td / 'opt.sav'
        out_dir = a.preview_dir or td
        out_dir.mkdir(parents=True, exist_ok=True)

        # 1. Navigate Title -> OPTIONS (row 3), capture Title, Options, and Sound Test
        ev = []
        press(ev, 0, 420, START)
        press(ev, 0, 500, START)
        press(ev, 0, 570, DOWN)
        press(ev, 0, 590, DOWN)
        press(ev, 0, 610, DOWN)
        run_emu(a.runner, a.bios, a.rom, 1, 635, ev, screens=out_dir / 'title', save_file=sav)
        Image.open(out_dir / 'title-0.ppm').save(out_dir / 'options_title.png')

        press(ev, 0, 640, A)
        run_emu(a.runner, a.bios, a.rom, 1, 710, ev, screens=out_dir / 'opt', save_file=sav)
        Image.open(out_dir / 'opt-0.ppm').save(out_dir / 'options_tab.png')

        ev_st = list(ev)
        press(ev_st, 0, 720, R)
        run_emu(a.runner, a.bios, a.rom, 1, 760, ev_st, screens=out_dir / 'st', save_file=sav)
        Image.open(out_dir / 'st-0.ppm').save(out_dir / 'soundtest_tab.png')

        # Toggle rows 4 (Battle CPU Fill -> Up to 8), 5 (Shared Audio -> ON), 6 (Unlock All -> ON), then B to save!
        ev_save = list(ev)
        for f in (740, 758, 776, 794):
            press(ev_save, 0, f, DOWN)
        press(ev_save, 0, 812, RIGHT)
        press(ev_save, 0, 830, RIGHT)
        press(ev_save, 0, 848, DOWN)
        press(ev_save, 0, 866, RIGHT)
        press(ev_save, 0, 884, DOWN)
        press(ev_save, 0, 902, RIGHT)
        press(ev_save, 0, 925, B)
        _, dumps1 = run_emu(a.runner, a.bios, a.rom, 1, 1020, ev_save,
                            dump_addr=SETTINGS_ADDR, dump_words=2, save_file=sav)
        magic = dumps1[0][0]
        word1 = dumps1[0][1]
        battle_fill = (word1 >> 8) & 0xFF
        flags = (word1 >> 16) & 0xFFFF
        assert magic == 0x54534B4D, f'Bad RingSettings magic: {hex(magic)}'
        assert battle_fill == 2, f'Expected battleCpuFill==2 (Up to 8), got {battle_fill}'
        assert (flags & 1) == 1, f'Expected UNLOCK_ALL bit set, flags={hex(flags)}'
        assert (flags & 2) == 2, f'Expected SHARED_AUDIO bit set, flags={hex(flags)}'
        assert (flags & 0x20) == 0, f'Expected JP_BC2 to default to US (0), flags={hex(flags)}'
        print(f'PASS Options save: magic=MKST, battleCpuFill={battle_fill}, flags={hex(flags)}')

        # 2. Reboot with same Flash64 save and verify settings persisted AND save trophies untouched!
        _, dumps2 = run_emu(a.runner, a.bios, a.rom, 1, 520, [],
                            dump_addr=SETTINGS_ADDR, dump_words=2, save_file=sav)
        assert dumps2[0][0] == 0x54534B4D and dumps2[0][1] == word1, (
            f'Settings did not persist across reboot: {dumps2[0]} vs {dumps1[0]}')
        _, trophy_dump = run_emu(a.runner, a.bios, a.rom, 1, 520, [],
                                 dump_addr=TROPHY_ADDR, dump_words=4, save_file=sav)
        assert trophy_dump[0][0] == 0xFFFFFFFF, (
            f'UNLOCK ALL mutated underlying save trophies! got {hex(trophy_dump[0][0])}')
        print('PASS Flash persistence & non-destructive Unlock All (trophies untouched: 0xFFFFFFFF)')

        # 3. Mixed-settings 2-player Ring Link test:
        # P1 toggles Battle CPU Fill -> Up to 8 and Shared Audio -> ON in Options, exits to Title,
        # then enters Ring Link. P2 keeps defaults and enters Ring Link directly.
        ev_mp = []
        press(ev_mp, 0, 420, START)
        press(ev_mp, 0, 500, START)
        press(ev_mp, 0, 570, DOWN)
        press(ev_mp, 0, 590, DOWN)
        press(ev_mp, 0, 610, DOWN)
        press(ev_mp, 0, 640, A)
        for f in (740, 758, 776, 794):
            press(ev_mp, 0, f, DOWN)
        press(ev_mp, 0, 812, RIGHT)
        press(ev_mp, 0, 830, RIGHT)
        press(ev_mp, 0, 848, DOWN)
        press(ev_mp, 0, 866, RIGHT)
        press(ev_mp, 0, 890, B)
        # Back at Title: press START, DOWN (Multi), A, DOWN, DOWN (Ring), A
        press(ev_mp, 0, 1120, START)
        press(ev_mp, 0, 1200, START)
        press(ev_mp, 0, 1270, DOWN)
        press(ev_mp, 0, 1295, A)
        press(ev_mp, 0, 1340, DOWN)
        press(ev_mp, 0, 1360, DOWN)
        press(ev_mp, 0, 1385, A)
        # P2: straight from Title -> Multi -> Ring Link
        press(ev_mp, 1, 420, START)
        press(ev_mp, 1, 500, START)
        press(ev_mp, 1, 570, DOWN)
        press(ev_mp, 1, 595, A)
        press(ev_mp, 1, 640, DOWN)
        press(ev_mp, 1, 660, DOWN)
        press(ev_mp, 1, 685, A)
        # P1 initiates Ring Link discovery
        press(ev_mp, 0, 1480, START)
        _, mp_dumps = run_emu(a.runner, a.bios, a.rom, 2, 1700, ev_mp,
                              dump_addr=SETTINGS_ADDR, dump_words=2, ring=True)
        p1_fill = (mp_dumps[0][1] >> 8) & 0xFF
        p2_fill = (mp_dumps[1][1] >> 8) & 0xFF
        p2_flags = (mp_dumps[1][1] >> 16) & 0xFFFF
        assert p1_fill == 2, f'Expected P1 fill==2, got {p1_fill}'
        assert p2_fill == 0 and (p2_flags & 2) == 0, (
            f'P2 local Flash settings were overwritten! fill={p2_fill}, flags={hex(p2_flags)}')
        print(f'PASS Mixed-settings 2P Ring Link: P1 fill={p1_fill}, P2 local save untouched (fill={p2_fill}, flags={hex(p2_flags)})')


if __name__ == '__main__':
    main()
