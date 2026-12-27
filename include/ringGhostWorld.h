#ifndef MKSC_RING_GHOST_WORLD_H
#define MKSC_RING_GHOST_WORLD_H

#include "gba/types.h"
/* Callers in src/ include "scene.h" before "ringGhostWorld.h". */

/* Per-driver isolated world state for Time Trial vs. Ghost(s).
 * Outside Time Trial vs. Ghost(s), sGhostWorld == NULL and
 * sGhostWorldCurDriver == 0, reducing all hot-path hooks to a single branch. */
typedef struct GhostWorldState GhostWorldState;

extern GhostWorldState* sGhostWorld;
extern u16 sGhostWorldBrokenCount;
extern u8 sGhostWorldCurDriver;

/* Reset pointers/counters (called on frmheap_init and race_main exit). */
void ringGhostWorld_reset(void);

/* Seed main_seedRandom deterministically before loadtrack_loadObjects in
 * Time Trial and Time Trial Replay (curRaceStateUnknown & 0x0F00 == 0x0200). */
void ringGhostWorld_seedRng(const RaceState* state);

/* Allocate per-driver isolated tile & actor tables on raceState->frameHeap
 * when racing against 1 or 2 Ghosts in Time Trial. */
void ringGhostWorld_init(RaceState* state);

/* Tilemap read overlay called from sub_8032CA0 only when
 * sGhostWorldCurDriver > 0 && sGhostWorldBrokenCount > 0. */
u8 ringGhostWorld_lookupTile(u32 mapOffset, u8 nativeTile);

/* Breakable tile (0x82 guardrail / 0x84 ice block) handler called from
 * sub_803B110. Tracks per-driver broken state and only mutates the visible
 * tilemap/VRAM for Driver 0 (or when not racing Ghosts). */
void ringGhostWorld_onBreakTile(RaceState* state, struct Driver* driver, s32 x, s32 y);

/* Returns TRUE in collideAfterX to suppress native collision between a Ghost
 * driver and a mutable course actor (0x1008, 0x1009, 0x1012, 0x1018). */
bool32 ringGhostWorld_shouldSkipNativeCollision(const Actor* actorA, const Actor* actorB);

/* Per-driver AABB collision between Ghost drivers and isolated mutable actors,
 * invoked in col_collide immediately after ring_collideFastIwram. */
void ringGhostWorld_collideGhosts(RaceState* state);

/* Per-frame step for Ghost-side mutable course actors (0x1018 Shy Guy spawn,
 * 0x1008 independent Boo vertical bobbing, 0x1009 exact Piranha chomp lockout),
 * invoked immediately after sub_8053D9C. */
void ringGhostWorld_stepActors(RaceState* state);

/* Record that the player driver triggered a destructible tile, mutable course
 * actor, or RNG-phase hazard during Time Trial recording so the saved ghost
 * header can be marked Definitive-only (unsafe to transfer to stock MKSC). */
void ringGhostWorld_markProblematic(const struct Driver* driver);

/* Stamp stock-safety / Retro header flags into recBuf[0x09] (hdr[1]) before
 * copying a completed Time Trial recording from 0x02024400 to 0x02020400. */
void ringGhostWorld_stampHeader(u8* recBuf);

#endif /* MKSC_RING_GHOST_WORLD_H */

