/* MOVIES: the films on the Toughbook (GET /movies). It plays them, the PSP shows them with sound (scr_view.c): any
 * format, nothing has to be converted or copied to the card. The second list has websites with free films. */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "ui.h"
#include "relay.h"
#include "sites.h"
#include "scr_view.h"

typedef struct { char id[24], title[90], folder[40]; int mb, at, len; } Film;
#define MAXFILMS 300
static Film *F;
static int n, state, ticket, tab, sel;             /* state: 0 not loaded, 1 loading, 2 there, -1 error */
static float scroll, tab_anim = -1;
static char err[120];
static char *buf;
#define CAP 40000
static Repeat rep;
static Sites more;                             /* its kind is set at the start: no empty room in the file */
static const char *TABS[2] = {"ON THE TOUGHBOOK", "FIND FREE FILMS"};

static void got(const RelayResult *r, void *u) {
    (void)u;
    const char *p;
    char line[400], keep[24] = "";
    ticket = 0;
    if (!relay_text_ok(r, &p, err, sizeof err)) { state = -1; return; }
    if (!F && !(F = (Film *)malloc(sizeof(Film) * MAXFILMS))) { state = -1; str_copy(err, sizeof err, "out of memory"); return; }
    if (n) str_copy(keep, sizeof keep, F[sel].id);
    p = next_line(p, line, sizeof line);
    int k = atoi(line);
    n = sel = 0;
    for (int i = 0; i < k && p && n < MAXFILMS; i++) {         /* id|title|folder|MB|second seen|length */
        p = next_line(p, line, sizeof line);
        char *f[6] = {line};
        int c = 1;
        for (char *q = line; *q && c < 6; q++) if (*q == '|') { *q = 0; f[c++] = q + 1; }
        if (c < 6) continue;
        Film *m = &F[n];
        ascii_clean(m->id, sizeof m->id, f[0]);
        ascii_clean(m->title, sizeof m->title, f[1]);
        ascii_clean(m->folder, sizeof m->folder, f[2]);
        m->mb = atoi(f[3]); m->at = atoi(f[4]); m->len = atoi(f[5]);
        if (!strcmp(m->id, keep)) sel = n;
        n++;
    }
    state = 2;
}

static void enter(void) { more.kind = "films"; if (state == 2) state = 3; more.scroll = 0; }     /* 3: shown, but asked again */
static int wants(void) { return 1; }

static void tick(float dt) {
    (void)dt;
    if (cur_page() != PG_MOVIES) return;
    if (tab == 1) { sites_tick(&more); return; }
    if ((state && state != 3) || ticket || !netm_ready()) return;
    if (!buf && !(buf = (char *)malloc(CAP))) { state = -1; return; }
    ticket = relay_req(RP_LIST, 0, "GET", "/movies", NULL, NULL, 0, buf, CAP, NULL, got, NULL);
    if (ticket < 0) ticket = 0; else if (!state) state = 1;
}

static void input(Input *in) {
    uint32_t pr = in->pressed;
    if (pr & (B_LEFT | B_RIGHT)) { int t = (pr & B_RIGHT) != 0; if (t != tab) { tab = t; sfx(SFX_MOVE); } }
    if (pr & B_CIRCLE) { sfx(SFX_BACK); go_page(PG_HOME); return; }
    if (tab == 1) { sites_input(&more, in); return; }
    int mv = key_repeat(&rep, in, B_UP, B_DOWN, 0.38f, 0.08f);
    if (mv && n) { sel = (sel + mv + n) % n; sfx(SFX_MOVE); }
    if (pr & B_TRIANGLE) { sfx(SFX_SELECT); if (!ticket) state = 0; if (!netm_ready()) netm_connect(); }
    if (!(pr & (B_CROSS | B_SQUARE))) return;
    sfx(SFX_SELECT);
    if (!netm_ready()) netm_connect();
    else if (n) view_film(F[sel].id, F[sel].title, pr & B_SQUARE ? 0 : -1);
}

static void draw(float en) {
    const float top = 64, view = 178, rh = 38;
    float x = seg_tabs(10, 40, TABS, 2, tab, &tab_anim);
    char t[80], a[16], b[16];
    snprintf(t, sizeof t, n == 1 ? "1 film" : "%d films", n);
    if (tab == 0 && n) plate_text(10 + x + 12, 53, t, ALIGN_L);
    plate_text(468, 53, "left / right: other list", ALIGN_R);
    if (tab == 1) { sites_draw(&more, en); return; }
    if (!n) {
        if (!netm_ready()) net_card(10, top, 460, view);
        else if (state == -1) message_card(10, top, 460, view, &I_ALERT, C_RED, "The list is not there", err);
        else if (state < 2) { panel(10, top, 460, view); spinner(240, top + 80, 10, C_GREEN); }
        else message_card(10, top, 460, view, &I_FOLDER, C_FAINT, "No films on the Toughbook yet", "RIGHT shows sites with free ones: what you download there is kept here. Or copy your own into the Toughbook's Movies folder.");
        return;
    }
    float want = fmaxf(0, fminf(n * rh - view, sel * rh - (view - rh) / 2));
    scroll = approach(scroll, want, 1 / 60.f, 14);
    gfx_clip(6, (int)top - 2, 470, (int)view + 4);
    for (int i = 0; i < n; i++) {
        float y = top + i * rh - scroll;
        if (y > top + view || y + rh < top) continue;
        const Film *m = &F[i];
        float e = ease_out((en - i * 0.03f) * 3.5f);
        gfx_layer(0, (1 - e) * 10, e);
        if (i == sel) panel_sel(12, y, 448, rh - 4, 8); else panel(10, y, 452, rh - 4);
        gfx_spr(&I_PLAY, 19, y + 9, 16, 16, i == sel ? C_PINK : C_DIM);
        gfx_text_fit(F_BODY, 46, y + 14.5f, 310, m->title, C_TEXT);
        fmt_time(a, sizeof a, m->at);
        fmt_time(b, sizeof b, m->len);
        snprintf(t, sizeof t, "%s   %d MB%s%s", m->folder, m->mb, m->len ? "   " : "", m->len ? b : "");
        gfx_text_fit(F_SMALL, 46, y + 27, 310, t, C_DIM);
        if (m->at > 5 && m->len) {
            snprintf(t, sizeof t, "goes on at %s", a);
            gfx_text(F_SMALL, 452, y + 14, t, say_col(C_PINK), ALIGN_R);
            bar(372, y + 22, 80, 4, (float)m->at / m->len, C_PINK, C_VIOLET);
        }
        gfx_layer(0, 0, 1);
    }
    gfx_noclip();
    scroll_thumb(466, top, view, view, n * rh, scroll);
}

static float hints(float x) {
    if (tab == 1) { x = hint_btn(x, 259, 0, "open in WEB"); return hint_btn(x, 259, 2, "home"); }
    x = hint_btn(x, 259, 0, "play");
    x = hint_btn(x, 259, 1, "from the start");
    x = hint_btn(x, 259, 3, "reload");
    return hint_btn(x, 259, 2, "home");
}

static int busy(void) { return tab == 1 ? sites_busy(&more) : ticket || ((!state || state == 3) && netm_ready()); }

const PageOps MOVIES_PAGE = {NULL, enter, draw, input, NULL, NULL, NULL, wants, hints, busy, tick};
