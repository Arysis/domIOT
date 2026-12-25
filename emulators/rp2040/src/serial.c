/*
 * domiot-rp2040: the chip's two UARTs, two SPIs and two I2Cs. The parts on them are in
 * ../common. License: GPL-3.0-or-later, see rp2040.h.
 *
 * domIOT's UART 0 is the serial monitor, on the USB port (usb.c); the chip's UART0 and
 * UART1, the Arduino core's Serial1 and Serial2, are its 1 and 2.
 */

#include <string.h>

#include "rp2040.h"

/* --- UARTs ------------------------------------------------------------------------------------ */

#define UART_FIFO 32

static struct {
    u32 whole, part, line, control, levels, enabled, dma;
    uint8_t got[UART_FIFO];
    int count;
    bool lost;
    int64_t free_at;               /* when everything sent is gone */
} uarts[2];

static int64_t byte_time(int n)
{
    double divider = uarts[n].whole + uarts[n].part / 64.0;

    return divider > 0 ? (int64_t)(10e9 * 16 * divider / clock_peripheral()) : 1000;
}

/* The bytes still to go, the one on the wire included */
static int to_send(int n)
{
    int64_t left = uarts[n].free_at - now_ns();

    return left <= 0 ? 0 : (int)((left + byte_time(n) - 1) / byte_time(n));
}

static u32 uart_raised(int n)
{
    return (to_send(n) <= 16 ? 0x20u : 0) | (uarts[n].count ? 0x50u : 0) | (uarts[n].lost ? 0x400u : 0);
}

static void uart_interrupts(int n)
{
    irq_line(IRQ_UART0 + n, uart_raised(n) & uarts[n].enabled);
}

bool uart_ready(int n, bool send)
{
    return send ? to_send(n) <= UART_FIFO : uarts[n].count > 0;
}

bool uart_exists(int uart)
{
    return uart >= 0 && uart < 3;
}

int64_t uart_give(int uart, uint8_t byte)
{
    int n = uart - 1;

    if (!uart) {
        return usb_give(byte);
    }
    if ((uarts[n].control & 0x201) == 0x201) {   /* on, and it listens */
        if (uarts[n].count < UART_FIFO) {
            uarts[n].got[uarts[n].count++] = byte;
        } else {
            uarts[n].lost = true;
        }
        uart_interrupts(n);
        dma_run();
    }
    return byte_time(n);
}

u32 uart_read(int n, u32 offset)
{
    u32 v;

    switch (offset) {
    case 0x00:
        if (!uarts[n].count) {
            return 0;
        }
        v = uarts[n].got[0];
        memmove(uarts[n].got, uarts[n].got + 1, --uarts[n].count);
        uart_interrupts(n);
        return v;
    case 0x18:
        return (to_send(n) ? 8u : 0x80u) | (uarts[n].count ? 0 : 0x10u)
            | (to_send(n) > UART_FIFO ? 0x20u : 0) | (uarts[n].count == UART_FIFO ? 0x40u : 0);
    case 0x24:
        return uarts[n].whole;
    case 0x28:
        return uarts[n].part;
    case 0x2C:
        return uarts[n].line;
    case 0x30:
        return uarts[n].control;
    case 0x34:
        return uarts[n].levels;
    case 0x38:
        return uarts[n].enabled;
    case 0x3C:
        return uart_raised(n);
    case 0x40:
        return uart_raised(n) & uarts[n].enabled;
    case 0x48:
        return uarts[n].dma;
    }
    return 0;
}

void uart_write(int n, u32 offset, u32 value, u32 raw)
{
    int64_t now = now_ns();

    switch (offset) {
    case 0x00:
        if (uarts[n].control & 1) {
            uarts[n].free_at = (uarts[n].free_at > now ? uarts[n].free_at : now) + byte_time(n);
            uart_sent(n + 1, value);
        }
        break;
    case 0x24:
        uarts[n].whole = value & 0xFFFF;
        break;
    case 0x28:
        uarts[n].part = value & 63;
        break;
    case 0x2C:
        uarts[n].line = value;
        break;
    case 0x30:
        uarts[n].control = value;
        break;
    case 0x34:
        uarts[n].levels = value;
        break;
    case 0x38:
        uarts[n].enabled = value & 0x7FF;
        break;
    case 0x44:
        uarts[n].lost = uarts[n].lost && !(raw & 0x400);
        break;
    case 0x48:
        uarts[n].dma = value;
        break;
    }
    uart_interrupts(n);
}

/* --- SPIs --------------------------------------------------------------------------------------- */

#define SPI_FIFO 8
#define SPI_ANSWERS 32

static struct {
    u32 control0, control1, prescale, enabled, dma;
    struct {
        u32 value;
        int64_t at;                /* when its last bit is in */
    } got[SPI_ANSWERS];
    int count;
    int64_t free_at;
    Timer next;                    /* for the DMA and the interrupts, that do not look by themselves */
} spis[2];

static int64_t frame_time(int n)
{
    u32 bits = (spis[n].control0 & 15) + 1;
    double divider = (double)(spis[n].prescale ? spis[n].prescale : 2)
        * (1 + (spis[n].control0 >> 8 & 0xFF));

    return (int64_t)(bits * divider * 1e9 / clock_peripheral());
}

static int in_flight(int n)
{
    int64_t left = spis[n].free_at - now_ns(), one = frame_time(n);

    return left <= 0 ? 0 : one ? (int)((left + one - 1) / one) : 1;
}

static int arrived(int n)
{
    int count = 0;

    while (count < spis[n].count && spis[n].got[count].at <= now_ns()) {
        count++;
    }
    return count;
}

static u32 spi_raised(int n)
{
    return (in_flight(n) <= SPI_FIFO / 2 ? 8 : 0) | (arrived(n) >= SPI_FIFO / 2 ? 4 : 0);
}

static void on_spi_frame(void *arg)
{
    int n = (int)(intptr_t)arg;

    irq_line(18 + n, spi_raised(n) & spis[n].enabled);
    dma_run();
}

static void spi_await(int n)
{
    int64_t now = now_ns(), at = spis[n].count && spis[n].got[0].at > now ? spis[n].got[0].at
        : spis[n].free_at > now ? now + frame_time(n) : 0;

    if (at && (spis[n].dma || spis[n].enabled) && !spis[n].next.armed) {
        spis[n].next.fire = on_spi_frame;
        spis[n].next.arg = (void *)(intptr_t)n;
        timer_set(&spis[n].next, at);
    }
}

bool spi_ready(int n, bool send)
{
    bool ready = send ? in_flight(n) < SPI_FIFO : arrived(n) > 0;

    if (!ready) {
        spi_await(n);
    }
    return ready;
}

static void spi_send(int n, u32 value)
{
    int bits = (spis[n].control0 & 15) + 1, coming = in_flight(n);
    int64_t now = now_ns();
    u32 answer;

    if (!(spis[n].control1 & 2) || coming > SPI_FIFO) {
        return;                    /* off, or full */
    }
    answer = bits > 8 ? spi_transfer(n, value >> 8) << 8 : 0;
    answer |= spi_transfer(n, value);
    spis[n].free_at = (spis[n].free_at > now ? spis[n].free_at : now) + frame_time(n);
    if (spis[n].count < SPI_FIFO + coming && spis[n].count < SPI_ANSWERS) {
        spis[n].got[spis[n].count].value = answer;
        spis[n].got[spis[n].count++].at = spis[n].free_at;
    }
    spi_await(n);
}

u32 spi_read(int n, u32 offset)
{
    static const uint8_t identity[] = { 0x22, 0x10, 0x34, 0x00, 0x0D, 0xF0, 0x05, 0xB1 };
    u32 v;

    switch (offset) {
    case 0x00:
        return spis[n].control0;
    case 0x04:
        return spis[n].control1;
    case 0x08:
        if (!arrived(n)) {
            return 0;
        }
        v = spis[n].got[0].value;
        memmove(spis[n].got, spis[n].got + 1, --spis[n].count * sizeof(spis[n].got[0]));
        spi_await(n);
        return v;
    case 0x0C:
        return (in_flight(n) ? 0x10u : 1u) | (in_flight(n) < SPI_FIFO ? 2 : 0)
            | (arrived(n) ? 4 : 0) | (arrived(n) >= SPI_FIFO ? 8 : 0);
    case 0x10:
        return spis[n].prescale;
    case 0x14:
        return spis[n].enabled;
    case 0x18:
        return spi_raised(n);
    case 0x1C:
        return spi_raised(n) & spis[n].enabled;
    case 0x24:
        return spis[n].dma;
    }
    return offset >= 0xFE0 ? identity[(offset - 0xFE0) / 4] : 0;
}

void spi_write(int n, u32 offset, u32 value)
{
    switch (offset) {
    case 0x00:
        spis[n].control0 = value & 0xFFFF;
        break;
    case 0x04:
        spis[n].control1 = value & 15;
        break;
    case 0x08:
        spi_send(n, value & ((2u << (spis[n].control0 & 15)) - 1));
        break;
    case 0x10:
        spis[n].prescale = value & 0xFE;
        break;
    case 0x14:
        spis[n].enabled = value & 15;
        break;
    case 0x24:
        spis[n].dma = value & 3;
        dma_run();
        break;
    }
    if (spis[n].enabled) {
        irq_line(18 + n, spi_raised(n) & spis[n].enabled);
    }
}

/* --- I2Cs, as masters -------------------------------------------------------------------------------- */

#define I2C_FIFO 16

enum { TX_ABORT = 0x40, STOPPED = 0x200, STARTED = 0x400, RX_OVER = 2, RX_UNDER = 1, TX_OVER = 8 };

static struct {
    u32 kept[64];                  /* the settings nobody plays */
    u32 commands[I2C_FIFO], got[I2C_FIFO];
    int command_count, got_count;
    bool on, busy, active, reading;
    u32 raised, abort_why;
    Timer done;                    /* of the byte on the wire */
} iics[2];

#define CONTROL (0x00 / 4)
#define TARGET (0x04 / 4)
#define MASK (0x30 / 4)
#define RX_LEVEL (0x38 / 4)
#define TX_LEVEL (0x3C / 4)

static u32 iic_raised(int n)
{
    return iics[n].raised | (iics[n].got_count > (int)iics[n].kept[RX_LEVEL] ? 4 : 0)
        | (iics[n].on && iics[n].command_count <= (int)iics[n].kept[TX_LEVEL] && !iics[n].busy ? 0x10 : 0);
}

static void iic_interrupts(int n)
{
    irq_line(IRQ_I2C0 + n, iic_raised(n) & iics[n].kept[MASK]);
}

bool iic_ready(int n, bool send)
{
    return send ? iics[n].on && iics[n].command_count < I2C_FIFO : iics[n].got_count > 0;
}

static void iic_abort(int n, u32 why)
{
    iics[n].raised |= TX_ABORT | STOPPED;
    iics[n].abort_why = why;
    iics[n].command_count = 0;
    iics[n].active = false;
    i2c_stop(n);
}

static void iic_next(int n);

/* A byte is through, with the address before it if it began a transfer */
static void on_iic_byte(void *arg)
{
    int n = (int)(intptr_t)arg;
    u32 command = iics[n].commands[0];
    bool read = command >> 8 & 1;

    iics[n].busy = false;
    memmove(iics[n].commands, iics[n].commands + 1, --iics[n].command_count * sizeof(u32));
    if (!iics[n].active || command >> 10 & 1 || read != iics[n].reading) {
        iics[n].raised |= STARTED;
        iics[n].reading = read;
        iics[n].active = i2c_start(n, iics[n].kept[TARGET] & 0x7F, read);
        if (!iics[n].active) {
            iic_abort(n, 1);       /* nobody answered to the address */
            iic_interrupts(n);
            return;
        }
    }
    if (!read) {
        i2c_write(n, command);
    } else if (iics[n].got_count < I2C_FIFO) {
        iics[n].got[iics[n].got_count++] = i2c_read(n);
    } else {
        iics[n].raised |= RX_OVER;
    }
    if (command >> 9 & 1) {
        i2c_stop(n);
        iics[n].active = false;
        iics[n].raised |= STOPPED;
    }
    iic_next(n);
    iic_interrupts(n);
    dma_run();
}

static void iic_next(int n)
{
    const u32 *k = iics[n].kept;
    bool fast = (k[CONTROL] >> 1 & 3) != 1;
    u32 bit = fast ? k[0x1C / 4] + k[0x20 / 4] : k[0x14 / 4] + k[0x18 / 4];
    int bits = iics[n].active && !(iics[n].commands[0] >> 10 & 1) ? 9 : 19;

    if (iics[n].busy || !iics[n].on || !iics[n].command_count) {
        return;
    }
    iics[n].busy = true;
    iics[n].done.fire = on_iic_byte;
    iics[n].done.arg = (void *)(intptr_t)n;
    timer_set(&iics[n].done, now_ns() + 1 + (int64_t)(bits * (bit ? bit : 1) * 1e9 / clock_hz()));
}

static u32 cleared(int n, u32 bits)
{
    u32 before = iics[n].raised & bits;

    iics[n].raised &= ~bits;
    if (bits & TX_ABORT) {
        iics[n].abort_why = 0;
    }
    iic_interrupts(n);
    return before != 0;
}

u32 iic_read(int n, u32 offset)
{
    u32 v;

    switch (offset) {
    case 0x10:
        if (!iics[n].got_count) {
            iics[n].raised |= RX_UNDER;
            return 0;
        }
        v = iics[n].got[0];
        memmove(iics[n].got, iics[n].got + 1, --iics[n].got_count * sizeof(u32));
        iic_interrupts(n);
        return v;
    case 0x2C:
        return iic_raised(n) & iics[n].kept[MASK];
    case 0x34:
        return iic_raised(n);
    case 0x40:
        return cleared(n, 0xFFF);
    case 0x44:
        return cleared(n, RX_UNDER);
    case 0x48:
        return cleared(n, RX_OVER);
    case 0x4C:
        return cleared(n, TX_OVER);
    case 0x54:
        return cleared(n, TX_ABORT);
    case 0x60:
        return cleared(n, STOPPED);
    case 0x64:
        return cleared(n, STARTED);
    case 0x6C:
    case 0x9C:
        return iics[n].on;
    case 0x70:
        return (iics[n].active || iics[n].busy ? 0x21 : 0) | (iics[n].command_count < I2C_FIFO ? 2 : 0)
            | (iics[n].command_count ? 0 : 4) | (iics[n].got_count ? 8 : 0)
            | (iics[n].got_count == I2C_FIFO ? 0x10 : 0);
    case 0x74:
        return iics[n].command_count;
    case 0x78:
        return iics[n].got_count;
    case 0x80:
        return iics[n].abort_why;
    case 0xF8:
        return 0x3230312A;
    case 0xFC:
        return 0x44570140;
    }
    return offset < 0x100 ? iics[n].kept[offset / 4] : 0;
}

void iic_write(int n, u32 offset, u32 value)
{
    if (offset == 0x10) {
        if (iics[n].command_count < I2C_FIFO) {
            iics[n].commands[iics[n].command_count++] = value & 0x7FF;
            iic_next(n);
        } else {
            iics[n].raised |= TX_OVER;
        }
    } else if (offset == 0x6C) {
        iics[n].on = value & 1;
        if (!iics[n].on || value & 2) {   /* off, or told to give up */
            timer_stop(&iics[n].done);
            iics[n].busy = false;
            if (value & 2) {
                iic_abort(n, 1 << 16);
            }                      /* or, between a write and its read, the bus is kept */
            iics[n].command_count = iics[n].got_count = 0;
        }
    } else if (offset < 0x100) {
        iics[n].kept[offset / 4] = value;
    }
    iic_interrupts(n);
}

/* --- Restarts ------------------------------------------------------------------------------------------ */

void serial_reset(int resets)
{
    for (int n = 0; n < 2; n++) {
        if (resets >> (22 + n) & 1) {
            memset(&uarts[n], 0, sizeof(uarts[n]));
            uarts[n].control = 0x300;
            uart_interrupts(n);
        }
        if (resets >> (16 + n) & 1) {
            timer_stop(&spis[n].next);
            spis[n].control0 = spis[n].control1 = spis[n].prescale = spis[n].enabled = spis[n].dma = 0;
            spis[n].count = 0;
            spis[n].free_at = 0;
            irq_line(18 + n, false);
        }
        if (resets >> (3 + n) & 1) {
            timer_stop(&iics[n].done);
            if (iics[n].active) {
                i2c_stop(n);
            }
            memset(iics[n].kept, 0, sizeof(iics[n].kept));
            iics[n].kept[CONTROL] = 0x65;
            iics[n].command_count = iics[n].got_count = 0;
            iics[n].on = iics[n].busy = iics[n].active = false;
            iics[n].raised = iics[n].abort_why = 0;
            iic_interrupts(n);
        }
    }
}
