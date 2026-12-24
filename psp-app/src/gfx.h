/* ANY ENGINE - tiny 2D renderer API. Same calls on PSP (GU) and on the host test renderer. */
#pragma once
#include <stdint.h>
#include "atlas.h"

#define SCR_W 480
#define SCR_H 272

/* PSP GE colour layout is 0xAABBGGRR */
#define RGBA(r, g, b, a) ((uint32_t)(((uint32_t)(a) << 24) | ((uint32_t)(b) << 16) | ((uint32_t)(g) << 8) | (uint32_t)(r)))
#define RGB(r, g, b) RGBA(r, g, b, 255)

uint32_t col_alpha(uint32_t c, float a);           /* multiply alpha */
uint32_t col_mix(uint32_t a, uint32_t b, float t); /* lerp colours */

enum { ALIGN_L = 0, ALIGN_C = 1, ALIGN_R = 2 };

void gfx_init(void);
void gfx_begin(uint32_t clear);
void gfx_end(void);                 /* flush, present, wait vblank */
void gfx_additive(int on);          /* additive blending for glows */
void gfx_clip(int x, int y, int w, int h);
void gfx_noclip(void);

/* layer transform: offset + alpha applied to every quad (used for screen transitions) */
void gfx_layer(float ox, float oy, float alpha);
/* base transform that gfx_layer is relative to (screen transitions) */
void gfx_base(float ox, float oy, float alpha);

/* backend hooks */
void gfx_raw_quad(float x0, float y0, float x1, float y1, float u0, float v0, float u1, float v1,
                  uint32_t ctl, uint32_t ctr, uint32_t cbl, uint32_t cbr);
void gfx_raw_clip(int x, int y, int w, int h);
void gfx_raw_tri(const float *x, const float *y, const float *u, const float *v, const uint32_t *c);
void gfx_raw_bind(int tex);

/* textures: the UI atlas (alpha only), the drawing canvas (CPU-painted RGBA, CANVAS_W x CANVAS_H inside
 * 512x256), and v4's generic RGBA textures: TEX_THUMBS (cover / icon cache, 512x512) and TEX_WEB (the
 * live picture of the Toughbook, 512x512, swapped by its pixel pointer; its alpha is ignored). */
enum { TEX_ATLAS = 0, TEX_CANVAS = 1, TEX_THUMBS = 2, TEX_WEB = 3, NTEX = 4 };
#define CANVAS_W 480
#define CANVAS_H 224
#define CANVAS_STRIDE 512
uint32_t *gfx_canvas(void);      /* pixel buffer, 0xAABBGGRR */
void gfx_canvas_touch(void);     /* mark changed so it is re-uploaded */
void gfx_bind(int tex);
void gfx_canvas_draw(float x, float y, float w, float h, uint32_t tint);

/* generic RGBA textures. w/h are powers of two <= 512, the row stride equals w, pixels 0xAABBGGRR,
 * buffers 64-byte aligned (gfx_tex_alloc). Call gfx_tex_touch after the CPU changed pixels. */
uint32_t *gfx_tex_alloc(int w, int h);                     /* aligned, zeroed; NULL when out of memory */
void gfx_tex_set(int tex, uint32_t *pixels, int w, int h);  /* register or swap a texture's buffer */
void gfx_tex_row(int tex, int row);                        /* the buffer's rows are this long, when that is not w */
uint32_t *gfx_tex_pixels(int tex);
void gfx_tex_touch(int tex);
void gfx_tex_draw(int tex, float x, float y, float w, float h, float u0, float v0, float u1, float v1, uint32_t tint);

/* free-form primitives (rotated shapes, lines) */
void gfx_tri(float x0, float y0, float x1, float y1, float x2, float y2, uint32_t c0, uint32_t c1, uint32_t c2);
void gfx_poly4(const float *x, const float *y, const uint32_t *c);     /* untextured convex quad */
void gfx_line(float x0, float y0, float x1, float y1, float w, uint32_t c0, uint32_t c1);
void gfx_spr_rot(const Spr *s, float cx, float cy, float w, float h, float ang, uint32_t c);

/* primitive: axis-aligned textured quad, 4 vertex colours (tl, tr, bl, br) */
void gfx_quad(float x0, float y0, float x1, float y1, float u0, float v0, float u1, float v1,
              uint32_t ctl, uint32_t ctr, uint32_t cbl, uint32_t cbr);

void gfx_rect(float x, float y, float w, float h, uint32_t c);
void gfx_vgrad(float x, float y, float w, float h, uint32_t top, uint32_t bot);
void gfx_hgrad(float x, float y, float w, float h, uint32_t left, uint32_t right);
extern int gfx_cut;                 /* 1: rounded boxes get two cut corners instead (cut-paper looks) */
void gfx_rrect(float x, float y, float w, float h, float r, uint32_t top, uint32_t bot);
void gfx_rrect_line(float x, float y, float w, float h, float r, float t, uint32_t c);
void gfx_spr(const Spr *s, float x, float y, float w, float h, uint32_t c);
void gfx_glow(float cx, float cy, float radius, uint32_t c);
void gfx_disc(float cx, float cy, float radius, uint32_t c);

float gfx_text(const Font *f, float x, float y, const char *s, uint32_t c, int align); /* y = baseline */
float gfx_text_w(const Font *f, const char *s);
/* word-wrapped text; returns lines drawn. ellipsis on last line if it overflows */
int gfx_text_wrap(const Font *f, float x, float y, float w, float lh, int maxlines, const char *s, uint32_t c);
/* single line clipped with "..." to fit width */
void gfx_text_fit(const Font *f, float x, float y, float w, const char *s, uint32_t c);
