# Security

## How it is built

- **Nothing leads to anybody else.** There is no account and no server of the author. The download contains no key. Your PC makes its own keys at the first start, and they stay in its folder `relay`.
- **Encrypted.** Everything between PSP and PC goes over TLS 1.2 with a pre-shared key (`PSK-CHACHA20-POLY1305`). Each device has its own random 256-bit key and can be removed alone, at once: `start.bat remove <id>`. On Windows the file with the keys is locked to your user (DPAPI).
- **Small doors.** A new installation answers on the PC itself and on the PC's own hotspot, nowhere else. `allow-psp.bat` opens the firewall for that hotspot alone. Addresses from the internet never get an answer, whatever is set.
- **Off until you say yes.** The web, the PC's screen, downloads, voice typing and the page for phones are off at first. The PC's screen also needs a PIN, and so does iCloud. After five wrong PINs a device waits five minutes, then twice as long each time.
- **You see it.** A note in the corner of the PC's screen says that a PSP is using it. STOP on that note ends it.
- **The screen hides itself** while Windows is locked, while its secure screen is up, or while a window is open whose title suggests a password. The relay only knows titles: a password in a plain text window is not recognized.
- **Websites cannot reach your home.** The relay's browser has a profile of its own and opens public `http` and `https` pages only. Private addresses are refused, also inside pages, redirects, frames and WebRTC, and each address is checked again when the connection is made.
- **Files from outside are checked.** A download counts only after a press on that website, with limits on number and size. Archives are checked for unsafe paths, links and sizes before they are unpacked. The relay never starts a downloaded file.
- **Updates of the app** come only from a folder that you fill yourself. A program from the web that calls itself ANY ENGINE is refused.
- **Quiet logs.** They hold times, sizes and host names, never keys or PINs, and never what was typed, asked or said.
- **Fixed packages.** `requirements.lock` holds exact versions and SHA-256 checksums. `start.bat` installs ready-made packages only and refuses anything that does not match. The speech model is checked the same way.
- **Its own folder.** The relay keeps its files in its folder and needs no administrator rights. Only `allow-psp.bat` asks for them, once, for the firewall rule. The app on the PSP is a user-mode program: it never touches the firmware or your saves.
- **Releases you can check.** GitHub builds them from this repository after the tests passed: `gh attestation verify any-engine.zip --repo NovXog24/any-engine-psp`

## Where it connects

By itself, the relay contacts one address: `127.0.0.1:11434`, the local AI on the same PC. A test watches that. Everything else happens because you chose it:

| When you | It connects to |
|---|---|
| start it for the first time, or after an update | `pypi.org` and `files.pythonhosted.org`, for two packages |
| run `add-voice.bat` | the same two, and `huggingface.co` for the speech model |
| open web pages on the PSP | the sites you open, and what a normal Chrome contacts by itself |
| use iCloud, or the sites under "Add games" | those sites |
| install homebrew from your own list | the addresses in your list |
| set up the older Spotify remote control | `accounts.spotify.com`, `api.spotify.com` |
| choose Claude for the chat, with your own key | `api.anthropic.com` |

## What it does not protect against

- Whoever has your PSP or its memory card and is in your network can do what that PSP may do, until you remove its key.
- Whoever records the traffic today and gets the key later can read it then. The link has no forward secrecy.
- Other programs on the same PC are trusted. They can use the port that steers the relay's Chrome (127.0.0.1 only), as with every tool that steers Chrome. With the typed key they are also answered without encryption, inside the PC.
- The page for phones travels over plain HTTP inside your network. Each of its messages is encrypted with a key that opens nothing but the chat.
- A device in your network that floods the port keeps others at the same address out while it does so. There are places for 16 connections from one address and 64 in all.
- To take a key back, use `start.bat remove`. Deleting the file with the keys does not do it: the relay restores that file from its copy.

Do not put the relay on the internet, and do not forward its port in a router.

## What was checked

On 24 December 2026, before the first release: two AI agents attacked the relay on purpose with about 45 small programs. They tried stolen, removed and invented keys, slow and endless requests, archives that unpack into gigabytes, programs that pose as an update, websites that reach for the home network, changing DNS answers, and hundreds of thousands of broken files. Everything they found was repaired or is listed above, and all of it was run again on the finished version. The cases that make sense as lasting tests are in `relay/test_doors.py` and `tests/test_attacks.py` and run before every release.

This is a home project. Nobody outside has audited it.

## Report a problem

Please use **Report a vulnerability** on the Security tab of this repository. That message is private. Do not open a public issue for a security problem.
