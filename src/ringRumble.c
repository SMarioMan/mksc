#include "common.h"
#ifdef MKSC_RING
#include "driver.h"
#include "scene.h"
#include "ringColor.h"
#include "ringLink.h"
#include "ringRumble.h"
#include "ringSettings.h"

extern bool32 race_main(void);
extern u8 gRingIsGbpHardware;

/* Authentic Mario Kart: Double Dash!! (sys_main.dol Motor.cpp) 60 Hz PWM waveforms:
 * '*' = motor ON (1 frame), '-' = motor OFF (coast), '/' = motor HARD BRAKE. */
static const char sWaveBumpLight[]   = "****--**";
static const char sWaveWallBump[]    = "*****---**--*";
static const char sWaveBoostPad[]    = "*********/--**";
static const char sWaveMushroom[]    = "*****-*--*---*----*-----*";
static const char sWaveSpinout[]     = "***********-**-*-*--*---*----*-----*-------*----------*";
static const char sWaveHeavyCrash[]  = "*****************/---***/---**/---*/";
static const char sWaveLightning[]   = "**********---***---***---***---***---***---**---**---*---*---*-------*";
static const char sWaveTestPulse[]   = "*****--**--*";

/* Priority levels (higher interrupts lower). */
#define RUMBLE_PRI_NONE      0u
#define RUMBLE_PRI_LIGHT     1u
#define RUMBLE_PRI_WALL      2u
#define RUMBLE_PRI_BOOST     3u
#define RUMBLE_PRI_SPINOUT   4u
#define RUMBLE_PRI_CRASH     5u
#define RUMBLE_PRI_LIGHTNING 6u

/* Official Game Boy Player SIO 32-bit handshake sequence (sent 1 word/frame). */
static const u32 sGbpHandshake[14] = {
    0x0000494Eu, 0x0000494Eu, 0xB6B1494Eu, 0xB6B1544Eu,
    0xABB1544Eu, 0xABB14E45u, 0xB1BA4E45u, 0xB1BA4F44u,
    0xB0BB4F44u, 0xB0BB8002u, 0x10000010u, 0x20000013u,
    0x30000000u, 0x40000004u,
};

#define GBP_CMD_OFF   0x40000004u
#define GBP_CMD_BRAKE 0x40000015u
#define GBP_CMD_ON    0x40000026u

#define CART_GPIO_DATA (*(vu16*)0x080000C4)
#define CART_GPIO_DIR  (*(vu16*)0x080000C6)
#define CART_GPIO_CTRL (*(vu16*)0x080000C8)

typedef struct
{
    const char* wave;
    u16 wavePos;
    u8 wavePri;
    u8 gbpStep;
    u8 gbpActive;
    u8 cartProbed;
    u8 cartPresent;
    u8 cartInited;
    u8 cartState;
    u8 prevInRace;
    u8 prevWallHit;
    u8 prevDriverState;
    u8 prevRotState;
    u8 prevAirborne;
    u8 prevCollision;
    s16 prevBoost;
    s16 prevHitTimer;
    s16 prevShrink;
    u16 texturePhase;
} RingRumbleState;

RingRumbleState gRingRumble;
#define sRumble gRingRumble

static void playWave(const char* wave, u8 pri)
{
    if (pri >= sRumble.wavePri)
    {
        sRumble.wave = wave;
        sRumble.wavePos = 0;
        sRumble.wavePri = pri;
    }
}

static void cartSetMotor(u8 on, bool32 forceWrite)
{
    if (!sRumble.cartProbed)
    {
        u16 ime = REG_IME;
        u16 ctrl;
        REG_IME = 0;
        CART_GPIO_CTRL = 1;
        ctrl = CART_GPIO_CTRL;
        REG_IME = ime;
        sRumble.cartProbed = 1;
        /* Genuine GBA GPIO chips (Nintendo S-3511A, EZ-Flash Omega DE,
         * InsideGadgets Rumble, mGBA HW_RUMBLE) read back bit 0 = 1 after
         * CART_GPIO_CTRL = 1. Plain ROM / NOR flashcarts read 0x0000; never
         * hammer ROM space 0x080000C4 during gameplay on non-GPIO carts. */
        sRumble.cartPresent = (ctrl & 1u) ? 1 : 0;
    }
    if (!sRumble.cartPresent && !forceWrite)
        return;
    if (!sRumble.cartInited)
    {
        u16 ime = REG_IME;
        REG_IME = 0;
        CART_GPIO_CTRL = 1;
        CART_GPIO_DIR = 0x08;
        REG_IME = ime;
        sRumble.cartInited = 1;
    }
    if (sRumble.cartState != on)
    {
        u16 ime = REG_IME;
        REG_IME = 0;
        CART_GPIO_DATA = on ? 0x08 : 0x00;
        REG_IME = ime;
        sRumble.cartState = on;
    }
}

static bool32 linkHardwareBusy(void)
{
    if (ring_active())
        return TRUE;
    /* Never touch SIO registers if Multi-Pak / Single-Pak / Ghost Exchange is active. */
    if ((gSceneState.raceState.curRaceStateUnknown & 0x0F00u) == 0x0400u ||
        (gSceneState.raceState.curRaceStateUnknown & 0x0F00u) == 0x0800u)
    {
        if (gSceneState.raceState.driverCount > 1 &&
            !(gSceneState.raceState.curRaceStateUnknown & 0x0100u))
        {
            /* In 1P Battle (CPU fill), driverCount > 1 but no SIO link is active;
             * check REG_SIOCNT multi-mode bit (bit 13) to detect active SIO2. */
            if (REG_SIOCNT & 0x2000u)
                return TRUE;
        }
    }
    if (REG_SIOCNT & 0x2000u)
        return TRUE;
    return FALSE;
}

static void gbpQueueWord(u32 word)
{
    /* Official Game Boy Player SIO protocol uses Normal 32-bit mode with
     * EXTERNAL clock (bit 0 = 0): the GameCube/GBP is the clock master.
     * Strictly non-blocking: arm transfer for GBP to clock on the next frame. */
    REG_RCNT = 0x0000;
    REG_SIOCNT = 0x1000; /* Normal 32-bit, external clock, IRQ off */
    REG_SIODATA32 = word;
    REG_SIOCNT = 0x1080; /* Ready/Start transfer for external clock */
}

static void gbpOutput(u8 state)
{
    /* state: 0=OFF, 1=ON, 2=BRAKE */
    u32 cmd;
    if (linkHardwareBusy())
    {
        sRumble.gbpStep = 0;
        sRumble.gbpActive = 0;
        return;
    }
    /* If a previous external-clock transfer is still pending, GBP hasn't clocked it yet. */
    if (sRumble.gbpStep > 0 && (REG_SIOCNT & 0x0080u))
        return;

    if (sRumble.gbpStep == 0)
    {
        gbpQueueWord(sGbpHandshake[0]);
        sRumble.gbpStep = 1;
        return;
    }

    if (sRumble.gbpStep < 14)
    {
        u32 rx = REG_SIODATA32;
        /* Verify GBP responded with a valid non-idle word (not 0x00000000 / 0xFFFFFFFF).
         * On step 1+, GBP echoes the "NINTENDO" challenge sequence (0x0000494E etc.). */
        if (rx == 0x00000000u || rx == 0xFFFFFFFFu)
        {
            sRumble.gbpStep = 0;
            sRumble.gbpActive = 0;
            return;
        }
        gbpQueueWord(sGbpHandshake[sRumble.gbpStep++]);
        return;
    }

    sRumble.gbpActive = 1;
    if (state == 1) cmd = GBP_CMD_ON;
    else if (state == 2) cmd = GBP_CMD_BRAKE;
    else cmd = GBP_CMD_OFF;
    gbpQueueWord(cmd);
}

void ringRumble_init(void)
{
    u32 i;
    u8* p = (u8*)&sRumble;
    for (i = 0; i < sizeof(sRumble); i++)
        p[i] = 0;
}

void ringRumble_stop(void)
{
    sRumble.wave = 0;
    sRumble.wavePos = 0;
    sRumble.wavePri = RUMBLE_PRI_NONE;
    if (sRumble.cartInited && sRumble.cartState)
        cartSetMotor(0, TRUE);
    if (sRumble.gbpActive && !linkHardwareBusy())
        gbpQueueWord(GBP_CMD_OFF);
}

void ringRumble_testPulse(void)
{
    playWave(sWaveTestPulse, RUMBLE_PRI_BOOST);
}

static void pollRaceEvents(void)
{
    RaceState* state = &gSceneState.raceState;
    Driver* d = state->playerDriver;
    u8 wallHit, dState, rotState, airborne, collision;
    s16 boost, hitTimer, shrink;

    if (!d || ring_isMapDisplay())
    {
        sRumble.prevInRace = 0;
        return;
    }

    wallHit = (d->wallHitTimer > 0) ? 1 : 0;
    dState = d->driverState;
    rotState = d->rotationState;
    airborne = (d->kartFlags & KART_FLAG_AIRBORNE) ? 1 : 0;
    collision = (d->statusFlag & DRIVER_STATUS_COLLISION) ? 1 : 0;
    boost = d->boostTimer;
    hitTimer = d->driverHitTimer;
    shrink = d->field23_0x68;

    if (!sRumble.prevInRace)
    {
        sRumble.prevInRace = 1;
        sRumble.prevWallHit = wallHit;
        sRumble.prevDriverState = dState;
        sRumble.prevRotState = rotState;
        sRumble.prevAirborne = airborne;
        sRumble.prevCollision = collision;
        sRumble.prevBoost = boost;
        sRumble.prevHitTimer = hitTimer;
        sRumble.prevShrink = shrink;
        return;
    }

    if (shrink > sRumble.prevShrink && shrink > 10)
        playWave(sWaveLightning, RUMBLE_PRI_LIGHTNING);
    else if ((dState == DRIVER_STATE_FALLOFF || dState == DRIVER_STATE_DROWNING) &&
             dState != sRumble.prevDriverState)
        playWave(sWaveHeavyCrash, RUMBLE_PRI_CRASH);
    else if (((rotState == ROT_STATE_SPINOUT_R || rotState == ROT_STATE_SPINOUT_L) &&
              rotState != sRumble.prevRotState) ||
             (hitTimer > sRumble.prevHitTimer && hitTimer > 8))
        playWave(sWaveSpinout, RUMBLE_PRI_SPINOUT);
    else if (boost > sRumble.prevBoost && boost > 8)
        playWave(sWaveMushroom, RUMBLE_PRI_BOOST);
    else if (dState == DRIVER_STATE_MINITURBO && sRumble.prevDriverState != DRIVER_STATE_MINITURBO)
        playWave(sWaveBoostPad, RUMBLE_PRI_BOOST);
    else if (wallHit && !sRumble.prevWallHit)
        playWave(sWaveWallBump, RUMBLE_PRI_WALL);
    else if ((collision && !sRumble.prevCollision) || (!airborne && sRumble.prevAirborne))
        playWave(sWaveBumpLight, RUMBLE_PRI_LIGHT);

    sRumble.prevWallHit = wallHit;
    sRumble.prevDriverState = dState;
    sRumble.prevRotState = rotState;
    sRumble.prevAirborne = airborne;
    sRumble.prevCollision = collision;
    sRumble.prevBoost = boost;
    sRumble.prevHitTimer = hitTimer;
    sRumble.prevShrink = shrink;
}

void ringRumble_tickFrame(void)
{
    u8 mode = ringSettings_getRumbleMode();
    u8 motor = 0; /* 0=OFF, 1=ON, 2=BRAKE */
    bool32 inRace = (gSceneState.sceneMainFunc == race_main);
    bool32 racePaused = (inRace && (gSceneState.raceState.raceOptions & 0x40u)) ? TRUE : FALSE;
    bool32 useGbp;

    if (mode == RING_RUMBLE_OFF)
    {
        if (sRumble.cartState || sRumble.gbpActive)
            ringRumble_stop();
        return;
    }

    if (inRace && !racePaused)
        pollRaceEvents();
    else if (!inRace)
        sRumble.prevInRace = 0;

    if (racePaused)
    {
        /* Silence motor immediately while the pause menu is open. */
        motor = 0;
    }
    else if (sRumble.wave)
    {
        char c = sRumble.wave[sRumble.wavePos];
        if (c == 0)
        {
            sRumble.wave = 0;
            sRumble.wavePos = 0;
            sRumble.wavePri = RUMBLE_PRI_NONE;
        }
        else
        {
            sRumble.wavePos++;
            if (c == '*') motor = 1;
            else if (c == '/') motor = 2;
            else motor = 0;
        }
    }
    else if (inRace && !ring_isMapDisplay())
    {
        Driver* d = gSceneState.raceState.playerDriver;
        if (d && !(d->statusFlag & DRIVER_STATUS_FINISHED))
        {
            s32 spd = d->velocity < 0 ? -d->velocity : d->velocity;
            sRumble.texturePhase++;
            if (d->field24_0x6a > 0)
            {
                /* Star power rhythmic rumble. */
                if ((sRumble.texturePhase & 3u) == 0)
                    motor = 1;
            }
            else if (spd > 0x00100000)
            {
                /* Subtle continuous texture for skidding or off-road surfaces. */
                if ((d->kartFlags & KART_FLAG_SKIDDING) && (sRumble.texturePhase % 5u) == 0)
                    motor = 1;
                else if (d->currentTileBehavior >= 0x10 && d->currentTileBehavior < 0x20 &&
                         (sRumble.texturePhase & 3u) == 0)
                    motor = 1;
            }
        }
    }

    /* Route output: GBP SIO in 1P when GBP detected (or forced GBP), Cart GPIO otherwise. */
    if (mode == RING_RUMBLE_GBP)
        useGbp = TRUE;
    else if (mode == RING_RUMBLE_CART)
        useGbp = FALSE;
    else
        useGbp = (gRingIsGbpHardware && !linkHardwareBusy()) ? TRUE : FALSE;

    if (useGbp)
    {
        if (sRumble.cartInited && sRumble.cartState)
            cartSetMotor(0, TRUE);
        gbpOutput(motor);
    }
    else
    {
        if (sRumble.gbpActive && !linkHardwareBusy())
        {
            gbpQueueWord(GBP_CMD_OFF);
            sRumble.gbpActive = 0;
        }
        cartSetMotor(motor == 1 ? 1 : 0, mode == RING_RUMBLE_CART);
    }
}
#endif
