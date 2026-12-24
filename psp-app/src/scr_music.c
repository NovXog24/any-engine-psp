/* MUSIC: Spotify, which plays on the Toughbook and sounds here (scr_view.c), the Toughbook's own library (GET /music/list + covers) and the songs on the card (ms0:/MUSIC),
 * downloads (GET /music/get -> ms0:/MUSIC/<Artist> - <Title>.mp3, .part + rename by the net module)
 * and the player (hardware MP3 decoder, audio.c). Playback continues on every other page; the footer
 * shows what is playing.
 *   UP/DOWN pick   X download (LIBRARY) / play (ON PSP)   SQUARE play-pause
 *   LEFT/RIGHT tap = previous / next, hold = seek   TRIANGLE switch list   CIRCLE stop / cancel download */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <strings.h>
#include "ui.h"
#include "relay.h"
#include "img.h"
#include "jobs.h"
#include "audio.h"

typedef struct { char id[16], title[64], artist[64], album[64]; int secs, size_kb; } LibItem;
#define MAXLIB 300
static LibItem *LIB;
static int nlib, lib_state, lib_ticket;            /* 0 not loaded, 1 loading, 2 ok, -1 error */
static char lib_err[160];
static char lib_buf[49152];

#define MAXLOCAL MAXTRACKS
static Track *LOC, *SCN;
static int nloc, nscn;
static volatile int scan_state;
static long apic_off[MAXLOCAL], apic_len[MAXLOCAL], scn_apic_off[MAXLOCAL], scn_apic_len[MAXLOCAL];

/* downloads: one at a time, a short queue behind it */
static int dq[16], dq_n, dl_ticket, dl_idx = -1;
static char dl_err[256], dl_path[320];

enum { LIBRARY, ON_PSP, SPOTIFY };
static int tab = SPOTIFY, sel[2];
static float tab_anim = -1, list_scroll[2], hold_lr, scrub_pos;
static int scrubbing;
static Repeat rep;
static const char *TABS[3] = {"SPOTIFY", "TOUGHBOOK", "ON PSP"};     /* on screen in this order */

/* ------------------------------------------------------------------ helpers */
static void file_name_for(const LibItem *it, char *out, int n) {
    char raw[160], nm[120];
    if (it->artist[0]) snprintf(raw, sizeof raw, "%s - %s", it->artist, it->title);
    else snprintf(raw, sizeof raw, "%s", it->title);
    safe_name(nm, 100, raw);
    if (!nm[0]) snprintf(nm, sizeof nm, "track %s", it->id);
    snprintf(out, n, "%s/%s.mp3", P_MUSIC, nm);
}

static int on_card(const LibItem *it) {
    char p[320];
    file_name_for(it, p, sizeof p);
    return plat_file_size(p) > 0;
}

/* COVERS/music_map.txt: "<file name>|<relay music id>" so songs on the card keep their relay cover */
static void map_add(const char *file, const char *id) {
    char p[360];
    mkdirs(P_COVERS);
    snprintf(p, sizeof p, "%s/music_map.txt", P_COVERS);
    FILE *f = fopen(p, "a");
    if (!f) return;
    const char *base = strrchr(file, '/');
    fprintf(f, "%s|%s\n", base ? base + 1 : file, id);
    fclose(f);
}

static void map_lookup(char *map, const char *file, char *id, int n) {
    id[0] = 0;
    if (!map) return;
    const char *base = strrchr(file, '/');
    base = base ? base + 1 : file;
    const char *p = map;
    char line[300];
    while (p) {
        p = next_line(p, line, sizeof line);
        char *bar_ = strrchr(line, '|');
        if (!bar_) continue;
        *bar_ = 0;
        if (!strcasecmp(line, base)) str_copy(id, n, bar_ + 1);
    }
}

/* ------------------------------------------------------------------ library */
static void lib_cb(const RelayResult *r, void *u) {
    (void)u;
    lib_ticket = 0;
    const char *rest;
    if (!relay_text_ok(r, &rest, lib_err, sizeof lib_err)) { lib_state = -1; return; }
    if (!LIB) LIB = (LibItem *)malloc(sizeof(LibItem) * MAXLIB);
    if (!LIB) { lib_state = -1; snprintf(lib_err, sizeof lib_err, "out of memory"); return; }
    char line[400];
    const char *p = next_line(rest, line, sizeof line);
    int n = atoi(line);
    nlib = 0;
    for (int i = 0; i < n && p && nlib < MAXLIB; i++) {
        p = next_line(p, line, sizeof line);
        char *f[6] = {line, 0, 0, 0, 0, 0};
        int k = 1;
        for (char *q = line; *q && k < 6; q++) if (*q == '|') { *q = 0; f[k++] = q + 1; }
        if (k < 6) continue;
        LibItem *it = &LIB[nlib++];
        ascii_clean(it->id, sizeof it->id, f[0]);
        ascii_clean(it->title, sizeof it->title, f[1]);
        ascii_clean(it->artist, sizeof it->artist, f[2]);
        ascii_clean(it->album, sizeof it->album, f[3]);
        it->secs = atoi(f[4]);
        it->size_kb = atoi(f[5]);
    }
    lib_state = 2;
    if (sel[0] >= nlib) sel[0] = nlib ? nlib - 1 : 0;
}

static void load_library(void) {
    if (lib_ticket || !netm_ready()) return;
    lib_state = 1;
    lib_ticket = relay_req(RP_LIST, 0, "GET", "/music/list", NULL, NULL, 0, lib_buf, sizeof lib_buf, NULL, lib_cb, NULL);
    if (lib_ticket < 0) { lib_ticket = 0; lib_state = -1; snprintf(lib_err, sizeof lib_err, "request queue full"); }
}

/* ------------------------------------------------------------------ the card (JQ_IO) */
static char *scan_map;
static void scan_file(const char *dir, const char *name) {
    size_t L = strlen(name);
    if (nscn >= MAXLOCAL || L < 5 || strcasecmp(name + L - 4, ".mp3")) return;
    Track *t = &SCN[nscn];
    memset(t, 0, sizeof *t);
    snprintf(t->path, sizeof t->path, "%s/%s", dir, name);
    Mp3Info mi;
    if (mp3_probe(t->path, &mi) != 0) return;
    if (mi.title[0]) str_copy(t->title, sizeof t->title, mi.title);
    else { char b[64]; ascii_clean(b, sizeof b, name); b[strlen(b) > 4 ? strlen(b) - 4 : 0] = 0; str_copy(t->title, sizeof t->title, b); }
    str_copy(t->artist, sizeof t->artist, mi.artist);
    t->dur = mi.duration;
    map_lookup(scan_map, t->path, t->music_id, sizeof t->music_id);
    scn_apic_off[nscn] = mi.pic_off;
    scn_apic_len[nscn] = mi.pic_len;
    nscn++;
}
static void top_cb(const char *name, void *u) { (void)u; scan_file(P_MUSIC, name); }
static char sub_dir[320];
static void sub_cb(const char *name, void *u) { (void)u; scan_file(sub_dir, name); }
static char subs[32][64];
static int nsubs;
static void dir_cb(const char *name, void *u) { (void)u; if (nsubs < 32 && strlen(name) < 64) str_copy(subs[nsubs++], 64, name); }
static int cmp_track(const void *a, const void *b) {
    const Track *x = (const Track *)a, *y = (const Track *)b;
    if (!x->artist[0] != !y->artist[0]) return x->artist[0] ? -1 : 1;     /* untagged files last */
    int c = strcasecmp(x->artist, y->artist);
    return c ? c : strcasecmp(x->title, y->title);
}

static void scan_job(void *arg) {
    (void)arg;
    nscn = 0;
    nsubs = 0;
    char p[360];
    snprintf(p, sizeof p, "%s/music_map.txt", P_COVERS);
    scan_map = load_file(p, 0);
    plat_list(P_MUSIC, top_cb, NULL);
    plat_list_dirs(P_MUSIC, dir_cb, NULL);
    for (int i = 0; i < nsubs; i++) {
        snprintf(sub_dir, sizeof sub_dir, "%s/%s", P_MUSIC, subs[i]);
        plat_list(sub_dir, sub_cb, NULL);
    }
    free(scan_map);
    scan_map = NULL;
    /* sort tracks together with their picture offsets */
    for (int i = 1; i < nscn; i++)
        for (int j = i; j > 0 && cmp_track(&SCN[j - 1], &SCN[j]) > 0; j--) {
            Track t = SCN[j]; SCN[j] = SCN[j - 1]; SCN[j - 1] = t;
            long o = scn_apic_off[j]; scn_apic_off[j] = scn_apic_off[j - 1]; scn_apic_off[j - 1] = o;
            long l = scn_apic_len[j]; scn_apic_len[j] = scn_apic_len[j - 1]; scn_apic_len[j - 1] = l;
        }
    AT_SET(scan_state, 2);
}

static void rescan(void) {
    if (AT_GET(scan_state) == 1) return;
    if (!SCN) SCN = (Track *)malloc(sizeof(Track) * MAXLOCAL);
    if (!LOC) LOC = (Track *)malloc(sizeof(Track) * MAXLOCAL);
    if (!SCN || !LOC) return;
    AT_SET(scan_state, 1);
    if (job_post(JQ_IO, scan_job, NULL) != 0) AT_SET(scan_state, 0);
}

/* embedded cover art (APIC) for songs that did not come from the relay */
typedef struct { int slot; long off, len; char path[200]; } ArtJob;
static void art_job(void *arg) {
    ArtJob *j = (ArtJob *)arg;
    int ok = 0;
    FILE *f = fopen(j->path, "rb");
    unsigned char *b = j->len > 0 && j->len < 2 * 1024 * 1024 ? (unsigned char *)malloc(j->len) : NULL;
    if (f && b && fseek(f, j->off, SEEK_SET) == 0 && fread(b, 1, j->len, f) == (size_t)j->len) {
        int w, h;
        uint32_t *px = img_any(b, (int)j->len, &w, &h);
        if (px) { img_square(px, w, h, thumb_px(j->slot), 64, THUMB_TEX); free(px); ok = 1; }
    }
    if (f) fclose(f);
    free(b);
    thumb_publish(j->slot, ok ? 64 : 0, ok ? 64 : 0, ok ? TH_READY : TH_FAILED);
    free(j);
}

static int track_art(const Track *t, long off, long len) {
    if (t->music_id[0]) return cover_get("music", t->music_id);
    if (len <= 0) return -1;
    char key[64];
    snprintf(key, sizeof key, "apic:%08x", (unsigned)hash_str(t->path));
    int s = thumb_find(key);
    if (s >= 0) return thumb_state(s) == TH_READY ? s : -1;
    s = thumb_claim(key);
    if (s < 0) return -1;
    ArtJob *j = (ArtJob *)malloc(sizeof *j);
    if (!j) { thumb_publish(s, 0, 0, TH_FAILED); return -1; }
    j->slot = s; j->off = off; j->len = len;
    str_copy(j->path, sizeof j->path, t->path);
    if (job_post(JQ_IO, art_job, j) != 0) { free(j); thumb_publish(s, 0, 0, TH_FAILED); }
    return -1;
}

static int playing_art(void) {
    const Track *t = mus_track();
    if (!t) return -1;
    for (int i = 0; i < nloc; i++) if (!strcmp(LOC[i].path, t->path)) return track_art(t, apic_off[i], apic_len[i]);
    return t->music_id[0] ? cover_get("music", t->music_id) : -1;
}

/* ------------------------------------------------------------------ downloads */
static void dl_next(void);
static void dl_cb(const RelayResult *r, void *u) {
    (void)u;
    dl_ticket = 0;
    int i = dl_idx;
    dl_idx = -1;
    char err[160];
    if (r->ok && r->status == 200) {
        if (i >= 0 && i < nlib) {
            map_add(dl_path, LIB[i].id);
            char m[140];
            snprintf(m, sizeof m, "Saved %s", LIB[i].title);
            say(m, C_GREEN);
        }
        rescan();
    } else if (!r->ok && !strcmp(r->err, "cancelled")) {
        say("Download cancelled", C_AMBER);
        dq_n = 0;
    } else {
        const char *rest;
        relay_text_ok(r, &rest, err, sizeof err);
        char m[200];
        snprintf(m, sizeof m, "Download failed: %s", err);
        say(m, C_RED);
    }
    xfer_done(XF_MUSIC);
    dl_next();
}

static void dl_next(void) {
    if (dl_ticket || dq_n == 0) return;
    int i = dq[0];
    memmove(dq, dq + 1, sizeof(int) * (--dq_n));
    if (i < 0 || i >= nlib) { dl_next(); return; }
    if (!mkdirs(P_MUSIC)) { say("Cannot create ms0:/MUSIC", C_RED); dq_n = 0; return; }
    long free_kb = plat_free_kb();                 /* size_kb is the relay's estimate: keep 1 MB spare */
    if (free_kb >= 0 && LIB[i].size_kb + 1024 > free_kb) {
        say("Not enough space on the Memory Stick for this track", C_RED);
        dq_n = 0;
        return;
    }
    file_name_for(&LIB[i], dl_path, sizeof dl_path);
    char q[120], eid[48];
    url_encode(eid, sizeof eid, LIB[i].id);
    snprintf(q, sizeof q, "/music/get?id=%s", eid);
    dl_idx = i;
    dl_ticket = relay_req(RP_USER, RF_HOLD, "GET", q, NULL, NULL, 0, dl_err, sizeof dl_err, dl_path, dl_cb, NULL);
    if (dl_ticket < 0) { dl_ticket = 0; dl_idx = -1; say("Too much at once. Try again", C_RED); }
}

static void queue_download(int i) {
    if (on_card(&LIB[i])) { say("Already on this PSP. TRIANGLE shows it", C_AMBER); return; }
    if (dl_idx == i) return;
    for (int k = 0; k < dq_n; k++) if (dq[k] == i) return;
    if (dq_n >= 16) { say("Download queue is full", C_RED); return; }
    dq[dq_n++] = i;
    if (!dl_ticket) dl_next();
    else say("Queued for download", C_BLUE);
}

static float dl_frac(void) {
    int d, t;
    if (!dl_ticket || !relay_progress(dl_ticket, &d, &t) || t <= 0) return -1;
    return clamp01((float)d / t);
}

/* ------------------------------------------------------------------ page */
static void init(void) {}
static void enter(void) { rescan(); }
static int wants(void) { return tab != ON_PSP || dl_ticket || dq_n; }

static void tick(float dt) {
    (void)dt;
    if (AT_GET(scan_state) == 2) {
        char keep[200] = "";
        if (nloc && sel[1] < nloc) str_copy(keep, sizeof keep, LOC[sel[1]].path);
        memcpy(LOC, SCN, sizeof(Track) * nscn);
        memcpy(apic_off, scn_apic_off, sizeof(long) * nscn);
        memcpy(apic_len, scn_apic_len, sizeof(long) * nscn);
        nloc = nscn;
        for (int i = 0; i < nloc; i++) if (keep[0] && !strcmp(LOC[i].path, keep)) sel[1] = i;
        if (sel[1] >= nloc) sel[1] = nloc ? nloc - 1 : 0;
        AT_SET(scan_state, 0);
    }
    if (dl_ticket && dl_idx >= 0 && dl_idx < nlib) xfer_report(XF_MUSIC, LIB[dl_idx].title, dl_frac());
    if (cur_page() == PG_MUSIC && tab == 0 && lib_state == 0 && netm_ready()) load_library();
}

static void input(Input *in) {
    uint32_t pr = in->pressed;
    if (pr & B_TRIANGLE) { tab = (tab + 1) % 3; sfx(SFX_MOVE); if (tab == ON_PSP) rescan(); }
    if (tab == SPOTIFY && (pr & B_CROSS)) { sfx(SFX_SELECT); if (netm_ready()) go_page(PG_SPOTIFY); else netm_connect(); return; }
    int n = tab == LIBRARY ? nlib : tab == ON_PSP ? nloc : 0;
    int mv = key_repeat(&rep, in, B_UP, B_DOWN, 0.38f, 0.08f);
    if (mv && n > 0) { sel[tab] = (sel[tab] + mv + n) % n; sfx(SFX_MOVE); }
    if (pr & B_CROSS) {
        if (tab == 0) {
            if (lib_state == 2 && nlib) { sfx(SFX_SELECT); queue_download(sel[0]); }
            else if (!netm_ready()) { sfx(SFX_SELECT); netm_connect(); }
        } else if (nloc) { sfx(SFX_SELECT); mus_play_list(LOC, nloc, sel[1]); }
    }
    if (pr & B_SQUARE) {
        sfx(SFX_SELECT);
        if (mus_active()) mus_toggle();
        else if (nloc && tab == 1) mus_play_list(LOC, nloc, sel[1]);
        else if (nloc) mus_play_list(LOC, nloc, 0);
    }
    if (pr & B_CIRCLE) {
        sfx(SFX_BACK);
        if (dl_ticket) relay_cancel(dl_ticket);
        else if (mus_active()) mus_stop();
        else { go_page(PG_HOME); return; }
    }
    /* LEFT / RIGHT: tap = previous / next, hold = seek */
    if (in->held & (B_LEFT | B_RIGHT)) {
        hold_lr += in->dt;
        if (hold_lr > 0.35f && mus_active()) {
            if (!scrubbing) { scrubbing = 1; scrub_pos = mus_pos(); }
            float speed = 6 + 24 * clamp01((hold_lr - 0.35f) / 2.0f);
            scrub_pos += ((in->held & B_RIGHT) ? 1 : -1) * speed * in->dt;
            float d = mus_dur();
            if (scrub_pos < 0) scrub_pos = 0;
            if (d > 0 && scrub_pos > d - 1) scrub_pos = d - 1;
        }
    } else if (in->released & (B_LEFT | B_RIGHT)) {
        if (scrubbing) { mus_seek_to(scrub_pos); sfx(SFX_SELECT); }
        else if (hold_lr > 0 && mus_count() > 0) { if (in->released & B_RIGHT) mus_next(); else mus_prev(); sfx(SFX_MOVE); }
        scrubbing = 0;
        hold_lr = 0;
    } else { hold_lr = 0; scrubbing = 0; }
}

static void status_card(float x, float y, float w, float h) {
    int s = netm_state();
    if (s == NS_PAIRED && lib_state == -1) { message_card(x, y, w, h, &I_ALERT, C_RED, "Library not available", lib_err); return; }
    if (s == NS_PAIRED) {
        panel(x, y, w, h);
        spinner(x + w / 2, y + h / 2 - 10, 10, C_GREEN);
        gfx_text(F_BODY, x + w / 2, y + h / 2 + 22, "Loading the library", C_DIM, ALIGN_C);
        return;
    }
    net_card(x, y, w, h);                   /* TRIANGLE: the songs on this PSP work without the connection */
}

static void list_frame(int which, int n, float *scroll, float top, float view, float rh) {
    float target = sel[which] * rh - (view - rh) / 2, maxs = n * rh - view;
    if (target > maxs) target = maxs;
    if (target < 0) target = 0;
    *scroll = approach(*scroll, target, 1 / 60.f, 14);
}

static void draw_player(float enter) {
    float rx = 304, rw = 166, top = 64, h = 178;
    float a = ease_out(enter * 3 - 0.2f);
    gfx_layer(0, (1 - a) * 10, a);
    panel(rx, top, rw, h);
    const Track *t = mus_track();
    int st = mus_state();
    float cx = rx + rw / 2;
    if (!t) {
        cover_placeholder(cx - 36, top + 14, 72, "idle", &I_MUSIC);
        gfx_text(F_HEAD, cx, top + 108, "Nothing playing", C_TEXT, ALIGN_C);
        gfx_text(F_SMALL, cx, top + 124, nloc ? "X on a song plays it" : "get songs from TOUGHBOOK", C_FAINT, ALIGN_C);
        gfx_layer(0, 0, 1);
        return;
    }
    int slot = playing_art();
    float pulse = st == MUS_PLAYING ? 1 + 0.03f * mus_level() : 1;
    float cs = 72 * pulse;
    if (st == MUS_PLAYING) fx_glow(cx, top + 50, 60, C_GREEN, 0.15f + 0.25f * mus_level());
    if (TH->light) gfx_rrect(cx - cs / 2 + 3, top + 14 + 3, cs, cs, 9, TH->ink, TH->ink);
    if (!thumb_draw(slot, cx - cs / 2, top + 14, cs, cs, RGB(255, 255, 255))) cover_placeholder(cx - cs / 2, top + 14, cs, t->title, &I_MUSIC);
    gfx_text_fit(F_HEAD, rx + 10, top + 104, rw - 20, t->title, C_TEXT);
    gfx_text_fit(F_SMALL, rx + 10, top + 118, rw - 20, t->artist[0] ? t->artist : "unknown artist", C_DIM);
    float d = mus_dur(), p = scrubbing ? scrub_pos : mus_pos();
    bar(rx + 10, top + 128, rw - 20, 5, d > 0 ? p / d : 0, C_GREEN, C_BLUE);
    char a1[16], a2[16];
    fmt_time(a1, sizeof a1, p);
    fmt_time(a2, sizeof a2, d);
    gfx_text(F_SMALL, rx + 10, top + 145, a1, scrubbing ? say_col(C_PINK) : C_FAINT, ALIGN_L);
    gfx_text(F_SMALL, rx + rw - 10, top + 145, a2, C_FAINT, ALIGN_R);
    if (st == MUS_LOADING) spinner(cx, top + 141, 5, C_GREEN);
    else eq_bars(cx - 10, top + 135, 20, 12, mus_level(), st == MUS_PLAYING, C_GREEN);
    /* transport */
    float ty = top + 162;
    gfx_spr(&I_PREV, cx - 46, ty - 8, 16, 16, C_DIM);
    gfx_disc(cx, ty, 11, st == MUS_PLAYING ? C_GREEN : col_alpha(C_GREEN, 0.7f));
    gfx_spr(st == MUS_PLAYING ? &I_PAUSE : &I_PLAY, cx - 7, ty - 7, 14, 14, RGB(255, 255, 255));
    gfx_spr(&I_NEXT, cx + 30, ty - 8, 16, 16, C_DIM);
    char pos[24];
    snprintf(pos, sizeof pos, "%d/%d", mus_index() + 1, mus_count());
    gfx_text(F_SMALL, rx + rw - 8, ty + 4, pos, C_FAINT, ALIGN_R);
    gfx_layer(0, 0, 1);
}

static void draw_library(float enter) {
    const float lx = 10, lw = 284, top = 64, view = 178, rh = 44;
    if (lib_state != 2) { status_card(lx, top, lw, view); return; }
    if (nlib == 0) { message_card(lx, top, lw, view, &I_MUSIC, C_FAINT, "The library is empty", "Put mp3, m4a or flac files without copy protection into the relay's music folder on the Toughbook."); return; }
    list_frame(0, nlib, &list_scroll[0], top, view, rh);
    gfx_clip((int)lx - 4, (int)top - 2, (int)lw + 10, (int)view + 4);
    for (int i = 0; i < nlib; i++) {
        float y = top + i * rh - list_scroll[0];
        if (y > top + view || y + rh < top) continue;
        float ap = ease_out((enter - i * 0.04f) * 3.2f);
        gfx_layer(0, (1 - ap) * 12, ap);
        const LibItem *it = &LIB[i];
        int s = i == sel[0];
        if (s) panel_sel(lx + 2, y, lw - 4, rh - 4, 8);
        else panel(lx, y, lw - 4, rh - 4);
        int slot = cover_get("music", it->id);
        if (!thumb_draw(slot, lx + 6, y + 4, 32, 32, RGB(255, 255, 255))) cover_placeholder(lx + 6, y + 4, 32, it->id, &I_MUSIC);
        gfx_text_fit(F_BODY, lx + 46, y + 17, lw - 118, it->title, C_TEXT);
        char sub[140];
        snprintf(sub, sizeof sub, "%s%s%s", it->artist, it->album[0] ? "  -  " : "", it->album);
        gfx_text_fit(F_SMALL, lx + 46, y + 31, lw - 118, sub, C_FAINT);
        char tm[16];
        fmt_time(tm, sizeof tm, (float)it->secs);
        gfx_text(F_SMALL, lx + lw - 14, y + 17, tm, C_DIM, ALIGN_R);
        if (dl_idx == i) {
            float fr = dl_frac();
            bar(lx + lw - 70, y + 25, 56, 4, fr < 0 ? 0.1f : fr, C_BLUE, C_GREEN);
        } else if (on_card(it)) chip(lx + lw - 12, y + 22, "ON PSP", C_GREEN, ALIGN_R);
        else {
            int q = 0;
            for (int k = 0; k < dq_n; k++) if (dq[k] == i) q = 1;
            if (q) chip(lx + lw - 12, y + 22, "QUEUED", C_BLUE, ALIGN_R);
        }
        gfx_layer(0, 0, 1);
    }
    gfx_noclip();
    scroll_thumb(lx + lw + 1, top, view, view, nlib * rh, list_scroll[0]);
}

static void draw_local(float enter) {
    const float lx = 10, lw = 284, top = 64, view = 178, rh = 40;
    if (nloc == 0) {
        message_card(lx, top, lw, view, &I_MUSIC, C_FAINT, AT_GET(scan_state) == 1 ? "Reading the card" : "No songs on this PSP",
                     "Download from TOUGHBOOK (TRIANGLE), or copy mp3 files to ms0:/MUSIC.");
        return;
    }
    list_frame(1, nloc, &list_scroll[1], top, view, rh);
    const Track *cur = mus_track();
    gfx_clip((int)lx - 4, (int)top - 2, (int)lw + 10, (int)view + 4);
    for (int i = 0; i < nloc; i++) {
        float y = top + i * rh - list_scroll[1];
        if (y > top + view || y + rh < top) continue;
        float ap = ease_out((enter - i * 0.04f) * 3.2f);
        gfx_layer(0, (1 - ap) * 12, ap);
        const Track *t = &LOC[i];
        int s = i == sel[1];
        int playing = cur && !strcmp(cur->path, t->path);
        if (s) panel_sel(lx + 2, y, lw - 4, rh - 4, 8);
        else panel(lx, y, lw - 4, rh - 4);
        int slot = track_art(t, apic_off[i], apic_len[i]);
        if (!thumb_draw(slot, lx + 6, y + 4, 28, 28, RGB(255, 255, 255))) cover_placeholder(lx + 6, y + 4, 28, t->title, &I_MUSIC);
        gfx_text_fit(F_BODY, lx + 42, y + 16, lw - 100, t->title, playing ? say_col(C_GREEN) : C_TEXT);
        gfx_text_fit(F_SMALL, lx + 42, y + 29, lw - 100, t->artist[0] ? t->artist : "unknown artist", C_FAINT);
        char tm[16];
        fmt_time(tm, sizeof tm, t->dur);
        gfx_text(F_SMALL, lx + lw - 14, y + 16, tm, C_DIM, ALIGN_R);
        if (playing) eq_bars(lx + lw - 34, y + 21, 18, 10, mus_level(), mus_state() == MUS_PLAYING, C_GREEN);
        gfx_layer(0, 0, 1);
    }
    gfx_noclip();
    scroll_thumb(lx + lw + 1, top, view, view, nloc * rh, list_scroll[1]);
}

static void draw_spotify(void) {
    if (!netm_ready()) { net_card(10, 64, 284, 178); return; }
    message_card(10, 64, 284, 178, &I_MUSIC, C_GREEN, "Spotify from the Toughbook", "X opens it. The Toughbook plays, you hear it here and steer it with these buttons. It starts by itself; the first time you sign in on the Toughbook.");
}

static void draw(float enter) {
    float x = seg_tabs(10, 40, TABS, 3, (tab + 1) % 3, &tab_anim);
    char t[64] = "";
    if (tab == SPOTIFY) {}
    else if (tab == 0) snprintf(t, sizeof t, lib_state == 2 ? "%d song%s on the Toughbook" : "songs on the Toughbook", nlib, nlib == 1 ? "" : "s");
    else snprintf(t, sizeof t, "%d in ms0:/MUSIC", nloc);
    plate_text(10 + x + 12, 53, t, ALIGN_L);
    plate_text(468, 53, "triangle: other list", ALIGN_R);
    if (tab == LIBRARY) draw_library(enter);
    else if (tab == ON_PSP) draw_local(enter);
    else draw_spotify();
    draw_player(enter);
}

static float hints(float x) {
    x = hint_btn(x, 259, 0, tab == LIBRARY ? "download" : tab == SPOTIFY ? "open" : "play");
    x = hint_btn(x, 259, 1, "pause");
    x = hint_key(x, 259, "< >", "skip/seek");
    return hint_btn(x, 259, 2, dl_ticket ? "cancel" : mus_active() ? "stop" : "home");
}

static int busy(void) {
    if (AT_GET(scan_state) != 0 || lib_ticket || dl_ticket || dq_n) return 1;
    if (tab == 0 && lib_state == 0 && netm_ready()) return 1;
    return 0;
}

const PageOps MUSIC_PAGE = {init, enter, draw, input, NULL, NULL, NULL, wants, hints, busy, tick};
