/*
 * domiot-rp2040: the functions of the chip's boot ROM. License: GPL-3.0-or-later, see
 * rp2040.h.
 *
 * Raspberry Pi's own ROM may only be used on their chip (its floating-point functions), so
 * this one holds just the tables that programs look functions up in, as the datasheet
 * describes them (2.8.3); each function is one impossible instruction that ends up in
 * rom_call(), which does the work and returns. The calculations follow the datasheet:
 * numbers too small for the normal format are zero, and conversions to integers round
 * down and stop at the limits.
 */

#include <math.h>
#include <string.h>

#include "rp2040.h"

enum {
    LOOKUP, POPCOUNT, REVERSE, CLZ, CTZ, MEMSET, MEMCPY, CONNECT_FLASH, EXIT_XIP, ERASE,
    PROGRAM, FLUSH_CACHE, ENTER_XIP, USB_BOOT, WAIT_FOR_VECTOR,
    FLOATS = 0x40,             /* then one for each word of the table 'SF' */
    DOUBLES = 0x80,            /* and of 'SD' */
};

#define TABLE_WORDS 32
#define FUNCTIONS 0x300        /* where they are: two bytes each */
#define FUNCTION_TABLE 0x40
#define DATA_TABLE 0xC0
#define FLOAT_TABLE 0x100
#define DOUBLE_TABLE 0x184
#define CODE(a, b) ((a) | (b) << 8)
#define ADDRESS(n) (FUNCTIONS + 2 * (n) + 1)

static void half_put(int at, int v)
{
    rom[at] = v;
    rom[at + 1] = v >> 8;
}

void rom_init(void)
{
    static const struct { int code, function; } functions[] = {
        { CODE('P', '3'), POPCOUNT }, { CODE('R', '3'), REVERSE }, { CODE('L', '3'), CLZ },
        { CODE('T', '3'), CTZ }, { CODE('M', 'S'), MEMSET }, { CODE('S', '4'), MEMSET },
        { CODE('M', 'C'), MEMCPY }, { CODE('C', '4'), MEMCPY },
        { CODE('I', 'F'), CONNECT_FLASH }, { CODE('E', 'X'), EXIT_XIP },
        { CODE('R', 'E'), ERASE }, { CODE('R', 'P'), PROGRAM },
        { CODE('F', 'C'), FLUSH_CACHE }, { CODE('C', 'X'), ENTER_XIP },
        { CODE('U', 'B'), USB_BOOT }, { CODE('W', 'V'), WAIT_FOR_VECTOR },
    };

    memset(rom + FUNCTIONS, 0xFF, sizeof(rom) - FUNCTIONS);
    memcpy(rom + 0x10, "Mu\1\3", 4);   /* the third version: chip B2 */
    half_put(0x14, FUNCTION_TABLE);
    half_put(0x16, DATA_TABLE);
    half_put(0x18, ADDRESS(LOOKUP));
    for (int i = 0; i < LEN(functions); i++) {
        half_put(FUNCTION_TABLE + 4 * i, functions[i].code);
        half_put(FUNCTION_TABLE + 4 * i + 2, ADDRESS(functions[i].function));
    }
    half_put(DATA_TABLE, CODE('S', 'F'));
    half_put(DATA_TABLE + 2, FLOAT_TABLE);
    half_put(DATA_TABLE + 4, CODE('S', 'D'));
    half_put(DATA_TABLE + 6, DOUBLE_TABLE);
    rom[FLOAT_TABLE - 2] = rom[DOUBLE_TABLE - 2] = TABLE_WORDS;
    for (int i = 0; i < TABLE_WORDS; i++) {
        word_put(rom + FLOAT_TABLE + 4 * i, ADDRESS(FLOATS + i));
        word_put(rom + DOUBLE_TABLE + 4 * i, ADDRESS(DOUBLES + i));
    }
    for (int i = 0; i < 256; i++) {
        half_put(FUNCTIONS + 2 * i, 0xDE00 | i);
    }
}

/* --- Numbers ------------------------------------------------------------------------------ */

/* The words of the tables, the same for float and double (pico/bootrom/sf_table.h) */
enum {
    ADD, SUB, MUL, DIV, CMP_FAST, CMP_FLAGS, SQRT, TO_INT, TO_FIX, TO_UINT, TO_UFIX,
    FROM_INT, FROM_FIX, FROM_UINT, FROM_UFIX, COS, SIN, TAN, SINCOS, EXP, LN, CMP, ATAN2,
    FROM_INT64, FROM_FIX64, FROM_UINT64, FROM_UFIX64, TO_INT64, TO_FIX64, TO_UINT64,
    TO_UFIX64, CONVERT,
};

static double get_float(u32 bits)
{
    float f;

    if (!(bits & 0x7F800000)) {
        bits &= 0x80000000;    /* a number too small is zero */
    }
    memcpy(&f, &bits, 4);
    return isnan(f) ? copysign(INFINITY, f) : f;
}

static u32 float_bits(double v)
{
    float f = (float)v;
    u32 bits;

    memcpy(&bits, &f, 4);
    return bits & 0x7F800000 ? bits : bits & 0x80000000;
}

static double get_double(u32 low, u32 high)
{
    u64 bits = (u64)high << 32 | low;
    double d;

    if (!(high & 0x7FF00000)) {
        bits = (u64)(high & 0x80000000) << 32;
    }
    memcpy(&d, &bits, 8);
    return isnan(d) ? copysign(INFINITY, d) : d;
}

static u64 double_bits(double d)
{
    u64 bits;

    memcpy(&bits, &d, 8);
    return bits >> 52 & 0x7FF ? bits : bits & (u64)1 << 63;
}

/* Rounded down, and held between the limits */
static int64_t to_signed(double v, int bits)
{
    double top = ldexp(1, bits - 1);

    v = floor(v);
    return v >= top ? (int64_t)(((u64)1 << (bits - 1)) - 1)
        : v < -top ? -(int64_t)((u64)1 << (bits - 2)) * 2 : (int64_t)v;
}

static u64 to_unsigned(double v, int bits)
{
    v = floor(v);
    return v <= 0 ? 0 : v >= ldexp(1, bits) ? UINT64_MAX >> (64 - bits) : (u64)v;
}

static void put64(Core *c, u64 v)
{
    c->r[0] = (u32)v;
    c->r[1] = v >> 32;
}

/* `wide` numbers are doubles, in pairs of registers */
static void calculate(Core *c, int what, bool wide)
{
    u32 *r = c->r;
    double a = wide ? get_double(r[0], r[1]) : get_float(r[0]);
    double b = wide ? get_double(r[2], r[3]) : get_float(r[1]);
    double v = 0;
    u32 bits = wide ? r[2] : r[1];         /* after the point, for the numbers read */
    int64_t whole = (int64_t)((u64)r[1] << 32 | r[0]);
    int order = a < b ? -1 : a > b;

    cycles += wide ? 120 : 60;             /* about what the ROM takes */
    switch (what) {
    case ADD:
        v = a + b;
        break;
    case SUB:
        v = a - b;
        break;
    case MUL:
        v = a * b;
        break;
    case DIV:
        v = a / b;
        break;
    case CMP_FAST:
    case CMP:
        r[0] = order;
        return;
    case CMP_FLAGS:
        c->nz = order;
        c->carry = order >= 0;
        c->overflow = false;
        return;
    case SQRT:
        v = a < 0 ? -INFINITY : sqrt(a);
        break;
    case TO_INT:
        r[0] = (u32)to_signed(a, 32);
        return;
    case TO_FIX:
        r[0] = (u32)to_signed(ldexp(a, (int)bits), 32);
        return;
    case TO_UINT:
        r[0] = (u32)to_unsigned(a, 32);
        return;
    case TO_UFIX:
        r[0] = (u32)to_unsigned(ldexp(a, (int)bits), 32);
        return;
    case FROM_INT:
        v = (int32_t)r[0];
        break;
    case FROM_FIX:
        v = ldexp((int32_t)r[0], -(int)r[1]);
        break;
    case FROM_UINT:
        v = r[0];
        break;
    case FROM_UFIX:
        v = ldexp(r[0], -(int)r[1]);
        break;
    case COS:
        v = cos(a);
        break;
    case SIN:
    case SINCOS:               /* the sine, then the cosine */
        if (wide && what == SINCOS) {
            u64 cosine = double_bits(cos(a));

            r[2] = (u32)cosine;
            r[3] = cosine >> 32;
        } else if (!wide) {
            r[1] = float_bits(cos(a));
        }
        v = sin(a);
        break;
    case TAN:
        v = tan(a);
        break;
    case EXP:
        v = exp(a);
        break;
    case LN:
        v = a <= 0 ? -INFINITY : log(a);
        break;
    case ATAN2:
        v = atan2(a, b);
        break;
    case FROM_INT64:
    case FROM_FIX64:
        /* To a float in one rounding: the C compiler's conversion, not through a double */
        bits = what == FROM_FIX64 ? r[2] : 0;
        v = ldexp(wide ? (double)whole : (double)(float)whole, -(int)bits);
        break;
    case FROM_UINT64:
    case FROM_UFIX64:
        bits = what == FROM_UFIX64 ? r[2] : 0;
        v = ldexp(wide ? (double)(u64)whole : (double)(float)(u64)whole, -(int)bits);
        break;
    case TO_INT64:
        put64(c, to_signed(a, 64));
        return;
    case TO_FIX64:
        put64(c, to_signed(ldexp(a, (int)bits), 64));
        return;
    case TO_UINT64:
        put64(c, to_unsigned(a, 64));
        return;
    case TO_UFIX64:
        put64(c, to_unsigned(ldexp(a, (int)bits), 64));
        return;
    case CONVERT:              /* to the other format */
        if (wide) {
            r[0] = float_bits(a);
        } else {
            put64(c, double_bits(a));
        }
        return;
    }
    if (wide) {
        put64(c, double_bits(v));
    } else {
        r[0] = float_bits(v);
    }
}

/* --- The rest ------------------------------------------------------------------------------- */

static u32 lookup(u32 table, u32 code)
{
    for (; table + 4 <= ROM_SIZE && read16(table); table += 4) {
        if (read16(table) == code) {
            return read16(table + 2);
        }
    }
    return 0;
}

static u32 reversed(u32 v)
{
    u32 r = 0;

    for (int i = 0; i < 32; i++) {
        r = r << 1 | (v >> i & 1);
    }
    return r;
}

void rom_call(Core *c, int function)
{
    u32 *r = c->r, back = c->r[14];

    if (function >= DOUBLES && function < DOUBLES + TABLE_WORDS) {
        calculate(c, function - DOUBLES, true);
    } else if (function >= FLOATS && function < FLOATS + TABLE_WORDS) {
        calculate(c, function - FLOATS, false);
    } else {
        cycles += 20;
        switch (function) {
        case LOOKUP:
            r[0] = lookup(r[0], r[1]);
            break;
        case POPCOUNT:
            r[0] = __builtin_popcount(r[0]);
            break;
        case REVERSE:
            r[0] = reversed(r[0]);
            break;
        case CLZ:
            r[0] = r[0] ? __builtin_clz(r[0]) : 32;
            break;
        case CTZ:
            r[0] = r[0] ? __builtin_ctz(r[0]) : 32;
            break;
        case MEMSET:
            for (u32 i = 0; i < r[2] && !c->dead; i++) {
                write8(r[0] + i, r[1]);
            }
            cycles += r[2] / 4;
            break;
        case MEMCPY:
            for (u32 i = 0; i < r[2] && !c->dead; i++) {
                write8(r[0] + i, read8(r[1] + i));
            }
            cycles += r[2] / 2;
            break;
        case ERASE:
            if (r[0] < FLASH_SIZE && r[1] <= FLASH_SIZE - r[0]) {
                memset(flash + r[0], 0xFF, r[1]);
                cycles += (u64)(clock_hz() * 0.045) * (r[1] / 4096);   /* 45 ms a sector */
            }
            break;
        case PROGRAM:
            for (u32 i = 0; i < r[2] && r[0] + i < FLASH_SIZE; i++) {
                flash[r[0] + i] &= read8(r[1] + i);
            }
            cycles += (u64)(clock_hz() * 0.0004) * (r[2] / 256);
            break;
        case USB_BOOT:
            core_crash(c, "it asked for the USB boot mode, to receive another program");
            return;
        case WAIT_FOR_VECTOR:
            c->running = false;
            limit = 0;
            return;
        }
    }
    core_jump(c, back | 1);
}
