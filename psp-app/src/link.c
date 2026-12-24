/* The protected connection (link.h) on top of a small part of Mbed TLS (src/tls, Apache 2.0). */
#include <stdlib.h>
#include <string.h>
#include "link.h"
#include "jobs.h"
#include "plat.h"
#include "mbedtls/ssl.h"
#include "mbedtls/pkcs5.h"
#include "mbedtls/sha256.h"
#include "mbedtls/platform_util.h"

#define SALT "NOVID PSP link 1"      /* these two are the same in novid_live.py */
#define ROUNDS 10000
#define SHAKE_MS 12000

typedef struct {
    mbedtls_ssl_context ssl;
    mbedtls_ssl_config conf;
    unsigned char psk[32];
    int s;
} Tls;

static int tx(void *t, const unsigned char *p, size_t n) {
    int r = sk_send(((Tls *)t)->s, p, (int)n);
    return r == LK_AGAIN || r == 0 ? MBEDTLS_ERR_SSL_WANT_WRITE : r < 0 ? MBEDTLS_ERR_SSL_CONN_EOF : r;
}
static int rx(void *t, unsigned char *p, size_t n) {
    int r = sk_recv(((Tls *)t)->s, p, (int)n);
    return r == LK_AGAIN ? MBEDTLS_ERR_SSL_WANT_READ : r < 0 ? MBEDTLS_ERR_SSL_CONN_EOF : r;
}

/* Every number the link needs is made from the secret key, a counter, the clock and what the last one left behind */
static int rng(void *t, unsigned char *o, size_t n) {
    static unsigned char pool[32];
    static unsigned count;
    while (n > 0) {
        unsigned char in[32 + 32 + 4 + 48], h[32];
        plat_lock();                           /* two connections may shake hands at the same time */
        unsigned c = ++count;
        memcpy(in, ((Tls *)t)->psk, 32);
        memcpy(in + 32, pool, 32);
        memcpy(in + 64, &c, 4);
        sk_noise(in + 68, 48);
        int bad = mbedtls_sha256_ret(in, sizeof in, h, 0);
        for (int i = 0; i < 16; i++) { pool[i] ^= h[16 + i]; pool[16 + i] += h[31 - i]; }
        plat_unlock();
        if (bad) return -1;
        size_t k = n < 16 ? n : 16;
        memcpy(o, h, k);                       /* one half goes out, the other half stays inside */
        o += k; n -= k;
        mbedtls_platform_zeroize(in, sizeof in);
        mbedtls_platform_zeroize(h, sizeof h);
    }
    return 0;
}

static int hex32(const char *s, unsigned char *o) {
    if (strlen(s) != 64) return 0;
    for (int i = 0; i < 64; i++) {
        int c = s[i] | 32, v = c >= '0' && c <= '9' ? c - '0' : c >= 'a' && c <= 'f' ? c - 'a' + 10 : -1;
        if (v < 0) return 0;
        o[i / 2] = (unsigned char)(i & 1 ? o[i / 2] | v : v << 4);
    }
    return 1;
}

/* the typed pairing key becomes a 256-bit key; about half a second on the PSP, so the last one is remembered */
static int pairing(const char *typed, unsigned char *o) {
    static char was[68];
    static unsigned char key[32];
    static volatile int busy;
    while (AT_GET(busy)) plat_sleep_ms(5);
    if (!strcmp(was, typed)) { memcpy(o, key, 32); return 1; }
    AT_SET(busy, 1);
    mbedtls_md_context_t m;
    mbedtls_md_init(&m);
    int ok = !mbedtls_md_setup(&m, mbedtls_md_info_from_type(MBEDTLS_MD_SHA256), 1) &&
             !mbedtls_pkcs5_pbkdf2_hmac(&m, (const unsigned char *)typed, strlen(typed), (const unsigned char *)SALT, strlen(SALT), ROUNDS, 32, key);
    mbedtls_md_free(&m);
    if (ok) { memset(was, 0, sizeof was); strncpy(was, typed, sizeof was - 1); memcpy(o, key, 32); }
    AT_SET(busy, 0);
    return ok;
}

static void drop(Tls *t) {
    mbedtls_ssl_free(&t->ssl);
    mbedtls_ssl_config_free(&t->conf);
    mbedtls_platform_zeroize(t, sizeof *t);
    free(t);
}

static int wait_for(int s, int r, int ms, volatile int *cancel) { return sk_wait(s, r == MBEDTLS_ERR_SSL_WANT_WRITE, ms, cancel); }

static const char *shake(Link *l, const LinkId *who, volatile int *cancel) {
    static const int SUITE[] = {MBEDTLS_TLS_PSK_WITH_CHACHA20_POLY1305_SHA256, 0};
    Tls *t = (Tls *)calloc(1, sizeof *t);
    if (!t) return "out of memory";
    mbedtls_ssl_init(&t->ssl);
    mbedtls_ssl_config_init(&t->conf);
    t->s = l->s;
    l->tls = t;
    if (!(strcmp(who->id, "pair") ? hex32(who->key, t->psk) : pairing(who->key, t->psk))) return "key refused";
    if (mbedtls_ssl_config_defaults(&t->conf, MBEDTLS_SSL_IS_CLIENT, MBEDTLS_SSL_TRANSPORT_STREAM, MBEDTLS_SSL_PRESET_DEFAULT)) return "out of memory";
    mbedtls_ssl_conf_rng(&t->conf, rng, t);
    mbedtls_ssl_conf_ciphersuites(&t->conf, SUITE);
    if (mbedtls_ssl_conf_psk(&t->conf, t->psk, 32, (const unsigned char *)who->id, strlen(who->id)) || mbedtls_ssl_setup(&t->ssl, &t->conf)) return "out of memory";
    mbedtls_ssl_set_bio(&t->ssl, t, tx, rx, NULL);
    int r, w;
    while ((r = mbedtls_ssl_handshake(&t->ssl)) != 0) {
        if (r != MBEDTLS_ERR_SSL_WANT_READ && r != MBEDTLS_ERR_SSL_WANT_WRITE) {
            /* Only the Toughbook's own word counts as a refusal: the alert "unknown key" or "wrong key". A connection that
             * merely breaks off while hands are shaken (the Wi-Fi went away) says nothing about the key. */
            if (r == MBEDTLS_ERR_SSL_FATAL_ALERT_MESSAGE) {
                int a = t->ssl.in_msg ? t->ssl.in_msg[1] : 0;
                return a == MBEDTLS_SSL_ALERT_MSG_UNKNOWN_PSK_IDENTITY || a == MBEDTLS_SSL_ALERT_MSG_BAD_RECORD_MAC || a == MBEDTLS_SSL_ALERT_MSG_DECRYPT_ERROR ||
                       a == MBEDTLS_SSL_ALERT_MSG_ACCESS_DENIED || a == MBEDTLS_SSL_ALERT_MSG_HANDSHAKE_FAILURE ? "key refused" : "connect failed";
            }
            return r == MBEDTLS_ERR_SSL_CONN_EOF ? "connect failed" : "relay too old";
        }
        if ((w = wait_for(t->s, r, SHAKE_MS, cancel)) != 1) return w == LK_CANCEL ? "cancelled" : w == LK_TIMEOUT ? "connect timeout" : "connect failed";
    }
    return NULL;
}

int link_open(Link *l, const char *host, int port, const LinkId *who, volatile int *cancel, const char **err) {
    link_close(l);
    if ((l->s = sk_connect(host, port, cancel, err)) < 0) return -1;
    const char *e = who->id[0] ? shake(l, who, cancel) : NULL;
    if (!e) return 0;
    *err = e;
    link_close(l);
    return -1;
}

int link_send(Link *l, const void *p, int n, volatile int *cancel, int ms) {
    const unsigned char *c = (const unsigned char *)p;
    Tls *t = (Tls *)l->tls;
    while (n > 0) {
        int r = t ? mbedtls_ssl_write(&t->ssl, c, n) : sk_send(l->s, c, n), again = t ? r == MBEDTLS_ERR_SSL_WANT_READ || r == MBEDTLS_ERR_SSL_WANT_WRITE : r == LK_AGAIN;
        if (r > 0) { c += r; n -= r; continue; }
        if (!again) return LK_ERR;
        if ((r = t ? wait_for(l->s, r, ms, cancel) : sk_wait(l->s, 1, ms, cancel)) != 1) return r;
    }
    return 0;
}

int link_recv(Link *l, void *p, int cap, volatile int *cancel, int ms) {
    Tls *t = (Tls *)l->tls;
    for (;;) {
        int r = t ? mbedtls_ssl_read(&t->ssl, (unsigned char *)p, cap) : sk_recv(l->s, p, cap);
        if (r > 0) return r;
        if (t ? r == MBEDTLS_ERR_SSL_PEER_CLOSE_NOTIFY || r == MBEDTLS_ERR_SSL_CONN_EOF || r == 0 : r == 0) return 0;
        if (t ? r != MBEDTLS_ERR_SSL_WANT_READ && r != MBEDTLS_ERR_SSL_WANT_WRITE : r != LK_AGAIN) return LK_ERR;
        if ((r = t ? wait_for(l->s, r, ms, cancel) : sk_wait(l->s, 0, ms, cancel)) != 1) return r;
    }
}

void link_close(Link *l) {
    Tls *t = (Tls *)l->tls;
    if (t) { mbedtls_ssl_close_notify(&t->ssl); drop(t); }
    if (l->s >= 0) sk_close(l->s);
    l->tls = NULL;
    l->s = -1;
}
