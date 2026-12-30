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
#define RING_GHOST_CODEC_TUPLE_LZ 0x4000u
#define RING_GHOST_ORIG_MASK      0x3FFFu

typedef struct
{
    u32 magic;        /* 0x08..0x0B: RING_GHOST_ARCHIVE_MAGIC ("MKGA") */
    u8 version;       /* 0x0C: RING_GHOST_ARCHIVE_VER */
    u8 entryCount;    /* 0x0D: 0..RING_GHOST_MAX_PER_SECTOR */
    u16 dataEnd;      /* 0x0E..0x0F: next free byte offset from start of sector */
    u16 reserved;     /* 0x10..0x11: 0 */
    u16 mkscGhostVer; /* 0x12..0x13: MUST be 9 (flashStorage_registerSector stamps 9 before checksum!) */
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

/* Virtual slots for 8 compressed traded (friend) ghosts across Flash sectors 0x40..0x41. */
#define RING_GHOST_TRADED_VSLOT_BASE 0x50u
#define RING_GHOST_MAX_TRADED        8u

/* Native MKSC ghost save/load/UI hooks (asm/text08051f84.s & text08001B4C.s). */
bool32 ringGhost_hookWrite(u16 recordId, u8* buf);
s32 ringGhost_hookReadHeader(u8* dst32, u8 slot);
s32 ringGhost_hookFindTrack(u8 trackId);
s32 ringGhost_hookPickSaveSlot(void);
s32 ringGhost_hookFindFreeSlot(void);
bool32 ringGhost_hookLoadBySlot(u8 slot, u8* dst);
bool32 ringGhost_hookLoadSlot(u16 recordId, u8* dst);
s32 ringGhost_hookFindTradedTrack(u8 trackId);
s32 ringGhost_hookGetValidTradedSlot(u8 tradedIdx);
s32 ringGhost_hookFindFreeTradedSlot(void);
u32 ringGhost_getTradedCount(void);
void ringGhost_setEraseSlot(u8 slot);
void ringGhost_scanTradedMenu(u8* menuBase);
u32 ringGhost_hasGbaFriendGhost(u32 menuIdx);
u32 ringGhost_xchgShouldPromptOverwrite(u8* xchgMenu);

/* Unused stock ghost header byte 1 (sectorBuf[0x09], inside both the 30-byte
 * sub_805CAC0 header checksum and the 4 KiB sector checksum). Stock cartridges
 * leave this byte 0x00 and never read or modify it. */
#define RING_GHOST_HDR_FLAGS_OFF        1u
#define RING_GHOST_HDR_FLAG_PROBLEMATIC 0x01u /* broke tile or hit mutable/RNG actor */
#define RING_GHOST_HDR_FLAG_RETRO       0x02u /* Extra/SNES track (trackId >= 32) */

/* Nondestructive Ghost Exchange lobby capability signature carried in
 * sendBuf[1..2] (words ignored by unmodified stock sub_8017248). */
#define RING_GHOST_XCHG_MAGIC_W1        0x4B4Du /* "MK" */
#define RING_GHOST_XCHG_MAGIC_W2        0xDE01u /* Definitive Edition Ghost Exchange v1 */

/* Stock-safety classification from a 32-byte ghost header or saved slot. */
bool32 ringGhost_isStockSafeHeader(const u8* hdr32);
bool32 ringGhost_isStockSafeSlot(u8 slot);

/* Unified 0..39 cup-ordered track index mapping (0..19 GBA, 20..39 Extra). */
u32 ringGhost_trackIdToMenuIdx(u8 trackId);
u8 ringGhost_menuIdxToTrackId(u32 idx40);

/* Retro Time Trial ghost menu helpers (Course Select & Ghost Data Extra tab). */
void ringGhost_scanRetroMenu(u8* menuBase);
u32 ringGhost_hasRetroGhost(u32 idx);
u32 ringGhost_hasRetroFriendGhost(const u8* menuBase, u32 retroIdx);
u32 ringGhost_retroGhostMaskForTrack(const u8* menuBase, u32 retroIdx);
void ringGhost_setDetailExtra(u32 isExtra);
u32 ringGhost_resolveDetailTrack(u32 idx);

/* Ghost Exchange nondestructive peer detection, filtering, and 40-track UI helpers. */
void ringGhost_xchgReset(void);
void ringGhost_xchgPrepLobbySend(u16* sendBuf4);
void ringGhost_xchgClearExtraSend(u16* sendBuf4);
void ringGhost_xchgInspectLobbyRecv(u32 connectedCount, u32 localId, u32 sioStatus, const u16* recvBuf);
u32 ringGhost_xchgPeerIsDefinitive(void);
u32 ringGhost_xchgTrackCount(void);
u32 ringGhost_xchgListCount(void);
u32 ringGhost_xchgMaxScroll(void);
void ringGhost_xchgRefreshCatalog(u8* scene);
u32 ringGhost_xchgCanSend(u32 idx40);
u32 ringGhost_xchgIsBlockedForStock(u32 idx40);
const void* ringGhost_xchgGetListPrompt(u32 idx40);
void ringGhost_xchgQueueRowBanners(const u8* scene, u32 scroll);
void ringGhost_xchgQueueSingleBanner(u32 idx40, u32 vramDest, u32 slot01);
void ringGhost_xchgPrepareCountTiles(u8* tilesBuf, u32 personalCount, u32 friendCount);

#endif /* MKSC_RING_GHOST_ARCHIVE_H */

