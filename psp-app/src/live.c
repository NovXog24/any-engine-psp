/* The live link (live.h). Records both ways: kind (1 byte), flags (1), number (2), length (4, little endian), data.
 *
 * The thread belongs to nobody but the connection: it sends what waits in OUT, reads what is there, hands picture
 * pieces to stream.c and sound blocks to sound.c. A view has a number (gen); whatever still comes from an earlier one
 * is dropped. */
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "ui.h"
#include "live.h"
#include "link.h"
#include "relay.h"
#include "stream.h"
#include "sound.h"
#include "jobs.h"

enum { R_PICTURE = 1, R_SOUND, R_STATE, R_SAY, R_STILL_THERE, R_BYE, R_PATCH,
       R_GOT = 16, R_POINT, R_SCROLL, R_KEY, R_TEXT, R_DO };
#define F_MORE 0x80
#define SILENT_MS 9000                  /* the Toughbook says something every 2 seconds */
#define SPEAK_MS 4000                   /* and wants to hear something every 20 */

static struct { char query[1500], host[40]; int port; LinkId who; } want;   /* under plat_lock() */
static int gen, wanted;                                                       /* the same */
static volatile int cancel, quit, started;
static int st, status, news;
static char why[200], state_txt[2600], say_txt[200];
static int say_flag;

static unsigned char OUT[6144];         /* records that wait for the thread */
static int out_n, move_at = -1, sending;
static volatile unsigned got_ring[16], got_w, got_r;
static int hold;                        /* UI thread: mouse buttons as the Toughbook knows them */

/* ------------------------------------------------------------------ the thread */
static void result(int g, int s, int code, const char *text) {
    plat_lock();
    if (g == gen) { st = s; status = code; str_copy(why, sizeof why, text); }
    plat_unlock();
}

static int put_head(unsigned char *o, int kind, int flags, unsigned number, int len) {
    o[0] = kind; o[1] = flags; o[2] = number; o[3] = number >> 8;
    o[4] = len; o[5] = len >> 8; o[6] = len >> 16; o[7] = 0;
    return 8;
}

/* everything that waits, in one piece */
static int take_out(unsigned char *o, int cap) {
    int n = 0;
    while (got_r != AT_GET(got_w) && n + 8 <= cap) {
        unsigned g = got_ring[got_r % 16];
        n += put_head(o + n, R_GOT, g & LV_WHOLE ? 1 : 0, g & 0xFFFF, 0);
        AT_SET(got_r, got_r + 1);
    }
    plat_lock();
    if (out_n && n + out_n <= cap) { memcpy(o + n, OUT, out_n); n += out_n; out_n = 0; move_at = -1; }
    plat_unlock();
    return n;
}

/* one whole record that is not a picture */
static void record(int g, int kind, int flags, const char *p, int n) {
    if (kind == R_SOUND) { snd_feed((const unsigned char *)p, n); return; }
    if (kind != R_STATE && kind != R_SAY && kind != R_BYE) return;
    plat_lock();
    if (g == gen) {
        char *d = kind == R_STATE ? state_txt : kind == R_SAY ? say_txt : why;
        int cap = kind == R_STATE ? sizeof state_txt : kind == R_SAY ? sizeof say_txt : sizeof why;
        if (n > cap - 1) n = cap - 1;
        memcpy(d, p, n);
        d[n] = 0;
        if (kind == R_STATE) news++;
        else if (kind == R_SAY) say_flag = flags & 1 ? 2 : 1;
        else st = LV_ENDED;
    }
    plat_unlock();
}

static void view(int g, const char *query, const char *host, int port, const LinkId *who) {
    static unsigned char in[12288], out[8192];
    Link l = LINK_CLOSED;
    const char *err = "";
    int have = 0, r, body = -1;
    if (link_open(&l, host, port, who, &cancel, &err)) { result(g, strcmp(err, "key refused") ? LV_LOST : LV_REFUSED, 0, err); return; }
    int n = snprintf((char *)out, sizeof out, "GET /live?%s HTTP/1.0\r\nHost: %s\r\nX-AE-App: " APP_NAME "\r\n\r\n", query, host);
    if (n >= (int)sizeof out || link_send(&l, out, n, &cancel, 8000)) { result(g, LV_LOST, 0, "connection lost"); link_close(&l); return; }

    /* its answer: a head, then the records, or an "ERR ..." line when it is a no. Chrome may need a while to start */
    while (body < 0) {
        r = have < 4000 ? link_recv(&l, in + have, 4000 - have, &cancel, 90000) : 0;
        if (r <= 0) { result(g, LV_LOST, 0, r == LK_TIMEOUT ? "no answer" : "connection lost"); link_close(&l); return; }
        have += r;
        in[have] = 0;
        char *e = strstr((char *)in, "\r\n\r\n");
        if (e) body = (int)(e + 4 - (char *)in);
    }
    char *sp = strchr((char *)in, ' ');
    int code = sp ? atoi(sp + 1) : 0;
    if (code != 200) {
        while (have < 4000 && (r = link_recv(&l, in + have, 4000 - have, &cancel, 3000)) > 0) have += r;
        in[have] = 0;
        char *t = (char *)in + body, *e;
        if (!strncmp(t, "ERR ", 4)) t += 4;
        if ((e = strpbrk(t, "\r\n"))) *e = 0;
        result(g, LV_REFUSED, code, t);
        link_close(&l);
        return;
    }
    memmove(in, in + body, have -= body);
    result(g, LV_ON, 200, "");
    pic_view(g);
    snd_open();

    uint32_t heard = plat_ms(), spoke = heard;
    int left = 0, more = 0, part = 0;             /* of the picture piece that is being read; `part`: the picture goes on */
    const char *end = "connection lost";
    for (;;) {
        int at = 0, bye = 0;
        while (!bye) {                            /* what is there */
            if (left > 0) {
                int k = have - at < left ? have - at : left;
                if (k <= 0) break;
                pic_data(in + at, k);
                at += k;
                if ((left -= k) > 0) break;
                if (!more) pic_end();
                continue;
            }
            if (have - at < 8) break;
            const unsigned char *h = in + at;
            unsigned len = h[4] | h[5] << 8 | h[6] << 16 | (unsigned)h[7] << 24;
            if (h[0] == R_PICTURE || h[0] == R_PATCH) {
                if (len == 0 || len > 65536) { bye = 1; break; }
                if (!part) pic_begin(h[2] | h[3] << 8, h[0] == R_PATCH ? PIC_PATCH : h[1] & 0x7F ? PIC_FINE : PIC_WHOLE);
                part = more = (h[1] & F_MORE) != 0;
                left = (int)len;
                at += 8;
                continue;
            }
            if (len > sizeof in - 8) { bye = 1; break; }
            if (have - at < 8 + (int)len) break;
            record(g, h[0], h[1], (const char *)h + 8, (int)len);
            if (h[0] == R_BYE) { bye = 1; end = NULL; }
            at += 8 + len;
        }
        if (bye) break;
        if (at) memmove(in, in + at, have -= at);
        if (AT_GET(cancel)) break;
        n = take_out(out, sizeof out);
        if (!n && plat_ms() - spoke > SPEAK_MS) n = put_head(out, R_STILL_THERE, 0, 0, 0);
        if (n) {
            if (link_send(&l, out, n, &cancel, 8000)) break;
            spoke = plat_ms();
        }
        r = link_recv(&l, in + have, (int)sizeof in - have, &cancel, 3);      /* a button goes out within 3 ms */
        if (r == LK_TIMEOUT) {
            if (plat_ms() - heard < SILENT_MS) continue;
            end = "the Toughbook went silent";
            break;
        }
        if (r <= 0) break;
        have += r;
        heard = plat_ms();
    }
    snd_close();
    pic_view(0);
    link_close(&l);
    if (end) result(g, LV_LOST, 0, end);
}

static int live_main(void *a) {
    static char query[sizeof want.query], host[40];
    LinkId who;
    int done = 0, port = 0, g;
    (void)a;
    while (!AT_GET(quit)) {
        plat_lock();
        g = wanted ? gen : 0;
        if (g && g != done) {
            memcpy(query, want.query, sizeof query);
            memcpy(host, want.host, sizeof host);
            port = want.port;
            who = want.who;
            AT_SET(cancel, 0);
            out_n = 0; move_at = -1; got_r = got_w;
        }
        plat_unlock();
        if (!g || g == done) { plat_sleep_ms(8); continue; }
        AT_SET(sending, 1);
        view(g, query, host, port, &who);
        AT_SET(sending, 0);
        done = g;
    }
    AT_SET(started, 0);
    return 0;
}

/* ------------------------------------------------------------------ UI thread */
void lv_open(const char *query) {
    plat_lock();
    str_copy(want.query, sizeof want.query, query);
    str_copy(want.host, sizeof want.host, netm_relay_ip());
    want.port = CFG.relay_port;
    netm_identity(&want.who);
    if (++gen <= 0) gen = 1;
    wanted = 1;
    st = LV_JOINING; status = 0;
    why[0] = state_txt[0] = 0;
    say_flag = 0; news = 0; hold = 0;
    AT_SET(cancel, 1);                            /* the view before it ends; the thread clears this for the new one */
    plat_unlock();
    if (!started) { started = 1; if (plat_thread("ae_live", live_main, NULL, 48, PRIO_NET)) { started = 0; wanted = 0; st = LV_LOST; str_copy(why, sizeof why, "out of memory"); } }
}

void lv_close(void) {
    plat_lock();
    if (++gen <= 0) gen = 1;
    wanted = 0;
    st = LV_OFF;
    say_flag = 0;
    AT_SET(cancel, 1);
    plat_unlock();
}

void lv_stop_all(void) {
    lv_close();
    AT_SET(quit, 1);
    for (int i = 0; i < 40 && AT_GET(started); i++) plat_sleep_ms(25);
}

int lv_state(void) { return st; }
int lv_status(void) { return status; }
const char *lv_why(void) { static char t[sizeof why]; plat_lock(); memcpy(t, why, sizeof t); plat_unlock(); return t; }
int lv_news(void) { return news; }

const char *lv_get(const char *key) {
    static char v[4][440];
    static int turn;
    char *o = v[turn = (turn + 1) & 3];
    size_t k = strlen(key);
    o[0] = 0;
    plat_lock();
    for (const char *p = state_txt; *p;) {
        const char *e = strchr(p, '\n');
        size_t len = e ? (size_t)(e - p) : strlen(p);
        if (len > k && p[k] == '=' && !memcmp(p, key, k)) {
            len -= k + 1;
            if (len > sizeof v[0] - 1) len = sizeof v[0] - 1;
            memcpy(o, p + k + 1, len);
            o[len] = 0;
            break;
        }
        p += len + (e != NULL);
    }
    plat_unlock();
    return o;
}
int lv_num(const char *key) { return atoi(lv_get(key)); }

int lv_said(char *out, int n) {
    if (!say_flag) return 0;
    plat_lock();
    int f = say_flag;
    say_flag = 0;
    str_copy(out, n, say_txt);
    plat_unlock();
    return f;
}

static int put(int kind, int flags, const void *body, int len, int move) {
    int ok = 0;
    plat_lock();
    if (st == LV_ON) {
        int at = move && move_at >= 0 ? move_at : out_n;      /* a move that still waits: only the newest place counts */
        if (at + 8 + len <= (int)sizeof OUT) {
            put_head(OUT + at, kind, flags, 0, len);
            memcpy(OUT + at + 8, body, len);
            out_n = at + 8 + len;
            move_at = move ? at : -1;
            ok = 1;
        }
    }
    plat_unlock();
    return ok;
}

void lv_point(float x, float y, int buttons) {
    short v[2] = {(short)(x * 16), (short)(y * 16)};
    unsigned char b[5] = {v[0], v[0] >> 8, v[1], v[1] >> 8, buttons};
    int move = buttons == hold;
    hold = buttons;
    put(R_POINT, 0, b, 5, move);
}
void lv_scroll(int dx, int dy) {
    unsigned char b[4] = {dx, dx >> 8, dy, dy >> 8};
    put(R_SCROLL, 0, b, 4, 0);
}
void lv_key(const char *name, int how) { put(R_KEY, how, name, (int)strlen(name), 0); }
int lv_text(const char *t) { return put(R_TEXT, 0, t, (int)strlen(t), 0); }
int lv_do(const char *fmt, ...) {
    char b[1200];
    va_list a;
    va_start(a, fmt);
    int n = vsnprintf(b, sizeof b, fmt, a);
    va_end(a);
    return n > 0 && n < (int)sizeof b && put(R_DO, 0, b, n, 0);
}
int lv_waiting(void) { return out_n > 0; }

void lv_got(unsigned number) {                    /* the decoder's thread, or this one when a picture is dropped */
    plat_lock();
    unsigned w = got_w;
    if (w - AT_GET(got_r) < 16) { got_ring[w % 16] = number; AT_SET(got_w, w + 1); }
    plat_unlock();
}
