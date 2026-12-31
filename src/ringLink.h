#pragma once
#ifdef MKSC_RING
#define RING_MAX_PLAYERS 8
#define RING_OPTION_ID 6
#define RING_OPTIONS_ID 7
void ring_initCode(void);
void ring_allocateSpriteQueue(void);
bool32 ring_main(void);
bool32 ringOptions_main(void);
u32 ring_titlePixel(const u16* data, int x, int y);
void ringOptions_initTitleOption(void);
void ringOptions_drawTitleOption(int y, bool32 selected);
bool32 ring_active(void);
bool32 ring_sharedAudioEnabled(void);
bool32 ring_isInRace(void);
bool32 ring_isMapDisplay(void);
void ring_queueGraphics(void);
void ring_newVideoFrame(void);
bool32 ring_canPublishGraphics(void);
bool32 ring_canPublishLateGraphics(void);
void ring_graphicsPublished(void);
void ring_pollUartInVblank(void);
void ring_publishIdentityPalette(void);
void ring_publishNativeMenuPalette(void);
void ring_restoreIdentityTiles(void);
u32 ring_identityPublicationCost(void);
void ring_prepareIdentityGraphics(void);
void ring_beginIdentityPublication(void);
bool32 ring_showRaceIdentity(void);
u32 ring_identityWanted(void);
void ring_waitGraphics(void);
void ring_stop(void);
void ring_serviceAudio(void);
void ring_serviceRenderAudio(void);
void ring_vcountPrefetch(void);
void ring_profileRender(void);
void ring_nativeMenuFrame(void);
void ring_restoreNativeMenuKeys(void);
extern u32 ring_frameTiming[5];
bool32 ring_exchange(void);
bool32 ring_checkRoundEnd(void);
bool32 ring_finishRace(void);
bool32 ring_preserveRaceDisplay(void);
void ring_drawTitleOption(int y, bool32 selected);
void ring_initTitleOption(void);
#endif

#ifdef MKSC_RING
extern u32 ring_graphicsOverruns;
#endif
