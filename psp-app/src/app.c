/*
 * ANY ENGINE
 * The PSP's window to the internet and to the Toughbook. Everything online goes through the relay (relay.py) on the
 * Toughbook, over one protected link: a real web browser with sound, the Toughbook's own screen, films, Spotify,
 * iCloud, the AI on the computer, games, music.
 *
 * Screens: HOME opens everything; L / R step through HOME, PC AI, GAMES, MOVIES, MUSIC, SETUP. WEB, TOUGHBOOK, SPOTIFY,
 * iCLOUD and the film player are the live view, full screen (scr_view.c). START opens the button map: every screen
 * sits on the PSP button that opens it; NOTES and DRAW are kept there under SQUARE, More.
 *
 * Files: <base>/config.txt, picture_chip.txt (only while the picture chip is tried), NOTES/, DRAW/, CHATS/, COVERS/, ms0:/MUSIC/ (downloaded songs) and, during an
 * install the user started, that game's own ms0:/PSP/GAME/<FOLDER>/. PSP/SAVEDATA and ISO are
 * never written.
 */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "voice.h"
#include "ui.h"
#include "art5.h"
#include "relay.h"
#include "img.h"
#include "audio.h"
#include "jobs.h"
#include "flower.h"
#include "live.h"
#include "stream.h"
#include "scr_wifi.h"
#include "update.h"

char P_BASE[256], P_NOTES[300], P_DRAW[300];
char P_CHATS[300], P_COVERS[300], P_GAMEDIR[300], P_MUSIC[300];
Settings CFG;
float frame_dt;
float now;

/* ---------- config.txt (key=value) ----------
 * The file is v4's, plus "look=<name>"; a look this version does not have is PINK NOIR. "theme=" keeps meaning v4's
 * looks 0..2, so v4 still starts with its own look if it is ever put back. Saving changes only the lines whose value
 * changed: everything else in the file stays byte for byte, also lines this app does not know.
 * "look_seen=6" is written once, at the first start of version 6, together with look=PINK NOIR: without that line the
 * pink look is shown whatever look= says, with it SETUP decides.
 * "link_id=" and "link_key=" are put there by the Toughbook (novid_live.py add-card): this PSP's own key. The app never
 * takes them out; "link_off=" names an own key that a typed pairing key has replaced. */
static char p_config[300];
static char *cfg_raw;                          /* the file as it is on the card */
static int v4_theme, cfg_unread;               /* cfg_unread: the file is there but could not be read: never overwrite it */
enum { K_THEME_, K_LOOK_, K_SEEN, K_IP, K_PORT, K_KEY_, K_PROFILE, K_WIFI, K_SOUND, K_VOLUME, K_LID, K_LKEY, K_LOFF, K_NEXT, K_PAGE, NKEYS };
static const char *const KEYS[NKEYS] = {"theme", "look", "look_seen", "relay_ip", "relay_port", "relay_key", "wifi_profile", "wifi", "sound", "volume", "link_id", "link_key", "link_off", "wifi_next", "card_page"};
typedef char Vals[NKEYS][72];
static Vals was;                               /* the values as the file has them */

static void values(Vals v) {
    if (theme_idx >= LOOK_V4) v4_theme = theme_idx - LOOK_V4;
#define P_(k, ...) snprintf(v[k], sizeof v[k], __VA_ARGS__)
    P_(K_THEME_, "%d", v4_theme); P_(K_LOOK_, "%s", TH->name); P_(K_SEEN, "6");
    P_(K_IP, "%s", CFG.relay_ip); P_(K_PORT, "%d", CFG.relay_port); P_(K_KEY_, "%s", CFG.relay_key);
    P_(K_PROFILE, "%s", CFG.wifi_profile); P_(K_WIFI, "%s", CFG.wifi_auto ? "auto" : "off");
    P_(K_SOUND, "%d", CFG.sound); P_(K_VOLUME, "%d", CFG.volume); P_(K_NEXT, "%s", CFG.wifi_next); P_(K_PAGE, "%s", CFG.card_page);
    P_(K_LID, "%s", CFG.link_id); P_(K_LKEY, "%s", CFG.link_key); P_(K_LOFF, "%s", CFG.link_off);
#undef P_
}

static int left_out(const Vals v, int k) { return k >= K_LID && !v[k][0]; }     /* the last ones have a line only when they have a value */
static int key_of(const char *line, int len) {
    for (int k = 0; k < NKEYS; k++) { int n = (int)strlen(KEYS[k]); if (len > n && line[n] == '=' && !memcmp(line, KEYS[k], n)) return k; }
    return -1;
}

void config_save(void) {
    if (cfg_unread) { say("Not saved: config.txt could not be read at start", C_RED); return; }
    Vals v;
    int done[NKEYS] = {0}, n = 0, lines = 0;
    const char *p = cfg_raw ? cfg_raw : "";
    values(v);
    for (const char *q = p; *q; q++) lines += *q == '\n';
    char *b = (char *)malloc(strlen(p) + (lines + 1 + NKEYS) * 90);
    if (!b) { say("Not saved: out of memory", C_RED); return; }
    while (*p) {
        const char *e = strchr(p, '\n');
        int len = e ? (int)(e - p) : (int)strlen(p), k = key_of(p, len);
        if (k >= 0) done[k] = 1;
        if (k < 0 || !strcmp(v[k], was[k])) { memcpy(b + n, p, len); n += len; b[n++] = '\n'; }
        else if (!left_out(v, k)) n += sprintf(b + n, "%s=%s%s\n", KEYS[k], v[k], len && p[len - 1] == '\r' ? "\r" : "");
        p += len + (e != NULL);
    }
    for (int k = 0; k < NKEYS; k++) if (!done[k] && !left_out(v, k)) n += sprintf(b + n, "%s=%s\n", KEYS[k], v[k]);
    b[n] = 0;
    if (!save_file(p_config, b, n)) { free(b); say("Could not save the settings. Is the card locked?", C_RED); return; }
    free(cfg_raw);
    cfg_raw = b;
    memcpy(was, v, sizeof was);
}

/* Every settings file this app wrote has a relay_key line and ends with a line end. A save that was cut off (no
 * power, full card) leaves an empty or a short file, and the whole one next to it as .tmp. */
static int has_key_line(const char *t) {
    const char *k = t ? strstr(t, "relay_key=") : NULL;
    return k && (k == t || k[-1] == '\n') && strchr(k, '\n');
}
static int whole(const char *t) { return has_key_line(t) && t[strlen(t) - 1] == '\n'; }

static char *read_config(void) {
    char tmp[320];
    int m = 0, n = 0;
    snprintf(tmp, sizeof tmp, "%s.tmp", p_config);
    char *t = load_file(p_config, &m), *b = load_file(tmp, &n);
    cfg_unread = !t && plat_file_size(p_config) > 0;
    /* cut anywhere, also after the key line: config.txt is then the beginning of the longer .tmp, which has it all */
    if (whole(b) && (!whole(t) || (m < n && !memcmp(t, b, m)))) {
        if (!cfg_unread && !put_back(p_config, b, n)) cfg_unread = plat_file_size(p_config) >= 0;    /* a damaged file that stays: hands off the .tmp */
        free(t);
        return b;
    }
    if (whole(t)) { free(b); return t; }
    free(b);
    char *last = t ? strstr(t, "relay_key=") : NULL;
    if (last && !strchr(last, '\n') && strlen(last) >= 20 && (b = (char *)realloc(t, strlen(t) + 2))) strcat(t = b, "\n");   /* only the line end is missing, all 10 characters are there */
    if (t && !has_key_line(t)) {               /* cut short, nothing better there: whole lines only */
        char *e = strrchr(t, '\n');
        if (e) e[1] = 0; else t[0] = 0;
    }
    return t;
}

static int load_config(void) {                 /* 1: the first start of version 6 with this file: it has to be told */
    memset(&CFG, 0, sizeof CFG);
    CFG.relay_port = RELAY_DEFAULT_PORT;
    CFG.wifi_auto = 1;
    CFG.sound = 1;
    CFG.volume = 3;
    int look = LOOK_PINK, seen = 0;
    char named[72] = "";                       /* what look= says, also a look that is gone */
    const char *p = cfg_raw = read_config();
    char line[200];
    while (p) {
        p = next_line(p, line, sizeof line);
        int k = key_of(line, (int)strlen(line));
        if (k < 0) continue;
        const char *v = strchr(line, '=') + 1;
        switch (k) {
        case K_THEME_: v4_theme = atoi(v); break;
        case K_LOOK_: snprintf(named, sizeof named, "%s", v); look = LOOK_PINK; for (int i = 0; i < NTHEMES; i++) if (!strcmp(theme_get(i)->name, v)) look = i; break;
        case K_SEEN: seen = !strcmp(v, "6"); break;
        case K_IP: ascii_clean(CFG.relay_ip, sizeof CFG.relay_ip, v); break;
        case K_PORT: { int pt = atoi(v); if (pt > 0 && pt < 65536) CFG.relay_port = pt; } break;
        case K_KEY_: ascii_clean(CFG.relay_key, sizeof CFG.relay_key, v); break;
        case K_PROFILE: ascii_clean(CFG.wifi_profile, sizeof CFG.wifi_profile, v); break;
        case K_LID: ascii_clean(CFG.link_id, sizeof CFG.link_id, v); break;
        case K_LKEY: ascii_clean(CFG.link_key, sizeof CFG.link_key, v); break;
        case K_LOFF: ascii_clean(CFG.link_off, sizeof CFG.link_off, v); break;
        case K_NEXT: ascii_clean(CFG.wifi_next, sizeof CFG.wifi_next, v); break;
        case K_PAGE: ascii_clean(CFG.card_page, sizeof CFG.card_page, v); break;
        case K_WIFI: CFG.wifi_auto = strcmp(v, "off") != 0; break;
        case K_SOUND: CFG.sound = atoi(v) != 0; break;
        case K_VOLUME: CFG.volume = atoi(v); if (CFG.volume < 0) CFG.volume = 0; if (CFG.volume > 10) CFG.volume = 10; break;
        }
    }
    int v4 = v4_theme;
    theme_set(look);
    values(was);
    memcpy(was[K_LOOK_], named, sizeof named);
    if (!seen) theme_set(LOOK_PINK);
    v4_theme = v4;
    return !seen && !cfg_unread && has_key_line(cfg_raw);     /* an empty or cut file is left as it is until something is saved */
}

/* ---------- pages ---------- */
static void notes_page_input(Input *in) { notes_input(in); }
static void draw_page_input(Input *in) { draw_input(in); }
static float list_hints(float x) { x = hint_btn(x, 259, 0, "open"); x = hint_btn(x, 259, 1, "new"); x = hint_btn(x, 259, 3, "hold: delete"); return hint_btn(x, 259, 2, "home"); }
static const PageOps NOTES_PAGE = {notes_init, NULL, notes_screen, notes_page_input, notes_modal, notes_modal_draw, notes_modal_input, NULL, list_hints, NULL, NULL};
static const PageOps DRAW_PAGE = {draw_init, NULL, draw_screen, draw_page_input, draw_modal, draw_modal_draw, draw_modal_input, NULL, list_hints, NULL, NULL};

enum { K_UP, K_RIGHT, K_DOWN, K_LEFT, K_TRI, K_CIRCLE, K_CROSS, K_SQUARE, K_SELECT };   /* its button on the START map */
static const uint32_t KEYMASK[] = {B_UP, B_RIGHT, B_DOWN, B_LEFT, B_TRIANGLE, B_CIRCLE, B_CROSS, B_SQUARE, B_SELECT};
/* key: on which page of the map: PG_SPOTIFY and up are on the second one, More; -1: not there. dpad: LEFT / RIGHT also turn pages here */
typedef struct { const char *name; int icon, key, dpad; const PageOps *ops; } Page;
static const Page PAGES[NPAGES] = {
    [PG_HOME] = {"HOME", AI_HOME, K_UP, 0, &HOME_PAGE},
    [PG_SILENCE] = {"PC AI", AI_SILENCE, K_TRI, 1, &SILENCE_PAGE},
    [PG_GAMES] = {"GAMES", AI_GAMES, K_CROSS, 0, &GAMES_PAGE},
    [PG_MOVIES] = {"MOVIES", AI_FILM, K_LEFT, 0, &MOVIES_PAGE},
    [PG_MUSIC] = {"MUSIC", AI_MUSIC, K_RIGHT, 0, &MUSIC_PAGE},
    [PG_SETUP] = {"SETUP", AI_SETUP, K_SELECT, 0, &SETUP_PAGE},
    [PG_WEB] = {"WEB", AI_WEB, K_CIRCLE, 0, &WEB_PAGE},
    [PG_SCREEN] = {"TOUGHBOOK", AI_TOUGHBOOK, K_DOWN, 0, &VIEW_PAGE},
    [PG_SPOTIFY] = {"SPOTIFY", AI_MUSIC, K_UP, 0, &VIEW_PAGE},
    [PG_ICLOUD] = {"iCLOUD", AI_CLOUD, K_TRI, 0, &VIEW_PAGE},
    [PG_FILM] = {"", AI_FILM, -1, 0, &VIEW_PAGE},
    [PG_NOTES] = {"NOTES", AI_NOTES, K_LEFT, 1, &NOTES_PAGE},
    [PG_DRAW] = {"DRAW", AI_DRAW, K_RIGHT, 1, &DRAW_PAGE},
};
static int map_page(int p) { return PAGES[p].key < 0 ? 0 : p < PG_SPOTIFY ? 1 : 2; }
#define NTABS PG_WEB                           /* pages in the header, stepped with L / R */
#define SPLASH 1.2f

/* ---------- ui state ---------- */
static float boot_t;
static int scr = PG_HOME, prev_scr = PG_HOME, dir = 1;
static float trans = 1, scr_enter[NPAGES], tab_x = -1, tab_w;
static uint32_t prev_btn;
static char toast[96];
static uint32_t toast_col;
static float toast_t = -10;
static int was_modal;
static int dock;                               /* START map: 1 open, 2 its second page, More */
static int dock_was;                           /* the page of it that is fading out */
static float dock_t, dock_close_t = -10;
static struct { int on; char label[48]; float frac; } XF[NXF];

void say_clear(void) { toast_t = -10; }
void say(const char *msg, uint32_t col) {
    str_copy(toast, sizeof toast, msg);
    toast_col = col;
    toast_t = now;
    if (col == C_RED) sfx(SFX_ERROR);
}

void xfer_report(int owner, const char *label_, float frac) {
    if (owner < 0 || owner >= NXF) return;
    XF[owner].on = 1;
    str_copy(XF[owner].label, sizeof XF[owner].label, label_);
    XF[owner].frac = frac;
}
void xfer_done(int owner) { if (owner >= 0 && owner < NXF) XF[owner].on = 0; }

static int page_modal(int p) { return PAGES[p].ops->modal && PAGES[p].ops->modal(); }
void cpu_want(int who, int on) {
    static int mask;
    mask = on ? mask | who : mask & ~who;
    plat_cpu_fast(mask != 0);
}
static int page_wants_net(int p) { return PAGES[p].ops->wants_net && PAGES[p].ops->wants_net(); }

/* ---------- header: every page by name, the connection, clock, battery ---------- */
static void net_chip(float xr, float y) {
    int s = netm_state();
    const char *lab = netm_label();
    int busy = s == NS_STARTING || s == NS_CONNECTING || s == NS_SEARCHING;
    uint32_t c = s == NS_OFF ? C_FAINT : s == NS_PAIRED ? C_GREEN : busy ? C_BLUE : s == NS_NEED_KEY ? C_AMBER : C_RED;
    const Spr *ic = s == NS_OFF ? &I_NOWIFI : s == NS_PAIRED || busy ? &I_WIFI : s == NS_NEED_KEY ? &I_KEY : &I_ALERT;
    float w = gfx_text_w(F_SMALL, lab) + 18, x = xr - w;
    if (busy) spinner(x + 7, y + 8, 3.6f, c);
    else gfx_spr(ic, x, y + 2, 12, 12, c);
    if (s == NS_PAIRED) fx_glow(x + 6, y + 8, 10, c, 0.25f + 0.1f * sinf(now * 3));
    gfx_text(F_SMALL, x + 15, y + 11.5f, lab, TH->light ? c : col_mix(c, C_TEXT, 0.4f), ALIGN_L);
}

static void clock_battery(uint32_t ink) {
    int h, m, chg;
    plat_clock(&h, &m);
    char clk[8];
    snprintf(clk, sizeof clk, "%02d:%02d", h, m);
    gfx_text(F_BODY, 440, 20.5f, clk, ink, ALIGN_R);
    int bat = plat_battery(&chg);
    float bx = 446, by = 10.5f;
    uint32_t outline = TH->light ? ink : RGBA(255, 255, 255, 140);
    gfx_rrect_line(bx, by, 23, 11, 3, 1, outline);
    gfx_rect(bx + 23, by + 3.5f, 2, 4, outline);
    if (bat >= 0) {
        uint32_t bc = bat <= 15 ? C_RED : bat <= 35 ? C_AMBER : C_GREEN;
        if (chg) bc = col_mix(C_GREEN, C_TEXT, 0.2f + 0.2f * sinf(now * 4));
        gfx_rect(bx + 2, by + 2, 19 * bat / 100.0f + 0.01f, 7, bc);
        if (chg) gfx_spr(&I_BOLT, bx + 6.5f, by + 0.5f, 10, 10, RGB(255, 255, 255));
    }
}

static void draw_header(void) {
    if (TH->light) {
        gfx_rect(0, 0, SCR_W, 31, RGBA(255, 255, 255, TH->cut ? 250 : 205));
        gfx_rect(0, 31, SCR_W, TH->cut ? 1.6f : 2, TH->ink);
    } else {
        gfx_vgrad(0, 0, SCR_W, 32, RGBA(0, 0, 0, 170), RGBA(0, 0, 0, 110));
        gfx_hgrad(0, 32, SCR_W / 2, 1, col_alpha(C_PINK, 0), col_alpha(C_PINK, 0.6f));
        gfx_hgrad(SCR_W / 2, 32, SCR_W / 2, 1, col_alpha(C_VIOLET, 0.6f), col_alpha(C_VIOLET, 0));
    }
    /* the main pages; an extra page gets its tab only while it is open */
    float x = 14, tx = 0, tw = 0, px[NTABS + 1], pw[NTABS + 1];
    int tab[NTABS + 1], nt = 0;
    for (int p = 0; p < NTABS - (scr >= PG_NOTES); p++) tab[nt++] = p;
    if (scr >= PG_NOTES) tab[nt++] = scr;                /* in SETUP's place */
    for (int i = 0; i < nt; i++) {
        px[i] = x;
        pw[i] = gfx_text_w(F_SMALL, PAGES[tab[i]].name);
        if (tab[i] == scr) { tx = x - 7; tw = pw[i] + 14; }
        x += pw[i] + 15;
    }
    if (tab_x < 0) { tab_x = tx; tab_w = tw; }
    tab_x = approach(tab_x, tx, frame_dt, 16);
    tab_w = approach(tab_w, tw, frame_dt, 16);
    if (TH->cut) {
        gfx_rrect(tab_x, 7, tab_w, 18, 5, TH->ink, TH->ink);
        gfx_rect(tab_x + 2, 27, tab_w - 4, 3, C_PINK2);
    } else {
        if (TH->light) gfx_rrect(tab_x + 2, 9, tab_w, 17, 8.5f, TH->ink, TH->ink);
        gfx_rrect(tab_x, 7, tab_w, 17, 8.5f, C_PINK, C_VIOLET);
    }
    for (int i = 0; i < nt; i++) {
        float d = fabsf(tab_x + tab_w / 2 - (px[i] + pw[i] / 2));
        gfx_text(F_SMALL, px[i], 19.5f, PAGES[tab[i]].name, col_mix(RGB(255, 255, 255), C_DIM, clamp01(d / 26)), ALIGN_L);
    }
    if (scr != PG_HOME) net_chip(404, 8);      /* HOME says it in full */
    clock_battery(C_TEXT);
}

/* ---------- footer: what the buttons do, a running download, the song that plays ---------- */
static float footer_hints(float x) {
    key_cap(x, 259, "L"); key_cap(x + 15, 259, "R");
    x += 34;
    gfx_text(F_SMALL, x, 262.5f, "pages", C_DIM, ALIGN_L);
    x = hint_key(x + 37, 259, "START", "map");
    return PAGES[scr].ops->hints ? PAGES[scr].ops->hints(x) : x;
}

/* a running download and the song that plays, between left and right on the line y = 259 */
static void draw_running(float x, float right, uint32_t text, uint32_t dim) {
    for (int i = 0; i < NXF; i++) {
        if (!XF[i].on) continue;
        char t[24];
        if (XF[i].frac >= 0) snprintf(t, sizeof t, "%d%%", (int)(XF[i].frac * 100));
        else snprintf(t, sizeof t, "...");
        float w = gfx_text_w(F_SMALL, t) + 30;
        if (right - w < x) break;
        float bx = right - w;
        uint32_t c = C_BLUE;
        gfx_rrect(bx, 251, w, 16, 8, col_alpha(c, 0.16f), col_alpha(c, 0.12f));
        gfx_spr(&I_DOWNLOAD, bx + 4, 253, 12, 12, c);
        gfx_text(F_SMALL, bx + 19, 262.5f, t, text, ALIGN_L);
        right = bx - 6;
        break;
    }
    float room = right - x;
    if (room < 56 || !mus_active()) return;
    const Track *tr = mus_track();
    char lab[140];
    if (!tr || !tr->artist[0]) snprintf(lab, sizeof lab, "%s", tr ? tr->title : "");
    else snprintf(lab, sizeof lab, "%s - %s", tr->artist, tr->title);
    float w = gfx_text_w(F_SMALL, lab);
    if (w > room - 22) w = room - 22;
    float px = right - w;
    eq_bars(px - 20, 252, 14, 13, mus_level(), mus_state() == MUS_PLAYING, C_GREEN);
    gfx_text_fit(F_SMALL, px, 262.5f, w + 1, lab, mus_state() == MUS_PAUSED ? dim : text);
}

static void draw_footer(void) {
    if (TH->light) { gfx_rect(0, 248, SCR_W, 24, RGBA(255, 255, 255, TH->cut ? 250 : 220)); gfx_rect(0, 247, SCR_W, 1.5f, TH->ink); }
    else { gfx_vgrad(0, 246, SCR_W, 26, RGBA(0, 0, 0, 60), RGBA(0, 0, 0, 170)); gfx_rect(0, 246, SCR_W, 1, C_LINE); }
    if (mus_active() && mus_dur() > 0) gfx_rect(0, 245.5f, SCR_W * clamp01(mus_pos() / mus_dur()), 2.5f, C_GREEN);
    draw_running(footer_hints(8) + 4, 472, C_TEXT, C_DIM);
}

/* ---------- START map: every screen sits on the PSP button that opens it ---------- */
static void key_glyph(float cx, float cy, int k) {
    static const int D[4] = {1, 2, 4, 8};
    static const int F[4] = {3, 2, 0, 1};      /* triangle, circle, cross, square */
    if (k <= K_LEFT) dpad_icon(cx, cy, D[k]);
    else if (k == K_SELECT) key_cap(cx - 6, cy, "SELECT");
    else btn_icon(cx, cy, BTN_SPR[F[k - K_TRI]], btn_col(F[k - K_TRI]));
}

static void draw_dock(void) {
    static const float P[][2] = {
        [K_UP] = {120, 82}, [K_RIGHT] = {181, 134}, [K_DOWN] = {120, 186}, [K_LEFT] = {59, 134},
        [K_TRI] = {360, 82}, [K_CIRCLE] = {421, 134}, [K_CROSS] = {360, 186}, [K_SQUARE] = {299, 134}, [K_SELECT] = {240, 234}};
    float t = now - dock_t, a = ease_out(t * 5), ca = dock ? 1 : clamp01(1 - (now - dock_close_t) * 6);
    if (ca <= 0) return;
    gfx_layer(0, 0, ca);
    gfx_rect(0, 0, SCR_W, SCR_H, TH->light ? RGBA(255, 255, 255, (int)(244 * a)) : RGBA(4, 3, 10, (int)(244 * a)));
    int lv = dock ? dock : dock_was;
    const char *head = lv == 2 ? "More" : "Press the button of a screen";
    gfx_text(F_HEAD, 240, 30, head, C_TEXT, ALIGN_C);
    for (int side = 0; side < 2; side++) {     /* the PSP's two button groups */
        float cx = side ? 360 : 120;
        gfx_spr(&THINRING, cx - 60, 74, 120, 120, col_alpha(C_FAINT, 0.6f * a));
        fx_glow(cx, 134, 70, side ? C_VIOLET : C_PINK, 0.10f * a);
    }
    for (int p = 0; p <= NPAGES + (lv == 2); p++) {         /* NPAGES: the plate that turns the map's page; after it Find Wi-Fi */
        if (p < NPAGES && map_page(p) != lv) continue;
        int k = p < NPAGES ? PAGES[p].key : p > NPAGES ? K_CROSS : lv == 2 ? K_CIRCLE : K_SQUARE;
        const char *nm = p < NPAGES ? PAGES[p].name : p > NPAGES ? "WI-FI" : lv == 2 ? "BACK" : "MORE";
        float pop = ease_back((t - 0.02f * k) * 6), w = k == K_SELECT || k == K_DOWN ? 128 : 106, h = 38;
        gfx_layer((1 - clamp01(pop)) * (P[k][0] < 240 ? -10 : 10), 0, ca * clamp01(pop));
        float tx = P[k][0] - w / 2, ty = P[k][1] - h / 2, gx = tx + (k == K_SELECT ? 14 : 15), ix = tx + (k == K_SELECT ? 72 : 36);
        if (p == scr) panel_sel(tx, ty, w, h, 9);
        else panel(tx, ty, w, h);
        key_glyph(gx + (p == scr && TH->cut ? 3 : 0), P[k][1], k);
        if (p > NPAGES) gfx_spr(&I_WIFI, ix - 8, P[k][1] - 8, 16, 16, C_TEXT);
        else art_icon(p < NPAGES ? PAGES[p].icon : lv == 2 ? AI_HOME : AI_MORE, ix, P[k][1], 15, p == scr);
        gfx_text(F_SMALL, ix + 13, P[k][1] + 3.5f, nm, C_TEXT, ALIGN_L);
        gfx_layer(0, 0, ca);
    }
    gfx_text(F_SMALL, 472, 264, "START closes the map", C_DIM, ALIGN_R);
    gfx_layer(0, 0, 1);
}

/* ---------- toast + splash ---------- */
static void draw_toast(void) {
    float t = now - toast_t;
    if (t > 2.6f) return;
    float in = ease_back(t * 5), a = clamp01(in) * clamp01((2.6f - t) * 4);
    float w = gfx_text_w(F_BODY, toast) + 40, x = SCR_W / 2 - w / 2, y = 38 - (1 - in) * 20;
    gfx_layer(0, 0, a);
    fx_glow(SCR_W / 2, y + 12, w * 0.6f, toast_col, 0.25f);
    if (TH->cut) { gfx_rect(x, y, w, 24, TH->ink); gfx_rect(x, y, 5, 24, toast_col); gfx_text(F_BODY, x + 26, y + 16.5f, toast, RGB(255, 255, 255), ALIGN_L); }
    else {
        if (TH->light) { gfx_rrect(x + 3, y + 3, w, 24, 12, TH->ink, TH->ink); gfx_rrect(x, y, w, 24, 12, TH->ink, TH->ink); gfx_rrect(x + 1.5f, y + 1.5f, w - 3, 21, 10.5f, RGB(255, 255, 255), RGB(250, 247, 255)); }
        else { gfx_rrect(x, y, w, 24, 12, RGBA(40, 32, 58, 250), RGBA(26, 21, 40, 250)); gfx_rrect_line(x, y, w, 24, 12, 1, col_alpha(toast_col, 0.7f)); }
        gfx_text(F_BODY, x + 26, y + 16.5f, toast, C_TEXT, ALIGN_L);
    }
    gfx_disc(x + 14, y + 12, 6, toast_col);
    gfx_spr(toast_col == C_RED ? &I_ALERT : &I_CHECK, x + 9, y + 7, 10, 10, RGB(255, 255, 255));
    gfx_layer(0, 0, 1);
}

static void draw_splash(float t) {
    float w = art_word_w(38, "ANY ENGINE"), x = 240 - w / 2, a = clamp01(t * 5);
    if (TH->cut) art_focus(x - 14, 98, w + 28, 74);
    draw_background(now);
    gfx_layer(0, (1 - ease_out(t * 3)) * 6, a);
    panel(x - 16, 98, w + 32, 76);
    art_word(x, 112, 38, "ANY ENGINE", C_TEXT);
    gfx_text(F_SMALL, 240, 166, "version " APP_VERSION, C_DIM, ALIGN_C);
    gfx_layer(0, 0, 1);
}

/* ---------- navigation ---------- */
static void set_screen(int s, int d) {
    if (s == scr || s < 0 || s >= NPAGES) return;
    prev_scr = scr;
    scr = s;
    dir = d;
    trans = page_modal(prev_scr) || page_modal(s) ? 1 : 0;       /* full-screen pages just appear */
    scr_enter[s] = 0;
    if (PAGES[s].ops->enter) PAGES[s].ops->enter();
}
void go_page(int p) { set_screen(p, p > scr ? 1 : -1); }
int cur_page(void) { return scr; }
/* L / R: round the main pages. On an extra page: through the extra ones, and out at either end */
static void turn_page(int d) {
    if (scr < NTABS) set_screen((scr + d + NTABS) % NTABS, d);
    else set_screen(scr + d < PG_NOTES ? NTABS - 1 : scr + d >= NPAGES ? PG_HOME : scr + d, d);
}

static void handle(Input *in) {
    if (boot_t < SPLASH) { if (in->pressed) boot_t = SPLASH; return; }
    const PageOps *ops = PAGES[scr].ops;
    if (page_modal(scr)) { ops->modal_input(in); return; }
    uint32_t pr = in->pressed;
    if (dock) {
        int hit = -1;
        if (pr & KEYMASK[dock == 2 ? K_CIRCLE : K_SQUARE]) { dock = 3 - dock; dock_t = now; sfx(SFX_MOVE); return; }
        int wifi = dock == 2 && (pr & B_CROSS);
        for (int p = 0; p < NPAGES; p++) if (map_page(p) == dock && (pr & KEYMASK[PAGES[p].key])) { hit = p; break; }
        if (hit < 0 && !wifi && !(pr & B_START)) return;
        dock_was = dock;
        dock = 0;
        dock_close_t = now;
        sfx(hit < 0 && !wifi ? SFX_BACK : SFX_SELECT);
        if (hit >= 0) go_page(hit);
        if (wifi) { go_page(PG_SETUP); wifi_open(); }
        return;
    }
    if (scr == PG_HOME && up_open()) { up_input(in); return; }
    if (pr & B_START) { dock = 1; dock_t = now; sfx(SFX_SELECT); return; }
    int dp = PAGES[scr].dpad;
    if (pr & (B_RTRIGGER | (dp ? B_RIGHT : 0))) { turn_page(1); sfx(SFX_MOVE); return; }
    if (pr & (B_LTRIGGER | (dp ? B_LEFT : 0))) { turn_page(-1); sfx(SFX_MOVE); return; }
    if (ops->input) ops->input(in);
}

/* ---------- main hooks ---------- */
void app_init(void) {
    const char *b = plat_base(), *root = plat_root();
    str_copy(P_BASE, sizeof P_BASE, b);
    snprintf(p_config, sizeof p_config, "%sconfig.txt", b);
    snprintf(P_NOTES, sizeof P_NOTES, "%sNOTES", b);
    snprintf(P_DRAW, sizeof P_DRAW, "%sDRAW", b);
    snprintf(P_CHATS, sizeof P_CHATS, "%sCHATS", b);
    snprintf(P_COVERS, sizeof P_COVERS, "%sCOVERS", b);
    snprintf(P_GAMEDIR, sizeof P_GAMEDIR, "%sPSP/GAME", root);
    snprintf(P_MUSIC, sizeof P_MUSIC, "%sMUSIC", root);
    int first = load_config();
    pic_init();                                /* these threads first: the Wi-Fi's modules need memory, too */
    audio_init();
    if (first) config_save();                  /* once: from now on SETUP decides about the look */
    thumbs_init();
    for (int p = 0; p < NPAGES; p++)
        if (PAGES[p].ops->init) PAGES[p].ops->init();
}

void app_frame(float dt, uint32_t b, float ax, float ay) {
    now += dt;
    frame_dt = dt;
    boot_t += dt;
    Input in = {b, b & ~prev_btn, prev_btn & ~b, ax, ay, dt};
    prev_btn = b;
    voice_input(&in, boot_t >= SPLASH && !dock);
    handle(&in);

    netm_frame(dt, page_wants_net(scr) || voice_wants_net());       /* already during the splash: HOME is connected sooner */
    thumbs_frame();
    audio_frame(dt);
    up_tick();
    for (int p = 0; p < NPAGES; p++)
        if (PAGES[p].ops->tick) PAGES[p].ops->tick(dt);

    trans = clamp01(trans + dt / 0.32f);
    for (int i = 0; i < NPAGES; i++) scr_enter[i] += dt;

    gfx_begin(C_BG0);
    int modal = page_modal(scr);
    if (modal != was_modal) { was_modal = modal; scr_enter[scr] = 0; }
    if (boot_t < SPLASH) { draw_splash(boot_t); draw_toast(); gfx_end(); return; }
    float la = clamp01((boot_t - SPLASH) / 0.3f);
    draw_background(now);
    gfx_base(0, 0, la);
    if (modal) PAGES[scr].ops->modal_draw();
    else {
        float p = ease_out(trans);
        if (p < 1) {
            gfx_base(-dir * 40 * p, 0, (1 - p) * la);
            if (PAGES[prev_scr].ops->draw) PAGES[prev_scr].ops->draw(99);
        }
        gfx_base(dir * 40 * (1 - p), 0, p * la);
        PAGES[scr].ops->draw(scr_enter[scr]);
        gfx_base(0, 0, la);
        draw_header();
        draw_footer();
        if (scr == PG_HOME && up_open()) up_draw();
        draw_dock();
    }
    voice_draw();
    draw_toast();
    gfx_base(0, 0, 1);
    gfx_end();
}

int app_test_idle(void) {
    if (netm_busy() || relay_busy()) return 0;
    if (job_busy(JQ_IO) || job_busy(JQ_IMG) || covers_busy()) return 0;
    if (PAGES[scr].ops->busy && PAGES[scr].ops->busy()) return 0;
    if (mus_state() == MUS_LOADING) return 0;
    return 1;
}

void app_exit(void) {
    lv_stop_all();
    fw_save_words();
    audio_exit();
    netm_shutdown();
}
