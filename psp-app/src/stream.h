/* The live view's pictures: they come in pieces on live.c's thread, are decoded on their own thread (by the PSP's
 * picture chip when that proves itself, else in software), and the UI thread shows the newest one. All are 480 x 272. */
#pragma once
#include <stdint.h>

void pic_init(void);                          /* at the start of the app: the thread, while there is memory for it */

/* live.c's thread */
void pic_view(int gen);                       /* a view begins (its number, > 0) or has ended (0) */
enum { PIC_WHOLE, PIC_FINE, PIC_PATCH };      /* fine: a sharp still the chip cannot decode; patch: only what changed (novid_patch.py) */
void pic_begin(unsigned number, int kind);
void pic_data(const unsigned char *p, int n);
void pic_end(void);

/* UI thread */
void pic_clear(void);                         /* a new view: forget what is on screen */
int pic_tick(void);                           /* once per frame; 1 = there is a new picture on screen */
int pic_have(void);
void pic_draw(void);
int pic_working(void);                        /* one is being received or decoded (test harness) */
int pic_patches(void);                        /* 1: it is settled who decodes, and there is room to put patches together */
/* pictures shown so far, decoding time of the last, 1 chip / 0 not yet / < 0 software and why (stream.c), not decoded; then: came,
 * given back undecoded, bytes, time of the last one in software and by the chip, how far the two were apart; how many
 * were patches, time to put the last one together, how often a whole one had to be asked for, how many heights of
 * strips the chip has proved itself with (negative: the height it failed with) */
typedef struct { int shown, ms, chip, bad, came, lost, bytes, soft_ms, chip_ms, apart, patches, put_ms, asked, strip; } PicNumbers;
void pic_numbers(PicNumbers *n);

/* the picture chip (jpeg_psp.c): 1 ok, 0 not this one, -1 there is none */
int chip_open(void);
int chip_decode(unsigned char *jpeg, int len, uint32_t *dst, int lines);
