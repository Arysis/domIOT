/*
 * domiot-rp2040: the 64-bit timer that counts microseconds, and the watchdog.
 * License: GPL-3.0-or-later, see rp2040.h.
 */

#include <string.h>

#include "rp2040.h"

#define ALARMS 4

static struct {
    int64_t offset;            /* its time less the virtual clock's, in us */
    u32 high;                  /* latched when the low half is read */
    u32 targets[ALARMS];
    Timer alarms[ALARMS];
    u32 raised, enabled, forced;
} t;

static struct {
    u32 control, load, reason, scratch[8], tick;
    int64_t since;
    Timer bite;
} dog;

/* --- The timer ----------------------------------------------------------------------------- */

static u64 micros(void)
{
    return now_ns() / 1000 + t.offset;
}

static void interrupts(void)
{
    for (int i = 0; i < ALARMS; i++) {
        irq_line(IRQ_TIMER0 + i, ((t.raised & t.enabled) | t.forced) >> i & 1);
    }
}

static void on_alarm(void *arg)
{
    t.raised |= 1u << (int)(intptr_t)arg;
    interrupts();
}

u32 timer_read(u32 offset)
{
    u32 armed = 0;

    switch (offset) {
    case 0x08:
        return t.high;
    case 0x0C:
        t.high = micros() >> 32;
        return (u32)micros();
    case 0x10 ... 0x1C:
        return t.targets[(offset - 0x10) / 4];
    case 0x20:
        for (int i = 0; i < ALARMS; i++) {
            armed |= (u32)t.alarms[i].armed << i;
        }
        return armed;
    case 0x24:
        return micros() >> 32;
    case 0x28:
        return (u32)micros();
    case 0x34:
        return t.raised;
    case 0x38:
        return t.enabled;
    case 0x3C:
        return t.forced;
    case 0x40:
        return (t.raised & t.enabled) | t.forced;
    }
    return 0;
}

void timer_write(u32 offset, u32 value, u32 raw)
{
    int i = (offset - 0x10) / 4;

    switch (offset) {
    case 0x10 ... 0x1C:
        t.targets[i] = value;
        t.alarms[i].fire = on_alarm;
        t.alarms[i].arg = (void *)(intptr_t)i;
        /* When the low half of the time is the target: up to 72 minutes away */
        timer_set(&t.alarms[i], (int64_t)(micros() + (u32)(value - (u32)micros()) - t.offset) * 1000);
        break;
    case 0x20:
        for (i = 0; i < ALARMS; i++) {
            if (raw >> i & 1) {
                timer_stop(&t.alarms[i]);
            }
        }
        break;
    case 0x34:
        t.raised &= ~raw;
        break;
    case 0x38:
        t.enabled = value & 15;
        break;
    case 0x3C:
        t.forced = value & 15;
        break;
    }
    interrupts();
}

/* --- The watchdog ----------------------------------------------------------------------------- */

static void on_bite(void *arg)
{
    dog.reason = 1;
    chip_reset();
}

/* It counts down twice a microsecond (RP2040-E1) */
static void feed(void)
{
    if (dog.control >> 30 & 1) {
        dog.bite.fire = on_bite;
        timer_set(&dog.bite, dog.since + (int64_t)dog.load * 500);
    } else {
        timer_stop(&dog.bite);
    }
}

u32 watchdog_read(u32 offset)
{
    int64_t left = (int64_t)dog.load - (now_ns() - dog.since) / 500;

    switch (offset) {
    case 0x00:
        return dog.control | (dog.control >> 30 & 1 && left > 0 ? left : 0);
    case 0x08:
        return dog.reason;
    case 0x0C ... 0x28:
        return dog.scratch[(offset - 0x0C) / 4];
    case 0x2C:
        return dog.tick | (dog.tick & 0x200) << 1;
    }
    return 0;
}

void watchdog_write(u32 offset, u32 value)
{
    switch (offset) {
    case 0x00:
        if (value >> 31) {
            dog.reason = 2;
            chip_reset();
            return;
        }
        if ((value ^ dog.control) >> 30 & 1) {
            dog.since = now_ns();
        }
        dog.control = value & 0x47000000;
        feed();
        break;
    case 0x04:
        dog.load = value & 0xFFFFFF;
        dog.since = now_ns();
        feed();
        break;
    case 0x0C ... 0x28:
        dog.scratch[(offset - 0x0C) / 4] = value;
        break;
    case 0x2C:
        dog.tick = value & 0x3FF;
        break;
    }
}

/* A restart keeps the watchdog's notes: they say why the chip restarted */
void timers_reset(bool all)
{
    for (int i = 0; i < ALARMS; i++) {
        timer_stop(&t.alarms[i]);
    }
    t.raised = t.enabled = t.forced = 0;
    t.offset = -(now_ns() / 1000);
    interrupts();
    if (all) {
        timer_stop(&dog.bite);
        dog.control = 0x07000000;
        dog.load = 0;
    }
}
