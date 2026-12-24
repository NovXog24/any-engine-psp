/* Websites worth going to, sorted by what they have: a list the Toughbook keeps (sites.txt beside relay.py). X opens
 * the chosen one in WEB; what is downloaded there goes to GAMES, MOVIES or MUSIC by itself. */
#pragma once
#include "ui.h"
typedef struct { char group[28], name[44], since[16], what[120], url[150]; } Site;
typedef struct {
    const char *kind;                          /* "games" or "films" */
    Site *s;
    int n, state, ticket, sel;                 /* state: 0 not loaded, 1 loading, 2 there, -1 error */
    float scroll;
    Repeat rep;
    char err[120], buf[12288];
} Sites;
void sites_tick(Sites *l);                     /* while the list is on screen */
void sites_input(Sites *l, Input *in);         /* up / down, X; TRIANGLE loads it again */
void sites_draw(Sites *l, float enter);        /* 10..470 x 64..242 */
int sites_busy(const Sites *l);
