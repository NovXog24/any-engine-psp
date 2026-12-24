/* Host build of the net module + the netx.h extension (see src/netx.h).
 *
 * Wi-Fi is simulated from the environment, so every connection state of HOME can be tested:
 *   AE_WIFI      what each join does, comma separated, the last one repeats:
 *                ok | refused | timeout | notfound | noaddress     (default ok)
 *   AE_PROFILES  the PSP's saved connections, comma separated      (default "MYNET"; "-" = none)
 *   AE_JOIN_MS   how long a join takes                             (default 300)
 *   AE_IP        the address the PSP gets                          (default 192.168.1.60)
 *   AE_SWITCH    WLAN switch: on | off | <ms after start when it is switched on>
 *   AE_WPA2      1 loaded | 0 not loaded | -1 cannot tell          (default 1)
 *   AE_CARDPLUG  1 plugin on the card | 0 missing                  (default 1)
 *   AE_SCAN      networks in range, name:signal:channel:security, comma separated ("-" none, "=80410A0B" fails)
 *   AE_SSIDS     network names of the saved connections            (default: their own names)
 *   AE_DROP=1    the Wi-Fi is lost once, in the very frame in which a refused connection is reported
 *   AE_TOUGHBOOK home-network addresses that lead to the mock relay on 127.0.0.1
 *                (default 192.168.1.50). Every other address is refused inside this process: a test
 *                never opens a connection to a real machine. */
#include <stdlib.h>
#include <sys/socket.h>
#include <netinet/in.h>
#include <arpa/inet.h>
#include <errno.h>
#include <string.h>

static const char *env(const char *k, const char *def) { const char *e = getenv(k); return e && *e ? e : def; }
/* item i of a comma separated list; the last one repeats when `rep` */
static int item(const char *list, int i, int rep, char *out, int n) {
    const char *p = list;
    for (;;) {
        const char *e = strchr(p, ',');
        if (i == 0 || (!e && rep)) {
            int L = e ? (int)(e - p) : (int)strlen(p);
            if (L > n - 1) L = n - 1;
            memcpy(out, p, L); out[L] = 0;
            return 1;
        }
        if (!e) return 0;
        p = e + 1; i--;
    }
}

static volatile int drop;              /* 1: a connection was refused, 2: and the Wi-Fi went with it */
static int fenced_connect(int s, const struct sockaddr *sa, socklen_t len) {
    struct sockaddr_in a = *(const struct sockaddr_in *)sa;
    char want[32], ip[32];
    inet_ntop(AF_INET, &a.sin_addr, want, sizeof want);
    for (int i = 0; item(env("AE_TOUGHBOOK", "192.168.1.50"), i, 0, ip, sizeof ip); i++)
        if (!strcmp(ip, want)) { a.sin_addr.s_addr = htonl(INADDR_LOOPBACK); return connect(s, (struct sockaddr *)&a, len); }
    if (!drop && atoi(env("AE_DROP", "0"))) drop = 1;
    errno = ECONNREFUSED;
    return -1;
}
#define connect fenced_connect
#define net_profile_count old_profile_count
#define net_profile_name old_profile_name
#define net_wifi_start old_wifi_start
#define net_wifi_state old_wifi_state
#define net_wifi_stop old_wifi_stop
#define net_ip old_ip
#include "../src/net_host.c"
#undef connect
#undef net_profile_count
#undef net_profile_name
#undef net_wifi_start
#undef net_wifi_state
#undef net_wifi_stop
#undef net_ip
#include "../src/netx.h"
#include "../src/plat.h"

static struct { int on, tries; long long t0; char how[16]; } J;
static char pname[8][32];
static int pn;

int net_signal(void) { return 77; }
int net_switch(void) {
    static long long t0;
    if (!t0) t0 = now_ms();
    const char *e = env("AE_SWITCH", "on");
    if (!strcmp(e, "on")) return 1;
    if (!strcmp(e, "off")) return 0;
    return now_ms() - t0 >= atoi(e);
}
int net_profile_count(void) {
    const char *l = env("AE_PROFILES", "MYNET");
    for (pn = 0; strcmp(l, "-") && pn < 8 && item(l, pn, 0, pname[pn], sizeof pname[0]); pn++) {}
    return pn;
}
const char *net_profile_name(int i) { return i >= 0 && i < pn ? pname[i] : ""; }
int net_profile_security(int i) { return i >= 0 && i < pn ? 3 : -1; }
int net_wifi_start(int i) {
    if (!inited || i < 0 || i >= pn) return -1;
    item(env("AE_WIFI", "ok"), J.tries++, 1, J.how, sizeof J.how);
    J.on = 1; J.t0 = now_ms();
    return net_switch() ? 0 : -1;
}
NetWifiState net_wifi_state(void) {
    if (!inited || !J.on) return NET_OFF;
    if (!net_switch()) return NET_FAILED;
    if (drop == 1 && net_req_state() != REQ_RUNNING) { drop = 2; strcpy(J.how, "timeout"); }
    if (now_ms() - J.t0 < atoi(env("AE_JOIN_MS", "300"))) return NET_CONNECTING;
    return !strcmp(J.how, "ok") ? NET_GOT_IP : NET_FAILED;
}
const char *net_ip(void) { return net_wifi_state() == NET_GOT_IP ? env("AE_IP", "192.168.1.60") : ""; }
void net_wifi_stop(void) { J.on = 0; }
void net_join_watch(void) {}
int net_join_reason(unsigned *code) {
    static const struct { const char *n; unsigned c; int r; } W[] = {
        {"refused", 0x80410A08u, NWF_REFUSED}, {"timeout", 0x80410A0Bu, NWF_TIMEOUT},
        {"notfound", 0x80410A05u, NWF_NOT_FOUND}, {"noaddress", 0, NWF_NO_ADDRESS}};
    *code = 0;
    if (!net_switch()) { *code = 0x80410A06u; return NWF_SWITCH; }
    for (int i = 0; i < 4; i++) if (!strcmp(J.how, W[i].n)) { *code = W[i].c; return W[i].r; }
    return NWF_OTHER;
}
int net_wpa2(void) { return inited ? atoi(env("AE_WPA2", "1")) : -1; }
int net_wpa2_on_card(void) { return atoi(env("AE_CARDPLUG", "1")); }
const char *net_toughbook(int i) { return i == 0 ? "192.168.1.50" : i == 1 ? "192.168.137.1" : NULL; }

int net_req_header(const char *name, char *out, int n) {
    if (n <= 0) return 0;
    out[0] = 0;
    if (net_req_state() != REQ_DONE) return 0;
    const char *v = hx_header(rq_head, name);
    if (!v) return 0;
    int i = 0;
    while (v[i] && v[i] != '\r' && v[i] != '\n' && i < n - 1) { out[i] = v[i]; i++; }
    out[i] = 0;
    return 1;
}

static long long scan_t;
int net_scan_start(void) { if (!inited || J.on) return -1; scan_t = now_ms(); return 0; }
int net_scan_poll(void) {
    const char *l = env("AE_SCAN", "-");
    if (now_ms() - scan_t < 600) return 0;
    return *l == '=' ? (int)strtoul(l + 1, NULL, 16) : 1;
}
int net_scan_list(NetAp *out, int max, int *hidden) {
    static NetAp l[NET_MAX_AP];
    char it[80];
    int n = 0;
    *hidden = 0;
    for (int i = 0; strcmp(env("AE_SCAN", "-"), "-") && item(env("AE_SCAN", "-"), i, 0, it, sizeof it); i++) {
        NetAp a;
        int s = 0, c = 0, k = 0;
        memset(&a, 0, sizeof a);
        if (it[0] == ':') { ++*hidden; continue; }
        if (sscanf(it, "%32[^:]:%d:%d:%d", a.ssid, &s, &c, &k) != 4) continue;
        a.signal = s; a.channel = c; a.sec = k;
        ap_merge(l, &n, &a);
    }
    if (n > max) n = max;
    memcpy(out, l, n * sizeof *l);
    return n;
}
int net_profile_ssid(int i, char *out, int n) {
    out[0] = 0;
    return i >= 0 && i < pn && item(env("AE_SSIDS", env("AE_PROFILES", "MYNET")), i, 0, out, n);
}
