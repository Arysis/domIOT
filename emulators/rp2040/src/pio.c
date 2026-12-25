/*
 * domiot-rp2040: the two blocks of four state machines (PIO). The Servo library, tone(),
 * LED strips and SoftwareSerial run on them. License: GPL-3.0-or-later, see rp2040.h.
 *
 * They run behind the processors, a few cycles at a time (main.c); a machine that waits
 * costs nothing until what it waits for changes, and countdowns are skipped.
 */

#include <string.h>

#include "rp2040.h"

typedef struct {
    bool enabled, blocked;         /* blocked: it waits, and nothing has changed since */
    u32 divider, exec, shift, pin; /* its registers */
    u32 x, y, in, out;
    int in_count, out_count;       /* bits moved so far */
    int pc;
    int forced;                    /* an instruction to run before the program's, -1: none */
    bool irq_raised;               /* IRQ WAIT: the first half is done */
    u64 next;                      /* when it runs again, in 256ths of a cycle */
    u32 sent[8], got[8];           /* the FIFOs: from and to the processors */
    int sent_count, got_count;
} Machine;

typedef struct {
    u32 program[32];
    Machine machines[4];
    u32 irq, debug, enables[2], forces[2];
} Block;

static Block blocks[2];

u32 pio_out[2], pio_oe[2];
bool pio_busy;

static bool interrupted;           /* the processors must look before the machines go on */

/* --- FIFOs, interrupts ------------------------------------------------------------------------- */

static int sent_size(const Machine *m)
{
    return m->shift >> 30 & 1 ? 8 : m->shift >> 31 ? 0 : 4;
}

static int got_size(const Machine *m)
{
    return m->shift >> 31 ? 8 : m->shift >> 30 & 1 ? 0 : 4;
}

bool pio_ready(int block, int machine, bool send)
{
    const Machine *m = &blocks[block].machines[machine];

    return send ? m->sent_count < sent_size(m) : m->got_count > 0;
}

static u32 raised(const Block *b)
{
    u32 v = (b->irq & 15) << 8;

    for (int i = 0; i < 4; i++) {
        v |= (u32)(b->machines[i].got_count > 0) << i
            | (u32)(b->machines[i].sent_count < sent_size(&b->machines[i])) << (4 + i);
    }
    return v;
}

static void changed(Block *b)
{
    static bool told[2][2];
    int n = b - blocks;

    for (int i = 0; i < 2; i++) {
        bool on = (raised(b) & b->enables[i]) | b->forces[i];

        interrupted |= on && !told[n][i];
        told[n][i] = on;
        irq_line(IRQ_PIO0 + 2 * n + i, on);
    }
}

/* What the machines wait for may have come */
static void wake(Block *b)
{
    for (int i = 0; i < 4; i++) {
        Machine *m = &b->machines[i];

        if (m->enabled && m->blocked) {
            m->blocked = false;
            m->next = m->next > cycles << 8 ? m->next : cycles << 8;
            pio_busy = true;
        }
    }
}

void pio_wake(void)
{
    wake(&blocks[0]);
    wake(&blocks[1]);
}

static bool pull(Block *b, Machine *m)
{
    if (!m->sent_count) {
        b->debug |= 1u << (24 + (m - b->machines));
        return false;
    }
    m->out = m->sent[0];
    m->out_count = 0;
    memmove(m->sent, m->sent + 1, --m->sent_count * sizeof(u32));
    dma_run();
    changed(b);
    return true;
}

static bool push(Block *b, Machine *m)
{
    if (m->got_count >= got_size(m)) {
        b->debug |= 1u << (m - b->machines);
        return false;
    }
    m->got[m->got_count++] = m->in;
    m->in = 0;
    m->in_count = 0;
    dma_run();
    changed(b);
    return true;
}

/* --- Pins ------------------------------------------------------------------------------------------ */

/* Writes `count` pins from `base`, round the 32 */
static void pins_write(int block, u32 *what, int base, int count, u32 v)
{
    u32 mask = count >= 32 ? 0xFFFFFFFF : (1u << count) - 1, before = *what;

    if (!count) {
        return;
    }
    v &= mask;
    if (base) {
        mask = mask << base | mask >> (32 - base);
        v = v << base | v >> (32 - base);
    }
    *what = (before & ~mask) | v;
    if (*what != before) {
        pins_update(before ^ *what);
    }
}

static void side_set(int n, const Machine *m, int op)
{
    int count = m->pin >> 29, optional = m->exec >> 30 & 1;
    u32 v = (op >> 8 & 31) >> (5 - count);

    if (!count || (optional && !(op >> 12 & 1))) {
        return;
    }
    count -= optional;
    pins_write(n, m->exec >> 29 & 1 ? &pio_oe[n] : &pio_out[n], m->pin >> 10 & 31, count,
               v & ((1u << count) - 1));
}

/* --- Instructions ------------------------------------------------------------------------------------- */

static int threshold(u32 bits)
{
    return bits & 31 ? bits & 31 : 32;
}

static u32 source(const Machine *m, int which)
{
    int base = m->pin >> 15 & 31, level = m->exec & 15;

    switch (which) {
    case 0:
        return base ? pins_in >> base | pins_in << (32 - base) : pins_in;
    case 1:
        return m->x;
    case 2:
        return m->y;
    case 5:                        /* STATUS: is a FIFO below a level? */
        return (m->exec >> 4 & 1 ? m->got_count : m->sent_count) < level ? 0xFFFFFFFF : 0;
    case 6:
        return m->in;
    case 7:
        return m->out;
    }
    return 0;
}

static bool jumps(Machine *m, int condition)
{
    switch (condition) {
    case 1:
        return !m->x;
    case 2:
        return m->x-- != 0;
    case 3:
        return !m->y;
    case 4:
        return m->y-- != 0;
    case 5:
        return m->x != m->y;
    case 6:
        return pins_in >> (m->exec >> 24 & 31) & 1;
    case 7:
        return m->out_count < threshold(m->shift >> 25);
    }
    return true;
}

static int flag_of(const Block *b, const Machine *m, int index)
{
    return index & 16 ? (index & 4) | ((index + (m - b->machines)) & 3) : index & 7;
}

static bool wait_over(Block *b, Machine *m, int arg)
{
    bool wanted = arg >> 7 & 1, now;
    int index = arg & 31;

    switch (arg >> 5 & 3) {
    case 0:
        now = pins_in >> index & 1;
        break;
    case 1:
        now = pins_in >> ((index + (m->pin >> 15 & 31)) & 31) & 1;
        break;
    default:
        index = flag_of(b, m, index);
        now = b->irq >> index & 1;
        if (now && wanted) {
            b->irq &= ~(1u << index);
            changed(b);
        }
    }
    return now == wanted;
}

static bool shift_in(Block *b, Machine *m, int arg)
{
    int count = threshold(arg), limit_bits = threshold(m->shift >> 20);
    u32 v = source(m, arg >> 5), mask = count == 32 ? 0xFFFFFFFF : (1u << count) - 1;
    bool automatic = m->shift >> 16 & 1;

    if (automatic && m->in_count + count >= limit_bits && m->got_count >= got_size(m)) {
        b->debug |= 1u << (m - b->machines);
        return false;
    }
    if (count == 32) {
        m->in = v;
    } else if (m->shift >> 18 & 1) {
        m->in = m->in >> count | (v & mask) << (32 - count);
    } else {
        m->in = m->in << count | (v & mask);
    }
    m->in_count = m->in_count + count > 32 ? 32 : m->in_count + count;
    if (automatic && m->in_count >= limit_bits) {
        push(b, m);
    }
    return true;
}

static void put(int n, Machine *m, int where, u32 v, int count, bool *jumped)
{
    switch (where) {
    case 0:
        pins_write(n, &pio_out[n], m->pin & 31, m->pin >> 20 & 63, v);
        break;
    case 1:
        m->x = v;
        break;
    case 2:
        m->y = v;
        break;
    case 4:
        pins_write(n, &pio_oe[n], m->pin & 31, m->pin >> 20 & 63, v);
        break;
    case 5:
        m->pc = v & 31;
        *jumped = true;
        break;
    case 6:
        m->in = v;
        m->in_count = count;
        break;
    case 7:
        m->forced = v & 0xFFFF;
        break;
    }
}

static bool shift_out(Block *b, Machine *m, int arg, bool *jumped)
{
    int count = threshold(arg);
    u32 v;

    if (m->shift >> 17 & 1 && m->out_count >= threshold(m->shift >> 25) && !pull(b, m)) {
        return false;
    }
    if (count == 32) {
        v = m->out;
        m->out = 0;
    } else if (m->shift >> 19 & 1) {
        v = m->out & ((1u << count) - 1);
        m->out >>= count;
    } else {
        v = m->out >> (32 - count);
        m->out <<= count;
    }
    m->out_count = m->out_count + count > 32 ? 32 : m->out_count + count;
    put(b - blocks, m, arg >> 5, v, count, jumped);
    return true;
}

static u32 reversed(u32 v)
{
    u32 r = 0;

    for (int i = 0; i < 32; i++) {
        r = r << 1 | (v >> i & 1);
    }
    return r;
}

static void move(int n, Machine *m, int arg, bool *jumped)
{
    u32 v = source(m, arg & 7);
    int how = arg >> 3 & 3, where = arg >> 5;

    v = how == 1 ? ~v : how == 2 ? reversed(v) : v;
    if (where == 4) {
        m->forced = v & 0xFFFF;
    } else if (where == 7) {
        m->out = v;
        m->out_count = 0;
    } else {
        put(n, m, where, v, 0, jumped);
    }
}

/* PUSH, PULL */
static bool exchange(Block *b, Machine *m, int arg)
{
    bool block = arg >> 5 & 1, only_if = arg >> 6 & 1;

    if (arg >> 7) {
        if (only_if && m->out_count < threshold(m->shift >> 25)) {
            return true;
        }
        if (!pull(b, m)) {
            if (block) {
                return false;
            }
            m->out = m->x;
            m->out_count = 0;
        }
        return true;
    }
    if (only_if && m->in_count < threshold(m->shift >> 20)) {
        return true;
    }
    if (!push(b, m)) {
        if (block) {
            return false;
        }
        m->in = 0;
        m->in_count = 0;
    }
    return true;
}

static bool flag(Block *b, Machine *m, int arg)
{
    u32 bit = 1u << flag_of(b, m, arg & 31);

    if (arg >> 6 & 1) {
        b->irq &= ~bit;
    } else if (!m->irq_raised) {
        b->irq |= bit;
        m->irq_raised = arg >> 5 & 1;
    }
    changed(b);
    wake(b);
    if (m->irq_raised && b->irq & bit) {
        return false;
    }
    m->irq_raised = false;
    return true;
}

/* Runs one instruction; false: it waits */
static bool execute(Block *b, Machine *m, int op, bool *jumped)
{
    int n = b - blocks, arg = op & 0xFF, v = arg & 31;

    side_set(n, m, op);
    switch (op >> 13) {
    case 0:
        if (jumps(m, arg >> 5)) {
            m->pc = v;
            *jumped = true;
        }
        return true;
    case 1:
        return wait_over(b, m, arg);
    case 2:
        return shift_in(b, m, arg);
    case 3:
        return shift_out(b, m, arg, jumped);
    case 4:
        return exchange(b, m, arg);
    case 5:
        move(n, m, arg, jumped);
        return true;
    case 6:
        return flag(b, m, arg);
    }
    switch (arg >> 5) {            /* SET */
    case 0:
        pins_write(n, &pio_out[n], m->pin >> 5 & 31, m->pin >> 26 & 7, v);
        break;
    case 1:
        m->x = v;
        break;
    case 2:
        m->y = v;
        break;
    case 4:
        pins_write(n, &pio_oe[n], m->pin >> 5 & 31, m->pin >> 26 & 7, v);
        break;
    }
    return true;
}

static int delay_of(const Machine *m, int op)
{
    return (op >> 8 & 31) & ((1 << (5 - (m->pin >> 29))) - 1);
}

static u64 cycle(const Machine *m)
{
    return m->divider >> 16 ? m->divider >> 8 : 0x1000000;
}

/* --- Countdowns: most of what the machines do, most of the time --------------------------------------- */

/*
 * "loop: jmp y-- loop", and the PWM of the SDK's example and of the Servo library:
 * "loop: jmp x!=y skip / jmp done / skip: nop / done: jmp y-- loop". Their turns that
 * change no pin go by at once, up to the cycle `until`.
 */
static void skip_turns(const Block *b, Machine *m, u64 until)
{
    int op = b->program[m->pc], second, third, last;
    u32 *count = op >> 5 & 4 ? &m->y : &m->x;
    u64 turn, turns;

    if (!(until > m->next)) {
        return;
    }
    if ((op & 0xE0FF) == (0x40 | m->pc) || (op & 0xE0FF) == (0x80 | m->pc)) {
        turn = cycle(m) * (1 + delay_of(m, op));
        turns = (until - m->next) / turn;
        turns = turns < *count ? turns : *count;
        *count -= turns;
        m->next += turns * turn;
        return;
    }
    if (m->pc > 28 || (op & 0xE0FF) != (0xA0 | (m->pc + 2))) {
        return;
    }
    second = b->program[m->pc + 1];
    third = b->program[m->pc + 2];
    last = b->program[m->pc + 3];
    if ((second & 0xE0FF) != m->pc + 3 || (third & 0xE0FF) != 0xA042
        || (last & 0xE0FF) != (0x80 | m->pc) || (op | third | last) & 0x1F00) {
        return;
    }
    turn = cycle(m) * 3;
    turns = (until - m->next) / turn;
    if (m->y > m->x) {
        turns = turns < m->y - m->x ? turns : m->y - m->x;
    } else if (m->y == m->x) {
        return;
    } else {
        turns = turns < m->y ? turns : m->y;
    }
    m->y -= turns;
    m->next += turns * turn;
}

static void step(Block *b, Machine *m, u64 until)
{
    bool jumped = false, forced = m->forced >= 0;
    int op, pc = m->pc;

    if (!forced) {
        skip_turns(b, m, until);
        if (m->next >= until) {
            return;
        }
    }
    op = forced ? m->forced : (int)b->program[pc];
    m->forced = -1;
    if (!execute(b, m, op, &jumped)) {
        m->forced = forced ? op : -1;
        m->blocked = true;
        return;
    }
    m->exec &= ~(1u << 31);
    if (!jumped && !forced) {
        m->pc = pc == (int)(m->exec >> 12 & 31) ? (int)(m->exec >> 7 & 31) : (pc + 1) & 31;
    }
    m->next += cycle(m) * (1 + delay_of(m, op));
}

u64 pio_run(u64 until)
{
    u64 end = until << 8, now = cycles, stopped = until;

    interrupted = false;
    while (!interrupted) {
        Block *b = NULL;
        Machine *m = NULL;

        for (int i = 0; i < 8; i++) {
            Machine *one = &blocks[i / 4].machines[i % 4];

            if (one->enabled && !one->blocked && (!m || one->next < m->next)) {
                m = one;
                b = &blocks[i / 4];
            }
        }
        if (!m) {
            pio_busy = false;
            break;
        }
        if (m->next >= end) {
            break;
        }
        cycles = m->next >> 8;     /* what it does happens then */
        step(b, m, end);
        stopped = interrupted ? cycles : until;
    }
    cycles = now;
    return stopped;
}

/* --- Registers ------------------------------------------------------------------------------------------- */

static u32 machine_read(Block *b, Machine *m, u32 offset)
{
    switch (offset) {
    case 0x00:
        return m->divider;
    case 0x04:
        return (m->exec & 0x7FFFFFFF) | (u32)(m->blocked && m->forced >= 0) << 31;
    case 0x08:
        return m->shift;
    case 0x0C:
        return m->pc;
    case 0x10:
        return m->forced >= 0 ? (u32)m->forced : b->program[m->pc];
    }
    return m->pin;
}

static void machine_write(Block *b, Machine *m, u32 offset, u32 v)
{
    bool jumped = false;

    switch (offset) {
    case 0x00:
        m->divider = v & 0xFFFFFF00;
        break;
    case 0x04:
        m->exec = v & 0x7FFFFFFF;
        break;
    case 0x08:
        if ((v ^ m->shift) >> 30) {
            m->sent_count = m->got_count = 0;
        }
        m->shift = v;
        break;
    case 0x10:                     /* an instruction the processor makes it run at once */
        m->forced = -1;
        if (!execute(b, m, v & 0xFFFF, &jumped)) {
            m->forced = v & 0xFFFF;
            m->blocked = true;
        } else {
            m->blocked = false;
            m->next = cycles << 8;
        }
        break;
    case 0x14:
        m->pin = v;
        break;
    }
}

u32 pio_read(int block, u32 offset)
{
    Block *b = &blocks[block];
    u32 v = 0;

    if (offset >= 0xC8 && offset < 0x128) {
        return machine_read(b, &b->machines[(offset - 0xC8) / 0x18], (offset - 0xC8) % 0x18);
    }
    if (offset >= 0x20 && offset < 0x30) {
        Machine *m = &b->machines[(offset - 0x20) / 4];

        if (!m->got_count) {
            b->debug |= 1u << (8 + (m - b->machines));
            return 0;
        }
        v = m->got[0];
        memmove(m->got, m->got + 1, --m->got_count * sizeof(u32));
        changed(b);
        wake(b);
        return v;
    }
    switch (offset) {
    case 0x00:
        for (int i = 0; i < 4; i++) {
            v |= (u32)b->machines[i].enabled << i;
        }
        return v;
    case 0x04:
        for (int i = 0; i < 4; i++) {
            const Machine *m = &b->machines[i];

            v |= ((u32)(m->got_count >= got_size(m)) | (u32)!m->got_count << 8
                  | (u32)(m->sent_count >= sent_size(m)) << 16 | (u32)!m->sent_count << 24) << i;
        }
        return v;
    case 0x08:
        for (int i = 0; i < 4; i++) {
            if (b->machines[i].blocked && !b->machines[i].sent_count) {
                b->debug |= 1u << (24 + i);
            }
        }
        return b->debug;
    case 0x0C:
        for (int i = 0; i < 4; i++) {
            v |= (u32)(b->machines[i].sent_count | b->machines[i].got_count << 4) << 8 * i;
        }
        return v;
    case 0x30:
        return b->irq;
    case 0x3C:
        return pio_out[block];
    case 0x40:
        return pio_oe[block];
    case 0x44:
        return 0x200404;
    case 0x128:
        return raised(b);
    case 0x12C:
    case 0x138:
        return b->enables[offset == 0x138];
    case 0x130:
    case 0x13C:
        return b->forces[offset == 0x13C];
    case 0x134:
    case 0x140:
        return (raised(b) & b->enables[offset == 0x140]) | b->forces[offset == 0x140];
    }
    return 0;
}

static void enable(Block *b, u32 v)
{
    for (int i = 0; i < 4; i++) {
        Machine *m = &b->machines[i];
        bool on = v >> i & 1;

        if (v >> (4 + i) & 1) {    /* restarts: what it was in the middle of is forgotten */
            m->in = m->in_count = 0;
            m->out_count = 32;
            m->forced = -1;
            m->irq_raised = m->blocked = false;
        }
        if (on && (!m->enabled || v >> (8 + i) & 1)) {
            m->next = cycles << 8;
            m->blocked = false;
        }
        m->enabled = on;
        pio_busy |= on;
    }
}

void pio_write(int block, u32 offset, u32 value, u32 raw)
{
    Block *b = &blocks[block];

    if (offset >= 0xC8 && offset < 0x128) {
        machine_write(b, &b->machines[(offset - 0xC8) / 0x18], (offset - 0xC8) % 0x18, value);
    } else if (offset >= 0x48 && offset < 0xC8) {
        b->program[(offset - 0x48) / 4] = value & 0xFFFF;
    } else if (offset >= 0x10 && offset < 0x20) {
        Machine *m = &b->machines[(offset - 0x10) / 4];

        if (m->sent_count < sent_size(m)) {
            m->sent[m->sent_count++] = value;
        } else {
            b->debug |= 1u << (16 + (m - b->machines));
        }
    }
    switch (offset) {
    case 0x00:
        enable(b, value);
        break;
    case 0x08:
        b->debug &= ~raw;
        break;
    case 0x30:
        b->irq &= ~raw;
        break;
    case 0x34:
        b->irq |= value & 0xFF;
        break;
    case 0x12C:
    case 0x138:
        b->enables[offset == 0x138] = value & 0xFFF;
        break;
    case 0x130:
    case 0x13C:
        b->forces[offset == 0x13C] = value & 0xFFF;
        break;
    }
    changed(b);
    wake(b);
    if (pio_busy) {
        limit = 0;                 /* the machines run next to the processors from now on */
    }
}

void pio_reset(int block)
{
    memset(&blocks[block], 0, sizeof(Block));
    for (int i = 0; i < 4; i++) {
        Machine *m = &blocks[block].machines[i];

        m->divider = 0x10000;
        m->exec = 0x1F000;
        m->shift = 0xC0000;
        m->pin = 0x14000000;
        m->out_count = 32;
        m->forced = -1;
    }
    pio_out[block] = pio_oe[block] = 0;
    changed(&blocks[block]);
    pins_update(0xFFFFFFFF);
}
