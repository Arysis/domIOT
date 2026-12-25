/*
 * domiot-rp2040: the two Cortex-M0+ processors, their interrupts and SysTick.
 * License: GPL-3.0-or-later, see rp2040.h.
 *
 * Every instruction of ARMv6-M, with the cycles the Cortex-M0+ manual gives. The flash
 * answers at once: the chip's cache is not played.
 */

#include <stdio.h>

#include "rp2040.h"

#define FIRST_IRQ 16
#define LOWEST 256             /* the priority of a program that handles no exception */

enum { NMI = 2, HARD_FAULT = 3, SV_CALL = 11, PEND_SV = 14, SYS_TICK = 15 };

Core cores[2];
Core *core = &cores[0];

#define SP r[13]
#define LR r[14]
#define PC r[15]

/* --- Crashes ------------------------------------------------------------------------------ */

void core_crash(Core *c, const char *why)
{
    char text[300];

    if (!c->dead) {
        snprintf(text, sizeof(text), "[emulator] The program crashed at 0x%08x: %s. It stays "
                 "stopped until the board restarts.", (unsigned)c->PC, why);
        chip_says(text);
    }
    c->dead = true;
    limit = 0;
}

/* --- Interrupts ---------------------------------------------------------------------------- */

static int priority_of(const Core *c, int exception)
{
    switch (exception) {
    case 0:
        return LOWEST;
    case NMI:
        return -2;
    case HARD_FAULT:
        return -1;
    case SV_CALL:
        return c->handlers2 >> 30;
    case PEND_SV:
        return c->handlers3 >> 22 & 3;
    case SYS_TICK:
        return c->handlers3 >> 30;
    default:
        return exception >= FIRST_IRQ ? c->priority[exception - FIRST_IRQ] >> 6 : LOWEST;
    }
}

/* The most urgent exception that waits for its turn, 0: none */
static int most_urgent(const Core *c)
{
    int best = 0, best_priority = LOWEST;
    u32 irqs = (c->lines | c->pending) & c->enabled;

    if (c->sv_call) {
        best = SV_CALL;
        best_priority = priority_of(c, SV_CALL);
    }
    if (c->pend_sv && priority_of(c, PEND_SV) < best_priority) {
        best = PEND_SV;
        best_priority = priority_of(c, PEND_SV);
    }
    if (c->pend_tick && priority_of(c, SYS_TICK) < best_priority) {
        best = SYS_TICK;
        best_priority = priority_of(c, SYS_TICK);
    }
    while (irqs) {
        int irq = __builtin_ctz(irqs);

        irqs &= irqs - 1;
        if (c->priority[irq] >> 6 < best_priority) {
            best = FIRST_IRQ + irq;
            best_priority = c->priority[irq] >> 6;
        }
    }
    return best;
}

void irq_line_of(int which, int irq, bool level)
{
    Core *c = &cores[which];
    u32 bit = 1u << irq;

    if (level && !(c->lines & bit)) {
        c->lines |= bit;
        if (c->sys_control & 16) {
            c->event = true;   /* SEVONPEND */
        }
        if (c->enabled & bit) {
            limit = 0;
        }
    } else if (!level) {
        c->lines &= ~bit;
    }
}

void irq_line(int irq, bool level)
{
    irq_line_of(0, irq, level);
    irq_line_of(1, irq, level);
}

static u32 status(const Core *c)
{
    return (c->nz & 0x80000000) | (c->nz ? 0 : 0x40000000) | (u32)c->carry << 29
        | (u32)c->overflow << 28;
}

static void set_status(Core *c, u32 v)
{
    c->nz = v & 0x40000000 ? 0 : v & 0x80000000 ? 0x80000000 : 1;
    c->carry = v >> 29 & 1;
    c->overflow = v >> 28 & 1;
}

static void use_stack(Core *c, bool process)
{
    if (c->process_stack != process) {
        u32 sp = c->SP;

        c->SP = c->other_sp;
        c->other_sp = sp;
        c->process_stack = process;
    }
}

static void enter(Core *c, int exception)
{
    u32 pad = c->SP & 4, sp = (c->SP - 32) & ~7;
    u32 back = c->exception ? 0xFFFFFFF1 : c->process_stack ? 0xFFFFFFFD : 0xFFFFFFF9;

    write32(sp, c->r[0]);
    write32(sp + 4, c->r[1]);
    write32(sp + 8, c->r[2]);
    write32(sp + 12, c->r[3]);
    write32(sp + 16, c->r[12]);
    write32(sp + 20, c->LR);
    write32(sp + 24, c->PC);
    write32(sp + 28, status(c) | 1 << 24 | pad << 7 | c->exception);
    c->SP = sp;
    use_stack(c, false);
    c->LR = back;
    c->exception = exception;
    c->active[exception] = true;
    c->event = true;
    core_jump(c, read32(c->vectors + 4 * exception));
    cycles += 15;
}

static void leave(Core *c, u32 how)
{
    u32 sp, psr;

    c->active[c->exception] = false;
    use_stack(c, (how & 15) == 13);
    sp = c->SP;
    c->r[0] = read32(sp);
    c->r[1] = read32(sp + 4);
    c->r[2] = read32(sp + 8);
    c->r[3] = read32(sp + 12);
    c->r[12] = read32(sp + 16);
    c->LR = read32(sp + 20);
    psr = read32(sp + 28);
    c->SP = (sp + 32) | (psr >> 7 & 4);
    set_status(c, psr);
    c->exception = psr & 63;
    c->event = true;
    core_jump(c, read32(sp + 24) | 1);
    cycles += 13;
    limit = 0;   /* another exception may have waited for this one's end */
}

/* Takes the exception whose turn has come */
static void take_exceptions(Core *c)
{
    int next = most_urgent(c);

    if (!next || c->masked || priority_of(c, next) >= priority_of(c, c->exception)) {
        return;
    }
    if (next == SV_CALL) {
        c->sv_call = false;
    } else if (next == PEND_SV) {
        c->pend_sv = false;
    } else if (next == SYS_TICK) {
        c->pend_tick = false;
    } else {
        c->pending &= ~(1u << (next - FIRST_IRQ));
    }
    enter(c, next);
}

bool core_wakes(Core *c)
{
    int next;

    if (c->waiting) {
        next = most_urgent(c);
        if (c->event || (next && priority_of(c, next) < priority_of(c, c->exception))) {
            c->waiting = false;
        }
    }
    return !c->waiting;
}

/* --- Jumps ---------------------------------------------------------------------------------- */

void core_jump(Core *c, u32 addr)
{
    if (!(addr & 1)) {
        core_crash(c, "it jumped to an address that holds no code (a null function, or a "
                   "damaged stack)");
        return;
    }
    addr &= ~1;
    if (addr - 0x20000000 < RAM_SIZE) {
        c->code = (uintptr_t)ram - 0x20000000;
    } else if (in_flash(addr)) {
        c->code = (uintptr_t)flash - (addr & ~(FLASH_SIZE - 1));
    } else if (addr < ROM_SIZE) {
        c->code = (uintptr_t)rom;
    } else {
        core_crash(c, "it jumped out of the memory (a damaged stack or pointer)");
        return;
    }
    c->PC = addr;
}

/* BX and POP: the end of an exception, too */
static void jump_or_return(Core *c, u32 addr)
{
    if (addr >> 28 == 15 && c->exception) {
        leave(c, addr);
    } else {
        core_jump(c, addr);
    }
}

/* --- Restarts -------------------------------------------------------------------------------- */

static void tick_plan(Core *c);

static void on_tick(void *arg)
{
    Core *c = arg;

    c->tick_wrapped = true;
    if (c->tick_control & 2) {
        c->pend_tick = true;
        limit = 0;
    }
    tick_plan(c);
}

void core_reset(Core *c)
{
    Timer tick = c->tick;

    timer_stop(&c->tick);
    tick = c->tick;
    *c = (Core) { .nz = 1, .tick = tick };
    c->tick.fire = on_tick;
    c->tick.arg = c;
}

void core_start(Core *c, u32 vectors, u32 stack, u32 entry)
{
    c->running = true;
    c->vectors = vectors;
    c->SP = stack & ~3;
    c->LR = 0xFFFFFFFF;
    core_jump(c, entry);
}

/* --- The private registers -------------------------------------------------------------------- */

static u32 tick_value(const Core *c)
{
    u32 span = c->tick_reload + 1;

    return c->tick_control & 1 && c->tick_reload
        ? c->tick_reload - (u32)((cycles - c->tick_from) % span) : 0;
}

/* The next time SysTick reaches 0 */
static void tick_plan(Core *c)
{
    if (c->tick_control & 1 && c->tick_reload) {
        timer_set(&c->tick, now_ns() + 1 + (int64_t)(tick_value(c) * 1e9 / clock_hz()));
    } else {
        timer_stop(&c->tick);
    }
}

u32 ppb_read(u32 offset)
{
    Core *c = core;
    u32 v = 0;

    switch (offset) {
    case 0xE010:
        v = c->tick_control | (u32)c->tick_wrapped << 16;
        c->tick_wrapped = false;
        return v;
    case 0xE014:
        return c->tick_reload;
    case 0xE018:
        return tick_value(c);
    case 0xE100:
    case 0xE180:
        return c->enabled;
    case 0xE200:
    case 0xE280:
        return c->pending | c->lines;
    case 0xED00:
        return 0x410CC601;     /* CPUID: Cortex-M0+ r0p1 */
    case 0xED04:
        return c->exception | most_urgent(c) << 12 | (u32)c->pend_tick << 26
            | (u32)c->pend_sv << 28;
    case 0xED08:
        return c->vectors;
    case 0xED0C:
        return 0xFA050000;
    case 0xED10:
        return c->sys_control;
    case 0xED14:
        return 0x204;
    case 0xED1C:
        return c->handlers2;
    case 0xED20:
        return c->handlers3;
    case 0xED90:
        return 8 << 8;         /* the memory protection's 8 regions: they are not enforced */
    }
    if (offset >= 0xE400 && offset < 0xE420) {
        for (int i = 3; i >= 0; i--) {
            v = v << 8 | c->priority[(offset & 0x1C) + i];
        }
    }
    return v;
}

void ppb_write(u32 offset, u32 value)
{
    Core *c = core;

    switch (offset) {
    case 0xE010:
        if (value & 1 && !(c->tick_control & 1)) {
            c->tick_from = cycles;
        }
        c->tick_control = value & 7;
        tick_plan(c);
        break;
    case 0xE014:
        c->tick_reload = value & 0xFFFFFF;
        c->tick_from = cycles;
        tick_plan(c);
        break;
    case 0xE018:
        c->tick_from = cycles;
        c->tick_wrapped = false;
        tick_plan(c);
        break;
    case 0xE100:
        c->enabled |= value;
        break;
    case 0xE180:
        c->enabled &= ~value;
        break;
    case 0xE200:
        c->pending |= value;
        break;
    case 0xE280:
        c->pending &= ~value;
        break;
    case 0xED04:
        c->pend_sv = (c->pend_sv || value >> 28 & 1) && !(value >> 27 & 1);
        c->pend_tick = (c->pend_tick || value >> 26 & 1) && !(value >> 25 & 1);
        break;
    case 0xED08:
        c->vectors = value & ~0xFF;
        break;
    case 0xED0C:
        if (value >> 16 == 0x05FA && value & 4) {
            chip_reset();
        }
        break;
    case 0xED10:
        c->sys_control = value & 0x16;
        break;
    case 0xED1C:
        c->handlers2 = value;
        break;
    case 0xED20:
        c->handlers3 = value;
        break;
    default:
        if (offset >= 0xE400 && offset < 0xE420) {
            for (int i = 0; i < 4; i++) {
                c->priority[(offset & 0x1C) + i] = value >> 8 * i & 0xC0;
            }
        }
    }
    limit = 0;
}

/* --- Instructions ------------------------------------------------------------------------------ */

static inline u32 add(Core *c, u32 a, u32 b, u32 carry)
{
    u64 sum = (u64)a + b + carry;
    u32 v = (u32)sum;

    c->nz = v;
    c->carry = sum >> 32;
    c->overflow = (~(a ^ b) & (a ^ v)) >> 31;
    return v;
}

static inline bool condition(const Core *c, int which)
{
    bool n = c->nz >> 31, z = !c->nz, yes;

    switch (which >> 1) {
    case 0:
        yes = z;
        break;
    case 1:
        yes = c->carry;
        break;
    case 2:
        yes = n;
        break;
    case 3:
        yes = c->overflow;
        break;
    case 4:
        yes = c->carry && !z;
        break;
    case 5:
        yes = n == c->overflow;
        break;
    default:
        yes = n == c->overflow && !z;
    }
    return yes != (which & 1);
}

static bool misaligned(Core *c, u32 addr, int size)
{
    if (addr & (size - 1)) {
        core_crash(c, "it read or wrote a number at an address that does not suit its size "
                   "(a cast pointer)");
        return true;
    }
    return false;
}

static u32 special_read(Core *c, int which)
{
    switch (which) {
    case 0 ... 7:
        return (which & 4 ? 0 : status(c)) | (which & 1 ? c->exception : 0);
    case 8:
        return c->process_stack ? c->other_sp : c->SP;
    case 9:
        return c->process_stack ? c->SP : c->other_sp;
    case 16:
        return c->masked;
    case 20:
        return c->process_stack << 1 | c->unprivileged;
    }
    return 0;
}

static void special_write(Core *c, int which, u32 v)
{
    switch (which) {
    case 0 ... 3:
        set_status(c, v);
        break;
    case 8:
        *(c->process_stack ? &c->other_sp : &c->SP) = v & ~3;
        break;
    case 9:
        *(c->process_stack ? &c->SP : &c->other_sp) = v & ~3;
        break;
    case 16:
        c->masked = v & 1;
        limit = 0;
        break;
    case 20:
        c->unprivileged = v & 1;
        if (!c->exception) {
            use_stack(c, v >> 1 & 1);
        }
        break;
    }
}

/* BL, MSR, MRS and the barriers: the only instructions of 32 bits */
static void wide(Core *c, u32 op, u32 low)
{
    if ((low & 0xD000) == 0xD000) {
        u32 s = op >> 10 & 1, i1 = !((low >> 13 & 1) ^ s), i2 = !((low >> 11 & 1) ^ s);
        u32 by = (op & 0x3FF) << 12 | (low & 0x7FF) << 1 | i1 << 23 | i2 << 22 | (s ? 0xFF000000 : 0);

        c->LR = c->PC | 1;
        core_jump(c, (c->PC + by) | 1);
        cycles += 2;
    } else if ((op & 0xFFF0) == 0xF380) {
        special_write(c, low & 0xFF, c->r[op & 15]);
        cycles += 2;
    } else if (op == 0xF3EF) {
        c->r[low >> 8 & 15] = special_read(c, low & 0xFF);
        cycles += 2;
    } else if (op == 0xF3BF) {
        cycles += 2;           /* DSB, DMB, ISB: nothing here is out of order */
    } else {
        core_crash(c, "it ran into an instruction that does not exist (damaged code)");
    }
}

/* 0100 00xx: the operations between two registers */
static void alu(Core *c, u32 op)
{
    u32 *d = &c->r[op & 7], v = c->r[op >> 3 & 7], n = v & 0xFF;

    switch (op >> 6 & 15) {
    case 0:
        c->nz = *d &= v;
        break;
    case 1:
        c->nz = *d ^= v;
        break;
    case 2:                    /* LSL */
        if (n) {
            c->carry = n <= 32 && *d >> (32 - n) & 1;
            *d = n < 32 ? *d << n : 0;
        }
        c->nz = *d;
        break;
    case 3:                    /* LSR */
        if (n) {
            c->carry = n <= 32 && *d >> (n - 1) & 1;
            *d = n < 32 ? *d >> n : 0;
        }
        c->nz = *d;
        break;
    case 4:                    /* ASR */
        if (n) {
            c->carry = (int32_t)*d >> (n < 32 ? n - 1 : 31) & 1;
            *d = (int32_t)*d >> (n < 32 ? n : 31);
        }
        c->nz = *d;
        break;
    case 5:
        *d = add(c, *d, v, c->carry);
        break;
    case 6:
        *d = add(c, *d, ~v, c->carry);
        break;
    case 7:                    /* ROR */
        if (n) {
            n &= 31;
            *d = n ? *d >> n | *d << (32 - n) : *d;
            c->carry = *d >> 31;
        }
        c->nz = *d;
        break;
    case 8:
        c->nz = *d & v;
        break;
    case 9:
        *d = add(c, 0, ~v, 1);
        break;
    case 10:
        add(c, *d, ~v, 1);
        break;
    case 11:
        add(c, *d, v, 0);
        break;
    case 12:
        c->nz = *d |= v;
        break;
    case 13:
        c->nz = *d *= v;
        break;
    case 14:
        c->nz = *d &= ~v;
        break;
    case 15:
        c->nz = *d = ~v;
        break;
    }
}

/* 1011 xxxx: the stack, small conversions, waits */
static void misc(Core *c, u32 op)
{
    u32 *d = &c->r[op & 7], v = c->r[op >> 3 & 7], sp;

    switch (op >> 8 & 15) {
    case 0:
        c->SP += (op & 0x80 ? -(op & 0x7F) : op & 0x7F) * 4;
        break;
    case 2:
        *d = op & 0x80 ? (op & 0x40 ? v & 0xFF : v & 0xFFFF)
            : op & 0x40 ? (u32)(int8_t)v : (u32)(int16_t)v;
        break;
    case 4:
    case 5:                    /* PUSH */
        sp = c->SP - 4 * (__builtin_popcount(op & 0xFF) + (op >> 8 & 1));
        c->SP = sp;
        for (int i = 0; i < 8; i++) {
            if (op >> i & 1) {
                write32(sp, c->r[i]);
                sp += 4;
                cycles++;
            }
        }
        if (op & 0x100) {
            write32(sp, c->LR);
            cycles++;
        }
        break;
    case 6:
        if ((op & 0xFFEF) == 0xB662) {   /* CPSIE, CPSID */
            c->masked = op >> 4 & 1;
            limit = 0;
            break;
        }
        core_crash(c, "it ran into an instruction that does not exist (damaged code)");
        break;
    case 10:
        if ((op & 0xC0) == 0) {
            *d = __builtin_bswap32(v);
        } else if ((op & 0xC0) == 0x40) {
            *d = (v >> 8 & 0x00FF00FF) | (v & 0x00FF00FF) << 8;
        } else {
            *d = (u32)(int16_t)__builtin_bswap16(v);
        }
        break;
    case 12:
    case 13:                   /* POP */
        sp = c->SP;
        for (int i = 0; i < 8; i++) {
            if (op >> i & 1) {
                c->r[i] = read32(sp);
                sp += 4;
                cycles++;
            }
        }
        c->SP = sp;
        if (op & 0x100) {
            c->SP = sp + 4;
            cycles += 3;
            jump_or_return(c, read32(sp));
        }
        break;
    case 14:                   /* BKPT: how the SDK's panic() and exit() end */
        core_crash(c, "it stopped itself (panic, abort or a failed assertion)");
        break;
    case 15:
        if (op == 0xBF20 || op == 0xBF30) {   /* WFE, WFI */
            if (op == 0xBF20 && c->event) {
                c->event = false;
            } else {
                c->event = false;
                c->waiting = true;
                limit = 0;
            }
        } else if (op == 0xBF40) {            /* SEV */
            cores[0].event = cores[1].event = true;
            limit = 0;
        }
        break;
    default:
        core_crash(c, "it ran into an instruction that does not exist (damaged code)");
    }
}

void core_run(Core *c)
{
    core = c;
    take_exceptions(c);
    while (cycles < limit) {
        const uint8_t *at = (const uint8_t *)(c->code + c->PC);
        u32 op = at[0] | at[1] << 8, v, addr;
        u32 *d = &c->r[op & 7];
        u32 rs = c->r[op >> 3 & 7];

        c->PC += 2;
        cycles++;
        switch (op >> 8) {
        case 0x00 ... 0x07:    /* LSLS #, or MOVS */
            v = op >> 6 & 31;
            if (v) {
                c->carry = rs >> (32 - v) & 1;
            }
            c->nz = *d = rs << v;
            break;
        case 0x08 ... 0x0F:    /* LSRS # */
            v = op >> 6 & 31;
            c->carry = rs >> (v ? v - 1 : 31) & 1;
            c->nz = *d = v ? rs >> v : 0;
            break;
        case 0x10 ... 0x17:    /* ASRS # */
            v = op >> 6 & 31;
            c->carry = rs >> (v ? v - 1 : 31) & 1;
            c->nz = *d = (int32_t)rs >> (v ? v : 31);
            break;
        case 0x18 ... 0x19:
            *d = add(c, rs, c->r[op >> 6 & 7], 0);
            break;
        case 0x1A ... 0x1B:
            *d = add(c, rs, ~c->r[op >> 6 & 7], 1);
            break;
        case 0x1C ... 0x1D:
            *d = add(c, rs, op >> 6 & 7, 0);
            break;
        case 0x1E ... 0x1F:
            *d = add(c, rs, ~(op >> 6 & 7), 1);
            break;
        case 0x20 ... 0x27:
            c->nz = c->r[op >> 8 & 7] = op & 0xFF;
            break;
        case 0x28 ... 0x2F:
            add(c, c->r[op >> 8 & 7], ~(op & 0xFF), 1);
            break;
        case 0x30 ... 0x37:
            c->r[op >> 8 & 7] = add(c, c->r[op >> 8 & 7], op & 0xFF, 0);
            break;
        case 0x38 ... 0x3F:
            c->r[op >> 8 & 7] = add(c, c->r[op >> 8 & 7], ~(op & 0xFF), 1);
            break;
        case 0x40 ... 0x43:
            alu(c, op);
            break;
        case 0x44 ... 0x46: {  /* ADD, CMP, MOV with any register */
            int to = (op & 7) | (op >> 4 & 8), from = op >> 3 & 15;

            v = from == 15 ? c->PC + 2 : c->r[from];
            addr = to == 15 ? c->PC + 2 : c->r[to];
            if (op >> 8 == 0x45) {
                add(c, addr, ~v, 1);
                break;
            }
            v += op >> 8 == 0x44 ? addr : 0;
            if (to == 15) {
                core_jump(c, v | 1);
                cycles++;
            } else {
                c->r[to] = to == 13 ? v & ~3 : v;
            }
            break;
        }
        case 0x47:             /* BX, BLX */
            v = c->r[op >> 3 & 15];
            if (op & 0x80) {
                c->LR = c->PC | 1;
            }
            cycles++;
            jump_or_return(c, v);
            break;
        case 0x48 ... 0x4F:    /* LDR from the constants after the function */
            c->r[op >> 8 & 7] = read32(((c->PC + 2) & ~3) + (op & 0xFF) * 4);
            cycles++;
            break;
        case 0x50 ... 0x5F:
            addr = rs + c->r[op >> 6 & 7];
            cycles++;
            switch (op >> 9 & 7) {
            case 0:
                if (!misaligned(c, addr, 4)) {
                    write32(addr, *d);
                }
                break;
            case 1:
                if (!misaligned(c, addr, 2)) {
                    write16(addr, *d);
                }
                break;
            case 2:
                write8(addr, *d);
                break;
            case 3:
                *d = (u32)(int8_t)read8(addr);
                break;
            case 4:
                if (!misaligned(c, addr, 4)) {
                    *d = read32(addr);
                }
                break;
            case 5:
                if (!misaligned(c, addr, 2)) {
                    *d = read16(addr);
                }
                break;
            case 6:
                *d = read8(addr);
                break;
            case 7:
                if (!misaligned(c, addr, 2)) {
                    *d = (u32)(int16_t)read16(addr);
                }
                break;
            }
            break;
        case 0x60 ... 0x67:
            addr = rs + (op >> 6 & 31) * 4;
            cycles++;
            if (!misaligned(c, addr, 4)) {
                write32(addr, *d);
            }
            break;
        case 0x68 ... 0x6F:
            addr = rs + (op >> 6 & 31) * 4;
            cycles++;
            if (!misaligned(c, addr, 4)) {
                *d = read32(addr);
            }
            break;
        case 0x70 ... 0x77:
            cycles++;
            write8(rs + (op >> 6 & 31), *d);
            break;
        case 0x78 ... 0x7F:
            cycles++;
            *d = read8(rs + (op >> 6 & 31));
            break;
        case 0x80 ... 0x87:
            addr = rs + (op >> 6 & 31) * 2;
            cycles++;
            if (!misaligned(c, addr, 2)) {
                write16(addr, *d);
            }
            break;
        case 0x88 ... 0x8F:
            addr = rs + (op >> 6 & 31) * 2;
            cycles++;
            if (!misaligned(c, addr, 2)) {
                *d = read16(addr);
            }
            break;
        case 0x90 ... 0x97:
            cycles++;
            write32(c->SP + (op & 0xFF) * 4, c->r[op >> 8 & 7]);
            break;
        case 0x98 ... 0x9F:
            cycles++;
            c->r[op >> 8 & 7] = read32(c->SP + (op & 0xFF) * 4);
            break;
        case 0xA0 ... 0xA7:
            c->r[op >> 8 & 7] = ((c->PC + 2) & ~3) + (op & 0xFF) * 4;
            break;
        case 0xA8 ... 0xAF:
            c->r[op >> 8 & 7] = c->SP + (op & 0xFF) * 4;
            break;
        case 0xB0 ... 0xB0:
        case 0xB2 ... 0xBF:
            misc(c, op);
            break;
        case 0xC0 ... 0xC7:    /* STM */
            addr = c->r[op >> 8 & 7];
            if (misaligned(c, addr, 4)) {
                break;
            }
            for (int i = 0; i < 8; i++) {
                if (op >> i & 1) {
                    write32(addr, c->r[i]);
                    addr += 4;
                    cycles++;
                }
            }
            c->r[op >> 8 & 7] = addr;
            break;
        case 0xC8 ... 0xCF:    /* LDM */
            addr = c->r[op >> 8 & 7];
            if (misaligned(c, addr, 4)) {
                break;
            }
            for (int i = 0; i < 8; i++) {
                if (op >> i & 1) {
                    c->r[i] = read32(addr);
                    addr += 4;
                    cycles++;
                }
            }
            if (!(op >> (op >> 8 & 7) & 1)) {
                c->r[op >> 8 & 7] = addr;
            }
            break;
        case 0xD0 ... 0xDD:
            if (condition(c, op >> 8 & 15)) {
                c->PC += 2 + (u32)(int8_t)op * 2;
                cycles++;
            }
            break;
        case 0xDE:             /* never a program's: rom.c's functions */
            if (c->PC <= ROM_SIZE) {
                rom_call(c, op & 0xFF);
            } else {
                core_crash(c, "it reached a place the compiler thought impossible (UDF)");
            }
            break;
        case 0xDF:
            c->sv_call = true;
            limit = 0;
            break;
        case 0xE0 ... 0xE7:
            c->PC += 2 + ((u32)((int32_t)(op << 21) >> 21) << 1);
            cycles++;
            break;
        case 0xF0 ... 0xF7:
            v = at[2] | at[3] << 8;
            c->PC += 2;
            wide(c, op, v);
            break;
        default:
            core_crash(c, "it ran into an instruction that does not exist (damaged code, or "
                       "a call through a wrong pointer)");
        }
    }
}
