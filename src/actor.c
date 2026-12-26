#include "common.h"
#include "actor.h"
#include "scene.h"

void sub_804AF10(RaceState* state, Actor* actor, Vec2s16* drawPosOut, s16* scaleOut);
void sub_804AF24(RaceState* state, Vec2s16* drawPos, Vec2s16* screenPosOut, s32 posZ, s32 scale);

void actor_init(Actor* actor)
{
    actor->typeFlags = 0;
    actor->posX = 0;
    actor->posY = 0;
    actor->posZ = 0;
    actor->field_26 = 0;
    actor->field_28 = 0;
    actor->field_2C = 0;
    actor->field_30 = 0;
    actor->positionS16.x = 0;
    actor->positionS16.y = 0;
    actor->drawScale = 0;
    actor->sizeX = 0;
    actor->sizeY = 0;
    actor->sizeZ = 0;
    actor->flags = 0;
    actor->checkpointId = 0x7F;
    actor->field_38 = 0;
    actor->updateFunc = 0;
    actor->collideFunc = NULL;
}

bool32 actor_isBehindOnScreen(const Actor* a, const Actor* b)
{
    int ay = a->drawPos.y;
    int by = b->drawPos.y;
    return ay < by;
}

bool32 actor_isRightOfOnScreen(const Actor* a, const Actor* b)
{
    int ax = a->positionS16.x;
    int bx = b->positionS16.x;
    return ax > bx;
}

u8 actor_absScreenDepthDiff(const Actor* a, const Actor* b)
{
    s8 diff = a->drawPos.y - b->drawPos.y;
    u8 result = diff;
    if (diff < 0)
        result = -diff;
    return result;
}

void actor_projectToScreen(Actor* actor)
{
    RaceState* state = &scene_getState()->raceState;
    sub_804AF10(state, actor, &actor->drawPos, (s16*)&actor->drawScale);
    sub_804AF24(state, &actor->drawPos, &actor->positionS16, actor->posZ, (s16)actor->drawScale);
}

bool32 actor_isVisibleOnScreen(const Actor* actor)
{
    int screenX = actor->positionS16.x;
    int screenY = actor->positionS16.y;
    u16 drawScale = actor->drawScale;
    u16 flags = actor->flags;

    if ((flags & 1) == 0
        || (u32)(screenX + 64) > 368
        || screenY < 0 || screenY > 224
        || (s16)drawScale <= 127 || (s16)drawScale > 4096)
        return FALSE;
    return TRUE;
}
