/* NOTES: browse + full editor with the FLOWER keyboard and word prediction.
 *
 * FLOWER keyboard: the analog stick picks one of 9 petals (centre = stick released), each petal holds
 * 4 characters on X / SQUARE / CIRCLE / TRIANGLE. The centre petal holds e t a o, the four most
 * common English letters, so a large share of typing needs no stick at all.
 *   R = space (double space = ". ")      L = delete (hold to repeat)
 *   UP = accept suggestion  DOWN = next suggestion   LEFT/RIGHT = move cursor
 *   SELECT = abc > Abc > ABC > 123       START = new line, hold START = save & close
 * Notes are plain .txt files in ANY_ENGINE/NOTES (a few bytes per word). */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <ctype.h>
#include <strings.h>
#include "ui.h"
#include "flower.h"

/* ---------------- notes index ---------------- */
#define MAXN 200
typedef struct { char file[48]; char title[56]; int words; char when[20]; } NoteMeta;
static NoteMeta NM[MAXN];
static int nN, nsel;            /* nsel 0 = "+ new note", 1.. = NM[nsel-1] */
static char preview[700];
static int preview_for = -1;
static float hold_del;          /* triangle hold-to-delete timer */
static float list_scroll;


static void title_of(const char *txt, char *o, int n) {
    while (*txt == ' ' || *txt == '\n') txt++;
    int i = 0;
    while (txt[i] && txt[i] != '\n' && i < n - 1) { o[i] = txt[i]; i++; }
    o[i] = 0;
    if (!o[0]) snprintf(o, n, "Untitled note");
}

static void when_of(const char *file, char *o, int n) { /* NOTE_YYYYMMDD_HHMMSS.TXT */
    if (strlen(file) >= 20 && !strncmp(file, "NOTE_", 5))
        snprintf(o, n, "%.2s-%.2s  %.2s:%.2s", file + 9, file + 11, file + 14, file + 16);
    else snprintf(o, n, "note");
}

static void list_cb(const char *name, void *u) {
    (void)u;
    size_t L = strlen(name);
    if (nN >= MAXN || L < 5 || L >= sizeof NM[0].file) return;
    if (strcasecmp(name + L - 4, ".txt") || !strncasecmp(name, "userwords", 9)) return;
    strcpy(NM[nN].file, name);
    nN++;
}

static int cmp_meta(const void *a, const void *b) { return strcmp(((const NoteMeta *)b)->file, ((const NoteMeta *)a)->file); }

static void scan_notes(void) {
    nN = 0;
    plat_mkdir(P_NOTES);
    plat_list(P_NOTES, list_cb, 0);
    qsort(NM, nN, sizeof NM[0], cmp_meta);
    for (int i = 0; i < nN; i++) {
        char p[360];
        snprintf(p, sizeof p, "%s/%s", P_NOTES, NM[i].file);
        int len = 0;
        char *t = load_file(p, &len);
        if (t) {
            title_of(t, NM[i].title, sizeof NM[i].title);
            NM[i].words = fw_count_words(t);
            free(t);
        } else {
            strcpy(NM[i].title, "(unreadable)");
            NM[i].words = 0;
        }
        when_of(NM[i].file, NM[i].when, sizeof NM[i].when);
    }
    if (nsel > nN) nsel = nN;
    preview_for = -1;
}

/* ---------------- editor (the FLOWER component does all the typing) ---------------- */
#define CAP 24000
static char *buf;
static Flower FW;
static int editing, dirty;
static char efile[48];
static float last_save, saved_flash = -10;

static void save_note(void) {
    char p[360];
    snprintf(p, sizeof p, "%s/%s", P_NOTES, efile);
    if (FW.len == 0) { remove(p); dirty = 0; return; } /* empty notes are not kept */
    if (save_file(p, buf, FW.len)) { dirty = 0; saved_flash = now; }
    else say("Could not save. Is the card locked?", C_RED);
    last_save = now;
}

static void open_note(const char *file) {
    if (!buf) buf = (char *)malloc(CAP);
    if (!buf) { say("Out of memory", C_RED); return; }
    fw_init(&FW, buf, CAP, FW_MULTILINE | FW_PREDICT | FW_AUTOCAP, "save");
    if (file) {
        strcpy(efile, file);
        char p[360];
        snprintf(p, sizeof p, "%s/%s", P_NOTES, file);
        int len = 0;
        char *t = load_file(p, &len);
        if (!t) { say("This note could not be read. It is left as it is", C_RED); return; }   /* an empty page would delete it */
        fw_set(&FW, t);
        free(t);
    } else {
        int y, mo, d, h, mi, s;
        plat_date(&y, &mo, &d, &h, &mi, &s);
        snprintf(efile, sizeof efile, "NOTE_%04d%02d%02d_%02d%02d%02d.txt", y, mo, d, h, mi, s);
    }
    editing = 1;
    dirty = 0;
    last_save = now;
}

static void close_note(void) {
    save_note();
    fw_save_words();
    editing = 0;
    scan_notes();
    for (int i = 0; i < nN; i++)
        if (!strcmp(NM[i].file, efile)) nsel = i + 1;
    say(FW.len ? "Note saved" : "Empty note discarded", FW.len ? C_GREEN : C_AMBER);
}

void notes_init(void) { scan_notes(); }

int notes_modal(void) { return editing; }

/* ---------------- browse screen ---------------- */
void notes_screen(float enter) {
    float lx = 10, lw = 196, ch = 32, gap = 5;
    int total = nN + 1;
    float target = nsel * (ch + gap) - (202 - ch) / 2;
    float maxs = total * (ch + gap) - gap - 202;
    if (target > maxs) target = maxs;
    if (target < 0) target = 0;
    list_scroll = approach(list_scroll, target, 1 / 60.f, 14);

    gfx_clip((int)lx - 4, 38, (int)lw + 14, 206);
    for (int i = 0; i < total; i++) {
        float ap = ease_out((enter - i * 0.04f) * 3.2f);
        float y = 40 + i * (ch + gap) - list_scroll + (1 - ap) * 14;
        if (y > 246 || y + ch < 36) continue;
        gfx_layer(0, 0, ap);
        int s = i == nsel;
        if (s) panel_sel(lx + 2, y, lw - 4, ch, 8);
        else panel(lx, y, lw - 4, ch);
        if (i == 0) {
            gfx_disc(lx + 18, y + ch / 2, 9, C_PINK);
            gfx_rect(lx + 14, y + ch / 2 - 1, 8, 2, TH->on_acc);
            gfx_rect(lx + 17, y + ch / 2 - 4, 2, 8, TH->on_acc);
            gfx_text(F_BODY, lx + 34, y + 15, "New note", C_TEXT, ALIGN_L);
            gfx_text(F_SMALL, lx + 34, y + 27, "press SQUARE anywhere here", C_FAINT, ALIGN_L);
        } else {
            NoteMeta *m = &NM[i - 1];
            uint32_t sc = TH->pal[1 + (i % 7)];
            gfx_rrect(lx + 7, y + 7, 4, ch - 14, 2, sc, sc);
            gfx_text_fit(F_BODY, lx + 18, y + 15, lw - 30, m->title, C_TEXT);
            char sub[48];
            snprintf(sub, sizeof sub, "%s  -  %d word%s", m->when, m->words, m->words == 1 ? "" : "s");
            gfx_text(F_SMALL, lx + 18, y + 27, sub, C_FAINT, ALIGN_L);
        }
        gfx_layer(0, 0, 1);
    }
    gfx_noclip();

    /* preview: lined paper */
    float px = 216, pw = 254, py = 40, ph = 202;
    float a = ease_out(enter * 3 - 0.2f);
    gfx_layer(0, (1 - a) * 10, a);
    panel(px, py, pw, ph);
    if (nsel == 0) {
        /* empty / new state: bubble doodle */
        for (int k = 0; k < 14; k++) {
            float an = k * 0.9f + now * 0.3f, d = 18 + (k % 5) * 9;
            float r = 4 + (k % 4) * 3 * (1 + 0.1f * sinf(now * 2 + k));
            gfx_spr(&THINRING, px + pw / 2 + cosf(an) * d - r, py + 78 + sinf(an) * d * 0.7f - r, r * 2, r * 2,
                    col_alpha(TH->pal[1 + k % 7], 0.9f));
        }
        gfx_text(F_TITLE, px + pw / 2, py + 150, "Start a note", C_TEXT, ALIGN_C);
        gfx_text(F_SMALL, px + pw / 2, py + 168, "X or SQUARE opens a fresh page", C_DIM, ALIGN_C);
        gfx_text(F_SMALL, px + pw / 2, py + 182, "words are predicted as you type", C_FAINT, ALIGN_C);
    } else {
        NoteMeta *m = &NM[nsel - 1];
        if (preview_for != nsel) {
            char p[360];
            snprintf(p, sizeof p, "%s/%s", P_NOTES, m->file);
            char *t = load_file(p, 0);
            preview[0] = 0;
            if (t) { strncpy(preview, t, sizeof preview - 1); preview[sizeof preview - 1] = 0; free(t); }
            preview_for = nsel;
        }
        for (int l = 0; l < 10; l++) gfx_rect(px + 10, py + 40 + l * 15 + 3, pw - 20, 1, col_alpha(C_BLUE, 0.18f));
        gfx_rect(px + 24, py + 30, 1, ph - 40, col_alpha(C_PINK, 0.45f));
        gfx_text_fit(F_HEAD, px + 32, py + 22, pw - 44, m->title, C_TEXT);
        const char *body = strchr(preview, '\n');
        gfx_text_wrap(F_BODY, px + 32, py + 40, pw - 44, 15, 10, body ? body + 1 : "", C_DIM);
        gfx_spr_rot(&SPARKLE, px + pw - 16, py + 16, 14, 14, now, col_alpha(C_PINK, 0.8f));
        if (hold_del > 0) {
            hold_ring(px + pw / 2, py + ph / 2, 26, hold_del / 1.2f, C_RED);
            gfx_text(F_SMALL, px + pw / 2, py + ph / 2 + 4, "deleting", say_col(C_RED), ALIGN_C);
        }
    }
    gfx_layer(0, 0, 1);
}

int notes_input(Input *in) {
    int total = nN + 1;
    if (in->pressed & B_UP) { nsel = (nsel + total - 1) % total; hold_del = 0; sfx(SFX_MOVE); }
    if (in->pressed & B_DOWN) { nsel = (nsel + 1) % total; hold_del = 0; sfx(SFX_MOVE); }
    if (in->pressed & B_SQUARE) { sfx(SFX_SELECT); open_note(0); return 1; }
    if (in->pressed & B_CROSS) {
        sfx(SFX_SELECT);
        if (nsel == 0) open_note(0);
        else open_note(NM[nsel - 1].file);
        return 1;
    }
    if (nsel > 0 && (in->held & B_TRIANGLE)) {
        hold_del += in->dt;
        if (hold_del >= 1.2f) {
            char p[360];
            snprintf(p, sizeof p, "%s/%s", P_NOTES, NM[nsel - 1].file);
            remove(p);
            hold_del = 0;
            scan_notes();
            say("Note deleted", C_RED);
        }
        return 1;
    }
    hold_del = 0;
    if (in->pressed & B_CIRCLE) { sfx(SFX_BACK); go_page(PG_HOME); }
    return (in->pressed & B_TRIANGLE) ? 1 : 0;
}

/* ---------------- editor ---------------- */
void notes_modal_input(Input *in) {
    int r = fw_input(&FW, in);
    if (r == FW_EDIT) dirty = 1;
    if (r == FW_DONE) { close_note(); return; }
    if (dirty && now - last_save > 8) save_note(); /* autosave */
}

void notes_modal_draw(void) {
    /* top bar */
    char title[56];
    title_of(buf, title, sizeof title);
    if (strlen(title) > 26) strcpy(title + 24, "..");
    sheet_bar(&I_NOTE, title, NULL);
    char info[64];
    { int wc = fw_count_words(buf); snprintf(info, sizeof info, "%d word%s", wc, wc == 1 ? "" : "s"); }
    gfx_text(F_SMALL, 330, 16, info, C_DIM, ALIGN_R);
    float sf = clamp01(1 - (now - saved_flash) / 1.5f);
    if (dirty) { gfx_disc(342, 12, 3, C_AMBER); gfx_text(F_SMALL, 348, 16, "editing", say_col(C_AMBER), ALIGN_L); }
    else { gfx_spr(&I_CHECK, 337, 5, 12, 12, col_mix(C_GREEN, C_TEXT, 0.2f * sf)); gfx_text(F_SMALL, 351, 16, "saved", say_col(C_GREEN), ALIGN_L); }
    /* layer pill */
    const char *ln = fw_layer_name(&FW);
    float lw = 36, lx = 470 - lw;
    int plain = !strcmp(ln, "abc");
    gfx_rrect(lx, 5, lw, 15, 7.5f, plain ? C_FAINT : C_PINK, plain ? C_FAINT : C_VIOLET);
    gfx_text(F_SMALL, lx + lw / 2, 16, ln, RGB(255, 255, 255), ALIGN_C);

    /* paper */
    float px = 8, py = 30, pw = 464, ph = 116;
    panel(px, py, pw, ph);
    float tx = px + 22, tw = pw - 34, lh = 15;
    for (int l = 0; l < 7; l++) gfx_rect(px + 8, py + 22 + l * lh, pw - 16, 1, col_alpha(C_BLUE, TH->light ? 0.16f : 0.12f));
    gfx_rect(tx - 7, py + 6, 1, ph - 12, col_alpha(C_PINK, 0.5f));
    fw_draw_box(&FW, tx, py + 8, tw, 7 * lh, lh, "Start typing. The middle buttons are e t a o");

    fw_draw_keys(&FW, 150);
    fw_draw_hold(&FW, 240, 88);
}
