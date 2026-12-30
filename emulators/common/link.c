/*
 * domIOT's own emulators: the connection to domIOT, and the virtual clock's timers.
 * License: GPL-3.0-or-later, see domiot.h.
 *
 * domIOT listens on 127.0.0.1. The chip starts paused; "run_until" lets it go on to the
 * time gate, where it stops and says so. Nothing here follows real time: a sleeping chip
 * jumps to its next event, a running one goes as fast as it can.
 */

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

#define BRIDGE_VERSION 1
#define MAX_LINE (4 * 1024 * 1024)
#define POLL_STEPS 20000       /* steps of the chip between two looks at the socket */

static Socket sock = INVALID_SOCKET;
static Bytes in, out;
static bool running;
static bool armed;             /* the time gate */
static uint64_t fired;
static Timer gate;
static bool gate_reached;

/* --- The timers ------------------------------------------------------------------------- */

static Timer *timers[128];
static int timer_count;

static void timers_plan(void)
{
    int64_t first = -1;

    for (int i = 0; i < timer_count; i++) {
        if (timers[i]->armed && (first < 0 || timers[i]->at < first)) {
            first = timers[i]->at > 0 ? timers[i]->at : 0;
        }
    }
    chip_alarm(first);
}

void timers_run(void)
{
    int64_t now = now_ns();

    for (int i = 0; i < timer_count; i++) {
        Timer *t = timers[i];

        if (t->armed && t->at <= now) {
            t->armed = false;
            t->fire(t->arg);
        }
    }
    timers_plan();
}

void timer_set(Timer *t, int64_t at_ns)
{
    if (!t->known) {
        if (timer_count == LEN(timers)) {
            fprintf(stderr, "%s: too many timers\n", chip_program);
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
    chip_reached();
}

/* --- What domIOT is told ------------------------------------------------------------- */

static void net_fail(const char *what)
{
    fprintf(stderr, "%s: %s\n", chip_program, what);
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

/* --- Messages from domIOT ------------------------------------------------------------ */

static const char *setup(const Json *j)
{
    const char *error = signals_setup(j);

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

/* The reading is on 12 bits, whatever the chip has */
static const char *analog_in(const Json *j)
{
    int64_t raw = json_int(j, "raw", -1);

    if (raw < 0 || raw > 4095) {
        return "an ADC reading is 0 to 4095";
    }
    return adc_in(json_int(j, "channel", -1), raw * adc_full() / 4095);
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
        { "adc_in", analog_in }, { "rmt_in", signals_rmt_in }, { "i2c_dev", i2c_dev },
        { "wire_dev", wire_dev }, { "logic_dev", logic_dev }, { "spi_dev", spi_dev },
        { "uart_dev", uart_dev }, { "uart_in", uart_in }, { "query", query },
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

/* --- The run ------------------------------------------------------------------------------ */

static void stop(void)
{
    running = armed = gate_reached = false;
    fired++;
    spi_flush();
    uart_flush();
    /* These chips have no deep sleep that domIOT skips: "awake" for the orchestrator */
    say("{\"msg\":\"stop\",\"t\":%lld,\"gate\":%llu,\"sleep\":\"awake\",\"wake_at\":-1,"
        "\"gpio_high\":0,\"gpio_low\":0}", (long long)now_ns(), (unsigned long long)fired);
}

void link_run(int port, const char *machine)
{
    connect_to(port);
    say("{\"msg\":\"hello\",\"bridge\":\"domiot\",\"version\":%d,\"machine\":\"%s\","
        "\"features\":[\"run_until\",\"sleep\",\"pins\",\"serial\",\"power\",\"adc\",\"i2c\","
        "\"pwm\",\"rmt\",\"wire\",\"spi\",\"uart\",\"uart_dev\",\"spi_dev\",\"rmt_in\","
        "\"all_chips\",\"logic\",\"sd\"]}", BRIDGE_VERSION, machine);
    for (int n = 0;;) {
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
        n += chip_step();
        if (n >= POLL_STEPS) {
            n = 0;
            flush();
            listen_to(false);
        }
    }
}

