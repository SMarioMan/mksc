#!/usr/bin/env python3
"""8-player Ring Link Mirror Mode stress, stack watermark, and .ring_irq integrity test.

Tests the exact real-hardware failure conditions (8 players, Mirror Mode,
Snow Land on DS color profile & Rainbow Road on GBP color profile, Shared Audio
ON, inter-console phase skew) and verifies across all 8 consoles:
  - active Mirror Mode race on the intended track, full 60fps simulation
  - zero invalid OAM objects, zero bad display modes, zero link errors/timeouts
  - byte-for-byte integrity of .ring_irq IWRAM against ROM __ring_irq_load
  - generous sp_usr (>= 256 B), sp_irq (>= 150 B), and ring_vblankStack (>= 192 B) headroom
"""
import argparse
import csv as csvmod
import json
from pathlib import Path
import struct
import subprocess
import tempfile
from PIL import Image


def load_syms(elf: Path):
    syms = {}
    for line in subprocess.check_output(['arm-none-eabi-nm', '-n', str(elf)], text=True).splitlines():
        parts = line.split()
        if len(parts) == 3:
            syms[parts[2]] = int(parts[0], 16)
    return syms


def press(ev, frame, keys, dur=6):
    ev.append((frame, 0, keys))
    ev.append((frame + dur, 0, 0))


def make_options_save(runner: Path, bios: Path, rom: Path, sav_path: Path, color_right_presses: int, has_n64: bool = True):
    """Create a fresh Flash64 save with SHARED AUDIO=ON, COLOR PROFILE=DS/GBP, UNLOCK ALL=ON."""
    if sav_path.exists():
        sav_path.unlink()
    ev = []
    press(ev, 420, 0x008)
    press(ev, 500, 0x008)
    press(ev, 570, 0x080)
    press(ev, 590, 0x080)
    press(ev, 610, 0x080)
    press(ev, 640, 0x001)  # Enter Options
    f = 730
    cur_row = 0

    # Wrap UP once from row 0 to last row: OPT_ROW_UNLOCK_ALL -> ON, then DOWN back to row 0.
    press(ev, f, 0x040)  # UP -> UNLOCK ALL
    f += 18
    press(ev, f, 0x010)  # RIGHT -> ON
    f += 18
    press(ev, f, 0x080)  # DOWN -> row 0 (OPT_ROW_BC2)
    f += 18

    cur_row = 0

    def goto_row(r):
        nonlocal f, cur_row
        while cur_row < r:
            press(ev, f, 0x080)
            f += 14
            cur_row += 1

    goto_row(3)  # OPT_ROW_SHARED_AUDIO -> ON
    press(ev, f, 0x010)
    f += 18
    goto_row(12 if has_n64 else 11)  # OPT_ROW_COLOR (AUTO -> GBA -> DS -> GBP)
    for _ in range(color_right_presses):
        press(ev, f, 0x010)
        f += 18
    press(ev, f + 10, 0x002)  # B -> Exit & Save

    with tempfile.TemporaryDirectory() as td:
        csv_path = Path(td) / 'opt.csv'
        csv_path.write_text(''.join(f'{fr},{p},{k:x}\n' for fr, p, k in sorted(ev)))
        subprocess.run(
            [
                str(runner), '--players', '1', '--rom', str(rom), '--bios', str(bios),
                '--input', str(csv_path), '--frames', str(f + 160), '--save-file', str(sav_path),
            ],
            check=True, capture_output=True, text=True, timeout=60,
        )


def build_mirror_events(base, course_idx: int):
    events = []
    # Keep title -> Ring Link lobby -> Mode Select (A on VS at frame 1650).
    for f, k in base:
        if f >= 1700:
            continue
        shared = f < 1500
        events.extend((f, i, k) for i in range(8 if shared else 1))

    def key(f, k, all_players=False):
        for i in range(8 if all_players else 1):
            events.append((f, i, k))
            events.append((f + 12, i, 0))

    # Class Select (after slide-in from frame 1650): Down x3 -> MIRROR, then A.
    key(1770, 0x80)
    key(1810, 0x80)
    key(1850, 0x80)
    key(1910, 0x01)
    # Character Select: all 8 players confirm character, then host confirms OK.
    key(2150, 0x01, all_players=True)
    key(2350, 0x01)
    # Cup & course selection (shifted +150 frames to match Class Select offset).
    for step in range(course_idx // 4):
        key(3150 + step * 40, 0x80)
    key(3550, 0x01)
    for step in range(course_idx % 4):
        key(4050 + step * 40, 0x80)
    key(4450, 0x01)
    key(4750, 0x01)
    return events


def run_case(runner: Path, bios: Path, rom: Path, syms: dict, expected_irq: bytes,
             base, td: Path, name: str, course_idx: int, expected_hdr: int,
             color_presses: int, phase_skew: int, frames: int, out_dir: Path | None,
             check_vblank_stack: bool = False):
    sav = td / f'{name}.sav'
    make_options_save(runner, bios, rom, sav, color_presses, has_n64='ring_n64VoiceSamples' in syms)

    events = build_mirror_events(base, course_idx)
    csv_path = td / f'{name}.csv'
    csv_path.write_text(''.join(f'{f},{i},{k:x}\n' for f, i, k in sorted(events)))
    vlog = td / f'{name}-video.csv'

    mir_addr = syms['gRingMirrorMode']
    # Full 8P Mirror race dumping IWRAM 0x03006C00..0x03008000 (.ring_irq + sp_usr + sp_irq)
    # and watching gRingMirrorMode in the same pass.
    cmd = [
        str(runner), '--ring', '--ring-quantum', '512',
        '--ring-phase-skew', str(phase_skew),
        '--barrier-state', hex(syms['sRing']),
        '--watch', hex(mir_addr & ~3),
        '--rom', str(rom), '--bios', str(bios),
        '--save-file', str(sav),
        '--players', '8', '--frames', str(frames),
        '--input', str(csv_path),
        '--autodrive-frame', '5800', '--autodrive-mask', '255',
        '--video-from', '5700', '--video-log', str(vlog),
        '--dump', '0x03006C00', '--dump-words', '1280',
        '--screens', str(td / name),
    ]
    res = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
    if res.returncode != 0:
        raise RuntimeError(f'mgba-link failed for {name}:\n{res.stderr}\n{res.stdout}')
    data = json.loads(res.stdout)

    data_vb = None
    vb_addr = syms['ring_vblankStack']
    if check_vblank_stack:
        res_vb = subprocess.run(
            [
                str(runner), '--ring', '--ring-quantum', '512',
                '--ring-phase-skew', str(phase_skew),
                '--rom', str(rom), '--bios', str(bios),
                '--save-file', str(sav),
                '--players', '8', '--frames', '5900',
                '--input', str(csv_path),
                '--autodrive-frame', '5800', '--autodrive-mask', '255',
                '--dump', hex(vb_addr), '--dump-words', '128',
            ],
            capture_output=True, text=True, timeout=300, check=True,
        )
        data_vb = json.loads(res_vb.stdout)

    inv_by_p = [0] * 8
    sim_min = [10**9] * 8
    sim_max = [0] * 8
    bad_disp = [0] * 8
    with vlog.open() as fh:
        for row in csvmod.DictReader(fh):
            pl = int(row['player'])
            inv_by_p[pl] += int(row['invalidObjects'])
            sf = int(row['simulationFrames'])
            if sf < sim_min[pl]:
                sim_min[pl] = sf
            if sf > sim_max[pl]:
                sim_max[pl] = sf
            if (int(row['dispcnt']) & 7) != 1:
                bad_disp[pl] += 1

    irq_start = syms['__ring_irq_start']
    irq_end = syms['__ring_irq_end']
    race_main = syms['race_main'] | 1
    mir_shift = (mir_addr & 3) * 8
    min_usr_free = 10**9
    min_irq_free = 10**9
    min_vb_free = 10**9
    min_dsim = 10**9

    for p, node in enumerate(data['nodes']):
        raw = struct.pack('<' + 'I' * len(node['dump']), *node['dump'])
        base_addr = 0x03006C00
        got_irq = raw[irq_start - base_addr:irq_end - base_addr]
        mismatches = sum(1 for a, b in zip(got_irq, expected_irq) if a != b)
        assert mismatches == 0, f'{name} P{p + 1}: .ring_irq CORRUPTED ({mismatches} bytes differ from ROM)!'

        u_min = 0x03007DC0
        for off in range(irq_end - base_addr, 0x03007DC0 - base_addr):
            if raw[off] != 0:
                u_min = base_addr + off
                break
        i_min = 0x03007FA0
        for off in range(0x03007DC0 - base_addr, 0x03007FA0 - base_addr):
            if raw[off] != 0:
                i_min = base_addr + off
                break
        usr_free = u_min - irq_end
        irq_free = i_min - 0x03007DC0
        min_usr_free = min(min_usr_free, usr_free)
        min_irq_free = min(min_irq_free, irq_free)

        mir_val = (node['watch'] >> mir_shift) & 0xFF
        assert mir_val == 1, f'{name} P{p + 1}: expected gRingMirrorMode==1, got {mir_val}'

        if data_vb is not None:
            vb_raw = struct.pack('<' + 'I' * len(data_vb['nodes'][p]['dump']), *data_vb['nodes'][p]['dump'])
            vb_free = 512
            for off, bval in enumerate(vb_raw):
                if bval != 0:
                    vb_free = off
                    break
            min_vb_free = min(min_vb_free, vb_free)
            assert vb_free >= 192, f'{name} P{p + 1}: ring_vblankStack headroom too tight ({vb_free} B < 192 B)'

        g = node['game']
        b = node['barrier']
        dsim = sim_max[p] - sim_min[p]
        min_dsim = min(min_dsim, dsim)
        assert g['sceneMain'] == race_main, f'{name} P{p + 1}: sceneMain={hex(g["sceneMain"])} != race_main'
        assert g['headerIndex'] == expected_hdr, f'{name} P{p + 1}: headerIndex={g["headerIndex"]} != {expected_hdr}'
        assert inv_by_p[p] == 0, f'{name} P{p + 1}: {inv_by_p[p]} invalid OAM objects'
        assert bad_disp[p] == 0, f'{name} P{p + 1}: {bad_disp[p]} frames left Mode 1 (blank/corrupt display)'
        assert b['errors'] == 0 and b['timeouts'] == 0, (
            f'{name} P{p + 1}: link faults err={b["errors"]} to={b["timeouts"]}')
        assert usr_free >= 256, f'{name} P{p + 1}: sp_usr headroom too tight ({usr_free} B < 256 B)'
        assert irq_free >= 150, f'{name} P{p + 1}: sp_irq headroom too tight ({irq_free} B < 150 B)'
        expected_sim = (frames - 5700) - 50
        assert dsim >= expected_sim, f'{name} P{p + 1}: simulation stalled ({dsim} < {expected_sim})'

    if out_dir is not None:
        out_dir.mkdir(parents=True, exist_ok=True)
        grid = Image.new('RGB', (240 * 4, 160 * 2))
        for p in range(8):
            grid.paste(Image.open(td / f'{name}-{p}.ppm').convert('RGB'), ((p % 4) * 240, (p // 4) * 160))
        grid.save(out_dir / f'mirror_8p_{name}.png')

    vb_str = f', vblankStack={min_vb_free}B/512B' if data_vb is not None else ''
    print(
        f'PASS 8P Mirror {name}: hdr={expected_hdr}, min_dSim={min_dsim}/{frames - 5700}, '
        f'0 invObj, 0 link err/to, 0 .ring_irq diffs, '
        f'min free: sp_usr={min_usr_free}B, sp_irq={min_irq_free}B{vb_str}',
        flush=True,
    )


def main():
    root = Path(__file__).resolve().parents[2]
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--runner', type=Path, default=Path('/home/antigravity/mgba/build/mgba-link'))
    p.add_argument('--bios', type=Path, required=True)
    p.add_argument('--rom', type=Path, default=root / 'mksc-ring.gba')
    p.add_argument('--elf', type=Path, default=root / 'mksc-ring.elf')
    p.add_argument('--frames', type=int, default=7000)
    p.add_argument('--out-dir', type=Path, default=None)
    a = p.parse_args()

    syms = load_syms(a.elf)
    rom_bytes = a.rom.read_bytes()
    irq_start = syms['__ring_irq_start']
    irq_end = syms['__ring_irq_end']
    irq_load = syms['__ring_irq_load'] - 0x08000000
    expected_irq = rom_bytes[irq_load:irq_load + (irq_end - irq_start)]

    base = []
    for line in (Path(__file__).parent / 'inputs/ring-vs.csv').read_text().splitlines():
        f, i, k = line.split(',')
        if int(i) == 0 and int(f) < 2230:
            base.append((int(f), int(k, 16)))

    with tempfile.TemporaryDirectory() as td:
        td_path = Path(td)
        run_case(a.runner, a.bios, a.rom, syms, expected_irq, base, td_path,
                 'snow_land_ds', 12, 16, 2, 35112, a.frames, a.out_dir, check_vblank_stack=True)
        run_case(a.runner, a.bios, a.rom, syms, expected_irq, base, td_path,
                 'rainbow_road_gbp', 19, 19, 3, 52123, a.frames, a.out_dir, check_vblank_stack=False)

    print('PASS 8P Mirror Mode Stress: Snow Land (DS) + Rainbow Road (GBP) verified across all 8 consoles!', flush=True)


if __name__ == '__main__':
    main()
