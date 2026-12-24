/* Additions to the aenet module (net.h). They are compiled into the SAME translation unit as the
 * unmodified module (net_ext_psp.c #includes net_psp.c, host/net_ext_host.c #includes net_host.c), so
 * net.h / net_core.inc / net_psp.c / net_host.c stay byte-identical to the verified copies. */
#pragma once
#include <stdint.h>
#include <string.h>
#include "net.h"

/* Value of a response header of the LAST FINISHED request (state REQ_DONE), e.g. "x-ae-seq:".
 * `name` is lower case and includes the colon. Copies at most n-1 chars up to the line end.
 * Returns 1 if the header was present. Only valid until the next net_request(). */
int net_req_header(const char *name, char *out, int n);

/* ---- v5: what exactly is wrong with the Wi-Fi ---- */
int net_signal(void);                   /* the joined network's strength, 0..100, -1 not known */
int net_switch(void);                 /* the WLAN switch: 1 on, 0 off, -1 unknown */
int net_wpa2(void);                   /* after net_init(): 1 WPA2 is loaded, 0 it is not, -1 cannot tell (wpa2look.h) */
int net_wpa2_on_card(void);           /* plugin file on the card and switched on for games: 1 / 0 (reads the card) */
int net_profile_security(int i);      /* saved connection i: 0 open, 1 WEP, 2-3 WPA, -1 unknown */
void net_join_watch(void);            /* once per frame while joining: remembers how far the join got */

enum { NWF_OTHER, NWF_SWITCH, NWF_NOT_FOUND, NWF_REFUSED, NWF_TIMEOUT, NWF_NO_ADDRESS };
int net_join_reason(unsigned *code);  /* after NET_FAILED; *code = the raw sceNetApctl error, 0 when none came */

const char *net_toughbook(int i);     /* the Toughbook's known addresses: home Wi-Fi, its own Wi-Fi, then NULL */

/* ---- v5.1: which networks are in range. READ ONLY: nothing in this app creates, changes or deletes a saved
 * connection. On firmware 6.61 a program has no safe way to do that (the calls the SDK knows are gone), so
 * scr_wifi.c walks the owner through the PSP's own Settings instead. ---- */
enum { NSEC_OPEN, NSEC_WEP, NSEC_WPA, NSEC_OTHER, NSEC_AES };   /* OTHER: the Wi-Fi library does not know it; WPA2 without the plugin */
typedef struct { char ssid[33]; uint8_t signal, channel, sec; } NetAp;
#define NET_MAX_AP 24
int net_scan_start(void);             /* the Wi-Fi must be stopped. 0 started, <0 error */
int net_scan_poll(void);              /* once per frame: 0 still looking, 1 done, <0 failed (raw code) */
int net_scan_list(NetAp *out, int max, int *hidden);   /* strongest first; *hidden = networks without a name */
int net_profile_ssid(int i, char *out, int n);         /* the network name of saved connection i */

/* two looks are merged: one line per name, with its strongest signal */
static inline void ap_merge(NetAp *l, int *n, const NetAp *a) {
    int i = 0;
    while (i < *n && strcmp(l[i].ssid, a->ssid)) i++;
    if (i == *n) { if (*n >= NET_MAX_AP) return; ++*n; }
    else if (l[i].signal >= a->signal) return;
    for (; i > 0 && l[i - 1].signal < a->signal; i--) l[i] = l[i - 1];
    l[i] = *a;
}
