/*
 * domiot-avr: the board's pins. License: GPL-3.0-or-later, see domiot.h.
 *
 * What the firmware puts on a pin reaches domIOT in the shape that suits the part on it:
 *
 *   pin   a level. Every pin, by default.
 *   pwm   a duty and a frequency: from the chip's timers (analogWrite), and for the
 *         "pulse_pins" of the setup message, from the pulses the program makes itself
 *         (the Servo library, tone(), a hand-made PWM).
 *   rmt   a train of pulses, once it ends: the "timing_pins" of the setup message (a
 *         WS2812 strip, a remote control). An ESP32 has a peripheral for them; here the
 *         program times each edge.
 */

#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "avr_adc.h"
#include "avr_ioport.h"
#include "domiot.h"

typedef struct {
    const PortMap *map;
    avr_irq_t *irq;
    uint8_t ddr, port;           /* as the firmware wrote them last */
    avr_ioport_external_t ext;   /* the inputs that parts drive */
} Port;

#define MAX_PORTS 11
#define NO_TIMER (-1)

static Port ports[MAX_PORTS];

static avr_irq_t *adc_irq;

typedef struct {
    int told;             /* the level domIOT knows, -1 at first */
    int timer;            /* the hardware timer that drives it */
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

/* The port of a digital pin, and its bit there; NULL without one */
static Port *port_of(int gpio, int *bit)
{
    for (int i = 0; i < board->port_count; i++) {
        for (*bit = 0; *bit < 8; ++*bit) {
            if (gpio >= 0 && ports[i].map->gpio[*bit] == gpio) {
                return &ports[i];
            }
        }
    }
    return NULL;
}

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

static void tell_pwm(int gpio, double duty, double freq)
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

/* The pin is a plain output again: domIOT hears its level even if it did not change */
static void back_to_level(int gpio, bool level)
{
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
    tell_pwm(gpio, 0, 0);
    back_to_level(gpio, p->level);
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
                tell_pwm(gpio, 100.0 * p->width / period, 1e9 / period);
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

static void edge(int gpio, bool level)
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

bool pin_level(int gpio)
{
    int bit;
    Port *p = port_of(gpio, &bit);

    return p && (p->ddr & p->port) >> bit & 1;
}

static void timer_changed(int timer);

/* A port's registers changed */
static void port_changed(Port *p, uint8_t ddr, uint8_t port)
{
    uint8_t changed = (ddr ^ p->ddr) | (port ^ p->port);
    uint8_t was = p->ddr;

    p->ddr = ddr;
    p->port = port;
    for (int bit = 0; bit < 8; bit++) {
        int gpio = p->map->gpio[bit];
        bool out = ddr >> bit & 1, level = port >> bit & 1;

        if (!(changed >> bit & 1) || gpio < 0) {
            continue;
        }
        if (wire_on(gpio)) {
            wire_master(gpio, out && !level);
        } else if (pins[gpio].timer != NO_TIMER) {
            continue;  /* simavr plays the timer on the port: the PWM is told instead */
        } else if (out) {
            edge(gpio, level);
        } else if (was >> bit & 1) {
            edge(gpio, false);  /* an input again: the part on it gets nothing */
        }
    }
}

static void on_ddr(avr_irq_t *irq, uint32_t value, void *param)
{
    Port *p = param;

    port_changed(p, value, p->port);
    for (int timer = 0; timer < board->timer_count; timer++) {
        timer_changed(timer);  /* a PWM set before its pin was an output */
    }
}

static void on_port(avr_irq_t *irq, uint32_t value, void *param)
{
    Port *p = param;

    port_changed(p, p->ddr, value);
}

/* --- The chip's timers ----------------------------------------------------------------------- */

/* The waveform generation modes: 0 none, 1 toggles on a match only, 2 fast, 3 phase correct */
typedef struct {
    int kind;
    int top;   /* a number, or -1: OCRnA, -2: ICR1 */
} Mode;

static const Mode modes8[8] = {
    { 1, 0xFF }, { 3, 0xFF }, { 1, -1 }, { 2, 0xFF }, { 0, 0 }, { 3, -1 }, { 0, 0 }, { 2, -1 },
};
static const Mode modes16[16] = {
    { 1, 0xFFFF }, { 3, 0xFF }, { 3, 0x1FF }, { 3, 0x3FF }, { 1, -1 }, { 2, 0xFF },
    { 2, 0x1FF }, { 2, 0x3FF }, { 3, -2 }, { 3, -1 }, { 3, -2 }, { 3, -1 }, { 1, -2 },
    { 0, 0 }, { 2, -2 }, { 2, -1 },
};

static int word(int reg)
{
    return avr->data[reg] | avr->data[reg + 1] << 8;
}

static void timer_changed(int timer)
{
    static const int dividers[] = { 0, 1, 8, 64, 256, 1024, 0, 0 };
    static const int fine_dividers[] = { 0, 1, 8, 32, 64, 128, 256, 1024 };
    const TimerMap *map = &board->timers[timer];
    bool wide = map->kind == BITS16;
    int a = avr->data[map->control_a], b = avr->data[map->control_b];
    int divider = (map->kind == BITS8_FINE ? fine_dividers : dividers)[b & 7];
    Mode m = wide ? modes16[(a & 3) | (b >> 1 & 12)] : modes8[(a & 3) | (b >> 1 & 4)];
    int first = wide ? word(map->match[0]) : avr->data[map->match[0]];
    int top = m.top == -1 ? first : m.top == -2 ? word(map->top) : m.top;

    for (int c = 0; c < 3; c++) {
        int gpio = map->gpio[c], com = a >> (6 - 2 * c) & 3, bit, match;
        Port *port = port_of(gpio, &bit);
        double clock, duty = 0, freq = 0;
        bool drives = false, out;
        Pin *p;

        if (!port) {
            continue;
        }
        p = &pins[gpio];
        out = port->ddr >> bit & 1;
        match = wide ? word(map->match[c]) : avr->data[map->match[c]];
        clock = divider ? (double)avr->frequency / divider : 0;
        if (com == 1 && (m.kind == 1 || (c == 0 && m.top < 0 && m.kind))) {
            drives = clock > 0;  /* toggles on each match: a square wave */
            duty = 50;
            freq = m.kind == 3 ? clock / (4.0 * (top ? top : 1)) : clock / (2.0 * (top + 1));
        } else if (com >= 2 && m.kind >= 2 && clock > 0 && top > 0) {
            int on = match < top ? match : top;

            drives = true;
            duty = m.kind == 3 ? 100.0 * on / top : 100.0 * (on + 1) / (top + 1);
            duty = com == 3 ? 100 - duty : duty;
            freq = m.kind == 3 ? clock / (2.0 * top) : clock / (top + 1);
        }
        if (drives) {
            bool began = p->timer == NO_TIMER;

            p->timer = timer;
            if (p->timing) {
                if (began && out) {
                    timing_edge(gpio, true);  /* a carrier: the mark lasts while it is on */
                }
            } else if (out) {
                tell_pwm(gpio, duty, freq);
            }
        } else if (p->timer == timer) {
            p->timer = NO_TIMER;
            if (p->timing) {
                timing_edge(gpio, false);
            } else {
                p->level = out && port->port >> bit & 1;
                back_to_level(gpio, p->level);
            }
        }
    }
}

typedef struct {
    int timer;
    bool high;              /* the high byte of a 16-bit register */
    avr_io_write_t write;   /* simavr's own */
    void *param;
} Watch;

static Watch watches[64];
static int watch_count;

static void on_timer_write(avr_t *a, avr_io_addr_t addr, uint8_t v, void *param)
{
    Watch *w = param;

    if (w->write) {
        w->write(a, addr, v, w->param);
    } else {
        a->data[addr] = v;
    }
    /* A 16-bit register is written high byte first: it counts once the low one is */
    if (!w->high) {
        timer_changed(w->timer);
    }
}

static void watch(int reg, int timer, bool high)
{
    Watch *w = &watches[watch_count++];
    int io = AVR_DATA_TO_IO(reg);

    w->timer = timer;
    w->high = high;
    w->write = avr->io[io].w.c;
    w->param = avr->io[io].w.param;
    avr->io[io].w.c = on_timer_write;
    avr->io[io].w.param = w;
}

static void timers_init(void)
{
    for (int i = 0; i < board->timer_count; i++) {
        const TimerMap *map = &board->timers[i];
        const int registers[] = { map->top, map->match[0], map->match[1], map->match[2] };

        watch(map->control_a, i, false);
        watch(map->control_b, i, false);
        for (int r = 0; r < LEN(registers); r++) {
            if (registers[r]) {
                watch(registers[r], i, false);
                if (map->kind == BITS16) {
                    watch(registers[r] + 1, i, true);
                }
            }
        }
    }
}

/* --- What parts put on the inputs --------------------------------------------------------------- */

void pin_drive(int gpio, bool level)
{
    int bit;
    Port *p = port_of(gpio, &bit);

    if (!p) {
        return;
    }
    /* The part wins over the pin's own pull-up, whenever the firmware turns it on */
    p->ext.mask |= 1 << bit;
    p->ext.value = (p->ext.value & ~(1 << bit)) | level << bit;
    avr_ioctl(avr, AVR_IOCTL_IOPORT_SET_EXTERNAL(p->map->name), &p->ext);
    if (!(p->ddr >> bit & 1)) {
        avr_raise_irq(p->irq + bit, level);
    }
}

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

const char *pins_rmt_in(const Json *in)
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

/* The reading is on 12 bits, 0 to 5 V, whatever reference the firmware compares it to */
const char *pins_adc_in(const Json *in)
{
    int64_t channel = json_int(in, "channel", -1), raw = json_int(in, "raw", -1);

    if (channel < 0 || channel >= board->adc_channels) {
        return "adc_in: this board has no such analog input";
    }
    if (raw < 0 || raw > 4095) {
        return "an ADC reading is 0 to 4095";
    }
    avr_raise_irq(adc_irq + ADC_IRQ_ADC0 + channel, (raw * 5000 + 2047) / 4095);
    return NULL;
}

/* --- Set-up ----------------------------------------------------------------------------------------- */

const char *pins_setup(const Json *in)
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

void pins_reset(void)
{
    for (int timer = 0; timer < board->timer_count; timer++) {
        timer_changed(timer);
    }
    for (int i = 0; i < board->port_count; i++) {
        Port *p = &ports[i];

        /* simavr cleared the registers without a word: the next write must be heard */
        p->irq[IOPORT_IRQ_DIRECTION_ALL].value = 0;
        p->irq[IOPORT_IRQ_REG_PORT].value = 0;
        port_changed(p, 0, 0);
        for (int bit = 0; bit < 8; bit++) {
            if (p->ext.mask >> bit & 1) {
                p->irq[bit].value = 0;
                avr_raise_irq(p->irq + bit, p->ext.value >> bit & 1);
            }
        }
    }
}

void pins_init(void)
{
    for (int i = 0; i < GPIOS; i++) {
        pins[i].told = -1;
        pins[i].timer = NO_TIMER;
    }
    for (int i = 0; i < board->port_count; i++) {
        Port *p = &ports[i];

        p->map = &board->ports[i];
        p->irq = avr_io_getirq(avr, AVR_IOCTL_IOPORT_GETIRQ(p->map->name), 0);
        avr_irq_register_notify(p->irq + IOPORT_IRQ_DIRECTION_ALL, on_ddr, p);
        avr_irq_register_notify(p->irq + IOPORT_IRQ_REG_PORT, on_port, p);
    }
    timers_init();
    adc_irq = avr_io_getirq(avr, AVR_IOCTL_ADC_GETIRQ, 0);
}
