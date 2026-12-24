/* HOME: WEB and TOUGHBOOK big, everything else under them, and one plate that says how the connection is: what is wrong
 * and the exact next step (netm_diag in relay.c). */
#include <stdio.h>
#include <string.h>
#include "ui.h"
#include "art5.h"
#include "relay.h"
#include "scr_wifi.h"

enum { N = 8 };
typedef struct { const char *name, *sub; int page, icon; float x, y, w, h; } Item;
static const Item IT[N] = {
    {"WEB", "search and watch", PG_WEB, 0, 12, 36, 224, 80}, {"TOUGHBOOK", "its whole screen", PG_SCREEN, 0, 244, 36, 224, 80},
    {"PC AI", "talk to it", PG_SILENCE, AI_SILENCE, 12, 120, 148, 37}, {"GAMES", "add and play", PG_GAMES, AI_GAMES, 166, 120, 148, 37}, {"MOVIES", "watch them here", PG_MOVIES, AI_FILM, 320, 120, 148, 37},
    {"MUSIC", "Spotify, songs", PG_MUSIC, AI_MUSIC, 12, 161, 148, 37}, {"ICLOUD", "photos, files", PG_ICLOUD, AI_CLOUD, 166, 161, 148, 37}, {"SETUP", "Wi-Fi, look", PG_SETUP, AI_SETUP, 320, 161, 148, 37}};
static int sel, big;                           /* big: the big one that was chosen last */
static float lit[N] = {1};
static uint32_t stick;                         /* the stick works like the d-pad here */
static Repeat rx, ry;

static int wants(void) { return 1; }

/* nothing saved to join: the next step is Find Wi-Fi */
static int find(void) { return netm_state() == NS_NO_PROFILE && !netm_profiles(); }

static void input(Input *in) {
    uint32_t s = (in->ax < -0.55f ? B_LEFT : in->ax > 0.55f ? B_RIGHT : 0) | (in->ay < -0.55f ? B_UP : in->ay > 0.55f ? B_DOWN : 0);
    Input k = *in;
    k.pressed |= s & ~stick;
    k.held |= s;
    stick = s;
    int h = key_repeat(&rx, &k, B_LEFT, B_RIGHT, 0.38f, 0.12f), v = key_repeat(&ry, &k, B_UP, B_DOWN, 0.5f, 0.3f), was = sel;
    if (h) sel = sel < 2 ? 1 - sel : sel < 5 ? 2 + (sel - 2 + h + 3) % 3 : 5 + (sel - 5 + h + 3) % 3;
    else if (v > 0) sel = sel < 2 ? (sel ? 4 : 2) : sel < 5 ? sel + 3 : sel;
    else if (v < 0 && sel >= 2) sel = sel >= 5 ? sel - 3 : sel == 2 ? 0 : sel == 4 ? 1 : big;
    if (sel < 2) big = sel;
    if (sel != was) sfx(SFX_MOVE);
    if (in->pressed & B_CROSS) { sfx(SFX_SELECT); go_page(IT[sel].page); return; }
    if ((in->pressed & B_TRIANGLE) && !netm_ready()) {
        sfx(SFX_SELECT);
        if (find()) { go_page(PG_SETUP); wifi_open(); } else netm_connect();
    }
}

static void draw(float enter) {
    for (int i = 0; i < N; i++) lit[i] = approach(lit[i], i == sel, frame_dt, i == sel ? 9 : 14);
    float a = ease_out(enter * 3);
    for (int i = 0; i < N; i++) {
        const Item *t = &IT[i];
        float e = ease_out((enter - 0.03f * i) * 4), cy = t->y + t->h / 2;
        gfx_layer(0, (1 - e) * 10, e);
        if (i == sel) panel_sel(t->x, t->y, t->w, t->h, 9); else panel(t->x, t->y, t->w, t->h);
        if (i < 2) {
            if (i) art_toughbook(t->x + 48, cy, 78, lit[i]); else art_globe(t->x + 46, cy, 30, lit[i]);
            art_word(t->x + 98, cy - 15, 14, t->name, C_TEXT);
            gfx_text(F_BODY, t->x + 98, cy + 21, t->sub, C_DIM, ALIGN_L);
        } else {
            art_icon(t->icon, t->x + 24, cy, 24 + 2 * lit[i], lit[i]);
            art_word(t->x + 45, t->y + 8, 10.5f, t->name, C_TEXT);
            gfx_text(F_SMALL, t->x + 45, t->y + 30.5f, t->sub, C_DIM, ALIGN_L);
        }
    }
    /* the connection: what is wrong, and one or two lines what to do */
    NetDiag d;
    netm_diag(&d);
    uint32_t c = d.level == 3 ? C_RED : d.level == 2 ? C_AMBER : d.level == 1 ? C_BLUE : d.ok ? C_GREEN : C_FAINT;
    gfx_layer(0, 0, a);
    panel(12, 202, 456, 41);
    gfx_rect(12, 202, 26, 41, c);
    if (d.level == 1) spinner(25, 222, 6, RGB(255, 255, 255));
    else gfx_spr(d.level ? &I_ALERT : d.ok ? &I_LOCK : &I_NOWIFI, 17, 214.5f, 16, 16, RGB(255, 255, 255));
    char r[40] = "";
    if (netm_retry_in()) snprintf(r, sizeof r, "next try in %d s", netm_retry_in());
    float rw = r[0] ? gfx_text_w(F_SMALL, r) + 14 : 0;
    int st[3], ln[3], two = text_wrap(F_SMALL, d.todo, (int)strlen(d.todo), 416, st, ln, 3) > 1;
    float y = two ? 214.5f : 219;
    gfx_text_fit(F_BODY, 46, y, 414 - rw, d.what, d.level >= 2 ? say_col(c) : C_TEXT);
    if (r[0]) gfx_text(F_SMALL, 460, y, r, C_DIM, ALIGN_R);
    gfx_text_wrap(F_SMALL, 46, y + (two ? 12.5f : 14), 416, 11, 2, d.todo, C_DIM);
    gfx_layer(0, 0, 1);
}

static float hints(float x) {
    x = hint_btn(x, 259, 0, "open");
    if (netm_ready()) x = hint_btn(x, 259, 1, "hold: talk");
    if (!netm_ready() && !netm_busy()) x = hint_btn(x, 259, 3, find() ? "Find Wi-Fi" : "connect now");
    return x;
}

static int busy(void) { return netm_busy(); }

const PageOps HOME_PAGE = {NULL, NULL, draw, input, NULL, NULL, NULL, wants, hints, busy, NULL};
