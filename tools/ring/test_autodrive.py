#!/usr/bin/env python3
"""End-to-end validation for in-ROM Auto-Drive (OFF / ALL / P2-P8) across:
  1. 1P Grand Prix (AUTO-DRIVE: ALL) — drives hands-free past multiple checkpoints with zero --autodrive-frame
  2. 1P Battle Mode (AUTO-DRIVE: ALL) — moves and drives hands-free in Battle Arena
  3. 1P Mirror Mode (AUTO-DRIVE: ALL) — steers properly with mirrored coordinate key pre-swap
  4. Physical-button override — holding physical B/LEFT overrides Auto-Drive immediately
  5. 4P Ring Link (AUTO-DRIVE: ALL & P2-P8) — ALL drives all 4 consoles; P2-P8 leaves P1 manual while P2-P4 drive!
"""
import argparse
import json
from pathlib import Path
import struct
import subprocess
import tempfile

A, B, SELECT, START, RIGHT, LEFT, UP, DOWN, R, L = (1 << i for i in range(10))

ROW_AUTO_DRIVE = 4
ROW_UNLOCK_ALL = 13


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


def run_emu(runner, bios, rom, players, frames, events, dump_addr=None, dump_words=1,
            save_file=None, ring=False):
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
        if save_file is not None:
            cmd += ['--save-file', str(save_file)]
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=180)
        if res.returncode != 0:
            raise RuntimeError(f'mgba-link failed ({res.returncode}): {res.stderr}\n{res.stdout}')
        data = json.loads(res.stdout)
        return data


def save_settings_to_flash(runner, bios, rom, sav_path: Path, auto_drive_clicks: int, unlock_all: bool = False):
    """Set AUTO-DRIVE (and optionally UNLOCK ALL) via Options menu and persist to Flash64 .sav."""
    ev = []
    press(ev, 0, 420, START)
    press(ev, 0, 500, START)
    press(ev, 0, 570, DOWN)
    press(ev, 0, 590, DOWN)
    press(ev, 0, 610, DOWN)
    press(ev, 0, 640, A)
    f = 730
    cur = 0
    for _ in range(ROW_AUTO_DRIVE - cur):
        press(ev, 0, f, DOWN)
        f += 14
    cur = ROW_AUTO_DRIVE
    for _ in range(auto_drive_clicks):
        press(ev, 0, f, RIGHT)
        f += 16
    if unlock_all:
        for _ in range(ROW_UNLOCK_ALL - cur):
            press(ev, 0, f, DOWN)
            f += 14
        cur = ROW_UNLOCK_ALL
        press(ev, 0, f, RIGHT)
        f += 16
    press(ev, 0, f + 16, B)
    run_emu(runner, bios, rom, 1, f + 140, ev, save_file=sav_path)


def read_driver_progress(runner, bios, rom, players, frames, events, save_file=None, ring=False):
    """Dump gSceneState.raceState.drivers[0..players-1] and read each driver's checkpoint + posX/posY."""
    # First read RaceState driver pointers at 0x03002E20 + 0x818 (8 words) and localPlayerId
    # Easier: mgba-link reports player positions/checkpoints or we dump drivers array directly.
    # Let's dump gSceneState + 0x7FC..0x840 (driverCount, drivers[0..7], playerDriver) AND
    # read Driver structs from the RaceState heap? Actually mgba-link outputs per-node race stats in JSON!
    return run_emu(runner, bios, rom, players, frames, events,
                   dump_addr=0x03002E20 + 0x814, dump_words=12,
                   save_file=save_file, ring=ring)


def load_elf_symbol(elf_path: Path, name: str) -> int:
    out = subprocess.check_output(['arm-none-eabi-nm', str(elf_path)], text=True)
    for line in out.splitlines():
        parts = line.split()
        if len(parts) >= 3 and parts[2] == name:
            return int(parts[0], 16)
    raise KeyError(f'Symbol {name} not found in {elf_path}')


def main():
    root = Path(__file__).resolve().parents[2]
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--runner', type=Path, default=Path('/home/antigravity/mgba/build/mgba-link'))
    p.add_argument('--bios', type=Path, required=True)
    p.add_argument('--rom', type=Path, default=root / 'mksc-ring.gba')
    p.add_argument('--sym', type=Path, default=root / 'mksc-ring.sym')
    p.add_argument('--elf', type=Path, default=root / 'mksc-ring.elf')
    a = p.parse_args()

    syms = load_symbols(a.sym)
    assert 'ringAutoDrive_sampleKeys' in syms, 'ringAutoDrive_sampleKeys missing'
    s_auto_addr = load_elf_symbol(a.elf, 'sAutoDrive')

    with tempfile.TemporaryDirectory() as td:
        td_path = Path(td)

        # Prepare Flash64 saves for AUTO-DRIVE=ALL (+ Unlock All for Mirror) and AUTO-DRIVE=P2-P8.
        sav_all = td_path / 'ad_all.sav'
        save_settings_to_flash(a.runner, a.bios, a.rom, sav_all, auto_drive_clicks=1, unlock_all=True)

        sav_peers = td_path / 'ad_peers.sav'
        save_settings_to_flash(a.runner, a.bios, a.rom, sav_peers, auto_drive_clicks=2, unlock_all=False)

        # 1. 1P Grand Prix (AUTO-DRIVE: ALL): enter 50cc Mario Mushroom Cup, zero race inputs!
        ev_gp = []
        press(ev_gp, 0, 420, START, 8)
        press(ev_gp, 0, 540, START, 8)
        press(ev_gp, 0, 660, A, 8)      # Single Player
        press(ev_gp, 0, 920, A, 8)      # Mario GP
        press(ev_gp, 0, 1170, A, 8)     # 50cc
        press(ev_gp, 0, 1300, A, 8)     # Mario
        press(ev_gp, 0, 1420, A, 8)     # OK
        press(ev_gp, 0, 1680, A, 8)     # Mushroom Cup
        press(ev_gp, 0, 1800, A, 8)     # OK
        press(ev_gp, 0, 1920, A, 8)     # OK? -> race starts around ~2600
        d_gp = run_emu(a.runner, a.bios, a.rom, 1, 3400, ev_gp,
                       dump_addr=s_auto_addr, dump_words=8, save_file=sav_all)
        w = d_gp['nodes'][0]['dump']
        last_cp = (w[1] >> 24) & 0xFF
        step_cnt = w[3]
        assert step_cnt > 500, f'1P GP Auto-Drive did not run! step={step_cnt}'
        assert last_cp >= 5, f'1P GP Auto-Drive failed to advance checkpoints! last_cp={last_cp} step={step_cnt}'
        print(f'PASS 1P GP Auto-Drive (ALL): step={step_cnt}, lastCheckpoint={last_cp}')

        # 2. Physical-button override: hold B_BUTTON (brake) during race -> Auto-Drive yields immediately!
        ev_ovr = list(ev_gp)
        ev_ovr.append((2200, 0, B))
        ev_ovr.append((3400, 0, 0))
        d_ovr = run_emu(a.runner, a.bios, a.rom, 1, 3400, ev_ovr,
                        dump_addr=s_auto_addr, dump_words=8, save_file=sav_all)
        w_ovr = d_ovr['nodes'][0]['dump']
        assert w_ovr[3] == 0, f'Physical button did NOT override Auto-Drive! step={w_ovr[3]}'
        print(f'PASS Physical-button override: holding B yielded Auto-Drive (step={w_ovr[3]})')

        # 3. 1P Mirror Mode (AUTO-DRIVE: ALL): 150cc -> Mirror -> Mario -> Mushroom Cup
        ev_mir = []
        press(ev_mir, 0, 420, START, 8)
        press(ev_mir, 0, 540, START, 8)
        press(ev_mir, 0, 660, A, 8)      # Single Player
        press(ev_mir, 0, 920, A, 8)      # Mario GP
        press(ev_mir, 0, 1040, DOWN, 8)  # 100cc
        press(ev_mir, 0, 1080, DOWN, 8)  # 150cc
        press(ev_mir, 0, 1120, DOWN, 8)  # Mirror
        press(ev_mir, 0, 1170, A, 8)     # Select Mirror
        press(ev_mir, 0, 1300, A, 8)     # Mario
        press(ev_mir, 0, 1420, A, 8)     # OK
        press(ev_mir, 0, 1680, A, 8)     # Mushroom Cup
        press(ev_mir, 0, 1800, A, 8)     # OK
        press(ev_mir, 0, 1920, A, 8)     # OK? -> Mirror race!
        d_mir = run_emu(a.runner, a.bios, a.rom, 1, 3400, ev_mir,
                        dump_addr=s_auto_addr, dump_words=8, save_file=sav_all)
        wm = d_mir['nodes'][0]['dump']
        mir_cp = (wm[1] >> 24) & 0xFF
        mir_step = wm[3]
        assert mir_step > 500 and mir_cp >= 5, f'Mirror Auto-Drive failed! step={mir_step} cp={mir_cp}'
        print(f'PASS 1P Mirror Mode Auto-Drive (ALL): step={mir_step}, lastCheckpoint={mir_cp}')

        # 4. 1P Battle Mode (AUTO-DRIVE: ALL): Single Player -> Battle (row 3)
        ev_bat = []
        press(ev_bat, 0, 420, START, 8)
        press(ev_bat, 0, 540, START, 8)
        press(ev_bat, 0, 660, A, 8)      # Single Player
        press(ev_bat, 0, 900, DOWN, 6)   # Time Trial
        press(ev_bat, 0, 930, DOWN, 6)   # Quick Run
        press(ev_bat, 0, 960, DOWN, 6)   # Battle
        press(ev_bat, 0, 1000, A, 8)     # Select Battle
        press(ev_bat, 0, 1200, A, 8)     # Mario
        press(ev_bat, 0, 1320, A, 8)     # OK
        press(ev_bat, 0, 1600, A, 8)     # Battle Course 1
        press(ev_bat, 0, 1740, A, 8)     # OK
        press(ev_bat, 0, 1880, A, 8)     # OK?
        d_bat = run_emu(a.runner, a.bios, a.rom, 1, 3200, ev_bat,
                        dump_addr=s_auto_addr, dump_words=8, save_file=sav_all)
        wb = d_bat['nodes'][0]['dump']
        assert wb[3] > 300, f'1P Battle Auto-Drive did not run! step={wb[3]}'
        print(f'PASS 1P Battle Mode Auto-Drive (ALL): step={wb[3]}')

        # 5. 4P Ring Link (AUTO-DRIVE: P2-P8): P1 stays manual (step==0), P2-P4 drive automatically!
        # Use proven Ring Link VS navigation from inputs/ring-vs.csv:
        ev_4p = []
        for pid in range(4):
            press(ev_4p, pid, 700, START, 15)   # Title -> Menu
            press(ev_4p, pid, 820, DOWN, 15)    # Multi-Player
            press(ev_4p, pid, 900, A, 15)
            press(ev_4p, pid, 1000, DOWN, 15)   # Single-Pak
            press(ev_4p, pid, 1080, DOWN, 15)   # Ring Link
            press(ev_4p, pid, 1160, A, 15)      # Enter Ring Link lobby
        press(ev_4p, 0, 1500, START, 15)        # Host START leaves lobby -> Mode Select
        press(ev_4p, 0, 1650, A, 15)            # Mode: VS
        press(ev_4p, 0, 1800, A, 15)            # Class: 50cc
        for pid in range(4):
            press(ev_4p, pid, 2000, A, 15)      # Each player confirms default distinct char
        press(ev_4p, 0, 2200, A, 15)            # OK char select
        press(ev_4p, 0, 2500, A, 15)            # Mushroom Cup
        press(ev_4p, 0, 3000, A, 15)            # Peach Circuit
        press(ev_4p, 0, 3200, A, 15)            # OK -> race starts around ~3700!

        d_4p = run_emu(a.runner, a.bios, a.rom, 4, 4900, ev_4p,
                       dump_addr=s_auto_addr, dump_words=8, save_file=sav_peers, ring=True)
        steps = [d_4p['nodes'][i]['dump'][3] for i in range(4)]
        cps = [(d_4p['nodes'][i]['dump'][1] >> 24) & 0xFF for i in range(4)]
        assert steps[0] == 0, f'P1 should remain manual in P2-P8 mode, got step={steps[0]}'
        for pid in range(1, 4):
            assert steps[pid] > 400 and cps[pid] >= 2, f'P{pid+1} did not auto-drive in P2-P8 mode! steps={steps} cps={cps}'
        print(f'PASS 4P Ring Link Auto-Drive (P2-P8 synced from Host): steps={steps}, cps={cps}')

        # 6. 4P Ring Link (AUTO-DRIVE: ALL): all 4 consoles drive automatically!
        d_4p_all = run_emu(a.runner, a.bios, a.rom, 4, 4900, ev_4p,
                           dump_addr=s_auto_addr, dump_words=8, save_file=sav_all, ring=True)
        steps_all = [d_4p_all['nodes'][i]['dump'][3] for i in range(4)]
        cps_all = [(d_4p_all['nodes'][i]['dump'][1] >> 24) & 0xFF for i in range(4)]
        for pid in range(4):
            assert steps_all[pid] > 400 and cps_all[pid] >= 2, f'P{pid+1} did not auto-drive in ALL mode! steps={steps_all} cps={cps_all}'
        print(f'PASS 4P Ring Link Auto-Drive (ALL synced from Host): steps={steps_all}, cps={cps_all}')


if __name__ == '__main__':
    main()
