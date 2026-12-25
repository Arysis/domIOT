/*
 * domIOT's own emulators: reads the bridge's messages, one JSON object per line.
 * License: GPL-3.0-or-later, see domiot.h.
 */

#include <ctype.h>
#include <stdlib.h>
#include <string.h>

#include "domiot.h"

#define DEPTH 16

static Json *value(const char **p, int depth);

static void space(const char **p)
{
    while (**p == ' ' || **p == '\t' || **p == '\r' || **p == '\n') {
        (*p)++;
    }
}

static int hex4(const char *p)
{
    int v = 0;

    for (int i = 0; i < 4; i++) {
        if (!isxdigit((unsigned char)p[i])) {
            return -1;
        }
        v = v * 16 + (isdigit((unsigned char)p[i]) ? p[i] - '0'
                                                   : tolower((unsigned char)p[i]) - 'a' + 10);
    }
    return v;
}

/* A string, its escapes undone; \u beyond ASCII becomes "?" (no message needs one) */
static char *string(const char **p)
{
    char *out = need(malloc(strlen(*p) + 1)), *o = out;

    (*p)++;
    while (**p && **p != '"') {
        char c = *(*p)++;

        if (c == '\\') {
            int v;

            switch (c = *(*p)) {
            case 'n': c = '\n'; break;
            case 't': c = '\t'; break;
            case 'r': c = '\r'; break;
            case 'b': c = '\b'; break;
            case 'f': c = '\f'; break;
            case '"': case '\\': case '/': break;
            case 'u':
                if ((v = hex4(*p + 1)) < 0) {
                    free(out);
                    return NULL;
                }
                c = v > 0 && v < 128 ? v : '?';
                *p += 4;
                break;
            default:
                free(out);
                return NULL;
            }
            (*p)++;
        }
        *o++ = c;
    }
    if (**p != '"') {
        free(out);
        return NULL;
    }
    (*p)++;
    *o = 0;
    return out;
}

/* The members of a list or an object, up to its closing bracket */
static bool members(const char **p, Json *j, char close, int depth)
{
    Json **last = &j->first;

    (*p)++;
    space(p);
    if (**p == close) {
        (*p)++;
        return true;
    }
    for (;;) {
        char *key = NULL;
        Json *v;

        space(p);
        if (close == '}') {
            if (**p != '"' || !(key = string(p))) {
                return false;
            }
            space(p);
            if (**p != ':') {
                free(key);
                return false;
            }
            (*p)++;
        }
        if (!(v = value(p, depth + 1))) {
            free(key);
            return false;
        }
        v->key = key;
        *last = v;
        last = &v->next;
        space(p);
        if (**p == close) {
            (*p)++;
            return true;
        }
        if (**p != ',') {
            return false;
        }
        (*p)++;
    }
}

static Json *value(const char **p, int depth)
{
    Json *j = need(calloc(1, sizeof(*j)));
    bool ok = true;

    space(p);
    if (depth > DEPTH) {
        ok = false;
    } else if (**p == '{' || **p == '[') {
        j->kind = **p == '{' ? J_OBJECT : J_LIST;
        ok = members(p, j, **p == '{' ? '}' : ']', depth);
    } else if (**p == '"') {
        j->kind = J_STRING;
        ok = (j->text = string(p)) != NULL;
    } else if (!strncmp(*p, "true", 4)) {
        j->kind = J_BOOL;
        j->number = 1;
        *p += 4;
    } else if (!strncmp(*p, "false", 5)) {
        j->kind = J_BOOL;
        *p += 5;
    } else if (!strncmp(*p, "null", 4)) {
        *p += 4;
    } else {
        char *end;

        j->kind = J_NUMBER;
        ok = **p == '-' || isdigit((unsigned char)**p);
        if (ok) {
            j->number = strtod(*p, &end);
            *p = end;
        }
    }
    if (!ok) {
        json_free(j);
        return NULL;
    }
    return j;
}

Json *json_parse(const char *text)
{
    Json *j = value(&text, 0);

    space(&text);
    if (j && *text) {
        json_free(j);
        return NULL;
    }
    return j;
}

void json_free(Json *j)
{
    while (j) {
        Json *next = j->next;

        json_free(j->first);
        free(j->key);
        free(j->text);
        free(j);
        j = next;
    }
}

const Json *json_get(const Json *object, const char *key)
{
    if (object && object->kind == J_OBJECT) {
        for (const Json *j = object->first; j; j = j->next) {
            if (!strcmp(j->key, key)) {
                return j;
            }
        }
    }
    return NULL;
}

int64_t json_int(const Json *object, const char *key, int64_t otherwise)
{
    const Json *j = json_get(object, key);

    return j && (j->kind == J_NUMBER || j->kind == J_BOOL) ? (int64_t)j->number : otherwise;
}

const char *json_text(const Json *object, const char *key)
{
    const Json *j = json_get(object, key);

    return j && j->kind == J_STRING ? j->text : NULL;
}
