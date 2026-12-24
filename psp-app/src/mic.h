/* The PSP's own microphone: mic_psp.c, on the test computer host/mic_host.c. 16 bit, one channel. */
#pragma once
#define MIC_RATE 22050
int mic_open(int gain);             /* 0, or the system's error */
int mic_read(short *b, int n);      /* waits for n samples (a multiple of 64); negative: the system's error */
