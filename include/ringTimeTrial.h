#ifndef MKSC_RING_TIMETRIAL_H
#define MKSC_RING_TIMETRIAL_H

#include "gba/types.h"

/* Per-frame Time Trial QoL update (called from ring_checkRoundEnd).
 * Returns TRUE if L+R+SELECT Quick-Restart was triggered (sets finishState=1). */
bool32 ringTimeTrial_tick(void* raceState);

/* Exposed for automated verification */
extern s32 gRingTtLastDelta;
extern u16 gRingTtDeltaTimer;
extern u32 gRingTtQuickRestartCount;

#endif /* MKSC_RING_TIMETRIAL_H */
