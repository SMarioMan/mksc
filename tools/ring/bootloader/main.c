/* Resident Ring Bootloader (GBA Multiboot EWRAM image, ~1 KiB).
 *
 * Sent automatically via GBA BIOS SWI 0x25 (MultiBoot) from P1's Ring Link
 * screen when cartless GBAs are detected on a conventional AGB-005 link cable.
 * Stays resident in EWRAM across cable swaps so up to 7 cartless GBAs can be
 * wave-booted on conventional cables and then plugged into a Ring Link cable.
 */
#include <stdint.h>

#define REG_DISPCNT   (*(volatile uint16_t*)0x04000000)
#define REG_VCOUNT    (*(volatile uint16_t*)0x04000006)
#define REG_SIOCNT    (*(volatile uint16_t*)0x04000128)
#define REG_SIODATA8  (*(volatile uint8_t*)0x0400012A)
#define REG_RCNT      (*(volatile uint16_t*)0x04000134)
#define VRAM_MODE3    ((volatile uint16_t*)0x06000000)

/* Match src/ringLink.c Hardware UART 115,200 bps (8N1, 4B FIFO, TX+RX, no CTS) */
#define RING_UART_CONTROL   0x3D83u
#define RING_UART_TX_FULL   0x0010u
#define RING_UART_RX_EMPTY  0x0020u

#define PKT_DISCOVER  1u
#define PKT_ANNOUNCE  2u
#define PKT_READY     6u

typedef struct {
    uint32_t magic;        /* 0x52494E47 'RING' */
    uint32_t state;        /* 1=waiting_ring, 2=discovered, 3=announced, 4=payload_ready */
    uint32_t nodeId;       /* 1..7 assigned by DISCOVER */
    uint32_t consoleCount; /* 2..16 announced by host */
    uint32_t packetsRx;
    uint32_t payloadBytes; /* reserved for future broadcast payload */
    uint32_t payloadCrc;
} RingBootStatus;

#define BOOT_STATUS ((volatile RingBootStatus*)0x03007E00)

/* CRC-7/0x45 (x^7 + x^6 + x^2 + 1), init 0x7F, xorout 0x55 over 21 data bits. */
static uint8_t crc7_top21(uint32_t word)
{
    uint32_t data = word >> 11;
    uint32_t c = 0x7Fu;
    int bit;
    for (bit = 20; bit >= 0; bit--)
    {
        if ((((data >> bit) ^ (c >> 6)) & 1u) != 0)
            c = ((c << 1) & 0x7Fu) ^ 0x45u;
        else
            c = (c << 1) & 0x7Fu;
    }
    return (uint8_t)(c ^ 0x55u);
}

static uint32_t make_packet(uint32_t type, uint32_t node, uint32_t seq, uint32_t payload)
{
    uint32_t w = ((type & 7u) << 29) | ((node & 7u) << 26) | ((seq & 3u) << 24) | ((payload & 0x1FFFu) << 11);
    return w | ((uint32_t)crc7_top21(w) << 4);
}

static void uart_send_word(uint32_t w)
{
    uint8_t b[4];
    int i;
    b[0] = (uint8_t)(0x80u | ((w >> 25) & 0x7Fu));
    b[1] = (uint8_t)((w >> 18) & 0x7Fu);
    b[2] = (uint8_t)((w >> 11) & 0x7Fu);
    b[3] = (uint8_t)((w >> 4) & 0x7Fu);
    for (i = 0; i < 4; i++)
    {
        while (REG_SIOCNT & RING_UART_TX_FULL) {}
        REG_SIODATA8 = b[i];
    }
}

static void fill_screen(uint16_t bg, uint16_t bar)
{
    uint32_t i;
    for (i = 0; i < 240 * 160; i++)
        VRAM_MODE3[i] = bg;
    for (i = 240 * 70; i < 240 * 90; i++)
        VRAM_MODE3[i] = bar;
}

void ringBootMain(void)
{
    uint32_t rxWord = 0;
    uint32_t rxState = 0;
    int i;

    REG_DISPCNT = 0x0403; /* Mode 3, BG2 */
    fill_screen(0x3482, 0x03E0); /* Deep blue bg, bright green ready bar */

    BOOT_STATUS->magic = 0x52494E47;
    BOOT_STATUS->state = 1;
    BOOT_STATUS->nodeId = 0xFF;
    BOOT_STATUS->consoleCount = 0;
    BOOT_STATUS->packetsRx = 0;
    BOOT_STATUS->payloadBytes = 0;
    BOOT_STATUS->payloadCrc = 0;

    /* Enter Hardware UART 115,200 bps Ring Link mode (point-to-point SO->SI). */
    REG_RCNT = 0;
    REG_SIOCNT = RING_UART_CONTROL;
    for (i = 0; i < 8 && !(REG_SIOCNT & RING_UART_RX_EMPTY); i++)
        (void)REG_SIODATA8;

    for (;;)
    {
        uint8_t b;
        uint32_t w, type, payload;

        if (REG_SIOCNT & RING_UART_RX_EMPTY)
            continue;
        b = REG_SIODATA8;
        if (b & 0x80u)
        {
            rxWord = (uint32_t)(b & 0x7Fu) << 25;
            rxState = 1;
            continue;
        }
        if (rxState == 1) { rxWord |= (uint32_t)b << 18; rxState = 2; continue; }
        if (rxState == 2) { rxWord |= (uint32_t)b << 11; rxState = 3; continue; }
        if (rxState != 3) continue;

        w = rxWord | ((uint32_t)b << 4);
        rxState = 0;
        if (crc7_top21(w) != (uint8_t)((w >> 4) & 0x7Fu))
            continue;

        BOOT_STATUS->packetsRx++;
        type = w >> 29;
        payload = (w >> 11) & 0x1FFFu;

        if (type == PKT_DISCOVER && payload >= 1 && payload < 16)
        {
            BOOT_STATUS->nodeId = payload;
            BOOT_STATUS->state = 2;
            uart_send_word(make_packet(PKT_DISCOVER, 0, 0, payload + 1));
        }
        else if (type == PKT_ANNOUNCE && payload >= 2 && payload <= 16)
        {
            BOOT_STATUS->consoleCount = payload;
            BOOT_STATUS->state = 3;
            uart_send_word(w);
        }
        else if (type == PKT_READY)
        {
            uart_send_word(w);
        }
    }
}
