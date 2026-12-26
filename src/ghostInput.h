#pragma once
#include "common.h"

/* Run-length encoded 16-bit controller input stream used for Time Trial ghosts
 * and attract-mode demos. Each entry is 3 bytes: (lowByte, highByte, runCount),
 * terminated by an entry whose runCount byte is 0xFF. */
typedef struct
{
    u8* cursor;
    s32 remainingBytes;
    s32 bufferSize;
    s32 remainingFrames;
    s32 totalFrames;
} GhostInputStream;

bool32 ghostInput_write(GhostInputStream* stream, u16 input);
bool32 ghostInput_initWriter(GhostInputStream* stream, u8* buffer, s32 size);
bool32 ghostInput_initReader(GhostInputStream* stream, u8* buffer);
u16 ghostInput_read(GhostInputStream* stream);
