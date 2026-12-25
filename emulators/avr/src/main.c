/*
 * domiot-avr: the program, its connection to domIOT and the chip's clock.
 * License: GPL-3.0-or-later, see domiot.h.
 *
 *   domiot-avr --port PORT [--mcu atmega328p|atmega2560] [--freq 16000000] firmware.hex
 *
 * domIOT listens on 127.0.0.1:PORT. The chip starts paused; "run_until" lets it go on
 * to the time gate, where it stops and says so. Nothing here follows real time: a
 * sleeping chip jumps to its next event, a running one goes as fast as it can.
 */

#include <errno.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#ifdef _WIN32
#include <winsock2.h>
#include <ws2tcpip.h>
typedef SOCKET Socket;
#define close_socket closesocket
#else
#include <arpa/inet.h>
#include <netinet/in.h>
#include <netinet/tcp.h>
#include <sys/select.h>
#include <sys/socket.h>
#include <unistd.h>
typedef int Socket;
#define INVALID_SOCKET (-1)
#define close_socket close
#endif

#include "domiot.h"
#include "sim_cycle_timers.h"
#include "sim_regbit.h"

#define BRIDGE_VERSION 1
#define MAX_LINE (4 * 1024 * 1024)
#define POLL_STEPS 20000       /* steps of the chip between two looks at the socket */
#define SMCR 0x53
#define TIMSK0 0x6E            /* then TIMSK1 and on */

avr_t *avr;

static Socket sock = INVALID_SOCKET;
static Bytes in, out;
static uint64_t base;          /* cycles before the chip's last reset */
static uint32_t frequency = 16000000;
static bool running;
static bool armed;             /* the time gate */
static uint64_t fired;
static Timer gate;
static bool gate_reached;

/* --- The clock and its timers -------------------------------------------------------- */

static Timer *timers[64];
static int timer_count;
static uint64_t next_cycle;    /* of the only simavr timer these need; 0: none */

static uint64_t cycles(void)
{
    return base + avr->cycle;
}

int64_t now_ns(void)
{
    uint64_t c = cycles();

    return c / frequency * 1000000000LL + c % frequency * 1000000000LL / frequency;
}

static uint64_t to_cycles(int64_t ns)
{
    uint64_t t = ns < 0 ? 0 : ns;

    /* The first cycle that is not before t */
    return t / 1000000000u * frequency
           + (t % 1000000000u * frequency + 999999999u) / 1000000000u;
}

static avr_cycle_count_t timers_fire(avr_t *a, avr_cycle_count_t when, void *param);

/* One simavr timer, at the earliest of ours */
static void timers_plan(void)
{
    uint64_t first = 0;

    for (int i = 0; i < timer_count; i++) {
        if (timers[i]->armed) {
            uint64_t at = to_cycles(timers[i]->at);

            first = !first || at < first ? at : first;
        }
    }
    if (first && first <= cycles()) {
        first = cycles() + 1;
    }
    if (first != next_cycle) {
        next_cycle = first;
        if (first) {
            avr_cycle_timer_register(avr, first - cycles(), timers_fire, NULL);
        } else {
            avr_cycle_timer_cancel(avr, timers_fire, NULL);
        }
    }
}

static avr_cycle_count_t timers_fire(avr_t *a, avr_cycle_count_t when, void *param)
{
    int64_t now = now_ns();

    next_cycle = 0;
    for (int i = 0; i < timer_count; i++) {
        Timer *t = timers[i];

        if (t->armed && t->at <= now) {
            t->armed = false;
            t->fire(t->arg);
        }
    }
    timers_plan();
    return 0;
}

void timer_set(Timer *t, int64_t at_ns)
{
    if (!t->known) {
        if (timer_count == LEN(timers)) {
            fprintf(stderr, "domiot-avr: too many timers\n");
            exit(1);
        }
        t->known = true;
        timers[timer_count++] = t;
    }
    t->at = at_ns;
    t->armed = true;
    timers_plan();
}

void timer_stop(Timer *t)
{
    if (t->armed) {
        t->armed = false;
        timers_plan();
    }
}

static void gate_fire(void *arg)
{
    gate_reached = true;
}

/* --- What domIOT is told ------------------------------------------------------------- */

static void net_fail(const char *what)
{
    fprintf(stderr, "domiot-avr: %s\n", what);
    exit(1);
}

static void flush(void)
{
    size_t sent = 0;

    while (sent < out.len) {
        int n = send(sock, (const char *)out.data + sent, out.len - sent, 0);

        if (n <= 0) {
            exit(0);  /* domIOT is gone: nobody drives this chip any more */
        }
        sent += n;
    }
    out.len = 0;
}

static void vsay(const char *format, va_list args)
{
    char text[512];
    int n = vsnprintf(text, sizeof(text), format, args);

    bytes_add(&out, text, n < (int)sizeof(text) ? n : (int)sizeof(text) - 1);
}

void say_part(const char *format, ...)
{
    va_list args;

    va_start(args, format);
    vsay(format, args);
    va_end(args);
}

void say_end(void)
{
    bytes_add(&out, "\n", 1);
    if (out.len > 64 * 1024) {
        flush();
    }
}

void say(const char *format, ...)
{
    va_list args;

    va_start(args, format);
    vsay(format, args);
    va_end(args);
    say_end();
}

void say_hex(const uint8_t *data, size_t len)
{
    static const char digits[] = "0123456789abcdef";

    for (size_t i = 0; i < len; i++) {
        char two[2] = { digits[data[i] >> 4], digits[data[i] & 15] };

        bytes_add(&out, two, 2);
    }
}

/* The length of the UTF-8 character at s (n bytes left), 0 when it is not one */
static int utf8(const uint8_t *s, size_t n)
{
    int len = s[0] < 0x80 ? 1 : s[0] >= 0xC2 && s[0] < 0xE0 ? 2 : (s[0] & 0xF0) == 0xE0 ? 3
              : s[0] >= 0xF0 && s[0] < 0xF5 ? 4 : 0;

    if (!len || (size_t)len > n) {
        return 0;
    }
    for (int i = 1; i < len; i++) {
        if ((s[i] & 0xC0) != 0x80) {
            return 0;
        }
    }
    if ((s[0] == 0xE0 && s[1] < 0xA0) || (s[0] == 0xED && s[1] > 0x9F)
        || (s[0] == 0xF0 && s[1] < 0x90) || (s[0] == 0xF4 && s[1] > 0x8F)) {
        return 0;
    }
    return len;
}

void say_string(const char *text, size_t len)
{
    const uint8_t *s = (const uint8_t *)text;

    bytes_add(&out, "\"", 1);
    for (size_t i = 0; i < len;) {
        int n = utf8(s + i, len - i);

        if (s[i] == '"' || s[i] == '\\') {
            say_part("\\%c", s[i]);
        } else if (s[i] < 0x20 || s[i] == 0x7F) {
            say_part("\\u%04x", s[i]);
        } else if (!n) {
            say_part("\\ufffd");  /* a program at the wrong speed, a raw byte */
        } else {
            bytes_add(&out, s + i, n);
        }
        i += n ? n : 1;
    }
    bytes_add(&out, "\"", 1);
}

/* --- Sleep --------------------------------------------------------------------------- */

static bool asleep;            /* in a mode that stops the timers */
static uint8_t timsk[6];

/*
 * simavr calls this at each step of a sleeping chip. In the idle mode the timers go on
 * and wake the chip every millisecond; in the deeper ones they stop: their interrupts
 * are held until something else wakes it (the watchdog, a pin).
 */
static void on_sleep(avr_t *a, avr_cycle_count_t how_long)
{
    int mode = avr->data[SMCR] >> 1 & 7;

    if (asleep || mode < 2) {
        return;
    }
    asleep = true;
    memcpy(timsk, avr->data + TIMSK0, board->timer_count);
    memset(avr->data + TIMSK0, 0, board->timer_count);
    say("{\"msg\":\"power\",\"t\":%lld,\"cpu\":\"sleep\",\"radio\":\"off\"}", (long long)now_ns());
}

static void on_wake(bool reset)
{
    asleep = false;
    if (!reset) {
        memcpy(avr->data + TIMSK0, timsk, board->timer_count);
    }
    say("{\"msg\":\"power\",\"t\":%lld,\"cpu\":\"run\",\"radio\":\"off\"}", (long long)now_ns());
}

/* --- Messages from domIOT ------------------------------------------------------------ */

static const char *setup(const Json *j)
{
    const char *error = pins_setup(j);

    error = error ? error : uart_setup(j);
    return error ? error : spi_setup(j);
}

static const char *run_until(const Json *j)
{
    const Json *t = json_get(j, "t");

    if (t && t->kind == J_NUMBER) {
        armed = true;
        gate_reached = false;
        gate.fire = gate_fire;
        timer_set(&gate, (int64_t)t->number);
    }
    running = true;
    return NULL;
}

static const char *pin_in(const Json *j)
{
    int64_t gpio = json_int(j, "gpio", -1);

    if (!pin_exists(gpio)) {
        return "pin_in: this board has no such digital pin";
    }
    pin_drive(gpio, json_int(j, "level", 0) != 0);
    return NULL;
}

static const char *query(const Json *j)
{
    const char *what = json_text(j, "what");
    long long id = json_int(j, "id", 0), value = -1;

    if (!what) {
        return "query what?";
    }
    if (!strcmp(what, "clock")) {
        value = now_ns();
    } else if (!strcmp(what, "fired")) {
        value = fired;
    } else if (strcmp(what, "net_time")) {  /* this board has no network: -1 */
        return "no such query";
    }
    say("{\"msg\":\"reply\",\"id\":%lld,\"value\":%lld}", id, value);
    return NULL;
}

static void handle(const char *line)
{
    static const struct {
        const char *kind;
        const char *(*handle)(const Json *);
    } kinds[] = {
        { "setup", setup }, { "run_until", run_until }, { "pin_in", pin_in },
        { "adc_in", pins_adc_in }, { "rmt_in", pins_rmt_in }, { "i2c_dev", i2c_dev },
        { "wire_dev", wire_dev }, { "spi_dev", spi_dev }, { "uart_dev", uart_dev },
        { "uart_in", uart_in }, { "query", query },
    };
    Json *j = json_parse(line);
    const char *kind = json_text(j, "msg"), *error = "unknown message";

    if (!j || !kind) {
        error = "not a message";
    } else if (!strcmp(kind, "quit")) {
        exit(0);
    } else if (!strcmp(kind, "hello")) {
        error = json_int(j, "version", -1) == BRIDGE_VERSION
                    ? NULL : "this emulator speaks another version of the bridge";
    } else {
        for (int i = 0; i < LEN(kinds); i++) {
            if (!strcmp(kind, kinds[i].kind)) {
                error = kinds[i].handle(j);
                break;
            }
        }
    }
    if (error) {
        const Json *id = json_get(j, "id");

        if (id && id->kind == J_NUMBER) {
            say_part("{\"msg\":\"reply\",\"id\":%lld,\"error\":", (long long)id->number);
        } else {
            say_part("{\"msg\":\"error\",\"text\":");
        }
        say_string(error, strlen(error));
        say_part("}");
        say_end();
    }
    json_free(j);
}

/* domIOT's messages; wait: until there is at least one */
static void listen_to(bool wait)
{
    for (;;) {
        uint8_t *end;
        char block[16384];
        int n;

        while (in.len && (end = memchr(in.data, '\n', in.len))) {
            size_t len = end - in.data + 1;

            *end = 0;
            handle((char *)in.data);
            memmove(in.data, in.data + len, in.len - len);
            in.len -= len;
            wait = false;
        }
        if (!wait) {
            struct timeval none = { 0, 0 };
            fd_set set;

            FD_ZERO(&set);
            FD_SET(sock, &set);
            if (select((int)sock + 1, &set, NULL, NULL, &none) <= 0) {
                return;
            }
        }
        n = recv(sock, block, sizeof(block), 0);
        if (n <= 0) {
            exit(0);
        }
        bytes_add(&in, block, n);
        if (in.len > MAX_LINE) {
            net_fail("a message that never ends");
        }
    }
}

/* --- The chip ------------------------------------------------------------------------ */

static void stop(void)
{
    running = armed = gate_reached = false;
    fired++;
    spi_flush();
    uart_flush();
    /* An Arduino has no deep sleep that domIOT skips: "awake" for the orchestrator */
    say("{\"msg\":\"stop\",\"t\":%lld,\"gate\":%llu,\"sleep\":\"awake\",\"wake_at\":-1,"
        "\"gpio_high\":0,\"gpio_low\":0}", (long long)now_ns(), (unsigned long long)fired);
}

/* The chip restarted (its watchdog): simavr cleared its registers, clock and timers */
static void restarted(uint64_t before)
{
    base += before;
    next_cycle = 0;
    avr->run_cycle_limit = 1000;
    if (asleep) {
        on_wake(true);
    }
    pins_reset();
    timers_plan();
}

static void step(void)
{
    uint64_t before = avr->cycle;

    if (avr->state == cpu_Done || avr->state == cpu_Crashed) {
        /* Nothing runs any more, but the clock and the watchdog do */
        uint64_t next = next_cycle > cycles() ? next_cycle - cycles() : 1;

        avr->cycle += next < frequency / 1000 ? next : frequency / 1000;
        avr_cycle_timer_process(avr);
    } else {
        avr->run(avr);
        if (avr->state == cpu_Crashed) {
            char text[200];

            snprintf(text, sizeof(text), "[emulator] The program crashed: it ran into an "
                     "instruction that does not exist. The usual cause is a full memory "
                     "(%s on this board).", board->memory);

            uart_flush();
            say_part("{\"msg\":\"serial\",\"t\":%lld,\"uart\":0,\"line\":", (long long)now_ns());
            say_string(text, strlen(text));
            say_part(",\"eol\":true}");
            say_end();
        }
    }
    if (avr->cycle < before) {
        restarted(before);
    } else if (asleep && avr->state == cpu_Running) {
        on_wake(false);
    }
}

static void run(void)
{
    for (int n = 0;; n++) {
        if (!running) {
            flush();
            listen_to(true);
            n = 0;
            continue;
        }
        if (armed && gate_reached) {
            stop();
            continue;
        }
        step();
        if (n >= POLL_STEPS) {
            n = 0;
            flush();
            listen_to(false);
        }
    }
}

static void quiet_log(avr_t *a, const int level, const char *format, va_list args)
{
    if (level == LOG_ERROR) {
        vfprintf(stderr, format, args);
        fflush(stderr);
    }
}

/* --- The firmware: Intel HEX ---------------------------------------------------------- */

static void load(const char *path)
{
    FILE *f = fopen(path, "r");
    char line[600];
    uint32_t segment = 0;
    size_t total = 0;
    Bytes b = { 0 };

    if (!f) {
        fprintf(stderr, "domiot-avr: cannot read %s: %s\n", path, strerror(errno));
        exit(1);
    }
    while (fgets(line, sizeof(line), f)) {
        uint8_t sum = 0;
        uint32_t at;

        line[strcspn(line, "\r\n")] = 0;
        if (!line[0]) {
            continue;
        }
        if (line[0] != ':' || !bytes_unhex(&b, line + 1) || b.len < 5
            || b.len != (size_t)b.data[0] + 5) {
            fprintf(stderr, "domiot-avr: %s is not an Intel HEX file\n", path);
            exit(1);
        }
        for (size_t i = 0; i < b.len; i++) {
            sum += b.data[i];
        }
        if (sum) {
            fprintf(stderr, "domiot-avr: %s is damaged (a checksum is wrong)\n", path);
            exit(1);
        }
        if (b.data[3] == 1) {
            break;
        } else if (b.data[3] == 2 && b.data[0] == 2) {
            segment = (b.data[4] << 8 | b.data[5]) << 4;
        } else if (b.data[3] == 4 && b.data[0] == 2) {
            segment = (uint32_t)(b.data[4] << 8 | b.data[5]) << 16;
        } else if (b.data[3] == 0) {
            at = segment + (b.data[1] << 8 | b.data[2]);
            if (at + b.data[0] > avr->flashend + 1u) {
                fprintf(stderr, "domiot-avr: the program does not fit in the chip's %u bytes\n",
                        (unsigned)avr->flashend + 1);
                exit(1);
            }
            memcpy(avr->flash + at, b.data + 4, b.data[0]);
            total += b.data[0];
        }
    }
    fclose(f);
    free(b.data);
    if (!total) {
        fprintf(stderr, "domiot-avr: %s holds no program\n", path);
        exit(1);
    }
}

static void connect_to(int port)
{
    struct sockaddr_in to = { 0 };
    int on = 1;

#ifdef _WIN32
    WSADATA data;

    if (WSAStartup(MAKEWORD(2, 2), &data)) {
        net_fail("no network");
    }
#endif
    sock = socket(AF_INET, SOCK_STREAM, 0);
    to.sin_family = AF_INET;
    to.sin_port = htons(port);
    to.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
    if (sock == INVALID_SOCKET || connect(sock, (struct sockaddr *)&to, sizeof(to))) {
        net_fail("cannot reach domIOT on its port");
    }
    setsockopt(sock, IPPROTO_TCP, TCP_NODELAY, (const char *)&on, sizeof(on));
}

int main(int argc, char **argv)
{
    const char *mcu = "atmega328p", *firmware = NULL;
    int port = 0;

    for (int i = 1; i < argc; i++) {
        if (!strcmp(argv[i], "--version")) {
            printf("domiot-avr %s (simavr %s)\n", DOMIOT_AVR_VERSION, SIMAVR_COMMIT);
            return 0;
        } else if (!strcmp(argv[i], "--port") && i + 1 < argc) {
            port = atoi(argv[++i]);
        } else if (!strcmp(argv[i], "--mcu") && i + 1 < argc) {
            mcu = argv[++i];
        } else if (!strcmp(argv[i], "--freq") && i + 1 < argc) {
            frequency = strtoul(argv[++i], NULL, 10);
        } else if (argv[i][0] != '-' && !firmware) {
            firmware = argv[i];
        } else {
            fprintf(stderr, "domiot-avr: unknown argument %s\n", argv[i]);
            return 2;
        }
    }
    if (!firmware || port <= 0 || port > 65535 || frequency < 1000000 || frequency > 20000000) {
        fprintf(stderr, "usage: domiot-avr --port PORT [--mcu atmega328p|atmega2560] [--freq HZ] "
                        "firmware.hex\n");
        return 2;
    }
    avr_global_logger_set(quiet_log);
    avr = board_choose(mcu) ? avr_make_mcu_by_name(mcu) : NULL;
    if (!avr) {
        fprintf(stderr, "domiot-avr: no chip %s\n", mcu);
        return 2;
    }
    avr->frequency = frequency;
    avr_init(avr);
    avr->log = LOG_ERROR;
    avr->sleep = on_sleep;
    avr->run_cycle_limit = 1000;
    avr->vcc = avr->avcc = avr->aref = 5000;
    load(firmware);
    pins_init();
    uart_init();
    spi_init();
    i2c_init();
    connect_to(port);
    say("{\"msg\":\"hello\",\"bridge\":\"domiot\",\"version\":%d,\"machine\":\"%s\","
        "\"features\":[\"run_until\",\"sleep\",\"pins\",\"serial\",\"power\",\"adc\",\"i2c\","
        "\"pwm\",\"rmt\",\"wire\",\"spi\",\"uart\",\"uart_dev\",\"spi_dev\",\"rmt_in\","
        "\"all_chips\"]}", BRIDGE_VERSION, mcu);
    run();
}
