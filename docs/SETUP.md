# Setup

Plan about half an hour if your PSP already has custom firmware. You never need anything from my computers: every name, address and key below is made by your own PC.

## What you need

| | |
|---|---|
| **A PSP with custom firmware** | It must run homebrew and join WPA2 Wi-Fi. Mine is a PSP 3000 with firmware 6.61 and LME. Other models were not tried |
| **WPA2 on the PSP** | The PSP by itself only knows older Wi-Fi security. See [step 1](#1-teach-the-psp-wpa2) |
| **A Windows PC with Wi-Fi** | It makes the network that the PSP joins. Mine runs Windows 11. Windows 10 has the same hotspot, but nobody has tried it with this yet |
| **Python 3.14** (or 3.13) | From [python.org](https://www.python.org/downloads/latest/python3.14/): under *Files*, take the Windows installer (64-bit). Any choice in it is fine. Python 3.15 works too, except for voice typing: its speech engine does not exist for 3.15 yet. Versions before 3.13 cannot do the encrypted link |
| **A USB cable for the PSP**, or a reader for its memory card | To put the app on the card |

Only for some parts: [Google Chrome](https://www.google.com/chrome/) (or Edge, which Windows has) for the web, [Ollama](https://ollama.com) for the local AI, and [ffmpeg](https://ffmpeg.org) in `PATH` for films and for music that is not MP3.

## 1. Teach the PSP WPA2

Skip this if your PSP already joins WPA2 networks.

- **You use ARK**: this custom firmware (version 4, or its successor [ARK-5](https://github.com/PSP-Arkfive/ARK-5)) can do it without a plugin. If your PSP does not join, look for WPA2 in its settings.
- **You use 6.61 PRO or LME**: use the plugin [wpa2psp](https://github.com/Kethen/wpa2psp). Copy `wpa2psp.prx` to the folder `SEPLUGINS` on the memory card, and add this line to `SEPLUGINS/GAME.TXT` (make the file if it is not there):

  ```
  ms0:/seplugins/wpa2psp.prx 1
  ```

  It works after the custom firmware's launcher has run, so start that launcher once after every full power-off. Standby does not end it. On my PSP the plugin runs with [two small patches](../wpa2psp-patch); they are precautions.

## 2. Unpack

Download [any-engine.zip](https://github.com/NovXog24/any-engine-psp/releases/latest/download/any-engine.zip) and open it. Drag the whole folder `any-engine` out of it into your own user folder: `C:\Users\` and your name.

The place matters, because the relay keeps its settings and keys in that folder. Directly under `C:\` or on another drive, every account of the PC may open it until the first start closes it to them. Documents and Desktop are often copied to OneDrive.

Windows warns about programs from the internet. When you start one of the files, choose *Run*, or *More info* and then *Run anyway*. If Windows refuses to start them at all, delete the folder, right-click the ZIP, choose *Properties*, tick *Unblock*, and unpack it again. The files you double-click are plain text: open them in Notepad to see what they do.

## 3. Turn on the hotspot

1. Open Settings > Network & internet > Mobile hotspot.
2. Choose *Edit* and set the band to **2.4 GHz**. The PSP has no 5 GHz. If Windows also shows a security type, choose WPA2.
3. Choose a name you recognize and a long password, and turn the hotspot on.
4. Double-click `allow-psp.bat` and say Yes. It opens port 8765 for devices on this hotspot, and for nobody else. `allow-psp.bat undo` closes it again.

Windows only offers the hotspot while the PC itself is online.

## 4. Start the relay and fill the memory card

1. Connect the PSP to the PC with the USB cable. On the PSP, choose Settings > USB Connection.
2. Double-click `start.bat`. The first start gets three small packages into this folder, which takes about a minute.
3. If Windows asks whether Python may use the network, allow **private networks**. Do not press Cancel: that writes a rule that blocks Python, and a block always wins.
4. Answer the questions. Enter means no. You can change your mind later.
5. Say yes when it offers to put ANY ENGINE on the memory card. Your games and saves are not touched.
6. On the PSP, press O to end the USB connection.

Leave the window open. Closing it stops the relay.

## 5. Connect the PSP

1. On the PSP, open Settings > Network Settings > Infrastructure Mode > New Connection and join the hotspot. For the security choose WPA-PSK (AES).
2. Start **ANY ENGINE** from Game > Memory Stick.

It joins that Wi-Fi and finds the PC by itself. The app calls your PC "the Toughbook", because that is what it was built on. If you allowed the PC's screen, the PSP asks for a 6-digit PIN before it shows it. `start.bat show-key` shows the PIN.

## More

| You want | Do this |
|---|---|
| A local AI in the chat | install [Ollama](https://ollama.com), then run `ollama pull gemma3:1b`. Another model: write its name into `local_ai_model` in `relay\config.json` |
| Voice typing | double-click `add-voice.bat`. It gets NVIDIA's speech model (126 MB), checks it and switches voice typing on. What you say is turned into words on the PC. No sound leaves it |
| Web pages, or the PC's screen, on or off | `start.bat web on`, `start.bat screen on`, and the same with `off` |
| A second PSP, or a new memory card | connect it and run `start.bat card` |
| See which devices may connect | `start.bat devices` |
| **You lost the PSP** | `start.bat remove <id>`. The id is in the list of `start.bat devices`. Its key stops working at once |
| Films, music, your home Wi-Fi, everything else | [docs/RELAY.md](RELAY.md) |

To type one of these commands, open the folder in Explorer, click into the address bar, type `cmd` and press Enter.

## Update

1. Close the relay's window. Unpack the new ZIP to the same place and let it replace the old files. Your settings and keys stay.
2. Start `start.bat` again.
3. Connect the PSP and run `start.bat card`. It puts the new app on the memory card and changes nothing else there except the card's key.

## If something does not work

| What you see | What to do |
|---|---|
| The PSP does not list the hotspot | Set the hotspot's band to 2.4 GHz and turn it off and on again |
| The PSP says "Not Supported" or fails with an error when it joins | The network uses WPA2 and the PSP does not know it yet: step 1. After a full power-off, start the custom firmware's launcher first |
| The PSP joins, but ANY ENGINE finds no PC | Look whether the window of `start.bat` is still open, and run `allow-psp.bat` again. It says when Windows has a rule that blocks Python, and how to remove it |
| `start.bat` says that the port is taken | The relay already runs in another window |
| "Hidden while a password window is open" | That is on purpose. Close the window on the PC, and the picture comes back |
| The picture stands still every few seconds | The PC is in your home Wi-Fi on 5 GHz and has only one radio for both. Connect the PC's home Wi-Fi on 2.4 GHz, or use a network cable. [More about it](RELAY.md#when-the-picture-stands-still) |
| The PIN is refused | `start.bat show-key` shows the right one. After five wrong PINs the PSP has to wait for five minutes |
| The chat does not answer | Is Ollama running, and does it have the model? `ollama list` shows them |

## Remove it

Run `allow-psp.bat undo`, then delete the folder on the PC and `PSP/GAME/ANY_ENGINE` on the memory card. Nothing else was installed.

## Build the app yourself

You do not have to: the ZIP contains the finished app. To build it, you need the free PSP toolchain [pspdev](https://github.com/pspdev/pspdev) on Linux, macOS or WSL:

```bash
export PSPDEV=/path/to/pspdev PATH=/path/to/pspdev/bin:$PATH
cd psp-app
./build.sh          # EBOOT.PBP, about 10 seconds
```

With the toolchain of December 2026 ([exact versions](NOTES.md#toolchain)) the result is the same file as in the release, byte for byte. The last lines show its SHA-256.
