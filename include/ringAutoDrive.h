#ifndef MKSC_RING_AUTO_DRIVE_H
#define MKSC_RING_AUTO_DRIVE_H

#include "gba/types.h"

/* Sample gameplay keypad bits for the local console.
 * When Auto-Drive is enabled and no physical button is pressed, synthesizes
 * standard GBA keypad bits (A/B/Left/Right/L/R) during active racing/battle
 * using native track waypoints (or Battle AI whiskers) without touching game
 * state directly. Pressing any physical button overrides Auto-Drive immediately. */
u16 ringAutoDrive_sampleKeys(u16 physicalKeys, bool32 inRingLink, u32 localPlayerId);

/* Reset stuck/retreat state (called when entering a new race/scene). */
void ringAutoDrive_reset(void);

#endif /* MKSC_RING_AUTO_DRIVE_H */
