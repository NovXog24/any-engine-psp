/* Small shared helpers: strings, file names, wrapping, key repeat. */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "ui.h"

void str_copy(char *d, int n, const char *s) {
    if (n <= 0) return;
    int i = 0;
    if (s) for (; s[i] && i < n - 1; i++) d[i] = s[i];
    d[i] = 0;
}

void ascii_clean(char *d, int n, const char *s) {
    int o = 0;
    if (n <= 0) return;
    for (const unsigned char *p = (const unsigned char *)s; *p && o < n - 1; p++) {
        unsigned c = *p;
        if (c >= 0x80) {                       /* one '?' per UTF-8 sequence */
            if ((c & 0xC0) == 0x80) continue;  /* continuation byte */
            d[o++] = '?';
            continue;
        }
        if (c == '\t') c = ' ';
        if (c < 32 || c > 126) continue;
        d[o++] = (char)c;
    }
    d[o] = 0;
}

int ip_is_lan(const char *ip) {
    int a, b, c, d;
    char tail;
    if (!ip || sscanf(ip, "%d.%d.%d.%d%c", &a, &b, &c, &d, &tail) != 4) return 0;
    if (a < 0 || a > 255 || b < 0 || b > 255 || c < 0 || c > 255 || d < 0 || d > 255) return 0;
    return a == 10 || (a == 172 && b >= 16 && b <= 31) || (a == 192 && b == 168) || (a == 169 && b == 254) || a == 127;
}

void url_encode(char *d, int n, const char *s) {
    static const char *hx = "0123456789ABCDEF";
    int o = 0;
    for (const unsigned char *p = (const unsigned char *)s; *p && o < n - 4; p++) {
        unsigned c = *p;
        if ((c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') || (c >= '0' && c <= '9') || c == '-' || c == '_' || c == '.' || c == '~')
            d[o++] = (char)c;
        else { d[o++] = '%'; d[o++] = hx[c >> 4]; d[o++] = hx[c & 15]; }
    }
    d[o] = 0;
}

/* FAT-safe, ASCII-only file name part: keeps letters, digits, space and - _ . ( ) & ' , ! */
void safe_name(char *d, int n, const char *s) {
    char tmp[256];
    ascii_clean(tmp, sizeof tmp, s);
    int o = 0, sp = 1;
    for (const char *p = tmp; *p && o < n - 1; p++) {
        char c = *p;
        int ok = (c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') || (c >= '0' && c <= '9') ||
                 c == '-' || c == '_' || c == '.' || c == '(' || c == ')' || c == '&' || c == '\'' || c == ',' || c == '!';
        if (!ok) c = ' ';
        if (c == ' ') { if (sp) continue; sp = 1; }
        else sp = 0;
        d[o++] = c;
    }
    while (o > 0 && (d[o - 1] == ' ' || d[o - 1] == '.')) o--;   /* no trailing space / dot on FAT */
    d[o] = 0;
    while (d[0] == '.' || d[0] == ' ') memmove(d, d + 1, strlen(d));
}

/* mkdir -p for paths below the device root. Returns 1 if the final directory exists afterwards. */
int mkdirs(const char *path) {
    char p[320];
    str_copy(p, sizeof p, path);
    int L = (int)strlen(p);
    while (L > 0 && p[L - 1] == '/') p[--L] = 0;
    int start = (int)strlen(plat_root());
    if (strncmp(p, plat_root(), start)) start = 0;
    for (int i = start + 1; i < L; i++)
        if (p[i] == '/') { p[i] = 0; if (!plat_is_dir(p)) plat_mkdir(p); p[i] = '/'; }
    if (!plat_is_dir(p)) plat_mkdir(p);
    return plat_is_dir(p);
}

void fmt_time(char *d, int n, float sec) {
    if (sec < 0) sec = 0;
    int s = (int)sec;
    if (s >= 3600) snprintf(d, n, "%d:%02d:%02d", s / 3600, (s / 60) % 60, s % 60);
    else snprintf(d, n, "%d:%02d", s / 60, s % 60);
}

void fmt_size(char *d, int n, double b) {
    if (b < 1024) snprintf(d, n, "%d B", (int)b);
    else if (b < 1024 * 1024) snprintf(d, n, "%d KB", (int)(b / 1024 + 0.5));
    else snprintf(d, n, "%.1f MB", b / (1024.0 * 1024.0));
}

/* Word wrap s[0..len) to width w. Hard breaks at '\n'. Returns the line count (<= max). */
int text_wrap(const Font *f, const char *s, int len, float w, int *starts, int *lens, int max) {
    int nl = 0, i = 0;
    while (i < len && nl < max) {
        int st = i, best = -1;
        float acc = 0;
        while (i < len && s[i] != '\n') {
            int gi = (unsigned char)s[i] - 32;
            if (gi < 0 || gi >= 95) gi = '?' - 32;
            if (acc + f->g[gi].adv > w && i > st) break;
            acc += f->g[gi].adv;
            if (s[i] == ' ') best = i;
            i++;
        }
        if (i >= len || s[i] == '\n') {
            starts[nl] = st; lens[nl] = i - st; nl++;
            if (i < len) i++;          /* eat the newline */
            if (i >= len && s[len - 1] == '\n' && nl < max) { starts[nl] = len; lens[nl] = 0; nl++; }
            continue;
        }
        if (best > st) { starts[nl] = st; lens[nl] = best - st; nl++; i = best + 1; }
        else { starts[nl] = st; lens[nl] = i - st; nl++; }   /* one long word: hard cut */
    }
    if (len == 0 && max > 0) { starts[0] = 0; lens[0] = 0; nl = 1; }
    return nl;
}

const char *next_line(const char *s, char *out, int n) {
    if (!s || !*s) { if (n > 0) out[0] = 0; return NULL; }
    int i = 0, o = 0;
    while (s[i] && s[i] != '\n') { if (o < n - 1) out[o++] = s[i]; i++; }
    if (o > 0 && out[o - 1] == '\r') o--;
    out[o] = 0;
    return s[i] ? s + i + 1 : s + i;
}

uint32_t hash_str(const char *s) {
    uint32_t h = 2166136261u;
    for (; *s; s++) { h ^= (unsigned char)*s; h *= 16777619u; }
    return h;
}

int key_repeat(Repeat *r, Input *in, uint32_t neg, uint32_t pos, float delay, float rate) {
    if (in->pressed & neg) { r->t = delay; return -1; }
    if (in->pressed & pos) { r->t = delay; return 1; }
    if (in->held & (neg | pos)) {
        r->t -= in->dt;
        if (r->t <= 0) { r->t += rate; if (r->t < 0) r->t = rate; return (in->held & neg) ? -1 : 1; }
    }
    return 0;
}
