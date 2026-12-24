/* The drawn part of v5: the WHITE SHARDS look (ground, windows, plates) and the drawings on HOME.
 * Everything a different look would change is in theme.c (colours, widgets) and art5.c (shapes, motion). */
#pragma once
#include "ui.h"

/* WHITE SHARDS ground: folded white paper; small windows open in it around whatever is selected */
void art_ground(float t);
void art_focus(float x, float y, float w, float h);   /* the selected item, once per frame while it is drawn */
void art_plate(float x, float y, float w, float h, int sel);  /* cut paper with pen lines that run past the corners */
void art_ear(float x, float y, float s, uint32_t c);   /* a folded corner at the top right (x = right edge) */

/* drawings, used by every look (ink = line colour, lit 0..1 = selected) */
void art_globe(float cx, float cy, float r, float lit);
void art_toughbook(float cx, float cy, float w, float lit);
enum { AI_SILENCE, AI_GAMES, AI_MUSIC, AI_NOTES, AI_DRAW, AI_SETUP, AI_WEB, AI_TOUGHBOOK, AI_HOME, AI_MORE, AI_FILM, AI_CLOUD };
void art_icon(int id, float cx, float cy, float s, float lit);
void art_wave(float x, float y, float w, float h, float lit);   /* SILENCE: a flat line that starts to speak when lit */
void art_pen(uint32_t c);              /* pen colour for the next drawings; 0 = the look's own */
float art_word(float x, float y, float h, const char *s, uint32_t c);   /* pen lettering, capitals only; returns the width */
float art_word_w(float h, const char *s);
