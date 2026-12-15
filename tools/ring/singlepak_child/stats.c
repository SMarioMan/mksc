#include <stdint.h>

typedef uint8_t  u8;
typedef uint16_t u16;
typedef uint32_t u32;
typedef int16_t  s16;
typedef int32_t  s32;

typedef struct {
    u32 baseSpeed;    /* +0:  _080EBF58[ch] */
    s16 accel[16];    /* +4:  _080EBF78[ch] */
    s16 surface[6];   /* +36: _080EC078[ch] */
    u16 handling[16]; /* +48: _080EC0D8[ch] */
    u32 weight;       /* +80: _080EC6DC[ch] */
} MbCharStats;

#define MB_CHAR_STATS    ((const MbCharStats*)0x02000400)
#define mb_isMirrorOrFlag ((u32 (*)(u32))0x0200BAC5)

/* In-place replacement for mbChild's 0x02010A58 (sub_803C1BC), reading per-player
 * authentic character stats from MB_CHAR_STATS[driver[0x4C] & 3]. */
void mb_initDriverStats(u8* driver, u8* raceStatePlus24)
{
    u32 cc = raceStatePlus24[0x750];
    const MbCharStats* st = &MB_CHAR_STATS[driver[0x4C] & 3u];
    const s16* ccSpeedOffs = (const s16*)0x0202BF4C;
    u32 i;

    *(u32*)(driver + 0x8C) = (u32)((s32)st->baseSpeed + (s32)ccSpeedOffs[cc]) << 16;

    for (i = 0; i < 16; i++)
    {
        s32 v = (s32)st->accel[i] << 4;
        if (cc > 1)
        {
            v += v >> 1;
            if (v <= 49) v = 224;
        }
        *(s16*)(driver + 0xF4 + i * 2) = (s16)v;
    }

    for (i = 0; i < 16; i++)
    {
        s32 v;
        if (i <= 9)
        {
            v = -1;
        }
        else
        {
            v = (s32)st->surface[i - 10] << 4;
            if (cc == 0) v -= 128;
            else if (cc > 1 && cc <= 3) v += 160;
        }
        *(s16*)(driver + 0x114 + i * 2) = (s16)v;
    }

    for (i = 0; i < 16; i++)
        *(u16*)(driver + 0x134 + i * 2) = st->handling[i];

    *(u32*)(driver + 0x174) = 0x0202BD9Cu + cc * 76u;

    if (mb_isMirrorOrFlag(raceStatePlus24[0x751]))
        driver[0x19D] = ((const u8*)0x0202BE80)[cc];
    else
        driver[0x19D] = 0;
}
