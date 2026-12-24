#!/usr/bin/env python3
"""ANY ENGINE's server for the Sony PSP 3000.

It runs on a computer at home and does for the PSP what the PSP cannot do
itself: a real browser, the computer's screen and sound, films, music, a chat
with an AI on this computer.  Python 3.13+ standard library only (optional:
Pillow for pictures, Chrome, ffmpeg).  novid_live.py is the protected link
between the two; each PSP has its own key.

    python relay.py                 start the server (port 8765)
    python relay.py show-key        print the PIN and the typed key
    python relay.py new-key         a new PIN and a new typed key
    python relay.py web on|off      may a PSP open web pages
    python relay.py screen on|off   may a PSP see and use this screen
    python relay.py spotify-login   one-time Spotify OAuth (PKCE) in the browser
    python relay.py browser-login   open Chrome on the relay's browser profile
                                    so you can sign in to sites once
    python relay.py screen-note     (used by the relay itself) the corner note
                                    shown while the PSP watches the screen

Wire format (see PROTOCOL.md): every response is ASCII text/plain, first line
"OK" or "ERR <msg>", then the payload.  The only exceptions are successful
GET /get, /get/file, /music/get, /cover, /web/frame and /screen/frame, which
return raw bytes with Content-Length, and /local/psp (this computer only),
which speaks JSON to the PSP space inside Silence.
"""

import base64
import collections
import csv
import datetime
import functools
import glob
import hashlib
import hmac
import http.client
import importlib.util
import io
import ipaddress
import json
import os
import queue
import re
import secrets
import select
import shutil
import socket
import ssl
import stat
import struct
import subprocess
import sys
import tempfile
import textwrap
import threading
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
import zipfile
import zlib
from html.parser import HTMLParser
from http.server import BaseHTTPRequestHandler, HTTPServer, ThreadingHTTPServer

VERSION = "2.4"
DEFAULT_PORT = 8765
WRAP = 58                          # PSP screen columns for prose
MAX_BODY = 8 * 1024                # largest request body accepted from the PSP
CARD_BODY, CARD_SOUND = 64 << 10, 640 << 10      # and from PC-AI.html
MAX_GET_BYTES = 200 * 1024 * 1024  # largest download from the catalog
MAX_READ_TEXT = 12 * 1024          # /read text cap
MAX_READ_HTML = 2 * 1024 * 1024    # raw HTML read from a page before giving up
MAX_REDIRECTS = 5
HEAD_SECONDS, HEAD_BYTES = 15, 64 << 10    # the first lines of a request, in all
SHAKE_SECONDS = 12                 # until a key has to be shown, in all
LAST_WORDS = 1.5                   # to read them, before a connection closes
# Connections at the same time: from this computer, from everybody who has not
# shown a key yet, from one device, from all devices.
MOST_HERE, MOST_WAITING, MOST_EACH, MOST_AT_ONCE = 16, 32, 16, 64
MOST_KNOWN = 64                    # addresses that have shown a key
HISTORY_TURNS = 12                 # user+assistant pairs kept per conversation
MAX_CONVERSATIONS = 32
CLAUDE_MAX_TOKENS = 4000          # thinking + reply; CLAUDE_SYSTEM keeps replies short
USER_AGENT = "ANY_ENGINE-relay/" + VERSION

ANTHROPIC_URL = "https://api.anthropic.com/v1/messages"
ANTHROPIC_VERSION = "2023-06-01"
FALLBACK_BETA = "server-side-fallback-2026-07-01"
CLAUDE_SYSTEM = (
    "You are answering on a Sony PSP handheld with a tiny 58-column text "
    "screen. Reply in concise plain text only: no Markdown, no tables, no "
    "code fences, no emoji, ASCII characters only. Keep answers short "
    "(a few sentences, or a short list with '-' bullets) unless the user "
    "explicitly asks for more detail."
)
# The Toughbook AI: a small model on this laptop (Ollama, localhost only).
# It is what answers ("ai_mode": "auto"). Claude is never needed and never
# asked by itself, not even when a key is saved: only "ai_mode": "claude", or
# "claude_extra": true for the times the Toughbook AI cannot answer.
# "silence" asks the Silence that runs on this laptop first; when it cannot
# answer, the PSP is told why in one line and "auto" answers instead.
AI_MODES = ("auto", "claude", "local", "silence")
SILENCE_PORT = 7860                # on 127.0.0.1, never anywhere else
SILENCE_WAIT = 180                 # seconds one question may take there
SILENCE_DOOR = 7862                # on 127.0.0.1: Silence's own quick lane
SILENCE_FIRST = 120                # seconds for its first word: it may have
#                                    to look something up on the web first
SILENCE_LOGIN_PAUSE = 60           # seconds before a refused login is retried
SILENCE_MAX_BYTES = 2 * 1024 * 1024
SILENCE_MAX_REPLY = 12 * 1024      # characters of one answer sent to the PSP
PSP_WAIT = 285                     # the PSP hangs up after 300 s of silence
LOCAL_AI_URL = "http://127.0.0.1:11434"
LOCAL_AI_MODEL = "gemma3:1b"
LOCAL_AI_MAX_TOKENS = 350
LOCAL_AI_NAME = "PC AI"            # shown before its replies: [PC AI]
LOCAL_AI_INFO_TTL = 600            # seconds a model's own system prompt is cached
# The owner's other computer (the MacBook) does the heavy thinking while it is
# on: the model bridge on this laptop passes the question over a link that
# only these two computers can open. Off, asleep or slow: this laptop answers.
MAC_AI_URL = "http://127.0.0.1:11700"
MAC_AI_NAME = "MacBook AI"
MAC_AI_MODELS = ("qwen3.5:4b-q4_K_M", "qwen3.5:4b")   # the first one it has
MAC_AI_KEEP = 45.0                 # seconds one look at it holds
MAC_AI_WAIT = 1.2                  # longest a question waits for that look
MAC_AI_FIRST = 30                  # seconds until its first words must come
MAC_AI_REST = 90.0                 # after it let a question down
NOT_RUNNING = "the Toughbook AI is not running (start Ollama on the laptop)"
LOCAL_AI_SYSTEM = CLAUDE_SYSTEM + (
    " You are a small AI running offline on the user's own laptop: if you "
    "are not sure of a fact, say so plainly instead of guessing."
)

SPOTIFY_AUTH_URL = "https://accounts.spotify.com/authorize"
SPOTIFY_TOKEN_URL = "https://accounts.spotify.com/api/token"
SPOTIFY_API = "https://api.spotify.com/v1"
SPOTIFY_REDIRECT = "http://127.0.0.1:8766/callback"
SPOTIFY_SCOPES = ("user-read-playback-state user-modify-playback-state "
                  "user-read-currently-playing playlist-read-private")

CATALOG_FIELDS = ["id", "title", "author", "category", "size_kb", "url",
                  "license_note", "icon_url"]   # icon_url is optional
MUSIC_EXTS = (".mp3", ".m4a", ".flac")
COVER_SIZES = (32, 64, 96)
MAX_ART_BYTES = 8 * 1024 * 1024    # embedded art / icon download cap
MAX_PNG_DIM = 2048                 # pure-python PNG decoder limit
EASY_TO_TYPE = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # no 0/O/1/I confusion

MAX_INSTALL_BYTES = 300 * 1024 * 1024  # unpacked size cap for a game zip
MAX_INSTALL_ENTRIES = 2000             # entry cap for a game zip
MAX_INSTALL_NAMES = 2 * 1024 * 1024    # its list of names
MAX_INSTALL_PATH = 200                 # longest relpath in a manifest
MAX_SFO_BYTES = 64 * 1024
PBP_SECTIONS = ("PARAM.SFO", "ICON0.PNG", "ICON1.PMF", "PIC0.PNG",
                "PIC1.PNG", "SND0.AT3", "DATA.PSP", "DATA.PSAR")
COVER_BG = (48, 48, 48)            # neutral letterbox colour for ICON0
EMBED_ART_DIM = 200                # cover embedded in MP3s: max side (px)
EMBED_ART_BYTES = 30 * 1024        #                         max JPEG size

WEB_W, WEB_H = 480, 272            # PSP screen: frame size and mobile view
WEB_DESKTOP = (960, 544)           # desktop CSS viewport (frames halved)
WEB_FRAME_WAIT = 1.5               # /web/frame long-poll, seconds
WEB_PIN_TRIES = 5                  # wrong PINs before a pause ...
WEB_PIN_PAUSE = 300                # ... of this many seconds, then twice that
WEB_PIN_LONGEST = 24 * 3600        # ... and so on, up to a day
WEB_PIN_SHARED = 15                # wrong ones from all without an own key
PIN_POPUP_GAP = 180                # seconds between PIN pop-ups on the laptop
PIN_POPUP_QUIET = 30               # not asked for so long: a new visit
WEB_MAX_PAGES = 4                  # tabs kept open (popups stack)
WEB_MAX_TEXT_FIELD = 400           # url/title cap in headers and state
DEFAULT_SEARCH_URL = "https://www.google.com/search?q={q}"
MOBILE_UA = ("Mozilla/5.0 (Linux; Android 10; K) AppleWebKit/537.36 "
             "(KHTML, like Gecko) Chrome/%s.0.0.0 Mobile Safari/537.36")
LOGIN_URLS = ("https://accounts.google.com/", "https://discord.com/login")
WINDOWS = {"icloud": "https://www.icloud.com/"}   # each with its own sign-in
WEB_MAX_LOAD = 4 * 1024 ** 3       # largest film kept from a page
WEB_MAX_FILE = 1024 ** 3           # ... and anything else
WEB_MAX_LOADS = 3                  # downloads for one press, and at a time
WEB_KEEP_FREE = 5 * 1024 ** 3      # no download fills the disk up
WEB_PRESSED = 60.0                 # so long a press on a website counts there
# Downloads that keep their name, because a double click on them starts nothing.
# All others get ".blocked" at the end: programs, shortcuts, desktop.ini ...
PLAIN_FILES = frozenset((
    ".jpg .jpeg .png .gif .webp .bmp .heic .heif .avif .tif .tiff .pdf .txt "
    ".epub .mobi .cbz .cbr .csv .md .srt .vtt .nfo .docx .xlsx .pptx .odt .ods "
    ".odp .zip .7z .rar .gz .tgz .tar .bz2 .xz .pbp").split())
MAX_PICTURE = 16_000_000           # pixels: a tiny file can hold a huge one
PICTURES = ("PNG", "JPEG", "GIF", "BMP", "WEBP")    # others are never opened
WEB_WARM_KEEP = 600.0              # s Chrome waits for a PSP that said hello
WEB_REST = 20                    # seconds after the last look: the page sleeps

SCREEN_GAP = 0.2                   # seconds between captures (5 a second)
SCREEN_MAX_ZOOM = 8
SCREEN_JPEG_BYTES = 60 * 1000      # largest picture sent to the PSP
SCREEN_JPEG_QUALITY = (82, 74, 66, 58, 50, 42, 34, 26, 18, 10)
SCREEN_VIEWS = 4                   # last pictures remembered (one per view)
SCREEN_HOLD = 1.0                  # secret window gone: wait for its fade-out
SCREEN_NOTE_KEEP = 5.0             # the corner note outlives the last frame
SCREEN_NOTE_RETRY = 30.0           # seconds before a failed note is retried
SCREEN_NOTE_TEXT = ("Your PSP is using this screen", "STOP")
SCREEN_STOP = 7                    # exit code of the note: STOP was tapped
# Window titles that mean "secrets on the screen" (compared in lower case).
SCREEN_SECRET = re.compile(
    r"\bany engine\b.*\b(wi-?fi|logins?|key|pin|join)\b|\bjoin\b.*\bany engine\b|"
    r"password|passphrase|passcode|passkey|recovery key|credential|"
    r"\bkey and pin\b|"
    r"authenticator|bitwarden|keepass|lastpass|dashlane|nordpass|"
    r"proton pass|roboform|enpass|keeper (vault|security|desktop)|"
    r"windows security|windows hello|user account control|"
    r"\b(sign|log)[ -]?ins?\b|\bconfig\.json\b|"  # the relay's own secrets
    r"^settings$")   # Windows Settings: its pages show Wi-Fi passwords

HERE = os.path.dirname(os.path.abspath(__file__))
# Written by Silence when the owner lets the PSP talk to it (see SilenceChat).
SILENCE_KEY = os.path.join(os.path.dirname(HERE), "silence-full", "cache",
                           "door.key")
SILENCE_LINK = os.path.join(os.path.dirname(HERE), "silence-full", "data",
                            "psp_link.bin")


def _load_live():
    """novid_live.py lies beside this file; without it only the old, plain
    connection works."""
    path = os.path.join(HERE, "novid_live.py")
    if not os.path.isfile(path):
        return None
    if "novid_live" not in sys.modules:
        spec = importlib.util.spec_from_file_location("novid_live", path)
        module = importlib.util.module_from_spec(spec)
        sys.modules["novid_live"] = module
        spec.loader.exec_module(module)
    return sys.modules["novid_live"]


live = _load_live()
swap = live.swap if live is not None else os.replace
voice = live.beside("novid_voice") if live is not None and os.path.isfile(
    os.path.join(HERE, "novid_voice.py")) else None
card = live.beside("novid_card") if live is not None and os.path.isfile(
    os.path.join(HERE, "novid_card.py")) else None
add = live.beside("novid_add") if live is not None and os.path.isfile(
    os.path.join(HERE, "novid_add.py")) else None
band = live.beside("novid_band") if live is not None and os.name == "nt" and \
    os.path.isfile(os.path.join(HERE, "novid_band.py")) else None
PIN_POPUP_LOCK = threading.Lock()


def pin_popup_command():
    """Command that shows the web PIN on the laptop screen (Windows), or None.

    The window script lives in the server's admin folder next to the relay
    folder; it shows the PIN only on that screen and saves it nowhere."""
    if os.name != "nt":
        return None
    script = os.path.join(os.path.dirname(HERE), "admin", "show_logins.ps1")
    if not os.path.isfile(script):
        return None
    return ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass",
            "-WindowStyle", "Hidden", "-STA", "-File", script,
            "-Reason", "psp"]


def ask_windows_to_close(pid):
    """Press the X of every visible window that program `pid` owns."""
    if os.name != "nt":
        return
    import ctypes
    from ctypes import wintypes as wt
    user = ctypes.WinDLL("user32")
    callback = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
    user.EnumWindows.argtypes = (callback, wt.LPARAM)
    user.IsWindowVisible.argtypes = (wt.HWND,)
    user.GetWindowThreadProcessId.argtypes = (wt.HWND,
                                              ctypes.POINTER(wt.DWORD))
    user.PostMessageW.argtypes = (wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)

    def look(hwnd, _):
        owner = wt.DWORD()
        user.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
        if owner.value == pid and user.IsWindowVisible(hwnd):
            user.PostMessageW(hwnd, 0x0010, 0, 0)            # WM_CLOSE
        return True

    user.EnumWindows(callback(look), 0)


def close_pin_window(proc, wait=2.0):
    """Close a PIN window this relay opened itself: politely first, then by
    ending that one program.  Windows cannot give its number to another
    program while `proc` exists, so nothing else can be hit."""
    try:
        end = time.monotonic() + wait
        while proc.poll() is None:
            try:
                ask_windows_to_close(proc.pid)
                proc.wait(0.2)
                break
            except subprocess.TimeoutExpired:
                if time.monotonic() < end:
                    continue               # it may only be about to appear
            except (AttributeError, OSError):
                pass
            proc.terminate()
            break
    except Exception:
        pass                               # the PIN itself was accepted


# --------------------------------------------------------------------------
# Text helpers
# --------------------------------------------------------------------------

_TRANSLIT = {
    0x2018: "'", 0x2019: "'", 0x201A: "'", 0x201B: "'", 0x2032: "'",
    0x201C: '"', 0x201D: '"', 0x201E: '"', 0x2033: '"',
    0x00AB: '"', 0x00BB: '"',
    0x2010: "-", 0x2011: "-", 0x2012: "-", 0x2013: "-", 0x2014: "-",
    0x2015: "-", 0x2212: "-",
    0x2026: "...", 0x2022: "*", 0x00B7: "*", 0x2192: "->", 0x2190: "<-",
    0x00A0: " ", 0x2009: " ", 0x200A: " ", 0x202F: " ", 0x2003: " ",
    0x2002: " ", 0x200B: "", 0xFEFF: "",
    0x00DF: "ss", 0x00C6: "AE", 0x00E6: "ae", 0x00D8: "O", 0x00F8: "o",
    0x0141: "L", 0x0142: "l", 0x0152: "OE", 0x0153: "oe",
    0x00A9: "(c)", 0x00AE: "(R)", 0x2122: "(TM)", 0x20AC: "EUR",
    0x00A3: "GBP", 0x00D7: "x", 0x00B0: " deg",
}


def to_ascii(text):
    """Transliterate to printable ASCII (plus \\n); drop what cannot map."""
    if not isinstance(text, str):
        text = str(text)
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\t", " ")
    text = text.translate(_TRANSLIT)
    text = unicodedata.normalize("NFKD", text)
    out = []
    for ch in text:
        o = ord(ch)
        if ch == "\n" or 32 <= o < 127:
            out.append(ch)
    return "".join(out)


def size_words(kb):
    """"640 KB", "12.5 MB"; "" when the size is not known."""
    if kb <= 0:
        return ""
    return "%d KB" % kb if kb < 1000 else "%.1f MB" % (kb / 1024)


def one_line(text, limit=120):
    """ASCII, single line, no '|', trimmed - for fields and ERR messages."""
    s = to_ascii(text).replace("\n", " ").replace("|", "/")
    s = re.sub(r" {2,}", " ", s).strip()
    return s[:limit]


def wrap_prose(text, width=WRAP):
    """ASCII-fold and hard-wrap prose to <= width columns."""
    lines = []
    blank = True  # suppress leading / repeated blank lines
    for raw in to_ascii(text).split("\n"):
        raw = raw.rstrip()
        if not raw.strip():
            if not blank:
                lines.append("")
            blank = True
            continue
        blank = False
        indent = re.match(r" {0,8}", raw).group(0)
        wrapped = textwrap.wrap(raw.strip(), width=width - len(indent),
                                break_long_words=True,
                                break_on_hyphens=False) or [""]
        lines.extend(indent + w for w in wrapped)
    while lines and lines[-1] == "":
        lines.pop()
    return "\n".join(lines)


class Talk:
    """An answer on its way to the PSP while the AI still writes it.  The
    lines break where wrap_prose would break them, so the PSP joins them the
    same way.  talk(who, words) sends; end() closes the answer."""

    def __init__(self, handler, steps=False):
        self.handler, self.steps = handler, steps
        self.begun = self.gone = self.over = self.opened = False
        self.col, self.word, self.breaks, self.out = 0, "", 0, []

    def watch(self, stream):
        """The PSP sends nothing after its question: something to read on the
        line means that it hung up.  Then the AI stops writing too."""
        def run():
            sock = self.handler.connection
            while not self.over and not stream.stopped:
                try:
                    if select.select([sock], [], [], 0.3)[0]:
                        self.gone = True
                except (OSError, ValueError):
                    self.gone = True
                if self.gone:
                    stream.stop()
                    return
        threading.Thread(target=run, name="talk", daemon=True).start()

    def __call__(self, who, words):
        if not self.begun:
            self.begun = True
            self._open()
            self._feed("[%s] " % who)
        self._feed(words)
        self._send()

    def step(self, text, mark="~"):
        """What Silence does before the first word (app 6.4), or with "!" why
        there is none."""
        if self.steps and not self.begun:
            self._open()
            self.out.append("%s%s\n" % (mark, one_line(to_ascii(text), 60)))
            self._send()

    def _open(self):
        if self.opened:
            return
        self.opened, h = True, self.handler
        try:
            h.send_response(200)
            h.send_header("Content-Type", "text/plain; charset=us-ascii")
            h.send_header("Cache-Control", "no-store")
            h.send_header("Connection", "close")
            h.end_headers()
        except OSError:
            self.gone = True
        self.out.append("OK\n")

    def end(self, more=""):
        if not self.begun:
            return
        self._feed(more)
        self._word()
        self.out.append("\n")
        self._send()

    def _feed(self, text):
        for ch in to_ascii(text):
            if ch == "\n":
                self._word()
                self.breaks += 1
            elif ch == " ":
                self._word()
            else:
                self.word += ch
                if len(self.word) >= WRAP:
                    self._word()

    def _word(self):
        word, self.word = self.word, ""
        start = self.breaks > 0 or not self.col
        word = word.replace("**", "").replace("`", "")
        if start and re.fullmatch(r"#{1,6}", word):
            return                         # Markdown: a heading
        if start and word in ("*", "+"):
            word = "-"
        if not word:
            return
        if self.col and self.breaks:
            self.out.append("\n" * min(self.breaks, 2))
            self.col = 0
        elif self.col and self.col + 1 + len(word) > WRAP:
            self.out.append("\n")
            self.col = 0
        elif self.col:
            self.out.append(" ")
            self.col += 1
        self.breaks = 0
        self.out.append(word)
        self.col += len(word)

    def _send(self):
        if self.out and not self.gone:
            try:
                self.handler.wfile.write("".join(self.out).encode("ascii"))
                self.handler.wfile.flush()
            except OSError:
                self.gone = True
        self.out = []


class CardTalk(Talk):
    """The same for PC-AI.html: every event is locked by itself."""
    marks = True

    def __init__(self, handler, cards, ident, asked):
        super().__init__(handler)
        self.cards, self.ident = cards, ident
        self.visit, self.number = str(asked["visit"]), asked["n"]
        self.sent, self.by, self.turn = 0, "", threading.Lock()

    def send(self, kind, **more):
        with self.turn:
            if self.gone:
                return
            try:
                line = self.cards.line(self.ident, dict(    # good for this
                    more, t=kind, v=self.visit,             # question alone
                    n=self.number, i=self.sent))
                if not self.sent:
                    self.handler.card_head(200)
                self.sent += 1
                self.handler.wfile.write(line)
                self.handler.wfile.flush()
            except (OSError, card.Refused):   # gone, or its key taken back
                self.gone = True

    def step(self, text, mark="~"):
        self.send("step", x=one_line(text, 120))

    def __call__(self, who, words):
        self.by, self.begun = self.by or who, True
        self.send("word", x=words)


# What the PSP can open when it is asked for in the chat. No AI is needed.
_PLACES = {
    "youtube": "https://m.youtube.com/", "google": "https://www.google.com/",
    "wikipedia": "https://en.m.wikipedia.org/",
    "reddit": "https://www.reddit.com/", "twitch": "https://m.twitch.tv/",
    "the news": "https://lite.cnn.com/", "news": "https://lite.cnn.com/",
    "cnn": "https://lite.cnn.com/", "the weather": "https://weather.com/",
    "weather": "https://weather.com/", "maps": "https://www.google.com/maps",
    "the map": "https://www.google.com/maps",
    "map": "https://www.google.com/maps",
    "internet archive": "https://archive.org/",
    "netflix": "https://www.netflix.com/",
    "pinterest": "https://www.pinterest.com/",
    "discord": "https://discord.com/app",
}
_PAGES = (
    (r"(tough ?book|screen|computer|desktop|pc)( screen| display)?", "desk",
     "Here is the Toughbook's screen."),
    (r"(music|songs?|spotify)( app)?", "spotify", "Here is your music."),
    (r"(movies?|films?|videos?)( list)?", "movies", "Here are your movies."),
    (r"games?( list)?", "games", "Here are your games."),
    (r"(notes?|notebook)", "notes", "Here are your notes."),
    (r"(web|web ?browser|browser|internet)", "web", "Here is the web."),
    (r"i ?cloud", "icloud", "Here is your iCloud."),
)


def spoken_wish(text):
    """"open youtube", "show me my screen", "search the web for ..." ->
    (what to say, what the PSP opens); None for everything else, which the AI
    answers.  Strict on purpose: a question is never taken for a wish."""
    t = " ".join(to_ascii(text).split())
    if not t or len(t) > 160 or t.endswith("?") and \
            not re.match(r"(?i)(can|could|would|will) you ", t):
        return None
    t = re.sub(r"(?i)^((hey|hi|ok|okay|yo)[ ,]+)?(silence[ ,:]+)?", "", t)
    t = re.sub(r"(?i)^(please |(can|could|would|will) you (please )?|i want "
               r"(you )?to |let me |let's )", "", t)
    t = re.sub(r"(?i)[ ,]*(please|now|right now|for me)?[.!? ]*$", "", t)
    m = re.match(r"(?i)(?:search|google|look up)(?: (?:the )?(?:web|internet)"
                 r"| online| google| up)?(?: for)? (.{2,120})$", t)
    if m:
        q = m.group(1).strip(" \"'")
        return ("Searching the web for %s." % q, "web " + q)
    m = re.match(r"(?i)(?:open|go to|show(?: me)?|see|watch|play|visit|launch|"
                 r"start|pull up|connect(?: me)? to|bring up|load)(?: up)? "
                 r"(.{2,120})$", t)
    if not m:
        return None
    what = m.group(1).strip(" \"'")
    if re.fullmatch(r"(?i)(https?://)?([a-z0-9-]+\.)+[a-z]{2,12}(/\S*)?",
                    what):
        return ("Opening %s." % what[:60], "web " + what)
    bare = re.sub(r"(?i)^(my |the |our |some )+", "", what)
    bare = re.sub(r"(?i)( web ?site| page| app)$", "", bare).lower()
    for pattern, page, say in _PAGES:
        if re.fullmatch(pattern, bare):
            return say, page
    if bare in _PLACES:
        return "Opening %s." % bare, "web " + _PLACES[bare]
    return None


def likely_wishes():
    """The wishes in the words most people use, for the speech engine: it
    prefers them when what it heard comes close (novid_voice.py)."""
    out = ["open " + p for p in _PLACES] + ["open the web", "open the browser"]
    for what in ("screen", "toughbook", "music", "games", "movies", "notes",
                 "icloud"):
        out += ["show my " + what, "open my " + what, "show me my " + what]
    return out + ["play my music", "open spotify", "play spotify",
                  "show the screen", "show the toughbook screen",
                  "show my toughbook screen", "open the toughbook screen",
                  "watch movies", "play games", "open games", "open movies"]


class _TextExtractor(HTMLParser):
    SKIP = {"script", "style", "noscript", "template", "svg", "iframe",
            "object", "canvas", "select", "form", "button", "nav", "footer"}
    BLOCK = {"p", "div", "section", "article", "header", "main", "aside",
             "h1", "h2", "h3", "h4", "h5", "h6", "ul", "ol", "table", "tr",
             "blockquote", "pre", "hr", "dl", "dt", "dd", "figure",
             "figcaption", "address"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []
        self.title_parts = []
        self._skip = 0
        self._in_title = False

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP:
            self._skip += 1
        elif tag == "title":
            self._in_title = True
        elif tag == "br":
            self.parts.append("\n")
        elif tag == "li":
            self.parts.append("\n- ")
        elif tag in ("td", "th"):
            self.parts.append(" ")
        elif tag in self.BLOCK:
            self.parts.append("\n\n")

    def handle_startendtag(self, tag, attrs):
        if tag == "br":
            self.parts.append("\n")
        elif tag in self.BLOCK:
            self.parts.append("\n\n")

    def handle_endtag(self, tag):
        if tag in self.SKIP:
            if self._skip:
                self._skip -= 1
        elif tag == "title":
            self._in_title = False
        elif tag in self.BLOCK:
            self.parts.append("\n\n")

    def handle_data(self, data):
        if self._in_title:
            self.title_parts.append(data)
        elif not self._skip:
            self.parts.append(data)


def html_to_text(html):
    """Return (title, text): scripts/styles/tags removed, whitespace tidy."""
    p = _TextExtractor()
    try:
        p.feed(html)
        p.close()
    except Exception:
        pass  # keep whatever was extracted from broken markup
    text = "".join(p.parts).replace("\r", "")
    text = re.sub(r"[ \t\f\v\u00a0]+", " ", text)
    text = re.sub(r" ?\n ?", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    title = re.sub(r"\s+", " ", "".join(p.title_parts)).strip()
    return title, text


# --------------------------------------------------------------------------
# Network safety helpers
# --------------------------------------------------------------------------

class RelayError(Exception):
    """An error that is safe to show to the PSP as 'ERR <msg>'."""

    def __init__(self, msg, status=502):
        super().__init__(msg)
        self.status = status


def _ip(addr):
    ip = ipaddress.ip_address(addr.split("%", 1)[0])
    mapped = getattr(ip, "ipv4_mapped", None)
    return mapped or ip


def client_allowed(addr):
    """True only for LAN / loopback clients (RFC1918, link-local, ULA)."""
    try:
        ip = _ip(addr)
    except ValueError:
        return False
    if ip.is_loopback:
        return True
    if ip.version == 4:
        return any(ip in n for n in _LAN_V4)
    return any(ip in n for n in _LAN_V6)


_LAN_V4 = [ipaddress.ip_network(n) for n in
           ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "169.254.0.0/16")]
_LAN_V6 = [ipaddress.ip_network(n) for n in ("fc00::/7", "fe80::/10")]
_INSIDE = ipaddress.ip_network("172.16.0.0/12")   # where Windows keeps the
#                                 networks of its virtual machines and of WSL


def way_out(ip):
    """The address this computer would use itself to reach that one; None when
    there is no way.  Nothing is sent."""
    try:
        with socket.socket(socket.AF_INET6 if ip.version == 6 else
                           socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect((str(ip), 9))
            return _ip(s.getsockname()[0])
    except (OSError, ValueError):
        return None


def is_public_ip(addr):
    """True if addr is a globally routable unicast address, and not this
    computer or one next to it.  With IPv6 every device at home has an address
    that looks like the internet, so "public" alone would let a website reach
    the router, a camera or this computer."""
    try:
        ip = _ip(addr)
    except ValueError:
        return False
    if not ip.is_global or ip.is_private or ip.is_loopback or \
            ip.is_link_local or ip.is_multicast or ip.is_reserved or \
            ip.is_unspecified or getattr(ip, "is_site_local", False):
        return False
    me = way_out(ip)
    return me is None or me.version != ip.version or \
        ip not in ipaddress.ip_network(
            "%s/%d" % (me, 24 if ip.version == 4 else 56), False)


def resolve_public(host, port):
    """Resolve host; raise unless EVERY address is public. Returns one IP."""
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except (socket.gaierror, UnicodeError, OSError):
        raise RelayError("cannot resolve host", 502)
    ips = [i[4][0] for i in infos]
    if not ips:
        raise RelayError("cannot resolve host", 502)
    for ip in ips:
        if not is_public_ip(ip):
            raise RelayError("blocked: private or local address", 403)
    return ips[0]


class _PinnedHTTPConnection(http.client.HTTPConnection):
    """Connects to a pre-validated IP (defeats DNS rebinding)."""

    def __init__(self, host, port, ip, timeout):
        super().__init__(host, port, timeout=timeout)
        self._ae_ip = ip

    def connect(self):
        self.sock = socket.create_connection((self._ae_ip, self.port),
                                             self.timeout)


@functools.lru_cache(maxsize=1)
def site_tls():
    """How a website must prove who it is.

    Windows gives Python only the root certificates that something on this
    computer has needed before (39 of more than 100 on the author's), so good
    websites were refused.  Mozilla's list, which comes with certifi, is added
    where certifi is installed.  The check itself stays as strict as it was."""
    ctx = ssl.create_default_context()
    try:
        import certifi
        ctx.load_verify_locations(certifi.where())
    except (ImportError, OSError):      # ssl.SSLError is an OSError
        pass
    return ctx


class _PinnedHTTPSConnection(http.client.HTTPSConnection):
    def __init__(self, host, port, ip, timeout):
        self._ae_ctx = site_tls()
        super().__init__(host, port, timeout=timeout, context=self._ae_ctx)
        self._ae_ip = ip

    def connect(self):
        raw = socket.create_connection((self._ae_ip, self.port), self.timeout)
        self.sock = self._ae_ctx.wrap_socket(raw, server_hostname=self.host)


def _split_http_url(url):
    try:
        u = urllib.parse.urlsplit(url)
        port = u.port
    except ValueError:
        raise RelayError("bad url", 400)
    if u.scheme not in ("http", "https"):
        raise RelayError("only http/https urls allowed", 400)
    if not u.hostname or u.username or u.password:
        raise RelayError("bad url", 400)
    return u, port or (443 if u.scheme == "https" else 80)


def fetch_page(url, timeout=15):
    """SSRF-safe GET for /read. Returns (final_url, content_type, bytes).

    Every hop (including redirects) is resolved, checked to be public and
    then connected to by the checked IP.
    """
    for _ in range(MAX_REDIRECTS + 1):
        u, port = _split_http_url(url)
        ip = resolve_public(u.hostname, port)
        cls = (_PinnedHTTPSConnection if u.scheme == "https"
               else _PinnedHTTPConnection)
        conn = cls(u.hostname, port, ip, timeout)
        try:
            path = u.path or "/"
            if u.query:
                path += "?" + u.query
            path = urllib.parse.quote(path, safe="/?&=%:@+,;~*'()!$-._")
            conn.request("GET", path, headers={
                "User-Agent": USER_AGENT,
                "Accept": "text/html,text/plain;q=0.9,*/*;q=0.1",
                "Accept-Encoding": "identity",
                "Connection": "close",
            })
            resp = conn.getresponse()
            if resp.status in (301, 302, 303, 307, 308):
                loc = resp.getheader("Location")
                if not loc:
                    raise RelayError("bad redirect from site", 502)
                url = urllib.parse.urljoin(url, loc)
                continue
            if resp.status != 200:
                raise RelayError("site returned HTTP %d" % resp.status, 502)
            ctype = resp.getheader("Content-Type") or ""
            data = resp.read(MAX_READ_HTML)
            return url, ctype, data
        except RelayError:
            raise
        except ssl.SSLCertVerificationError:
            raise RelayError("this website cannot prove who it is", 502)
        except ssl.SSLError:
            raise RelayError("TLS error talking to site", 502)
        except (OSError, http.client.HTTPException):
            raise RelayError("could not fetch page", 502)
        finally:
            conn.close()
    raise RelayError("too many redirects", 502)


def _named_at_home(host):
    """An address or a name that is clearly meant for a server at home."""
    try:
        ipaddress.ip_address(host)
        return True
    except ValueError:
        return "." not in host or host.lower().endswith(
            (".local", ".lan", ".home", ".home.arpa"))


def open_download(url, timeout=30):
    """Open an address from catalog.csv: the answer, to be read and closed.

    The owner wrote the first address, so it may be a server at home.  Where
    that one sends on to must be public, and is connected to by the address
    that was checked: no website can reach into the home this way."""
    for hop in range(MAX_REDIRECTS + 1):
        u, port = _split_http_url(url)
        there = u.hostname if not hop and _named_at_home(u.hostname) else \
            resolve_public(u.hostname, port)
        conn = (_PinnedHTTPSConnection if u.scheme == "https"
                else _PinnedHTTPConnection)(u.hostname, port, there, timeout)
        try:
            conn.request("GET", urllib.parse.quote(
                (u.path or "/") + ("?" + u.query if u.query else ""),
                safe="/?&=%:@+,;~*'()!$-._"), headers={
                    "User-Agent": USER_AGENT, "Accept-Encoding": "identity",
                    "Connection": "close"})
            resp = conn.getresponse()
        except ssl.SSLCertVerificationError:
            conn.close()
            raise RelayError("download source cannot prove who it is",
                             502) from None
        except (OSError, http.client.HTTPException):
            conn.close()
            raise RelayError("could not reach download source", 502) from None
        if resp.status in (301, 302, 303, 307, 308):
            to = resp.getheader("Location")
            conn.close()
            if not to:
                raise RelayError("bad redirect from the download source", 502)
            url = urllib.parse.urljoin(url, to)
            continue
        if not 200 <= resp.status < 300:
            conn.close()
            raise RelayError("download source returned HTTP %d" % resp.status,
                             502)
        resp.url = url
        return resp
    raise RelayError("too many redirects", 502)


def http_json(method, url, headers=None, body=None, timeout=60):
    """Outbound API call. Returns (status, parsed_json_or_None).

    Never raises for HTTP error statuses; raises RelayError when the network
    itself fails.  Tests replace this function.
    """
    return _fetch_json(None, method, url, headers, body, timeout)


_LOCAL_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def local_http_json(method, url, headers=None, body=None, timeout=60):
    """http_json for the Toughbook AI on this laptop: never through a
    proxy.  Tests replace this function."""
    return _fetch_json(_LOCAL_OPENER, method, url, headers, body, timeout)


class AiStream:
    """Ollama's /api/chat, word by word: an iterator over its lines.  stop()
    from another thread ends it, and the model stops writing."""

    def __init__(self, url, payload, first, most, headers=None):
        u = urllib.parse.urlsplit(url)
        self.most, self.stopped = most, False
        self.conn = http.client.HTTPConnection(u.hostname, u.port or 80,
                                               timeout=first)
        try:
            self.conn.request("POST", u.path, json.dumps(payload).encode(),
                              {"Content-Type": "application/json",
                               "User-Agent": USER_AGENT, **(headers or {})})
            self.sock = self.conn.sock
            self.answer = self.conn.getresponse()
        except (OSError, http.client.HTTPException):
            self.conn.close()
            raise RelayError(NOT_RUNNING, 503) from None
        self.status = self.answer.status

    def stop(self):
        self.stopped = True
        try:
            self.sock.shutdown(socket.SHUT_RDWR)
        except (OSError, AttributeError):
            pass

    def error(self):
        try:
            data = json.loads(self.answer.read(65536).decode("utf-8"))
            return str(data.get("error") or "")
        except (OSError, ValueError, AttributeError,
                http.client.HTTPException):
            return ""

    def __iter__(self):
        """The JSON objects.  The first may take `first` seconds, each other
        one `most`."""
        try:
            while True:
                line = self.answer.readline(1 << 20)
                if not line:
                    return
                try:
                    data = json.loads(line.decode("utf-8"))
                except ValueError:
                    continue
                if isinstance(data, dict):
                    yield data
                    try:
                        self.sock.settimeout(self.most)
                    except (OSError, AttributeError):
                        pass
        except (OSError, ValueError, AttributeError,
                http.client.HTTPException):
            raise RelayError("the AI stopped answering", 502) from None
        finally:
            self.conn.close()


def _fetch_json(opener, method, url, headers, body, timeout):
    req = urllib.request.Request(url, data=body, method=method,
                                 headers=headers or {})
    try:
        with (opener.open(req, timeout=timeout) if opener else
              urllib.request.urlopen(req, timeout=timeout,
                                     context=site_tls())) as r:
            status, raw = r.status, r.read()
    except urllib.error.HTTPError as e:
        status, raw = e.code, e.read()
    except (urllib.error.URLError, OSError, http.client.HTTPException):
        raise RelayError("network error reaching " +
                         (urllib.parse.urlsplit(url).hostname or "server"))
    try:
        data = json.loads(raw.decode("utf-8")) if raw else None
    except (ValueError, UnicodeDecodeError):
        data = None
    return status, data


# --------------------------------------------------------------------------
# Config
# --------------------------------------------------------------------------

# What counts where config.json says nothing.  Everything that lets somebody in,
# shows something of this computer or asks another program is off, and the owner
# switches on what is wanted.
DEFAULT_CONFIG = {
    "pairing_key": "",
    "port": DEFAULT_PORT,
    "listen": ["127.0.0.1", "192.168.137.1"],    # this computer and its own
    #                      Wi-Fi; "*": also the network it is in itself
    "link_only": True,           # only the protected link, no plain HTTP
    "shared_key": False,         # True: the typed pairing key opens that link;
    #                              False: only devices with a key of their own
    "anthropic_api_key": "",
    "claude_model": "",          # needed when Claude is chosen
    "claude_effort": "low",
    "claude_fallbacks": True,
    "ai_mode": "local",
    "claude_extra": False,
    "local_ai_outside": False,
    "silence_port": SILENCE_PORT,
    "silence_link": "",
    "local_ai_url": LOCAL_AI_URL,
    "local_ai_model": LOCAL_AI_MODEL,
    "local_ai_name": LOCAL_AI_NAME,
    "local_ai_ctx": 0,
    "ai_silence": False,         # Silence itself answers the PSP first
    "ai_mac": False,             # the model on a second computer
    "ai_mac_url": MAC_AI_URL,
    "ai_mac_model": "",
    "spotify_client_id": "",
    "spotify_refresh_token": "",
    "music_dir": "music",
    "web_enabled": False,
    "web_downloads": False,      # files from websites, after a press on them
    "web_clients": [],
    "web_pin": "",
    "web_idle_lock_min": 10,
    "web_idle_stop_min": 20,
    "web_allow_private": [],
    "web_jpeg_quality": 55,
    "search_url": DEFAULT_SEARCH_URL,
    "web_home": "",              # first page; empty: a few words
    "chrome_path": "",
    "browser_profile": "",
    "browser_headless": True,
    "screen_enabled": False,     # a PSP may see and use this computer
    "screen_pin": True,          # ... with the PIN, whatever key it has
    "screen_hide_titles": [],
    "stop_seconds": 0,           # STOP on the corner note: a pause this long;
    #                              0: screen_enabled is switched off
    "live_mute": True,           # this computer is silent while the PSP listens
    "voice": False,              # hold a button on the PSP and talk
    "voice_python": "",          # empty: Silence's own
    "card_page": False,          # PC-AI.html on the memory card, on phones
    "movie_dirs": [],            # empty: only the folder "movies" beside this
    "add_by_itself": False,      # "Add games": without a tap when a file comes
    #                              from one of the websites on that page
    "wifi_helper": False,        # novid_band.py keeps the radio on one band
}
# Read again whenever the owner saved config.json: a new choice of who answers
# the chat counts from the next question on, without a restart.
CHAT_SETTINGS = ("anthropic_api_key", "claude_model", "claude_effort",
                 "claude_fallbacks", "claude_extra", "ai_mode",
                 "ai_mode_before", "local_ai_url", "local_ai_model",
                 "local_ai_name", "local_ai_ctx", "local_ai_outside")
# The same for who may come in and what is to be seen.
DOOR_SETTINGS = ("listen", "link_only", "shared_key", "web_enabled",
                 "web_clients", "web_downloads", "screen_enabled", "screen_pin",
                 "screen_hide_titles", "stop_seconds", "live_mute", "voice",
                 "card_page", "movie_dirs", "add_by_itself", "ai_silence",
                 "ai_mac")


def chat_mode(settings):
    m = str(settings.get("ai_mode") or "").strip().lower()
    return m if m in AI_MODES else DEFAULT_CONFIG["ai_mode"]


def only_mine(path, flags):
    """For open(): a new file that nobody else on this computer may read.  (On
    Windows the folder decides: see lock_others_out in first_start.py.)"""
    return os.open(path, flags, 0o600)


def own_folder(path):
    """A folder that nobody else on this computer may look into.  (On Windows
    the one around it decides, as above.)"""
    os.makedirs(path, exist_ok=True)
    try:
        os.chmod(path, 0o700)
    except OSError:
        pass


class Config:
    """config.json wrapper. Holds the secrets; nothing here is ever sent
    to the PSP or written to the log."""

    def __init__(self, path):
        self.path = path
        self.lock = threading.Lock()
        self.data = dict(DEFAULT_CONFIG)
        self.created_key = False
        self.created_pin = False
        self.seen = self._stamp()
        if os.path.exists(path):
            with open(path, "r", encoding="utf-8-sig") as f:   # any editor
                loaded = json.load(f)
            if not isinstance(loaded, dict):
                raise ValueError("config.json must contain a JSON object")
            try:                           # copied from the example perhaps
                os.chmod(path, 0o600)
            except OSError:
                pass
            self.data.update(loaded)
            self._take_doors(loaded)
        if not self.data.get("pairing_key"):
            self.data["pairing_key"] = self.new_key()
            self.created_key = True
        pin = str(self.data.get("web_pin") or "")
        if re.fullmatch(r"\d{6}", pin):
            self.data["web_pin"] = pin
        else:
            self.data["web_pin"] = self.new_pin()
            self.created_pin = True
        if self.created_key or self.created_pin or not os.path.exists(path):
            self.save()
            self.seen = self._stamp()

    @staticmethod
    def new_key():
        return "".join(secrets.choice(EASY_TO_TYPE) for _ in range(10))

    @staticmethod
    def new_pin():
        return "%06d" % secrets.randbelow(1000000)

    def get(self, key):
        with self.lock:
            return self.data.get(key, DEFAULT_CONFIG.get(key))

    def set(self, key, value):
        self.change({key: value})

    def _stamp(self):
        try:
            st = os.stat(self.path)
            return st.st_mtime_ns, st.st_size
        except OSError:
            return None

    def fresh(self):
        """What the file says now about the chat and about who may come in.
        A file that is gone or cannot be read never means Claude."""
        with self.lock:
            now = self._stamp()
            if now and now == self.seen:
                return
            try:
                with open(self.path, "r", encoding="utf-8-sig") as f:
                    said = json.load(f)
                if not isinstance(said, dict):
                    raise ValueError
            except (OSError, ValueError):
                self.seen = None
                if chat_mode(self.data) == "claude":
                    self.data["ai_mode"] = "local"
                self.data["claude_extra"] = False
                return
            self.seen = now
            self._take_chat(said)

    def _take_chat(self, said):
        for k in CHAT_SETTINGS:
            self.data[k] = said.get(k, DEFAULT_CONFIG.get(k))
        self._take_doors(said)
        key, pin = said.get("pairing_key"), str(said.get("web_pin") or "")
        if isinstance(key, str) and key:
            self.data["pairing_key"] = key
        if re.fullmatch(r"\d{6}", pin):
            self.data["web_pin"] = pin

    def _take_doors(self, said):
        """A value of the wrong kind opens nothing: then the default counts."""
        for k in DOOR_SETTINGS:
            new, usual = said.get(k), DEFAULT_CONFIG[k]
            if isinstance(usual, list) and isinstance(new, (str, list)):
                new = [str(v) for v in ([new] if isinstance(new, str)
                                        else new)]
            elif type(new) is not type(usual) and not (
                    type(usual) is int and type(new) is float):
                new = usual
            self.data[k] = new

    def save(self):
        with self.lock:
            self._write(self.path, self._encode(self.data))

    def change(self, values):
        """Change a few settings while the relay runs.  Only these change in
        the file (it is read again first), the file as it was is kept as
        config.json.bak, and a failure leaves everything as it was.
        `values` may be a function that gets the settings in the file."""
        with self.lock:
            data = dict(self.data)
            try:
                with open(self.path, "rb") as f:
                    raw = f.read()
                on_disk = json.loads(raw.decode("utf-8-sig"))
                if isinstance(on_disk, dict):
                    self._write(self.path + ".bak", raw)
                    data = on_disk
            except FileNotFoundError:
                pass
            except ValueError:             # damaged: never becomes the backup
                pass
            if callable(values):
                values = values(data)
            data.update(values)
            self._write(self.path, self._encode(data))
            self.data.update(values)
            self.seen = None               # the chat settings are read again

    @staticmethod
    def _encode(data):
        return (json.dumps(data, indent=2) + "\n").encode("utf-8")

    @staticmethod
    def _write(path, raw):
        """All or nothing: write beside the file, then swap."""
        tmp = path + ".tmp"
        try:
            with open(tmp, "wb", opener=only_mine) as f:
                f.write(raw)
                f.flush()
                os.fsync(f.fileno())
            swap(tmp, path)
        except OSError:
            try:
                os.remove(tmp)             # it holds the keys: never left
            except OSError:
                pass
            raise


# --------------------------------------------------------------------------
# Catalog
# --------------------------------------------------------------------------

def load_catalog(path):
    """Read catalog.csv -> list of dicts. Bad rows are skipped."""
    rows = []
    seen = set()
    if not os.path.exists(path):
        return rows
    with open(path, "r", encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f):
            cid = (row.get("id") or "").strip()
            url = (row.get("url") or "").strip()
            if not re.fullmatch(r"[A-Za-z0-9_.-]{1,32}", cid) or cid in seen:
                continue
            if urllib.parse.urlsplit(url).scheme not in ("http", "https") \
                    and not KEPT_GAME.fullmatch(url):
                continue
            seen.add(cid)
            try:
                size = max(0, int((row.get("size_kb") or "0").strip()))
            except ValueError:
                size = 0
            icon = (row.get("icon_url") or "").strip()
            if urllib.parse.urlsplit(icon).scheme not in ("http", "https"):
                icon = ""
            rows.append({
                "icon_url": icon,
                "id": cid,
                "title": one_line(row.get("title") or "", 60),
                "author": one_line(row.get("author") or "", 40),
                "category": one_line(row.get("category") or "", 20),
                "size_kb": size,
                "url": url,
                "license_note": one_line(row.get("license_note") or "", 80),
            })
    return rows


# --------------------------------------------------------------------------
# Game installs: catalog download -> files for PSP/GAME/<FOLDER>/
# --------------------------------------------------------------------------

_ZIP_JUNK = (".ds_store", "thumbs.db", "desktop.ini")
_FAT_BAD = re.compile(r'[^ -~]|["*/:<>?\\|]')   # not allowed in a FAT name


KEPT_GAME = re.compile(r"kept:[a-z0-9-]{1,40}\.(zip|pbp)")
NEW_APP = "new-version"          # a line in GAMES that says how to get it
# The PSP app's own versions come from the folder "app-update" beside this file
# and from nowhere else (Relay.versions); nothing here ever writes into it.  And nothing from a website or from the
# Downloads folder may be a version of the app, whose place it would take on the
# PSP together with its key, or a program that changes the PSP's own software.
APP_FILE = re.compile(r"app:[0-9a-f]{12}:([\w .()+-]{1,80}\.(?:zip|pbp))", re.I)
NOT_GAMES = re.compile(r"psp.{0,4}update|\bupdate ver|\blme\b|\bcfw\b|"
                       r"custom firmware|recovery|pro.?update|infinity|"
                       r"\bark.?4|\bcipl\b|chronoswitch|downgrad|"
                       r"permanent patch|despertar|idstorage", re.I)
NOT_FOLDERS = ("LAUNCHER", "UPDATE", "RECOVERY")


def like_the_app(text):
    return "anyengine" in re.sub(r"[^a-z0-9]", "", to_ascii(text).lower())


def not_a_game(title, name="", folder=""):
    """Why this must not come from outside, "" when it may."""
    if like_the_app(title) or like_the_app(name) or like_the_app(folder):
        return "new versions of this app come only from the Toughbook"
    if folder.upper() in NOT_FOLDERS or any(
            NOT_GAMES.search(one_line(t, 200).replace("_", " "))
            for t in (title, name)):
        return "it would change the PSP's own software"
    return ""


def tar_to_zip(path, out):
    """A 7z or rar file as a zip, unpacked by Windows' own tar (it refuses
    names that lead out of the folder).  A small archive can hold a huge one:
    while it unpacks, what is there already is counted."""
    tool = os.path.join(os.environ.get("SystemRoot") or r"C:\Windows",
                        "System32", "tar.exe") if os.name == "nt" else \
        shutil.which("bsdtar")
    if not tool:
        raise RelayError("cannot open this kind of archive", 415)
    tmp = tempfile.mkdtemp(prefix=".tmp-", dir=os.path.dirname(out))
    try:
        try:
            tar = subprocess.Popen(
                [tool, "-xf", path, "-C", tmp], stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except OSError:
            raise RelayError("cannot open this archive", 415) from None
        try:
            end = time.monotonic() + 180
            while tar.poll() is None:
                _unpacked(tmp)
                if time.monotonic() > end:
                    raise RelayError("cannot open this archive", 415)
                time.sleep(0.05)
        finally:
            if tar.poll() is None:
                tar.kill()
            tar.wait()
        if tar.returncode != 0:
            raise RelayError("cannot open this archive", 415)
        rows = _unpacked(tmp)
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
            for full in rows:
                z.write(full, os.path.relpath(full, tmp))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _unpacked(top):
    """The files in this folder; RelayError when they are too many or too
    large, or when one is a link: its other end may be anywhere."""
    rows, total, count = [], 0, 0
    for at, dirs, names in os.walk(top):
        for n in dirs + names:
            full, count = os.path.join(at, n), count + 1
            if count > MAX_INSTALL_ENTRIES:
                raise RelayError("too many files in the archive (max %d)"
                                 % MAX_INSTALL_ENTRIES, 413)
            try:
                s = os.lstat(full)
            except OSError:                # written or renamed right now
                continue
            if stat.S_ISDIR(s.st_mode) and not getattr(
                    os.path, "isjunction", os.path.islink)(full):
                continue
            if not stat.S_ISREG(s.st_mode) or s.st_nlink > 1:
                raise RelayError("archive contains a link", 415)
            rows.append(full)
            total += s.st_size
            if total > MAX_INSTALL_BYTES:
                raise RelayError("game too large when unpacked (cap 300 MB)",
                                 413)
    return rows


def sanitize_folder(name):
    """PSP/GAME folder name: [A-Z0-9_-]{1,32}, or "" if nothing is left."""
    s = re.sub(r"[^A-Z0-9_-]", "_", to_ascii(name).upper())[:32]
    return s if s.strip("_") else ""


def pbp_sections(f, size):
    """{section name: (offset, length)} for an open EBOOT.PBP.

    Header: "\\0PBP", u32 version, then 8 little-endian u32 offsets in the
    order of PBP_SECTIONS; a section ends where the next one starts.
    """
    f.seek(0)
    head = f.read(40)
    if len(head) < 40 or head[:4] != b"\x00PBP":
        raise ValueError("not a PBP file")
    bounds = list(struct.unpack("<8I", head[8:40])) + [size]
    out = {}
    for i, name in enumerate(PBP_SECTIONS):
        start, end = bounds[i], bounds[i + 1]
        if start < 40 or end < start or end > size:
            raise ValueError("bad PBP header")
        out[name] = (start, end - start)
    return out


def pbp_read(path, name, cap):
    """Bytes of one PBP section (b"" when empty). ValueError if damaged."""
    size = os.path.getsize(path)
    with open(path, "rb") as f:
        start, length = pbp_sections(f, size)[name]
        if length > cap:
            raise ValueError("%s too large" % name)
        f.seek(start)
        return f.read(length)


def parse_sfo(data):
    """PARAM.SFO -> {key: str or int}.

    Header: "\\0PSF", u32 version, u32 key table offset, u32 data table
    offset, u32 entry count; then 16-byte index entries (u16 key offset,
    u16 format, u32 used length, u32 max length, u32 data offset).
    Formats: 0x0004 utf-8 (no NUL), 0x0204 utf-8 (NUL-terminated),
    0x0404 int32.
    """
    if len(data) < 20 or data[:4] != b"\x00PSF":
        raise ValueError("not a PARAM.SFO")
    key_start, data_start, count = struct.unpack_from("<III", data, 8)
    if count > 512 or 20 + 16 * count > len(data):
        raise ValueError("bad PARAM.SFO header")
    out = {}
    for n in range(count):
        koff, fmt, dlen, _dmax, doff = struct.unpack_from(
            "<HHIII", data, 20 + 16 * n)
        kpos = key_start + koff
        kend = data.find(b"\x00", kpos)
        if kpos >= len(data) or kend < 0:
            continue
        key = data[kpos:kend].decode("ascii", "replace")
        dpos = data_start + doff
        raw = data[dpos:dpos + dlen]
        if fmt == 0x0404:
            if len(raw) >= 4:
                out[key] = struct.unpack("<i", raw[:4])[0]
        elif fmt in (0x0004, 0x0204):
            out[key] = raw.split(b"\x00", 1)[0].decode("utf-8", "replace")
    return out


def download_to_file(url, dest, cap=None):
    """Fetch a catalog URL into dest, up to a size."""
    cap = MAX_GET_BYTES if cap is None else cap
    resp = open_download(url)
    try:
        length = None
        try:
            raw_len = resp.headers.get("Content-Length")
            if raw_len is not None and \
                    not resp.headers.get("Content-Encoding"):
                length = int(raw_len)
        except (ValueError, AttributeError):
            length = None
        if length is not None and length > cap:
            raise RelayError("file too large (cap 200 MB)", 413)
        total = 0
        with open(dest, "wb") as out:
            while True:
                chunk = resp.read(65536)
                if not chunk:
                    break
                total += len(chunk)
                if total > cap:
                    raise RelayError("file too large (cap 200 MB)", 413)
                out.write(chunk)
        if length is not None and total < length:
            raise RelayError("download incomplete", 502)
    except (http.client.HTTPException, urllib.error.URLError, OSError):
        raise RelayError("download failed", 502)
    finally:
        try:
            resp.close()
        except Exception:
            pass


def _zip_directory_info(path):
    """(entry count, central directory size) from a zip's end record, or
    None if the file is not a zip.  Read before zipfile parses anything,
    so a hostile central directory is refused cheaply.  Of two records that
    say different things the larger numbers count: zipfile takes the zip64 one
    whenever its locator is there."""
    size = os.path.getsize(path)
    if size < 22:
        return None
    with open(path, "rb") as f:
        n = min(size, 65536 + 22)
        f.seek(size - n)
        tail = f.read(n)
        i = tail.rfind(b"PK\x05\x06")
        if i < 0 or i + 22 > len(tail):
            return None
        count, cd_size = struct.unpack_from("<HI", tail, i + 10)
        end = size - n + i
        f.seek(max(0, end - 20))
        locator = f.read(20)
        if locator[:4] == b"PK\x06\x07" and end >= 76:    # zip64
            there, found = struct.unpack_from("<Q", locator, 8)[0], []
            for at in (there, end - 76):
                if at <= size - 56:
                    f.seek(at)
                    rec = f.read(56)
                    if rec[:4] == b"PK\x06\x06":
                        found.append(struct.unpack_from("<QQ", rec, 32))
            if not found:
                return None
            if count == 0xFFFF or cd_size == 0xFFFFFFFF:
                count = cd_size = 0        # "look there"
            count = max([count] + [a for a, _ in found])
            cd_size = max([cd_size] + [b for _, b in found])
        elif count == 0xFFFF or cd_size == 0xFFFFFFFF:
            return None
        return count, cd_size


def _zip_parts(name):
    """Split a zip member name into path parts; refuse zip-slip names."""
    n = name.replace("\\", "/")
    if n.startswith("/") or re.match(r"[A-Za-z]:", n) or "\x00" in n:
        raise RelayError("unsafe path in zip", 415)
    parts = [p for p in n.split("/") if p not in ("", ".")]
    if ".." in parts:
        raise RelayError("unsafe path in zip", 415)
    return parts


def _zip_junk(rel):
    name = rel[-1].lower()
    return name in _ZIP_JUNK or name.startswith("._") or \
        any(p.lower() == "__macosx" for p in rel)


def _game_in(zf, entries):
    """Which EBOOT.PBP of a zip is the game: PSP/GAME/<X>/EBOOT.PBP, then
    <X>/EBOOT.PBP, then one at the root (folder named after the catalog id)."""
    cands, named = [], False
    for parts, m in entries:
        if parts[-1].upper() != "EBOOT.PBP":
            continue
        named = True
        if len(parts) >= 4 and parts[-4].upper() == "PSP" and \
                parts[-3].upper() == "GAME":
            tier = 0
        else:
            tier = 1 if len(parts) >= 2 else 2
        try:
            with zf.open(m) as fh:
                magic = fh.read(4)
        except (zipfile.BadZipFile, zlib.error, EOFError, OSError,
                NotImplementedError, RuntimeError, ValueError):
            magic = b""
        if magic == b"\x00PBP":
            cands.append((tier, parts, m))
    if not cands:
        raise RelayError("EBOOT.PBP in the zip is not a PBP file" if named
                         else "no EBOOT.PBP in the download", 415)
    best = min(c[0] for c in cands)
    cands = [c for c in cands if c[0] == best]
    # prefer folders without '%' (old 1.50 kxploit halves), then the
    # largest EBOOT.PBP
    cands.sort(key=lambda c: (len(c[1]) >= 2 and "%" in c[1][-2],
                              -c[2].file_size, len(c[1]),
                              "/".join(c[1]).lower()))
    return cands[0][1:]


def pbp_title(head):
    """The name in the first part of an EBOOT.PBP."""
    try:
        if head[:4] != b"\x00PBP":
            return ""
        at, end = struct.unpack_from("<II", head, 8)
        return one_line(str(parse_sfo(head[at:end]).get("TITLE") or ""), 60)
    except (ValueError, struct.error, TypeError):
        return ""


def title_inside(path):
    """The name of the PSP program in a zip or PBP file, read from the very
    file that would be installed; None when there is none.  Only the list of
    names and the start of that program are read."""
    try:
        with open(path, "rb") as f:
            head = f.read(65536)
        if head[:4] != b"\x00PBP":
            info = _zip_directory_info(path)
            if info is None or info[0] > MAX_INSTALL_ENTRIES or \
                    info[1] > MAX_INSTALL_NAMES:
                return None
            with zipfile.ZipFile(path) as z:
                rows = [(_zip_parts(m.filename), m) for m in z.infolist()
                        if not m.is_dir()]
                if any(m.compress_type not in (
                        zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED)
                        for _, m in rows):
                    return None
                with z.open(_game_in(z, [r for r in rows if r[0]])[1]) as f:
                    head = f.read(65536)
    except (RelayError, OSError, ValueError, RuntimeError, EOFError,
            NotImplementedError, zipfile.BadZipFile, zlib.error):
        return None
    return pbp_title(head)


def game_inside(path):
    """The name of the PSP game in a download; None when there is no game or
    when it is nothing that may come from outside."""
    title = title_inside(path)
    if title is None or not_a_game(title, os.path.basename(path)):
        return None
    return title or os.path.splitext(os.path.basename(path))[0]


def extract_game_zip(path, dest, cid):
    """Unpack the game folder of a zip into dest as numbered files.

    Returns (folder, files), files = [{"path", "size", "store"}] with
    EBOOT.PBP last.  Member names are only ever used for the manifest;
    nothing is written under a name taken from the zip.
    """
    info = _zip_directory_info(path)
    if info is None:
        raise RelayError("damaged zip file", 415)
    too_many = RelayError("zip has too many entries (max %d)"
                          % MAX_INSTALL_ENTRIES, 413)
    if info[0] > MAX_INSTALL_ENTRIES or info[1] > MAX_INSTALL_NAMES:
        raise too_many
    try:
        zf = zipfile.ZipFile(path)
    except (zipfile.BadZipFile, zipfile.LargeZipFile, OSError, ValueError,
            EOFError, NotImplementedError):
        raise RelayError("damaged zip file", 415)
    too_big = RelayError("game too large when unpacked (cap 300 MB)", 413)
    with zf:
        members = zf.infolist()
        if len(members) > MAX_INSTALL_ENTRIES:
            raise too_many
        if sum(m.file_size for m in members) > MAX_INSTALL_BYTES:
            raise too_big
        entries = []
        for m in members:
            parts = _zip_parts(m.filename)
            if (m.external_attr >> 16) & 0o170000 == 0o120000:
                raise RelayError("zip contains a symlink", 415)
            if m.flag_bits & 0x1:
                raise RelayError("encrypted zip files are not supported", 415)
            if m.compress_type not in (zipfile.ZIP_STORED,
                                       zipfile.ZIP_DEFLATED):
                raise RelayError("unusual compression in zip", 415)
            if m.is_dir() or m.filename.endswith(("/", "\\")) or not parts:
                continue
            entries.append((parts, m))

        eparts, eboot = _game_in(zf, entries)
        base = [p.lower() for p in eparts[:-1]]
        folder = (sanitize_folder(eparts[-2]) if len(eparts) >= 2 else "") \
            or sanitize_folder(cid) or "GAME"

        chosen = []
        for parts, m in entries:
            if len(parts) <= len(base) or \
                    [p.lower() for p in parts[:len(base)]] != base:
                continue
            rel = parts[len(base):]
            if m is eboot:
                rel = ["EBOOT.PBP"]
            elif _zip_junk(rel):
                continue
            chosen.append((rel, m))
        seen, dirs = set(), set()
        for rel, m in chosen:
            for p in rel:
                if _FAT_BAD.search(p) or p != p.strip() or \
                        p.endswith(".") or len(p) > 255:
                    raise RelayError("unsupported file name in game", 415)
            relpath = "/".join(rel)
            if len(relpath) > MAX_INSTALL_PATH:
                raise RelayError("file path too long in game", 415)
            if relpath.lower() in seen:
                raise RelayError("duplicate file names in zip", 415)
            seen.add(relpath.lower())
            for k in range(1, len(rel)):
                dirs.add("/".join(rel[:k]).lower())
        if seen & dirs:
            raise RelayError("zip has a file and a folder with one name", 415)

        chosen.sort(key=lambda c: (c[1] is eboot, "/".join(c[0]).lower()))
        files, written = [], 0
        for n, (rel, m) in enumerate(chosen):
            store = "%06d" % n
            got = 0
            try:
                with zf.open(m) as src, \
                        open(os.path.join(dest, store), "wb") as dst:
                    while True:
                        chunk = src.read(65536)
                        if not chunk:
                            break
                        got += len(chunk)
                        written += len(chunk)
                        if got > m.file_size or written > MAX_INSTALL_BYTES:
                            raise too_big
                        dst.write(chunk)
            except (zipfile.BadZipFile, zlib.error, EOFError,
                    NotImplementedError, RuntimeError, ValueError):
                raise RelayError("damaged zip file", 415)
            files.append({"path": "/".join(rel), "size": got,
                          "store": store})
    return folder, files


class GameStore:
    """Downloads a catalog entry once and keeps its unpacked game folder in
    cache/games/<id hash>-<url hash>/ (manifest.json + f/000000 ...)."""

    def __init__(self, cache_dir, kept=None, own=""):
        self.root = os.path.join(cache_dir, "games")
        self.kept = kept or os.path.join(cache_dir, "kept")
        self.own = own       # the PSP app's versions
        self.lock = threading.Lock()
        self.id_locks = {}
        self.failed = {}     # (id, url) -> (time, status, message)

    @staticmethod
    def _prefix(entry):
        return hashlib.sha1(entry["id"].encode("utf-8")).hexdigest()[:10]

    def _dir(self, entry):
        return os.path.join(self.root, "%s-%s" % (
            self._prefix(entry),
            hashlib.sha1(entry["url"].encode("utf-8")).hexdigest()[:10]))

    def peek(self, entry):
        """(manifest, dir) if the entry is already unpacked, else None.
        Never downloads."""
        d = self._dir(entry)
        try:
            with open(os.path.join(d, "manifest.json"), "r",
                      encoding="utf-8") as f:
                man = json.load(f)
        except (OSError, ValueError):
            return None
        if not isinstance(man, dict) or man.get("id") != entry["id"] or \
                man.get("may_come") is not True or \
                not isinstance(man.get("files"), list) or \
                not isinstance(man.get("folder"), str):
            return None
        for f in man["files"]:
            if not isinstance(f, dict) or not isinstance(f.get("path"), str) \
                    or not re.fullmatch(r"\d{6}", str(f.get("store"))):
                return None
        return man, d

    def prepare(self, entry):
        """(manifest, dir), downloading and unpacking on first use."""
        with self.lock:
            lk = self.id_locks.setdefault(entry["id"], threading.Lock())
        with lk:
            got = self.peek(entry)
            if got:
                return got
            key = (entry["id"], entry["url"])
            fail = self.failed.get(key)
            if fail and time.time() - fail[0] < 600:
                raise RelayError(fail[2], fail[1])
            try:
                self._build(entry)
            except RelayError as e:
                if e.status in (409, 413, 415):   # content problem: remember
                    self.failed[key] = (time.time(), e.status, str(e))
                raise
            self.failed.pop(key, None)
            got = self.peek(entry)
            if not got:
                raise RelayError("could not store the game on the laptop",
                                 500)
            return got

    def _sweep(self):
        for name in os.listdir(self.root):
            p = os.path.join(self.root, name)
            try:
                if name.startswith(".tmp-") and \
                        time.time() - os.path.getmtime(p) > 6 * 3600:
                    shutil.rmtree(p, ignore_errors=True)
            except OSError:
                pass

    def _build(self, entry):
        try:
            os.makedirs(self.root, exist_ok=True)
            self._sweep()
            tmp = tempfile.mkdtemp(prefix=".tmp-", dir=self.root)
        except OSError:
            raise RelayError("cannot write the cache folder", 500)
        final = self._dir(entry)
        try:
            dl = os.path.join(tmp, "download")
            own = APP_FILE.fullmatch(entry["url"])
            if own or KEPT_GAME.fullmatch(entry["url"]):
                try:
                    shutil.copyfile(
                        os.path.join(self.own, own.group(1)) if own else
                        os.path.join(self.kept, entry["url"][5:]), dl)
                except OSError:
                    raise RelayError("this game is no longer on the laptop",
                                     404)
            else:
                download_to_file(entry["url"], dl)
            fdir = os.path.join(tmp, "f")
            os.makedirs(fdir)
            with open(dl, "rb") as f:
                head = f.read(4)
            if head == b"\x00PBP":
                size = os.path.getsize(dl)
                with open(dl, "rb") as f:
                    try:
                        pbp_sections(f, size)
                    except ValueError:
                        raise RelayError("EBOOT.PBP is damaged", 415)
                os.replace(dl, os.path.join(fdir, "000000"))
                # the PSP replaces itself only in the folder it runs from
                folder = "ANY_ENGINE" if own else \
                    sanitize_folder(entry["id"]) or "GAME"
                files = [{"path": "EBOOT.PBP", "size": size,
                          "store": "000000"}]
            elif _zip_directory_info(dl) is not None:
                folder, files = extract_game_zip(dl, fdir, entry["id"])
                os.remove(dl)
            else:
                raise RelayError("download is not a zip or a PBP file", 415)
            man = {"id": entry["id"], "folder": folder, "files": files,
                   "may_come": True}       # no manifest without this check
            why = "" if own else not_a_game(
                self.title(man, tmp), urllib.parse.unquote(os.path.basename(
                    urllib.parse.urlsplit(entry["url"]).path)), folder)
            if why:
                raise RelayError(why, 409)
            with open(os.path.join(tmp, "manifest.json"), "w",
                      encoding="utf-8") as f:
                json.dump(man, f)
            if os.path.exists(final):
                shutil.rmtree(final, ignore_errors=True)
            swap(tmp, final)
        except BaseException:
            shutil.rmtree(tmp, ignore_errors=True)
            raise
        prefix = self._prefix(entry) + "-"   # older URLs of this id
        for name in os.listdir(self.root):
            p = os.path.join(self.root, name)
            if name.startswith(prefix) and p != final:
                shutil.rmtree(p, ignore_errors=True)

    def keep(self, path, name, catalog_path, source=""):
        """A file the owner downloaded: if it is a PSP game it goes into
        the games folder and the catalog.  Returns its catalog entry; raises
        RelayError (415) when it is something else, (409) when it is nothing
        that may come from outside.  That is looked up in the unpacked files,
        so an archive cannot show one program and bring another."""
        with open(path, "rb") as f:
            head = f.read(8)
        os.makedirs(self.kept, exist_ok=True)
        work = path
        if head.startswith((b"7z\xbc\xaf\x27\x1c", b"Rar!\x1a\x07")):
            work = path + ".zip"
            tar_to_zip(path, work)
        try:
            kind = "pbp" if head[:4] == b"\x00PBP" else "zip"
            with open(work, "rb") as f:
                digest = hashlib.file_digest(f, "sha256").hexdigest()
            stem = re.sub(r"[^a-z0-9]+", "-", to_ascii(os.path.splitext(
                name)[0]).lower()).strip("-")[:20] or "game"
            for cid in ("%s-%s" % (stem, digest[:6]),
                        "%s-%s" % (stem[:10], digest[:16])):
                there = os.path.join(self.kept, cid + "." + kind)
                new = not os.path.exists(there)
                if new or self._is(there, digest):
                    break                  # else another game has this name
            else:
                raise RelayError("another game has this name", 409)
            site = one_line(site_name(source), 40)
            entry = {"id": cid, "url": "kept:%s.%s" % (cid, kind),
                     "title": "", "author": site, "category": "homebrew",
                     "size_kb": max(1, os.path.getsize(work) >> 10),
                     "license_note": "from " + site if site else "",
                     "icon_url": ""}
            if new:
                shutil.copyfile(work, there)
            known = self.peek(entry)
            try:
                man, d = self.prepare(entry)
                title = self.title(man, d)
                why = not_a_game(title, name, man["folder"])
                if why:
                    if not known:
                        shutil.rmtree(d, ignore_errors=True)
                    raise RelayError(why, 409)
            except RelayError:
                if new:                    # what was here before stays
                    os.remove(there)
                raise
        finally:
            if work != path:
                try:
                    os.remove(work)
                except OSError:
                    pass
        entry["title"] = title or one_line(
            os.path.splitext(name)[0].replace("_", " "), 60)
        with self.lock:
            rows = [r for r in load_catalog(catalog_path)
                    if r["id"] != entry["id"]] + [entry]
            names = ("id", "title", "author", "category", "size_kb", "url",
                     "license_note", "icon_url")
            tmp = catalog_path + ".tmp"
            with open(tmp, "w", encoding="utf-8", newline="") as f:
                w = csv.DictWriter(f, names, extrasaction="ignore")
                w.writeheader()
                w.writerows(rows)
            swap(tmp, catalog_path)
        return entry

    @staticmethod
    def _is(path, digest):
        with open(path, "rb") as f:
            return hashlib.file_digest(f, "sha256").hexdigest() == digest

    @staticmethod
    def find(man, candidates):
        """Manifest file entry for one of the candidate relpaths (exact
        match first, then case-insensitive), or None."""
        for rel in candidates:
            for f in man["files"]:
                if f["path"] == rel:
                    return f
        for rel in candidates:
            for f in man["files"]:
                if f["path"].lower() == rel.lower():
                    return f
        return None

    @staticmethod
    def stored(d, f):
        return os.path.join(d, "f", f["store"])

    def eboot(self, man, d):
        f = self.find(man, ["EBOOT.PBP"])
        return self.stored(d, f) if f else None

    def title(self, man, d):
        """What the game calls itself, "" when it does not say."""
        try:
            sfo = parse_sfo(pbp_read(self.eboot(man, d), "PARAM.SFO",
                                     MAX_SFO_BYTES))
        except (OSError, ValueError, struct.error, TypeError):
            return ""
        return one_line(str(sfo.get("TITLE") or ""), 60)

    def icon0(self, entry):
        """ICON0.PNG of an already-downloaded game, else None."""
        got = self.peek(entry)
        path = got and self.eboot(*got)
        if not path:
            return None
        try:
            return pbp_read(path, "ICON0.PNG", MAX_ART_BYTES) or None
        except (OSError, ValueError, struct.error):
            return None


# --------------------------------------------------------------------------
# Silence (the full one, on this laptop only)
# --------------------------------------------------------------------------

def dpapi_unprotect(blob):
    """Decrypt what the same Windows user encrypted with CryptProtectData.
    Raises OSError when that is not possible.  Tests replace this function."""
    if os.name != "nt":
        raise OSError("Windows only")
    import ctypes
    from ctypes import wintypes as wt

    class Blob(ctypes.Structure):
        _fields_ = [("size", wt.DWORD), ("data", ctypes.c_void_p)]

    crypt = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel = ctypes.WinDLL("kernel32")
    fn, ptr = crypt.CryptUnprotectData, ctypes.c_void_p
    fn.restype = wt.BOOL
    fn.argtypes = (ctypes.POINTER(Blob), ptr, ptr, ptr, ptr, wt.DWORD,
                   ctypes.POINTER(Blob))
    kernel.LocalFree.restype, kernel.LocalFree.argtypes = ptr, (ptr,)
    buf = ctypes.create_string_buffer(blob, len(blob))
    given, out = Blob(len(blob), ctypes.addressof(buf)), Blob()
    if not fn(ctypes.byref(given), None, None, None, None, 1,   # 1 = no UI
              ctypes.byref(out)):
        raise OSError("CryptUnprotectData error %d" % ctypes.get_last_error())
    try:
        return ctypes.string_at(out.data, out.size)
    finally:
        ctypes.memset(out.data, 0, out.size)
        kernel.LocalFree(out.data)


def plain_text(text):
    """Take the Markdown out of an answer: the PSP shows plain text."""
    text = re.sub(r"<think>.*?(</think>|$)", "", text, flags=re.S)
    text = re.sub(r"^[ \t]*(```|~~~).*$\n?", "", text, flags=re.M)
    text = re.sub(r"^ {0,3}#{1,6}[ \t]+", "", text, flags=re.M)
    text = re.sub(r"!?\[([^\]\n]*)\]\((https?://[^)\s]+)\)", r"\1 (\2)", text)
    text = re.sub(r"\*\*(?=\S)(.+?)(?<=\S)\*\*", r"\1", text)
    text = re.sub(r"^([ \t]*)[*+][ \t]+", r"\1- ", text, flags=re.M)
    text = re.sub(r"(?<![\w*])\*(?=\S)([^*\n]+?)(?<=\S)\*(?![\w*])",
                  r"\1", text)
    return re.sub(r"`([^`\n]+)`", r"\1", text).strip()


class SilenceUnavailable(RelayError):
    """Silence cannot answer now; the text is one short line for the PSP."""


class SilenceChat:
    """The PSP's own, non-admin account in Silence on 127.0.0.1.

    Silence writes the account into psp_link.bin (Windows DPAPI around JSON)
    when the owner allows it.  The password and the cookie stay in memory;
    neither they nor any chat text is ever logged.  Every PSP conversation
    gets its own chat in Silence."""

    REFUSED = "Silence refused the PSP's login; link it again"

    def __init__(self, cfg):
        self.cfg = cfg
        self.lock = threading.Lock()       # one question at a time
        self.digest = b""                  # of the link file in use
        self.link = None
        self._forget()

    def _forget(self):
        self.digest, self.link, self.cookie = b"", None, ""
        self.sessions = {}                 # PSP conversation -> Silence chat
        self.refused_until, self.refused = 0.0, self.REFUSED

    def link_path(self):
        return str(self.cfg.get("silence_link") or "") or SILENCE_LINK

    def reset(self, conv):
        self.sessions.pop(conv, None)

    def _load(self):
        """Read the link again if Silence changed it; no link, no access."""
        try:
            with open(self.link_path(), "rb") as f:
                blob = f.read(65536)
        except FileNotFoundError:
            self._forget()
            raise SilenceUnavailable("Silence is not linked to the PSP yet")
        except OSError:
            raise SilenceUnavailable("the link to Silence cannot be read")
        digest = hashlib.sha256(blob).digest()
        if digest == self.digest:
            return
        self._forget()
        try:
            link = json.loads(dpapi_unprotect(blob).decode("utf-8"))
            link = {k: link.get(k) or "" for k in
                    ("username", "password", "endpoint_id", "model")}
            good = link["username"] and link["password"] and \
                all(isinstance(v, str) for v in link.values())
        except (OSError, ValueError, AttributeError):
            good = False
        if not good:                       # damaged, or another Windows user
            raise SilenceUnavailable("the PSP's link cannot be opened; link "
                                     "it again") from None
        self.link, self.digest = link, digest

    def _call(self, path, body, until, form=False):
        """POST to Silence -> (status, JSON object, cookies it set).  The
        whole call ends at `until`, however slowly the answer comes in."""
        try:
            port = int(self.cfg.get("silence_port") or SILENCE_PORT)
        except (TypeError, ValueError):
            port = SILENCE_PORT
        headers = {"Accept": "application/json", "User-Agent": USER_AGENT,
                   "Content-Type": "application/x-www-form-urlencoded"
                   if form else "application/json"}
        if self.cookie:
            headers["Cookie"] = self.cookie
        data = urllib.parse.urlencode(body) if form else json.dumps(body)
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        try:
            try:
                conn.connect()
            except OSError:
                raise SilenceUnavailable("Silence is not running") from None
            sock = conn.sock               # the answer keeps it open
            sock.settimeout(max(1.0, until - time.monotonic()))
            conn.request("POST", path, data.encode("utf-8"), headers)
            r = conn.getresponse()
            raw = b""
            while len(raw) < SILENCE_MAX_BYTES and not r.isclosed():
                left = until - time.monotonic()
                if left <= 0:
                    raise socket.timeout()
                sock.settimeout(left)
                piece = r.read1(65536)
                if not piece:
                    break
                raw += piece
        except socket.timeout:
            raise SilenceUnavailable("Silence took too long") from None
        except (OSError, http.client.HTTPException):
            raise SilenceUnavailable("Silence stopped answering") from None
        finally:
            conn.close()
        try:
            out = json.loads(raw.decode("utf-8"))
        except ValueError:
            out = None
        pairs = (c.split(";", 1)[0].strip()
                 for c in r.headers.get_all("Set-Cookie") or [])
        return r.status, out if isinstance(out, dict) else {}, \
            "; ".join(p for p in pairs if p.partition("=")[2].strip('"'))

    def _sign_in(self, until):
        if time.monotonic() < self.refused_until:
            raise SilenceUnavailable(self.refused)
        status, _, cookie = self._call("/api/auth/login", {
            "username": self.link["username"],
            "password": self.link["password"]}, until)
        if status >= 500:
            raise SilenceUnavailable("Silence has a problem (HTTP %d)"
                                     % status)
        if status != 200 or not cookie:
            self._refused(self.REFUSED if status != 429 else "Silence asks "
                          "the PSP to wait before it signs in again")
        self.cookie = cookie

    def _refused(self, why):
        """No more sign-ins for a while, so the account is never locked."""
        self.cookie = ""
        self.refused_until = time.monotonic() + SILENCE_LOGIN_PAUSE
        self.refused = why
        raise SilenceUnavailable(why)

    def _new_chat(self, until):
        form = {"name": time.strftime("PSP %Y-%m-%d %H:%M"),
                "endpoint_id": self.link["endpoint_id"],
                "model": self.link["model"]}
        for path in ("/session", "/api/session"):   # the second is its twin
            status, out, _ = self._call(path, form, until, form=True)
            if status != 404:
                break
        return status, out

    def ask(self, conv, text):
        until = time.monotonic() + SILENCE_WAIT
        if not self.lock.acquire(timeout=SILENCE_WAIT):
            raise SilenceUnavailable("Silence is still busy with the last "
                                     "question")
        try:
            return self._ask(conv, text, until)
        finally:
            self.lock.release()

    def _ask(self, conv, text, until):
        self._load()
        signed_out = (301, 302, 303, 307, 401)
        new_login = False
        for _ in range(3):         # cookie too old, then chat gone, then go
            if not self.cookie:
                self._sign_in(until)
                new_login = True
            sid = self.sessions.get(conv)
            fresh, status = not sid, 0
            if fresh:
                status, out = self._new_chat(until)
                if status not in signed_out:
                    sid = out.get("id")    # sent back just as it came
                    if status not in (200, 201) or not sid:
                        raise SilenceUnavailable("Silence could not start a "
                                                 "chat (HTTP %d)" % status)
                    self.sessions[conv] = sid
                    while len(self.sessions) > MAX_CONVERSATIONS:
                        self.sessions.pop(next(iter(self.sessions)))
            if status not in signed_out:
                status, out, _ = self._call("/api/chat", {
                    "session": sid, "message": text,
                    "selected_endpoint_id": self.link["endpoint_id"]}, until)
            if status in signed_out:
                if new_login:      # the cookie it gave a moment ago
                    self._refused(self.REFUSED)
                self.cookie = ""
            elif status in (403, 404) and not fresh:
                self.sessions.pop(conv, None)       # deleted in Silence
            elif status != 200:
                raise SilenceUnavailable("Silence has a problem (HTTP %d)"
                                         % status)
            else:
                reply = plain_text(str(out.get("response") or ""))
                if not reply:
                    raise SilenceUnavailable("Silence gave an empty answer")
                if len(reply) > SILENCE_MAX_REPLY:  # what the PSP can hold
                    reply = reply[:SILENCE_MAX_REPLY].rstrip() + \
                        "\n[cut here: the whole answer is in Silence]"
                return reply
        raise SilenceUnavailable("Silence did not answer")


# --------------------------------------------------------------------------
# Claude
# --------------------------------------------------------------------------

class Unmarked:
    """Silence's words without its marks, piece by piece: the numbers of its
    sources [1], *emphasis* and the > of a note.  A mark may be cut in two."""

    def __init__(self):
        self.held, self.before = "", ""

    def __call__(self, piece, last=False):
        text = self.held + piece
        cut = len(text) if last else re.search(
            r"(\s*(\[\d{0,2})?|\s*\*+|\n>?[ ]?)$", text).start()
        text, self.held = text[:cut], text[cut:]
        if not text:
            return ""
        # What went out never ends in a space: a letter stands for it, so
        # that a mark at the start of this piece is judged rightly.
        before, self.before = self.before, "x"
        text = re.sub(r"\s*\[\d{1,2}\]", "", before + text)
        text = re.sub(r"(?m)^> ?", "", text)
        return re.sub(r"(?<!\S)\*{1,3}(?=\S)|(?<=\S)\*{1,3}(?!\S)", "",
                      text)[len(before):]


class SilenceDoor:
    """Silence itself, on this computer: the same rules, web search and AI
    models as when the owner types there.  No login is needed for it, because
    nothing personal comes out of this door and nothing can be changed
    through it (silence-full\\layer\\silence_door.py).  Its key is a file that
    only this Windows user can open."""

    def __init__(self, cfg):
        self.cfg = cfg
        self.digest, self.key, self.not_before = b"", "", 0.0
        self.opened = {}                   # conversation: when it was opened

    def port(self):
        try:
            return int(self.cfg.get("silence_door") or SILENCE_DOOR)
        except (TypeError, ValueError):
            return SILENCE_DOOR

    def ready(self):
        """Is it there?  Costs next to nothing when it is not."""
        if self.cfg.get("ai_silence") is False or \
                time.monotonic() < self.not_before:
            return False
        try:
            with open(str(self.cfg.get("silence_key") or SILENCE_KEY),
                      "rb") as f:
                blob = f.read(4096)
            digest = hashlib.sha256(blob).digest()
            if digest != self.digest:
                self.key = dpapi_unprotect(blob).decode("ascii")
                self.digest = digest
            socket.create_connection(("127.0.0.1", self.port()), 0.4).close()
        except (OSError, ValueError):
            return False
        return True

    def rest(self):
        self.not_before = time.monotonic() + 60

    def _stream(self, data, first):
        s = AiStream("http://127.0.0.1:%d/ask" % self.port(), data, first, 90,
                     {"X-Silence-Door": self.key})
        if s.status != 200:
            s.conn.close()
            raise RelayError("Silence did not take the question (%d)"
                             % s.status, 502)
        return s

    def reset(self, conv, who="psp"):
        """The next question of this conversation starts anew."""
        def run():
            try:
                for _ in self._stream({"talk": conv, "who": who,
                                       "new": True}, 5):
                    pass
            except RelayError:
                pass
        if self.key:
            threading.Thread(target=run, name="silence-new",
                             daemon=True).start()

    def hello(self, conv, who="psp"):
        """Somebody opened the chat: Silence lets its AI read what comes
        before every question now.  Once a minute is enough."""
        now = time.monotonic()
        if now - self.opened.get(conv, -1e9) < 60:
            return
        self.opened = {c: t for c, t in self.opened.items() if now - t < 60}
        self.opened[conv] = now
        try:
            for _ in self._stream({"talk": conv, "who": who,
                                   "ready": True}, 5):
                pass
        except RelayError:
            pass                           # the question itself will tell

    def ask(self, conv, text, until, talk, who="psp", first=SILENCE_FIRST):
        """-> (answer, why it ended)"""
        if until is not None:
            first = max(5, min(first, until - time.monotonic()))
        s = self._stream({"question": text, "talk": conv, "who": who}, first)
        if talk is not None:
            talk.watch(s)                  # the PSP gives up: Silence stops
        marks = getattr(talk, "marks", False)     # it can show them itself
        clean = (lambda piece, last=False: piece) if marks else Unmarked()
        words, sites, stop = [], [], ""

        def give(piece):
            if piece and (words or piece.strip()):
                words.append(piece if words else piece.lstrip())
                if talk is not None:
                    talk("Silence", words[-1])
        for e in s:
            kind = e.get("type")
            if kind == "delta":
                give(clean(str(e.get("text") or "")))
            elif kind == "step" and talk is not None:
                talk.step(str(e.get("text") or ""))
            elif kind == "sources":
                rows = [r for r in e.get("rows") or [] if isinstance(r, dict)]
                sites = [str(r.get("site") or "") for r in rows]
                if marks:
                    talk.send("from", rows=[
                        {k: str(r.get(k) or "")[:300]
                         for k in ("title", "site", "url")} for r in rows[:12]])
            elif kind == "error":
                if not words:
                    s.stop()
                    raise RelayError(one_line(str(e.get("text")), 110), 502)
                break
            elif kind == "done":
                stop = "end_turn"
                if marks:
                    talk.by = one_line(str(e.get("name") or ""), 60)
                break
            if until is not None and time.monotonic() > until:
                stop = "max_tokens"
                break
        s.stop()
        if talk is not None and talk.gone:
            raise RelayError("the PSP hung up", 499)
        give(clean("", True))
        if not "".join(words).strip() or not stop:
            raise RelayError("Silence stopped answering", 502)
        sites = list(dict.fromkeys(x for x in sites if x))
        if sites and not marks:
            give("\n\nFrom: " + ", ".join(sites[:4]))
        return "".join(words).strip(), stop


class OtherComputer:
    """Is the AI on the owner's MacBook there?  Asked in the background, so
    that nobody waits for a computer that is off."""

    def __init__(self, cfg):
        self.cfg = cfg
        self.name, self.model = "mac", ""
        self.lock = threading.Lock()
        self.seen, self.rests, self.looking = -1e9, 0.0, None

    def url(self):
        return str(self.cfg.get("ai_mac_url") or MAC_AI_URL).rstrip("/")

    def rest(self):
        """It let a question down: not asked again for a while."""
        self.rests = time.monotonic() + MAC_AI_REST

    def ready(self, wait=0.0):
        """The model to ask there, "" when it cannot be asked now."""
        now = time.monotonic()
        if self.cfg.get("ai_mac") is not True or now < self.rests:
            return ""
        with self.lock:
            look = self.looking
            if look is None and now - self.seen > MAC_AI_KEEP:
                look = self.looking = threading.Thread(
                    target=self._look, name="MacBook", daemon=True)
                look.start()
        if look is not None and wait > 0:
            look.join(wait)
        return self.model if time.monotonic() - self.seen < 4 * MAC_AI_KEEP \
            else ""

    def _look(self):
        model = ""
        try:
            status, data = local_http_json("GET", self.url() + "/status",
                                           {"user-agent": USER_AGENT},
                                           timeout=20)
            if status == 200 and isinstance(data, dict) and \
                    data.get("other_online") is True:
                there = [m for m in data.get("models_other") or []
                         if isinstance(m, str)]
                self.name = str(data.get("other") or "mac")
                own = str(self.cfg.get("ai_mac_model") or "").strip()
                model = next((m for m in ((own,) if own else MAC_AI_MODELS)
                              if m in there), "")
        except RelayError:
            pass
        with self.lock:
            self.model, self.seen, self.looking = model, time.monotonic(), None


class ClaudeUnavailable(RelayError):
    """Claude could not be reached or answered with an HTTP error (bad key,
    rate limit, outage): in ai_mode "auto" the Toughbook AI answers."""


class ClaudeChat:
    def __init__(self, cfg):
        self.cfg = cfg
        self.lock = threading.Lock()
        self.convs = {}  # id -> list of {"role","content"}; insertion = LRU
        self.model_info = {}  # (url, model) -> (time, its own system prompt)
        self.silence = SilenceChat(cfg)
        self.door = SilenceDoor(cfg)
        self.mac = OtherComputer(cfg)
        self.warmed, self.asking = {}, 0

    def api_key(self):
        return (self.cfg.get("anthropic_api_key") or
                os.environ.get("ANTHROPIC_API_KEY") or "").strip()

    def reset(self, conv):
        with self.lock:
            self.convs.pop(conv, None)
        self.silence.reset(conv)
        self.door.reset(conv)

    def mode(self):
        self.cfg.fresh()
        return chat_mode(self.cfg.data)

    def ask(self, conv, text, talk=None):
        """The Toughbook AI (ai_mode "auto" and "local").  Claude only when
        the owner chose it: ai_mode "claude", or "claude_extra" after the
        Toughbook AI could not answer in "auto".
        ai_mode "silence": Silence first; if it cannot answer, one line says
        why and "auto" answers in the time the PSP still waits.
        talk(who, words): called for every few words as they are written."""
        self.asking += 1
        try:
            return self._ask_mode(conv, text, talk)
        finally:
            self.asking -= 1

    def _ask_mode(self, conv, text, talk):
        mode = self.mode()
        until, note = None, ""
        if mode == "silence":
            until = time.monotonic() + PSP_WAIT
            try:
                reply = self.silence.ask(conv, text)
            except SilenceUnavailable as e:
                note = str(e)
                mode = ("local" if self.cfg.get("ai_mode_before") == "local"
                        else "auto")     # a "local" chosen before still holds
            else:
                self._remember(conv, text, reply, "Silence")
                return "[Silence] " + reply
        try:
            out = self._ask(conv, text, mode, until, talk)
        except RelayError as e:
            if note:
                raise RelayError(one_line("%s; %s" % (note, e)), e.status)
            raise
        return out + "\n[%s]" % note if note else out

    def _remember(self, conv, text, reply, who):
        """History is text-only (no thinking blocks, no tags): (who answered,
        question, answer).  The Toughbook AI gets all of it, Claude only its
        own: what was said on the laptop stays there."""
        with self.lock:
            turns = self.convs.pop(conv, []) + [(who, text, reply)]
            self.convs[conv] = turns[-HISTORY_TURNS:]
            while len(self.convs) > MAX_CONVERSATIONS:
                self.convs.pop(next(iter(self.convs)))

    @staticmethod
    def _time_left(most, until):
        """Seconds a call may take: `most`, or less so that the PSP is still
        there for the answer."""
        if until is None:
            return most
        return max(5, min(most, int(until - time.monotonic())))

    def _ask(self, conv, text, mode, until, talk=None):
        extra = mode == "auto" and self.cfg.get("claude_extra") is True
        key = self.api_key() if mode == "claude" or extra else ""
        if mode == "claude" and not key:
            raise RelayError("no Anthropic API key: set anthropic_api_key "
                             "in config.json on the laptop", 503)

        def messages(only=None):
            with self.lock:
                turns = list(self.convs.get(conv, []))
            return [{"role": role, "content": words}
                    for who, q, a in turns if only in (None, who)
                    for role, words in (("user", q), ("assistant", a))
                    ] + [{"role": "user", "content": text}]
        who = "Claude"
        if mode == "claude":
            reply, stop = self._claude(key, messages(who), until)
        else:
            try:
                reply, stop, who = self._silence(conv, text, until, talk) or \
                    self._nearby(messages(), until, talk)
            except RelayError as e:
                if not key:
                    raise
                try:
                    reply, stop = self._claude(key, messages(who), until)
                except RelayError as e2:
                    raise RelayError(one_line("%s; Claude: %s" % (e, e2),
                                              150), 502) from None
        shown = "[%s] %s" % (who, reply)
        self._remember(conv, text, reply, who if who == "Claude" else "here")
        out = shown
        if stop == "max_tokens":
            out += "\n[cut off - ask me to continue]"
        return out

    def _claude(self, key, messages, until=None):
        model = str(self.cfg.get("claude_model") or "")
        if not model:
            raise ClaudeUnavailable("claude_model is empty in config.json", 503)
        payload = {
            "model": model,
            "max_tokens": CLAUDE_MAX_TOKENS,
            "system": CLAUDE_SYSTEM,
            "messages": messages,
        }
        effort = self.cfg.get("claude_effort")
        if effort:
            payload["output_config"] = {"effort": effort}
        headers = {
            "x-api-key": key,
            "anthropic-version": ANTHROPIC_VERSION,
            "content-type": "application/json",
            "user-agent": USER_AGENT,
        }
        if self.cfg.get("claude_fallbacks"):
            # If a safety classifier declines, let the API re-run the request
            # on its default fallback model instead of returning nothing.
            payload["fallbacks"] = "default"
            headers["anthropic-beta"] = FALLBACK_BETA
        try:
            status, data = http_json("POST", ANTHROPIC_URL, headers,
                                     json.dumps(payload).encode("utf-8"),
                                     timeout=self._time_left(120, until))
        except RelayError as e:
            raise ClaudeUnavailable(str(e), 502)
        if status != 200 or not isinstance(data, dict):
            raise ClaudeUnavailable(self._error_text(status, data), 502)
        reply = "".join(b.get("text", "") for b in data.get("content") or []
                        if isinstance(b, dict) and b.get("type") == "text")
        reply = reply.strip()
        stop = data.get("stop_reason")
        if stop == "refusal":
            raise RelayError("Claude declined to answer this request", 502)
        if not reply:
            if stop == "max_tokens":
                raise RelayError("Claude ran out of tokens before answering;"
                                 " try a simpler question", 502)
            raise RelayError("Claude returned an empty reply", 502)
        return reply, stop

    @staticmethod
    def _who(conv):
        return conv[:13] if conv.startswith("card-") else "psp"

    def _silence(self, conv, text, until, talk):
        """Silence's own quick lane; None when it is not there or said
        nothing, then the owner's AI models are asked directly."""
        if not self.door.ready():
            return None
        try:
            return self.door.ask(conv, text, until, talk, self._who(conv)
                                 ) + ("Silence",)
        except RelayError as e:
            if talk is not None and (talk.begun or talk.gone):
                raise              # half an answer stands on the PSP already
            self.door.rest()
            self.log("Silence could not answer: %s" % e)
            return None

    def _nearby(self, messages, until, talk):
        """The owner's own computers: the MacBook while it is on, then this
        laptop.  -> (reply, why it ended, who)"""
        model = self.mac.ready(MAC_AI_WAIT)
        if model:
            try:
                return self._written(
                    self.mac.url(), model + "@" + self.mac.name, messages,
                    until, talk, MAC_AI_NAME, MAC_AI_FIRST, "15m") + (
                        MAC_AI_NAME,)
            except RelayError as e:
                self.mac.rest()
                if talk is not None and (talk.begun or talk.gone):
                    raise          # half an answer stands on the PSP already
                self.log("the MacBook could not answer: %s" % e)
        who = self.local_name()
        if talk is None:
            return self._local(messages, until) + (who,)
        base, model = self._here()
        return self._written(base, model, messages, until, talk, who,
                             self._time_left(240, until), -1) + (who,)

    def log(self, text):
        """For the relay's log: never a word of what was asked or said."""
        if self.loud:
            print("%s chat: %s" % (time.strftime("%H:%M:%S"),
                                   one_line(text, 160)), flush=True)

    loud = False

    def _here(self):
        return (str(self.cfg.get("local_ai_url") or LOCAL_AI_URL).strip()
                .rstrip("/"),
                str(self.cfg.get("local_ai_model") or LOCAL_AI_MODEL).strip())

    def _payload(self, base, model, messages, keep):
        """What Ollama gets; raises when the model may not or cannot answer.
        The instructions always come first and never change, so the model
        keeps them read and starts to write sooner."""
        own, cloud = self._model_system(base, model, {
            "content-type": "application/json", "user-agent": USER_AGENT})
        if cloud and self.cfg.get("local_ai_outside") is not True:
            raise RelayError("this AI model runs on the internet, not on the "
                             "laptop: choose another local_ai_model", 503)
        if own is None:
            raise RelayError(NOT_RUNNING, 503)
        options = {"num_predict": LOCAL_AI_MAX_TOKENS}
        try:
            ctx = int(self.cfg.get("local_ai_ctx") or 0)
        except (TypeError, ValueError):
            ctx = 0
        if ctx > 0 and base == self._here()[0]:
            options["num_ctx"] = ctx      # else the model's own setting
        system = own + "\n\n" + LOCAL_AI_SYSTEM if own else LOCAL_AI_SYSTEM
        return {"model": model, "stream": True, "think": False,
                "keep_alive": keep, "options": options,
                "messages": [{"role": "system", "content": system}] + messages}

    def _written(self, base, model, messages, until, talk, who, first, keep):
        """One answer, passed on as it is written.  -> (reply, why it ended)"""
        payload = self._payload(base, model, messages, keep)
        while True:
            s = AiStream(base + "/api/chat", payload, first, 60)
            if s.status == 200:
                break
            err = s.error()
            s.conn.close()
            if s.status == 400 and "think" in err.lower() and \
                    "think" in payload:
                payload.pop("think")       # a model without a thinking switch
                continue
            if s.status == 404 or "not found" in err.lower():
                raise RelayError(one_line("the AI model %s is not installed"
                                          % model, 150), 503)
            raise RelayError(one_line("AI HTTP %d %s" % (s.status, err), 110),
                             502)
        if talk is not None:
            talk.watch(s)              # the PSP gives up: the model stops
        words, stop, hold = [], "", ""
        for data in s:
            if data.get("error"):
                raise RelayError(one_line(str(data["error"]), 110), 502)
            msg = data.get("message")
            piece = str(msg.get("content") or "") if isinstance(msg, dict) \
                else ""
            if hold is not None:           # thoughts at the start stay here
                hold += piece
                piece = ""
                bare = hold.lstrip()
                if not "<think>".startswith(bare[:7]):
                    piece, hold = bare, None
                elif "</think>" in bare:
                    piece, hold = bare.partition("</think>")[2].lstrip(), None
            if piece:
                words.append(piece)
                if talk is not None:
                    talk(who, piece)
            if data.get("done"):
                stop = "max_tokens" if data.get("done_reason") == "length" \
                    else "end_turn"
                break
            if until is not None and time.monotonic() > until:
                stop = "max_tokens"
                break
        s.stop()
        if talk is not None and talk.gone:
            raise RelayError("cancelled", 499)
        if not stop:
            raise RelayError("the AI stopped answering", 502)
        reply = plain_text("".join(words))
        if not reply:
            raise RelayError("the AI returned an empty reply", 502)
        return reply, stop

    def warm(self, conv="default"):
        """Somebody opened the chat: the AI loads and reads its instructions
        now, in the background, not when the first question is there."""
        def run():
            if self.door.ready():
                self.door.hello(conv, self._who(conv))
                return
            model = self.mac.ready(12.0)
            base, name, keep = (self.mac.url(), model + "@" + self.mac.name,
                                "15m") if model else self._here() + (-1,)
            with self.lock:
                if self.asking or \
                        time.monotonic() - self.warmed.get(name, -1e9) < 240:
                    return
                self.warmed[name] = time.monotonic()
            try:
                payload = self._payload(base, name, [], keep)
                payload["options"] = dict(payload["options"], num_predict=1)
                payload["messages"].append({"role": "user", "content": "Hi"})
                s = AiStream(base + "/api/chat", payload, 120, 60)
                for _ in s:
                    if self.asking:        # a real question goes first
                        break
                s.stop()
            except RelayError:
                self.warmed.pop(name, None)
        if self.mode() in ("auto", "local"):
            threading.Thread(target=run, name="warm", daemon=True).start()

    def answering(self):
        """Who would answer right now; "" for nobody."""
        mode = self.mode()
        if mode in ("claude", "silence"):
            return mode.capitalize()
        if self.door.ready():
            return "Silence"
        if self.mac.ready():
            return MAC_AI_NAME
        return self.local_name() if self.local_there() else ""

    def local_there(self):
        """Is there a program where the AI at home should be?"""
        try:
            at = urllib.parse.urlsplit(str(
                self.cfg.get("local_ai_url") or LOCAL_AI_URL).strip())
            socket.create_connection((at.hostname, at.port or 80), 0.5).close()
            return True
        except (OSError, ValueError):
            return False

    def local_name(self):
        name = re.sub(r"[^ -~]", "", str(self.cfg.get("local_ai_name") or ""))
        name = name.strip()[:24] or LOCAL_AI_NAME
        where = self.elsewhere()
        if where:                          # the PSP shows up to 27 characters
            name = "%s on %s" % (name, where)
            name = name if len(name) < 28 else "AI on " + where[:21]
        return name

    def elsewhere(self):
        """"" while the Toughbook AI is on this laptop; else the computer the
        owner wrote into local_ai_url, shown with every answer."""
        try:
            host = urllib.parse.urlsplit(str(
                self.cfg.get("local_ai_url") or LOCAL_AI_URL).strip()).hostname
            if host == "localhost" or ipaddress.ip_address(host).is_loopback:
                return ""
        except ValueError:
            pass
        return re.sub(r"[^A-Za-z0-9.:-]", "", host or "")[:40] or "?"

    def _model_system(self, base, model, headers):
        """(prompt, cloud).  prompt: the model's own system prompt (an Ollama
        Modelfile SYSTEM), so a custom model keeps its persona; "" when it has
        none or Ollama does not say; None when Ollama cannot be reached.
        cloud: Ollama would send the words on to a computer on the internet.
        Cached for LOCAL_AI_INFO_TTL seconds."""
        now = time.time()
        with self.lock:
            hit = self.model_info.get((base, model))
        if hit and now - hit[0] < LOCAL_AI_INFO_TTL:
            return hit[1]
        own, cloud = "", bool(re.search(r"[:-]cloud$", model.lower()))
        try:
            status, data = local_http_json(
                "POST", base + "/api/show", headers,
                json.dumps({"model": model}).encode("utf-8"), timeout=30)
        except RelayError:
            return None, cloud
        if status == 200 and isinstance(data, dict):
            cloud = bool(cloud or data.get("remote_host") or
                         data.get("remote_model"))
            own = data.get("system")
            if not isinstance(own, str) or not own.strip():
                m = re.search(r'^SYSTEM\s+(?:"""(.*?)"""|"(.*?)"|(.+?))\s*$',
                              str(data.get("modelfile") or ""), re.M | re.S)
                own = next((g for g in m.groups() if g), "") if m else ""
            own = own.strip()[:16000]
        with self.lock:
            self.model_info[(base, model)] = (now, (own, cloud))
        return own, cloud

    def _local(self, messages, until=None):
        """The Toughbook AI: Ollama's /api/chat on this laptop.  A custom
        model keeps its own system prompt; the PSP screen rules follow it."""
        base = str(self.cfg.get("local_ai_url") or LOCAL_AI_URL).strip()
        base = base.rstrip("/")
        model = str(self.cfg.get("local_ai_model") or LOCAL_AI_MODEL).strip()
        headers = {"content-type": "application/json",
                   "user-agent": USER_AGENT}
        own, cloud = self._model_system(base, model, headers)
        if cloud and self.cfg.get("local_ai_outside") is not True:
            raise RelayError("this AI model runs on the internet, not on the "
                             "laptop: choose another local_ai_model", 503)
        if own is None:
            raise RelayError(NOT_RUNNING, 503)
        system = own + "\n\n" + LOCAL_AI_SYSTEM if own else LOCAL_AI_SYSTEM
        options = {"num_predict": LOCAL_AI_MAX_TOKENS}
        try:
            ctx = int(self.cfg.get("local_ai_ctx") or 0)
        except (TypeError, ValueError):
            ctx = 0
        if ctx > 0:
            options["num_ctx"] = ctx      # else the model's own setting
        payload = {
            "model": model,
            "stream": False,
            "think": False,
            "keep_alive": "10m",
            "messages": [{"role": "system", "content": system}] + messages,
            "options": options,
        }
        url = base + "/api/chat"
        while True:
            try:
                status, data = local_http_json(
                    "POST", url, headers, json.dumps(payload).encode("utf-8"),
                    timeout=self._time_left(240, until))
            except RelayError:
                raise RelayError(NOT_RUNNING, 503)
            err = ""
            if isinstance(data, dict):
                err = str(data.get("error") or "")
            if status == 400 and "think" in err.lower() and "think" in payload:
                payload.pop("think")       # a model without a thinking switch
                continue
            break
        if status == 404 or (status != 200 and "not found" in err.lower()):
            raise RelayError(one_line("the Toughbook AI model %s is not "
                                      "installed: run 'ollama pull %s' on "
                                      "the laptop" % (model, model), 150), 503)
        if status != 200 or not isinstance(data, dict):
            raise RelayError(one_line("Toughbook AI HTTP %d %s"
                                      % (status, err), 110), 502)
        msg = data.get("message")
        reply = str(msg.get("content") or "") if isinstance(msg, dict) else ""
        reply = re.sub(r"<think>.*?(</think>|$)", "", reply, flags=re.S)
        reply = reply.strip()
        if not reply:
            raise RelayError("the Toughbook AI returned an empty reply", 502)
        stop = "max_tokens" if data.get("done_reason") == "length" else \
            "end_turn"
        return reply, stop

    @staticmethod
    def _error_text(status, data):
        msg = ""
        if isinstance(data, dict) and isinstance(data.get("error"), dict):
            msg = str(data["error"].get("message") or "")
        if status == 401:
            return "Anthropic rejected the API key (check config.json)"
        if status == 429:
            return "Claude is rate limited; try again shortly"
        if status in (500, 502, 503, 504, 529):
            return "Claude API is busy (HTTP %d); try again" % status
        return one_line("Claude API HTTP %d %s" % (status, msg), 110)


# --------------------------------------------------------------------------
# Spotify (remote control only - no audio is ever fetched)
# --------------------------------------------------------------------------

class Spotify:
    def __init__(self, cfg):
        self.cfg = cfg
        self.lock = threading.Lock()
        self.access = ""
        self.expires = 0.0

    def _token(self):
        client_id = (self.cfg.get("spotify_client_id") or "").strip()
        refresh = (self.cfg.get("spotify_refresh_token") or "").strip()
        if not client_id:
            raise RelayError("Spotify not set up: put spotify_client_id in "
                             "config.json on the laptop", 503)
        if not refresh:
            raise RelayError("Spotify not linked: run 'python relay.py "
                             "spotify-login' on the laptop", 503)
        with self.lock:
            if self.access and time.time() < self.expires - 30:
                return self.access
            body = urllib.parse.urlencode({
                "grant_type": "refresh_token",
                "refresh_token": refresh,
                "client_id": client_id,
            }).encode("ascii")
            status, data = http_json("POST", SPOTIFY_TOKEN_URL, {
                "Content-Type": "application/x-www-form-urlencoded",
                "User-Agent": USER_AGENT}, body, timeout=20)
            if status != 200 or not isinstance(data, dict) or \
                    not data.get("access_token"):
                self.access = ""
                if status in (400, 401):
                    raise RelayError("Spotify login expired: run 'python "
                                     "relay.py spotify-login' again", 503)
                raise RelayError("Spotify token refresh failed (HTTP %d)"
                                 % status, 502)
            self.access = data["access_token"]
            self.expires = time.time() + float(data.get("expires_in") or 3600)
            new_refresh = data.get("refresh_token")
        if new_refresh and new_refresh != refresh:
            self.cfg.set("spotify_refresh_token", new_refresh)
        return self.access

    def call(self, method, path, query=None, body=None):
        """Returns (status, json). Maps Spotify failures to RelayError."""
        token = self._token()
        url = SPOTIFY_API + path
        if query:
            url += "?" + urllib.parse.urlencode(query)
        headers = {"Authorization": "Bearer " + token,
                   "User-Agent": USER_AGENT}
        data = None
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = "application/json"
        elif method in ("PUT", "POST"):
            data = b""
        status, js = http_json(method, url, headers, data, timeout=20)
        if status in (200, 201, 202, 204):
            return status, js
        if status == 401:
            with self.lock:
                self.access = ""
            raise RelayError("Spotify auth failed: run spotify-login again",
                             503)
        if status == 403:
            raise RelayError("Spotify refused (Premium account needed for "
                             "remote control?)", 502)
        if status == 404:
            raise RelayError("no active Spotify device: start playback on "
                             "a phone/PC first", 409)
        if status == 429:
            raise RelayError("Spotify rate limit; try again shortly", 502)
        raise RelayError("Spotify HTTP %d" % status, 502)

    def now(self):
        status, js = self.call("GET", "/me/player",
                               {"additional_types": "track,episode"})
        out = {"playing": 0, "track": "", "artist": "", "album": "",
               "progress_ms": 0, "duration_ms": 0, "device": ""}
        if status == 200 and isinstance(js, dict):
            out["playing"] = 1 if js.get("is_playing") else 0
            out["progress_ms"] = int(js.get("progress_ms") or 0)
            out["device"] = one_line((js.get("device") or {}).get("name")
                                     or "", 60)
            item = js.get("item") or {}
            out["track"] = one_line(item.get("name") or "", 100)
            out["duration_ms"] = int(item.get("duration_ms") or 0)
            artists = item.get("artists") or []
            if artists:
                out["artist"] = one_line(", ".join(
                    a.get("name") or "" for a in artists), 100)
            elif item.get("show"):
                out["artist"] = one_line(item["show"].get("name") or "", 100)
            out["album"] = one_line((item.get("album") or {}).get("name")
                                    or "", 100)
        return "\n".join("%s=%s" % (k, out[k]) for k in (
            "playing", "track", "artist", "album", "progress_ms",
            "duration_ms", "device"))

    def playlists(self):
        _, js = self.call("GET", "/me/playlists", {"limit": 30})
        lines = []
        for p in ((js or {}).get("items") or [])[:30]:
            if not isinstance(p, dict) or not p.get("id"):
                continue
            tr = p.get("tracks") or p.get("items") or {}
            total = tr.get("total") if isinstance(tr, dict) else 0
            lines.append("%s|%s|%d" % (one_line(p["id"], 64),
                                       one_line(p.get("name") or "", 60),
                                       int(total or 0)))
        return "\n".join([str(len(lines))] + lines)

    def control(self, action):
        method, path = {
            "play": ("PUT", "/me/player/play"),
            "pause": ("PUT", "/me/player/pause"),
            "next": ("POST", "/me/player/next"),
            "prev": ("POST", "/me/player/previous"),
        }[action]
        self.call(method, path)
        return action

    def play_playlist(self, pid):
        if not re.fullmatch(r"[A-Za-z0-9]{1,64}", pid or ""):
            raise RelayError("bad playlist id", 400)
        self.call("PUT", "/me/player/play",
                  body={"context_uri": "spotify:playlist:" + pid})
        return "playlist " + pid


def spotify_login(cfg):
    """Interactive one-time OAuth Authorization Code + PKCE flow."""
    import webbrowser
    client_id = (cfg.get("spotify_client_id") or "").strip()
    if not client_id:
        print("Set \"spotify_client_id\" in %s first (create an app at "
              "https://developer.spotify.com/dashboard and add the redirect "
              "URI %s)." % (cfg.path, SPOTIFY_REDIRECT))
        return 1
    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(
        hashlib.sha256(verifier.encode("ascii")).digest()
    ).decode("ascii").rstrip("=")
    state = secrets.token_urlsafe(16)
    result = {}

    class Callback(BaseHTTPRequestHandler):
        def do_GET(self):
            u = urllib.parse.urlsplit(self.path)
            q = urllib.parse.parse_qs(u.query)
            if u.path != "/callback":
                self.send_error(404)
                return
            if q.get("state", [""])[0] != state:
                msg = "State mismatch - please run spotify-login again."
                result["error"] = "state mismatch"
            elif "code" in q:
                msg = "Spotify linked. You can close this tab."
                result["code"] = q["code"][0]
            else:
                result["error"] = one_line(q.get("error", ["denied"])[0], 60)
                msg = "Spotify login failed: " + result["error"]
            body = ("<html><body><h3>%s</h3></body></html>" % msg).encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):  # never log the auth code
            pass

    port = urllib.parse.urlsplit(SPOTIFY_REDIRECT).port
    try:
        srv = HTTPServer(("127.0.0.1", port), Callback)
    except OSError as e:
        print("Cannot listen on 127.0.0.1:%d (%s)." % (port, e))
        return 1
    srv.timeout = 1
    url = SPOTIFY_AUTH_URL + "?" + urllib.parse.urlencode({
        "client_id": client_id, "response_type": "code",
        "redirect_uri": SPOTIFY_REDIRECT, "scope": SPOTIFY_SCOPES,
        "code_challenge_method": "S256", "code_challenge": challenge,
        "state": state})
    print("Opening the Spotify login page in your browser.\n"
          "If nothing opens, paste this URL into a browser on this laptop:\n"
          "\n  %s\n" % url)
    try:
        webbrowser.open(url)
    except Exception:
        pass
    deadline = time.time() + 300
    try:
        while not result and time.time() < deadline:
            srv.handle_request()
    finally:
        srv.server_close()
    if "code" not in result:
        print("Login not completed: %s" % result.get("error", "timed out"))
        return 1
    body = urllib.parse.urlencode({
        "grant_type": "authorization_code", "code": result["code"],
        "redirect_uri": SPOTIFY_REDIRECT, "client_id": client_id,
        "code_verifier": verifier}).encode("ascii")
    try:
        status, data = http_json("POST", SPOTIFY_TOKEN_URL, {
            "Content-Type": "application/x-www-form-urlencoded",
            "User-Agent": USER_AGENT}, body, timeout=30)
    except RelayError as e:
        print("Token exchange failed: %s" % e)
        return 1
    if status != 200 or not isinstance(data, dict) or \
            not data.get("refresh_token"):
        err = data.get("error_description") if isinstance(data, dict) else ""
        print("Token exchange failed (HTTP %d) %s" % (status, err or ""))
        return 1
    cfg.set("spotify_refresh_token", data["refresh_token"])
    print("Spotify linked. Refresh token stored in %s" % cfg.path)
    return 0


# --------------------------------------------------------------------------
# Local music library (files the user already owns; nothing is downloaded)
# --------------------------------------------------------------------------

_IMG_MAGIC = (b"\x89PNG\r\n\x1a\n", b"\xff\xd8\xff")


def _find_image(blob):
    """Locate an embedded PNG/JPEG inside a picture frame/atom/block."""
    best = -1
    for magic in _IMG_MAGIC:
        i = blob.find(magic)
        if i >= 0 and (best < 0 or i < best):
            best = i
    return bytes(blob[best:]) if best >= 0 else None


def _synchsafe(b):
    return (b[0] & 127) << 21 | (b[1] & 127) << 14 | (b[2] & 127) << 7 | \
        (b[3] & 127)


def _id3_text(body):
    if not body:
        return ""
    enc = {0: "latin-1", 1: "utf-16", 2: "utf-16-be", 3: "utf-8"}.get(
        body[0], "latin-1")
    try:
        text = bytes(body[1:]).decode(enc, "replace")
    except Exception:
        return ""
    return text.split("\x00")[0].strip()


def _parse_id3v2(f, meta, want_art):
    """Parse an ID3v2 tag at the start of f. Returns (tag_bytes, art)."""
    f.seek(0)
    head = f.read(10)
    if len(head) < 10 or head[:3] != b"ID3":
        return 0, None
    ver, flags = head[3], head[5]
    size = _synchsafe(head[6:10])
    total = 10 + size + (10 if flags & 0x10 else 0)
    if ver not in (2, 3, 4) or size > 64 * 1024 * 1024:
        return total, None
    body = f.read(size)
    if flags & 0x80 and ver < 4:
        body = body.replace(b"\xff\x00", b"\xff")
    pos = 0
    if flags & 0x40 and ver >= 3 and len(body) >= 4:
        pos = (_synchsafe(body[:4]) if ver == 4
               else 4 + int.from_bytes(body[:4], "big"))
    art = None
    names = {"TIT2": "title", "TT2": "title", "TPE1": "artist",
             "TP1": "artist", "TALB": "album", "TAL": "album",
             "TLEN": "tlen", "TLE": "tlen"}
    while True:
        if ver == 2:
            if pos + 6 > len(body):
                break
            fid = body[pos:pos + 3]
            fsize = int.from_bytes(body[pos + 3:pos + 6], "big")
            pos += 6
        else:
            if pos + 10 > len(body):
                break
            fid = body[pos:pos + 4]
            raw = body[pos + 4:pos + 8]
            fsize = _synchsafe(raw) if ver == 4 else \
                int.from_bytes(raw, "big")
            pos += 10
        if fid.strip(b"\x00") == b"" or fsize <= 0 or \
                pos + fsize > len(body):
            break
        frame = body[pos:pos + fsize]
        pos += fsize
        fid = fid.decode("latin-1")
        if fid in names:
            val = _id3_text(frame)
            if val and not meta.get(names[fid]):
                meta[names[fid]] = val
        elif fid in ("APIC", "PIC"):
            meta["has_art"] = True
            if want_art and art is None:
                art = _find_image(frame)
    return total, art


_MP3_BITRATES = {
    1: (0, 32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320),
    2: (0, 8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160),
}
_MP3_RATES = {3: (44100, 48000, 32000), 2: (22050, 24000, 16000),
              0: (11025, 12000, 8000)}


def _mp3_seconds(f, start, file_size):
    """Duration from the first MPEG audio frame (Xing/Info or bitrate)."""
    f.seek(start)
    buf = f.read(128 * 1024)
    i = 0
    while True:
        i = buf.find(b"\xff", i)
        if i < 0 or i + 4 > len(buf):
            return 0
        h = int.from_bytes(buf[i:i + 4], "big")
        version = (h >> 19) & 3   # 3=MPEG1 2=MPEG2 0=MPEG2.5
        layer = (h >> 17) & 3     # 1 = Layer III
        br_i = (h >> 12) & 15
        sr_i = (h >> 10) & 3
        if (h >> 21) == 0x7FF and version != 1 and layer == 1 and \
                0 < br_i < 15 and sr_i < 3:
            break
        i += 1
    mpeg1 = version == 3
    bitrate = _MP3_BITRATES[1 if mpeg1 else 2][br_i] * 1000
    rate = _MP3_RATES[version][sr_i]
    mono = ((h >> 6) & 3) == 3
    side = (17 if mono else 32) if mpeg1 else (9 if mono else 17)
    x = i + 4 + side
    if buf[x:x + 4] in (b"Xing", b"Info") and \
            int.from_bytes(buf[x + 4:x + 8], "big") & 1:
        frames = int.from_bytes(buf[x + 8:x + 12], "big")
        return int(round(frames * (1152 if mpeg1 else 576) / rate))
    audio = max(0, file_size - start - i)
    return int(round(audio * 8 / bitrate)) if bitrate else 0


def _mp4_atoms(f, start, end):
    pos = start
    while pos + 8 <= end:
        f.seek(pos)
        head = f.read(8)
        if len(head) < 8:
            return
        size = int.from_bytes(head[:4], "big")
        hlen = 8
        if size == 1:
            size = int.from_bytes(f.read(8), "big")
            hlen = 16
        elif size == 0:
            size = end - pos
        if size < hlen or pos + size > end:
            return
        yield head[4:8], pos + hlen, pos + size
        pos += size


def _mp4_child(f, start, end, name):
    for typ, a, b in _mp4_atoms(f, start, end):
        if typ == name:
            return a, b
    return None


def _parse_mp4(f, size, meta, want_art):
    art = None
    moov = _mp4_child(f, 0, size, b"moov")
    if not moov:
        return None
    mvhd = _mp4_child(f, moov[0], moov[1], b"mvhd")
    if mvhd:
        f.seek(mvhd[0])
        d = f.read(32)
        if d and d[0] == 1 and len(d) >= 32:
            scale = int.from_bytes(d[20:24], "big")
            dur = int.from_bytes(d[24:32], "big")
        elif len(d) >= 20:
            scale = int.from_bytes(d[12:16], "big")
            dur = int.from_bytes(d[16:20], "big")
        else:
            scale = dur = 0
        if scale:
            meta["seconds"] = int(round(dur / scale))
    udta = _mp4_child(f, moov[0], moov[1], b"udta")
    box = udta and _mp4_child(f, udta[0], udta[1], b"meta")
    ilst = box and _mp4_child(f, box[0] + 4, box[1], b"ilst")
    if not ilst:
        return None
    names = {b"\xa9nam": "title", b"\xa9ART": "artist", b"\xa9alb": "album"}
    for typ, a, b in _mp4_atoms(f, ilst[0], ilst[1]):
        if typ not in names and typ != b"covr":
            continue
        data = _mp4_child(f, a, b, b"data")
        if not data or data[1] - data[0] < 8:
            continue
        n = data[1] - data[0] - 8
        if typ == b"covr":
            meta["has_art"] = True
            if want_art and art is None and n <= MAX_ART_BYTES:
                f.seek(data[0] + 8)
                art = _find_image(f.read(n))
        elif n <= 4096:
            f.seek(data[0] + 8)
            val = f.read(n).decode("utf-8", "replace").strip()
            if val:
                meta[names[typ]] = val
    return art


def _parse_flac(f, start, meta, want_art):
    art = None
    f.seek(start)
    if f.read(4) != b"fLaC":
        return None
    while True:
        head = f.read(4)
        if len(head) < 4:
            break
        btype, blen = head[0] & 127, int.from_bytes(head[1:], "big")
        if btype == 0:
            d = f.read(blen)
            if len(d) >= 18:
                x = int.from_bytes(d[10:18], "big")
                rate, samples = x >> 44, x & ((1 << 36) - 1)
                if rate:
                    meta["seconds"] = int(round(samples / rate))
        elif btype == 4 and blen <= 1024 * 1024:
            d = f.read(blen)
            try:
                p = 4 + struct.unpack_from("<I", d, 0)[0]
                count = struct.unpack_from("<I", d, p)[0]
                p += 4
                for _ in range(min(count, 500)):
                    n = struct.unpack_from("<I", d, p)[0]
                    p += 4
                    k, _, v = d[p:p + n].decode("utf-8",
                                                "replace").partition("=")
                    p += n
                    k = k.lower()
                    if k in ("title", "artist", "album") and v.strip() \
                            and not meta.get(k):
                        meta[k] = v.strip()
            except struct.error:
                pass
        elif btype == 6:
            meta["has_art"] = True
            if want_art and art is None and blen <= MAX_ART_BYTES:
                art = _find_image(f.read(blen))
            else:
                f.seek(blen, 1)
        else:
            f.seek(blen, 1)
        if head[0] & 128:
            break
    return art


def read_audio(path, want_art=False):
    """Return (meta, art_bytes_or_None) for an mp3/m4a/flac file.

    meta has title, artist, album (maybe ""), seconds (int).  Missing tags
    fall back to the file name ("Artist - Title.ext" is understood).
    """
    meta = {"title": "", "artist": "", "album": "", "seconds": 0}
    art = None
    ext = os.path.splitext(path)[1].lower()
    try:
        size = os.path.getsize(path)
        with open(path, "rb") as f:
            if ext == ".m4a":
                art = _parse_mp4(f, size, meta, want_art)
            else:
                tag_len, art = _parse_id3v2(f, meta, want_art)
                if ext == ".flac":
                    art2 = _parse_flac(f, tag_len, meta, want_art)
                    art = art or art2
                else:
                    tlen = meta.get("tlen", "")
                    if tlen.isdigit() and int(tlen) > 0:
                        meta["seconds"] = int(round(int(tlen) / 1000))
                    else:
                        meta["seconds"] = _mp3_seconds(f, tag_len, size)
                    if not meta["title"] and size >= 128:   # ID3v1
                        f.seek(size - 128)
                        t = f.read(128)
                        if t[:3] == b"TAG":
                            def v1(b):
                                return b.split(b"\x00")[0].decode(
                                    "latin-1").strip()
                            meta["title"] = v1(t[3:33])
                            meta["artist"] = meta["artist"] or v1(t[33:63])
                            meta["album"] = meta["album"] or v1(t[63:93])
    except (OSError, ValueError, IndexError, struct.error, MemoryError):
        pass
    if not meta["title"]:
        stem = os.path.splitext(os.path.basename(path))[0]
        stem = stem.replace("_", " ").strip()
        left, sep, right = stem.partition(" - ")
        if sep and right.strip() and not meta["artist"]:
            meta["artist"], meta["title"] = left.strip(), right.strip()
        else:
            meta["title"] = stem
    meta.pop("tlen", None)
    meta.pop("has_art", None)
    return meta, art


def cover_jpeg(data):
    """Small baseline JPEG (<= EMBED_ART_DIM square, <= EMBED_ART_BYTES) of
    any image Pillow can read, or None (no Pillow, undecodable, too big)."""
    Image = _pil_image()
    if Image is None or not data:
        return None
    try:
        img = open_picture(data)
        img.draft("RGB", (EMBED_ART_DIM, EMBED_ART_DIM))  # JPEG fast path
        img = img.convert("RGBA")
        flat = Image.new("RGBA", img.size, (255, 255, 255, 255))
        flat.alpha_composite(img)
        img = flat.convert("RGB")
        lanczos = getattr(Image, "LANCZOS", 1)
        for dim in (EMBED_ART_DIM, 160, 128, 96):
            small = img.copy()
            small.thumbnail((dim, dim), lanczos)
            for quality in (85, 75, 65, 55, 45):
                buf = io.BytesIO()
                small.save(buf, "JPEG", quality=quality, progressive=False,
                           optimize=False)
                if buf.tell() <= EMBED_ART_BYTES:
                    return buf.getvalue()
    except Exception:
        return None
    return None


def id3_apic_frame(jpeg):
    """ID3v2.3 APIC frame: latin-1, image/jpeg, picture type 3 (front)."""
    body = b"\x00image/jpeg\x00\x03\x00" + jpeg
    return b"APIC" + struct.pack(">I", len(body)) + b"\x00\x00" + body


def _synchsafe_bytes(n):
    return bytes(((n >> 21) & 127, (n >> 14) & 127, (n >> 7) & 127, n & 127))


def embed_id3_cover(src, dst, jpeg):
    """Write src to dst with an APIC frame added to its ID3v2.3 tag (a new
    tag if it has none).  Returns False, writing nothing, if src carries
    some other ID3 version or flags."""
    frame = id3_apic_frame(jpeg)
    with open(src, "rb") as f:
        head = f.read(10)
        if head[:3] == b"ID3":
            if len(head) < 10 or head[3] != 3 or head[5] != 0 or \
                    any(b & 0x80 for b in head[6:10]):
                return False
            size = _synchsafe(head[6:10])
            body = f.read(size)
            if len(body) != size:
                return False
            body = frame + body
        else:
            f.seek(0)
            body = frame
        if len(body) >= 1 << 28:
            return False
        with open(dst, "wb") as out:
            out.write(b"ID3\x03\x00\x00" + _synchsafe_bytes(len(body)))
            out.write(body)
            shutil.copyfileobj(f, out, 65536)
    return True


def find_ffmpeg():
    found = shutil.which("ffmpeg")
    if not found and os.name == "nt":            # the media server's own
        own = os.path.join(os.environ.get("ProgramFiles", r"C:\Program Files"),
                           "Jellyfin", "Server", "ffmpeg.exe")
        found = own if os.path.isfile(own) else None
    return found


class Music:
    def __init__(self, base, cfg, cache_dir):
        self.base = base
        self.cfg = cfg
        self.cache_dir = os.path.join(cache_dir, "music")
        self.lock = threading.Lock()
        self.transcode_lock = threading.Lock()
        self._meta = {}      # (path, mtime, size) -> meta
        self._tracks = []
        self._scanned = 0.0

    def root(self):
        d = self.cfg.get("music_dir") or "music"
        return d if os.path.isabs(d) else os.path.join(self.base, d)

    def scan(self):
        with self.lock:
            if self._tracks and time.time() - self._scanned < 5:
                return self._tracks
            root = self.root()
            tracks, meta_new = [], {}
            for dirpath, dirs, files in os.walk(root):
                dirs.sort()
                for name in sorted(files):
                    ext = os.path.splitext(name)[1].lower()
                    if ext not in MUSIC_EXTS:
                        continue
                    path = os.path.join(dirpath, name)
                    try:
                        st = os.stat(path)
                    except OSError:
                        continue
                    key = (path, st.st_mtime, st.st_size)
                    meta = self._meta.get(key) or read_audio(path)[0]
                    meta_new[key] = meta
                    rel = os.path.relpath(path, root).replace(os.sep, "/")
                    tracks.append({
                        "id": hashlib.sha1(
                            rel.encode("utf-8")).hexdigest()[:10],
                        "path": path, "ext": ext,
                        "size": st.st_size, "mtime": st.st_mtime,
                        "title": one_line(meta["title"], 80) or "?",
                        "artist": one_line(meta["artist"], 60),
                        "album": one_line(meta["album"], 60),
                        "seconds": int(meta["seconds"] or 0),
                    })
            tracks.sort(key=lambda t: (t["artist"].lower(),
                                       t["album"].lower(),
                                       t["title"].lower()))
            self._meta, self._tracks = meta_new, tracks
            self._scanned = time.time()
            return tracks

    def find(self, tid):
        return next((t for t in self.scan() if t["id"] == tid), None)

    def _cache_path(self, t):
        # "-c": converted while Pillow was available, so it may carry an
        # embedded cover; installing Pillow later re-converts once.
        return os.path.join(self.cache_dir, "%s-%d-%d%s.mp3" % (
            t["id"], int(t["mtime"]), t["size"],
            "-c" if _pil_image() else ""))

    def download_kb(self, t):
        """Approximate size of what /music/get will send, in KB."""
        cached = self._cache_path(t)
        if os.path.exists(cached):
            size = os.path.getsize(cached)
        elif find_ffmpeg() and t["seconds"]:
            size = t["seconds"] * 16000          # 128 kbit/s
        else:
            size = t["size"]
        return (size + 1023) // 1024

    def playable(self, t):
        """Path of a PSP-playable MP3 for this track (transcoding if
        ffmpeg is available). Raises RelayError otherwise."""
        cached = self._cache_path(t)
        if os.path.exists(cached) and os.path.getsize(cached) > 0:
            return cached
        ffmpeg = find_ffmpeg()
        if not ffmpeg:
            if t["ext"] == ".mp3":
                return t["path"]
            raise RelayError("install ffmpeg on the laptop to play %s "
                             "files (only mp3 works without it)"
                             % t["ext"].lstrip("."), 501)
        with self.transcode_lock:
            if os.path.exists(cached) and os.path.getsize(cached) > 0:
                return cached
            os.makedirs(self.cache_dir, exist_ok=True)
            tmp = cached + ".part"
            cmd = [ffmpeg, "-nostdin", "-v", "error", "-y",
                   *live.ONE_FILE,
                   "-i", t["path"], "-vn", "-map_metadata", "0",
                   "-c:a", "libmp3lame", "-b:a", "128k", "-ar", "44100",
                   "-ac", "2", "-id3v2_version", "3", "-write_id3v1", "1",
                   "-f", "mp3", tmp]
            try:
                r = subprocess.run(cmd, stdin=subprocess.DEVNULL,
                                   stdout=subprocess.DEVNULL,
                                   stderr=subprocess.DEVNULL, timeout=600)
                ok = r.returncode == 0 and os.path.getsize(tmp) > 0
            except (OSError, subprocess.SubprocessError):
                ok = False
            if not ok:
                try:
                    os.remove(tmp)
                except OSError:
                    pass
                raise RelayError("ffmpeg could not convert this track", 502)
            self._embed_cover(t, tmp)
            swap(tmp, cached)
            return cached

    @staticmethod
    def _embed_cover(t, mp3):
        """ffmpeg drops the picture (-vn); with Pillow, put a small front
        cover back as an ID3v2.3 APIC frame.  Best effort."""
        if _pil_image() is None:
            return
        jpeg = cover_jpeg(read_audio(t["path"], want_art=True)[1])
        if not jpeg:
            return
        out = mp3 + ".art"
        try:
            if embed_id3_cover(mp3, out, jpeg):
                os.replace(out, mp3)
        except OSError:
            pass
        finally:
            try:
                os.remove(out)
            except OSError:
                pass


# --------------------------------------------------------------------------
# Cover art -> raw RGBA8888
# --------------------------------------------------------------------------

def placeholder_rgba(seed, size):
    """Deterministic coloured tile: size*size*4 bytes RGBA."""
    h = hashlib.sha1(seed.encode("utf-8")).digest()
    r, g, b = (64 + h[0] % 160, 64 + h[1] % 160, 64 + h[2] % 160)
    out = bytearray()
    for y in range(size):
        shade = 100 - (40 * y) // max(1, size - 1)      # 100% -> 60%
        edge_y = y in (0, size - 1)
        px = bytes((r * shade // 100, g * shade // 100, b * shade // 100,
                    255))
        dark = bytes((r // 3, g // 3, b // 3, 255))
        if edge_y:
            out += dark * size
        else:
            out += dark + px * (size - 2) + dark
    return bytes(out)


def png_to_rgba(data, size):
    """Minimal stdlib PNG decoder -> size*size RGBA (centre crop, nearest
    neighbour).  8/16-bit, non-interlaced only; raises ValueError else."""
    def crop(w, h):
        side = min(w, h)
        ox, oy = (w - side) // 2, (h - side) // 2
        return ([ox + (2 * d + 1) * side // (2 * size) for d in range(size)],
                [oy + (2 * d + 1) * side // (2 * size) for d in range(size)])
    return b"".join(_png_sample(data, crop))


def fit_geometry(w, h, size):
    """(new_w, new_h, x_off, y_off) to aspect-fit w*h inside size*size."""
    scale = min(size / float(w), size / float(h))
    nw = max(1, min(size, int(round(w * scale))))
    nh = max(1, min(size, int(round(h * scale))))
    return nw, nh, (size - nw) // 2, (size - nh) // 2


def png_fit_rgba(data, size, bg=COVER_BG):
    """Stdlib PNG -> size*size opaque RGBA: whole image aspect-fitted
    (never stretched) and centred on a bg-coloured square."""
    geo = []

    def fit(w, h):
        nw, nh, ox, oy = fit_geometry(w, h, size)
        geo[:] = [nw, nh, ox, oy]
        return ([(2 * d + 1) * w // (2 * nw) for d in range(nw)],
                [(2 * d + 1) * h // (2 * nh) for d in range(nh)])
    rows = _png_sample(data, fit)
    nw, nh, ox, oy = geo
    blank = bytes(bg) + b"\xff"
    out = bytearray(blank * (size * size))
    for r, row in enumerate(rows):
        line = bytearray()
        for i in range(0, len(row), 4):
            pr, pg, pb, pa = row[i], row[i + 1], row[i + 2], row[i + 3]
            line += bytes(((pr * pa + bg[0] * (255 - pa) + 127) // 255,
                           (pg * pa + bg[1] * (255 - pa) + 127) // 255,
                           (pb * pa + bg[2] * (255 - pa) + 127) // 255, 255))
        start = ((oy + r) * size + ox) * 4
        out[start:start + len(line)] = line
    return bytes(out)


def _png_sample(data, geometry):
    """Decode a PNG and sample it: geometry(w, h) -> (xs, ys) source
    columns/rows; returns one RGBA row (bytes) per entry of ys."""
    if data[:8] != _IMG_MAGIC[0]:
        raise ValueError("not png")
    pos, idat, plte, trns, ihdr = 8, [], b"", b"", None
    while pos + 8 <= len(data):
        n = int.from_bytes(data[pos:pos + 4], "big")
        typ = data[pos + 4:pos + 8]
        chunk = data[pos + 8:pos + 8 + n]
        pos += 12 + n
        if typ == b"IHDR":
            ihdr = struct.unpack(">IIBBBBB", chunk[:13])
        elif typ == b"PLTE":
            plte = chunk
        elif typ == b"tRNS":
            trns = chunk
        elif typ == b"IDAT":
            idat.append(chunk)
        elif typ == b"IEND":
            break
    if not ihdr or not idat:
        raise ValueError("bad png")
    w, h, depth, ctype, _, _, interlace = ihdr
    if depth not in (8, 16) or interlace or ctype not in (0, 2, 3, 4, 6) \
            or not (0 < w <= MAX_PNG_DIM and 0 < h <= MAX_PNG_DIM) \
            or (ctype == 3 and depth != 8):
        raise ValueError("unsupported png")
    step = depth // 8
    bpp = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}[ctype] * step
    stride = w * bpp
    dec = zlib.decompressobj()
    raw = dec.decompress(b"".join(idat), (stride + 1) * h)
    if len(raw) < (stride + 1) * h:
        raise ValueError("truncated png")
    xs, ys = geometry(w, h)
    need = {}
    for d, y in enumerate(ys):
        need.setdefault(y, []).append(d)
    out = [None] * len(ys)
    prev = bytearray(stride)
    for y in range(max(ys) + 1):
        base = y * (stride + 1)
        ft = raw[base]
        line = bytearray(raw[base + 1:base + 1 + stride])
        if ft == 1:
            for x in range(bpp, stride):
                line[x] = (line[x] + line[x - bpp]) & 255
        elif ft == 2:
            for x in range(stride):
                line[x] = (line[x] + prev[x]) & 255
        elif ft == 3:
            for x in range(stride):
                left = line[x - bpp] if x >= bpp else 0
                line[x] = (line[x] + ((left + prev[x]) >> 1)) & 255
        elif ft == 4:
            for x in range(stride):
                a = line[x - bpp] if x >= bpp else 0
                b = prev[x]
                c = prev[x - bpp] if x >= bpp else 0
                p = a + b - c
                pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                pred = a if (pa <= pb and pa <= pc) else \
                    (b if pb <= pc else c)
                line[x] = (line[x] + pred) & 255
        elif ft != 0:
            raise ValueError("bad png filter")
        if y in need:
            row = bytearray()
            for x in xs:
                o = x * bpp
                if ctype == 6:
                    row += bytes((line[o], line[o + step],
                                  line[o + 2 * step], line[o + 3 * step]))
                elif ctype == 2:
                    row += bytes((line[o], line[o + step],
                                  line[o + 2 * step], 255))
                elif ctype == 0:
                    row += bytes((line[o], line[o], line[o], 255))
                elif ctype == 4:
                    row += bytes((line[o], line[o], line[o],
                                  line[o + step]))
                else:
                    i = line[o]
                    rgb = plte[3 * i:3 * i + 3]
                    if len(rgb) < 3:
                        rgb = b"\x00\x00\x00"
                    row += rgb + bytes((trns[i] if i < len(trns) else 255,))
            for d in need[y]:
                out[d] = bytes(row)
        prev = line
    return out


def _pil_image():
    """Pillow's Image module if installed (optional dependency)."""
    try:
        from PIL import Image
        return Image
    except Exception:
        return None


def open_picture(data):
    """A picture from outside as a Pillow image; ValueError when it would
    fill the memory (100 megapixels fit into a file of a few KB)."""
    img = _pil_image().open(io.BytesIO(data), formats=PICTURES)
    if img.size[0] * img.size[1] > MAX_PICTURE:
        raise ValueError("picture too large")
    return img


def image_to_rgba(data, size):
    """Decode image bytes to exactly size*size*4 RGBA bytes, or None."""
    Image = _pil_image()
    if Image is not None:
        try:
            img = open_picture(data).convert("RGBA")
            w, h = img.size
            side = min(w, h)
            ox, oy = (w - side) // 2, (h - side) // 2
            img = img.crop((ox, oy, ox + side, oy + side))
            img = img.resize((size, size),
                             getattr(Image, "LANCZOS", 1))
            out = img.tobytes()
            if len(out) == size * size * 4:
                return out
        except Exception:
            pass
    try:
        out = png_to_rgba(data, size)
        return out if len(out) == size * size * 4 else None
    except (ValueError, IndexError, zlib.error, struct.error, KeyError):
        return None


def image_fit_rgba(data, size, bg=COVER_BG):
    """Like image_to_rgba, but aspect-fit on a neutral square (used for
    the 144x80 ICON0.PNG of a PBP): never stretched, never cropped."""
    Image = _pil_image()
    if Image is not None:
        try:
            img = open_picture(data).convert("RGBA")
            nw, nh, ox, oy = fit_geometry(img.size[0], img.size[1], size)
            img = img.resize((nw, nh), getattr(Image, "LANCZOS", 1))
            canvas = Image.new("RGBA", (size, size), tuple(bg) + (255,))
            canvas.alpha_composite(img, (ox, oy))
            out = canvas.tobytes()
            if len(out) == size * size * 4:
                return out
        except Exception:
            pass
    try:
        out = png_fit_rgba(data, size, bg)
        return out if len(out) == size * size * 4 else None
    except (ValueError, IndexError, zlib.error, struct.error, KeyError):
        return None


# --------------------------------------------------------------------------
# Remote browser, part 1: websocket + DevTools protocol (stdlib only)
# --------------------------------------------------------------------------

WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
WS_MAX_MESSAGE = 64 * 1024 * 1024


class WebSocketClosed(Exception):
    pass


def ws_mask(data, key):
    """XOR data with the repeating 4-byte masking key (RFC 6455 5.3)."""
    n = len(data)
    if not n:
        return b""
    k = (key * (n // 4 + 1))[:n]
    return (int.from_bytes(data, "big") ^
            int.from_bytes(k, "big")).to_bytes(n, "big")


class WebSocket:
    """Minimal RFC 6455 client for ws:// URLs (Chrome's DevTools endpoint):
    masked client frames, text/binary messages, fragmentation both ways,
    ping/pong and the close handshake.  One thread may call recv(); the
    send methods are thread-safe."""

    def __init__(self, url, timeout=10):
        u = urllib.parse.urlsplit(url)
        if u.scheme != "ws" or not u.hostname:
            raise ValueError("only ws:// urls are supported")
        port = u.port or 80
        path = (u.path or "/") + ("?" + u.query if u.query else "")
        self.frame_lock = threading.Lock()   # one frame at a time
        self.msg_lock = threading.Lock()     # fragments stay together
        self.closed = False                  # our close frame went out
        self._buf = b""
        self.sock = socket.create_connection((u.hostname, port), timeout)
        try:
            key = base64.b64encode(os.urandom(16)).decode("ascii")
            host = u.hostname if ":" not in u.hostname else \
                "[%s]" % u.hostname
            self.sock.sendall((
                "GET %s HTTP/1.1\r\nHost: %s:%d\r\nUpgrade: websocket\r\n"
                "Connection: Upgrade\r\nSec-WebSocket-Key: %s\r\n"
                "Sec-WebSocket-Version: 13\r\n\r\n"
                % (path, host, port, key)).encode("ascii"))
            head = b""
            while b"\r\n\r\n" not in head:
                chunk = self.sock.recv(4096)
                if not chunk or len(head) > 16384:
                    raise WebSocketClosed("bad websocket handshake")
                head += chunk
            head, _, self._buf = head.partition(b"\r\n\r\n")
            lines = head.decode("latin-1").split("\r\n")
            status = lines[0].split()
            headers = {}
            for line in lines[1:]:
                k, _, v = line.partition(":")
                headers[k.strip().lower()] = v.strip()
            accept = base64.b64encode(hashlib.sha1(
                (key + WS_GUID).encode("ascii")).digest()).decode("ascii")
            if len(status) < 2 or status[1] != "101" or \
                    headers.get("upgrade", "").lower() != "websocket" or \
                    headers.get("sec-websocket-accept") != accept:
                raise WebSocketClosed("websocket handshake refused")
            self.sock.settimeout(None)
        except BaseException:
            self.sock.close()
            raise

    def _recv_exact(self, n):
        out = bytearray()
        if self._buf:
            out += self._buf[:n]
            self._buf = self._buf[n:]
        while len(out) < n:
            chunk = self.sock.recv(min(1 << 20, n - len(out)))
            if not chunk:
                raise WebSocketClosed("connection closed")
            out += chunk
        return bytes(out)

    def _read_frame(self):
        b0, b1 = self._recv_exact(2)
        if b0 & 0x70:                        # RSV bits: no extensions
            self._fail(1002)
        n = b1 & 0x7F
        if n == 126:
            n = struct.unpack(">H", self._recv_exact(2))[0]
        elif n == 127:
            n = struct.unpack(">Q", self._recv_exact(8))[0]
        if b1 & 0x80:                        # servers never mask (5.1)
            self._fail(1002)
        if n > WS_MAX_MESSAGE:
            self._fail(1009)
        return bool(b0 & 0x80), b0 & 0x0F, self._recv_exact(n)

    def _fail(self, code):
        self.close(code)
        raise WebSocketClosed("websocket protocol error %d" % code)

    def recv(self):
        """Next complete message as (opcode, payload), opcode 1 = text,
        2 = binary.  Answers pings; raises WebSocketClosed once the peer
        closes (after echoing its close frame)."""
        op, parts, total = None, [], 0
        while True:
            fin, opcode, data = self._read_frame()
            if opcode >= 8:                          # control frame
                if not fin or len(data) > 125:
                    self._fail(1002)
                if opcode == 9:
                    self._send_frame(10, data)       # pong, same payload
                elif opcode == 8:
                    code = struct.unpack(">H", data[:2])[0] \
                        if len(data) >= 2 else 1005
                    self.close(code if 1000 <= code < 5000 and
                               code not in (1005, 1006, 1015) else 1000)
                    raise WebSocketClosed("closed by peer (%d)" % code)
                elif opcode != 10:
                    self._fail(1002)
                continue
            if opcode == 0:
                if op is None:
                    self._fail(1002)                 # stray continuation
            elif op is not None or opcode not in (1, 2):
                self._fail(1002)
            else:
                op = opcode
            parts.append(data)
            total += len(data)
            if total > WS_MAX_MESSAGE:
                self._fail(1009)
            if fin:
                return op, b"".join(parts)

    def _send_frame(self, opcode, payload, fin=True):
        n = len(payload)
        head = bytearray([(0x80 if fin else 0) | opcode])
        if n < 126:
            head.append(0x80 | n)
        elif n < 65536:
            head.append(0x80 | 126)
            head += struct.pack(">H", n)
        else:
            head.append(0x80 | 127)
            head += struct.pack(">Q", n)
        key = os.urandom(4)
        frame = bytes(head) + key + ws_mask(payload, key)
        with self.frame_lock:
            if self.closed:
                raise WebSocketClosed("websocket is closed")
            if opcode == 8:
                self.closed = True
            self.sock.sendall(frame)

    def send(self, data, binary=False, fragment=0):
        """Send one message (str as text, bytes with binary=True); with
        fragment > 0 it goes out as frames of at most that many bytes."""
        payload = data if binary else data.encode("utf-8")
        opcode = 2 if binary else 1
        with self.msg_lock:
            if fragment <= 0 or len(payload) <= fragment:
                self._send_frame(opcode, payload)
                return
            for i in range(0, len(payload), fragment):
                self._send_frame(opcode if i == 0 else 0,
                                 payload[i:i + fragment],
                                 fin=i + fragment >= len(payload))

    def ping(self, data=b""):
        self._send_frame(9, data)

    def close(self, code=1000):
        try:
            self._send_frame(8, struct.pack(">H", code))
        except (WebSocketClosed, OSError):
            pass
        try:
            self.sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        self.sock.close()


class CDPError(Exception):
    pass


class CDPTimeout(CDPError):
    pass


class CDP:
    """Chrome DevTools Protocol client on the browser websocket, using
    flattened target sessions (a sessionId on each message)."""

    def __init__(self, ws_url, on_event, timeout=10):
        self.ws = WebSocket(ws_url, timeout)
        self.on_event = on_event         # (cdp, method, params, session)
        self.lock = threading.Lock()
        self.next_id = 0
        self.pending = {}                # id -> [Event, response, session]
        self.alive = True
        threading.Thread(target=self._reader, name="cdp-reader",
                         daemon=True).start()

    def _reader(self):
        try:
            while True:
                op, data = self.ws.recv()
                if op != 1:
                    continue
                try:
                    msg = json.loads(data.decode("utf-8"))
                except ValueError:
                    continue
                if not isinstance(msg, dict):
                    continue
                if "id" in msg:
                    with self.lock:
                        slot = self.pending.pop(msg["id"], None)
                    if slot is not None:
                        slot[1] = msg
                        slot[0].set()
                elif "method" in msg:
                    if msg["method"] == "Target.detachedFromTarget":
                        self._closed((msg.get("params") or {}).get(
                            "sessionId"))
                    try:
                        self.on_event(self, msg["method"],
                                      msg.get("params") or {},
                                      msg.get("sessionId"))
                    except Exception as e:
                        sys.stderr.write("browser event error: %s\n"
                                         % type(e).__name__)
        except (WebSocketClosed, OSError, ValueError, struct.error):
            pass
        finally:
            self.alive = False
            with self.lock:
                slots = list(self.pending.values())
                self.pending.clear()
            for slot in slots:
                slot[0].set()
            self.ws.close()

    def _closed(self, session):
        """A page is gone, and with it whoever would answer what it was asked
        (a window that is opened for a download closes itself at once)."""
        with self.lock:
            slots = [self.pending.pop(i) for i, s in
                     list(self.pending.items()) if s[2] == session]
        for slot in slots:
            slot[1] = {"error": {"message": "the page is gone"}}
            slot[0].set()

    def call(self, method, params=None, session=None, timeout=15,
             wait=True):
        """Send a command; returns its result (wait=False: None at once).
        Raises CDPError for protocol errors, timeouts and a lost browser."""
        if not self.alive:
            raise CDPError("browser connection lost")
        msg = {"method": method, "params": params or {}}
        if session:
            msg["sessionId"] = session
        slot = [threading.Event(), None, session]
        with self.lock:
            self.next_id += 1
            mid = msg["id"] = self.next_id
            if wait:
                self.pending[mid] = slot
        try:
            self.ws.send(json.dumps(msg))
        except (WebSocketClosed, OSError):
            with self.lock:
                self.pending.pop(mid, None)
            raise CDPError("browser connection lost")
        if not wait:
            return None
        if not self.alive:
            with self.lock:
                self.pending.pop(mid, None)
            raise CDPError("browser connection lost")
        if not slot[0].wait(timeout):
            with self.lock:
                self.pending.pop(mid, None)
            raise CDPTimeout("%s timed out" % method)
        resp = slot[1]
        if resp is None:
            raise CDPError("browser connection lost")
        if "error" in resp:
            err = resp["error"]
            raise CDPError(str(err.get("message") if isinstance(err, dict)
                               else err))
        return resp.get("result") or {}

    def close(self):
        self.alive = False
        self.ws.close()


# --------------------------------------------------------------------------
# Remote browser, part 2: finding / launching Chrome, URL policy, proxy
# --------------------------------------------------------------------------

PROFILE_MARKER = "relay-browser.json"
WEB_KEYS = {   # /web/key name -> (key, code, windows key code, text)
    "Enter": ("Enter", "Enter", 13, "\r"),
    "Backspace": ("Backspace", "Backspace", 8, ""),
    "Tab": ("Tab", "Tab", 9, ""),
    "Escape": ("Escape", "Escape", 27, ""),
    "Up": ("ArrowUp", "ArrowUp", 38, ""),
    "Down": ("ArrowDown", "ArrowDown", 40, ""),
    "Left": ("ArrowLeft", "ArrowLeft", 37, ""),
    "Right": ("ArrowRight", "ArrowRight", 39, ""),
    "PageUp": ("PageUp", "PageUp", 33, ""),
    "PageDown": ("PageDown", "PageDown", 34, ""),
}
WEB_BLOCKED_SCHEMES = (
    "chrome", "chrome-untrusted", "chrome-extension", "chrome-search",
    "devtools", "edge", "file", "javascript", "view-source", "data", "blob",
    "filesystem", "about", "ftp", "ws", "wss", "mailto", "tel", "sms",
    "intent")


def png_info(data):
    """(width, height) of a PNG, or None."""
    return struct.unpack(">II", data[16:24]) if len(data) > 24 and \
        data[:8] == b"\x89PNG\r\n\x1a\n" else None


def jpeg_info(data):
    """(width, height, SOF marker) of a JPEG, or None.  0xC0 = baseline."""
    if data[:3] != b"\xff\xd8\xff":
        return None
    i, n = 2, len(data)
    while i + 4 <= n:
        if data[i] != 0xFF:
            return None
        marker = data[i + 1]
        if marker == 0xFF:
            i += 1
            continue
        if marker == 0x01 or 0xD0 <= marker <= 0xD8:
            i += 2
            continue
        if marker in (0xD9, 0xDA):
            return None
        seg = struct.unpack(">H", data[i + 2:i + 4])[0]
        if 0xC0 <= marker <= 0xCF and marker not in (0xC4, 0xC8, 0xCC):
            if i + 9 > n:
                return None
            h, w = struct.unpack(">HH", data[i + 5:i + 9])
            return w, h, marker
        i += 2 + seg
    return None


def _playwright_version(path):
    return [int(x) for x in re.findall(r"chromium-(\d+)", path)] or [0]


def find_chrome(cfg=None):
    """Chrome/Chromium executable, or None.  config chrome_path wins."""
    path = str((cfg.get("chrome_path") if cfg else "") or "").strip()
    if path:
        path = os.path.expanduser(path)
        return path if os.path.isfile(path) else None
    cands = []
    if os.name == "nt":
        cands = [r"C:\Program Files\Google\Chrome\Application\chrome.exe",
                 r"C:\Program Files (x86)\Google\Chrome\Application"
                 r"\chrome.exe"]
        local = os.environ.get("LOCALAPPDATA")
        if local:
            cands.append(os.path.join(local, "Google", "Chrome",
                                      "Application", "chrome.exe"))
        cands += [r"C:\Program Files (x86)\Microsoft\Edge\Application"
                  r"\msedge.exe",
                  r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"]
    elif sys.platform == "darwin":
        cands = ["/Applications/Google Chrome.app/Contents/MacOS/"
                 "Google Chrome",
                 "/Applications/Chromium.app/Contents/MacOS/Chromium"]
    for c in cands:
        if os.path.isfile(c):
            return c
    for name in ("chromium", "chromium-browser", "google-chrome",
                 "google-chrome-stable", "chrome"):
        found = shutil.which(name)
        if found:
            return found
    home = os.path.expanduser("~")
    roots = [os.environ.get("PLAYWRIGHT_BROWSERS_PATH") or "",
             "/opt/pw-browsers",
             os.path.join(home, ".cache", "ms-playwright"),
             os.path.join(os.environ.get("LOCALAPPDATA") or home,
                          "ms-playwright"),
             os.path.join(home, "Library", "Caches", "ms-playwright")]
    for root in roots:
        if not root or not os.path.isdir(root):
            continue
        for pat in ("chromium-*/chrome-linux*/chrome",
                    "chromium-*/chrome-win*/chrome.exe",
                    "chromium-*/chrome-mac*/Chromium.app/Contents/MacOS/"
                    "Chromium"):
            for hit in sorted(glob.glob(os.path.join(root, pat)),
                              key=_playwright_version, reverse=True):
                if os.path.isfile(hit) and os.access(hit, os.X_OK):
                    return hit
    return None


def browser_profile_dir(cfg, window=""):
    """Dedicated Chrome profile (Chrome 136+ refuses remote debugging on
    the default one).  Relative paths are relative to relay.py.  A window
    with a sign-in of its own (iCloud) has its own profile beside it."""
    p = os.path.expanduser(str(cfg.get("browser_profile") or "").strip())
    p = os.path.join(HERE, p or "browser-profile")
    return p + "-" + window if window else p


def _as_root():
    return hasattr(os, "geteuid") and os.geteuid() == 0


def chrome_args(chrome, profile, port=0, socks_port=0, headless=True,
                mute=True):
    """Command line.  port=0: plain visible Chrome (browser-login)."""
    args = [chrome, "--user-data-dir=" + profile, "--no-first-run",
            "--no-default-browser-check"]
    if _as_root():
        args.append("--no-sandbox")         # Chrome will not start as root
    if sys.platform.startswith("linux"):
        args.append("--password-store=basic")   # same cookie key both ways
    if port:
        args += ["--remote-debugging-address=127.0.0.1",
                 "--remote-debugging-port=%d" % port,
                 # every connection goes through the relay's guard proxy,
                 # loopback included (<-loopback> drops Chrome's bypass)
                 "--proxy-server=socks5://127.0.0.1:%d" % socks_port,
                 "--proxy-bypass-list=<-loopback>",
                 # calls between browsers (WebRTC) would send UDP past the
                 # proxy; the first name of this switch is an older Chrome's,
                 # and 158 does nothing on seeing it
                 "--force-webrtc-ip-handling-policy=disable_non_proxied_udp",
                 "--webrtc-ip-handling-policy=disable_non_proxied_udp",
                 "--hide-scrollbars",
                 "--window-size=%d,%d" % WEB_DESKTOP]
        args += ["--mute-audio"] if mute else [
            "--autoplay-policy=no-user-gesture-required"]
        if headless:
            args.append("--headless=new")
        args.append("about:blank")
    return args


def free_port():
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]
    finally:
        s.close()


def devtools_info(port, timeout=1.0):
    """/json/version of a DevTools server on 127.0.0.1:port, or None.
    (http.client directly: no proxy environment variables apply.)"""
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
    try:
        conn.request("GET", "/json/version")
        r = conn.getresponse()
        body = r.read(65536)
        if r.status != 200:
            return None
        info = json.loads(body.decode("utf-8"))
        return info if isinstance(info, dict) and info.get("Browser") \
            else None
    except (OSError, ValueError, http.client.HTTPException):
        return None
    finally:
        conn.close()


def _read_marker(profile):
    try:
        with open(os.path.join(profile, PROFILE_MARKER), "r",
                  encoding="utf-8") as f:
            m = json.load(f)
        return m if isinstance(m, dict) else {}
    except (OSError, ValueError):
        return {}


def _marker_devtools(profile):
    """DevTools info of the relay's own Chrome on this profile, if that
    Chrome is still running (same browser websocket as recorded)."""
    m = _read_marker(profile)
    port, ws = m.get("port"), m.get("ws")
    if not isinstance(port, int) or not 0 < port < 65536 or not ws:
        return None
    info = devtools_info(port)
    return info if info and info.get("webSocketDebuggerUrl") == ws else None


def _chrome_pid_alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    try:
        with open("/proc/%d/cmdline" % pid, "rb") as f:
            return b"chrom" in f.read().lower()   # not a reused pid
    except OSError:
        return True


def profile_in_use(profile):
    """"relay" if the relay's headless Chrome is serving this profile,
    "busy" if some other Chrome holds it, "" if it is free."""
    if _marker_devtools(profile):
        return "relay"
    if os.name == "nt":
        lock = os.path.join(profile, "lockfile")   # held open by Chrome
        if os.path.exists(lock):
            try:
                os.close(os.open(lock, os.O_RDWR))
            except PermissionError:
                return "busy"
            except OSError:
                pass
        return ""
    try:
        target = os.readlink(os.path.join(profile, "SingletonLock"))
    except OSError:
        return ""
    host, _, pid = target.rpartition("-")
    if pid.isdigit() and host == socket.gethostname() and \
            _chrome_pid_alive(int(pid)):
        return "busy"
    return ""


def _windows_job(proc):
    """Windows: put Chrome in a job object that is killed when the relay's
    process ends, so closing the relay window never strands Chrome.
    Returns a close function, or None.  Best effort."""
    try:
        import ctypes
        from ctypes import wintypes

        class Basic(ctypes.Structure):
            _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64),
                        ("PerJobUserTimeLimit", ctypes.c_int64),
                        ("LimitFlags", wintypes.DWORD),
                        ("MinimumWorkingSetSize", ctypes.c_size_t),
                        ("MaximumWorkingSetSize", ctypes.c_size_t),
                        ("ActiveProcessLimit", wintypes.DWORD),
                        ("Affinity", ctypes.c_size_t),
                        ("PriorityClass", wintypes.DWORD),
                        ("SchedulingClass", wintypes.DWORD)]

        class Extended(ctypes.Structure):
            _fields_ = [("BasicLimitInformation", Basic),
                        ("IoInfo", ctypes.c_uint64 * 6),
                        ("ProcessMemoryLimit", ctypes.c_size_t),
                        ("JobMemoryLimit", ctypes.c_size_t),
                        ("PeakProcessMemoryUsed", ctypes.c_size_t),
                        ("PeakJobMemoryUsed", ctypes.c_size_t)]

        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.CreateJobObjectW.restype = wintypes.HANDLE
        k32.CreateJobObjectW.argtypes = (ctypes.c_void_p, wintypes.LPCWSTR)
        k32.SetInformationJobObject.argtypes = (
            wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD)
        k32.AssignProcessToJobObject.argtypes = (wintypes.HANDLE,
                                                 wintypes.HANDLE)
        k32.CloseHandle.argtypes = (wintypes.HANDLE,)
        job = k32.CreateJobObjectW(None, None)
        if not job:
            return None
        info = Extended()
        # KILL_ON_JOB_CLOSE | BREAKAWAY_OK (Chrome may spawn outside it)
        info.BasicLimitInformation.LimitFlags = 0x2000 | 0x800
        if not k32.SetInformationJobObject(job, 9, ctypes.byref(info),
                                           ctypes.sizeof(info)) or \
                not k32.AssignProcessToJobObject(
                    job, wintypes.HANDLE(int(proc._handle))):
            k32.CloseHandle(job)
            return None
        return lambda: k32.CloseHandle(job)
    except Exception:
        return None


# Without a "web_home": a few words instead of an empty white page.  Nothing is
# fetched for them.
FIRST_WORDS = (
    "<!doctype html><meta name=viewport content='width=device-width'>"
    "<title>Ready</title><style>body{margin:0;height:100vh;display:grid;"
    "place-content:center;text-align:center;background:#0d0a18;color:#f4f0ff;"
    "font:600 24px/1.5 system-ui,sans-serif}b{color:#ff4fa0}</style>"
    "<p>Press <b>&#9651;</b> to search<br>or to type an address.")


def web_home_url(cfg):
    """First page of a freshly started browser: config web_home, read the
    way the PSP's address box reads text ("" keeps the blank page)."""
    home = str(cfg.get("web_home") or "").strip()
    if not home:
        return ""
    try:
        return web_target_url(home, cfg.get("search_url"))
    except RelayError:
        return ""


def web_target_url(text, search_url=None):
    """What to load for text typed on the PSP: http(s) URLs as given,
    other schemes refused, text that looks like a URL (a dot, no spaces)
    gets https://, anything else becomes a search."""
    t = text.strip()
    if not t:
        raise RelayError("nothing to open", 400)
    url = None
    m = re.match(r"([A-Za-z][A-Za-z0-9+.-]*):", t)
    if m:
        scheme = m.group(1).lower()
        if scheme in ("http", "https"):
            url = t
        elif scheme in WEB_BLOCKED_SCHEMES or t[m.end():].startswith("//"):
            raise RelayError("blocked: %s: urls are not allowed"
                             % one_line(scheme, 20), 403)
    if url is None:
        host = re.split(r"[/?#:]", t, maxsplit=1)[0]
        if "." in t and not re.search(r"\s", t) and \
                re.fullmatch(r"[\w-]+(\.[\w-]+)+\.?", host) and \
                (re.search(r"[^\d.]", host) or
                 re.fullmatch(r"\d+\.\d+\.\d+\.\d+", host)):
            url = "https://" + t
        else:                      # "3.14" or "cheap flights": search
            tmpl = str(search_url or "")
            if "{q}" not in tmpl or urllib.parse.urlsplit(
                    tmpl).scheme not in ("http", "https"):
                tmpl = DEFAULT_SEARCH_URL
            return tmpl.replace("{q}", urllib.parse.quote_plus(t))
    try:
        u = urllib.parse.urlsplit(url)
        u.port
    except ValueError:
        raise RelayError("bad url", 400)
    if not u.hostname or u.username is not None or u.password is not None:
        raise RelayError("bad url", 400)
    return url


def ascii_url(url, limit=WEB_MAX_TEXT_FIELD):
    """Printable-ASCII form of a URL for the PSP: IDNA host, %-escapes,
    no '|' or spaces, at most limit characters."""
    try:
        u = urllib.parse.urlsplit(url)
        if u.scheme in ("http", "https") and u.hostname:
            host = u.hostname
            try:
                host = host.encode("idna").decode("ascii")
            except UnicodeError:
                host = urllib.parse.quote(host, safe="")
            if ":" in host:
                host = "[%s]" % host
            if u.port:
                host += ":%d" % u.port
            url = urllib.parse.urlunsplit((u.scheme, host, u.path, u.query,
                                           u.fragment))
    except ValueError:
        pass
    return urllib.parse.quote(url, safe="/?#[]@!$&'()*+,;=:%-._~")[:limit]


def ip_in_list(addr, entries):
    """True if addr matches one of the IPs / CIDR networks in entries."""
    try:
        ip = _ip(addr)
    except ValueError:
        return False
    for e in entries:
        try:
            net = ipaddress.ip_network(str(e).strip(), strict=False)
        except ValueError:
            continue
        if net.version == ip.version and ip in net:
            return True
    return False


def _is_own_address(addr):
    """True if addr (an ip_address) belongs to this laptop: only a local
    address can be bound."""
    fam = socket.AF_INET6 if addr.version == 6 else socket.AF_INET
    try:
        s = socket.socket(fam, socket.SOCK_STREAM)
    except OSError:
        return False
    try:
        s.bind((str(addr), 0))
        return True
    except OSError:
        return False
    finally:
        s.close()


# Here everybody can have a name of their own, so that name belongs to it.
SHARED = frozenset((
    "github.io", "gitlab.io", "itch.io", "blogspot.com", "wordpress.com",
    "neocities.org", "netlify.app", "vercel.app", "pages.dev", "workers.dev",
    "web.app", "herokuapp.com"))


def site_name(host):
    """The site a computer belongs to: dn721609.ca.archive.org ->
    archive.org, www.a.co.uk -> a.co.uk, me.github.io stays.  An address
    stays whole.  A name in other letters comes as the network knows it
    (xn--...), so that it cannot pass for another; "" is no name at all."""
    host = str(host or "").strip(".").lower()
    p = [x if x.isascii() else "xn--" + x.encode("punycode").decode("ascii")
         for x in host.split(".")]
    if "" in p:
        return ""
    if len(p) > 2 and not p[-1][0].isdigit():
        p = p[-3 if len(p[-1]) == 2 and len(p[-2]) < 4 or
              ".".join(p[-2:]) in SHARED else -2:]
    return ".".join(p)


def website(url):
    """The site an address belongs to: https://files.example.com/a ->
    example.com."""
    try:
        return site_name(urllib.parse.urlsplit(url).hostname)
    except ValueError:
        return ""


class WebGuard:
    """Where the remote browser may go: http/https on public addresses,
    plus hosts listed in web_allow_private.  Loopback ports belonging to
    the relay (HTTP, DevTools, proxy) stay closed even then."""

    def __init__(self, cfg, protected_ports):
        self.cfg = cfg
        self.protected_ports = protected_ports      # callable -> set
        self.lock = threading.Lock()
        self.cache = {}                             # host -> (expiry, ips)

    @staticmethod
    def _norm(host):
        return str(host or "").strip().strip("[]").rstrip(".").lower()

    def allowed_private(self, host):
        allow = self.cfg.get("web_allow_private") or []
        if isinstance(allow, str):
            allow = [allow]
        h = self._norm(host)
        return bool(h) and any(isinstance(a, str) and self._norm(a) == h
                               for a in allow)

    def resolve(self, host, port):
        h = self._norm(host)
        try:
            ipaddress.ip_address(h.split("%", 1)[0])
            return [h]
        except ValueError:
            pass
        now = time.time()
        with self.lock:
            hit = self.cache.get(h)
        if hit and hit[0] > now:
            ips = hit[1]
        else:
            try:
                ips = []
                for info in socket.getaddrinfo(h, port,
                                               type=socket.SOCK_STREAM):
                    if info[4][0] not in ips:
                        ips.append(info[4][0])
            except (socket.gaierror, UnicodeError, OSError):
                ips = []
            with self.lock:
                if len(self.cache) > 512:
                    self.cache.clear()
                self.cache[h] = (now + (30 if ips else 5), ips)
        if not ips:
            raise RelayError("cannot resolve host", 502)
        return ips

    def check_host(self, host, port):
        """Addresses the browser may connect to for host:port."""
        ips = self.resolve(host, port)
        allowed = self.allowed_private(host)
        protected = self.protected_ports()
        for ip in ips:
            try:
                a = _ip(ip)
            except ValueError:
                raise RelayError("blocked: bad address", 403)
            if port in protected and (a.is_loopback or a.is_unspecified or
                                      (allowed and _is_own_address(a))):
                raise RelayError("blocked: port used by the relay", 403)
            if not allowed and not is_public_ip(ip):
                raise RelayError("blocked: private or local address", 403)
        return ips

    def check_url(self, url):
        """Raise RelayError unless the browser may load url."""
        try:
            u = urllib.parse.urlsplit(url)
            port = u.port
        except ValueError:
            raise RelayError("bad url", 400)
        scheme = u.scheme.lower()
        if scheme in ("http", "https"):
            if not u.hostname:
                raise RelayError("bad url", 400)
            self.check_host(u.hostname,
                            port or (443 if scheme == "https" else 80))
        elif self.scheme_blocked(url):
            raise RelayError("blocked: %s: urls are not allowed"
                             % one_line(scheme or "?", 20), 403)

    @staticmethod
    def scheme_blocked(url):
        """Scheme-only test for a committed navigation (no DNS)."""
        scheme = url.split(":", 1)[0].lower() if ":" in url else ""
        if scheme in ("http", "https", "data", "blob", "chrome-error"):
            return False
        if scheme == "about":
            base = re.split(r"[?#]", url, maxsplit=1)[0]
            return base not in ("about:blank", "about:srcdoc")
        return True


class GuardProxy:
    """Loopback SOCKS5 proxy that Chrome must use for every connection.
    It resolves names itself, applies WebGuard and connects to the address
    it checked, so neither DNS rebinding nor a page's own requests can
    reach the LAN, loopback or the DevTools port."""

    def __init__(self, guard, on_block=None):
        self.guard = guard
        self.on_block = on_block
        self.lock = threading.Lock()
        self.conns = set()
        self.closed = False
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(128)
        self.sock.settimeout(0.5)
        self.port = self.sock.getsockname()[1]
        threading.Thread(target=self._accept, name="web-proxy",
                         daemon=True).start()

    def stop(self):
        self.closed = True
        try:
            self.sock.close()
        except OSError:
            pass
        with self.lock:
            conns = list(self.conns)
            self.conns.clear()
        for c in conns:
            try:
                c.close()
            except OSError:
                pass

    def _accept(self):
        while not self.closed:
            try:
                conn, addr = self.sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            try:
                local = _ip(addr[0]).is_loopback
            except ValueError:
                local = False
            if not local:
                conn.close()
                continue
            threading.Thread(target=self._serve, args=(conn,),
                             daemon=True).start()

    @staticmethod
    def _recv_exact(s, n):
        data = b""
        while len(data) < n:
            chunk = s.recv(n - len(data))
            if not chunk:
                raise OSError("closed")
            data += chunk
        return data

    @staticmethod
    def _reply(conn, code):
        conn.sendall(bytes((5, code, 0, 1, 0, 0, 0, 0, 0, 0)))

    def _track(self, s):
        with self.lock:
            if self.closed:
                return False
            self.conns.add(s)
            return True

    def _serve(self, conn):
        up = None
        try:
            if not self._track(conn):
                return
            conn.settimeout(30)
            ver, nmethods = self._recv_exact(conn, 2)
            methods = self._recv_exact(conn, nmethods)
            if ver != 5 or 0 not in methods:
                conn.sendall(b"\x05\xff")
                return
            conn.sendall(b"\x05\x00")
            ver, cmd, _, atyp = self._recv_exact(conn, 4)
            if atyp == 1:
                host = socket.inet_ntop(socket.AF_INET,
                                        self._recv_exact(conn, 4))
            elif atyp == 4:
                host = socket.inet_ntop(socket.AF_INET6,
                                        self._recv_exact(conn, 16))
            elif atyp == 3:
                n = self._recv_exact(conn, 1)[0]
                host = self._recv_exact(conn, n).decode("ascii")
            else:
                self._reply(conn, 8)
                return
            port = struct.unpack(">H", self._recv_exact(conn, 2))[0]
            if ver != 5 or cmd != 1:
                self._reply(conn, 7)                 # CONNECT only
                return
            try:
                ips = self.guard.check_host(host, port)
            except RelayError as e:
                self._reply(conn, 2 if e.status == 403 else 4)
                if e.status == 403 and self.on_block:
                    self.on_block(host)
                return
            for ip in ips:
                try:
                    up = socket.create_connection((ip, port), timeout=15)
                    break
                except OSError:
                    up = None
            if up is None:
                self._reply(conn, 5)
                return
            if not self._track(up):
                return
            self._reply(conn, 0)
            conn.settimeout(None)
            up.settimeout(None)
            self._pipe(conn, up)
        except (OSError, ValueError, UnicodeError, struct.error):
            pass
        finally:
            for s in (conn, up):
                if s is not None:
                    with self.lock:
                        self.conns.discard(s)
                    try:
                        s.close()
                    except OSError:
                        pass

    @staticmethod
    def _pipe(a, b):
        peer = {a: b, b: a}
        reading = [a, b]
        while reading:
            r, _, _ = select.select(reading, [], [], 3600)
            if not r:
                return                                  # idle for an hour
            for s in r:
                data = s.recv(65536)
                if data:
                    peer[s].sendall(data)
                else:                                   # half close
                    reading.remove(s)
                    try:
                        peer[s].shutdown(socket.SHUT_WR)
                    except OSError:
                        pass


# --------------------------------------------------------------------------
# Remote browser, part 3: the browser session shown on the PSP
# --------------------------------------------------------------------------

class WebBrowser:
    """One headless Chrome, started on demand, whose visible tab is
    screencast to the PSP as JPEG frames; input, navigation guard, PIN
    lock, idle shutdown and crash recovery."""

    def __init__(self, cfg, base, window="", home=""):
        self.cfg = cfg
        self.base = base
        self.window, self.home = window, home
        self.watched = 0          # live views on the PSP
        self.asleep = False       # nobody looks, the pages stand still
        self.exact = 0            # those that take only what changed
        self.muted = True         # as Chrome was started
        self.warmed = 0.0         # started ahead of time, nobody came yet
        self.catch = None         # takes finished downloads: (path, name, url)
        self.loads, self.load_seq, self.load_note = {}, 0, ""
        self.presses = {}         # website -> [last press there, files left]
        self.opening, self.direct = False, -1e9
        self.told_off, self.load_lock = ("", -1e9), threading.Lock()
        self.rest, self.sweeping = {}, False   # what nobody keeps: until when
        self.relay_port = 0
        self.lock = threading.RLock()        # Chrome lifecycle + tab stack
        self.state_lock = threading.Lock()   # idle / lock bookkeeping
        self.pin_lock = threading.Lock()     # one PIN attempt at a time
        self.cond = threading.Condition()    # latest frame
        self.log_lock = threading.Lock()
        self.guard = WebGuard(cfg, self._protected_ports)
        self.proc = self.cdp = self.proxy = self.release_job = None
        self.port = 0
        self.profile = ""
        self.pages = []           # [target id, session id]; last is shown
        self.targets = {}         # target id -> {"url", "title"}
        self.shown = None         # session being screencast
        self.mode = "mobile"
        self.ua, self.major, self.full_version = "", "0", "0"
        self.jpeg, self.seq = None, 0
        self.info_checked = 0.0
        self.stalls = 0           # CDP timeouts in a row
        self.frame_size = (WEB_W, WEB_H)
        self.device = (WEB_W, WEB_H)
        self.point = None         # (target, x, y): last tap, CSS px
        self.restore_url = ""
        self.last_url = self.last_title = ""
        now = time.time()
        self.unlocked = {}        # address that typed the PIN -> last input
        self.last_use = now
        self.bad_pins = {}        # address, "" for all without a key of their
        #                 own -> [wrong PINs, pauses so far, the last one's end]
        self.block_logged = {}
        self.jobs = queue.Queue()
        self.threads_started = False
        self.down = False

    # ---- lock, PIN and idle bookkeeping ---------------------------------

    def _minutes(self, key, default):
        try:
            return max(0.0, float(self.cfg.get(key)))
        except (TypeError, ValueError):
            return float(default)

    def is_locked(self, ip=None):
        """True until the PIN came from this address, and again after
        web_idle_lock_min minutes without input from it (0: not again until
        the relay restarts).  Without an address: nobody is let in now."""
        mins = self._minutes("web_idle_lock_min", 10)
        with self.state_lock:
            if mins > 0:
                old = time.time() - mins * 60
                self.unlocked = {a: t for a, t in self.unlocked.items()
                                 if t >= old}
            return ip not in self.unlocked if ip else not self.unlocked

    def note(self, ip=None):
        """The browser is in use; with an address: somebody there did
        something, so that address stays unlocked."""
        with self.state_lock:
            self.last_use = time.time()
            if ip in self.unlocked:
                self.unlocked[ip] = self.last_use

    def used(self, ip, ago):
        """A view of this address is open, its last button was `ago` seconds
        ago.  True when the PIN is needed again."""
        with self.state_lock:
            if ip in self.unlocked:
                self.unlocked[ip] = max(self.unlocked[ip], time.time() - ago)
        return self.is_locked(ip)

    def unlock(self, pin, ip, own=False):
        """After a few wrong PINs a pause, and each one is twice as long as
        the one before.  It counts for each address, and once more for all
        together that only know the shared key: those can change their
        address.  own: this device showed a key of its own."""
        with self.pin_lock:
            now = time.monotonic()
            if len(self.bad_pins) > 300:
                self.bad_pins = {a: b for a, b in self.bad_pins.items()
                                 if b[2] > now or not a}
            rows = [(self.bad_pins.setdefault(a, [0, 0, 0.0]), tries)
                    for a, tries in ((ip, WEB_PIN_TRIES),
                                     ("", WEB_PIN_SHARED))[:1 if own else 2]]
            wait = max(row[2] for row, _ in rows) - now
            if wait > 0:
                wait = int(wait / 60) + 1
                raise RelayError("too many wrong PINs; wait %d minute%s" % (
                    wait, "" if wait == 1 else "s"), 429)
            want = str(self.cfg.get("web_pin") or "")
            given = re.sub(r"\s", "", pin)
            if not want or not hmac.compare_digest(
                    given.encode("utf-8", "ignore"), want.encode("utf-8")):
                time.sleep(1.0)
                for row, tries in rows:
                    row[0] += 1
                    if row[0] >= tries:
                        row[:] = 0, row[1] + 1, time.monotonic() + min(
                            WEB_PIN_LONGEST, WEB_PIN_PAUSE << min(row[1], 20))
                raise RelayError("bad pin", 403)
            for row, _ in rows:
                row[:] = 0, 0, 0.0
        with self.state_lock:
            self.unlocked[ip] = self.last_use = time.time()

    def reap(self):
        """Stop Chrome after web_idle_stop_min idle; tidy up after a crash."""
        if self.proc is None:
            return
        stop_min = self._minutes("web_idle_stop_min", 20)
        with self.state_lock:
            idle = time.time() - self.last_use
        if stop_min > 0 and idle > stop_min * 60 or \
                self.warmed and time.time() - self.warmed > WEB_WARM_KEEP:
            self.stop("idle")
            return
        if idle > WEB_REST:
            self._rest()
        with self.lock:
            if self.proc is not None and self.proc.poll() is not None:
                self._remember()
                self._teardown()
                crashed = True
            else:
                crashed = False
        if crashed:
            self._log_line("browser crashed")

    # ---- Chrome lifecycle -----------------------------------------------

    def _protected_ports(self):
        ports = {self.relay_port, self.port}
        proxy = self.proxy
        if proxy is not None:
            ports.add(proxy.port)
        ports.discard(0)
        return ports

    def running(self):
        p = self.proc
        return p is not None and p.poll() is None and self.cdp is not None \
            and self.cdp.alive and bool(self.pages)

    def ensure(self):
        """Start Chrome if needed (first use, idle stop, crash)."""
        with self.lock:
            if self.down:                 # or it would stay behind alone
                raise RelayError("the relay is closing", 503)
            if self.running():
                if self.asleep:
                    try:
                        self._show()
                    except CDPError:
                        pass                 # the next look tries it again
                return
            if self.proc is not None or self.cdp is not None:
                self._remember()          # crashed: reopen where we were
                self._teardown()
                self._log_line("browser restart after crash")
            self._start()

    def _rest(self):
        """Nobody looks: the pages stand still, and what they play pauses.
        Advertisements would else keep the processor busy until Chrome is
        stopped.  `_show` wakes the one on top."""
        with self.lock:
            if self.asleep or self.watched or not self.running():
                return
            self.asleep = True
            for _, sid in self.pages:
                self._quiet_call(sid, "Page.stopScreencast")
                self._quiet_call(sid, "Emulation.setFocusEmulationEnabled",
                                 enabled=False)
                self._quiet_call(sid, "Page.setWebLifecycleState",
                                 state="frozen")

    def _quiet_call(self, sid, method, **params):
        try:
            self.cdp.call(method, params, session=sid, timeout=5)
        except CDPError:
            pass

    def warm(self):
        """The PSP is here: Chrome starts now, so WEB opens at once.  It ends
        again when nobody came within WEB_WARM_KEEP seconds."""
        with self.state_lock:
            if self.warmed or self.running():
                return
            self.warmed = self.last_use = time.time()

        def start():
            try:
                self.ensure()
            except RelayError:
                self.warmed = 0.0
        threading.Thread(target=start, name="web-warm", daemon=True).start()

    def stop(self, reason=""):
        self.warmed = 0.0
        with self.lock:
            if self.proc is None and self.cdp is None:
                return
            self._remember()
            self._teardown()
        self._log_line("browser stop %s" % reason)

    def shutdown(self):
        self.down = True
        self.stop("relay exit")
        self.jobs.put(None)

    def _threads(self):
        if self.threads_started:
            return
        self.threads_started = True
        threading.Thread(target=self._job_loop, name="web-jobs",
                         daemon=True).start()
        threading.Thread(target=self._reaper, name="web-reaper",
                         daemon=True).start()

    def _reaper(self):
        while not self.down:
            time.sleep(5)
            try:
                self.reap()
            except Exception as e:
                sys.stderr.write("browser reaper error: %s\n"
                                 % type(e).__name__)

    def _job_loop(self):
        while True:
            job = self.jobs.get()
            if job is None:
                return
            cdp, fn, args = job
            if cdp is not self.cdp or not cdp.alive:
                continue
            try:
                fn(cdp, *args)
            except (CDPError, RelayError, OSError, KeyError, TypeError,
                    ValueError):
                pass
            except Exception as e:
                sys.stderr.write("browser job error: %s\n"
                                 % type(e).__name__)

    def _start(self):
        configured = str(self.cfg.get("chrome_path") or "").strip()
        chrome = find_chrome(self.cfg)
        if not chrome:
            raise RelayError(
                "chrome_path in config.json not found" if configured else
                "no Chrome on the laptop: install it or set chrome_path",
                503)
        profile = browser_profile_dir(self.cfg, self.window)
        try:
            own_folder(profile)
        except OSError:
            raise RelayError("cannot create the browser profile folder", 500)
        self._close_leftover(profile)
        if profile_in_use(profile):
            raise RelayError("browser profile in use: close the "
                             "browser-login window", 409)
        self._threads()
        self.profile = profile
        self.proxy = GuardProxy(self.guard, self._log_block)
        self.port = free_port()
        self.muted = not (self.watched or self.warmed)
        args = chrome_args(chrome, profile, self.port, self.proxy.port,
                           bool(self.cfg.get("browser_headless")),
                           self.muted)
        kw = {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL,
              "stderr": subprocess.DEVNULL}
        if os.name == "nt":
            kw["creationflags"] = getattr(subprocess,
                                          "CREATE_NEW_PROCESS_GROUP", 0)
        else:
            kw["start_new_session"] = True   # Ctrl+C: we close it cleanly
        try:
            self.proc = subprocess.Popen(args, **kw)
        except OSError:
            self._teardown()
            raise RelayError("could not start Chrome", 503)
        if os.name == "nt":
            self.release_job = _windows_job(self.proc)
        try:
            info = self._wait_devtools(30)
            ws = info["webSocketDebuggerUrl"]
            self._write_marker({"pid": self.proc.pid, "port": self.port,
                                "ws": ws, "relay_pid": os.getpid()})
            self.cdp = CDP(ws, self._on_event)
            self._setup()
        except RelayError:
            self._teardown()
            raise
        except (CDPError, WebSocketClosed, OSError, KeyError, ValueError,
                TypeError, IndexError):
            self._teardown()
            raise RelayError("Chrome started but could not be controlled",
                             503)
        self._log_line("browser start")

    def _wait_devtools(self, timeout):
        prefix = "ws://127.0.0.1:%d/devtools/browser/" % self.port
        deadline = time.time() + timeout
        while time.time() < deadline:
            if self.proc.poll() is not None:
                raise RelayError("Chrome exited at start (profile in use?)",
                                 503)
            info = devtools_info(self.port, 0.5)
            if info and str(info.get("webSocketDebuggerUrl",
                                     "")).startswith(prefix):
                return info
            time.sleep(0.1)
        raise RelayError("Chrome did not start in time", 503)

    def _setup(self):
        c = self.cdp.call
        ver = c("Browser.getVersion")
        self.full_version = str(ver.get("product") or "").split("/", 1)[-1] \
            or "0"
        self.major = self.full_version.split(".", 1)[0] or "0"
        self.ua = str(ver.get("userAgent") or "").replace("HeadlessChrome/",
                                                          "Chrome/")
        self.loads = {}
        keep = {"behavior": "deny", "eventsEnabled": True}
        if self.catch is not None and self.cfg.get("web_downloads") is True:
            keep = {"behavior": "allowAndName", "eventsEnabled": True,
                    "downloadPath": os.path.join(self.base, "cache", "new")}
            os.makedirs(keep["downloadPath"], exist_ok=True)
            for left in os.listdir(keep["downloadPath"]):
                self._drop(left)           # from a Chrome that ended early
        try:
            c("Browser.setDownloadBehavior", keep)
        except CDPError:
            pass
        c("Target.setDiscoverTargets", {"discover": True})
        tabs = [t for t in c("Target.getTargets").get("targetInfos", [])
                if t.get("type") == "page"]
        for t in tabs:
            self.targets[t["targetId"]] = self._target(t)
        tid = tabs[0]["targetId"] if tabs else \
            c("Target.createTarget", {"url": "about:blank"})["targetId"]
        self.pages = [[tid, self._attach(self.cdp, tid)]]
        self._show()
        url = self.restore_url or self.home or web_home_url(self.cfg)
        self.restore_url = ""
        try:
            if url:
                self.guard.check_url(url)
                c("Page.navigate", {"url": url}, session=self.pages[-1][1],
                  timeout=20)
            else:
                page = {"session": self.pages[-1][1]}
                c("Page.setDocumentContent", {
                    "frameId": c("Page.getFrameTree", **page)["frameTree"][
                        "frame"]["id"], "html": FIRST_WORDS}, **page)
        except (RelayError, CDPError, KeyError):
            pass

    def _write_marker(self, data):
        try:
            with open(os.path.join(self.profile, PROFILE_MARKER), "w",
                      encoding="utf-8") as f:
                json.dump(data, f)
        except OSError:
            pass

    def _close_leftover(self, profile):
        """A Chrome left running by a relay that died without cleaning up
        still serves this profile: close it through its own DevTools."""
        info = _marker_devtools(profile)
        if not info:
            return
        port = _read_marker(profile).get("port")
        try:
            cdp = CDP(info["webSocketDebuggerUrl"], lambda *a: None)
            try:
                cdp.call("Browser.close", timeout=5)
            except CDPError:
                pass
            cdp.close()
        except (OSError, WebSocketClosed, KeyError, ValueError):
            return
        deadline = time.time() + 10
        while time.time() < deadline and devtools_info(port, 0.3):
            time.sleep(0.2)
        self._log_line("browser closed a leftover instance")

    def _teardown(self):
        cdp, proc, proxy = self.cdp, self.proc, self.proxy
        release = self.release_job
        self.cdp = self.proc = self.proxy = self.release_job = None
        self.pages, self.asleep = [], False
        self.targets = {}
        with self.cond:
            self.shown = None
            self.jpeg = None          # old picture: wait for the new Chrome
        if cdp is not None:
            if cdp.alive and proc is not None and proc.poll() is None:
                try:
                    cdp.call("Browser.close", timeout=5)  # saves cookies
                except CDPError:
                    pass
            cdp.close()
        if proc is not None:
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    try:
                        proc.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        pass
        if release is not None:
            release()
        if proxy is not None:
            proxy.stop()
        if self.profile and \
                _read_marker(self.profile).get("relay_pid") == os.getpid():
            try:
                os.remove(os.path.join(self.profile, PROFILE_MARKER))
            except OSError:
                pass
        self.port = 0

    def _remember(self):
        url = self._shown_info()[0]
        if url.startswith(("http://", "https://")):
            self.restore_url = url

    # ---- tabs ------------------------------------------------------------

    def _viewport(self):
        return (WEB_W, WEB_H) if self.mode == "mobile" else WEB_DESKTOP

    def _quality(self):
        if self.watched:                 # made small again for the Wi-Fi
            return 88
        try:
            return max(10, min(95, int(self.cfg.get("web_jpeg_quality"))))
        except (TypeError, ValueError):
            return 55

    def _ua_meta(self, mobile):
        brands = [{"brand": "Chromium", "version": self.major},
                  {"brand": "Google Chrome", "version": self.major},
                  {"brand": "Not.A/Brand", "version": "99"}]
        full = [{"brand": b["brand"], "version":
                 "99.0.0.0" if b["version"] == "99" else self.full_version}
                for b in brands]
        meta = {"brands": brands, "fullVersionList": full,
                "fullVersion": self.full_version, "architecture": "",
                "model": "", "mobile": mobile}
        if mobile:
            meta.update(platform="Android", platformVersion="10.0.0",
                        model="K")
        elif os.name == "nt":
            meta.update(platform="Windows", platformVersion="15.0.0",
                        architecture="x86", bitness="64")
        elif sys.platform == "darwin":
            meta.update(platform="macOS", platformVersion="14.0.0",
                        architecture="arm")
        else:
            meta.update(platform="Linux", platformVersion="",
                        architecture="x86", bitness="64")
        return meta

    def _emulate(self, cdp, sid):
        """mobile: 480x272 CSS px, phone UA, touch; desktop: 960x544."""
        w, h = self._viewport()
        mobile = self.mode == "mobile"
        cdp.call("Emulation.setDeviceMetricsOverride", {
            "width": w, "height": h, "deviceScaleFactor": 1,
            "mobile": mobile, "screenWidth": w, "screenHeight": h},
            session=sid)
        cdp.call("Emulation.setTouchEmulationEnabled",
                 {"enabled": mobile, "maxTouchPoints": 1} if mobile
                 else {"enabled": False}, session=sid)
        ua = {"userAgent": MOBILE_UA % self.major if mobile else self.ua,
              "userAgentMetadata": self._ua_meta(mobile)}
        if mobile:
            ua["platform"] = "Linux armv8l"
        cdp.call("Emulation.setUserAgentOverride", ua, session=sid)

    def _attach(self, cdp, tid):
        sid = cdp.call("Target.attachToTarget",
                       {"targetId": tid, "flatten": True})["sessionId"]
        cdp.call("Page.enable", session=sid)
        for method, params in (
                ("Inspector.enable", None),
                ("Page.setInterceptFileChooserDialog",   # no laptop files
                 {"enabled": True, "cancel": True}),
                ("Emulation.setFocusEmulationEnabled", {"enabled": True})):
            try:
                cdp.call(method, params, session=sid)
            except CDPError:
                pass
        # Every document load (top frame, iframes, redirects) pauses here
        # until the guard has looked at its URL.
        cdp.call("Fetch.enable", {"patterns": [{
            "urlPattern": "*", "resourceType": "Document",
            "requestStage": "Request"}]}, session=sid)
        self._emulate(cdp, sid)
        return sid

    def _show(self):
        """Screencast the top tab of the stack (caller holds self.lock)."""
        tid, sid = self.pages[-1]
        for _, other in self.pages:        # the shown one too: Chrome
            self._quiet_call(other, "Page.stopScreencast")   # refuses a
            self._quiet_call(                                # second start
                other, "Emulation.setFocusEmulationEnabled", enabled=False)
        self._quiet_call(sid, "Page.bringToFront")
        self._quiet_call(sid, "Page.setWebLifecycleState", state="active")
        self._quiet_call(sid, "Emulation.setFocusEmulationEnabled",
                         enabled=True)     # after a rest nothing else makes
        with self.cond:                    # it visible
            self.shown = sid
            self.device = self._viewport()
        self.cdp.call("Page.startScreencast", dict(
            {"format": "png"} if self.exact else
            {"format": "jpeg", "quality": self._quality()},
            maxWidth=WEB_W, maxHeight=WEB_H, everyNthFrame=1),
            session=sid)
        self.asleep = False

    def _adopt(self, cdp, tid):
        """A page opened a new tab or popup: show it on top."""
        with self.lock:
            if cdp is not self.cdp or not self.pages or \
                    any(p[0] == tid for p in self.pages) or \
                    tid not in self.targets:
                return
            self.pages.append([tid, self._attach(cdp, tid)])
            while len(self.pages) > WEB_MAX_PAGES:
                old = self.pages.pop(0)[0]
                try:
                    cdp.call("Target.closeTarget", {"targetId": old},
                             timeout=5)
                except CDPError:
                    pass
            self.point = None
            self._show()

    def _gone(self, cdp, tid):
        """A tab closed: show the one below it (or a fresh blank tab)."""
        with self.lock:
            if cdp is not self.cdp or \
                    not any(p[0] == tid for p in self.pages):
                return
            top = self.pages[-1][0] == tid
            self.pages = [p for p in self.pages if p[0] != tid]
            if not self.pages:
                new = cdp.call("Target.createTarget",
                               {"url": "about:blank"})["targetId"]
                self.targets.setdefault(new, {"url": "about:blank",
                                              "title": ""})
                self.pages = [[new, self._attach(cdp, new)]]
                top = True
            if top:
                self.point = None
                self._show()

    def _crashed(self, cdp, tid, session):
        with self.lock:
            if cdp is not self.cdp or not self.pages:
                return
            top_tid, top_sid = self.pages[-1]
            if (tid and tid != top_tid) or (not tid and session != top_sid):
                return
            try:
                cdp.call("Page.reload", session=top_sid, timeout=10)
            except CDPError:
                pass
            self._show()

    def _go_blank(self, cdp, session):
        cdp.call("Page.navigate", {"url": "about:blank"}, session=session,
                 timeout=10)

    # ---- CDP events (reader thread: keep these quick) -------------------

    def _on_event(self, cdp, method, params, session):
        if method == "Page.screencastFrame":
            try:
                cdp.call("Page.screencastFrameAck",
                         {"sessionId": params.get("sessionId")},
                         session=session, wait=False)
            except CDPError:
                pass
            self._on_frame(params, session)
        elif method == "Fetch.requestPaused":
            threading.Thread(target=self._guard_request,
                             args=(cdp, session, params),
                             daemon=True).start()
        elif method == "Page.javascriptDialogOpening":
            # alerts / leave-page: accept; confirm / prompt: cancel (the
            # PSP never sees the question, so never say yes to it)
            try:
                cdp.call("Page.handleJavaScriptDialog", {
                    "accept": params.get("type") in ("alert",
                                                     "beforeunload")},
                    session=session, wait=False)
            except CDPError:
                pass
        elif method == "Page.frameNavigated":
            frame = params.get("frame") or {}
            if not frame.get("parentId"):
                url = str(frame.get("url") or "")
                if self.guard.scheme_blocked(url):
                    self.web_log("blocked", url)
                    self.jobs.put((cdp, self._go_blank, (session,)))
                elif url.startswith(("http://", "https://")):
                    self.web_log("nav", url)
        elif method in ("Target.targetCreated", "Target.targetInfoChanged"):
            info = params.get("targetInfo") or {}
            tid = info.get("targetId")
            if info.get("type") == "page" and tid:
                new = self._target(info)
                old = self.targets.get(tid)
                self.targets[tid] = new
                if method == "Target.targetCreated":
                    self.jobs.put((cdp, self._adopt, (tid,)))
                elif new != old:
                    self._republish(tid)
        elif method == "Target.targetDestroyed":
            tid = params.get("targetId")
            self.targets.pop(tid, None)
            self.jobs.put((cdp, self._gone, (tid,)))
        elif method in ("Target.targetCrashed", "Inspector.targetCrashed"):
            self.jobs.put((cdp, self._crashed,
                           (params.get("targetId"), session)))
        elif method == "Browser.downloadWillBegin" and \
                self.cfg.get("web_downloads") is not True:
            self._no_loads(cdp, params)
        elif method == "Browser.downloadWillBegin":
            guid = params.get("guid")
            self.loads[guid] = {
                "name": str(params.get("suggestedFilename") or "file"),
                "url": str(params.get("url") or ""), "said": -1,
                "ok": None, "judged": threading.Event()}
            threading.Thread(target=self._judge, daemon=True, args=(
                cdp, guid, str(params.get("frameId") or ""))).start()
        elif method == "Browser.downloadProgress":
            self._on_load(cdp, params)

    def _republish(self, tid):
        """Title or URL of the shown tab changed without a repaint: hand
        the same picture out again under a new seq so /web/frame callers
        see the new X-AE-Title / X-AE-Url."""
        pages = self.pages
        if not pages or pages[-1][0] != tid:
            return
        with self.cond:
            if self.jpeg is not None:
                self.seq += 1
                self.cond.notify_all()

    def _on_frame(self, params, session):
        try:
            data = base64.b64decode(params.get("data") or "")
        except (ValueError, TypeError):
            return
        info = jpeg_info(data) or png_info(data)
        if not info or info[0] > WEB_W or info[1] > WEB_H:
            return
        meta = params.get("metadata") or {}
        with self.cond:
            if session != self.shown:
                return
            self.jpeg = data
            self.frame_size = (info[0], info[1])
            try:
                dw = float(meta.get("deviceWidth") or 0)
                dh = float(meta.get("deviceHeight") or 0)
                if dw > 0 and dh > 0:
                    self.device = (dw, dh)
            except (TypeError, ValueError):
                pass
            self.seq += 1
            self.cond.notify_all()

    def _guard_request(self, cdp, session, params):
        rid = params.get("requestId")
        url = str((params.get("request") or {}).get("url") or "")
        reason = None
        try:
            self.guard.check_url(url)
        except RelayError as e:
            reason = "NameNotResolved" if e.status == 502 else \
                "BlockedByClient"
            if e.status != 502:
                self.web_log("blocked", url)
        except Exception:
            reason = "BlockedByClient"                   # fail closed
        try:
            if reason:
                cdp.call("Fetch.failRequest", {"requestId": rid,
                                               "errorReason": reason},
                         session=session, wait=False)
            else:
                cdp.call("Fetch.continueRequest", {"requestId": rid},
                         session=session, wait=False)
        except CDPError:
            pass

    # ---- downloads: straight to where they belong ------------------------

    @staticmethod
    def _target(info):
        return {"url": str(info.get("url") or ""),
                "title": str(info.get("title") or ""),
                "opener": str(info.get("openerId") or "")}

    def pressed(self):
        """Somebody at the PSP pressed something on the page that is shown."""
        pages = self.pages
        site = website((self.targets.get(pages[-1][0]) or {}).get("url")
                       or "") if pages else ""
        if site:
            if len(self.presses) > 50:
                self.presses.clear()
            self.presses[site] = [time.monotonic(), WEB_MAX_LOADS]

    def _unwanted(self, frame):
        """"" when the PSP wanted this download: it pressed something on the
        website that starts it a moment ago (also for a page that opened a new
        tab for it), or it opened the file's own address.  Else why not."""
        now = time.monotonic()
        tid = frame if frame in self.targets else next(
            (p[0] for p in reversed(self.pages) if p[0] in self.targets), "")
        for _ in range(4):
            t = self.targets.get(tid)
            if t is None:
                break
            press = self.presses.get(website(t["url"]))   # "": a blank tab
            if press and now - press[0] < WEB_PRESSED:
                with self.load_lock:
                    press[1] -= 1
                    return "" if press[1] >= 0 else \
                        "only %d files for one press" % WEB_MAX_LOADS
            tid = t["opener"]
        while self.opening and time.monotonic() - now < 25:
            time.sleep(0.05)               # Chrome says it with its answer
        with self.load_lock:
            if time.monotonic() - self.direct < 5:
                self.direct = -1e9         # for one file
                return ""
        return "the page did that by itself. Press its link"

    def _no_loads(self, cdp, params):
        """The owner has not switched downloads on."""
        now = time.monotonic()
        if now - self.told_off[1] > 5:
            self.told_off = "off", now
            self._load("", "failed", "downloads are switched off on the PC")
        try:
            cdp.call("Browser.cancelDownload", {"guid": params.get("guid")},
                     wait=False)
        except CDPError:
            pass

    def _judge(self, cdp, guid, frame):
        """A download begins: may it go on?"""
        load = self.loads.get(guid)
        if load is None:
            return
        why = self._unwanted(frame)
        with self.load_lock:
            if not why and WEB_MAX_LOADS <= sum(
                    1 for d in list(self.loads.values()) if d["ok"]):
                why = "only %d downloads at a time" % WEB_MAX_LOADS
            if not why and self._full(0):
                why = "no room left on the Toughbook"
            load["ok"] = not why
        if why:
            self._refuse(cdp, guid, why)
        else:
            self._load(guid, "loading", max(0, load["said"]))
        load["judged"].set()

    def _full(self, more):
        try:
            return shutil.disk_usage(self.base).free - more < WEB_KEEP_FREE
        except OSError:
            return False

    def _refuse(self, cdp, guid, why):
        load = self.loads.get(guid)
        if load is None:
            return
        load["ok"], now = False, time.monotonic()
        if why != self.told_off[0] or now - self.told_off[1] > 5:
            self.told_off = why, now       # not again for each of a hundred
            self._load(guid, "failed", why)
            self.web_log("not downloaded", load["url"])
        self.loads.pop(guid, None)         # its end drops what is there of it
        try:
            cdp.call("Browser.cancelDownload", {"guid": guid}, wait=False)
        except CDPError:
            pass

    def _drop(self, guid):
        """Nobody keeps this download.  Its file can appear after Chrome has
        told its end, and on Windows it can be held open for a while: one
        thread looks after all of them, for a minute."""
        with self.load_lock:
            self.rest[os.path.basename(str(guid)).split(".")[0]] = \
                time.monotonic() + 60
            if self.sweeping:
                return
            self.sweeping = True
        threading.Thread(target=self._sweep, daemon=True).start()

    def _sweep(self):
        new = os.path.join(self.base, "cache", "new")
        while True:
            with self.load_lock:
                now = time.monotonic()
                rest = self.rest = {} if self.down else {
                    n: end for n, end in self.rest.items() if end > now}
                self.sweeping = bool(rest)
            if not rest:
                return
            try:
                names = os.listdir(new)
            except OSError:
                names = []
            for name in names:
                if name.split(".")[0] in rest:
                    try:
                        os.remove(os.path.join(new, name))
                    except OSError:
                        pass
            time.sleep(0.2)

    def _load(self, guid, what, *more):
        name = self.loads.get(guid, {}).get("name", "")
        self.load_seq += 1
        self.load_note = "|".join([str(self.load_seq), what] + [
            one_line(str(v), 60).replace("|", " ") for v in more + (name,)])

    def _on_load(self, cdp, params):
        guid, load = params.get("guid"), self.loads.get(params.get("guid"))
        state, got = params.get("state"), params.get("receivedBytes") or 0
        if load is None:
            if state != "inProgress":      # refused
                self._drop(guid)
            return
        total = params.get("totalBytes") or 0
        if state == "inProgress":
            film = live is not None and os.path.splitext(
                load["name"])[1].lower() in live.FILMS
            if max(got, total) > (WEB_MAX_LOAD if film else WEB_MAX_FILE):
                self._refuse(cdp, guid, "too large")
                return
            if self._full(max(0, total - got)):
                self._refuse(cdp, guid, "no room left on the Toughbook")
                return
            now = int(got * 100 / total) if total else 0
            if now >= load["said"] + 5:
                load["said"] = now
                if load["ok"]:
                    self._load(guid, "loading", now)
            return
        path = os.path.join(self.base, "cache", "new", os.path.basename(
            str(guid)))
        if state != "completed":
            self._load(guid, "failed", "the site stopped it")
            self.loads.pop(guid, None)
            return
        threading.Thread(target=self._keep_load, args=(guid, path, load),
                         daemon=True).start()

    def _keep_load(self, guid, path, load):
        load["judged"].wait(30)
        try:
            if load["ok"]:
                self._load(guid, "loading", 100)
                self._load(guid, *self.catch(path, load["name"], load["url"]))
        except RelayError as e:
            self._load(guid, "failed", str(e))
        except Exception as e:
            sys.stderr.write("download error: %s\n" % type(e).__name__)
            self._load(guid, "failed", "could not be kept")
        finally:
            self.loads.pop(guid, None)
            self._drop(guid)

    # ---- the live link (novid_live.WebSource) ----------------------------

    def live(self, on):
        """A PSP looks and listens (or leaves)."""
        with self.lock:
            self.watched = max(0, self.watched + (1 if on else -1))
            self.warmed = 0.0 if on else self.warmed
            if not self.running():
                return
            if on and self.muted:          # Chrome was started without sound
                self._remember()
                self._teardown()
            elif self.watched < 2 and self.pages:
                try:
                    self._show()           # finer or smaller pictures
                except CDPError:
                    pass                   # ensure() mends it

    def live_exact(self, on):
        """A PSP takes only what changed: pictures without any loss."""
        with self.lock:
            self.exact = max(0, self.exact + (1 if on else -1))
            if self.running() and self.pages and self.exact == bool(on):
                try:
                    self._show()
                except CDPError:
                    pass

    def live_frame(self, since, wait):
        with self.cond:
            if self.jpeg is None or self.seq == since:
                self.cond.wait(wait)
            if self.jpeg is None or self.seq == since:
                return None
            return self.jpeg, self.seq

    def live_info(self):
        self.note()
        self._refresh_info()
        url, title = self._shown_info()
        return ascii_url(url), one_line(title, WEB_MAX_TEXT_FIELD), self.mode

    def live_eval(self, script, hand=False):
        """The value of a small script in the shown page, None if it does
        not answer.  hand: as if the owner had clicked."""
        cdp, pages = self.cdp, self.pages
        if cdp is None or not pages:
            return None
        try:
            got = cdp.call("Runtime.evaluate", {
                "expression": script, "returnByValue": True,
                "awaitPromise": True, "userGesture": hand},
                session=pages[-1][1], timeout=3)
        except CDPError:
            return None
        return (got.get("result") or {}).get("value")

    def live_got(self):
        return self.load_note

    # ---- what the endpoints call ----------------------------------------

    def _page(self):
        self.ensure()
        with self.lock:
            if not self.pages or self.cdp is None:
                raise RelayError("browser not ready; try again", 503)
            tid, sid = self.pages[-1]
            return self.cdp, tid, sid

    def _send(self, cdp, sid, method, params=None, timeout=15):
        try:
            res = cdp.call(method, params, session=sid, timeout=timeout)
            self.stalls = 0
            return res
        except CDPTimeout:
            # a hung Chrome: after 3 timeouts in a row, restart it
            self.stalls += 1
            if self.stalls >= 3:
                self.stalls = 0
                threading.Thread(target=self.stop, args=("unresponsive",),
                                 daemon=True).start()
            raise RelayError("browser did not respond; try again", 502)
        except CDPError:
            raise RelayError("browser did not respond; try again", 502)

    def _shown_info(self):
        pages = self.pages
        if pages:
            info = self.targets.get(pages[-1][0])
            if info:
                self.last_url, self.last_title = info["url"], info["title"]
        return self.last_url, self.last_title

    def _css(self, x, y):
        """Frame-image pixel -> viewport CSS pixel (centre of the pixel)."""
        with self.cond:
            fw, fh = self.frame_size
            dw, dh = self.device
        cx = (x + 0.5) * dw / float(fw or WEB_W)
        cy = (y + 0.5) * dh / float(fh or WEB_H)
        return min(max(cx, 0.0), dw - 1.0), min(max(cy, 0.0), dh - 1.0)

    def _refresh_info(self):
        """Chrome sends no event when only document.title changes, so ask
        for the shown tab's title and URL (at most every 0.4 s)."""
        now = time.time()
        if now - self.info_checked < 0.4:
            return
        self.info_checked = now
        cdp, pages = self.cdp, self.pages
        if cdp is None or not pages:
            return
        tid = pages[-1][0]
        try:
            info = cdp.call("Target.getTargetInfo", {"targetId": tid},
                            timeout=3)["targetInfo"]
        except (CDPError, KeyError, TypeError):
            return
        new = self._target(info)
        if tid in self.targets and self.targets[tid] != new:
            self.targets[tid] = new
            self._republish(tid)

    def frame(self, since, wait=WEB_FRAME_WAIT):
        """(jpeg, seq, url, title) as soon as there is a frame other than
        `since` (newer, or since is from an earlier relay run); None if
        none arrives within `wait` seconds."""
        self.note()
        self.ensure()
        deadline = time.time() + wait
        while True:
            self._refresh_info()
            with self.cond:
                if self.jpeg is not None and self.seq != since:
                    data, seq = self.jpeg, self.seq
                    break
                left = deadline - time.time()
                if left <= 0:
                    return None
                self.cond.wait(min(left, 0.45))
        url, title = self._shown_info()
        if live is not None and png_info(data):     # another PSP looks at
            from PIL import Image                   # this page by the link
            data = live.psp_jpeg(Image.open(io.BytesIO(data)), 55)
        return data, seq, url, title

    def open(self, text):
        url = web_target_url(text, self.cfg.get("search_url"))
        self.note()
        try:
            self.guard.check_url(url)
        except RelayError as e:
            if e.status == 403:
                self.web_log("blocked", url)
            raise
        cdp, tid, sid = self._page()
        self.opening = True
        try:
            res = cdp.call("Page.navigate", {"url": url}, session=sid,
                           timeout=20)
            if res.get("isDownload"):
                self.direct = time.monotonic()     # the address is a file
        except CDPError:
            if not cdp.alive:
                raise RelayError("browser stopped; try again", 502)
            res = {}           # slow site: it keeps loading in the frames
        finally:
            self.opening = False
        if "BLOCKED_BY_CLIENT" in str(res.get("errorText") or ""):
            raise RelayError("blocked: private or local address", 403)
        self.point = None
        return ascii_url(url)

    def click(self, x, y):
        self.note()
        cdp, tid, sid = self._page()
        self.pressed()
        cx, cy = self._css(x, y)
        self.point = (tid, cx, cy)
        if self.mode == "mobile":
            pt = [{"x": cx, "y": cy, "radiusX": 1, "radiusY": 1,
                   "force": 1, "id": 0}]
            self._send(cdp, sid, "Input.dispatchTouchEvent",
                       {"type": "touchStart", "touchPoints": pt})
            self._send(cdp, sid, "Input.dispatchTouchEvent",
                       {"type": "touchEnd", "touchPoints": []})
        else:
            ev = {"x": cx, "y": cy, "button": "left", "clickCount": 1}
            self._send(cdp, sid, "Input.dispatchMouseEvent",
                       dict(ev, type="mouseMoved", button="none",
                            clickCount=0))
            self._send(cdp, sid, "Input.dispatchMouseEvent",
                       dict(ev, type="mousePressed", buttons=1))
            self._send(cdp, sid, "Input.dispatchMouseEvent",
                       dict(ev, type="mouseReleased", buttons=0))

    def scroll(self, dy):
        self.note()
        cdp, tid, sid = self._page()
        with self.cond:
            fh = self.frame_size[1] or WEB_H
            dw, dh = self.device
        p = self.point
        x, y = (p[1], p[2]) if p and p[0] == tid else (dw / 2.0, dh / 2.0)
        self._send(cdp, sid, "Input.dispatchMouseEvent", {
            "type": "mouseWheel", "x": x, "y": y, "deltaX": 0,
            "deltaY": dy * dh / float(fh)})

    def type_text(self, text):
        self.note()
        cdp, tid, sid = self._page()
        if text:
            self._send(cdp, sid, "Input.insertText", {"text": text})

    def key(self, name):
        canon = {k.lower(): k for k in WEB_KEYS}.get(str(name).lower())
        if canon is None:
            raise RelayError("unknown key", 400)
        self.note()
        cdp, tid, sid = self._page()
        self.pressed()
        key, code, vk, text = WEB_KEYS[canon]
        ev = {"key": key, "code": code, "windowsVirtualKeyCode": vk,
              "nativeVirtualKeyCode": vk}
        down = dict(ev, type="keyDown" if text else "rawKeyDown")
        if text:
            down.update(text=text, unmodifiedText=text)
        self._send(cdp, sid, "Input.dispatchKeyEvent", down)
        self._send(cdp, sid, "Input.dispatchKeyEvent", dict(ev, type="keyUp"))

    def history(self, step):
        self.note()
        cdp, tid, sid = self._page()
        h = self._send(cdp, sid, "Page.getNavigationHistory")
        entries = h.get("entries") or []
        idx = int(h.get("currentIndex") or 0) + step
        if 0 <= idx < len(entries):
            self._send(cdp, sid, "Page.navigateToHistoryEntry",
                       {"entryId": entries[idx]["id"]})
            self.point = None
        elif step < 0:              # back on a fresh popup: close it
            with self.lock:
                if len(self.pages) > 1 and self.pages[-1][0] == tid:
                    try:
                        cdp.call("Target.closeTarget", {"targetId": tid},
                                 timeout=5)
                    except CDPError:
                        pass

    def reload(self):
        self.note()
        cdp, tid, sid = self._page()
        self._send(cdp, sid, "Page.reload")

    def set_mode(self, mode):
        if mode not in ("mobile", "desktop"):
            raise RelayError("mode must be mobile or desktop", 400)
        self.note()
        with self.lock:
            if mode == self.mode:
                return
            self.mode = mode
            self.point = None
            if not self.running():
                return                      # applied when Chrome starts
            cdp, pages = self.cdp, list(self.pages)
        with self.cond:
            self.device = self._viewport()
            self.frame_size = (WEB_W, WEB_H)
        for _, sid in pages:
            try:
                self._emulate(cdp, sid)
            except CDPError:
                pass
        if self._shown_info()[0].startswith(("http://", "https://")):
            self._send(cdp, pages[-1][1], "Page.reload")  # new UA, layout

    def state(self, ip, trusted=False):
        locked = not trusted and self.is_locked(ip)
        if locked:
            return locked, "", "", self.mode
        self._refresh_info()
        url, title = self._shown_info()
        return locked, url, title, self.mode

    # ---- logs/web.log: scheme and host only -------------------------------

    def web_log(self, event, url):
        """Never paths, queries, typed text or full URLs."""
        try:
            u = urllib.parse.urlsplit(url)
            scheme, host = u.scheme, u.hostname or ""
        except ValueError:
            scheme, host = url.split(":", 1)[0], ""
        scheme = re.sub(r"[^a-z0-9+.-]", "", scheme.lower())[:20] or "-"
        host = re.sub(r"[^a-z0-9.:_-]", "", host.split("%", 1)[0].lower())
        self._log_line("%s %s %s" % (event, scheme, host[:100] or "-"))

    def _log_block(self, host):
        now = time.time()
        if now - self.block_logged.get(host, 0) < 60:
            return
        if len(self.block_logged) > 256:
            self.block_logged.clear()
        self.block_logged[host] = now
        host = re.sub(r"[^a-z0-9.:_-]", "", str(host).lower())[:100] or "-"
        self._log_line("blocked-connection - %s" % host)

    def _log_line(self, text):
        path = os.path.join(self.base, "logs", "web.log")
        line = "%s %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), text)
        with self.log_lock:
            try:
                os.makedirs(os.path.dirname(path), exist_ok=True)
                if os.path.exists(path) and \
                        os.path.getsize(path) > 1024 * 1024:
                    os.replace(path, path + ".1")
                with open(path, "a", encoding="ascii",
                          errors="replace") as f:
                    f.write(line)
            except OSError:
                pass


def browser_login(cfg, window=""):
    """Visible Chrome on the relay's profile for signing in to sites."""
    chrome = find_chrome(cfg)
    if not chrome:
        print("No Chrome/Chromium found. Install Google Chrome or set "
              "\"chrome_path\" in %s." % cfg.path)
        return 1
    profile = browser_profile_dir(cfg, window)
    state = profile_in_use(profile)
    if state == "relay":
        print("The relay's headless browser is running on this profile:\n"
              "  %s\nStop the relay (Ctrl+C in its window), then run "
              "browser-login again." % profile)
        return 1
    if state == "busy":
        print("Another Chrome window is already using %s; close it first."
              % profile)
        return 1
    try:
        own_folder(profile)
    except OSError as e:
        print("Cannot create %s: %s" % (profile, e))
        return 1
    print("Opening Chrome on the relay's browser profile:\n  %s\n\n"
          "Sign in to the sites you want on the PSP (Google, Discord, ...)."
          "\nSave payment methods here, never type card numbers on the "
          "PSP.\nClose the Chrome window when you are done.  Waiting..."
          % profile)
    try:
        proc = subprocess.Popen(chrome_args(chrome, profile) + list(
            [WINDOWS[window]] if window else LOGIN_URLS))
    except OSError as e:
        print("Could not start Chrome: %s" % e)
        return 1
    try:
        proc.wait()
    except KeyboardInterrupt:
        print("\nLeft Chrome open; close it before starting the relay.")
        return 1
    print("Chrome closed. The sign-ins stay in the profile and the relay's "
          "browser will use them.")
    return 0


# --------------------------------------------------------------------------
# Toughbook screen on the PSP (/screen/* only looks; clicking and typing go
# over the protected live link alone, see novid_live.DeskSource)
# --------------------------------------------------------------------------

def _title_key(text):
    """A window title made easy to compare: plain dashes, no odd spaces."""
    text = unicodedata.normalize("NFKC", str(text)).translate(_TRANSLIT)
    return " ".join(text.split())


def secret_title(title, extra=()):
    """True if a window with this title may be showing passwords or codes."""
    title = _title_key(title)
    low = title.casefold()
    if SCREEN_SECRET.search(low) or re.search(r"\bJOIN\b", title):
        return True
    words = (_title_key(w).casefold() for w in extra)
    return any(w and w in low for w in words)


def screen_box(size, x, y, z):
    """The part of the screen to show, for a view centred on x, y (0-1000)
    at zoom z: (left, top, width, height, drawn width, drawn height).
    Zoom 1 fits the whole screen; views stop at the screen's edges."""
    w, h = size
    x, y = (min(max(v, 0), 1000) / 1000.0 for v in (x, y))
    scale = min(WEB_W / w, WEB_H / h) * min(max(z, 1), SCREEN_MAX_ZOOM)
    vw, vh = min(w, WEB_W / scale), min(h, WEB_H / scale)
    left = int(min(max(x * w - vw / 2, 0), w - vw))
    top = int(min(max(y * h - vh / 2, 0), h - vh))
    return (left, top, vw, vh, max(1, round(vw * scale)),
            max(1, round(vh * scale)))


def screen_picture(image, box, pointer=None):
    """That part of the screen as a 480x272 picture: centred on black,
    sharpened a little when shrunk (small text stays readable), with the
    mouse pointer (given as fractions of the screen) drawn on top."""
    from PIL import Image, ImageDraw, ImageFilter
    left, top, vw, vh, dw, dh = box
    part = image.convert("RGB").resize(
        (dw, dh), Image.Resampling.LANCZOS, reducing_gap=3.0,
        box=(left, top, min(image.width, left + vw),
             min(image.height, top + vh)))
    if dw < vw:
        part = part.filter(ImageFilter.UnsharpMask(0.8, 80, 2))
    if pointer is not None:
        px = (pointer[0] * image.width - left) * dw / vw
        py = (pointer[1] * image.height - top) * dh / vh
        if 0 <= px < dw and 0 <= py < dh:
            k = max(0.8, dw / vw * 1.7)       # never too small to find
            ImageDraw.Draw(part).polygon(
                [(px + a * k, py + b * k) for a, b in (
                    (0, 0), (0, 16), (4, 12.5), (6.5, 18), (9, 17),
                    (6.5, 11.5), (11, 11.5))],
                fill=(255, 255, 255), outline=(0, 0, 0))
    out = Image.new("RGB", (WEB_W, WEB_H))
    out.paste(part, ((WEB_W - dw) // 2, (WEB_H - dh) // 2))
    return out


def screen_jpeg(picture):
    """Baseline 4:2:0 JPEG (the PSP decodes no other kind) that fits."""
    for quality in SCREEN_JPEG_QUALITY:
        buf = io.BytesIO()
        picture.save(buf, "JPEG", quality=quality, subsampling="4:2:0",
                     progressive=False, optimize=False)
        if buf.tell() <= SCREEN_JPEG_BYTES:
            break
    return buf.getvalue()


class WinScreen:
    """The Windows desktop: its size, picture, pointer and window titles.

    Every measuring call first makes its thread per-monitor DPI aware, so
    all numbers are real pixels (2160x1440 at 150%) and nothing is cut."""

    def __init__(self):
        import ctypes
        from ctypes import wintypes as wt

        class CursorInfo(ctypes.Structure):
            _fields_ = [("size", wt.DWORD), ("flags", wt.DWORD),
                        ("cursor", wt.HANDLE), ("pos", wt.POINT)]

        class SessionInfo(ctypes.Structure):    # start of WTSINFOEXW
            _fields_ = [("level", wt.DWORD), ("align", wt.DWORD),
                        ("session", wt.DWORD), ("state", wt.DWORD),
                        ("flags", ctypes.c_int32)]

        self.ct, self.CursorInfo = ctypes, CursorInfo
        self.SessionInfo = SessionInfo
        self.EnumProc = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
        self.user = ctypes.WinDLL("user32")
        self.dwm = ctypes.WinDLL("dwmapi")
        self.wts = ctypes.WinDLL("wtsapi32")
        ptr = ctypes.c_void_p
        for dll, name, result, args in (
                (self.user, "SetThreadDpiAwarenessContext", ptr, (ptr,)),
                (self.user, "GetSystemMetrics", ctypes.c_int,
                 (ctypes.c_int,)),
                (self.user, "GetCursorInfo", wt.BOOL, (ptr,)),
                (self.user, "OpenInputDesktop", wt.HANDLE,
                 (wt.DWORD, wt.BOOL, wt.DWORD)),
                (self.user, "GetUserObjectInformationW", wt.BOOL,
                 (wt.HANDLE, ctypes.c_int, ptr, wt.DWORD, ptr)),
                (self.user, "CloseDesktop", wt.BOOL, (wt.HANDLE,)),
                (self.user, "EnumWindows", wt.BOOL,
                 (self.EnumProc, wt.LPARAM)),
                (self.user, "IsWindowVisible", wt.BOOL, (wt.HWND,)),
                (self.user, "IsIconic", wt.BOOL, (wt.HWND,)),
                (self.user, "InternalGetWindowText", ctypes.c_int,
                 (wt.HWND, wt.LPWSTR, ctypes.c_int)),
                (self.user, "GetClassNameW", ctypes.c_int,
                 (wt.HWND, wt.LPWSTR, ctypes.c_int)),
                (self.dwm, "DwmGetWindowAttribute", ctypes.c_long,
                 (wt.HWND, wt.DWORD, ptr, wt.DWORD)),
                (self.wts, "WTSQuerySessionInformationW", wt.BOOL,
                 (wt.HANDLE, wt.DWORD, ctypes.c_int, ptr, ptr)),
                (self.wts, "WTSFreeMemory", None, (ptr,))):
            fn = getattr(dll, name)
            fn.restype, fn.argtypes = result, args

    def size(self):
        self.user.SetThreadDpiAwarenessContext(-4)   # per monitor, v2
        return (self.user.GetSystemMetrics(0), self.user.GetSystemMetrics(1))

    def grab(self):
        """Picture of the main screen (Pillow asks for real pixels too)."""
        from PIL import ImageGrab
        self.size()
        return ImageGrab.grab()

    def pointer(self):
        """Mouse position as fractions of the screen; None while hidden
        (touching the screen hides it)."""
        w, h = self.size()
        info = self.CursorInfo(size=self.ct.sizeof(self.CursorInfo))
        if not self.user.GetCursorInfo(self.ct.byref(info)) or \
                info.flags != 1 or not w or not h:
            return None
        return info.pos.x / w, info.pos.y / h

    def locked(self):
        """Windows is locked, or another user's desktop is in front."""
        ct = self.ct
        buf, size = ct.c_void_p(), ct.c_uint32()
        if not self.wts.WTSQuerySessionInformationW(     # this session, 25 =
                None, 0xFFFFFFFF, 25, ct.byref(buf),     # WTSSessionInfoEx
                ct.byref(size)) or not buf.value:
            return False          # unknown: titles() still guards the screen
        try:
            if size.value < ct.sizeof(self.SessionInfo):
                return False
            info = self.SessionInfo.from_address(buf.value)
            return info.level == 1 and (info.state != 0 or info.flags == 0)
        finally:
            self.wts.WTSFreeMemory(buf)

    def title_of(self, exe):
        """The longest window title of a running program, "" without one."""
        ct, user, best = self.ct, self.user, [""]
        kernel = ct.WinDLL("kernel32")
        kernel.OpenProcess.restype = ct.c_void_p
        kernel.CloseHandle.argtypes = (ct.c_void_p,)
        kernel.QueryFullProcessImageNameW.argtypes = (
            ct.c_void_p, ct.c_uint32, ct.c_wchar_p, ct.c_void_p)
        text = ct.create_unicode_buffer(1024)

        def look(hwnd, _):
            if not user.IsWindowVisible(hwnd):
                return True
            pid, size = ct.c_uint32(), ct.c_uint32(1024)
            user.GetWindowThreadProcessId(ct.c_void_p(hwnd), ct.byref(pid))
            proc = kernel.OpenProcess(0x1000, 0, pid)
            if proc:
                ok = kernel.QueryFullProcessImageNameW(proc, 0, text,
                                                       ct.byref(size))
                kernel.CloseHandle(proc)
                if ok and text.value.lower().endswith("\\" + exe):
                    text.value = ""
                    user.InternalGetWindowText(hwnd, text, 512)
                    best[0] = max(best[0], text.value, key=len)
            return True

        user.EnumWindows(self.EnumProc(look), 0)
        return best[0]

    def titles(self):
        """Titles of the windows on the screen; None while Windows shows its
        secure screen (sign-in, or the "allow this app?" question)."""
        ct, user = self.ct, self.user
        text = ct.create_unicode_buffer(512)
        desk = user.OpenInputDesktop(0, False, 1)
        if not desk:
            return None
        named = user.GetUserObjectInformationW(desk, 2, text,
                                               ct.sizeof(text), None)
        user.CloseDesktop(desk)
        if not named or text.value.lower() != "default":
            return None
        found = []

        def look(hwnd, _):
            cloaked = ct.c_uint32()      # e.g. on another virtual desktop
            if user.IsWindowVisible(hwnd) and not user.IsIconic(hwnd):
                self.dwm.DwmGetWindowAttribute(hwnd, 14, ct.byref(cloaked), 4)
                if not cloaked.value:
                    user.GetClassNameW(hwnd, text, 512)
                    if text.value.startswith("Credential Dialog"):
                        found.append("Windows Security")
                    text.value = ""
                    # unlike GetWindowTextW this never waits for the window
                    user.InternalGetWindowText(hwnd, text, 512)
                    found.append(text.value)
            return True

        if not user.EnumWindows(self.EnumProc(look), 0):
            return None                          # cannot tell: hide
        return found


def windows_screen():
    """The screen source for this computer, or None if it has none."""
    if os.name != "nt":
        return None
    try:
        return WinScreen()
    except (AttributeError, OSError):            # Windows too old
        return None


class ScreenShare:
    """The laptop's screen as small pictures for the PSP.

    Nothing runs until a frame is asked for: calls that come close together
    share one capture, and a few seconds after the last call the pictures
    are forgotten and the corner note goes away."""

    ERRORS = {"off": (403, "screen is off"),
              "stopped": (403, "Stopped on the Toughbook"),
              "hidden": (409, "hidden: a password window is open"),
              "locked": (423, "Windows is at its sign-in screen")}

    def __init__(self, cfg, source=None, open_note=None):
        self.cfg = cfg
        self.source = source
        self.open_note = open_note or (lambda: None)
        self.lock = threading.Lock()      # one capture or picture at a time
        self.shot, self.shot_at = None, 0.0     # (image, pointer) and when
        self.views = {}            # box -> (shot_at, digest, seq, jpeg)
        self.seq = int(time.time())       # differs from any earlier run's
        self.hold_until = 0.0
        self.last_ask = 0.0
        self.watcher = None
        self.stop_until = 0.0
        self.song = ("", 0.0)

    def stop(self):
        """Somebody tapped STOP on the corner note.  Nothing that a PSP does
        brings the picture back before the pause is over, or, without one,
        before the owner switches it on again here."""
        pause = self.cfg.get("stop_seconds")
        if isinstance(pause, (int, float)) and pause > 0:
            self.stop_until = time.monotonic() + pause
            return
        try:
            self.cfg.set("screen_enabled", False)
        except OSError:                    # not saved, but it counts
            self.cfg.data["screen_enabled"] = False

    def live_check(self):
        """Raises RelayError while the screen must not be seen or used."""
        with self.lock:
            self._must_be_live()
            self._note()

    def playing(self):
        """The song that runs in the Spotify app, from its window's title:
        "Artist - Song", but "Spotify Premium" while nothing plays."""
        now = time.monotonic()
        if now - self.song[1] > 1.5:
            try:
                title = self.source.title_of("spotify.exe")
            except (AttributeError, OSError):
                title = ""
            if " - " not in title or title.startswith("Spotify "):
                title = ""
            self.song = (one_line(title, 120), now)
        return self.song[0]

    def state(self):
        """"live", "hidden", "locked", "stopped" or "off"."""
        if self.cfg.get("screen_enabled") is not True:
            return "off"
        if time.monotonic() < self.stop_until:
            return "stopped"
        if self.source is None:
            raise RelayError("screen not available on this computer", 503)
        if _pil_image() is None:
            raise RelayError("the screen needs Pillow on the laptop", 503)
        if self.source.locked():
            return "locked"
        extra = self.cfg.get("screen_hide_titles") or []
        if isinstance(extra, str):
            extra = [extra]
        titles = self.source.titles()
        if titles is None or any(secret_title(t, extra) for t in titles):
            self.hold_until = time.monotonic() + SCREEN_HOLD
        return "hidden" if time.monotonic() < self.hold_until else "live"

    def info(self):
        """(width, height, state) for /screen/state."""
        state = self.state()
        w, h = self.source.size() if self.source is not None else (0, 0)
        return w, h, state

    def watching(self):
        """True while pictures go out: until SCREEN_NOTE_KEEP seconds after
        the last one, the same as the corner note."""
        return self.watcher is not None

    def _must_be_live(self):
        state = self.state()
        if state != "live":
            self.shot = None
            self.views.clear()
            status, msg = self.ERRORS[state]
            raise RelayError(msg, status)

    def frame(self, x, y, z, since):
        """(jpeg, seq), or (None, seq) if picture `since` is still right."""
        with self.lock:
            self._must_be_live()
            wait = self.shot_at + SCREEN_GAP - time.monotonic()
            if wait > 0:
                old = self.shot and self.views.get(
                    screen_box(self.shot[0].size, x, y, z))
                if not self.shot or (old and old[2] == since and
                                     old[0] == self.shot_at):
                    time.sleep(wait)       # seen already: wait for the next
                    wait = 0
                    self._must_be_live()
            if wait <= 0:
                self.shot_at = time.monotonic()
                try:
                    self.shot = self.source.grab(), self.source.pointer()
                except OSError:            # e.g. the desktop just changed
                    self.shot = None
                    raise RelayError("no screen picture; try again", 503)
            image, pointer = self.shot
            box = screen_box(image.size, x, y, z)
            old = self.views.pop(box, None)
            if old is None or old[0] != self.shot_at:
                picture = screen_picture(image, box, pointer)
                digest = hashlib.sha256(picture.tobytes()).digest()
                if old is not None and old[1] == digest:
                    old = (self.shot_at,) + old[1:]
                else:
                    self.seq += 1
                    old = (self.shot_at, digest, self.seq,
                           screen_jpeg(picture))
            self.views[box] = old
            while len(self.views) > SCREEN_VIEWS:
                del self.views[next(iter(self.views))]
            self._must_be_live()   # a secret window may have opened meanwhile
            self._note()
            return (None if old[2] == since else old[3]), old[2]

    def _note(self):
        self.last_ask = time.monotonic()
        if self.watcher is None:
            self.watcher = threading.Thread(
                target=self._watch, name="screen-note", daemon=True)
            self.watcher.start()

    def _watch(self):
        """Keep the corner note up while frames are asked for, then tidy up.
        The note is a separate process, so it cannot take the relay down."""
        note, retry_at = None, 0.0
        while True:
            now = time.monotonic()
            try:
                if note is not None and note.poll() == SCREEN_STOP:
                    note = None
                    retry_at = now + SCREEN_NOTE_RETRY
                    self.stop()
                if (note is None or note.poll() is not None) and \
                        now >= retry_at:
                    retry_at = now + SCREEN_NOTE_RETRY
                    note = self.open_note()
            except Exception:
                pass                             # the picture goes on without
            time.sleep(0.25)
            with self.lock:
                if time.monotonic() - self.last_ask >= SCREEN_NOTE_KEEP:
                    self.shot = None
                    self.views.clear()
                    self.watcher = None
                    break
        try:
            if note is not None:
                note.stdin.close()               # tells it to go away
                try:
                    note.wait(2)
                except subprocess.TimeoutExpired:
                    note.kill()
        except Exception:
            pass


def open_screen_note():
    """Start the corner note in its own process (Windows only)."""
    if os.name != "nt":
        return None
    return subprocess.Popen(
        [sys.executable, os.path.abspath(__file__), "screen-note"],
        stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def screen_note_picture(scale=1.0):
    """The note itself: one line of text and a large STOP button."""
    from PIL import Image, ImageDraw, ImageFont
    k = scale * 3                           # drawn large, then shrunk
    w, h = 372, 60
    img = Image.new("RGB", (round(w * k), round(h * k)), (24, 12, 30))
    d = ImageDraw.Draw(img)

    def pts(*xy):
        return [v * k for v in xy]

    def font(size):
        for name in ("seguisb.ttf", "segoeui.ttf"):
            try:
                return ImageFont.truetype(name, size * k)
            except OSError:
                pass
        return ImageFont.load_default(size * k)

    d.rounded_rectangle(pts(1.5, 1.5, w - 1.5, h - 1.5), 14 * k, (36, 18, 44),
                        (255, 122, 190), round(2 * k))
    d.ellipse(pts(18, 24, 30, 36), (255, 122, 190))
    d.text(pts(42, h / 2), SCREEN_NOTE_TEXT[0], (255, 255, 255), font(17),
           anchor="lm")
    d.rounded_rectangle(pts(w - 88, 11, w - 12, h - 11), 10 * k,
                        (255, 84, 160))
    d.text(pts(w - 50, h / 2), SCREEN_NOTE_TEXT[1], (255, 255, 255), font(17),
           anchor="mm")
    return img.resize((round(w * scale), round(h * scale)),
                      Image.Resampling.LANCZOS)


def screen_note():
    """Show the note in the bottom left corner until stdin closes or it is
    tapped (then the PSP's view ends at once).

    Always on top, but it takes no focus, it has no taskbar button, and
    Windows leaves it out of screen pictures."""
    if os.name != "nt" or _pil_image() is None or sys.stdin is None:
        return 1
    import ctypes
    from ctypes import wintypes as wt
    from PIL import ImageWin
    ptr, num = ctypes.c_void_p, ctypes.c_int
    user = ctypes.WinDLL("user32")
    module = ctypes.WinDLL("kernel32").GetModuleHandleW
    module.restype, module.argtypes = ptr, (wt.LPCWSTR,)
    Proc = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, wt.HWND, wt.UINT, wt.WPARAM,
                              wt.LPARAM)

    class WindowClass(ctypes.Structure):
        _fields_ = [("style", wt.UINT), ("proc", Proc), ("extra", num),
                    ("window_extra", num), ("instance", ptr), ("icon", ptr),
                    ("cursor", ptr), ("brush", ptr), ("menu", wt.LPCWSTR),
                    ("name", wt.LPCWSTR)]

    class Paint(ctypes.Structure):
        _fields_ = [("hdc", ptr), ("erase", wt.BOOL), ("rect", wt.RECT),
                    ("restore", wt.BOOL), ("update", wt.BOOL),
                    ("reserved", ctypes.c_byte * 32)]

    for name, result, args in (
            ("SetProcessDpiAwarenessContext", wt.BOOL, (ptr,)),
            ("GetDpiForSystem", wt.UINT, ()),
            ("RegisterClassW", wt.ATOM, (ptr,)),
            ("CreateWindowExW", wt.HWND,
             (wt.DWORD, wt.LPCWSTR, wt.LPCWSTR, wt.DWORD, num, num, num, num,
              ptr, ptr, ptr, ptr)),
            ("DefWindowProcW", ctypes.c_ssize_t,
             (wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)),
            ("SetLayeredWindowAttributes", wt.BOOL,
             (wt.HWND, wt.DWORD, ctypes.c_ubyte, wt.DWORD)),
            ("SetWindowDisplayAffinity", wt.BOOL, (wt.HWND, wt.DWORD)),
            ("SystemParametersInfoW", wt.BOOL,
             (wt.UINT, wt.UINT, ptr, wt.UINT)),
            ("SetWindowPos", wt.BOOL,
             (wt.HWND, ptr, num, num, num, num, wt.UINT)),
            ("BeginPaint", ptr, (wt.HWND, ptr)),
            ("EndPaint", wt.BOOL, (wt.HWND, ptr)),
            ("PostMessageW", wt.BOOL,
             (wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)),
            ("PostQuitMessage", None, (num,)),
            ("GetMessageW", num, (ptr, wt.HWND, wt.UINT, wt.UINT)),
            ("DispatchMessageW", ctypes.c_ssize_t, (ptr,))):
        fn = getattr(user, name)
        fn.restype, fn.argtypes = result, args

    user.SetProcessDpiAwarenessContext(-4)       # per monitor, v2
    scale = max(1.0, user.GetDpiForSystem() / 96.0)
    picture = ImageWin.Dib(screen_note_picture(scale))
    w, h = picture.size

    def place(hwnd):
        area, gap = wt.RECT(), round(12 * scale)
        user.SystemParametersInfoW(0x30, 0, ctypes.byref(area), 0)
        user.SetWindowPos(hwnd, -1, area.left + gap, area.bottom - h - gap,
                          w, h, 0x10 | 0x40)     # topmost, no focus, show

    def proc(hwnd, msg, wp, lp):
        if msg == 0x0F:                          # WM_PAINT
            paint = Paint()
            hdc = user.BeginPaint(hwnd, ctypes.byref(paint))
            if hdc:
                picture.draw(hdc, (0, 0, w, h))
            user.EndPaint(hwnd, ctypes.byref(paint))
            return 0
        if msg in (0x201, 0x202):                # pressed, let go
            if msg == 0x202:
                user.PostQuitMessage(SCREEN_STOP)
            return 0
        if msg == 0x7E:                          # screen turned or resized
            place(hwnd)
        elif msg == 0x02:                        # WM_DESTROY
            user.PostQuitMessage(0)
            return 0
        return user.DefWindowProcW(hwnd, msg, wp, lp)

    keep = Proc(proc)                            # must outlive the window
    cls = WindowClass(proc=keep, instance=module(None), name="NovidPspNote")
    user.RegisterClassW(ctypes.byref(cls))
    # no focus | layered | no taskbar button | topmost
    hwnd = user.CreateWindowExW(
        0x08000000 | 0x80000 | 0x80 | 0x08, cls.name,
        "PSP screen note", 0x80000000, 0, 0, w, h, None, None, cls.instance,
        None)
    if not hwnd:
        return 1
    user.SetLayeredWindowAttributes(hwnd, 0, 242, 2)
    user.SetWindowDisplayAffinity(hwnd, 0x11)    # not in screen pictures
    place(hwnd)

    def until_closed():
        try:
            sys.stdin.buffer.read()              # ends when the relay lets go
        except (OSError, ValueError):
            pass
        user.PostMessageW(hwnd, 0x10, 0, 0)      # WM_CLOSE

    threading.Thread(target=until_closed, daemon=True).start()
    msg = wt.MSG()
    while user.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
        user.DispatchMessageW(ctypes.byref(msg))
    return int(msg.wParam)


# --------------------------------------------------------------------------
# HTTP server
# --------------------------------------------------------------------------

WEB_TEXTS = re.compile(r"(utf-?(8|16)|(us-?)?ascii|iso-?8859|latin|windows-|cp\d|"
                       r"koi8|shift|sjis|euc|gb|big5|mac|tis|iso-?2022-?jp)",
                       re.I)            # how websites write their letters

class Relay:
    """Shared application state."""

    def __init__(self, config_path, catalog_path=None):
        self.cfg = Config(config_path)
        self.catalog_path = catalog_path or os.path.join(
            os.path.dirname(os.path.abspath(config_path)), "catalog.csv")
        self.base = os.path.dirname(os.path.abspath(config_path))
        self.cache_dir = os.path.join(self.base, "cache")
        self.music = Music(self.base, self.cfg, self.cache_dir)
        self.cover_lock = threading.Lock()
        self.icon_fail = {}  # catalog id -> time of last failed icon fetch
        self.claude = ClaudeChat(self.cfg)
        self.spotify = Spotify(self.cfg)
        home = os.path.dirname(self.base)
        self.games = GameStore(self.cache_dir, os.path.join(home, "games"),
                               os.path.join(self.base, "app-update"))
        self.own_apps = {}                     # files in there, already read
        self.web = WebBrowser(self.cfg, self.base)
        self.windows, self.views = {}, {}      # signed-in windows, live views
        self.views_lock = threading.Lock()
        self.link = self.cards = self.movies = None
        if live is not None:
            self.web.catch = self.keep_load
            self.keys = live.LinkKeys(
                self.base, lambda: self.cfg.get("pairing_key")
                if self.cfg.get("shared_key") is True else "")
            self.link = live.Link(self.keys)
            self.cards = card.Cards(self.keys) if card is not None else None
            self.movies = live.Movies(self.base, self.movie_dirs, find_ffmpeg)
            if os.path.exists(os.path.join(live.HERE, "novid_song.place")):
                live.song_stage()          # Spotify's window goes back
        self.arrivals = add.Arrivals(self, live.FILMS, live.film_title,
                                     game_inside, RelayError) \
            if add is not None else None
        self.ears = voice.Ears(
            self.base, lambda: str(self.cfg.get("voice_python") or "")) \
            if voice is not None else None
        self.web_refused = set()   # client IPs already reported
        self.pin_windows = []      # PIN windows this relay opened
        self.pin_shown = {}        # address a window was for -> last asked
        self.psp_seen = ("", "", "")    # when, address, app
        self.status, self.status_at = {"now": ""}, 0.0     # tell()
        try:                               # what the PSP fetched is kept
            with open(os.path.join(self.base, "logs",
                                   "psp_status.json")) as f:
                self.status["app_fetched"] = one_line(str(
                    json.load(f)["app_fetched"]), 9)
        except (OSError, ValueError, KeyError, TypeError):
            pass
        self.status_lock = threading.Lock()
        self.screen = ScreenShare(self.cfg, windows_screen(),
                                  open_screen_note)

    def catalog(self):
        """The list for the PSP: the owner's rows, what was downloaded, and
        the newest version of the app itself."""
        return [r for r in load_catalog(self.catalog_path)
                if not like_the_app(r["title"])] + self.versions()

    def versions(self):
        """The newest version of the PSP app in the folder "app-update" beside
        this file: a zip or an EBOOT.PBP that the owner put there.  No other
        way leads a new version onto a PSP, whatever a list or a file says."""
        top, best = os.path.join(self.base, "app-update"), None
        try:
            names = os.listdir(top)
        except OSError:
            return []
        for name in names:
            path = os.path.join(top, name)
            if not APP_FILE.fullmatch("app:%012d:%s" % (0, name)):
                continue
            try:
                s = os.stat(path)
                key = name, s.st_size, s.st_mtime_ns
                row = self.own_apps.get(key)
                if row is None:
                    title = title_inside(path) or ""
                    with open(path, "rb") as f:
                        mark = hashlib.file_digest(f, "sha256").hexdigest()
                    row = self.own_apps[key] = {
                        "id": "any-engine-%d-%d-%s" % (
                            divmod(self._app_number(title), 100) + (mark[:6],)),
                        "title": title, "author": "", "category": "homebrew",
                        "size_kb": max(1, s.st_size >> 10),
                        "url": "app:%s:%s" % (mark[:12], name),
                        "license_note": "", "icon_url": "", "sha256": mark}
            except OSError:
                continue
            if self._app_number(row["title"]) > (
                    self._app_number(best["title"]) if best else 0):
                best = row
        return [best] if best else []

    # ---- the live link --------------------------------------------------

    def movie_dirs(self):
        """The folders in config.json; without any only the one that films from
        websites come into.  No folder is shown that nobody chose."""
        given = self.cfg.get("movie_dirs") or [
            os.path.join(self.base, "movies")]
        if isinstance(given, str):
            given = [given]
        return [d for d in given if isinstance(d, str) and os.path.isdir(d)]

    def window(self, name):
        """A page with a sign-in of its own, apart from the web browser."""
        with self.views_lock:
            w = self.windows.get(name)
            if w is None:
                w = self.windows[name] = WebBrowser(self.cfg, self.base, name,
                                                    WINDOWS[name])
                w.relay_port = self.web.relay_port
                w.catch = self.keep_load
        return w

    def shutdown(self):
        for view in list(self.views.values()):
            view.stop("the Toughbook's server restarts")
        if self.ears is not None:
            self.ears.stop()
        if self.movies is not None:
            self.movies.shutdown()
        for w in [self.web] + list(self.windows.values()):
            w.shutdown()

    def tell(self, **news):
        """logs/psp_status.json, for the home screen of this computer: when
        the PSP was here last and what it does.  Nothing private in it."""
        now = time.time()
        with self.status_lock:
            old = dict(self.status)
            self.status.update(news, seen=int(now), seen_text=time.strftime(
                "%Y-%m-%d %H:%M:%S"))
            if now - self.status_at < 5 and all(
                    old.get(k) == v for k, v in news.items()):
                return
            self.status_at = now
            path = os.path.join(self.base, "logs", "psp_status.json")
            try:
                os.makedirs(os.path.dirname(path), exist_ok=True)
                with open(path + ".tmp", "w", encoding="ascii") as f:
                    json.dump(self.status, f, indent=1)
                os.replace(path + ".tmp", path)
            except OSError:                # somebody reads it right now
                self.status_at = 0.0

    def note(self, text):
        self.web._log_line(text)           # logs/web.log

    def _view_log(self, text):
        self.note(text)
        got = re.match(r"live view on the PSP: ([\d.]+) pictures", text)
        if got:
            power = re.search(r"battery (\d+)(\+?)", text)
            self.tell(pictures_a_second=float(got.group(1)),
                      **({"battery": int(power.group(1)),
                          "charging": bool(power.group(2))} if power else {}))

    @staticmethod
    def _app_number(text):
        m = re.match(r"(?i)any engine v?(\d+)\.(\d+)$", text.strip())
        return int(m.group(1)) * 100 + int(m.group(2)) if m else 0

    def may_talk(self, app):
        """A PSP whose app can listen (6.2 on) is here: the speech engine
        starts now, not when the first word is spoken."""
        if self.ears is not None and self.cfg.get("voice") is True and \
                self._app_number(app) >= 602:
            self.ears.wake()

    def on_card(self, app):
        """The version that an app without pictures has fetched already, and
        only has to be left for; otherwise empty."""
        got = str(self.status.get("app_fetched") or "")
        if 0 < self._app_number(app) < 601 <= \
                self._app_number("any engine " + got):
            return got
        return ""

    def old_app(self, app):
        """What to tell a PSP app that cannot show pictures (before 6.1; the
        later ones offer a new version by themselves)."""
        got = self.on_card(app)
        if got:                            # "start" alone was misunderstood
            return ("v%s is on the card. Leave this app: PS button (bottom "
                    "left), Yes. Then in the PSP menu: Game, Memory Stick, "
                    "ANY Engine v%s. Not there? Card into the Toughbook." % (
                        got, got),
                    "Leave this app: PS button (bottom left), Yes",
                    "Then PSP menu: Game, Memory Stick, v%s" % got)
        new = max((self._app_number(r["title"]) for r in self.catalog()),
                  default=0)
        if not 0 < self._app_number(app) < 601 <= new:
            return ()
        new = "%d.%d" % divmod(new, 100)
        return ("This version cannot show the picture, v%s can. Press START, "
                "then X for GAMES, then X to install it. Then the PS button "
                "(bottom left), Yes, and start it." % new,
                "ANY Engine v%s shows the picture" % new,
                "Get it: START, X = GAMES, X = INSTALL",
                "Then the PS button (bottom left), Yes, start it")

    def newer_app(self, app):
        """A few words for a PSP whose app can show pictures but is not the
        newest one here: it looks for a new version only when it starts, and
        asked to do so on its page SETUP."""
        new = max((self._app_number(r["title"]) for r in self.catalog()),
                  default=0)
        if not 601 <= self._app_number(app) < new:
            return ""
        return "Version %d.%d is ready: SETUP page, Update, X" % divmod(new, 100)

    def may(self, who):
        """Is this device still on the list?  The settings are looked at, too:
        what the owner switches off counts for a view that is open."""
        self.cfg.fresh()
        return who is None or bool(self.keys.key_for(who))

    def show(self, seat, sock, source, rate=0, who=None, name="", app="",
             patch=False, pin=False):
        """Runs a live view; an earlier one of the same device ends first.
        pin: this one needed the PIN, and ends when that is needed again."""
        sound = None
        if isinstance(source, live.MovieSource):
            sound = live.FilmSound(source)
        elif rate:
            command = live.sound_command(rate, self.cfg.get("live_mute")
                                         is not False)
            sound = live.Sound(command, rate) if command else None
        view = live.LiveView(live.Pipe(sock), source, sound,
                             self._view_log, lambda: self.may(who))
        if pin:
            view.locked = lambda ago: self.web.used(seat, ago)
        view.name = type(source).__name__
        view.notice = self.old_app(app)
        view.hint = self.newer_app(app)
        if patch:                          # it can put patches together
            view.take_patches()
        with self.views_lock:
            old, self.views[seat] = self.views.get(seat), view
        try:
            if old is not None:
                old.stop("opened again")
            self.tell(now=name)
            if who:
                self.may_talk(app)
            view.run(old)
        finally:
            with self.views_lock:
                last = self.views.get(seat) is view
                if last:
                    del self.views[seat]
            if last:
                self.tell(now="", pictures_a_second=0)

    def keep_load(self, path, name, url):
        """Where a finished download belongs: (what it is, details)."""
        name = re.sub(r'[^ -~]|["*/:<>?\\|]', "_", to_ascii(name)).strip(
            " .")[:100] or "file"
        if re.match(r"(?i)(con|prn|aux|nul|com\d|lpt\d)( *\.|$)", name):
            name = "_" + name              # names that Windows keeps for itself
        stem, ext = os.path.splitext(name)
        host = urllib.parse.urlsplit(url).hostname or ""
        if ext.lower() in live.FILMS or ext.lower() in MUSIC_EXTS:
            film = ext.lower() in live.FILMS
            top = (self.movie_dirs() or [os.path.join(self.base, "movies")]
                   )[0] if film else self.music.root()
            os.makedirs(top, exist_ok=True)
            self._mark(self._move(path, top, stem, ext))
            return ("film" if film else "song",
                    live.film_title(name) if film else stem)
        try:
            entry = self.games.keep(path, name, self.catalog_path, host)
        except RelayError as e:
            if e.status not in (413, 415):
                raise
            top = os.path.join(os.path.dirname(self.base), "downloads")
            os.makedirs(top, exist_ok=True)
            if ext.lower() not in PLAIN_FILES:
                stem, ext = stem + ext, ".blocked"
            self._mark(self._move(path, top, stem, ext))
            return "file", one_line(str(e), 40)
        os.remove(path)
        return "game", entry["id"], entry["title"]

    @staticmethod
    def _mark(path):
        """Windows is told that this file is from the internet: it asks before
        it opens anything in it."""
        if os.name == "nt":
            try:
                with open(path + ":Zone.Identifier", "w") as f:
                    f.write("[ZoneTransfer]\nZoneId=3\n")
            except OSError:
                pass

    @staticmethod
    def _move(path, top, stem, ext):
        for n in range(1, 1000):
            to = os.path.join(top, stem + (" (%d)" % n if n > 1 else "") + ext)
            if not os.path.exists(to):
                shutil.move(path, to)
                return to
        raise RelayError("too many files with this name", 409)

    def sites(self, kind):
        """sites.txt: kind | group | name | since | what it has | address"""
        rows = []
        try:
            with open(os.path.join(self.base, "sites.txt"), "r",
                      encoding="utf-8-sig") as f:
                for line in f:
                    p = [one_line(x, 160) for x in line.split("|")]
                    if len(p) == 6 and not p[0].startswith("#") and \
                            (not kind or p[0] == kind) and \
                            p[5].startswith(("https://", "http://")):
                        rows.append(p)
        except OSError:
            pass
        return rows

    def hears(self):
        return self.ears is not None and self.cfg.get("voice") is True and \
            not self.ears.missing()

    def hosts(self, first=""):
        """This computer's addresses at home, the one just used first.  The
        ones from before stay in the list, so the page for a card changes only
        when something is really new."""
        port, name = self.cfg.get("port") or 8765, socket.gethostname()
        try:
            found = [i[4][0] for i in socket.getaddrinfo(
                name, None, socket.AF_INET, socket.SOCK_STREAM)]
        except OSError:
            found = []
        path = os.path.join(self.base, "card_hosts.txt")
        try:
            with open(path, encoding="ascii") as f:
                known = f.read().split()
        except (OSError, ValueError):
            known = []
        out = lan_ip()          # the address on the way out: the home Wi-Fi
        found = [a for a in [out] + found + known if client_allowed(a) and
                 not a.startswith(("127.", "169.254.")) and
                 (a == out or ipaddress.ip_address(a) not in _INSIDE)]
        found = sorted(set(found))[:6]
        if found != known:
            try:
                with open(path, "w", encoding="ascii") as f:
                    f.write("\n".join(found))
            except OSError:
                pass
        if first in found:
            found = [first] + [a for a in found if a != first]
        return ["%s:%s" % (a, port) for a in found + [name + ".local"]]

    def card_file(self, owner):
        """PC-AI.html: for the memory card of this device, with a key of its
        own; None: without a key, for phones."""
        folder = os.path.join(self.base, "card")
        if owner is None:
            return card.page(folder)
        ident = self.cards.key_of(live.CARD_OF + owner)
        hosts = self.hosts(lan_ip())
        own = [h for h in hosts if h.startswith("192.168.137.")]
        home = [h for h in hosts if h[0].isdigit() and h not in own]
        return card.page(folder, {
            "id": ident, "key": self.keys.key_for(ident),
            "hosts": sorted(hosts), "phones":
            [("My home Wi-Fi", h) for h in home[:1]] +
            [("The Toughbook's own Wi-Fi", h) for h in own[:1]]})

    def entry(self, cid):
        rows = self.catalog()
        e = next((r for r in rows if r["id"] == cid), None)
        if e is None and cid.startswith("any-engine-"):
            # the PSP read its list when its app started, and the version it
            # offers has been replaced since: it gets the newest one
            e = max((r for r in rows if self._app_number(r["title"])),
                    key=lambda r: self._app_number(r["title"]), default=None)
        if e is None:
            raise RelayError("unknown catalog id", 404)
        return e


def in_steps(sock, end, what, gone):
    """what(), which waits for the other side, but not longer than `end`.  Now
    and then it looks whether this connection has lost its place: Windows lets
    a thread wait on when another one shuts its connection down."""
    while True:
        left = end - time.monotonic()
        if left <= 0:
            raise TimeoutError("too slow")
        sock.settimeout(min(left, 0.25))
        try:
            return what()
        except TimeoutError:
            if gone(sock):
                raise


class Incoming(io.RawIOBase):
    """What a connection sends.  The first lines of a request have to be there
    after HEAD_SECONDS in all, and a body in the time its size may take:
    whoever sends a byte now and then would else keep its place for hours."""

    def __init__(self, sock, timeout, gone):
        self.sock, self.usual, self.gone = sock, timeout, gone
        self.until(HEAD_SECONDS, HEAD_BYTES)

    def until(self, seconds, most):
        self.end, self.left = time.monotonic() + seconds, most

    def free(self):
        self.end = None
        self.sock.settimeout(self.usual)

    def readable(self):
        return True

    def readinto(self, into):
        if self.end is None:
            return self.sock.recv_into(into)
        if self.left <= 0:
            raise TimeoutError("too much")
        most = min(len(into), self.left)   # not one buffer more than allowed
        n = in_steps(self.sock, min(self.end, time.monotonic() + self.usual),
                     lambda: self.sock.recv_into(into, most), self.gone)
        self.left -= n
        return n


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"   # one request per connection; simple for C
    timeout = 30

    # ---- plumbing -------------------------------------------------------

    def setup(self):
        super().setup()
        old, self.incoming = self.rfile, Incoming(
            self.connection, self.timeout, self.server.gone)
        self.rfile = io.BufferedReader(self.incoming, 8192)    # 3.14: 128 KB
        old.close()

    def version_string(self):              # no version for whoever only asks
        return "AERelay"

    def log_message(self, fmt, *args):
        # Path only: never headers (pairing key), bodies or query strings.
        if getattr(self.server, "quiet", False):
            return
        sys.stderr.write("%s %s %s -> %s\n" % (
            time.strftime("%H:%M:%S"), self.client_address[0],
            getattr(self, "_logline", "?"), args[1] if len(args) > 1 else ""))

    def send_text(self, status, first, payload=""):
        text = first if not payload else first + "\n" + payload
        body = (to_ascii(text).rstrip("\n") + "\n").encode("ascii", "ignore")
        try:
            self.send_response(status)
            self.send_header("Content-Type", "text/plain; charset=us-ascii")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Connection", "close")
            if self.go:
                self.send_header("X-AE-Go", self.go)
            self.end_headers()
            self.wfile.write(body)
        except OSError:
            pass

    go = ""                                # what the PSP opens after an answer

    def ok(self, payload=""):
        self.send_text(200, "OK", payload)

    def err(self, status, msg):
        self.send_text(status, "ERR " + (one_line(msg) or "error"))

    def read_body(self, most=MAX_BODY):
        try:
            n = int(self.headers.get("Content-Length") or "0")
        except ValueError:
            raise RelayError("bad Content-Length", 400)
        if n < 0 or n > most:
            self.skip(n)
            raise RelayError("request body too large (max %d bytes)"
                             % most, 413)
        if not n:
            return b""
        self.incoming.until(20 + n / 8000, n + HEAD_BYTES)
        try:
            return self.rfile.read(n)
        finally:
            self.incoming.free()

    def skip(self, n):
        """Take what still comes, for a moment and not much of it: Windows
        throws an answer away when a connection ends with unread bytes."""
        self.incoming.until(1, HEAD_BYTES)
        try:
            self.rfile.read(max(0, min(n, HEAD_BYTES)))
        except OSError:
            pass
        finally:
            self.incoming.free()

    @property
    def who(self):
        """The device's name on the protected link, None without it."""
        return getattr(self.connection, "novid_who", None)

    @property
    def trusted(self):
        """It showed a key of its own, not the shared pairing key."""
        return self.who not in (None, "pair")

    @property
    def seat(self):
        return self.who if self.trusted else self.client_address[0]

    def authorize(self):
        if not client_allowed(self.client_address[0]):
            self.err(403, "forbidden: LAN clients only")
            return False
        ip = self.client_address[0]
        self.server.relay.cfg.fresh()      # a new key counts at once
        if self.who is None:
            if self.server.relay.cfg.get("link_only") is True and \
                    not ip_in_list(ip, ["127.0.0.1"]) and \
                    ip != self.connection.getsockname()[0]:
                self.err(403, "protected link only: put the new app on the "
                              "PSP's card")
                return False
            given = (self.headers.get("X-AE-Key") or "").strip()
            want = self.server.relay.cfg.get("pairing_key")
            if not given or not hmac.compare_digest(
                    given.encode("utf-8", "ignore"), want.encode("utf-8")):
                time.sleep(0.5)  # slow down key guessing
                self.err(403, "forbidden: bad or missing X-AE-Key")
                return False
            if not self.server.shown(self.connection, ip):
                self.err(503, "too many connections")
                return False
        if ip not in ("127.0.0.1", self.connection.getsockname()[0]):
            self.server.relay.psp_seen = (       # not a test on this laptop
                datetime.datetime.now().astimezone().isoformat(
                    timespec="seconds"), ip,
                one_line(self.headers.get("X-AE-App") or
                         self.headers.get("User-Agent") or "", 40))
            self.server.relay.tell(address=ip, protected=self.who is not None)
        return True

    def dispatch(self, method):
        u = urllib.parse.urlsplit(self.path)
        path = u.path.rstrip("/") or "/"
        self._logline = one_line("%s %s" % (method, path), 120)
        self.incoming.free()               # its first lines are all here
        if path == "/local/psp":
            self.local_psp(method)
            return
        if path in ("/add-games", "/local/add"):
            self.add_door(method, path, urllib.parse.parse_qs(u.query))
            return
        if path in ("/pc-ai", "/card", "/card/voice"):
            self.card_door(method, path, urllib.parse.parse_qs(u.query))
            return
        if not self.authorize():
            return
        q = urllib.parse.parse_qs(u.query, keep_blank_values=True)
        route = ROUTES.get((method, path))
        if route is None:
            if any(p == path for (_, p) in ROUTES):
                self.err(405, "wrong method for " + path)
            else:
                self.err(404, "unknown endpoint")
            return
        try:
            route(self, q)
        except RelayError as e:
            self.err(e.status, str(e))
        except (BrokenPipeError, ConnectionResetError, socket.timeout):
            pass
        except Exception as e:  # never leak a traceback to the PSP
            sys.stderr.write("internal error in %s: %s\n"
                             % (path, type(e).__name__))
            self.err(500, "internal relay error")

    def do_GET(self):
        self.dispatch("GET")

    def do_OPTIONS(self):                  # a browser asks before it asks
        path = urllib.parse.urlsplit(self.path).path
        self._logline = one_line("OPTIONS " + path, 120)
        self.incoming.free()
        if path.startswith("/card") and \
                client_allowed(self.client_address[0]):
            self.card_head(204)
        else:
            self.err(405, "wrong method")

    def do_POST(self):
        self.dispatch("POST")

    # ---- the PSP space inside Silence (this laptop only) -----------------

    def send_json(self, status, obj):
        body = json.dumps(obj).encode("ascii")
        try:
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(body)
        except OSError:
            pass

    def local_psp(self, method):
        """GET and POST /local/psp: no pairing key, but only for a program on
        this laptop.  A web page cannot send the X-Novid-Local header here
        (no CORS), and the Host check stops names that point to 127.0.0.1."""
        port = self.server.server_address[1]
        if self.client_address[0] != "127.0.0.1" or \
                self.headers.get_all("Host") not in (
                    ["127.0.0.1:%d" % port], ["localhost:%d" % port]) or \
                self.headers.get_all("X-Novid-Local") != ["1"]:
            self.send_json(403, {"error": "forbidden"})
            return
        try:
            if method == "POST":
                self._local_change()
            self.send_json(200, self._local_state())
        except RelayError as e:
            self.send_json(e.status, {"error": str(e)})
        except (BrokenPipeError, ConnectionResetError, socket.timeout):
            pass
        except Exception as e:
            sys.stderr.write("internal error in /local/psp: %s\n"
                             % type(e).__name__)
            self.send_json(500, {"error": "internal relay error"})

    def add_door(self, method, path, q):
        """The page "Add games", for this laptop's own browser only."""
        relay_, port = self.server.relay, self.server.server_address[1]
        if self.client_address[0] != "127.0.0.1" or \
                self.headers.get_all("Host") not in (
                    ["127.0.0.1:%d" % port], ["localhost:%d" % port]) or \
                self.headers.get("Sec-Fetch-Site") == "cross-site" or \
                path == "/local/add" and \
                self.headers.get_all("X-Novid-Local") != ["1"]:
            self.send_json(403, {"error": "forbidden"})
            return
        if relay_.arrivals is None or path == "/add-games" and method != "GET":
            self.send_json(405, {"error": "not here"})
            return
        try:
            if path == "/add-games":
                page = add.page(os.path.join(relay_.base, "add"),
                                os.path.join(relay_.base, "card"))
                self.send_response(200)
                for name, value in (
                        ("Content-Type", "text/html; charset=utf-8"),
                        ("Content-Length", str(len(page))),
                        ("Cache-Control", "no-store"),
                        ("X-Content-Type-Options", "nosniff"),
                        ("X-Frame-Options", "DENY"),
                        ("Referrer-Policy", "no-referrer"),
                        ("Connection", "close")):
                    self.send_header(name, value)
                self.end_headers()
                self.wfile.write(page)
                return
            if method == "POST":
                try:
                    name = json.loads(self.read_body().decode("utf-8"))["take"]
                except (ValueError, KeyError, TypeError):
                    raise RelayError("not JSON", 400) from None
                relay_.arrivals.tapped(str(name))
            relay_.arrivals.opened()
            after = (q.get("n") or ["0"])[0]
            d = relay_.arrivals.state(int(after) if after.isdigit() else 0)
            seen, _, app = relay_.psp_seen
            d.update(sites=relay_.sites(""), psp=seen, app=app, games=[
                r["title"] for r in relay_.catalog()
                if not r["title"].lower().startswith("any engine")])
            self.send_json(200, d)
        except RelayError as e:
            self.send_json(e.status, {"error": str(e)})
        except (BrokenPipeError, ConnectionResetError, socket.timeout):
            pass
        except Exception as e:
            sys.stderr.write("internal error in %s: %s\n"
                             % (path, type(e).__name__))
            self.send_json(500, {"error": "internal relay error"})

    def _local_change(self):
        try:
            asked = json.loads(self.read_body().decode("utf-8"))
        except ValueError:
            raise RelayError("not JSON", 400) from None
        rules = {"screen_enabled": ("screen_enabled", (True, False)),
                 "voice": ("voice", (True, False)),
                 "card": ("card_page", (True, False)),
                 "chat": ("ai_mode", ("silence", "auto"))}
        if not isinstance(asked, dict) or not asked or set(asked) - set(rules):
            raise RelayError("send screen_enabled, voice, card or chat", 400)
        values = {}
        for name, value in asked.items():
            key, allowed = rules[name]
            if not any(type(value) is type(a) and value == a for a in allowed):
                raise RelayError("%s must be %s" % (name, " or ".join(
                    json.dumps(a) for a in allowed)), 400)
            values[key] = value
        def with_choice(settings):         # what the file says at this moment
            before = chat_mode(settings)
            if values.get("ai_mode") == "silence" and before != "silence":
                values["ai_mode_before"] = before
            elif values.get("ai_mode") == "auto":  # back to the owner's choice
                if before == "silence":
                    before = settings.get("ai_mode_before")
                if before in ("local", "claude"):
                    values["ai_mode"] = before
                values["ai_mode_before"] = ""      # used once, never again
            return values
        relay_ = self.server.relay
        try:
            relay_.cfg.change(with_choice)
        except OSError:
            raise RelayError("config.json could not be saved", 500) from None

    def _local_state(self):
        relay_ = self.server.relay
        seen, address, app = relay_.psp_seen
        try:
            rows = relay_.catalog()
        except (OSError, ValueError, csv.Error):
            rows = []
        return {
            "version": VERSION,
            "psp": {"last_seen": seen, "address": address, "app": app,
                    "watching_screen": relay_.screen.watching()},
            "web": {"on": relay_.cfg.get("web_enabled") is True,
                    "locked": relay_.web.is_locked()},
            "screen_enabled": relay_.cfg.get("screen_enabled") is True,
            "voice": {"on": relay_.cfg.get("voice") is True,
                      "ready": relay_.ears is not None and
                      not relay_.ears.missing()},
            "card": {"on": relay_.cfg.get("card_page") is True,
                     "ready": relay_.cards is not None},
            "chat": relay_.claude.mode(),
            "games": [{"id": r["id"], "title": r["title"], "by": r["author"],
                       "kind": r["category"], "size": size_words(r["size_kb"])}
                      for r in rows],
        }

    # ---- PC-AI.html, on the memory card and on phones -----------------

    def card_head(self, status, kind="text/plain; charset=utf-8", size=None):
        """A page from a card has no address of its own ("null"); the one on
        a phone has one of this computer's.  No other page may read what is
        answered here, and without a card's key it would be of no use."""
        asks = self.headers.get("Origin") or ""
        ours = asks == "null" or asks.startswith("http://") and \
            asks[7:] in self.server.relay.hosts()
        ours = [("Access-Control-Allow-Origin", asks), ("Vary", "Origin"),
                ("Access-Control-Allow-Headers", "Content-Type"),
                ("Access-Control-Allow-Private-Network", "true")
                ] if ours and self.path.startswith("/card") else []
        self.send_response(status)
        self.send_header("Content-Type", kind)
        if size is not None:
            self.send_header("Content-Length", str(size))
        for name, value in ours + [
                ("Cache-Control", "no-store"), ("Connection", "close"),
                ("X-Content-Type-Options", "nosniff"),
                ("X-Frame-Options", "DENY"),
                ("Referrer-Policy", "no-referrer")]:
            self.send_header(name, value)
        self.end_headers()

    def card_door(self, method, path, q):
        relay_ = self.server.relay
        if not client_allowed(self.client_address[0]):
            self.err(403, "forbidden: LAN clients only")
            return
        if relay_.cards is None or relay_.cfg.get("card_page") is not True:
            self.card_head(503)
            return
        try:
            if path == "/pc-ai" and method == "GET":
                page = relay_.card_file(None)
                self.card_head(200, "text/html; charset=utf-8", len(page))
                self.wfile.write(page)
                return
            ident = (q.get("id") or [""])[0]
            if method == "GET" and path == "/card":
                line = relay_.cards.hello(ident, (q.get("said") or [""])[0], {
                    "hosts": relay_.hosts(self.connection.getsockname()[0]),
                    "hears": relay_.hears()})
                self.card_head(200, size=len(line))
                self.wfile.write(line)
                return
            if method != "POST":
                self.card_head(405)
                return
            spoken = path == "/card/voice"
            relay_.cards.both(ident)       # a card on the list, before it may
            d, sound = relay_.cards.take(  #   send half a megabyte
                ident, self.read_body(CARD_SOUND if spoken else CARD_BODY))
            if not self.server.shown(self.connection, ident):
                self.card_head(503)
                return
            if d.get("ready") is True and not spoken:
                CardTalk(self, relay_.cards, ident, d).send("done")
                relay_.claude.warm(ident)  # only for a page that has the key
                return
            if not relay_.cards.busy.acquire(timeout=4):
                self.card_head(503)
                return
            talk = CardTalk(self, relay_.cards, ident, d)
            try:
                if spoken:
                    self.card_voice(talk, sound)
                else:
                    self.card_ask(talk, ident, d)
            except RelayError as e:
                talk.send("fail", x=one_line(e, 160))
            finally:
                talk.over = True
                relay_.cards.busy.release()
        except card.Again:
            self.card_head(401)
        except card.Refused:
            time.sleep(0.5)                # slow down guessing
            self.card_head(403)
        except RelayError as e:
            self.card_head(e.status)
        except OSError:
            pass

    def card_ask(self, talk, ident, d):
        text = str(d.get("q") or "").strip()
        conv = re.sub(r"[^A-Za-z0-9]", "", str(d.get("talk") or ""))[:24]
        if not text or not conv:
            raise RelayError("no question arrived", 400)
        reply = self.server.relay.claude.ask(ident + "." + conv, text, talk)
        if not talk.begun:                 # it came in one piece
            who, _, words = reply.partition("] ")
            talk(who.lstrip("["), words)
        elif reply.endswith("ask me to continue]"):
            talk.send("word", x="\n\n*Cut off here. Ask me to go on.*")
        talk.send("done", by=talk.by)

    def card_voice(self, talk, sound):
        relay_ = self.server.relay
        if not relay_.hears():
            raise RelayError("voice is switched off on the Toughbook", 503)
        try:
            talk.send("said", x=voice.heard(relay_.ears, sound, relay_.note))
        except voice.Deaf as e:
            raise RelayError(str(e), 503) from None

    def ep_card_file(self, q):
        """For the PSP: the page for its own memory card.  look=1: only what
        it would get (size, check number, name)."""
        relay_ = self.server.relay
        if not self.trusted:
            raise RelayError("only over the protected link", 403)
        if relay_.cards is None or relay_.cfg.get("card_page") is not True:
            raise RelayError("no page for the card", 404)
        try:
            page = relay_.card_file(self.who)
        except (OSError, ValueError):
            raise RelayError("the page for the card is not installed",
                             404) from None
        if (q.get("look") or [""])[0] == "1":
            self.ok("%d|%08x|PC-AI.html" % (len(page), zlib.crc32(page)))
            return
        self._send_file_headers(len(page), "PC-AI.html")
        self.wfile.write(page)

    # ---- endpoints ------------------------------------------------------

    def ep_ping(self, q):
        relay_ = self.server.relay
        if self.trusted and relay_.cfg.get("web_enabled") is True:
            relay_.web.warm()              # WEB opens without waiting
        if self.trusted and relay_.movies is not None:
            relay_.movies.soon()           # and so does the first film
        if self.who:
            relay_.may_talk(self.app_name())
        self.ok("%d\n%s\nrelay %s" % (
            time.time(), time.strftime("%Y-%m-%d %H:%M:%S"), VERSION))

    def ep_claude(self, q):
        text = self.read_body().decode("utf-8", "replace").strip()
        if not text:
            raise RelayError("empty message", 400)
        ai = self.server.relay.claude
        way = self.headers.get("X-AE-Stream")
        if way not in ("1", "2"):                       # app 6.1 and before
            reply = ai.ask(self.conv_id(), text)
            got = self.server.relay.on_card(self.app_name())
            if got:
                reply += ("\n\n(To see pictures and the Toughbook's screen: PS "
                          "button at the bottom left, Yes. Then in the PSP "
                          "menu: Game, Memory Stick, ANY Engine v%s.)" % got)
            self.ok(wrap_prose(reply))
            return
        wish = spoken_wish(text)
        if wish:                           # done at once, no AI needed
            say, go = wish
            self.go = go
            self.ok("[Toughbook] " + say)
            return
        talk = Talk(self, way == "2")
        try:
            reply = ai.ask(self.conv_id(), text, talk)
        except RelayError as e:
            if talk.opened and not talk.begun:
                talk.step(str(e), "!")
                return
            if talk.begun or talk.gone:
                talk.end("\n[cut off: %s]" % one_line(e, 80))
                return
            raise
        finally:
            talk.over = True
        if not talk.begun:                 # it came in one piece
            if talk.opened:
                who, _, words = reply.partition("] ")
                talk(who.lstrip("["), words)
                talk.end()
                return
            self.ok(wrap_prose(reply))
        elif reply.endswith("]") and "\n[" in reply:
            talk.end(reply[reply.rindex("\n["):])     # cut off, or a note
        else:
            talk.end()

    def ep_ai(self, q):
        """Who answers now; warm=1: the chat was opened."""
        ai = self.server.relay.claude
        if (q.get("warm") or [""])[0] == "1":
            ai.warm(self.conv_id())
            if self.who:
                self.server.relay.may_talk(self.app_name())
            ai.mac.ready(MAC_AI_WAIT)
        self.ok("who=" + one_line(ai.answering(), 40))

    def ep_claude_reset(self, q):
        self.read_body()
        self.server.relay.claude.reset(self.conv_id())
        self.ok("reset")

    def conv_id(self):
        cid = re.sub(r"[^A-Za-z0-9_.-]", "",
                     self.headers.get("X-AE-Conv") or "")[:32]
        return "%s.%s" % (self.seat, cid or "default")    # nobody else's talk

    def app_name(self):
        return one_line(self.headers.get("X-AE-App") or "", 40)

    def ep_catalog(self, q):
        relay_ = self.server.relay
        rows = relay_.catalog()
        got = relay_.on_card(self.app_name())
        late = "" if got else relay_.newer_app(self.app_name())
        lines = [str(len(rows) + bool(late))]
        if late:
            # its owner once chose "later", so it stands in GAMES, too: there
            # they look for it (a line has room for 28 letters)
            lines.append("|".join((
                NEW_APP, "%s: SETUP, Update, X" % late.split()[1],
                "the new version is ready", "update", "", "")))
        for r in rows:
            if got and relay_._app_number(r["title"]):
                r = dict(r, title="v%s is on the card: PS button, Yes" % got,
                         license_note="Leave this app: PS button (bottom left)"
                         ", Yes. Then PSP menu: Game, Memory Stick")
            lines.append("|".join([r["id"], r["title"], r["author"],
                                   r["category"], str(r["size_kb"]),
                                   r["license_note"]]))
        self.ok("\n".join(lines))

    def _send_file_headers(self, length, name):
        self.send_response(200)
        self.send_header("Content-Type", "application/octet-stream")
        self.send_header("Content-Length", str(length))
        self.send_header("X-AE-Name", name)
        self.send_header("Connection", "close")
        self.end_headers()

    def ep_read(self, q):
        self.web_gate()
        url = (q.get("url") or [""])[0].strip()
        if not url:
            raise RelayError("missing url parameter", 400)
        final, ctype, data = fetch_page(url)
        kind = ctype.split(";")[0].strip().lower()
        if kind and not (kind.startswith("text/") or "html" in kind or
                         "xml" in kind):
            raise RelayError("not a text page (%s)" % one_line(kind, 40), 415)
        m = re.search(r"charset=([\w.:-]+)", ctype, re.I) or \
            re.search(rb"<meta[^>]+charset=[\"']?([\w.:-]+)",
                      data[:4096], re.I)
        enc = m.group(1) if m else "utf-8"
        if isinstance(enc, bytes):
            enc = enc.decode("ascii", "ignore")
        if not WEB_TEXTS.match(enc):       # some others take minutes to read
            enc = "utf-8"
        try:
            html = data.decode(enc, "replace")
        except LookupError:
            html = data.decode("utf-8", "replace")
        if kind == "text/plain":
            title, text = "", html
        else:
            title, text = html_to_text(html)
        body = wrap_prose(text)
        truncated = len(data) >= MAX_READ_HTML
        if len(body) > MAX_READ_TEXT:
            body = body[:MAX_READ_TEXT]
            body = body[:body.rfind("\n")] if "\n" in body else body
            truncated = True
        if truncated:
            body += "\n[truncated]"
        self.ok(one_line(title, WRAP) + "\n" + body)

    def send_file(self, path, ctype, name):
        size = os.path.getsize(path)
        with open(path, "rb") as f:
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(size))
            self.send_header("X-AE-Name", name)
            self.send_header("Connection", "close")
            self.end_headers()
            left = size
            while left > 0:
                chunk = f.read(min(65536, left))
                if not chunk:
                    break
                self.wfile.write(chunk)
                left -= len(chunk)
        self.close_connection = True

    def ep_music_list(self, q):
        music = self.server.relay.music
        tracks = music.scan()
        lines = [str(len(tracks))]
        for t in tracks:
            lines.append("|".join([
                t["id"], t["title"], t["artist"], t["album"],
                str(t["seconds"]), str(music.download_kb(t))]))
        self.ok("\n".join(lines))

    def ep_music_get(self, q):
        music = self.server.relay.music
        track = music.find((q.get("id") or [""])[0])
        if track is None:
            raise RelayError("unknown music id", 404)
        path = music.playable(track)
        self.send_file(path, "audio/mpeg", track["id"] + ".mp3")

    def ep_cover(self, q):
        relay_ = self.server.relay
        kind = (q.get("kind") or [""])[0]
        cid = (q.get("id") or [""])[0]
        try:
            size = int((q.get("size") or ["64"])[0])
        except ValueError:
            size = 0
        if size not in COVER_SIZES:
            raise RelayError("size must be 32, 64 or 96", 400)
        if kind == "music":
            track = relay_.music.find(cid)
            if track is None:
                raise RelayError("unknown music id", 404)
            stamp = "%d" % track["mtime"]
        elif kind == "game":
            entry = next((r for r in relay_.catalog() if r["id"] == cid),
                         None)
            if entry is None:
                raise RelayError("unknown catalog id", 404)
            if entry["icon_url"]:
                stamp = hashlib.sha1(
                    entry["icon_url"].encode("utf-8")).hexdigest()[:8]
            else:   # ICON0.PNG of the downloaded EBOOT.PBP
                stamp = "pbp" + hashlib.sha1(
                    entry["url"].encode("utf-8")).hexdigest()[:8]
        else:
            raise RelayError("kind must be music or game", 400)
        want = size * size * 4
        cdir = os.path.join(relay_.cache_dir, "cover")
        cpath = os.path.join(cdir, "%s-%s-%d-%s.rgba" % (
            kind, hashlib.sha1(cid.encode("utf-8")).hexdigest()[:12],
            size, stamp))
        rgba, source = None, "art"
        with relay_.cover_lock:
            try:
                with open(cpath, "rb") as f:
                    rgba = f.read(want + 1)
            except OSError:
                rgba = None
            if rgba is None or len(rgba) != want:
                rgba = None
                data = None
                if kind == "music":
                    data = read_audio(track["path"], want_art=True)[1]
                elif entry["icon_url"] and \
                        time.time() - relay_.icon_fail.get(cid, 0) > 600:
                    try:
                        resp = open_download(entry["icon_url"], timeout=15)
                        try:
                            data = resp.read(MAX_ART_BYTES + 1)
                        finally:
                            resp.close()
                        if len(data) > MAX_ART_BYTES:
                            data = None
                    except (RelayError, OSError,
                            http.client.HTTPException):
                        data = None
                    if not data:
                        relay_.icon_fail[cid] = time.time()
                elif not entry["icon_url"]:
                    # 144x80 icon: letterboxed into the square, not cropped
                    icon = relay_.games.icon0(entry)
                    if icon:
                        rgba = image_fit_rgba(icon, size)
                if data:
                    rgba = image_to_rgba(data, size)
                if rgba is not None:
                    try:
                        os.makedirs(cdir, exist_ok=True)
                        tmp = cpath + ".tmp"
                        with open(tmp, "wb") as f:
                            f.write(rgba)
                        os.replace(tmp, cpath)
                    except OSError:
                        pass
        if rgba is None:  # never fail: generated tile (not cached on disk)
            rgba, source = placeholder_rgba(kind + ":" + cid, size), \
                "placeholder"
        self.send_response(200)
        self.send_header("Content-Type", "application/octet-stream")
        self.send_header("Content-Length", str(len(rgba)))
        self.send_header("X-AE-Cover", source)
        self.send_header("X-AE-Size", str(size))
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(rgba)

    # ---- game installs ---------------------------------------------------

    def _game(self, q):
        relay_, cid = self.server.relay, (q.get("id") or [""])[0]
        late = cid == NEW_APP and relay_.newer_app(self.app_name())
        if late:
            raise RelayError(late, 409)
        entry = relay_.entry(cid)
        man, d = relay_.games.prepare(entry)
        return relay_, entry, man, d

    def ep_get_manifest(self, q):
        relay_, entry, man, _ = self._game(q)
        got = relay_.on_card(self.app_name())
        if got and relay_._app_number(entry["title"]):
            raise RelayError("it is on the card. PS button, Yes, then Game, "
                             "Memory Stick, ANY Engine v%s" % got, 409)
        lines = [man["folder"], str(len(man["files"]))]
        for f in man["files"]:
            lines.append("%s|%d" % (f["path"], f["size"]))
        self.ok("\n".join(lines))

    def ep_get_file(self, q):
        relay_, entry, man, d = self._game(q)
        # parse_qs turned '+' into ' '; a client that left '+' unescaped
        # meant a literal '+', so try the %-decoding alone as well
        want = (q.get("path") or [""])[0]
        raw = [urllib.parse.unquote(v.partition("=")[2]) for v in
               urllib.parse.urlsplit(self.path).query.split("&")
               if v.partition("=")[0] == "path"]
        if not want and not raw:
            raise RelayError("missing path parameter", 400)
        f = relay_.games.find(man, [want] + raw[:1])
        if f is None:
            raise RelayError("file not in manifest", 404)
        path = relay_.games.stored(d, f)
        name = re.sub(r"[^A-Za-z0-9_.-]", "_", f["path"].rsplit("/", 1)[-1])
        began = time.monotonic()
        try:
            self.send_file(path, "application/octet-stream", name[:48])
        except FileNotFoundError:
            raise RelayError("cached game is incomplete; try again", 500)
        took = max(0.1, time.monotonic() - began)
        relay_.note("%s for the PSP: %d KB in %.0f s, %.0f KB/s" % (
            one_line(entry["title"], 40), f["size"] // 1024, took,
            f["size"] / took / 1024))
        fresh = re.match(r"(?i)any engine v?(\d+\.\d+)$", entry["title"])
        if fresh and f["path"].upper() == "EBOOT.PBP":
            relay_.tell(app_fetched=fresh.group(1))   # it is on its card now

    def ep_game_info(self, q):
        relay_, entry, man, d = self._game(q)
        eboot = relay_.games.eboot(man, d)
        try:
            sfo = parse_sfo(pbp_read(eboot, "PARAM.SFO", MAX_SFO_BYTES)) \
                if eboot else None
        except (OSError, ValueError, struct.error):
            sfo = None
        if not sfo:
            raise RelayError("EBOOT.PBP has no readable PARAM.SFO", 415)

        def field(*keys):
            for k in keys:
                v = sfo.get(k)
                if v not in (None, ""):
                    return one_line(str(v), 128)
            return ""
        self.ok("title=%s\ndisc_id=%s\ncategory=%s\nversion=%s" % (
            field("TITLE") or entry["title"], field("DISC_ID"),
            field("CATEGORY"), field("APP_VER", "DISC_VERSION")))

    # ---- remote browser and laptop screen --------------------------------

    def screen_gate(self, user_input=False):
        """Whoever sees the screen can use the whole computer: that takes the
        PIN as well, unless the owner decided otherwise ("screen_pin").  True
        when it was needed."""
        pin = self.server.relay.cfg.get("screen_pin") is not False
        self.web_gate(user_input=user_input, pin=pin)
        return pin or not self.trusted

    def web_gate(self, allow_locked=False, user_input=False, pin=False):
        """ERR web disabled / ERR locked, else the WebBrowser.  Every address
        has to type the PIN itself; user_input keeps it unlocked.  A device
        with its own key needs no PIN, except for signed-in windows (pin)."""
        relay_ = self.server.relay
        cfg = relay_.cfg
        if cfg.get("web_enabled") is not True:
            raise RelayError("web disabled", 403)
        clients = cfg.get("web_clients") or []
        if isinstance(clients, str):
            clients = [clients]
        ip = self.client_address[0]
        if clients and not ip_in_list(ip, clients):
            if ip not in relay_.web_refused and len(relay_.web_refused) < 64:
                relay_.web_refused.add(ip)
                if not getattr(self.server, "quiet", False):
                    sys.stderr.write("web: %s is not in web_clients\n" % ip)
            raise RelayError("web disabled", 403)
        web = relay_.web
        if not allow_locked and (pin or not self.trusted) and \
                web.is_locked(self.seat):
            self._pin_popup()
            raise RelayError("locked", 423)
        if user_input:
            web.note(self.seat)
        return web

    def _pin_popup(self, again=False):
        """The PSP found WEB locked: show the PIN on the laptop's screen.

        Once per visit: a PSP that only keeps asking gets no second window,
        unless its owner wants the PIN again (`again`).  At most once every
        PIN_POPUP_GAP seconds; "pin_popup": false in config.json turns it
        off. Never blocks or fails the request."""
        relay_ = self.server.relay
        if relay_.cfg.get("pin_popup") is False:
            return
        now, ip = time.time(), self.seat
        with PIN_POPUP_LOCK:
            if not again and \
                    now - relay_.pin_shown.get(ip, 0.0) < PIN_POPUP_QUIET:
                relay_.pin_shown[ip] = now
                return
            if now - getattr(relay_, "pin_popup_at", 0.0) < PIN_POPUP_GAP:
                return
            relay_.pin_popup_at = now
        cmd = pin_popup_command()
        if not cmd:
            return
        try:
            proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL,
                                    stdout=subprocess.DEVNULL,
                                    stderr=subprocess.DEVNULL,
                                    creationflags=getattr(
                                        subprocess, "CREATE_NO_WINDOW", 0))
        except (OSError, ValueError):
            return
        with PIN_POPUP_LOCK:
            relay_.pin_shown[ip] = now
            relay_.pin_windows = [p for p in relay_.pin_windows + [proc]
                                  if p and p.poll() is None]

    def _close_pin_windows(self):
        """The PIN was accepted: take away the windows that showed it, so
        the PSP can see the laptop's screen.  Never holds up the answer."""
        relay_ = self.server.relay
        with PIN_POPUP_LOCK:
            relay_.pin_shown.pop(self.seat, None)
            windows, relay_.pin_windows = relay_.pin_windows, []
        for proc in windows:
            threading.Thread(target=close_pin_window, args=(proc,),
                             daemon=True).start()

    def _web_body(self):
        return self.read_body().decode("utf-8", "replace")

    def _num(self, q, name):
        try:
            v = float((q.get(name) or [""])[0])
        except ValueError:
            v = float("nan")
        if v != v or abs(v) > 1e6:
            raise RelayError("bad %s parameter" % name, 400)
        return v

    def ep_web_open(self, q):
        web = self.web_gate(user_input=True)
        self.ok(web.open(self._web_body()))

    def ep_web_frame(self, q):
        web = self.web_gate()
        try:
            since = int((q.get("since") or ["-1"])[0])
        except ValueError:
            raise RelayError("bad since parameter", 400)
        got = web.frame(since)
        if got is None:
            return self._send_picture(None, web.seq)
        data, seq, url, title = got
        self._send_picture(data, seq, (
            ("X-AE-Url", ascii_url(url)),
            ("X-AE-Title", one_line(title, WEB_MAX_TEXT_FIELD))))

    def _send_picture(self, data, seq, extra=()):
        """A JPEG frame, or 204 when there is nothing new (data None)."""
        self.send_response(200 if data else 204)
        if data:
            self.send_header("Content-Type", "image/jpeg")
        self.send_header("Content-Length", str(len(data or b"")))
        self.send_header("X-AE-Seq", str(seq))
        for name, value in extra:
            self.send_header(name, value)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "close")
        self.end_headers()
        if data:
            self.wfile.write(data)

    def ep_web_click(self, q):
        web = self.web_gate(user_input=True)
        self.read_body()
        web.click(self._num(q, "x"), self._num(q, "y"))
        self.ok()

    def ep_web_scroll(self, q):
        web = self.web_gate(user_input=True)
        self.read_body()
        web.scroll(int(self._num(q, "dy")))
        self.ok()

    def ep_web_type(self, q):
        web = self.web_gate(user_input=True)
        web.type_text(self._web_body())
        self.ok()

    def ep_web_key(self, q):
        web = self.web_gate(user_input=True)
        self.read_body()
        web.key((q.get("k") or [""])[0])
        self.ok()

    def ep_web_back(self, q):
        web = self.web_gate(user_input=True)
        self.read_body()
        web.history(-1)
        self.ok()

    def ep_web_forward(self, q):
        web = self.web_gate(user_input=True)
        self.read_body()
        web.history(1)
        self.ok()

    def ep_web_reload(self, q):
        web = self.web_gate(user_input=True)
        self.read_body()
        web.reload()
        self.ok()

    def ep_web_mode(self, q):
        web = self.web_gate(user_input=True)
        self.read_body()
        web.set_mode((q.get("m") or [""])[0])
        self.ok()

    def ep_web_state(self, q):
        web = self.web_gate(allow_locked=True)
        sheet = q.get("pin") == ["1"]   # its PIN sheet was opened
        locked, url, title, mode = web.state(
            self.seat, self.trusted and not sheet)
        if locked:
            self._pin_popup(again=sheet)
        self.ok("locked=%d\nurl=%s\ntitle=%s\nmode=%s" % (
            locked, ascii_url(url), one_line(title, WEB_MAX_TEXT_FIELD),
            mode))

    def ep_web_unlock(self, q):
        web = self.web_gate(allow_locked=True)
        try:
            web.unlock(self._web_body(), self.seat, self.trusted)
        except RelayError:
            self._pin_popup(again=True)
            raise
        self._close_pin_windows()
        self.ok()

    def ep_live(self, q):
        """Picture, sound and buttons over this one connection."""
        relay_ = self.server.relay
        if live is None or self.who is None:
            raise RelayError("only over the protected link", 403)

        def word(name):
            return (q.get(name) or [""])[0]
        src, rate, pin = word("src"), 22050, not self.trusted
        if src == "web":
            source = live.WebSource(self.web_gate(user_input=True),
                                    word("url")[:2000])
        elif src in WINDOWS:
            self.web_gate(pin=True, user_input=True)
            pin = True
            if not relay_.web.watched:
                relay_.web.stop("another window")   # one Chrome at a time
            source = live.WebSource(relay_.window(src))
        elif src in ("desk", "spotify"):
            state = relay_.screen.info()[2]    # no PIN for what is off
            if state in ("off", "stopped") and \
                    relay_.cfg.get("web_enabled") is True:
                status, words = relay_.screen.ERRORS[state]
                raise RelayError(words, status)
            pin = self.screen_gate(user_input=True)
            source = live.DeskSource(relay_.screen, screen_box,
                                     src if src == "spotify" else "")
            rate = 44100 if src == "spotify" else rate
        elif src == "movie":
            pin = False
            if not find_ffmpeg():
                raise RelayError("films need ffmpeg on the Toughbook", 503)
            try:
                source = live.MovieSource(
                    relay_.movies, word("id"),
                    self._num(q, "at") if "at" in q else None)
            except live.Closed as e:
                raise RelayError(str(e), 404) from None
        else:
            raise RelayError("unknown source", 404)
        if word("sound") == "0":
            rate = 0
        self.send_response(200)
        self.send_header("Content-Type", "application/x-novid-live")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        relay_.show(self.seat, self.connection, source, rate, self.who, src,
                    self.headers.get("X-AE-App") or "", word("patch") == "1",
                    pin)

    def ep_voice(self, q):
        """Somebody holds a button on the PSP and talks: the sound comes up
        while it is spoken, the words go down."""
        relay_ = self.server.relay
        if live is None or self.who is None:
            raise RelayError("only over the protected link", 403)
        if relay_.cfg.get("voice") is not True:
            raise RelayError("voice typing is switched off on the Toughbook",
                             403)
        why = relay_.ears.missing() if relay_.ears is not None else \
            "voice typing is not installed on the Toughbook yet"
        if why:
            raise RelayError(why, 503)
        self.send_response(200)
        self.send_header("Content-Type", "application/x-novid-live")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.flush()
        place = one_line((q.get("for") or [""])[0], 8)
        voice.listen(live.Pipe(self.connection), relay_.ears, spoken_wish,
                     relay_.note, place,
                     () if place in ("text", "desk") else likely_wishes())

    def ep_movies(self, q):
        if live is None:
            raise RelayError("films need novid_live.py", 503)
        rows = self.server.relay.movies.rows()
        self.server.relay.movies.warm()
        self.ok("\n".join([str(len(rows))] + ["|".join(
            [i, one_line(t, 80), one_line(d, 40), str(mb), str(at), str(end)])
            for i, t, d, mb, at, end in rows]))

    def ep_sites(self, q):
        rows = self.server.relay.sites((q.get("kind") or [""])[0])
        self.ok("\n".join([str(len(rows))] + ["|".join(r[1:])
                                              for r in rows]))

    def ep_screen_state(self, q):
        self.screen_gate()
        self.ok("%d %d\n%s" % self.server.relay.screen.info())

    def ep_screen_frame(self, q):
        self.screen_gate()
        x, y, z = (self._num(q, name) if name in q else default
                   for name, default in (("x", 500), ("y", 500), ("z", 1)))
        try:
            since = int((q.get("seq") or ["-1"])[0])
        except ValueError:
            raise RelayError("bad seq parameter", 400)
        self._send_picture(*self.server.relay.screen.frame(x, y, z, since))

    def ep_sp_now(self, q):
        self.ok(self.server.relay.spotify.now())

    def ep_sp_playlists(self, q):
        self.ok(self.server.relay.spotify.playlists())

    def _sp_control(self, action):
        self.read_body()
        self.ok(self.server.relay.spotify.control(action))

    def ep_sp_play(self, q):
        self._sp_control("play")

    def ep_sp_pause(self, q):
        self._sp_control("pause")

    def ep_sp_next(self, q):
        self._sp_control("next")

    def ep_sp_prev(self, q):
        self._sp_control("prev")

    def ep_sp_playlist(self, q):
        self.read_body()
        pid = (q.get("id") or [""])[0]
        self.ok(self.server.relay.spotify.play_playlist(pid))


ROUTES = {
    ("GET", "/ping"): Handler.ep_ping,
    ("POST", "/claude"): Handler.ep_claude,
    ("GET", "/ai"): Handler.ep_ai,
    ("POST", "/claude/reset"): Handler.ep_claude_reset,
    ("GET", "/catalog"): Handler.ep_catalog,
    ("GET", "/read"): Handler.ep_read,
    ("GET", "/music/list"): Handler.ep_music_list,
    ("GET", "/music/get"): Handler.ep_music_get,
    ("GET", "/cover"): Handler.ep_cover,
    ("GET", "/spotify/now"): Handler.ep_sp_now,
    ("GET", "/spotify/playlists"): Handler.ep_sp_playlists,
    ("POST", "/spotify/play"): Handler.ep_sp_play,
    ("POST", "/spotify/pause"): Handler.ep_sp_pause,
    ("POST", "/spotify/next"): Handler.ep_sp_next,
    ("POST", "/spotify/prev"): Handler.ep_sp_prev,
    ("POST", "/spotify/playlist"): Handler.ep_sp_playlist,
    ("GET", "/get/manifest"): Handler.ep_get_manifest,
    ("GET", "/get/file"): Handler.ep_get_file,
    ("GET", "/game/info"): Handler.ep_game_info,
    ("POST", "/web/open"): Handler.ep_web_open,
    ("GET", "/web/frame"): Handler.ep_web_frame,
    ("POST", "/web/click"): Handler.ep_web_click,
    ("POST", "/web/scroll"): Handler.ep_web_scroll,
    ("POST", "/web/type"): Handler.ep_web_type,
    ("POST", "/web/key"): Handler.ep_web_key,
    ("POST", "/web/back"): Handler.ep_web_back,
    ("POST", "/web/forward"): Handler.ep_web_forward,
    ("POST", "/web/reload"): Handler.ep_web_reload,
    ("POST", "/web/mode"): Handler.ep_web_mode,
    ("GET", "/web/state"): Handler.ep_web_state,
    ("POST", "/web/unlock"): Handler.ep_web_unlock,
    ("GET", "/live"): Handler.ep_live,
    ("GET", "/movies"): Handler.ep_movies,
    ("GET", "/voice"): Handler.ep_voice,
    ("GET", "/card/file"): Handler.ep_card_file,
    ("GET", "/sites"): Handler.ep_sites,
    ("GET", "/screen/state"): Handler.ep_screen_state,
    ("GET", "/screen/frame"): Handler.ep_screen_frame,
}


THIS_PC = "127.0.0.1"


class Place:
    """One connection.  `of` says whose it is: THIS_PC, the device that showed
    its key, or None as long as nobody showed one."""

    def __init__(self, request, ip, of):
        self.request = self.sock = request       # sock: with TLS around it
        self.ip, self.of = ip, of


class RelayServer(ThreadingHTTPServer):
    """Nobody without a key can keep the others out.  This computer has places
    of its own, and so has every device from the moment it shows its key.
    Everybody else waits in one room, and not for long.  When that is full,
    a newcomer gets the place of the address that holds the most of them,
    and only at last that of an address that has shown a key before."""
    daemon_threads = True
    allow_reuse_address = os.name != "nt"  # there it lets others share the port
    request_queue_size = MOST_AT_ONCE

    def __init__(self, *args, **more):
        self.places, self.placing = {}, threading.Lock()   # oldest first
        self.known = {}                    # addresses that have shown a key
        super().__init__(*args, **more)

    def server_bind(self):
        """On Windows no other program may take this port over or listen beside
        this one.  After a restart it can be busy for a while with connections
        that still end."""
        if os.name != "nt":
            return super().server_bind()
        only, end = socket.SO_EXCLUSIVEADDRUSE, time.monotonic() + 20
        self.socket.setsockopt(socket.SOL_SOCKET, only, 1)
        while True:
            try:
                return super().server_bind()
            except OSError:
                if time.monotonic() > end:
                    break
                time.sleep(0.5)
        self.socket.setsockopt(socket.SOL_SOCKET, only, 0)
        return super().server_bind()       # Windows' own rule: only this user

    def listens(self, request):
        """Is this one of the computer's addresses that are to be answered?"""
        want = self.relay.cfg.get("listen")
        want = [want] if isinstance(want, str) else want or []
        mine = request.getsockname()[0]
        return "*" in want or mine in want or mine == "127.0.0.1"

    def verify_request(self, request, client_address):
        """Before anything is read, and before it costs a thread."""
        try:
            return client_allowed(client_address[0]) and self.listens(request)
        except OSError:                    # gone already
            return False

    def handle_error(self, request, client_address):
        """A connection that breaks off is no fault of this program."""
        if not isinstance(sys.exception(), OSError):
            super().handle_error(request, client_address)

    def process_request(self, request, client_address):
        if not self._enter(request, client_address[0]):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except BaseException:              # no thread to be had
            self._leave(request)
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._leave(request)

    def _enter(self, request, ip):
        """A place for this connection.  False when there is none."""
        here = ip in (THIS_PC, request.getsockname()[0])
        new, goes = Place(request, ip, THIS_PC if here else None), None
        with self.placing:
            room = [p for p in self.places.values() if p.of == new.of]
            if here and len(room) >= MOST_HERE:
                return False
            if not here and len(room) >= MOST_WAITING:
                room.append(new)
                crowd = collections.Counter(p.ip for p in room)
                goes = max(room, key=lambda p: (    # the first, so the oldest
                    p.ip not in self.known, crowd[p.ip]))
                if goes is new:
                    return False
                del self.places[goes.request]
            self.places[request] = new
        if goes:
            try:                           # its thread sees it: in_steps
                socket.socket.shutdown(goes.sock, socket.SHUT_RDWR)
            except OSError:
                pass
        return True

    def gone(self, sock):
        """This connection has lost its place to another one."""
        with self.placing:
            return all(p.sock is not sock for p in self.places.values())

    def _leave(self, request):
        with self.placing:
            self.places.pop(request, None)

    def shown(self, sock, who):
        """This connection has shown the key of a device: from now on it has
        one of that device's places.  False when they are all taken, or when
        its own is gone already."""
        with self.placing:
            place = next((p for p in self.places.values() if p.sock is sock),
                         None)
            if place is None or place.of is not None:
                return place is not None
            self.known.pop(place.ip, None)           # the newest stands last
            self.known[place.ip] = True
            if len(self.known) > MOST_KNOWN:
                del self.known[next(iter(self.known))]
            of = [p.of for p in self.places.values() if p.of not in (
                None, THIS_PC)]
            if len(of) >= MOST_AT_ONCE or of.count(who) >= MOST_EACH:
                return False
            place.of = who
            return True

    def finish_request(self, request, client_address):
        """In the connection's own thread.  A first byte of 0x16 starts the
        protected link (TLS 1.2 with this device's key)."""
        link, ip = self.relay.link, client_address[0]
        if link is None or not client_allowed(ip):
            return super().finish_request(request, client_address)
        end = time.monotonic() + SHAKE_SECONDS
        try:
            first = in_steps(request, end, lambda: request.recv(
                1, socket.MSG_PEEK), self.gone)
        except OSError as e:
            return self.not_in(request, ip, e)
        if first != b"\x16":
            return super().finish_request(request, client_address)
        safe = None
        try:
            request.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF,
                               live.SENDBUF)
            request.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            safe = link.wrap(request)
            place = self.places.get(request)
            if place is None:              # somebody else has it by now
                return None
            place.sock = safe
            try:
                in_steps(safe, end, safe.do_handshake, self.gone)
            except (OSError, ValueError) as e:       # a wrong key ends here
                return self.not_in(safe, ip, e)
            who = link.who()
            if who is not None and not self.shown(
                    safe, ip if who == "pair" else who):
                return None
            safe.novid_who = who
            super().finish_request(safe, client_address)
        finally:
            if safe is not None:
                self.let_go(safe)
                safe.close()

    def let_go(self, sock):
        """The other side gets the time to read the last words: why it may
        not come in, or why its view ends.  Windows throws them away when a
        connection is closed while bytes lie there that nobody has read.
        This takes no place of its device: it waits with the strangers."""
        with self.placing:
            for p in self.places.values():
                if p.sock is sock:
                    p.of = None
        plain = socket.socket              # past the TLS, which is over
        end, more = time.monotonic() + LAST_WORDS, HEAD_BYTES
        try:
            plain.shutdown(sock, socket.SHUT_WR)
            while more > 0:
                n = len(in_steps(sock, end, lambda: plain.recv(sock, 4096),
                                 self.gone))
                more = more - n if n else 0
        except (OSError, ValueError):
            pass

    def not_in(self, sock, ip, why):
        """A protected link that did not come about, for the log."""
        if self.gone(sock):
            return
        text = str(getattr(why, "reason", None) or why).upper()
        what = "its key is not on the list" if "IDENTITY" in text else \
            "its key is wrong" if "RECORD" in text or "DECRYPT" in text else \
            "the connection broke off"
        now = time.monotonic()
        seen = getattr(self, "failed", {})
        if now - seen.get((ip, what), -60) > 20:       # not a line each time
            seen = dict(seen)
            seen[(ip, what)] = now
            self.failed = seen
            self.relay.note("%s was not let in: %s" % (ip, what))


def make_server(config_path, host="0.0.0.0", port=None, catalog_path=None,
                quiet=False):
    relay = Relay(config_path, catalog_path)
    if port is None:
        port = int(relay.cfg.get("port") or DEFAULT_PORT)
    srv = RelayServer((host, port), Handler)
    srv.relay = relay
    srv.quiet = quiet
    srv.relay.claude.loud = not quiet
    relay.web.relay_port = srv.server_address[1]
    return srv


def lan_ip():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))  # no packet is sent for UDP connect
        return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


def show_key(cfg):
    """Print the key and the PIN.  In a Windows terminal the window first
    gets a title that hides the screen from the PSP, and they are wiped
    again after Enter."""
    on_screen = os.name == "nt" and sys.stdin.isatty() and sys.stdout.isatty()
    if on_screen:
        import ctypes
        console = ctypes.WinDLL("kernel32")
        title = ctypes.create_unicode_buffer(512)
        console.GetConsoleTitleW(title, 512)
        console.SetConsoleTitleW("ANY ENGINE key and PIN")
        time.sleep(0.5)
    print("PIN for the PC's screen and iCloud:  %s" % cfg.get("web_pin"))
    print("Typed key%s:  %s" % (
        "" if cfg.get("shared_key") is True else
        " (not needed, each PSP has a key of its own)",
        cfg.get("pairing_key")))
    if on_screen:
        try:
            input("Press Enter to wipe them from this window. ")
        except (EOFError, KeyboardInterrupt):
            pass
        os.system("cls")
        time.sleep(0.5)
        console.SetConsoleTitleW(title.value)


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    config_path = os.environ.get("AE_RELAY_CONFIG") or \
        os.path.join(HERE, "config.json")
    cmd = argv[0] if argv else "serve"
    if cmd in ("-h", "--help", "help"):
        print(__doc__)
        return 0
    if cmd == "spotify-login":
        return spotify_login(Config(config_path))
    if cmd == "show-key":
        cfg = Config(config_path)
        show_key(cfg)
        return 0
    if cmd == "new-key":                   # whoever knew the old one is out
        cfg = Config(config_path)
        cfg.change({"pairing_key": cfg.new_key(), "web_pin": cfg.new_pin()})
        show_key(cfg)
        return 0
    if cmd in ("screen", "web"):           # counts at once, no restart
        if argv[1:] not in (["on"], ["off"]):
            print("start.bat %s on    or    start.bat %s off" % (cmd, cmd))
            return 2
        on = argv[1] == "on"
        new = {cmd + "_enabled": on}
        if cmd == "screen" and on:         # both use the live view
            new["web_enabled"] = True
        Config(config_path).change(new)
        print({("screen", True): "A PSP may see and use this computer's "
                                 "screen, and open web pages.",
               ("screen", False): "No PSP sees this computer's screen.",
               ("web", True): "A PSP may open web pages.",
               ("web", False): "No PSP opens web pages or sees this "
                               "computer's screen."}[cmd, on])
        return 0
    if cmd == "browser-login":
        window = argv[1] if len(argv) > 1 else ""
        if window and window not in WINDOWS:
            print("unknown window: %s (there is: %s)" % (
                window, ", ".join(WINDOWS)))
            return 2
        return browser_login(Config(config_path), window)
    if cmd == "screen-note":
        code = screen_note()
        if os.name == "nt":      # at once: Python's own ending would wait for
            os._exit(code)       # the thread that reads, and crash; a tap on
        return code              # STOP would not count then
    if cmd != "serve":
        print("unknown command: %s\n%s" % (cmd, __doc__))
        return 2
    if not getattr(ssl, "HAS_PSK", False):
        print("This server needs Python 3.13 or newer (this is %s): older ones "
              "do not have the protected link of the PSP." %
              sys.version.split()[0])
        return 2
    try:
        srv = make_server(config_path)
    except OSError as e:
        print("The port %s of this computer is taken (%s).  Does the server "
              "already run\nin another window?" % (
                  Config(config_path).get("port"), e.strerror or e))
        return 1
    cfg = srv.relay.cfg
    port = srv.server_address[1]
    listen = cfg.get("listen")
    there = [lan_ip()] if "*" in listen else \
        [a for a in listen if not a.startswith("127.")]
    print("ANY_ENGINE relay %s, port %d, answers on %s" % (
        VERSION, port, "every address of this computer" if "*" in listen else
        ", ".join(listen)))
    print("Address for the PSP: %s" % (
        " or ".join(there) or 'none yet, see "listen" in config.json'))
    seen = sys.stdout is not None and sys.stdout.isatty()      # not in a log
    if cfg.get("shared_key") is not True:
        if srv.relay.link is not None and not any(
                r[0].startswith("psp-") for r in srv.relay.keys.rows()):
            print("No PSP has a key yet.  Connect the PSP or put its memory "
                  "card into this computer,\nthen run:  start.bat card      "
                  "(or: python novid_live.py add-card D:\\)")
    elif cfg.created_key:
        if seen:
            print("\n  PAIRING KEY (type this into the PSP):  %s\n"
                  % cfg.get("pairing_key"))
        print("A new pairing key is in %s; 'python relay.py show-key' "
              "prints it." % cfg.path)
    for row in srv.relay.versions():
        print("For the PSP: %s (%s, sha256 %s)" % (
            row["title"], row["url"].split(":", 2)[2], row["sha256"]))
    try:
        os.makedirs(srv.relay.music.root(), exist_ok=True)
    except OSError:
        pass
    print("Music: %d tracks in %s (ffmpeg %s, Pillow %s)" % (
        len(srv.relay.music.scan()), srv.relay.music.root(),
        "found" if find_ffmpeg() else "NOT found",
        "found" if _pil_image() else "not installed"))
    ai_mode = srv.relay.claude.mode()
    if srv.relay.claude.elsewhere():
        print("NOTE: local_ai_url is not this laptop: what the PSP asks goes "
              "to %s" % srv.relay.claude.elsewhere())
    chosen = ai_mode == "claude" or (ai_mode == "auto" and
                                     cfg.get("claude_extra") is True)
    print("Chat: %s %s, Claude %s (ai_mode %s)" % (
        cfg.get("local_ai_name") or LOCAL_AI_NAME,
        "off" if ai_mode == "claude" else
        (cfg.get("local_ai_model") or LOCAL_AI_MODEL),
        "off" if not chosen else
        "ready" if srv.relay.claude.api_key() else "chosen, but no API key",
        ai_mode))
    if ai_mode == "silence":
        print("Silence answers first (%s)" % (
            "linked" if os.path.isfile(srv.relay.claude.silence.link_path())
            else "not linked yet"))
    print("Spotify: %s   Catalog entries: %d" % (
        "linked" if cfg.get("spotify_refresh_token") else "not linked",
        len(srv.relay.catalog())))
    if cfg.get("web_enabled") is True:
        chrome = find_chrome(cfg)
        print("Web browser: enabled, Chrome %s, profile %s" % (
            "found" if chrome else "NOT found",
            browser_profile_dir(cfg)))
        if cfg.created_pin and seen:
            print("\n  WEB PIN (unlocks the browser on the PSP):  %s\n"
                  % cfg.get("web_pin"))
        else:
            print("  The PSP asks for a PIN.  start.bat show-key shows it.")
    else:
        print("Web browser: off   (start.bat web on)")
    print("Screen on the PSP: %s" % (
        "off   (start.bat screen on)" if cfg.get("screen_enabled") is not True
        else "not available on this computer" if srv.relay.screen.source is None
        else "on: look, click and type over the protected link"))
    print("Leave this window open.  Ctrl+C stops the relay.")
    if live is not None:
        live.first_in_line(None)
    if band is not None and cfg.get("wifi_helper") is True:
        band.start(srv.relay)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\nbye")
    finally:
        srv.relay.shutdown()
        srv.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
