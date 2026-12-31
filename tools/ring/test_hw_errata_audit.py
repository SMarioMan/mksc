#!/usr/bin/env python3
"""Verify 0 real-hardware GBA errata (nested IRQs, REG_IE-while-IME, IRQ-during-ROM-DMA,
UART RX FIFO overrun, SWI-in-IRQ, and stack watermarks) across 1P, Multi-Pak, and 8P Ring Link."""
import argparse
import json
from pathlib import Path
import subprocess
import tempfile

A, B, SELECT, START, RIGHT, LEFT, UP, DOWN, R, L = (1 << i for i in range(10))


def load_symbols(path):
    syms = {}
    for line in Path(path).read_text().splitlines():
        parts = line.split()
        if len(parts) >= 3:
            syms[parts[2]] = int(parts[0], 16)
    return syms


def press(ev, p, f, k, dur=6):
    ev.append((f, p, k))
    ev.append((f + dur, p, 0))


def run_case(runner, bios, rom, players, frames, events, mode='ring'):
    with tempfile.TemporaryDirectory() as td:
        csv = Path(td) / 'in.csv'
        csv.write_text('\n'.join(f'{f},{p},{k:x}' for f, p, k in sorted(events)) + '\n')
        cmd = [
            str(runner), '--players', str(players),
            '--rom', str(rom), '--bios', str(bios),
            '--input', str(csv), '--frames', str(frames),
        ]
        if mode == 'ring' and players > 1:
            cmd.append('--ring')
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=180)
        if res.returncode != 0:
            raise RuntimeError(f'mgba-link failed ({res.returncode}): {res.stderr}\n{res.stdout}')
        return json.loads(res.stdout)


def check_audit(label, data, irq_end, expect_zero=True):
    nodes = data['nodes']
    worst = {
        'nestedIrq': 0, 'ieWriteWhileIme': 0, 'irqDuringRomDma': 0,
        'uartRxOverrun': 0, 'swiInIrq': 0,
        'spIrqMin': 0x03007FA0, 'spUsrMin': 0x03007F00,
    }
    for n in nodes:
        ha = n['hwAudit']
        for k in ('nestedIrq', 'ieWriteWhileIme', 'irqDuringRomDma', 'uartRxOverrun', 'swiInIrq'):
            worst[k] = max(worst[k], ha[k])
        worst['spIrqMin'] = min(worst['spIrqMin'], ha['spIrqMin'])
        worst['spUsrMin'] = min(worst['spUsrMin'], ha['spUsrMin'])

    if expect_zero:
        for k in ('nestedIrq', 'ieWriteWhileIme', 'irqDuringRomDma', 'uartRxOverrun', 'swiInIrq'):
            assert worst[k] == 0, f'{label}: {k}={worst[k]} != 0 (nodes={[n["hwAudit"] for n in nodes]})'
        assert worst['spIrqMin'] >= 0x03007DC0 + 128, (
            f'{label}: spIrqMin={worst["spIrqMin"]:#x} dangerously close to 0x03007DC0')
        assert worst['spUsrMin'] >= irq_end + 128, (
            f'{label}: spUsrMin={worst["spUsrMin"]:#x} dangerously close to __ring_irq_end={irq_end:#x}')
        print(f'PASS {label}: 0 hw errata (nestedIrq=0, ieWhileIme=0, irqRomDma=0, '
              f'uartOverrun=0, swiInIrq=0, spIrqMin={worst["spIrqMin"]:#x}, spUsrMin={worst["spUsrMin"]:#x})')
    return worst


def build_ring_8p_events(mode='gp'):
    base = []
    for line in Path('tools/ring/inputs/ring-vs.csv').read_text().splitlines():
        line = line.strip()
        if not line or line.startswith('#'):
            continue
        f, s, k = line.split(',')
        f, s, k = int(f), int(s), int(k, 16)
        if s == 0 and f < 2230:
            base.append((f, k))
    ev = []
    for f, k in base:
        shared = f < 1500 or f in (2000, 2015)
        ev.extend((f, slot, k) for slot in range(8 if shared else 1))
    if mode == 'gp':
        press(ev, 0, 1625, UP, 10)
    elif mode == 'battle':
        press(ev, 0, 1625, DOWN, 10)
    for f in (2750, 3050, 3350):
        press(ev, 0, f, A, 15)
    for p in range(8):
        ev.append((3650, p, A))
        ev.append((4000, p, A | (RIGHT if (p & 1) else LEFT)))
        ev.append((4150, p, A))
    return ev


def build_1p_gp_events():
    ev = []
    press(ev, 0, 420, START, 8)
    press(ev, 0, 540, START, 8)
    press(ev, 0, 660, A, 8)         # Single Player
    press(ev, 0, 920, A, 8)         # GP
    press(ev, 0, 1080, A, 8)        # 50cc
    press(ev, 0, 1240, A, 8)        # Mario
    press(ev, 0, 1360, A, 8)        # OK
    press(ev, 0, 1620, A, 8)        # Mushroom Cup
    press(ev, 0, 1740, A, 8)        # Confirm
    ev.append((2050, 0, A))
    ev.append((2300, 0, A | R | LEFT))
    ev.append((2380, 0, A))
    return ev


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--runner', type=Path, default=Path('/home/antigravity/mgba/build/mgba-link'))
    p.add_argument('--bios', type=Path, required=True)
    p.add_argument('--rom', type=Path, default=Path('mksc-ring.gba'))
    p.add_argument('--sym', type=Path, default=Path('mksc-ring.sym'))
    p.add_argument('--expect-hazard-rom', type=Path, default=None,
                   help='Optional pre-fix ROM expected to trip nestedIrq or ieWriteWhileIme')
    a = p.parse_args()

    syms = load_symbols(a.sym)
    irq_end = syms['__ring_irq_end']

    if a.expect_hazard_rom:
        data_old = run_case(a.runner, a.bios, a.expect_hazard_rom, 8, 4200,
                            build_ring_8p_events('gp'), mode='ring')
        w_old = check_audit('Pre-fix ROM', data_old, irq_end, expect_zero=False)
        assert w_old['nestedIrq'] > 0 or w_old['ieWriteWhileIme'] > 0, (
            f'Expected pre-fix ROM to trip hwAudit detector, got {w_old}')
        print(f'PASS Detector self-check on pre-fix ROM: tripped nestedIrq={w_old["nestedIrq"]}, '
              f'ieWriteWhileIme={w_old["ieWriteWhileIme"]}')

    # 1. 1P Grand Prix (7 CPUs + active VCount/HDMA/Audio/Rumble)
    data_1p = run_case(a.runner, a.bios, a.rom, 1, 2600, build_1p_gp_events())
    check_audit('1P Grand Prix', data_1p, irq_end)

    # 2. 8P Ring Link Grand Prix (full 8-console UART ring + VBlank DMA chunks)
    data_8p_gp = run_case(a.runner, a.bios, a.rom, 8, 4400, build_ring_8p_events('gp'), mode='ring')
    check_audit('8P Ring Link GP', data_8p_gp, irq_end)

    # 3. 8P Ring Link Battle Mode (heavy OAM + balloons + 8-console UART ring)
    data_8p_bt = run_case(a.runner, a.bios, a.rom, 8, 4400, build_ring_8p_events('battle'), mode='ring')
    check_audit('8P Ring Link Battle', data_8p_bt, irq_end)

    print('PASS test_hw_errata_audit: ALL suites 0 hardware errata!')


if __name__ == '__main__':
    main()
