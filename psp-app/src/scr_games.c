/* GAMES: the games that wait on the Toughbook ("GET", with 64x64 covers), what is installed on the card ("INSTALLED") and
 * websites with free ones ("ADD GAMES", sites.c): a game downloaded there in WEB is in "GET" at once. Installed games are
 * ( read from ms0:/PSP/GAME/<folder>/EBOOT.PBP: PARAM.SFO title + ICON0.PNG).
 *
 * Install = GET /get/manifest, validate it, then GET /get/file for every file into
 * ms0:/PSP/GAME/<FOLDER>/ (each file .part + rename by the net module). Rules enforced here:
 *  - FOLDER must match [A-Z0-9_-]{1,32} and may not be this app's own folder
 *  - every path is relative, ASCII, FAT-safe, with no "..", "." or empty segment and no leading '/'
 *  - an existing folder is only written after the user confirms the overwrite
 *  - nothing is ever written outside that folder; a cancelled or failed fresh install is rolled back
 * ms0:/ISO and ms0:/PSP/SAVEDATA are never opened. */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <ctype.h>
#include <strings.h>
#include "ui.h"
#include "relay.h"
#include "img.h"
#include "jobs.h"
#include "sites.h"
#include "update.h"

/* ------------------------------------------------------------------ catalog */
typedef struct { char id[40], title[64], author[48], cat[24], license[100]; int size_kb; } CatItem;
#define MAXCAT 200
static CatItem *CAT;
static int ncat, cat_state, cat_ticket;            /* 0 not loaded, 1 loading, 2 ok, -1 error */
static char cat_err[160];
static char cat_buf[24576];

/* game info for the selected catalog row */
static char info_buf[1024], info_for[40], info_title[64], info_disc[24], info_cat[24], info_ver[24];
static int info_ticket;
static float info_wait;

/* ------------------------------------------------------------------ installed */
typedef struct {
    char folder[40], title[64], disc[16], cat[8], ver[12];
    long size, icon_off, icon_len;
} Inst;
#define MAXINST 64
static Inst INST[MAXINST], SCAN[MAXINST];
static int ninst, nscan;
static volatile int scan_state;                    /* 0 idle, 1 running, 2 done (UI copies) */

/* ------------------------------------------------------------------ install */
enum { IS_IDLE, IS_MANIFEST, IS_CONFIRM, IS_FILES };
static struct {
    int state, ticket, nfiles, cur, fresh, ndirs, self, yes;      /* self: a new version of ANY ENGINE; yes: asked already (update.c) */
    char id[40], title[64], folder[40], dir[300];
    char (*path)[208];
    long *bytes;
    unsigned char *done;
    char dirs[48][300];
    long total, done_bytes;
} IN;
static char man_buf[16384], file_err[256], want_id[40];

/* a newer ANY ENGINE in the list: kept apart from the games, HOME offers it (update.c) */
static CatItem NEWER;
static int newer_no, self_state = GS_NONE;
static int app_no(const char *title) {             /* "ANY Engine v6.1" -> 601, 0: something else */
    int a = 0, b = 0;
    return !strncasecmp(title, "ANY Engine v", 12) && sscanf(title + 12, "%d.%d", &a, &b) == 2 ? a * 100 + b : 0;
}

/* ------------------------------------------------------------------ ui */
static int tab, sel[2];
static Sites more;                             /* its kind is set at the start: no empty room in the file */
static float tab_anim = -1, list_scroll[2];
static Repeat rep;
static const char *TABS[3] = {"GET", "INSTALLED", "ADD GAMES"};

static uint32_t le32(const unsigned char *p) { return p[0] | (p[1] << 8) | (p[2] << 16) | ((uint32_t)p[3] << 24); }
static unsigned le16(const unsigned char *p) { return p[0] | (p[1] << 8); }

/* ================================================================== catalog */
static void cat_cb(const RelayResult *r, void *u) {
    (void)u;
    cat_ticket = 0;
    const char *rest;
    if (!relay_text_ok(r, &rest, cat_err, sizeof cat_err)) { cat_state = -1; return; }
    if (!CAT) CAT = (CatItem *)malloc(sizeof(CatItem) * MAXCAT);
    if (!CAT) { cat_state = -1; snprintf(cat_err, sizeof cat_err, "out of memory"); return; }
    char line[400];
    const char *p = next_line(rest, line, sizeof line);
    int n = atoi(line), mine = app_no("ANY Engine v" APP_VERSION);
    ncat = newer_no = 0;
    for (int i = 0; i < n && p && ncat < MAXCAT; i++) {
        p = next_line(p, line, sizeof line);
        char *f[6] = {line, 0, 0, 0, 0, 0};
        int k = 1;
        for (char *q = line; *q && k < 6; q++) if (*q == '|') { *q = 0; f[k++] = q + 1; }
        if (k < 6) continue;
        CatItem *c = &CAT[ncat++];
        ascii_clean(c->id, sizeof c->id, f[0]);
        ascii_clean(c->title, sizeof c->title, f[1]);
        ascii_clean(c->author, sizeof c->author, f[2]);
        ascii_clean(c->cat, sizeof c->cat, f[3]);
        c->size_kb = atoi(f[4]);
        ascii_clean(c->license, sizeof c->license, f[5]);
        int no = app_no(c->title);
        if (no) {
            if (no > mine && no > newer_no) { newer_no = no; NEWER = *c; }
            ncat--;
        }
    }
    cat_state = 2;
    if (sel[0] >= ncat) sel[0] = ncat ? ncat - 1 : 0;
    for (int i = 0; i < ncat && want_id[0]; i++) if (!strcmp(CAT[i].id, want_id)) sel[0] = i;
    want_id[0] = 0;
}

static void load_catalog(void) {
    if (cat_ticket || !netm_ready()) return;
    cat_state = 1;
    cat_ticket = relay_req(RP_LIST, 0, "GET", "/catalog", NULL, NULL, 0, cat_buf, sizeof cat_buf, NULL, cat_cb, NULL);
    if (cat_ticket < 0) { cat_ticket = 0; cat_state = -1; snprintf(cat_err, sizeof cat_err, "request queue full"); }
}

static void info_cb(const RelayResult *r, void *u) {
    (void)u;
    info_ticket = 0;
    const char *rest;
    char err[120];
    info_title[0] = info_disc[0] = info_cat[0] = info_ver[0] = 0;
    if (!relay_text_ok(r, &rest, err, sizeof err)) { snprintf(info_title, sizeof info_title, "(%s)", err); return; }
    char line[200];
    const char *p = rest;
    while (p) {
        p = next_line(p, line, sizeof line);
        char *eq = strchr(line, '=');
        if (!eq) continue;
        *eq = 0;
        if (!strcmp(line, "title")) ascii_clean(info_title, sizeof info_title, eq + 1);
        else if (!strcmp(line, "disc_id")) ascii_clean(info_disc, sizeof info_disc, eq + 1);
        else if (!strcmp(line, "category")) ascii_clean(info_cat, sizeof info_cat, eq + 1);
        else if (!strcmp(line, "version")) ascii_clean(info_ver, sizeof info_ver, eq + 1);
    }
}

/* ================================================================== installed scan (JQ_IO) */
static void parse_sfo(const unsigned char *b, int n, Inst *g) {
    if (n < 20 || memcmp(b, "\0PSF", 4)) return;
    uint32_t kt = le32(b + 8), dt = le32(b + 12), cnt = le32(b + 16);
    if (cnt > 64) cnt = 64;
    for (uint32_t i = 0; i < cnt; i++) {
        const unsigned char *e = b + 20 + i * 16;
        if (e + 16 > b + n) break;
        unsigned ko = le16(e), fmt = le16(e + 2);
        uint32_t len = le32(e + 4), dof = le32(e + 12);
        if (kt + ko >= (uint32_t)n || dt + dof >= (uint32_t)n || dt + dof + len > (uint32_t)n) continue;
        const char *key = (const char *)b + kt + ko;
        if (!memchr(key, 0, n - (kt + ko))) continue;
        if (fmt != 0x0204 && fmt != 0x0004) continue;
        char val[128];
        int L = len < sizeof val - 1 ? (int)len : (int)sizeof val - 1;
        memcpy(val, b + dt + dof, L);
        val[L] = 0;
        if (!strcmp(key, "TITLE")) ascii_clean(g->title, sizeof g->title, val);
        else if (!strcmp(key, "DISC_ID")) ascii_clean(g->disc, sizeof g->disc, val);
        else if (!strcmp(key, "CATEGORY")) ascii_clean(g->cat, sizeof g->cat, val);
        else if (!strcmp(key, "APP_VER") || (!strcmp(key, "VERSION") && !g->ver[0])) ascii_clean(g->ver, sizeof g->ver, val);
    }
}

static int read_pbp(const char *path, Inst *g) {
    FILE *f = fopen(path, "rb");
    if (!f) return -1;
    unsigned char h[40];
    if (fread(h, 1, 40, f) != 40 || memcmp(h, "\0PBP", 4)) { fclose(f); return -1; }
    uint32_t off[8];
    for (int i = 0; i < 8; i++) off[i] = le32(h + 8 + 4 * i);
    long sfo_len = (long)off[1] - (long)off[0];
    if (sfo_len > 0 && sfo_len <= 65536 && fseek(f, off[0], SEEK_SET) == 0) {
        unsigned char *b = (unsigned char *)malloc(sfo_len);
        if (b && fread(b, 1, sfo_len, f) == (size_t)sfo_len) parse_sfo(b, (int)sfo_len, g);
        free(b);
    }
    long il = (long)off[2] - (long)off[1];
    if (il > 8 && il < 512 * 1024) { g->icon_off = off[1]; g->icon_len = il; }
    fclose(f);
    return 0;
}

static void dir_cb(const char *name, void *u) {
    (void)u;
    if (nscan >= MAXINST || strlen(name) >= sizeof SCAN[0].folder) return;
    char p[400];
    snprintf(p, sizeof p, "%s/%s/EBOOT.PBP", P_GAMEDIR, name);
    long sz = plat_file_size(p);
    if (sz < 40) return;
    Inst *g = &SCAN[nscan];
    memset(g, 0, sizeof *g);
    str_copy(g->folder, sizeof g->folder, name);
    g->size = sz;
    if (read_pbp(p, g) != 0) return;
    if (!g->title[0]) str_copy(g->title, sizeof g->title, name);
    nscan++;
}

static int cmp_inst(const void *a, const void *b) { return strcasecmp(((const Inst *)a)->title, ((const Inst *)b)->title); }

static void scan_job(void *arg) {
    (void)arg;
    nscan = 0;
    plat_list_dirs(P_GAMEDIR, dir_cb, NULL);
    qsort(SCAN, nscan, sizeof SCAN[0], cmp_inst);
    AT_SET(scan_state, 2);
}

static void rescan(void) {
    if (AT_GET(scan_state) == 1) return;
    AT_SET(scan_state, 1);
    if (job_post(JQ_IO, scan_job, NULL) != 0) AT_SET(scan_state, 0);
}

/* icon decode: ICON0.PNG out of the PBP into a thumbnail slot */
typedef struct { int slot, hero; long off, len; char path[320]; } IconJob;
static void icon_job(void *arg) {
    IconJob *j = (IconJob *)arg;
    int ok = 0, w = 0, h = 0;
    FILE *f = fopen(j->path, "rb");
    unsigned char *b = (unsigned char *)malloc(j->len);
    if (f && b && fseek(f, j->off, SEEK_SET) == 0 && fread(b, 1, j->len, f) == (size_t)j->len) {
        int iw, ih;
        uint32_t *px = img_png(b, (int)j->len, &iw, &ih);
        if (px) {
            img_fit(px, iw, ih, thumb_px(j->slot), thumb_cap_w(j->slot), thumb_cap_h(j->slot), THUMB_TEX, &w, &h);
            free(px);
            ok = 1;
        }
    }
    if (f) fclose(f);
    free(b);
    thumb_publish(j->slot, w, h, ok ? TH_READY : TH_FAILED);
    free(j);
}

static int icon_slot(const Inst *g, int hero) {
    if (!g->icon_len) return -1;
    char key[64];
    snprintf(key, sizeof key, "%s:%s", hero ? "hero" : "icon", g->folder);
    int s = thumb_find(key);
    if (s >= 0) return thumb_state(s) == TH_READY ? s : -1;
    s = hero ? thumb_claim_hero(HERO0, key) : thumb_claim(key);
    if (s < 0) return -1;
    IconJob *j = (IconJob *)malloc(sizeof *j);
    if (!j) { thumb_publish(s, 0, 0, TH_FAILED); return -1; }
    j->slot = s; j->hero = hero; j->off = g->icon_off; j->len = g->icon_len;
    snprintf(j->path, sizeof j->path, "%s/%s/EBOOT.PBP", P_GAMEDIR, g->folder);
    if (job_post(JQ_IO, icon_job, j) != 0) { free(j); thumb_publish(s, 0, 0, TH_FAILED); }
    return -1;
}

/* ================================================================== install */
static int valid_folder(const char *f) {
    int n = (int)strlen(f);
    if (n < 1 || n > 32) return 0;
    for (int i = 0; i < n; i++) {
        char c = f[i];
        if (!((c >= 'A' && c <= 'Z') || (c >= '0' && c <= '9') || c == '_' || c == '-')) return 0;
    }
    return 1;
}

static int valid_relpath(const char *p) {
    int n = (int)strlen(p);
    if (n < 1 || n > 200 || p[0] == '/' || p[n - 1] == '/') return 0;
    for (int i = 0; i < n; i++) {
        unsigned char c = (unsigned char)p[i];
        if (c < 0x20 || c > 0x7E || strchr("\\:*?\"<>|", c)) return 0;
    }
    /* every segment: non-empty, not "." or "..", no leading/trailing space */
    const char *s = p;
    while (*s) {
        const char *e = strchr(s, '/');
        int L = e ? (int)(e - s) : (int)strlen(s);
        if (L == 0) return 0;
        if ((L == 1 && s[0] == '.') || (L == 2 && s[0] == '.' && s[1] == '.')) return 0;
        if (s[0] == ' ' || s[L - 1] == ' ' || s[L - 1] == '.') return 0;
        if (!e) break;
        s = e + 1;
    }
    return 1;
}

static const char *own_folder(void) {
    static char me[64];
    if (!me[0]) {                                  /* last path element of P_BASE ("ANY_ENGINE") */
        char t[256];
        str_copy(t, sizeof t, P_BASE);
        int n = (int)strlen(t);
        while (n > 0 && t[n - 1] == '/') t[--n] = 0;
        char *s = strrchr(t, '/');
        str_copy(me, sizeof me, s ? s + 1 : t);
    }
    return me;
}

static void install_free(void) {
    free(IN.path); free(IN.bytes); free(IN.done);
    IN.path = NULL; IN.bytes = NULL; IN.done = NULL;
    IN.state = IS_IDLE;
    IN.ticket = 0;
    xfer_done(XF_GAMES);
}

static void rollback(void) {
    if (!IN.fresh) return;                         /* overwrite: the old files are gone either way */
    char p[520];
    for (int i = 0; i < IN.nfiles; i++) {
        snprintf(p, sizeof p, "%s/%s", IN.dir, IN.path[i]);
        if (IN.done[i]) remove(p);
        strcat(p, ".part");
        remove(p);                                 /* the net module removes it too; harmless */
    }
    for (int i = IN.ndirs - 1; i >= 0; i--) plat_rmdir(IN.dirs[i]);
    plat_rmdir(IN.dir);
}

static void install_fail(const char *why) {
    char m[200];
    if (IN.self) self_state = GS_FAILED;
    rollback();
    snprintf(m, sizeof m, "%s%s", why, IN.fresh ? " - nothing was left behind" : "");
    say(m, C_RED);
    install_free();
}

/* where file i is written; a new ANY ENGINE waits beside the running one until it is complete */
static const char *target(char *p, int cap, int i) {
    snprintf(p, cap, "%s/%s", IN.dir, IN.self ? "EBOOT.NEW" : IN.path[i]);
    return p;
}

/* the old program stays on the card as EBOOT.OLD */
static int swap_self(void) {
    char a[320], b[320], c[320];
    snprintf(a, sizeof a, "%s/EBOOT.NEW", IN.dir);
    snprintf(b, sizeof b, "%s/EBOOT.PBP", IN.dir);
    snprintf(c, sizeof c, "%s/EBOOT.OLD", IN.dir);
    if (plat_rename(b, c) != 0) return -1;
    if (plat_rename(a, b) == 0) return 0;
    plat_rename(c, b);
    return -1;
}

/* create the parent folders of relpath inside IN.dir */
static int make_parents(const char *rel) {
    char sub[300];
    for (const char *s = strchr(rel, '/'); s; s = strchr(s + 1, '/')) {
        int L = (int)(s - rel);
        snprintf(sub, sizeof sub, "%s/%.*s", IN.dir, L, rel);
        if (plat_is_dir(sub)) continue;
        if (plat_mkdir(sub) != 0 && !plat_is_dir(sub)) return -1;
        if (IN.ndirs < 48) str_copy(IN.dirs[IN.ndirs++], sizeof IN.dirs[0], sub);
    }
    return 0;
}

static void next_file(void);

static void file_cb(const RelayResult *r, void *u) {
    (void)u;
    IN.ticket = 0;
    if (IN.state != IS_FILES) return;
    int i = IN.cur;
    char err[160];
    if (!r->ok) {
        if (!strcmp(r->err, "cancelled")) { install_fail("Install cancelled"); return; }
        snprintf(err, sizeof err, "Install failed: %s", r->err);
        install_fail(err);
        return;
    }
    if (r->status != 200) {
        const char *rest;
        relay_text_ok(r, &rest, err, sizeof err);
        char m[200];
        snprintf(m, sizeof m, "Install failed: %s", err);
        install_fail(m);
        return;
    }
    char p[520];
    long sz = plat_file_size(target(p, sizeof p, i));
    IN.done[i] = 1;
    if (sz != IN.bytes[i]) {
        snprintf(err, sizeof err, "Install failed: %s has the wrong size", IN.path[i]);
        install_fail(err);
        return;
    }
    IN.done_bytes += IN.bytes[i];
    IN.cur++;
    next_file();
}

static void next_file(void) {
    if (IN.cur >= IN.nfiles) {
        char m[120];
        if (IN.self && swap_self() != 0) { install_fail("The card refused the new ANY ENGINE; the old one stays"); return; }
        if (IN.self) { self_state = GS_DONE; str_copy(m, sizeof m, "The new ANY ENGINE is on the card"); }
        else snprintf(m, sizeof m, "Installed %s - it is in the PSP Game menu", IN.title);
        say(m, C_GREEN);
        sfx(SFX_SELECT);
        install_free();
        rescan();
        return;
    }
    const char *rel = IN.path[IN.cur];
    if (make_parents(rel) != 0) { install_fail("Install failed: cannot create a folder"); return; }
    char save[520], q[700], eid[120], ep[640];
    target(save, sizeof save, IN.cur);
    url_encode(eid, sizeof eid, IN.id);
    url_encode(ep, sizeof ep, rel);
    snprintf(q, sizeof q, "/get/file?id=%s&path=%s", eid, ep);
    IN.ticket = relay_req(RP_USER, RF_HOLD, "GET", q, NULL, NULL, 0, file_err, sizeof file_err, save, file_cb, NULL);
    if (IN.ticket < 0) { IN.ticket = 0; install_fail("Install failed: request refused (path too long?)"); }
}

static void start_files(void) {
    if (IN.fresh) {
        if (plat_mkdir(IN.dir) != 0 && !plat_is_dir(IN.dir)) { install_fail("Install failed: cannot create the game folder"); return; }
    }
    IN.state = IS_FILES;
    IN.cur = 0;
    IN.done_bytes = 0;
    next_file();
}

static void manifest_cb(const RelayResult *r, void *u) {
    (void)u;
    IN.ticket = 0;
    if (IN.state != IS_MANIFEST) return;
    const char *rest;
    char err[160];
    if (!relay_text_ok(r, &rest, err, sizeof err)) {
        char m[200];
        snprintf(m, sizeof m, "%s: %s", !strcmp(err, "cancelled") ? "Install cancelled" : "No manifest", err);
        say(m, C_RED);
        install_free();
        return;
    }
    if (r->truncated) { install_fail("Manifest too long"); return; }
    char line[300];
    const char *p = next_line(rest, line, sizeof line);
    if (!valid_folder(line)) { say("Refused: this game's folder name is not allowed", C_RED); install_free(); return; }
    IN.self = !strcasecmp(line, own_folder());
    str_copy(IN.folder, sizeof IN.folder, line);
    p = next_line(p, line, sizeof line);
    int n = atoi(line);
    if (n < 1 || n > 512) { say("Refused: the list of files is wrong", C_RED); install_free(); return; }
    IN.path = malloc(sizeof(*IN.path) * n);
    IN.bytes = (long *)malloc(sizeof(long) * n);
    IN.done = (unsigned char *)calloc(n, 1);
    if (!IN.path || !IN.bytes || !IN.done) { say("Out of memory", C_RED); install_free(); return; }
    IN.total = 0;
    int has_eboot = 0;
    for (int i = 0; i < n; i++) {
        if (!p) { say("Refused: the list of files is cut off", C_RED); install_free(); return; }
        p = next_line(p, line, sizeof line);
        char *bar_ = strrchr(line, '|');
        if (!bar_) { say("Refused: the list of files is damaged", C_RED); install_free(); return; }
        *bar_ = 0;
        long b = atol(bar_ + 1);
        if (!valid_relpath(line) || b < 0 || b > 200L * 1024 * 1024) {
            char m[200];
            snprintf(m, sizeof m, "Refused unsafe path: %.60s", line);
            say(m, C_RED);
            install_free();
            return;
        }
        for (int k = 0; k < i; k++)
            if (!strcasecmp(IN.path[k], line)) { say("Refused: a file is listed twice", C_RED); install_free(); return; }
        str_copy(IN.path[i], sizeof IN.path[0], line);
        IN.bytes[i] = b;
        IN.total += b;
        if (!strcasecmp(line, "EBOOT.PBP")) has_eboot = 1;
    }
    if (IN.total > 400L * 1024 * 1024) { say("Refused: download larger than 400 MB", C_RED); install_free(); return; }
    if (!has_eboot) { say("Refused: no EBOOT.PBP in it, so it is not a PSP game", C_RED); install_free(); return; }
    if (IN.self && (n != 1 || !CFG.link_key[0])) { say("Refused: that would overwrite ANY ENGINE itself", C_RED); install_free(); return; }
    IN.nfiles = n;
    IN.ndirs = 0;
    snprintf(IN.dir, sizeof IN.dir, "%s/%s", P_GAMEDIR, IN.folder);
    IN.fresh = !plat_is_dir(IN.dir);
    long need = 0, free_kb = plat_free_kb();        /* what the card must still take (files replaced count) */
    for (int i = 0; i < n; i++) {
        char fp[520];
        snprintf(fp, sizeof fp, "%s/%s", IN.dir, IN.path[i]);
        long old = IN.fresh ? -1 : plat_file_size(fp);
        if (IN.bytes[i] > old) need += IN.bytes[i] - (old > 0 ? old : 0);
    }
    if (free_kb >= 0 && need / 1024 + 1024 > free_kb) {
        char m[160], a[24], b[24];
        fmt_size(a, sizeof a, (double)need);
        fmt_size(b, sizeof b, free_kb * 1024.0);
        snprintf(m, sizeof m, "Not enough space on the Memory Stick: needs %s, %s free", a, b);
        say(m, C_RED);
        install_free();
        return;
    }
    if (!IN.fresh && !(IN.self && IN.yes)) { IN.state = IS_CONFIRM; sfx(SFX_ERROR); return; }   /* ask first */
    start_files();
}

static void start_install(const CatItem *c) {
    if (IN.state != IS_IDLE) { say("An install is already running", C_AMBER); return; }
    if (!netm_ready()) { say("Not connected to the Toughbook", C_RED); return; }
    memset(&IN, 0, sizeof IN);
    str_copy(IN.id, sizeof IN.id, c->id);
    str_copy(IN.title, sizeof IN.title, c->title);
    char q[200], eid[120];
    url_encode(eid, sizeof eid, c->id);
    snprintf(q, sizeof q, "/get/manifest?id=%s", eid);
    IN.state = IS_MANIFEST;
    IN.ticket = relay_req(RP_USER, RF_HOLD, "GET", q, NULL, NULL, 0, man_buf, sizeof man_buf, NULL, manifest_cb, NULL);
    if (IN.ticket < 0) { IN.ticket = 0; IN.state = IS_IDLE; say("Too much at once. Try again", C_RED); }
}

void games_reread(void) { cat_state = 0; load_catalog(); }
int games_newer(char *ver, int n) {
    if (cat_state != 2 && !newer_no) return cat_state == -1 ? -2 : -1;
    if (newer_no) snprintf(ver, n, "%d.%d", newer_no / 100, newer_no % 100);
    return newer_no != 0;
}
void games_get_newer(void) {
    if (!newer_no || IN.state != IS_IDLE) return;
    self_state = GS_FAILED;                        /* until it has begun */
    start_install(&NEWER);
    if (IN.state == IS_MANIFEST) { IN.yes = 1; self_state = GS_RUNS; }
}

static float install_frac(void) {
    if (IN.state != IS_FILES || IN.total <= 0) return IN.state == IS_FILES ? 0 : -1;
    int d = 0, t = 0;
    long cur = IN.done_bytes;
    if (IN.ticket && relay_progress(IN.ticket, &d, &t)) cur += d;
    return clamp01((float)cur / IN.total);
}

int games_self(float *frac) {
    if (self_state == GS_RUNS && IN.state == IS_IDLE) self_state = GS_FAILED;     /* refused before the first file */
    if (frac) { float f = install_frac(); *frac = f < 0 ? 0 : f; }
    return self_state;
}
void games_self_stop(void) { if (self_state == GS_RUNS && IN.ticket) relay_cancel(IN.ticket); }

/* ================================================================== page */
static void init(void) { more.kind = "games"; }
void games_show(const char *id) { tab = 0; str_copy(want_id, sizeof want_id, id); }
static void enter(void) { rescan(); if (cat_state == 2 && !cat_ticket) cat_state = 0; }      /* WEB may have brought a new one */
static int wants(void) { return (cur_page() == PG_GAMES && tab != 1) || IN.state != IS_IDLE; }

static void tick(float dt) {
    if (AT_GET(scan_state) == 2) {
        memcpy(INST, SCAN, sizeof(Inst) * nscan);
        ninst = nscan;
        if (sel[1] >= ninst) sel[1] = ninst ? ninst - 1 : 0;
        AT_SET(scan_state, 0);
    }
    if (IN.state == IS_FILES) {
        char lab[80];
        snprintf(lab, sizeof lab, "%s", IN.title);
        xfer_report(XF_GAMES, lab, install_frac());
    } else if (IN.state == IS_MANIFEST) xfer_report(XF_GAMES, IN.title, -1);
    else xfer_done(XF_GAMES);                      /* idle, or waiting for the overwrite answer */
    if (cur_page() != PG_GAMES) return;
    if (tab == 2) { sites_tick(&more); return; }
    /* catalog + info need the relay */
    if (tab == 0 && cat_state == 0 && netm_ready()) load_catalog();
    if (tab == 0 && cat_state == 2 && ncat > 0) {
        const CatItem *c = &CAT[sel[0]];
        if (strcmp(info_for, c->id)) {
            info_wait += dt;
            if (info_wait > 0.35f && !info_ticket && netm_ready()) {
                char q[160], eid[120];
                url_encode(eid, sizeof eid, c->id);
                snprintf(q, sizeof q, "/game/info?id=%s", eid);
                str_copy(info_for, sizeof info_for, c->id);
                info_title[0] = info_disc[0] = info_ver[0] = info_cat[0] = 0;   /* no stale lines meanwhile */
                info_ticket = relay_req(RP_LIST, 0, "GET", q, NULL, NULL, 0, info_buf, sizeof info_buf, NULL, info_cb, NULL);
                if (info_ticket < 0) info_ticket = 0;
            }
        } else info_wait = 0;
    }
}

static void input(Input *in) {
    uint32_t pr = in->pressed;
    if (IN.state == IS_CONFIRM) {
        if (pr & B_CROSS) { sfx(SFX_SELECT); start_files(); }
        else if (pr & B_CIRCLE) { sfx(SFX_BACK); say("Install cancelled. Nothing changed", C_AMBER); install_free(); }
        return;
    }
    if (pr & (B_LEFT | B_RIGHT)) {
        tab = (tab + (pr & B_RIGHT ? 1 : 2)) % 3;
        sfx(SFX_MOVE);
        if (tab == 1) rescan();
    }
    if (tab == 2) {
        if (pr & B_CIRCLE) { sfx(SFX_BACK); go_page(PG_HOME); } else sites_input(&more, in);
        return;
    }
    int n = tab == 0 ? ncat : ninst;
    int mv = key_repeat(&rep, in, B_UP, B_DOWN, 0.38f, 0.08f);
    if (mv && n > 0) { sel[tab] = (sel[tab] + mv + n) % n; sfx(SFX_MOVE); }
    if (pr & B_CIRCLE) {
        sfx(SFX_BACK);
        if ((IN.state == IS_FILES || IN.state == IS_MANIFEST) && IN.ticket) relay_cancel(IN.ticket);
        else { go_page(PG_HOME); return; }
    }
    if (pr & B_TRIANGLE) {
        sfx(SFX_SELECT);
        if (tab == 0) { cat_state = 0; info_for[0] = 0; if (!netm_ready()) netm_connect(); else load_catalog(); }
        else rescan();
    }
    if ((pr & B_CROSS) && tab == 0) {
        if (cat_state == 2 && ncat > 0) { sfx(SFX_SELECT); start_install(&CAT[sel[0]]); }
        else if (!netm_ready()) { sfx(SFX_SELECT); netm_connect(); }
    }
}

static int installed_title(const char *t) {
    for (int i = 0; i < ninst; i++) if (!strcasecmp(INST[i].title, t)) return 1;
    return 0;
}

static void status_card(float x, float y, float w, float h) {
    int s = netm_state();
    if (s == NS_PAIRED && cat_state == -1) { message_card(x, y, w, h, &I_ALERT, C_RED, "Catalog not available", cat_err); return; }
    if (s == NS_PAIRED) {
        panel(x, y, w, h);
        spinner(x + w / 2, y + h / 2 - 10, 10, C_GREEN);
        gfx_text(F_BODY, x + w / 2, y + h / 2 + 22, "Loading the catalog", C_DIM, ALIGN_C);
        return;
    }
    net_card(x, y, w, h);                   /* INSTALLED (RIGHT) works without the connection */
}

static void draw_get(float enter) {
    const float lx = 10, lw = 284, top = 64, view = 178, rh = 44;
    if (cat_state != 2 && !(ncat && cat_state >= 0)) { status_card(lx, top, 460, view); return; }
    if (ncat == 0) { message_card(lx, top, 460, view, &I_LIST, C_FAINT, "No games are waiting yet", "ADD GAMES (LEFT) shows sites with free ones. What you download there is here at once, ready to install."); return; }
    float target = sel[0] * rh - (view - rh) / 2, maxs = ncat * rh - view;
    if (target > maxs) target = maxs;
    if (target < 0) target = 0;
    list_scroll[0] = approach(list_scroll[0], target, 1 / 60.f, 14);
    gfx_clip((int)lx - 4, (int)top - 2, (int)lw + 10, (int)view + 4);
    for (int i = 0; i < ncat; i++) {
        float y = top + i * rh - list_scroll[0];
        if (y > top + view || y + rh < top) continue;
        float ap = ease_out((enter - i * 0.04f) * 3.2f);
        gfx_layer(0, (1 - ap) * 12, ap);
        const CatItem *c = &CAT[i];
        int s = i == sel[0];
        if (s) panel_sel(lx + 2, y, lw - 4, rh - 4, 8);
        else panel(lx, y, lw - 4, rh - 4);
        int slot = cover_get("game", c->id);
        if (!thumb_draw(slot, lx + 6, y + 4, 32, 32, RGB(255, 255, 255))) cover_placeholder(lx + 6, y + 4, 32, c->id, &I_DISC);
        gfx_text_fit(F_BODY, lx + 46, y + 17, lw - 110, c->title, C_TEXT);
        char sub[96];
        snprintf(sub, sizeof sub, "%s  -  %s", c->author, c->cat);
        gfx_text_fit(F_SMALL, lx + 46, y + 31, lw - 110, sub, C_FAINT);
        char sz[24];
        fmt_size(sz, sizeof sz, c->size_kb * 1024.0);
        gfx_text(F_SMALL, lx + lw - 14, y + 17, sz, C_DIM, ALIGN_R);
        if (installed_title(c->title)) chip(lx + lw - 12, y + 22, "ON PSP", C_GREEN, ALIGN_R);
        gfx_layer(0, 0, 1);
    }
    gfx_noclip();
    scroll_thumb(lx + lw + 1, top, view, view, ncat * rh, list_scroll[0]);

    /* detail */
    const CatItem *c = &CAT[sel[0]];
    float rx = 304, rw = 166, a = ease_out(enter * 3 - 0.2f);
    gfx_layer(0, (1 - a) * 10, a);
    panel(rx, top, rw, view);
    int slot = cover_get("game", c->id);
    if (TH->light) gfx_rrect(rx + 12 + 2, top + 12 + 2, 64, 64, 8, TH->ink, TH->ink);
    if (!thumb_draw(slot, rx + 12, top + 12, 64, 64, RGB(255, 255, 255))) cover_placeholder(rx + 12, top + 12, 64, c->id, &I_DISC);
    gfx_text_wrap(F_HEAD, rx + 84, top + 26, rw - 92, 15, 3, c->title, C_TEXT);
    gfx_text_fit(F_SMALL, rx + 84, top + 72, rw - 92, c->author, C_DIM);
    float iy = top + 92;
    char l[120];
    if (!strcmp(info_for, c->id) && info_disc[0]) {
        snprintf(l, sizeof l, "%s  v%s  %s", info_disc, info_ver[0] ? info_ver : "?", info_cat);
        gfx_text_fit(F_MONO, rx + 12, iy, rw - 24, l, C_FAINT);
    } else if (info_ticket) spinner(rx + 20, iy - 4, 4, C_FAINT);
    gfx_text_wrap(F_SMALL, rx + 12, iy + 14, rw - 24, 12, 2, c->license, C_FAINT);
    /* install state */
    float by = top + view - 40;
    if (IN.state == IS_FILES || IN.state == IS_MANIFEST) {
        float fr = install_frac();
        label(rx + 12, by + 2, IN.state == IS_MANIFEST ? "THE TOUGHBOOK PREPARES IT" : "INSTALLING");
        bar(rx + 12, by + 10, rw - 24, 6, fr < 0 ? 0.08f + 0.06f * sinf(now * 4) : fr, C_BLUE, C_GREEN);
        char t[96];
        if (IN.state == IS_FILES) snprintf(t, sizeof t, "file %d of %d  %d%%", IN.cur + 1, IN.nfiles, (int)(fr * 100));
        else snprintf(t, sizeof t, "first time: can take minutes");
        gfx_text_fit(F_SMALL, rx + 12, by + 30, rw - 76, t, C_DIM);
        float cw = gfx_text_w(F_SMALL, "cancel");
        btn_icon(rx + rw - 12 - cw - 9, by + 26.5f, BTN_SPR[2], btn_col(2));
        gfx_text(F_SMALL, rx + rw - 12, by + 30, "cancel", say_col(C_PINK), ALIGN_R);
    } else {
        float bw = rw - 24;
        if (TH->light && !TH->cut) gfx_rrect(rx + 14, by + 4, bw, 26, 9, TH->ink, TH->ink);
        gfx_rrect(rx + 12, by + 2, bw, 26, 9, TH->cut ? TH->ink : C_PINK, TH->cut ? TH->ink : C_VIOLET);
        gfx_disc(rx + 28, by + 15, 8, RGBA(255, 255, 255, 235));
        gfx_spr(&I_CROSS, rx + 22, by + 9, 12, 12, C_PINK);
        gfx_text(F_BODY, rx + 12 + bw / 2 + 8, by + 19.5f, installed_title(c->title) ? "REINSTALL" : "INSTALL", RGB(255, 255, 255), ALIGN_C);
    }
    gfx_layer(0, 0, 1);
}

static void draw_installed(float enter) {
    const float lx = 10, lw = 284, top = 64, view = 178, rh = 40;
    if (ninst == 0) {
        message_card(lx, top, 460, view, &I_FOLDER, C_FAINT, AT_GET(scan_state) == 1 ? "Reading the card" : "No homebrew found",
                     "Games live in ms0:/PSP/GAME/<folder>/EBOOT.PBP.");
        return;
    }
    float target = sel[1] * rh - (view - rh) / 2, maxs = ninst * rh - view;
    if (target > maxs) target = maxs;
    if (target < 0) target = 0;
    list_scroll[1] = approach(list_scroll[1], target, 1 / 60.f, 14);
    gfx_clip((int)lx - 4, (int)top - 2, (int)lw + 10, (int)view + 4);
    for (int i = 0; i < ninst; i++) {
        float y = top + i * rh - list_scroll[1];
        if (y > top + view || y + rh < top) continue;
        float ap = ease_out((enter - i * 0.04f) * 3.2f);
        gfx_layer(0, (1 - ap) * 12, ap);
        const Inst *g = &INST[i];
        int s = i == sel[1];
        if (s) panel_sel(lx + 2, y, lw - 4, rh - 4, 8);
        else panel(lx, y, lw - 4, rh - 4);
        int slot = icon_slot(g, 0);
        if (!thumb_draw(slot, lx + 6, y + 4, 52, 28, RGB(255, 255, 255))) {
            gfx_rrect(lx + 6, y + 4, 52, 28, 4, col_alpha(C_FAINT, 0.25f), col_alpha(C_FAINT, 0.15f));
            gfx_spr(&I_PSP, lx + 22, y + 8, 20, 20, C_FAINT);
        }
        gfx_text_fit(F_BODY, lx + 66, y + 16, lw - 84, g->title, C_TEXT);
        char sub[80];
        snprintf(sub, sizeof sub, "%s%s", g->folder, !strcasecmp(g->folder, own_folder()) ? "  (this app)" : "");
        gfx_text_fit(F_SMALL, lx + 66, y + 29, lw - 84, sub, C_FAINT);
        gfx_layer(0, 0, 1);
    }
    gfx_noclip();
    scroll_thumb(lx + lw + 1, top, view, view, ninst * rh, list_scroll[1]);
    const Inst *g = &INST[sel[1]];
    float rx = 304, rw = 166, a = ease_out(enter * 3 - 0.2f);
    gfx_layer(0, (1 - a) * 10, a);
    panel(rx, top, rw, view);
    int hs = icon_slot(g, 1);
    float iw = 144, ih = 80;
    if (!thumb_draw(hs, rx + (rw - iw) / 2, top + 10, iw, ih, RGB(255, 255, 255))) {
        gfx_rrect(rx + (rw - iw) / 2, top + 10, iw, ih, 8, col_alpha(C_FAINT, 0.2f), col_alpha(C_FAINT, 0.1f));
        gfx_spr(&I_PSP, rx + rw / 2 - 16, top + 34, 32, 32, C_FAINT);
    }
    gfx_text_wrap(F_HEAD, rx + 12, top + 108, rw - 24, 15, 2, g->title, C_TEXT);
    char l[120];
    snprintf(l, sizeof l, "%s  %s%s%s", g->disc[0] ? g->disc : "-", g->cat, g->ver[0] ? "  v" : "", g->ver);
    gfx_text_fit(F_MONO, rx + 12, top + 142, rw - 24, l, C_FAINT);
    char sz[24];
    fmt_size(sz, sizeof sz, (double)g->size);
    snprintf(l, sizeof l, "GAME/%s  %s", g->folder, sz);
    gfx_text_fit(F_SMALL, rx + 12, top + 158, rw - 24, l, C_FAINT);
    gfx_text_fit(F_SMALL, rx + 12, top + 172, rw - 24, "in the PSP Game menu", C_FAINT);
    gfx_layer(0, 0, 1);
}

static void draw(float enter) {
    float x = seg_tabs(10, 40, TABS, 3, tab, &tab_anim);
    char t[64] = "";
    if (tab == 2) {}
    else if (tab == 0) snprintf(t, sizeof t, cat_state == 2 ? "%d game%s to install" : "", ncat, ncat == 1 ? "" : "s");
    else snprintf(t, sizeof t, "%d on this card", ninst);
    plate_text(10 + x + 12, 53, t, ALIGN_L);
    plate_text(468, 53, "left / right: other list", ALIGN_R);
    if (tab == 0) draw_get(enter);
    else if (tab == 1) draw_installed(enter);
    else sites_draw(&more, enter);
    if (IN.state == IS_CONFIRM) {
        gfx_rect(0, 36, SCR_W, 210, TH->light ? RGBA(250, 247, 240, 200) : RGBA(0, 0, 0, 150));
        float w = 340, h = 128, x0 = 70, y0 = 70;
        panel(x0, y0, w, h);
        gfx_spr(&I_ALERT, x0 + 14, y0 + 14, 20, 20, C_AMBER);
        gfx_text(F_HEAD, x0 + 42, y0 + 29, IN.self ? "A new version of ANY ENGINE" : "This game folder already exists", C_TEXT, ALIGN_L);
        char p[120];
        snprintf(p, sizeof p, "ms0:/PSP/GAME/%s/", IN.folder);
        gfx_text(F_MONO, x0 + 42, y0 + 48, p, C_DIM, ALIGN_L);
        snprintf(p, sizeof p, "%d files of %s will be replaced.", IN.nfiles, IN.title);
        gfx_text_fit(F_SMALL, x0 + 42, y0 + 66, w - 56, p, C_DIM);
        gfx_text(F_SMALL, x0 + 42, y0 + 80, IN.self ? "Your notes, chats and settings stay." : "Other files in that folder stay as they are.", C_FAINT, ALIGN_L);
        float bx = hint_btn(x0 + 42, y0 + 106, 0, "overwrite");
        hint_btn(bx + 10, y0 + 106, 2, "keep the old one");
    }
}

static float hints(float x) {
    if (IN.state == IS_CONFIRM) { x = hint_btn(x, 259, 0, "overwrite"); return hint_btn(x, 259, 2, "cancel"); }
    if (tab != 1) x = hint_btn(x, 259, 0, tab ? "open in WEB" : "install");
    x = hint_btn(x, 259, 3, "reload");
    return hint_btn(x, 259, 2, IN.state == IS_FILES || IN.state == IS_MANIFEST ? "cancel" : "home");
}

static int busy(void) {
    if (AT_GET(scan_state) != 0 || cat_ticket || info_ticket) return 1;
    if (IN.state == IS_MANIFEST || IN.state == IS_FILES) return 1;
    if (tab == 0 && cat_state == 0 && netm_ready()) return 1;
    return tab == 2 && sites_busy(&more);
}

const PageOps GAMES_PAGE = {init, enter, draw, input, NULL, NULL, NULL, wants, hints, busy, tick};
