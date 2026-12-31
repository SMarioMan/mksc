#include "common.h"
#include "list.h"
#include "frameHeap.h"
#include "vcount.h"
#ifdef MKSC_RING
#include "libunk/irq.h"
#include "ringLink.h"
#endif

VCountState gVCountState;

static u8 sHeapSpace[0x100];

void vcount_init(void)
{
    REG_DISPSTAT_STRUCT->vcountCmp = 0;
    REG_DISPSTAT_STRUCT->vcountIrq = FALSE;
    gVCountState.curEntry = NULL;
    frmheap_init(&gVCountState.heap, sHeapSpace, sizeof(sHeapSpace));
    list_init(&gVCountState.list);
}

void vcount_reset(void)
{
#ifdef MKSC_RING
    u16 ime = REG_IME;
    REG_IME = 0;
    REG_DISPSTAT_STRUCT->vcountIrq = FALSE;
    REG_DISPSTAT_STRUCT->vcountCmp = 0;
    REG_IF = IRQ_MASK_VCOUNT;
    gVCountState.curEntry = NULL;
    frmheap_reset(&gVCountState.heap);
    list_init(&gVCountState.list);
    REG_IME = ime;
#else
    REG_DISPSTAT_STRUCT->vcountCmp = 0;
    REG_DISPSTAT_STRUCT->vcountIrq = FALSE;
    gVCountState.curEntry = NULL;
    frmheap_reset(&gVCountState.heap);
    list_init(&gVCountState.list);
#endif
}

VCountEntry* vcount_register(int vcount, VCount_fn func)
{
    VCountEntry* result;
    VCountEntry* i;
    VCountEntry* next;
    volatile DispStat* dispstat;
#ifdef MKSC_RING
    u16 ime = REG_IME;
    REG_IME = 0;
#endif

    result = (VCountEntry*)frmheap_calloc(&gVCountState.heap, 1, sizeof(VCountEntry));
    if (result)
    {
        result->vcount = vcount;
        result->func = func;

        i = (VCountEntry*)list_getHead(&gVCountState.list);
        while (1)
        {
            if (i)
            {
                if (i->vcount > vcount)
                {
                    list_insertBefore(&gVCountState.list, &i->link, &result->link);
                    break;
                }
            }
            else
            {
                list_insertTail(&gVCountState.list, &result->link);
                break;
            }
            i = (VCountEntry*)list_getNext(&gVCountState.list, &i->link);
        }

        next = (VCountEntry*)list_getHead(&gVCountState.list);
        dispstat = REG_DISPSTAT_STRUCT;
        gVCountState.curEntry = next;
        dispstat->vcountCmp = next->vcount;
        dispstat->vcountIrq = TRUE;
    }
#ifdef MKSC_RING
    REG_IME = ime;
#endif
    return result;
}

void vcount_unregister(VCountEntry* entry)
{
#ifdef MKSC_RING
    u16 ime = REG_IME;
    REG_IME = 0;
    list_remove(&gVCountState.list, &entry->link);
    if (gVCountState.curEntry == entry)
    {
        VCountEntry* head = (VCountEntry*)list_getHead(&gVCountState.list);
        gVCountState.curEntry = head;
        if (head)
        {
            REG_DISPSTAT_STRUCT->vcountCmp = head->vcount;
            REG_DISPSTAT_STRUCT->vcountIrq = TRUE;
        }
        else
        {
            REG_DISPSTAT_STRUCT->vcountIrq = FALSE;
            REG_IF = IRQ_MASK_VCOUNT;
        }
    }
    REG_IME = ime;
#else
    list_remove(&gVCountState.list, &entry->link);
#endif
}

void vcount_irqHandler(void)
{
    VCountEntry* entry;
    volatile DispStat* dispstat;

    entry = gVCountState.curEntry;
#ifdef MKSC_RING
    if (!entry)
    {
        REG_DISPSTAT_STRUCT->vcountIrq = FALSE;
        return;
    }
#endif
    entry->func();

    entry = (VCountEntry*)list_getNext(&gVCountState.list, &entry->link);
    if (!entry)
        entry = (VCountEntry*)list_getHead(&gVCountState.list);

    dispstat = REG_DISPSTAT_STRUCT;
    gVCountState.curEntry = entry;
#ifdef MKSC_RING
    if (!entry)
    {
        dispstat->vcountIrq = FALSE;
        return;
    }
#endif
    dispstat->vcountCmp = entry->vcount;
    dispstat->vcountIrq = TRUE;
#ifdef MKSC_RING
    ring_vcountPrefetch();
#endif
}