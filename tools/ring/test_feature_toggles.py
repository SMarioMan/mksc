#!/usr/bin/env python3
"""Verify Battle Balloons (COLORED vs ORIGINAL), Player Markers (ON vs OFF),
Minimap Markers (COLORED vs ORIGINAL), and Link Scoring (MODERN vs ORIGINAL)
end-to-end across 2P Ring Link sessions and capture visual comparison PNGs."""
import argparse
import json
from pathlib import Path
import struct
import subprocess
import tempfile
from PIL import Image

A, B, SELECT, START, RIGHT, LEFT, UP, DOWN, R, L = (1 << i for i in range(10))


def load_syms(elf: Path):
    syms = {}
    for line in subprocess.check_output(['arm-none-eabi-nm', '-n', str(elf)], text=True).splitlines():
        parts = line.split()
        if len(parts) == 3:
            syms[parts[2]] = int(parts[0], 16)
    return syms


def run_link(runner, bios, rom, players, frames, events, dump_ranges, screens=None,
             until_scene=None, barrier_state=None, settle=30, save_file=None):
    with tempfile.TemporaryDirectory() as td:
        csv_path = Path(td) / 'in.csv'
        csv_path.write_text(''.join(f'{f},{p},{k:x}\n' for f, p, k in sorted(events)))
        lo = min(a for a, _ in dump_ranges) & ~3
        hi = max(a + n * 4 for a, n in dump_ranges)
        words = (hi - lo + 3) // 4
        cmd = [
            str(runner), '--ring', '--ring-quantum', '512',
            '--rom', str(rom), '--bios', str(bios),
            '--players', str(players), '--frames', str(frames),
            '--input', str(csv_path),
            '--dump', hex(lo), '--dump-words', str(words),
        ]
        if save_file is not None:
            cmd += ['--save-file', str(save_file)]
            if players >= 2:
                cmd += ['--save-p2', str(save_file)]
        if screens is not None:
            cmd += ['--screens', str(screens)]
        if until_scene is not None:
            cmd += ['--barrier-before-input', '--barrier-state', hex(barrier_state),
                    '--until-scene', hex(until_scene), '--settle-frames', str(settle),
                    '--release-inputs-scene', hex(until_scene)]
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=240)
        if res.returncode != 0:
            raise RuntimeError(f'mgba-link failed ({res.returncode}):\n{res.stderr}\n{res.stdout}')
        return json.loads(res.stdout), lo


def read_u32(dump, base, addr):
    return dump[(addr - base) // 4]


def read_u8(dump, base, addr):
    w = read_u32(dump, base, addr & ~3)
    return (w >> ((addr & 3) * 8)) & 0xFF


def load_base_vs():
    base = []
    for line in (Path(__file__).parent / 'inputs/ring-vs.csv').read_text().splitlines():
        f, slot, keys = line.split(',')
        if int(slot) == 0 and int(f) < 3500:
            base.append((int(f), int(keys, 16)))
    return base


def build_events(mode, players=2, finish_battle=False):
    base = load_base_vs()
    rows = []
    for f, k in base:
        if mode == 'battle' and f in (2500, 2515):
            continue
        shared = f < 1500 or f in (2000, 2015)
        rows.extend((f, s, k) for s in range(players if shared else 1))
    if mode == 'battle':
        rows.extend([(1625, 0, DOWN), (1635, 0, 0)])
        if finish_battle:
            # Battle Course 4 (Shy Guy Desert): P2 drives into pits so P1 wins cleanly
            for step in range(3):
                rows.extend([(2600 + step * 40, 0, DOWN), (2620 + step * 40, 0, 0)])
            rows.extend((3500, i, 0 if i == 0 else (A | RIGHT)) for i in range(players))
    return rows


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--runner', type=Path, default=Path('/home/antigravity/mgba/build/mgba-link'))
    p.add_argument('--bios', type=Path, required=True)
    p.add_argument('--rom', type=Path, default=None, help='Single shipping Definitive ROM (configures toggles at runtime via save file)')
    p.add_argument('--elf', type=Path, default=None)
    p.add_argument('--rom-enhanced', type=Path, default=None)
    p.add_argument('--elf-enhanced', type=Path, default=None)
    p.add_argument('--rom-original', type=Path, default=None)
    p.add_argument('--elf-original', type=Path, default=None)
    p.add_argument('--out-dir', type=Path, default=None)
    a = p.parse_args()

    rom_e = a.rom_enhanced or a.rom or Path('mksc-ring.gba')
    elf_e = a.elf_enhanced or a.elf or Path('mksc-ring.elf')
    rom_o = a.rom_original or rom_e
    elf_o = a.elf_original or elf_e

    syms_e = load_syms(elf_e)
    syms_o = load_syms(elf_o)

    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        if a.out_dir:
            a.out_dir.mkdir(parents=True, exist_ok=True)

        sav_enh = None
        sav_orig = None
        if rom_o == rom_e:
            from saveopts import build_options_save
            sav_enh = build_options_save(
                a.runner, a.bios, rom_e, td / 'enhanced.sav',
                balloon_colors=True, player_markers=True, minimap_colors=True, modern_scoring=True,
            )
            sav_orig = build_options_save(
                a.runner, a.bios, rom_e, td / 'original.sav', base_sav=sav_enh,
                balloon_colors=False, player_markers=False, minimap_colors=False, modern_scoring=False,
            )

        # 1. 2P Battle: COLORED vs ORIGINAL balloons (plus markers & minimap)
        ev_b = build_events('battle', players=2)
        d_be, base_be = run_link(
            a.runner, a.bios, rom_e, 2, 4150, ev_b,
            [(syms_e['ring_identityAllocated'], 1), (syms_e['ring_identityPalettePatched'], 1)],
            screens=td / 'battle_enh', save_file=sav_enh,
        )
        d_bo, base_bo = run_link(
            a.runner, a.bios, rom_o, 2, 4150, ev_b,
            [(syms_o['ring_identityAllocated'], 1), (syms_o['ring_identityPalettePatched'], 1)],
            screens=td / 'battle_org', save_file=sav_orig,
        )
        alloc_be = read_u32(d_be['nodes'][1]['dump'], base_be, syms_e['ring_identityAllocated'])
        alloc_bo = read_u32(d_bo['nodes'][1]['dump'], base_bo, syms_o['ring_identityAllocated'])
        patch_bo = read_u8(d_bo['nodes'][1]['dump'], base_bo, syms_o['ring_identityPalettePatched'])
        assert (alloc_be & 0x00030300) == 0x00030300, f'Expected colored balloons allocated, got {hex(alloc_be)}'
        assert alloc_bo == 0 and patch_bo == 0, (
            f'Expected zero identity tiles/palette patch in ORIGINAL mode, got alloc={hex(alloc_bo)}, patch={patch_bo}')
        im_be_p1 = Image.open(td / 'battle_enh-0.ppm').convert('RGB')
        im_be = Image.open(td / 'battle_enh-1.ppm').convert('RGB')
        im_bo = Image.open(td / 'battle_org-1.ppm').convert('RGB')
        assert im_be.tobytes() != im_bo.tobytes(), 'Colored and Original Battle screens look identical!'

        def count_rg(im, box):
            red = green = 0
            for y in range(box[1], box[3]):
                for x in range(box[0], box[2]):
                    r, g, b = im.getpixel((x, y))
                    if r > g + 50 and r > b + 50:
                        red += 1
                    elif g > r + 40 and g > b + 40:
                        green += 1
            return red, green

        # World balloons directly behind each player's own kart (above Luigi's hat).
        wb_box = (104, 90, 136, 108)
        p1_r, p1_g = count_rg(im_be_p1, wb_box)
        p2e_r, p2e_g = count_rg(im_be, wb_box)
        p2o_r, p2o_g = count_rg(im_bo, wb_box)
        assert p1_r >= 120 and p1_g <= 10, f'Expected red world balloons on P1 COLORED, got r={p1_r} g={p1_g}'
        assert p2e_g >= 120 and p2e_r <= 10, (
            f'Expected green world balloons on P2 COLORED (world balloons must not stay stock red!), got r={p2e_r} g={p2e_g}')
        assert p2o_r >= 150 and p2o_g <= 40, f'Expected red world balloons on P2 ORIGINAL, got r={p2o_r} g={p2o_g}'

        # HUD row 2 balloons (P2, x=27..42 excludes the orange active-portrait frame)
        hud_p2_box = (27, 46, 42, 58)
        h2e_r, h2e_g = count_rg(im_be, hud_p2_box)
        h2o_r, h2o_g = count_rg(im_bo, hud_p2_box)
        assert h2e_g >= 80 and h2e_r == 0, f'Expected green HUD balloons for P2 COLORED, got r={h2e_r} g={h2e_g}'
        assert h2o_r >= 80 and h2o_g == 0, f'Expected red HUD balloons for P2 ORIGINAL, got r={h2o_r} g={h2o_g}'

        # 1b. 8P Ring Battle: every player P1..P8 must render distinct 8bpp world balloon tiles in OAM
        # and P2..P5/P7..P8 world balloons must not fall back to P1's stock red color.
        ev_b8 = build_events('battle', players=8)
        d_b8, _ = run_link(
            a.runner, a.bios, rom_e, 8, 4150, ev_b8,
            [(0x07000000, 256)],
            screens=td / 'battle8_enh', save_file=sav_enh,
        )
        own_balloon_tiles = []
        for slot in range(8):
            oam = d_b8['nodes'][slot]['dump']
            tiles = []
            for idx in range(128):
                w0, w1 = oam[idx * 2], oam[idx * 2 + 1]
                a0, a1, a2 = w0 & 0xFFFF, (w0 >> 16) & 0xFFFF, w1 & 0xFFFF
                y, x = a0 & 0xFF, a1 & 0x1FF
                if (a0 & 0x0300) != 0x0200 and 88 <= y <= 106 and 102 <= x <= 126:
                    assert (a0 & 0x2000) != 0, (
                        f'8P P{slot + 1} own world balloon OAM#{idx} at ({x},{y}) is 4bpp instead of colored 8bpp!')
                    tiles.append(a2 & 0x3FF)
            assert len(tiles) == 3 and len(set(tiles)) == 1, (
                f'8P P{slot + 1} expected 3 identical 8bpp own world balloon OAM sprites, got {tiles}')
            own_balloon_tiles.append(tiles[0])
            im8 = Image.open(td / f'battle8_enh-{slot}.ppm').convert('RGB')
            r8, g8 = count_rg(im8, wb_box)
            if slot == 0:
                assert r8 >= 120 and g8 <= 10, f'8P P1 world balloons expected red, got r={r8} g={g8}'
            elif slot == 1:
                assert g8 >= 120 and r8 <= 10, f'8P P2 world balloons expected green, got r={r8} g={g8}'
            elif slot in (2, 3, 4, 6, 7):
                assert r8 <= 15, f'8P P{slot + 1} world balloons look red (r={r8}) instead of player color!'
        assert len(set(own_balloon_tiles)) == 8, (
            f'8P Battle players must use 8 distinct world balloon 8bpp tiles, got {[hex(t) for t in own_balloon_tiles]}')

        if a.out_dir:
            cmp_b = Image.new('RGB', (480, 160))
            cmp_b.paste(im_be, (0, 0))
            cmp_b.paste(im_bo, (240, 0))
            cmp_b.save(a.out_dir / 'balloons_colored_vs_original.png')
        print(
            f'PASS Battle Balloons COLORED ({hex(alloc_be)}, P2 world g={p2e_g}/r={p2e_r}, '
            f'8P tiles={[hex(t) for t in own_balloon_tiles]}) vs ORIGINAL (alloc=0, patch=0, P2 world r={p2o_r}/g={p2o_g})'
        )

        # 2. 2P VS: PLAYER MARKERS ON + MINIMAP COLORED vs PLAYER MARKERS OFF + MINIMAP ORIGINAL
        ev_v = build_events('vs', players=2)
        d_ve, base_ve = run_link(
            a.runner, a.bios, rom_e, 2, 4150, ev_v,
            [(syms_e['ring_identityAllocated'], 1), (syms_e['ring_identityPalettePatched'], 1)],
            screens=td / 'vs_enh', save_file=sav_enh,
        )
        d_vo, base_vo = run_link(
            a.runner, a.bios, rom_o, 2, 4150, ev_v,
            [(syms_o['ring_identityAllocated'], 1), (syms_o['ring_identityPalettePatched'], 1)],
            screens=td / 'vs_org', save_file=sav_orig,
        )
        alloc_ve = read_u32(d_ve['nodes'][1]['dump'], base_ve, syms_e['ring_identityAllocated'])
        alloc_vo = read_u32(d_vo['nodes'][1]['dump'], base_vo, syms_o['ring_identityAllocated'])
        patch_vo = read_u8(d_vo['nodes'][1]['dump'], base_vo, syms_o['ring_identityPalettePatched'])
        assert alloc_ve == 0x03000003, f'Expected VS markers+minimap allocated (0x03000003), got {hex(alloc_ve)}'
        assert alloc_vo == 0 and patch_vo == 0, (
            f'Expected zero identity allocation when markers OFF & minimap ORIGINAL, got alloc={hex(alloc_vo)}, patch={patch_vo}')
        im_ve = Image.open(td / 'vs_enh-1.ppm').convert('RGB')
        im_vo = Image.open(td / 'vs_org-1.ppm').convert('RGB')
        assert im_ve.tobytes() != im_vo.tobytes(), 'Enhanced and Original VS screens look identical!'
        if a.out_dir:
            cmp_v = Image.new('RGB', (480, 160))
            cmp_v.paste(im_ve, (0, 0))
            cmp_v.paste(im_vo, (240, 0))
            cmp_v.save(a.out_dir / 'markers_minimap_enhanced_vs_original.png')
        print(f'PASS VS Player Markers + Minimap COLORED ({hex(alloc_ve)}) vs OFF/ORIGINAL (alloc=0, patch=0)')

        # 3. 2P Battle finish: LINK SCORING MODERN (10/8) vs ORIGINAL (1/0)
        ev_fin = build_events('battle', players=2, finish_battle=True)
        for label, rom, syms, sav, want_scores in (
            ('MODERN', rom_e, syms_e, sav_enh, [10, 8]),
            ('ORIGINAL', rom_o, syms_o, sav_orig, [1, 0]),
        ):
            d_fin, base_fin = run_link(
                a.runner, a.bios, rom, 2, 30000, ev_fin,
                [(syms['sPlaces'], 2), (syms['sRoundScores'], 4)],
                until_scene=syms['results_main'] | 1, barrier_state=syms['sRing'], settle=30,
                save_file=sav,
            )
            for node in d_fin['nodes']:
                assert node['game']['sceneMain'] == (syms['results_main'] | 1)
                raw = struct.pack('<' + 'I' * len(node['dump']), *node['dump'])
                places = list(raw[syms['sPlaces'] - base_fin:syms['sPlaces'] - base_fin + 2])
                scores = list(struct.unpack_from('<8H', raw, syms['sRoundScores'] - base_fin))[:2]
                assert places == [0, 1], f'{label}: unexpected places {places}'
                assert [scores[p] for p in places] == want_scores, (
                    f'{label}: expected scores {want_scores}, got {scores}')
            print(f'PASS Link Scoring {label}: P1/P2 awarded {want_scores}')


if __name__ == '__main__':
    main()
