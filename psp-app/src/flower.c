/* FLOWER keyboard component (see flower.h). Extracted from the v3 notes editor so every text field in
 * the app types the same way. */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <ctype.h>
#include "ui.h"
#include "flower.h"
#include "dict.h"

/* ---------------- layout ---------------- */
enum { G_C, G_N, G_NE, G_E, G_SE, G_S, G_SW, G_W, G_NW, NG };
static const char *LAY_ABC[NG] = {"etao", "insh", "vk.,", "rdlc", "'?!-", "gypb", ":;/@", "umwf", "jxqz"};
static const char *LAY_123[NG] = {"1234", "5678", "()#&", "90.,", "+=*%", "-:;/", "<>[]", "?!'\"", "$_~@"};
static const int GRID_POS[NG][2] = {{1, 1}, {0, 1}, {0, 2}, {1, 2}, {2, 2}, {2, 1}, {2, 0}, {1, 0}, {0, 0}}; /* row,col */
enum { L_ABC, L_SHIFT, L_CAPS, L_123 };
static const char *LAYER_NAME[4] = {"abc", "Abc", "ABC", "123"};

/* ---------------- shared prediction data ---------------- */
static int *dict_off;
typedef struct { char w[24]; int count; } UWord;
#define MAXU 1500
static UWord *UW;
static int nU, uw_dirty, words_loaded;

static void words_init(void) {
    if (words_loaded) return;
    words_loaded = 1;
    dict_off = (int *)malloc(sizeof(int) * DICT_N);
    UW = (UWord *)malloc(sizeof(UWord) * MAXU);
    if (dict_off) {
        int k = 0;
        for (int i = 0; i < DICT_N; i++) {
            dict_off[i] = k;
            while (dict_blob[k]) k++;
            k++;
        }
    }
    char p[360];
    snprintf(p, sizeof p, "%s/userwords.txt", P_NOTES);
    char *t = load_file(p, 0);
    nU = 0;
    if (!t || !UW) { free(t); return; }
    char *s = t;
    while (*s && nU < MAXU) {
        char w[64];
        int c;
        if (sscanf(s, "%63s %d", w, &c) == 2 && strlen(w) < sizeof UW[0].w) { strcpy(UW[nU].w, w); UW[nU].count = c; nU++; }
        char *nl = strchr(s, '\n');
        if (!nl) break;
        s = nl + 1;
    }
    free(t);
}

void fw_save_words(void) {
    if (!uw_dirty || !UW) return;
    int cap = nU * 32 + 16;
    char *b = (char *)malloc(cap), *o = b;
    if (!b) return;
    for (int i = 0; i < nU; i++) o += sprintf(o, "%s %d\n", UW[i].w, UW[i].count);
    char p[360];
    snprintf(p, sizeof p, "%s/userwords.txt", P_NOTES);
    plat_mkdir(P_NOTES);
    if (save_file(p, b, (int)(o - b))) uw_dirty = 0;
    free(b);
}

static void learn(const char *w) {
    if (!UW) return;
    char lw[32];
    int n = 0;
    for (; w[n] && n < 23; n++) lw[n] = (char)tolower((unsigned char)w[n]);
    lw[n] = 0;
    if (n < 3) return;
    for (int i = 0; i < n; i++)
        if (!isalpha((unsigned char)lw[i]) && lw[i] != '\'') return;
    for (int i = 0; i < nU; i++)
        if (!strcmp(UW[i].w, lw)) { UW[i].count++; uw_dirty = 1; return; }
    if (nU < MAXU) { strcpy(UW[nU].w, lw); UW[nU].count = 1; nU++; uw_dirty = 1; }
}

static int ucount(const char *w) {
    for (int i = 0; i < nU; i++)
        if (!strcmp(UW[i].w, w)) return UW[i].count;
    return 0;
}

static void consider(Flower *f, const char *w, int score, int *best, const char *pre) {
    if (strlen(w) <= strlen(pre) || strlen(w) >= 31) return;
    for (int i = 0; i < f->nsugg; i++)
        if (!strcmp(f->sugg[i], w)) {
            if (score > best[i]) best[i] = score;
            return;
        }
    int slot = -1;
    if (f->nsugg < 3) slot = f->nsugg++;
    else {
        int lo = 0;
        for (int i = 1; i < 3; i++)
            if (best[i] < best[lo]) lo = i;
        if (score > best[lo]) slot = lo;
    }
    if (slot < 0) return;
    strcpy(f->sugg[slot], w);
    best[slot] = score;
}

static void predict(Flower *f, const char *prefix) {
    f->nsugg = 0;
    f->sugg_sel = 0;
    if (!(f->flags & FW_PREDICT) || !dict_off) return;
    char pre[32];
    int n = 0;
    for (; prefix[n] && n < 31; n++) pre[n] = (char)tolower((unsigned char)prefix[n]);
    pre[n] = 0;
    if (n < 1) return;
    int best[3] = {0, 0, 0};
    int lo = 0, hi = DICT_N;               /* first dictionary word >= prefix */
    while (lo < hi) {
        int m = (lo + hi) / 2;
        if (strcmp(dict_blob + dict_off[m], pre) < 0) lo = m + 1;
        else hi = m;
    }
    for (int i = lo; i < DICT_N; i++) {
        const char *w = dict_blob + dict_off[i];
        if (strncmp(w, pre, n)) break;
        consider(f, w, dict_score[i] * 4 + ucount(w) * 60 - (int)strlen(w), best, pre);
    }
    for (int i = 0; i < nU; i++)
        if (!strncmp(UW[i].w, pre, n)) consider(f, UW[i].w, 600 + UW[i].count * 60, best, pre);
    for (int a = 0; a < f->nsugg; a++)
        for (int b = a + 1; b < f->nsugg; b++)
            if (best[b] > best[a]) {
                int t = best[a]; best[a] = best[b]; best[b] = t;
                char tw[32]; strcpy(tw, f->sugg[a]); strcpy(f->sugg[a], f->sugg[b]); strcpy(f->sugg[b], tw);
            }
    int allcap = n > 1, firstcap = isupper((unsigned char)prefix[0]);
    for (int i = 0; i < n; i++)
        if (islower((unsigned char)prefix[i])) allcap = 0;
    for (int k = 0; k < f->nsugg; k++) {
        if (allcap) for (char *c = f->sugg[k]; *c; c++) *c = (char)toupper((unsigned char)*c);
        else if (firstcap) f->sugg[k][0] = (char)toupper((unsigned char)f->sugg[k][0]);
    }
    f->sugg_t = now;
}

/* ---------------- editing ---------------- */
static int is_wordch(char c) { return isalnum((unsigned char)c) || c == '\''; }

static void word_before(Flower *f, int pos, char *o, int n) {
    int s = pos;
    while (s > 0 && is_wordch(f->buf[s - 1])) s--;
    int L = pos - s;
    if (L > n - 1) L = n - 1;
    memcpy(o, f->buf + s, L);
    o[L] = 0;
}

static void refresh_pred(Flower *f) {
    char w[32];
    word_before(f, f->cur, w, sizeof w);
    predict(f, w);
}

static int limit(Flower *f) { int m = f->cap - 1; return f->maxlen > 0 && f->maxlen < m ? f->maxlen : m; }

static int insert_str(Flower *f, const char *s) {
    int n = (int)strlen(s);
    if (f->len + n > limit(f)) {
        f->reject_t = now;
        sfx(SFX_ERROR);
        if (f->maxlen <= 0) say("Text is full", C_RED);
        return 0;
    }
    memmove(f->buf + f->cur + n, f->buf + f->cur, f->len - f->cur + 1);
    memcpy(f->buf + f->cur, s, n);
    f->len += n;
    f->cur += n;
    return 1;
}

static void delete_back(Flower *f, int n) {
    if (f->cur < n) n = f->cur;
    if (n <= 0) return;
    memmove(f->buf + f->cur - n, f->buf + f->cur, f->len - f->cur + 1);
    f->cur -= n;
    f->len -= n;
}

static int autocap_here(Flower *f) {
    if (!(f->flags & FW_AUTOCAP)) return 0;
    int i = f->cur - 1;
    while (i >= 0 && f->buf[i] == ' ') i--;
    if (i < 0) return 1;
    return f->buf[i] == '.' || f->buf[i] == '!' || f->buf[i] == '?' || f->buf[i] == '\n';
}

static void finish_word(Flower *f) {
    char w[32];
    word_before(f, f->cur, w, sizeof w);
    if ((f->flags & FW_AUTOCAP) && (!strcmp(w, "i") || !strncmp(w, "i'", 2))) f->buf[f->cur - strlen(w)] = 'I';
    if ((f->flags & FW_PREDICT) && !(f->flags & FW_NOLEARN)) learn(w);
}

static int has_letters(const char *s) {
    if (!s) return 1;
    for (; *s; s++) if (isalpha((unsigned char)*s)) return 1;
    return 0;
}

void fw_init(Flower *f, char *buf, int cap, int flags, const char *done_label) {
    words_init();
    memset(f, 0, sizeof *f);
    f->buf = buf;
    f->cap = cap;
    f->flags = flags;
    f->done_label = done_label ? done_label : "done";
    f->buf[0] = 0;
    f->layer = (flags & FW_DIGITS) ? L_123 : (flags & FW_UPPER) ? L_CAPS : L_ABC;
    f->group = G_C;
    f->cur_x = -1;
    for (int i = 0; i < 4; i++) f->press_at[i] = -10;
    f->reject_t = -10;
}

void fw_set(Flower *f, const char *text) {
    int n = (int)strlen(text);
    if (n > f->cap - 1) n = f->cap - 1;
    memcpy(f->buf, text, n);
    f->buf[n] = 0;
    f->len = f->cur = n;
    f->cur_x = -1;
    f->scroll = 0;
    refresh_pred(f);
}

int fw_count_words(const char *s) {
    int n = 0, in = 0;
    for (; *s; s++) {
        int w = isalnum((unsigned char)*s) || *s == '\'';
        if (w && !in) n++;
        in = w;
    }
    return n;
}

static int pick_group(float ax, float ay) {
    float m = sqrtf(ax * ax + ay * ay);
    if (m < 0.5f) return G_C;
    float a = atan2f(ay, ax); /* 0 = right, +pi/2 = down */
    int sct = (int)floorf((a + 3.14159f / 8) / (3.14159f / 4)) & 7;
    static const int MAP[8] = {G_E, G_SE, G_S, G_SW, G_W, G_NW, G_N, G_NE};
    return MAP[sct];
}

static int upper_now(Flower *f) { return f->layer == L_SHIFT || f->layer == L_CAPS || (f->layer == L_ABC && autocap_here(f)); }

static char key_char(Flower *f, int g, int b) {
    const char *row = (f->layer == L_123 ? LAY_123 : LAY_ABC)[g];
    char c = row[b];
    if (upper_now(f) && f->layer != L_123) c = (char)toupper((unsigned char)c);
    return c;
}

/* the keyboard that is on the screen */
static Flower *seen;
static float seen_t = -1;
static int words(const Flower *f) { return (f->flags & FW_PREDICT) && !(f->flags & (FW_UPPER | FW_DIGITS)) && !f->allow; }
int fw_shown(void) { return seen && now - seen_t < 0.15f; }
int fw_active(void) { return fw_shown() && words(seen); }

void fw_say(const char *text) {
    char t[700];
    Flower *f = seen;
    if (!fw_active()) return;
    int n = snprintf(t, sizeof t - 1, "%s%s", f->cur > 0 && !strchr(" \n", f->buf[f->cur - 1]) ? " " : "", text);
    if (n > (int)sizeof t - 2) n = (int)sizeof t - 2;
    char *s = t + (t[0] == ' ');
    if (!(f->flags & FW_AUTOCAP)) {               /* an address, a search: no sentence */
        if (n > 1 && t[n - 1] == '.') t[--n] = 0;
        if (isupper((unsigned char)s[0]) && islower((unsigned char)s[1])) s[0] = (char)tolower((unsigned char)s[0]);
    } else if (f->cur > 0 && !autocap_here(f) && isupper((unsigned char)s[0]) && islower((unsigned char)s[1])) s[0] = (char)tolower((unsigned char)s[0]);
    insert_str(f, t);
    refresh_pred(f);
    sfx(SFX_SELECT);
}

int fw_input(Flower *f, Input *in) {
    float dt = in->dt;
    seen = f;
    seen_t = now;
    int r = FW_NONE;
    int ng = pick_group(in->ax, in->ay);
    if (ng != f->group) { f->group = ng; f->group_t = now; }

    static const uint32_t FB[4] = {B_CROSS, B_SQUARE, B_CIRCLE, B_TRIANGLE};
    for (int b = 0; b < 4; b++)
        if (in->pressed & FB[b]) {
            char c = key_char(f, f->group, b);
            f->press_at[b] = now;
            if (f->allow && !strchr(f->allow, c)) {
                char lc = (char)toupper((unsigned char)c);       /* key alphabet is upper case */
                if (strchr(f->allow, lc)) c = lc;
                else { f->reject_t = now; sfx(SFX_ERROR); continue; }
            }
            char s[2] = {c, 0};
            if (!is_wordch(c)) finish_word(f);
            if (insert_str(f, s)) r = FW_EDIT;
            if (f->layer == L_SHIFT) f->layer = L_ABC;
            refresh_pred(f);
        }

    if (in->pressed & B_RTRIGGER) {
        if (f->allow && !strchr(f->allow, ' ')) { f->reject_t = now; sfx(SFX_ERROR); }
        else if ((f->flags & FW_AUTOCAP) && f->cur >= 2 && f->buf[f->cur - 1] == ' ' && is_wordch(f->buf[f->cur - 2])) {
            delete_back(f, 1);
            insert_str(f, ". ");
            r = FW_EDIT;
        } else {
            finish_word(f);
            if (insert_str(f, " ")) r = FW_EDIT;
        }
        refresh_pred(f);
    }
    if (in->pressed & B_LTRIGGER) { delete_back(f, 1); f->del_hold = 0; f->del_rep = 0.42f; refresh_pred(f); r = FW_EDIT; }
    else if (in->held & B_LTRIGGER) {
        f->del_hold += dt;
        f->del_rep -= dt;
        if (f->del_rep <= 0) {
            if (f->del_hold > 1.6f) {
                int n = 0;
                while (f->cur - n > 0 && f->buf[f->cur - n - 1] == ' ') n++;
                while (f->cur - n > 0 && f->buf[f->cur - n - 1] != ' ' && f->buf[f->cur - n - 1] != '\n') n++;
                delete_back(f, n ? n : 1);
                f->del_rep = 0.16f;
            } else {
                delete_back(f, 1);
                f->del_rep = 0.05f;
            }
            refresh_pred(f);
            r = FW_EDIT;
        }
    }
    int mv = 0;
    if (in->pressed & B_LEFT) { mv = -1; f->mv_rep = 0.38f; }
    else if (in->pressed & B_RIGHT) { mv = 1; f->mv_rep = 0.38f; }
    else if (in->held & (B_LEFT | B_RIGHT)) {
        f->mv_rep -= dt;
        if (f->mv_rep <= 0) { mv = (in->held & B_LEFT) ? -1 : 1; f->mv_rep = 0.04f; }
    }
    if (mv) {
        f->cur += mv;
        if (f->cur < 0) f->cur = 0;
        if (f->cur > f->len) f->cur = f->len;
        refresh_pred(f);
    }
    if ((in->pressed & B_DOWN) && f->nsugg) { f->sugg_sel = (f->sugg_sel + 1) % f->nsugg; sfx(SFX_MOVE); }
    if ((in->pressed & B_UP) && f->nsugg) {
        char w[32];
        word_before(f, f->cur, w, sizeof w);
        delete_back(f, (int)strlen(w));
        insert_str(f, f->sugg[f->sugg_sel]);
        if (!(f->flags & FW_NOLEARN)) learn(f->sugg[f->sugg_sel]);
        insert_str(f, " ");
        f->press_at[0] = now;
        refresh_pred(f);
        sfx(SFX_SELECT);
        r = FW_EDIT;
    }
    if (in->pressed & B_SELECT) {
        if (f->flags & FW_UPPER) f->layer = f->layer == L_CAPS ? L_123 : L_CAPS;
        else if (has_letters(f->allow)) f->layer = (f->layer + 1) % 4;
        f->sel_hold = 0;
    }
    if ((f->flags & FW_CANCEL) && (in->held & B_SELECT)) {
        f->sel_hold += dt;
        if (f->sel_hold >= 0.6f) { f->sel_hold = -100; sfx(SFX_BACK); return FW_CANCELLED; }
    } else f->sel_hold = 0;

    if (f->flags & FW_MULTILINE) {         /* START: tap = new line, hold = done */
        if (in->held & B_START) {
            f->start_hold += dt;
            if (f->start_hold >= 0.7f) { f->start_hold = -100; finish_word(f); sfx(SFX_SELECT); return FW_DONE; }
        } else {
            if (f->start_hold > 0 && f->start_hold < 0.7f) { finish_word(f); if (insert_str(f, "\n")) r = FW_EDIT; refresh_pred(f); }
            f->start_hold = 0;
        }
    } else if (in->pressed & B_START) { finish_word(f); sfx(SFX_SELECT); return FW_DONE; }
    return r;
}

/* ---------------- drawing ---------------- */
static void draw_petal_cell(Flower *f, int g, float x, float y, float w, float h, int active) {
    const char *row = (f->layer == L_123 ? LAY_123 : LAY_ABC)[g];
    if (active) panel_sel(x, y, w, h, 7);
    else if (TH->light) {
        gfx_rrect(x, y, w, h, 7, RGBA(27, 21, 48, 150), RGBA(27, 21, 48, 150));
        gfx_rrect(x + 1, y + 1, w - 2, h - 2, 6, RGBA(255, 255, 255, 235), RGBA(248, 244, 255, 235));
    } else gfx_rrect(x, y, w, h, 7, RGBA(255, 255, 255, 18), RGBA(255, 255, 255, 10));
    float cx = x + w / 2;
    const Font *fn = active ? F_KEY : F_SMALL;
    float off = active ? 4 : 2;
    char s[2] = {0, 0};
    int up = upper_now(f) && f->layer != L_123;
#define KC(i) (s[0] = up ? (char)toupper((unsigned char)row[i]) : row[i], s)
#define KCOL(i) (f->allow && !strchr(f->allow, row[i]) && !strchr(f->allow, toupper((unsigned char)row[i])) ? col_alpha(btn_col(i), 0.25f) : btn_col(i))
    gfx_text(fn, cx, y + 10 + off * 0.2f, KC(3), KCOL(3), ALIGN_C);
    gfx_text(fn, x + 12, y + h / 2 + 4, KC(1), KCOL(1), ALIGN_C);
    gfx_text(fn, x + w - 12, y + h / 2 + 4, KC(2), KCOL(2), ALIGN_C);
    gfx_text(fn, cx, y + h - 3, KC(0), KCOL(0), ALIGN_C);
#undef KC
#undef KCOL
    if (g == G_C && !active) gfx_disc(cx, y + h / 2, 1.5f, C_FAINT);
}

void fw_draw_keys(Flower *f, float y0) {
    float dy = y0 - 150;
    /* suggestions */
    float sy = 150 + dy;
    calm(0, sy - 1, SCR_W, SCR_H - sy + 1);
    if (!(f->flags & FW_PREDICT)) {
        const char *hint = f->allow ? "only the bright characters can be typed here" : "";
        if (now - f->reject_t < 1.2f) gfx_text(F_SMALL, 12, sy + 11, f->maxlen > 0 && f->len >= f->maxlen ? "that is the full length" : "not allowed here", say_col(C_RED), ALIGN_L);
        else gfx_text(F_SMALL, 12, sy + 11, hint, C_FAINT, ALIGN_L);
    } else if (f->nsugg == 0) {
        gfx_text(F_SMALL, 12, sy + 11, "suggestions appear here as you type", C_FAINT, ALIGN_L);
    } else {
        float x = 10;
        for (int i = 0; i < f->nsugg; i++) {
            float ap = ease_back((now - f->sugg_t) * 5 - i * 0.15f);
            float w = gfx_text_w(F_BODY, f->sugg[i]) + (i == f->sugg_sel ? 34 : 18);
            gfx_layer(0, (1 - clamp01(ap)) * 6, clamp01(ap));
            if (i == f->sugg_sel) {
                gfx_rrect(x, sy, w, 17, 8.5f, C_PINK, C_VIOLET);
                dpad_icon(x + 11, sy + 8.5f, 1);
                gfx_text(F_BODY, x + 22, sy + 13, f->sugg[i], RGB(255, 255, 255), ALIGN_L);
            } else {
                if (TH->light) { gfx_rrect(x, sy, w, 17, 8.5f, TH->ink, TH->ink); gfx_rrect(x + 1, sy + 1, w - 2, 15, 7.5f, RGB(255, 255, 255), RGB(250, 247, 255)); }
                else gfx_rrect(x, sy, w, 17, 8.5f, RGBA(255, 255, 255, 30), RGBA(255, 255, 255, 18));
                gfx_text(F_BODY, x + 9, sy + 13, f->sugg[i], C_TEXT, ALIGN_L);
            }
            gfx_layer(0, 0, 1);
            x += w + 6;
        }
        gfx_text(F_SMALL, 470, sy + 11, "UP accept  DOWN next", C_FAINT, ALIGN_R);
    }

    /* petal grid */
    float gx = 8, gy = 170 + dy, cw = 74, chh = 31, gp = 2;
    for (int g = 0; g < NG; g++) {
        float x = gx + GRID_POS[g][1] * (cw + gp), y = gy + GRID_POS[g][0] * (chh + gp);
        draw_petal_cell(f, g, x, y, cw, chh, g == f->group);
    }
    /* lens for the active petal */
    float lcx = 296, lcy = 219 + dy;
    float tchg = ease_back((now - f->group_t) * 6);
    const char *row = (f->layer == L_123 ? LAY_123 : LAY_ABC)[f->group];
    static const float KX[4] = {0, -34, 34, 0}, KY[4] = {30, 0, 0, -30};
    fx_glow(lcx, lcy, 60, C_PINK, 0.12f);
    int up = upper_now(f) && f->layer != L_123;
    for (int b = 0; b < 4; b++) {
        float pp = clamp01(1 - (now - f->press_at[b]) * 5);
        float r = 15 * (0.85f + 0.15f * tchg) * (1 + 0.22f * pp);
        float x = lcx + KX[b] * (0.7f + 0.3f * tchg), y = lcy + KY[b] * (0.7f + 0.3f * tchg);
        char s[2] = {up ? (char)toupper((unsigned char)row[b]) : row[b], 0};
        int ok = !f->allow || strchr(f->allow, s[0]) || strchr(f->allow, toupper((unsigned char)s[0]));
        uint32_t c = ok ? btn_col(b) : col_mix(btn_col(b), C_FAINT, 0.7f);
        if (TH->light) gfx_disc(x + 2, y + 2, r, TH->ink);
        gfx_disc(x, y, r, c);
        if (pp > 0) fx_glow(x, y, r * 2.2f, c, 0.5f * pp);
        gfx_text(F_KEY, x, y + 5, s, ok ? RGB(255, 255, 255) : RGBA(255, 255, 255, 120), ALIGN_C);
        gfx_spr(BTN_SPR[b], x + r * 0.55f, y - r * 0.95f, 9, 9, RGBA(255, 255, 255, 220));
    }
    gfx_text(F_SMALL, lcx, lcy + 4, f->group == G_C ? "stick" : "", C_FAINT, ALIGN_C);

    /* legend */
    float lgx = 350, lgy = 172 + dy;
    const char *K[9], *V[9];
    int n = 0;
    char layers[24];
    if (f->flags & FW_UPPER) snprintf(layers, sizeof layers, "%s / %s", f->layer == L_123 ? "abc" : "123", f->layer == L_123 ? "now 123" : "now ABC");
    else if (!has_letters(f->allow)) snprintf(layers, sizeof layers, "digits only");
    else snprintf(layers, sizeof layers, "%s  (Abc 123)", LAYER_NAME[f->layer]);
    K[n] = "R"; V[n++] = (f->flags & FW_AUTOCAP) ? "space  x2 = ." : "space";
    K[n] = "L"; V[n++] = "delete (hold)";
    if (f->flags & FW_MULTILINE) { K[n] = "START"; V[n++] = "new line"; K[n] = "hold START"; V[n++] = f->done_label; }
    else { K[n] = "START"; V[n++] = f->done_label; }
    K[n] = "SELECT"; V[n++] = layers;
    K[n] = "<  >"; V[n++] = "cursor";
    if (f->flags & FW_CANCEL) { K[n] = "hold SELECT"; V[n++] = "cancel"; }
    if (words(f)) { K[n] = "hold R"; V[n++] = "talk"; }
    float step = n > 7 ? 11.8f : n > 6 ? 13.5f : 15;
    for (int i = 0; i < n; i++) {
        key_cap(lgx, lgy + i * step, K[i]);
        gfx_text(F_SMALL, lgx + gfx_text_w(F_SMALL, K[i]) + 12, lgy + i * step + 3.5f, V[i], C_DIM, ALIGN_L);
    }
}

const char *fw_layer_name(Flower *f) { return LAYER_NAME[f->layer]; }

void fw_draw_hold(Flower *f, float cx, float cy) {
    if (f->start_hold > 0.08f) {
        hold_ring(cx, cy, 22, f->start_hold / 0.7f, C_GREEN);
        gfx_text(F_SMALL, cx, cy + 4, f->done_label, say_col(C_GREEN), ALIGN_C);
    } else if (f->sel_hold > 0.1f) {
        hold_ring(cx, cy, 22, f->sel_hold / 0.6f, C_RED);
        gfx_text(F_SMALL, cx, cy + 4, "cancel", say_col(C_RED), ALIGN_C);
    }
}

/* ---------------- text drawing ---------------- */
static float ch_w(const Font *fn, char c) {
    int gi = (unsigned char)c - 32;
    if (gi < 0 || gi >= 95) gi = 0;
    return fn->g[gi].adv;
}

#define MAXL 2400
static int lstart[MAXL], nl;
static void layout(Flower *f, const Font *fn, float w) {
    nl = 0;
    int i = 0;
    lstart[nl++] = 0;
    while (i < f->len && nl < MAXL) {
        float acc = 0;
        int s = i, lastsp = -1;
        while (i < f->len && f->buf[i] != '\n') {
            acc += ch_w(fn, f->buf[i]);
            if (acc > w) break;
            if (f->buf[i] == ' ') lastsp = i;
            i++;
        }
        if (i < f->len && f->buf[i] == '\n') { i++; lstart[nl++] = i; continue; }
        if (i >= f->len) break;
        if (lastsp >= s) i = lastsp + 1;
        else if (i == s) i++;              /* a glyph wider than the box */
        lstart[nl++] = i;
    }
}

static float sub_w(Flower *f, const Font *fn, int a, int b) {
    float w = 0;
    for (int i = a; i < b && i < f->len; i++) {
        if (f->buf[i] == '\n') break;
        w += ch_w(fn, f->buf[i]);
    }
    return w;
}

void fw_draw_box(Flower *f, float x, float y, float w, float h, float lh, const char *placeholder) {
    const Font *fn = F_BODY;
    int vis = (int)(h / lh);
    if (vis < 1) vis = 1;
    layout(f, fn, w);
    int cl = nl - 1;
    for (int i = 0; i < nl; i++)
        if (lstart[i] <= f->cur && (i == nl - 1 || lstart[i + 1] > f->cur)) { cl = i; break; }
    if (cl < nl - 1 && lstart[cl + 1] == f->cur && f->cur > 0 && f->buf[f->cur - 1] != '\n') cl++;
    float want = cl - (vis - 2);
    if (want < 0) want = 0;
    f->scroll = approach(f->scroll, want, 1 / 60.f, 16);
    gfx_clip((int)x - 4, (int)y - 2, (int)w + 8, (int)h + 4);
    int first = (int)f->scroll;
    for (int l = first; l < nl && l < first + vis + 1; l++) {
        int a = lstart[l], b = (l + 1 < nl) ? lstart[l + 1] : f->len;
        char line[256];
        int n = b - a;
        if (n > 255) n = 255;
        memcpy(line, f->buf + a, n);
        line[n] = 0;
        char *nlc = strchr(line, '\n');
        if (nlc) *nlc = 0;
        gfx_text(fn, x, y + 10 + (l - f->scroll) * lh, line, C_TEXT, ALIGN_L);
    }
    float cxp = x + sub_w(f, fn, lstart[cl], f->cur), cyp = y + (cl - f->scroll) * lh;
    if (f->cur_x < 0) { f->cur_x = cxp; f->cur_y = cyp; }
    f->cur_x = approach(f->cur_x, cxp, 1 / 60.f, 30);
    f->cur_y = approach(f->cur_y, cyp, 1 / 60.f, 30);
    float blink = 0.55f + 0.45f * cosf(now * 6);
    gfx_rect(f->cur_x, f->cur_y, 1.6f, 13, col_alpha(C_PINK, blink));
    fx_glow(f->cur_x, f->cur_y + 6, 8, C_PINK, 0.25f * blink);
    if (!f->len && placeholder) gfx_text(fn, x + 4, y + 10, placeholder, C_FAINT, ALIGN_L);
    gfx_noclip();
}

void fw_draw_field(Flower *f, float x, float y, float w, float h, const char *placeholder) {
    if (TH->light) {
        gfx_rrect(x, y, w, h, 7, TH->ink, TH->ink);
        gfx_rrect(x + 1.5f, y + 1.5f, w - 3, h - 3, 6, RGB(255, 255, 255), RGB(250, 248, 255));
    } else {
        gfx_rrect(x, y, w, h, 7, RGBA(0, 0, 0, 90), RGBA(0, 0, 0, 60));
        gfx_rrect_line(x, y, w, h, 7, 1.2f, col_alpha(C_PINK, 0.7f));
    }
    if (now - f->reject_t < 0.25f) gfx_rrect_line(x - 1, y - 1, w + 2, h + 2, 8, 2, C_RED);
    const Font *fn = h >= 26 ? F_HEAD : F_BODY;
    float pad = 10, tw = w - 2 * pad;
    float cxw = sub_w(f, fn, 0, f->cur), total = sub_w(f, fn, 0, f->len);
    float want = f->hs;
    if (cxw - want > tw - 8) want = cxw - tw + 8;
    if (cxw - want < 8) want = cxw - 8;
    if (want > total - tw + 8) want = total - tw + 8;
    if (want < 0) want = 0;
    f->hs = approach(f->hs, want, 1 / 60.f, 20);
    float base = y + h / 2 + (fn == F_HEAD ? 6 : 4.5f);
    gfx_clip((int)(x + 4), (int)y, (int)(w - 8), (int)h);
    if (f->len) gfx_text(fn, x + pad - f->hs, base, f->buf, C_TEXT, ALIGN_L);
    else if (placeholder) gfx_text(F_BODY, x + pad, y + h / 2 + 4.5f, placeholder, C_FAINT, ALIGN_L);
    float blink = 0.55f + 0.45f * cosf(now * 6);
    float cx = x + pad - f->hs + cxw;
    gfx_rect(cx, y + h / 2 - (fn == F_HEAD ? 9 : 7), 1.8f, fn == F_HEAD ? 18 : 14, col_alpha(C_PINK, blink));
    gfx_noclip();
}
