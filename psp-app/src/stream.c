/* Live pictures (stream.h). Two receive buffers and three textures: one on screen, one that is ready, one being
 * written. The Toughbook has at most two pictures on their way, so nothing ever waits for long.
 *
 * The chip has to prove itself, because no emulator can. It does that on a thread of its own with copies of pictures
 * that the software has already decoded, so the view goes on whatever happens there. A marker file stands on the card
 * while the chip works on its first one: is it still there at the next start, the PSP hung, and this version of the
 * app never tries again. Comparing both pictures also tells how long the chip's rows are.
 *
 * Once it is settled who decodes, the Toughbook sends only what changed: a patch names the blocks (16 x 16) that are
 * new and brings them in a small picture, and names those that are pieces of the picture before, a little further up
 * or down. All others stay. A patch belongs onto one certain picture; if that is not here, a whole one is asked for. */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "ui.h"
#include "stream.h"
#include "live.h"
#include "img.h"
#include "jobs.h"

#define W 480
#define H 272
#define RXCAP (160 * 1024)
#define TEXS 512
#define TRYCAP (64 * 1024)
#define HUNG_MS 6000
#define SIDE 16                                 /* a block */
#define COLS (W / SIDE)
#define BLOCKS (COLS * (H / SIDE))
#define HEAD 192                                /* of a patch: 64 bytes new blocks, 64 moved ones, from where, onto which picture */

static unsigned char *rx[2];
static struct { int len, kind, gen, told; unsigned number; } R[2];
static int waiting = -1, working = -1;          /* under plat_lock(): buffer that is complete / that is being decoded */
static volatile int view, filling = -1, started;
static uint32_t *tex[3], *strip;                 /* strip: a patch's new blocks, one after the other */
static int row[3] = {TEXS, TEXS, TEXS};
static unsigned in_it[3];                       /* the picture's number; 0 = nothing that can be used */
static int its_gen[3];
static unsigned char old[3][64];                /* the blocks that are not as in the newest picture */
static int front = -1, ready = -1, ready_gen;                   /* under plat_lock() */
static volatile int chip_ok, chip_row = TEXS;
static int strip_only_soft;                     /* the chip fails with a patch's small pictures */
static PicNumbers N;

/* ------------------------------------------------------------------ the chip's first pictures */
static int soft(const unsigned char *b, int n, uint32_t *dst, int lines) {
    int w = 0, h = 0;
    return img_jpeg(b, n, dst, TEXS, TEXS, TEXS, &w, &h) && w == W && h == lines;
}

/* how far two pictures are apart, 0..255; `r`: row length of the first */
static int apart(const uint32_t *a, int r, const uint32_t *b) {
    long sum = 0, n = 0;
    for (int y = 3; y < H; y += 7)
        for (int x = 2; x < W; x += 9, n += 3) {
            uint32_t p = a[y * r + x], q = b[y * TEXS + x];
            for (int k = 0; k < 24; k += 8) sum += abs((int)(p >> k & 255) - (int)(q >> k & 255));
        }
    return (int)(sum / n);
}

enum { T_NONE, T_FREE, T_FULL };                 /* the trial's picture: no trial, may be filled, is being tried */
static struct { unsigned char *jpeg; int len; uint32_t *good, *test; volatile int state; volatile uint32_t since; } T;

static int trial_end(int verdict) {
    if (verdict < 0) N.chip = verdict;
    AT_SET(chip_ok, verdict < 0 ? -1 : verdict);
    if (verdict > 0) N.chip = 1;
    AT_SET(T.state, T_NONE);
    return 0;
}

static int trial_main(void *a) {
    char p[300], was[32] = "";
    int r, left = 60, first = 1;
    (void)a;
    snprintf(p, sizeof p, "%spicture_chip.txt", P_BASE);
    FILE *f = fopen(p, "rb");
    if (f) { was[fread(was, 1, sizeof was - 1, f)] = 0; fclose(f); }
    if (!strcmp(was, APP_NAME)) return trial_end(-2);              /* it hung there last time: the marker stays */
    if (!(f = fopen(p, "wb"))) return trial_end(-3);
    r = fputs(APP_NAME, f);
    if (fclose(f) || r < 0) return trial_end(-3);                  /* no marker, no try */
    r = chip_open();
    if (r < 0) { remove(p); return trial_end(-4); }
    AT_SET(T.state, T_FREE);
    for (;;) {
        if (AT_GET(T.state) != T_FULL) { plat_sleep_ms(15); continue; }
        uint32_t t0 = plat_ms();
        r = chip_decode(T.jpeg, T.len, T.test, H);
        N.chip_ms = (int)(plat_ms() - t0);
        if (first) { remove(p); first = 0; }                       /* it came back alive */
        int v = 0;
        if (r == 1) {
            int a = apart(T.test, TEXS, T.good), b = apart(T.test, W, T.good);     /* on an empty page both are alike: wait for the next */
            N.apart = a < b ? a : b;
            if (a <= 20 && b > 2 * a + 2) { chip_row = TEXS; v = 1; }
            else if (b <= 20 && a > 2 * b + 2) { chip_row = W; v = 1; }
        }
        if (!v && --left <= 0) v = -5;
        if (v) {
            trial_end(v);
            free(T.jpeg); free(T.good); free(T.test);
            return 0;
        }
        AT_SET(T.state, T_FREE);
    }
}

/* the picture thread: a picture the software has just decoded, offered to the trial. Only once the view runs */
static void offer(const unsigned char *jpeg, int len, const uint32_t *good) {
    static int tried;
    if (N.shown < 20 || AT_GET(chip_ok)) return;
    if (!tried) {
        tried = 1;
        T.jpeg = (unsigned char *)gfx_tex_alloc(TRYCAP / 4, 1);
        T.good = gfx_tex_alloc(TEXS, H);
        T.test = gfx_tex_alloc(TEXS, TEXS);
        AT_SET(T.since, plat_ms());
        if (!T.jpeg || !T.good || !T.test || plat_thread("ae_chip", trial_main, NULL, 32, PRIO_WORKER)) trial_end(-6);
        return;
    }
    int s = AT_GET(T.state);
    if (s == T_FREE && len <= TRYCAP) {
        memcpy(T.jpeg, jpeg, len);
        memcpy(T.good, good, TEXS * H * 4);
        T.len = len;
        AT_SET(T.since, plat_ms());
        AT_SET(T.state, T_FULL);
    } else if (s != T_FREE && plat_ms() - AT_GET(T.since) > HUNG_MS) { N.chip = -7; AT_SET(chip_ok, -1); }    /* it hangs: without it, then */
}

/* 1 = dst holds the picture that begins at `from`, in rows of *r */
static int decode(int b, int from, int lines, uint32_t *dst, int *r) {
    uint32_t t0 = plat_ms();
    unsigned char *jpeg = rx[b] + from;
    int len = R[b].len - from;
    if (AT_GET(chip_ok) > 0 && R[b].kind != PIC_FINE && !(R[b].kind == PIC_PATCH && strip_only_soft)) {
        *r = chip_row;
        if (chip_decode(jpeg, len, dst, lines) == 1) { N.chip_ms = (int)(plat_ms() - t0); return 1; }
        N.bad++;
    }
    *r = TEXS;
    if (!soft(jpeg, len, dst, lines)) return 0;
    if (R[b].kind == PIC_WHOLE) { N.soft_ms = (int)(plat_ms() - t0); offer(jpeg, len, dst); }
    return 1;
}

/* ------------------------------------------------------------------ patches */
static int bit(const unsigned char *m, int i) { return m[i >> 3] >> (i & 7) & 1; }

static void block(uint32_t *d, int dr, const uint32_t *s, int sr) {
    for (int y = 0; y < SIDE; y++, d += dr, s += sr) memcpy(d, s, SIDE * 4);
}

/* The chip has proved itself with whole pictures only. A strip of a height it has not made yet is decoded by the software
 * as well, once: are both alike? The software's one is used then, whatever comes out */
static int strip_seen(int b, int n, int lines, int *r) {
    static unsigned seen;
    static uint32_t few[BLOCKS];
    unsigned bit = 1u << lines / SIDE;
    if (*r != chip_row || AT_GET(chip_ok) <= 0 || strip_only_soft || seen & bit) return 1;
    seen |= bit;
    for (int i = 0; i < n; i++) few[i] = strip[(i / COLS * SIDE + 7) * *r + i % COLS * SIDE + 6];
    *r = TEXS;
    if (!soft(rx[b] + HEAD, R[b].len - HEAD, strip, lines)) return 0;
    long sum = 0;
    for (int i = 0; i < n; i++) {
        uint32_t p = few[i], q = strip[(i / COLS * SIDE + 7) * TEXS + i % COLS * SIDE + 6];
        for (int k = 0; k < 24; k += 8) sum += abs((int)(p >> k & 255) - (int)(q >> k & 255));
    }
    if (sum > 25L * 3 * n) { strip_only_soft = 1; N.strip = -lines; }
    else if (N.strip >= 0) N.strip++;
    return 1;
}

/* tex[t] becomes the picture in tex[p] with what the patch changes. It holds an earlier picture: only the blocks that
 * are not up to date are touched */
static int patch(int b, int t, int p) {
    const unsigned char *fresh = rx[b], *moved = fresh + 64, *h = fresh + 128;
    int dx = (short)(h[0] | h[1] << 8), dy = (short)(h[2] | h[3] << 8), n = 0, at = 0, r = TEXS, none = !in_it[t];
    in_it[t] = 0;
    for (int i = 0; i < BLOCKS; i++) n += bit(fresh, i);
    int lines = (n + COLS - 1) / COLS * SIDE;
    if (n && (R[b].len <= HEAD || !decode(b, HEAD, lines, strip, &r) || !strip_seen(b, n, lines, &r))) return 0;
    uint32_t t0 = plat_ms();
    for (int i = 0; i < BLOCKS; i++) {
        int x = i % COLS * SIDE, y = i / COLS * SIDE;
        uint32_t *d = tex[t] + y * row[t] + x;
        if (bit(fresh, i)) { block(d, row[t], strip + at / COLS * SIDE * r + at % COLS * SIDE, r); at++; continue; }
        if (bit(moved, i)) { x += dx; y += dy; if (x < 0 || y < 0 || x > W - SIDE || y > H - SIDE) return 0; }
        else if (!none && !bit(old[t], i)) continue;
        block(d, row[t], tex[p] + y * row[p] + x, row[p]);
    }
    for (int k = 0; k < 64; k++)
        for (int u = 0; u < 3; u++) old[u][k] = u == t ? 0 : old[u][k] | fresh[k] | moved[k];
    N.put_ms = (int)(plat_ms() - t0);
    N.patches++;
    return 1;
}

static int whole(int b, int t) {
    in_it[t] = 0;
    if (!decode(b, 0, H, tex[t], &row[t])) return 0;
    for (int u = 0; u < 3; u++) memset(old[u], u == t ? 0 : 0xFF, sizeof old[u]);
    return 1;
}

/* The chip is faster than the Wi-Fi: with it the Toughbook hears "next one, please" as soon as a picture is here and
 * nothing else waits, not when it is drawn. Under plat_lock(); 1 = say it now */
static int early(int b) {
    if (R[b].told || R[b].kind == PIC_FINE || AT_GET(chip_ok) <= 0) return 0;
    return R[b].told = 1;
}

static int pic_main(void *a) {
    (void)a;
    for (;;) {
        int b, p, t = -1, tell = 0;
        plat_lock();
        if ((b = waiting) >= 0) { waiting = -1; working = b; tell = early(b); }
        for (int i = 0; i < 3; i++) if (i != front && i != ready) t = i;
        p = ready >= 0 ? ready : front;           /* the newest one */
        plat_unlock();
        if (b < 0) { plat_sleep_ms(AT_GET(view) ? 2 : 20); continue; }
        if (tell) lv_got(R[b].number);
        if (!tex[t]) tex[t] = gfx_tex_alloc(TEXS, TEXS);
        uint32_t t0 = plat_ms();
        int ok = 0, now = tex[t] && R[b].gen == AT_GET(view);
        if (now && R[b].kind != PIC_PATCH) ok = whole(b, t);
        else if (now) {
            unsigned onto = R[b].len < HEAD ? 0 : rx[b][132] | rx[b][133] << 8;
            ok = onto && strip && p >= 0 && in_it[p] == onto && its_gen[p] == R[b].gen && patch(b, t, p);
        }
        unsigned number = R[b].number;            /* after this the buffer may belong to the next one */
        plat_lock();
        working = -1;
        if (ok) { in_it[t] = number; its_gen[t] = R[b].gen; }
        if (ok && R[b].gen == view) { ready = t; ready_gen = R[b].gen; N.ms = (int)(plat_ms() - t0); N.shown++; }
        else if (!ok) N.bad++;
        tell = !R[b].told;
        plat_unlock();
        if (now && !ok) { N.asked++; lv_got(number | LV_WHOLE); }
        else if (tell) lv_got(number);
    }
    return 0;
}

/* At the start of the app, before the Wi-Fi's modules are in memory */
void pic_init(void) {
    if (!started) { started = 1; if (plat_thread("ae_pic", pic_main, NULL, 64, PRIO_DECODE)) started = 0; }
}

/* ------------------------------------------------------------------ live.c's thread */
void pic_view(int g) {
    AT_SET(filling, -1);
    AT_SET(view, g);
    if (g) pic_init();
}

void pic_begin(unsigned number, int kind) {
    int b, wait = kind == PIC_PATCH ? 300 : 0;   /* ms: a patch needs the one before, a whole picture does not */
    for (;; wait--) {
        plat_lock();
        b = working == 0 ? 1 : working == 1 ? 0 : waiting == 0 ? 1 : 0;
        int busy = waiting == b;
        if (busy && wait <= 0) { waiting = -1; busy = 0; }       /* never decoded: the newest wins */
        plat_unlock();
        if (!busy) break;
        plat_sleep_ms(1);
    }
    if (!rx[b]) {                                /* 64-byte lines of its own: the chip reads it past the CPU's cache */
        char *m = (char *)malloc(RXCAP + 128);
        if (m) rx[b] = (unsigned char *)(((uintptr_t)m + 63) & ~(uintptr_t)63);
    }
    R[b].len = 0; R[b].kind = kind; R[b].number = number; R[b].gen = view; R[b].told = 0;
    AT_SET(filling, b);
}

void pic_data(const unsigned char *p, int n) {
    int b = filling;
    if (b < 0) return;
    N.bytes += n;
    if (!rx[b] || R[b].len < 0 || R[b].len + n > RXCAP) { R[b].len = -1; return; }
    memcpy(rx[b] + R[b].len, p, n);
    R[b].len += n;
}

void pic_end(void) {
    int b = filling;
    if (b < 0) return;
    N.came++;
    if (R[b].len <= 0 || !started) { N.lost++; lv_got(R[b].number | LV_WHOLE); }     /* too large or no memory */
    else {
        unsigned n = R[b].number;
        plat_lock();
        int tell = working < 0 && early(b);
        waiting = b;
        plat_unlock();
        if (tell) lv_got(n);
    }
    AT_SET(filling, -1);
}

/* ------------------------------------------------------------------ UI thread */
void pic_clear(void) { plat_lock(); front = ready = -1; plat_unlock(); }

int pic_tick(void) {
    int t;
    if (ready < 0) return 0;
    plat_lock();
    t = ready_gen == view ? ready : -1;
    ready = -1;
    if (t >= 0) front = t;
    plat_unlock();
    if (t < 0) return 0;
    gfx_tex_set(TEX_WEB, tex[t], TEXS, TEXS);
    gfx_tex_row(TEX_WEB, row[t]);
    return 1;
}

int pic_have(void) { return front >= 0; }
void pic_draw(void) { if (front >= 0) gfx_tex_draw(TEX_WEB, 0, 0, W, H, 0, 0, W, H, RGB(255, 255, 255)); }
int pic_patches(void) {
    static int tried;
    if (!tried && AT_GET(chip_ok)) { tried = 1; strip = gfx_tex_alloc(TEXS, H); }       /* the trial's memory is free again */
    return strip != NULL;
}
int pic_working(void) { return AT_GET(filling) >= 0 || waiting >= 0 || working >= 0 || ready >= 0; }
void pic_numbers(PicNumbers *n) { *n = N; }
