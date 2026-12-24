/* WHITE SHARDS: the v5 look, drawn from code only (no pictures, nothing traced, nobody else's composition).
 *
 * The rules, all of them here or in theme.c:
 *   ground   one sheet of white paper, folded into flat triangles that breathe a little
 *   select   the triangles around the selected item open like small paper windows and show a colour behind the
 *            sheet; they close again when it changes
 *   accent   one flat colour at a time: a folded corner on the selected plate, a line under the page's name
 *   plates   white cut paper, one corner cut, pen lines that run past the corners. Text only sits on plates
 *   lines    ink strokes are thin triangles (thick to nothing, like a pen flick), 3 vertices each
 * Cost: `host --verts` counts it; the ground stays below 600 vertices. */
#include <string.h>
#include "art5.h"

#define W_ RGB(255, 255, 255)
static const uint32_t HUE_[5] = {RGB(255, 226, 0), RGB(255, 112, 0), RGB(255, 24, 96), RGB(120, 40, 255), RGB(0, 196, 120)};
#define SKY RGB(38, 132, 255)
#define NAVY RGB(24, 34, 120)
static uint32_t hue(int k) { return HUE_[k]; }

static float rnd(int i) {              /* fixed noise 0..1 */
    uint32_t x = (uint32_t)(i + 1) * 2654435761u;
    x ^= x >> 15; x *= 2246822519u; x ^= x >> 13; x *= 3266489917u; x ^= x >> 16;
    return (x & 0xFFFFFF) / 16777216.0f;
}
/* one pen flick: `w` thick at the start, nothing at the end */
static void flick(float x0, float y0, float x1, float y1, float w, uint32_t c) {
    float dx = x1 - x0, dy = y1 - y0, l = sqrtf(dx * dx + dy * dy);
    if (l < 0.5f) return;
    dx *= w * 0.5f / l; dy *= w * 0.5f / l;
    gfx_tri(x0 - dy, y0 + dx, x1, y1, x0 + dy, y0 - dx, c, c, c);
}
static void quad(float x0, float y0, float x1, float y1, float x2, float y2, float x3, float y3, uint32_t c) {
    gfx_tri(x0, y0, x1, y1, x2, y2, c, c, c);
    gfx_tri(x0, y0, x2, y2, x3, y3, c, c, c);
}

/* ------------------------------------------------------------------ what is selected */
static struct { float x, y, w, h; } aim, at;       /* target, on screen */
static int aim_set;

void art_focus(float x, float y, float w, float h) {
    aim.x = x; aim.y = y; aim.w = w; aim.h = h;
    if (!aim_set) { at.x = x; at.y = y; at.w = w; at.h = h; aim_set = 1; }
}

/* a folded corner, top right (x = the plate's right edge): paper behind it, the colour is the sheet's back */
void art_ear(float x, float y, float s, uint32_t c) {
    gfx_tri(x - s, y, x + 0.5f, y - 0.5f, x, y + s, W_, W_, W_);
    gfx_tri(x - s, y, x, y + s, x - s, y + s, c, c, c);
}

/* ------------------------------------------------------------------ the ground: folded paper with windows */
#define GX 8
#define GY 5
#define NTRI (GX * GY * 2)
static float px_[(GX + 1) * (GY + 1)], py_[(GX + 1) * (GY + 1)];   /* the fold points */
static unsigned char tri[NTRI][3];
static float open_[NTRI];                          /* 0 shut .. 1 folded right back */
static unsigned char tip[NTRI];                    /* the corner that lifts; chosen while the window is shut */

static void fold_paper(void) {
    for (int y = 0; y <= GY; y++)
        for (int x = 0; x <= GX; x++) {
            int i = y * (GX + 1) + x;
            float jx = x > 0 && x < GX ? (rnd(i * 3 + 5) - 0.5f) * 38 : 0, jy = y > 0 && y < GY ? (rnd(i * 7 + 2) - 0.5f) * 34 : 0;
            px_[i] = -16 + x * 64.0f + (y & 1 && x > 0 && x < GX ? 20 : 0) + jx;
            py_[i] = -12 + y * 59.2f + jy;
        }
    for (int c = 0; c < GX * GY; c++) {
        int a = c / GX * (GX + 1) + c % GX, b = a + 1, d = a + GX + 1, e = d + 1, k = c / GX & 1;
        const int T[2][3] = {{a, b, k ? e : d}, {k ? a : b, e, d}};
        for (int n = 0; n < 2; n++) for (int m = 0; m < 3; m++) tri[c * 2 + n][m] = (unsigned char)T[n][m];
    }
}

void art_ground(float t) {
    static const uint32_t BACK[5] = {RGB(255, 24, 96), RGB(38, 132, 255), RGB(255, 206, 0), RGB(120, 40, 255), RGB(24, 34, 120)};
    float X[(GX + 1) * (GY + 1)], Y[(GX + 1) * (GY + 1)], H[(GX + 1) * (GY + 1)];
    if (!tri[0][1]) fold_paper();
    float k = 1 - expf(-frame_dt * 13), ko = 1 - expf(-frame_dt * 7);
    at.x += (aim.x - at.x) * k; at.y += (aim.y - at.y) * k;
    at.w += (aim.w - at.w) * k; at.h += (aim.h - at.h) * k;
    float cx = at.x + at.w / 2, cy = at.y + at.h / 2, hw = at.w / 2, hh = at.h / 2;

    for (int i = 0; i < (GX + 1) * (GY + 1); i++) {
        H[i] = rnd(i * 11 + 3) * 2 - 1 + 0.28f * sinf(t * 0.6f + i * 1.7f);
        X[i] = px_[i]; Y[i] = py_[i] + H[i] * 1.5f;
    }
    /* the sheet: every triangle one tone, by the way it leans */
    for (int i = 0; i < NTRI; i++) {
        int a = tri[i][0], b = tri[i][1], c = tri[i][2];
        float ux = X[b] - X[a], uy = Y[b] - Y[a], uh = H[b] - H[a], vx = X[c] - X[a], vy = Y[c] - Y[a], vh = H[c] - H[a], d = ux * vy - uy * vx;
        float sx = (uh * vy - vh * uy) / d, sy = (ux * vh - vx * uh) / d;      /* its slope: light comes from the top left */
        uint32_t c0 = col_mix(W_, RGB(203, 206, 220), clamp01(0.30f + (sx * 0.8f + sy) * 9.0f));
        gfx_tri(X[a], Y[a], X[b], Y[b], X[c], Y[c], c0, c0, c0);
        if (i % 3 == 0) flick(X[a], Y[a], X[b], Y[b], 1.3f, RGBA(18, 17, 26, 70));        /* some folds were creased with a pen */
    }
    /* the windows, first all colours, then all flaps */
    float FX[NTRI], FY[NTRI];
    for (int i = 0; i < NTRI; i++) {
        const unsigned char *q = tri[i];
        float mx = (X[q[0]] + X[q[1]] + X[q[2]]) / 3, my = (Y[q[0]] + Y[q[1]] + Y[q[2]]) / 3;
        float dx = fabsf(mx - cx) - hw, dy = fabsf(my - cy) - hh;
        float d = dx > 0 && dy > 0 ? sqrtf(dx * dx + dy * dy) : dx > dy ? dx : dy;        /* from the item's edge, inside below 0 */
        float want = clamp01(1.25f - fabsf(d - 15) / 34) * (rnd(i * 5 + 1) < 0.22f ? 0 : 0.45f + 0.55f * rnd(i * 13));
        if (open_[i] < 0.02f) {                    /* shut: the corner nearest to the item will lift, so it folds away from it */
            float best = 1e9f;
            for (int m = 0; m < 3; m++) { float ex = X[q[m]] - cx, ey = Y[q[m]] - cy, l = ex * ex + ey * ey; if (l < best) { best = l; tip[i] = (unsigned char)m; } }
        }
        open_[i] += (want - open_[i]) * ko;
        if (open_[i] < 0.02f) continue;
        int c = q[tip[i]], a = q[(tip[i] + 1) % 3], b = q[(tip[i] + 2) % 3];
        float ux = X[b] - X[a], uy = Y[b] - Y[a], s = ((X[c] - X[a]) * ux + (Y[c] - Y[a]) * uy) / (ux * ux + uy * uy);
        float fx = X[a] + ux * s, fy = Y[a] + uy * s, ang = open_[i] * 2.3f + 0.05f * sinf(t * 1.3f + i * 2.1f) * open_[i], co = cosf(ang), si = sinf(ang);
        FX[i] = fx + (X[c] - fx) * co; FY[i] = fy + (Y[c] - fy) * co - si * 9;                /* it stands up towards the eye */
        uint32_t f = BACK[(i * 7 + i / 5) % 5], g = col_mix(f, TH->ink, f == BACK[2] ? 0.14f : 0.3f);
        gfx_tri(X[a], Y[a], X[b], Y[b], X[c], Y[c], g, g, f);
    }
    for (int i = 0; i < NTRI; i++) {
        if (open_[i] < 0.02f) continue;
        int a = tri[i][(tip[i] + 1) % 3], b = tri[i][(tip[i] + 2) % 3];
        float lean = clamp01(open_[i] * 1.5f);
        uint32_t p = col_mix(W_, RGB(226, 228, 238), lean), ink = col_alpha(TH->ink, lean);
        gfx_tri(X[a], Y[a], X[b], Y[b], FX[i], FY[i], p, p, W_);
        flick(X[a], Y[a], FX[i], FY[i], 1.9f, ink);
        flick(X[b], Y[b], FX[i], FY[i], 1.9f, ink);
    }
}

/* ------------------------------------------------------------------ plates */
void art_plate(float x, float y, float w, float h, int sel) {
    float c = h > 40 ? 9 : h > 20 ? 6 : 3, o = h > 40 ? 5 : 3, t = sel ? 2.2f : 1.4f;
    uint32_t p = W_, i = TH->ink;
    gfx_tri(x, y, x + w - c, y, x + w, y + c, p, p, p);
    gfx_tri(x, y, x + w, y + c, x + w, y + h, p, p, p);
    gfx_tri(x, y, x + w, y + h, x, y + h, p, p, p);
    if (sel) gfx_rect(x + 1, y + 1, 5, h - 2, TH->acc_hi);
    gfx_rect(x - o, y - t / 2, w - c + o, t, i);
    gfx_rect(x - t / 2, y - o, t, h + o, i);
    gfx_rect(x - t / 2, y + h - t / 2, w + o, t, i);
    gfx_rect(x + w - t / 2, y + c, t, h - c + o, i);
    gfx_line(x + w - c - 1, y - 0.7f, x + w + 0.7f, y + c + 1, t, i, i);
}

/* ------------------------------------------------------------------ pen drawings */
static uint32_t pen_over;
void art_pen(uint32_t c) { pen_over = c; }      /* the next drawings in this colour (on an ink plate); 0 = the look's own pen again */
static uint32_t pen(void) { return pen_over ? pen_over : TH->light ? TH->ink : TH->text; }
static uint32_t paper(void) { return TH->light ? W_ : TH->panel_b | 0xFF000000u; }

/* strokes on a 24 x 24 grid: x, y pairs; 99 lifts the pen */
static void strokes(const signed char *s, float ox, float oy, float k, float w, uint32_t c) {
    int down = 0;
    float px = 0, py = 0;
    for (; s[0] != 127; ) {
        if (s[0] == 99) { down = 0; s++; continue; }
        float x = ox + s[0] * k, y = oy + s[1] * k;
        if (down) {
            float dx = x - px, dy = y - py, l = sqrtf(dx * dx + dy * dy);
            if (l > 0.1f) { dx *= w * 0.45f / l; dy *= w * 0.45f / l; }
            gfx_line(px - dx, py - dy, x + dx, y + dy, w, c, c);
        }
        px = x; py = y; down = 1;
        s += 2;
    }
}
/* filled corner list (fan) */
static void fill(const signed char *s, float ox, float oy, float k, uint32_t c) {
    for (int i = 2; s[i * 2] != 127; i++)
        gfx_tri(ox + s[0] * k, oy + s[1] * k, ox + s[i * 2 - 2] * k, oy + s[i * 2 - 1] * k, ox + s[i * 2] * k, oy + s[i * 2 + 1] * k, c, c, c);
}
#define END 127
/* SILENCE: a speech plate that holds one quiet line with a single pulse */
static const signed char S_SILENCE[] = {2, 4, 22, 3, 22, 16, 11, 16, 5, 22, 6, 16, 2, 16, 2, 4, 99, 5, 10, 9, 10, 11, 6, 13, 14, 15, 10, 19, 10, END};
static const signed char F_SILENCE[] = {2, 4, 22, 3, 22, 16, 2, 16, END};
static const signed char S_GAMES[] = {5, 7, 19, 7, 23, 12, 22, 19, 18, 19, 15, 15, 9, 15, 6, 19, 2, 19, 1, 12, 5, 7,
                                      99, 7, 9, 7, 13, 99, 5, 11, 9, 11, 99, 15, 9, 18, 13, 99, 18, 9, 15, 13, END};
static const signed char F_GAMES[] = {5, 7, 19, 7, 23, 12, 22, 19, 15, 15, 9, 15, 2, 19, 1, 12, END};
static const signed char S_MUSIC[] = {9, 19, 9, 5, 21, 2, 21, 16, 99, 9, 9, 21, 6, 99, 9, 19, 6, 17, 3, 19, 6, 22, 9, 19, 99, 21, 16, 18, 14, 15, 16, 18, 19, 21, 16, END};
static const signed char F_MUSIC[] = {9, 5, 21, 2, 21, 6, 9, 9, END};
static const signed char S_NOTES[] = {4, 2, 15, 2, 20, 7, 20, 22, 4, 22, 4, 2, 99, 15, 2, 15, 7, 20, 7, 99, 8, 11, 16, 11, 99, 8, 15, 16, 15, 99, 8, 19, 13, 19, END};
static const signed char F_NOTES[] = {4, 2, 15, 2, 20, 7, 20, 22, 4, 22, END};
static const signed char S_DRAW[] = {2, 22, 5, 14, 17, 2, 22, 7, 10, 19, 2, 22, 99, 5, 14, 10, 19, 99, 14, 5, 19, 10, 99, 14, 22, 18, 20, 22, 22, END};
static const signed char F_DRAW[] = {5, 14, 14, 5, 19, 10, 10, 19, END};
static const signed char S_SETUP[] = {2, 5, 22, 5, 99, 2, 12, 22, 12, 99, 2, 19, 22, 19, 99, 14, 2, 18, 2, 18, 8, 14, 8, 14, 2, 99, 5, 9, 9, 9, 9, 15, 5, 15, 5, 9, 99, 12, 16, 16, 16, 16, 22, 12, 22, 12, 16, END};
static const signed char F_SETUP[] = {5, 9, 9, 9, 9, 15, 5, 15, END};
static const signed char S_WEB[] = {12, 1, 20, 5, 23, 12, 20, 19, 12, 23, 4, 19, 1, 12, 4, 5, 12, 1, 7, 12, 12, 23, 17, 12, 12, 1, 99, 1, 12, 23, 12, END};
static const signed char F_WEB[] = {12, 1, 20, 5, 23, 12, 20, 19, 12, 23, 17, 12, END};
static const signed char S_BOOK[] = {4, 4, 20, 4, 20, 15, 4, 15, 4, 4, 99, 4, 15, 1, 21, 23, 21, 20, 15, 99, 9, 18, 15, 18, 99, 9, 4, 9, 2, 15, 2, 15, 4, END};
static const signed char F_BOOK[] = {4, 4, 20, 4, 20, 15, 4, 15, END};
static const signed char S_HOME[] = {1, 12, 12, 2, 23, 12, 99, 5, 9, 5, 22, 19, 22, 19, 9, 99, 10, 22, 10, 15, 14, 15, 14, 22, END};
static const signed char F_HOME[] = {5, 9, 12, 2, 19, 9, 19, 22, 5, 22, END};
static const signed char S_MORE[] = {3, 3, 10, 3, 10, 10, 3, 10, 3, 3, 99, 14, 3, 21, 3, 21, 10, 14, 10, 14, 3, 99, 3, 14, 10, 14, 10, 21, 3, 21, 3, 14, 99, 14, 17, 21, 17, 99, 17, 14, 17, 21, END};
static const signed char F_MORE[] = {3, 3, 10, 3, 10, 10, 3, 10, END};

static const signed char S_FILM[] = {2, 9, 22, 9, 22, 21, 2, 21, 2, 9, 99, 2, 9, 1, 5, 20, 1, 21, 5, 2, 9, 99, 7, 4, 10, 7, 99, 13, 3, 16, 6, 99, 10, 12, 16, 15, 10, 18, 10, 12, END};
static const signed char F_FILM[] = {2, 9, 22, 9, 22, 21, 2, 21, END};
static const signed char S_CLOUD[] = {6, 19, 2, 17, 1, 13, 4, 10, 7, 10, 8, 6, 12, 4, 16, 6, 17, 10, 21, 11, 23, 15, 21, 19, 6, 19, 99, 8, 15, 16, 15, END};
static const signed char F_CLOUD[] = {12, 12, 6, 19, 1, 13, 7, 10, 12, 4, 17, 10, 23, 15, 21, 19, END};

void art_icon(int id, float cx, float cy, float s, float lit) {
    static const signed char *const S[] = {S_SILENCE, S_GAMES, S_MUSIC, S_NOTES, S_DRAW, S_SETUP, S_WEB, S_BOOK, S_HOME, S_MORE, S_FILM, S_CLOUD};
    static const signed char *const F[] = {F_SILENCE, F_GAMES, F_MUSIC, F_NOTES, F_DRAW, F_SETUP, F_WEB, F_BOOK, F_HOME, F_MORE, F_FILM, F_CLOUD};
    static const uint32_t A[] = {RGB(120, 40, 255), RGB(0, 196, 120), RGB(120, 40, 255), RGB(255, 226, 0), RGB(255, 112, 0), RGB(38, 132, 255), RGB(38, 132, 255), RGB(255, 112, 0), RGB(255, 24, 96), RGB(255, 226, 0), RGB(255, 24, 96), RGB(38, 132, 255)};
    float k = s / 24, ox = cx - s / 2, oy = cy - s / 2;
    /* the colour is printed a little off the line work, further when lit */
    fill(F[id], ox + 1.5f + 1.8f * lit, oy + 1.2f + 1.3f * lit, k, col_alpha(A[id], TH->light ? 0.55f + 0.45f * lit : 0.35f + 0.45f * lit));
    strokes(S[id], ox, oy, k, s > 16 ? 1.5f + 0.4f * lit : 1.2f, pen());
}

/* ------------------------------------------------------------------ SILENCE: a line. Lit, it starts to speak */
void art_wave(float x, float y, float w, float h, float lit) {
    enum { N = 26 };
    float py = y, px = x, st = w / N;
    for (int i = 1; i <= N; i++) {
        float u = (float)i / N, env = sinf(3.1416f * u), nx = x + i * st;
        env *= env;
        float v = sinf(u * 21 - now * 5.2f) * 0.62f + sinf(u * 37 + now * 3.1f) * 0.38f;
        float amp = (0.10f + 0.90f * lit) * env * h / 2, ny = y + v * amp;
        /* the colour is printed under the pen, the way the icons do it */
        if (lit > 0.03f) gfx_line(px + 1.5f, py + 2.2f * lit, nx + 1.5f, ny + 2.2f * lit, 2.4f, col_alpha(hue((i * 5 / (N + 1)) % 5), lit), col_alpha(hue((i * 5 / (N + 1)) % 5), lit));
        gfx_line(px, py, nx, ny, 1.5f, pen(), pen());
        px = nx; py = ny;
    }
}

/* ------------------------------------------------------------------ WEB: a globe cut into 80 facets */
static float gv[42][3];
static unsigned char gf[80][3];
static int gnv, gnf;
static int mid(int a, int b) {
    float x = gv[a][0] + gv[b][0], y = gv[a][1] + gv[b][1], z = gv[a][2] + gv[b][2], l = sqrtf(x * x + y * y + z * z);
    x /= l; y /= l; z /= l;
    for (int i = 0; i < gnv; i++) if (fabsf(gv[i][0] - x) + fabsf(gv[i][1] - y) + fabsf(gv[i][2] - z) < 0.01f) return i;
    if (gnv >= 42) return 0;
    gv[gnv][0] = x; gv[gnv][1] = y; gv[gnv][2] = z;
    return gnv++;
}
static void globe_build(void) {
    static const signed char V[12][3] = {{-1, 2, 0}, {1, 2, 0}, {-1, -2, 0}, {1, -2, 0}, {0, -1, 2}, {0, 1, 2}, {0, -1, -2}, {0, 1, -2}, {2, 0, -1}, {2, 0, 1}, {-2, 0, -1}, {-2, 0, 1}};
    static const unsigned char F[20][3] = {{0, 11, 5}, {0, 5, 1}, {0, 1, 7}, {0, 7, 10}, {0, 10, 11}, {1, 5, 9}, {5, 11, 4}, {11, 10, 2}, {10, 7, 6}, {7, 1, 8},
                                           {3, 9, 4}, {3, 4, 2}, {3, 2, 6}, {3, 6, 8}, {3, 8, 9}, {4, 9, 5}, {2, 4, 11}, {6, 2, 10}, {8, 6, 7}, {9, 8, 1}};
    const float g = 1.618034f, l = sqrtf(1 + g * g);
    for (int i = 0; i < 12; i++) for (int k = 0; k < 3; k++) gv[i][k] = (V[i][k] == 2 ? g : V[i][k] == -2 ? -g : V[i][k]) / l;
    gnv = 12;
    for (int f = 0; f < 20; f++) {
        int a = F[f][0], b = F[f][1], c = F[f][2], ab = mid(a, b), bc = mid(b, c), ca = mid(c, a);
        int N[4][3] = {{a, ab, ca}, {b, bc, ab}, {c, ca, bc}, {ab, bc, ca}};
        for (int n = 0; n < 4; n++, gnf++) for (int k = 0; k < 3; k++) gf[gnf][k] = (unsigned char)N[n][k];
    }
}

void art_globe(float cx, float cy, float r, float lit) {
    if (!gnf) globe_build();
    float a = now * 0.35f, ca = cosf(a), sa = sinf(a), P[42][3];
    const float ct = 0.94f, st = 0.34f;                   /* the axis leans, like a desk globe */
    for (int i = 0; i < gnv; i++) {
        float x = gv[i][0] * ca + gv[i][2] * sa, z = -gv[i][0] * sa + gv[i][2] * ca, y = gv[i][1];
        P[i][0] = x * ct - y * st; P[i][1] = x * st + y * ct; P[i][2] = z;
    }
    uint32_t ink = pen();
    for (int f = 0; f < gnf; f++) {
        const float *A = P[gf[f][0]], *B = P[gf[f][1]], *C = P[gf[f][2]];
        float mx = (A[0] + B[0] + C[0]) / 3, my = (A[1] + B[1] + C[1]) / 3, mz = (A[2] + B[2] + C[2]) / 3;
        if (mz < 0.03f) continue;
        /* lit: the facets on the upper right fly off along their own direction */
        float fly = lit * clamp01(0.35f + mx * 0.8f - my * 0.7f) * (2 + 17 * rnd(f) * rnd(f + 90)) * (1 + 0.10f * sinf(now * 1.7f + f));
        float ox = cx + mx * fly, oy = cy + my * fly, k = r * (1 - 0.02f * fly * lit);
        float x0 = ox + A[0] * k, y0 = oy + A[1] * k, x1 = ox + B[0] * k, y1 = oy + B[1] * k, x2 = ox + C[0] * k, y2 = oy + C[1] * k;
        float gx = (x0 + x1 + x2) / 3, gy = (y0 + y1 + y2) / 3, in = 0.90f - 0.05f * lit;
        uint32_t c = f % 7 == 0 ? hue(2) : f % 7 == 1 ? SKY : f % 7 == 2 ? hue(0) : f % 7 == 3 ? paper() : f % 7 == 4 ? hue(3) : f % 7 == 5 ? NAVY : hue(1);
        c = col_mix(paper(), c, f % 7 == 3 ? 0 : 0.10f + 0.90f * lit);
        gfx_tri(x0, y0, x1, y1, x2, y2, ink, ink, ink);
        gfx_tri(gx + (x0 - gx) * in, gy + (y0 - gy) * in, gx + (x1 - gx) * in, gy + (y1 - gy) * in, gx + (x2 - gx) * in, gy + (y2 - gy) * in, c, c, col_mix(c, paper(), 0.35f));
    }
    /* the pen circle around it, drawn twice and never quite closed */
    float s0 = a * 0.3f, c1 = cosf(0.35f), s1 = sinf(0.35f);
    for (int k = 0; k < 2; k++) {
        float R = r * (1.16f + 0.05f * k), x = cosf(s0 + k * 2.1f) * R, y = sinf(s0 + k * 2.1f) * R;
        for (int i = 0; i < 15; i++) {
            float nx = x * c1 - y * s1, ny = x * s1 + y * c1;
            flick(cx + x, cy + y * 0.98f, cx + nx, cy + ny * 0.98f, k ? 0.9f : 1.5f, col_alpha(k ? SKY : ink, 0.75f));
            x = nx; y = ny;
        }
    }
}

/* ------------------------------------------------------------------ TOUGHBOOK: the rugged laptop, open, seen from the front */
void art_toughbook(float cx, float cy, float w, float lit) {
    uint32_t ink = pen(), pa = paper(), bd = TH->light ? RGB(226, 228, 236) : TH->panel_t | 0xFF000000u;
    float u = w / 100;                                    /* 100 units wide, 84 high */
#define X_(v) (cx + ((v) - 50) * u)
#define Y_(v) (cy + ((v) - 42) * u)
#define L_(a, b, c, d, t) gfx_line(X_(a), Y_(b), X_(c), Y_(d), t, ink, ink)
    /* carrying handle, lid, screen */
    quad(X_(34), Y_(0), X_(66), Y_(0), X_(63), Y_(7), X_(37), Y_(7), bd);
    L_(33, 0, 67, 0, 2.2f); L_(34, 0, 37, 7, 1.6f); L_(66, 0, 63, 7, 1.6f);
    quad(X_(11), Y_(5), X_(89), Y_(5), X_(87), Y_(57), X_(13), Y_(57), bd);
    quad(X_(17), Y_(10), X_(83), Y_(10), X_(82), Y_(52), X_(18), Y_(52), pa);
    /* what is on the screen: folded paper too; its windows open when it is selected */
    for (int i = 0; i < 16; i++) {
        int c = i / 2 % 4, r = i / 8, up = i & 1;
        float x0 = 18 + c * 16.0f, y0 = 10.8f + r * 20.5f, x1 = x0 + 16, y1 = y0 + 20.5f;
        float ax = up ? x0 : x1, ay = up ? y0 : y1, bx = up ? x1 : x0, by = up ? y0 : y1, dx = (c + r) & 1 ? x0 : x1, dy = up ? y1 : y0;
        uint32_t f = i % 3 == 1 ? hue((i * 2 + 1) % 5) : i % 3 == 2 ? NAVY : SKY, g = col_mix(pa, ink, 0.04f + 0.16f * rnd(i + 20));
        f = col_mix(g, f, rnd(i * 9 + 4) < 0.35f ? 0 : 0.12f + 0.88f * lit);
        if ((c + r) & 1) { float q = ax; ax = bx; bx = q; }
        gfx_tri(X_(ax), Y_(ay), X_(bx), Y_(by), X_(dx), Y_(dy), f, f, col_mix(f, pa, 0.25f));
        float e = lit * (0.35f + 0.4f * rnd(i * 5)) * (1 + 0.06f * sinf(now * 1.6f + i)), hx = (ax + bx) / 2 + (dx - (ax + bx) / 2) * (1 - 1.5f * e), hy = ay + (dy - ay) * (1 - 1.5f * e);
        if (lit > 0.03f) gfx_tri(X_(ax), Y_(ay), X_(bx), Y_(by), X_(hx), Y_(hy), pa, pa, col_mix(pa, ink, 0.12f));
    }
    L_(8, 5, 92, 5, 1.8f); L_(11, 3, 13, 60, 1.8f); L_(89, 3, 87, 60, 1.8f); L_(12, 57, 88, 57, 1.8f);
    L_(16, 10, 84, 10, 1.1f); L_(17, 9, 18, 53, 1.1f); L_(83, 9, 82, 53, 1.1f); L_(17, 52, 83, 52, 1.1f);
    /* bumpers */
    static const float B[4][2] = {{8, 2}, {84, 2}, {9, 53}, {84, 53}};
    for (int i = 0; i < 4; i++) { gfx_rect(X_(B[i][0]), Y_(B[i][1]), 8 * u, 8 * u, ink); gfx_rect(X_(B[i][0] + 2), Y_(B[i][1] + 2), 4 * u, 4 * u, bd); }
    /* keyboard deck */
    quad(X_(12), Y_(60), X_(88), Y_(60), X_(98), Y_(82), X_(2), Y_(82), bd);
    for (int r = 0; r < 4; r++) {
        float y = 63.5f + r * 3.4f, in = 20 - r * 1.9f;
        for (int k = 0; k < 3; k++) {                     /* three uneven runs of keys per row */
            float a = in + (100 - 2 * in) * (k == 0 ? 0 : k == 1 ? 0.27f + 0.05f * (r & 1) : 0.74f), b = in + (100 - 2 * in) * (k == 0 ? 0.24f + 0.05f * (r & 1) : k == 1 ? 0.71f : 1);
            gfx_rect(X_(a), Y_(y), (b - a) * u, 2.2f * u, r == 2 && k == 1 && lit > 0.5f ? hue(2) : ink);
        }
    }
    quad(X_(41), Y_(77.5f), X_(59), Y_(77.5f), X_(60), Y_(80.8f), X_(40), Y_(80.8f), pa);
    L_(11, 60, 89, 60, 1.4f); L_(12, 59, 1, 84, 1.8f); L_(88, 59, 99, 84, 1.8f); L_(0, 82, 100, 82, 2.4f);
#undef X_
#undef Y_
#undef L_
}

/* ------------------------------------------------------------------ pen lettering */
static const signed char *letter(char ch, int *w) {       /* 6 high; the width is in *w */
    static const signed char A[] = {0, 6, 2, 0, 4, 6, 99, 1, 4, 3, 4, END}, B[] = {0, 0, 3, 0, 4, 1, 3, 3, 0, 3, 99, 3, 3, 4, 5, 3, 6, 0, 6, 0, 0, END},
        E[] = {4, 0, 0, 0, 0, 6, 4, 6, 99, 0, 3, 3, 3, END}, G[] = {4, 1, 3, 0, 1, 0, 0, 1, 0, 5, 1, 6, 4, 6, 4, 3, 2, 3, END},
        H[] = {0, 0, 0, 6, 99, 4, 0, 4, 6, 99, 0, 3, 4, 3, END}, I[] = {0, 0, 0, 6, END}, K[] = {0, 0, 0, 6, 99, 4, 0, 0, 4, 99, 1, 3, 4, 6, END},
        N[] = {0, 6, 0, 0, 4, 6, 4, 0, END}, O[] = {1, 0, 3, 0, 4, 1, 4, 5, 3, 6, 1, 6, 0, 5, 0, 1, 1, 0, END}, T[] = {0, 0, 4, 0, 99, 2, 0, 2, 6, END},
        U[] = {0, 0, 0, 5, 1, 6, 3, 6, 4, 5, 4, 0, END}, W[] = {0, 0, 1, 6, 3, 1, 5, 6, 6, 0, END}, Y[] = {0, 0, 2, 3, 4, 0, 99, 2, 3, 2, 6, END},
        V[] = {0, 0, 2, 6, 4, 0, END}, D[] = {0, 0, 0, 6, 2, 6, 4, 4, 4, 2, 2, 0, 0, 0, END}, R[] = {0, 6, 0, 0, 3, 0, 4, 1, 4, 2, 3, 3, 0, 3, 99, 2, 3, 4, 6, END},
        F[] = {4, 0, 0, 0, 0, 6, 99, 0, 3, 3, 3, END},
        C[] = {4, 1, 3, 0, 1, 0, 0, 1, 0, 5, 1, 6, 3, 6, 4, 5, END}, L[] = {0, 0, 0, 6, 4, 6, END}, M[] = {0, 6, 0, 0, 3, 4, 6, 0, 6, 6, END},
        P[] = {0, 6, 0, 0, 3, 0, 4, 1, 4, 2, 3, 3, 0, 3, END}, S[] = {4, 1, 3, 0, 1, 0, 0, 1, 0, 2, 4, 4, 4, 5, 3, 6, 1, 6, 0, 5, END}, FIVE[] = {4, 0, 0, 0, 0, 3, 3, 3, 4, 4, 4, 5, 3, 6, 0, 6, END}, NONE[] = {END};
    *w = 4;
    switch (ch) {
    case 'A': return A; case 'B': return B; case 'E': return E; case 'G': return G; case 'H': return H; case 'K': return K;
    case 'N': return N; case 'O': return O; case 'T': return T; case 'U': return U; case 'Y': return Y; case 'V': return V; case '5': return FIVE;
    case 'D': return D; case 'F': return F; case 'R': return R;
    case 'C': return C; case 'L': return L; case 'P': return P; case 'S': return S;
    case 'M': *w = 6; return M;
    case 'I': *w = 0; return I;
    case 'W': *w = 6; return W;
    default: *w = 2; return NONE;
    }
}
float art_word_w(float h, const char *s) {
    float x = 0;
    int w;
    for (; *s; s++) { letter(*s, &w); x += (w + 1.7f) * h / 6; }
    return x - 1.7f * h / 6;
}
float art_word(float x, float y, float h, const char *s, uint32_t c) {
    float k = h / 6, x0 = x;
    for (; *s; s++) {
        int w;
        const signed char *g = letter(*s, &w);
        strokes(g, x, y, k, h > 24 ? 3.4f : h * 0.16f, c);
        x += (w + 1.7f) * k;
    }
    return x - 1.7f * k - x0;
}
