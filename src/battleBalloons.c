#include "common.h"
#include "driver.h"
#include "scene.h"

extern const u8 _0807B534[];

typedef struct BalloonEffect
{
    void (*updateFunc)(struct BalloonEffect*);
    const void* cellData;
    u8 pad08[8];
    u8 flags;
    u8 pad11[3];
    s16 screenX;
    s16 screenY;
    u8 pad18[4];
    s32 scaleX;
    s32 scaleY;
    s16 depth;
    u8 pad26[2];
    union {
        Driver* driver;
        struct BalloonEffect* rawOwner;
    } owner;
    s16 bobPhase;
    u8 balloonIndex;
} BalloonEffect;

BalloonEffect* sub_805B4D8(ActorList* effectPool);
void sub_805B520(ActorList* effectPool, BalloonEffect* effect);
void battle_updateBalloon(BalloonEffect* balloon);

#ifdef MKSC_RING
extern const u16 ring_sSpriteReciprocal[];
const void* ring_balloonCell(Driver* driver);
s32 ring_balloonScaleDiv(s32 numerator, s32 denominator);
#endif

BalloonEffect* battle_spawnDriverBalloons(Driver* driver)
{
    BalloonEffect* balloons[3];
    int i = 0;
    SceneState* scene = scene_getState();

    for (; i < 3; i++)
    {
        balloons[i] = sub_805B4D8(&scene->raceState.effectPool);
        *(BalloonEffect**)&balloons[i]->owner.driver = (BalloonEffect*)driver;
        balloons[i]->balloonIndex = i + 1;
        switch (i)
        {
            case 0:
                balloons[i]->bobPhase = 0x20;
                break;
            case 1:
                balloons[i]->bobPhase = 0;
                break;
            case 2:
            default:
                balloons[i]->bobPhase = 0x40;
                break;
        }
        balloons[i]->updateFunc = battle_updateBalloon;
        balloons[i]->cellData = _0807B534;
    }
    return balloons[0];
}

void battle_updateBalloon(BalloonEffect* balloon)
{
    Camera* camera = &scene_getState()->raceState.camera;
    Driver* driver = balloon->owner.driver;
    s32 remaining = (u8)driver->field106_0x17d;
    s32 angle;
    s32 offsetX;
    s32 offsetY;
    s32 invScale;
    s16 depthOffset;

#ifdef MKSC_RING
    extern u8 gRingBalloonColors;
    /* Hidden owners cannot draw balloons. Keep animation and elimination work,
     * but postpone cell lookup, trigonometry, and projection until visible. */
    if ((driver->field116_0x192 & 0x10) == 0)
    {
        balloon->bobPhase += 2;
        balloon->flags &= ~1;
        if (remaining < balloon->balloonIndex)
            sub_805B520(&scene_getState()->raceState.effectPool, balloon);
        return;
    }
    /* Driver IDs are assigned after balloon creation; resolve once per balloon. */
    if (gRingBalloonColors && balloon->cellData == _0807B534)
        balloon->cellData = ring_balloonCell(driver);
#endif

    angle = camera->yaw - (u16)driver->visualHeading;
    switch (balloon->balloonIndex)
    {
        case 1:
            break;
        case 2:
            angle += 0x1800;
            break;
        case 3:
        default:
            angle -= 0x1800;
            break;
    }
    angle &= 0xFFFF;

    offsetX = math_sin(angle) * 24;
#ifdef MKSC_RING
    offsetY = gSinTable[((u32)balloon->bobPhase << 2) & 0x3FFu] * 6;
#else
    offsetY = math_sin((s16)(balloon->bobPhase * 256)) * 6;
#endif
    balloon->bobPhase += 2;
    if (balloon->balloonIndex == 1)
        offsetY -= 0x60000;

#ifdef MKSC_RING
    {
        s32 scale = (s16)driver->actor.drawScale;
        u32 idx = (u32)(scale - 2);
        if (idx <= 4094u)
            invScale = ring_sSpriteReciprocal[idx];
        else
            invScale = ring_balloonScaleDiv(0x10000, scale);
    }
#else
    invScale = 0x10000 / (s16)driver->actor.drawScale;
#endif
#ifdef MKSC_RING
    {
        extern u8 gRingSubpixelEnabled;
        extern u16 ring_lookupSubpixel(const Vec2s16* position);
        extern void ring_storeSubpixel(const Vec2s16* position, s8 fx, s8 fy);
        s32 rawX = offsetX * invScale;
        s32 rawY = offsetY * invScale;
        offsetX = rawX / 0x1000000;
        offsetY = rawY / 0x1000000;
        balloon->screenX = (s16)(driver->actor.positionS16.x + offsetX);
        balloon->screenY = (s16)(driver->actor.positionS16.y + offsetY);
        if (gRingSubpixelEnabled)
        {
            u16 baseSub = ring_lookupSubpixel(&driver->actor.positionS16);
            int fx = (s8)(baseSub & 0xFF) + (s32)((rawX - offsetX * 0x1000000) / 0x100000);
            int fy = (s8)(baseSub >> 8) + (s32)((rawY - offsetY * 0x1000000) / 0x100000);
            if (fx > 31) fx = 31; else if (fx < -31) fx = -31;
            if (fy > 31) fy = 31; else if (fy < -31) fy = -31;
            ring_storeSubpixel((const Vec2s16*)&balloon->screenX, (s8)fx, (s8)fy);
        }
    }
#else
    offsetX = (offsetX * invScale) / 0x1000000;
    offsetY = (offsetY * invScale) / 0x1000000;

    {
        s32 sx = driver->actor.positionS16.x + offsetX;
        balloon->screenX = sx;
    }
    {
        s32 sy = driver->actor.positionS16.y + offsetY;
        balloon->screenY = sy;
    }
#endif
    balloon->scaleX = (s16)driver->actor.drawScale;
    balloon->scaleY = (s16)driver->actor.drawScale;

#ifdef MKSC_RING
    /* Exact native depth bands, folded into a 16-step triangle wave. */
    {
        u32 band = ((u32)(angle + 0x800) >> 12) & 15u;
        depthOffset = (s16)(band <= 8u ? (s32)band - 4 : 12 - (s32)band);
    }
#else
    switch (angle)
    {
        case 0x0000 ... 0x07FF:
        case 0xF800 ... 0xFFFF:
            depthOffset = -4;
            break;
        case 0x0800 ... 0x17FF:
        case 0xE800 ... 0xF7FF:
            depthOffset = -3;
            break;
        case 0x1800 ... 0x27FF:
        case 0xD800 ... 0xE7FF:
            depthOffset = -2;
            break;
        case 0x2800 ... 0x37FF:
        case 0xC800 ... 0xD7FF:
            depthOffset = -1;
            break;
        case 0x4800 ... 0x57FF:
        case 0xA800 ... 0xB7FF:
            depthOffset = 1;
            break;
        case 0x5800 ... 0x67FF:
        case 0x9800 ... 0xA7FF:
            depthOffset = 2;
            break;
        case 0x6800 ... 0x77FF:
        case 0x8800 ... 0x97FF:
            depthOffset = 3;
            break;
        case 0x7800 ... 0x87FF:
            depthOffset = 4;
            break;
        case 0x3800 ... 0x47FF:
        case 0xB800 ... 0xC7FF:
        default:
            depthOffset = 0;
            break;
    }
#endif

    {
        s32 baseDepth = (s16)driver->actor.drawScale;
        balloon->depth = baseDepth + depthOffset;
    }

#ifdef MKSC_RING
    if (balloon->screenX >= -16 && balloon->screenX <= 256
        && balloon->screenY <= 176)
        balloon->flags |= 1;
    else
        balloon->flags &= ~1;

    if (remaining < balloon->balloonIndex)
        sub_805B520(&gSceneState.raceState.effectPool, balloon);
#else
    if ((driver->field116_0x192 & 0x10)
        && balloon->screenX >= -16 && balloon->screenX <= 256
        && balloon->screenY <= 176)
        balloon->flags |= 1;
    else
        balloon->flags &= ~1;

    if (remaining < balloon->balloonIndex)
        sub_805B520(&scene_getState()->raceState.effectPool, balloon);
#endif
}
