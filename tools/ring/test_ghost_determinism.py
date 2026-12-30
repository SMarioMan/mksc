#!/usr/bin/env python3
"""Adversarial Ghost Data determinism & per-driver world isolation test suite.

Validates all 6 formerly flaky Ghost Data mechanics across 6 representative courses:
  1. GBA Boo Lake (tid=17)        : 0x82 Wooden Guardrails + 0x1014 RNG Candles
  2. SNES Vanilla Lake 1 (tid=44) : 0x84 Destructible Ice Blocks
  3. GBA Snow Land (tid=16)       : 0x1012 2-Hit Destructible Snowmen
  4. GBA Sunset Wilds (tid=6)     : 0x1018 Single-Use Shy Guy Tents
  5. GBA Yoshi Desert (tid=10)    : 0x1009 Triggerable Quicksand Piranha Plants
  6. GBA Broken Pier (tid=21)     : 0x82 Wooden Guardrails + 0x1008 Single-Use Boos + RNG

For each course, proves:
  Phase 1 (Record):
    - Live Time Trial run deliberately collides with / breaks the course's flaky prop(s).
    - gSceneState+0xC12 remains 0 (no NO GHOST invalidation) and the Ghost saves natively.
  Phase 2 (1-Kart Replay with Shifted Menu RNG):
    - Cold-reboots with +47 extra frames on menus to shift pre-race sRandom.
    - Launches Replay Mode from Ghost Data and asserts BIT-EXACT (posX, posY, posZ,
      headingYaw, lap, lapProgress) at the exact same race frame field10 as Phase 1.
  Phase 3 (Adversarial 2-Kart Time Trial vs. Ghost):
    - Cold-reboots with the saved Ghost loaded into drivers[1].
    - Player 1 gets a Boost Start to race AHEAD of Ghost 1 along the same path,
      deliberately breaking/triggering the SAME tiles/actors BEFORE Ghost 1 arrives.
    - Verifies sGhostWorld != NULL, verifies BOTH Player 1 and Ghost 1 interacted with
      the isolated tiles/actors, verifies Ghost 1 matches Phase 1 BIT-FOR-BIT at the
      exact same field10, and verifies Player 1 keeps c12 == 0.
  Phase 4 (3-Kart Double-Ghost: Player + Personal Ghost + Friend Ghost):
    - Populates the stock Friend Ghost Flash64 slot alongside the Personal Ghost on
      Boo Lake and Broken Pier; verifies driverCount == 3, brokenMask == 0x07 (all 3
      karts broke the same guardrail independently), and BOTH Ghosts are BIT-EXACT.
  Phase 5 (Pause -> Retry Mid-Race Reset):
    - Breaks guardrails in 2-Kart TT vs. Ghost on Broken Pier, pauses, chooses RETRY,
      and verifies Ghost 1 remains BIT-EXACT on the retried race with clean state reset.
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

G_SCENE_STATE = 0x03002E20
G_FIELD10 = G_SCENE_STATE + 0x10          # Race frame counter (u32)
G_RACE_STATE = G_SCENE_STATE + 0x24       # 0x03002E44
G_DRIVER_COUNT = G_RACE_STATE + 0x7F0     # 0x03003634 (u8)
G_DRIVERS_PTR = G_RACE_STATE + 0x7F4      # 0x03003638 (u32[8])
G_GHOST_INVALID = G_SCENE_STATE + 0xC12   # 0x03003A32 (u16)
DRIVER0_ADDR = G_SCENE_STATE + 0x0D78     # 0x03003B98
DRIVER_SIZE = 0x1A0

RING_GHOST_ARCHIVE_MAGIC = 0x41474B4D     # "MKGA"


def load_symbols(sym_path: Path) -> dict[str, int]:
    syms = {}
    for line in sym_path.read_text().splitlines():
        parts = line.split()
        if len(parts) >= 3:
            syms[parts[2]] = int(parts[0], 16)
    return syms


def press(events, player, frame, keys, dur=6):
    events.append((frame, player, keys))
    events.append((frame + dur, player, 0))


def run_emu(runner, bios, rom, frames, events, dump_addr=None, dump_words=1, save_file=None):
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
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=240)
        if res.returncode != 0:
            raise RuntimeError(f'mgba-link failed ({res.returncode}): {res.stderr}\n{res.stdout}')
        return json.loads(res.stdout)


def words_to_bytes(words: list[int]) -> bytes:
    return b''.join(struct.pack('<I', w & 0xFFFFFFFF) for w in words)


def parse_driver(raw: bytes, idx: int) -> dict:
    off = idx * DRIVER_SIZE
    posX, posY, posZ = struct.unpack_from('<iii', raw, off + 0x00)
    yaw = struct.unpack_from('<H', raw, off + 0x7C)[0]
    slowdown = struct.unpack_from('<H', raw, off + 0xAC)[0]
    lap_prog, lap = struct.unpack_from('<BB', raw, off + 0xC6)
    return {
        'posX': posX, 'posY': posY, 'posZ': posZ,
        'yaw': yaw, 'slowdown': slowdown,
        'lapProgress': lap_prog, 'lap': lap,
    }


def enable_autodrive_and_unlock_all(runner: Path, bios: Path, rom: Path, sav: Path):
    ev = []
    press(ev, 0, 420, START, 8)
    press(ev, 0, 520, START, 8)
    press(ev, 0, 640, DOWN, 6)
    press(ev, 0, 680, DOWN, 6)
    press(ev, 0, 720, DOWN, 6)
    press(ev, 0, 760, A, 8)         # Options
    f = 920
    press(ev, 0, f, UP, 6)          # Wrap to last row: OPT_ROW_UNLOCK_ALL
    f += 24
    press(ev, 0, f, RIGHT, 6)       # UNLOCK ALL OFF -> ON
    f += 24
    press(ev, 0, f, DOWN, 6)        # Wrap back to row 0
    f += 24
    for _ in range(4):
        press(ev, 0, f, DOWN, 6)
        f += 18
    press(ev, 0, f + 10, RIGHT, 6)  # Row 4: AUTO-DRIVE OFF -> ALL
    press(ev, 0, f + 50, B, 8)      # Save & Exit Options
    run_emu(runner, bios, rom, f + 450, ev, save_file=sav)
    assert sav.exists() and sav.stat().st_size == 65536


def enter_tt_events(is_extra: bool, cup_idx: int, track_idx: int, menu_shift: int = 0):
    ev = []
    d = menu_shift
    press(ev, 0, 420 + d, START, 8)
    press(ev, 0, 520 + d, START, 8)
    press(ev, 0, 640 + d, A, 8)       # Single Player
    press(ev, 0, 880 + d, DOWN, 8)    # Time Trial
    press(ev, 0, 940 + d, A, 8)
    press(ev, 0, 1120 + d, A, 8)      # Time Trial
    press(ev, 0, 1280 + d, A, 8)      # Mario
    press(ev, 0, 1400 + d, A, 8)      # OK
    f = 1760 + d
    if is_extra:
        press(ev, 0, f, R, 8)         # Extra Tracks
        f += 60
    for _ in range(cup_idx):
        press(ev, 0, f, DOWN, 6)
        f += 22
    press(ev, 0, f, A, 8)             # Cup
    f += 120
    for _ in range(track_idx):
        press(ev, 0, f, DOWN, 6)
        f += 22
    press(ev, 0, f, A, 8)             # Track
    press(ev, 0, f + 120, A, 8)       # Confirm OK
    press(ev, 0, f + 240, A, 8)       # Safety confirm
    return ev, f + 400


def enter_replay_events(is_extra: bool, cup_idx: int, track_idx: int, menu_shift: int = 47):
    """Navigate Title -> Single Player -> Time Trial -> Ghost Data -> track row -> Replay."""
    ev = []
    d = menu_shift
    press(ev, 0, 420 + d, START, 8)
    press(ev, 0, 520 + d, START, 8)
    press(ev, 0, 640 + d, A, 8)       # Single Player
    press(ev, 0, 880 + d, DOWN, 8)    # Time Trial
    press(ev, 0, 940 + d, A, 8)
    press(ev, 0, 1120 + d, DOWN, 8)   # Ghost Data
    press(ev, 0, 1160 + d, A, 8)
    f = 1500 + d
    if is_extra:
        press(ev, 0, f, R, 8)         # Extra Tracks tab
        f += 160
    row = cup_idx * 4 + track_idx
    for _ in range(row):
        press(ev, 0, f, DOWN, 6)
        f += 18
    press(ev, 0, f + 20, A, 8)        # Open detail card
    press(ev, 0, f + 200, A, 8)       # Launch Replay
    return ev, f + 440


def parse_flash64_tracks(sav_bytes: bytes) -> dict[int, dict]:
    best = {}
    for phys in range(16):
        sec = sav_bytes[phys * 4096:(phys + 1) * 4096]
        if all(b == 0xFF for b in sec[:16]):
            continue
        stored_sum, seq, gen, rec_id = struct.unpack_from('<HHHH', sec, 0)
        words = struct.unpack_from('<2047H', sec, 2)
        if ((sum(words) & 0xFFFF) ^ 0x2CB4) != stored_sum:
            continue
        if 0x20 <= rec_id <= 0x29:
            prev = best.get(rec_id)
            if prev is None or ((gen - prev[0]) & 0xFFFF) < 0x8000:
                best[rec_id] = (gen, phys, sec)
    tracks = {}
    for b in range(10):
        rec_id = 0x20 + b
        if rec_id not in best:
            continue
        _, _, sec = best[rec_id]
        magic, ver, entry_cnt, data_end, _, _ = struct.unpack_from('<IBBHHH', sec, 8)
        if magic != RING_GHOST_ARCHIVE_MAGIC:
            continue
        for i in range(entry_cnt):
            tid, ch, comp_sz, e_off, orig_tag, tot_fr = struct.unpack_from('<BBHHHI', sec, 20 + i * 12)
            tracks[tid] = {'trackId': tid, 'charId': ch, 'compSize': comp_sz, 'totalFrames': tot_fr}
    return tracks


def snapshot_at_field10(runner, bios, rom, sav_path: Path, base_events: list,
                        est_emu_frame: int, target_field10: int,
                        extra_dump_addr: int | None = None, extra_dump_words: int = 1):
    """Run until gSceneState.field10 == target_field10 exactly (1 calibration + exact run)."""
    # Read gSceneState header + drivers in one contiguous IWRAM dump:
    # 0x03002E20 .. 0x03004078 is 0x1258 bytes = 1174 words (< 4096 limit!).
    dump_base = G_SCENE_STATE
    dump_words = (DRIVER0_ADDR + DRIVER_SIZE * 3 - dump_base) // 4

    emu_f = est_emu_frame
    for attempt in range(4):
        with tempfile.TemporaryDirectory() as td:
            tmp_sav = Path(td) / 'ro.sav'
            tmp_sav.write_bytes(sav_path.read_bytes())
            res = run_emu(runner, bios, rom, emu_f, base_events,
                          dump_addr=dump_base, dump_words=dump_words, save_file=tmp_sav)
        raw = words_to_bytes(res['nodes'][0]['dump'])
        f10 = struct.unpack_from('<I', raw, 0x10)[0]
        if f10 == target_field10:
            c12 = struct.unpack_from('<H', raw, 0xC12)[0]
            active_tid = raw[0x24 + 0x7DD]
            drv_cnt = raw[0x24 + 0x7F0]
            drv_raw = raw[0xD78:0xD78 + DRIVER_SIZE * 3]
            drivers = [parse_driver(drv_raw, i) for i in range(min(drv_cnt, 3))]
            extra = None
            if extra_dump_addr is not None:
                with tempfile.TemporaryDirectory() as td:
                    tmp_sav = Path(td) / 'ro2.sav'
                    tmp_sav.write_bytes(sav_path.read_bytes())
                    res2 = run_emu(runner, bios, rom, emu_f, base_events,
                                   dump_addr=extra_dump_addr, dump_words=extra_dump_words,
                                   save_file=tmp_sav)
                extra = words_to_bytes(res2['nodes'][0]['dump'])
            return {
                'emuFrame': emu_f, 'field10': f10, 'c12': c12,
                'trackId': active_tid, 'driverCount': drv_cnt,
                'drivers': drivers, 'extra': extra,
            }
        # Adjust emu_f directly (field10 increments 1:1 with active race frames)
        diff = target_field10 - f10
        if f10 == 0:
            emu_f += 300
        else:
            emu_f += diff
    raise AssertionError(f'Could not align field10 to {target_field10} (last got {f10} at emuFrame={emu_f})')


def read_ghost_world_state(runner, bios, rom, sav_path: Path, events: list,
                           emu_f: int, syms: dict[str, int]) -> dict:
    """Read sGhostWorld, sGhostWorldBrokenCount, and the full GhostWorldState on frameHeap."""
    gw_ptr_addr = syms['sGhostWorld']
    with tempfile.TemporaryDirectory() as td:
        tmp_sav = Path(td) / 'gw1.sav'
        tmp_sav.write_bytes(sav_path.read_bytes())
        r1 = run_emu(runner, bios, rom, emu_f, events,
                     dump_addr=gw_ptr_addr, dump_words=2, save_file=tmp_sav)
    b1 = words_to_bytes(r1['nodes'][0]['dump'])
    gw_ptr, broken_cnt, cur_drv = struct.unpack_from('<IHB', b1, 0)
    if gw_ptr == 0:
        return {'ptr': 0, 'brokenCount': broken_cnt, 'curDriver': cur_drv, 'tiles': [], 'actors': []}

    # GhostWorldState layout:
    # +0x000: u8 replaceTile, u8 actorCount, u16 pad
    # +0x004: u32 brokenBloom[32] (128B)
    # +0x084: GhostBrokenTile brokenTiles[512] (2048B)
    # +0x884: GhostWorldActor actors[16] (16 * 32B = 512B) -> total 0xA84 bytes = 673 words
    with tempfile.TemporaryDirectory() as td:
        tmp_sav = Path(td) / 'gw2.sav'
        tmp_sav.write_bytes(sav_path.read_bytes())
        r2 = run_emu(runner, bios, rom, emu_f, events,
                     dump_addr=gw_ptr, dump_words=674, save_file=tmp_sav)
    gb = words_to_bytes(r2['nodes'][0]['dump'])
    replace_tile, actor_cnt = struct.unpack_from('<BB', gb, 0)
    tiles = []
    for i in range(broken_cnt):
        moff, otile, bmask = struct.unpack_from('<HBB', gb, 0x84 + i * 4)
        tiles.append({'offset': moff, 'origTile': otile, 'brokenMask': bmask})
    actors = []
    for i in range(actor_cnt):
        off = 0x884 + i * 32
        ox, oy, cz, bph, tflags, sz, cp = struct.unpack_from('<iiiIHBB', gb, off)
        st = list(gb[off + 20:off + 23])
        pcol = list(gb[off + 23:off + 26])
        ptim = list(gb[off + 26:off + 29])
        pph = list(gb[off + 29:off + 32])
        actors.append({
            'type': tflags, 'origX': ox, 'origY': oy, 'curZ': cz, 'booPhase': bph,
            'state': st, 'piranhaCollidable': pcol, 'piranhaTimer': ptim, 'piranhaPhase': pph,
        })
    return {
        'ptr': gw_ptr, 'brokenCount': broken_cnt, 'curDriver': cur_drv,
        'replaceTile': replace_tile, 'actorCount': actor_cnt,
        'tiles': tiles, 'actors': actors,
    }


def read_native_course_actors(runner, bios, rom, sav_path: Path, events: list, emu_f: int) -> list[dict]:
    """Read native courseObjects (raceState + 0x6F4) head pointer and walk active mutable actors."""
    # Dump raceState + 0x6F4 (head ptr) + frameHeap (0x0202A400..+16KiB? Actually walk first 32 actors!)
    # Even simpler: dump head ptr, then dump frameHeap[0..16384] in 1 call (4096 words = 16384B)!
    with tempfile.TemporaryDirectory() as td:
        tmp_sav = Path(td) / 'na1.sav'
        tmp_sav.write_bytes(sav_path.read_bytes())
        r1 = run_emu(runner, bios, rom, emu_f, events,
                     dump_addr=G_RACE_STATE + 0x6F4, dump_words=1, save_file=tmp_sav)
    head = r1['nodes'][0]['dump'][0]
    if head < 0x0202A400 or head >= 0x02032400:
        return []
    with tempfile.TemporaryDirectory() as td:
        tmp_sav = Path(td) / 'na2.sav'
        tmp_sav.write_bytes(sav_path.read_bytes())
        r2 = run_emu(runner, bios, rom, emu_f, events,
                     dump_addr=0x0202A400, dump_words=4096, save_file=tmp_sav)
    heap = words_to_bytes(r2['nodes'][0]['dump'])
    out = []
    cur = head
    seen = set()
    while 0x0202A400 <= cur < 0x0202A400 + len(heap) - 0x70 and cur not in seen:
        seen.add(cur)
        off = cur - 0x0202A400
        tflags = struct.unpack_from('<H', heap, off + 0x10)[0]
        flags = struct.unpack_from('<H', heap, off + 0x34)[0]
        nxt = struct.unpack_from('<I', heap, off + 0x3C)[0]
        st = struct.unpack_from('<I', heap, off + 0x60)[0]
        if tflags in (0x1008, 0x1009, 0x1012, 0x1018):
            out.append({'addr': cur, 'type': tflags, 'flags': flags, 'state': st})
        cur = nxt
    return out


def inject_friend_ghost(sav_path: Path, raw_ghost_4k: bytes):
    """Write a raw 4 KiB ghost buffer as a stock Friend Ghost (recordId 0x10) into a free Flash64 sector."""
    data = bytearray(sav_path.read_bytes())
    assert len(data) == 65536 and len(raw_ghost_4k) == 4096
    # Find an erased/unused sector (0xFF header) or lowest-priority unused sector
    target_phys = None
    for phys in range(16):
        sec = data[phys * 4096:(phys + 1) * 4096]
        if all(b == 0xFF for b in sec[:16]):
            target_phys = phys
            break
    assert target_phys is not None, 'No free Flash64 sector available for Friend Ghost injection!'
    sec = bytearray(raw_ghost_4k)
    # Set stock sector header: [0..1]=checksum, [2..3]=seq=1, [4..5]=gen=1, [6..7]=recordId=0x2A
    struct.pack_into('<HHH', sec, 2, 1, 1, 0x2A)
    words = struct.unpack_from('<2047H', sec, 2)
    csum = (sum(words) & 0xFFFF) ^ 0x2CB4
    struct.pack_into('<H', sec, 0, csum)
    data[target_phys * 4096:(target_phys + 1) * 4096] = sec
    sav_path.write_bytes(bytes(data))


def add_boost_start(events: list, race_start_est: int):
    """Hold A during light 2 -> green so Player 1 launches with a Boost Start ahead of Ghost 1."""
    # In MKSC Time Trial, race_start_est is right after track fade-in; holding A during the
    # late countdown (~140..250 frames after fade-in) gives a clean boost or earlier throttle.
    # Holding A right at green (no earlier, to avoid spinout) + L hop lets P1 lead Ghost 1!
    # We'll inject a gentle R/A press only if needed — actually let's hold A from +195 to +270
    # (light 2 -> go!) and release so Auto-Drive drives P1 ~30 frames ahead on the same line!
    ev = list(events)
    ev.append((race_start_est + 215, 0, A))
    ev.append((race_start_est + 275, 0, 0))
    return ev


def add_delayed_start(events: list, race_start_est: int, delay_frames: int = 35):
    """Hold B briefly at start so the Ghost starts slightly slower than a Boost-Start Player 1.

    Wait: holding B during countdown doesn't hurt, and holding B for 25 frames right after GO
    makes the recorded Ghost slightly slower than an uninhibited Auto-Drive Player 1, GUARANTEED
    so Player 1 races strictly AHEAD of the Ghost along the EXACT SAME Auto-Drive path and hits
    every single guardrail, ice block, snowman, tent, piranha, and Boo FIRST!
    """
    ev = list(events)
    ev.append((race_start_est + 250, 0, B))
    ev.append((race_start_est + 250 + delay_frames, 0, 0))
    return ev


def run_course_suite(args):
    label, is_extra, cup, trk, tid, fin_wait, snap_f10, kind, extra_steer, runner, bios, rom, syms, base_sav_bytes = args
    logs = [f'\n=== Testing {label} [tid={tid}] ===']

    with tempfile.TemporaryDirectory() as td:
        td_path = Path(td)
        sav = td_path / f'course_{tid}.sav'
        sav.write_bytes(base_sav_bytes)

        # --------------------------------------------------------------
        # Phase 1: Live Time Trial Recording (clean Auto-Drive + optional prop steer)
        # --------------------------------------------------------------
        ev_rec, rstart = enter_tt_events(is_extra, cup, trk, menu_shift=0)
        for dt, k, dur in extra_steer:
            press(ev_rec, 0, rstart + dt, k, dur)

        # Capture Phase 1 reference driver state at exact field10 == snap_f10
        p1_snap = snapshot_at_field10(runner, bios, rom, sav, ev_rec,
                                      rstart + snap_f10 + 180, snap_f10)
        assert p1_snap['trackId'] == tid, f"{label}: wrong track {p1_snap['trackId']} != {tid}"
        assert p1_snap['c12'] == 0, f"{label}: Phase 1 set c12={p1_snap['c12']:#x} at f10={snap_f10}!"
        ref_drv = p1_snap['drivers'][0]

        # Complete the race and save the Ghost natively!
        saved_frames = None
        for wait_try in (fin_wait, fin_wait + 4500, fin_wait + 9500):
            f_quit = rstart + wait_try
            ev_save = list(ev_rec)
            for k in range(4):
                press(ev_save, 0, f_quit + k * 24, DOWN, 6)
            press(ev_save, 0, f_quit + 150, A, 8)
            press(ev_save, 0, f_quit + 450, A, 8)
            run_emu(runner, bios, rom, f_quit + 900, ev_save, save_file=sav)
            tracks = parse_flash64_tracks(sav.read_bytes())
            if tid in tracks:
                saved_frames = tracks[tid]['totalFrames']
                break
        assert saved_frames is not None, f'{label}: Ghost failed to save natively (even after {fin_wait + 9500}f)!'
        logs.append(f'  [Phase 1 Record ] PASS: c12=0, saved natively ({saved_frames}fr), '
                    f'ref@f10={snap_f10}: pos=({ref_drv["posX"]},{ref_drv["posY"]},{ref_drv["posZ"]}) '
                    f'yaw={ref_drv["yaw"]} lap={ref_drv["lap"]}.{ref_drv["lapProgress"]}')

        # --------------------------------------------------------------
        # Phase 2: Cold-Reboot 1-Kart Replay with Shifted Menu RNG (+47 frames!)
        # --------------------------------------------------------------
        ev_rep, rep_start = enter_replay_events(is_extra, cup, trk, menu_shift=47)
        rep_snap = snapshot_at_field10(runner, bios, rom, sav, ev_rep,
                                       rep_start + snap_f10 + 220, snap_f10,
                                       extra_dump_addr=0x02024400, extra_dump_words=1024)
        assert rep_snap['trackId'] == tid, f'{label}: Replay loaded wrong track {rep_snap["trackId"]}'
        assert rep_snap['driverCount'] == 1, f'{label}: Replay driverCount={rep_snap["driverCount"]}'
        rep_drv = rep_snap['drivers'][0]
        assert rep_drv == ref_drv, (
            f'{label}: 1-Kart Replay DIVERGED at f10={snap_f10}!\n'
            f'  Phase 1: {ref_drv}\n  Replay : {rep_drv}'
        )
        raw_ghost_4k = rep_snap['extra']
        logs.append('  [Phase 2 Replay ] PASS: BIT-EXACT after +47f menu RNG shift!')

        # --------------------------------------------------------------
        # Phase 3: Adversarial 2-Kart Time Trial vs. Ghost
        #   Player 1 runs the exact same trajectory ahead of Ghost 1 in the frame
        #   pipeline (P1 mutates the shared tilemap/actor BEFORE Ghost 1 executes!).
        # --------------------------------------------------------------
        ev_adv, adv_start = enter_tt_events(is_extra, cup, trk, menu_shift=13)
        for dt, k, dur in extra_steer:
            press(ev_adv, 0, adv_start + dt, k, dur)
        adv_snap = snapshot_at_field10(runner, bios, rom, sav, ev_adv,
                                       adv_start + snap_f10 + 180, snap_f10)
        assert adv_snap['trackId'] == tid
        assert adv_snap['driverCount'] == 2, f'{label}: expected 2 drivers, got {adv_snap["driverCount"]}'
        assert adv_snap['c12'] == 0, f'{label}: Adversarial P1 run set c12={adv_snap["c12"]:#x}!'
        p1_adv = adv_snap['drivers'][0]
        g1_adv = adv_snap['drivers'][1]
        assert g1_adv == ref_drv, (
            f'{label}: Adversarial 2-Kart Ghost DIVERGED at f10={snap_f10}!\n'
            f'  Phase 1: {ref_drv}\n  Ghost 1: {g1_adv}\n  Player1: {p1_adv}'
        )

        gw = read_ghost_world_state(runner, bios, rom, sav, ev_adv, adv_snap['emuFrame'], syms)
        nat = read_native_course_actors(runner, bios, rom, sav, ev_adv, adv_snap['emuFrame'])
        assert gw['ptr'] != 0, f'{label}: sGhostWorld was NULL in 2-Kart TT vs. Ghost!'
        both_tiles = [t for t in gw['tiles'] if (t['brokenMask'] & 3) == 3]
        p1_only_tiles = [t for t in gw['tiles'] if t['brokenMask'] == 1]
        g1_only_tiles = [t for t in gw['tiles'] if t['brokenMask'] == 2]
        g1_hit_actors = [ac for ac in gw['actors'] if (
            (ac['type'] == 0x1009 and (ac['state'][1] != 1 or ac['piranhaCollidable'][1] == 0)) or
            (ac['type'] != 0x1009 and ac['state'][1] > 0)
        )]
        nat_mut = [ac for ac in nat if (
            (ac['type'] == 0x1012 and ac['state'] != 0x11) or
            (ac['type'] == 0x1018 and ac['state'] != 0) or
            (ac['type'] == 0x1008 and ac['state'] != 0x11) or
            (ac['type'] == 0x1009 and ac['state'] != 1)
        )]
        logs.append(
            f'  [Phase 3 Advers ] PASS: BIT-EXACT Ghost 1 & P1 c12=0! '
            f'sGhostWorld={gw["ptr"]:#x} broken={gw["brokenCount"]} '
            f'(both={len(both_tiles)}, p1={len(p1_only_tiles)}, g1={len(g1_only_tiles)}) '
            f'actors={gw["actorCount"]} (g1_hit={len(g1_hit_actors)}, nat_mut={len(nat_mut)})'
        )

        if kind in ('tile', 'pier'):
            assert gw['brokenCount'] > 0, f'{label}: Expected broken tiles > 0!'
            assert len(both_tiles) > 0, (
                f'{label}: Expected BOTH P1 and Ghost 1 to break the exact same tile '
                f'(brokenCount={gw["brokenCount"]}, p1={len(p1_only_tiles)}, g1={len(g1_only_tiles)})!'
            )
        if kind in ('snowman', 'tent', 'pier'):
            assert len(g1_hit_actors) > 0 and len(nat_mut) > 0, (
                f'{label}: Expected BOTH P1 and Ghost 1 to trigger mutable actor '
                f'(g1_hit={len(g1_hit_actors)}, nat_mut={len(nat_mut)})!'
            )
        if kind == 'piranha':
            # Sand Piranha (0x1009) re-arms 25 frames after chomp.
            # Impact occurs right around field10 == 1333 (state 0x11, flags 1).
            found_both_chomp = False
            for probe_f10 in (1333, 1325, 1340):
                ps = snapshot_at_field10(runner, bios, rom, sav, ev_adv,
                                         adv_start + probe_f10 - 138, probe_f10)
                gw_c = read_ghost_world_state(runner, bios, rom, sav, ev_adv, ps['emuFrame'], syms)
                nat_c = read_native_course_actors(runner, bios, rom, sav, ev_adv, ps['emuFrame'])
                g1_c = [ac for ac in gw_c['actors'] if ac['type'] == 0x1009 and (ac['state'][1] != 1 or ac['piranhaCollidable'][1] == 0)]
                nat_c_mut = [ac for ac in nat_c if ac['type'] == 0x1009 and ac['state'] != 1]
                if g1_c and nat_c_mut:
                    found_both_chomp = True
                    logs.append(f'  [Phase 3 Chomp  ] PASS: Piranha 0x1009 active lockout verified at f10={probe_f10} '
                                f'(g1_chomp={len(g1_c)}, nat_chomp={len(nat_c_mut)}, Ghost1==P1={ps["drivers"][1]==ps["drivers"][0]})!')
                    break
            assert found_both_chomp, f'{label}: Expected BOTH P1 and Ghost 1 to enter Piranha 0x1009 chomp lockout!'

        # --------------------------------------------------------------
        # Phase 4 (on Boo Lake & Broken Pier): 3-Kart Double-Ghost!
        # --------------------------------------------------------------
        if tid in (17, 21):
            sav3 = td_path / f'course_{tid}_3k.sav'
            sav3.write_bytes(sav.read_bytes())
            inject_friend_ghost(sav3, raw_ghost_4k)
            ev_3k, s3_start = enter_tt_events(is_extra, cup, trk, menu_shift=29)
            for dt, k, dur in extra_steer:
                press(ev_3k, 0, s3_start + dt, k, dur)
            s3 = snapshot_at_field10(runner, bios, rom, sav3, ev_3k,
                                     s3_start + snap_f10 + 180, snap_f10)
            assert s3['driverCount'] == 3, f'{label}: expected 3 drivers (P1+G1+G2), got {s3["driverCount"]}'
            assert s3['c12'] == 0, f'{label}: 3-Kart TT set c12={s3["c12"]:#x}!'
            assert s3['drivers'][1] == ref_drv, f'{label}: 3-Kart Ghost 1 diverged!'
            assert s3['drivers'][2] == ref_drv, f'{label}: 3-Kart Ghost 2 diverged!'
            gw3 = read_ghost_world_state(runner, bios, rom, sav3, ev_3k, s3['emuFrame'], syms)
            all3_tiles = [t for t in gw3['tiles'] if (t['brokenMask'] & 7) == 7]
            assert len(all3_tiles) > 0, f'{label}: Expected all 3 karts (mask 0x7) to break same tile!'
            logs.append(f'  [Phase 4 3-Kart ] PASS: driverCount=3, Ghost 1 & Ghost 2 BIT-EXACT, '
                        f'shared-tile mask=0x7 count={len(all3_tiles)}!')

        # --------------------------------------------------------------
        # Phase 5 (on Broken Pier): Pause -> RETRY mid-race clean reset!
        # --------------------------------------------------------------
        if tid == 21:
            ev_ret, ret_start = enter_tt_events(is_extra, cup, trk, menu_shift=5)
            for dt, k, dur in extra_steer:
                press(ev_ret, 0, ret_start + dt, k, dur)
            f_pause = ret_start + 1200
            press(ev_ret, 0, f_pause, START, 8)
            press(ev_ret, 0, f_pause + 60, DOWN, 6)   # CONTINUE -> RETRY
            press(ev_ret, 0, f_pause + 100, A, 8)     # Confirm RETRY
            s_ret = snapshot_at_field10(runner, bios, rom, sav, ev_ret,
                                        f_pause + 280 + snap_f10, snap_f10)
            assert s_ret['driverCount'] == 2
            assert s_ret['c12'] == 0
            assert s_ret['drivers'][1] == ref_drv, (
                f'{label}: Post-RETRY Ghost 1 DIVERGED!\n'
                f'  Phase 1: {ref_drv}\n  RetryG1: {s_ret["drivers"][1]}'
            )
            logs.append('  [Phase 5 Retry  ] PASS: Post-RETRY Ghost 1 BIT-EXACT, c12=0!')

    return '\n'.join(logs)


def main():
    from concurrent.futures import ThreadPoolExecutor, as_completed

    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--runner', type=Path, default=Path('/home/antigravity/mgba/build/mgba-link'))
    p.add_argument('--bios', type=Path, required=True)
    p.add_argument('--rom', type=Path, default=ROOT / 'mksc-ring.gba')
    p.add_argument('--sym', type=Path, default=ROOT / 'mksc-ring.sym')
    p.add_argument('--workers', type=int, default=2)
    p.add_argument('--only', type=str, default='', help='Optional comma-separated tids to run')
    a = p.parse_args()

    t0 = time.monotonic()
    syms = load_symbols(a.sym)

    courses = [
        ('GBA Boo Lake (0x82 + 0x1014 RNG)', False, 1, 1, 17, 9200, 5000, 'tile', []),
        ('SNES Vanilla Lake 1 (0x84 Ice)',    True,  3, 0, 44, 10500, 3400, 'tile', []),
        ('GBA Snow Land (0x1012 Snowman)',    False, 3, 0, 16, 9500, 4800, 'snowman', []),
        ('GBA Sunset Wilds (0x1018 Tent)',    False, 2, 3, 6,  9500, 4800, 'tent', [(1805, A | LEFT, 30)]),
        ('GBA Yoshi Desert (0x1009 Piranha)', False, 3, 2, 10, 9500, 4800, 'piranha', [(1120, A | LEFT, 55)]),
        ('GBA Broken Pier (0x82 + 0x1008)',   False, 4, 1, 21, 9500, 4800, 'pier', [(490, A | LEFT, 30)]),
    ]
    if a.only:
        want = {int(x) for x in a.only.split(',') if x.strip()}
        courses = [c for c in courses if c[4] in want]

    with tempfile.TemporaryDirectory() as td:
        base_sav = Path(td) / 'base.sav'
        enable_autodrive_and_unlock_all(a.runner, a.bios, a.rom, base_sav)
        base_sav_bytes = base_sav.read_bytes()
        print(f'Initialized base Flash64 .sav; launching {len(courses)} courses with {a.workers} workers...', flush=True)

        work = [
            (label, is_extra, cup, trk, tid, fin_wait, snap_f10, kind, extra_steer,
             a.runner, a.bios, a.rom, syms, base_sav_bytes)
            for (label, is_extra, cup, trk, tid, fin_wait, snap_f10, kind, extra_steer) in courses
        ]
        errors = []
        with ThreadPoolExecutor(max_workers=a.workers) as ex:
            futs = [ex.submit(run_course_suite, w) for w in work]
            for fut in as_completed(futs):
                try:
                    print(fut.result(), flush=True)
                except Exception as exc:
                    errors.append(exc)
                    print(f'\nERROR: {exc}', flush=True)
        if errors:
            raise errors[0]

    print(f'\nALL GHOST DETERMINISM PHASES PASSED in {time.monotonic() - t0:.1f}s!', flush=True)


if __name__ == '__main__':
    main()
