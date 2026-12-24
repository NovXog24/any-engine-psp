/* Networking module: Wi-Fi (PSP infrastructure mode) + a tiny HTTP/1.0 client.
 * net_psp.c = real PSP, net_host.c = POSIX sockets (desktop tests). Both share net_core.inc.
 *
 * Every call here returns immediately except net_init()/net_shutdown() (module loading and
 * teardown block for a moment - call them at startup/exit, not from the frame loop).
 * All functions are meant to be called from ONE thread (the UI thread). */
#pragma once

#include "link.h"

int  net_init(void);                 /* 0 ok, <0 error. Safe to call twice. */
void net_shutdown(void);

/* ---- Wi-Fi ---- */
typedef enum { NET_OFF, NET_CONNECTING, NET_GOT_IP, NET_FAILED } NetWifiState;

int         net_profile_count(void);       /* saved network profiles (rescans on each call) */
const char *net_profile_name(int i);       /* i = 0..count-1, "" when out of range */
int         net_wifi_start(int profile_index);   /* index into the list above; 0 ok, <0 error */
NetWifiState net_wifi_state(void);         /* cheap, poll once per frame */
const char *net_ip(void);                  /* "" until NET_GOT_IP */
void        net_wifi_stop(void);

/* ---- HTTP/1.0 client (one request at a time, runs on a worker thread) ---- */
typedef enum { REQ_IDLE, REQ_RUNNING, REQ_DONE, REQ_ERROR } NetReqState;

/* Starts a request. Returns a request id (>0), or -1 if busy / bad arguments / not initialised.
 *  method        "GET", "POST", ...
 *  host          dotted IPv4 or a host name; port 1..65535
 *  extra_headers NULL or "Name: value\r\nName2: value2\r\n" (final CRLF optional)
 *  body/body_len request body (copied, caller may free it right away); Content-Length is added
 *  out/out_cap   response body buffer. Always NUL-terminated, never more than out_cap bytes
 *                written (so at most out_cap-1 body bytes). May be NULL/0.
 *                MUST stay valid until net_req_state() != REQ_RUNNING (also after a cancel).
 *  save_path     if non-NULL a 2xx body is streamed to save_path+".part" and renamed to
 *                save_path on success (the .part is deleted on failure). Non-2xx bodies are
 *                never saved; they go to `out` so the app can show the server's error text.
 * REQ_DONE means "HTTP exchange completed" - check net_req_status() for 200 vs 404 etc. */
int net_request(const char *method, const char *host, int port, const char *path,
                const char *extra_headers, const void *body, int body_len,
                char *out, int out_cap, const char *save_path);

void net_identity(const LinkId *who);    /* whom the next requests connect as (link.h) */

NetReqState net_req_state(void);
int         net_req_id(void);          /* id of the current / last request, 0 if none yet */
int         net_req_status(void);      /* HTTP status code, 0 until the status line arrived */
int         net_req_len(void);         /* body bytes received so far (live progress) */
int         net_req_total(void);       /* Content-Length, or -1 when unknown */
int         net_req_truncated(void);   /* 1 if the body did not fit in out_cap */
const char *net_req_error(void);       /* short text, "" when no error */
void        net_req_cancel(void);      /* async: state turns REQ_ERROR ("cancelled") within ~0.1 s */
