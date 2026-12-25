/*
 * domiot-avr: the program and the chip's clock, sleep and restarts.
 * License: GPL-3.0-or-later, see avr.h.
 *
 *   domiot-avr --port PORT [--mcu atmega328p|atmega2560] [--freq 16000000] firmware.hex
 */

#include <errno.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "avr.h"
#include "sim_cycle_timers.h"
#include "sim_regbit.h"

#define SMCR 0x53
#define TIMSK0 0x6E            /* then TIMSK1 and on */

const char *const chip_program = "domiot-avr";

avr_t *avr;

static uint64_t base;          /* cycles before the chip's last reset */
static uint32_t frequency = 16000000;

/* --- The clock ------------------------------------------------------------------------- */

static int64_t alarm_at = -1;
static uint64_t next_cycle;    /* of the only simavr timer that link.c's need; 0: none */

static uint64_t cycles(void)
{
    return base + avr->cycle;
}

int64_t now_ns(void)
{
    uint64_t c = cycles();

    return c / frequency * 1000000000LL + c % frequency * 1000000000LL / frequency;
}

static uint64_t to_cycles(int64_t ns)
{
    uint64_t t = ns < 0 ? 0 : ns;

    /* The first cycle that is not before t */
    return t / 1000000000u * frequency
           + (t % 1000000000u * frequency + 999999999u) / 1000000000u;
}

static avr_cycle_count_t on_alarm(avr_t *a, avr_cycle_count_t when, void *param)
{
    next_cycle = 0;
    timers_run();
    return 0;
}

void chip_alarm(int64_t at_ns)
{
    uint64_t at = at_ns < 0 ? 0 : to_cycles(at_ns);

    alarm_at = at_ns;
    if (at_ns >= 0 && at <= cycles()) {
        at = cycles() + 1;
    }
    if (at != next_cycle) {
        next_cycle = at;
        if (at) {
            avr_cycle_timer_register(avr, at - cycles(), on_alarm, NULL);
        } else {
            avr_cycle_timer_cancel(avr, on_alarm, NULL);
        }
    }
}

void chip_reached(void)
{
    /* chip_step() is one instruction, or one sleep: it returns by itself */
}

/* --- Sleep --------------------------------------------------------------------------- */

static bool asleep;            /* in a mode that stops the timers */
static uint8_t timsk[6];

/*
 * simavr calls this at each step of a sleeping chip. In the idle mode the timers go on
 * and wake the chip every millisecond; in the deeper ones they stop: their interrupts
 * are held until something else wakes it (the watchdog, a pin).
 */
static void on_sleep(avr_t *a, avr_cycle_count_t how_long)
{
    int mode = avr->data[SMCR] >> 1 & 7;

    if (asleep || mode < 2) {
        return;
    }
    asleep = true;
    memcpy(timsk, avr->data + TIMSK0, board->timer_count);
    memset(avr->data + TIMSK0, 0, board->timer_count);
    say("{\"msg\":\"power\",\"t\":%lld,\"cpu\":\"sleep\",\"radio\":\"off\"}", (long long)now_ns());
}

static void on_wake(bool reset)
{
    asleep = false;
    if (!reset) {
        memcpy(avr->data + TIMSK0, timsk, board->timer_count);
    }
    say("{\"msg\":\"power\",\"t\":%lld,\"cpu\":\"run\",\"radio\":\"off\"}", (long long)now_ns());
}

/* --- The chip ------------------------------------------------------------------------ */

/* The chip restarted (its watchdog): simavr cleared its registers, clock and timers */
static void restarted(uint64_t before)
{
    base += before;
    next_cycle = 0;
    avr->run_cycle_limit = 1000;
    if (asleep) {
        on_wake(true);
    }
    pins_reset();
    chip_alarm(alarm_at);
}

int chip_step(void)
{
    uint64_t before = avr->cycle;

    if (avr->state == cpu_Done || avr->state == cpu_Crashed) {
        /* Nothing runs any more, but the clock and the watchdog do */
        uint64_t next = next_cycle > cycles() ? next_cycle - cycles() : 1;

        avr->cycle += next < frequency / 1000 ? next : frequency / 1000;
        avr_cycle_timer_process(avr);
    } else {
        avr->run(avr);
        if (avr->state == cpu_Crashed) {
            char text[200];

            snprintf(text, sizeof(text), "[emulator] The program crashed: it ran into an "
                     "instruction that does not exist. The usual cause is a full memory "
                     "(%s on this board).", board->memory);

            uart_flush();
            say_part("{\"msg\":\"serial\",\"t\":%lld,\"uart\":0,\"line\":", (long long)now_ns());
            say_string(text, strlen(text));
            say_part(",\"eol\":true}");
            say_end();
        }
    }
    if (avr->cycle < before) {
        restarted(before);
    } else if (asleep && avr->state == cpu_Running) {
        on_wake(false);
    }
    return 1;
}

static void quiet_log(avr_t *a, const int level, const char *format, va_list args)
{
    if (level == LOG_ERROR) {
        vfprintf(stderr, format, args);
        fflush(stderr);
    }
}

/* --- The firmware: Intel HEX ---------------------------------------------------------- */

static void load(const char *path)
{
    FILE *f = fopen(path, "r");
    char line[600];
    uint32_t segment = 0;
    size_t total = 0;
    Bytes b = { 0 };

    if (!f) {
        fprintf(stderr, "domiot-avr: cannot read %s: %s\n", path, strerror(errno));
        exit(1);
    }
    while (fgets(line, sizeof(line), f)) {
        uint8_t sum = 0;
        uint32_t at;

        line[strcspn(line, "\r\n")] = 0;
        if (!line[0]) {
            continue;
        }
        if (line[0] != ':' || !bytes_unhex(&b, line + 1) || b.len < 5
            || b.len != (size_t)b.data[0] + 5) {
            fprintf(stderr, "domiot-avr: %s is not an Intel HEX file\n", path);
            exit(1);
        }
        for (size_t i = 0; i < b.len; i++) {
            sum += b.data[i];
        }
        if (sum) {
            fprintf(stderr, "domiot-avr: %s is damaged (a checksum is wrong)\n", path);
            exit(1);
        }
        if (b.data[3] == 1) {
            break;
        } else if (b.data[3] == 2 && b.data[0] == 2) {
            segment = (b.data[4] << 8 | b.data[5]) << 4;
        } else if (b.data[3] == 4 && b.data[0] == 2) {
            segment = (uint32_t)(b.data[4] << 8 | b.data[5]) << 16;
        } else if (b.data[3] == 0) {
            at = segment + (b.data[1] << 8 | b.data[2]);
            if (at + b.data[0] > avr->flashend + 1u) {
                fprintf(stderr, "domiot-avr: the program does not fit in the chip's %u bytes\n",
                        (unsigned)avr->flashend + 1);
                exit(1);
            }
            memcpy(avr->flash + at, b.data + 4, b.data[0]);
            total += b.data[0];
        }
    }
    fclose(f);
    free(b.data);
    if (!total) {
        fprintf(stderr, "domiot-avr: %s holds no program\n", path);
        exit(1);
    }
}

int main(int argc, char **argv)
{
    const char *mcu = "atmega328p", *firmware = NULL;
    int port = 0;

    for (int i = 1; i < argc; i++) {
        if (!strcmp(argv[i], "--version")) {
            printf("domiot-avr %s (simavr %s)\n", DOMIOT_AVR_VERSION, SIMAVR_COMMIT);
            return 0;
        } else if (!strcmp(argv[i], "--port") && i + 1 < argc) {
            port = atoi(argv[++i]);
        } else if (!strcmp(argv[i], "--mcu") && i + 1 < argc) {
            mcu = argv[++i];
        } else if (!strcmp(argv[i], "--freq") && i + 1 < argc) {
            frequency = strtoul(argv[++i], NULL, 10);
        } else if (argv[i][0] != '-' && !firmware) {
            firmware = argv[i];
        } else {
            fprintf(stderr, "domiot-avr: unknown argument %s\n", argv[i]);
            return 2;
        }
    }
    if (!firmware || port <= 0 || port > 65535 || frequency < 1000000 || frequency > 20000000) {
        fprintf(stderr, "usage: domiot-avr --port PORT [--mcu atmega328p|atmega2560] [--freq HZ] "
                        "firmware.hex\n");
        return 2;
    }
    avr_global_logger_set(quiet_log);
    avr = board_choose(mcu) ? avr_make_mcu_by_name(mcu) : NULL;
    if (!avr) {
        fprintf(stderr, "domiot-avr: no chip %s\n", mcu);
        return 2;
    }
    avr->frequency = frequency;
    avr_init(avr);
    avr->log = LOG_ERROR;
    avr->sleep = on_sleep;
    avr->run_cycle_limit = 1000;
    avr->vcc = avr->avcc = avr->aref = 5000;
    load(firmware);
    pins_init();
    buses_init();
    link_run(port, mcu);
}
