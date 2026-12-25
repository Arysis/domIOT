/*
 * domiot-avr: the boards, their pins and their chip's timers.
 * License: GPL-3.0-or-later, see domiot.h.
 *
 * Sources: the ATmega328P and ATmega2560 datasheets, and pins_arduino.h of the Arduino
 * AVR core (variants standard, eightanaloginputs and mega).
 */

#include <string.h>

#include "domiot.h"

#define A(n) (ANALOG + (n))

static const PortMap ports328[] = {
    { 'B', { 8, 9, 10, 11, 12, 13, -1, -1 } },
    { 'C', { A(0), A(1), A(2), A(3), A(4), A(5), -1, -1 } },
    { 'D', { 0, 1, 2, 3, 4, 5, 6, 7 } },
};

static const PortMap ports2560[] = {
    { 'A', { 22, 23, 24, 25, 26, 27, 28, 29 } },
    { 'B', { 53, 52, 51, 50, 10, 11, 12, 13 } },
    { 'C', { 37, 36, 35, 34, 33, 32, 31, 30 } },
    { 'D', { 21, 20, 19, 18, -1, -1, -1, 38 } },
    { 'E', { 0, 1, -1, 5, 2, 3, -1, -1 } },
    { 'F', { A(0), A(1), A(2), A(3), A(4), A(5), A(6), A(7) } },
    { 'G', { 41, 40, 39, -1, -1, 4, -1, -1 } },
    { 'H', { 17, 16, -1, 6, 7, 8, 9, -1 } },
    { 'J', { 15, 14, -1, -1, -1, -1, -1, -1 } },
    { 'K', { A(8), A(9), A(10), A(11), A(12), A(13), A(14), A(15) } },
    { 'L', { 49, 48, 47, 46, 45, 44, 43, 42 } },
};

/* In the order of their interrupt masks, TIMSK0 and on */
static const TimerMap timers328[] = {
    { BITS8, 0x44, 0x45, 0, { 0x47, 0x48 }, { 6, 5, -1 } },
    { BITS16, 0x80, 0x81, 0x86, { 0x88, 0x8A }, { 9, 10, -1 } },
    { BITS8_FINE, 0xB0, 0xB1, 0, { 0xB3, 0xB4 }, { 11, 3, -1 } },
};

static const TimerMap timers2560[] = {
    { BITS8, 0x44, 0x45, 0, { 0x47, 0x48 }, { 13, 4, -1 } },
    { BITS16, 0x80, 0x81, 0x86, { 0x88, 0x8A, 0x8C }, { 11, 12, 13 } },
    { BITS8_FINE, 0xB0, 0xB1, 0, { 0xB3, 0xB4 }, { 10, 9, -1 } },
    { BITS16, 0x90, 0x91, 0x96, { 0x98, 0x9A, 0x9C }, { 5, 2, 3 } },
    { BITS16, 0xA0, 0xA1, 0xA6, { 0xA8, 0xAA, 0xAC }, { 6, 7, 8 } },
    { BITS16, 0x120, 0x121, 0x126, { 0x128, 0x12A, 0x12C }, { 46, 45, 44 } },
};

static const Board boards[] = {
    { "atmega328p", "2 KB", ports328, LEN(ports328), timers328, LEN(timers328), 1, 8 },
    { "atmega2560", "8 KB", ports2560, LEN(ports2560), timers2560, LEN(timers2560), 4, 16 },
};

const Board *board;

bool board_choose(const char *mcu)
{
    for (int i = 0; i < LEN(boards); i++) {
        if (!strcmp(boards[i].mcu, mcu)) {
            board = &boards[i];
            return true;
        }
    }
    return false;
}

bool pin_exists(int64_t gpio)
{
    for (int i = 0; gpio >= 0 && i < board->port_count; i++) {
        for (int bit = 0; bit < 8; bit++) {
            if (board->ports[i].gpio[bit] == gpio) {
                return true;
            }
        }
    }
    return false;
}
