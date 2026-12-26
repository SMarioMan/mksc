#include "common.h"
#include "ghostInput.h"

bool32 ghostInput_write(GhostInputStream* stream, u16 input)
{
    if (stream->remainingBytes <= 0)
        return FALSE;

    stream->totalFrames++;
    if (stream->cursor[2] < 0xFE
        && (input & 0xFF) == stream->cursor[0]
        && ((input & 0xFF00) >> 8) == stream->cursor[1])
    {
        stream->cursor[2]++;
    }
    else
    {
        stream->cursor += 3;
        stream->cursor[0] = input & 0xFF;
        stream->cursor[1] = input >> 8;
        stream->cursor[2] = 1;
        stream->cursor[3] = 0;
        stream->cursor[4] = 0;
        stream->cursor[5] = 0xFF;
        stream->remainingBytes -= 3;
    }
    return TRUE;
}

bool32 ghostInput_initWriter(GhostInputStream* stream, u8* buffer, s32 size)
{
    stream->cursor = buffer;
    buffer[0] = 0;
    buffer[1] = 0;
    buffer[2] = 0;
    buffer[3] = 0;
    buffer[4] = 0;
    buffer[5] = 0xFF;
    stream->bufferSize = size;
    stream->remainingBytes = size - 6;
    stream->totalFrames = 0;
    return TRUE;
}

bool32 ghostInput_initReader(GhostInputStream* stream, u8* buffer)
{
    stream->cursor = buffer;
    stream->remainingFrames = buffer[2];
    return TRUE;
}

u16 ghostInput_read(GhostInputStream* stream)
{
    if (stream->cursor[2] == 0xFF)
        return 0;
    if (stream->remainingFrames <= 0)
    {
        stream->cursor += 3;
        stream->remainingFrames = stream->cursor[2];
    }
    stream->remainingFrames--;
    return stream->cursor[0] | (stream->cursor[1] << 8);
}
