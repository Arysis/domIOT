/*
 * domiot-rp2040: the twelve channels that copy memory by themselves (DMA).
 * License: GPL-3.0-or-later, see rp2040.h.
 *
 * A transfer goes when its peripheral is ready, in no time.
 */

#include <string.h>

#include "rp2040.h"

#define CHANNELS 12
#define BUSY (1u << 24)
#define AT_ONCE 0x10000            /* transfers before the processors get a turn */

static struct {
    u32 from, to, count, reload, control;
} channels[CHANNELS];

static u32 raised, enables[2], forces[2], paces[4], sniff_control, sniff;
static Timer again[4], more;
static bool running;

static void interrupts(void)
{
    for (int i = 0; i < 2; i++) {
        irq_line(IRQ_DMA0 + i, (raised & enables[i]) | forces[i]);
    }
}

static void start(int n)
{
    if (channels[n].control & 1 && !(channels[n].control & BUSY)) {
        channels[n].count = channels[n].reload;
        channels[n].control |= BUSY;
    }
}

static u32 next_address(u32 addr, int size, u32 ring)
{
    return ring ? (addr & ~(ring - 1)) | ((addr + size) & (ring - 1)) : addr + size;
}

/* The checksum of what goes by: CRC-32, CRC-16 (as they are, or reversed), parity, sum */
static void sniffed(u32 v, int size)
{
    int how = sniff_control >> 5 & 15;

    if (how == 15) {
        sniff += v;
        return;
    }
    if (how == 14) {
        sniff ^= __builtin_parity(v);
        return;
    }
    for (int i = 0; i < size; i++) {
        u32 byte = v >> 8 * i & 0xFF;

        for (int bit = 0; bit < 8; bit++) {
            u32 in = byte >> (how & 1 ? bit : 7 - bit) & 1;

            if (how < 2) {
                sniff = sniff << 1 ^ ((sniff >> 31 ^ in) & 1 ? 0x04C11DB7 : 0);
            } else {
                sniff = (sniff << 1 ^ ((sniff >> 15 ^ in) & 1 ? 0x1021 : 0)) & 0xFFFF;
            }
        }
    }
}

static void transfer(int n)
{
    u32 control = channels[n].control, from = channels[n].from, to = channels[n].to, v;
    int size = 1 << (control >> 2 & 3), bits = control >> 6 & 15;
    u32 ring = bits ? 1u << bits : 0;

    if (size == 1) {
        v = read8(from);
        write8(to, v);
    } else if (size == 2) {
        v = read16(from);
        v = control >> 22 & 1 ? __builtin_bswap16(v) : v;
        write16(to, v);
    } else {
        v = read32(from);
        v = control >> 22 & 1 ? __builtin_bswap32(v) : v;
        write32(to, v);
    }
    if (control >> 23 & 1 && sniff_control & 1 && (int)(sniff_control >> 1 & 15) == n) {
        sniffed(v, size);
    }
    if (control >> 4 & 1) {
        channels[n].from = next_address(from, size, control >> 10 & 1 ? 0 : ring);
    }
    if (control >> 5 & 1) {
        channels[n].to = next_address(to, size, control >> 10 & 1 ? ring : 0);
    }
    if (!--channels[n].count) {
        int next = control >> 11 & 15;

        channels[n].control &= ~BUSY;
        if (!(control >> 21 & 1)) {
            raised |= 1u << n;
        }
        if (next != n && next < CHANNELS) {
            start(next);
        }
        interrupts();
    }
}

static void on_pace(void *arg)
{
    int pace = (int)(intptr_t)arg;

    for (int n = 0; n < CHANNELS; n++) {
        if (channels[n].control & BUSY && (channels[n].control >> 15 & 63) == 0x3Bu + pace) {
            transfer(n);
        }
    }
    dma_run();
}

static void on_more(void *arg)
{
    dma_run();
}

static void later(int pace)
{
    double x = paces[pace] >> 16, y = paces[pace] & 0xFFFF;

    if (!again[pace].armed && x && y) {
        again[pace].fire = on_pace;
        again[pace].arg = (void *)(intptr_t)pace;
        timer_set(&again[pace], now_ns() + 1 + (int64_t)(y / x * 1e9 / clock_hz()));
    }
}

void dma_run(void)
{
    int left = AT_ONCE;
    bool moved = true;

    if (running) {
        return;                    /* a transfer made its own peripheral ready: the loop below sees it */
    }
    running = true;
    while (moved && left > 0) {
        moved = false;
        for (int n = 0; n < CHANNELS; n++) {
            while (channels[n].control & BUSY && channels[n].control & 1 && left > 0) {
                int request = channels[n].control >> 15 & 63;

                if (!channels[n].count) {
                    channels[n].control &= ~BUSY;
                    break;
                }
                if (request >= 0x3B && request < 0x3F) {
                    later(request - 0x3B);
                    break;
                }
                if (request != 0x3F && !dreq_ready(request)) {
                    break;
                }
                transfer(n);
                moved = true;
                left--;
            }
        }
    }
    running = false;
    if (left <= 0) {
        more.fire = on_more;       /* an endless chain: the processors go on meanwhile */
        timer_set(&more, now_ns() + 10 * US);
    }
}

u32 dma_read(u32 offset)
{
    int n = offset / 0x40;
    /* The same four registers in four orders: from, to, count, control */
    static const uint8_t orders[4][4] = { { 0, 1, 2, 3 }, { 3, 0, 1, 2 }, { 3, 2, 0, 1 }, { 3, 1, 2, 0 } };

    if (n < CHANNELS) {
        switch (orders[offset >> 4 & 3][offset >> 2 & 3]) {
        case 0:
            return channels[n].from;
        case 1:
            return channels[n].to;
        case 2:
            return channels[n].count;
        default:
            return channels[n].control;
        }
    }
    switch (offset) {
    case 0x400:
        return raised;
    case 0x404:
    case 0x414:
        return enables[offset == 0x414];
    case 0x408:
    case 0x418:
        return forces[offset == 0x418];
    case 0x40C:
    case 0x41C:
        return (raised & enables[offset == 0x41C]) | forces[offset == 0x41C];
    case 0x420 ... 0x42C:
        return paces[(offset - 0x420) / 4];
    case 0x434:
        return sniff_control;
    case 0x438:
        return sniff;
    case 0x448:
        return CHANNELS;
    }
    return 0;
}

static void channel_write(int n, u32 offset, u32 v)
{
    static const uint8_t orders[4][4] = { { 0, 1, 2, 3 }, { 3, 0, 1, 2 }, { 3, 2, 0, 1 }, { 3, 1, 2, 0 } };

    switch (orders[offset >> 4 & 3][offset >> 2 & 3]) {
    case 0:
        channels[n].from = v;
        break;
    case 1:
        channels[n].to = v;
        break;
    case 2:
        channels[n].reload = v;
        break;
    default:
        channels[n].control = (channels[n].control & BUSY) | (v & 0xFFFFFF);
    }
    if ((offset >> 2 & 3) == 3) {  /* the last of each order starts the channel */
        if (v) {
            start(n);
        } else if (channels[n].control >> 21 & 1) {
            raised |= 1u << n;
        }
    }
}

void dma_write(u32 offset, u32 value, u32 raw)
{
    if (offset / 0x40 < CHANNELS) {
        channel_write(offset / 0x40, offset, value);
    }
    switch (offset) {
    case 0x400:
    case 0x40C:
    case 0x41C:
        raised &= ~raw;
        break;
    case 0x404:
    case 0x414:
        enables[offset == 0x414] = value & 0xFFFF;
        break;
    case 0x408:
    case 0x418:
        forces[offset == 0x418] = value & 0xFFFF;
        break;
    case 0x420 ... 0x42C:
        paces[(offset - 0x420) / 4] = value;
        break;
    case 0x430:
        for (int n = 0; n < CHANNELS; n++) {
            if (value >> n & 1) {
                start(n);
            }
        }
        break;
    case 0x434:
        sniff_control = value;
        break;
    case 0x438:
        sniff = value;
        break;
    case 0x444:
        for (int n = 0; n < CHANNELS; n++) {
            if (value >> n & 1) {
                channels[n].control &= ~BUSY;
            }
        }
        break;
    }
    interrupts();
    dma_run();
}

void dma_reset(void)
{
    memset(channels, 0, sizeof(channels));
    for (int n = 0; n < CHANNELS; n++) {
        channels[n].control = n << 11;
    }
    for (int i = 0; i < 4; i++) {
        timer_stop(&again[i]);
    }
    timer_stop(&more);
    raised = enables[0] = enables[1] = forces[0] = forces[1] = sniff_control = 0;
    memset(paces, 0, sizeof(paces));
    interrupts();
}
