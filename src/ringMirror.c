#include "common.h"
#ifdef MKSC_RING
#include "gba/gba.h"
#include "scene.h"
#include "save.h"
#include "ringMirror.h"
#include "ringSettings.h"

#include "ringMirrorArt.inc"
#include "ringMirrorTab.inc"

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
    if (ringSettings_unlockAll())
        return TRUE;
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

/* The HUD turn-warning sign (BG0, columns 13-16 centred on x=120) is drawn
 * from one of two native tilemaps: _080EEF30 and its horizontally flipped twin
 * _080EEF4C. Mirror Mode shows the opposite turn direction, so draw the twin. */
void ring_drawTurnSign(const u16* tilemap, u16* dest)
{
    extern const u16 _080EEF30[];
    extern const u16 _080EEF4C[];
    extern void sub_804F6F4(const u16* tilemap, u16* dest);
    if (gRingMirrorMode)
    {
        if (tilemap == _080EEF30) tilemap = _080EEF4C;
        else if (tilemap == _080EEF4C) tilemap = _080EEF30;
    }
    sub_804F6F4(tilemap, dest);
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

/* Character Select confirm stop angle (_0800806C): Normal Mode spins to -0x9E
 * (0x60 mod 127 -> H-flipped frame 8 = facing RIGHT) before driving right.
 * In Mirror Mode, world sprites are horizontally mirrored (pa = -scaleX), so
 * spin to -0xDE (0x20 mod 127 -> unflipped frame 8, mirrored to face RIGHT)
 * while preserving the reversed turntable browsing spin. */
s32 ringMirror_charConfirmTargetAngle(void)
{
    return gRingMirrorMode ? -0xDE : -0x9E;
}

/* Native left breadcrumb tab table (_080D8F0C): 3 pairs of (LZ77 art, palette).
 * When Mirror Mode is active, replace slot 2 (150cc) with our matching MIRROR
 * left tab so subsequent menu screens show MIRROR instead of 150CC. */
const void* ringMirror_getClassTabTable(void)
{
    extern const u8 _080B6E00[]; /* 50cc left tab LZ77 art */
    extern const u8 _080B6EAC[]; /* 100cc left tab LZ77 art */
    extern const u32 _080D8F0C[6];
    static const void* const sMirrorClassTabs[6] = {
        _080B6E00, _080B3D90,
        _080B6EAC, _080B3DB0,
        sRingMirrorTabArt, sRingMirrorTabPalette,
    };
    return gRingMirrorMode ? (const void*)sMirrorClassTabs : (const void*)_080D8F0C;
}

static void flipScreenblock256(vu16* map, u32 rows)
{
    u32 y, x;
    for (y = 0; y < rows; y++)
    {
        vu16* row = map + y * 32;
        for (x = 0; x < 16; x++)
        {
            u16 a = row[x] ^ 0x0400;
            u16 b = row[31 - x] ^ 0x0400;
            row[x] = b;
            row[31 - x] = a;
        }
    }
}

static void flipScreenblock512(vu16* left, vu16* right)
{
    u32 y, x;
    for (y = 0; y < 32; y++)
    {
        vu16* lrow = left + y * 32;
        vu16* rrow = right + y * 32;
        for (x = 0; x < 32; x++)
        {
            u16 a = lrow[x] ^ 0x0400;
            u16 b = rrow[31 - x] ^ 0x0400;
            lrow[x] = b;
            rrow[31 - x] = a;
        }
    }
}

/* Flip all decompressed sky BG text tilemaps in VRAM horizontally when Mirror
 * Mode is active. Combined with HOFS_mir = 272 - HOFS (exact mod 256 and 512),
 * both sky landmarks and parallax motion mirror pixel-for-pixel. */
void ringMirror_flipSkyTilemaps(u8 skySize)
{
    if (!gRingMirrorMode)
        return;
    switch (skySize)
    {
    case 1:
        flipScreenblock256((vu16*)0x06007800, 32);
        flipScreenblock256((vu16*)0x06007000, 32);
        break;
    case 2:
        flipScreenblock256((vu16*)0x06007800, 32);
        flipScreenblock256((vu16*)0x06007000, 32);
        flipScreenblock256((vu16*)0x06006800, 32);
        break;
    case 7:
        flipScreenblock512((vu16*)0x06007000, (vu16*)0x06007800);
        flipScreenblock256((vu16*)0x06006800, 32);
        break;
    case 4:
        flipScreenblock256((vu16*)0x06007000, 64);
        flipScreenblock256((vu16*)0x06006800, 32);
        flipScreenblock256((vu16*)0x06006000, 32);
        break;
    case 0x20:
        flipScreenblock512((vu16*)0x06007000, (vu16*)0x06007800);
        flipScreenblock256((vu16*)0x06006800, 32);
        flipScreenblock256((vu16*)0x06006000, 32);
        break;
    case 8:
        flipScreenblock256((vu16*)0x06007800, 32);
        flipScreenblock256((vu16*)0x06006800, 64);
        flipScreenblock256((vu16*)0x06006000, 32);
        break;
    case 0x40:
        flipScreenblock256((vu16*)0x06007800, 32);
        flipScreenblock512((vu16*)0x06006800, (vu16*)0x06007000);
        flipScreenblock256((vu16*)0x06006000, 32);
        break;
    case 0x10:
        flipScreenblock256((vu16*)0x06007800, 32);
        flipScreenblock256((vu16*)0x06007000, 32);
        flipScreenblock256((vu16*)0x06006000, 64);
        break;
    case 0x80:
        flipScreenblock256((vu16*)0x06007800, 32);
        flipScreenblock256((vu16*)0x06007000, 32);
        flipScreenblock512((vu16*)0x06006000, (vu16*)0x06006800);
        break;
    }
}
#endif
