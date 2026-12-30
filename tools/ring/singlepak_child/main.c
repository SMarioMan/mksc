#include <stdint.h>

typedef uint8_t  u8;
typedef uint16_t u16;
typedef uint32_t u32;
typedef volatile uint16_t vu16;
typedef volatile uint32_t vu32;

#define REG_KEYINPUT  (*(vu16*)0x04000130)
#define BG0_MAP       ((vu16*)0x06002000)

#define KEY_A      0x0001u
#define KEY_B      0x0002u
#define KEY_START  0x0008u
#define KEY_RIGHT  0x0010u
#define KEY_LEFT   0x0020u
#define KEY_UP     0x0040u
#define KEY_DOWN   0x0080u

#define MB_LOCAL_ID     (*(volatile u8*)0x020020C5)
#define MB_PLAYER_COUNT (*(volatile u8*)0x020020C8)
#define MB_CUR_PHASE    (*(volatile u8*)0x03002D58)
#define MB_LINK_STATUS  (*(vu32*)0x03002D5C)
#define MB_XFER_ADDR    (*(vu32*)0x03002FE0)
#define MB_XFER_PROG    (*(vu32*)0x03002FE4)

#define HOST_BUILD_BUNDLE_FN (*(void (**)(const u8*, u32))0x02037854)
#define HOST_BUILD_PHASE1_FN (*(void (**)(const u8*))0x02037858)

#define mb_stampPlayerBadge ((void (*)(void))0x02004639)
#define mb_loadCourseAndSky ((void (*)(u32))0x02004579)
#define mb_trackLoadSky     ((void (*)(u32, u32))0x0200B169)
#define mb_CpuSet           ((void (*)(const void*, void*, u32))0x020213ED)
#define mb_LZ77UnCompVram   ((void (*)(const void*, void*))0x020213FD)

typedef struct {
    u8  active;
    u8  locked;
    u8  cursor;
    u8  flags;      /* transfer-ready delay counter */
    u8  taken;      /* bitmask of chars locked by other players */
    u8  hostPhase;  /* 0=charSelect, 1=inTrackSelect, 2=trackLocked, 3=backFromTrackSelect */
    u16 prevKeys;
    u8  selected[4];
    u8  hostChar;
    u8  pad[3];
} MbPickerState;

typedef struct {
    u32 framePtr[4][18];
    u32 charSizes[4];
    u16 bucketUsed[6];
    u8  unpacked;
    u8  localSlot4Frame;
    u8  rivalFrame[3];
    u8  pad[3];
} MbSpriteState;

#define MB_PICKER ((MbPickerState*)0x02000550)
#define MB_SPRITE ((MbSpriteState*)0x02000560)
#define PICKER_MAGIC 0x5Au

static const u32 sBucketBase[6] = {
    0x06014000u, /* Bucket 0: 13056B OBJ VRAM staging -> relocated to skyBuf (0x02037900) */
    0x020006B0u, /* Bucket 1:  6480B permanent low EWRAM */
    0x06017300u, /* Bucket 2:  3328B OBJ VRAM staging -> relocated to courseBuf tail (0x0203EFB0) */
    0x020373E8u, /* Bucket 3:  1048B permanent EWRAM (old patch area) */
    0x02000100u, /* Bucket 4:   640B permanent low EWRAM */
    0x020309B0u, /* Bucket 5:   764B permanent EWRAM (tail of reclaimed song 68) */
};
static const u16 sBucketCap[6] = { 13056u, 6480u, 3328u, 1048u, 640u, 764u };

static u32 allocBucket(u32 sz)
{
    MbSpriteState* sp = MB_SPRITE;
    int best = -1;
    u32 bestRem = 0xFFFFu;
    u32 i;
    for (i = 0; i < 6u; i++)
    {
        u32 rem = (u32)sBucketCap[i] - (u32)sp->bucketUsed[i];
        if (rem >= sz && rem < bestRem)
        {
            bestRem = rem;
            best = (int)i;
        }
    }
    if (best < 0) return 0u;
    {
        u32 dst = sBucketBase[best] + sp->bucketUsed[best];
        sp->bucketUsed[best] = (u16)(sp->bucketUsed[best] + sz);
        return dst;
    }
}

static void unpackCharFrames(u32 p, const u8* archive, u32 localId)
{
    MbSpriteState* sp = MB_SPRITE;
    const u16* offs = (const u16*)archive;
    u32 count = (p == localId) ? 6u : 18u;
    u32 f;
    for (f = 0; f < count; f++)
    {
        u32 off = offs[f];
        u32 sz = (u32)offs[f + 1u] - off;
        u32 dst = allocBucket(sz);
        if (dst)
        {
            mb_CpuSet(archive + off, (void*)dst, (sz >> 2) | 0x04000000u);
            sp->framePtr[p][f] = dst;
        }
    }
}

void mb_afterSkyLoad(u32 r0, u32 r1)
{
    MbSpriteState* sp = MB_SPRITE;
    u32 localId = MB_LOCAL_ID & 3u;
    u32 p, f;

    if (sp->unpacked)
        return;

    /* Load sky from skyBuf (0x02037900..0x0203ABFF) into BG VRAM, freeing skyBuf! */
    mb_trackLoadSky(r0, r1);

    /* Relocate Bucket 0 (OBJ VRAM 0x06014000 -> skyBuf 0x02037900). */
    mb_CpuSet((const void*)0x06014000u, (void*)0x02037900u, (13056u >> 2) | 0x04000000u);

    /* Park local player's 832B WaveData voice clip from Phase 3 tail (0x0203F000 + localId*832)
     * in OBJ VRAM slot 4 (0x06016000) while Bucket 2 moves into 0x0203EFB0..0x0203FCAF. */
    mb_CpuSet((const void*)(0x0203F000u + localId * 832u), (void*)0x06016000u, (832u >> 2) | 0x04000000u);

    /* Relocate Bucket 2 (OBJ VRAM 0x06017300 -> courseBuf tail 0x0203EFB0). */
    mb_CpuSet((const void*)0x06017300u, (void*)0x0203EFB0u, (3328u >> 2) | 0x04000000u);

    /* Move local player's 832B voice clip into permanent EWRAM (0x0203FCB0..0x0203FFEF)
     * and point mbChild voice 5 (song 68, ToneData.wav at 0x0202E09C) to it! */
    mb_CpuSet((const void*)0x06016000u, (void*)0x0203FCB0u, (832u >> 2) | 0x04000000u);
    *(vu32*)0x0202E09Cu = 0x0203FCB0u;

    for (p = 0; p < 4u; p++)
    {
        for (f = 0; f < 18u; f++)
        {
            u32 ptr = sp->framePtr[p][f];
            if (ptr >= 0x06014000u && ptr < 0x06017300u)
                sp->framePtr[p][f] = ptr - 0x06014000u + 0x02037900u;
            else if (ptr >= 0x06017300u && ptr < 0x06018000u)
                sp->framePtr[p][f] = ptr - 0x06017300u + 0x0203EFB0u;
        }
    }

    /* Decompress local player's 4 primary driving angles (2..5: side/turn/straight, 64x64)
     * permanently into OBJ VRAM 0x06014000..0x06015FFF (zero CPU during normal driving!). */
    for (f = 0; f < 4u; f++)
    {
        u32 src = sp->framePtr[localId][f + 2u];
        if (src)
            mb_LZ77UnCompVram((const void*)src, (void*)(0x06014000u + (f << 11)));
    }

    sp->localSlot4Frame = 0xFFu;
    sp->rivalFrame[0] = 0xFFu;
    sp->rivalFrame[1] = 0xFFu;
    sp->rivalFrame[2] = 0xFFu;
    sp->unpacked = 1u;
}

void mb_kartOamHook(u16* oam, u32 tileOff, u32 playerId)
{
    MbSpriteState* sp = MB_SPRITE;
    u32 localId = MB_LOCAL_ID & 3u;
    u32 frameNum;
    u32 tile;

    if (tileOff < 0x180u)
        frameNum = tileOff >> 6;
    else if (tileOff < 0x1E0u)
        frameNum = 6u + ((tileOff - 0x180u) >> 4);
    else
        frameNum = 12u + ((tileOff - 0x1E0u) >> 2);

    if (frameNum >= 18u) frameNum = 0u;

    if (playerId == localId)
    {
        if (frameNum >= 2u && frameNum < 6u)
        {
            tile = 0x200u + ((frameNum - 2u) << 6);
        }
        else
        {
            if (frameNum >= 6u) frameNum = 5u;
            if (sp->localSlot4Frame != (u8)frameNum)
            {
                u32 src = sp->framePtr[playerId][frameNum];
                if (src) mb_LZ77UnCompVram((const void*)src, (void*)0x06016000u);
                sp->localSlot4Frame = (u8)frameNum;
            }
            tile = 0x300u;
        }
    }
    else
    {
        u32 r = (playerId < localId) ? playerId : (playerId - 1u);
        u32 slotTile = 0x340u + (r << 6);
        if (sp->rivalFrame[r] != (u8)frameNum)
        {
            u32 src = sp->framePtr[playerId][frameNum];
            if (src) mb_LZ77UnCompVram((const void*)src, (void*)(0x06010000u + (slotTile << 5)));
            sp->rivalFrame[r] = (u8)frameNum;
        }
        tile = slotTile;
    }

    oam[3] = (u16)(((8u + playerId) << 12) | tile);
}

#define T(c) ((u8)((c) - 'A' + 2))
#define SP   1u

static const u8 sCharNames[8][6] = {
    { T('M'), T('A'), T('R'), T('I'), T('O'), SP     }, /* 0: Mario */
    { T('L'), T('U'), T('I'), T('G'), T('I'), SP     }, /* 1: Luigi */
    { T('B'), T('O'), T('W'), T('S'), T('E'), T('R') }, /* 2: Bowser */
    { T('P'), T('E'), T('A'), T('C'), T('H'), SP     }, /* 3: Peach */
    { T('D'), T('K'), SP,     SP,     SP,     SP     }, /* 4: DK */
    { T('W'), T('A'), T('R'), T('I'), T('O'), SP     }, /* 5: Wario */
    { T('T'), T('O'), T('A'), T('D'), SP,     SP     }, /* 6: Toad */
    { T('Y'), T('O'), T('S'), T('H'), T('I'), SP     }, /* 7: Yoshi */
};

static const u8 sTitlePick[11] = {
    T('P'), T('I'), T('C'), T('K'), SP,
    T('D'), T('R'), T('I'), T('V'), T('E'), T('R')
};

static u8 stepFreeChar(u8 cur, int dir, u32 taken)
{
    u32 k;
    for (k = 0; k < 8; k++)
    {
        cur = (u8)((cur + dir) & 7);
        if (!(taken & (1u << cur))) return cur;
    }
    return cur;
}

void mb_onEnterState30(void)
{
    MbPickerState* st = MB_PICKER;
    vu16* bg = BG0_MAP;
    u32 localId = MB_LOCAL_ID & 3u;
    u32 i;

    mb_stampPlayerBadge();

    for (i = 0; i < 26; i++)
    {
        bg[11 * 32 + 2 + i] = bg[10 * 32 + 2 + i];
        bg[10 * 32 + 2 + i] = bg[8 * 32 + 2 + i];
        if (i < 24)
            bg[7 * 32 + 3 + i] = bg[9 * 32 + 3 + i] = SP;
        if (i < 20)
            bg[2 * 32 + 5 + i] = (i < 11) ? sTitlePick[i] : SP;
    }

    if (localId == 0 && st->hostPhase == 1)
    {
        st->active = 1;
        st->locked = 1;
        st->cursor = st->hostChar & 7u;
        st->flags = 0;
        st->hostPhase = 2;
    }
    else if (localId == 0 && st->hostPhase == 3)
    {
        st->active = 1;
        st->locked = 0;
        st->cursor = st->hostChar & 7u;
        st->flags = 0;
        st->hostPhase = 0;
    }
    else
    {
        *(u32*)st = 1u | (7u << 16);
        st->taken = 0;
        st->hostPhase = 0;
        st->hostChar = 7u;
    }
    MB_SPRITE->unpacked = 0u;
    st->prevKeys = (u16)((~REG_KEYINPUT) & 0x3FFu);
    MB_CUR_PHASE = 0;
    {
        vu32* xfer = (vu32*)0x03002FE0u;
        xfer[0] = 0x02037800u;
        xfer[1] = 0;
    }
}

void mb_pickerTick(u8* r6, u32 post, u32* pState)
{
    MbPickerState* st = MB_PICKER;
    u8* tx = r6 + 0x4B4;
    const u8* rxBuf = tx + 8;
    u8* ctrl = tx + 0x2C;
    u32 localId = MB_LOCAL_ID & 3u;
    u32 pCount = MB_PLAYER_COUNT;
    u32 linkOk = (MB_LINK_STATUS & 0x10u) != 0;

    if (!post)
    {
        if (st->active)
        {
            u32 taken = st->taken;
            u16 keys = (u16)((~REG_KEYINPUT) & 0x3FFu);
            u16 trig = (u16)(keys & ~st->prevKeys);
            st->prevKeys = keys;

            if (localId == 0 && st->hostPhase == 2)
            {
                if (trig & KEY_B)
                {
                    st->hostPhase = 1;
                    pState[0] = 22u;
                    pState[1] = 0u;
                }
            }
            else if (!st->locked)
            {
                int dir = (taken & (1u << st->cursor)) ? 1 :
                          (trig & (KEY_RIGHT | KEY_DOWN)) ? 1 :
                          (trig & (KEY_LEFT | KEY_UP)) ? -1 : 0;
                if (dir)
                    st->cursor = stepFreeChar(st->cursor, dir, taken);
                else if ((trig & (KEY_A | KEY_START)) && !(taken & (1u << st->cursor)))
                {
                    st->locked = 1;
                    if (localId == 0)
                    {
                        st->hostChar = st->cursor;
                        st->hostPhase = 1;
                    }
                }
            }
            else if (trig & KEY_B)
            {
                st->locked = 0;
            }

            tx[0] = PICKER_MAGIC;
            tx[1] = (u8)(st->cursor | (st->locked << 7));
            tx[2] = (u8)(localId == 0 && st->hostPhase == 2);
            tx[5] = 0;
            ctrl[0] = 0;
        }
        else if (ctrl[1] && linkOk)
        {
            if (st->flags < 2)
                st->flags++;
            else
                ctrl[0] = 1;
        }
        else
        {
            st->flags = 0;
        }
        return;
    }

    if (st->active && rxBuf[5] == 0)
    {
        u32 i, lockedMask = 0, otherTaken = 0;
        u32 hostTrackLocked = (rxBuf[0] == PICKER_MAGIC) && (rxBuf[2] != 0);
        u32 allReady = linkOk && hostTrackLocked;

        for (i = 0; i < pCount; i++)
        {
            vu16* row = BG0_MAP + (7u + i) * 32u + 5u;
            u8 valid = (rxBuf[i * 8] == PICKER_MAGIC);
            u8 val = valid ? rxBuf[i * 8 + 1] : 7u;
            u8 ch = (u8)(val & 7u);
            u8 lck = (u8)(valid ? (val >> 7) : 0u);
            u32 bit = (1u << ch) & 0x7Fu;
            u32 c;

            if (i != localId && lck)
                otherTaken |= bit;

            if (i < localId && lck && bit && ch == st->cursor)
                st->locked = 0;

            if (i == localId)
            {
                row[0] = T('Y'); row[1] = T('O'); row[2] = T('U');
            }
            else
            {
                row[0] = T('P'); row[1] = (u16)(T('A') + i);
            }
            for (c = 0; c < 6; c++) row[5 + c] = sCharNames[ch][c];
            if (lck) { row[13] = T('O'); row[14] = T('K'); }
            else     { row[13] = SP;     row[14] = SP;     }

            if (!valid || !lck || (lockedMask & bit))
                allReady = 0;
            else
            {
                lockedMask |= bit;
                st->selected[i] = ch;
            }
        }
        st->taken = (u8)otherTaken;

        if (localId == 0 && st->hostPhase == 1)
        {
            pState[0] = 22u;
            pState[1] = 0u;
            return;
        }

        if (allReady)
        {
            if (localId == 0)
                HOST_BUILD_BUNDLE_FN(st->selected, pCount);
            st->active = 0;
            st->flags = 0;
            st->hostPhase = 0;
        }
        return;
    }
    st->active = 0;
    st->hostPhase = 0;

    {
        u8 rxPhase = rxBuf[5];
        u8* xferBase = (u8*)0x02037800u;
        if (MB_CUR_PHASE != rxPhase)
        {
            MB_CUR_PHASE = rxPhase;
            MB_XFER_PROG = 0;
            st->flags = 0;
            ctrl[0] = 0;
            if (rxPhase == 1)
            {
                MbSpriteState* sp = MB_SPRITE;
                u32 i;
                /* Unpack metadata from Phase 0 (0x02037900..0x02037BC7) */
                mb_CpuSet(xferBase + 0x100, (void*)0x02000380u, 232u); /* pal(128) + stats(336) */
                mb_CpuSet(xferBase + 0x100, (void*)0x05000300u, 64u);  /* OBJ pal */
                mb_CpuSet(xferBase + 0x2D0, (void*)0x02000558u, 2u);   /* selected[4] */
                mb_CpuSet(xferBase + 0x2D4, (void*)0x0202B914u, 112u); /* mbTrackDef[32..35] */
                mb_CpuSet(xferBase + 0x3B4, (void*)sp->charSizes, 8u); /* charSizes[4] (16B) */
                for (i = 0; i < 6u; i++) sp->bucketUsed[i] = 0u;
                sp->unpacked = 0u;
                /* Unpack P0 & P1 compressed per-frame archives */
                unpackCharFrames(0u, xferBase + 0x3C8u, localId);
                unpackCharFrames(1u, xferBase + 0x3C8u + sp->charSizes[0], localId);
                if (localId == 0)
                    HOST_BUILD_PHASE1_FN(st->selected);
            }
            else if (rxPhase == 2)
            {
                MbSpriteState* sp = MB_SPRITE;
                /* Unpack P2 & P3 compressed per-frame archives from Phase 1 (0x02037900) */
                unpackCharFrames(2u, xferBase + 0x100u, localId);
                unpackCharFrames(3u, xferBase + 0x100u + sp->charSizes[2], localId);
                if (localId == 0)
                    mb_loadCourseAndSky(*(const u32*)(r6 + 0x4A0));
            }
        }
        MB_XFER_ADDR = (u32)(xferBase + ((rxPhase == 3) ? 0x4400u : 0u));
    }
}
