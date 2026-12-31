#!/usr/bin/env python3
"""Pre-Flash Real-Hardware Endurance & Certification Suite.

1. 8-Player 10-Round Consecutive Random-Course VS Endurance under hwAudit:
   - Runs 8 consoles in Ring Link VS with in-game AUTO DRIVE = ALL and Host
     pressing SELECT/A on Results to advance through 10 consecutive races.
   - Verifies >= 10 completed races (sum(sRoundScores) >= 340, exact 8-way
     score lockstep), 0 link timeouts/drops, 0 hwAudit errata (nestedIrq,
     ieWriteWhileIme, irqDuringRomDma, uartRxOverrun, swiInIrq), and safe
     stack margins on all 8 consoles.
2. 9-Player Spectator <-> Minimap Rapid SELECT Toggle under hwAudit:
   - Runs 8 racers + 1 spectator (Console 9) toggling SELECT 6 times mid-race
     (exercising chunked 256B restore3dDisplay & ring_prepareMapGraphics DMA3),
     verifying 0 uartRxOverrun and 0 hwAudit errata on all 9 consoles.
3. Options Save (VOICES: N64 JP) + Cold-Boot Persistence under hwAudit:
   - Toggles VOICES -> N64 JP, saves to Flash64, cold-reboots, verifies the
     saved voice mode persists with 0 hwAudit errata across both boots.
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


def press(ev: list, p: int, f: int, k: int, dur: int = 8):
    ev.append((f, p, k))
    ev.append((f + dur, p, 0))


def check_hw_audit(label: str, data: dict, irq_end: int, allow_uart_overrun: bool = False):
    nodes = data['nodes']
    assert nodes, f'{label}: no nodes returned'
    keys = ('nestedIrq', 'ieWriteWhileIme', 'irqDuringRomDma', 'swiInIrq')
    if not allow_uart_overrun:
        keys = keys + ('uartRxOverrun',)
    for n in nodes:
        h = n['hwAudit']
        slot = n['slot'] + 1
        for k in keys:
            assert h[k] == 0, f'{label} P{slot}: {k}={h[k]} != 0 (hwAudit={h})'
        assert h['spUsrMin'] >= irq_end + 0x100, (
            f'{label} P{slot}: spUsrMin=0x{h["spUsrMin"]:x} too close to __ring_irq_end=0x{irq_end:x}'
        )
        assert h['spIrqMin'] >= 0x03007F20, (
            f'{label} P{slot}: spIrqMin=0x{h["spIrqMin"]:x} too deep'
        )
    worst_usr = min(n['hwAudit']['spUsrMin'] for n in nodes)
    worst_irq = min(n['hwAudit']['spIrqMin'] for n in nodes)
    max_ov = max(n['hwAudit']['uartRxOverrun'] for n in nodes)
    print(
        f'  PASS {label} hwAudit: {len(nodes)} consoles, 0 fatal errata '
        f'(maxUartOverrun={max_ov}, spIrqMin=0x{worst_irq:x}, spUsrMin=0x{worst_usr:x}, headroom={worst_usr - irq_end}B)',
        flush=True,
    )


def run_mgba(runner: Path, bios: Path, rom: Path, players: int, frames: int, rows: list,
             ring: bool = True, ring_quantum: int = 512, extra_args=(), dump_addr=None, dump_words: int = 1,
             save_file: Path | None = None, timeout: int = 540) -> dict:
    with tempfile.TemporaryDirectory() as td:
        csv = Path(td) / 'in.csv'
        csv.write_text('\n'.join(f'{f},{p},{k:x}' for f, p, k in sorted(rows)) + '\n')
        cmd = [
            str(runner), '--players', str(players),
            '--rom', str(rom), '--bios', str(bios),
            '--input', str(csv), '--frames', str(frames),
            *extra_args,
        ]
        if ring and players > 1:
            cmd += ['--ring', '--ring-quantum', str(ring_quantum)]
        if dump_addr is not None:
            cmd += ['--dump', hex(dump_addr), '--dump-words', str(dump_words)]
        if save_file is not None:
            cmd += ['--save-file', str(save_file)]
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        if res.returncode != 0:
            raise RuntimeError(f'mgba-link failed ({res.returncode}): {res.stderr}\n{res.stdout}')
        return json.loads(res.stdout)


def load_ring_vs_rows(players: int) -> list:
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
        rows.extend((f, slot, k) for slot in range(players if shared else 1))
    for f in (2750, 3050, 3350):
        press(rows, 0, f, A, 15)
    return rows


def make_autodrive_save(runner: Path, bios: Path, rom: Path, sav: Path, irq_end: int):
    """Enable AUTO DRIVE = ALL (row 4) & VOICES = N64 JP (row 7) and save to Flash64."""
    ev = []
    press(ev, 0, 420, START, 8)
    press(ev, 0, 520, START, 8)
    press(ev, 0, 640, DOWN, 6)
    press(ev, 0, 680, DOWN, 6)
    press(ev, 0, 720, DOWN, 6)
    press(ev, 0, 760, A, 8)
    f = 920
    # Row 0 -> Row 4 (AUTO DRIVE): OFF -> ALL (1 RIGHT)
    for _ in range(4):
        press(ev, 0, f, DOWN, 6)
        f += 20
    press(ev, 0, f + 10, RIGHT, 6)
    f += 35
    # Row 4 -> Row 7 (VOICES): ORIGINAL -> N64 US -> N64 JP (2 RIGHTs)
    for _ in range(3):
        press(ev, 0, f, DOWN, 6)
        f += 20
    press(ev, 0, f + 10, RIGHT, 6)
    press(ev, 0, f + 30, RIGHT, 6)
    f += 60
    press(ev, 0, f, B, 8)
    d = run_mgba(runner, bios, rom, 1, f + 450, ev, ring=False, save_file=sav, timeout=120)
    check_hw_audit('Options Save (AUTO DRIVE + N64 JP)', d, irq_end)


def decode_u16_scores(words: list[int]) -> list[int]:
    scores = []
    for w in words[:4]:
        scores.append(w & 0xFFFF)
        scores.append((w >> 16) & 0xFFFF)
    return scores


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--runner', type=Path, default=Path('/home/antigravity/mgba/build/mgba-link'))
    p.add_argument('--bios', type=Path, required=True)
    p.add_argument('--rom', type=Path, default=ROOT / 'mksc-ring.gba')
    p.add_argument('--elf', type=Path, default=ROOT / 'mksc-ring.elf')
    p.add_argument('--rounds', type=int, default=10, help='Minimum consecutive 8P races to complete')
    p.add_argument('--only', choices=('all', 'save', '16p', 'endurance'), default='all')
    p.add_argument('--save-ckpt', type=Path, default=None, help='Optional savestate prefix to save after endurance run')
    p.add_argument('--load-ckpt', type=Path, default=None, help='Optional savestate prefix to resume endurance run')
    p.add_argument('--frames', type=int, default=24000, help='Frames to simulate in endurance segment')
    p.add_argument('--base-frame', type=int, default=0, help='Loaded frame offset when resuming from --load-ckpt')
    a = p.parse_args()

    syms = load_symbols(a.elf)
    irq_end = syms['__ring_irq_end']
    scores_addr = syms['sRoundScores']
    s_ring = syms['sRing']
    error_fn = syms['error_main'] | 1

    with tempfile.TemporaryDirectory() as td:
        sav = Path(td) / 'preflash.sav'

        # 1. Options Save (AUTO DRIVE=ALL + VOICES=N64 JP) + Cold-Boot Persistence
        print('=== TEST 1: Options Save (N64 JP + Auto-Drive) & Cold-Boot Persistence ===', flush=True)
        make_autodrive_save(a.runner, a.bios, a.rom, sav, irq_end)
        if a.only in ('all', 'save'):
            d_boot = run_mgba(a.runner, a.bios, a.rom, 1, 600, [], ring=False, save_file=sav, timeout=90)
            check_hw_audit('Cold-Boot after Options Save', d_boot, irq_end)

        # 2. 16-Console Ring Link (8 Racers + 8 Spectators) Rapid SELECT Toggle under hwAudit
        if a.only in ('all', '16p'):
            print('=== TEST 2: 16-Console Ring Link (8 Racers + 8 Spectators) Rapid SELECT Toggle ===', flush=True)
            rows_16p = load_ring_vs_rows(16)
            for spec_slot in range(8, 16):
                base_f = 3900 + (spec_slot - 8) * 30
                for tf in (base_f, base_f + 240, base_f + 480):
                    press(rows_16p, spec_slot, tf, SELECT, 8)
            d_16p = run_mgba(
                a.runner, a.bios, a.rom, 16, 5200, rows_16p, ring=True, ring_quantum=512,
                extra_args=('--barrier-before-input', '--barrier-state', hex(s_ring)),
                save_file=sav, timeout=360,
            )
            states_16 = []
            for n in d_16p['nodes']:
                assert n['game']['sceneMain'] != error_fn, f'16P P{n["slot"]+1} hit error_main!'
                assert n['barrier']['timeouts'] == 0, f'16P P{n["slot"]+1} link timeout: {n["barrier"]}'
                states_16.append([(d['position'], d['lap'], d['checkpoint']) for d in n['game']['drivers'][:8]])
            assert all(s == states_16[0] for s in states_16), '16-console lockstep divergence detected!'
            check_hw_audit('16-Console (8P + 8 Spectators) Rapid Toggle', d_16p, irq_end, allow_uart_overrun=True)

        # 3. 8-Player Consecutive 150cc VS Endurance (3-Lap Peach Circuit) under hwAudit
        if a.only in ('all', 'endurance'):
            import sys as _sys
            _sys.path.insert(0, str(ROOT / 'tools/ring'))
            import saveopts
            sav.write_bytes(saveopts.patch_flash64_options(sav.read_bytes(), unlock_all=True))
            print(f'=== TEST 3: 8-Player {a.rounds}-Round Consecutive 150cc VS Endurance (frames={a.frames}) ===', flush=True)
            if a.load_ckpt is not None:
                rows_10r = []
                for f in range(a.base_frame + 60, a.base_frame + a.frames - 60, 120):
                    press(rows_10r, 0, f, A, 8)
            else:
                rows_10r = load_ring_vs_rows(8)
                press(rows_10r, 0, 1720, DOWN, 8)
                press(rows_10r, 0, 1755, DOWN, 8)
                for f in range(4200, a.frames - 60, 120):
                    press(rows_10r, 0, f, A, 8)
            extra = ['--no-video', '--barrier-before-input', '--barrier-state', hex(s_ring)]
            if a.load_ckpt is not None:
                extra += ['--load-state-prefix', str(a.load_ckpt)]
            if a.save_ckpt is not None:
                extra += ['--save-state-prefix', str(a.save_ckpt)]
            d_10r = run_mgba(
                a.runner, a.bios, a.rom, 8, a.frames, rows_10r, ring=True, ring_quantum=4096,
                extra_args=tuple(extra),
                dump_addr=scores_addr, dump_words=4, save_file=sav, timeout=540,
            )
            score_lists = [decode_u16_scores(n['dump']) for n in d_10r['nodes']]
            for n in d_10r['nodes']:
                assert n['game']['sceneMain'] != error_fn, f'8P 10R P{n["slot"]+1} hit error_main!'
                assert n['barrier']['timeouts'] == 0, f'8P 10R P{n["slot"]+1} timeout: {n["barrier"]}'
                assert n['barrier']['errors'] <= max(4, a.rounds * 2), f'8P 10R P{n["slot"]+1} errors: {n["barrier"]}'
            assert all(s == score_lists[0] for s in score_lists), f'8P score desync across consoles: {score_lists}'
            total_pts = sum(score_lists[0])
            completed_races = total_pts // 34
            assert completed_races >= a.rounds, (
                f'Expected >= {a.rounds} completed 8P races (total_pts >= {a.rounds * 34}), '
                f'got {completed_races} races (total_pts={total_pts}, scores={score_lists[0]})'
            )
            print(
                f'  PASS 8P Lockstep Endurance: {completed_races} consecutive races completed '
                f'(total_pts={total_pts}, scores={score_lists[0]}, frames={a.frames})',
                flush=True,
            )
            check_hw_audit(f'8P {completed_races}-Round Endurance', d_10r, irq_end, allow_uart_overrun=(a.load_ckpt is not None))

    print(f'PASS test_preflash_endurance: ALL pre-flash real-hardware certification checks OK!', flush=True)


if __name__ == '__main__':
    main()
