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
void irq_setHandler(int id, IrqHandler handler);
void main_dummyIrqHandler(void);

/* Authentic Mario Kart: Double Dash!! (sys_main.dol Motor.cpp) 60 Hz PWM waveforms:
 * '*' = motor ON (1 frame), '-' = motor OFF (coast), '/' = motor HARD BRAKE. */
static const char sWaveLanding[]     = "**/-";
static const char sWaveBumpLight[]   = "***--*";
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

/* Official Game Boy Player SIO 32-bit handshake sequence (words 0..11, followed
 * by word 12 = rumble command within the same frame via IRQ_ID_SIO). */
static const u32 sGbpHandshake[12] = {
    0x0000494Eu, 0x0000494Eu, 0xB6B1494Eu, 0xB6B1544Eu,
    0xABB1544Eu, 0xABB14E45u, 0xB1BA4E45u, 0xB1BA4F44u,
    0xB0BB4F44u, 0xB0BB8002u, 0x10000010u, 0x20000013u,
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
    u8 prevActiveState;
    u8 prevRotState;
    u8 prevAirborne;
    u8 airFrames;
    u8 prevCollision;
    s16 prevBoost;
    s16 prevStarTimer;
    s16 prevShrink;
    u16 texturePhase;
    u8 gbpMotor;
    u8 gbpIrqInstalled;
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
    extern u8 gRingSaveNorProto;
    if (!sRumble.cartProbed)
    {
        if (gRingSaveNorProto != 0 && !forceWrite)
        {
            /* Never issue writes to ROM space (0x080000C8) on a Batteryless
             * NOR flashcart where ROM-space writes hit the NOR command bus. */
            sRumble.cartProbed = 1;
            sRumble.cartPresent = 0;
            return;
        }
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
    /* Never touch SIO registers if Multi-Pak / Single-Pak / Ghost Exchange / UART is active. */
    if (REG_SIOCNT & 0x2000u)
        return TRUE;
    return FALSE;
}

static void gbpQueueWord(u32 word)
{
    /* Official Game Boy Player SIO protocol uses Normal 32-bit mode with
     * EXTERNAL clock (bit 0 = 0) and SIO IRQ enabled (bit 14 = 1). */
    REG_RCNT = 0x0000;
    REG_SIOCNT = 0x5000; /* Normal 32-bit, external clock, IRQ enabled */
    REG_SIODATA32 = word;
    REG_SIOCNT = 0x5080; /* Ready/Start transfer for external clock */
}

static void gbpDetach(void)
{
    if (sRumble.gbpIrqInstalled)
    {
        sRumble.gbpIrqInstalled = 0;
        if (!linkHardwareBusy())
        {
            u16 ime = REG_IME;
            REG_IME = 0;
            REG_IE &= (u16)~0x0080u;
            REG_SIOCNT = 0x0000;
            irq_setHandler(IRQ_ID_SIO, main_dummyIrqHandler);
            REG_IME = ime;
        }
    }
    sRumble.gbpStep = 0;
    sRumble.gbpActive = 0;
}

static void gbpSioIrqHandler(void)
{
    u32 rx;
    if (!sRumble.gbpIrqInstalled || linkHardwareBusy())
        return;

    rx = REG_SIODATA32;
    /* If word 0 got an idle bus response (0x00000000 or 0xFFFFFFFF), no GBP is present. */
    if (sRumble.gbpStep == 0 && (rx == 0x00000000u || rx == 0xFFFFFFFFu))
    {
        sRumble.gbpActive = 0;
        return;
    }

    sRumble.gbpStep++;
    if (sRumble.gbpStep < 12)
    {
        gbpQueueWord(sGbpHandshake[sRumble.gbpStep]);
    }
    else if (sRumble.gbpStep == 12)
    {
        /* Word 12 is the rumble command (0x40000026 ON / 0x40000015 BRAKE / 0x40000004 OFF). */
        u32 cmd = (sRumble.gbpMotor == 1) ? GBP_CMD_ON
                : (sRumble.gbpMotor == 2) ? GBP_CMD_BRAKE
                : GBP_CMD_OFF;
        sRumble.gbpActive = 1;
        gbpQueueWord(cmd);
    }
    /* Word 13+: transaction complete for this frame; wait for next VBlank's gbpOutput(). */
}

static void gbpOutput(u8 state)
{
    /* state: 0=OFF, 1=ON, 2=BRAKE.
     * Both real Game Boy Player hardware and mGBA reset txPosition=0 every VBlank,
     * so we send the full 12-word NINTENDO handshake + word 12 rumble command
     * within the current frame via IRQ_ID_SIO (~1.6 ms total, zero busy-waiting). */
    u16 ime;
    if (linkHardwareBusy())
    {
        gbpDetach();
        return;
    }

    sRumble.gbpMotor = state;

    ime = REG_IME;
    REG_IME = 0;
    irq_setHandler(IRQ_ID_SIO, gbpSioIrqHandler);
    REG_IE |= 0x0080u; /* IRQ_SERIAL */
    sRumble.gbpIrqInstalled = 1;
    sRumble.gbpStep = 0;
    gbpQueueWord(sGbpHandshake[0]);
    REG_IME = ime;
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
        gbpOutput(0);
}

void ringRumble_testPulse(void)
{
    playWave(sWaveTestPulse, RUMBLE_PRI_BOOST);
}

static void pollRaceEvents(void)
{
    RaceState* state = &gSceneState.raceState;
    Driver* d = state->playerDriver;
    u8 wallHit, dState, aState, rotState, airborne, collision;
    s16 boost, starTimer, shrink;

    if (!d || ring_isMapDisplay())
    {
        sRumble.prevInRace = 0;
        return;
    }

    wallHit = (d->wallHitTimer > 0 || (d->statusFlag & DRIVER_STATUS_WALLHIT)) ? 1 : 0;
    dState = d->driverState;
    aState = d->activeState;
    rotState = d->rotationState;
    airborne = (d->kartFlags & KART_FLAG_AIRBORNE) ? 1 : 0;
    collision = (d->statusFlag & DRIVER_STATUS_COLLISION) ? 1 : 0;
    boost = d->boostTimer;
    starTimer = d->field24_0x6a;
    shrink = d->field23_0x68;

    if (!sRumble.prevInRace)
    {
        sRumble.prevInRace = 1;
        sRumble.prevWallHit = wallHit;
        sRumble.prevDriverState = dState;
        sRumble.prevActiveState = aState;
        sRumble.prevRotState = rotState;
        sRumble.prevAirborne = airborne;
        sRumble.airFrames = 0;
        sRumble.prevCollision = collision;
        sRumble.prevBoost = boost;
        sRumble.prevStarTimer = starTimer;
        sRumble.prevShrink = shrink;
        return;
    }

    if (airborne)
    {
        if (sRumble.airFrames < 255)
            sRumble.airFrames++;
    }

    if (shrink > sRumble.prevShrink && shrink > 10)
        playWave(sWaveLightning, RUMBLE_PRI_LIGHTNING);
    else if (((dState == DRIVER_STATE_FALLOFF || dState == DRIVER_STATE_DROWNING) &&
              dState != sRumble.prevDriverState) ||
             ((aState == DRIVER_STATE_FALLOFF || aState == DRIVER_STATE_DROWNING) &&
              aState != sRumble.prevActiveState) ||
             (rotState == 13 && rotState != sRumble.prevRotState))
        playWave(sWaveHeavyCrash, RUMBLE_PRI_CRASH);
    else if (((rotState >= 5 && rotState <= 8) || rotState == 12) &&
             rotState != sRumble.prevRotState)
        playWave(sWaveSpinout, RUMBLE_PRI_SPINOUT);
    else if (boost > sRumble.prevBoost && boost > 8)
        playWave(sWaveMushroom, RUMBLE_PRI_BOOST);
    else if ((starTimer > sRumble.prevStarTimer && starTimer > 10) ||
             (aState == DRIVER_STATE_MINITURBO && sRumble.prevActiveState != DRIVER_STATE_MINITURBO) ||
             (aState == DRIVER_STATE_BOOST && sRumble.prevActiveState != DRIVER_STATE_BOOST))
        playWave(sWaveBoostPad, RUMBLE_PRI_BOOST);
    else if ((wallHit && !sRumble.prevWallHit) ||
             (aState == DRIVER_STATE_WALL_BOUNCE && sRumble.prevActiveState != DRIVER_STATE_WALL_BOUNCE) ||
             (collision && !sRumble.prevCollision && starTimer > 0))
        playWave(sWaveWallBump, RUMBLE_PRI_WALL);
    else if ((collision && !sRumble.prevCollision) ||
             (aState == DRIVER_STATE_BOUNCE && sRumble.prevActiveState != DRIVER_STATE_BOUNCE))
        playWave(sWaveBumpLight, RUMBLE_PRI_LIGHT);
    else if (!airborne && sRumble.prevAirborne && sRumble.airFrames >= 18)
        playWave(sWaveLanding, RUMBLE_PRI_LIGHT);

    if (!airborne)
        sRumble.airFrames = 0;

    sRumble.prevWallHit = wallHit;
    sRumble.prevDriverState = dState;
    sRumble.prevActiveState = aState;
    sRumble.prevRotState = rotState;
    sRumble.prevAirborne = airborne;
    sRumble.prevCollision = collision;
    sRumble.prevBoost = boost;
    sRumble.prevStarTimer = starTimer;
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
        if (sRumble.gbpIrqInstalled)
            gbpDetach();
        return;
    }

    if (inRace && !racePaused)
        pollRaceEvents();
    else if (!inRace && sRumble.prevInRace)
    {
        sRumble.prevInRace = 0;
        ringRumble_stop();
    }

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
            if (spd > 0x00100000)
            {
                /* Authentic MKDD/MKWii surface texture: gentle off-road rumble
                 * and subtle drift skid; Star Power uses activation/ram pulses. */
                if (d->currentTileBehavior >= 0x10 && d->currentTileBehavior < 0x40 &&
                    (sRumble.texturePhase & 3u) == 0)
                    motor = 1;
                else if ((d->kartFlags & KART_FLAG_SKIDDING) && spd > 0x00180000 &&
                         (sRumble.texturePhase & 7u) == 0)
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
        if (sRumble.gbpIrqInstalled || sRumble.gbpActive)
            gbpDetach();
        cartSetMotor(motor == 1 ? 1 : 0, mode == RING_RUMBLE_CART);
    }
}
#endif
