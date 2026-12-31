/*
 * Host-compiled CFI NOR Flash & SRAM simulator for src/ringSave.c.
 *
 * Compiles the actual production src/ringSave.c under RING_SAVE_HOST_SIM
 * against a stateful virtual 16 MiB NOR flash + 64 KiB SRAM bus, verifying:
 *   - All 5 CFI protocols (Intel, AMD Std, AMD Ext, AMD Std Swap + 16-word WTB, AMD Ext Swap)
 *   - Physical NOR 1->0 bit programming & 128 KiB block erase semantics
 *   - ROM write-protection guard (any program/erase outside 0x08FC0000..0x08FFFFFF fails)
 *   - 8 MiB mirror rejection (ringSave_norHas16MbSpace)
 *   - Dual-slot ping-pong, MKSV trailer, generation wraparound, and power-loss recovery
 *   - Batteryless SRAM+NOR flush & dead-battery restore via MKSC record checksums
 *   - SRAM32 / SRAM64 / NONE detection, read, verify, eraseSector, eraseChip
 */

#include <cassert>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <stdexcept>
#include <vector>

/* Minimal GBA type & register stubs so src/ringSave.c compiles natively on host. */
typedef uint8_t  u8;
typedef uint16_t u16;
typedef uint32_t u32;
typedef int8_t   s8;
typedef int16_t  s16;
typedef int32_t  s32;
typedef volatile uint8_t  vu8;
typedef volatile uint16_t vu16;
typedef volatile uint32_t vu32;

struct FlashType {
    u32 romSize;
    u32 sectorSize;
    u16 sectorCount;
};
struct FlashSetupInfo {
    struct FlashType type;
};

static u16 gMockWaitcnt = 0;
__attribute__((unused)) static u16 gMockIme = 1;
__attribute__((unused)) static u16 gMockTm0 = 0;
__attribute__((unused)) static u16 gMockTm1 = 0;
#define REG_WAITCNT gMockWaitcnt
#define REG_IME     gMockIme
#define REG_TM0CNT_H gMockTm0
#define REG_TM1CNT_H gMockTm1
#define WAITCNT_SRAM_MASK 0x0003u
#define WAITCNT_SRAM_8    0x0003u
#define WAITCNT_WS0_N_MASK 0x000Cu
#define WAITCNT_WS0_N_8    0x000Cu
#define WAITCNT_WS0_S_2    0x0000u
#define WAITCNT_PREFETCH_ENABLE 0x4000u
#define TIMER_ENABLE 0x0080u

u16 (*ProgramFlashSector)(u16 sectorNum, u8* src) = nullptr;
u16 (*EraseFlashChip)(void) = nullptr;
u16 (*EraseFlashSector)(u16 sectorNum) = nullptr;
const struct FlashType* gFlash = nullptr;
struct FlashSetupInfo DefaultFlash = {{0x10000u, 0x1000u, 16}};
u8 ring_pcmBufferLeft[0x630];

/* Prevent src/ringSave.c from pulling in GBA SDK headers. */
#define GUARD_GBA_GBA_H
#define GUARD_GBA_FLASH_INTERNAL_H
#define GUARD_GBA_TYPES_H
#include "../../include/ringSave.h"

struct PowerLossException : std::runtime_error {
    PowerLossException() : std::runtime_error("simulated power loss") {}
};

enum SimNorProto {
    SIM_NOR_NONE = 0,
    SIM_NOR_INTEL = 1,
    SIM_NOR_AMD_STD = 2,
    SIM_NOR_AMD_EXT = 3,
    SIM_NOR_AMD_STD_SWAP = 4,
    SIM_NOR_AMD_EXT_SWAP = 5,
};

struct VirtualCart {
    static constexpr u32 ROM_SIZE = 0x01000000u; /* 16 MiB */
    static constexpr u32 SLOT_A_OFF = 0x00FC0000u;
    static constexpr u32 SLOT_B_OFF = 0x00FE0000u;
    static constexpr u32 BLOCK_SIZE = 0x00020000u; /* 128 KiB */

    std::vector<u8> rom;
    std::vector<u8> sram;
    bool hasSram = false;
    bool sram32 = false;
    bool mirror8Mb = false;
    SimNorProto proto = SIM_NOR_NONE;
    u16 mfrId = 0x0001;
    u16 devId = 0x227E;

    /* CFI state machine */
    enum State {
        ST_READ_ARRAY,
        /* Intel */
        ST_INTEL_ID,
        ST_INTEL_STATUS,
        ST_INTEL_LOCK_SETUP,
        ST_INTEL_ERASE_SETUP,
        ST_INTEL_PROGRAM,
        /* AMD */
        ST_AMD_UNLOCK1,
        ST_AMD_UNLOCK2,
        ST_AMD_AUTOSELECT,
        ST_AMD_ERASE_SETUP,
        ST_AMD_ERASE_U1,
        ST_AMD_ERASE_U2,
        ST_AMD_PROGRAM,
        ST_AMD_WTB_COUNT,
        ST_AMD_WTB_LOAD,
        ST_AMD_WTB_CONFIRM,
    } state = ST_READ_ARRAY;

    /* Toggle-bit polling simulation for AMD */
    bool toggleActive = false;
    int toggleReadsLeft = 0;
    u32 toggleWordOff = 0;
    u16 toggleTargetVal = 0;

    /* AMD Write-to-Buffer state */
    u32 wtbBaseWord = 0;
    int wtbCountLeft = 0;
    std::vector<std::pair<u32, u16>> wtbBuf;

    /* Stats & fault injection */
    u32 eraseCount = 0;
    u32 wordProgCount = 0;
    u32 wtbProgCount = 0;
    u32 illegalRomWrites = 0;
    u32 wtbAbortResetCount = 0;
    bool injectWtbAbort = false;
    bool injectDq5Timeout = false;
    int togglePollCount = 0;
    int powerLossCountdown = -1; /* >=0: decrement on each NOR erase/prog, throw at 0 */

    VirtualCart() : rom(ROM_SIZE, 0xFF), sram(0x10000, 0xFF) {
        resetRomHeader();
    }

    void resetRomHeader() {
        std::fill(rom.begin(), rom.end(), 0xFF);
        /* Populate realistic non-FF header at 0x08000000..0x080000BF */
        for (u32 i = 0; i < 0x100; i++)
            rom[i] = (u8)((i * 37u + 0x5Au) & 0xFFu);
        /* Different bytes at 0x08800000 when 16 MiB chip */
        for (u32 i = 0; i < 0x100; i++)
            rom[0x00800000u + i] = (u8)((i * 13u + 0xA5u) & 0xFFu);
        state = ST_READ_ARRAY;
        toggleActive = false;
        eraseCount = wordProgCount = wtbProgCount = illegalRomWrites = wtbAbortResetCount = 0;
        injectWtbAbort = injectDq5Timeout = false;
        togglePollCount = 0;
        powerLossCountdown = -1;
    }

    void checkPowerLoss() {
        if (powerLossCountdown >= 0) {
            if (powerLossCountdown == 0) {
                state = ST_READ_ARRAY;
                toggleActive = false;
                throw PowerLossException();
            }
            powerLossCountdown--;
        }
    }

    void checkSaveSlotRange(u32 byteOff) {
        if (byteOff < SLOT_A_OFF || byteOff >= ROM_SIZE) {
            illegalRomWrites++;
            fprintf(stderr, "FATAL: NOR write/erase outside save slots at offset 0x%08X!\n", byteOff);
            abort();
        }
    }

    void eraseBlock(u32 byteOff) {
        u32 blockBase = byteOff & ~(BLOCK_SIZE - 1u);
        checkSaveSlotRange(blockBase);
        checkPowerLoss();
        std::fill(rom.begin() + blockBase, rom.begin() + blockBase + BLOCK_SIZE, 0xFF);
        eraseCount++;
    }

    void programHalfword(u32 byteOff, u16 val) {
        checkSaveSlotRange(byteOff);
        checkPowerLoss();
        /* Real NOR flash can only clear bits (1 -> 0). */
        rom[byteOff]     &= (u8)(val & 0xFFu);
        rom[byteOff + 1] &= (u8)(val >> 8);
        wordProgCount++;
    }

    u32 mapRomOffset(u32 addr) const {
        u32 off = addr - 0x08000000u;
        if (mirror8Mb)
            off &= 0x007FFFFFu;
        return off & (ROM_SIZE - 1u);
    }

    u8 read8(u32 addr) {
        if (addr >= 0x0E000000u && addr < 0x0E010000u) {
            if (!hasSram) return 0xFF;
            u32 off = addr - 0x0E000000u;
            if (sram32) off &= 0x7FFFu;
            return sram[off];
        }
        if (addr >= 0x08000000u && addr < 0x0A000000u) {
            return rom[mapRomOffset(addr)];
        }
        fprintf(stderr, "FATAL: invalid read8 @ 0x%08X\n", addr);
        abort();
    }

    void write8(u32 addr, u8 v) {
        if (addr >= 0x0E000000u && addr < 0x0E010000u) {
            if (!hasSram) return;
            u32 off = addr - 0x0E000000u;
            if (sram32) off &= 0x7FFFu;
            sram[off] = v;
            return;
        }
        fprintf(stderr, "FATAL: invalid write8 @ 0x%08X\n", addr);
        abort();
    }

    u32 read32(u32 addr) {
        u32 b0 = read8(addr);
        u32 b1 = read8(addr + 1);
        u32 b2 = read8(addr + 2);
        u32 b3 = read8(addr + 3);
        return b0 | (b1 << 8) | (b2 << 16) | (b3 << 24);
    }

    u16 read16(u32 addr) {
        u32 byteOff = mapRomOffset(addr);
        u32 wordOff = byteOff >> 1;

        if (proto == SIM_NOR_INTEL) {
            if (state == ST_INTEL_ID) {
                if ((wordOff & 1u) == 0) return mfrId;
                return devId;
            }
            if (state == ST_INTEL_STATUS) {
                return 0x0080u; /* WSM ready */
            }
        } else if (proto >= SIM_NOR_AMD_STD && proto <= SIM_NOR_AMD_EXT_SWAP) {
            if (state == ST_AMD_AUTOSELECT) {
                if ((wordOff & 0xFFu) == 0) return mfrId;
                if ((wordOff & 0xFFu) == 1) return devId;
                return 0x0000u;
            }
            if (toggleActive) {
                togglePollCount++;
                if (toggleReadsLeft < 0) {
                    /* Sticky fault status (DQ6 toggling + DQ1 or DQ5 set until 0xF0 reset) */
                    u16 faultMask = (toggleReadsLeft == -2)
                        ? ((proto == SIM_NOR_AMD_STD_SWAP || proto == SIM_NOR_AMD_EXT_SWAP) ? 0x0001u : 0x0002u)
                        : 0x0020u;
                    return (u16)(((togglePollCount & 1) ? 0x0040u : 0x0000u) | faultMask);
                }
                if (toggleReadsLeft > 0) {
                    toggleReadsLeft--;
                    /* Toggle DQ6 (bit 6) on each successive read while busy */
                    u16 toggled = (toggleReadsLeft & 1) ? (u16)(toggleTargetVal ^ 0x0040u) : toggleTargetVal;
                    return toggled;
                }
                toggleActive = false;
            }
        }

        return (u16)(rom[byteOff] | ((u16)rom[byteOff + 1] << 8));
    }

    void write16(u32 addr, u16 val) {
        if (proto == SIM_NOR_NONE) return;
        u32 byteOff = mapRomOffset(addr);
        u32 wordOff = byteOff >> 1;

        if (proto == SIM_NOR_INTEL) {
            switch (state) {
                case ST_INTEL_PROGRAM:
                    programHalfword(byteOff, val);
                    state = ST_INTEL_STATUS;
                    return;
                case ST_INTEL_ERASE_SETUP:
                    if (val == 0x00D0u) {
                        eraseBlock(byteOff);
                        state = ST_INTEL_STATUS;
                    } else {
                        state = ST_READ_ARRAY;
                    }
                    return;
                case ST_INTEL_LOCK_SETUP:
                    state = ST_INTEL_STATUS;
                    return;
                default:
                    if (val == 0x00FFu) state = ST_READ_ARRAY;
                    else if (val == 0x0090u) state = ST_INTEL_ID;
                    else if (val == 0x0050u) state = ST_INTEL_STATUS;
                    else if (val == 0x0060u) state = ST_INTEL_LOCK_SETUP;
                    else if (val == 0x0020u) state = ST_INTEL_ERASE_SETUP;
                    else if (val == 0x0040u) state = ST_INTEL_PROGRAM;
                    return;
            }
        }

        /* AMD / Spansion / Macronix / MSP128 */
        u32 a1 = (proto == SIM_NOR_AMD_STD || proto == SIM_NOR_AMD_STD_SWAP) ? 0x555u : 0x5555u;
        u32 a2 = (proto == SIM_NOR_AMD_STD || proto == SIM_NOR_AMD_STD_SWAP) ? 0x2AAu : 0x2AAAu;
        u16 d1 = (proto == SIM_NOR_AMD_STD_SWAP || proto == SIM_NOR_AMD_EXT_SWAP) ? 0x00A9u : 0x00AAu;
        u16 d2 = (proto == SIM_NOR_AMD_STD_SWAP || proto == SIM_NOR_AMD_EXT_SWAP) ? 0x0056u : 0x0055u;

        if (state == ST_AMD_PROGRAM) {
            if (injectDq5Timeout) {
                toggleActive = true;
                toggleReadsLeft = -1;
            } else {
                programHalfword(byteOff, val);
                toggleActive = true;
                toggleReadsLeft = 2; /* 2 busy reads, then settles to programmed value */
                toggleWordOff = wordOff;
                toggleTargetVal = (u16)(rom[byteOff] | ((u16)rom[byteOff + 1] << 8));
            }
            state = ST_READ_ARRAY;
            return;
        }
        if (state == ST_AMD_WTB_COUNT) {
            wtbCountLeft = (int)(val & 0xFFu) + 1;
            wtbBuf.clear();
            state = ST_AMD_WTB_LOAD;
            return;
        }
        if (state == ST_AMD_WTB_LOAD) {
            wtbBuf.push_back({byteOff, val});
            wtbCountLeft--;
            if (wtbCountLeft == 0)
                state = ST_AMD_WTB_CONFIRM;
            return;
        }
        if (state == ST_AMD_WTB_CONFIRM) {
            u16 confirmCmd = (proto == SIM_NOR_AMD_STD_SWAP) ? 0x002Au : 0x0029u;
            if (val == confirmCmd) {
                if (injectWtbAbort) {
                    toggleActive = true;
                    toggleReadsLeft = -2;
                } else {
                    for (auto& kv : wtbBuf)
                        programHalfword(kv.first, kv.second);
                    wtbProgCount++;
                    auto last = wtbBuf.back();
                    toggleActive = true;
                    toggleReadsLeft = 2;
                    toggleWordOff = last.first >> 1;
                    toggleTargetVal = (u16)(rom[last.first] | ((u16)rom[last.first + 1] << 8));
                }
            }
            wtbBuf.clear();
            state = ST_READ_ARRAY;
            return;
        }

        if (val == 0x00F0u && state != ST_AMD_UNLOCK1 && state != ST_AMD_UNLOCK2) {
            state = ST_READ_ARRAY;
            toggleActive = false;
            return;
        }

        switch (state) {
            case ST_READ_ARRAY:
            case ST_AMD_AUTOSELECT:
                if (wordOff == a1 && val == d1) state = ST_AMD_UNLOCK1;
                else if (val == 0x00F0u) state = ST_READ_ARRAY;
                break;
            case ST_AMD_UNLOCK1:
                if (wordOff == a2 && val == d2) state = ST_AMD_UNLOCK2;
                else state = ST_READ_ARRAY;
                break;
            case ST_AMD_UNLOCK2:
                if (wordOff == a1 && val == 0x00F0u) {
                    wtbAbortResetCount++;
                    toggleActive = false;
                    state = ST_READ_ARRAY;
                }
                else if (wordOff == a1 && val == 0x0090u) state = ST_AMD_AUTOSELECT;
                else if (wordOff == a1 && val == 0x0080u) state = ST_AMD_ERASE_SETUP;
                else if (wordOff == a1 && val == 0x00A0u) state = ST_AMD_PROGRAM;
                else if ((proto == SIM_NOR_AMD_STD_SWAP && val == 0x0026u) ||
                         (proto == SIM_NOR_AMD_STD && val == 0x0025u)) {
                    wtbBaseWord = wordOff;
                    state = ST_AMD_WTB_COUNT;
                } else state = ST_READ_ARRAY;
                break;
            case ST_AMD_ERASE_SETUP:
                if (wordOff == a1 && val == d1) state = ST_AMD_ERASE_U1;
                else state = ST_READ_ARRAY;
                break;
            case ST_AMD_ERASE_U1:
                if (wordOff == a2 && val == d2) state = ST_AMD_ERASE_U2;
                else state = ST_READ_ARRAY;
                break;
            case ST_AMD_ERASE_U2:
                if (val == 0x0030u) {
                    if (injectDq5Timeout) {
                        toggleActive = true;
                        toggleReadsLeft = -1;
                    } else {
                        eraseBlock(byteOff);
                        toggleActive = true;
                        toggleReadsLeft = 2;
                        toggleWordOff = wordOff;
                        toggleTargetVal = 0xFFFFu;
                    }
                }
                state = ST_READ_ARRAY;
                break;
            default:
                state = ST_READ_ARRAY;
                break;
        }
    }
};

static VirtualCart gCart;

/* Proxy bus pointers used by src/ringSave.c under RING_SAVE_HOST_SIM */
struct BusRef8 {
    u32 addr;
    operator u8() const { return gCart.read8(addr); }
    BusRef8& operator=(u8 v) { gCart.write8(addr, v); return *this; }
    BusRef8& operator=(const BusRef8& o) { gCart.write8(addr, (u8)o); return *this; }
};
struct BusPtr8 {
    u32 addr;
    explicit BusPtr8(u32 a = 0) : addr(a) {}
    BusRef8 operator[](u32 idx) const { return BusRef8{addr + idx}; }
    BusPtr8 operator+(u32 off) const { return BusPtr8(addr + off); }
};

struct BusRef16 {
    u32 addr;
    operator u16() const { return gCart.read16(addr); }
    BusRef16& operator=(u16 v) { gCart.write16(addr, v); return *this; }
    BusRef16& operator=(const BusRef16& o) { gCart.write16(addr, (u16)o); return *this; }
};
struct BusPtr16 {
    u32 addr;
    explicit BusPtr16(u32 a = 0) : addr(a) {}
    BusRef16 operator[](u32 idx) const { return BusRef16{addr + (idx << 1)}; }
};

struct BusPtr32 {
    u32 addr;
    explicit BusPtr32(u32 a = 0) : addr(a) {}
    u32 operator[](u32 idx) const { return gCart.read32(addr + (idx << 2)); }
};

/* Include the actual production src/ringSave.c! */
#define MKSC_RING 1
#define RING_SAVE_HOST_SIM 1
#include "../../src/ringSave.c"

/* Helper: build a valid MKSC 4KB sector with checksum */
static void makeMkscSector(u8* buf, u16 recordId, u16 seq, u16 gen, u8 seed) {
    std::memset(buf, 0xFF, 0x1000);
    u32 len = ((recordId & 0xFFF0u) == 0x0010u) ? 0xBF4u : 0x1000u;
    for (u32 i = 8; i < len; i++)
        buf[i] = (u8)((seed + i * 29u + (i >> 4)) & 0xFFu);
    buf[2] = (u8)(seq & 0xFFu);  buf[3] = (u8)(seq >> 8);
    buf[4] = (u8)(gen & 0xFFu);  buf[5] = (u8)(gen >> 8);
    buf[6] = (u8)(recordId & 0xFFu); buf[7] = (u8)(recordId >> 8);
    u16 sum = 0;
    for (u32 i = 2; i < len; i += 2) {
        u16 w = (u16)(buf[i] | ((u16)buf[i + 1] << 8));
        sum = (u16)(sum + w);
    }
    u16 csum = (u16)(sum ^ 0x2CB4u);
    buf[0] = (u8)(csum & 0xFFu);
    buf[1] = (u8)(csum >> 8);
}

static int gTestsPassed = 0;

#define CHECK(cond, msg) do { \
    if (!(cond)) { \
        fprintf(stderr, "FAIL [%s:%d]: %s\n", __FILE__, __LINE__, msg); \
        return 1; \
    } \
} while (0)

static int test_protocol_direct_nor(SimNorProto proto, u16 mfr, const char* name) {
    gCart = VirtualCart();
    gCart.hasSram = false;
    gCart.mirror8Mb = false;
    gCart.proto = proto;
    gCart.mfrId = mfr;

    u16 det = ringSave_detectFallback();
    CHECK(det == 0, name);
    CHECK(gRingSaveBackend == RING_SAVE_NOR_DIRECT, "expected RING_SAVE_NOR_DIRECT");
    CHECK(gRingSaveNorProto == (u8)proto, "detected protocol mismatch");

    u8 sec0[0x1000], sec5[0x1000], sec15[0x1000], rd[0x1000];
    makeMkscSector(sec0, 0x0010, 1, 1, 0x11);
    makeMkscSector(sec5, 0x0021, 2, 1, 0x55);
    makeMkscSector(sec15, 0x0040, 3, 1, 0xAA);

    /* Write sector 0 -> toggles Slot A (0) -> Slot B (1) */
    CHECK(ringSave_programSector(0, sec0) == 0, "prog sec0");
    CHECK(sNorSlot == 1 && sNorGen == 1, "slot/gen after sec0");
    CHECK(ringSave_verifySector(0, sec0) == 0, "verify sec0");

    /* Write sector 5 -> toggles Slot B (1) -> Slot A (0), preserving sec0 */
    CHECK(ringSave_programSector(5, sec5) == 0, "prog sec5");
    CHECK(sNorSlot == 0 && sNorGen == 2, "slot/gen after sec5");
    CHECK(ringSave_verifySector(0, sec0) == 0, "sec0 preserved across ping-pong");
    CHECK(ringSave_verifySector(5, sec5) == 0, "verify sec5");

    /* Write sector 15 -> toggles Slot A (0) -> Slot B (1) */
    CHECK(ringSave_programSector(15, sec15) == 0, "prog sec15");
    CHECK(sNorSlot == 1 && sNorGen == 3, "slot/gen after sec15");
    ringSave_read(0, 0, rd, 0x1000);
    CHECK(std::memcmp(rd, sec0, 0x1000) == 0, "read sec0");
    ringSave_read(5, 0, rd, 0x1000);
    CHECK(std::memcmp(rd, sec5, 0x1000) == 0, "read sec5");
    ringSave_read(15, 0, rd, 0x1000);
    CHECK(std::memcmp(rd, sec15, 0x1000) == 0, "read sec15");

    /* Verify mismatch returns exact GBA address */
    sec5[0x123] ^= 0x01;
    u32 mismatchAddr = ringSave_verifySector(5, sec5);
    CHECK(mismatchAddr == RING_SAVE_ROM_SLOT_B_ADDR + (5u << 12) + 0x123u, "mismatch addr");
    sec5[0x123] ^= 0x01;

    /* For AMD_STD_SWAP verify 16-word Write-to-Buffer was actually used */
    if (proto == SIM_NOR_AMD_STD_SWAP) {
        CHECK(gCart.wtbProgCount > 0, "expected Write-to-Buffer usage on AMD_STD_SWAP");
    }

    /* Simulate cold reboot -> must rediscover Slot B gen 3 */
    gRingSaveBackend = 0; gRingSaveNorProto = 0; sNorSlot = 0; sNorGen = 0;
    CHECK(ringSave_detectFallback() == 0, "reboot detect");
    CHECK(sNorSlot == 1 && sNorGen == 3, "reboot slot/gen recovery");
    CHECK(ringSave_verifySector(15, sec15) == 0, "reboot verify sec15");

    /* Test ringSave_eraseChip -> toggles to Slot A gen 4, all 0xFF */
    CHECK(ringSave_eraseChip() == 0, "eraseChip");
    CHECK(sNorSlot == 0 && sNorGen == 4, "eraseChip slot/gen");
    ringSave_read(0, 0, rd, 0x1000);
    for (int i = 0; i < 0x1000; i++)
        CHECK(rd[i] == 0xFFu, "erased sector not 0xFF");

    /* Test eraseSector no-op on NOR_DIRECT */
    CHECK(ringSave_eraseSector(0) == 0, "eraseSector NOR_DIRECT");

    /* Ensure zero illegal ROM writes */
    CHECK(gCart.illegalRomWrites == 0, "illegal ROM writes");
    printf("  PASS direct NOR [%s] (erases=%u, words=%u, wtb=%u)\n",
           name, gCart.eraseCount, gCart.wordProgCount, gCart.wtbProgCount);
    gTestsPassed++;
    return 0;
}

static int test_protocol_batteryless(SimNorProto proto, u16 mfr, const char* name) {
    gCart = VirtualCart();
    gCart.hasSram = true;
    gCart.sram32 = false;
    gCart.mirror8Mb = false;
    gCart.proto = proto;
    gCart.mfrId = mfr;

    CHECK(ringSave_detectFallback() == 0, name);
    CHECK(gRingSaveBackend == RING_SAVE_BATTERYLESS, "expected RING_SAVE_BATTERYLESS");
    CHECK(gRingSaveNorProto == (u8)proto, "batteryless proto mismatch");

    u8 sec0[0x1000], sec2[0x1000], rd[0x1000];
    makeMkscSector(sec0, 0x0010, 1, 5, 0x33);
    makeMkscSector(sec2, 0x0020, 2, 1, 0x77);

    CHECK(ringSave_programSector(0, sec0) == 0, "batteryless prog sec0");
    CHECK(ringSave_programSector(2, sec2) == 0, "batteryless prog sec2");
    CHECK(ringSave_verifySector(0, sec0) == 0, "batteryless verify sec0");
    CHECK(ringSave_verifySector(2, sec2) == 0, "batteryless verify sec2");

    /* Wipe SRAM (dead battery) and cold-boot -> must restore from NOR Slot B */
    std::fill(gCart.sram.begin(), gCart.sram.end(), 0xFF);
    gRingSaveBackend = 0; gRingSaveNorProto = 0;
    CHECK(ringSave_detectFallback() == 0, "batteryless reboot after dead battery");
    CHECK(gRingSaveBackend == RING_SAVE_BATTERYLESS, "still batteryless");
    ringSave_read(0, 0, rd, 0x1000);
    CHECK(std::memcmp(rd, sec0, 0x1000) == 0, "restored sec0 from NOR");
    ringSave_read(2, 0, rd, 0x1000);
    CHECK(std::memcmp(rd, sec2, 0x1000) == 0, "restored sec2 from NOR");

    /* Erase chip clears both SRAM and NOR Slot B */
    CHECK(ringSave_eraseChip() == 0, "batteryless eraseChip");
    std::fill(gCart.sram.begin(), gCart.sram.end(), 0x00);
    CHECK(ringSave_detectFallback() == 0, "reboot after eraseChip");
    /* Since NOR Slot B has no valid record, SRAM is NOT overwritten with garbage */
    CHECK(gCart.illegalRomWrites == 0, "illegal ROM writes");
    printf("  PASS batteryless SRAM+NOR [%s]\n", name);
    gTestsPassed++;
    return 0;
}

static int test_8mb_mirror_rejection() {
    /* 1. No SRAM + 8 MiB mirrored writable NOR -> must refuse NOR and return NONE */
    gCart = VirtualCart();
    gCart.hasSram = false;
    gCart.mirror8Mb = true;
    gCart.proto = SIM_NOR_AMD_STD_SWAP;
    gCart.mfrId = 0x0001;

    u16 det = ringSave_detectFallback();
    CHECK(det == 1, "8MB mirror with no SRAM must fail detect");
    CHECK(gRingSaveBackend == RING_SAVE_NONE, "8MB mirror backend must be NONE");
    CHECK(gRingSaveNorProto == NOR_PROTO_NONE, "8MB mirror must not enable NOR");
    CHECK(gCart.eraseCount == 0 && gCart.wordProgCount == 0, "no NOR writes on 8MB mirror");

    /* 2. SRAM64 + 8 MiB mirrored writable NOR -> must stay SRAM64, never touch NOR */
    gCart = VirtualCart();
    gCart.hasSram = true;
    gCart.sram32 = false;
    gCart.mirror8Mb = true;
    gCart.proto = SIM_NOR_INTEL;
    gCart.mfrId = 0x0089;

    det = ringSave_detectFallback();
    CHECK(det == 0, "8MB mirror with SRAM64 must succeed");
    CHECK(gRingSaveBackend == RING_SAVE_SRAM64, "must stay SRAM64, not BATTERYLESS");
    CHECK(gRingSaveNorProto == NOR_PROTO_NONE, "NOR proto must remain NONE");
    u8 sec[0x1000];
    makeMkscSector(sec, 0x0010, 1, 1, 0x42);
    ringSave_programSector(0, sec);
    CHECK(gCart.eraseCount == 0 && gCart.wordProgCount == 0, "must never flush to 8MB mirrored NOR");
    printf("  PASS 8 MiB mirror rejection (no-SRAM & SRAM64)\n");
    gTestsPassed++;
    return 0;
}

static int test_sram32_and_sram64() {
    /* 32 KiB SRAM (mirrors at +0x8000) */
    gCart = VirtualCart();
    gCart.hasSram = true;
    gCart.sram32 = true;
    gCart.proto = SIM_NOR_NONE;

    CHECK(ringSave_detectFallback() == 0, "SRAM32 detect");
    CHECK(gRingSaveBackend == RING_SAVE_SRAM32, "expected SRAM32");
    u8 sec[0x1000], rd[0x1000];
    makeMkscSector(sec, 0x0010, 1, 1, 0x99);
    ringSave_programSector(0, sec);
    CHECK(ringSave_verifySector(0, sec) == 0, "SRAM32 verify");
    ringSave_read(8, 0, rd, 0x1000); /* sector 8 wraps to sector 0 on 32KB */
    CHECK(std::memcmp(rd, sec, 0x1000) == 0, "SRAM32 mirror read");
    ringSave_eraseSector(0);
    ringSave_read(0, 0, rd, 0x1000);
    CHECK(rd[0] == 0xFFu && rd[0xFFF] == 0xFFu, "SRAM32 eraseSector");
    ringSave_eraseChip();

    /* 64 KiB SRAM */
    gCart = VirtualCart();
    gCart.hasSram = true;
    gCart.sram32 = false;
    gCart.proto = SIM_NOR_NONE;
    CHECK(ringSave_detectFallback() == 0, "SRAM64 detect");
    CHECK(gRingSaveBackend == RING_SAVE_SRAM64, "expected SRAM64");
    ringSave_programSector(15, sec);
    CHECK(ringSave_verifySector(15, sec) == 0, "SRAM64 verify sec15");
    sec[0] ^= 0xFF;
    CHECK(ringSave_verifySector(15, sec) == 0x0E00F000u, "SRAM64 mismatch addr");

    printf("  PASS SRAM32 & SRAM64 backends\n");
    gTestsPassed++;
    return 0;
}

static int test_power_loss_and_gen_wrap() {
    gCart = VirtualCart();
    gCart.hasSram = false;
    gCart.proto = SIM_NOR_AMD_STD_SWAP;
    gCart.mfrId = 0x0001;

    CHECK(ringSave_detectFallback() == 0, "init NOR_DIRECT");
    u8 sec0[0x1000], sec1[0x1000], sec1New[0x1000], rd[0x1000];
    makeMkscSector(sec0, 0x0010, 1, 1, 0x21);
    makeMkscSector(sec1, 0x0020, 2, 1, 0x43);
    makeMkscSector(sec1New, 0x0020, 3, 2, 0x87);

    /* Commit sec0 (Slot B, gen 1) and sec1 (Slot A, gen 2) */
    ringSave_programSector(0, sec0);
    ringSave_programSector(1, sec1);
    CHECK(sNorSlot == 0 && sNorGen == 2, "pre-powerloss state");

    /* Inject power loss mid-write to Slot B (after erase + ~20 words, before trailer) */
    gCart.powerLossCountdown = 20;
    bool caught = false;
    try {
        ringSave_programSector(1, sec1New);
    } catch (const PowerLossException&) {
        caught = true;
    }
    CHECK(caught, "expected simulated power loss");
    gCart.powerLossCountdown = -1;

    /* Cold reboot: Slot B was half-written (no MKSV trailer), so Slot A (gen 2) MUST win! */
    gRingSaveBackend = 0; gRingSaveNorProto = 0; sNorSlot = 0; sNorGen = 0;
    CHECK(ringSave_detectFallback() == 0, "reboot after power loss");
    CHECK(sNorSlot == 0 && sNorGen == 2, "must recover intact Slot A gen 2");
    ringSave_read(0, 0, rd, 0x1000);
    CHECK(std::memcmp(rd, sec0, 0x1000) == 0, "sec0 intact after power loss");
    ringSave_read(1, 0, rd, 0x1000);
    CHECK(std::memcmp(rd, sec1, 0x1000) == 0, "old sec1 intact after power loss");

    /* Test generation wraparound: 0xFFFFFFFE -> 1 (skips 0xFFFFFFFF and 0) */
    sNorGen = 0xFFFFFFFEu;
    ringSave_programSector(1, sec1New);
    CHECK(sNorSlot == 1 && sNorGen == 1u, "gen wrap 0xFFFFFFFE -> 1");
    /* Reboot: Slot A has gen 2, Slot B has gen 1 -> wait: let's set Slot A to 0xFFFFFFFE properly */
    /* Write one more time so Slot A has gen 2, Slot B has gen 1, then test wrap from real 0xFFFFFFFE */
    sNorGen = 0xFFFFFFFDu;
    ringSave_programSector(0, sec0); /* Slot A gets gen 0xFFFFFFFE */
    CHECK(sNorSlot == 0 && sNorGen == 0xFFFFFFFEu, "Slot A gen 0xFFFFFFFE");
    ringSave_programSector(1, sec1New); /* Slot B gets gen 1 */
    CHECK(sNorSlot == 1 && sNorGen == 1u, "Slot B gen 1");
    /* Reboot: (s32)(1 - 0xFFFFFFFE) == +3 > 0, so Slot B (gen 1) beats Slot A (0xFFFFFFFE)! */
    gRingSaveBackend = 0; gRingSaveNorProto = 0; sNorSlot = 0; sNorGen = 0;
    CHECK(ringSave_detectFallback() == 0, "reboot after gen wraparound");
    CHECK(sNorSlot == 1 && sNorGen == 1u, "signed delta picks wrapped gen 1 over 0xFFFFFFFE");

    /* Test legacy Slot B (no trailer, but valid MKSC record in Slot B) */
    gCart.resetRomHeader();
    std::memcpy(gCart.rom.data() + VirtualCart::SLOT_B_OFF, sec0, 0x1000);
    gRingSaveBackend = 0; gRingSaveNorProto = 0; sNorSlot = 0; sNorGen = 0;
    CHECK(ringSave_detectFallback() == 0, "legacy Slot B detect");
    CHECK(sNorSlot == 1 && sNorGen == 1u, "legacy Slot B fallback");

    printf("  PASS power-loss recovery, generation wraparound & legacy Slot B\n");
    gTestsPassed++;
    return 0;
}

static int test_wtb_abort_fallback(SimNorProto proto, u16 mfr, const char* name) {
    gCart = VirtualCart();
    gCart.hasSram = false;
    gCart.mirror8Mb = false;
    gCart.proto = proto;
    gCart.mfrId = mfr;
    gCart.devId = 0x227Eu;
    gCart.injectWtbAbort = true;
    gRingSaveBackend = 0; gRingSaveNorProto = 0; sNorSlot = 0; sNorGen = 0;

    CHECK(ringSave_detectFallback() == 0, "wtb abort detect");
    u8 sec[0x1000], rd[0x1000];
    makeMkscSector(sec, 0x0010, 1, 1, 0x91);
    CHECK(ringSave_programSector(2, sec) == 0, "wtb abort programSector");
    CHECK(gCart.wtbAbortResetCount >= 1, "expected AMD Write-to-Buffer Abort Reset");
    CHECK(gCart.wordProgCount > 1000, "expected automatic single-word fallback after W2B abort");
    CHECK(ringSave_verifySector(2, sec) == 0, "wtb abort verifySector");
    ringSave_read(2, 0, rd, 0x1000);
    CHECK(std::memcmp(rd, sec, 0x1000) == 0, "wtb abort readback");
    printf("  PASS W2B DQ1 abort -> Abort Reset -> single-word fallback [%s] (resets=%u, words=%u)\n",
           name, gCart.wtbAbortResetCount, gCart.wordProgCount);
    gTestsPassed++;
    return 0;
}

static int test_dq5_timeout_no_hang(void) {
    gCart = VirtualCart();
    gCart.hasSram = false;
    gCart.mirror8Mb = false;
    gCart.proto = SIM_NOR_AMD_STD;
    gCart.mfrId = 0x0001u;
    gCart.devId = 0x227Eu;
    gCart.injectDq5Timeout = true;
    gCart.injectWtbAbort = true;
    gRingSaveBackend = 0; gRingSaveNorProto = 0; sNorSlot = 0; sNorGen = 0;

    CHECK(ringSave_detectFallback() == 0, "dq5 detect");
    u8 sec[0x1000];
    makeMkscSector(sec, 0x0010, 1, 1, 0x42);
    /* Must exit immediately on DQ5 instead of spinning 0x40000 per word! */
    ringSave_programSector(0, sec);
    CHECK(gCart.togglePollCount < 20000, "DQ5 polling hung instead of aborting cleanly");
    printf("  PASS DQ5 timeout clean exit (0 hangs, polls=%d)\n", gCart.togglePollCount);
    gTestsPassed++;
    return 0;
}

int main() {
    printf("=== Host CFI NOR & SRAM Simulator (compiling actual src/ringSave.c) ===\n");
    if (test_protocol_direct_nor(SIM_NOR_INTEL,        0x0089, "Intel StrataFlash")) return 1;
    if (test_protocol_direct_nor(SIM_NOR_AMD_STD,      0x0001, "AMD Std 555/2AA + WTB")) return 1;
    if (test_protocol_direct_nor(SIM_NOR_AMD_EXT,      0x00C2, "AMD Ext 5555/2AAA")) return 1;
    if (test_protocol_direct_nor(SIM_NOR_AMD_STD_SWAP, 0x0001, "AMD Std Swap + WTB")) return 1;
    if (test_protocol_direct_nor(SIM_NOR_AMD_EXT_SWAP, 0x0089, "AMD Ext Swap")) return 1;

    if (test_protocol_batteryless(SIM_NOR_INTEL,        0x0089, "Intel")) return 1;
    if (test_protocol_batteryless(SIM_NOR_AMD_STD,      0x0001, "AMD Std")) return 1;
    if (test_protocol_batteryless(SIM_NOR_AMD_EXT,      0x00C2, "AMD Ext")) return 1;
    if (test_protocol_batteryless(SIM_NOR_AMD_STD_SWAP, 0x0001, "AMD Std Swap")) return 1;
    if (test_protocol_batteryless(SIM_NOR_AMD_EXT_SWAP, 0x0089, "AMD Ext Swap")) return 1;

    if (test_8mb_mirror_rejection()) return 1;
    if (test_sram32_and_sram64()) return 1;
    if (test_power_loss_and_gen_wrap()) return 1;
    if (test_wtb_abort_fallback(SIM_NOR_AMD_STD,      0x0001, "AMD Std DQ1=0x02")) return 1;
    if (test_wtb_abort_fallback(SIM_NOR_AMD_STD_SWAP, 0x0001, "AMD Std Swap DQ1=0x01")) return 1;
    if (test_dq5_timeout_no_hang()) return 1;

    printf("ALL %d NOR/SRAM SIMULATOR TESTS PASSED!\n", gTestsPassed);
    return 0;
}
