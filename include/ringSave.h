#ifndef GUARD_RING_SAVE_H
#define GUARD_RING_SAVE_H

#include "gba/types.h"

#define RING_SAVE_NONE       0
#define RING_SAVE_FLASH      1
#define RING_SAVE_SRAM64     2
#define RING_SAVE_SRAM32     3
#define RING_SAVE_BATTERYLESS 4
#define RING_SAVE_NOR_DIRECT 5

#define RING_SAVE_ROM_SLOT_A_ADDR 0x08FC0000u
#define RING_SAVE_ROM_SLOT_B_ADDR 0x08FE0000u
#define RING_SAVE_ROM_SLOT_ADDR   RING_SAVE_ROM_SLOT_B_ADDR
#define RING_SAVE_ROM_SLOT_SIZE   0x00020000u /* 128 KB erase-block aligned */
#define RING_SAVE_TRAILER_OFFSET  0x00010000u
#define RING_SAVE_TRAILER_MAGIC   0x56534B4Du /* "MKSV" */

extern u8 gRingSaveBackend;
extern u8 gRingSaveNorProto;

u16 ringSave_detectFallback(void);
void ringSave_read(u16 sectorNum, u32 offset, void* dest, u32 size);
u32 ringSave_verifySector(u16 sectorNum, u8* src);
u16 ringSave_programSector(u16 sectorNum, u8* src);
u16 ringSave_eraseSector(u16 sectorNum);
u16 ringSave_eraseChip(void);

#endif
