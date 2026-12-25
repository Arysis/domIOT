/*
 * domiot-rp2040: the USB port, and the computer at the other end of its cable: it opens
 * the serial port that the program offers, and domIOT's serial monitor is what goes by.
 * License: GPL-3.0-or-later, see rp2040.h.
 *
 * On a real board the computer takes a moment to see the port, and what the program
 * prints meanwhile is lost. Here the program waits for it (usb_enumerating(), main.c).
 */

#include <string.h>

#include "rp2040.h"

#define AVAILABLE (1u << 10)
#define FULL (1u << 15)
#define PACKET 64
#define DELAY (10 * US)            /* of a packet */
#define WAITING 4096

/* The bits of SIE_STATUS, and of the interrupts they raise */
#define BUS_RESET (1u << 19)
#define SETUP_SEEN (1u << 17)
#define CONNECTED (1u << 16)
#define INT_BUFFERS (1u << 4)
#define INT_RESET (1u << 12)
#define INT_SETUP (1u << 16)
#define INT_FRAME (1u << 17)

/* What the computer does with the board, in order */
enum { UNPLUGGED, PLUGGED, ADDRESS, LENGTH, DESCRIPTORS, CONFIGURE, OPEN_PORT, SETTLE, OPENED };

static struct {
    u32 kept[64];
    u32 status, buffers, raised, enabled, forced, aborted;
    u32 frame;
    int step;
    uint8_t text[512];             /* the program's descriptors */
    int text_length, text_size;
    int from_board, to_board;      /* the serial port's endpoints */
    int port;                      /* its interface */
    bool board_listens;            /* it gave a buffer for our bytes */
    uint8_t waiting[WAITING];      /* bytes for the board */
    int waiting_count;
    Timer act, frames;
} usb;

static void interrupts(void)
{
    u32 raised = (usb.buffers ? INT_BUFFERS : 0) | (usb.status & BUS_RESET ? INT_RESET : 0)
        | (usb.status & SETUP_SEEN ? INT_SETUP : 0) | (usb.raised & INT_FRAME);

    usb.raised = raised;
    irq_line(IRQ_USB, (raised & usb.enabled) | usb.forced);
}

bool usb_enumerating(void)
{
    return usb.step > UNPLUGGED && usb.step < OPENED;
}

int usb_step(void)
{
    return usb.step;
}

/* --- The computer's side ----------------------------------------------------------------------- */

static void ask(int type, int request, int value, int index, int length)
{
    const uint8_t setup[8] = { type, request, value, value >> 8, index, index >> 8, length, length >> 8 };

    memcpy(usb_ram, setup, sizeof(setup));
    usb.status |= SETUP_SEEN;
    interrupts();
}

static void act(void *arg)
{
    switch (usb.step) {
    case PLUGGED:
        usb.status |= BUS_RESET;
        interrupts();
        break;
    case ADDRESS:
        ask(0x00, 5, 1, 0, 0);
        break;
    case LENGTH:
        ask(0x80, 6, 0x200, 0, 9);
        break;
    case DESCRIPTORS:
        ask(0x80, 6, 0x200, 0, usb.text_size);
        break;
    case CONFIGURE:
        ask(0x00, 9, 1, 0, 0);
        break;
    case OPEN_PORT:
        ask(0x21, 0x22, 3, usb.port, 0);
        break;
    case SETTLE:
        usb.step = OPENED;
        break;
    }
}

static void go_to(int step)
{
    usb.step = step;
    usb.act.fire = act;
    timer_set(&usb.act, now_ns() + DELAY);
}

/* Finds the serial port in the descriptors: its interface and its two endpoints */
static void read_descriptors(void)
{
    int kind = 0;

    usb.from_board = usb.to_board = -1;
    for (int at = 0; at + 1 < usb.text_length && usb.text[at] >= 2; at += usb.text[at]) {
        const uint8_t *d = usb.text + at;

        if (d[1] == 4 && at + 9 <= usb.text_length) {
            kind = d[5];
            if (kind == 2 && usb.from_board < 0) {
                usb.port = d[2];
            }
        } else if (d[1] == 5 && at + 7 <= usb.text_length && kind == 10) {
            int *end = d[2] & 0x80 ? &usb.from_board : &usb.to_board;

            *end = *end < 0 ? d[2] & 15 : *end;
        }
    }
}

/* A packet of the board has come */
static void receive(int end, const uint8_t *p, int size)
{
    if (end && end == usb.from_board) {
        for (int i = 0; i < size; i++) {
            uart_sent(0, p[i]);
        }
        return;
    }
    if (end) {
        return;
    }
    switch (usb.step) {
    case ADDRESS:
        go_to(LENGTH);
        break;
    case LENGTH:
        if (size >= 4) {
            usb.text_size = p[2] | p[3] << 8;
            usb.text_size = usb.text_size < LEN(usb.text) ? usb.text_size : LEN(usb.text);
            usb.text_length = 0;
            go_to(DESCRIPTORS);
        }
        break;
    case DESCRIPTORS:
        for (int i = 0; i < size && usb.text_length < usb.text_size; i++) {
            usb.text[usb.text_length++] = p[i];
        }
        if (usb.text_length >= usb.text_size) {
            read_descriptors();
            go_to(CONFIGURE);
        }
        break;
    case CONFIGURE:
        go_to(usb.from_board >= 0 ? OPEN_PORT : OPENED);
        break;
    case OPEN_PORT:
        usb.step = SETTLE;         /* the program learns that its answer has gone */
        usb.act.fire = act;
        timer_set(&usb.act, now_ns() + 2 * MS);
        break;
    }
}

/* --- Buffers ---------------------------------------------------------------------------------------- */

static u32 buffer_of(int end, bool to_board)
{
    return end ? word_at(usb_ram + 8 * end + (to_board ? 4 : 0)) & 0xFFC0 : 0x100;
}

static void buffer_done(int end, bool to_board)
{
    usb.buffers |= 1u << (2 * end + to_board);
    interrupts();
}

/* Our bytes go to the board when it has a buffer for them */
static void deliver(void)
{
    u32 at = 0x84 + 8 * usb.to_board, control, room;
    int size;

    if (!usb.board_listens || !usb.waiting_count || usb.to_board < 0) {
        return;
    }
    control = word_at(usb_ram + at);
    room = control & 0x3FF;
    size = usb.waiting_count < (int)room ? usb.waiting_count : (int)room;
    memcpy(usb_ram + buffer_of(usb.to_board, true), usb.waiting, size);
    memmove(usb.waiting, usb.waiting + size, usb.waiting_count -= size);
    word_put(usb_ram + at, (control & ~0x7FFu) | FULL | size);
    usb.board_listens = false;
    buffer_done(usb.to_board, true);
}

int64_t usb_give(uint8_t byte)
{
    if (usb.waiting_count < WAITING) {
        usb.waiting[usb.waiting_count++] = byte;
        deliver();
    }
    return DELAY;
}

void usb_buffer_control(u32 offset)
{
    int end = (offset - 0x80) / 8;
    bool to_board = offset & 4;
    u32 v = word_at(usb_ram + offset), at;
    int size = v & 0x3FF;

    if (!(v & AVAILABLE)) {
        return;
    }
    word_put(usb_ram + offset, v & ~AVAILABLE);
    if (to_board) {
        if (end == usb.to_board) {
            usb.board_listens = true;
            deliver();
        } else if (!end) {         /* the end of an answer: an empty packet of ours */
            word_put(usb_ram + offset, (v & ~0x7FFu) | FULL);
            buffer_done(0, true);
        }
        return;
    }
    at = buffer_of(end, false);
    size = size < PACKET ? size : PACKET;
    word_put(usb_ram + offset, v & ~(AVAILABLE | FULL));
    receive(end, usb_ram + at, size);
    buffer_done(end, false);
}

/* --- Registers ------------------------------------------------------------------------------------------ */

static void on_frame(void *arg)
{
    usb.frame++;
    usb.raised |= INT_FRAME;
    interrupts();
    if (usb.enabled & INT_FRAME) {
        timer_set(&usb.frames, now_ns() + MS);
    }
}

u32 usb_read(u32 offset)
{
    switch (offset) {
    case 0x48:
        usb.raised &= ~INT_FRAME;
        interrupts();
        return usb.frame & 0x7FF;
    case 0x50:
        return usb.status | 1 << 2 | (usb.step ? CONNECTED : 0) | 1;   /* the cable gives power */
    case 0x58:
        return usb.buffers;
    case 0x64:
        return usb.aborted;
    case 0x8C:
        return usb.raised;
    case 0x90:
        return usb.enabled;
    case 0x94:
        return usb.forced;
    case 0x98:
        return (usb.raised & usb.enabled) | usb.forced;
    }
    return offset < 0x100 ? usb.kept[offset / 4] : 0;
}

void usb_write(u32 offset, u32 value, u32 raw)
{
    switch (offset) {
    case 0x4C:                     /* SIE_CTRL: the pull-up says the board is there */
        if (value >> 16 & 1 && usb.step == UNPLUGGED) {
            go_to(PLUGGED);
        } else if (!(value >> 16 & 1)) {
            usb.step = UNPLUGGED;
            timer_stop(&usb.act);
        }
        break;
    case 0x50:
        if (raw & BUS_RESET && usb.status & BUS_RESET && usb.step == PLUGGED) {
            go_to(ADDRESS);
        }
        usb.status &= ~raw;
        break;
    case 0x58:
        usb.buffers &= ~raw;
        break;
    case 0x60:
        usb.aborted |= value;
        break;
    case 0x64:
        usb.aborted &= ~raw;
        break;
    case 0x90:
        usb.enabled = value & 0xFFFFF;
        if (usb.enabled & INT_FRAME && !usb.frames.armed) {
            usb.frames.fire = on_frame;
            timer_set(&usb.frames, now_ns() + MS);
        }
        break;
    case 0x94:
        usb.forced = value & 0xFFFFF;
        break;
    }
    if (offset < 0x100) {
        usb.kept[offset / 4] = value;
    }
    interrupts();
}

void usb_reset(void)
{
    timer_stop(&usb.act);
    timer_stop(&usb.frames);
    memset(usb.kept, 0, sizeof(usb.kept));
    usb.status = usb.buffers = usb.raised = usb.enabled = usb.forced = usb.aborted = 0;
    usb.step = UNPLUGGED;
    usb.from_board = usb.to_board = -1;
    usb.board_listens = false;
    interrupts();
}
