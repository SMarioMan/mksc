#include "common.h"
#ifdef MKSC_RING
#include "gba/gba.h"
#include "ringGhostArchive.h"

s32 ringGhost_trackToDense(u8 trackId)
{
    if (trackId >= 4u && trackId <= 23u)
        return (s32)(trackId - 4u);
    if (trackId >= 32u && trackId <= 51u)
        return (s32)(20u + (trackId - 32u));
    return -1;
}

u8 ringGhost_denseToTrack(u8 dense)
{
    if (dense < 20u)
        return (u8)(4u + dense);
    if (dense < 40u)
        return (u8)(32u + (dense - 20u));
    return 0xFFu;
}

u32 ringGhost_denseToBucket(u8 dense)
{
    if (dense < 20u)
        return (u32)dense >> 1;
    if (dense < 40u)
        return (u32)(dense - 20u) >> 1;
    return 0u;
}

u32 ringGhost_vslotToBucket(u8 slot)
{
    if (slot >= RING_GHOST_VSLOT_BASE && slot < RING_GHOST_VSLOT_BASE + RING_GHOST_MAX_TRACKS)
        return ringGhost_denseToBucket((u8)(slot - RING_GHOST_VSLOT_BASE));
    return (u32)slot;
}

/* Freestanding fast 2-way hash LZSS compressor over the full 4 KiB window.
 * Token format:
 *   1 flag byte (8 items, MSB-first):
 *     bit = 0: 1 literal byte
 *     bit = 1: 2-byte backref:
 *       b0 = ((len - 3) << 4) | ((dist - 1) >> 8)
 *       b1 = (dist - 1) & 0xFF
 *     where len in 3..18 and dist in 1..4096. */
static inline u32 lzHash3(const u8* p)
{
    return ((((u32)p[0] * 131u) ^ ((u32)p[1] * 17u) ^ ((u32)p[2] << 2)) + (u32)p[2]) & 511u;
}

/* 5 KiB chained hash table for LZSS (head[512] + prev[2048]) placed in the
 * unused slice 0x02026C00..0x02027FFF of stock gTempBuffer (disjoint from
 * RING_GHOST_BANNER_BUF 0x02025400..0x02026BFF and RING_GHOST_CODEC_BUF 0x02028400..0x020293FF). */
#ifdef HOST_GHOST_TEST
static u16 sHostLzHead[512];
static u16 sHostLzPrev[2048];
#define RING_GHOST_LZ_HEAD sHostLzHead
#define RING_GHOST_LZ_PREV sHostLzPrev
#else
#define RING_GHOST_LZ_HEAD ((u16*)0x02026C00)
#define RING_GHOST_LZ_PREV ((u16*)0x02027000)
#endif

u32 ringGhost_compress(const u8* src, u32 srcLen, u8* dst, u32 dstCap)
{
    u16* head = RING_GHOST_LZ_HEAD;
    u16* prev = RING_GHOST_LZ_PREV;
    u32 sp = 0;
    u32 dp = 0;
    u32 i;

    for (i = 0; i < 512u; i++)
        head[i] = 0xFFFFu;

    while (sp < srcLen)
    {
        u32 flagPos = dp++;
        u8 flags = 0;
        u32 bit;
        if (dp > dstCap)
            return 0;

        for (bit = 0; bit < 8u && sp < srcLen; bit++)
        {
            u32 bestLen = 0;
            u32 bestDist = 0;
            u32 maxLen = srcLen - sp;

            if (maxLen > 18u)
                maxLen = 18u;

            if (maxLen >= 3u)
            {
                u32 h = lzHash3(src + sp);
                u32 c, pos;
                u32 steps = 0;

                /* Local short distances catch zero runs and 3-byte tuple repeats immediately. */
                for (c = 1u; c <= 4u && c <= sp; c++)
                {
                    pos = sp - c;
                    if (src[pos] == src[sp] && src[pos + 1u] == src[sp + 1u] && src[pos + 2u] == src[sp + 2u])
                    {
                        u32 l = 3u;
                        while (l < maxLen && src[pos + l] == src[sp + l])
                            l++;
                        if (l > bestLen)
                        {
                            bestLen = l;
                            bestDist = c;
                            if (bestLen == maxLen)
                                break;
                        }
                    }
                }

                /* Walk up to 16 entries in the 512-bucket hash chain across the full 2 KiB+ window. */
                pos = head[h];
                while (bestLen < maxLen && pos != 0xFFFFu && steps < 16u)
                {
                    u32 dist = sp - pos;
                    if (dist < 1u || dist > 2048u)
                        break;
                    if (src[pos] == src[sp] && src[pos + 1u] == src[sp + 1u] && src[pos + 2u] == src[sp + 2u])
                    {
                        u32 l = 3u;
                        while (l < maxLen && src[pos + l] == src[sp + l])
                            l++;
                        if (l > bestLen)
                        {
                            bestLen = l;
                            bestDist = dist;
                        }
                    }
                    pos = prev[pos & 2047u];
                    steps++;
                }
            }

            if (bestLen >= 3u)
            {
                u32 encDist = bestDist - 1u;
                u32 step;
                if (dp + 2u > dstCap)
                    return 0;
                flags |= (u8)(0x80u >> bit);
                dst[dp++] = (u8)(((bestLen - 3u) << 4) | ((encDist >> 8) & 0x0Fu));
                dst[dp++] = (u8)(encDist & 0xFFu);
                for (step = 0; step < bestLen; step++)
                {
                    u32 p = sp + step;
                    if (p + 3u <= srcLen)
                    {
                        u32 h = lzHash3(src + p);
                        prev[p & 2047u] = head[h];
                        head[h] = (u16)p;
                    }
                }
                sp += bestLen;
            }
            else
            {
                if (dp + 1u > dstCap)
                    return 0;
                if (sp + 3u <= srcLen)
                {
                    u32 h = lzHash3(src + sp);
                    prev[sp & 2047u] = head[h];
                    head[h] = (u16)sp;
                }
                dst[dp++] = src[sp++];
            }
        }
        dst[flagPos] = flags;
    }
    return dp;
}

/* Codec 1: MKSC 3-byte Ghost Tuple-Palette + Tuple-Backref codec.
 * Wire layout:
 *   [0..31]                : raw 32-byte MKSC ghost header (enables <1us loadPrefix)
 *   [32]                   : palCount (0..15)
 *   [33..33+2*palCount-1]  : palCount little-endian u16 input words (top frequency)
 *   [33+2*palCount..]      : token stream:
 *     0x00..0xEF: idx=(tok>>4) in 0..14, d=(tok&0xF):
 *       d in 1..15 -> 1 byte:  (pal[idx], d)
 *       d == 0     -> 2 bytes: (pal[idx], nextByte)
 *     0xF2 -> 4 bytes: literal 3-byte tuple (lo, hi, dur)
 *     0xF3 -> 3 bytes: tuple backref b0=((tlen-3)<<4)|(tdist>>8), b1=(tdist&0xFF)
 *                      where tlen in 3..18 tuples, tdist+1 in 1..4096 tuples back
 *     0xF0 -> end (writes (0,0,0xFF) + zero tail + zero footer)
 *     0xF1 -> end + 2-byte footer (src[4086..4087]) */
static inline u32 tupleHash3(const u8* p)
{
    u32 a = (u32)p[0] ^ ((u32)p[1] << 3) ^ ((u32)p[2] << 6);
    u32 b = (u32)p[3] ^ ((u32)p[4] << 4) ^ ((u32)p[5] << 7);
    u32 c = (u32)p[6] ^ ((u32)p[7] << 5) ^ ((u32)p[8] << 2);
    return (a * 13u + b * 29u + c * 53u) & 63u;
}

u32 ringGhost_compressTuple(const u8* src, u32 srcLen, u8* dst, u32 dstCap)
{
    extern u32 ring_ewramScratch[128];
    u16* uniqW = (u16*)&ring_ewramScratch[0];
    u16* uniqC = (u16*)&ring_ewramScratch[16];
    u16* tHead = (u16*)&ring_ewramScratch[32];
    u16 pal[15];
    u32 nUniq = 0;
    u32 palCount = 0;
    u32 pos = 32u;
    u32 numTuples = 0;
    u32 dp, t, k;

    if (srcLen != 4088u || dstCap < 36u)
        return 0;

    /* Validate strict MKSC tuple format (0xFF terminator + pure zero tail). */
    while (pos + 3u <= 4086u)
    {
        if (src[pos + 2u] == 0xFFu)
            break;
        pos += 3u;
        numTuples++;
    }
    if (pos + 3u > 4086u || src[pos + 2u] != 0xFFu || src[pos] != 0u || src[pos + 1u] != 0u)
        return 0;
    for (k = pos + 3u; k < 4086u; k++)
    {
        if (src[k] != 0u)
            return 0;
    }

    /* Count frequencies of 16-bit input words across all tuples. */
    for (t = 0; t < numTuples; t++)
    {
        const u8* tp = src + 32u + t * 3u;
        u16 w = (u16)(tp[0] | ((u16)tp[1] << 8));
        u32 found = 0;
        for (k = 0; k < nUniq; k++)
        {
            if (uniqW[k] == w)
            {
                uniqC[k]++;
                found = 1;
                break;
            }
        }
        if (!found && nUniq < 32u)
        {
            uniqW[nUniq] = w;
            uniqC[nUniq] = 1u;
            nUniq++;
        }
    }

    /* Select top 15 most frequent input words for the 4-bit palette. */
    palCount = nUniq < 15u ? nUniq : 15u;
    for (k = 0; k < palCount; k++)
    {
        u32 best = k;
        u32 j;
        for (j = k + 1u; j < nUniq; j++)
        {
            if (uniqC[j] > uniqC[best])
                best = j;
        }
        if (best != k)
        {
            u16 tw = uniqW[k], tc = uniqC[k];
            uniqW[k] = uniqW[best]; uniqC[k] = uniqC[best];
            uniqW[best] = tw; uniqC[best] = tc;
        }
        pal[k] = uniqW[k];
    }

    if (33u + palCount * 2u + 3u > dstCap)
        return 0;

    for (k = 0; k < 32u; k++)
        dst[k] = src[k];
    dst[32] = (u8)palCount;
    dp = 33u;
    for (k = 0; k < palCount; k++)
    {
        dst[dp++] = (u8)(pal[k] & 0xFFu);
        dst[dp++] = (u8)(pal[k] >> 8);
    }

    for (k = 0; k < 64u; k++)
        tHead[k] = 0xFFFFu;

    t = 0;
    while (t < numTuples)
    {
        const u8* tp = src + 32u + t * 3u;
        u32 bestLen = 0;
        u32 bestDist = 0;

        /* Check 3-tuple backref (saves space whenever 3+ tuples cost >3 bytes). */
        if (t + 3u <= numTuples)
        {
            u32 h = tupleHash3(tp);
            u32 maxT = numTuples - t;
            u32 cand[3];
            u32 nc = 0;
            if (maxT > 18u)
                maxT = 18u;
            if (t >= 1u) cand[nc++] = t - 1u;
            if (t >= 2u) cand[nc++] = t - 2u;
            if (tHead[h] != 0xFFFFu) cand[nc++] = tHead[h];

            for (k = 0; k < nc; k++)
            {
                u32 prevT = cand[k];
                u32 dist = t - prevT;
                if (dist >= 1u && dist <= 4096u)
                {
                    const u8* pp = src + 32u + prevT * 3u;
                    u32 l = 0;
                    while (l < maxT &&
                           pp[l * 3u] == tp[l * 3u] &&
                           pp[l * 3u + 1u] == tp[l * 3u + 1u] &&
                           pp[l * 3u + 2u] == tp[l * 3u + 2u])
                    {
                        l++;
                    }
                    if (l > bestLen)
                    {
                        bestLen = l;
                        bestDist = dist;
                    }
                }
            }
        }

        if (bestLen >= 4u)
        {
            u32 encD = bestDist - 1u;
            if (dp + 3u > dstCap)
                return 0;
            dst[dp++] = 0xF3u;
            dst[dp++] = (u8)(((bestLen - 3u) << 4) | ((encD >> 8) & 0x0Fu));
            dst[dp++] = (u8)(encD & 0xFFu);
            for (k = 0; k < bestLen; k++)
            {
                if (t + k + 3u <= numTuples)
                    tHead[tupleHash3(src + 32u + (t + k) * 3u)] = (u16)(t + k);
            }
            t += bestLen;
            continue;
        }

        if (t + 3u <= numTuples)
            tHead[tupleHash3(tp)] = (u16)t;

        {
            u16 w = (u16)(tp[0] | ((u16)tp[1] << 8));
            u8 dur = tp[2];
            u32 idx = 15u;
            for (k = 0; k < palCount; k++)
            {
                if (pal[k] == w)
                {
                    idx = k;
                    break;
                }
            }
            if (idx < 15u)
            {
                if (dur >= 1u && dur <= 15u)
                {
                    if (dp + 1u > dstCap)
                        return 0;
                    dst[dp++] = (u8)((idx << 4) | dur);
                }
                else
                {
                    if (dp + 2u > dstCap)
                        return 0;
                    dst[dp++] = (u8)(idx << 4);
                    dst[dp++] = dur;
                }
            }
            else
            {
                if (dp + 4u > dstCap)
                    return 0;
                dst[dp++] = 0xF2u;
                dst[dp++] = tp[0];
                dst[dp++] = tp[1];
                dst[dp++] = dur;
            }
        }
        t++;
    }

    if (src[4086] == 0u && src[4087] == 0u)
    {
        if (dp + 1u > dstCap)
            return 0;
        dst[dp++] = 0xF0u;
    }
    else
    {
        if (dp + 3u > dstCap)
            return 0;
        dst[dp++] = 0xF1u;
        dst[dp++] = src[4086];
        dst[dp++] = src[4087];
    }
    return dp;
}

u32 ringGhost_decompressTuple(const u8* src, u32 srcLen, u8* dst, u32 dstCap)
{
    u16 pal[15];
    u32 palCount, sp, dp, k;

    if (dstCap < 4088u || srcLen < 34u)
        return 0;

    for (k = 0; k < 32u; k++)
        dst[k] = src[k];

    palCount = src[32];
    if (palCount > 15u || 33u + palCount * 2u >= srcLen)
        return 0;
    sp = 33u;
    for (k = 0; k < palCount; k++)
    {
        pal[k] = (u16)(src[sp] | ((u16)src[sp + 1u] << 8));
        sp += 2u;
    }

    dp = 32u;
    while (sp < srcLen)
    {
        u8 tok = src[sp++];
        if ((tok & 0xF0u) != 0xF0u)
        {
            u32 idx = (u32)(tok >> 4);
            u8 dur = (u8)(tok & 0x0Fu);
            if (idx >= palCount)
                return 0;
            if (dur == 0u)
            {
                if (sp >= srcLen)
                    return 0;
                dur = src[sp++];
            }
            if (dp + 3u > 4086u)
                return 0;
            dst[dp++] = (u8)(pal[idx] & 0xFFu);
            dst[dp++] = (u8)(pal[idx] >> 8);
            dst[dp++] = dur;
        }
        else if (tok == 0xF2u)
        {
            if (sp + 3u > srcLen || dp + 3u > 4086u)
                return 0;
            dst[dp++] = src[sp++];
            dst[dp++] = src[sp++];
            dst[dp++] = src[sp++];
        }
        else if (tok == 0xF3u)
        {
            u8 b0, b1;
            u32 tlen, tdist, bytes;
            if (sp + 2u > srcLen)
                return 0;
            b0 = src[sp++];
            b1 = src[sp++];
            tlen = ((u32)(b0 >> 4)) + 3u;
            tdist = ((((u32)(b0 & 0x0Fu)) << 8) | (u32)b1) + 1u;
            bytes = tlen * 3u;
            if (tdist * 3u > dp - 32u || dp + bytes > 4086u)
                return 0;
            for (k = 0; k < bytes; k++)
            {
                dst[dp] = dst[dp - tdist * 3u];
                dp++;
            }
        }
        else if (tok == 0xF0u || tok == 0xF1u)
        {
            if (dp + 3u > 4086u)
                return 0;
            dst[dp++] = 0u;
            dst[dp++] = 0u;
            dst[dp++] = 0xFFu;
            while (dp < 4086u)
                dst[dp++] = 0u;
            if (tok == 0xF1u)
            {
                if (sp + 2u > srcLen)
                    return 0;
                dst[4086] = src[sp++];
                dst[4087] = src[sp++];
            }
            else
            {
                dst[4086] = 0u;
                dst[4087] = 0u;
            }
            return 4088u;
        }
        else
        {
            return 0;
        }
    }
    return 0;
}

u32 ringGhost_decompress(const u8* src, u32 srcLen, u8* dst, u32 dstCap)
{
    u32 sp = 0;
    u32 dp = 0;

    while (sp < srcLen && dp < dstCap)
    {
        u8 flags = src[sp++];
        u32 bit;
        for (bit = 0; bit < 8 && sp < srcLen && dp < dstCap; bit++)
        {
            if (flags & (0x80u >> bit))
            {
                u8 b0, b1;
                u32 len, dist, k;
                if (sp + 2u > srcLen)
                    return 0;
                b0 = src[sp++];
                b1 = src[sp++];
                len = ((u32)(b0 >> 4)) + 3u;
                dist = ((((u32)(b0 & 0x0Fu)) << 8) | (u32)b1) + 1u;
                if (dist > dp || dp + len > dstCap)
                    return 0;
                for (k = 0; k < len; k++)
                {
                    dst[dp] = dst[dp - dist];
                    dp++;
                }
            }
            else
            {
                dst[dp++] = src[sp++];
            }
        }
    }
    return dp;
}

/* Decompress only the first prefixLen bytes cleanly, even when a backref
 * token straddles prefixLen. Used by sub_805C680 to fetch the exact 32-byte
 * stock ghost header in microseconds without decompressing all 4 KiB. */
u32 ringGhost_decompressPrefix(const u8* src, u32 srcLen, u8* dst, u32 prefixLen)
{
    u32 sp = 0;
    u32 dp = 0;

    while (sp < srcLen && dp < prefixLen)
    {
        u8 flags = src[sp++];
        u32 bit;
        for (bit = 0; bit < 8 && sp < srcLen && dp < prefixLen; bit++)
        {
            if (flags & (0x80u >> bit))
            {
                u8 b0, b1;
                u32 len, dist, k;
                if (sp + 2u > srcLen)
                    return 0;
                b0 = src[sp++];
                b1 = src[sp++];
                len = ((u32)(b0 >> 4)) + 3u;
                dist = ((((u32)(b0 & 0x0Fu)) << 8) | (u32)b1) + 1u;
                if (dist > dp)
                    return 0;
                for (k = 0; k < len && dp < prefixLen; k++)
                {
                    dst[dp] = dst[dp - dist];
                    dp++;
                }
            }
            else
            {
                dst[dp++] = src[sp++];
            }
        }
    }
    return dp;
}

static RingGhostPackHeader* packHeader(u8* sectorBuf)
{
    return (RingGhostPackHeader*)(sectorBuf + RING_GHOST_LOG_HDR_SIZE);
}

static const RingGhostPackHeader* packHeaderConst(const u8* sectorBuf)
{
    return (const RingGhostPackHeader*)(sectorBuf + RING_GHOST_LOG_HDR_SIZE);
}

void ringGhost_initSector(u8* sectorBuf, u16 recordId)
{
    RingGhostPackHeader* hdr;
    u32 i;
    for (i = 0; i < RING_GHOST_SECTOR_SIZE; i++)
        sectorBuf[i] = 0;
    /* MKSC 8-byte sector log header: checksum@0, seq@2, gen@4, recordId@6 */
    sectorBuf[6] = (u8)(recordId & 0xFFu);
    sectorBuf[7] = (u8)(recordId >> 8);
    hdr = packHeader(sectorBuf);
    hdr->magic = RING_GHOST_ARCHIVE_MAGIC;
    hdr->version = RING_GHOST_ARCHIVE_VER;
    hdr->entryCount = 0;
    hdr->dataEnd = (u16)RING_GHOST_DATA_START;
    hdr->reserved = 0;
    hdr->mkscGhostVer = RING_GHOST_MKSC_VER;
}

bool32 ringGhost_isArchiveSector(const u8* sectorBuf)
{
    const RingGhostPackHeader* hdr = packHeaderConst(sectorBuf);
    return hdr->magic == RING_GHOST_ARCHIVE_MAGIC &&
           hdr->version == RING_GHOST_ARCHIVE_VER &&
           hdr->mkscGhostVer == RING_GHOST_MKSC_VER &&
           hdr->entryCount <= RING_GHOST_MAX_PER_SECTOR &&
           hdr->dataEnd >= RING_GHOST_DATA_START &&
           hdr->dataEnd <= RING_GHOST_SECTOR_SIZE;
}

u32 ringGhost_count(const u8* sectorBuf)
{
    if (!ringGhost_isArchiveSector(sectorBuf))
        return 0;
    return packHeaderConst(sectorBuf)->entryCount;
}

s32 ringGhost_findTrack(const u8* sectorBuf, u8 trackId)
{
    const RingGhostPackHeader* hdr;
    u32 i;
    if (!ringGhost_isArchiveSector(sectorBuf))
        return -1;
    hdr = packHeaderConst(sectorBuf);
    for (i = 0; i < hdr->entryCount; i++)
    {
        if (hdr->entries[i].trackId == trackId)
            return (s32)i;
    }
    return -1;
}

bool32 ringGhost_remove(u8* sectorBuf, u8 trackId)
{
    RingGhostPackHeader* hdr;
    s32 idx;
    u32 removeOff, removeLen, tailStart, i;

    if (!ringGhost_isArchiveSector(sectorBuf))
        return FALSE;
    idx = ringGhost_findTrack(sectorBuf, trackId);
    if (idx < 0)
        return FALSE;

    hdr = packHeader(sectorBuf);
    removeOff = hdr->entries[idx].offset;
    removeLen = hdr->entries[idx].compSize;
    tailStart = removeOff + removeLen;
    if (tailStart <= hdr->dataEnd && hdr->dataEnd <= RING_GHOST_SECTOR_SIZE)
    {
        for (i = tailStart; i < hdr->dataEnd; i++)
            sectorBuf[i - removeLen] = sectorBuf[i];
        hdr->dataEnd = (u16)(hdr->dataEnd - removeLen);
    }
    for (i = (u32)idx + 1u; i < hdr->entryCount; i++)
    {
        hdr->entries[i - 1u] = hdr->entries[i];
        if (hdr->entries[i - 1u].offset >= tailStart)
            hdr->entries[i - 1u].offset = (u16)(hdr->entries[i - 1u].offset - removeLen);
    }
    hdr->entryCount--;
    return TRUE;
}

/* Dedicated 4 KiB codec staging buffer at the top of stock gTempBuffer
 * (0x02025400..0x020293FF), disjoint from RING_GHOST_TEMP_BUF (0x02022400),
 * RING_GHOST_CACHE_BUF (0x02023400), RING_GHOST_BANNER_BUF (0x02025400..0x02026BFF),
 * and RING_GHOST_LZ_HEAD/PREV (0x02026C00..0x02027FFF). */
#ifdef HOST_GHOST_TEST
static u8 sHostCodecBuf[4096];
#define RING_GHOST_CODEC_BUF sHostCodecBuf
#else
#define RING_GHOST_CODEC_BUF ((u8*)0x02028400)
#endif

bool32 ringGhost_store(u8* sectorBuf, u8 trackId, u8 charId, u32 totalFrames,
                       const u8* ghostData, u32 ghostLen)
{
    RingGhostPackHeader* hdr;
    u32 freeBytes, compSize, tupleLen;
    u16 origTag;
    u8 slot;
    u8* dst;
    u8* codecBuf = RING_GHOST_CODEC_BUF;

    if (!ringGhost_isArchiveSector(sectorBuf) || ghostLen == 0 || ghostLen > 4088u)
        return FALSE;

    hdr = packHeader(sectorBuf);
    if (hdr->entryCount >= RING_GHOST_MAX_PER_SECTOR)
        return FALSE;
    if (hdr->dataEnd < RING_GHOST_DATA_START || hdr->dataEnd >= RING_GHOST_SECTOR_SIZE)
        return FALSE;

    freeBytes = RING_GHOST_SECTOR_SIZE - hdr->dataEnd;
    dst = sectorBuf + hdr->dataEnd;
    compSize = 0u;
    origTag = 0u;

    /* Stage 1: MKSC 3-byte Tuple-Palette codec into codecBuf (preserving raw 32-byte header). */
    tupleLen = ringGhost_compressTuple(ghostData, ghostLen, codecBuf, 4088u);
    if (tupleLen > 32u)
    {
        /* Stage 2: Try LZSS over the Tuple-Palette token body [32..tupleLen-1].
         * Wire layout: [0..31] raw header, [32..33] u16 tupleBodyLen, [34..] LZSS body. */
        u32 bodyLen = tupleLen - 32u;
        u32 lzCap = (freeBytes > 34u) ? (freeBytes - 34u) : 0u;
        u32 lzLen = (lzCap > 0u) ? ringGhost_compress(codecBuf + 32u, bodyLen, dst + 34u, lzCap) : 0u;
        if (lzLen > 0u && 34u + lzLen < tupleLen && 34u + lzLen <= freeBytes)
        {
            u32 k;
            for (k = 0; k < 32u; k++)
                dst[k] = codecBuf[k];
            dst[32] = (u8)(bodyLen & 0xFFu);
            dst[33] = (u8)(bodyLen >> 8);
            compSize = 34u + lzLen;
            origTag = (u16)(ghostLen | RING_GHOST_CODEC_TUPLE | RING_GHOST_CODEC_TUPLE_LZ);
        }
        else if (tupleLen <= freeBytes)
        {
            u32 k;
            for (k = 0; k < tupleLen; k++)
                dst[k] = codecBuf[k];
            compSize = tupleLen;
            origTag = (u16)(ghostLen | RING_GHOST_CODEC_TUPLE);
        }
        else
        {
            /* Valid MKSC tuple stream exceeded freeBytes even after Tuple+LZSS;
             * raw LZSS over 4088 uncompressed bytes will not fit either. */
            return FALSE;
        }
    }

    if (compSize == 0u)
    {
        compSize = ringGhost_compress(ghostData, ghostLen, dst, freeBytes);
        if (compSize == 0u || hdr->dataEnd + compSize > RING_GHOST_SECTOR_SIZE)
            return FALSE;
        origTag = (u16)ghostLen;
    }

    slot = hdr->entryCount++;
    hdr->entries[slot].trackId = trackId;
    hdr->entries[slot].charId = charId;
    hdr->entries[slot].compSize = (u16)compSize;
    hdr->entries[slot].offset = hdr->dataEnd;
    hdr->entries[slot].origSize = origTag;
    hdr->entries[slot].totalFrames = totalFrames;
    hdr->dataEnd = (u16)(hdr->dataEnd + compSize);
    return TRUE;
}

bool32 ringGhost_upsert(u8* sectorBuf, u8 trackId, u8 charId, u32 totalFrames,
                        const u8* ghostData, u32 ghostLen)
{
    if (!ringGhost_isArchiveSector(sectorBuf))
        return FALSE;
    ringGhost_remove(sectorBuf, trackId);
    return ringGhost_store(sectorBuf, trackId, charId, totalFrames, ghostData, ghostLen);
}

u32 ringGhost_load(const u8* sectorBuf, u8 trackId, u8* outBuf, u32 outCap)
{
    const RingGhostPackHeader* hdr;
    s32 idx;
    const RingGhostEntry* e;
    u32 origLen;
    if (!ringGhost_isArchiveSector(sectorBuf))
        return 0;
    idx = ringGhost_findTrack(sectorBuf, trackId);
    if (idx < 0)
        return 0;
    hdr = packHeaderConst(sectorBuf);
    e = &hdr->entries[idx];
    origLen = (u32)(e->origSize & RING_GHOST_ORIG_MASK);
    if (origLen > outCap || (u32)e->offset + (u32)e->compSize > RING_GHOST_SECTOR_SIZE)
        return 0;
    if ((e->origSize & (RING_GHOST_CODEC_TUPLE | RING_GHOST_CODEC_TUPLE_LZ)) ==
        (RING_GHOST_CODEC_TUPLE | RING_GHOST_CODEC_TUPLE_LZ))
    {
        const u8* src = sectorBuf + e->offset;
        u8* codecBuf = RING_GHOST_CODEC_BUF;
        u32 bodyLen, decLen, k;
        if (e->compSize <= 34u)
            return 0;
        bodyLen = (u32)src[32] | ((u32)src[33] << 8);
        if (bodyLen == 0u || 32u + bodyLen > 4088u)
            return 0;
        for (k = 0; k < 32u; k++)
            codecBuf[k] = src[k];
        decLen = ringGhost_decompress(src + 34u, (u32)e->compSize - 34u, codecBuf + 32u, bodyLen);
        if (decLen != bodyLen)
            return 0;
        return ringGhost_decompressTuple(codecBuf, 32u + bodyLen, outBuf, origLen);
    }
    if (e->origSize & RING_GHOST_CODEC_TUPLE)
        return ringGhost_decompressTuple(sectorBuf + e->offset, e->compSize, outBuf, origLen);
    return ringGhost_decompress(sectorBuf + e->offset, e->compSize, outBuf, origLen);
}

u32 ringGhost_loadPrefix(const u8* sectorBuf, u8 trackId, u8* outBuf, u32 prefixLen)
{
    const RingGhostPackHeader* hdr;
    s32 idx;
    const RingGhostEntry* e;
    u32 origLen;
    if (!ringGhost_isArchiveSector(sectorBuf))
        return 0;
    idx = ringGhost_findTrack(sectorBuf, trackId);
    if (idx < 0)
        return 0;
    hdr = packHeaderConst(sectorBuf);
    e = &hdr->entries[idx];
    origLen = (u32)(e->origSize & RING_GHOST_ORIG_MASK);
    if (prefixLen > origLen || (u32)e->offset + (u32)e->compSize > RING_GHOST_SECTOR_SIZE)
        return 0;
    if (e->origSize & RING_GHOST_CODEC_TUPLE)
    {
        if (prefixLen <= 32u && (u32)e->compSize >= prefixLen)
        {
            u32 i;
            for (i = 0; i < prefixLen; i++)
                outBuf[i] = sectorBuf[e->offset + i];
            return prefixLen;
        }
        return 0;
    }
    return ringGhost_decompressPrefix(sectorBuf + e->offset, e->compSize, outBuf, prefixLen);
}

void ringGhost_finalizeSectorChecksum(u8* sectorBuf)
{
    u32 i;
    u16 sum = 0;
    for (i = 2; i < RING_GHOST_SECTOR_SIZE; i += 2)
    {
        u16 w = (u16)(sectorBuf[i] | ((u16)sectorBuf[i + 1] << 8));
        sum = (u16)(sum + w);
    }
    sum ^= 0x2CB4u;
    sectorBuf[0] = (u8)(sum & 0xFFu);
    sectorBuf[1] = (u8)(sum >> 8);
}

/* 3x6 bold-top pixel digits matching MKSC's _080B3424 ghost count pill font
 * (tile 15 "10" uses exact same 3x6 glyphs in color 0x5 on 0xE background). */
static const u8 sGhostDigit3x6[10][6] = {
    { 7, 7, 5, 5, 5, 7 }, /* 0 */
    { 3, 3, 1, 1, 1, 1 }, /* 1 */
    { 7, 7, 1, 7, 4, 7 }, /* 2 */
    { 7, 7, 1, 7, 1, 7 }, /* 3 */
    { 5, 5, 5, 7, 1, 1 }, /* 4 */
    { 7, 7, 4, 7, 1, 7 }, /* 5 */
    { 7, 7, 4, 7, 5, 7 }, /* 6 */
    { 7, 7, 1, 1, 1, 1 }, /* 7 */
    { 7, 7, 5, 7, 5, 7 }, /* 8 */
    { 7, 7, 5, 7, 1, 7 }, /* 9 */
};

static void setTilePx4bpp(u8* tile, u32 x, u32 y, u8 color)
{
    u32 idx = (y << 2) | (x >> 1);
    if (x & 1u)
        tile[idx] = (u8)((tile[idx] & 0x0Fu) | ((color & 0x0Fu) << 4));
    else
        tile[idx] = (u8)((tile[idx] & 0xF0u) | (color & 0x0Fu));
}

static void drawDigit3x6(u8* tile, u32 x0, u32 digit, u8 fg, u8 bg)
{
    u32 r, c;
    for (r = 0; r < 6u; r++)
    {
        u8 bits = sGhostDigit3x6[digit][r];
        for (c = 0; c < 3u; c++)
            setTilePx4bpp(tile, x0 + c, r + 1u, (bits & (4u >> c)) ? fg : bg);
    }
}

void ringGhost_prepareCountTilesEx(u8* tilesBuf, u32 personalCount, u32 maxPersonal, u32 friendCount)
{
    u32 i, x, y, maxTens;
    u8* tile0 = tilesBuf;
    u8* tile1 = tilesBuf + 32u;
    u8* tile2 = tilesBuf + 64u;
    u8* tile3 = tilesBuf + 96u;
    u8* tile4 = tilesBuf + 128u;

    if (maxPersonal != 40u)
        maxPersonal = 20u;
    if (personalCount > maxPersonal)
        personalCount = maxPersonal;
    if (friendCount > RING_GHOST_MAX_TRADED)
        friendCount = RING_GHOST_MAX_TRADED;

    /* 1. Personal numerator (Tile 0): reuse stock tiles 0, 6..15 for 0..10;
     *    synthesize crisp 2-digit 11..40 matching Tile 15 ("10") style. */
    if (personalCount >= 1u && personalCount <= 10u)
    {
        const u8* src = tilesBuf + ((personalCount + 5u) << 5);
        for (i = 0; i < 32u; i++)
            tile0[i] = src[i];
    }
    else if (personalCount >= 11u)
    {
        u32 tens = 1u;
        u32 ones;
        if (personalCount >= 40u) tens = 4u;
        else if (personalCount >= 30u) tens = 3u;
        else if (personalCount >= 20u) tens = 2u;
        ones = personalCount - (tens * 10u);
        for (y = 0; y < 8u; y++)
        {
            for (x = 0; x < 8u; x++)
            {
                u8 bg = (x == 0u && (y == 0u || y == 7u)) ? 0u : 0xEu;
                setTilePx4bpp(tile0, x, y, bg);
            }
        }
        drawDigit3x6(tile0, 1u, tens, 0x5u, 0xEu);
        drawDigit3x6(tile0, 5u, ones, 0x5u, 0xEu);
    }

    /* 2. Personal denominator (Tile 1 + Tile 2): patch "/10" -> "/20" or "/40". */
    maxTens = (maxPersonal == 40u) ? 4u : 2u;
    drawDigit3x6(tile1, 5u, maxTens, 0x5u, 0xEu);
    for (y = 0; y < 8u; y++)
    {
        u32 edge = (y == 0u || y == 7u) ? 5u : 6u;
        for (x = 0; x < 8u; x++)
            setTilePx4bpp(tile2, x, y, (x < edge) ? 0xEu : 0u);
    }
    drawDigit3x6(tile2, 1u, 0u, 0x5u, 0xEu);

    /* 3. Friend numerator (Tile 3): reuse stock tiles 16..17 for 1..2,
     *    synthesize crisp 3..8 matching Tile 3 pill background. */
    if (friendCount >= 1u && friendCount <= 2u)
    {
        const u8* src = tilesBuf + ((friendCount + 15u) << 5);
        for (i = 0; i < 32u; i++)
            tile3[i] = src[i];
    }
    else if (friendCount >= 3u)
    {
        for (y = 0; y < 8u; y++)
        {
            for (x = 0; x < 8u; x++)
            {
                u8 bg = (x == 0u && (y == 0u || y == 7u)) ? 0u : 0xEu;
                setTilePx4bpp(tile3, x, y, bg);
            }
        }
        drawDigit3x6(tile3, 4u, friendCount, 0x5u, 0xEu);
    }

    /* 4. Friend denominator (Tile 4): patch "/2" -> "/8". */
    drawDigit3x6(tile4, 5u, RING_GHOST_MAX_TRADED, 0x5u, 0xEu);
}

void ringGhost_prepareCountTiles(u8* tilesBuf, u32 personalCount, u32 friendCount)
{
    ringGhost_prepareCountTilesEx(tilesBuf, personalCount, 20u, friendCount);
}

void ringGhost_prepareCountTiles40(u8* tilesBuf, u32 personalCount, u32 friendCount)
{
    ringGhost_prepareCountTilesEx(tilesBuf, personalCount, 40u, friendCount);
}

bool32 ringGhost_isStockSafeHeader(const u8* hdr32)
{
    u8 trackId;
    if (!hdr32)
        return FALSE;
    trackId = hdr32[9];
    if (trackId < 4u || trackId > 23u)
        return FALSE;
    if (hdr32[RING_GHOST_HDR_FLAGS_OFF] &
        (RING_GHOST_HDR_FLAG_PROBLEMATIC | RING_GHOST_HDR_FLAG_RETRO))
        return FALSE;
    return TRUE;
}

#ifndef HOST_GHOST_TEST
#include "flashStorage.h"
#include "save.h"
extern s32 sub_805C680(u8* dst32, u8 slot);
extern s32 sub_805CE3C(u8 trackId);
extern void ReadFlash(u16 sectorNum, u32 offset, u8* dest, u32 size);
extern u32 track_getMKSCTrack(int header_idx);
extern u32 track_getRetroTrack(int header_idx);
extern void* dmaq_getVBlankDmaQueue(void);
extern void dmaq_enqueue(void* q, const void* src, void* dst, u32 control);

extern const void* const gTrackDefTable[];
extern const u8 _080BE200[];
extern const u8 _080BE344[];
extern const u8 _080A28C8[];
extern const u8 _080A4A68[];
extern const u32 _080DA76C[];

/* Unused stock ghost RAM slots 2 and 3 (0x02022400 and 0x02023400).
 * Slot 0 = active TT ghost, slot 1 = friend/exchange RX, slot 4 = Ghost Data preview.
 * 0x02025400 is only used for Ghost Exchange row banners and is free during saves. */
#define RING_GHOST_CACHE_BUF   ((u8*)0x02023400)
#define RING_GHOST_TEMP_BUF    ((u8*)0x02022400)
#define RING_GHOST_BANNER_BUF  ((u8*)0x02025400)
#define RING_GHOST_MIGRATE_BUF ((u8*)0x02025400)

static u8 sCacheValid;
static u16 sCacheRecId;
static s8 sCachePhysSector;
static u32 sRetroGhostMask;
static u32 sTradedGbaMask;
static u32 sTradedRetroMask;
static u8 sTradedMenuCount;
static u8 sDetailExtraTab;
static u8 sPendingEraseSlot; /* 0 = none, 0x50..0x57 = targeted traded vslot erase */

/* Ghost Exchange session state (nondestructive Definitive Edition peer detection). */
static u8 sGhostXchgPeerDefinitive;
static u32 sGhostXchgSendMaskLo;    /* bits 0..31: sendable tracks 0..31 */
static u32 sGhostXchgSendMaskHi;    /* bits 0..7:  sendable tracks 32..39 */
static u32 sGhostXchgBlockedMaskLo; /* bits 0..19: GBA ghosts blocked for stock peer */
static u32 sGhostXchgSendCount;

static bool32 readSectorAny(u16 recordId, u8* dst)
{
    if (flashStorage_readRecord(recordId, dst))
        return TRUE;
    return flashStorage_readFallbackRecord(recordId, dst);
}

static bool32 flashReady(void)
{
    return (*(volatile u8*)0x030023DC) == 1u;
}

static s8 tocPlayerSector(u32 bucket)
{
    if (bucket >= 10u)
        return -1;
    return *(volatile s8*)(0x02032B50u + 0x0Eu + bucket);
}

static s8 tocTradedSector(u32 fbucket)
{
    if (fbucket >= 2u)
        return -1;
    return *(volatile s8*)(0x02032B50u + 0x18u + fbucket);
}

/* Fast 12-byte Flash header probe: detects whether player ghost bucket 0..9
 * currently holds an "MKGA" archive sector without reading 4 KiB. */
static bool32 probeArchiveHeader12(u32 bucket, s8* outPhys, u8 hdr12[12])
{
    s8 phys;
    u32 magic;

    if (!flashReady())
        return FALSE;
    phys = tocPlayerSector(bucket);
    if (phys < 0)
        return FALSE;
    ReadFlash((u16)(u8)phys, 0, hdr12, 12u);
    magic = (u32)hdr12[8] | ((u32)hdr12[9] << 8) |
            ((u32)hdr12[10] << 16) | ((u32)hdr12[11] << 24);
    if (magic != RING_GHOST_ARCHIVE_MAGIC)
        return FALSE;
    *outPhys = phys;
    return TRUE;
}

static bool32 probeTradedArchiveHeader12(u32 fbucket, s8* outPhys, u8 hdr12[12])
{
    s8 phys;
    u32 magic;

    if (!flashReady())
        return FALSE;
    phys = tocTradedSector(fbucket);
    if (phys < 0)
        return FALSE;
    ReadFlash((u16)(u8)phys, 0, hdr12, 12u);
    magic = (u32)hdr12[8] | ((u32)hdr12[9] << 8) |
            ((u32)hdr12[10] << 16) | ((u32)hdr12[11] << 24);
    if (magic != RING_GHOST_ARCHIVE_MAGIC)
        return FALSE;
    *outPhys = phys;
    return TRUE;
}

/* Load archive bucket 0..9 into RING_GHOST_CACHE_BUF with 12-byte header validation. */
static bool32 loadArchiveBucketCached(u32 bucket)
{
    u8 hdr12[12];
    s8 phys = -1;
    u16 recId = (u16)(0x20u + bucket);
    u8* cache = RING_GHOST_CACHE_BUF;
    u32 i;

    if (!probeArchiveHeader12(bucket, &phys, hdr12))
        return FALSE;

    if (sCacheValid && sCacheRecId == recId && sCachePhysSector == phys &&
        ringGhost_isArchiveSector(cache))
    {
        bool32 same = TRUE;
        for (i = 0; i < 12u; i++)
        {
            if (cache[i] != hdr12[i])
            {
                same = FALSE;
                break;
            }
        }
        if (same)
            return TRUE;
    }

    sCacheValid = 0;
    if (!readSectorAny(recId, cache) || !ringGhost_isArchiveSector(cache))
        return FALSE;

    sCacheRecId = recId;
    sCachePhysSector = phys;
    sCacheValid = 1;
    return TRUE;
}

static bool32 loadTradedBucketCached(u32 fbucket)
{
    u8 hdr12[12];
    s8 phys = -1;
    u16 recId = (u16)(0x40u + fbucket);
    u8* cache = RING_GHOST_CACHE_BUF;
    u32 i;

    if (!probeTradedArchiveHeader12(fbucket, &phys, hdr12))
        return FALSE;

    if (sCacheValid && sCacheRecId == recId && sCachePhysSector == phys &&
        ringGhost_isArchiveSector(cache))
    {
        bool32 same = TRUE;
        for (i = 0; i < 12u; i++)
        {
            if (cache[i] != hdr12[i])
            {
                same = FALSE;
                break;
            }
        }
        if (same)
            return TRUE;
    }

    sCacheValid = 0;
    if (!readSectorAny(recId, cache) || !ringGhost_isArchiveSector(cache))
        return FALSE;

    sCacheRecId = recId;
    sCachePhysSector = phys;
    sCacheValid = 1;
    return TRUE;
}

static bool32 isLegacyStockGhost(const u8* sectorBuf)
{
    u16 frames;
    if (ringGhost_isArchiveSector(sectorBuf))
        return FALSE;
    frames = (u16)((u16)sectorBuf[0x0A] | ((u16)sectorBuf[0x0B] << 8));
    if (frames == 0u || (sectorBuf[0x08] & 0x20u))
        return FALSE;
    return ringGhost_trackToDense(sectorBuf[0x11]) >= 0;
}

static bool32 isLegacyTradedGhost(const u8* sectorBuf)
{
    u16 frames;
    if (ringGhost_isArchiveSector(sectorBuf))
        return FALSE;
    frames = (u16)((u16)sectorBuf[0x0A] | ((u16)sectorBuf[0x0B] << 8));
    if (frames == 0u)
        return FALSE;
    return ringGhost_trackToDense(sectorBuf[0x11]) >= 0;
}

/* Migrate ALL uncompressed legacy stock personal ghosts across 0x20..0x29 into
 * their home MKGA archive buckets with zero data loss, handling arbitrary
 * multi-hop chains and cycles (up to all 10 stock sectors full). */
static void ringGhost_migrateAllLegacyPersonal(void)
{
    u8 legacyHome[10];
    u8 isLegacy[10];
    u32 anyLegacy = 0u;
    u32 b, i;
    u8* cache = RING_GHOST_CACHE_BUF;
    u8* temp = RING_GHOST_TEMP_BUF;
    u8* mig = RING_GHOST_MIGRATE_BUF;

    for (b = 0; b < 10u; b++)
    {
        s8 phys = -1;
        u8 hdr12[12];
        isLegacy[b] = 0u;
        legacyHome[b] = 0xFFu;
        if (tocPlayerSector(b) < 0)
            continue;
        if (probeArchiveHeader12(b, &phys, hdr12))
            continue;
        if (readSectorAny((u16)(0x20u + b), temp) && isLegacyStockGhost(temp))
        {
            s32 dense = ringGhost_trackToDense(temp[0x11]);
            if (dense >= 0)
            {
                isLegacy[b] = 1u;
                legacyHome[b] = (u8)ringGhost_denseToBucket((u8)dense);
                anyLegacy = 1u;
            }
        }
    }

    if (!anyLegacy)
        return;

    sCacheValid = 0;

    /* Pass 1: convert self-homed legacy sectors in-place (legacyHome[b] == b). */
    for (b = 0; b < 10u; b++)
    {
        if (isLegacy[b] && legacyHome[b] == b)
        {
            u16 rec = (u16)(0x20u + b);
            if (readSectorAny(rec, temp) && isLegacyStockGhost(temp))
            {
                u8 genLo = temp[4], genHi = temp[5];
                u8 trk = temp[0x11], ch = temp[0x08];
                u32 fr = (u32)temp[0x0A] | ((u32)temp[0x0B] << 8);
                ringGhost_initSector(cache, rec);
                cache[4] = genLo;
                cache[5] = genHi;
                if (ringGhost_upsert(cache, trk, ch, fr, temp + 8, 4088u))
                    flashStorage_writeRecord(rec, cache);
            }
            isLegacy[b] = 0u;
        }
    }

    /* Pass 2 + Cycle Breaker: resolve all remaining chains and cycles. */
    for (;;)
    {
        u32 progress = 0u;
        u32 cycleStart = 10u;

        /* Resolve any legacy sector whose home bucket is NOT legacy. */
        for (b = 0; b < 10u; b++)
        {
            u32 h;
            if (!isLegacy[b])
                continue;
            h = legacyHome[b];
            if (isLegacy[h])
                continue;
            if (readSectorAny((u16)(0x20u + b), temp) && isLegacyStockGhost(temp))
            {
                u16 dstRec = (u16)(0x20u + h);
                u8 srcGenLo = temp[4], srcGenHi = temp[5];
                u8 trk = temp[0x11], ch = temp[0x08];
                u32 fr = (u32)temp[0x0A] | ((u32)temp[0x0B] << 8);
                if (!readSectorAny(dstRec, cache) || !ringGhost_isArchiveSector(cache))
                {
                    u8 dstGenLo = cache[4], dstGenHi = cache[5];
                    ringGhost_initSector(cache, dstRec);
                    cache[4] = dstGenLo;
                    cache[5] = dstGenHi;
                }
                if (ringGhost_upsert(cache, trk, ch, fr, temp + 8, 4088u))
                    flashStorage_writeRecord(dstRec, cache);
                /* Now that b's ghost is safely stored in dstRec, turn b into an empty MKGA bucket. */
                ringGhost_initSector(cache, (u16)(0x20u + b));
                cache[4] = srcGenLo;
                cache[5] = srcGenHi;
                flashStorage_writeRecord((u16)(0x20u + b), cache);
            }
            isLegacy[b] = 0u;
            progress = 1u;
        }
        if (progress)
            continue;

        /* Any remaining legacy sectors form pure cycles. Break one cycle via mig buffer. */
        for (b = 0; b < 10u; b++)
        {
            if (isLegacy[b])
            {
                cycleStart = b;
                break;
            }
        }
        if (cycleStart >= 10u)
            break;

        if (readSectorAny((u16)(0x20u + cycleStart), mig) && isLegacyStockGhost(mig))
        {
            u32 h0 = legacyHome[cycleStart];
            u8 g0Trk = mig[0x11], g0Ch = mig[0x08];
            u32 g0Fr = (u32)mig[0x0A] | ((u32)mig[0x0B] << 8);
            u8 g0GenLo = mig[4], g0GenHi = mig[5];

            /* Turn cycleStart into an empty MKGA bucket so the rest of the cycle resolves acyclically. */
            ringGhost_initSector(cache, (u16)(0x20u + cycleStart));
            cache[4] = g0GenLo;
            cache[5] = g0GenHi;
            flashStorage_writeRecord((u16)(0x20u + cycleStart), cache);
            isLegacy[cycleStart] = 0u;

            /* Unwind the cycle chain until h0 is no longer legacy. */
            for (i = 0; i < 10u && isLegacy[h0]; i++)
            {
                u32 k;
                for (k = 0; k < 10u; k++)
                {
                    u32 hk;
                    if (!isLegacy[k])
                        continue;
                    hk = legacyHome[k];
                    if (isLegacy[hk])
                        continue;
                    if (readSectorAny((u16)(0x20u + k), temp) && isLegacyStockGhost(temp))
                    {
                        u16 dstRec = (u16)(0x20u + hk);
                        u8 srcGenLo = temp[4], srcGenHi = temp[5];
                        u8 trk = temp[0x11], ch = temp[0x08];
                        u32 fr = (u32)temp[0x0A] | ((u32)temp[0x0B] << 8);
                        if (!readSectorAny(dstRec, cache) || !ringGhost_isArchiveSector(cache))
                            ringGhost_initSector(cache, dstRec);
                        if (ringGhost_upsert(cache, trk, ch, fr, temp + 8, 4088u))
                            flashStorage_writeRecord(dstRec, cache);
                        ringGhost_initSector(cache, (u16)(0x20u + k));
                        cache[4] = srcGenLo;
                        cache[5] = srcGenHi;
                        flashStorage_writeRecord((u16)(0x20u + k), cache);
                    }
                    isLegacy[k] = 0u;
                }
            }

            /* Finally write the saved cycle-head ghost into its now-free home bucket h0. */
            {
                u16 dstRec = (u16)(0x20u + h0);
                if (!readSectorAny(dstRec, cache) || !ringGhost_isArchiveSector(cache))
                    ringGhost_initSector(cache, dstRec);
                if (ringGhost_upsert(cache, g0Trk, g0Ch, g0Fr, mig + 8, 4088u))
                    flashStorage_writeRecord(dstRec, cache);
            }
        }
        else
        {
            isLegacy[cycleStart] = 0u;
        }
    }
}

void ringGhost_setEraseSlot(u8 slot)
{
    sPendingEraseSlot = slot;
}

static bool32 ringGhost_hookWriteTraded(u16 recordId, u8* buf)
{
    u32 totalFrames = (u32)buf[0x0A] | ((u32)buf[0x0B] << 8);
    u8* scratch = RING_GHOST_CACHE_BUF;
    u8* temp = RING_GHOST_TEMP_BUF;
    u32 fbucket = (u32)(recordId - 0x40u);
    u32 i;

    sCacheValid = 0;

    if (totalFrames == 0u)
    {
        /* Targeted erase of a single traded virtual slot (0x50..0x57) from Ghost Data. */
        if (sPendingEraseSlot >= RING_GHOST_TRADED_VSLOT_BASE &&
            sPendingEraseSlot < RING_GHOST_TRADED_VSLOT_BASE + RING_GHOST_MAX_TRADED)
        {
            u32 tIdx = (u32)(sPendingEraseSlot - RING_GHOST_TRADED_VSLOT_BASE);
            u32 tb = tIdx >> 2;
            u32 te = tIdx & 3u;
            u16 trec = (u16)(0x40u + tb);
            sPendingEraseSlot = 0u;
            if (readSectorAny(trec, scratch) && ringGhost_isArchiveSector(scratch))
            {
                const RingGhostPackHeader* hdr = packHeaderConst(scratch);
                if (te < hdr->entryCount)
                {
                    u8 tid = hdr->entries[te].trackId;
                    ringGhost_remove(scratch, tid);
                    return flashStorage_writeRecord(trec, scratch);
                }
            }
        }
        sPendingEraseSlot = 0u;
        return flashStorage_writeRecord(recordId, buf);
    }

    sPendingEraseSlot = 0u;
    {
        u8 trackId = buf[0x11];
        u8 charFlags = buf[0x08];
        u16 otherRec = (u16)(0x40u + (fbucket ^ 1u));

        /* If this track already exists in the OTHER traded bucket, remove the duplicate. */
        if (readSectorAny(otherRec, temp))
        {
            if (ringGhost_isArchiveSector(temp))
            {
                if (ringGhost_remove(temp, trackId))
                    flashStorage_writeRecord(otherRec, temp);
            }
            else if (isLegacyTradedGhost(temp) && temp[0x11] == trackId)
            {
                u8 genLo = temp[4], genHi = temp[5];
                ringGhost_initSector(temp, otherRec);
                temp[4] = genLo;
                temp[5] = genHi;
                flashStorage_writeRecord(otherRec, temp);
            }
        }

        /* Load target traded bucket (0x40 or 0x41), migrating legacy uncompressed ghost if present. */
        if (readSectorAny(recordId, scratch))
        {
            if (!ringGhost_isArchiveSector(scratch))
            {
                u8 genLo = scratch[4], genHi = scratch[5];
                if (isLegacyTradedGhost(scratch) && scratch[0x11] != trackId)
                {
                    u8 oldTrack = scratch[0x11];
                    u8 oldChar = scratch[0x08];
                    u32 oldFrames = (u32)scratch[0x0A] | ((u32)scratch[0x0B] << 8);
                    for (i = 0; i < RING_GHOST_SECTOR_SIZE; i++)
                        temp[i] = scratch[i];
                    ringGhost_initSector(scratch, recordId);
                    scratch[4] = genLo;
                    scratch[5] = genHi;
                    ringGhost_upsert(scratch, oldTrack, oldChar, oldFrames, temp + 8, 4088u);
                }
                else
                {
                    ringGhost_initSector(scratch, recordId);
                    scratch[4] = genLo;
                    scratch[5] = genHi;
                }
            }
        }
        else
        {
            ringGhost_initSector(scratch, recordId);
        }

        /* 1. Try target traded bucket directly without eviction. */
        if (ringGhost_upsert(scratch, trackId, charFlags, totalFrames, buf + 8, 4088u))
            return flashStorage_writeRecord(recordId, scratch);

        /* 2. Target bucket full (by count or bytes): try spilling into sibling traded bucket
         *    without evicting any ghost if the sibling has space. */
        if (readSectorAny(otherRec, temp))
        {
            if (!ringGhost_isArchiveSector(temp))
            {
                u8 genLo = temp[4], genHi = temp[5];
                if (isLegacyTradedGhost(temp) && temp[0x11] != trackId)
                {
                    u8 oldTrack = temp[0x11];
                    u8 oldChar = temp[0x08];
                    u32 oldFrames = (u32)temp[0x0A] | ((u32)temp[0x0B] << 8);
                    u8* mig = RING_GHOST_MIGRATE_BUF;
                    for (i = 0; i < RING_GHOST_SECTOR_SIZE; i++)
                        mig[i] = temp[i];
                    ringGhost_initSector(temp, otherRec);
                    temp[4] = genLo;
                    temp[5] = genHi;
                    ringGhost_upsert(temp, oldTrack, oldChar, oldFrames, mig + 8, 4088u);
                }
                else
                {
                    ringGhost_initSector(temp, otherRec);
                    temp[4] = genLo;
                    temp[5] = genHi;
                }
            }
        }
        else
        {
            ringGhost_initSector(temp, otherRec);
        }
        if (ringGhost_upsert(temp, trackId, charFlags, totalFrames, buf + 8, 4088u))
            return flashStorage_writeRecord(otherRec, temp);

        /* 3. Both traded buckets full (by count or bytes): evict oldest entry 0 from target
         *    bucket in a loop until the incoming traded ghost fits. */
        while (ringGhost_count(scratch) > 0u)
        {
            const RingGhostPackHeader* hdr = packHeaderConst(scratch);
            ringGhost_remove(scratch, hdr->entries[0].trackId);
            if (ringGhost_upsert(scratch, trackId, charFlags, totalFrames, buf + 8, 4088u))
                return flashStorage_writeRecord(recordId, scratch);
        }
    }

    return FALSE;
}

static bool32 readPackHeaderFast(s8 phys, RingGhostPackHeader* outHdr)
{
    if (phys < 0 || !flashReady())
        return FALSE;
    ReadFlash((u16)(u8)phys, 8u, (u8*)outHdr, (u32)sizeof(*outHdr));
    return (outHdr->magic == RING_GHOST_ARCHIVE_MAGIC &&
            outHdr->version == RING_GHOST_ARCHIVE_VER &&
            outHdr->entryCount <= RING_GHOST_MAX_PER_SECTOR);
}

/* Locate which personal MKGA bucket (0..9) currently holds trackId.
 * Checks homeBucket first (O(1) in the common case), then scans 0..9 for spilled entries. */
static s32 findPersonalTrackBucket(u8 trackId, u32 homeBucket)
{
    RingGhostPackHeader packHdr;
    u32 pass, e;
    for (pass = 0u; pass < 10u; pass++)
    {
        u32 b = (pass == 0u) ? homeBucket : (pass <= homeBucket ? pass - 1u : pass);
        if (readPackHeaderFast(tocPlayerSector(b), &packHdr))
        {
            for (e = 0u; e < packHdr.entryCount; e++)
            {
                if (packHdr.entries[e].trackId == trackId)
                    return (s32)b;
            }
        }
    }
    return -1;
}

bool32 ringGhost_hookWrite(u16 recordId, u8* buf)
{
    u8 trackId;
    u8 charFlags;
    u32 totalFrames;
    s32 dense;
    u32 homeBucket, pass;
    s32 existingBucket;
    u8* scratch = RING_GHOST_CACHE_BUF;

    sCacheValid = 0;

    if (!buf)
        return FALSE;

    if (recordId == 0x40u || recordId == 0x41u)
        return ringGhost_hookWriteTraded(recordId, buf);

    if (recordId < 0x20u || recordId > 0x29u)
        return flashStorage_writeRecord(recordId, buf);

    totalFrames = (u32)buf[0x0A] | ((u32)buf[0x0B] << 8);
    if (totalFrames == 0u)
    {
        /* Erase-slot / Erase-all write: pass through unmodified. */
        return flashStorage_writeRecord(recordId, buf);
    }

    trackId = buf[0x11];
    dense = ringGhost_trackToDense(trackId);
    if (dense < 0)
        return flashStorage_writeRecord(recordId, buf);

    /* Ensure any legacy uncompressed stock personal ghosts across 0x20..0x29
     * are cleanly migrated to their home MKGA buckets (zero data loss even on
     * full 10-ghost stock saves with multi-hop chains or cycles). */
    ringGhost_migrateAllLegacyPersonal();

    charFlags = buf[0x08];
    homeBucket = ringGhost_denseToBucket((u8)dense);
    existingBucket = findPersonalTrackBucket(trackId, homeBucket);

    /* Try homeBucket first, then dynamically spill into the single other personal sector 0..9
     * with the most effective free space (at most 2 compressions total, balancing sector load
     * and preserving all existing ghosts if all 10 sectors are genuinely full). */
    for (pass = 0u; pass < 2u; pass++)
    {
        u32 b;
        u16 archiveRec;

        if (pass == 0u)
        {
            b = homeBucket;
        }
        else
        {
            u32 cand, bestFree = 0u;
            s32 bestB = -1;
            RingGhostPackHeader packHdr;
            for (cand = 0u; cand < 10u; cand++)
            {
                s8 phys;
                u32 effFree, effCount;
                if (cand == homeBucket)
                    continue;
                phys = tocPlayerSector(cand);
                if (phys < 0 || !readPackHeaderFast(phys, &packHdr))
                {
                    effFree = RING_GHOST_SECTOR_SIZE - RING_GHOST_DATA_START;
                    effCount = 0u;
                }
                else
                {
                    u32 e;
                    effFree = (packHdr.dataEnd < RING_GHOST_SECTOR_SIZE)
                                  ? (RING_GHOST_SECTOR_SIZE - packHdr.dataEnd)
                                  : 0u;
                    effCount = packHdr.entryCount;
                    for (e = 0u; e < packHdr.entryCount; e++)
                    {
                        if (packHdr.entries[e].trackId == trackId)
                        {
                            effFree += packHdr.entries[e].compSize;
                            if (effCount > 0u)
                                effCount--;
                            break;
                        }
                    }
                }
                if (effCount < RING_GHOST_MAX_PER_SECTOR && effFree > bestFree)
                {
                    bestFree = effFree;
                    bestB = (s32)cand;
                }
            }
            if (bestB < 0)
                break;
            b = (u32)bestB;
        }

        archiveRec = (u16)(0x20u + b);

        if (readSectorAny(archiveRec, scratch))
        {
            if (!ringGhost_isArchiveSector(scratch))
            {
                u8 archGenLo = scratch[4];
                u8 archGenHi = scratch[5];
                ringGhost_initSector(scratch, archiveRec);
                scratch[4] = archGenLo;
                scratch[5] = archGenHi;
            }
        }
        else
        {
            ringGhost_initSector(scratch, archiveRec);
        }

        if (ringGhost_upsert(scratch, trackId, charFlags, totalFrames, buf + 8, 4088u))
        {
            bool32 ok = flashStorage_writeRecord(archiveRec, scratch);
            if (ok && existingBucket >= 0 && (u32)existingBucket != b)
            {
                u16 oldRec = (u16)(0x20u + (u32)existingBucket);
                if (readSectorAny(oldRec, scratch) && ringGhost_isArchiveSector(scratch) &&
                    ringGhost_remove(scratch, trackId))
                {
                    flashStorage_writeRecord(oldRec, scratch);
                }
            }
            return ok;
        }
    }

    /* Never clobber an existing MKGA bucket with an uncompressed fallback. */
    return FALSE;
}

/* Hook for sub_805C680(u8* dst32, u8 slot):
 *   returns  0 -> dst32 populated from archive (stock success)
 *   returns  1 -> archive slot missing or raw archive sector (stock failure)
 *   returns -1 -> not an archive slot/sector; caller falls through to stock */
s32 ringGhost_hookReadHeader(u8* dst32, u8 slot)
{
    if (slot >= RING_GHOST_VSLOT_BASE && slot < RING_GHOST_VSLOT_BASE + RING_GHOST_MAX_TRACKS)
    {
        u8 dense = (u8)(slot - RING_GHOST_VSLOT_BASE);
        u8 trackId = ringGhost_denseToTrack(dense);
        u32 homeBucket = ringGhost_denseToBucket(dense);
        s32 foundBucket = findPersonalTrackBucket(trackId, homeBucket);
        u32 bucket = (foundBucket >= 0) ? (u32)foundBucket : homeBucket;
        s8 phys = tocPlayerSector(bucket);
        RingGhostPackHeader packHdr;

        *(volatile u16*)0x03005C90 = 8u;
        if (foundBucket < 0)
            return 1;
        if (dst32 && readPackHeaderFast(phys, &packHdr))
        {
            u32 e;
            for (e = 0; e < packHdr.entryCount; e++)
            {
                if (packHdr.entries[e].trackId == trackId)
                {
                    if ((packHdr.entries[e].origSize & RING_GHOST_CODEC_TUPLE) != 0u &&
                        packHdr.entries[e].offset + 32u <= RING_GHOST_SECTOR_SIZE)
                    {
                        ReadFlash((u16)(u8)phys, packHdr.entries[e].offset, dst32, 32u);
                        return 0;
                    }
                    break;
                }
            }
        }
        if (dst32 && loadArchiveBucketCached(bucket) &&
            ringGhost_loadPrefix(RING_GHOST_CACHE_BUF, trackId, dst32, 32u) == 32u)
        {
            return 0;
        }
        return 1;
    }

    if (slot >= RING_GHOST_TRADED_VSLOT_BASE && slot < RING_GHOST_TRADED_VSLOT_BASE + RING_GHOST_MAX_TRADED)
    {
        u32 tIdx = (u32)(slot - RING_GHOST_TRADED_VSLOT_BASE);
        u32 fbucket = tIdx >> 2;
        u32 eIdx = tIdx & 3u;
        s8 phys = tocTradedSector(fbucket);
        RingGhostPackHeader packHdr;

        *(volatile u16*)0x03005C90 = 8u;
        if (dst32 && readPackHeaderFast(phys, &packHdr) && eIdx < packHdr.entryCount)
        {
            if ((packHdr.entries[eIdx].origSize & RING_GHOST_CODEC_TUPLE) != 0u &&
                packHdr.entries[eIdx].offset + 32u <= RING_GHOST_SECTOR_SIZE)
            {
                ReadFlash((u16)(u8)phys, packHdr.entries[eIdx].offset, dst32, 32u);
                return 0;
            }
        }
        if (dst32 && loadTradedBucketCached(fbucket))
        {
            const RingGhostPackHeader* hdr = packHeaderConst(RING_GHOST_CACHE_BUF);
            if (eIdx < hdr->entryCount &&
                ringGhost_loadPrefix(RING_GHOST_CACHE_BUF, hdr->entries[eIdx].trackId, dst32, 32u) == 32u)
            {
                return 0;
            }
        }
        return 1;
    }

    if (slot <= 9u)
    {
        s8 phys;
        u8 hdr12[12];
        if (probeArchiveHeader12(slot, &phys, hdr12))
        {
            *(volatile u16*)0x03005C90 = 8u;
            return 1;
        }
    }
    else if (slot == 10u || slot == 11u)
    {
        s8 phys;
        u8 hdr12[12];
        if (probeTradedArchiveHeader12((u32)(slot - 10u), &phys, hdr12))
        {
            *(volatile u16*)0x03005C90 = 8u;
            return 1;
        }
    }

    return -1;
}

s32 ringGhost_hookFindTrack(u8 trackId)
{
    s32 dense = ringGhost_trackToDense(trackId);
    u32 homeBucket;

    if (dense < 0)
        return -1;
    homeBucket = ringGhost_denseToBucket((u8)dense);
    if (findPersonalTrackBucket(trackId, homeBucket) >= 0)
        return (s32)(RING_GHOST_VSLOT_BASE + (u32)dense);
    return -1;
}

s32 ringGhost_hookPickSaveSlot(void)
{
    u8 trackId = *(volatile u8*)0x02020411;
    s32 dense = ringGhost_trackToDense(trackId);
    if (dense >= 0)
        return (s32)ringGhost_denseToBucket((u8)dense);
    return -1;
}

/* Returns:
 *   >= 0 : virtual slot (0x20 + dense) ready for archive save
 *   -1   : valid archive track that cannot fit in ANY of the 10 personal buckets
 *   -2   : non-archive track; caller falls through to stock slot scan */
s32 ringGhost_hookFindFreeSlot(void)
{
    const u8* ramGhost = (const u8*)0x02020400;
    u8 trackId = ramGhost[0x11];
    u32 totalFrames = (u32)ramGhost[0x0A] | ((u32)ramGhost[0x0B] << 8);
    s32 dense = ringGhost_trackToDense(trackId);
    u32 homeBucket, pass;
    u8* temp = RING_GHOST_TEMP_BUF;
    u8* scratch = RING_GHOST_CACHE_BUF;
    u32 i;

    if (dense < 0)
        return -2;
    if (totalFrames == 0u)
        return (s32)(RING_GHOST_VSLOT_BASE + (u32)dense);

    homeBucket = ringGhost_denseToBucket((u8)dense);
    sCacheValid = 0;

    for (pass = 0u; pass < 10u; pass++)
    {
        u32 bucket = (pass == 0u) ? homeBucket : (pass <= homeBucket ? pass - 1u : pass);
        u16 archiveRec = (u16)(0x20u + bucket);

        if (readSectorAny(archiveRec, temp))
        {
            if (!ringGhost_isArchiveSector(temp))
            {
                if (isLegacyStockGhost(temp) && temp[0x11] != trackId)
                {
                    u8 oldTrack = temp[0x11];
                    u8 oldChar = temp[0x08];
                    u32 oldFrames = (u32)temp[0x0A] | ((u32)temp[0x0B] << 8);
                    s32 oldDense = ringGhost_trackToDense(oldTrack);
                    if (oldDense >= 0 && ringGhost_denseToBucket((u8)oldDense) == bucket)
                    {
                        for (i = 0; i < RING_GHOST_SECTOR_SIZE; i++)
                            scratch[i] = temp[i];
                        ringGhost_initSector(temp, archiveRec);
                        ringGhost_upsert(temp, oldTrack, oldChar, oldFrames, scratch + 8, 4088u);
                    }
                    else
                    {
                        ringGhost_initSector(temp, archiveRec);
                    }
                }
                else
                {
                    ringGhost_initSector(temp, archiveRec);
                }
            }
        }
        else
        {
            ringGhost_initSector(temp, archiveRec);
        }

        if (ringGhost_upsert(temp, trackId, ramGhost[0x08], totalFrames, ramGhost + 8, 4088u))
            return (s32)(RING_GHOST_VSLOT_BASE + (u32)dense);
    }
    return -1;
}

bool32 ringGhost_hookLoadBySlot(u8 slot, u8* dst)
{
    if (!dst)
        return FALSE;

    if (slot >= RING_GHOST_VSLOT_BASE && slot < RING_GHOST_VSLOT_BASE + RING_GHOST_MAX_TRACKS)
    {
        u8 dense = (u8)(slot - RING_GHOST_VSLOT_BASE);
        u8 trackId = ringGhost_denseToTrack(dense);
        u32 homeBucket = ringGhost_denseToBucket(dense);
        s32 foundBucket = findPersonalTrackBucket(trackId, homeBucket);
        u32 i;

        if (foundBucket >= 0 &&
            loadArchiveBucketCached((u32)foundBucket) &&
            ringGhost_load(RING_GHOST_CACHE_BUF, trackId, dst + 8, 4088u) > 0u)
        {
            for (i = 2u; i < RING_GHOST_LOG_HDR_SIZE; i++)
                dst[i] = RING_GHOST_CACHE_BUF[i];
            ringGhost_finalizeSectorChecksum(dst);
            return TRUE;
        }
        return FALSE;
    }

    if (slot >= RING_GHOST_TRADED_VSLOT_BASE && slot < RING_GHOST_TRADED_VSLOT_BASE + RING_GHOST_MAX_TRADED)
    {
        u32 tIdx = (u32)(slot - RING_GHOST_TRADED_VSLOT_BASE);
        u32 fbucket = tIdx >> 2;
        u32 eIdx = tIdx & 3u;
        u32 i;

        if (loadTradedBucketCached(fbucket))
        {
            const RingGhostPackHeader* hdr = packHeaderConst(RING_GHOST_CACHE_BUF);
            if (eIdx < hdr->entryCount &&
                ringGhost_load(RING_GHOST_CACHE_BUF, hdr->entries[eIdx].trackId, dst + 8, 4088u) > 0u)
            {
                for (i = 2u; i < RING_GHOST_LOG_HDR_SIZE; i++)
                    dst[i] = RING_GHOST_CACHE_BUF[i];
                ringGhost_finalizeSectorChecksum(dst);
                return TRUE;
            }
        }
        return FALSE;
    }

    if (slot == 10u || slot == 11u)
        return readSectorAny((u16)(0x40u + (u32)(slot - 10u)), dst);

    return readSectorAny((u16)((u32)slot + 0x20u), dst);
}

bool32 ringGhost_hookLoadSlot(u16 recordId, u8* dst)
{
    if (recordId >= 0x20u && recordId < 0x20u + RING_GHOST_VSLOT_BASE + RING_GHOST_MAX_TRACKS)
        return ringGhost_hookLoadBySlot((u8)(recordId - 0x20u), dst);
    return readSectorAny(recordId, dst);
}

/* Enumerate all valid traded ghosts across 0x40 and 0x41 (both compressed MKGA
 * and legacy uncompressed stock traded sectors). Returns count (0..8). */
static u32 collectValidTradedSlots(u8 outSlots[RING_GHOST_MAX_TRADED], u8 outTracks[RING_GHOST_MAX_TRADED])
{
    u32 count = 0u;
    u32 fb;

    for (fb = 0; fb < 2u && count < RING_GHOST_MAX_TRADED; fb++)
    {
        if (loadTradedBucketCached(fb))
        {
            const RingGhostPackHeader* hdr = packHeaderConst(RING_GHOST_CACHE_BUF);
            u32 e;
            for (e = 0; e < hdr->entryCount && count < RING_GHOST_MAX_TRADED; e++)
            {
                outSlots[count] = (u8)(RING_GHOST_TRADED_VSLOT_BASE + (fb << 2) + e);
                if (outTracks)
                    outTracks[count] = hdr->entries[e].trackId;
                count++;
            }
        }
        else if (tocTradedSector(fb) >= 0)
        {
            u8 hdr32[32];
            u8 physSlot = (u8)(10u + fb);
            if (sub_805C680(hdr32, physSlot) == 0)
            {
                u16 fr = (u16)((u16)hdr32[2] | ((u16)hdr32[3] << 8));
                if (fr != 0u)
                {
                    outSlots[count] = physSlot;
                    if (outTracks)
                        outTracks[count] = hdr32[9];
                    count++;
                }
            }
        }
    }
    return count;
}

s32 ringGhost_hookFindTradedTrack(u8 trackId)
{
    u8 slots[RING_GHOST_MAX_TRADED];
    u8 tracks[RING_GHOST_MAX_TRADED];
    u32 n = collectValidTradedSlots(slots, tracks);
    u32 i;
    for (i = 0; i < n; i++)
    {
        if (tracks[i] == trackId)
            return (s32)slots[i];
    }
    return -1;
}

s32 ringGhost_hookGetValidTradedSlot(u8 tradedIdx)
{
    u8 slots[RING_GHOST_MAX_TRADED];
    u32 n;
    if (tradedIdx >= RING_GHOST_MAX_TRADED)
        return -1;
    n = collectValidTradedSlots(slots, NULL);
    if (tradedIdx < n)
        return (s32)slots[tradedIdx];
    return -1;
}

u32 ringGhost_getTradedCount(void)
{
    u8 slots[RING_GHOST_MAX_TRADED];
    return collectValidTradedSlots(slots, NULL);
}

static u32 tradedBucketEntryCount(u32 fb)
{
    if (loadTradedBucketCached(fb))
        return ringGhost_count(RING_GHOST_CACHE_BUF);
    if (tocTradedSector(fb) >= 0)
    {
        u8 hdr32[32];
        if (sub_805C680(hdr32, (u8)(10u + fb)) == 0 &&
            ((u16)hdr32[2] | ((u16)hdr32[3] << 8)) != 0u)
            return 1u;
    }
    return 0u;
}

s32 ringGhost_hookFindFreeTradedSlot(void)
{
    /* During Ghost Exchange confirmation (_0801AD46), the incoming course is
     * stored as a menu index (0..39) at (*(u8**)0x03000190)[0x29] BEFORE the
     * 4 KiB ghost body is transferred into 0x02021400. Convert menuIdx -> raw
     * trackId first, then fall back to 0x02021411 for post-transfer callers. */
    u8* ctx = *(u8**)0x03000190;
    u8 rxTid = 0xFFu;
    u32 fb;

    if (ctx && ctx[0x28] != 0u && ctx[0x29] < 40u)
        rxTid = ringGhost_menuIdxToTrackId(ctx[0x29]);
    if (ringGhost_trackToDense(rxTid) < 0)
        rxTid = *(volatile u8*)0x02021411;

    if (ringGhost_trackToDense(rxTid) >= 0)
    {
        s32 existing = ringGhost_hookFindTradedTrack(rxTid);
        if (existing >= (s32)RING_GHOST_TRADED_VSLOT_BASE)
            return (s32)(10u + (((u32)existing - RING_GHOST_TRADED_VSLOT_BASE) >> 2));
        if (existing == 10 || existing == 11)
            return existing;
    }

    for (fb = 0; fb < 2u; fb++)
    {
        if (tradedBucketEntryCount(fb) < RING_GHOST_MAX_PER_SECTOR)
            return (s32)(10u + fb);
    }

    return -1;
}

void ringGhost_scanTradedMenu(u8* menuBase)
{
    u8 slots[RING_GHOST_MAX_TRADED];
    u8 tracks[RING_GHOST_MAX_TRADED];
    u32 n = collectValidTradedSlots(slots, tracks);
    u32 gbaMask = 0u;
    u32 retroMask = 0u;
    u32 i;

    for (i = 0; i < n; i++)
    {
        u32 idx40 = ringGhost_trackIdToMenuIdx(tracks[i]);
        if (idx40 < 20u)
            gbaMask |= (1u << idx40);
        else if (idx40 < 40u)
            retroMask |= (1u << (idx40 - 20u));
    }

    sTradedGbaMask = gbaMask;
    sTradedRetroMask = retroMask;
    sTradedMenuCount = (u8)n;
    if (menuBase)
        menuBase[0x11E2] = (u8)n;
}

u32 ringGhost_hasGbaFriendGhost(u32 menuIdx)
{
    if (menuIdx < 20u)
        return (sTradedGbaMask >> menuIdx) & 1u;
    if (menuIdx < 40u)
        return (sTradedRetroMask >> (menuIdx - 20u)) & 1u;
    return 0u;
}

u32 ringGhost_xchgShouldPromptOverwrite(u8* xchgMenu)
{
    u8* ctx = *(u8**)0x03000190;
    u8 incomingTid = (ctx && ctx[0x28] != 0u && ctx[0x29] < 40u)
                         ? ringGhost_menuIdxToTrackId(ctx[0x29])
                         : 0xFFu;
    (void)xchgMenu;

    /* If this track already has a traded ghost, update it in place without prompt. */
    if (ringGhost_trackToDense(incomingTid) >= 0 &&
        ringGhost_hookFindTradedTrack(incomingTid) >= 0)
        return 0u;

    /* If fewer than 8 traded ghosts are stored, save automatically without prompt. */
    if (ringGhost_getTradedCount() < RING_GHOST_MAX_TRADED)
        return 0u;

    /* All 8 traded slots are occupied -> prompt user to pick a bucket to evict. */
    return 1u;
}

void ringGhost_scanRetroMenu(u8* menuBase)
{
    u32 i;
    u32 mask = 0;
    u32 count = 0;
    for (i = 0; i < 20u; i++)
    {
        u8 tid = (u8)track_getRetroTrack((int)i);
        if (ringGhost_hookFindTrack(tid) >= 0)
        {
            mask |= (1u << i);
            count++;
        }
    }
    sRetroGhostMask = mask;
    if (menuBase)
    {
        u32 total = (u32)menuBase[0x11BC] + count;
        if (total > 40u)
            total = 40u;
        menuBase[0x11BC] = (u8)total;
    }
    ringGhost_scanTradedMenu(menuBase);
}

u32 ringGhost_hasRetroGhost(u32 idx)
{
    if (idx >= 20u)
        return 0u;
    return (sRetroGhostMask >> idx) & 1u;
}

u32 ringGhost_hasRetroFriendGhost(const u8* menuBase, u32 retroIdx)
{
    (void)menuBase;
    if (retroIdx >= 20u)
        return 0u;
    return (sTradedRetroMask >> retroIdx) & 1u;
}

u32 ringGhost_retroGhostMaskForTrack(const u8* menuBase, u32 retroIdx)
{
    u32 mask = 0u;
    if (ringGhost_hasRetroGhost(retroIdx))
        mask |= 1u;
    if (ringGhost_hasRetroFriendGhost(menuBase, retroIdx))
        mask |= 2u;
    return mask;
}

void ringGhost_setDetailExtra(u32 isExtra)
{
    sDetailExtraTab = (u8)(isExtra != 0u);
}

u32 ringGhost_resolveDetailTrack(u32 idx)
{
    if (sDetailExtraTab)
        return track_getRetroTrack((int)idx);
    return track_getMKSCTrack((int)idx);
}

bool32 ringGhost_isStockSafeSlot(u8 slot)
{
    u8 hdr[32];
    if (sub_805C680(hdr, slot) != 0)
        return FALSE;
    return ringGhost_isStockSafeHeader(hdr);
}

u32 ringGhost_trackIdToMenuIdx(u8 trackId)
{
    u32 i;
    for (i = 0; i < 20u; i++)
    {
        if ((u8)track_getMKSCTrack((int)i) == trackId)
            return i;
    }
    for (i = 0; i < 20u; i++)
    {
        if ((u8)track_getRetroTrack((int)i) == trackId)
            return 20u + i;
    }
    return 0xFFu;
}

u8 ringGhost_menuIdxToTrackId(u32 idx40)
{
    if (idx40 < 20u)
        return (u8)track_getMKSCTrack((int)idx40);
    if (idx40 < 40u)
        return (u8)track_getRetroTrack((int)(idx40 - 20u));
    return 0xFFu;
}

void ringGhost_xchgReset(void)
{
    sGhostXchgPeerDefinitive = 0u;
    sGhostXchgSendMaskLo = 0u;
    sGhostXchgSendMaskHi = 0u;
    sGhostXchgBlockedMaskLo = 0u;
    sGhostXchgSendCount = 0u;
}

void ringGhost_xchgPrepLobbySend(u16* sendBuf4)
{
    if (!sendBuf4)
        return;
    /* sendBuf4[0] carries stock 0x37E7 / 0xB7E7; stock ignores [1..3]. */
    sendBuf4[1] = RING_GHOST_XCHG_MAGIC_W1;
    sendBuf4[2] = RING_GHOST_XCHG_MAGIC_W2;
    sendBuf4[3] = 0u;
}

void ringGhost_xchgClearExtraSend(u16* sendBuf4)
{
    if (!sendBuf4)
        return;
    sendBuf4[1] = 0u;
    sendBuf4[2] = 0u;
    sendBuf4[3] = 0u;
}

void ringGhost_xchgInspectLobbyRecv(u32 connectedCount, u32 localId, u32 sioStatus, const u16* recvBuf)
{
    u32 peerId;
    const u16* peer;

    if (connectedCount != 2u || localId > 1u || !recvBuf)
    {
        sGhostXchgPeerDefinitive = 0u;
        return;
    }
    peerId = 1u - localId;
    if ((sioStatus & (1u << peerId)) == 0u)
        return;
    peer = recvBuf + peerId * 4u;
    sGhostXchgPeerDefinitive =
        (peer[1] == RING_GHOST_XCHG_MAGIC_W1 &&
         peer[2] == RING_GHOST_XCHG_MAGIC_W2) ? 1u : 0u;
}

u32 ringGhost_xchgPeerIsDefinitive(void)
{
    return (u32)sGhostXchgPeerDefinitive;
}

u32 ringGhost_xchgTrackCount(void)
{
    return sGhostXchgPeerDefinitive ? 40u : 20u;
}

u32 ringGhost_xchgListCount(void)
{
    return sGhostXchgPeerDefinitive ? 42u : 22u;
}

u32 ringGhost_xchgMaxScroll(void)
{
    return sGhostXchgPeerDefinitive ? 35u : 15u;
}

void ringGhost_xchgRefreshCatalog(u8* scene)
{
    u32 maxTracks = ringGhost_xchgTrackCount();
    u32 sendLo = 0u;
    u32 sendHi = 0u;
    u32 blockedLo = 0u;
    u32 count = 0u;
    u32 b, i;

    if (scene)
        ringGhost_xchgClearExtraSend((u16*)(scene + 0x6A4u));

    /* Fast 60-byte ReadFlash header probe per bucket 0..9 (<=600 B total instead
     * of 40 KiB) so live SIO2 multiplay never times out on full 20/40-ghost saves! */
    for (b = 0; b < 10u; b++)
    {
        s8 phys = flashReady() ? tocPlayerSector(b) : -1;
        RingGhostPackHeader packHdr;
        if (phys < 0)
            continue;

        ReadFlash((u16)(u8)phys, 8u, (u8*)&packHdr, (u32)sizeof(packHdr));
        if (packHdr.magic == RING_GHOST_ARCHIVE_MAGIC &&
            packHdr.version == RING_GHOST_ARCHIVE_VER &&
            packHdr.entryCount <= RING_GHOST_MAX_PER_SECTOR)
        {
            u32 e;
            for (e = 0; e < packHdr.entryCount; e++)
            {
                u8 tid = packHdr.entries[e].trackId;
                u32 idx40 = ringGhost_trackIdToMenuIdx(tid);
                if (idx40 >= maxTracks)
                    continue;
                if (sGhostXchgPeerDefinitive)
                {
                    if (idx40 < 32u)
                        sendLo |= (1u << idx40);
                    else
                        sendHi |= (1u << (idx40 - 32u));
                }
                else
                {
                    u8 hdr32[32];
                    bool32 safe = FALSE;
                    if ((packHdr.entries[e].origSize & RING_GHOST_CODEC_TUPLE) != 0u &&
                        packHdr.entries[e].offset + 32u <= RING_GHOST_SECTOR_SIZE)
                    {
                        ReadFlash((u16)(u8)phys, packHdr.entries[e].offset, hdr32, 32u);
                        safe = ringGhost_isStockSafeHeader(hdr32);
                    }
                    else if (loadArchiveBucketCached(b) &&
                             ringGhost_loadPrefix(RING_GHOST_CACHE_BUF, tid, hdr32, 32u) == 32u)
                    {
                        safe = ringGhost_isStockSafeHeader(hdr32);
                    }
                    if (safe)
                    {
                        if (idx40 < 32u)
                            sendLo |= (1u << idx40);
                        else
                            sendHi |= (1u << (idx40 - 32u));
                    }
                    else if (idx40 < 20u)
                    {
                        blockedLo |= (1u << idx40);
                    }
                }
            }
        }
        else
        {
            const u8* hdr32 = (const u8*)&packHdr;
            if (((u16)hdr32[2] | ((u16)hdr32[3] << 8)) != 0u)
            {
                u32 idx40 = ringGhost_trackIdToMenuIdx(hdr32[9]);
                if (idx40 < maxTracks)
                {
                    if (sGhostXchgPeerDefinitive || ringGhost_isStockSafeHeader(hdr32))
                    {
                        if (idx40 < 32u)
                            sendLo |= (1u << idx40);
                        else
                            sendHi |= (1u << (idx40 - 32u));
                    }
                    else if (idx40 < 20u)
                    {
                        blockedLo |= (1u << idx40);
                    }
                }
            }
        }
    }

    for (i = 0; i < maxTracks; i++)
    {
        u32 canSend = (i < 32u) ? ((sendLo >> i) & 1u) : ((sendHi >> (i - 32u)) & 1u);
        if (canSend)
            count++;
        if (scene && i < 20u)
            *(u32*)(scene + 0x4Cu + i * 4u) = canSend;
    }

    sGhostXchgSendMaskLo = sendLo;
    sGhostXchgSendMaskHi = sendHi;
    sGhostXchgBlockedMaskLo = blockedLo;
    sGhostXchgSendCount = count;

    if (scene)
        *(u32*)(scene + 0x4Cu + 0xB0u) = count;
}

u32 ringGhost_xchgCanSend(u32 idx40)
{
    if (idx40 >= ringGhost_xchgTrackCount())
        return 0u;
    if (idx40 < 32u)
        return (sGhostXchgSendMaskLo >> idx40) & 1u;
    return (sGhostXchgSendMaskHi >> (idx40 - 32u)) & 1u;
}

u32 ringGhost_xchgIsBlockedForStock(u32 idx40)
{
    if (sGhostXchgPeerDefinitive || idx40 >= 20u)
        return 0u;
    return (sGhostXchgBlockedMaskLo >> idx40) & 1u;
}

/* Shift-JIS little-endian 16-bit glyph helpers matching _080DA76C dialog tables. */
#define SJ_CH(c) ((u16)(((0x60u + (u32)((c) - 'A')) << 8) | 0x82u))
#define SJ_SP    ((u16)0x4081u)
#define SJ_DOT   ((u16)0x4481u)

typedef struct
{
    u32 x;
    u32 y;
    const u16* text;
    u32 pal;
    u32 width;
} RingGhostDlgEntry;

static const u16 sStockUnsafeLine0[] = {
    SJ_CH('C'), SJ_CH('A'), SJ_CH('N'), SJ_CH('N'), SJ_CH('O'), SJ_CH('T'),
    SJ_SP, SJ_CH('S'), SJ_CH('E'), SJ_CH('N'), SJ_CH('D'), 0u
};
static const u16 sStockUnsafeLine1[] = {
    SJ_CH('T'), SJ_CH('O'), SJ_SP,
    SJ_CH('O'), SJ_CH('R'), SJ_CH('I'), SJ_CH('G'), SJ_CH('I'), SJ_CH('N'), SJ_CH('A'), SJ_CH('L'), 0u
};
static const u16 sStockUnsafeLine2[] = {
    SJ_CH('G'), SJ_CH('A'), SJ_CH('M'), SJ_CH('E'), SJ_DOT, 0u
};

static const RingGhostDlgEntry sStockUnsafePrompt[] = {
    { 1u, 10u, sStockUnsafeLine0, 15u, 12u },
    { 1u, 12u, sStockUnsafeLine1, 15u, 12u },
    { 1u, 14u, sStockUnsafeLine2, 15u, 12u },
    { 0xFFFFu, 0u, NULL, 0u, 0u }
};

const void* ringGhost_xchgGetListPrompt(u32 idx40)
{
    if (ringGhost_xchgIsBlockedForStock(idx40))
        return sStockUnsafePrompt;
    return _080DA76C;
}

static bool32 xchgHasFriendTrack(const u8* scene, u32 idx40)
{
    u8 tid = ringGhost_menuIdxToTrackId(idx40);
    (void)scene;
    if (tid == 0xFFu)
        return FALSE;
    return ringGhost_hookFindTradedTrack(tid) >= 0;
}

static const void* xchgBannerSrcForTrack(const u8* scene, u32 idx40, bool32 respectLocks)
{
    u8 tid;
    const u8* trackDef;

    if (idx40 < 20u)
    {
        if (respectLocks && scene &&
            *(const u32*)(scene + 0x104u + (idx40 >> 2) * 4u) != 0u &&
            !ringGhost_xchgCanSend(idx40) &&
            !ringGhost_xchgIsBlockedForStock(idx40) &&
            !xchgHasFriendTrack(scene, idx40))
        {
            return _080A28C8;
        }
        tid = (u8)track_getMKSCTrack((int)idx40);
    }
    else if (idx40 < 40u)
    {
        u32 rIdx = idx40 - 20u;
        u8 cup = (u8)(rIdx >> 2);
        if (respectLocks &&
            save_isCupLocked(cup, 0u) != 0u &&
            save_isCupLocked(cup, 1u) != 0u &&
            save_isCupLocked(cup, 2u) != 0u &&
            !ringGhost_xchgCanSend(idx40) &&
            !xchgHasFriendTrack(scene, idx40))
        {
            return _080A4A68;
        }
        tid = (u8)track_getRetroTrack((int)rIdx);
    }
    else
    {
        return _080A28C8;
    }

    trackDef = (const u8*)gTrackDefTable[tid];
    return *(const void* const*)(trackDef + 0x30u);
}

void ringGhost_xchgQueueRowBanners(const u8* scene, u32 scroll)
{
    u32 listCount = ringGhost_xchgListCount();
    u32 row;

    for (row = 0; row < 8u; row++)
    {
        u32 item = scroll + row;
        const void* src;
        u8* dst = RING_GHOST_BANNER_BUF + row * 0x300u;

        if (item == 0u)
            src = _080BE200;
        else if (item >= listCount - 1u)
            src = _080BE344;
        else
            src = xchgBannerSrcForTrack(scene, item - 1u, TRUE);

        LZ77UnCompWram((const u32*)src, dst);
        dmaq_enqueue(dmaq_getVBlankDmaQueue(), dst,
                     (void*)(0x06005800u + row * 0x300u), 0x80000180u);
    }
}

void ringGhost_xchgQueueSingleBanner(u32 idx40, u32 vramDest, u32 slot01)
{
    u8* dst = RING_GHOST_BANNER_BUF + (slot01 & 1u) * 0x300u;
    const void* src = xchgBannerSrcForTrack(NULL, idx40, FALSE);
    LZ77UnCompWram((const u32*)src, dst);
    dmaq_enqueue(dmaq_getVBlankDmaQueue(), dst, (void*)vramDest, 0x80000180u);
}

void ringGhost_xchgPrepareCountTiles(u8* tilesBuf, u32 personalCount, u32 friendCount)
{
    if (sGhostXchgPeerDefinitive)
        ringGhost_prepareCountTiles40(tilesBuf, personalCount, friendCount);
    else
        ringGhost_prepareCountTiles(tilesBuf, personalCount, friendCount);
}
#endif /* !HOST_GHOST_TEST */
#endif

