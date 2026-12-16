#ifndef MKSC_RING_SETTINGS_H
#define MKSC_RING_SETTINGS_H

#include "gba/types.h"

/* Stored inside the 548-byte unused checksummed region of the main 0xBF4 save
 * record (0x02032B80), right after RingMirrorSave (0x8B0..0x8CB).
 * Automatically inherits MKSC's 16-bit checksum, wear-leveling, and universal
 * Flash64 / SRAM32 / SRAM64 / Batteryless NOR persistence. */
#define RING_SETTINGS_SAVE_OFFSET 0x8D0
#define RING_SETTINGS_MAGIC       0x54534B4Du /* "MKST" */
#define RING_SETTINGS_VERSION     1

/* Local persisted setting flags (u16). */
#define RING_OPT_UNLOCK_ALL       (1u << 0) /* Non-destructive: never mutates save progress */
#define RING_OPT_SHARED_AUDIO     (1u << 1) /* Host-authoritative in multiplayer */
#define RING_OPT_RESTORED_AUDIO   (1u << 2) /* Per-user: Stock (0) vs Restored (1) */
#define RING_OPT_STEREO_PANNING   (1u << 3) /* Per-user: Mono (0) vs Stereo Panning (1) */
#define RING_OPT_JP_SUNSET        (1u << 4) /* Per-user: US (0) vs Japanese Sunset Wilds (1) */
#define RING_OPT_JP_BC2           (1u << 5) /* Host-authoritative: US (0) vs JP BC2 (1) */
#define RING_OPT_TT_LAP_DELTAS    (1u << 6) /* Per-user: Time Trial lap split deltas */
#define RING_OPT_DIRECTOR_AUDIO   (1u << 7) /* Per-user: unmute Console 9+ broadcast audio */

/* Battle CPU fill modes (host-authoritative in multiplayer). */
#define RING_BATTLE_CPU_OFF       0u
#define RING_BATTLE_CPU_4P        1u
#define RING_BATTLE_CPU_8P        2u

/* Sprite LOD modes (per-user; AUTO checks mGBA OpenGL render scale register). */
#define RING_SPRITE_LOD_AUTO      0u
#define RING_SPRITE_LOD_FULL      1u
#define RING_SPRITE_LOD_STOCK     2u

typedef struct
{
    u32 magic;
    u8 version;
    u8 battleCpuFill;
    u16 flags;
    u8 spriteLod;
    u8 reserved[7];
} RingSettings; /* 16 bytes: 0x8D0..0x8DF */

/* Initialization & persistence */
void ringSettings_ensureInit(void);
void ringSettings_save(void);

/* Local persisted getters / setters (used by Options UI & single player) */
u16 ringSettings_getFlags(void);
void ringSettings_setFlag(u16 bit, bool32 enabled);
bool32 ringSettings_getFlag(u16 bit);
u8 ringSettings_getBattleCpuFill(void);
void ringSettings_setBattleCpuFill(u8 mode);
u8 ringSettings_getSpriteLod(void);
void ringSettings_setSpriteLod(u8 mode);
void ringSettings_refreshSpriteLod(void);

/* Effective runtime getters (respect host-authoritative overrides in MP) */
bool32 ringSettings_unlockAll(void);
bool32 ringSettings_activeSharedAudio(void);
bool32 ringSettings_restoredAudio(void);
bool32 ringSettings_stereoPanning(void);
bool32 ringSettings_jpSunset(void);
bool32 ringSettings_activeJpBc2(void);
bool32 ringSettings_ttLapDeltas(void);
bool32 ringSettings_directorAudio(void);
u8 ringSettings_activeBattleCpuFill(void);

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
