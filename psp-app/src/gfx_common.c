/* Shared drawing helpers built on gfx_quad. */
#include <string.h>
#include <math.h>
#include "gfx.h"

#define CH(c, s) (((c) >> (s)) & 0xFF)

static float B_ox, B_oy, B_a = 1.0f, l_ox, l_oy, l_a = 1.0f;
static float L_ox, L_oy, L_a = 1.0f;
static void recompute(void) { L_ox = B_ox + l_ox; L_oy = B_oy + l_oy; L_a = B_a * l_a; }
void gfx_base(float ox, float oy, float alpha) { B_ox = ox; B_oy = oy; B_a = alpha < 0 ? 0 : alpha; recompute(); }
void gfx_layer(float ox, float oy, float alpha) { l_ox = ox; l_oy = oy; l_a = alpha < 0 ? 0 : alpha; recompute(); }


static uint32_t la(uint32_t c) {
    if (L_a >= 1.0f) return c;
    return (c & 0x00FFFFFF) | ((uint32_t)(CH(c, 24) * L_a + 0.5f) << 24);
}

void gfx_quad(float x0, float y0, float x1, float y1, float u0, float v0, float u1, float v1,
              uint32_t ctl, uint32_t ctr, uint32_t cbl, uint32_t cbr) {
    if (L_a <= 0.003f) return;
    gfx_raw_quad(x0 + L_ox, y0 + L_oy, x1 + L_ox, y1 + L_oy, u0, v0, u1, v1, la(ctl), la(ctr), la(cbl), la(cbr));
}

static int cur_tex = TEX_ATLAS;
void gfx_bind(int t) { if (t != cur_tex) { cur_tex = t; gfx_raw_bind(t); } }

static void tri_uv(float x0, float y0, float x1, float y1, float x2, float y2, float u0, float v0, float u1, float v1,
                   float u2, float v2, uint32_t c0, uint32_t c1, uint32_t c2) {
    if (L_a <= 0.003f) return;
    float X[3] = {x0 + L_ox, x1 + L_ox, x2 + L_ox}, Y[3] = {y0 + L_oy, y1 + L_oy, y2 + L_oy};
    float U[3] = {u0, u1, u2}, V[3] = {v0, v1, v2};
    uint32_t C[3] = {la(c0), la(c1), la(c2)};
    gfx_raw_tri(X, Y, U, V, C);
}

void gfx_tri(float x0, float y0, float x1, float y1, float x2, float y2, uint32_t c0, uint32_t c1, uint32_t c2) {
    float u = WHITE.x + 4, v = WHITE.y + 4;
    tri_uv(x0, y0, x1, y1, x2, y2, u, v, u, v, u, v, c0, c1, c2);
}

void gfx_poly4(const float *x, const float *y, const uint32_t *c) {
    gfx_tri(x[0], y[0], x[1], y[1], x[2], y[2], c[0], c[1], c[2]);
    gfx_tri(x[0], y[0], x[2], y[2], x[3], y[3], c[0], c[2], c[3]);
}

void gfx_line(float x0, float y0, float x1, float y1, float w, uint32_t c0, uint32_t c1) {
    float dx = x1 - x0, dy = y1 - y0, l = sqrtf(dx * dx + dy * dy);
    if (l < 0.01f) return;
    float nx = -dy / l * w * 0.5f, ny = dx / l * w * 0.5f;
    float X[4] = {x0 + nx, x1 + nx, x1 - nx, x0 - nx}, Y[4] = {y0 + ny, y1 + ny, y1 - ny, y0 - ny};
    uint32_t C[4] = {c0, c1, c1, c0};
    gfx_poly4(X, Y, C);
}

void gfx_spr_rot(const Spr *s, float cx, float cy, float w, float h, float a, uint32_t c) {
    float ca = cosf(a), sa = sinf(a), hw = w / 2, hh = h / 2;
    float px[4] = {-hw, hw, hw, -hw}, py[4] = {-hh, -hh, hh, hh};
    float U[4] = {s->x, s->x + s->w, s->x + s->w, s->x}, V[4] = {s->y, s->y, s->y + s->h, s->y + s->h};
    float X[4], Y[4];
    for (int i = 0; i < 4; i++) { X[i] = cx + px[i] * ca - py[i] * sa; Y[i] = cy + px[i] * sa + py[i] * ca; }
    tri_uv(X[0], Y[0], X[1], Y[1], X[2], Y[2], U[0], V[0], U[1], V[1], U[2], V[2], c, c, c);
    tri_uv(X[0], Y[0], X[2], Y[2], X[3], Y[3], U[0], V[0], U[2], V[2], U[3], V[3], c, c, c);
}

void gfx_canvas_draw(float x, float y, float w, float h, uint32_t tint) {
    gfx_bind(TEX_CANVAS);
    gfx_quad(x, y, x + w, y + h, 0, 0, CANVAS_W, CANVAS_H, tint, tint, tint, tint);
    gfx_bind(TEX_ATLAS);
}

void gfx_tex_draw(int tex, float x, float y, float w, float h, float u0, float v0, float u1, float v1, uint32_t tint) {
    if (!gfx_tex_pixels(tex)) return;
    gfx_bind(tex);
    gfx_quad(x, y, x + w, y + h, u0, v0, u1, v1, tint, tint, tint, tint);
    gfx_bind(TEX_ATLAS);
}

void gfx_clip(int x, int y, int w, int h) { gfx_raw_clip(x + (int)L_ox, y + (int)L_oy, w, h); }

uint32_t col_alpha(uint32_t c, float a) {
    if (a < 0) a = 0;
    if (a > 1) a = 1;
    return (c & 0x00FFFFFF) | ((uint32_t)(CH(c, 24) * a + 0.5f) << 24);
}

uint32_t col_mix(uint32_t a, uint32_t b, float t) {
    if (t < 0) t = 0;
    if (t > 1) t = 1;
    uint32_t o = 0;
    for (int s = 0; s < 32; s += 8) {
        float v = CH(a, s) + (CH(b, s) - (float)CH(a, s)) * t;
        o |= ((uint32_t)(v + 0.5f) & 0xFF) << s;
    }
    return o;
}

static void spr_uv(const Spr *s, float *u0, float *v0, float *u1, float *v1) {
    *u0 = s->x; *v0 = s->y; *u1 = s->x + s->w; *v1 = s->y + s->h;
}

void gfx_rect(float x, float y, float w, float h, uint32_t c) { gfx_vgrad(x, y, w, h, c, c); }

void gfx_vgrad(float x, float y, float w, float h, uint32_t top, uint32_t bot) {
    if (w <= 0 || h <= 0) return;
    float u = WHITE.x + 4, v = WHITE.y + 4;
    gfx_quad(x, y, x + w, y + h, u, v, u, v, top, top, bot, bot);
}

void gfx_hgrad(float x, float y, float w, float h, uint32_t l, uint32_t r) {
    if (w <= 0 || h <= 0) return;
    float u = WHITE.x + 4, v = WHITE.y + 4;
    gfx_quad(x, y, x + w, y + h, u, v, u, v, l, r, l, r);
}

void gfx_spr(const Spr *s, float x, float y, float w, float h, uint32_t c) {
    float u0, v0, u1, v1;
    spr_uv(s, &u0, &v0, &u1, &v1);
    gfx_quad(x, y, x + w, y + h, u0, v0, u1, v1, c, c, c, c);
}

void gfx_glow(float cx, float cy, float r, uint32_t c) { gfx_spr(&GLOW, cx - r, cy - r, r * 2, r * 2, c); }
void gfx_disc(float cx, float cy, float r, uint32_t c) { gfx_spr(&DISC, cx - r, cy - r, r * 2, r * 2, c); }

/* cut-paper looks draw every "rounded" box with two cut corners (top right, bottom left) instead */
int gfx_cut;
static float cut_size(float w, float h, float r) {
    float c = r < 7 ? r : 7;
    if (c > h * 0.36f) c = h * 0.36f;
    return h < 14 || w < 2 * c ? 0 : c;
}
static void cut_rect(float x, float y, float w, float h, float r, uint32_t top, uint32_t bot) {
    float c = cut_size(w, h, r);
    if (c <= 0) { gfx_vgrad(x, y, w, h, top, bot); return; }
    uint32_t a = col_mix(top, bot, c / h), b = col_mix(top, bot, 1 - c / h);
    float X = x + w, Y = y + h;
    gfx_vgrad(x, y, w - c, c, top, a);
    gfx_vgrad(x, y + c, w, h - 2 * c, a, b);
    gfx_vgrad(x + c, Y - c, w - c, c, b, bot);
    gfx_tri(X - c, y, X, y + c, X - c, y + c, top, a, a);
    gfx_tri(x, Y - c, x + c, Y - c, x + c, Y, b, b, bot);
}

/* rounded rect: 4 quarter-disc corners + 3 solid bands, vertical gradient */
void gfx_rrect(float x, float y, float w, float h, float r, uint32_t top, uint32_t bot) {
    if (w <= 0 || h <= 0) return;
    if (gfx_cut) { cut_rect(x, y, w, h, r, top, bot); return; }
    if (r > w / 2) r = w / 2;
    if (r > h / 2) r = h / 2;
    uint32_t cm1 = col_mix(top, bot, r / h), cm2 = col_mix(top, bot, 1 - r / h);
    float dx = DISC.x, dy = DISC.y, hs = DISC.w / 2.0f;
    gfx_quad(x, y, x + r, y + r, dx, dy, dx + hs, dy + hs, top, top, cm1, cm1);
    gfx_quad(x + w - r, y, x + w, y + r, dx + hs, dy, dx + 2 * hs, dy + hs, top, top, cm1, cm1);
    gfx_quad(x, y + h - r, x + r, y + h, dx, dy + hs, dx + hs, dy + 2 * hs, cm2, cm2, bot, bot);
    gfx_quad(x + w - r, y + h - r, x + w, y + h, dx + hs, dy + hs, dx + 2 * hs, dy + 2 * hs, cm2, cm2, bot, bot);
    gfx_vgrad(x + r, y, w - 2 * r, r, top, cm1);
    gfx_vgrad(x, y + r, w, h - 2 * r, cm1, cm2);
    gfx_vgrad(x + r, y + h - r, w - 2 * r, r, cm2, bot);
}

/* outline using the ring sprite corners + thin bands */
void gfx_rrect_line(float x, float y, float w, float h, float r, float t, uint32_t c) {
    if (gfx_cut) {
        float k = cut_size(w, h, r), X = x + w, Y = y + h;
        gfx_rect(x, y, w - k, t, c);
        gfx_rect(x + k, Y - t, w - k, t, c);
        gfx_rect(x, y, t, h - k, c);
        gfx_rect(X - t, y + k, t, h - k, c);
        if (k > 0) { gfx_line(X - k, y + t / 2, X - t / 2, y + k, t, c, c); gfx_line(x + t / 2, Y - k, x + k, Y - t / 2, t, c, c); }
        return;
    }
    if (r < 2) r = 2;
    if (r > w / 2) r = w / 2;
    if (r > h / 2) r = h / 2;
    float dx = RING.x, dy = RING.y, hs = RING.w / 2.0f;
    gfx_quad(x, y, x + r, y + r, dx, dy, dx + hs, dy + hs, c, c, c, c);
    gfx_quad(x + w - r, y, x + w, y + r, dx + hs, dy, dx + 2 * hs, dy + hs, c, c, c, c);
    gfx_quad(x, y + h - r, x + r, y + h, dx, dy + hs, dx + hs, dy + 2 * hs, c, c, c, c);
    gfx_quad(x + w - r, y + h - r, x + w, y + h, dx + hs, dy + hs, dx + 2 * hs, dy + 2 * hs, c, c, c, c);
    gfx_rect(x + r, y, w - 2 * r, t, c);
    gfx_rect(x + r, y + h - t, w - 2 * r, t, c);
    gfx_rect(x, y + r, t, h - 2 * r, c);
    gfx_rect(x + w - t, y + r, t, h - 2 * r, c);
}

float gfx_text_w(const Font *f, const char *s) {
    float w = 0;
    for (; *s; s++) {
        int i = (unsigned char)*s - 32;
        if (i < 0 || i >= 95) i = '?' - 32;
        w += f->g[i].adv;
    }
    return w;
}

static float text_n(const Font *f, float x, float y, const char *s, int n, uint32_t c) {
    x = (float)(int)(x + 0.5f);
    y = (float)(int)(y + 0.5f);
    for (int k = 0; k < n && s[k]; k++) {
        int i = (unsigned char)s[k] - 32;
        if (i < 0 || i >= 95) i = '?' - 32;
        const Glyph *g = &f->g[i];
        if (g->w) {
            float gx = (float)(int)(x + g->ox + 0.5f), gy = y + g->oy;
            gfx_quad(gx, gy, gx + g->w, gy + g->h, g->x, g->y, g->x + g->w, g->y + g->h, c, c, c, c);
        }
        x += g->adv;
    }
    return x;
}

float gfx_text(const Font *f, float x, float y, const char *s, uint32_t c, int align) {
    float w = gfx_text_w(f, s);
    if (align == ALIGN_C) x -= w / 2;
    else if (align == ALIGN_R) x -= w;
    return text_n(f, x, y, s, (int)strlen(s), c);
}

void gfx_text_fit(const Font *f, float x, float y, float w, const char *s, uint32_t c) {
    if (gfx_text_w(f, s) <= w) { text_n(f, x, y, s, (int)strlen(s), c); return; }
    float dots = gfx_text_w(f, "..."), acc = 0;
    int n = 0;
    while (s[n]) {
        int i = (unsigned char)s[n] - 32;
        if (i < 0 || i >= 95) i = '?' - 32;
        if (acc + f->g[i].adv + dots > w) break;
        acc += f->g[i].adv;
        n++;
    }
    while (n > 0 && s[n - 1] == ' ') n--;
    float e = text_n(f, x, y, s, n, c);
    text_n(f, e, y, "...", 3, c);
}

int gfx_text_wrap(const Font *f, float x, float y, float w, float lh, int maxlines, const char *s, uint32_t c) {
    int lines = 0;
    while (*s && lines < maxlines) {
        while (*s == ' ') s++;
        /* find the longest run of whole words that fits */
        int best = 0, i = 0;
        float acc = 0;
        while (s[i] && s[i] != '\n') {
            int gi = (unsigned char)s[i] - 32;
            if (gi < 0 || gi >= 95) gi = '?' - 32;
            acc += f->g[gi].adv;
            if (acc > w) break;
            i++;
            if (s[i] == ' ' || s[i] == 0 || s[i] == '\n') best = i;
        }
        int hard = (s[i] == 0 || s[i] == '\n') && acc <= w;
        if (hard) best = i;
        if (best == 0) best = i > 0 ? i : 1; /* single long word */
        if (lines == maxlines - 1 && s[best] && !(s[best] == '\n' && !s[best + 1])) {
            char tmp[256];
            int n = 0;
            while (s[n] && s[n] != '\n' && n < 255) { tmp[n] = s[n]; n++; }
            tmp[n] = 0;
            gfx_text_fit(f, x, y + lines * lh, w, tmp, c);
            if (gfx_text_w(f, tmp) <= w) text_n(f, x + gfx_text_w(f, tmp), y + lines * lh, "...", 3, c);
            return lines + 1;
        }
        text_n(f, x, y + lines * lh, s, best, c);
        lines++;
        s += best;
        if (*s == '\n') s++;
    }
    return lines;
}
