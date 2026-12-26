#pragma once
#include "common.h"

#define FLASH_SECTOR_SIZE        0x1000
#define FLASH_SECTOR_COUNT       16
#define FLASH_CHECKSUM_XOR       0x2CB4
#define FLASH_SAVE_RECORD_SIZE   0x0BF4

#define FLASH_DEVICE_FLASH       1
#define FLASH_DEVICE_DEVKIT_SRAM 2

#define FLASH_RECORD_CLASS_MASK   0xFFF0
#define FLASH_RECORD_SLOT_MASK    0x000F
#define FLASH_RECORD_MAIN_SAVE    0x0010
#define FLASH_RECORD_USER_GHOST   0x0020
#define FLASH_RECORD_TRADED_GHOST 0x0040
#define FLASH_RECORD_STAFF_GHOST  0x0080
#define FLASH_RECORD_EXTRA        0x0100

#define FLASH_MAIN_SAVE_VERSION   7
#define FLASH_GHOST_VERSION       9

typedef struct
{
    u16 checksum;
    u16 writeCount;
    u16 generation;
    u16 recordId;
} FlashRecordHeader;

typedef struct
{
    u8 deviceType;
    u8 pad01[3];
    u16 freeSectorMask;
    u16 blankSectorMask;
    u16 badSectorMask;
    u8 pad0A[2];
    s8 mainSaveSectors[2];
    s8 userGhostSectors[10];
    s8 tradedGhostSectors[2];
    s8 staffGhostSectors[1];
    s8 extraSectors[1];
    u8 freeSectorCount;
    u8 blankSectorCount;
    u8 badSectorCount;
    u8 pad1F;
    u16 minWearCount;
    u16 latestGeneration;
} FlashStorageState;

extern FlashStorageState gFlashStorage;
extern u8 gFlashSectorBuf[FLASH_SECTOR_SIZE];

bool32 flashStorage_writeSector(u16* data, u8 sector);
u16 flashStorage_findMaxGeneration(u16 recordId);
u16 flashStorage_computeChecksum(const u16* data, u16 size);
bool32 flashStorage_verifyChecksum(const u16* data, u16 size);
void flashStorage_readSector(void* dst, u8 sector, u16 offset, u16 size);
void flashStorage_resetState(void);
bool32 flashStorage_writeRecord(u16 recordId, void* data);
s8 flashStorage_getRecordSector(const FlashStorageState* state, u16 recordId);
void flashStorage_setRecordSector(FlashStorageState* state, u16 recordId, s8 sector);
void flashStorage_registerSector(FlashStorageState* state, u16* data, u16 recordId, u8 sector);
s8 flashStorage_allocSector(FlashStorageState* state);
void flashStorage_init(void);
bool32 flashStorage_readRecord(u16 recordId, void* dst);
bool32 flashStorage_readFallbackRecord(u16 recordId, void* dst);
void flashStorage_scanAllSectors(FlashStorageState* state);
u16 flashStorage_getRecordSize(const FlashStorageState* state, u16 recordId);
s8 flashStorage_findBackupSector(FlashStorageState* state, u16 recordId);
void flashStorage_formatPreserveWear(void);
void flashStorage_zeroAllSectors(void);
void flashStorage_stampRecordVersion(u16* data, u16 recordId);
bool32 flashStorage_isSectorOlderThanScratch(u8 sector);
s8 flashStorage_findLowestWearSector(FlashStorageState* state);
