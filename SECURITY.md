# Security

## How it is built

- **Nothing leads to anybody else.** There is no account and no server of the author. The download contains no key. Your PC makes its own keys at the first start, and they stay in its folder `relay`.
- **Encrypted.** Everything between PSP and PC goes over TLS 1.2 with a pre-shared key (`PSK-CHACHA20-POLY1305`). Each device has its own random 256-bit key and can be removed alone, at once: `start.bat remove <id>`. On Windows the file with the keys is locked to your user (DPAPI).
- **Small doors.** A new installation answers on the PC itself and on the PC's own hotspot, nowhere else. `allow-psp.bat` opens the firewall for that hotspot alone. Addresses from the internet never get an answer, whatever is set.
- **Off until you say yes.** The web, the PC's screen, downloads, voice typing and the page for phones are off at first. The PC's screen also needs a PIN, and so does iCloud. After five wrong PINs a device waits five minutes, then twice as long each time.
- **You see it.** A note in the corner of the PC's screen says that a PSP is using it. STOP on that note ends it.
- **The screen hides itself** while Windows is locked, while its secure screen is up, or while a window is open whose title suggests a password. The relay only knows titles: a password in a plain text window is not recognized.
- **Websites cannot reach your home.** The relay's browser has a profile of its own and opens public `http` and `https` pages only. Private addresses are refused, also inside pages, redirects, frames and WebRTC, and each address is checked again when the connection is made.
- **Websites must prove who they are.** Downloads, covers and the reading page check a site's certificate and its name, with Mozilla's list of root certificates next to the one of Windows. A site whose certificate is forged, expired or made for another name is refused.
- **Files from outside are checked.** A download counts only after a press on that website, with limits on number and size. Archives are checked for unsafe paths, links and sizes before they are unpacked. The relay never starts a downloaded file. ffmpeg takes a film or a song only in formats that cannot name other files, so a playlist in disguise opens nothing, and it reads a film only when somebody opens it.
- **Updates of the app** come only from a folder that you fill yourself. A program from the web or from your own list that calls itself ANY ENGINE is refused, and so is a firmware update.
- **Quiet logs.** They hold times, sizes and host names, never keys or PINs, and never what was typed, asked or said.
- **Fixed packages.** `requirements.lock` holds exact versions and SHA-256 checksums. `start.bat` installs ready-made packages only and refuses anything that does not match. The speech model is checked the same way.
- **Its own folder.** The relay keeps its files in its folder and needs no administrator rights. On Windows the first start closes that folder to the PC's other accounts. Keep it in your own user folder all the same: directly under `C:\`, every account may read and change it until then. Only `allow-psp.bat` asks for administrator rights, once, for the firewall rule. The app on the PSP is a user-mode program: it never touches the firmware or your saves.
- **Releases you can check.** GitHub builds them from this repository after the tests passed: `gh attestation verify any-engine.zip --repo NovXog24/any-engine-psp`

## Where it connects

By itself, the relay contacts one address: `127.0.0.1:11434`, the local AI on the same PC. A test watches that. Everything else happens because you chose it:

| When you | It connects to |
|---|---|
| start it for the first time, or after an update | `pypi.org` and `files.pythonhosted.org`, for three packages |
| run `add-voice.bat` | the same two, and `huggingface.co` for the speech model |
| open web pages on the PSP | the sites you open, and what a normal Chrome contacts by itself |
| use iCloud, or the sites under "Add games" | those sites |
| install homebrew from your own list | the addresses in your list |
| set up the older Spotify remote control | `accounts.spotify.com`, `api.spotify.com` |
| choose Claude for the chat, with your own key | `api.anthropic.com` |

## What it does not protect against

- Whoever has your PSP or its memory card and is in your network can do what that PSP may do, until you remove its key.
- Whoever records the traffic today and gets the key later can read it then. The link has no forward secrecy.
- Other programs on the same PC are trusted, also those of another account that is signed in at the same time. They can use the port that steers the relay's Chrome (127.0.0.1 only), as with every tool that steers Chrome. With the typed key they are also answered without encryption, inside the PC.
- The page for phones travels over plain HTTP inside your network. Each of its messages is encrypted with a key that opens nothing but the chat.
- A flood from inside your network. The PC itself has 16 places of its own, and so has each device that shows its key (64 for all devices together). Everybody else shares 32 places, and a new link has 12 seconds to show its key. When those are full, the address that holds the most loses its oldest one. Dozens of addresses that keep at it can still make it hard for a device that was not here since the relay's start.
- To take a key back, use `start.bat remove`. Deleting the file with the keys does not do it: the relay restores that file from its copy.

Do not put the relay on the internet, and do not forward its port in a router.

## What was checked

On 24 December 2026, before the first release: two AI agents attacked the relay on purpose with about 45 small programs. They tried stolen, removed and invented keys, slow and endless requests, archives that unpack into gigabytes, programs that pose as an update, websites that reach for the home network, changing DNS answers, and hundreds of thousands of broken files. Everything they found was repaired or is listed above. Then a third agent reviewed the result and found four more gaps: web pages as text came through although the web was off, four devices in the network could keep everybody else out, a program from your own list was not checked for posing as an update, and other accounts of the PC could open a folder directly under `C:\`. They are repaired too, and all attacks were run again on the finished version. The cases that make sense as lasting tests are in `relay/test_doors.py` and `tests/test_attacks.py` and run before every release.

This is a home project. Nobody outside has audited it.

## Report a problem

Please use **Report a vulnerability** on the Security tab of this repository. That message is private. Do not open a public issue for a security problem.
