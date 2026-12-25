/* domIOT's own emulators: byte buffers. License: GPL-3.0-or-later, see domiot.h. */

#include <ctype.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "domiot.h"

void *need(void *p)
{
    if (!p) {
        fprintf(stderr, "domIOT's own emulators: out of memory\n");
        exit(1);
    }
    return p;
}

void bytes_add(Bytes *b, const void *data, size_t len)
{
    if (b->len + len > b->room) {
        b->room = (b->len + len) * 2;
        b->data = need(realloc(b->data, b->room));
    }
    if (len) {
        memcpy(b->data + b->len, data, len);
        b->len += len;
    }
}

static int digit(char c)
{
    return isdigit((unsigned char)c) ? c - '0' : tolower((unsigned char)c) - 'a' + 10;
}

bool bytes_unhex(Bytes *b, const char *hex)
{
    size_t n = strlen(hex);

    b->len = 0;
    if (n % 2) {
        return false;
    }
    for (size_t i = 0; i < n; i += 2) {
        uint8_t byte;

        if (!isxdigit((unsigned char)hex[i]) || !isxdigit((unsigned char)hex[i + 1])) {
            return false;
        }
        byte = digit(hex[i]) << 4 | digit(hex[i + 1]);
        bytes_add(b, &byte, 1);
    }
    return true;
}
