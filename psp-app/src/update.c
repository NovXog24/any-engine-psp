#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "update.h"
#include "relay.h"

static int later, asked, wanted;                /* later: not again before the next start; wanted: SETUP asked */
static char ver[12];
static float since;

float up_again = 240;                           /* seconds on HOME until it looks once more */

/* PC-AI.html, for every other device this card is put into: it opens the chat with the Toughbook's AI. The Toughbook makes it, with a key of
 * its own that it can take back. It is fetched when the one on the card is not the newest. Nothing else in the card's root is touched. */
static char page_line[96], page_new[24], page_at[300];
static int page_first;

static void page_saved(const RelayResult *r, void *u) {
    (void)u;
    if (!r->ok || r->status != 200) return;
    str_copy(CFG.card_page, sizeof CFG.card_page, page_new);
    config_save();
    if (page_first) say("The chat is on your card: open PC-AI.html on a computer", C_GREEN);
}

static void page_looked(const RelayResult *r, void *u) {        /* "128056|1a2b3c4d|PC-AI.html" */
    (void)u;
    const char *rest;
    char err[80];
    if (!relay_text_ok(r, &rest, err, sizeof err)) return;
    long size = atol(rest), room = plat_free_kb();
    int n = (int)strcspn(rest, "|");
    if (rest[n] != '|') return;
    n += 1 + (int)strcspn(rest + n + 1, "|");
    if (n >= (int)sizeof page_new || strncmp(rest + n, "|PC-AI.html", 11) || size < 1000 || size > 2000000) return;
    snprintf(page_new, sizeof page_new, "%.*s", n, rest);
    snprintf(page_at, sizeof page_at, "%sPC-AI.html", plat_root());
    long there = plat_file_size(page_at);
    if ((there == size && !strcmp(page_new, CFG.card_page)) || (room >= 0 && room < size / 1024 + 2048)) return;
    page_first = there < 0;
    relay_req(RP_BG, RF_HOLD, "GET", "/card/file", NULL, NULL, 0, NULL, 0, page_at, page_saved, NULL);
}

static void page_look(void) {
    if (CFG.link_id[0] && strcmp(CFG.link_id, CFG.link_off))     /* only a PSP with its own key gets one */
        relay_req(RP_BG, RF_SHORT, "GET", "/card/file?look=1", NULL, NULL, 0, page_line, sizeof page_line, NULL, page_looked, NULL);
}

void up_tick(void) {
    static float quiet;
    int g = games_newer(ver, sizeof ver);
    quiet = cur_page() == PG_HOME && !later && (g == 0 || g == -2) ? quiet + frame_dt : 0;
    /* as soon as the Toughbook answers, and again while the PSP lies there with HOME on: it may have got a new one */
    if (netm_ready() && (!asked || quiet > up_again)) { asked = 1; quiet = 0; games_reread(); page_look(); g = games_newer(ver, sizeof ver); }
    if (g == 1) since += frame_dt; else since = 0;
    if (wanted && g == 0) { wanted = 0; say("Version " APP_VERSION " is the newest", C_GREEN); }
    if (wanted && g == -2) { wanted = 0; say("The Toughbook did not answer. Please try again", C_RED); }
    if (wanted && since > 0) { wanted = later = 0; if (cur_page() != PG_HOME) go_page(PG_HOME); }
}

int up_open(void) { return since > 0 && (!later || games_self(NULL) == GS_RUNS || games_self(NULL) == GS_DONE); }

void up_look(void) {
    if (!netm_ready()) { say("Not connected to the Toughbook", C_RED); return; }
    if (games_self(NULL) == GS_RUNS) return;
    wanted = 1;
    asked = 1;
    games_reread();
}

void up_text(char *o, int n) {
    int g = games_newer(ver, sizeof ver);
    if (wanted) snprintf(o, n, "looking");
    else if (games_self(NULL) == GS_DONE) snprintf(o, n, "%s is on the card: start again", ver);
    else if (g == 1) snprintf(o, n, "%s is ready", ver);
    else snprintf(o, n, g ? APP_VERSION : APP_VERSION ", the newest");
}

void up_input(Input *in) {
    int s = games_self(NULL);
    uint32_t p = in->pressed;
    if (s == GS_RUNS) { if (p & B_CIRCLE) { games_self_stop(); later = 1; sfx(SFX_BACK); } return; }
    if (s == GS_DONE) { if (p & B_CROSS) { sfx(SFX_SELECT); plat_quit(); } return; }
    if (p & B_CROSS) { sfx(SFX_SELECT); games_get_newer(); }
    else if (p & (B_CIRCLE | B_START)) { later = 1; sfx(SFX_BACK); }
}

void up_draw(void) {
    float f = 0, w = 400, h = 134, x = 40, y = 66, e = ease_out(since * 4);
    int s = games_self(&f);
    char t[80];
    gfx_rect(0, 34, SCR_W, 212, TH->light ? RGBA(250, 247, 240, (int)(205 * e)) : RGBA(0, 0, 0, (int)(165 * e)));
    gfx_layer(0, (1 - e) * 12, e);
    panel(x, y, w, h);
    gfx_spr(s == GS_DONE ? &I_CHECK : &I_DOWNLOAD, x + 16, y + 15, 24, 24, s == GS_DONE ? C_GREEN : C_PINK);
    if (s == GS_DONE) snprintf(t, sizeof t, "Version %s is on the card", ver);
    else if (s == GS_RUNS) snprintf(t, sizeof t, "Getting version %s", ver);
    else snprintf(t, sizeof t, "Version %s is ready", ver);
    gfx_text(F_HEAD, x + 52, y + 33, t, C_TEXT, ALIGN_L);
    if (s == GS_RUNS) {
        bar(x + 52, y + 56, w - 110, 8, f, C_PINK, C_VIOLET);
        snprintf(t, sizeof t, "%d%%", (int)(f * 100));
        gfx_text(F_BODY, x + w - 16, y + 64, t, C_TEXT, ALIGN_R);
        gfx_text(F_SMALL, x + 52, y + 84, "It comes from your Toughbook. Please leave the PSP on.", C_DIM, ALIGN_L);
        hint_btn(x + 52, y + 112, 2, "stop");
    } else if (s == GS_DONE) {
        gfx_text(F_BODY, x + 52, y + 60, "Close ANY ENGINE now, then start it again.", C_TEXT, ALIGN_L);
        gfx_text(F_SMALL, x + 52, y + 78, "The version before stays on the card as EBOOT.OLD.", C_DIM, ALIGN_L);
        hint_btn(x + 52, y + 112, 0, "close it");
    } else {
        gfx_text(F_BODY, x + 52, y + 60, s == GS_FAILED ? "That did not work. The version you have stays." : "It comes from your Toughbook over the Wi-Fi.", C_TEXT, ALIGN_L);
        gfx_text(F_SMALL, x + 52, y + 78, "Your notes, chats and settings stay.", C_DIM, ALIGN_L);
        float bx = hint_btn(x + 52, y + 112, 0, s == GS_FAILED ? "try again" : "update now");
        hint_btn(bx + 12, y + 112, 2, "later");
    }
    gfx_layer(0, 0, 1);
}
