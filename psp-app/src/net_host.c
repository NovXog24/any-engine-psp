/* Desktop implementation of net.h (POSIX sockets + pthread). Same HTTP code as the PSP build
 * (net_core.inc); Wi-Fi is simulated: profile 0 "connects" after 0.3 s, profile 1 fails. */
#define _GNU_SOURCE
#define NET_ATOMIC_BUILTINS
#include <pthread.h>
#include <poll.h>
#include <fcntl.h>
#include <unistd.h>
#include <errno.h>
#include <time.h>
#include <signal.h>
#include <netdb.h>
#include <sys/socket.h>
#include <netinet/in.h>
#include <string.h>
#include <stdio.h>
#include "net.h"

static int px_fopen(const char *path);
static int px_fwrite(int f, const void *p, int n);
static void px_fclose(int f);
static int px_rename(const char *from, const char *to);
static void px_remove(const char *path);
#include "net_core.inc"

static long long now_ms(void) {
    struct timespec t;
    clock_gettime(CLOCK_MONOTONIC, &t);
    return t.tv_sec * 1000LL + t.tv_nsec / 1000000;
}

/* ---- worker ---- */
static int inited;
static pthread_t worker;
static pthread_mutex_t mu = PTHREAD_MUTEX_INITIALIZER;
static pthread_cond_t cv = PTHREAD_COND_INITIALIZER;
static int pending, quit;

static void *worker_main(void *arg) {
    (void)arg;
    for (;;) {
        pthread_mutex_lock(&mu);
        while (!pending && !quit) pthread_cond_wait(&cv, &mu);
        pending = 0;
        int q = quit;
        pthread_mutex_unlock(&mu);
        if (q) break;
        rq_run();
    }
    return NULL;
}

int net_init(void) {
    if (inited) return 0;
    signal(SIGPIPE, SIG_IGN);
    quit = pending = 0;
    if (pthread_create(&worker, NULL, worker_main, NULL) != 0) return -1;
    inited = 1;
    return 0;
}

void net_shutdown(void) {
    if (!inited) return;
    net_wifi_stop();
    pthread_mutex_lock(&mu);
    quit = 1; NX_SET(rq.cancel, 1);
    pthread_cond_signal(&cv);
    pthread_mutex_unlock(&mu);
    pthread_join(worker, NULL);
    if (NX_GET(rq.state) == REQ_RUNNING) { NX_SET(rq.err, "shutdown"); NX_SET(rq.state, REQ_ERROR); }
    inited = 0;
}

int net_request(const char *method, const char *host, int port, const char *path,
                const char *extra_headers, const void *body, int body_len,
                char *out, int out_cap, const char *save_path) {
    if (!inited) return -1;
    int id = rq_prepare(method, host, port, path, extra_headers, body, body_len, out, out_cap, save_path);
    if (id > 0) {
        pthread_mutex_lock(&mu);
        pending = 1;
        pthread_cond_signal(&cv);
        pthread_mutex_unlock(&mu);
    }
    return id;
}

/* ---- simulated wifi ---- */
static struct { int active, profile; long long t0; } wifi;
int net_profile_count(void) { return 2; }
const char *net_profile_name(int i) { return i == 0 ? "Host LAN" : i == 1 ? "Host (always fails)" : ""; }
int net_wifi_start(int i) {
    if (!inited || i < 0 || i >= 2) return -1;
    NetWifiState s = net_wifi_state();
    if (s == NET_CONNECTING || s == NET_GOT_IP) return -1;
    wifi.active = 1; wifi.profile = i; wifi.t0 = now_ms();
    return 0;
}
NetWifiState net_wifi_state(void) {
    if (!inited || !wifi.active) return NET_OFF;
    if (now_ms() - wifi.t0 < 300) return NET_CONNECTING;
    return wifi.profile == 0 ? NET_GOT_IP : NET_FAILED;
}
const char *net_ip(void) { return net_wifi_state() == NET_GOT_IP ? "127.0.0.1" : ""; }
void net_wifi_stop(void) { wifi.active = 0; }

/* ---- sockets for link.c ---- */
int sk_wait(int s, int wr, int ms, volatile int *cancel) {
    long long t0 = now_ms();
    for (;;) {
        struct pollfd p = { .fd = s, .events = wr ? POLLOUT : POLLIN };
        int left = ms - (int)(now_ms() - t0);
        if (cancel && NX_GET(*cancel)) return LK_CANCEL;
        if (left < 0) left = 0;
        int r = poll(&p, 1, left > 100 ? 100 : left);
        if (r > 0) return 1;
        if (r < 0 && errno != EINTR) return LK_ERR;
        if (left == 0) return LK_TIMEOUT;
    }
}

int sk_connect(const char *host, int port, volatile int *cancel, const char **err) {
    struct addrinfo hints, *ai = NULL;
    char ports[8];
    memset(&hints, 0, sizeof hints);
    hints.ai_family = AF_INET; hints.ai_socktype = SOCK_STREAM;
    snprintf(ports, sizeof ports, "%d", port);
    if (getaddrinfo(host, ports, &hints, &ai) != 0 || !ai) { *err = "bad address"; return -1; }
    int s = socket(AF_INET, SOCK_STREAM, 0), on = 1;
    if (s < 0) { freeaddrinfo(ai); *err = "socket failed"; return -1; }
    fcntl(s, F_SETFL, fcntl(s, F_GETFL, 0) | O_NONBLOCK);
    setsockopt(s, IPPROTO_TCP, 1, &on, sizeof on);
    int r = connect(s, ai->ai_addr, ai->ai_addrlen);
    freeaddrinfo(ai);
    if (r < 0) {
        r = errno == EINPROGRESS ? sk_wait(s, 1, SK_CONNECT_MS, cancel) : LK_ERR;
        int soerr = 0; socklen_t sl = sizeof soerr;
        if (r == 1 && (getsockopt(s, SOL_SOCKET, SO_ERROR, &soerr, &sl) < 0 || soerr != 0)) r = LK_ERR;
        if (r != 1) {
            close(s);
            *err = r == LK_CANCEL ? "cancelled" : r == LK_TIMEOUT ? "connect timeout" : "connect failed";
            return -1;
        }
    }
    return s;
}

static int sk_result(int r) { return r >= 0 ? r : errno == EAGAIN || errno == EINTR ? LK_AGAIN : LK_ERR; }
int sk_send(int s, const void *p, int n) { return sk_result((int)send(s, p, n, 0)); }
int sk_recv(int s, void *p, int n) { return sk_result((int)recv(s, p, n, 0)); }
void sk_close(int s) { close(s); }
void sk_noise(unsigned char *o, int n) {
    FILE *f = fopen("/dev/urandom", "rb");
    if (!f || fread(o, 1, n, f) != (size_t)n) abort();
    fclose(f);
}

/* ---- file hooks ---- */
static int px_fopen(const char *path) { return open(path, O_WRONLY | O_CREAT | O_TRUNC, 0644); }
static int px_fwrite(int f, const void *p, int n) { return write(f, p, n) == n ? 0 : -1; }
static void px_fclose(int f) { close(f); }
static int px_rename(const char *from, const char *to) { return rename(from, to); }
static void px_remove(const char *path) { unlink(path); }
