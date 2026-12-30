#include "common.h"
#include "gba/flash_internal.h"
#include "gba/m4a_internal.h"
#include "libunk/irq.h"
#include "track.h"
#include "flashStorage.h"
#include "save.h"
#ifdef MKSC_RING
#include "ringGhostArchive.h"
#include "ringSettings.h"
#endif

extern IrqHandler gIrqTable[];
extern u16 IdentifyFlash(void);
extern u16 SetFlashTimerIntr(u8 timerNum, void (**intrFunc)(void));
extern u32 VerifyFlashSector(u16 sectorNum, u8* src);
extern s32 sub_805C680(GhostHeader* dst, u8 slot);
extern void sub_805D30C(void);
extern bool32 sub_8032BC8(u8 trackId);

static inline Save* save_getPtr(void)
{
    return &gSaveData;
}

static inline GhostSlotBuffer* save_getGhostBufPtr(void)
{
    return gGhostSlotBuffers;
}

static inline IrqHandler* save_getIrqTable(void)
{
    return gIrqTable;
}

static inline bool32 save_copyAndTestNonZero(const u8* src, u8* dst, s32 len)
{
    bool32 nonZero = FALSE;
    s32 i;
    for (i = 0; i < len; i++)
    {
        if ((*dst++ = *src++) != 0)
            nonZero = TRUE;
    }
    return nonZero;
}

static inline void save_copyFixed(const u8* src, u8* dst, s32 len)
{
    s32 i;
    for (i = 0; i < len; i++)
        *dst++ = *src++;
}

static inline u16 save_computeByteSum(const u8* data, s32 len)
{
    u16 sum = 0;
    u16 i;
    for (i = 0; i < len; i++)
        sum += *data++;
    sum ^= FLASH_CHECKSUM_XOR;
    return sum;
}

static inline bool32 save_isExtraChecksumMismatch(const MobileExtraData* extra)
{
    u16 sum = save_computeByteSum(extra->body, SAVE_MOBILE_EXTRA_BODY);
    return (extra->checksum != sum);
}

static inline bool32 save_isGhostHeaderEmpty(const GhostHeader* hdr)
{
    u16 frames = hdr->totalFrames;
    return frames == 0;
}

static inline void save_markGhostSlotErasedInline(u8 slot)
{
    Save* save = save_getPtr();
    save_getGhostBufPtr()->flashHeader.writeCount = 0;
    save->dirtyMask |= 1 << slot;
}

static inline void save_clearPlayerProfileInline(void)
{
    Save* save = save_getPtr();
    u8* name = save->playerName;
    u8* profile = save->mobileProfile;
    s32 i;
    for (i = 0; i < 5; i++)
        *name++ = 0;
    *profile = 0;
    save->mobileProfileFlag = 0;
}

static inline void save_clearMobilePrefectureInline(void)
{
    save_getPtr()->mobilePrefecture = SAVE_PREFECTURE_UNSET;
}

static inline void save_clearTtGhostMetaInline(void)
{
    Save* save = save_getPtr();
    s32 i;
    u32 j;
    for (i = 0; i < 24; i++)
    {
        u8* row = &save->ttGhostMeta[i][0];
        for (j = 0; j < 20; j++)
            *row++ = 0;
    }
}

void save_eraseAllData(void)
{
    u8 savedMobileId[16];
    Save* save = save_getPtr();

    save_getMobileId(savedMobileId);
    flashStorage_formatPreserveWear();
    sub_805D30C();
    save_setMobileId(savedMobileId);

    save_clearPlayerProfileInline();
    save_clearMobilePrefectureInline();
    save_clearTtGhostMetaInline();
    save->bodyChecksum = save_computeByteSum((const u8*)save, (s32)offsetof(Save, dirtyMask));
    save_clearMobileExtra();
}

bool32 save_verifyMobileGhostChecksum(s32 idx)
{
    Save* save = save_getPtr();
    const u8* name = save->mobileGhosts[idx].name;
    const u8* tag = save->mobileGhosts[idx].tag;
    u16 sum = 0;
    s32 i;

    for (i = 0; i < 5; i++)
        sum += *name++;
    for (i = 0; i < 16; i++)
        sum += *tag++;
    {
        bool32 ok = FALSE;
        if (sum == save->mobileGhosts[idx].checksum)
            ok = TRUE;
        return ok;
    }
}

bool32 save_isTrackTimeBeaten(u8 trackId, u8 rankIndex, u16 frames)
{
    TimeTrialRecord* rec;
    bool32 isRetro = sub_8032BC8(trackId);
    Save* save = save_getPtr();

    if (isRetro)
        rec = &save->retroRecords[track_getCup(trackId)][track_getCupIndex(trackId)].topTimes[rankIndex];
    else
        rec = &save->mkscRecords[track_getCup(trackId)][track_getCupIndex(trackId)].topTimes[rankIndex];

    if (rec->frames >= frames)
        return TRUE;
    return FALSE;
}

bool32 save_isBestLapBeaten(u8 trackId, u16 frames)
{
    TimeTrialRecord* rec;
    bool32 isRetro = sub_8032BC8(trackId);
    Save* save = save_getPtr();

    if (isRetro)
        rec = &save->retroRecords[track_getCup(trackId)][track_getCupIndex(trackId)].bestLap;
    else
        rec = &save->mkscRecords[track_getCup(trackId)][track_getCupIndex(trackId)].bestLap;

    if (rec->frames >= frames)
        return TRUE;
    return FALSE;
}

bool32 save_copyBytesCheckNonZero(const u8* src, u8* dst, s32 len)
{
    return save_copyAndTestNonZero(src, dst, len);
}

bool32 save_compareBytes(const u8* a, const u8* b, s32 len)
{
    while (--len != -1)
    {
        if (*a++ != *b++)
            return FALSE;
    }
    return TRUE;
}

void save_setStatusFlag(u8 flag)
{
    gSaveStatusFlag = flag;
}

u8 save_getStatusFlag(void)
{
    return gSaveStatusFlag;
}

Save* save_getSavePointer(void)
{
    return &gSaveData;
}

GhostSlotBuffer* save_getGhostBuffer(u8 ramSlot)
{
    return &gGhostSlotBuffers[ramSlot];
}

void save_detectFlash(void)
{
    gFlashDetected = 0;
    m4aSoundVSyncOff();
    if (IdentifyFlash() == 0 && SetFlashTimerIntr(1, (void*)&save_getIrqTable()[4]) == 0)
        gFlashDetected = 1;
    m4aSoundVSyncOn();
    if (gFlashDetected == 0)
        gFlashDetected = 0;
    {
        FlashStorageState* fs = &gFlashStorage;
        u8 devType = gFlashDetected;
        fs->deviceType = devType;
    }
}

bool32 save_loadMainData(void)
{
    Save* save = save_getPtr();
    bool32 ok;

    ok = flashStorage_readRecord(FLASH_RECORD_MAIN_SAVE | 0, save);
    if (!ok)
        ok = flashStorage_readRecord(FLASH_RECORD_MAIN_SAVE | 1, save);
    if (!ok)
        ok = flashStorage_readFallbackRecord(FLASH_RECORD_MAIN_SAVE | 0, save);
    if (!ok)
        ok = flashStorage_readFallbackRecord(FLASH_RECORD_MAIN_SAVE | 1, save);
    save->dirtyMask = 0;
    return ok;
}

void save_markMainDirty(void)
{
    Save* save = save_getPtr();
    u16 sum = save_computeByteSum((const u8*)save, (s32)offsetof(Save, dirtyMask));
    save->bodyChecksum = sum;
    save->dirtyMask |= SAVE_DIRTY_MAIN;
}

void save_clearGpSuspend(void)
{
    Save* save = save_getPtr();
    save->gpSuspend.active = 0;
    save->dirtyMask |= SAVE_DIRTY_MAIN;
}

bool32 save_isGhostHeaderReadable(u8 slot, GhostHeader* dst)
{
    if (sub_805C680(dst, slot) != 0)
        return FALSE;
    return TRUE;
}

bool32 save_loadGhostToBuffer(u8 slot, void* dst)
{
#ifdef MKSC_RING
    return ringGhost_hookLoadBySlot(slot, (u8*)dst);
#else
    u16 recordId = slot + FLASH_RECORD_USER_GHOST;
    bool32 ok = flashStorage_readRecord(recordId, dst);
    if (!ok)
        ok = flashStorage_readFallbackRecord(recordId, dst);
    return ok;
#endif
}

bool32 save_loadGhostToRamSlot(u8 slot, u32 ramSlot)
{
    GhostSlotBuffer* dst = &gGhostSlotBuffers[ramSlot];
#ifdef MKSC_RING
    return ringGhost_hookLoadBySlot(slot, (u8*)dst);
#else
    u16 recordId = slot + FLASH_RECORD_USER_GHOST;
    bool32 ok = flashStorage_readRecord(recordId, dst);
    if (!ok)
        ok = flashStorage_readFallbackRecord(recordId, dst);
    return ok;
#endif
}

void save_markGhostSlotDirty(u8 slot)
{
#ifdef MKSC_RING
    if (slot >= 0x20 && slot < 0x48)
    {
        slot -= 0x20;
        if (slot >= 20)
            slot -= 20;
        slot >>= 1;
    }
    else if (slot >= RING_GHOST_TRADED_VSLOT_BASE &&
             slot < RING_GHOST_TRADED_VSLOT_BASE + RING_GHOST_MAX_TRADED)
    {
        slot = (u8)(SAVE_GHOST_TRADED_BASE + ((slot - RING_GHOST_TRADED_VSLOT_BASE) >> 2));
    }
#endif
    if (save_getGhostBufPtr()->header.totalFrames != 0)
        save_getPtr()->dirtyMask |= 1 << slot;
}

static inline s8 save_getValidTradedGhostSlotInline(u8 tradedIdx)
{
    GhostHeader hdr;
    s8 slot = tradedIdx + SAVE_GHOST_TRADED_BASE;
    if (sub_805C680(&hdr, (u8)slot) != 0 || save_isGhostHeaderEmpty(&hdr))
        return -1;
    return slot;
}

void save_markTradedGhostDirty(u8 tradedIdx)
{
#ifdef MKSC_RING
    s32 slot = ringGhost_hookGetValidTradedSlot(tradedIdx);
    if (slot >= (s32)RING_GHOST_TRADED_VSLOT_BASE)
        slot = (s32)(SAVE_GHOST_TRADED_BASE + (((u32)slot - RING_GHOST_TRADED_VSLOT_BASE) >> 2));
    if (slot >= 0 && save_getGhostBufPtr()->header.totalFrames != 0)
        save_getPtr()->dirtyMask |= 1 << (u8)slot;
    return;
#else
    u8 slot = save_getValidTradedGhostSlotInline(tradedIdx);
    if (save_getGhostBufPtr()->header.totalFrames != 0)
        save_getPtr()->dirtyMask |= 1 << slot;
#endif
}

s8 save_findTradedGhostForTrack(u8 trackId)
{
#ifdef MKSC_RING
    return (s8)ringGhost_hookFindTradedTrack(trackId);
#else
    s32 slot;
    for (slot = SAVE_GHOST_TRADED_BASE; slot < SAVE_GHOST_TRADED_BASE + SAVE_GHOST_TRADED_COUNT; slot++)
    {
        if (sub_805C680(&gGhostHeaderScratch, (u8)slot) == 0 &&
            gGhostHeaderScratch.totalFrames != 0 &&
            gGhostHeaderScratch.trackId == trackId)
            return (s8)slot;
    }
    return -1;
#endif
}

s32 save_getValidTradedGhostSlot(u8 tradedIdx)
{
#ifdef MKSC_RING
    return ringGhost_hookGetValidTradedSlot(tradedIdx);
#else
    GhostHeader hdr;
    s8 slot = tradedIdx + SAVE_GHOST_TRADED_BASE;
    if (sub_805C680(&hdr, (u8)slot) != 0 || save_isGhostHeaderEmpty(&hdr))
        return -1;
    return slot;
#endif
}

s8 save_findFreeUserGhostSlot(void)
{
    s32 slot;
#ifdef MKSC_RING
    {
        s32 hookSlot = ringGhost_hookFindFreeSlot();
        if (hookSlot >= -1)
            return (s8)hookSlot;
    }
#endif
    for (slot = 0; slot < SAVE_GHOST_USER_COUNT; slot++)
    {
        if (sub_805C680(&gGhostHeaderScratch, (u8)slot) != 0 ||
            gGhostHeaderScratch.totalFrames == 0)
            return (s8)slot;
    }
    return -1;
}

s8 save_findFreeTradedGhostSlot(void)
{
#ifdef MKSC_RING
    return (s8)ringGhost_hookFindFreeTradedSlot();
#else
    s32 slot;
    for (slot = SAVE_GHOST_TRADED_BASE; slot < SAVE_GHOST_TRADED_BASE + SAVE_GHOST_TRADED_COUNT; slot++)
    {
        if (sub_805C680(&gGhostHeaderScratch, (u8)slot) != 0 ||
            gGhostHeaderScratch.totalFrames == 0)
            return (s8)slot;
    }
    return -1;
#endif
}

s8 save_getStaffGhostSlot(void)
{
    return SAVE_GHOST_STAFF_SLOT;
}

void save_markGhostSlotErased(u8 slot)
{
#ifdef MKSC_RING
    if (slot >= RING_GHOST_TRADED_VSLOT_BASE &&
        slot < RING_GHOST_TRADED_VSLOT_BASE + RING_GHOST_MAX_TRADED)
    {
        ringGhost_setEraseSlot(slot);
        slot = (u8)(SAVE_GHOST_TRADED_BASE + ((slot - RING_GHOST_TRADED_VSLOT_BASE) >> 2));
    }
#endif
    save_markGhostSlotErasedInline(slot);
}

void save_clearMobileFlagAE8(void)
{
    save_getPtr()->mobileFlagAE8 = 0;
}

void save_clearPlayerProfile(void)
{
    Save* save = save_getPtr();
    u8* name = save->playerName;
    u8* profile = save->mobileProfile;
    s32 i;
    for (i = 0; i < 5; i++)
        *name++ = 0;
    *profile = 0;
    save->mobileProfileFlag = 0;
}

void save_clearMobileId(void)
{
    u8* id = save_getPtr()->mobileId;
    s32 i;
    for (i = 0; i < 16; i++)
        *id++ = 0;
}

void save_scrambleMobileId(void)
{
    u8* id = save_getPtr()->mobileId;
    s32 i;
    for (i = 0; i < 16; i++)
        *id++ += i;
}

void save_clearMobilePrefecture(void)
{
    save_getPtr()->mobilePrefecture = SAVE_PREFECTURE_UNSET;
}

void save_clearTtGhostMeta(void)
{
    Save* save = save_getPtr();
    s32 i;
    u32 j;
    for (i = 0; i < 24; i++)
    {
        u8* row = &save->ttGhostMeta[i][0];
        for (j = 0; j < 20; j++)
            *row++ = 0;
    }
}

void save_markAllGhostsErased(void)
{
    s32 slot;
    for (slot = 0; slot < SAVE_GHOST_TOTAL_SLOTS; slot++)
        save_markGhostSlotErasedInline((u8)slot);
}

void save_setCupLocked(u8 cup, u8 cc, bool32 locked)
{
    Save* save = save_getPtr();
    u16 mask = (u16)(1 << (u8)(cup * 3 + cc));
    if (locked)
        save->cupLockedMask |= mask;
    else
        save->cupLockedMask &= ~mask;
}

u32 save_isCupLocked(u8 cup, u8 cc)
{
    Save* save;
    u16 mask;
#ifdef MKSC_RING
    if (ringSettings_unlockAll())
        return 0;
#endif
    save = save_getPtr();
    mask = (u16)(1 << (u8)(cup * 3 + cc));
    return save->cupLockedMask & mask;
}

bool32 save_isSpecialCupLocked(u8 cc)
{
    Save* save;
    s32 cup;
#ifdef MKSC_RING
    if (ringSettings_unlockAll())
        return FALSE;
#endif
    save = save_getPtr();
    for (cup = 0; cup < 4; cup++)
    {
        if (save->cupTrophies1P[cup][cc] != 0)
            return TRUE;
    }
    return FALSE;
}

s8 save_getGhostCharacter(u8 slot)
{
    GhostHeader hdr;
    if (sub_805C680(&hdr, slot) != 0)
        return -1;
    return (s8)hdr.characterAndFlags;
}

s16 save_getGhostTime(u8 slot)
{
    GhostHeader hdr;
    if (sub_805C680(&hdr, slot) != 0)
        return -1;
    return (s16)hdr.totalFrames;
}

bool32 save_getGhostPlayerName(u8 slot, u8* dst)
{
    GhostHeader hdr;
    bool32 ok = FALSE;
    if (sub_805C680(&hdr, slot) == 0)
    {
        u8* src = hdr.playerName;
        s32 i;
        for (i = 0; i < 5; i++)
            *dst++ = *src++;
        ok = TRUE;
    }
    return ok;
}

s8 save_getGhostTrack(u8 slot)
{
    GhostHeader hdr;
    if (sub_805C680(&hdr, slot) != 0)
        return -1;
    return (s8)hdr.trackId;
}

bool32 save_getMobileId(u8* dst)
{
    const u8* src = save_getPtr()->mobileId;
    bool32 nonZero = FALSE;
    s32 i;
    for (i = 0; i < 16; i++)
    {
        if ((*dst++ = *src++) != 0)
            nonZero = TRUE;
    }
    return nonZero;
}

void save_setMobileId(const u8* src)
{
    u8* dst = save_getPtr()->mobileId;
    s32 i;
    for (i = 0; i < 16; i++)
        *dst++ = *src++;
}

bool32 save_getPlayerName(u8* dst)
{
    const u8* src = save_getPtr()->playerName;
    bool32 nonZero = FALSE;
    s32 i;
    for (i = 0; i < 5; i++)
    {
        if ((*dst++ = *src++) != 0)
            nonZero = TRUE;
    }
    return nonZero;
}

void save_setPlayerName(const u8* src)
{
    u8* dst = save_getPtr()->playerName;
    s32 i;
    for (i = 0; i < 5; i++)
        *dst++ = *src++;
}

bool32 save_getMobileProfile(u8* dst)
{
    const u8* src = save_getPtr()->mobileProfile;
    s32 i;
    if (*src == 0)
        return FALSE;
    for (i = 0; i < 17; i++)
        *dst++ = *src++;
    return TRUE;
}

void save_setMobileProfile(const u8* src)
{
    u8* dst = save_getPtr()->mobileProfile;
    s32 i;
    for (i = 0; i < 17; i++)
        *dst++ = *src++;
}

bool32 save_getMobileUserId(u8* dst)
{
    const u8* src = save_getPtr()->mobileUserId;
    bool32 nonZero = FALSE;
    s32 i;
    for (i = 0; i < 5; i++)
    {
        if ((*dst++ = *src++) != 0)
            nonZero = TRUE;
    }
    return nonZero;
}

void save_setMobileUserId(const u8* src)
{
    u8* dst = save_getPtr()->mobileUserId;
    s32 i;
    for (i = 0; i < 5; i++)
        *dst++ = *src++;
}

bool32 save_getMobileEmail(u8* dst)
{
    return save_copyAndTestNonZero(save_getPtr()->mobileEmail, dst, 128);
}

void save_setMobileEmail(const u8* src)
{
    save_copyFixed(src, save_getPtr()->mobileEmail, 128);
}

bool32 save_getMobilePassword(u8* dst)
{
    return save_copyAndTestNonZero(save_getPtr()->mobilePassword, dst, 8);
}

void save_setMobilePassword(const u8* src)
{
    save_copyFixed(src, save_getPtr()->mobilePassword, 8);
}

bool32 save_getMobilePrefecture(u8* dst)
{
    u8* p = &save_getPtr()->mobilePrefecture;
    *dst = *p;
    return (*p <= 0x2E);
}

void save_setMobilePrefecture(const u8* src)
{
    u8* p = &save_getPtr()->mobilePrefecture;
    *p = *src;
}

bool32 save_getMobileServer(u8* dst)
{
    return save_copyAndTestNonZero(save_getPtr()->mobileServer, dst, 12);
}

void save_setMobileServer(const u8* src)
{
    save_copyFixed(src, save_getPtr()->mobileServer, 12);
}

bool32 save_getMobilePhone(u8* dst)
{
    return save_copyAndTestNonZero(save_getPtr()->mobilePhone, dst, 16);
}

void save_setMobilePhone(const u8* src)
{
    save_copyFixed(src, save_getPtr()->mobilePhone, 16);
}

bool32 save_getMobileGhostName(u8* dst, s32 idx)
{
    Save* save = save_getPtr();
    const u8* src = save->mobileGhosts[idx].name;
    return save_copyAndTestNonZero(src, dst, 5);
}

void save_setMobileGhostName(const u8* src, s32 idx)
{
    Save* save = save_getPtr();
    u8* dst = save->mobileGhosts[idx].name;
    save_copyFixed(src, dst, 5);
}

bool32 save_getMobileGhostTag(u8* dst, s32 idx)
{
    return save_copyAndTestNonZero(save_getPtr()->mobileGhosts[idx].tag, dst, 16);
}

void save_setMobileGhostTag(const u8* src, s32 idx)
{
    save_copyFixed(src, save_getPtr()->mobileGhosts[idx].tag, 16);
}

void save_readMainSectorRaw(Save* dst, u8 sector)
{
    u16 commitBit = dst->dirtyMask & SAVE_DIRTY_COMMIT;
    if (gFlashDetected == 1)
        ReadFlash(sector, 0, dst, sizeof(Save));
    dst->version = FLASH_MAIN_SAVE_VERSION;
    if (commitBit != 0)
        dst->dirtyMask |= SAVE_DIRTY_COMMIT;
    else
        dst->dirtyMask &= ~SAVE_DIRTY_COMMIT;
}

void save_readGhostSectorRaw(void* dst, u8 sector)
{
    if (gFlashDetected == 1)
        ReadFlash(sector, 0, dst, FLASH_SECTOR_SIZE);
}

void save_readMobileExtraRaw(void* dst, u8 sector)
{
    if (gFlashDetected == 1)
        ReadFlash(sector, 0, dst, SAVE_MOBILE_EXTRA_SIZE);
}

bool32 save_writeSectorRaw(void* data, u8 sector)
{
    if (gFlashDetected == 1)
    {
        ProgramFlashSector(sector, data);
        if (VerifyFlashSector(sector, data) == 0)
            return TRUE;
    }
    return FALSE;
}

bool32 save_writeSectorRawAlt(void* data, u8 sector)
{
    if (gFlashDetected == 1)
    {
        ProgramFlashSector(sector, data);
        if (VerifyFlashSector(sector, data) == 0)
            return TRUE;
    }
    return FALSE;
}

bool32 save_isGhostSlotEmpty(u8 slot)
{
    GhostHeader hdr;
    if (sub_805C680(&hdr, slot) == 0 && hdr.totalFrames != 0)
        return FALSE;
    return TRUE;
}

void save_clearMainPreserveId(void)
{
    u8 savedMobileId[16];
    u16 zero;
    FlashRecordHeader savedHeader;
    Save* save = save_getPtr();

    save_getMobileId(savedMobileId);
    CpuCopy16(save, &savedHeader, sizeof(FlashRecordHeader));
    CpuFill16(0, save, sizeof(Save));
    CpuCopy16(&savedHeader, save, sizeof(FlashRecordHeader));
    save_setMobileId(savedMobileId);
}

void save_clearMobileCredentials(void)
{
    Save* save = save_getPtr();
    u8* email = save->mobileEmail;
    u8* pass = save->mobilePassword;
    u8* phone = save->mobilePhone;
    u8* server = save->mobileServer;

    CpuFill16(0, email, sizeof(save->mobileEmail));
    CpuFill16(0, pass, sizeof(save->mobilePassword));
    CpuFill16(0, phone, sizeof(save->mobilePhone));
    CpuFill16(0, server, sizeof(save->mobileServer));
}

void save_updateMobileGhostChecksum(s32 idx)
{
    Save* save = save_getPtr();
    const u8* name = save->mobileGhosts[idx].name;
    const u8* tag = save->mobileGhosts[idx].tag;
    u16 sum = 0;
    s32 i;

    for (i = 0; i < 5; i++)
        sum += *name++;
    for (i = 0; i < 16; i++)
        sum += *tag++;
    save->mobileGhosts[idx].checksum = sum;
}

u16 save_computeMobileGhostChecksum(const Save* save, s32 idx)
{
    const u8* name = save->mobileGhosts[idx].name;
    const u8* tag = save->mobileGhosts[idx].tag;
    u16 sum = 0;
    s32 i;

    for (i = 0; i < 5; i++)
        sum += *name++;
    for (i = 0; i < 16; i++)
        sum += *tag++;
    return sum;
}

bool32 save_loadMobileExtra(void)
{
    MobileExtraData* extra = &gMobileExtraData;
    save_readMobileExtraRaw(extra, SAVE_MOBILE_EXTRA_SECTOR);
    if (save_isExtraChecksumMismatch(extra))
        return FALSE;
    return TRUE;
}

void save_clearMobileExtra(void)
{
    u8* ptr = (u8*)&gMobileExtraData;
    u32 i;
    for (i = 0; i < sizeof(MobileExtraData); i++)
        *ptr++ = 0;
}

void save_readMobileExtraName(const u8* record, u8* dst)
{
    save_copyFixed(record + 6, dst, 5);
}

void save_writeMobileExtraName(u8* record, const u8* src)
{
    save_copyFixed(src, record + 6, 5);
}

void save_readMobileExtraTag(const u8* record, u8* dst)
{
    save_copyFixed(record + 0xF, dst, 16);
}

void save_writeMobileExtraTag(u8* record, const u8* src)
{
    save_copyFixed(src, record + 0xF, 16);
}

bool32 save_isMobileExtraCorrupt(void)
{
    MobileExtraData* extra = &gMobileExtraData;
    u16 sum;
    save_readMobileExtraRaw(extra, SAVE_MOBILE_EXTRA_SECTOR);
    sum = save_computeByteSum(extra->body, SAVE_MOBILE_EXTRA_BODY);
    if (extra->checksum == sum)
        return FALSE;
    return TRUE;
}

void save_flushMobileExtra(void)
{
    MobileExtraData* extra = &gMobileExtraData;
    extra->checksum = save_computeByteSum(extra->body, SAVE_MOBILE_EXTRA_BODY);
    save_writeSectorRaw(extra, SAVE_MOBILE_EXTRA_SECTOR);
}
