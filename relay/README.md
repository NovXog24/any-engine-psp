# The relay (version 2.4), for developers

One Python program that lets a PSP use this computer: a real Chrome, the computer's screen, Spotify's window, films, music, games, a chat with
a local AI, and speech to text. The PSP app in [psp-app](../psp-app) is the other end. The language between the two is in [PROTOCOL.md](PROTOCOL.md).

Just want to use it? [Setup](../docs/SETUP.md), then [every switch and setting](../docs/RELAY.md). What it protects and what not: [SECURITY.md](../SECURITY.md).

Built and used on a Panasonic Toughbook CF-33 (Core i5-6300U, 8 GB, Windows 11). The code calls every computer it runs on "the Toughbook".

## What it needs

| | Needed for |
|---|---|
| **Python 3.13 or newer** | the encrypted link (`ssl` got pre-shared keys in 3.13). The relay itself uses only the standard library |
| Pillow | pictures: web, screen, films, covers |
| `audioop-lts` | the computer's sound on the PSP. Python 3.13 no longer has the module `audioop`; this package brings it back (compared here: the same result as Python 3.12's own) |
| certifi | downloads from your list. Windows gives Python only the root certificates that something on the computer has needed before, so good websites can be refused; this package brings Mozilla's whole list |
| Google Chrome, Chromium or Edge | the web |
| ffmpeg in `PATH` | films, and music that is not MP3 yet |
| Windows 11 | the computer's screen, its sound, Spotify's window, the Wi-Fi guard. The web without sound, films, chat, games and music use nothing of Windows; the tests run them on Linux. macOS and Windows 10 were never tried |
| numpy, onnxruntime, a speech model | voice typing: [ears/README.md](ears/README.md) |
| Ollama with any model | the chat without an outside service |

## Without the start files

```
python -m venv .venv
.venv\Scripts\activate
python -m pip install --require-hashes --only-binary :all: -r requirements.lock
cd relay
python relay.py                        the first start writes config.json and says what to do next
python novid_live.py add-card D:\      a key for the PSP whose memory card is in drive D:
python novid_live.py list              which devices may connect
python novid_live.py remove <id>       this device can never connect again (all: nor any other)
```

`add-card` writes two lines into the app's `config.txt` on the card and changes nothing else there. A card that has no `config.txt` yet gets one,
with this computer's address. A key is random, 256 bits long and never shown. The app itself has to be on the card already (`PSP/GAME/ANY_ENGINE/EBOOT.PBP`).

## Files

| File | What it does |
|---|---|
| `relay.py` | the server: web, chat, games, music, films, the lists, who may ask what |
| `novid_live.py` | the encrypted link and the live view: pictures, sound, buttons, the devices' keys |
| `novid_patch.py` | sends only the parts of a picture that changed (app 6.3 and newer) |
| `novid_screen.py` | screen capture through Windows' own Desktop Duplication, called with ctypes |
| `novid_sound.py` | what the computer plays goes to the PSP; nothing is recorded |
| `novid_song.py` | Spotify's window fills the PSP's screen and gets its buttons. Push the window aside or make it small and it stays away; the PSP says so, and X brings it back |
| `novid_voice.py`, `ears/` | hold a button on the PSP and talk |
| `novid_card.py`, `card/` | `PC-AI.html`: the chat as one file on the memory card, for any other device in the house |
| `novid_add.py`, `add/`, `sites.txt` | "Add games": sites with free games and films, and what happens with a download |
| `novid_band.py`, `novid_band.ps1` | keeps home Wi-Fi and hotspot on one band, stops searches while the PSP watches |
| `first_start.py` | the questions of the first start, and the app and its key on a memory card |
| `run_relay.pyw` | runs the server without a window and keeps its log small |
| `test_*.py` | the tests, see below |

Made while it runs, all of them private: `config.json` (secrets), `link_keys.json` (the devices' keys), `browser-profile/` (cookies of every site you
signed in to), `logs/`, `cache/`, `music/`, a finished `PC-AI.html`. **Never publish them.** The `.gitignore` of this repository has the list.

## The homebrew catalog

`catalog.csv` lists what the PSP may install: `id,title,author,category,size_kb,url,license_note,icon_url`. These two rows
are **examples** that download nothing (a test reads them from here):

    id,title,author,category,size_kb,url,license_note,icon_url
    example1,EXAMPLE Game,EXAMPLE AUTHOR,game,512,https://example.invalid/game.zip,EXAMPLE ROW,
    example2,EXAMPLE App,EXAMPLE AUTHOR,app,128,https://example.invalid/app.zip,EXAMPLE ROW,https://example.invalid/app.png

Rules for your own rows: [docs/RELAY.md](../docs/RELAY.md#homebrew).

## Tests

```
python -m unittest -q test_relay test_novid_live test_add test_answers test_band test_card_page test_doors test_voice
```

It takes several minutes; every file can run on its own. `test_doors.py` is the one for the security rules above. Nothing goes to the internet: Chrome, ffmpeg and a stand-in
for the PSP talk to little test sites on this computer. Tests that need ffmpeg, Chrome, the speech model or recordings
are skipped when those are missing. The Windows parts (screen, sound, Spotify's window) run against stand-ins, so the tests
also pass on Linux. What they cannot show is how it behaves on a real Windows desktop with a real PSP.

`python tests/run_all.py` in the folder above runs all of them side by side, with the attacks from outside in `tests/test_attacks.py`.
