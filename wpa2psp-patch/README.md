# Two small patches for wpa2psp

[wpa2psp](https://github.com/Kethen/wpa2psp) teaches the PSP's firmware 6.61 to join a WPA2 (AES) network. It is not our work. Its readme gives the credit
to **@moment0253**, who took the PSP's Wi-Fi library apart and wrote `wpa2.c`, and to **Acid_Snake** (github.com/JoseAaronLopezGarcia), whose custom firmware
ARK-4 that file comes from; **Kethen** made it a plugin for 6.61 PRO. Licence: **GPL-3.0** (`LICENSE` in that repository). These
patches are under the same licence. ANY ENGINE is a separate program: it neither contains nor links the plugin, it only looks in
memory whether it is loaded.

Against commit `7e6f2b967bdfff8e8fdf8645c5a9fa089262b73b` (25 June 2025):

| Patch | What it does |
|---|---|
| `1-patch-only-when-it-fits.patch` | `main.c`. (1) The Wi-Fi library is changed only when it is large enough to hold every byte the plugin writes. (2) The start-module handler from before is called only if there is one. The SDK returns NULL when no other plugin set one, and calling that would crash the PSP at start-up |
| `2-build-without-docker.patch` | `Makefile`. Uses the custom firmware's SDK files that already lie in the repository, so a plain pspdev can build it |

```bash
git clone https://github.com/Kethen/wpa2psp && cd wpa2psp
git checkout 7e6f2b967bdfff8e8fdf8645c5a9fa089262b73b
git apply ../1-patch-only-when-it-fits.patch ../2-build-without-docker.patch
make            # wpa2psp.prx
```

The result goes to `ms0:/SEPLUGINS/`, with the line `ms0:/seplugins/wpa2psp.prx 1` in `GAME.TXT`. It is active after the custom firmware's
launcher has run, so once after every full power-off.

Used since 21 December 2026 on one PSP-3000 with 6.61 and LME, on two WPA2 networks. Neither check was ever seen to be needed there: they
are precautions. Nobody has offered them to the original project yet.
