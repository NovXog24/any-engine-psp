/* Looks, live backgrounds and shared widgets.
 * PINK NOIR is version 6's own. WHITE SHARDS (5.0 and 5.1) is drawn by art5.c; the last three are v4's: grid paper, streamers and bubbles (PAPER NEON), teal/coral wireframes (DEEP CORAL), pink/violet night
 * (PINK NOIR). Everything is procedural: a few KB of code instead of image files. */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "ui.h"
#include "art5.h"
#include "relay.h"

static const Theme THEMES[NTHEMES] = {
    {"WHITE SHARDS", 1, 1,             /* text, dim, faint and the five accents are all 4.5:1 or better on white (host --contrast) */
     RGB(247, 247, 250), RGB(255, 255, 255),
     RGB(255, 255, 255), RGB(255, 255, 255), RGBA(18, 17, 26, 60),
     RGB(18, 17, 26), RGBA(18, 17, 26, 255),
     RGB(18, 17, 26), RGB(66, 64, 80), RGB(98, 96, 114),
     RGB(214, 0, 84), RGB(255, 24, 96), RGB(84, 36, 230),
     RGB(0, 122, 70), RGB(164, 84, 0), RGB(206, 16, 38), RGB(0, 92, 200),
     RGB(255, 255, 255),
     {RGB(18, 17, 26), RGB(255, 24, 96), RGB(255, 112, 0), RGB(255, 206, 0), RGB(0, 176, 108), RGB(38, 132, 255),
      RGB(24, 34, 120), RGB(120, 40, 255), RGB(255, 140, 200), RGB(140, 90, 60), RGB(160, 162, 176), RGB(255, 255, 255)}},
    {"PAPER NEON", 1, 0,
     RGB(240, 236, 230), RGB(253, 251, 247),
     RGBA(255, 255, 255, 250), RGBA(250, 247, 255, 250), RGBA(27, 21, 48, 40),
     RGB(27, 21, 48), RGBA(27, 21, 48, 235),
     RGB(27, 21, 48), RGB(84, 76, 110), RGB(112, 105, 134),
     RGB(255, 46, 136), RGB(255, 111, 181), RGB(123, 77, 255),
     RGB(20, 184, 102), RGB(255, 140, 0), RGB(255, 59, 79), RGB(31, 143, 255),
     RGB(255, 255, 255),
     {RGB(27, 21, 48), RGB(255, 46, 136), RGB(255, 122, 26), RGB(255, 212, 0), RGB(47, 211, 107), RGB(18, 194, 233),
      RGB(31, 103, 255), RGB(123, 77, 255), RGB(255, 140, 200), RGB(140, 90, 60), RGB(160, 160, 170), RGB(255, 255, 255)}},
    {"DEEP CORAL", 0, 0,
     RGB(4, 11, 15), RGB(10, 27, 34),
     RGBA(16, 38, 46, 238), RGBA(10, 26, 32, 238), RGBA(120, 230, 230, 38),
     RGB(0, 0, 0), RGBA(0, 0, 0, 0),
     RGB(234, 246, 246), RGB(143, 179, 184), RGB(110, 148, 154),
     RGB(255, 93, 74), RGB(255, 160, 143), RGB(34, 199, 199),
     RGB(61, 220, 151), RGB(255, 181, 71), RGB(255, 93, 108), RGB(110, 176, 255),
     RGB(20, 8, 8),
     {RGB(255, 255, 255), RGB(255, 93, 74), RGB(255, 160, 143), RGB(255, 210, 120), RGB(61, 220, 151), RGB(34, 199, 199),
      RGB(110, 176, 255), RGB(180, 140, 255), RGB(255, 110, 180), RGB(200, 170, 150), RGB(90, 120, 130), RGB(10, 20, 26)}},
    {"PINK NOIR", 0, 0,
     RGB(6, 6, 11), RGB(16, 13, 26),
     RGBA(30, 26, 44, 235), RGBA(19, 16, 30, 235), RGBA(255, 255, 255, 22),
     RGB(0, 0, 0), RGBA(0, 0, 0, 0),
     RGB(246, 240, 250), RGB(160, 150, 182), RGB(142, 133, 166),
     RGB(255, 79, 163), RGB(255, 140, 200), RGB(139, 92, 246),
     RGB(61, 220, 151), RGB(255, 181, 71), RGB(255, 93, 108), RGB(110, 176, 255),
     RGB(20, 8, 24),
     {RGB(255, 255, 255), RGB(255, 79, 163), RGB(255, 140, 200), RGB(255, 200, 90), RGB(61, 220, 151), RGB(90, 220, 255),
      RGB(110, 140, 255), RGB(139, 92, 246), RGB(255, 60, 90), RGB(200, 160, 220), RGB(110, 100, 130), RGB(12, 10, 18)}},
};

const Theme *TH = &THEMES[0];
int theme_idx;
void theme_set(int i) { theme_idx = ((i % NTHEMES) + NTHEMES) % NTHEMES; TH = &THEMES[theme_idx]; gfx_cut = TH->cut; }
/* a status or accent colour used as TEXT: v4's looks need a little help to stay readable */
uint32_t say_col(uint32_t c) { return TH->cut ? c : col_mix(c, TH->text, TH->light ? 0.42f : 0.15f); }
const Theme *theme_get(int i) { return &THEMES[i % NTHEMES]; }

uint32_t hsv(float h, float s, float v, float a) {
    h = h - floorf(h);
    float r, g, b, f = h * 6;
    int i = (int)f;
    f -= i;
    float p = v * (1 - s), q = v * (1 - s * f), t = v * (1 - s * (1 - f));
    switch (i % 6) {
    case 0: r = v; g = t; b = p; break;
    case 1: r = q; g = v; b = p; break;
    case 2: r = p; g = v; b = t; break;
    case 3: r = p; g = q; b = v; break;
    case 4: r = t; g = p; b = v; break;
    default: r = v; g = p; b = q; break;
    }
    return RGBA((int)(r * 255), (int)(g * 255), (int)(b * 255), (int)(a * 255));
}

static float hf(int i) { /* deterministic hash -> [0,1) */
    uint32_t x = (uint32_t)i * 2654435761u;
    x ^= x >> 15; x *= 2246822519u; x ^= x >> 13; x *= 3266489917u; x ^= x >> 16;
    return (x & 0xFFFFFF) / 16777216.0f;
}

/* ================= PAPER NEON ================= */
static const uint32_t BEAM[6] = {RGB(255, 46, 136), RGB(255, 122, 26), RGB(255, 212, 0), RGB(47, 211, 107), RGB(18, 194, 233), RGB(123, 77, 255)};

static void bg_paper(float t) {
    gfx_vgrad(0, 0, SCR_W, SCR_H, C_BG1, C_BG0);
    /* watercolour washes */
    gfx_glow(380 + 60 * cosf(t * 0.21f), 60 + 30 * sinf(t * 0.27f), 190, RGBA(255, 46, 136, 46));
    gfx_glow(90 + 50 * sinf(t * 0.17f), 220 + 20 * cosf(t * 0.19f), 210, RGBA(18, 194, 233, 46));
    gfx_glow(260 + 110 * sinf(t * 0.11f), 140, 150, RGBA(255, 212, 0, 40));
    gfx_glow(470, 250, 130, RGBA(123, 77, 255, 30));
    /* grid paper */
    for (int x = 8; x < SCR_W; x += 16) gfx_rect(x, 0, 1, SCR_H, RGBA(123, 110, 200, 20));
    for (int y = 8; y < SCR_H; y += 16) gfx_rect(0, y, SCR_W, 1, RGBA(123, 110, 200, 20));

    /* three paper streamers that wave across the page, one colour each */
    for (int s = 0; s < 3; s++) {
        uint32_t c = s == 0 ? RGB(18, 194, 233) : s == 1 ? RGB(255, 46, 136) : RGB(123, 77, 255), d = col_mix(c, RGB(27, 21, 48), 0.35f);
        float px = 0, py = 0, pw = 0;
        for (int i = 0; i <= 12; i++) {
            float x = i * 40.0f, u = i * 0.62f + s * 2.1f + t * (0.35f + 0.08f * s);
            float y = 62 + s * 74 + 17 * sinf(u) + 7 * sinf(u * 2.3f + 1), w = 5 + 6 * sinf(u * 1.4f + s);       /* w below 0: the streamer shows its back */
            if (i) {
                float X[4] = {px, x, x, px}, Y[4] = {py - pw, y - w, y + w, py + pw};
                uint32_t a = col_alpha(pw < 0 ? d : c, 0.5f), b = col_alpha(w < 0 ? d : c, 0.5f), C[4] = {a, b, b, a};
                gfx_poly4(X, Y, C);
            }
            px = x; py = y; pw = w;
        }
    }

    /* pop speed-lines */
    for (int i = 0; i < 9; i++) {
        float ang = -0.33f + (hf(i * 7) - 0.5f) * 0.5f;
        float off = fmodf(hf(i * 3) * 600 + t * (8 + 10 * hf(i)), 640) - 80;
        float cx = off, cy = 20 + hf(i * 11) * 230;
        float len = 120 + hf(i * 5) * 220;
        uint32_t c = i % 3 == 0 ? RGBA(27, 21, 48, 110) : col_alpha(BEAM[i % 6], 0.6f);
        gfx_line(cx - cosf(ang) * len / 2, cy - sinf(ang) * len / 2, cx + cosf(ang) * len / 2, cy + sinf(ang) * len / 2,
                 i % 4 == 0 ? 1.6f : 0.9f, col_alpha(c, 0), c);
    }

    /* drifting patches of colour */
    for (int i = 0; i < 3; i++) {
        float cx = 60 + 360 * hf(i * 13) + 25 * sinf(t * 0.3f + i * 2);
        float cy = 40 + 190 * hf(i * 17 + 1) + 18 * cosf(t * 0.23f + i);
        float r = 34 + 14 * hf(i * 19);
        uint32_t c = i == 0 ? RGB(255, 46, 136) : i == 1 ? RGB(18, 194, 233) : RGB(123, 77, 255);
        gfx_spr_rot(&BLOB, cx, cy, r * 2, r * 2, t * 0.15f + i, col_alpha(c, 0.30f));
    }

    /* bubble clusters */
    for (int cl = 0; cl < 3; cl++) {
        float ccx = 80 + cl * 160 + 30 * sinf(t * 0.2f + cl * 2.1f), ccy = 70 + 130 * hf(cl * 41) + 15 * cosf(t * 0.25f + cl);
        for (int k = 0; k < 16; k++) {
            int id = cl * 100 + k;
            float a = hf(id) * 6.283f, d = 6 + 46 * hf(id + 7);
            float bx2 = ccx + cosf(a) * d, by2 = ccy + sinf(a) * d * 0.8f;
            float r = (2.5f + 9 * hf(id + 3) * hf(id + 9)) * (1 + 0.1f * sinf(t * 2.2f + k));
            uint32_t c = col_alpha(BEAM[(k + cl) % 6], 0.75f);
            if (k % 5 == 0) gfx_disc(bx2, by2, r * 0.55f, c);
            else gfx_spr(&THINRING, bx2 - r, by2 - r, r * 2, r * 2, c);
        }
    }

    /* sparkles */
    for (int i = 0; i < 12; i++) {
        float tw = sinf(t * (1.1f + hf(i * 3)) + hf(i) * 6.28f);
        if (tw <= 0) continue;
        float sx = hf(i * 23 + 5) * SCR_W, sy = hf(i * 29 + 2) * SCR_H, sz = (6 + 10 * hf(i * 5)) * tw;
        uint32_t c = i % 3 ? RGBA(27, 21, 48, 200) : col_alpha(BEAM[i % 6], 0.95f);
        gfx_spr_rot(&SPARKLE, sx, sy, sz, sz, tw * 0.3f, c);
    }

    /* lens flare + prismatic ring */
    float fl = 0.5f + 0.5f * sinf(t * 0.4f);
    gfx_glow(410, 58, 40 + 10 * fl, RGBA(255, 255, 255, 220));
    gfx_spr_rot(&THINRING, 410, 58, 54 + 6 * fl, 54 + 6 * fl, 0, hsv(t * 0.08f, 0.7f, 1, 0.55f));

    /* glitch bursts (pixel-sort / datamosh) */
    float period = 4.7f;
    int burst = (int)(t / period);
    float bt = t - burst * period;
    if (bt < 0.32f) {
        for (int b = 0; b < 5; b++) {
            float y = hf(burst * 13 + b) * SCR_H, h = 2 + 9 * hf(burst * 7 + b);
            float sh = (hf(burst * 3 + b) - 0.5f) * 40 * sinf(bt * 30);
            gfx_rect(0, y, SCR_W, h, RGBA(255, 46, 136, 50));
            gfx_rect(sh, y + 1, SCR_W, h * 0.5f, RGBA(18, 194, 233, 60));
            for (int k = 0; k < 10; k++) {
                float bx3 = hf(burst * 101 + b * 13 + k) * SCR_W;
                gfx_rect(bx3 + sh, y, 4 + 10 * hf(k + b), h, col_alpha(BEAM[(k + b) % 6], 0.7f));
            }
        }
    }
}

/* ================= NIGHT (DEEP CORAL / PINK NOIR) ================= */
static void cube(float cx, float cy, float s, float ax, float ay, uint32_t c) {
    static const float V[8][3] = {{-1, -1, -1}, {1, -1, -1}, {1, 1, -1}, {-1, 1, -1}, {-1, -1, 1}, {1, -1, 1}, {1, 1, 1}, {-1, 1, 1}};
    static const int E[12][2] = {{0, 1}, {1, 2}, {2, 3}, {3, 0}, {4, 5}, {5, 6}, {6, 7}, {7, 4}, {0, 4}, {1, 5}, {2, 6}, {3, 7}};
    float px[8], py[8];
    for (int i = 0; i < 8; i++) {
        float x = V[i][0], y = V[i][1], z = V[i][2];
        float x1 = x * cosf(ay) + z * sinf(ay), z1 = -x * sinf(ay) + z * cosf(ay);
        float y1 = y * cosf(ax) - z1 * sinf(ax), z2 = y * sinf(ax) + z1 * cosf(ax);
        float p = 3.5f / (3.5f + z2);
        px[i] = cx + x1 * s * p;
        py[i] = cy + y1 * s * p;
    }
    for (int e = 0; e < 12; e++) gfx_line(px[E[e][0]], py[E[e][0]], px[E[e][1]], py[E[e][1]], 1.0f, c, c);
    for (int i = 0; i < 8; i++) gfx_disc(px[i], py[i], 1.6f, c);
}

static void bg_night(float t) {
    uint32_t a = TH->acc, b = TH->acc2;
    gfx_vgrad(0, 0, SCR_W, SCR_H, C_BG1, C_BG0);
    gfx_additive(1);
    gfx_glow(360 + 70 * cosf(t * 0.21f), 40 + 30 * sinf(t * 0.27f), 210, col_alpha(a, 0.13f));
    gfx_glow(90 + 60 * sinf(t * 0.17f), 230 + 25 * cosf(t * 0.19f), 230, col_alpha(b, 0.15f));
    gfx_glow(250 + 120 * sinf(t * 0.13f), 150, 160, col_alpha(b, 0.06f));
    /* particle swirl */
    for (int r = 0; r < 3; r++) {
        float rad = 60 + r * 38, sp = (r % 2 ? -0.12f : 0.09f) * (1 + r * 0.3f);
        for (int k = 0; k < 36; k++) {
            float ang = k * 6.283f / 36 + t * sp + hf(k + r * 50) * 0.3f;
            float wob = 6 * sinf(t * 0.9f + k * 0.7f + r);
            float x = 240 + cosf(ang) * (rad + wob) * 1.5f, y = 136 + sinf(ang) * (rad + wob) * 0.62f;
            float al = 0.25f + 0.5f * hf(k * 3 + r);
            gfx_disc(x, y, 0.9f + 0.9f * hf(k + r), col_alpha(k % 5 ? b : a, al));
        }
    }
    gfx_additive(0);
    /* coral roots: branching lines with a travelling pulse */
    for (int root = 0; root < 2; root++) {
        float x = root ? 410 : 60, y = SCR_H + 4, ang = -1.57f + (root ? -0.2f : 0.25f);
        for (int s = 0; s < 22; s++) {
            int id = root * 100 + s;
            float len = 10 + 12 * hf(id);
            float nx2 = x + cosf(ang) * len, ny2 = y + sinf(ang) * len;
            float pulse = 0.35f + 0.65f * clamp01(1 - fabsf(fmodf(t * 0.5f, 1.4f) * 22 - s) / 4);
            gfx_line(x, y, nx2, ny2, 1.3f, col_alpha(a, 0.5f * pulse), col_alpha(a, 0.5f * pulse));
            if (s % 4 == 2) { /* side twig */
                float ta = ang + (hf(id + 5) > 0.5f ? 0.9f : -0.9f);
                gfx_line(nx2, ny2, nx2 + cosf(ta) * 14, ny2 + sinf(ta) * 14, 1, col_alpha(a, 0.35f * pulse), col_alpha(a, 0));
            }
            x = nx2; y = ny2;
            ang += (hf(id + 9) - 0.5f) * 0.6f;
        }
    }
    /* hexagons */
    for (int i = 0; i < 7; i++) {
        float hx = 30 + hf(i * 9) * 420 + 10 * sinf(t * 0.3f + i), hy = 30 + hf(i * 15) * 210 + 8 * cosf(t * 0.25f + i);
        float s = 10 + 12 * hf(i * 4);
        gfx_spr_rot(&HEX, hx, hy, s, s, t * 0.2f + i, col_alpha(b, 0.35f));
    }
    /* wireframe cubes */
    cube(400, 70, 18, t * 0.6f, t * 0.8f, col_alpha(b, 0.6f));
    cube(70, 190, 12, t * 0.9f + 1, t * 0.5f, col_alpha(a, 0.55f));
    cube(250, 236, 9, t * 0.4f + 2, -t * 0.7f, col_alpha(b, 0.45f));
    /* sparkles */
    for (int i = 0; i < 10; i++) {
        float tw = sinf(t * (1.2f + hf(i * 3)) + hf(i) * 6.28f);
        if (tw <= 0) continue;
        float sx = hf(i * 23 + 5) * SCR_W, sy = hf(i * 29 + 2) * SCR_H, sz = (5 + 8 * hf(i * 5)) * tw;
        gfx_spr_rot(&SPARKLE, sx, sy, sz, sz, 0, RGBA(255, 255, 255, (int)(200 * tw)));
    }
}

void draw_background(float t) {
    if (TH->cut) art_ground(t);
    else if (TH->light) bg_paper(t);
    else bg_night(t);
}

/* ================= widgets ================= */
const Spr *BTN_SPR[4] = {&I_CROSS, &I_SQUARE, &I_CIRCLE, &I_TRI};

uint32_t btn_col(int b) {
    static const uint32_t L[4] = {RGB(31, 123, 255), RGB(226, 60, 180), RGB(240, 50, 70), RGB(10, 170, 110)};
    static const uint32_t D[4] = {RGB(124, 184, 255), RGB(255, 138, 216), RGB(255, 107, 122), RGB(79, 224, 168)};
    return TH->light ? L[b & 3] : D[b & 3];
}

void fx_glow(float cx, float cy, float r, uint32_t c, float s) {
    if (TH->cut) return;                       /* ink and paper do not glow */
    if (TH->light) {
        gfx_glow(cx, cy, r, col_alpha(c, 0.45f * s));
    } else {
        gfx_additive(1);
        gfx_glow(cx, cy, r, col_alpha(c, s));
        gfx_additive(0);
    }
}

void panel(float x, float y, float w, float h) {
    if (TH->cut) { art_plate(x, y, w, h, 0); return; }
    if (TH->light) {
        gfx_rrect(x + 3, y + 3, w, h, 9, TH->shadow, TH->shadow);
        gfx_rrect(x, y, w, h, 9, TH->ink, TH->ink);
        gfx_rrect(x + 1.5f, y + 1.5f, w - 3, h - 3, 7.5f, C_PANEL_T, C_PANEL_B);
    } else {
        gfx_rrect(x, y + 2, w, h, 9, RGBA(0, 0, 0, 70), RGBA(0, 0, 0, 0));
        gfx_rrect(x, y, w, h, 9, C_PANEL_T, C_PANEL_B);
        gfx_rrect_line(x, y, w, h, 9, 1, C_LINE);
    }
}

void panel_sel(float x, float y, float w, float h, float r) {
    if (TH->cut) { art_focus(x, y, w, h); art_plate(x, y, w, h, 1); return; }
    if (TH->light) {
        gfx_rrect(x + 4, y + 4, w, h, r, TH->acc, TH->acc2);
        gfx_rrect(x, y, w, h, r, TH->ink, TH->ink);
        gfx_rrect(x + 2, y + 2, w - 4, h - 4, r - 2, RGB(255, 255, 255), RGB(255, 246, 251));
    } else {
        fx_glow(x + w / 2, y + h / 2, w / 2, TH->acc, 0.12f);
        gfx_rrect(x, y, w, h, r, col_mix(TH->panel_t, TH->acc, 0.25f), col_mix(TH->panel_b, TH->acc2, 0.18f));
        gfx_rrect_line(x, y, w, h, r, 1, col_alpha(TH->acc_hi, 0.6f));
    }
}

float chip(float x, float y, const char *s, uint32_t c, int align) {
    float w = gfx_text_w(F_SMALL, s) + 20;
    if (align == ALIGN_R) x -= w;
    if (TH->cut) {
        gfx_rrect(x, y, w, 15, 6, c, c);
        gfx_text(F_SMALL, x + w / 2, y + 11, s, RGB(255, 255, 255), ALIGN_C);
    } else if (TH->light) {
        gfx_rrect(x, y, w, 15, 7.5f, TH->ink, TH->ink);
        gfx_rrect(x + 1, y + 1, w - 2, 13, 6.5f, c, col_mix(c, RGB(0, 0, 0), 0.12f));
        gfx_disc(x + 7.5f, y + 7.5f, 2.2f, RGB(255, 255, 255));
        gfx_text(F_SMALL, x + 13, y + 11, s, RGB(255, 255, 255), ALIGN_L);
    } else {
        gfx_rrect(x, y, w, 15, 7.5f, col_alpha(c, 0.22f), col_alpha(c, 0.14f));
        gfx_disc(x + 7.5f, y + 7.5f, 2.2f, c);
        gfx_text(F_SMALL, x + 13, y + 11, s, col_mix(c, C_TEXT, 0.35f), ALIGN_L);
    }
    return w;
}

void label(float x, float y, const char *s) { gfx_text(F_SMALL, x, y, s, C_FAINT, ALIGN_L); }

void plate_text(float x, float y, const char *s, int align) {
    if (!s[0]) return;                                     /* nothing to say: no empty plate */
    float w = gfx_text_w(F_SMALL, s), px = align == ALIGN_R ? x - w : align == ALIGN_C ? x - w / 2 : x;
    if (TH->cut) { gfx_rect(px - 5, y - 11, w + 10, 15, RGB(255, 255, 255)); gfx_rect(px - 8, y + 4, w + 16, 1.2f, TH->ink); }
    gfx_text(F_SMALL, px, y, s, C_DIM, ALIGN_L);
}

void bar(float x, float y, float w, float h, float frac, uint32_t c1, uint32_t c2) {
    if (TH->light) gfx_rrect(x, y, w, h, h / 2, RGBA(27, 21, 48, 30), RGBA(27, 21, 48, 22));
    else gfx_rrect(x, y, w, h, h / 2, RGBA(255, 255, 255, 18), RGBA(255, 255, 255, 12));
    float fw = w * clamp01(frac);
    if (fw > h) {
        gfx_rrect(x, y, fw, h, h / 2, c1, c2);
        fx_glow(x + fw, y + h / 2, h * 2.2f, c2, 0.35f);
    }
}

void orb(float cx, float cy, float r, uint32_t c) {
    float p = 0.5f + 0.5f * sinf(now * 3.2f);
    fx_glow(cx, cy, r * (3.2f + p * 1.4f), c, 0.30f + 0.2f * p);
    gfx_disc(cx, cy, r, c);
    gfx_disc(cx - r * 0.3f, cy - r * 0.3f, r * 0.35f, RGBA(255, 255, 255, 120));
}

void btn_icon(float cx, float cy, const Spr *s, uint32_t c) {
    if (!TH->cut) gfx_disc(cx, cy, 7.5f, TH->light ? RGBA(27, 21, 48, 22) : RGBA(255, 255, 255, 22));
    gfx_spr(s, cx - 6, cy - 6, 12, 12, c);
}

void key_cap(float x, float cy, const char *s) {
    float w = gfx_text_w(F_SMALL, s) + 8;
    if (TH->light) gfx_rrect(x, cy - 6.5f, w, 13, 4, RGBA(27, 21, 48, 230), RGBA(27, 21, 48, 200));
    else gfx_rrect(x, cy - 6.5f, w, 13, 4, RGBA(255, 255, 255, 34), RGBA(255, 255, 255, 18));
    gfx_text(F_SMALL, x + 4, cy + 3.5f, s, TH->light ? RGB(255, 255, 255) : C_TEXT, ALIGN_L);
}

void dpad_icon(float cx, float cy, int lit) {
    uint32_t base = TH->light ? RGBA(27, 21, 48, 60) : RGBA(255, 255, 255, 60), on = C_TEXT;
    gfx_disc(cx, cy, 7.5f, TH->light ? RGBA(27, 21, 48, 18) : RGBA(255, 255, 255, 22));
    gfx_rect(cx - 1.2f, cy - 5, 2.4f, 4, (lit & 1) ? on : base);
    gfx_rect(cx + 1, cy - 1.2f, 4, 2.4f, (lit & 2) ? on : base);
    gfx_rect(cx - 1.2f, cy + 1, 2.4f, 4, (lit & 4) ? on : base);
    gfx_rect(cx - 5, cy - 1.2f, 4, 2.4f, (lit & 8) ? on : base);
}

void hold_ring(float cx, float cy, float r, float frac, uint32_t c) {
    const int N = 28;
    for (int i = 0; i < N; i++) {
        float a = -1.5708f + i * 6.28318f / N;
        int on = (i + 0.5f) / N <= frac;
        gfx_disc(cx + cosf(a) * r, cy + sinf(a) * r, on ? 1.8f : 1.1f, on ? c : col_alpha(C_FAINT, 0.5f));
    }
}

void sheet_bar(const Spr *ic, const char *title, const char *right) {
    if (TH->light) { gfx_rect(0, 0, SCR_W, 24, RGBA(255, 255, 255, TH->cut ? 255 : 225)); gfx_rect(0, 24, SCR_W, 2, TH->ink); }
    else { gfx_rect(0, 0, SCR_W, 24, RGBA(0, 0, 0, 120)); gfx_hgrad(0, 24, SCR_W, 1, col_alpha(C_PINK, 0.6f), col_alpha(C_VIOLET, 0.6f)); }
    if (ic) gfx_spr(ic, 6, 4, 16, 16, C_TEXT);
    gfx_text(F_HEAD, 28, 17, title, C_TEXT, ALIGN_L);
    if (TH->cut) { float x = 36 + gfx_text_w(F_HEAD, title); gfx_tri(x, 24, x + 24, 24, x, 6, C_PINK2, C_PINK2, C_PINK2); }
    if (right) gfx_text(F_SMALL, 472, 16, right, C_DIM, ALIGN_R);
}

void over_bar(float y, float h, int top) {
    gfx_rect(0, y, SCR_W, h, TH->light ? RGBA(255, 255, 255, 246) : RGBA(8, 7, 14, 226));
    gfx_rect(0, top ? y + h : y - 1.5f, SCR_W, 1.5f, TH->light ? TH->ink : col_alpha(C_PINK, 0.7f));
}

/* quiet ground for small text that would sit on the drawing (the keyboard) */
void calm(float x, float y, float w, float h) {
    if (TH->light) gfx_rect(x, y, w, h, TH->cut ? RGBA(252, 252, 254, 240) : RGBA(255, 255, 255, 190));
}

void field_box(float x, float y, float w, float h, int focus) {
    if (TH->light) {
        gfx_rrect(x, y, w, h, 6, focus ? C_PINK : TH->ink, focus ? C_PINK : TH->ink);
        gfx_rrect(x + 1, y + 1, w - 2, h - 2, TH->cut ? 6 : 5, RGB(255, 255, 255), RGB(250, 250, 253));
    } else {
        gfx_rrect(x, y, w, h, 6, RGBA(0, 0, 0, 110), RGBA(0, 0, 0, 80));
        gfx_rrect_line(x, y, w, h, 6, 1, focus ? C_PINK : RGBA(255, 255, 255, 70));
    }
}

/* the same honest text as HOME's line, for the screens that cannot work without the connection */
void net_card(float x, float y, float w, float h) {
    NetDiag d;
    netm_diag(&d);
    uint32_t c = d.level == 3 ? C_RED : d.level == 2 ? C_AMBER : d.level == 1 ? C_BLUE : C_GREEN;
    panel(x, y, w, h);
    float cy = y + 34;
    if (d.level == 1) spinner(x + w / 2, cy, 10, c);
    else gfx_spr(d.level ? &I_ALERT : &I_WIFI, x + w / 2 - 13, cy - 13, 26, 26, c);
    int st[3], ln[3], n = text_wrap(F_HEAD, d.what, (int)strlen(d.what), w - 24, st, ln, 3);
    float ty = cy + 34;
    char l[200];
    for (int i = 0; i < n && i < 2; i++, ty += 17) { str_copy(l, ln[i] < 199 ? ln[i] + 1 : 200, d.what + st[i]); gfx_text(F_HEAD, x + w / 2, ty, l, C_TEXT, ALIGN_C); }
    n = text_wrap(F_SMALL, d.todo, (int)strlen(d.todo), w - 30, st, ln, 3);
    for (int i = 0; i < n && i < 3; i++, ty += 13) { str_copy(l, ln[i] < 199 ? ln[i] + 1 : 200, d.todo + st[i]); gfx_text(F_SMALL, x + w / 2, ty + 2, l, C_DIM, ALIGN_C); }
    if (netm_retry_in()) { snprintf(l, sizeof l, "next try in %d s", netm_retry_in()); gfx_text(F_SMALL, x + w / 2, y + h - 10, l, c, ALIGN_C); }
}

/* ================= v4 widgets ================= */
void spinner(float cx, float cy, float r, uint32_t c) {
    for (int i = 0; i < 8; i++) {
        float a = now * 5.0f - i * 0.55f;
        float k = 1 - i / 8.0f;
        gfx_disc(cx + cosf(a) * r, cy + sinf(a) * r, 0.6f + 1.6f * k, col_alpha(c, 0.15f + 0.85f * k));
    }
}

float seg_tabs(float x, float y, const char *const *names, int n, int sel, float *anim) {
    float w[8], tot = 0;
    for (int i = 0; i < n && i < 8; i++) { w[i] = gfx_text_w(F_SMALL, names[i]) + 22; tot += w[i]; }
    float h = 17;
    if (TH->light) { gfx_rrect(x, y, tot + 4, h + 4, (h + 4) / 2, TH->ink, TH->ink); gfx_rrect(x + 1.5f, y + 1.5f, tot + 1, h + 1, (h + 1) / 2, RGB(255, 255, 255), RGB(246, 243, 252)); }
    else gfx_rrect(x, y, tot + 4, h + 4, (h + 4) / 2, RGBA(0, 0, 0, 80), RGBA(0, 0, 0, 50));
    float sx = x + 2;
    for (int i = 0; i < sel; i++) sx += w[i];
    if (*anim < 0) *anim = sx;
    *anim = approach(*anim, sx, 1 / 60.f, 18);
    float sw = w[sel < n ? sel : 0];
    gfx_rrect(*anim, y + 2, sw, h, h / 2, C_PINK, C_VIOLET);
    float cx = x + 2;
    for (int i = 0; i < n && i < 8; i++) {
        float d = fabsf(*anim - cx);
        uint32_t on = RGB(255, 255, 255), off = C_DIM;
        gfx_text(F_SMALL, cx + w[i] / 2, y + 14.5f, names[i], col_mix(on, off, clamp01(d / 24)), ALIGN_C);
        cx += w[i];
    }
    return tot + 4;
}

void scroll_thumb(float x, float y, float h, float view, float content, float pos) {
    if (content <= view + 1) return;
    uint32_t tr = TH->light ? RGBA(27, 21, 48, 30) : RGBA(255, 255, 255, 20);
    gfx_rrect(x, y, 3, h, 1.5f, tr, tr);
    float th = h * view / content;
    if (th < 14) th = 14;
    float ty = y + (h - th) * clamp01(pos / (content - view));
    gfx_rrect(x, ty, 3, th, 1.5f, C_PINK, C_VIOLET);
}

void cover_placeholder(float x, float y, float s, const char *seed, const Spr *ic) {
    uint32_t hsh = 2166136261u;
    for (const char *p = seed; *p; p++) hsh = (hsh ^ (unsigned char)*p) * 16777619u;
    uint32_t c1 = TH->pal[1 + hsh % 8], c2 = TH->pal[1 + (hsh / 8) % 8];
    float r = s * 0.14f;
    if (TH->light) gfx_rrect(x + 2, y + 2, s, s, r, TH->ink, TH->ink);
    gfx_rrect(x, y, s, s, r, c1, col_mix(c2, RGB(0, 0, 0), 0.25f));
    gfx_spr(&BLOB, x + s * 0.1f, y + s * 0.05f, s * 0.6f, s * 0.6f, RGBA(255, 255, 255, 40));
    if (ic) gfx_spr(ic, x + s * 0.3f, y + s * 0.3f, s * 0.4f, s * 0.4f, RGBA(255, 255, 255, 210));
}

void message_card(float x, float y, float w, float h, const Spr *ic, uint32_t c, const char *title, const char *body) {
    panel(x, y, w, h);
    float cy = y + h / 2 - 22;
    fx_glow(x + w / 2, cy, 46, c, 0.25f);
    if (TH->cut) gfx_rect(x + w / 2 - 25, cy + 16, 50, 3, c);
    else gfx_disc(x + w / 2, cy, 19, col_alpha(c, TH->light ? 0.18f : 0.22f));
    if (ic) gfx_spr(ic, x + w / 2 - 13, cy - 14, 26, 26, c);
    gfx_text(F_HEAD, x + w / 2, cy + 38, title, C_TEXT, ALIGN_C);
    if (body) {
        /* centred wrapped body: up to 3 lines */
        int st[4], ln[4];
        int n = text_wrap(F_SMALL, body, (int)strlen(body), w - 30, st, ln, 4);
        for (int i = 0; i < n && i < 3; i++) {
            char line[160];
            int L = ln[i] < 159 ? ln[i] : 159;
            memcpy(line, body + st[i], L);
            line[L] = 0;
            gfx_text(F_SMALL, x + w / 2, cy + 56 + i * 13, line, C_DIM, ALIGN_C);
        }
    }
}

float hint_btn(float x, float cy, int b, const char *txt) {
    btn_icon(x + 7, cy, BTN_SPR[b], btn_col(b));
    gfx_text(F_SMALL, x + 17, cy + 3.5f, txt, C_DIM, ALIGN_L);
    return x + 22 + gfx_text_w(F_SMALL, txt) + 6;
}

float hint_key(float x, float cy, const char *key, const char *txt) {
    key_cap(x, cy, key);
    float kx = x + gfx_text_w(F_SMALL, key) + 12;
    gfx_text(F_SMALL, kx, cy + 3.5f, txt, C_DIM, ALIGN_L);
    return kx + gfx_text_w(F_SMALL, txt) + 9;
}

void eq_bars(float x, float y, float w, float h, float level, int playing, uint32_t c) {
    const int N = 5;
    float bw = w / (N * 1.6f);
    for (int i = 0; i < N; i++) {
        float ph = now * (5.1f + i * 1.7f) + i * 1.3f;
        float v = playing ? clamp01(0.25f + level * (0.55f + 0.45f * sinf(ph)) ) : 0.15f;
        float bh = h * v;
        gfx_rrect(x + i * bw * 1.6f, y + h - bh, bw, bh, bw / 2, c, col_alpha(c, 0.6f));
    }
}

/* ================= files ================= */
static int write_all(const char *path, const void *data, int len) {
    FILE *f = fopen(path, "wb");
    if (!f) return 0;
    int ok = (int)fwrite(data, 1, len, f) == len;
    return fclose(f) == 0 && ok;
}

/* `path`.tmp is the only whole copy, `data` is its text: back to its place, by its name or else copied (then the .tmp
 * stays). 0: the card takes neither. Then `path` is not there: that is how save_file knows the .tmp is all there is. */
int put_back(const char *path, const void *data, int len) {
    char tmp[320];
    snprintf(tmp, sizeof tmp, "%s.tmp", path);
    if (plat_rename(tmp, path) == 0 || write_all(path, data, len)) return 1;
    remove(path);
    return 0;
}

/* at every moment `path` or `path`.tmp is whole, also on a card that cannot rename */
int save_file(const char *path, const void *data, int len) {
    char tmp[320], *b;
    int n = 0;
    snprintf(tmp, sizeof tmp, "%s.tmp", path);
    if (plat_file_size(path) < 0 && (b = load_file(tmp, &n))) {     /* never write over the only copy */
        int ok = put_back(path, b, n);
        free(b);
        if (!ok) return 0;
    }
    if (!write_all(tmp, data, len)) { remove(tmp); return 0; }
    if (!put_back(path, data, len)) return 0;
    remove(tmp);                               /* only there when it was copied */
    return 1;
}

char *load_file(const char *path, int *len) {
    FILE *f = fopen(path, "rb");
    if (!f) return 0;
    fseek(f, 0, SEEK_END);
    long n = ftell(f);
    fseek(f, 0, SEEK_SET);
    if (n < 0 || n > 4 * 1024 * 1024) { fclose(f); return 0; }
    char *b = (char *)malloc(n + 1);
    if (!b) { fclose(f); return 0; }
    long got = (long)fread(b, 1, n, f);
    fclose(f);
    if (got != n) { free(b); return 0; }       /* half a file must not look like the whole one */
    b[n] = 0;
    if (len) *len = (int)n;
    return b;
}
