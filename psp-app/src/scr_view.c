/* The live view: the web, the Toughbook's own screen, Spotify, iCloud and films. Full screen, the same buttons
 * everywhere. live.c brings the picture and the sound and takes the buttons back.
 *
 *   stick     pointer (light tilt: precise, held: faster)   X       left mouse button, as long as it is held
 *   d-pad     scrolls in small steps                        L / R   big steps (web), zoom (Toughbook), previous / next
 *   hold SQUARE and talk: voice.c
 *   CIRCLE    back (web), right click (Toughbook)           SQUARE  keyboard; opens by itself after a tap in a text field
 *   TRIANGLE  address or search words (web), Enter (Toughbook), play / pause (Spotify)
 *   SELECT    everything else                               START   tap: the help line, hold: leave
 *
 * While a video fills the screen, and in films, the buttons are the player's; the stick brings the pointer back. */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <math.h>
#include "ui.h"
#include "relay.h"
#include "live.h"
#include "stream.h"
#include "sound.h"
#include "audio.h"
#include "flower.h"
#include "scr_view.h"

enum { V_WEB, V_DESK, V_SPOTIFY, V_ICLOUD, V_FILM, NV };
#define HAS(k) (1 << (k))
#define WEBS (HAS(V_WEB) | HAS(V_ICLOUD))
#define DESKS (HAS(V_DESK) | HAS(V_SPOTIFY))
static const struct { const char *src, *what; int page, back; } K[NV] = {
    [V_WEB] = {"web", "the web", PG_WEB, PG_HOME},
    [V_DESK] = {"desk", "the Toughbook's screen", PG_SCREEN, PG_HOME},
    [V_SPOTIFY] = {"spotify", "Spotify", PG_SPOTIFY, PG_MUSIC},
    [V_ICLOUD] = {"icloud", "iCloud", PG_ICLOUD, PG_HOME},
    [V_FILM] = {"movie", "the film", PG_FILM, PG_MOVIES},
};
#define HOLD_LEAVE 0.6f

static int on = -1;                             /* the view that is open */
static char first[1100];                        /* WEB: what to open as soon as it is there */
static struct { char id[24], name[100]; int at; } film;
static int tries, dead;                         /* dead: X has to ask for it again */
static uint32_t again_at, on_since, asked_at;
static int mus_paused;

/* what the Toughbook says */
static int news, field_n, field_kind, video, fit, at_s, len_s, got_n, video_told;
static char url[400], title[160], mode[12], hide[12];
static struct { int show; char text[140]; uint32_t col; float t; } load;     /* a download in the web view */
static char game_id[40];                        /* one that GAMES can install now */

/* pointer, view of the desktop, buttons */
static float px = 240, py = 136, stick_t, ptr_t = -10, sent_x, sent_y;
static int sent_b;
static uint32_t sent_ms;
static float dw = 2160, dh = 1440;
static struct { float x, y, z; } cam = {500, 500, 1}, cam_sent = {500, 500, 1};
static uint32_t cam_ms;
static Repeat r_ud, r_lr, r_lrt, r_more;
static int gset;                                /* game buttons: 1 arrows, 2 WASD */
static uint32_t gheld;

/* what is open on top of the picture */
enum { SH_NONE, SH_ADDR, SH_TYPE };
static int sheet, more, more_sel, numbers;
static Flower FW;
static char fbuf[1024];
static float help_t = -10, bar_t = -10, start_hold, fx_t = -10;
static int help = 1, start_armed, fx_dir;
static struct { float x, y, t; } RIP[4] = {{0, 0, -10}, {0, 0, -10}, {0, 0, -10}, {0, 0, -10}};
static int rip_i;

static int is(int kinds) { return on >= 0 && (HAS(on) & kinds); }
static int kind_of(int page) { for (int i = 0; i < NV; i++) if (K[i].page == page) return i; return -1; }
static int live(void) { return lv_state() == LV_ON && netm_ready(); }
static int player(void) { return on == V_FILM || (is(WEBS) && video && fit); }        /* the buttons are the player's */
static int pointer_shown(void) { return on != V_FILM && (!player() || now - ptr_t < 3); }

void view_web(const char *address) { str_copy(first, sizeof first, address); if (cur_page() == PG_WEB) dead = 0; else go_page(PG_WEB); }
void view_film(const char *id, const char *name, int at) {
    str_copy(film.id, sizeof film.id, id);
    str_copy(film.name, sizeof film.name, name);
    film.at = at;
    go_page(PG_FILM);
}

/* ------------------------------------------------------------------ the PIN: only for iCloud, or while the pairing key is used */
static int pin_on, pin_ticket;
static Flower PF;
static char pbuf[16], pmsg[128], pout[200];

static void again(void);
static void pin_shown(const RelayResult *r, void *u) { (void)r; (void)u; }
static void pin_open(void) {
    static char b[300];
    if (!pin_on) relay_req(RP_LIST, RF_SHORT, "GET", "/web/state?pin=1", NULL, NULL, 0, b, sizeof b, NULL, pin_shown, NULL);   /* the Toughbook shows the PIN */
    pin_on = 1;
    fw_init(&PF, pbuf, sizeof pbuf, FW_DIGITS | FW_CANCEL, "unlock");
    PF.allow = "0123456789";
    PF.maxlen = 6;
}

static void pin_cb(const RelayResult *r, void *u) {
    (void)u;
    char e[128];
    pin_ticket = 0;
    memset(pbuf, 0, sizeof pbuf);
    if (relay_text_ok(r, NULL, e, sizeof e)) {
        pmsg[0] = 0;
        pin_on = 0;
        if (on >= 0) again();                              /* not another look at the old answer */
        say("Unlocked", C_GREEN);
        return;
    }
    int silent = !r->ok && (!strcmp(r->err, "cancelled") || !strcmp(r->err, "no answer") || !strcmp(r->err, "timeout"));
    if (silent && !pin_on) return;                         /* cancelled by the owner, or the page was left */
    str_copy(pmsg, sizeof pmsg, strstr(e, "bad pin") ? "Wrong PIN. Try again." : silent ? "No answer. Try again." : e);
    sfx(SFX_ERROR);
    pin_open();
}

static void pin_input(Input *in) {
    if (pin_ticket) {                                      /* the sheet can be left while the Toughbook is asked, too */
        if (in->pressed & (B_SELECT | B_CIRCLE)) { relay_cancel(pin_ticket); pin_on = 0; sfx(SFX_BACK); }
        return;
    }
    int r = fw_input(&PF, in);
    if (r == FW_CANCELLED) { pin_on = 0; return; }
    if (r != FW_DONE) return;
    if (PF.len != 6) { say("The PIN has 6 digits", C_RED); return; }
    pin_ticket = relay_req(RP_USER, RF_SHORT, "POST", "/web/unlock", NULL, pbuf, PF.len, pout, sizeof pout, NULL, pin_cb, NULL);
    if (pin_ticket < 0) { pin_ticket = 0; say("Too much at once. Try again", C_RED); }
}

static void pin_draw(void) {
    char t[80];
    snprintf(t, sizeof t, "Unlock %s", on >= 0 ? K[on].what : "");
    sheet_bar(&I_LOCK, t, "PIN");
    panel(8, 30, 464, 114);
    gfx_text(F_BODY, 22, 50, "Type the 6-digit PIN", C_TEXT, ALIGN_L);
    gfx_text(F_SMALL, 22, 64, "On the computer:  python relay.py show-key", C_DIM, ALIGN_L);
    const float bx = 22;
    for (int i = 0; i < 6; i++) {
        float x = bx + i * 40;
        field_box(x, 76, 32, 34, i == PF.len);
        if (i < PF.len) { char d[2] = {pbuf[i], 0}; gfx_text(F_TITLE, x + 16, 100, d, C_TEXT, ALIGN_C); }
    }
    if (now - PF.reject_t < 0.25f) gfx_rrect_line(bx - 2, 74, 6 * 40 - 4, 38, 8, 2, C_RED);
    if (pin_ticket) { spinner(300, 93, 7, C_PINK); gfx_text(F_SMALL, 316, 97, "asking the Toughbook", C_DIM, ALIGN_L); }
    else if (pmsg[0]) gfx_text_wrap(F_SMALL, 280, 90, 184, 13, 3, pmsg, say_col(C_RED));
    else gfx_text(F_SMALL, 280, 97, PF.len == 6 ? "START unlocks" : "6 digits", PF.len == 6 ? say_col(C_GREEN) : C_FAINT, ALIGN_L);
    gfx_text(F_SMALL, 22, 132, "START unlock   hold SELECT cancel", C_FAINT, ALIGN_L);
    fw_draw_keys(&PF, 150);
    fw_draw_hold(&PF, 440, 120);
}

/* ------------------------------------------------------------------ joining, and coming back by itself */
static uint32_t patch_in;                      /* the view that knows: only what changed, please */
static void join(void) {
    char q[1500];
    int patches = pic_patches(), n = snprintf(q, sizeof q, "src=%s%s", K[on].src, patches ? "&patch=1" : "");
    if (on == V_WEB && first[0]) { memcpy(q + n, "&url=", 6); url_encode(q + n + 5, (int)sizeof q - n - 5, first); }
    if (on == V_FILM) n += snprintf(q + n, sizeof q - n, "&id=%s", film.id);
    if (on == V_FILM && film.at >= 0) snprintf(q + n, sizeof q - n, "&at=%d", film.at);
    lv_open(q);
    news = field_n = 0;
    on_since = 0;
    asked_at = plat_ms();
    if (patches) patch_in = asked_at;
    cam_sent.z = 0;
    sent_b = 0;
}

static void begin(void) {
    lv_close();
    pic_clear();
    tries = dead = 0;
    again_at = plat_ms();
    url[0] = title[0] = mode[0] = hide[0] = game_id[0] = 0;
    video = fit = at_s = len_s = got_n = video_told = 0;
    load.show = 0;
    sheet = more = gset = 0;
    gheld = 0;
    cam.x = cam.y = 500; cam.z = 1;
    px = 240; py = 136;
    help_t = now;
    help = 1;
    cpu_want(1, 1);
    if (mus_state() == MUS_PLAYING) { mus_toggle(); mus_paused = 1; }        /* one sound at a time */
}

static void end(void) {
    lv_close();
    pic_clear();
    if (pin_ticket) relay_cancel(pin_ticket);
    pin_on = sheet = more = 0;
    memset(fbuf, 0, sizeof fbuf);
    pmsg[0] = 0;
    cpu_want(1, 0);
    if (mus_paused && mus_state() == MUS_PAUSED) mus_toggle();
    mus_paused = 0;
}

static void open_sheet(int k) {
    int secret = k == SH_TYPE && is(WEBS) && field_kind == 2;
    sheet = k;
    more = 0;
    fw_init(&FW, fbuf, sizeof fbuf, (secret ? 0 : FW_PREDICT) | FW_NOLEARN | FW_CANCEL,
            k == SH_ADDR ? "open" : is(WEBS) && field_kind == 3 ? "search" : secret ? "enter" : "type");
    FW.maxlen = k == SH_ADDR ? 500 : 1000;
    sfx(SFX_SELECT);
}

static void read_got(const char *s) {           /* <count>|<what>|...|<file name> */
    char b[260], *f[6] = {b, "", "", "", "", ""};
    int n = 1;
    str_copy(b, sizeof b, s);
    for (char *q = b; *q && n < 6; q++) if (*q == '|') { *q = 0; f[n++] = q + 1; }
    int c = atoi(f[0]);
    if (n < 3 || c == got_n) return;
    got_n = c;
    load.show = 1;
    load.t = now;
    load.col = C_BLUE;
    const char *name = f[n - 1];
    if (!strcmp(f[1], "loading")) snprintf(load.text, sizeof load.text, "Loading %.60s  %d%%", name, atoi(f[2]));
    else if (!strcmp(f[1], "game")) {
        str_copy(game_id, sizeof game_id, f[2]);
        snprintf(load.text, sizeof load.text, "%.60s is ready: SELECT, Install the game", f[3]);
        load.col = C_GREEN;
        load.show = 2;
    } else if (!strcmp(f[1], "film")) { snprintf(load.text, sizeof load.text, "%.70s is in MOVIES now", f[2]); load.col = C_GREEN; }
    else if (!strcmp(f[1], "song")) { snprintf(load.text, sizeof load.text, "%.70s is in MUSIC now", f[2]); load.col = C_GREEN; }
    else if (!strcmp(f[1], "file")) { snprintf(load.text, sizeof load.text, "%.70s is on the Toughbook, in downloads", name); load.col = C_GREEN; }
    else { snprintf(load.text, sizeof load.text, "%.50s was not kept: %.60s", name, f[2]); load.col = C_RED; sfx(SFX_ERROR); }
}

static void read_news(void) {
    if (lv_news() == news) return;
    news = lv_news();
    char was[400];
    str_copy(was, sizeof was, url);
    str_copy(url, sizeof url, lv_get("url"));
    str_copy(title, sizeof title, lv_get("title"));
    str_copy(mode, sizeof mode, lv_get("mode"));
    str_copy(hide, sizeof hide, lv_get("hide"));
    if (strcmp(was, url)) { bar_t = now; video_told = 0; }
    video = lv_num("video"); fit = lv_num("fit"); at_s = lv_num("at"); len_s = lv_num("len");
    if (on == V_FILM && live()) film.at = at_s;
    int a = 0, b = 0;
    if (sscanf(lv_get("size"), "%dx%d", &a, &b) == 2 && a > 0 && b > 0) { dw = a; dh = b; }
    if (sscanf(lv_get("field"), "%d:%d", &a, &b) == 2 && a != field_n) {
        int more_taps = a > field_n;
        field_n = a;
        field_kind = b;
        if (more_taps && !sheet && !gset) open_sheet(SH_TYPE);
    }
    if (video == 2 && !fit && !video_told && is(WEBS)) { video_told = 1; say("SELECT, then X: the video fills the screen", C_BLUE); }
    read_got(lv_get("got"));
}

static void leave(void) { sfx(SFX_BACK); go_page(K[on].back); }

static void tick(float dt) {
    (void)dt;
    int k = kind_of(cur_page());
    if (k != on) { if (on >= 0) end(); on = k; if (on >= 0) begin(); }
    if (on < 0) return;
    uint32_t t = plat_ms();
    int s = lv_state();
    if (!netm_ready()) { if (s != LV_OFF) { lv_close(); again_at = t; } dead = 0; return; }        /* HOME's plate says what is wrong */
    pic_tick();
    char m[200];
    int f = lv_said(m, sizeof m);
    if (f) say(m, f == 2 ? C_RED : C_BLUE);
    switch (s) {
    case LV_OFF:
        if (!dead && (int)(t - again_at) >= 0) join();
        break;
    case LV_ON:
        if (!on_since) { on_since = t; if (on == V_WEB) first[0] = 0; }
        if (t - on_since > 8000) tries = 0;
        netm_seen();
        read_news();
        if (patch_in != asked_at && pic_patches() && lv_do("patch 1")) patch_in = asked_at;
        static uint32_t told;                  /* the Toughbook's log can tell later how well it ran */
        if (t - told > 20000) {
            static int last;
            PicNumbers p;
            int ms, gaps, full, power = plat_battery(&full);
            pic_numbers(&p);
            snd_numbers(&ms, &gaps);
            lv_do("note %.1f pictures a second, %d ms each, chip %d, bad %d, sound %d ms, gaps %d, battery %d%s", told ? (p.shown - last) * 1000.0 / (t - told) : 0, p.ms, p.chip, p.bad, ms, gaps, power < 0 ? 0 : power, full ? "+" : "");
            last = p.shown;
            /* the second half: enough to see from the Toughbook what holds it up */
            static int bytes;
            int used, room, piece;
            unsigned err;
            plat_memory(&used, &room, &piece, &err);
            lv_do("note " APP_VERSION " came %d lost %d, patches %d put %d ms asked %d strip %d, %.0f KB/s, soft %d ms, chip %d ms apart %d, heap %d KB, free %d/%d KB, err %08x, wifi %d%%%s", p.came, p.lost, p.patches, p.put_ms, p.asked, p.strip,
                  told ? (p.bytes - bytes) / 1.024 / (t - told) : 0, p.soft_ms, p.chip_ms, p.apart, used, room, piece, err, netm_signal(), plat_wlan_saves() ? ", saves power" : "");
            bytes = p.bytes;
            told = t;
        }
        break;
    case LV_LOST:                               /* back by itself: after 0.5, 1, 2, 4, 4 ... seconds */
        if ((int)(again_at - asked_at) <= 0) {
            again_at = t + (500u << (tries < 3 ? tries : 3));
            if (++tries >= 2) netm_check();
        }
        if ((int)(t - again_at) >= 0) join();
        break;
    case LV_REFUSED:
        if (dead) break;
        dead = 1;
        if (lv_status() == 423) pin_open();
        else if (!lv_status()) { netm_check(); dead = 0; lv_close(); again_at = t + 1500; }
        break;
    case LV_ENDED:
        if (on == V_FILM && !dead && !strcmp(lv_why(), "the end")) { film.at = 0; say("The end", C_BLUE); leave(); }
        dead = 1;
        break;
    }
}

static void again(void) { dead = 0; tries = 0; lv_close(); again_at = plat_ms(); }

/* ------------------------------------------------------------------ the pointer and the view of the desktop */
static float scale(void) { return fminf(SCR_W / dw, SCR_H / dh) * cam.z; }          /* PSP pixels per desktop pixel */

/* the view follows the pointer to the edge: it takes over what it can, the pointer keeps the rest */
static void follow(float *p, float size, float *c, float seen, float whole) {
    const float m = 46;
    float half = 500 * seen / whole, unit = 1000 / (scale() * whole), over = *p < m ? *p - m : *p > size - m ? *p - (size - m) : 0, was = *c;
    *c = fmaxf(half, fminf(1000 - half, *c + over * unit));
    if (over) *p -= (*c - was) / unit;
}

static void move_pointer(Input *in) {
    float mag = sqrtf(in->ax * in->ax + in->ay * in->ay), m = clamp01((mag - 0.2f) / 0.8f), x0 = 0, y0 = 0;
    if (mag > 0.01f && m > 0) {
        stick_t += in->dt;
        ptr_t = now;
        float ramp = clamp01((stick_t - 0.25f) / 0.6f);         /* held: speeds up for long moves */
        float sp = (35 + 380 * m * m) * (1 + 0.8f * ramp * m);  /* light tilt: precise */
        px += in->ax / mag * sp * in->dt;
        py += in->ay / mag * sp * in->dt;
    } else stick_t = 0;
    if (is(DESKS)) {
        float s = scale(), vw = fminf(dw, SCR_W / s), vh = fminf(dh, SCR_H / s);
        follow(&px, SCR_W, &cam.x, vw, dw);
        follow(&py, SCR_H, &cam.y, vh, dh);
        x0 = (SCR_W - vw * s) / 2; y0 = (SCR_H - vh * s) / 2;
    }
    px = fmaxf(x0, fminf(SCR_W - 1 - x0, px));
    py = fmaxf(y0, fminf(SCR_H - 1 - y0, py));
}

static void zoom(int d) {
    static const float Z[] = {1, 1.5f, 2, 3, 4, 6, 8};
    int i = 0;
    while (i < 6 && Z[i] < cam.z - 0.01f) i++;
    i += d;
    if (i < 0 || i > 6) return;
    /* what is under the pointer stays there */
    float s = scale(), vw = fminf(dw, SCR_W / s), vh = fminf(dh, SCR_H / s);
    float X = cam.x * dw / 1000 + (px - SCR_W / 2.f) / s, Y = cam.y * dh / 1000 + (py - SCR_H / 2.f) / s;
    cam.z = Z[i];
    s = scale(); vw = fminf(dw, SCR_W / s); vh = fminf(dh, SCR_H / s);
    cam.x = fmaxf(500 * vw / dw, fminf(1000 - 500 * vw / dw, (X - (px - SCR_W / 2.f) / s) * 1000 / dw));
    cam.y = fmaxf(500 * vh / dh, fminf(1000 - 500 * vh / dh, (Y - (py - SCR_H / 2.f) / s) * 1000 / dh));
    px = SCR_W / 2.f + (X - cam.x * dw / 1000) * s;
    py = SCR_H / 2.f + (Y - cam.y * dh / 1000) * s;
    sfx(SFX_MOVE);
}

/* pointer and view go up: buttons at once, mere moves 30 times a second */
static void send_pointer(int buttons) {
    uint32_t t = plat_ms();
    if (is(DESKS) && (fabsf(cam.x - cam_sent.x) > 0.5f || fabsf(cam.y - cam_sent.y) > 0.5f || cam.z != cam_sent.z) && t - cam_ms > 60) {
        if (lv_do("view %d %d %d", (int)(cam.x + 0.5f), (int)(cam.y + 0.5f), (int)(cam.z * 100 + 0.5f))) { cam_sent = cam; cam_ms = t; }
    }
    int moved = fabsf(px - sent_x) > 0.05f || fabsf(py - sent_y) > 0.05f;
    if (buttons == sent_b && (!moved || t - sent_ms < 33 || now - ptr_t > 5)) return;
    lv_point(px, py, buttons);
    sent_x = px; sent_y = py; sent_b = buttons; sent_ms = t;
}

/* ------------------------------------------------------------------ SELECT: everything else */
enum { M_KEY, M_DO, M_FIT, M_CLEAR, M_MODE, M_GAME1, M_GAME2, M_RIGHT, M_SOUND, M_WHOLE, M_NUMBERS, M_INSTALL };
static const struct { const char *name; int kinds, type; const char *arg; } MORE[] = {
    {"Install the game", WEBS, M_INSTALL, NULL},
    {"Fill the screen: video, game", WEBS, M_FIT, NULL},
    {"Play or pause", HAS(V_SPOTIFY), M_KEY, "PlayPause"},
    {"Enter", WEBS | DESKS, M_KEY, "Enter"},
    {"Backspace", WEBS | DESKS, M_KEY, "Backspace"},
    {"Clear the field", WEBS, M_DO, "clear"},
    {"Next field (Tab)", WEBS | DESKS, M_KEY, "Tab"},
    {"Escape", WEBS | DESKS, M_KEY, "Escape"},
    {"Forward", WEBS, M_DO, "forward"},
    {"Reload", WEBS, M_DO, "reload"},
    {"", WEBS, M_MODE, NULL},
    {"Copy", HAS(V_DESK), M_KEY, "Control+c"},
    {"Paste", HAS(V_DESK), M_KEY, "Control+v"},
    {"Undo", HAS(V_DESK), M_KEY, "Control+z"},
    {"Switch window", HAS(V_DESK), M_KEY, "Alt+Tab"},
    {"Start menu", HAS(V_DESK), M_KEY, "Win"},
    {"Show the desktop", HAS(V_DESK), M_KEY, "Win+d"},
    {"Whole screen", DESKS, M_WHOLE, NULL},
    {"Right click", WEBS, M_RIGHT, NULL},
    {"Game buttons: arrows", WEBS | HAS(V_DESK), M_GAME1, NULL},
    {"Game buttons: WASD", WEBS | HAS(V_DESK), M_GAME2, NULL},
    {"From the beginning", HAS(V_FILM), M_DO, "to 0"},
    {"", WEBS | DESKS | HAS(V_FILM), M_SOUND, NULL},
    {"Speed numbers", WEBS | DESKS | HAS(V_FILM), M_NUMBERS, NULL},
};
#define NMORE ((int)(sizeof MORE / sizeof MORE[0]))
static int more_rows(int *row) {
    int n = 0;
    for (int i = 0; i < NMORE; i++) if (is(MORE[i].kinds) && (MORE[i].type != M_INSTALL || game_id[0])) row[n++] = i;
    return n;
}
static const char *more_name(int i) {
    if (MORE[i].type == M_SOUND) return snd_muted() ? "Sound is off: switch it on" : "Sound is on: switch it off";
    if (MORE[i].type == M_MODE) return !strcmp(mode, "desktop") ? "Show pages like a phone" : "Show pages like a computer";
    if (MORE[i].type == M_FIT && fit) return "Back to the page";
    return MORE[i].name;
}

static void more_do(int i) {
    more = 0;
    sfx(SFX_SELECT);
    switch (MORE[i].type) {
    case M_KEY: lv_key(MORE[i].arg, KEY_TAP_); break;
    case M_DO: lv_do("%s", MORE[i].arg); break;
    case M_FIT: lv_do("fit"); break;
    case M_MODE: lv_do("mode %s", !strcmp(mode, "desktop") ? "mobile" : "desktop"); break;
    case M_GAME1: case M_GAME2: gset = MORE[i].type == M_GAME1 ? 1 : 2; gheld = 0; help_t = now; break;
    case M_RIGHT: lv_point(px, py, LB_RIGHT); lv_point(px, py, 0); break;
    case M_SOUND: snd_mute(!snd_muted()); break;
    case M_WHOLE: cam.x = cam.y = 500; cam.z = 1; break;
    case M_NUMBERS: numbers = !numbers; break;
    case M_INSTALL: games_show(game_id); game_id[0] = 0; load.show = 0; go_page(PG_GAMES); break;
    }
}

static void more_input(Input *in) {
    int row[NMORE], n = more_rows(row), mv = key_repeat(&r_more, in, B_UP, B_DOWN, 0.35f, 0.09f);
    if (more_sel >= n) more_sel = n - 1;
    if (mv) { more_sel = (more_sel + mv + n) % n; sfx(SFX_MOVE); }
    if (in->pressed & (B_CIRCLE | B_SELECT)) { more = 0; sfx(SFX_BACK); }
    else if (in->pressed & B_CROSS) more_do(row[more_sel]);
}

/* ------------------------------------------------------------------ typing */
static void sheet_input(Input *in) {
    int r = fw_input(&FW, in);
    if (r == FW_CANCELLED) { sheet = SH_NONE; memset(fbuf, 0, sizeof fbuf); return; }
    if (r != FW_DONE) return;
    int n = FW.len, addr = sheet == SH_ADDR, enter = !addr && is(WEBS) && field_kind >= 2;
    if (addr) while (n > 0 && fbuf[n - 1] == ' ') n--;
    fbuf[n] = 0;
    sheet = SH_NONE;
    if (n) {
        if (!live()) { say("Not sent: the connection is away for a moment", C_RED); return; }
        if (addr) { lv_do("open %s", fbuf); bar_t = now; }
        else if (!lv_text(fbuf)) say("Too much at once. Try again", C_RED);
        if (is(DESKS)) say("Typed. TRIANGLE presses Enter", C_BLUE);
    }
    if (enter) lv_key("Enter", KEY_TAP_);
    memset(fbuf, 0, sizeof fbuf);
}

/* ------------------------------------------------------------------ spoken words (voice.c) */
const char *view_voice(void) {
    if (on >= 0 && gset) return "";
    return on < 0 || !live() ? NULL : is(DESKS) ? "desk" : is(WEBS) ? "web" : NULL;
}

void view_say(const char *text, const char *go) {
    if (is(DESKS)) { if (!lv_text(text)) say("Too much at once. Try again", C_RED); return; }
    bar_t = now;
    if (on == V_WEB && !strncmp(go, "web ", 4)) lv_do("open %s", go + 4);
    else if (go[0] && strcmp(go, "web")) silence_go(go);
    else lv_do("say %s", text);                 /* into the text field that is open; without one it is searched for */
}

/* ------------------------------------------------------------------ game buttons */
static const struct { uint32_t b; const char *key[2]; } GK[] = {
    {B_UP, {"Up", "w"}}, {B_DOWN, {"Down", "s"}}, {B_LEFT, {"Left", "a"}}, {B_RIGHT, {"Right", "d"}}, {B_CROSS, {"Space", "Space"}},
    {B_CIRCLE, {"Enter", "e"}}, {B_SQUARE, {"z", "r"}}, {B_TRIANGLE, {"x", "f"}}, {B_LTRIGGER, {"Shift", "Shift"}},
};
static void game_input(Input *in) {
    uint32_t h = in->held;
    if (in->pressed & B_SELECT) h = 0;
    for (unsigned i = 0; i < sizeof GK / sizeof GK[0]; i++) {
        uint32_t b = GK[i].b;
        if ((h ^ gheld) & b) lv_key(GK[i].key[gset - 1], h & b ? KEY_DOWN_ : KEY_UP_);
    }
    gheld = h;
    if (in->pressed & B_SELECT) { gset = 0; say("The buttons are normal again", C_BLUE); return; }
    move_pointer(in);
    send_pointer(in->held & B_RTRIGGER ? LB_LEFT : 0);
}

/* ------------------------------------------------------------------ input */
static void scroll(int dx, int dy) {
    lv_scroll(dx, dy);
    if (dy) { fx_t = now; fx_dir = dy > 0 ? 1 : -1; }
}

static void player_input(Input *in) {
    uint32_t pr = in->pressed;
    int lr = key_repeat(&r_lr, in, B_LEFT, B_RIGHT, 0.4f, 0.25f), far = key_repeat(&r_lrt, in, B_LTRIGGER, B_RTRIGGER, 0.4f, 0.35f);
    if (pr || lr || far) bar_t = now;
    if (lr) lv_do("seek %d", lr * 10);
    if (far) lv_do("seek %d", far * (on == V_FILM ? 60 : 30));
    if (pr & (B_CROSS | B_TRIANGLE)) { lv_do("play"); sfx(SFX_SELECT); }
    if (pr & B_CIRCLE) { if (on == V_FILM) leave(); else { lv_do("fit"); sfx(SFX_BACK); } }
}

static void view_input(Input *in) {
    uint32_t pr = in->pressed, held = in->held;
    if (pr & B_START) { start_armed = 1; start_hold = 0; }
    if ((held & B_START) && start_armed) {
        start_hold += in->dt;
        if (start_hold >= HOLD_LEAVE) { start_armed = 0; start_hold = 0; leave(); return; }
    } else {
        if (start_armed && start_hold < 0.3f) { help = now - help_t < 6 ? !help : 1; help_t = now; bar_t = now; }
        start_armed = 0;
        start_hold = 0;
    }
    if (!live()) {                              /* nothing to steer: X does the next step, CIRCLE leaves */
        more = 0;
        if (pr & B_CIRCLE) { leave(); return; }
        if (pr & B_CROSS) {
            sfx(SFX_SELECT);
            if (!netm_ready()) netm_connect();
            else if (lv_state() == LV_REFUSED && lv_status() == 423) pin_open();
            else again();
        }
        return;
    }
    if (more) { more_input(in); return; }
    if (gset) { game_input(in); return; }
    if (pr & B_SELECT) { say_clear(); more = 1; more_sel = 0; sfx(SFX_SELECT); send_pointer(0); return; }
    if (player() && !pointer_shown()) {
        if (on != V_FILM && (in->ax != 0 || in->ay != 0)) ptr_t = now;
        player_input(in);
        return;
    }
    if (on == V_FILM) { player_input(in); return; }
    move_pointer(in);
    send_pointer((held & B_CROSS ? LB_LEFT : 0) | (is(DESKS) && (held & B_CIRCLE) ? LB_RIGHT : 0));
    if (pr & B_CROSS) { RIP[rip_i].x = px; RIP[rip_i].y = py; RIP[rip_i].t = now; rip_i = (rip_i + 1) % 4; ptr_t = now; sfx(SFX_SELECT); }
    int ud = key_repeat(&r_ud, in, B_UP, B_DOWN, 0.3f, 0.07f), lr = key_repeat(&r_lr, in, B_LEFT, B_RIGHT, 0.3f, 0.07f);
    int t = key_repeat(&r_lrt, in, B_LTRIGGER, B_RTRIGGER, 0.35f, on == V_SPOTIFY ? 1.0f : 0.14f);
    if (is(WEBS)) {
        if (ud || lr) scroll(lr * 50, ud * 50);
        if (t) scroll(0, t * 190);
        if (pr & B_TRIANGLE) open_sheet(SH_ADDR);
        if (pr & B_CIRCLE) { if (player()) lv_do("fit"); else lv_do("back"); sfx(SFX_BACK); }
    } else {
        if (ud) scroll(0, ud * 120);
        if (lr) lv_key(lr < 0 ? "Left" : "Right", KEY_TAP_);
        if (t && on == V_DESK) zoom(t);
        if (t && on == V_SPOTIFY) { lv_key(t < 0 ? "PrevTrack" : "NextTrack", KEY_TAP_); sfx(SFX_MOVE); }
        if (pr & B_TRIANGLE) { lv_key(on == V_SPOTIFY ? "PlayPause" : "Enter", KEY_TAP_); sfx(SFX_SELECT); }
    }
    if (pr & B_SQUARE) open_sheet(SH_TYPE);
}

static int modal(void) { return 1; }            /* always full screen */
static void modal_input(Input *in) {
    if (pin_on) pin_input(in);
    else if (sheet) sheet_input(in);
    else view_input(in);
}
static int wants(void) { return 1; }

static int busy(void) {                         /* test harness: something is on its way that ends by itself */
    if (on < 0 || pin_ticket || pic_working() || lv_waiting()) return on >= 0;
    if (!netm_ready()) return netm_busy();
    int s = lv_state();
    return !dead && (s == LV_OFF || s == LV_JOINING || (s == LV_ON && (!news || (!pic_have() && !hide[0]))));
}

/* ------------------------------------------------------------------ drawing */
static void draw_pointer(void) {
    const float S = 20;
    float ox = px - 0.14f * S, oy = py - 0.04f * S;   /* the tip of the arrow is the hot spot */
    gfx_spr(&I_POINTER, ox + 1.5f, oy + 2, S, S, RGBA(0, 0, 0, 110));
    gfx_spr(&I_POINTER, ox, oy, S, S, RGB(255, 255, 255));
    gfx_spr(&I_POINTER_OL, ox, oy, S, S, RGB(16, 14, 26));
}

static void draw_top(float a) {                 /* where we are, and that the line is protected */
    if (a <= 0.02f) return;
    gfx_layer(0, 0, a);
    over_bar(0, 21, 1);
    int ok = live() && pic_have();
    uint32_t c = ok ? C_GREEN : C_AMBER;
    const char *s = ok ? "PROTECTED" : "CONNECTING";
    float x = SCR_W - 8 - gfx_text_w(F_SMALL, s);
    gfx_text(F_SMALL, x, 14, s, c, ALIGN_L);
    gfx_spr(&I_LOCK, x - 14, 4, 12, 12, c);
    x -= 22;
    field_box(5, 2.5f, x - 5, 16, 0);
    float fx = 10, room = x - 16;
    if (on == V_WEB) { gfx_spr(BTN_SPR[3], 9, 5, 11, 11, btn_col(3)); fx = 24; room -= 14; }
    const char *u = is(WEBS) ? url : on == V_FILM ? film.name : title[0] ? title : K[on].what;
    float tw = is(WEBS) && title[0] && url[0] ? gfx_text_w(F_SMALL, title) : 0, uw = gfx_text_w(F_SMALL, u);
    if (tw > room * 0.45f) tw = room * 0.45f;
    if (uw + tw + 12 > room) uw = room - tw - 12;
    gfx_text_fit(F_SMALL, fx, 14, uw + 1, u[0] ? u : "address or search words", u[0] ? C_TEXT : C_FAINT);
    if (tw > 20) gfx_text_fit(F_SMALL, fx + room - tw, 14, tw + 1, title, C_DIM);
    gfx_layer(0, 0, 1);
}

static void draw_help(float a) {
    if (a <= 0.02f) return;
    gfx_layer(0, 0, a);
    over_bar(SCR_H - 21, 21, 0);
    float x = 8, cy = SCR_H - 10;
    if (!live()) {
        int s = lv_state(), pin = netm_ready() && s == LV_REFUSED && lv_status() == 423;
        if (!netm_ready() || dead) x = hint_btn(x, cy, 0, pin ? "type the PIN" : "try now");
        hint_btn(x, cy, 2, on == V_FILM ? "back to the list" : "home");
    } else if (gset) {
        x = hint_key(x, cy, "+", gset == 1 ? "arrows" : "W A S D");
        x = hint_btn(x, cy, 0, "Space");
        x = hint_btn(x, cy, 2, gset == 1 ? "Enter" : "E");
        x = hint_btn(x, cy, 1, gset == 1 ? "Z" : "R");
        x = hint_btn(x, cy, 3, gset == 1 ? "X" : "F");
        x = hint_key(x, cy, "L", "Shift");
        x = hint_key(x, cy, "R", "click");
        hint_key(x, cy, "SELECT", "stop");
    } else if (player()) {
        x = hint_btn(x, cy, 0, "play, pause");
        x = hint_key(x, cy, "< >", "10 s");
        x = hint_key(x, cy, "L R", on == V_FILM ? "1 min" : "30 s");
        x = hint_btn(x, cy, 2, on == V_FILM ? "the list" : "the page");
        hint_key(x, cy, "SELECT", "more");
    } else if (is(WEBS)) {
        x = hint_btn(x, cy, 0, "click");
        x = hint_key(x, cy, "L R", "scroll");
        x = hint_btn(x, cy, 3, "search");
        x = hint_btn(x, cy, 1, "type");
        x = hint_btn(x, cy, 2, "back");
        x = hint_key(x, cy, "SELECT", "more");
        hint_key(x, cy, "hold START", "home");
    } else {
        x = hint_btn(x, cy, 0, "click");
        x = hint_key(x, cy, "L R", on == V_SPOTIFY ? "song" : "zoom");
        x = hint_btn(x, cy, 3, on == V_SPOTIFY ? "play" : "Enter");
        x = hint_btn(x, cy, 1, "type");
        x = hint_btn(x, cy, 2, "right click");
        x = hint_key(x, cy, "SELECT", "more");
        hint_key(x, cy, "hold START", "home");
    }
    gfx_layer(0, 0, 1);
}

static void draw_more(void) {
    int row[NMORE], n = more_rows(row);
    float rh = fminf(19, floorf(224.f / n)), w = 226, h = 24 + n * rh + 20, x = SCR_W - w - 6, y = floorf((SCR_H - h) / 2);
    panel(x, y, w, h);
    gfx_text(F_HEAD, x + 12, y + 18, "More", C_TEXT, ALIGN_L);
    for (int i = 0; i < n; i++) {
        float ry = y + 24 + i * rh;
        if (i == more_sel) panel_sel(x + 5, ry, w - 10, rh - 1, 5);
        gfx_text(F_BODY, x + 14, ry + rh / 2 + 4, more_name(row[i]), i == more_sel ? C_TEXT : C_DIM, ALIGN_L);
    }
    float hx = hint_btn(x + 10, y + h - 11, 0, "do it");
    hint_btn(hx, y + h - 11, 2, "close");
}

static void draw_player_bar(float a) {
    if (a <= 0.02f) return;
    gfx_layer(0, 0, a);
    over_bar(SCR_H - 38, 38, 0);
    char t[16], l[16];
    fmt_time(t, sizeof t, at_s);
    fmt_time(l, sizeof l, len_s);
    gfx_text(F_BODY, 12, SCR_H - 21, t, C_TEXT, ALIGN_L);
    if (len_s) gfx_text(F_BODY, SCR_W - 12, SCR_H - 21, l, C_DIM, ALIGN_R);
    if (len_s) bar(62, SCR_H - 28, SCR_W - 124, 5, (float)at_s / len_s, C_PINK, C_VIOLET);
    float x = hint_btn(62, SCR_H - 10, 0, video == 1 ? "play" : "pause");
    x = hint_key(x, SCR_H - 10, "< >", "10 s");
    x = hint_key(x, SCR_H - 10, "L R", on == V_FILM ? "1 min" : "30 s");
    x = hint_btn(x, SCR_H - 10, 2, on == V_FILM ? "the list" : "the page");
    hint_key(x, SCR_H - 10, "SELECT", "more");
    gfx_layer(0, 0, 1);
}

/* a card in the middle for everything that is in the way of a picture; 0 = nothing is */
static int draw_card(void) {
    const float x = 70, y = 58, w = 340, h = 150;
    int s = lv_state(), code = lv_status();
    char t[80];
    if (!netm_ready()) { net_card(x, y, w, h); return 1; }
    if (s == LV_REFUSED && dead) {
        const char *why = lv_why();
        if (code == 423) { snprintf(t, sizeof t, "The Toughbook asks for its PIN"); message_card(x, y, w, h, &I_LOCK, C_PINK, t, pmsg[0] ? pmsg : "X, then type the 6-digit PIN. On the computer: python relay.py show-key"); }
        else if (code == 404 && on == V_FILM) message_card(x, y, w, h, &I_ALERT, C_AMBER, "This film is not on the Toughbook any more", "CIRCLE goes back to the list.");
        else if (code == 404) message_card(x, y, w, h, &I_ALERT, C_AMBER, "The Toughbook runs the older server program", "It cannot show this yet. Its relay has to be updated; then X works.");
        else if (strstr(why, "stop")) message_card(x, y, w, h, &I_ALERT, C_AMBER, "Stopped on the Toughbook", "Somebody pressed STOP there. X asks again after half a minute.");
        else if (code == 403) message_card(x, y, w, h, &I_ALERT, C_AMBER, "Switched off on the Toughbook",
                                             !strcmp(why, "web disabled") ? "To switch it on there: \"web_enabled\": true in config.json" : !strcmp(why, "screen is off") ? "To switch it on there: python relay.py screen on" : why);
        else message_card(x, y, w, h, &I_ALERT, C_RED, "The Toughbook could not do that", why);
        return 1;
    }
    if (s == LV_ENDED) { message_card(x, y, w, h, &I_ALERT, C_AMBER, strstr(lv_why(), "opened again") ? "Opened again somewhere else" : "The Toughbook ended this view", lv_why()[0] ? lv_why() : "X opens it again."); return 1; }
    if (s == LV_ON && hide[0]) {
        if (!strcmp(hide, "locked")) message_card(x, y, w, h, &I_LOCK, C_AMBER, "The Toughbook is locked", "Sign in to Windows on it. The picture comes back by itself.");
        else message_card(x, y, w, h, &I_LOCK, C_PINK, "Hidden while a password window is open", "The picture comes back by itself when that window is closed on the Toughbook.");
        return 1;
    }
    if (pic_have()) return 0;
    panel(x, y, w, h);
    spinner(x + w / 2, y + h / 2 - 14, 11, C_GREEN);
    snprintf(t, sizeof t, "Opening %s", on >= 0 ? K[on].what : "");
    gfx_text(F_BODY, x + w / 2, y + h / 2 + 20, t, C_TEXT, ALIGN_C);
    if (tries > 1) gfx_text_fit(F_SMALL, x + 14, y + h / 2 + 36, w - 28, lv_why(), say_col(C_AMBER));
    else if (is(WEBS) && plat_ms() - asked_at > 3000) gfx_text(F_SMALL, x + w / 2, y + h / 2 + 36, "the Toughbook may need 30 seconds to start its browser", C_DIM, ALIGN_C);
    return 1;
}

static void draw_numbers(void) {
    static uint32_t t0;
    static int last;
    static float fps;
    PicNumbers p;
    char b[120];
    int ms, gaps;
    pic_numbers(&p);
    snd_numbers(&ms, &gaps);
    uint32_t t = plat_ms();
    if (t - t0 > 1000) { fps = (p.shown - last) * 1000.f / (t - t0); last = p.shown; t0 = t; }
    snprintf(b, sizeof b, "%.0f pictures/s   %d ms each, %s   sound %d ms, %d gaps", fps, p.ms, p.chip > 0 ? "picture chip" : "software", ms, gaps);
    gfx_rect(0, 24, gfx_text_w(F_SMALL, b) + 14, 15, RGBA(10, 9, 16, 200));
    gfx_text(F_SMALL, 7, 35, b, RGB(255, 255, 255), ALIGN_L);
}

static void draw_view(void) {
    gfx_rect(0, 0, SCR_W, SCR_H, RGB(6, 5, 10));
    pic_draw();
    int on_now = live();
    if (pic_have() && (!on_now || hide[0] || dead)) gfx_rect(0, 0, SCR_W, SCR_H, RGBA(6, 5, 10, hide[0] ? 255 : 150));
    int card = draw_card();
    for (int i = 0; i < 4; i++) {
        float p = (now - RIP[i].t) / 0.45f, r = 4 + 20 * ease_out(p);
        if (p >= 0 && p < 1) gfx_spr(&RING, RIP[i].x - r, RIP[i].y - r, 2 * r, 2 * r, col_alpha(C_PINK, 1 - p));
    }
    float sp = (now - fx_t) / 0.5f;
    if (sp >= 0 && sp < 1) {
        float cy = SCR_H / 2 + fx_dir * 18 * ease_out(sp), a = 1 - sp * sp;
        gfx_disc(SCR_W - 18, cy, 13, RGBA(12, 10, 20, (int)(190 * a)));
        gfx_spr_rot(&I_CHEV, SCR_W - 18, cy, 20, 20, fx_dir > 0 ? 1.5708f : -1.5708f, col_alpha(C_PINK2, a));
    }
    if (on_now && !card && !more && pointer_shown()) draw_pointer();
    if (!on_now && !card) {                     /* the last picture stands still while the link comes back */
        over_bar(SCR_H / 2 - 16, 32, 1);
        spinner(SCR_W / 2 - 92, SCR_H / 2, 7, C_GREEN);
        gfx_text(F_BODY, SCR_W / 2 - 76, SCR_H / 2 + 4.5f, "The connection comes back by itself", C_TEXT, ALIGN_L);
    }
    static float top_a = 1, help_a = 1, play_a;
    int film_bar = player() && !pointer_shown() && on_now && !card;
    int helping = help && now - help_t < 6;
    float want = card || !on_now || more ? 1 : film_bar ? now - bar_t < 3 : helping || now - bar_t < 4 ? (py < 26 ? 0.12f : 1) : 0;
    top_a = approach(top_a, want, 1 / 60.f, 10);
    play_a = approach(play_a, film_bar && (now - bar_t < 3 || video == 1), 1 / 60.f, 10);
    help_a = approach(help_a, more || film_bar ? 0 : card || helping ? (card || py < SCR_H - 26 ? 1 : 0.12f) : 0, 1 / 60.f, 10);
    draw_top(top_a);
    draw_help(help_a);
    draw_player_bar(play_a);
    if (load.show && (load.show == 2 || now - load.t < 6) && !card) {
        float w = gfx_text_w(F_SMALL, load.text) + 30, x = (SCR_W - w) / 2, y = 26;
        panel(x, y, w, 20);
        gfx_spr(load.col == C_RED ? &I_ALERT : &I_DOWNLOAD, x + 7, y + 4, 12, 12, load.col);
        gfx_text(F_SMALL, x + 23, y + 13.5f, load.text, C_TEXT, ALIGN_L);
        if (load.show == 2 && now - load.t > 14) load.show = 0;
    }
    if (numbers) draw_numbers();
    if (more) draw_more();
    if (start_armed && start_hold > 0.08f) {
        gfx_disc(SCR_W / 2, SCR_H / 2, 30, RGBA(12, 10, 20, 190));
        hold_ring(SCR_W / 2, SCR_H / 2, 24, clamp01(start_hold / HOLD_LEAVE), C_PINK);
        gfx_text(F_SMALL, SCR_W / 2, SCR_H / 2 + 4, K[on].back == PG_HOME ? "home" : "leave", RGB(255, 255, 255), ALIGN_C);
    }
}

static void draw_sheet(void) {
    int addr = sheet == SH_ADDR, secret = !addr && is(WEBS) && field_kind == 2;
    char l[440];
    sheet_bar(addr ? &I_SEARCH : secret ? &I_LOCK : &I_KEYBOARD, addr ? "Go to an address or search" : is(WEBS) ? "Type into the page" : "Type on the Toughbook", "PROTECTED");
    panel(8, 30, 464, 114);
    gfx_text(F_BODY, 22, 50, addr ? "A web address, or words to search for" : secret ? "A password: it is not kept anywhere on the PSP" : is(WEBS) ? "Goes into the field you tapped" : "Goes where the cursor stands", C_TEXT, ALIGN_L);
    if (addr) { snprintf(l, sizeof l, "now: %s", url); if (url[0]) gfx_text_fit(F_SMALL, 22, 64, 330, l, C_DIM); }
    char *real = FW.buf, dots[60];
    if (secret) {                               /* only the last letter, and only for a moment */
        int n = FW.len < 58 ? FW.len : 58;
        memset(dots, '*', n);
        dots[n] = 0;
        FW.buf = dots;
        FW.len = n;
    }
    int len = FW.len, cur = FW.cur;
    if (secret && FW.cur > len) FW.cur = len;
    fw_draw_field(&FW, 22, 78, 340, 30, addr ? "example.com or search words" : "text to type");
    if (secret) { FW.buf = real; FW.len = (int)strlen(real); FW.cur = cur; }
    if (pic_have()) {                           /* where it goes */
        field_box(366, 38, 100, 58, 0);
        gfx_tex_draw(TEX_WEB, 368, 40, 96, 54, 0, 0, 480, 272, RGB(255, 255, 255));
        gfx_text_fit(F_SMALL, 368, 107, 96, title, C_DIM);
    }
    snprintf(l, sizeof l, "START %s   hold SELECT cancel", FW.done_label);
    gfx_text(F_SMALL, 22, 132, l, C_FAINT, ALIGN_L);
    fw_draw_keys(&FW, 150);
    fw_draw_hold(&FW, 440, 120);
}

static void modal_draw(void) {
    if (on < 0) return;
    if (pin_on) pin_draw();
    else if (sheet) draw_sheet();
    else draw_view();
}

void view_state(char *o, int n) {
    PicNumbers p;
    int ms, gaps;
    pic_numbers(&p);
    snd_numbers(&ms, &gaps);
    snprintf(o, n, "view:%d;state:%d;status:%d;why:%s;have:%d;shown:%d;chip:%d;patches:%d;asked:%d;strip:%d;sound:%d;gaps:%d;sheet:%d;more:%d;pin:%d;hide:%s;video:%d;fit:%d;at:%d;len:%d;px:%.1f;py:%.1f;cam:%.0f,%.0f,%.0f;mode:%s;field:%d;pinned:%d;url:%s;title:%s;got:%s;",
             on, lv_state(), lv_status(), lv_why(), pic_have(), p.shown, p.chip, p.patches, p.asked, p.strip, ms, gaps, sheet, more, pin_on, hide, video, fit, at_s, len_s, px, py, cam.x, cam.y, cam.z * 100, mode, field_kind, PF.len, url, title, load.show ? load.text : "");
}

/* the same page five times; only one of them has the clock */
const PageOps WEB_PAGE = {NULL, NULL, NULL, NULL, modal, modal_draw, modal_input, wants, NULL, busy, tick};
const PageOps VIEW_PAGE = {NULL, NULL, NULL, NULL, modal, modal_draw, modal_input, wants, NULL, busy, NULL};
