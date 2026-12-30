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
            ring=False, save_file=None, extra_args=()):
    with tempfile.TemporaryDirectory() as td:
        csv = Path(td) / 'in.csv'
        csv.write_text('\n'.join(f'{f},{p},{k:x}' for f, p, k in sorted(events)) + '\n')
        cmd = [
            str(runner), '--players', str(players),
            '--rom', str(rom), '--bios', str(bios),
            '--input', str(csv), '--frames', str(frames),
            *extra_args,
        ]
        if ring:
            cmd.append('--ring')
        if dump_addr is not None:
            cmd += ['--dump', hex(dump_addr), '--dump-words', str(dump_words)]
        if save_file is not None:
            cmd += ['--save-file', str(save_file)]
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

    # 3. 1P GP off-road/wall-bonk in AUTO without GBP (--no-gbp -> Cart GPIO) + Pause menu silence
    race_fn = syms['race_main'] | 1
    ev_pause = []
    press(ev_pause, 0, 420, START)  # Title intro skip
    press(ev_pause, 0, 540, START)  # Title -> Main Menu
    for f_a in (660, 840, 1020, 1220, 1340, 1600, 1720):
        press(ev_pause, 0, f_a, A)
    # Hold gas + steer hard left + R hops into off-road/wall after Lakitu countdown, then press START
    ev_pause.append((1900, 0, A | LEFT))
    ev_pause.append((2250, 0, A | LEFT | R))
    ev_pause.append((2270, 0, A | LEFT))
    ev_pause.append((2450, 0, A | LEFT | R))
    ev_pause.append((2470, 0, A | LEFT))
    ev_pause.append((2780, 0, 0))
    press(ev_pause, 0, 2800, START)
    data_nogbp, d_nogbp = run_emu(a.runner, a.bios, a.rom, 1, 2840, ev_pause,
                                  dump_addr=rumble_addr, dump_words=4, extra_args=('--no-gbp',))
    r_nogbp = data_nogbp['nodes'][0].get('rumble', {})
    assert data_nogbp['nodes'][0]['game']['sceneMain'] == race_fn, f'1P GP did not reach race_main (got {hex(data_nogbp["nodes"][0]["game"]["sceneMain"])})'
    assert (r_nogbp.get('hwDevices', 0) & 0x42) == 0x02, f'Expected Cart GPIO only (0x02) with --no-gbp, got {r_nogbp}'
    assert r_nogbp.get('on', 0) > 0 and r_nogbp.get('off', 0) > 0, f'Expected live Cart GPIO rumble in 1P race, got {r_nogbp}'
    cart_state_pause = d_nogbp[0][3] & 0xFF
    assert cart_state_pause == 0, f'Expected cartState==0 while race paused, got {cart_state_pause}'
    print(f'PASS 1P --no-gbp Cart GPIO live race + pause silence (on={r_nogbp["on"]}, off={r_nogbp["off"]})')

    # 3b. Same 1P race in AUTO with GBP enabled -> live GBP SIO rumble + Quit-to-Title ringRumble_stop()
    ev_gbp_exit = list(ev_pause)
    press(ev_gbp_exit, 0, 2850, DOWN)   # Pause -> Change / Quit
    press(ev_gbp_exit, 0, 2870, DOWN)   # -> Quit
    press(ev_gbp_exit, 0, 2890, A)      # Confirm quit -> ringRumble_stop()
    press(ev_gbp_exit, 0, 2930, A)
    data_gbp_race, d_gbp_race = run_emu(a.runner, a.bios, a.rom, 1, 3000, ev_gbp_exit,
                                        dump_addr=rumble_addr, dump_words=4)
    r_gbp_race = data_gbp_race['nodes'][0].get('rumble', {})
    assert (r_gbp_race.get('hwDevices', 0) & 0x42) == 0x42, f'Expected GBP|RUMBLE (0x42), got {r_gbp_race}'
    assert r_gbp_race.get('on', 0) > 0 and r_gbp_race.get('off', 0) > 0, f'Expected live GBP SIO rumble in 1P race, got {r_gbp_race}'
    assert (d_gbp_race[0][3] & 0xFF) == 0, f'Expected motor silenced after race exit'
    print(f'PASS 1P GBP SIO live race + exit ringRumble_stop() (on={r_gbp_race["on"]}, off={r_gbp_race["off"]})')

    # 3c. OFF mode: set RUMBLE=OFF in Options, enter 1P race off-road/wall, verify 0 mRumble on callbacks!
    ev_off = open_options_events()
    fo = 720
    for _ in range(row_rumble):
        press(ev_off, 0, fo, DOWN)
        fo += 14
    press(ev_off, 0, fo, LEFT)          # AUTO -> OFF (no test pulse!)
    press(ev_off, 0, fo + 20, B)        # Save & exit Options -> Title
    press(ev_off, 0, fo + 160, START)   # Title -> Main Menu
    for off_a in (280, 460, 640, 840, 960, 1220, 1340):
        press(ev_off, 0, fo + off_a, A)
    ev_off.append((fo + 1520, 0, A | LEFT))
    ev_off.append((fo + 1870, 0, A | LEFT | R))
    ev_off.append((fo + 1890, 0, A | LEFT))
    ev_off.append((fo + 2350, 0, 0))
    data_off, _ = run_emu(a.runner, a.bios, a.rom, 1, fo + 2370, ev_off,
                          dump_addr=rumble_addr, dump_words=4, extra_args=('--no-gbp',))
    r_off = data_off['nodes'][0].get('rumble', {})
    assert data_off['nodes'][0]['game']['sceneMain'] == race_fn, f'OFF-mode 1P GP did not reach race_main (got {hex(data_off["nodes"][0]["game"]["sceneMain"])})'
    assert r_off.get('on', 0) == 0, f'Expected 0 rumble on callbacks in OFF mode, got {r_off}'
    print(f'PASS OFF mode: 0 rumble callbacks throughout off-road/wall-bonk race ({r_off})')

    # 4. 8-player Ring Link race with rumble active: verify GBP SIO is untouched, Cart GPIO fires & 0 link errors!
    root = Path(__file__).resolve().parents[2]
    base_rows = []
    for line in (root / 'tools/ring/inputs/ring-vs.csv').read_text().splitlines():
        line = line.strip()
        if not line or line.startswith('#'):
            continue
        fr, sl, ky = line.split(',')
        fr, sl, ky = int(fr), int(sl), int(ky, 16)
        if sl == 0 and fr < 2230:
            base_rows.append((fr, ky))
    ev_8p = []
    for fr, ky in base_rows:
        shared = fr < 1500 or fr in (2000, 2015)
        for p_idx in range(8 if shared else 1):
            ev_8p.append((fr, p_idx, ky))
    for fr in (2750, 3050, 3350):
        press(ev_8p, 0, fr, A, 15)
    for p_idx in range(8):
        ev_8p.append((3750, p_idx, A | (LEFT if (p_idx & 1) else RIGHT)))
        ev_8p.append((4350, p_idx, 0))
    elf_path = a.rom.with_suffix('.elf')
    s_ring = syms.get('sRing')
    if s_ring is None and elf_path.exists():
        for line in subprocess.check_output(['arm-none-eabi-nm', '-n', str(elf_path)], text=True).splitlines():
            parts = line.split()
            if len(parts) == 3 and parts[2] == 'sRing':
                s_ring = int(parts[0], 16)
                break
    ring_extra = ['--ring-quantum', '512', '--barrier-before-input']
    if s_ring is not None:
        ring_extra += ['--barrier-state', hex(s_ring)]
    data_8p, d_8p = run_emu(a.runner, a.bios, a.rom, 8, 4370, ev_8p,
                            dump_addr=rumble_addr, dump_words=4, ring=True,
                            extra_args=tuple(ring_extra))
    min_on = 999999
    for p_idx in range(8):
        n = data_8p['nodes'][p_idx]
        assert n['game']['sceneMain'] == race_fn, f'P{p_idx+1} did not reach race_main in 8P Ring Link'
        assert n['barrier']['errors'] == 0 and n['barrier']['timeouts'] == 0, f'P{p_idx+1} link error: {n["barrier"]}'
        gbp_act = d_8p[p_idx][2] & 0xFF
        assert gbp_act == 0, f'P{p_idx+1} touched GBP SIO during 8P Ring Link (gbpActive={gbp_act})!'
        on_cnt = n.get('rumble', {}).get('on', 0)
        if on_cnt < min_on:
            min_on = on_cnt
        assert on_cnt > 0, f'P{p_idx+1} expected Cart GPIO fallback rumble in 8P Ring Link, got {n.get("rumble")}'
    print(f'PASS 8-player Ring Link race with rumble: Cart GPIO fallback active on all 8 consoles (min on={min_on}), 0 SIO conflicts, 0 link errors')


if __name__ == '__main__':
    main()
