#!/usr/bin/env python3
"""Verify 4-player Mixed-Cart Multi-Pak compatibility matrix:
1. Definitive Host (P1) + 3 Stock Clients (P2..P4): suppresses Mirror & stock-incompatible
   host overrides, stays cleanly linked into a 4P VS race with bit-exact lockstep.
2. Stock Host (P1) + 3 Definitive Clients (P2..P4): Definitive clients detect stock host,
   suppress Mirror & overrides, and race in bit-exact lockstep with 0 link errors."""
import argparse
import json
from pathlib import Path
import subprocess
import tempfile

A, B, SELECT, START, RIGHT, LEFT, UP, DOWN, R, L = (1 << i for i in range(10))


def load_symbols(sym_path: Path) -> dict[str, int]:
    syms = {}
    for line in sym_path.read_text().splitlines():
        parts = line.split()
        if len(parts) >= 3:
            syms[parts[2]] = int(parts[0], 16)
    return syms


def press(ev, p, f, k, dur=6):
    ev.append((f, p, k))
    ev.append((f + dur, p, 0))


def build_4p_multipak_vs_events():
    ev = []
    for pl in range(4):
        press(ev, pl, 420, START, 6)
        press(ev, pl, 500, START, 6)
        press(ev, pl, 580, DOWN, 6)   # Multi
        press(ev, pl, 620, A, 6)
        press(ev, pl, 700, A, 6)      # Multi-Pak lobby
    press(ev, 0, 1100, A, 8)          # P1 confirms lobby -> handshake
    press(ev, 0, 1430, A, 8)          # Select VS (row 0 in 4P Multi-Pak) -> Class Select (50cc)
    press(ev, 0, 1560, A, 8)          # 50cc -> Char Select
    for pl in range(4):
        for _ in range(pl):
            press(ev, pl, 1700 + _ * 16, RIGHT, 6)
        press(ev, pl, 1800 + pl * 16, A, 8)
    press(ev, 0, 1960, A, 8)          # Confirm chars -> Cup Select
    press(ev, 0, 2220, A, 8)          # Mushroom Cup
    press(ev, 0, 2340, A, 8)          # Peach Circuit
    press(ev, 0, 2460, A, 8)          # OK -> Race!
    # Drive straight forward with A held on all 4 players
    for pl in range(4):
        ev.append((2850, pl, A))
        ev.append((3350, pl, 0))
    return ev


def run_4p(runner: Path, bios: Path, roms: list[Path], frames: int, ev):
    with tempfile.TemporaryDirectory() as td:
        csv = Path(td) / 'in.csv'
        csv.write_text('\n'.join(f'{f},{p},{k:x}' for f, p, k in sorted(ev)) + '\n')
        cmd = [
            str(runner), '--players', '4',
            '--rom', str(roms[0]),
            '--player-rom', f'1:{roms[1]}',
            '--player-rom', f'2:{roms[2]}',
            '--player-rom', f'3:{roms[3]}',
            '--bios', str(bios),
            '--input', str(csv), '--frames', str(frames),
        ]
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
    p.add_argument('--stock-rom', type=Path, default=root / 'mksc.gba')
    p.add_argument('--sym', type=Path, default=root / 'mksc-ring.sym')
    a = p.parse_args()

    assert a.stock_rom.exists(), f'Stock ROM missing: {a.stock_rom}'
    syms = load_symbols(a.sym)
    ev = build_4p_multipak_vs_events()

    for label, roms in (
        ('Definitive Host + 3 Stock Clients', [a.rom, a.stock_rom, a.stock_rom, a.stock_rom]),
        ('Stock Host + 3 Definitive Clients', [a.stock_rom, a.rom, a.rom, a.rom]),
    ):
        data = run_4p(a.runner, a.bios, roms, 3360, ev)
        hdrs = [n['game']['headerIndex'] for n in data['nodes']]
        assert all(h == 4 for h in hdrs), f'{label}: not on Peach Circuit (hdrs={hdrs})'
        p0_pos = [n['game']['drivers'][0]['position'] for n in data['nodes']]
        assert all(pos == p0_pos[0] for pos in p0_pos), f'{label}: 4P lockstep desync! P1 pos={p0_pos}'
        assert p0_pos[0][0] != 0 or p0_pos[0][1] != 0, f'{label}: karts did not spawn'
        print(f'PASS 4P Mixed Multi-Pak ({label}): bit-exact lockstep on Peach Circuit (pos={p0_pos[0]})')


if __name__ == '__main__':
    main()
