/* The Toughbook's sound on the PSP: small IMA-ADPCM blocks come in, 44.1 kHz stereo goes out. The buffer holds
 * 0.1 to 0.3 s: it grows by itself when the Wi-Fi stutters, and the speed is trimmed by up to 1 % so that it
 * neither runs dry nor falls behind. */
#pragma once

extern const short IMA_STEP[89];
extern const signed char IMA_MOVE[8];

void snd_open(void);                              /* live.c's thread: a view begins / ends */
void snd_close(void);
void snd_feed(const unsigned char *b, int n);     /* one block as it came */
int snd_pull(short *out, int frames);             /* the sound card's thread: 1 = there is sound, 0 = silence */
int snd_on(void);                                 /* a view with sound is open: the sound card is wanted */
void snd_mute(int on);
int snd_muted(void);
int snd_level(void);                              /* 0..1000 */
void snd_numbers(int *ms, int *gaps);             /* in the buffer now; how often it ran dry */
