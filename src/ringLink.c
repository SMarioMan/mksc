#include "common.h"
#ifdef MKSC_RING
#include "ringLink.h"
#include "ringSettings.h"
#include "ringTimeTrial.h"
#include "ringBattleAi.h"
#include "ringAutoDrive.h"
#include "main.h"
#include "sio2.h"
#include "scene.h"
#include "driver.h"
#include "title.h"
#include "libunk/irq.h"
#include "oam.h"
#include "palette.h"
#include "track.h"
#include "map.h"
#include "ringFont.h"
#include "vcount.h"
#include "transition.h"
#include "mp2000/m4a.h"
#include "nativeGameInfo.h"
#include "singleplayer.h"
#include "menuQueries.h"
#include "ringSessionState.h"
#include "songs.h"
#include "dmaQueue.h"

/* Serial transport owns timer 2 only (lightweight RX-FIFO flush tick). Audio
 * owns timers 0/1; stock cable transports keep timer 3. All software IDs travel
 * over GBA Hardware UART (115,200 bps, 8N1, 4-byte FIFO, CTS disabled so the
 * shared SC clock line is completely unused — 100% point-to-point SO->SI). */
#define RING_UART_DATA (*(vu8*)0x0400012A)
#define RING_UART_CONTROL 0x7D83u /* UART, 115.2k, 8N1, 4B FIFO, TX+RX, IRQ, no CTS */
#define RING_UART_TX_FULL 0x0010u
#define RING_UART_RX_EMPTY 0x0020u
#define RING_UART_ERR 0x0040u
#define RING_UART_POLL_CYCLES 16384u /* ~0.98 ms safety drain; partial packets use fast-tail reload */
#define RING_RETRY_CYCLES 140448u /* 0.5 frame (~8.37 ms, ~3x 8P UART round-trip) */
#define RING_INVALID 0xFF
#define RING_IRQ __attribute__((section(".ring_irq")))

enum { DISCOVER = 1, ANNOUNCE = 2, MAP_READY = 3, COMMIT = 4, ABORT = 5, READY = 6 };
typedef struct
{
    u32 queue[16];
    u16 staged[8];
    u32 rounds, packets, errors, timeouts;
    u32 startVideoFrame;
    u16 lastShift;
    u8 head, tail, queued, seen, id, count, sequence;
    u8 enabled, owner, inFlight, complete, requested, ownReturned;
    u8 commitSent, failed, inGame, readySeen, frameStarted;
    u32 rejectedWord, rejectionReason;
    u16 committed[8];
    u8 barrierWaiting, commitPending;
    /* The local inputs were consumed before this round's COMMIT arrived. Uses
     * former padding so tools reading fixed RingState offsets are unaffected. */
    u8 roundOpen;
    u32 commitPacket;
    u8 monitor, consoleCount, mapReady, mapMask;
} RingState;
static volatile RingState sRing __attribute__((section(".ring_state")));
static volatile u32 sUartRxWord __attribute__((section(".ring_state")));
#define sPipe ring_pipe
static void ring_finishOpenRound(void);
static void ring_tryPrefetchMaster(void);
static void poll(void);
static void RING_IRQ ring_serialHandler(void);
static bool32 results_main(void);
bool32 race_main(void);
bool32 ring_prepareMapGraphics(void);
void ring_resetMapGraphics(void);

bool32 ring_isMapDisplay(void)
{
    return sRing.enabled && sRing.monitor;
}

static u32 ring_viewPlayerId(void)
{
    return sRing.monitor ? 0 : sRing.id;
}
u16 ring_sControlWords[8];
extern u16 ring_sDriverInputs[8];
u8 ring_balloonAffineIndex[8];
extern u8 ring_selectedCharacters[8];
extern u8 gSelectedCharacters[8];
extern u16 sio2_sKeyBuf[8];
void sub_804AE58(RaceState* state, int character, int human);
int spm_menuCharIdxToCharId(int menuIndex);
/* Zero means a fresh discovery; every resume destination must be nonzero. */
enum { GAME = 1, ENGINE, CHARACTERS, CUP, COURSE, ARENA };
extern u8 sSession, sResume;
extern u8 sEliminated;
static u16 sRoundEndGrace;
static u16 sRoundPrevScores[8];
enum { VS_MODE, BATTLE_MODE, GP_MODE };
extern int sGame, sBattle, sEngine, sCourse, sRetro;
extern bool8 sGpBannersInitialized;
extern u32 ring_frameTiming[5];
/* Diagnostic counts: accepted starts on each of eleven native players,
 * mixer services, missed video-frame services, longest service gap,
 * recovered segments and segments prepared after their playback deadline. */
extern u32 ring_audioTiming[16];
extern u32 ring_audioMenuStarts[11];
extern u32 ring_audioDmaOverride;
/* Preserve the queued PCM destination across a VBlank interrupt during the
 * music-player pass, applying a 2-segment (shared) or 3-segment (normal)
 * audio queue depth dynamically from the active session setting. */
u32 ring_audioMixCounter(struct SoundInfo* sound)
{
    s32 counter;
    s32 period;
    if (!sRing.enabled) return 0;
    counter = (s32)(ring_audioDmaOverride ? ring_audioDmaOverride - 1 : sound->pcmDmaCounter);
    period = (s32)sound->pcmDmaPeriod;
    if (ringSettings_activeSharedAudio())
    {
        counter -= 1;
        if (counter <= 0) counter = period;
    }
    else
    {
        counter -= 2;
        if (counter <= 0) counter += period;
    }
    return (u32)counter;
}

void ring_noteAudioStart(struct MusicPlayerInfo* player)
{
    u32 i;
    u32* starts = sRing.inGame ? ring_audioTiming : ring_audioMenuStarts;
    if (!sRing.enabled) return;
    for (i = 0; i < 11; i++)
        if (player == gMPlayTable[i].info) { starts[i]++; break; }
}
extern u32 sRenderStart;
static u32 ring_cycles(void)
{
    u32 frame, line;
    u16 ime = REG_IME;
    REG_IME = 0;
    frame = gSceneState.field14;
    line = REG_VCOUNT;
    /* IF may already be pending before the VBlank handler increments the
     * software frame. Include it while interrupts are masked for this read. */
    if (REG_IF & IRQ_MASK_VBLANK) frame++;
    REG_IME = ime;
    return frame * 280896 + (line >= 160 ? line - 160 : line + 68) * 1232;
}

void ring_profileRender(void)
{
    ring_frameTiming[1] = ring_cycles() - sRenderStart;
}

static u8 sMusicRacing, sSharedSong, sSharedFinalLap, sCourseMusicStarted;

bool32 ring_sharedAudioEnabled(void)
{
    extern bool32 ringMirror_isDefinitiveMultiPak(void);
    return (sRing.enabled || ringMirror_isDefinitiveMultiPak()) &&
           ringSettings_activeSharedAudio();
}

int ring_sharedMusicActive(void)
{
    if (!ring_sharedAudioEnabled())
        return FALSE;
    if (sRing.enabled)
        return sRing.inGame && sMusicRacing;
    return gSceneState.sceneMainFunc == race_main;
}
int ring_sharedMusicMuted(void)
{
    if (ringSettings_musicOff())
        return TRUE;
    if (!ring_sharedAudioEnabled())
        return FALSE;
    return (sRing.enabled && sRing.count && sRing.id != 0) ||
           (!sRing.enabled && sio2_sMPlayerId.mPlayerId != 0);
}
/* The stock mixer dedicates players 1/2 to the local engine/voice and
 * players 3/4 to remote racers. Keeping only local channels lets eight
 * consoles be mixed without playing each racer eight times. */
int ring_sharedAudioMuted(struct MusicPlayerInfo* player, struct SongHeader* song)
{
    extern const u16 _080ECB78[8];
    extern const u16 _080ECBC8[8][4], _080ECC08[8][4];
    extern const u16 _080ECC48[8][2], _080ECC88[8][2];
    extern bool32 ringMirror_isDefinitiveMultiPak(void);
    u32 i, character, localId;
    bool32 inRace, isBattle, isGp;
    Driver* local;
    if (!sRing.enabled && !ringMirror_isDefinitiveMultiPak()) return FALSE;
    if (sRing.enabled && sRing.monitor) return !ringSettings_directorAudio();
    if (!ringSettings_activeSharedAudio()) return FALSE;
    inRace = sRing.enabled ? sRing.inGame : (gSceneState.sceneMainFunc == race_main);
    isBattle = sRing.enabled ? sBattle : ((gSceneState.raceState.curRaceStateUnknown & 0x800) != 0);
    isGp = sRing.enabled ? (sGame == GP_MODE) : ((gSceneState.raceState.curRaceStateUnknown & 0x100) != 0);
    localId = sRing.enabled ? sRing.id : (u32)sio2_sMPlayerId.mPlayerId;
    if (player == gMPlayTable[0].info && ring_sharedMusicActive() && !isBattle &&
        (song == gSongTable[5].header || song == gSongTable[6].header || song == gSongTable[7].header))
    {
        RaceState* state = &gSceneState.raceState;
        u32 finished = 0;
        for (i = 0; i < state->driverCount; i++)
            if (state->drivers[i]->field79_0xc6 >= ((u16)((isGp ? (state->field7E6 >> 8) : 0x83) << 8))) finished++;
        /* One console finishing must not replace the other racers' music. */
        return finished < (u32)(state->driverCount - 1);
    }
    if (!inRace)
    {
        /* Mode, course and results pages replay the same host input on all
         * peers. Emit their common menu effects once. Character selection
         * keeps each console's own navigation/confirmation sounds. */
        if (sRing.enabled)
            return sRing.count && sRing.id != 0 && !sNativeCharacterMenu;
        {
            extern bool32 spm_main(void);
            return localId != 0 && gSceneState.sceneMainFunc != spm_main;
        }
    }
    if (player == gMPlayTable[3].info || player == gMPlayTable[4].info) return TRUE;
    if (player != gMPlayTable[2].info && player != gMPlayTable[6].info) return FALSE;
    if (localId >= gSceneState.raceState.driverCount) return FALSE;
    local = gSceneState.raceState.drivers[localId];
    if (!local) return FALSE;
    character = *(u32*)((u8*)local + 0x4C) & 7;
    if (player == gMPlayTable[2].info)
    {
        /* Native voice selection sometimes follows the spectator camera.
         * Every song on this mixer player is one of these eight local clips;
         * retain this console's character even when the camera changes. */
        for (i = 0; i < 2; i++)
            if (song == gSongTable[_080ECBC8[character][i]].header ||
                song == gSongTable[_080ECC08[character][i]].header ||
                song == gSongTable[_080ECC48[character][i]].header ||
                song == gSongTable[_080ECC88[character][i]].header) return FALSE;
        return TRUE;
    }
    for (i = 0; i < 8; i++)
        if (song == gSongTable[_080ECB78[i]].header)
            return i != character;
    return FALSE;
}

u16 ring_sharedMusicSong(u16 song)
{
    bool32 isBattle = sRing.enabled ? sBattle : ((gSceneState.raceState.curRaceStateUnknown & 0x800) != 0);
    /* Let the native countdown request the first course song. Physics and
     * the introductory fanfare both begin before Lakitu gives the start. */
    if (ring_sharedMusicActive() &&
        song == (isBattle ? SONG_BATTLE : track_getRaceMusic(&gSceneState.raceState)))
        sCourseMusicStarted = TRUE;
    return ring_sharedMusicActive() && song >= 5 && song <= 7 ? 5 : song;
}

int ring_keepSharedRaceMusic(void)
{
    RaceState* state = &gSceneState.raceState;
    bool32 isBattle = sRing.enabled ? sBattle : ((state->curRaceStateUnknown & 0x800) != 0);
    bool32 isGp = sRing.enabled ? (sGame == GP_MODE) : ((state->curRaceStateUnknown & 0x100) != 0);
    u32 i, finished = 0;
    if (!ring_sharedMusicActive() || ring_sharedMusicMuted() || !sCourseMusicStarted || isBattle ||
        (state->raceOptions & 0x40)) return FALSE;
    for (i = 0; i < state->driverCount; i++)
        if (state->drivers[i]->field79_0xc6 >= ((u16)((isGp ? (state->field7E6 >> 8) : 0x83) << 8))) finished++;
    /* Native local-finish cleanup stops the BGM before requesting a result
     * song. Preserve its playback position while other humans are racing. */
    return finished && finished < (u32)(state->driverCount - 1);
}
/* Derive BGM from the whole race, including shared power-up themes. Native
 * final-lap flag is bit 3. Latch it: finish/spectator setup may clear it. */
static void ring_updateSharedMusic(void)
{
    extern void m4aMPlayTempoControl(struct MusicPlayerInfo*, u16);
    RaceState* state = &gSceneState.raceState;
    extern u16 ring_raceEffectMusic(const RaceState*);
    bool32 isBattle = sRing.enabled ? sBattle : ((state->curRaceStateUnknown & 0x800) != 0);
    bool32 isGp = sRing.enabled ? (sGame == GP_MODE) : ((state->curRaceStateUnknown & 0x100) != 0);
    u32 i, fast = 0, music, effect, finished = 0, humanFinished = 0, alive = 0, aliveHumans = 0;
    if (ring_sharedMusicMuted())
    {
        if (!(gMPlayTable[0].info->status & MUSICPLAYER_STATUS_PAUSE))
            m4aMPlayStop(gMPlayTable[0].info);
        sSharedSong = 0; sSharedFinalLap = 0;
        if (!ring_sharedMusicActive()) sCourseMusicStarted = 0;
        return;
    }
    if (!ring_sharedMusicActive()) { sSharedSong = 0; sSharedFinalLap = 0; sCourseMusicStarted = 0; return; }
    if (!sCourseMusicStarted) return;
    if (state->raceOptions & 0x40) return;
    /* Physics begins during the native opening fanfare. Do not treat its
     * first tick as permission to replace a still-playing start song or
     * Rainbow Road's finite lead-in intro (SONG_COURSE_RAINBOW_INTRO = 36). */
    if ((gMPlayTable[0].info->songHeader == gSongTable[3].header ||
         gMPlayTable[0].info->songHeader == gSongTable[4].header ||
         gMPlayTable[0].info->songHeader == gSongTable[SONG_COURSE_RAINBOW_INTRO].header) &&
        (gMPlayTable[0].info->status & MUSICPLAYER_STATUS_TRACK) &&
        !(gMPlayTable[0].info->status & MUSICPLAYER_STATUS_PAUSE)) return;
    for (i = 0; i < state->driverCount; i++)
    {
        Driver* driver = state->drivers[i];
        if (driver->statusFlag & 8) fast = 1;
        if (driver->field79_0xc6 >= ((u16)((isGp ? (state->field7E6 >> 8) : 0x83) << 8)))
        {
            finished++;
            if (i < state->humanCount) humanFinished++;
        }
        if (driver->field106_0x17d)
        {
            alive++;
            if (i < state->humanCount) aliveHumans++;
        }
    }
    /* Preserve the common result jingle during native end-of-race cleanup. */
    if (isBattle)
    {
        if (alive <= 1u || (state->driverCount > state->humanCount && aliveHumans == 0u)) return;
    }
    else if (state->driverCount > state->humanCount)
    {
        if (humanFinished >= state->humanCount || finished >= state->driverCount - 1u) return;
    }
    else if (finished >= state->driverCount - 1u) return;
    fast = isBattle ? 0 : fast || sSharedFinalLap;
    music = isBattle ? 18 : track_getRaceMusic(state);
    /* Native timers belong to every racer, including CPUs. Star takes
     * priority over lightning until the last protected racer loses it. */
    effect = ring_raceEffectMusic(state);
    if (effect) music = effect;
    if (music == SONG_COURSE_RAINBOW_INTRO)
    {
        if (sSharedSong == 0)
        {
            MPlayStart(gMPlayTable[0].info, gSongTable[SONG_COURSE_RAINBOW_INTRO].header);
            sSharedSong = SONG_COURSE_RAINBOW_INTRO;
            sSharedFinalLap = 0;
            return;
        }
        music = SONG_COURSE_RAINBOW;
    }
    if (gMPlayTable[0].info->songHeader == gSongTable[19].header &&
        (gMPlayTable[0].info->status & MUSICPLAYER_STATUS_TRACK)) return;
    if (sSharedSong != music || sSharedFinalLap != fast)
    {
        if (fast && !sSharedFinalLap)
        {
            m4aSongNumStart(19);
            sSharedSong = music; sSharedFinalLap = fast;
            return;
        }
        MPlayStart(gMPlayTable[0].info, gSongTable[music].header);
        sSharedSong = music; sSharedFinalLap = fast;
    }
    /* A finite final-lap cue finishes before returning to the common theme. */
    if (gMPlayTable[0].info->songHeader == gSongTable[19].header &&
        (gMPlayTable[0].info->status & MUSICPLAYER_STATUS_TRACK)) return;
    if (gMPlayTable[0].info->songHeader != gSongTable[music].header)
        MPlayStart(gMPlayTable[0].info, gSongTable[music].header);
    m4aMPlayTempoControl(gMPlayTable[gSongTable[music].ms].info, fast ? 320 : 256);
}

bool32 ring_ignoreLocalMusic(void)
{
    return ring_sharedMusicActive() && sCourseMusicStarted;
}

void ring_prepareGpGrid(RaceState* state)
{
    u32 i, rank;
    Driver** order = state->rankedDrivers;
    if (!sRing.enabled || sGame != GP_MODE) return;
    /* Native GP assumes one human. Recreate our shared roster after its
     * single-player CPU setup, then assign every human a separate grid slot. */
    state->driverCount = sRing.count;
    for (i = sRing.count; i < 8; i++)
        sub_804AE58(state, spm_menuCharIdxToCharId(sCharacters[i]), 0);
    for (i = 0; i < 8; i++)
    {
        if (sGPRace)
        {
            for (rank = 0; rank < 8 && sPlaces[rank] != i; rank++);
            if (rank == 8) rank = i;
        }
        else rank = i < sRing.count ? 8 - sRing.count + i : i - sRing.count;
        state->drivers[i]->finishData = rank * 2;
        state->drivers[i]->gpPos32s = sGPPoints[i];
        order[rank] = state->drivers[i];
    }
}

void ring_updateGpFinishBanners(void)
{
    NativeFinishBanner* banners = sub_800EDDC()->rows.banners;
    extern void race_updateFinishBanners(int stagger);
    u32 i;
    if (!sRing.enabled || sGame != GP_MODE) return;
    /* Stock multiplayer initialization leaves character 8 in these shared
     * records. GP expects -1 until each racer finishes; 8 reads past its
     * eight-name table into compressed course art and corrupts the tilemap.
     * Initialize once at rendering time, after native menu setup. Result
     * rows reuse the same memory between races, so even an in-range character
     * cannot identify a valid banner on the next race's first frame. Let the
     * original updater add newly finished racers with normal timing. */
    for (i = 0; i < 8; i++)
        if (!sGpBannersInitialized || banners[i].character < -1 || banners[i].character >= 8)
        {
            banners[i].column = banners[i].slideTick = banners[i].delay = 0;
            banners[i].character = -1;
        }
    sGpBannersInitialized = TRUE;
    race_updateFinishBanners(1);
}

static u32 sLastAudioFrame;
static volatile bool32 sGraphicsReady;
static volatile u32 sVideoTick;
extern u32 sTickEpochFrame, sTickEpochRound;
extern bool32 sTickEpochStarted;

void ring_newVideoFrame(void)
{
    sVideoTick = gSceneState.field14 + 1;
}

void ring_queueGraphics(void)
{
    extern bool32 ringDirector_is3D(void);
    bool32 inActiveRace;
    if (sRing.monitor && sRing.inGame &&
        (gSceneState.sceneMainFunc == race_main || gSceneState.sceneMainFunc == results_main) &&
        !ringDirector_is3D())
    {
        if (!ring_prepareMapGraphics()) sRing.failed = TRUE;
    }
    else
        ring_prepareIdentityGraphics();
    inActiveRace = sRing.enabled && sRing.inGame && sTickEpochStarted &&
                   sRing.count >= 2 &&
                   gSceneState.sceneMainFunc == race_main &&
                   (*(vu16*)0x03004F50 & 0x1C00u) == 0u;
    sPipe.active = (u8)inActiveRace;
    if (inActiveRace)
    {
        sPipe.autoKeys = ringAutoDrive_sampleKeys(0, TRUE, sRing.id);
        if (sRing.owner)
            ring_tryPrefetchMaster();
    }
    sGraphicsReady = TRUE;
}

bool32 ring_canPublishGraphics(void)
{
    return !sRing.enabled || !sRing.inGame ||
           (sGraphicsReady && (!sTickEpochStarted || sVideoTick != sPipe.lastPublishVideoTick));
}

bool32 ring_canPublishLateGraphics(void)
{
    /* Menus and native load/countdown handshakes retain one VBlank barrier.
     * Only the initialized physics loop may consume the late-publish path. */
    return sRing.enabled && sRing.inGame && sTickEpochStarted && ring_canPublishGraphics();
}

void ring_graphicsPublished(void)
{
    sGraphicsReady = FALSE;
    sPipe.lastPublishVideoTick = sVideoTick;
}

void ring_waitGraphics(void)
{
    extern bool32 main_tryPublishRingGraphics(void);
    while (sRing.enabled && sGraphicsReady)
    {
        u32 startFrame;
        if (main_tryPublishRingGraphics()) break;
        /* Mix any due audio during idle pre-VBlank scanlines so a console that
         * crossed a VBlank does not defer a 2-frame catchup into the next tick. */
        ring_serviceAudio();
        if (sRing.owner && sPipe.active)
            ring_tryPrefetchMaster();
        if (!sGraphicsReady) break;
        startFrame = gSceneState.field14;
        /* Avoid VBlankIntrWait()'s BIOS IME=0 loop, which stalls SIO IRQs on
         * every non-VBlank wakeup while waiting for graphics publication. */
        while (sRing.enabled && *(volatile bool32*)&sGraphicsReady &&
               *(volatile u32*)&gSceneState.field14 == startFrame)
        {
            if (sRing.owner && sPipe.active && !sRing.requested &&
                sPipe.netRounds == sRing.rounds)
                ring_tryPrefetchMaster();
            if (!(REG_SIOCNT & RING_UART_RX_EMPTY) ||
                (sRing.queued && !(REG_SIOCNT & RING_UART_TX_FULL)))
                poll();
        }
        /* Service retries and newly due audio while waiting for publication. */
        if (sGraphicsReady)
        {
            poll();
            ring_serviceAudio();
        }
    }
}

static bool32 ring_mixAudioSegment(u32 counter, u32 deadline)
{
    bool32 available = SOUND_INFO_PTR->ident == ID_NUMBER;
    ring_audioDmaOverride = counter + 1;
    m4aSoundMain();
    if (sRing.enabled && available && gSceneState.field14 >= deadline)
    {
        ring_audioTiming[15]++;
        return FALSE;
    }
    return available;
}

static void ring_mixFrameAudio(void)
{
    struct SoundInfo* sound = SOUND_INFO_PTR;
    u16 ime = REG_IME;
    u32 frame, counter, started, gap;
    REG_IME = 0;
    frame = gSceneState.field14;
    counter = sound->pcmDmaCounter;
    REG_IME = ime;
    if (frame == sLastAudioFrame) return;
    started = ring_cycles();
    gap = frame - sLastAudioFrame;
    if (sRing.enabled)
    {
        ring_audioTiming[11]++;
        if (gap > 1) ring_audioTiming[12] += gap - 1;
        if (gap > ring_audioTiming[13]) ring_audioTiming[13] = gap;
    }
    sLastAudioFrame = frame;
    ring_updateSharedMusic();
    if (sRing.enabled && gap > 1)
    {
        u32 missing = gap - 1, offset;
        if (missing > 2) missing = 2;
        for (offset = missing; offset; offset--)
        {
            u32 previous = counter + offset;
            if (previous > sound->pcmDmaPeriod) previous -= sound->pcmDmaPeriod;
            if (ring_mixAudioSegment(previous, frame + 3 - offset)) ring_audioTiming[14]++;
            ring_updateSharedMusic();
        }
    }
    ring_mixAudioSegment(counter, frame + 3);
    ring_audioDmaOverride = 0;
    ring_frameTiming[4] = ring_cycles() - started;
}

/* The serial wait loop and each driver update check this frequently. Keep
 * the common already-serviced path separate from the mixer's register/stack
 * setup, and snapshot the frame/counter atomically only when mixing. */
extern void ring_runOnAudioStack(void (*fn)(void));

void ring_serviceAudio(void)
{
    if (gSceneState.field14 != sLastAudioFrame) ring_runOnAudioStack(ring_mixFrameAudio);
}

static void ring_tryPrefetchMaster(void);

/* Routine mixing belongs inside the post-publication input train, where
 * serial clocks and PCM synthesis overlap. The two-segment queue still
 * requires an early rescue if rendering crosses an additional video frame. */
void ring_serviceRenderAudio(void)
{
    u32 diff = gSceneState.field14 - sLastAudioFrame;
    if (diff > 1u && (diff > 2u || ringSettings_activeSharedAudio()))
        ring_runOnAudioStack(ring_mixFrameAudio);
    if (sRing.owner && sPipe.active)
        ring_tryPrefetchMaster();
}

static bool32 results_main(void);

bool32 ring_preserveRaceDisplay(void)
{
    return gSceneState.sceneMainFunc == results_main;
}
/* Background driver updates may finish the last racer after the page opens.
 * Those native race cues must not replace the results theme. */
bool32 ring_linkAudioBlocked(struct MusicPlayerInfo* player, struct SongHeader* song)
{
    extern const struct Song gSongTable[];
    if (sRing.enabled && sRing.monitor && !ringSettings_directorAudio()) return TRUE;
    if (!ring_preserveRaceDisplay()) return FALSE;
    /* Coasting updates still adjust and restart the race's two engine
     * players. Results retain the moving world, with a quiet engine mix. */
    if (player == gMPlayTable[1].info || player == gMPlayTable[3].info) return TRUE;
    return player == gMPlayTable[0].info &&
        song != gSongTable[sGame == GP_MODE ? SONG_014 : SONG_017].header;
}
static bool32 connectionError_main(void);


/* CRC-7/0x45 (x^7 + x^6 + x^2 + 1), proven HD=4 (0 1/2/3-bit escapes) over 21 data bits. */
static const u8 sCrc7[16] = {
    0x00, 0x45, 0x4F, 0x0A, 0x5B, 0x1E, 0x14, 0x51,
    0x73, 0x36, 0x3C, 0x79, 0x28, 0x6D, 0x67, 0x22,
};

/* Scaled OAM coordinates use small numerators and positive scales. The
 * reciprocal estimate is at most one below truncation toward zero; testing
 * the remainder restores the exact BIOS quotient without invoking a SWI. */
const u16 ring_sSpriteReciprocal[] = {
#include "ringReciprocal.inc"
};

static u8 __attribute__((noinline)) RING_IRQ checksum(u32 value)
{
    u32 data = value >> 11;
    u32 c = 0x7Fu;
    int sh;
    if (((data >> 20) ^ (c >> 6)) & 1u)
        c = ((c << 1) & 0x7Fu) ^ 0x45u;
    else
        c = (c << 1) & 0x7Fu;
    for (sh = 16; sh >= 0; sh -= 4)
        c = ((c << 4) & 0x7Fu) ^ sCrc7[((c >> 3) ^ (data >> sh)) & 0xFu];
    return (u8)(c ^ 0x55u);
}

static u32 packet(u32 type, u32 node, u32 sequence, u32 payload)
{
    u32 word = (type & 7u) << 29 | (node & 7u) << 26 | (sequence & 3u) << 24 | (payload & 0x1FFFu) << 11;
    return word | ((u32)checksum(word) << 4);
}

/* Cold diagnostic snapshot: preserves the first failure and live SIO registers
 * in EWRAM before ring_stop() clears REG_SIOCNT. Kept outside .ring_irq. */
static u8 ring_inferFailCode(u8 fallback, u32 word)
{
    if (ring_diag.failCode) return ring_diag.failCode;
    if (fallback != RING_FAIL_INTERNAL) return fallback;
    if (sRing.rejectionReason == 1) return RING_FAIL_QUEUE_FULL;
    if (sRing.rejectionReason == 2) return RING_FAIL_BAD_CRC;
    if (sRing.rejectionReason == 4) return RING_FAIL_ABORT_PACKET;
    if (sRing.rejectionReason == 3)
    {
        switch (word >> 29)
        {
        case READY: return RING_FAIL_READY_MISMATCH;
        case MAP_READY: return RING_FAIL_MAP_READY_INVALID;
        case COMMIT: return RING_FAIL_COMMIT_INVALID;
        default: return RING_FAIL_UNKNOWN_TYPE;
        }
    }
    return RING_FAIL_INTERNAL;
}

static void ring_captureDiag(u8 failCode, u32 word)
{
    if (ring_diag.captured) return;
    ring_diag.captured = TRUE;
    ring_diag.failCode = ring_inferFailCode(failCode, word);
    ring_diag.rejectedWord = word;
    ring_diag.siocnt = REG_SIOCNT;
    ring_diag.rcnt = REG_RCNT;
    ring_diag.packets = sRing.packets;
    ring_diag.rounds = sRing.rounds;
    ring_diag.errors = sRing.errors;
    ring_diag.timeouts = sRing.timeouts;
    ring_diag.elapsedFrames = gSceneState.field14 - sRing.startVideoFrame;
    ring_diag.owner = sRing.owner;
    ring_diag.id = sRing.id;
    ring_diag.count = sRing.count;
    ring_diag.consoleCount = sRing.consoleCount;
    ring_diag.sequence = sRing.sequence;
    ring_diag.seen = sRing.seen;
    ring_diag.readySeen = sRing.readySeen;
    ring_diag.flags = (sRing.inFlight ? 1 : 0) | (sRing.frameStarted ? 2 : 0) |
                      (sRing.complete ? 4 : 0) | (sRing.requested ? 8 : 0) |
                      (sRing.ownReturned ? 16 : 0) | (sRing.commitPending ? 32 : 0);
}

static void __attribute__((noinline)) RING_IRQ ring_uartPumpTx(void)
{
    volatile u8* buf = (volatile u8*)sRing.queue;
    while (sRing.queued && !(REG_SIOCNT & RING_UART_TX_FULL))
    {
        RING_UART_DATA = buf[sRing.head];
        sRing.head = (sRing.head + 1) & 63;
        sRing.queued--;
    }
}

/* Self-synchronizing 4-byte MSB-framed UART packet encoding (1:1 with 4B FIFO):
 * Byte 0 has bit 7 = 1 (unambiguous frame start); Bytes 1..3 have bit 7 = 0. */
static void RING_IRQ enqueue(u32 word)
{
    u16 previousIme = REG_IME;
    volatile u8* buf = (volatile u8*)sRing.queue;
    u32 t;
    REG_IME = 0;
    if (sRing.queued > 60)
    {
        sRing.rejectedWord = word;
        sRing.rejectionReason = 1;
        sRing.errors++;
        sRing.failed = TRUE;
        REG_IME = previousIme;
        return;
    }
    t = sRing.tail;
    buf[t] = (u8)(0x80u | ((word >> 25) & 0x7Fu)); t = (t + 1) & 63;
    buf[t] = (u8)((word >> 18) & 0x7Fu);           t = (t + 1) & 63;
    buf[t] = (u8)((word >> 11) & 0x7Fu);           t = (t + 1) & 63;
    buf[t] = (u8)((word >> 4) & 0x7Fu);            t = (t + 1) & 63;
    sRing.tail = (u8)t;
    sRing.queued += 4;
    ring_diag.lastTx = word;
    ring_uartPumpTx();
    REG_IME = previousIme;
}

static void beginCommit(void)
{
    /* READY already carries each input. FIFO forwarding places COMMIT after
     * every READY at the owner, so all inputs precede it at every receiver. */
    sRing.ownReturned = sRing.complete = 0;
    sRing.commitSent = TRUE;
    sRing.startVideoFrame = gSceneState.field14;
    sRing.frameStarted = TRUE;
    sRing.commitPacket = ring_cycles();
    enqueue(packet(COMMIT, 0, sRing.sequence, 0));
    sRing.requested = FALSE;
}

/* Discovery runs once per connection, outside the hot IRQ text region. */
static bool32 receiveDiscovery(u32 word, u32 type, u32 payload)
{
    /* Discovery counts physical consoles, independently of the game's eight
     * input slots. Every console runs the same image; IDs 8..15 forward the
     * shared input vector and render the course map without submitting keys. */
    u32 racers;
    if (sRing.inGame || !payload || payload > 16) { ring_diag.failCode = RING_FAIL_DISCOVER_RANGE; return FALSE; }
    racers = payload < 8 ? payload : 8;
    if (type == DISCOVER)
    {
        if (sRing.owner)
        {
            if (payload < 2) { ring_diag.failCode = RING_FAIL_DISCOVER_OWNER; return FALSE; }
            sRing.count = racers;
            ring_diag.consoleCount = payload;
            enqueue(packet(ANNOUNCE, 0, 0, payload));
        }
        else
        {
            if (payload >= 16 || sRing.inGame) { ring_diag.failCode = RING_FAIL_DISCOVER_PEER; return FALSE; }
            sRing.head = sRing.tail = sRing.queued = sRing.seen = 0;
            sRing.sequence = sRing.count = 0;
            sRing.id = payload;
            sRing.monitor = payload >= 8;
            enqueue(packet(DISCOVER, 0, 0, payload + 1));
        }
    }
    else
    {
        if (payload < 2 || sRing.id >= payload) { ring_diag.failCode = RING_FAIL_ANNOUNCE_INVALID; return FALSE; }
        sRing.count = racers;
        sRing.consoleCount = payload;
        sRing.mapMask = payload > 8 ? (1 << (payload - 8)) - 1 : 0;
        sio2_sMPlayerId.mPlayerId = ring_viewPlayerId();
        sio2_sMPlayerId.playerCount = racers;
        sio2_sMPlayerId.field_16 = 0x8001;
        if (!sRing.owner) enqueue(word);
        else sRing.complete = TRUE;
    }
    return TRUE;
}

/* Only map consoles emit this cold control packet. Keep its validation out
 * of the tight IWRAM budget used by ordinary racer/idle serial interrupts. */
static bool32 receiveMapReady(u32 word, u32 node, u32 seq, u32 id)
{
    if (!sRing.mapMask || node || id < 8 || id >= sRing.consoleCount) return FALSE;
    if (sPipe.committedRounds && seq == ((sRing.sequence + 3) & 3))
    {
        if (!sRing.owner) enqueue(word);
        return TRUE;
    }
    if (seq != sRing.sequence || !sRing.count) return FALSE;
    if (!sRing.frameStarted && id == sRing.id) sRing.ownReturned = TRUE;
    if (sRing.owner) sRing.mapReady |= 1 << (id - 8);
    else enqueue(word);
    if (sRing.owner && sRing.requested && !sRing.frameStarted && sRing.ownReturned &&
        sRing.readySeen == (1 << sRing.count) - 1 && (sPipe.active || sRing.mapReady == sRing.mapMask))
        beginCommit();
    return TRUE;
}

static void __attribute__((noinline)) ring_pipeVectorDone(void)
{
    u32 i;
    if (sPipe.netRounds == sPipe.committedRounds && (!sRing.monitor || sRing.requested))
    {
        u32 slot = sPipe.netRounds & 3u;
        for (i = 0; i < 8; i++)
            sPipe.inputs[slot][i] = sRing.staged[i];
        sPipe.netRounds++;
    }
}

static void __attribute__((noinline)) ring_startNetRound(u16 localPayload);

static void __attribute__((noinline)) ring_pipeCommitDone(u32 word)
{
    u32 i;
    ring_pipeVectorDone();
    sRing.commitPending = FALSE;
    for (i = 0; i < 8; i++)
        sRing.committed[i] = sRing.staged[i];
    sRing.seen = sRing.readySeen = sRing.mapReady = 0;
    sPipe.committedRounds++;
    sRing.sequence = (sRing.sequence + 1u) & 3u;
    sRing.complete = TRUE;
    sRing.requested = sRing.frameStarted = FALSE;
    if (!sRing.owner)
        enqueue(word);
    else if (sPipe.active && sRing.consoleCount > 8 && sPipe.netRounds == sRing.rounds &&
             gSceneState.sceneMainFunc == race_main && (*(vu16*)0x03004F50 & 0x1C00u) == 0u)
    {
        u16 localKeys = (u16)(~REG_KEYINPUT & 1023u);
        if (!localKeys) localKeys = sPipe.autoKeys;
        ring_startNetRound(localKeys);
    }
}

/* Caller must hold REG_IME = 0 (or be inside IRQ handler). */
static void __attribute__((noinline)) ring_startNetRound(u16 localPayload)
{
    sRing.complete = FALSE;
    sRing.requested = TRUE;
    sRing.ownReturned = FALSE;
    if (!sRing.monitor)
    {
        sRing.staged[sRing.id] = localPayload;
        sRing.seen |= (u8)(1u << sRing.id);
        sRing.readySeen |= (u8)(1u << sRing.id);
    }
    sRing.frameStarted = FALSE;
    sRing.startVideoFrame = gSceneState.field14;
    sRing.commitPacket = ring_cycles();
    if (sRing.count)
    {
        if (sRing.monitor)
        {
            /* During active pipelined racing, spectators have no game inputs;
             * omitting 8 MAP_READY packets saves 32B (~46.6k cycles/frame) on 16P.
             * Leave ownReturned = FALSE so if the master has not entered sPipe.active
             * yet due to VBlank phase skew, ring_serviceRetries() delivers MAP_READY. */
            if (!sPipe.active)
                enqueue(packet(MAP_READY, 0, sRing.sequence, sRing.id));
        }
        else
            enqueue(packet(READY, sRing.id, sRing.sequence, localPayload));
        if (sRing.seen == (u8)((1u << sRing.count) - 1u))
            ring_pipeVectorDone();
    }
}

static void __attribute__((noinline)) ring_pipeSlaveReply(void)
{
    if (sPipe.active && !sRing.owner && !sRing.requested && !sRing.frameStarted &&
        sPipe.netRounds == sPipe.committedRounds &&
        (sPipe.netRounds - sRing.rounds) < 2u)
    {
        u16 localKeys = (u16)(~REG_KEYINPUT & 1023u);
        if (!localKeys) localKeys = sPipe.autoKeys;
        ring_startNetRound((u16)(localKeys | (*(vu16*)0x03004F50 & 0x1C00u)));
    }
}

static void ring_tryPrefetchMaster(void)
{
    u16 ime;
    u32 vcount;
    u32 minLine;
    u16 localKeys;
    if (!sRing.enabled || sRing.failed || !sRing.owner || !sPipe.active || sRing.count < 2)
        return;
    if (gSceneState.sceneMainFunc != race_main || (*(vu16*)0x03004F50 & 0x1C00u) != 0u)
        return;
    if (sRing.requested || sRing.frameStarted ||
        sPipe.netRounds != sPipe.committedRounds ||
        sPipe.netRounds != sRing.rounds)
        return;
    vcount = REG_VCOUNT;
    minLine = sRing.consoleCount > 8 ? 0u : 72u;
    if (!((vcount >= minLine && vcount < 160u) || gSceneState.field14 != sPipe.lastPrefetchFrame))
        return;
    localKeys = ringAutoDrive_sampleKeys((u16)(~REG_KEYINPUT & 1023u), TRUE, 0);
    ime = REG_IME;
    REG_IME = 0;
    if (!sRing.failed && !sRing.requested && !sRing.frameStarted &&
        sPipe.netRounds == sPipe.committedRounds &&
        sPipe.netRounds == sRing.rounds)
    {
        ring_startNetRound((u16)(localKeys | (*(vu16*)0x03004F50 & 0x1C00u)));
    }
    REG_IME = ime;
}

/* Deterministic hardware VCount scanline-72 (0x48 horizon split) prefetch trigger.
 * Fires with zero main-loop jitter on every race frame so the 8-player READY wave
 * (~71 scanlines) finishes ~17 scanlines before VBlank even under heavy rendering. */
void ring_vcountPrefetch(void)
{
    u32 vcount;
    u16 localKeys;
    if (!sRing.enabled || sRing.failed || !sRing.owner || !sPipe.active || sRing.count < 2)
        return;
    if (gSceneState.sceneMainFunc != race_main || (*(vu16*)0x03004F50 & 0x1C00u) != 0u)
        return;
    if (sRing.requested || sRing.frameStarted ||
        sPipe.netRounds != sPipe.committedRounds ||
        sPipe.netRounds != sRing.rounds)
        return;
    vcount = REG_VCOUNT;
    if (vcount < 64u || vcount >= 160u)
        return;
    localKeys = (u16)(~REG_KEYINPUT & 1023u);
    if (!localKeys) localKeys = sPipe.autoKeys;
    ring_startNetRound((u16)(localKeys | (*(vu16*)0x03004F50 & 0x1C00u)));
}

static void __attribute__((noinline)) receiveCold(u32 word, u32 kind)
{
    if (kind == 3)
    {
        u32 mask = (1u << sRing.count) - 1u;
        if (word == 0 && !sRing.owner && !sRing.requested)
            ring_pipeSlaveReply();
        if (sRing.seen == mask)
            ring_pipeVectorDone();
        if (sRing.owner && sRing.requested && !sRing.frameStarted && sRing.ownReturned &&
            sRing.readySeen == mask && (sPipe.active || sRing.mapReady == sRing.mapMask))
            beginCommit();
        if (!sRing.owner && sRing.commitPending && sRing.seen == mask)
            ring_pipeCommitDone(packet(COMMIT, 0, sRing.sequence, 0));
        return;
    }
    if (kind == 4)
    {
        ring_pipeCommitDone(word);
        return;
    }
    if (kind == 1 || kind == 2)
    {
        sRing.rejectedWord = word;
        sRing.errors++;
        if (!sRing.owner) ring_diag.resyncPending = TRUE;
        if (++ring_diag.badCrcStreak >= 32)
        {
            sRing.rejectionReason = kind == 1 ? 2 : 3;
            sRing.failed = TRUE;
        }
        return;
    }
    {
        u32 type = word >> 29;
        u32 node = (word >> 26) & 7;
        u32 seq = (word >> 24) & 3;
        u32 payload = (word >> 11) & 0x1FFF;
        switch (type)
        {
        case DISCOVER:
        case ANNOUNCE:
            if (node || seq || !receiveDiscovery(word, type, payload)) goto invalid;
            break;
        case MAP_READY:
            if (!receiveMapReady(word, node, seq, payload)) goto invalid;
            break;
        case ABORT:
            if (node || seq || payload) goto invalid;
            sRing.rejectedWord = word;
            sRing.rejectionReason = 4;
            sRing.failed = TRUE;
            if (!sRing.owner)
                enqueue(word);
            break;
        default:
            goto invalid;
        }
        ring_diag.badCrcStreak = 0;
        ring_diag.goodWords++;
        return;
    }
invalid:
    sRing.rejectedWord = word;
    sRing.errors++;
    if (!sRing.owner) ring_diag.resyncPending = TRUE;
    if (++ring_diag.badCrcStreak >= 32)
    {
        sRing.rejectionReason = 3;
        sRing.failed = TRUE;
    }
}

static void RING_IRQ receive(u32 word)
{
    u32 type, node, seq, payload;
    /* Unarmed/open neighbours shift their idle level. No valid packet uses
     * either word; COMMIT replay recovers a transient missed shift. */
    if (!word)
        return;
    if (word == 0xFFFFFFFF)
    {
        ring_diag.ffWords++;
        return;
    }
    ring_diag.lastRx = word;
    if (((word >> 4) & 0x7Fu) != checksum(word))
    {
        receiveCold(word, 1);
        return;
    }
    type = word >> 29;
    node = (word >> 26) & 7;
    seq = (word >> 24) & 3;
    payload = (word >> 11) & 0x1FFF;
    if (type == READY)
    {
        /* Probes can be lost during graphics DMA; repeat the same sampled
         * input until all participants have entered this barrier. */
        if (sPipe.committedRounds && seq == ((sRing.sequence + 3) & 3))
        {
            if (!sRing.count || node >= sRing.count)
            {
                receiveCold(word, 2);
                return;
            }
            if (!sRing.owner && node != sRing.id) enqueue(word);
            ring_diag.badCrcStreak = 0;
            ring_diag.goodWords++;
            return;
        }
        if (seq != sRing.sequence || !sRing.count || node >= sRing.count)
        {
            receiveCold(word, 2);
            return;
        }
        if ((sRing.seen & (1 << node)) && sRing.staged[node] != payload)
        {
            receiveCold(word, 2);
            return;
        }
        sRing.staged[node] = payload;
        sRing.seen |= 1 << node;
        /* A returning own READY proves that every node has forwarded this
         * immutable input. Its sender can stop repeating it while the last
         * renderer finishes; COMMIT replay still repairs missing vectors. */
        if (!sRing.frameStarted && node == sRing.id) sRing.ownReturned = TRUE;
        if (sRing.owner)
        {
            sRing.readySeen |= 1 << node;
        }
        if (node != sRing.id) enqueue(word);
        if ((node == 0 && !sRing.owner && !sRing.requested) ||
            sRing.seen == (1u << sRing.count) - 1u)
            receiveCold(node, 3);
        ring_diag.badCrcStreak = 0;
        ring_diag.goodWords++;
        return;
    }
    if (type == COMMIT)
    {
        /* A completed peer forwards a replay without applying it twice.
         * This lets the owner recover a word missed during an IRQ/DMA. */
        if (sPipe.committedRounds && seq == ((sRing.sequence + 3) & 3))
        {
            if (node || payload)
            {
                receiveCold(word, 2);
                return;
            }
            if (!sRing.owner) enqueue(word);
            ring_diag.badCrcStreak = 0;
            ring_diag.goodWords++;
            return;
        }
        if (!sRing.count || seq != sRing.sequence || node || payload)
        {
            receiveCold(word, 2);
            return;
        }
        /* A peer can miss an earlier READY during its last graphics DMA.
         * Hold COMMIT until repeated READY packets fill that same vector;
         * never apply a partial vector or disconnect an otherwise intact ring. */
        if (sRing.seen != (1 << sRing.count) - 1)
        {
            sRing.commitPending = TRUE;
            ring_diag.badCrcStreak = 0;
            ring_diag.goodWords++;
            return;
        }
        receiveCold(word, 4);
        ring_diag.badCrcStreak = 0;
        ring_diag.goodWords++;
        return;
    }
    receiveCold(word, 0);
}

void irq_setHandler(int id, IrqHandler handler);

/* Retries run at most once every 3 video frames (~50 ms) while waiting in a
 * barrier; keep READY and COMMIT replay outside the tight .ring_irq budget. */
static void ring_serviceRetries(void)
{
    u32 i;
    if (sRing.count && sRing.requested && !sRing.frameStarted && !sRing.ownReturned &&
        sRing.queued <= 56)
    {
        if (sRing.monitor)
            enqueue(packet(MAP_READY, 0, sRing.sequence, sRing.id));
        else
            enqueue(packet(READY, sRing.id, sRing.sequence, sRing.staged[sRing.id]));
    }
    if (sRing.owner && sRing.frameStarted && !sRing.complete &&
        sRing.queued + (sRing.count + 1) * 4 <= 60)
    {
        /* Replay the collected vector as well as COMMIT. Peers that already
         * completed this round forward these words without applying them. */
        for (i = 0; i < sRing.count; i++)
            enqueue(packet(READY, i, sRing.sequence, sRing.staged[i]));
        enqueue(packet(COMMIT, 0, sRing.sequence, 0));
    }
}

/* Forward from UART 4-byte FIFO IRQs (fires on every 4-byte packet boundary)
 * with adaptive fast-tail Timer 2 recovery (2..6k cycles) whenever a partial
 * packet is in flight and 16k-cycle safety drain when aligned. */
static void RING_IRQ ring_serialHandler(void)
{
    u32 budget = 8;
    u32 oldInf, inf, acc;
    if (!sRing.enabled || sRing.failed || (REG_SIOCNT & 0x3000u) != 0x3000u) return;
    oldInf = inf = sRing.inFlight;
    acc = sUartRxWord;
    if (REG_SIOCNT & RING_UART_ERR)
        ring_diag.ffWords++;
    while (budget-- && !(REG_SIOCNT & RING_UART_RX_EMPTY) && !sRing.failed)
    {
        u8 b = RING_UART_DATA;
        if (b & 0x80u)
        {
            acc = b & 0x7Fu;
            inf = 1;
        }
        else if (inf)
        {
            acc = (acc << 7) | b;
            if (++inf == 4u)
            {
                inf = 0;
                sRing.inFlight = 0;
                sRing.packets++;
                receive(acc << 4);
            }
        }
    }
    sRing.inFlight = (u8)inf;
    sUartRxWord = acc;
    if (!sRing.failed)
    {
        ring_uartPumpTx();
        if (inf != oldInf)
        {
            u32 reload = inf ? ((4u - inf) << 11) : RING_UART_POLL_CYCLES;
            REG_TM2CNT_H = 0;
            REG_TM2CNT_L = (u16)(65536u - reload);
            REG_IF = IRQ_MASK_TIMER2;
            REG_TM2CNT_H = 0xC0;
        }
    }
}

static void RING_IRQ ring_timerHandler(void)
{
    ring_serialHandler();
}

/* Fast non-nested UART FIFO service called between 256-byte VBlank DMA chunks
 * or CpuFastSet/CpuSet loops. Always mask REG_IME=0 (with a bus-flush read)
 * so main-thread callers can never be preempted mid-ring_serialHandler() by
 * a Serial, Timer 2, or VBlank IRQ on real GBA hardware. */
void ring_pollUartInVblank(void)
{
    u16 ime;
    if (!sRing.enabled || sRing.failed) return;
    if ((REG_SIOCNT & RING_UART_RX_EMPTY) &&
        (!sRing.queued || (REG_SIOCNT & RING_UART_TX_FULL)))
        return;
    ime = REG_IME;
    REG_IME = 0;
    (void)REG_IME;
    ring_serialHandler();
    REG_IME = ime;
}

static u8 sLastPollVCount;

static void poll(void)
{
    u16 ime = REG_IME;
    REG_IME = 0;
    if (!sRing.enabled || sRing.failed) goto done;
    ring_serialHandler();
    if (!sRing.failed)
    {
        u8 line = (u8)REG_VCOUNT;
        if (line != sLastPollVCount)
        {
            u32 now = ring_cycles();
            u32 retryCycles = sRing.consoleCount > 8 ? (RING_RETRY_CYCLES * 2u) : RING_RETRY_CYCLES;
            sLastPollVCount = line;
            if (now - sRing.commitPacket >= retryCycles)
            {
                sRing.commitPacket = now;
                ring_serviceRetries();
            }
        }
    }
done:
    REG_IME = ime;
}

static void waitForLinkInterrupt(void)
{
    /* Keep REG_IME=1 while waiting in the exchange barrier. Entering BIOS Halt
     * (SWI 2) with REG_IME=0 adds SWI-exit latency before intr_main dispatches
     * SIO, causing slaves to miss back-to-back 512-cycle ring shifts. */
    (void)0;
}

u16* ring_peerWords(Sio2State* nativeState)
{
    return sRing.enabled ? ring_sControlWords : (u16*)nativeState + 1;
}

/* Match the native action bit layout, including Up/Down and L's trigger. */
static inline u16 ring_translateInput(u16 held, u16 trigger)
{
    if (!(held | trigger)) return 0;
    return ((held & 0x30) << 4) | ((held & 0x40) << 5) | ((held & 0x80) << 3)
         | ((held & 2) << 13) | ((held & 1) << 15)
         | ((held & 256) >> 4) | ((held & 512) >> 3)
         | ((trigger & 256) >> 6) | ((trigger & 512) >> 2)
         | ((trigger & 4) << 11) | ((trigger & 8) << 9);
}

void ring_extendDriverInputs(void)
{
    extern u16 gKeyBuf[8], gKeyTriggerBuf[8];
    u32 i;
    if (sRing.enabled && !sTickEpochStarted)
    {
        /* Start the fixed video-rate tick budget at the native physics loop,
         * after loading/countdown setup. A missed presentation may catch up
         * inside VBlank, but cannot advance the whole race faster than video. */
        sTickEpochFrame = sVideoTick;
        sTickEpochRound = sRing.rounds;
        sTickEpochStarted = TRUE;
        if (sRing.inGame && sRing.count >= 2 && gSceneState.sceneMainFunc == race_main)
        {
            sPipe.active = TRUE;
            sPipe.lastPrefetchFrame = gSceneState.field14;
        }
    }
    sMusicRacing = sRing.enabled && sRing.inGame;
    for (i = sRing.enabled ? 0 : 4; i < 8; i++)
        ring_sDriverInputs[i] = sRing.enabled && i < sRing.count
            ? ring_translateInput(gKeyBuf[i], gKeyTriggerBuf[i]) : 0;
}

void sio2_stockVblank(void);
void sio2_vblank(void)
{
    if (!sRing.enabled)
        sio2_stockVblank();
}

bool32 ring_active(void)
{
    return sRing.enabled;
}

bool32 ring_isInRace(void)
{
    return sRing.enabled && ring_diag.stage == RING_STAGE_RACE;
}

u32 ring_renderFrame(void)
{
    /* Native remote texture budgets stay balanced when an input barrier
     * consumes extra video frames. Preserve the GP update budget. */
    return sRing.enabled ? sRing.rounds : gSceneState.field10;
}

void loadtrack_stockStartGrid(RaceState* state);
void sub_8031ED8(RaceState* state);
int sub_8032990(RaceState* state, int x, int y, int layer);
void loadtrack_8031F9C(RaceState* state)
{
    u32 i;

    /* Stock Vs. generates only two, three or four start positions based on
     * humanCount. Tracks already contain the eight-position Grand Prix grid. */
    if ((state->driverCount > 4 || state->driverCount > state->humanCount) && (state->curRaceStateUnknown & 0x400))
        sub_8031ED8(state);
    else
        loadtrack_stockStartGrid(state);
    if ((sRing.enabled || gRingBattleCpuMask) && (state->curRaceStateUnknown & 0x800))
    {
        /* Battle records already contain eight distinct 0x81..0x88 markers.
         * The stock four-player generator ignores half of them. Use their
         * authored positions directly, independent of participant count. */
        extern int sub_8032BC8(int header);
        const u8* data = (const u8*)state->trackData;
        u32 offset = *(const u32*)(data + 0x98);
        const u8* marker = data + offset;
        s32 centerX = 0, centerY = 0;
        u32 seen = 0;
        if (!offset) { sRing.failed = TRUE; return; }
        while (marker[0])
        {
            u32 slot = marker[0] - 0x81;
            if (slot < 8)
            {
                s32* position = (s32*)((u8*)state + 0x24 + slot * 16);
                position[0] = (marker[1] * 8 + (sub_8032BC8(state->headerTableIdx) ? 0 : 4)) << 16;
                position[1] = (marker[2] * 8 + 4) << 16;
                position[3] = 0;
                seen |= 1 << slot;
            }
            marker += 4;
        }
        if (seen != 255) { sRing.failed = TRUE; return; }
        for (i = 0; i < 8; i++)
        {
            s32* position = (s32*)((u8*)state + 0x24 + i * 16);
            centerX += position[0] >> 16;
            centerY += position[1] >> 16;
        }
        centerX /= 8; centerY /= 8;
        for (i = 0; i < 8; i++)
        {
            s32* position = (s32*)((u8*)state + 0x24 + i * 16);
            s32 dx = centerX - (position[0] >> 16);
            s32 dy = centerY - (position[1] >> 16);
            /* Driver yaw zero faces north; the BIOS angle starts at east.
             * Looking inward fixes unused native directions that otherwise
             * read past the stock four-entry yaw table into cup numbers. */
            extern u16 ring_battleSpawnTerrain[8];
            position[2] = ArcTan2(-dy, dx);
            ring_battleSpawnTerrain[i] = sub_8032990(state, position[0] >> 16, position[1] >> 16, 0);
        }
    }
}

/* The native 32-cell sorted draw queue is too small for eight karts,
 * 24 balloons, identity markers and arena objects. Keep the hardware OAM
 * limit, but allow one queued cell per possible hardware sprite. The queue
 * belongs to the scene heap and is invalidated whenever that heap resets. */
void ring_resetSpriteHeap(FrameHeap* heap)
{
    extern OamCellListEntry* ring_sOamCells;
    if (heap == &gSceneState.raceState.frameHeap)
    {
        ring_sOamCells = 0;
        ring_resetMapGraphics();
    }
}

bool32 ring_needsLargeSpriteQueue(void)
{
    return sRing.enabled ||
           (gSceneState.sceneMainFunc == race_main &&
            (gSceneState.raceState.curRaceStateUnknown & 0x800));
}

void ring_allocateSpriteQueue(void)
{
    extern OamCellListEntry* ring_sOamCells;
    if (!ring_sOamCells)
        ring_sOamCells = frmheap_calloc(&gSceneState.raceState.frameHeap, 96, sizeof(OamCellListEntry));
    if (!ring_sOamCells && sRing.enabled) sRing.failed = TRUE;
}

void ring_stop(void)
{
    if (!sRing.enabled)
        return;
    if (sRing.failed && !ring_diag.captured)
        ring_captureDiag(RING_FAIL_INTERNAL, sRing.rejectedWord);
    irq_updateMask(IRQ_UPDATE_MODE_AND, ~(IRQ_MASK_SIO | IRQ_MASK_TIMER2));
    REG_SIOCNT = 0;
    REG_IF = IRQ_MASK_SIO;
    irq_setHandler(IRQ_ID_SIO, main_dummyIrqHandler);
    irq_setHandler(IRQ_ID_TIMER2, main_dummyIrqHandler);
    REG_TM2CNT_H = 0;
    sRing.enabled = FALSE;
    sPipe.active = FALSE;
    ringSettings_clearHostOverrides();
    {
        extern void ringMirror_resetSession(void);
        ringMirror_resetSession();
    }
    sTickEpochStarted = FALSE;
    sio2_sMPlayerId.mPlayerId = -1;
    sio2_sMPlayerId.playerCount = 0;
    sio2_sMPlayerId.field_16 = 0;
}

void ring_initCode(void)
{
    extern u32 __ring_irq_start[], __ring_irq_end[], __ring_irq_load[];
    u16 ime = REG_IME;
    REG_IME = 0;
    CpuCopy32(__ring_irq_load, __ring_irq_start, (u8*)__ring_irq_end - (u8*)__ring_irq_start);
    REG_IME = ime;
}

static void start(bool32 owner)
{
    u32 i;
    u8* bytes = (u8*)&sRing;
    u8* diagBytes = (u8*)&ring_diag;
    u8* pipeBytes = (u8*)&sPipe;
    if (!sRing.enabled)
        CpuFill32(0, ring_audioTiming, sizeof(ring_audioTiming));
    ring_audioDmaOverride = 0;
    ring_initCode();
    for (i = 0; i < sizeof(sRing); i++)
        bytes[i] = 0;
    for (i = 0; i < sizeof(ring_diag); i++)
        diagBytes[i] = 0;
    for (i = 0; i < sizeof(sPipe); i++)
        pipeBytes[i] = 0;
    sUartRxWord = 0;
    ring_diag.stage = RING_STAGE_DISCOVERY;
    irq_setHandler(IRQ_ID_SIO, ring_serialHandler);
    irq_setHandler(IRQ_ID_TIMER2, ring_timerHandler);
    REG_IF = IRQ_MASK_SIO | IRQ_MASK_TIMER2;
    sRing.enabled = TRUE;
    sRing.owner = owner;
    sRing.id = owner ? 0 : RING_INVALID;
    sRing.startVideoFrame = gSceneState.field14;
    sRing.commitPacket = ring_cycles();
    /* GBATEK / AGB Programming Manual 13.3: enter UART mode with FIFO=0 first
     * to reset the hardware FIFO sequencer before enabling the 4-byte FIFO. */
    REG_RCNT = 0;
    REG_SIOCNT = RING_UART_CONTROL & ~0x0100u;
    (void)REG_SIOCNT;
    REG_SIOCNT = RING_UART_CONTROL;
    for (i = 0; i < 8 && !(REG_SIOCNT & RING_UART_RX_EMPTY); i++)
        (void)RING_UART_DATA;
    REG_TM2CNT_H = 0;
    REG_TM2CNT_L = (u16)(65536u - RING_UART_POLL_CYCLES);
    REG_TM2CNT_H = 0xC0;
    irq_updateMask(IRQ_UPDATE_MODE_OR, IRQ_MASK_SIO | IRQ_MASK_TIMER2 | IRQ_MASK_IME);
    if (owner)
        enqueue(packet(DISCOVER, 0, 0, 1));
}

static inline __attribute__((always_inline)) void ring_waitStep(void)
{
    poll();
    ring_serviceAudio();
    if (gSceneState.field14 - sRing.startVideoFrame >= (sRing.frameStarted ? 30 : 180))
    {
        sRing.timeouts++;
        ring_captureDiag(sRing.frameStarted ? RING_FAIL_COMMIT_TIMEOUT : RING_FAIL_EXCHANGE_TIMEOUT, 0);
        sRing.failed = TRUE;
    }
    waitForLinkInterrupt();
}

/* Wait until any in-flight round's COMMIT has returned before starting a new
 * protocol exchange, preserving strict COMMIT(n) < READY(n + 1) ordering. */
static void ring_finishOpenRound(void)
{
    while (sPipe.committedRounds < sPipe.netRounds && !sRing.failed)
        ring_waitStep();
    sRing.roundOpen = FALSE;
}

bool32 ring_exchange(void)
{
    u32 started = ring_cycles();
    if (sRing.failed)
        return TRUE;
    if (sRing.count == 1)
    {
        u32 i;
        u16 localKeys = ringAutoDrive_sampleKeys((u16)(~REG_KEYINPUT & 1023), TRUE, 0);
        sRing.barrierWaiting = TRUE;
        sRing.rounds++;
        for (i = 0; i < 8; i++)
        {
            ring_sControlWords[i] = i ? 1023 : ((~localKeys & 1023) ^ (*(vu16*)0x03004F50 & 0x1C00));
            sio2_sKeyBuf[i] = ring_sControlWords[i] & 1023;
            if (i < 4) ((u16*)&sio2_sMPlayerId)[i + 1] = ring_sControlWords[i];
        }
        sRenderStart = ring_cycles();
        sRing.barrierWaiting = FALSE;
        return FALSE;
    }
    /* A reproducible snapshot may stop here without withholding an already
     * sampled input or suspending an active UART train. */
    sRing.barrierWaiting = TRUE;
    REG_IME = 0;
    if (sPipe.netRounds == sRing.rounds)
    {
        REG_IME = 1;
        ring_finishOpenRound();
        if (sRing.failed)
        {
            sRing.barrierWaiting = FALSE;
            return TRUE;
        }
        REG_IME = 0;
        if (sPipe.netRounds == sRing.rounds && !sRing.requested)
        {
            u16 localKeys = ringAutoDrive_sampleKeys((u16)(~REG_KEYINPUT & 1023), TRUE, sRing.id);
            ring_startNetRound((u16)(localKeys | (*(vu16*)0x03004F50 & 0x1C00u)));
        }
    }
    REG_IME = 1;
    poll();
    while (sPipe.netRounds == sRing.rounds && !sRing.failed)
        ring_waitStep();
    sRing.barrierWaiting = FALSE;
    if (!sRing.failed)
    {
        u32 i;
        u32 slot = sRing.rounds & 3u;
        const volatile u16* inputs = sPipe.inputs[slot];
        sRing.rounds++;
        sRing.roundOpen = (sPipe.committedRounds < sPipe.netRounds);
        /* Publish only in the main thread. The COMMIT IRQ must rearm the
         * cable quickly; game input is consumed after this barrier anyway. */
        for (i = 0; i < 8; i++)
        {
            ring_sControlWords[i] = i < sRing.count ? inputs[i] ^ 1023 : 1023;
            sio2_sKeyBuf[i] = ring_sControlWords[i] & 1023;
            if (i < 4) ((u16*)&sio2_sMPlayerId)[i + 1] = ring_sControlWords[i];
        }
    }
    sPipe.lastPrefetchFrame = gSceneState.field14;
    sRenderStart = ring_cycles();
    ring_frameTiming[0] = sRenderStart - started;
    ring_frameTiming[2] = gSceneState.field14;
    if (!sRing.failed && sRing.owner && sPipe.active && sRing.consoleCount > 8)
        ring_tryPrefetchMaster();
    return sRing.failed;
}

static bool32 ring_exchangeWord(u16 localWord, u16* outWords)
{
    u32 i, target;
    if (!sRing.enabled || sRing.failed) return FALSE;
    sPipe.active = FALSE;
    while ((sPipe.committedRounds < sPipe.netRounds || sRing.requested) && !sRing.failed)
        ring_waitStep();
    if (sRing.failed) return FALSE;
    target = sPipe.committedRounds + 1u;
    sRing.barrierWaiting = TRUE;
    REG_IME = 0;
    sRing.barrierWaiting = FALSE;
    ring_startNetRound((u16)(localWord & 0x1FFFu));
    REG_IME = 1;
    do
    {
        poll();
        ring_serviceAudio();
        if (gSceneState.field14 - sRing.startVideoFrame >= (sRing.frameStarted ? 30 : 180))
        {
            sRing.timeouts++;
            ring_captureDiag(sRing.frameStarted ? RING_FAIL_COMMIT_TIMEOUT : RING_FAIL_EXCHANGE_TIMEOUT, 0);
            sRing.failed = TRUE;
        }
        waitForLinkInterrupt();
    } while (sPipe.committedRounds < target && !sRing.failed);
    if (sRing.failed) return FALSE;
    sRing.rounds = sPipe.committedRounds;
    for (i = 0; i < sRing.count; i++) outWords[i] = sRing.committed[i];
    return TRUE;
}

/* Exchange each racer's 18-bit save lock mask (3-bit Special Cup + 15-bit Extra
 * Cups) in two barrier rounds and compute the bitwise AND (= union of unlocks),
 * matching stock Multi-Pak's sub_8013B38 / sub_8013FA0 / sub_8013FF0 rules. */
static bool32 ring_syncUnlocks(void)
{
    extern bool32 save_isSpecialCupLocked(u8 cc);
    extern u32 save_isCupLocked(u8 cup, u8 cc);
    extern bool32 ringMirror_isUnlocked(void);
    extern u8 gRingMirrorUnlockedRemote;
    u16 words[8];
    u32 localMask = 0, sharedLo = 0x1FFF, sharedHi = 0x3F, sharedMask;
    u32 cup, cc, i;
    gRingMirrorUnlockedRemote = 0;
    for (cc = 0; cc < 3; cc++)
        if (save_isSpecialCupLocked((u8)cc)) localMask |= 1U << cc;
    for (cup = 0; cup < 5; cup++)
        for (cc = 0; cc < 3; cc++)
            if (save_isCupLocked((u8)cup, (u8)cc)) localMask |= 1U << (3 + cup * 3 + cc);
    if (!ringMirror_isUnlocked()) localMask |= 1U << 18;
    if (!ring_exchangeWord((u16)(localMask & 0x1FFF), words)) return FALSE;
    for (i = 0; i < sRing.count; i++) sharedLo &= words[i];
    if (!ring_exchangeWord((u16)((localMask >> 13) & 0x3F), words)) return FALSE;
    for (i = 0; i < sRing.count; i++) sharedHi &= (words[i] & 0x3F);
    if (!ring_exchangeWord(ringSettings_packHostWord(), words)) return FALSE;
    ringSettings_applyHostWord(words[0]);
    sharedMask = sharedLo | (sharedHi << 13);
    sRingSpecialLockMask = (u8)(sharedMask & 7);
    sRingExtraLockMask = (u16)((sharedMask >> 3) & 0x7FFF);
    gRingMirrorUnlockedRemote = ((sharedMask >> 18) & 1) == 0;
    return TRUE;
}

const u16 ring_playerColors[8] = { 0x001F, 0x03E0, 0x03FF, 0x7C1F, 0x7C00, 0x021F, 0x7FE0, 0x5014 };

/* Virtual identity tiles are mapped to unused OBJ memory at publication. */
static const u16 sKartMarkerCells[8][4] = {
    {1,0x40F6,0x01F8,0x07E0},{1,0x40F6,0x01F8,0x17E1},
    {1,0x40F6,0x01F8,0x27E2},{1,0x40F6,0x01F8,0x37E3},
    {1,0x40F6,0x01F8,0x47E4},{1,0x40F6,0x01F8,0x57E5},
    {1,0x40F6,0x01F8,0x67E6},{1,0x40F6,0x01F8,0x77E7}
};
static u32 ring_activeIdentityCount(void)
{
    extern bool32 ringMirror_isDefinitiveMultiPak(void);
    u32 count;
    if (sRing.enabled)
    {
        count = sGame == GP_MODE ? 8u : sRing.count;
        if (sBattle && gSceneState.raceState.driverCount > count)
            count = gSceneState.raceState.driverCount;
    }
    else if (ringMirror_isDefinitiveMultiPak())
    {
        if (gSceneState.raceState.curRaceStateUnknown & 0x800)
            count = gSceneState.raceState.driverCount;
        else
            count = gSceneState.raceState.humanCount;
        if (!count) count = sio2_sMPlayerId.playerCount;
    }
    else if (!sio2_isConnected() && gRingBattleCpuMask &&
             gSceneState.sceneMainFunc == race_main &&
             (gSceneState.raceState.curRaceStateUnknown & 0x800))
    {
        count = gSceneState.raceState.driverCount;
    }
    else
        return 0;
    return count > 8u ? 8u : count;
}
const u16* ring_playerMarker(unsigned id)
{
    if (!gRingPlayerMarkers)
        return (const u16*)1;
    if ((gSceneState.raceState.curRaceStateUnknown & (0x100 | 0x400)) &&
        id >= gSceneState.raceState.humanCount)
        return (const u16*)1;
    if ((sRing.enabled || (!sio2_isConnected() && gRingBattleCpuMask)) &&
        id < ring_activeIdentityCount())
        return sKartMarkerCells[id];
    /* Single-Pak and Multi-Pak retain original stock markers (P1-P4 only). */
    return id >= 4u ? (const u16*)1 : 0;
}
int ring_gpMarkerMode(void)
{
    if (sRing.enabled)
        return 1; /* Colored P1-P8 player markers */
    if (!gRingPlayerMarkers)
        return 0; /* Disabled in Options */
    return 2;     /* Stock blue GP rank markers */
}
static const u16 sBalloonCells[8][4] = {
    {1,0x00D7,0x41F8,0x07E8},{1,0x00D7,0x41F8,0x17E9},
    {1,0x00D7,0x41F8,0x27EA},{1,0x00D7,0x41F8,0x37EB},
    {1,0x00D7,0x41F8,0x47EC},{1,0x00D7,0x41F8,0x57ED},
    {1,0x00D7,0x41F8,0x67EE},{1,0x00D7,0x41F8,0x77EF}
};
static bool32 ring_isMultiPakBattle(void)
{
    return !sRing.enabled && (sio2_isConnected() || gRingBattleCpuMask) &&
           gSceneState.sceneMainFunc == race_main &&
           (gSceneState.raceState.curRaceStateUnknown & 0x800);
}
const u16* ring_balloonCell(Driver* driver)
{
    extern const u16 _0807B534[];
    unsigned id = driver->driverPlayerIdx;
    return gRingBalloonColors && (sRing.enabled || ring_isMultiPakBattle()) && id < 8
        ? sBalloonCells[id] : _0807B534;
}
/* Battle draws up to 3 balloons per kart with the identical driver->drawScale.
 * Cache the last 65536/scale quotient so 2/3 of calls avoid the divide. */
s32 ring_balloonScaleDiv(s32 num, s32 scale)
{
    extern s32 ring_spriteDivide(s32 numerator, s32 denominator);
    if (num == 65536 && (u32)(scale - 2) <= 4094u)
        return ring_sSpriteReciprocal[scale - 2];
    return ring_spriteDivide(num, scale);
}
static const u16 sBalloonHudCells[8][4] = {
    {1,0x8000,0,0x03F0},{1,0x8000,0,0x13F1},
    {1,0x8000,0,0x23F2},{1,0x8000,0,0x33F3},
    {1,0x8000,0,0x43F4},{1,0x8000,0,0x53F5},
    {1,0x8000,0,0x63F6},{1,0x8000,0,0x73F7}
};
const u16* ring_balloonHudCell(unsigned id)
{
    extern const u16 _0807B9A8[];
    if (!gRingBalloonColors) return _0807B9A8;
    if (sRing.enabled && id < 4) id = sBattleHudIds[id];
    return (sRing.enabled || ring_isMultiPakBattle()) && id < 8 ? sBalloonHudCells[id] : _0807B9A8;
}
bool32 ring_showRaceIdentity(void)
{
    extern bool32 ringMirror_isDefinitiveMultiPak(void);
    if (ringMirror_isDefinitiveMultiPak() && gSceneState.sceneMainFunc == race_main)
    {
        bool32 isBattle = (gSceneState.raceState.curRaceStateUnknown & 0x800) != 0;
        return gRingPlayerMarkers || gRingMinimapColors || (isBattle && gRingBalloonColors);
    }
    if (ring_isMultiPakBattle())
    {
        if (!sio2_isConnected())
            return gRingPlayerMarkers || gRingMinimapColors || gRingBalloonColors;
        return gRingBalloonColors != 0;
    }
    if (!(sRing.enabled && sRing.inGame))
        return FALSE;
    return gRingPlayerMarkers || gRingMinimapColors || (sBattle && gRingBalloonColors);
}
u32 ring_identityWanted(void)
{
    extern bool32 ringMirror_isDefinitiveMultiPak(void);
    u32 players, wanted = 0;
    if (ringMirror_isDefinitiveMultiPak() && gSceneState.sceneMainFunc == race_main)
    {
        bool32 isBattle = (gSceneState.raceState.curRaceStateUnknown & 0x800) != 0;
        u32 count = ring_activeIdentityCount();
        if (!count) return 0;
        players = (1U << count) - 1;
        if (gRingPlayerMarkers)
            wanted |= players;
        if (isBattle && gRingBalloonColors)
            wanted |= (players << 8) | (players << 16);
        if (gRingMinimapColors)
            wanted |= (players << 24);
        return wanted;
    }
    if (ring_isMultiPakBattle())
    {
        u32 count = gSceneState.raceState.driverCount;
        if (!count) count = sio2_sMPlayerId.playerCount;
        if (count > 8u) count = 8u;
        if (!count) return 0;
        players = (1U << count) - 1;
        if (gRingBalloonColors)
            wanted |= (players << 8) | (players << 16);
        if (!sio2_isConnected())
        {
            if (gRingPlayerMarkers)
                wanted |= players;
            if (gRingMinimapColors)
                wanted |= (players << 24);
        }
        return wanted;
    }
    players = (1U << ring_activeIdentityCount()) - 1;
    if (gRingPlayerMarkers)
        wanted |= players;
    if (sBattle && gRingBalloonColors)
        wanted |= (players << 8) | (players << 16);
    if (gRingMinimapColors)
        wanted |= (players << 24);
    return wanted;
}

void ring_stockBattleHud(RaceState* state);
void ring_stockVsHud(RaceState* state);
void ring_stockMapMarker(Driver* driver, int local);
int sub_8032D0C(RaceState* state);

void sub_804DCB0(RaceState* state)
{
    if (sRing.enabled)
    {
        u8 order[8];
        u32 i, j;
        u32 count = state->driverCount ? state->driverCount : sRing.count;
        if (count > 8u) count = 8u;
        for (i = 0; i < count; i++) order[i] = i;
        for (i = 1; i < count; i++)
        {
            u8 id = order[i];
            u32 balloons = (u8)state->drivers[id]->field106_0x17d;
            j = i;
            while (j && (u8)state->drivers[order[j - 1]]->field106_0x17d < balloons)
            { order[j] = order[j - 1]; j--; }
            order[j] = id;
        }
        for (i = 0; i < 4; i++) sBattleHudIds[i] = i < count ? order[i] : 0;
    }
    ring_stockBattleHud(state);
}

Driver* ring_battleHudDriver(RaceState* state, unsigned row)
{
    return state->drivers[sRing.enabled && row < 4 ? sBattleHudIds[row] : row];
}

unsigned ring_battleHudRow(unsigned id)
{
    unsigned row;
    if (!sRing.enabled) return id;
    for (row = 0; row < 4; row++) if (sBattleHudIds[row] == id) break;
    return row;
}

void sub_804F2C0(RaceState* state)
{
    /* The native GP path selects four portraits by current race position. */
    ring_stockVsHud(state);
}

void sub_804E7EC(Driver* driver, int local)
{
    extern bool32 ringMirror_isDefinitiveMultiPak(void);
    if (!(sRing.enabled || ringMirror_isDefinitiveMultiPak()) || !gRingMinimapColors)
        ring_stockMapMarker(driver, local);
    else
    {
        extern u8 gRingMirrorMode;
        int scale = sub_8032D0C(&gSceneState.raceState) + 19;
        u32 id = driver->driverPlayerIdx;
        int mx;
        if (id >= ring_activeIdentityCount()) return;
        mx = driver->actor.posX >> scale;
        if (gRingMirrorMode) mx = 63 - mx;
        /* Native 8x8 marker: offset 4 plus its central pixels at 3/4.
         * Our 2x2 dot needs +7 from (168, 88) = (175, 95) for identical center. */
        oam_emitMinimapDot(175 + mx, 95 + (driver->actor.posY >> scale),
            (u16)((0x3F8u + id) | (id << 12)));
    }
}
int spm_menuCharIdxToCharId(int menuIndex);
extern const u8 _080EE6FA[];

static unsigned glyph(char c)
{
    if (c >= 'A' && c <= 'Z') return c - 'A';
    if (c >= '0' && c <= '9') return c - '0' + 26;
    if (c == '/') return 37;
    if (c == ':') return 38;
    if (c == '-') return 39;
    return 36;
}

static void resetMenuDisplay(void);

static void menuVblank(void)
{
    if (sMenuReady)
    {
        REG_DISPCNT ^= 0x10;
        sMenuReady = FALSE;
    }
}

static void menuPixel(int x, int y, u32 color)
{
    u32 at = y * 120 + x / 2;
    u32 shift = (x & 1) * 8;
    /* Bitmap VRAM does not support byte stores. */
    sMenuPixels[at] = (sMenuPixels[at] & ~(255 << shift)) | color << shift;
}

static u32 menuColor(u16 color)
{
    u32 i;
    for (i = 0; i < 8; i++) if (color == ring_playerColors[i]) return 16 + i;
    return color == 0x7FFF ? 10 : 11;
}

static void text(int x, int y, const char* string, u16 color)
{
    u32 index = menuColor(color);
    int row, col;
    while (*string)
    {
        const u8* bitmap = sFont[glyph(*string++)];
        for (row = 0; row < 7; row++)
            for (col = 0; col < 5; col++)
                if (bitmap[row] & (16 >> col))
                    menuPixel(x + col, y + row, index);
        ring_serviceAudio();
        x += 6;
    }
}

static void screen(const char* heading)
{
    sMenuReady = FALSE;
    sMenuPixels = (vu16*)((REG_DISPCNT & 0x10) ? 0x06000000 : 0x0600A000);
    DMA_FILL(3, 0x0808, (void*)sMenuPixels, 240 * 26, 16);
    DMA_FILL(3, 0x0909, (void*)(sMenuPixels + 120 * 26), 240 * (160 - 26), 16);
    text(12, 10, heading, 0x001F);
}

static char* ring_appendStr(char* dst, const char* src)
{
    while (*src) *dst++ = *src++;
    *dst = 0;
    return dst;
}

static char* ring_appendHex(char* dst, u32 value, u32 digits)
{
    static const char hex[] = "0123456789ABCDEF";
    while (digits--) *dst++ = hex[(value >> (digits * 4)) & 15];
    *dst = 0;
    return dst;
}

static char* ring_appendDec(char* dst, u32 value, u32 maxDigits)
{
    static const u32 pow10[6] = { 100000, 10000, 1000, 100, 10, 1 };
    u32 start = maxDigits >= 6 ? 0 : 6 - maxDigits;
    u32 limit = start ? pow10[start - 1] : 1000000;
    u32 i, started = 0;
    if (value >= limit) value = limit - 1;
    for (i = start; i < 6; i++)
    {
        u32 digit = 0;
        while (value >= pow10[i])
        {
            value -= pow10[i];
            digit++;
        }
        if (digit || started || i == 5)
        {
            *dst++ = '0' + digit;
            started = 1;
        }
    }
    *dst = 0;
    return dst;
}

static const char* ring_failName(u8 code)
{
    switch (code)
    {
    case RING_FAIL_QUEUE_FULL: return "TX QUEUE OVERFLOW";
    case RING_FAIL_BAD_CRC: return "BAD PACKET CHECKSUM";
    case RING_FAIL_DISCOVER_RANGE: return "DISCOVER COUNT RANGE";
    case RING_FAIL_DISCOVER_OWNER: return "DISCOVER LOOPBACK";
    case RING_FAIL_DISCOVER_PEER: return "DISCOVER PEER STATE";
    case RING_FAIL_ANNOUNCE_INVALID: return "ANNOUNCE INVALID";
    case RING_FAIL_READY_MISMATCH: return "READY DATA MISMATCH";
    case RING_FAIL_MAP_READY_INVALID: return "MAP READY INVALID";
    case RING_FAIL_COMMIT_INVALID: return "COMMIT INVALID";
    case RING_FAIL_UNKNOWN_TYPE: return "UNKNOWN PACKET TYPE";
    case RING_FAIL_ABORT_PACKET: return "PEER SENT ABORT";
    case RING_FAIL_DISCOVERY_TIMEOUT: return "DISCOVERY TIMEOUT";
    case RING_FAIL_EXCHANGE_TIMEOUT: return "EXCHANGE TIMEOUT";
    case RING_FAIL_COMMIT_TIMEOUT: return "COMMIT TIMEOUT";
    case RING_FAIL_INTERNAL: return "INTERNAL STATE ERROR";
    default: return "LINK DROPPED";
    }
}

static const char* ring_stageName(u8 stage)
{
    switch (stage)
    {
    case RING_STAGE_DISCOVERY: return "DISC";
    case RING_STAGE_MENU: return "MENU";
    case RING_STAGE_RACE: return "RACE";
    case RING_STAGE_RESULTS: return "RSLT";
    default: return "IDLE";
    }
}

static u8 sShowDiag = 0;

static void drawDiscoveryScreen(u32 packets, u32 ffWords, u32 lastTx, u32 lastRx,
                                u16 siocnt, u8 owner, u8 id)
{
    char line[40];
    char* p;
    screen("RING LINK");
    text(12, 38, "CONNECT ALL GBAS IN A RING", 0x7FFF);
    text(12, 52, "PRESS START ON ONE CONSOLE", 0x03FF);
    text(12, 66, owner ? "DISCOVERING CONSOLES" : "WAITING FOR OTHER PLAYERS", 0x7FFF);
    if (sShowDiag)
    {
        p = ring_appendStr(line, owner ? "ROLE:HOST ID:" : "ROLE:PEER ID:");
        if (id == RING_INVALID) p = ring_appendStr(p, "--");
        else p = ring_appendHex(p, id, 2);
        p = ring_appendStr(p, " SIO:");
        p = ring_appendHex(p, siocnt, 4);
        p = ring_appendStr(p, " SI:");
        *p++ = (siocnt & 4) ? '1' : '0';
        *p = 0;
        text(12, 88, line, 0x7FFF);
        p = ring_appendStr(line, "PKT:");
        p = ring_appendDec(p, packets, 6);
        p = ring_appendStr(p, " FF:");
        p = ring_appendDec(p, ffWords, 6);
        p = ring_appendStr(p, " OK:");
        p = ring_appendDec(p, ring_diag.goodWords, 4);
        text(12, 102, line, 0x7FFF);
        p = ring_appendStr(line, "TX:");
        p = ring_appendHex(p, lastTx, 8);
        p = ring_appendStr(p, " RX:");
        p = ring_appendHex(p, lastRx, 8);
        text(12, 116, line, 0x7FFF);
    }
#ifdef MKSC_RING_SINGLEPAK_BOOT
    {
        extern u8 gRingMbBootedCount;
        if (gRingMbBootedCount)
        {
            p = ring_appendStr(line, "MB READY:");
            p = ring_appendDec(p, gRingMbBootedCount, 1);
            p = ring_appendStr(p, " - SWAP TO RING");
            text(12, 128, line, 0x03E0);
        }
    }
#endif
    text(12, 140, "B: BACK", 0x7FFF);
    sMenuReady = TRUE;
}

/* Sample the stock lettering already loaded by title_init. Keeping palette
 * indices preserves its outline, shading, and selected/unselected colors. */
u32 ring_titlePixel(const u16* cells, int x, int y)
{
    const vu8* tiles = (const vu8*)OBJ_VRAM0;
    static const u8 widths[3][4] = {{8,16,32,64},{16,32,32,64},{8,8,16,32}};
    static const u8 heights[3][4] = {{8,16,32,64},{8,8,16,32},{16,32,32,64}};
    u32 i;
    for (i = 0; i < cells[0]; i++)
    {
        const u16* cell = cells + 1 + i * 3;
        int left = cell[1] & 511;
        int top = cell[0] & 255;
        int shape = cell[0] >> 14;
        int size = cell[1] >> 14;
        int width = widths[shape][size];
        int height = heights[shape][size];
        int px, py;
        u32 tile, value;
        if (left >= 256) left -= 512;
        if (top >= 128) top -= 256;
        px = x - left; py = y - top;
        if (px < 0 || px >= width || py < 0 || py >= height) continue;
        tile = (cell[2] & 1023) + (py / 8) * (width / 8) + px / 8;
        value = tiles[tile * 32 + (py & 7) * 4 + (px & 7) / 2];
        return (value >> ((px & 1) * 4)) & 15;
    }
    return 0;
}

void ring_initTitleOption(void)
{
    extern const u16* off_80D8E4C[];
    /* R from PLAYER (full 5-px glyph + left outline), ING from SINGLE
     * (sharing one black outline column at x=12), and LINK from SINGLE-PAK LINK
     * with the stock 4-pixel word gap (x=30..33). Occupied columns 6..58 stay
     * centered on column 32 of the cell. */
    static const s16 slices[3][4] = { {0,32,6,6}, {0,-33,18,12}, {5,25,25,34} };
    u16* tiles = (u16*)ring_ewramScratch;
    int i, row, col, x, offset;
    for (i = 0; i < 256; i++) tiles[i] = 0;
    for (i = 0; i < 3; i++)
        for (row = 0; row < 16; row++)
            for (col = 0; col < slices[i][2]; col++)
            {
                u32 pixel = ring_titlePixel(off_80D8E4C[slices[i][0]], slices[i][1] + col, row - 8);
                x = slices[i][3] + col;
                offset = (x / 32) * 128 + (row / 8) * 64 + ((x % 32) / 8) * 16 + (row % 8) * 2 + (x % 8) / 4;
                if (pixel)
                    tiles[offset] = (tiles[offset] & ~(15 << ((x % 4) * 4))) |
                        (pixel << ((x % 4) * 4));
            }
    CpuCopy16(tiles, (void*)(OBJ_VRAM0 + 0x7E00), 256 * sizeof(u16));
}

void ring_drawTitleOption(int y, bool32 selected)
{
    static const u16 cellsSelected[] = { 2, 0x40F8, 0x81E0, 0x93F0, 0x40F8, 0x8000, 0x93F8 };
    static const u16 cellsNormal[] = { 2, 0x40F8, 0x81E0, 0xA3F0, 0x40F8, 0x8000, 0xA3F8 };
    Vec2s16 position;
    position.x = 120;
    position.y = y;
    oam_renderCellData(selected ? cellsSelected : cellsNormal, &position, 0, 0, 0, 0);
}

void sub_8048C74(RaceState* state);
void sub_804AE58(RaceState* state, int character, int human);
void sub_8015268(int value);
void sub_801528C(int value);
void sub_80152F8(int value);
void sub_80152D4(int value);
u8 track_getBattleTrack(int arena);
u32 track_getRetroBattleTrack(int arena);
u8 track_getMKSCTrack(int track);
u8 track_getRetroTrack(int track);
bool32 race_main(void);
int spm_menuCharIdxToCharId(int menuIndex);

/* The native sixteen-entry script pool can evict a live Lakitu when eight
 * humans also create lap banners and item effects. Preserve the stock pool's
 * transient budget while allowing all eight persistent rescue actors. */
static bool32 reserveRingScriptActors(RaceState* state)
{
    enum { NATIVE_SCRIPT_ACTOR_BYTES = 0x84, EXTRA_SCRIPT_ACTORS = 16 };
    int i;
    for (i = 0; i < EXTRA_SCRIPT_ACTORS; i++)
    {
        Actor* actor = frmheap_calloc(&state->frameHeap, 1, NATIVE_SCRIPT_ACTOR_BYTES);
        if (!actor) return FALSE;
        actlist_insertHead(&state->freeScriptActors, actor);
    }
    return TRUE;
}

bool32 ring_reserveBattleActors(RaceState* state)
{
    return reserveRingScriptActors(state);
}

static void prepareRace(const u8* characters, int mode, int engine, int course, int retro)
{
    RaceState* state = &gSceneState.raceState;
    u32 i;
    for (i = 0; i < 8; i++)
    {
        sCharacters[i] = characters[i];
        sBattlePlaces[i] = 0xFF;
    }
    sEliminated = 0;
    sRoundEndGrace = 0;
    sBalloonArtReady = FALSE;
    sGpBannersInitialized = FALSE;
    sMusicRacing = sSharedSong = sSharedFinalLap = sCourseMusicStarted = FALSE;
    sTickEpochStarted = FALSE;
    sGame = mode; sBattle = mode == BATTLE_MODE; sEngine = engine; sCourse = course; sRetro = retro;
    if (sBattle)
    {
        extern u8 gRingMirrorMode;
        gRingMirrorMode = 0;
    }
    if (sBattle && (course < 0 || course > 3)) { sRing.failed = TRUE; return; }
    if (!sBattle && (course < 0 || course > 19)) { sRing.failed = TRUE; return; }
    scene_setVBlankFunc(0);
    sub_8048C74(state);
    if (!reserveRingScriptActors(state)) { sRing.failed = TRUE; return; }
    *(vu8*)0x0300000C = 3;
    sub_8015268(0);
    sub_801528C(0);
    sub_80152F8(0);
    sub_80152D4(0);
    state->humanCount = sRing.count;
    state->localPlayerId = ring_viewPlayerId();
    state->curRaceStateUnknown = sBattle ? 0x800 : mode == GP_MODE ? 0x100 : 0x400;
    state->engineClass = engine;
    for (i = 0; i < sRing.count; i++)
    {
        int character = spm_menuCharIdxToCharId(characters[i]);
        gSelectedCharacters[i] = character;
        sub_804AE58(state, character, 1);
    }
    if (sBattle)
    {
        ringBattleAi_setupRingBattle(state, sRing.count, sCharacters);
    }
    else
    {
        ringBattleAi_clear();
    }
    if (mode == GP_MODE || mode == VS_MODE)
    {
        u32 target = (mode == GP_MODE) ? 8u : ringBattleAi_targetCount(sRing.count);
        if (target > sRing.count)
        {
            u32 used = 0, character;
            for (i = 0; i < sRing.count; i++) used |= 1u << sCharacters[i];
            for (i = sRing.count; i < target; i++)
            {
                for (character = 0; used & (1u << character); character++);
                used |= 1u << character;
                sCharacters[i] = (u8)character;
                sub_804AE58(state, spm_menuCharIdxToCharId(character), 0);
            }
        }
    }
    state->headerTableIdx = sBattle ? (retro ? track_getRetroBattleTrack(course) : track_getBattleTrack(course)) :
                           retro ? track_getRetroTrack(course) : track_getMKSCTrack(course);
    spm_setTrackSelection(course);
    ring_diag.stage = RING_STAGE_RACE;
    sRing.inGame = TRUE;
    scene_setMainFunc(race_main);
}

typedef struct
{
    const u32* tiles;
    const u16* palette;
} NativeMenuLabel;
extern const NativeMenuLabel _080D8E9C[4], _080D8EBC[4];
typedef struct NativeMenuExtras
{
    u8 playerLabel[580];
    u8 countLabel[292];
    u16 playerPalette[16];
    u16 countPalette[16];
    u16 cursorTiles[256];
    u32 nativeMarkerTiles[128];
    u16 extendedCursorTiles[1024];
    bool32 extendedCursorReady;
    u8 randomCharacters;
    u8 randomSpinning;
    u8 randomFrameTick;
    u8 randomRouletteInit;
    u8 randomCells[8];
    u8 randomSteps[8];
    u8 randomStopSteps[8];
    u8 allReadyFrames;
    bool32 randomPortraitsDone;
} NativeMenuExtras;

static unsigned nativeLabelPixel(const u8* tiles, int width, int x, int y)
{
    int at = (y / 8 * (width / 8) + x / 8) * 32 + (y & 7) * 4 + (x & 7) / 2;
    return (tiles[at] >> ((x & 1) * 4)) & 15;
}

static void nativeLabelSetPixel(u8* tiles, int width, int x, int y, int color)
{
    int at = (y / 8 * (width / 8) + x / 8) * 32 + (y & 7) * 4 + (x & 7) / 2;
    int shift = (x & 1) * 4;
    tiles[at] = (tiles[at] & ~(15 << shift)) | color << shift;
}

/* Pixel-accurate P5-P8 numerals and RGB555 ramps matched to the stock P1-P4
 * banners (white bold racing digits, no dark outline), count badges (vertical
 * gradient with navy outline), and circular-inset character markers. */
static const char sPlayerArt[4][14][12] = {
    {
        ".AAAAAAAAA.", ".AAAAAAAAA.", ".AAAAAAAAA.", ".AAA.......",
        ".AAA.......", ".AAAAAAAAB.", ".AAAAAAAAAC", ".BBBCCCAAAC",
        ".......AAAA", ".......AAAA", ".BB....AAAA", "AAAAC.BAAAB",
        "BAAAAAAAAAB", ".CAAAAAAAC."
    },
    {
        "..CAAAAAC..", ".BAAAAAAAB.", "BAAAABAAAAC", "AAAAC.CAAAB",
        "AAAA.......", "AAAAAAAAAB.", "AAAAAAAAAA.", "AAAAC.BAAAA",
        "AAA....AAAA", "AAA....AAAA", "AAA....AAAA", "AAAAB.BAAAA",
        "BAAAAAAAAAB", ".CAAAAAAAC."
    },
    {
        "AAAAAAAAAAA", "AAAAAAAAAAA", "AAAAAAAAAAA", ".......AAAA",
        "......BAAAC", "......AAAA.", ".....BAAAC.", ".....AAAA..",
        "....BAAAC..", "....AAAA...", "...BAAAC...", "...AAAA....",
        "...AAAA....", "...AAAA...."
    },
    {
        "..CAAAAAC..", ".BAAAAAAAB.", "BAAAABAAAAB", "AAAAC.CAAAA",
        "AAAAC.CAAAA", ".BAAAAAAAB.", "..BAAAAAB..", ".BAAAAAAAB.",
        "AAAAC.CAAAA", "AAAA...AAAA", "AAAA...AAAA", "AAAAB.BAAAA",
        "BAAAAAAAAAB", ".CAAAAAAAC."
    }
};

static const u16 sPlayerPalettes[4][6] = {
    {0x7FFF,0x7F99,0x7E8D,0x7560,0x54E0,0x3480},
    {0x7FFF,0x679F,0x32BF,0x01BF,0x0117,0x008E},
    {0x7FFF,0x7FFA,0x77CE,0x5AE0,0x4200,0x2920},
    {0x7FFF,0x7F5D,0x7DF7,0x74B2,0x546C,0x3427}
};

static const char sCountArt[4][12][11] = {
    {
        ".DFFFFFFFE", ".F1111111F", ".F1111111F", ".F222FFFFF",
        ".F222222FE", ".F3333333F", ".DFFFF333F", "..DFFF444F",
        ".F555F555F", ".F6666666F", ".DF77777FE", "..DFFFFFE."
    },
    {
        "..DFFFFFE.", ".DF11111FE", ".F1111111F", ".F222FF22F",
        ".F222FFFFD", ".F333333FE", ".F333F333F", ".F444F444F",
        ".F555F555F", ".F6666666F", ".DF77777FE", "..DFFFFFE."
    },
    {
        "DFFFFFFFFF", "F11111111F", "F11111111F", "F222FF222F",
        "DFFFFF222F", ".....F333F", "....F333FD", "....F444F.",
        "...F555FD.", "...F666F..", "...F777F..", "...EFFFF.."
    },
    {
        "..DFFFFFE.", ".DF11111FE", ".F1111111F", ".F222F222F",
        ".DF22222FE", "..F33333F.", ".DF33333FE", ".F444F444F",
        ".F555F555F", ".F6666666F", ".DF77777FE", "..DFFFFFE."
    }
};

static const u16 sCountPalettes[4][7] = {
    {0x7FFF,0x7FBC,0x7F57,0x7EF1,0x7E4A,0x7DA4,0x7520},
    {0x7FFF,0x6FBF,0x575F,0x3AFF,0x1E7F,0x09FF,0x017D},
    {0x7FFF,0x7FFC,0x7FF7,0x7BF0,0x73A8,0x6742,0x5AC0},
    {0x7FFF,0x7F9E,0x7F1C,0x7E7A,0x7DB7,0x7914,0x7091}
};

static const char sMarkerArt[4][9][11] = {
    {
        "..666666..", ".56111165.", "5561111655", "5561166655",
        "5561111655", "5566611655", "5561111655", ".56111165.",
        "..666666.."
    },
    {
        "..666666..", ".56111165.", "5561111655", "5561166555",
        "5561111655", "5561661655", "5561111655", ".56111165.",
        "..666666.."
    },
    {
        "..666666..", ".56111165.", "5561111655", "5566611655",
        "5556116555", "5556116555", "5556116555", ".55611655.",
        "..566665.."
    },
    {
        "..666666..", ".56111165.", "5561661655", "5561111655",
        "5566116655", "5561111655", "5561661655", ".56111165.",
        "..666666.."
    }
};

static void nativeLabelNumber(u8* tiles, int width, int number)
{
    int row, col, idx = number - 5;
    if (width == 64)
    {
        for (row = 0; row < 14; row++)
            for (col = 0; col < 11; col++)
            {
                char c = sPlayerArt[idx][row][col];
                int color = c == 'A' ? 10 : c == 'B' ? 11 : c == 'C' ? 12 : 13;
                nativeLabelSetPixel(tiles, 64, 38 + col, 2 + row, color);
            }
    }
    else
    {
        for (row = 0; row < 12; row++)
        {
            /* Clear the stock 4's rightmost serif pixels without touching '-P'. */
            if (row < 5 || row > 8) nativeLabelSetPixel(tiles, 32, 16, 2 + row, 12);
            for (col = 0; col < 10; col++)
            {
                char c = sCountArt[idx][row][col];
                int color = (c >= '1' && c <= '7') ? c - '0' :
                            c == 'D' ? 13 : c == 'E' ? 14 : c == 'F' ? 15 : 12;
                nativeLabelSetPixel(tiles, 32, 6 + col, 2 + row, color);
            }
        }
    }
}

/* Preserve the native square frame and circular badge while stamping the
 * P5-P8 chunky bold white numeral and 1-pixel dark outline. */
static void nativeMarkerNumber(u8* marker, int digit)
{
    int row, col, idx = digit - 5;
    for (row = 0; row < 9; row++)
        for (col = 0; col < 10; col++)
        {
            char c = sMarkerArt[idx][row][col];
            int color = c == '1' ? 1 : c == '6' ? 6 : c == '5' ? 5 : 4;
            nativeLabelSetPixel(marker, 16, 3 + col, 3 + row, color);
        }
}

static void nativeLabelCompress(const u8* tiles, int bytes, u8* output)
{
    int i;
    *(u32*)output = 0x10 | bytes << 8;
    output += 4;
    for (i = 0; i < bytes; i++)
    {
        if (!(i & 7)) *output++ = 0;
        *output++ = tiles[i];
    }
}

static void ring_initNativeLabels(SpmState* menu)
{
    u32* raw;
    int i;
    sNativeMenuContext = menu;
    sNativeMenuExtras = frmheap_calloc(&gSceneState.raceState.frameHeap, 1, sizeof(NativeMenuExtras));
    raw = sNativeMenuExtras->nativeMarkerTiles;
    if (ring_viewPlayerId() >= 4)
    {
        int slot = ring_viewPlayerId() - 4;
        LZ77UnCompWram(_080D8E9C[3].tiles, raw);
        nativeLabelNumber((u8*)raw, 64, ring_viewPlayerId() + 1);
        nativeLabelCompress((u8*)raw, 512, sNativeMenuExtras->playerLabel);
        for (i = 0; i < 10; i++) sNativeMenuExtras->playerPalette[i] = _080D8E9C[3].palette[i];
        for (i = 0; i < 6; i++) sNativeMenuExtras->playerPalette[10 + i] = sPlayerPalettes[slot][i];
    }
    if (sRing.count > 4)
    {
        int slot = sRing.count - 5;
        LZ77UnCompWram(_080D8EBC[3].tiles, raw);
        nativeLabelNumber((u8*)raw, 32, sRing.count);
        nativeLabelCompress((u8*)raw, 256, sNativeMenuExtras->countLabel);
        for (i = 0; i < 16; i++) sNativeMenuExtras->countPalette[i] = _080D8EBC[3].palette[i];
        for (i = 0; i < 7; i++) sNativeMenuExtras->countPalette[1 + i] = sCountPalettes[slot][i];
    }
}

/* Native pages intentionally share their state and graphics cache. Resetting
 * the heap or bitmap VRAM between them destroys the next page's inputs. */
static SpmState* ring_getNativeMenu(void)
{
    FrameHeap* heap;
    SpmState* menu;
    if (sNativeMenuContext) return sNativeMenuContext;
    heap = &gSceneState.raceState.frameHeap;
    frmheap_init(heap, (void*)0x0202A400, 0x8000);
    menu = frmheap_calloc(heap, 1, sizeof(SpmState));
    spm_setState(menu);
    ring_initNativeLabels(menu);
    return menu;
}

const u32* ring_nativePlayerLabel(const u32* original)
{
    if (!sNativeMenuContext) return original;
    return ring_viewPlayerId() < 4 ? _080D8E9C[ring_viewPlayerId()].tiles : (const u32*)sNativeMenuExtras->playerLabel;
}

const u16* ring_nativePlayerPalette(const u16* original)
{
    if (!sNativeMenuContext) return original;
    return ring_viewPlayerId() < 4 ? _080D8E9C[ring_viewPlayerId()].palette : sNativeMenuExtras->playerPalette;
}

const u32* ring_nativeCountLabel(const u32* original)
{
    if (!sNativeMenuContext)
        return sMultiPakCountOverride >= 2 && sMultiPakCountOverride < 4 ? _080D8EBC[sMultiPakCountOverride].tiles : original;
    return sRing.count <= 4 ? _080D8EBC[sRing.count - 1].tiles : (const u32*)sNativeMenuExtras->countLabel;
}

const u16* ring_nativeCountPalette(const u16* original)
{
    if (!sNativeMenuContext)
        return sMultiPakCountOverride >= 2 && sMultiPakCountOverride < 4 ? _080D8EBC[sMultiPakCountOverride].palette : original;
    return sRing.count <= 4 ? _080D8EBC[sRing.count - 1].palette : sNativeMenuExtras->countPalette;
}

int ring_nativeCountIndex(int original)
{
    if (!sNativeMenuContext)
        return sMultiPakCountOverride >= 2 && sMultiPakCountOverride < 4 ? (int)sMultiPakCountOverride : original;
    return sRing.count <= 4 ? (int)sRing.count - 1 : 3;
}

typedef struct
{
    s16 x, y;
    s8 up, down, left, right;
} NativeCharacterNavigation;
extern const NativeCharacterNavigation _080D9274[9];

void ring_restoreNativeMenuKeys(void)
{
    extern u16 gKeyBuf[8], gKeyTriggerBuf[8], gKeyRepeatTriggerBuf[8];
    if (!sNativeHostKeysSaved) return;
    gKeyBuf[0] = sNativeHostKeys[0];
    gKeyTriggerBuf[0] = sNativeHostKeys[1];
    gKeyRepeatTriggerBuf[0] = sNativeHostKeys[2];
    sNativeHostKeysSaved = FALSE;
}


/* Every console retains the native local animation slot. The ring roster
 * extends confirmation/duplicate checks to eight players, while the original
 * chooser owns selection voices, portrait fades, roulette and the host OK. */
typedef struct
{
    u8 flags, dirty;
    u16 animation, frame, selectedStyle;
    u8 remaining[12];
} NativeCharacterPortrait;

void ring_switchNativeBattlePage(SpmState* menu);

int ring_nativeCharactersPending(int pending)
{
    if (!sNativeCharacterMenu) return pending;
    return sNativeCharactersReady != (1 << sRing.count) - 1;
}

int ring_nativeRandomCharacter(int original)
{
    return sNativeCharacterMenu ? sNativeCharacterChoices[ring_viewPlayerId()] : original;
}

static void ring_selectRandomCharacters(void)
{
    u32 i, j, used = 0;
    sNativeMenuExtras->randomCharacters = 0;
    for (i = 0; i < sRing.count; i++)
        if (sNativeCharacterChoices[i] != 4) used |= 1 << sNativeCharacterChoices[i];
    for (i = 0; i < sRing.count; i++)
        if (sNativeCharacterChoices[i] == 4)
        {
            u32 first = (sRing.rounds + i * 3) & 7;
            for (j = 0; j < 8; j++)
            {
                u32 candidate = (first + j) & 7;
                candidate += candidate >= 4;
                if (!(used & (1 << candidate)))
                {
                    sNativeCharacterChoices[i] = candidate;
                    used |= 1 << candidate;
                    break;
                }
            }
            sNativeMenuExtras->randomCharacters |= 1 << i;
        }
}

static void ring_animateRemoteConfirmation(unsigned id, bool32 selected)
{
    extern const u16 _080D92D6[9];
    NativeCharacterPortrait* portraits = (NativeCharacterPortrait*)((u8*)sNativeCharacterMenu + 0x5E4);
    u32 choice = sNativeCharacterChoices[id];
    if (choice == 4 || id == ring_viewPlayerId()) return;
    portraits[choice].dirty = 1;
    portraits[choice].animation = selected ? 1 : 2;
    portraits[choice].selectedStyle = selected ? 1 : 0;
    if (!ringSettings_activeSharedAudio())
        m4aSongNumStart(selected ? _080D92D6[choice] : 0x90);
    /* Shared mixing gets this voice from the selecting console's native
     * local animation, rather than duplicating it on every remote screen. */
}

void ring_nativeMenuFrame(void)
{
    extern u16 gKeyBuf[8], gKeyTriggerBuf[8], gKeyRepeatTriggerBuf[8];
    u16 held, localTrigger;
    u32 i, j, readyBefore, allReady;
    int phase;
    if (!sNativeCharacterMenu && !sNativeCourseMenu) return;
    sNativeHostKeys[0] = gKeyBuf[0];
    sNativeHostKeys[1] = gKeyTriggerBuf[0];
    sNativeHostKeys[2] = gKeyRepeatTriggerBuf[0];
    sNativeHostKeysSaved = TRUE;
    if (sNativeCourseMenu)
        return;
    held = gKeyBuf[ring_viewPlayerId()];
    localTrigger = gKeyTriggerBuf[ring_viewPlayerId()];
    readyBefore = sNativeCharactersReady;
    allReady = (1 << sRing.count) - 1;
    phase = sNativeCharacterMenu->characterPhases[0];
    if (phase < 2)
    {
        /* sub_8006E08 (13 frames on fresh resume) and phases 0..1 (intro
         * slide-in) run before the character grid is interactive. Ignore all
         * inputs here so an early B cannot latch sNativeCharacterBack = 2
         * before spm_chooseCharacter resets characterPhases[0] = 0. */
        gKeyBuf[0] = held & ~(A_BUTTON | B_BUTTON | START_BUTTON);
        gKeyTriggerBuf[0] = 0;
        gKeyRepeatTriggerBuf[0] = 0;
        return;
    }
    if (phase <= 4 && !sNativeCharacterConfirm && !sNativeCharacterBack)
    {
        for (i = 0; i < sRing.count; i++)
        {
            u16 input = gKeyTriggerBuf[i];
            const NativeCharacterNavigation* choice = &_080D9274[sNativeCharacterChoices[i]];
            if (input & B_BUTTON)
            {
                if (!i && !(sNativeCharactersReady & 1)) sNativeCharacterBack = TRUE;
                if (sNativeCharactersReady & (1 << i)) ring_animateRemoteConfirmation(i, FALSE);
                sNativeCharactersReady &= ~(1 << i);
            }
            else if (!(sNativeCharactersReady & (1 << i)))
            {
                u16 direction = gKeyRepeatTriggerBuf[i];
                int next = direction & DPAD_UP ? choice->up :
                           direction & DPAD_DOWN ? choice->down :
                           direction & DPAD_LEFT ? choice->left :
                           direction & DPAD_RIGHT ? choice->right : sNativeCharacterChoices[i];
                if (next >= 0) sNativeCharacterChoices[i] = next;
                if (input & (A_BUTTON | START_BUTTON))
                {
                    /* Multiple players may reserve Random. Resolve the
                     * common permutation only after the host accepts OK. */
                    for (j = 0; j < sRing.count; j++)
                        if (next != 4 && j != i && (sNativeCharactersReady & (1 << j)) &&
                            sNativeCharacterChoices[j] == next) break;
                    if (j == sRing.count)
                    {
                        sNativeCharactersReady |= 1 << i;
                        ring_animateRemoteConfirmation(i, TRUE);
                    }
                }
            }
        }
        if (sNativeCharactersReady == allReady)
        {
            /* Wait 2 frames after the last player locks in so every console
             * has finished phase 2 -> 3 -> 4 and enters phase 5 in lockstep. */
            if (readyBefore == allReady && sNativeMenuExtras->allReadyFrames >= 2 &&
                (gKeyTriggerBuf[0] & (A_BUTTON | START_BUTTON)))
            {
                ring_selectRandomCharacters();
                sNativeCharacterConfirm = TRUE;
            }
            if (sNativeMenuExtras->allReadyFrames < 255)
                sNativeMenuExtras->allReadyFrames++;
        }
        else
        {
            sNativeMenuExtras->allReadyFrames = 0;
        }
    }
    if (phase == 2)
    {
        int choice = sNativeCharacterChoices[ring_viewPlayerId()];
        if (sNativeCharacterMenu->characterCells[0] != choice)
        {
            extern const u8* _080D93D0[9];
            int character = choice - (choice > 4);
            sNativeCharacterMenu->characterCells[0] = choice;
            sNativeCharacterMenu->portraitChangeState = 2;
            sNativeCharacterMenu->portraitPaletteChangeState = 2;
            LZ77UnCompWram((const u32*)_080D93D0[character], (void*)0x02014000);
            sNativeCharacterMenu->nameTilesDirty = 1;
            m4aSongNumStart(0x8D);
        }
    }
    if (phase >= 7 && sNativeCharacterConfirm && !sNativeMenuExtras->randomPortraitsDone)
    {
        for (i = 0; i < sRing.count; i++)
            if (sNativeMenuExtras->randomCharacters & (1 << i)) ring_animateRemoteConfirmation(i, TRUE);
        sNativeMenuExtras->randomPortraitsDone = TRUE;
    }
    gKeyBuf[0] = held & ~(A_BUTTON | B_BUTTON | START_BUTTON);
    gKeyTriggerBuf[0] = localTrigger & (L_BUTTON | R_BUTTON | SELECT_BUTTON);
    gKeyRepeatTriggerBuf[0] = 0;
    if (phase == 2 && (sNativeCharactersReady & (1 << ring_viewPlayerId()))) gKeyTriggerBuf[0] |= A_BUTTON;
    if ((phase == 3 || phase == 4) && (readyBefore & (1 << ring_viewPlayerId())) &&
        !(sNativeCharactersReady & (1 << ring_viewPlayerId()))) gKeyTriggerBuf[0] |= B_BUTTON;
    else if (phase == 4 && !sNativeCharacterConfirm && sNativeCharactersReady != allReady &&
             (sNativeCharactersReady & (1 << ring_viewPlayerId())))
        sNativeCharacterMenu->characterPhases[0] = 3;
    if (phase == 4 && sNativeCharacterConfirm) gKeyTriggerBuf[0] |= A_BUTTON;
    if (sNativeCharacterBack == 1)
    {
        /* Inject Back once. Re-entering phase 2 every frame restarts the
         * stock exit animation forever and strands mode changes here. */
        sNativeCharacterMenu->characterPhases[0] = 2;
        gKeyTriggerBuf[0] = B_BUTTON;
        sNativeCharacterBack = 2;
    }
}

int ring_nativeRandomTick(void)
{
    extern const u8 _080D947C[9], _080D9485[9];
    extern const u16 _080D92C4[9];
    extern const u8* _080D93D0[9];
    u32 i, viewId;
    bool32 anyStepped = FALSE;
    if (!sNativeCharacterMenu) return 0;
    if (!sNativeMenuExtras->randomCharacters) return 2;
    if (!sNativeMenuExtras->randomRouletteInit)
    {
        u32 rank = 0;
        for (i = 0; i < sRing.count; i++)
        {
            sNativeMenuExtras->randomCells[i] = sNativeCharacterChoices[i];
            sNativeMenuExtras->randomSteps[i] = 0;
            if (sNativeMenuExtras->randomCharacters & (1 << i))
                sNativeMenuExtras->randomStopSteps[i] = (u8)(24 + rank++ * 8);
            else
                sNativeMenuExtras->randomStopSteps[i] = 0;
        }
        sNativeMenuExtras->randomSpinning = sNativeMenuExtras->randomCharacters;
        sNativeMenuExtras->randomFrameTick = 0;
        sNativeMenuExtras->randomRouletteInit = 1;
        /* Keep stock phase 7's 60-frame confirmation hold after the roulette finishes. */
        *(u32*)((u8*)sNativeCharacterMenu + 0x6D0) = 1;
        return 1;
    }
    if (!sNativeMenuExtras->randomSpinning)
    {
        sNativeMenuExtras->randomPortraitsDone = TRUE;
        return 2;
    }
    if (++sNativeMenuExtras->randomFrameTick <= 3) return 1;
    sNativeMenuExtras->randomFrameTick = 0;
    viewId = ring_viewPlayerId();
    for (i = 0; i < sRing.count; i++)
    {
        if (!(sNativeMenuExtras->randomSpinning & (1 << i))) continue;
        if (sNativeMenuExtras->randomSteps[i] < sNativeMenuExtras->randomStopSteps[i])
        {
            u8 cell = sNativeMenuExtras->randomCells[i];
            cell = (i & 1) ? _080D9485[cell] : _080D947C[cell];
            sNativeMenuExtras->randomCells[i] = cell;
            sNativeMenuExtras->randomSteps[i]++;
            anyStepped = TRUE;
            if (i == viewId)
            {
                int ch = cell - (cell > 4);
                sNativeCharacterMenu->characterCells[0] = cell;
                LZ77UnCompWram((const u32*)_080D93D0[ch], (void*)0x02014000);
                sNativeCharacterMenu->nameTilesDirty = 1;
            }
        }
        else
        {
            u8 cell = sNativeCharacterChoices[i];
            sNativeMenuExtras->randomCells[i] = cell;
            sNativeMenuExtras->randomSpinning &= (u8)~(1 << i);
            if (i == viewId)
            {
                NativeCharacterPortrait* portraits = (NativeCharacterPortrait*)((u8*)sNativeCharacterMenu + 0x5E4);
                int ch = cell - (cell > 4);
                sNativeCharacterMenu->characterCells[0] = cell;
                LZ77UnCompWram((const u32*)_080D93D0[ch], (void*)0x02014000);
                sNativeCharacterMenu->nameTilesDirty = 1;
                portraits[cell].dirty = 1;
                portraits[cell].animation = 1;
                portraits[cell].selectedStyle = 2;
                m4aSongNumStart(_080D92C4[cell]);
            }
            else
            {
                ring_animateRemoteConfirmation(i, TRUE);
            }
        }
    }
    if (anyStepped) m4aSongNumStart(0x8D);
    return 1;
}

static unsigned ring_animatedNativeCharacter(unsigned id)
{
    if (sNativeCharacterMenu->characterPhases[0] == 6 &&
        sNativeMenuExtras->randomRouletteInit &&
        (sNativeMenuExtras->randomCharacters & (1 << id)))
        return sNativeMenuExtras->randomCells[id];
    return sNativeCharacterChoices[id];
}

/* Native 4-bpp sprites never display palette-zero entries. Reserve those
 * entries for the extra 8-bpp cursors instead of borrowing animated portrait
 * colors. Each triple preserves the native highlight/body/shadow contrast. */
static const u16 sExtraCursorPalette[14] = {
    0x7F75,0x79A4,0x4082,
    0x573F,0x09DF,0x00B1,
    0x7FF6,0x6300,0x3160,
    0x7EFD,0x78F3,0x444A,
    0x7FFF,0
};
void ring_publishNativeMenuPalette(void)
{
    static u8 sMenuPalettePatched;
    unsigned color;
    if (!sRing.enabled || sRing.count <= 4 || !sNativeCharacterMenu || !sNativeMenuExtras->extendedCursorReady)
    {
        if (sMenuPalettePatched)
        {
            sMenuPalettePatched = 0;
            pltt_setDirtyFlag(TRUE);
        }
        return;
    }
    {
        extern u16 ring_mapColor(u16 rgb555);
        for (color = 0; color < 14; color++) ((vu16*)OBJ_PLTT)[(color + 1) * 16] = ring_mapColor(sExtraCursorPalette[color]);
    }
    sMenuPalettePatched = 1;
}

/* Reuse the original multipak cursor frames and confirmed-player badges.
 * The native chooser still owns only one safe local animation slot. */
bool32 ring_drawNativeCharacterCursor(SpmState* menu, int slot, int x, int y)
{
    extern const u16* _080D93A8[4];
    extern const u16* _080D93B8[4];
    static const s8 offsets[8][2] = {
        {-12,12},{12,12},{-12,-12},{12,-12},
        {0,-16},{16,0},{0,16},{-16,0}
    };
    u32 i;
    Vec2s16 position;
    u16 cells[13];
    if (menu != sNativeCharacterMenu) return FALSE;
    if (sRing.count > 4 && !sNativeMenuExtras->extendedCursorReady)
    {
        static const u8 colors[16] = {0,208,32,224,16,32,48,64,80,96,112,128,144,160,176,192};
        u8 lookup[16];
        u8* output = (u8*)sNativeMenuExtras->extendedCursorTiles;
        u32 pixel;
        for (pixel = 0; pixel < 16; pixel++) lookup[pixel] = colors[pixel];
        lookup[2] = 32 + (ring_viewPlayerId() & 3) * 48;
        for (pixel = 0; pixel < 2048; pixel++)
        {
            const u8* source;
            u32 offset;
            if (pixel < 1024)
            {
                source = (const u8*)OBJ_VRAM0;
                offset = (_080D93A8[ring_viewPlayerId() & 3][3 + pixel / 256 * 3] & 1023) * 64 + pixel % 256;
            }
            else
            {
                source = (const u8*)sNativeMenuExtras->cursorTiles;
                offset = pixel - 1024;
            }
            output[pixel] = lookup[(source[offset / 2] >> ((offset & 1) * 4)) & 15];
        }
        if (ring_viewPlayerId() >= 4)
        {
            static const u8 cursorGlyphs[4][5] = {
                {0xF,0x8,0xF,0x1,0xF}, /* 5 */
                {0xF,0x8,0xF,0x9,0xF}, /* 6 */
                {0xF,0x1,0x2,0x4,0x4}, /* 7 */
                {0xF,0x9,0xF,0x9,0xF}  /* 8 */
            };
            static const u8 cornerPos[4][3] = { {1,2,7}, {1,8,7}, {0,2,2}, {1,8,2} };
            u32 slotIdx = ring_viewPlayerId() - 4;
            u8 light = 16 + slotIdx * 48;
            u8 dark = 48 + slotIdx * 48;
            int r, c, dr, dc;
            for (r = 0; r < 7; r++)
                for (c = 0; c < 6; c++)
                {
                    u32 px = cornerPos[slotIdx][1] + c;
                    u32 py = cornerPos[slotIdx][2] + r;
                    u32 dst = cornerPos[slotIdx][0] * 256 + ((py / 8) * 2 + (px / 8)) * 64 + (py & 7) * 8 + (px & 7);
                    int ink = (r >= 1 && r <= 5 && c >= 1 && c <= 4) &&
                              (cursorGlyphs[slotIdx][r - 1] & (8 >> (c - 1)));
                    int edge = 0;
                    if (output[dst] == 0 || output[dst] == 224) continue;
                    if (output[dst] == 208 || output[dst] == dark) output[dst] = light;
                    if (ink) { output[dst] = 208; continue; }
                    for (dr = -1; dr <= 1; dr++)
                        for (dc = -1; dc <= 1; dc++)
                        {
                            int nr = r + dr - 1, nc = c + dc - 1;
                            if (nr >= 0 && nr < 5 && nc >= 0 && nc < 4 &&
                                (cursorGlyphs[slotIdx][nr] & (8 >> nc)))
                                edge = 1;
                        }
                    if (edge) output[dst] = dark;
                }
        }
        CpuCopy16(output, (void*)0x06017800, sizeof(sNativeMenuExtras->extendedCursorTiles));
        sNativeMenuExtras->extendedCursorReady = TRUE;
    }
    if (slot) return TRUE;
    position.x = x; position.y = y;
    for (i = 0; i < 13; i++) cells[i] = _080D93A8[ring_viewPlayerId() & 3][i];
    if (ring_viewPlayerId() >= 4)
        for (i = 0; i < 4; i++)
        {
            cells[1 + i * 3] |= 0x2000;
            cells[3 + i * 3] = 0x3C0 + i * 8;
        }
    oam_renderCellData(cells, &position, 0, 0, 0, 0);
    for (i = 0; i < sRing.count; i++)
    {
        const NativeCharacterNavigation* choice;
        if (i == ring_viewPlayerId() || !(sNativeCharactersReady & (1 << i))) continue;
        choice = &_080D9274[ring_animatedNativeCharacter(i)];
        position.x = choice->x + offsets[i][0];
        position.y = choice->y + offsets[i][1];
        if (i < 4) oam_renderCellData(_080D93B8[i], &position, 0, 0, 0, 0);
        else
        {
            u16 badge[4];
            badge[0] = 1; badge[1] = 0x20F8; badge[2] = 0x41F8;
            badge[3] = 0x3E0 + (i - 4) * 8;
            oam_renderCellData(badge, &position, 0, 0, 0, 0);
        }
    }
    return TRUE;
}

static int ring_chooseNativeCharacters(u8* characters, int mode, int engine)
{
    extern bool32 spm_chooseCharacter(SpmState*, int resume, int allowBack);
    extern void sub_8001DDC(void);
    extern void sub_800C680(void);
    u16* tiles;
    u32 i, row, col;
    int accepted;
    SpmState* menu;
    bool32 fresh = !sNativeMenuContext;
    menu = ring_getNativeMenu();
    tiles = sNativeMenuExtras->cursorTiles;
    menu->menuPage = MENU_PAGE_CHARACTER;
    menu->lastPlayer = 0;
    menu->localPlayerId = 0;
    menu->playerCount = sRing.count;
    menu->gamemode = mode == GP_MODE ? GAMEMODE_GP : mode == BATTLE_MODE ? GAMEMODE_BATTLE : GAMEMODE_VS;
    menu->raceSpeed = mode == BATTLE_MODE ? RACE_SPEED_UNSET : engine;
    menu->character = characters[ring_viewPlayerId()];
    menu->cup = menu->track = -1;
    menu->reenteringLinkMenu = 1;
    menu->suppressConnectionCheck = 1;
    for (i = 0; i < 8; i++)
        sNativeCharacterChoices[i] = characters[i] + (characters[i] >= 4);
    {
        extern const u32 _080B042C[];
        u32* native = sNativeMenuExtras->nativeMarkerTiles;
        LZ77UnCompWram(_080B042C, native);
        for (i = 0; i < 4; i++)
        {
            u8* marker = (u8*)tiles + i * 128;
            CpuCopy16(native, marker, 128);
            nativeMarkerNumber(marker, i + 5);
            for (row = 0; row < 16; row++)
                for (col = 0; col < 16; col++)
                {
                    u32 color = nativeLabelPixel(marker, 16, col, row);
                    if (i && color >= 4 && color <= 6) color += i * 3;
                    if (i && color == 2) color = 4 + i * 3;
                    nativeLabelSetPixel(marker, 16, col, row, color);
                }
        }
    }
    sNativeMenuExtras->extendedCursorReady = FALSE;
    sNativeMenuExtras->randomCharacters = 0;
    sNativeMenuExtras->randomSpinning = 0;
    sNativeMenuExtras->randomFrameTick = 0;
    sNativeMenuExtras->randomRouletteInit = 0;
    sNativeMenuExtras->allReadyFrames = 0;
    sNativeMenuExtras->randomPortraitsDone = FALSE;
    *(u8*)0x03000019 = sNativeCharacterChoices[ring_viewPlayerId()];
    sNativeCharactersReady = sNativeCharacterConfirm = sNativeCharacterBack = 0;
    menu->characterPhases[0] = 0;
    sNativeCharacterMenu = menu;
    scene_setVBlankFunc(sub_8001DDC);
    vcount_reset();
    vcount_register(79, sub_800C680);
    irq_updateMask(IRQ_UPDATE_MODE_OR, IRQ_MASK_VCOUNT);
    oam_init();
    trns_init();
    main_setKeyRepeat(20, 5);
    accepted = spm_chooseCharacter(menu, fresh ? 1 : 0, 1);
    sNativeCharacterMenu = 0;
    for (i = 0; i < 8; i++)
        characters[i] = sNativeCharacterChoices[i] - (sNativeCharacterChoices[i] > 4);
    return accepted;
}

/* The stock engine page owns its original art, animations and selection
 * logic. Its local presentation context never contains ring player arrays. */
bool32 ring_chooseMultiPakMode(SpmState* menu, int resume)
{
    extern bool32 spm_chooseModeAndClass(SpmState*, int resume);
    extern bool32 ringMirror_isDefinitiveMultiPak(void);
    s32 savedLastPlayer = menu->lastPlayer;
    bool32 accepted;
    if (savedLastPlayer >= 2 && ringMirror_isDefinitiveMultiPak())
    {
        sMultiPakCountOverride = (u8)savedLastPlayer;
        menu->lastPlayer = 1;
    }
    accepted = spm_chooseModeAndClass(menu, resume);
    menu->lastPlayer = savedLastPlayer;
    sMultiPakCountOverride = 0;
    return accepted;
}

static int ring_chooseNativeMode(int* mode, int* engine, bool32 chooseMode)
{
    extern bool32 spm_chooseModeAndClass(SpmState*, int resume);
    extern void sub_8001DDC(void);
    extern void sub_800C680(void);
    SpmState* menu;
    bool32 fresh = !sNativeMenuContext;
    menu = ring_getNativeMenu();
    menu->menuPage = MENU_PAGE_MODE;
    /* Class Back can enter game selection inside the same stock routine.
     * Keep its linked two-player widget context even on class-only entry. */
    menu->lastPlayer = 1;
    menu->playerCount = sRing.count;
    menu->localPlayerId = 0;
    menu->selectedPlayerLimit = 0;
    menu->gamemode = *mode == GP_MODE ? GAMEMODE_GP : *mode == BATTLE_MODE ? GAMEMODE_BATTLE : GAMEMODE_VS;
    menu->raceSpeed = chooseMode ? RACE_SPEED_UNSET : *engine;
    menu->character = -1;
    menu->cup = -1;
    menu->track = -1;
    menu->reenteringLinkMenu = 1;
    menu->bgState.DISPCNT = 0;
    menu->suppressConnectionCheck = 1;
    scene_setVBlankFunc(sub_8001DDC);
    vcount_reset();
    vcount_register(79, sub_800C680);
    irq_updateMask(IRQ_UPDATE_MODE_OR, IRQ_MASK_VCOUNT);
    oam_init();
    trns_init();
    main_setKeyRepeat(20, 5);
    ((u8*)0x03000010)[0x17] = 1;
    if (chooseMode || fresh)
    {
        /* Stock two-pak mode already supplies GP, Vs. and Battle widgets.
         * Keep its two-slot presentation separate from ring participants. */
        ((u8*)0x03000010)[1] = *mode == GP_MODE ? 0 : *mode == BATTLE_MODE ? 2 : 1;
    }
    /* Initialize the native mode page before using its class-page resume
     * path when this context has just been allocated. */
    if (!spm_chooseModeAndClass(menu, chooseMode || fresh ? 0 : 1))
    {
            return FALSE;
    }
    *mode = menu->gamemode == GAMEMODE_GP ? GP_MODE : menu->gamemode == GAMEMODE_BATTLE ? BATTLE_MODE : VS_MODE;
    *engine = *mode == BATTLE_MODE ? 0 : menu->raceSpeed;
    if (*mode == BATTLE_MODE)
    {
        extern void ringMirror_clearMode(void);
        ringMirror_clearMode();
    }
    return TRUE;
}

/* Resolve Battle thumbnail/palette widgets and Multi-Pak Battle race launch
 * against the active GBA/SNES Battle set. */
u32 ring_nativeBattleTrack(int arena)
{
    extern const u32 gBattleCup[4];
    SpmState* menu = sNativeCourseMenu ? sNativeCourseMenu : *(SpmState**)0x0203EBE8;
    if (menu && menu->gamemode == GAMEMODE_BATTLE && menu->trackPage)
        return track_getRetroBattleTrack(arena);
    if (!sRing.enabled && sMultiPakBattleRetro)
        return track_getRetroBattleTrack(arena);
    return gBattleCup[arena];
}

void ring_switchNativeBattlePage(SpmState* menu)
{
    volatile u32* previewPhase = (volatile u32*)0x0203EBFC;
    if (!menu || menu->gamemode != GAMEMODE_BATTLE || !menu->canSelectRetro) return;
    menu->trackPage ^= 1;
    if (menu != sNativeCourseMenu) sMultiPakBattleRetro = menu->trackPage;
    m4aSongNumStart(0x93);
    /* Swap the native EXTRA / NORMAL badge tile at OBJ tile 0x050 (0x06010A00),
     * matching _0800B8BE in Race Cup Select. */
    dmaq_enqueue(dmaq_getVBlankDmaQueue(),
                 (const void*)(menu->trackPage ? 0x02018000 : 0x02017C00),
                 (void*)0x06010A00,
                 0x80000100);
    /* Schedule the same two-phase preview reload as a native cursor move.
     * State 2 loads graphics, then state 1 publishes graphics and palette.
     * Calling the loader while idle (state 0) does not reload anything. */
    *previewPhase = 2;
}

/* Deterministic shuffle-bag RNG seeded from lockstep menu frame counter + round. */
static u32 sRandomTrackBagRaceLo, sRandomTrackBagRaceHi;
static u8 sRandomTrackBagBattle;
u32 gRingRandomRollCount;

static u32 ring_nextRandomSeed(SpmState* menu)
{
    u32 localFrame = sRing.enabled ? 0u : *(const u32*)((const u8*)menu + 0x4C);
    u32 seed = localFrame ^ (sRing.rounds * 2654435761u) ^ (gRingRandomRollCount * 2246822519u);
    seed = seed * 1664525u + 1013904223u;
    return seed;
}

static void ring_rollRandomTrack(SpmState* menu, int state)
{
    volatile u32* previewPhase = (volatile u32*)0x0203EBFC;
    static u32 sLastRandomRollStamp;
    u32 stamp = sRing.enabled ? sRing.rounds : gSceneState.field14;
    u32 seed;
    if (stamp - sLastRandomRollStamp < 8u && sLastRandomRollStamp != 0)
        return;
    sLastRandomRollStamp = stamp ? stamp : 1u;
    seed = ring_nextRandomSeed(menu);
    if (menu->gamemode == GAMEMODE_BATTLE && state == 5)
    {
        u32 total = menu->canSelectRetro ? 8u : 4u;
        u32 mask = total - 1u;
        u32 cur = (u32)((menu->trackPage ? 4 : 0) + (menu->trackSelectState.track & 3));
        u8 fullMask = (u8)((1u << total) - 1u);
        u32 pick, tries;
        if ((sRandomTrackBagBattle & fullMask) == fullMask)
            sRandomTrackBagBattle = 0;
        pick = seed & mask;
        for (tries = 0; tries < total; tries++)
        {
            u32 cand = (pick + tries) & mask;
            if (cand != cur && !(sRandomTrackBagBattle & (1u << cand)))
            {
                pick = cand;
                break;
            }
        }
        if (sRing.enabled && sRing.count)
        {
            u16 words[8];
            if (ring_exchangeWord((u16)(pick & 7u), words))
                pick = (u32)(words[0] & 7u);
        }
        sRandomTrackBagBattle |= (u8)(1u << pick);
        if ((pick >= 4u) != (menu->trackPage != 0))
            ring_switchNativeBattlePage(menu);
        menu->track = (int)(pick & 3u);
        menu->trackSelectState.track = menu->track;
        *previewPhase = 2;
        gRingRandomRollCount++;
        m4aSongNumStart(0x8E);
        return;
    }
    if ((menu->gamemode == GAMEMODE_QUICKRUN || menu->gamemode == GAMEMODE_VS) &&
        (state == 3 || state == 5))
    {
        extern void spm_loadCupGfx(SpmState*, int cup);
        extern void sub_8002E08(SpmState*, int cup);
        extern void sub_8002E50(SpmState*, int track);
        u32 candMask = 0;
        u32 count = 0, i, pick = 0, idx, seen = 0;
        u32 page = menu->trackPage ? 1u : 0u;
        u32 cc = (u32)(menu->raceSpeed <= 2 ? menu->raceSpeed : 2);
        u32 curId = (u32)(menu->trackSelectState.cup * 4 + menu->trackSelectState.track);
        for (i = 0; i < 20; i++)
        {
            u32 cup = i >> 2;
            if (menu->unlockedTracksTable[page * 15u + cup * 3u + cc] != 0) continue;
            candMask |= 1u << i;
            count++;
        }
        if (count == 0) return;
        idx = seed & 31u;
        while (idx >= count) idx -= count;
        /* First pass: pick idx-th unlocked candidate. */
        for (i = 0; i < 20; i++)
        {
            if (!(candMask & (1u << i))) continue;
            if (seen == idx) { pick = i; break; }
            seen++;
        }
        /* Second pass: prefer an unused candidate != current course. */
        for (i = 0; i < 20; i++)
        {
            u32 cand = pick + i;
            u32 globalId, used;
            if (cand >= 20u) cand -= 20u;
            if (!(candMask & (1u << cand))) continue;
            globalId = page * 20u + cand;
            used = (globalId < 32u) ? ((sRandomTrackBagRaceLo >> globalId) & 1u)
                                    : ((sRandomTrackBagRaceHi >> (globalId - 32u)) & 1u);
            if (cand != curId && !used) { pick = cand; break; }
        }
        if (i == 20)
        {
            sRandomTrackBagRaceLo = 0;
            sRandomTrackBagRaceHi = 0;
        }
        if (sRing.enabled && sRing.count)
        {
            u16 words[8];
            if (ring_exchangeWord((u16)(pick & 0x1Fu), words))
                pick = (u32)(words[0] & 0x1Fu);
        }
        {
            u32 globalId = page * 20u + pick;
            if (globalId < 32u) sRandomTrackBagRaceLo |= 1u << globalId;
            else sRandomTrackBagRaceHi |= 1u << (globalId - 32u);
        }
        {
            int oldCup = menu->trackSelectState.cup;
            menu->cup = (int)(pick >> 2);
            menu->track = (int)(pick & 3u);
            menu->trackSelectState.cup = menu->cup;
            menu->trackSelectState.track = menu->track;
            if (state == 5 && oldCup != menu->cup && (u32)oldCup < 5u && (u32)menu->cup < 5u)
            {
                u8* a = (u8*)&menu->trackSelectState.unkCupContainer[oldCup];
                u8* b = (u8*)&menu->trackSelectState.unkCupContainer[menu->cup];
                u32 k;
                for (k = 0; k < sizeof(CupUnkContainer); k++)
                {
                    u8 tmp = a[k];
                    a[k] = b[k];
                    b[k] = tmp;
                }
            }
        }
        sub_8002E08(menu, menu->cup);
        sub_8002E50(menu, menu->track);
        spm_loadCupGfx(menu, menu->cup);
        menu->trackSelectState.field41_0x100 = 0;
        menu->trackSelectState.field16_0xac = 1;
        *previewPhase = 2;
        gRingRandomRollCount++;
        m4aSongNumStart(0x8E);
    }
}

u8 gRingShuffleMode;

void ring_resetMultiPakSession(void)
{
    u32 i;
    for (i = 0; i < 8; i++)
    {
        sRoundScores[i] = 0;
        sRoundPrevScores[i] = 0;
        sBattlePlaces[i] = 0xFF;
    }
    sEliminated = 0;
    sRoundEndGrace = 0;
    gRingShuffleMode = 0;
}

/* Lockstep-deterministic next random course/arena for Ring & Multi-Pak Shuffle Mode in results_main. */
static void ring_pickNextShuffleCourse(int* courseOut, int* retroOut, u32 salt)
{
    extern int sub_8013FA0(int cc);
    extern int sub_8013FF0(int cup, int cc);
    u32 base = sRing.enabled ? sRing.rounds : (salt ^ (gRingRandomRollCount * 2654435761u));
    u32 seed = (base * 1664525u + 1013904223u) ^ ((u32)(*courseOut) << 8) ^ ((u32)(*retroOut) << 16);
    if (sBattle)
    {
        bool32 canRetro = FALSE;
        if (sRing.enabled)
            canRetro = (sRingExtraLockMask != 0x7FFF);
        else
        {
            u32 cup, c;
            for (cup = 0; cup < 5 && !canRetro; cup++)
                for (c = 0; c < 3 && !canRetro; c++)
                    if (sub_8013FF0((int)cup, (int)c) == 0)
                        canRetro = TRUE;
        }
        {
            u32 total = canRetro ? 8u : 4u;
            u32 mask = total - 1u;
            u32 cur = (u32)((*retroOut ? 4 : 0) + (*courseOut & 3));
            u8 fullMask = (u8)((1u << total) - 1u);
            u32 pick = seed & mask, tries;
            if ((sRandomTrackBagBattle & fullMask) == fullMask)
                sRandomTrackBagBattle = 0;
            for (tries = 0; tries < total; tries++)
            {
                u32 cand = (pick + tries) & mask;
                if (cand != cur && !(sRandomTrackBagBattle & (1u << cand)))
                {
                    pick = cand;
                    break;
                }
            }
            sRandomTrackBagBattle |= (u8)(1u << pick);
            *retroOut = (pick >= 4u) ? 1 : 0;
            *courseOut = (int)(pick & 3u);
        }
    }
    else
    {
        u32 candidates[40];
        u32 count = 0, i, pick, idx;
        u32 cc = (u32)(sEngine <= 2 ? sEngine : 2);
        u32 curId = (u32)((*retroOut ? 20 : 0) + (*courseOut));
        for (i = 0; i < 40; i++)
        {
            u32 page = (i >= 20u) ? 1u : 0u;
            u32 inPage = page ? (i - 20u) : i;
            u32 cup = inPage >> 2;
            if (sRing.enabled)
            {
                if (page == 0 && cup == 4 && ((sRingSpecialLockMask >> cc) & 1u)) continue;
                if (page == 1 && ((sRingExtraLockMask >> (cup * 3u + cc)) & 1u)) continue;
            }
            else
            {
                if (page == 0 && cup == 4 && sub_8013FA0((int)cc) != 0) continue;
                if (page == 1 && sub_8013FF0((int)cup, (int)cc) != 0) continue;
            }
            candidates[count++] = i;
        }
        if (count == 0) return;
        idx = seed & 63u;
        while (idx >= count) idx -= count;
        pick = candidates[idx];
        for (i = 0; i < count; i++)
        {
            u32 pos = idx + i;
            u32 cand, used;
            if (pos >= count) pos -= count;
            cand = candidates[pos];
            used = (cand < 32u) ? ((sRandomTrackBagRaceLo >> cand) & 1u)
                                : ((sRandomTrackBagRaceHi >> (cand - 32u)) & 1u);
            if (cand != curId && !used) { pick = cand; break; }
        }
        if (i == count)
            sRandomTrackBagRaceLo = sRandomTrackBagRaceHi = 0;
        if (pick < 32u) sRandomTrackBagRaceLo |= 1u << pick;
        else sRandomTrackBagRaceHi |= 1u << (pick - 32u);
        *retroOut = (pick >= 20u) ? 1 : 0;
        *courseOut = (int)(pick >= 20u ? (pick - 20u) : pick);
    }
    gRingRandomRollCount++;
}

/* Called at _0800C422 inside spm_chooseCourse for both Ring Link and Multi-Pak
 * Link. Handles SELECT random/shuffle track selection (Quick Run / VS / Battle),
 * Battle L/R toggling, and renders the native [L]/[R] + EXTRA / NORMAL prompt. */
void ring_updateNativeBattleRetro(SpmState* menu, int state)
{
    extern u16 gKeyTriggerBuf[8], gKeyRepeatTriggerBuf[8];
    extern const u16 _080C9010[];
    extern const u16 _080C902C[];
    extern Vec2s16 _080D9654;
    extern Vec2s16 _080D9658;
    if (!menu) return;
    {
        extern bool32 ringMirror_hasMultiPakStockPeer(void);
        if (ringMirror_hasMultiPakStockPeer())
        {
            if (menu->gamemode == GAMEMODE_BATTLE)
            {
                menu->trackPage = 0;
                if (menu != sNativeCourseMenu) sMultiPakBattleRetro = 0;
            }
            return;
        }
    }
    if ((menu->gamemode == GAMEMODE_QUICKRUN || menu->gamemode == GAMEMODE_VS || menu->gamemode == GAMEMODE_BATTLE) &&
        (state == 3 || state == 5))
    {
        if (gKeyTriggerBuf[0] & SELECT_BUTTON)
        {
            ring_rollRandomTrack(menu, state);
            gKeyTriggerBuf[0] &= ~SELECT_BUTTON;
            gKeyRepeatTriggerBuf[0] &= ~SELECT_BUTTON;
        }
    }
    if (menu->gamemode != GAMEMODE_BATTLE) return;
    if (!menu->canSelectRetro)
    {
        menu->trackPage = 0;
        if (menu != sNativeCourseMenu) sMultiPakBattleRetro = 0;
        return;
    }
    if (state == 5)
    {
        if (menu != sNativeCourseMenu) sMultiPakBattleRetro = (u8)menu->trackPage;
        if (gKeyTriggerBuf[0] & (L_BUTTON | R_BUTTON))
        {
            ring_switchNativeBattlePage(menu);
            gKeyTriggerBuf[0] &= ~(L_BUTTON | R_BUTTON);
            gKeyRepeatTriggerBuf[0] &= ~(L_BUTTON | R_BUTTON);
        }
        if ((*(u32*)((u8*)menu + 0x4C) & 0x2F) <= 0x1F)
            oam_renderCellData(_080C9010, &_080D9654, 0, 0, 0, 0);
        oam_renderCellData(_080C902C, &_080D9658, 0, 0, 0, 0);
    }
}

bool32 ring_unlockNativeMenu(SpmState* menu)
{
    u32 cup, cc, i;
    if (menu != sNativeCourseMenu) return FALSE;
    /* Native tables hold lock bits (1 = locked, 0 = unlocked). Mirror stock
     * Multi-Pak _080020CC using the 2-8 player union computed by ring_syncUnlocks. */
    for (i = 0; i < 30; i++) menu->unlockedTracksTable[i] = 0;
    for (cc = 0; cc < 3; cc++)
        menu->unlockedTracksTable[30 + cc] = (sRingSpecialLockMask >> cc) & 1;
    menu->unlockedTracksTable[33] = (sRingSpecialLockMask == 7) ? 1 : 0;
    if (menu->gamemode == GAMEMODE_GP || menu->gamemode == GAMEMODE_VS ||
        menu->gamemode == GAMEMODE_BATTLE)
    {
        for (cc = 0; cc < 3; cc++)
            menu->unlockedTracksTable[12 + cc] = (sRingSpecialLockMask >> cc) & 1;
        for (cup = 0; cup < 5; cup++)
            for (cc = 0; cc < 3; cc++)
                menu->unlockedTracksTable[15 + cup * 3 + cc] =
                    (sRingExtraLockMask >> (cup * 3 + cc)) & 1;
    }
    for (cc = 0; cc < 3; cc++)
        if ((sRingSpecialLockMask >> cc) & 1)
            for (cup = 0; cup < 5; cup++)
                menu->unlockedTracksTable[15 + cup * 3 + cc] = 1;
    menu->canSelectRetro = 0;
    for (i = 15; i < 30; i++)
        if (menu->unlockedTracksTable[i] == 0)
            menu->canSelectRetro = 1;
    return TRUE;
}

static int ring_chooseNativeCourse(int mode, int engine, int character,
                                  int* course, int* retro)
{
    extern bool32 spm_chooseCourse(SpmState*, int resume);
    extern void sub_8001DDC(void);
    extern void sub_800C680(void);
    extern void sub_8002E08(SpmState*, int cup);
    extern void sub_8002E50(SpmState*, int track);
    extern void sub_8006E08(SpmState*, int reloadBackground);
    SpmState* menu;
    int accepted;
    bool32 fresh = !sNativeMenuContext;
    menu = ring_getNativeMenu();
    menu->menuPage = MENU_PAGE_TRACK;
    menu->lastPlayer = menu->localPlayerId = 0;
    menu->playerCount = sRing.count;
    menu->gamemode = mode == GP_MODE ? GAMEMODE_GP : mode == BATTLE_MODE ? GAMEMODE_BATTLE : GAMEMODE_VS;
    menu->raceSpeed = mode == BATTLE_MODE ? RACE_SPEED_UNSET : engine;
    menu->character = character;
    menu->cup = mode == BATTLE_MODE ? 0 : *course / 4;
    menu->track = mode == BATTLE_MODE ? *course : *course % 4;
    sNativeCourseMenu = menu;
    ring_unlockNativeMenu(menu);
    if (!menu->canSelectRetro) *retro = 0;
    menu->trackPage = *retro;
    menu->reenteringLinkMenu = 1;
    menu->suppressConnectionCheck = 1;
    sub_8002E08(menu, menu->cup);
    sub_8002E50(menu, menu->track);
    scene_setVBlankFunc(sub_8001DDC);
    vcount_reset();
    vcount_register(79, sub_800C680);
    irq_updateMask(IRQ_UPDATE_MODE_OR, IRQ_MASK_VCOUNT);
    oam_init();
    trns_init();
    main_setKeyRepeat(20, 5);
    if (fresh) sub_8006E08(menu, 1);
    accepted = spm_chooseCourse(menu, fresh ? 1 : 0);
    if (accepted)
    {
        u16 localCourse = (u16)(mode == BATTLE_MODE ? menu->track : menu->cup * 4 + menu->track);
        u16 localRetro = (u16)(menu->trackPage ? 1 : 0);
        u16 words[8];
        if (sRing.enabled && sRing.count &&
            ring_exchangeWord((u16)((localCourse & 0x1Fu) | (localRetro << 5)), words))
        {
            *course = (int)(words[0] & 0x1Fu);
            *retro = (int)((words[0] >> 5) & 1u);
        }
        else
        {
            *course = (int)localCourse;
            *retro = (int)localRetro;
        }
    }
    sNativeCourseMenu = 0;
    return accepted;
}

bool32 ring_main(void)
{
    int phase = sResume ? sResume : GAME;
    int mode = sResume ? sGame : VS_MODE, engine = sResume ? sEngine : 0;
    int cup = sResume ? sCourse / 4 : 0, course = sResume ? sCourse : 0;
    int retro = sResume ? sRetro : 0;
    u8 characters[8], ignoreStart = !sResume;
    int drawnPhase = -1;
    u16 previous = 0, keys, trigger;
    bool32 discoveryMusicStopped = FALSE;
    u32 i;
    extern u16 gKeyTriggerBuf[8], gKeyBuf[8];
    sNativeMenuContext = sNativeCourseMenu = sNativeCharacterMenu = 0;
    if (sResume && ring_active())
    {
        pltt_getBuffer(PLTT_BUFFER_BG)[0] = 0;
        ((vu16*)PLTT)[0] = 0;
        REG_DISPCNT = 0;
        scene_setVBlankFunc(0);
        DmaStop(0);
        vcount_reset();
        oam_init();
        trns_init();
        goto connected;
    }
    resetMenuDisplay();
    sSession = TRUE;
    for (i = 0; i < 8; i++) sRoundScores[i] = 0;
    /* Discovery polls without the normal frame loop. Continue servicing
     * MP2000 every VBlank so the last title sample cannot loop indefinitely. */
    m4aMPlayAllStop();
    sLastAudioFrame = gSceneState.field14 - 1;
    start(FALSE);
    poll();
    {
        u32 lastDrawFrame = gSceneState.field14;
        u32 lastRetryFrame = gSceneState.field14;
#ifdef MKSC_RING_SINGLEPAK_BOOT
        u32 lastMbProbeFrame = gSceneState.field14;
#endif
        u16 drawnSio = REG_SIOCNT;
        sShowDiag = 0;
        drawDiscoveryScreen(0, 0, 0, 0, drawnSio, sRing.owner, sRing.id);
        if (!ringSettings_activeSharedAudio())
            m4aSongNumStart(SONG_LINK);
        while (!sRing.consoleCount && !sRing.failed)
        {
            ring_serviceAudio();
            if (ringSettings_activeSharedAudio() && !discoveryMusicStopped && sRing.id != RING_INVALID && sRing.id != 0)
            {
                m4aMPlayStop(gMPlayTable[0].info);
                discoveryMusicStopped = TRUE;
            }
            keys = ~REG_KEYINPUT & 1023;
            trigger = keys & ~previous;
            previous = keys;
            if (trigger & B_BUTTON) goto cancelled;
            if ((trigger & SELECT_BUTTON) && !sRing.owner && !sRing.packets)
            {
                sShowDiag ^= 1;
                drawnSio = REG_SIOCNT;
                lastDrawFrame = gSceneState.field14;
                drawDiscoveryScreen(ring_diag.packets, ring_diag.ffWords, ring_diag.lastTx, ring_diag.lastRx,
                                    drawnSio, sRing.owner, sRing.id);
            }
            if ((trigger & START_BUTTON) && sRing.id == RING_INVALID && !sRing.monitor)
            {
                sRing.owner = TRUE;
                sRing.id = 0;
                sRing.startVideoFrame = gSceneState.field14;
                lastRetryFrame = gSceneState.field14;
                enqueue(packet(DISCOVER, 0, 0, 1));
            }
            if (sRing.owner && !sRing.queued && gSceneState.field14 - lastRetryFrame >= 4)
            {
                lastRetryFrame = gSceneState.field14;
                if (!sRing.count) enqueue(packet(DISCOVER, 0, 0, 1));
                else enqueue(packet(ANNOUNCE, 0, 0, ring_diag.consoleCount ? ring_diag.consoleCount : sRing.count));
            }
            poll();
#ifdef MKSC_RING_SINGLEPAK_BOOT
            /* Auto-detect cartless GBAs waiting in BIOS MultiBoot mode on a
             * conventional AGB-005 cable and wave-boot them into ringBootloader. */
            if (!sRing.owner && !ring_diag.goodWords && sRing.id == RING_INVALID && !sRing.monitor &&
                gSceneState.field14 - lastMbProbeFrame >= 45)
            {
                extern u32 ringSinglePak_probeAndBoot(void);
                u32 booted;
                REG_TM2CNT_H = 0;
                booted = ringSinglePak_probeAndBoot();
                lastMbProbeFrame = gSceneState.field14;
                start(FALSE);
                if (booted)
                {
                    drawnSio = REG_SIOCNT;
                    lastDrawFrame = gSceneState.field14;
                    drawDiscoveryScreen(0, 0, 0, 0, drawnSio, 0, sRing.id);
                }
            }
#endif
            /* Never run DMA_FILL redraws once serial packets are moving: DMA3
             * halts the CPU for ~19k cycles and can delay slave SIO re-arming. */
            if (!sRing.owner && !sRing.packets && !sMenuReady &&
                gSceneState.field14 - lastDrawFrame >= 10)
            {
                u16 curSio = REG_SIOCNT;
                if (curSio != drawnSio)
                {
                    drawnSio = curSio;
                    lastDrawFrame = gSceneState.field14;
                    drawDiscoveryScreen(0, 0, 0, 0, drawnSio, 0, sRing.id);
                }
            }
            if (gSceneState.field14 - sRing.startVideoFrame > 180 && sRing.owner)
            {
                sRing.timeouts++;
                ring_captureDiag(RING_FAIL_DISCOVERY_TIMEOUT, 0);
                sRing.failed = TRUE;
            }
            waitForLinkInterrupt();
        }
    }
    if (sRing.failed) goto lost;
    if (!ring_syncUnlocks()) goto lost;
connected:
    ring_diag.stage = RING_STAGE_MENU;
    if (sRing.monitor && !ringSettings_directorAudio()) m4aMPlayAllStop();
    if (ringSettings_activeSharedAudio() && sRing.id != 0) m4aMPlayStop(gMPlayTable[0].info);
    m4aSongNumStart(SONG_MENU);
    for (i = 0; i < 8; i++) characters[i] = sResume ? sCharacters[i] : i;
    sResume = 0;
    sRing.inGame = FALSE;
    while (1)
    {
        main_frameProc();
        if (!ring_active()) goto lost;
        trigger = gKeyTriggerBuf[0];
        if (drawnPhase == phase)
        {
            for (i = 0; i < sRing.count; i++) if (gKeyTriggerBuf[i]) break;
            if (i == sRing.count) continue;
        }
        drawnPhase = phase;
        /* Starting discovery must not also confirm the first game choice. */
        if (ignoreStart)
        {
            trigger &= ~START_BUTTON;
            if (!(gKeyBuf[0] & START_BUTTON)) ignoreStart = FALSE;
        }
        if (phase != CHARACTERS && (trigger & B_BUTTON))
        {
            if (phase == GAME) goto cancelled;
            if (phase == ENGINE)
            {
                phase = GAME;
            }
            else if (phase == COURSE) phase = CUP;
            else phase = CHARACTERS;
            /* Consume Back once. CUP -> CHARACTERS must not process the same
             * B edge a second time in the character handler below. */
            continue;
        }
        switch (phase)
        {
        case GAME:
            {
            int previousMode = mode;
            if (!ring_chooseNativeMode(&mode, &engine, TRUE))
            {
                if (!ring_active()) goto lost;
                goto cancelled;
            }
            if (!ring_active()) goto lost;
            if (mode != previousMode) course = cup = retro = 0;
            phase = CHARACTERS;
            drawnPhase = -1;
            }
            break;
        case ENGINE:
            {
            int previousMode = mode;
            if (ring_chooseNativeMode(&mode, &engine, FALSE))
            {
                if (!ring_active()) goto lost;
                if (mode != previousMode) course = cup = retro = 0;
                phase = CHARACTERS;
            }
            else
            {
                if (!ring_active()) goto lost;
                goto cancelled;
            }
            drawnPhase = -1;
            }
            break;
        case CHARACTERS:
            if (ring_chooseNativeCharacters(characters, mode, engine))
            {
                if (!ring_active()) goto lost;
                phase = mode == BATTLE_MODE ? ARENA : CUP;
            }
            else
            {
                if (!ring_active()) goto lost;
                phase = mode == BATTLE_MODE ? GAME : ENGINE;
            }
            drawnPhase = -1;
            break;
        case CUP:
        case COURSE:
        case ARENA:
            if (mode == BATTLE_MODE && (course < 0 || course > 3)) course = 0;
            if (ring_chooseNativeCourse(mode, engine, characters[ring_viewPlayerId()], &course, &retro))
            {
                if (!ring_active()) goto lost;
                if (mode == GP_MODE)
                {
                    course = course / 4 * 4;
                    sGPRace = sGPCupComplete = 0;
                    for (i = 0; i < 8; i++) sGPPoints[i] = 0;
                }
                goto launch;
            }
            if (!ring_active()) goto lost;
            phase = CHARACTERS;
            drawnPhase = -1;
            break;
        }
        sMenuReady = TRUE;
    }
launch:
    sNativeMenuContext = sNativeCourseMenu = sNativeCharacterMenu = 0;
    resetMenuDisplay();
    prepareRace(characters, mode, engine, course, retro);
    return TRUE;
lost:
    sNativeMenuContext = sNativeCourseMenu = sNativeCharacterMenu = 0;
    ring_stop();
    scene_setMainFunc(connectionError_main);
    return TRUE;
cancelled:
    sNativeMenuContext = sNativeCourseMenu = sNativeCharacterMenu = 0;
    sSession = FALSE;
    sResume = 0;
    ring_stop();
    scene_setMainFunc(title_main);
    return TRUE;
}
/* Run after native physics and ranking, before the stock ranking menu can
 * create its four-player rows. Elimination ties use software ID order. */
static void ring_finalizeBattlePlaces(const RaceState* state, u32 count)
{
    u32 i, rank;
    u8 used[8];
    if (count > 8u) count = 8u;
    for (i = 0; i < 8u; i++) { sPlaces[i] = 0xFF; used[i] = 0; }
    /* 1. Place all eliminated drivers at their recorded elimination rank. */
    for (i = 0; i < count; i++)
    {
        if (sBattlePlaces[i] < count && sPlaces[sBattlePlaces[i]] == 0xFF)
        {
            sPlaces[sBattlePlaces[i]] = (u8)i;
            used[i] = 1;
        }
    }
    /* 2. Rank surviving drivers (single winner, or 2+ surviving CPUs when all
     *    humans were eliminated) descending by remaining balloon count. */
    for (rank = 0; rank < count; rank++)
    {
        u32 best = 0xFF, bestBalloons = 0;
        if (sPlaces[rank] != 0xFF) continue;
        for (i = 0; i < count; i++)
        {
            u32 b;
            if (used[i]) continue;
            b = state->drivers[i]->field106_0x17d;
            if (best == 0xFF || b > bestBalloons)
            {
                best = i;
                bestBalloons = b;
            }
        }
        if (best != 0xFF)
        {
            sPlaces[rank] = (u8)best;
            used[best] = 1;
        }
    }
}

bool32 ring_checkRoundEnd(void)
{
    extern bool32 ringMirror_isDefinitiveMultiPak(void);
    RaceState* state = &gSceneState.raceState;
    u32 i, finished = 0, humanFinished = 0, alive = 0, aliveHumans = 0;
    bool32 mpDef;
    bool32 isBattle;
    bool32 isGp;
    bool32 roundOver;
    if (ringTimeTrial_tick(state)) return TRUE;
    mpDef = !sRing.enabled && ringMirror_isDefinitiveMultiPak() &&
            !(state->curRaceStateUnknown & RACE_CUR_RACE_STATE_UNKNOWN_GP_MODE);
    if ((!sRing.enabled || !sRing.inGame) && !mpDef) return FALSE;
    if (mpDef && gSceneState.field10 <= 2)
    {
        for (i = 0; i < 8; i++)
            sBattlePlaces[i] = 0xFF;
        sEliminated = 0;
        sRoundEndGrace = 0;
    }
    isBattle = sRing.enabled ? sBattle : ((state->curRaceStateUnknown & RACE_CUR_RACE_STATE_UNKNOWN_MG_MODE) != 0);
    isGp = sRing.enabled ? (sGame == GP_MODE) : FALSE;
    for (i = 0; i < state->driverCount; i++)
    {
        Driver* driver = state->drivers[i];
        if (isBattle)
        {
            if (driver->field106_0x17d)
            {
                alive++;
                if (i < state->humanCount) aliveHumans++;
            }
            else if (sBattlePlaces[i] == 0xFF)
                sBattlePlaces[i] = state->driverCount - 1 - sEliminated++;
        }
        /* Native GP uses five laps on Retro tracks, three on Super tracks.
         * Keep its initialized finish-lap byte instead of the Vs. constant. */
        else if (driver->field79_0xc6 >= ((u16)((isGp ? (state->field7E6 >> 8) : 0x83) << 8)))
        {
            finished++;
            if (i < state->humanCount) humanFinished++;
        }
    }
    if (isBattle)
        roundOver = (alive <= 1u) || (state->driverCount > state->humanCount && aliveHumans == 0u);
    else if (state->driverCount > state->humanCount)
        roundOver = (humanFinished >= state->humanCount) || (finished >= state->driverCount - 1u);
    else
        roundOver = (finished >= state->driverCount - 1u);
    if (roundOver)
    {
        if (++sRoundEndGrace < 75)
            return FALSE;
        state->finishState = 0;
        return TRUE;
    }
    sRoundEndGrace = 0;
    return FALSE;
}

/* Intercept native four-player post-race routing before it touches the stock
 * character/results arrays. Race physics and the native pause menu are retained. */
bool32 ring_finishRace(void)
{
    extern bool32 ringMirror_isDefinitiveMultiPak(void);
    extern int sub_800EDB0(int charId);
    RaceState* state = &gSceneState.raceState;
    u32 i, choice;
    if (!sRing.enabled)
    {
        bool32 isBattle;
        u32 count;
        static const u8 mpLinkPlacePoints[8] = {10,8,6,4,3,2,1,0};
        if (!ringMirror_isDefinitiveMultiPak()) return FALSE;
        if (state->curRaceStateUnknown & RACE_CUR_RACE_STATE_UNKNOWN_GP_MODE) return FALSE;
        choice = *((u8*)state + 0x7E8);
        if (choice != 0) return FALSE;
        isBattle = (state->curRaceStateUnknown & RACE_CUR_RACE_STATE_UNKNOWN_MG_MODE) != 0;
        count = state->driverCount > 8 ? 8 : state->driverCount;
        sBattle = isBattle;
        sGame = isBattle ? BATTLE_MODE : VS_MODE;
        sEngine = state->engineClass;
        sCourse = (int)(*(u32*)0x03000008);
        sRetro = isBattle ? sMultiPakBattleRetro : (state->headerTableIdx >= 24u && state->headerTableIdx < 44u ? 1 : 0);
        for (i = 0; i < count; i++)
            sCharacters[i] = (u8)sub_800EDB0(state->drivers[i]->character & 7);
        if (isBattle)
            ring_finalizeBattlePlaces(state, count);
        else
            for (i = 0; i < count; i++)
                sPlaces[i] = state->rankedDrivers[i]->driverPlayerIdx;
        for (i = 0; i < 8; i++)
            sRoundPrevScores[i] = sRoundScores[i];
        if (ringSettings_activeModernScoring())
        {
            for (i = 0; i < count; i++)
                if (sPlaces[i] < 8)
                {
                    u32 total = (u32)sRoundScores[sPlaces[i]] + mpLinkPlacePoints[i];
                    sRoundScores[sPlaces[i]] = (u16)(total > 9999u ? 9999u : total);
                }
        }
        else if (count > 0 && sPlaces[0] < 8)
        {
            if (sRoundScores[sPlaces[0]] < 9999u)
                sRoundScores[sPlaces[0]] += 1;
        }
        scene_setMainFunc(results_main);
        return TRUE;
    }
    if (!sSession || !sRing.inGame) return FALSE;
    choice = *((u8*)state + 0x7E8);
    sRing.inGame = FALSE;
    if (sRing.failed || !sRing.enabled || choice == 12)
    {
        ring_stop();
        scene_setMainFunc(connectionError_main);
    }
    else if (choice == 1)
        prepareRace(sCharacters, sGame, sEngine, sCourse, sRetro);
    else if (choice == 5)
    {
        sSession = FALSE;
        ring_stop();
        scene_setMainFunc(title_main);
    }
    else if (choice == 2 || choice == 3 || choice == 4)
    {
        sResume = choice == 4 ? GAME : choice == 3 ? CHARACTERS : sBattle ? ARENA : sGame == GP_MODE ? CUP : COURSE;
        scene_setMainFunc(ring_main);
    }
    else
    {
        if (sBattle)
            ring_finalizeBattlePlaces(state, state->driverCount);
        else
            for (i = 0; i < state->driverCount; i++)
                sPlaces[i] = state->rankedDrivers[i]->driverPlayerIdx;
        if (sGame == GP_MODE)
        {
            extern const u8 _080DB0A8[];
            /* Share the native GP awards, including the zero-point places. */
            for (i = 0; i < 8; i++) if (sPlaces[i] < 8) sGPPoints[sPlaces[i]] += _080DB0A8[i + 1];
            if (sGPRace == 3) sGPCupComplete = 1;
        }
        else
        {
            static const u8 linkPlacePoints[8] = {10,8,6,4,3,2,1,0};
            for (i = 0; i < 8; i++)
                sRoundPrevScores[i] = sRoundScores[i];
            if (ringSettings_activeModernScoring())
            {
                u32 count = state->driverCount > 8u ? 8u : state->driverCount;
                for (i = 0; i < count; i++)
                    if (sPlaces[i] < 8)
                    {
                        u32 total = (u32)sRoundScores[sPlaces[i]] + linkPlacePoints[i];
                        sRoundScores[sPlaces[i]] = (u16)(total > 9999u ? 9999u : total);
                    }
            }
            else if (state->driverCount > 0 && sPlaces[0] < 8)
            {
                if (sRoundScores[sPlaces[0]] < 9999u)
                    sRoundScores[sPlaces[0]] += 1;
            }
        }
        scene_setMainFunc(results_main);
    }
    return TRUE;
}

static void resetMenuDisplay(void)
{
    extern const u16 _08062774[];
    u16* palette = pltt_getBuffer(0);
    u32 i;
    ((vu16*)PLTT)[0] = 0;
    REG_DISPCNT = 0;
    sMenuReady = FALSE;
    scene_setVBlankFunc(0);
    DmaStop(0);
    vcount_reset();
    REG_DISPCNT = 0;
    palette[0] = 0;
    for (i = 0; i < 8; i++) palette[16 + i] = ring_playerColors[i];
    palette[8] = 0x7FA0;
    palette[9] = 0x4108;
    palette[10] = 0x7FFF;
    palette[11] = 0x03FF;
    for (i = 0; i < 16; i++) palette[32 + i] = _08062774[48 + i];
    pltt_setDirtyFlag(TRUE);
    pltt_copyBufferToHw();
    DMA_FILL(3, 0x0909, (void*)0x06000000, 240 * 160, 16);
    scene_setVBlankFunc(menuVblank);
    DmaStop(0);
    vcount_reset();
    irq_updateMask(IRQ_UPDATE_MODE_SET, IRQ_MASK_VBLANK | IRQ_MASK_CARTRIDGE | IRQ_MASK_IME | (sRing.enabled ? IRQ_MASK_SIO | IRQ_MASK_TIMER2 : 0));
    oam_802FE4C(FALSE);
    trns_init();
    REG_DISPCNT = 0x404;
    /* agbcc rereads volatile chained assignments; affine registers are write-only. */
    REG_BG2PA = 0x100;
    REG_BG2PD = 0x100;
    REG_BG2PB = 0;
    REG_BG2PC = 0;
    REG_BG2X_L = 0;
    REG_BG2X_H = 0;
    REG_BG2Y_L = 0;
    REG_BG2Y_H = 0;
    REG_BLDCNT = 0;
}

bool32 ring_hasDiag(void)
{
    return (ring_diag.captured || sSession) ? TRUE : FALSE;
}

void ring_showConnectionErrorDiag(void)
{
    if (!ring_diag.captured && sSession)
        ring_captureDiag(RING_FAIL_INTERNAL, sRing.rejectedWord);
    sShowDiag = 2;
    scene_setMainFunc(connectionError_main);
}

static bool32 connectionError_main(void)
{
    u16 previous = ~REG_KEYINPUT & 1023;
    resetMenuDisplay();
    sShowDiag = (sShowDiag == 2) ? 1 : 0;
    redraw_lost:
    screen("LINK CONNECTION LOST");
    if (sShowDiag)
    {
        char line[40];
        char* p;
        u32 nonZero = ring_diag.ffWords + ring_diag.goodWords + ring_diag.errors;
        u32 zeroWords = ring_diag.packets > nonZero ? ring_diag.packets - nonZero : 0;
        p = ring_appendStr(line, "ERR: ");
        p = ring_appendStr(p, ring_failName(ring_diag.failCode));
        text(12, 32, line, 0x03FF);
        p = ring_appendStr(line, "STG:");
        p = ring_appendStr(p, ring_stageName(ring_diag.stage));
        p = ring_appendStr(p, ring_diag.owner ? " HOST F:" : " PEER F:");
        p = ring_appendDec(p, ring_diag.elapsedFrames, 4);
        p = ring_appendStr(p, " SQ:");
        p = ring_appendHex(p, ring_diag.sequence, 1);
        text(12, 44, line, 0x7FFF);
        p = ring_appendStr(line, "ID:");
        if (ring_diag.id == RING_INVALID) p = ring_appendStr(p, "--");
        else p = ring_appendHex(p, ring_diag.id, 2);
        p = ring_appendStr(p, " CNT:");
        p = ring_appendDec(p, ring_diag.count, 2);
        *p++ = '/';
        p = ring_appendDec(p, ring_diag.consoleCount, 2);
        p = ring_appendStr(p, " RND:");
        p = ring_appendDec(p, ring_diag.rounds, 6);
        text(12, 56, line, 0x7FFF);
        p = ring_appendStr(line, "PKT:");
        p = ring_appendDec(p, ring_diag.packets, 6);
        p = ring_appendStr(p, " Z:");
        p = ring_appendDec(p, zeroWords, 6);
        p = ring_appendStr(p, " FF:");
        p = ring_appendDec(p, ring_diag.ffWords, 5);
        text(12, 68, line, 0x7FFF);
        p = ring_appendStr(line, "OK:");
        p = ring_appendDec(p, ring_diag.goodWords, 5);
        p = ring_appendStr(p, " ERR:");
        p = ring_appendDec(p, ring_diag.errors, 3);
        p = ring_appendStr(p, " TMO:");
        p = ring_appendDec(p, ring_diag.timeouts, 2);
        p = ring_appendStr(p, " FLG:");
        p = ring_appendHex(p, ring_diag.flags, 2);
        text(12, 80, line, 0x7FFF);
        p = ring_appendStr(line, "TX:");
        p = ring_appendHex(p, ring_diag.lastTx, 8);
        p = ring_appendStr(p, " RX:");
        p = ring_appendHex(p, ring_diag.lastRx, 8);
        text(12, 92, line, 0x7FFF);
        p = ring_appendStr(line, "BAD:");
        p = ring_appendHex(p, ring_diag.rejectedWord, 8);
        p = ring_appendStr(p, " CRC:");
        if (ring_diag.rejectedWord)
        {
            p = ring_appendHex(p, (ring_diag.rejectedWord >> 4) & 0x7Fu, 2);
            *p++ = '/';
            p = ring_appendHex(p, checksum(ring_diag.rejectedWord), 2);
        }
        else
        {
            p = ring_appendStr(p, "--/--");
        }
        text(12, 104, line, ring_diag.rejectedWord ? 0x03FF : 0x7FFF);
        p = ring_appendStr(line, "SIO:");
        p = ring_appendHex(p, ring_diag.siocnt, 4);
        p = ring_appendStr(p, " RCNT:");
        p = ring_appendHex(p, ring_diag.rcnt, 4);
        p = ring_appendStr(p, " SI:");
        *p++ = (ring_diag.siocnt & 4) ? '1' : '0';
        *p = 0;
        text(12, 116, line, 0x7FFF);
#ifndef MKSC_RING_BUILD_HASH
#define MKSC_RING_BUILD_HASH "UNKNOWN"
#endif
        p = ring_appendStr(line, "SEEN:");
        p = ring_appendHex(p, ring_diag.seen, 2);
        p = ring_appendStr(p, " RDY:");
        p = ring_appendHex(p, ring_diag.readySeen, 2);
        p = ring_appendStr(p, " REV:");
        {
            const char* h = MKSC_RING_BUILD_HASH;
            while (*h)
            {
                char c = *h++;
                if (c >= 'a' && c <= 'z') c = (char)(c - 'a' + 'A');
                *p++ = c;
            }
            *p = 0;
        }
        text(12, 128, line, 0x7FFF);
    }
    else
    {
        text(12, 64, "CHECK ALL LINK CABLES", 0x7FFF);
    }
    text(12, 144, "A OR B: RETURN TO MENU", 0x03FF);
    sMenuReady = TRUE;
    while (1)
    {
        u16 keys, trigger;
        main_frameProc();
        keys = ~REG_KEYINPUT & 1023;
        trigger = keys & ~previous;
        previous = keys;
        if (trigger & (A_BUTTON | B_BUTTON)) break;
        if (trigger & SELECT_BUTTON)
        {
            sShowDiag ^= 1;
            goto redraw_lost;
        }
    }
    sSession = FALSE;
    sResume = 0;
    scene_setMainFunc(title_main);
    return TRUE;
}

/* Keep the original world/driver update sequence behind the native rows.
 * HUD and finish-page coordinators are omitted: their four-controller
 * presentation storage is replaced by the original eight-racer row builder. */
static void ring_updateResultsBackground(void)
{
    RaceState* state = &gSceneState.raceState;
    extern void sub_804978C(RaceState*), sub_804AEFC(RaceState*);
    extern void sub_8049850(RaceState*), sub_804C0A8(RaceState*);
    extern void sub_8049B0C(RaceState*), sub_8049D78(RaceState*);
    extern void sub_8051014(void), sub_80484E0(void);
    extern int sub_8043840(void);
    gSceneState.field10++;
    sub_8043840();
    sub_804978C(state);
    sub_804AEFC(state);
    sub_8051014();
    sub_80484E0();
    sub_8049850(state);
    sub_804C0A8(state);
    sub_8049B0C(state);
    sub_8049D78(state);
}

static void ring_loadResultsHeading(void)
{
    u32 row, column;
    if (!sBattle) return;
    {
        extern const u32 gBattleCup[4];
        const TrackDef* course = gTrackDefTable[gBattleCup[sCourse]];
        u16* map = map_getBufferPtr(0);
        /* GP's cup and class widgets do not belong on a Battle result page.
         * Both arena sets share the native Battle Course 1..4 lettering. */
        for (row = 0; row < 3; row++)
            for (column = 0; column < 18; column++) map[row * 32 + column] = 0;
        LZ77UnCompVram((const u32*)course->trackNameText, (void*)0x06000400);
    }
}

static void ring_resultsFadeOut(void)
{
    u32 step;
    if (sRing.enabled && sRing.monitor)
        return;
    REG_BLDCNT = 0x00FF; /* fade all layers to black */
    for (step = 1; step <= 16; step++)
    {
        REG_BLDY = step;
        oam_update();
        main_frameProc();
        ring_updateResultsBackground();
        if (sRing.enabled ? !ring_active() : !sio2_isConnected())
            return;
    }
}

/* Recolor Ring Link results screen character names by player number (P1..P8)
 * and GP/VS/Battle CPUs in 2-tone grey, leaving BG pal 12 (cup banner),
 * BG pal 13 (portraits), BG pal 15 digit entries [1,2,9,10,11,12,14,15], and
 * stock digit tiles 0x100..0x129 100% untouched (preserving the full stock
 * top-to-bottom rainbow gradient on rank & score digits):
 *   BG pal 14: [1,2]=CPU Grey, [3,4]=P1 Red, [5,6]=P2 Green, [7,8]=P3 Yellow,
 *              [9,10]=local white digits, [11,12]=P4 Magenta, [13,15]=P8 Purple, [14]=outline
 *   BG pal 15: [3,4]=P5 Blue, [5,6]=P6 Orange, [7,8]=P7 Cyan (0 px in digits/track)
 * Local-row digits use a remapped copy at free VRAM tiles 0x180..0x189 / 0x1A0..0x1A9. */
static const u16 sResultsPlayerPal[8][2] = {
    /* light (top half), dark (bottom half) in BGR555 */
    { 0x3DFFu, 0x14BCu }, /* P1: Red     (0x001F) */
    { 0x3BF0u, 0x1304u }, /* P2: Green   (0x03E0) */
    { 0x3BFFu, 0x0ADFu }, /* P3: Yellow  (0x03FF) */
    { 0x7E1Fu, 0x68BAu }, /* P4: Magenta (0x7C1F) */
    { 0x7EAEu, 0x7545u }, /* P5: Blue    (0x7C00) */
    { 0x2ADFu, 0x05BFu }, /* P6: Orange  (0x021F) */
    { 0x7FF0u, 0x72E3u }, /* P7: Cyan    (0x7FE0) */
    { 0x7E19u, 0x68D2u }, /* P8: Purple  (0x5014) */
};

static u16 ring_resultsNamePalBits(u32 id)
{
    /* P5..P7 (id 4..6) in BG pal 15 [3..8]; P1..P4, P8 (id 7), and CPUs in BG pal 14. */
    return (id < sRing.count && id >= 4u && id <= 6u) ? 0xF000u : 0xE000u;
}

static void ring_resultsNameSlots(u32 id, u8* outLight, u8* outDark)
{
    if (id >= sRing.count)       { *outLight = 1u;  *outDark = 2u;  } /* CPU Grey (pal 14) */
    else if (id == 0u || id == 4u) { *outLight = 3u; *outDark = 4u; } /* P1 (14) / P5 (15) */
    else if (id == 1u || id == 5u) { *outLight = 5u; *outDark = 6u; } /* P2 (14) / P6 (15) */
    else if (id == 2u || id == 6u) { *outLight = 7u; *outDark = 8u; } /* P3 (14) / P7 (15) */
    else if (id == 3u)           { *outLight = 11u; *outDark = 12u; } /* P4 Magenta (pal 14) */
    else                         { *outLight = 13u; *outDark = 15u; } /* P8 Purple (pal 14) */
}

static void ring_remapLocalDigitCell(u16* cell)
{
    u16 v = *cell;
    u32 tid = v & 0x3FFu;
    if ((v & 0xF000u) == 0xE000u &&
        ((tid >= 0x100u && tid <= 0x109u) || (tid >= 0x120u && tid <= 0x129u)))
    {
        *cell = (u16)(v + 0x80u);
    }
}

static void ring_applyResultsPlayerRowPalettes(u32 rowCount)
{
    u16* map = map_getBufferPtr(0);
    u32 row, col;
    for (row = 0; row < rowCount; row++)
    {
        u32 id = sPlaces[row];
        u16 palBits = ring_resultsNamePalBits(id);
        u32 rTop = (3u + row * 2u) * 32u;
        u32 rBot = (4u + row * 2u) * 32u;
        for (col = 7u; col < 12u; col++)
        {
            map[rTop + col] = (u16)((map[rTop + col] & 0x0FFFu) | palBits);
            map[rBot + col] = (u16)((map[rBot + col] & 0x0FFFu) | palBits);
        }
        /* Redirect local-player (pal 14) rank & score digits to our remapped copy at +0x80
         * so pal 14 [1,2]/[11,12]/[13,15] never tint the local player's white digits. */
        ring_remapLocalDigitCell(&map[rTop + 1u]);
        ring_remapLocalDigitCell(&map[rBot + 1u]);
        for (col = 21u; col <= 24u; col++)
        {
            ring_remapLocalDigitCell(&map[rTop + col]);
            ring_remapLocalDigitCell(&map[rBot + col]);
        }
    }
}

static void ring_remapVramTile4bppCopy(u32 srcTileId, u32 dstTileId, const u8 lut[16])
{
    const vu16* src = (const vu16*)(0x06000000u + srcTileId * 32u);
    vu16* dst = (vu16*)(0x06000000u + dstTileId * 32u);
    u32 i;
    for (i = 0; i < 16u; i++)
    {
        u16 w = src[i];
        u16 out = (u16)(lut[w & 0xFu] |
                        ((u16)lut[(w >> 4) & 0xFu] << 4) |
                        ((u16)lut[(w >> 8) & 0xFu] << 8) |
                        ((u16)lut[(w >> 12) & 0xFu] << 12));
        dst[i] = out;
    }
}

static void ring_remapVramTile4bpp(u32 tileId, const u8 lut[16])
{
    ring_remapVramTile4bppCopy(tileId, tileId, lut);
}

static void ring_applyResultsPlayerColors(u32 rowCount, const NativeResultRow* rows)
{
    static const u8 sCharLightIdx[8] = { 1, 3, 9, 11, 5, 7, 13, 7 };
    u16* bgPal = pltt_getBuffer(PLTT_BUFFER_BG);
    u16* map = map_getBufferPtr(0);
    u8 localDigitLut[16];
    u32 i, row, col;

    /* 1. Install P1..P4, P8, CPU Grey in BG pal 14 and P5..P7 in BG pal 15 [3..8].
     *    BG pal 12 (cup), BG pal 13 (portraits), and BG pal 15 digit slots stay 100% stock. */
    bgPal[14u * 16u + 1u]  = 0x6318u; /* CPU light grey (RGB 192,192,192) */
    bgPal[14u * 16u + 2u]  = 0x4210u; /* CPU dark grey  (RGB 128,128,128) */
    bgPal[14u * 16u + 3u]  = sResultsPlayerPal[0][0]; /* P1 Red */
    bgPal[14u * 16u + 4u]  = sResultsPlayerPal[0][1];
    bgPal[14u * 16u + 5u]  = sResultsPlayerPal[1][0]; /* P2 Green */
    bgPal[14u * 16u + 6u]  = sResultsPlayerPal[1][1];
    bgPal[14u * 16u + 7u]  = sResultsPlayerPal[2][0]; /* P3 Yellow */
    bgPal[14u * 16u + 8u]  = sResultsPlayerPal[2][1];
    bgPal[14u * 16u + 11u] = sResultsPlayerPal[3][0]; /* P4 Magenta */
    bgPal[14u * 16u + 12u] = sResultsPlayerPal[3][1];
    bgPal[14u * 16u + 13u] = sResultsPlayerPal[7][0]; /* P8 Purple light */
    bgPal[14u * 16u + 14u] = bgPal[15u * 16u + 14u];  /* Match pal 15 crisp dark outline */
    bgPal[14u * 16u + 15u] = sResultsPlayerPal[7][1]; /* P8 Purple dark */

    bgPal[15u * 16u + 3u]  = sResultsPlayerPal[4][0]; /* P5 Blue */
    bgPal[15u * 16u + 4u]  = sResultsPlayerPal[4][1];
    bgPal[15u * 16u + 5u]  = sResultsPlayerPal[5][0]; /* P6 Orange */
    bgPal[15u * 16u + 6u]  = sResultsPlayerPal[5][1];
    bgPal[15u * 16u + 7u]  = sResultsPlayerPal[6][0]; /* P7 Cyan */
    bgPal[15u * 16u + 8u]  = sResultsPlayerPal[6][1];
    pltt_setDirtyFlag(TRUE);

    /* 2. Build a local-row digit copy at 0x180..0x189 / 0x1A0..0x1A9 using only
     *    pal 14 [9,10] (stock bright white) and [14] (stock outline). Original
     *    digit tiles 0x100..0x129 remain untouched for pal 15 rainbow gradient! */
    for (i = 0; i < 16u; i++)
        localDigitLut[i] = (u8)i;
    localDigitLut[1]  = 9;
    localDigitLut[2]  = 10;
    localDigitLut[11] = 9;
    localDigitLut[12] = 10;
    localDigitLut[15] = 14;
    for (i = 0; i < 10u; i++)
    {
        ring_remapVramTile4bppCopy(0x100u + i, 0x180u + i, localDigitLut);
        ring_remapVramTile4bppCopy(0x120u + i, 0x1A0u + i, localDigitLut);
    }

    /* 3. Re-index each row's 10 disjoint character-name tiles to its 2-tone slot. */
    for (row = 0; row < rowCount; row++)
    {
        u32 id = sPlaces[row];
        u32 ch = (u32)rows[row].menuCharacter & 7u;
        u8 lightSrc = sCharLightIdx[ch];
        u8 slotLight, slotDark;
        u8 lut[16];
        u32 rTop = (3u + row * 2u) * 32u;
        u32 rBot = (4u + row * 2u) * 32u;

        ring_resultsNameSlots(id, &slotLight, &slotDark);

        lut[0] = 0;
        for (i = 1u; i < 14u; i++)
            lut[i] = (i == lightSrc) ? slotLight : slotDark;
        lut[14] = 14;
        lut[15] = 14;

        for (col = 7u; col < 12u; col++)
        {
            u32 tTop = map[rTop + col] & 0x3FFu;
            u32 tBot = map[rBot + col] & 0x3FFu;
            if (tTop) ring_remapVramTile4bpp(tTop, lut);
            if (tBot) ring_remapVramTile4bpp(tBot, lut);
        }
    }
}

/* Render a 2-to-4 digit score (0..9999) right-aligned at cols 21..24 of a
 * standings row, preserving stock 2-digit "00".."99" layout for scores < 100
 * and avoiding tile overflow past '9' (0x109) when scores reach 100..9999. */
static void ring_drawStandingRowScore(u32 row, s32 points, u16* map)
{
    u32 rTop = (3u + row * 2u) * 32u;
    u32 rBot = (4u + row * 2u) * 32u;
    u16 palBits = (u16)(map[rTop + 24u] & 0xF000u);
    u32 v = (points < 0) ? 0u : ((u32)points > 9999u ? 9999u : (u32)points);
    u32 rem = v;
    u32 d0 = 0, d1 = 0, d2 = 0, d3;
    while (rem >= 1000u) { rem -= 1000u; d0++; }
    while (rem >= 100u)  { rem -= 100u;  d1++; }
    while (rem >= 10u)   { rem -= 10u;   d2++; }
    d3 = rem;

    if (v >= 1000u)
    {
        map[rTop + 21u] = (u16)((0x100u + d0) | palBits);
        map[rBot + 21u] = (u16)((0x120u + d0) | palBits);
    }
    else
    {
        map[rTop + 21u] = 0;
        map[rBot + 21u] = 0;
    }

    if (v >= 100u)
    {
        map[rTop + 22u] = (u16)((0x100u + d1) | palBits);
        map[rBot + 22u] = (u16)((0x120u + d1) | palBits);
    }
    else
    {
        map[rTop + 22u] = 0;
        map[rBot + 22u] = 0;
    }

    map[rTop + 23u] = (u16)((0x100u + d2) | palBits);
    map[rBot + 23u] = (u16)((0x120u + d2) | palBits);
    map[rTop + 24u] = (u16)((0x100u + d3) | palBits);
    map[rBot + 24u] = (u16)((0x120u + d3) | palBits);
}

static bool32 results_main(void)
{
    extern u16 gKeyTriggerBuf[8], gKeyBuf[8];
    extern void results_loadStandingsGraphics(void);
    extern void results_drawStandingRow(int row, NativeResultRow* result, int kind, u16* map);
    extern void sub_8002B68(RaceState*);
    extern void sub_8002BD4(RaceState*);
    extern void sio2_stop(void);
    extern bool32 spm_main(void);
    extern bool32 error_main(void);
    extern const u32 gBattleCup[4];
    extern u32 track_getRetroBattleTrack(int);
    NativeResultRow* rows = sub_800EDDC()->rows.results;
    u32 i, entryRound = sRing.rounds, frame = 0;
    u32 quitConfirmFrame = 0;
    bool32 musicStarted = FALSE;
    bool32 isRing = sRing.enabled;
    u32 rowCount = (sGame == GP_MODE)
        ? 8u
        : (gSceneState.raceState.driverCount > 8u ? 8u : gSceneState.raceState.driverCount);
    if (sGame == GP_MODE)
    {
        extern void results_buildStandings(void);
        NativeResultRow* standings = sub_800EDDC()->rows.results;
        u32 id;
        /* Populate native racer totals and use the original eight-racer
         * standings builder, including its own tie and human/CPU rules. */
        for (i = 0; i < 8; i++)
            gSceneState.raceState.drivers[i]->gpPos32s = sGPPoints[i];
        results_buildStandings();
        for (i = 0; i < 8; i++)
        {
            for (id = 0; id < 8 && sCharacters[id] != standings[i].menuCharacter; id++);
            sPlaces[i] = id;
        }
    }
    else for (i = 0; i < rowCount; i++)
    {
        u32 id = sPlaces[i];
        rows[i].place = i;
        rows[i].menuCharacter = sCharacters[id];
        rows[i].previousPoints = sRoundPrevScores[id];
        rows[i].awardedPoints = sRoundScores[id] - sRoundPrevScores[id];
    }
    /* Native post-race coasting uses the CPU controller for every kart.
     * Leave the already-captured human standings and scores untouched. */
    if (!sBattle)
        for (i = 0; i < gSceneState.raceState.driverCount; i++)
            gSceneState.raceState.drivers[i]->statusFlag =
                (gSceneState.raceState.drivers[i]->statusFlag & ~0x8000) | 0x2000;
    ring_diag.stage = RING_STAGE_RESULTS;
    if (isRing)
        sRing.inGame = TRUE;
    sMusicRacing = FALSE;
    m4aMPlayStop(gMPlayTable[1].info);
    m4aMPlayStop(gMPlayTable[3].info);
    /* The display follows the same standings and input barrier while
     * retaining its whole-course map instead of loading score-page art. */
    if (!(isRing && sRing.monitor))
    {
        u16* map = map_getBufferPtr(0);
        results_loadStandingsGraphics();
        ring_loadResultsHeading();
        for (i = 0; i < rowCount; i++)
        {
            results_drawStandingRow(i, &rows[i], 2, map);
            ring_drawStandingRowScore(i, rows[i].previousPoints, map);
        }
        if (isRing)
            ring_applyResultsPlayerRowPalettes(rowCount);
        map_setBufferDestination(0, (void*)0x06003800);
        map_setBufferDirty(1);
        REG_BG0CNT = 0x0700;
        /* Both offsets are write-only. A chained assignment makes agbcc read
         * VOFS back as open bus and scrolls/crops the result heading. */
        REG_BG0HOFS = 0;
        REG_BG0VOFS = 0;
        /* Alpha-blend BG0 smoothly over the coasting 3D race background. */
        REG_BLDCNT = 0x3E41;
        REG_BLDALPHA = 0x1000;
        REG_WININ = REG_WINOUT = 0x3F3F;
        REG_DISPCNT = (REG_DISPCNT & ~0x80) | 0x101;
    }
    while (1)
    {
        u32 elapsed;
        frame++;
        if (isRing && !sRing.monitor && frame == 2)
            ring_applyResultsPlayerColors(rowCount, rows);
        /* Smooth 16-frame BG0 alpha fade-in on entry. */
        if (!(isRing && sRing.monitor) && frame <= 16)
        {
            REG_BLDALPHA = (u16)(frame | ((16 - frame) << 8));
            if (frame == 16)
                REG_BLDCNT = 0;
        }
        /* Animate Vs/Battle score tally from previousPoints up to final total. */
        if (!(isRing && sRing.monitor) && sGame != GP_MODE && frame >= 24 && (frame & 3) == 0)
        {
            bool32 anyLeft = FALSE;
            u16* map = map_getBufferPtr(0);
            for (i = 0; i < rowCount; i++)
            {
                if (rows[i].awardedPoints > 0)
                {
                    rows[i].previousPoints++;
                    rows[i].awardedPoints--;
                    results_drawStandingRow(i, &rows[i], 2, map);
                    ring_drawStandingRowScore(i, rows[i].previousPoints, map);
                    anyLeft = TRUE;
                }
            }
            if (anyLeft)
            {
                if (isRing)
                    ring_applyResultsPlayerRowPalettes(rowCount);
                map_setBufferDirty(1);
            }
        }
        /* Let the finish jingle breathe before transitioning into the results theme. */
        if (!musicStarted && frame >= 45)
        {
            musicStarted = TRUE;
            m4aSongNumStartOrChange(sGame == GP_MODE ? SONG_014 : SONG_017);
        }
        oam_update();
        main_frameProc();
        ring_updateResultsBackground();
        if (isRing ? !ring_active() : !sio2_isConnected())
        {
            scene_setMainFunc(isRing ? connectionError_main : error_main);
            return TRUE;
        }
        if (quitConfirmFrame && frame - quitConfirmFrame > 120)
            quitConfirmFrame = 0;
        if (sGame != GP_MODE && frame >= 30 && (gKeyTriggerBuf[0] & SELECT_BUTTON))
        {
            gRingShuffleMode ^= 1;
            m4aSongNumStart(0x8E);
        }
        elapsed = isRing ? (sRing.rounds - entryRound) : frame;
        if (elapsed >= 120 &&
            ((gKeyTriggerBuf[0] & A_BUTTON) ||
             (ringSettings_activeAutoDrive() == RING_AUTO_DRIVE_ALL &&
              elapsed >= 180 &&
              !quitConfirmFrame && !(gKeyBuf[0] & B_BUTTON) &&
              ((sGame == GP_MODE && sGPRace < 3) || (sGame != GP_MODE && gRingShuffleMode)))))
        {
            ring_resultsFadeOut();
            if (isRing ? !ring_active() : !sio2_isConnected())
            {
                scene_setMainFunc(isRing ? connectionError_main : error_main);
                return TRUE;
            }
            if (isRing)
            {
                if (sGame == GP_MODE && sGPRace < 3)
                {
                    sGPRace++;
                    prepareRace(sCharacters, GP_MODE, sEngine, sCourse + 1, sRetro);
                    return TRUE;
                }
                if (sGame != GP_MODE && gRingShuffleMode)
                {
                    int nextCourse = sCourse, nextRetro = sRetro;
                    ring_pickNextShuffleCourse(&nextCourse, &nextRetro, frame);
                    prepareRace(sCharacters, sGame, sEngine, nextCourse, nextRetro);
                    return TRUE;
                }
                sRing.inGame = FALSE;
                sResume = sBattle ? ARENA : sGame == GP_MODE ? CUP : COURSE;
                scene_setMainFunc(ring_main);
                return TRUE;
            }
            if (gRingShuffleMode)
            {
                int nextCourse = sCourse, nextRetro = sRetro;
                RaceState* state = &gSceneState.raceState;
                ring_pickNextShuffleCourse(&nextCourse, &nextRetro, frame);
                sCourse = nextCourse;
                sRetro = nextRetro;
                if (sBattle)
                {
                    sMultiPakBattleRetro = (u8)nextRetro;
                    state->headerTableIdx = (u8)(nextRetro ? track_getRetroBattleTrack(nextCourse) : gBattleCup[nextCourse]);
                }
                else
                {
                    state->headerTableIdx = (u8)(nextRetro ? track_getRetroTrack(nextCourse) : track_getMKSCTrack(nextCourse));
                }
                *(u32*)0x03000008 = (u32)nextCourse;
                sub_8002B68(state);
                if (sBattle)
                    ringBattleAi_setupNativeBattle(state);
                else
                    ringBattleAi_setupNativeVs(state);
                state->curRaceStateUnknown &= 0x7FFF;
                scene_setMainFunc(race_main);
                return TRUE;
            }
            sub_8002BD4(&gSceneState.raceState);
            scene_setMainFunc(spm_main);
            return TRUE;
        }
        if (elapsed >= 120 && (gKeyTriggerBuf[0] & B_BUTTON))
        {
            /* Require a second B press within 2s so a stray tap cannot end the session. */
            if (!quitConfirmFrame)
            {
                quitConfirmFrame = frame;
                m4aSongNumStart(0x8E);
                continue;
            }
            ring_resultsFadeOut();
            sSession = FALSE;
            if (isRing)
                ring_stop();
            else
                sio2_stop();
            scene_setMainFunc(title_main);
            return TRUE;
        }
    }
}

#endif
