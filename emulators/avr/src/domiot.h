/*
 * domiot-avr: the AVR Arduino boards (Uno, Nano, Mega 2560) for domIOT, on simavr.
 *
 * It speaks domIOT's bridge (docs/adr/0011-bridge.md, version 1), like DomIOT-qemu:
 * one JSON object per line over a TCP connection to the domiot that started it.
 *
 * This program is free software: you can redistribute it and/or modify it under the
 * terms of the GNU General Public License as published by the Free Software
 * Foundation, either version 3 of the License, or (at your option) any later version.
 */
#ifndef DOMIOT_AVR_H
#define DOMIOT_AVR_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#include "sim_avr.h"

#define US 1000LL
#define MS 1000000LL
#define ANALOG 100  /* the bridge's number of A0; D0 is 0 */
#define GPIOS 116
#define UARTS 4     /* the chip's own, then SoftwareSerial on two pins */

#define LEN(a) ((int)(sizeof(a) / sizeof((a)[0])))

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
bool pin_exists(int64_t gpio);  /* a digital pin: the Nano's A6 and A7 are not */

/* --- Memory (memory.c) ------------------------------------------------------------- */

void *need(void *p);  /* p, or the end of the program when it is NULL */

typedef struct {
    uint8_t *data;
    size_t len, room;
} Bytes;

void bytes_add(Bytes *b, const void *data, size_t len);
/* Hex digits into b (emptied first); false when they are not pairs of digits */
bool bytes_unhex(Bytes *b, const char *hex);

/* --- JSON (json.c) ----------------------------------------------------------------- */

typedef enum { J_NULL, J_BOOL, J_NUMBER, J_STRING, J_LIST, J_OBJECT } JsonKind;

typedef struct Json {
    JsonKind kind;
    char *key;            /* in an object */
    char *text;
    double number;        /* a boolean is 0 or 1 */
    struct Json *first;   /* of a list or an object */
    struct Json *next;
} Json;

Json *json_parse(const char *text);  /* NULL when it is not JSON */
void json_free(Json *j);
const Json *json_get(const Json *object, const char *key);
int64_t json_int(const Json *object, const char *key, int64_t otherwise);
const char *json_text(const Json *object, const char *key);  /* NULL without it */

/* --- The machine (main.c) ---------------------------------------------------------- */

extern avr_t *avr;

int64_t now_ns(void);  /* the virtual clock, which a reset of the chip does not stop */

/* A line for domIOT: a printf format of the whole JSON object, without the newline */
void say(const char *format, ...) __attribute__((format(printf, 1, 2)));
void say_hex(const uint8_t *data, size_t len);
/* The same in pieces: say_part()... then say_end() */
void say_part(const char *format, ...) __attribute__((format(printf, 1, 2)));
void say_string(const char *text, size_t len);  /* quoted */
void say_end(void);

/* One-shot timers of the virtual clock. A module declares them static. */
typedef struct Timer {
    void (*fire)(void *arg);
    void *arg;
    int64_t at;
    bool armed, known;
} Timer;

void timer_set(Timer *t, int64_t at_ns);
void timer_stop(Timer *t);

/* --- Pins (pins.c) ----------------------------------------------------------------- */

void pins_init(void);
void pins_reset(void);                   /* the chip restarted: every pin is an input */
const char *pins_setup(const Json *in);  /* an error, or NULL */
void pin_drive(int gpio, bool level);    /* a part outside sets an input's level */
bool pin_level(int gpio);                /* what the firmware puts out now */
const char *pins_rmt_in(const Json *in);
const char *pins_adc_in(const Json *in);

/* --- Parts on the pins and buses ----------------------------------------------------- */

const char *wire_dev(const Json *in);    /* wire.c: DS18B20, DHT */
bool wire_on(int gpio);
void wire_master(int gpio, bool low);    /* the firmware pulls the line, or lets go */

void i2c_init(void);
const char *i2c_dev(const Json *in);

void spi_init(void);
const char *spi_setup(const Json *in);
const char *spi_dev(const Json *in);
bool spi_pin(int gpio, bool level);      /* true: a clock or data pin of a software SPI */
void spi_flush(void);                    /* the bytes sent so far go to domIOT */

void uart_init(void);
const char *uart_setup(const Json *in);
const char *uart_dev(const Json *in);
const char *uart_in(const Json *in);
bool uart_pin(int gpio, bool level);     /* true: the TX pin of a software UART */
void uart_flush(void);                   /* the unfinished lines go to domIOT */

#endif
