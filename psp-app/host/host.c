/* Host test harness: software version of the GE path + scripted input, dumps frames as PPM / PNG.
 *
 * Script lines (frame numbers ascending; the run ends after the last one):
 *   <frame> press <hexmask>            buttons down for one frame
 *   <frame> hold <hexmask> <frames>    buttons down for N frames
 *   <frame> stick <ax> <ay>            analog stick from this frame on
 *   <frame> shot <file.ppm|file.png>   save the frame
 *   <frame> sync [max_ms]              before this frame: wait (real time) until app_test_idle()
 *   <frame> waitms <ms>                before this frame: sleep in real time (lets worker threads run)
 * With "-" as the script the app runs in real time and is steered through stdin, one command a line (test/live6.py):
 *   tap <hexmask> [frames]   hold <hexmask>   stick <ax> <ay>   shot <file>   state   frame   quit
 * `shot` and `state` answer with one line on stdout.
 * Frames are simulated at 1/60 s; network, decoding and disk work run on real threads, which is why
 * `sync` exists: put it right before a `shot` that shows network results. */
#define _GNU_SOURCE
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <math.h>
#include <time.h>
#include <unistd.h>
#include <errno.h>
#include <dirent.h>
#include <pthread.h>
#include <sys/stat.h>
#include <sys/statvfs.h>
#include <png.h>
#include <malloc.h>
#include "../src/update.h"
#include "../src/gfx.h"
#include "../src/voice.h"
#include "../src/plat.h"

static float fb[SCR_H][SCR_W][3];
static int cx0, cy0, cx1 = SCR_W, cy1 = SCR_H, additive;
static const char *base = "./card/";
static char root[512];
static int bound;

static struct { uint32_t *px; int w, h, row; } T[NTEX];
uint32_t *gfx_canvas(void) { return T[TEX_CANVAS].px; }
void gfx_canvas_touch(void) {}
uint32_t *gfx_tex_alloc(int w, int h) {
    void *p = NULL;
    if (posix_memalign(&p, 64, (size_t)w * h * 4)) return NULL;
    memset(p, 0, (size_t)w * h * 4);
    return (uint32_t *)p;
}
void gfx_tex_set(int t, uint32_t *px, int w, int h) { if (t > TEX_ATLAS && t < NTEX) { T[t].px = px; T[t].w = T[t].row = w; T[t].h = h; } }
void gfx_tex_row(int t, int row) { if (t > TEX_ATLAS && t < NTEX) T[t].row = row; }
uint32_t *gfx_tex_pixels(int t) { return t > TEX_ATLAS && t < NTEX ? T[t].px : 0; }
void gfx_tex_touch(int t) { (void)t; }
void gfx_raw_bind(int t) { bound = t; }
void plat_cpu_fast(int on) { (void)on; }

void gfx_init(void) {
    uint32_t *c = gfx_tex_alloc(CANVAS_STRIDE, 256);
    memset(c, 0xFF, CANVAS_STRIDE * 256 * 4);
    gfx_tex_set(TEX_CANVAS, c, CANVAS_STRIDE, 256);
}
void gfx_begin(uint32_t c) {
    bound = TEX_ATLAS;
    for (int y = 0; y < SCR_H; y++)
        for (int x = 0; x < SCR_W; x++) {
            fb[y][x][0] = (c & 255) / 255.f; fb[y][x][1] = ((c >> 8) & 255) / 255.f; fb[y][x][2] = ((c >> 16) & 255) / 255.f;
        }
}
void gfx_end(void) {}
void gfx_additive(int on) { additive = on; }
void gfx_raw_clip(int x, int y, int w, int h) { cx0 = x < 0 ? 0 : x; cy0 = y < 0 ? 0 : y; cx1 = x + w; cy1 = y + h; if (cx1 > SCR_W) cx1 = SCR_W; if (cy1 > SCR_H) cy1 = SCR_H; }
void gfx_noclip(void) { cx0 = cy0 = 0; cx1 = SCR_W; cy1 = SCR_H; }

float texa(float u, float v);
static void unpack(uint32_t c, float *o) { for (int i = 0; i < 4; i++) o[i] = ((c >> (i * 8)) & 255) / 255.f; }
static void texrgba(float u, float v, float *o) {
    if (bound == TEX_ATLAS || !T[bound].px) { o[0] = o[1] = o[2] = 1; o[3] = texa(u, v); return; }
    const uint32_t *px = T[bound].px;
    int W = T[bound].w, H = T[bound].h;
    u -= 0.5f; v -= 0.5f;
    int x = (int)floorf(u), y = (int)floorf(v);
    float fx = u - x, fy = v - y;
    o[0] = o[1] = o[2] = o[3] = 0;
    for (int j = 0; j < 2; j++)
        for (int i = 0; i < 2; i++) {
            int xx = x + i, yy = y + j;
            if (xx < 0) xx = 0; if (yy < 0) yy = 0; if (xx >= W) xx = W - 1; if (yy >= H) yy = H - 1;
            float w = (i ? fx : 1 - fx) * (j ? fy : 1 - fy);
            uint32_t c = px[yy * T[bound].row + xx];
            if (bound == TEX_WEB) c |= 0xFF000000u;
            for (int k = 0; k < 4; k++) o[k] += w * ((c >> (8 * k)) & 255) / 255.f;
        }
}

float texa(float u, float v) { /* bilinear, texel centres at +0.5 like the GE */
    u -= 0.5f; v -= 0.5f;
    int x = (int)floorf(u), y = (int)floorf(v);
    float fx = u - x, fy = v - y;
    float s = 0;
    for (int j = 0; j < 2; j++)
        for (int i = 0; i < 2; i++) {
            int xx = x + i, yy = y + j;
            if (xx < 0) xx = 0; if (yy < 0) yy = 0;
            if (xx >= ATLAS_W) xx = ATLAS_W - 1; if (yy >= ATLAS_H) yy = ATLAS_H - 1;
            float w = (i ? fx : 1 - fx) * (j ? fy : 1 - fy);
            s += w * atlas_alpha[yy * ATLAS_W + xx];
        }
    return s / 255.f;
}


static long nverts;                       /* what the PSP would send to its GE */
void gfx_raw_tri(const float *X, const float *Y, const float *U, const float *Vv, const uint32_t *C) {
    float col[3][4];
    if (bound == TEX_ATLAS) nverts += 3;
    for (int i = 0; i < 3; i++) unpack(C[i], col[i]);
    float area = (X[1] - X[0]) * (Y[2] - Y[0]) - (X[2] - X[0]) * (Y[1] - Y[0]);
    if (fabsf(area) < 1e-6f) return;
    float mnx = fminf(X[0], fminf(X[1], X[2])), mxx = fmaxf(X[0], fmaxf(X[1], X[2]));
    float mny = fminf(Y[0], fminf(Y[1], Y[2])), mxy = fmaxf(Y[0], fmaxf(Y[1], Y[2]));
    int x0 = (int)floorf(mnx), x1 = (int)ceilf(mxx), y0 = (int)floorf(mny), y1 = (int)ceilf(mxy);
    if (x0 < cx0) x0 = cx0; if (y0 < cy0) y0 = cy0; if (x1 > cx1) x1 = cx1; if (y1 > cy1) y1 = cy1;
    for (int y = y0; y < y1; y++)
        for (int x = x0; x < x1; x++) {
            float px = x + 0.5f, py = y + 0.5f;
            float w0 = ((X[1] - px) * (Y[2] - py) - (X[2] - px) * (Y[1] - py)) / area;
            float w1 = ((X[2] - px) * (Y[0] - py) - (X[0] - px) * (Y[2] - py)) / area;
            float w2 = 1 - w0 - w1;
            if (w0 < 0 || w1 < 0 || w2 < 0) continue;
            float c[4], t[4];
            for (int k = 0; k < 4; k++) c[k] = col[0][k] * w0 + col[1][k] * w1 + col[2][k] * w2;
            texrgba(U[0] * w0 + U[1] * w1 + U[2] * w2, Vv[0] * w0 + Vv[1] * w1 + Vv[2] * w2, t);
            float al = c[3] * t[3];
            for (int k = 0; k < 3; k++) {
                float sv = c[k] * t[k] * al;
                fb[y][x][k] = additive ? fminf(1, fb[y][x][k] + sv) : fb[y][x][k] * (1 - al) + sv;
            }
        }
}

static void quad_atlas(float x0, float y0, float x1, float y1, float u0, float v0, float u1, float v1,
                       uint32_t ctl, uint32_t ctr, uint32_t cbl, uint32_t cbr) {
    float a[4], b[4], c[4], d[4];
    unpack(ctl, a); unpack(ctr, b); unpack(cbl, c); unpack(cbr, d);
    int ix0 = (int)ceilf(x0 - 0.5f), ix1 = (int)ceilf(x1 - 0.5f), iy0 = (int)ceilf(y0 - 0.5f), iy1 = (int)ceilf(y1 - 0.5f);
    if (ix0 < cx0) ix0 = cx0; if (iy0 < cy0) iy0 = cy0; if (ix1 > cx1) ix1 = cx1; if (iy1 > cy1) iy1 = cy1;
    for (int y = iy0; y < iy1; y++) {
        float ty = (y + 0.5f - y0) / (y1 - y0);
        for (int x = ix0; x < ix1; x++) {
            float tx = (x + 0.5f - x0) / (x1 - x0);
            float col[4];
            for (int k = 0; k < 4; k++) col[k] = (a[k] * (1 - tx) + b[k] * tx) * (1 - ty) + (c[k] * (1 - tx) + d[k] * tx) * ty;
            float al = col[3] * texa(u0 + (u1 - u0) * tx, v0 + (v1 - v0) * ty);
            for (int k = 0; k < 3; k++) {
                float s = col[k] * al;
                fb[y][x][k] = additive ? fminf(1, fb[y][x][k] + s) : fb[y][x][k] * (1 - al) + s;
            }
        }
    }
}

void gfx_raw_quad(float x0, float y0, float x1, float y1, float u0, float v0, float u1, float v1,
                  uint32_t ctl, uint32_t ctr, uint32_t cbl, uint32_t cbr) {
    if (bound != TEX_ATLAS) {
        float X[3] = {x0, x1, x0}, Y[3] = {y0, y0, y1}, U[3] = {u0, u1, u0}, V[3] = {v0, v0, v1};
        uint32_t C[3] = {ctl, ctr, cbl};
        gfx_raw_tri(X, Y, U, V, C);
        float X2[3] = {x1, x1, x0}, Y2[3] = {y0, y1, y1}, U2[3] = {u1, u1, u0}, V2[3] = {v0, v1, v1};
        uint32_t C2[3] = {ctr, cbr, cbl};
        gfx_raw_tri(X2, Y2, U2, V2, C2);
        return;
    }
    nverts += 6;
    quad_atlas(x0, y0, x1, y1, u0, v0, u1, v1, ctl, ctr, cbl, cbr);
}

/* ---------------- platform ---------------- */
const char *plat_base(void) { return base; }
const char *plat_root(void) { return root; }
int plat_mkdir(const char *p) { return mkdir(p, 0777); }
void plat_clock(int *h, int *m) { *h = 17; *m = 42; }
static int fake_sec;
void plat_date(int *y, int *mo, int *d, int *h, int *mi, int *s) { *y = 2026; *mo = 12; *d = 21; *h = 17; *mi = 42; *s = fake_sec++ % 60; }
static int list_any(const char *dir, ListCb cb, void *u, int dirs) {
    DIR *d = opendir(dir); if (!d) return 0; struct dirent *e; int n = 0;
    while ((e = readdir(d))) {
        if (e->d_name[0] == '.') continue;
        int isdir = e->d_type == DT_DIR;
        if ((dirs && isdir) || (!dirs && e->d_type == DT_REG)) { cb(e->d_name, u); n++; }
    }
    closedir(d); return n;
}
int plat_list(const char *dir, ListCb cb, void *u) { return list_any(dir, cb, u, 0); }
int plat_list_dirs(const char *dir, ListCb cb, void *u) { return list_any(dir, cb, u, 1); }
int plat_battery(int *ch) { *ch = 0; return 78; }
int plat_wlan_saves(void) { return getenv("AE_WLAN_SAVES") != NULL; }
long plat_file_size(const char *p) { struct stat st; if (stat(p, &st) || S_ISDIR(st.st_mode)) return -1; return (long)st.st_size; }
int plat_is_dir(const char *p) { struct stat st; return !stat(p, &st) && S_ISDIR(st.st_mode); }
int plat_rename(const char *a, const char *b) { return rename(a, b) ? -1 : 0; }
int plat_rmdir(const char *p) { return rmdir(p) ? -1 : 0; }
long plat_free_kb(void) {                 /* AE_FREE_KB simulates a nearly full card */
    const char *e = getenv("AE_FREE_KB");
    if (e && *e) return atol(e);
    struct statvfs s;
    if (statvfs(root, &s)) return -1;
    return (long)((unsigned long long)s.f_bavail * s.f_frsize / 1024);
}
static volatile int quit_asked;
void plat_quit(void) { quit_asked = 1; }
void plat_memory(int *u, int *f, int *p, unsigned *e) { *u = 9000; *f = 5000; *p = 4800; *e = 0; }
uint32_t plat_ms(void) { struct timespec t; clock_gettime(CLOCK_MONOTONIC, &t); return (uint32_t)(t.tv_sec * 1000ULL + t.tv_nsec / 1000000); }
void plat_sleep_ms(int ms) { usleep(ms * 1000); }
static pthread_mutex_t LOCK = PTHREAD_MUTEX_INITIALIZER;
void plat_lock(void) { pthread_mutex_lock(&LOCK); }
void plat_unlock(void) { pthread_mutex_unlock(&LOCK); }
typedef struct { int (*fn)(void *); void *arg; } Tramp;
static void *tramp(void *p) { Tramp t = *(Tramp *)p; free(p); t.fn(t.arg); return NULL; }
int plat_thread(const char *name, int (*fn)(void *), void *arg, int stack_kb, int prio) {
    (void)name; (void)stack_kb; (void)prio;
    Tramp *t = malloc(sizeof *t);
    t->fn = fn; t->arg = arg;
    pthread_t th;
    pthread_attr_t at;
    pthread_attr_init(&at);
    pthread_attr_setdetachstate(&at, PTHREAD_CREATE_DETACHED);
    int r = pthread_create(&th, &at, tramp, t);
    pthread_attr_destroy(&at);
    if (r) { free(t); return -1; }
    return 0;
}

static void dump(const char *path) {
    size_t L = strlen(path);
    if (L > 4 && !strcmp(path + L - 4, ".png")) {
        static unsigned char rgb[SCR_H * SCR_W * 3];
        for (int y = 0; y < SCR_H; y++)
            for (int x = 0; x < SCR_W; x++)
                for (int k = 0; k < 3; k++) rgb[(y * SCR_W + x) * 3 + k] = (unsigned char)(fminf(1, fmaxf(0, fb[y][x][k])) * 255 + 0.5f);
        png_image im;
        memset(&im, 0, sizeof im);
        im.version = PNG_IMAGE_VERSION;
        im.width = SCR_W; im.height = SCR_H; im.format = PNG_FORMAT_RGB;
        if (!png_image_write_to_file(&im, path, 0, rgb, 0, NULL)) fprintf(stderr, "png write failed: %s\n", path);
        return;
    }
    FILE *f = fopen(path, "wb");
    if (!f) { fprintf(stderr, "cannot write %s\n", path); return; }
    fprintf(f, "P6 %d %d 255\n", SCR_W, SCR_H);
    for (int y = 0; y < SCR_H; y++)
        for (int x = 0; x < SCR_W; x++)
            for (int k = 0; k < 3; k++) fputc((int)(fminf(1, fmaxf(0, fb[y][x][k])) * 255 + 0.5f), f);
    fclose(f);
}

enum { K_PRESS, K_SHOT, K_STICK, K_HOLD, K_SYNC, K_WAIT };
#define MAXE 20000
static int fr[MAXE], kind[MAXE], arg[MAXE];
static unsigned mask[MAXE];
static char name[MAXE][160];
static float sx[MAXE], sy[MAXE];

/* live heap, sampled every frame (run with MALLOC_ARENA_MAX=1 so worker threads share the main arena) */
static size_t heap_peak;
static void heap_sample(void) {
    struct mallinfo2 mi = mallinfo2();
    size_t u = mi.uordblks + mi.hblkhd;
    if (u > heap_peak) heap_peak = u;
}

/* host --verts: vertices per frame of the backgrounds and drawings */
#include "../src/ui.h"
#include "../src/art5.h"
static void count(void) {
    gfx_init();
#define N_(what, call) do { long a = nverts; call; printf("%-28s %5ld\n", what, nverts - a); } while (0)
    frame_dt = 1 / 60.f;
    for (int i = 0; i < NTHEMES; i++) {
        theme_set(i);
        long top = 0;
        for (int f = 0; f < 900; f++) { now = f / 60.f; long a = nverts; draw_background(now); if (nverts - a > top) top = nverts - a; }
        printf("background %-17s %5ld\n", TH->name, top);
    }
    theme_set(0);
    N_("globe, selected", art_globe(120, 80, 38, 1));
    N_("toughbook, selected", art_toughbook(360, 80, 100, 1));
    N_("six icons", for (int i = 0; i < 6; i++) art_icon(i, 100, 100, 24, 0));
    N_("both names", (art_word(0, 0, 12, "WEB", 0), art_word(0, 0, 12, "TOUGHBOOK", 0)));
    N_("plate", art_plate(0, 0, 100, 50, 0));
}

/* AE_RENAME: a card that does not do what it should. "fail": rename() fails; "full": and the write after it is cut short.
 * run5.py compiles every file with -Drename=ae_rename -Dfwrite=ae_fwrite */
#undef rename
#undef fwrite
int rename(const char *, const char *);
size_t fwrite(const void *, size_t, size_t, FILE *);
static int cut_next;
int ae_rename(const char *a, const char *b) {
    const char *e = getenv("AE_RENAME");
    if (!e) return rename(a, b);
    cut_next = !strcmp(e, "full");
    return -1;
}
size_t ae_fwrite(const void *p, size_t s, size_t n, FILE *f) {
    if (cut_next) { cut_next = 0; n = n * s / 2; s = 1; }
    return fwrite(p, s, n, f);
}

/* AE_STATE_LOG: at every screenshot, the exact connection text on screen and the config in memory */
#include "../src/relay.h"
#include "../src/scr_view.h"
static void put_state(FILE *f, const char *shot) {
    NetDiag d;
    int st[4], ln[4];
    char v[2600];
    netm_diag(&d);
    voice_state(v, sizeof v);
    view_state(v + strlen(v), (int)(sizeof v - strlen(v)));
    fprintf(f, "%s|%d|%d|%d|%s|%s|%d|%s|%08X|page:%d;%s\n", strrchr(shot, '/') ? strrchr(shot, '/') + 1 : shot, netm_state(), d.level, netm_retry_in(), d.what, d.todo,
            text_wrap(F_SMALL, d.todo, (int)strlen(d.todo), 416, st, ln, 4) > 2 || gfx_text_w(F_BODY, d.what) > 414 - (netm_retry_in() ? 90 : 0), netm_relay_ip(), netm_fail_code(), cur_page(), v);
}
static void say_state(const char *shot) {
    const char *p = getenv("AE_STATE_LOG");
    FILE *f = p && *p ? fopen(p, "a") : NULL;
    if (f) { put_state(f, shot); fclose(f); }
}

/* the app in real time, steered from outside */
#include <poll.h>
static void steer(void) {
    static char in[4096];
    int have = 0, tap = 0, wait = 0;
    uint32_t held = 0, tapped = 0, t0 = plat_ms(), slow = 0, was = t0;
    float ax = 0, ay = 0;
    static struct { uint32_t m; int n; } q[256];
    int qr = 0, qw = 0;
    setvbuf(stdout, NULL, _IOLBF, 0);
    for (unsigned f = 0;; f++) {
        struct pollfd p = {0, POLLIN, 0};
        if (poll(&p, 1, 0) > 0) {
            int r = (int)read(0, in + have, sizeof in - 1 - have);
            if (r <= 0) return;
            have += r;
        }
        in[have] = 0;
        char *e;
        while ((e = strchr(in, '\n'))) {
            unsigned m;
            int n = 4;
            *e = 0;
            if (sscanf(in, "tap %x %d", &m, &n) >= 1) { q[qw % 256].m = m; q[qw++ % 256].n = n; }
            else if (sscanf(in, "hold %x", &m) == 1) held = m;
            else if (sscanf(in, "stick %f %f", &ax, &ay) == 2) {}
            else if (sscanf(in, "again %f", &up_again) == 1) {}
            else if (!strncmp(in, "shot ", 5)) { dump(in + 5); printf("shot %s\n", in + 5); }
            else if (!strcmp(in, "frame")) printf("frame %u\n", f);
            else if (!strcmp(in, "state")) { printf("slow:%u;busy:%d;", slow, tap > 0 || wait > 0 || qr < qw); put_state(stdout, "state"); slow = 0; }
            else if (!strcmp(in, "quit")) return;
            have -= (int)(e + 1 - in);
            memmove(in, e + 1, have + 1);
        }
        if (tap > 0) tap--;
        else if (wait > 0) { wait--; tapped = 0; }
        else if (qr < qw) { tapped = q[qr % 256].m; tap = q[qr++ % 256].n - 1; wait = 4; }
        else tapped = 0;
        app_frame(1 / 60.f, held | tapped, ax, ay);
        if (quit_asked) return;
        heap_sample();
        uint32_t t = plat_ms();
        if (t - was > slow) slow = t - was;
        int early = (int)(t0 + (uint32_t)((unsigned long long)f * 1000 / 60) - t);
        if (early > 0) plat_sleep_ms(early); else if (early < -100) t0 -= early;
        was = plat_ms();
    }
}

/* host --contrast: every text colour of every look against its card, WCAG ratio; 4.5 is the bar for small text */
static float lum(uint32_t c) {
    float v[3];
    for (int i = 0; i < 3; i++) { float s = ((c >> (8 * i)) & 255) / 255.f; v[i] = s <= 0.03928f ? s / 12.92f : powf((s + 0.055f) / 1.055f, 2.4f); }
    return 0.2126f * v[0] + 0.7152f * v[1] + 0.0722f * v[2];
}
static float ratio(uint32_t a, uint32_t b) { float x = lum(a), y = lum(b); return x > y ? (x + 0.05f) / (y + 0.05f) : (y + 0.05f) / (x + 0.05f); }
static int contrast(void) {
    int low = 0;
    for (int i = 0; i < NTHEMES; i++) {
        theme_set(i);
        const struct { const char *n; uint32_t c, on; } T[] = {
            {"text", TH->text, TH->panel_t}, {"dim", TH->dim, TH->panel_t}, {"faint", TH->faint, TH->panel_t}, {"accent", say_col(TH->acc), TH->panel_t}, {"accent 2", say_col(TH->acc2), TH->panel_t},
            {"good", say_col(TH->good), TH->panel_t}, {"warning", say_col(TH->warn), TH->panel_t}, {"bad", say_col(TH->bad), TH->panel_t}, {"info", say_col(TH->info), TH->panel_t}};
        printf("%-13s", TH->name);
        for (unsigned k = 0; k < sizeof T / sizeof T[0]; k++) { float r = ratio(T[k].c, T[k].on); printf("  %s %.1f%s", T[k].n, r, r < 4.45f ? "(!)" : ""); if (r < 4.45f) low++; }
        printf("\n");
    }
    return low;
}

int main(int argc, char **argv) {
    if (argc == 2 && !strcmp(argv[1], "--contrast")) return contrast();
    if (argc == 2 && !strcmp(argv[1], "--verts")) { count(); return 0; }
    if (argc < 2) { fprintf(stderr, "usage: host script.txt [card_base_dir/]\n"); return 2; }
    if (argc > 2) base = argv[2];
    /* the device root holds PSP/GAME/... and MUSIC/: derive it from <root>PSP/GAME/<APP>/ */
    snprintf(root, sizeof root, "%s", base);
    char *g = strstr(root, "PSP/GAME/");
    if (g) *g = 0;
    FILE *s = strcmp(argv[1], "-") ? fopen(argv[1], "r") : stdin;
    if (!s) { fprintf(stderr, "cannot open %s\n", argv[1]); return 2; }
    int n = 0, last = 0;
    char op[16];
    while (s != stdin && n < MAXE && fscanf(s, "%d %15s", &fr[n], op) == 2) {
        if (!strcmp(op, "press")) { kind[n] = K_PRESS; if (fscanf(s, "%x", &mask[n]) != 1) break; }
        else if (!strcmp(op, "hold")) { kind[n] = K_HOLD; if (fscanf(s, "%x %d", &mask[n], &arg[n]) != 2) break; }
        else if (!strcmp(op, "stick")) { kind[n] = K_STICK; if (fscanf(s, "%f %f", &sx[n], &sy[n]) != 2) break; }
        else if (!strcmp(op, "sync")) {
            kind[n] = K_SYNC; arg[n] = 15000;
            int c = fgetc(s);
            while (c == ' ' || c == '\t') c = fgetc(s);
            if (c >= '0' && c <= '9') { ungetc(c, s); if (fscanf(s, "%d", &arg[n]) != 1) break; }
            else if (c != EOF) ungetc(c, s);
        }
        else if (!strcmp(op, "waitms")) { kind[n] = K_WAIT; if (fscanf(s, "%d", &arg[n]) != 1) break; }
        else { kind[n] = K_SHOT; if (fscanf(s, "%159s", name[n]) != 1) break; }
        if (fr[n] > last) last = fr[n];
        n++;
    }
    if (s != stdin) fclose(s);
    gfx_init();
    app_init();
    if (!strcmp(argv[1], "-")) { steer(); app_exit(); fprintf(stderr, "heap peak %zu KB\n", heap_peak / 1024); return 0; }
    float ax = 0, ay = 0;
    for (int f = 0; f <= last; f++) {
        uint32_t b = 0;
        for (int i = 0; i < n; i++) {
            if (fr[i] == f && kind[i] == K_WAIT) usleep(arg[i] * 1000);
            if (fr[i] == f && kind[i] == K_SYNC) {
                uint32_t t0 = plat_ms();
                int idle_frames = 0;
                /* idle must hold for a short while: callbacks run inside app_frame and may queue more */
                while (plat_ms() - t0 < (uint32_t)arg[i]) {
                    if (app_test_idle()) { if (++idle_frames >= 3) break; }
                    else idle_frames = 0;
                    usleep(20000);
                    app_frame(0, 0, ax, ay);   /* dt 0: deliver results without advancing animations */
                    heap_sample();
                }
                if (plat_ms() - t0 >= (uint32_t)arg[i]) fprintf(stderr, "sync at frame %d timed out\n", f);
            }
        }
        for (int i = 0; i < n; i++) {
            if (kind[i] == K_PRESS && fr[i] == f) b |= mask[i];
            if (kind[i] == K_HOLD && f >= fr[i] && f < fr[i] + arg[i]) b |= mask[i];
            if (kind[i] == K_STICK && fr[i] == f) { ax = sx[i]; ay = sy[i]; }
        }
        if (getenv("AE_REALTIME")) {               /* the live view runs in real time: so do the frames */
            static uint32_t t0;
            if (!t0) t0 = plat_ms() - f * 1000 / 60;
            int early = (int)(t0 + f * 1000 / 60 - plat_ms());
            if (early > 0) plat_sleep_ms(early); else if (early < -200) t0 -= early;
        }
        app_frame(1 / 60.f, b, ax, ay);
        heap_sample();
        for (int i = 0; i < n; i++) if (kind[i] == K_SHOT && fr[i] == f) { dump(name[i]); say_state(name[i]); }
    }
    app_exit();
    fprintf(stderr, "heap peak %zu KB\n", heap_peak / 1024);
    return 0;
}
