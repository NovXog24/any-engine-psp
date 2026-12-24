# The relay: every switch and setting

The relay is the program on the PC. `start.bat` starts it, and [the setup](SETUP.md) explains the first start. This page is for afterwards. For developers there is [relay/README.md](../relay/README.md).

## Switch things on

The web, the PC's screen, downloads, voice typing and the page for phones are off until you say yes. The chat answers when Ollama runs, and films and music come only from the folders below. Either answer the questions at the first start, or do this. The relay notices a saved `relay\config.json` by itself; it only has to be started again for the port, for folders and for programs.

| You want | Do this |
|---|---|
| **Web pages** | `start.bat web on` |
| **The PC's screen and Spotify's window** | `start.bat screen on` (`screen off` ends it at once). The PSP asks for a 6-digit PIN, and `start.bat show-key` shows it. With `"screen_pin": false` this PSP's own key is enough |
| **Films** | put them into the folder `relay\movies`, or name your folders in `movie_dirs`. Needs [ffmpeg](https://ffmpeg.org) in `PATH`: `winget install --id Gyan.FFmpeg --exact --source winget`, then start the relay in a new window |
| **Your own music** | put it into `relay\music`, or name another folder in `music_dir`. Files that are not MP3 need ffmpeg |
| **The chat with a local AI** | [Ollama](https://ollama.com) on this PC, and the name of any of its models in `local_ai_model` |
| **Voice typing** | `add-voice.bat`. Then hold SQUARE and talk |
| **The chat on phones and other computers at home** | `"card_page": true`. The PSP then puts one file, `PC-AI.html`, onto its card. Open it from there on any device in your network |
| **Downloads from websites** | `"web_downloads": true` |

The first film after a restart can take a moment longer, because Windows looks ffmpeg through before it lets it start. The PSP says so and waits.
Measured on the author's Toughbook with a test link, not on the PSP itself: the first picture came after 8.8 seconds right after a restart and after 1.0 second the second time,
and the relay was never silent for more than 2.0 seconds.

To start the relay at every sign-in without a window, let Windows' Task Scheduler run `.venv\Scripts\pythonw.exe relay\run_relay.pyw`. It writes `relay\logs\relay.log` and starts the relay again if it ever stops.

## Use your home Wi-Fi instead of the hotspot

The PC's own hotspot is the fastest way, because nothing goes through a router. To use your home network as well:

1. Find this PC's address there: Settings > Network & internet > your connection > IPv4 address, for example 192.168.1.50.
2. Add it to `listen` in `relay\config.json`: `["127.0.0.1", "192.168.137.1", "192.168.1.50"]`. `["*"]` means every network this PC is in.
3. Open the firewall for your home network, in PowerShell as administrator:

   ```powershell
   New-NetFirewallRule -DisplayName "ANY ENGINE home" -Direction Inbound -Action Allow -Protocol TCP -LocalPort 8765 -Profile Private -RemoteAddress LocalSubnet
   ```

4. On the PSP, type the same address in SETUP under *The Toughbook's address*. (The app calls every PC "the Toughbook", because that is what it was built on.)

The PSP only sees 2.4 GHz networks. Never forward the port in your router. Addresses from the internet get no answer, whatever is set.

## When the picture stands still

Two things cost pictures when a laptop is in the home Wi-Fi and gives off its own at the same time:

- **Two bands.** If the PC's Wi-Fi is on 5 GHz at home and its hotspot on 2.4 GHz, one radio jumps between both, and the PSP's picture stalls for seconds. Best: a network cable for the PC, or its home Wi-Fi on 2.4 GHz. With `"wifi_helper": true` the relay sees the problem and can bring the home connection back to 2.4 GHz. It only does that when you also make the file `relay\logs\radio.json` with `{"prefer": 1}` in it, because it switches the hotspot off for about 25 seconds.
- **Searching for networks.** On my laptop's card (Intel 8260) one search takes about 10 seconds, and for about 8 of them the PSP is not heard. While a PSP watches, the same helper asks Windows to pause its own background search. Other programs that search still do harm; for me it was a network monitor.

## Settings

They are in `relay\config.json`. [config.example.json](../relay/config.example.json) has every setting with its default. The ones that matter first:

| Setting | Default | Meaning |
|---|---|---|
| `listen` | this PC, its hotspot | the PC's own addresses that answer. `["*"]`: all of them |
| `link_only`, `shared_key` | `true`, `false` | encrypted link only, and no typed key that several devices share. Leave them |
| `web_enabled` | `false` | web pages and live views on the PSP |
| `web_downloads` | `false` | files from websites, after a press on them |
| `web_home` | empty | the browser's first page. Empty: a few words, and nothing is fetched |
| `screen_enabled`, `screen_pin` | `false`, `true` | the PC's screen, and whether it needs the PIN |
| `stop_seconds` | `0` | STOP on the PC's corner note: a pause this long. `0`: the screen stays off until you switch it on again |
| `screen_hide_titles` | empty | more words in a window's title that hide the screen |
| `live_mute` | `true` | the PC's speakers are silent while the PSP listens |
| `ai_mode` | `local` | `local`: only the AI at home. `auto`: also what you switched on in the next lines. `claude`: only Claude, with a key and a model |
| `local_ai_url`, `local_ai_model`, `local_ai_name` | Ollama on this PC, `gemma3:1b`, `PC AI` | who answers in the chat, and its name there |
| `ai_silence`, `ai_mac` | `false` | the author's own assistant (Silence) and a model on a second computer. Leave both off |
| `music_dir`, `movie_dirs` | `music`, empty | your own files. Empty `movie_dirs`: the folder `movies` beside `relay.py` |
| `voice`, `voice_python` | `false`, empty | voice typing, and the full path of a Python that has numpy and onnxruntime. Empty: the one that runs the relay |
| `card_page` | `false` | offer `PC-AI.html` |
| `add_by_itself` | `false` | "Add games": take files from the listed websites without a tap |
| `wifi_helper` | `false` | see [When the picture stands still](#when-the-picture-stands-still) |
| `web_idle_lock_min`, `web_idle_stop_min` | `10`, `20` | when the browser locks, and when Chrome is closed. A page that nobody looks at sleeps after 20 seconds |

## Homebrew

**Add games**: open `http://127.0.0.1:8765/add-games` on the PC while the relay runs. It shows sites with free homebrew. What you download there is offered to the PSP after one tap on that page.

**Your own list**: `relay\catalog.csv` has one row for each program, in the form of [catalog.example.csv](../relay/catalog.example.csv).

- Only add freeware or open-source homebrew whose author allows the download, from the author's own page. Write what you checked into `license_note`. **No commercial games, no ISO files, no firmware.**
- The relay downloads once, checks that it is a ZIP with an `EBOOT.PBP` (or a bare one), refuses unsafe paths, links, encrypted or oversized archives, and hands the files over one by one. The app never writes to `PSP/SAVEDATA`.

## Update the app on the PSP

Put the new `EBOOT.PBP` (or a ZIP with `PSP/GAME/ANY_ENGINE/EBOOT.PBP`) into the folder `relay\app-update`. The PSP offers it on HOME and under SETUP, Update. The old program stays on the card as `EBOOT.OLD`. A new version comes only from this folder, which only you can fill.

## Spotify

Two ways, both without downloading or recording anything:

- MUSIC on the PSP shows the window of the Spotify app that is open on the PC. Playing music on demand needs whatever Spotify asks for on that PC.
- The older remote control: put a client ID from developer.spotify.com into `spotify_client_id`, set the redirect address `http://127.0.0.1:8766/callback` there, and run `start.bat spotify-login`. It needs Spotify Premium.

This project is not connected to Spotify, Apple, Sony or Google in any way.
