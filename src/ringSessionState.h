#pragma once
#include "common.h"

/* Cold menu/session records live above native EWRAM scratch. Keep the input
 * transport, audio service and frame publication state in IWRAM. */
struct SpmState;
struct NativeMenuExtras;
extern u8 sCharacters[8], sPlaces[8], sBattlePlaces[8], sBattleHudIds[4];
extern u16 sRoundScores[8], sGPPoints[8];
extern u8 sGPRace;
extern u32 sGPCupComplete;
extern struct SpmState *sNativeMenuContext, *sNativeCharacterMenu, *sNativeCourseMenu;
extern struct NativeMenuExtras* sNativeMenuExtras;
extern u8 sNativeCharacterChoices[8], sNativeCharactersReady;
extern u8 sNativeCharacterConfirm, sNativeCharacterBack;
extern u16 sNativeHostKeys[3];
extern bool8 sNativeHostKeysSaved;
extern vu16* sMenuPixels;
extern volatile bool32 sMenuReady;

extern u16 ring_sDriverInputs[8];
extern u8 ring_selectedCharacters[8];
extern u8 sSession, sResume;
extern u8 sEliminated;
extern int sGame, sBattle, sEngine, sCourse, sRetro;
extern bool8 sGpBannersInitialized;
extern u32 ring_frameTiming[5];
extern u32 sRenderStart;
extern u32 sTickEpochFrame, sTickEpochRound;
extern bool32 sTickEpochStarted;
extern bool32 sBalloonArtReady;
extern u8 sRingSpecialLockMask;
extern u16 sRingExtraLockMask;
extern u8 sMultiPakBattleRetro;
extern u8 sMultiPakCountOverride;

extern u16 ring_identityBackupMarkers[8][64], ring_identityBackupBalloons[8][128], ring_identityBackupHud[8][64], ring_identityBackupDots[8][32], ring_identityTiles[32];
extern u32 ring_identityAllocated, ring_identityOverflows, ring_identityNative8bpp;
extern u32 ring_identityPublishLines, ring_identityRestoreLines;
extern u16 ring_identityOldTiles[32];
extern u32 ring_identityPendingRestore, ring_identityPendingUpload;
extern u32 ring_identityResident[16];
extern u32 ring_identityFirstTile;

extern u32 ring_identityUploads, ring_identitySlowPrepares;

enum
{
    RING_FAIL_NONE = 0,
    RING_FAIL_QUEUE_FULL,
    RING_FAIL_BAD_CRC,
    RING_FAIL_DISCOVER_RANGE,
    RING_FAIL_DISCOVER_OWNER,
    RING_FAIL_DISCOVER_PEER,
    RING_FAIL_ANNOUNCE_INVALID,
    RING_FAIL_READY_MISMATCH,
    RING_FAIL_MAP_READY_INVALID,
    RING_FAIL_COMMIT_INVALID,
    RING_FAIL_UNKNOWN_TYPE,
    RING_FAIL_ABORT_PACKET,
    RING_FAIL_DISCOVERY_TIMEOUT,
    RING_FAIL_EXCHANGE_TIMEOUT,
    RING_FAIL_COMMIT_TIMEOUT,
    RING_FAIL_INTERNAL
};

enum
{
    RING_STAGE_IDLE = 0,
    RING_STAGE_DISCOVERY,
    RING_STAGE_MENU,
    RING_STAGE_RACE,
    RING_STAGE_RESULTS
};

typedef struct
{
    u32 lastTx;
    u32 lastRx;
    u32 ffWords;
    u32 goodWords;
    u8 badCrcStreak;
    u8 resyncPending;
    u8 failCode;
    u8 stage;
    u32 rejectedWord;
    u32 packets;
    u32 rounds;
    u32 errors;
    u32 timeouts;
    u32 elapsedFrames;
    u16 siocnt;
    u16 rcnt;
    u8 owner;
    u8 id;
    u8 count;
    u8 consoleCount;
    u8 sequence;
    u8 seen;
    u8 readySeen;
    u8 flags;
    u8 captured;
} RingDiag;

extern volatile RingDiag ring_diag;

typedef struct
{
    u16 inputs[4][8];
    u32 netRounds;
    u32 committedRounds;
    u32 lastPrefetchFrame;
    u32 lastPublishVideoTick;
    u16 autoKeys;
    u8 active;
} RingPipe;
extern volatile RingPipe ring_pipe;
extern u32 ring_ewramScratch[128];
extern u32 ring_balloonOffsetCache[16];
