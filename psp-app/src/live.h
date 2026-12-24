/* The live link to the Toughbook: its pictures and its sound come down, this PSP's buttons go up, all over one
 * protected connection that stays open (novid_live.py is the other end). One view at a time.
 *
 * live.c runs the connection on its own thread, stream.c decodes the pictures, sound.c plays. Everything declared
 * here is for the UI thread, except lv_got. */
#pragma once

enum {
    LV_OFF,
    LV_JOINING,      /* connecting, or waiting for the Toughbook's yes */
    LV_ON,
    LV_REFUSED,      /* lv_status() = its HTTP answer, 0 = the key was refused; lv_why() = its words */
    LV_ENDED,        /* the Toughbook ended it: lv_why() says why */
    LV_LOST          /* the connection broke: lv_why() */
};
void lv_open(const char *query);        /* "src=web&url=..."; ends the view before it */
void lv_close(void);
int lv_state(void);
int lv_status(void);
const char *lv_why(void);
void lv_stop_all(void);                 /* the program ends */

/* what the Toughbook says about the view: key=value lines, sent when something changed */
int lv_news(void);                      /* counts them */
const char *lv_get(const char *key);    /* "" when it said nothing; good until the next call */
int lv_num(const char *key);
int lv_said(char *out, int n);          /* one line for the owner: 1, 2 = something failed, 0 = nothing new */

/* this PSP's buttons; places are in the picture's 480 x 272 */
enum { LB_LEFT = 1, LB_RIGHT = 2, LB_MIDDLE = 4 };
void lv_point(float x, float y, int buttons);
void lv_scroll(int dx, int dy);
enum { KEY_UP_, KEY_DOWN_, KEY_TAP_ };
void lv_key(const char *name, int how);
int lv_text(const char *utf8);          /* 0: too much is waiting */
int lv_do(const char *fmt, ...);
int lv_waiting(void);                   /* something has not gone out yet (test harness) */

#define LV_WHOLE 0x10000                /* ... and it was of no use: a whole one, please */
void lv_got(unsigned number);           /* any thread: this picture is used up */
