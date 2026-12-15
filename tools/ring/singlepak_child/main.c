#include <stdint.h>

typedef uint8_t  u8;
typedef uint16_t u16;
typedef uint32_t u32;
typedef volatile uint16_t vu16;
typedef volatile uint32_t vu32;

#define REG_KEYINPUT  (*(vu16*)0x04000130)
#define BG0_MAP       ((vu16*)0x06002000)

#define KEY_A      0x0001u
#define KEY_B      0x0002u
#define KEY_START  0x0008u
#define KEY_RIGHT  0x0010u
#define KEY_LEFT   0x0020u
#define KEY_UP     0x0040u
#define KEY_DOWN   0x0080u

#define MB_LOCAL_ID     (*(volatile u8*)0x020020C5)
#define MB_PLAYER_COUNT (*(volatile u8*)0x020020C8)
#define MB_CUR_PHASE    (*(volatile u8*)0x03002D58)
#define MB_LINK_STATUS  (*(vu32*)0x03002D5C)
#define MB_XFER_ADDR    (*(vu32*)0x03002FE0)
#define MB_XFER_PROG    (*(vu32*)0x03002FE4)

#define HOST_BUILD_BUNDLE_FN (*(void (**)(const u8*, u32))0x02037854)

#define mb_stampPlayerBadge ((void (*)(void))0x02004639)
#define mb_loadLocalBgPal   ((void (*)(void))0x02004691)
#define mb_loadCourseAndSky ((void (*)(u32))0x02004579)
#define mb_CpuSet           ((void (*)(const void*, void*, u32))0x020213ED)

typedef struct {
    u8  active;
    u8  locked;
    u8  cursor;
    u8  flags; /* bit0 = bundleBuilt, bit1 = unpackedPhase0 */
    u8  taken; /* bitmask of chars locked by other players */
    u8  pad;
    u16 prevKeys;
    u8  selected[4];
} MbPickerState;

#define MB_PICKER ((MbPickerState*)0x02000550)
#define PICKER_MAGIC 0x5Au

#define T(c) ((u8)((c) - 'A' + 2))
#define SP   1u

static const u8 sCharNames[8][6] = {
    { T('M'), T('A'), T('R'), T('I'), T('O'), SP     }, /* 0: Mario */
    { T('L'), T('U'), T('I'), T('G'), T('I'), SP     }, /* 1: Luigi */
    { T('B'), T('O'), T('W'), T('S'), T('E'), T('R') }, /* 2: Bowser */
    { T('P'), T('E'), T('A'), T('C'), T('H'), SP     }, /* 3: Peach */
    { T('D'), T('K'), SP,     SP,     SP,     SP     }, /* 4: DK */
    { T('W'), T('A'), T('R'), T('I'), T('O'), SP     }, /* 5: Wario */
    { T('T'), T('O'), T('A'), T('D'), SP,     SP     }, /* 6: Toad */
    { T('Y'), T('O'), T('S'), T('H'), T('I'), SP     }, /* 7: Yoshi */
};

static const u8 sTitlePick[11] = {
    T('P'), T('I'), T('C'), T('K'), SP,
    T('D'), T('R'), T('I'), T('V'), T('E'), T('R')
};

__attribute__((noinline))
static u8 stepFreeChar(u8 cur, int dir, u32 taken)
{
    u32 k;
    for (k = 0; k < 8; k++)
    {
        cur = (u8)((cur + dir) & 7);
        if (!(taken & (1u << cur))) return cur;
    }
    return cur;
}

void mb_onEnterState30(void)
{
    MbPickerState* st = MB_PICKER;
    vu16* bg = BG0_MAP;
    u32 i;

    mb_stampPlayerBadge();

    for (i = 0; i < 26; i++)
    {
        bg[11 * 32 + 2 + i] = bg[10 * 32 + 2 + i];
        bg[10 * 32 + 2 + i] = bg[8 * 32 + 2 + i];
        if (i < 24)
        {
            bg[7 * 32 + 3 + i] = SP;
            bg[9 * 32 + 3 + i] = SP;
        }
        if (i < 20)
            bg[2 * 32 + 5 + i] = (i < 11) ? sTitlePick[i] : SP;
    }

    *(u32*)st = 1u | ((u32)(MB_LOCAL_ID & 3u) << 16);
    st->taken = 0;
    st->prevKeys = (u16)((~REG_KEYINPUT) & 0x3FFu);
    MB_CUR_PHASE = 0;
}

void mb_pickerTick(u8* r6, u32 post)
{
    MbPickerState* st = MB_PICKER;
    u8* tx = r6 + 0x4B4;
    const u8* rxBuf = tx + 8;
    u8* ctrl = tx + 0x2C;
    u32 localId = MB_LOCAL_ID & 3u;
    u32 pCount = MB_PLAYER_COUNT;
    u32 linkOk = (MB_LINK_STATUS & 0x10u) != 0;

    if (!post)
    {
        if (st->active)
        {
            u32 taken = st->taken;
            u16 keys = (u16)((~REG_KEYINPUT) & 0x3FFu);
            u16 trig = (u16)(keys & ~st->prevKeys);
            st->prevKeys = keys;

            if (!st->locked)
            {
                int dir = (taken & (1u << st->cursor)) ? 1 :
                          (trig & (KEY_RIGHT | KEY_DOWN)) ? 1 :
                          (trig & (KEY_LEFT | KEY_UP)) ? -1 : 0;
                if (dir)
                    st->cursor = stepFreeChar(st->cursor, dir, taken);
                else if ((trig & (KEY_A | KEY_START)) && !(taken & (1u << st->cursor)))
                    st->locked = 1;
            }
            else if (trig & KEY_B)
            {
                st->locked = 0;
            }

            tx[0] = PICKER_MAGIC;
            tx[1] = (u8)(st->cursor | (st->locked << 7));
            ctrl[0] = 0;
        }
        else if (ctrl[1] && linkOk)
        {
            if (st->flags < 2)
                st->flags++;
            else
                ctrl[0] = 1;
        }
        else
        {
            st->flags = 0;
        }
        return;
    }

    if (st->active && rxBuf[5] == 0)
    {
        u32 i, lockedMask = 0, otherTaken = 0, allReady = linkOk;

        for (i = 0; i < pCount; i++)
        {
            vu16* row = BG0_MAP + (7u + i) * 32u + 5u;
            u8 valid = (rxBuf[i * 8] == PICKER_MAGIC);
            u8 val = valid ? rxBuf[i * 8 + 1] : (u8)i;
            u8 ch = (u8)(val & 7u);
            u8 lck = (u8)(valid ? (val >> 7) : 0u);
            u32 c;

            if (i != localId && lck)
                otherTaken |= 1u << ch;

            if (st->locked && i < localId && lck && ch == st->cursor)
                st->locked = 0;

            if (i == localId)
            {
                row[0] = T('Y'); row[1] = T('O'); row[2] = T('U');
            }
            else
            {
                row[0] = T('P'); row[1] = (u16)(T('A') + i);
            }
            for (c = 0; c < 6; c++) row[5 + c] = sCharNames[ch][c];
            if (lck) { row[13] = T('O'); row[14] = T('K'); }
            else     { row[13] = SP;     row[14] = SP;     }

            if (!valid || !lck || (lockedMask & (1u << ch)))
                allReady = 0;
            else
            {
                lockedMask |= 1u << ch;
                st->selected[i] = ch;
            }
        }
        st->taken = (u8)otherTaken;

        if (allReady)
        {
            if (localId == 0)
                HOST_BUILD_BUNDLE_FN(st->selected, pCount);
            st->active = 0;
            st->flags = 0;
            MB_XFER_ADDR = 0x02037800u;
        }
        return;
    }
    st->active = 0;

    {
        u8 rxPhase = rxBuf[5];
        u8* xferBase = (u8*)0x02037800u;
        if (MB_CUR_PHASE != rxPhase)
        {
            MB_CUR_PHASE = rxPhase;
            MB_XFER_PROG = 0;
            st->flags = 0;
            if (rxPhase == 1)
            {
                mb_CpuSet(xferBase + 0x100,  (void*)0x06014000u, 0x04001000u);
                mb_CpuSet(xferBase + 0x4100, (void*)0x0202A0ECu, 64u);
                mb_CpuSet(xferBase + 0x4100, (void*)0x05000300u, 64u);
                mb_CpuSet(xferBase + 0x4180, (void*)0x02000400u, 168u);
                mb_loadLocalBgPal();
                if (localId == 0)
                    mb_loadCourseAndSky(*(const u32*)(r6 + 0x4A0));
            }
        }
        MB_XFER_ADDR = (u32)(xferBase + ((rxPhase == 2) ? 0x4400u : 0u));
    }
}
