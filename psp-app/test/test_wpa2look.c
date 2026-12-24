/* Unit test of src/wpa2look.h (is the WPA2 plugin active?) with a made-up copy of the Wi-Fi library in memory.
 * The 20 bytes below are typed from the plugin's own source (wpa2.c, rsn_info), not taken from wpa2look.h. */
#include <stdio.h>
#include <stdlib.h>
#include "../src/wpa2look.h"

static const unsigned char rsn_info[] = {0x01, 0x00, 0x00, 0x0f, 0xac, 0x04, 0x01, 0x00, 0x00, 0x0f, 0xac, 0x04, 0x01, 0x00, 0x00, 0x0f, 0xac, 0x02, 0x00, 0x00};
static int bad;
#define IS(what, got, want) do { int g_ = (got); printf("%s %s\n", g_ == (want) ? "OK  " : "FAIL", what); bad += g_ != (want); } while (0)

int main(void) {
    enum { SIZE = 0x15000, PAD = 0x20000 };
    uint8_t *mem = calloc(1, SIZE + 2 * PAD), *text = mem + PAD, *end = mem + SIZE + 2 * PAD;
    for (int i = 0; i < SIZE + 2 * PAD; i++) mem[i] = (uint8_t)(i * 31 + (i >> 7));
    IS("library as Sony made it: not loaded", w2_module(text, SIZE), 0);
    IS("found by one function only: not loaded", w2_scan(text + 0x2000, mem, end), 0);
    memcpy(text + 0x11DA8, rsn_info, 20);
    IS("library after the plugin patched it: loaded", w2_module(text, SIZE), 1);
    IS("found by one function only: loaded", w2_scan(text + 0x2000, mem, end), 1);
    IS("a library that is too short is never read past its end", w2_module(text, 0x11DB0), 0);
    text[0x11DA8 + 15] = 0;
    IS("one byte different: not loaded", w2_module(text, SIZE), 0);
    IS("the lookup table itself is not a match", w2_here(W2_INV), 0);
    IS("jump stub", (int)w2_stub_target(0x0A000400u | 0x08000000u, 0x08804000u), 0x08001000);
    IS("system call stub", (int)w2_stub_target(0x03E00008u, 0x08804000u), 0);
    IS("GAME.TXT, on", w2_enabled("ms0:/seplugins/other.prx 1\r\nms0:/seplugins/wpa2psp.prx 1\r\n"), 1);
    IS("GAME.TXT, off", w2_enabled("ms0:/seplugins/wpa2psp.prx 0\r\nms0:/seplugins/other.prx 1\r\n"), 0);
    IS("GAME.TXT, missing", w2_enabled("ms0:/seplugins/other.prx 1\r\n"), 0);
    free(mem);
    return bad;
}
