/* config.txt when the power goes, the card is full or cannot rename: the pairing key and every other line must survive.
 * The app's real load_config() and config_save() run (app.c is taken in whole) on a card like the PSP's: rename never
 * replaces, bytes are written one at a time, and the power goes at step `cut`. test/units.sh links it with --wrap and runs it
 * for the three kinds of card:  test_card 0 | 1 | 2 */
#undef main
#include <stdio.h>
#include <unistd.h>
#include <sys/stat.h>
#include <sys/wait.h>
#include "../src/app.c"

static enum { RENAMES, BARE_NAME, NO_RENAME } card;    /* the card renames; only with the bare new name; not at all */
static long cut, step;                                 /* -1: the power stays */
static int late, full, coarse;                         /* late: the size is written at the close; full: bytes that still fit, -1 all; coarse: only at line ends */
static int locked;                                     /* config.txt is write-protected */
static char place[200], C_[2][256];                    /* config.txt, config.txt.tmp */
static FILE *wf; static char wb[2000]; static int wn;
FILE *__real_fopen(const char *, const char *); size_t __real_fwrite(const void *, size_t, size_t, FILE *);
int __real_fclose(FILE *), __real_remove(const char *), __real_rename(const char *, const char *);
static int no(const char *p) { return locked && !strcmp(p, C_[0]) && !access(p, F_OK); }
static void tick(void) { if (cut >= 0 && step++ == cut) _exit(77); }
FILE *__wrap_fopen(const char *p, const char *m) {
    if (*m != 'w') return __real_fopen(p, m);
    if (no(p)) return NULL;
    tick();
    if ((wf = __real_fopen(p, m))) setbuf(wf, NULL);
    wn = 0;
    return wf;
}
size_t __wrap_fwrite(const void *b, size_t s, size_t n, FILE *f) {
    const char *c = b;
    if (f != wf) return __real_fwrite(b, s, n, f);
    for (size_t i = 0; i < n * s; i++) {
        if (full >= 0 && (int)i >= full) return i / s;
        if (!coarse || c[i] == '\n') tick();
        if (late) wb[wn++] = c[i]; else fputc(c[i], f);
    }
    return n;
}
int __wrap_fclose(FILE *f) {
    if (f != wf) return __real_fclose(f);
    tick();
    if (wn) __real_fwrite(wb, 1, wn, f);
    wf = NULL; wn = 0;
    return __real_fclose(f) || full >= 0 ? -1 : 0;
}
int __wrap_remove(const char *p) { if (no(p) || access(p, F_OK)) return -1; tick(); return __real_remove(p); }
static int ren(const char *a, const char *b, int bare) {
    if (card == NO_RENAME || (card == BARE_NAME && !bare) || access(a, F_OK) || !access(b, F_OK)) return -1;
    tick();
    return __real_rename(a, b);
}
int __wrap_rename(const char *a, const char *b) { return ren(a, b, 0); }
int __wrap_plat_rename(const char *a, const char *b) { __wrap_remove(b); return ren(a, b, 0) && ren(a, b, 1) ? -1 : 0; }    /* as in plat_psp.c */

static void put(int i, const char *t) { if (!t) { __real_remove(C_[i]); return; } FILE *f = __real_fopen(C_[i], "wb"); __real_fwrite(t, 1, strlen(t), f); __real_fclose(f); }
static char *get(int i) { FILE *f = __real_fopen(C_[i], "rb"); char *b; if (!f) return NULL; b = calloc(1, 3000); if (!fread(b, 1, 2999, f)) b[0] = 0; __real_fclose(f); return b; }

/* one start of the app, then 1 the volume, 2 a network chosen in Find Wi-Fi, 3 that network used: the last line comes and goes */
enum { START_, VOLUME_, FOUND, USED };
static int run(int what, long at) {                    /* 0 done and everything there, 77 the power went, else what is lost */
    int st;
    fflush(stdout);
    if (!fork()) {
        cut = at; step = 0;
        str_copy(p_config, sizeof p_config, C_[0]);
        int first = load_config();
        int lost = strcmp(CFG.relay_key, "PSPRELAY27") ? 1 : strcmp(CFG.relay_ip, "192.168.1.50") || CFG.relay_port != 8765 ? 2 :
                   strcmp(CFG.wifi_profile, "HOME NET") ? 3 : !cfg_raw || !strstr(cfg_raw, "my_own_line=keep me") ? 4 : 0;
        if (first) config_save();
        if (what == VOLUME_) CFG.volume = (CFG.volume + 1) % 10;
        if (what == FOUND) strcpy(CFG.wifi_next, "NEW NET");
        if (what == USED) CFG.wifi_next[0] = 0;
        if (what) config_save();
        _exit(lost);
    }
    wait(&st);
    return WIFEXITED(st) ? WEXITSTATUS(st) : 9;
}

static int cases, bad;
static void look(int file, int what, long a, long b) {     /* the next start, a change, and the start after that */
    static const char *const LOST[] = {"", "the pairing key", "the address", "the Wi-Fi name", "an own line"};
    int r[3];
    long f = full;
    full = -1;
    cases++;
    for (int i = 0; i < 3; i++) r[i] = run(i == 1 ? VOLUME_ : START_, -1);
    for (int i = 0; i < 3; i++) if (r[i] && bad++ < 8) printf("LOST %s: card %d, file %d, change %d, power lost at step %ld, then at %ld, room %ld, size late %d\n", LOST[r[i] < 5 ? r[i] : 0], card, file, what, a, b, f, late);
    full = f;
}

int main(int ac, char **av) {
#define KEEP_ "relay_ip=192.168.1.50\nrelay_port=8765\nrelay_key=PSPRELAY27\nwifi_profile=HOME NET\nwifi=off\nsound=1\nvolume=3\nmy_own_line=keep me\n"
    static const char *const FILE_[3] = {"theme=2\n" KEEP_, "theme=1\r\nlook=WHITE SHARDS\r\n" KEEP_, "theme=1\nlook=FOLDWORK\nlook_seen=FOLDWORK\n" KEEP_ "wifi_next=NEW NET\n"};    /* v4, 5.1, 5.2 */
    static const int ROOM[] = {0, 90, 170};
    card = ac > 1 ? atoi(av[1]) : NO_RENAME;
    snprintf(place, sizeof place, "/dev/shm/ae_card%d", (int)getpid());
    mkdir(place, 0777);
    for (int i = 0; i < 2; i++) snprintf(C_[i], sizeof C_[i], "%s/config.txt%s", place, i ? ".tmp" : "");
    full = -1;
    for (int f = 0; f < 3; f++) for (int what = VOLUME_; what <= USED; what++) {
        for (late = coarse = 0; late < 2; late++, coarse = 1) for (long a = 0;; a++) {   /* once, at every byte */
            put(0, FILE_[f]); put(1, NULL);
            int r = run(what, a);
            look(f, what, a, -1);
            if (r != 77) break;
        }
        late = 0;
        for (long a = 0; f == what - 1; a++) {                                        /* and then again, or no room */
            put(0, FILE_[f]); put(1, NULL);
            int r = run(what, a);
            char *s[2] = {get(0), get(1)};
            for (long b = 0;; b++) {
                put(0, s[0]); put(1, s[1]);
                int q = run(what == USED ? FOUND : USED, b);
                look(f, what, a, b);
                if (q != 77) break;
            }
            for (int i = 0; i < 3; i++) {
                put(0, s[0]); put(1, s[1]);
                full = ROOM[i];
                run(VOLUME_, -1); run(VOLUME_, -1);
                look(f, what, a, -1);
                full = -1;
            }
            free(s[0]); free(s[1]);
            if (r != 77) break;
        }
    }
    for (int f = 0; f < 3; f++) for (int n = 0; n <= (int)strlen(FILE_[f]); n++) {    /* config.txt cut anywhere beside a whole .tmp */
        char t[400];
        snprintf(t, n + 1, "%s", FILE_[f]);
        put(0, t); put(1, FILE_[f]);
        look(f, 0, n, -1);
        coarse = 1;
        for (long b = 0; n % 10 == 0; b++) {                                          /* and write-protected, and the power goes in the next save */
            put(0, t); put(1, FILE_[f]);
            locked = 1;
            int q = run(VOLUME_, b);
            locked = 0;
            look(f, VOLUME_, n, b);
            if (q != 77) break;
        }
        coarse = 0;
    }
    put(0, NULL); put(1, NULL); rmdir(place);
    printf("%s config.txt after power cuts and with no room, %s: %d cases, something lost in %d\n", bad ? "FAIL" : "OK  ",
           card == RENAMES ? "a card that renames" : card == BARE_NAME ? "a card that wants the bare name" : "a card that cannot rename", cases, bad);
    return bad != 0;
}
