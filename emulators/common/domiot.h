/*
 * What domIOT's own emulators share (domiot-avr, domiot-rp2040): the bridge, and the
 * parts on the pins and buses.
 *
 * They speak domIOT's bridge (docs/adr/0011-bridge.md, version 1), like DomIOT-qemu:
 * one JSON object per line over a TCP connection to the domiot that started them.
 *
 * This program is free software: you can redistribute it and/or modify it under the
 * terms of the GNU General Public License as published by the Free Software
 * Foundation, either version 3 of the License, or (at your option) any later version.
 */
#ifndef DOMIOT_H
#define DOMIOT_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#define US 1000LL
#define MS 1000000LL
#define GPIOS 128           /* the bridge's numbers of the pins */
#define UARTS 4

#define LEN(a) ((int)(sizeof(a) / sizeof((a)[0])))

/* --- What each chip gives (its main.c and pins.c) --------------------------------------- */

extern const char *const chip_program;   /* "domiot-avr" */

int64_t now_ns(void);                    /* the virtual clock: a reset does not stop it */
void chip_alarm(int64_t at_ns);          /* call timers_run() then; -1: never */
int chip_step(void);                     /* some instructions, or a jump to the next event: about how many */
void chip_reached(void);                 /* the clock is at the time gate: chip_step() returns */

bool pin_exists(int64_t gpio);           /* as a digital pin of the board */
void pin_drive(int gpio, bool level);    /* a part outside sets an input's level */
bool pin_level(int gpio);                /* what the firmware puts out now */
const char *adc_in(int64_t channel, double volts);  /* an error, or NULL */
double adc_full(void);                   /* the volts of a reading of 4095 */

bool uart_exists(int uart);              /* a UART of the chip's own */
int64_t uart_give(int uart, uint8_t byte);  /* to the firmware; ns before the next one */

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

/* --- The link to domIOT, and the virtual clock's timers (link.c) ------------------------ */

void link_run(int port, const char *machine);   /* connects, then runs the chip: no return */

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

void timers_run(void);                   /* fires those whose time has come */

/* --- What the firmware puts on a pin (signals.c) ----------------------------------------- */

void signals_init(void);
const char *signals_setup(const Json *in);  /* an error, or NULL */
void signal_edge(int gpio, bool level);  /* the level of an output, when it changed */
bool signal_timed(int gpio);             /* a pin whose trains of pulses are told */
void signal_carrier(int gpio, bool on);  /* a timed pin that a PWM drives: one long mark */
void signal_pwm(int gpio, double duty, double freq);  /* percent, Hz */
void signal_level(int gpio, bool level); /* no PWM any more: a plain output again */
const char *signals_rmt_in(const Json *in);

/* --- Parts on the pins and buses --------------------------------------------------------- */

const char *wire_dev(const Json *in);    /* wire.c: DS18B20, DHT */
bool wire_on(int gpio);
void wire_master(int gpio, bool low);    /* the firmware pulls the line, or lets go */

/* logic.c: HC-SR04, HX711, keypad, TM1637, pulses, a wave on the ADC */
const char *logic_dev(const Json *in);
bool logic_on(int gpio);
void logic_master(int gpio, int level);  /* the firmware drives the pin: 0 or 1; -1: not */
double logic_adc(int channel, double raw);  /* the reading (0 to 4095) of a conversion now */

/* i2c.c: the devices. A transfer is a start, bytes, then a stop or another start. */
const char *i2c_dev(const Json *in);
bool i2c_start(int bus, int addr, bool read);  /* does a device answer to this address? */
void i2c_write(int bus, uint8_t byte);
uint8_t i2c_read(int bus);
void i2c_stop(int bus);

/* spi.c: the bytes, and the devices that answer */
const char *spi_setup(const Json *in);
const char *spi_dev(const Json *in);
uint8_t spi_transfer(int bus, uint8_t byte);
/* sdcard.c: the microSD card, one of spi.c's devices */
const char *sdcard_dev(const Json *in);
void sdcard_pin(int gpio, bool level);
bool sdcard_selected(void);
uint8_t sdcard_byte(uint8_t mosi);
bool spi_pin(int gpio, bool level);      /* true: a clock or data pin of a software SPI */
void spi_flush(void);                    /* the bytes sent so far go to domIOT */

/* uart.c */
const char *uart_setup(const Json *in);
const char *uart_dev(const Json *in);
const char *uart_in(const Json *in);
void uart_sent(int uart, uint8_t byte);  /* by the firmware */
bool uart_pin(int gpio, bool level);     /* true: the TX pin of a software UART */
void uart_flush(void);                   /* the unfinished lines go to domIOT */

#endif
