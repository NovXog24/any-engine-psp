/* The test computer has no microphone: AE_MIC_WAV=<file, 22050 Hz, 16 bit, one channel> is spoken from the moment the
 * app opens it, in real time; then silence. AE_MIC_ERR=<number>: it does not start. */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "../src/mic.h"
#include "../src/plat.h"

static FILE *f;
static uint32_t t0;
static long long out;

int mic_open(int gain) {
    const char *p = getenv("AE_MIC_WAV"), *e = getenv("AE_MIC_ERR");
    (void)gain;
    if (e) return (int)strtoul(e, NULL, 16);
    if (f) fclose(f);
    f = p ? fopen(p, "rb") : NULL;
    if (f) fseek(f, 44, SEEK_SET);
    t0 = plat_ms();
    out = 0;
    return 0;
}

int mic_read(short *b, int n) {
    int k = f ? (int)fread(b, 2, n, f) : 0;
    memset(b + k, 0, (n - k) * 2);
    out += n;
    int early = (int)(out * 1000 / MIC_RATE) - (int)(plat_ms() - t0);
    if (early > 0) plat_sleep_ms(early);
    return n;
}
