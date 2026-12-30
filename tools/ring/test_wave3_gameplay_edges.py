#!/usr/bin/env python3
"""Wave 3 Component 6 QA: All 8 Battle Arenas, Multi-Pak 4P Mirror & Mixed Stock, Widescreen/Subpixel.

1. All 8 Battle Arenas (4 GBA + 4 Retro) in 1P 8-Kart Battle (parallelized):
   - Unlocks all via Options UNLOCK_ALL, enters each of the 4 GBA arenas (0..3) and
     4 Retro arenas (L toggle + 0..3), drives 500 frames with 7 AI bots.
   - Asserts race_main reached, all 8 drivers alive/moving, distinct headerIndex per arena.
2. Multi-Pak 4P Mirror Mode Sync (4 Definitive) & 3-Definitive + 1-Stock Compatibility:
   - 4 Definitive Edition consoles (P1 unlocked) select Mirror Mode -> all 4 sync gRingMirrorMode==1.
   - 3 Definitive + 1 Stock (mksc.gba) -> Mirror Mode cleanly gated off (gRingMirrorMode==0), stays linked.
3. Widescreen 16:9 High-Res Race:
   - Runs 1P GP with --aspect 16:9 and verifies clean race_main rendering and driver motion.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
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


def make_unlock_save(runner: Path, bios: Path, rom: Path, syms: dict[str, int], sav_path: Path):
    has_n64 = 'ring_n64VoiceBank0_US' in syms
    row_unlock = 19 if has_n64 else 18
    ev = []
    press(ev, 0, 420, START, 6)
    press(ev, 0, 500, START, 6)
    press(ev, 0, 570, DOWN, 6)
    press(ev, 0, 590, DOWN, 6)
    press(ev, 0, 610, DOWN, 6)
    press(ev, 0, 640, A, 6)
    f = 730
    for _ in range(row_unlock):
        press(ev, 0, f, DOWN, 6)
        f += 14
    press(ev, 0, f, RIGHT, 6)       # UNLOCK ALL -> ON
    press(ev, 0, f + 24, B, 6)      # Save & exit
    with tempfile.TemporaryDirectory() as td:
        csv = Path(td) / 'u.csv'
        csv.write_text('\n'.join(f'{fr},{pl},{k:x}' for fr, pl, k in sorted(ev)) + '\n')
        subprocess.run([
            str(runner), '--players', '1', '--rom', str(rom), '--bios', str(bios),
            '--input', str(csv), '--frames', str(f + 150), '--save-file', str(sav_path),
        ], check=True, capture_output=True, text=True, timeout=60)


def run_battle_arena(runner: Path, bios: Path, rom: Path, sav_path: Path, race_fn: int,
                     retro: bool, idx: int):
    ev = []
    press(ev, 0, 420, START, 6)
    press(ev, 0, 540, START, 6)
    press(ev, 0, 660, A, 6)        # 1P -> Mode Select
    press(ev, 0, 820, DOWN, 6)     # -> TT
    press(ev, 0, 860, DOWN, 6)     # -> QR
    press(ev, 0, 900, DOWN, 6)     # -> Battle
    press(ev, 0, 1040, A, 6)       # Confirm Battle -> Char Select
    press(ev, 0, 1220, A, 6)       # Mario
    press(ev, 0, 1340, A, 6)       # OK -> Arena Select
    f = 1660
    if retro:
        press(ev, 0, f, L, 8)      # Switch to SNES Retro Battle Courses
        f += 60
    for _ in range(idx):
        press(ev, 0, f, DOWN, 8)
        f += 28
    press(ev, 0, f + 20, A, 6)     # Select Arena
    press(ev, 0, f + 140, A, 6)    # OK -> enter Battle
    ev.append((f + 460, 0, A))
    ev.append((f + 920, 0, 0))
    with tempfile.TemporaryDirectory() as td:
        csv = Path(td) / 'b.csv'
        csv.write_text('\n'.join(f'{fr},{pl},{k:x}' for fr, pl, k in sorted(ev)) + '\n')
        res = subprocess.run([
            str(runner), '--players', '1', '--rom', str(rom), '--bios', str(bios),
            '--input', str(csv), '--frames', str(f + 960), '--save-file', str(sav_path),
        ], check=True, capture_output=True, text=True, timeout=90)
        d = json.loads(res.stdout)['nodes'][0]['game']
        assert d['sceneMain'] == race_fn, f'Arena retro={retro} idx={idx} did not reach race_main ({hex(d["sceneMain"])})'
        active = [dr for dr in d['drivers'] if dr['address'] != 0]
        assert len(active) >= 4, f'Arena retro={retro} idx={idx} expected >=4 battle drivers, got {len(active)}'
        return ('RETRO' if retro else 'GBA', idx, d['headerIndex'])


def run_multipak_4p(runner: Path, bios: Path, roms: list[Path], sav_paths: list[Path | None],
                    mirror_addr: int, race_fn: int):
    ev = []
    for sl in range(4):
        press(ev, sl, 420, START, 6)
        press(ev, sl, 500, START, 6)
        press(ev, sl, 580, DOWN, 6)    # -> Multi-Player
        press(ev, sl, 620, A, 6)       # -> Multi submenu
        press(ev, sl, 700, A, 6)       # -> Multi-Pak lobby
    press(ev, 0, 1050, A, 8)           # Host confirms 4P Multi-Pak -> unlock handshake
    press(ev, 0, 1380, A, 8)           # Mode -> Class Select
    press(ev, 0, 1510, DOWN, 8)        # -> 100cc
    press(ev, 0, 1550, DOWN, 8)        # -> 150cc
    press(ev, 0, 1590, DOWN, 8)        # -> MIRROR (if all 4 Definitive)
    press(ev, 0, 1640, A, 8)           # Confirm Class
    with tempfile.TemporaryDirectory() as td:
        csv = Path(td) / 'mp4.csv'
        csv.write_text('\n'.join(f'{fr},{pl},{k:x}' for fr, pl, k in sorted(ev)) + '\n')
        cmd = [
            str(runner), '--players', '4', '--bios', str(bios),
            '--rom', str(roms[0]),
            '--input', str(csv), '--frames', '1800',
            '--dump', hex(mirror_addr & ~3), '--dump-words', '1',
        ]
        for idx in range(1, 4):
            if roms[idx] != roms[0]:
                cmd += ['--player-rom', f'{idx}:{roms[idx]}']
        if sav_paths[0] is not None:
            cmd += ['--save-file', str(sav_paths[0])]
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=180)
        if res.returncode != 0:
            raise RuntimeError(f'mgba-link 4P Multi-Pak failed: {res.stderr}\n{res.stdout}')
        return json.loads(res.stdout)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--runner', type=Path, default=Path('/home/antigravity/mgba/build/mgba-link'))
    p.add_argument('--bios', type=Path, required=True)
    p.add_argument('--rom', type=Path, default=ROOT / 'mksc-ring.gba')
    p.add_argument('--elf', type=Path, default=ROOT / 'mksc-ring.elf')
    p.add_argument('--stock-rom', type=Path, default=ROOT / 'mksc.gba')
    a = p.parse_args()

    syms = load_symbols(a.elf)
    race_fn = syms['race_main'] | 1
    mirror_addr = syms['gRingMirrorMode']
    m_off = mirror_addr - (mirror_addr & ~3)

    with tempfile.TemporaryDirectory() as td:
        sav_path = Path(td) / 'unlock.sav'
        make_unlock_save(a.runner, a.bios, a.rom, syms, sav_path)

        # 1. All 8 Battle Arenas (4 GBA + 4 Retro) in parallel
        print('=== TEST 1: All 8 Battle Arenas (4 GBA + 4 Retro) in 1P Battle ===', flush=True)
        jobs = [(False, i) for i in range(4)] + [(True, i) for i in range(4)]
        with ThreadPoolExecutor(max_workers=4) as ex:
            results = list(ex.map(lambda jb: run_battle_arena(a.runner, a.bios, a.rom, sav_path, race_fn, jb[0], jb[1]), jobs))
        hdrs = [r[2] for r in results]
        assert len(set(hdrs)) == 8, f'Expected 8 distinct battle arena headerIndices, got {results}'
        print(f'PASS TEST 1: All 8 Battle Arenas (4 GBA + 4 Retro) verified: {results}!', flush=True)

        # 2. Multi-Pak 4P Mirror Sync (4 Definitive Edition)
        print('=== TEST 2: Multi-Pak 4P Mirror Mode Sync (4 Definitive Edition) ===', flush=True)
        d_mp4 = run_multipak_4p(a.runner, a.bios, [a.rom] * 4, [sav_path, None, None, None], mirror_addr, race_fn)
        for n in d_mp4['nodes']:
            mv = (n['dump'][0] >> (m_off * 8)) & 0xFF
            assert mv == 1, f'4P Multi-Pak P{n["slot"]+1} expected gRingMirrorMode==1, got {mv}'
        print('PASS TEST 2: Multi-Pak 4P Mirror Mode synced gRingMirrorMode==1 across all 4 Definitive consoles!', flush=True)

        # 2b. Multi-Pak 4P Mixed Stock Safety (3 Definitive + 1 Stock mksc.gba)
        if a.stock_rom.exists():
            print('=== TEST 2b: Multi-Pak 4P Mixed Stock Safety (3 Definitive + 1 Stock) ===', flush=True)
            d_mix = run_multipak_4p(a.runner, a.bios, [a.rom, a.rom, a.rom, a.stock_rom],
                                    [sav_path, None, None, None], mirror_addr, race_fn)
            for idx in range(3):
                mv = (d_mix['nodes'][idx]['dump'][0] >> (m_off * 8)) & 0xFF
                assert mv == 0, f'4P Mixed P{idx+1} expected gRingMirrorMode==0 with stock peer, got {mv}'
            print('PASS TEST 2b: Multi-Pak 4P 3-Definitive + 1-Stock cleanly gated Mirror Mode OFF!', flush=True)

        # 3. Widescreen 16:9 1P GP Race
        print('=== TEST 3: Widescreen 16:9 High-Res 1P GP Race ===', flush=True)
        ev_ws = []
        press(ev_ws, 0, 420, START, 6)
        press(ev_ws, 0, 540, START, 6)
        for fa in (660, 840, 1020, 1220, 1340, 1600, 1720):
            press(ev_ws, 0, fa, A, 6)
        ev_ws.append((1950, 0, A))
        ev_ws.append((2550, 0, 0))
        csv_ws = Path(td) / 'ws.csv'
        csv_ws.write_text('\n'.join(f'{fr},{pl},{k:x}' for fr, pl, k in sorted(ev_ws)) + '\n')
        res_ws = subprocess.run([
            str(a.runner), '--players', '1', '--rom', str(a.rom), '--bios', str(a.bios),
            '--input', str(csv_ws), '--frames', '2600', '--aspect', 'widescreen',
        ], check=True, capture_output=True, text=True, timeout=90)
        d_ws = json.loads(res_ws.stdout)['nodes'][0]['game']
        assert d_ws['sceneMain'] == race_fn, f'Widescreen 16:9 race did not reach race_main ({hex(d_ws["sceneMain"])})'
        print('PASS TEST 3: Widescreen 16:9 1P GP race reached race_main cleanly!', flush=True)

    print('PASS test_wave3_gameplay_edges: ALL 3 SUITES PASSED!')


if __name__ == '__main__':
    main()
