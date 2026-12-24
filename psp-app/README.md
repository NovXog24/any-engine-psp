# ANY ENGINE 6.4, the PSP program

One file, `EBOOT.PBP`, written in C for the PSP-3000 on custom firmware. It turns the PSP into a screen, a remote and a
microphone for a computer at home (called "the Toughbook" everywhere in the app, because that is what it was built on).

The PSP does not run Chrome or Spotify. They run on the computer; the PSP shows them live, plays their sound and sends
its buttons back. What does run on the PSP itself: the whole interface, the TLS connection, picture decoding, sound, the
microphone, the keyboard with word prediction, the MP3 player, the game installer, NOTES and DRAW.

## What it does

| Screen | What happens |
|---|---|
| WEB | a real Chrome on the computer, seen and steered from the PSP: search, video, sound, downloads |
| TOUGHBOOK | the computer's whole screen, with zoom, mouse, clicks and typing |
| PC AI | a chat with an AI that runs on your own computer (Ollama is enough) |
| GAMES | installs homebrew from your own list or from a site opened in WEB, straight onto the memory card |
| MOVIES | the computer plays a film in any format, the PSP shows it with sound |
| MUSIC | Spotify's window from the computer, your own music files, and an MP3 player for songs on the card |
| ICLOUD | the iCloud website in the computer's browser, always behind a PIN |
| SETUP | Wi-Fi, networks in range, address, key, look |

Also: hold SQUARE on any page and talk (speech becomes text on your own computer), a character "flower" keyboard for the
analog stick, NOTES, DRAW, and updates that arrive over the Wi-Fi.

## Build

You need the free PSP toolchain [pspdev](https://github.com/pspdev/pspdev). This version was built with the release of
December 2026 (psp-gcc 15.2.0; exact commits in [docs/NOTES.md](../docs/NOTES.md)).

```bash
export PSPDEV=/path/to/pspdev PATH=/path/to/pspdev/bin:$PATH
./build.sh
```

It takes about 10 seconds and ends with `import table: OK` and the file's SHA-256. If your server has a fixed address, you
can build it in: `./build.sh HOME_SERVER=192.168.1.50`.

**Always look at the import table line.** A PSP links its system calls by position. If two libraries' stubs overlap, the
program starts on an emulator and calls the wrong functions on the real machine. `test/imports.py` catches that.

## Install

1. The PSP needs custom firmware. This one runs 6.61 with LME; its launcher is started by hand after every full power-off.
2. Copy `EBOOT.PBP` to `ms0:/PSP/GAME/ANY_ENGINE/EBOOT.PBP` on the memory card.
3. For a WPA2 network the PSP also needs the plugin [wpa2psp](https://github.com/Kethen/wpa2psp) (GPL-3.0, by Kethen; not
   part of this program). The PSP's own firmware only knows WEP and WPA. SETUP says whether the plugin is loaded.
4. The PSP's radio is 802.11b on 2.4 GHz. A 5 GHz-only network never shows up in its list.

The app is a plain user-mode program: no kernel calls, no plugin of its own, nothing in the firmware is touched. It
writes only into its own folder, `MUSIC/`, the folder of a game you install, and `PC-AI.html` in the card's root when
the server offers that page. `PSP/SAVEDATA` and `ISO` are never opened: the installer takes only plain names inside the new
game's own folder.

## First connection

1. Start the server once: `start.bat` ([docs/SETUP.md](../docs/SETUP.md)).
2. Put the memory card into the computer and run `start.bat card`, or `python novid_live.py add-card D:\` in `relay/` (D: = the card). That is the whole pairing:
   the card now holds this PSP's own key, and it can be taken back alone at any time.
3. On the PSP: PS menu, Game, Memory Stick, ANY ENGINE. It joins the Wi-Fi that is saved in the PSP and finds the server by itself:
   first the address in `config.txt`, then the one Windows always has on its own hotspot (192.168.137.1).

A PSP without a key of its own can be let in with a typed 10-character pairing key (SETUP, Pairing key), but only when the server's owner
allows that (`"shared_key": true`). Use the card.

Everything between PSP and computer is encrypted: TLS 1.2 with a pre-shared key (PSK-CHACHA20-POLY1305), no certificate,
no account, no outside service.

## `config.txt`

Lies beside `EBOOT.PBP`. The app writes it itself; you only need it when you prepare a card by hand. One `name=value` a line, plain ASCII. **The line
`relay_key=` has to be there, even empty, and the file has to end with a line end**: that is how the app recognises a file that was cut off.
Lines it does not know stay as they are.

```
theme=0
look=PINK NOIR
look_seen=6
relay_ip=192.168.1.50
relay_port=8765
relay_key=
wifi_profile=
wifi=auto
sound=1
volume=3
link_id=psp-0123abcd
link_key=<64 hex digits>
```

| Line | Needed? | Meaning |
|---|---|---|
| `link_id`, `link_key` | **yes** | this PSP's own key. Written by `add-card`. Whoever reads them can connect as this PSP |
| `relay_key` | the line, may be empty | the typed pairing key, if the server allows one |
| `relay_ip`, `relay_port` | no | the server's address at home and its port (8765 when it is missing). Used with either kind of key. Without it the app tries 192.168.137.1 |
| `wifi_profile` | no | which of the PSP's saved Wi-Fi connections to use. Empty: the only one there is, else SETUP asks |
| `wifi` | no | `auto` joins at the start, `off` waits for you |
| `sound`, `volume` | no | button sounds 0 or 1; loudness 0 to 10 |
| `look`, `look_seen`, `theme` | no | `PINK NOIR` and the other looks of SETUP; `look_seen=6` says that the choice counts; `theme` is version 4's old number |
| `link_off`, `wifi_next`, `card_page` | never by hand | the app's own notes: a key that a typed one replaced, the network it was told to join next, the page it has put on the card |

What lies on the card in `PSP/GAME/ANY_ENGINE/`: `EBOOT.PBP`, `config.txt`, and, made by the app when they are needed, `EBOOT.OLD` (the version
before), `NOTES/`, `DRAW/`, `CHATS/`, `COVERS/` and `picture_chip.txt` (only while the picture chip is being tried). Songs go to `MUSIC/` in the card's root.

## Tests

```bash
sudo apt install gcc libpng-dev libturbojpeg0-dev zlib1g-dev ffmpeg    # and Chromium, Python 3.13 with Pillow and numpy
test/units.sh                       # settings file under power cuts; is the WPA2 plugin loaded?
test/build_host.sh                  # the same C code as a program for this computer: test/bin/host
python3 test/live6.py               # that program against the real server, a real Chromium and ffmpeg; pictures in test/live6/
PPSSPP=/path/to/PPSSPPHeadless python3 test/emu6.py     # EBOOT.PBP itself in the PPSSPP emulator
```

`live6.py` takes names to run in parts, for example `python3 test/live6.py WebPages Card`. The class `Voice` needs recordings of
seven sentences and the speech model; without them it is skipped (`../relay/ears/README.md`).

What no test here can show: the picture chip (sceJpeg), real Wi-Fi and the microphone. The first two were checked on the PSP with
version 6.2, the microphone not yet.

## Where things are

| Files | What |
|---|---|
| `src/app.c`, `src/ui.h` | start, pages (`PAGES`), the START map, settings (`config.txt`), version number |
| `src/scr_*.c`, `notes.c`, `draw.c` | one file a page; `scr_view.c` is the live view that WEB, TOUGHBOOK, Spotify, iCloud and films share |
| `src/relay.c` | joining the Wi-Fi, finding the server, retrying, saying exactly what is wrong |
| `src/link.c`, `src/tls/` | the encrypted connection (a small part of Mbed TLS) |
| `src/live.c` | the live connection: pictures and sound down, buttons up |
| `src/stream.c`, `jpeg_psp.c` | pictures: received in pieces, decoded by the PSP's picture chip once it has proved itself, else in software; from 6.3 on only the parts that changed |
| `src/sound.c`, `audio.c`, `audio_psp.c` | the computer's sound (IMA-ADPCM), button sounds, the MP3 player |
| `src/voice.c`, `mic_psp.c` | hold to talk |
| `src/flower.c`, `dict.h` | keyboard and word prediction |
| `src/update.c` | a newer version in the server's folder `app-update/` is offered on HOME and under SETUP, Update; the old program stays as `EBOOT.OLD` |
| `src/scr_wifi.c`, `scan_stubs.S` | networks in range. It never saves a connection: on 6.61 there is no safe call for that, so it shows the steps |
| `src/theme.c`, `art5.c`, `gfx_*.c`, `atlas.h` | looks, drawing, fonts (made by `tools/make_atlas.py`) |
| `src/net_*.c`, `net_core.inc`, `netx.h` | sockets and a small HTTP client, one half for the PSP, one for the test computer |
| `host/` | stand-ins for screen, sound, Wi-Fi and microphone when the app runs on a computer |

Every file starts with a comment that says what it does and why.
