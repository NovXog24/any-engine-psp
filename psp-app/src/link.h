/* The connection to the Toughbook: TLS 1.2 with a secret both sides already have (PSK-CHACHA20-POLY1305), no
 * certificate, no account, nothing outside the house. link.c is the same on the PSP and on the test computer; the
 * plain sockets under it (sk_*) are in net_psp.c and net_host.c. One Link belongs to one thread. */
#pragma once

enum { LK_ERR = -1, LK_TIMEOUT = -2, LK_CANCEL = -3, LK_AGAIN = -4 };
#define SK_CONNECT_MS 6000

/* id "pair": key is the typed pairing key, "psp-...": key is that device's own 64 hex digits, "": not protected */
typedef struct { char id[24], key[68]; } LinkId;
typedef struct { int s; void *tls; } Link;
#define LINK_CLOSED {-1, 0}

/* 0, or -1 and *err: "connect failed", "connect timeout", "no wifi", "cancelled", "key refused", "relay too old" */
int link_open(Link *l, const char *host, int port, const LinkId *who, volatile int *cancel, const char **err);
int link_send(Link *l, const void *p, int n, volatile int *cancel, int ms);    /* 0 all of it, or LK_* */
int link_recv(Link *l, void *p, int cap, volatile int *cancel, int ms);        /* > 0 bytes, 0 closed, or LK_* */
void link_close(Link *l);

/* the platform's sockets, all non-blocking */
int sk_connect(const char *host, int port, volatile int *cancel, const char **err);
int sk_wait(int s, int wr, int ms, volatile int *cancel);   /* 1 ready, or LK_* */
int sk_send(int s, const void *p, int n);                   /* bytes taken, or LK_* */
int sk_recv(int s, void *p, int n);                         /* bytes, 0 closed, or LK_* */
void sk_close(int s);
void sk_noise(unsigned char *o, int n);
