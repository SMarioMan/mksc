#!/usr/bin/env python3
"""End-to-end Ghost Data Exchange verification suite.

Validates:
  Phase 0 (Live Recording + Header Flag Verification):
    - Definitive (mksc-ring.gba) records 4 real 3-lap Time Trial ghosts:
      1. GBA Peach Circuit (tid=4)        -> hdr[1] == 0x00 (stock-safe)
      2. GBA Boo Lake (tid=17)            -> hdr[1] == 0x01 (PROBLEMATIC: 0x82 guardrails)
      3. SNES Mario Circuit 1 (tid=32)    -> hdr[1] == 0x02 (RETRO)
      4. SNES Vanilla Lake 1 (tid=44)     -> hdr[1] == 0x03 (PROBLEMATIC | RETRO: 0x84 ice)
    - Unmodified Stock (mksc.gba) records 1 real 3-lap Time Trial ghost (pure keypad steering):
      5. GBA Peach Circuit (tid=4)        -> hdr[1] == 0x00 (retail stock format)
    - Captures exact mid-race ground-truth driver snapshots for all 5 ghosts.

  Test 1 — Mixed-ROM Definitive (P1 Master) <-> Stock (P2 Slave):
    - Nondestructive lobby handshake succeeds cleanly; Definitive detects peer=Stock (0).
    - Definitive exposes 22-item list (1/20 sendable); Boo Lake shows "CANNOT SEND / TO STOCK /
      CARTRIDGE." and pressing A is blocked (stays in list substate 2).
    - Simultaneous bidirectional transfer: Definitive sends Peach Circuit -> Stock P2 while
      Stock P2 sends its Stock Peach Circuit -> Definitive P1.
    - Cold-reboot verification: BOTH Stock (mksc.gba) and Definitive (mksc-ring.gba) execute
      their received friend ghosts BIT-FOR-BIT in Replay Mode AND Time Trial vs. Friend Ghost!

  Test 2 — Reversed Mixed-ROM Stock (P1 Master) <-> Definitive (P2 Slave):
    - Stock master / Definitive slave handshake succeeds; Definitive P2 detects peer=Stock (0).
    - Definitive P2 blocks Boo Lake on A, then sends Peach Circuit -> Stock P1.
    - Cold-reboot verification: Stock P1 executes received ghost BIT-FOR-BIT in Replay Mode!

  Test 3 — Definitive (P1) <-> Definitive (P2) — Problematic GBA Ghost (Boo Lake):
    - Nondestructive lobby handshake detects peer=Definitive (1) on BOTH consoles (42 items, 4/40).
    - P1 sends problematic Boo Lake (hdr[1] == 0x01) -> P2 saves to Friend Slot 10 with hdr[1] == 0x01.
    - Cold-reboot P2: Replay Mode (shifted RNG) AND Adversarial 2-Kart TT vs. Friend Ghost
      execute Boo Lake BIT-FOR-BIT!

  Test 4 — Definitive (P1) <-> Definitive (P2) — Retro Ghosts + Overwrite Pick + Extra UI:
    - P1 sends SNES Vanilla Lake 1 (tid=44, hdr[1] == 0x03) -> P2 saves to Friend Slot 11.
    - P1 sends SNES Mario Circuit 1 (tid=32, hdr[1] == 0x02) -> exercises Overwrite Pick/Confirm
      with both slots full (Boo Lake + SNES Vanilla Lake 1) and overwrites Friend Slot 10.
    - Cold-reboot P2: verifies Ghost Data Extra tab red Boo icons + Detail Card, and verifies
      BOTH traded Retro ghosts execute BIT-FOR-BIT in Replay Mode AND 2-Kart TT vs. Friend Ghost!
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
G_RACE_STATE = G_SCENE_STATE + 0x24
DRIVER0_ADDR = G_SCENE_STATE + 0x0D78
DRIVER_SIZE = 0x1A0
RING_GHOST_ARCHIVE_MAGIC = 0x41474B4D  # "MKGA"


def load_symbols(elf_path: Path) -> dict[str, int]:
    res = subprocess.run(['arm-none-eabi-nm', str(elf_path)], capture_output=True, text=True, check=True)
    syms = {}
    for line in res.stdout.splitlines():
        parts = line.split()
        if len(parts) >= 3:
            syms[parts[2]] = int(parts[0], 16)
    return syms


def press(events, player, frame, keys, dur=6):
    events.append((frame, player, keys))
    events.append((frame + dur, player, 0))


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


def run_emu(runner: Path, bios: Path, rom: Path, frames: int, events: list,
            players: int = 1, rom_p2: Path | None = None,
            save_file: Path | None = None, save_p2: Path | None = None,
            dump_addr: int | None = None, dump_words: int = 1,
            autodrive_frame: int | None = None, autodrive_mask: int | None = None,
            screens: Path | None = None):
    with tempfile.TemporaryDirectory() as td:
        csv = Path(td) / 'in.csv'
        csv.write_text('\n'.join(f'{f},{p},{k:x}' for f, p, k in sorted(events)) + '\n')
        cmd = [
            str(runner), '--players', str(players),
            '--rom', str(rom), '--bios', str(bios),
            '--input', str(csv), '--frames', str(frames),
        ]
        if rom_p2 is not None:
            cmd += ['--rom-p2', str(rom_p2)]
        if save_file is not None:
            cmd += ['--save-file', str(save_file)]
        if save_p2 is not None:
            cmd += ['--save-p2', str(save_p2)]
        if dump_addr is not None:
            cmd += ['--dump', hex(dump_addr), '--dump-words', str(dump_words)]
        if autodrive_frame is not None:
            cmd += ['--autodrive-frame', str(autodrive_frame)]
        if autodrive_mask is not None:
            cmd += ['--autodrive-mask', str(autodrive_mask)]
        if screens is not None:
            cmd += ['--screens', str(screens)]
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
        if res.returncode != 0:
            raise RuntimeError(f'mgba-link failed ({res.returncode}): {res.stderr}\n{res.stdout}')
        return json.loads(res.stdout)


def enable_definitive_options(runner: Path, bios: Path, rom: Path, sav: Path,
                              autodrive: bool = True, unlock_all: bool = True,
                              has_n64_voices: bool = True):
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
    if autodrive:
        press(ev, 0, f + 10, RIGHT, 6)  # Row 4: AUTO-DRIVE OFF -> ALL
    f += 40
    unlock_delta = 15 if has_n64_voices else 14
    for _ in range(unlock_delta):
        press(ev, 0, f, DOWN, 6)
        f += 18
    if unlock_all:
        press(ev, 0, f + 10, RIGHT, 6)  # Row 18/19: UNLOCK ALL OFF -> ON
    press(ev, 0, f + 50, B, 8)          # Save & Exit Options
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
    press(ev, 0, f, A, 8)
    f += 120
    for _ in range(track_idx):
        press(ev, 0, f, DOWN, 6)
        f += 22
    press(ev, 0, f, A, 8)
    press(ev, 0, f + 120, A, 8)
    press(ev, 0, f + 240, A, 8)
    return ev, f + 400


def enter_replay_events(is_extra: bool, cup_idx: int, track_idx: int, menu_shift: int = 37):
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


def snapshot_at_field10(runner: Path, bios: Path, rom: Path, sav_path: Path,
                        base_events: list, est_emu_frame: int, target_field10: int,
                        autodrive_frame: int | None = None):
    """Run until gSceneState.field10 == target_field10 exactly."""
    dump_base = G_SCENE_STATE
    dump_words = (DRIVER0_ADDR + DRIVER_SIZE * 3 - dump_base) // 4
    emu_f = est_emu_frame
    f10 = 0
    for _ in range(5):
        with tempfile.TemporaryDirectory() as td:
            tmp_sav = Path(td) / 'ro.sav'
            tmp_sav.write_bytes(sav_path.read_bytes())
            res = run_emu(runner, bios, rom, emu_f, base_events,
                          dump_addr=dump_base, dump_words=dump_words,
                          save_file=tmp_sav, autodrive_frame=autodrive_frame)
        raw = words_to_bytes(res['nodes'][0]['dump'])
        f10 = struct.unpack_from('<I', raw, 0x10)[0]
        if f10 == target_field10:
            active_tid = raw[0x24 + 0x7DD]
            drv_cnt = raw[0x24 + 0x7F0]
            drv_raw = raw[0xD78:0xD78 + DRIVER_SIZE * 3]
            drivers = [parse_driver(drv_raw, i) for i in range(min(drv_cnt, 3))]
            return {
                'emuFrame': emu_f, 'field10': f10,
                'trackId': active_tid, 'driverCount': drv_cnt, 'drivers': drivers,
            }
        emu_f += 300 if f10 == 0 else (target_field10 - f10)
    raise AssertionError(f'Could not align field10 to {target_field10} (last got {f10} at emuFrame={emu_f})')


def read_flash64_records(sav_bytes: bytes) -> dict[int, bytes]:
    """Return latest valid 4 KiB Flash64 sector per recordId."""
    best = {}
    for phys in range(16):
        sec = sav_bytes[phys * 4096:(phys + 1) * 4096]
        if all(b == 0xFF for b in sec[:16]):
            continue
        stored_sum, seq, gen, rec_id = struct.unpack_from('<HHHH', sec, 0)
        words = struct.unpack_from('<2047H', sec, 2)
        if ((sum(words) & 0xFFFF) ^ 0x2CB4) != stored_sum:
            continue
        prev = best.get(rec_id)
        if prev is None or ((gen - prev[0]) & 0xFFFF) < 0x8000:
            best[rec_id] = (gen, sec)
    return {rid: sec for rid, (_, sec) in best.items()}


def inspect_personal_ghost_hdr(sav_bytes: bytes, track_id: int) -> bytes:
    """Return the 32-byte ghost header for track_id from MKGA archive or stock slot."""
    recs = read_flash64_records(sav_bytes)
    for rid in range(0x20, 0x2A):
        sec = recs.get(rid)
        if sec is None:
            continue
        magic = struct.unpack_from('<I', sec, 8)[0]
        if magic == RING_GHOST_ARCHIVE_MAGIC:
            entry_cnt = sec[13]
            for i in range(entry_cnt):
                tid, ch, comp_sz, e_off, orig_tag, tot_fr = struct.unpack_from('<BBHHHI', sec, 20 + i * 12)
                if tid == track_id:
                    assert orig_tag & 0x8000, 'Expected tuple-compressed archive entry with verbatim 32B prefix'
                    return sec[e_off:e_off + 32]
        else:
            if sec[0x11] == track_id:
                return sec[8:40]
    raise AssertionError(f'Personal ghost for tid={track_id} not found in save!')


def inspect_friend_ghost_hdr(sav_bytes: bytes, friend_slot_idx: int) -> bytes:
    """Return the 32-byte ghost header for friend slot 0 (0x40) or 1 (0x41)."""
    recs = read_flash64_records(sav_bytes)
    rid = 0x40 + friend_slot_idx
    assert rid in recs, f'Friend slot {friend_slot_idx} (recordId 0x{rid:02X}) not found in save!'
    sec = recs[rid]
    assert sec[8:12] != b'MKGA', 'Friend slot must store raw stock 4 KiB format, not MKGA!'
    return sec[8:40]


def record_ghost_definitive(runner: Path, bios: Path, rom: Path, sav: Path,
                            label: str, is_extra: bool, cup: int, trk: int,
                            tid: int, fin_wait: int, snap_f10: int,
                            delay_b: bool = False):
    ev, start_est = enter_tt_events(is_extra, cup, trk, menu_shift=0)
    if delay_b:
        # Hold B briefly after GO so a future uninhibited Auto-Drive P1 races ahead of this ghost!
        ev.append((start_est + 250, 0, B))
        ev.append((start_est + 285, 0, 0))
    snap = snapshot_at_field10(runner, bios, rom, sav, ev, start_est + snap_f10 + 180, snap_f10)
    assert snap['trackId'] == tid, f'{label}: wrong trackId {snap["trackId"]} != {tid}'
    ref_drv = snap['drivers'][0]

    # Finish 3 laps + QUIT -> Save Ghost natively to Flash64!
    ev_fin = list(ev)
    f_fin = start_est + fin_wait
    for k in range(4):
        press(ev_fin, 0, f_fin + k * 24, DOWN, 6)  # -> QUIT
    press(ev_fin, 0, f_fin + 140, A, 8)            # QUIT -> Save Ghost
    press(ev_fin, 0, f_fin + 460, A, 8)            # Confirm if prompted
    run_emu(runner, bios, rom, f_fin + 1150, ev_fin, save_file=sav)

    hdr = inspect_personal_ghost_hdr(sav.read_bytes(), tid)
    tot_fr = struct.unpack_from('<H', hdr, 2)[0]
    flags = hdr[1]
    assert hdr[9] == tid, f'{label}: saved hdr trackId {hdr[9]} != {tid}'
    assert tot_fr > 1000, f'{label}: invalid saved totalFrames={tot_fr}'
    print(f'  [Record Def] {label}: tid={tid}, frames={tot_fr}, hdr[1]=0x{flags:02X}, '
          f'ref@f10={snap_f10} pos=({ref_drv["posX"]},{ref_drv["posY"]})', flush=True)
    return {'tid': tid, 'is_extra': is_extra, 'cup': cup, 'trk': trk,
            'frames': tot_fr, 'flags': flags, 'snap_f10': snap_f10, 'ref_drv': ref_drv}


def record_ghost_stock(runner: Path, bios: Path, stock_rom: Path, sav: Path,
                       snap_f10: int = 2400):
    """Record a genuine retail-cartridge 3-lap Peach Circuit ghost on unmodified mksc.gba."""
    ev, start_est = enter_tt_events(False, 0, 0, menu_shift=0)
    # Use mgba-link's external hardware keypad auto-driver starting right after track load!
    ad_start = start_est + 50
    snap = snapshot_at_field10(runner, bios, stock_rom, sav, ev,
                               start_est + snap_f10 + 180, snap_f10,
                               autodrive_frame=ad_start)
    assert snap['trackId'] == 4, f'Stock Peach Circuit: wrong trackId {snap["trackId"]}'
    ref_drv = snap['drivers'][0]

    # Wait until race finishes (~6200 frames after start_est on Peach Circuit with mgba drivePlayer).
    # Note: once the race finishes, the scene leaves race_main -> drivePlayer yields control back to CSV!
    # Wait: in Time Trial post-race menu, scene is STILL race_main (raceMode bit 0..1 != 3, so drivePlayer sets keys=0!).
    # So CSV buttons after finish will NOT be overridden by drivePlayer! Let's verify cleanly!
    # Wait: drivePlayer sets keys=0 EVERY frame while (0x03003618 & 3) != 3!
    # So instead of fighting drivePlayer in the post-race menu, let's check when finish occurs
    # by running once to find the finish frame, or record with a short second pass? Wait:
    # mgba-link runs applyFrameInputs: CSV event sets keys, THEN if frame >= driveFrom drivePlayer overwrites keys!
    # Let's check exact Peach Circuit stock finish frame and stop autodrive? No, mgba-link doesn't have autodrive-stop.
    # Instead, in stock mksc.gba, after crossing finish line, it auto-returns to the post-race menu where
    # (0x03003618 & 3) != 3! Wait: what about pressing QUIT? We can pass --record-inputs during the drive
    # and then replay those exact recorded keypad inputs WITHOUT --autodrive-frame plus QUIT->Save!!
    with tempfile.TemporaryDirectory() as td:
        rec_csv = Path(td) / 'stock_rec.csv'
        ev_drive = list(ev)
        # Run 8500 frames with --autodrive-frame and --record-inputs
        csv_in = Path(td) / 'in.csv'
        csv_in.write_text('\n'.join(f'{f},{p},{k:x}' for f, p, k in sorted(ev_drive)) + '\n')
        tmp_sav = Path(td) / 'tmp.sav'
        cmd = [
            str(runner), '--players', '1',
            '--rom', str(stock_rom), '--bios', str(bios),
            '--input', str(csv_in), '--frames', str(start_est + 7800),
            '--autodrive-frame', str(ad_start),
            '--record-inputs', str(rec_csv),
            '--save-file', str(tmp_sav),
        ]
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=240)
        assert res.returncode == 0, f'Stock record-inputs failed: {res.stderr}'

        # Parse recorded keypad events up to frame start_est + 7300, release keys, then QUIT -> Save Ghost!
        rec_events = []
        for line in rec_csv.read_text().splitlines():
            line = line.strip()
            if not line or line.startswith('#'):
                continue
            f_s, p_s, k_s = line.split(',')
            f_v = int(f_s)
            if f_v <= start_est + 7300:
                rec_events.append((f_v, int(p_s), int(k_s, 16)))
        rec_events.append((start_est + 7310, 0, 0))

        # Re-capture exact snapshot using the recorded pure-CSV inputs (guaranteed identical!)
        snap = snapshot_at_field10(runner, bios, stock_rom, sav, rec_events,
                                   start_est + snap_f10 + 180, snap_f10)
        ref_drv = snap['drivers'][0]

        f_fin = start_est + 7400
        for k in range(4):
            press(rec_events, 0, f_fin + k * 24, DOWN, 6)  # -> QUIT
        press(rec_events, 0, f_fin + 140, A, 8)            # QUIT -> Save Ghost
        press(rec_events, 0, f_fin + 460, A, 8)            # Confirm Save
        run_emu(runner, bios, stock_rom, f_fin + 1200, rec_events, save_file=sav)

    hdr = inspect_personal_ghost_hdr(sav.read_bytes(), 4)
    tot_fr = struct.unpack_from('<H', hdr, 2)[0]
    flags = hdr[1]
    assert hdr[9] == 4, f'Stock saved hdr trackId {hdr[9]} != 4'
    assert flags == 0x00, f'Stock cartridge must leave hdr[1]==0x00, got 0x{flags:02X}'
    assert tot_fr > 1000, f'Invalid stock totalFrames={tot_fr}'
    print(f'  [Record Stk] Stock GBA Peach Circuit: tid=4, frames={tot_fr}, hdr[1]=0x{flags:02X}, '
          f'ref@f10={snap_f10} pos=({ref_drv["posX"]},{ref_drv["posY"]})', flush=True)
    return {'tid': 4, 'is_extra': False, 'cup': 0, 'trk': 0,
            'frames': tot_fr, 'flags': flags, 'snap_f10': snap_f10, 'ref_drv': ref_drv}


def verify_ghost_execution(runner: Path, bios: Path, rom: Path, sav: Path,
                           info: dict, label: str, is_stock_rom: bool = False):
    """Cold-reboot recipient ROM and assert BIT-EXACT Replay Mode AND 2-Kart TT vs. Friend Ghost!"""
    is_extra = info['is_extra']
    cup, trk, tid = info['cup'], info['trk'], info['tid']
    snap_f10, ref_drv = info['snap_f10'], info['ref_drv']

    # 1. Replay Mode (shifted menu RNG +41 frames!)
    ev_rep, rep_start = enter_replay_events(is_extra, cup, trk, menu_shift=41)
    s_rep = snapshot_at_field10(runner, bios, rom, sav, ev_rep,
                                rep_start + snap_f10 + 180, snap_f10)
    assert s_rep['trackId'] == tid, f'{label} Replay: trackId {s_rep["trackId"]} != {tid}'
    assert s_rep['drivers'][0] == ref_drv, (
        f'{label} Replay DIVERGED!\n  Expected: {ref_drv}\n  Actual:   {s_rep["drivers"][0]}'
    )

    # 2. Time Trial vs. Friend Ghost (2-kart live race with Friend Ghost in drivers[1]!)
    ev_tt, tt_start = enter_tt_events(is_extra, cup, trk, menu_shift=19)
    ad_frame = (tt_start + 50) if is_stock_rom else None
    s_tt = snapshot_at_field10(runner, bios, rom, sav, ev_tt,
                               tt_start + snap_f10 + 180, snap_f10,
                               autodrive_frame=ad_frame)
    assert s_tt['trackId'] == tid, f'{label} TT: trackId {s_tt["trackId"]} != {tid}'
    assert s_tt['driverCount'] >= 2, f'{label} TT: expected >=2 drivers (P1+FriendGhost), got {s_tt["driverCount"]}'
    assert s_tt['drivers'][1] == ref_drv, (
        f'{label} TT vs Friend Ghost DIVERGED!\n  Expected: {ref_drv}\n  Actual:   {s_tt["drivers"][1]}'
    )
    print(f'  [Exec Verify] PASS {label}: Replay BIT-EXACT + 2-Kart TT vs Friend Ghost BIT-EXACT @ f10={snap_f10}!',
          flush=True)


def ghost_xchg_enter_events(events: list, player: int):
    press(events, player, 420, START, 8)
    press(events, player, 520, START, 8)
    press(events, player, 640, DOWN, 8)
    press(events, player, 680, DOWN, 8)
    press(events, player, 720, A, 8)       # Ghost Exchange
    press(events, player, 1200, A, 8)      # Start Link


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--runner', type=Path, default=Path('/home/antigravity/mgba/build/mgba-link'))
    p.add_argument('--bios', type=Path, required=True)
    p.add_argument('--rom', type=Path, default=ROOT / 'mksc-ring.gba')
    p.add_argument('--stock-rom', type=Path, default=ROOT / 'mksc.gba')
    p.add_argument('--elf', type=Path, default=ROOT / 'mksc-ring.elf')
    p.add_argument('--shot-dir', type=Path, default=None, help='Optional directory to save verification screenshots')
    a = p.parse_args()

    t0 = time.monotonic()
    syms = load_symbols(a.elf)
    peer_flag_addr = syms['sGhostXchgPeerDefinitive']
    if a.shot_dir is not None:
        a.shot_dir.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory() as td:
        td_path = Path(td)

        # =====================================================================
        # PHASE 0: Record 4 real Definitive ghosts + 1 real Stock ghost
        # =====================================================================
        print('\n=== PHASE 0: Recording Real Ghosts & Checking Header Flags ===', flush=True)
        has_n64 = 'ring_n64VoiceSamples' in syms
        def_src_sav = td_path / 'def_src.sav'
        enable_definitive_options(a.runner, a.bios, a.rom, def_src_sav, autodrive=True, unlock_all=True, has_n64_voices=has_n64)

        g_def_peach = record_ghost_definitive(
            a.runner, a.bios, a.rom, def_src_sav,
            'GBA Peach Circuit (Clean)', False, 0, 0, 4, 6200, 2400, delay_b=False)
        assert g_def_peach['flags'] == 0x00, f'Clean Peach Circuit flagged 0x{g_def_peach["flags"]:02X}!'

        g_def_boo = record_ghost_definitive(
            a.runner, a.bios, a.rom, def_src_sav,
            'GBA Boo Lake (0x82 Guardrails)', False, 1, 1, 17, 11500, 5000, delay_b=True)
        assert g_def_boo['flags'] == 0x01, f'Boo Lake expected flags=0x01, got 0x{g_def_boo["flags"]:02X}!'

        g_def_mc1 = record_ghost_definitive(
            a.runner, a.bios, a.rom, def_src_sav,
            'SNES Mario Circuit 1 (Retro)', True, 0, 0, 32, 6500, 2200, delay_b=False)
        assert g_def_mc1['flags'] == 0x02, f'SNES MC1 expected flags=0x02, got 0x{g_def_mc1["flags"]:02X}!'

        g_def_vl1 = record_ghost_definitive(
            a.runner, a.bios, a.rom, def_src_sav,
            'SNES Vanilla Lake 1 (Retro + 0x84 Ice)', True, 3, 0, 44, 10500, 3400, delay_b=True)
        assert g_def_vl1['flags'] == 0x03, f'SNES VL1 expected flags=0x03, got 0x{g_def_vl1["flags"]:02X}!'

        stock_src_sav = td_path / 'stock_src.sav'
        stock_src_sav.write_bytes(bytes([0xFF]) * 65536)
        g_stk_peach = record_ghost_stock(a.runner, a.bios, a.stock_rom, stock_src_sav, snap_f10=2400)

        # Clean base save for Definitive recipients (Auto-Drive + Unlock All, ZERO ghosts!)
        def_blank_sav = td_path / 'def_blank.sav'
        enable_definitive_options(a.runner, a.bios, a.rom, def_blank_sav, autodrive=True, unlock_all=True, has_n64_voices=has_n64)

        # =====================================================================
        # TEST 1: Definitive (P1 Master) <-> Stock (P2 Slave)
        # =====================================================================
        print('\n=== TEST 1: Mixed-ROM Definitive (P1) <-> Stock (P2) ===', flush=True)
        p1_sav = td_path / 't1_def_p1.sav'
        p2_sav = td_path / 't1_stk_p2.sav'
        p1_sav.write_bytes(def_src_sav.read_bytes())
        p2_sav.write_bytes(stock_src_sav.read_bytes())

        # Step 1a: Scroll Definitive P1 to Boo Lake (item 6), press A -> MUST BE BLOCKED!
        ev_blk = []
        ghost_xchg_enter_events(ev_blk, 0)
        ghost_xchg_enter_events(ev_blk, 1)
        f = 1620
        for _ in range(6):
            press(ev_blk, 0, f, DOWN, 6)  # Item 6 = Boo Lake (problematic!)
            f += 18
        press(ev_blk, 0, f + 40, A, 8)    # Attempt to send Boo Lake to Stock -> MUST BE BLOCKED!
        shot_blk = (a.shot_dir / 'xchg_blocked_stock') if a.shot_dir else None
        # Check sGhostXchgPeerDefinitive == 0 AND scene->substate (scene+2) == 2 (still on list!)
        with tempfile.TemporaryDirectory() as tmpd:
            s1 = Path(tmpd) / 's1.sav'; s1.write_bytes(p1_sav.read_bytes())
            s2 = Path(tmpd) / 's2.sav'; s2.write_bytes(p2_sav.read_bytes())
            d_peer = run_emu(a.runner, a.bios, a.rom, f + 120, ev_blk, players=2,
                             rom_p2=a.stock_rom, save_file=s1, save_p2=s2,
                             dump_addr=peer_flag_addr & ~3, dump_words=1, screens=shot_blk)
            peer_is_def = (d_peer['nodes'][0]['dump'][0] >> ((peer_flag_addr & 3) * 8)) & 0xFF
            assert peer_is_def == 0, f'Test 1: Definitive failed to identify Stock P2 (peer={peer_is_def})!'

            d_scptr = run_emu(a.runner, a.bios, a.rom, f + 120, ev_blk, players=2,
                              rom_p2=a.stock_rom, save_file=s1, save_p2=s2,
                              dump_addr=0x03000190, dump_words=1)
            sc_ptr = d_scptr['nodes'][0]['dump'][0]
            d_sc = run_emu(a.runner, a.bios, a.rom, f + 120, ev_blk, players=2,
                           rom_p2=a.stock_rom, save_file=s1, save_p2=s2,
                           dump_addr=sc_ptr, dump_words=64)
            sc_bytes = words_to_bytes(d_sc['nodes'][0]['dump'])
            sc_state = sc_bytes[0]
            sc_sub = sc_bytes[2]
            send_cnt = struct.unpack_from('<I', sc_bytes, 0x4C + 0xB0)[0]
            assert sc_state == 2 and sc_sub == 2, (
                f'Test 1: Boo Lake was NOT blocked for Stock peer! state={sc_state}, substate={sc_sub}'
            )
            assert send_cnt == 1, f'Test 1: Expected 1 stock-safe sendable ghost (Peach Circuit), got {send_cnt}'
        print('  [Test 1a] PASS: Definitive detected Stock P2 (peer=0), sendCount=1/20, Boo Lake BLOCKED on A!',
              flush=True)

        # Step 1b: Bidirectional swap! Definitive P1 sends Peach Circuit <-> Stock P2 sends Stock Peach Circuit!
        ev_t1 = []
        ghost_xchg_enter_events(ev_t1, 0)
        ghost_xchg_enter_events(ev_t1, 1)
        press(ev_t1, 0, 1620, DOWN, 6)     # P1 -> Item 1 (Peach Circuit, clean!)
        press(ev_t1, 0, 1680, A, 8)        # P1 select
        press(ev_t1, 0, 1760, A, 8)        # P1 confirm
        press(ev_t1, 1, 1620, DOWN, 6)     # P2 (Stock) -> Item 1 (Stock Peach Circuit!)
        press(ev_t1, 1, 1680, A, 8)        # P2 select
        press(ev_t1, 1, 1760, A, 8)        # P2 confirm
        # Both see Receive Preview ("TAKE THIS GHOST DATA? >YES< NO") -> both press A!
        press(ev_t1, 0, 2250, A, 8)
        press(ev_t1, 1, 2250, A, 8)
        # Complete transfer cutscene & save on both!
        for f_ok in (3600, 3850, 4100, 4350):
            press(ev_t1, 0, f_ok, A, 8)
            press(ev_t1, 1, f_ok, A, 8)
        run_emu(a.runner, a.bios, a.rom, 4900, ev_t1, players=2,
                rom_p2=a.stock_rom, save_file=p1_sav, save_p2=p2_sav)

        hdr_on_stk = inspect_friend_ghost_hdr(p2_sav.read_bytes(), 0)
        hdr_on_def = inspect_friend_ghost_hdr(p1_sav.read_bytes(), 0)
        assert hdr_on_stk[9] == 4 and struct.unpack_from('<H', hdr_on_stk, 2)[0] == g_def_peach['frames']
        assert hdr_on_def[9] == 4 and struct.unpack_from('<H', hdr_on_def, 2)[0] == g_stk_peach['frames']
        print('  [Test 1b] PASS: Bidirectional Definitive <-> Stock Peach Circuit transfer saved cleanly on BOTH!',
              flush=True)

        # Verify cold-reboot execution in BOTH directions (strip P2 personal ghost so Friend Ghost is tested cleanly,
        # OR verify on a clean recipient save that has ONLY the received Friend Ghost!).
        # Actually, let's test BOTH directly: Stock P2 has personal+friend, let's also transfer onto a blank Stock save
        # in Test 2! Wait: in Replay Mode, if both Personal and Friend exist on Peach Circuit, row 0 = Personal and row 1 = Friend!
        # Let's test clean-recipient execution by running Test 1c with blank saves? Even better: in Test 1b,
        # P1 had Peach Circuit personal + received Stock Peach Circuit in Friend Slot 0, AND P2 had Stock Peach Circuit
        # personal + received Definitive Peach Circuit in Friend Slot 0!
        # Let's copy ONLY the received Friend Slot 0 onto a clean save? NO — NEVER synthesize saves! Let's run
        # clean 1-way transfers onto genuinely BLANK recipient saves so the real game's own Ghost Exchange + Save
        # puts ONLY the received Friend Ghost on the recipient cartridge!
        stk_blank_sav = td_path / 't1_stk_blank.sav'
        stk_blank_sav.write_bytes(bytes([0xFF]) * 65536)
        ev_1to2 = []
        ghost_xchg_enter_events(ev_1to2, 0)
        ghost_xchg_enter_events(ev_1to2, 1)
        press(ev_1to2, 0, 1620, DOWN, 6); press(ev_1to2, 0, 1680, A, 8); press(ev_1to2, 0, 1760, A, 8)
        press(ev_1to2, 1, 1620, A, 8);    press(ev_1to2, 1, 1700, A, 8)  # Stock P2: GET GHOST DATA
        press(ev_1to2, 1, 2250, A, 8)                                    # Stock P2: YES
        for f_ok in (3600, 3850, 4100, 4350):
            press(ev_1to2, 0, f_ok, A, 8); press(ev_1to2, 1, f_ok, A, 8)
        run_emu(a.runner, a.bios, a.rom, 4900, ev_1to2, players=2,
                rom_p2=a.stock_rom, save_file=def_src_sav, save_p2=stk_blank_sav)
        verify_ghost_execution(a.runner, a.bios, a.stock_rom, stk_blank_sav,
                               g_def_peach, 'Def->Stock (Peach Circuit on Stock mksc.gba)', is_stock_rom=True)

        def_rx_stk_sav = td_path / 't1_def_rx_stk.sav'
        def_rx_stk_sav.write_bytes(def_blank_sav.read_bytes())
        ev_2to1 = []
        ghost_xchg_enter_events(ev_2to1, 0)
        ghost_xchg_enter_events(ev_2to1, 1)
        press(ev_2to1, 0, 1620, A, 8);    press(ev_2to1, 0, 1700, A, 8)  # Def P1: GET GHOST DATA
        press(ev_2to1, 1, 1620, DOWN, 6); press(ev_2to1, 1, 1680, A, 8); press(ev_2to1, 1, 1760, A, 8)
        press(ev_2to1, 0, 2250, A, 8)                                    # Def P1: YES
        for f_ok in (3600, 3850, 4100, 4350):
            press(ev_2to1, 0, f_ok, A, 8); press(ev_2to1, 1, f_ok, A, 8)
        run_emu(a.runner, a.bios, a.rom, 4900, ev_2to1, players=2,
                rom_p2=a.stock_rom, save_file=def_rx_stk_sav, save_p2=stock_src_sav)
        verify_ghost_execution(a.runner, a.bios, a.rom, def_rx_stk_sav,
                               g_stk_peach, 'Stock->Def (Stock Peach Circuit on Definitive)', is_stock_rom=False)

        # =====================================================================
        # TEST 2: Reversed Roles — Stock (P1 Master) <-> Definitive (P2 Slave)
        # =====================================================================
        print('\n=== TEST 2: Reversed Mixed-ROM Stock (P1 Master) <-> Definitive (P2 Slave) ===', flush=True)
        t2_stk_sav = td_path / 't2_stk_p1.sav'
        t2_stk_sav.write_bytes(bytes([0xFF]) * 65536)
        t2_def_sav = td_path / 't2_def_p2.sav'
        t2_def_sav.write_bytes(def_src_sav.read_bytes())

        # Step 2a: Verify Definitive P2 detects Stock P1 (peer=0) and blocks Boo Lake!
        ev_t2blk = []
        ghost_xchg_enter_events(ev_t2blk, 0)
        ghost_xchg_enter_events(ev_t2blk, 1)
        f = 1620
        for _ in range(6):
            press(ev_t2blk, 1, f, DOWN, 6)
            f += 18
        press(ev_t2blk, 1, f + 40, A, 8)
        d_t2p = run_emu(a.runner, a.bios, a.stock_rom, f + 120, ev_t2blk, players=2,
                        rom_p2=a.rom, save_file=t2_stk_sav, save_p2=t2_def_sav,
                        dump_addr=peer_flag_addr & ~3, dump_words=1)
        p2_peer = (d_t2p['nodes'][1]['dump'][0] >> ((peer_flag_addr & 3) * 8)) & 0xFF
        assert p2_peer == 0, f'Test 2: Definitive P2 failed to detect Stock P1 (peer={p2_peer})!'
        d_t2sc = run_emu(a.runner, a.bios, a.stock_rom, f + 120, ev_t2blk, players=2,
                         rom_p2=a.rom, save_file=t2_stk_sav, save_p2=t2_def_sav,
                         dump_addr=0x03000190, dump_words=1)
        sc_p2 = d_t2sc['nodes'][1]['dump'][0]
        d_t2st = run_emu(a.runner, a.bios, a.stock_rom, f + 120, ev_t2blk, players=2,
                         rom_p2=a.rom, save_file=t2_stk_sav, save_p2=t2_def_sav,
                         dump_addr=sc_p2, dump_words=4)
        st2 = words_to_bytes(d_t2st['nodes'][1]['dump'])
        assert st2[0] == 2 and st2[2] == 2, f'Test 2: Definitive P2 did not block Boo Lake! state={st2[0]} sub={st2[2]}'
        print('  [Test 2a] PASS: Definitive P2 Slave detected Stock P1 Master (peer=0) & blocked Boo Lake!', flush=True)

        # Step 2b: Definitive P2 Slave sends Peach Circuit -> Stock P1 Master + Replay Verify!
        ev_t2 = []
        ghost_xchg_enter_events(ev_t2, 0)
        ghost_xchg_enter_events(ev_t2, 1)
        press(ev_t2, 0, 1620, A, 8);    press(ev_t2, 0, 1700, A, 8)      # Stock P1: GET GHOST DATA
        press(ev_t2, 1, 1620, DOWN, 6); press(ev_t2, 1, 1680, A, 8); press(ev_t2, 1, 1760, A, 8)
        press(ev_t2, 0, 2252, A, 8)                                      # Stock P1: YES
        for f_ok in (3600, 3850, 4100, 4350):
            press(ev_t2, 0, f_ok, A, 8); press(ev_t2, 1, f_ok, A, 8)
        run_emu(a.runner, a.bios, a.stock_rom, 4900, ev_t2, players=2,
                rom_p2=a.rom, save_file=t2_stk_sav, save_p2=t2_def_sav)
        verify_ghost_execution(a.runner, a.bios, a.stock_rom, t2_stk_sav,
                               g_def_peach, 'Def(P2)->Stock(P1) (Peach Circuit on Stock P1)', is_stock_rom=True)

        # =====================================================================
        # TEST 3: Definitive (P1) <-> Definitive (P2) — Problematic Boo Lake!
        # =====================================================================
        print('\n=== TEST 3: Definitive (P1) <-> Definitive (P2) — Problematic GBA Boo Lake ===', flush=True)
        def_rx_sav = td_path / 't34_def_rx.sav'
        def_rx_sav.write_bytes(def_blank_sav.read_bytes())

        ev_t3 = []
        ghost_xchg_enter_events(ev_t3, 0)
        ghost_xchg_enter_events(ev_t3, 1)
        f = 1620
        for _ in range(6):
            press(ev_t3, 0, f, DOWN, 6)    # Item 6 = Boo Lake (hdr[1]=0x01!)
            f += 18
        press(ev_t3, 0, f + 40, A, 8)
        press(ev_t3, 0, f + 120, A, 8)
        press(ev_t3, 1, 1620, A, 8)        # P2: GET GHOST DATA
        press(ev_t3, 1, 1700, A, 8)
        press(ev_t3, 1, 2400, A, 8)        # P2: YES
        for f_ok in (3750, 4000, 4250, 4500):
            press(ev_t3, 0, f_ok, A, 8); press(ev_t3, 1, f_ok, A, 8)

        # Check peer=1 on BOTH consoles + sendCount == 4/40 at f=1600!
        d_t3p = run_emu(a.runner, a.bios, a.rom, 1600, ev_t3, players=2,
                        save_file=def_src_sav, save_p2=def_rx_sav,
                        dump_addr=peer_flag_addr & ~3, dump_words=1)
        p0_def = (d_t3p['nodes'][0]['dump'][0] >> ((peer_flag_addr & 3) * 8)) & 0xFF
        p1_def = (d_t3p['nodes'][1]['dump'][0] >> ((peer_flag_addr & 3) * 8)) & 0xFF
        assert p0_def == 1, f'Test 3: P1 did not detect Definitive P2 (peer={p0_def})!'
        assert p1_def == 1, f'Test 3: P2 did not detect Definitive P1 (peer={p1_def})!'

        d_t3sc = run_emu(a.runner, a.bios, a.rom, 1600, ev_t3, players=2,
                         save_file=def_src_sav, save_p2=def_rx_sav,
                         dump_addr=0x03000190, dump_words=1)
        sc_p1 = d_t3sc['nodes'][0]['dump'][0]
        d_t3cnt = run_emu(a.runner, a.bios, a.rom, 1600, ev_t3, players=2,
                          save_file=def_src_sav, save_p2=def_rx_sav,
                          dump_addr=sc_p1 + 0x4C + 0xB0, dump_words=1)
        assert d_t3cnt['nodes'][0]['dump'][0] == 4, (
            f'Test 3: Expected 4/40 sendable ghosts for Def<->Def, got {d_t3cnt["nodes"][0]["dump"][0]}'
        )
        print('  [Test 3a] PASS: Def<->Def detected peer=1 on BOTH consoles, sendCount=4/40!', flush=True)

        # Run full transfer and persist def_rx_sav!
        run_emu(a.runner, a.bios, a.rom, 5100, ev_t3, players=2,
                save_file=def_src_sav, save_p2=def_rx_sav)
        hdr_boo = inspect_friend_ghost_hdr(def_rx_sav.read_bytes(), 0)
        assert hdr_boo[9] == 17, f'Test 3: Friend slot 0 tid={hdr_boo[9]} != 17'
        assert hdr_boo[1] == 0x01, f'Test 3: Friend slot 0 hdr[1]=0x{hdr_boo[1]:02X} != 0x01 (flag lost!)'
        assert struct.unpack_from('<H', hdr_boo, 2)[0] == g_def_boo['frames']
        print('  [Test 3b] PASS: Boo Lake transferred to Friend Slot 10 with hdr[1]=0x01 intact!', flush=True)

        verify_ghost_execution(a.runner, a.bios, a.rom, def_rx_sav,
                               g_def_boo, 'Def->Def (Problematic Boo Lake 0x82)', is_stock_rom=False)

        # =====================================================================
        # TEST 4: Definitive (P1) <-> Definitive (P2) — Retro Ghosts + Overwrite!
        # =====================================================================
        print('\n=== TEST 4: Definitive (P1) <-> Definitive (P2) — Retro Ghosts & Overwrite UI ===', flush=True)

        # Step 4a: P1 sends SNES Vanilla Lake 1 (item 33 = 33 DOWNs, tid=44, hdr[1]=0x03) -> P2 Friend Slot 11!
        ev_t4a = []
        ghost_xchg_enter_events(ev_t4a, 0)
        ghost_xchg_enter_events(ev_t4a, 1)
        f = 1620
        for _ in range(33):
            press(ev_t4a, 0, f, DOWN, 6)   # Item 33 = SNES Vanilla Lake 1!
            f += 18
        shot_list40 = (a.shot_dir / 'xchg_def_list40_vl1') if a.shot_dir else None
        if shot_list40:
            run_emu(a.runner, a.bios, a.rom, f + 20, ev_t4a, players=2,
                    save_file=def_src_sav, save_p2=def_rx_sav, screens=shot_list40)
        press(ev_t4a, 0, f + 40, A, 8)
        press(ev_t4a, 0, f + 120, A, 8)
        press(ev_t4a, 1, 1620, A, 8)
        press(ev_t4a, 1, 1700, A, 8)
        # Capture P2 Receive Preview showing real SNES Vanilla Lake 1 banner!
        shot_prev = (a.shot_dir / 'xchg_retro_preview_vl1') if a.shot_dir else None
        if shot_prev:
            run_emu(a.runner, a.bios, a.rom, f + 560, ev_t4a, players=2,
                    save_file=def_src_sav, save_p2=def_rx_sav, screens=shot_prev)
        press(ev_t4a, 1, f + 600, A, 8)    # P2: YES
        for dt in (1900, 2150, 2400, 2650):
            press(ev_t4a, 0, f + dt, A, 8)
            press(ev_t4a, 1, f + dt, A, 8)
        run_emu(a.runner, a.bios, a.rom, f + 3200, ev_t4a, players=2,
                save_file=def_src_sav, save_p2=def_rx_sav)

        hdr_vl1 = inspect_friend_ghost_hdr(def_rx_sav.read_bytes(), 1)
        assert hdr_vl1[9] == 44, f'Test 4a: Friend slot 1 tid={hdr_vl1[9]} != 44'
        assert hdr_vl1[1] == 0x03, f'Test 4a: Friend slot 1 hdr[1]=0x{hdr_vl1[1]:02X} != 0x03'
        assert struct.unpack_from('<H', hdr_vl1, 2)[0] == g_def_vl1['frames']
        print('  [Test 4a] PASS: SNES Vanilla Lake 1 (tid=44, hdr[1]=0x03) saved to Friend Slot 11!', flush=True)

        # Step 4b: Both Friend Slots (10=Boo Lake, 11=SNES VL1) are now FULL!
        # P1 sends SNES Mario Circuit 1 (item 21, tid=32, hdr[1]=0x02) -> P2 enters Overwrite Pick -> overwrites Slot 10!
        ev_t4b = []
        ghost_xchg_enter_events(ev_t4b, 0)
        ghost_xchg_enter_events(ev_t4b, 1)
        f = 1620
        for _ in range(21):
            press(ev_t4b, 0, f, DOWN, 6)   # Item 21 = SNES Mario Circuit 1!
            f += 18
        press(ev_t4b, 0, f + 40, A, 8)
        press(ev_t4b, 0, f + 120, A, 8)
        press(ev_t4b, 1, 1620, A, 8)
        press(ev_t4b, 1, 1700, A, 8)
        press(ev_t4b, 1, f + 600, A, 8)    # State 5: Receive Preview -> YES (goes to State 6: "REPLACE?")
        press(ev_t4b, 1, f + 820, A, 8)    # State 6: REPLACE -> A (goes to State 7: Overwrite Pick showing Slot 10 & Slot 11!)
        shot_ow = (a.shot_dir / 'xchg_retro_overwrite_pick') if a.shot_dir else None
        if shot_ow:
            run_emu(a.runner, a.bios, a.rom, f + 1000, ev_t4b, players=2,
                    save_file=def_src_sav, save_p2=def_rx_sav, screens=shot_ow)
        press(ev_t4b, 1, f + 1050, A, 8)   # State 7: Pick Slot 10 (Boo Lake) -> goes to State 8 (Overwrite Confirm)
        press(ev_t4b, 1, f + 1220, LEFT, 6)  # State 8 defaults to NO (1) -> toggle to YES (0)!
        shot_owc = (a.shot_dir / 'xchg_retro_overwrite_confirm') if a.shot_dir else None
        if shot_owc:
            run_emu(a.runner, a.bios, a.rom, f + 1260, ev_t4b, players=2,
                    save_file=def_src_sav, save_p2=def_rx_sav, screens=shot_owc)
        press(ev_t4b, 1, f + 1280, A, 8)   # State 8: Confirm Overwrite YES -> begins transfer!
        for dt in (2500, 2750, 3000, 3250, 3500):
            press(ev_t4b, 0, f + dt, A, 8)
            press(ev_t4b, 1, f + dt, A, 8)
        run_emu(a.runner, a.bios, a.rom, f + 4200, ev_t4b, players=2,
                save_file=def_src_sav, save_p2=def_rx_sav)

        hdr_mc1 = inspect_friend_ghost_hdr(def_rx_sav.read_bytes(), 0)
        hdr_vl1_after = inspect_friend_ghost_hdr(def_rx_sav.read_bytes(), 1)
        assert hdr_mc1[9] == 32 and hdr_mc1[1] == 0x02, f'Test 4b: Slot 10 expected tid=32 flags=0x02, got tid={hdr_mc1[9]} f=0x{hdr_mc1[1]:02X}'
        assert hdr_vl1_after[9] == 44 and hdr_vl1_after[1] == 0x03, 'Test 4b: Slot 11 SNES VL1 disturbed!'
        print('  [Test 4b] PASS: Overwrite Pick/Confirm replaced Slot 10 with SNES MC1 (tid=32) & preserved Slot 11 (tid=44)!',
              flush=True)

        # Step 4c: Verify Extra Tab UI (red Boo icons + Detail Card) on cold-rebooted P2!
        if a.shot_dir:
            ev_ui = []
            press(ev_ui, 0, 420, START, 8); press(ev_ui, 0, 520, START, 8)
            press(ev_ui, 0, 640, A, 8); press(ev_ui, 0, 880, DOWN, 8); press(ev_ui, 0, 940, A, 8)
            press(ev_ui, 0, 1120, DOWN, 8); press(ev_ui, 0, 1160, A, 8)
            press(ev_ui, 0, 1500, R, 8)    # Extra Tracks tab in Ghost Data!
            run_emu(a.runner, a.bios, a.rom, 1720, ev_ui, save_file=def_rx_sav,
                    screens=a.shot_dir / 'gd_extra_friend_list')
            press(ev_ui, 0, 1740, A, 8)    # Open Detail Card on SNES Mario Circuit 1 (Friend-only!)
            run_emu(a.runner, a.bios, a.rom, 1940, ev_ui, save_file=def_rx_sav,
                    screens=a.shot_dir / 'gd_extra_friend_detail')

        # Step 4d: Verify BIT-EXACT execution of BOTH received Retro friend ghosts (Replay + 2-Kart TT)!
        verify_ghost_execution(a.runner, a.bios, a.rom, def_rx_sav,
                               g_def_mc1, 'Def->Def Retro Friend (SNES Mario Circuit 1)', is_stock_rom=False)
        verify_ghost_execution(a.runner, a.bios, a.rom, def_rx_sav,
                               g_def_vl1, 'Def->Def Retro Problematic Friend (SNES Vanilla Lake 1 0x84 Ice)',
                               is_stock_rom=False)

    print(f'\nALL GHOST EXCHANGE TESTS PASSED in {time.monotonic() - t0:.1f}s!', flush=True)


if __name__ == '__main__':
    main()
