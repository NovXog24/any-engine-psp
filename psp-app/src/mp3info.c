/* MP3 tag / header parsing (see mp3info.h). */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "mp3info.h"

static const short BR1[16] = {0, 32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320, 0};
static const short BR2[16] = {0, 8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160, 0};
static const int SR[3][3] = {{44100, 48000, 32000}, {22050, 24000, 16000}, {11025, 12000, 8000}};

int mp3_header(const unsigned char *h, int *version, int *bitrate, int *samplerate, int *channels, int *frame_len, int *spf) {
    if (h[0] != 0xFF || (h[1] & 0xE0) != 0xE0) return 0;
    int vb = (h[1] >> 3) & 3, layer = (h[1] >> 1) & 3;
    if (vb == 1 || layer != 1) return 0;                 /* reserved version / not layer III */
    int bi = h[2] >> 4, si = (h[2] >> 2) & 3, pad = (h[2] >> 1) & 1;
    if (bi == 0 || bi == 15 || si == 3) return 0;        /* free format / bad */
    int ver = vb == 3 ? 1 : vb == 2 ? 2 : 3;
    int br = ver == 1 ? BR1[bi] : BR2[bi];
    int sr = SR[ver - 1][si];
    int fl = ver == 1 ? 144000 * br / sr + pad : 72000 * br / sr + pad;
    if (version) *version = ver;
    if (bitrate) *bitrate = br;
    if (samplerate) *samplerate = sr;
    if (channels) *channels = (h[3] >> 6) == 3 ? 1 : 2;
    if (frame_len) *frame_len = fl;
    if (spf) *spf = ver == 1 ? 1152 : 576;
    return fl > 4;
}

int mp3_find_sync(const unsigned char *b, int n) {
    for (int i = 0; i + 4 <= n; i++) {
        int v, br, sr, ch, fl, spf;
        if (b[i] != 0xFF || !mp3_header(b + i, &v, &br, &sr, &ch, &fl, &spf)) continue;
        if (i + fl + 4 > n) return i;                    /* cannot confirm: accept */
        int v2, sr2, fl2;
        if (mp3_header(b + i + fl, &v2, NULL, &sr2, NULL, &fl2, NULL) && v2 == v && sr2 == sr) return i;
    }
    return -1;
}

static long syncsafe(const unsigned char *p) { return ((long)(p[0] & 127) << 21) | ((p[1] & 127) << 14) | ((p[2] & 127) << 7) | (p[3] & 127); }
static long be32(const unsigned char *p) { return ((long)p[0] << 24) | ((long)p[1] << 16) | (p[2] << 8) | p[3]; }

/* text frame -> printable ASCII (UTF-16 / UTF-8 / Latin-1 reduced to ASCII, others '?') */
static void id3_text(const unsigned char *p, long n, char *out, int cap) {
    int o = 0;
    if (n < 1) { out[0] = 0; return; }
    int enc = p[0];
    p++; n--;
    if (enc == 1 || enc == 2) {
        int be = enc == 2;
        long i = 0;
        if (enc == 1 && n >= 2) {
            if (p[0] == 0xFE && p[1] == 0xFF) { be = 1; i = 2; }
            else if (p[0] == 0xFF && p[1] == 0xFE) { be = 0; i = 2; }
        }
        for (; i + 1 < n && o < cap - 1; i += 2) {
            unsigned c = be ? (p[i] << 8) | p[i + 1] : (p[i + 1] << 8) | p[i];
            if (c == 0) break;
            if (c >= 0xD800 && c < 0xDC00) { i += 2; c = '?'; }    /* surrogate pair: one '?' */
            out[o++] = c >= 32 && c < 127 ? (char)c : '?';
        }
    } else {
        for (long i = 0; i < n && o < cap - 1; i++) {
            unsigned c = p[i];
            if (c == 0) break;
            if (enc == 3 && c >= 0x80) {                   /* UTF-8 sequence -> one '?' */
                while (i + 1 < n && (p[i + 1] & 0xC0) == 0x80) i++;
                c = '?';
            }
            out[o++] = c >= 32 && c < 127 ? (char)c : '?';
        }
    }
    while (o > 0 && out[o - 1] == ' ') o--;
    out[o] = 0;
}

static void parse_id3v2(FILE *f, Mp3Info *mi) {
    unsigned char h[10];
    if (fseek(f, 0, SEEK_SET) || fread(h, 1, 10, f) != 10 || memcmp(h, "ID3", 3)) return;
    int ver = h[3], flags = h[5];
    long tag = syncsafe(h + 6);
    mi->data_start = 10 + tag + ((flags & 0x10) ? 10 : 0);      /* footer present */
    if (ver < 2 || ver > 4 || (flags & 0x80) || tag <= 0 || tag > 8 * 1024 * 1024) return;   /* unsynchronised: skip */
    long pos = 10, end = 10 + tag;
    if (flags & 0x40) {                                    /* extended header */
        unsigned char e[4];
        if (fread(e, 1, 4, f) != 4) return;
        pos += ver == 4 ? syncsafe(e) : be32(e) + 4;
    }
    int hs = ver == 2 ? 6 : 10;
    while (pos + hs <= end) {
        unsigned char fh[10];
        if (fseek(f, pos, SEEK_SET) || fread(fh, 1, hs, f) != (size_t)hs) break;
        if (fh[0] == 0) break;                             /* padding */
        char id[5] = {0};
        long sz;
        if (ver == 2) { memcpy(id, fh, 3); sz = ((long)fh[3] << 16) | (fh[4] << 8) | fh[5]; }
        else { memcpy(id, fh, 4); sz = ver == 4 ? syncsafe(fh + 4) : be32(fh + 4); }
        long body = pos + hs;
        if (sz <= 0 || body + sz > end) break;
        int which = !strcmp(id, "TIT2") || !strcmp(id, "TT2") ? 1 : !strcmp(id, "TPE1") || !strcmp(id, "TP1") ? 2 :
                    !strcmp(id, "TALB") || !strcmp(id, "TAL") ? 3 : !strcmp(id, "APIC") || !strcmp(id, "PIC") ? 4 : 0;
        if (which >= 1 && which <= 3 && sz < 1024) {
            unsigned char tb[1024];
            if (fread(tb, 1, sz, f) == (size_t)sz)
                id3_text(tb, sz, which == 1 ? mi->title : which == 2 ? mi->artist : mi->album, 64);
        } else if (which == 4 && !mi->pic_len && sz > 16) {
            unsigned char pb[300];
            int n = sz < (long)sizeof pb ? (int)sz : (int)sizeof pb;
            if (fread(pb, 1, n, f) == (size_t)n) {
                int enc = pb[0], i = 1;
                if (ver == 2) i += 3;                       /* 3-char image format */
                else { while (i < n && pb[i]) i++; i++; }  /* MIME type */
                i++;                                        /* picture type */
                if (enc == 1 || enc == 2) { while (i + 1 < n && (pb[i] || pb[i + 1])) i += 2; i += 2; }
                else { while (i < n && pb[i]) i++; i++; }
                if (i < n) { mi->pic_off = body + i; mi->pic_len = sz - i; }
            }
        }
        pos = body + sz;
    }
}

static void parse_id3v1(FILE *f, Mp3Info *mi) {
    unsigned char t[128];
    if (mi->size < 256 || fseek(f, mi->size - 128, SEEK_SET) || fread(t, 1, 128, f) != 128 || memcmp(t, "TAG", 3)) return;
    mi->data_end = mi->size - 128;
    char tmp[31];
    unsigned char raw[31];
    const int OFF[3] = {3, 33, 63};
    char *dst[3] = {mi->title, mi->artist, mi->album};
    for (int k = 0; k < 3; k++) {
        if (dst[k][0]) continue;                           /* ID3v2 wins */
        raw[0] = 0;                                        /* fake "Latin-1" encoding byte */
        memcpy(raw + 1, t + OFF[k], 30);
        id3_text(raw, 31, tmp, sizeof tmp);
        strcpy(dst[k], tmp);
    }
}

int mp3_probe(const char *path, Mp3Info *mi) {
    memset(mi, 0, sizeof *mi);
    FILE *f = fopen(path, "rb");
    if (!f) return -1;
    if (fseek(f, 0, SEEK_END) == 0) mi->size = ftell(f);
    if (mi->size <= 0) { fclose(f); return -1; }
    mi->data_end = mi->size;
    parse_id3v2(f, mi);
    if (mi->data_start >= mi->size) mi->data_start = 0;
    parse_id3v1(f, mi);
    /* first frame */
    enum { SCAN = 16384 };
    unsigned char *b = (unsigned char *)malloc(SCAN);
    int rc = -1;
    if (b && fseek(f, mi->data_start, SEEK_SET) == 0) {
        int n = (int)fread(b, 1, SCAN, f);
        int at = mp3_find_sync(b, n);
        if (at >= 0) {
            int fl;
            mp3_header(b + at, &mi->version, &mi->bitrate, &mi->samplerate, &mi->channels, &fl, &mi->spf);
            mi->first_frame = mi->data_start + at;
            rc = 0;
            /* Xing / Info: after the side information */
            int side = mi->version == 1 ? (mi->channels == 2 ? 32 : 17) : (mi->channels == 2 ? 17 : 9);
            const unsigned char *x = b + at + 4 + side;
            long frames = 0;
            if (at + 4 + side + 120 + 8 <= n && (!memcmp(x, "Xing", 4) || !memcmp(x, "Info", 4))) {
                long fl2 = be32(x + 4), bytes = 0;
                const unsigned char *q = x + 8;
                if (fl2 & 1) { frames = be32(q); q += 4; }
                if (fl2 & 2) { bytes = be32(q); q += 4; }
                if (fl2 & 4) { memcpy(mi->toc, q, 100); mi->has_toc = 1; }
                mi->vbr = !memcmp(x, "Xing", 4);
                mi->first_frame += fl;                     /* the tag frame holds no audio */
                (void)bytes;
            } else if (at + 4 + 32 + 26 <= n && !memcmp(b + at + 36, "VBRI", 4)) {
                frames = be32(b + at + 36 + 14);
                mi->vbr = 1;
                mi->first_frame += fl;
            }
            if (frames > 0 && mi->samplerate > 0) mi->duration = (float)frames * mi->spf / mi->samplerate;
            else if (mi->bitrate > 0) mi->duration = (float)(mi->data_end - mi->first_frame) * 8.0f / (mi->bitrate * 1000.0f);
        }
    }
    free(b);
    fclose(f);
    return rc;
}

long mp3_seek_offset(const Mp3Info *mi, float sec) {
    if (sec <= 0 || mi->duration <= 0) return mi->first_frame;
    float frac = sec / mi->duration;
    if (frac > 0.995f) frac = 0.995f;
    long span = mi->data_end - mi->first_frame;
    if (mi->vbr && mi->has_toc) {                         /* Xing table: percent -> byte fraction /256 */
        float pct = frac * 100;
        int a = (int)pct;
        if (a > 99) a = 99;
        float fa = mi->toc[a], fb = a < 99 ? mi->toc[a + 1] : 256;
        float fx = fa + (fb - fa) * (pct - a);
        return mi->first_frame + (long)(span * (fx / 256.0f));
    }
    return mi->first_frame + (long)(span * frac);
}
