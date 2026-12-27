#pragma once
#include "libunk/irq.h"
#include "frameHeap.h"
#include "actor.h"
#include "actorList.h"
#include "camera.h"
#include "track.h"

#define RACE_CUR_RACE_STATE_UNKNOWN_GP_MODE 0x100
#define RACE_CUR_RACE_STATE_UNKNOWN_MG_MODE 0x800

struct Driver;

typedef struct
{
    u32 elapsedCentisecs;       /* 0x00 */
    u8 frameMod60;              /* 0x04 */
    u8 pad5;                    /* 0x05 */
    u16 displayCentisecs;       /* 0x06 */
    u8 lapFlashTimer;           /* 0x08 */
    u8 pad9;                    /* 0x09 */
    u16 lapSplitCentisecs;      /* 0x0A */
    u8 flags;                   /* 0x0C: bit 0=running, 1=update display, 2=active, 3=lap flash */
} RaceTimer;

extern RaceTimer gRaceTimer;

typedef struct
{
    u8 gap0[0x14];
    u16 nrCheckpoints;
    u8 gap16[0x542];
    BgState backgroundState;
    void* trackData;
    TrackDef* trackDef;
    u8 gapwtf[0x164];
    FrameHeap frameHeap;
    u8 gap6EC[0x30];
    ActorList freeScriptActors; /* 0x71C: free 0x84-byte script actors. */
    ActorList activeScriptActors; /* 0x724: banners, Lakitu and transient scripts. */
    ActorList effectPool;        /* 0x72C: floating sprite effects (balloons, etc.). */
    u8 gap734[0xA0];
    u8 raceOptions;
    u8 gap7D5[2];
    u8 humanCount;
    u8 localPlayerId;
    u8 gap7D9;
    u16 curRaceStateUnknown;
    u8 engineClass;
    u8 headerTableIdx;
    u8 gap7DE[8];
    u16 field7E6;               /* 0x7E6: high byte is finish lap (0x83 or Retro GP 0x85). */
    u8 finishState;             /* 0x7E8: native finish coordinator. */
    u8 gap7E9[3];
    u32 rankDirtyFlag;          /* 0x7EC: triggers rank tile & rival icon DMA refresh. */
    u8 driverCount;
    u8 driverCapacity;
    u8 gap7F2[2];
    struct Driver* drivers[8];
    struct Driver* playerDriver;
    u8 gap818[4];
    u16 driverInputs[4];        /* 0x81C: converted per-driver race input words. */
    Camera camera;              /* 0x824: active 3D perspective camera. */
    u32 fieldBE4;               /* 0xBE4 */
    u8 gapBE8[6];
    u16 fieldBEE;               /* 0xBEE */
    u8 gapBF0[0x48];
    struct Driver* rankedDrivers[8];   /* 0xC38: native eight-racer finishing order. */
} RaceState;

typedef char RaceStateSizeCheck[sizeof(RaceState) == 0xC58 ? 1 : -1];

u8 track_getRaceMaterial(RaceState* state);
u8 track_getRaceMusic(RaceState* state);
int* track_getRaceTargetTable(RaceState* state);

typedef bool32 (*SceneMain_fn)(void);
typedef void (*SceneVblank_fn)(void);

typedef struct
{
    SceneMain_fn sceneMainFunc;
    u8 space1[4];
    bool8 byte_3002E28;
    SceneVblank_fn vBlankFunc;
    u32 field10;
    u32 field14;
    u8 space2[8];
    u16 initialRepeatWait;
    u16 nextRepeatWait;
    RaceState raceState;
} SceneState;

extern SceneState gSceneState;

static inline SceneState* scene_getState(void)
{
    return &gSceneState;
}

static inline void scene_setVBlankFunc(SceneVblank_fn func)
{
    SceneState* sceneState = &gSceneState;
    irq_updateMask(IRQ_UPDATE_MODE_AND, ~IRQ_MASK_VBLANK);
    sceneState->vBlankFunc = func;
    irq_updateMask(IRQ_UPDATE_MODE_OR, IRQ_MASK_VBLANK | IRQ_MASK_IME);
}

static inline void scene_setMainFunc(SceneMain_fn func)
{
    gSceneState.sceneMainFunc = func;
    gSceneState.byte_3002E28 = (gSceneState.byte_3002E28 + 1) & 7;
}
