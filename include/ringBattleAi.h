#ifndef MKSC_RING_BATTLE_AI_H
#define MKSC_RING_BATTLE_AI_H

#include "gba/types.h"
#include "../src/scene.h"

/* Bitmask of driver indices 0..7 controlled by lockstep Battle CPU AI. */
extern u8 gRingBattleCpuMask;
/* Diagnostic counter incremented each physics step Battle AI synthesizes inputs. */
extern u32 gRingBattleAiTicks;

/* Expand 1P "Choose a Game" widget table from 3 -> 4 entries (adding Battle). */
void ringBattleAi_setup1pModeMenu(u32* widgetBlock);

/* Compute target total player count for Battle Mode given human count (1..8).
 * In 1P Battle (humanCount == 1), always backfills to 4 (or 8 if Up to 8).
 * In multiplayer Battle (humanCount >= 2), respects host-authoritative setting. */
u32 ringBattleAi_targetCount(u32 humanCount);

/* Clear Battle CPU state when starting non-Battle modes or stopping Ring Link. */
void ringBattleAi_clear(void);

/* Append CPU Battle drivers (human physics path field_48 = 0x8040) for native
 * 1P Battle or Multi-Pak Battle. */
void ringBattleAi_setupNativeBattle(RaceState* state);

/* Append native racing CPU drivers (human = 0) for Multi-Pak VS mode when
 * CPU Fill is enabled (and no stock peer is connected). */
void ringBattleAi_setupNativeVs(RaceState* state);

/* Append CPU Battle drivers for Ring Link Battle using host-authoritative fill. */
void ringBattleAi_setupRingBattle(RaceState* state, u32 humanCount, u8* characters);

/* Synthesize deterministic lockstep inputs into ring_sDriverInputs[i] for all
 * drivers marked in gRingBattleCpuMask. Must run right before sub_8049850. */
void ringBattleAi_fillInputs(RaceState* state);
void ringBattleAi_stepInputs(void);

/* Compute raw GBA keypad bits (A/B/LEFT/RIGHT/L/R) for a single battle driver.
 * Shared between lockstep Battle CPUs and in-ROM Auto-Drive. */
u16 ringBattleAi_computeRawKeys(RaceState* state, u32 slot, u32 step);

#endif /* MKSC_RING_BATTLE_AI_H */
