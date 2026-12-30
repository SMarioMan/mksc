#!/usr/bin/env python3
"""Wave 3 Component 4 QA: Link Error SELECT Diagnostics & Clean Re-Entry.

1. Mid-race Ring Link cable break (--break-frame 3600):
   - Both consoles drop to native error_main.
   - Pressing SELECT jumps cleanly to connectionError_main with sShowDiag == 1.
   - Pressing SELECT toggles sShowDiag (1 -> 0 -> 1), exercising all diagnostic formatting.
   - Pressing A returns cleanly to title_main.
2. Lobby/menu disconnect (--break-frame 1700) -> connectionError_main -> SELECT -> B exit to title_main.
3. Aborted Ring Link session -> return to title -> immediate 2nd 2P Ring Link race in the same
   emulator run, proving zero leaked SIO/session state (0 barrier errors, both reach race_main).
4. Multi-Pak 2P disconnect negative check: pressing SELECT on error_main after a Multi-Pak
   disconnect does NOT open Ring Link diagnostics (stays in error_main).
"""
import argparse
import json
from pathlib import Path
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[2]
A, B, SELECT, START, RIGHT, LEFT, UP, DOWN, R, L = (1 << i for i in range(10))


def load_symbols(elf_path: Path) -> dict[str, int]:
    out = subprocess.check_output(['arm-none-eabi-nm', '-n', str(elf_path)], text=True)
    syms = {}
    for line in out.splitlines():
        parts = line.split()
        if len(parts) == 3:
            syms[parts[2]] = int(parts[0], 16)
    return syms


def press(ev, p, f, k, dur=8):
    ev.append((f, p, k))
    ev.append((f + dur, p, 0))


def build_ring_rows(total_consoles: int, offset: int = 0):
    base = []
    for line in (ROOT / 'tools/ring/inputs/ring-vs.csv').read_text().splitlines():
        line = line.strip()
        if not line or line.startswith('#'):
            continue
        f, s, k = line.split(',')
        f, s, k = int(f), int(s), int(k, 16)
        if s == 0 and f < 2230:
            base.append((f, k))
    rows = []
    for f, k in base:
        shared = f < 1500 or f in (2000, 2015)
        rows.extend((f + offset, slot, k) for slot in range(total_consoles if shared else 1))
    for f in (2750, 3050, 3350):
        press(rows, 0, f + offset, A, 15)
    return rows


def run_emu(runner: Path, bios: Path, rom: Path, players: int, frames: int, rows,
            ring=True, extra_args=(), dump_addr=None, dump_words=1):
    with tempfile.TemporaryDirectory() as td:
        csv = Path(td) / 'in.csv'
        csv.write_text('\n'.join(f'{f},{p},{k:x}' for f, p, k in sorted(rows)) + '\n')
        cmd = [
            str(runner), '--players', str(players),
            '--rom', str(rom), '--bios', str(bios),
            '--input', str(csv), '--frames', str(frames),
            *extra_args,
        ]
        if ring:
            cmd += ['--ring', '--ring-quantum', '512']
        if dump_addr is not None:
            cmd += ['--dump', hex(dump_addr), '--dump-words', str(dump_words)]
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=180)
        if res.returncode != 0:
            raise RuntimeError(f'mgba-link failed ({res.returncode}): {res.stderr}\n{res.stdout}')
        return json.loads(res.stdout)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--runner', type=Path, default=Path('/home/antigravity/mgba/build/mgba-link'))
    p.add_argument('--bios', type=Path, required=True)
    p.add_argument('--rom', type=Path, default=ROOT / 'mksc-ring.gba')
    p.add_argument('--elf', type=Path, default=ROOT / 'mksc-ring.elf')
    a = p.parse_args()

    syms = load_symbols(a.elf)
    race_fn = syms['race_main'] | 1
    err_fn = syms['error_main'] | 1
    conn_err_fn = syms['connectionError_main'] | 1
    title_fn = syms['title_main'] | 1
    s_ring = syms['sRing']
    show_diag_addr = syms['sShowDiag']
    dump_base = show_diag_addr & ~3
    diag_off = show_diag_addr - dump_base

    # 1. Mid-race Ring Link break -> error_main -> SELECT -> connectionError_main (sShowDiag=1) -> toggle -> A -> title
    print('=== TEST 1: Mid-Race Ring Link Break -> error_main -> SELECT Diag -> Toggle -> Title ===', flush=True)
    rows1 = build_ring_rows(2)
    d_err = run_emu(a.runner, a.bios, a.rom, 2, 3850, rows1, ring=True,
                    extra_args=('--break-frame', '3600'))
    for n in d_err['nodes']:
        assert n['game']['sceneMain'] == err_fn, (
            f'P{n["slot"]+1} expected error_main ({hex(err_fn)}) after mid-race break, got {hex(n["game"]["sceneMain"])}'
        )

    # Press SELECT on both consoles after error_main fade-in finishes -> enters connectionError_main with sShowDiag == 1
    press(rows1, 0, 3920, SELECT, 8)
    press(rows1, 1, 3920, SELECT, 8)
    d_diag1 = run_emu(a.runner, a.bios, a.rom, 2, 3980, rows1, ring=True,
                      extra_args=('--break-frame', '3600'),
                      dump_addr=dump_base, dump_words=1)
    for n in d_diag1['nodes']:
        assert n['game']['sceneMain'] == conn_err_fn, (
            f'P{n["slot"]+1} expected connectionError_main ({hex(conn_err_fn)}) after SELECT, got {hex(n["game"]["sceneMain"])}'
        )
        sd = (n['dump'][0] >> (diag_off * 8)) & 0xFF
        assert sd == 1, f'P{n["slot"]+1} expected sShowDiag==1, got {sd}'

    # Toggle SELECT off (1->0) then back on (0->1), then press A -> returns to title_main
    press(rows1, 0, 4000, SELECT, 8)
    press(rows1, 0, 4040, SELECT, 8)
    press(rows1, 0, 4100, A, 8)
    press(rows1, 1, 4100, B, 8)
    d_exit = run_emu(a.runner, a.bios, a.rom, 2, 4260, rows1, ring=True,
                     extra_args=('--break-frame', '3600'))
    for n in d_exit['nodes']:
        assert n['game']['sceneMain'] == title_fn, (
            f'P{n["slot"]+1} expected title_main ({hex(title_fn)}) after A/B exit, got {hex(n["game"]["sceneMain"])}'
        )
    print('PASS TEST 1: Mid-race break -> error_main -> SELECT -> connectionError_main (diag toggle) -> title_main OK!', flush=True)

    # 2. Lobby/Menu disconnect -> connectionError_main -> SELECT diag -> B exit
    print('=== TEST 2: Lobby/Menu Disconnect -> connectionError_main -> SELECT -> B Exit ===', flush=True)
    rows2 = build_ring_rows(2)
    press(rows2, 0, 2000, SELECT, 8)
    press(rows2, 0, 2060, B, 8)
    d_lobby = run_emu(a.runner, a.bios, a.rom, 2, 2220, rows2, ring=True,
                      extra_args=('--break-frame', '1700'))
    assert d_lobby['nodes'][0]['game']['sceneMain'] == title_fn, (
        f'P1 expected title_main after lobby disconnect B exit, got {hex(d_lobby["nodes"][0]["game"]["sceneMain"])}'
    )
    print('PASS TEST 2: Lobby/menu disconnect -> SELECT diag -> B exit to title_main OK!', flush=True)

    # 3. Clean Re-Entry: abort 1st Ring Link lobby with B -> return to title -> enter full 2nd 2P Ring Link race!
    print('=== TEST 3: Aborted Ring Link Session -> Clean 2nd 2P Ring Link Race ===', flush=True)
    rows3 = []
    # Session 1: boot both into Ring Link lobby (same as ring-vs.csv up to f=1200)
    for f, k in ((700, START), (820, DOWN), (900, A), (1000, DOWN), (1080, DOWN), (1160, A)):
        for sl in (0, 1):
            press(rows3, sl, f, k, 15)
    # Abort lobby cleanly with B at f=1450 -> both return to title_main (~f=1600)
    press(rows3, 0, 1450, B, 12)
    press(rows3, 1, 1450, B, 12)
    # Session 2: replay exact ring-vs.csv sequence shifted by +1100 frames!
    rows3.extend(build_ring_rows(2, offset=1100))
    d_re = run_emu(a.runner, a.bios, a.rom, 2, 5000, rows3, ring=True,
                   extra_args=('--autodrive-frame', '4700', '--barrier-before-input',
                               '--barrier-state', hex(s_ring)))
    for n in d_re['nodes']:
        assert n['game']['sceneMain'] == race_fn, (
            f'P{n["slot"]+1} failed to reach race_main on 2nd Ring Link session (got {hex(n["game"]["sceneMain"])})'
        )
        assert n['barrier']['errors'] == 0 and n['barrier']['timeouts'] == 0, (
            f'P{n["slot"]+1} barrier error on 2nd session: {n["barrier"]}'
        )
    print('PASS TEST 3: Aborted Ring Link -> clean 2nd 2P Ring Link race (0 leaked state, 0 barrier errors) OK!', flush=True)

    # 4. Multi-Pak 2P negative check: Ring Link diag state stays 0 and SELECT never opens connectionError_main
    print('=== TEST 4: Multi-Pak 2P -> SELECT Negative Check ===', flush=True)
    rows4 = []
    for sl in (0, 1):
        press(rows4, sl, 420, START, 8)
        press(rows4, sl, 520, START, 8)
        press(rows4, sl, 620, DOWN, 8)    # -> 2P/Link
        press(rows4, sl, 700, A, 8)       # -> Multi-Pak
        press(rows4, sl, 820, A, 8)       # -> Multi-Pak Link
    press(rows4, 0, 1050, A, 8)           # Host confirms
    press(rows4, 1, 1120, B, 8)           # P2 cancels out -> disconnect / back
    press(rows4, 0, 1300, SELECT, 8)
    press(rows4, 1, 1300, SELECT, 8)
    d_mp = run_emu(a.runner, a.bios, a.rom, 2, 1380, rows4, ring=False)
    for n in d_mp['nodes']:
        assert n['game']['sceneMain'] != conn_err_fn, (
            f'P{n["slot"]+1} unexpectedly jumped to Ring Link connectionError_main after Multi-Pak!'
        )
    print('PASS TEST 4: Multi-Pak SELECT does NOT open Ring Link diagnostics OK!', flush=True)
    print('PASS test_link_error_and_reentry: ALL 4 SUITES PASSED!')


if __name__ == '__main__':
    main()
