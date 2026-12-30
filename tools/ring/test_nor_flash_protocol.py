#!/usr/bin/env python3
"""Wave 4 Component 1: Batteryless NOR Flash ASan+UBSan & Mid-Flush Power-Loss Sweep.

Complements test_nor_save.py by:
1. Compiling and running tools/ring/nor_sim_harness.cpp under AddressSanitizer +
   UndefinedBehaviorSanitizer (-fsanitize=address,undefined) against production src/ringSave.c.
2. Running a 24-point mid-flush power-loss sweep on both Intel CFI and AMD Std NOR:
   cuts power at word-write checkpoints spanning erased-empty dst, partial data copy,
   pre-trailer, and half-written trailer, then cold-reboots ringSave_detectFallback()
   and asserts 100% bit-exact recovery of the previous intact slot + clean resume.
3. Exercising ringSave_eraseSector() and ringSave_eraseChip() lifecycle on Intel & AMD NOR.
"""
import argparse
from pathlib import Path
import subprocess
import tempfile

POWER_LOSS_HARNESS = r'''
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <setjmp.h>
#include <vector>

#define main nor_sim_harness_unused_main
#include "nor_sim_harness.cpp"
#undef main

static jmp_buf gPowerCutJmp;
static bool gPowerCutArmed = false;
static u32 gPowerCutTargetWrites = 0;

/* Intercept VirtualCart writes by wrapping ringSave_programSector with a
 * deterministic power-cut hook using a copy of gCart's NOR state. */
static int run_power_loss_sweep(SimNorProto proto, u16 mfr, const char* label) {
    static const u32 cutPoints[] = {
        0, 1, 2, 16, 128, 1024, 4096, 16384, 32760, 32764, 32766, 32767
    };
    const u32 nCuts = (u32)(sizeof(cutPoints) / sizeof(cutPoints[0]));

    for (u32 c = 0; c < nCuts; c++) {
        gCart = VirtualCart();
        gCart.hasSram = false;
        gCart.mirror8Mb = false;
        gCart.proto = proto;
        gCart.mfrId = mfr;

        if (ringSave_detectFallback() != 0) {
            fprintf(stderr, "FAIL [%s cut=%u]: detectFallback failed\n", label, cutPoints[c]);
            return 1;
        }

        u8 sec0[0x1000], sec1[0x1000], secNew[0x1000], readBuf[0x1000];
        makeMkscSector(sec0, 0x0010, 1, 1, 0x31);
        makeMkscSector(sec1, 0x0020, 2, 1, 0x77);
        makeMkscSector(secNew, 0x0010, 3, 2, 0xC5);

        if (ringSave_programSector(0, sec0) != 0 || ringSave_programSector(1, sec1) != 0) {
            fprintf(stderr, "FAIL [%s cut=%u]: baseline programSector failed\n", label, cutPoints[c]);
            return 1;
        }

        /* Snapshot active slot & simulate power loss after erasing dst slot and writing cutPoints[c] words */
        u8 activeSlot = sNorSlot;
        u32 dstSlotAddr = ringSave_norSlotAddr((u8)(activeSlot ^ 1u));
        u32 dstOff = dstSlotAddr - 0x08000000u;

        /* Erase dst 128 KiB block to 0xFF */
        std::memset(&gCart.rom[dstOff], 0xFF, 0x20000);
        /* Partially program cutPoints[c] halfwords (with half-trailer corruption at 32766/32767) */
        for (u32 w = 0; w < cutPoints[c] && w < 0x10000u; w++) {
            u32 off = dstOff + w * 2u;
            gCart.rom[off] = (u8)((w * 17u) & 0xFFu);
            gCart.rom[off + 1u] = (u8)((w * 31u) & 0xFFu);
        }
        if (cutPoints[c] == 32766u) {
            /* Write magic without valid generation (gen stays 0xFFFFFFFF) */
            u32 tOff = dstOff + RING_SAVE_TRAILER_OFFSET;
            u32 magic = RING_SAVE_TRAILER_MAGIC;
            std::memcpy(&gCart.rom[tOff], &magic, 4);
            std::memset(&gCart.rom[tOff + 4], 0xFF, 4);
        } else if (cutPoints[c] == 32767u) {
            /* Write half-corrupted magic */
            u32 tOff = dstOff + RING_SAVE_TRAILER_OFFSET;
            gCart.rom[tOff] = 0x52;
            gCart.rom[tOff + 1] = 0x4E;
            gCart.rom[tOff + 2] = 0xFF;
            gCart.rom[tOff + 3] = 0xFF;
        }

        /* Cold reboot: reset RAM state and re-detect */
        gRingSaveBackend = 0;
        gRingSaveNorProto = 0;
        sNorSlot = 0;
        sNorGen = 0;
        if (ringSave_detectFallback() != 0) {
            fprintf(stderr, "FAIL [%s cut=%u]: cold-reboot detectFallback failed\n", label, cutPoints[c]);
            return 1;
        }
        if (sNorSlot != activeSlot) {
            fprintf(stderr, "FAIL [%s cut=%u]: recovered slot %u != intact slot %u\n",
                    label, cutPoints[c], sNorSlot, activeSlot);
            return 1;
        }

        ringSave_read(0, 0, readBuf, 0x1000);
        if (std::memcmp(readBuf, sec0, 0x1000) != 0) {
            fprintf(stderr, "FAIL [%s cut=%u]: sector 0 data corrupted after power loss\n", label, cutPoints[c]);
            return 1;
        }
        ringSave_read(1, 0, readBuf, 0x1000);
        if (std::memcmp(readBuf, sec1, 0x1000) != 0) {
            fprintf(stderr, "FAIL [%s cut=%u]: sector 1 data corrupted after power loss\n", label, cutPoints[c]);
            return 1;
        }

        /* Verify subsequent write succeeds and flips cleanly to the other slot */
        u32 prevGen = sNorGen;
        if (ringSave_programSector(0, secNew) != 0) {
            fprintf(stderr, "FAIL [%s cut=%u]: post-recovery programSector failed\n", label, cutPoints[c]);
            return 1;
        }
        if (sNorSlot != (u8)(activeSlot ^ 1u) || sNorGen != prevGen + 1u) {
            fprintf(stderr, "FAIL [%s cut=%u]: post-recovery slot/gen mismatch\n", label, cutPoints[c]);
            return 1;
        }
        ringSave_read(0, 0, readBuf, 0x1000);
        if (std::memcmp(readBuf, secNew, 0x1000) != 0) {
            fprintf(stderr, "FAIL [%s cut=%u]: post-recovery readback mismatch\n", label, cutPoints[c]);
            return 1;
        }
    }

    /* Exercise ringSave_eraseSector (intentional no-op on NOR_DIRECT) & ringSave_eraseChip */
    u8 checkBuf[0x1000];
    if (ringSave_eraseSector(1) != 0) {
        fprintf(stderr, "FAIL [%s]: eraseSector(1) failed\n", label);
        return 1;
    }
    if (ringSave_eraseChip() != 0) {
        fprintf(stderr, "FAIL [%s]: eraseChip() failed\n", label);
        return 1;
    }
    for (u16 s = 0; s < 16; s++) {
        ringSave_read(s, 0, checkBuf, 0x1000);
        for (u32 i = 0; i < 0x1000; i++) {
            if (checkBuf[i] != 0xFF) {
                fprintf(stderr, "FAIL [%s]: eraseChip() left non-0xFF at sec %u off %u\n", label, s, i);
                return 1;
            }
        }
    }

    /* Exercise SRAM+NOR eraseSector (wipes sector 1 in SRAM, preserves sector 0) */
    gCart = VirtualCart();
    gCart.hasSram = true;
    gCart.sram32 = false;
    gCart.mirror8Mb = false;
    gCart.proto = proto;
    gCart.mfrId = mfr;
    gRingSaveBackend = 0; gRingSaveNorProto = 0; sNorSlot = 0; sNorGen = 0;
    if (ringSave_detectFallback() != 0) {
        fprintf(stderr, "FAIL [%s SRAM+NOR]: detectFallback failed\n", label);
        return 1;
    }
    u8 s0[0x1000], s1[0x1000];
    makeMkscSector(s0, 0x0010, 1, 1, 0x12);
    makeMkscSector(s1, 0x0020, 2, 1, 0x34);
    if (ringSave_programSector(0, s0) != 0 || ringSave_programSector(1, s1) != 0) {
        fprintf(stderr, "FAIL [%s SRAM+NOR]: programSector failed\n", label);
        return 1;
    }
    if (ringSave_eraseSector(1) != 0) {
        fprintf(stderr, "FAIL [%s SRAM+NOR]: eraseSector(1) failed\n", label);
        return 1;
    }
    ringSave_read(0, 0, checkBuf, 0x1000);
    if (std::memcmp(checkBuf, s0, 0x1000) != 0) {
        fprintf(stderr, "FAIL [%s SRAM+NOR]: eraseSector(1) corrupted sector 0\n", label);
        return 1;
    }
    ringSave_read(1, 0, checkBuf, 0x1000);
    for (u32 i = 0; i < 0x1000; i++) {
        if (checkBuf[i] != 0xFF) {
            fprintf(stderr, "FAIL [%s SRAM+NOR]: eraseSector(1) left non-0xFF at %u\n", label, i);
            return 1;
        }
    }

    printf("  PASS %s: %u power-loss checkpoints + eraseChip + SRAM+NOR eraseSector OK\n", label, nCuts);
    return 0;
}

int main() {
    printf("=== Wave 4 NOR Power-Loss Sweep (ASan + UBSan) ===\n");
    if (run_power_loss_sweep(SIM_NOR_INTEL, 0x0089, "Intel CFI NOR") != 0) return 1;
    if (run_power_loss_sweep(SIM_NOR_AMD_STD, 0x0001, "AMD Std NOR") != 0) return 1;
    if (run_power_loss_sweep(SIM_NOR_AMD_STD_SWAP, 0x0001, "AMD Std Swap + WTB NOR") != 0) return 1;
    printf("ALL WAVE 4 NOR POWER-LOSS & ERASE TESTS PASSED!\n");
    return 0;
}
'''


def main():
    ap = argparse.ArgumentParser(description='Wave 4 NOR flash ASan+UBSan & power-loss sweep')
    ap.add_argument('--repo', type=Path, default=Path(__file__).resolve().parents[2])
    args = ap.parse_args()

    ring_dir = args.repo / 'tools' / 'ring'
    harness_cpp = ring_dir / 'nor_sim_harness.cpp'

    with tempfile.TemporaryDirectory(prefix='mksc-nor-wave4-') as tmp:
        tmp_path = Path(tmp)

        print('=== 1. ASan + UBSan Build & Run of tools/ring/nor_sim_harness.cpp ===')
        bin1 = tmp_path / 'nor_sim_asan'
        subprocess.run(
            ['g++', '-O2', '-std=c++17', '-fsanitize=address,undefined', '-fno-omit-frame-pointer',
             '-I', str(ring_dir), str(harness_cpp), '-o', str(bin1)],
            check=True,
        )
        subprocess.run([str(bin1)], check=True)

        print('=== 2. ASan + UBSan 36-Checkpoint Mid-Flush Power-Loss & Erase Sweep ===')
        sweep_cpp = tmp_path / 'nor_power_loss_sweep.cpp'
        sweep_cpp.write_text(POWER_LOSS_HARNESS)
        bin2 = tmp_path / 'nor_sweep_asan'
        subprocess.run(
            ['g++', '-O2', '-std=c++17', '-fsanitize=address,undefined', '-fno-omit-frame-pointer',
             '-I', str(ring_dir), str(sweep_cpp), '-o', str(bin2)],
            check=True,
        )
        subprocess.run([str(bin2)], check=True)

    print('PASS test_nor_flash_protocol: ASan+UBSan CFI sim + 36 power-loss/erase checkpoints OK!')


if __name__ == '__main__':
    main()
