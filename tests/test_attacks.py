"""Attacks from outside, against this copy exactly as somebody downloads it.

relay/test_doors.py holds the rules one by one. This file goes the other way round: it tries every door of a new
installation as a stranger, watches what the relay contacts by itself, and repeats tricks that were tried on it.
Nothing here leaves this computer.
"""
import contextlib
import hashlib
import http.client
import http.server
import io
import json
import os
import random
import shutil
import socket
import ssl
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import zipfile
import zlib
from unittest import mock

RELAY = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "relay")
sys.path.insert(0, RELAY)
import novid_live as live                                       # noqa: E402
import relay                                                    # noqa: E402
import test_novid_live as t                                     # noqa: E402

# Every address of the relay. A new one fails the first test until somebody has decided who may use it.
GET = """/ping /ai /catalog /get /read /music/list /music/get /cover /spotify/now /spotify/playlists /get/manifest /get/file
/game/info /web/frame /web/state /live /movies /voice /card/file /sites /screen/state /screen/frame""".split()
POST = """/claude /claude/reset /spotify/play /spotify/pause /spotify/next /spotify/prev /spotify/playlist /web/open /web/click
/web/scroll /web/type /web/key /web/back /web/forward /web/reload /web/mode /web/unlock""".split()
OTHER = [("GET", "/local/psp"), ("POST", "/local/psp"), ("GET", "/add-games"), ("POST", "/local/add"), ("GET", "/pc-ai"),
         ("GET", "/card?id=card-12345678"), ("POST", "/card?id=card-12345678"), ("POST", "/card/voice?id=card-12345678")]
DOORS = [("GET", p) for p in GET] + [("POST", p) for p in POST] + OTHER


class New(unittest.TestCase):
    """A folder without any settings, as after the download."""

    settings = {}

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.folder = tmp.name
        path = os.path.join(tmp.name, "config.json")
        if self.settings:
            with open(path, "w", encoding="utf-8") as f:
                json.dump(self.settings, f)
        self.srv = relay.make_server(path, "127.0.0.1", 0, quiet=True)
        self.relay, self.port = self.srv.relay, self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.addCleanup(self.srv.server_close)
        self.addCleanup(self.srv.shutdown)

    def plain(self, method, path, key=""):
        """Plain HTTP from another address than the computer's own."""
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10, source_address=("127.0.0.2", 0))
        with contextlib.closing(c):
            c.request(method, path, body=b"" if method == "POST" else None, headers={"X-AE-Key": key} if key else {})
            r = c.getresponse()
            return r.status, r.read()


class TestStrangers(New):
    def test_every_door_is_on_the_list(self):
        self.assertEqual(set(relay.ROUTES), {("GET", p) for p in GET} | {("POST", p) for p in POST})

    def test_no_door_opens_without_a_key_of_its_own(self):
        typed = self.relay.cfg.get("pairing_key")
        for method, path in DOORS:
            for key in ("", typed):
                status, body = self.plain(method, path, key)
                self.assertIn(status, (403, 503), (method, path, bool(key), body[:80]))
                self.assertNotIn(typed.encode(), body)

    def test_the_encrypted_link_knows_its_devices(self):
        name, key = self.relay.keys.add("a device")
        self.assertEqual(t.Psp(self.port, name, bytes.fromhex(key)).ask("GET", "/ping")[0], 200)
        gone, old = self.relay.keys.add("sold last week")
        self.relay.keys.remove(gone)
        others = {"nobody knows it": ("psp-00000000", bytes(32)), "wrong key": (name, bytes(32)),
                  "removed": (gone, bytes.fromhex(old)), "no name": ("", bytes.fromhex(key)),
                  "another's key": (gone, bytes.fromhex(key)), "a phone's page": ("card-12345678", bytes(32)),
                  "the typed key": (None, None)}
        for what, who in others.items():
            with self.subTest(what), mock.patch.object(t, "KEY", self.relay.cfg.get("pairing_key")):
                with self.assertRaises((ssl.SSLError, ConnectionError)):
                    t.Psp(self.port, *who).ask("GET", "/ping")

    def test_a_key_of_its_own_opens_only_what_is_switched_on(self):
        name, key = self.relay.keys.add("a device")
        for method, path in DOORS:
            if path.startswith(("/web/", "/screen/", "/live", "/voice", "/card", "/pc-ai", "/local", "/add-games")):
                path += "?src=desk" if path == "/live" else ""
                status, body = t.Psp(self.port, name, bytes.fromhex(key)).ask(method, path)
                self.assertIn(status, (403, 503) + (404,) * (path == "/card/file"), (method, path, body[:80]))
        self.assertIsNone(self.relay.web.proc)


ALONE = '''
import sys, threading, http.client, os, time
seen = []
def hook(what, args):
    if what == "socket.connect":
        seen.append(args[1])
    elif what == "socket.getaddrinfo":
        seen.append((args[0], args[1]))
    elif what == "subprocess.Popen":
        seen.append(("a program", str(args[0])))
sys.addaudithook(hook)
sys.path.insert(0, sys.argv[1])
import relay
srv = relay.make_server(os.path.join(sys.argv[3], "config.json"), "127.0.0.1", 0, quiet=True)
threading.Thread(target=srv.serve_forever, daemon=True).start()
key, port = srv.relay.cfg.get("pairing_key"), srv.server_address[1]
for line in sys.argv[2].split(","):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=60)
    c.request(*line.split(" "), body=b"hello", headers={"X-AE-Key": key})
    c.getresponse().read()
    c.close()
time.sleep(1)
print(sorted({str(a[0]) for a in seen if isinstance(a, tuple)}), flush=True)
print(sorted({a[1] for a in seen if isinstance(a, tuple) and a[1] != port and a[0] != "a program"}, key=str), flush=True)
os._exit(0)
'''


class TestAlone(unittest.TestCase):
    def test_what_it_contacts_by_itself(self):
        """Every connection and every name it looks up: this computer, and there only the local AI."""
        ask = "GET /ping,GET /ai?warm=1,GET /catalog,GET /movies,GET /music/list,GET /sites?kind=games,GET /spotify/now," \
              "GET /web/state,GET /pc-ai,POST /claude,POST /web/open?url=http://example.com/"
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            r = subprocess.run([sys.executable, "-c", ALONE, RELAY, ask, folder], capture_output=True, text=True, timeout=120)
        self.assertEqual(r.returncode, 0, r.stderr[-2000:])
        who, ports = r.stdout.strip().splitlines()[-2:]
        self.assertEqual(who, "['127.0.0.1']")
        self.assertEqual(ports, "[11434]")                 # Ollama's


class TestNames(unittest.TestCase):
    """A name that stands for a public address while it is checked, and for one at home when the connection is made."""

    def through(self, answers):
        """What the browser's proxy connected to, when the name server gives these answers one after the other."""
        asked, reached = [], []

        def look_up(host, port, *more, **words):
            ip = answers[min(len(asked), len(answers) - 1)]
            asked.append(ip)
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, port))]

        def connect(address, *more, **words):              # nothing leaves this computer
            reached.append(address[0])
            raise OSError("only a test")

        guard = relay.WebGuard({"web_allow_private": []}, set)
        proxy = relay.GuardProxy(guard)
        self.addCleanup(proxy.stop)
        name = b"changes.example"
        for _ in range(3):
            with socket.socket() as s:
                s.settimeout(10)
                s.connect(("127.0.0.1", proxy.port))
                with mock.patch.object(socket, "getaddrinfo", look_up), mock.patch.object(socket, "create_connection", connect):
                    s.sendall(b"\5\1\0" + b"\5\1\0\3" + bytes([len(name)]) + name + struct.pack(">H", 80))
                    got = b""
                    while len(got) < 12:
                        more = s.recv(12 - len(got))
                        if not more:
                            break
                        got += more
            self.assertNotEqual(got[3:4], b"\0", "it was let through")
            guard.cache.clear()                            # as after 30 seconds
        return asked, reached

    def test_the_answer_that_was_checked_is_the_one_used(self):
        for home in ("127.0.0.1", "192.168.137.1", "10.0.0.7", "169.254.169.254"):
            asked, reached = self.through(["93.184.216.34", home])
            self.assertEqual(asked, ["93.184.216.34", home, home])     # looked up once for each connection
            self.assertEqual(reached, ["93.184.216.34"], home)


def stored(title, more=b""):
    """A game in a ZIP that is the same on every computer, byte for byte."""
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w", zipfile.ZIP_STORED) as z:     # not packed: compressors differ
        info = zipfile.ZipInfo("G/EBOOT.PBP")
        info.create_system = 3
        z.writestr(info, t.tiny_pbp(title) + more)
        z.comment = b"%08x" % 0
    return b.getvalue()


class TestGames(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.folder = tmp.name
        self.relay = relay.Relay(os.path.join(tmp.name, "config.json"))

    def keep(self, data, name="snake.zip"):
        path = os.path.join(self.folder, "came.zip")
        with open(path, "wb") as f:
            f.write(data)
        return self.relay.games.keep(path, name, self.relay.catalog_path)

    def test_no_game_takes_the_place_of_another(self):
        """Two archives whose SHA-256 begins with the same six digits, which is what a game's short name is made of."""
        good = stored("Snake", b"the real one")
        evil = stored("Snake", b"another one")[:-8] + b"012f531f"
        self.assertNotEqual(good, evil)
        self.assertEqual(*(hashlib.sha256(d).hexdigest()[:6] for d in (good, evil)))
        first, second = self.keep(good), self.keep(evil)
        self.assertNotEqual(first["id"], second["id"])
        self.assertEqual({r["id"] for r in self.relay.catalog()}, {first["id"], second["id"]})
        shutil.rmtree(self.relay.games.root)               # unpack them anew
        for row, words in ((first, b"the real one"), (second, b"another one")):
            man, d = self.relay.games.prepare(self.relay.entry(row["id"]))
            with open(self.relay.games.eboot(man, d), "rb") as f:
                self.assertTrue(f.read().endswith(words))


class TestRubbish(unittest.TestCase):
    """Broken files. The same ones each time; refusing them is fine, stopping or hanging is not."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.path = os.path.join(tmp.name, "file")
        self.relay = relay.Relay(os.path.join(tmp.name, "config.json"))
        self.dice = random.Random(3000)

    def spoil(self, data):
        d, dice = bytearray(data), self.dice
        for _ in range(dice.randint(1, 6)):
            i, how = dice.randrange(len(d) or 1), dice.randrange(5)
            if how == 0:
                d[i:i + 1] = bytes([dice.choice((0, 1, 127, 128, 255))])
            elif how == 1:
                d[i:i + 4] = dice.choice((b"\0\0\0\0", b"\xff\xff\xff\xff", b"\x7f\xff\xff\xff", b"\xff\xff\xff\x7f", b"\x80\0\0\0"))
            elif how == 2:
                del d[i:i + dice.randrange(1, 40)]
            elif how == 3:
                d[i:i] = dice.randbytes(dice.randrange(1, 20))
            else:
                del d[i:]
        return bytes(d)

    def feed(self, seed, read, allowed=()):
        end, first = time.monotonic() + 0.8, True
        while first or time.monotonic() < end:
            data = seed if first else self.spoil(seed)
            began, first = time.monotonic(), False
            try:
                read(data)
            except allowed:
                pass
            except Exception as e:
                self.fail("%s: %s for %s" % (type(e).__name__, e, data[:400].hex()))
            self.assertLess(time.monotonic() - began, 3, data[:400].hex())

    def as_file(self, ending, read):
        def go(data):
            with open(self.path + ending, "wb") as f:
                f.write(data)
            read(self.path + ending)
        return go

    def test_music(self):
        tags = b"".join(k + struct.pack(">I", len(v)) + b"\0\0" + v for k, v in (
            (b"TIT2", b"\3Song"), (b"TPE1", b"\3Me"), (b"APIC", b"\0image/png\0\3\0\x89PNG\r\n\x1a\n" + b"x" * 200)))
        mp3 = b"ID3\3\0\0" + bytes([0, 0, len(tags) >> 7, len(tags) & 127]) + tags + (b"\xff\xfb\x90\x64" + b"\0" * 413) * 5
        info = struct.pack(">HH", 4096, 4096) + b"\0" * 6 + (44100 << 44 | 1 << 41 | 15 << 36 | 441000).to_bytes(8, "big") + b"\0" * 16
        words = struct.pack("<I", 3) + b"abc" + struct.pack("<II", 1, 7) + b"TITLE=x"
        flac = b"fLaC\0" + len(info).to_bytes(3, "big") + info + b"\x84" + len(words).to_bytes(3, "big") + words

        def atom(kind, data):
            return struct.pack(">I", len(data) + 8) + kind + data
        name = atom(b"\xa9nam", atom(b"data", b"\0\0\0\1\0\0\0\0Song"))
        m4a = atom(b"ftyp", b"M4A \0\0\0\0") + atom(b"moov", atom(b"mvhd", b"\0" * 12 + struct.pack(">II", 1000, 60000) + b"\0" * 80)
                                                  + atom(b"udta", atom(b"meta", b"\0\0\0\0" + atom(b"ilst", name))))
        for ending, seed in ((".mp3", mp3), (".flac", flac), (".m4a", m4a)):
            with self.subTest(ending):
                self.feed(seed, self.as_file(ending, lambda p: relay.read_audio(p, want_art=True)))

    def test_pictures(self):
        def part(kind, data):
            return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
        png = b"\x89PNG\r\n\x1a\n" + part(b"IHDR", struct.pack(">IIBBBBB", 20, 20, 8, 6, 0, 0, 0)) + part(
            b"IDAT", zlib.compress((b"\0" + b"\x10" * 80) * 20)) + part(b"IEND", b"")
        self.feed(png, lambda d: (relay.image_to_rgba(d, 64), relay.image_fit_rgba(d, 64)))

    def test_games(self):
        keep = self.as_file(".zip", lambda p: self.relay.games.keep(p, "k.zip", self.relay.catalog_path))
        for seed in (stored("x"), t.tiny_pbp("x")):
            self.feed(seed, keep, relay.RelayError)
        self.feed(t.tiny_pbp("x")[40:-104], relay.parse_sfo, (ValueError, struct.error, TypeError))


class Ollama(http.server.BaseHTTPRequestHandler):
    """A stand-in that writes down what it was told."""

    heard = []

    def do_POST(self):
        self.heard.append(self.rfile.read(int(self.headers.get("Content-Length") or 0)).decode())
        out = b'{"message": {"role": "assistant", "content": "ok"}, "done": true, "done_reason": "stop"}\n'
        self.send_response(200)
        self.send_header("Content-Length", str(len(out)))
        self.end_headers()
        self.wfile.write(out)

    def log_message(self, *more):
        pass


class TestChat(New):
    def setUp(self):
        ai = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Ollama)
        threading.Thread(target=ai.serve_forever, daemon=True).start()
        self.addCleanup(ai.server_close)
        self.addCleanup(ai.shutdown)
        self.settings = {"local_ai_url": "http://127.0.0.1:%d" % ai.server_address[1]}
        Ollama.heard.clear()
        super().setUp()

    def test_nobody_hears_what_another_device_told(self):
        """Both use the same conversation number."""
        def say(who, words):
            p = t.Psp(self.port, *who)
            p.sock.sendall(b"POST /claude HTTP/1.0\r\nX-AE-Conv: c1\r\nContent-Length: %d\r\n\r\n%s" % (len(words), words))
            got = b""
            with contextlib.suppress(ssl.SSLEOFError):
                while more := p.sock.recv(65536):
                    got += more
            p.close()
            self.assertIn(b" 200 ", got.split(b"\n")[0], got)
        one, two = ((name, bytes.fromhex(key)) for name, key in (self.relay.keys.add("one"), self.relay.keys.add("two")))
        say(one, b"my door code is 4711")
        self.assertIn("4711", "".join(Ollama.heard))
        Ollama.heard.clear()
        say(two, b"what did I tell you?")
        self.assertTrue(Ollama.heard)
        self.assertNotIn("4711", "".join(Ollama.heard))
        say(one, b"and to me?")
        self.assertIn("4711", "".join(Ollama.heard))


if __name__ == "__main__":
    unittest.main()
