#ifndef MKSC_RING_SINGLEPAK_H
#define MKSC_RING_SINGLEPAK_H

#include "common.h"

#ifdef MKSC_RING

/* Number of 4-course Single-Pak sets (all 5 SNES Cups = all 20 SNES race tracks). */
#define RING_SINGLEPAK_CUP_COUNT 5

/* Number of 4-character Single-Pak roster presets (distinct racers instead of 4 Yoshis). */
#define RING_SINGLEPAK_ROSTER_COUNT 3

/* Selected Single-Pak cup (0..4) and 4-character roster preset (0..2). */
extern u8 gSinglePakCup;
extern u8 gSinglePakRoster;

#ifdef MKSC_RING_SINGLEPAK_BOOT
/* Number of cartless GBAs booted into ringBootloader via auto-multiboot this session. */
extern u8 gRingMbBootedCount;

/* Probe conventional Multi-16 link for cartless GBAs in BIOS MultiBoot mode.
 * If any respond (0x720x), automatically send ringBootloader via SWI 0x25.
 * Returns number of GBAs booted in this wave (0 if none detected or failed). */
u32 ringSinglePak_probeAndBoot(void);
#endif

/* Populate Single-Pak handoff table at 0x02037850..0x020378A0 for gSinglePakCup. */
void ringSinglePak_populateHandoff(void);

/* Patch mbChild.bin EWRAM copy at 0x02002000 to widen the sky buffer from
 * 10 KiB (0x0203A100) to 13 KiB (0x0203AC00) so all 20 SNES courses/skies fit,
 * install the in-session character picker, and enable live 5-cup switching. */
void ringSinglePak_patchChildEwram(void);

/* Cycle Single-Pak cup (L/R) or 4-character roster (SELECT) on the host lobby. */
void ringSinglePak_onLobbyInput(u16 trigger);

/* Course/sky stream hooks installed at 0x020378A0 / 0x0203789C. */
u32 ringSinglePak_loadCourse(u32 stockTrackIdx, void* dst);
u32 ringSinglePak_loadSky(u32 stockTrackIdx, void* dst);

/* Returns the 4 course IDs in the given Single-Pak cup (0..4). */
const u8* ringSinglePak_getCupCourses(u32 cup);

/* Returns the 4 character IDs in the given Single-Pak roster preset (0..2). */
const u8* ringSinglePak_getRosterChars(u32 roster);

#endif /* MKSC_RING */

#endif /* MKSC_RING_SINGLEPAK_H */
