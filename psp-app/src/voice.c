/* Voice (voice.h).
 *
 *   hold SQUARE  the microphone listens, the words appear     let go   they are used
 *   CIRCLE       meanwhile: throws them away                  a tap    is the page's own SQUARE, as always
 *
 * In PC AI the words are the next message. In the web they go into the field that is open, or they are what is
 * searched for; on the Toughbook's screen they are typed where the cursor stands; in the keyboard (hold R there) they
 * are written into the text. Everywhere else "open youtube" or "show my screen" goes there, anything else is a question
 * for the PC AI.
 *
 * Two threads: ae_mic packs what it hears into small blocks (4 bits a sample), ae_voice sends them while they are
 * spoken, over a protected link of its own (GET /voice), and brings the words. */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "ui.h"
#include "voice.h"
#include "mic.h"
#include "sound.h"
#include "link.h"
#include "relay.h"
#include "flower.h"
#include "jobs.h"
#include "scr_view.h"

#define BLK 512                                 /* samples: 23 ms */
#define PACK (4 + BLK / 2)
#define NB 512                                  /* blocks in the ring: 12 s, for a link that is slow to open */
#define HOLD 0.26f                              /* longer than a tap */
#define TAIL 0.16f                              /* the finger is quicker than the last word */
#define LONGEST 30.0f
enum { R_STATE = 3, R_BYE = 6, R_HEAR = 22, R_HEARD = 23 };

/* ------------------------------------------------------------------ the microphone's thread */
static unsigned char *ring;
static volatile unsigned wr, rd, from;          /* blocks, free running: written, sent, the first one of this turn */
static volatile int mic_on, mic_err, loud, loudest, lost, gain = 4096;
static short pcm[BLK] __attribute__((aligned(64)));

static int pack(const short *s, unsigned char *o, int *pv, int *pi) {       /* IMA ADPCM, high half first */
    int v = *pv, i = *pi, peak = 0;
    o[0] = v; o[1] = v >> 8; o[2] = i; o[3] = 0;
    for (int k = 0; k < BLK; k++) {
        int x = s[k], a = x < 0 ? -x : x, step = IMA_STEP[i], up = step >> 3, d = x - v, c = 0;
        if (a > peak) peak = a;
        if (d < 0) { c = 8; d = -d; }
        if (d >= step) { c |= 4; d -= step; up += step; }
        step >>= 1;
        if (d >= step) { c |= 2; d -= step; up += step; }
        step >>= 1;
        if (d >= step) { c |= 1; up += step; }
        v += c & 8 ? -up : up;
        if (v > 32767) v = 32767;
        if (v < -32768) v = -32768;
        i += IMA_MOVE[c & 7];
        if (i < 0) i = 0;
        if (i > 88) i = 88;
        if (k & 1) o[4 + k / 2] |= c; else o[4 + k / 2] = c << 4;
    }
    *pv = v; *pi = i;
    return peak;
}

static int mic_main(void *a) {
    int was = 0, v = 0, i = 0;
    (void)a;
    for (;;) {
        if (!AT_GET(mic_on)) { was = 0; plat_sleep_ms(8); continue; }
        int r = was ? 0 : mic_open(gain);
        if (!was) { was = 1; v = i = 0; }
        if (r >= 0) r = mic_read(pcm, BLK);
        if (r < 0) { AT_SET(mic_err, r); AT_SET(mic_on, 0); continue; }
        unsigned w = wr, low = AT_GET(from), at = AT_GET(rd);
        if ((int)(at - low) > 0) low = at;
        if (w - low >= NB) { lost++; continue; }
        int p = pack(pcm, ring + w % NB * PACK, &v, &i);
        AT_SET(loud, p);
        if (p > loudest) AT_SET(loudest, p);
        AT_SET(wr, w + 1);
    }
    return 0;
}

/* ------------------------------------------------------------------ the link's thread */
enum { J_NONE, J_JOIN, J_TALK, J_DONE, J_FAILED };
static struct { int turn, state, ended; unsigned first, to; char kind[8], host[40]; int port; LinkId who; } J;    /* under plat_lock() */
static char said[700], go[320], why[160];                                                                         /* the same */
static volatile int cancel, started, quiet;

static void failed(int g, const char *t) {
    plat_lock();
    if (g == J.turn) { J.state = J_FAILED; str_copy(why, sizeof why, t); }
    plat_unlock();
}

static int put(unsigned char *o, int kind, const void *b, int n) {
    memset(o, 0, 8);
    o[0] = kind; o[4] = n; o[5] = n >> 8;
    memcpy(o + 8, b, n);
    return 8 + n;
}

static void pick(const char *t, const char *key, char *o, int n) {      /* the line "key=..." */
    int k = (int)strlen(key);
    char l[700];
    for (const char *p = t; p;) {
        p = next_line(p, l, sizeof l);
        if (!strncmp(l, key, k) && l[k] == '=') { str_copy(o, n, l + k + 1); return; }
    }
}

static void state(int g, const char *t) {
    char f[8] = "", n[12] = "";
    pick(t, "gain", n, sizeof n);                                        /* the Toughbook knows a better one */
    if (atoi(n) > 0) AT_SET(gain, atoi(n));
    pick(t, "final", f, sizeof f);
    plat_lock();
    if (g == J.turn) {
        pick(t, "said", said, sizeof said);
        if (f[0] == '1') { go[0] = 0; pick(t, "go", go, sizeof go); J.state = J_DONE; }
    }
    plat_unlock();
}

static void talk(int g, const char *kind, const char *host, int port, const LinkId *who, unsigned at) {
    static unsigned char in[3000], out[2200];
    Link l = LINK_CLOSED;
    const char *err = "";
    int have = 0, head = 1, over = 0, n;
    AT_SET(rd, at);
    if (link_open(&l, host, port, who, &cancel, &err)) { failed(g, err); return; }
    n = snprintf((char *)out, sizeof out, "GET /voice?rate=%d&for=%s HTTP/1.0\r\nHost: %s\r\nX-AE-App: " APP_NAME "\r\n\r\n", MIC_RATE, kind, host);
    if (link_send(&l, out, n, &cancel, 8000)) { failed(g, "connection lost"); link_close(&l); return; }
    uint32_t heard = plat_ms();
    for (;;) {
        plat_lock();
        int ended = J.turn == g ? J.ended : 2;
        unsigned to = ended ? J.to : AT_GET(wr);
        if (J.turn == g && J.state == J_JOIN && !head) J.state = J_TALK;
        plat_unlock();
        if (ended == 2) break;
        n = 0;
        while (at != to && n + 8 + PACK <= (int)sizeof out) {
            n += put(out + n, R_HEAR, ring + at % NB * PACK, PACK);
            AT_SET(rd, ++at);
        }
        if (ended && at == to && !over && n + 108 <= (int)sizeof out) {
            char t[100];
            int k = snprintf(t, sizeof t, "loud=%d\nlost=%d\nerr=%08x\ngain=%d\n", loudest, lost, (unsigned)mic_err, gain);
            n += put(out + n, R_HEARD, t, k);
            over = 1;
            heard = plat_ms();
        }
        if (n && link_send(&l, out, n, &cancel, 8000)) { failed(g, "connection lost"); break; }
        int r = link_recv(&l, in + have, (int)sizeof in - 1 - have, &cancel, n ? 1 : 8);
        if (r == LK_TIMEOUT) {
            if (plat_ms() - heard > 45000) { failed(g, "The Toughbook does not answer"); break; }
            continue;
        }
        if (r <= 0) { failed(g, "connection lost"); break; }
        have += r;
        in[have] = 0;
        heard = plat_ms();
        if (head) {
            char *e = strstr((char *)in, "\r\n\r\n"), *sp = strchr((char *)in, ' ');
            if (!e) continue;
            int code = sp ? atoi(sp + 1) : 0;
            e += 4;
            if (code != 200) {
                while (have < 2000 && (r = link_recv(&l, in + have, 2000 - have, &cancel, 2000)) > 0) have += r;
                in[have] = 0;
                if (!strncmp(e, "ERR ", 4)) e += 4;
                e[strcspn(e, "\r\n")] = 0;
                failed(g, code == 404 ? "The Toughbook's server cannot listen yet" : e);
                break;
            }
            head = 0;
            have -= (int)(e - (char *)in);
            memmove(in, e, have + 1);
        }
        int k = 0, len, end = 0;
        while (have - k >= 8 && !end) {
            len = in[k + 4] | in[k + 5] << 8 | in[k + 6] << 16;
            if (len > (int)sizeof in - 9) { end = 1; failed(g, "connection lost"); break; }
            if (have - k < 8 + len) break;
            if (in[k] == R_STATE || in[k] == R_BYE) {
                unsigned char c = in[k + 8 + len];
                in[k + 8 + len] = 0;
                if (in[k] == R_STATE) state(g, (char *)in + k + 8);
                else { failed(g, (char *)in + k + 8); end = 1; }
                in[k + 8 + len] = c;
            }
            k += 8 + len;
        }
        if (k) { have -= k; memmove(in, in + k, have); }
        plat_lock();
        end |= J.turn == g && J.state == J_DONE;
        plat_unlock();
        if (end) break;
    }
    link_close(&l);
}

static int voice_main(void *a) {
    int done = 0;
    (void)a;
    for (;;) {
        char kind[8], host[40];
        LinkId who;
        plat_lock();
        int g = J.turn, port = J.port;
        unsigned at = J.first;
        if (g != done) { memcpy(kind, J.kind, sizeof kind); memcpy(host, J.host, sizeof host); who = J.who; AT_SET(cancel, 0); }
        plat_unlock();
        if (g == done) { plat_sleep_ms(10); continue; }
        talk(g, kind, host, port, &who, at);
        done = g;
    }
    return 0;
}

/* ------------------------------------------------------------------ the UI's thread */
enum { V_OFF, V_ARMED, V_LISTEN, V_UP };         /* V_UP: the button is still down, but it means nothing any more */
static int vs, think, tail_on;
static uint32_t key, late;                       /* the button that is held; what was pressed while R was just down */
static float t0, tail_t, wanted_t = -99, shown;
static float bars[9], bar_at;
static char kind[8];

int voice_quiet(void) { return AT_GET(quiet); }
int voice_wants_net(void) { return now - wanted_t < 60; }

static const char *place(void) {
    if (fw_active()) return "text";
    if (cur_page() == PG_SILENCE) return "chat";
    const char *v = view_voice();
    return v ? v : "page";
}

/* a game has the buttons, or a keyboard for digits, a key, a password */
static int not_here(void) {
    const char *v = view_voice();
    return fw_shown() ? !fw_active() : v && !*v;
}

static int ready(void) {
    if (!started) {
        if (!ring && !(ring = (unsigned char *)malloc(NB * PACK))) return 0;
        started = 1;
        if (plat_thread("ae_mic", mic_main, NULL, 16, PRIO_AUDIO) || plat_thread("ae_voice", voice_main, NULL, 48, PRIO_NET)) started = -1;
    }
    return started > 0;
}

static void arm(void) {
    if (!ready()) return;
    AT_SET(mic_err, 0);
    AT_SET(loud, 0);
    AT_SET(loudest, 0);
    lost = 0;
    AT_SET(from, AT_GET(wr));
    AT_SET(mic_on, 1);
}

static void stop(int how) {                      /* 1: these are the words, 2: throw them away */
    AT_SET(mic_on, 0);
    AT_SET(quiet, 0);
    tail_on = 0;
    plat_lock();
    if (!J.ended) { J.to = AT_GET(wr); J.ended = how; }
    if (how == 2) { J.state = J_NONE; J.ended = 2; }
    plat_unlock();
    if (how == 2) { think = 0; AT_SET(cancel, 1); }
}

static int begin(void) {
    wanted_t = now;
    if (started < 0) { AT_SET(mic_on, 0); say("No memory left for the microphone", C_RED); return 0; }
    if (!netm_ready()) {
        AT_SET(mic_on, 0);
        say(netm_busy() ? "Connecting. Hold the button again in a moment" : "To hear you, the PSP needs the Toughbook. Not connected", C_AMBER);
        return 0;
    }
    str_copy(kind, sizeof kind, place());
    plat_lock();
    AT_SET(cancel, 1);                           /* an older one ends; the thread clears this for the new one */
    if (++J.turn <= 0) J.turn = 1;
    J.state = J_JOIN;
    J.ended = 0;
    J.first = AT_GET(from);
    str_copy(J.kind, sizeof J.kind, kind);
    str_copy(J.host, sizeof J.host, netm_relay_ip());
    J.port = CFG.relay_port;
    netm_identity(&J.who);
    said[0] = go[0] = why[0] = 0;
    plat_unlock();
    memset(bars, 0, sizeof bars);
    think = 0;
    AT_SET(quiet, 1);
    cpu_want(2, 1);
    return 1;
}

static void use(char *t, const char *g) {
    const char *k = place();
    int n = (int)strlen(t);
    if (strcmp(k, kind)) { say(t, C_AMBER); return; }                        /* the owner is somewhere else by now */
    if (!strcmp(k, "text")) { fw_say(t); return; }
    if (!strcmp(k, "chat")) { silence_say(t); return; }
    if (!strcmp(k, "web") && n > 1 && t[n - 1] == '.') t[n - 1] = 0;
    say(t, C_GREEN);
    if (strcmp(k, "page")) view_say(t, g);
    else if (g[0]) silence_go(g);
    else { go_page(PG_SILENCE); silence_say(t); }
}

/* what came from the threads */
static void look(void) {
    static char t[sizeof said], g[sizeof go], w[sizeof why];
    if (tail_on && now >= tail_t) stop(1);
    int e = AT_GET(mic_err);
    if (vs == V_LISTEN && e) {
        char m[80];
        stop(2);
        vs = V_UP;
        snprintf(m, sizeof m, "The microphone did not start (%08X)", (unsigned)e);
        say(m, C_RED);
    }
    if (vs != V_LISTEN && !think) return;
    plat_lock();
    int s = J.state;
    memcpy(t, said, sizeof t);
    memcpy(g, go, sizeof g);
    memcpy(w, why, sizeof w);
    if (think && (s == J_DONE || s == J_FAILED)) J.state = J_NONE;
    plat_unlock();
    if (s == J_FAILED) {
        if (vs == V_LISTEN) { stop(2); vs = V_UP; }
        think = 0;
        say(w, C_RED);
    } else if (think && s == J_DONE) {
        think = 0;
        if (t[0]) use(t, g);
        else say(AT_GET(loudest) < 200 ? "The microphone heard nothing" : "I did not catch that. Hold SQUARE while you talk", C_AMBER);
    }
}

static void none(Input *in) { in->held = in->pressed = in->released = 0; in->ax = in->ay = 0; }

void voice_input(Input *in, int may) {
    uint32_t want = fw_active() ? B_RTRIGGER : B_SQUARE;
    if (late) { in->pressed |= late; late = 0; }
    look();
    if (vs != V_LISTEN && !tail_on) cpu_want(2, 0);
    if (think && !tail_on && (in->pressed & B_CIRCLE)) { stop(2); sfx(SFX_BACK); in->pressed &= ~B_CIRCLE; }
    switch (vs) {
    case V_OFF:
        if (!may || !(in->pressed & want) || tail_on || not_here()) return;
        vs = V_ARMED;
        key = want;
        t0 = now;
        if (!think) arm();
        break;
    case V_ARMED:
        if (!(in->held & key) || (key == B_RTRIGGER && (in->pressed & ~key))) {      /* a tap; or the next letter comes already */
            if (!think) AT_SET(mic_on, 0);
            vs = in->held & key ? V_UP : V_OFF;
            if (key == B_RTRIGGER) { late = in->pressed & ~key; in->pressed = 0; }   /* the space comes before the letter */
            in->pressed |= key;
            in->held &= ~key;
            return;
        }
        if (now - t0 >= HOLD) {
            if (think) { stop(2); arm(); }                                           /* it was still thinking about the last one */
            vs = begin() ? V_LISTEN : V_UP;
        }
        break;
    case V_LISTEN:
        if (in->pressed & B_CIRCLE) { stop(2); vs = V_UP; sfx(SFX_BACK); }
        else if (!(in->held & key) || now - t0 > LONGEST) {
            vs = in->held & key ? V_UP : V_OFF;
            think = 1;
            tail_on = 1;
            tail_t = now + TAIL;
        }
        none(in);
        return;
    case V_UP:
        if (!(in->held & key)) vs = V_OFF;
        break;
    }
    in->pressed &= ~key;
    in->held &= ~key;
}

/* ------------------------------------------------------------------ the plate */
static const char *goes_to(void) {
    static const struct { const char *kind, *what; } G[] = {
        {"text", "writes it here"}, {"chat", "goes to the PC AI"}, {"field", "goes into the field"}, {"web", "searches the web"},
        {"desk", "types on the Toughbook"}, {"page", "opens it, or asks the PC AI"}};
    for (unsigned i = 0; i < sizeof G / sizeof *G; i++) if (!strcmp(G[i].kind, kind)) return G[i].what;
    return "";
}

void voice_draw(void) {
    static char t[sizeof said];
    int on = vs == V_LISTEN || think;
    shown = approach(shown, on, frame_dt, on ? 18 : 12);
    if (shown < 0.02f) return;
    float x = 40, w = 400, h = 66, y = 198 + (1 - shown) * 30, cx = x + 34, cy = y + 33;
    float l = 0;
    if (vs == V_LISTEN || tail_on) l = clamp01(log2f(AT_GET(loud) / 90.0f + 1) / 8);
    if (now - bar_at > 0.045f) {
        bar_at = now;
        memmove(bars, bars + 1, sizeof bars - sizeof *bars);
        bars[8] = l;
    }
    plat_lock();
    if (on) memcpy(t, said, sizeof t);
    plat_unlock();
    gfx_layer(0, 0, shown);
    gfx_rrect(x - 1.5f, y - 1.5f, w + 3, h + 3, 15, col_alpha(C_PINK, 0.9f), col_alpha(C_VIOLET, 0.9f));
    gfx_rrect(x, y, w, h, 14, RGBA(30, 18, 36, 250), RGBA(16, 11, 24, 250));
    /* the microphone, with a ring that follows the voice */
    if (think && !tail_on) spinner(cx, cy, 15, C_PINK2);
    else {
        gfx_disc(cx, cy, 18 + 9 * l, col_alpha(C_PINK, 0.25f));
        gfx_disc(cx, cy, 18, C_PINK);
        gfx_rrect_line(cx - 7, cy - 7, 14, 14, 7, 1.6f, RGB(255, 255, 255));
        gfx_rrect(cx - 4, cy - 11, 8, 14, 4, RGB(255, 255, 255), RGB(255, 255, 255));
        gfx_rect(cx - 0.8f, cy + 7, 1.6f, 4, RGB(255, 255, 255));
        gfx_rect(cx - 4, cy + 10.4f, 8, 1.6f, RGB(255, 255, 255));
    }
    uint32_t white = RGB(255, 255, 255), soft = RGBA(255, 255, 255, 165);
    float tx = x + 66, tw = w - 66 - 62;
    gfx_text(F_SMALL, tx, y + 15, think && !tail_on ? "One moment" : "Listening", C_PINK2, ALIGN_L);
    gfx_text(F_SMALL, tx + 62, y + 15, goes_to(), soft, ALIGN_L);
    int s[24], n[24], lines = text_wrap(F_BODY, t, (int)strlen(t), tw, s, n, 24), k = lines > 2 ? lines - 2 : 0;
    for (int i = k; i < lines; i++) {
        char b[200];
        int m = n[i] < 199 ? n[i] : 199;
        memcpy(b, t + s[i], m);
        b[m] = 0;
        gfx_text(F_BODY, tx, y + 31 + (i - k) * 14, b, white, ALIGN_L);
    }
    if (!t[0]) gfx_text(F_BODY, tx, y + 34, think && !tail_on ? "..." : vs == V_LISTEN && now - t0 > 4 && loudest < 200 ? "I hear nothing yet" : "Talk now", soft, ALIGN_L);
    for (int i = 0; i < 9; i++) {
        float bh = 3 + 27 * bars[i];
        gfx_rrect(x + w - 56 + i * 5, y + 28 - bh / 2, 3, bh, 1.5f, C_PINK2, C_VIOLET);
    }
    if (vs == V_LISTEN) {
        float hx = tx;
        gfx_text(F_SMALL, hx, y + 60, "let go: use it", soft, ALIGN_L);
        btn_icon(hx + 92, y + 56.5f, BTN_SPR[2], btn_col(2));
        gfx_text(F_SMALL, hx + 101, y + 60, "throw away", soft, ALIGN_L);
    }
    gfx_layer(0, 0, 1);
}

void voice_state(char *o, int n) {
    char t[sizeof said];
    plat_lock();
    memcpy(t, said, sizeof t);
    plat_unlock();
    for (char *p = t; *p; p++) if (*p == ';' || *p == '|') *p = ',';
    snprintf(o, n, "voice:%d;think:%d;loud:%d;said:%s;", vs, think, loudest, t);
}
