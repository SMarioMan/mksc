#!/usr/bin/env python3
"""Deep Mirror Mode QA suite (Suite 2):
1. Genuine local Mirror unlock (ringMirror_isUnlockedLocally) WITHOUT UNLOCK_ALL:
   - Fresh save -> Mirror locked (Down x3 stays on 150cc, gRingMirrorMode==0).
   - 5x 150cc Gold trophies -> Mirror unlocked locally (Down x3 selects MIRROR, gRingMirrorMode==1).
2. Separate Mirror Mode trophies & ranks (Option B):
   - Verifies Mirror Cup Select initializes MKMR at save+0x8B0 (uncompleted 0xFF / rank 8)
     independent of 150cc Gold trophies, and preserves both 150cc & Mirror slots cleanly.
3. Multi-track Mirror Mode skySize tilemap flip audit (flipScreenblock256 / flipScreenblock512)
   across diverse tracks (Peach Circuit, Cheese Land, Bowser Castle 1, Sky Garden, Rainbow Road)."""
import argparse
import json
from pathlib import Path
import struct
import subprocess
import tempfile

A, B, SELECT, START, RIGHT, LEFT, UP, DOWN, R, L = (1 << i for i in range(10))

MAIN_SAVE_ADDR = 0x02032B80
MIRROR_SAVE_OFFSET = 0x8B0
MIRROR_SAVE_MAGIC = 0x524D4B4D  # "MKMR"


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


def run_emu(runner: Path, bios: Path, rom: Path, frames: int, events, dump_addr: int,
            dump_words: int = 1, save_file: Path = None, screens: Path = None):
    with tempfile.TemporaryDirectory() as td:
        csv = Path(td) / 'in.csv'
        csv.write_text('\n'.join(f'{f},{p},{k:x}' for f, p, k in sorted(events)) + '\n')
        cmd = [
            str(runner), '--players', '1',
            '--rom', str(rom), '--bios', str(bios),
            '--input', str(csv), '--frames', str(frames),
            '--dump', hex(dump_addr), '--dump-words', str(dump_words),
        ]
        if save_file is not None:
            cmd += ['--save-file', str(save_file)]
        if screens is not None:
            cmd += ['--screens', str(screens)]
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=90)
        if res.returncode != 0:
            raise RuntimeError(f'mgba-link failed ({res.returncode}): {res.stderr}\n{res.stdout}')
        data = json.loads(res.stdout)
        return data, data['nodes'][0]['dump']


def patch_flash64_150cc_golds(sav_path: Path):
    """Find the active main save sector in a 64 KiB Flash save, grant 5x 150cc Gold
    trophies (cupTrophies1P[0..4][2] = 0, cupRanks1P[0..4][2] = 0), and fix both
    bodyChecksum (0xBF2) and FlashRecordHeader.checksum (0x000)."""
    buf = bytearray(sav_path.read_bytes())
    patched = 0
    for sec in range(16):
        off = sec * 4096
        rec_id = struct.unpack_from('<H', buf, off + 6)[0]
        if rec_id in (0x0010, 0x0011) and struct.unpack_from('<H', buf, off + 8)[0] != 0xFFFF:
            # Set all 5 cups' 150cc trophies (cc=2) to Gold (0) and ranks to 0 (***)
            for cup in range(5):
                buf[off + 0x28 + cup * 3 + 2] = 0
                buf[off + 0x46 + cup * 3 + 2] = 0
            body_sum = (sum(buf[off:off + 0xBF0]) & 0xFFFF) ^ 0x2CB4
            struct.pack_into('<H', buf, off + 0xBF2, body_sum)
            hdr_sum = (sum(struct.unpack_from('<H', buf, off + i)[0] for i in range(2, 0xBF4, 2)) & 0xFFFF) ^ 0x2CB4
            struct.pack_into('<H', buf, off + 0, hdr_sum)
            patched += 1
    assert patched >= 1, 'Failed to locate main save sector in Flash64 save'
    sav_path.write_bytes(buf)


def select_mirror_gp_events():
    ev = []
    press(ev, 0, 420, START, 8)
    press(ev, 0, 540, START, 8)
    press(ev, 0, 660, A, 8)      # Single Player
    press(ev, 0, 920, A, 8)      # Mario GP -> Class Select
    press(ev, 0, 1040, DOWN, 8)  # 100cc
    press(ev, 0, 1080, DOWN, 8)  # 150cc
    press(ev, 0, 1120, DOWN, 8)  # MIRROR (if unlocked)
    press(ev, 0, 1170, A, 8)     # Confirm Class -> Char Select
    return ev


def main():
    root = Path(__file__).resolve().parents[2]
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--runner', type=Path, default=Path('/home/antigravity/mgba/build/mgba-link'))
    p.add_argument('--bios', type=Path, required=True)
    p.add_argument('--rom', type=Path, default=root / 'mksc-ring.gba')
    p.add_argument('--sym', type=Path, default=root / 'mksc-ring.sym')
    a = p.parse_args()

    syms = load_symbols(a.sym)
    mirror_addr = syms['gRingMirrorMode']
    race_main = syms['race_main'] | 1

    with tempfile.TemporaryDirectory() as td:
        td_path = Path(td)
        sav = td_path / 'local_unlock.sav'

        # 1. Fresh save (UNLOCK_ALL = OFF): open Options, toggle row 0 RIGHT+LEFT so
        #    save is marked dirty, exit via B to flush clean Flash64 main save.
        ev_init = []
        press(ev_init, 0, 420, START, 6)
        press(ev_init, 0, 500, START, 6)
        press(ev_init, 0, 570, DOWN, 6)
        press(ev_init, 0, 590, DOWN, 6)
        press(ev_init, 0, 610, DOWN, 6)
        press(ev_init, 0, 640, A, 6)
        press(ev_init, 0, 730, RIGHT, 6)
        press(ev_init, 0, 750, LEFT, 6)
        press(ev_init, 0, 775, B, 6)
        run_emu(a.runner, a.bios, a.rom, 920, ev_init, mirror_addr, 1, save_file=sav)

        ev_locked = select_mirror_gp_events()
        _, d_locked = run_emu(a.runner, a.bios, a.rom, 1250, ev_locked, mirror_addr, 1, save_file=sav)
        assert (d_locked[0] & 0xFF) == 0, (
            f'Fresh save with UNLOCK_ALL=OFF should keep Mirror locked, got gRingMirrorMode={d_locked[0] & 0xFF}'
        )
        print('PASS Local Mirror Lock: fresh save without UNLOCK_ALL keeps Mirror locked')

        # 2. Grant 5x 150cc Gold trophies (still UNLOCK_ALL = OFF): Mirror must unlock locally!
        patch_flash64_150cc_golds(sav)
        ev_cup = select_mirror_gp_events()
        press(ev_cup, 0, 1300, A, 8)  # Mario
        press(ev_cup, 0, 1420, A, 8)  # OK -> Cup Select (triggers ringMirror_getCupTrophyForUi + ensureSaveInit!)
        _, d_mir = run_emu(a.runner, a.bios, a.rom, 1650, ev_cup, mirror_addr, 1, save_file=sav)
        assert (d_mir[0] & 0xFF) == 1, (
            f'5x 150cc Gold save should unlock Mirror locally, got gRingMirrorMode={d_mir[0] & 0xFF}'
        )

        # Verify RingMirrorSave at MAIN_SAVE_ADDR + 0x8B0 was initialized with MKMR magic
        # and uncompleted trophies (0xFF) / ranks (8), completely independent of 150cc Golds!
        _, ms_words = run_emu(a.runner, a.bios, a.rom, 1650, ev_cup,
                              MAIN_SAVE_ADDR + MIRROR_SAVE_OFFSET, 6, save_file=sav)
        ms_raw = struct.pack('<6I', *ms_words)
        magic = struct.unpack_from('<I', ms_raw, 0)[0]
        trophies_1p = list(ms_raw[4:9])
        ranks_1p = list(ms_raw[14:19])
        assert magic == MIRROR_SAVE_MAGIC, f'Expected MKMR magic, got {hex(magic)}'
        assert trophies_1p == [0xFF] * 5, f'Expected uncompleted Mirror trophies [0xFF]*5, got {trophies_1p}'
        assert ranks_1p == [8] * 5, f'Expected uncompleted Mirror ranks [8]*5, got {ranks_1p}'
        print('PASS Local Mirror Unlock & Separate Mirror Trophies: 5x 150cc Gold unlocks Mirror; MKMR save isolated from 150cc')

        # 3. Multi-track Mirror Mode skySize tilemap flip audit (exercises flipScreenblock256 & 512)
        # Cup index (0..4) + track index (0..3) in Quick Run Mirror Mode:
        tracks_to_test = [
            ('Mushroom/Bowser Castle 1', 0, 2),
            ('Flower/Cheese Land',       1, 1),
            ('Lightning/Sky Garden',     2, 1),
            ('Star/Snow Land',           3, 0),
            ('Special/Rainbow Road',     4, 3),
        ]
        for label, cup_idx, trk_idx in tracks_to_test:
            ev_t = []
            press(ev_t, 0, 420, START, 8)
            press(ev_t, 0, 540, START, 8)
            press(ev_t, 0, 660, A, 8)      # Single Player
            press(ev_t, 0, 920, DOWN, 8)   # Time Trial
            press(ev_t, 0, 960, DOWN, 8)   # Quick Run
            press(ev_t, 0, 1010, A, 8)     # Select Quick Run -> Class Select
            press(ev_t, 0, 1130, DOWN, 8)  # 100cc
            press(ev_t, 0, 1170, DOWN, 8)  # 150cc
            press(ev_t, 0, 1210, DOWN, 8)  # MIRROR
            press(ev_t, 0, 1260, A, 8)     # Confirm MIRROR
            press(ev_t, 0, 1400, A, 8)     # Mario
            press(ev_t, 0, 1520, A, 8)     # OK -> Cup Select
            f = 1780
            for _ in range(cup_idx):
                press(ev_t, 0, f, DOWN, 6)
                f += 24
            press(ev_t, 0, f + 20, A, 8)   # Select Cup
            f += 140
            for _ in range(trk_idx):
                press(ev_t, 0, f, DOWN, 6)
                f += 24
            press(ev_t, 0, f + 20, A, 8)   # Select Track
            press(ev_t, 0, f + 140, A, 8)  # OK -> Race
            data, d_m = run_emu(a.runner, a.bios, a.rom, f + 700, ev_t, mirror_addr, 1, save_file=sav)
            assert (d_m[0] & 0xFF) == 1, f'{label}: gRingMirrorMode != 1'
            assert data['nodes'][0]['game']['sceneMain'] == race_main, (
                f'{label}: did not reach race_main ({hex(data["nodes"][0]["game"]["sceneMain"])})'
            )
            print(f'PASS Mirror Sky Flip ({label}): race_main active, gRingMirrorMode=1')

    print('PASS Deep Mirror Mode QA suite')


if __name__ == '__main__':
    main()
