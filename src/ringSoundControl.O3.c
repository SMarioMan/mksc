#include "common.h"
#ifdef MKSC_RING
#include "gba/m4a_internal.h"
#include "ringLink.h"
#include "ringSettings.h"
#include "scene.h"
#include "driver.h"
#include "songs.h"

u16 ring_raceEffectMusic(const RaceState* state)
{
    unsigned i;
    bool32 shrunken = FALSE, invisible = FALSE;
    for (i = 0; i < state->driverCount; i++)
    {
        const Driver* driver = state->drivers[i];
        if (driver->field24_0x6a > 0) return SONG_STAR_THEME;
        if (driver->driverHitTimer > 0) invisible = TRUE;
        if (driver->field23_0x68 > 0) shrunken = TRUE;
    }
    /* Native music requests prioritize Star (0x10), Boo (0x08), then
     * lightning (0x04). Combine those states across the entire grid. */
    return invisible ? SONG_BOO_THEME : shrunken ? SONG_LIGHTNING_THEME : 0;
}

#define MAX_PAN_TRACKS 4

typedef struct {
    const struct SongHeader* songHeader;
    const void* state;
    const void* pos;
    u16 trackMask;
    u8 playerIdx;
    u8 active;
} RingPanTrack;

s8 gRingPendingPan;
u8 gRingHasPendingPan;
const void* gRingPendingState;
const void* gRingPendingPos;
u32 gRingStereoPanEvents;

static RingPanTrack sPanTracks[MAX_PAN_TRACKS];
static u8 sActivePanCount;
static u8 sNextPanSlot;

extern s8 ring_computeStereoPanFromListener(const void* state, const void* position);

static void clearPanTrack(unsigned slot)
{
    if (sPanTracks[slot].active)
    {
        sPanTracks[slot].active = 0;
        sPanTracks[slot].songHeader = NULL;
        sPanTracks[slot].state = NULL;
        sPanTracks[slot].pos = NULL;
        sPanTracks[slot].trackMask = 0;
        if (sActivePanCount > 0)
            sActivePanCount--;
    }
}

static void clearPanTrackForPlayer(unsigned playerIdx)
{
    unsigned s;
    for (s = 0; s < MAX_PAN_TRACKS; s++)
    {
        if (sPanTracks[s].active && sPanTracks[s].playerIdx == playerIdx)
            clearPanTrack(s);
    }
}

static void clearAllPanTracks(void)
{
    unsigned s;
    for (s = 0; s < MAX_PAN_TRACKS; s++)
        sPanTracks[s].active = 0;
    sActivePanCount = 0;
}

extern void race_main(void);

void ring_updateStereoPan(void)
{
    unsigned s;
    /* Clear any unconsumed pending pan from the previous frame so it cannot
     * leak into an unrelated SFX or UI sound later. */
    gRingHasPendingPan = 0;
    gRingPendingState = NULL;
    gRingPendingPos = NULL;

    if (sActivePanCount == 0)
        return;

    if ((void*)gSceneState.sceneMainFunc != (void*)race_main ||
        !ringSettings_stereoPanning() || ring_sharedAudioEnabled())
    {
        /* Reset active tracks back to center once when switching to mono or shared audio. */
        for (s = 0; s < MAX_PAN_TRACKS; s++)
        {
            if (sPanTracks[s].active)
            {
                struct MusicPlayerInfo* player = gMPlayTable[sPanTracks[s].playerIdx].info;
                if (player->ident == ID_NUMBER && (player->status & MUSICPLAYER_STATUS_TRACK))
                {
                    struct MusicPlayerTrack* track = player->tracks;
                    unsigned remaining = player->trackCount;
                    u16 mask = sPanTracks[s].trackMask;
                    player->ident++;
                    while (remaining && mask)
                    {
                        if ((mask & 1) && (track->flags & MPT_FLG_EXIST) && track->panX != 0)
                        {
                            track->panX = 0;
                            track->flags |= MPT_FLG_VOLCHG;
                        }
                        mask >>= 1; remaining--; track++;
                    }
                    player->ident = ID_NUMBER;
                }
            }
        }
        clearAllPanTracks();
        return;
    }

    for (s = 0; s < MAX_PAN_TRACKS; s++)
    {
        struct MusicPlayerInfo* player;
        struct MusicPlayerTrack* track;
        unsigned remaining;
        u16 mask;
        s8 pan;
        if (!sPanTracks[s].active)
            continue;
        player = gMPlayTable[sPanTracks[s].playerIdx].info;
        if (player->ident != ID_NUMBER)
            continue;
        if (!(player->status & MUSICPLAYER_STATUS_TRACK) ||
            player->songHeader != sPanTracks[s].songHeader)
        {
            clearPanTrack(s);
            continue;
        }
        pan = ring_computeStereoPanFromListener(sPanTracks[s].state, sPanTracks[s].pos);
        player->ident++;
        track = player->tracks;
        remaining = player->trackCount;
        mask = sPanTracks[s].trackMask;
        while (remaining && mask)
        {
            if ((mask & 1) && (track->flags & MPT_FLG_EXIST) && track->panX != pan)
            {
                track->panX = pan;
                track->flags |= MPT_FLG_VOLCHG;
            }
            mask >>= 1; remaining--; track++;
        }
        player->ident = ID_NUMBER;
    }
}

/* These native controls only update selected track parameters. Once the
 * selection mask is empty, remaining tracks cannot change. Preserve the
 * player's identification lock and all native byte-sized conversions. */
void m4aMPlayVolumeControl(struct MusicPlayerInfo* player, u16 selected, u16 volume)
{
    struct MusicPlayerTrack* track;
    unsigned remaining, i, s, count;
    u16 origSelected = selected;
    s8 pan = 0;
    u8 hadPending = 0;
    /* MPlay[0] is BGM (has its own authored track->pan); MPlay[1] is the local
     * player's own kart engine. Neither is ever a world-space positional SFX,
     * so neither may steal a pending pan left behind by a distant caller that
     * skipped m4aMPlayVolumeControl (e.g. vol <= 0x18). */
    u8 isBgm = (player == gMPlayTable[0].info);
    u8 isLocalEngine = (player == gMPlayTable[1].info);
    const void* pendingState = NULL;
    const void* pendingPos = NULL;
    if (!isBgm && !isLocalEngine && gRingHasPendingPan)
    {
        pan = gRingPendingPan;
        pendingState = gRingPendingState;
        pendingPos = gRingPendingPos;
        hadPending = 1;
        gRingHasPendingPan = 0;
        gRingPendingState = NULL;
        gRingPendingPos = NULL;
    }
    if (player->ident != ID_NUMBER) return;
    if (hadPending && pan != 0)
        gRingStereoPanEvents++;
    player->ident++;
    track = player->tracks;
    remaining = player->trackCount;
    while (remaining && selected)
    {
        if ((selected & 1) && (track->flags & MPT_FLG_EXIST))
        {
            track->volX = volume / 4;
            if (hadPending)
                track->panX = pan;
            else if (!isBgm)
                track->panX = 0;
            track->flags |= MPT_FLG_VOLCHG;
        }
        selected >>= 1; remaining--; track++;
    }
    player->ident = ID_NUMBER;

    if (isBgm || isLocalEngine)
        return;

    count = (u32)gNumMusicPlayers;
    for (i = 0; i < count; i++)
    {
        if (gMPlayTable[i].info == player)
        {
            if (hadPending && pendingPos != NULL && pendingState != NULL &&
                origSelected != 0 && ringSettings_stereoPanning() &&
                !ring_sharedAudioEnabled())
            {
                int slot = -1;
                for (s = 0; s < MAX_PAN_TRACKS; s++)
                {
                    if (sPanTracks[s].active && sPanTracks[s].playerIdx == i)
                    {
                        slot = (int)s;
                        break;
                    }
                }
                if (slot < 0)
                {
                    for (s = 0; s < MAX_PAN_TRACKS; s++)
                    {
                        if (!sPanTracks[s].active)
                        {
                            slot = (int)s;
                            break;
                        }
                    }
                }
                if (slot < 0)
                {
                    slot = sNextPanSlot;
                    sNextPanSlot = (u8)((sNextPanSlot + 1) % MAX_PAN_TRACKS);
                }
                if (!sPanTracks[slot].active)
                    sActivePanCount++;
                sPanTracks[slot].songHeader = player->songHeader;
                sPanTracks[slot].state = pendingState;
                sPanTracks[slot].pos = pendingPos;
                sPanTracks[slot].trackMask = origSelected;
                sPanTracks[slot].playerIdx = (u8)i;
                sPanTracks[slot].active = 1;
            }
            else if (sActivePanCount > 0)
            {
                clearPanTrackForPlayer(i);
            }
            break;
        }
    }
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

#endif
