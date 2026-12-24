/* Hold SQUARE and talk, on every page; in the keyboard hold R (voice.c). The microphone works only while the button is
 * held. The sound goes over this PSP's own protected link to the Toughbook, which turns it into words by itself;
 * nothing of it is kept anywhere. */
#pragma once
#include "ui.h"

void voice_input(Input *in, int may);   /* once a frame, before the pages: takes the buttons that belong to the voice */
void voice_draw(void);                  /* above everything else */
int voice_quiet(void);                  /* the microphone listens: other sounds are away or low */
int voice_wants_net(void);
void voice_state(char *o, int n);       /* test harness */
