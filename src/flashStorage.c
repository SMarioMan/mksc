#include "common.h"
#include "gba/flash_internal.h"
#include "gba/m4a_internal.h"
#include "libunk/irq.h"
#include "main.h"
#include "flashStorage.h"

#define FLASH_DEVKIT_SRAM_BASE 0x08600000
#define FLASH_DEVKIT_CTRL_REG  (*(vu16*)0x09FE2FFE)

#define DMA_STOP_AND_WAIT(dmaNum)                         \
{                                                         \
    DmaStop(dmaNum);                                      \
    {                                                     \
        vu32* dmaRegs = (vu32*)REG_ADDR_DMA##dmaNum;      \
        while (dmaRegs[2] & (DMA_ENABLE << 16))           \
            ;                                             \
    }                                                     \
}

extern u32 VerifyFlashSector(u16 sectorNum, u8* src);
extern void save_detectFlash(void);

static inline void flashStorage_stopAllDma(void)
{
    DMA_STOP_AND_WAIT(0);
    DMA_STOP_AND_WAIT(1);
    DMA_STOP_AND_WAIT(2);
    DMA_STOP_AND_WAIT(3);
}

#define FLASH_CLEAR_SECTOR_TABLE(table, count)            \
do                                                        \
{                                                         \
    s32 i;                                                \
    for (i = 0; i < (count); i++)                         \
    {                                                     \
        s8* ptr = (table);                                \
        s32 empty = -1;                                   \
        ptr[(u8)i] = empty;                               \
    }                                                     \
} while (0)

#ifndef MKSC_RING
static inline void flashStorage_readDevkitSram(u16* out, u8 sector, u16 offset, u32 size)
{
    u32 sectorOff = sector << 12;
    u32 base = offset + FLASH_DEVKIT_SRAM_BASE;
    vu16* src = (vu16*)(sectorOff + base);
    u32 i;

    for (i = 0; i < (size >> 1); i++)
        *out++ = *src++;
}
#endif

static inline void flashStorage_readSectorInline(void* dst, u8 sector, u16 offset, u16 size)
{
    switch (gFlashStorage.deviceType)
    {
        case FLASH_DEVICE_FLASH:
            ReadFlash(sector, offset, dst, size);
            break;

#ifndef MKSC_RING
        case FLASH_DEVICE_DEVKIT_SRAM:
            flashStorage_readDevkitSram((u16*)dst, sector, offset, size);
            break;
#endif
    }
}

static inline u16 flashStorage_computeChecksumInline(const u16* data, u16 size)
{
    u16 byteLen = size - 2;
    const u16* ptr = data + 1;
    u16 sum = 0;
    u32 i;

    for (i = 0; i < (u32)(byteLen >> 1); i++)
        sum += *ptr++;

    sum ^= FLASH_CHECKSUM_XOR;
    return sum;
}

static inline bool32 flashStorage_verifyChecksumInline(const u16* data, u16 size)
{
    u16 stored = data[0];
    u16 computed = flashStorage_computeChecksumInline(data, size);

    if (stored == computed)
        return TRUE;
    return FALSE;
}

static inline void flashStorage_markSectorCommitted(FlashStorageState* state, s8 oldSector, u8 newSector)
{
    if (oldSector >= 0)
        state->freeSectorMask |= (1 << (u8)oldSector);
    state->freeSectorMask &= ~(1 << newSector);
    state->blankSectorMask &= ~(1 << newSector);
}

#define FLASH_STORE_SECTOR_SLOT(table, recordId, sector)    \
{                                                           \
    s32 s = (sector);                                       \
    (table)[(u8)((recordId) & FLASH_RECORD_SLOT_MASK)] = s; \
}

bool32 flashStorage_writeSector(u16* data, u8 sector)
{
    u16 savedIe;
    bool32 success;
    u8 retries = 2;

    m4aSoundVSyncOff();
    savedIe = REG_IE;
    irq_updateMask(IRQ_UPDATE_MODE_SET, IRQ_MASK_IME);
    flashStorage_stopAllDma();

    do
    {
        switch (gFlashStorage.deviceType)
        {
            case FLASH_DEVICE_FLASH:
            {
                u32 err;
                ProgramFlashSector(sector, (u8*)data);
                err = VerifyFlashSector(sector, (u8*)data);
                success = TRUE;
                if (err == 0)
                    break;
                success = FALSE;
                continue;
            }

#ifndef MKSC_RING
            case FLASH_DEVICE_DEVKIT_SRAM:
            {
                u16* src = data;
                vu16* dst = (vu16*)((sector << 12) + FLASH_DEVKIT_SRAM_BASE);
                s32 i, j;

                REG_WAITCNT = 0x0400;
                FLASH_DEVKIT_CTRL_REG = 0x20;
                for (i = 0; i < FLASH_SECTOR_SIZE / 2; i++)
                    *dst++ = *src++;
                FLASH_DEVKIT_CTRL_REG = 0;
                REG_WAITCNT = 0x4494;

                src = data;
                dst = (vu16*)((sector << 12) + FLASH_DEVKIT_SRAM_BASE);
                for (j = 0; j < FLASH_SECTOR_SIZE / 2; j++)
                {
                    if (*dst++ != *src++)
                        goto sram_fail;
                }
                success = TRUE;
                break;

            sram_fail:
                success = FALSE;
                continue;
            }
#endif

            default:
                success = FALSE;
                continue;
        }
        break;
    } while (--retries != 0xFF);

    main_waitVBlankFlag();
    irq_updateMask(IRQ_UPDATE_MODE_OR, savedIe);
    m4aSoundVSyncOn();
    return success;
}

u16 flashStorage_findMaxGeneration(u16 recordId)
{
    u16 maxGen = 0;
    s32 sector;

    for (sector = 0; sector < FLASH_SECTOR_COUNT; sector++)
    {
        flashStorage_readSectorInline(gFlashSectorBuf, (u8)sector, 0, FLASH_SECTOR_SIZE);
        if (flashStorage_verifyChecksumInline((const u16*)gFlashSectorBuf, FLASH_SECTOR_SIZE))
        {
            u16 gen = ((FlashRecordHeader*)gFlashSectorBuf)->generation;
            if (((FlashRecordHeader*)gFlashSectorBuf)->recordId == recordId && gen > maxGen)
                maxGen = gen;
        }
    }

    return maxGen;
}

u16 flashStorage_computeChecksum(const u16* data, u16 size)
{
    return flashStorage_computeChecksumInline(data, size);
}

bool32 flashStorage_verifyChecksum(const u16* data, u16 size)
{
    u16 stored = data[0];
    u16 computed = flashStorage_computeChecksumInline(data, size);

    if (stored == computed)
        return TRUE;
    return FALSE;
}

void flashStorage_readSector(void* dst, u8 sector, u16 offset, u16 size)
{
    flashStorage_readSectorInline(dst, sector, offset, size);
}

void flashStorage_resetState(void)
{
    FlashStorageState* state = &gFlashStorage;
    u16 allMask;

    FLASH_CLEAR_SECTOR_TABLE(state->mainSaveSectors, 2);
    FLASH_CLEAR_SECTOR_TABLE(state->userGhostSectors, 10);
    FLASH_CLEAR_SECTOR_TABLE(state->tradedGhostSectors, 2);
    FLASH_CLEAR_SECTOR_TABLE(state->staffGhostSectors, 1);
    FLASH_CLEAR_SECTOR_TABLE(state->extraSectors, 1);

    allMask = 0xFFFF;
    state->freeSectorMask = allMask;
    state->freeSectorCount = FLASH_SECTOR_COUNT;
    state->blankSectorMask = allMask;
    state->blankSectorCount = FLASH_SECTOR_COUNT;
    state->badSectorMask = 0;
    state->badSectorCount = 0;
}

bool32 flashStorage_writeRecord(u16 recordId, void* data)
{
    FlashStorageState* state = &gFlashStorage;
    s8 oldSector;
    u16 size = flashStorage_getRecordSize(state, recordId);
    u8 retries = 2;
    s8 sector;
    bool32 ok;

    ((FlashRecordHeader*)data)->recordId = recordId;
    ((FlashRecordHeader*)data)->generation++;
    oldSector = flashStorage_getRecordSector(state, recordId);

    do
    {
        sector = flashStorage_allocSector(state);
        ((FlashRecordHeader*)data)->writeCount = state->minWearCount + 1;
        ((FlashRecordHeader*)data)->checksum = flashStorage_computeChecksum((const u16*)data, size);
        ok = flashStorage_writeSector((u16*)data, (u8)sector);
        if (ok)
        {
            flashStorage_markSectorCommitted(state, oldSector, (u8)sector);
            switch (recordId & FLASH_RECORD_CLASS_MASK)
            {
                case FLASH_RECORD_MAIN_SAVE:
                    FLASH_STORE_SECTOR_SLOT(state->mainSaveSectors, recordId, sector);
                    break;
                case FLASH_RECORD_USER_GHOST:
                    FLASH_STORE_SECTOR_SLOT(state->userGhostSectors, recordId, sector);
                    break;
                case FLASH_RECORD_TRADED_GHOST:
                    FLASH_STORE_SECTOR_SLOT(state->tradedGhostSectors, recordId, sector);
                    break;
                case FLASH_RECORD_STAFF_GHOST:
                    FLASH_STORE_SECTOR_SLOT(state->staffGhostSectors, recordId, sector);
                    break;
                case FLASH_RECORD_EXTRA:
                    FLASH_STORE_SECTOR_SLOT(state->extraSectors, recordId, sector);
                    break;
            }
            break;
        }
        state->blankSectorMask &= ~(1 << (u8)sector);
        state->badSectorMask |= (1 << (u8)sector);
        state->badSectorCount++;
    } while (--retries != 0xFF);

    return ok;
}

s8 flashStorage_getRecordSector(const FlashStorageState* state, u16 recordId)
{
    u8 sector;

    switch (recordId & FLASH_RECORD_CLASS_MASK)
    {
        case FLASH_RECORD_MAIN_SAVE:
            recordId &= FLASH_RECORD_SLOT_MASK;
            sector = state->mainSaveSectors[recordId];
            break;
        case FLASH_RECORD_USER_GHOST:
            recordId &= FLASH_RECORD_SLOT_MASK;
            sector = state->userGhostSectors[recordId];
            break;
        case FLASH_RECORD_TRADED_GHOST:
            recordId &= FLASH_RECORD_SLOT_MASK;
            sector = state->tradedGhostSectors[recordId];
            break;
        case FLASH_RECORD_STAFF_GHOST:
            recordId &= FLASH_RECORD_SLOT_MASK;
            sector = state->staffGhostSectors[recordId];
            break;
        case FLASH_RECORD_EXTRA:
            recordId &= FLASH_RECORD_SLOT_MASK;
            sector = state->extraSectors[recordId];
            break;
        default:
            sector = 0xFF;
            break;
    }

    return (s8)sector;
}

void flashStorage_setRecordSector(FlashStorageState* state, u16 recordId, s8 sector)
{
    switch (recordId & FLASH_RECORD_CLASS_MASK)
    {
        case FLASH_RECORD_MAIN_SAVE:
            recordId &= FLASH_RECORD_SLOT_MASK;
            state->mainSaveSectors[recordId] = sector;
            break;
        case FLASH_RECORD_USER_GHOST:
            recordId &= FLASH_RECORD_SLOT_MASK;
            state->userGhostSectors[recordId] = sector;
            break;
        case FLASH_RECORD_TRADED_GHOST:
            recordId &= FLASH_RECORD_SLOT_MASK;
            state->tradedGhostSectors[recordId] = sector;
            break;
        case FLASH_RECORD_STAFF_GHOST:
            recordId &= FLASH_RECORD_SLOT_MASK;
            state->staffGhostSectors[recordId] = sector;
            break;
        case FLASH_RECORD_EXTRA:
            recordId &= FLASH_RECORD_SLOT_MASK;
            state->extraSectors[recordId] = sector;
            break;
    }
}

void flashStorage_registerSector(FlashStorageState* state, u16* data, u16 recordId, u8 sector)
{
    bool32 takeSlot = FALSE;
    bool32 valid;
    s8 prevSector;
    s8 retiredSector;

    switch (recordId & FLASH_RECORD_CLASS_MASK)
    {
        case FLASH_RECORD_MAIN_SAVE:
            data[4] = FLASH_MAIN_SAVE_VERSION;
            break;
        case FLASH_RECORD_USER_GHOST:
        case FLASH_RECORD_TRADED_GHOST:
        case FLASH_RECORD_STAFF_GHOST:
            data[9] = FLASH_GHOST_VERSION;
            break;
        case FLASH_RECORD_EXTRA:
            break;
    }

    switch (recordId & FLASH_RECORD_CLASS_MASK)
    {
        case FLASH_RECORD_MAIN_SAVE:
        case FLASH_RECORD_USER_GHOST:
        case FLASH_RECORD_TRADED_GHOST:
        case FLASH_RECORD_STAFF_GHOST:
        {
            u16 size;
            switch (recordId & FLASH_RECORD_CLASS_MASK)
            {
                case FLASH_RECORD_MAIN_SAVE:
                    size = FLASH_SAVE_RECORD_SIZE;
                    break;
                case FLASH_RECORD_USER_GHOST:
                case FLASH_RECORD_TRADED_GHOST:
                case FLASH_RECORD_STAFF_GHOST:
                    size = FLASH_SECTOR_SIZE;
                    break;
                case FLASH_RECORD_EXTRA:
                default:
                    size = 0;
                    break;
            }
            valid = flashStorage_verifyChecksum(data, size);
            break;
        }
        case FLASH_RECORD_EXTRA:
        default:
            valid = FALSE;
            break;
    }

    if (valid)
    {
        prevSector = -1;
        if (recordId != 0)
        {
            prevSector = flashStorage_getRecordSector(state, recordId);
            if (prevSector == -1)
            {
                takeSlot = TRUE;
            }
            else if (flashStorage_isSectorOlderThanScratch((u8)prevSector))
            {
                takeSlot = TRUE;
            }

            if (takeSlot)
            {
                flashStorage_setRecordSector(state, recordId, (s8)sector);
                state->freeSectorCount--;
                state->freeSectorMask &= ~(1 << sector);
                state->blankSectorCount--;
                state->blankSectorMask &= ~(1 << sector);
                if (prevSector >= 0)
                {
                    state->freeSectorCount++;
                    state->freeSectorMask |= (1 << (u8)prevSector);
                }
            }
        }
        if (takeSlot)
            retiredSector = prevSector;
        else
            retiredSector = (s8)sector;
    }
    else
    {
        retiredSector = -1;
    }

    if (retiredSector != -1)
    {
        state->blankSectorCount--;
        state->blankSectorMask &= ~(1 << (u8)retiredSector);
    }
}

s8 flashStorage_allocSector(FlashStorageState* state)
{
    u16 mask;
    s8 chosen = -1;
    s32 i;

    state->minWearCount = 0;
    if (state->blankSectorMask != 0)
    {
        for (i = 0; i < FLASH_SECTOR_COUNT; i++)
        {
            u8 bit = i;
            mask = state->blankSectorMask;
            if (mask & (u16)(1 << bit))
                chosen = (s8)bit;
        }
    }

    if (chosen == -1)
    {
        if (state->freeSectorMask != 0)
        {
            for (i = 0; i < FLASH_SECTOR_COUNT; i++)
                chosen = flashStorage_findLowestWearSector(state);
        }

        if (chosen == -1 && state->badSectorMask != 0)
        {
            for (i = 0; i < FLASH_SECTOR_COUNT; i++)
            {
                u8 bit = i;
                mask = state->badSectorMask;
                if (mask & (u16)(1 << bit))
                    chosen = (s8)bit;
            }
        }
    }

    return chosen;
}

void flashStorage_init(void)
{
    FlashStorageState* state = &gFlashStorage;

    save_detectFlash();
    flashStorage_resetState();
    flashStorage_scanAllSectors(state);
}

bool32 flashStorage_readRecord(u16 recordId, void* dst)
{
    FlashStorageState* state = &gFlashStorage;
    s8 sector = flashStorage_getRecordSector(state, recordId);
    bool32 valid = (sector >= 0);

    if (valid)
    {
        u16 size = flashStorage_getRecordSize(state, recordId);
        flashStorage_readSector(dst, (u8)sector, 0, size);
        valid = flashStorage_verifyChecksum((const u16*)dst, size);
        if (!valid)
        {
            flashStorage_setRecordSector(state, recordId, -1);
            state->blankSectorMask |= (1 << (u8)sector);
            state->blankSectorCount++;
        }
    }

    return valid;
}

bool32 flashStorage_readFallbackRecord(u16 recordId, void* dst)
{
    FlashStorageState* state = &gFlashStorage;
    s8 sector = flashStorage_findBackupSector(state, recordId);
    bool32 ok;

    if (sector > -1)
    {
        u16 size = flashStorage_getRecordSize(state, recordId);
        flashStorage_readSector(dst, (u8)sector, 0, size);
        ok = FALSE;
        if (flashStorage_verifyChecksum((const u16*)dst, size))
            ok = TRUE;
    }
    else
    {
        ok = FALSE;
    }

    return ok;
}

void flashStorage_scanAllSectors(FlashStorageState* state)
{
    s32 sector = 0;
    u16* buf = (u16*)gFlashSectorBuf;

    for (; sector < FLASH_SECTOR_COUNT; sector++)
    {
        u16 recordId;
        u16 size;

        main_frameProc();
        flashStorage_readSector(buf, (u8)sector, 0, FLASH_SECTOR_SIZE);
        recordId = ((FlashRecordHeader*)buf)->recordId;
        size = flashStorage_getRecordSize(state, recordId);
        flashStorage_stampRecordVersion(buf, recordId);
        if (!flashStorage_verifyChecksum(buf, size))
            recordId = 0;
        flashStorage_registerSector(state, buf, recordId, (u8)sector);
    }
}

u16 flashStorage_getRecordSize(const FlashStorageState* state, u16 recordId)
{
    switch (recordId & FLASH_RECORD_CLASS_MASK)
    {
        case FLASH_RECORD_MAIN_SAVE:
            return FLASH_SAVE_RECORD_SIZE;
        case FLASH_RECORD_USER_GHOST:
        case FLASH_RECORD_TRADED_GHOST:
        case FLASH_RECORD_STAFF_GHOST:
            return FLASH_SECTOR_SIZE;
        case FLASH_RECORD_EXTRA:
        default:
            return 0;
    }
}

s8 flashStorage_findBackupSector(FlashStorageState* state, u16 recordId)
{
    FlashRecordHeader hdr;
    u16 bestGen = 0;
    s8 bestSector = -1;
    s32 i;

    for (i = 0; i < FLASH_SECTOR_COUNT; i++)
    {
        u8 sector = i;
        u16 mask = state->freeSectorMask;
        if (mask & (u16)(1 << sector))
        {
            u16 gen;
            flashStorage_readSector(&hdr, sector, 0, sizeof(FlashRecordHeader));
            if (hdr.recordId == recordId)
            {
                gen = hdr.generation;
                if (gen > bestGen)
                {
                    bestGen = gen;
                    bestSector = (s8)sector;
                    state->latestGeneration = bestGen;
                    state->minWearCount = hdr.writeCount;
                }
            }
        }
    }

    return bestSector;
}

void flashStorage_formatPreserveWear(void)
{
    s32 i = 0;
    u16* buf = (u16*)gFlashSectorBuf;

    for (; i < FLASH_SECTOR_COUNT; i++)
    {
        u16 writeCount = 0;
        u32 fillVal;

        flashStorage_readSector(buf, (u8)i, 0, FLASH_SECTOR_SIZE);
        if (flashStorage_verifyChecksum(buf, FLASH_SECTOR_SIZE))
            writeCount = ((FlashRecordHeader*)buf)->writeCount;

        fillVal = 0xFFFF;
        CpuFastSet(&fillVal, buf, CPU_FAST_SET_SRC_FIXED | (FLASH_SECTOR_SIZE / 4));
        ((FlashRecordHeader*)buf)->writeCount = writeCount;
        flashStorage_writeSector(buf, (u8)i);
    }

    flashStorage_resetState();
}

void flashStorage_zeroAllSectors(void)
{
    u32 fillVal = 0;
    s32 i;

    CpuFastSet(&fillVal, gFlashSectorBuf, CPU_FAST_SET_SRC_FIXED | (FLASH_SECTOR_SIZE / 4));
    for (i = 0; i < FLASH_SECTOR_COUNT; i++)
        flashStorage_writeSector((u16*)gFlashSectorBuf, (u8)i);
}

void flashStorage_stampRecordVersion(u16* data, u16 recordId)
{
    switch (recordId & FLASH_RECORD_CLASS_MASK)
    {
        case FLASH_RECORD_MAIN_SAVE:
            data[4] = FLASH_MAIN_SAVE_VERSION;
            break;
        case FLASH_RECORD_USER_GHOST:
        case FLASH_RECORD_TRADED_GHOST:
        case FLASH_RECORD_STAFF_GHOST:
            data[9] = FLASH_GHOST_VERSION;
            break;
        case FLASH_RECORD_EXTRA:
            break;
    }
}

bool32 flashStorage_isSectorOlderThanScratch(u8 sector)
{
    FlashRecordHeader hdr;
    FlashRecordHeader* scratch;
    bool32 older;

    flashStorage_readSector(&hdr, sector, 0, sizeof(FlashRecordHeader));
    scratch = (FlashRecordHeader*)gFlashSectorBuf;
    older = FALSE;
    if (hdr.generation < scratch->generation)
        older = TRUE;
    return older;
}

s8 flashStorage_findLowestWearSector(FlashStorageState* state)
{
    FlashRecordHeader hdr;
    u16 minWear = 0xFFFF;
    s8 bestSector = -1;
    s32 i;

    for (i = 0; i < FLASH_SECTOR_COUNT; i++)
    {
        u8 sector = i;
        u16 mask = state->freeSectorMask;
        if (mask & (u16)(1 << sector))
        {
            u16 wear;
            flashStorage_readSector(&hdr, sector, 0, sizeof(FlashRecordHeader));
            wear = hdr.writeCount;
            if (wear < minWear)
            {
                minWear = wear;
                bestSector = (s8)sector;
                state->minWearCount = minWear;
            }
        }
    }

    return bestSector;
}
