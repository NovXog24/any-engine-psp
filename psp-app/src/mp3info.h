/* MP3 file inspection: ID3v2 / ID3v1 tags, the embedded picture's location, the first frame header,
 * the duration (Xing / Info / VBRI header, else CBR estimate) and byte offsets for seeking.
 * Pure C, used by the music library scan (JQ_IO worker) and by the PSP player thread. */
#pragma once

typedef struct {
    char title[64], artist[64], album[64];      /* printable ASCII, "" when absent */
    long size;                                  /* file size */
    long data_start, data_end;                  /* audio frames: after ID3v2, before ID3v1 */
    long first_frame;                           /* first valid frame header (>= data_start) */
    int version;                                /* 1 = MPEG-1, 2 = MPEG-2, 3 = MPEG-2.5 */
    int bitrate, samplerate, channels, spf;     /* kbit/s of the first frame, Hz, 1/2, samples per frame */
    float duration;                             /* seconds, 0 when unknown */
    int vbr;                                    /* Xing/VBRI header seen */
    unsigned char toc[100];                     /* Xing seek table (vbr && has_toc) */
    int has_toc;
    long pic_off, pic_len;                      /* embedded APIC/PIC image bytes, pic_len 0 = none */
} Mp3Info;

/* returns 0 when the file holds at least one MPEG audio layer III frame */
int mp3_probe(const char *path, Mp3Info *mi);
/* parse a 4-byte frame header; 0 = not a layer III header */
int mp3_header(const unsigned char *h, int *version, int *bitrate, int *samplerate, int *channels, int *frame_len, int *spf);
/* first offset in b[0..n) where two consecutive valid frames start (or one that reaches the end) */
int mp3_find_sync(const unsigned char *b, int n);
/* file offset to start reading for a position in seconds (aligned to a frame later by the caller) */
long mp3_seek_offset(const Mp3Info *mi, float sec);
