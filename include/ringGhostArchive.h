#ifndef MKSC_RING_GHOST_ARCHIVE_H
#define MKSC_RING_GHOST_ARCHIVE_H

#include "gba/types.h"

/* Multi-ghost compressed archive packed inside stock 4 KiB Flash64 ghost
 * sectors (record IDs 0x20..0x29). Keeps FLASH_V124 unchanged so Flash64,
 * SRAM64, and Batteryless NOR carts all remain 100% compatible.
 *
 * Up to 4 compressed Time Trial ghosts fit in a single 4 KiB sector ->
 * up to 40 Time Trial ghosts across all 10 player ghost sectors:
 *   GBA tracks  4..23 -> dense  0..19 -> buckets (dense >> 1) = 0..9 (2 GBA/sector!)
 *   SNES tracks 32..51 -> dense 20..39 -> buckets ((dense - 20) >> 1) = 0..9
 * Spreading the 20 GBA tracks across all 10 sectors gives every GBA ghost
 * ~2,014 bytes of compressed headroom (half a 4 KiB sector) while keeping
 * room for future SNES ghosts in the same 4-entry sector format.
 *
 * Virtual slot handles 0x20..0x47 (32 + dense) uniquely identify an archived
 * track across Course Select, Ghost Data, Records, Ghost Exchange, and Time
 * Trial while keeping stock slots 0..9, friend slots 10..11, and mobile slot
 * 12 intact for legacy stock save compatibility. */
#define RING_GHOST_SECTOR_SIZE    4096u
#define RING_GHOST_LOG_HDR_SIZE   8u    /* MKSC sector header: checksum/seq/gen/recId */
#define RING_GHOST_ARCHIVE_MAGIC  0x41474B4Du /* "MKGA" */
#define RING_GHOST_ARCHIVE_VER    1u
#define RING_GHOST_MAX_PER_SECTOR 4u
#define RING_GHOST_VSLOT_BASE     0x20u
#define RING_GHOST_MAX_TRACKS     40u

typedef struct
{
    u8 trackId;       /* MKSC track ID (4..23 GBA, 32..51 SNES) */
    u8 charId;        /* stock ghost header byte 0 (character + flags) */
    u16 compSize;     /* compressed payload size in bytes */
    u16 offset;       /* byte offset from start of sector */
    u16 origSize;     /* uncompressed ghost payload size (up to 4088) */
    u32 totalFrames;  /* Time Trial finish time in frames */
} RingGhostEntry;     /* 12 bytes */

#define RING_GHOST_MKSC_VER       9u
#define RING_GHOST_CODEC_TUPLE    0x8000u
#define RING_GHOST_ORIG_MASK      0x7FFFu

typedef struct
{
    u32 magic;        /* 0x08..0x0B: RING_GHOST_ARCHIVE_MAGIC ("MKGA") */
    u8 version;       /* 0x0C: RING_GHOST_ARCHIVE_VER */
    u8 entryCount;    /* 0x0D: 0..RING_GHOST_MAX_PER_SECTOR */
    u16 dataEnd;      /* 0x0E..0x0F: next free byte offset from start of sector */
    u16 reserved;     /* 0x10..0x11: 0 */
    u16 mkscGhostVer; /* 0x12..0x13: MUST be 9 (sub_805ED18 stamps 9 before checksum!) */
    RingGhostEntry entries[RING_GHOST_MAX_PER_SECTOR];
} RingGhostPackHeader; /* 60 bytes at offset 8..67 */

#define RING_GHOST_DATA_START (RING_GHOST_LOG_HDR_SIZE + sizeof(RingGhostPackHeader))

/* Track ID <-> dense archive index (0..39) & Flash bucket (0..9) mapping. */
s32 ringGhost_trackToDense(u8 trackId);
u8 ringGhost_denseToTrack(u8 dense);
u32 ringGhost_denseToBucket(u8 dense);
u32 ringGhost_vslotToBucket(u8 slot);

/* Compress/decompress arbitrary ghost payload bytes using freestanding
 * fast hash LZSS (flag byte + literal/backref tokens). Returns output size or 0 on overflow. */
u32 ringGhost_compress(const u8* src, u32 srcLen, u8* dst, u32 dstCap);
u32 ringGhost_decompress(const u8* src, u32 srcLen, u8* dst, u32 dstCap);
u32 ringGhost_decompressPrefix(const u8* src, u32 srcLen, u8* dst, u32 prefixLen);

/* Codec 1: MKSC 3-byte ghost tuple stream + 15-word frequency palette + tuple backref.
 * Stores bytes 0..31 verbatim for <1us header prefix reads and strips zero tails. */
u32 ringGhost_compressTuple(const u8* src, u32 srcLen, u8* dst, u32 dstCap);
u32 ringGhost_decompressTuple(const u8* src, u32 srcLen, u8* dst, u32 dstCap);

/* Multi-ghost sector management (operates on a 4096-byte sector buffer). */
void ringGhost_initSector(u8* sectorBuf, u16 recordId);
bool32 ringGhost_isArchiveSector(const u8* sectorBuf);
u32 ringGhost_count(const u8* sectorBuf);
s32 ringGhost_findTrack(const u8* sectorBuf, u8 trackId);
bool32 ringGhost_remove(u8* sectorBuf, u8 trackId);
bool32 ringGhost_store(u8* sectorBuf, u8 trackId, u8 charId, u32 totalFrames,
                       const u8* ghostData, u32 ghostLen);
bool32 ringGhost_upsert(u8* sectorBuf, u8 trackId, u8 charId, u32 totalFrames,
                        const u8* ghostData, u32 ghostLen);
u32 ringGhost_load(const u8* sectorBuf, u8 trackId, u8* outBuf, u32 outCap);
u32 ringGhost_loadPrefix(const u8* sectorBuf, u8 trackId, u8* outBuf, u32 prefixLen);

/* Update MKSC's 16-bit sector checksum at sectorBuf[0..1] for Flash64 persistence. */
void ringGhost_finalizeSectorChecksum(u8* sectorBuf);

/* Patch decompressed _080B3424 count-badge tiles in-place (tiles 0..5) so
 * Ghost Exchange displays 0/20..20/20 and Ghost Data displays 0/40..40/40. */
void ringGhost_prepareCountTilesEx(u8* tilesBuf, u32 personalCount, u32 maxPersonal, u32 friendCount);
void ringGhost_prepareCountTiles(u8* tilesBuf, u32 personalCount, u32 friendCount);
void ringGhost_prepareCountTiles40(u8* tilesBuf, u32 personalCount, u32 friendCount);

/* Native MKSC ghost save/load/UI hooks (asm/text08051f84.s & text08001B4C.s). */
bool32 ringGhost_hookWrite(u16 recordId, u8* buf);
s32 ringGhost_hookReadHeader(u8* dst32, u8 slot);
s32 ringGhost_hookFindTrack(u8 trackId);
s32 ringGhost_hookPickSaveSlot(void);
s32 ringGhost_hookFindFreeSlot(void);
bool32 ringGhost_hookLoadBySlot(u8 slot, u8* dst);
bool32 ringGhost_hookLoadSlot(u16 recordId, u8* dst);

/* Retro Time Trial ghost menu helpers (Course Select & Ghost Data Extra tab). */
void ringGhost_scanRetroMenu(u8* menuBase);
u32 ringGhost_hasRetroGhost(u32 idx);
void ringGhost_setDetailExtra(u32 isExtra);
u32 ringGhost_resolveDetailTrack(u32 idx);

#endif /* MKSC_RING_GHOST_ARCHIVE_H */
