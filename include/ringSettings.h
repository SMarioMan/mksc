#ifndef MKSC_RING_SETTINGS_H
#define MKSC_RING_SETTINGS_H

#include "gba/types.h"

/* Stored inside the 548-byte unused checksummed region of the main 0xBF4 save
 * record (0x02032B80), right after RingMirrorSave (0x8B0..0x8CB).
 * Automatically inherits MKSC's 16-bit checksum, wear-leveling, and universal
 * Flash64 / SRAM32 / SRAM64 / Batteryless NOR persistence.
 * Stock MKSC save regions (0x000..0x8AF) are never altered. */
#define RING_SETTINGS_SAVE_OFFSET 0x8D0
#define RING_SETTINGS_MAGIC       0x54534B4Du /* "MKST" */
#define RING_SETTINGS_VERSION     2

/* Local persisted setting flags (u16). */
#define RING_OPT_UNLOCK_ALL       (1u << 0)  /* Non-destructive: never mutates save progress */
#define RING_OPT_SHARED_AUDIO     (1u << 1)  /* Host-authoritative in multiplayer */
#define RING_OPT_RESTORED_AUDIO   (1u << 2)  /* Per-user: Original (0) vs Enhanced (1) */
#define RING_OPT_STEREO_PANNING   (1u << 3)  /* Per-user: Mono (0) vs Stereo (1) */
#define RING_OPT_JP_SUNSET        (1u << 4)  /* Per-user: US (0) vs JP Sunset Wilds (1) */
#define RING_OPT_JP_BC2           (1u << 5)  /* Host-authoritative: US (0) vs JP BC2 (1) */
#define RING_OPT_TT_LAP_DELTAS    (1u << 6)  /* Per-user: Time Trial lap split deltas */
#define RING_OPT_DIRECTOR_AUDIO   (1u << 7)  /* Per-user: unmute Console 9+ broadcast audio */
#define RING_OPT_RING_BOOT        (1u << 8)  /* Per-user: boot directly into Ring Link */
#define RING_OPT_BALLOON_COLORS   (1u << 9)  /* Per-user: colored (1) vs original red (0) balloons */
#define RING_OPT_PLAYER_MARKERS   (1u << 10) /* Per-user: overhead P1-P8 tags over karts */
#define RING_OPT_MINIMAP_COLORS   (1u << 11) /* Per-user: colored (1) vs original (0) minimap dots */
#define RING_OPT_MODERN_SCORING   (1u << 12) /* Host-authoritative: Modern (1) vs Original 1-pt (0) */
#define RING_OPT_TT_QUICK_RESET   (1u << 13) /* Per-user: L+R+SELECT instant Time Trial restart */
#define RING_OPT_MUSIC_OFF        (1u << 14) /* Per-user: mute BGM, retain SFX & voices */

/* Music playback modes (per-user; stored via RING_OPT_RESTORED_AUDIO + RING_OPT_MUSIC_OFF). */
#define RING_MUSIC_ORIGINAL       0u
#define RING_MUSIC_ENHANCED       1u
#define RING_MUSIC_OFF            2u

/* VS & Battle CPU fill modes (host-authoritative in multiplayer: 0=NONE, 1..7=FILL TO 2..8). */
#define RING_BATTLE_CPU_OFF       0u
#define RING_BATTLE_CPU_2P        1u
#define RING_BATTLE_CPU_3P        2u
#define RING_BATTLE_CPU_4P        3u
#define RING_BATTLE_CPU_5P        4u
#define RING_BATTLE_CPU_6P        5u
#define RING_BATTLE_CPU_7P        6u
#define RING_BATTLE_CPU_8P        7u

/* Sprite LOD modes (per-user; AUTO checks mGBA OpenGL render scale register). */
#define RING_SPRITE_LOD_AUTO      0u
#define RING_SPRITE_LOD_FULL      1u
#define RING_SPRITE_LOD_STOCK     2u

/* Display color correction profile choices (per-user). */
#define RING_COLOR_OPT_AUTO       0u
#define RING_COLOR_OPT_GBA        1u
#define RING_COLOR_OPT_DS         2u
#define RING_COLOR_OPT_GBP        3u

/* Auto-Drive endurance test modes (host-authoritative in multiplayer). */
#define RING_AUTO_DRIVE_OFF       0u
#define RING_AUTO_DRIVE_ALL       1u
#define RING_AUTO_DRIVE_PEERS     2u

typedef struct
{
    u32 magic;
    u8 version;
    u8 battleCpuFill;
    u16 flags;
    u8 spriteLod;
    u8 colorProfile;
    u8 autoDrive;
    u8 rumbleMode;
    u8 voiceMode;
    u8 reserved[3];
} RingSettings; /* 16 bytes: 0x8D0..0x8DF */

/* Fast EWRAM mirrors read by hot render/audio paths. */
extern u8 gRingStereoEnabled;
extern u8 gRingForceFullResSprites;
extern u8 gRingSubpixelEnabled;
extern u8 gRingBalloonColors;
extern u8 gRingPlayerMarkers;
extern u8 gRingMinimapColors;

/* Initialization & persistence */
void ringSettings_ensureInit(void);
void ringSettings_save(void);

/* Local persisted getters / setters (used by Options UI & single player) */
u16 ringSettings_getFlags(void);
void ringSettings_setFlag(u16 bit, bool32 enabled);
bool32 ringSettings_getFlag(u16 bit);
u8 ringSettings_getBattleCpuFill(void);
void ringSettings_setBattleCpuFill(u8 mode);
u8 ringSettings_getAutoDrive(void);
void ringSettings_setAutoDrive(u8 mode);
u8 ringSettings_getSpriteLod(void);
void ringSettings_setSpriteLod(u8 mode);
void ringSettings_refreshSpriteLod(void);
u8 ringSettings_getColorProfile(void);
void ringSettings_setColorProfile(u8 mode);
void ringSettings_applyColorProfile(void);
/* Enhanced N64 voice modes (per-user; Sound Test follows chosen option). */
#define RING_VOICE_ORIGINAL       0u
#define RING_VOICE_N64_US         1u
#define RING_VOICE_N64_JP         2u

u8 ringSettings_getRumbleMode(void);
void ringSettings_setRumbleMode(u8 mode);
u8 ringSettings_getVoiceMode(void);
void ringSettings_setVoiceMode(u8 mode);
u8 ringSettings_getMusicMode(void);
void ringSettings_setMusicMode(u8 mode);

/* Effective runtime getters (respect host-authoritative overrides in MP) */
bool32 ringSettings_unlockAll(void);
bool32 ringSettings_activeSharedAudio(void);
bool32 ringSettings_restoredAudio(void);
bool32 ringSettings_musicOff(void);
bool32 ringSettings_stereoPanning(void);
bool32 ringSettings_jpSunset(void);
bool32 ringSettings_activeJpBc2(void);
bool32 ringSettings_ttLapDeltas(void);
bool32 ringSettings_ttQuickReset(void);
bool32 ringSettings_directorAudio(void);
bool32 ringSettings_ringBoot(void);
bool32 ringSettings_balloonColors(void);
bool32 ringSettings_playerMarkers(void);
bool32 ringSettings_minimapColors(void);
bool32 ringSettings_activeModernScoring(void);
u8 ringSettings_activeBattleCpuFill(void);
u8 ringSettings_activeAutoDrive(void);

/* Multiplayer host-authoritative session sync (never writes to client Flash) */
u16 ringSettings_packHostWord(void);
void ringSettings_applyHostWord(u16 hostBits);
void ringSettings_clearHostOverrides(void);
bool32 ringSettings_hasHostOverrides(void);

/* Runtime asset & audio routing */
void ringSettings_applyAudioMode(void);
const void* ringSettings_remapToneBank(const void* tone);
u32 ringSettings_getCourseOffset(u32 courseId);
const void* ringSettings_getSunsetCover(void);

#endif /* MKSC_RING_SETTINGS_H */
