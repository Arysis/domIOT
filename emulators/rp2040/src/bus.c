/*
 * domiot-rp2040: the addresses, and the small peripherals: clocks, resets, the flash's
 * own link, chip identity. License: GPL-3.0-or-later, see rp2040.h.
 *
 * A register nobody plays keeps what is written to it, as the pads' settings do.
 */

#include <stdio.h>
#include <string.h>

#include "rp2040.h"

uint8_t ram[RAM_SIZE + GUARD], flash[FLASH_SIZE + GUARD], rom[ROM_SIZE + GUARD];
uint8_t usb_ram[0x1000];

static uint8_t cache_ram[0x4000];      /* the flash's cache, when a program uses it as RAM */

#define BLOCKS 28                      /* of 16 KB from 0x40000000: the APB peripherals */

static u32 kept[BLOCKS][0x400];

/* Blocks of the APB */
enum {
    SYSINFO = 0, CLOCKS = 2, RESETS = 3, PSM = 4, IO_BANK0 = 5, IO_QSPI = 6, PADS = 7,
    XOSC = 9, PLL_SYS = 10, PLL_USB = 11, UART0 = 13, UART1 = 14, SPI0 = 15, SPI1 = 16,
    I2C0 = 17, I2C1 = 18, ADC = 19, PWM = 20, TIMER = 21, WATCHDOG = 22, RTC = 23,
    ROSC = 24, VREG = 25, TBMAN = 27,
};

/* --- The clocks ---------------------------------------------------------------------------- */

#define CRYSTAL 12e6
#define RING 6.5e6

#define REF_CTRL (0x30 / 4)
#define SYS_CTRL (0x3C / 4)
#define SYS_DIV (0x40 / 4)
#define PERI_CTRL (0x48 / 4)

static double pll(int block)
{
    const u32 *p = kept[block];
    u32 ref = p[0] & 63, after = (p[3] >> 16 & 7) * (p[3] >> 12 & 7);

    return after ? CRYSTAL / (ref ? ref : 1) * (p[2] & 0xFFF) / after : 0;
}

static double clock_sys(void)
{
    const u32 *p = kept[CLOCKS];
    double hz, divider = p[SYS_DIV] >> 8 ? p[SYS_DIV] / 256.0 : 65536;

    if (p[SYS_CTRL] & 1) {
        static const double fixed[] = { 0, 0, RING, CRYSTAL };
        int source = p[SYS_CTRL] >> 5 & 7;

        hz = source == 0 ? pll(PLL_SYS) : source == 1 ? pll(PLL_USB)
            : source < 4 ? fixed[source] : 0;
    } else {
        int source = p[REF_CTRL] & 3;

        hz = source == 0 ? RING : source == 2 ? CRYSTAL : pll(PLL_USB);
    }
    return hz / divider;
}

double clock_peripheral(void)
{
    switch (kept[CLOCKS][PERI_CTRL] >> 5 & 7) {
    case 1:
        return pll(PLL_SYS);
    case 2:
        return pll(PLL_USB);
    case 3:
        return RING;
    case 4:
        return CRYSTAL;
    }
    return clock_hz();
}

/* --- The flash's own link: the few commands programs send to it ----------------------------- */

static struct {
    uint8_t answers[32];
    int first, count;
    int sent;                          /* bytes of the command in progress */
    uint8_t command;
} link;

static void flash_hears(uint8_t byte)
{
    static const uint8_t identity[] = { 0xEF, 0x40, 0x15 };   /* a Winbond W25Q16 */
    static const uint8_t serial[] = { 0xE6, 0x60, 0xD0, 0x31, 0x02, 0x04, 0x05, 0x01 };
    uint8_t answer = 0;
    int n = link.sent++;

    if (n == 0) {
        link.command = byte;
    } else if (link.command == 0x9F && n <= 3) {
        answer = identity[n - 1];
    } else if (link.command == 0x4B && n >= 5 && n < 13) {
        answer = serial[n - 5];
    }
    if (link.count < LEN(link.answers)) {
        link.answers[(link.first + link.count++) % LEN(link.answers)] = answer;
    }
}

static u32 link_read(u32 offset)
{
    uint8_t v;

    switch (offset) {
    case 0x24:
        return link.count;
    case 0x28:
        return 6 | (link.count ? 8 : 0);   /* room to send, nothing left to send */
    case 0x58:
        return 0x51535049;
    case 0x60:
        if (!link.count) {
            return 0;
        }
        v = link.answers[link.first];
        link.first = (link.first + 1) % LEN(link.answers);
        link.count--;
        return v;
    }
    return 0;
}

static void link_write(u32 offset, u32 value)
{
    if (offset == 0x60) {
        flash_hears(value);
    } else if (offset == 8 && !(value & 1)) {
        link.count = 0;
    }
}

/* --- The small peripherals ------------------------------------------------------------------- */

static void resets_changed(u32 before, u32 now)
{
    u32 began = now & ~before;

    if (began & 1 << 0) {
        adc_reset();
    }
    if (began & 1 << 2) {
        dma_reset();
    }
    if (began & 1 << 10) {
        pio_reset(0);
    }
    if (began & 1 << 11) {
        pio_reset(1);
    }
    if (began & 1 << 14) {
        pwm_reset();
    }
    if (began & 1 << 21) {
        timers_reset(false);
    }
    if (began & 1 << 24) {
        usb_reset();
    }
    serial_reset(began);
}

/* The next bit of the chip's noise: the same at each run, so that a run can be repeated */
static u32 noise(void)
{
    static u32 state = 0x2040CAFE;

    state ^= state << 13;
    state ^= state >> 17;
    state ^= state << 5;
    return state >> 7 & 1;
}

static u32 small_read(int block, u32 offset)
{
    u32 v = kept[block][offset / 4];

    switch (block) {
    case SYSINFO:
        return offset == 0 ? 0x20002927 : offset == 0x40 ? 0x00000000 : 2;   /* B2, a chip */
    case CLOCKS:
        if (offset < 0x78 && offset % 12 == 8) {       /* SELECTED */
            u32 control = kept[block][offset / 4 - 2];

            return offset == 0x38 ? 1u << (control & 3) : offset == 0x44 ? 1u << (control & 1) : 1;
        }
        return offset == 0x98 ? 0x10 : v;              /* the frequency counter is done */
    case RESETS:
        return offset == 8 ? ~kept[block][0] & 0x1FFFFFF : v;
    case PSM:
        return offset == 12 ? 0x1FFFF & ~kept[block][1] : v;
    case XOSC:
        return offset == 4 ? 0x80001000 : offset == 0x1C ? 0 : v;
    case PLL_SYS:
    case PLL_USB:
        return offset == 0 ? v | 0x80000000 : v;       /* locked */
    case RTC:
        return offset == 12 ? (v & ~2) | (v & 1) << 1 : v;
    case ROSC:
        return offset == 0x18 ? 0x80001000 : offset == 0x1C ? noise() : v;
    case VREG:
        return offset == 0 ? v | 0x1000 : v;           /* the voltage is right */
    case TBMAN:
        return 1;                                      /* a chip, not a simulation */
    }
    return v;
}

static void small_write(int block, u32 offset, u32 value)
{
    u32 before = kept[block][offset / 4];

    kept[block][offset / 4] = value;
    if (block == CLOCKS || block == PLL_SYS || block == PLL_USB) {
        clock_set(clock_sys());
    } else if (block == RESETS && offset == 0) {
        resets_changed(before, value);
    } else if (block == PSM && offset == 4) {
        if (value & 1 << 16) {
            core_reset(&cores[1]);
        } else if (before & 1 << 16) {
            core1_released();
        }
    } else if (block == IO_QSPI && offset == 12) {
        link.sent = 0;                                 /* the flash's selection moved */
    }
}

void bus_reset(void)
{
    memset(kept, 0, sizeof(kept));
    kept[CLOCKS][SYS_DIV] = 0x100;
    kept[RESETS][0] = 0x1FFFFFF;
    kept[PLL_SYS][3] = kept[PLL_USB][3] = 0x77000;
    kept[PLL_SYS][0] = kept[PLL_USB][0] = 1;
    memset(&link, 0, sizeof(link));
    clock_set(RING);
}

/* --- The addresses ----------------------------------------------------------------------------- */

static u32 apb_read(int block, u32 offset)
{
    switch (block) {
    case IO_BANK0:
        return gpio_read(offset);
    case PADS:
        return pads_read(offset);
    case UART0:
    case UART1:
        return uart_read(block - UART0, offset);
    case SPI0:
    case SPI1:
        return spi_read(block - SPI0, offset);
    case I2C0:
    case I2C1:
        return iic_read(block - I2C0, offset);
    case ADC:
        return adc_read(offset);
    case PWM:
        return pwm_read(offset);
    case TIMER:
        return timer_read(offset);
    case WATCHDOG:
        return watchdog_read(offset);
    }
    return small_read(block, offset);
}

static void apb_write(int block, u32 offset, u32 value, u32 raw)
{
    switch (block) {
    case IO_BANK0:
        gpio_write(offset, value, raw);
        break;
    case PADS:
        pads_write(offset, value);
        break;
    case UART0:
    case UART1:
        uart_write(block - UART0, offset, value, raw);
        break;
    case SPI0:
    case SPI1:
        spi_write(block - SPI0, offset, value);
        break;
    case I2C0:
    case I2C1:
        iic_write(block - I2C0, offset, value);
        break;
    case ADC:
        adc_write(offset, value, raw);
        break;
    case PWM:
        pwm_write(offset, value, raw);
        break;
    case TIMER:
        timer_write(offset, value, raw);
        break;
    case WATCHDOG:
        watchdog_write(offset, value);
        break;
    default:
        small_write(block, offset, value);
    }
}

static void bad_address(u32 addr, const char *verb)
{
    char why[160];

    snprintf(why, sizeof(why), "it %s the address 0x%08x, where there is nothing (a null or "
             "damaged pointer)", verb, (unsigned)addr);
    core_crash(core, why);
}

/* A register, less its atomic aliases */
static bool peripheral_read(u32 addr, u32 *v)
{
    u32 offset = addr & 0xFFF;

    if (addr >> 16 >= 0x4000 && addr >> 16 <= 0x4006) {
        *v = apb_read((addr - 0x40000000) >> 14, offset & ~3);
    } else if (addr >> 16 == 0x5000) {
        *v = dma_read(offset);
    } else if (addr >> 16 == 0x5011) {
        *v = usb_read(offset);
    } else if (addr >> 16 == 0x5020 || addr >> 16 == 0x5030) {
        *v = pio_read(addr >> 16 == 0x5030, offset);
    } else {
        return false;
    }
    return true;
}

u32 io_read(u32 addr)
{
    u32 v;

    addr &= ~3;
    if (addr >> 28 == 13) {
        return sio_read(addr & 0xFFF);
    }
    if (peripheral_read(addr, &v)) {
        return v;
    }
    if (addr < ROM_SIZE) {
        return word_at(rom + addr);
    }
    if (addr >> 12 == 0x50100) {
        return word_at(usb_ram + (addr & 0xFFF));
    }
    if (addr >> 16 == 0xE000) {
        return ppb_read(addr & 0xFFFF);
    }
    switch (addr >> 24) {
    case 0x14:                         /* the cache's settings */
        return addr & 0xFFF ? ((addr & 0xFFF) == 8 ? 3 : 0) : 3;
    case 0x15:
        return word_at(cache_ram + (addr & 0x3FFF));
    case 0x18:
        return link_read(addr & 0xFFF);
    }
    bad_address(addr, "read");
    return 0;
}

/* A narrow write reaches a peripheral repeated over the 32 bits; memory takes its bytes */
void io_write(u32 addr, u32 value, int size)
{
    u32 wide = size == 4 ? value : size == 2 ? (value & 0xFFFF) * 0x10001 : (value & 0xFF) * 0x01010101;
    u32 word = addr & ~3, offset = word & 0xFFF;
    uint8_t *memory = NULL;

    if (addr >> 28 == 13) {
        sio_write(offset, wide);
        return;
    }
    if (addr >> 12 == 0x50100) {
        memory = usb_ram;
    } else if (addr >> 24 == 0x15) {
        memory = cache_ram;
        offset = word & 0x3FFF;
    } else if (addr >> 28 == 4 || addr >> 28 == 5) {
        int how = word >> 12 & 3;      /* the atomic aliases: plain, XOR, set, clear */
        u32 now = 0;

        if (how && !peripheral_read(word, &now)) {
            bad_address(addr, "wrote to");
            return;
        }
        now = how == 0 ? wide : how == 1 ? now ^ wide : how == 2 ? now | wide : now & ~wide;
        if (word >> 16 <= 0x4006) {
            apb_write((word - 0x40000000) >> 14, offset, now, wide);
        } else if (word >> 16 == 0x5000) {
            dma_write(offset, now, wide);
        } else if (word >> 16 == 0x5011) {
            usb_write(offset, now, wide);
        } else if (word >> 16 == 0x5020 || word >> 16 == 0x5030) {
            pio_write(word >> 16 == 0x5030, offset, now, wide);
        } else {
            bad_address(addr, "wrote to");
        }
        return;
    }
    if (memory) {
        for (int i = 0; i < size; i++) {
            memory[offset + (addr & 3) + i] = value >> 8 * i;
        }
        if (memory == usb_ram && offset >= 0x80 && offset < 0x100) {
            usb_buffer_control(offset);
        }
    } else if (addr >> 16 == 0xE000) {
        ppb_write(addr & 0xFFFC, wide);
    } else if (addr >> 24 == 0x18) {
        link_write(offset, wide);
    } else if (addr >> 24 != 0x14 && !in_flash(addr) && addr >= ROM_SIZE) {
        /* The flash and the ROM ignore writes: the USB driver writes through a null pointer */
        bad_address(addr, "wrote to");
    }
}

bool dreq_ready(int dreq)
{
    if (dreq < 16) {
        return pio_ready(dreq >> 3, dreq & 3, !(dreq & 4));
    }
    if (dreq < 20) {
        return spi_ready((dreq - DREQ_SPI0_TX) >> 1, !(dreq & 1));
    }
    if (dreq < 24) {
        return uart_ready((dreq - DREQ_UART0_TX) >> 1, !(dreq & 1));
    }
    if (dreq >= DREQ_I2C0_TX && dreq < DREQ_ADC) {
        return iic_ready((dreq - DREQ_I2C0_TX) >> 1, !(dreq & 1));
    }
    return dreq == DREQ_ADC ? adc_ready() : dreq == DREQ_XIP_TX;
}
