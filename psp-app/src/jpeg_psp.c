/* The PSP's picture chip: sceJpeg decodes baseline 4:2:0 JPEG on the media engine while the CPU goes on with
 * something else. stream.c decides when it can be trusted. */
#include <pspkernel.h>
#include <psputility.h>
#include <pspjpeg.h>
#include <stdint.h>
#include "stream.h"

int chip_open(void) {
    int r = sceUtilityLoadModule(PSP_MODULE_AV_AVCODEC);
    if (r < 0 && r != (int)0x80020139 && r != (int)0x80111102) return -1;       /* the two mean: already loaded */
    if (sceJpegInitMJpeg() < 0) return -1;
    if (sceJpegCreateMJpeg(480, 272) < 0) { sceJpegFinishMJpeg(); return -1; }
    return 1;
}

int chip_decode(unsigned char *jpeg, int len, uint32_t *dst, int lines) {
    sceKernelDcacheWritebackInvalidateAll();     /* 16 KB: cheaper than walking a megabyte */
    int r = sceJpegDecodeMJpeg(jpeg, len, (u8 *)dst, 0);
    sceKernelDcacheInvalidateRange(dst, 512 * lines * 4);
    return r >= 0;
}
