/*
 * domiot-avr: SPI, the chip's own or made by the program (shiftOut and the like).
 * License: GPL-3.0-or-later, see domiot.h.
 *
 * The bytes the firmware sends go to domIOT in one "spi" message until a pin changes
 * (a chip select, a screen's D/C), which keeps them in order with the pins. The MFRC522
 * (RC522) RFID reader answers at once: the same model as DomIOT-qemu's
 * domiot_spi_dev.c, with an ISO 14443-A card.
 */

#include <string.h>

#include "avr_spi.h"
#include "domiot.h"

#define SPCR 0x4C
#define DORD 0x20
#define SPE 0x40

enum {
    CommandReg = 0x01, ComIEnReg = 0x02, DivIEnReg = 0x03, ComIrqReg = 0x04,
    DivIrqReg = 0x05, ErrorReg = 0x06, Status1Reg = 0x07, Status2Reg = 0x08,
    FIFODataReg = 0x09, FIFOLevelReg = 0x0A, ControlReg = 0x0C,
    BitFramingReg = 0x0D, CollReg = 0x0E, CRCResultRegH = 0x21,
    CRCResultRegL = 0x22, VersionReg = 0x37,
};
enum { CMD_IDLE = 0x0, CMD_CALC_CRC = 0x3, CMD_TRANSCEIVE = 0xC, CMD_SOFT_RESET = 0xF };
enum { IRQ_TX = 0x40, IRQ_RX = 0x20, IRQ_IDLE = 0x10, IRQ_ERR = 0x02, IRQ_TIMER = 0x01 };
enum { CARD_IDLE, CARD_READY, CARD_ACTIVE, CARD_HALT };

#define FIFO_SIZE 64

typedef struct Rc522 {
    bool used;
    int cs;
    bool selected;
    int pos;            /* bytes of the frame so far */
    bool read;
    uint8_t addr;
    uint8_t regs[64];
    uint8_t fifo[FIFO_SIZE];
    int fifo_len;
    uint8_t uid[10];
    int uid_len;        /* 0: no card */
    int card;
} Rc522;

static Rc522 reader;

static uint16_t crc_a(const uint8_t *data, int n)
{
    uint16_t crc = 0x6363;

    for (int i = 0; i < n; i++) {
        uint8_t b = data[i] ^ (crc & 0xFF);

        b ^= b << 4;
        crc = (crc >> 8) ^ ((uint16_t)b << 8) ^ ((uint16_t)b << 3) ^ (b >> 4);
    }
    return crc;
}

static void rc522_reset(Rc522 *r)
{
    memset(r->regs, 0, sizeof(r->regs));
    r->regs[CommandReg] = 0x20;
    r->regs[ComIEnReg] = 0x80;
    r->regs[ComIrqReg] = 0x14;
    r->regs[FIFOLevelReg] = 0;
    r->regs[ControlReg] = 0x10;
    r->regs[VersionReg] = 0x92;  /* MFRC522 v2.0 */
    r->fifo_len = 0;
}

static void fifo_put(Rc522 *r, const uint8_t *data, int n)
{
    for (int i = 0; i < n && r->fifo_len < FIFO_SIZE; i++) {
        r->fifo[r->fifo_len++] = data[i];
    }
}

/* What the card answers to the bytes the reader sent; -1: nothing (a timeout) */
static int card_answer(Rc522 *r, const uint8_t *in, int n, uint8_t *out)
{
    if (!r->uid_len || n < 1) {
        return -1;
    }
    if (n == 1 && (in[0] == 0x26 || in[0] == 0x52)) {     /* REQA, WUPA */
        if (r->card == CARD_HALT && in[0] == 0x26) {
            return -1;
        }
        r->card = CARD_READY;
        out[0] = 0x04;      /* ATQA: a single size UID */
        out[1] = 0x00;
        return 2;
    }
    if (r->card == CARD_IDLE || r->card == CARD_HALT) {
        return -1;
    }
    if (n == 2 && in[0] == 0x93 && in[1] == 0x20) {         /* anticollision CL1 */
        memcpy(out, r->uid, 4);
        out[4] = r->uid[0] ^ r->uid[1] ^ r->uid[2] ^ r->uid[3];
        return 5;
    }
    if (n == 9 && in[0] == 0x93 && in[1] == 0x70) {         /* SELECT CL1 */
        uint16_t crc;

        if (memcmp(in + 2, r->uid, 4)) {
            return -1;
        }
        r->card = CARD_ACTIVE;
        out[0] = 0x08;      /* SAK: MIFARE Classic 1K, UID complete */
        crc = crc_a(out, 1);
        out[1] = crc & 0xFF;
        out[2] = crc >> 8;
        return 3;
    }
    if (n >= 2 && in[0] == 0x50 && in[1] == 0x00) {         /* HLTA */
        r->card = CARD_HALT;
        return -1;
    }
    return -1;
}

static void rc522_transceive(Rc522 *r)
{
    uint8_t in[FIFO_SIZE], out[16];
    int n = r->fifo_len, m;

    memcpy(in, r->fifo, n);
    r->fifo_len = 0;
    r->regs[BitFramingReg] &= ~0x80;   /* StartSend clears */
    m = card_answer(r, in, n, out);
    r->regs[ComIrqReg] |= IRQ_TX;
    r->regs[ErrorReg] = 0;
    r->regs[ControlReg] = (r->regs[ControlReg] & ~7);  /* RxLastBits: whole bytes */
    if (m < 0) {
        r->regs[ComIrqReg] |= IRQ_TIMER;
        return;
    }
    fifo_put(r, out, m);
    r->regs[ComIrqReg] |= IRQ_RX | IRQ_IDLE;
}

static void rc522_command(Rc522 *r, uint8_t value)
{
    uint8_t cmd = value & 0x0F;

    r->regs[CommandReg] = value;
    switch (cmd) {
    case CMD_SOFT_RESET:
        rc522_reset(r);
        r->regs[CommandReg] = 0x20;
        break;
    case CMD_CALC_CRC: {
        uint16_t crc = crc_a(r->fifo, r->fifo_len);

        r->regs[CRCResultRegH] = crc >> 8;
        r->regs[CRCResultRegL] = crc & 0xFF;
        r->regs[DivIrqReg] |= 0x04;    /* CRCIRq */
        r->regs[Status1Reg] |= 0x20;   /* CRCReady */
        r->regs[CommandReg] = (value & 0xF0) | CMD_IDLE;
        break;
    }
    case CMD_TRANSCEIVE:
        if (r->regs[BitFramingReg] & 0x80) {
            rc522_transceive(r);
        }
        break;
    default:
        break;
    }
}

static uint8_t rc522_read(Rc522 *r, uint8_t addr)
{
    switch (addr) {
    case FIFODataReg: {
        uint8_t b = 0;

        if (r->fifo_len) {
            b = r->fifo[0];
            memmove(r->fifo, r->fifo + 1, --r->fifo_len);
        }
        return b;
    }
    case FIFOLevelReg:
        return r->fifo_len;
    default:
        return r->regs[addr & 0x3F];
    }
}

static void rc522_write(Rc522 *r, uint8_t addr, uint8_t value)
{
    switch (addr) {
    case CommandReg:
        rc522_command(r, value);
        break;
    case ComIrqReg:
    case DivIrqReg:
        if (value & 0x80) {
            r->regs[addr] |= value & 0x7F;
        } else {
            r->regs[addr] &= ~value;
        }
        break;
    case FIFODataReg:
        fifo_put(r, &value, 1);
        break;
    case FIFOLevelReg:
        if (value & 0x80) {
            r->fifo_len = 0;
        }
        break;
    case BitFramingReg:
        r->regs[addr] = value;
        if ((value & 0x80) && (r->regs[CommandReg] & 0x0F) == CMD_TRANSCEIVE) {
            rc522_transceive(r);
        }
        break;
    case VersionReg:
        break;
    default:
        r->regs[addr & 0x3F] = value;
        break;
    }
}

static uint8_t rc522_byte(Rc522 *r, uint8_t mosi)
{
    uint8_t miso = 0;

    if (r->pos == 0) {
        r->read = mosi & 0x80;
        r->addr = (mosi >> 1) & 0x3F;
    } else if (r->read) {
        miso = rc522_read(r, r->addr);
        if (mosi & 0x80) {
            r->addr = (mosi >> 1) & 0x3F;
        }
    } else {
        rc522_write(r, r->addr, mosi);
    }
    r->pos++;
    return miso;
}

/* --- The bus ------------------------------------------------------------------------ */

static avr_irq_t *irq;
static Bytes sent;
static int64_t sent_at;

static struct {
    int sck, mosi;   /* -1: none */
    bool clock;
    uint8_t byte;
    int bits;
} soft = { .sck = -1, .mosi = -1 };

void spi_flush(void)
{
    if (sent.len) {
        say_part("{\"msg\":\"spi\",\"t\":%lld,\"bus\":0,\"data\":\"", (long long)sent_at);
        say_hex(sent.data, sent.len);
        say_part("\"}");
        say_end();
        sent.len = 0;
    }
}

/* A byte on the bus; what the selected device answers */
static uint8_t transfer(uint8_t byte)
{
    if (!sent.len) {
        sent_at = now_ns();
    }
    bytes_add(&sent, &byte, 1);
    if (sent.len >= 4096) {
        spi_flush();
    }
    return reader.used && reader.selected ? rc522_byte(&reader, byte) : 0;
}

static uint8_t turned(uint8_t b)
{
    b = b >> 4 | b << 4;
    b = (b & 0xCC) >> 2 | (b & 0x33) << 2;
    return (b & 0xAA) >> 1 | (b & 0x55) << 1;
}

static void on_byte(avr_irq_t *i, uint32_t value, void *param)
{
    bool lsb_first = avr->data[SPCR] & DORD;
    uint8_t answer = transfer(lsb_first ? turned(value) : value);

    avr_raise_irq(irq + SPI_IRQ_INPUT, lsb_first ? turned(answer) : answer);
}

bool spi_pin(int gpio, bool level)
{
    if (gpio == soft.mosi) {
        return true;
    }
    if (gpio == soft.sck) {
        if (level && !soft.clock && !(avr->data[SPCR] & SPE)) {
            soft.byte = soft.byte << 1 | pin_level(soft.mosi);
            if (++soft.bits == 8) {
                soft.bits = 0;
                transfer(soft.byte);
            }
        }
        soft.clock = level;
        return true;
    }
    spi_flush();
    soft.bits = 0;       /* a chip select: a new byte starts */
    if (reader.used && gpio == reader.cs) {
        reader.selected = !level;
        reader.pos = 0;
    }
    return false;
}

const char *spi_setup(const Json *in)
{
    const Json *j = json_get(in, "soft_spi");
    int64_t sck = json_int(j, "sck", -1), mosi = json_int(j, "mosi", -1);

    if (!j) {
        return NULL;
    }
    if (!pin_exists(sck) || !pin_exists(mosi) || sck == mosi) {
        return "setup: soft_spi needs two digital pins, sck and mosi";
    }
    soft.sck = sck;
    soft.mosi = mosi;
    return NULL;
}

const char *spi_dev(const Json *in)
{
    Rc522 *r = &reader;
    const char *type = json_text(in, "type"), *uid = json_text(in, "uid");
    int64_t cs = json_int(in, "cs", -1);
    static Bytes b;

    if (!type || strcmp(type, "rc522")) {
        return "spi_dev: the only type is rc522";
    }
    if (!pin_exists(cs)) {
        return "spi_dev: cs is the pin of its chip select";
    }
    if (!bytes_unhex(&b, uid ? uid : "") || (b.len != 0 && b.len != 4)) {
        return "spi_dev: uid is 4 bytes in hex, or empty for no card";
    }
    if (!r->used || r->cs != cs) {
        memset(r, 0, sizeof(*r));
        rc522_reset(r);
        r->used = true;
        r->cs = cs;
    }
    if ((size_t)r->uid_len != b.len || (b.len && memcmp(r->uid, b.data, b.len))) {
        if (b.len) {
            memcpy(r->uid, b.data, b.len);
        }
        r->uid_len = b.len;
        r->card = CARD_IDLE;
    }
    return NULL;
}

void spi_init(void)
{
    irq = avr_io_getirq(avr, AVR_IOCTL_SPI_GETIRQ(0), 0);
    avr_irq_register_notify(irq + SPI_IRQ_OUTPUT, on_byte, NULL);
}
