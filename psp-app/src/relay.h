/* Wi-Fi lifecycle, finding the Toughbook's relay / pairing, the diagnosis HOME shows, and a request queue
 * on top of the aenet module.
 *
 * Wi-Fi policy (SETUP, Safety says the same): HOME, SETUP and the online screens want the network,
 * NOTES and DRAW do not. The net modules load on a background thread the first time it is wanted. Wi-Fi goes off
 * NETM_GRACE seconds after the last screen that wants it was left and no transfer is running. A failed join
 * or an unanswered search is tried again by itself after 4, 8, 15, 30, then every 60 seconds.
 * Every request goes to the Toughbook's relay only, inside the protected link (link.h).
 *
 * The net module runs one HTTP request at a time; relay_req() queues them by priority. A request
 * flagged RF_PREEMPT (the picture polls of WEB and TOUGHBOOK) is cancelled as soon as anything else waits. */
#pragma once
#include "net.h"

#define RELAY_DEFAULT_PORT 8765
#define NETM_GRACE 8.0f

enum {
    NS_OFF,          /* Wi-Fi off */
    NS_STARTING,     /* loading the PSP net modules (background thread) */
    NS_INIT_FAILED,  /* net modules could not be loaded */
    NS_SWITCH_OFF,   /* the WLAN switch on the PSP is off (watched: joins as soon as it is on) */
    NS_NO_PROFILE,   /* no connection saved on the PSP, or several and none chosen */
    NS_CONNECTING,   /* associating with the access point + DHCP */
    NS_WIFI_FAILED,  /* association failed / link lost */
    NS_SEARCHING,    /* Wi-Fi up, asking the known addresses for /ping */
    NS_NO_RELAY,     /* joined, but the Toughbook did not answer */
    NS_NEED_KEY,     /* a relay answered but the pairing key is missing or wrong */
    NS_PAIRED        /* /ping OK with our key */
};

void netm_frame(float dt, int want);     /* once per frame; want = the current page is a network screen */
int netm_state(void);
int netm_ready(void);                    /* NS_PAIRED */
int netm_wifi_on(void);                  /* associated or associating */
void netm_connect(void);                 /* the user asked to connect (also re-enables auto mode) */
void netm_wifi_off(void);                /* the user turned Wi-Fi off (auto mode off until connect) */
void netm_shutdown(void);                /* app exit: drop Wi-Fi, settings unchanged */
void netm_rediscover(void);              /* search again at the known addresses */
void netm_check(void);                   /* something stays silent: is the Toughbook still there? */
void netm_try_address(const char *ip, int port);   /* manual address */
void netm_try_key(const char *key);      /* pairing key typed by the user */
const char *netm_label(void);            /* short chip text */
typedef struct { int level, ok; char what[96], todo[180]; } NetDiag;   /* level: 0 calm, 1 working, 2 needs you, 3 wrong */
void netm_diag(NetDiag *d);              /* what is wrong + the exact next step */
int netm_retry_in(void);                 /* seconds until the next automatic try, 0 = none planned */
int netm_wpa2(void);                     /* 1 WPA2 plugin active, 0 not, -1 cannot tell (yet) */
unsigned netm_fail_code(void);           /* raw sceNetApctl error of the failed join, 0 = none */
const char *netm_relay_ip(void);         /* where the relay answered (or the saved address) */
const char *netm_relay_version(void);    /* "relay 1.0" from /ping, "" until paired */
int netm_signal(void);                   /* how strong the Wi-Fi is, 0..100, -1 not known */
const char *netm_ip(void);               /* our address, "" when not associated */
int netm_profiles(void);                 /* saved PSP network profiles (after the modules loaded) */
const char *netm_profile_name(int i);
void netm_choose_profile(int i);         /* store in config + reconnect */
/* Find Wi-Fi: looks which networks are in range. The connection is dropped for the few seconds it takes and
 * comes back by itself. Saved connections are only read (scr_wifi.c, netx.h). */
enum { SCAN_NONE, SCAN_RUNNING, SCAN_DONE, SCAN_FAILED };
void netm_scan(void);
int netm_scan_state(void);
const char *netm_scan_error(void);       /* SCAN_FAILED: why, in plain words */
int netm_profile_for(const char *ssid);  /* the saved connection for this network name, -1 none */
const char *netm_profile_net(int i);     /* the network name of saved connection i */
int netm_current_profile(void);          /* the one that is used, -1 none */
int netm_busy(void);                     /* transitional state (host harness `sync`) */
void netm_identity(LinkId *who);         /* whom this PSP connects as */
void netm_seen(void);                    /* the live link heard the Toughbook just now */
int netm_last_ok_age_ms(void);           /* since the last successful relay reply (-1 never) */

/* ---- request queue ---- */
enum { RP_BG = 0, RP_LIST = 1, RP_USER = 2 };
#define RF_PREEMPT 1   /* long-poll: cancelled whenever another request is waiting */
#define RF_HOLD    2   /* a transfer: keeps Wi-Fi on even after the user left the network screens */
#define RF_RAW     4   /* pairing probe: uses the host/port/key given to relay_req_to */
#define RF_SHORT   8   /* answered at once or not at all: given up after 15 s with "no answer" (others wait 5 minutes) */

typedef struct {
    int ok;              /* 1: the HTTP exchange completed (check status) */
    int status;          /* HTTP status, 0 if none */
    const char *err;     /* transport error text ("" when ok), "cancelled", "Wi-Fi off", ... */
    char *body;          /* the caller's out buffer (NUL terminated) */
    int len, truncated;
    int ticket;
} RelayResult;
typedef void (*RelayCb)(const RelayResult *r, void *user);

/* `out` must stay valid until the callback ran (use static buffers). body is copied.
 * Returns a ticket > 0, or -1 (queue full / bad arguments: the callback is NOT called). */
int relay_req(int prio, int flags, const char *method, const char *path, const char *extra_hdr,
              const void *body, int body_len, char *out, int out_cap, const char *save_path,
              RelayCb cb, void *user);
int relay_req_to(const char *host, int port, const char *key, int prio, const char *method, const char *path,
                 char *out, int out_cap, RelayCb cb, void *user);
void relay_cancel(int ticket);           /* the callback still runs, with err "cancelled" */
int relay_active(int ticket);            /* queued or running */
int relay_progress(int ticket, int *done, int *total);   /* 1 while running */
int relay_header(const char *name, char *out, int n);    /* inside a callback: response header ("x-ae-seq:") */
int relay_busy(void);                    /* any non-preemptible request queued or running */
int relay_inflight(void);                /* any request queued or running */
int relay_hold(void);                    /* an RF_HOLD transfer is queued or running */

/* text replies: line 1 "OK" or "ERR <msg>". Returns 1 for OK and points *rest after the first line.
 * On ERR copies the message (else a transport / status description) into err. */
int relay_text_ok(const RelayResult *r, const char **rest, char *err, int errn);
