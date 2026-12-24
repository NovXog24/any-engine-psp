/* Shared UI layer: fonts, looks, animation helpers, widgets, input, shared services. */
#pragma once
#include <stdint.h>
#include <math.h>
#include "gfx.h"
#include "plat.h"

#define F_SMALL (&F_SMALL_DATA)
#define F_BODY (&F_BODY_DATA)
#define F_HEAD (&F_HEAD_DATA)
#define F_BIG (&F_BIG_DATA)
#define F_MONO (&F_MONO_DATA)
#define F_TITLE (&F_TITLE_DATA)
#define F_KEY (&F_KEY_DATA)

typedef struct {
    const char *name;
    int light;                         /* 1 = light paper ground */
    int cut;                           /* 1 = cut-paper shapes + the art5.c ground (WHITE SHARDS) */
    uint32_t bg0, bg1;                 /* background gradient */
    uint32_t panel_t, panel_b, line;   /* cards */
    uint32_t ink, shadow;              /* outline + hard shadow (light themes) */
    uint32_t text, dim, faint;
    uint32_t acc, acc_hi, acc2;        /* primary, primary light, secondary */
    uint32_t good, warn, bad, info;
    uint32_t on_acc;                   /* text on an accent fill */
    uint32_t pal[12];                  /* art palette (drawing + decorations) */
} Theme;

extern const Theme *TH;
extern int theme_idx;
enum { LOOK_SHARDS, LOOK_V4, LOOK_PINK = LOOK_V4 + 2, NTHEMES };   /* 5.0's WHITE SHARDS, v4's looks 0..2: the last one is PINK NOIR */
void theme_set(int i);
const Theme *theme_get(int i);
uint32_t say_col(uint32_t c);          /* a status colour, dark enough to be text */
void draw_background(float t);        /* animated live background for the current theme */

#define C_BG0 (TH->bg0)
#define C_BG1 (TH->bg1)
#define C_PANEL_T (TH->panel_t)
#define C_PANEL_B (TH->panel_b)
#define C_LINE (TH->line)
#define C_TEXT (TH->text)
#define C_DIM (TH->dim)
#define C_FAINT (TH->faint)
#define C_PINK (TH->acc)
#define C_PINK2 (TH->acc_hi)
#define C_VIOLET (TH->acc2)
#define C_GREEN (TH->good)
#define C_AMBER (TH->warn)
#define C_RED (TH->bad)
#define C_BLUE (TH->info)

void cpu_want(int who, int on);        /* 333 MHz while anyone wants it: 1 a live view */

/* ---- time + animation ---- */
extern float now;
static inline float clamp01(float x) { return x < 0 ? 0 : x > 1 ? 1 : x; }
static inline float ease_out(float t) { t = clamp01(t); float u = 1 - t; return 1 - u * u * u; }
static inline float ease_back(float t) {
    t = clamp01(t);
    const float c1 = 1.70158f, c3 = c1 + 1;
    float u = t - 1;
    return 1 + c3 * u * u * u + c1 * u * u;
}
static inline float approach(float cur, float target, float dt, float speed) {
    return cur + (target - cur) * (1 - expf(-speed * dt));
}
uint32_t hsv(float h, float s, float v, float a); /* h in turns */
extern float frame_dt;                 /* dt of the current frame (0 during harness syncs) */

/* ---- input ---- */
typedef struct {
    uint32_t held, pressed, released;
    float ax, ay;   /* analog -1..1, deadzone applied */
    float dt;
} Input;

/* key repeat helper: returns -1/+1 on press and while held (after `delay`, every `rate` s) */
typedef struct { float t; } Repeat;
int key_repeat(Repeat *r, Input *in, uint32_t neg, uint32_t pos, float delay, float rate);

/* ---- widgets ---- */
void fx_glow(float cx, float cy, float r, uint32_t c, float strength); /* adapts to light/dark */
void panel(float x, float y, float w, float h);
void panel_sel(float x, float y, float w, float h, float r);   /* highlighted card */
float chip(float x, float y, const char *s, uint32_t c, int align);
void label(float x, float y, const char *s);
void plate_text(float x, float y, const char *s, int align);   /* small text on the ground: brings its own plate */
void bar(float x, float y, float w, float h, float frac, uint32_t c1, uint32_t c2);
void orb(float cx, float cy, float r, uint32_t c);
void btn_icon(float cx, float cy, const Spr *s, uint32_t c);
void key_cap(float x, float cy, const char *s);
void dpad_icon(float cx, float cy, int lit); /* lit: bit0 up,1 right,2 down,3 left */
void hold_ring(float cx, float cy, float r, float frac, uint32_t c);
uint32_t btn_col(int b); /* 0 cross 1 square 2 circle 3 triangle */
extern const Spr *BTN_SPR[4];
void sheet_bar(const Spr *ic, const char *title, const char *right);   /* 24 px title bar of a full-screen sheet */
void over_bar(float y, float h, int top);                              /* bar for controls on top of a live picture */
void calm(float x, float y, float w, float h);
void field_box(float x, float y, float w, float h, int focus);         /* input field / picture frame */
void net_card(float x, float y, float w, float h);                     /* what is wrong with the connection + the next step */
void spinner(float cx, float cy, float r, uint32_t c);                 /* orbiting dots */
float seg_tabs(float x, float y, const char *const *names, int n, int sel, float *anim); /* returns width */
void scroll_thumb(float x, float y, float h, float view, float content, float pos);
void cover_placeholder(float x, float y, float s, const char *seed, const Spr *ic);
void message_card(float x, float y, float w, float h, const Spr *ic, uint32_t c, const char *title, const char *body);
float hint_btn(float x, float cy, int b, const char *txt);             /* face-button hint, returns next x */
float hint_key(float x, float cy, const char *key, const char *txt);    /* key-cap hint, returns next x */
void eq_bars(float x, float y, float w, float h, float level, int playing, uint32_t c);

/* background transfers shown in the footer (game install, music download) */
enum { XF_GAMES, XF_MUSIC, NXF };
void xfer_report(int owner, const char *label, float frac);   /* frac < 0: size unknown */
void xfer_done(int owner);

/* toast (red = error, also plays the error sound) */
void say(const char *msg, uint32_t col);
void say_clear(void);
void silence_say(const char *text);     /* a message for SILENCE, spoken instead of written */
void silence_go(const char *go);        /* "web youtube.com", "desk", "spotify" ...: that page opens */
void games_show(const char *id);        /* GAMES opens on this game of the Toughbook's list */

/* safe save: write to .tmp, then replace */
int save_file(const char *path, const void *data, int len);
int put_back(const char *path, const void *data, int len);   /* theme.c: a whole .tmp back to its place */
char *load_file(const char *path, int *len); /* malloc'd, NUL terminated */

/* card paths (base = ms0:/PSP/GAME/ANY_ENGINE/, root = ms0:/) */
extern char P_BASE[256], P_NOTES[300], P_DRAW[300];
extern char P_CHATS[300], P_COVERS[300], P_GAMEDIR[300], P_MUSIC[300];

/* ---- settings: config.txt ---- */
typedef struct {
    char relay_ip[40];
    int relay_port;
    char relay_key[16];
    char link_id[24], link_key[68];   /* this PSP's own key for the protected link; put on the card by the Toughbook */
    char link_off[24];    /* the link_id that is not used any more: a typed pairing key works in its place */
    char wifi_profile[64];
    int wifi_auto;        /* 1 = Wi-Fi comes on when a screen wants it; 0 = off until connected by hand */
    int sound, volume;    /* navigation sounds on/off, volume 0..10 */
    char card_page[24];   /* PC-AI.html as it was put on this card: "size|check number" */
    char wifi_next[40];   /* Find Wi-Fi: the network the owner is about to add in the PSP's Settings ("" = none) */
} Settings;
extern Settings CFG;
void config_save(void);

/* ---- sounds (sfx in audio.h; declared here so every screen can tick) ---- */
enum { SFX_MOVE, SFX_SELECT, SFX_BACK, SFX_ERROR, NSFX };
void sfx(int kind);

/* ---- small utilities (util.c) ---- */
void str_copy(char *d, int n, const char *s);
void ascii_clean(char *d, int n, const char *s);          /* UTF-8 -> printable ASCII ('?' per char) */
void url_encode(char *d, int n, const char *s);
int ip_is_lan(const char *ip);                     /* dotted IPv4 in 10/8, 172.16/12, 192.168/16, 169.254/16, 127/8 */
void safe_name(char *d, int n, const char *s);           /* FAT-safe ASCII file name part */
int mkdirs(const char *path);                             /* mkdir -p (only below plat_root()) */
void fmt_time(char *d, int n, float sec);                 /* m:ss */
void fmt_size(char *d, int n, double bytes);              /* 12 KB / 3.4 MB */
int text_wrap(const Font *f, const char *s, int len, float w, int *starts, int *lens, int max); /* line breaks */
const char *next_line(const char *s, char *out, int n);  /* copy one line, return the next or NULL */
uint32_t hash_str(const char *s);

/* ---- navigation (app.c) ---- */
/* L / R step through the first PG_WEB pages. WEB to FILM are the live view (scr_view.c), full screen. NOTES and DRAW are
 * kept on the START map's second page. */
#define APP_VERSION "6.4"
#define APP_NAME "ANY ENGINE " APP_VERSION      /* the relay hears it as X-AE-App */
enum { PG_HOME, PG_SILENCE, PG_GAMES, PG_MOVIES, PG_MUSIC, PG_SETUP, PG_WEB, PG_SCREEN, PG_SPOTIFY, PG_ICLOUD, PG_FILM, PG_NOTES, PG_DRAW, NPAGES };
void go_page(int p);
int cur_page(void);

/* screens implemented in notes.c / draw.c */
void notes_init(void);
void notes_screen(float enter);          /* browse view */
int notes_input(Input *in);              /* returns 1 if it consumed nav */
int notes_modal(void);
void notes_modal_draw(void);
void notes_modal_input(Input *in);

void draw_init(void);
void draw_screen(float enter);
int draw_input(Input *in);
int draw_modal(void);
void draw_modal_draw(void);
void draw_modal_input(Input *in);

/* the other screens: a page table entry each (scr_*.c) */
typedef struct {
    void (*init)(void);
    void (*enter)(void);                   /* page became current */
    void (*draw)(float enter);             /* content area 0..480 x 36..244 */
    void (*input)(Input *in);
    int (*modal)(void);                    /* full-screen mode (no header / footer / L-R paging) */
    void (*modal_draw)(void);
    void (*modal_input)(Input *in);
    int (*wants_net)(void);                /* page is a network screen right now */
    float (*hints)(float x);               /* footer hints, returns the x after them */
    int (*busy)(void);                     /* harness: work in flight that will finish by itself */
    void (*tick)(float dt);                /* every frame, current page or not (background transfers) */
} PageOps;
extern const PageOps HOME_PAGE, SETUP_PAGE, SILENCE_PAGE, GAMES_PAGE, MOVIES_PAGE, MUSIC_PAGE, WEB_PAGE, VIEW_PAGE;
