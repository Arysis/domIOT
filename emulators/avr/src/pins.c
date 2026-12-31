/*
 * domiot-avr: the chip's ports, its timers' PWM and its ADC. What they mean for the part
 * on a pin is signals.c's work. License: GPL-3.0-or-later, see avr.h.
 */

#include "avr_adc.h"
#include "avr_ioport.h"
#include "avr.h"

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

static int driver[GPIOS];     /* the hardware timer that drives each pin, or NO_TIMER */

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

/* --- What the firmware puts out ------------------------------------------------------------ */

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
        } else if (logic_on(gpio)) {
            logic_master(gpio, out ? level : -1);
        } else if (driver[gpio] != NO_TIMER) {
            continue;  /* simavr plays the timer on the port: the PWM is told instead */
        } else if (out) {
            signal_edge(gpio, level);
        } else if (was >> bit & 1) {
            signal_edge(gpio, false);  /* an input again: the part on it gets nothing */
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
        if (!port) {
            continue;
        }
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
            bool began = driver[gpio] == NO_TIMER;

            driver[gpio] = timer;
            if (signal_timed(gpio)) {
                if (began && out) {
                    signal_carrier(gpio, true);  /* a carrier: the mark lasts while it is on */
                }
            } else if (out) {
                signal_pwm(gpio, duty, freq);
            }
        } else if (driver[gpio] == timer) {
            driver[gpio] = NO_TIMER;
            if (signal_timed(gpio)) {
                signal_carrier(gpio, false);
            } else {
                signal_level(gpio, out && port->port >> bit & 1);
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

double adc_full(void)
{
    return 5;  /* volts, whatever reference the firmware compares them to */
}

const char *adc_in(int64_t channel, double volts)
{
    if (channel < 0 || channel >= board->adc_channels) {
        return "adc_in: this board has no such analog input";
    }
    avr_raise_irq(adc_irq + ADC_IRQ_ADC0 + channel, (uint32_t)(volts * 1000 + 0.5));
    return NULL;
}

/* A conversion starts: a part's voltage may follow the clock */
static void on_conversion(avr_irq_t *irq, uint32_t value, void *param)
{
    union {
        uint32_t v;
        avr_adc_mux_t mux;
    } e = { .v = value };
    double raw = logic_adc(e.mux.src, -1);

    if (e.mux.kind == ADC_MUX_SINGLE && raw >= 0) {
        adc_in(e.mux.src, raw * adc_full() / 4095);
    }
}

/* --- Set-up --------------------------------------------------------------------------------- */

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
    signals_init();
    for (int i = 0; i < GPIOS; i++) {
        driver[i] = NO_TIMER;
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
    avr_irq_register_notify(adc_irq + ADC_IRQ_OUT_TRIGGER, on_conversion, NULL);
}
