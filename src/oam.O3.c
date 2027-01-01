#include "common.h"
#include "math.h"
#include "oam.h"
#include "ringLink.h"

const int sObjHalfWidth[3][4] = { { 4, 8, 16, 32 }, { 8, 16, 16, 32 }, { 4, 4, 8, 16 } };
const int sObjHalfHeight[3][4] = { { 4, 8, 16, 32 }, { 4, 4, 8, 16 }, { 8, 16, 16, 32 } };

static int sBufferOffset;
static int sNextAffineId;
static u16 sBuffer[128 * 4];
static OamCellListEntry sCellListEntries[32];
#ifdef MKSC_RING
extern OamCellListEntry* ring_sOamCells;
#define OAM_CELL_ENTRIES (ring_sOamCells ? ring_sOamCells : sCellListEntries)
#define OAM_CELL_LAST (ring_sOamCells ? 127 : 31)
#else
#define OAM_CELL_ENTRIES sCellListEntries
#define OAM_CELL_LAST 31
#endif
static OamCellListEntry* sCellListHead;
static OamCellListEntry* sCellListTail;
static int sCellListEntryCount;
static bool32 sCopyDisabled;
static bool32 oam_3002188;
static bool32 oam_300218C;

bool32 oam_renderCell(OamCell* cell);
void oam_renderCellData(const u16* cellData, Vec2s16* position, int scaleX, int scaleY, int rotation, struc_6* a6);
OamCellListEntry* oam_sortCellsByPriority(OamCellListEntry* a1);
void oam_init(void);
void oam_update(void);
void oam_reset(void);
void oam_dmaCopyToHw(void);
void oam_cpuCopyToHw(void);

inline void oam_802FE4C(bool32 value)
{
    oam_3002188 = value;
}

void oam_renderMipmapCellDataUniform(const OamMipmapCellData* a1, Vec2s16* position, int scale, struc_6* a4);
void oam_renderMipmapCellData(const OamMipmapCellData* a1, Vec2s16* position, int mipmapScale, int scaleX, int scaleY,
                              int rotation, struc_6* a7);
void oam_renderCellDataSimple(const u16* cellData, int x, int y, int scale, struc_6* a6);
bool32 sub_802FF58(Vec2s16* a1, s16 a2);

#ifdef MKSC_RING
static int __attribute__((noinline)) ring_findClosestAffineMtx(s16 pa, s16 pb, s16 pc, s16 pd)
{
    int best = 0;
    u32 bestErr = 0xFFFFFFFFu;
    int k;
    for (k = 0; k < 32; k++)
    {
        const u16* prevAff = &sBuffer[3 + (k << 4)];
        s16 ppa = (s16)prevAff[0];
        s16 ppb = (s16)prevAff[4];
        s16 ppc = (s16)prevAff[8];
        s16 ppd = (s16)prevAff[12];
        s32 da = (s32)ppa - (s32)pa;
        s32 db = (s32)ppb - (s32)pb;
        s32 dc = (s32)ppc - (s32)pc;
        s32 dd = (s32)ppd - (s32)pd;
        u32 err = (u32)(da < 0 ? -da : da) + (u32)(db < 0 ? -db : db) +
                  (u32)(dc < 0 ? -dc : dc) + (u32)(dd < 0 ? -dd : dd);
        if ((ppa < 0) != (pa < 0)) err += 0x10000u;
        if ((ppd < 0) != (pd < 0)) err += 0x10000u;
        if (err < bestErr)
        {
            bestErr = err;
            best = k;
        }
    }
    return best;
}
#endif

inline int oam_bufferCellAffineMtx(OamCell* cell)
{
#ifdef MKSC_RING
    u16 pa = (u16)cell->affinePa;
    u16 pb = (u16)cell->affinePb;
    u16 pc = (u16)cell->affinePc;
    u16 pd = (u16)cell->affinePd;
    int k;
    for (k = sNextAffineId - 1; k >= 0; k--)
    {
        const u16* prevAff = &sBuffer[3 + (k << 4)];
        if (prevAff[0] == pa && prevAff[4] == pb && prevAff[8] == pc && prevAff[12] == pd)
            return k;
    }
#endif
    if (sNextAffineId > 31)
#ifdef MKSC_RING
        return ring_findClosestAffineMtx(cell->affinePa, cell->affinePb, cell->affinePc, cell->affinePd);
#else
        return -1;
#endif

    (sBuffer + 3)[0x10 * sNextAffineId] = cell->affinePa;
    (sBuffer + 7)[0x10 * sNextAffineId] = cell->affinePb;
    (sBuffer + 11)[0x10 * sNextAffineId] = cell->affinePc;
    (sBuffer + 15)[0x10 * sNextAffineId] = cell->affinePd;
    return sNextAffineId++;
}

#ifdef MKSC_RING
extern u8 gRingSubpixelEnabled;
extern u16 gRingSubpixelOam[128];
extern u8 gRingSubpixelWasActive;
extern void ring_resetSubpixel(void);
extern u16 ring_lookupSubpixel(const Vec2s16* position);
#define sSubpixelBuffer gRingSubpixelOam
#define sSubpixelWasActive gRingSubpixelWasActive
static void ring_renderAllCells(void);
static void ring_applyCellSubpixel(const OamCell* cell, u16 baseSub, int startOffset, int endOffset);
#endif

inline void oam_renderAllCells(void)
{
#ifdef MKSC_RING
    ring_renderAllCells();
    return;
#else
    OamCellListEntry* listEntry;

    if (!sCellListHead)
        return;

    listEntry = sCellListHead;
    while (1)
    {
#ifdef MKSC_RING
        if (gRingSubpixelEnabled)
        {
            int startOffset = sBufferOffset;
            oam_renderCell(&listEntry->cell);
            ring_applyCellSubpixel(&listEntry->cell, (u16)(u32)listEntry->prev, startOffset, sBufferOffset);
        }
        else
#endif
        oam_renderCell(&listEntry->cell);
        if (!listEntry->next)
            break;
        listEntry = listEntry->next;
    }
#endif
}

#ifndef NONMATCHING
asm_unified(".include \"nonmatching/text0802F6BC.s\"");
#ifdef MKSC_RING
bool32 ring_stockRenderCell(OamCell* cell);
s32 ring_spriteDivide(s32 numerator, s32 denominator);
extern u8 ring_balloonAffineIndex[8];
typedef struct
{
    u16 scaleX, scaleY;
    s16 x, y;
} BalloonOffsetCache;

static const u8 ring_sHalfW[3][4] = { { 4, 8, 16, 32 }, { 8, 16, 16, 32 }, { 4, 4, 8, 16 } };
static const u8 ring_sHalfH[3][4] = { { 4, 8, 16, 32 }, { 4, 4, 8, 16 }, { 8, 16, 16, 32 } };

static s32 __attribute__((noinline)) ring_scaledCenterDeltaNonZero(int v, int scale)
{
    extern const u16 ring_sSpriteReciprocal[];
    if ((u32)(v + 1) <= 2u && scale > 256)
        return 0;
    {
        s32 num = v << 8;
        if ((u32)(scale - 2) <= 4094u && (u32)(num + 0x10000) <= 0x20000u)
        {
            u32 mag = num < 0 ? -(u32)num : (u32)num;
            u32 q = (mag * ring_sSpriteReciprocal[scale - 2]) >> 16;
            if (mag - q * (u32)scale >= (u32)scale) q++;
            return num < 0 ? -(s32)q : (s32)q;
        }
        return ring_spriteDivide(num, scale);
    }
}

/* Most scaled game objects contain one sprite. Avoid the general renderer's
 * repeated buffer/mask loads while retaining its native coordinate rounding. */
static bool32 ring_renderSingleScaledCell(OamCell* cell, BalloonOffsetCache* cache) __attribute__((noinline));
static bool32 ring_renderSingleScaledCell(OamCell* cell, BalloonOffsetCache* cache)
{
    extern u8 gRingForceFullResSprites;
    extern u8 gRingMinimapColors;
    const u16* data = cell->cellData + 1;
    u32 attr0 = data[0], attr1 = data[1], attr2 = data[2];
    int offset = sBufferOffset, affine = sNextAffineId;
    int x, y, flags, id = -1;
    int sx, sy;
    if (offset > 511) return -1;
    sx = cell->scaleX;
    sy = cell->scaleY;
    /* When Auto Sprite Quality is in 1x/real-GBA mode (!gRingForceFullResSprites),
     * render very distant colored balloons (scale >= 1536, <= 2.6x2.6 px) as 8x8
     * non-affine sprites (8 OBJ cycles vs 42 cycles, 8 scanlines vs 16 scanlines,
     * 0 affine slots) to stay under real GBA's 1,210-cycle scanline OBJ limit.
     * In high-res emulator mode (gRingForceFullResSprites), keep full 16x16 balloons. */
    if (((attr2 & 1023) - 0x3E8u) < 8u && (attr2 >> 12) < 8)
    {
        id = attr2 >> 12;
        if (!gRingForceFullResSprites && sx >= 1536 && sy >= 1536 && gRingMinimapColors)
        {
            int cy = cell->offsetY + ring_scaledCenterDeltaNonZero(-33, sy) - 1;
            int outY = cy & 255;
            if (outY >= 160 && outY + 8 <= 256)
                return 0;
            {
                u32 out0 = (u32)outY | (attr0 & 0x3C00u);
                u32 out1 = (u32)((cell->offsetX - 1) & 511);
                *(u32*)&sBuffer[offset] = out0 | (out1 << 16);
                sBuffer[offset + 2] = (u16)((attr2 & ~0x3FFu) | (0x3F8u + (u32)id));
                sBufferOffset = offset + 4;
                return 0;
            }
        }
    }
    {
        extern u8 ring_affineHash[64];
        int reused = 0;
        s16 pa = cell->affinePa, pb = cell->affinePb, pc = cell->affinePc, pd = cell->affinePd;
        if (attr1 & 0x1000) { pa = -pa; pb = -pb; cell->affinePa = pa; cell->affinePb = pb; }
        if (attr1 & 0x2000) { pc = -pc; pd = -pd; cell->affinePc = pc; cell->affinePd = pd; }
        if (id >= 0)
        {
            if (!cache || (attr1 & 0x3000))
            {
                int previous = ring_balloonAffineIndex[id];
                if (previous < affine)
                {
                    const u16* prevAff = &sBuffer[3 + (previous << 4)];
                    if (prevAff[0] == (u16)pa &&
                        prevAff[4] == (u16)pb &&
                        prevAff[8] == (u16)pc &&
                        prevAff[12] == (u16)pd)
                    {
                        affine = previous;
                        reused = 1;
                    }
                }
            }
        }
        if (!reused)
        {
            u32 h = ((u32)(u16)pa ^ ((u32)(u16)pa >> 6) ^ ((u32)(u16)pd >> 2) ^ ((u32)(u16)pb << 2) ^ ((u32)(u16)pc << 4)) & 63u;
            u32 slot;
            while ((slot = ring_affineHash[h]) != 0xFFu)
            {
                const u16* prevAff = &sBuffer[3 + (slot << 4)];
                if (prevAff[0] == (u16)pa &&
                    prevAff[4] == (u16)pb &&
                    prevAff[8] == (u16)pc &&
                    prevAff[12] == (u16)pd)
                {
                    affine = (int)slot;
                    reused = 1;
                    if (id >= 0) ring_balloonAffineIndex[id] = affine;
                    break;
                }
                h = (h + 1u) & 63u;
            }
            if (!reused)
            {
                if (affine > 31)
                {
                    if (!cache) return -1;
                    affine = ring_findClosestAffineMtx(pa, pb, pc, pd);
                }
                else
                {
                    u16* aff = &sBuffer[3 + (affine << 4)];
                    aff[0] = pa;
                    aff[4] = pb;
                    aff[8] = pc;
                    aff[12] = pd;
                    ring_affineHash[h] = (u8)affine;
                    sNextAffineId = affine + 1;
                    if (id >= 0) ring_balloonAffineIndex[id] = affine;
                }
            }
        }
    }
    flags = 0x100;
    if (sx < 256 || sy < 256)
        flags = 0x300;
    if (cache && id >= 0 && cache[id].scaleX == sx && cache[id].scaleY == sy)
    {
        x = cache[id].x; y = cache[id].y;
    }
    else
    {
        int shape = attr0 >> 14, size = attr1 >> 14;
        int halfWidth = ring_sHalfW[shape][size];
        int halfHeight = ring_sHalfH[shape][size];
        int ax = attr1 & 511, ay = attr0 & 255;
        int vx = (ax > 255 ? -(ax ^ 511) : ax) + halfWidth;
        int vy = (s8)ay + halfHeight;
        x = (vx && sx != 256) ? (ax + ring_scaledCenterDeltaNonZero(vx, sx) - vx) : ax;
        y = (vy && sy != 256) ? (ay + ring_scaledCenterDeltaNonZero(vy, sy) - vy) : ay;
        if (flags == 0x300) { x -= halfWidth; y -= halfHeight; }
        if (cache && id >= 0)
        {
            cache[id].scaleX = sx; cache[id].scaleY = sy;
            cache[id].x = x; cache[id].y = y;
        }
    }
    {
        int outY = (y + cell->offsetY) & 255;
        if (cache)
        {
            int bh = (int)ring_sHalfH[attr0 >> 14][attr1 >> 14] << (flags == 0x300 ? 2 : 1);
            if (outY >= 160 && outY + bh <= 256)
                return 0;
        }
        {
            u32 out0 = (u32)outY | (attr0 & 0xFC00) | flags;
            u32 out1 = ((x + cell->offsetX) & 511) | (affine << 9) | (attr1 & 0xC000);
            *(u32*)&sBuffer[offset] = out0 | (out1 << 16);
            sBuffer[offset + 2] = attr2;
        }
    }
    sBufferOffset = offset + 4;
    return 0;
}

static void ring_applyCellSubpixel(const OamCell* cell, u16 baseSub, int startOffset, int endOffset)
{
    int baseFx = (s8)(baseSub & 0xFF);
    int baseFy = (s8)(baseSub >> 8);
    int sx = cell->scaleX;
    int sy = cell->scaleY;
    bool32 scaled = (sx != 256 || sy != 256 || (cell->affinePa != 256 && cell->affinePa != -256) || cell->affinePb != 0);
    int offset;

    if (endOffset <= startOffset)
        return;

    if (!scaled)
    {
        if (!baseSub)
            return;
        for (offset = startOffset; offset < endOffset; offset += 4)
            sSubpixelBuffer[offset >> 2] = baseSub;
        return;
    }

    {
        const u16* data = cell->cellData + 1;
        for (offset = startOffset; offset < endOffset; offset += 4)
        {
            u32 attr0 = data[0];
            u32 attr1 = data[1];
            int shape = attr0 >> 14;
            int size = attr1 >> 14;
            int ancFx = 0;
            int ancFy = 0;
            int fx, fy;
            data += 3;
            if (shape < 3)
            {
                int halfWidth = sObjHalfWidth[shape][size];
                int halfHeight = sObjHalfHeight[shape][size];
                int x = attr1 & 511;
                int y = (s8)(attr0 & 255);
                if (x > 255) x = -(x ^ 511);
                x += halfWidth;
                y += halfHeight;
                if (x && sx != 256)
                {
                    int numX = x * 256;
                    int qX = ring_spriteDivide(numX, sx);
                    int remX = numX - qX * sx;
                    if (remX)
                        ancFx = ring_spriteDivide(remX * 16, sx);
                }
                if (y && sy != 256)
                {
                    int numY = y * 256;
                    int qY = ring_spriteDivide(numY, sy);
                    int remY = numY - qY * sy;
                    if (remY)
                        ancFy = ring_spriteDivide(remY * 16, sy);
                }
            }
            fx = baseFx + ancFx;
            fy = baseFy + ancFy;
            if (fx >= 16)
            {
                u16 a1 = sBuffer[offset + 1];
                sBuffer[offset + 1] = ((a1 + 1) & 511) | (a1 & 0xFE00);
                fx -= 16;
            }
            else if (fx <= -16)
            {
                u16 a1 = sBuffer[offset + 1];
                sBuffer[offset + 1] = ((a1 - 1) & 511) | (a1 & 0xFE00);
                fx += 16;
            }
            if (fy >= 16)
            {
                u16 a0 = sBuffer[offset];
                sBuffer[offset] = ((a0 + 1) & 255) | (a0 & 0xFF00);
                fy -= 16;
            }
            else if (fy <= -16)
            {
                u16 a0 = sBuffer[offset];
                sBuffer[offset] = ((a0 - 1) & 255) | (a0 & 0xFF00);
                fy += 16;
            }
            sSubpixelBuffer[offset >> 2] = (u16)((u8)fx | ((u16)(u8)fy << 8));
        }
    }
}

static inline __attribute__((always_inline)) bool32 ring_tryRenderCachedBalloon(OamCell* cell, BalloonOffsetCache* cache)
{
    const u16* data = cell->cellData + 1;
    u32 attr2 = data[2];
    int offset = sBufferOffset;
    if (offset <= 511 && ((attr2 & 1023) - 0x3E8u) < 8u && (attr2 >> 12) < 8)
    {
        u32 attr1 = data[1];
        if (!(attr1 & 0x3000))
        {
            unsigned id = attr2 >> 12;
            int prev = ring_balloonAffineIndex[id];
            int sx = cell->scaleX, sy = cell->scaleY;
            if (prev < sNextAffineId && cache[id].scaleX == sx && cache[id].scaleY == sy)
            {
                const u16* prevAff = &sBuffer[3 + (prev << 4)];
                if (prevAff[0] == (u16)cell->affinePa &&
                    prevAff[4] == (u16)cell->affinePb &&
                    prevAff[8] == (u16)cell->affinePc &&
                    prevAff[12] == (u16)cell->affinePd)
                {
                    u32 attr0 = data[0];
                    u32 flags = (sx < 256 || sy < 256) ? 0x300 : 0x100;
                    u32 out0 = ((cache[id].y + cell->offsetY) & 255) | (attr0 & 0xFC00) | flags;
                    u32 out1 = ((cache[id].x + cell->offsetX) & 511) | (prev << 9) | (attr1 & 0xC000);
                    *(u32*)&sBuffer[offset] = out0 | (out1 << 16);
                    sBuffer[offset + 2] = attr2;
                    sBufferOffset = offset + 4;
                    return TRUE;
                }
            }
        }
    }
    return FALSE;
}

extern u32 ring_balloonOffsetCache[16];

static void __attribute__((noinline)) ring_renderAllCellsNoSub(void)
{
    extern u8 gRingMirrorMode;
    BalloonOffsetCache* cache = (BalloonOffsetCache*)ring_balloonOffsetCache;
    OamCellListEntry* entry = sCellListHead;
    u32 i;
    for (i = 0; i < 8; i++) cache[i].scaleX = 0;
    if (!gRingMirrorMode)
    {
        while (entry)
        {
            OamCell* cell = &entry->cell;
            const u16* data = cell->cellData;
            if (*(u32*)&cell->scaleX != 0x01000100u || *(u32*)&cell->affinePa != 0x00000100u)
            {
                if (data[0] == 1 && (data[1] >> 14) < 3)
                {
                    if (!ring_tryRenderCachedBalloon(cell, cache))
                        ring_renderSingleScaledCell(cell, cache);
                }
                else
                    oam_renderCell(cell);
            }
            else
            {
                int count = *data++, offset = sBufferOffset;
                if (offset <= 511 && count > 0)
                {
                    int ox = cell->offsetX, oy = cell->offsetY;
                    u16* dst = &sBuffer[offset];
                    if (count == 1)
                    {
                        u32 attr0 = data[0], attr1 = data[1];
                        u32 out0 = ((attr0 + oy) & 0xFF) | (attr0 & 0xFC00);
                        u32 out1 = ((attr1 + ox) & 0x1FF) | (attr1 & 0xFE00);
                        *(u32*)dst = out0 | (out1 << 16);
                        dst[2] = data[2];
                        sBufferOffset = offset + 4;
                    }
                    else
                    {
                        int avail = (512 - offset) >> 2;
                        if (count > avail) count = avail;
                        sBufferOffset = offset + (count << 2);
                        while (count-- > 0)
                        {
                            u32 attr0 = *data++, attr1 = *data++;
                            u32 out0 = ((attr0 + oy) & 0xFF) | (attr0 & 0xFC00);
                            u32 out1 = ((attr1 + ox) & 0x1FF) | (attr1 & 0xFE00);
                            *(u32*)dst = out0 | (out1 << 16);
                            dst[2] = *data++;
                            dst += 4;
                        }
                    }
                }
            }
            entry = entry->next;
        }
        return;
    }
    while (entry)
    {
        OamCell* cell = &entry->cell;
        const u16* data = cell->cellData;
        bool32 mirrorFlat = (*(u32*)&cell->scaleX == 0x01000100u &&
                             *(u32*)&cell->affinePa == 0x0000FF00u &&
                             *(u32*)&cell->affinePc == 0x01000000u);
        bool32 scaled = (!mirrorFlat && (*(u32*)&cell->scaleX != 0x01000100u || *(u32*)&cell->affinePa != 0x00000100u));
        if (scaled && data[0] == 1 && (data[1] >> 14) < 3)
        {
            if (!ring_tryRenderCachedBalloon(cell, cache))
                ring_renderSingleScaledCell(cell, cache);
        }
        else if (!scaled)
        {
            int count = *data++, offset = sBufferOffset;
            if (offset <= 511 && count > 0)
            {
                int ox = cell->offsetX, oy = cell->offsetY;
                int avail = (512 - offset) >> 2;
                u16* dst = &sBuffer[offset];
                if (count > avail) count = avail;
                sBufferOffset = offset + (count << 2);
                if (mirrorFlat)
                {
                    while (count-- > 0)
                    {
                        u32 attr0 = *data++, attr1 = *data++;
                        int dx = (int)(attr1 & 0x1FFu);
                        int w = (int)ring_sHalfW[attr0 >> 14][attr1 >> 14] << 1;
                        u32 out0 = ((attr0 + oy) & 0xFF) | (attr0 & 0xFC00);
                        u32 out1;
                        if (dx >= 256) dx -= 512;
                        out1 = ((ox - dx - w) & 0x1FF) | ((attr1 & 0xFE00) ^ 0x1000u);
                        *(u32*)dst = out0 | (out1 << 16);
                        dst[2] = *data++;
                        dst += 4;
                    }
                }
                else
                {
                    while (count-- > 0)
                    {
                        u32 attr0 = *data++, attr1 = *data++;
                        u32 out0 = ((attr0 + oy) & 0xFF) | (attr0 & 0xFC00);
                        u32 out1 = ((attr1 + ox) & 0x1FF) | (attr1 & 0xFE00);
                        *(u32*)dst = out0 | (out1 << 16);
                        dst[2] = *data++;
                        dst += 4;
                    }
                }
            }
        }
        else oam_renderCell(cell);
        entry = entry->next;
    }
}

static void __attribute__((noinline)) ring_renderAllCellsSub(void)
{
    extern u8 gRingMirrorMode;
    BalloonOffsetCache* cache = (BalloonOffsetCache*)ring_balloonOffsetCache;
    OamCellListEntry* entry = sCellListHead;
    bool32 mirror = gRingMirrorMode != 0;
    u32 i;
    for (i = 0; i < 8; i++) cache[i].scaleX = 0;
    while (entry)
    {
        OamCell* cell = &entry->cell;
        const u16* data = cell->cellData;
        int startOffset = sBufferOffset;
        bool32 mirrorFlat = mirror &&
                            (*(u32*)&cell->scaleX == 0x01000100u &&
                             *(u32*)&cell->affinePa == 0x0000FF00u &&
                             *(u32*)&cell->affinePc == 0x01000000u);
        bool32 scaled = (!mirrorFlat && (*(u32*)&cell->scaleX != 0x01000100u || *(u32*)&cell->affinePa != 0x00000100u));
        if (scaled && data[0] == 1 && (data[1] >> 14) < 3)
        {
            /* Queued cells are created only by oam_renderCellData, which
             * initializes their masks to all ones and their bits to zero.
             * Sorting changes links and priority, never these masks. */
            if (!ring_tryRenderCachedBalloon(cell, cache))
                ring_renderSingleScaledCell(cell, cache);
        }
        else if (!scaled)
        {
            int count = *data++, offset = sBufferOffset;
            /* Queued cells have the factory's default masks. Emit flat
             * markers/particles directly, preserving affine matrix words. */
            if (offset <= 511 && count > 0)
            {
                int ox = cell->offsetX, oy = cell->offsetY;
                int avail = (512 - offset) >> 2;
                u16* dst = &sBuffer[offset];
                if (count > avail) count = avail;
                sBufferOffset = offset + (count << 2);
                if (mirrorFlat)
                {
                    while (count-- > 0)
                    {
                        u32 attr0 = *data++, attr1 = *data++;
                        int dx = (int)(attr1 & 0x1FFu);
                        int w = (int)ring_sHalfW[attr0 >> 14][attr1 >> 14] << 1;
                        u32 out0 = ((attr0 + oy) & 0xFF) | (attr0 & 0xFC00);
                        u32 out1;
                        if (dx >= 256) dx -= 512;
                        out1 = ((ox - dx - w) & 0x1FF) | ((attr1 & 0xFE00) ^ 0x1000u);
                        *(u32*)dst = out0 | (out1 << 16);
                        dst[2] = *data++;
                        dst += 4;
                    }
                }
                else
                {
                    while (count-- > 0)
                    {
                        u32 attr0 = *data++, attr1 = *data++;
                        u32 out0 = ((attr0 + oy) & 0xFF) | (attr0 & 0xFC00);
                        u32 out1 = ((attr1 + ox) & 0x1FF) | (attr1 & 0xFE00);
                        *(u32*)dst = out0 | (out1 << 16);
                        dst[2] = *data++;
                        dst += 4;
                    }
                }
            }
        }
        else oam_renderCell(cell);
        ring_applyCellSubpixel(cell, (u16)(u32)entry->prev, startOffset, sBufferOffset);
        entry = entry->next;
    }
}

static void ring_renderAllCells(void)
{
    if (ring_isInRace()) ring_serviceRenderAudio();
    if (!gRingSubpixelEnabled)
        ring_renderAllCellsNoSub();
    else
        ring_renderAllCellsSub();
}
bool32 oam_renderCell(OamCell* cell)
{
    const u16* data = cell->cellData;
    int count, offset = sBufferOffset;
    if (cell->scaleX != 256 || cell->scaleY != 256 || cell->affinePa != 256 || cell->affinePb)
    {
        if (data[0] == 1 && (data[1] >> 14) < 3)
        {
            bool32 res = ring_renderSingleScaledCell(cell, 0);
            if (res == 0 && (cell->attr01Mask != (u32)-1 || cell->attr01Bits || cell->attr2Mask != (u32)-1 || cell->attr2Bits))
            {
                u32 packed = *(u32*)&sBuffer[offset];
                u32 flags = packed & 0x300;
                *(u32*)&sBuffer[offset] = (((packed & cell->attr01Mask) | cell->attr01Bits) & ~0x300) | flags;
                *(u32*)&sBuffer[offset + 2] = (*(u32*)&sBuffer[offset + 2] & cell->attr2Mask) | cell->attr2Bits;
            }
            return res;
        }
        return ring_stockRenderCell(cell);
    }
    if (offset > 511) return -1;
    count = *data++;
    {
        int ox = cell->offsetX, oy = cell->offsetY;
        u32 m01 = cell->attr01Mask, b01 = cell->attr01Bits;
        u32 m2 = cell->attr2Mask, b2 = cell->attr2Bits;
        while (count-- > 0 && offset <= 511)
        {
            u32 attr0 = *data++, attr1 = *data++, attr2 = *data++;
            u32 packed = (((attr0 + oy) & 255) | (attr0 & 0xFF00))
                       | ((((attr1 + ox) & 511) | (attr1 & 0xFE00)) << 16);
            *(u32*)&sBuffer[offset] = ((packed & m01) | b01) & ~0x300;
            sBuffer[offset + 2] = attr2;
            *(u32*)&sBuffer[offset + 2] = (*(u32*)&sBuffer[offset + 2] & m2) | b2;
            offset += 4;
        }
    }
    sBufferOffset = offset;
    return 0;
}
#endif

#else
bool32 oam_renderCell(OamCell* cell)
{
    int offsetX;
    int offsetY;
    int v34;
    int scaleX;
    int scaleY;
    int v37;
    const u16* cellData;
    u16 new_var11;
    int new_var18;
    u32 new_var12;
    u32 new_var17;
    int v3_3;
    const u16* v2;
    int v3;
    int v3_2;
    vu32* v5;
    vu32* v5_2;
    vu32* v5_4;
    vu32* v5_3;
    int v8;
    int v9;
    u32 new_var7;
    int shape;
    int v11;
    int size;
    int halfHeight;
    int v21;
    int v22;
    int v24;
    int halfWidth;
    int v26;
    int new_var16;
    int new_var14;
    int new_var6;
    u32 attr0;
    int new_var5;
    u32 attr2;
    int new_var8;
    int new_var3;
    u32 attr1_2;
    int new_var10;
    u32 attr1_3;
    int attr2_2;
    int new_var13;
    int new_var2;
    int new_var9;
    u16* ptr5;
    unsigned int new_var15;
    int x;
    s16 x2;
    u32 attr1;
    int y;
    int y2;
    int y3;
    int y6;
    int x3;
    s16 y4;
    u32 foo;
    int tmp2;
    u16* new_var4;
    u16 tmp;
    OamCell* new_var;
    v2 = cell->cellData;
    offsetX = cell->offsetX;
    offsetY = cell->offsetY;
    v34 = *(v2++);
    scaleX = cell->scaleX;
    scaleY = cell->scaleY;
    if (sBufferOffset > 511)
    {
        return -1;
    }

    if ((((scaleX == 256) && (scaleY == 256)) && (cell->affinePa == 256)) && (cell->affinePb == 0))
    {
        for (; v34 > 0; v34--)
        {
            if (sBufferOffset > 511)
            {
                return 0;
            }

            attr1 = *(v2++);
            sBuffer[sBufferOffset] = ((attr1 + offsetY) & 0xFF) | (attr1 & 0xFF00);
            attr1 = *(v2++);
            (sBuffer + 1)[sBufferOffset] = ((attr1 + offsetX) & 0x1FF) | (attr1 & 0xFE00);
            ((vu32*)sBuffer)[sBufferOffset / 2] &= cell->attr01Mask;
            ((vu32*)sBuffer)[sBufferOffset / 2] |= cell->attr01Bits;
            ((vu32*)sBuffer)[sBufferOffset / 2] &= ~0x300;
            attr1 = *(v2++);
            (sBuffer + 2)[sBufferOffset] = attr1;
            ((vu32*)(sBuffer + 2))[sBufferOffset / 2] &= cell->attr2Mask;
            ((vu32*)(sBuffer + 2))[sBufferOffset / 2] |= cell->attr2Bits;
            sBufferOffset += 4;
        }
    }
    else
    {
        attr1 = v2[1];
        v8 = (attr1 & 0x1000) ? (-1) : (1);
        v9 = (attr1 & 0x2000) ? (-1) : (1);
        cell->affinePa *= v8;
        cell->affinePb *= v8;
        cell->affinePc *= v9;
        cell->affinePd *= v9;
        v3_3 = oam_bufferCellAffineMtx(cell);
        if (v3_3 < 0)
        {
            return -1;
        }

        if ((scaleX < 256) || (scaleY < 256))
        {
            new_var17 = 768;
        }
        else
        {
            new_var17 = 256;
        }

        for (; v34 > 0; v34--)
        {
            shape = v2[0] >> 14;
            size = v2[1] >> 14;
            if (sBufferOffset > 511)
            {
                return 0;
            }

            attr1 = *(v2++);
            y2 = attr1;
            y2 = y2 & 0xFF;
            v22 = (s8)y2;
            y3 = v22 + sObjHalfHeight[shape][size];
            halfHeight = sObjHalfHeight[shape][size];
            v22 = y3 << 8;
            v22 = Div(v22, scaleY);
            v22 = y2 + (v22 - y3);
            if (new_var17 != 256)
            {
                v22 -= halfHeight;
            }

            y4 = offsetY;
            *(&sBuffer[sBufferOffset]) = ((v22 + y4) & 0xFF) | (attr1 & (~0xFF));
            attr1 = *(v2++);
            y2 = attr1 & 511;
            v22 = (y2 > 0xFF) ? (-(y2 ^ 511)) : (y2);
            y3 = v22 + sObjHalfWidth[shape][size];
            halfHeight = sObjHalfWidth[shape][size];
            v22 = y3 << 8;
            v22 = Div(v22, scaleX);
            v22 = y2 + (v22 - y3);
            if (new_var17 != 256)
            {
                v22 -= halfHeight;
            }

            y4 = offsetX;
            (sBuffer + 1)[sBufferOffset] = (((y4 + v22) & 0x1FF) | ((v3_3 << 9) & 0x3E00)) | (attr1 & 0xC000);
            ((vu32*)sBuffer)[sBufferOffset / 2] &= cell->attr01Mask;
            ((vu32*)sBuffer)[sBufferOffset / 2] |= cell->attr01Bits;
            ((vu32*)sBuffer)[sBufferOffset / 2] &= ~0x300;
            ((vu32*)sBuffer)[sBufferOffset / 2] |= new_var17;
            (sBuffer + 2)[sBufferOffset] = *(v2++);
            ((vu32*)(sBuffer + 2))[sBufferOffset / 2] &= cell->attr2Mask;
            ((vu32*)(sBuffer + 2))[sBufferOffset / 2] |= cell->attr2Bits;
            sBufferOffset += 4;
        }
    }

    return 0;
}
#endif

#ifdef MKSC_RING
/* Keep the queued world-sprite path free of the immediate renderer's large
 * stack-local OamCell. Most Battle objects need no rotation and write directly
 * into their final stable-sort entry. Rotated/UI cells retain the general path. */
static void oam_renderCellDataGeneral(const u16*, Vec2s16*, int, int, int, struc_6*) __attribute__((noinline));
static u16 (*const volatile sLookupSubpixelFn)(const Vec2s16*) = ring_lookupSubpixel;

static void ring_queueWorldCell(const u16* data, Vec2s16* position, int scaleX, int scaleY, struc_6* priority)
    __attribute__((section(".ring_irq"), noinline));
static void ring_queueWorldCell(const u16* data, Vec2s16* position, int scaleX, int scaleY, struc_6* priority)
{
    extern u8 gRingMirrorMode;
    OamCellListEntry* entry;
    OamCell* cell;
    u32 count, attr2;
    int index = sCellListEntryCount;
    if (index < 32)
        entry = &sCellListEntries[index];
    else if (ring_sOamCells && index < 128)
        entry = &ring_sOamCells[index - 32];
    else
        return;
    entry->next = 0;
    if (index) sCellListTail->next = entry;
    else sCellListHead = entry;
    sCellListTail = entry;
    count = data[0];
    attr2 = data[3];
    entry->field8.field0 = priority->field0;
    entry->field8.priority = priority->priority + ((attr2 & 0xC00) << 16);
    if (!scaleX || !scaleY) scaleX = scaleY = 256;
    cell = &entry->cell;
    cell->cellData = data;
    *(u32*)&cell->offsetX = (u16)position->x | ((u32)(u16)position->y << 16);
    if (count != 1)
    {
        cell->attr01Bits = cell->attr2Bits = 0;
        cell->attr01Mask = cell->attr2Mask = -1;
    }
    *(u32*)&cell->affinePa = (u16)(s16)scaleX;
    *(u32*)&cell->affinePc = (u32)(u16)scaleY << 16;
    *(u32*)&cell->scaleX = (u16)scaleX | ((u32)(u16)scaleY << 16);
    sCellListEntryCount = index + 1;
    if (gRingMirrorMode)
    {
        /* Keep floating rank/player markers (4bpp tiles 0x132, 0x134, 0x136)
         * and multiplayer P1-P8 labels (virtual tile 0x3E0..0x3E7, pal < 8) unflipped. */
        u32 tile = attr2 & 0x3FF;
        if (!(count == 1 &&
              (((tile == 0x132 || tile == 0x134 || tile == 0x136) && !(data[1] & 0x2000)) ||
               ((tile - 0x3E0) < 8 && (attr2 >> 12) < 8))))
            *(u32*)&cell->affinePa = (u16)(s16)-scaleX;
    }
    if (gRingSubpixelEnabled)
        entry->prev = (OamCellListEntry*)(u32)sLookupSubpixelFn(position);
}

/* AAPCS: r0=data, r1=px, r2=py, r3=dst, [sp+0]=count (must be > 0). */
static void __attribute__((naked, noinline)) ring_renderFlatCellLoop(
    const u16* data, int px, int py, u16* dst, int count)
{
    asm volatile(
        ".syntax unified\n"
        "push {r4-r7}\n"
        "ldr r4, [sp, #16]\n"      /* r4 = count */
        "1:\n"
        "ldrh r5, [r0, #0]\n"      /* attr0 */
        "adds r7, r5, r2\n"        /* attr0 + py */
        "lsls r7, r7, #24\n"
        "lsrs r7, r7, #24\n"       /* (attr0 + py) & 0xFF */
        "lsrs r5, r5, #10\n"
        "lsls r5, r5, #10\n"       /* attr0 & 0xFC00 */
        "orrs r5, r7\n"            /* out0 */
        "ldrh r6, [r0, #2]\n"      /* attr1 */
        "adds r7, r6, r1\n"        /* attr1 + px */
        "lsls r7, r7, #23\n"
        "lsrs r7, r7, #23\n"       /* (attr1 + px) & 0x1FF */
        "lsrs r6, r6, #9\n"
        "lsls r6, r6, #9\n"        /* attr1 & 0xFE00 */
        "orrs r6, r7\n"            /* out1 */
        "lsls r6, r6, #16\n"
        "orrs r5, r6\n"            /* out0 | (out1 << 16) */
        "str r5, [r3, #0]\n"
        "ldrh r7, [r0, #4]\n"      /* attr2 */
        "strh r7, [r3, #4]\n"
        "adds r0, r0, #6\n"
        "adds r3, r3, #8\n"
        "subs r4, r4, #1\n"
        "bne 1b\n"
        "pop {r4-r7}\n"
        "bx lr\n"
        ".syntax divided\n"
    );
}

static void __attribute__((noinline)) ring_renderFlatCell(const u16* data, Vec2s16* position)
{
    int offset = sBufferOffset;
    int count = *data++;
    if (offset > 511 || count <= 0)
        return;
    if (count == 1)
    {
        u32 a0 = data[0];
        u32 a1 = data[1];
        u32 out0 = (a0 & 0xFC00u) | ((a0 + (u32)position->y) & 0xFFu);
        u32 out1 = (a1 & 0xFE00u) | ((a1 + (u32)position->x) & 0x1FFu);
        u16* dst = &sBuffer[offset];
        *(u32*)dst = out0 | (out1 << 16);
        dst[2] = data[2];
        sBufferOffset = offset + 4;
        return;
    }
    {
        int avail = (512 - offset) >> 2;
        if (count > avail) count = avail;
        sBufferOffset = offset + (count << 2);
        ring_renderFlatCellLoop(data, position->x, position->y, &sBuffer[offset], count);
    }
}

void oam_emitMinimapDot(int x, int y, u16 attr2)
{
    int offset = sBufferOffset;
    u16* dst;
    if (offset > 511)
        return;
    dst = &sBuffer[offset];
    *(u32*)dst = ((u32)y & 0xFFu) | (((u32)x & 0x1FFu) << 16);
    dst[2] = attr2;
    sBufferOffset = offset + 4;
}

void oam_renderCellData(const u16* data, Vec2s16* position, int scaleX, int scaleY, int rotation, struc_6* priority)
{
    if (priority && !rotation)
    {
        ring_queueWorldCell(data, position, scaleX, scaleY, priority);
        return;
    }
    if (!priority && !rotation && ((!scaleX || !scaleY) || (scaleX == 256 && scaleY == 256)))
    {
        ring_renderFlatCell(data, position);
        return;
    }
    oam_renderCellDataGeneral(data, position, scaleX, scaleY, rotation, priority);
}

static void oam_renderCellDataGeneral(const u16* cellData, Vec2s16* position, int scaleX, int scaleY, int rotation, struc_6* a6)
#else
void oam_renderCellData(const u16* cellData, Vec2s16* position, int scaleX, int scaleY, int rotation, struc_6* a6)
#endif
{

    OamCellListEntry* v12;
    OamCellListEntry* v13;
    OamCellListEntry* v14;
    struc_6* v16;
    OamCell* cell;
    OamCell v20;

    if (!a6)
    {
        cell = &v20;
        cell->cellData = cellData;
        cell->offsetX = position->x;
        cell->offsetY = position->y;
        cell->attr01Bits = 0;
        cell->attr01Mask = -1;
        cell->attr2Bits = 0;
        cell->attr2Mask = -1;
        if (!scaleX || !scaleY)
        {
            scaleY = 256;
            scaleX = 256;
        }
#ifdef MKSC_RING
        if (!rotation)
        {
            cell->affinePa = scaleX;
            cell->affinePb = 0;
            cell->affinePc = 0;
            cell->affinePd = scaleY;
        }
        else
#endif
        {
        cell->affinePa = scaleX * math_cos(rotation) / 0x8000;
        cell->affinePb = scaleX * math_sin(rotation) / 0x8000;
        cell->affinePc = -scaleY * math_sin(rotation) / 0x8000;
        cell->affinePd = scaleY * math_cos(rotation) / 0x8000;
        }
        cell->scaleX = scaleX;
        cell->scaleY = scaleY;
        oam_300218C = 1;
        oam_renderCell(cell);
        oam_300218C = 0;
        return;
    }
    if (sCellListEntryCount <= OAM_CELL_LAST)
    {
#ifdef MKSC_RING
        /* Keep the original fast IWRAM slots. Only overflow cells need the
         * frame-heap allocation; sorting and rendering follow the same links. */
        v12 = sCellListEntryCount < 32 ? &sCellListEntries[sCellListEntryCount]
             : &ring_sOamCells[sCellListEntryCount - 32];
#else
        v12 = &OAM_CELL_ENTRIES[sCellListEntryCount];
#endif
        v13 = sCellListHead;
        if (!v13)
        {
#ifdef MKSC_RING
            sCellListTail = v12;
            sCellListHead = v12;
#else
            sCellListTail = &OAM_CELL_ENTRIES[sCellListEntryCount];
            sCellListHead = &OAM_CELL_ENTRIES[sCellListEntryCount];
#endif
            v12->prev = v13;
            v12->next = v13;
        }
        else
        {
            v14 = sCellListTail;
            v14->next = v12;
            v12->prev = v14;
            v12->next = 0;
            sCellListTail = v12;
        }
#ifdef MKSC_RING
        if (gRingSubpixelEnabled)
            v12->prev = (OamCellListEntry*)(u32)ring_lookupSubpixel(position);
        v16 = &v12->field8;
#else
        v16 = &OAM_CELL_ENTRIES[sCellListEntryCount].field8;
#endif
        v16->field0 = a6->field0;
        v16->priority = a6->priority;
        v16->priority += ((cellData[3] & 0xC00) << 16);
#ifdef MKSC_RING
        cell = &v12->cell;
#else
        cell = &OAM_CELL_ENTRIES[sCellListEntryCount].cell;
#endif
        cell->cellData = cellData;
        cell->offsetX = position->x;
        cell->offsetY = position->y;
        cell->attr01Bits = 0;
        cell->attr01Mask = -1;
        cell->attr2Bits = 0;
        cell->attr2Mask = -1;
        if (!scaleX || !scaleY)
        {
            scaleY = 256;
            scaleX = 256;
        }
#ifdef MKSC_RING
        if (!rotation)
        {
            cell->affinePa = scaleX;
            cell->affinePb = 0;
            cell->affinePc = 0;
            cell->affinePd = scaleY;
        }
        else
#endif
        {
        cell->affinePa = scaleX * math_cos(rotation) / 0x8000;
        cell->affinePb = scaleX * math_sin(rotation) / 0x8000;
        cell->affinePc = -scaleY * math_sin(rotation) / 0x8000;
        cell->affinePd = scaleY * math_cos(rotation) / 0x8000;
        }
        cell->scaleX = scaleX;
        cell->scaleY = scaleY;
        sCellListEntryCount++;
    }
}

#ifdef MKSC_RING
static OamCellListEntry* ring_mergeCellLists(OamCellListEntry* left, OamCellListEntry* right)
    __attribute__((section(".ring_irq"), noinline));
static OamCellListEntry* ring_mergeCellLists(OamCellListEntry* left, OamCellListEntry* right)
{
    OamCellListEntry* head;
    OamCellListEntry** tail = &head;
    if (!left) return right;
    if (!right) return left;
    {
        s32 lp = left->field8.priority;
        s32 rp = right->field8.priority;
        for (;;)
        {
            if (lp > rp || (lp == rp && left->field8.field0 > right->field8.field0))
            {
                *tail = right;
                tail = &right->next;
                right = right->next;
                if (!right) { *tail = left; return head; }
                rp = right->field8.priority;
            }
            else
            {
                *tail = left;
                tail = &left->next;
                left = left->next;
                if (!left) { *tail = right; return head; }
                lp = left->field8.priority;
            }
        }
    }
}

OamCellListEntry* oam_sortCellsByPriority(OamCellListEntry* listEntry)
{
    OamCellListEntry* pending[7];
    OamCellListEntry* cur;
    OamCellListEntry* result;
    int i;
    if (!listEntry || !listEntry->next)
        return listEntry;
    for (i = 0; i < 7; i++)
        pending[i] = 0;
    while (listEntry)
    {
        OamCellListEntry* runTail = listEntry;
        OamCellListEntry* next = runTail->next;
        s32 prevP = runTail->field8.priority;
        cur = runTail;
        while (next)
        {
            s32 nextP = next->field8.priority;
            if (prevP > nextP || (prevP == nextP && runTail->field8.field0 > next->field8.field0))
                break;
            runTail = next;
            prevP = nextP;
            next = next->next;
        }
        if (runTail == cur && next)
        {
            listEntry = next->next;
            next->next = cur;
            cur->next = 0;
            cur = next;
        }
        else
        {
            listEntry = next;
            runTail->next = 0;
        }
        for (i = 0; i < 6 && pending[i]; i++)
        {
            cur = ring_mergeCellLists(pending[i], cur);
            pending[i] = 0;
        }
        pending[i] = cur;
    }
    result = 0;
    for (i = 0; i < 7; i++)
    {
        if (pending[i])
            result = result ? ring_mergeCellLists(pending[i], result) : pending[i];
    }
    return result;
}
#else
OamCellListEntry* oam_sortCellsByPriority(OamCellListEntry* listEntry)
{
    OamCellListEntry* fast;
    OamCellListEntry* midpoint;
    OamCellListEntry* rightHead;
    OamCellListEntry* left;
    OamCellListEntry* unused;
    OamCellListEntry* right;
    OamCellListEntry* tail;
    OamCellListEntry merged;
    if ((!listEntry) || (!listEntry->next))
    {
        return listEntry;
    }

    midpoint = listEntry;
    fast = midpoint->next;
    while (fast)
    {
        fast = fast->next;
        if (!fast)
        {
            break;
        }

        midpoint = midpoint->next;
        fast = fast->next;
    }

    rightHead = midpoint->next;
    midpoint->next = 0;
    left = oam_sortCellsByPriority(listEntry);
    right = oam_sortCellsByPriority(rightHead);
    tail = &merged;
    while (left && right)
    {
        if ((left->field8.priority > right->field8.priority) ||
            ((left->field8.priority == right->field8.priority) && (left->field8.field0 > right->field8.field0)))
        {
            tail->next = right;
            tail = right;
            right = right->next;
        }
        else
        {
            tail->next = left;
            tail = left;
            left = left->next;
        }
    }

    if (!left)
    {
        rightHead = right;
        tail->next = rightHead;
    }
    else
    {
        tail->next = left;
    }

    return merged.next;
}
#endif

void oam_init(void)
{
    int i;
    u32* ptr;

    CpuFastFill(0, (void*)OAM, OAM_SIZE);
    sBufferOffset = 0;
#ifdef MKSC_RING
    {
        extern bool32 ring_needsLargeSpriteQueue(void);
        if (ring_needsLargeSpriteQueue()) ring_allocateSpriteQueue();
    }
    for (i = 0; i < 8; i++) ring_balloonAffineIndex[i] = 255;
    {
        extern u8 ring_affineHash[64];
        u32* ah = (u32*)ring_affineHash;
        int k;
        for (k = 0; k < 16; k++) ah[k] = 0xFFFFFFFFu;
    }
#endif
    sNextAffineId = 0;
    i = 0;
    while (i < sizeof(sBuffer) / 4)
    {
        ptr = (u32*)sBuffer;
        ptr[i++] = 0x200;
        ptr[i++] = 0;
    }
    sCellListHead = sCellListTail = 0;
    sCellListEntryCount = 0;
    oam_802FE4C(1);
    oam_300218C = 0;
}

void oam_update(void)
{
    if (!oam_3002188 || !sCopyDisabled)
        return;
    oam_300218C = 1;
    sCellListHead = oam_sortCellsByPriority(sCellListHead);
    oam_renderAllCells();
    sCopyDisabled = 0;
    oam_300218C = 0;
}

void oam_reset(void)
{
    int i;
    u32* ptr;

#ifdef MKSC_RING
    /* A heavy frame (e.g. 8P Battle or a ring exchange) can span a video frame.
     * Keep a list under construction until oam_update has published it; VBlank
     * must not reset its allocator between selecting a cell and filling it. */
    if (sCopyDisabled)
        return;
#endif

    if (!oam_3002188 || oam_300218C)
        return;

    sBufferOffset = 0;
#ifdef MKSC_RING
    {
        extern void ringSettings_refreshSpriteLod(void);
        ringSettings_refreshSpriteLod();
    }
    if (gRingSubpixelEnabled)
        ring_resetSubpixel();
    ((u32*)ring_balloonAffineIndex)[0] = 0xFFFFFFFFu;
    ((u32*)ring_balloonAffineIndex)[1] = 0xFFFFFFFFu;
    {
        extern u8 ring_affineHash[64];
        u32* ah = (u32*)ring_affineHash;
        int k;
        for (k = 0; k < 16; k++) ah[k] = 0xFFFFFFFFu;
    }
#endif
    sNextAffineId = 0;
    sCellListHead = 0;
    sCellListTail = 0;
    sCellListEntryCount = 0;
    i = 0;
#ifdef MKSC_RING
    /* Hide the same 128 objects without changing their tile/matrix words.
     * Eight stores per iteration avoid a branch for every single object. */
    while (i < sizeof(sBuffer) / 4)
    {
        u32* objects = (u32*)sBuffer + i;
        objects[0] = objects[2] = objects[4] = objects[6] = 0x200;
        objects[8] = objects[10] = objects[12] = objects[14] = 0x200;
        i += 16;
    }
#else
    while (i < sizeof(sBuffer) / 4)
    {
        ((u32*)sBuffer)[i] = 0x200;
        i += 2;
    }
#endif
    sCopyDisabled = 1;
}

void oam_dmaCopyToHw(void)
{
    if (!sCopyDisabled)
    {
#ifdef MKSC_RING
        extern void ring_pollUartInVblank(void);
        u32 offset;
        for (offset = 0; offset < sizeof(sBuffer); offset += 256)
        {
            DmaCopy32(0, (const u8*)sBuffer + offset, (u8*)OAM + offset, 256);
            ring_pollUartInVblank();
        }
        if (gRingSubpixelEnabled)
        {
            for (offset = 0; offset < sizeof(sSubpixelBuffer); offset += 256)
            {
                DmaCopy32(0, (const u8*)sSubpixelBuffer + offset, (u8*)0x04FFF800 + offset, 256);
                ring_pollUartInVblank();
            }
            sSubpixelWasActive = 1;
        }
        else if (sSubpixelWasActive)
        {
            DMA_FILL(0, 0, (void*)0x04FFF800, sizeof(sSubpixelBuffer), 32);
            ring_pollUartInVblank();
            sSubpixelWasActive = 0;
        }
#else
        DmaCopy32(0, sBuffer, (void*)OAM, sizeof(sBuffer));
#endif
    }
}

void oam_cpuCopyToHw(void)
{
    if (!sCopyDisabled)
    {
        CpuCopy32(sBuffer, (void*)OAM, sizeof(sBuffer));
#ifdef MKSC_RING
        if (gRingSubpixelEnabled)
        {
            CpuCopy32(sSubpixelBuffer, (void*)0x04FFF800, sizeof(sSubpixelBuffer));
            sSubpixelWasActive = 1;
        }
        else if (sSubpixelWasActive)
        {
            CpuFastFill(0, (void*)0x04FFF800, sizeof(sSubpixelBuffer));
            sSubpixelWasActive = 0;
        }
#endif
    }
}
void oam_renderMipmapCellDataUniform(const OamMipmapCellData* cellData, Vec2s16* position, int scale, struc_6* a4)
{
#ifdef MKSC_RING
    extern u8 gRingForceFullResSprites;
    if (gRingForceFullResSprites)
    {
        oam_renderCellData(cellData->level0Data, position, scale >> cellData->level0Shift,
                           scale >> cellData->level0Shift, 0, a4);
        return;
    }
#endif
    if (scale <= 511)
        oam_renderCellData(cellData->level0Data, position, scale >> cellData->level0Shift,
                           scale >> cellData->level0Shift, 0, a4);
    else if (scale <= 1023)
        oam_renderCellData(cellData->level1Data, position, scale >> cellData->level1Shift,
                           scale >> cellData->level1Shift, 0, a4);
    else if (scale <= 2047)
        oam_renderCellData(cellData->level2Data, position, scale >> cellData->level2Shift,
                           scale >> cellData->level2Shift, 0, a4);
    else
        oam_renderCellData(cellData->level3Data, position, scale >> cellData->level3Shift,
                           scale >> cellData->level3Shift, 0, a4);
}

void oam_renderMipmapCellData(const OamMipmapCellData* cellData, Vec2s16* position, int mipmapScale, int scaleX,
                              int scaleY, int rotation, struc_6* a7)
{
#ifdef MKSC_RING
    extern u8 gRingForceFullResSprites;
    if (gRingForceFullResSprites)
    {
        oam_renderCellData(cellData->level0Data, position, scaleX >> cellData->level0Shift,
                           scaleY >> cellData->level0Shift, rotation, a7);
        return;
    }
#endif
    if (mipmapScale <= 511)
        oam_renderCellData(cellData->level0Data, position, scaleX >> cellData->level0Shift,
                           scaleY >> cellData->level0Shift, rotation, a7);
    else if (mipmapScale <= 1023)
        oam_renderCellData(cellData->level1Data, position, scaleX >> cellData->level1Shift,
                           scaleY >> cellData->level1Shift, rotation, a7);
    else if (mipmapScale <= 2047)
        oam_renderCellData(cellData->level2Data, position, scaleX >> cellData->level2Shift,
                           scaleY >> cellData->level2Shift, rotation, a7);
    else
        oam_renderCellData(cellData->level3Data, position, scaleX >> cellData->level3Shift,
                           scaleY >> cellData->level3Shift, rotation, a7);
}

void oam_renderCellDataSimple(const u16* cellData, int x, int y, int scale, struc_6* a6)
{
    Vec2s16 a2;
    x <<= 16;
    y <<= 16;
    *(u32*)&a2 = ((u32)x >> 16) | y;

    oam_renderCellData(cellData, &a2, scale, scale, 0, a6);
}

bool32 sub_802FF58(Vec2s16* a1, s16 a2)
{
    if ((u16)(a1->x + 64) > 0x170 || a1->y < 0 || a1->y > 224 || a2 <= 127 || a2 > 4096)
        return 0;
    else
        return 1;
}

#ifdef MKSC_RING
u16* oam_ringBuffer(void)
{
    return sBuffer;
}
unsigned oam_ringObjectCount(void)
{
    return sBufferOffset >> 2;
}
#endif
