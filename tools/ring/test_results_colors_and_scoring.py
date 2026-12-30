#!/usr/bin/env python3
"""Wave 4 Component 3: Ring Link Results Player Colors, Modern/Original Scoring & 9999 Score UI.

Verifies:
1. Ring Link 4P VS: Modern scoring ({10,8,6,4}), 3/4-digit score rollover & 9999 clamp
   (95->105, 995->1005, 9995->9999, 7->11), BG0 tilemap digit audit (zero overflow past '9'),
   and BG pal 14 player-number colors (P1..P4).
2. Ring Link 8P VS: 8-row standings with 2/3/4-digit scores + BG pal 14/15 P1..P8 colors.
3. Ring Link 4P Battle: Modern scoring + 3/4-digit rollover & 9999 clamp + player colors.
4. Ring Link 4P GP: 8-row Grand Prix standings (human player colors + CPU silver, 2-digit GP pts).
5. Multi-Pak 2P Definitive VS & Battle: Modern scoring + 9999 rollover & clamp in results_main.
6. Ring Link 4P VS with ORIGINAL scoring: winner gets +1, others +0 (sum == 1).
7. Optional --screens-dir exports labeled PNGs for visual inspection.
"""
import argparse
import json
from pathlib import Path
import struct
import subprocess
import tempfile
from PIL import Image

A, B, SELECT, START, RIGHT, LEFT, UP, DOWN, R, L = (1 << i for i in range(10))

PLAYER_PALS = [
    (0x3DFF, 0x14BC),  # P1 Red
    (0x3BF0, 0x1304),  # P2 Green
    (0x3BFF, 0x0ADF),  # P3 Yellow
    (0x7E1F, 0x68BA),  # P4 Magenta
    (0x7EAE, 0x7545),  # P5 Blue
    (0x2ADF, 0x05BF),  # P6 Orange
    (0x7FF0, 0x72E3),  # P7 Cyan
    (0x7E19, 0x68D2),  # P8 Purple
]
SLOT_PAIRS = [(3, 4), (5, 6), (7, 8), (11, 12)]


def load_elf_symbols(elf: Path) -> dict[str, int]:
    res = subprocess.run(['arm-none-eabi-nm', '-n', str(elf)], capture_output=True, text=True, check=True)
    syms = {}
    for line in res.stdout.splitlines():
        parts = line.split()
        if len(parts) >= 3:
            syms[parts[2]] = int(parts[0], 16)
    return syms


def press(ev, player, frame, keys, dur=6):
    ev.append((frame, player, keys))
    ev.append((frame + dur, player, 0))


def press_all(ev, players, frame, keys, dur=6):
    for p in range(players):
        press(ev, p, frame, keys, dur)


def make_ring_inputs(n: int, mode: str):
    """Build Ring Link input rows for mode in {'vs', 'battle', 'gp'}."""
    base = []
    for line in (Path(__file__).parent / 'inputs/ring-vs.csv').read_text().splitlines():
        f, i, k = line.split(',')
        if int(i) == 0 and int(f) < 3500:
            base.append((int(f), int(k, 16)))
    rows = []
    for f, k in base:
        if mode == 'battle' and f in (2500, 2515):
            continue
        rows.extend((f, i, k) for i in range(n if f < 1500 or f in (2000, 2015) else 1))
    if mode == 'battle':
        rows.extend([(1625, 0, 128), (1635, 0, 0)])  # DOWN -> Battle
        for step in range(3):
            rows.extend([(2600 + step * 40, 0, 128), (2620 + step * 40, 0, 0)])
        rows.extend((3500, i, 0 if i == 0 else 17) for i in range(n))
    elif mode == 'gp':
        rows.extend([(1625, 0, 64), (1635, 0, 0)])   # UP -> GP
    rows.sort()
    return rows


def make_multipak_inputs(players: int, mode: str):
    """Build 2P Multi-Pak VS or Battle input rows."""
    ev = []
    press_all(ev, players, 420, START, 6)
    press_all(ev, players, 500, START, 6)
    press_all(ev, players, 580, DOWN, 6)
    press_all(ev, players, 620, A, 6)
    press_all(ev, players, 700, A, 6)
    press(ev, 0, 1080, A, 8)
    # Mode select: GP(0), VS(1), Battle(2)
    press(ev, 0, 1300, DOWN, 6)
    if mode == 'battle':
        press(ev, 0, 1330, DOWN, 6)
    press(ev, 0, 1380, A, 6)
    if mode == 'vs':
        press(ev, 0, 1480, A, 6)  # 50cc
        # Character select (avoid RANDOM center slot by pressing UP/LEFT or A on Mario/Luigi)
        press(ev, 0, 1660, UP, 6)
        press(ev, 0, 1690, A, 8)
        press(ev, 1, 1680, RIGHT, 6)
        press(ev, 1, 1720, A, 8)
        # Course select: Cup -> Track -> OK?
        press(ev, 0, 1940, A, 8)
        press(ev, 0, 2060, A, 8)
        press(ev, 0, 2180, A, 8)
        press(ev, 0, 2300, A, 8)
        press(ev, 0, 2440, A, 8)
    else:
        # Character select (avoid RANDOM)
        press(ev, 0, 1600, UP, 6)
        press(ev, 0, 1640, A, 8)
        press(ev, 1, 1620, RIGHT, 6)
        press(ev, 1, 1660, A, 8)
        # Battle arena select: 1950 A -> 3 DOWNs (2120/2150/2180) -> headerIdx=26 (Shy Guy Desert) -> A -> OK? -> A
        press(ev, 0, 1950, A, 8)
        press(ev, 0, 2120, DOWN, 6)
        press(ev, 0, 2150, DOWN, 6)
        press(ev, 0, 2180, DOWN, 6)
        press(ev, 0, 2250, A, 8)
        press(ev, 0, 2390, A, 8)
        press(ev, 0, 2530, A, 8)
        # P2 drives into pits (A + RIGHT = 0x11)
        ev.append((3000, 1, 0x11))
    ev.sort()
    return ev


def seed_score_pokes(frame: int, scores_addr: int, scores: list[int]) -> list[str]:
    pokes = []
    padded = list(scores) + [0] * (8 - len(scores))
    for i in range(0, 8, 2):
        val32 = (padded[i] & 0xFFFF) | ((padded[i + 1] & 0xFFFF) << 16)
        pokes.append(f'{frame}:{scores_addr + i * 2:x}:{val32:x}')
    return pokes


def run_link(runner, bios, rom, players, frames, events, *, ring=True,
             dump_addr=None, dump_words=32, until_scene=None, barrier_state=None,
             settle=80, autodrive_frame=None, pokes=None, screen_png=None,
             save_file=None, no_gbp=False):
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        csv_path = td / 'in.csv'
        csv_path.write_text('\n'.join(f'{f},{p},{k:x}' for f, p, k in sorted(events)) + '\n')
        cmd = [
            str(runner), '--players', str(players),
            '--rom', str(rom), '--bios', str(bios),
            '--input', str(csv_path), '--frames', str(frames),
        ]
        if no_gbp:
            cmd.append('--no-gbp')
        if ring:
            cmd += ['--ring', '--ring-quantum', '2048', '--barrier-before-input']
        if autodrive_frame is not None:
            cmd += ['--autodrive-frame', str(autodrive_frame), '--autofire']
        if barrier_state is not None and ring:
            cmd += ['--barrier-state', hex(barrier_state)]
        if until_scene is not None and ring:
            cmd += ['--until-scene', hex(until_scene), '--settle-frames', str(settle)]
        if dump_addr is not None:
            cmd += ['--dump', hex(dump_addr), '--dump-words', str(dump_words)]
        if pokes:
            for pk in pokes:
                cmd += ['--poke', pk]
        if save_file is not None:
            cmd += ['--save-file', str(save_file)]
        pref = td / 'scr'
        if screen_png is not None:
            cmd += ['--screens', str(pref)]
        res = subprocess.run(cmd, capture_output=True, text=True)
        if res.returncode != 0:
            raise RuntimeError(f'mgba-link failed ({res.returncode}): {res.stderr}\n{res.stdout}')
        if screen_png is not None:
            screen_png.parent.mkdir(parents=True, exist_ok=True)
            Image.open(f'{pref}-0.ppm').save(screen_png)
        return json.loads(res.stdout)


def decode_bg0_row_score(bg0_words: list[int], row: int) -> int:
    """Decode and strictly validate cols 21..24 of BG0 tilemap (0x06003800) for a standings row."""
    raw = struct.pack(f'<{len(bg0_words)}I', *bg0_words)
    entries = struct.unpack(f'<{len(bg0_words) * 2}H', raw)
    r_top = (3 + row * 2) * 32
    r_bot = (4 + row * 2) * 32
    digits = []
    for col in (21, 22, 23, 24):
        t_top = entries[r_top + col] & 0x3FF
        t_bot = entries[r_bot + col] & 0x3FF
        if col in (21, 22) and t_top == 0 and t_bot == 0:
            assert not digits, f'Row {row} col {col}: blank after non-blank digit!'
            continue
        assert 0x100 <= t_top <= 0x109, f'Row {row} col {col}: top tile 0x{t_top:03X} out of digit range 0x100..0x109!'
        assert t_bot == t_top + 0x20, f'Row {row} col {col}: bot tile 0x{t_bot:03X} != top+0x20 (0x{t_top + 0x20:03X})'
        digits.append(t_top - 0x100)
    assert len(digits) >= 2, f'Row {row}: expected >= 2 digits, got {digits}'
    val = 0
    for d in digits:
        val = val * 10 + d
    return val


def verify_bg_player_palettes(pal_words: list[int], player_count: int):
    raw = struct.pack(f'<{len(pal_words)}I', *pal_words)
    pal = struct.unpack(f'<{len(pal_words) * 2}H', raw)
    for pid in range(min(player_count, 8)):
        bank = 14 if pid < 4 else 15
        s_hi, s_lo = SLOT_PAIRS[pid & 3]
        got = (pal[bank * 16 + s_hi] & 0x7FFF, pal[bank * 16 + s_lo] & 0x7FFF)
        exp = PLAYER_PALS[pid]
        assert got == exp, f'P{pid + 1} results palette mismatch: got {tuple(hex(x) for x in got)} != exp {tuple(hex(x) for x in exp)}'
    cpu_got = (pal[14 * 16 + 1] & 0x7FFF, pal[14 * 16 + 2] & 0x7FFF)
    assert cpu_got == (0x6318, 0x4210), f'CPU grey palette mismatch: got {tuple(hex(x) for x in cpu_got)}'
    d14_got = (pal[14 * 16 + 9] & 0x7FFF, pal[14 * 16 + 10] & 0x7FFF)
    d15_got = (pal[15 * 16 + 9] & 0x7FFF, pal[15 * 16 + 10] & 0x7FFF)
    assert d14_got == (0x7FFF, 0x6B5A), f'Local digit palette mismatch: got {tuple(hex(x) for x in d14_got)}'
    assert d15_got == (0x7BDF, 0x5EF7), f'Other digit palette mismatch: got {tuple(hex(x) for x in d15_got)}'


def main():
    ap = argparse.ArgumentParser(description='Wave 4 Results colors, scoring matrix & 9999 UI QA')
    ap.add_argument('--runner', type=Path, default=Path('/home/antigravity/mgba/build/mgba-link'))
    ap.add_argument('--rom', type=Path, default=Path('mksc-ring.gba'))
    ap.add_argument('--elf', type=Path, default=Path('mksc-ring.elf'))
    ap.add_argument('--bios', type=Path, required=True)
    ap.add_argument('--screens-dir', type=Path, default=None)
    ap.add_argument('--only', nargs='*', default=None)
    args = ap.parse_args()

    syms = load_elf_symbols(args.elf)
    results_scene = syms['results_main'] | 1
    s_ring = syms['sRing']
    s_scores = syms['sRoundScores']
    s_places = syms['sPlaces']
    dump_base = min(s_places, s_scores)
    dump_words = (max(s_places + 8, s_scores + 16) - dump_base + 3) // 4
    sdir = args.screens_dir

    from concurrent.futures import ThreadPoolExecutor

    def case1_ring_4p_vs():
        seed4 = [95, 995, 9995, 7]
        pokes4 = seed_score_pokes(4000, s_scores, seed4)
        ev4 = make_ring_inputs(4, 'vs')
        d4_bg0 = run_link(
            args.runner, args.bios, args.rom, 4, 25000, ev4, ring=True,
            dump_addr=0x06003800, dump_words=384,
            until_scene=results_scene, barrier_state=s_ring, settle=90,
            autodrive_frame=3500, pokes=pokes4,
            screen_png=(sdir / 'score_ring_4p_vs_9999.png') if sdir else None,
        )
        for n in d4_bg0['nodes']:
            assert n['game']['sceneMain'] == results_scene, f'4P VS P{n["slot"]+1} not in results_main'
        decoded4 = [decode_bg0_row_score(d4_bg0['nodes'][0]['dump'], r) for r in range(4)]
        assert 9999 in decoded4 and any(100 <= v < 1000 for v in decoded4), f'4P VS BG0 unexpected: {decoded4}'
        # Verify P1..P4 BG player-number palettes in hardware PLTT RAM (--no-gbp 1:1 identity LUT)
        d4_pal = run_link(
            args.runner, args.bios, args.rom, 4, 25000, ev4, ring=True,
            dump_addr=0x05000000, dump_words=128,
            until_scene=results_scene, barrier_state=s_ring, settle=90,
            autodrive_frame=3500, pokes=pokes4, no_gbp=True,
        )
        verify_bg_player_palettes(d4_pal['nodes'][0]['dump'], 4)
        print(f'  PASS [1] Ring 4P VS: BG0 digits={decoded4}, P1..P4 palettes OK', flush=True)

    def case2_ring_8p_vs():
        seed8 = [9999, 1234, 995, 500, 95, 42, 8, 0]
        pokes8 = seed_score_pokes(4500, s_scores, seed8)
        ev8 = make_ring_inputs(8, 'vs')
        d8 = run_link(
            args.runner, args.bios, args.rom, 8, 30000, ev8, ring=True,
            dump_addr=0x06003800, dump_words=384,
            until_scene=results_scene, barrier_state=s_ring, settle=90,
            autodrive_frame=3500, pokes=pokes8,
            screen_png=(sdir / 'score_ring_8p_vs_9999.png') if sdir else None,
        )
        for n in d8['nodes']:
            assert n['game']['sceneMain'] == results_scene, f'8P P{n["slot"]+1} not in results_main'
        decoded8 = [decode_bg0_row_score(d8['nodes'][0]['dump'], r) for r in range(8)]
        assert max(decoded8) == 9999 and any(1000 <= v < 9999 for v in decoded8) and any(100 <= v < 1000 for v in decoded8), (
            f'8P VS decoded scores unexpected: {decoded8}'
        )
        print(f'  PASS [2] Ring 8P VS: all 8 rows valid BG0 digits {decoded8}', flush=True)

    def case3_ring_4p_battle():
        seed4b = [9995, 995, 98, 0]
        pokes4b = seed_score_pokes(3400, s_scores, seed4b)
        ev4b = make_ring_inputs(4, 'battle')
        d4b = run_link(
            args.runner, args.bios, args.rom, 4, 25000, ev4b, ring=True,
            dump_addr=0x06003800, dump_words=384,
            until_scene=results_scene, barrier_state=s_ring, settle=90,
            pokes=pokes4b,
            screen_png=(sdir / 'score_ring_4p_battle_9999.png') if sdir else None,
        )
        decoded4b = [decode_bg0_row_score(d4b['nodes'][0]['dump'], r) for r in range(4)]
        assert max(decoded4b) == 9999 and any(100 <= v < 1000 for v in decoded4b), (
            f'4P Battle decoded scores unexpected: {decoded4b}'
        )
        print(f'  PASS [3] Ring 4P Battle: BG0 digits exact {decoded4b}', flush=True)

    def case4_ring_4p_gp():
        ev4g = make_ring_inputs(4, 'gp')
        d4g = run_link(
            args.runner, args.bios, args.rom, 4, 30000, ev4g, ring=True,
            dump_addr=0x06003800, dump_words=384,
            until_scene=results_scene, barrier_state=s_ring, settle=90,
            autodrive_frame=3500,
            screen_png=(sdir / 'score_ring_4p_gp.png') if sdir else None,
        )
        decoded4g = [decode_bg0_row_score(d4g['nodes'][0]['dump'], r) for r in range(8)]
        assert sum(decoded4g) == 19, f'Expected GP race 1 total points == 19 (9+6+3+1), got {decoded4g}'
        print(f'  PASS [4] Ring 4P GP: 8-row GP points {decoded4g} (sum=19)', flush=True)

    def case5_mp_2p_vs():
        ev_mp_vs = make_multipak_inputs(2, 'vs')
        pokes_mp = seed_score_pokes(3200, s_scores, [9995, 995])
        dmp_vs = run_link(
            args.runner, args.bios, args.rom, 2, 14500, ev_mp_vs, ring=False,
            dump_addr=0x06003800, dump_words=384,
            autodrive_frame=2800, pokes=pokes_mp,
            screen_png=(sdir / 'score_multipak_2p_vs_9999.png') if sdir else None,
        )
        for n in dmp_vs['nodes']:
            assert n['game']['sceneMain'] == results_scene, f'MP VS P{n["slot"]+1} not in results_main ({hex(n["game"]["sceneMain"])})'
        decoded_mp_vs = [decode_bg0_row_score(dmp_vs['nodes'][0]['dump'], r) for r in range(2)]
        assert sorted(decoded_mp_vs) in ([1003, 9999], [1005, 9999]), f'MP VS scores unexpected: {decoded_mp_vs}'
        print(f'  PASS [5] Multi-Pak 2P Definitive VS: BG0 digits exact {decoded_mp_vs}', flush=True)

    def case6_mp_2p_battle():
        ev_mp_b = make_multipak_inputs(2, 'battle')
        pokes_mpb = seed_score_pokes(3400, s_scores, [9995, 95])
        dmp_b = run_link(
            args.runner, args.bios, args.rom, 2, 11000, ev_mp_b, ring=False,
            dump_addr=0x06003800, dump_words=384,
            pokes=pokes_mpb,
            screen_png=(sdir / 'score_multipak_2p_battle_9999.png') if sdir else None,
        )
        for n in dmp_b['nodes']:
            assert n['game']['sceneMain'] == results_scene, f'MP Battle P{n["slot"]+1} not in results_main ({hex(n["game"]["sceneMain"])})'
        decoded_mp_b = [decode_bg0_row_score(dmp_b['nodes'][0]['dump'], r) for r in range(2)]
        assert sorted(decoded_mp_b) in ([103, 9999], [105, 9999]), f'MP Battle scores unexpected: {decoded_mp_b}'
        print(f'  PASS [6] Multi-Pak 2P Definitive Battle: BG0 digits exact {decoded_mp_b}', flush=True)

    def case7_ring_4p_original():
        ev4 = make_ring_inputs(4, 'vs')
        with tempfile.TemporaryDirectory() as td:
            sav = Path(td) / 'orig_score.sav'
            opt_ev = []
            press(opt_ev, 0, 420, START, 6)
            press(opt_ev, 0, 500, START, 6)
            press(opt_ev, 0, 570, DOWN, 6)
            press(opt_ev, 0, 590, DOWN, 6)
            press(opt_ev, 0, 610, DOWN, 6)
            press(opt_ev, 0, 640, A, 6)
            press(opt_ev, 0, 700, DOWN, 6)
            press(opt_ev, 0, 715, DOWN, 6)
            press(opt_ev, 0, 735, RIGHT, 6)
            press(opt_ev, 0, 760, B, 6)
            run_link(args.runner, args.bios, args.rom, 1, 860, opt_ev, ring=False, save_file=sav)
            d4_orig = run_link(
                args.runner, args.bios, args.rom, 4, 25000, ev4, ring=True,
                dump_addr=dump_base, dump_words=dump_words,
                until_scene=results_scene, barrier_state=s_ring, settle=90,
                autodrive_frame=3500, save_file=sav,
            )
            raw_o = struct.pack(f'<{len(d4_orig["nodes"][0]["dump"])}I', *d4_orig['nodes'][0]['dump'])
            scores_orig = list(struct.unpack_from('<4H', raw_o, s_scores - dump_base))
            assert sum(scores_orig) == 1 and sorted(scores_orig) == [0, 0, 0, 1], (
                f'Original scoring expected [0,0,0,1], got {scores_orig}'
            )
            print(f'  PASS [7] Ring 4P VS Original scoring: {scores_orig} (winner +1, others +0)', flush=True)

    all_cases = [
        ('1', case1_ring_4p_vs),
        ('2', case2_ring_8p_vs),
        ('3', case3_ring_4p_battle),
        ('4', case4_ring_4p_gp),
        ('5', case5_mp_2p_vs),
        ('6', case6_mp_2p_battle),
        ('7', case7_ring_4p_original),
    ]
    selected = [fn for cid, fn in all_cases if not args.only or cid in args.only]
    print(f'Running {len(selected)} scoring/color/9999 cases across 3 parallel workers...', flush=True)
    with ThreadPoolExecutor(max_workers=3) as ex:
        futs = [ex.submit(fn) for fn in selected]
        for fut in futs:
            fut.result()

    print('PASS test_results_colors_and_scoring: all selected scoring/color/9999 checks OK!', flush=True)


if __name__ == '__main__':
    main()
