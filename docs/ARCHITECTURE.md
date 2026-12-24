# How it works

## The idea

The PSP is good at four things: a sharp small screen, real buttons, sound, and being in your pocket. It is bad at everything the web has needed since about 2015. So the PSP draws pictures, plays sound and reads buttons, and the PC does the rest.

The PSP does not run Chrome, Spotify or the AI model. What does run on the PSP itself: the whole interface, the encrypted connection, picture decoding, sound, the microphone, the keyboard with word prediction, an MP3 player, the homebrew installer, notes and drawing.

## Parts

| Where | Job |
|---|---|
| [relay/](../relay) | the PC side in Python: [its files one by one](../relay/README.md#files) |
| [psp-app/](../psp-app) | the PSP app in C: [its files one by one](../psp-app/README.md#where-things-are) |
| [wpa2psp-patch/](../wpa2psp-patch) | two small patches for the plugin that teaches the PSP WPA2 |
| `start.bat`, `allow-psp.bat`, `add-voice.bat`, [windows/](../windows) | what a person double-clicks |
| [tests/](../tests), `relay/test_*.py`, [psp-app/test/](../psp-app/test) | the tests |
| [tools/make_release.py](../tools/make_release.py) | packs the release |

## From a button to a picture

1. The PSP sends what the stick and the buttons do: a few bytes, over a connection that stays open.
2. The relay turns that into a click, a key or a scroll in Chrome, in Spotify's window or on the PC's screen.
3. The relay takes the new picture. For the PC's screen, Windows hands it over on the graphics chip (Desktop Duplication), and the chip shrinks it, so that only the small one has to be copied.
4. It compares the picture with the one the PSP has, and sends either only the parts that changed or a whole JPEG of 480 × 272.
5. The PSP receives it in small pieces, decodes it with its own picture chip, shows it and says "got it". At most two pictures are on their way, so a slow moment never builds up a queue of old ones.

Sound goes in between the pieces: what the PC plays, as IMA ADPCM, about a quarter of its size.

## The link

- One port: TCP 8765. The first byte tells whether TLS follows.
- TLS 1.2 with `PSK-CHACHA20-POLY1305`: both sides already have the key and never send it. ChaCha20-Poly1305 is fast in plain software, so it needs no special hardware on the PSP. It costs the app about 30 KB of code from Mbed TLS.
- No certificates, for a good reason: checking one needs a clock that is right, and a PSP's clock is often wrong.
- Each device has a name (`psp-` and 8 hex digits) and 32 random bytes. `start.bat card` writes both onto the memory card, so nobody ever types a key.
- A typed pairing key also exists for a PSP that cannot be given a card. It goes through PBKDF2 with 10,000 rounds and is off by default.

Inside the encrypted connection the PSP speaks plain HTTP/1.0 for short questions. A live view starts the same way and then becomes a stream of records in both directions: one byte for the kind, one for flags, two for a number, four for the length, then the data.

| To the PSP | | From the PSP | |
|---|---|---|---|
| 1 | a piece of a picture | 16 | got picture number *n* |
| 2 | sound | 17 | pointer |
| 3 | state (title, address, position in a film) | 18 | scroll |
| 4 | a short message | 19 | key |
| 5 | still there | 20 | text |
| 6 | the end, and why | 21 | a command |
| 7 | only what changed in the picture | 22, 23 | the microphone, and its end |

The relay ends a view after 20 seconds without a sign of the PSP. The PSP gives up after 9 seconds and comes back by itself.

## Only what changed

480 × 272 is 30 × 17 = 510 blocks of 16 × 16 pixels, the size in which a JPEG and the PSP's picture chip work anyway. A patch says for each block: new, moved, or as before.

| Bytes | Meaning |
|---|---|
| 0-63 | one bit per block: it is new and comes in the JPEG |
| 64-127 | one bit per block: it is a piece of the picture before, moved |
| 128-131 | how far the moved blocks come from, x and y (scrolling) |
| 132-133 | the number of the picture this belongs onto |
| 134-191 | nothing |
| 192- | a JPEG 480 wide: the new blocks in rows |

When more than 420 blocks are new, a whole picture is cheaper, and the relay sends that. If the PSP does not have the picture a patch belongs onto, it says so and gets a whole one.

Every byte of the link is described in [relay/PROTOCOL.md](../relay/PROTOCOL.md).
