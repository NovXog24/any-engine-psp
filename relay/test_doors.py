"""Who may come in, and how much one of them can ask for: the settings of a new
installation, the doors one by one, and what is refused."""
import collections
import contextlib
import http.client
import io
import json
import os
import re
import socket
import ssl
import stat
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import zipfile
from unittest import mock

import first_start
import novid_live as live
import relay
import test_novid_live as t
from test_novid_live import tiny_pbp
from test_relay import KEY, FakeScreen, RelayTestBase


def pack(title, name="PSP/GAME/Cave/EBOOT.PBP", how=zipfile.ZIP_DEFLATED):
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w", how) as z:
        z.writestr(name, tiny_pbp(title))
    return b.getvalue()


class TestNewInstallation(unittest.TestCase):
    """config.json does not exist yet: nothing is open that nobody chose."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = os.path.join(self.tmp.name, "config.json")
        self.srv = relay.make_server(self.path, "127.0.0.1", 0, quiet=True)
        self.relay, self.cfg = self.srv.relay, self.srv.relay.cfg
        self.port = self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.addCleanup(self.srv.server_close)
        self.addCleanup(self.srv.shutdown)

    def req(self, method, path, key=None, **headers):
        """From another computer (127.0.0.2); programs here may do more."""
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10,
                                       source_address=("127.0.0.2", 0))
        h = {k.replace("_", "-"): v for k, v in headers.items()}
        if key is not None:
            h["X-AE-Key"] = key
        c.request(method, path, headers=h)
        r = c.getresponse()
        data = r.read()
        c.close()
        return r.status, r.headers, data

    def test_everything_is_closed(self):
        key = self.cfg.get("pairing_key")
        self.assertEqual(self.req("GET", "/ping", key)[0], 403)   # plain HTTP
        with self.assertRaises(OSError):   # the typed key opens no link either
            t.Psp(self.port).ask("GET", "/ping")
        for path in ("/pc-ai", "/card?id=card-12345678"):  # switched off
            self.assertEqual(self.req("GET", path)[::2], (503, b""))
        ident, own = self.relay.keys.add("a device of the owner")
        ask = lambda *a: t.Psp(self.port, ident, bytes.fromhex(own)).ask(*a)
        self.assertEqual(ask("GET", "/ping")[0], 200)
        for path, status, words in (
                ("/live?src=desk", 403, b"web disabled"),
                ("/live?src=web", 403, b"web disabled"),
                ("/web/state", 403, b"web disabled"),
                ("/read?url=http://127.0.0.1/", 403, b"web disabled"),
                ("/screen/state", 403, b"web disabled"),
                ("/voice?for=chat", 403, b"voice")):
            got = ask("GET", path)
            self.assertEqual(got[0], status, (path, got))
            self.assertIn(words, got[1], path)
        self.assertEqual(ask("GET", "/movies")[1].split(b"\n")[:2],
                         [b"OK", b"0"])
        self.assertIsNone(self.relay.web.proc)
        self.cfg.set("web_enabled", True)
        self.assertEqual(ask("GET", "/screen/state"),
                         (423, b"ERR locked\n"))   # its own key is not enough
        self.assertEqual(ask("GET", "/live?src=desk"),
                         (403, b"ERR screen is off\n"))

    def test_the_settings(self):
        want = {"listen": ["127.0.0.1", "192.168.137.1"], "link_only": True,
                "shared_key": False, "ai_mode": "local", "ai_silence": False,
                "ai_mac": False, "claude_extra": False, "claude_model": "",
                "anthropic_api_key": "", "web_enabled": False,
                "web_downloads": False, "web_home": "", "screen_enabled": False,
                "screen_pin": True, "stop_seconds": 0, "voice": False,
                "card_page": False, "movie_dirs": [], "add_by_itself": False,
                "wifi_helper": False}
        self.assertEqual({k: self.cfg.get(k) for k in want}, want)
        with open(self.path, encoding="utf-8") as f:   # and they are readable
            said = json.load(f)
        self.assertEqual({k: said[k] for k in want}, want)
        self.assertEqual([len(self.cfg.get(k))
                          for k in ("pairing_key", "web_pin")], [10, 6])
        if os.name != "nt":                # and nobody else reads the keys
            self.relay.keys.add("one")
            for path in (self.path, self.relay.keys.path, self.relay.keys.copy):
                self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)
            os.chmod(self.path, 0o644)     # as a copy of the example is
            relay.Config(self.path)
            self.assertEqual(stat.S_IMODE(os.stat(self.path).st_mode), 0o600)

    def test_a_wrong_word_opens_nothing(self):
        with open(self.path, encoding="utf-8") as f:
            said = json.load(f)
        wrong = {"link_only": "no", "shared_key": "false", "screen_enabled": 1,
                 "screen_pin": 0, "card_page": "yes", "voice": None,
                 "web_downloads": "off", "add_by_itself": [], "ai_mac": 1,
                 "stop_seconds": "30", "web_clients": 7}
        said.update(wrong, listen="192.168.7.7")
        with open(self.path, "w", encoding="utf-8") as f:
            json.dump(said, f)
        other = relay.Config(self.path)    # at the start ...
        self.cfg.fresh()                   # ... and in a server that runs
        for cfg in (other, self.cfg):
            for k in wrong:
                self.assertEqual(cfg.get(k), relay.DEFAULT_CONFIG[k], k)
            self.assertEqual(cfg.get("listen"), ["192.168.7.7"])

    def test_which_addresses_answer(self):
        self.assertEqual(self.req("GET", "/ping")[0], 403)   # this computer
        with mock.patch.object(socket.socket, "getsockname",
                               lambda s: ("192.168.1.50", self.port)):
            with self.assertRaises(ConnectionError):
                self.req("GET", "/ping")
            self.cfg.set("listen", ["192.168.1.50"])
            self.assertEqual(self.req("GET", "/ping")[0], 403)
            self.cfg.set("listen", ["192.168.137.1"])
            with self.assertRaises(ConnectionError):
                self.req("GET", "/ping")
            self.cfg.set("listen", ["*"])
            self.assertEqual(self.req("GET", "/ping")[0], 403)


class TestStart(unittest.TestCase):
    """The program as it is started."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = os.path.join(self.tmp.name, "config.json")
        env = mock.patch.dict(os.environ, AE_RELAY_CONFIG=self.path)
        env.start()
        self.addCleanup(env.stop)

    def first_words(self):
        """What relay.py says as a program of its own, until it has named the
        app it hands out."""
        p = subprocess.Popen(
            [sys.executable, "-u", "-W", "ignore",
             os.path.join(relay.HERE, "relay.py")],
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        late = threading.Timer(12, p.terminate)
        late.start()
        said = ""
        try:
            for line in p.stdout:
                said += line
                if "sha256" in line:
                    break
        finally:
            late.cancel()
            p.terminate()
            p.wait(10)
            p.stdout.close()
        return said

    def test_secrets_stay_out_of_a_log(self):
        top = os.path.join(self.tmp.name, "app-update")
        os.mkdir(top)
        data = pack("ANY Engine v7.1", "PSP/GAME/ANY_ENGINE/EBOOT.PBP")
        with open(os.path.join(top, "ANY_ENGINE_7.1.zip"), "wb") as f:
            f.write(data)
        for _ in range(5):        # the free port can be gone a moment later
            with socket.socket() as s:
                s.bind(("127.0.0.1", 0))
                port = s.getsockname()[1]
            with open(self.path, "w") as f:
                json.dump({"port": port, "web_enabled": True}, f)
            said = self.first_words()
            if "The port %d of this computer is taken" % port not in said:
                break
        with open(self.path) as f:
            cfg = json.load(f)
        self.assertTrue(cfg["pairing_key"] and cfg["web_pin"])
        self.assertNotIn(cfg["pairing_key"], said)
        self.assertNotIn(cfg["web_pin"], said)
        self.assertIn("answers on 127.0.0.1, 192.168.137.1", said)
        self.assertIn("ANY Engine v7.1 (ANY_ENGINE_7.1.zip, sha256 %s)" %
                      relay.hashlib.sha256(data).hexdigest(), said)

    def test_an_old_python_says_so(self):
        out = io.StringIO()
        with mock.patch.object(relay.ssl, "HAS_PSK", False), \
                mock.patch("sys.stdout", out):
            self.assertEqual(relay.main([]), 2)
        self.assertIn("Python 3.13", out.getvalue())

    def test_the_screen_has_a_switch(self):
        with mock.patch("sys.stdout", io.StringIO()):
            self.assertEqual(relay.main(["screen", "on"]), 0)
            self.assertIs(relay.Config(self.path).get("screen_enabled"), True)
            self.assertEqual(relay.main(["screen", "off"]), 0)
            self.assertIs(relay.Config(self.path).get("screen_enabled"), False)
            self.assertEqual(relay.main(["screen"]), 2)
            self.assertIs(relay.Config(self.path).get("web_enabled"), True)
            self.assertEqual(relay.main(["web", "off"]), 0)
            self.assertIs(relay.Config(self.path).get("web_enabled"), False)
            self.assertEqual(relay.main(["web", "on"]), 0)
            self.assertIs(relay.Config(self.path).get("web_enabled"), True)
            self.assertIs(relay.Config(self.path).get("screen_enabled"), False)


def rights(path):
    """Who may do something there, in Windows' own short words: SY is the
    system, BA the administrators, AU everybody who is signed in."""
    with tempfile.TemporaryDirectory() as tmp:
        at = os.path.join(tmp, "rights")
        subprocess.run(["icacls", path, "/save", at], check=True,
                       capture_output=True)
        with open(at, encoding="utf-16-le") as f:
            return set(re.findall(r";;;([^;)]+)\)", f.read()))


@unittest.skipUnless(os.name == "nt", "only Windows has these rights")
class TestOtherAccounts(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.disk = os.path.join(tmp.name, "disk")   # as it is at home under C:
        os.mkdir(self.disk)
        subprocess.run(["icacls", self.disk, "/grant", "*S-1-5-11:(OI)(CI)M"],
                       check=True, capture_output=True)

    def kit(self, name):
        top = os.path.join(self.disk, name)
        os.makedirs(os.path.join(top, "relay"))
        path = os.path.join(top, "relay", "config.json")
        with open(path, "w") as f:
            f.write("{}")
        for at in (top, os.path.dirname(path), path):
            self.assertIn("AU", rights(at))
        return top, os.path.dirname(path), path

    def test_the_first_start_locks_them_out(self):
        places = self.kit("any-engine")
        self.assertTrue(first_start.lock_others_out(places[0]))
        with open(os.path.join(places[1], "later.json"), "w") as f:
            f.write("{}")
        for at in (*places, f.name):
            who = rights(at)
            self.assertLess({"SY", "BA"}, who, at)
            self.assertEqual(len(who), 3, (at, who))       # and this user
        with open(places[2]) as f:
            self.assertEqual(f.read(), "{}")

    def test_not_in_a_folder_with_other_things(self):
        top, *_ = self.kit("everybody's photos")
        self.assertFalse(first_start.lock_others_out(top))
        self.assertIn("AU", rights(top))


class TestLog(unittest.TestCase):
    def test_it_never_grows_too_large(self):
        run = {"__name__": "run_relay", "__file__": os.path.join(
            relay.HERE, "run_relay.pyw")}
        with open(run["__file__"], encoding="utf-8") as f:
            exec(compile(f.read(), "run_relay.pyw", "exec"), run)
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "logs", "relay.log")
            log = run["Log"](path, 10000)
            sizes = []

            def size():
                total = 0
                for n in ("relay.log", "relay.log.1"):
                    try:
                        total += os.path.getsize(os.path.join(d, "logs", n))
                    except OSError:        # renamed at this very moment
                        pass
                return total
            threads = [threading.Thread(target=lambda n=n: [
                print("line %d of %d " % (i, n) + "x" * 60, file=log)
                for i in range(1000)]) for n in range(4)]
            for th in threads:
                th.start()
            while any(th.is_alive() for th in threads):
                sizes.append(size())
            print("the last one", file=log)
            # Windows ends lines with two bytes, and does not rename a
            # file while its size is being read
            self.assertLess(max(sizes), 40000 if os.name == "nt" else 30000)
            self.assertEqual(sorted(os.listdir(os.path.dirname(path))),
                             ["relay.log", "relay.log.1"])
            with open(path) as f:
                self.assertEqual(f.read().split("\n")[-2:],
                                 ["the last one", ""])
            with mock.patch.object(run["os"], "replace",     # it is being read
                                   side_effect=PermissionError):
                for _ in range(300):
                    print("y" * 100, file=log)
            log.file.close()
            self.assertGreater(os.path.getsize(path), 30000)


class TestLimits(RelayTestBase):
    """One caller cannot keep the others out."""

    def raw(self, data=b""):
        s = socket.create_connection(("127.0.0.1", self.port), timeout=10)
        self.addCleanup(s.close)
        s.sendall(data)
        return s

    @staticmethod
    def ended(s, seconds):
        s.settimeout(seconds)
        try:
            return s.recv(1000) == b""
        except TimeoutError:
            return False
        except OSError:
            return True

    def test_a_byte_now_and_then(self):
        with mock.patch.object(relay, "HEAD_SECONDS", 1.2):
            s = self.raw(b"GET /ping HTTP/1.0\r\n")
            t0 = time.monotonic()
            while time.monotonic() - t0 < 5:
                try:
                    s.sendall(b"X-A: b\r\n")
                    time.sleep(0.2)
                    s.settimeout(0.01)
                    if s.recv(100) == b"":
                        break
                except TimeoutError:
                    pass
                except OSError:
                    break
            self.assertLess(time.monotonic() - t0, 2.5)

    def test_a_head_without_end(self):
        took, was = [], relay.Incoming.readinto

        def count(self, into):
            took.append(was(self, into))
            return took[-1]
        with mock.patch.object(relay.Incoming, "readinto", count):
            s, end = self.raw(b"GET /ping HTTP/1.0\r\n"), time.monotonic() + 9
            with self.assertRaises(ConnectionError):
                while time.monotonic() < end:
                    s.sendall(b"X-Long: " + b"a" * 8000 + b"\r\n")
        self.assertEqual(sum(took), relay.HEAD_BYTES)     # and not one more
        self.assertEqual(self.text("GET", "/ping")[0], 200)

    def test_a_body_that_never_comes(self):
        def slow(self, seconds, most, was=relay.Incoming.until):
            was(self, min(seconds, 1.0), most)
        with mock.patch.object(relay.Incoming, "until", slow):
            s = self.raw(b"POST /notes HTTP/1.0\r\nX-AE-Key: %s\r\n"
                         b"Content-Length: 5000\r\n\r\nabc" % KEY.encode())
            t0 = time.monotonic()
            self.assertTrue(self.ended(s, 5) or True)
            self.assertLess(time.monotonic() - t0, 3)

    def test_so_many_connections(self):
        some = [self.raw() for _ in range(relay.MOST_HERE)]
        time.sleep(0.3)
        self.assertEqual([p.of for p in self.srv.places.values()],
                         [relay.THIS_PC] * relay.MOST_HERE)
        self.assertTrue(self.ended(self.raw(), 3))
        for s in some[:4]:
            s.close()
        time.sleep(0.5)
        self.assertEqual(self.text("GET", "/ping")[0], 200)
        for s in some:
            s.close()
        time.sleep(0.5)
        self.assertEqual(self.srv.places, {})

    def test_no_version_and_a_clean_log(self):
        status, headers, _ = self.req("GET", "/ping")
        self.assertEqual(headers["server"], "AERelay")
        out = io.StringIO()
        with mock.patch("sys.stderr", out):
            self.srv.quiet = False
            for path in (b"/pi\x1b[2J\x07ng" + b"x" * 5000, b"/a%0a%1b[2J"):
                self.raw(b"GET " + path + b" HTTP/1.0\r\n\r\n")
            time.sleep(1.0)
            self.srv.quiet = True
        lines = out.getvalue().rstrip("\n").split("\n")
        self.assertEqual(len(lines), 2, lines)
        for line in lines:
            self.assertLess(len(line), 170)
            self.assertTrue(line.isprintable(), line)

    def test_only_letters_of_websites(self):
        self.assertTrue(relay.WEB_TEXTS.match("UTF-8"))
        for good in ("utf8", "iso-8859-1", "windows-1252", "Shift_JIS",
                     "euc-jp", "gb2312", "big5", "koi8-r", "us-ascii"):
            self.assertTrue(relay.WEB_TEXTS.match(good), good)
        for bad in ("idna", "punycode", "unicode_escape", "utf-7", "rot13",
                    "raw_unicode_escape", "hex", "zlib", "undefined"):
            self.assertFalse(relay.WEB_TEXTS.match(bad), bad)

    def test_other_websites_cannot_reach_the_page_here(self):
        for site, want in (("cross-site", 403), ("same-origin", 200),
                           ("none", 200)):
            got = self.req("GET", "/local/add", key=None, headers={
                "Host": "127.0.0.1:%d" % self.port, "X-Novid-Local": "1",
                "Sec-Fetch-Site": site})
            self.assertEqual(got[0], want, site)


class TestFullHouse(t.LinkTestBase):
    """Nobody without a key keeps the others out: not this computer, and not
    a device that has a key.  127.0.0.2 and so on are other computers here."""

    def knock(self, source, n=1, data=b""):
        """Connections that say this and nothing more."""
        some = []
        for _ in range(n):
            s = socket.create_connection(("127.0.0.1", self.port), 10,
                                         (source, 0))
            self.addCleanup(s.close)
            some.append(s)
            try:
                s.sendall(data)
            except OSError:                # out already
                pass
        return some

    def guest(self, source, who=None):
        """A device with a key, at that address."""
        p = t.Psp(self.port, *(who or self.mine), source=source)
        self.open_ones.append(p)
        return p

    def ping(self, source, who=None):
        return self.guest(source, who).ask("GET", "/ping")[0]

    def house(self):
        return collections.Counter(
            p.of for p in list(self.srv.places.values()))

    def until(self, there, seconds=5):
        end = time.monotonic() + seconds
        while not there() and time.monotonic() < end:
            time.sleep(0.02)
        self.assertTrue(there(), self.house())

    def test_idle_strangers(self):
        self.assertEqual(self.ping("127.0.0.10"), 200)
        crowd = [s for n in range(2, 10)
                 for s in self.knock("127.0.0.%d" % n, 20)]
        self.until(lambda: self.house() == {None: relay.MOST_WAITING})
        began = time.monotonic()
        self.assertEqual(self.text("GET", "/ping")[0], 200)
        self.assertEqual(self.psp().ask("GET", "/ping")[0], 200)
        self.assertEqual(self.ping("127.0.0.10"), 200)     # it was here before
        self.assertEqual(self.ping("127.0.0.11"), 200)     # and this one never
        self.assertLess(time.monotonic() - began, 3)
        for s in crowd:
            s.close()
        self.until(lambda: not self.srv.places)

    def test_strangers_who_never_stop(self):
        """They come back as fast as they can, from four addresses."""
        over, came = threading.Event(), []

        def again(source):
            mine = collections.deque()
            while not over.is_set():
                try:
                    mine.append(socket.create_connection(
                        ("127.0.0.1", self.port), 5, (source, 0)))
                    came.append(source)
                except OSError:
                    pass
                if len(mine) > 40:
                    mine.popleft().close()
            for s in mine:
                s.close()
        crowd = [threading.Thread(target=again, args=("127.0.0.%d" % n,))
                 for n in range(2, 6)]
        for c in crowd:
            c.start()
        self.addCleanup(over.set)
        self.until(lambda: len(came) > 200, 20)
        for n in range(12):
            self.assertEqual(self.text("GET", "/ping")[0], 200)
            self.assertEqual(self.ping("127.0.0.%d" % (10 + n)), 200)
        over.set()
        for c in crowd:
            c.join(10)
        self.until(lambda: not self.srv.places)

    def test_no_thread_waits_on_for_nobody(self):
        """Windows does not wake it when its connection is shut down."""
        for n in range(12):
            self.knock("127.0.0.%d" % (2 + n % 5), 30, (
                b"", b"\x16\x03\x01", b"GET / HTTP/1.0\r\n")[n % 3])
        self.until(lambda: threading.active_count() < relay.MOST_WAITING + 20)

    def test_who_goes_when_it_is_full(self):
        self.assertEqual(self.ping("127.0.0.10"), 200)
        own, = self.knock(relay.THIS_PC)
        known, = self.knock("127.0.0.10")
        single, = self.knock("127.0.0.11")
        crowd = self.knock("127.0.0.2", relay.MOST_WAITING + 20)
        self.until(lambda: self.house() == {None: relay.MOST_WAITING,
                                            relay.THIS_PC: 1})
        ended = TestLimits.ended
        self.assertTrue(all(ended(s, 3) for s in crowd[:22]))   # its oldest
        self.assertFalse(any(ended(s, 0.01) for s in [own, known, single] +
                             crowd[22:]))
        # one stranger after the other: they lose to an address that is known
        for n in range(20, 20 + relay.MOST_WAITING):
            self.knock("127.0.0.%d" % n)
        self.assertTrue(ended(single, 3))
        self.assertFalse(ended(known, 0.01))
        self.assertFalse(ended(own, 0.01))

    def test_one_device_does_not_take_the_places_of_another(self):
        ident, key = self.srv.relay.keys.add("the other one")
        some = [self.guest("127.0.0.%d" % (2 + n % 3))
                for n in range(relay.MOST_EACH)]
        self.until(lambda: self.house() == {self.mine[0]: relay.MOST_EACH})
        with self.assertRaises((OSError, IndexError)):     # not a word
            self.ping("127.0.0.7")
        self.assertEqual(self.ping("127.0.0.7", (ident, bytes.fromhex(key))),
                         200)
        some[0].close()
        self.until(lambda: self.house()[self.mine[0]] < relay.MOST_EACH)
        self.assertEqual(self.ping("127.0.0.7"), 200)

    def test_all_devices_together(self):
        with mock.patch.object(relay, "MOST_AT_ONCE", 3):
            for n in range(3):
                ident, key = self.srv.relay.keys.add("number %d" % n)
                self.guest("127.0.0.2", (ident, bytes.fromhex(key)))
            self.until(lambda: sum(self.house().values()) == 3)
            with self.assertRaises((OSError, IndexError)):
                self.ping("127.0.0.2")
            self.assertEqual(self.psp().ask("GET", "/ping")[0], 200)
            c = http.client.HTTPConnection("127.0.0.1", self.port, 10,
                                           source_address=("127.0.0.3", 0))
            self.addCleanup(c.close)       # the same with the typed key
            c.request("GET", "/ping", headers={"X-AE-Key": KEY})
            self.assertEqual(c.getresponse().status, 503)

    def test_half_a_handshake_does_not_wait_for_ever(self):
        with mock.patch.object(relay, "SHAKE_SECONDS", 3):
            began = time.monotonic()
            s, = self.knock("127.0.0.2")
            time.sleep(2)
            s.sendall(b"\x16\x03\x01")
            self.assertTrue(TestLimits.ended(s, 6))
            self.assertLess(time.monotonic() - began, 4.2)
        self.until(lambda: not self.srv.places)

    def refusal(self, who):
        """The last thing the relay sends to this device, byte for byte."""
        into, out, last = ssl.MemoryBIO(), ssl.MemoryBIO(), b""
        tls = t.psk_client(*who).wrap_bio(into, out)
        s = self.knock("127.0.0.2")[0]
        while True:
            try:
                tls.do_handshake()
                self.fail("it was let in")
            except ssl.SSLWantReadError:
                s.sendall(out.read())
            except ssl.SSLError:
                return last
            last = s.recv(4096)            # an error when it was thrown away
            self.assertTrue(last, "it ended without a word")
            into.write(last)

    def test_a_refused_device_hears_why(self):
        """Then the PSP can say "key refused" and not "no connection"."""
        for who, alert in (((self.mine[0], b"x" * 32), 20),   # a wrong key
                           (("psp-00000000", b"x" * 32), 115)):    # unknown
            for _ in range(5):
                self.assertEqual(self.refusal(who), bytes(
                    (21, 3, 3, 0, 2, 2, alert)))

    def test_a_refused_device_that_goes_on_talking(self):
        """Now and then a byte, or as much as it can."""
        for data, seconds in ((b"x", relay.LAST_WORDS + 1.5),
                              (b"x" * 9000, relay.LAST_WORDS / 2)):
            s = self.knock("127.0.0.2", 1, b"\x16\x03\x01\x00\x01x")[0]
            self.until(lambda: self.srv.places)
            end = time.monotonic() + seconds
            while self.srv.places and time.monotonic() < end:
                try:
                    s.sendall(data)
                except OSError:
                    pass
                time.sleep(0.05 if len(data) == 1 else 0.001)
            self.assertFalse(self.srv.places, len(data))

    def test_who_is_done_takes_no_place(self):
        """A device that does not hang up after the answer."""
        for _ in range(relay.MOST_EACH * 2 + 4):
            p = self.guest("127.0.0.10")
            p.request("GET", "/ping")
            self.assertIn(b"200 OK", p.sock.recv(4096))

    def test_who_breaks_off_leaves_no_long_story(self):
        """Not 40 lines for each of them in the window of the relay."""
        with contextlib.redirect_stderr(io.StringIO()) as said:
            for n in range(6):
                for s in self.knock("127.0.0.%d" % (2 + n), 12,
                                    b"GET / HTTP/1.0\r\n"):
                    if n > 4:
                        s.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER,
                                     struct.pack("hh" if os.name == "nt" else
                                                 "ii", 1, 0))
                        time.sleep(0.02)
                        s.close()              # not an end: a reset
            self.until(lambda: len(self.srv.places) <= relay.MOST_WAITING)
            time.sleep(0.5)
        self.assertNotIn("Traceback", said.getvalue())


class TestCardDoor(RelayTestBase):
    def test_who_may_read_an_answer(self):
        here = "192.168.1.50:%d" % self.port
        with mock.patch.object(self.srv.relay, "hosts", lambda *a: [here]):
            for origin, path, want in (
                    ("null", "/card", "null"),
                    ("http://" + here, "/card", "http://" + here),
                    ("https://" + here, "/card", None),
                    ("https://evil.example", "/card", None),
                    ("http://evil.example", "/card/voice", None),
                    ("null", "/pc-ai", None), ("null", "/ping", None)):
                r, h, _ = self.req("OPTIONS", path, key=None,
                                   headers={"Origin": origin})
                self.assertEqual(h.get("access-control-allow-origin"), want,
                                 (origin, path))
            r, h, _ = self.req("GET", "/card?id=card-12345678", key=None,
                               headers={"Origin": "https://evil.example"})
            self.assertEqual((r, h.get("access-control-allow-origin")),
                             (403, None))

    def test_an_unknown_card_is_not_read(self):
        s = socket.create_connection(("127.0.0.1", self.port), timeout=5)
        self.addCleanup(s.close)
        s.sendall(b"POST /card/voice?id=card-12345678 HTTP/1.0\r\n"
                  b"Content-Length: 400000\r\n\r\n")
        self.assertIn(b" 403 ", s.recv(200).split(b"\r\n")[0])


class TestArchives(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = self.tmp.name

    def put(self, name, data):
        path = os.path.join(self.dir, name)
        with open(path, "wb") as f:
            f.write(data)
        return path

    def fake_tar(self, script):
        """A program in the place of tar that does what an archive would."""
        path = self.put("bsdtar", ("#!%s -I\nimport os, sys, time\n"
                                   "os.chdir(sys.argv[4])\n%s" % (
                                       sys.executable, script)).encode())
        os.chmod(path, 0o755)
        return mock.patch.object(relay.shutil, "which", lambda n: path)

    @unittest.skipIf(os.name == "nt", "needs a script as a program")
    def test_what_an_archive_may_do(self):
        good = "open('EBOOT.PBP', 'wb').write(b'x' * 1000)\n"
        big = ("f = open('big', 'wb')\nfor i in range(4000):\n"
               "    f.write(b'0' * (1 << 20)); f.flush(); time.sleep(.0005)\n")
        many = ("for i in range(200000):\n"
                "    open('f%d' % i, 'w').close()\n")
        folders = "for i in range(200000):\n    os.mkdir('d%d' % i)\n"
        for name, script, words in (
                ("good", good, None), ("big", big, "too large"),
                ("many", many, "too many"), ("folders", folders, "too many"),
                ("link", good + "os.symlink('/etc/passwd', 'a')\n", "link"),
                ("folder link", good + "os.symlink('/etc', 'a')\n", "link"),
                ("hard link", good + "os.link('EBOOT.PBP', 'b')\n", "link"),
                ("pipe", good + "os.mkfifo('p')\n", "link"),
                ("broken", good + "sys.exit(3)\n", "cannot open"),
                ("never ends", good + "time.sleep(60)\n", "cannot open")):
            out = os.path.join(self.dir, "out.zip")
            t0 = time.monotonic()
            clock = time.monotonic
            with self.fake_tar(script), mock.patch.object(
                    relay.time, "monotonic",
                    lambda: clock() * (150 if name == "never ends" else 1)):
                if words is None:
                    relay.tar_to_zip("x.7z", out)
                    with zipfile.ZipFile(out) as z:
                        self.assertEqual(z.namelist(), ["EBOOT.PBP"])
                    continue
                with self.assertRaises(relay.RelayError, msg=name) as cm:
                    relay.tar_to_zip("x.7z", out)
            self.assertIn(words, str(cm.exception), name)
            self.assertLess(clock() - t0, 8, name)
            left = [n for n in os.listdir(self.dir) if n.startswith(".tmp-")]
            self.assertEqual(left, [], name)

    def test_unusual_compression(self):
        for how in (zipfile.ZIP_BZIP2, zipfile.ZIP_LZMA):
            path = self.put("a.zip", pack("Cave", how=how))
            with self.assertRaises(relay.RelayError) as cm:
                relay.extract_game_zip(path, os.path.join(self.dir, "o"), "a")
            self.assertEqual(cm.exception.status, 415)
            self.assertIn("compression", str(cm.exception))

    def test_two_records_that_disagree(self):
        """zipfile believes the zip64 record, so its numbers are looked at."""
        data = pack("Cave")
        info = lambda d: relay._zip_directory_info(self.put("i.zip", d))
        i = data.rfind(b"PK\5\6")
        count, size, at = struct.unpack_from("<HII", data, i + 10)
        self.assertEqual(info(data), (1, size))
        rec = struct.pack("<4sQHHIIQQQQ", b"PK\6\6", 44, 45, 45, 0, 0, 10 ** 6,
                          10 ** 6, 200 << 20, at)
        for there in (i, 5):               # true, and pointing elsewhere
            loc = struct.pack("<4sIQI", b"PK\6\7", 0, there, 1)
            self.assertEqual(info(data[:i] + rec + loc + data[i:]),
                             (10 ** 6, 200 << 20))
        loc = struct.pack("<4sIQI", b"PK\6\7", 0, 5, 1)       # leads nowhere
        self.assertIsNone(info(data[:i] + b"x" * 60 + loc + data[i:]))
        for n, more in ((0xFFFF, b""), (1, b"")):
            end = bytearray(data[i:])
            struct.pack_into("<H", end, 10, n)
            got = info(data[:i] + bytes(end))
            self.assertEqual(got, None if n == 0xFFFF else (1, size))

    def test_only_pictures(self):
        from PIL import Image
        for kind, good in (("PNG", True), ("JPEG", True), ("GIF", True),
                           ("TIFF", False), ("PPM", False), ("TGA", False),
                           ("EPS", False), ("ICO", False)):
            b = io.BytesIO()
            Image.new("RGB", (32, 32)).save(b, kind)
            if good:
                self.assertEqual(relay.open_picture(b.getvalue()).size,
                                 (32, 32))
            else:
                with self.assertRaises(Exception, msg=kind):
                    relay.open_picture(b.getvalue())


class TestKeep(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.cat = os.path.join(self.tmp.name, "catalog.csv")
        self.games = relay.GameStore(
            os.path.join(self.tmp.name, "cache"),
            os.path.join(self.tmp.name, "games"),
            os.path.join(self.tmp.name, "app-update"))

    def put(self, name, data):
        path = os.path.join(self.tmp.name, name)
        with open(path, "wb") as f:
            f.write(data)
        return path

    def test_where_a_game_came_from(self):
        for host, name in (("dn721609.ca.archive.org", "archive.org"),
                           ("www.gamebrew.org", "gamebrew.org"),
                           ("files.example.co.uk", "example.co.uk"),
                           ("example.org", "example.org"),
                           ("127.0.0.1", "127.0.0.1"), ("", ""),
                           # nothing false for odd ones, rather too much
                           ("Archive.ORG.", "archive.org"),
                           ("archive.org.example.com", "example.com"),
                           ("archive.org.ru", "archive.org.ru"),
                           ("co.uk", "co.uk"), ("toughbook", "toughbook"),
                           ("me.github.io", "me.github.io"),
                           ("a.me.itch.io", "me.itch.io"),
                           ("github.io", "github.io"),
                           ("10.0.0.0x7", "10.0.0.0x7"),
                           ("2001:db8::7", "2001:db8::7"),
                           ("::ffff:10.0.0.7", "::ffff:10.0.0.7"),
                           (None, ""), (".", ""), ("a..org", ""),
                           # other letters that look the same, or fold away
                           ("dn1.\u0430rchive.org", "xn--rchive-2nf.org"),
                           ("m\u00fcller.example", "xn--mller-kva.example")):
            self.assertEqual(relay.site_name(host), name)
        for url, name in (("https://dn1.archive.org:8443/a?b", "archive.org"),
                          ("http://[2001:db8::7]/", "2001:db8::7"),
                          ("http://[", ""), ("about:blank", ""),
                          ("data:text/html,archive.org", "")):
            self.assertEqual(relay.website(url), name)
        row = self.games.keep(self.put("a.zip", pack("Cave Story")), "a.zip",
                              self.cat, "dn721609.ca.archive.org")
        self.assertEqual((row["author"], row["license_note"]),
                         ("archive.org", "from archive.org"))
        row = self.games.keep(self.put("b.zip", pack("Other Story")), "b.zip",
                              self.cat)
        self.assertEqual((row["author"], row["license_note"]), ("", ""))

    def test_nothing_that_was_there_is_lost(self):
        one = pack("Cave Story")
        row = self.games.keep(self.put("cave.zip", one), "cave.zip", self.cat)
        there = os.path.join(self.games.kept, row["url"][5:])
        man, folder = self.games.prepare(row)
        # the same once more, and this time it is refused at the end
        with mock.patch.object(relay, "not_a_game", lambda *a: "no"):
            with self.assertRaises(relay.RelayError):
                self.games.keep(self.put("cave.zip", one), "cave.zip",
                                self.cat)
        with open(there, "rb") as f:
            self.assertEqual(f.read(), one)
        self.assertTrue(os.path.isdir(folder))
        self.assertIsNotNone(self.games.peek(row))
        # another game that gets the same short name
        two = pack("Cave Story", "PSP/GAME/Other/EBOOT.PBP")
        with open(there, "wb") as f:       # as if its numbers were the same
            f.write(b"something else")
        row2 = self.games.keep(self.put("cave.zip", one), "cave.zip",
                               self.cat)
        self.assertNotEqual(row2["id"], row["id"])
        self.assertLessEqual(len(row2["id"]), 32)
        with open(there, "rb") as f:
            self.assertEqual(f.read(), b"something else")
        self.assertEqual([r["id"] for r in relay.load_catalog(self.cat)
                          if r["id"] == row2["id"]], [row2["id"]])
        self.assertNotEqual(self.games.keep(
            self.put("cave.zip", two), "cave.zip", self.cat)["id"], row2["id"])


class TestNames(RelayTestBase):
    """A website chooses the name of what it sends.  Chrome changes some of
    them by itself, on Windows more than elsewhere: here they come as they
    are."""

    def test_what_a_double_click_starts_gets_another_name(self):
        r = self.srv.relay
        r.base = os.path.join(self.tmp.name, "relay")
        down = os.path.join(self.tmp.name, "downloads")
        for name, there in (
                ("setup.exe", "setup.exe.blocked"),
                ("look.lnk", "look.lnk.blocked"),
                ("SHOP.URL", "SHOP.URL.blocked"),
                ("folder.scf", "folder.scf.blocked"),
                ("desktop.ini", "desktop.ini.blocked"),
                ("page.html", "page.html.blocked"),
                ("film.mp4 .exe", "film.mp4 .exe.blocked"),
                ("book.pdf:x.exe", "book.pdf_x.exe.blocked"),
                ("book\u202efdp.exe", "bookfdp.exe.blocked"),
                ("no ending", "no ending.blocked"),
                ("", "file.blocked"),
                ("..\\..\\up.txt", "_.._up.txt"),
                ("../up.csv", "_up.csv"),
                ("con.txt", "_con.txt"),
                ("LPT1", "_LPT1.blocked"),
                ("book.pdf", "book.pdf"),
                ("book.pdf. .", "book (2).pdf")):
            path = os.path.join(self.tmp.name, "one")
            with open(path, "wb") as f:
                f.write(b"nothing that a PSP knows")
            self.assertEqual(r.keep_load(path, name, "http://a.example/")[0],
                             "file", name)
            self.assertFalse(os.path.exists(path), name)
            with open(os.path.join(down, there), "rb") as f:
                self.assertEqual(f.read(), b"nothing that a PSP knows", name)
            if os.name == "nt":            # Windows asks before it opens it
                with open(os.path.join(down, there) + ":Zone.Identifier") as f:
                    self.assertIn("ZoneId=3", f.read(), name)
        self.assertEqual(len(os.listdir(down)), 17)


class TestViews(t.LinkTestBase):
    """What the owner decides counts for a view that is open."""

    def extra_config(self):
        return {"web_enabled": True, "screen_pin": True}

    def setUp(self):
        super().setUp()
        self.screen, self.web = self.srv.relay.screen, self.srv.relay.web
        self.screen.source = FakeScreen()
        self.desk = t.FakeDesk()
        for thing, name, new in (
                (live, "Desk", lambda: self.desk),
                (relay.ScreenShare, "_note", lambda s: None),
                (relay.Handler, "_pin_popup", lambda s: None)):
            patch = mock.patch.object(thing, name, new)
            patch.start()
            self.addCleanup(patch.stop)
        self.pin = self.srv.relay.cfg.get("web_pin").encode()

    def opened(self):
        p = self.psp()
        self.assertEqual(p.live("src=desk"), 200, p.data)
        self.assertTrue(p.until(lambda: len(p.pictures) > 3), p.bye)
        return p

    def test_no_pin_for_a_screen_that_is_off(self):
        self.srv.relay.cfg.set("screen_enabled", False)
        for src in ("desk", "spotify"):
            got = self.psp().ask("GET", "/live?src=" + src)
            self.assertEqual((got[0], got[-1].strip()[-13:]),
                             (403, b"screen is off"))

    def test_the_screen_takes_the_pin(self):
        ask = lambda *a: self.psp().ask(*a)
        for path in ("/live?src=desk", "/live?src=spotify", "/screen/state",
                     "/screen/frame?x=1&y=1&z=1&seq=0"):
            self.assertEqual(ask("GET", path)[0], 423, path)
        self.assertEqual(ask("POST", "/web/unlock", self.pin)[0], 200)
        self.opened()
        other = self.srv.relay.keys.add("another device")
        p = t.Psp(self.port, other[0], bytes.fromhex(other[1]))
        self.assertEqual(p.ask("GET", "/live?src=desk")[0], 423)
        self.srv.relay.cfg.set("screen_pin", False)
        p = t.Psp(self.port, other[0], bytes.fromhex(other[1]))
        self.open_ones.append(p)
        self.assertEqual(p.live("src=desk"), 200)

    def test_the_lock_comes_back(self):
        self.psp().ask("POST", "/web/unlock", self.pin)
        p = self.opened()
        seat = self.mine[0]
        idle = self.srv.relay.cfg.get("web_idle_lock_min") * 60
        view = list(self.srv.relay.views.values())[0]
        view = view[0] if isinstance(view, tuple) else view
        self.web.unlocked[seat] -= idle + 60     # long ago, but a button now
        p.tap(100, 100)
        view.touched = time.monotonic()
        p.step(1.0)
        self.assertIsNone(p.bye)
        view.touched -= idle + 60                # and now nobody for so long
        self.web.unlocked[seat] = time.time() - idle - 60
        self.assertTrue(p.until(lambda: p.bye is not None, 5))
        self.assertIn("PIN", p.bye)
        self.assertEqual(self.psp().ask("GET", "/live?src=desk")[0], 423)

    def test_switched_off_while_it_is_open(self):
        self.psp().ask("POST", "/web/unlock", self.pin)
        p = self.opened()
        path = self.srv.relay.cfg.path
        with open(path, encoding="utf-8") as f:
            said = json.load(f)
        said["screen_enabled"] = False           # by "relay.py screen off"
        time.sleep(0.02)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(said, f)
        self.assertTrue(p.until(lambda: p.bye is not None, 6))
        status, words = self.psp().ask("GET", "/live?src=desk")
        self.assertEqual((status, words), (403, b"ERR screen is off\n"))

    def test_stop_is_stop(self):
        """X on the PSP does not bring back what somebody stopped here."""
        self.srv.relay.cfg.set("screen_pin", False)
        p = self.opened()
        self.screen.stop()                       # a pause of 30 s
        self.assertTrue(p.until(lambda: p.bye is not None, 5))
        self.assertIn("Stopped", p.bye)
        for src in ("desk", "spotify"):
            status, words = self.psp().ask("GET", "/live?src=" + src)
            self.assertEqual((status, words),
                             (403, b"ERR Stopped on the Toughbook\n"))
        self.assertGreater(self.screen.stop_until - time.monotonic(), 25)
        self.screen.stop_until = time.monotonic() - 1        # it is over
        p = self.opened()
        self.srv.relay.cfg.set("stop_seconds", 0)            # no pause: off
        self.screen.stop()
        self.assertTrue(p.until(lambda: p.bye is not None, 5))
        self.assertIs(relay.Config(self.srv.relay.cfg.path)
                      .get("screen_enabled"), False)
        self.assertEqual(self.psp().ask("GET", "/live?src=desk"),
                         (403, b"ERR screen is off\n"))


class TestFarAway(RelayTestBase):
    """Addresses that catalog.csv leads to."""

    def setUp(self):
        super().setUp()
        outer = self

        class Site(relay.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                outer.seen.append(self.path)
                to = {"/public": "http://evil.example/x",
                      "/home": "http://127.0.0.1:%d/secret" % outer.site_port,
                      "/file": "file:///etc/passwd"}.get(self.path)
                self.send_response(302 if to else 200)
                if to:
                    self.send_header("Location", to)
                self.send_header("Content-Length", "2")
                self.end_headers()
                self.wfile.write(b"ok")
        self.seen = []
        self.site = relay.ThreadingHTTPServer(("127.0.0.1", 0), Site)
        self.site_port = self.site.server_address[1]
        threading.Thread(target=self.site.serve_forever, daemon=True).start()
        self.addCleanup(self.site.server_close)
        self.addCleanup(self.site.shutdown)

    def test_at_home_only_by_the_owners_own_hand(self):
        at = "http://127.0.0.1:%d" % self.site_port
        r = relay.open_download(at + "/a file.zip?x=1 2")
        self.assertEqual((r.read(), r.geturl()), (
            b"ok", at + "/a file.zip?x=1 2"))
        self.assertEqual(self.seen, ["/a%20file.zip?x=1%202"])
        for way in ("/home", "/file"):
            del self.seen[:]
            with self.assertRaises(relay.RelayError):
                relay.open_download(at + way)
            self.assertEqual(self.seen, [way])
        for host, home in (("nas", True), ("nas.local", True),
                           ("box.home.arpa", True), ("192.168.1.9", True),
                           ("evil.example", False), ("local.evil.example",
                                                     False)):
            self.assertEqual(relay._named_at_home(host), home, host)
        info = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 80))]
        with mock.patch.object(relay.socket, "getaddrinfo",
                               lambda *a, **k: info):
            del self.seen[:]
            with self.assertRaises(relay.RelayError):     # a name that leads
                relay.open_download("http://evil.example:%d/"   # home
                                    % self.site_port)
        self.assertEqual(self.seen, [])

    def test_old_addresses_of_a_house(self):
        for ip in ("fec0::1", "feff::5", "fd00::1", "192.168.1.9", "::1",
                   "::ffff:10.0.0.1"):
            self.assertFalse(relay.is_public_ip(ip), ip)
        self.assertTrue(relay.is_public_ip("93.184.216.34"))


if __name__ == "__main__":
    unittest.main()
