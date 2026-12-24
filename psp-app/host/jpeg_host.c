/* PC stand-in for the PSP's picture chip. AE_CHIP: unset = there is none; 512 or 480 = it works and writes rows of that
 * length; "bad" = it answers rubbish; "512s" = only for pictures that are not 272 high. */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <turbojpeg.h>
#include "../src/stream.h"

static int row, strips = 1;
int chip_open(void) {
    const char *e = getenv("AE_CHIP");
    if (!e) return -1;
    row = !strcmp(e, "bad") ? 1 : atoi(e);
    strips = !strchr(e, 's');
    return 0;
}
int chip_decode(unsigned char *jpeg, int len, uint32_t *dst, int lines) {
    static tjhandle h;
    int w, hh, sub, cs;
    if (!h) h = tjInitDecompress();
    if (tjDecompressHeader3(h, jpeg, len, &w, &hh, &sub, &cs) || w != 480 || hh != lines || sub != TJSAMP_420) return 0;
    if (row == 1 || (!strips && lines != 272)) { memset(dst, 0x5A, 480 * lines * 4); return 1; }
    int r = tjDecompress2(h, jpeg, len, (unsigned char *)dst, 480, row * 4, lines, TJPF_RGBA, TJFLAG_FASTDCT);
    for (int i = 0; i < row * lines; i++) dst[i] &= 0x00FFFFFF;      /* the chip leaves the fourth byte empty */
    return r == 0;
}
