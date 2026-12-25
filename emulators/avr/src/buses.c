/*
 * domiot-avr: the chip's own UARTs, SPI and I2C. License: GPL-3.0-or-later, see avr.h.
 */

#include "avr_spi.h"
#include "avr_twi.h"
#include "avr_uart.h"
#include "avr.h"

#define SPCR 0x4C
#define DORD 0x20

/* The registers of each UART: UCSRnA, then UBRRnL 4 bytes on and UBRRnH */
static const int uart_registers[UARTS] = { 0xC0, 0xC8, 0xD0, 0x130 };

static avr_irq_t *uarts[UARTS], *spi, *twi;

/* --- UARTs ------------------------------------------------------------------------------ */

bool uart_exists(int uart)
{
    return uart < board->uarts;
}

int64_t uart_give(int uart, uint8_t byte)
{
    const uint8_t *r = avr->data + uart_registers[uart];
    int64_t bit = ((r[4] | (r[5] & 15) << 8) + 1) * (r[0] & 2 ? 8 : 16);

    avr_raise_irq(uarts[uart] + UART_IRQ_INPUT, byte);
    return bit * 10 * 1000000000LL / avr->frequency;
}

static void on_uart(avr_irq_t *irq, uint32_t value, void *param)
{
    uart_sent((int)((avr_irq_t **)param - uarts), value);
}

/* --- SPI -------------------------------------------------------------------------------- */

static uint8_t turned(uint8_t b)
{
    b = b >> 4 | b << 4;
    b = (b & 0xCC) >> 2 | (b & 0x33) << 2;
    return (b & 0xAA) >> 1 | (b & 0x55) << 1;
}

static void on_spi(avr_irq_t *irq, uint32_t value, void *param)
{
    bool lsb_first = avr->data[SPCR] & DORD;
    uint8_t answer = spi_transfer(0, lsb_first ? turned(value) : value);

    avr_raise_irq(spi + SPI_IRQ_INPUT, lsb_first ? turned(answer) : answer);
}

/* --- I2C -------------------------------------------------------------------------------- */

static void on_twi(avr_irq_t *irq, uint32_t value, void *param)
{
    static bool answered;      /* a device has the bus */
    avr_twi_msg_irq_t m = { .u.v = value };
    uint8_t what = m.u.twi.msg, addr = m.u.twi.addr;

    if (what & TWI_COND_STOP) {
        i2c_stop(0);
        answered = false;
    } else if (what & TWI_COND_START) {
        answered = i2c_start(0, addr >> 1, addr & 1);
        if (answered) {
            avr_raise_irq(twi + TWI_IRQ_INPUT, avr_twi_irq_msg(TWI_COND_ACK, addr, 1));
        }
    } else if (answered && what & TWI_COND_WRITE) {
        i2c_write(0, m.u.twi.data);
        avr_raise_irq(twi + TWI_IRQ_INPUT, avr_twi_irq_msg(TWI_COND_ACK, addr, 1));
    } else if (answered && what & TWI_COND_READ) {
        avr_raise_irq(twi + TWI_IRQ_INPUT, avr_twi_irq_msg(TWI_COND_READ, addr, i2c_read(0)));
    }
}

void buses_init(void)
{
    uint32_t flags = 0;

    for (int u = 0; u < board->uarts; u++) {
        /* simavr would print the lines, and slow down a program that waits for a byte */
        avr_ioctl(avr, AVR_IOCTL_UART_SET_FLAGS('0' + u), &flags);
        uarts[u] = avr_io_getirq(avr, AVR_IOCTL_UART_GETIRQ('0' + u), 0);
        avr_irq_register_notify(uarts[u] + UART_IRQ_OUTPUT, on_uart, &uarts[u]);
    }
    spi = avr_io_getirq(avr, AVR_IOCTL_SPI_GETIRQ(0), 0);
    avr_irq_register_notify(spi + SPI_IRQ_OUTPUT, on_spi, NULL);
    twi = avr_io_getirq(avr, AVR_IOCTL_TWI_GETIRQ(0), 0);
    avr_irq_register_notify(twi + TWI_IRQ_OUTPUT, on_twi, NULL);
}
