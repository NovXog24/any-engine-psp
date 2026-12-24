# Notes: versions, measurements, and what cost days

## What was proven where

| | State on 24 December 2026 |
|---|---|
| **App 6.2** | runs on the author's PSP-3000 (firmware 6.61, LME custom firmware). Everything filmed and measured on the PSP was this version |
| **App 6.4** (this source) | tested as a program on a Linux computer against the real server, and as `EBOOT.PBP` in the PPSSPP emulator. **It has not run on the real PSP yet.** New since 6.2: sending only what changed (6.3), the card page and the chat that shows its steps (6.4) |
| **Talking** (hold SQUARE) | built and tested in the emulator and with recordings. **Not yet proven on the real PSP**: no spoken sentence has come from its microphone so far |
| **`EBOOT.PBP` from `./build.sh`** | the same source, linked in the normal order, with the public names. Checked in the emulator, not on a real PSP |
| **Server 2.4** (24 December 2026) | runs on a Toughbook CF-33 with Windows 11. This copy is the same program without the author's own settings and names, plus the first start (`relay/first_start.py`) and the switch `web on` |
| **Kit 6.4.1** (24 December 2026) | app 6.4 and server 2.4 with three repairs on the PC side: root certificates, films that are playing, and programs that change the PSP's own software |

The PSP does **not** run Chrome, Spotify or the AI model. They run on the computer at home; the PSP shows them live, plays their sound and steers them.

## Toolchain

App: Ubuntu 24.04, [pspdev](https://github.com/pspdev/pspdev) from December 2026. The commits it was made from:

| Part | Commit |
|---|---|
| pspdev | `99dee465c534679f16cc7e0d9fc6a5b92d759d7d` |
| pspsdk | `6958d673dc3f52e90c52e8f45ab079ec2941a04a` |
| gcc 15.2.0 | `1a33997924916ff5a6f61b64179ff9c8921f46c6` |
| binutils 2.44 | `a8b53fe2b5825fa86337623c743d21a19aeb0daf` |
| newlib 4.6.0 | `2a0f1a4496dca7369475764b7955b30ada3df773` |
| pthread-embedded | `47a5f4d2504810f5f61750e06abcc0e5c28b7962` |

```bash
export PSPDEV=/path/to/pspdev PATH=/path/to/pspdev/bin:$PATH
cd psp-app
./build.sh                       # EBOOT.PBP, about 10 seconds
```

Test tools: gcc 13.3, libpng 1.6.43, libjpeg-turbo 2.1.5, zlib 1.3, ffmpeg 6.1.1, Chromium, Python 3.13.18, Pillow 13.0.0, numpy,
PPSSPP commit `f98ce2a4b31335f301f8eef00516f6167f96ff59` built with `-DHEADLESS=ON`.

Server: Python 3.13.17 with Pillow 13.0.0 on Windows 11 Pro 25H2. On the author's computer sound and speech run in a second Python 3.12
there; with `audioop-lts` one Python 3.13 is enough.

## Custom firmware

- PSP-3000, firmware 6.61. It needs a custom firmware that starts unsigned homebrew. Here that is LME; its launcher is started by hand
  after every full power-off. Standby does not end it.
- WPA2 needs the plugin [wpa2psp](https://github.com/Kethen/wpa2psp): the code by @moment0253, from the ARK-4 custom firmware
  (github.com/JoseAaronLopezGarcia), made into a plugin for 6.61 PRO by Kethen. [wpa2psp-patch](../wpa2psp-patch) has two small patches for it. Someone on ARK does not need it.
- The app is a user-mode program. It never writes to the PSP's flash, never changes the firmware and never saves a Wi-Fi connection.

## Things that cost days, so that they cost you minutes

1. **The import table.** PSP programs call the firmware through tables that the linker puts together from many small pieces. If stubs of two
   libraries mix, the program calls the wrong functions, and only on a real PSP. `test/imports.py` reads the finished file and says so.
2. **The PSP's radio is 802.11b.** 8 to 9 ms per KB. Everything follows from that number: small pictures, at most two on their way, and
   from 6.3 on only the parts that changed.
3. **One radio, two networks.** A laptop that is in the home Wi-Fi and gives off its own has one radio for both. On two bands it jumps, and the
   PSP's picture stands still for seconds. Both on 2.4 GHz: the router answers in 5 ms instead of 60.
4. **Searching for networks makes the radio deaf.** One search takes about 10 seconds, about 8 of them without an ear for the PSP (Intel 8260). Two programs did that all the time: Windows itself about
   once a minute, and a network monitor every two and a half minutes.
5. **`sceJpeg`** decodes a 480 x 272 picture much faster than software, but wants its input at a multiple of 64 bytes and only baseline
   4:2:0. The app tries it once and remembers in `picture_chip.txt` if that ended badly.
6. **TLS without certificates.** Pre-shared keys need about 30 KB of machine code from Mbed TLS and no clock. A PSP's clock is often wrong, so certificates
   would fail there.
7. **Windows behaves differently from Linux.** Running the server's tests on a real Windows machine showed it. A file that was just written can be refused for a moment.
   An answer is lost when a connection ends with bytes nobody has read. A thread that waits for a connection sleeps on when another thread shuts it down.
   Chrome often creates the file of a canceled download only after it has reported its end. On Linux it always removed that file itself, on Windows not every time.
   Windows looks a big program such as ffmpeg through before its first start after a restart, on the Toughbook for about 25 seconds. The relay starts it once in advance.
   Asking Windows to start an app (`os.startfile`) can take many seconds. And `chmod` closes nothing there: the rights of the folder do that.
8. **Windows gives Python only some root certificates.** It gets most of them one by one, when a program of its own needs them, and Python never asks for them. On the Toughbook
   there were 39. With the 26 that were left on a test machine set up like a new PC, all six good websites were refused. GitHub's machines have 410, so no test there ever failed.
   The package certifi brings Mozilla's list, and `tests/start_check.py` now asks the question without any help from Windows.

## Measured numbers

All on the author's devices: PSP-3000 with app 6.2, Toughbook CF-33 (i5-6300U), its own Wi-Fi on channel 11.

| Number | How |
|---|---|
| **13 pictures a second** on average over 50 minutes | log line "live end: 3050 s, 39709 pictures" in the server's log (`logs/web.log`), 23 December 2026, 11:20 to 12:10 |
| about **20 pictures a second** while Spotify's window moves | the same log ("sent ... a second"), 23 December, 11:30. At rest almost nothing is sent, so the log then shows 1 to 3 |
| **24.1 pictures a second** in the best 20 seconds | the highest of the reports that the app itself sends every 20 seconds, same log, 23 December, 07:08 to 24 December, 03:56. Version 6.2 came onto the PSP on 23 December at 10:54, so this one may still be from the version before |
| a picture is on the PSP and confirmed after **36 ms** (8 KB) or **156 ms** (23 KB, the sharp one at rest) | middle value; the fastest and slowest tenth: 26 and 92 ms, 40 and 340 ms. Clock: from the server's first byte to the PSP's GOT record |
| **115 to 180 KB/s**, 6 to 7 ms ping | the same log, and ICMP from the Toughbook |
| longest view without a break: **2 hours 22 minutes**, 43,303 pictures | log line "live end: 8556 s, 43303 pictures", 23 December, 16:29 to 18:52 |
| the connection broke off **6 times in 4 h 44 min**; after both programs stopped searching for networks **not once in 84 minutes** | the same log, 23 December: 16:29:29 to 21:13:05, and 21:47:32 to 23:11:34. After each of the six the picture was back by itself within 5 to 14 seconds |
| slow stretches: 56 of 887 before, 2 of 80 after | stretches of 20 seconds in which the slowest tenth of the pictures took longer than 1 second; the 80 are 21:31 to 21:58 |
| one picture of 480 x 272: **83 ms** in software, **13 ms** by the PSP's picture chip | reported by app 6.2 itself ("soft 83 ms, chip 13 ms"): the last whole picture decoded each way, so not the same one twice; elapsed time while the rest of the app runs. The chip's number includes cleaning the processor's cache |
| speech to text: **0.2 s** for a sentence of 1.8 s | `relay/ears/novid_ears.py` on the i5-6300U, recorded sentences, not the PSP's microphone. The first sentence after a pause waits 5.5 s for the model |
| only what changed: **1.4 KB** a picture instead of about 11 KB, 27.6 a second | a test program instead of the PSP on the Toughbook (6.3). **Not yet measured on a real PSP** |

## Faults found in the last night, and repaired

**The picture that ended.** On 23 December at 23:11 and 23:45 and once more at 00:23 the PSP's Spotify picture ended with `ValueError: box can't be empty`
in the server's log. When somebody at the computer pushed Spotify's window past the edge of the screen, the part to show was empty. Worse,
the server then said goodbye in a way that made the PSP wait for a button. Now the part is cut to the screen, one bad picture never ends a view, and the PSP
reconnects by itself. `TestScreenPart`, `TestStage` and `TestSpotifyWindow` in `relay/test_novid_live.py` hold the case.

**Doors that were open.** Before this release two AI agents attacked the server on purpose, each with its own set of small programs, about 45 together. A third
one then reviewed the result. What they found, worst first (the last four rows are from the third), and what is different now:

| Before | Now |
|---|---|
| A website, or a game's archive, could pose as a new version of this app. The PSP would have offered it as an update | Versions come only from the folder `app-update/`. A program that looks like the app is refused everywhere else |
| "Add games" took files from the Downloads folder without a tap, and its filter against firmware files could be tricked | One tap for each file unless you decide otherwise (`add_by_itself`), and the checks look into the program itself |
| A page could drop files of any kind on the computer, without a press, up to 4 GB each | Only within a minute after a press on that site, three at most, with a size limit; everything but plain files gets `.blocked` |
| With the browser switched on, every device's key also opened the whole desktop | A switch of its own (`screen_enabled`) and the PIN (`screen_pin`) |
| Plain HTTP and one shared typed key were on by default | Off by default |
| STOP on the computer's corner note only paused the picture | It ends the view, and the screen stays off |
| Small archives and pictures could unpack into gigabytes | Limits on size, number and pixels, checked before unpacking |
| No limit on connections, on the length of a request or on its time | 16 connections for each device and 64 for all, 64 KB and 15 seconds for a request's head |
| The first start wrote the pairing key into the log | Keys and PINs are never logged |
| Removing a PSP left the key of its card page working | `remove` takes both |
| Pages could reach addresses of this computer or the home network through IPv6, changing DNS answers or WebRTC | Each address is checked again when the connection is made; WebRTC is held back by Chrome's own switch, tested in Chromium 158 and Chrome 159 |
| Devices shared one memory of the chat, and a recorded answer could be shown again on the card page | One memory for each device; each line carries the number of its visit and its question |
| Five wrong PINs only cost a short pause | Five minutes, then twice as long each time |
| A web page as text came through although the web was switched off | The same switch, the same list of devices and the same PIN as for the rest of the web |
| Four devices in the network, each with 16 connections that said nothing, kept everybody else out, the PC itself included | Places of their own for the PC and for each device that shows its key. Whoever has not shown one shares 32, and a new link has 12 seconds to show it |
| A program from the owner's own list could pose as a new version of this app or as firmware | The same check as for downloads, before the PSP hears of it |
| In a folder directly under `C:\`, every account of the PC could read the keys and change the programs | The first start closes the folder to other accounts, and the setup names a better place |

`relay/test_doors.py` holds most of these cases, the others are in `test_novid_live.py`, `test_add.py` and `test_card_page.py`. What is still open is listed in
[SECURITY.md](../SECURITY.md) under "What it does not protect against".

## Tests

| Command | What |
|---|---|
| `psp-app/test/units.sh` | settings file under power cuts at every byte; is the WPA2 plugin recognised? |
| `psp-app/test/build_host.sh`, then `python3 psp-app/test/live6.py` | the app's own C code as a Linux program against the real server, a real Chromium and ffmpeg |
| `PPSSPP=... python3 psp-app/test/emu6.py` | `EBOOT.PBP` in the emulator against the real server |
| `python tests/run_all.py` | the server: 423 tests in `relay/` and 11 attacks from outside in `tests/test_attacks.py`, which also check what a new installation contacts by itself |
| `python tests/start_check.py` | the first start from a clean folder, the way a person does it, then a look from outside: what is on, who gets an answer, and does a key that was taken back stay out? |

Most of the server's tests stand beside `relay.py` because they read its files from there. GitHub runs all of them, and the first start, on Ubuntu and on Windows after every change. Nobody sits at that Windows machine: Spotify, the sound and what is on the desktop are stand-ins there.

## How it was made

The idea, the direction, the look and every test on the real devices: Novid Atkinson. The code was written together with AI coding agents (Claude Code).

## Names

The program carries a few names of its author that mean nothing special to anybody else:

- **NOVID** in file names such as `novid_live.py`, in a few identifiers and in the constant that goes into a typed pairing key.
- **the Toughbook** for the PC, everywhere in the app, because that is what it was built on.
- **Silence** in function names and in the settings `ai_silence` and `ai_mac`: the author's own AI assistant and a model on a second computer. The relay can ask
  them first. Both are separate projects, both are off, and it does without them.

## Not in this repository

| What | Why |
|---|---|
| `config.json`, `link_keys.json`, `config.txt`, `browser-profile/`, `logs/`, a finished `PC-AI.html` | every installation makes its own. They hold keys, cookies and private data |
| wpa2psp, the plugin for WPA2 | somebody else's work under GPL-3.0. Only two patches for it are here |
| the speech model | it has its own home; `add-voice.bat` gets it from there and checks it |
| seven recorded sentences for `test_voice.py` | the voice they were made with may not be shared. [relay/ears/README.md](../relay/ears/README.md) says how to record your own |
| games, films, music | yours |
