#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "sites.h"
#include "relay.h"
#include "scr_view.h"

#define MAXSITES 48
enum { RH = 38, GH = 17, TOP = 64, VIEW = 178 };

static void got(const RelayResult *r, void *u) {
    Sites *l = (Sites *)u;
    const char *p;
    char line[400];
    l->ticket = 0;
    if (!relay_text_ok(r, &p, l->err, sizeof l->err)) { l->state = -1; return; }
    if (!l->s && !(l->s = (Site *)malloc(sizeof(Site) * MAXSITES))) { l->state = -1; str_copy(l->err, sizeof l->err, "out of memory"); return; }
    p = next_line(p, line, sizeof line);
    int n = atoi(line);
    l->n = 0;
    for (int i = 0; i < n && p && l->n < MAXSITES; i++) {      /* group|name|since|what|address */
        p = next_line(p, line, sizeof line);
        char *f[5] = {line};
        int k = 1;
        for (char *q = line; *q && k < 5; q++) if (*q == '|') { *q = 0; f[k++] = q + 1; }
        if (k < 5) continue;
        Site *s = &l->s[l->n++];
        ascii_clean(s->group, sizeof s->group, f[0]);
        ascii_clean(s->name, sizeof s->name, f[1]);
        ascii_clean(s->since, sizeof s->since, f[2]);
        ascii_clean(s->what, sizeof s->what, f[3]);
        ascii_clean(s->url, sizeof s->url, f[4]);
    }
    l->state = 2;
    if (l->sel >= l->n) l->sel = 0;
}

void sites_tick(Sites *l) {
    if (l->state || l->ticket || !netm_ready()) return;
    char q[60];
    snprintf(q, sizeof q, "/sites?kind=%s", l->kind);
    l->state = 1;
    l->ticket = relay_req(RP_LIST, 0, "GET", q, NULL, NULL, 0, l->buf, sizeof l->buf, NULL, got, l);
    if (l->ticket < 0) l->ticket = l->state = 0;
}

void sites_input(Sites *l, Input *in) {
    int mv = key_repeat(&l->rep, in, B_UP, B_DOWN, 0.38f, 0.1f);
    if (mv && l->state == 2 && l->n) { l->sel = (l->sel + mv + l->n) % l->n; sfx(SFX_MOVE); }
    if (in->pressed & B_TRIANGLE) { sfx(SFX_SELECT); if (!l->ticket) l->state = 0; if (!netm_ready()) netm_connect(); }
    if (!(in->pressed & B_CROSS)) return;
    sfx(SFX_SELECT);
    if (!netm_ready()) netm_connect();
    else if (l->state == 2 && l->n) view_web(l->s[l->sel].url);
}

void sites_draw(Sites *l, float enter) {
    if (l->state != 2 || !l->n) {
        if (!netm_ready()) net_card(10, TOP, 460, VIEW);
        else if (l->state == -1) message_card(10, TOP, 460, VIEW, &I_ALERT, C_RED, "The list is not there", l->err);
        else if (l->state == 2) message_card(10, TOP, 460, VIEW, &I_LIST, C_FAINT, "The list is empty", "It is the file sites.txt beside relay.py on the Toughbook.");
        else { panel(10, TOP, 460, VIEW); spinner(240, TOP + 80, 10, C_GREEN); }
        return;
    }
    float all = 0, at = 0;
    for (int i = 0; i < l->n; i++) {
        if (!i || strcmp(l->s[i].group, l->s[i - 1].group)) all += GH;
        if (i == l->sel) at = all;
        all += RH;
    }
    float want = fmaxf(0, fminf(all - VIEW, at - (VIEW - RH) / 2)), y = TOP;
    l->scroll = approach(l->scroll, want, 1 / 60.f, 14);
    gfx_clip(6, TOP - 2, 470, VIEW + 4);
    y -= l->scroll;
    for (int i = 0; i < l->n; i++) {
        const Site *s = &l->s[i];
        if (!i || strcmp(s->group, l->s[i - 1].group)) {
            if (y > TOP - GH && y < TOP + VIEW) plate_text(16, y + 12, s->group, ALIGN_L);
            y += GH;
        }
        if (y > TOP - RH && y < TOP + VIEW) {
            float e = ease_out((enter - i * 0.03f) * 3.5f);
            gfx_layer(0, (1 - e) * 10, e);
            if (i == l->sel) panel_sel(12, y, 448, RH - 4, 8); else panel(10, y, 452, RH - 4);
            gfx_spr(&I_GLOBE, 18, y + 8, 18, 18, i == l->sel ? C_PINK : C_DIM);
            float w = s->since[0] ? gfx_text_w(F_SMALL, s->since) + 14 : 0;
            gfx_text_fit(F_BODY, 46, y + 14.5f, 400 - w, s->name, C_TEXT);
            if (w) gfx_text(F_SMALL, 452, y + 14, s->since, say_col(C_PINK), ALIGN_R);
            gfx_text_fit(F_SMALL, 46, y + 27, 404, s->what, C_DIM);
            gfx_layer(0, 0, 1);
        }
        y += RH;
    }
    gfx_noclip();
    scroll_thumb(466, TOP, VIEW, VIEW, all, l->scroll);
}

int sites_busy(const Sites *l) { return l->ticket || (!l->state && netm_ready()); }
