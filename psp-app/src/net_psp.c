/* PSP implementation of net.h: infrastructure Wi-Fi via sceNetApctl + HTTP over sceNetInet.
 * User mode only. Link with the LIBS listed in NOTES.md. */
#include <pspkernel.h>
#include <psputility.h>
#include <psputility_netmodules.h>
#include <psputility_netparam.h>
#include <pspnet.h>
#include <pspnet_inet.h>
#include <pspnet_apctl.h>
#include <pspnet_resolver.h>
#include <psprtc.h>
#include <netinet/in.h>
#include <sys/socket.h>
#include <sys/select.h>
#include <string.h>
#include <stdio.h>
#include "net.h"

#define NET_THREAD_PRIO   0x28      /* a bit below the main thread (0x20): UI wins when both are runnable */
#define NET_THREAD_STACK  0x8000
#define NET_MAX_PROFILES  16
#define NET_PROFILE_SCAN  32        /* netconf slots probed (ids start at 1) */
#define WIFI_TIMEOUT_US   30000000u /* give up connecting after 30 s */
#define WIFI_GRACE_US     3000000u  /* apctl may still report DISCONNECTED right after Connect */

static int px_fopen(const char *path);
static int px_fwrite(int f, const void *p, int n);
static void px_fclose(int f);
static int px_rename(const char *from, const char *to);
static void px_remove(const char *path);
#include "net_core.inc"

/* newlib's glue code also imports these two functions, but the linker only discovers that after
 * it has laid out our sceNetInet/sceUtility stubs; the late extra stub makes psp-fixup-imports
 * warn "stubs out of order". Referencing them here keeps each library's stubs together. */
#include <psputility_sysparam.h>
static void *const net_keep_stubs[] __attribute__((used)) = {
    (void *)sceNetInetGetErrno, (void *)sceUtilityGetSystemParamInt
};

/* ------------------------------------------------------------------ init */

static int inited, st_common, st_inet, st_net, st_inetlib, st_resolver, st_apctl;
static SceUID worker = -1, wake = -1;
static volatile int quit;
static int apctl_handler = -1;

static int worker_main(SceSize args, void *argp) {
    (void)args; (void)argp;
    for (;;) {
        sceKernelWaitSema(wake, 1, NULL);
        if (quit) break;
        rq_run();
    }
    return 0;
}

/* ------------------------------------------------------------------ wifi */

static struct {
    int active;              /* net_wifi_start() called and not stopped */
    int failed, got;
    volatile int evt_error;  /* set by the apctl handler thread */
    int seen_busy;
    SceUInt t0;
    char ip[16];
} wifi;
static int  prof_id[NET_MAX_PROFILES];
static char prof_name[NET_MAX_PROFILES][64];
static int  prof_n;

static void apctl_cb(int oldState, int newState, int event, int error, void *arg) {
    (void)oldState; (void)newState; (void)arg;
    if (event == PSP_NET_APCTL_EVENT_ERROR) wifi.evt_error = error ? error : -1;
}

int net_profile_count(void) {
    prof_n = 0;
    for (int id = 1; id < NET_PROFILE_SCAN && prof_n < NET_MAX_PROFILES; id++) {
        netData d;
        if (sceUtilityCheckNetParam(id) != 0) continue;
        memset(&d, 0, sizeof d);
        if (sceUtilityGetNetParam(id, PSP_NETPARAM_NAME, &d) < 0) continue;
        d.asString[sizeof d.asString - 1] = 0;
        snprintf(prof_name[prof_n], sizeof prof_name[0], "%s", d.asString);
        prof_id[prof_n++] = id;
    }
    return prof_n;
}

const char *net_profile_name(int i) { return i >= 0 && i < prof_n ? prof_name[i] : ""; }

int net_wifi_start(int profile_index) {
    if (!inited) return -1;
    if (prof_n == 0) net_profile_count();
    if (profile_index < 0 || profile_index >= prof_n) return -1;
    NetWifiState s = net_wifi_state();
    if (s == NET_CONNECTING || s == NET_GOT_IP) return -1;
    memset(&wifi, 0, sizeof wifi);
    wifi.active = 1;
    wifi.t0 = sceKernelGetSystemTimeLow();
    if (sceNetApctlConnect(prof_id[profile_index]) < 0) { wifi.failed = 1; return -1; }
    return 0;
}

static void wifi_fail(void) {
    if (!wifi.failed) { wifi.failed = 1; wifi.got = 0; wifi.ip[0] = 0; sceNetApctlDisconnect(); }
}

NetWifiState net_wifi_state(void) {
    if (!inited || !wifi.active) return NET_OFF;
    if (wifi.failed) return NET_FAILED;
    int st = 0;
    if (sceNetApctlGetState(&st) < 0 || wifi.evt_error) { wifi_fail(); return NET_FAILED; }
    if (st == PSP_NET_APCTL_STATE_GOT_IP) {
        if (!wifi.got) {
            SceNetApctlInfo info;
            memset(&info, 0, sizeof info);
            if (sceNetApctlGetInfo(PSP_NET_APCTL_INFO_IP, &info) == 0) {
                info.ip[sizeof info.ip - 1] = 0;
                strcpy(wifi.ip, info.ip);
            }
            wifi.got = 1;
        }
        return NET_GOT_IP;
    }
    if (wifi.got) { wifi_fail(); return NET_FAILED; }            /* link dropped */
    SceUInt dt = sceKernelGetSystemTimeLow() - wifi.t0;          /* wraps correctly (unsigned) */
    if (st != PSP_NET_APCTL_STATE_DISCONNECTED) wifi.seen_busy = 1;
    else if (wifi.seen_busy || dt > WIFI_GRACE_US) { wifi_fail(); return NET_FAILED; }
    if (dt > WIFI_TIMEOUT_US) { wifi_fail(); return NET_FAILED; }
    return NET_CONNECTING;
}

const char *net_ip(void) { return wifi.got && !wifi.failed ? wifi.ip : ""; }

void net_wifi_stop(void) {
    if (!inited) return;
    if (wifi.active) sceNetApctlDisconnect();
    memset(&wifi, 0, sizeof wifi);
}

/* ------------------------------------------------------------------ init / shutdown */

static void net_teardown(void) {
    if (worker >= 0) {
        SceUInt to = 3000000;
        quit = 1; NX_SET(rq.cancel, 1);
        sceKernelSignalSema(wake, 1);
        if (sceKernelWaitThreadEnd(worker, &to) < 0) sceKernelTerminateThread(worker);
        sceKernelDeleteThread(worker);
        worker = -1;
    }
    if (wake >= 0) { sceKernelDeleteSema(wake); wake = -1; }
    if (st_apctl) {
        if (apctl_handler >= 0) { sceNetApctlDelHandler(apctl_handler); apctl_handler = -1; }
        sceNetApctlDisconnect();
        sceNetApctlTerm(); st_apctl = 0;
    }
    if (st_resolver) { sceNetResolverTerm(); st_resolver = 0; }
    if (st_inetlib) { sceNetInetTerm(); st_inetlib = 0; }
    if (st_net) { sceNetTerm(); st_net = 0; }
    if (st_inet) { sceUtilityUnloadNetModule(PSP_NET_MODULE_INET); st_inet = 0; }
    if (st_common) { sceUtilityUnloadNetModule(PSP_NET_MODULE_COMMON); st_common = 0; }
    memset(&wifi, 0, sizeof wifi);
    if (NX_GET(rq.state) == REQ_RUNNING) { NX_SET(rq.err, "shutdown"); NX_SET(rq.state, REQ_ERROR); }
    quit = 0; inited = 0;
}

int net_init(void) {
    int r;
    if (inited) return 0;
    if ((r = sceUtilityLoadNetModule(PSP_NET_MODULE_COMMON)) < 0) goto fail;
    st_common = 1;
    if ((r = sceUtilityLoadNetModule(PSP_NET_MODULE_INET)) < 0) goto fail;
    st_inet = 1;
    /* 128 KB pool, callout/netintr threads prio 0x20 with 4 KB stacks (same as the SDK samples) */
    if ((r = sceNetInit(0x20000, 0x20, 0x1000, 0x20, 0x1000)) < 0) goto fail;
    st_net = 1;
    if ((r = sceNetInetInit()) < 0) goto fail;
    st_inetlib = 1;
    if ((r = sceNetResolverInit()) < 0) goto fail;
    st_resolver = 1;
    if ((r = sceNetApctlInit(0x2000, 0x30)) < 0) goto fail;       /* 8 KB stack, prio 48 */
    st_apctl = 1;
    apctl_handler = sceNetApctlAddHandler(apctl_cb, NULL);       /* optional: only gives faster error reports */

    quit = 0;
    if ((r = wake = sceKernelCreateSema("net_wake", 0, 0, 1, NULL)) < 0) goto fail;
    if ((r = worker = sceKernelCreateThread("net_worker", worker_main, NET_THREAD_PRIO, NET_THREAD_STACK,
                                            PSP_THREAD_ATTR_USER, NULL)) < 0) goto fail;
    if ((r = sceKernelStartThread(worker, 0, NULL)) < 0) { sceKernelDeleteThread(worker); worker = -1; goto fail; }
    inited = 1;
    return 0;
fail:
    net_teardown();
    return r < 0 ? r : -1;
}

void net_shutdown(void) { if (inited) net_teardown(); }

int net_request(const char *method, const char *host, int port, const char *path,
                const char *extra_headers, const void *body, int body_len,
                char *out, int out_cap, const char *save_path) {
    if (!inited) return -1;
    int id = rq_prepare(method, host, port, path, extra_headers, body, body_len, out, out_cap, save_path);
    if (id > 0) sceKernelSignalSema(wake, 1);
    return id;
}

/* ------------------------------------------------------------------ sockets for link.c (any thread) */

int sk_wait(int s, int wr, int ms, volatile int *cancel) {
    SceUInt t0 = sceKernelGetSystemTimeLow();
    for (;;) {
        fd_set fds;
        SceNetInetTimeval tv;
        int left = ms - (int)((sceKernelGetSystemTimeLow() - t0) / 1000);
        if (cancel && NX_GET(*cancel)) return LK_CANCEL;
        if (left < 0) left = 0;
        FD_ZERO(&fds); FD_SET(s, &fds);
        tv.tv_sec = 0; tv.tv_usec = (left > 100 ? 100 : left) * 1000;
        int r = sceNetInetSelect(s + 1, wr ? NULL : &fds, wr ? &fds : NULL, NULL, &tv);
        if (r > 0) return 1;
        if (r < 0) return LK_ERR;
        if (left == 0) return LK_TIMEOUT;
    }
}

static int parse_ipv4(const char *s, struct in_addr *a) {
    unsigned b[4]; char tail;
    if (sscanf(s, "%3u.%3u.%3u.%3u%c", &b[0], &b[1], &b[2], &b[3], &tail) != 4) return 0;
    if (b[0] > 255 || b[1] > 255 || b[2] > 255 || b[3] > 255) return 0;
    unsigned char *p = (unsigned char *)&a->s_addr;        /* network byte order */
    p[0] = b[0]; p[1] = b[1]; p[2] = b[2]; p[3] = b[3];
    return 1;
}

/* addresses only: the Toughbook is known by its numbers, so there is no name to look up */
int sk_connect(const char *host, int port, volatile int *cancel, const char **err) {
    struct sockaddr_in sa;
    int st = 0;
    if (sceNetApctlGetState(&st) < 0 || st != PSP_NET_APCTL_STATE_GOT_IP) { *err = "no wifi"; return -1; }
    memset(&sa, 0, sizeof sa);
    sa.sin_len = sizeof sa;
    sa.sin_family = AF_INET;
    sa.sin_port = htons((unsigned short)port);
    if (!parse_ipv4(host, &sa.sin_addr)) { *err = "bad address"; return -1; }
    int s = sceNetInetSocket(AF_INET, SOCK_STREAM, 0);
    if (s < 0) { *err = "socket failed"; return -1; }
    int on = 1;
    sceNetInetSetsockopt(s, SOL_SOCKET, SO_NONBLOCK, &on, sizeof on);
    sceNetInetSetsockopt(s, IPPROTO_TCP, 1 /* TCP_NODELAY: buttons go out at once */, &on, sizeof on);
    if (sceNetInetConnect(s, (struct sockaddr *)&sa, sizeof sa) < 0) {
        /* non-blocking connect in progress (or an immediate failure, which SO_ERROR reports below) */
        int r = sk_wait(s, 1, SK_CONNECT_MS, cancel);
        int soerr = 0; socklen_t sl = sizeof soerr;
        if (r == 1 && (sceNetInetGetsockopt(s, SOL_SOCKET, SO_ERROR, &soerr, &sl) < 0 || soerr != 0)) r = LK_ERR;
        if (r != 1) {
            sceNetInetClose(s);
            *err = r == LK_CANCEL ? "cancelled" : r == LK_TIMEOUT ? "connect timeout" : "connect failed";
            return -1;
        }
    }
    return s;
}

static int sk_result(int r) {
    if (r >= 0) return r;
    int e = sceNetInetGetErrno();
    return e == 11 /* EAGAIN */ || e == 4 /* EINTR */ ? LK_AGAIN : LK_ERR;
}
int sk_send(int s, const void *p, int n) { return sk_result((int)sceNetInetSend(s, p, n, 0)); }
int sk_recv(int s, void *p, int n) { return sk_result((int)sceNetInetRecv(s, p, n, 0)); }
void sk_close(int s) { sceNetInetClose(s); }

void sk_noise(unsigned char *o, int n) {               /* mixed with the secret key in link.c */
    struct { SceInt64 us; u64 tick; unsigned more[4]; } x;
    memset(&x, 0, sizeof x);
    x.us = sceKernelGetSystemTimeWide();
    sceRtcGetCurrentTick(&x.tick);
    x.more[0] = sceKernelTotalFreeMemSize();
    x.more[1] = (unsigned)sceKernelGetThreadId();
    x.more[2] = sceKernelLibcClock();
    for (int i = 0; i < n; i++) o[i] = i < (int)sizeof x ? ((unsigned char *)&x)[i] : 0;
}

/* ------------------------------------------------------------------ file hooks */

static int px_fopen(const char *path) {
    return sceIoOpen(path, PSP_O_WRONLY | PSP_O_CREAT | PSP_O_TRUNC, 0777);
}
static int px_fwrite(int f, const void *p, int n) { return sceIoWrite(f, p, n) == n ? 0 : -1; }
static void px_fclose(int f) { sceIoClose(f); }
static void px_remove(const char *path) { sceIoRemove(path); }
static int px_rename(const char *from, const char *to) {
    SceIoStat st;
    sceIoRemove(to);                                   /* sceIoRename does not overwrite */
    if (sceIoRename(from, to) >= 0 && sceIoGetstat(to, &st) >= 0) return 0;
    /* some firmwares want the new name without device/directory (same folder as the source) */
    const char *base = strrchr(to, '/');
    if (base && sceIoRename(from, base + 1) >= 0 && sceIoGetstat(to, &st) >= 0) return 0;
    return -1;
}
