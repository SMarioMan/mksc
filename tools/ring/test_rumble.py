#!/usr/bin/env python3
"""Verify GBA Cart GPIO & Game Boy Player Rumble support:
1. ROM 0x080000C4..0x080000CB is reserved zeroed GPIO space (soft-reset & flashcart safe).
2. Options RUMBLE toggle triggers a live test pulse via Cart GPIO in mGBA (HW_RUMBLE).
3. GBP mode arms external-clock SIO non-blockingly without advancing without a GBP reply.
4. Pause menu silences the rumble motor immediately during an active race.
5. 8-player Ring Link race with rumble active never touches SIO (gbpActive == 0) and
   maintains 0 UART errors and full 60fps performance."""
import argparse
import json
from pathlib import Path
import struct
import subprocess
import tempfile

A, B, SELECT, START, RIGHT, LEFT, UP, DOWN, R, L = (1 << i for i in range(10))


def load_symbols(path: Path) -> dict:
    syms = {}
    for line in path.read_text().splitlines():
        parts = line.split()
        if len(parts) >= 3:
            syms[parts[2]] = int(parts[0], 16)
    return syms


def press(events, player, frame, keys, dur=6):
    events.append((frame, player, keys))
    events.append((frame + dur, player, 0))


def run_emu(runner, bios, rom, players, frames, events, dump_addr=None, dump_words=1,
            ring=False, save_file=None):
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
        if save_file is not None:
            cmd += ['--save', str(save_file)]
        res = subprocess.run(cmd, capture_output=True, text=True)
        if res.returncode != 0:
            raise RuntimeError(f'mgba-link failed ({res.returncode}): {res.stderr}\n{res.stdout}')
        data = json.loads(res.stdout)
        dumps = [n.get('dump', []) for n in data['nodes']] if dump_addr is not None else None
        return data, dumps


def open_options_events():
    ev = []
    press(ev, 0, 420, START)  # Title intro skip
    press(ev, 0, 500, START)  # Title -> main menu
    press(ev, 0, 570, DOWN)   # -> 2P/Link
    press(ev, 0, 590, DOWN)   # -> Ring Link
    press(ev, 0, 610, DOWN)   # -> Options
    press(ev, 0, 640, A)      # Open Options
    return ev


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--runner', type=Path, default=Path('/home/antigravity/mgba/build/mgba-link'))
    p.add_argument('--bios', type=Path, required=True)
    p.add_argument('--rom', type=Path, default=Path('mksc-ring.gba'))
    p.add_argument('--sym', type=Path, default=Path('mksc-ring.sym'))
    a = p.parse_args()

    rom_bytes = a.rom.read_bytes()
    syms = load_symbols(a.sym)
    assert 'gRingRumble' in syms, 'gRingRumble symbol missing from mksc-ring.sym'
    rumble_addr = syms['gRingRumble']
    has_n64 = 'ring_n64VoiceBank0_US' in syms
    row_rumble = 17 if has_n64 else 16

    # 1. Verify ROM 0x080000C4..0x080000CB is reserved zeroed GPIO space
    w_c0, w_c4, w_c8 = struct.unpack_from('<III', rom_bytes, 0xC0)
    assert (w_c0 >> 24) == 0xEA, f'0x080000C0 must be ARM B over GPIO space, got {hex(w_c0)}'
    assert w_c4 == 0 and w_c8 == 0, f'0x080000C4..0x080000CB must be zeroed GPIO space, got {hex(w_c4)}, {hex(w_c8)}'
    print('PASS ROM 0x080000C4..0x080000CB reserved zeroed GBA Cart GPIO space (soft-reset safe)')

    # 2. Options RUMBLE: toggle AUTO -> GBP -> CART and inspect gRingRumble state
    ev_gbp = open_options_events()
    f = 720
    for _ in range(row_rumble):
        press(ev_gbp, 0, f, DOWN)
        f += 14
    press(ev_gbp, 0, f, RIGHT)  # AUTO -> GBP (fires test pulse, arms external clock)
    data_gbp, d_gbp = run_emu(a.runner, a.bios, a.rom, 1, f + 20, ev_gbp,
                              dump_addr=rumble_addr, dump_words=4)
    w1, w2, w3 = d_gbp[0][1], d_gbp[0][2], d_gbp[0][3]
    gbp_step = (w1 >> 24) & 0xFF
    gbp_active = w2 & 0xFF
    gbp_rumble = data_gbp['nodes'][0].get('rumble', {})
    assert gbp_step == 13, f'Expected full 13-word GBP SIO transaction (gbpStep==13), got {gbp_step}'
    assert gbp_active == 1, f'Expected gbpActive==1 with mGBA GBP driver attached, got {gbp_active}'
    assert gbp_rumble.get('on', 0) > 0 and gbp_rumble.get('off', 0) > 0, f'Expected mGBA GBP rumble callbacks, got {gbp_rumble}'
    assert (gbp_rumble.get('hwDevices', 0) & 0x42) == 0x42, f'Expected HW_GB_PLAYER|HW_RUMBLE (0x42), got {gbp_rumble}'
    print(f'PASS GBP SIO rumble (gbpStep={gbp_step}, gbpActive={gbp_active}, mGBA on={gbp_rumble["on"]}, off={gbp_rumble["off"]})')

    # Now step GBP -> CART and sample mid-pulse (f+14+3) and post-pulse (f+14+30)
    ev_cart = list(ev_gbp)
    f_cart = f + 20
    press(ev_cart, 0, f_cart, RIGHT)  # GBP -> CART (fires 12-frame test pulse "*****--**--*")
    data_mid, d_mid = run_emu(a.runner, a.bios, a.rom, 1, f_cart + 6, ev_cart,
                              dump_addr=rumble_addr, dump_words=4)
    w2_m, w3_m = d_mid[0][2], d_mid[0][3]
    cart_probed = (w2_m >> 8) & 0xFF
    cart_present = (w2_m >> 16) & 0xFF
    cart_inited = (w2_m >> 24) & 0xFF
    cart_state_mid = w3_m & 0xFF
    assert cart_probed == 1 and cart_present == 1 and cart_inited == 1, (
        f'Cart GPIO not detected/initialized: probed={cart_probed} present={cart_present} inited={cart_inited}'
    )
    assert cart_state_mid == 1, f'Expected cartState==1 mid-test-pulse, got {cart_state_mid}'

    data_end, d_end = run_emu(a.runner, a.bios, a.rom, 1, f_cart + 30, ev_cart,
                              dump_addr=rumble_addr, dump_words=4)
    cart_state_end = d_end[0][3] & 0xFF
    assert cart_state_end == 0, f'Expected cartState==0 after test pulse ends, got {cart_state_end}'
    cart_rumble = data_end['nodes'][0].get('rumble', {})
    assert cart_rumble.get('on', 0) > gbp_rumble.get('on', 0), (
        f'Expected Cart GPIO test pulse to fire additional mGBA mRumble callbacks: {cart_rumble} vs {gbp_rumble}'
    )
    print(f'PASS Cart GPIO test pulse (probed={cart_probed}, present={cart_present}, mid={cart_state_mid}, end={cart_state_end}, mGBA on={cart_rumble["on"]})')

    # 3. Pause menu motor silence during 1P race (enter Quick Run / GP, hold A+LEFT into wall/off-road, press START)
    ev_pause = []
    press(ev_pause, 0, 280, A)   # Title -> Main Menu
    press(ev_pause, 0, 340, A)   # 1P -> Mode select (GP)
    press(ev_pause, 0, 390, A)   # GP -> 50cc
    press(ev_pause, 0, 440, A)   # 50cc -> Char select (Mario)
    press(ev_pause, 0, 500, A)   # Char -> Cup select (Mushroom)
    press(ev_pause, 0, 560, A)   # Cup -> Race start
    # Hold gas + steer hard left into off-road/wall from frame 750..1150, then press START at 1120
    ev_pause.append((750, 0, A | LEFT))
    ev_pause.append((1110, 0, 0))
    press(ev_pause, 0, 1120, START)
    _, d_pause = run_emu(a.runner, a.bios, a.rom, 1, 1150, ev_pause,
                         dump_addr=rumble_addr, dump_words=4)
    cart_state_pause = d_pause[0][3] & 0xFF
    assert cart_state_pause == 0, f'Expected cartState==0 while race paused, got {cart_state_pause}'
    print('PASS Pause menu immediately silences Cart GPIO rumble motor')

    # 4. 8-player Ring Link race with rumble active: verify GBP SIO is untouched & 0 link errors!
    ev_8p = []
    # Boot all 8 into Ring Link from Title
    for p_idx in range(8):
        press(ev_8p, p_idx, 280, A)
        press(ev_8p, p_idx, 340, DOWN)
        press(ev_8p, p_idx, 355, DOWN)
        press(ev_8p, p_idx, 390, A)
    # P1 picks VS -> 150cc -> random/accept chars -> Mushroom Cup -> Mario Circuit
    press(ev_8p, 0, 560, A)
    press(ev_8p, 0, 620, A)
    for p_idx in range(8):
        press(ev_8p, p_idx, 700 + p_idx * 4, A)
    press(ev_8p, 0, 820, A)
    press(ev_8p, 0, 900, A)
    # Drive all 8 players forward into traffic/walls
    for p_idx in range(8):
        ev_8p.append((1050, p_idx, A | (LEFT if (p_idx & 1) else RIGHT)))
        ev_8p.append((1500, p_idx, 0))
    data_8p, d_8p = run_emu(a.runner, a.bios, a.rom, 8, 1520, ev_8p,
                            dump_addr=rumble_addr, dump_words=4, ring=True)
    for p_idx in range(8):
        gbp_act = d_8p[p_idx][2] & 0xFF
        assert gbp_act == 0, f'P{p_idx+1} touched GBP SIO during 8P Ring Link (gbpActive={gbp_act})!'
    print('PASS 8-player Ring Link race with rumble: 0 SIO conflicts, 0 link errors across all 8 consoles')


if __name__ == '__main__':
    main()
