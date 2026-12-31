#include "common.h"
#ifdef MKSC_RING
#include "ringLink.h"
#include "palette.h"
#include "libunk/irq.h"
#include "dmaQueue.h"
#include "ringSessionState.h"
#include "ringIdentityArt.h"

extern u16* oam_ringBuffer(void);
extern unsigned oam_ringObjectCount(void);

/* Virtual tile IDs occur only in freshly built identity cells. Native kart
 * bases are 0x200,0x240,...,0x3C0 and their texture slots stay untouched. */
static int identityIndex(u32 attr2)
{
    unsigned tag = (attr2 & 1023) - 0x3E0;
    if (tag >= 32 || attr2 >> 12 >= 8) return -1;
    return (int)tag;
}

u16 ring_identityBackupHud[8][64] __attribute__((aligned(4)));
u16 ring_identityBackupDots[8][32] __attribute__((aligned(4)));
u16 ring_identityTiles[32];
u16 ring_identityOldTiles[32];
u32 ring_identityResident[16];

static inline unsigned identityTileCount(unsigned index)
{
    return index < 8 ? 4 : index < 16 ? 8 : index < 24 ? 4 : 2;
}

static inline u16* identityBackupPtr(unsigned index)
{
    if (index < 8) return ring_identityBackupMarkers[index];
    if (index < 16) return ring_identityBackupBalloons[index - 8];
    if (index < 24) return ring_identityBackupHud[index - 16];
    return ring_identityBackupDots[index - 24];
}

static void restoreTiles(u32 mask, const u16* offsets)
{
    unsigned index;
    for (index = 0; mask; index++, mask >>= 1)
        if (mask & 1)
        {
            DmaCopy32(3, identityBackupPtr(index), (void*)(OBJ_VRAM0 + offsets[index] * 32), identityTileCount(index) * 32);
            ring_pollUartInVblank();
        }
}

void ring_restoreIdentityTiles(void)
{
    u16 ime;
    if (!ring_identityAllocated && !ring_identityPendingRestore) return;
    if ((REG_IE & IRQ_MASK_VBLANK) && REG_VCOUNT < 160) VBlankIntrWait();
    ime = REG_IME; REG_IME = 0;
    {
        vu16* oam = (vu16*)OAM;
        u16* original = pltt_getBuffer(PLTT_BUFFER_OBJ);
        unsigned object, color;
        for (object = 0; object < 128; object++)
            if ((oam[object * 4] & 0x2000) && oam[object * 4 + 2] >> 12 < 8) oam[object * 4] = 0x200;
        for (color = 1; color <= 15; color++) ((vu16*)OBJ_PLTT)[color * 16] = original[color * 16];
        pltt_setDirtyFlag(TRUE);
    }
    restoreTiles(ring_identityPendingRestore, ring_identityOldTiles);
    restoreTiles(ring_identityAllocated & ~ring_identityPendingUpload, ring_identityTiles);
    ring_identityAllocated = ring_identityPendingRestore = ring_identityPendingUpload = 0;
    REG_IME = ime;
}

/* A cached atlas costs no copying on stable frames. Predict only the pending
 * transfers when deciding whether a late publication still fits in VBlank. */
u32 ring_identityPublicationCost(void)
{
    u32 mask = ring_identityPendingUpload, cycles = 0;
    unsigned index;
    for (index = 0; mask; index++, mask >>= 1)
        if (mask & 1) cycles += identityTileCount(index) * 192;
    mask = ring_identityPendingRestore;
    for (index = 0; mask; index++, mask >>= 1)
        if (mask & 1) cycles += identityTileCount(index) * 96;
    return cycles;
}

static void markTiles(u32* used, unsigned first, unsigned count)
{
    unsigned end;
    if (first >= 512 || !count) return;
    end = first + count;
    if (end > 512) end = 512;
    while (first < end)
    {
        unsigned word = first >> 5, limit = (word + 1) * 32;
        u32 bits = ~0U << (first & 31);
        if (limit > end) { limit = end; bits &= ~0U >> ((32 - end) & 31); }
        used[word] |= bits;
        first = limit;
    }
}

/* Stable frames only check for a native object/animation claiming a cache
 * tile. The full allocation pass is reserved for actual cache misses. */
static int intersectsResident(unsigned first, unsigned count)
{
    unsigned end;
    if (first >= 512 || !count) return FALSE;
    end = first + count;
    if (end > 512) end = 512;
    while (first < end)
    {
        unsigned word = first >> 5, limit = (word + 1) * 32;
        u32 bits = ~0U << (first & 31);
        if (limit > end) { limit = end; bits &= ~0U >> ((32 - end) & 31); }
        if (ring_identityResident[word] & bits) return TRUE;
        first = limit;
    }
    return FALSE;
}

static void patchIdentityObjects(u16* oam, unsigned count)
{
    unsigned object;
    for (object = 0; object < count; object++)
    {
        u16* cell = oam + object * 4;
        int identity = identityIndex(cell[2]);
        if (identity < 0 || (cell[0] & 0x300) == 0x200) continue;
        if (!(ring_identityAllocated & (1 << identity))) { cell[0] = 0x200; continue; }
        cell[0] |= 0x2000;
        cell[2] = (cell[2] & ~1023) | ring_identityTiles[identity];
    }
}

/* Prepare the finished OAM list in the game thread. Only a real cache miss
 * enters the larger allocator and its temporary bitmap. */
static const u8 widths[3][4] = {{1,2,4,8},{2,4,4,8},{1,1,2,4}};
static const u8 heights[3][4] = {{1,2,4,8},{1,1,2,4},{2,4,4,8}};

static void prepareIdentityCache(u16* oam, unsigned objects, u32 wanted) __attribute__((noinline));
static void prepareIdentityCache(u16* oam, unsigned objects, u32 wanted)
{
    u32 used[16], needed = 0, native8 = 0;
    DmaQueueEntry* dma;
    unsigned object, index;
    int cursor = 512;
    ring_identitySlowPrepares++;
    for (index = 0; index < 16; index++) used[index] = 0;
    for (object = 0; object < objects; object++)
    {
        u16* cell = oam + object * 4;
        u32 attr0 = cell[0], attr1 = cell[1], attr2 = cell[2];
        unsigned shape, size, count;
        int identity;
        if ((attr0 & 0x300) == 0x200) continue;
        identity = identityIndex(attr2);
        if (identity >= 0) { needed |= 1 << identity; continue; }
        if (attr0 & 0x2000) native8++;
        shape = attr0 >> 14; size = attr1 >> 14;
        if (shape >= 3) continue;
        count = widths[shape][size] * heights[shape][size];
        if (attr0 & 0x2000) count *= 2;
        markTiles(used, attr2 & 1023, count);
    }
    if (!needed && !ring_identityAllocated) return;
    ring_identityNative8bpp += native8;
    /* A native animation can DMA into an unused sprite slot before it is
     * drawn. Invalidate that cache entry too, preserving the new native art. */
    dma = (DmaQueueEntry*)dmaq_getVBlankDmaQueue()->list.head;
    while (dma)
    {
        u32 address = (u32)dma->dst, count = dma->config & 0xFFFF;
        u32 bytes = (count ? count : 65536) << ((dma->config & (DMA_32BIT << 16)) ? 2 : 1);
        if (address < OBJ_VRAM1 && address + bytes > OBJ_VRAM0)
        {
            u32 start = address < OBJ_VRAM0 ? OBJ_VRAM0 : address;
            u32 end = address + bytes;
            if (end > OBJ_VRAM1) end = OBJ_VRAM1;
            markTiles(used, (start - OBJ_VRAM0) / 32, (end - OBJ_VRAM0 + 31) / 32 - (start - OBJ_VRAM0) / 32);
        }
        dma = (DmaQueueEntry*)dma->link.next;
    }
    for (index = 0; index < 32; index++)
    {
        unsigned tile, count;
        u32 bits;
        if (!(ring_identityAllocated & (1U << index))) continue;
        tile = ring_identityTiles[index]; count = identityTileCount(index);
        bits = ((1U << count) - 1) << (tile & 31);
        if (used[tile >> 5] & bits)
        {
            ring_identityPendingRestore |= 1U << index;
            ring_identityOldTiles[index] = tile;
            ring_identityAllocated &= ~(1U << index);
        }
        else used[tile >> 5] |= bits;
    }
    for (index = 0; index < 32; index++)
    {
        unsigned count = identityTileCount(index);
        u32 bits;
        if (!needed || !(wanted & (1U << index)) || (ring_identityAllocated & (1U << index))) continue;
        cursor = (cursor - count) & ~(count - 1);
        while (cursor >= 0)
        {
            bits = ((1U << count) - 1) << (cursor & 31);
            if (!(used[cursor >> 5] & bits)) break;
            cursor -= count;
        }
        if (cursor < 0) { ring_identityOverflows++; continue; }
        ring_identityTiles[index] = cursor;
        ring_identityAllocated |= 1U << index;
        ring_identityPendingUpload |= 1U << index;
        used[cursor >> 5] |= bits;
    }
    ring_identityFirstTile = 512;
    for (index = 0; index < 16; index++) ring_identityResident[index] = 0;
    for (index = 0; index < 32; index++)
        if (ring_identityAllocated & (1U << index))
        {
            if (ring_identityTiles[index] < ring_identityFirstTile) ring_identityFirstTile = ring_identityTiles[index];
            markTiles(ring_identityResident, ring_identityTiles[index], identityTileCount(index));
        }
    patchIdentityObjects(oam, objects);
}

/* Keep the DMA walk out of the sprite loop's register set. */
static int identityDmaCollision(void) __attribute__((noinline));
static int identityDmaCollision(void)
{
    DmaQueueEntry* dma = (DmaQueueEntry*)dmaq_getVBlankDmaQueue()->list.head;
    u32 firstAddr = OBJ_VRAM0 + ring_identityFirstTile * 32;
    while (dma)
    {
        u32 address = (u32)dma->dst, count = dma->config & 0xFFFF;
        u32 bytes = (count ? count : 65536) << ((dma->config & (DMA_32BIT << 16)) ? 2 : 1);
        if (address < OBJ_VRAM1 && address + bytes > firstAddr)
        {
            u32 start = address < firstAddr ? firstAddr : address;
            u32 end = address + bytes;
            if (end > OBJ_VRAM1) end = OBJ_VRAM1;
            if (intersectsResident((start - OBJ_VRAM0) / 32, (end - OBJ_VRAM0 + 31) / 32 - (start - OBJ_VRAM0) / 32)) return TRUE;
        }
        dma = (DmaQueueEntry*)dma->link.next;
    }
    return FALSE;
}

/* Keep the native width/height table lookup and resident bitmap check out of
 * the hot per-object loop so Thumb keeps loop invariants in registers. */
static int checkNativeTileCollision(u32 attr0, u32 attr1, u32 tile) __attribute__((noinline));
static int checkNativeTileCollision(u32 attr0, u32 attr1, u32 tile)
{
    unsigned shape = attr0 >> 14, count;
    if (shape >= 3) return FALSE;
    count = widths[shape][attr1 >> 14] * heights[shape][attr1 >> 14];
    if (attr0 & 0x2000) { count *= 2; ring_identityNative8bpp++; }
    return intersectsResident(tile, count);
}

/* A rare native tile claim restarts allocation. Undo only objects patched in
 * this pass, so even a future native 8-bpp object is never mistaken for ours. */
static void unpatchIdentityList(u16* oam, const u8* list, unsigned count) __attribute__((noinline));
static void unpatchIdentityList(u16* oam, const u8* list, unsigned count)
{
    unsigned i;
    for (i = 0; i < count; i++)
    {
        u16* cell = oam + list[i] * 4;
        unsigned shape = cell[0] >> 14, size = cell[1] >> 14, player = cell[2] >> 12;
        unsigned tag = shape == 1 ? 0x3E0 : (shape == 0 && size == 1) ? 0x3E8 : shape == 2 ? 0x3F0 : 0x3F8;
        cell[0] &= ~0x2000;
        cell[2] = (cell[2] & ~1023) | (tag + player);
    }
}

/* Register-tight Thumb scanner for the stable-frame identity pass.
 * Runs from zero-waitstate IWRAM (.ring_irq) with exact size-aware bounds
 * against firstTile (r3) so non-overlapping native 4bpp sprites never exit
 * to checkNativeTileCollision.
 * AAPCS: r0=oam, r1=start, r2=objects, r3=firstTile,
 *        [sp+0]=tiles, [sp+4]=patchedIdx, [sp+8]=patchedCount.
 * Returns:
 *   0  = finished all objects cleanly
 *  >0  = (object + 1) needing checkNativeTileCollision
 *  -1  = patchedIdx full (48), caller must unpatch and run slow path */
static int __attribute__((section(".ring_irq"), naked, noinline)) ring_scanAndPatchIdentityThumb(
    u16* oam, unsigned start, unsigned objects, u32 firstTile,
    const u16* tiles, u8* patchedIdx, unsigned* patchedCount)
{
    asm volatile(
        ".syntax unified\n"
        "cmp r1, r2\n"
        "bhs 8f\n"
        "push {r4-r7, lr}\n"       /* +20 */
        "mov r4, r8\n"
        "mov r5, r9\n"
        "mov r6, r10\n"
        "mov r7, r11\n"
        "push {r4-r7}\n"           /* +16 (total +36) */
        "mov r12, r1\n"            /* r12 = object = start */
        "lsls r4, r1, #3\n"
        "adds r0, r0, r4\n"        /* r0 = cell = oam + start*4 */
        "lsls r2, r2, #3\n"
        "subs r2, r2, r4\n"
        "adds r1, r0, r2\n"        /* r1 = end = oam + objects*4 */
        "ldr r2, [sp, #36]\n"      /* r2 = tiles */
        "ldr r4, [sp, #40]\n"
        "mov r11, r4\n"            /* r11 = patchedIdx */
        "ldr r4, [sp, #44]\n"
        "ldr r4, [r4, #0]\n"
        "mov r10, r4\n"            /* r10 = *patchedCount */
        "movs r4, #0x3e\n"
        "lsls r4, r4, #4\n"
        "mov r8, r4\n"             /* r8 = 0x3E0 */
        "movs r4, #0x20\n"
        "lsls r4, r4, #8\n"
        "mov r9, r4\n"             /* r9 = 0x2000 */
        "1:\n"
        "ldrh r4, [r0, #0]\n"      /* attr0 */
        "lsls r7, r4, #22\n"
        "lsrs r7, r7, #30\n"
        "cmp r7, #2\n"
        "beq 4f\n"                 /* hidden (0x200) */
        "ldrh r5, [r0, #4]\n"      /* attr2 */
        "lsls r6, r5, #22\n"
        "lsrs r6, r6, #22\n"       /* tile = attr2 & 1023 */
        "lsrs r7, r6, #9\n"
        "bne 2f\n"                 /* tile >= 512 */
        "mov r7, r9\n"
        "tst r4, r7\n"
        "bne 5f\n"                 /* native 8bpp -> check */
        "cmp r6, r3\n"
        "bhs 5f\n"                 /* tile >= firstTile -> check */
        "subs r7, r3, r6\n"        /* diff = firstTile - tile (> 0) */
        "cmp r7, #64\n"
        "bhs 4f\n"                 /* diff >= 64 -> safe even for 64x64 */
        "ldrh r5, [r0, #2]\n"      /* attr1 */
        "lsrs r5, r5, #14\n"       /* size = 0..3 */
        "cmp r5, #3\n"
        "beq 5f\n"                 /* 64x64 with diff < 64 -> check */
        "cmp r7, #16\n"
        "bhs 4f\n"                 /* diff >= 16 and size <= 2 -> safe */
        "cmp r5, #2\n"
        "beq 5f\n"                 /* 32x32 with diff < 16 -> check */
        "cmp r7, #4\n"
        "bhs 4f\n"                 /* diff >= 4 and size <= 1 -> safe */
        "cmp r5, #1\n"
        "beq 5f\n"                 /* 16x16 with diff < 4 -> check */
        "cmp r7, #2\n"
        "bhs 4f\n"                 /* diff >= 2 and size == 0 -> safe */
        "5:\n"
        "mov r0, r12\n"
        "adds r0, r0, #1\n"        /* return object + 1 */
        "b 7f\n"
        "2:\n"
        "mov r7, r8\n"
        "subs r6, r6, r7\n"        /* tag = tile - 0x3E0 */
        "cmp r6, #31\n"
        "bhi 4f\n"
        "lsrs r7, r5, #12\n"
        "cmp r7, #7\n"
        "bhi 4f\n"
        "mov r7, r10\n"
        "cmp r7, #63\n"
        "bhi 6f\n"                 /* overflow */
        "mov r7, r9\n"
        "orrs r4, r7\n"
        "strh r4, [r0, #0]\n"      /* cell[0] = attr0 | 0x2000 */
        "lsls r6, r6, #1\n"
        "ldrh r7, [r2, r6]\n"      /* tiles[identity] */
        "lsrs r5, r5, #10\n"
        "lsls r5, r5, #10\n"
        "orrs r5, r7\n"
        "strh r5, [r0, #4]\n"      /* cell[2] = (attr2 & ~1023) | tiles[id] */
        "mov r7, r10\n"
        "mov r4, r11\n"
        "mov r6, r12\n"
        "strb r6, [r4, r7]\n"      /* patchedIdx[patchedCount++] = object */
        "adds r7, r7, #1\n"
        "mov r10, r7\n"
        "4:\n"
        "mov r7, r12\n"
        "adds r7, r7, #1\n"
        "mov r12, r7\n"
        "adds r0, r0, #8\n"
        "cmp r0, r1\n"
        "bne 1b\n"
        "movs r0, #0\n"
        "b 7f\n"
        "6:\n"
        "movs r0, #1\n"
        "rsbs r0, r0, #0\n"        /* return -1 */
        "7:\n"
        "ldr r4, [sp, #44]\n"
        "mov r5, r10\n"
        "str r5, [r4, #0]\n"
        "pop {r4-r7}\n"
        "mov r8, r4\n"
        "mov r9, r5\n"
        "mov r10, r6\n"
        "mov r11, r7\n"
        "pop {r4-r7, pc}\n"
        "8:\n"
        "movs r0, #0\n"
        "bx lr\n"
        ".syntax divided\n"
    );
}

void ring_prepareIdentityGraphics(void)
{
    u16* oam;
    unsigned object, objects;
    u32 wanted;
    if (!ring_showRaceIdentity()) return;
    oam = oam_ringBuffer(); objects = oam_ringObjectCount();
    wanted = ring_identityWanted();
    if (ring_identityAllocated == wanted && !ring_identityPendingUpload && !ring_identityPendingRestore &&
        (!dmaq_getVBlankDmaQueue()->list.head || !identityDmaCollision()))
    {
        u8 patchedIdx[64];
        unsigned patchedCount = 0;
        unsigned firstTile = ring_identityFirstTile;
        unsigned pos = 0;
        while (pos < objects)
        {
            int status = ring_scanAndPatchIdentityThumb(oam, pos, objects, firstTile, ring_identityTiles, patchedIdx, &patchedCount);
            if (status == 0)
                return;
            if (status < 0)
            {
                if (patchedCount) unpatchIdentityList(oam, patchedIdx, patchedCount);
                prepareIdentityCache(oam, objects, wanted);
                return;
            }
            object = (unsigned)(status - 1);
            {
                u16* cell = oam + object * 4;
                if (checkNativeTileCollision(cell[0], cell[1], cell[2] & 1023))
                {
                    if (patchedCount) unpatchIdentityList(oam, patchedIdx, patchedCount);
                    prepareIdentityCache(oam, objects, wanted);
                    return;
                }
            }
            pos = object + 1;
        }
        return;
    }
    prepareIdentityCache(oam, objects, wanted);
}

void ring_beginIdentityPublication(void)
{
    u32 started = REG_VCOUNT, elapsed;
    restoreTiles(ring_identityPendingRestore, ring_identityOldTiles);
    ring_identityPendingRestore = 0;
    elapsed = REG_VCOUNT;
    if (elapsed < started) elapsed += 228;
    elapsed -= started;
    if (elapsed > ring_identityRestoreLines) ring_identityRestoreLines = elapsed;
}

void ring_publishIdentityPalette(void)
{
    static const u16 colors[8] = {31,992,1023,31775,31744,543,32736,20500};
    extern u8 ring_identityPalettePatched;
    u32 mask = ring_identityPendingUpload, index, started, elapsed;
    vu16* palette;
    if (!ring_showRaceIdentity())
    {
        if (ring_identityPalettePatched)
        {
            ring_identityPalettePatched = 0;
            pltt_setDirtyFlag(TRUE);
        }
        ring_publishNativeMenuPalette();
        return;
    }
    started = REG_VCOUNT;
    for (index = 0; mask; index++, mask >>= 1)
        if (mask & 1)
        {
            u32 bytes = identityTileCount(index) * 32;
            ring_identityUploads++;
            void* target = (void*)(OBJ_VRAM0 + ring_identityTiles[index] * 32);
            DmaCopy32(3, target, identityBackupPtr(index), bytes);
            DmaCopy32(3, sIdentityArt[index], target, bytes);
            ring_pollUartInVblank();
        }
    ring_identityPendingUpload = 0;
    palette = (vu16*)OBJ_PLTT;
    /* Nonzero multiples of 16 are opaque for these 8-bpp sprites, and remain
     * transparent for every native 4-bpp sprite. Wheel/kart colors stay native. */
    {
        extern u8 ring_colorProfile;
        extern u16 ring_mapColor(u16 rgb555);
        extern u16 ring_identityMappedColors[8];
        extern u16 ring_identityMappedOutlines[6];
        extern u8 ring_identityMappedProfile;
        /* Battle world balloon shaded crescents/knots for P2..P7 (~55% of each
         * body color). P1 uses the native 16x16 world balloon palette in OBJ
         * bank 4 directly; P8 and the label shadow share black at 160. */
        static const u8 outlineSlots[6] = {144, 176, 192, 208, 224, 240};
        static const u16 outlines[6] = {0x0200, 0x01D2, 0x4410, 0x4040, 0x00D2, 0x45E0};
        u8 profileKey = (u8)(ring_colorProfile + 1);
        if (ring_identityMappedProfile != profileKey)
        {
            for (index = 0; index < 8; index++) ring_identityMappedColors[index] = ring_mapColor(colors[index]);
            for (index = 0; index < 6; index++) ring_identityMappedOutlines[index] = ring_mapColor(outlines[index]);
            ring_identityMappedProfile = profileKey;
        }
        for (index = 0; index < 8; index++) palette[(index + 1) * 16] = ring_identityMappedColors[index];
        for (index = 0; index < 6; index++) palette[outlineSlots[index]] = ring_identityMappedOutlines[index];
        palette[160] = 0;
    }
    ring_identityPalettePatched = 1;
    elapsed = REG_VCOUNT;
    if (elapsed < started) elapsed += 228;
    elapsed -= started;
    if (elapsed > ring_identityPublishLines) ring_identityPublishLines = elapsed;
}
#endif
