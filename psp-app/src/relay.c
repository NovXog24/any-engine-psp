/* Wi-Fi lifecycle + relay discovery/pairing + request queue (see relay.h). UI thread only, except the
 * one-off module-loading thread. */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "ui.h"
#include "relay.h"
#include "netx.h"
#include "jobs.h"

/* ------------------------------------------------------------------ module loading */
static int init_state;                 /* 0 not loaded, 1 loading, 2 ready, -1 failed */
static volatile int init_done, init_rc;
static char prof_ssid[16][33];                /* the network names behind the saved connections */
static int load_profiles, wpa2 = -1, plugin = -1;   /* written by the loading thread, read after init_done */
static int init_thread(void *p) {
    (void)p;
    int r = net_init();                /* blocks ~0.1-0.5 s loading modules: never on the UI thread */
    if (r == 0) {                      /* the slow look-ups too, while nothing else uses the module */
        load_profiles = net_profile_count();
        for (int i = 0; i < load_profiles && i < 16; i++) net_profile_ssid(i, prof_ssid[i], sizeof prof_ssid[0]);
        wpa2 = net_wpa2();
        plugin = net_wpa2_on_card();
    }
    AT_SET(init_rc, r);
    AT_SET(init_done, 1);
    return 0;
}

/* ------------------------------------------------------------------ state */
static int st = NS_OFF;
static float want_t, idle_t, retry_t, switch_t, state_t;
static int retry_n, was_up;             /* was_up: this join had worked before it failed */
static int wifi_active, pending_start, pending_explicit, prof_n = -1;
static int fail_reason;                 /* NWF_*: why the last join failed */
static unsigned fail_code;              /* the raw sceNetApctl error, 0 when none came */
static char found_ip[40], version[32], my_ip[20], try_key[16], typed_ip[40];
static int typed_port;                  /* belongs to typed_ip; saved only after the Toughbook answered there */
static int refused_seen;                /* something answered but said "LAN clients only" */
static int old_seen;                    /* something answered that does not know the protected link */
static int own_refused, refused_n;      /* this PSP's own key was refused; how many times in a row a key was */
#define NCAND 5
static char cand[NCAND][40];
static int cand_port[NCAND], cand_n, cand_i, probe_ticket;
static char probe_buf[600];
static uint32_t last_ok_ms;
static int have_ok;
static int profile_index(void);
static int scan_st, scan_on;            /* Find Wi-Fi: SCAN_*, and whether the module has started looking */
static char scan_why[120];

int netm_state(void) { return st; }
int netm_ready(void) { return st == NS_PAIRED; }
int netm_wifi_on(void) { return wifi_active; }
const char *netm_relay_ip(void) { return found_ip[0] ? found_ip : CFG.relay_ip; }
const char *netm_relay_version(void) { return st == NS_PAIRED ? version : ""; }
const char *netm_ip(void) { return my_ip; }
int netm_last_ok_age_ms(void) { return have_ok ? (int)(plat_ms() - last_ok_ms) : -1; }
int netm_busy(void) {
    return st == NS_STARTING || st == NS_CONNECTING || st == NS_SEARCHING || init_state == 1 || pending_start || scan_st == SCAN_RUNNING;
}

/* After a failure the next try comes by itself, after a pause that grows. */
static void plan_retry(void) {
    static const float PAUSE[] = {4, 8, 15, 30, 60};
    retry_t = PAUSE[retry_n < 4 ? retry_n : 4];
    retry_n++;
}
int netm_retry_in(void) { return retry_t > 0 && CFG.wifi_auto ? (int)(retry_t + 0.99f) : 0; }

/* ------------------------------------------------------------------ request queue */
#define NQ 16
#define SHORT_MS 15000
typedef struct {
    int used, ticket, prio, flags, seq, preempted, late;
    uint32_t t0;                        /* when it was sent */
    char method[8], path[700], hdr[256], save[256];
    char host[48]; int port; char key[16];
    char *body; int body_len;
    char *out; int out_cap;
    RelayCb cb; void *user;
} Req;
static Req Q[NQ];
static int cur = -1, next_ticket = 1, next_seq = 1, wifi_up;

static Req *find_ticket(int t) {
    for (int i = 0; i < NQ; i++) if (Q[i].used && Q[i].ticket == t) return &Q[i];
    return NULL;
}

int relay_active(int t) { return t > 0 && find_ticket(t) != NULL; }
int relay_inflight(void) { for (int i = 0; i < NQ; i++) if (Q[i].used) return 1; return 0; }
int relay_busy(void) {
    for (int i = 0; i < NQ; i++) if (Q[i].used && !(Q[i].flags & RF_PREEMPT)) return 1;
    return 0;
}
int relay_hold(void) { for (int i = 0; i < NQ; i++) if (Q[i].used && (Q[i].flags & RF_HOLD)) return 1; return 0; }

int relay_progress(int t, int *done, int *total) {
    if (cur < 0 || Q[cur].ticket != t) { *done = 0; *total = -1; return 0; }
    *done = net_req_len();
    *total = net_req_total();
    return 1;
}

int relay_header(const char *name, char *out, int n) { return net_req_header(name, out, n); }

static int enqueue(const char *host, int port, const char *key, int prio, int flags, const char *method, const char *path,
                   const char *extra, const void *body, int body_len, char *out, int out_cap, const char *save,
                   RelayCb cb, void *user) {
    if (!method || !path || strlen(path) >= sizeof Q[0].path) return -1;
    if (extra && strlen(extra) >= sizeof Q[0].hdr - 40) return -1;
    if (save && strlen(save) >= sizeof Q[0].save) return -1;
    if (body_len < 0 || body_len > 8192) return -1;     /* relay rule: bodies <= 8192 bytes */
    for (int i = 0; i < NQ; i++) {
        if (Q[i].used) continue;
        Req *q = &Q[i];
        memset(q, 0, sizeof *q);
        q->used = 1;
        q->ticket = next_ticket++;
        if (next_ticket <= 0) next_ticket = 1;
        q->prio = prio; q->flags = flags; q->seq = next_seq++;
        str_copy(q->method, sizeof q->method, method);
        str_copy(q->path, sizeof q->path, path);
        str_copy(q->hdr, sizeof q->hdr, extra ? extra : "");
        str_copy(q->save, sizeof q->save, save ? save : "");
        if (host) { str_copy(q->host, sizeof q->host, host); q->port = port; str_copy(q->key, sizeof q->key, key ? key : ""); }
        if (body_len > 0) {
            q->body = (char *)malloc(body_len);
            if (!q->body) { q->used = 0; return -1; }
            memcpy(q->body, body, body_len);
            q->body_len = body_len;
        }
        q->out = out; q->out_cap = out_cap;
        if (out && out_cap > 0) out[0] = 0;
        q->cb = cb; q->user = user;
        return q->ticket;
    }
    return -1;
}

int relay_req(int prio, int flags, const char *method, const char *path, const char *extra_hdr,
              const void *body, int body_len, char *out, int out_cap, const char *save_path, RelayCb cb, void *user) {
    return enqueue(NULL, 0, NULL, prio, flags & ~RF_RAW, method, path, extra_hdr, body, body_len, out, out_cap, save_path, cb, user);
}

int relay_req_to(const char *host, int port, const char *key, int prio, const char *method, const char *path,
                 char *out, int out_cap, RelayCb cb, void *user) {
    return enqueue(host, port, key, prio, RF_RAW | RF_SHORT, method, path, NULL, NULL, 0, out, out_cap, NULL, cb, user);
}

static void relay_lost(void);
static void identity(LinkId *w, const char *typed);
static int own_key(void) { return CFG.link_id[0] && strcmp(CFG.link_id, CFG.link_off); }

/* The Toughbook itself said no to the key. It is asked again all the same, by itself: its list may be back a moment
 * later, and this PSP never throws its own key away. */
static void refused(void) {
    st = NS_NEED_KEY;
    own_refused = own_key();
    refused_n++;
    plan_retry();
}

/* complete slot i with the given outcome and run its callback */
static void complete(int i, int ok, int status, const char *err, int len, int trunc) {
    Req q = Q[i];
    free(Q[i].body);
    Q[i].body = NULL;
    Q[i].used = 0;
    if (cur == i) cur = -1;
    RelayResult r;
    memset(&r, 0, sizeof r);
    r.ok = ok; r.status = status; r.err = err ? err : "";
    r.body = q.out; r.len = len; r.truncated = trunc; r.ticket = q.ticket;
    if (q.out && q.out_cap > 0 && !ok && len == 0) q.out[0] = 0;
    if (ok) { last_ok_ms = plat_ms(); have_ok = 1; }
    else if (!(q.flags & RF_RAW) && (!strcmp(r.err, "connect failed") || !strcmp(r.err, "connect timeout") || !strcmp(r.err, "no wifi") || !strcmp(r.err, "relay too old") ||
                                     !strcmp(r.err, "no answer") || !strcmp(r.err, "timeout")))
        relay_lost();
    if (!ok && !(q.flags & RF_RAW) && !strcmp(r.err, "key refused")) refused();
    if (q.cb) q.cb(&r, q.user);
}

void relay_cancel(int t) {
    Req *q = find_ticket(t);
    if (!q) return;
    int i = (int)(q - Q);
    if (i == cur) { q->preempted = 0; q->late = 0; q->flags &= ~(RF_PREEMPT | RF_SHORT); net_req_cancel(); return; }   /* reports "cancelled" */
    complete(i, 0, 0, "cancelled", 0, 0);
}

static void fail_all(const char *why) {
    if (cur >= 0 && net_req_state() == REQ_RUNNING) net_req_cancel();
    for (int i = 0; i < NQ; i++)
        if (Q[i].used && i != cur) complete(i, 0, 0, why, 0, 0);
}

static int waiting_other(void) {
    for (int i = 0; i < NQ; i++) if (Q[i].used && i != cur && !(Q[i].flags & RF_PREEMPT)) return 1;
    return 0;
}

static int dispatch(void) {
    if (!wifi_up) return 0;
    int best = -1;
    for (int i = 0; i < NQ; i++) {
        if (!Q[i].used) continue;
        if (best < 0 || Q[i].prio > Q[best].prio || (Q[i].prio == Q[best].prio && Q[i].seq < Q[best].seq)) best = i;
    }
    if (best < 0) return 0;
    Req *q = &Q[best];
    const char *host = q->flags & RF_RAW ? q->host : netm_relay_ip();
    int port = q->flags & RF_RAW ? q->port : CFG.relay_port;
    if (!host[0]) { complete(best, 0, 0, "no relay address", 0, 0); return 1; }
    char hdr[340];
    snprintf(hdr, sizeof hdr, "X-AE-App: " APP_NAME "\r\n%s", q->hdr);   /* who asks: Silence shows it */
    LinkId who;
    identity(&who, q->flags & RF_RAW && q->key[0] ? q->key : NULL);
    net_identity(&who);
    int id = net_request(q->method, host, port, q->path, hdr, q->body, q->body_len, q->out, q->out_cap,
                         q->save[0] ? q->save : NULL);
    if (id < 0) {
        if (net_req_state() == REQ_RUNNING) return 0;     /* worker still finishing a cancelled request */
        complete(best, 0, 0, "bad request", 0, 0);
        return 1;
    }
    free(q->body); q->body = NULL; q->body_len = 0;       /* net_request copied it */
    q->t0 = plat_ms();
    cur = best;
    return 1;
}

static void pump(void) {
    for (int guard = 0; guard < 8; guard++) {
        if (cur >= 0) {
            NetReqState s = net_req_state();
            if (s == REQ_RUNNING) {
                if ((Q[cur].flags & RF_PREEMPT) && !Q[cur].preempted && waiting_other()) { net_req_cancel(); Q[cur].preempted = 1; }
                if ((Q[cur].flags & RF_SHORT) && !Q[cur].late && !Q[cur].preempted && plat_ms() - Q[cur].t0 > SHORT_MS) { net_req_cancel(); Q[cur].late = 1; }
                return;
            }
            int i = cur;
            const char *err = s == REQ_ERROR ? net_req_error() : "";
            if (s == REQ_ERROR && Q[i].preempted && !strcmp(err, "cancelled")) err = "preempted";
            if (s == REQ_ERROR && Q[i].late && !strcmp(err, "cancelled")) err = "no answer";
            int len = net_req_len();
            if (Q[i].out_cap > 0 && len > Q[i].out_cap - 1) len = Q[i].out_cap - 1;
            if (!Q[i].out) len = 0;
            complete(i, s == REQ_DONE, net_req_status(), err, len, net_req_truncated());
            continue;
        }
        if (!dispatch()) return;
    }
}

/* ------------------------------------------------------------------ discovery / pairing */
static void probe_next(void);

static void probe_cb(const RelayResult *r, void *u) {
    (void)u;
    if (r->ticket != probe_ticket) return;             /* of a search that was started anew since */
    probe_ticket = 0;
    /* the Wi-Fi itself is gone: its own state and its planned retry must stand */
    if (!wifi_up || (!r->ok && (!strcmp(r->err, "cancelled") || !strncmp(r->err, "Wi-Fi", 5)))) return;
    const char *ip = cand[cand_i];
    if (r->ok && r->status == 200 && !strncmp(r->body, "OK", 2)) {
        str_copy(found_ip, sizeof found_ip, ip);
        version[0] = 0;
        const char *p = r->body;
        char line[64];
        for (int k = 0; k < 4 && p; k++) p = next_line(p, line, sizeof line);
        ascii_clean(version, sizeof version, line[0] ? line : "relay");
        /* config.txt changes only when there is something new to keep: a key or an address that was typed
         * and works, or a value that was missing. A saved address stays, even when the Toughbook was
         * found at its other one this time. */
        int changed = 0, pi = profile_index();
        if (try_key[0]) {                       /* a typed key that works takes the place of an own key that does not */
            if (strcmp(CFG.relay_key, try_key)) { str_copy(CFG.relay_key, sizeof CFG.relay_key, try_key); changed = 1; }
            if (own_refused && own_key()) { str_copy(CFG.link_off, sizeof CFG.link_off, CFG.link_id); changed = 1; }
            try_key[0] = 0;
        }
        own_refused = refused_n = 0;
        if ((!CFG.relay_ip[0] || !strcmp(typed_ip, ip)) && strcmp(CFG.relay_ip, ip)) { str_copy(CFG.relay_ip, sizeof CFG.relay_ip, ip); changed = 1; }
        if (cand_port[cand_i] != CFG.relay_port) { CFG.relay_port = cand_port[cand_i]; changed = 1; }   /* the typed port, and it answered */
        if (!strcmp(typed_ip, ip)) typed_ip[0] = 0, typed_port = 0;
        if (!CFG.wifi_profile[0] && pi >= 0) { ascii_clean(CFG.wifi_profile, sizeof CFG.wifi_profile, net_profile_name(pi)); changed = 1; }
        if (changed) config_save();
        st = NS_PAIRED;
        retry_n = 0;
        return;
    }
    if (!r->ok && !strcmp(r->err, "key refused")) {    /* the Toughbook, but not our key */
        str_copy(found_ip, sizeof found_ip, ip);
        if (try_key[0]) { st = NS_NEED_KEY; try_key[0] = 0; plan_retry(); }       /* the typed one; the saved one is asked with again */
        else refused();
        return;
    }
    if (!r->ok && !strcmp(r->err, "relay too old")) old_seen = 1;
    if (r->ok && r->status == 403) refused_seen = 1;   /* "LAN clients only" */
    cand_i++;
    probe_next();
}

static void probe_next(void) {
    if (cand_i >= cand_n) { st = NS_NO_RELAY; plan_retry(); return; }
    if (st != NS_SEARCHING) state_t = now;
    st = NS_SEARCHING;
    probe_ticket = relay_req_to(cand[cand_i], cand_port[cand_i], try_key[0] ? try_key : NULL, RP_USER, "GET", "/ping",
                                probe_buf, sizeof probe_buf, probe_cb, NULL);
    if (probe_ticket < 0) { probe_ticket = 0; st = NS_NO_RELAY; plan_retry(); }
}

/* "Connected" has to stay true: with nothing else going on, ask again every 10 seconds. A dead address
 * ends in relay_lost(), a changed key in refused(). */
static void still_there_cb(const RelayResult *r, void *u) {
    (void)u;
    if (!r->ok && strcmp(r->err, "cancelled") && strcmp(r->err, "preempted")) relay_lost();
}
static char ping_buf[300];
static void still_there(void) {
    if (st != NS_PAIRED || relay_inflight() || plat_ms() - last_ok_ms < 10000) return;
    relay_req(RP_BG, RF_PREEMPT | RF_SHORT, "GET", "/ping", NULL, NULL, 0, ping_buf, sizeof ping_buf, NULL, still_there_cb, NULL);
}
/* The live pictures stay away (they are always being asked for, so still_there() has no turn). A browser that starts
 * may need half a minute, so silence there proves nothing: ask the Toughbook itself. */
void netm_check(void) {
    if (st == NS_PAIRED) relay_req(RP_LIST, RF_SHORT, "GET", "/ping", NULL, NULL, 0, ping_buf, sizeof ping_buf, NULL, still_there_cb, NULL);
}

/* Whom to be: this PSP's own key when the card has one, else the pairing key that was typed */
static void identity(LinkId *w, const char *typed) {
    memset(w, 0, sizeof *w);
    if (!typed && own_key()) { str_copy(w->id, sizeof w->id, CFG.link_id); str_copy(w->key, sizeof w->key, CFG.link_key); return; }
    str_copy(w->id, sizeof w->id, "pair");
    str_copy(w->key, sizeof w->key, typed ? typed : CFG.relay_key);
}
void netm_identity(LinkId *w) { identity(w, NULL); }
void netm_seen(void) { last_ok_ms = plat_ms(); have_ok = 1; }

static int same_net(const char *a, const char *b) {     /* same first three numbers */
    const char *x = strrchr(a, '.'), *y = strrchr(b, '.');
    return x && y && x - a == y - b && !strncmp(a, b, x - a);
}

static void add_cand(const char *ip, int port) {
    if (!ip || !ip[0] || cand_n >= NCAND || !ip_is_lan(ip)) return;  /* home-network addresses only, never the internet */
    for (int i = 0; i < cand_n; i++) if (!strcmp(cand[i], ip) && cand_port[i] == port) return;
    cand_port[cand_n] = port;
    str_copy(cand[cand_n++], sizeof cand[0], ip);
}

/* Where the Toughbook may be: a typed address (on its typed port), the saved one, then its two usual ones (home
 * Wi-Fi, its own Wi-Fi). Addresses on the network the PSP is on right now go first, so the usual case costs no waiting.
 * Nobody who answers learns a key: the link only shows that both sides already have the same one. */
static void discover(void) {
    if (probe_ticket) relay_cancel(probe_ticket);
    probe_ticket = 0;
    cand_n = cand_i = refused_seen = old_seen = 0;
    const char *A[8] = {typed_ip, found_ip, CFG.relay_ip}, *k;
    int n = 3;
    for (int i = 0; (k = net_toughbook(i)) != NULL && n < 8; i++) A[n++] = k;
    for (int near_ = 1; near_ >= 0; near_--)
        for (int i = 0; i < n; i++) if (A[i][0] && same_net(A[i], my_ip) == near_) add_cand(A[i], !i && typed_port ? typed_port : CFG.relay_port);
    probe_next();
}

static void relay_lost(void) {
    if (st != NS_PAIRED || !wifi_up) return;
    discover();
}

/* ------------------------------------------------------------------ Wi-Fi */
static int profile_index(void) {
    if (init_state != 2) return -1;
    if (prof_n < 0) prof_n = net_profile_count();
    if (CFG.wifi_profile[0]) {
        char nm[64];
        for (int i = 0; i < prof_n; i++) {             /* config.txt holds the name in plain ASCII */
            ascii_clean(nm, sizeof nm, net_profile_name(i));
            if (!strcmp(nm, CFG.wifi_profile)) return i;
        }
    }
    return prof_n == 1 ? 0 : -1;       /* the only saved connection needs no choosing */
}

int netm_profiles(void) {
    if (init_state != 2) return 0;
    if (prof_n < 0) prof_n = net_profile_count();
    return prof_n;
}
int netm_signal(void) { return init_state == 2 && wifi_up ? net_signal() : -1; }
const char *netm_profile_name(int i) { return init_state == 2 ? net_profile_name(i) : ""; }

static void join_failed(void) {
    fail_reason = net_join_reason(&fail_code);
    if (fail_reason == NWF_SWITCH) { st = NS_SWITCH_OFF; return; }
    st = NS_WIFI_FAILED;
    plan_retry();
}

static void load_modules(void) {
    if (init_state < 0) init_state = 0;                 /* the modules failed to load before: try again */
    if (init_state != 0) return;
    init_state = 1;
    AT_SET(init_done, 0);
    st = NS_STARTING;
    state_t = now;
    if (plat_thread("ae_netinit", init_thread, NULL, 32, PRIO_WORKER) != 0) { init_state = -1; st = NS_INIT_FAILED; }
}

static void start_wifi(int explicit_) {
    retry_t = 0;
    if (scan_st == SCAN_RUNNING) return;                /* it joins by itself when the look around is over */
    load_modules();
    if (init_state == 1) { pending_start = 1; pending_explicit |= explicit_; return; }
    if (init_state < 0) { st = NS_INIT_FAILED; return; }
    if (wifi_active) net_wifi_stop();
    wifi_active = wifi_up = was_up = 0;
    my_ip[0] = 0;
    if (net_switch() == 0) { st = NS_SWITCH_OFF; return; }
    int idx = profile_index();
    if (idx < 0) { st = NS_NO_PROFILE; return; }
    if (net_wifi_start(idx) == 0) {
        wifi_active = 1;
        st = NS_CONNECTING;
        state_t = now;
    } else join_failed();
}

static void stop_wifi(void) {
    fail_all("Wi-Fi off");
    if (init_state == 2) net_wifi_stop();
    wifi_active = 0;
    wifi_up = 0;
    my_ip[0] = 0;
    probe_ticket = 0;
    retry_t = 0;
    st = NS_OFF;
}

void netm_connect(void) {
    if (!CFG.wifi_auto) { CFG.wifi_auto = 1; config_save(); }
    idle_t = 0;
    retry_n = 0;
    retry_t = 0;
    if (wifi_active && st != NS_WIFI_FAILED && st != NS_SWITCH_OFF) { if (st == NS_NO_RELAY || st == NS_NEED_KEY) discover(); return; }
    start_wifi(1);
}

void netm_wifi_off(void) {
    CFG.wifi_auto = 0;
    config_save();
    pending_start = 0;
    stop_wifi();
}

void netm_shutdown(void) {
    pending_start = 0;
    if (wifi_active || init_state == 2) stop_wifi();
}

void netm_rediscover(void) {
    if (!wifi_up) { netm_connect(); return; }
    discover();
}

void netm_try_address(const char *ip, int port) {
    str_copy(typed_ip, sizeof typed_ip, ip);
    found_ip[0] = 0;
    typed_port = port > 0 && port < 65536 ? port : 0;
    if (!wifi_up) { netm_connect(); return; }
    discover();
}

void netm_try_key(const char *key) {
    str_copy(try_key, sizeof try_key, key);
    if (!wifi_up) { netm_connect(); return; }
    discover();
}

void netm_choose_profile(int i) {
    if (i < 0 || i >= netm_profiles()) return;
    ascii_clean(CFG.wifi_profile, sizeof CFG.wifi_profile, net_profile_name(i));
    CFG.wifi_next[0] = 0;
    config_save();
    if (!CFG.wifi_auto) return;                 /* switched off by hand: only remember the choice */
    retry_n = 0;
    if (wifi_active) stop_wifi();
    start_wifi(1);
}

/* ------------------------------------------------------------------ Find Wi-Fi */
int netm_scan_state(void) { return scan_st; }
const char *netm_scan_error(void) { return scan_why; }
int netm_current_profile(void) { return profile_index(); }
const char *netm_profile_net(int i) { return init_state == 2 && i >= 0 && i < prof_n && i < 16 ? prof_ssid[i] : ""; }
int netm_profile_for(const char *ssid) {
    for (int i = 0; ssid[0] && i < netm_profiles() && i < 16; i++) if (!strcmp(prof_ssid[i], ssid)) return i;
    return -1;
}

static void scan_failed(int code) {
    scan_st = SCAN_FAILED;
    if (net_switch() == 0 || code == (int)0x80410A06) snprintf(scan_why, sizeof scan_why, "The WLAN switch is off. Slide it to ON, then press SQUARE.");
    else snprintf(scan_why, sizeof scan_why, "The PSP did not finish looking (error %08X). SQUARE tries again.", (unsigned)code);
}

void netm_scan(void) {
    if (scan_st == SCAN_RUNNING) return;
    if (relay_hold()) { scan_st = SCAN_FAILED; snprintf(scan_why, sizeof scan_why, "A download is running. Looking would cut it off; try again when it is done."); return; }
    if (net_switch() == 0) { scan_failed(0); return; }
    if (init_state == 2) stop_wifi();
    load_modules();
    scan_st = SCAN_RUNNING;
    scan_on = 0;
}

static void scan_frame(void) {
    int r = 0;
    if (scan_st != SCAN_RUNNING || init_state == 1) return;
    if (init_state != 2) { scan_failed(AT_GET(init_rc)); return; }
    if (!scan_on) { scan_on = 1; r = net_scan_start(); }
    else r = net_scan_poll();
    if (r < 0) scan_failed(r);
    else if (r > 0) scan_st = SCAN_DONE;
}

/* The owner added the network that Find Wi-Fi explained: use it from now on */
static void take_new_profile(void) {
    char nm[40];
    for (int i = 0; CFG.wifi_next[0] && i < prof_n && i < 16; i++) {
        ascii_clean(nm, sizeof nm, prof_ssid[i]);
        if (strcmp(nm, CFG.wifi_next)) continue;
        ascii_clean(CFG.wifi_profile, sizeof CFG.wifi_profile, net_profile_name(i));
        CFG.wifi_next[0] = 0;
        config_save();
        say("The new Wi-Fi connection is there. It is used from now on", C_GREEN);
    }
}

/* ------------------------------------------------------------------ what is wrong, in plain words */
const char *netm_label(void) {
    if (scan_st == SCAN_RUNNING) return "LOOKING";
    switch (st) {
    case NS_OFF: return "WI-FI OFF";
    case NS_STARTING: return "STARTING";
    case NS_INIT_FAILED: return "WI-FI ERROR";
    case NS_SWITCH_OFF: return "SWITCH OFF";
    case NS_NO_PROFILE: return "NO WI-FI";
    case NS_CONNECTING: return "JOINING";
    case NS_WIFI_FAILED: return "NO WI-FI";
    case NS_SEARCHING: return "SEARCHING";
    case NS_NO_RELAY: return "NO ANSWER";
    case NS_NEED_KEY: return CFG.relay_key[0] || own_refused ? "KEY REFUSED" : "NO KEY";
    default: return "CONNECTED";
    }
}

int netm_wpa2(void) { return init_state == 2 ? wpa2 : -1; }
unsigned netm_fail_code(void) { return st == NS_WIFI_FAILED ? fail_code : 0; }

static const char *net_name(void) {
    int i = profile_index();
    return i >= 0 ? net_profile_name(i) : CFG.wifi_profile[0] ? CFG.wifi_profile : "the network";
}

/* The two lines HOME shows: what is wrong and the exact next step. Certain things are stated, likely ones
 * are called likely: WPA2 "is not loaded" is only said when the running Wi-Fi library was looked at
 * (net_wpa2() == 0). */
void netm_diag(NetDiag *d) {
    memset(d, 0, sizeof *d);
#define SAY(L, ...) (d->level = (L), snprintf(d->what, sizeof d->what, __VA_ARGS__))
#define DO(...) snprintf(d->todo, sizeof d->todo, __VA_ARGS__)
    const char *net = net_name();
    int secs = (int)(now - state_t);
    if (scan_st == SCAN_RUNNING) { SAY(1, "Looking for Wi-Fi networks"); DO("This takes a few seconds. The connection comes back by itself."); return; }
    switch (st) {
    case NS_OFF:
        SAY(0, CFG.wifi_auto ? "Wi-Fi is off" : "Wi-Fi is off because you switched it off");
        DO(CFG.wifi_auto ? "It comes on by itself in a moment." : "TRIANGLE switches it on.");
        break;
    case NS_STARTING:
        SAY(1, "Starting the Wi-Fi");
        DO("This takes about a second.");
        break;
    case NS_INIT_FAILED:
        SAY(3, "The PSP could not start its Wi-Fi software");
        DO("Turn the PSP fully off (hold the power switch 3 seconds), then start LME Launcher and this app. Error %08X.", (unsigned)AT_GET(init_rc));
        break;
    case NS_SWITCH_OFF:
        SAY(3, "The WLAN switch is off");
        DO("Slide the WLAN switch on the edge of the PSP to ON. It connects by itself then.");
        break;
    case NS_NO_PROFILE:
        if (prof_n > 1) {
            SAY(2, "%d Wi-Fi connections are saved. Which one?", prof_n);
            DO("Open SETUP and choose one with left / right on the first line.");
        } else {
            SAY(3, "No Wi-Fi connection is saved on this PSP");
            DO("%sSETUP, Find Wi-Fi shows the networks in range and how to add one.",
               wpa2 == 0 ? "Start LME Launcher first. Then " : "");
        }
        break;
    case NS_CONNECTING:
        SAY(1, "Joining %s", net);
        if (secs < 3) DO("This can take up to 30 seconds.");
        else DO("%d seconds. It gives up after 30.", secs);
        break;
    case NS_WIFI_FAILED: {
        int i = profile_index(), wpa = i < 0 ? -1 : net_profile_security(i);
        if (fail_reason == NWF_NO_ADDRESS && wpa2 != 0) {
            SAY(3, "%s let the PSP in but gave it no address", net);
            DO("Restart the router. If it stays: PSP Network Settings, %s, Edit, IP Address Automatic.", net);
        } else if (wpa2 == 0 && wpa != 0 && wpa != 1) {
            SAY(3, "WPA2 is not loaded, so the PSP cannot join %s", net);
            if (plugin == 0) DO("The WPA2 plugin is missing or off on the card (seplugins/GAME.TXT). It has to go back first.");
            else DO("Start LME Launcher from the Game menu, then come back here.");
        } else if (wpa2 == 1) {
            SAY(3, was_up ? "The PSP lost %s" : fail_reason == NWF_REFUSED ? "%s refused the PSP" : "%s did not answer", net);
            if (fail_reason == NWF_REFUSED && !was_up) DO("WPA2 is loaded, so check the password: PSP Network Settings, %s, Edit.", net);
            else DO("WPA2 is loaded. Go closer to the router; the PSP needs its 2.4 GHz signal.");
        } else {
            SAY(3, was_up ? "The PSP lost %s" : "%s did not let the PSP in", net);
            DO(wpa == 0 || wpa == 1 ? "Go closer to the router; the PSP needs its 2.4 GHz signal." :
               "Most likely LME Launcher has not run since the last full power-off. Start it from the Game menu, then come back.");
        }
        break;
    }
    case NS_SEARCHING:
        SAY(1, "On %s, looking for the Toughbook", net);
        DO("Asking %s", cand_i < cand_n ? cand[cand_i] : "...");
        break;
    case NS_NO_RELAY: {
        SAY(3, old_seen ? "The Toughbook runs the older server program" : refused_seen ? "The Toughbook answers, but not to this network" : "On %s, but the Toughbook does not answer", net);
        char l[NCAND * 24] = "";
        const char *A[NCAND];
        int m = 0;
        for (int i = 0; i < cand_n; i++) {                  /* an address asked on two ports is named once */
            int k = 0;
            while (k < m && strcmp(A[k], cand[i])) k++;
            if (k == m) A[m++] = cand[i];
        }
        for (int i = 0, n = 0; i < m; i++) n += snprintf(l + n, sizeof l - n, "%s%s", !i ? "" : i == m - 1 ? " and " : ", ", A[i]);
        if (old_seen) DO("It does not know the protected link yet. Its relay has to be updated; then this works by itself.");
        else DO(refused_seen ? "Asked %s. The PSP has to be on the home Wi-Fi or on the Toughbook's own." :
           "Asked %s. Is it switched on, signed in to Windows and on this Wi-Fi? The relay starts at sign-in.", l);
        break;
    }
    case NS_NEED_KEY:
        if (own_refused && refused_n < 3) {
            SAY(1, "The Toughbook did not let this PSP in. Asking again");
            DO("This PSP keeps its key and tries by itself.");
            break;
        }
        SAY(2, own_refused ? "This PSP's key is not on the Toughbook any more" : CFG.relay_key[0] ? "The Toughbook refused this PSP's key" : "The Toughbook wants a pairing key");
        DO(own_refused ? "It keeps asking by itself. To pair again: SETUP, Pairing key, the 10 characters the Toughbook shows." : "SETUP, Pairing key: type the 10 characters the Toughbook shows.");
        break;
    default:
        SAY(0, "Connected to the Toughbook, protected");
        DO("%s, %s", net, netm_relay_ip());
        d->ok = 1;
        break;
    }
#undef SAY
#undef DO
}

void netm_frame(float dt, int want) {
    /* 1. module loading finished? */
    if (init_state == 1 && AT_GET(init_done)) {
        if (AT_GET(init_rc) == 0) {
            init_state = 2;
            prof_n = load_profiles;
            st = NS_OFF;
            take_new_profile();
            if (pending_start && (pending_explicit || (want && CFG.wifi_auto))) start_wifi(pending_explicit);
        } else {
            init_state = -1;
            st = NS_INIT_FAILED;
            plan_retry();
        }
        pending_start = pending_explicit = 0;
    }
    scan_frame();
    /* 2. when is the network wanted */
    if (want) want_t += dt;
    else { want_t = 0; retry_n = 0; }
    int hold = want || relay_hold();
    idle_t = hold ? 0 : idle_t + dt;
    if (want && want_t >= 0.3f && CFG.wifi_auto && init_state != 1 && scan_st != SCAN_RUNNING) {
        if (st == NS_OFF && !wifi_active) start_wifi(0);
        /* the WLAN switch: watched four times a second, no waiting once it is on */
        if (st == NS_SWITCH_OFF && (switch_t += dt) > 0.25f) {
            switch_t = 0;
            if (net_switch() != 0) { retry_n = 0; start_wifi(0); }
        }
        if (retry_t > 0 && (retry_t -= dt) <= 0) {
            retry_t = 0;
            if ((st == NS_NO_RELAY || st == NS_NEED_KEY) && wifi_up) discover();
            else if (!wifi_active) start_wifi(0);
        }
    }
    /* 3. follow the association */
    if (wifi_active && init_state == 2) {
        net_join_watch();
        NetWifiState w = net_wifi_state();
        int up = w == NET_GOT_IP;
        if (up && !wifi_up) {
            wifi_up = was_up = 1;
            str_copy(my_ip, sizeof my_ip, net_ip());
            discover();
        } else if (!up && wifi_up) {
            wifi_up = 0;
            my_ip[0] = 0;
        }
        if (w == NET_FAILED) {
            join_failed();                  /* reads the reason before the join is cleared */
            wifi_active = wifi_up = 0;      /* before fail_all(): a search that ends now must not start the next one */
            my_ip[0] = 0;
            net_wifi_stop();
            fail_all("Wi-Fi failed");
            probe_ticket = 0;
        }
    }
    if (want) still_there();
    /* 4. switch off after leaving the network screens */
    if (wifi_active && idle_t > NETM_GRACE) stop_wifi();
    if (!wifi_active && !want && (st == NS_WIFI_FAILED || st == NS_NO_PROFILE || st == NS_SWITCH_OFF || st == NS_INIT_FAILED)) { st = NS_OFF; retry_t = 0; }
    /* 5. run the queue */
    pump();
}

int relay_text_ok(const RelayResult *r, const char **rest, char *err, int errn) {
    static const char *empty = "";
    if (rest) *rest = empty;
    if (!r->ok) {
        snprintf(err, errn, "%s", !strcmp(r->err, "Wi-Fi off") ? "Wi-Fi is off" : r->err[0] ? r->err : "network error");
        return 0;
    }
    const char *b = r->body ? r->body : empty;
    if (!strncmp(b, "OK", 2) && (b[2] == '\n' || b[2] == '\r' || b[2] == 0)) {
        if (rest) { const char *p = b + 2; if (*p == '\r') p++; if (*p == '\n') p++; *rest = p; }
        return 1;
    }
    if (!strncmp(b, "ERR", 3)) {
        const char *m = b + 3;
        while (*m == ' ') m++;
        int i = 0;
        while (m[i] && m[i] != '\n' && m[i] != '\r' && i < errn - 1) { err[i] = m[i]; i++; }
        err[i] = 0;
        if (!err[0]) snprintf(err, errn, "error %d", r->status);
        return 0;
    }
    snprintf(err, errn, r->status ? "unexpected reply (HTTP %d)" : "no reply", r->status);
    return 0;
}
