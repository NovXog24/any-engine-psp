/* SETUP: the Wi-Fi connection, Find Wi-Fi (scr_wifi.c), the Toughbook's address and key, sounds, the look, and one short page about
 * what this app touches. The right side shows how far the connection gets and the numbers behind it. */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "ui.h"
#include "relay.h"
#include "flower.h"
#include "scr_wifi.h"
#include "update.h"

enum { R_PROFILE, R_FIND, R_WIFI, R_RELAY, R_KEY, R_UPDATE, R_SOUND, R_VOLUME, R_LOOK, R_SAFETY, NROWS };
static const char *ROWNAME[NROWS] = {"Wi-Fi connection", "Find Wi-Fi", "Wi-Fi", "Toughbook", "Pairing key", "Update", "Button sounds", "Volume", "Look", "Safety"};
enum { M_NONE, M_KEY, M_ADDR, M_SAFETY };
static int row, sheet;
static int checking;                            /* M_KEY / M_ADDR: a toast says how the check ended */
static float row_y = -1;
static Repeat rep_ud, rep_lr;
static Flower FW;
static char fbuf[32];

static int wants(void) { return 1; }

static void open_sheet(int kind) {
    sheet = kind;
    if (kind == M_KEY) {
        fw_init(&FW, fbuf, sizeof fbuf, FW_UPPER | FW_CANCEL, "pair");
        FW.allow = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789";
        FW.maxlen = 10;
        fw_set(&FW, CFG.relay_key);
    } else if (kind == M_ADDR) {
        fw_init(&FW, fbuf, sizeof fbuf, FW_DIGITS | FW_CANCEL, "search");
        FW.allow = "0123456789.:";
        FW.maxlen = 21;
        char cur[48];
        snprintf(cur, sizeof cur, "%s:%d", CFG.relay_ip[0] ? CFG.relay_ip : "192.168.1.50", CFG.relay_port);
        fw_set(&FW, cur);
    }
}

/* 1 ok, 0 not an address, -1 not on a home network */
static int parse_addr(const char *s, char *ip, int n, int *port) {
    int a, b, c, d, p = CFG.relay_port;
    char tail;
    int k = sscanf(s, "%d.%d.%d.%d:%d%c", &a, &b, &c, &d, &p, &tail);
    if (k != 4 && k != 5) return 0;
    if (a < 0 || a > 255 || b < 0 || b > 255 || c < 0 || c > 255 || d < 0 || d > 255 || p <= 0 || p > 65535) return 0;
    snprintf(ip, n, "%d.%d.%d.%d", a, b, c, d);
    *port = p;
    return ip_is_lan(ip) ? 1 : -1;
}

static int modal(void) { return sheet != M_NONE || wifi_is_open(); }

static void modal_input(Input *in) {
    if (wifi_is_open()) { wifi_input(in); return; }
    if (sheet == M_SAFETY) {
        if (in->pressed & (B_CIRCLE | B_CROSS | B_START)) { sheet = M_NONE; sfx(SFX_BACK); }
        return;
    }
    int r = fw_input(&FW, in);
    if (r == FW_CANCELLED) { sheet = M_NONE; return; }
    if (r != FW_DONE) return;
    if (sheet == M_KEY) {
        if (FW.len != 10) { say("The pairing key has 10 characters", C_RED); return; }
        netm_try_key(fbuf);
        say("Asking the Toughbook if the key is right", C_BLUE);
    } else {
        char ip[40];
        int port, pa = parse_addr(fbuf, ip, sizeof ip, &port);
        if (pa == 0) { say("Type an address like 192.168.1.50:8765", C_RED); return; }
        if (pa < 0) { say("Only home network addresses work here (192.168.x.x or 10.x.x.x)", C_RED); return; }
        netm_try_address(ip, port);
        say("Looking for the Toughbook there", C_BLUE);
    }
    checking = sheet;
    sheet = M_NONE;
}

/* only what this program really does; the test suite checks the write rules */
static void draw_safety(void) {
    static const char *const T[][2] = {
        {"Saved games are never touched", "Nothing is written to PSP/SAVEDATA or ISO. Songs go to MUSIC, a game into its own folder. A game that is already there is replaced only after you say yes."},
        {"It talks to the Toughbook only", "Websites, the chat, games, films and music all come through the Toughbook. Only home network addresses are accepted."},
        {"Protected between the PSP and the Toughbook", "Everything on the way is encrypted with this PSP's own key. The Toughbook can take the key back at any time."},
        {"What is stored on this card", "This PSP's keys for the Toughbook, PC-AI.html for your other devices, your chats, notes and drawings. No passwords."},
        {"Wi-Fi goes off by itself", "It is on in HOME, SETUP and every online screen, and off 8 seconds after you open NOTES or DRAW."}};
    sheet_bar(&I_SHIELD, "Safety", "SETUP");
    for (int i = 0; i < 5; i++) {
        float y = 32 + i * 43;
        panel(10, y, 460, 38);
        gfx_spr(&I_CHECK, 19, y + 11, 15, 15, C_GREEN);
        gfx_text(F_BODY, 44, y + 13.5f, T[i][0], C_TEXT, ALIGN_L);
        gfx_text_wrap(F_SMALL, 44, y + 24.5f, 418, 10.5f, 2, T[i][1], C_DIM);
    }
    over_bar(251, 21, 0);
    hint_btn(8, 262, 2, "back");
}

static void modal_draw(void) {
    if (wifi_is_open()) { wifi_draw(); return; }
    if (sheet == M_SAFETY) { draw_safety(); return; }
    int key = sheet == M_KEY;
    sheet_bar(key ? &I_KEY : &I_WIFI, key ? "Pairing key" : "The Toughbook's address", "SETUP");
    panel(8, 30, 464, 114);
    gfx_text(F_BODY, 22, 50, key ? "The relay window on the Toughbook shows a 10-character key" : "The Toughbook's address on this Wi-Fi", C_TEXT, ALIGN_L);
    gfx_text(F_SMALL, 22, 64, key ? "\"python relay.py show-key\" shows it again. Letters and 2 to 9 only." :
             "Home Wi-Fi: like 192.168.1.50   The Toughbook's own Wi-Fi: 192.168.137.1   Port 8765", C_DIM, ALIGN_L);
    fw_draw_field(&FW, 22, 78, 340, 30, key ? "10 characters" : "192.168.1.50:8765");
    if (key) {
        char cnt[24];
        snprintf(cnt, sizeof cnt, "%d of 10", FW.len);
        gfx_text(F_HEAD, 456, 99, cnt, FW.len == 10 ? say_col(C_GREEN) : C_DIM, ALIGN_R);
    }
    gfx_text(F_SMALL, 22, 132, key ? "START pair   hold SELECT cancel" : "START search   hold SELECT cancel", C_DIM, ALIGN_L);
    fw_draw_keys(&FW, 150);
    fw_draw_hold(&FW, 420, 126);
}

static void value_text(int r, char *o, int n) {
    int np = netm_profiles();
    switch (r) {
    case R_PROFILE:
        if (CFG.wifi_profile[0]) snprintf(o, n, "%s", CFG.wifi_profile);
        else if (np == 0) snprintf(o, n, netm_state() == NS_STARTING ? "looking" : "none saved on this PSP");
        else if (np == 1) snprintf(o, n, "%s", netm_profile_name(0));
        else snprintf(o, n, "choose with left / right");
        break;
    case R_FIND: snprintf(o, n, "shows networks in range"); break;
    case R_WIFI: snprintf(o, n, "%s", !CFG.wifi_auto ? "off" : netm_wifi_on() ? "on" : "comes on by itself"); break;
    case R_RELAY: snprintf(o, n, netm_relay_ip()[0] ? "%s:%d" : "not found yet", netm_relay_ip(), CFG.relay_port); break;
    case R_KEY:
        if (CFG.link_id[0] && strcmp(CFG.link_id, CFG.link_off)) snprintf(o, n, "this PSP has its own key");
        else if (strlen(CFG.relay_key) == 10) snprintf(o, n, "%.2s ...... %.2s", CFG.relay_key, CFG.relay_key + 8);
        else snprintf(o, n, "not set");
        break;
    case R_UPDATE: up_text(o, n); break;
    case R_SOUND: snprintf(o, n, "%s", CFG.sound ? "on" : "off"); break;
    case R_VOLUME: snprintf(o, n, "%d of 10", CFG.volume); break;
    case R_LOOK: snprintf(o, n, "%s", TH->name); break;
    default: snprintf(o, n, "what this app touches"); break;
    }
}

static float row_hints(float x) {
    switch (row) {
    case R_PROFILE: return netm_profiles() > 1 ? hint_key(x, 259, "< >", "choose") : hint_btn(x, 259, 0, "connect");
    case R_FIND: return hint_btn(x, 259, 0, "look for networks");
    case R_WIFI: return hint_btn(x, 259, 0, CFG.wifi_auto ? "switch off" : "switch on");
    case R_RELAY: x = hint_btn(x, 259, 0, "search again"); return hint_btn(x, 259, 3, "type the address");
    case R_KEY: return hint_btn(x, 259, 0, "type the key");
    case R_UPDATE: return hint_btn(x, 259, 0, "look for a new version");
    case R_SOUND: return hint_btn(x, 259, 0, "on / off");
    case R_VOLUME: case R_LOOK: return hint_key(x, 259, "< >", "change");
    default: return hint_btn(x, 259, 0, "read");
    }
}
static float hints(float x) { x = row_hints(x); return hint_btn(x, 259, 2, "home"); }

static void input(Input *in) {
    int mv = key_repeat(&rep_ud, in, B_UP, B_DOWN, 0.38f, 0.09f), lr = key_repeat(&rep_lr, in, B_LEFT, B_RIGHT, 0.38f, 0.12f);
    uint32_t pr = in->pressed;
    if (mv) { row = (row + mv + NROWS) % NROWS; sfx(SFX_MOVE); }
    if (pr & B_CIRCLE) { sfx(SFX_BACK); go_page(PG_HOME); return; }
    int x = (pr & B_CROSS) != 0, np = netm_profiles();
    if (!lr && !x && !(pr & B_TRIANGLE)) return;
    switch (row) {
    case R_PROFILE:
        if (lr && np > 1) {
            int cur = -1;
            char nm[sizeof CFG.wifi_profile];
            for (int i = 0; i < np; i++) {      /* config.txt holds the name in plain ASCII */
                ascii_clean(nm, sizeof nm, netm_profile_name(i));
                if (!strcmp(nm, CFG.wifi_profile)) cur = i;
            }
            netm_choose_profile(cur < 0 ? 0 : (cur + lr + np) % np);
            sfx(SFX_MOVE);
        } else if (x) { netm_connect(); sfx(SFX_SELECT); }
        break;
    case R_FIND: if (x) { wifi_open(); sfx(SFX_SELECT); } break;
    case R_WIFI: if (lr || x) { if (CFG.wifi_auto) netm_wifi_off(); else netm_connect(); sfx(SFX_SELECT); } break;
    case R_RELAY:
        if (x) { netm_rediscover(); checking = M_ADDR; sfx(SFX_SELECT); }
        else if (pr & B_TRIANGLE) { open_sheet(M_ADDR); sfx(SFX_SELECT); }
        break;
    case R_KEY: if (x) { open_sheet(M_KEY); sfx(SFX_SELECT); } break;
    case R_UPDATE: if (x) { sfx(SFX_SELECT); up_look(); } break;
    case R_SOUND: if (lr || x) { CFG.sound = !CFG.sound; config_save(); sfx(SFX_SELECT); } break;
    case R_VOLUME: {
        int v = CFG.volume + lr;
        if (!lr) break;
        if (v < 0 || v > 10) { sfx(SFX_ERROR); break; }
        CFG.volume = v;
        config_save();
        sfx(SFX_MOVE);                          /* heard at the new level */
        break;
    }
    case R_LOOK: if (lr || x) { theme_set(theme_idx + (lr ? lr : 1)); config_save(); sfx(SFX_MOVE); } break;
    default: if (x) { open_sheet(M_SAFETY); sfx(SFX_SELECT); } break;
    }
}

static void link_node(float cx, float cy, const Spr *ic, const char *name, int state) {
    uint32_t c = state == 2 ? C_GREEN : state == 1 ? C_BLUE : state == -1 ? C_RED : C_FAINT;
    fx_glow(cx, cy, 26, c, state ? 0.3f : 0.1f);
    gfx_disc(cx, cy, 14, c);
    gfx_disc(cx, cy, 12.4f, TH->light ? RGB(255, 255, 255) : TH->panel_t | 0xFF000000u);
    if (state == 1) spinner(cx, cy, 17, c);
    gfx_spr(ic, cx - 8, cy - 8, 16, 16, TH->light ? c : C_TEXT);
    gfx_text(F_SMALL, cx, cy + 26, name, C_DIM, ALIGN_C);
}

static void fact(float x, float *y, float w, const char *k, const char *v, uint32_t c) {
    gfx_text(F_SMALL, x, *y, k, C_FAINT, ALIGN_L);
    float vw = gfx_text_w(F_SMALL, v), room = w - gfx_text_w(F_SMALL, k) - 8;
    if (vw > room) gfx_text_fit(F_SMALL, x + w - room, *y, room, v, say_col(c));
    else gfx_text(F_SMALL, x + w, *y, v, say_col(c), ALIGN_R);
    *y += 14;
}

static void draw(float enter) {
    const float CY = 40, lx = 10, lw = 282, rh = 197.0f / NROWS;
    float target = CY + 3 + row * rh;
    row_y = row_y < 0 ? target : approach(row_y, target, frame_dt, 18);
    float a = ease_out(enter * 3);
    gfx_layer(0, (1 - a) * 10, a);
    panel(lx, CY, lw, 202);
    panel_sel(lx + 4, row_y, lw - 8, rh - 2, 7);
    for (int r = 0; r < NROWS; r++) {
        float y = CY + 3 + r * rh + rh / 2 + 3;
        char v[64];
        value_text(r, v, sizeof v);
        uint32_t c = r == row ? C_TEXT : C_DIM;
        gfx_text(F_SMALL, lx + 16, y, ROWNAME[r], c, ALIGN_L);
        if (r == R_VOLUME) {
            bar(lx + 122, y - 6, 100, 5, CFG.volume / 10.0f, C_PINK, C_VIOLET);
            gfx_text(F_SMALL, lx + lw - 14, y, v, c, ALIGN_R);
        } else gfx_text_fit(F_BODY, lx + 122, y + 0.5f, lw - 134, v, c);
    }
    gfx_layer(0, 0, 1);

    /* how far it gets, and the numbers for when it does not */
    float ra = ease_out(enter * 3 - 0.2f), rx = 299, rw = 171;
    gfx_layer(0, (1 - ra) * 10, ra);
    panel(rx, CY, rw, 202);
    int s = netm_state();
    int wst = s == NS_OFF ? 0 : s == NS_STARTING || s == NS_CONNECTING ? 1 : s == NS_INIT_FAILED || s == NS_NO_PROFILE || s == NS_SWITCH_OFF || s == NS_WIFI_FAILED ? -1 : 2;
    int rst = s == NS_PAIRED ? 2 : s == NS_SEARCHING ? 1 : s == NS_NO_RELAY || s == NS_NEED_KEY ? -1 : 0;
    float ny = CY + 24;
    for (int k = 0; k < 2; k++) {
        float x0 = rx + 39 + k * 55;
        int on = k == 0 ? wst == 2 : rst == 2;
        gfx_rect(x0, ny - 1, 27, 2, on ? C_GREEN : col_alpha(C_FAINT, 0.5f));
        if (on) gfx_disc(x0 + 27 * fmodf(now * 0.8f + k * 0.5f, 1), ny, 2.6f, C_GREEN);
    }
    link_node(rx + 25, ny, &I_PSP, "PSP", 2);
    link_node(rx + 80, ny, &I_WIFI, "WI-FI", wst);
    link_node(rx + 135, ny, &I_LAPTOP, "TOUGHBOOK", rst);
    NetDiag d;
    netm_diag(&d);
    uint32_t c = d.level == 3 ? C_RED : d.level == 2 ? C_AMBER : d.level == 1 ? C_BLUE : d.ok ? C_GREEN : C_DIM;
    float y = CY + 68;
    y += 12 * gfx_text_wrap(F_SMALL, rx + 12, y, rw - 22, 12, 3, d.what, say_col(c)) + 2;
    y += 12 * gfx_text_wrap(F_SMALL, rx + 12, y, rw - 22, 12, 5, d.todo, C_DIM);
    float fy = CY + 144, fw = rw - 24;
    if (y > fy) fy = y + 2;
    char l[64];
    int w2 = netm_wpa2();
    gfx_rect(rx + 12, fy - 10, fw, 1, col_alpha(C_FAINT, 0.4f));
    fy += 3;
    fact(rx + 12, &fy, fw, "WPA2 plugin", w2 == 1 ? "loaded" : w2 == 0 ? "not loaded" : "not checked", w2 == 1 ? C_GREEN : w2 == 0 ? C_RED : C_DIM);
    if (netm_fail_code()) { snprintf(l, sizeof l, "%08X", netm_fail_code()); fact(rx + 12, &fy, fw, "error code", l, C_DIM); }
    if (netm_ip()[0]) fact(rx + 12, &fy, fw, "this PSP", netm_ip(), C_DIM);
    if (netm_relay_version()[0]) fact(rx + 12, &fy, fw, "relay", netm_relay_version(), C_DIM);
    if (netm_retry_in() && fy < CY + 198) { snprintf(l, sizeof l, "in %d s", netm_retry_in()); fact(rx + 12, &fy, fw, "next try", l, C_DIM); }
    gfx_layer(0, 0, 1);
}

static int busy(void) { return !modal() && netm_busy(); }

static void tick(float dt) {
    (void)dt;
    if (!checking || netm_busy()) return;
    int s = netm_state(), k = checking;
    checking = 0;
    if (s == NS_PAIRED) say(k == M_KEY ? "Paired. The key is saved" : "The Toughbook answers", C_GREEN);
    else if (s == NS_NEED_KEY) say(k == M_KEY ? "The Toughbook did not accept that key" : "Found it. Now type its pairing key", k == M_KEY ? C_RED : C_AMBER);
    else if (s != NS_OFF) { NetDiag d; netm_diag(&d); say(d.what, C_RED); }
}

const PageOps SETUP_PAGE = {NULL, NULL, draw, input, modal, modal_draw, modal_input, wants, hints, busy, tick};
