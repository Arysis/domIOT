/*
 * domiot-avr: the I2C devices, answered from the tables domIOT sends.
 * License: GPL-3.0-or-later, see domiot.h.
 *
 * The same "i2c_dev" message as DomIOT-qemu's bridge (domiot_bridge.c there says what
 * each field does): registers (regs, stride), replies to commands, latches, reports.
 */

#include <stdio.h>
#include <string.h>

#include "avr_twi.h"
#include "domiot.h"

#define DEVICES 32
#define MAX_REPLIES 2048
#define MAX_LATCHES 4
#define MAX_WRITE 1100

typedef struct {
    Bytes request, answer;
} Reply;

typedef struct {
    bool used;
    int addr;
    bool is_regs, report, writing;
    int stride;
    uint8_t regs[256];
    uint8_t pointer;
    Reply replies[MAX_REPLIES];
    int reply_count;
    Bytes otherwise;
    uint8_t mask[MAX_LATCHES], match[MAX_LATCHES], latched[MAX_LATCHES];
    int latches;
    Bytes written, last;       /* the write going on, the last whole one */
    const Bytes *answer;
    size_t read;
} Device;

static Device devices[DEVICES];
static avr_irq_t *irq;
static Device *selected;

static Device *find(int addr)
{
    for (int i = 0; i < DEVICES; i++) {
        if (devices[i].used && devices[i].addr == addr) {
            return &devices[i];
        }
    }
    return NULL;
}

/* The reply to a request: its key is the latched bytes, then the last write */
static const Bytes *reply_to(Device *d, bool latches)
{
    int n = latches ? d->latches : 0;

    for (int i = 0; i < d->reply_count; i++) {
        const Bytes *r = &d->replies[i].request;

        if (r->len == n + d->last.len && !memcmp(r->data, d->latched, n)
            && (!d->last.len || !memcmp(r->data + n, d->last.data, d->last.len))) {
            return &d->replies[i].answer;
        }
    }
    return NULL;
}

static void end_write(Device *d)
{
    if (!d->writing) {
        return;
    }
    d->writing = false;
    if (!d->written.len) {
        return;
    }
    d->last.len = 0;
    bytes_add(&d->last, d->written.data, d->written.len);
    for (int i = 0; d->last.len == 1 && i < d->latches; i++) {
        if ((d->last.data[0] & d->mask[i]) == d->match[i]) {
            d->latched[i] = d->last.data[0];
        }
    }
    if (d->is_regs) {
        const Bytes *r = reply_to(d, false);

        for (size_t i = 1; r && i < r->len; i++) {
            d->regs[(r->data[0] * d->stride + i - 1) & 0xFF] = r->data[i];
        }
    }
    if (d->report) {
        say_part("{\"msg\":\"i2c\",\"t\":%lld,\"bus\":0,\"addr\":%d,\"data\":\"",
                 (long long)now_ns(), d->addr);
        say_hex(d->last.data, d->last.len);
        say_part("\"}");
        say_end();
    }
}

static uint8_t read_byte(Device *d)
{
    if (d->is_regs) {
        return d->regs[(d->pointer * d->stride + d->read++) & 0xFF];
    }
    return d->answer && d->read < d->answer->len ? d->answer->data[d->read++] : 0xFF;
}

static void on_message(avr_irq_t *i, uint32_t value, void *param)
{
    avr_twi_msg_irq_t m = { .u.v = value };
    uint8_t what = m.u.twi.msg;

    if (what & TWI_COND_STOP) {
        if (selected) {
            end_write(selected);
        }
        selected = NULL;
        return;
    }
    if (what & TWI_COND_START) {
        if (selected) {
            end_write(selected);   /* a repeated start */
        }
        selected = find(m.u.twi.addr >> 1);
        if (!selected) {
            return;                /* nobody acknowledges */
        }
        if (m.u.twi.addr & 1) {
            selected->read = 0;
            selected->answer = reply_to(selected, true);
            if (!selected->answer) {
                selected->answer = &selected->otherwise;
            }
        } else {
            selected->written.len = 0;
            selected->writing = true;
        }
        avr_raise_irq(irq + TWI_IRQ_INPUT, avr_twi_irq_msg(TWI_COND_ACK, m.u.twi.addr, 1));
        return;
    }
    if (!selected) {
        return;
    }
    if (what & TWI_COND_WRITE) {
        Device *d = selected;
        uint8_t byte = m.u.twi.data;

        if (d->written.len < MAX_WRITE) {
            bytes_add(&d->written, &byte, 1);
        }
        if (d->is_regs) {
            if (d->written.len == 1) {
                d->pointer = byte;
            } else {
                d->regs[(d->pointer * d->stride + d->written.len - 2) & 0xFF] = byte;
            }
        }
        avr_raise_irq(irq + TWI_IRQ_INPUT, avr_twi_irq_msg(TWI_COND_ACK, m.u.twi.addr, 1));
    }
    if (what & TWI_COND_READ) {
        avr_raise_irq(irq + TWI_IRQ_INPUT,
                      avr_twi_irq_msg(TWI_COND_READ, m.u.twi.addr, read_byte(selected)));
    }
}

/* A reply's key: hex, the latched bytes first, each followed by a dot */
static bool unhex_key(Bytes *b, const char *key)
{
    char hex[2 * MAX_WRITE + 1];
    size_t n = 0;

    for (; *key; key++) {
        if (*key != '.') {
            if (n == sizeof(hex) - 1) {
                return false;
            }
            hex[n++] = *key;
        }
    }
    hex[n] = 0;
    return bytes_unhex(b, hex);
}

const char *i2c_dev(const Json *in)
{
    int64_t addr = json_int(in, "addr", -1), stride = json_int(in, "stride", 1);
    const char *regs = json_text(in, "regs"), *otherwise = json_text(in, "default");
    const Json *replies = json_get(in, "replies"), *latch = json_get(in, "latch");
    static Bytes b;
    Device *d;
    int n = 0;

    if (json_int(in, "bus", 0) != 0 || addr < 0 || addr > 127) {
        return "i2c_dev: this board has bus 0 only, and addr is 0 to 127";
    }
    d = find(addr);
    if (json_int(in, "remove", 0)) {
        if (d) {
            d->used = false;
            selected = selected == d ? NULL : selected;
        }
        return NULL;
    }
    if (stride < 1 || stride > 4) {
        return "i2c_dev: stride 1 to 4";
    }
    if (regs && (!bytes_unhex(&b, regs) || b.len > 256)) {
        return "i2c_dev: regs is hex, up to 256 bytes";
    }
    for (int i = 0; i < DEVICES && !d; i++) {
        if (!devices[i].used) {
            d = &devices[i];
            d->used = true;
            d->addr = addr;
            d->last.len = d->written.len = 0;
            d->latches = 0;
            d->writing = false;
        }
    }
    if (!d) {
        return "i2c_dev: too many devices";
    }
    d->stride = stride;
    d->is_regs = regs != NULL;
    if (regs) {
        memset(d->regs, 0, sizeof(d->regs));
        if (b.len) {
            memcpy(d->regs, b.data, b.len);
        }
    }
    d->reply_count = 0;
    for (const Json *j = replies ? replies->first : NULL; j; j = j->next) {
        Reply *r = &d->replies[d->reply_count];

        if (d->reply_count == MAX_REPLIES) {
            return "i2c_dev: too many replies";
        }
        if (j->kind != J_STRING || !unhex_key(&r->request, j->key)
            || !bytes_unhex(&r->answer, j->text)) {
            return "i2c_dev: replies map hex requests to hex replies";
        }
        d->reply_count++;
    }
    if (!bytes_unhex(&d->otherwise, otherwise ? otherwise : "")) {
        return "i2c_dev: default is hex";
    }
    d->report = json_int(in, "report", 0);
    for (const Json *j = latch ? latch->first : NULL; j; j = j->next, n++) {
        unsigned mask, match, first;

        if (n == MAX_LATCHES || j->kind != J_STRING
            || sscanf(j->text, "%2x:%2x:%2x", &mask, &match, &first) != 3) {
            return "i2c_dev: latch is at most 4 \"mask:match:init\" (hex)";
        }
        if (n >= d->latches) {
            d->latched[n] = first;
        }
        d->mask[n] = mask;
        d->match[n] = match;
    }
    d->latches = n;
    return NULL;
}

void i2c_init(void)
{
    irq = avr_io_getirq(avr, AVR_IOCTL_TWI_GETIRQ(0), 0);
    avr_irq_register_notify(irq + TWI_IRQ_OUTPUT, on_message, NULL);
}
