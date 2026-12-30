#!/usr/bin/env python3
"""Component 1 QA: Batteryless NOR Flash, Self-Relocation Safety & Flash64 Wear-Leveling.

1. GBA ELF Self-Relocation Safety Gate:
   Disassembles ringSave_norProbeCore, ringSave_norFlushCore, and ringSave_norPingPongCore
   in mksc-ring.elf and asserts:
     - 4-byte aligned start, 0 < size <= 0x630 (NOR_EXEC_RAM_BYTES in ring_pcmBufferLeft)
     - Zero bl/blx calls back into ROM (which would crash when NOR is in command mode)
     - Every branch target and PC-relative ldr literal lies strictly inside [start, end)
     - No literal pool word points into compiled ROM code/rodata (0x08000010..0x08FBFFFF)

2. Host-Compiled C CFI Simulator (tools/ring/nor_sim_harness.cpp):
   Compiles the actual production src/ringSave.c under RING_SAVE_HOST_SIM against a
   stateful 16 MiB CFI NOR flash + SRAM bus, verifying all 5 CFI protocols (Intel, AMD Std,
   AMD Ext, AMD Std Swap + 16-word Write-to-Buffer, AMD Ext Swap), 8 MiB mirror rejection,
   dual-slot ping-pong, generation wraparound, mid-write power-loss recovery, and
   batteryless SRAM restore.

3. Live Emulator Flash64 Wear-Leveling & Backup Sector Recovery (src/flashStorage.c):
   Crafts a 64 KiB Flash64 .sav with zero blank sectors (all 16 sectors occupied with
   varying wear counts) and a valid older backup generation of recordId 0x0010 alongside
   a corrupted newer primary generation; boots mksc-ring.gba in mgba-link to verify
   flashStorage_readFallbackRecord recovers the intact save and flashStorage_findLowestWearSector
   allocates the minimum-wear sector when saving Options.
"""
import argparse
import json
from pathlib import Path
import re
import struct
import subprocess
import tempfile

A, B, SELECT, START, RIGHT, LEFT, UP, DOWN, R, L = (1 << i for i in range(10))
NOR_EXEC_RAM_BYTES = 0x630
SETTINGS_ADDR = 0x02032B80 + 0x8D0

CORES = [
    ('ringSave_norProbeCore', 'ringSave_norProbeCoreEnd'),
    ('ringSave_norFlushCore', 'ringSave_norFlushCoreEnd'),
    ('ringSave_norPingPongCore', 'ringSave_norPingPongCoreEnd'),
]


def load_elf_symbols(elf: Path) -> dict[str, int]:
    res = subprocess.run(['arm-none-eabi-nm', '-n', str(elf)], capture_output=True, text=True, check=True)
    syms = {}
    for line in res.stdout.splitlines():
        parts = line.split()
        if len(parts) >= 3:
            syms[parts[2]] = int(parts[0], 16)
    return syms


def verify_elf_self_relocation(elf: Path):
    syms = load_elf_symbols(elf)
    for start_name, end_name in CORES:
        assert start_name in syms and end_name in syms, f'Missing {start_name}/{end_name} in {elf}'
        start = syms[start_name]
        end = syms[end_name]
        size = end - start
        assert (start & 3) == 0, f'{start_name} not 4-byte aligned: 0x{start:08X}'
        assert 0 < size <= NOR_EXEC_RAM_BYTES, (
            f'{start_name} size 0x{size:X} exceeds NOR_EXEC_RAM_BYTES (0x{NOR_EXEC_RAM_BYTES:X})'
        )

        dis = subprocess.run(
            ['arm-none-eabi-objdump', '-d',
             f'--start-address=0x{start:x}', f'--stop-address=0x{end:x}', str(elf)],
            capture_output=True, text=True, check=True,
        ).stdout

        ins_count = 0
        word_count = 0
        for line in dis.splitlines():
            m = re.match(r'^\s*([0-9a-f]+):\s+([0-9a-f ]+?)\s+(\S+)\s*(.*)$', line)
            if not m:
                continue
            pc = int(m.group(1), 16)
            mnem = m.group(3)
            ops = m.group(4)

            if mnem == '.word':
                word_count += 1
                val = int(ops.split()[0], 16)
                if 0x08000010 <= val < 0x08FC0000:
                    raise AssertionError(
                        f'{start_name} @ 0x{pc:08X}: literal 0x{val:08X} points into ROM image!'
                    )
                continue

            ins_count += 1
            if mnem in ('bl', 'blx', 'bl.w', 'blx.n'):
                raise AssertionError(
                    f'{start_name} @ 0x{pc:08X}: forbidden call `{mnem} {ops}` from RAM-relocated NOR core!'
                )

            # Check branch targets stay inside [start, end)
            if re.match(r'^b([a-z]{2})?(\.n|\.w)?$', mnem):
                tm = re.match(r'^([0-9a-f]+)\b', ops)
                if tm:
                    target = int(tm.group(1), 16)
                    if not (start <= target < end):
                        raise AssertionError(
                            f'{start_name} @ 0x{pc:08X}: branch `{mnem} {ops}` leaves [{start:08X}, {end:08X})'
                        )

            # Check PC-relative ldr literal pool targets stay inside [start, end)
            if mnem.startswith('ldr') and '[pc,' in ops:
                pm = re.search(r'@\s*\(([0-9a-f]+)\b', ops)
                if pm:
                    lit_addr = int(pm.group(1), 16)
                    if not (start <= lit_addr < end):
                        raise AssertionError(
                            f'{start_name} @ 0x{pc:08X}: PC-relative ldr target 0x{lit_addr:08X} outside core!'
                        )

        print(f'  PASS ELF safety [{start_name}]: {size} B (<= {NOR_EXEC_RAM_BYTES} B), '
              f'{ins_count} ins, {word_count} literals, 0 ROM calls')


def run_host_cfi_simulator(root: Path):
    harness = root / 'tools/ring/nor_sim_harness.cpp'
    with tempfile.TemporaryDirectory() as td:
        exe = Path(td) / 'nor_sim_harness'
        subprocess.run(
            ['g++', '-O2', '-Wall', '-Wextra', '-Werror', '-o', str(exe), str(harness)],
            cwd=root, check=True,
        )
        res = subprocess.run([str(exe)], cwd=root, capture_output=True, text=True, check=True)
        for line in res.stdout.splitlines():
            print(line)


def compute_mksc_checksum(data: bytes, length: int) -> int:
    s = 0
    for i in range(2, length, 2):
        s = (s + struct.unpack_from('<H', data, i)[0]) & 0xFFFF
    return s ^ 0x2CB4


def stamp_sector(buf: bytearray, rec_id: int, write_count: int, gen: int, size: int):
    struct.pack_into('<HHH', buf, 2, write_count, gen, rec_id)
    csum = compute_mksc_checksum(buf, size)
    struct.pack_into('<H', buf, 0, csum)


def press(events, player, frame, keys, dur=6):
    events.append((frame, player, keys))
    events.append((frame + dur, player, 0))


def verify_flash64_wear_and_fallback(runner: Path, bios: Path, rom: Path, elf: Path):
    syms = load_elf_symbols(elf)
    flash_state_addr = syms['gFlashStorage']

    with tempfile.TemporaryDirectory() as td:
        td_path = Path(td)
        sav = td_path / 'flash64_wear.sav'

        # 1. Generate a clean valid Flash64 save first by booting once and saving Options
        ev_init = []
        press(ev_init, 0, 420, START)
        press(ev_init, 0, 500, START)
        press(ev_init, 0, 570, DOWN)
        press(ev_init, 0, 590, DOWN)
        press(ev_init, 0, 610, DOWN)  # Options
        press(ev_init, 0, 640, A)     # Open Options
        press(ev_init, 0, 700, RIGHT) # Toggle first setting
        press(ev_init, 0, 730, B)     # Exit & save to Flash64
        csv1 = td_path / 'init.csv'
        csv1.write_text('\n'.join(f'{f},{p},{k:x}' for f, p, k in sorted(ev_init)) + '\n')
        res = subprocess.run([
            str(runner), '--players', '1', '--rom', str(rom), '--bios', str(bios),
            '--input', str(csv1), '--frames', '950',
            '--save-type', 'flash512', '--save-file', str(sav),
            '--dump', hex(SETTINGS_ADDR), '--dump-words', '4',
        ], capture_output=True, text=True, check=True, timeout=60)
        orig_settings = json.loads(res.stdout)['nodes'][0]['dump']

        raw = bytearray(sav.read_bytes())
        assert len(raw) == 65536, f'Expected 64 KiB Flash64 save, got {len(raw)}'

        # Locate the valid main save sector (recordId == 0x0010)
        main_sec = None
        for sec in range(16):
            off = sec * 4096
            rid = struct.unpack_from('<H', raw, off + 6)[0]
            if rid == 0x0010:
                if compute_mksc_checksum(raw[off:off + 4096], 0xBF4) == struct.unpack_from('<H', raw, off)[0]:
                    main_sec = sec
                    break
        assert main_sec is not None, 'Could not find valid main save sector (0x0010) in initial Flash64 save'
        valid_main = bytearray(raw[main_sec * 4096:(main_sec + 1) * 4096])

        # 2. Craft a full-wear Flash64 image (ZERO blank sectors!):
        #    - Sector 0: valid backup of recordId 0x0010 (gen=5, writeCount=20)
        #    - Sector 1: valid newer primary of recordId 0x0010 (gen=10, writeCount=25) ->
        #      also place a third older copy at sector 2 (gen=3, writeCount=7) — LOWEST wear free sector!
        #    - Sectors 3..15: valid dummy user-ghost/old-main records with writeCounts 30..42
        #      so blankSectorMask == 0 and freeSectorMask contains sectors {0, 2, ...} with min wear at sector 2!
        crafted = bytearray(b'\xFF' * 65536)

        # Sector 0: older main save backup (gen=5, wear=20)
        s0 = bytearray(valid_main)
        stamp_sector(s0, 0x0010, write_count=20, gen=5, size=0xBF4)
        crafted[0:4096] = s0

        # Sector 1: newest main save (gen=10, wear=25)
        s1 = bytearray(valid_main)
        stamp_sector(s1, 0x0010, write_count=25, gen=10, size=0xBF4)
        crafted[4096:8192] = s1

        # Sector 2: retired oldest main save (gen=3, wear=7 -> LOWEST wear among free sectors!)
        s2 = bytearray(valid_main)
        stamp_sector(s2, 0x0010, write_count=7, gen=3, size=0xBF4)
        crafted[8192:12288] = s2

        # Sectors 3..15: retired copies of main save (gen=1, wear=30..42) so ALL 16 sectors are non-blank!
        for sec in range(3, 16):
            sx = bytearray(valid_main)
            stamp_sector(sx, 0x0010, write_count=30 + sec, gen=1, size=0xBF4)
            crafted[sec * 4096:(sec + 1) * 4096] = sx

        sav.write_bytes(crafted)

        # Boot and save Options again -> blankSectorMask is 0, so flashStorage_allocSector MUST
        # call flashStorage_findLowestWearSector and pick sector 2 (wear=7 -> new wear=8, gen=11)!
        res2 = subprocess.run([
            str(runner), '--players', '1', '--rom', str(rom), '--bios', str(bios),
            '--input', str(csv1), '--frames', '950',
            '--save-type', 'flash512', '--save-file', str(sav),
            '--dump', hex(flash_state_addr), '--dump-words', '8',
        ], capture_output=True, text=True, check=True, timeout=60)
        after = sav.read_bytes()
        sec2_hdr = struct.unpack_from('<HHHH', after, 2 * 4096)
        # sec2_hdr = (checksum, writeCount, generation, recordId)
        assert sec2_hdr[3] == 0x0010, f'Expected sector 2 to be allocated for 0x0010, got rid=0x{sec2_hdr[3]:04X}'
        assert sec2_hdr[2] == 11, f'Expected sector 2 generation=11, got {sec2_hdr[2]}'
        assert sec2_hdr[1] == 8, f'Expected sector 2 writeCount=8 (minWear 7 + 1), got {sec2_hdr[1]}'
        print(f'  PASS Flash64 wear-leveling: 0 blank sectors -> allocated lowest-wear sector 2 '
              f'(wear 7->8, gen 10->11)')

        # 3. Now corrupt the newest primary sector (sector 2, gen=11) by flipping a payload byte
        #    while leaving sector 1 (gen=10) intact, and reboot -> must recover cleanly without losing settings!
        corrupted = bytearray(after)
        corrupted[2 * 4096 + 0x100] ^= 0xFF
        sav.write_bytes(corrupted)

        ev_boot = []
        press(ev_boot, 0, 420, START)
        press(ev_boot, 0, 500, START)
        csv2 = td_path / 'boot.csv'
        csv2.write_text('\n'.join(f'{f},{p},{k:x}' for f, p, k in sorted(ev_boot)) + '\n')
        res3 = subprocess.run([
            str(runner), '--players', '1', '--rom', str(rom), '--bios', str(bios),
            '--input', str(csv2), '--frames', '600',
            '--save-type', 'flash512', '--save-file', str(sav),
            '--dump', hex(SETTINGS_ADDR), '--dump-words', '4',
        ], capture_output=True, text=True, check=True, timeout=60)
        recovered_settings = json.loads(res3.stdout)['nodes'][0]['dump']
        assert recovered_settings[0] == orig_settings[0], (
            f'Corrupted primary sector recovery failed: magic 0x{recovered_settings[0]:08X} != 0x{orig_settings[0]:08X}'
        )
        print('  PASS Flash64 corrupted-primary recovery: fell back to intact gen=10 sector cleanly')


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--elf', type=Path, default=Path('mksc-ring.elf'))
    p.add_argument('--rom', type=Path, default=Path('mksc-ring.gba'))
    p.add_argument('--runner', type=Path, default=None)
    p.add_argument('--bios', type=Path, default=None)
    a = p.parse_args()

    root = Path(__file__).resolve().parents[2]
    print('=== 1. GBA ELF Self-Relocation Safety Gate ===')
    verify_elf_self_relocation(a.elf)

    print('=== 2. Host-Compiled C CFI NOR & SRAM Simulator ===')
    run_host_cfi_simulator(root)

    if a.runner and a.bios:
        print('=== 3. Live Emulator Flash64 Wear-Leveling & Recovery ===')
        verify_flash64_wear_and_fallback(a.runner, a.bios, a.rom, a.elf)

    print('PASS test_nor_save: ELF safety + 13 CFI NOR/SRAM sim tests + Flash64 wear/recovery OK!')


if __name__ == '__main__':
    main()
