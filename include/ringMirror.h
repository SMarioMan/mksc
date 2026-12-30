#ifndef GUARD_RING_MIRROR_H
#define GUARD_RING_MIRROR_H

#include "gba/types.h"

#define RING_MIRROR_SAVE_MAGIC  0x524D4B4Du /* "MKMR" */
#define RING_MIRROR_SAVE_OFFSET 0x8B0u      /* inside 548B unused checksummed save space */

typedef struct
{
    u32 magic;
    u8 trophies1P[5];
    u8 trophies2P[5];
    u8 ranks1P[5];
    u8 ranks2P[5];
    u8 flags;
    u8 pad[3];
} RingMirrorSave;

extern u8 gRingMirrorMode;
extern u8 gRingMirrorUnlockedRemote;

bool32 ringMirror_isUnlocked(void);
void ringMirror_ensureSaveInit(void);
u8 ringMirror_getTrophy(u8 cup, u8 isExtra);
u8 ringMirror_getRank(u8 cup, u8 isExtra);
void ringMirror_recordCupResult(u8 cup, u8 isExtra, u8 trophy, u8 rank);
s32 ringMirror_getCupTrophyForUi(u8 cup, u8 cc, u8 isExtra);
u32 ringMirror_getCupRankForUi(u8 cup, u8 cc, u8 isExtra);
u32 ringMirror_applyGpTrophy(u8 cup, u8 isExtra, u8 trophy);
u32 ringMirror_applyGpRank(u8 cup, u8 isExtra, u8 rank);
bool32 ringMirror_isRaceActive(void);
u16 ringMirror_swapKeys(u16 keys);
void ringMirror_setupClassMenu(u32* widgetBlock);
void ringMirror_clearMode(void);
void ringMirror_resetSession(void);
void ringMirror_multiPakReset(void);
void ringMirror_multiPakPackTx(u16* txPacket);
void ringMirror_multiPakOnRx(u32 peerId, const u16* rxPacket);
void ringMirror_multiPakFinalize(u32 receivedMask);
bool32 ringMirror_hasMultiPakStockPeer(void);
bool32 ringMirror_isDefinitiveMultiPak(void);
s32 ringMirror_onSelectClass(s32 selectedValue);
s32 ringMirror_charConfirmTargetAngle(void);

#endif
