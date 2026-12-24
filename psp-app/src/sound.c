#include <string.h>
#include "sound.h"
#include "jobs.h"
#include "plat.h"
#include "voice.h"

#define SN 32768                                  /* frames in the ring, a power of two */
static short ring[SN][2];
static volatile unsigned wr, rd;                  /* free running; only the live thread writes wr, only the sound card's rd */
static volatile int rate = 22050, on, mute, level, gaps, flush;

const short IMA_STEP[89] = {
    7, 8, 9, 10, 11, 12, 13, 14, 16, 17, 19, 21, 23, 25, 28, 31, 34, 37, 41, 45, 50, 55, 60, 66, 73, 80, 88, 97, 107, 118, 130,
    143, 157, 173, 190, 209, 230, 253, 279, 307, 337, 371, 408, 449, 494, 544, 598, 658, 724, 796, 876, 963, 1060, 1166, 1282, 1411,
    1552, 1707, 1878, 2066, 2272, 2499, 2749, 3024, 3327, 3660, 4026, 4428, 4871, 5358, 5894, 6484, 7132, 7845, 8630, 9493, 10442,
    11487, 12635, 13899, 15289, 16818, 18500, 20350, 22385, 24623, 27086, 29794, 32767};
const signed char IMA_MOVE[8] = {-1, -1, -1, -1, 2, 4, 6, 8};

typedef struct { int v, i; } Ima;
static int ima(Ima *s, int c) {
    int step = IMA_STEP[s->i], d = step >> 3;
    if (c & 4) d += step;
    if (c & 2) d += step >> 1;
    if (c & 1) d += step >> 2;
    s->v += c & 8 ? -d : d;
    if (s->v > 32767) s->v = 32767;
    if (s->v < -32768) s->v = -32768;
    s->i += IMA_MOVE[c & 7];
    if (s->i < 0) s->i = 0;
    if (s->i > 88) s->i = 88;
    return s->v;
}

void snd_open(void) { AT_SET(flush, 1); gaps = 0; AT_SET(on, 1); }
void snd_close(void) { AT_SET(on, 0); }
int snd_on(void) { return AT_GET(on); }
void snd_mute(int m) { mute = m; }
int snd_muted(void) { return mute; }
int snd_level(void) { return level; }
void snd_numbers(int *ms, int *g) { *ms = (int)((AT_GET(wr) - AT_GET(rd)) * 1000 / rate); *g = gaps; }

/* head: rate / 100 (2 bytes), channels, layout, samples a channel (2 bytes) */
void snd_feed(const unsigned char *b, int n) {
    if (n < 6) return;
    int hz = (b[0] | b[1] << 8) * 100, ch = b[2], lay = b[3], cnt = b[4] | b[5] << 8;
    if (hz == 22000) hz = 22050;
    b += 6; n -= 6;
    if (hz < 8000 || hz > 48000 || ch < 1 || ch > 2 || cnt < 2 || cnt > 4096) return;
    if (lay == 0 ? n < ch * (4 + cnt / 2) : n < ch * (4 + (cnt - 1) / 2)) return;
    if (hz != rate) { rate = hz; AT_SET(flush, 1); }
    unsigned w = wr;
    if (w - AT_GET(rd) + cnt > SN - 8) return;       /* full: the player skips ahead by itself, this block is lost */
    for (int c = 0; c < ch; c++) {
        Ima s;
        int k = 0;
        if (lay == 0) {                              /* the computer's sound: all heads, then one channel after the other */
            const unsigned char *p = b + c * 4;
            s.v = (short)(p[0] | p[1] << 8);
            s.i = p[2] > 88 ? 88 : p[2];
            for (p = b + ch * 4 + c * (cnt / 2); k < cnt; p++) { ring[(w + k++) % SN][c] = ima(&s, *p >> 4); if (k < cnt) ring[(w + k++) % SN][c] = ima(&s, *p & 15); }
        } else {                                     /* films, as ffmpeg packs them: four bytes of each channel in turn */
            const unsigned char *p = b + c * 4, *q = b + ch * 4 + c * 4;
            s.v = (short)(p[0] | p[1] << 8);
            s.i = p[2] > 88 ? 88 : p[2];
            ring[(w + k++) % SN][c] = s.v;
            for (; k < cnt; q += ch * 4) for (int i = 0; i < 4 && k < cnt; i++) { ring[(w + k++) % SN][c] = ima(&s, q[i] & 15); if (k < cnt) ring[(w + k++) % SN][c] = ima(&s, q[i] >> 4); }
        }
    }
    if (ch == 1) for (int k = 0; k < cnt; k++) ring[(w + k) % SN][1] = ring[(w + k) % SN][0];
    AT_SET(wr, w + cnt);
}

int snd_pull(short *out, int frames) {
    static int playing, aim = 130;                   /* ms that are kept in hand */
    static unsigned frac, fade;                      /* 16 bits of a frame; 0..256 */
    unsigned r = rd;
    if (AT_GET(flush)) { AT_SET(flush, 0); r = AT_GET(wr); AT_SET(rd, r); playing = 0; aim = 130; }
    int hz = rate, ms = (int)((AT_GET(wr) - r) * 1000 / hz), n = 0, peak = 0;
    if (!playing && ms >= aim) { playing = 1; frac = 0; fade = 0; }
    if (playing) {
        if (ms > aim + 260) { r = AT_GET(wr) - (unsigned)(aim * hz / 1000); ms = aim; fade = 0; }   /* it had stood still: do not lag behind for ever */
        int trim = (ms - aim) * 655 / aim;           /* 1 % = 655 */
        if (trim > 655) trim = 655;
        if (trim < -655) trim = -655;
        unsigned step = (unsigned)((unsigned long long)hz * (65536 + trim) / 44100), w = AT_GET(wr);
        for (; n < frames; n++) {
            if ((int)(w - r) < 2) { playing = 0; gaps++; if (aim < 300) aim += 40; break; }
            const short *a = ring[r % SN], *b = ring[(r + 1) % SN];
            for (int c = 0; c < 2; c++) {
                int v = a[c] + (((b[c] - a[c]) * (int)(frac >> 1)) >> 15);
                if (v > peak) peak = v;
                out[n * 2 + c] = (short)(v * (int)fade >> 8);
            }
            if (fade < 256) fade++;
            frac += step;
            r += frac >> 16;
            frac &= 0xFFFF;
        }
        AT_SET(rd, r);
    }
    for (int k = 0; k < 64 && n > 0 && n + k < frames; k++)       /* ran dry: down to silence without a click */
        for (int c = 0; c < 2; c++) out[(n + k) * 2 + c] = (short)(out[(n - 1) * 2 + c] * (63 - k) / 64);
    if (n < frames) { int z = n > 0 ? n + 64 : 0; if (z < frames) memset(out + z * 2, 0, (frames - z) * 4); }
    if (mute || voice_quiet()) memset(out, 0, frames * 4);        /* the microphone would hear it */
    level = peak * 1000 / 32768;
    return playing;
}
