/* Platform layer: PSP (plat_psp.c) or host test harness (host/host.c). */
#pragma once
#include <stdint.h>

/* button bits match pspctrl.h so the PSP layer passes them straight through */
#define B_SELECT   0x000001
#define B_START    0x000008
#define B_UP       0x000010
#define B_RIGHT    0x000020
#define B_DOWN     0x000040
#define B_LEFT     0x000080
#define B_LTRIGGER 0x000100
#define B_RTRIGGER 0x000200
#define B_TRIANGLE 0x001000
#define B_CIRCLE   0x002000
#define B_CROSS    0x004000
#define B_SQUARE   0x008000

const char *plat_base(void);              /* folder holding EBOOT.PBP, ends with '/' */
int plat_mkdir(const char *path);
void plat_clock(int *hour, int *minute);
int plat_battery(int *charging);          /* percent, or -1 when unknown */
int plat_wlan_saves(void);                /* the PSP's own setting "WLAN Power Save" is on: slower Wi-Fi */

void plat_date(int *y, int *mo, int *d, int *h, int *mi, int *s);
typedef void (*ListCb)(const char *name, void *user);
int plat_list(const char *dir, ListCb cb, void *user);   /* files only */

/* ---- v4 ---- */
const char *plat_root(void);              /* device root holding PSP/ and MUSIC/, e.g. "ms0:/" (ends with '/') */
int plat_list_dirs(const char *dir, ListCb cb, void *user); /* sub-directories only (no . / ..) */
long plat_file_size(const char *path);    /* -1 when missing */
int plat_is_dir(const char *path);
int plat_rename(const char *from, const char *to);       /* 0 ok; replaces an existing `to` */
int plat_rmdir(const char *path);         /* 0 ok (directory must be empty) */
uint32_t plat_ms(void);                   /* monotonic milliseconds (wraps after 49 days) */
void plat_sleep_ms(int ms);               /* worker threads only - never the frame loop */
enum { PRIO_AUDIO, PRIO_NET, PRIO_DECODE, PRIO_WORKER };
int plat_thread(const char *name, int (*fn)(void *), void *arg, int stack_kb, int prio); /* 0 ok */
void plat_lock(void);                     /* one lock for all the small things two threads share: a few lines, no waiting inside */
void plat_unlock(void);
void plat_cpu_fast(int on);               /* 333 MHz while the remote-browser decodes frames, else 222 MHz */
void plat_quit(void);                     /* leave the program, as HOME > exit does */
void plat_memory(int *used_kb, int *free_kb, int *piece_kb, unsigned *err);   /* heap in use; free outside it: all, largest piece; the last thread that did not start */
long plat_free_kb(void);                  /* free space on the memory stick in KB, -1 when unknown */

/* app entry points, called by the platform main loop. ax/ay: analog stick -1..1 */
void app_init(void);
void app_frame(float dt, uint32_t buttons, float ax, float ay);
int app_test_idle(void);                  /* host harness: no user-visible network/decode work pending */
void app_exit(void);                      /* HOME > exit: stop audio, drop Wi-Fi */
