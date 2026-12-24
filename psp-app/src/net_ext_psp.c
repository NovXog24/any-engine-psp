/* PSP build of the net module + the netx.h extension (see netx.h). */
/* The PSP's select() works with sets of 256 sockets (32 bytes); the C library's default is 8 bytes. A firmware
 * that writes the whole set back would overwrite the stack behind it (PPSSPP does). */
#define FD_SETSIZE 256
#include <pspkernel.h>
#include <pspnet_apctl.h>
#include <pspwlan.h>

/* net_psp.c drops the result of sceNetApctlConnect(): keep it for the diagnosis */
static int join_rc, join_far;
static int join_connect(int id) { join_far = 0; return join_rc = sceNetApctlConnect(id); }
#define sceNetApctlConnect join_connect
#include "net_psp.c"
#undef sceNetApctlConnect
#include "netx.h"
#include "plat.h"
#include "wpa2look.h"

int net_req_header(const char *name, char *out, int n) {
    if (n <= 0) return 0;
    out[0] = 0;
    if (net_req_state() != REQ_DONE) return 0;
    const char *v = hx_header(rq_head, name);   /* rq_head still holds the last response head */
    if (!v) return 0;
    int i = 0;
    while (v[i] && v[i] != '\r' && v[i] != '\n' && i < n - 1) { out[i] = v[i]; i++; }
    out[i] = 0;
    return 1;
}

int net_signal(void) {
    union SceNetApctlInfo i;
    memset(&i, 0, sizeof i);
    return sceNetApctlGetInfo(PSP_NET_APCTL_INFO_STRENGTH, &i) < 0 ? -1 : i.strength;
}

int net_switch(void) {
    int s = sceWlanGetSwitchState();
    return s < 0 ? -1 : s != 0;
}

int net_profile_security(int i) {
    netData d;
    if (i < 0 || i >= prof_n) return -1;
    memset(&d, 0, sizeof d);
    if (sceUtilityGetNetParam(prof_id[i], PSP_NETPARAM_SECURE, &d) < 0) return -1;
    return d.asUint < 16 ? (int)d.asUint : -1;
}

/* user memory: 24 MB, or 52 MB when the large-memory mode is on */
#define USER_LO 0x08800000u
#define USER_HI 0x0C000000u
int net_wpa2(void) {
    if (!inited) return -1;
    /* 1. ask the module manager where the library is */
    static SceUID id[96];
    int n = 0;
    if (sceKernelGetModuleIdList(id, sizeof id, &n) >= 0) {
        if (n > 96) n = 96;
        for (int i = 0; i < n; i++) {
            SceKernelModuleInfo mi;
            memset(&mi, 0, sizeof mi);
            mi.size = sizeof mi;
            if (sceKernelQueryModuleInfo(id[i], &mi) < 0 || strcmp(mi.name, "sceNetApctl_Library")) continue;
            if (mi.text_addr < USER_LO || mi.text_addr + mi.text_size > USER_HI || mi.text_size < W2_END) break;
            return w2_module((const uint8_t *)mi.text_addr, mi.text_size);
        }
    }
    /* 2. or start from one of its functions */
    const uint32_t *stub = (const uint32_t *)sceNetApctlGetState;
    uint32_t fn = w2_stub_target(stub[0], (uint32_t)stub);
    if (fn < USER_LO || fn >= USER_HI) return -1;
    return w2_scan((const uint8_t *)fn, (const uint8_t *)USER_LO, (const uint8_t *)(USER_LO + 24 * 1024 * 1024));
}

int net_wpa2_on_card(void) {
    char p[64], b[1025];
    snprintf(p, sizeof p, "%sseplugins/wpa2psp.prx", plat_root());
    if (plat_file_size(p) <= 0) return 0;
    snprintf(p, sizeof p, "%sseplugins/GAME.TXT", plat_root());
    int f = sceIoOpen(p, PSP_O_RDONLY, 0), n;
    if (f < 0) return 0;
    n = sceIoRead(f, b, sizeof b - 1);
    sceIoClose(f);
    b[n > 0 ? n : 0] = 0;
    return w2_enabled(b);
}

void net_join_watch(void) {
    int s = 0;
    if (inited && wifi.active && sceNetApctlGetState(&s) >= 0 && s > join_far && s <= PSP_NET_APCTL_STATE_GOT_IP) join_far = s;
}

/* Only the switch code is taken at face value. The others are sorted by what the join had reached; the
 * advice on screen comes from net_wpa2(), and the raw number is shown in SETUP. */
int net_join_reason(unsigned *code) {
    unsigned c = wifi.evt_error && wifi.evt_error != -1 ? (unsigned)wifi.evt_error : join_rc < 0 ? (unsigned)join_rc : 0;
    if (code) *code = c;
    if (c == 0x80410A06u || net_switch() == 0) return NWF_SWITCH;     /* WLAN switch off */
    if (join_far == PSP_NET_APCTL_STATE_GETTING_IP) return NWF_NO_ADDRESS;
    if (c == 0x80410A05u) return NWF_NOT_FOUND;                       /* not in BSS */
    if (c == 0x80410A08u) return NWF_REFUSED;                         /* disassociated by the router */
    if (c == 0x80410A0Bu || c == 0) return NWF_TIMEOUT;
    return NWF_OTHER;
}

/* where the server may be when SETUP has no address: HOME_SERVER (see the Makefile), then the address that Windows
 * always gives a computer on its own hotspot */
const char *net_toughbook(int i) {
    static const char *const A[] = {
#ifdef HOME_SERVER
        HOME_SERVER,
#endif
        "192.168.137.1"};
    return i >= 0 && i < (int)(sizeof A / sizeof *A) ? A[i] : NULL;
}

/* ------------------------------------------------------------------ which networks are in range */
int sceNetApctlScanUser(void);
int sceNetApctlGetBSSDescIDListUser(int *size, void *list);
int sceNetApctlGetBSSDescEntryUser(int id, int code, void *info);
#define SCAN_PASSES 2                  /* one look misses networks now and then */

static NetAp ap[NET_MAX_AP];
static struct { int phase, pass, n, hidden, handler; SceUInt t0; } sc = {0, 0, 0, 0, -1};
static volatile int sc_done, sc_err;

static void scan_cb(int o, int n, int event, int error, void *arg) {
    (void)o; (void)n; (void)arg;
    if (event == PSP_NET_APCTL_EVENT_SCAN_COMPLETE) sc_done = 1;
    else if (event == PSP_NET_APCTL_EVENT_ERROR) sc_err = error ? error : -1;
}

static int scan_end(int r) {
    if (sc.handler >= 0) sceNetApctlDelHandler(sc.handler);
    sc.handler = -1;
    sc.phase = 0;
    return r;
}

int net_scan_start(void) {
    if (!inited || wifi.active) return -1;
    if (sc.phase) return 0;
    memset(ap, 0, sizeof ap);
    sc.pass = sc.n = sc.hidden = 0;
    sc.handler = sceNetApctlAddHandler(scan_cb, NULL);
    if (sc.handler < 0) return scan_end(sc.handler);
    sc.phase = 1;
    sc.t0 = sceKernelGetSystemTimeLow();
    return 0;
}

static void scan_collect(void) {
    static struct { uint32_t next; int id; } l[NET_MAX_AP];
    int size = 0, hid = 0;
    if (sceNetApctlGetBSSDescIDListUser(&size, NULL) < 0 || size <= 0) return;
    if (size > (int)sizeof l) size = sizeof l;
    if (sceNetApctlGetBSSDescIDListUser(&size, l) < 0) return;
    for (int i = 0; i < size / (int)sizeof l[0] && i < NET_MAX_AP; i++) {
        uint32_t b[32];                /* larger than any answer */
        uint8_t *c = (uint8_t *)b;
        NetAp a;
        memset(&a, 0, sizeof a);
        memset(b, 0, sizeof b);
        if (sceNetApctlGetBSSDescEntryUser(l[i].id, 1, b) < 0) continue;
        memcpy(a.ssid, c, 32);
        if (!a.ssid[0]) { hid++; continue; }
        if (sceNetApctlGetBSSDescEntryUser(l[i].id, 3, b) >= 0) a.channel = c[0];
        if (sceNetApctlGetBSSDescEntryUser(l[i].id, 4, b) >= 0) a.signal = c[0] > 100 ? 100 : c[0];
        a.sec = NSEC_OTHER;
        if (sceNetApctlGetBSSDescEntryUser(l[i].id, 5, b) >= 0 && b[0] <= NSEC_AES) a.sec = b[0];
        ap_merge(ap, &sc.n, &a);
    }
    if (hid > sc.hidden) sc.hidden = hid;
}

int net_scan_poll(void) {
    int st = 0;
    if (!sc.phase) return 1;
    SceUInt dt = sceKernelGetSystemTimeLow() - sc.t0;
    if (sceNetApctlGetState(&st) < 0) return scan_end(-1);
    if (sc.phase == 1) {               /* a look can only start while the Wi-Fi is idle */
        int r = (int)0x80410A04;
        if (st == PSP_NET_APCTL_STATE_DISCONNECTED && (!sc.pass || dt > 300000u)) {
            sc_done = sc_err = 0;
            r = sceNetApctlScanUser();
            if (r >= 0 || r == (int)0x80410A80) { sc.phase = 2; sc.t0 = sceKernelGetSystemTimeLow(); return 0; }
        }
        if (r == (int)0x80410A04 && dt < 6000000u) return 0;     /* the last connection is still closing */
        return scan_end(sc.pass ? 1 : r);
    }
    if (sc_done && st == PSP_NET_APCTL_STATE_DISCONNECTED) {
        scan_collect();
        if (++sc.pass >= SCAN_PASSES) return scan_end(1);
        sc.phase = 1;
        sc.t0 = sceKernelGetSystemTimeLow();
        return 0;
    }
    if (sc_err || dt > 12000000u) return scan_end(sc.pass ? 1 : sc_err ? sc_err : (int)0x80410A0B);
    return 0;
}

int net_scan_list(NetAp *out, int max, int *hidden) {
    int n = sc.n < max ? sc.n : max;
    memcpy(out, ap, n * sizeof *out);
    *hidden = sc.hidden;
    return n;
}

int net_profile_ssid(int i, char *out, int n) {
    netData d;
    if (n <= 0) return 0;
    out[0] = 0;
    if (i < 0 || i >= prof_n) return 0;
    memset(&d, 0, sizeof d);
    if (sceUtilityGetNetParam(prof_id[i], PSP_NETPARAM_SSID, &d) < 0) return 0;
    d.asString[sizeof d.asString - 1] = 0;
    snprintf(out, n, "%s", d.asString);
    return 1;
}
