#include "common.h"
#ifdef MKSC_RING
#include "gba/gba.h"
#include "scene.h"
#include "save.h"
#include "ringMirror.h"

#include "ringMirrorArt.inc"

extern void race_main(void);
extern const u8 _080D8F44[]; /* native 4-row diagonal nav table */
extern const u8 _080D8F64[]; /* native 3-row diagonal nav table */
extern const u8 _080D9094[]; /* native 3-entry CC descriptor table */
extern const u8 _080C8738[]; /* OAM cell slot 0 (50cc) */
extern const u8 _080C8740[]; /* OAM cell slot 1 (100cc) */
extern const u8 _080C8748[]; /* OAM cell slot 2 (150cc) */
extern const u8 _080B4F88[]; /* 50cc LZ77 art */
extern const u8 _080B5384[]; /* 100cc LZ77 art */
extern const u8 _080B57D0[]; /* 150cc LZ77 art */
extern const u8 _080B3D90[]; /* 50cc palette */
extern const u8 _080B3DB0[]; /* 100cc palette */
extern const u8 _080B3DD0[]; /* 150cc palette */

static const u16 sRingMirrorCell[4] ALIGNED(4) = { 1, 0x00E0, 0xC1E0, 0xB6A0 };

typedef struct
{
    const void* cell;
    const void* art;
    const void* palette;
    s16 x;
    s16 y;
    s32 value;
} ClassOptionDesc;

static const ClassOptionDesc sRingMirrorClassDescs[4] = {
    { _080C8738, _080B4F88, _080B3D90,  64,  64, 0 },
    { _080C8740, _080B5384, _080B3DB0, 108,  82, 1 },
    { _080C8748, _080B57D0, _080B3DD0, 152, 100, 2 },
    { sRingMirrorCell, sRingMirrorBadgeArt, sRingMirrorBadgePalette, 196, 118, 3 },
};

u8 gRingMirrorMode;
u8 gRingMirrorUnlockedRemote;

static RingMirrorSave* ringMirror_savePtr(void)
{
    u8* base = (u8*)save_getSavePointer_805D9B0();
    return (RingMirrorSave*)(base + RING_MIRROR_SAVE_OFFSET);
}

void ringMirror_ensureSaveInit(void)
{
    RingMirrorSave* ms = ringMirror_savePtr();
    int i;
    if (ms->magic == RING_MIRROR_SAVE_MAGIC)
        return;
    ms->magic = RING_MIRROR_SAVE_MAGIC;
    for (i = 0; i < 5; i++)
    {
        ms->trophies1P[i] = 0xFF;
        ms->trophies2P[i] = 0xFF;
        ms->ranks1P[i] = 8;
        ms->ranks2P[i] = 8;
    }
    ms->flags = 0;
    ms->pad[0] = ms->pad[1] = ms->pad[2] = 0;
}

bool32 ringMirror_isUnlocked(void)
{
    Save* save;
    int cup;
#ifdef MKSC_UNLOCK_ALL
    return TRUE;
#endif
    if (gRingMirrorUnlockedRemote)
        return TRUE;
    save = save_getSavePointer_805D9B0();
    for (cup = 0; cup < 5; cup++)
    {
        /* 0 == Gold trophy; 0xFF == uncompleted, 1/2 == Silver/Bronze. */
        if ((u8)save->field28[cup][2] != 0)
            return FALSE;
    }
    return TRUE;
}

u8 ringMirror_getTrophy(u8 cup, u8 is2P)
{
    RingMirrorSave* ms;
    if (cup >= 5)
        return 0xFF;
    ringMirror_ensureSaveInit();
    ms = ringMirror_savePtr();
    return is2P ? ms->trophies2P[cup] : ms->trophies1P[cup];
}

void ringMirror_recordCupResult(u8 cup, u8 is2P, u8 trophy, u8 rank)
{
    RingMirrorSave* ms;
    u8* tSlot;
    u8* rSlot;
    if (cup >= 5)
        return;
    ringMirror_ensureSaveInit();
    ms = ringMirror_savePtr();
    tSlot = is2P ? &ms->trophies2P[cup] : &ms->trophies1P[cup];
    rSlot = is2P ? &ms->ranks2P[cup] : &ms->ranks1P[cup];
    if (trophy < *tSlot)
        *tSlot = trophy;
    if (rank < *rSlot)
        *rSlot = rank;
}

bool32 ringMirror_isRaceActive(void)
{
    return gRingMirrorMode && (void*)gSceneState.sceneMainFunc == (void*)race_main;
}

u16 ringMirror_swapKeys(u16 keys)
{
    u16 left = keys & DPAD_LEFT;
    u16 right = keys & DPAD_RIGHT;
    keys &= ~(DPAD_LEFT | DPAD_RIGHT);
    if (left)
        keys |= DPAD_RIGHT;
    if (right)
        keys |= DPAD_LEFT;
    return keys;
}

void ringMirror_setupClassMenu(u32* widgetBlock)
{
    if (ringMirror_isUnlocked())
    {
        widgetBlock[3] = (u32)_080D8F44;
        widgetBlock[4] = (u32)sRingMirrorClassDescs;
        widgetBlock[5] = 4;
    }
    else
    {
        widgetBlock[3] = (u32)_080D8F64;
        widgetBlock[4] = (u32)_080D9094;
        widgetBlock[5] = 3;
    }
}

s32 ringMirror_onSelectClass(s32 selectedValue)
{
    if (selectedValue == 3)
    {
        gRingMirrorMode = 1;
        return 2; /* 150cc physics/AI/save tables */
    }
    gRingMirrorMode = 0;
    return selectedValue;
}
#endif
