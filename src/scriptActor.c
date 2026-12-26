#include "common.h"
#include "actor.h"
#include "scene.h"

typedef struct
{
    s32 cmd;
    u32 arg;
} ScriptCommand;

typedef struct ScriptActor
{
    Actor actor;
    u8 pad40[4];
    u32 cellData;
    s16 waitCounter;
    u8 field_4E;
    u16 field_50;
    u16 field_52;
    u32 driver;
    u16 scale2;
    u16 rotation;
    ScriptCommand* script;
    void (*updateCallback)(struct ScriptActor*);
    u8 scriptFlags;
    u32 param;
    u32 destroyFunc;
    u8 field_70;
    u8 field_71;
    u8 pad72[2];
    u8 field_74;
    u8 pad75[3];
    u8 field_78;
    u8 field_79;
    u8 field_7A;
    u32 field_7C;
    Actor* targetActor;
} ScriptActor;

typedef void (*ScriptActorCallback)(ScriptActor*);

void sub_8030004(ScriptActor* actor);
ScriptActor* sub_804F7AC(ActorList* list);
void sub_804F808(ActorList* list, ScriptActor* actor);
void script_destroyActor(ScriptActor* actor);

void script_updateActor(ScriptActor* actor)
{
    if (actor->waitCounter != 0)
    {
        actor->waitCounter--;
    }
    else if (actor->script != NULL)
    {
        do
        {
            actor->scriptFlags &= ~1;
            sub_8030004(actor);
        } while (actor->scriptFlags & 1);

        if (actor->script == NULL)
            actor->actor.updateFunc = (int)script_destroyActor;
    }

    if (actor->updateCallback != NULL)
    {
        if (actor->scriptFlags & 2)
        {
            actor->updateCallback(actor);
            actor->scriptFlags &= ~2;
        }
        else
        {
            actor->updateCallback(actor);
        }
    }
}

static inline void script_setScale(ScriptActor* actor, u16 scale)
{
    actor->scale2 = scale;
}

ScriptActor* script_spawnActor(ScriptActorCallback initCallback, ScriptCommand* script, ScriptActorCallback updateCallback)
{
    ScriptActor* actor = sub_804F7AC(&scene_getState()->raceState.freeScriptActors);
    if (actor != NULL)
    {
        actor->waitCounter = 0;
        actor->script = script;
        actor->updateCallback = updateCallback;
        actor->scriptFlags = 2;
        actor->actor.updateFunc = (int)script_updateActor;
        script_setScale(actor, 0x100);
        if (initCallback != NULL)
            initCallback(actor);
    }
    return actor;
}

void script_setDrawScaleFromParam(ScriptActor* actor)
{
    actor->actor.drawScale = actor->param;
}

void script_setTargetPosZFromParam(ScriptActor* actor)
{
    int value = actor->param;
    actor->targetActor->posZ = value;
}

void script_noopCallback(void)
{
}

void script_destroyActor(ScriptActor* actor)
{
    sub_804F808(&scene_getState()->raceState.freeScriptActors, actor);
}
