/* Platform independent half of the net module: request bookkeeping + HTTP/1.0 exchange.
 * #included by net_psp.c and net_host.c AFTER they define these static hooks:
 *
 *   int  px_fopen(const char *path);              handle >=0 or <0 (create/truncate for writing)
 *   int  px_fwrite(int f, const void *p, int n);  0 ok
 *   void px_fclose(int f);
 *   int  px_rename(const char *from, const char *to);   0 ok, must replace an existing `to`
 *   void px_remove(const char *path);
 *
 * The connection itself is link.c: protected (TLS), or plain when no identity is set. */
#include <stdlib.h>
#include <string.h>
#include <stdio.h>
#include "net.h"
#include "link.h"

#ifndef NET_RECV_TIMEOUT_MS
#define NET_RECV_TIMEOUT_MS 20000
#endif
#define NET_HDR_MAX 4096          /* request head and response head limits */
#define NET_IO_BUF 8192

/* Fields shared between the UI thread and the worker are single aligned words with one writer
 * at a time. On the PSP (single core) plain volatile access is enough; the host build uses the
 * compiler's atomic builtins so ThreadSanitizer can check everything else. */
#ifdef NET_ATOMIC_BUILTINS
#define NX_GET(x)    __atomic_load_n(&(x), __ATOMIC_SEQ_CST)
#define NX_SET(x, v) __atomic_store_n(&(x), (v), __ATOMIC_SEQ_CST)
#else
#define NX_GET(x)    (x)
#define NX_SET(x, v) ((x) = (v))
#endif

static struct {
    /* written by the UI thread while the worker is idle */
    char method[12], host[128], path[1024], extra[1024], save[256];
    LinkId who;
    int port;
    char *body; int body_len;
    char *out; int out_cap;
    int id;
    /* shared */
    volatile int state, cancel;
    volatile int status, len, total, truncated;
    const char *volatile err;   /* always a string literal */
} rq = { .total = -1, .err = "" };

static char rq_head[NET_HDR_MAX + 1];
static char rq_io[NET_IO_BUF];
static Link rq_link = LINK_CLOSED;
static LinkId rq_who;                      /* for the next request (net_identity) */

void net_identity(const LinkId *who) { rq_who = *who; }

NetReqState net_req_state(void) { return (NetReqState)NX_GET(rq.state); }
int net_req_id(void) { return rq.id; }
int net_req_status(void) { return NX_GET(rq.status); }
int net_req_len(void) { return NX_GET(rq.len); }
int net_req_total(void) { return NX_GET(rq.total); }
int net_req_truncated(void) { return NX_GET(rq.truncated); }
const char *net_req_error(void) { return NX_GET(rq.err); }
void net_req_cancel(void) { if (NX_GET(rq.state) == REQ_RUNNING) NX_SET(rq.cancel, 1); }

/* Fill `rq` from the UI thread. Returns the new id or -1. The caller then wakes the worker. */
static int rq_prepare(const char *method, const char *host, int port, const char *path,
                      const char *extra, const void *body, int body_len,
                      char *out, int out_cap, const char *save_path) {
    if (NX_GET(rq.state) == REQ_RUNNING) return -1;
    if (!method || !host || !path || !*host || port <= 0 || port > 65535) return -1;
    if (body_len < 0 || (body_len > 0 && !body) || out_cap < 0) return -1;
    if (!extra) extra = "";
    if (strlen(method) >= sizeof rq.method || strlen(host) >= sizeof rq.host ||
        strlen(path) >= sizeof rq.path || strlen(extra) >= sizeof rq.extra - 2) return -1;
    if (save_path && strlen(save_path) >= sizeof rq.save - 5) return -1;   /* room for ".part" */
    if (!out) out_cap = 0;

    free(rq.body); rq.body = NULL; rq.body_len = 0;
    if (body_len > 0) {
        rq.body = malloc(body_len);
        if (!rq.body) return -1;
        memcpy(rq.body, body, body_len);
        rq.body_len = body_len;
    }
    strcpy(rq.method, method);
    strcpy(rq.host, host);
    strcpy(rq.path, *path ? path : "/");
    strcpy(rq.extra, extra);
    size_t el = strlen(rq.extra);                  /* make sure extra headers end in CRLF */
    if (el && (el < 2 || strcmp(rq.extra + el - 2, "\r\n"))) strcat(rq.extra, "\r\n");
    strcpy(rq.save, save_path ? save_path : "");
    rq.port = port;
    rq.who = rq_who;
    rq.out = out; rq.out_cap = out_cap;
    if (out_cap > 0) out[0] = 0;
    NX_SET(rq.status, 0); NX_SET(rq.len, 0); NX_SET(rq.total, -1); NX_SET(rq.truncated, 0);
    NX_SET(rq.err, ""); NX_SET(rq.cancel, 0);
    if (++rq.id <= 0) rq.id = 1;
    NX_SET(rq.state, REQ_RUNNING);
    return rq.id;
}

static const char *px_errstr(int r, const char *generic) {
    return r == LK_CANCEL ? "cancelled" : r == LK_TIMEOUT ? "timeout" : generic;
}

static int hx_lower(int c) { return c >= 'A' && c <= 'Z' ? c + 32 : c; }

/* Find header `name` (lower case, with colon) inside the NUL-terminated response head. */
static const char *hx_header(const char *head, const char *name) {
    size_t n = strlen(name);
    for (const char *l = strchr(head, '\n'); l; l = strchr(l, '\n')) {
        l++;
        size_t i = 0;
        while (i < n && hx_lower((unsigned char)l[i]) == name[i]) i++;
        if (i == n) { l += n; while (*l == ' ' || *l == '\t') l++; return l; }
    }
    return NULL;
}

/* Runs one request on the worker thread; returns NULL on success or the error text. */
static const char *rq_exchange(int *pfile, char *part) {
    const char *err = NULL;
    int r, n;

    /* --- request head --- */
    char hostport[160];
    if (rq.port == 80) snprintf(hostport, sizeof hostport, "%s", rq.host);
    else snprintf(hostport, sizeof hostport, "%s:%d", rq.host, rq.port);
    if (rq.body_len > 0 || !strcmp(rq.method, "POST") || !strcmp(rq.method, "PUT"))
        n = snprintf(rq_head, sizeof rq_head,
                     "%s %s HTTP/1.0\r\nHost: %s\r\nConnection: close\r\nContent-Length: %d\r\n%s\r\n",
                     rq.method, rq.path, hostport, rq.body_len, rq.extra);
    else
        n = snprintf(rq_head, sizeof rq_head,
                     "%s %s HTTP/1.0\r\nHost: %s\r\nConnection: close\r\n%s\r\n",
                     rq.method, rq.path, hostport, rq.extra);
    if (n < 0 || n >= (int)sizeof rq_head) return "request too long";

    if (link_open(&rq_link, rq.host, rq.port, &rq.who, &rq.cancel, &err) != 0) return err ? err : "connect failed";
    if ((r = link_send(&rq_link, rq_head, n, &rq.cancel, NET_RECV_TIMEOUT_MS)) != 0) return px_errstr(r, "send failed");
    if (rq.body_len > 0 && (r = link_send(&rq_link, rq.body, rq.body_len, &rq.cancel, NET_RECV_TIMEOUT_MS)) != 0) return px_errstr(r, "send failed");

    /* --- response head --- */
    int have = 0, body_at = -1;
    while (body_at < 0) {
        if (have >= NET_HDR_MAX) return "header too big";
        r = link_recv(&rq_link, rq_head + have, NET_HDR_MAX - have, &rq.cancel, NET_RECV_TIMEOUT_MS);
        if (r < 0) return px_errstr(r, "recv failed");
        if (r == 0) return have ? "bad response" : "empty response";
        int from = have > 3 ? have - 3 : 0;
        have += r;
        for (int i = from; i + 1 < have; i++) {
            if (rq_head[i] == '\n' && rq_head[i + 1] == '\n') { body_at = i + 2; break; }
            if (i + 3 < have && !memcmp(rq_head + i, "\r\n\r\n", 4)) { body_at = i + 4; break; }
        }
    }
    int extra_n = have - body_at;                     /* body bytes that came with the head */
    memcpy(rq_io, rq_head + body_at, extra_n);        /* NET_IO_BUF >= NET_HDR_MAX */
    rq_head[body_at] = 0;

    if (strncmp(rq_head, "HTTP/", 5)) return "bad response";
    const char *sp = strchr(rq_head, ' ');
    int status = sp ? atoi(sp + 1) : 0;
    if (status < 100 || status > 999) return "bad response";
    const char *te = hx_header(rq_head, "transfer-encoding:");
    if (te && hx_lower((unsigned char)te[0]) == 'c') return "chunked unsupported";
    int total = -1;
    const char *cl = hx_header(rq_head, "content-length:");
    if (cl && *cl >= '0' && *cl <= '9') {
        long long v = atoll(cl);
        if (v > 0x7fffffff) return "too big";
        total = (int)v;
    }
    int nobody = !strcmp(rq.method, "HEAD") || status == 204 || status == 304;
    if (nobody) total = 0;
    NX_SET(rq.total, total);
    NX_SET(rq.status, status);

    /* --- body --- */
    int to_file = rq.save[0] && status >= 200 && status < 300 && !nobody;
    if (to_file) {
        snprintf(part, sizeof rq.save + 8, "%s.part", rq.save);
        *pfile = px_fopen(part);
        if (*pfile < 0) { part[0] = 0; return "cannot create file"; }
    }
    int len = 0, stored = 0;
    n = extra_n;
    for (;;) {
        if (total >= 0 && n > total - len) n = total - len;     /* ignore bytes past Content-Length */
        if (n > 0) {
            if (to_file) {
                if (px_fwrite(*pfile, rq_io, n) != 0) return "write failed";
            } else if (rq.out_cap > 0) {
                int room = rq.out_cap - 1 - stored;
                int c = n < room ? n : room;
                if (c > 0) { memcpy(rq.out + stored, rq_io, c); stored += c; rq.out[stored] = 0; }
                if (c < n) NX_SET(rq.truncated, 1);
            } else if (rq.save[0] == 0) NX_SET(rq.truncated, 1);       /* nowhere to put it */
            len += n;
            NX_SET(rq.len, len);
        }
        if (total >= 0 && len >= total) break;
        r = link_recv(&rq_link, rq_io, NET_IO_BUF, &rq.cancel, NET_RECV_TIMEOUT_MS);
        if (r < 0) return px_errstr(r, "recv failed");
        if (r == 0) {
            if (total >= 0) return "connection lost";           /* short body */
            break;                                              /* no Content-Length: close = end */
        }
        n = r;
    }
    if (to_file) {
        px_fclose(*pfile); *pfile = -1;
        if (px_rename(part, rq.save) != 0) return "rename failed";
        part[0] = 0;
    }
    return NULL;
}

/* Called by the platform worker thread once per request. */
static void rq_run(void) {
    static char part[sizeof rq.save + 8];
    int file = -1;
    part[0] = 0;
    const char *err = rq_exchange(&file, part);
    link_close(&rq_link);
    if (file >= 0) px_fclose(file);
    if (err && part[0]) px_remove(part);
    if (err) { NX_SET(rq.err, err); NX_SET(rq.state, REQ_ERROR); }
    else NX_SET(rq.state, REQ_DONE);
}
