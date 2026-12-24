/* Shared audio logic: navigation-sound synthesis and the playlist (see audio.h). UI thread only. */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <math.h>
#include "ui.h"
#include "audio.h"

/* ------------------------------------------------------------------ navigation sounds */
#define SR 44100
#define CLIP_MAX 6000
static short CLIP[NSFX][CLIP_MAX];
static int CLIPN[NSFX];
static uint32_t last_ms[NSFX];

typedef struct { float f0, f1, sweep, len, tau, sub, buzz, amp; int reps; float gap; } Voice;
static const Voice VO[NSFX] = {
    /*            f0     f1    sweep   len    tau    sub   buzz  amp  reps gap */
    [SFX_MOVE]   = {900, 110, 0.055f, 0.068f, 0.016f, 0.30f, 0.00f, 0.80f, 1, 0},
    [SFX_SELECT] = {1300, 140, 0.065f, 0.085f, 0.022f, 0.28f, 0.06f, 0.85f, 1, 0},
    [SFX_BACK]   = {620, 90, 0.060f, 0.072f, 0.018f, 0.38f, 0.00f, 0.75f, 1, 0},
    [SFX_ERROR]  = {330, 70, 0.045f, 0.052f, 0.016f, 0.45f, 0.22f, 0.85f, 2, 0.022f},
};

int sfx_render(int kind, short *out, int max) {
    const Voice *v = &VO[kind];
    int n = 0;
    const float norm = 1.0f / (1 + v->sub + v->buzz);
    for (int r = 0; r < v->reps; r++) {
        if (r > 0) for (int g = 0; g < (int)(v->gap * SR) && n < max; g++) out[n++] = 0;
        int len = (int)(v->len * SR), fade = (int)(0.005f * SR), atk = (int)(0.0015f * SR);
        double ph = 0;
        float lp = 0;
        for (int i = 0; i < len && n < max; i++) {
            float t = (float)i / SR;
            float k = t / v->sweep;
            if (k > 1) k = 1;
            float f = v->f0 * powf(v->f1 / v->f0, k);              /* exponential downward glide */
            ph += 2 * M_PI * f / SR;
            float env = i < atk ? (float)i / atk : expf(-(t - 0.0015f) / v->tau);
            if (i > len - fade) env *= (float)(len - i) / fade;      /* no click at the cut */
            float s = sinf((float)ph) + v->sub * sinf((float)ph * 0.5f) + v->buzz * sinf((float)ph * 3);
            s *= norm * env * v->amp;
            lp += (s - lp) * 0.55f;                                  /* gentle low-pass: soft, not shrill */
            out[n++] = (short)(lp * 32000);
        }
    }
    return n;
}

void sfx(int kind) {
    if (kind < 0 || kind >= NSFX || !CFG.sound || CFG.volume <= 0 || !CLIPN[kind]) return;
    uint32_t t = plat_ms();
    if (t - last_ms[kind] < 28) return;           /* key repeat: never stack the same tick */
    last_ms[kind] = t;
    float g = CFG.volume / 10.0f;
    g = g * sqrtf(g) * 0.62f;                     /* volume 3 (default) ~ -22 dBFS peak: quiet */
    ab_sfx(CLIP[kind], CLIPN[kind], (int)(g * 32767));
}

/* ------------------------------------------------------------------ playlist */
static Track *PL;
static int pl_n, pl_i = -1, want_play;
static int mstate = MUS_STOPPED;
static char merr[96];

void audio_init(void) {
    for (int k = 0; k < NSFX; k++) CLIPN[k] = sfx_render(k, CLIP[k], CLIP_MAX);
    ab_init();
}

static void start_current(float at) {
    if (pl_i < 0 || pl_i >= pl_n) { ab_stop(); mstate = MUS_STOPPED; pl_i = -1; return; }
    merr[0] = 0;
    ab_open(PL[pl_i].path, at);
    mstate = MUS_LOADING;
    want_play = 1;
}

int mus_play_list(const Track *t, int n, int start) {
    if (n <= 0 || start < 0 || start >= n) return -1;
    if (!PL) PL = (Track *)malloc(sizeof(Track) * MAXTRACKS);
    if (!PL) return -1;
    if (n > MAXTRACKS) n = MAXTRACKS;
    memcpy(PL, t, sizeof(Track) * n);
    pl_n = n;
    pl_i = start;
    start_current(0);
    return 0;
}

void mus_toggle(void) {
    int s = ab_state();
    if (s == AB_PLAYING || s == AB_LOADING) { ab_pause(1); want_play = 0; }
    else if (s == AB_PAUSED) { ab_pause(0); want_play = 1; }
    else if (pl_i >= 0) start_current(0);
}

void mus_next(void) {
    if (pl_n <= 0) return;
    pl_i = pl_i < 0 ? 0 : (pl_i + 1) % pl_n;
    start_current(0);
}

void mus_prev(void) {
    if (pl_n <= 0) return;
    if (pl_i >= 0 && ab_pos() > 3.0f) { start_current(0); return; }
    pl_i = pl_i <= 0 ? pl_n - 1 : pl_i - 1;
    start_current(0);
}

void mus_seek_to(float sec) {
    if (pl_i < 0) return;
    float d = mus_dur();
    if (d > 0 && sec > d - 1) sec = d - 1;
    if (sec < 0) sec = 0;
    int paused = ab_state() == AB_PAUSED;
    ab_open(PL[pl_i].path, sec);
    if (paused) ab_pause(1);
    mstate = paused ? MUS_PAUSED : MUS_LOADING;
}

void mus_stop(void) { ab_stop(); mstate = MUS_STOPPED; pl_i = -1; want_play = 0; }
int mus_state(void) { return mstate; }
int mus_active(void) { return mstate == MUS_LOADING || mstate == MUS_PLAYING || mstate == MUS_PAUSED; }
int mus_index(void) { return pl_i; }
int mus_count(void) { return pl_n; }
const Track *mus_track(void) { return pl_i >= 0 && pl_i < pl_n ? &PL[pl_i] : NULL; }
float mus_pos(void) { return pl_i >= 0 ? ab_pos() : 0; }
float mus_dur(void) {
    float d = ab_dur();
    if (d <= 0 && mus_track()) d = mus_track()->dur;
    return d;
}
float mus_level(void) { return mstate == MUS_PLAYING ? ab_level() : 0; }
const char *mus_error(void) { return merr; }

void audio_frame(float dt) {
    ab_frame(dt);
    int s = ab_state();
    switch (s) {
    case AB_LOADING: if (mstate != MUS_PAUSED) mstate = MUS_LOADING; break;
    case AB_PLAYING: mstate = MUS_PLAYING; break;
    case AB_PAUSED: mstate = MUS_PAUSED; break;
    case AB_ENDED:
        if (pl_i >= 0 && pl_i + 1 < pl_n) { pl_i++; start_current(0); }    /* next track */
        else { ab_stop(); mstate = MUS_STOPPED; pl_i = -1; }
        break;
    case AB_ERROR:
        if (mstate != MUS_ERROR) {
            snprintf(merr, sizeof merr, "%s", ab_error());
            mstate = MUS_ERROR;
            char msg[140];
            snprintf(msg, sizeof msg, "Cannot play: %s", merr);
            say(msg, C_RED);
        }
        break;
    default: if (mstate != MUS_ERROR) mstate = MUS_STOPPED; break;
    }
}

void audio_exit(void) { ab_exit(); }
