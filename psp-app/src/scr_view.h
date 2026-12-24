/* The live view (scr_view.c): WEB, TOUGHBOOK, SPOTIFY, iCLOUD and the film player are the same full-screen page. */
#pragma once
void view_web(const char *address);                           /* WEB, at this address or with these search words */
void view_film(const char *id, const char *title, int at);    /* at: second to start with, -1 = where it was left */
/* voice.c: what spoken words are for here: "web", "desk"; "" = the buttons are a game's now; NULL = nothing here */
const char *view_voice(void);
void view_say(const char *text, const char *go);
void view_state(char *o, int n);                              /* test harness */
