#include "common.h"
#ifdef MKSC_RING
#include "gba/gba.h"
#include "ringGhostArchive.h"

/* Freestanding LZSS compressor tuned for MKSC ghost input streams (which have
 * long runs of repeated steering/gas inputs and zero-padded tails).
 * Token format:
 *   1 flag byte (8 items, MSB-first):
 *     bit = 0: 1 literal byte
 *     bit = 1: 2-byte backref:
 *       b0 = ((len - 3) << 4) | ((dist - 1) >> 8)
 *       b1 = (dist - 1) & 0xFF
 *     where len in 3..18 and dist in 1..4096. */
u32 ringGhost_compress(const u8* src, u32 srcLen, u8* dst, u32 dstCap)
{
    u32 sp = 0;
    u32 dp = 0;

    while (sp < srcLen)
    {
        u32 flagPos = dp++;
        u8 flags = 0;
        u32 bit;
        if (dp > dstCap)
            return 0;

        for (bit = 0; bit < 8 && sp < srcLen; bit++)
        {
            u32 bestLen = 0;
            u32 bestDist = 0;
            u32 maxDist = sp < 512u ? sp : 512u;
            u32 maxLen = srcLen - sp;
            u32 d;

            if (maxLen > 18u)
                maxLen = 18u;

            if (maxLen >= 3u)
            {
                u8 first = src[sp];
                for (d = 1; d <= maxDist; d++)
                {
                    if (src[sp - d] == first)
                    {
                        u32 l = 1;
                        while (l < maxLen && src[sp - d + l] == src[sp + l])
                            l++;
                        if (l > bestLen)
                        {
                            bestLen = l;
                            bestDist = d;
                            if (bestLen == maxLen)
                                break;
                        }
                    }
                }
            }

            if (bestLen >= 3u)
            {
                u32 encDist = bestDist - 1u;
                if (dp + 2u > dstCap)
                    return 0;
                flags |= (u8)(0x80u >> bit);
                dst[dp++] = (u8)(((bestLen - 3u) << 4) | ((encDist >> 8) & 0x0Fu));
                dst[dp++] = (u8)(encDist & 0xFFu);
                sp += bestLen;
            }
            else
            {
                if (dp + 1u > dstCap)
                    return 0;
                dst[dp++] = src[sp++];
            }
        }
        dst[flagPos] = flags;
    }
    return dp;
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
}

bool32 ringGhost_isArchiveSector(const u8* sectorBuf)
{
    const RingGhostPackHeader* hdr = packHeaderConst(sectorBuf);
    return hdr->magic == RING_GHOST_ARCHIVE_MAGIC &&
           hdr->version == RING_GHOST_ARCHIVE_VER &&
           hdr->entryCount <= RING_GHOST_MAX_PER_SECTOR;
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

bool32 ringGhost_store(u8* sectorBuf, u8 trackId, u8 charId, u32 totalFrames,
                       const u8* ghostData, u32 ghostLen)
{
    RingGhostPackHeader* hdr;
    u32 freeBytes, compSize;
    u8 slot;

    if (!ringGhost_isArchiveSector(sectorBuf) || ghostLen == 0 || ghostLen > 4088u)
        return FALSE;

    hdr = packHeader(sectorBuf);
    if (hdr->entryCount >= RING_GHOST_MAX_PER_SECTOR)
        return FALSE;
    if (hdr->dataEnd < RING_GHOST_DATA_START || hdr->dataEnd >= RING_GHOST_SECTOR_SIZE)
        return FALSE;

    freeBytes = RING_GHOST_SECTOR_SIZE - hdr->dataEnd;
    compSize = ringGhost_compress(ghostData, ghostLen, sectorBuf + hdr->dataEnd, freeBytes);
    if (compSize == 0 || hdr->dataEnd + compSize > RING_GHOST_SECTOR_SIZE)
        return FALSE;

    slot = hdr->entryCount++;
    hdr->entries[slot].trackId = trackId;
    hdr->entries[slot].charId = charId;
    hdr->entries[slot].compSize = (u16)compSize;
    hdr->entries[slot].offset = hdr->dataEnd;
    hdr->entries[slot].origSize = (u16)ghostLen;
    hdr->entries[slot].totalFrames = totalFrames;
    hdr->dataEnd = (u16)(hdr->dataEnd + compSize);
    return TRUE;
}

u32 ringGhost_load(const u8* sectorBuf, u8 trackId, u8* outBuf, u32 outCap)
{
    const RingGhostPackHeader* hdr;
    s32 idx;
    const RingGhostEntry* e;
    if (!ringGhost_isArchiveSector(sectorBuf))
        return 0;
    idx = ringGhost_findTrack(sectorBuf, trackId);
    if (idx < 0)
        return 0;
    hdr = packHeaderConst(sectorBuf);
    e = &hdr->entries[idx];
    if (e->origSize > outCap || (u32)e->offset + (u32)e->compSize > RING_GHOST_SECTOR_SIZE)
        return 0;
    return ringGhost_decompress(sectorBuf + e->offset, e->compSize, outBuf, e->origSize);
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
#endif
