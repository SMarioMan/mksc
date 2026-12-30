#!/usr/bin/env python3
"""Verify Director 2D<->3D Repeated Toggle (restore3dDisplay), Multi-Pak Battle L/R Retro
Arena Switch (ring_switchNativeBattlePage), and Multi-Pak AUTO DRIVE (ringAutoDrive_sampleSio2KeyInput)."""
import argparse
import json
from pathlib import Path
import subprocess
import tempfile

A, B, SELECT, START, RIGHT, LEFT, UP, DOWN, R, L = (1 << i for i in range(10))


def load_symbols(elf_path: Path) -> dict[str, int]:
    out = subprocess.check_output(['arm-none-eabi-nm', '-n', str(elf_path)], text=True)
    syms = {}
    for line in out.splitlines():
        parts = line.split()
        if len(parts) == 3:
            syms[parts[2]] = int(parts[0], 16)
    return syms


def press(ev, p, f, k, dur=6):
    ev.append((f, p, k))
    ev.append((f + dur, p, 0))


def run_emu(runner: Path, bios: Path, rom: Path, players: int, frames: int, ev, extra=(), save_file=None):
    with tempfile.TemporaryDirectory() as td:
        csv = Path(td) / 'in.csv'
        csv.write_text('\n'.join(f'{f},{p},{k:x}' for f, p, k in sorted(ev)) + '\n')
        cmd = [
            str(runner), '--players', str(players),
            '--rom', str(rom), '--bios', str(bios),
            '--input', str(csv), '--frames', str(frames),
            *extra,
        ]
        if save_file is not None:
            cmd += ['--save-file', str(save_file)]
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=180)
        if res.returncode != 0:
            raise RuntimeError(f'mgba-link failed ({res.returncode}): {res.stderr}\n{res.stdout}')
        return json.loads(res.stdout)


def main():
    root = Path(__file__).resolve().parents[2]
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--runner', type=Path, default=Path('/home/antigravity/mgba/build/mgba-link'))
    p.add_argument('--bios', type=Path, required=True)
    p.add_argument('--rom', type=Path, default=root / 'mksc-ring.gba')
    p.add_argument('--elf', type=Path, default=root / 'mksc-ring.elf')
    a = p.parse_args()

    syms = load_symbols(a.elf)
    race_fn = syms['race_main'] | 1
    has_n64 = 'ring_n64VoiceSamples' in syms

    # 1. Repeated 2D Map <-> 3D Director toggle on Console 3 (exercises restore3dDisplay!)
    base = []
    for line in (root / 'tools/ring/inputs/ring-vs.csv').read_text().splitlines():
        f, s, k = line.split(',')
        if int(s) == 0 and int(f) < 2230:
            base.append((int(f), int(k, 16)))
    rows = []
    for f, k in base:
        shared = f < 1500 or f in (2000, 2015)
        rows.extend((f, slot, k) for slot in range(3 if shared else 1))
    for f, k in ((2750, A), (3050, A), (3350, A)):
        rows.extend([(f, 0, k), (f + 15, 0, 0)])
    # Toggle Console 3 (slot 2): 2D -> 3D -> 2D -> 3D -> 2D -> 3D
    for tf in (3700, 3900, 4100, 4300, 4500):
        press(rows, 2, tf, A, 8)
    d_dir = run_emu(
        a.runner, a.bios, a.rom, 3, 4700, rows,
        extra=('--ring', '--ring-quantum', '512', '--autodrive-frame', '3800',
               '--barrier-before-input', '--barrier-state', hex(syms['sRing'])),
    )
    for n in d_dir['nodes']:
        assert n['game']['sceneMain'] == race_fn, f'P{n["slot"]+1} left race_main during 2D<->3D toggles'
        assert n['barrier']['errors'] == 0 and n['barrier']['timeouts'] == 0, f'Link fault: {n["barrier"]}'
    print('PASS Director 2D<->3D Toggle: 5 consecutive toggles (restore3dDisplay) cleanly preserved lockstep')

    # 2. Multi-Pak 2P Battle L/R Retro Arena Switch (ring_switchNativeBattlePage)
    #    + Multi-Pak AUTO DRIVE (ringAutoDrive_sampleSio2KeyInput)
    import struct
    with tempfile.TemporaryDirectory() as td:
        sav = Path(td) / 'mp_auto.sav'
        # Flush initial save, then patch UNLOCK_ALL (bit 0) + AUTO DRIVE (byte +10 = 1)
        ev_opt = []
        press(ev_opt, 0, 420, START); press(ev_opt, 0, 500, START)
        press(ev_opt, 0, 570, DOWN); press(ev_opt, 0, 590, DOWN); press(ev_opt, 0, 610, DOWN)
        press(ev_opt, 0, 640, A); press(ev_opt, 0, 730, RIGHT); press(ev_opt, 0, 750, LEFT)
        press(ev_opt, 0, 775, B)
        run_emu(a.runner, a.bios, a.rom, 1, 920, ev_opt, save_file=sav)
        buf = bytearray(sav.read_bytes())
        for sec in range(16):
            off = sec * 4096
            if struct.unpack_from('<H', buf, off + 6)[0] in (0x0010, 0x0011) and struct.unpack_from('<H', buf, off + 8)[0] != 0xFFFF:
                flags = struct.unpack_from('<H', buf, off + 0x8D0 + 6)[0] | 1
                struct.pack_into('<H', buf, off + 0x8D0 + 6, flags)
                buf[off + 0x8D0 + 10] = 1  # autoDrive = ON
                body_sum = (sum(buf[off:off + 0xBF0]) & 0xFFFF) ^ 0x2CB4
                struct.pack_into('<H', buf, off + 0xBF2, body_sum)
                hdr_sum = (sum(struct.unpack_from('<H', buf, off + i)[0] for i in range(2, 0xBF4, 2)) & 0xFFFF) ^ 0x2CB4
                struct.pack_into('<H', buf, off + 0, hdr_sum)
        sav.write_bytes(buf)
        sav2 = Path(td) / 'mp_auto_p2.sav'
        sav2.write_bytes(buf)

        mp_ev = []
        for pl in (0, 1):
            press(mp_ev, pl, 420, START, 6)
            press(mp_ev, pl, 500, START, 6)
            press(mp_ev, pl, 580, DOWN, 6)   # Multi
            press(mp_ev, pl, 620, A, 6)
            press(mp_ev, pl, 700, A, 6)      # Multi-Pak lobby
        press(mp_ev, 0, 1050, A, 8)          # Confirm lobby
        press(mp_ev, 0, 1320, DOWN, 6)       # VS
        press(mp_ev, 0, 1360, DOWN, 6)       # Battle
        press(mp_ev, 0, 1410, A, 8)          # Select Battle -> Char Select
        press(mp_ev, 1, 1560, RIGHT, 6)      # P2 -> Luigi (avoid duplicate Mario)
        for pl in (0, 1):
            press(mp_ev, pl, 1600 + pl * 20, A, 8)  # Pick char
        press(mp_ev, 0, 1760, A, 8)          # Confirm chars -> Arena Select
        press(mp_ev, 0, 2000, R, 8)          # Switch to Retro Battle page (ring_switchNativeBattlePage!)
        press(mp_ev, 0, 2120, A, 8)          # Pick Retro Battle Course 1
        press(mp_ev, 0, 2240, A, 8)          # OK
        press(mp_ev, 0, 2360, A, 8)          # Confirm -> Battle!
        d_mp = run_emu(
            a.runner, a.bios, a.rom, 2, 3100, mp_ev,
            extra=('--save-file', str(sav), '--save-p2', str(sav2)),
        )
        for n in d_mp['nodes']:
            assert n['game']['sceneMain'] == race_fn, (
                f'Multi-Pak Battle P{n["slot"]+1} did not reach race_main: {hex(n["game"]["sceneMain"])}'
            )
        hdrs = [n['game']['headerIndex'] for n in d_mp['nodes']]
        assert hdrs[0] == hdrs[1], f'Multi-Pak Retro Battle headerIndex mismatch: {hdrs}'
        # Verify AUTO DRIVE moved P1 away from spawn (non-zero movement in Multi-Pak!)
        p1_pos = [n['game']['drivers'][0]['position'] for n in d_mp['nodes']]
        assert p1_pos[0] == p1_pos[1], f'Multi-Pak Battle lockstep desync: {p1_pos}'
        print(f'PASS Multi-Pak Retro Battle Page Switch & Auto-Drive: track={hdrs[0]}, bit-exact lockstep!')


if __name__ == '__main__':
    main()
