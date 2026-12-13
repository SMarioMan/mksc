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
#define REG_SIODATA32 (*(volatile uint32_t*)0x04000120)
#define REG_SIOCNT    (*(volatile uint16_t*)0x04000128)
#define REG_RCNT      (*(volatile uint16_t*)0x04000134)
#define VRAM_MODE3    ((volatile uint16_t*)0x06000000)

/* Match src/ringLink.c Normal-32 256 kHz Ring Link constants */
#define RING_SLAVE_IDLE   0x1000
#define RING_SLAVE_START  0x1080
#define RING_MASTER_START 0x1081

#define PKT_DISCOVER  1
#define PKT_ANNOUNCE  2
#define PKT_READY     7
#define PKT_BOOT_META 8
#define PKT_BOOT_DATA 9
#define PKT_BOOT_DONE 10

#define BOOT_PAYLOAD_DST ((volatile uint8_t*)0x02004000)

typedef struct {
    uint32_t magic;        /* 0x52494E47 'RING' */
    uint32_t state;        /* 1=waiting_ring, 2=discovered, 3=announced, 4=payload_ready */
    uint32_t nodeId;       /* 1..7 assigned by DISCOVER */
    uint32_t consoleCount; /* 2..8 announced by host */
    uint32_t packetsRx;
    uint32_t payloadBytes; /* bytes received via Ring Broadcast */
    uint32_t payloadCrc;   /* running checksum verified by PKT_BOOT_DONE */
} RingBootStatus;

#define BOOT_STATUS ((volatile RingBootStatus*)0x03007E00)

static uint8_t crc8_top24(uint32_t word)
{
    uint8_t crc = 0;
    int b, i;
    for (b = 24; b >= 8; b -= 8)
    {
        crc ^= (uint8_t)((word >> b) & 0xFF);
        for (i = 0; i < 8; i++)
            crc = (crc & 0x80) ? (uint8_t)((crc << 1) ^ 0x07) : (uint8_t)(crc << 1);
    }
    return crc;
}

static uint32_t make_packet(uint32_t type, uint32_t node, uint32_t seq, uint32_t payload)
{
    uint32_t w = (type << 28) | ((node & 7) << 25) | ((seq & 15) << 21) | ((payload & 8191) << 8);
    return w | crc8_top24(w);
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
    uint32_t outgoing = 0;
    uint32_t rxPos = 0, rxLen = 0, rxSum = 0;

    REG_DISPCNT = 0x0403; /* Mode 3, BG2 */
    fill_screen(0x3482, 0x03E0); /* Deep blue bg, bright green ready bar */

    BOOT_STATUS->magic = 0x52494E47;
    BOOT_STATUS->state = 1;
    BOOT_STATUS->nodeId = 0xFF;
    BOOT_STATUS->consoleCount = 0;
    BOOT_STATUS->packetsRx = 0;
    BOOT_STATUS->payloadBytes = 0;
    BOOT_STATUS->payloadCrc = 0;

    /* Enter Normal-32 passive Ring Link slave mode (only P1 clocks the ring). */
    REG_RCNT = 0;
    REG_SIOCNT = RING_SLAVE_IDLE;

    for (;;)
    {
        uint32_t w, type, payload;
        REG_SIODATA32 = outgoing;
        outgoing = 0;
        REG_SIOCNT = RING_SLAVE_START;
        while (REG_SIOCNT & 0x80) {}
        w = REG_SIODATA32;
        REG_SIOCNT = RING_SLAVE_IDLE;

        if (!w || w == 0xFFFFFFFF) continue;
        if (crc8_top24(w) != (uint8_t)(w & 0xFF)) continue;

        BOOT_STATUS->packetsRx++;
        type = w >> 28;
        payload = (w >> 8) & 8191;

        if (type == PKT_DISCOVER && payload >= 1 && payload < 16)
        {
            BOOT_STATUS->nodeId = payload;
            BOOT_STATUS->state = 2;
            outgoing = make_packet(PKT_DISCOVER, 0, 0, payload + 1);
        }
        else if (type == PKT_ANNOUNCE && payload >= 2 && payload <= 16)
        {
            BOOT_STATUS->consoleCount = payload;
            BOOT_STATUS->state = 3;
            outgoing = w;
        }
        else if (type == PKT_BOOT_META)
        {
            rxLen = payload;
            rxPos = 0;
            rxSum = 0;
            outgoing = w;
        }
        else if (type == PKT_BOOT_DATA)
        {
            if (rxPos < rxLen && rxPos < 0x38000)
            {
                uint8_t b = (uint8_t)(payload & 0xFF);
                BOOT_PAYLOAD_DST[rxPos++] = b;
                rxSum = (rxSum + b) & 0x1FFF;
                BOOT_STATUS->payloadBytes = rxPos;
            }
            outgoing = w;
        }
        else if (type == PKT_BOOT_DONE)
        {
            BOOT_STATUS->payloadCrc = rxSum;
            if (rxPos == rxLen && rxSum == payload)
                BOOT_STATUS->state = 4;
            outgoing = w;
        }
        else if (type == PKT_READY)
        {
            outgoing = w;
        }
    }
}
