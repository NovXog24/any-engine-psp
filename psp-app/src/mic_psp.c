/* The microphone (mic.h): built into the PSP 3000, on the headset of older ones. */
#include <pspkernel.h>
#include <pspaudio.h>
#include "mic.h"

int mic_open(int gain) {
    static int is = -1;
    if (is == gain) return 0;
    int r = sceAudioInputInit(0, gain, 0);
    if (r < 0) return r;
    is = gain;
    return 0;
}

int mic_read(short *b, int n) { return sceAudioInputBlocking(n, MIC_RATE, b); }
