#ifndef MKSC_RING_RUMBLE_H
#define MKSC_RING_RUMBLE_H

#include "gba/types.h"

#define RING_RUMBLE_AUTO 0u
#define RING_RUMBLE_GBP  1u
#define RING_RUMBLE_CART 2u
#define RING_RUMBLE_OFF  3u

void ringRumble_init(void);
void ringRumble_stop(void);
void ringRumble_testPulse(void);
void ringRumble_tickFrame(void);

#endif
