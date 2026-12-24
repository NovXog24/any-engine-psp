/* SETUP, Find Wi-Fi: the networks in range, which of them the PSP already has, and for a new one the exact
 * steps in the PSP's own Settings.
 *
 * The list is real (the PSP's Wi-Fi library looks around). Saving is not done here, and the screen says so: on
 * firmware 6.61 the calls that once let a program create a connection are gone, and writing into the PSP's
 * settings store by hand could damage every saved connection. So nothing here writes one, the password is only
 * ever typed in the PSP's Settings, and saved connections stay as they are. What this app keeps is the name of
 * the network the owner is adding (config.txt, wifi_next), so that it can use it by itself afterwards. */
#include <stdio.h>
#include <string.h>
#include "ui.h"
#include "relay.h"
#include "netx.h"
#include "scr_wifi.h"

#define ROWS 7
#define PSP_MAX 10                     /* connections a PSP can keep (Sony's manual) */
enum { OFF, LIST, GUIDE };
static int view, sel, top, n, hidden, seen, edit;
static NetAp A[NET_MAX_AP];
static Repeat rep;

static void look(void) { n = sel = top = seen = 0; netm_scan(); }
void wifi_open(void) { view = LIST; look(); }
int wifi_is_open(void) { return view != OFF; }

static const char *sec_word(const NetAp *a) {
    switch (a->sec) {
    case NSEC_OPEN: return "no password";
    case NSEC_WEP: return "WEP";
    case NSEC_WPA: return "WPA (TKIP)";
    case NSEC_AES: return "WPA2 / WPA (AES)";
    default: return netm_wpa2() == 1 ? "not for a PSP" : "WPA2 or newer";
    }
}
static const char *sec_choice(const NetAp *a) {      /* the words in the PSP's own menu */
    return a->sec == NSEC_OPEN ? "None" : a->sec == NSEC_WEP ? "WEP" : a->sec == NSEC_WPA ? "WPA-PSK (TKIP)" : "WPA-PSK (AES)";
}

void wifi_input(Input *in) {
    uint32_t pr = in->pressed;
    if (view == GUIDE) {
        if (pr & B_CIRCLE) { view = LIST; sfx(SFX_BACK); return; }
        if ((pr & B_CROSS) && !edit && (A[sel].sec != NSEC_OTHER)) {
            char m[96];
            ascii_clean(CFG.wifi_next, sizeof CFG.wifi_next, A[sel].ssid);
            config_save();
            snprintf(m, sizeof m, "Good. After you saved it, this app uses %.33s by itself", CFG.wifi_next);
            say(m, C_GREEN);
            view = LIST;
            sfx(SFX_SELECT);
        }
        return;
    }
    if (pr & B_CIRCLE) { view = OFF; sfx(SFX_BACK); return; }
    if (netm_scan_state() == SCAN_RUNNING) return;
    if (pr & B_SQUARE) { look(); sfx(SFX_SELECT); return; }
    if (!n) return;
    int mv = key_repeat(&rep, in, B_UP, B_DOWN, 0.38f, 0.09f);
    if (mv) { sel = (sel + mv + n) % n; sfx(SFX_MOVE); }
    if (sel < top) top = sel;
    if (sel >= top + ROWS) top = sel - ROWS + 1;
    int p = netm_profile_for(A[sel].ssid);
    if ((pr & B_CROSS) && p >= 0) {
        char m[96];
        snprintf(m, sizeof m, "Using the saved connection %.48s", netm_profile_name(p));
        netm_choose_profile(p);
        netm_connect();
        say(m, C_GREEN);
        view = OFF;
        sfx(SFX_SELECT);
    } else if (pr & (p >= 0 ? B_TRIANGLE : B_CROSS)) { edit = p >= 0; view = GUIDE; sfx(SFX_SELECT); }
}

static void bars(float x, float y, int pct, uint32_t c) {
    for (int i = 0; i < 4; i++) {
        float h = 4 + i * 3;
        gfx_rect(x + i * 5, y - h, 3.5f, h, pct > i * 25 ? c : col_alpha(C_FAINT, 0.45f));
    }
}

/* one short word about what is missing, most useful first */
static void note(char *o, int cap) {
    int cur = netm_current_profile();
    const char *want = netm_profile_net(cur);
    int here = 0;
    for (int i = 0; i < n; i++) here |= !strcmp(A[i].ssid, want);
    char nm[40];
    ascii_clean(nm, sizeof nm, want);
    if (netm_wpa2() == 0) snprintf(o, cap, "WPA2 is not loaded: start LME Launcher before you add or join a WPA2 network.");
    else if (n && want[0] && !here) snprintf(o, cap, "Your network %s is not in the list: out of range, or it sends on 5 GHz only. A PSP sees 2.4 GHz only (mode b/g/n mixed).", nm);
    else snprintf(o, cap, "Your network is missing? A PSP sees 2.4 GHz Wi-Fi only, never 5 GHz. The router needs 2.4 GHz on, mode b/g/n mixed.");
    if (hidden) snprintf(o + strlen(o), cap - strlen(o), " %d without a name not shown.", hidden);
}

static void draw_list(void) {
    int s = netm_scan_state();
    char l[260];
    snprintf(l, sizeof l, s == SCAN_DONE ? "%d in range" : "SETUP", n);
    sheet_bar(&I_WIFI, "Find Wi-Fi", l);
    if (s == SCAN_RUNNING) {
        panel(70, 74, 340, 110);
        spinner(240, 112, 12, C_VIOLET);
        gfx_text(F_HEAD, 240, 148, "Looking for networks", C_TEXT, ALIGN_C);
        gfx_text(F_SMALL, 240, 165, "The connection pauses for a few seconds and comes back by itself.", C_DIM, ALIGN_C);
    } else if (s == SCAN_FAILED) message_card(60, 60, 360, 140, &I_ALERT, C_RED, "No list", netm_scan_error());
    else if (!n) message_card(50, 40, 380, 156, &I_NOWIFI, C_AMBER, "No Wi-Fi network is in range",
                              "A PSP sees 2.4 GHz Wi-Fi only. A network that sends on 5 GHz only never shows up here: switch 2.4 GHz on in the router or the phone's hotspot, mode b/g/n mixed.");
    else {
        panel(8, 30, 464, ROWS * 25 + 6);
        for (int k = 0; k < ROWS && top + k < n; k++) {
            const NetAp *a = &A[top + k];
            float y = 33 + k * 25;
            int on = top + k == sel, saved = netm_profile_for(a->ssid) >= 0;
            char nm[40];
            if (on) panel_sel(12, y, 456, 24, 7);
            bars(22, y + 18, a->signal, a->signal > 50 ? C_GREEN : a->signal > 25 ? C_AMBER : C_RED);
            ascii_clean(nm, sizeof nm, a->ssid);
            gfx_text_fit(F_BODY, 50, y + 16.5f, 178, nm, on ? C_TEXT : C_DIM);
            gfx_text(F_SMALL, 236, y + 16, sec_word(a), a->sec == NSEC_OTHER || a->sec == NSEC_OPEN ? say_col(C_AMBER) : C_DIM, ALIGN_L);
            snprintf(l, sizeof l, "%d%%", a->signal);
            gfx_text(F_SMALL, 372, y + 16, l, C_DIM, ALIGN_R);
            gfx_text(F_SMALL, 460, y + 16, saved ? "saved" : a->sec == NSEC_OTHER ? "cannot join" : "new", say_col(saved ? C_GREEN : a->sec == NSEC_OTHER ? C_AMBER : C_VIOLET), ALIGN_R);
        }
        scroll_thumb(469, 34, ROWS * 25 - 4, ROWS, n, top);
    }
    if (s == SCAN_DONE && n) {
        note(l, sizeof l);
        panel(8, 215, 464, 32);
        gfx_text_wrap(F_SMALL, 18, 227.5f, 446, 11.5f, 2, l, C_DIM);
    }
    over_bar(251, 21, 0);
    float x = 8;
    if (s == SCAN_DONE && n) {
        if (netm_profile_for(A[sel].ssid) >= 0) { x = hint_btn(x, 262, 0, "use it"); x = hint_btn(x, 262, 3, "password changed?"); }
        else x = hint_btn(x, 262, 0, A[sel].sec == NSEC_OTHER ? "why not?" : "how to add it");
    }
    if (s != SCAN_RUNNING) x = hint_btn(x, 262, 1, "look again");
    hint_btn(x, 262, 2, "back");
}

static void draw_guide(void) {
    const NetAp *a = &A[sel];
    char nm[40], t[8][150];
    int k = 0, lme = netm_wpa2() == 0;
    ascii_clean(nm, sizeof nm, a->ssid);
#define STEP(...) snprintf(t[k++], sizeof t[0], __VA_ARGS__)
    sheet_bar(&I_WIFI, edit ? "New password for a saved network" : a->sec == NSEC_OTHER ? "This network does not work yet" : "Add a network", nm);
    const char *head;
    if (a->sec == NSEC_OTHER && lme) {
        head = "The PSP does not know this network's security. It is most likely WPA2, and the WPA2 plugin is not loaded.";
        STEP("Press the PS button (HOME) and leave this app.");
        STEP("Game, Memory Stick: start LME Launcher. It is needed once after every full power-off.");
        STEP("Come back here: SETUP, Find Wi-Fi. The network should then show as WPA2.");
    } else if (a->sec == NSEC_OTHER) {
        head = "The PSP does not know this network's security, even with the WPA2 plugin. It may be WPA3 only, or a sign-in for companies.";
        STEP("If it is your router or your phone's hotspot: set its security to WPA2-PSK (AES), 2.4 GHz.");
        STEP("Then look again here. A PSP cannot join WPA3 networks.");
        STEP("Already set like that? The PSP's own Settings have the last word: Network Settings, Infrastructure Mode, [New Connection], Scan.");
    } else {
        head = "This app shows the network but cannot save it: this PSP firmware gives programs no safe way. Its own Settings can. Type the password only there.";
        if (lme && a->sec == NSEC_AES) STEP("Start LME Launcher first, or the PSP cannot join a WPA2 network.");
        if (edit) {
            STEP("PS button (HOME), leave the app. Settings, Network Settings, Infrastructure Mode.");
            STEP("On \"%.40s\": TRIANGLE, Edit. RIGHT past the network name.", netm_profile_name(netm_profile_for(a->ssid)));
            STEP("Security: %s, RIGHT. X on the key, type the new password, START.", sec_choice(a));
            STEP("RIGHT through the other pages without changes, then X saves.");
        } else {
            STEP(netm_profiles() >= PSP_MAX ? "The PSP is full (%d saved). Settings, Network Settings, Infrastructure Mode: delete one you no longer need." :
                 "PS button (HOME), leave the app. Settings, Network Settings, Infrastructure Mode, [New Connection].", netm_profiles());
            STEP("Scan, RIGHT. Pick \"%s\", RIGHT, RIGHT.", nm);
            if (a->sec == NSEC_OPEN) STEP("Security: None, RIGHT. Anyone nearby can listen in on such a network.");
            else STEP("Security: %s, RIGHT. X, type the Wi-Fi password, START, RIGHT.", sec_choice(a));
            STEP("Address Settings: Easy, RIGHT. Keep the name, RIGHT, RIGHT. X saves, X tests it.");
        }
        STEP("Start ANY ENGINE again.%s", edit ? "" : " With X here it then uses this network by itself.");
    }
#undef STEP
    panel(8, 30, 464, 36);
    gfx_text_wrap(F_SMALL, 18, 44, 446, 12, 2, head, C_TEXT);
    for (int i = 0; i < k; i++) {
        float y = 72 + i * 29;
        char d[4];
        panel(8, y, 464, 26);
        gfx_rect(8, y, 24, 26, TH->pal[1 + i % 5]);
        snprintf(d, sizeof d, "%d", i + 1);
        gfx_text(F_HEAD, 20, y + 18, d, TH->light ? TH->ink : RGB(20, 18, 28), ALIGN_C);
        gfx_text_wrap(F_SMALL, 40, y + (text_wrap(F_SMALL, t[i], (int)strlen(t[i]), 424, (int[2]){0}, (int[2]){0}, 2) > 1 ? 11 : 16.5f), 424, 11, 2, t[i], C_TEXT);
    }
    over_bar(251, 21, 0);
    float x = 8;
    if (!edit && a->sec != NSEC_OTHER) x = hint_btn(x, 262, 0, "use it when I come back");
    hint_btn(x, 262, 2, "back to the list");
}

void wifi_draw(void) {
    if (!seen && netm_scan_state() == SCAN_DONE) { n = net_scan_list(A, NET_MAX_AP, &hidden); seen = 1; }
    if (view == GUIDE) draw_guide(); else draw_list();
}
