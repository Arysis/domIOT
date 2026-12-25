/*
 * domiot-avr: the serial ports. License: GPL-3.0-or-later, see domiot.h.
 *
 * UART 0 is the chip's own: the serial monitor. An Uno has no other (a Mega has four),
 * so a GPS or a MP3 player is wired to two pins that the SoftwareSerial library drives:
 * the UARTs given by "soft_uarts" in the setup message. Their bits are read and played
 * on the pins, 8 data bits, no parity, at the part's speed.
 */

#include <stdlib.h>
#include <string.h>

#include "avr_uart.h"
#include "domiot.h"

#define MAX_LINE 4096
#define MAX_WAITING 4096
#define MAX_REPLIES 64
#define SEEN 256
#define RAW_NS (5 * MS)       /* raw bytes go at most this long after the first one */
/* The registers of each UART: UCSRnA, then UBRRnL 4 bytes on and UBRRnH */
static const int registers[UARTS] = { 0xC0, 0xC8, 0xD0, 0x130 };

typedef struct {
    Bytes request, answer;
} Reply;

typedef struct {
    avr_irq_t *irq;           /* NULL: the chip has no such UART */
    /* What the firmware sends */
    bool raw;
    Bytes line;
    int64_t line_at;
    /* What it receives */
    Bytes waiting;
    Timer feed;
    /* A device that answers by itself */
    bool device;
    Reply replies[MAX_REPLIES];
    int reply_count;
    int64_t delay, period;
    Bytes seen, stream, answer;
    Timer reply, streams;
    /* SoftwareSerial */
    bool soft;
    int tx, rx;               /* the board's pins */
    int64_t bit;              /* ns */
    int64_t start;            /* of the byte being read or played */
    int sampled, played;      /* bits so far, -1: idle */
    uint8_t byte, out;
    Timer sample;
} Uart;

static Uart uarts[UARTS];
static Timer raw_timer;

/* --- From the firmware ------------------------------------------------------------------ */

static void line_flush(int u, bool eol)
{
    Uart *p = &uarts[u];
    size_t len = p->line.len;

    if (p->raw) {
        if (len) {
            say_part("{\"msg\":\"uart\",\"t\":%lld,\"uart\":%d,\"data\":\"",
                     (long long)p->line_at, u);
            say_hex(p->line.data, len);
            say_part("\"}");
            say_end();
        }
    } else {
        if (eol && len && p->line.data[len - 1] == '\r') {
            len--;
        }
        say_part("{\"msg\":\"serial\",\"t\":%lld,\"uart\":%d,\"line\":", (long long)p->line_at, u);
        say_string((const char *)p->line.data, len);
        say_part(",\"eol\":%s}", eol ? "true" : "false");
        say_end();
    }
    p->line.len = 0;
}

static void raw_flush(void *arg)
{
    for (int u = 0; u < UARTS; u++) {
        if (uarts[u].raw) {
            line_flush(u, false);
        }
    }
}

void uart_flush(void)
{
    for (int u = 0; u < UARTS; u++) {
        if (uarts[u].line.len) {
            line_flush(u, false);
        }
    }
}

static void feed(void *arg);

static void receive(Uart *p, const Bytes *data)
{
    if (p->waiting.len + data->len > MAX_WAITING) {
        return;  /* the firmware does not read: lost, like on a real line */
    }
    bytes_add(&p->waiting, data->data, data->len);
    if (p->waiting.len && !p->feed.armed) {
        p->feed.fire = feed;
        p->feed.arg = p;
        timer_set(&p->feed, now_ns() + 1);
    }
}

static void reply_now(void *arg)
{
    Uart *p = arg;

    receive(p, &p->answer);
    p->answer.len = 0;
}

/* A device answers the longest request the bytes sent so far end with */
static void device_hears(Uart *p, uint8_t byte)
{
    Reply *best = NULL;

    bytes_add(&p->seen, &byte, 1);
    if (p->seen.len > SEEN) {
        memmove(p->seen.data, p->seen.data + p->seen.len - SEEN, SEEN);
        p->seen.len = SEEN;
    }
    for (int i = 0; i < p->reply_count; i++) {
        Bytes *r = &p->replies[i].request;

        if (r->len <= p->seen.len && (!best || r->len > best->request.len)
            && !memcmp(p->seen.data + p->seen.len - r->len, r->data, r->len)) {
            best = &p->replies[i];
        }
    }
    if (best) {
        p->seen.len = 0;
        bytes_add(&p->answer, best->answer.data, best->answer.len);
        p->reply.fire = reply_now;
        p->reply.arg = p;
        timer_set(&p->reply, now_ns() + p->delay);
    }
}

static void sent(int u, uint8_t byte)
{
    Uart *p = &uarts[u];

    if (p->device) {
        device_hears(p, byte);
    }
    if (!p->raw && byte == 0) {
        return;
    }
    if (!p->line.len) {
        p->line_at = now_ns();
        if (p->raw && !raw_timer.armed) {
            raw_timer.fire = raw_flush;
            timer_set(&raw_timer, p->line_at + RAW_NS);
        }
    }
    if (!p->raw && byte == '\n') {
        line_flush(u, true);
        return;
    }
    bytes_add(&p->line, &byte, 1);
    if (p->line.len >= MAX_LINE) {
        line_flush(u, false);
    }
}

static void on_byte(avr_irq_t *i, uint32_t value, void *param)
{
    sent((int)((Uart *)param - uarts), value);
}

/* --- SoftwareSerial --------------------------------------------------------------------- */

/* The middle of each bit of a byte the firmware sends: 8 data bits, then the stop bit */
static void sample(void *arg)
{
    Uart *p = arg;
    bool level = pin_level(p->tx);

    if (p->sampled < 8) {
        p->byte |= level << p->sampled;
        p->sampled++;
        timer_set(&p->sample, p->start + p->bit * (2 * p->sampled + 3) / 2);
        return;
    }
    p->sampled = -1;
    if (level) {
        sent((int)(p - uarts), p->byte);
    }
}

bool uart_pin(int gpio, bool level)
{
    for (int u = 0; u < UARTS; u++) {
        Uart *p = &uarts[u];

        if (p->soft && p->tx == gpio) {
            if (!level && p->sampled < 0) {  /* the start bit */
                p->start = now_ns();
                p->sampled = 0;
                p->byte = 0;
                p->sample.fire = sample;
                p->sample.arg = p;
                timer_set(&p->sample, p->start + p->bit * 3 / 2);
            }
            return true;
        }
    }
    return false;
}

/* --- To the firmware -------------------------------------------------------------------- */

static bool next_byte(Uart *p, uint8_t *byte)
{
    if (!p->waiting.len) {
        return false;
    }
    *byte = p->waiting.data[0];
    memmove(p->waiting.data, p->waiting.data + 1, --p->waiting.len);
    return true;
}

/* The next byte, at the speed the firmware set, or the next bit of a software UART */
static void feed(void *arg)
{
    Uart *p = arg;
    uint8_t byte;

    if (!p->soft) {
        if (next_byte(p, &byte)) {
            const uint8_t *r = avr->data + registers[p - uarts];
            int64_t bit = ((r[4] | (r[5] & 15) << 8) + 1) * (r[0] & 2 ? 8 : 16);

            avr_raise_irq(p->irq + UART_IRQ_INPUT, byte);
            timer_set(&p->feed, now_ns() + bit * 10 * 1000000000LL / avr->frequency);
        }
        return;
    }
    if (p->played < 0) {
        if (!next_byte(p, &p->out)) {
            return;
        }
        p->played = 0;
        p->start = now_ns();
        pin_drive(p->rx, false);
    } else if (p->played < 8) {
        pin_drive(p->rx, p->out >> p->played & 1);
        p->played++;
    } else if (p->played == 8) {
        pin_drive(p->rx, true);
        p->played++;
    } else {
        p->played = -1;
        feed(p);
        return;
    }
    timer_set(&p->feed, p->start + (p->played + 1) * p->bit);
}

/* --- Messages ----------------------------------------------------------------------------- */

const char *uart_in(const Json *in)
{
    int64_t u = json_int(in, "uart", -1);
    const char *hex = json_text(in, "data");
    static Bytes b;

    if (u < 0 || u >= UARTS || !(uarts[u].irq || uarts[u].soft)) {
        return "uart_in: no such UART";
    }
    if (!hex || !bytes_unhex(&b, hex)) {
        return "uart_in needs \"data\": an even number of hex digits";
    }
    receive(&uarts[u], &b);
    return NULL;
}

static void stream(void *arg)
{
    Uart *p = arg;

    receive(p, &p->stream);
    timer_set(&p->streams, p->streams.at + p->period);
}

const char *uart_dev(const Json *in)
{
    int64_t u = json_int(in, "uart", -1);
    int64_t period = json_int(in, "period_ms", 0) * MS, delay = json_int(in, "delay_us", 1000) * US;
    const char *text = json_text(in, "stream");
    const Json *replies = json_get(in, "replies");
    Uart *p;

    if (u < 0 || u >= UARTS || !(uarts[u].irq || uarts[u].soft)) {
        return "uart_dev: no such UART";
    }
    if (period < 0 || delay < 0) {
        return "uart_dev: delay_us and period_ms are 0 or more";
    }
    p = &uarts[u];
    p->device = true;
    p->delay = delay;
    p->reply_count = 0;
    for (const Json *j = replies ? replies->first : NULL; j; j = j->next) {
        Reply *r = &p->replies[p->reply_count];

        if (p->reply_count == MAX_REPLIES) {
            return "uart_dev: too many replies";
        }
        if (j->kind != J_STRING || !*j->key || !bytes_unhex(&r->request, j->key)
            || !bytes_unhex(&r->answer, j->text)) {
            return "uart_dev: replies map hex requests to hex replies";
        }
        p->reply_count++;
    }
    if (!bytes_unhex(&p->stream, text ? text : "")) {
        return "uart_dev: stream is hex";
    }
    if (p->stream.len && period > 0) {
        /* A stream only refreshed keeps its rhythm */
        if (!p->streams.armed || period != p->period) {
            p->streams.fire = stream;
            p->streams.arg = p;
            timer_set(&p->streams, now_ns() + 1);
        }
    } else {
        timer_stop(&p->streams);
    }
    p->period = period;
    return NULL;
}

const char *uart_setup(const Json *in)
{
    const Json *list = json_get(in, "raw_uarts");

    for (const Json *j = list ? list->first : NULL; j; j = j->next) {
        if (j->number >= 0 && j->number < UARTS) {
            uarts[(int)j->number].raw = true;
        }
    }
    list = json_get(in, "soft_uarts");
    for (const Json *j = list ? list->first : NULL; j; j = j->next) {
        int64_t u = json_int(j, "uart", -1), tx = json_int(j, "tx", -1);
        int64_t rx = json_int(j, "rx", -1), baud = json_int(j, "baud", 9600);
        Uart *p;

        if (u < 0 || u >= UARTS || uarts[u].irq || !pin_exists(tx) || !pin_exists(rx)
            || baud < 300 || baud > 115200) {
            return "setup: soft_uarts need a uart the chip lacks, the pins tx and rx, and a baud rate";
        }
        p = &uarts[u];
        p->soft = true;
        p->tx = tx;
        p->rx = rx;
        p->bit = 1000000000 / baud;
        p->sampled = p->played = -1;
        pin_drive(rx, true);  /* the line at rest */
    }
    return NULL;
}

void uart_init(void)
{
    uint32_t flags = 0;

    for (int u = 0; u < board->uarts; u++) {
        /* simavr would print the lines, and slow down a program that waits for a byte */
        avr_ioctl(avr, AVR_IOCTL_UART_SET_FLAGS('0' + u), &flags);
        uarts[u].irq = avr_io_getirq(avr, AVR_IOCTL_UART_GETIRQ('0' + u), 0);
        avr_irq_register_notify(uarts[u].irq + UART_IRQ_OUTPUT, on_byte, &uarts[u]);
    }
}
