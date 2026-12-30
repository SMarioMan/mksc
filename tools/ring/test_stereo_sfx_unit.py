#!/usr/bin/env python3
"""Verify full-range stereo panning (Option A), pending-pan handoff guards
(Option B), and per-frame dynamic tracking (Option C) on real ARM7TDMI code."""
import argparse
import json
import subprocess
from pathlib import Path


def main():
    p = argparse.ArgumentParser(description=__doc__)
    for k in ('runner', 'bios', 'results'):
        p.add_argument('--' + k, required=True, type=Path)
    a = p.parse_args()
    root = Path(__file__).resolve().parents[2]
    a.results.mkdir(parents=True, exist_ok=True)

    (a.results / 'main.c').write_text(r'''
#include "common.h"
#include "gba/m4a_internal.h"
#include "scene.h"

SceneState gSceneState;
void race_main(void) {}
void other_scene(void) {}

typedef struct { s32 x, y; } Position;
u16 sound_getDistanceVolume(void*, const Position*);
void ring_updateStereoPan(void);
void m4aMPlayVolumeControl(struct MusicPlayerInfo*, u16, u16);

extern s8 gRingPendingPan;
extern u8 gRingHasPendingPan;
extern const void* gRingPendingState;
extern const void* gRingPendingPos;
extern u32 gRingStereoPanEvents;

/* Stubs for real production objects (keep in .bss; poc link.ld does not copy .data) */
static int sStereoOn;
static int sMirrorOn;
static int sRingActive;
static int sSharedAudio;
int ringSettings_stereoPanning(void) { return sStereoOn; }
int ringMirror_isRaceActive(void) { return sMirrorOn; }
bool32 ring_active(void) { return sRingActive; }
bool32 ringSettings_activeSharedAudio(void) { return sSharedAudio; }
bool32 ring_sharedAudioEnabled(void) { return sRingActive && sSharedAudio; }

static struct MusicPlayerInfo sPlayers[3];
static struct MusicPlayerTrack sTracks[3][2];
static struct SongHeader sFakeSongA;
static struct SongHeader sFakeSongB;

const struct MusicPlayer gMPlayTable[3] = {
    { &sPlayers[0], sTracks[0], 2, 0 },
    { &sPlayers[1], sTracks[1], 2, 0 },
    { &sPlayers[2], sTracks[2], 2, 0 },
};

/* Minimal sin lookup table matching gSinTable (Q15, 1024 entries: 0=0, 256=32767, 512=0, 768=-32768) */
int gSinTable[1024];

/* Scene state with listener at offset 0x824: yaw at 0x838, pos at 0x83C/0x840 */
static u8 sScene[0x860];
static Position sRemotePos;

static void setListener(s16 yaw, s32 xPx, s32 yPx)
{
    *(s16*)(sScene + 0x838) = yaw;
    *(s32*)(sScene + 0x83C) = xPx * 65536;
    *(s32*)(sScene + 0x840) = yPx * 65536;
}

static void resetPlayers(void)
{
    int i, t;
    gSceneState.sceneMainFunc = (void*)race_main;
    for (i = 0; i < 3; i++)
    {
        sPlayers[i].ident = ID_NUMBER;
        sPlayers[i].status = MUSICPLAYER_STATUS_TRACK;
        sPlayers[i].trackCount = 2;
        sPlayers[i].tracks = sTracks[i];
        sPlayers[i].songHeader = &sFakeSongA;
        for (t = 0; t < 2; t++)
        {
            sTracks[i][t].flags = MPT_FLG_EXIST;
            sTracks[i][t].panX = 0;
            sTracks[i][t].volX = 0;
        }
    }
    gRingHasPendingPan = 0;
    gRingPendingPan = 0;
    gRingPendingState = 0;
    gRingPendingPos = 0;
    gRingStereoPanEvents = 0;
}

#define FAIL(code, a, b) do { \
    result[0] = 0xbad00000u | (u32)(code); \
    result[1] = (u32)(a); \
    result[2] = (u32)(b); \
    for (;;) {} \
} while (0)

int main(void)
{
    volatile u32* result = (volatile u32*)0x02000000;
    u32 passed = 0;
    u16 vol;
    int i;
    /* Populate cardinal sin entries for yaw 0, 0x4000, 0x8000, -0x4000 */
    for (i = 0; i < 1024; i++) gSinTable[i] = 0;
    gSinTable[0] = 0;
    gSinTable[256] = 32767;
    gSinTable[512] = 0;
    gSinTable[768] = -32767;

    /* 1. Full hard pan curve [-128, 127] at yaw=0 (right = +X) on positional SFX player MPlay[2] */
    sStereoOn = 1; sMirrorOn = 0;
    resetPlayers();
    setListener(0, 0, 0);
    {
        static const s16 xs[] = { -200, -128, -64, -32, 0, 32, 64, 127, 200 };
        static const s8 exp[] = { -128, -128, -64, -32, 0, 32, 64, 127, 127 };
        for (i = 0; i < 9; i++)
        {
            sRemotePos.x = (s32)xs[i] * 65536;
            sRemotePos.y = 0;
            vol = sound_getDistanceVolume(sScene, &sRemotePos);
            if (vol == 0) FAIL(1, xs[i], vol);
            if (!gRingHasPendingPan) FAIL(2, xs[i], 0);
            /* Note: (x * 32767) >> 15 rounds toward -inf by 1 for positive x (e.g. 127 -> 126). */
            if (gRingPendingPan < exp[i] - 1 || gRingPendingPan > exp[i] + 1)
                FAIL(3, (u32)(s32)gRingPendingPan, (u32)(s32)exp[i]);
            m4aMPlayVolumeControl(&sPlayers[2], 1, 256);
            if (sTracks[2][0].panX != gRingPendingPan)
                FAIL(4, (u32)(s32)sTracks[2][0].panX, (u32)(s32)gRingPendingPan);
            if (gRingHasPendingPan) FAIL(5, i, gRingHasPendingPan);
            passed++;
        }
    }

    /* 2. Camera rotation: yaw = 0x4000 (right = +Y) */
    setListener(0x4000, 0, 0);
    sRemotePos.x = 0; sRemotePos.y = 100 * 65536;
    sound_getDistanceVolume(sScene, &sRemotePos);
    if (gRingPendingPan < 98 || gRingPendingPan > 101)
        FAIL(10, (u32)(s32)gRingPendingPan, 100);
    passed++;

    /* 3. Mirror Mode flips sign accurately */
    sMirrorOn = 1;
    sound_getDistanceVolume(sScene, &sRemotePos);
    if (gRingPendingPan > -98 || gRingPendingPan < -101)
        FAIL(11, (u32)(s32)gRingPendingPan, (u32)-100);
    sMirrorOn = 0;
    passed++;

    /* 4. Option C: Dynamic tracking follows moving source & sets VOLCHG only on change */
    resetPlayers();
    setListener(0, 0, 0);
    sRemotePos.x = -100 * 65536; sRemotePos.y = 0;
    sound_getDistanceVolume(sScene, &sRemotePos);
    m4aMPlayVolumeControl(&sPlayers[2], 1, 256);
    if (sTracks[2][0].panX > -98 || sTracks[2][0].panX < -101)
        FAIL(20, (u32)(s32)sTracks[2][0].panX, (u32)-100);
    sTracks[2][0].flags &= ~MPT_FLG_VOLCHG;
    /* No movement -> no VOLCHG */
    ring_updateStereoPan();
    if (sTracks[2][0].flags & MPT_FLG_VOLCHG) FAIL(21, sTracks[2][0].flags, 0);
    /* Move across to right side -> updates panX and sets VOLCHG */
    sRemotePos.x = 120 * 65536;
    ring_updateStereoPan();
    if (sTracks[2][0].panX < 118 || sTracks[2][0].panX > 121)
        FAIL(22, (u32)(s32)sTracks[2][0].panX, 120);
    if (!(sTracks[2][0].flags & MPT_FLG_VOLCHG)) FAIL(23, sTracks[2][0].flags, 0);
    passed++;

    /* 5. Song change on player slot invalidates dynamic tracking */
    sPlayers[2].songHeader = &sFakeSongB;
    sTracks[2][0].panX = 11;
    sTracks[2][0].flags &= ~MPT_FLG_VOLCHG;
    sRemotePos.x = -120 * 65536;
    ring_updateStereoPan();
    if (sTracks[2][0].panX != 11) FAIL(24, (u32)(s32)sTracks[2][0].panX, 11);
    passed++;

    /* 6. Option B: ring_updateStereoPan clears stale unconsumed pending pan, and
       non-positional volume control on SFX resets stale panX back to 0 */
    resetPlayers();
    sRemotePos.x = 100 * 65536; sRemotePos.y = 0;
    sound_getDistanceVolume(sScene, &sRemotePos);
    if (!gRingHasPendingPan) FAIL(30, 0, 1);
    ring_updateStereoPan();
    if (gRingHasPendingPan) FAIL(31, gRingHasPendingPan, 0);
    sTracks[2][0].panX = 42;
    m4aMPlayVolumeControl(&sPlayers[2], 1, 200);
    if (sTracks[2][0].panX != 0) FAIL(32, (u32)(s32)sTracks[2][0].panX, 0);
    passed++;

    /* 7. Stereo OFF (authentic mono): forces panX=0, resets tracked pan to 0, events==0 */
    resetPlayers();
    sStereoOn = 1;
    sRemotePos.x = 100 * 65536; sRemotePos.y = 0;
    sound_getDistanceVolume(sScene, &sRemotePos);
    m4aMPlayVolumeControl(&sPlayers[2], 1, 256);
    if (gRingStereoPanEvents != 1) FAIL(40, gRingStereoPanEvents, 1);
    sStereoOn = 0;
    ring_updateStereoPan();
    if (sTracks[2][0].panX != 0) FAIL(41, (u32)(s32)sTracks[2][0].panX, 0);
    gRingStereoPanEvents = 0;
    sound_getDistanceVolume(sScene, &sRemotePos);
    if (gRingPendingPan != 0) FAIL(42, (u32)(s32)gRingPendingPan, 0);
    m4aMPlayVolumeControl(&sPlayers[2], 1, 256);
    if (sTracks[2][0].panX != 0 || gRingStereoPanEvents != 0)
        FAIL(43, (u32)(s32)sTracks[2][0].panX, gRingStereoPanEvents);
    passed++;

    /* 8. Distance cutoff (> 0x3FFFF) clears pending pan and returns 0 */
    sStereoOn = 1;
    sRemotePos.x = 600 * 65536; sRemotePos.y = 0;
    vol = sound_getDistanceVolume(sScene, &sRemotePos);
    if (vol != 0 || gRingHasPendingPan != 0) FAIL(50, vol, gRingHasPendingPan);
    passed++;

    /* 9. Stack pointer (> 0x03007000) is NOT registered for dynamic tracking */
    {
        Position stackPos;
        resetPlayers();
        stackPos.x = 80 * 65536; stackPos.y = 0;
        sound_getDistanceVolume(sScene, &stackPos);
        if (gRingPendingPos != 0) FAIL(60, (u32)gRingPendingPos, 0);
        m4aMPlayVolumeControl(&sPlayers[2], 1, 256);
        stackPos.x = -80 * 65536;
        ring_updateStereoPan();
        if (sTracks[2][0].panX < 78 || sTracks[2][0].panX > 81)
            FAIL(61, (u32)(s32)sTracks[2][0].panX, 80);
    }
    passed++;

    /* 10. Shared Audio active in Ring Link disables positional SFX panning */
    resetPlayers();
    sStereoOn = 1; sRingActive = 1; sSharedAudio = 0;
    sRemotePos.x = 100 * 65536; sRemotePos.y = 0;
    sound_getDistanceVolume(sScene, &sRemotePos);
    m4aMPlayVolumeControl(&sPlayers[2], 1, 256);
    if (gRingStereoPanEvents != 1) FAIL(70, gRingStereoPanEvents, 1);
    sSharedAudio = 1;
    ring_updateStereoPan();
    if (sTracks[2][0].panX != 0) FAIL(71, (u32)(s32)sTracks[2][0].panX, 0);
    gRingStereoPanEvents = 0;
    sound_getDistanceVolume(sScene, &sRemotePos);
    if (gRingPendingPan != 0) FAIL(72, (u32)(s32)gRingPendingPan, 0);
    m4aMPlayVolumeControl(&sPlayers[2], 1, 256);
    if (sTracks[2][0].panX != 0 || gRingStereoPanEvents != 0)
        FAIL(73, (u32)(s32)sTracks[2][0].panX, gRingStereoPanEvents);
    sRingActive = 0; sSharedAudio = 0;
    passed++;

    /* 11. Cross-scene exit (leaving race_main) immediately resets panX=0 and clears sPanTracks */
    resetPlayers();
    sStereoOn = 1;
    sRemotePos.x = 100 * 65536; sRemotePos.y = 0;
    sound_getDistanceVolume(sScene, &sRemotePos);
    m4aMPlayVolumeControl(&sPlayers[2], 1, 256);
    if (sTracks[2][0].panX <= 0) FAIL(80, (u32)(s32)sTracks[2][0].panX, 1);
    gSceneState.sceneMainFunc = (void*)other_scene;
    ring_updateStereoPan();
    if (sTracks[2][0].panX != 0) FAIL(81, (u32)(s32)sTracks[2][0].panX, 0);
    passed++;

    /* 12. Non-panned volume update on an active tracked player resets panX=0 and clears pan track */
    resetPlayers();
    sStereoOn = 1;
    sRemotePos.x = 100 * 65536; sRemotePos.y = 0;
    sound_getDistanceVolume(sScene, &sRemotePos);
    m4aMPlayVolumeControl(&sPlayers[2], 1, 256);
    m4aMPlayVolumeControl(&sPlayers[2], 1, 200); /* no pending pan -> panX=0 and clearPanTrackForPlayer */
    if (sTracks[2][0].panX != 0) FAIL(82, (u32)(s32)sTracks[2][0].panX, 0);
    sRemotePos.x = -100 * 65536;
    ring_updateStereoPan();
    if (sTracks[2][0].panX != 0) FAIL(83, (u32)(s32)sTracks[2][0].panX, 0);
    passed++;

    /* 13. Regression: leaked pending pan (e.g. skipped vol<=24 caller) MUST NOT hijack
       local player's kart engine (MPlay[1]) or BGM (MPlay[0]); MPlay[1] always stays centered */
    resetPlayers();
    sStereoOn = 1;
    setListener(0, 0, 0);
    sTracks[0][0].panX = 25; /* BGM native pan must be untouched */
    sTracks[1][0].panX = -128; /* Even if stale, MPlay[1] must snap back to 0 */
    sRemotePos.x = -200 * 65536; sRemotePos.y = 0;
    sound_getDistanceVolume(sScene, &sRemotePos); /* leaks gRingPendingPan = -128 */
    if (!gRingHasPendingPan || gRingPendingPan != -128)
        FAIL(90, gRingHasPendingPan, (u32)(s32)gRingPendingPan);
    m4aMPlayVolumeControl(&sPlayers[1], 1, 256); /* local kart engine */
    if (sTracks[1][0].panX != 0) FAIL(91, (u32)(s32)sTracks[1][0].panX, 0);
    if (!gRingHasPendingPan) FAIL(92, gRingHasPendingPan, 1);
    if (gRingStereoPanEvents != 0) FAIL(93, gRingStereoPanEvents, 0);
    m4aMPlayVolumeControl(&sPlayers[0], 1, 256); /* BGM */
    if (sTracks[0][0].panX != 25) FAIL(94, (u32)(s32)sTracks[0][0].panX, 25);
    if (!gRingHasPendingPan) FAIL(95, gRingHasPendingPan, 1);
    m4aMPlayVolumeControl(&sPlayers[2], 1, 256); /* positional SFX still receives it */
    if (sTracks[2][0].panX != -128 || gRingHasPendingPan != 0)
        FAIL(96, (u32)(s32)sTracks[2][0].panX, gRingHasPendingPan);
    passed++;

    result[0] = 0x600dc0de;
    result[1] = passed;
    for (;;) {}
}
''')

    lib = subprocess.check_output(['arm-none-eabi-gcc', '-print-libgcc-file-name'], text=True).strip().rsplit('/', 1)[0]
    cflags = ['-mcpu=arm7tdmi', '-mthumb', '-mthumb-interwork', '-O3', '-std=gnu89',
              '-DMKSC_RING=1', '-fwrapv', '-fno-strict-aliasing', '-ffreestanding', '-fno-builtin',
              '-I' + str(root / 'src'), '-I' + str(root / 'include'), '-I' + str(root / 'lib')]
    commands = [
        ['arm-none-eabi-as', '-mcpu=arm7tdmi', '-o', str(a.results / 'start.o'), str(root / 'tools/ring-poc/start.s')],
        ['arm-none-eabi-gcc', *cflags, '-c', str(a.results / 'main.c'), '-o', str(a.results / 'main.o')],
        ['arm-none-eabi-gcc', *cflags, '-c', str(root / 'src/soundQueries.c'), '-o', str(a.results / 'sq.o')],
        ['arm-none-eabi-gcc', *cflags, '-c', str(root / 'src/ringSoundControl.O3.c'), '-o', str(a.results / 'rsc.o')],
        ['arm-none-eabi-ld', '-T', str(root / 'tools/ring-poc/link.ld'), '--defsym', 'gNumMusicPlayers=3',
         '-o', str(a.results / 'stereo_unit.elf'),
         str(a.results / 'start.o'), str(a.results / 'main.o'),
         str(a.results / 'sq.o'), str(a.results / 'rsc.o'),
         '-L' + lib, '-lgcc'],
        ['arm-none-eabi-objcopy', '-O', 'binary', str(a.results / 'stereo_unit.elf'), str(a.results / 'stereo_unit.gba')],
        [str(root / 'tools/gbafix/gbafix'), str(a.results / 'stereo_unit.gba'), '-p', '-tSTEREOUNIT', '--silent'],
    ]
    for c in commands:
        subprocess.run(c, cwd=root, check=True, capture_output=True)

    proc = subprocess.run([str(a.runner), '--rom', str(a.results / 'stereo_unit.gba'),
                           '--bios', str(a.bios), '--players', '1', '--frames', '400',
                           '--dump', '0x02000000'],
                          capture_output=True, text=True, timeout=60)
    (a.results / 'result.json').write_text(proc.stdout)
    assert proc.returncode == 0, proc.stderr
    d = json.loads(proc.stdout)
    v = d['nodes'][0]['dump']
    assert v[0] == 0x600dc0de and v[1] == 21, f'FAIL stereo unit: {[hex(x) for x in v[:4]]}'
    print(f'PASS stereo SFX unit ({v[1]}/21 checks): full hard pan [-128..127], yaw rotation, mirror flip, dynamic tracking, stale-pan guard, mono reset, shared-audio mute, distance cutoff, stack safety, scene-exit guard, track eviction, BGM/engine leaked-pan immunity', flush=True)


if __name__ == '__main__':
    main()
