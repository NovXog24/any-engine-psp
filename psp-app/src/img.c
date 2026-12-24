/* PNG / JPEG decoding, resampling, the thumbnail texture and the relay cover cache. */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <png.h>
#include <turbojpeg.h>
#include "ui.h"
#include "img.h"
#include "jobs.h"
#include "relay.h"

/* ------------------------------------------------------------------ decoding */
int img_jpeg(const unsigned char *buf, int len, uint32_t *dst, int dst_stride, int maxw, int maxh, int *w, int *h) {
    tjhandle tj = tjInitDecompress();
    if (!tj) return 0;
    int jw, jh, sub, cs, ok = 0;
    if (tjDecompressHeader3(tj, buf, (unsigned long)len, &jw, &jh, &sub, &cs) == 0 && jw > 0 && jh > 0) {
        int nsf = 0;
        tjscalingfactor *sf = tjGetScalingFactors(&nsf);
        int sw = jw, sh = jh;
        if (sw > maxw || sh > maxh) {               /* largest DCT scaling that fits */
            int best = -1;
            for (int i = 0; i < nsf; i++) {
                int tw = TJSCALED(jw, sf[i]), th = TJSCALED(jh, sf[i]);
                if (tw <= maxw && th <= maxh && (best < 0 || tw > TJSCALED(jw, sf[best]))) best = i;
            }
            if (best >= 0) { sw = TJSCALED(jw, sf[best]); sh = TJSCALED(jh, sf[best]); }
        }
        if (sw <= maxw && sh <= maxh &&
            tjDecompress2(tj, buf, (unsigned long)len, (unsigned char *)dst, sw, dst_stride * 4, sh, TJPF_RGBA,
                          TJFLAG_FASTDCT | TJFLAG_FASTUPSAMPLE) == 0) {
            *w = sw; *h = sh; ok = 1;
        }
    }
    tjDestroy(tj);
    return ok;
}

int img_jpeg_size(const unsigned char *buf, int len, int *w, int *h) {
    tjhandle tj = tjInitDecompress();
    if (!tj) return 0;
    int sub, cs, ok = tjDecompressHeader3(tj, buf, (unsigned long)len, w, h, &sub, &cs) == 0 && *w > 0 && *h > 0;
    tjDestroy(tj);
    return ok;
}

uint32_t *img_png(const unsigned char *buf, int len, int *w, int *h) {
    png_image im;
    memset(&im, 0, sizeof im);
    im.version = PNG_IMAGE_VERSION;
    if (!png_image_begin_read_from_memory(&im, buf, (size_t)len)) return NULL;
    if (im.width == 0 || im.height == 0 || im.width > 2048 || im.height > 2048) { png_image_free(&im); return NULL; }
    im.format = PNG_FORMAT_RGBA;                     /* bytes R,G,B,A = 0xAABBGGRR on the PSP */
    uint32_t *out = (uint32_t *)malloc(PNG_IMAGE_SIZE(im));
    if (!out) { png_image_free(&im); return NULL; }
    if (!png_image_finish_read(&im, NULL, out, 0, NULL)) { free(out); png_image_free(&im); return NULL; }
    *w = (int)im.width; *h = (int)im.height;
    return out;
}

uint32_t *img_any(const unsigned char *buf, int len, int *w, int *h) {
    if (len > 8 && !memcmp(buf, "\x89PNG", 4)) return img_png(buf, len, w, h);
    if (len > 4 && buf[0] == 0xFF && buf[1] == 0xD8) {
        tjhandle tj = tjInitDecompress();
        int jw, jh, sub, cs;
        if (!tj) return NULL;
        int okh = tjDecompressHeader3(tj, buf, (unsigned long)len, &jw, &jh, &sub, &cs) == 0;
        tjDestroy(tj);
        if (!okh || jw <= 0 || jh <= 0 || jw > 4096 || jh > 4096) return NULL;
        int mw = jw > 512 ? 512 : jw, mh = jh > 512 ? 512 : jh;   /* covers: DCT-scale big art down */
        uint32_t *out = (uint32_t *)malloc((size_t)jw * jh * 4);
        if (!out) return NULL;
        if (!img_jpeg(buf, len, out, mw, mw, mh, w, h)) { free(out); return NULL; }
        if (*w != mw)                                  /* DCT scaling gave a narrower image: close up the rows */
            for (int y = 1; y < *h; y++) memmove(out + (size_t)y * *w, out + (size_t)y * mw, (size_t)*w * 4);
        return out;
    }
    return NULL;
}

void img_scale(const uint32_t *src, int sw, int sh, int ss, uint32_t *dst, int dw, int dh, int ds) {
    if (dw <= 0 || dh <= 0 || sw <= 0 || sh <= 0) return;
    for (int y = 0; y < dh; y++) {
        int y0 = y * sh / dh, y1 = (y + 1) * sh / dh;
        if (y1 <= y0) y1 = y0 + 1;
        for (int x = 0; x < dw; x++) {
            int x0 = x * sw / dw, x1 = (x + 1) * sw / dw;
            if (x1 <= x0) x1 = x0 + 1;
            uint32_t r = 0, g = 0, b = 0, a = 0, n = 0;
            for (int yy = y0; yy < y1 && yy < sh; yy++)
                for (int xx = x0; xx < x1 && xx < sw; xx++) {
                    uint32_t c = src[yy * ss + xx];
                    uint32_t ca = c >> 24;
                    r += (c & 255) * ca; g += ((c >> 8) & 255) * ca; b += ((c >> 16) & 255) * ca; a += ca; n++;
                }
            uint32_t o = 0;
            if (a) o = (r / a) | ((g / a) << 8) | ((b / a) << 16) | ((a / n) << 24);
            dst[y * ds + x] = o;
        }
    }
}

void img_fit(const uint32_t *src, int sw, int sh, uint32_t *dst, int bw, int bh, int ds, int *ow, int *oh) {
    int w = bw, h = sh * bw / sw;
    if (h > bh) { h = bh; w = sw * bh / sh; }
    if (w < 1) w = 1;
    if (h < 1) h = 1;
    if (w >= sw && h >= sh) { w = sw; h = sh; }       /* never upscale */
    if (w == sw && h == sh) { for (int y = 0; y < h; y++) memcpy(dst + y * ds, src + y * sw, w * 4); }
    else img_scale(src, sw, sh, sw, dst, w, h, ds);
    *ow = w; *oh = h;
}

void img_square(const uint32_t *src, int sw, int sh, uint32_t *dst, int s, int ds) {
    int side = sw < sh ? sw : sh, ox = (sw - side) / 2, oy = (sh - side) / 2;
    img_scale(src + oy * sw + ox, side, side, sw, dst, s, s, ds);
}

/* ------------------------------------------------------------------ thumbnail texture */
typedef struct {
    char key[64];
    char path[200];
    char kind[8], id[40];
    volatile int state;
    int w, h, ticket;
    uint32_t used;
} Slot;
static Slot SL[NSLOTS];
static uint32_t *tex;
static uint32_t frame_no;
static volatile int tex_dirty;
static int fetching;

void thumbs_init(void) {
    if (tex) return;
    tex = gfx_tex_alloc(THUMB_TEX, THUMB_TEX);
    if (tex) gfx_tex_set(TEX_THUMBS, tex, THUMB_TEX, THUMB_TEX);
}

static int slot_x(int s) { return s < NTHUMB ? (s % 8) * 64 : (s - NTHUMB) * 256; }
static int slot_y(int s) { return s < NTHUMB ? (s / 8) * 64 : 384; }
int thumb_cap_w(int s) { return s < NTHUMB ? 64 : 256; }
int thumb_cap_h(int s) { return s < NTHUMB ? 64 : 128; }
uint32_t *thumb_px(int s) { return tex ? tex + slot_y(s) * THUMB_TEX + slot_x(s) : NULL; }
int thumb_state(int s) { return s >= 0 && s < NSLOTS ? AT_GET(SL[s].state) : TH_EMPTY; }

int thumb_find(const char *key) {
    for (int i = 0; i < NSLOTS; i++)
        if (SL[i].key[0] && !strcmp(SL[i].key, key)) { SL[i].used = frame_no; return i; }
    return -1;
}

static void reset_slot(int i, const char *key) {
    memset(&SL[i], 0, sizeof SL[i]);
    str_copy(SL[i].key, sizeof SL[i].key, key);
    SL[i].used = frame_no;
    AT_SET(SL[i].state, TH_LOADING);
}

int thumb_claim(const char *key) {
    thumbs_init();
    if (!tex) return -1;
    int best = -1;
    for (int i = 0; i < NTHUMB; i++) {
        int s = AT_GET(SL[i].state);
        if (s == TH_LOADING || s == TH_FETCHING) continue;        /* a worker / request owns it */
        if (SL[i].used == frame_no && SL[i].key[0]) continue;      /* drawn this very frame */
        if (best < 0 || !SL[i].key[0] || (SL[best].key[0] && SL[i].used < SL[best].used)) best = i;
    }
    if (best >= 0) reset_slot(best, key);
    return best;
}

int thumb_claim_hero(int hero, const char *key) {
    thumbs_init();
    if (!tex || (hero != HERO0 && hero != HERO1)) return -1;
    int s = AT_GET(SL[hero].state);
    if (s == TH_LOADING) return -1;                                /* still being written */
    reset_slot(hero, key);
    return hero;
}

void thumb_publish(int s, int w, int h, int state) {
    SL[s].w = w; SL[s].h = h;
    if (state == TH_READY) AT_SET(tex_dirty, 1);
    AT_SET(SL[s].state, state);
}

int thumb_draw(int s, float x, float y, float w, float h, uint32_t tint) {
    if (s < 0 || s >= NSLOTS || AT_GET(SL[s].state) != TH_READY || SL[s].w <= 0) return 0;
    SL[s].used = frame_no;
    float iw = SL[s].w, ih = SL[s].h, sc = w / iw;
    if (ih * sc > h) sc = h / ih;
    float dw = iw * sc, dh = ih * sc, dx = x + (w - dw) / 2, dy = y + (h - dh) / 2;
    float u0 = slot_x(s) + 0.5f, v0 = slot_y(s) + 0.5f;
    gfx_tex_draw(TEX_THUMBS, dx, dy, dw, dh, u0, v0, u0 + iw - 1, v0 + ih - 1, tint);
    return 1;
}

/* ------------------------------------------------------------------ relay covers */
static void cover_load_job(void *arg) {
    int s = (int)(long)arg;
    const int S = 64, N = S * S * 4;
    long sz = plat_file_size(SL[s].path);
    if (sz != N) { thumb_publish(s, 0, 0, sz < 0 ? TH_FETCH : TH_FAILED); return; }
    FILE *f = fopen(SL[s].path, "rb");
    if (!f) { thumb_publish(s, 0, 0, TH_FETCH); return; }
    uint32_t *dst = thumb_px(s);
    int ok = 1;
    for (int y = 0; y < S && ok; y++) ok = fread(dst + y * THUMB_TEX, 4, S, f) == (size_t)S;
    fclose(f);
    thumb_publish(s, S, S, ok ? TH_READY : TH_FAILED);
}

static char cover_junk[160];   /* /cover answers raw bytes into the file; only ERR text lands here */
static void cover_cb(const RelayResult *r, void *u) {
    int s = (int)(long)u;
    fetching--;
    if (s < 0 || s >= NSLOTS || SL[s].ticket != r->ticket) return;
    SL[s].ticket = 0;
    if (r->ok && r->status == 200) {
        char h[24];
        if (relay_header("x-ae-cover:", h, sizeof h) && !strncmp(h, "placeholder", 11)) {
            remove(SL[s].path);                  /* no real art yet (a game before its first download): */
            AT_SET(SL[s].state, TH_FAILED);      /* draw our own placeholder, ask again next session */
            return;
        }
        AT_SET(SL[s].state, TH_LOADING);
        if (job_post(JQ_IO, cover_load_job, (void *)(long)s) != 0) AT_SET(SL[s].state, TH_FETCH);
    } else if (!r->ok && (!strcmp(r->err, "cancelled") || !strcmp(r->err, "Wi-Fi off") || !strcmp(r->err, "Wi-Fi failed")))
        AT_SET(SL[s].state, TH_FETCH);       /* try again next time the relay is reachable */
    else AT_SET(SL[s].state, TH_FAILED);      /* the relay said no: keep the placeholder */
}

int cover_get(const char *kind, const char *id) {
    char key[64];
    snprintf(key, sizeof key, "c:%s:%s", kind, id);
    int s = thumb_find(key);
    if (s >= 0) return AT_GET(SL[s].state) == TH_READY ? s : -1;
    s = thumb_claim(key);
    if (s < 0) return -1;
    str_copy(SL[s].kind, sizeof SL[s].kind, kind);
    str_copy(SL[s].id, sizeof SL[s].id, id);
    char sid[48];
    safe_name(sid, sizeof sid, id);
    snprintf(SL[s].path, sizeof SL[s].path, "%s/%s_%s_64.rgba", P_COVERS, kind, sid);
    if (job_post(JQ_IO, cover_load_job, (void *)(long)s) != 0) { SL[s].key[0] = 0; AT_SET(SL[s].state, TH_EMPTY); }
    return -1;
}

int covers_busy(void) {
    if (fetching > 0) return 1;
    for (int i = 0; i < NSLOTS; i++) {
        int s = AT_GET(SL[i].state);
        if (s == TH_LOADING) return 1;
        if (s == TH_FETCH && netm_ready()) return 1;
    }
    return 0;
}

void thumbs_frame(void) {
    frame_no++;
    if (AT_GET(tex_dirty)) { AT_SET(tex_dirty, 0); gfx_tex_touch(TEX_THUMBS); }
    if (!netm_ready()) return;
    for (int i = 0; i < NTHUMB && fetching < 2; i++) {
        if (AT_GET(SL[i].state) != TH_FETCH || !SL[i].kind[0]) continue;
        char path[160], eid[96];
        url_encode(eid, sizeof eid, SL[i].id);
        snprintf(path, sizeof path, "/cover?kind=%s&id=%s&size=64", SL[i].kind, eid);
        mkdirs(P_COVERS);
        int t = relay_req(RP_BG, 0, "GET", path, NULL, NULL, 0, cover_junk, sizeof cover_junk, SL[i].path, cover_cb, (void *)(long)i);
        if (t < 0) break;
        SL[i].ticket = t;
        AT_SET(SL[i].state, TH_FETCHING);
        fetching++;
    }
}
