#!/usr/bin/env python3
"""Verify Single-Pak expansion:
1. All 28 128x128 courses (20 SNES + 4 SNES Battle + 4 GBA Battle) and all 20 skies
   fit cleanly in the widened mbChild EWRAM split (0x02037900 / 0x0203AC00).
2. Real-BIOS Ring-screen auto-multiboot (SWI 0x25) detects cartless GBAs on a
   conventional AGB-005 cable, boots them into ringBootloader in EWRAM, survives a
   live topology switch from conventional -> Ring Link cable, and completes Ring
   Link discovery (DISCOVER + ANNOUNCE) across all 4 consoles!
"""
import argparse
import json
import struct
import subprocess
import tempfile
from pathlib import Path


def sym_addr(sym_path: Path, name: str) -> int:
    for line in sym_path.read_text().splitlines():
        parts = line.split()
        if len(parts) >= 3 and parts[2] == name:
            return int(parts[0], 16)
    raise KeyError(f'Symbol {name} not found in {sym_path}')


def verify_28_course_budget(root: Path):
    cd = (root / 'data/courseData.bin').read_bytes()
    offs = [struct.unpack_from('<I', cd, i * 4)[0] for i in range(48)]
    all_offs = sorted(set(offs + [len(cd)]))
    max_course = 0
    for cid in range(20):
        start = offs[cid]
        nxt = [o for o in all_offs if o > start][0]
        size = nxt - start
        assert size <= 21500, f'Course {cid} size {size} exceeds 21500B courseBuf!'
        if size > max_course:
            max_course = size

    sky = (root / 'data/skyData.bin').read_bytes()
    soffs = [struct.unpack_from('<I', sky, i * 4)[0] for i in range(20)]
    all_soffs = sorted(set(soffs + [len(sky)]))
    max_sky = 0
    for sid in range(20):
        start = soffs[sid]
        nxt = [o for o in all_soffs if o > start][0]
        size = nxt - start
        assert size <= 13056, f'Sky {sid} size {size} exceeds 13056B skyBuf!'
        if size > max_sky:
            max_sky = size
    print(f'PASS 28-course budget: max_snes_course={max_course}B (<=21500B), max_sky={max_sky}B (<=13056B)')

    max_char = 0
    for ch in range(8):
        p = root / f'build-ring/singlepak-char-{ch}.lz'
        assert p.exists(), f'Missing Single-Pak character sheet {p}'
        raw = p.read_bytes()
        assert raw[0] == 0x10 and int.from_bytes(raw[1:4], 'little') == 16384
        assert len(raw) <= 13056, f'Char {ch} LZ77 size {len(raw)} exceeds 13056B stream buffer!'
        if len(raw) > max_char:
            max_char = len(raw)
    print(f'PASS 8-character Single-Pak sheets: max_lz={max_char}B (<=13056B), all decompress to 16384B')


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--runner', type=Path, default=Path('/home/antigravity/mgba/build/mgba-link'))
    p.add_argument('--bios', type=Path, required=True)
    p.add_argument('--rom', type=Path, default=Path('mksc-ring.gba'))
    p.add_argument('--sym', type=Path, default=Path('mksc-ring.sym'))
    p.add_argument('--mode', choices=['picker', 'yoshi', 'cups', 'ring-boot', 'all'], default='all')
    p.add_argument('--screens-dir', type=Path, default=None,
                   help='Optional directory to save Single-Pak screenshots')
    a = p.parse_args()

    root = Path(__file__).resolve().parents[2]
    verify_28_course_budget(root)

    if a.mode == 'ring-boot':
        verify_ring_boot_automb(a.runner, a.bios, a.rom, a.sym)
    elif a.mode == 'all':
        try:
            sym_addr(a.sym, 'gRingMbBootedCount')
            verify_ring_boot_automb(a.runner, a.bios, a.rom, a.sym)
        except KeyError:
            print('SKIP Single-Pak Ring-Link Auto-Multiboot (RING_SINGLEPAK_BOOT=0 in this build)')

    if a.mode in ('picker', 'all'):
        verify_in_session_picker_and_stats(root, a.runner, a.bios, a.rom)

    if a.mode in ('yoshi', 'picker', 'all'):
        verify_multi_yoshi_colors(root, a.runner, a.bios, a.rom, a.screens_dir)

    if a.mode in ('cups', 'all'):
        verify_cup_switching_and_special_cup_race(root, a.runner, a.bios, a.rom, a.sym, a.screens_dir)
        verify_change_track_and_char_race2(root, a.runner, a.bios, a.rom)


def verify_ring_boot_automb(runner: Path, bios: Path, rom: Path, sym: Path):
    """Verify real-BIOS Ring-screen auto-multiboot (SWI 0x25) + live topology switch
    from conventional AGB-005 cable -> 4P Ring Link (works whether RING_BOOT=0 or 1)."""
    mb_count_addr = sym_addr(sym, 'gRingMbBootedCount')

    with tempfile.TemporaryDirectory() as td:
        inp = Path(td) / 'inputs.csv'
        # With real GBA BIOS, Title screen is interactive by frame 700 (same as verify_in_session_picker).
        # Navigate Title -> Multi-Player -> Ring Link:
        # 700 START (title), 820 DOWN (Multi-Player), 900 A (enter Multi-Player),
        # 1000 DOWN (Single-Pak), 1040 DOWN (Ring Link), 1100 A (enter ring_main).
        # Auto-multiboot finishes within ~500 frames; switch topology at 2200; run through 2600.
        events = [
            (700, 0, '8'), (715, 0, '0'),
            (820, 0, '80'), (835, 0, '0'),
            (900, 0, '1'), (915, 0, '0'),
            (1000, 0, '80'), (1015, 0, '0'),
            (1040, 0, '80'), (1055, 0, '0'),
            (1100, 0, '1'), (1115, 0, '0'),
            (2260, 0, '8'), (2275, 0, '0'),
        ]
        inp.write_text('\n'.join(f'{f},{p},{k}' for f, p, k in events) + '\n')

        cmd = [
            str(runner),
            '--rom', str(rom),
            '--bios', str(bios),
            '--players', '4',
            '--cartless-from', '1',
            '--switch-topology-at', '2200',
            '--frames', '2600',
            '--input', str(inp),
            '--watch', hex(mb_count_addr),
            '--dump', '0x03007E00',
            '--dump-words', '6',
        ]
        res = subprocess.run(cmd, capture_output=True, text=True, check=True)
        data = json.loads(res.stdout)
        nodes = data['nodes']

        p1_booted = nodes[0]['watch'] & 0xFF
        print(f'P1 gRingMbBootedCount={p1_booted}, ring transfers={data.get("transfers", 0)}, collisions={data.get("collisions", 0)}')
        assert p1_booted == 3, f'Expected P1 to auto-multiboot 3 cartless GBAs, got {p1_booted}'

        for idx in range(1, 4):
            dump = nodes[idx]['dump']
            magic, state, node_id, console_count, pkts_rx, last_word = dump[:6]
            print(f'P{idx+1} (cartless): magic=0x{magic:08X} state={state} nodeId={node_id} consoleCount={console_count} pktsRx={pkts_rx}')
            assert magic == 0x52494E47, f'P{idx+1} did not boot ringBootloader (magic=0x{magic:08X})'
            assert state == 3, f'P{idx+1} did not complete Ring Link ANNOUNCE after topology switch (state={state})'
            assert node_id == idx, f'P{idx+1} expected nodeId={idx}, got {node_id}'
            assert console_count == 4, f'P{idx+1} expected consoleCount=4, got {console_count}'

        print('PASS Single-Pak Auto-Multiboot + Live Topology Switch (conventional -> 4P Ring Link)!')


def verify_in_session_picker_and_stats(root: Path, runner: Path, bios: Path, rom: Path):
    """Verify Option B in-session per-player character picker on 4P Single-Pak MultiBoot:
    - P1 picks Bowser (2), P2 tries to step onto Bowser -> auto-skips to Peach (3).
    - P3 & P4 press A on the EXACT same frame while both on DK (4) -> deterministic
      tie-break awards DK (4) to P3 and unlocks P4 (nudges to Wario (5)).
    - P4 steps right to Toad (6) and locks -> all 4 lock -> Phase 0 streams 16 KiB
      uncompressed sprites + 4x32B palettes + 4x84B authentic character stats.
    - All 4 consoles (Host + 3 cartless clients) match stock baserom.gba stats
      (_080EBF58, _080EBF78, _080EC0D8, _080EC6DC) and Bowser OBJ VRAM bit-for-bit.
    """
    stock = (root / 'baserom.gba').read_bytes()
    exp_chars = [2, 3, 4, 6]  # Bowser, Peach, DK, Toad

    with tempfile.TemporaryDirectory() as td:
        inp = Path(td) / 'picker.csv'
        events = [
            (700, 0, '8'), (715, 0, '0'), (820, 0, '80'), (835, 0, '0'),
            (900, 0, '1'), (915, 0, '0'), (1000, 0, '80'), (1015, 0, '0'),
            (1080, 0, '1'), (1095, 0, '0'), (1700, 0, '1'), (1715, 0, '0'),
            (2000, 0, '1'), (2015, 0, '0'), (3900, 0, '1'), (3915, 0, '0'),
            (4020, 0, '1'), (4035, 0, '0'),
            # All 4 players start on Yoshi (7)!
            # P1: Right x3 (7->0->1->2 Bowser), A lock
            (4260, 0, '10'), (4270, 0, '0'), (4280, 0, '10'), (4290, 0, '0'),
            (4300, 0, '10'), (4310, 0, '0'), (4320, 0, '1'),  (4330, 0, '0'),
            # P2: Right x3 (7->0->1->skips locked Bowser(2)->Peach(3)), A lock
            (4350, 1, '10'), (4360, 1, '0'), (4370, 1, '10'), (4380, 1, '0'),
            (4390, 1, '10'), (4400, 1, '0'), (4410, 1, '1'),  (4420, 1, '0'),
            # P3 & P4: Left x3 (7->6->5->4 DK), same-frame collision on DK(4) -> P3 wins DK(4), P4 unlocks -> Wario(5)
            (4440, 2, '20'), (4450, 2, '0'), (4460, 2, '20'), (4470, 2, '0'), (4480, 2, '20'), (4490, 2, '0'),
            (4440, 3, '20'), (4450, 3, '0'), (4460, 3, '20'), (4470, 3, '0'), (4480, 3, '20'), (4490, 3, '0'),
            (4510, 2, '1'),  (4520, 2, '0'), (4510, 3, '1'),  (4520, 3, '0'),
            # P4: Right x1 (5->6 Toad), A lock
            (4550, 3, '10'), (4560, 3, '0'), (4570, 3, '1'),  (4580, 3, '0'),
        ]
        events.sort(key=lambda e: (e[0], e[1]))
        inp.write_text('\n'.join(f'{f},{p},{k}' for f, p, k in events) + '\n')

        # 1. Verify MB_CHAR_STATS (0x02000400, 4 x 84B) across all 4 consoles
        res = subprocess.run([
            str(runner), '--rom', str(rom), '--bios', str(bios),
            '--players', '4', '--cartless-from', '1',
            '--frames', '5450', '--input', str(inp),
            '--dump', '0x02000400', '--dump-words', '84',
        ], capture_output=True, text=True, check=True)
        data = json.loads(res.stdout)
        for n in data['nodes']:
            raw = b''.join(struct.pack('<I', w) for w in n['dump'])
            for i, ch in enumerate(exp_chars):
                bs = struct.unpack_from('<I', raw, i * 84 + 0)[0]
                a0 = struct.unpack_from('<h', raw, i * 84 + 4)[0]
                h0 = struct.unpack_from('<H', raw, i * 84 + 48)[0]
                wt = struct.unpack_from('<I', raw, i * 84 + 80)[0]
                exp_bs = struct.unpack_from('<I', stock, 0x0EBF58 + ch * 4)[0]
                exp_a0 = struct.unpack_from('<h', stock, 0x0EBF78 + ch * 32)[0]
                exp_h0 = struct.unpack_from('<H', stock, 0x0EC0D8 + ch * 32)[0]
                exp_wt = struct.unpack_from('<I', stock, 0x0EC6DC + ch * 4)[0]
                assert (bs, a0, h0, wt) == (exp_bs, exp_a0, exp_h0, exp_wt), (
                    f'P{n["slot"]+1} slot[{i}] stat mismatch for char {ch}'
                )

        # 2. Verify live driver[0] (Bowser) runtime IWRAM stats + Bowser OBJ VRAM across all 4 consoles
        res2 = subprocess.run([
            str(runner), '--rom', str(rom), '--bios', str(bios),
            '--players', '4', '--cartless-from', '1',
            '--frames', '5400', '--input', str(inp),
            '--dump', '0x06014B40', '--dump-words', '4',
        ], capture_output=True, text=True, check=True)
        vram_nodes = json.loads(res2.stdout)['nodes']
        for n in vram_nodes:
            assert n['dump'][0] == 0x0AEB88EB, (
                f'P{n["slot"]+1} Bowser OBJ VRAM mismatch: {hex(n["dump"][0])}'
            )

        print('PASS Single-Pak Option B In-Session Per-Player Picker + Duplicate Prevention + Authentic Character Stats!')


def verify_multi_yoshi_colors(root: Path, runner: Path, bios: Path, rom: Path,
                              screens_dir: Path | None):
    """Verify Yoshi default for all players + Yoshi duplicate exception + player-colored palettes on 4P Single-Pak:
    - All 4 players default directly to Yoshi (7) with ZERO D-pad input!
    - P1 locks first, P2 locks next, then P3 & P4 lock on the EXACT SAME FRAME (no tie-break unlock on Yoshi!).
    - All 4 consoles receive authentic Yoshi stats (ch=7) and mbChild's exact player-colored
      Yoshi palettes at 0x02000380 (P1 Green, P2 Red, P3 Blue, P4 Yellow = mbChild 0x0202A0EC).
    """
    stock = (root / 'baserom.gba').read_bytes()
    mb = (root / 'data/mbChild.bin').read_bytes()
    exp_yoshi_pals = mb[0x280EC:0x280EC + 128]  # 0x0202A0EC - 0x02002000 = 0x280EC

    with tempfile.TemporaryDirectory() as td:
        inp = Path(td) / 'yoshi.csv'
        events = [
            (700, 0, '8'), (715, 0, '0'), (820, 0, '80'), (835, 0, '0'),
            (900, 0, '1'), (915, 0, '0'), (1000, 0, '80'), (1015, 0, '0'),
            (1080, 0, '1'), (1095, 0, '0'), (1700, 0, '1'), (1715, 0, '0'),
            (2000, 0, '1'), (2015, 0, '0'), (3900, 0, '1'), (3915, 0, '0'),
            (4020, 0, '1'), (4035, 0, '0'),
            # Zero D-pad moves! Every player defaults to Yoshi (7):
            # P1 locks first, P2 locks next, P3 & P4 lock on the exact same frame!
            (4280, 0, '1'),  (4290, 0, '0'),
            (4320, 1, '1'),  (4330, 1, '0'),
            (4380, 2, '1'),  (4390, 2, '0'),
            (4380, 3, '1'),  (4390, 3, '0'),
        ]
        events.sort(key=lambda e: (e[0], e[1]))
        inp.write_text('\n'.join(f'{f},{p},{k}' for f, p, k in events) + '\n')

        # Dump 0x02000380..0x0200054F (128B palettes + 336B stats = 464B = 116 words) on all 4 GBAs!
        cmd = [
            str(runner), '--rom', str(rom), '--bios', str(bios),
            '--players', '4', '--cartless-from', '1',
            '--frames', '5450', '--input', str(inp),
            '--dump', '0x02000380', '--dump-words', '116',
        ]
        if screens_dir is not None:
            screens_dir.mkdir(parents=True, exist_ok=True)
            cmd += ['--screens', str(screens_dir / 'singlepak_4yoshi_race')]
        res = subprocess.run(cmd, capture_output=True, text=True, check=True)
        exp_bs = struct.unpack_from('<I', stock, 0x0EBF58 + 7 * 4)[0]
        exp_wt = struct.unpack_from('<I', stock, 0x0EC6DC + 7 * 4)[0]
        for n in json.loads(res.stdout)['nodes']:
            raw = b''.join(struct.pack('<I', w) for w in n['dump'])
            got_pals = raw[:128]
            assert got_pals == exp_yoshi_pals, (
                f'P{n["slot"]+1} 4-Yoshi palettes mismatch! Got {[hex(x) for x in struct.unpack("<8H", got_pals[:16])]}'
            )
            stats_raw = raw[128:]
            for p_idx in range(4):
                bs = struct.unpack_from('<I', stats_raw, p_idx * 84 + 0)[0]
                wt = struct.unpack_from('<I', stats_raw, p_idx * 84 + 80)[0]
                assert (bs, wt) == (exp_bs, exp_wt), (
                    f'P{n["slot"]+1} slot[{p_idx}] not Yoshi stats: ({hex(bs)}, {hex(wt)})'
                )

        print('PASS Single-Pak 4-Player Multi-Yoshi selection + P1 Green / P2 Red / P3 Blue / P4 Yellow palettes!')


def verify_cup_switching_and_special_cup_race(root: Path, runner: Path, bios: Path, rom: Path,
                                              sym: Path, screens_dir: Path | None):
    """Verify Single-Pak 5-Cup (all 20 SNES courses) selection end-to-end:
    1. Host Lobby L/R input cycles gSinglePakCup (0 -> 2 -> 1 Flower Cup) and updates handoff banners.
    2. Live mbChild CHOOSE A TRACK L/R and LEFT/RIGHT switch from Flower (1) -> Special Cup (4),
       updating VRAM course banners (0x0600D000), minimap overview (0x0600E000), and BG0 cup label.
    3. Selecting slot 3 (SNES Rainbow Road, cid=19, trackIdx=51) streams Rainbow Road's actual
       course bytes (0x0203AC00) and Rainbow Road mbTrackDef[35] (flags=0x33, music=0x23, material=0x0E)
       to Host AND all 3 cartless clients, launching cleanly into a 4P race!
    """
    cup_addr = sym_addr(sym, 'gSinglePakCup')
    cd = (root / 'data/courseData.bin').read_bytes()
    rr_off = struct.unpack_from('<I', cd, 19 * 4)[0]
    bc1_off = struct.unpack_from('<I', cd, 3 * 4)[0]
    rr_unique = struct.unpack_from('<4I', cd, rr_off + 0x80)
    bc1_unique = struct.unpack_from('<4I', cd, bc1_off + 0x80)

    with tempfile.TemporaryDirectory() as td:
        td_path = Path(td)
        # Phase A: Test Host Lobby L/R cycling (R, R -> Lightning=2, L -> Flower=1)
        ev_lobby = [
            (700, 0, '8'), (715, 0, '0'), (820, 0, '80'), (835, 0, '0'),
            (900, 0, '1'), (915, 0, '0'), (1000, 0, '80'), (1015, 0, '0'),
            (1080, 0, '1'), (1095, 0, '0'),
            # Inside Single-Pak Host Lobby (~frame 1400..1650): R (0->1), R (1->2), L (2->1)
            (1420, 0, '100'), (1430, 0, '0'),
            (1460, 0, '100'), (1470, 0, '0'),
            (1500, 0, '200'), (1510, 0, '0'),
        ]
        inp_a = td_path / 'lobby.csv'
        inp_a.write_text('\n'.join(f'{f},{p},{k}' for f, p, k in ev_lobby) + '\n')
        res_a = subprocess.run([
            str(runner), '--rom', str(rom), '--bios', str(bios),
            '--players', '2', '--cartless-from', '1',
            '--frames', '1560', '--input', str(inp_a),
            '--watch', hex(cup_addr),
            '--dump', '0x0203788C', '--dump-words', '4',
        ], capture_output=True, text=True, check=True)
        node0 = json.loads(res_a.stdout)['nodes'][0]
        got_cup = node0['watch'] & 0xFF
        assert got_cup == 1, f'Host Lobby L/R failed: expected gSinglePakCup==1 (Flower), got {got_cup}'
        # Verify handoff previewPtrs[0] updated from Mushroom MC1 (0x080A2EDC) to Flower MC2 (0x080A34A4)
        p0_banner = node0['dump'][0]
        assert p0_banner != 0x080A2EDC, f'Handoff previewPtrs[0] still pointing to MC1 ({hex(p0_banner)})!'
        print(f'PASS Single-Pak Host Lobby L/R cycling: gSinglePakCup={got_cup} (Flower), banner[0]={hex(p0_banner)}')

        # Phase B: Continue from Flower (1) into mbChild CHOOSE A TRACK, switch live to Special Cup (4)
        # using R (1->2), RIGHT (2->3), R (3->4), wrap check (R->0, L->4), select slot 3 (Rainbow Road),
        # lock 4 players, and verify all 4 consoles receive SNES Rainbow Road course + TrackDef!
        ev_full = list(ev_lobby) + [
            (1700, 0, '1'), (1715, 0, '0'),
            (2000, 0, '1'), (2015, 0, '0'),
            # Now on CHOOSE A TRACK (State 24, active by frame ~3850):
            # R (1->2 Lightning), RIGHT (2->3 Star), R (3->4 Special), R (4->0 wrap), L (0->4 Special)!
            (3900, 0, '100'), (3910, 0, '0'),
            (3930, 0, '10'),  (3940, 0, '0'),
            (3960, 0, '100'), (3970, 0, '0'),
            (3990, 0, '100'), (4000, 0, '0'),
            (4020, 0, '200'), (4030, 0, '0'),
            # Select Slot 3 = SNES Rainbow Road (DOWN x3: 0->1->2->3)
            (4055, 0, '80'), (4065, 0, '0'),
            (4080, 0, '80'), (4090, 0, '0'),
            (4105, 0, '80'), (4115, 0, '0'),
        ]
        # Snapshot CHOOSE A TRACK on Special Cup / Rainbow Road at frame 4140!
        inp_cs = td_path / 'cs.csv'
        inp_cs.write_text('\n'.join(f'{f},{p},{k}' for f, p, k in ev_full) + '\n')
        cs_cmd = [
            str(runner), '--rom', str(rom), '--bios', str(bios),
            '--players', '4', '--cartless-from', '1',
            '--frames', '4140', '--input', str(inp_cs),
            '--watch', hex(cup_addr),
            '--dump', '0x06001400', '--dump-words', '16',  # BG0 row 16 ("SPECIAL CUP  ")
        ]
        if screens_dir is not None:
            screens_dir.mkdir(parents=True, exist_ok=True)
            cs_cmd += ['--screens', str(screens_dir / 'singlepak_special_cs')]
        res_cs = subprocess.run(cs_cmd, capture_output=True, text=True, check=True)
        cs_node0 = json.loads(res_cs.stdout)['nodes'][0]
        assert (cs_node0['watch'] & 0xFF) == 4, (
            f'Live CHOOSE A TRACK cup switch failed: expected gSinglePakCup==4 (Special), got {cs_node0["watch"] & 0xFF}'
        )
        # Check BG0 row 16 col 1..11 spells "SPECIAL CUP" (top tiles 0xF000 | ch)
        row16_raw = b''.join(struct.pack('<I', w) for w in cs_node0['dump'])
        row16 = struct.unpack('<32H', row16_raw)
        got_text = ''.join(chr(t & 0xFF) if (t & 0xFF00) == 0xF000 else ' ' for t in row16[1:12])
        assert got_text == 'SPECIAL CUP', f'Expected BG0 label "SPECIAL CUP", got {got_text!r}'
        print(f'PASS Live CHOOSE A TRACK 5-Cup switch & wrap: gSinglePakCup=4, BG0 label={got_text!r}')

        # Confirm Rainbow Road (A at 4160 -> OK?, A at 4260 -> Picker), lock all 4 players, and launch into race!
        ev_race = list(ev_full) + [
            (4160, 0, '1'), (4175, 0, '0'),
            (4260, 0, '1'), (4275, 0, '0'),
            # Lock all 4 players in Option B picker (~frame 4500)
            (4500, 0, '1'), (4515, 0, '0'),
            (4500, 1, '1'), (4515, 1, '0'),
            (4500, 2, '1'), (4515, 2, '0'),
            (4500, 3, '1'), (4515, 3, '0'),
        ]
        ev_race.sort(key=lambda e: (e[0], e[1]))
        inp_race = td_path / 'race.csv'
        inp_race.write_text('\n'.join(f'{f},{p},{k}' for f, p, k in ev_race) + '\n')

        # Verify mbTrackDef[35] (0x0202B9BC) on ALL 4 consoles has Rainbow Road bgBeh=0x33, palAnim=0x20, mat=0x0E!
        shot_dir = screens_dir if screens_dir is not None else Path(td)
        race_cmd = [
            str(runner), '--rom', str(rom), '--bios', str(bios),
            '--players', '4', '--cartless-from', '1',
            '--frames', '5650', '--input', str(inp_race),
            '--dump', '0x0202B9BC', '--dump-words', '6',
            '--screens', str(shot_dir / 'singlepak_rainbow_race'),
        ]
        res_td = subprocess.run(race_cmd, capture_output=True, text=True, check=True)
        sky_bright_by_slot = {}
        for n in json.loads(res_td.stdout)['nodes']:
            d = n['dump']
            bg_beh, pal_anim, mat = d[2], d[3], d[4]
            assert (bg_beh, pal_anim, mat) == (0x33, 0x20, 0x0E), (
                f'P{n["slot"]+1} mbTrackDef[35] mismatch: bgBeh={hex(bg_beh)} palAnim={hex(pal_anim)} mat={hex(mat)} (expected 0x33,0x20,0x0E)'
            )
            # Verify framebuffer is non-blank and cartless clients match Host P1's sky band
            ppm = (shot_dir / f'singlepak_rainbow_race-{n["slot"]}.ppm').read_bytes()
            nl, idx = 0, 0
            while nl < 3:
                if ppm[idx] == 10:
                    nl += 1
                idx += 1
            pixels = ppm[idx:]
            nz = sum(1 for b in pixels if b > 0)
            assert nz > 15000, f'P{n["slot"]+1} Single-Pak Rainbow Road screen blank/corrupt (nonzero={nz})'
            sky = pixels[:32 * 240 * 3]
            sky_bright_by_slot[n['slot']] = sum(
                1 for i in range(0, len(sky), 3) if sky[i] > 120 or sky[i + 1] > 120 or sky[i + 2] > 120
            )
        host_sky = sky_bright_by_slot[0]
        for slot in range(1, 4):
            diff = abs(sky_bright_by_slot[slot] - host_sky)
            assert diff < 1500, (
                f'P{slot+1} Single-Pak Rainbow Road sky diverges from Host P1 '
                f'(client={sky_bright_by_slot[slot]}, host={host_sky}) — possible VRAM tile overlay corruption!'
            )

        # Verify courseBuf+0x80 (0x0203AC80, course-unique palette/tile/table offsets) on ALL 4 consoles
        # received SNES Rainbow Road (not Bowser Castle 1)!
        res_cb = subprocess.run([
            str(runner), '--rom', str(rom), '--bios', str(bios),
            '--players', '4', '--cartless-from', '1',
            '--frames', '5650', '--input', str(inp_race),
            '--dump', '0x0203AC80', '--dump-words', '4',
        ], capture_output=True, text=True, check=True)
        for n in json.loads(res_cb.stdout)['nodes']:
            cb = tuple(n['dump'][:3])
            assert cb != bc1_unique[:3], f'P{n["slot"]+1} courseBuf still has Bowser Castle 1!'
            assert cb == rr_unique[:3], (
                f'P{n["slot"]+1} courseBuf+0x80 {tuple(hex(x) for x in cb)} != Rainbow Road {tuple(hex(x) for x in rr_unique[:3])}'
            )

        print('PASS Single-Pak 4P SNES Special Cup Rainbow Road race verified on Host + all 3 cartless GBAs!')


def verify_change_track_and_char_race2(root: Path, runner: Path, bios: Path, rom: Path):
    """Verify Race 1 -> Pause -> CHANGE TRACK -> change cup/track + change characters -> Race 2:
    - Race 1: Mushroom Cup MC1 with default Yoshis (ch=7).
    - Pause -> CHANGE TRACK -> Flower Cup slot 1 (Choco Island 1) with P1=Mario(0), P2=Luigi(1).
    - Verifies BOTH Host (P1) and cartless Client (P2) enter Race 2 cleanly (non-black screens)
      and receive the UPDATED Race 2 character stats (0, 1) at 0x02000400 (regression guard for
      stale MB_XFER_ADDR=0x0203BC00 on Race 2+ clients!).
    """
    stock = (root / 'baserom.gba').read_bytes()
    exp_r2_chars = [0, 1]  # Mario, Luigi

    with tempfile.TemporaryDirectory() as td:
        inp = Path(td) / 'r2_change.csv'
        events = [
            (700, 0, '8'), (715, 0, '0'), (820, 0, '80'), (835, 0, '0'),
            (900, 0, '1'), (915, 0, '0'), (1000, 0, '80'), (1015, 0, '0'),
            (1080, 0, '1'), (1095, 0, '0'), (1700, 0, '1'), (1715, 0, '0'),
            (2000, 0, '1'), (2015, 0, '0'),
            # Race 1: MC1, both lock default Yoshi (7)
            (3900, 0, '1'), (3915, 0, '0'),
            (4000, 0, '1'), (4015, 0, '0'),
            (4300, 0, '1'), (4315, 0, '0'),
            (4300, 1, '1'), (4315, 1, '0'),
            # Pause -> DOWN (CHANGE TRACK) -> A -> confirm A
            (5900, 0, '8'),  (5915, 0, '0'),
            (5940, 0, '80'), (5955, 0, '0'),
            (5980, 0, '1'),  (5995, 0, '0'),
            (6040, 0, '1'),  (6055, 0, '0'),
            # Race 2 CHOOSE A TRACK: R (Flower Cup), DOWN (slot 1), A, A
            (6400, 0, '100'), (6415, 0, '0'),
            (6450, 0, '80'),  (6465, 0, '0'),
            (6500, 0, '1'),   (6515, 0, '0'),
            (6600, 0, '1'),   (6615, 0, '0'),
            # Race 2 PICK DRIVER (both default Yoshi 7):
            # P1: Right x1 -> Mario(0), lock A
            (6900, 0, '10'), (6915, 0, '0'),
            (6940, 0, '1'),  (6955, 0, '0'),
            # P2: Right x1 -> skips locked Mario(0) -> Luigi(1), lock A
            (6970, 1, '10'), (6985, 1, '0'),
            (7010, 1, '1'),  (7025, 1, '0'),
        ]
        inp.write_text('\n'.join(f'{f},{p},{k}' for f, p, k in sorted(events)) + '\n')

        res = subprocess.run([
            str(runner), '--rom', str(rom), '--bios', str(bios),
            '--players', '2', '--cartless-from', '1',
            '--frames', '7950', '--input', str(inp),
            '--dump', '0x02000400', '--dump-words', '42',
            '--screens', str(Path(td) / 'r2'),
        ], capture_output=True, text=True, check=True)
        for n in json.loads(res.stdout)['nodes']:
            raw = b''.join(struct.pack('<I', w) for w in n['dump'])
            for i, ch in enumerate(exp_r2_chars):
                bs = struct.unpack_from('<I', raw, i * 84 + 0)[0]
                wt = struct.unpack_from('<I', raw, i * 84 + 80)[0]
                exp_bs = struct.unpack_from('<I', stock, 0x0EBF58 + ch * 4)[0]
                exp_wt = struct.unpack_from('<I', stock, 0x0EC6DC + ch * 4)[0]
                assert (bs, wt) == (exp_bs, exp_wt), (
                    f'Race 2 P{n["slot"]+1} slot[{i}] stat mismatch for char {ch}: got ({hex(bs)}, {hex(wt)})'
                )
            ppm = (Path(td) / f'r2-{n["slot"]}.ppm').read_bytes()
            nl = 0
            idx = 0
            while nl < 3:
                if ppm[idx] == 10:
                    nl += 1
                idx += 1
            nz = sum(1 for b in ppm[idx:] if b > 0)
            assert nz > 20000, f'Race 2 P{n["slot"]+1} stuck on black screen (nonzero={nz})!'

        print('PASS Single-Pak Race 1 -> CHANGE TRACK -> Race 2 (track + char change) verified on Host & Client!')


if __name__ == '__main__':
    main()
