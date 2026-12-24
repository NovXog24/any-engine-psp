# ANY ENGINE: a Sony PSP 3000 as a wireless screen and controller for a Windows PC

**A handheld from 2008 shows a laptop's screen, plays its sound, opens today's web and chats with an AI that runs at home. Everything goes over one encrypted Wi-Fi link.**

Designed and built by **[Novid Atkinson](https://github.com/NovXog24)** · Austin, Texas · founder of [Uncommon Eco](https://uncommoneco.com)

![A PSP 3000 held in one hand. It shows the Spotify app that is running on a Panasonic Toughbook, live over Wi-Fi](media/demo.webp)

*Filmed on 24 December 2026. Spotify runs on the laptop. The PSP shows it live, with its own cursor.*

A PSP 3000 has a 333 MHz processor, 64 MB of memory, 802.11b Wi-Fi and a browser that can no longer open most of the web. ANY ENGINE has two parts: an app for the PSP, and a server for the PC that I call the relay. The PC does the modern work. The PSP becomes the screen, the speakers and the buttons.

## What it does

| On the PSP | What happens on the PC |
|---|---|
| **Use the PC's screen** | Windows hands over the picture, and the graphics chip shrinks it to the PSP's 480 × 272 |
| **Open today's web** | A real Chrome opens the page. The PSP sees it and sends taps, scrolling and typing back |
| **Control Spotify and hear it** | The Spotify window fills the PSP. The sound travels over the same link |
| **Chat with a local AI** | A model on the PC answers through [Ollama](https://ollama.com). A cloud model is possible, and off by default |
| **Talk instead of typing** (new) | Hold a button and speak. A small speech model on the PC turns it into words, without the internet |
| **Films and your own music** | The PC plays all common formats and sends picture and sound |
| **Install homebrew** | The PC downloads a homebrew ZIP, checks it, unpacks it safely and hands it to the PSP file by file |

Which of these have run on the real PSP so far: see [what is tested, and what is not](#what-is-tested-and-what-is-not).

## Build your own

You need a PSP with custom firmware that can join WPA2 Wi-Fi, a PC with Windows 11 and Wi-Fi, and [Python 3.14 or 3.13](https://www.python.org/downloads/latest/python3.14/). [What exactly, and how to get there](docs/SETUP.md).

1. Download [any-engine.zip](https://github.com/NovXog24/any-engine-psp/releases/latest/download/any-engine.zip), open it and drag the folder `any-engine` into your own user folder (`C:\Users\` and your name).
2. Turn on the PC's **Mobile hotspot** with the band 2.4 GHz.
3. Double-click `allow-psp.bat` once. It lets devices on that hotspot reach the relay, and nobody else.
4. Connect the PSP with a USB cable and double-click `start.bat`. It asks what the PSP may do, puts the app on the memory card and gives the card its own key.
5. On the PSP, join the hotspot and start ANY ENGINE.

Voice typing is one more double-click: `add-voice.bat`. To remove everything from the PC, run `allow-psp.bat undo` and delete the folder.

GitHub builds the app from this source, and it comes out byte for byte the same as the file in the release.

Nothing in here points to my computers. There is no account, no server of mine and no key that comes with the download: your PC makes its own keys at the first start, and your PSP talks to your PC only.

## How it fits together

```mermaid
flowchart LR
  subgraph PSP["Sony PSP 3000"]
    A["ANY ENGINE app (C)"]
  end
  subgraph PC["Windows PC"]
    H["The PC's own hotspot<br/>2.4 GHz, WPA2"]
    R["Relay (Python)"]
    S["Screen and sound"]
    C["Chrome"]
    V["Speech model"]
    L["Local AI (Ollama)"]
  end
  A <-->|"TLS 1.2, one key per device<br/>picture and sound down, buttons up"| H
  H <--> R
  R --- S
  R --- C
  R --- V
  R --- L
```

More: [setup](docs/SETUP.md) · [every setting of the relay](docs/RELAY.md) · [how the link works](docs/ARCHITECTURE.md) · [versions, measurements and what cost days](docs/NOTES.md)

## The hard parts

**1. Real encryption on hardware from 2008.** The PSP's own software cannot open a modern secure connection. The app brings its own: TLS 1.2 with a pre-shared key (`PSK-CHACHA20-POLY1305`). Every device has its own 256-bit key, and one command takes a key back. No certificate, no account, no outside server.

**2. One radio, two networks.** The laptop has a single Wi-Fi radio for both the home network and the PSP. The picture kept freezing, and nothing said why. The cause was Windows and another program searching for networks: one search takes about 10 seconds, and for about 8 of them the laptop does not hear the PSP. Before, the connection broke 6 times in 4 hours 44 minutes. After both had stopped searching it did not break once in 84 minutes. The relay can hold Windows' searches back while a PSP is watching. ([`novid_band.py`](relay/novid_band.py))

**3. Sending only what changed** (new in version 6.3)**.** Each picture is split into 510 blocks of 16 × 16 pixels. The relay finds the new blocks, packs them into a small JPEG and tells the PSP which other blocks only moved. ([`novid_patch.py`](relay/novid_patch.py))

**4. Keeping secrets off the screen.** The relay hides the picture while Windows is locked, or while a window is open whose title looks like a password manager or a sign-in page.

## Safe by default

A new installation answers only on the PC itself and on the PC's own hotspot. The web, the screen, downloads and voice typing are off until you say yes. Every device needs its own key, and the PC's screen also asks for a PIN. By itself the relay contacts nothing on the internet.

Before this release two AI agents attacked the relay on purpose with about 45 small programs, and a third reviewed the result. What they found was repaired or is written down in [SECURITY.md](SECURITY.md), and the attacks that make sense as lasting tests run before every release. Nobody outside has audited it.

## What is tested, and what is not

It runs on my own hardware: a PSP 3000 with firmware 6.61 and the custom firmware LME, and a Panasonic Toughbook CF-33 (Core i5-6300U, 8 GB, Intel 8260 Wi-Fi, Windows 11 Pro).

| | Where it has run |
|---|---|
| **Picture, sound, web, Spotify and chat** | on the real PSP, with app version 6.2. That is the version in the film above |
| **App version 6.4, the one you download** | as a program on Linux against the real relay, and in the PPSSPP emulator. **Not yet on a real PSP.** New since 6.2: it sends only what changed, and the chat shows its steps |
| **Voice typing** | in the emulator and with recorded sentences. Not yet with a real PSP's microphone |
| **Films, music files, homebrew, app updates over Wi-Fi** | the app's own code on Linux against the real relay |
| **Other PSP models, other custom firmware, other PCs, Windows 10** | not tried |

If you try one of the open ones, please [open an issue](https://github.com/NovXog24/any-engine-psp/issues) and say what happened.

Measured on the real PSP with version 6.2:

| | |
|---|---|
| Pictures a second | 13 on average over a 50-minute run, about 20 while the Spotify window moves, 24 in the best 20 seconds (perhaps still with an earlier version) |
| From the relay's first byte to "the PSP has shown it" | 36 ms for a small picture (8 KB), 156 ms for a sharp one (23 KB) |
| Longest view without a break | 2 hours 22 minutes, 43,303 pictures. While nothing moves, almost nothing is sent |
| Decoding one full picture | 83 ms in software, 13 ms with the PSP's own picture chip |

How each number was measured: [docs/NOTES.md](docs/NOTES.md).

## What is and is not new here

Showing a PC on a PSP is not new, and neither is opening today's web on one. These projects deserve the credit for it:

- [PSPdisp](https://gamebrew.org/wiki/PSPdisp): the PSP as an extra Windows monitor over USB or Wi-Fi
- [PSPStream](https://github.com/k7vinilstorage/PSP-Stream) by João Torezan: a PC's screen on the PSP, close to 60 pictures a second. **If you want the fastest picture, use that**
- [Moonlight PSP](https://www.gamebrew.org/wiki/Moonlight_PSP): streams games from a Sunshine host. **If you want to stream games, use that**
- [Tilefinch](https://github.com/stjanovitz/tilefinch) by Steve Janovitz: a modern web browser that runs on the PSP itself, video included. **If you want the web without a PC, use that**
- [PSPVNC](https://gamebrew.org/wiki/PSPVNC): a VNC client from 2008

ANY ENGINE goes after something else: a pocket terminal for a whole PC, with picture, sound, buttons, web and local AI in one app over one encrypted link.

## How I built it

I design the system, decide what it should do and test it on the real hardware. AI coding agents, mainly Claude Code, write the code under my direction.

## Thank you

- **WPA2 on the PSP**, without which none of this would connect: [wpa2psp](https://github.com/Kethen/wpa2psp). The code is by Moment (@moment0253), it came through the custom firmware ARK-4 by [Acid_Snake](https://github.com/JoseAaronLopezGarcia), and Kethen made it a plugin for 6.61.
- **The PSP toolchain**: [pspdev](https://github.com/pspdev/pspdev) and [PSPSDK](https://github.com/pspdev/pspsdk), kept alive by volunteers for a console that ended years ago.
- **The emulator**: [PPSSPP](https://www.ppsspp.org), by Henrik Rydgård and many others, and [pspautotests](https://github.com/hrydgard/pspautotests).
- **Inside the app**: [Mbed TLS](https://github.com/Mbed-TLS/mbedtls), [libjpeg-turbo](https://libjpeg-turbo.org), [libpng](http://www.libpng.org), [zlib](https://zlib.net), the fonts [Inter](https://github.com/rsms/inter) and [JetBrains Mono](https://github.com/JetBrains/JetBrainsMono), and [wordfreq](https://github.com/rspeer/wordfreq) by Robyn Speer.
- **Inside the relay**: [Pillow](https://python-pillow.org), [audioop-lts](https://github.com/AbstractUmbra/audioop), [TweetNaCl.js](https://github.com/dchest/tweetnacl-js), the font [Lexend](https://github.com/googlefonts/lexend), and for speech NVIDIA's [Parakeet](https://huggingface.co/VocaHQ/sherpa-onnx-nemo-parakeet-tdt-ctc-110m-en-int8), prepared by VocaHQ.

Every piece with its version and license: [THIRD_PARTY.md](THIRD_PARTY.md).

## Work with me

I am looking for an internship, a partnership or a team in edge computing, rugged devices, handheld hardware or AI agents.

- All my work: [novxog24.github.io](https://novxog24.github.io)
- LinkedIn: [Novid Atkinson](https://www.linkedin.com/in/novid-atkinson-668546276/)

## License

Copyright 2026 Novid Atkinson. [Apache License 2.0](LICENSE): use it, change it, build on it, and keep the [NOTICE](NOTICE) that says where it came from. Two parts have their own license: the word list in `psp-app/src/dict.h` (CC BY-SA 4.0) and the patches in `wpa2psp-patch/` (GPL-3.0). To cite the project, use the "Cite this repository" button.

Not affiliated with Sony, Panasonic, Spotify, Google or Anthropic. PSP, Toughbook, Spotify and Chrome are trademarks of their owners. No Sony code, keys or firmware are in this repository.
