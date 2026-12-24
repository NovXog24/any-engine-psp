/* Image decoding (libturbojpeg, libpng) and the thumbnail cache texture.
 *
 * TEX_THUMBS is one 512x512 RGBA texture: 48 slots of 64x64 (covers, game icons) in the top 384 rows,
 * and two 256x128 "hero" slots underneath (the selected game's full-size ICON0, the playing track).
 * Slots are filled by the JQ_IO worker and become drawable when their state turns TH_READY. */
#pragma once
#include <stdint.h>

int img_jpeg(const unsigned char *buf, int len, uint32_t *dst, int dst_stride, int maxw, int maxh, int *w, int *h);
int img_jpeg_size(const unsigned char *buf, int len, int *w, int *h);   /* header only; 1 ok */
uint32_t *img_png(const unsigned char *buf, int len, int *w, int *h);    /* malloc'd RGBA or NULL */
uint32_t *img_any(const unsigned char *buf, int len, int *w, int *h);    /* JPEG or PNG, malloc'd */
/* area-average resample src (sw x sh, row stride sstride) into dst (dw x dh, stride dstride) */
void img_scale(const uint32_t *src, int sw, int sh, int sstride, uint32_t *dst, int dw, int dh, int dstride);
/* scale to fit a box keeping the aspect ratio; returns the size used */
void img_fit(const uint32_t *src, int sw, int sh, uint32_t *dst, int box_w, int box_h, int dstride, int *ow, int *oh);
/* centre-crop to a square and scale to s x s */
void img_square(const uint32_t *src, int sw, int sh, uint32_t *dst, int s, int dstride);

#define THUMB_TEX 512
#define NTHUMB 48
#define HERO0 48
#define HERO1 49
#define NSLOTS 50
enum { TH_EMPTY, TH_LOADING, TH_FETCH, TH_FETCHING, TH_READY, TH_FAILED };

void thumbs_init(void);
void thumbs_frame(void);                        /* UI thread, once per frame */
int thumb_find(const char *key);                /* slot or -1 (marks it used) */
int thumb_claim(const char *key);               /* LRU slot for a new key (state TH_LOADING) */
int thumb_claim_hero(int hero, const char *key);
uint32_t *thumb_px(int slot);                   /* top-left pixel, row stride THUMB_TEX */
int thumb_cap_w(int slot), thumb_cap_h(int slot);
void thumb_publish(int slot, int w, int h, int state);   /* worker: pixels written -> TH_READY / TH_FAILED */
int thumb_state(int slot);
/* draw the slot's picture fitted (aspect kept) into the box; returns 1 if something was drawn */
int thumb_draw(int slot, float x, float y, float w, float h, uint32_t tint);

/* relay covers: COVERS/<kind>_<id>_64.rgba on the card, fetched with GET /cover when missing.
 * Returns a TH_READY slot or -1 (still loading / fetching / no art: draw a placeholder). */
int cover_get(const char *kind, const char *id);
int covers_busy(void);
