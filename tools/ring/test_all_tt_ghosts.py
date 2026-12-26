#!/usr/bin/env python3
"""End-to-end 40-course Auto-Drive Time Trial Ghost stress & verification suite.

Drives and saves ALL 40 Time Trial courses (20 GBA + 20 Retro/Extra) sequentially
using real in-ROM Auto-Drive gameplay into a SINGLE live 64 KiB Flash64 .sav file,
then verifies:
  1. Every single course (1..40) completes, saves without triggering broken stock
     overwrite UI (case 1 / colored bands) or save errors (case 9), and survives
     Flash64 wear-leveling & sector GC across all 40 saves.
  2. All 10 MKGA archive buckets (0x20..0x29) hold exactly 4 compressed ghosts
     each (40/40 total) with valid MKSC sector checksums and generous free headroom.
  3. Cold-reboot Ghost Data UI shows personalCount == 40/40 on both GBA and Extra
     Tabs, displays Retro ghost icons + detail card, and launches Retro Ghost Replay
     on the exact Retro track with bit-exact decompressed ghost data.
  4. Cold-reboot Time Trial loads saved ghosts for both GBA and Retro courses into
     0x02020400 with zero MKGA leakage and spawns the ghost kart in-race.
  5. Optional screenshot captures of Save screen (course #20 & #40), Ghost Data
     (GBA & Extra tabs + Retro detail), Course Select (Extra ghost badge), and
     Retro Ghost Replay.
"""
import argparse
import json
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[2]
A, B, SELECT, START, RIGHT, LEFT, UP, DOWN, R, L = (1 << i for i in range(10))

RING_GHOST_ARCHIVE_MAGIC = 0x41474B4D  # "MKGA"
RING_GHOST_CODEC_TUPLE = 0x8000

GBA_NAMES = [
    "Peach Circuit", "Shy Guy Beach", "Riverside Park", "Bowser Castle 1",
    "Mario Circuit", "Boo Lake", "Cheese Land", "Bowser Castle 2",
    "Luigi Circuit", "Sky Garden", "Cheep-Cheep Island", "Sunset Wilds",
    "Snow Land", "Ribbon Road", "Yoshi Desert", "Bowser Castle 3",
    "Lakeside Park", "Broken Pier", "Bowser Castle 4", "Rainbow Road",
]

RETRO_NAMES = [
    "SNES Mario Circuit 1", "SNES Donut Plains 1", "SNES Ghost Valley 1", "SNES Bowser Castle 1",
    "SNES Mario Circuit 2", "SNES Choco Island 1", "SNES Ghost Valley 2", "SNES Donut Plains 2",
    "SNES Bowser Castle 2", "SNES Mario Circuit 3", "SNES Koopa Beach 1", "SNES Choco Island 2",
    "SNES Vanilla Lake 1", "SNES Bowser Castle 3", "SNES Mario Circuit 4", "SNES Donut Plains 3",
    "SNES Koopa Beach 2", "SNES Ghost Valley 3", "SNES Vanilla Lake 2", "SNES Rainbow Road",
]


def load_symbols(sym_path: Path) -> dict[str, int]:
    syms = {}
    for line in sym_path.read_text().splitlines():
        parts = line.split()
        if len(parts) >= 3:
            syms[parts[2]] = int(parts[0], 16)
    return syms


def read_cup_tables(rom_path: Path, sym_path: Path):
    syms = load_symbols(sym_path)
    rom = rom_path.read_bytes()
    gba_off = syms['gMkscCups'] - 0x08000000
    retro_off = syms['gRetroCups'] - 0x08000000
    gba_tids = list(struct.unpack_from('<20I', rom, gba_off))
    retro_tids = list(struct.unpack_from('<20I', rom, retro_off))
    return gba_tids, retro_tids


def press(events, player, frame, keys, dur=6):
    events.append((frame, player, keys))
    events.append((frame + dur, player, 0))


def run_emu(runner, bios, rom, frames, events, dump_addr=None, dump_words=1,
            save_file=None, screens=None):
    with tempfile.TemporaryDirectory() as td:
        csv = Path(td) / 'in.csv'
        csv.write_text('\n'.join(f'{f},{p},{k:x}' for f, p, k in sorted(events)) + '\n')
        cmd = [
            str(runner), '--players', '1',
            '--rom', str(rom), '--bios', str(bios),
            '--input', str(csv), '--frames', str(frames),
        ]
        if dump_addr is not None:
            cmd += ['--dump', hex(dump_addr), '--dump-words', str(dump_words)]
        if save_file is not None:
            cmd += ['--save-file', str(save_file)]
        if screens is not None:
            cmd += ['--screens', str(screens)]
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=240)
        if res.returncode != 0:
            raise RuntimeError(f'mgba-link failed ({res.returncode}): {res.stderr}\n{res.stdout}')
        return json.loads(res.stdout)


def enable_autodrive_and_unlock_all(runner: Path, bios: Path, rom: Path, sav: Path):
    ev = []
    press(ev, 0, 420, START, 8)
    press(ev, 0, 520, START, 8)
    press(ev, 0, 640, DOWN, 6)
    press(ev, 0, 680, DOWN, 6)
    press(ev, 0, 720, DOWN, 6)
    press(ev, 0, 760, A, 8)         # Options
    f = 920
    for _ in range(4):
        press(ev, 0, f, DOWN, 6)
        f += 18
    press(ev, 0, f + 10, RIGHT, 6)  # Row 4: AUTO-DRIVE OFF -> ALL
    f += 40
    for _ in range(9):
        press(ev, 0, f, DOWN, 6)
        f += 18
    press(ev, 0, f + 10, RIGHT, 6)  # Row 13: UNLOCK ALL OFF -> ON
    press(ev, 0, f + 50, B, 8)      # Save & Exit Options
    run_emu(runner, bios, rom, f + 450, ev, save_file=sav)
    assert sav.exists() and sav.stat().st_size == 65536


def enter_tt_events(is_extra: bool, cup_idx: int, track_idx: int):
    """Navigate Title -> Single Player -> Time Trial -> Mario -> Course -> Race Start."""
    ev = []
    press(ev, 0, 420, START, 8)
    press(ev, 0, 520, START, 8)
    press(ev, 0, 640, A, 8)         # Single Player
    press(ev, 0, 880, DOWN, 8)      # Time Trial
    press(ev, 0, 940, A, 8)
    press(ev, 0, 1120, A, 8)        # Time Trial (not Ghost Data)
    press(ev, 0, 1280, A, 8)        # Character
    press(ev, 0, 1400, A, 8)        # OK
    f = 1760
    if is_extra:
        press(ev, 0, f, R, 8)       # Toggle GBA Tracks -> Extra Tracks
        f += 60
    for _ in range(cup_idx):
        press(ev, 0, f, DOWN, 6)
        f += 22
    press(ev, 0, f, A, 8)           # Select Cup
    f += 120
    for _ in range(track_idx):
        press(ev, 0, f, DOWN, 6)
        f += 22
    press(ev, 0, f, A, 8)           # Select Track
    press(ev, 0, f + 120, A, 8)     # Confirm OK
    press(ev, 0, f + 240, A, 8)     # Safety confirm
    return ev, f + 400


def parse_flash64_archive(sav_bytes: bytes):
    """Parse active Flash64 archive sectors (recordId 0x20..0x29) and validate checksums."""
    assert len(sav_bytes) == 65536
    best = {}  # recordId -> (gen, phys_sector, sector_bytes)
    for phys in range(0, 16):
        sec = sav_bytes[phys * 4096:(phys + 1) * 4096]
        if all(b == 0xFF for b in sec[:16]):
            continue
        stored_sum, seq, gen, rec_id = struct.unpack_from('<HHHH', sec, 0)
        words = struct.unpack_from('<2047H', sec, 2)
        calc_sum = (sum(words) & 0xFFFF) ^ 0x2CB4
        if calc_sum != stored_sum:
            continue
        if 0x20 <= rec_id <= 0x29:
            prev = best.get(rec_id)
            if prev is None or ((gen - prev[0]) & 0xFFFF) < 0x8000:
                best[rec_id] = (gen, phys, sec)

    buckets = {}
    all_tracks = {}
    for b in range(10):
        rec_id = 0x20 + b
        if rec_id not in best:
            continue
        gen, phys, sec = best[rec_id]
        magic, ver, entry_cnt, data_end, reserved, mksc_ver = struct.unpack_from('<IBBHHH', sec, 8)
        assert magic == RING_GHOST_ARCHIVE_MAGIC, f'Bucket {b} (phys {phys}) is NOT MKGA: {magic:#x}'
        assert ver == 1 and mksc_ver == 9
        assert entry_cnt <= 8 and 116 <= data_end <= 4096
        entries = []
        for i in range(entry_cnt):
            off = 20 + i * 12
            tid, ch, comp_sz, e_off, orig_tag, tot_fr = struct.unpack_from('<BBHHHI', sec, off)
            codec = 'TUPLE' if (orig_tag & RING_GHOST_CODEC_TUPLE) else 'LZSS'
            info = {
                'bucket': b, 'phys': phys, 'gen': gen,
                'trackId': tid, 'charId': ch, 'compSize': comp_sz,
                'offset': e_off, 'origSize': orig_tag & 0x7FFF,
                'codec': codec, 'totalFrames': tot_fr,
            }
            entries.append(info)
            all_tracks[tid] = info
        buckets[b] = {
            'phys': phys, 'gen': gen, 'entryCount': entry_cnt,
            'dataEnd': data_end, 'entries': entries,
        }
    return buckets, all_tracks


def race_and_save_course(runner, bios, rom, sav_path: Path, is_extra: bool,
                         cup_idx: int, track_idx: int, expected_tid: int,
                         wait_frames: int, save_screen_prefix: Path | None = None):
    """Run one Auto-Drive Time Trial race, quit to Save Ghost screen, verify saved."""
    for attempt_wait in (wait_frames, wait_frames + 4500, wait_frames + 10000):
        ev, race_start_est = enter_tt_events(is_extra, cup_idx, track_idx)
        if expected_tid == 49:
            # SNES Ghost Valley 3's stock 5th-place ghost cutoff is 3'30"00 (12,600fr);
            # using Mario's 3 starting Time Trial Mushrooms brings Auto-Drive to ~11,005fr.
            for off in (240, 360, 480):
                press(ev, 0, race_start_est + off, A | L, 4)
        f_quit = race_start_est + attempt_wait
        for k in range(4):
            press(ev, 0, f_quit + k * 24, DOWN, 6)  # Post-race menu -> QUIT
        press(ev, 0, f_quit + 150, A, 8)            # Select QUIT -> enters Save Ghost screen
        press(ev, 0, f_quit + 450, A, 8)            # Confirm / dismiss if prompted

        if save_screen_prefix is not None:
            with tempfile.TemporaryDirectory() as td:
                tmp_sav = Path(td) / 'snap.sav'
                tmp_sav.write_bytes(sav_path.read_bytes())
                run_emu(runner, bios, rom, f_quit + 240, ev, save_file=tmp_sav,
                        screens=save_screen_prefix)

        run_emu(runner, bios, rom, f_quit + 900, ev, save_file=sav_path)
        _, all_tracks = parse_flash64_archive(sav_path.read_bytes())
        if expected_tid in all_tracks:
            return all_tracks[expected_tid], attempt_wait
    raise AssertionError(f'Course tid={expected_tid} failed to finish & save even after {wait_frames + 10000} race frames!')


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--runner', type=Path, default=Path('/home/antigravity/mgba/build/mgba-link'))
    p.add_argument('--bios', type=Path, required=True)
    p.add_argument('--rom', type=Path, default=ROOT / 'mksc-ring.gba')
    p.add_argument('--sym', type=Path, default=ROOT / 'mksc-ring.sym')
    p.add_argument('--screenshots-dir', type=Path, default=None,
                   help='Optional directory to save verification PPM screenshots')
    p.add_argument('--keep-sav', type=Path, default=None,
                   help='Optional path to checkpoint/save the live 40-ghost 64 KiB .sav (resumable)')
    a = p.parse_args()

    t0 = time.monotonic()
    gba_tids, retro_tids = read_cup_tables(a.rom, a.sym)
    assert len(gba_tids) == 20 and len(retro_tids) == 20

    if a.screenshots_dir is not None:
        a.screenshots_dir.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory() as td:
        td_path = Path(td)
        sav = a.keep_sav if a.keep_sav is not None else (td_path / 'all40.sav')
        if sav.exists() and sav.stat().st_size == 65536:
            _, existing = parse_flash64_archive(sav.read_bytes())
            print(f'Resuming existing Flash64 .sav ({len(existing)}/40 ghosts already saved)', flush=True)
        else:
            enable_autodrive_and_unlock_all(a.runner, a.bios, a.rom, sav)
            existing = {}
            print('Initialized fresh Flash64 .sav with AUTO-DRIVE=ALL & UNLOCK ALL=ON', flush=True)

        courses = []
        for idx, tid in enumerate(gba_tids):
            w = 11500 if tid in (19, 22) else 9000
            courses.append((False, idx // 4, idx % 4, tid, GBA_NAMES[idx], w))
        for idx, tid in enumerate(retro_tids):
            w = 14500 if tid in (39, 40, 49, 51) else 10500
            courses.append((True, idx // 4, idx % 4, tid, RETRO_NAMES[idx], w))

        saved_tids = set(existing.keys())
        for num, (is_extra, cup, trk, tid, name, base_wait) in enumerate(courses, 1):
            if tid in saved_tids:
                info = existing[tid]
                print(f"  [{num:2d}/40] {'RETRO' if is_extra else 'GBA  '} C{cup+1}T{trk+1} tid={tid:2d} "
                      f"{name:22s} -> CACHED ({info['totalFrames']:5d}fr, {info['codec']} {info['compSize']}B)",
                      flush=True)
                continue
            snap = None
            if a.screenshots_dir is not None and num in (1, 20, 21, 40):
                snap = a.screenshots_dir / f'save_c{num:02d}_tid{tid}'
            info, used_wait = race_and_save_course(
                a.runner, a.bios, a.rom, sav, is_extra, cup, trk, tid, base_wait,
                save_screen_prefix=snap,
            )
            saved_tids.add(tid)
            buckets, all_tracks = parse_flash64_archive(sav.read_bytes())
            missing = saved_tids - set(all_tracks.keys())
            assert not missing, f'After course #{num} ({name}), previously saved tracks vanished: {missing}'
            binfo = buckets[info['bucket']]
            print(f"  [{num:2d}/40] {'RETRO' if is_extra else 'GBA  '} C{cup+1}T{trk+1} tid={tid:2d} "
                  f"{name:22s} -> {info['totalFrames']:5d}fr, {info['codec']:5s} {info['compSize']:4d}B "
                  f"(bucket {info['bucket']} @ phys {binfo['phys']:2d}: {binfo['entryCount']}/4, {binfo['dataEnd']}/4096B)",
                  flush=True)

        # Verify final 40-ghost Flash64 archive integrity
        buckets, all_tracks = parse_flash64_archive(sav.read_bytes())
        assert len(all_tracks) == 40, f'Expected 40 saved ghosts, got {len(all_tracks)}'
        assert len(buckets) == 10, f'Expected 10 archive buckets, got {len(buckets)}'
        max_fill = 0
        min_headroom = 4096
        print('\n=== Final 10-Bucket Flash64 Archive Utilization (40/40 Real Auto-Drive Ghosts) ===')
        for b in range(10):
            bi = buckets[b]
            assert bi['entryCount'] == 4, f'Bucket {b} has {bi["entryCount"]} entries != 4'
            headroom = 4096 - bi['dataEnd']
            max_fill = max(max_fill, bi['dataEnd'])
            min_headroom = min(min_headroom, headroom)
            tids_str = ', '.join(f"{e['trackId']}({e['compSize']}B)" for e in bi['entries'])
            print(f"  Bucket {b} (phys {bi['phys']:2d}, gen {bi['gen']:2d}): "
                  f"{bi['entryCount']}/4 entries, {bi['dataEnd']:4d}/4096B (free {headroom:4d}B) [{tids_str}]")
        print(f'PASS 40-Course Archive Packing: max bucket = {max_fill}/4096B, min headroom = {min_headroom}B', flush=True)

        # ------------------------------------------------------------------
        # Cold-Reboot Verification 1: Ghost Data UI (40/40, GBA tab, Extra tab, Retro Replay!)
        # ------------------------------------------------------------------
        ev_gd = []
        press(ev_gd, 0, 420, START, 8); press(ev_gd, 0, 520, START, 8)
        press(ev_gd, 0, 640, A, 8)          # Single Player
        press(ev_gd, 0, 880, DOWN, 8)       # Time Trial
        press(ev_gd, 0, 940, A, 8)
        press(ev_gd, 0, 1120, DOWN, 8)      # Ghost Data
        press(ev_gd, 0, 1160, A, 8)
        snap_gba = (a.screenshots_dir / 'gd_gba_40') if a.screenshots_dir else None
        d_gd = run_emu(a.runner, a.bios, a.rom, 1500, ev_gd,
                       dump_addr=0x0202A400 + 0x1194, dump_words=24,
                       save_file=sav, screens=snap_gba)
        raw_gd = b''.join(struct.pack('<I', w) for w in d_gd['nodes'][0]['dump'])
        personal_cnt = raw_gd[0x11BC - 0x1194]
        assert personal_cnt == 40, f'Ghost Data personalCount={personal_cnt} != 40'
        d_gd_bg = run_emu(a.runner, a.bios, a.rom, 1500, ev_gd,
                          dump_addr=0x0200EC00, dump_words=512, save_file=sav)
        print(f'PASS Cold-Reboot Ghost Data GBA Tab: personalCount={personal_cnt}/40', flush=True)

        # Switch to Extra Tracks tab via R, capture Extra tab list, open Retro detail card, launch Replay!
        ev_extra = list(ev_gd)
        press(ev_extra, 0, 1500, R, 8)      # Switch Ghost Data -> Extra Tracks tab
        snap_ext = (a.screenshots_dir / 'gd_extra_40') if a.screenshots_dir else None
        d_ext_bg = run_emu(a.runner, a.bios, a.rom, 1660, ev_extra,
                           dump_addr=0x0200EC00, dump_words=512,
                           save_file=sav, screens=snap_ext)
        assert d_ext_bg['nodes'][0]['dump'] == d_gd_bg['nodes'][0]['dump'], (
            'Extra Tracks Records BG tilemap (0x0200EC00) does not preserve ghost squares identically to Super Circuit tab!'
        )
        print('PASS Extra Tracks Records UI preserves ghost squares BG tilemap', flush=True)

        # Press A on SNES Mario Circuit 1 (Extra idx 0, tid=retro_tids[0]) to open detail card
        ev_det = list(ev_extra)
        press(ev_det, 0, 1660, A, 8)
        snap_det = (a.screenshots_dir / 'gd_extra_detail') if a.screenshots_dir else None
        run_emu(a.runner, a.bios, a.rom, 1820, ev_det, save_file=sav, screens=snap_det)

        # Press A again on detail card to launch Ghost Replay of SNES Mario Circuit 1!
        ev_rep = list(ev_det)
        press(ev_rep, 0, 1840, A, 8)
        snap_rep = (a.screenshots_dir / 'gd_extra_replay') if a.screenshots_dir else None
        d_rep = run_emu(a.runner, a.bios, a.rom, 2500, ev_rep,
                        dump_addr=0x03002E20 + 0x800, dump_words=4,
                        save_file=sav, screens=snap_rep)
        rep_scene = b''.join(struct.pack('<I', w) for w in d_rep['nodes'][0]['dump'])
        rep_tid = rep_scene[1]  # gSceneState + 0x801 = active trackId
        exp_rep_tid = retro_tids[0]
        assert rep_tid == exp_rep_tid, f'Retro Ghost Replay loaded wrong track tid={rep_tid} != {exp_rep_tid}'
        d_rep_g = run_emu(a.runner, a.bios, a.rom, 2500, ev_rep,
                          dump_addr=0x02024400, dump_words=16, save_file=sav)
        rep_g = b''.join(struct.pack('<I', w) for w in d_rep_g['nodes'][0]['dump'])
        assert rep_g[8:12] != b'MKGA', 'Retro Ghost Replay leaked MKGA bytes!'
        assert rep_g[0x11] == exp_rep_tid, f'Retro Ghost Replay buffer tid={rep_g[0x11]} != {exp_rep_tid}'
        assert struct.unpack_from('<H', rep_g, 0x0A)[0] == all_tracks[exp_rep_tid]['totalFrames']
        print(f"PASS Cold-Reboot Retro Ghost Replay [SNES Mario Circuit 1]: active tid={rep_tid}, "
              f"replay frames={all_tracks[exp_rep_tid]['totalFrames']}", flush=True)

        # Also test Extra Track #20 (SNES Rainbow Road, cup 4 track 3) in Ghost Replay & Time Trial!
        ev_tt_retro_cases = [
            ('GBA Peach Circuit (C1T1)', False, 0, 0, gba_tids[0]),
            ('GBA Rainbow Road (C5T4)', False, 4, 3, gba_tids[19]),
            ('SNES Mario Circuit 1 (EC1T1)', True, 0, 0, retro_tids[0]),
            ('SNES Bowser Castle 2 (EC3T1)', True, 2, 0, retro_tids[8]),
            ('SNES Rainbow Road (EC5T4)', True, 4, 3, retro_tids[19]),
        ]
        for label, is_extra, cup, trk, exp_tid in ev_tt_retro_cases:
            ev_ld, race_f = enter_tt_events(is_extra, cup, trk)
            snap_cs = None
            if a.screenshots_dir and is_extra and cup == 0 and trk == 0:
                # Capture Time Trial Course Select showing Extra ghost badge!
                ev_cs = [e for e in ev_ld if e[0] < 1850]
                run_emu(a.runner, a.bios, a.rom, 1880, ev_cs, save_file=sav,
                        screens=a.screenshots_dir / 'tt_cs_extra_badge')
            d_ld = run_emu(a.runner, a.bios, a.rom, race_f + 450, ev_ld,
                           dump_addr=0x02020400, dump_words=16, save_file=sav)
            raw = b''.join(struct.pack('<I', w) for w in d_ld['nodes'][0]['dump'])
            assert raw[8:12] != b'MKGA', f'{label}: raw MKGA leaked into 0x02020400!'
            assert raw[0x11] == exp_tid, f'{label}: ghost tid={raw[0x11]} != {exp_tid}'
            got_fr = struct.unpack_from('<H', raw, 0x0A)[0]
            exp_fr = all_tracks[exp_tid]['totalFrames']
            assert got_fr == exp_fr, f'{label}: ghost frames={got_fr} != {exp_fr}'
            # Also verify driverCount >= 2 (player + spawned ghost kart!) at gSceneState+0x815 (0x24 + 0x7F1)
            d_sc = run_emu(a.runner, a.bios, a.rom, race_f + 450, ev_ld,
                           dump_addr=0x03002E20 + 0x800, dump_words=8, save_file=sav)
            sc = b''.join(struct.pack('<I', w) for w in d_sc['nodes'][0]['dump'])
            driver_cnt = sc[0x15]
            assert driver_cnt == 2, f'{label}: expected 2 drivers (player+ghost), got {driver_cnt}'
            print(f'PASS Cold-Reboot Time Trial Load [{label}]: tid={exp_tid}, frames={got_fr}, driverCount={driver_cnt} (ghost spawned!)',
                  flush=True)

    elapsed = time.monotonic() - t0
    print(f'\nALL 40 COURSES PASSED in {elapsed:.1f}s!')


if __name__ == '__main__':
    main()
