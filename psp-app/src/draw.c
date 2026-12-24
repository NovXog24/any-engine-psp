/* DRAW: sketchbook. Pages are stored as stroke lists (a few KB each), painted on the CPU into the canvas texture.
 * Brushes: PEN, NEON, SPRAY, RAINBOW, BUBBLES, ERASER. Mirror mode for symmetric ornaments. Undo / redo. */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <strings.h>
#include "ui.h"

enum { BR_PEN, BR_NEON, BR_SPRAY, BR_RAINBOW, BR_BUBBLES, BR_ERASER, NBR };
static const char *BR_NAME[NBR] = {"PEN", "NEON", "SPRAY", "RAINBOW", "BUBBLES", "ERASER"};
static const Spr *BR_ICON[NBR] = {&I_PEN, &I_NEON, &I_SPRAY, &I_RAINBOW, &I_BUBBLE, &I_ERASER};
static const float SIZES[4] = {2, 4, 7, 12};
/* drawing palette: fixed (the paper is always white) */
static const uint32_t PAL[12] = {RGB(27, 21, 48), RGB(255, 46, 136), RGB(255, 122, 26), RGB(255, 212, 0), RGB(47, 211, 107), RGB(18, 194, 233),
                                 RGB(31, 103, 255), RGB(123, 77, 255), RGB(185, 140, 255), RGB(255, 93, 74), RGB(34, 170, 170), RGB(255, 255, 255)};
#define PAPER RGB(253, 251, 246)

typedef struct { unsigned char brush, color, size, mirror; int start, n; } Stroke;
#define MAXS 3000
#define MAXP 80000
static Stroke S[MAXS];
static short *PX, *PY;
static int ns, nsa, np;          /* strokes stored, strokes active (undo), points used */
static int dirty;

/* pages */
#define MAXPG 120
static char PG[MAXPG][48];
static int npg, psel, loaded = -2;
static float hold_del, list_scroll;

static int editing, brush = BR_NEON, color = 1, size = 1, mirror;
static float cx = 240, cy = 112, dpad_acc;
static int drawing;
static float start_hold, tool_t = -10;
static char efile[48];

/* ---------------- CPU painting ---------------- */
static uint32_t rnd_state;
static float frand(void) { rnd_state = rnd_state * 1664525u + 1013904223u; return ((rnd_state >> 8) & 0xFFFF) / 65536.0f; }

static void blend_px(uint32_t *p, uint32_t c, float a) {
    if (a <= 0) return;
    if (a > 1) a = 1;
    uint32_t d = *p;
    uint32_t r = (uint32_t)((d & 255) * (1 - a) + (c & 255) * a);
    uint32_t g = (uint32_t)(((d >> 8) & 255) * (1 - a) + ((c >> 8) & 255) * a);
    uint32_t b = (uint32_t)(((d >> 16) & 255) * (1 - a) + ((c >> 16) & 255) * a);
    *p = 0xFF000000u | (b << 16) | (g << 8) | r;
}

static void stamp(float x, float y, float r, uint32_t c, float alpha) {
    uint32_t *cv = gfx_canvas();
    int x0 = (int)(x - r - 1), x1 = (int)(x + r + 2), y0 = (int)(y - r - 1), y1 = (int)(y + r + 2);
    if (x0 < 0) x0 = 0;
    if (y0 < 0) y0 = 0;
    if (x1 > CANVAS_W) x1 = CANVAS_W;
    if (y1 > CANVAS_H) y1 = CANVAS_H;
    for (int j = y0; j < y1; j++)
        for (int i = x0; i < x1; i++) {
            float dx = i + 0.5f - x, dy = j + 0.5f - y, d = sqrtf(dx * dx + dy * dy);
            float cov = r + 0.5f - d;
            if (cov <= 0) continue;
            blend_px(&cv[j * CANVAS_STRIDE + i], c, alpha * (cov > 1 ? 1 : cov));
        }
}

static void stamp_ring(float x, float y, float r, float w, uint32_t c) {
    uint32_t *cv = gfx_canvas();
    int x0 = (int)(x - r - 2), x1 = (int)(x + r + 3), y0 = (int)(y - r - 2), y1 = (int)(y + r + 3);
    if (x0 < 0) x0 = 0;
    if (y0 < 0) y0 = 0;
    if (x1 > CANVAS_W) x1 = CANVAS_W;
    if (y1 > CANVAS_H) y1 = CANVAS_H;
    for (int j = y0; j < y1; j++)
        for (int i = x0; i < x1; i++) {
            float dx = i + 0.5f - x, dy = j + 0.5f - y, d = fabsf(sqrtf(dx * dx + dy * dy) - r);
            float cov = w / 2 + 0.5f - d;
            if (cov > 0) blend_px(&cv[j * CANVAS_STRIDE + i], c, cov > 1 ? 1 : cov);
        }
}

static void paint_point(const Stroke *s, float x, float y, float dist, int idx) {
    float r = SIZES[s->size] / 2 + 0.5f;
    uint32_t c = PAL[s->color];
    rnd_state = (uint32_t)(idx * 7919 + s->start * 31 + 17);
    switch (s->brush) {
    case BR_PEN: stamp(x, y, r, c, 1); break;
    case BR_NEON:
        stamp(x, y, r * 3.2f, c, 0.05f);
        stamp(x, y, r * 1.2f, c, 0.9f);
        stamp(x, y, r * 0.55f, col_mix(c, RGB(255, 255, 255), 0.65f), 1);
        break;
    case BR_SPRAY:
        for (int k = 0; k < 7; k++) {
            float a = frand() * 6.283f, d = sqrtf(frand()) * r * 3.5f;
            stamp(x + cosf(a) * d, y + sinf(a) * d, 0.6f + frand() * 0.9f, k % 3 ? c : col_mix(c, RGB(255, 255, 255), 0.4f), 0.9f);
        }
        break;
    case BR_RAINBOW: stamp(x, y, r, hsv(dist / 160.0f + s->color / 12.0f, 0.85f, 1, 1), 1); break;
    case BR_BUBBLES:
        if (idx % 3 == 0) {
            float rr = r * (1.4f + frand() * 2.2f);
            stamp_ring(x + (frand() - 0.5f) * r * 3, y + (frand() - 0.5f) * r * 3, rr, 1.3f, PAL[1 + ((s->color + idx / 3) % 10)]);
        }
        break;
    default: stamp(x, y, r * 1.8f, PAPER, 1); break;
    }
}

/* paint segment i-1 -> i of stroke s (or the single dot when i == 0) */
static void paint_seg(const Stroke *s, int i, float *dist) {
    float x1 = PX[s->start + i], y1 = PY[s->start + i];
    float x0 = i ? PX[s->start + i - 1] : x1, y0 = i ? PY[s->start + i - 1] : y1;
    float dx = x1 - x0, dy = y1 - y0, L = sqrtf(dx * dx + dy * dy);
    float r = SIZES[s->size] / 2 + 0.5f;
    float step = r * 0.4f;
    if (s->brush == BR_SPRAY || s->brush == BR_BUBBLES) step = r * 1.2f + 1;
    if (step < 0.75f) step = 0.75f;
    int n = (int)(L / step);
    if (n < 1) n = 1;
    if (i == 0) n = 1;
    for (int k = 1; k <= n; k++) {
        float t = (float)k / n;
        float x = x0 + dx * t, y = y0 + dy * t;
        float d = (i - 1 + t) * 2.5f; (void)dist; /* index-based so live drawing and replay match */
        int id = s->start * 3 + i * 16 + k;
        paint_point(s, x, y, d, id);
        if (s->mirror) paint_point(s, CANVAS_W - 1 - x, y, d, id + 7);
    }
}

static void clear_canvas(void) {
    uint32_t *cv = gfx_canvas();
    for (int j = 0; j < CANVAS_H; j++)
        for (int i = 0; i < CANVAS_W; i++) cv[j * CANVAS_STRIDE + i] = PAPER;
}

static void render_all(void) {
    clear_canvas();
    for (int k = 0; k < nsa; k++) {
        float d = 0;
        for (int i = 0; i < S[k].n; i++) paint_seg(&S[k], i, &d);
    }
    gfx_canvas_touch();
}

/* ---------------- files ---------------- */
static void path_of(const char *f, char *o, int n) { snprintf(o, n, "%s/%s", P_DRAW, f); }

static void page_cb(const char *name, void *u) {
    (void)u;
    size_t L = strlen(name);
    if (npg < MAXPG && L > 4 && L < 48 && !strcasecmp(name + L - 4, ".aed")) strcpy(PG[npg++], name);
}
static int cmp_pg(const void *a, const void *b) { return strcmp((const char *)b, (const char *)a); }

static void scan_pages(void) {
    npg = 0;
    plat_mkdir(P_DRAW);
    plat_list(P_DRAW, page_cb, 0);
    qsort(PG, npg, sizeof PG[0], cmp_pg);
    if (psel > npg) psel = npg;
    loaded = -2;
}

static int load_page(const char *f) {              /* 0: could not be read */
    ns = nsa = np = 0;
    char p[360];
    path_of(f, p, sizeof p);
    int len = 0;
    unsigned char *b = (unsigned char *)load_file(p, &len);
    int got = b != NULL;
    if (b && len >= 6 && !memcmp(b, "AED1", 4)) {
        int n = b[4] | (b[5] << 8), o = 6;
        for (int k = 0; k < n && ns < MAXS && o + 6 <= len; k++) {
            Stroke *s = &S[ns];
            s->brush = b[o] % NBR; s->color = b[o + 1] % 12; s->size = b[o + 2] & 3; s->mirror = b[o + 3] & 1;
            int pts = b[o + 4] | (b[o + 5] << 8);
            o += 6;
            if (o + pts * 4 > len || np + pts > MAXP) break;
            s->start = np;
            s->n = pts;
            for (int i = 0; i < pts; i++, o += 4) {
                PX[np] = (short)(b[o] | (b[o + 1] << 8));
                PY[np] = (short)(b[o + 2] | (b[o + 3] << 8));
                np++;
            }
            ns++;
        }
    }
    free(b);
    nsa = ns;
    render_all();
    dirty = 0;
    return got;
}

static void save_page(void) {
    char p[360];
    path_of(efile, p, sizeof p);
    if (nsa == 0) { remove(p); dirty = 0; return; }
    int cap = 6 + nsa * 6 + np * 4;
    unsigned char *b = (unsigned char *)malloc(cap);
    if (!b) return;
    memcpy(b, "AED1", 4);
    b[4] = nsa & 255; b[5] = nsa >> 8;
    int o = 6;
    for (int k = 0; k < nsa; k++) {
        Stroke *s = &S[k];
        b[o] = s->brush; b[o + 1] = s->color; b[o + 2] = s->size; b[o + 3] = s->mirror;
        b[o + 4] = s->n & 255; b[o + 5] = (s->n >> 8) & 255;
        o += 6;
        for (int i = 0; i < s->n; i++, o += 4) {
            short x = PX[s->start + i], y = PY[s->start + i];
            b[o] = x & 255; b[o + 1] = (x >> 8) & 255; b[o + 2] = y & 255; b[o + 3] = (y >> 8) & 255;
        }
    }
    if (save_file(p, b, o)) dirty = 0;
    else say("Could not save. Is the card locked?", C_RED);
    free(b);
}

void draw_init(void) {
    PX = (short *)malloc(sizeof(short) * MAXP);
    PY = (short *)malloc(sizeof(short) * MAXP);
    scan_pages();
}

int draw_modal(void) { return editing; }

static void open_page(int idx) {
    if (idx < 0) {
        int y, mo, d, h, mi, s;
        plat_date(&y, &mo, &d, &h, &mi, &s);
        snprintf(efile, sizeof efile, "PAGE_%04d%02d%02d_%02d%02d%02d.aed", y, mo, d, h, mi, s);
        ns = nsa = np = 0;
        render_all();
    } else {
        strcpy(efile, PG[idx]);
        if (!load_page(efile)) { say("This drawing could not be read. It is left as it is", C_RED); return; }   /* an empty page would delete it */
    }
    editing = 1;
    drawing = 0;
    start_hold = 0;
    tool_t = now;
}

static void close_page(void) {
    save_page();
    editing = 0;
    int had = nsa > 0;
    scan_pages();
    psel = 0;
    for (int i = 0; i < npg; i++)
        if (!strcmp(PG[i], efile)) psel = i + 1;
    say(had ? "Drawing saved" : "Blank page discarded", had ? C_GREEN : C_AMBER);
}

/* ---------------- browse ---------------- */
void draw_screen(float enter) {
    int total = npg + 1;
    if (loaded != psel) {
        if (psel == 0) { ns = nsa = np = 0; render_all(); }
        else load_page(PG[psel - 1]);
        loaded = psel;
    }
    float lx = 10, lw = 150, ch = 32, gap = 5;
    float target = psel * (ch + gap) - (202 - ch) / 2, maxs = total * (ch + gap) - gap - 202;
    if (target > maxs) target = maxs;
    if (target < 0) target = 0;
    list_scroll = approach(list_scroll, target, 1 / 60.f, 14);
    gfx_clip((int)lx - 4, 38, (int)lw + 14, 206);
    for (int i = 0; i < total; i++) {
        float ap = ease_out((enter - i * 0.04f) * 3.2f);
        float y = 40 + i * (ch + gap) - list_scroll + (1 - ap) * 14;
        if (y > 246 || y + ch < 36) continue;
        gfx_layer(0, 0, ap);
        if (i == psel) panel_sel(lx + 2, y, lw - 4, ch, 8);
        else panel(lx, y, lw - 4, ch);
        if (i == 0) {
            gfx_spr(&I_PALETTE, lx + 9, y + 7, 18, 18, C_PINK);
            gfx_text(F_BODY, lx + 32, y + 15, "New page", C_TEXT, ALIGN_L);
            gfx_text(F_SMALL, lx + 32, y + 27, "blank sketch", C_FAINT, ALIGN_L);
        } else {
            const char *f = PG[i - 1];
            char t[32] = "page";
            if (strlen(f) >= 20) snprintf(t, sizeof t, "%.2s-%.2s  %.2s:%.2s", f + 9, f + 11, f + 14, f + 16);
            gfx_rrect(lx + 7, y + 7, 4, ch - 14, 2, TH->pal[1 + (i % 7)], TH->pal[1 + ((i + 3) % 7)]);
            gfx_text(F_BODY, lx + 18, y + 15, t, C_TEXT, ALIGN_L);
            char sub[32];
            snprintf(sub, sizeof sub, "sketch %d", npg - i + 1);
            gfx_text(F_SMALL, lx + 18, y + 27, sub, C_FAINT, ALIGN_L);
        }
        gfx_layer(0, 0, 1);
    }
    gfx_noclip();
    float a = ease_out(enter * 3 - 0.2f);
    gfx_layer(0, (1 - a) * 10, a);
    float px = 168, py = 40, pw = 302, ph = 202;
    panel(px, py, pw, ph);
    float iw = pw - 16, ih = iw * CANVAS_H / CANVAS_W;
    gfx_canvas_draw(px + 8, py + 8, iw, ih, RGB(255, 255, 255));
    if (TH->light) gfx_rrect_line(px + 8, py + 8, iw, ih, 4, 1, RGBA(27, 21, 48, 90));
    if (psel == 0) {
        for (int k = 0; k < 9; k++)
            gfx_spr_rot(&SPARKLE, px + 30 + k * 30, py + 70 + 14 * sinf(now * 2 + k), 10, 10, now + k, col_alpha(PAL[1 + k % 8], 0.8f));
        gfx_text(F_TITLE, px + pw / 2, py + 98, "Blank page", RGB(27, 21, 48), ALIGN_C);
    }
    if (hold_del > 0) hold_ring(px + pw / 2, py + 80, 26, hold_del / 1.2f, C_RED);
    gfx_layer(0, 0, 1);
}

int draw_input(Input *in) {
    int total = npg + 1;
    if (in->pressed & B_UP) { psel = (psel + total - 1) % total; hold_del = 0; sfx(SFX_MOVE); }
    if (in->pressed & B_DOWN) { psel = (psel + 1) % total; hold_del = 0; sfx(SFX_MOVE); }
    if (in->pressed & B_SQUARE) { sfx(SFX_SELECT); open_page(-1); return 1; }
    if (in->pressed & B_CROSS) { sfx(SFX_SELECT); open_page(psel - 1); return 1; }
    if (psel > 0 && (in->held & B_TRIANGLE)) {
        hold_del += in->dt;
        if (hold_del >= 1.2f) {
            char p[360];
            path_of(PG[psel - 1], p, sizeof p);
            remove(p);
            hold_del = 0;
            scan_pages();
            say("Drawing deleted", C_RED);
        }
        return 1;
    }
    hold_del = 0;
    if (in->pressed & B_CIRCLE) { sfx(SFX_BACK); go_page(PG_HOME); }
    return (in->pressed & B_TRIANGLE) ? 1 : 0;
}

/* ---------------- canvas editor ---------------- */
static void add_point(float x, float y) {
    if (np >= MAXP) { say("The page is full. Start a new one", C_AMBER); drawing = 0; return; }
    Stroke *s = &S[nsa - 1];
    if (s->n >= 65000) { drawing = 0; return; }
    PX[np] = (short)x;
    PY[np] = (short)y;
    np++;
    s->n++;
    float d = 0;
    paint_seg(s, s->n - 1, &d);
    gfx_canvas_touch();
    dirty = 1;
}

void draw_modal_input(Input *in) {
    float dt = in->dt;
    /* cursor: analog with acceleration, d-pad for precision */
    float m = sqrtf(in->ax * in->ax + in->ay * in->ay);
    if (m > 0) { float sp = 30 + 330 * m * m; cx += in->ax / m * sp * dt * m; cy += in->ay / m * sp * dt * m; }
    float dx = 0, dy = 0;
    if (in->held & B_LEFT) dx -= 1;
    if (in->held & B_RIGHT) dx += 1;
    if (in->held & B_UP) dy -= 1;
    if (in->held & B_DOWN) dy += 1;
    if (in->pressed & (B_LEFT | B_RIGHT | B_UP | B_DOWN)) { cx += dx; cy += dy; dpad_acc = -0.25f; }
    else if (dx || dy) { dpad_acc += dt; if (dpad_acc > 0) { cx += dx * 70 * dt; cy += dy * 70 * dt; } }
    if (cx < 0) cx = 0;
    if (cx > CANVAS_W - 1) cx = CANVAS_W - 1;
    if (cy < 0) cy = 0;
    if (cy > CANVAS_H - 1) cy = CANVAS_H - 1;

    if (in->pressed & B_CROSS) {
        if (nsa < MAXS) {
            ns = nsa; /* drop redo history */
            if (nsa > 0) np = S[nsa - 1].start + S[nsa - 1].n;
            else np = 0;
            Stroke *s = &S[nsa++];
            ns = nsa;
            s->brush = brush; s->color = color; s->size = size; s->mirror = mirror; s->start = np; s->n = 0;
            drawing = 1;
            add_point(cx, cy);
        } else say("Too many strokes. Start a new page", C_AMBER);
    } else if (drawing && (in->held & B_CROSS)) {
        Stroke *s = &S[nsa - 1];
        float lx = PX[s->start + s->n - 1], ly = PY[s->start + s->n - 1];
        if (fabsf(cx - lx) >= 1 || fabsf(cy - ly) >= 1) add_point(cx, cy);
    }
    if (in->released & B_CROSS) drawing = 0;

    if (in->pressed & B_TRIANGLE) { color = (color + 1) % 12; tool_t = now; sfx(SFX_MOVE); }
    if (in->pressed & B_SQUARE) { size = (size + 1) % 4; tool_t = now; sfx(SFX_MOVE); }
    if (in->pressed & B_CIRCLE) { brush = (brush + 1) % NBR; tool_t = now; sfx(SFX_MOVE); }
    if (in->pressed & B_SELECT) { mirror ^= 1; say(mirror ? "Mirror on" : "Mirror off", C_PINK); }
    if ((in->pressed & B_LTRIGGER) && nsa > 0 && !drawing) { nsa--; render_all(); dirty = 1; }
    if ((in->pressed & B_RTRIGGER) && nsa < ns && !drawing) {
        nsa++;
        float d = 0;
        for (int i = 0; i < S[nsa - 1].n; i++) paint_seg(&S[nsa - 1], i, &d);
        gfx_canvas_touch();
        dirty = 1;
    }
    if (in->held & B_START) {
        start_hold += dt;
        if (start_hold >= 0.6f) { start_hold = -100; close_page(); }
    } else start_hold = 0;
}

void draw_modal_draw(void) {
    /* canvas */
    gfx_canvas_draw(0, 24, CANVAS_W, CANVAS_H, RGB(255, 255, 255));
    if (mirror) for (int y = 26; y < 246; y += 8) gfx_rect(239.5f, y, 1, 4, RGBA(255, 46, 136, 120));
    /* toolbar */
    gfx_rect(0, 0, SCR_W, 24, TH->light ? RGBA(255, 255, 255, 240) : RGBA(12, 10, 20, 235));
    gfx_rect(0, 23, SCR_W, 1.5f, TH->light ? TH->ink : col_alpha(C_PINK, 0.6f));
    float pop = ease_back((now - tool_t) * 5);
    gfx_spr(BR_ICON[brush], 6, 3, 18 * clamp01(pop), 18 * clamp01(pop), PAL[color == 11 ? 0 : color]);
    gfx_text(F_HEAD, 28, 17, BR_NAME[brush], C_TEXT, ALIGN_L);
    float sx = 104;
    for (int i = 0; i < 4; i++) {
        float r = SIZES[i] / 2 + 1;
        gfx_disc(sx + i * 13, 12, r, i == size ? C_TEXT : col_alpha(C_FAINT, 0.6f));
    }
    for (int i = 0; i < 12; i++) {
        float x = 166 + i * 17, y = 12;
        if (i == color) { gfx_disc(x, y, 8.5f, C_TEXT); gfx_disc(x, y, 7, TH->light ? RGB(255, 255, 255) : RGB(12, 10, 20)); }
        gfx_disc(x, y, i == color ? 5.5f : 5, PAL[i]);
        if (i == 11) gfx_spr(&RING, x - 5.5f, y - 5.5f, 11, 11, RGBA(27, 21, 48, 90));
    }
    gfx_spr(&I_MIRROR, 375, 4, 16, 16, mirror ? C_PINK : col_alpha(C_FAINT, 0.6f));
    char u[24];
    snprintf(u, sizeof u, "%d strokes", nsa);
    gfx_text(F_SMALL, 472, 16, u, C_DIM, ALIGN_R);
    /* cursor */
    float cyy = cy + 24, r = (SIZES[size] / 2 + 0.5f) * (brush == BR_ERASER ? 1.8f : brush == BR_SPRAY ? 3.5f : 1) + 2;
    float pl = 0.5f + 0.5f * sinf(now * 5);
    gfx_spr(&THINRING, cx - r - 1, cyy - r - 1, (r + 1) * 2, (r + 1) * 2, RGBA(255, 255, 255, 220));
    gfx_spr(&THINRING, cx - r, cyy - r, r * 2, r * 2, RGBA(27, 21, 48, 230));
    gfx_disc(cx, cyy, 1.6f + pl * 0.6f, brush == BR_RAINBOW ? hsv(now * 0.5f, 0.9f, 1, 1) : PAL[color]);
    if (drawing) fx_glow(cx, cyy, r * 3, PAL[color], 0.25f);
    /* hint bar */
    gfx_rect(0, 248, SCR_W, 24, TH->light ? RGBA(255, 255, 255, 240) : RGBA(12, 10, 20, 235));
    gfx_rect(0, 248, SCR_W, 1.5f, TH->light ? TH->ink : col_alpha(C_PINK, 0.6f));
    float x = 8, y = 260;
    btn_icon(x + 7, y, &I_CROSS, btn_col(0)); gfx_text(F_SMALL, x + 17, y + 3.5f, "draw", C_DIM, ALIGN_L); x += 50;
    btn_icon(x + 7, y, &I_TRI, btn_col(3)); gfx_text(F_SMALL, x + 17, y + 3.5f, "color", C_DIM, ALIGN_L); x += 52;
    btn_icon(x + 7, y, &I_SQUARE, btn_col(1)); gfx_text(F_SMALL, x + 17, y + 3.5f, "size", C_DIM, ALIGN_L); x += 46;
    btn_icon(x + 7, y, &I_CIRCLE, btn_col(2)); gfx_text(F_SMALL, x + 17, y + 3.5f, "brush", C_DIM, ALIGN_L); x += 54;
    key_cap(x, y, "L"); key_cap(x + 15, y, "R"); gfx_text(F_SMALL, x + 33, y + 3.5f, "undo/redo", C_DIM, ALIGN_L); x += 92;
    key_cap(x, y, "SELECT"); gfx_text(F_SMALL, x + 49, y + 3.5f, "mirror", C_DIM, ALIGN_L); x += 84;
    gfx_text(F_SMALL, 472, y + 3.5f, "hold START done", C_DIM, ALIGN_R);
    if (start_hold > 0.08f) hold_ring(240, 136, 22, start_hold / 0.6f, C_GREEN);
}
