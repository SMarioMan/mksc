#include "common.h"
#ifdef MKSC_RING
#include "gba/m4a_internal.h"
#include "scene.h"
#include "songs.h"

u16 ring_raceEffectMusic(const RaceState* state)
{
    unsigned i;
    bool32 shrunken = FALSE, invisible = FALSE;
    for (i = 0; i < state->driverCount; i++)
    {
        const Driver* driver = state->drivers[i];
        if (driver->starTimer > 0) return SONG_STAR_THEME;
        if (driver->booTimer > 0) invisible = TRUE;
        if (driver->shrinkTimer > 0) shrunken = TRUE;
    }
    /* Native music requests prioritize Star (0x10), Boo (0x08), then
     * lightning (0x04). Combine those states across the entire grid. */
    return invisible ? SONG_BOO_THEME : shrunken ? SONG_LIGHTNING_THEME : 0;
}


s8 gRingPendingPan;
u8 gRingHasPendingPan;
u32 gRingStereoPanEvents;

/* These native controls only update selected track parameters. Once the
 * selection mask is empty, remaining tracks cannot change. Preserve the
 * player's identification lock and all native byte-sized conversions. */
void m4aMPlayVolumeControl(struct MusicPlayerInfo* player, u16 selected, u16 volume)
{
    struct MusicPlayerTrack* track;
    unsigned remaining;
    s8 pan = 0;
    if (gRingHasPendingPan)
    {
        pan = gRingPendingPan;
        gRingHasPendingPan = 0;
        if (pan != 0)
            gRingStereoPanEvents++;
    }
    if (player->ident != ID_NUMBER) return;
    player->ident++;
    track = player->tracks;
    remaining = player->trackCount;
    while (remaining && selected)
    {
        if ((selected & 1) && (track->flags & MPT_FLG_EXIST))
        {
            track->volX = volume / 4;
            track->panX = pan;
            track->flags |= MPT_FLG_VOLCHG;
        }
        selected >>= 1; remaining--; track++;
    }
    player->ident = ID_NUMBER;
}

void m4aMPlayPitchControl(struct MusicPlayerInfo* player, u16 selected, s16 pitch)
{
    struct MusicPlayerTrack* track;
    unsigned remaining;
    if (player->ident != ID_NUMBER) return;
    player->ident++;
    track = player->tracks;
    remaining = player->trackCount;
    while (remaining && selected)
    {
        if ((selected & 1) && (track->flags & MPT_FLG_EXIST))
        {
            track->keyShiftX = pitch >> 8;
            track->pitX = pitch;
            track->flags |= MPT_FLG_PITCHG;
        }
        selected >>= 1; remaining--; track++;
    }
    player->ident = ID_NUMBER;
}

typedef struct
{
    u8 status;
    u8 type;
    u8 hasPanX;
    u32 ct;
    s8* cp;
    u32 fw;
    u32 freq;
    struct WaveData* wav;
} StereoChanSnap;

static StereoChanSnap sStereoSnap[6];
extern s8 ring_pcmBufferLeft[PCM_DMA_BUF_SIZE];
extern struct SoundInfo gSoundInfo;

void ring_stereoBeginFrame(struct SoundInfo* sound)
{
    u32 i, maxC = sound->maxChans;
    if (maxC > 6) maxC = 6;
    for (i = 0; i < maxC; i++)
    {
        struct SoundChannel* ch = &sound->chans[i];
        sStereoSnap[i].status = ch->statusFlags;
        if (ch->statusFlags & 0xC7)
        {
            sStereoSnap[i].type = ch->type;
            sStereoSnap[i].hasPanX = (ch->leftVolume != ch->rightVolume) ? 1 : 0;
            if (sStereoSnap[i].hasPanX)
            {
                sStereoSnap[i].ct = ch->count;
                sStereoSnap[i].cp = ch->currentPointer;
                sStereoSnap[i].fw = ch->fw;
                sStereoSnap[i].freq = ch->frequency;
                sStereoSnap[i].wav = ch->wav;
            }
        }
        else
        {
            sStereoSnap[i].hasPanX = 0;
        }
    }
}

void ring_stereoFinishFrame(struct SoundInfo* sound, s8* rightBuf)
{
    extern bool32 ringSettings_stereoPanning(void);
    u32 samples = sound->pcmSamplesPerVBlank;
    u32 offset = (u32)(rightBuf - sound->pcmBuffer);
    s8* leftBuf = ring_pcmBufferLeft + offset;
    u32 i, maxC = sound->maxChans;
    u32 words = samples >> 2;
    const u32* src32 = (const u32*)rightBuf;
    u32* dst32 = (u32*)leftBuf;

    for (i = 0; i < words; i++)
        dst32[i] = src32[i];

    if (!ringSettings_stereoPanning())
        return;

    if (maxC > 6) maxC = 6;
    for (i = 0; i < maxC; i++)
    {
        struct SoundChannel* ch = &sound->chans[i];
        s32 diff;
        u32 n, ct, fw, step;
        s8* cp;
        struct WaveData* wav;
        if (!sStereoSnap[i].hasPanX)
            continue;
        diff = (s32)ch->envelopeVolumeLeft - (s32)ch->envelopeVolumeRight;
        if (diff == 0)
            continue;
        ct = sStereoSnap[i].ct;
        cp = sStereoSnap[i].cp;
        fw = sStereoSnap[i].fw;
        wav = sStereoSnap[i].wav;
        if (!wav || !cp)
            continue;
        if (sStereoSnap[i].type & 8)
        {
            for (n = 0; n < samples; n++)
            {
                if (ct == 0)
                {
                    if (sStereoSnap[i].status & 0x10)
                    {
                        cp = (s8*)wav->data + wav->loopStart;
                        ct = wav->size - wav->loopStart;
                    }
                    else
                        break;
                }
                leftBuf[n] = (s8)(leftBuf[n] + (((s32)(*cp++) * diff) >> 8));
                ct--;
            }
        }
        else
        {
            step = sound->divFreq * sStereoSnap[i].freq;
            for (n = 0; n < samples; n += 4)
            {
                u32 w = *(u32*)(leftBuf + n);
                s32 b0 = (s8)(w & 0xFF);
                s32 b1 = (s8)((w >> 8) & 0xFF);
                s32 b2 = (s8)((w >> 16) & 0xFF);
                s32 b3 = (s8)((w >> 24) & 0xFF);
                u32 k;
                s32 out[4];
                out[0] = b0; out[1] = b1; out[2] = b2; out[3] = b3;
                for (k = 0; k < 4; k++)
                {
                    u32 adv;
                    out[k] += ((s32)(*cp) * diff) >> 8;
                    fw += step;
                    adv = fw >> 23;
                    if (adv)
                    {
                        fw &= 0x7FFFFFu;
                        if (adv >= ct)
                        {
                            if (sStereoSnap[i].status & 0x10)
                            {
                                u32 loopLen = wav->size - wav->loopStart;
                                u32 over = adv - ct;
                                if (loopLen == 0) { n = samples; break; }
                                while (over >= loopLen) over -= loopLen;
                                cp = (s8*)wav->data + wav->loopStart + over;
                                ct = loopLen - over;
                            }
                            else { n = samples; break; }
                        }
                        else { cp += adv; ct -= adv; }
                    }
                }
                *(u32*)(leftBuf + (n < samples ? n : samples - 4)) =
                    ((u32)(u8)out[0]) | (((u32)(u8)out[1]) << 8) |
                    (((u32)(u8)out[2]) << 16) | (((u32)(u8)out[3]) << 24);
            }
        }
    }
}
#endif
