#include "common.h"
#ifdef MKSC_RING
#include "gba/gba.h"
#include "gba/m4a_internal.h"
#include "save.h"
#include "ringSettings.h"
#include "ringCourseOffsets.inc"

extern const u8 courseData_bin[];
extern const u8 _08091718[];
extern const u8 ring_sunsetJapaneseCover[];
extern void sub_805DA68(void);
extern int sub_805C9A4(void);
extern int sub_805EB04(u32 recordId, const void* src);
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

/* Active multiplayer host-authoritative overrides (RAM only; never saved). */
static u8 sHostActive;
static u8 sHostSharedAudio;
static u8 sHostJpBc2;
static u8 sHostBattleCpuFill;
static RingSettings* sCachedSettings;
u8 gRingStereoEnabled;
u8 gRingForceFullResSprites;
u8 gRingSubpixelEnabled;

static inline RingSettings* settingsPtr(void)
{
    if (!sCachedSettings)
        sCachedSettings = (RingSettings*)((u8*)save_getSavePointer_805D9B0() + RING_SETTINGS_SAVE_OFFSET);
    return sCachedSettings;
}

static u16 defaultFlags(void)
{
    u16 flags = RING_OPT_STEREO_PANNING | RING_OPT_TT_LAP_DELTAS;
#ifdef MKSC_UNLOCK_ALL
    flags |= RING_OPT_UNLOCK_ALL;
#endif
#ifdef MKSC_RING_MUSIC_SHARED
    flags |= RING_OPT_SHARED_AUDIO;
#endif
#ifdef MKSC_RING_MUSIC_RESTORE
    flags |= RING_OPT_RESTORED_AUDIO;
#endif
#ifdef MKSC_RING_JAPANESE_SUNSET
    flags |= RING_OPT_JP_SUNSET;
#endif
    return flags;
}

void ringSettings_ensureInit(void)
{
    RingSettings* s = settingsPtr();
    int i;
    if (s->magic == RING_SETTINGS_MAGIC && s->version == RING_SETTINGS_VERSION)
    {
        gRingStereoEnabled = (u8)((s->flags & RING_OPT_STEREO_PANNING) != 0);
        return;
    }
    s->magic = RING_SETTINGS_MAGIC;
    s->version = RING_SETTINGS_VERSION;
    s->battleCpuFill = RING_BATTLE_CPU_OFF;
    s->flags = defaultFlags();
    s->spriteLod = RING_SPRITE_LOD_AUTO;
    for (i = 0; i < 7; i++)
        s->reserved[i] = 0;
    gRingStereoEnabled = (u8)((s->flags & RING_OPT_STEREO_PANNING) != 0);
}

void ringSettings_save(void)
{
    ringSettings_ensureInit();
    sub_805DA68();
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
    if (bit == RING_OPT_STEREO_PANNING)
        gRingStereoEnabled = enabled ? 1 : 0;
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

bool32 ringSettings_directorAudio(void)
{
    return ringSettings_getFlag(RING_OPT_DIRECTOR_AUDIO);
}

u8 ringSettings_activeBattleCpuFill(void)
{
    if (sHostActive)
        return sHostBattleCpuFill;
    return ringSettings_getBattleCpuFill();
}

/* Host-authoritative multiplayer sync (4 bits packed into ring_syncUnlocks) */

u16 ringSettings_packHostWord(void)
{
    u16 bits = 0;
    ringSettings_ensureInit();
    if (ringSettings_getFlag(RING_OPT_SHARED_AUDIO))
        bits |= 1u << 0;
#ifdef MKSC_RING_JP_BC2
    if (ringSettings_getFlag(RING_OPT_JP_BC2))
        bits |= 1u << 1;
#endif
    bits |= (u16)((ringSettings_getBattleCpuFill() & 3u) << 2);
    return bits;
}

void ringSettings_applyHostWord(u16 hostBits)
{
    u8 fill = (u8)((hostBits >> 2) & 3u);
    if (fill > RING_BATTLE_CPU_8P)
        fill = RING_BATTLE_CPU_OFF;
    sHostSharedAudio = (u8)(hostBits & 1u);
    sHostJpBc2 = (u8)((hostBits >> 1) & 1u);
    sHostBattleCpuFill = fill;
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
#ifdef MKSC_RING_MUSIC_RESTORE
    u32 i;
    if (!tone || !ringSettings_restoredAudio())
        return tone;
    for (i = 0; i < gRestoredBankRemapCount; i++)
    {
        if (gRestoredBankRemap[i].stock == tone)
            return gRestoredBankRemap[i].restored;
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
