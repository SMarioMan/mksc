#include "common.h"
#ifdef MKSC_RING
#include "gba/gba.h"
#include "gba/m4a_internal.h"
#include "save.h"
#include "ringColor.h"
#include "ringSettings.h"
#include "ringCourseOffsets.inc"

extern const u8 courseData_bin[];
extern const u8 _08091718[];
extern const u8 ring_sunsetJapaneseCover[];
extern int sub_805C9A4(void);
extern void m4aSoundMode(u32 mode);
extern void stopAllSongs(void);

#ifdef MKSC_RING_MUSIC_RESTORE
typedef struct
{
    const void* stock;
    const void* restored;
} RestoredBankPair;

extern const RestoredBankPair gRestoredBankRemap[];
extern const u32 gRestoredBankRemapCount;
#endif

/* Build-time default overrides (every option defaults to Definitive Edition
 * values and may be overridden at build time via MKSC_RING_DEFAULT_* macros). */
#ifndef MKSC_RING_DEFAULT_UNLOCK_ALL
#ifdef MKSC_UNLOCK_ALL
#define MKSC_RING_DEFAULT_UNLOCK_ALL 1
#else
#define MKSC_RING_DEFAULT_UNLOCK_ALL 0
#endif
#endif

#ifndef MKSC_RING_DEFAULT_SHARED_AUDIO
#ifdef MKSC_RING_MUSIC_SHARED
#define MKSC_RING_DEFAULT_SHARED_AUDIO 1
#else
#define MKSC_RING_DEFAULT_SHARED_AUDIO 0
#endif
#endif

#ifndef MKSC_RING_DEFAULT_RESTORED_AUDIO
#ifdef MKSC_RING_MUSIC_RESTORE
#define MKSC_RING_DEFAULT_RESTORED_AUDIO 1
#else
#define MKSC_RING_DEFAULT_RESTORED_AUDIO 0
#endif
#endif

#ifndef MKSC_RING_DEFAULT_MUSIC_OFF
#define MKSC_RING_DEFAULT_MUSIC_OFF 0
#endif

#ifndef MKSC_RING_DEFAULT_STEREO
#define MKSC_RING_DEFAULT_STEREO 1
#endif

#ifndef MKSC_RING_DEFAULT_JP_SUNSET
#ifdef MKSC_RING_JAPANESE_SUNSET
#define MKSC_RING_DEFAULT_JP_SUNSET 1
#else
#define MKSC_RING_DEFAULT_JP_SUNSET 1
#endif
#endif

#ifndef MKSC_RING_DEFAULT_JP_BC2
#ifdef MKSC_RING_JP_BC2
#define MKSC_RING_DEFAULT_JP_BC2 1
#else
#define MKSC_RING_DEFAULT_JP_BC2 0
#endif
#endif

#ifndef MKSC_RING_DEFAULT_TT_SPLITS
#define MKSC_RING_DEFAULT_TT_SPLITS 1
#endif

#ifndef MKSC_RING_DEFAULT_DIRECTOR_AUDIO
#define MKSC_RING_DEFAULT_DIRECTOR_AUDIO 0
#endif

#ifndef MKSC_RING_DEFAULT_RING_BOOT
#ifdef MKSC_RING_BOOT
#define MKSC_RING_DEFAULT_RING_BOOT MKSC_RING_BOOT
#else
#define MKSC_RING_DEFAULT_RING_BOOT 0
#endif
#endif

#ifndef MKSC_RING_DEFAULT_BALLOON_COLORS
#define MKSC_RING_DEFAULT_BALLOON_COLORS 1
#endif

#ifndef MKSC_RING_DEFAULT_PLAYER_MARKERS
#define MKSC_RING_DEFAULT_PLAYER_MARKERS 1
#endif

#ifndef MKSC_RING_DEFAULT_MINIMAP_COLORS
#define MKSC_RING_DEFAULT_MINIMAP_COLORS 1
#endif

#ifndef MKSC_RING_DEFAULT_MODERN_SCORING
#define MKSC_RING_DEFAULT_MODERN_SCORING 1
#endif

#ifndef MKSC_RING_DEFAULT_TT_QUICK_RESET
#define MKSC_RING_DEFAULT_TT_QUICK_RESET 1
#endif

#ifndef MKSC_RING_DEFAULT_BATTLE_CPU_FILL
#define MKSC_RING_DEFAULT_BATTLE_CPU_FILL RING_BATTLE_CPU_OFF
#endif

#ifndef MKSC_RING_DEFAULT_SPRITE_LOD
#define MKSC_RING_DEFAULT_SPRITE_LOD RING_SPRITE_LOD_AUTO
#endif

#ifndef MKSC_RING_DEFAULT_COLOR_PROFILE
#define MKSC_RING_DEFAULT_COLOR_PROFILE RING_COLOR_OPT_AUTO
#endif

#ifndef MKSC_RING_DEFAULT_AUTO_DRIVE
#define MKSC_RING_DEFAULT_AUTO_DRIVE RING_AUTO_DRIVE_OFF
#endif

/* Active multiplayer host-authoritative overrides (RAM only; never saved). */
static u8 sHostActive;
static u8 sHostSharedAudio;
static u8 sHostJpBc2;
static u8 sHostBattleCpuFill;
static u8 sHostModernScoring;
static u8 sHostAutoDrive;
static RingSettings* sCachedSettings;
u8 gRingStereoEnabled;
u8 gRingForceFullResSprites;
u8 gRingSubpixelEnabled;
u8 gRingBalloonColors;
u8 gRingPlayerMarkers;
u8 gRingMinimapColors;

static inline RingSettings* settingsPtr(void)
{
    if (!sCachedSettings)
        sCachedSettings = (RingSettings*)((u8*)save_getSavePointer() + RING_SETTINGS_SAVE_OFFSET);
    return sCachedSettings;
}

static void syncRuntimeMirrors(u16 flags)
{
    gRingStereoEnabled = (u8)((flags & RING_OPT_STEREO_PANNING) != 0);
    gRingBalloonColors = (u8)((flags & RING_OPT_BALLOON_COLORS) != 0);
    gRingPlayerMarkers = (u8)((flags & RING_OPT_PLAYER_MARKERS) != 0);
    gRingMinimapColors = (u8)((flags & RING_OPT_MINIMAP_COLORS) != 0);
}

static u16 defaultFlags(void)
{
    u16 flags = 0;
#if MKSC_RING_DEFAULT_UNLOCK_ALL
    flags |= RING_OPT_UNLOCK_ALL;
#endif
#if MKSC_RING_DEFAULT_SHARED_AUDIO
    flags |= RING_OPT_SHARED_AUDIO;
#endif
#if MKSC_RING_DEFAULT_RESTORED_AUDIO && defined(MKSC_RING_MUSIC_RESTORE)
    flags |= RING_OPT_RESTORED_AUDIO;
#endif
#if MKSC_RING_DEFAULT_STEREO
    flags |= RING_OPT_STEREO_PANNING;
#endif
#if MKSC_RING_DEFAULT_JP_SUNSET
    flags |= RING_OPT_JP_SUNSET;
#endif
#if MKSC_RING_DEFAULT_JP_BC2 && defined(MKSC_RING_JP_BC2)
    flags |= RING_OPT_JP_BC2;
#endif
#if MKSC_RING_DEFAULT_TT_SPLITS
    flags |= RING_OPT_TT_LAP_DELTAS;
#endif
#if MKSC_RING_DEFAULT_DIRECTOR_AUDIO
    flags |= RING_OPT_DIRECTOR_AUDIO;
#endif
#if MKSC_RING_DEFAULT_RING_BOOT
    flags |= RING_OPT_RING_BOOT;
#endif
#if MKSC_RING_DEFAULT_BALLOON_COLORS
    flags |= RING_OPT_BALLOON_COLORS;
#endif
#if MKSC_RING_DEFAULT_PLAYER_MARKERS
    flags |= RING_OPT_PLAYER_MARKERS;
#endif
#if MKSC_RING_DEFAULT_MINIMAP_COLORS
    flags |= RING_OPT_MINIMAP_COLORS;
#endif
#if MKSC_RING_DEFAULT_MODERN_SCORING
    flags |= RING_OPT_MODERN_SCORING;
#endif
#if MKSC_RING_DEFAULT_TT_QUICK_RESET
    flags |= RING_OPT_TT_QUICK_RESET;
#endif
#if MKSC_RING_DEFAULT_MUSIC_OFF
    flags |= RING_OPT_MUSIC_OFF;
#endif
    return flags;
}

void ringSettings_ensureInit(void)
{
    RingSettings* s = settingsPtr();
    int i;
    if (s->magic == RING_SETTINGS_MAGIC && s->version == RING_SETTINGS_VERSION)
    {
        syncRuntimeMirrors(s->flags);
        return;
    }
    s->magic = RING_SETTINGS_MAGIC;
    s->version = RING_SETTINGS_VERSION;
    s->battleCpuFill = (u8)MKSC_RING_DEFAULT_BATTLE_CPU_FILL;
    s->flags = defaultFlags();
    s->spriteLod = (u8)MKSC_RING_DEFAULT_SPRITE_LOD;
    s->colorProfile = (u8)MKSC_RING_DEFAULT_COLOR_PROFILE;
    s->autoDrive = (u8)MKSC_RING_DEFAULT_AUTO_DRIVE;
    s->rumbleMode = 0; /* RING_RUMBLE_AUTO */
#ifdef MKSC_RING_N64_VOICES
    s->voiceMode = RING_VOICE_N64_US;
#else
    s->voiceMode = RING_VOICE_ORIGINAL;
#endif
    for (i = 0; i < 3; i++)
        s->reserved[i] = 0;
    syncRuntimeMirrors(s->flags);
}

void ringSettings_save(void)
{
    ringSettings_ensureInit();
    save_markMainDirty();
    sub_805C9A4();
}

u16 ringSettings_getFlags(void)
{
    RingSettings* s = settingsPtr();
    if (s->magic != RING_SETTINGS_MAGIC || s->version != RING_SETTINGS_VERSION)
        ringSettings_ensureInit();
    return s->flags;
}

bool32 ringSettings_getFlag(u16 bit)
{
    return (ringSettings_getFlags() & bit) != 0;
}

void ringSettings_setFlag(u16 bit, bool32 enabled)
{
    RingSettings* s = settingsPtr();
    ringSettings_ensureInit();
    if (enabled)
        s->flags |= bit;
    else
        s->flags &= (u16)~bit;
    syncRuntimeMirrors(s->flags);
}

u8 ringSettings_getBattleCpuFill(void)
{
    ringSettings_ensureInit();
    return settingsPtr()->battleCpuFill;
}

void ringSettings_setBattleCpuFill(u8 mode)
{
    ringSettings_ensureInit();
    if (mode > RING_BATTLE_CPU_8P)
        mode = RING_BATTLE_CPU_OFF;
    settingsPtr()->battleCpuFill = mode;
}

u8 ringSettings_getAutoDrive(void)
{
    u8 mode;
    ringSettings_ensureInit();
    mode = settingsPtr()->autoDrive;
    return mode <= RING_AUTO_DRIVE_PEERS ? mode : RING_AUTO_DRIVE_OFF;
}

void ringSettings_setAutoDrive(u8 mode)
{
    ringSettings_ensureInit();
    if (mode > RING_AUTO_DRIVE_PEERS)
        mode = RING_AUTO_DRIVE_OFF;
    settingsPtr()->autoDrive = mode;
}

u8 ringSettings_getSpriteLod(void)
{
    u8 mode;
    ringSettings_ensureInit();
    mode = settingsPtr()->spriteLod;
    return mode <= RING_SPRITE_LOD_STOCK ? mode : RING_SPRITE_LOD_AUTO;
}

void ringSettings_setSpriteLod(u8 mode)
{
    ringSettings_ensureInit();
    if (mode > RING_SPRITE_LOD_STOCK)
        mode = RING_SPRITE_LOD_AUTO;
    settingsPtr()->spriteLod = mode;
    ringSettings_refreshSpriteLod();
}

void ringSettings_refreshSpriteLod(void)
{
    /* Read custom mGBA OpenGL render scale register (0x04FFF782).
     * Returns 0x5C00 | scale when running in our mGBA build; real GBA
     * hardware and stock emulators return open bus. */
    u16 reg = *(vu16*)0x04FFF782;
    u8 hiRes = ((reg & 0xFF00u) == 0x5C00u && (reg & 0x00FFu) > 1u) ? 1 : 0;
    u8 mode = ringSettings_getSpriteLod();
    gRingSubpixelEnabled = (mode == RING_SPRITE_LOD_STOCK) ? 0 : hiRes;
    if (mode == RING_SPRITE_LOD_FULL)
        gRingForceFullResSprites = 1;
    else if (mode == RING_SPRITE_LOD_STOCK)
        gRingForceFullResSprites = 0;
    else
        gRingForceFullResSprites = hiRes;
}

u8 ringSettings_getColorProfile(void)
{
    u8 mode;
    ringSettings_ensureInit();
    mode = settingsPtr()->colorProfile;
    return mode <= RING_COLOR_OPT_GBP ? mode : RING_COLOR_OPT_AUTO;
}

void ringSettings_setColorProfile(u8 mode)
{
    ringSettings_ensureInit();
    if (mode > RING_COLOR_OPT_GBP)
        mode = RING_COLOR_OPT_AUTO;
    settingsPtr()->colorProfile = mode;
    ring_setColorProfile(mode);
}

void ringSettings_applyColorProfile(void)
{
    ring_setColorProfile(ringSettings_getColorProfile());
}

u8 ringSettings_getRumbleMode(void)
{
    u8 mode;
    ringSettings_ensureInit();
    mode = settingsPtr()->rumbleMode;
    return mode <= 3u ? mode : 0u;
}

void ringSettings_setRumbleMode(u8 mode)
{
    ringSettings_ensureInit();
    if (mode > 3u)
        mode = 0u;
    settingsPtr()->rumbleMode = mode;
}

u8 ringSettings_getVoiceMode(void)
{
#ifdef MKSC_RING_N64_VOICES
    u8 mode;
    ringSettings_ensureInit();
    mode = settingsPtr()->voiceMode;
    return mode <= RING_VOICE_N64_JP ? mode : RING_VOICE_N64_US;
#else
    return RING_VOICE_ORIGINAL;
#endif
}

void ringSettings_setVoiceMode(u8 mode)
{
    ringSettings_ensureInit();
    if (mode > RING_VOICE_N64_JP)
        mode = RING_VOICE_ORIGINAL;
    settingsPtr()->voiceMode = mode;
}

u8 ringSettings_getMusicMode(void)
{
    if (ringSettings_getFlag(RING_OPT_MUSIC_OFF))
        return RING_MUSIC_OFF;
#ifdef MKSC_RING_MUSIC_RESTORE
    if (ringSettings_getFlag(RING_OPT_RESTORED_AUDIO))
        return RING_MUSIC_ENHANCED;
#endif
    return RING_MUSIC_ORIGINAL;
}

void ringSettings_setMusicMode(u8 mode)
{
    if (mode == RING_MUSIC_OFF)
    {
        ringSettings_setFlag(RING_OPT_MUSIC_OFF, TRUE);
#ifdef MKSC_RING_MUSIC_RESTORE
        /* Retain high-rate mixer for crisp SFX and N64 voices when BGM is off. */
        ringSettings_setFlag(RING_OPT_RESTORED_AUDIO, TRUE);
#endif
    }
    else if (mode == RING_MUSIC_ENHANCED)
    {
        ringSettings_setFlag(RING_OPT_MUSIC_OFF, FALSE);
#ifdef MKSC_RING_MUSIC_RESTORE
        ringSettings_setFlag(RING_OPT_RESTORED_AUDIO, TRUE);
#else
        ringSettings_setFlag(RING_OPT_RESTORED_AUDIO, FALSE);
#endif
    }
    else
    {
        ringSettings_setFlag(RING_OPT_MUSIC_OFF, FALSE);
        ringSettings_setFlag(RING_OPT_RESTORED_AUDIO, FALSE);
    }
}

/* Effective runtime getters */

bool32 ringSettings_unlockAll(void)
{
    return ringSettings_getFlag(RING_OPT_UNLOCK_ALL);
}

bool32 ringSettings_activeSharedAudio(void)
{
    if (sHostActive)
        return sHostSharedAudio != 0;
    return ringSettings_getFlag(RING_OPT_SHARED_AUDIO);
}

bool32 ringSettings_restoredAudio(void)
{
#ifdef MKSC_RING_MUSIC_RESTORE
    return ringSettings_getFlag(RING_OPT_RESTORED_AUDIO);
#else
    return FALSE;
#endif
}

bool32 ringSettings_musicOff(void)
{
    return ringSettings_getFlag(RING_OPT_MUSIC_OFF);
}

bool32 ringSettings_stereoPanning(void)
{
    return ringSettings_getFlag(RING_OPT_STEREO_PANNING);
}

bool32 ringSettings_jpSunset(void)
{
    return ringSettings_getFlag(RING_OPT_JP_SUNSET);
}

bool32 ringSettings_activeJpBc2(void)
{
#ifdef MKSC_RING_JP_BC2
    extern bool32 ringMirror_hasMultiPakStockPeer(void);
    if (ringMirror_hasMultiPakStockPeer())
        return FALSE;
    if (sHostActive)
        return sHostJpBc2 != 0;
    return ringSettings_getFlag(RING_OPT_JP_BC2);
#else
    return 0;
#endif
}

bool32 ringSettings_ttLapDeltas(void)
{
    return ringSettings_getFlag(RING_OPT_TT_LAP_DELTAS);
}

bool32 ringSettings_ttQuickReset(void)
{
    return ringSettings_getFlag(RING_OPT_TT_QUICK_RESET);
}

bool32 ringSettings_directorAudio(void)
{
    return ringSettings_getFlag(RING_OPT_DIRECTOR_AUDIO);
}

bool32 ringSettings_ringBoot(void)
{
    return ringSettings_getFlag(RING_OPT_RING_BOOT);
}

bool32 ringSettings_balloonColors(void)
{
    return ringSettings_getFlag(RING_OPT_BALLOON_COLORS);
}

bool32 ringSettings_playerMarkers(void)
{
    return ringSettings_getFlag(RING_OPT_PLAYER_MARKERS);
}

bool32 ringSettings_minimapColors(void)
{
    return ringSettings_getFlag(RING_OPT_MINIMAP_COLORS);
}

bool32 ringSettings_activeModernScoring(void)
{
    if (sHostActive)
        return sHostModernScoring != 0;
    return ringSettings_getFlag(RING_OPT_MODERN_SCORING);
}

u8 ringSettings_activeBattleCpuFill(void)
{
    extern bool32 ringMirror_hasMultiPakStockPeer(void);
    if (ringMirror_hasMultiPakStockPeer())
        return RING_BATTLE_CPU_OFF;
    if (sHostActive)
        return sHostBattleCpuFill;
    return ringSettings_getBattleCpuFill();
}

u8 ringSettings_activeAutoDrive(void)
{
    if (sHostActive)
        return sHostAutoDrive;
    return ringSettings_getAutoDrive();
}

/* Host-authoritative multiplayer sync (8 bits packed into ring_syncUnlocks) */

u16 ringSettings_packHostWord(void)
{
    u16 bits = 0;
    u8 fill;
    ringSettings_ensureInit();
    fill = ringSettings_getBattleCpuFill();
    if (ringSettings_getFlag(RING_OPT_SHARED_AUDIO))
        bits |= 1u << 0;
#ifdef MKSC_RING_JP_BC2
    if (ringSettings_getFlag(RING_OPT_JP_BC2))
        bits |= 1u << 1;
#endif
    bits |= (u16)((fill & 3u) << 2);
    if (ringSettings_getFlag(RING_OPT_MODERN_SCORING))
        bits |= 1u << 4;
    bits |= (u16)((ringSettings_getAutoDrive() & 3u) << 5);
    bits |= (u16)(((fill >> 2) & 1u) << 7);
    return bits;
}

void ringSettings_applyHostWord(u16 hostBits)
{
    u8 fill = (u8)(((hostBits >> 2) & 3u) | (((hostBits >> 7) & 1u) << 2));
    u8 autoDrive = (u8)((hostBits >> 5) & 3u);
    if (fill > RING_BATTLE_CPU_8P)
        fill = RING_BATTLE_CPU_OFF;
    if (autoDrive > RING_AUTO_DRIVE_PEERS)
        autoDrive = RING_AUTO_DRIVE_OFF;
    sHostSharedAudio = (u8)(hostBits & 1u);
    sHostJpBc2 = (u8)((hostBits >> 1) & 1u);
    sHostBattleCpuFill = fill;
    sHostModernScoring = (u8)((hostBits >> 4) & 1u);
    sHostAutoDrive = autoDrive;
    sHostActive = 1;
}

void ringSettings_clearHostOverrides(void)
{
    sHostActive = 0;
}

bool32 ringSettings_hasHostOverrides(void)
{
    return sHostActive != 0;
}

/* Audio mode switching (Stock 10.5 kHz vs Restored 21.0 kHz, always fast ARM mixer) */

void ringSettings_applyAudioMode(void)
{
    extern void ring_installAudioMixer(void);
    ring_installAudioMixer();
    if (ringSettings_restoredAudio())
    {
#if defined(MKSC_RING_MUSIC_RESTORE) && MKSC_RING_AUDIO_FREQ == 13379
        m4aSoundMode(SOUND_MODE_DA_BIT_8 | SOUND_MODE_FREQ_13379 |
                     (12 << SOUND_MODE_MASVOL_SHIFT) |
                     (6 << SOUND_MODE_MAXCHN_SHIFT));
#elif defined(MKSC_RING_MUSIC_RESTORE) && MKSC_RING_AUDIO_FREQ == 15768
        m4aSoundMode(SOUND_MODE_DA_BIT_8 | SOUND_MODE_FREQ_15768 |
                     (12 << SOUND_MODE_MASVOL_SHIFT) |
                     (6 << SOUND_MODE_MAXCHN_SHIFT));
#elif defined(MKSC_RING_MUSIC_RESTORE) && MKSC_RING_AUDIO_FREQ == 18157
        m4aSoundMode(SOUND_MODE_DA_BIT_9 | SOUND_MODE_FREQ_18157 |
                     (12 << SOUND_MODE_MASVOL_SHIFT) |
                     (6 << SOUND_MODE_MAXCHN_SHIFT));
#else
        m4aSoundMode(SOUND_MODE_DA_BIT_9 | SOUND_MODE_FREQ_21024 |
                     (12 << SOUND_MODE_MASVOL_SHIFT) |
                     (6 << SOUND_MODE_MAXCHN_SHIFT));
#endif
    }
    else
    {
        m4aSoundMode(SOUND_MODE_DA_BIT_8 | SOUND_MODE_FREQ_10512 |
                     (12 << SOUND_MODE_MASVOL_SHIFT) |
                     (6 << SOUND_MODE_MAXCHN_SHIFT));
    }
}

const void* ringSettings_remapToneBank(const void* tone)
{
#ifdef MKSC_RING_N64_VOICES
    if (tone)
    {
        extern const u8 bank_013[];
        extern const u8 ring_n64VoiceBank0_US[];
        extern const u8 ring_n64VoiceBank0_JP[];
        u8 vmode = ringSettings_getVoiceMode();
        if (tone == (const void*)bank_013 && vmode != RING_VOICE_ORIGINAL)
            return vmode == RING_VOICE_N64_JP ? (const void*)ring_n64VoiceBank0_JP : (const void*)ring_n64VoiceBank0_US;
    }
#endif
#ifdef MKSC_RING_MUSIC_RESTORE
    {
        u32 i;
        if (!tone || !ringSettings_restoredAudio())
            return tone;
        for (i = 0; i < gRestoredBankRemapCount; i++)
        {
            if (gRestoredBankRemap[i].stock == tone)
                return gRestoredBankRemap[i].restored;
        }
    }
#endif
    return tone;
}

/* Runtime course & preview art routing */

u32 ringSettings_getCourseOffset(u32 courseId)
{
    if (courseId == 26 && ringSettings_jpSunset())
        return RING_JP_SUNSET_COURSE_OFFSET;
#ifdef MKSC_RING_JP_BC2
    if (courseId == 45 && ringSettings_activeJpBc2())
        return RING_JP_BC2_COURSE_OFFSET;
#endif
    return ((const u32*)courseData_bin)[courseId];
}

const void* ringSettings_getSunsetCover(void)
{
    return ringSettings_jpSunset() ? (const void*)ring_sunsetJapaneseCover : (const void*)_08091718;
}
#endif
