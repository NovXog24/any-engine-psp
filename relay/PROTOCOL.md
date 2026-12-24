# The language between PSP and server

Everything uses one port (8765 at first). The first byte decides: `0x16` is TLS, anything else is the older plain HTTP. With the
settings a new server starts with, plain HTTP is only answered on the computer itself, and for the chat page of section 3.

## 1. The encrypted link

TLS 1.2, cipher suite `TLS_PSK_WITH_CHACHA20_POLY1305_SHA256` (OpenSSL's name: `PSK-CHACHA20-POLY1305`). No certificates. The PSK identity names the device:

| Identity | Key |
|---|---|
| `pair` | made from the typed pairing key: PBKDF2-HMAC-SHA256, salt `NOVID PSP link 1`, 10,000 rounds, 32 bytes. For a PSP without a key of its own; it still needs the web PIN. Refused unless `shared_key` is on |
| `psp-` + 8 hex digits | 32 random bytes, made by `novid_live.py add-card`, stored in the app's `config.txt` (`link_id`, `link_key`) and in `link_keys.json` |

Ids starting with `card-` never open this link; they belong to `PC-AI.html` (section 3). Inside, the PSP speaks HTTP/1.0, one request
per connection, the calls of section 4, plus the two long-lived ones of section 2. The header `X-AE-App` carries the app's version.

## 2. The live view and voice

### `GET /live?src=<what>`

| `src` | shows | more parameters |
|---|---|---|
| `web` | Chrome | `url=` an address or search words |
| `desk` | the computer's screen | |
| `spotify` | Spotify's window | |
| `movie` | a film | `id=` from `/movies`, `at=` second to start |
| `icloud` | iCloud in Chrome, always behind the PIN | |

`sound=0`: no sound. `patch=1`: the app understands patches (6.3 and newer). A refusal is a normal HTTP answer with a text; a
200 is followed by records in both directions until one side closes. One view per device: a new one ends the old one.

A record: `kind (1 byte), flags (1), number (2), length (4)`, little endian, then the data.

Server to PSP:

| Kind | Name | Data |
|---|---|---|
| 1 | PICTURE | a piece of a baseline 4:2:0 JPEG of 480 x 272, at most 4,088 bytes; flag 0x80: more follows; flag 1: a sharper one of a picture that stands still |
| 2 | SOUND | rate/100 (2 bytes), channels (1), 0 (1), samples per channel (2), then per channel start value (2), step (1), 0 (1), then IMA ADPCM, first sample in the high half of each byte |
| 3 | STATE | `key=value` lines: `kind`, `title`, `url`, `field`, `video`, `at`, `len`, `view` and others; sent when something changed |
| 4 | SAY | one line to show for a moment; flag 1: something failed |
| 5 | STILL_THERE | nothing new, but the server is alive (every 2 s at rest) |
| 6 | BYE | the view is over and why. Without a word the connection just closes, and the PSP comes back by itself |
| 7 | PATCH | only what changed, see below |

PSP to server:

| Kind | Name | Data |
|---|---|---|
| 16 | GOT | the picture with this number is used up; flag 1: it was of no use, a whole one please |
| 17 | POINT | x, y (int16, in 1/16 of a picture's pixel), buttons (1 left, 2 right, 4 middle) |
| 18 | SCROLL | dx, dy (int16) |
| 19 | KEY | a key's name; flag 1 down, 0 up, 2 pressed once |
| 20 | TEXT | UTF-8, typed at the cursor |
| 21 | DO | a command: `open <address or words>`, `back`, `forward`, `reload`, `mode mobile` or `mode desktop`, `fit`, `play`, `seek <s>`, `to <s>`, `say <spoken words>`, `clear`, `view <x> <y> <zoom>`, `patch 1`, `note <numbers for the log>` |

At most two pictures are on their way at any time, so a button never waits behind a queue of old pictures. The server lowers the JPEG quality when the
Wi-Fi gets slower. It ends a view after 20 s without a sign of the PSP; the PSP gives up after 9 s and tries again
after 0.5, 1, 2, 4 ... s. A record from the PSP has at most 4,096 bytes.

**A patch** is one picture as a difference to the one before. The screen is 30 x 17 blocks of 16 x 16.

| Bytes | |
|---|---|
| 0-63 | one bit per block: this one is new and comes in the JPEG |
| 64-127 | one bit per block: this one is a piece of the picture before, moved |
| 128-131 | dx, dy (int16): from how far a moved block comes (scrolling) |
| 132-133 | number of the picture this belongs onto |
| 134-191 | nothing |
| 192- | a JPEG 480 wide: the new blocks in rows |

The JPEG starts at a multiple of 64 bytes for the PSP's picture chip.

### `GET /voice?rate=22050&for=text|chat|web|desk|page`

Kind 22 HEAR: what the microphone hears, in blocks of 260 bytes (start value int16, step, 0, then 512 samples IMA ADPCM). Kind 23
HEARD: that was all. Back come STATE lines: `said=` the words so far, `final=1` at the end, `go=` when it was a wish ("show my
screen"), `gain=` a better setting for the microphone.

## 3. `PC-AI.html`

A page opened from a memory card cannot have a certificate for an address at home, so it locks each message itself: XSalsa20-Poly1305
(NaCl's secretbox) with a 256-bit key that only this page has. `GET /pc-ai` is the page for phones (the key travels in
the part after `#`, which browsers never send). `POST /card` starts with a hello that gets a visit's number back, then each message carries that number and a counter
that only goes up, so a recorded message cannot be sent again. `POST /card/voice` is the same with sound. Only the chat
for general questions (and web search, if the AI behind it can do that) is behind it. While `card_page` is off, all three answer 503.

The answer comes as lines, each locked by itself. Unlocked, a line is JSON: `t` (`step`: what is being done, `word`: a piece of the
answer, `from`: where it comes from, `done`, `fail`), `x` (the text), `v` (the visit), `n` (the number of the question) and `i` (which line it is, from 0). The page drops a line whose `v`, `n` or `i` is not the one it waits for.

## 4. The calls

Over the encrypted link, or, unless `link_only` is on, as plain HTTP with the pairing key in `X-AE-Key`.

New since version 6: `GET /movies` (count, then `id|title|details|MB|second it stopped at|length`), `GET /sites?kind=games|films` (count, then
`group|name|since|what|address`), `GET /ai` (`who=` answers now), `GET /card/file` (the PSP puts `PC-AI.html` onto its card; only over
the encrypted link; `?look=1` answers with its name, size and check number alone).

### General rules

- HTTP/1.0, one request per connection; the server closes it after the response.
- Without the encrypted link every request must include the header `X-AE-Key: <pairing key>`.
- Every response has `Content-Length`. Read exactly that many body bytes.
- **Text responses** (`Content-Type: text/plain; charset=us-ascii`):
  - 7-bit ASCII only (bytes 0x20-0x7E and `\n`). Lines end with `\n` (LF
    only, no CR). The body always ends with one `\n`.
  - Line 1 is exactly `OK`, or `ERR <message>` (one line, <= 124 chars).
  - HTTP status is 200 for `OK` and 4xx/5xx for `ERR`, so a client may check
    either the status code or the first body line.
  - Record lines use `|` as the field separator. The relay removes `|` and
    newlines from field values, so splitting on `|` is always safe.
  - Prose (Claude replies, page text) is wrapped to <= 58 columns.
- **Binary responses** (`/get`, `/get/file`, `/music/get`, `/cover`,
  `/web/frame` and `/screen/frame` on success): status 200 and the raw bytes. On failure these
  endpoints return a normal text `ERR` response with a non-200 status. So:
  **status 200 = raw bytes, anything else = read the `ERR` line** (the one
  exception: `/web/frame` and `/screen/frame` answer 204 with an empty body
  when there is no new picture).
- Request bodies (POST) are at most 8192 bytes. POSTs without a body should
  send `Content-Length: 0`.
- URL-encode query values (`%XX`).

Common errors on any endpoint:

| status | body line 1 |
|---|---|
| 403 | `ERR forbidden: bad or missing X-AE-Key` |
| 403 | `ERR forbidden: LAN clients only` |
| 404 | `ERR unknown endpoint` |
| 405 | `ERR wrong method for <path>` |
| 413 | `ERR request body too large (max 8192 bytes)` |
| 500 | `ERR internal relay error` |

A wrong key is answered after a 0.5 s delay.

### GET /ping

```
OK
1797830597
2026-12-21 05:23:17
relay 2.4
```

Line 2: Unix time (seconds, decimal). Line 3: laptop local time
`YYYY-MM-DD HH:MM:SS`. Line 4: `relay <version>`.

### POST /claude

Request body: the user's message as text (UTF-8 or ASCII), max 8192 bytes.
Optional header `X-AE-Conv: <id>` (1-32 chars of `A-Z a-z 0-9 _ . -`,
default `default`) selects a conversation; the server remembers the last 12
question/answer pairs per conversation in memory (lost when it restarts). The
local AI is given all of them. Claude, if it was chosen, is given only
the questions Claude itself has answered: the rest stays at home.

The path is version 4's old name for "ask whoever answers here"; Claude is off
unless `ai_mode` or `claude_extra` says otherwise.

```
OK
<reply line 1, <= 58 chars>
<reply line 2>
...
```

Blank lines separate paragraphs. If the answer hit the length limit the last
line is `[cut off - ask me to continue]`.

Errors: `400 ERR empty message`, `503 ERR no Anthropic API key: set
anthropic_api_key in config.json on the laptop`, `502 ERR <what went wrong>`
(API errors, rate limit, declined request, network).

The answer starts with who gave it, for example `[Toughbook AI]` (the name in
`local_ai_name`) or `[Claude]`. A last line in brackets says why somebody else answered.
A wish ("open YouTube") is done at once: `[Toughbook] Opening youtube.` and the
header `X-AE-Go: web|desk|spotify|movies|games|notes|icloud ...`.

Without `X-AE-Stream` nothing is sent until the answer is ready: wait 300 s. With
`X-AE-Stream: 2` the words come as they are written; lines that start with `~` say what
is being done meanwhile, a line that starts with `!` says why there is no answer.

### POST /claude/reset

Optional `X-AE-Conv`. Forgets that conversation.

```
OK
reset
```

### GET /catalog

```
OK
<count>
<id>|<title>|<author>|<category>|<size_kb>|<license_note>
... (count lines)
```

`size_kb` is a decimal integer from the CSV. URLs are never sent.

A newer version of the app itself (the folder `app-update/`) is a row whose id starts with `any-engine-` and whose title is `ANY Engine v` and
the number: the app looks for it at the start and every 4 minutes on HOME. An app that is older gets one more row at the top, id `new-version`, whose title says
where to press; `/get/manifest` answers `409` for it, with the same words.

### GET /get?id=<catalog id>

Success: status 200, `Content-Type: application/octet-stream`,
`Content-Length: <bytes>`, header `X-AE-Name: <suggested file name>`
(only `A-Z a-z 0-9 _ . -`, <= 48 chars), then the raw file bytes.

If the connection closes before `Content-Length` bytes arrived, the download
failed upstream: discard the partial file.

Errors (text): `404 ERR unknown catalog id`, `413 ERR file too large (cap
200 MB)`, `502 ERR could not reach download source`, `502 ERR download source
returned HTTP <n>`.

When the source does not announce a size, the relay downloads the whole file
first, so the first byte can take a while; use a long receive timeout.

### Game install

The relay downloads and unpacks the catalog file on the first of these
requests for an id (allow several minutes for a big game), then answers from
its cache. All three share these errors:

| status | body line 1 |
|---|---|
| 404 | `ERR unknown catalog id` |
| 413 | `ERR file too large (cap 200 MB)` |
| 413 | `ERR zip has too many entries (max 2000)` |
| 413 | `ERR game too large when unpacked (cap 300 MB)` |
| 415 | `ERR download is not a zip or a PBP file` |
| 415 | `ERR no EBOOT.PBP in the download` |
| 415 | `ERR EBOOT.PBP in the zip is not a PBP file` |
| 415 | `ERR EBOOT.PBP is damaged` |
| 415 | `ERR damaged zip file` |
| 415 | `ERR unsafe path in zip` |
| 415 | `ERR zip contains a symlink` |
| 415 | `ERR encrypted zip files are not supported` |
| 415 | `ERR unsupported file name in game` |
| 415 | `ERR file path too long in game` |
| 415 | `ERR duplicate file names in zip` |
| 415 | `ERR zip has a file and a folder with one name` |
| 502 | `ERR could not reach download source`, `ERR download source returned HTTP <n>`, `ERR download failed`, `ERR download incomplete` |

#### GET /get/manifest?id=<catalog id>

```
OK
<FOLDER>
<N>
<relpath>|<bytes>
... (N lines)
```

- `FOLDER` matches `[A-Z0-9_-]{1,32}`. Install into `PSP/GAME/<FOLDER>/`.
- `relpath` is relative to that folder, `/`-separated, printable ASCII,
  at most 200 characters, never contains a `..` part and never starts with
  `/`. Names are FAT-safe (none of `" * : < > ? \ |`, no trailing dot or
  space). Create the sub-folders as needed.
- `bytes` is the decimal file size.
- `EBOOT.PBP` is always present and always the **last** line, so a client
  that copies the files in order writes the launchable file last.

#### GET /get/file?id=<id>&path=<url-encoded relpath>

Success: status 200, `Content-Type: application/octet-stream`,
`Content-Length: <bytes>`, `X-AE-Name: <file name>` (only
`A-Z a-z 0-9 _ . -`, <= 48 chars), then the raw bytes.

Only paths listed in that id's manifest are served (an exact match first,
then a case-insensitive one). Encode a literal `+` as `%2B`; `/` may be
sent as-is or as `%2F`, a space as `%20` or `+`.

Errors (text): `400 ERR missing path parameter`, `404 ERR file not in
manifest`, plus the shared errors above.

#### GET /game/info?id=<id>

From the `PARAM.SFO` inside the game's `EBOOT.PBP`. Always these four
`key=value` lines in this order; values may be empty; split on the first
`=`:

```
OK
title=Hello World
disc_id=UCJS10041
category=MG
version=1.00
```

`title` is `TITLE` (the catalog title when that is empty), `disc_id` is
`DISC_ID`, `category` is `CATEGORY`, `version` is `APP_VER`, else
`DISC_VERSION`. Error: `415 ERR EBOOT.PBP has no readable PARAM.SFO`, plus
the shared errors above.

### GET /read?url=<url-encoded http(s) URL>

```
OK
<page title, <= 58 chars, may be empty>
<text line, <= 58 chars>
...
```

Body is at most about 12 KB. If the page was cut, the last line is
`[truncated]`. Blank lines separate paragraphs; list items start with `- `.

Errors: `400 ERR missing url parameter`, `400 ERR only http/https urls
allowed`, `400 ERR bad url`, `403 ERR blocked: private or local address`,
`415 ERR not a text page (<type>)`, `502 ERR cannot resolve host`,
`502 ERR site returned HTTP <n>`, `502 ERR could not fetch page`,
`502 ERR too many redirects`.

### GET /music/list

```
OK
<count>
<id>|<title>|<artist>|<album>|<seconds>|<size_kb>
... (count lines)
```

`id` is 10 lowercase hex characters, stable while the file keeps its path.
`artist` and `album` may be empty. `seconds` is an integer (0 if unknown).
`size_kb` is the approximate size of what `/music/get` will send (exact once
the track has been converted; an estimate before). Trust `Content-Length`
on `/music/get` for the real size. Sorted by artist, album, title.

### GET /music/get?id=<music id>

Success: status 200, `Content-Type: audio/mpeg`, `Content-Length`,
`X-AE-Name: <id>.mp3`, then the MP3 bytes.

- With ffmpeg: MP3, 128 kbit/s CBR, 44.1 kHz, stereo, ID3v2.3 + ID3v1 tags
  kept. The source's own picture is dropped; if the source had one and
  Pillow is installed, the ID3v2.3 tag starts with an `APIC` frame holding a
  small front cover instead (picture type 3, `image/jpeg`, baseline JPEG,
  at most 200x200 px and 30 KB). Without Pillow there is no picture (use
  `/cover`). The first request for a track converts it (a few seconds;
  allow 60 s) and caches the result.
- Without ffmpeg: the original file, only if it is already `.mp3`.

Errors: `404 ERR unknown music id`, `501 ERR install ffmpeg on the laptop to
play <ext> files (only mp3 works without it)`, `502 ERR ffmpeg could not
convert this track`.

### GET /cover?kind=music|game&id=<id>&size=32|64|96

`size` defaults to 64. `kind=music` uses the art embedded in the track;
`kind=game` uses the catalog row's `icon_url`. A game row without `icon_url`
uses `ICON0.PNG` from the game's `EBOOT.PBP` once the game has been
downloaded (`/get/manifest`, `/get/file` or `/game/info`; `/cover` itself
never starts a download, so before that it is a placeholder). The 144x80
icon is scaled to fit the square, centred on a neutral dark grey (R=G=B=48)
background: never stretched, never cropped.

Success: status 200, `Content-Type: application/octet-stream`,
`Content-Length: size*size*4`, then exactly `size*size*4` bytes:

- RGBA8888, 4 bytes per pixel in memory order R, G, B, A.
- Rows top to bottom, pixels left to right, no padding, no header.
- This is the PSP GU `GU_PSM_8888` texture layout, so the buffer can be used
  as a texture directly (64 is a power of two; 32 and 64 need no padding, 96
  must be copied into a 128-wide texture buffer).
- The image is centre-cropped to a square and scaled (except the
  `ICON0.PNG` case above, which is letterboxed).

Headers: `X-AE-Cover: art` or `placeholder`, `X-AE-Size: <size>`.

When there is no art, it cannot be decoded, or the icon download fails, the
relay still returns 200 with a generated tile (colour derived from the id,
opaque, darker border), so a valid kind/id/size never fails.

Errors (text): `400 ERR size must be 32, 64 or 96`, `400 ERR kind must be
music or game`, `404 ERR unknown music id`, `404 ERR unknown catalog id`.

### Spotify

Shared errors: `503 ERR Spotify not set up: put spotify_client_id in
config.json on the laptop`, `503 ERR Spotify not linked: run 'python relay.py
spotify-login' on the laptop`, `503 ERR Spotify login expired: ...`,
`409 ERR no active Spotify device: start playback on a phone/PC first`,
`502 ERR Spotify refused (Premium account needed for remote control?)`,
`502 ERR Spotify rate limit; try again shortly`, `502 ERR Spotify HTTP <n>`.

#### GET /spotify/now

Always these seven `key=value` lines in this order:

```
OK
playing=1
track=Song Name
artist=Artist One, Artist Two
album=Album Name
progress_ms=61000
duration_ms=180000
device=Living Room Speaker
```

`playing` is `0` or `1`. When nothing is active: `playing=0`, empty strings
and zeros. Values never contain newlines; split on the first `=`.

#### POST /spotify/play, /spotify/pause, /spotify/next, /spotify/prev

No body. Response line 2 repeats the action:

```
OK
pause
```

#### GET /spotify/playlists

First 30 playlists:

```
OK
<count>
<playlist id>|<name>|<track count>
...
```

#### POST /spotify/playlist?id=<playlist id>

Starts that playlist on the active device. `id` is the value from
`/spotify/playlists` (letters and digits only).

```
OK
playlist <id>
```

Error: `400 ERR bad playlist id`.

### Remote browser (/web/*)

Any `/web` call may answer:

| status | body line 1 | meaning |
|---|---|---|
| 403 | `ERR web disabled` | `web_enabled` is off, or this client is not in `web_clients` |
| 423 | `ERR locked` | ask for the PIN and `POST /web/unlock` (never returned by `/web/state` and `/web/unlock`) |

Calls that need the browser can also answer `503 ERR no Chrome on the
laptop: install it or set chrome_path`, `503 ERR chrome_path in
config.json not found`, `409 ERR browser profile in use: close the
browser-login window`, `503 ERR Chrome did not start in time`,
`503 ERR Chrome exited at start (profile in use?)`, `503 ERR Chrome started
but could not be controlled`, `503 ERR browser not ready; try again` or
`502 ERR browser did not respond; try again`. The first such call after the
relay starts (or after an idle stop) launches Chrome: allow 30 s.

Coordinates are pixels of the last frame picture, (0,0) at the top left.

#### POST /web/open

Body: a URL or search words (UTF-8). `http://` and `https://` URLs are
used as they are; text that contains a dot and no spaces and looks like a
host name gets `https://` in front (`example.com/news`); anything else is
searched with `search_url`.

```
OK
https://example.com/news
```

Line 2 is what was opened: printable ASCII, percent-encoded, international
host names in punycode, at most 400 characters. The page keeps loading
after `OK`; watch `/web/frame`.

Errors: `400 ERR nothing to open`, `400 ERR bad url`, `403 ERR blocked:
<scheme>: urls are not allowed`, `403 ERR blocked: private or local
address`, `403 ERR blocked: port used by the relay`, `502 ERR cannot
resolve host`.

#### GET /web/frame?since=<seq>

Waits up to 1.5 s for a picture whose sequence number differs from
`since`.

- New picture: status 200, `Content-Type: image/jpeg`, `Content-Length`,
  and headers `X-AE-Seq: <int>`, `X-AE-Url: <ascii url>`,
  `X-AE-Title: <ascii title, may be empty>` (both at most 400 chars, no
  `|`), then a baseline (non-progressive) JPEG of at most 480x272 pixels
  (480x272 in both modes today; read the size from the JPEG).
- No new picture in time: status **204**, `Content-Length: 0`, empty body,
  `X-AE-Seq: <current seq>`. Just ask again.

Pass `since=0` the first time and the last `X-AE-Seq` afterwards. The
sequence number grows with every new picture and also when only the page
title or URL changed (same picture, new headers). Any `since` other than
the current sequence number gets the current picture at once, so a client
or relay restart resynchronises by itself. Error: `400 ERR bad since
parameter`.

#### POST /web/click?x=<int>&y=<int>

Taps (mobile mode) or left-clicks (desktop mode) that point of the picture.

```
OK
```

Errors: `400 ERR bad x parameter`, `400 ERR bad y parameter`.

#### POST /web/scroll?dy=<int>

Scrolls by `dy` picture pixels with the mouse wheel; positive = down.
Error: `400 ERR bad dy parameter`.

#### POST /web/type

Body: text (UTF-8), inserted into the focused field as if typed. It does
not press Enter. Tap a field first.

#### POST /web/key?k=<key>

`k` is one of `Enter`, `Backspace`, `Tab`, `Escape`, `Up`, `Down`, `Left`,
`Right`, `PageUp`, `PageDown`. Error: `400 ERR unknown key`.

#### POST /web/back, /web/forward, /web/reload

History back / forward, reload. Back on a tab that a page opened and that
has no history of its own closes it and shows the page underneath.

#### POST /web/mode?m=mobile|desktop

Switches the viewport and user agent and reloads the page. Error:
`400 ERR mode must be mobile or desktop`.

All of the above answer `OK` (one line) on success.

#### GET /web/state

Always these four lines in this order:

```
OK
locked=0
url=https://example.com/news
title=Example News
mode=mobile
```

`locked` is `0` or `1`; `url` and `title` are empty while locked (and
before the first page). `/web/state` never starts Chrome and does not
count as activity. `/web/state?pin=1` says that the PIN sheet was opened on
the PSP: the laptop then shows the PIN again if it has not just done so.

#### POST /web/unlock

Body: the 6-digit PIN (spaces and line breaks ignored).

```
OK
```

A wrong PIN answers `403 ERR bad pin` after about 1 s. After 5 wrong PINs
in a row every attempt answers `429 ERR too many wrong PINs; wait 5
minutes` for 5 minutes.

### Laptop screen (/screen/*)

Both calls follow the `/web` rules, so both may answer `403 ERR web
disabled`, and `423 ERR locked` until the web PIN is accepted with
`POST /web/unlock`. `503 ERR screen not available on this computer` (not
Windows) and `503 ERR the screen needs Pillow on the laptop` are also
possible. There is no call that clicks or types.

#### GET /screen/state

```
OK
2160 1440
live
```

Line 2: width and height of the laptop's screen in real pixels. Line 3:

| state | meaning |
|---|---|
| `live` | pictures are available |
| `hidden` | a window that may show passwords is open on the laptop |
| `locked` | Windows is locked (this is not the web PIN) |
| `off` | `screen_enabled` is not `true` |

#### GET /screen/frame?x=<0..1000>&y=<0..1000>&z=<1..8>&seq=<last seq>

`x`,`y` is the centre of the view in thousandths of the screen, `z` the zoom:
1 shows the whole screen between black bars, 2 and up fill the picture.
Values outside the ranges are clamped and views stop at the screen's edges.
Left out, they are 500, 500 and 1. Use `seq=0` the first time and the last
`X-AE-Seq` afterwards.

- Picture: status 200, `Content-Type: image/jpeg`, `Content-Length`,
  `X-AE-Seq: <int, below 2^31>`, then a baseline 4:2:0 JPEG of exactly
  480x272 pixels, at most 60000 bytes, with the mouse pointer drawn in.
- Nothing changed in this view since `seq`: status **204**, empty body, same
  `X-AE-Seq`. The answer waits up to 0.2 s for the next capture, so a client
  may ask again at once. A new `x`, `y` or `z` gets its picture at once.

| status | body line 1 | meaning |
|---|---|---|
| 400 | `ERR bad x parameter` (`y`, `z`, `seq`) | not a number |
| 403 | `ERR screen is off` | state `off` |
| 409 | `ERR hidden: a password window is open` | state `hidden` |
| 423 | `ERR locked` | the web PIN is needed |
| 423 | `ERR Windows is at its sign-in screen` | state `locked` |
| 503 | `ERR no screen picture; try again` | Windows gave no picture |

Both kinds of 423 can be told apart by the text, or by `/screen/state`: it
answers 423 itself for the PIN, and 200 with `locked` for Windows.

### Minimal request examples

```
GET /ping HTTP/1.0
X-AE-Key: ABCDEFGH23

```

```
POST /claude HTTP/1.0
X-AE-Key: ABCDEFGH23
X-AE-Conv: chat1
Content-Length: 23

What is a PSP 3000 CPU?
```

(`Content-Length` must be the exact byte count of the body.)
