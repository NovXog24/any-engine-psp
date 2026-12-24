/* PC AI: the chat with the AI on the Toughbook. The relay decides who answers and says so at the start of the text:
 * "[PC AI]" or the name the owner gave it, "[Silence]" (the author's own assistant, optional), "[Claude]" when the owner has switched Claude on;
 * that name is the title of every answer. Nothing here needs Claude: "/claude" is only v4's old name for the
 * address on the relay (POST, X-AE-Conv). Word-wrapped bubbles, scrolling,
 * a FLOWER compose sheet, POST /claude/reset for a new chat, and a transcript per chat in
 * CHATS/CHAT_YYYYMMDD_HHMMSS.txt (appended after every exchange). */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <ctype.h>
#include "ui.h"
#include "relay.h"
#include "scr_view.h"
#include "flower.h"
#include "art5.h"

enum { M_USER, M_ANSWER, M_NOTE, M_ERROR };
typedef struct {
    int role;
    char by[28];          /* who answered, as the relay names him, in capitals */
    char *text;
    int n, *ls, *ll;      /* wrapped lines */
    float h, w;           /* bubble height, widest line */
} Msg;

#define MAXM 80
#define BUBBLE_W 300
#define LH 14
static Msg M[MAXM];
static int nm;
static char conv[40], chat_file[80];
static int ticket, queued;                 /* queued: waiting for the connection */
static uint32_t sent_ms;
static float sent_t;
static char reply[32768];
static char draft[2048];
static Flower FW;
static int composing;
static float scroll, scroll_target, content_h;
static int follow = 1;
static Repeat rep;
static char last_sent[2048];
static Msg W;                              /* the answer that is being written; W.text = NULL: nothing has come yet */
static int got_n;                          /* how much of it is on the screen */
static uint32_t got_ms;
static char who_now[28], who_buf[80];      /* who would answer now, as the Toughbook says */
static char step_now[64];                  /* what it does before the first word */
static uint32_t who_ms;
static char go_to[260];                    /* a wish instead of a question: "web youtube.com", "desk", "spotify" ... */
static float go_at;

static void wrap_msg(Msg *m) {
    int len = (int)strlen(m->text), cap = len / 8 + 8;
    free(m->ls); free(m->ll);
    m->ls = (int *)malloc(sizeof(int) * cap);
    m->ll = (int *)malloc(sizeof(int) * cap);
    if (!m->ls || !m->ll) { m->n = 0; m->h = 20; return; }
    float w = m->role == M_USER ? BUBBLE_W - 24 : m->role == M_ANSWER ? 406 : 380;
    m->n = text_wrap(F_BODY, m->text, len, w, m->ls, m->ll, cap);
    m->h = m->n * LH + (m->role == M_ANSWER ? 30 : 16);
    m->w = 0;
    for (int i = 0; i < m->n; i++) {
        char line[512];
        int L = m->ll[i] < 511 ? m->ll[i] : 511;
        memcpy(line, m->text + m->ls[i], L);
        line[L] = 0;
        float lw = gfx_text_w(F_BODY, line);
        if (lw > m->w) m->w = lw;
    }
}

static void relayout(void) {
    content_h = 8;
    for (int i = 0; i < nm; i++) content_h += M[i].h + 8;
    if (ticket || queued) content_h += W.text ? W.h + 8 : 48;
}

static void add_msg(int role, const char *text) {
    if (nm == MAXM) {                           /* keep memory bounded: drop the oldest (it is in the file) */
        free(M[0].text); free(M[0].ls); free(M[0].ll);
        memmove(M, M + 1, sizeof(Msg) * (MAXM - 1));
        nm--;
    }
    Msg *m = &M[nm++];
    memset(m, 0, sizeof *m);
    m->role = role;
    m->text = strdup(text);
    if (!m->text) { nm--; return; }
    wrap_msg(m);
    relayout();
    follow = 1;
}

/* the relay wraps prose at 58 columns: join the lines it wrapped, keep the breaks that were meant (a short
 * line whose next word would still have fitted, list items, poems) and one blank line between paragraphs */
static void rejoin(const char *in, char *out, int cap) {
    int o = 0, prev_len = -1;                  /* -1: no text line right before */
    const char *p = in;
    char line[256];
    while (p && o < cap - 3) {
        p = next_line(p, line, sizeof line);
        if (!p && !line[0]) break;
        if (!line[0]) {
            if (o > 0 && out[o - 1] != '\n') out[o++] = '\n';
            if (o > 1 && out[o - 2] != '\n') out[o++] = '\n';
            prev_len = -1;
            continue;
        }
        int item = line[0] == '-' || line[0] == '*' || (isdigit((unsigned char)line[0]) && (strchr(line, '.') == line + 1 || strchr(line, ')') == line + 1)) || line[0] == '[' || line[0] == ' ';
        int first = (int)strcspn(line, " ");
        if (prev_len >= 0 && !item && prev_len + 1 + first > 58) out[o++] = ' ';     /* the relay wrapped here */
        else if (o > 0 && out[o - 1] != '\n') out[o++] = '\n';
        for (int i = 0; line[i] && o < cap - 3; i++) out[o++] = line[i];
        prev_len = (int)strlen(line);
    }
    while (o > 0 && out[o - 1] == '\n') o--;
    out[o] = 0;
}

static void transcript(const char *who, const char *text) {
    if (!chat_file[0]) return;
    char p[400];
    plat_mkdir(P_CHATS);
    snprintf(p, sizeof p, "%s/%s", P_CHATS, chat_file);
    int fresh = plat_file_size(p) < 0;
    FILE *f = fopen(p, "a");
    if (!f) { say("Could not save the chat log", C_RED); return; }
    if (fresh) fprintf(f, "ANY ENGINE chat with the PC AI - conversation %s\n\n", conv);
    fprintf(f, "%s:\n%s\n\n", who, text);
    fclose(f);
}

static void new_conv(void) {
    int y, mo, d, h, mi, s;
    plat_date(&y, &mo, &d, &h, &mi, &s);
    snprintf(conv, sizeof conv, "c%04d%02d%02d_%02d%02d%02d", y, mo, d, h, mi, s);
    snprintf(chat_file, sizeof chat_file, "CHAT_%04d%02d%02d_%02d%02d%02d.txt", y, mo, d, h, mi, s);
}

/* before the first word: "~Looking it up on the web", one line for each thing Silence does; "!why" when no answer comes */
static const char *steps(const char *rest) {
    while (*rest == '~') {
        int n = (int)strcspn(rest, "\n");
        if (!rest[n]) return rest + n;                           /* this line is not whole yet */
        snprintf(step_now, sizeof step_now, "%.*s", n - 1, rest + 1);
        rest += n + 1;
    }
    return rest;
}

/* the text of an answer; who wrote it goes into the bubble's title: "[Silence] ..." */
static const char *answer(const char *rest, char *by, int cap) {
    static char joined[sizeof reply];
    rest = steps(rest);
    rejoin(rest, joined, sizeof joined);
    const char *txt = joined;
    str_copy(by, cap, "CLAUDE");               /* only the relay from before 23 December sends no name, and only for Claude */
    int n = txt[0] == '[' ? (int)strcspn(txt, "]\n") : 0;
    if (n > 1 && txt[n] == ']' && n <= cap) {
        for (int i = 1; i < n; i++) by[i - 1] = (char)toupper((unsigned char)txt[i]);
        by[n - 1] = 0;
        txt += n + 1;
        while (*txt == ' ' || *txt == '\n') txt++;
    }
    return txt;
}

static void unwrite(void) {
    free(W.text); free(W.ls); free(W.ll);
    memset(&W, 0, sizeof W);
    got_n = 0;
}

/* a few times a second: what the AI has written so far */
static void writing(void) {
    static char part[sizeof reply];
    int n, all;
    if (!ticket || plat_ms() - got_ms < 110 || !relay_progress(ticket, &n, &all) || n <= got_n) return;
    if (n > (int)sizeof reply - 1) n = sizeof reply - 1;
    memcpy(part, reply, n);
    part[n] = 0;
    got_n = n;
    got_ms = plat_ms();
    if (strncmp(part, "OK\n", 3)) return;
    char *body = part + (steps(part + 3) - part), *last = strrchr(body, '\n');
    if (last && !strchr(last, ' ')) *last = 0;  /* a line's first word may be half there: rejoin() needs all of it */
    char by[28];
    const char *txt = answer(body, by, sizeof by);
    if (!*txt || txt[0] == '[' || txt[0] == '!') return;
    int k = got_n;
    unwrite();
    got_n = k;
    if (!(W.text = strdup(txt))) return;
    W.role = M_ANSWER;
    strcpy(W.by, by);
    wrap_msg(&W);
    relayout();
}

static void reply_cb(const RelayResult *r, void *u) {
    (void)u;
    if (r->ticket != ticket) return;               /* of a chat that is closed already */
    ticket = 0;
    char err[160], by[28];
    const char *rest;
    int good = relay_text_ok(r, &rest, err, sizeof err);
    if (good && *steps(rest) == '!') { good = 0; snprintf(err, sizeof err, "%.*s", (int)strcspn(steps(rest) + 1, "\n"), steps(rest) + 1); }
    if (good) {
        const char *txt = answer(rest, by, sizeof by);
        unwrite();
        if (!*txt) txt = "(empty reply)";
        add_msg(M_ANSWER, txt);
        if (nm) strcpy(M[nm - 1].by, by);
        transcript(by, txt);
        if (relay_header("x-ae-go:", go_to, sizeof go_to) && go_to[0]) go_at = now + 0.9f;
        sfx(SFX_SELECT);
    } else {
        int stopped = !strcmp(err, "cancelled");
        char m[220];
        if (W.text) {                              /* what was written already stays */
            add_msg(M_ANSWER, W.text);
            if (nm) strcpy(M[nm - 1].by, W.by);
            transcript(W.by, W.text);
            snprintf(m, sizeof m, stopped ? "Stopped here." : "The rest did not come: %s", err);
        } else snprintf(m, sizeof m, stopped ? "Stopped waiting. Your message stays in the chat." : "Not answered: %s", err);
        unwrite();
        add_msg(stopped ? M_NOTE : M_ERROR, m);
        if (!stopped) { transcript("ERROR", m); sfx(SFX_ERROR); }
    }
    relayout();
}

/* "open youtube", "show me my screen": the Toughbook says where to go */
static void go_where(void) {
    static const struct { const char *name; int page; } P[] = {
        {"web", PG_WEB}, {"desk", PG_SCREEN}, {"spotify", PG_SPOTIFY}, {"movies", PG_MOVIES}, {"games", PG_GAMES}, {"notes", PG_NOTES}, {"icloud", PG_ICLOUD}, {"music", PG_MUSIC}};
    go_at = 0;
    if (!strncmp(go_to, "web ", 4)) { view_web(go_to + 4); return; }
    for (unsigned i = 0; i < sizeof P / sizeof *P; i++) if (!strcmp(go_to, P[i].name)) go_page(P[i].page);
}

static void who_cb(const RelayResult *r, void *u) {
    (void)u;
    char err[80];
    const char *rest;
    if (relay_text_ok(r, &rest, err, sizeof err) && !strncmp(rest, "who=", 4)) next_line(rest + 4, who_now, sizeof who_now);
}

/* the chat is open: the AI gets ready while the first message is typed */
static void wake_ai(void) {
    if (!netm_ready() || ticket || (who_ms && plat_ms() - who_ms < 60000)) return;
    who_ms = plat_ms();
    relay_req(RP_BG, RF_PREEMPT | RF_SHORT, "GET", "/ai?warm=1", NULL, NULL, 0, who_buf, sizeof who_buf, NULL, who_cb, NULL);
}

static void send_now(void) {
    char hdr[96];
    unwrite();
    step_now[0] = 0;
    snprintf(hdr, sizeof hdr, "X-AE-Conv: %s\r\nX-AE-Stream: 2\r\n", conv);      /* word by word, please, and what it does before */
    ticket = relay_req(RP_USER, 0, "POST", "/claude", hdr, last_sent, (int)strlen(last_sent), reply, sizeof reply, NULL, reply_cb, NULL);
    if (ticket < 0) { ticket = 0; add_msg(M_ERROR, "Not sent: too much at once. Try again."); }
    sent_ms = plat_ms();
    sent_t = now;
    relayout();
}

/* ------------------------------------------------------------------ spoken words (voice.c) */
void silence_say(const char *text) {
    if (queued) { queued = 0; add_msg(M_NOTE, "The message before this one was not sent."); }
    if (ticket) {                              /* the answer that is being written ends here; what is there stays */
        int t = ticket;
        ticket = 0;
        if (W.text) {
            add_msg(M_ANSWER, W.text);
            if (nm) strcpy(M[nm - 1].by, W.by);
            transcript(W.by, W.text);
        }
        unwrite();
        relay_cancel(t);
    }
    go_at = 0;
    str_copy(last_sent, sizeof last_sent, text);
    add_msg(M_USER, last_sent);
    transcript("YOU", last_sent);
    if (netm_ready()) send_now();
    else { queued = 1; sent_t = now; relayout(); }
}

void silence_go(const char *go) { str_copy(go_to, sizeof go_to, go); go_where(); }

static void reset_cb(const RelayResult *r, void *u) { (void)r; (void)u; }

static void new_chat(void) {
    int t = ticket;
    ticket = 0;
    if (t) relay_cancel(t);
    queued = 0;
    go_at = 0;
    unwrite();
    if (nm && netm_ready()) {                  /* let the Toughbook forget the old conversation */
        static char rbuf[64];
        char hdr[64];
        snprintf(hdr, sizeof hdr, "X-AE-Conv: %s\r\n", conv);
        relay_req(RP_LIST, 0, "POST", "/claude/reset", hdr, NULL, 0, rbuf, sizeof rbuf, NULL, reset_cb, NULL);
    }
    for (int i = 0; i < nm; i++) { free(M[i].text); free(M[i].ls); free(M[i].ll); }
    nm = 0;
    new_conv();
    scroll = scroll_target = 0;
    relayout();
}

static void init(void) { new_conv(); }
static void enter(void) { go_at = 0; }
static int wants(void) { return 1; }

static int modal(void) { return composing; }

static void open_compose(void) {
    fw_init(&FW, draft, sizeof draft, FW_MULTILINE | FW_PREDICT | FW_AUTOCAP | FW_CANCEL, "send");
    fw_set(&FW, draft);
    composing = 1;
}

static int net_failed(void) {
    int s = netm_state();
    return s == NS_NO_RELAY || s == NS_NEED_KEY || s == NS_WIFI_FAILED || s == NS_INIT_FAILED || s == NS_NO_PROFILE || s == NS_SWITCH_OFF ||
           (s == NS_OFF && !CFG.wifi_auto);
}

static void modal_input(Input *in) {
    wake_ai();
    int r = fw_input(&FW, in);
    if (r == FW_CANCELLED) { composing = 0; return; }       /* the draft is kept */
    if (r != FW_DONE) return;
    /* trim */
    int n = FW.len;
    while (n > 0 && (draft[n - 1] == ' ' || draft[n - 1] == '\n')) n--;
    draft[n] = 0;
    if (!n) { composing = 0; return; }
    fw_save_words();
    str_copy(last_sent, sizeof last_sent, draft);
    add_msg(M_USER, last_sent);
    transcript("YOU", last_sent);
    draft[0] = 0;
    composing = 0;
    if (netm_ready()) send_now();
    else { queued = 1; sent_t = now; relayout(); }
}

static void input(Input *in) {
    uint32_t pr = in->pressed;
    if (go_at && now > go_at) { go_where(); return; }
    wake_ai();
    writing();
    /* a queued message goes out once the Toughbook answers */
    if (queued) {
        if (netm_ready()) { queued = 0; send_now(); }
        else if (net_failed() && now - sent_t > 1.0f) {
            queued = 0;
            char m[330];
            NetDiag d;
            netm_diag(&d);
            snprintf(m, sizeof m, "Not sent. %s. %s Then X opens your message again.", d.what, d.todo);
            add_msg(M_ERROR, m);
            str_copy(draft, sizeof draft, last_sent);
            relayout();
        }
    }
    int mv = key_repeat(&rep, in, B_UP, B_DOWN, 0.3f, 0.05f);
    if (mv) {
        scroll_target += mv * 36;
        follow = 0;
        sfx(SFX_MOVE);
    }
    if (pr & B_CROSS) { sfx(SFX_SELECT); open_compose(); }
    if (pr & B_TRIANGLE) { sfx(SFX_SELECT); new_chat(); say("New chat", C_GREEN); }
    if ((pr & B_CIRCLE) && (ticket || queued)) {
        sfx(SFX_BACK);
        if (ticket) relay_cancel(ticket);
        else { queued = 0; add_msg(M_NOTE, "Not sent. X opens your message again."); str_copy(draft, sizeof draft, last_sent); }
    } else if (pr & B_CIRCLE) { sfx(SFX_BACK); go_page(PG_HOME); }
}

static void draw_bubble(Msg *m, float y, float enter) {
    (void)enter;
    float w = m->w;
    if (m->role == M_USER) {
        float bw = w + 24, x = 468 - bw;
        if (TH->light && !TH->cut) gfx_rrect(x + 3, y + 3, bw, m->h, 10, TH->ink, TH->ink);
        if (TH->cut) gfx_rrect(x, y, bw, m->h, 7, TH->ink, TH->ink);
        else gfx_rrect(x, y, bw, m->h, 10, C_PINK, C_VIOLET);
        for (int i = 0; i < m->n; i++) {
            char line[512];
            int L = m->ll[i] < 511 ? m->ll[i] : 511;
            memcpy(line, m->text + m->ls[i], L);
            line[L] = 0;
            gfx_text(F_BODY, x + 12, y + 18 + i * LH, line, RGB(255, 255, 255), ALIGN_L);
        }
    } else if (m->role == M_ANSWER) {
        float bw = w + 24;
        if (bw < 120) bw = 120;
        float x = 34;
        gfx_disc(18, y + 12, 11, col_alpha(C_VIOLET, TH->light ? 0.2f : 0.3f));
        art_icon(AI_SILENCE, 18, y + 12.5f, 14, 0);
        panel(x, y, bw, m->h);
        gfx_text(F_SMALL, x + 12, y + 13, m->by, say_col(!strcmp(m->by, "CLAUDE") ? C_BLUE : !strcmp(m->by, "SILENCE") ? C_VIOLET : C_AMBER), ALIGN_L);
        for (int i = 0; i < m->n; i++) {
            char line[512];
            int L = m->ll[i] < 511 ? m->ll[i] : 511;
            memcpy(line, m->text + m->ls[i], L);
            line[L] = 0;
            float ly = y + 30 + i * LH;
            if (ly < 20 || ly > 262) continue;
            gfx_text(F_BODY, x + 12, ly, line, C_TEXT, ALIGN_L);
        }
    } else {
        uint32_t c = m->role == M_ERROR ? C_RED : C_DIM;
        float bw = w + 34, x = 240 - bw / 2;
        if (TH->light) gfx_rrect(x, y, bw, m->h, 8, RGB(255, 255, 255), RGB(255, 255, 255));
        gfx_rrect(x, y, bw, m->h, 8, col_alpha(c, 0.14f), col_alpha(c, 0.08f));
        gfx_rrect_line(x, y, bw, m->h, 8, 1, col_alpha(c, 0.5f));
        gfx_spr(m->role == M_ERROR ? &I_ALERT : &I_CHECK, x + 6, y + 4, 12, 12, c);
        for (int i = 0; i < m->n; i++) {
            char line[512];
            int L = m->ll[i] < 511 ? m->ll[i] : 511;
            memcpy(line, m->text + m->ls[i], L);
            line[L] = 0;
            gfx_text(F_BODY, x + 22, y + 14 + i * LH, line, m->role == M_ERROR ? col_mix(c, C_TEXT, 0.3f) : C_DIM, ALIGN_L);
        }
    }
}

static void draw_thinking(float y) {
    int secs = queued ? 0 : (int)((plat_ms() - sent_ms) / 1000), slow = secs >= 12;     /* the AI may have to load first */
    float x = 34, h = 40;
    char t[110];
    if (queued) snprintf(t, sizeof t, "waiting for the connection");
    else if (step_now[0]) snprintf(t, sizeof t, "%s  %ds", step_now, secs);
    else snprintf(t, sizeof t, "%s%s  %ds%s", who_now, who_now[0] ? " is thinking" : "thinking", secs, slow ? "   the first answer can take a minute" : "");
    float bw = gfx_text_w(F_SMALL, t) + 76;
    if (bw < 200) bw = 200;
    gfx_disc(18, y + 12, 11, col_alpha(C_VIOLET, 0.3f));
    art_icon(AI_SILENCE, 18, y + 12.5f, 14, 0);
    panel(x, y, bw, h);
    fx_glow(x + 40, y + 20, 50, C_VIOLET, 0.12f + 0.08f * sinf(now * 3));
    for (int k = 0; k < 3; k++) {
        float b = sinf(now * 6 - k * 0.7f);
        gfx_disc(x + 18 + k * 12, y + 22 - b * 3, 3.2f, col_mix(C_VIOLET, C_PINK, 0.5f + 0.5f * b));
    }
    gfx_text(F_SMALL, x + 58, y + 18, t, C_DIM, ALIGN_L);
    hint_btn(x + 56, y + 27.5f, 2, "stops waiting");          /* the CIRCLE button icon, not a letter O */
}

/* the answer grows, with a light where the next word comes */
static void draw_writing(float y, float enter) {
    draw_bubble(&W, y, enter);
    int k = W.n - 1, L = k < 0 ? 0 : W.ll[k] < 511 ? W.ll[k] : 511;
    char line[512];
    memcpy(line, W.text + (k < 0 ? 0 : W.ls[k]), L);
    line[L] = 0;
    float ly = y + 30 + (k < 0 ? 0 : k) * LH;
    if (ly > 40 && ly < 262) gfx_rrect(34 + 12 + gfx_text_w(F_BODY, line) + 4, ly - 9, 5, 11, 2, col_alpha(C_PINK, 0.65f + 0.35f * sinf(now * 7)), col_alpha(C_VIOLET, 0.65f + 0.35f * sinf(now * 7)));
}

static void first_card(float x, float y, float w, float h) {
    float cx = x + w / 2, ww = art_word_w(24, "PC AI");
    panel(x, y, w, h);
    art_wave(x + 34, y + 36, w - 68, 34, 0.55f + 0.45f * sinf(now * 0.9f));
    art_word(cx - ww / 2, y + 64, 24, "PC AI", C_TEXT);
    gfx_text(F_HEAD, cx, y + 113, "Talk to the PC AI", C_TEXT, ALIGN_C);
    gfx_text(F_SMALL, cx, y + 131, "X writes a message. Or hold SQUARE and just say it.", C_DIM, ALIGN_C);
    gfx_text(F_SMALL, cx, y + 145, "\"Open YouTube\", \"show my screen\", \"play my music\", or any question", C_DIM, ALIGN_C);
    char t[60];
    snprintf(t, sizeof t, who_now[0] ? "Ready: %s" : "Each chat is kept on this card.", who_now);
    float tw = gfx_text_w(F_SMALL, t);
    if (who_now[0]) gfx_disc(cx - tw / 2 - 8, y + 161, 3.2f, C_GREEN);
    gfx_text(F_SMALL, cx, y + 164, t, who_now[0] ? C_TEXT : C_DIM, ALIGN_C);
}

static void draw(float enter) {
    const float top = 38, bottom = 244, view = bottom - top;
    if (nm == 0 && !ticket && !queued) {
        float a = ease_out(enter * 3);
        gfx_layer(0, (1 - a) * 10, a);
        if (!netm_ready() && !netm_busy()) net_card(70, 52, 340, 176);
        else first_card(60, 50, 360, 180);
        gfx_layer(0, 0, 1);
        return;
    }
    float maxs = content_h - view;
    if (maxs < 0) maxs = 0;
    if (follow) scroll_target = maxs;
    float last = W.text ? W.h : nm && !ticket && !queued && M[nm - 1].role == M_ANSWER ? M[nm - 1].h : 0;
    if (follow == 1 && last && scroll_target > content_h - last - 16) scroll_target = content_h - last - 16;      /* an answer is read from its first line */
    if (scroll_target > maxs) { scroll_target = maxs; follow = 2; }                  /* scrolled to the end by hand: stay there */
    if (scroll_target < 0) scroll_target = 0;
    scroll = approach(scroll, scroll_target, 1 / 60.f, 14);
    gfx_clip(0, (int)top, SCR_W, (int)view);
    float y = top + 8 - scroll;
    for (int i = 0; i < nm; i++) {
        Msg *m = &M[i];
        if (y + m->h > top - 4 && y < bottom + 4) draw_bubble(m, y, enter);
        y += m->h + 8;
    }
    if (W.text) draw_writing(y, enter);
    else if (ticket || queued) draw_thinking(y);
    gfx_noclip();
    scroll_thumb(474, top + 4, view - 8, view, content_h, scroll);
}

static void modal_draw(void) {
    sheet_bar(&I_CHAT, "Write to the PC AI", NULL);
    char info[48];
    snprintf(info, sizeof info, "%d / %d", FW.len, (int)sizeof draft - 1);
    gfx_text(F_SMALL, 400, 16, info, C_DIM, ALIGN_R);
    const char *ln = fw_layer_name(&FW);
    int plain = !strcmp(ln, "abc");
    gfx_rrect(434, 5, 36, 15, 7.5f, plain ? C_FAINT : C_PINK, plain ? C_FAINT : C_VIOLET);
    gfx_text(F_SMALL, 452, 16, ln, RGB(255, 255, 255), ALIGN_C);
    /* last reply as context */
    float py = 30;
    for (int i = nm - 1; i >= 0; i--)
        if (M[i].role == M_ANSWER && M[i].n > 0) {
            char line[512];
            int k = M[i].n - 1, L = M[i].ll[k] < 511 ? M[i].ll[k] : 511;
            memcpy(line, M[i].text + M[i].ls[k], L);
            line[L] = 0;
            gfx_spr(&I_CHAT, 10, py + 1, 11, 11, C_VIOLET);
            gfx_text_fit(F_SMALL, 26, py + 10, 440, line, C_FAINT);
            py += 14;
            break;
        }
    panel(8, py, 464, 146 - py);
    fw_draw_box(&FW, 22, py + 8, 438, 146 - py - 14, LH, "Type your message. Hold START to send it");
    fw_draw_keys(&FW, 150);
    fw_draw_hold(&FW, 240, 90);
}

static float hints(float x) {
    x = hint_btn(x, 259, 0, "write");
    x = hint_btn(x, 259, 1, "hold: talk");
    x = hint_btn(x, 259, 3, "new chat");
    return hint_btn(x, 259, 2, ticket || queued ? "stop" : "home");
}

static int busy(void) { return ticket != 0 || queued; }

const PageOps SILENCE_PAGE = {init, enter, draw, input, modal, modal_draw, modal_input, wants, hints, busy};
