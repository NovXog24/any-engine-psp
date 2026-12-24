/* SETUP, Find Wi-Fi (scr_wifi.c): a full-screen sheet of the SETUP page */
#pragma once
void wifi_open(void);                  /* opens the list and starts looking */
int wifi_is_open(void);
void wifi_input(Input *in);
void wifi_draw(void);
