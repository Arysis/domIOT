/*
 * domiot-rp2040: the program, the chip's clock and its restarts.
 * License: GPL-3.0-or-later, see rp2040.h.
 *
 *   domiot-rp2040 --port PORT firmware.bin
 */

#include <errno.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "rp2040.h"

#define SLICE 20000                /* cycles between two looks at the rest */
#define PIO_SLICE 64               /* while a state machine runs */
#define CORES_SLICE 100            /* while both cores run */
#define CAREFUL_SLICE 1000         /* while the program may be held */
#define PATIENCE (2500 * US)         /* without the program, before it gets */
#define RESPITE (100 * US)         /* a little time */

const char *const chip_program = "domiot-rp2040";

u64 cycles, limit;

/* --- The clock --------------------------------------------------------------------------------- */

static double hertz = 6.5e6;
static u64 whole_hertz = 6500000;
static u64 base_cycle;             /* a cycle, */
static int64_t base_ns;            /* and its time */
static int64_t alarm_ns = -1;
static u64 alarm_cycle = NEVER;

int64_t now_ns(void)
{
    if (cycles - base_cycle < whole_hertz) {
        return base_ns + (int64_t)((cycles - base_cycle) * 1000000000 / whole_hertz);
    }
    /* Whole seconds, so that nothing is rounded off */
    base_ns += (int64_t)((cycles - base_cycle) / whole_hertz) * 1000000000;
    base_cycle += (cycles - base_cycle) / whole_hertz * whole_hertz;
    return now_ns();
}

void chip_alarm(int64_t at_ns)
{
    int64_t left = at_ns - now_ns();

    alarm_ns = at_ns;
    if (at_ns < 0) {
        alarm_cycle = NEVER;
        return;
    }
    left += now_ns() - base_ns;
    alarm_cycle = left <= 0 ? base_cycle : base_cycle + (u64)(left / 1000000000) * whole_hertz
        + ((u64)(left % 1000000000) * whole_hertz + 999999999) / 1000000000;
    limit = alarm_cycle < limit ? alarm_cycle : limit;
}

double clock_hz(void)
{
    return hertz;
}

void clock_set(double hz)
{
    int64_t now = now_ns();

    if (hz < 1000 || hz == hertz) {
        return;                    /* a source not set up yet: the clock stays as it was */
    }
    base_ns = now;
    base_cycle = cycles;
    hertz = hz;
    whole_hertz = (u64)(hz + 0.5);
    chip_alarm(alarm_ns);
}

void chip_reached(void)
{
    limit = 0;
}

/* --- The chip ------------------------------------------------------------------------------------- */

static bool restart;

void chip_reset(void)
{
    restart = true;                /* once the instruction that asked is over */
    limit = 0;
}

static void start(void)
{
    restart = false;
    core_reset(&cores[0]);
    core_reset(&cores[1]);
    core = &cores[0];
    bus_reset();
    sio_reset();
    dma_reset();
    pio_reset(0);
    pio_reset(1);
    pio_busy = false;
    serial_reset(0x1FFFFFF);
    usb_reset();
    timers_reset(true);
    pins_reset();
    /* The boot ROM would check and run the program's first 256 bytes, that set the flash up */
    core_start(&cores[0], 0x10000100, read32(0x10000100), read32(0x10000104));
}

void chip_says(const char *text)
{
    uart_flush();
    say_part("{\"msg\":\"serial\",\"t\":%lld,\"uart\":0,\"line\":", (long long)now_ns());
    say_string(text, strlen(text));
    say_part(",\"eol\":true}");
    say_end();
}

/*
 * The program itself is held while the computer opens the serial port, which its interrupts
 * see to, so that no line is lost. It may hold what they need: it gets a little time
 * whenever that lasts.
 */
static bool held(const Core *c)
{
    static int64_t since;
    static bool respite;
    static int step;

    if (step != usb_step() || !usb_enumerating()) {
        step = usb_step();
        since = now_ns();
        respite = false;
    } else if (now_ns() - since > (respite ? RESPITE : PATIENCE)) {
        since = now_ns();
        respite = !respite;
    }
    return usb_enumerating() && !respite && !c->exception && !c->masked
        && !((c->pending | c->lines) & c->enabled);
}

static bool can_run(Core *c)
{
    return c->running && !c->dead && !(c == &cores[0] && held(c)) && core_wakes(c);
}

/* Runs a core from now to `end`; true: it did not stop before */
static void run(Core *c, u64 end)
{
    while (cycles < end && can_run(c) && !restart) {
        limit = end < alarm_cycle ? end : alarm_cycle;
        if (cycles >= limit) {
            break;
        }
        core_run(c);
    }
}

int chip_step(void)
{
    u64 from = cycles, end = alarm_cycle, reached;
    bool first = can_run(&cores[0]), second = can_run(&cores[1]);

    if (restart) {
        start();
        return 1;
    }
    if (cycles < end && (first || second)) {
        u64 slice = first && second ? CORES_SLICE : pio_busy ? PIO_SLICE
            : usb_enumerating() ? CAREFUL_SLICE : SLICE;

        end = end < from + slice ? end : from + slice;
        if (first) {
            run(&cores[0], end);
        }
        if (second) {
            u64 one = cycles;

            cycles = first ? from : cycles;
            run(&cores[1], end);
            cycles = cycles > one ? cycles : one;
        }
        core = &cores[0];
        if (pio_busy) {
            pio_run(cycles);
        }
    } else if (cycles < end) {     /* everybody waits: to the next event */
        u64 soon = cycles + whole_hertz / (usb_enumerating() ? 10000 : 1000);

        end = end == NEVER || (usb_enumerating() && end > soon) ? soon : end;
        reached = pio_busy ? pio_run(end) : end;
        cycles = reached > cycles ? reached : cycles;
    }
    if (cycles >= alarm_cycle) {
        timers_run();
    }
    return cycles - from < SLICE ? (int)(cycles - from) / 2 + 1 : SLICE / 2;
}

/* --- The firmware ----------------------------------------------------------------------------------- */

static void load(const char *path)
{
    FILE *f = fopen(path, "rb");
    size_t size;

    if (!f) {
        fprintf(stderr, "domiot-rp2040: cannot read %s: %s\n", path, strerror(errno));
        exit(1);
    }
    memset(flash, 0xFF, sizeof(flash));
    memset(ram + RAM_SIZE, 0xFF, GUARD);
    size = fread(flash, 1, FLASH_SIZE, f);
    fclose(f);
    if (size < 0x108 || word_at(flash + 0x100) - 0x20000000 > RAM_SIZE
        || !in_flash(word_at(flash + 0x104))) {
        fprintf(stderr, "domiot-rp2040: %s is not a program for the RP2040\n", path);
        exit(1);
    }
}

int main(int argc, char **argv)
{
    const char *firmware = NULL;
    int port = 0;

    for (int i = 1; i < argc; i++) {
        if (!strcmp(argv[i], "--version")) {
            printf("domiot-rp2040 %s\n", DOMIOT_RP2040_VERSION);
            return 0;
        } else if (!strcmp(argv[i], "--port") && i + 1 < argc) {
            port = atoi(argv[++i]);
        } else if (argv[i][0] != '-' && !firmware) {
            firmware = argv[i];
        } else {
            fprintf(stderr, "domiot-rp2040: unknown argument %s\n", argv[i]);
            return 2;
        }
    }
    if (!firmware || port <= 0 || port > 65535) {
        fprintf(stderr, "usage: domiot-rp2040 --port PORT firmware.bin\n");
        return 2;
    }
    load(firmware);
    rom_init();
    pins_init();
    start();
    link_run(port, "rp2040");
}
