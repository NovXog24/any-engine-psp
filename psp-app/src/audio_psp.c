/* PSP audio backend: a mixing thread for the navigation sounds (regular sceAudio channel, 44.1 kHz)
 * and the MP3 player thread (sceMp3 hardware decoder -> SRC channel at the file's sample rate).
 *
 * Both threads run at PRIO_AUDIO (above the UI thread) and block in sceAudio*OutputBlocking, so they
 * only take CPU when the hardware needs the next buffer. The UI thread talks to them through small
 * single-producer rings; nothing here ever blocks the frame loop. */
#include <pspkernel.h>
#include <pspaudio.h>
#include <pspmp3.h>
#include <psputility.h>
#include <stdio.h>
#include <string.h>
#include "ui.h"
#include "audio.h"
#include "sound.h"
#include "jobs.h"

static volatile int quit;

/* ------------------------------------------------------------------ navigation sounds */
#define SFX_BLOCK 256
#define NVOICE 4
typedef struct { const short *pcm; int n, gain; } Trig;
static Trig TRIG[16];
static volatile int trig_head, trig_tail;
static SceUID sfx_sema = -1;
static short sfx_out[2][SFX_BLOCK * 2] __attribute__((aligned(64)));

static int sfx_thread(void *p) {
    (void)p;
    struct { const short *pcm; int n, pos, gain; } V[NVOICE];
    memset(V, 0, sizeof V);
    int ch = sceAudioChReserve(PSP_AUDIO_NEXT_CHANNEL, SFX_BLOCK, PSP_AUDIO_FORMAT_STEREO);
    if (ch < 0) return 0;
    int b = 0, quiet = 0;
    while (!AT_GET(quit)) {
        while (trig_tail != AT_GET(trig_head)) {
            Trig t = TRIG[trig_tail % 16];
            AT_SET(trig_tail, trig_tail + 1);
            int slot = 0;
            for (int i = 0; i < NVOICE; i++) {
                if (!V[i].pcm) { slot = i; break; }
                if (V[i].pos > V[slot].pos) slot = i;      /* steal the oldest */
            }
            V[slot].pcm = t.pcm; V[slot].n = t.n; V[slot].pos = 0; V[slot].gain = t.gain;
        }
        int active = 0;
        for (int i = 0; i < NVOICE; i++) active |= V[i].pcm != NULL;
        if (!active) {
            if (++quiet > 3) { sceKernelWaitSema(sfx_sema, 1, NULL); quiet = 0; continue; }
        } else quiet = 0;
        short *o = sfx_out[b];
        for (int i = 0; i < SFX_BLOCK; i++) {
            int s = 0;
            for (int k = 0; k < NVOICE; k++) {
                if (!V[k].pcm) continue;
                s += (V[k].pcm[V[k].pos] * V[k].gain) >> 15;
                if (++V[k].pos >= V[k].n) V[k].pcm = NULL;
            }
            if (s > 32767) s = 32767;
            if (s < -32768) s = -32768;
            o[2 * i] = o[2 * i + 1] = (short)s;
        }
        sceAudioOutputPannedBlocking(ch, PSP_AUDIO_VOLUME_MAX, PSP_AUDIO_VOLUME_MAX, o);
        b ^= 1;
    }
    sceAudioChRelease(ch);
    return 0;
}

void ab_sfx(const short *pcm, int n, int gain_q15) {
    if (sfx_sema < 0) return;
    int h = AT_GET(trig_head);
    if (h - AT_GET(trig_tail) >= 16) return;
    TRIG[h % 16].pcm = pcm; TRIG[h % 16].n = n; TRIG[h % 16].gain = gain_q15;
    AT_SET(trig_head, h + 1);
    sceKernelSignalSema(sfx_sema, 1);
}

/* ------------------------------------------------------------------ the Toughbook's sound (sound.c) */
#define LIVE_BLOCK 512
static short live_out[2][LIVE_BLOCK * 2] __attribute__((aligned(64)));

static int live_thread(void *p) {
    int ch = -1, b = 0;
    (void)p;
    while (!AT_GET(quit)) {
        if (!snd_on()) {
            if (ch >= 0) sceAudioChRelease(ch);
            ch = -1;
            sceKernelDelayThread(20000);
            continue;
        }
        if (ch < 0 && (ch = sceAudioChReserve(PSP_AUDIO_NEXT_CHANNEL, LIVE_BLOCK, PSP_AUDIO_FORMAT_STEREO)) < 0) { sceKernelDelayThread(200000); continue; }
        snd_pull(live_out[b], LIVE_BLOCK);
        sceAudioOutputPannedBlocking(ch, PSP_AUDIO_VOLUME_MAX, PSP_AUDIO_VOLUME_MAX, live_out[b]);
        b ^= 1;
    }
    if (ch >= 0) sceAudioChRelease(ch);
    return 0;
}

/* ------------------------------------------------------------------ MP3 player */
enum { C_OPEN, C_PAUSE, C_RESUME, C_STOP };
typedef struct { int type; char path[200]; float sec; } Cmd;
static Cmd CQ[8];
static volatile int cq_head, cq_tail;
static volatile int m_state = AB_IDLE, m_pos_ms, m_dur_ms, m_level, music_running;
static char m_err[96];

#define BLOCK 1152
static unsigned char mp3buf[16 * 1024] __attribute__((aligned(64)));
static unsigned char pcmbuf[16 * 1152] __attribute__((aligned(64)));
static short acc[BLOCK * 2 * 4] __attribute__((aligned(64)));
static short outb[2][BLOCK * 2] __attribute__((aligned(64)));

static int fd = -1, handle = -1, src_rate, chans, acc_n, ob, modules_ok;
static long long played;            /* samples output since the (re)start position */
static float base_sec;
static Mp3Info mi;

static void close_track(void) {
    if (handle >= 0) sceMp3ReleaseMp3Handle(handle);
    handle = -1;
    if (fd >= 0) sceIoClose(fd);
    fd = -1;
    acc_n = 0;
}

static int feed(void) {
    SceUChar8 *dst;
    SceInt32 towrite = 0, srcpos = 0;
    if (sceMp3GetInfoToAddStreamData(handle, &dst, &towrite, &srcpos) < 0) return -1;
    if (towrite <= 0) return 0;
    if (sceIoLseek32(fd, srcpos, PSP_SEEK_SET) < 0) return -1;
    int rd = sceIoRead(fd, dst, towrite);
    if (rd < 0) return -1;
    if (rd == 0) return 0;
    if (sceMp3NotifyAddStreamData(handle, rd) < 0) return -1;
    return rd;
}

static int fail(const char *fmt, unsigned code) {
    snprintf(m_err, sizeof m_err, fmt, code);
    close_track();
    return -1;
}

static int load_modules(void) {
    if (modules_ok) return modules_ok > 0 ? 0 : -1;
    int r = sceUtilityLoadModule(PSP_MODULE_AV_AVCODEC);
    if (r < 0 && r != (int)0x80020139) { modules_ok = -1; return fail("MP3 decoder modules missing (%08X)", r); }
    r = sceUtilityLoadModule(PSP_MODULE_AV_MP3);
    if (r < 0 && r != (int)0x80020139) { modules_ok = -1; return fail("MP3 decoder module missing (%08X)", r); }
    r = sceMp3InitResource();
    if (r < 0) { modules_ok = -1; return fail("MP3 decoder busy (%08X)", r); }
    modules_ok = 1;
    return 0;
}

static int open_track(const char *path, float sec) {
    close_track();
    if (load_modules() < 0) return -1;
    if (mp3_probe(path, &mi) != 0) return fail("not an MP3 file%.0u", 0);
    fd = sceIoOpen(path, PSP_O_RDONLY, 0);
    if (fd < 0) return fail("cannot open the file (%08X)", fd);
    long off = sec > 0 ? mp3_seek_offset(&mi, sec) : mi.first_frame;
    if (sec > 0) {                                  /* land exactly on a frame header */
        int n;
        sceIoLseek32(fd, off, PSP_SEEK_SET);
        n = sceIoRead(fd, mp3buf, 8192);
        int at = n > 0 ? mp3_find_sync(mp3buf, n) : -1;
        if (at < 0) { off = mi.first_frame; sec = 0; }
        else off += at;
    }
    SceMp3InitArg a;
    memset(&a, 0, sizeof a);
    a.mp3StreamStart = off;
    a.mp3StreamEnd = mi.data_end;
    a.mp3Buf = mp3buf;
    a.mp3BufSize = sizeof mp3buf;
    a.pcmBuf = pcmbuf;
    a.pcmBufSize = sizeof pcmbuf;
    handle = sceMp3ReserveMp3Handle(&a);
    if (handle < 0) return fail("decoder refused the file (%08X)", handle);
    if (feed() < 0) return fail("read error%.0u", 0);
    int r = sceMp3Init(handle);
    if (r < 0) return fail("decoder init failed (%08X)", r);
    int rate = sceMp3GetSamplingRate(handle);
    chans = sceMp3GetMp3ChannelNum(handle);
    if (chans < 1 || chans > 2) chans = 2;
    if (rate != src_rate) {
        if (src_rate) sceAudioSRCChRelease();
        src_rate = 0;
        r = sceAudioSRCChReserve(BLOCK, rate, 2);
        if (r < 0) return fail("audio output busy (%08X)", r);
        src_rate = rate;
    }
    played = 0;
    base_sec = sec;
    AT_SET(m_dur_ms, (int)(mi.duration * 1000));
    return 0;
}

static void assert_state(int s) {
    if (AT_GET(cq_head) == cq_tail) AT_SET(m_state, s);   /* a newer command wins */
}

static int music_thread(void *p) {
    (void)p;
    int playing = 0, paused = 0, tstate = AB_IDLE;
    while (!AT_GET(quit)) {
        while (cq_tail != AT_GET(cq_head)) {
            Cmd c = CQ[cq_tail % 8];
            AT_SET(cq_tail, cq_tail + 1);
            if (c.type == C_OPEN) {
                if (open_track(c.path, c.sec) == 0) { playing = 1; tstate = paused ? AB_PAUSED : AB_PLAYING; }
                else { playing = 0; tstate = AB_ERROR; }
                AT_SET(m_pos_ms, (int)(base_sec * 1000));
            } else if (c.type == C_PAUSE) { paused = 1; if (playing) tstate = AB_PAUSED; }
            else if (c.type == C_RESUME) { paused = 0; if (playing) tstate = AB_PLAYING; }
            else if (c.type == C_STOP) { close_track(); playing = 0; paused = 0; tstate = AB_IDLE; AT_SET(m_pos_ms, 0); }
        }
        assert_state(tstate);
        if (!playing || paused) { AT_SET(m_level, 0); sceKernelDelayThread(10000); continue; }

        if (sceMp3CheckStreamDataNeeded(handle) > 0 && feed() < 0) { fail("read error%.0u", 0); playing = 0; tstate = AB_ERROR; continue; }
        SceShort16 *pcm = NULL;
        int bytes = sceMp3Decode(handle, &pcm);
        if (bytes < 0 && bytes != (int)0x80671402 && sceMp3CheckStreamDataNeeded(handle) > 0 && feed() > 0)
            bytes = sceMp3Decode(handle, &pcm);
        if (bytes == 0 || bytes == (int)0x80671402) {          /* end of the stream */
            /* play out what is buffered */
            if (acc_n > 0) {
                memset(acc + acc_n * 2, 0, (BLOCK - acc_n) * 4);
                memcpy(outb[ob], acc, BLOCK * 4);
                sceAudioSRCOutputBlocking(PSP_AUDIO_VOLUME_MAX, outb[ob]);
                ob ^= 1;
            }
            close_track();
            playing = 0;
            tstate = AB_ENDED;
            continue;
        }
        if (bytes < 0) { fail("decode error (%08X)", bytes); playing = 0; tstate = AB_ERROR; continue; }
        int n = bytes / (2 * chans);
        if (n > BLOCK * 2) n = BLOCK * 2;
        int peak = 0;
        short *d = acc + acc_n * 2;
        for (int i = 0; i < n; i++) {
            short l = pcm[i * chans], r = chans == 2 ? pcm[i * 2 + 1] : l;
            d[2 * i] = l; d[2 * i + 1] = r;
            int a = l < 0 ? -l : l;
            if (a > peak) peak = a;
        }
        acc_n += n;
        AT_SET(m_level, peak * 1000 / 32768);
        while (acc_n >= BLOCK) {
            memcpy(outb[ob], acc, BLOCK * 4);
            acc_n -= BLOCK;
            if (acc_n) memmove(acc, acc + BLOCK * 2, acc_n * 4);
            sceAudioSRCOutputBlocking(PSP_AUDIO_VOLUME_MAX, outb[ob]);
            ob ^= 1;
            played += BLOCK;
            AT_SET(m_pos_ms, (int)(base_sec * 1000 + played * 1000 / (src_rate ? src_rate : 44100)));
        }
    }
    close_track();
    if (src_rate) sceAudioSRCChRelease();
    return 0;
}

static void post(int type, const char *path, float sec) {
    if (!AT_GET(music_running)) {
        if (plat_thread("ae_music", music_thread, NULL, 48, PRIO_AUDIO) != 0) {
            snprintf(m_err, sizeof m_err, "could not start the player thread");
            AT_SET(m_state, AB_ERROR);
            return;
        }
        AT_SET(music_running, 1);
    }
    int h = AT_GET(cq_head);
    if (h - AT_GET(cq_tail) >= 8) return;
    Cmd *c = &CQ[h % 8];
    c->type = type;
    c->sec = sec;
    str_copy(c->path, sizeof c->path, path ? path : "");
    AT_SET(cq_head, h + 1);
}

void ab_init(void) {
    plat_thread("ae_view", live_thread, NULL, 16, PRIO_AUDIO);
    sfx_sema = sceKernelCreateSema("ae_sfx", 0, 0, 64, NULL);
    if (sfx_sema >= 0 && plat_thread("ae_sfx", sfx_thread, NULL, 16, PRIO_AUDIO) != 0) {
        sceKernelDeleteSema(sfx_sema);
        sfx_sema = -1;
    }
}

void ab_open(const char *path, float sec) {
    post(C_OPEN, path, sec);
    AT_SET(m_pos_ms, (int)(sec * 1000));
    AT_SET(m_state, AB_LOADING);
}
void ab_pause(int p) {
    int s = AT_GET(m_state);
    post(p ? C_PAUSE : C_RESUME, NULL, 0);
    if (p && (s == AB_PLAYING || s == AB_LOADING)) AT_SET(m_state, AB_PAUSED);
    if (!p && s == AB_PAUSED) AT_SET(m_state, AB_PLAYING);
}
void ab_stop(void) {
    if (AT_GET(music_running)) post(C_STOP, NULL, 0);
    AT_SET(m_state, AB_IDLE);
    AT_SET(m_pos_ms, 0);
}
int ab_state(void) { return AT_GET(m_state); }
float ab_pos(void) { return AT_GET(m_pos_ms) / 1000.0f; }
float ab_dur(void) { return AT_GET(m_dur_ms) / 1000.0f; }
float ab_level(void) { return AT_GET(m_level) / 1000.0f; }
const char *ab_error(void) { return m_err; }
void ab_frame(float dt) { (void)dt; }

void ab_exit(void) {
    AT_SET(quit, 1);
    if (sfx_sema >= 0) sceKernelSignalSema(sfx_sema, 1);
    sceKernelDelayThread(60000);         /* let both threads release their channels */
}
