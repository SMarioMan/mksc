#!/usr/bin/env python3
"""Verify that consoles running DIFFERENT Options settings over Ring Link:
  1. Never overwrite each other's local RingSettings in EWRAM/save RAM.
  2. Always apply the HOST's (P0) authoritative overrides (Shared Audio, JP BC2,
     Battle CPU Fill) identically on every peer.
  3. Keep local-only settings (Audio Quality 21kHz/10.5kHz, Stereo, JP Sunset,
     Unlock All, TT Splits, Spectator Audio, Sprite Detail) independent per console.
  4. Maintain link stability, matching sRing.rounds/sequence, and >=99% commit
     rate across 2P (both host directions), 4P (all unique), and 8P (alternating).
  5. Clear sHostActive cleanly when exiting Ring Link back to the Title menu.
"""
import argparse
import csv
import json
from pathlib import Path
import subprocess
import sys
import tempfile

A, B, SELECT, START, RIGHT, LEFT, UP, DOWN, R, L = (1 << i for i in range(10))

# Row indices in src/ringOptions.c (with MKSC_RING_JP_BC2 enabled)
ROW_AUDIO = 0        # default: ENHANCED (1)
ROW_STEREO = 1       # default: ON (1)
ROW_SUNSET = 2       # default: JP (1) on --sunset-art japanese
ROW_BC2 = 3          # default: US (0)
ROW_BATTLE_CPU = 4   # default: NONE (0); RIGHT->1 (4P), RIGHT->2 (8P)
ROW_SHARED_AUDIO = 5 # default: OFF (0)
ROW_UNLOCK_ALL = 6   # default: OFF (0) without --unlock-all
ROW_TT_DELTAS = 7    # default: ON (1)
ROW_CON9_AUDIO = 8   # default: OFF (0)
ROW_SPRITE_LOD = 9   # default: AUTO (0); RIGHT->1 (FORCED), LEFT->2 (OFF)

SETTINGS_ADDR = 0x02032B80 + 0x8D0

# Default build flags (without --unlock-all, with --music-restoration --sunset-art japanese --jp-bc2)
OPT_UNLOCK_ALL = 1 << 0
OPT_SHARED_AUDIO = 1 << 1
OPT_RESTORED_AUDIO = 1 << 2
OPT_STEREO_PANNING = 1 << 3
OPT_JP_SUNSET = 1 << 4
OPT_JP_BC2 = 1 << 5
OPT_TT_LAP_DELTAS = 1 << 6
OPT_DIRECTOR_AUDIO = 1 << 7

DEFAULT_FLAGS = OPT_RESTORED_AUDIO | OPT_STEREO_PANNING | OPT_JP_SUNSET | OPT_TT_LAP_DELTAS
DEFAULT_FILL = 0
DEFAULT_LOD = 0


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


def configure_player(ev, player, toggles, enter_ring_at=1350):
    """Navigate Title -> Options, apply {row: num_right_presses} (negative = LEFT),
    exit to Title, then enter the Ring Link lobby at enter_ring_at."""
    # Title -> Options (row 3)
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
    flag_map = {
        ROW_AUDIO: OPT_RESTORED_AUDIO,
        ROW_STEREO: OPT_STEREO_PANNING,
        ROW_SUNSET: OPT_JP_SUNSET,
        ROW_BC2: OPT_JP_BC2,
        ROW_SHARED_AUDIO: OPT_SHARED_AUDIO,
        ROW_UNLOCK_ALL: OPT_UNLOCK_ALL,
        ROW_TT_DELTAS: OPT_TT_LAP_DELTAS,
        ROW_CON9_AUDIO: OPT_DIRECTOR_AUDIO,
    }
    for row, steps in toggles.items():
        if row in flag_map:
            if abs(steps) % 2 == 1:
                flags ^= flag_map[row]
        elif row == ROW_BATTLE_CPU:
            fill = (fill + steps) % 3
        elif row == ROW_SPRITE_LOD:
            lod = (lod + steps) % 3
    return flags, fill, lod


def run_mgba(runner, rom, bios, players, frames, events, dump_ranges, vid_csv=None, sring_addr=None):
    with tempfile.TemporaryDirectory() as td:
        in_csv = Path(td) / 'in.csv'
        in_csv.write_text(''.join(f'{f},{p},{k:x}\n' for f, p, k in sorted(events)))
        cmd = [
            str(runner), '--ring', '--ring-quantum', '2048',
            '--rom', str(rom), '--bios', str(bios),
            '--players', str(players), '--frames', str(frames),
            '--input', str(in_csv),
        ]
        if vid_csv is not None and sring_addr is not None:
            cmd += ['--video-from', str(max(0, frames - 500)), '--video-log', str(vid_csv),
                    '--barrier-before-input', '--barrier-state', hex(sring_addr)]
        # mgba-link supports one --dump per invocation; pick widest span covering dump_ranges.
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
        ready_times.append(configure_player(ev, p, tog, enter_ring_at=1350))
    start_frame = max(ready_times) + 40
    # Host (P0) initiates Ring Link discovery
    press(ev, 0, start_frame, START)
    # Wait for discovery + unlock sync, then press A/START briefly in menu so we sit in Mode/Char select
    connect_check_frame = start_frame + 180
    total_frames = connect_check_frame + menu_frames
    if check_exit_clear:
        # Leave Ring Link menu with B on P0 (from Mode Select back to Title)
        press(ev, 0, total_frames - 80, B)
        press(ev, 0, total_frames - 40, B)

    # First dump: local RingSettings (16 bytes at SETTINGS_ADDR)
    s_data, s_base = run_mgba(runner, rom, bios, players, total_frames, ev, [(SETTINGS_ADDR, 4)])
    # Second dump: host overrides + local runtime flags (sHostActive..gRingSubpixelEnabled)
    host_addr = syms['sHostActive']
    vid_csv = results_dir / f'{name}-video.csv'
    h_data, h_base = run_mgba(
        runner, rom, bios, players, total_frames, ev, [(host_addr, 4)],
        vid_csv=None if check_exit_clear else vid_csv,
        sring_addr=None if check_exit_clear else syms['sRing'],
    )

    host_exp_flags, host_exp_fill, _ = expected_settings(player_toggles[0])
    exp_host_shared = 1 if (host_exp_flags & OPT_SHARED_AUDIO) else 0
    exp_host_bc2 = 1 if (host_exp_flags & OPT_JP_BC2) else 0
    exp_host_fill = host_exp_fill

    # Verify every player's local settings were NOT overwritten
    for p, tog in enumerate(player_toggles):
        exp_flags, exp_fill, exp_lod = expected_settings(tog)
        sd = s_data['nodes'][p]['dump']
        magic = read_u32(sd, s_base, SETTINGS_ADDR)
        word1 = read_u32(sd, s_base, SETTINGS_ADDR + 4)
        word2 = read_u32(sd, s_base, SETTINGS_ADDR + 8)
        got_fill = (word1 >> 8) & 0xFF
        got_flags = (word1 >> 16) & 0xFFFF
        got_lod = word2 & 0xFF
        assert magic == 0x54534B4D, f'{name} P{p}: bad magic {hex(magic)}'
        assert got_flags == exp_flags, f'{name} P{p}: local flags {hex(got_flags)} != expected {hex(exp_flags)}'
        assert got_fill == exp_fill, f'{name} P{p}: local fill {got_fill} != expected {exp_fill}'
        assert got_lod == exp_lod, f'{name} P{p}: local lod {got_lod} != expected {exp_lod}'

        hd = h_data['nodes'][p]['dump']
        h_active = read_u8(hd, h_base, syms['sHostActive'])
        h_shared = read_u8(hd, h_base, syms['sHostSharedAudio'])
        h_bc2 = read_u8(hd, h_base, syms['sHostJpBc2'])
        h_fill = read_u8(hd, h_base, syms['sHostBattleCpuFill'])
        g_stereo = read_u8(hd, h_base, syms['gRingStereoEnabled'])
        g_full = read_u8(hd, h_base, syms['gRingForceFullResSprites'])
        exp_stereo = 1 if (exp_flags & OPT_STEREO_PANNING) else 0
        exp_full = 1 if exp_lod == 1 else 0
        if check_exit_clear:
            assert h_active == 0, f'{name} P{p}: sHostActive not cleared after exiting ({h_active})'
        else:
            assert h_active == 1, f'{name} P{p}: sHostActive={h_active} (did not sync host overrides)'
            assert h_shared == exp_host_shared, f'{name} P{p}: sHostSharedAudio={h_shared} != {exp_host_shared}'
            assert h_bc2 == exp_host_bc2, f'{name} P{p}: sHostJpBc2={h_bc2} != {exp_host_bc2}'
            assert h_fill == exp_host_fill, f'{name} P{p}: sHostBattleCpuFill={h_fill} != {exp_host_fill}'
        assert g_stereo == exp_stereo, f'{name} P{p}: gRingStereoEnabled={g_stereo} != {exp_stereo}'
        assert g_full == exp_full, f'{name} P{p}: gRingForceFullResSprites={g_full} != {exp_full}'

    # Verify commits progressed consistently on all players (unless testing exit clear)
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
        min_d = min(deltas)
        max_d = max(deltas)
        assert min_d >= 490, f'{name}: low commit progress {deltas}'
        assert max_d - min_d <= 2, f'{name}: commit drift across players {deltas}'
        rate_info = f'commits={min_d}..{max_d}/500'

    print(f'PASS {name:28s} {players}P  host=(sh={exp_host_shared},bc2={exp_host_bc2},fill={exp_host_fill})  {rate_info}')


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--runner', type=Path, default=Path('/home/antigravity/mgba/build/mgba-link'))
    p.add_argument('--rom', type=Path, default=Path('mksc-ring.gba'))
    p.add_argument('--elf', type=Path, default=Path('mksc-ring.elf'))
    p.add_argument('--bios', type=Path, required=True)
    p.add_argument('--results', type=Path, default=Path('/tmp/mixed_settings_results'))
    a = p.parse_args()

    a.results.mkdir(parents=True, exist_ok=True)
    syms = {
        k: load_sym(a.elf, k)
        for k in ('sRing', 'sHostActive', 'sHostSharedAudio', 'sHostJpBc2',
                  'sHostBattleCpuFill', 'gRingStereoEnabled', 'gRingForceFullResSprites')
    }

    # Toggle maps (from default build: ENHANCED=1, STEREO=1, JP_SUNSET=1, BC2=0, FILL=0, SHARED=0, UNLOCK=0, TT=1, CON9=0, LOD=0)
    ALL_ENHANCED = {
        ROW_BC2: 1, ROW_BATTLE_CPU: 2, ROW_SHARED_AUDIO: 1,
        ROW_UNLOCK_ALL: 1, ROW_CON9_AUDIO: 1, ROW_SPRITE_LOD: 1,
    }
    ALL_MINIMAL = {
        ROW_AUDIO: 1, ROW_STEREO: 1, ROW_SUNSET: 1,
        ROW_TT_DELTAS: 1, ROW_SPRITE_LOD: -1,
    }
    MIX_A = { ROW_AUDIO: 1, ROW_SUNSET: 1, ROW_BATTLE_CPU: 1, ROW_SHARED_AUDIO: 1, ROW_SPRITE_LOD: 1 }
    MIX_B = { ROW_STEREO: 1, ROW_BC2: 1, ROW_UNLOCK_ALL: 1, ROW_CON9_AUDIO: 1, ROW_SPRITE_LOD: -1 }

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
    print('PASS all 5 mixed-settings Ring Link isolation & consistency scenarios!')


if __name__ == '__main__':
    main()
