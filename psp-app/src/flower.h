/* FLOWER keyboard - the reusable text-entry component (notes editor, SILENCE compose, relay address,
 * pairing key, web address / typing, PIN).
 *
 * The analog stick picks one of 9 petals (centre = stick released); each petal holds 4 characters on
 * X / SQUARE / CIRCLE / TRIANGLE. The centre petal holds e t a o, so a large share of typing needs no
 * stick at all.
 *   R = space (prose: double space = ". ")     L = delete (hold to repeat, then whole words)
 *   UP = accept suggestion   DOWN = next suggestion   LEFT / RIGHT = move the cursor
 *   SELECT = abc > Abc > ABC > 123   (hold SELECT = cancel, for fields that allow it)
 *   START: multi-line = new line, hold START = done;  single line: START = done */
#pragma once
#include "ui.h"

enum {
    FW_MULTILINE = 1,   /* START types a new line; hold START finishes */
    FW_PREDICT = 2,     /* word suggestions (dictionary + learned words) */
    FW_AUTOCAP = 4,     /* prose: capital after . ! ?, "i" -> "I", double space -> ". " */
    FW_UPPER = 8,       /* upper case + digits only (pairing key) */
    FW_DIGITS = 16,     /* start on the 123 layer (addresses, PIN) */
    FW_CANCEL = 32,     /* hold SELECT cancels */
    FW_NOLEARN = 64     /* suggestions only: typed words are never added to NOTES/userwords.txt (web sheets) */
};
enum { FW_NONE, FW_EDIT, FW_DONE, FW_CANCELLED };

typedef struct {
    char *buf;
    int cap, len, cur, flags, layer, maxlen;
    const char *allow;          /* allowed characters (NULL = printable ASCII) */
    const char *done_label;     /* "save", "send", "open", "pair", ... */
    /* private */
    char sugg[3][32];
    int nsugg, sugg_sel, group;
    float sugg_t, start_hold, sel_hold, del_hold, del_rep, mv_rep, press_at[4], group_t, reject_t, hs;
    float cur_x, cur_y, scroll;
} Flower;

void fw_init(Flower *f, char *buf, int cap, int flags, const char *done_label);
void fw_set(Flower *f, const char *text);
int fw_input(Flower *f, Input *in);           /* FW_NONE / FW_EDIT / FW_DONE / FW_CANCELLED */
void fw_draw_keys(Flower *f, float y);        /* suggestions, petal grid, lens, legend: y .. y+122 */
void fw_draw_box(Flower *f, float x, float y, float w, float h, float lh, const char *placeholder); /* wrapped text + cursor */
void fw_draw_field(Flower *f, float x, float y, float w, float h, const char *placeholder);  /* one-line field */
void fw_draw_hold(Flower *f, float cx, float cy);  /* ring while START (done) or SELECT (cancel) is held */
const char *fw_layer_name(Flower *f);         /* "abc" "Abc" "ABC" "123" (for a layer pill) */
int fw_shown(void);                           /* a keyboard is on the screen */
int fw_active(void);                          /* and it is one for words: not for digits, a key, a password */
void fw_say(const char *text);                /* spoken words, at the cursor */
void fw_save_words(void);                     /* persist learned words (NOTES/userwords.txt) */
int fw_count_words(const char *s);
