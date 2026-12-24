Use a Sony PSP as an encrypted wireless screen and controller for a Windows PC, with sound, the web and local AI. Designed and built by [Novid Atkinson](https://novxog24.github.io).

**Start here:** download `any-engine.zip`, unpack it and follow the [setup, step by step](https://github.com/NovXog24/any-engine-psp/blob/main/docs/SETUP.md).

| File | What it is | It needs |
|---|---|---|
| `any-engine.zip` | the full kit: PSP app, PC side and start files | a PSP with custom firmware and WPA2, Windows 11, [Python 3.14 or 3.13](https://www.python.org/downloads/latest/python3.14/) |
| `any-engine-psp-app.zip` | only the PSP app. Unpack it onto the memory card | a PSP with custom firmware |
| `any-engine-relay.zip` | only the PC side, in Python | Windows 11, Python 3.14 or 3.13 |
| `SHA256SUMS.txt` | checksums of the three files | |

**New in 6.4.1:** only the PC side changed, and the PSP app is still 6.4. If you have 6.4 already, close the relay's window, unpack this to the same place and start `start.bat` again. Your settings and keys stay.

- Good websites no longer end in "TLS error talking to site", and good downloads no longer in "could not reach download source". Windows gives Python only the root certificates that something on the PC has needed before: 39 on my own Toughbook. The relay now brings Mozilla's whole list. Its check is as strict as before.
- A film that is playing isn't replaced by a new download with the same name.
- The games list refuses more programs that change the PSP's own software.

**What is tested:** picture, sound, web and chat run on my own PSP 3000 with app version 6.2. The app in here, 6.4, passed its tests as a program on Linux and in the PPSSPP emulator, but has not run on a real PSP yet. If you try it, please [tell me what happened](https://github.com/NovXog24/any-engine-psp/issues).

GitHub built these files from the code in this repository, after the tests on Linux and Windows had passed. Check it yourself: `gh attestation verify any-engine.zip --repo NovXog24/any-engine-psp`
