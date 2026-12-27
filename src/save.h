#pragma once
#include "common.h"
#include "flashStorage.h"

#define SAVE_DIRTY_MAIN          0x4000
#define SAVE_DIRTY_COMMIT        0x8000
#define SAVE_GHOST_USER_COUNT    10
#define SAVE_GHOST_TRADED_BASE   10
#define SAVE_GHOST_TRADED_COUNT  2
#define SAVE_GHOST_STAFF_SLOT    12
#define SAVE_GHOST_TOTAL_SLOTS   13
#define SAVE_PREFECTURE_UNSET    0x2F
#define SAVE_MOBILE_EXTRA_SIZE   0xB408
#define SAVE_MOBILE_EXTRA_BODY   0xB404
#define SAVE_MOBILE_EXTRA_SECTOR 14

typedef struct
{
    u8 characterAndFlags;
    u8 pad1;
    u16 frames;
} TimeTrialRecord;

typedef struct
{
    TimeTrialRecord topTimes[5];
    TimeTrialRecord bestLap;
    u8 pad18[8];
} TrackTimeRecords;

typedef struct
{
    u16 totalTime;
    u8 place;
    u8 coins;
} GpSuspendRaceLog;

typedef struct
{
    u8 active;
    u8 engineClass;
    u8 cup;
    u8 raceIndex;
    u8 driverChars[8];
    u8 driverPoints[8];
    u8 driverPlaces[8];
    GpSuspendRaceLog raceLogs[4];
} GpSuspendData;

typedef struct
{
    u8 name[5];
    u8 pad5;
    u16 checksum;
    u8 tag[16];
} MobileGhostMeta;

typedef struct
{
    FlashRecordHeader header;            /* 0x0000 */
    u16 version;                         /* 0x0008 */
    u8 pad0A[2];                         /* 0x000A */
    u8 mobileId[16];                     /* 0x000C */
    u8 playerName[5];                    /* 0x001C */
    u8 mobileUserId[5];                  /* 0x0021 */
    u8 pad26[2];                         /* 0x0026 */
    s8 cupTrophies1P[5][3];              /* 0x0028 */
    s8 cupTrophies2P[5][3];              /* 0x0037 */
    u8 cupRanks1P[5][3];                 /* 0x0046 */
    u8 cupRanks2P[5][3];                 /* 0x0055 */
    TrackTimeRecords mkscRecords[5][4];  /* 0x0064 */
    TrackTimeRecords retroRecords[5][4]; /* 0x02E4 */
    GpSuspendData gpSuspend;             /* 0x0564 */
    u8 ttGhostMeta[24][20];              /* 0x0590 */
    u8 gap770[0x364];                    /* 0x0770 */
    u8 mobileProfile[17];                /* 0x0AD4 */
    u8 mobileProfileFlag;                /* 0x0AE5 */
    u8 mobilePrefecture;                 /* 0x0AE6 */
    u8 padAE7;                           /* 0x0AE7 */
    u16 mobileFlagAE8;                   /* 0x0AE8 */
    u8 gapAEA[0xB];                      /* 0x0AEA */
    u8 mobileEmail[128];                 /* 0x0AF5 */
    u8 mobilePassword[8];                /* 0x0B75 */
    u8 mobilePhone[16];                  /* 0x0B7D */
    u8 mobileServer[12];                 /* 0x0B8D */
    u8 padB99;                           /* 0x0B99 */
    u8 unkB9A;                           /* 0x0B9A */
    u8 unkB9B;                           /* 0x0B9B */
    u8 unkB9C;                           /* 0x0B9C */
    u8 padB9D[3];                        /* 0x0B9D */
    MobileGhostMeta mobileGhosts[3];     /* 0x0BA0 */
    u32 pendingGhostMask;                /* 0x0BE8 */
    u16 cupLockedMask;                   /* 0x0BEC */
    u16 unkBEE;                          /* 0x0BEE */
    u16 dirtyMask;                       /* 0x0BF0 */
    u16 bodyChecksum;                    /* 0x0BF2 */
} Save;

typedef struct
{
    u8 characterAndFlags;
    u8 extraFlags;
    u16 totalFrames;
    u8 playerName[5];
    u8 trackId;
    u16 version;
    u8 pad0C[0x14];
} GhostHeader;

typedef struct
{
    FlashRecordHeader flashHeader;
    GhostHeader header;
    u8 payload[FLASH_SECTOR_SIZE - sizeof(FlashRecordHeader) - sizeof(GhostHeader)];
} GhostSlotBuffer;

typedef struct
{
    u8 body[SAVE_MOBILE_EXTRA_BODY];
    u8 padB404[2];
    u16 checksum;
} MobileExtraData;

extern Save gSaveData;
extern GhostSlotBuffer gGhostSlotBuffers[4];
extern GhostHeader gGhostHeaderScratch;
extern MobileExtraData gMobileExtraData;
extern u8 gSaveStatusFlag;
extern u8 gFlashDetected;

void save_eraseAllData(void);
bool32 save_verifyMobileGhostChecksum(s32 idx);
bool32 save_isTrackTimeBeaten(u8 trackId, u8 rankIndex, u16 frames);
bool32 save_isBestLapBeaten(u8 trackId, u16 frames);
bool32 save_copyBytesCheckNonZero(const u8* src, u8* dst, s32 len);
bool32 save_compareBytes(const u8* a, const u8* b, s32 len);
void save_setStatusFlag(u8 flag);
u8 save_getStatusFlag(void);
Save* save_getSavePointer(void);
GhostSlotBuffer* save_getGhostBuffer(u8 ramSlot);
void save_detectFlash(void);
bool32 save_loadMainData(void);
void save_markMainDirty(void);
void save_clearGpSuspend(void);
bool32 save_isGhostHeaderReadable(u8 slot, GhostHeader* dst);
bool32 save_loadGhostToBuffer(u8 slot, void* dst);
bool32 save_loadGhostToRamSlot(u8 slot, u32 ramSlot);
void save_markGhostSlotDirty(u8 slot);
void save_markTradedGhostDirty(u8 tradedIdx);
s8 save_findTradedGhostForTrack(u8 trackId);
s32 save_getValidTradedGhostSlot(u8 tradedIdx);
s8 save_findFreeUserGhostSlot(void);
s8 save_findFreeTradedGhostSlot(void);
s8 save_getStaffGhostSlot(void);
void save_markGhostSlotErased(u8 slot);
void save_clearMobileFlagAE8(void);
void save_clearPlayerProfile(void);
void save_clearMobileId(void);
void save_scrambleMobileId(void);
void save_clearMobilePrefecture(void);
void save_clearTtGhostMeta(void);
void save_markAllGhostsErased(void);
void save_setCupLocked(u8 cup, u8 cc, bool32 locked);
u32 save_isCupLocked(u8 cup, u8 cc);
bool32 save_isSpecialCupLocked(u8 cc);
s8 save_getGhostCharacter(u8 slot);
s16 save_getGhostTime(u8 slot);
bool32 save_getGhostPlayerName(u8 slot, u8* dst);
s8 save_getGhostTrack(u8 slot);
bool32 save_getMobileId(u8* dst);
void save_setMobileId(const u8* src);
bool32 save_getPlayerName(u8* dst);
void save_setPlayerName(const u8* src);
bool32 save_getMobileProfile(u8* dst);
void save_setMobileProfile(const u8* src);
bool32 save_getMobileUserId(u8* dst);
void save_setMobileUserId(const u8* src);
bool32 save_getMobileEmail(u8* dst);
void save_setMobileEmail(const u8* src);
bool32 save_getMobilePassword(u8* dst);
void save_setMobilePassword(const u8* src);
bool32 save_getMobilePrefecture(u8* dst);
void save_setMobilePrefecture(const u8* src);
bool32 save_getMobileServer(u8* dst);
void save_setMobileServer(const u8* src);
bool32 save_getMobilePhone(u8* dst);
void save_setMobilePhone(const u8* src);
bool32 save_getMobileGhostName(u8* dst, s32 idx);
void save_setMobileGhostName(const u8* src, s32 idx);
bool32 save_getMobileGhostTag(u8* dst, s32 idx);
void save_setMobileGhostTag(const u8* src, s32 idx);
void save_readMainSectorRaw(Save* dst, u8 sector);
void save_readGhostSectorRaw(void* dst, u8 sector);
void save_readMobileExtraRaw(void* dst, u8 sector);
bool32 save_writeSectorRaw(void* data, u8 sector);
bool32 save_writeSectorRawAlt(void* data, u8 sector);
bool32 save_isGhostSlotEmpty(u8 slot);
void save_clearMainPreserveId(void);
void save_clearMobileCredentials(void);
void save_updateMobileGhostChecksum(s32 idx);
u16 save_computeMobileGhostChecksum(const Save* save, s32 idx);
bool32 save_loadMobileExtra(void);
void save_clearMobileExtra(void);
void save_readMobileExtraName(const u8* record, u8* dst);
void save_writeMobileExtraName(u8* record, const u8* src);
void save_readMobileExtraTag(const u8* record, u8* dst);
void save_writeMobileExtraTag(u8* record, const u8* src);
bool32 save_isMobileExtraCorrupt(void);
void save_flushMobileExtra(void);
