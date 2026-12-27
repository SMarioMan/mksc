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
    return (((u32)p[0] * 131u) ^ ((u32)p[1] * 17u) ^ (u32)p[2]) & 127u;
}

u32 ringGhost_compress(const u8* src, u32 srcLen, u8* dst, u32 dstCap)
{
    extern u32 ring_ewramScratch[128];
    u16* head = (u16*)&ring_ewramScratch[0];
    u16* prev = (u16*)&ring_ewramScratch[64];
    u32 sp = 0;
    u32 dp = 0;
    u32 i;

    for (i = 0; i < 128u; i++)
    {
        head[i] = 0xFFFFu;
        prev[i] = 0xFFFFu;
    }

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
                u32 cands[6];
                u32 nc = 0;
                u32 c;

                /* Local short distances catch zero runs and 3-byte tuple repeats immediately. */
                for (c = 1u; c <= 4u && c <= sp; c++)
                    cands[nc++] = sp - c;
                if (head[h] != 0xFFFFu)
                    cands[nc++] = head[h];
                if (prev[h] != 0xFFFFu)
                    cands[nc++] = prev[h];

                for (c = 0; c < nc; c++)
                {
                    u32 pos = cands[c];
                    u32 dist = sp - pos;
                    if (dist >= 1u && dist <= 4096u &&
                        src[pos] == src[sp] && src[pos + 1u] == src[sp + 1u] && src[pos + 2u] == src[sp + 2u])
                    {
                        u32 l = 3u;
                        while (l < maxLen && src[pos + l] == src[sp + l])
                            l++;
                        if (l > bestLen)
                        {
                            bestLen = l;
                            bestDist = dist;
                            if (bestLen == maxLen)
                                break;
                        }
                    }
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
                        prev[h] = head[h];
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
                    prev[h] = head[h];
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

bool32 ringGhost_store(u8* sectorBuf, u8 trackId, u8 charId, u32 totalFrames,
                       const u8* ghostData, u32 ghostLen)
{
    RingGhostPackHeader* hdr;
    u32 freeBytes, compSize;
    u16 origTag;
    u8 slot;

    if (!ringGhost_isArchiveSector(sectorBuf) || ghostLen == 0 || ghostLen > 4088u)
        return FALSE;

    hdr = packHeader(sectorBuf);
    if (hdr->entryCount >= RING_GHOST_MAX_PER_SECTOR)
        return FALSE;
    if (hdr->dataEnd < RING_GHOST_DATA_START || hdr->dataEnd >= RING_GHOST_SECTOR_SIZE)
        return FALSE;

    freeBytes = RING_GHOST_SECTOR_SIZE - hdr->dataEnd;
    compSize = ringGhost_compressTuple(ghostData, ghostLen, sectorBuf + hdr->dataEnd, freeBytes);
    if (compSize > 0u && hdr->dataEnd + compSize <= RING_GHOST_SECTOR_SIZE)
    {
        origTag = (u16)(ghostLen | RING_GHOST_CODEC_TUPLE);
    }
    else
    {
        compSize = ringGhost_compress(ghostData, ghostLen, sectorBuf + hdr->dataEnd, freeBytes);
        if (compSize == 0 || hdr->dataEnd + compSize > RING_GHOST_SECTOR_SIZE)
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

    if (maxPersonal != 40u)
        maxPersonal = 20u;
    if (personalCount > maxPersonal)
        personalCount = maxPersonal;
    if (friendCount > 2u)
        friendCount = 2u;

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

    /* 3. Friend numerator (Tile 3): reuse stock tiles 16..17 for 1..2. */
    if (friendCount >= 1u)
    {
        const u8* src = tilesBuf + ((friendCount + 15u) << 5);
        for (i = 0; i < 32u; i++)
            tile3[i] = src[i];
    }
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
 * Slot 0 = active TT ghost, slot 1 = friend/exchange RX, slot 4 = Ghost Data preview. */
#define RING_GHOST_CACHE_BUF ((u8*)0x02023400)
#define RING_GHOST_TEMP_BUF  ((u8*)0x02022400)
#define RING_GHOST_BANNER_BUF ((u8*)0x02025400)

static u8 sCacheValid;
static u16 sCacheRecId;
static s8 sCachePhysSector;
static u32 sRetroGhostMask;
static u8 sDetailExtraTab;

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

/* Load archive bucket 0..9 into RING_GHOST_CACHE_BUF with 12-byte header validation
 * so consecutive menu queries across Course Select / Ghost Data / Records read each
 * Flash sector at most once while never serving stale data. */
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

bool32 ringGhost_hookWrite(u16 recordId, u8* buf)
{
    u8 trackId;
    u8 charFlags;
    u32 totalFrames;
    s32 dense;
    u32 bucket;
    u16 archiveRec;
    u8* scratch = RING_GHOST_CACHE_BUF;
    u8* temp = RING_GHOST_TEMP_BUF;
    u32 i;

    sCacheValid = 0;

    if (recordId < 0x20u || recordId > 0x29u || !buf)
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

    charFlags = buf[0x08];
    bucket = ringGhost_denseToBucket((u8)dense);
    archiveRec = (u16)(0x20u + bucket);

    if (readSectorAny(archiveRec, scratch))
    {
        if (!ringGhost_isArchiveSector(scratch))
        {
            u8 archGenLo = scratch[4];
            u8 archGenHi = scratch[5];
            if (isLegacyStockGhost(scratch) && scratch[0x11] != trackId)
            {
                /* Preserve existing stock uncompressed ghost when migrating
                 * its physical sector to a compressed multi-ghost bucket. */
                u8 oldTrack = scratch[0x11];
                u8 oldChar = scratch[0x08];
                u32 oldFrames = (u32)scratch[0x0A] | ((u32)scratch[0x0B] << 8);
                s32 oldDense = ringGhost_trackToDense(oldTrack);
                for (i = 0; i < RING_GHOST_SECTOR_SIZE; i++)
                    temp[i] = scratch[i];

                if (oldDense >= 0 && ringGhost_denseToBucket((u8)oldDense) == bucket)
                {
                    ringGhost_initSector(scratch, archiveRec);
                    scratch[4] = archGenLo;
                    scratch[5] = archGenHi;
                    ringGhost_upsert(scratch, oldTrack, oldChar, oldFrames, temp + 8, 4088u);
                }
                else if (oldDense >= 0)
                {
                    u16 oldRec = (u16)(0x20u + ringGhost_denseToBucket((u8)oldDense));
                    if (readSectorAny(oldRec, scratch))
                    {
                        if (!ringGhost_isArchiveSector(scratch))
                        {
                            u8 oldGenLo = scratch[4];
                            u8 oldGenHi = scratch[5];
                            ringGhost_initSector(scratch, oldRec);
                            scratch[4] = oldGenLo;
                            scratch[5] = oldGenHi;
                        }
                    }
                    else
                    {
                        ringGhost_initSector(scratch, oldRec);
                    }
                    if (ringGhost_upsert(scratch, oldTrack, oldChar, oldFrames, temp + 8, 4088u))
                        flashStorage_writeRecord(oldRec, scratch);
                    ringGhost_initSector(scratch, archiveRec);
                    scratch[4] = archGenLo;
                    scratch[5] = archGenHi;
                }
                else
                {
                    ringGhost_initSector(scratch, archiveRec);
                    scratch[4] = archGenLo;
                    scratch[5] = archGenHi;
                }
            }
            else
            {
                ringGhost_initSector(scratch, archiveRec);
                scratch[4] = archGenLo;
                scratch[5] = archGenHi;
            }
        }
    }
    else
    {
        ringGhost_initSector(scratch, archiveRec);
    }

    if (ringGhost_upsert(scratch, trackId, charFlags, totalFrames, buf + 8, 4088u))
        return flashStorage_writeRecord(archiveRec, scratch);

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
        u32 bucket = ringGhost_denseToBucket(dense);

        *(volatile u16*)0x03005C90 = 8u;
        if (dst32 && loadArchiveBucketCached(bucket) &&
            ringGhost_loadPrefix(RING_GHOST_CACHE_BUF, trackId, dst32, 32u) == 32u)
        {
            return 0;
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

    return -1;
}

s32 ringGhost_hookFindTrack(u8 trackId)
{
    s32 dense = ringGhost_trackToDense(trackId);
    u32 bucket;

    if (dense < 0)
        return -1;
    bucket = ringGhost_denseToBucket((u8)dense);
    if (loadArchiveBucketCached(bucket) &&
        ringGhost_findTrack(RING_GHOST_CACHE_BUF, trackId) >= 0)
    {
        return (s32)(RING_GHOST_VSLOT_BASE + (u32)dense);
    }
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
 *   -1   : valid archive track whose bucket cannot fit (do NOT fall through to stock!)
 *   -2   : non-archive track; caller falls through to stock slot scan */
s32 ringGhost_hookFindFreeSlot(void)
{
    const u8* ramGhost = (const u8*)0x02020400;
    u8 trackId = ramGhost[0x11];
    u32 totalFrames = (u32)ramGhost[0x0A] | ((u32)ramGhost[0x0B] << 8);
    s32 dense = ringGhost_trackToDense(trackId);
    u32 bucket;
    u16 archiveRec;
    u8* temp = RING_GHOST_TEMP_BUF;
    u8* scratch = RING_GHOST_CACHE_BUF;
    u32 i;

    if (dense < 0)
        return -2;

    bucket = ringGhost_denseToBucket((u8)dense);
    archiveRec = (u16)(0x20u + bucket);
    sCacheValid = 0;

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

    if (totalFrames == 0u ||
        ringGhost_upsert(temp, trackId, ramGhost[0x08], totalFrames, ramGhost + 8, 4088u))
    {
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
        u32 bucket = ringGhost_denseToBucket(dense);
        u32 i;

        if (loadArchiveBucketCached(bucket) &&
            ringGhost_load(RING_GHOST_CACHE_BUF, trackId, dst + 8, 4088u) > 0u)
        {
            for (i = 2u; i < RING_GHOST_LOG_HDR_SIZE; i++)
                dst[i] = RING_GHOST_CACHE_BUF[i];
            ringGhost_finalizeSectorChecksum(dst);
            return TRUE;
        }
        return FALSE;
    }

    return readSectorAny((u16)((u32)slot + 0x20u), dst);
}

bool32 ringGhost_hookLoadSlot(u16 recordId, u8* dst)
{
    if (recordId >= 0x20u && recordId < 0x20u + RING_GHOST_VSLOT_BASE + RING_GHOST_MAX_TRACKS)
        return ringGhost_hookLoadBySlot((u8)(recordId - 0x20u), dst);
    return readSectorAny(recordId, dst);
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
}

u32 ringGhost_hasRetroGhost(u32 idx)
{
    if (idx >= 20u)
        return 0u;
    return (sRetroGhostMask >> idx) & 1u;
}

u32 ringGhost_hasRetroFriendGhost(const u8* menuBase, u32 retroIdx)
{
    u32 slot;
    if (!menuBase || retroIdx >= 20u)
        return 0u;
    for (slot = 0; slot < 2u; slot++)
    {
        u32 present = *(const u32*)(menuBase + 0x11C0u + slot * 4u);
        if (present != 0u && menuBase[0x11C8u + slot] == (u8)(20u + retroIdx))
            return 1u;
    }
    return 0u;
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
    u32 i;

    if (scene)
        ringGhost_xchgClearExtraSend((u16*)(scene + 0x6A4u));

    for (i = 0; i < maxTracks; i++)
    {
        u8 tid = ringGhost_menuIdxToTrackId(i);
        s32 slot = sub_805CE3C(tid);
        u32 canSend = 0u;
        if (slot >= 0)
        {
            if (sGhostXchgPeerDefinitive || ringGhost_isStockSafeSlot((u8)slot))
            {
                canSend = 1u;
                count++;
                if (i < 32u)
                    sendLo |= (1u << i);
                else
                    sendHi |= (1u << (i - 32u));
            }
            else if (i < 20u)
            {
                blockedLo |= (1u << i);
            }
        }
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
    u32 s;
    if (!scene)
        return FALSE;
    for (s = 0; s < 2u; s++)
    {
        if (*(const u32*)(scene + 0xD8u + s * 4u) != 0u &&
            scene[0xE0u + s] == (u8)idx40)
            return TRUE;
    }
    return FALSE;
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

