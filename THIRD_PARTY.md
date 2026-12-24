# Work of other people in this project

Everything not listed here was written for this project. The full licence texts are in `LICENSES/`.

## Inside this repository

| What | Where | Version | Licence |
|---|---|---|---|
| [Mbed TLS](https://github.com/Mbed-TLS/mbedtls), a small part | `psp-app/src/tls/` (all but `novid_tls_config.h`) | 2.28.8 | Apache-2.0 **or** GPL-2.0-or-later (`psp-app/src/tls/LICENSE`). Used under Apache-2.0 |
| Word list from [wordfreq](https://github.com/rspeer/wordfreq) | `psp-app/src/dict.h` (9,023 words with how common they are) | 3.1.1 | **CC BY-SA 4.0**. This one file stays under that licence, also when the rest has another one. wordfreq's own code is Apache-2.0 and is not included |
| [Inter](https://github.com/rsms/inter) (SemiBold, Medium, Bold, Display Bold, Display Black), drawn into a picture | `psp-app/src/atlas.h`, `atlas.png` | 4.0 | SIL Open Font License 1.1 |
| [JetBrains Mono](https://github.com/JetBrains/JetBrainsMono) Medium, drawn into the same picture | the same | 2.304 | SIL Open Font License 1.1 |
| [Lexend](https://github.com/googlefonts/lexend) | `relay/card/lexend.woff2` | 1.007 | SIL Open Font License 1.1 |
| [TweetNaCl.js](https://github.com/dchest/tweetnacl-js), `nacl-fast.min.js`, unchanged | `relay/card/nacl.js` | 1.0.3 | public domain (Unlicense) |
| Two patches for [wpa2psp](https://github.com/Kethen/wpa2psp) | `wpa2psp-patch/` | commit `7e6f2b9` | **GPL-3.0**, like the plugin. The plugin itself is not included |

## Linked into `EBOOT.PBP` by the toolchain

They are not in this repository, but they are in every built program, so whoever publishes an `EBOOT.PBP` has to name them.

| What | Version | Licence |
|---|---|---|
| [PSPSDK](https://github.com/pspdev/pspsdk) | commit `6958d67` | BSD style |
| [newlib](https://github.com/pspdev/newlib) (C library for the PSP) | commit `2a0f1a4` | several BSD-style licences |
| [libjpeg-turbo](https://libjpeg-turbo.org) | 3.1.3 | IJG and BSD 3-clause. "This software is based in part on the work of the Independent JPEG Group." |
| [libpng](http://www.libpng.org) | 1.6.53 | PNG Reference Library License 2 |
| [zlib](https://zlib.net) | 1.3.1 | zlib licence |
| GCC's runtime (libgcc) | 15.2.0 | GPL-3.0 with the GCC Runtime Library Exception: no duties for the program |

## Needed or used, but not included

| What | For | Licence |
|---|---|---|
| [wpa2psp](https://github.com/Kethen/wpa2psp): `wpa2.c` by @moment0253, who worked out how the PSP's firmware can be taught WPA2; taken from the custom firmware ARK-4 by Acid_Snake (github.com/JoseAaronLopezGarcia); made into a plugin for 6.61 PRO by Kethen | WPA2 on firmware 6.61 | GPL-3.0 |
| LME custom firmware for 6.61 | running homebrew at all | see its own project |
| Python, Pillow, `audioop-lts`, certifi, numpy, ONNX Runtime | the server | PSF, MIT-CMU, PSF, MPL-2.0, BSD, MIT |
| Google Chrome or Chromium, Spotify, ffmpeg, Ollama, Jellyfin | separate programs on the computer | their own |
| Parakeet TDT-CTC 110M by NVIDIA, int8 for ONNX by VocaHQ | speech to text | CC-BY-4.0 |
| PPSSPP | a test | GPL-2.0-or-later |

## Learned from

- `psp-app/src/wpa2look.h` looks for the 20 bytes that wpa2psp writes. The place comes from that plugin's source; the bytes are the
  standard description of a WPA2 network (IEEE 802.11).
- The numbers of three Wi-Fi scan calls in `psp-app/src/scan_stubs.S` are the ones that the
  [pspautotests](https://github.com/hrydgard/pspautotests) project checked on a real PSP.
- IMA ADPCM, QR codes, XSalsa20-Poly1305 and TLS are public standards; the code for them here is this project's own, except for Mbed TLS and TweetNaCl.js.

PSP, PlayStation, Spotify, iCloud, Chrome, Windows and Toughbook are trademarks of their owners. This project is not connected to any of them.
