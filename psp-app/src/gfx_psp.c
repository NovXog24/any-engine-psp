/* PSP backend: everything is batched textured triangles through the GE (hardware accelerated). */
#include <pspkernel.h>
#include <pspdisplay.h>
#include <pspgu.h>
#include <string.h>
#include <malloc.h>
#include "gfx.h"

typedef struct { float u, v; uint32_t c; float x, y, z; } V;

#define BUF_W 512
#define FB_SIZE (BUF_W * SCR_H * 4)
#define MAXV 24000

static unsigned int __attribute__((aligned(64))) dlist[262144];
static V *vbuf[2];
static int vframe, vcount, vstart;
static uint32_t *tex;

/* RGBA textures: canvas + v4 dynamic ones. `dirty` = CPU wrote pixels since the last upload. */
static struct { uint32_t *px; int w, h, row; volatile int dirty; } T[NTEX];
static int bound = TEX_ATLAS;

uint32_t *gfx_canvas(void) { return T[TEX_CANVAS].px; }
void gfx_canvas_touch(void) { T[TEX_CANVAS].dirty = 1; }

uint32_t *gfx_tex_alloc(int w, int h) {
    uint32_t *p = (uint32_t *)memalign(64, (size_t)w * h * 4);
    if (p) memset(p, 0, (size_t)w * h * 4);
    return p;
}
void gfx_tex_set(int t, uint32_t *px, int w, int h) {
    if (t <= TEX_ATLAS || t >= NTEX) return;
    T[t].px = px; T[t].w = T[t].row = w; T[t].h = h; T[t].dirty = 1;
}
void gfx_tex_row(int t, int row) { if (t > TEX_ATLAS && t < NTEX) T[t].row = row; }
uint32_t *gfx_tex_pixels(int t) { return t > TEX_ATLAS && t < NTEX ? T[t].px : 0; }
void gfx_tex_touch(int t) { if (t > TEX_ATLAS && t < NTEX) T[t].dirty = 1; }

void gfx_init(void) {
    vbuf[0] = (V *)memalign(64, sizeof(V) * MAXV);
    vbuf[1] = (V *)memalign(64, sizeof(V) * MAXV);
    tex = (uint32_t *)memalign(64, ATLAS_W * ATLAS_H * 4);
    uint32_t *canvas = (uint32_t *)memalign(64, CANVAS_STRIDE * 256 * 4);
    memset(canvas, 0xFF, CANVAS_STRIDE * 256 * 4);
    gfx_tex_set(TEX_CANVAS, canvas, CANVAS_STRIDE, 256);
    for (int i = 0; i < ATLAS_W * ATLAS_H; i++) tex[i] = ((uint32_t)atlas_alpha[i] << 24) | 0x00FFFFFF;
    sceKernelDcacheWritebackAll();

    sceGuInit();
    sceGuStart(GU_DIRECT, dlist);
    sceGuDrawBuffer(GU_PSM_8888, (void *)0, BUF_W);
    sceGuDispBuffer(SCR_W, SCR_H, (void *)FB_SIZE, BUF_W);
    sceGuDepthBuffer((void *)(FB_SIZE * 2), BUF_W);
    sceGuOffset(2048 - SCR_W / 2, 2048 - SCR_H / 2);
    sceGuViewport(2048, 2048, SCR_W, SCR_H);
    sceGuScissor(0, 0, SCR_W, SCR_H);
    sceGuEnable(GU_SCISSOR_TEST);
    sceGuDisable(GU_DEPTH_TEST);
    sceGuDisable(GU_CULL_FACE);
    sceGuEnable(GU_TEXTURE_2D);
    sceGuEnable(GU_BLEND);
    sceGuBlendFunc(GU_ADD, GU_SRC_ALPHA, GU_ONE_MINUS_SRC_ALPHA, 0, 0);
    sceGuShadeModel(GU_SMOOTH);
    sceGuTexMode(GU_PSM_8888, 0, 0, 0);
    sceGuTexImage(0, ATLAS_W, ATLAS_H, ATLAS_W, tex);
    sceGuTexFunc(GU_TFX_MODULATE, GU_TCC_RGBA);
    sceGuTexFilter(GU_LINEAR, GU_LINEAR);
    sceGuTexWrap(GU_CLAMP, GU_CLAMP);
    sceGuFinish();
    sceGuSync(0, 0);
    sceDisplayWaitVblankStart();
    sceGuDisplay(GU_TRUE);
}

static void flush(void) {
    int n = vcount - vstart;
    if (n <= 0) return;
    sceKernelDcacheWritebackRange(vbuf[vframe] + vstart, sizeof(V) * n);   /* before the GE may read them */
    sceGuDrawArray(GU_TRIANGLES, GU_TEXTURE_32BITF | GU_COLOR_8888 | GU_VERTEX_32BITF | GU_TRANSFORM_2D, n, 0,
                   vbuf[vframe] + vstart);
    vstart = vcount;
}

void gfx_begin(uint32_t clear) {
    vframe ^= 1;
    vcount = vstart = 0;
    bound = TEX_ATLAS;
    sceGuStart(GU_DIRECT, dlist);
    sceGuTexImage(0, ATLAS_W, ATLAS_H, ATLAS_W, tex);
    sceGuTexFunc(GU_TFX_MODULATE, GU_TCC_RGBA);
    sceGuTexFlush();
    sceGuClearColor(clear);
    sceGuClear(GU_COLOR_BUFFER_BIT);
}

void gfx_end(void) {
    flush();
    sceGuFinish();
    sceGuSync(0, 0);
    sceDisplayWaitVblankStart();
    sceGuSwapBuffers();
}

void gfx_raw_bind(int t) {
    flush();
    bound = t;
    if (t > TEX_ATLAS && t < NTEX && T[t].px) {
        if (T[t].dirty) {
            T[t].dirty = 0;
            /* the data cache is 16 KB: writing all of it back beats walking a 1 MB range */
            if (T[t].w * T[t].h * 4 > 65536) sceKernelDcacheWritebackAll();
            else sceKernelDcacheWritebackRange(T[t].px, T[t].w * T[t].h * 4);
        }
        sceGuTexImage(0, T[t].w, T[t].h, T[t].row, T[t].px);
    } else {
        sceGuTexImage(0, ATLAS_W, ATLAS_H, ATLAS_W, tex);
    }
    sceGuTexFunc(GU_TFX_MODULATE, t == TEX_WEB ? GU_TCC_RGB : GU_TCC_RGBA);
    sceGuTexFlush();
}

void gfx_raw_tri(const float *x, const float *y, const float *u, const float *v, const uint32_t *c) {
    if (vcount + 3 > MAXV) return;
    V *o = vbuf[vframe] + vcount;
    for (int i = 0; i < 3; i++) { V t = {u[i], v[i], c[i], x[i], y[i], 0}; o[i] = t; }
    vcount += 3;
}

void gfx_additive(int on) {
    flush();
    if (on) sceGuBlendFunc(GU_ADD, GU_SRC_ALPHA, GU_FIX, 0, 0xFFFFFFFF);
    else sceGuBlendFunc(GU_ADD, GU_SRC_ALPHA, GU_ONE_MINUS_SRC_ALPHA, 0, 0);
}

void gfx_raw_clip(int x, int y, int w, int h) {
    flush();
    if (x < 0) { w += x; x = 0; }
    if (y < 0) { h += y; y = 0; }
    if (w < 1) w = 1;
    if (h < 1) h = 1;
    sceGuScissor(x, y, w, h); /* this SDK takes width/height (verified by disassembly) */
}

void gfx_noclip(void) {
    flush();
    sceGuScissor(0, 0, SCR_W, SCR_H);
}

void gfx_raw_quad(float x0, float y0, float x1, float y1, float u0, float v0, float u1, float v1,
              uint32_t ctl, uint32_t ctr, uint32_t cbl, uint32_t cbr) {
    if (x1 <= 0 || y1 <= 0 || x0 >= SCR_W || y0 >= SCR_H) return;
    if (vcount + 6 > MAXV) return; /* frame budget exhausted: drop, never overflow */
    V *v = vbuf[vframe] + vcount;
    V a = {u0, v0, ctl, x0, y0, 0}, b = {u1, v0, ctr, x1, y0, 0};
    V c = {u0, v1, cbl, x0, y1, 0}, d = {u1, v1, cbr, x1, y1, 0};
    v[0] = a; v[1] = b; v[2] = c;
    v[3] = b; v[4] = d; v[5] = c;
    vcount += 6;
}
