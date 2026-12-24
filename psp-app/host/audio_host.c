/* Host audio backend for the test harness: no sound card. Playback is simulated in real time (frame
 * dt) using the duration mp3_probe() reads from the file, so the player UI, playlist advance and the
 * now-playing bar behave as on the PSP. Navigation sounds are counted, and with AE_SFX_WAV=<dir> the
 * four synthesized sounds are written as WAV files for inspection. */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <math.h>
#include "../src/ui.h"
#include "../src/audio.h"
#include "../src/sound.h"

static int st = AB_IDLE, paused;
static float pos, dur;
static char err[96];
static FILE *sfx_log;
int host_sfx_count;

static void wav_ch(const char *path, const short *s, int n, int chans) {
    FILE *f = fopen(path, "wb");
    if (!f) return;
    unsigned char h[44];
    int bytes = n * 2, sr = 44100;
    memcpy(h, "RIFF", 4);
    int v = 36 + bytes; memcpy(h + 4, &v, 4);
    memcpy(h + 8, "WAVEfmt ", 8);
    v = 16; memcpy(h + 16, &v, 4);
    short fmt = 1, ch = chans, bits = 16, ba = 2 * chans;
    memcpy(h + 20, &fmt, 2); memcpy(h + 22, &ch, 2);
    memcpy(h + 24, &sr, 4); v = sr * 2 * chans; memcpy(h + 28, &v, 4);
    memcpy(h + 32, &ba, 2); memcpy(h + 34, &bits, 2);
    memcpy(h + 36, "data", 4); memcpy(h + 40, &bytes, 4);
    fwrite(h, 1, 44, f);
    fwrite(s, 2, n, f);
    fclose(f);
}
static void wav(const char *path, const short *s, int n) { wav_ch(path, s, n, 1); }

/* The live view's sound card: takes blocks in real time like the PSP's; AE_LIVE_WAV=<file> keeps the last 60 s that
 * were played (written at the end) */
#define KEEP (60 * 44100)
static short *kept;
static int kept_n;
static int live_card(void *a) {
    short b[512 * 2];
    uint32_t t0 = plat_ms();
    long long out = 0;
    (void)a;
    for (;;) {
        if (!snd_on()) { plat_sleep_ms(5); t0 = plat_ms(); out = 0; continue; }
        snd_pull(b, 512);
        if (kept && kept_n + 512 <= KEEP) { memcpy(kept + kept_n * 2, b, sizeof b); kept_n += 512; }
        out += 512;
        int early = (int)(out * 1000 / 44100) - (int)(plat_ms() - t0);
        if (early > 0) plat_sleep_ms(early);
    }
    return 0;
}

void ab_init(void) {
    if (getenv("AE_LIVE_WAV")) kept = (short *)malloc(KEEP * 4);
    plat_thread("ae_view", live_card, NULL, 16, PRIO_AUDIO);
    const char *d = getenv("AE_SFX_WAV");
    if (d) {
        static const char *NAME[NSFX] = {"move", "select", "back", "error"};
        static short buf[8000];
        for (int k = 0; k < NSFX; k++) {
            char p[512];
            int n = sfx_render(k, buf, 8000);
            snprintf(p, sizeof p, "%s/sfx_%s.wav", d, NAME[k]);
            wav(p, buf, n);
        }
    }
    const char *l = getenv("AE_SFX_LOG");
    if (l) sfx_log = fopen(l, "w");
}

void ab_sfx(const short *pcm, int n, int gain) {
    (void)pcm;
    host_sfx_count++;
    if (sfx_log) { fprintf(sfx_log, "sfx samples=%d gain=%d\n", n, gain); fflush(sfx_log); }
}

void ab_open(const char *path, float sec) {
    Mp3Info mi;
    paused = 0;
    if (mp3_probe(path, &mi) != 0) { st = AB_ERROR; snprintf(err, sizeof err, "not an MP3 file"); return; }
    dur = mi.duration;
    pos = sec;
    st = AB_PLAYING;
}
void ab_pause(int p) {
    if (st == AB_PLAYING && p) st = AB_PAUSED;
    else if (st == AB_PAUSED && !p) st = AB_PLAYING;
}
void ab_stop(void) { st = AB_IDLE; pos = 0; }
int ab_state(void) { return st; }
float ab_pos(void) { return pos; }
float ab_dur(void) { return dur; }
float ab_level(void) { return st == AB_PLAYING ? 0.55f + 0.35f * sinf(pos * 7.3f) * cosf(pos * 2.1f) : 0; }
const char *ab_error(void) { return err; }
void ab_frame(float dt) {
    if (st != AB_PLAYING) return;
    pos += dt;
    if (dur > 0 && pos >= dur) { pos = dur; st = AB_ENDED; }
}
void ab_exit(void) { if (kept) wav_ch(getenv("AE_LIVE_WAV"), kept, kept_n * 2, 2); if (sfx_log) fclose(sfx_log); sfx_log = NULL; }
