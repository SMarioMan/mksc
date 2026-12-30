#!/usr/bin/env python3
"""Verify 1P Battle Mode and Configurable Host-Authoritative Battle CPU Fill (Up to 4 / Up to 8) in lockstep."""
import argparse
import json
from pathlib import Path
import subprocess
import tempfile
from PIL import Image

A, B, SELECT, START, RIGHT, LEFT, UP, DOWN, R, L = (1 << i for i in range(10))


def load_symbols(path):
    syms = {}
    for line in Path(path).read_text().splitlines():
        parts = line.split()
        if len(parts) >= 3:
            syms[parts[2]] = int(parts[0], 16)
    return syms


def press(events, player, frame, keys, dur=6):
    events.append((frame, player, keys))
    events.append((frame + dur, player, 0))


def run_emu(runner, bios, rom, players, frames, events, dump_addr=None, dump_words=1,
            screens=None, ring=False):
    with tempfile.TemporaryDirectory() as td:
        csv = Path(td) / 'in.csv'
        csv.write_text('\n'.join(f'{f},{p},{k:x}' for f, p, k in sorted(events)) + '\n')
        cmd = [
            str(runner), '--players', str(players),
            '--rom', str(rom), '--bios', str(bios),
            '--input', str(csv), '--frames', str(frames),
        ]
        if ring:
            cmd.append('--ring')
        if dump_addr is not None:
            cmd += ['--dump', hex(dump_addr), '--dump-words', str(dump_words)]
        if screens is not None:
            cmd += ['--screens', str(screens)]
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
        if res.returncode != 0:
            raise RuntimeError(f'mgba-link failed ({res.returncode}): {res.stderr}\n{res.stdout}')
        return json.loads(res.stdout)


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--runner', type=Path, default=Path('/home/antigravity/mgba/build/mgba-link'))
    p.add_argument('--bios', required=True, type=Path)
    p.add_argument('--rom', type=Path, default=Path('mksc-ring.gba'))
    p.add_argument('--sym', type=Path, default=Path('mksc-ring.sym'))
    p.add_argument('--preview-dir', type=Path, default=None)
    a = p.parse_args()

    syms = load_symbols(a.sym)
    cpu_mask_addr = syms['gRingBattleCpuMask']
    ai_ticks_addr = syms['gRingBattleAiTicks']

    with tempfile.TemporaryDirectory() as td:
        out_dir = a.preview_dir or Path(td)
        out_dir.mkdir(parents=True, exist_ok=True)

        # 1. Single-Player Battle Mode (1 human + 3 CPU karts by default)
        ev = []
        press(ev, 0, 420, START)
        press(ev, 0, 540, START)
        press(ev, 0, 660, A)       # 1P -> CHOOSE A GAME (4 modes: GP, TT, QR, Battle)
        press(ev, 0, 920, DOWN)    # TT
        press(ev, 0, 955, DOWN)    # QR
        press(ev, 0, 990, DOWN)    # Battle!
        run_emu(a.runner, a.bios, a.rom, 1, 1020, ev, screens=out_dir / 'b1p_menu')
        Image.open(out_dir / 'b1p_menu-0.ppm').save(out_dir / 'battle_1p_menu.png')

        press(ev, 0, 1040, A)      # Confirm Battle -> skips CC -> Character Select
        press(ev, 0, 1220, A)      # Mario
        press(ev, 0, 1340, A)      # OK
        press(ev, 0, 1600, A)      # Battle Course 1
        press(ev, 0, 1720, A)      # OK -> enter Battle!
        ev.append((2600, 0, A))
        ev.append((3300, 0, 0))

        # Capture start positions around frame 2800 (countdown) and active positions at frame 3250
        d0 = run_emu(a.runner, a.bios, a.rom, 1, 2800, ev, dump_addr=cpu_mask_addr, dump_words=1)
        d1 = run_emu(a.runner, a.bios, a.rom, 1, 3250, ev, dump_addr=ai_ticks_addr, dump_words=1,
                     screens=out_dir / 'b1p_live')
        Image.open(out_dir / 'b1p_live-0.ppm').save(out_dir / 'battle_1p_live.png')

        n0 = d0['nodes'][0]
        n1 = d1['nodes'][0]
        cpu_mask = n0['dump'][0] & 0xFF
        ai_ticks = n1['dump'][0]
        active_1p = sum(1 for d in n1['game']['drivers'] if d['address'] != 0)
        assert active_1p == 4, f"Expected 4 active Battle karts in 1P Battle, got {active_1p}"
        assert cpu_mask == 0x0E, f'Expected gRingBattleCpuMask==0x0E (slots 1..3), got {hex(cpu_mask)}'
        assert ai_ticks > 100, f'Expected >100 Battle AI ticks, got {ai_ticks}'
        moved = sum(1 for i in range(1, 4) if n1['game']['drivers'][i]['position'] != n0['game']['drivers'][i]['position'])
        assert moved == 3, f'Expected all 3 Battle CPUs to drive, only {moved}/3 moved'
        print(f'PASS 1P Battle Mode: 4 karts, cpuMask={hex(cpu_mask)}, aiTicks={ai_ticks}, all 3 CPUs active')

        # 2. 2P Ring Link Battle with Host-Authoritative Battle CPU Fill = Up to 8
        # P1 toggles Battle CPU Fill -> Up to 8 in Options, then enters Ring Link.
        # P2 keeps default (Off) and enters Ring Link. Both must spawn 8 Battle karts in exact lockstep!
        ev2 = []
        press(ev2, 0, 420, START)
        press(ev2, 0, 500, START)
        press(ev2, 0, 570, DOWN)
        press(ev2, 0, 590, DOWN)
        press(ev2, 0, 610, DOWN)
        press(ev2, 0, 640, A)       # P1 enters OPTIONS
        press(ev2, 0, 740, DOWN)    # Row 1: BATTLE CPU FILL
        press(ev2, 0, 765, RIGHT)   # Up to 4
        press(ev2, 0, 790, RIGHT)   # Up to 8
        press(ev2, 0, 825, B)       # Save & exit to Title
        # P1: Title -> Multi -> Ring Link (60fps cadence matching test_options.py)
        press(ev2, 0, 1120, START)
        press(ev2, 0, 1200, START)
        press(ev2, 0, 1270, DOWN)
        press(ev2, 0, 1295, A)
        press(ev2, 0, 1340, DOWN)
        press(ev2, 0, 1360, DOWN)
        press(ev2, 0, 1385, A)
        # P2: Title -> Multi -> Ring Link (keeps default Off!)
        press(ev2, 1, 420, START)
        press(ev2, 1, 500, START)
        press(ev2, 1, 570, DOWN)
        press(ev2, 1, 595, A)
        press(ev2, 1, 640, DOWN)
        press(ev2, 1, 660, DOWN)
        press(ev2, 1, 685, A)
        # P1 starts Ring Link -> Mode select (VS -> Battle) -> Char -> Course -> Battle!
        press(ev2, 0, 1620, START)
        press(ev2, 0, 2100, DOWN)   # VS -> Battle
        press(ev2, 0, 2160, A)      # Confirm Battle
        press(ev2, 1, 2400, RIGHT)  # P2 moves to Luigi
        press(ev2, 0, 2440, A)      # P1 char (Mario)
        press(ev2, 1, 2440, A)      # P2 char (Luigi)
        press(ev2, 0, 2560, A)      # P1 OK
        press(ev2, 1, 2560, A)      # P2 OK
        press(ev2, 0, 2840, A)      # Battle Course 1
        press(ev2, 0, 2960, A)      # Confirm -> Battle!
        ev2.append((3650, 0, A))
        ev2.append((3650, 1, A | LEFT))
        ev2.append((4350, 0, 0))
        ev2.append((4350, 1, 0))

        base_ai = min(cpu_mask_addr, ai_ticks_addr) & ~3
        words_ai = ((max(cpu_mask_addr, ai_ticks_addr) - base_ai) // 4) + 1
        mp = run_emu(a.runner, a.bios, a.rom, 2, 4300, ev2, dump_addr=base_ai, dump_words=words_ai, ring=True)
        p1, p2 = mp['nodes'][0], mp['nodes'][1]
        mask1 = p1['dump'][(cpu_mask_addr - base_ai) // 4] & 0xFF
        ticks1 = p1['dump'][(ai_ticks_addr - base_ai) // 4]
        mask2 = p2['dump'][(cpu_mask_addr - base_ai) // 4] & 0xFF
        ticks2 = p2['dump'][(ai_ticks_addr - base_ai) // 4]
        a1 = sum(1 for d in p1['game']['drivers'] if d['address'] != 0)
        a2 = sum(1 for d in p2['game']['drivers'] if d['address'] != 0)
        assert a1 == 8 and a2 == 8, (
            f"Expected 8 active Battle karts on both P1/P2, got {a1}/{a2}")
        assert mask1 == 0xFC and mask2 == 0xFC, f'Expected cpuMask=0xFC on both, got {hex(mask1)}/{hex(mask2)}'
        assert ticks1 > 100 and ticks1 == ticks2, f'Battle AI ticks mismatch: P1={ticks1}, P2={ticks2}'
        max_px = 0.0
        for i in range(8):
            p1p = p1['game']['drivers'][i]['position']
            p2p = p2['game']['drivers'][i]['position']
            for axis in range(2):
                dpx = abs(p1p[axis] - p2p[axis]) / 65536.0
                if dpx > max_px:
                    max_px = dpx
        assert max_px <= 6.0, f'8P CPU-filled Battle DESYNC! max delta={max_px:.2f}px'

        # Verify CPU-filled Battle also allocates all 8 players' identity tiles and
        # populates valid unique HUD IDs (0..7) without reading uninitialized stack.
        hud_lo = min(syms['sBattleHudIds'], syms['ring_identityAllocated']) & ~3
        hud_hi = max(syms['sBattleHudIds'] + 4, syms['ring_identityAllocated'] + 4)
        mp_hud = run_emu(a.runner, a.bios, a.rom, 2, 4300, ev2, dump_addr=hud_lo,
                         dump_words=(hud_hi - hud_lo + 3) // 4, ring=True)
        for slot, node in enumerate(mp_hud['nodes']):
            words = node['dump']
            alloc = words[(syms['ring_identityAllocated'] - hud_lo) // 4]
            hud_word = words[(syms['sBattleHudIds'] - hud_lo) // 4]
            hud_off = (syms['sBattleHudIds'] - hud_lo) & 3
            hud_bytes = [(hud_word >> ((hud_off + k) * 8)) & 0xFF if hud_off + k < 4
                         else (words[(syms['sBattleHudIds'] - hud_lo) // 4 + 1] >> ((hud_off + k - 4) * 8)) & 0xFF
                         for k in range(4)]
            assert all(x < 8 for x in hud_bytes) and len(set(hud_bytes)) == 4, (
                f'P{slot + 1} corrupt sBattleHudIds in 2P->8P CPU-fill Battle: {hud_bytes}')
            assert alloc == 0xFFFFFFFF, (
                f'P{slot + 1} expected all 8 identity sets allocated (0xFFFFFFFF) in CPU-fill Battle, got {hex(alloc)}')
        print(f'PASS 2P->8P Ring Link CPU-Filled Battle: 8 karts, cpuMask=0xFC, aiTicks={ticks1}, lockstep maxDelta={max_px:.2f}px, 8P identity+HUD OK!')


if __name__ == '__main__':
    main()
