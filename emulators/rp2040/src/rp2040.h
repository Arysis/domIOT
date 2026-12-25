/*
 * domiot-rp2040: the emulator of the boards with an RP2040 (Raspberry Pi Pico).
 *
 * The processor, the peripherals and the boot ROM's functions, written from the RP2040
 * datasheet and the ARMv6-M manual, with Wokwi's rp2040js as a guide (MIT license, see
 * README.md). What it shares with domIOT's other emulators is in ../common.
 *
 * This program is free software: you can redistribute it and/or modify it under the
 * terms of the GNU General Public License as published by the Free Software
 * Foundation, either version 3 of the License, or (at your option) any later version.
 */
#ifndef DOMIOT_RP2040_H
#define DOMIOT_RP2040_H

#include "domiot.h"

typedef uint32_t u32;
typedef uint64_t u64;

#define PINS 30             /* GP0 to GP29 */
#define NEVER UINT64_MAX

/* --- The clock (main.c) ------------------------------------------------------------------ */

extern u64 cycles;          /* of clk_sys, since the program started */
extern u64 limit;           /* the processor runs until this cycle: 0 to stop it now */

void clock_set(double hz);  /* clk_sys */
double clock_hz(void);
void chip_reset(void);      /* the watchdog, or the program, restarts the chip */
void chip_says(const char *text);   /* a line of the serial monitor, from the emulator */

/* --- The memory (bus.c) ------------------------------------------------------------------ */

#define RAM_SIZE 0x42000
#define FLASH_SIZE 0x1000000        /* the whole window: a smaller chip leaves the rest empty */
#define ROM_SIZE 0x4000

#define GUARD 4                     /* an impossible instruction ends each memory */

extern uint8_t ram[RAM_SIZE + GUARD], flash[FLASH_SIZE + GUARD], rom[ROM_SIZE + GUARD];
extern uint8_t usb_ram[0x1000];

u32 io_read(u32 addr);              /* everything but the RAM and the flash */
void io_write(u32 addr, u32 value, int size);
void bus_reset(void);
double clock_peripheral(void);      /* clk_peri, in Hz: the UARTs' and SPIs' */

static inline u32 word_at(const uint8_t *p)
{
    return p[0] | p[1] << 8 | p[2] << 16 | (u32)p[3] << 24;
}

static inline void word_put(uint8_t *p, u32 v)
{
    p[0] = v;
    p[1] = v >> 8;
    p[2] = v >> 16;
    p[3] = v >> 24;
}

static inline bool in_flash(u32 addr)
{
    return addr >> 26 == 0x10000000 >> 26;   /* and its three uncached mirrors */
}

static inline u32 read32(u32 addr)
{
    if (addr - 0x20000000 < RAM_SIZE) {
        return word_at(ram + (addr - 0x20000000));
    }
    return in_flash(addr) ? word_at(flash + (addr & (FLASH_SIZE - 1))) : io_read(addr);
}

static inline u32 read16(u32 addr)
{
    if (addr - 0x20000000 < RAM_SIZE) {
        const uint8_t *p = ram + (addr - 0x20000000);

        return p[0] | p[1] << 8;
    }
    if (in_flash(addr)) {
        const uint8_t *p = flash + (addr & (FLASH_SIZE - 1));

        return p[0] | p[1] << 8;
    }
    return io_read(addr & ~3) >> (addr & 2) * 8 & 0xFFFF;
}

static inline u32 read8(u32 addr)
{
    if (addr - 0x20000000 < RAM_SIZE) {
        return ram[addr - 0x20000000];
    }
    return in_flash(addr) ? flash[addr & (FLASH_SIZE - 1)]
        : io_read(addr & ~3) >> (addr & 3) * 8 & 0xFF;
}

static inline void write32(u32 addr, u32 v)
{
    if (addr - 0x20000000 < RAM_SIZE) {
        word_put(ram + (addr - 0x20000000), v);
    } else {
        io_write(addr, v, 4);
    }
}

static inline void write16(u32 addr, u32 v)
{
    if (addr - 0x20000000 < RAM_SIZE) {
        ram[addr - 0x20000000] = v;
        ram[addr - 0x20000000 + 1] = v >> 8;
    } else {
        io_write(addr, v, 2);
    }
}

static inline void write8(u32 addr, u32 v)
{
    if (addr - 0x20000000 < RAM_SIZE) {
        ram[addr - 0x20000000] = v;
    } else {
        io_write(addr, v, 1);
    }
}

/* --- The two processors (cpu.c) ----------------------------------------------------------- */

typedef struct {
    u32 r[16];              /* r[15]: the next instruction */
    uintptr_t code;         /* where the memory r[15] is in is here, less its address */
    u32 other_sp;           /* the stack pointer not in use: process or main */
    u32 nz;                 /* the last result: N is its sign, Z that it is zero */
    bool carry, overflow;
    bool masked;            /* PRIMASK */
    bool process_stack, unprivileged;
    int exception;          /* the one being handled, 0: none */
    bool active[48];
    bool running;           /* core 1 waits for core 0 to start it */
    bool waiting, event;    /* WFI or WFE; the event register */
    bool dead;              /* crashed: only a restart gets it out */
    u32 lines, pending, enabled;   /* the 32 interrupts */
    uint8_t priority[32];
    bool pend_sv, pend_tick, sv_call;
    u32 vectors, sys_control, handlers2, handlers3;
    u32 tick_control, tick_reload;
    u64 tick_from;          /* the cycle where SysTick was at its reload value */
    bool tick_wrapped;
    Timer tick;
} Core;

extern Core cores[2];
extern Core *core;          /* the one that runs */

void core_reset(Core *c);
void core_start(Core *c, u32 vectors, u32 stack, u32 entry);
void core_run(Core *c);     /* until `limit` */
bool core_wakes(Core *c);   /* is the wait over? */
void core_jump(Core *c, u32 addr);
void core_crash(Core *c, const char *why);
u32 ppb_read(u32 offset);   /* the private registers: NVIC, SysTick, SCB */
void ppb_write(u32 offset, u32 value);

enum {
    IRQ_TIMER0 = 0, IRQ_PWM = 4, IRQ_USB = 5, IRQ_PIO0 = 7, IRQ_DMA0 = 11, IRQ_GPIO = 13,
    IRQ_SIO0 = 15, IRQ_UART0 = 20, IRQ_ADC = 22, IRQ_I2C0 = 23,
};

void irq_line(int irq, bool level);              /* for both cores */
void irq_line_of(int which, int irq, bool level);

/* --- The boot ROM's functions (rom.c) ----------------------------------------------------- */

void rom_init(void);
void rom_call(Core *c, int function);

/* --- Peripherals. A write gives the register's new value, and the bits written ------------- */

u32 sio_read(u32 offset);
void sio_write(u32 offset, u32 value);
void sio_reset(void);
void core1_released(void);

/* pins.c */
void pins_init(void);
void pins_reset(void);
void pins_update(u32 mask);        /* what drives these pins may have changed */
extern u32 pins_in;                /* the levels the chip reads */
extern u32 sio_out, sio_oe;
u32 gpio_read(u32 offset);         /* IO_BANK0 */
void gpio_write(u32 offset, u32 value, u32 raw);
u32 pads_read(u32 offset);
void pads_write(u32 offset, u32 value);
u32 pwm_read(u32 offset);
void pwm_write(u32 offset, u32 value, u32 raw);
void pwm_reset(void);
u32 adc_read(u32 offset);
void adc_write(u32 offset, u32 value, u32 raw);
void adc_reset(void);

/* pio.c */
extern u32 pio_out[2], pio_oe[2];
extern bool pio_busy;              /* a state machine has something to do */
u32 pio_read(int block, u32 offset);
void pio_write(int block, u32 offset, u32 value, u32 raw);
void pio_reset(int block);
u64 pio_run(u64 until);            /* to this cycle, or to an interrupt: which cycle it was */
void pio_wake(void);               /* a pin changed: the machines that wait look again */

/* dma.c: the requests of the peripherals */
enum {
    DREQ_PIO0_TX = 0, DREQ_PIO0_RX = 4, DREQ_SPI0_TX = 16, DREQ_SPI0_RX = 17,
    DREQ_UART0_TX = 20, DREQ_UART0_RX = 21, DREQ_PWM = 24, DREQ_I2C0_TX = 32,
    DREQ_I2C0_RX = 33, DREQ_ADC = 36, DREQ_XIP_TX = 38, DREQ_XIP_RX = 39,
};
u32 dma_read(u32 offset);
void dma_write(u32 offset, u32 value, u32 raw);
void dma_reset(void);
void dma_run(void);                /* the transfers whose peripheral is ready */
bool dreq_ready(int dreq);         /* bus.c */

/* serial.c: UARTs, SPIs, I2Cs */
u32 uart_read(int n, u32 offset);
void uart_write(int n, u32 offset, u32 value, u32 raw);
bool uart_ready(int n, bool send);
u32 spi_read(int n, u32 offset);
void spi_write(int n, u32 offset, u32 value);
bool spi_ready(int n, bool send);
u32 iic_read(int n, u32 offset);
void iic_write(int n, u32 offset, u32 value);
bool iic_ready(int n, bool send);
void serial_reset(int resets);     /* the bits of the RESETS register */

/* pio.c and pins.c, for the DMA */
bool pio_ready(int block, int machine, bool send);
bool adc_ready(void);

/* usb.c */
u32 usb_read(u32 offset);
void usb_write(u32 offset, u32 value, u32 raw);
void usb_buffer_control(u32 offset);   /* the firmware wrote this word of the USB memory */
void usb_reset(void);
int64_t usb_give(uint8_t byte);
bool usb_enumerating(void);
int usb_step(void);                 /* how far it is */

/* timers.c: the 64-bit timer and the watchdog */
u32 timer_read(u32 offset);
void timer_write(u32 offset, u32 value, u32 raw);
u32 watchdog_read(u32 offset);
void watchdog_write(u32 offset, u32 value);
void timers_reset(bool all);

#endif
