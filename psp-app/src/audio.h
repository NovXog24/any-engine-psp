/* Sound: synthesized navigation sounds + the MP3 player.
 *
 * Navigation sounds are rendered once at start-up (no audio files): a short downward "laser" sweep
 * (move 900 -> 110 Hz in 55 ms, select brighter, back lower, error a double low buzz) with a fast
 * attack, exponential decay and a quiet sub-octave layer. sfx() only queues a trigger; mixing runs
 * on the audio thread, so the frame loop never waits for sound.
 *
 * The player decodes with the PSP's hardware MP3 decoder (sceMp3, libpspmp3) on its own thread and
 * outputs through the SRC audio channel; it keeps playing while the user browses other screens.
 * audio.c holds the shared logic (sfx synthesis, playlist); audio_psp.c / host/audio_host.c are the
 * backends. */
#pragma once
#include "mp3info.h"

typedef struct {
    char path[200];
    char title[64], artist[64];
    char music_id[16];      /* relay music id when known (cover art), else "" */
    float dur;              /* seconds (0 unknown) */
} Track;

#define MAXTRACKS 256
enum { MUS_STOPPED, MUS_LOADING, MUS_PLAYING, MUS_PAUSED, MUS_ERROR };

void audio_init(void);
void audio_frame(float dt);             /* UI thread, once per frame: playlist advance */
void audio_exit(void);

int mus_play_list(const Track *t, int n, int start);   /* copies the list, plays entry `start` */
void mus_toggle(void);                  /* play / pause */
void mus_next(void);
void mus_prev(void);                    /* restarts the track when more than 3 s in */
void mus_seek_to(float sec);
void mus_stop(void);
int mus_state(void);
int mus_active(void);                   /* loading, playing or paused */
int mus_index(void);                    /* playlist position, -1 when stopped */
int mus_count(void);
const Track *mus_track(void);           /* current track or NULL */
float mus_pos(void);
float mus_dur(void);
float mus_level(void);                  /* 0..1 output level (eq bars) */
const char *mus_error(void);

/* render a navigation sound (mono 44.1 kHz) - also used by the host to dump WAVs for inspection */
int sfx_render(int kind, short *out, int max);

/* ---- backend (audio_psp.c / host/audio_host.c) ---- */
enum { AB_IDLE, AB_LOADING, AB_PLAYING, AB_PAUSED, AB_ENDED, AB_ERROR };
void ab_init(void);
void ab_sfx(const short *pcm, int n, int gain_q15);    /* mono 44.1 kHz clip, mixed with what is playing */
void ab_open(const char *path, float start_sec);       /* stop the current track, start this one */
void ab_pause(int paused);
void ab_stop(void);
int ab_state(void);
float ab_pos(void);
float ab_dur(void);
float ab_level(void);
const char *ab_error(void);
void ab_frame(float dt);
void ab_exit(void);
