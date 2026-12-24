Use a Sony PSP as an encrypted wireless screen and controller for a Windows PC, with sound, the web and local AI. Designed and built by [Novid Atkinson](https://novxog24.github.io).

**Start here:** download `any-engine.zip`, unpack it and follow the [setup, step by step](https://github.com/NovXog24/any-engine-psp/blob/main/docs/SETUP.md).

| File | What it is | It needs |
|---|---|---|
| `any-engine.zip` | the full kit: PSP app, PC side and start files | a PSP with custom firmware and WPA2, Windows 11, [Python 3.14 or 3.13](https://www.python.org/downloads/latest/python3.14/) |
| `any-engine-psp-app.zip` | only the PSP app. Unpack it onto the memory card | a PSP with custom firmware |
| `any-engine-relay.zip` | only the PC side, in Python | Windows 11, Python 3.14 or 3.13 |
| `SHA256SUMS.txt` | checksums of the three files | |

**What is tested:** picture, sound, web and chat run on my own PSP 3000 with app version 6.2. The version here, 6.4, passed its tests as a program on Linux and in the PPSSPP emulator, but has not run on a real PSP yet. If you try it, please [tell me what happened](https://github.com/NovXog24/any-engine-psp/issues).

GitHub built these files from the code in this repository, after the tests on Linux and a first start on Windows had passed. Check it yourself: `gh attestation verify any-engine.zip --repo NovXog24/any-engine-psp`
