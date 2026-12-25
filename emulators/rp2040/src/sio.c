/*
 * domiot-rp2040: the processors' own block (SIO): pins, dividers, interpolators,
 * spinlocks, and the two mailboxes between the cores. License: GPL-3.0-or-later, see
 * rp2040.h.
 */

#include <string.h>

#include "rp2040.h"

#define MAIL 8

typedef struct {
    u32 letters[MAIL];
    int first, count;
    bool lost, empty_read;
} Mailbox;

typedef struct {
    u32 total[2], base[3], control[2];
} Interpolator;

static struct {
    u32 dividend, divisor, quotient, remainder;
    bool dirty;
    Interpolator interpolators[2];
} own[2];                          /* one of each for each core */

static Mailbox boxes[2];           /* the letters for core 0, and for core 1 */
static u32 locks;
static int launch;                 /* what core 1 has heard of core 0's call */
static u32 launch_vectors, launch_stack;

/* --- The mailboxes, and the start of core 1 --------------------------------------------------- */

static void mail_changed(void)
{
    for (int c = 0; c < 2; c++) {
        irq_line_of(c, IRQ_SIO0 + c, boxes[c].count || boxes[c].lost || boxes[c].empty_read);
    }
}

static void post(int to, u32 v)
{
    Mailbox *b = &boxes[to];

    if (b->count == MAIL) {
        boxes[!to].lost = true;
    } else {
        b->letters[(b->first + b->count++) % MAIL] = v;
    }
    mail_changed();
}

/* Core 1 is out of its reset: its boot ROM says so, then waits for a call */
void core1_released(void)
{
    launch = 0;
    boxes[1].count = 0;
    post(0, 0);
}

/* The call: 0, 0, 1, then the vectors, the stack and the function. Each is repeated back */
static void core1_hears(u32 v)
{
    static const u32 start[] = { 0, 0, 1 };

    if (launch < LEN(start) && v != start[launch]) {
        launch = v == 0;
    } else {
        launch_vectors = launch == 3 ? v : launch_vectors;
        launch_stack = launch == 4 ? v : launch_stack;
        launch++;
    }
    post(0, v);
    cores[0].event = true;
    if (launch == 6) {
        core_start(&cores[1], launch_vectors, launch_stack, v);
        launch = 0;
        limit = 0;
    }
}

static u32 take(int which)
{
    Mailbox *b = &boxes[which];
    u32 v = 0;

    if (b->count) {
        v = b->letters[b->first];
        b->first = (b->first + 1) % MAIL;
        b->count--;
    } else {
        b->empty_read = true;
    }
    mail_changed();
    return v;
}

/* --- The divider --------------------------------------------------------------------------------- */

static void divide(int c, bool with_sign)
{
    u32 a = own[c].dividend, b = own[c].divisor;

    own[c].dirty = true;
    if (!b) {
        own[c].quotient = with_sign && (int32_t)a < 0 ? 1 : 0xFFFFFFFF;
        own[c].remainder = a;
    } else if (with_sign) {
        own[c].quotient = (u32)((int64_t)(int32_t)a / (int32_t)b);
        own[c].remainder = (u32)((int64_t)(int32_t)a % (int32_t)b);
    } else {
        own[c].quotient = a / b;
        own[c].remainder = a % b;
    }
}

/* --- The interpolators (datasheet, 2.3.1.6) ---------------------------------------------------------- */

static u32 lane(const Interpolator *p, int l, bool add_base)
{
    u32 how = p->control[l], from = how >> 16 & 1 ? !l : l;
    u32 shift = how & 31, low = how >> 5 & 31, high = how >> 10 & 31;
    u32 mask = (high == 31 ? 0xFFFFFFFF : (1u << (high + 1)) - 1) & ~((1u << low) - 1);
    u32 v = p->total[from] >> shift & mask;

    if (how >> 15 & 1 && high < 31 && v >> high & 1) {
        v |= ~((1u << (high + 1)) - 1);          /* its sign goes on */
    }
    if (how >> 18 & 1) {
        v = p->total[from];                      /* the raw number is added instead */
    }
    return add_base ? v + p->base[l] : v;
}

static u32 interpolated(int which, Interpolator *p, int result)
{
    u32 one = lane(p, 0, true), two = lane(p, 1, true);

    if (!which && p->control[0] >> 21 & 1) {     /* BLEND: between base 0 and base 1 */
        u32 part = lane(p, 1, false) & 0xFF;
        int64_t a = p->base[0], b = p->base[1];

        if (p->control[1] >> 15 & 1) {
            a = (int32_t)a;
            b = (int32_t)b;
        }
        two = (u32)(a + (((b - a) * part) >> 8));
        one = part;
    } else if (which && p->control[0] >> 22 & 1) {   /* CLAMP: between the two bases */
        one = lane(p, 0, false);
        if (p->control[0] >> 15 & 1) {
            one = (int32_t)one < (int32_t)p->base[0] ? p->base[0]
                : (int32_t)one > (int32_t)p->base[1] ? p->base[1] : one;
        } else {
            one = one < p->base[0] ? p->base[0] : one > p->base[1] ? p->base[1] : one;
        }
    }
    return result == 0 ? one : result == 1 ? two
        : p->base[2] + lane(p, 0, false) + lane(p, 1, false);
}

static u32 interpolator_read(int which, u32 offset)
{
    Interpolator *p = &own[core - cores].interpolators[which];
    u32 v, one, two;

    switch (offset / 4) {
    case 0 ... 1:
        return p->total[offset / 4];
    case 2 ... 4:
        return p->base[offset / 4 - 2];
    case 5 ... 7:                                /* read, and go on */
        v = interpolated(which, p, offset / 4 - 5);
        one = interpolated(which, p, p->control[0] >> 17 & 1);
        two = interpolated(which, p, !(p->control[1] >> 17 & 1));
        p->total[0] = one;
        p->total[1] = two;
        return v;
    case 8 ... 10:
        return interpolated(which, p, offset / 4 - 8);
    case 11 ... 12:
        return p->control[offset / 4 - 11];
    case 13 ... 14:
        return lane(p, offset / 4 - 13, false);
    }
    return 0;
}

static void interpolator_write(int which, u32 offset, u32 v)
{
    Interpolator *p = &own[core - cores].interpolators[which];

    switch (offset / 4) {
    case 0 ... 1:
        p->total[offset / 4] = v;
        break;
    case 2 ... 4:
        p->base[offset / 4 - 2] = v;
        break;
    case 11 ... 12:
        p->control[offset / 4 - 11] = v;
        break;
    case 13 ... 14:
        p->total[offset / 4 - 13] += v;
        break;
    case 15:                                     /* both bases at once, with their signs or not */
        p->base[0] = p->control[0] >> 15 & 1 ? (u32)(int16_t)v : v & 0xFFFF;
        p->base[1] = p->control[1] >> 15 & 1 ? (u32)(int16_t)(v >> 16) : v >> 16;
        break;
    }
}

/* --- The registers --------------------------------------------------------------------------------------- */

u32 sio_read(u32 offset)
{
    int c = core - cores;
    u32 v;

    cycles--;                                    /* the only block that answers in one cycle */
    if (offset >= 0x100 && offset < 0x180) {     /* a spinlock: taken by the first who reads it */
        v = 1u << (offset - 0x100) / 4;
        if (locks & v) {
            return 0;
        }
        locks |= v;
        return v;
    }
    if (offset >= 0x80 && offset < 0x100) {
        return interpolator_read(offset >= 0xC0, offset & 0x3F);
    }
    switch (offset) {
    case 0x00:
        return c;
    case 0x04:
        return pins_in;
    case 0x08:
        return 0x3E;                             /* the flash's pins: the BOOTSEL button is up */
    case 0x10:
        return sio_out;
    case 0x20:
        return sio_oe;
    case 0x50:
        return (boxes[c].count ? 1 : 0) | (boxes[!c].count < MAIL ? 2 : 0) | boxes[c].lost << 2
            | boxes[c].empty_read << 3;
    case 0x58:
        return take(c);
    case 0x5C:
        return locks;
    case 0x60:
    case 0x68:
        return own[c].dividend;
    case 0x64:
    case 0x6C:
        return own[c].divisor;
    case 0x70:
        own[c].dirty = false;
        return own[c].quotient;
    case 0x74:
        return own[c].remainder;
    case 0x78:
        return 1 | own[c].dirty << 1;
    }
    return 0;
}

static u32 changed(u32 now, u32 how, u32 v)      /* plain, set, clear, toggle */
{
    return how == 0 ? v : how == 1 ? now | v : how == 2 ? now & ~v : now ^ v;
}

void sio_write(u32 offset, u32 v)
{
    int c = core - cores;
    u32 before;

    cycles--;
    if (offset >= 0x100 && offset < 0x180) {
        locks &= ~(1u << (offset - 0x100) / 4);
        return;
    }
    if (offset >= 0x80 && offset < 0x100) {
        interpolator_write(offset >= 0xC0, offset & 0x3F, v);
        return;
    }
    switch (offset) {
    case 0x10 ... 0x1C:
        before = sio_out;
        sio_out = changed(sio_out, (offset - 0x10) / 4, v);
        pins_update(before ^ sio_out);
        break;
    case 0x20 ... 0x2C:
        before = sio_oe;
        sio_oe = changed(sio_oe, (offset - 0x20) / 4, v);
        pins_update(before ^ sio_oe);
        break;
    case 0x50:
        boxes[c].lost = boxes[c].empty_read = false;
        mail_changed();
        break;
    case 0x54:
        if (!c && !cores[1].running) {
            core1_hears(v);
        } else {
            post(!c, v);
        }
        break;
    case 0x60:
    case 0x68:
        own[c].dividend = v;
        divide(c, offset & 8);
        break;
    case 0x64:
    case 0x6C:
        own[c].divisor = v;
        divide(c, offset & 8);
        break;
    case 0x70:
        own[c].quotient = v;
        own[c].dirty = true;
        break;
    case 0x74:
        own[c].remainder = v;
        own[c].dirty = true;
        break;
    }
}

void sio_reset(void)
{
    memset(own, 0, sizeof(own));
    memset(boxes, 0, sizeof(boxes));
    locks = 0;
    launch = 0;
}
