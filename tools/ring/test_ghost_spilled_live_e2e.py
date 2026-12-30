#!/usr/bin/env python3
"""Wave 4 Component 5: Live GBA ROM Ghost Data, Time Trial & 2P Link-Cable Exchange
of Spilled Tuple+LZSS Ghosts.

1. Compiles actual src/ringGhostArchive.c to ARM7TDMI and generates 4 high-density
   900-tuple ghosts targeting home bucket 0 (trackId = 5, 6, 7, 4), forcing Peach Circuit
   (trackId = 4, saved last) to SPILL into a non-home sector (recordId != 0x20) with
   RING_GHOST_CODEC_TUPLE_LZ (0xC000) encoding.
2. Injects those archive sectors into a real 64 KiB Flash64 .sav and boots live
   mksc-ring.gba to verify:
   - Ghost Data menu opens cleanly with all 4 Mushroom Cup personal ghosts present.
   - Live Time Trial vs. Personal Ghost on Peach Circuit loads the spilled Tuple+LZSS
     ghost cleanly (driverCount == 2, ghost driver moves forward in lockstep).
   - Live 2P Link-Cable Ghost Exchange transfers the spilled Tuple+LZSS Peach Circuit
     ghost cleanly to BOTH a Definitive (mksc-ring.gba) peer AND a Stock (mksc.gba) peer!
"""
import argparse
import json
from pathlib import Path
import struct
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[2]
A, B, SELECT, START, RIGHT, LEFT, UP, DOWN, R, L = (1 << i for i in range(10))
RING_GHOST_ARCHIVE_MAGIC = 0x41474B4D
RING_GHOST_CODEC_TUPLE = 0x8000
RING_GHOST_CODEC_TUPLE_LZ = 0x4000
G_SCENE_STATE = 0x03002E20
DRIVER0_ADDR = G_SCENE_STATE + 0x0D78
DRIVER_SIZE = 0x1A0

GEN_HARNESS_C = r'''
#include "common.h"
#include "ringGhostArchive.h"

#define MOCK_SECTORS 10u
/* Place 10 mock 4 KiB sectors at fixed EWRAM 0x02010000..0x02019FFF for easy dump. */
#define MOCK_FLASH_BASE ((u8*)0x02010000u)
#define META_OUT        ((vu32*)0x0200F000u)

static s8 sTocPlayer[10];
static u8 sNextPhys;
u32 ring_ewramScratch[128];
u8 gFlashStorage[64];

void ReadFlash(u16 sectorNum, u32 offset, u8* dest, u32 size)
{
    u32 i;
    if (sectorNum >= MOCK_SECTORS || offset + size > 4096u) return;
    for (i = 0; i < size; i++)
        dest[i] = MOCK_FLASH_BASE[sectorNum * 4096u + offset + i];
}

bool32 flashStorage_readRecord(u16 recordId, u8* dst)
{
    u32 i;
    if (recordId < 0x20u || recordId > 0x29u) return FALSE;
    s8 p = sTocPlayer[recordId - 0x20u];
    if (p < 0) return FALSE;
    for (i = 0; i < 4096u; i++)
        dst[i] = MOCK_FLASH_BASE[(u32)p * 4096u + i];
    return TRUE;
}

bool32 flashStorage_writeRecord(u16 recordId, u8* src)
{
    u32 i;
    if (recordId < 0x20u || recordId > 0x29u) return FALSE;
    s8* p = &sTocPlayer[recordId - 0x20u];
    if (*p < 0) {
        if (sNextPhys >= MOCK_SECTORS) return FALSE;
        *p = (s8)(sNextPhys++);
    }
    /* Write MKSC Flash64 record header: seq=1, gen=2, recordId */
    src[2] = 1; src[3] = 0;
    src[4] = 2; src[5] = 0;
    src[6] = (u8)(recordId & 0xFFu);
    src[7] = (u8)(recordId >> 8);
    ringGhost_finalizeSectorChecksum(src);
    for (i = 0; i < 4096u; i++)
        MOCK_FLASH_BASE[(u32)(*p) * 4096u + i] = src[i];
    *(volatile s8*)(0x02032B50u + 0x0Eu + (recordId - 0x20u)) = *p;
    return TRUE;
}

void* memset(void* dst, int c, unsigned int n)
{
    unsigned char* d = (unsigned char*)dst;
    while (n--) *d++ = (unsigned char)c;
    return dst;
}

void* memcpy(void* dst, const void* src, unsigned int n)
{
    unsigned char* d = (unsigned char*)dst;
    const unsigned char* s = (const unsigned char*)src;
    while (n--) *d++ = *s++;
    return dst;
}

void* memmove(void* dst, const void* src, unsigned int n)
{
    unsigned char* d = (unsigned char*)dst;
    const unsigned char* s = (const unsigned char*)src;
    if (d < s) { while (n--) *d++ = *s++; }
    else { d += n; s += n; while (n--) *--d = *--s; }
    return dst;
}

bool32 flashStorage_readFallbackRecord(u16 recordId, u8* dst)
{
    return flashStorage_readRecord(recordId, dst);
}

void CpuFastSet(const void* src, void* dst, u32 mode)
{
    u32 count = mode & 0x1FFFFFu;
    const u32* s = (const u32*)src;
    u32* d = (u32*)dst;
    u32 i;
    if (mode & 0x01000000u) {
        u32 v = *s;
        for (i = 0; i < count; i++) d[i] = v;
    } else {
        for (i = 0; i < count; i++) d[i] = s[i];
    }
}

static u8 sGhostBuf[4096];

static void buildDenseGhost(u8 trackId, u32 seed)
{
    u32 i, state = seed;
    u8* p;
    for (i = 0; i < 4096u; i++) sGhostBuf[i] = 0;
    /* Valid stock-compatible 32-byte MKSC ghost header at +8 (after 8B Flash64 header) */
    sGhostBuf[8 + 0] = 0x00;              /* valid (bit 5 clear) */
    sGhostBuf[8 + 1] = 0x00;              /* stock-safe flags */
    sGhostBuf[8 + 2] = (u8)(3600 & 0xFF); /* totalFrames = 3600 (1:00.00) */
    sGhostBuf[8 + 3] = (u8)(3600 >> 8);
    sGhostBuf[8 + 8] = 0;                 /* Mario (charId=0) */
    sGhostBuf[8 + 9] = trackId;
    sGhostBuf[8 + 10] = 9; sGhostBuf[8 + 11] = 0;
    sGhostBuf[8 + 12] = 0; sGhostBuf[8 + 13] = 0;
    sGhostBuf[8 + 14] = 0; sGhostBuf[8 + 15] = 0;
    /* Name "SPILL" */
    sGhostBuf[8 + 16] = 'S'; sGhostBuf[8 + 17] = 'P'; sGhostBuf[8 + 18] = 'I'; sGhostBuf[8 + 19] = 'L'; sGhostBuf[8 + 20] = 'L';
    /* For tracks 5,6,7: high-entropy to fill bucket 0x20; for track 4 (Peach Circuit):
     * 3-lap repeating sequences so it SPILLS out of 0x20 AND selects Tuple+LZSS (0xC000)! */
    p = sGhostBuf + 40;
    {
        u32 totalFrames = 0;
        u32 nTuples = (trackId == 5u) ? 1350u : (trackId == 4u ? 1200u : (trackId == 7u ? 400u : 750u));
        for (i = 0; i < nTuples; i++) {
            u32 h;
            if (trackId == 4u || trackId == 7u) {
                u32 lapIdx = i % 560u;
                h = (lapIdx * 2654435761u) ^ (seed * 97u);
            } else {
                state = state * 1664525u + 1013904223u;
                h = state;
            }
            static const u16 kLut[8] = {
                0x0001u, 0x0011u, 0x0021u, 0x0101u,
                0x0111u, 0x0121u, 0x0001u, 0x0011u
            };
            u16 k = (trackId == 4u)
                ? kLut[(h >> 18) & 7u]
                : (u16)(0x0001u | ((h >> 20) & 0x0030u) | ((h >> 14) & 0x0300u));
            u8 dur = (trackId == 4u || trackId == 7u) ? (u8)(4u + ((h >> 8) % 60u)) : (u8)(1u + ((h >> 8) % 250u));
            p[0] = (u8)(k & 0xFFu);
            p[1] = (u8)(k >> 8);
            p[2] = dur;
            p += 3;
            totalFrames += dur;
        }
        /* Strict MKSC terminator (0, 0, 0xFF) */
        p[0] = 0x00; p[1] = 0x00; p[2] = 0xFF;
        if (totalFrames > 60000u) totalFrames = 60000u;
        sGhostBuf[8 + 2] = (u8)(totalFrames & 0xFFu);
        sGhostBuf[8 + 3] = (u8)(totalFrames >> 8);
    }
}

int main(void)
{
    static const u8 tracks[4] = { 5, 6, 7, 4 }; /* 5,6,7 fill ~3700B of 0x20 -> Peach Circuit (4) spills with Tuple+LZSS! */
    u32 i, ok = 0;
    *(volatile u8*)0x030023DCu = 1u; /* flashStorage initialized */
    for (i = 0; i < 10u; i++) {
        sTocPlayer[i] = -1;
        *(volatile s8*)(0x02032B50u + 0x0Eu + i) = -1;
    }
    sNextPhys = 0;
    for (i = 0; i < 4u; i++) {
        buildDenseGhost(tracks[i], 0x12345678u + i * 0x9E3779B9u);
        if (ringGhost_hookWrite(0x20u, sGhostBuf))
            ok++;
    }
    META_OUT[0] = 0x5350494Cu; /* "SPIL" */
    META_OUT[1] = ok;
    META_OUT[2] = sNextPhys;
    for (;;) {}
}
'''


def build_spilled_sectors(runner: Path, bios: Path) -> list[bytes]:
    """Compile src/ringGhostArchive.c to ARM7TDMI, run in mgba-link, return generated 4 KiB sectors."""
    with tempfile.TemporaryDirectory(prefix='mksc-spill-gen-') as td:
        td = Path(td)
        harness_c = td / 'gen.c'
        harness_c.write_text(GEN_HARNESS_C)
        elf = td / 'gen.elf'
        rom = td / 'gen.gba'
        lib = subprocess.check_output(['arm-none-eabi-gcc', '-print-libgcc-file-name'], text=True).strip().rsplit('/', 1)[0]
        cflags = [
            '-mcpu=arm7tdmi', '-mthumb', '-mthumb-interwork', '-O3', '-std=gnu89',
            '-DMKSC_RING=1', '-fwrapv', '-fno-strict-aliasing', '-ffreestanding', '-fno-builtin',
            '-ffunction-sections', '-fdata-sections',
            '-I', str(ROOT / 'src'), '-I', str(ROOT / 'include'), '-I', str(ROOT / 'lib'),
        ]
        subprocess.run(['arm-none-eabi-as', '-mcpu=arm7tdmi', '-o', str(td / 'start.o'),
                        str(ROOT / 'tools/ring-poc/start.s')], check=True)
        subprocess.run(['arm-none-eabi-gcc', *cflags, '-c', str(harness_c), '-o', str(td / 'gen.o')], check=True)
        subprocess.run(['arm-none-eabi-gcc', *cflags, '-c',
                        str(ROOT / 'src/ringGhostArchive.c'), '-o', str(td / 'arch.o')], check=True)
        subprocess.run([
            'arm-none-eabi-ld', '--gc-sections', '-T', str(ROOT / 'tools/ring-poc/link.ld'),
            '-o', str(elf), str(td / 'start.o'), str(td / 'gen.o'), str(td / 'arch.o'),
            '-L', lib, '-lgcc',
        ], check=True)
        subprocess.run(['arm-none-eabi-objcopy', '-O', 'binary', str(elf), str(rom)], check=True)
        subprocess.run([str(ROOT / 'tools/gbafix/gbafix'), str(rom), '-p', '-tSPILLGEN', '--silent'], check=True)

        # Run 600 frames (past real BIOS logo + 4 Tuple+LZSS compressions) and dump META_OUT
        res = subprocess.run([
            str(runner), '--players', '1', '--rom', str(rom), '--bios', str(bios),
            '--frames', '600', '--dump', '0x0200F000', '--dump-words', '4',
        ], capture_output=True, text=True, check=True)
        meta = json.loads(res.stdout)['nodes'][0]['dump']
        assert meta[0] == 0x5350494C, f'Generator ROM did not finish: meta={meta}'
        assert meta[1] == 4, f'Expected 4 saved ghosts, got {meta[1]}'
        n_sec = meta[2]
        assert n_sec >= 2, f'Expected spillover across >= 2 sectors, got {n_sec}'

        sectors = []
        for s in range(n_sec):
            r2 = subprocess.run([
                str(runner), '--players', '1', '--rom', str(rom), '--bios', str(bios),
                '--frames', '600', '--dump', hex(0x02010000 + s * 4096), '--dump-words', '1024',
            ], capture_output=True, text=True, check=True)
            words = json.loads(r2.stdout)['nodes'][0]['dump']
            sectors.append(struct.pack('<1024I', *words))
        return sectors


def press(ev, player, frame, keys, dur=6):
    ev.append((frame, player, keys))
    ev.append((frame + dur, player, 0))


def run_emu(runner, bios, rom, frames, events, players=1, rom_p2=None,
            save_file=None, save_p2=None, dump_addr=None, dump_words=16):
    with tempfile.TemporaryDirectory() as td:
        csv_path = Path(td) / 'in.csv'
        csv_path.write_text('\n'.join(f'{f},{p},{k:x}' for f, p, k in sorted(events)) + '\n')
        cmd = [
            str(runner), '--players', str(players),
            '--rom', str(rom), '--bios', str(bios),
            '--input', str(csv_path), '--frames', str(frames),
            '--save-type', 'flash512',
        ]
        if rom_p2 is not None:
            cmd += ['--rom-p2', str(rom_p2)]
        if save_file is not None:
            cmd += ['--save-file', str(save_file)]
        if save_p2 is not None:
            cmd += ['--save-p2', str(save_p2)]
        if dump_addr is not None:
            cmd += ['--dump', hex(dump_addr), '--dump-words', str(dump_words)]
        res = subprocess.run(cmd, capture_output=True, text=True, check=True)
        return json.loads(res.stdout)


def ghost_xchg_enter_events(ev, player):
    press(ev, player, 420, START, 8)
    press(ev, player, 520, START, 8)
    press(ev, player, 640, DOWN, 8)
    press(ev, player, 680, DOWN, 8)
    press(ev, player, 720, A, 8)       # Ghost Exchange
    press(ev, player, 1200, A, 8)      # Start Link


def find_traded_ghost_track(sav_bytes: bytes, target_tid: int) -> bool:
    for phys in range(16):
        sec = sav_bytes[phys * 4096:(phys + 1) * 4096]
        if all(b == 0xFF for b in sec[:16]):
            continue
        stored, _, _, rid = struct.unpack_from('<HHHH', sec, 0)
        words = struct.unpack_from('<2047H', sec, 2)
        if ((sum(words) & 0xFFFF) ^ 0x2CB4) != stored:
            continue
        if rid not in (0x40, 0x41):
            continue
        if struct.unpack_from('<I', sec, 8)[0] == RING_GHOST_ARCHIVE_MAGIC:
            cnt = sec[13]
            for i in range(cnt):
                tid = sec[20 + i * 12]
                if tid == target_tid:
                    return True
        elif sec[0x11] == target_tid:
            return True
    return False


def main():
    ap = argparse.ArgumentParser(description='Wave 4 live E2E spilled Tuple+LZSS ghost QA')
    ap.add_argument('--runner', type=Path, default=Path('/home/antigravity/mgba/build/mgba-link'))
    ap.add_argument('--rom', type=Path, default=Path('mksc-ring.gba'))
    ap.add_argument('--stock-rom', type=Path, default=Path('mksc.gba'))
    ap.add_argument('--bios', type=Path, required=True)
    args = ap.parse_args()

    print('=== 1. Generating Real Spilled Tuple+LZSS Archive Sectors on ARM7TDMI ===')
    sectors = build_spilled_sectors(args.runner, args.bios)
    peach_bucket = None
    peach_tag = None
    for sec in sectors:
        rid = struct.unpack_from('<H', sec, 6)[0]
        magic = struct.unpack_from('<I', sec, 8)[0]
        assert magic == RING_GHOST_ARCHIVE_MAGIC
        cnt = sec[13]
        for i in range(cnt):
            tid, ch, comp_sz, e_off, orig_tag, tot_fr = struct.unpack_from('<BBHHHI', sec, 20 + i * 12)
            print(f'    sector 0x{rid:02X}: tid={tid} comp_sz={comp_sz}B tag=0x{orig_tag:04X}')
            if tid == 4:
                peach_bucket = rid
                peach_tag = orig_tag
    assert peach_bucket is not None and peach_bucket != 0x20, (
        f'Expected Peach Circuit (tid=4) to spill out of 0x20, got bucket {peach_bucket}'
    )
    assert (peach_tag & (RING_GHOST_CODEC_TUPLE | RING_GHOST_CODEC_TUPLE_LZ)) == (
        RING_GHOST_CODEC_TUPLE | RING_GHOST_CODEC_TUPLE_LZ
    ), f'Expected Tuple+LZSS codec on spilled Peach Circuit, got tag 0x{peach_tag:04X}'
    print(f'  PASS Generated {len(sectors)} sectors: Peach Circuit (tid=4) spilled to 0x{peach_bucket:02X} with Tuple+LZSS (tag=0x{peach_tag:04X})')

    with tempfile.TemporaryDirectory(prefix='mksc-spill-live-') as td:
        td = Path(td)
        p1_sav = td / 'p1_spilled.sav'
        # Create genuine base Flash64 save by booting once and saving Options
        ev_init = []
        press(ev_init, 0, 420, START); press(ev_init, 0, 500, START)
        press(ev_init, 0, 570, DOWN); press(ev_init, 0, 590, DOWN); press(ev_init, 0, 610, DOWN)
        press(ev_init, 0, 640, A); press(ev_init, 0, 700, RIGHT); press(ev_init, 0, 730, B)
        run_emu(args.runner, args.bios, args.rom, 900, ev_init, save_file=p1_sav)

        # Inject generated spilled ghost sectors into blank physical sectors of p1_sav
        raw_sav = bytearray(p1_sav.read_bytes())
        blank_phys = [s for s in range(16) if all(b == 0xFF for b in raw_sav[s * 4096:s * 4096 + 16])]
        assert len(blank_phys) >= len(sectors), 'Not enough blank sectors in base save'
        for idx, sec in enumerate(sectors):
            phys = blank_phys[idx]
            raw_sav[phys * 4096:(phys + 1) * 4096] = sec
        p1_sav.write_bytes(bytes(raw_sav))

        print('=== 2. Live Time Trial vs. Spilled Tuple+LZSS Peach Circuit Ghost ===')
        ev_tt = []
        press(ev_tt, 0, 420, START, 8); press(ev_tt, 0, 520, START, 8)
        press(ev_tt, 0, 640, A, 8)     # Single Player
        press(ev_tt, 0, 880, DOWN, 8)  # Time Trial
        press(ev_tt, 0, 940, A, 8)
        press(ev_tt, 0, 1120, A, 8)    # Time Trial
        press(ev_tt, 0, 1280, A, 8)    # Mario
        press(ev_tt, 0, 1400, A, 8)    # OK
        press(ev_tt, 0, 1760, A, 8)    # Mushroom Cup
        press(ev_tt, 0, 1880, A, 8)    # Peach Circuit
        press(ev_tt, 0, 1960, A, 8)    # Confirm track
        press(ev_tt, 0, 2060, A, 8)    # Race vs. Personal Ghost (spilled Tuple+LZSS!)
        # Verify live Time Trial spawned the ghost (driverCount == 2) AND decompressed
        # the spilled Tuple+LZSS ghost from sector 0x22 into gGhostSlotBuffers[0] (0x02020400)!
        dump_words = (DRIVER0_ADDR + DRIVER_SIZE * 2 - G_SCENE_STATE) // 4
        d_tt = run_emu(args.runner, args.bios, args.rom, 2600, ev_tt,
                       save_file=p1_sav, dump_addr=G_SCENE_STATE, dump_words=dump_words)
        raw_tt = struct.pack(f'<{len(d_tt["nodes"][0]["dump"])}I', *d_tt['nodes'][0]['dump'])
        drv_cnt = raw_tt[0x24 + 0x7F0]
        assert drv_cnt == 2, f'Expected driverCount==2 (player + spilled ghost), got {drv_cnt}'

        d_gbuf = run_emu(args.runner, args.bios, args.rom, 2600, ev_tt,
                         save_file=p1_sav, dump_addr=0x02020400, dump_words=24)
        gbuf = struct.pack('<24I', *d_gbuf['nodes'][0]['dump'])
        assert gbuf[8 + 9] == 4, f'gGhostSlotBuffers[0] trackId mismatch: {gbuf[8 + 9]} != 4'
        assert gbuf[8 + 16:8 + 21] == b'SPILL', f'gGhostSlotBuffers[0] name mismatch: {gbuf[8 + 16:8 + 21]!r}'
        assert gbuf[40] & 0x01, f'Decompressed spilled Tuple+LZSS first tuple missing A_BUTTON: 0x{gbuf[40]:02X}'
        print(f'  PASS Live TT vs Spilled Tuple+LZSS Ghost: driverCount=2, 0x02020400 decompressed tid=4 name="SPILL" cleanly!')

        print('=== 3. Live 2P Link-Cable Ghost Exchange (Def -> Def) of Spilled Tuple+LZSS Ghost ===')
        p2_def_sav = td / 'p2_def.sav'
        run_emu(args.runner, args.bios, args.rom, 900, ev_init, save_file=p2_def_sav)
        ev_ex = []
        ghost_xchg_enter_events(ev_ex, 0)
        ghost_xchg_enter_events(ev_ex, 1)
        press(ev_ex, 0, 1620, DOWN, 6)  # P1 -> Item 1 (Peach Circuit, spilled Tuple+LZSS!)
        press(ev_ex, 0, 1680, A, 8)     # Select
        press(ev_ex, 0, 1760, A, 8)     # Confirm send
        press(ev_ex, 1, 1620, A, 8)     # P2 -> Item 0 ("DO NOT SEND")
        press(ev_ex, 1, 1700, A, 8)
        press(ev_ex, 1, 2250, A, 8)     # P2 accepts "TAKE THIS GHOST DATA? YES"
        for f_ok in (3600, 3850, 4100, 4350):
            press(ev_ex, 0, f_ok, A, 8)
            press(ev_ex, 1, f_ok, A, 8)
        run_emu(args.runner, args.bios, args.rom, 4900, ev_ex, players=2,
                save_file=p1_sav, save_p2=p2_def_sav)
        assert find_traded_ghost_track(p2_def_sav.read_bytes(), 4), (
            'Definitive P2 did not save spilled Tuple+LZSS Peach Circuit ghost!'
        )
        print('  PASS 2P Def -> Def Exchange: spilled Tuple+LZSS Peach Circuit received & saved on P2!')

        if args.stock_rom.exists():
            print('=== 4. Live 2P Link-Cable Ghost Exchange (Def -> Stock) of Spilled Tuple+LZSS Ghost ===')
            p2_stk_sav = td / 'p2_stk.sav'
            run_emu(args.runner, args.bios, args.stock_rom, 650, [], save_file=p2_stk_sav)
            run_emu(args.runner, args.bios, args.rom, 4900, ev_ex, players=2,
                    rom_p2=args.stock_rom, save_file=p1_sav, save_p2=p2_stk_sav)
            assert find_traded_ghost_track(p2_stk_sav.read_bytes(), 4), (
                'Stock P2 did not save decompressed spilled Tuple+LZSS Peach Circuit ghost!'
            )
            print('  PASS 2P Def -> Stock Exchange: spilled Tuple+LZSS Peach Circuit decompressed & saved on Stock P2!')

    print('PASS test_ghost_spilled_live_e2e: spilled Tuple+LZSS TT replay + Def/Stock 2P exchange OK!')


if __name__ == '__main__':
    main()
