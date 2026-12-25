/*
 * domIOT's own emulators: what the firmware puts on a pin, in the shape that suits the
 * part on it. License: GPL-3.0-or-later, see domiot.h.
 *
 *   pin   a level. Every pin, by default.
 *   pwm   a duty and a frequency: from the chip's timers, and for the "pulse_pins" of the
 *         setup message, from the pulses the program makes itself (the Servo library,
 *         tone(), a hand-made PWM).
 *   rmt   a train of pulses, once it ends: the "timing_pins" of the setup message (a
 *         WS2812 strip, a remote control). An ESP32 has a peripheral for them; here the
 *         program times each edge.
 */

#include <stdlib.h>

#include "domiot.h"

typedef struct {
    int told;             /* the level domIOT knows, -1 at first */
    double duty, freq;    /* the PWM domIOT knows */
    bool pwm_told;

    /* pulse_pins */
    bool pulses;
    bool level;
    int64_t rose, fell;
    int64_t width, period;
    int64_t told_width, told_period;
    bool active;          /* domIOT knows it as a PWM */
    Timer quiet;

    /* timing_pins */
    bool timing;
    int64_t gap, carrier, tick;
    int64_t began, edge;
    Bytes runs;           /* int64_t: ns, positive high, negative low */
    Timer over;
} Pin;

static Pin pins[GPIOS];

/* --- Telling domIOT ------------------------------------------------------------------ */

static void tell_level(int gpio, bool level)
{
    Pin *p = &pins[gpio];

    if (p->told == level) {
        return;
    }
    p->told = level;
    say("{\"msg\":\"pin\",\"t\":%lld,\"gpio\":%d,\"level\":%d}", (long long)now_ns(), gpio, level);
}

void signal_pwm(int gpio, double duty, double freq)
{
    Pin *p = &pins[gpio];

    if (p->pwm_told && p->duty == duty && p->freq == freq) {
        return;
    }
    p->pwm_told = true;
    p->duty = duty;
    p->freq = freq;
    spi_flush();
    say("{\"msg\":\"pwm\",\"t\":%lld,\"channel\":%d,\"gpio\":%d,\"duty\":%.4f,\"freq\":%.3f}",
        (long long)now_ns(), gpio, gpio, duty, freq);
}

/* domIOT hears the level even if it did not change */
void signal_level(int gpio, bool level)
{
    pins[gpio].level = level;
    pins[gpio].told = -1;
    pins[gpio].pwm_told = false;
    tell_level(gpio, level);
}

/* --- Pulses the program makes: a PWM --------------------------------------------------- */

static void pulses_stop(void *arg)
{
    Pin *p = arg;
    int gpio = (int)(p - pins);
    int64_t last = p->rose > p->fell ? p->rose : p->fell;
    int64_t wait = 3 * p->period > 5 * MS ? 3 * p->period : 5 * MS;

    if (last + wait > now_ns()) {
        timer_set(&p->quiet, last + wait);
        return;
    }
    p->active = false;
    p->period = 0;
    signal_pwm(gpio, 0, 0);
    signal_level(gpio, p->level);
}

static void pulse_edge(int gpio, bool level)
{
    Pin *p = &pins[gpio];
    int64_t t = now_ns(), period;

    if (p->level == level) {
        if (!p->active) {
            tell_level(gpio, level);
        }
        return;
    }
    p->level = level;
    if (!level) {
        p->fell = t;
        p->width = t - p->rose;
    } else {
        period = p->rose ? t - p->rose : 0;
        p->rose = t;
        if (period > 0 && period < 40 * MS && p->width > 0
            && llabs(period - p->period) <= period / 8 + 20 * US) {
            /* Steady: the same pulse twice. The jitter of an interrupt is not a change */
            if (!p->active || llabs(p->width - p->told_width) > 3 * US
                || llabs(period - p->told_period) > p->told_period / 250) {
                p->told_width = p->width;
                p->told_period = period;
                signal_pwm(gpio, 100.0 * p->width / period, 1e9 / period);
            }
            if (!p->active) {
                p->active = true;
                p->quiet.fire = pulses_stop;
                p->quiet.arg = p;
                timer_set(&p->quiet, t + 3 * period + 5 * MS);
            }
        }
        p->period = period;
    }
    if (!p->active) {
        tell_level(gpio, level);
    }
}

/* --- Trains of pulses -------------------------------------------------------------------- */

static void half(Bytes *b, bool level, int64_t ticks)
{
    do {
        int64_t n = ticks > 32767 ? 32767 : ticks;
        uint8_t two[2] = { n & 0xFF, n >> 8 | (level ? 0x80 : 0) };

        bytes_add(b, two, 2);
        ticks -= n;
    } while (ticks > 0);
}

static void timing_over(void *arg)
{
    Pin *p = arg;
    int gpio = (int)(p - pins);
    static Bytes words;
    int64_t *run = (int64_t *)p->runs.data, last;
    size_t n = p->runs.len / sizeof(*run), kept = 0;

    if (p->edge + p->gap > now_ns()) {
        timer_set(&p->over, p->edge + p->gap);
        return;
    }
    if (p->level) {  /* it stays high: not a train of pulses */
        n = 0;
    }
    /* A carrier (38 kHz) counts as one long mark, as an ESP32's RMT gives it */
    for (size_t i = 0; p->carrier && i < n; i++) {
        if (kept >= 2 && run[i] > 0 && -run[kept - 1] < p->carrier) {
            run[kept - 2] += -run[kept - 1] + run[i];
            kept--;
        } else {
            run[kept++] = run[i];
        }
    }
    n = p->carrier ? kept : n;
    if (n) {
        words.len = 0;
        for (size_t i = 0; i < n; i++) {
            half(&words, run[i] > 0, (llabs(run[i]) + p->tick / 2) / p->tick);
        }
        last = p->gap / p->tick;
        half(&words, false, last);
        if (words.len % 4) {
            half(&words, false, 0);
        }
        say_part("{\"msg\":\"rmt\",\"t\":%lld,\"channel\":%d,\"gpio\":%d,\"tick_ns\":%.1f,"
                 "\"symbols\":\"", (long long)p->began, gpio, gpio, (double)p->tick);
        say_hex(words.data, words.len);
        say_part("\"}");
        say_end();
    }
    p->runs.len = 0;
}

static void timing_edge(int gpio, bool level)
{
    Pin *p = &pins[gpio];
    int64_t t = now_ns(), run;

    if (p->level == level) {
        return;
    }
    p->level = level;
    if (!p->runs.len && level && !p->over.armed) {
        p->began = t;
        p->over.fire = timing_over;
        p->over.arg = p;
        timer_set(&p->over, t + p->gap);
    } else if (p->runs.len < 8 << 20) {
        run = level ? p->edge - t : t - p->edge;
        bytes_add(&p->runs, &run, sizeof(run));
    }
    p->edge = t;
}

/* --- What the firmware puts out ------------------------------------------------------------ */

void signal_edge(int gpio, bool level)
{
    if (spi_pin(gpio, level) || uart_pin(gpio, level)) {
        return;
    }
    if (pins[gpio].timing) {
        timing_edge(gpio, level);
    } else if (pins[gpio].pulses) {
        pulse_edge(gpio, level);
    } else {
        tell_level(gpio, level);
    }
}

bool signal_timed(int gpio)
{
    return pins[gpio].timing;
}

void signal_carrier(int gpio, bool on)
{
    timing_edge(gpio, on);
}

/* --- What parts put on the inputs ------------------------------------------------------------ */

static struct {
    Bytes pulses;
    size_t at;
    int gpio;
    Timer next;
} rmt;

static void rmt_next(void *arg)
{
    const int64_t *pulse = (const int64_t *)rmt.pulses.data;
    size_t n = rmt.pulses.len / sizeof(*pulse);

    if (rmt.at < n) {
        pin_drive(rmt.gpio, pulse[rmt.at] > 0);
        timer_set(&rmt.next, rmt.next.at + llabs(pulse[rmt.at]));
        rmt.at++;
    } else {
        pin_drive(rmt.gpio, pulse[0] < 0);  /* at rest: the other level than the first pulse */
    }
}

const char *signals_rmt_in(const Json *in)
{
    int64_t gpio = json_int(in, "gpio", -1);
    const Json *list = json_get(in, "pulses");

    if (!pin_exists(gpio)) {
        return "rmt_in: this board has no such digital pin";
    }
    if (!list || list->kind != J_LIST || !list->first) {
        return "rmt_in needs \"pulses\": durations in ns, positive high, negative low";
    }
    rmt.pulses.len = 0;
    for (const Json *j = list->first; j; j = j->next) {
        int64_t ns = (int64_t)j->number;

        bytes_add(&rmt.pulses, &ns, sizeof(ns));
    }
    rmt.gpio = gpio;
    rmt.at = 0;
    rmt.next.fire = rmt_next;
    rmt.next.at = now_ns();
    rmt_next(NULL);
    return NULL;
}

/* --- Set-up --------------------------------------------------------------------------------- */

const char *signals_setup(const Json *in)
{
    const Json *list = json_get(in, "pulse_pins");

    for (const Json *j = list ? list->first : NULL; j; j = j->next) {
        int gpio = (int)j->number;

        if (!pin_exists(gpio)) {
            return "setup: pulse_pins are digital pins";
        }
        pins[gpio].pulses = true;
    }
    list = json_get(in, "timing_pins");
    for (const Json *j = list ? list->first : NULL; j; j = j->next) {
        int64_t gpio = json_int(j, "gpio", -1);

        if (!pin_exists(gpio)) {
            return "setup: timing_pins are digital pins";
        }
        pins[gpio].timing = true;
        pins[gpio].gap = json_int(j, "gap_us", 50) * US;
        pins[gpio].carrier = json_int(j, "carrier_us", 0) * US;
        pins[gpio].tick = json_int(j, "tick_ns", 100);
        if (pins[gpio].gap <= 0 || pins[gpio].tick <= 0) {
            return "setup: gap_us and tick_ns are above 0";
        }
    }
    return NULL;
}

void signals_init(void)
{
    for (int i = 0; i < GPIOS; i++) {
        pins[i].told = -1;
    }
}
