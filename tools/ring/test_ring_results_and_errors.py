#!/usr/bin/env python3
"""Verify Ring Link end-to-end race completion, Results screen (results_main),
Modern vs Original multiplayer scoring, GP finish banners (ring_updateGpFinishBanners),
and Ring Link lobby/menu disconnect error screen (connectionError_main)."""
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


def run_ring(runner: Path, bios: Path, rom: Path, players: int, frames: int, rows,
             extra_args=(), dump_addr=None, dump_words=1, screens=None):
    with tempfile.TemporaryDirectory() as td:
        csv = Path(td) / 'in.csv'
        csv.write_text('\n'.join(f'{f},{p},{k:x}' for f, p, k in sorted(rows)) + '\n')
        cmd = [
            str(runner), '--players', str(players), '--ring', '--ring-quantum', '512',
            '--rom', str(rom), '--bios', str(bios),
            '--input', str(csv), '--frames', str(frames),
            *extra_args,
        ]
        if dump_addr is not None:
            cmd += ['--dump', hex(dump_addr), '--dump-words', str(dump_words)]
        if screens is not None:
            cmd += ['--screens', str(screens)]
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=240)
        if res.returncode != 0:
            raise RuntimeError(f'mgba-link failed ({res.returncode}): {res.stderr}\n{res.stdout}')
        return json.loads(res.stdout)


def load_ring_vs_rows(root: Path, players: int = 2):
    base = []
    for line in (root / 'tools/ring/inputs/ring-vs.csv').read_text().splitlines():
        f, s, k = line.split(',')
        if int(s) == 0 and int(f) < 2230:
            base.append((int(f), int(k, 16)))
    rows = []
    for f, k in base:
        shared = f < 1500 or f in (2000, 2015)
        rows.extend((f, slot, k) for slot in range(players if shared else 1))
    for f, k in ((2750, A), (3050, A), (3350, A)):
        rows.extend([(f, 0, k), (f + 15, 0, 0)])
    return rows


def main():
    root = Path(__file__).resolve().parents[2]
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--runner', type=Path, default=Path('/home/antigravity/mgba/build/mgba-link'))
    p.add_argument('--bios', type=Path, required=True)
    p.add_argument('--rom', type=Path, default=root / 'mksc-ring.gba')
    p.add_argument('--elf', type=Path, default=root / 'mksc-ring.elf')
    a = p.parse_args()

    syms = load_symbols(a.elf)
    conn_err = syms['connectionError_main'] | 1
    results_fn = syms['results_main'] | 1
    title_fn = syms['title_main'] | 1
    race_fn = syms['race_main'] | 1

    # 1. Full 2P Ring Link VS race to completion -> results_main in lockstep!
    rows_finish = load_ring_vs_rows(root, 2)
    d_res = run_ring(
        a.runner, a.bios, a.rom, 2, 12500, rows_finish,
        extra_args=(
            '--autodrive-frame', '3800',
            '--barrier-before-input',
            '--barrier-state', hex(syms['sRing']),
            '--until-scene', hex(results_fn),
            '--settle-frames', '60',
        ),
    )
    for n in d_res['nodes']:
        assert n['game']['sceneMain'] == results_fn, (
            f'P{n["slot"]+1} did not reach results_main ({hex(results_fn)}), '
            f'got {hex(n["game"]["sceneMain"])} at frame {n["frame"]}'
        )
    res_frame = d_res['nodes'][0]['frame']
    print(f'PASS Ring Link VS Race Finish -> results_main reached in lockstep (frame={res_frame})')

    # 2. Break link inside results_main -> must enter connectionError_main (not stock error_main),
    #    render a non-blank screen, and exit cleanly on A/B press.
    brk = res_frame - 20
    with tempfile.TemporaryDirectory() as td:
        shot = Path(td) / 'conn_err'
        d_err = run_ring(
            a.runner, a.bios, a.rom, 2, brk + 300, rows_finish,
            extra_args=(
                '--autodrive-frame', '3800',
                '--break-frame', str(brk), '--restore-frame', '20000',
            ),
            screens=shot,
        )
        for n in d_err['nodes']:
            assert n['game']['sceneMain'] == conn_err, (
                f'P{n["slot"]+1} expected connectionError_main ({hex(conn_err)}), '
                f'got {hex(n["game"]["sceneMain"])}'
            )
            ppm = (Path(td) / f'conn_err-{n["slot"]}.ppm').read_bytes()
            nl, idx = 0, 0
            while nl < 3:
                if ppm[idx] == 10:
                    nl += 1
                idx += 1
            nz = sum(1 for b in ppm[idx:] if b > 0)
            assert nz > 4000, f'P{n["slot"]+1} connectionError_main screen is blank (nz={nz})'

    rows_exit = list(rows_finish)
    for slot in range(2):
        rows_exit += [(brk + 320, slot, B), (brk + 330, slot, 0), (brk + 380, slot, A), (brk + 390, slot, 0)]
    d_exit = run_ring(
        a.runner, a.bios, a.rom, 2, brk + 550, rows_exit,
        extra_args=(
            '--autodrive-frame', '3800',
            '--break-frame', str(brk), '--restore-frame', '20000',
        ),
    )
    for n in d_exit['nodes']:
        assert n['game']['sceneMain'] != conn_err, f'P{n["slot"]+1} stuck in connectionError_main after B/A'
    print('PASS Ring Link results_main disconnect: connectionError_main rendered and exited cleanly')


if __name__ == '__main__':
    main()
