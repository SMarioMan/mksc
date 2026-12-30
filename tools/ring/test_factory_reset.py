#!/usr/bin/env python3
"""Verify Factory Reset (L+R+B+Start at boot -> Erase All Data) across Flash64, SRAM32,
and SRAM64 backends, exercising flashStorage_formatPreserveWear / ringSave_eraseChip,
clean wipe of MKST v2 custom options, and clean re-initialization on cold reboot."""
import argparse
import json
from pathlib import Path
import struct
import subprocess
import tempfile

A, B, SELECT, START, RIGHT, LEFT, UP, DOWN, R, L = (1 << i for i in range(10))
SETTINGS_ADDR = 0x02032B80 + 0x8D0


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


def run_dump(runner: Path, bios: Path, rom: Path, frames: int, events, addr: int,
             words: int = 4, save_type=None, save_file=None):
    with tempfile.TemporaryDirectory() as td:
        csv = Path(td) / 'in.csv'
        csv.write_text('\n'.join(f'{f},{p},{k:x}' for f, p, k in sorted(events)) + '\n')
        cmd = [
            str(runner), '--players', '1',
            '--rom', str(rom), '--bios', str(bios),
            '--input', str(csv), '--frames', str(frames),
            '--dump', hex(addr), '--dump-words', str(words),
        ]
        if save_type:
            cmd += ['--save-type', save_type]
        if save_file:
            cmd += ['--save-file', str(save_file)]
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=90)
        if res.returncode != 0:
            raise RuntimeError(f'mgba-link failed ({res.returncode}): {res.stderr}\n{res.stdout}')
        return json.loads(res.stdout)['nodes'][0]['dump']


def decode_flags(words):
    raw = struct.pack('<4I', *words[:4])
    magic, ver, fill, flags = struct.unpack('<4sBBH', raw[:8])
    return magic, ver, flags


def enable_unlock_all_events(has_n64: bool):
    ev = []
    press(ev, 0, 420, START)
    press(ev, 0, 500, START)
    press(ev, 0, 570, DOWN)
    press(ev, 0, 590, DOWN)
    press(ev, 0, 610, DOWN)
    press(ev, 0, 640, A)
    f = 720
    row = 19 if has_n64 else 18
    for _ in range(row):
        press(ev, 0, f, DOWN, dur=4)
        f += 12
    press(ev, 0, f, RIGHT, dur=4)
    press(ev, 0, f + 24, B, dur=6)
    return ev, f + 120


def factory_reset_events():
    """Hold L+R+B+Start past GBA BIOS + IdentifyFlash timeout (~f360 on SRAM) so
    save_805C8A4() enters sub_80149AC ('Erase all data?'), then select YES twice."""
    ev = [
        (0, 0, L | R | B | START),
        (420, 0, 0),
    ]
    press(ev, 0, 500, LEFT, 8)
    press(ev, 0, 540, A, 8)
    press(ev, 0, 640, LEFT, 8)
    press(ev, 0, 680, A, 8)
    return ev


def verify_backend(runner: Path, bios: Path, rom: Path, has_n64: bool, label: str, save_type):
    with tempfile.TemporaryDirectory() as td:
        sav = Path(td) / f'{label}.sav'
        # 1. Enable UNLOCK ALL and persist to save
        ev_set, end_f = enable_unlock_all_events(has_n64)
        w1 = run_dump(runner, bios, rom, end_f, ev_set, SETTINGS_ADDR, 4, save_type, sav)
        m1, _, f1 = decode_flags(w1)
        assert m1 == b'MKST' and (f1 & 1) == 1, f'{label}: failed to save UNLOCK_ALL=1 (magic={m1}, flags={hex(f1)})'

        # 2. Boot with L+R+B+Start -> Erase all data
        run_dump(runner, bios, rom, 1100, factory_reset_events(), SETTINGS_ADDR, 4, save_type, sav)

        # 3. Cold reboot -> verify UNLOCK ALL was wiped back to default (0) and MKST re-inited cleanly
        w2 = run_dump(runner, bios, rom, 600, [(600, 0, 0)], SETTINGS_ADDR, 4, save_type, sav)
        m2, _, f2 = decode_flags(w2)
        assert m2 == b'MKST' and (f2 & 1) == 0, (
            f'{label}: Factory Reset did not clear UNLOCK_ALL! magic={m2}, flags={hex(f2)}'
        )
        print(f'PASS Factory Reset ({label}): L+R+B+Start wiped save & cleanly re-inited MKST (flags={hex(f2)})')


def main():
    root = Path(__file__).resolve().parents[2]
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--runner', type=Path, default=Path('/home/antigravity/mgba/build/mgba-link'))
    p.add_argument('--bios', type=Path, required=True)
    p.add_argument('--rom', type=Path, default=root / 'mksc-ring.gba')
    p.add_argument('--sym', type=Path, default=root / 'mksc-ring.sym')
    a = p.parse_args()

    syms = load_symbols(a.sym)
    has_n64 = 'ring_n64VoiceSamples' in syms

    verify_backend(a.runner, a.bios, a.rom, has_n64, 'Flash64', 'flash512')
    verify_backend(a.runner, a.bios, a.rom, has_n64, 'SRAM32', 'sram')
    verify_backend(a.runner, a.bios, a.rom, has_n64, 'SRAM64', 'sram512')
    print('PASS Factory Reset suite across Flash64, SRAM32, and SRAM64')


if __name__ == '__main__':
    main()
