/* Is the wpa2psp plugin active? Looked up in memory, without any firmware call.
 *
 * The PSP's own Wi-Fi library (sceNetApctl_Library) knows only WEP and WPA. The wpa2psp plugin, which only
 * runs after LME Launcher was started, rewrites that library while it loads: it stores a 20-byte WPA2
 * description at text + 0x11DA8 and swaps a handful of instructions. The library sits in user memory, so a
 * normal program may read those bytes. If they are there, WPA2 works in this very session; if the library
 * is loaded and they are not, it does not. (Offsets: wpa2.c of github.com/Kethen/wpa2psp, firmware 6.61.) */
#pragma once
#include <stdint.h>
#include <string.h>

#define W2_RSN 0x11DA8                 /* the WPA2 description */
#define W2_END 0x11DBC

/* the 20 bytes, stored inverted so that a memory scan can never find this table itself */
static const uint8_t W2_INV[20] = {0xFE, 0xFF, 0xFF, 0xF0, 0x53, 0xFB, 0xFE, 0xFF, 0xFF, 0xF0,
                                   0x53, 0xFB, 0xFE, 0xFF, 0xFF, 0xF0, 0x53, 0xFD, 0xFF, 0xFF};

static int w2_here(const uint8_t *p) {
    for (int i = 0; i < 20; i++) if (p[i] != (uint8_t)~W2_INV[i]) return 0;
    return 1;
}
/* the library's start and size are known: 1 patched, 0 not */
static int w2_module(const uint8_t *text, uint32_t size) { return size >= W2_END && w2_here(text + W2_RSN); }

/* only the address of one of its functions is known: look around it, inside [lo, hi) */
static int w2_scan(const uint8_t *fn, const uint8_t *lo, const uint8_t *hi) {
    const uint8_t *a = fn - lo > 0x14000 ? fn - 0x14000 : lo, *b = hi - fn > 0x14000 ? fn + 0x14000 : hi;
    a = (const uint8_t *)(((uintptr_t)a + 3) & ~(uintptr_t)3);
    for (; a + 20 <= b; a += 4) if (w2_here(a)) return 1;
    return 0;
}
/* where an import stub ("j target") jumps to; 0 when it is a system call or was never linked */
static uint32_t w2_stub_target(uint32_t w0, uint32_t pc) { return (w0 >> 26) == 2 ? (pc & 0xF0000000u) | ((w0 & 0x03FFFFFFu) << 2) : 0; }

/* seplugins/GAME.TXT: is there a line "...wpa2psp.prx 1"? */
static int w2_enabled(const char *txt) {
    for (const char *p = txt; (p = strstr(p, "wpa2psp.prx")) != NULL; ) {
        p += 11;
        while (*p == ' ' || *p == '\t') p++;
        if (*p == '1') return 1;
    }
    return 0;
}
