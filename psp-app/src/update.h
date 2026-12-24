/* New versions of ANY ENGINE come from the Toughbook over the Wi-Fi. As soon as the Toughbook answers, its list is read, and
 * again every few minutes while HOME is shown; is a newer version in it, HOME shows a card: X puts it on the card, the old program stays there as EBOOT.OLD. */
#pragma once
#include "ui.h"

void up_tick(void);                 /* every frame */
extern float up_again;              /* seconds on HOME until it looks into the list once more */
int up_open(void);                  /* the card is wanted: on HOME it has the buttons */
void up_input(Input *in);
void up_draw(void);
void up_look(void);                 /* SETUP: read the list again now, and show the card if there is something */
void up_text(char *o, int n);       /* SETUP's line */

/* scr_games.c does the work: it has the list and the installer */
int games_newer(char *ver, int n);  /* 1 a newer version is in the list (its number), 0 none, -1 the list was not read yet, -2 it could not be read */
void games_reread(void);
void games_get_newer(void);
enum { GS_NONE, GS_RUNS, GS_DONE, GS_FAILED };
int games_self(float *frac);        /* how the new version gets on */
void games_self_stop(void);
