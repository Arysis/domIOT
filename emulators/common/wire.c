/*
 * domIOT's own emulators: timed single-wire parts, 1-Wire (DS18B20) and DHT11/DHT22.
 * License: GPL-3.0-or-later, see domiot.h.
 *
 * The same model as DomIOT-qemu's domiot_wire.c. The firmware bit-bangs the line: it
 * pulls it low for a time, lets it go and reads it back; the part answers from the
 * virtual clock.
 *
 *   {"gpio": 4, "type": "ds18b20", "rom": "28...", "temp_raw": 342}
 *   {"gpio": 5, "type": "dht", "data": "028c00e5..."}   (the 5 bytes it sends)
 */

#include <string.h>

#include "domiot.h"

#define WIRE_DEVS 16
#define WIRE_BUSY (6000 * US)    /* after an edge: a DHT's whole answer is 5 ms */
#define WIRE_STEP (2 * US)       /* the line follows the part this closely */

typedef enum { WIRE_DS18B20, WIRE_DHT } WireKind;

/* What a 1-Wire device does with the next slots */
typedef enum {
    OW_IDLE,      /* not selected: waits for a reset */
    OW_ROM_CMD,   /* receives the ROM command */
    OW_MATCH,     /* receives 64 bits of a Match ROM */
    OW_SEARCH,    /* Search ROM: sends a bit, its complement, receives one */
    OW_FUNC_CMD,  /* receives the function command */
    OW_SEND,      /* sends tx[] */
    OW_RECV,      /* receives rx bytes (Write Scratchpad) */
    OW_ONES,      /* answers 1s (conversion done, powered) */
} OwState;

typedef struct {
    bool used;
    int gpio;
    WireKind kind;
    /* DS18B20 */
    uint8_t rom[8];
    int16_t temp_raw;      /* 1/16 degC */
    uint8_t th, tl, config;
    OwState state;
    uint8_t byte;          /* bits received so far */
    int bits;
    int count;             /* bytes or bits of the current state */
    uint8_t tx[9];
    int tx_len, tx_bit;
    int search_step;       /* 0 bit, 1 complement, 2 the master's choice */
    bool sending;          /* a read slot: hold the line low ... */
    int64_t hold_until;    /* ... until then */
    int64_t presence_from, presence_to;
    /* DHT */
    uint8_t data[5];
    int64_t answer_at;     /* the start of its answer, -1 when none */
} WireDev;

static WireDev devs[WIRE_DEVS];
static int64_t fell[GPIOS];   /* when the firmware pulled each line low */
static bool low_now[GPIOS];

static Timer follow;          /* plays the parts' levels while a line is busy */
static int64_t busy_until;

bool wire_on(int gpio)
{
    for (int i = 0; i < WIRE_DEVS; i++) {
        if (devs[i].used && devs[i].gpio == gpio) {
            return true;
        }
    }
    return false;
}

/* --- DS18B20 ---------------------------------------------------------------------- */

static uint8_t ow_crc8(const uint8_t *p, int n)
{
    uint8_t crc = 0;

    while (n--) {
        uint8_t b = *p++;
        for (int i = 0; i < 8; i++) {
            uint8_t mix = (crc ^ b) & 1;
            crc >>= 1;
            if (mix) {
                crc ^= 0x8C;
            }
            b >>= 1;
        }
    }
    return crc;
}

static void ow_send(WireDev *d, const uint8_t *bytes, int len)
{
    memcpy(d->tx, bytes, len);
    d->tx_len = len;
    d->tx_bit = 0;
    d->state = OW_SEND;
}

static void ow_scratchpad(WireDev *d)
{
    /* The resolution drops the low bits of the reading (12 bits: none) */
    static const int16_t mask[4] = { ~7, ~3, ~1, ~0 };
    int16_t t = d->temp_raw & mask[(d->config >> 5) & 3];
    uint8_t pad[9] = { t & 0xFF, (t >> 8) & 0xFF, d->th, d->tl, d->config, 0xFF, 0x0C, 0x10 };

    pad[8] = ow_crc8(pad, 8);
    ow_send(d, pad, 9);
}

/* The bit the device puts on the line in a read slot now; true for none (a 1) */
static bool ow_bit_out(WireDev *d)
{
    switch (d->state) {
    case OW_SEND:
        return d->tx_bit < d->tx_len * 8 ? (d->tx[d->tx_bit / 8] >> (d->tx_bit % 8)) & 1 : true;
    case OW_SEARCH: {
        bool bit = (d->rom[d->count / 8] >> (d->count % 8)) & 1;
        return d->search_step == 0 ? bit : d->search_step == 1 ? !bit : true;
    }
    default:
        return true;
    }
}

static void ow_byte(WireDev *d, uint8_t b)
{
    if (d->state == OW_ROM_CMD) {
        switch (b) {
        case 0x33: /* Read ROM */
            ow_send(d, d->rom, 8);
            d->count = -1; /* then the function command */
            return;
        case 0x55: /* Match ROM */
            d->state = OW_MATCH;
            d->count = 0;
            return;
        case 0xCC: /* Skip ROM */
            d->state = OW_FUNC_CMD;
            return;
        case 0xF0: /* Search ROM */
            d->state = OW_SEARCH;
            d->count = 0;
            d->search_step = 0;
            return;
        default:   /* Alarm Search and others: this device is not in them */
            d->state = OW_IDLE;
            return;
        }
    }
    if (d->state == OW_FUNC_CMD) {
        switch (b) {
        case 0x44: /* Convert T: done at once */
        case 0xB4: /* Read Power Supply: not parasitic */
            d->state = OW_ONES;
            return;
        case 0xBE: /* Read Scratchpad */
            ow_scratchpad(d);
            return;
        case 0x4E: /* Write Scratchpad: TH, TL, config */
            d->state = OW_RECV;
            d->count = 0;
            return;
        default:   /* Copy, Recall: nothing to keep */
            d->state = OW_IDLE;
            return;
        }
    }
    if (d->state == OW_RECV) {
        if (d->count == 0) {
            d->th = b;
        } else if (d->count == 1) {
            d->tl = b;
        } else {
            d->config = (b & 0x60) | 0x1F;
        }
        if (++d->count == 3) {
            d->state = OW_IDLE;
        }
    }
}

/* A slot ended: the master let the line go after `low` ns */
static void ow_slot(WireDev *d, int64_t low, int64_t t)
{
    bool written = low < 15 * US; /* a 1: a short low (1 to 15 us); a 0: 60 us */

    if (low >= 400 * US) { /* reset: the presence pulse */
        d->presence_from = t + 30 * US;
        d->presence_to = t + 150 * US;
        d->state = OW_ROM_CMD;
        d->bits = 0;
        d->byte = 0;
        d->sending = false;
        return;
    }
    if (d->sending) { /* a read slot */
        d->sending = false;
        if (d->state == OW_SEND) {
            if (++d->tx_bit >= d->tx_len * 8) {
                d->state = d->count == -1 ? OW_FUNC_CMD : OW_IDLE;
                d->count = 0;
            }
            return;
        }
        if (d->state == OW_SEARCH && d->search_step < 2) {
            d->search_step++;
            return;
        }
    }
    switch (d->state) {
    case OW_SEARCH: { /* the master's choice: the devices with the other bit drop out */
        bool bit = (d->rom[d->count / 8] >> (d->count % 8)) & 1;
        if (written != bit) {
            d->state = OW_IDLE;
            return;
        }
        d->search_step = 0;
        if (++d->count == 64) {
            d->state = OW_FUNC_CMD;
        }
        return;
    }
    case OW_MATCH: {
        bool bit = (d->rom[d->count / 8] >> (d->count % 8)) & 1;
        if (written != bit) {
            d->state = OW_IDLE;
        } else if (++d->count == 64) {
            d->state = OW_FUNC_CMD;
        }
        return;
    }
    case OW_ROM_CMD:
    case OW_FUNC_CMD:
    case OW_RECV:
        d->byte |= (written ? 1 : 0) << d->bits;
        if (++d->bits == 8) {
            uint8_t b = d->byte;
            d->bits = 0;
            d->byte = 0;
            ow_byte(d, b);
        }
        return;
    default:
        return;
    }
}

/* --- DHT11 / DHT22 ---------------------------------------------------------------- */

/* The DHT's level dt ns into its answer; true when it lets the line go */
static bool dht_level(WireDev *d, int64_t dt)
{
    if (dt < 30 * US) {
        return true;               /* it waits 20 to 40 us */
    }
    dt -= 30 * US;
    if (dt < 80 * US) {
        return false;              /* 80 us low ... */
    }
    dt -= 80 * US;
    if (dt < 80 * US) {
        return true;               /* ... 80 us high: it is ready */
    }
    dt -= 80 * US;
    for (int i = 0; i < 40; i++) {
        bool one = (d->data[i / 8] >> (7 - i % 8)) & 1;
        int64_t high = one ? 70 * US : 26 * US;
        if (dt < 50 * US) {
            return false;          /* each bit: 50 us low ... */
        }
        dt -= 50 * US;
        if (dt < high) {
            return true;           /* ... then 26 us high for a 0, 70 us for a 1 */
        }
        dt -= high;
    }
    if (dt < 50 * US) {
        return false;              /* the end */
    }
    d->answer_at = -1;
    return true;
}

/* --- The line --------------------------------------------------------------------- */

static bool wire_level(int gpio)
{
    int64_t t = now_ns();
    bool level = true;

    for (int i = 0; i < WIRE_DEVS; i++) {
        WireDev *d = &devs[i];
        if (!d->used || d->gpio != gpio) {
            continue;
        }
        if (d->kind == WIRE_DHT) {
            if (d->answer_at >= 0 && !dht_level(d, t - d->answer_at)) {
                level = false;
            }
            continue;
        }
        if ((t >= d->presence_from && t < d->presence_to) || t < d->hold_until) {
            level = false;
        }
    }
    return level;
}

static void wire_follow(void *arg)
{
    for (int i = 0; i < WIRE_DEVS; i++) {
        if (devs[i].used && !low_now[devs[i].gpio]) {
            pin_drive(devs[i].gpio, wire_level(devs[i].gpio));
        }
    }
    if (now_ns() < busy_until) {
        timer_set(&follow, now_ns() + WIRE_STEP);
    }
}

void wire_master(int gpio, bool low)
{
    int64_t t = now_ns();

    if (low_now[gpio] == low) {
        return;
    }
    low_now[gpio] = low;
    if (low) {
        fell[gpio] = t;
    }
    for (int i = 0; i < WIRE_DEVS; i++) {
        WireDev *d = &devs[i];
        if (!d->used || d->gpio != gpio) {
            continue;
        }
        if (d->kind == WIRE_DHT) {
            if (!low && t - fell[gpio] >= 500 * US) { /* the start signal */
                d->answer_at = t;
            } else if (low) {
                d->answer_at = -1;
            }
            continue;
        }
        if (low) {
            /* A slot starts: in a read slot, a 0 holds the line for 30 us */
            d->sending = d->state == OW_SEND || (d->state == OW_SEARCH && d->search_step < 2);
            d->hold_until = d->sending && !ow_bit_out(d) ? t + 30 * US : 0;
        } else {
            ow_slot(d, t - fell[gpio], t);
        }
    }
    busy_until = t + WIRE_BUSY;
    follow.fire = wire_follow;
    timer_set(&follow, t + WIRE_STEP / 2);
}

static bool hex_bytes(const char *hex, uint8_t *out, size_t len)
{
    static Bytes b;

    if (!hex || !bytes_unhex(&b, hex) || b.len != len) {
        return false;
    }
    memcpy(out, b.data, len);
    return true;
}

const char *wire_dev(const Json *in)
{
    int64_t gpio = json_int(in, "gpio", -1);
    const char *kind = json_text(in, "type");
    WireDev *d = NULL, *free_dev = NULL;
    uint8_t rom[8] = { 0 };
    bool ds = kind && !strcmp(kind, "ds18b20");

    if (!pin_exists(gpio)) {
        return "wire_dev: this board has no such digital pin";
    }
    if (!kind || (!ds && strcmp(kind, "dht"))) {
        return "wire_dev: type ds18b20 or dht";
    }
    if (ds && !hex_bytes(json_text(in, "rom"), rom, 8)) {
        return "wire_dev: a ds18b20 needs its rom, 8 bytes in hex";
    }
    for (int i = 0; i < WIRE_DEVS; i++) {
        WireDev *e = &devs[i];
        if (!e->used) {
            free_dev = free_dev ? free_dev : e;
        } else if (e->gpio == gpio
                   && (!ds || (e->kind == WIRE_DS18B20 && !memcmp(e->rom, rom, 8)))) {
            d = e;
            break;
        }
    }
    if (!d) {
        if (!free_dev) {
            return "wire_dev: too many parts";
        }
        d = free_dev;
        memset(d, 0, sizeof(*d));
        d->used = true;
        d->gpio = gpio;
        d->kind = ds ? WIRE_DS18B20 : WIRE_DHT;
        d->th = 0x4B;
        d->tl = 0x46;
        d->config = 0x7F;
        d->answer_at = -1;
        memcpy(d->rom, rom, 8);
        pin_drive(gpio, true);  /* the line's pull-up */
    }
    if (ds) {
        d->temp_raw = json_int(in, "temp_raw", 0x0550);
    } else if (!hex_bytes(json_text(in, "data"), d->data, 5)) {
        return "wire_dev: a dht needs its data, 5 bytes in hex";
    }
    return NULL;
}
