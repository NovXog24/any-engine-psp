/* PSP entry point. Plain user-mode homebrew: no kernel calls, no plugins.
 * Wi-Fi is used only through net_psp.c (relay.c decides when); audio through audio_psp.c. */
#include <pspkernel.h>
#include <pspctrl.h>
#include <psppower.h>
#include <psputility.h>
#include <psputility_sysparam.h>
#include <psprtc.h>
#include <pspiofilemgr.h>
#include <string.h>
#include <stdio.h>
#include <math.h>
#include <malloc.h>
#include "plat.h"
#include "gfx.h"

PSP_MODULE_INFO("ANY_ENGINE", 0, 6, 2);
PSP_MAIN_THREAD_ATTR(THREAD_ATTR_USER | THREAD_ATTR_VFPU);
/* All user RAM except 6 MB. What is left outside the heap holds the net modules + the sceNet pool, the AV codec
 * modules and the stacks of the worker threads (net, audio, sfx, jobs, pictures). The app needs < 12 MB of heap.
 * A negative PSP_HEAP_SIZE_KB only means "all but the threshold" to this C library, and its own threshold is 512 KB:
 * up to version 6.0 the picture thread found no memory for its stack on a real PSP. */
PSP_HEAP_SIZE_KB(-1);
PSP_HEAP_THRESHOLD_SIZE_KB(6144);

static volatile int running = 1;
static char base[256] = "ms0:/PSP/GAME/ANY_ENGINE/";
static char root[16] = "ms0:/";

static int exit_cb(int a, int b, void *c) { (void)a; (void)b; (void)c; running = 0; return 0; }
static int cb_thread(SceSize args, void *argp) {
    (void)args; (void)argp;
    int cb = sceKernelCreateCallback("ExitCallback", exit_cb, NULL);
    sceKernelRegisterExitCallback(cb);
    sceKernelSleepThreadCB();
    return 0;
}

const char *plat_base(void) { return base; }
const char *plat_root(void) { return root; }
int plat_mkdir(const char *p) { return sceIoMkdir(p, 0777); }

void plat_clock(int *h, int *m) {
    ScePspDateTime t;
    if (sceRtcGetCurrentClockLocalTime(&t) == 0) { *h = t.hour; *m = t.minute; }
    else { *h = 0; *m = 0; }
}

int plat_wlan_saves(void) { int v = 0; return sceUtilityGetSystemParamInt(PSP_SYSTEMPARAM_ID_INT_WLAN_POWERSAVE, &v) >= 0 && v == PSP_SYSTEMPARAM_WLAN_POWERSAVE_ON; }
int plat_battery(int *charging) {
    *charging = scePowerIsBatteryCharging() == 1;
    if (!scePowerIsBatteryExist()) return -1;
    int p = scePowerGetBatteryLifePercent();
    return p < 0 ? -1 : p;
}

void plat_date(int *y, int *mo, int *d, int *h, int *mi, int *s) {
    ScePspDateTime t;
    if (sceRtcGetCurrentClockLocalTime(&t) == 0) { *y = t.year; *mo = t.month; *d = t.day; *h = t.hour; *mi = t.minute; *s = t.second; }
    else { *y = 2000; *mo = *d = 1; *h = *mi = *s = 0; }
}

static int list_any(const char *dir, ListCb cb, void *user, int want_dirs) {
    SceUID d = sceIoDopen(dir);
    if (d < 0) return 0;
    SceIoDirent e;
    int n = 0;
    memset(&e, 0, sizeof e);
    while (sceIoDread(d, &e) > 0) {
        int isdir = FIO_S_ISDIR(e.d_stat.st_mode);
        if (isdir == want_dirs && e.d_name[0] != '.') { cb(e.d_name, user); n++; }
        memset(&e, 0, sizeof e);
    }
    sceIoDclose(d);
    return n;
}
int plat_list(const char *dir, ListCb cb, void *user) { return list_any(dir, cb, user, 0); }
int plat_list_dirs(const char *dir, ListCb cb, void *user) { return list_any(dir, cb, user, 1); }

long plat_file_size(const char *path) {
    SceIoStat st;
    memset(&st, 0, sizeof st);
    if (sceIoGetstat(path, &st) < 0 || FIO_S_ISDIR(st.st_mode)) return -1;
    return (long)st.st_size;
}

int plat_is_dir(const char *path) {
    SceUID d = sceIoDopen(path);
    if (d < 0) return 0;
    sceIoDclose(d);
    return 1;
}

int plat_rename(const char *from, const char *to) {
    SceIoStat st;
    sceIoRemove(to);                                   /* sceIoRename does not overwrite */
    if (sceIoRename(from, to) >= 0 && sceIoGetstat(to, &st) >= 0) return 0;
    const char *b = strrchr(to, '/');                  /* some firmwares want the bare new name */
    if (b && sceIoRename(from, b + 1) >= 0 && sceIoGetstat(to, &st) >= 0) return 0;
    return -1;
}

int plat_rmdir(const char *path) { return sceIoRmdir(path) < 0 ? -1 : 0; }

/* free space: the memory-stick "get capacity" devctl (the argument is a pointer to the result) */
long plat_free_kb(void) {
    struct { uint32_t max_clusters, free_clusters, max_sectors, sector_size, sector_count; } d;
    memset(&d, 0, sizeof d);
    void *ptr = &d;
    char dev[8];
    int n = 0;
    while (root[n] && root[n] != ':' && n < 5) { dev[n] = root[n]; n++; }
    dev[n] = ':';
    dev[n + 1] = 0;
    if (sceIoDevctl(dev, 0x02425818, &ptr, sizeof ptr, NULL, 0) < 0) return -1;
    if (!d.sector_size || !d.sector_count) return -1;
    return (long)((uint64_t)d.free_clusters * d.sector_size * d.sector_count / 1024);
}

/* 333 MHz only while the remote browser streams frames (JPEG decoding); the default 222 MHz otherwise */
static int cpu_fast = -1;
void plat_cpu_fast(int on) {
    on = on != 0;
    if (on == cpu_fast) return;
    cpu_fast = on;
    if (on) scePowerSetClockFrequency(333, 333, 166);
    else scePowerSetClockFrequency(222, 222, 111);
}

uint32_t plat_ms(void) { return (uint32_t)(sceKernelGetSystemTimeWide() / 1000); }
void plat_sleep_ms(int ms) { sceKernelDelayThread(ms * 1000); }

static SceUID lock = -1;
void plat_lock(void) { sceKernelWaitSema(lock, 1, NULL); }
void plat_unlock(void) { sceKernelSignalSema(lock, 1); }

static int thread_err;
typedef struct { int (*fn)(void *); void *arg; } Tramp;
static int tramp_entry(SceSize args, void *argp) {
    (void)args;
    Tramp t = *(Tramp *)argp;   /* the kernel hands the thread its own copy of the start data */
    int r = t.fn(t.arg);
    sceKernelExitDeleteThread(r);
    return r;
}

int plat_thread(const char *name, int (*fn)(void *), void *arg, int stack_kb, int prio) {
    /* main thread runs at 0x20; the net worker at 0x28 */
    static const int P[] = {[PRIO_AUDIO] = 0x12, [PRIO_NET] = 0x28, [PRIO_DECODE] = 0x30, [PRIO_WORKER] = 0x32};
    int p = P[prio];
    SceUID th = sceKernelCreateThread(name, tramp_entry, p, stack_kb * 1024, PSP_THREAD_ATTR_USER, NULL);
    if (th < 0) { thread_err = th; return -1; }
    Tramp t = {fn, arg};
    int r = sceKernelStartThread(th, sizeof t, &t);
    if (r < 0) { thread_err = r; sceKernelDeleteThread(th); return -1; }
    return 0;
}

void plat_quit(void) { running = 0; }

/* for the report: heap in use, free outside the heap (all of it, the largest piece), the last thread that did not start */
void plat_memory(int *used_kb, int *free_kb, int *piece_kb, unsigned *err) {
    struct mallinfo m = mallinfo();
    *used_kb = (int)(m.uordblks / 1024);
    *free_kb = (int)(sceKernelTotalFreeMemSize() / 1024);
    *piece_kb = (int)(sceKernelMaxFreeMemSize() / 1024);
    *err = (unsigned)thread_err;
}

int main(int argc, char **argv) {
    /* run from wherever the EBOOT lives (ms0:, ef0:, renamed folder ...) */
    if (argc > 0 && argv[0]) {
        const char *s = strrchr(argv[0], '/');
        if (s && (size_t)(s - argv[0] + 1) < sizeof(base)) {
            memcpy(base, argv[0], s - argv[0] + 1);
            base[s - argv[0] + 1] = 0;
        }
    }
    const char *c = strstr(base, ":/");
    if (c && (size_t)(c - base + 2) < sizeof root) { memcpy(root, base, c - base + 2); root[c - base + 2] = 0; }

    lock = sceKernelCreateSema("ae_lock", 0, 1, 1, NULL);
    int th = sceKernelCreateThread("cb", cb_thread, 0x11, 0xFA0, 0, 0);
    if (th >= 0) sceKernelStartThread(th, 0, 0);

    sceCtrlSetSamplingCycle(0);
    sceCtrlSetSamplingMode(PSP_CTRL_MODE_ANALOG);
    gfx_init();
    app_init();

    SceInt64 last = sceKernelGetSystemTimeWide();
    while (running) {
        SceCtrlData pad;
        sceCtrlPeekBufferPositive(&pad, 1);
        SceInt64 now = sceKernelGetSystemTimeWide();
        float dt = (float)(now - last) / 1000000.0f;
        last = now;
        if (dt > 0.1f) dt = 0.1f;
        float ax = (pad.Lx - 128) / 127.0f, ay = (pad.Ly - 128) / 127.0f;
        float mag = sqrtf(ax * ax + ay * ay);
        if (mag < 0.22f) ax = ay = 0; /* deadzone against stick drift */
        app_frame(dt, pad.Buttons, ax > 1 ? 1 : ax, ay > 1 ? 1 : ay);
    }
    app_exit();
    sceKernelExitGame();
    return 0;
}
