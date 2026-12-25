/*
 * domiot-avr: the AVR Arduino boards (Uno, Nano, Mega 2560) for domIOT, on simavr.
 *
 * What it shares with domIOT's other emulators is in ../common.
 *
 * This program is free software: you can redistribute it and/or modify it under the
 * terms of the GNU General Public License as published by the Free Software
 * Foundation, either version 3 of the License, or (at your option) any later version.
 */
#ifndef DOMIOT_AVR_H
#define DOMIOT_AVR_H

#include "domiot.h"
#include "sim_avr.h"

#define ANALOG 100  /* the bridge's number of A0; D0 is 0 */

/* --- The boards (board.c) ------------------------------------------------------------ */

typedef struct {
    char name;
    int gpio[8];      /* of each bit, -1: not on the board */
} PortMap;

typedef struct {
    enum { BITS8, BITS8_FINE, BITS16 } kind;  /* fine: timer 2, with more dividers */
    int control_a, control_b, top;            /* registers; top: ICRn */
    int match[3];
    int gpio[3];                              /* of each output, -1: none */
} TimerMap;

typedef struct {
    const char *mcu, *memory;
    const PortMap *ports;
    int port_count;
    const TimerMap *timers;
    int timer_count;
    int uarts, adc_channels;
} Board;

extern const Board *board;

bool board_choose(const char *mcu);

/* --- The machine ------------------------------------------------------------------------ */

extern avr_t *avr;

void pins_init(void);
void pins_reset(void);  /* the chip restarted: every pin is an input */
void buses_init(void);  /* buses.c: the chip's UARTs, SPI and I2C */

#endif
