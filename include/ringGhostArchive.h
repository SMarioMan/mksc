#ifndef MKSC_RING_GHOST_ARCHIVE_H
#define MKSC_RING_GHOST_ARCHIVE_H

#include "gba/types.h"

/* Multi-ghost compressed archive packed inside stock 4 KiB Flash64 ghost
 * sectors (record IDs 0x20..0x29). Keeps FLASH_V124 unchanged so Flash64,
 * SRAM64, and Batteryless NOR carts all remain 100% compatible.
 *
 * Up to 4 compressed Time Trial ghosts fit in a single 4 KiB sector ->
 * up to 40 Time Trial ghosts across all 10 player ghost sectors. */
#define RING_GHOST_SECTOR_SIZE    4096u
#define RING_GHOST_LOG_HDR_SIZE   8u    /* MKSC sector header: checksum/seq/gen/recId */
#define RING_GHOST_ARCHIVE_MAGIC  0x41474B4Du /* "MKGA" */
#define RING_GHOST_ARCHIVE_VER    1u
#define RING_GHOST_MAX_PER_SECTOR 4u

typedef struct
{
    u8 trackId;       /* 0..39 (20 Super + 20 Extra) */
    u8 charId;        /* 0..7 */
    u16 compSize;     /* compressed payload size in bytes */
    u16 offset;       /* byte offset from start of sector */
    u16 origSize;     /* uncompressed ghost payload size (up to 4088) */
    u32 totalFrames;  /* Time Trial finish time in frames */
} RingGhostEntry;     /* 12 bytes */

typedef struct
{
    u32 magic;        /* RING_GHOST_ARCHIVE_MAGIC ("MKGA") */
    u8 version;       /* RING_GHOST_ARCHIVE_VER */
    u8 entryCount;    /* 0..RING_GHOST_MAX_PER_SECTOR */
    u16 dataEnd;      /* next free byte offset from start of sector */
    RingGhostEntry entries[RING_GHOST_MAX_PER_SECTOR];
} RingGhostPackHeader; /* 56 bytes at offset 8..63 */

#define RING_GHOST_DATA_START (RING_GHOST_LOG_HDR_SIZE + sizeof(RingGhostPackHeader))

/* Compress/decompress arbitrary ghost payload bytes using freestanding
 * LZSS+RLE (flag byte + literal/backref tokens). Returns output size or 0 on overflow. */
u32 ringGhost_compress(const u8* src, u32 srcLen, u8* dst, u32 dstCap);
u32 ringGhost_decompress(const u8* src, u32 srcLen, u8* dst, u32 dstCap);

/* Multi-ghost sector management (operates on a 4096-byte sector buffer). */
void ringGhost_initSector(u8* sectorBuf, u16 recordId);
bool32 ringGhost_isArchiveSector(const u8* sectorBuf);
u32 ringGhost_count(const u8* sectorBuf);
s32 ringGhost_findTrack(const u8* sectorBuf, u8 trackId);
bool32 ringGhost_store(u8* sectorBuf, u8 trackId, u8 charId, u32 totalFrames,
                       const u8* ghostData, u32 ghostLen);
bool32 ringGhost_upsert(u8* sectorBuf, u8 trackId, u8 charId, u32 totalFrames,
                        const u8* ghostData, u32 ghostLen);
u32 ringGhost_load(const u8* sectorBuf, u8 trackId, u8* outBuf, u32 outCap);

/* Update MKSC's 16-bit sector checksum at sectorBuf[0..1] for Flash64 persistence. */
void ringGhost_finalizeSectorChecksum(u8* sectorBuf);

/* Native MKSC ghost save/load hooks (asm/text08051f84.s, MKSC_RING builds). */
bool32 ringGhost_hookWrite(u16 recordId, u8* buf);
s32 ringGhost_hookFindTrack(u8 trackId);
s32 ringGhost_hookPickSaveSlot(void);
bool32 ringGhost_hookLoadSlot(u16 recordId, u8* dst);

#endif /* MKSC_RING_GHOST_ARCHIVE_H */
