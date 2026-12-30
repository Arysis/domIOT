/*
 * domiot-rp2040: the pins and what drives them: the processors (SIO), the PWM, the state
 * machines of pio.c; and the analog inputs. What a pin's level means for the part on it is
 * signals.c's work. License: GPL-3.0-or-later, see rp2040.h.
 */

#include <string.h>

#include "rp2040.h"

#define ALL ((1u << PINS) - 1)
#define SLICES 8

/* The functions a pin can be given (datasheet, 2.19.2) */
enum { F_SPI = 1, F_UART, F_I2C, F_PWM, F_SIO, F_PIO0, F_PIO1 };

#define PULL_DOWN 4
#define PULL_UP 8

u32 pins_in;
u32 sio_out, sio_oe;

static u32 control[PINS], pads[PINS + 3];
static u32 levels, outputs;        /* what the chip puts out, and on which pins */
static u32 driven, outside;        /* the pins a part drives, and its level */

/* --- Interrupts of the pins ----------------------------------------------------------------- */

static u32 edges[4];               /* 4 bits a pin: low, high (levels), fell, rose */
static u32 enables[2][4], forces[2][4];

static u32 raised(int word)
{
    u32 v = edges[word];

    for (int i = 0; i < 8; i++) {
        int gpio = word * 8 + i;

        if (gpio < PINS) {
            v |= (pins_in >> gpio & 1 ? 2u : 1u) << 4 * i;
        }
    }
    return v;
}

static void interrupts(void)
{
    for (int c = 0; c < 2; c++) {
        u32 any = 0;

        for (int w = 0; w < 4; w++) {
            if (enables[c][w] | forces[c][w]) {
                any |= (raised(w) & enables[c][w]) | forces[c][w];
            }
        }
        irq_line_of(c, IRQ_GPIO, any);
    }
}

/* --- Wire.begin() looks for a device with a hand-made transfer ------------------------------- */

/*
 * The Arduino core sends no empty transfer with the I2C peripheral, which cannot: it plays
 * the start, the address and the acknowledgment on the pins. The SDA and SCL pins are those
 * that last had the I2C function.
 */
static struct {
    int sda, scl;                  /* -1: none yet */
    int bits;                      /* of the address so far, -1: no start seen */
    u32 address;
    bool answers;                  /* a device holds SDA low */
} bang[2] = { { -1, -1, -1 }, { -1, -1, -1 } };

static void bang_edge(int bus, int gpio, u32 before, u32 now)
{
    bool data = now >> bang[bus].sda & 1, clock = now >> bang[bus].scl & 1;

    if (gpio == bang[bus].sda) {
        if (clock && before >> bang[bus].scl & 1) {
            bang[bus].bits = data ? -1 : 0;        /* a stop, or a start */
            bang[bus].address = 0;
        }
    } else if (clock && bang[bus].bits >= 0 && bang[bus].bits < 8) {
        bang[bus].address = bang[bus].address << 1 | data;
        bang[bus].bits++;
    } else if (!clock && bang[bus].bits == 8) {    /* the device's turn to speak */
        bang[bus].bits = 9;
        bang[bus].answers = i2c_start(bus, bang[bus].address >> 1, false);
        i2c_stop(bus);
    } else if (!clock && bang[bus].bits == 9) {
        bang[bus].bits = -1;
        bang[bus].answers = false;
    }
}

/* --- Levels ----------------------------------------------------------------------------------- */

static int function(int gpio)
{
    return control[gpio] & 31;
}

static u32 with_override(u32 v, u32 how)
{
    return how == 0 ? v : how == 1 ? !v : how == 3;
}

static void pwm_tell(int gpio);

static bool probed(int gpio, int *bus)
{
    for (*bus = 0; *bus < 2; ++*bus) {
        if ((gpio == bang[*bus].sda || gpio == bang[*bus].scl) && bang[*bus].scl >= 0
            && bang[*bus].sda >= 0 && function(gpio) == F_SIO) {
            return true;
        }
    }
    return false;
}

/* What the chip reads on a pin */
static bool input(int gpio)
{
    int bus;

    if (wire_on(gpio) || (logic_on(gpio) && !(outputs >> gpio & 1))) {
        return outside >> gpio & 1;       /* wire.c knows who pulls the line */
    }
    if (probed(gpio, &bus) && gpio == bang[bus].sda && bang[bus].answers) {
        return false;
    }
    if (outputs >> gpio & 1) {
        return levels >> gpio & 1;
    }
    return driven >> gpio & 1 ? outside >> gpio & 1 : (pads[gpio + 1] & PULL_UP) != 0;
}

static void inputs_update(u32 mask)
{
    u32 before = pins_in, changed;

    while (mask) {
        int gpio = __builtin_ctz(mask);

        mask &= mask - 1;
        pins_in = (pins_in & ~(1u << gpio)) | (u32)input(gpio) << gpio;
    }
    changed = pins_in ^ before;
    if (!changed) {
        return;
    }
    for (u32 left = changed; left; left &= left - 1) {
        int gpio = __builtin_ctz(left), bus;

        edges[gpio / 8] |= (pins_in >> gpio & 1 ? 8u : 4u) << 4 * (gpio % 8);
        if (probed(gpio, &bus)) {
            bang_edge(bus, gpio, before, pins_in);
        }
    }
    interrupts();
    pio_wake();
}

void pins_update(u32 mask)
{
    mask &= ALL;
    for (u32 left = mask; left; left &= left - 1) {
        int gpio = __builtin_ctz(left), f = function(gpio), bus;
        u32 bit = 1u << gpio, level, out;
        bool was = outputs & bit, before = levels & bit;

        level = f == F_SIO ? sio_out >> gpio & 1 : f == F_PIO0 || f == F_PIO1
            ? pio_out[f - F_PIO0] >> gpio & 1 : 0;
        out = f == F_SIO ? sio_oe >> gpio & 1 : f == F_PIO0 || f == F_PIO1
            ? pio_oe[f - F_PIO0] >> gpio & 1 : f == F_PWM;
        level = with_override(level, control[gpio] >> 8 & 3);
        out = with_override(out, control[gpio] >> 12 & 3) && !(pads[gpio + 1] & 0x80);
        levels = level ? levels | bit : levels & ~bit;
        outputs = out ? outputs | bit : outputs & ~bit;
        if (wire_on(gpio)) {
            if ((was && !before) != (out && !level)) {
                wire_master(gpio, out && !level);
            }
        } else if (logic_on(gpio)) {
            logic_master(gpio, out ? (int)(level != 0) : -1);
        } else if (f == F_PWM || f == F_I2C || f == F_SPI || f == F_UART || probed(gpio, &bus)) {
            continue;   /* told by its peripheral */
        } else if (out && (!was || before != (bool)level)) {
            signal_edge(gpio, level);
        } else if (was && !out) {
            signal_edge(gpio, false);     /* an input again: the part on it gets nothing */
        }
    }
    inputs_update(mask);
}

bool pin_exists(int64_t gpio)
{
    return gpio >= 0 && gpio < PINS;
}

bool pin_level(int gpio)
{
    return gpio < PINS && (levels & outputs) >> gpio & 1;
}

void pin_drive(int gpio, bool level)
{
    u32 bit = 1u << gpio;

    driven |= bit;
    outside = level ? outside | bit : outside & ~bit;
    inputs_update(bit);
}

/* --- IO_BANK0 and PADS_BANK0 --------------------------------------------------------------------- */

u32 gpio_read(u32 offset)
{
    int w = offset / 4 % 4, which = offset >= 0x130;

    if (offset < 8 * PINS) {
        int gpio = offset / 8;

        return offset & 4 ? control[gpio] : (levels >> gpio & 1) << 9
            | (outputs >> gpio & 1) << 13 | (pins_in >> gpio & 1) * 0xA0000;
    }
    switch (offset >= 0x130 ? offset - 0x30 : offset) {
    case 0xF0 ... 0xFC:
        return raised(w);
    case 0x100 ... 0x10C:
        return enables[which][w];
    case 0x110 ... 0x11C:
        return forces[which][w];
    case 0x120 ... 0x12C:
        return (raised(w) & enables[which][w]) | forces[which][w];
    }
    return 0;
}

static void function_changed(int gpio, int before)
{
    int f = function(gpio), bus = gpio / 2 & 1;

    if (f == F_I2C) {
        *(gpio & 1 ? &bang[bus].scl : &bang[bus].sda) = gpio;
        bang[bus].bits = -1;
        bang[bus].answers = false;
    }
    if (before == F_PWM) {
        if (signal_timed(gpio)) {
            signal_carrier(gpio, false);
        } else {
            signal_level(gpio, false);
        }
    }
    pins_update(1u << gpio);
    if (f == F_PWM) {
        pwm_tell(gpio);
    } else if (before == F_PWM && pin_level(gpio)) {
        signal_edge(gpio, true);
    }
}

void gpio_write(u32 offset, u32 value, u32 raw)
{
    int w = offset / 4 % 4, which = offset >= 0x130;

    if (offset < 8 * PINS) {
        if (offset & 4) {
            int before = function(offset / 8);

            control[offset / 8] = value;
            if (function(offset / 8) != before) {
                function_changed(offset / 8, before);
            } else {
                pins_update(1u << offset / 8);
            }
        }
        return;
    }
    switch (offset >= 0x130 ? offset - 0x30 : offset) {
    case 0xF0 ... 0xFC:
        edges[w] &= ~(raw & 0xCCCCCCCC);
        break;
    case 0x100 ... 0x10C:
        enables[which][w] = value;
        break;
    case 0x110 ... 0x11C:
        forces[which][w] = value;
        break;
    }
    interrupts();
}

u32 pads_read(u32 offset)
{
    return offset / 4 < LEN(pads) ? pads[offset / 4] : 0;
}

void pads_write(u32 offset, u32 value)
{
    if (offset / 4 < LEN(pads)) {
        pads[offset / 4] = value;
        if (offset >= 4 && offset / 4 <= PINS) {
            pins_update(1u << (offset / 4 - 1));
        }
    }
}

/* --- PWM: eight counters of two pins each ----------------------------------------------------------- */

static struct {
    u32 control, divider, compare, top;
    u64 from;                      /* the cycle where the counter was 0 */
    Timer wrap;
} slices[SLICES];

static u32 pwm_raised, pwm_enabled, pwm_forced;

static double pwm_period(int s)    /* in cycles */
{
    double divider = slices[s].divider ? slices[s].divider / 16.0 : 256;

    return divider * (slices[s].top + 1) * (slices[s].control & 2 ? 2 : 1);
}

static u32 pwm_counter(int s)
{
    u32 ticks, top = slices[s].top;

    if (!(slices[s].control & 1)) {
        return 0;
    }
    ticks = (u32)((cycles - slices[s].from) * 16 / (slices[s].divider ? slices[s].divider : 4096)
                  % ((u64)(top + 1) * (slices[s].control & 2 ? 2 : 1)));
    return ticks > top ? 2 * top + 1 - ticks : ticks;
}

static void pwm_tell(int gpio)
{
    int s = gpio / 2 % SLICES, channel = gpio & 1;
    u32 on = slices[s].compare >> 16 * channel & 0xFFFF, top = slices[s].top;
    double duty = on > top ? 100 : 100.0 * on / (top + 1);

    if (slices[s].control >> (2 + channel) & 1) {
        duty = 100 - duty;
    }
    if (signal_timed(gpio)) {      /* a carrier: the mark lasts while it is on */
        signal_carrier(gpio, slices[s].control & 1 && duty > 0);
    } else if (slices[s].control & 1) {
        signal_pwm(gpio, duty, clock_hz() / pwm_period(s));
    } else {
        signal_level(gpio, false);
    }
}

static void pwm_interrupts(void)
{
    irq_line(IRQ_PWM, (pwm_raised & pwm_enabled) | pwm_forced);
}

static void pwm_plan(int s);

static void on_wrap(void *arg)
{
    int s = (int)(intptr_t)arg;

    pwm_raised |= 1u << s;
    pwm_interrupts();
    pwm_plan(s);
}

/* The end of the period is only awaited when it interrupts */
static void pwm_plan(int s)
{
    if (slices[s].control & 1 && pwm_enabled >> s & 1) {
        double period = pwm_period(s), done = (double)(cycles - slices[s].from);
        u64 count = (u64)(done / period) + 1;

        slices[s].wrap.fire = on_wrap;
        slices[s].wrap.arg = (void *)(intptr_t)s;
        timer_set(&slices[s].wrap,
                  now_ns() + 1 + (int64_t)((count * period - done) * 1e9 / clock_hz()));
    } else {
        timer_stop(&slices[s].wrap);
    }
}

u32 pwm_read(u32 offset)
{
    int s = offset / 0x14;
    u32 enabled = 0;

    if (s < SLICES) {
        switch (offset % 0x14) {
        case 0x00:
            return slices[s].control;
        case 0x04:
            return slices[s].divider;
        case 0x08:
            return pwm_counter(s);
        case 0x0C:
            return slices[s].compare;
        default:
            return slices[s].top;
        }
    }
    switch (offset) {
    case 0xA0:
        for (int i = 0; i < SLICES; i++) {
            enabled |= (slices[i].control & 1) << i;
        }
        return enabled;
    case 0xA4:
        return pwm_raised;
    case 0xA8:
        return pwm_enabled;
    case 0xAC:
        return pwm_forced;
    case 0xB0:
        return (pwm_raised & pwm_enabled) | pwm_forced;
    }
    return 0;
}

static void pwm_changed(int s)
{
    for (int gpio = 2 * s; gpio < PINS; gpio += 2 * SLICES) {
        for (int g = gpio; g < gpio + 2; g++) {
            if (g < PINS && function(g) == F_PWM) {
                pwm_tell(g);
            }
        }
    }
    pwm_plan(s);
}

static void pwm_enable(int s, u32 value)
{
    if (value & 1 && !(slices[s].control & 1)) {
        slices[s].from = cycles;
    }
    slices[s].control = value & 0x3F;
}

void pwm_write(u32 offset, u32 value, u32 raw)
{
    int s = offset / 0x14;

    if (s < SLICES) {
        switch (offset % 0x14) {
        case 0x00:
            pwm_enable(s, value);
            break;
        case 0x04:
            slices[s].divider = value & 0xFFF;
            break;
        case 0x08:
            slices[s].from = cycles - (u64)(value & 0xFFFF) * slices[s].divider / 16;
            break;
        case 0x0C:
            slices[s].compare = value;
            break;
        default:
            slices[s].top = value & 0xFFFF;
        }
        pwm_changed(s);
        return;
    }
    switch (offset) {
    case 0xA0:
        for (int i = 0; i < SLICES; i++) {
            if ((value >> i & 1) != (slices[i].control & 1)) {
                pwm_enable(i, (slices[i].control & ~1) | (value >> i & 1));
                pwm_changed(i);
            }
        }
        break;
    case 0xA4:
        pwm_raised &= ~raw;
        break;
    case 0xA8:
        pwm_enabled = value & 0xFF;
        for (int i = 0; i < SLICES; i++) {
            pwm_plan(i);
        }
        break;
    case 0xAC:
        pwm_forced = value & 0xFF;
        break;
    }
    pwm_interrupts();
}

void pwm_reset(void)
{
    for (int s = 0; s < SLICES; s++) {
        slices[s].control = slices[s].compare = 0;
        slices[s].divider = 16;
        slices[s].top = 0xFFFF;
        pwm_changed(s);
    }
    pwm_raised = pwm_enabled = pwm_forced = 0;
    pwm_interrupts();
}

/* --- The ADC: GP26 to GP29, and the chip's own temperature ---------------------------------------------- */

#define ADC_CHANNELS 5
#define ADC_FIFO 4

static u32 adc_value[ADC_CHANNELS] = { 0, 0, 0, 0, 876 };   /* 27 degrees */
static u32 adc_control, adc_fifo_control, adc_divider, adc_enabled, adc_forced, adc_result;
static u32 adc_fifo[ADC_FIFO];
static int adc_waiting;
static Timer adc_next;

const char *adc_in(int64_t channel, double volts)
{
    if (channel < 0 || channel > 3) {
        return "adc_in: the analog inputs are 0 to 3, on GP26 to GP29";
    }
    adc_value[channel] = (u32)(volts * 4095 / adc_full() + 0.5);
    return NULL;
}

double adc_full(void)
{
    return 3.3;
}

bool adc_ready(void)
{
    return adc_waiting > 0;
}

static u32 adc_raised(void)
{
    int threshold = adc_fifo_control >> 24 & 15;

    return adc_waiting >= (threshold ? threshold : 1);
}

static void adc_interrupts(void)
{
    irq_line(IRQ_ADC, (adc_raised() & adc_enabled) | adc_forced);
}

static void convert(void)
{
    int channel = adc_control >> 12 & 7, robin = adc_control >> 16 & 31;

    adc_result = channel < ADC_CHANNELS ? (u32)logic_adc(channel, adc_value[channel]) : 0;
    if (adc_fifo_control & 1) {
        if (adc_waiting < ADC_FIFO) {
            adc_fifo[adc_waiting++] = adc_fifo_control & 2 ? adc_result >> 4 : adc_result;
        } else {
            adc_fifo_control |= 1 << 11;
        }
    }
    if (robin) {
        do {
            channel = (channel + 1) % ADC_CHANNELS;
        } while (!(robin >> channel & 1));
        adc_control = (adc_control & ~0x7000) | channel << 12;
    }
    adc_interrupts();
    dma_run();
}

static void on_convert(void *arg)
{
    double period = 1 + adc_divider / 256.0;

    convert();
    if (adc_control & 8) {
        timer_set(&adc_next, now_ns() + (int64_t)((period > 96 ? period : 96) * 1000 / 48));
    }
}

u32 adc_read(u32 offset)
{
    u32 v = 0;

    switch (offset) {
    case 0x00:
        return adc_control | 0x100;
    case 0x04:
        return adc_result;
    case 0x08:
        return adc_fifo_control | (adc_waiting ? 0 : 0x100) | (adc_waiting == ADC_FIFO ? 0x200 : 0)
            | adc_waiting << 16;
    case 0x0C:
        if (adc_waiting) {
            v = adc_fifo[0];
            memmove(adc_fifo, adc_fifo + 1, --adc_waiting * sizeof(u32));
            adc_interrupts();
        }
        return v;
    case 0x10:
        return adc_divider;
    case 0x14:
        return adc_raised();
    case 0x18:
        return adc_enabled;
    case 0x1C:
        return adc_forced;
    case 0x20:
        return (adc_raised() & adc_enabled) | adc_forced;
    }
    return 0;
}

void adc_write(u32 offset, u32 value, u32 raw)
{
    switch (offset) {
    case 0x00:
        adc_control = value & 0x1F700B;
        if (value & 4) {
            convert();             /* 2 us on the chip, that programs wait out at once */
        }
        if (value & 8 && !adc_next.armed) {
            adc_next.fire = on_convert;
            timer_set(&adc_next, now_ns() + 2 * US);
        } else if (!(value & 8)) {
            timer_stop(&adc_next);
        }
        break;
    case 0x08:
        adc_fifo_control = (value & 0x0F00000F) | (adc_fifo_control & ~raw & 0xC00);
        break;
    case 0x10:
        adc_divider = value & 0xFFFFFF;
        break;
    case 0x18:
        adc_enabled = value & 1;
        break;
    case 0x1C:
        adc_forced = value & 1;
        break;
    }
    adc_interrupts();
}

void adc_reset(void)
{
    timer_stop(&adc_next);
    adc_control = adc_fifo_control = adc_divider = adc_enabled = adc_forced = adc_waiting = 0;
    adc_interrupts();
}

/* --- Set-up ------------------------------------------------------------------------------------------------ */

void pins_reset(void)
{
    sio_out = sio_oe = 0;
    for (int gpio = 0; gpio < PINS; gpio++) {
        int before = function(gpio);

        control[gpio] = 31;
        pads[gpio + 1] = 0x56;     /* pulled down, until the program says */
        function_changed(gpio, before);
    }
    memset(edges, 0, sizeof(edges));
    memset(enables, 0, sizeof(enables));
    memset(forces, 0, sizeof(forces));
    interrupts();
    pwm_reset();
    adc_reset();
}

void pins_init(void)
{
    signals_init();
    for (int gpio = 0; gpio < PINS; gpio++) {
        control[gpio] = 31;
    }
}
