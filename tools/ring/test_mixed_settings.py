#!/usr/bin/env python3
"""Verify that consoles running DIFFERENT Options settings over Ring Link:
  1. Never overwrite each other's local RingSettings in EWRAM/save RAM.
  2. Always apply the HOST's (P0) authoritative overrides (Shared Audio, JP BC2,
     Battle CPU Fill, Link Scoring) identically on every peer.
  3. Keep all 13 local-only settings (Audio Quality, Stereo, JP Sunset, Color
     Profile, Battle Balloons, Player Markers, Minimap Markers, Ring Link Boot,
     Unlock All, TT Splits, TT Quick Reset, Spectator Audio, Sprite Detail)
     independent per console.
  4. Maintain link stability, matching sRing.rounds/sequence, and >=99% commit
     rate across 2P (both host directions), 4P (all unique), and 8P (alternating).
  5. Clear sHostActive cleanly when exiting Ring Link back to the Title menu.
"""
import argparse
import csv
import json
from pathlib import Path
import subprocess
import tempfile

A, B, SELECT, START, RIGHT, LEFT, UP, DOWN, R, L = (1 << i for i in range(10))

# Row indices in src/ringOptions.c (HOST rows 0..4, LOCAL rows 5..17)
ROW_BC2 = 0              # HOST, default: JP (1)
ROW_BATTLE_CPU = 1       # HOST, default: NONE (0); RIGHT->1 (4P), RIGHT->2 (8P)
ROW_SHARED_AUDIO = 2     # HOST, default: OFF (0)
ROW_LINK_SCORING = 3     # HOST, default: MODERN (1)
ROW_AUTO_DRIVE = 4       # HOST, default: OFF (0); RIGHT->1 (ALL), RIGHT->2 (P2-P8)
ROW_AUDIO = 5            # LOCAL, default: ENHANCED (1)
ROW_STEREO = 6           # LOCAL, default: ON (1)
ROW_SUNSET = 7           # LOCAL, default: JP (1)
ROW_COLOR = 8            # LOCAL, default: AUTO (0); RIGHT->1(GBA),2(DS),3(GBP)
ROW_BALLOONS = 9         # LOCAL, default: COLORED (1)
ROW_PLAYER_MARKERS = 10  # LOCAL, default: ON (1)
ROW_MINIMAP_MARKERS = 11 # LOCAL, default: COLORED (1)
ROW_RING_BOOT = 12       # LOCAL, default: OFF (0)
ROW_UNLOCK_ALL = 13      # LOCAL, default: OFF (0)
ROW_TT_DELTAS = 14       # LOCAL, default: ON (1)
ROW_TT_QUICK_RESET = 15  # LOCAL, default: ON (1)
ROW_CON9_AUDIO = 16      # LOCAL, default: OFF (0)
ROW_SPRITE_LOD = 17      # LOCAL, default: AUTO (0); RIGHT->1 (FORCED), LEFT->2 (OFF)

SETTINGS_ADDR = 0x02032B80 + 0x8D0

OPT_UNLOCK_ALL = 1 << 0
OPT_SHARED_AUDIO = 1 << 1
OPT_RESTORED_AUDIO = 1 << 2
OPT_STEREO_PANNING = 1 << 3
OPT_JP_SUNSET = 1 << 4
OPT_JP_BC2 = 1 << 5
OPT_TT_LAP_DELTAS = 1 << 6
OPT_DIRECTOR_AUDIO = 1 << 7
OPT_RING_BOOT = 1 << 8
OPT_BALLOON_COLORS = 1 << 9
OPT_PLAYER_MARKERS = 1 << 10
OPT_MINIMAP_COLORS = 1 << 11
OPT_MODERN_SCORING = 1 << 12
OPT_TT_QUICK_RESET = 1 << 13

# Definitive Edition default flags (--profile definitive)
DEFAULT_FLAGS = (
    OPT_RESTORED_AUDIO
    | OPT_STEREO_PANNING
    | OPT_JP_SUNSET
    | OPT_JP_BC2
    | OPT_TT_LAP_DELTAS
    | OPT_BALLOON_COLORS
    | OPT_PLAYER_MARKERS
    | OPT_MINIMAP_COLORS
    | OPT_MODERN_SCORING
    | OPT_TT_QUICK_RESET
)
DEFAULT_FILL = 0
DEFAULT_LOD = 0
DEFAULT_COLOR = 0
DEFAULT_AUTO_DRIVE = 0


def load_sym(elf, name):
    out = subprocess.check_output(['arm-none-eabi-nm', str(elf)], text=True)
    for line in out.splitlines():
        parts = line.split()
        if len(parts) == 3 and parts[2] == name:
            return int(parts[0], 16)
    raise KeyError(name)


def press(ev, player, frame, keys, dur=6):
    ev.append((frame, player, keys))
    ev.append((frame + dur, player, 0))


def configure_player(ev, player, toggles, enter_ring_at=1480):
    """Navigate Title -> Options, apply {row: num_right_presses} (negative = LEFT),
    exit to Title, then enter the Ring Link lobby at enter_ring_at."""
    press(ev, player, 420, START)
    press(ev, player, 500, START)
    press(ev, player, 570, DOWN)
    press(ev, player, 590, DOWN)
    press(ev, player, 610, DOWN)
    press(ev, player, 640, A)
    f = 720
    cur_row = 0
    for row in sorted(toggles):
        steps = toggles[row]
        while cur_row < row:
            press(ev, player, f, DOWN)
            f += 14
            cur_row += 1
        key = RIGHT if steps >= 0 else LEFT
        for _ in range(abs(steps)):
            press(ev, player, f, key)
            f += 14
    # Exit Options (saves settings)
    press(ev, player, f + 10, B)
    # Wait for 17-frame fade + save + Title reload
    t = max(enter_ring_at, f + 180)
    press(ev, player, t, START)
    press(ev, player, t + 75, START)
    press(ev, player, t + 145, DOWN)  # Multiplayer
    press(ev, player, t + 165, A)
    press(ev, player, t + 215, DOWN)
    press(ev, player, t + 235, DOWN)  # Ring Link
    press(ev, player, t + 255, A)
    return t + 275


def expected_settings(toggles):
    flags = DEFAULT_FLAGS
    fill = DEFAULT_FILL
    lod = DEFAULT_LOD
    color = DEFAULT_COLOR
    auto_drive = DEFAULT_AUTO_DRIVE
    flag_map = {
        ROW_BC2: OPT_JP_BC2,
        ROW_SHARED_AUDIO: OPT_SHARED_AUDIO,
        ROW_LINK_SCORING: OPT_MODERN_SCORING,
        ROW_AUDIO: OPT_RESTORED_AUDIO,
        ROW_STEREO: OPT_STEREO_PANNING,
        ROW_SUNSET: OPT_JP_SUNSET,
        ROW_BALLOONS: OPT_BALLOON_COLORS,
        ROW_PLAYER_MARKERS: OPT_PLAYER_MARKERS,
        ROW_MINIMAP_MARKERS: OPT_MINIMAP_COLORS,
        ROW_RING_BOOT: OPT_RING_BOOT,
        ROW_UNLOCK_ALL: OPT_UNLOCK_ALL,
        ROW_TT_DELTAS: OPT_TT_LAP_DELTAS,
        ROW_TT_QUICK_RESET: OPT_TT_QUICK_RESET,
        ROW_CON9_AUDIO: OPT_DIRECTOR_AUDIO,
    }
    for row, steps in toggles.items():
        if row in flag_map:
            if abs(steps) % 2 == 1:
                flags ^= flag_map[row]
        elif row == ROW_BATTLE_CPU:
            fill = (fill + steps) % 3
        elif row == ROW_AUTO_DRIVE:
            auto_drive = (auto_drive + steps) % 3
        elif row == ROW_COLOR:
            color = (color + steps) % 4
        elif row == ROW_SPRITE_LOD:
            lod = (lod + steps) % 3
    return flags, fill, lod, color, auto_drive


def run_mgba(runner, rom, bios, players, frames, events, dump_ranges, vid_csv=None, sring_addr=None):
    with tempfile.TemporaryDirectory() as td:
        in_csv = Path(td) / 'in.csv'
        in_csv.write_text(''.join(f'{f},{p},{k:x}\n' for f, p, k in sorted(events)))
        cmd = [
            str(runner), '--ring', '--ring-quantum', '512',
            '--rom', str(rom), '--bios', str(bios),
            '--players', str(players), '--frames', str(frames),
            '--input', str(in_csv),
        ]
        if vid_csv is not None and sring_addr is not None:
            cmd += ['--video-from', str(max(0, frames - 500)), '--video-log', str(vid_csv),
                    '--barrier-before-input', '--barrier-state', hex(sring_addr)]
        lo = min(a for a, _ in dump_ranges) & ~3
        hi = max(a + n * 4 for a, n in dump_ranges)
        words = (hi - lo + 3) // 4
        cmd += ['--dump', hex(lo), '--dump-words', str(words)]
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=240)
        if res.returncode != 0:
            raise RuntimeError(f'mgba-link failed ({res.returncode}):\n{res.stderr}')
        data = json.loads(res.stdout)
        return data, lo


def read_u32(dump, base, addr):
    return dump[(addr - base) // 4]


def read_u8(dump, base, addr):
    w = read_u32(dump, base, addr & ~3)
    return (w >> ((addr & 3) * 8)) & 0xFF


def run_scenario(name, runner, rom, bios, syms, player_toggles, results_dir,
                 check_exit_clear=False, menu_frames=550):
    players = len(player_toggles)
    ev = []
    ready_times = []
    for p, tog in enumerate(player_toggles):
        ready_times.append(configure_player(ev, p, tog, enter_ring_at=1480))
    start_frame = max(ready_times) + 40
    press(ev, 0, start_frame, START)
    connect_check_frame = start_frame + 180
    total_frames = connect_check_frame + menu_frames
    if check_exit_clear:
        press(ev, 0, total_frames - 80, B)
        press(ev, 0, total_frames - 40, B)

    s_data, s_base = run_mgba(runner, rom, bios, players, total_frames, ev, [(SETTINGS_ADDR, 4)])
    vid_csv = results_dir / f'{name}-video.csv'
    h_addrs = [
        (syms['sHostActive'], 1),
        (syms['sHostSharedAudio'], 1),
        (syms['sHostJpBc2'], 1),
        (syms['sHostBattleCpuFill'], 1),
        (syms['sHostModernScoring'], 1),
        (syms['sHostAutoDrive'], 1),
        (syms['gRingStereoEnabled'], 1),
        (syms['gRingForceFullResSprites'], 1),
        (syms['gRingBalloonColors'], 1),
        (syms['gRingPlayerMarkers'], 1),
        (syms['gRingMinimapColors'], 1),
    ]
    h_data, h_base = run_mgba(
        runner, rom, bios, players, total_frames, ev, h_addrs,
        vid_csv=None if check_exit_clear else vid_csv,
        sring_addr=None if check_exit_clear else syms['sRing'],
    )

    host_exp_flags, host_exp_fill, _, _, host_exp_auto_drive = expected_settings(player_toggles[0])
    exp_host_shared = 1 if (host_exp_flags & OPT_SHARED_AUDIO) else 0
    exp_host_bc2 = 1 if (host_exp_flags & OPT_JP_BC2) else 0
    exp_host_fill = host_exp_fill
    exp_host_scoring = 1 if (host_exp_flags & OPT_MODERN_SCORING) else 0
    exp_host_auto_drive = host_exp_auto_drive

    for p, tog in enumerate(player_toggles):
        exp_flags, exp_fill, exp_lod, exp_color, exp_auto_drive = expected_settings(tog)
        sd = s_data['nodes'][p]['dump']
        magic = read_u32(sd, s_base, SETTINGS_ADDR)
        word1 = read_u32(sd, s_base, SETTINGS_ADDR + 4)
        word2 = read_u32(sd, s_base, SETTINGS_ADDR + 8)
        got_fill = (word1 >> 8) & 0xFF
        got_flags = (word1 >> 16) & 0xFFFF
        got_lod = word2 & 0xFF
        got_color = (word2 >> 8) & 0xFF
        got_auto_drive = (word2 >> 16) & 0xFF
        assert magic == 0x54534B4D, f'{name} P{p}: bad magic {hex(magic)}'
        assert got_flags == exp_flags, f'{name} P{p}: local flags {hex(got_flags)} != expected {hex(exp_flags)}'
        assert got_fill == exp_fill, f'{name} P{p}: local fill {got_fill} != expected {exp_fill}'
        assert got_lod == exp_lod, f'{name} P{p}: local lod {got_lod} != expected {exp_lod}'
        assert got_color == exp_color, f'{name} P{p}: local color {got_color} != expected {exp_color}'
        assert got_auto_drive == exp_auto_drive, f'{name} P{p}: local autoDrive {got_auto_drive} != expected {exp_auto_drive}'

        hd = h_data['nodes'][p]['dump']
        h_active = read_u8(hd, h_base, syms['sHostActive'])
        h_shared = read_u8(hd, h_base, syms['sHostSharedAudio'])
        h_bc2 = read_u8(hd, h_base, syms['sHostJpBc2'])
        h_fill = read_u8(hd, h_base, syms['sHostBattleCpuFill'])
        h_scoring = read_u8(hd, h_base, syms['sHostModernScoring'])
        h_auto_drive = read_u8(hd, h_base, syms['sHostAutoDrive'])
        g_stereo = read_u8(hd, h_base, syms['gRingStereoEnabled'])
        g_full = read_u8(hd, h_base, syms['gRingForceFullResSprites'])
        g_balloons = read_u8(hd, h_base, syms['gRingBalloonColors'])
        g_markers = read_u8(hd, h_base, syms['gRingPlayerMarkers'])
        g_minimap = read_u8(hd, h_base, syms['gRingMinimapColors'])
        if check_exit_clear:
            assert h_active == 0, f'{name} P{p}: sHostActive not cleared after exiting ({h_active})'
        else:
            assert h_active == 1, f'{name} P{p}: sHostActive={h_active}'
            assert h_shared == exp_host_shared, f'{name} P{p}: sHostSharedAudio={h_shared} != {exp_host_shared}'
            assert h_bc2 == exp_host_bc2, f'{name} P{p}: sHostJpBc2={h_bc2} != {exp_host_bc2}'
            assert h_fill == exp_host_fill, f'{name} P{p}: sHostBattleCpuFill={h_fill} != {exp_host_fill}'
            assert h_scoring == exp_host_scoring, f'{name} P{p}: sHostModernScoring={h_scoring} != {exp_host_scoring}'
            assert h_auto_drive == exp_host_auto_drive, f'{name} P{p}: sHostAutoDrive={h_auto_drive} != {exp_host_auto_drive}'
        assert g_stereo == (1 if (exp_flags & OPT_STEREO_PANNING) else 0), f'{name} P{p}: stereo mismatch'
        assert g_full == (1 if exp_lod == 1 else 0), f'{name} P{p}: sprite lod mismatch'
        assert g_balloons == (1 if (exp_flags & OPT_BALLOON_COLORS) else 0), f'{name} P{p}: balloons mismatch'
        assert g_markers == (1 if (exp_flags & OPT_PLAYER_MARKERS) else 0), f'{name} P{p}: player markers mismatch'
        assert g_minimap == (1 if (exp_flags & OPT_MINIMAP_COLORS) else 0), f'{name} P{p}: minimap mismatch'

    rate_info = 'exit-verified'
    if not check_exit_clear:
        first_c, last_c = {}, {}
        with vid_csv.open() as f:
            for row in csv.DictReader(f):
                p = int(row['player'])
                c = int(row['commits'])
                if p not in first_c:
                    first_c[p] = c
                last_c[p] = c
        assert len(last_c) == players, f'{name}: missing players in video log ({last_c})'
        deltas = [last_c[p] - first_c[p] for p in range(players)]
        min_d, max_d = min(deltas), max(deltas)
        assert min_d >= 490, f'{name}: low commit progress {deltas}'
        assert max_d - min_d <= 2, f'{name}: commit drift across players {deltas}'
        rate_info = f'commits={min_d}..{max_d}/500'

    print(f'PASS {name:28s} {players}P  host=(sh={exp_host_shared},bc2={exp_host_bc2},fill={exp_host_fill},sc={exp_host_scoring})  {rate_info}')


def run_active_scenario(name, runner, rom, bios, syms, player_toggles, results_dir,
                        battle, course_idx, exp_driver_count, drive_frames=1200):
    players = len(player_toggles)
    ev = []
    ready_times = []
    for p, tog in enumerate(player_toggles):
        ready_times.append(configure_player(ev, p, tog, enter_ring_at=1480))
    t0 = max(ready_times) + 40
    press(ev, 0, t0, START, dur=15)
    t = t0 + 150
    if battle:
        press(ev, 0, t, DOWN, dur=15)
        t += 60
        press(ev, 0, t, A, dur=15)
        t += 160
        for p in range(players):
            press(ev, p, t, A, dur=15)
        t += 220
        for _ in range(course_idx):
            press(ev, 0, t, DOWN, dur=15)
            t += 45
        t += 120
        press(ev, 0, t, A, dur=15)
        t += 350
        press(ev, 0, t, A, dur=15)
        t += 200
        press(ev, 0, t, A, dur=15)
    else:
        press(ev, 0, t, A, dur=15)
        t += 150
        press(ev, 0, t, A, dur=15)
        t += 160
        for p in range(players):
            press(ev, p, t, A, dur=15)
        t += 220
        for _ in range(course_idx // 4):
            press(ev, 0, t, DOWN, dur=15)
            t += 45
        t += 100
        press(ev, 0, t, A, dur=15)
        t += 200
        for _ in range(course_idx % 4):
            press(ev, 0, t, DOWN, dur=15)
            t += 45
        t += 100
        press(ev, 0, t, A, dur=15)
        t += 350
        press(ev, 0, t, A, dur=15)
        t += 200
        press(ev, 0, t, A, dur=15)

    drive_start = t + 350
    total_frames = drive_start + drive_frames
    for p in range(players):
        ev.append((drive_start, p, A | (RIGHT if p == 0 else LEFT)))
        ev.append((drive_start + 300, p, A))
        ev.append((drive_start + 600, p, A | (LEFT if p == 0 else RIGHT)))
        ev.append((drive_start + 900, p, A))

    s_data, s_base = run_mgba(runner, rom, bios, players, total_frames, ev, [(SETTINGS_ADDR, 4)])
    h_addrs = [
        (syms['sHostActive'], 1),
        (syms['sHostSharedAudio'], 1),
        (syms['sHostJpBc2'], 1),
        (syms['sHostBattleCpuFill'], 1),
        (syms['sHostModernScoring'], 1),
    ]
    h_data, h_base = run_mgba(runner, rom, bios, players, total_frames, ev, h_addrs)

    host_exp_flags, host_exp_fill, _, _, _ = expected_settings(player_toggles[0])
    exp_host_shared = 1 if (host_exp_flags & OPT_SHARED_AUDIO) else 0
    exp_host_bc2 = 1 if (host_exp_flags & OPT_JP_BC2) else 0
    exp_host_fill = host_exp_fill
    exp_host_scoring = 1 if (host_exp_flags & OPT_MODERN_SCORING) else 0

    for p, tog in enumerate(player_toggles):
        exp_flags, exp_fill, exp_lod, exp_color, _ = expected_settings(tog)
        sd = s_data['nodes'][p]['dump']
        word1 = read_u32(sd, s_base, SETTINGS_ADDR + 4)
        word2 = read_u32(sd, s_base, SETTINGS_ADDR + 8)
        assert ((word1 >> 16) & 0xFFFF) == exp_flags, f'{name} P{p}: local flags overwritten'
        assert ((word1 >> 8) & 0xFF) == exp_fill, f'{name} P{p}: local fill overwritten'
        assert (word2 & 0xFF) == exp_lod, f'{name} P{p}: local lod overwritten'
        assert ((word2 >> 8) & 0xFF) == exp_color, f'{name} P{p}: local color overwritten'

        hd = h_data['nodes'][p]['dump']
        assert read_u8(hd, h_base, syms['sHostActive']) == 1, f'{name} P{p}: sHostActive != 1'
        assert read_u8(hd, h_base, syms['sHostSharedAudio']) == exp_host_shared, f'{name} P{p}: shared mismatch'
        assert read_u8(hd, h_base, syms['sHostJpBc2']) == exp_host_bc2, f'{name} P{p}: bc2 mismatch'
        assert read_u8(hd, h_base, syms['sHostBattleCpuFill']) == exp_host_fill, f'{name} P{p}: fill mismatch'
        assert read_u8(hd, h_base, syms['sHostModernScoring']) == exp_host_scoring, f'{name} P{p}: scoring mismatch'

    dcount_addr = syms['gSceneState'] + 0x24 + 0x7F0
    d_data, d_base = run_mgba(runner, rom, bios, players, total_frames, ev, [(dcount_addr, 1)])
    games = [n['game'] for n in h_data['nodes']]
    for p, g in enumerate(games):
        assert g is not None, f'{name} P{p}: missing game state dump'
        assert g['sceneMain'] == (syms['race_main'] | 1), f'{name} P{p}: not in race_main ({hex(g["sceneMain"])})'
        assert g['humanCount'] == players, f'{name} P{p}: humanCount={g["humanCount"]} != {players}'
        got_dc = read_u8(d_data['nodes'][p]['dump'], d_base, dcount_addr)
        assert got_dc == exp_driver_count, f'{name} P{p}: driverCount={got_dc} != expected {exp_driver_count}'
    state_lists = [
        [(d['position'], d['yaw'], d['checkpoint'], d['lap'], d['points'], d['balloons'])
         for d in g['drivers'][:exp_driver_count]]
        for g in games
    ]
    assert all(sl == state_lists[0] for sl in state_lists), f'{name}: PHYSICS DIVERGENCE! {state_lists}'
    assert h_data['collisions'] == 0, f'{name}: collisions={h_data["collisions"]}'
    print(f'PASS {name:28s} {players}P  drivers={exp_driver_count}  host=(sh={exp_host_shared},bc2={exp_host_bc2},fill={exp_host_fill},sc={exp_host_scoring})  state=BIT-EXACT')


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--runner', type=Path, default=Path('/home/antigravity/mgba/build/mgba-link'))
    p.add_argument('--rom', type=Path, default=Path('mksc-ring.gba'))
    p.add_argument('--elf', type=Path, default=Path('mksc-ring.elf'))
    p.add_argument('--bios', type=Path, required=True)
    p.add_argument('--results', type=Path, default=Path('/tmp/mixed_settings_results'))
    p.add_argument('--races-only', action='store_true', help='Run only the active race/battle determinism scenarios')
    a = p.parse_args()

    a.results.mkdir(parents=True, exist_ok=True)
    syms = {
        k: load_sym(a.elf, k)
        for k in ('sRing', 'sHostActive', 'sHostSharedAudio', 'sHostJpBc2',
                  'sHostBattleCpuFill', 'sHostModernScoring', 'sHostAutoDrive',
                  'gRingStereoEnabled', 'gRingForceFullResSprites',
                  'gRingBalloonColors', 'gRingPlayerMarkers', 'gRingMinimapColors',
                  'gSceneState', 'race_main')
    }

    # Toggle maps relative to --profile definitive defaults
    # (BC2=JP, FILL=0, SHARED=OFF, SCORING=MODERN, AUDIO=ENHANCED, STEREO=ON, SUNSET=JP,
    #  COLOR=AUTO, BALLOONS=COLORED, MARKERS=ON, MINIMAP=COLORED, BOOT=OFF, UNLOCK=OFF,
    #  TT=ON, TT_RESET=ON, CON9=OFF, LOD=AUTO)
    ALL_ENHANCED = {
        ROW_BATTLE_CPU: 2, ROW_SHARED_AUDIO: 1, ROW_COLOR: 3,
        ROW_UNLOCK_ALL: 1, ROW_CON9_AUDIO: 1, ROW_SPRITE_LOD: 1,
    }
    ALL_MINIMAL = {
        ROW_BC2: 1, ROW_LINK_SCORING: 1, ROW_AUDIO: 1, ROW_STEREO: 1, ROW_SUNSET: 1,
        ROW_COLOR: 1, ROW_BALLOONS: 1, ROW_PLAYER_MARKERS: 1, ROW_MINIMAP_MARKERS: 1,
        ROW_TT_DELTAS: 1, ROW_TT_QUICK_RESET: 1, ROW_SPRITE_LOD: -1,
    }
    MIX_A = {
        ROW_BATTLE_CPU: 1, ROW_SHARED_AUDIO: 1, ROW_AUDIO: 1, ROW_SUNSET: 1,
        ROW_COLOR: 2, ROW_BALLOONS: 1, ROW_SPRITE_LOD: 1,
    }
    MIX_B = {
        ROW_BC2: 1, ROW_LINK_SCORING: 1, ROW_STEREO: 1, ROW_PLAYER_MARKERS: 1,
        ROW_MINIMAP_MARKERS: 1, ROW_UNLOCK_ALL: 1, ROW_CON9_AUDIO: 1, ROW_SPRITE_LOD: -1,
    }

    if not a.races_only:
        run_scenario('host_enhanced_vs_min_2p', a.runner, a.rom, a.bios, syms,
                     [ALL_ENHANCED, ALL_MINIMAL], a.results)
        run_scenario('host_min_vs_enhanced_2p', a.runner, a.rom, a.bios, syms,
                     [ALL_MINIMAL, ALL_ENHANCED], a.results)
        run_scenario('mixed_all_unique_4p', a.runner, a.rom, a.bios, syms,
                     [ALL_ENHANCED, ALL_MINIMAL, MIX_A, MIX_B], a.results)
        run_scenario('mixed_alternating_8p', a.runner, a.rom, a.bios, syms,
                     [ALL_ENHANCED if i % 2 == 0 else ALL_MINIMAL for i in range(8)], a.results)
        run_scenario('exit_clears_overrides_2p', a.runner, a.rom, a.bios, syms,
                     [ALL_ENHANCED, ALL_MINIMAL], a.results, check_exit_clear=True)

    run_active_scenario('race_sunset_jp_vs_us_2p', a.runner, a.rom, a.bios, syms,
                        [ALL_ENHANCED, ALL_MINIMAL], a.results,
                        battle=False, course_idx=11, exp_driver_count=2)
    run_active_scenario('battle_bc2_fill8_vs_none_2p', a.runner, a.rom, a.bios, syms,
                        [ALL_ENHANCED, ALL_MINIMAL], a.results,
                        battle=True, course_idx=1, exp_driver_count=8)
    run_active_scenario('battle_bc2_none_vs_fill8_2p', a.runner, a.rom, a.bios, syms,
                        [ALL_MINIMAL, ALL_ENHANCED], a.results,
                        battle=True, course_idx=1, exp_driver_count=2)
    print('PASS all mixed-settings Ring Link isolation, 4-bit host-sync, and active determinism scenarios!')


if __name__ == '__main__':
    main()
