"""Tests for relay.py.  No real external network calls are made:
outbound helpers (http_json, fetch_page, open_download, getaddrinfo) are
mocked, and the browser tests only load pages from a local test server.
Run:  python -m unittest -v test_relay
"""

import base64
import contextlib
import hashlib
import html
import http.client
import http.server
import io
import json
import os
import re
import shutil
import signal
import socket
import ssl
import struct
import sys
import subprocess
import tempfile
import threading
import time
import unittest
import urllib.parse
import zipfile
import zlib
from unittest import mock

import relay

KEY = "TESTKEY234"
# Most tests run with everything switched on, as in the house this server was
# made for.  What a new installation answers is in test_doors.py.
AT_HOME = {"listen": ["*"], "link_only": False, "shared_key": True,
           "claude_model": "claude-opus-5-5", "ai_mode": "auto",
           "ai_silence": True, "local_ai_name": "Toughbook AI",
           "web_home": "https://www.google.com/", "web_downloads": True,
           "screen_enabled": True, "screen_pin": False, "stop_seconds": 30,
           "voice": True, "card_page": True, "add_by_itself": True}
CATALOG = (
    "id,title,author,category,size_kb,url,license_note,icon_url\n"
    "ex1,EXAMPLE One,Nobody,game,10,https://example.invalid/a.zip,EXAMPLE,"
    "https://example.invalid/a.png\n"
    "ex2,Caf\u00e9 | Pipe,Nobody,app,20,https://example.invalid/b.zip,EXAMPLE\n"
    "bad1,File Scheme,Nobody,app,1,file:///etc/passwd,must be skipped\n"
    "bad id!,Bad Id,Nobody,app,1,https://example.invalid/c.zip,skipped\n"
)


class FakeDownload(io.BytesIO):
    def __init__(self, data, headers, url="https://example.invalid/a.zip"):
        super().__init__(data)
        self.headers = headers
        self._url = url

    def geturl(self):
        return self._url


class RelayTestBase(unittest.TestCase):
    config_extra = {}

    def extra_config(self):
        """Config for this test (override when it depends on setUp)."""
        return dict(self.config_extra)

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(
            ignore_cleanup_errors=True)        # Chrome may still be writing
        self.addCleanup(self.tmp.cleanup)
        self.cfg_path = os.path.join(self.tmp.name, "config.json")
        cfg = dict(AT_HOME, pairing_key=KEY)
        cfg.update(self.extra_config())
        with open(self.cfg_path, "w", encoding="utf-8") as f:
            json.dump(cfg, f)
        with open(os.path.join(self.tmp.name, "catalog.csv"), "w",
                  encoding="utf-8") as f:
            f.write(CATALOG)
        env = mock.patch.dict(os.environ)
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop("ANTHROPIC_API_KEY", None)
        no_local = mock.patch.object(relay, "local_http_json",
                                     side_effect=relay.RelayError(
                                         "network error reaching 127.0.0.1"))
        self.local_ai = no_local.start()
        self.addCleanup(no_local.stop)
        self.srv = relay.make_server(self.cfg_path, host="127.0.0.1", port=0,
                                     quiet=True)
        self.port = self.srv.server_address[1]
        t = threading.Thread(target=self.srv.serve_forever, daemon=True)
        t.start()
        self.addCleanup(t.join, 5)
        self.addCleanup(self.srv.server_close)
        self.addCleanup(self.srv.shutdown)
        self.addCleanup(self.srv.relay.shutdown)       # as main() ends it

    def req(self, method, path, body=None, key=KEY, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        h = dict(headers or {})
        if key is not None:
            h["X-AE-Key"] = key
        conn.request(method, path, body=body, headers=h)
        r = conn.getresponse()
        data = r.read()
        conn.close()
        return r.status, dict((k.lower(), v) for k, v in r.getheaders()), data

    def text(self, method, path, **kw):
        status, headers, data = self.req(method, path, **kw)
        data.decode("ascii")  # must be pure ASCII
        self.assertEqual(int(headers["content-length"]), len(data))
        return status, data.decode("ascii").split("\n")


class TestAuth(RelayTestBase):
    def test_missing_key_rejected(self):
        status, lines = self.text("GET", "/ping", key=None)
        self.assertEqual(status, 403)
        self.assertTrue(lines[0].startswith("ERR "))

    def test_wrong_key_rejected(self):
        status, lines = self.text("GET", "/ping", key="WRONG")
        self.assertEqual(status, 403)
        self.assertTrue(lines[0].startswith("ERR "))

    def test_error_never_contains_key(self):
        _, _, data = self.req("GET", "/ping", key="WRONG")
        self.assertNotIn(KEY.encode(), data)

    def test_non_lan_client_rejected(self):
        with mock.patch.object(relay, "client_allowed", return_value=False):
            with self.assertRaises(ConnectionError):      # not even an answer
                self.text("GET", "/ping")
        self.assertEqual(self.text("GET", "/ping")[0], 200)

    def test_client_allowed_ranges(self):
        for ip in ("192.168.1.20", "10.0.0.5", "172.16.3.4", "127.0.0.1",
                   "169.254.1.1", "::ffff:192.168.0.2", "fe80::1%eth0"):
            self.assertTrue(relay.client_allowed(ip), ip)
        for ip in ("8.8.8.8", "172.32.0.1", "100.64.0.1", "2001:4860::1",
                   "::ffff:8.8.8.8", "garbage"):
            self.assertFalse(relay.client_allowed(ip), ip)

    def test_unknown_endpoint_and_method(self):
        self.assertEqual(self.text("GET", "/nope")[0], 404)
        status, lines = self.text("GET", "/claude")
        self.assertEqual(status, 405)
        self.assertTrue(lines[0].startswith("ERR "))


class TestBasics(RelayTestBase):
    def test_ping(self):
        status, lines = self.text("GET", "/ping")
        self.assertEqual(status, 200)
        self.assertEqual(lines[0], "OK")
        self.assertTrue(lines[1].isdigit())
        self.assertRegex(lines[2], r"^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d$")

    def test_catalog(self):
        status, lines = self.text("GET", "/catalog")
        self.assertEqual(status, 200)
        self.assertEqual(lines[0], "OK")
        self.assertEqual(lines[1], "2")       # bad rows skipped
        rows = [l.split("|") for l in lines[2:4]]
        self.assertEqual(rows[0], ["ex1", "EXAMPLE One", "Nobody", "game",
                                   "10", "EXAMPLE"])
        self.assertEqual(len(rows[1]), 6)     # '|' in title was neutralised
        self.assertEqual(rows[1][1], "Cafe / Pipe")
        self.assertNotIn("example.invalid", "\n".join(lines))  # no URLs

    def test_the_catalog_in_the_readme_works(self):
        with open(os.path.join(relay.HERE, "README.md"), encoding="utf-8") as f:
            lines = re.search(r"((?: {4}\S.*\n)+)", f.read().split(
                "## The homebrew catalog")[1])[1].splitlines()
        path = os.path.join(self.tmp.name, "examples.csv")
        with open(path, "w", encoding="utf-8") as f:
            f.write("\n".join(l[4:] for l in lines) + "\n")
        rows = relay.load_catalog(path)
        self.assertEqual(len(rows), len(lines) - 1)
        for r in rows:
            self.assertIn("EXAMPLE", r["title"])
            self.assertIn("example.invalid", r["url"])

    def test_pairing_key_generated(self):
        path = os.path.join(self.tmp.name, "fresh.json")
        cfg = relay.Config(path)
        self.assertTrue(cfg.created_key)
        self.assertEqual(len(cfg.get("pairing_key")), 10)
        again = relay.Config(path)
        self.assertFalse(again.created_key)
        self.assertEqual(again.get("pairing_key"), cfg.get("pairing_key"))


class TestGet(RelayTestBase):
    def test_no_file_goes_around_the_checks(self):
        """Older versions passed a file from the catalog on as it came.  Now
        there is only the way through /get/manifest."""
        with mock.patch.object(relay, "open_download") as od:
            for path in ("/get?id=ex1", "/get?id=nope", "/get", "/get?id=bad1",
                         "/get?id=https://evil.example/x",
                         "/get?url=https://evil.example/x"):
                status, lines = self.text("GET", path)
                self.assertEqual(status, 404, path)
                self.assertTrue(lines[0].startswith("ERR "), path)
            od.assert_not_called()

    def test_addresses_at_home_that_look_like_the_internet(self):
        me = {4: "81.2.69.144", 6: "2a02:1234:5678:9a00::5"}
        with mock.patch.object(relay, "way_out", lambda ip: relay._ip(
                me[ip.version])):
            for a, public in (("2a02:1234:5678:9a00::5", False),      # itself
                              ("2a02:1234:5678:9a00::77", False),     # a camera
                              ("2a02:1234:5678:9aff::1", False),      # the router
                              ("2a02:1234:5678:9b00::1", True),       # a neighbour
                              ("81.2.69.160", False), ("81.2.70.1", True),
                              ("2606:4700::1111", True), ("1.1.1.1", True),
                              ("64:ff9b::c0a8:101", False),           # 192.168.1.1
                              ("2002:c0a8:101::1", False), ("::1", False)):
                self.assertEqual(relay.is_public_ip(a), public, a)
        for a in ("192.168.1.50", "10.8.0.2"):               # as usual
            with mock.patch.object(relay, "way_out", lambda ip: relay._ip(a)):
                self.assertTrue(relay.is_public_ip("81.2.69.160"))
        with mock.patch.object(relay, "way_out", lambda ip: None):
            self.assertTrue(relay.is_public_ip("81.2.69.160"))
            self.assertFalse(relay.is_public_ip("192.168.1.1"))
        self.assertEqual(str(relay.way_out(relay._ip("127.0.0.1"))),
                         "127.0.0.1")

    def test_a_tiny_file_with_a_huge_picture(self):
        def png(w, h):
            def part(kind, data):
                return struct.pack(">I", len(data)) + kind + data + struct.pack(
                    ">I", zlib.crc32(kind + data))
            z = zlib.compressobj(9)
            rows = b"".join(z.compress(b"\0" * (w // 8 + 1)) for _ in range(h))
            return b"\x89PNG\r\n\x1a\n" + part(b"IHDR", struct.pack(
                ">IIBBBBB", w, h, 1, 0, 0, 0, 0)) + part(
                b"IDAT", rows + z.flush()) + part(b"IEND", b"")
        bomb = png(10000, 10000)
        self.assertLess(len(bomb), 20000)
        began = time.monotonic()
        self.assertIsNone(relay.image_to_rgba(bomb, 64))
        self.assertIsNone(relay.image_fit_rgba(bomb, 64))
        self.assertIsNone(relay.cover_jpeg(bomb))
        self.assertLess(time.monotonic() - began, 1.0)
        self.assertEqual(len(relay.image_to_rgba(png(800, 800), 64)), 16384)

    def test_file_scheme_refused_by_downloader(self):
        for url in ("file:///etc/passwd", "ftp://example.invalid/x"):
            with self.assertRaises(relay.RelayError):
                relay.open_download(url)


def fake_dns(mapping):
    def getaddrinfo(host, port, *a, **kw):
        if host not in mapping:
            raise socket.gaierror("unknown host in test")
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, port))
                for ip in mapping[host]]
    return getaddrinfo


class TestRead(RelayTestBase):
    config_extra = {"web_enabled": True, "pin_popup": False}

    def setUp(self):
        super().setUp()
        self.text("POST", "/web/unlock",
                  body=self.srv.relay.cfg.get("web_pin").encode())

    def test_only_with_the_web_switched_on(self):
        """A page as text is the web, too: the same switch, the same list and
        the same PIN.  Nothing is looked up or fetched before that."""
        change, page = self.srv.relay.cfg.change, "/read?url=http://pub.test/"
        with mock.patch.object(relay, "fetch_page", return_value=(
                "http://pub.test/", "text/plain", b"hello")) as fetch:
            for new, want in (({}, 200), ({"web_enabled": False}, 403),
                              ({"web_enabled": True,
                                "web_clients": ["192.0.2.7"]}, 403),
                              ({"web_clients": []}, 200)):
                change(new)
                status, lines = self.text("GET", page)
                self.assertEqual(status, want, new)
                if want == 403:
                    self.assertEqual(lines[0], "ERR web disabled")
            self.srv.relay.web.unlocked.clear()
            self.assertEqual(self.text("GET", page)[1][0], "ERR locked")
            self.assertEqual(fetch.call_count, 2)

    def test_ssrf_blocked(self):
        dns = fake_dns({
            "localhost": ["127.0.0.1"], "127.0.0.1": ["127.0.0.1"],
            "192.168.1.1": ["192.168.1.1"], "10.0.0.1": ["10.0.0.1"],
            "169.254.169.254": ["169.254.169.254"],
            "intranet.test": ["10.1.2.3"],
            "mixed.test": ["93.184.216.34", "127.0.0.1"],
            "0.0.0.0": ["0.0.0.0"],
        })
        targets = ["http://localhost/", "http://127.0.0.1:8765/ping",
                   "http://192.168.1.1/admin", "http://10.0.0.1/",
                   "http://169.254.169.254/latest/meta-data/",
                   "https://intranet.test/secret", "http://mixed.test/",
                   "http://0.0.0.0/"]
        with mock.patch.object(socket, "getaddrinfo", dns), \
                mock.patch.object(socket, "create_connection") as cc:
            for t in targets:
                with self.assertRaises(relay.RelayError, msg=t) as cm:
                    relay.fetch_page(t)
                self.assertIn("blocked", str(cm.exception), t)
            cc.assert_not_called()

    def test_ssrf_blocked_over_http(self):
        import urllib.parse
        real = socket.getaddrinfo

        def dns(host, *a, **kw):
            if host == "intranet.test":
                return [(socket.AF_INET, socket.SOCK_STREAM, 6, "",
                         ("10.1.2.3", 80))]
            return real(host, *a, **kw)
        with mock.patch.object(socket, "getaddrinfo", dns):
            status, lines = self.text(
                "GET", "/read?url=" +
                urllib.parse.quote("http://intranet.test/x", safe=""))
        self.assertEqual(status, 403)
        self.assertTrue(lines[0].startswith("ERR blocked"))

    def test_bad_schemes(self):
        for u in ("file:///etc/passwd", "ftp://example.com/", "gopher://x/",
                  "http://user:pw@example.com/", "notaurl"):
            with self.assertRaises(relay.RelayError, msg=u):
                relay.fetch_page(u)
        status, lines = self.text("GET", "/read")
        self.assertEqual(status, 400)

    def test_redirect_to_private_blocked(self):
        dns = fake_dns({"pub.test": ["93.184.216.34"]})

        class Resp:
            status = 302

            def getheader(self, name, default=None):
                return ("http://169.254.169.254/" if name == "Location"
                        else default)

        class Conn:
            def __init__(self, *a):
                pass

            def request(self, *a, **kw):
                pass

            def getresponse(self):
                return Resp()

            def close(self):
                pass
        with mock.patch.object(socket, "getaddrinfo", dns), \
                mock.patch.object(relay, "_PinnedHTTPConnection", Conn):
            with self.assertRaises(relay.RelayError) as cm:
                relay.fetch_page("http://pub.test/")
        self.assertIn("cannot resolve", str(cm.exception))
        dns2 = fake_dns({"pub.test": ["93.184.216.34"],
                         "169.254.169.254": ["169.254.169.254"]})
        with mock.patch.object(socket, "getaddrinfo", dns2), \
                mock.patch.object(relay, "_PinnedHTTPConnection", Conn):
            with self.assertRaises(relay.RelayError) as cm:
                relay.fetch_page("http://pub.test/")
        self.assertIn("blocked", str(cm.exception))

    def test_good_websites_are_known_and_others_are_not_opened(self):
        """Windows gives Python only some root certificates; certifi has all."""
        relay.site_tls.cache_clear()
        self.addCleanup(relay.site_tls.cache_clear)
        full = relay.site_tls()
        self.assertEqual(full.verify_mode, ssl.CERT_REQUIRED)
        self.assertTrue(full.check_hostname)
        self.assertIs(relay.site_tls(), full)
        try:
            import certifi
            want = ssl.create_default_context(cafile=certifi.where())
            self.assertGreaterEqual(len(full.get_ca_certs()),
                                    len(want.get_ca_certs()))
        except ImportError:
            pass
        relay.site_tls.cache_clear()
        with mock.patch.dict(sys.modules, {"certifi": None}):
            plain = relay.site_tls()                # not installed: as before
        self.assertEqual(plain.verify_mode, ssl.CERT_REQUIRED)
        self.assertTrue(plain.check_hostname)

        def liar(conn):
            raise ssl.SSLCertVerificationError(1, "self-signed certificate")
        with mock.patch.object(relay, "resolve_public",
                               return_value="93.184.216.34"), \
                mock.patch.object(relay._PinnedHTTPSConnection, "connect",
                                  liar):
            status, lines = self.text("GET",
                                      "/read?url=https%3A%2F%2Fpub.test%2F")
            self.assertEqual((status, lines[0]), (
                502, "ERR this website cannot prove who it is"))
            with self.assertRaisesRegex(relay.RelayError, "cannot prove"):
                relay.open_download("https://pub.test/game.zip")

    def test_read_page(self):
        html = ("<html><head><title>Caf\u00e9 News</title>"
                "<script>var secret=1;</script></head><body>"
                "<p>" + "word " * 40 + "</p><p>\u201cquoted\u201d \u2014 "
                "done</p></body></html>").encode("utf-8")
        with mock.patch.object(relay, "fetch_page", return_value=(
                "https://pub.test/", "text/html; charset=utf-8", html)):
            status, lines = self.text("GET",
                                      "/read?url=https%3A%2F%2Fpub.test%2F")
        self.assertEqual(status, 200)
        self.assertEqual(lines[0], "OK")
        self.assertEqual(lines[1], "Cafe News")
        self.assertNotIn("secret", "\n".join(lines))
        self.assertIn('"quoted" - done', lines)
        self.assertTrue(all(len(l) <= 58 for l in lines))

    def test_read_cap(self):
        html = ("<p>" + "lorem ipsum " * 5000 + "</p>").encode()
        with mock.patch.object(relay, "fetch_page", return_value=(
                "https://pub.test/", "text/html", html)):
            status, _, data = self.req("GET", "/read?url=http%3A%2F%2Fp.test")
        self.assertEqual(status, 200)
        self.assertLessEqual(len(data), 12 * 1024 + 64)
        self.assertTrue(data.rstrip().endswith(b"[truncated]"))

    def test_read_rejects_binary(self):
        with mock.patch.object(relay, "fetch_page", return_value=(
                "https://pub.test/x.png", "image/png", b"\x89PNG")):
            status, lines = self.text("GET", "/read?url=http%3A%2F%2Fp.test")
        self.assertEqual(status, 415)


class TestUnconfigured(RelayTestBase):
    def test_claude_without_key(self):
        with mock.patch.object(relay, "http_json") as hj:
            status, lines = self.text("POST", "/claude", body=b"hello")
            hj.assert_not_called()
        self.assertEqual(status, 503)
        self.assertTrue(lines[0].startswith("ERR "))
        self.assertIn("Toughbook AI is not running", lines[0])
        self.assertNotIn("Claude", lines[0])    # nobody needs a key
        self.assertEqual(len(lines), 2)  # one line + trailing newline
        self.assertEqual(self.local_ai.call_count, 1)

    def test_claude_only_mode_without_key(self):
        self.srv.relay.cfg.data["ai_mode"] = "claude"
        status, lines = self.text("POST", "/claude", body=b"hello")
        self.assertEqual(status, 503)
        self.assertIn("API key", lines[0])
        self.local_ai.assert_not_called()

    def test_spotify_without_config(self):
        with mock.patch.object(relay, "http_json") as hj:
            for method, path in (("GET", "/spotify/now"),
                                 ("GET", "/spotify/playlists"),
                                 ("POST", "/spotify/play"),
                                 ("POST", "/spotify/pause"),
                                 ("POST", "/spotify/next"),
                                 ("POST", "/spotify/prev"),
                                 ("POST", "/spotify/playlist?id=abc")):
                status, lines = self.text(method, path)
                self.assertEqual(status, 503, path)
                self.assertTrue(lines[0].startswith("ERR Spotify"), path)
            hj.assert_not_called()


class TestSpotifyNeedsLogin(RelayTestBase):
    config_extra = {"spotify_client_id": "cid"}

    def test_client_id_but_no_token(self):
        status, lines = self.text("GET", "/spotify/now")
        self.assertEqual(status, 503)
        self.assertIn("spotify-login", lines[0])


class TestClaudeConfigured(RelayTestBase):
    """The owner chose Claude: ai_mode "claude"."""
    config_extra = {"anthropic_api_key": "sk-ant-SECRETSECRET",
                    "ai_mode": "claude"}

    def test_reply_and_history(self):
        calls = []

        def fake(method, url, headers=None, body=None, timeout=60):
            calls.append((method, url, headers, json.loads(body)))
            n = len(calls)
            return 200, {"stop_reason": "end_turn", "content": [
                {"type": "thinking", "thinking": "", "signature": "x"},
                {"type": "text", "text": "R\u00e9ply %d \u2013 " % n +
                 "long words " * 20}]}
        with mock.patch.object(relay, "http_json", fake):
            s1, l1 = self.text("POST", "/claude", body=b"first",
                               headers={"X-AE-Conv": "c1"})
            s2, l2 = self.text("POST", "/claude", body=b"second",
                               headers={"X-AE-Conv": "c1"})
            s3, _ = self.text("POST", "/claude", body=b"other",
                              headers={"X-AE-Conv": "c2"})
        self.assertEqual((s1, s2, s3), (200, 200, 200))
        self.assertEqual(l1[0], "OK")
        self.assertTrue(l1[1].startswith("[Claude] Reply 1 - long"))
        self.assertTrue(all(len(l) <= 58 for l in l1))
        method, url, headers, payload = calls[0]
        self.assertEqual((method, url), ("POST", relay.ANTHROPIC_URL))
        self.assertEqual(headers["x-api-key"], "sk-ant-SECRETSECRET")
        self.assertEqual(headers["anthropic-version"], "2023-06-01")
        self.assertEqual(payload["model"], "claude-opus-5-5")
        self.assertEqual(payload["max_tokens"], 4000)   # thinking + reply
        self.assertIn("system", payload)
        self.assertNotIn("temperature", payload)
        msgs = calls[1][3]["messages"]
        self.assertEqual([m["role"] for m in msgs],
                         ["user", "assistant", "user"])
        self.assertEqual(msgs[0]["content"], "first")
        self.assertEqual(len(calls[2][3]["messages"]), 1)  # separate conv

    def test_history_trimmed(self):
        sizes = []

        def fake(method, url, headers=None, body=None, timeout=60):
            sizes.append(len(json.loads(body)["messages"]))
            return 200, {"stop_reason": "end_turn",
                         "content": [{"type": "text", "text": "ok"}]}
        with mock.patch.object(relay, "http_json", fake):
            for i in range(16):
                self.text("POST", "/claude", body=b"q%d" % i)
        self.assertEqual(max(sizes), 2 * relay.HISTORY_TURNS + 1)
        self.assertEqual(sizes[-1] % 2, 1)  # always starts with a user turn

    def test_api_error_is_clean_and_secret_free(self):
        def fake(*a, **kw):
            return 401, {"type": "error", "error": {
                "type": "authentication_error",
                "message": "invalid x-api-key sk-ant-SECRETSECRET"}}
        with mock.patch.object(relay, "http_json", fake):
            status, _, data = self.req("POST", "/claude", body=b"hi")
        self.assertEqual(status, 502)
        self.assertTrue(data.startswith(b"ERR "))
        self.assertNotIn(b"SECRET", data)

    def test_refusal(self):
        def fake(*a, **kw):
            return 200, {"stop_reason": "refusal", "content": []}
        with mock.patch.object(relay, "http_json", fake):
            status, lines = self.text("POST", "/claude", body=b"hi")
        self.assertEqual(status, 502)
        self.assertIn("declined", lines[0])

    def test_empty_and_oversize_body(self):
        self.assertEqual(self.text("POST", "/claude", body=b"  ")[0], 400)
        self.assertEqual(self.text("POST", "/claude",
                                   body=b"x" * (relay.MAX_BODY + 1))[0], 413)


def ollama_reply(text, done="stop"):
    return 200, {"model": "gemma3:1b", "done": True, "done_reason": done,
                 "message": {"role": "assistant", "content": text}}


class TestLocalAI(RelayTestBase):
    """No Claude key: the Toughbook AI (Ollama on the laptop) answers."""

    def setUp(self):
        super().setUp()
        self.calls = []          # /api/chat payloads
        self.shows = []          # /api/show payloads
        self.replies = []
        self.show = (200, {"modelfile": "FROM blob\n", "details": {}})

        def fake(method, url, headers=None, body=None, timeout=60):
            if url.endswith("/api/show"):
                self.shows.append((url, json.loads(body)))
                if isinstance(self.show, Exception):
                    raise self.show
                return self.show
            self.calls.append((method, url, json.loads(body)))
            return self.replies.pop(0) if self.replies else \
                ollama_reply("Hi there \u2013 friend")
        self.local_ai.side_effect = fake

    def test_reply_tagged_and_history_shared(self):
        with mock.patch.object(relay, "http_json") as hj:
            s1, l1 = self.text("POST", "/claude", body=b"hello",
                               headers={"X-AE-Conv": "c1"})
            s2, l2 = self.text("POST", "/claude", body=b"again",
                               headers={"X-AE-Conv": "c1"})
            hj.assert_not_called()
        self.assertEqual((s1, s2), (200, 200))
        self.assertEqual(l1[:2], ["OK", "[Toughbook AI] Hi there - friend"])
        method, url, payload = self.calls[0]
        self.assertEqual((method, url),
                         ("POST", "http://127.0.0.1:11434/api/chat"))
        self.assertEqual(payload["model"], "gemma3:1b")
        self.assertIs(payload["stream"], False)
        self.assertIs(payload["think"], False)
        self.assertEqual(payload["messages"][0],
                         {"role": "system", "content": relay.LOCAL_AI_SYSTEM})
        self.assertEqual(payload["messages"][1:],
                         [{"role": "user", "content": "hello"}])
        self.assertEqual(payload["options"],
                         {"num_predict": relay.LOCAL_AI_MAX_TOKENS})
        second = self.calls[1][2]["messages"]
        self.assertEqual([m["role"] for m in second],
                         ["system", "user", "assistant", "user"])
        self.assertEqual(second[2]["content"], "Hi there \u2013 friend")
        self.assertEqual(self.shows, [("http://127.0.0.1:11434/api/show",
                                       {"model": "gemma3:1b"})])  # cached

    def test_custom_model_keeps_its_own_system_prompt(self):
        self.srv.relay.cfg.data.update(local_ai_model="house-model",
                                       local_ai_name="HOUSE AI\u2122\n")
        self.show = (200, {"system": "  You are HOUSE MODEL.  "})
        status, lines = self.text("POST", "/claude", body=b"hi")
        self.assertEqual(lines[1], "[HOUSE AI] Hi there - friend")
        system = self.calls[0][2]["messages"][0]["content"]
        self.assertEqual(system, "You are HOUSE MODEL.\n\n" +
                         relay.LOCAL_AI_SYSTEM)

    def test_system_prompt_from_modelfile(self):
        self.show = (200, {"modelfile": 'FROM x\nSYSTEM """Line one\nLine '
                                        'two"""\nPARAMETER top_k 64\n'})
        self.text("POST", "/claude", body=b"hi")
        self.assertTrue(self.calls[0][2]["messages"][0]["content"]
                        .startswith("Line one\nLine two\n\nYou are "))
        self.srv.relay.claude.model_info.clear()
        self.show = (200, {"modelfile": "FROM x\nSYSTEM Be brief.\n"})
        self.text("POST", "/claude", body=b"hi")
        self.assertTrue(self.calls[1][2]["messages"][0]["content"]
                        .startswith("Be brief.\n\nYou are "))

    def test_show_error_falls_back_to_plain_rules(self):
        self.show = (404, {"error": "model not found"})
        self.replies = [(404, {"error": "model 'gemma3:1b' not found"})]
        status, lines = self.text("POST", "/claude", body=b"q")
        self.assertEqual(status, 503)
        self.assertIn("ollama pull gemma3:1b", lines[0])

    def test_ollama_down_is_one_attempt(self):
        self.show = relay.RelayError("network error reaching 127.0.0.1")
        status, lines = self.text("POST", "/claude", body=b"q")
        self.assertEqual(status, 503)
        self.assertIn("Toughbook AI is not running", lines[0])
        self.assertEqual(self.calls, [])

    def test_config_url_model_and_context(self):
        self.srv.relay.cfg.data.update(local_ai_url="http://10.0.0.9:9999/",
                                       local_ai_model="qwen3:1.7b",
                                       local_ai_ctx=4096)
        self.assertEqual(self.text("POST", "/claude", body=b"hi")[0], 200)
        self.assertEqual(self.calls[0][1], "http://10.0.0.9:9999/api/chat")
        self.assertEqual(self.calls[0][2]["model"], "qwen3:1.7b")
        self.assertEqual(self.calls[0][2]["options"]["num_ctx"], 4096)
        self.srv.relay.cfg.data["local_ai_ctx"] = "junk"
        self.assertEqual(self.text("POST", "/claude", body=b"hi")[0], 200)
        self.assertNotIn("num_ctx", self.calls[1][2]["options"])

    def test_thinking_stripped_and_cut_off(self):
        self.replies = [ollama_reply("<think>hmm\nmore</think>\nAnswer",
                                     done="length")]
        status, lines = self.text("POST", "/claude", body=b"q")
        self.assertEqual(status, 200)
        self.assertEqual(lines[1], "[Toughbook AI] Answer")
        self.assertIn("[cut off - ask me to continue]", lines)

    def test_model_without_thinking_switch_is_retried(self):
        self.replies = [(400, {"error": "\"gemma3:1b\" does not support "
                                        "thinking"}), ollama_reply("ok")]
        status, lines = self.text("POST", "/claude", body=b"q")
        self.assertEqual((status, lines[1]), (200, "[Toughbook AI] ok"))
        self.assertIn("think", self.calls[0][2])
        self.assertNotIn("think", self.calls[1][2])

    def test_model_missing(self):
        self.replies = [(404, {"error": "model 'gemma3:1b' not found"})]
        status, lines = self.text("POST", "/claude", body=b"q")
        self.assertEqual(status, 503)
        self.assertIn("ollama pull gemma3:1b", lines[0])

    def test_empty_and_error_replies(self):
        self.replies = [ollama_reply("<think>only thinking</think>"),
                        (500, {"error": "llama runner process has "
                                        "terminated"})]
        status, lines = self.text("POST", "/claude", body=b"q")
        self.assertEqual(status, 502)
        self.assertIn("empty reply", lines[0])
        status, lines = self.text("POST", "/claude", body=b"q")
        self.assertEqual(status, 502)
        self.assertIn("Toughbook AI HTTP 500", lines[0])

    def test_local_mode_never_calls_claude(self):
        self.srv.relay.cfg.data.update(ai_mode="local",
                                       anthropic_api_key="sk-ant-X")
        with mock.patch.object(relay, "http_json") as hj:
            status, lines = self.text("POST", "/claude", body=b"q")
            hj.assert_not_called()
        self.assertEqual(lines[1][:15], "[Toughbook AI] ")


class TestWithoutClaude(RelayTestBase):
    """The owner's rule: the software does not run through Claude.  A key is
    saved here in every test, and still nothing may be sent out."""
    config_extra = {"anthropic_api_key": "sk-ant-SECRETSECRET"}

    def setUp(self):
        super().setUp()
        self.local_calls = []

        def fake_local(method, url, headers=None, body=None, timeout=60):
            if url.endswith("/api/show"):
                return 200, {"modelfile": "FROM blob\n"}
            self.local_calls.append(json.loads(body))
            return ollama_reply("Local answer")
        self.fake_local = fake_local

    def claude(self, status, data):
        return mock.patch.object(relay, "http_json",
                                 return_value=(status, data))

    FROM_CLAUDE = (200, {"stop_reason": "end_turn", "content": [
        {"type": "text", "text": "From Claude"}]})

    def test_a_saved_key_is_not_used(self):
        self.local_ai.side_effect = self.fake_local
        for mode in ("auto", "local", "silence", "banana", "", None):
            self.srv.relay.cfg.data["ai_mode"] = mode
            with self.claude(*self.FROM_CLAUDE) as sent:
                status, lines = self.text("POST", "/claude", body=b"q")
            self.assertEqual((status, lines[1]),
                             (200, "[Toughbook AI] Local answer"), mode)
            sent.assert_not_called()

    def test_not_even_when_nobody_else_answers(self):
        for mode in ("auto", "local", "silence"):
            self.srv.relay.cfg.data["ai_mode"] = mode
            with self.claude(*self.FROM_CLAUDE) as sent:
                status, lines = self.text("POST", "/claude", body=b"q")
            self.assertEqual(status, 503, mode)
            self.assertNotIn("Claude", lines[0])
            sent.assert_not_called()

    def test_extra_must_be_switched_on_plainly(self):
        for value in (None, False, 0, 1, "true", "yes"):
            self.srv.relay.cfg.data["claude_extra"] = value
            with self.claude(*self.FROM_CLAUDE) as sent:
                self.assertEqual(self.text("POST", "/claude", body=b"q")[0],
                                 503, value)
            sent.assert_not_called()

    def test_extra_comes_only_after_the_toughbook(self):
        self.srv.relay.cfg.data["claude_extra"] = True
        with self.claude(*self.FROM_CLAUDE) as sent:
            self.assertEqual(self.text("POST", "/claude", body=b"q")[1][:2],
                             ["OK", "[Claude] From Claude"])
            sent.assert_called_once()
        self.local_ai.side_effect = self.fake_local
        with self.claude(*self.FROM_CLAUDE) as sent:
            self.assertEqual(self.text("POST", "/claude", body=b"q")[1][:2],
                             ["OK", "[Toughbook AI] Local answer"])
            sent.assert_not_called()

    def test_extra_never_touches_mode_local(self):
        self.srv.relay.cfg.data.update(claude_extra=True, ai_mode="local")
        with self.claude(*self.FROM_CLAUDE) as sent:
            self.assertEqual(self.text("POST", "/claude", body=b"q")[0], 503)
        sent.assert_not_called()

    def test_local_chosen_before_silence_still_holds(self):
        self.srv.relay.cfg.data.update(
            claude_extra=True, ai_mode="silence", ai_mode_before="local")
        with self.claude(*self.FROM_CLAUDE) as sent:
            self.assertEqual(self.text("POST", "/claude", body=b"q")[0], 503)
        sent.assert_not_called()

    def test_extra_both_down_names_both_and_hides_the_key(self):
        self.srv.relay.cfg.data["claude_extra"] = True
        with self.claude(401, {"type": "error", "error": {
                "message": "invalid x-api-key sk-ant-SECRETSECRET"}}):
            status, _, data = self.req("POST", "/claude", body=b"q")
        self.assertEqual(status, 502)
        self.assertTrue(data.startswith(b"ERR the Toughbook AI is not"))
        self.assertIn(b"Claude: Anthropic rejected", data)
        self.assertNotIn(b"SECRET", data)

    def owner_writes(self, **values):
        """The owner edits config.json while the relay runs."""
        with open(self.cfg_path, encoding="utf-8") as f:
            data = json.load(f)
        data.update(values)
        with open(self.cfg_path, "w", encoding="utf-8") as f:
            json.dump(data, f)

    def link(self, chat):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        conn.request("POST", "/local/psp", json.dumps({"chat": chat}),
                     {"X-Novid-Local": "1"})
        out = json.loads(conn.getresponse().read())
        conn.close()
        return out["chat"]

    def test_claude_never_gets_what_was_said_to_others(self):
        self.local_ai.side_effect = self.fake_local
        self.text("POST", "/claude", body=b"only for the laptop")
        silence = self.srv.relay.claude.silence
        self.owner_writes(ai_mode="silence")
        with mock.patch.object(silence, "ask", return_value="a secret"):
            self.text("POST", "/claude", body=b"only for Silence")
        self.owner_writes(ai_mode="claude")
        with self.claude(*self.FROM_CLAUDE) as sent:
            self.text("POST", "/claude", body=b"one")
            self.text("POST", "/claude", body=b"two")
        said = [[m["content"] for m in json.loads(c.args[3])["messages"]]
                for c in sent.call_args_list]
        self.assertEqual(said, [["one"], ["one", "From Claude", "two"]])
        self.owner_writes(ai_mode="auto", claude_extra=True)
        self.text("POST", "/claude", body=b"back home")
        self.assertEqual(len(self.local_calls[-1]["messages"]), 10)
        self.local_ai.side_effect = relay.RelayError("down")
        with self.claude(*self.FROM_CLAUDE) as sent:
            self.text("POST", "/claude", body=b"three")
        self.assertNotIn(b"home", sent.call_args.args[3])

    def test_the_file_counts_at_once(self):
        self.local_ai.side_effect = self.fake_local
        self.owner_writes(ai_mode="claude")
        with self.claude(*self.FROM_CLAUDE) as sent:
            self.text("POST", "/claude", body=b"q")
            sent.assert_called_once()
            self.owner_writes(ai_mode="auto")
            self.text("POST", "/claude", body=b"q")
            self.owner_writes(ai_mode="claude")
            with open(self.cfg_path, "a", encoding="utf-8") as f:
                f.write("typing")                # a slip: nobody can read it
            self.assertEqual(self.text("POST", "/claude", body=b"q")[1][1],
                             "[Toughbook AI] Local answer")
            sent.assert_called_once()
            with open(self.cfg_path, "w", encoding="utf-8") as f:
                json.dump(dict(self.srv.relay.cfg.data, ai_mode="claude"), f)
            self.text("POST", "/claude", body=b"q")
        self.assertEqual(sent.call_count, 2)

    def test_saved_by_any_editor(self):
        """Notepad can put a mark (BOM) in front of the text."""
        with open(self.cfg_path, encoding="utf-8") as f:
            data = dict(json.load(f), ai_mode="local", note="mine")
        with open(self.cfg_path, "w", encoding="utf-8-sig") as f:
            json.dump(data, f)
        self.assertEqual(relay.Config(self.cfg_path).get("ai_mode"), "local")
        self.assertEqual(self.link("silence"), "silence")
        with open(self.cfg_path, encoding="utf-8") as f:
            after = json.load(f)
        self.assertEqual((after["note"], after["ai_mode_before"]),
                         ("mine", "local"))

    def test_an_old_choice_of_claude_does_not_come_back(self):
        self.owner_writes(ai_mode="claude")
        self.assertEqual(self.link("silence"), "silence")
        self.assertEqual(self.link("auto"), "claude")   # what was chosen
        self.owner_writes(ai_mode="auto")               # and now is not
        self.srv.relay.cfg.set("spotify_refresh_token", "x")
        self.assertEqual(self.link("silence"), "silence")
        self.assertEqual(self.link("auto"), "auto")
        self.owner_writes(ai_mode="silence")
        self.assertEqual(self.link("auto"), "auto")
        self.owner_writes(ai_mode="claude")
        self.link("silence")
        with self.claude(*self.FROM_CLAUDE) as sent:    # Silence is off
            self.assertEqual(self.text("POST", "/claude", body=b"q")[0], 503)
        sent.assert_not_called()

    def test_a_model_on_the_internet_is_not_the_toughbook(self):
        show = {}

        def fake(method, url, headers=None, body=None, timeout=60):
            if url.endswith("/api/show"):
                return 200, show
            return self.fake_local(method, url, headers, body, timeout)
        self.local_ai.side_effect = fake
        for name, says in (("big:120b-cloud", {}), ("big:cloud", {}),
                           ("mine", {"remote_host": "https://ollama.com"})):
            show.clear()
            show.update(says)
            self.owner_writes(local_ai_model=name, local_ai_outside=False)
            status, lines = self.text("POST", "/claude", body=b"q")
            self.assertEqual((status, self.local_calls), (503, []), name)
            self.assertIn("runs on the internet", lines[0])
            self.owner_writes(local_ai_outside=True)
            self.assertEqual(self.text("POST", "/claude", body=b"q")[0], 200)
            self.local_calls.clear()

    def test_another_computer_is_named(self):
        self.local_ai.side_effect = self.fake_local
        for url, name in (("http://localhost:11434", "Toughbook AI"),
                          ("http://127.0.0.1:11434/", "Toughbook AI"),
                          ("http://10.0.0.9:1", "Toughbook AI on 10.0.0.9"),
                          ("http://192.168.137.200:1",
                           "AI on 192.168.137.200"),
                          ("http://a-very-long-name.example.com:1",
                           "AI on a-very-long-name.exam")):
            self.owner_writes(local_ai_url=url)
            self.assertEqual(self.text("POST", "/claude", body=b"q")[1][1],
                             "[%s] Local answer" % name)
            self.assertLess(len(name), 28)      # what the PSP has room for

    def test_claude_mode_does_not_fall_back(self):
        self.local_ai.side_effect = self.fake_local
        self.srv.relay.cfg.data["ai_mode"] = "claude"
        with self.claude(529, None):
            status, lines = self.text("POST", "/claude", body=b"q")
        self.assertEqual(status, 502)
        self.assertIn("busy", lines[0])
        self.assertEqual(self.local_calls, [])


class TestSpotifyConfigured(RelayTestBase):
    config_extra = {"spotify_client_id": "cid",
                    "spotify_refresh_token": "REFRESHSECRET"}

    def fake_api(self, calls):
        def fake(method, url, headers=None, body=None, timeout=60):
            calls.append((method, url, body))
            if url == relay.SPOTIFY_TOKEN_URL:
                return 200, {"access_token": "ACCESSSECRET",
                             "expires_in": 3600,
                             "refresh_token": "ROTATED"}
            if url.startswith(relay.SPOTIFY_API + "/me/player?"):
                return 200, {
                    "is_playing": True, "progress_ms": 61000,
                    "device": {"name": "Rich\u2019s Laptop"},
                    "item": {"name": "Na\u00efve | Song",
                             "duration_ms": 180000,
                             "artists": [{"name": "Bj\u00f6rk"},
                                         {"name": "Other"}],
                             "album": {"name": "Alb\u00fcm"}}}
            if url.startswith(relay.SPOTIFY_API + "/me/playlists"):
                return 200, {"items": [
                    {"id": "abc123", "name": "Chill | Mix",
                     "tracks": {"total": 42}},
                    {"id": "def456", "name": "\u65e5\u672c", "tracks": None},
                ]}
            return 204, None
        return fake

    def test_now_playlists_and_controls(self):
        calls = []
        with mock.patch.object(relay, "http_json", self.fake_api(calls)):
            status, lines = self.text("GET", "/spotify/now")
            self.assertEqual(status, 200)
            self.assertEqual(lines[:8], [
                "OK", "playing=1", "track=Naive / Song",
                "artist=Bjork, Other", "album=Album", "progress_ms=61000",
                "duration_ms=180000", "device=Rich's Laptop"])
            status, lines = self.text("GET", "/spotify/playlists")
            self.assertEqual(lines[:4], ["OK", "2", "abc123|Chill / Mix|42",
                                         "def456||0"])
            for action, verb, tail in (("play", "PUT", "/me/player/play"),
                                       ("pause", "PUT", "/me/player/pause"),
                                       ("next", "POST", "/me/player/next"),
                                       ("prev", "POST",
                                        "/me/player/previous")):
                status, lines = self.text("POST", "/spotify/" + action)
                self.assertEqual((status, lines[0]), (200, "OK"))
                self.assertEqual(calls[-1][:2],
                                 (verb, relay.SPOTIFY_API + tail))
            status, lines = self.text("POST", "/spotify/playlist?id=abc123")
            self.assertEqual(status, 200)
            self.assertEqual(json.loads(calls[-1][2]),
                             {"context_uri": "spotify:playlist:abc123"})
            status, lines = self.text("POST",
                                      "/spotify/playlist?id=..%2Fevil")
            self.assertEqual(status, 400)
        # token fetched once, rotated refresh token persisted
        self.assertEqual(sum(1 for c in calls
                             if c[1] == relay.SPOTIFY_TOKEN_URL), 1)
        with open(self.cfg_path, encoding="utf-8") as f:
            self.assertEqual(json.load(f)["spotify_refresh_token"], "ROTATED")
        # only api.spotify.com control/metadata endpoints were touched
        for _, url, _ in calls:
            self.assertTrue(url == relay.SPOTIFY_TOKEN_URL or
                            url.startswith(relay.SPOTIFY_API + "/me/"), url)

    def test_nothing_playing(self):
        def fake(method, url, headers=None, body=None, timeout=60):
            if url == relay.SPOTIFY_TOKEN_URL:
                return 200, {"access_token": "A", "expires_in": 3600}
            return 204, None
        with mock.patch.object(relay, "http_json", fake):
            status, lines = self.text("GET", "/spotify/now")
        self.assertEqual(status, 200)
        self.assertEqual(lines[1:3], ["playing=0", "track="])

    def test_no_device_and_no_secret_leak(self):
        def fake(method, url, headers=None, body=None, timeout=60):
            if url == relay.SPOTIFY_TOKEN_URL:
                return 200, {"access_token": "ACCESSSECRET",
                             "expires_in": 3600}
            return 404, {"error": {"reason": "NO_ACTIVE_DEVICE"}}
        with mock.patch.object(relay, "http_json", fake):
            status, _, data = self.req("POST", "/spotify/play")
        self.assertEqual(status, 409)
        self.assertTrue(data.startswith(b"ERR no active Spotify device"))
        self.assertNotIn(b"SECRET", data)


class TestTextFunctions(unittest.TestCase):
    def test_html_to_text(self):
        title, text = relay.html_to_text(
            "<html><head><title> My  Page </title>"
            "<style>body{color:red}</style>"
            "<script>alert('x')</script></head>"
            "<body><h1>Head</h1><p>One &amp; two<br>three</p>"
            "<ul><li>a</li><li>b</li></ul>"
            "<noscript>nojs</noscript><p>caf&eacute;</p></body></html>")
        self.assertEqual(title, "My Page")
        self.assertNotIn("alert", text)
        self.assertNotIn("color", text)
        self.assertNotIn("nojs", text)
        self.assertNotIn("<", text)
        self.assertIn("Head", text)
        self.assertIn("One & two\nthree", text)
        self.assertIn("- a\n- b", text)
        self.assertIn("caf\u00e9", text)

    def test_html_to_text_survives_garbage(self):
        title, text = relay.html_to_text("<p>ok<script>never closed")
        self.assertEqual(text, "ok")

    def test_to_ascii(self):
        self.assertEqual(relay.to_ascii("na\u00efve \u201cx\u201d \u2014 "
                                        "\u2026 \u65e5\u672c\u8a9e \x00\x07"),
                         'naive "x" - ...  ')
        relay.to_ascii("\U0001F600 ok").encode("ascii")

    def test_wrap(self):
        out = relay.wrap_prose("x" * 200 + "\n\n\n\nshort  \n" + "ab " * 60)
        lines = out.split("\n")
        self.assertTrue(all(len(l) <= 58 for l in lines))
        self.assertNotIn("\n\n\n", out)
        self.assertIn("short", lines)

    def test_public_ip(self):
        for ip in ("93.184.216.34", "2606:4700:4700::1111"):
            self.assertTrue(relay.is_public_ip(ip), ip)
        for ip in ("127.0.0.1", "10.0.0.1", "192.168.0.1", "172.20.0.1",
                   "169.254.169.254", "100.64.0.1", "0.0.0.0", "224.0.0.1",
                   "::1", "fe80::1", "fc00::1", "::ffff:127.0.0.1",
                   "::ffff:10.0.0.1", "nonsense"):
            self.assertFalse(relay.is_public_ip(ip), ip)


# ---- helpers that build tiny media files ---------------------------------

def make_png(w, h, rgba=(255, 0, 0, 255)):
    def chunk(t, d):
        return struct.pack(">I", len(d)) + t + d + struct.pack(
            ">I", zlib.crc32(t + d) & 0xFFFFFFFF)
    raw = (b"\x00" + bytes(rgba) * w) * h
    return (b"\x89PNG\r\n\x1a\n" +
            chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0)) +
            chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


def id3_frame(fid, body):
    return fid + struct.pack(">I", len(body)) + b"\x00\x00" + body


def make_mp3(title=None, artist=None, album=None, art=None, frames=100):
    tag = b""
    if title:
        tag += id3_frame(b"TIT2", b"\x01" + title.encode("utf-16"))
    if artist:
        tag += id3_frame(b"TPE1", b"\x00" + artist.encode("latin-1"))
    if album:
        tag += id3_frame(b"TALB", b"\x03" + album.encode("utf-8"))
    if art:
        tag += id3_frame(b"APIC", b"\x00image/png\x00\x03cover\x00" + art)
    out = b""
    if tag:
        n = len(tag)
        size = bytes(((n >> 21) & 127, (n >> 14) & 127, (n >> 7) & 127,
                      n & 127))
        out = b"ID3\x03\x00\x00" + size + tag
    # MPEG1 Layer III, 128 kbit/s, 44.1 kHz: 417-byte frames
    return out + (b"\xff\xfb\x90\x00" + b"\x00" * 413) * frames


def atom(typ, payload):
    return struct.pack(">I", len(payload) + 8) + typ + payload


def make_m4a(title, artist, album, art=None, seconds=5):
    def item(typ, value, kind=1):
        return atom(typ, atom(b"data", struct.pack(">II", kind, 0) + value))
    ilst = (item(b"\xa9nam", title.encode()) +
            item(b"\xa9ART", artist.encode()) +
            item(b"\xa9alb", album.encode()))
    if art:
        ilst += item(b"covr", art, 14)
    mvhd = atom(b"mvhd", struct.pack(">IIIII", 0, 0, 0, 1000,
                                     seconds * 1000) + b"\x00" * 80)
    meta = atom(b"meta", b"\x00\x00\x00\x00" + atom(b"ilst", ilst))
    return (atom(b"ftyp", b"M4A \x00\x00\x00\x00") +
            atom(b"mdat", b"\x00" * 64) +
            atom(b"moov", mvhd + atom(b"udta", meta)))


def make_flac(title, artist, album, seconds=7, art=None):
    rate = 44100
    x = (rate << 44) | (1 << 41) | (15 << 36) | (rate * seconds)
    info = b"\x00" * 10 + x.to_bytes(8, "big") + b"\x00" * 16
    comments = [("TITLE=" + title).encode(), ("artist=" + artist).encode(),
                ("ALBUM=" + album).encode()]
    vc = struct.pack("<I", 4) + b"test" + struct.pack("<I", len(comments))
    for c in comments:
        vc += struct.pack("<I", len(c)) + c
    blocks = [(0, info), (4, vc)]
    if art:
        blocks.append((6, struct.pack(">II", 3, 9) + b"image/png" +
                       struct.pack(">I", 0) + b"\x00" * 16 +
                       struct.pack(">I", len(art)) + art))
    out = b"fLaC"
    for i, (t, d) in enumerate(blocks):
        last = 0x80 if i == len(blocks) - 1 else 0
        out += bytes((t | last,)) + len(d).to_bytes(3, "big") + d
    return out


class MusicTestBase(RelayTestBase):
    def setUp(self):
        super().setUp()
        self.mdir = os.path.join(self.tmp.name, "music")
        os.makedirs(os.path.join(self.mdir, "sub"))
        self.png = make_png(8, 8)
        self.files = {
            "tagged.mp3": make_mp3("S\u00f6ng | One", "Art\u00edst", "Album A",
                                   art=self.png),
            "sub/track.m4a": make_m4a("Em Four", "Mp4 Artist", "Album B",
                                      art=self.png),
            "lossless.flac": make_flac("Flac Title", "Flac Artist",
                                       "Album C"),
            "Some Artist - Some Song.mp3": make_mp3(frames=50),
            "notes.txt": b"not music",
        }
        for rel, data in self.files.items():
            with open(os.path.join(self.mdir, rel), "wb") as f:
                f.write(data)

    def tracks(self):
        status, lines = self.text("GET", "/music/list")
        self.assertEqual(status, 200)
        self.assertEqual(lines[0], "OK")
        n = int(lines[1])
        rows = [l.split("|") for l in lines[2:2 + n]]
        for r in rows:
            self.assertEqual(len(r), 6)
        return {r[1]: r for r in rows}


class TestMusic(MusicTestBase):
    def test_list_parsing(self):
        with mock.patch.object(relay, "find_ffmpeg", return_value=None):
            t = self.tracks()
        self.assertEqual(len(t), 4)
        self.assertEqual(t["Song / One"][2:5], ["Artist", "Album A", "3"])
        self.assertEqual(t["Em Four"][2:5], ["Mp4 Artist", "Album B", "5"])
        self.assertEqual(t["Flac Title"][2:5], ["Flac Artist", "Album C",
                                                "7"])
        self.assertEqual(t["Some Song"][2:5], ["Some Artist", "", "1"])
        for r in t.values():
            self.assertRegex(r[0], r"^[0-9a-f]{10}$")
            self.assertTrue(r[5].isdigit())
        size = len(self.files["tagged.mp3"])
        self.assertEqual(int(t["Song / One"][5]), (size + 1023) // 1024)

    def test_read_audio_art(self):
        for rel in ("tagged.mp3", "sub/track.m4a"):
            meta, art = relay.read_audio(os.path.join(self.mdir, rel),
                                         want_art=True)
            self.assertEqual(art, self.png, rel)
        p = os.path.join(self.mdir, "art.flac")
        with open(p, "wb") as f:
            f.write(make_flac("T", "A", "B", art=self.png))
        self.assertEqual(relay.read_audio(p, want_art=True)[1], self.png)
        self.assertIsNone(relay.read_audio(
            os.path.join(self.mdir, "lossless.flac"), want_art=True)[1])

    def test_read_audio_garbage(self):
        p = os.path.join(self.mdir, "junk_file.mp3")
        with open(p, "wb") as f:
            f.write(b"ID3\x03\x00\x00\x7f\x7f\x7f\x7f" + os.urandom(300))
        meta, art = relay.read_audio(p, want_art=True)
        self.assertEqual(meta["title"], "junk file")
        self.assertIsNone(art)

    def test_get_without_ffmpeg(self):
        with mock.patch.object(relay, "find_ffmpeg", return_value=None):
            t = self.tracks()
            status, headers, data = self.req(
                "GET", "/music/get?id=" + t["Song / One"][0])
            self.assertEqual(status, 200)
            self.assertEqual(data, self.files["tagged.mp3"])
            self.assertEqual(headers["content-length"], str(len(data)))
            self.assertEqual(headers["content-type"], "audio/mpeg")
            for title in ("Flac Title", "Em Four"):
                status, lines = self.text("GET",
                                          "/music/get?id=" + t[title][0])
                self.assertEqual(status, 501)
                self.assertTrue(lines[0].startswith("ERR "))
                self.assertIn("ffmpeg", lines[0])
        for bad in ("/music/get?id=zzz", "/music/get",
                    "/music/get?id=..%2Fconfig.json"):
            status, lines = self.text("GET", bad)
            self.assertEqual(status, 404, bad)

    def test_get_transcodes_and_caches(self):
        runs = []

        def fake_run(cmd, **kw):
            runs.append(cmd)
            with open(cmd[-1], "wb") as f:
                f.write(b"TRANSCODED-MP3")
            return subprocess.CompletedProcess(cmd, 0)
        with mock.patch.object(relay, "find_ffmpeg",
                               return_value="/fake/ffmpeg"), \
                mock.patch.object(relay.subprocess, "run", fake_run):
            t = self.tracks()
            url = "/music/get?id=" + t["Flac Title"][0]
            for _ in range(2):
                status, headers, data = self.req("GET", url)
                self.assertEqual((status, data), (200, b"TRANSCODED-MP3"))
        self.assertEqual(len(runs), 1)            # second hit used the cache
        cmd = runs[0]
        self.assertEqual(cmd[0], "/fake/ffmpeg")
        for a, b in (("-b:a", "128k"), ("-ar", "44100"), ("-ac", "2"),
                     ("-map_metadata", "0")):
            self.assertEqual(cmd[cmd.index(a) + 1], b)
        self.assertLess(cmd.index("-format_whitelist"), cmd.index("-i"))
        self.assertTrue(cmd[cmd.index("-i") + 1].endswith("lossless.flac"))
        self.assertTrue(cmd[-1].startswith(
            os.path.join(self.tmp.name, "cache", "music")))

    def test_ffmpeg_failure_is_clean(self):
        def fake_run(cmd, **kw):
            return subprocess.CompletedProcess(cmd, 1)
        with mock.patch.object(relay, "find_ffmpeg",
                               return_value="/fake/ffmpeg"), \
                mock.patch.object(relay.subprocess, "run", fake_run):
            t = self.tracks()
            status, lines = self.text(
                "GET", "/music/get?id=" + t["Flac Title"][0])
        self.assertEqual(status, 502)
        self.assertTrue(lines[0].startswith("ERR "))

    @unittest.skipUnless(shutil.which("ffmpeg"), "ffmpeg not installed")
    def test_real_ffmpeg_transcode(self):
        src = os.path.join(self.mdir, "real.flac")
        subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-f",
                        "lavfi", "-i", "sine=frequency=440:duration=2",
                        "-metadata", "title=Real Tone", "-metadata",
                        "artist=Tester", src], check=True)
        t = self.tracks()
        self.assertEqual(t["Real Tone"][2], "Tester")
        self.assertEqual(t["Real Tone"][4], "2")
        status, headers, data = self.req(
            "GET", "/music/get?id=" + t["Real Tone"][0])
        self.assertEqual(status, 200)
        self.assertEqual(int(headers["content-length"]), len(data))
        out = os.path.join(self.tmp.name, "out.mp3")
        with open(out, "wb") as f:
            f.write(data)
        meta, _ = relay.read_audio(out)
        self.assertEqual(meta["title"], "Real Tone")   # tags kept
        self.assertEqual(meta["seconds"], 2)
        self.assertLess(len(data), 2 * 16000 + 8192)   # ~128 kbit/s
        probe = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries",
             "stream=codec_name,sample_rate,channels", "-of",
             "default=nw=1", out], capture_output=True, text=True).stdout
        self.assertIn("codec_name=mp3", probe)
        self.assertIn("sample_rate=44100", probe)
        self.assertIn("channels=2", probe)

    @unittest.skipUnless(shutil.which("ffmpeg"), "ffmpeg not installed")
    def test_real_ffmpeg_takes_every_kind(self):
        for ext in relay.MUSIC_EXTS:
            subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-f",
                            "lavfi", "-i", "sine=duration=1", "-metadata",
                            "title=Kind " + ext[1:],
                            os.path.join(self.mdir, "kind" + ext)],
                           check=True)
        t = self.tracks()
        for ext in relay.MUSIC_EXTS:
            status, _, data = self.req(
                "GET", "/music/get?id=" + t["Kind " + ext[1:]][0])
            self.assertEqual((status, data[:3]), (200, b"ID3"), ext)


class TestCover(MusicTestBase):
    def cover(self, path):
        status, headers, data = self.req("GET", path)
        self.assertEqual(status, 200, path)
        self.assertEqual(int(headers["content-length"]), len(data))
        return headers, data

    def test_exact_byte_length_all_sizes(self):
        t = self.tracks()
        tid = t["Song / One"][0]
        for size in (32, 64, 96):
            headers, data = self.cover("/cover?kind=music&id=%s&size=%d"
                                       % (tid, size))
            self.assertEqual(len(data), size * size * 4)
            self.assertEqual(headers["x-ae-cover"], "art")
            self.assertEqual(headers["x-ae-size"], str(size))
            self.assertEqual(data[:4], b"\xff\x00\x00\xff")   # R,G,B,A
            self.assertEqual(data, b"\xff\x00\x00\xff" * (size * size))
        headers, data = self.cover("/cover?kind=music&id=" + tid)
        self.assertEqual(len(data), 64 * 64 * 4)              # default 64

    def test_png_without_pillow(self):
        t = self.tracks()
        with mock.patch.object(relay, "_pil_image", return_value=None):
            for title in ("Song / One", "Em Four"):
                headers, data = self.cover(
                    "/cover?kind=music&size=32&id=" + t[title][0])
                self.assertEqual(headers["x-ae-cover"], "art")
                self.assertEqual(data, b"\xff\x00\x00\xff" * (32 * 32))

    def test_placeholder_path(self):
        t = self.tracks()
        tid = t["Flac Title"][0]            # no embedded art
        for size in (32, 64, 96):
            headers, data = self.cover("/cover?kind=music&id=%s&size=%d"
                                       % (tid, size))
            self.assertEqual(headers["x-ae-cover"], "placeholder")
            self.assertEqual(len(data), size * size * 4)
            self.assertEqual(set(data[3::4]), {255})          # opaque
        again = self.cover("/cover?kind=music&id=%s&size=96" % tid)[1]
        self.assertEqual(again, data)                         # deterministic
        other = self.cover("/cover?kind=music&size=96&id=" +
                           t["Some Song"][0])[1]
        self.assertNotEqual(other, data)                      # per-id colour

    def test_undecodable_art_gives_placeholder(self):
        p = os.path.join(self.mdir, "jpeg.mp3")
        with open(p, "wb") as f:
            f.write(make_mp3("Jpeg Art", "A", "B",
                             art=b"\xff\xd8\xff\xe0not really a jpeg"))
        t = self.tracks()
        for pil in (relay._pil_image(), None):
            with mock.patch.object(relay, "_pil_image", return_value=pil):
                headers, data = self.cover("/cover?kind=music&size=32&id=" +
                                           t["Jpeg Art"][0])
            self.assertEqual(headers["x-ae-cover"], "placeholder")
            self.assertEqual(len(data), 32 * 32 * 4)

    def test_game_icon(self):
        png = make_png(5, 9, (0, 0, 255, 255))
        with mock.patch.object(relay, "open_download", side_effect=lambda
                               *a, **k: FakeDownload(png, {})) as od:
            headers, data = self.cover("/cover?kind=game&id=ex1&size=32")
            self.assertEqual(headers["x-ae-cover"], "art")
            self.assertEqual(data, b"\x00\x00\xff\xff" * (32 * 32))
            self.cover("/cover?kind=game&id=ex1&size=32")
            self.assertEqual(od.call_count, 1)                # cached
            self.assertEqual(od.call_args[0][0],
                             "https://example.invalid/a.png")
            headers, data = self.cover("/cover?kind=game&id=ex2&size=96")
            self.assertEqual(headers["x-ae-cover"], "placeholder")
            self.assertEqual(len(data), 96 * 96 * 4)
            self.assertEqual(od.call_count, 1)        # ex2 has no icon_url

    def test_game_icon_download_failure(self):
        with mock.patch.object(relay, "open_download", side_effect=relay.
                               RelayError("could not reach")) as od:
            for _ in range(2):
                headers, data = self.cover("/cover?kind=game&id=ex1")
                self.assertEqual(headers["x-ae-cover"], "placeholder")
                self.assertEqual(len(data), 64 * 64 * 4)
            self.assertEqual(od.call_count, 1)        # failure remembered

    def test_bad_requests(self):
        t = self.tracks()
        tid = t["Song / One"][0]
        for path, want in (
                ("/cover?kind=music&id=%s&size=48" % tid, 400),
                ("/cover?kind=music&id=%s&size=abc" % tid, 400),
                ("/cover?kind=other&id=%s" % tid, 400),
                ("/cover?kind=music&id=nope", 404),
                ("/cover?kind=game&id=nope", 404)):
            status, lines = self.text("GET", path)
            self.assertEqual(status, want, path)
            self.assertTrue(lines[0].startswith("ERR "), path)

    def test_placeholder_function(self):
        for size in (32, 64, 96):
            self.assertEqual(len(relay.placeholder_rgba("x", size)),
                             size * size * 4)

    @unittest.skipUnless(relay._pil_image(), "Pillow not installed")
    def test_png_decoder_matches_pillow(self):
        import io
        import random
        Image = relay._pil_image()
        rnd = random.Random(7)
        for mode in ("RGBA", "RGB", "L", "LA", "P"):
            img = Image.new("RGBA", (64, 64))
            img.putdata([(x * 4, y * 4, (x * y) & 255,
                          rnd.choice((255, 255, 128)))
                         for y in range(64) for x in range(64)])
            if mode == "P":
                img = img.convert("RGB").quantize(64)
            else:
                img = img.convert(mode)
            buf = io.BytesIO()
            img.save(buf, "PNG", optimize=True)
            self.assertEqual(relay.png_to_rgba(buf.getvalue(), 64),
                             img.convert("RGBA").tobytes(), mode)
        for bad in (b"", b"\x89PNG\r\n\x1a\n", b"GIF89a" + b"\x00" * 20):
            self.assertIsNone(relay.image_to_rgba(bad, 32))


# ---- game installs: synthetic PBP / PARAM.SFO / zip builders -------------

def make_sfo(entries):
    """PARAM.SFO from [(key, str or int)]: str -> utf-8 (0x0204),
    int -> int32 (0x0404)."""
    keys, data, index = b"", b"", b""
    for key, value in entries:
        koff = len(keys)
        keys += key.encode("ascii") + b"\x00"
        if isinstance(value, int):
            raw, fmt, used, size = struct.pack("<i", value), 0x0404, 4, 4
        else:
            raw = value.encode("utf-8") + b"\x00"
            fmt, used, size = 0x0204, len(raw), (len(raw) + 3) & ~3
            raw = raw.ljust(size, b"\x00")
        index += struct.pack("<HHIII", koff, fmt, used, size, len(data))
        data += raw
    keys = keys.ljust((len(keys) + 3) & ~3, b"\x00")
    key_start = 20 + len(index)
    return (b"\x00PSF" + struct.pack("<IIII", 0x0101, key_start,
                                      key_start + len(keys), len(entries))
            + index + keys + data)


GAME_SFO = [("CATEGORY", "MG"), ("DISC_ID", "UCJS10041"),
            ("DISC_VERSION", "1.00"), ("PARENTAL_LEVEL", 1),
            ("PSP_SYSTEM_VER", "1.00"), ("REGION", 32768),
            ("TITLE", "Hello W\u00f6rld | Two")]


def make_pbp(sfo=None, icon0=b"", data_psp=b"PSP-EXECUTABLE", pad=0):
    """EBOOT.PBP: magic, version, 8 offsets, then the sections in order."""
    sections = [make_sfo(GAME_SFO) if sfo is None else sfo, icon0, b"",
                b"", b"", b"", data_psp + b"\x00" * pad, b""]
    offsets, pos = [], 40
    for s in sections:
        offsets.append(pos)
        pos += len(s)
    return (b"\x00PBP" + struct.pack("<I", 0x10000) +
            struct.pack("<8I", *offsets) + b"".join(sections))


def make_zip(files, symlinks=()):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in files.items():
            z.writestr(name, data)
        for name, target in symlinks:
            info = zipfile.ZipInfo(name)
            info.create_system = 3
            info.external_attr = 0o120777 << 16
            z.writestr(info, target)
    return buf.getvalue()


def zip_with_raw_name(name, files):
    """A zip holding one member called exactly `name` (zipfile would not
    let some of these through), plus `files`."""
    raw = name.encode("utf-8")
    placeholder = ("zq" * 64)[:len(raw)]
    data = make_zip(dict(files, **{placeholder: b"payload"}))
    assert data.count(placeholder.encode()) == 2   # local + central header
    return data.replace(placeholder.encode(), raw)


class TestPbpSfo(unittest.TestCase):
    def test_parse_sfo(self):
        sfo = relay.parse_sfo(make_sfo(GAME_SFO + [("NEG", -5),
                                                   ("ACCENT", "\u00e9t\u00e9")]))
        self.assertEqual(sfo["TITLE"], "Hello W\u00f6rld | Two")
        self.assertEqual(sfo["DISC_ID"], "UCJS10041")
        self.assertEqual(sfo["PARENTAL_LEVEL"], 1)
        self.assertEqual(sfo["REGION"], 32768)
        self.assertEqual(sfo["NEG"], -5)
        self.assertEqual(sfo["ACCENT"], "\u00e9t\u00e9")
        # format 0x0004: utf-8 without a terminating NUL
        raw = bytearray(make_sfo([("TITLE", "abc")]))
        struct.pack_into("<H", raw, 22, 0x0004)
        struct.pack_into("<I", raw, 24, 3)
        self.assertEqual(relay.parse_sfo(bytes(raw))["TITLE"], "abc")
        for bad in (b"", b"\x00PSX" + b"\x00" * 16, b"\x00PSF" + b"\x00" * 4,
                    b"\x00PSF" + struct.pack("<IIII", 0x101, 20, 20, 9999)):
            with self.assertRaises(ValueError):
                relay.parse_sfo(bad)

    def test_pbp_sections(self):
        icon = make_png(144, 80)
        pbp = make_pbp(icon0=icon)
        secs = relay.pbp_sections(io.BytesIO(pbp), len(pbp))
        self.assertEqual(list(secs), list(relay.PBP_SECTIONS))
        start, length = secs["ICON0.PNG"]
        self.assertEqual(pbp[start:start + length], icon)
        self.assertEqual(secs["ICON1.PMF"][1], 0)
        self.assertEqual(secs["DATA.PSP"][1], len(b"PSP-EXECUTABLE"))
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "EBOOT.PBP")
            with open(p, "wb") as f:
                f.write(pbp)
            self.assertEqual(relay.pbp_read(p, "ICON0.PNG", 1 << 20), icon)
            self.assertEqual(relay.parse_sfo(relay.pbp_read(
                p, "PARAM.SFO", 4096))["CATEGORY"], "MG")
            self.assertEqual(relay.pbp_read(p, "PIC1.PNG", 10), b"")
            with self.assertRaises(ValueError):
                relay.pbp_read(p, "ICON0.PNG", 10)          # over the cap
        bad_magic = b"\x7fELF" + pbp[4:]
        backwards = pbp[:12] + struct.pack("<I", 10 ** 6) + pbp[16:]
        too_low = pbp[:8] + struct.pack("<I", 8) + pbp[12:]
        for bad in (bad_magic, backwards, too_low, pbp[:30]):
            with self.assertRaises(ValueError):
                relay.pbp_sections(io.BytesIO(bad), len(bad))

    def test_sanitize_folder(self):
        for raw, want in (("hello", "HELLO"), ("My Game!", "MY_GAME_"),
                          ("__SCE__x", "__SCE__X"), ("a" * 40, "A" * 32),
                          ("caf\u00e9-2", "CAFE-2"), ("%%%", ""), ("", "")):
            self.assertEqual(relay.sanitize_folder(raw), want, raw)


class TestGameZip(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.n = 0

    def extract(self, files, cid="ex1", symlinks=(), raw=None):
        self.n += 1
        src = os.path.join(self.tmp.name, "dl%d.zip" % self.n)
        dest = os.path.join(self.tmp.name, "out%d" % self.n)
        os.makedirs(dest)
        with open(src, "wb") as f:
            f.write(raw if raw is not None else make_zip(files, symlinks))
        folder, out = relay.extract_game_zip(src, dest, cid)
        for entry in out:      # stored under numbered names, sizes right
            self.assertRegex(entry["store"], r"^\d{6}$")
            self.assertEqual(os.path.getsize(
                os.path.join(dest, entry["store"])), entry["size"])
        self.assertEqual(sorted(os.listdir(dest)),
                         sorted(e["store"] for e in out))
        return folder, {e["path"]: e for e in out}, [e["path"] for e in out], \
            dest

    def refused(self, files=None, status=415, text="", **kw):
        with self.assertRaises(relay.RelayError) as cm:
            self.extract(files or {}, **kw)
        self.assertEqual(cm.exception.status, status)
        self.assertIn(text, str(cm.exception))

    def test_nested_psp_game_layout(self):
        pbp = make_pbp()
        folder, files, order, dest = self.extract({
            "Hello v1/PSP/GAME/HELLO/EBOOT.PBP": pbp,
            "Hello v1/PSP/GAME/HELLO/readme.txt": b"hi",
            "Hello v1/PSP/GAME/HELLO/data/level1.dat": b"L1",
            "Hello v1/PSP/GAME/HELLO/.DS_Store": b"junk",
            "Hello v1/PSP/GAME/HELLO/._EBOOT.PBP": b"junk",
            "__MACOSX/Hello v1/PSP/GAME/HELLO/._readme.txt": b"junk",
            "Hello v1/Instructions.txt": b"outside the game folder",
        })
        self.assertEqual(folder, "HELLO")
        self.assertEqual(order, ["data/level1.dat", "readme.txt",
                                 "EBOOT.PBP"])       # EBOOT.PBP last
        self.assertEqual(files["EBOOT.PBP"]["size"], len(pbp))
        with open(os.path.join(dest, files["data/level1.dat"]["store"]),
                  "rb") as f:
            self.assertEqual(f.read(), b"L1")

    def test_folder_layout_and_names(self):
        folder, files, order, _ = self.extract({
            "Cool Game!/eboot.pbp": make_pbp(),
            "Cool Game!/assets/Pic One.png": b"png"})
        self.assertEqual(folder, "COOL_GAME_")
        self.assertEqual(order, ["assets/Pic One.png", "EBOOT.PBP"])

    def test_root_eboot_uses_catalog_id(self):
        folder, files, order, _ = self.extract(
            {"EBOOT.PBP": make_pbp(), "extra.bin": b"x"}, cid="my.game-2")
        self.assertEqual(folder, "MY_GAME-2")
        self.assertEqual(order, ["extra.bin", "EBOOT.PBP"])

    def test_preferences(self):
        small, big = make_pbp(), make_pbp(pad=5000)
        # 1.50 kxploit pair: the folder without '%' wins although smaller
        folder, files, _, _ = self.extract({
            "PSP/GAME/HOMEBREW%/EBOOT.PBP": big,
            "PSP/GAME/HOMEBREW/EBOOT.PBP": small,
            "PSP/GAME/HOMEBREW/x.dat": b"x"})
        self.assertEqual(folder, "HOMEBREW")
        self.assertEqual(files["EBOOT.PBP"]["size"], len(small))
        self.assertIn("x.dat", files)
        # otherwise the largest EBOOT.PBP
        folder, files, _, _ = self.extract({
            "AAA/EBOOT.PBP": small, "BBB/EBOOT.PBP": big})
        self.assertEqual(folder, "BBB")
        # PSP/GAME/<X> beats <X>/ even when smaller
        folder, _, _, _ = self.extract({
            "PSP/GAME/REAL/EBOOT.PBP": small, "TOOLS/EBOOT.PBP": big})
        self.assertEqual(folder, "REAL")
        # a fake EBOOT.PBP is ignored when a real one exists
        folder, _, _, _ = self.extract({
            "AAA/EBOOT.PBP": b"MZ" + b"\x00" * 9000, "BBB/EBOOT.PBP": small})
        self.assertEqual(folder, "BBB")

    def test_zip_slip_refused(self):
        for name in ("../evil.txt", "GAME/../../evil.txt", "/etc/evil",
                     "C:/evil.txt", "GAME\\..\\..\\evil.txt"):
            self.refused(raw=zip_with_raw_name(
                name, {"GAME/EBOOT.PBP": make_pbp()}),
                text="unsafe path", files=None)
        for root, dirs, files in os.walk(self.tmp.name):
            self.assertNotIn("evil.txt", files)
        self.assertFalse(os.path.exists(os.path.join(
            os.path.dirname(self.tmp.name), "evil.txt")))

    def test_symlink_refused(self):
        self.refused({"GAME/EBOOT.PBP": make_pbp()},
                     symlinks=[("GAME/link", "/etc/passwd")],
                     text="symlink")

    def test_oversize_refused(self):
        files = {"GAME/EBOOT.PBP": make_pbp(), "GAME/big.bin": b"\x00" * 5000}
        with mock.patch.object(relay, "MAX_INSTALL_BYTES", 4000):
            self.refused(files, status=413, text="too large")
        with mock.patch.object(relay, "MAX_INSTALL_ENTRIES", 3):
            self.refused({"GAME/EBOOT.PBP": make_pbp(), "GAME/1": b"1",
                          "GAME/2": b"2", "GAME/3": b"3"},
                         status=413, text="too many entries")
        self.extract(files)                       # fine with the real caps

    def test_no_eboot_refused(self):
        self.refused({"readme.txt": b"hi", "game/data.bin": b"x"},
                     text="no EBOOT.PBP")
        self.refused({"GAME/EBOOT.PBP": b"MZ not a pbp"},
                     text="not a PBP file")
        self.refused(raw=b"PK\x05\x06" + b"\x00" * 10, files=None,
                     text="damaged zip")

    def test_bad_member_names_refused(self):
        pbp = make_pbp()
        self.refused({"G/EBOOT.PBP": pbp, "G/a.txt": b"1", "G/A.TXT": b"2"},
                     text="duplicate")
        self.refused({"G/EBOOT.PBP": pbp, "G/data": b"1",
                      "G/data/x.bin": b"2"}, text="file and a folder")
        for bad in ("G/what?.txt", "G/a:b", "G/trailing.", "G/caf\u00e9.txt"):
            self.refused({"G/EBOOT.PBP": pbp, bad: b"1"},
                         text="unsupported file name")
        self.refused({"G/EBOOT.PBP": pbp, "G/" + "d/" * 120 + "x": b"1"},
                     text="too long")


class TestGameInstall(RelayTestBase):
    def setUp(self):
        super().setUp()
        self.downloads = {}           # url -> bytes served by the fake
        self.calls = []

        def fake_open(url, timeout=30):
            self.calls.append(url)
            if url not in self.downloads:
                raise relay.RelayError("could not reach example.invalid")
            data = self.downloads[url]
            return FakeDownload(data, {"Content-Length": str(len(data))}, url)
        p = mock.patch.object(relay, "open_download", side_effect=fake_open)
        p.start()
        self.addCleanup(p.stop)
        self.icon = make_png(144, 80, (0, 0, 255, 255))
        self.pbp = make_pbp(icon0=self.icon)
        self.zip = make_zip({
            "Hello/PSP/GAME/HELLO/EBOOT.PBP": self.pbp,
            "Hello/PSP/GAME/HELLO/data/level 1.dat": b"LEVEL-1",
            "Hello/PSP/GAME/HELLO/a+b.txt": b"PLUS",
        })

    def manifest(self, cid):
        status, lines = self.text("GET", "/get/manifest?id=" + cid)
        return status, lines

    def test_manifest_format_and_files(self):
        self.downloads["https://example.invalid/a.zip"] = self.zip
        status, lines = self.manifest("ex1")
        self.assertEqual(status, 200)
        self.assertEqual(lines, ["OK", "HELLO", "3", "a+b.txt|4",
                                 "data/level 1.dat|7",
                                 "EBOOT.PBP|%d" % len(self.pbp), ""])
        self.assertRegex(lines[1], r"^[A-Z0-9_-]{1,32}$")
        for row in lines[3:6]:
            path = row.split("|")[0]
            self.assertFalse(path.startswith("/") or ".." in path.split("/"))
        for path, want in (("EBOOT.PBP", self.pbp),
                           ("data%2Flevel%201.dat", b"LEVEL-1"),
                           ("data/level+1.dat", b"LEVEL-1"),
                           ("a%2Bb.txt", b"PLUS"),
                           ("a+b.txt", b"PLUS"),            # '+' left as is
                           ("eboot.pbp", self.pbp)):
            status, headers, data = self.req(
                "GET", "/get/file?id=ex1&path=" + path)
            self.assertEqual((status, data), (200, want), path)
            self.assertEqual(headers["content-length"], str(len(want)))
            self.assertEqual(headers["content-type"],
                             "application/octet-stream")
        self.assertEqual(self.calls, ["https://example.invalid/a.zip"])

    def test_file_only_from_manifest(self):
        self.downloads["https://example.invalid/a.zip"] = self.zip
        self.manifest("ex1")
        for path, want in (
                ("/get/file?id=ex1&path=..%2Fconfig.json", 404),
                ("/get/file?id=ex1&path=..%2F..%2F..%2Fconfig.json", 404),
                ("/get/file?id=ex1&path=%2FEBOOT.PBP", 404),
                ("/get/file?id=ex1&path=manifest.json", 404),
                ("/get/file?id=ex1&path=f%2F000000", 404),
                ("/get/file?id=ex1&path=data", 404),
                ("/get/file?id=ex1&path=EBOOT.PBP%00", 404),
                ("/get/file?id=ex1&path=" + urllib.parse.quote(
                    self.cfg_path), 404),
                ("/get/file?id=ex1", 400),
                ("/get/file?id=nope&path=EBOOT.PBP", 404),
                ("/get/manifest?id=nope", 404),
                ("/get/manifest?id=bad1", 404),
                ("/game/info?id=nope", 404)):
            status, lines = self.text("GET", path)
            self.assertEqual(status, want, path)
            self.assertTrue(lines[0].startswith("ERR "), path)
        self.assertEqual(len(self.calls), 1)

    def test_game_info_from_param_sfo(self):
        self.downloads["https://example.invalid/a.zip"] = self.zip
        status, lines = self.text("GET", "/game/info?id=ex1")
        self.assertEqual(status, 200)
        self.assertEqual(lines, ["OK", "title=Hello World / Two",
                                 "disc_id=UCJS10041", "category=MG",
                                 "version=1.00", ""])
        # APP_VER wins over DISC_VERSION; no TITLE -> catalog title
        self.downloads["https://example.invalid/b.zip"] = make_pbp(
            sfo=make_sfo([("CATEGORY", "MG"), ("APP_VER", "02.10"),
                          ("DISC_VERSION", "1.00")]))
        status, lines = self.text("GET", "/game/info?id=ex2")
        self.assertEqual(lines, ["OK", "title=Cafe / Pipe", "disc_id=",
                                 "category=MG", "version=02.10", ""])

    def test_game_info_bad_sfo(self):
        self.downloads["https://example.invalid/a.zip"] = make_pbp(
            sfo=b"\x00PSX garbage")
        status, lines = self.text("GET", "/game/info?id=ex1")
        self.assertEqual(status, 415)
        self.assertEqual(lines[0], "ERR EBOOT.PBP has no readable PARAM.SFO")

    def test_raw_pbp_download(self):
        self.downloads["https://example.invalid/b.zip"] = self.pbp
        status, lines = self.manifest("ex2")
        self.assertEqual(lines, ["OK", "EX2", "1",
                                 "EBOOT.PBP|%d" % len(self.pbp), ""])
        status, headers, data = self.req("GET",
                                         "/get/file?id=ex2&path=EBOOT.PBP")
        self.assertEqual((status, data), (200, self.pbp))

    def test_rejected_downloads(self):
        self.downloads["https://example.invalid/a.zip"] = b"<html>nope"
        for _ in range(2):
            status, lines = self.manifest("ex1")
            self.assertEqual(status, 415)
            self.assertEqual(lines[0],
                             "ERR download is not a zip or a PBP file")
        self.assertEqual(len(self.calls), 1)     # content failure remembered
        self.downloads["https://example.invalid/b.zip"] = make_zip(
            {"Game/readme.txt": b"no eboot"})
        status, lines = self.manifest("ex2")
        self.assertEqual((status, lines[0]),
                         (415, "ERR no EBOOT.PBP in the download"))
        games = os.path.join(self.tmp.name, "cache", "games")
        self.assertEqual(os.listdir(games), [])  # nothing half-installed

    def test_a_catalog_brings_no_app_and_no_firmware(self):
        """What is refused as a download is refused from a catalog as well,
        whatever the ZIP, the program in it or the file calls itself."""
        titled = lambda t: make_pbp(sfo=make_sfo([("TITLE", t)]))
        game, ours = "only from the Toughbook", "the PSP's own software"
        rows = (
            ("a1", "a.zip", make_zip({"PSP/GAME/ANY_ENGINE/EBOOT.PBP":
                                      self.pbp}), game),
            ("a2", "b.zip", make_zip({"PSP/GAME/CAVE/EBOOT.PBP":
                                      titled("ANY Engine v99.9")}), game),
            ("a3", "c.PBP", titled("any-engine"), game),
            ("a4", "Any%20Engine-7.PBP", self.pbp, game),
            ("any-engine", "d.PBP", self.pbp, game),
            ("a5", "e.zip", make_zip({"PSP/GAME/UPDATE/EBOOT.PBP":
                                      self.pbp}), ours),
            ("a6", "f.PBP", titled("PSP(TM) Update ver 6.61"), ours),
            ("good", "g.zip", self.zip, ""))
        with open(self.srv.relay.catalog_path, "a", encoding="utf-8") as f:
            for cid, name, data, _ in rows:
                url = "https://example.invalid/" + name
                self.downloads[url] = data
                f.write("%s,Quiet Cave,Nobody,game,10,%s,EXAMPLE,\n"
                        % (cid, url))
        games = os.path.join(self.tmp.name, "cache", "games")
        for cid, name, _, why in rows:
            for path in ("/get/manifest?id=%s", "/game/info?id=%s",
                         "/get/file?path=EBOOT.PBP&id=%s"):
                status, _, data = self.req("GET", path % cid)
                self.assertEqual(status, 409 if why else 200, (cid, path))
                if why:
                    self.assertIn(why, data.decode())
            self.assertEqual(len(os.listdir(games)), not why, cid)
        self.assertEqual(len(self.calls), len(rows))       # once each

    def test_what_was_unpacked_before_that_check(self):
        self.downloads["https://example.invalid/a.zip"] = self.zip
        self.assertEqual(self.manifest("ex1")[0], 200)
        entry = next(r for r in self.srv.relay.catalog() if r["id"] == "ex1")
        man, d = self.srv.relay.games.peek(entry)
        with open(os.path.join(d, "manifest.json"), "w") as f:
            json.dump({k: man[k] for k in ("id", "folder", "files")}, f)
        self.assertIsNone(self.srv.relay.games.peek(entry))
        self.assertEqual(self.manifest("ex1")[0], 200)
        self.assertEqual(len(self.calls), 2)

    def test_network_failure_not_remembered(self):
        for _ in range(2):
            status, lines = self.manifest("ex1")
            self.assertEqual(status, 502)
        self.assertEqual(len(self.calls), 2)
        self.downloads["https://example.invalid/a.zip"] = self.zip
        self.assertEqual(self.manifest("ex1")[0], 200)

    def test_download_size_cap(self):
        big = FakeDownload(b"x" * 10, {"Content-Length": str(
            relay.MAX_GET_BYTES + 1)})
        with mock.patch.object(relay, "open_download", return_value=big):
            status, lines = self.manifest("ex1")
        self.assertEqual((status, lines[0]),
                         (413, "ERR file too large (cap 200 MB)"))
        endless = FakeDownload(b"PK" + b"\x00" * 3000, {})
        with mock.patch.object(relay, "MAX_GET_BYTES", 2000), \
                mock.patch.object(relay, "open_download",
                                  return_value=endless):
            status, lines = self.manifest("ex2")
        self.assertEqual(status, 413)

    def test_cover_from_pbp_icon0(self):
        # ex2 has no icon_url: placeholder until the game is downloaded,
        # then ICON0.PNG letterboxed (never stretched) on a neutral grey
        status, headers, data = self.req("GET",
                                         "/cover?kind=game&id=ex2&size=96")
        self.assertEqual(headers["x-ae-cover"], "placeholder")
        self.assertEqual(self.calls, [])           # /cover never downloads
        self.downloads["https://example.invalid/b.zip"] = self.zip
        self.manifest("ex2")
        grey, blue = b"\x30\x30\x30\xff", b"\x00\x00\xff\xff"
        for size, top in ((96, 21), (64, 14), (32, 7)):
            for pil in (relay._pil_image(), None):
                shutil.rmtree(os.path.join(self.tmp.name, "cache", "cover"),
                              ignore_errors=True)
                with mock.patch.object(relay, "_pil_image", return_value=pil):
                    status, headers, data = self.req(
                        "GET", "/cover?kind=game&id=ex2&size=%d" % size)
                self.assertEqual(headers["x-ae-cover"], "art")
                self.assertEqual(len(data), size * size * 4)
                rows = [data[y * size * 4:(y + 1) * size * 4]
                        for y in range(size)]
                nh = round(80 * size / 144.0)
                self.assertEqual(top, (size - nh) // 2)
                for y in range(size):
                    want = blue if top <= y < top + nh else grey
                    self.assertEqual(rows[y], want * size, (size, pil, y))
        self.assertEqual(len(self.calls), 1)


class TestMusicArt(MusicTestBase):
    def setUp(self):
        super().setUp()
        self.art = self.big_png()
        p = os.path.join(self.mdir, "with art.flac")
        with open(p, "wb") as f:
            f.write(make_flac("Art Flac", "Painter", "Gallery", art=self.art))

    @staticmethod
    def big_png():
        Image = relay._pil_image()
        if Image is None:
            return make_png(400, 300, (0, 128, 255, 255))
        img = Image.new("RGB", (400, 300))
        img.putdata([((x * 7) & 255, (y * 5) & 255, (x * y) & 255)
                     for y in range(300) for x in range(400)])
        buf = io.BytesIO()
        img.save(buf, "PNG")
        return buf.getvalue()

    def fake_ffmpeg(self, runs):
        def fake_run(cmd, **kw):
            runs.append(cmd)
            with open(cmd[-1], "wb") as f:
                f.write(b"TRANSCODED-MP3")
            return subprocess.CompletedProcess(cmd, 0)
        return mock.patch.object(relay.subprocess, "run", fake_run)

    def check_apic(self, mp3, audio=None):
        """The tag starts with an APIC frame: JPEG, type 3, <=200 px,
        <=30 KB, baseline.  Returns the JPEG."""
        self.assertEqual(mp3[:6], b"ID3\x03\x00\x00")
        size = relay._synchsafe(mp3[6:10])
        self.assertEqual(mp3[10:14], b"APIC")
        n = struct.unpack(">I", mp3[14:18])[0]
        body = mp3[20:20 + n]
        self.assertTrue(body.startswith(b"\x00image/jpeg\x00\x03\x00"))
        jpeg = body[len(b"\x00image/jpeg\x00\x03\x00"):]
        self.assertLessEqual(len(jpeg), 30 * 1024)
        w, h, sof = relay.jpeg_info(jpeg)
        self.assertEqual(sof, 0xC0)                       # baseline
        self.assertLessEqual(max(w, h), 200)
        self.assertGreaterEqual(size, n + 10)
        if audio is not None:
            self.assertEqual(mp3[10 + size:], audio)
        return jpeg

    @unittest.skipUnless(relay._pil_image(), "Pillow not installed")
    def test_cover_jpeg_limits(self):
        Image = relay._pil_image()
        for src in (self.art, make_png(8, 8),
                    self.noise_png(1200, 900)):
            jpeg = relay.cover_jpeg(src)
            self.assertIsNotNone(jpeg)
            self.assertLessEqual(len(jpeg), relay.EMBED_ART_BYTES)
            img = Image.open(io.BytesIO(jpeg))
            self.assertEqual(img.format, "JPEG")
            self.assertLessEqual(max(img.size), relay.EMBED_ART_DIM)
            self.assertNotIn("progressive", img.info)
            self.assertEqual(relay.jpeg_info(jpeg)[2], 0xC0)
        self.assertEqual(Image.open(io.BytesIO(relay.cover_jpeg(
            self.art))).size, (200, 150))                 # aspect kept
        self.assertIsNone(relay.cover_jpeg(b"not an image"))
        self.assertIsNone(relay.cover_jpeg(b""))

    @staticmethod
    def noise_png(w, h):
        Image = relay._pil_image()
        img = Image.frombytes("RGB", (w, h), os.urandom(w * h * 3))
        buf = io.BytesIO()
        img.save(buf, "PNG")
        return buf.getvalue()

    def test_embed_id3_cover(self):
        jpeg = b"\xff\xd8\xff\xe0" + b"J" * 100 + b"\xff\xd9"
        src = os.path.join(self.tmp.name, "in.mp3")
        dst = os.path.join(self.tmp.name, "out.mp3")
        audio = (b"\xff\xfb\x90\x00" + b"\x00" * 413) * 3
        tagged = make_mp3("Kept Title", "Kept Artist", frames=3)
        for source, check_title in ((audio, False), (tagged, True)):
            with open(src, "wb") as f:
                f.write(source)
            self.assertTrue(relay.embed_id3_cover(src, dst, jpeg))
            with open(dst, "rb") as f:
                out = f.read()
            self.assertTrue(out.endswith(audio))
            self.assertEqual(out[10:14], b"APIC")
            meta, art = relay.read_audio(dst, want_art=True)
            self.assertEqual(art, jpeg)
            if check_title:
                self.assertEqual(meta["title"], "Kept Title")
                self.assertEqual(meta["artist"], "Kept Artist")
        with open(src, "wb") as f:                # ID3v2.4: left alone
            f.write(b"ID3\x04\x00\x00\x00\x00\x00\x00" + audio)
        self.assertFalse(relay.embed_id3_cover(src, dst + "2", jpeg))
        self.assertFalse(os.path.exists(dst + "2"))

    @unittest.skipUnless(relay._pil_image(), "Pillow not installed")
    def test_transcode_embeds_cover(self):
        runs = []
        with mock.patch.object(relay, "find_ffmpeg",
                               return_value="/fake/ffmpeg"), \
                self.fake_ffmpeg(runs):
            t = self.tracks()
            for _ in range(2):
                status, headers, data = self.req(
                    "GET", "/music/get?id=" + t["Art Flac"][0])
                self.assertEqual(status, 200)
                self.assertEqual(int(headers["content-length"]), len(data))
                self.check_apic(data, audio=b"TRANSCODED-MP3")
            # no art in the source: today's output, untouched
            status, headers, data = self.req(
                "GET", "/music/get?id=" + t["Flac Title"][0])
            self.assertEqual(data, b"TRANSCODED-MP3")
        self.assertEqual(len(runs), 2)

    def test_transcode_without_pillow_unchanged(self):
        runs = []
        with mock.patch.object(relay, "find_ffmpeg",
                               return_value="/fake/ffmpeg"), \
                mock.patch.object(relay, "_pil_image", return_value=None), \
                self.fake_ffmpeg(runs):
            t = self.tracks()
            status, headers, data = self.req(
                "GET", "/music/get?id=" + t["Art Flac"][0])
        self.assertEqual((status, data), (200, b"TRANSCODED-MP3"))
        cached = os.listdir(os.path.join(self.tmp.name, "cache", "music"))
        self.assertEqual(len(cached), 1)
        self.assertFalse(cached[0].endswith("-c.mp3"))

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe")
                         and relay._pil_image(),
                         "needs ffmpeg, ffprobe and Pillow")
    def test_real_ffmpeg_keeps_cover(self):
        plain = os.path.join(self.tmp.name, "plain.mp3")
        subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-f",
                        "lavfi", "-i", "sine=frequency=330:duration=2",
                        "-b:a", "192k", "-id3v2_version", "0",
                        "-write_xing", "0", plain], check=True)
        with open(plain, "rb") as f:
            audio = f.read()
        src = make_mp3("Real Art", "Tester", "Album R", art=self.art,
                       frames=0) + audio
        with open(os.path.join(self.mdir, "real art.mp3"), "wb") as f:
            f.write(src)
        t = self.tracks()
        status, headers, data = self.req(
            "GET", "/music/get?id=" + t["Real Art"][0])
        self.assertEqual(status, 200)
        jpeg = self.check_apic(data)
        out = os.path.join(self.tmp.name, "out.mp3")
        with open(out, "wb") as f:
            f.write(data)
        meta, art = relay.read_audio(out, want_art=True)
        self.assertEqual((meta["title"], meta["artist"]),
                         ("Real Art", "Tester"))
        self.assertEqual(art, jpeg)
        probe = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries",
             "stream=codec_name,width,height:stream_disposition="
             "attached_pic", "-of", "default=nw=1", out],
            capture_output=True, text=True).stdout
        self.assertIn("codec_name=mp3", probe)
        self.assertIn("codec_name=mjpeg", probe)
        self.assertIn("width=200", probe)
        self.assertIn("height=150", probe)
        self.assertIn("attached_pic=1", probe)


# ---- remote browser: websocket, CDP, URL policy, proxy, lock -------------

def ws_server_frame(opcode, payload, fin=True, mask=None):
    head = bytes(((0x80 if fin else 0) | opcode,))
    n, m = len(payload), 0x80 if mask else 0
    if n < 126:
        head += bytes((m | n,))
    elif n < 65536:
        head += bytes((m | 126,)) + struct.pack(">H", n)
    else:
        head += bytes((m | 127,)) + struct.pack(">Q", n)
    if mask:
        payload = bytes(c ^ mask[i % 4] for i, c in enumerate(payload))
        head += mask
    return head + payload


class FakeWSServer:
    """One-connection websocket server; `script(peer)` runs after the
    handshake.  peer.read() returns (fin, opcode, payload, masked)."""

    def __init__(self, script, accept_override=None):
        self.sock = socket.socket()
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(1)
        self.port = self.sock.getsockname()[1]
        self.url = "ws://127.0.0.1:%d/devtools/browser/x" % self.port
        self.request = b""
        self.error = None
        self.accept_override = accept_override
        self.thread = threading.Thread(target=self._run, args=(script,),
                                       daemon=True)
        self.thread.start()

    def _run(self, script):
        conn, _ = self.sock.accept()
        self.conn = conn
        conn.settimeout(10)
        try:
            while b"\r\n\r\n" not in self.request:
                self.request += conn.recv(4096)
            key = re.search(rb"Sec-WebSocket-Key: (\S+)",
                            self.request).group(1)
            accept = self.accept_override or base64.b64encode(hashlib.sha1(
                key + relay.WS_GUID.encode()).digest())
            conn.sendall(b"HTTP/1.1 101 Switching Protocols\r\n"
                         b"Upgrade: websocket\r\nConnection: Upgrade\r\n"
                         b"Sec-WebSocket-Accept: " + accept + b"\r\n\r\n")
            script(self)
        except Exception as e:           # surfaced by the test
            self.error = e
        finally:
            conn.close()
            self.sock.close()

    def send(self, opcode, payload, fin=True):
        self.conn.sendall(ws_server_frame(opcode, payload, fin))

    def exact(self, n):
        data = b""
        while len(data) < n:
            chunk = self.conn.recv(n - len(data))
            if not chunk:
                raise EOFError
            data += chunk
        return data

    def read(self):
        b0, b1 = self.exact(2)
        n = b1 & 0x7F
        if n == 126:
            n = struct.unpack(">H", self.exact(2))[0]
        elif n == 127:
            n = struct.unpack(">Q", self.exact(8))[0]
        key = self.exact(4) if b1 & 0x80 else None
        data = self.exact(n)
        if key:
            data = bytes(c ^ key[i % 4] for i, c in enumerate(data))
        return bool(b0 & 0x80), b0 & 0x0F, data, key is not None

    def done(self, test):
        self.thread.join(10)
        if self.error:
            raise self.error


class TestWebSocketClient(unittest.TestCase):
    def test_mask_roundtrip(self):
        key = b"\x01\x02\x03\x04"
        self.assertEqual(relay.ws_mask(b"", key), b"")
        masked = relay.ws_mask(b"hello world", key)
        self.assertEqual(masked[:4], bytes(a ^ b for a, b in
                                           zip(b"hell", key)))
        self.assertEqual(relay.ws_mask(masked, key), b"hello world")

    def test_frames_fragments_ping_close(self):
        seen = {}

        def script(peer):
            # fragmented text message with a ping in the middle
            peer.send(1, b"Hel", fin=False)
            peer.send(9, b"p1")
            peer.send(0, b"lo ", fin=False)
            peer.send(0, "W\u00f6rld".encode(), fin=True)
            seen["pong"] = peer.read()
            seen["short"] = peer.read()
            seen["frags"] = [peer.read() for _ in range(3)]
            seen["big"] = peer.read()
            peer.send(2, b"\x00" * 300)               # 16-bit length
            peer.send(1, b"x" * 70000)                # 64-bit length
            peer.send(8, struct.pack(">H", 1000) + b"bye")
            seen["close"] = peer.read()
        srv = FakeWSServer(script)
        ws = relay.WebSocket(srv.url)
        self.assertEqual(ws.recv(), (1, "Hello W\u00f6rld".encode()))
        ws.send("short")
        ws.send("x" * 25, fragment=10)
        ws.send(b"\x07" * 70000, binary=True)
        self.assertEqual(ws.recv(), (2, b"\x00" * 300))
        self.assertEqual(ws.recv(), (1, b"x" * 70000))
        with self.assertRaises(relay.WebSocketClosed):
            ws.recv()
        srv.done(self)
        self.assertIn(b"Upgrade: websocket", srv.request)
        self.assertIn(b"Sec-WebSocket-Version: 13", srv.request)
        self.assertEqual(seen["pong"], (True, 10, b"p1", True))
        self.assertEqual(seen["short"], (True, 1, b"short", True))
        self.assertEqual([f[:2] for f in seen["frags"]],
                         [(False, 1), (False, 0), (True, 0)])
        self.assertEqual(b"".join(f[2] for f in seen["frags"]), b"x" * 25)
        self.assertTrue(all(f[3] for f in seen["frags"]))   # all masked
        self.assertEqual(seen["big"], (True, 2, b"\x07" * 70000, True))
        self.assertEqual(seen["close"][:3],
                         (True, 8, struct.pack(">H", 1000)))
        with self.assertRaises(relay.WebSocketClosed):
            ws.send("after close")

    def test_handshake_and_protocol_errors(self):
        srv = FakeWSServer(lambda peer: None, accept_override=b"WRONG=")
        with self.assertRaises(relay.WebSocketClosed):
            relay.WebSocket(srv.url)
        srv.done(self)
        with self.assertRaises(ValueError):
            relay.WebSocket("wss://127.0.0.1:1/x")

        def masked_from_server(peer):
            peer.conn.sendall(ws_server_frame(1, b"hi", mask=b"abcd"))
            with contextlib.suppress(ConnectionError):     # Windows cuts it
                peer.read()                       # client's close frame
        srv = FakeWSServer(masked_from_server)
        ws = relay.WebSocket(srv.url)
        with self.assertRaises(relay.WebSocketClosed):
            ws.recv()
        srv.done(self)

        def stray_continuation(peer):
            peer.send(0, b"orphan")
            peer.read()
        srv = FakeWSServer(stray_continuation)
        ws = relay.WebSocket(srv.url)
        with self.assertRaises(relay.WebSocketClosed):
            ws.recv()
        srv.done(self)


class TestCDPClient(unittest.TestCase):
    def test_calls_events_errors(self):
        events = []
        got = threading.Event()

        def script(peer):
            while True:
                fin, op, data, masked = peer.read()
                if op == 8:
                    return
                msg = json.loads(data)
                if msg["method"] == "Echo.it":
                    peer.send(1, json.dumps({
                        "method": "Some.event", "params": {"n": 1},
                        "sessionId": "S1"}).encode())
                    peer.send(1, json.dumps({
                        "id": msg["id"], "result": {
                            "params": msg["params"],
                            "session": msg.get("sessionId")}}).encode())
                elif msg["method"] == "Fail.it":
                    peer.send(1, json.dumps({"id": msg["id"], "error": {
                        "code": -32000, "message": "nope"}}).encode())
                elif msg["method"] == "Page.vanishes":
                    peer.send(1, json.dumps({
                        "method": "Target.detachedFromTarget",
                        "params": {"sessionId": msg["sessionId"]}}).encode())
                elif msg["method"] == "Bye.now":
                    peer.send(8, struct.pack(">H", 1000))
                    peer.read()
                    return
                # Slow.it: never answered

        def on_event(cdp, method, params, session):
            events.append((method, params, session))
            got.set()
        srv = FakeWSServer(script)
        cdp = relay.CDP(srv.url, on_event)
        self.assertEqual(cdp.call("Echo.it", {"a": 1}, session="S9"),
                         {"params": {"a": 1}, "session": "S9"})
        self.assertTrue(got.wait(5))
        self.assertEqual(events[0], ("Some.event", {"n": 1}, "S1"))
        with self.assertRaises(relay.CDPError) as cm:
            cdp.call("Fail.it")
        self.assertIn("nope", str(cm.exception))
        with self.assertRaises(relay.CDPTimeout):
            cdp.call("Slow.it", timeout=0.3)
        self.assertIsNone(cdp.call("Slow.it", wait=False))
        began = time.monotonic()               # nobody will answer that
        with self.assertRaises(relay.CDPError) as cm:
            cdp.call("Page.vanishes", session="S5", timeout=8)
        self.assertNotIsInstance(cm.exception, relay.CDPTimeout)
        self.assertLess(time.monotonic() - began, 1)
        with self.assertRaises(relay.CDPError):
            cdp.call("Bye.now", timeout=5)             # connection lost
        srv.done(self)
        self.assertFalse(cdp.alive)
        with self.assertRaises(relay.CDPError):
            cdp.call("Echo.it")


class CfgStub(dict):
    def get(self, key, default=None):
        return dict.get(self, key, relay.DEFAULT_CONFIG.get(key, default))


_real_getaddrinfo = socket.getaddrinfo


def fake_getaddrinfo(table):
    """DNS from a table; IP literals (the tests' own connections) resolve
    as usual."""
    def gai(host, port, *a, **kw):
        ips = table.get(str(host).lower())
        if ips is None:
            try:
                relay.ipaddress.ip_address(str(host).split("%")[0])
                return _real_getaddrinfo(host, port, *a, **kw)
            except ValueError:
                raise socket.gaierror("no such host")
        return [(socket.AF_INET6 if ":" in ip else socket.AF_INET,
                 socket.SOCK_STREAM, 6, "", (ip, port)) for ip in ips]
    return gai


class TestWebHome(unittest.TestCase):
    def test_home_url(self):
        self.assertEqual(relay.web_home_url(CfgStub()), "")     # nobody's
        self.assertEqual(relay.web_home_url(CfgStub(
            web_home="https://www.google.com/")), "https://www.google.com/")
        for off in ("", "   ", None):
            self.assertEqual(relay.web_home_url(CfgStub(web_home=off)), "")
        self.assertEqual(relay.web_home_url(CfgStub(web_home="wikipedia.org")),
                         "https://wikipedia.org")
        self.assertEqual(relay.web_home_url(
            CfgStub(web_home="javascript:alert(1)")), "")
        self.assertTrue(relay.web_home_url(CfgStub(web_home="psp news"))
                        .startswith("https://www.google.com/search?q=psp+news"))


class TestWebPolicy(unittest.TestCase):
    def test_target_url(self):
        f = relay.web_target_url
        for text, want in (
                ("example.com", "https://example.com"),
                ("  news.ycombinator.com/item?id=1 ",
                 "https://news.ycombinator.com/item?id=1"),
                ("http://example.com/a", "http://example.com/a"),
                ("HTTPS://Example.com", "HTTPS://Example.com"),
                ("192.168.1.1", "https://192.168.1.1"),
                ("cheap flights", "https://www.google.com/search?q="
                 "cheap+flights"),
                ("3.14", "https://www.google.com/search?q=3.14"),
                ("what is 2+2?", "https://www.google.com/search?q="
                 "what+is+2%2B2%3F"),
                ("a.b c", "https://www.google.com/search?q=a.b+c"),
                ("localhost:8080", "https://www.google.com/search?q="
                 "localhost%3A8080")):
            self.assertEqual(f(text), want, text)
        self.assertEqual(f("psp games", "https://duckduckgo.com/?q={q}"),
                         "https://duckduckgo.com/?q=psp+games")
        for bad_tmpl in ("https://no-placeholder.example/", "file:///{q}",
                         None, ""):
            self.assertTrue(f("x y", bad_tmpl).startswith(
                "https://www.google.com/search?q="), bad_tmpl)
        for text in ("javascript:alert(1)", "JavaScript:alert(1)",
                     "chrome://settings", "devtools://devtools/x",
                     "file:///C:/Windows/win.ini", "view-source:http://x.y",
                     "data:text/html,hi", "about:config", "ftp://x.y/",
                     "chrome-extension://abc/x.html", "foo://bar"):
            with self.assertRaises(relay.RelayError) as cm:
                f(text)
            self.assertEqual(cm.exception.status, 403, text)
            self.assertTrue(str(cm.exception).startswith("blocked: "), text)
        for text in ("", "   ", "http://user:pw@example.com/",
                     "https://example.com:99999/"):
            with self.assertRaises(relay.RelayError) as cm:
                f(text)
            self.assertEqual(cm.exception.status, 400, text)

    def test_guard(self):
        table = {"example.com": ["93.184.216.34"],
                 "router.lan": ["192.168.1.1"],
                 "nas.lan": ["10.0.0.5"],
                 "rebind.example": ["93.184.216.34", "127.0.0.1"],
                 "v6.example": ["2606:4700:4700::1111"],
                 "ula.example": ["fd00::1"],
                 "cgnat.example": ["100.64.1.1"],
                 "multi.example": ["239.1.2.3"],
                 "mapped.example": ["::ffff:192.168.1.1"],
                 "localhost": ["127.0.0.1", "::1"]}
        cfg = CfgStub(web_allow_private=["nas.lan", "127.0.0.1"])
        guard = relay.WebGuard(cfg, lambda: {8765, 9222})
        with mock.patch.object(relay.socket, "getaddrinfo",
                               fake_getaddrinfo(table)):
            for url in ("https://example.com/x", "http://v6.example/",
                        "http://nas.lan/admin", "http://NAS.LAN./",
                        "http://127.0.0.1:8080/", "http://93.184.216.34/",
                        "about:blank", "data:text/html,x"):
                guard.check_url(url)
            for url, status in (
                    ("http://router.lan/", 403), ("http://10.1.1.1/", 403),
                    ("http://rebind.example/", 403),
                    ("http://ula.example/", 403),
                    ("http://cgnat.example/", 403),
                    ("http://multi.example/", 403),
                    ("http://mapped.example/", 403),
                    ("http://localhost/", 403),
                    ("http://[::1]:8080/", 403),
                    ("http://169.254.169.254/", 403),
                    ("http://0.0.0.0:8765/", 403),
                    ("http://127.0.0.1:8765/", 403),   # relay port
                    ("http://127.0.0.1:9222/", 403),   # DevTools port
                    ("http://nowhere.example/", 502),
                    ("chrome://version", 403), ("file:///etc/passwd", 403),
                    ("javascript:alert(1)", 403),
                    ("view-source:https://example.com/", 403),
                    ("http:///nohost", 400)):
                with self.assertRaises(relay.RelayError) as cm:
                    guard.check_url(url)
                self.assertEqual(cm.exception.status, status, url)
        # the laptop's own LAN address, allow-listed: relay ports still shut
        own = relay.lan_ip()
        if own != "127.0.0.1":
            guard = relay.WebGuard(CfgStub(web_allow_private=[own]),
                                   lambda: {8765})
            guard.check_url("http://%s:8080/" % own)
            with self.assertRaises(relay.RelayError) as cm:
                guard.check_url("http://%s:8765/" % own)
            self.assertEqual(str(cm.exception),
                             "blocked: port used by the relay")
        for url, blocked in (("chrome-error://chromewebdata/", False),
                             ("about:blank#blocked", False),
                             ("about:srcdoc", False),
                             ("https://example.com/", False),
                             ("about:settings", True),
                             ("chrome://settings", True),
                             ("file:///x", True), ("devtools://x", True)):
            self.assertEqual(relay.WebGuard.scheme_blocked(url), blocked, url)

    def test_ascii_url_and_ip_lists(self):
        self.assertEqual(relay.ascii_url("https://b\u00fccher.de/s\u00e4tze?"
                                         "q=a b|c"),
                         "https://xn--bcher-kva.de/s%C3%A4tze?q=a%20b%7Cc")
        self.assertEqual(len(relay.ascii_url("https://x.y/" + "a" * 999)),
                         relay.WEB_MAX_TEXT_FIELD)
        self.assertEqual(relay.ascii_url("http://[::1]:8080/x"),
                         "http://[::1]:8080/x")
        self.assertTrue(relay.ip_in_list("192.168.1.7",
                                         ["10.0.0.1", "192.168.1.0/24"]))
        self.assertTrue(relay.ip_in_list("::ffff:10.0.0.1", ["10.0.0.1"]))
        self.assertFalse(relay.ip_in_list("192.168.2.7",
                                          ["192.168.1.0/24", "junk"]))
        self.assertFalse(relay.ip_in_list("nonsense", ["0.0.0.0/0"]))

    @unittest.skipUnless(relay._pil_image(), "Pillow not installed")
    def test_jpeg_info(self):
        Image = relay._pil_image()
        img = Image.new("RGB", (480, 272), (10, 20, 30))
        for progressive, sof in ((False, 0xC0), (True, 0xC2)):
            buf = io.BytesIO()
            img.save(buf, "JPEG", progressive=progressive)
            self.assertEqual(relay.jpeg_info(buf.getvalue()),
                             (480, 272, sof))
        self.assertIsNone(relay.jpeg_info(b"\x89PNG\r\n\x1a\n"))
        self.assertIsNone(relay.jpeg_info(b"\xff\xd8\xff"))

    def test_chrome_command_line(self):
        args = relay.chrome_args("/c/chrome", "/p", 9333, 4444)
        for a in ("--user-data-dir=/p", "--remote-debugging-address=127.0.0.1",
                  "--remote-debugging-port=9333", "--headless=new",
                  "--proxy-server=socks5://127.0.0.1:4444",
                  "--proxy-bypass-list=<-loopback>"):
            self.assertIn(a, args)
        self.assertEqual(args[0], "/c/chrome")
        self.assertNotIn("--headless=new", relay.chrome_args(
            "/c/chrome", "/p", 9333, 4444, headless=False))
        login = relay.chrome_args("/c/chrome", "/p")
        self.assertIn("--user-data-dir=/p", login)
        self.assertFalse([a for a in login if "remote-debugging" in a or
                          "headless" in a or "proxy" in a])
        self.assertFalse([a for a in args if "remote-allow-origins" in a])

    @unittest.skipUnless(os.name == "posix" and
                         relay.glob.glob("/opt/pw-browsers/chromium-*/"
                                         "chrome-linux*/chrome"),
                         "no Playwright Chromium in /opt/pw-browsers")
    def test_find_playwright_chromium(self):
        with mock.patch.object(relay.shutil, "which", return_value=None), \
                mock.patch.dict(os.environ, {"PLAYWRIGHT_BROWSERS_PATH": ""}):
            found = relay.find_chrome(CfgStub())
        self.assertTrue(found.startswith("/opt/pw-browsers/chromium-"), found)
        self.assertTrue(os.access(found, os.X_OK))

    def test_find_chrome_and_profile(self):
        with tempfile.TemporaryDirectory() as d:
            exe = os.path.join(d, "mychrome")
            with open(exe, "w") as f:
                f.write("#")
            self.assertEqual(relay.find_chrome(CfgStub(chrome_path=exe)), exe)
            self.assertIsNone(relay.find_chrome(CfgStub(
                chrome_path=os.path.join(d, "missing"))))
            self.assertEqual(relay.browser_profile_dir(CfgStub(
                browser_profile=d)), d)
        self.assertEqual(relay.browser_profile_dir(CfgStub()),
                         os.path.join(relay.HERE, "browser-profile"))
        self.assertEqual(relay.browser_profile_dir(CfgStub(
            browser_profile="prof2")), os.path.join(relay.HERE, "prof2"))

    def test_web_log_is_scheme_and_host_only(self):
        with tempfile.TemporaryDirectory() as d:
            web = relay.WebBrowser(CfgStub(), d)
            web.web_log("nav", "https://user:secret@Example.COM:8443/private"
                               "/path?q=my+search+words&token=abc#frag")
            web.web_log("blocked", "javascript:alert('typed text')")
            web.web_log("nav", "http://[fe80::1%25eth0]/x?y")
            with open(os.path.join(d, "logs", "web.log")) as f:
                log = f.read()
        lines = [l.split(" ", 2)[2] for l in log.splitlines()]
        self.assertEqual(lines, ["nav https example.com",
                                 "blocked javascript -", "nav http fe80::1"])
        for secret in ("secret", "private", "path", "search", "token",
                       "frag", "typed", "8443", "user"):
            self.assertNotIn(secret, log)


class TestGuardProxy(unittest.TestCase):
    def setUp(self):
        self.echo = socket.socket()
        self.echo.bind(("127.0.0.1", 0))
        self.echo.listen(8)
        self.echo_port = self.echo.getsockname()[1]
        self.accepted = 0

        def serve():
            while True:
                try:
                    c, _ = self.echo.accept()
                except OSError:
                    return
                self.accepted += 1
                with c:
                    while True:
                        data = c.recv(4096)
                        if not data:
                            break
                        c.sendall(data.upper())
        threading.Thread(target=serve, daemon=True).start()
        self.addCleanup(self.echo.close)
        self.cfg = CfgStub(web_allow_private=["127.0.0.1"])
        self.protected = set()
        self.blocked = []
        self.proxy = relay.GuardProxy(
            relay.WebGuard(self.cfg, lambda: self.protected),
            self.blocked.append)
        self.addCleanup(self.proxy.stop)

    def socks(self, atyp, addr, port, methods=b"\x00", cmd=1):
        s = socket.create_connection(("127.0.0.1", self.proxy.port), 5)
        s.sendall(b"\x05" + bytes((len(methods),)) + methods)
        if s.recv(2) != b"\x05\x00":
            s.close()
            return None, None
        s.sendall(bytes((5, cmd, 0, atyp)) + addr + struct.pack(">H", port))
        reply = b""
        while len(reply) < 10:
            chunk = s.recv(10 - len(reply))
            if not chunk:
                break
            reply += chunk
        return s, reply

    def test_allowed_connection_is_piped(self):
        s, reply = self.socks(1, socket.inet_aton("127.0.0.1"),
                              self.echo_port)
        self.assertEqual(reply[:2], b"\x05\x00")
        s.sendall(b"hello proxy")
        s.shutdown(socket.SHUT_WR)              # half close goes through
        data = b""
        while True:
            chunk = s.recv(4096)
            if not chunk:
                break
            data += chunk
        s.close()
        self.assertEqual(data, b"HELLO PROXY")
        self.assertEqual(self.accepted, 1)

    def test_blocked_connections_never_reach_the_target(self):
        with mock.patch.object(relay.socket, "getaddrinfo", fake_getaddrinfo(
                {"localhost": ["127.0.0.1"], "evil.example": ["127.0.0.1"],
                 "router.lan": ["192.168.1.1"]})):
            for host in (b"localhost", b"evil.example", b"router.lan"):
                s, reply = self.socks(3, bytes((len(host),)) + host,
                                      self.echo_port)
                self.assertEqual(reply[:2], b"\x05\x02", host)  # not allowed
                s.close()
            s, reply = self.socks(3, b"\x07nowhere", 80)
            self.assertEqual(reply[:2], b"\x05\x04")            # unreachable
            s.close()
        self.protected.add(self.echo_port)      # e.g. Chrome's DevTools port
        s, reply = self.socks(1, socket.inet_aton("127.0.0.1"),
                              self.echo_port)
        self.assertEqual(reply[:2], b"\x05\x02")
        s.close()
        s, reply = self.socks(1, socket.inet_aton("127.0.0.1"),
                              self.echo_port, cmd=3)            # UDP
        self.assertEqual(reply[:2], b"\x05\x07")
        s.close()
        s, reply = self.socks(1, b"", 0, methods=b"\x02")       # auth only
        self.assertIsNone(s)
        time.sleep(0.2)
        self.assertEqual(self.accepted, 0)
        self.assertIn("evil.example", self.blocked)


class TestWebLockState(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.cfg = relay.Config(os.path.join(self.tmp.name, "config.json"))
        self.web = relay.WebBrowser(self.cfg, self.tmp.name)
        self.pin = self.cfg.get("web_pin")
        self.wrong = "%06d" % ((int(self.pin) + 1) % 1000000)
        p = mock.patch.object(relay.time, "sleep")
        self.sleep = p.start()
        self.addCleanup(p.stop)

    def test_pin_generated_once(self):
        self.assertRegex(self.pin, r"^\d{6}$")
        self.assertTrue(self.cfg.created_pin)
        again = relay.Config(self.cfg.path)
        self.assertEqual(again.get("web_pin"), self.pin)
        self.assertFalse(again.created_pin)
        with open(self.cfg.path) as f:
            data = json.load(f)
        data["web_pin"] = "12ab"
        with open(self.cfg.path, "w") as f:
            json.dump(data, f)
        fixed = relay.Config(self.cfg.path)
        self.assertRegex(fixed.get("web_pin"), r"^\d{6}$")
        self.assertTrue(fixed.created_pin)

    def test_starts_locked_and_unlocks(self):
        self.assertTrue(self.web.is_locked())
        with self.assertRaises(relay.RelayError) as cm:
            self.web.unlock(self.wrong, "a")
        self.assertEqual((str(cm.exception), cm.exception.status),
                         ("bad pin", 403))
        self.sleep.assert_called_with(1.0)          # slows guessing down
        self.assertTrue(self.web.is_locked("a"))
        self.assertTrue(self.web.is_locked())
        self.web.unlock(" %s\r\n" % self.pin, "a")
        self.assertFalse(self.web.is_locked("a"))
        self.assertFalse(self.web.is_locked())      # somebody is let in
        self.assertTrue(self.web.is_locked("b"))    # and only that one
        self.assertEqual(self.web.state("a")[0], False)
        self.assertEqual(self.web.state("b"), (True, "", "", "mobile"))

    def test_idle_lock(self):
        web = self.web
        web.unlock(self.pin, "a")
        web.unlocked["a"] -= 9 * 60
        web.note()                          # frames alone are not input
        web.note("b")                       # and input elsewhere is not a's
        self.assertFalse(web.is_locked("a"))
        web.unlocked["a"] -= 2 * 60
        self.assertTrue(web.is_locked("a"))
        self.assertTrue(web.is_locked())
        self.assertEqual(web.state("a"), (True, "", "", "mobile"))
        web.unlock(self.pin, "a")
        web.unlocked["a"] -= 9 * 60
        web.note("a")                       # a click restarts the clock
        web.unlocked["a"] -= 9 * 60
        self.assertFalse(web.is_locked("a"))
        self.cfg.data["web_idle_lock_min"] = 0   # 0 = the PIN once
        web.unlocked["a"] -= 3600
        self.assertFalse(web.is_locked("a"))
        self.assertTrue(web.is_locked("b"))
        self.assertTrue(relay.WebBrowser(self.cfg, self.tmp.name)
                        .is_locked("a"))

    def test_pin_throttle(self):
        for _ in range(relay.WEB_PIN_TRIES):
            with self.assertRaises(relay.RelayError) as cm:
                self.web.unlock(self.wrong, "a")
            self.assertEqual(str(cm.exception), "bad pin")
        with self.assertRaises(relay.RelayError) as cm:
            self.web.unlock(self.pin, "a")       # even the right PIN waits
        self.assertEqual(cm.exception.status, 429)
        self.assertTrue(self.web.is_locked())
        self.assertIn("wait 5 minutes", str(cm.exception))
        self.over()
        self.web.unlock(self.pin, "a")
        self.assertFalse(self.web.is_locked())

    def over(self):
        """The pause is over."""
        for row in self.web.bad_pins.values():
            row[2] = 0.0

    def guess(self, ip, times=1, own=False):
        """-> what the last of these wrong PINs got"""
        for _ in range(times):
            try:
                self.web.unlock(self.wrong, ip, own)
            except relay.RelayError as e:
                said = str(e)
        return said

    def test_every_pause_is_longer(self):
        for minutes in (5, 10, 20, 40):
            self.assertEqual(self.guess("a", relay.WEB_PIN_TRIES), "bad pin")
            self.assertEqual(self.guess("a"), "too many wrong PINs; wait %d "
                             "minutes" % minutes)
            self.over()
        for row in self.web.bad_pins.values():
            row[1] = 60                    # after two months of trying
        self.guess("a", relay.WEB_PIN_TRIES)
        self.assertIn("wait 1440 minutes", self.guess("a"))
        self.over()
        self.web.unlock(self.pin, "a")     # the right one ends it
        self.guess("a", relay.WEB_PIN_TRIES)
        self.assertIn("wait 5 minutes", self.guess("a"))

    def test_another_address_is_no_way_around(self):
        """Whoever only knows the shared key can take any address at home."""
        said = [self.guess("10.0.0.%d" % n)
                for n in range(relay.WEB_PIN_SHARED)]
        self.assertEqual(set(said), {"bad pin"})
        self.assertIn("wait 5 minutes", self.guess("10.0.0.200"))
        with self.assertRaises(relay.RelayError) as cm:    # a device with its
            self.web.unlock(self.wrong, "psp-1", own=True)     # own key goes on
        self.assertEqual(str(cm.exception), "bad pin")
        self.web.unlock(self.pin, "psp-1", own=True)
        self.assertFalse(self.web.is_locked("psp-1"))
        self.assertIn("too many", self.guess("10.0.0.201"))
        for n in range(400):               # the book of it does not grow
            self.web.bad_pins["x%d" % n] = [1, 0, 0.0]
        self.guess("psp-1", own=True)
        self.assertLess(len(self.web.bad_pins), 30)


class TestWebGate(RelayTestBase):
    ENDPOINTS = (("POST", "/web/open", b"example.com"),
                 ("GET", "/web/frame?since=0", None),
                 ("POST", "/web/click?x=1&y=2", b""),
                 ("POST", "/web/scroll?dy=40", b""),
                 ("POST", "/web/type", b"hello"),
                 ("POST", "/web/key?k=Enter", b""),
                 ("POST", "/web/back", b""), ("POST", "/web/forward", b""),
                 ("POST", "/web/reload", b""),
                 ("POST", "/web/mode?m=desktop", b""))

    def test_disabled_by_default(self):
        for method, path, body in self.ENDPOINTS + (
                ("GET", "/web/state", None), ("POST", "/web/unlock", b"1")):
            status, lines = self.text(method, path, body=body)
            self.assertEqual((status, lines[0]), (403, "ERR web disabled"),
                             path)
        self.assertIsNone(self.srv.relay.web.proc)

    def enable(self, **extra):
        self.srv.relay.cfg.data.update(web_enabled=True, **extra)
        return self.srv.relay.cfg.get("web_pin")

    def test_a_relay_that_is_closing_starts_no_browser(self):
        """A PSP came just before the end: that Chrome would stay behind."""
        web = self.srv.relay.web
        with mock.patch.object(web, "_start") as start:
            with web.lock:                     # it is on its way already
                web.warm()
                web.down = True
            for t in threading.enumerate():
                if t.name == "web-warm":
                    t.join(10)
            with self.assertRaisesRegex(relay.RelayError, "closing"):
                web.ensure()
        start.assert_not_called()

    def test_files_that_nobody_keeps(self):
        """They can come after their download is over, and Windows does not
        remove what a program still has open."""
        web = self.srv.relay.web
        new = os.path.join(web.base, "cache", "new")
        os.makedirs(new, exist_ok=True)
        for name in ("open", "half.crdownload", "wanted"):
            with open(os.path.join(new, name), "wb") as f:
                f.write(b"x")
        with open(os.path.join(new, "open"), "rb"):
            for guid in ("open", "half", "late"):
                web._drop(guid)
            time.sleep(0.5)
        with open(os.path.join(new, "late"), "wb") as f:
            f.write(b"x")
        end = time.monotonic() + 5
        while len(os.listdir(new)) > 1 and time.monotonic() < end:
            time.sleep(0.05)
        self.assertEqual(os.listdir(new), ["wanted"])

    def test_web_clients(self):
        self.enable(web_clients=["10.9.9.9", "192.168.50.0/24"])
        status, lines = self.text("GET", "/web/state")
        self.assertEqual((status, lines[0]), (403, "ERR web disabled"))
        self.enable(web_clients=["127.0.0.1"])
        status, lines = self.text("GET", "/web/state")
        self.assertEqual(lines[:2], ["OK", "locked=1"])

    def test_locked_until_pin(self):
        pin = self.enable()
        status, lines = self.text("GET", "/web/state")
        self.assertEqual(lines, ["OK", "locked=1", "url=", "title=",
                                 "mode=mobile", ""])
        for method, path, body in self.ENDPOINTS:
            status, lines = self.text(method, path, body=body)
            self.assertEqual((status, lines[0]), (423, "ERR locked"), path)
        with mock.patch.object(relay.time, "sleep"):
            status, lines = self.text("POST", "/web/unlock",
                                      body=b"000000" if pin != "000000"
                                      else b"111111")
        self.assertEqual((status, lines[0]), (403, "ERR bad pin"))
        status, lines = self.text("POST", "/web/unlock", body=pin.encode())
        self.assertEqual(lines, ["OK", ""])
        status, lines = self.text("GET", "/web/state")
        self.assertEqual(lines[1], "locked=0")
        self.assertIsNone(self.srv.relay.web.proc)     # state starts nothing

    def test_pin_popup_when_locked(self):
        pin = self.enable()
        calls = []
        with mock.patch.object(relay, "pin_popup_command",
                               return_value=["show-pin"]), \
                mock.patch.object(relay.subprocess, "Popen",
                                  side_effect=lambda cmd, **kw:
                                  calls.append((cmd, kw))):
            self.text("GET", "/web/state")             # locked: pops up
            self.text("GET", "/web/state")             # within the gap: no
            status, lines = self.text("POST", "/web/click?x=1&y=2", body=b"")
            self.assertEqual((status, lines[0]), (423, "ERR locked"))
            self.assertEqual([c[0] for c in calls], [["show-pin"]])
            self.assertIs(calls[0][1]["stdin"], relay.subprocess.DEVNULL)
            self.srv.relay.pin_popup_at = 0.0          # gap over, but it
            self.text("GET", "/web/state")             # only keeps asking
            self.assertEqual(len(calls), 1)
            self.srv.relay.pin_shown["127.0.0.1"] -= relay.PIN_POPUP_QUIET
            status, lines = self.text("POST", "/web/click?x=1&y=2", body=b"")
            self.assertEqual((status, lines[0]), (423, "ERR locked"))
            self.assertEqual(len(calls), 2)            # back after a while
            self.srv.relay.pin_popup_at = 0.0
            self.text("GET", "/web/state?pin=1")       # its PIN sheet opens
            self.assertEqual(len(calls), 3)
            with mock.patch.object(relay.time, "sleep"):
                self.text("POST", "/web/unlock", body=b"nope")
                self.assertEqual(len(calls), 3)        # within the gap
                self.srv.relay.pin_popup_at = 0.0
                self.text("POST", "/web/unlock", body=b"nope")
            self.assertEqual(len(calls), 4)            # a wrong PIN
            self.srv.relay.pin_popup_at = 0.0
            self.text("POST", "/web/unlock", body=pin.encode())
            self.text("GET", "/web/state")             # unlocked: no pop-up
            self.assertEqual(len(calls), 4)
            self.srv.relay.web.unlocked.clear()        # idle: locked again
            self.text("GET", "/web/state")
            self.assertEqual(len(calls), 5)
            self.srv.relay.pin_popup_at = 0.0
            self.srv.relay.pin_shown.clear()
            self.srv.relay.cfg.data["pin_popup"] = False
            status, lines = self.text("GET", "/web/state")
            self.assertEqual(lines[1], "locked=1")
            self.assertEqual(len(calls), 5)            # turned off in config

    def test_a_psp_that_only_keeps_asking_gets_one_window(self):
        self.enable()
        now, calls = [time.time()], []
        with mock.patch.object(relay, "pin_popup_command",
                               return_value=["show-pin"]), \
                mock.patch.object(relay.subprocess, "Popen",
                                  side_effect=lambda *a, **k: calls.append(a)):
            with mock.patch.object(relay.time, "time",
                                   side_effect=lambda: now[0]):
                for _ in range(int(15 * 60 / 3.5)):
                    self.text("GET", "/screen/state")
                    now[0] += 3.5
                self.assertEqual(len(calls), 1)
                now[0] += relay.PIN_POPUP_QUIET        # the page was left
                self.text("GET", "/screen/state")
        self.assertEqual(len(calls), 2)

    def test_the_pin_opens_only_the_address_it_came_from(self):
        pin = self.enable(pin_popup=False)

        def ask(source, method="GET", path="/screen/state", body=None):
            conn = http.client.HTTPConnection(
                "127.0.0.1", self.port, timeout=10,
                source_address=(source, 0))
            conn.request(method, path, body=body, headers={"X-AE-Key": KEY})
            r = conn.getresponse()
            r.read()
            conn.close()
            return r.status
        for minutes in (10, 0):
            self.srv.relay.cfg.data["web_idle_lock_min"] = minutes
            self.srv.relay.web.unlocked.clear()
            self.assertEqual(ask("127.0.0.1"), 423)
            self.assertEqual(
                ask("127.0.0.1", "POST", "/web/unlock", pin.encode()), 200)
            self.assertIn(ask("127.0.0.1"), (200, 503))    # let in: 503 only
            #                                     means that there is no screen
            for path in ("/screen/state", "/screen/frame", "/web/frame"):
                self.assertEqual(ask("127.0.0.2", path=path), 423)
            self.assertEqual(ask("127.0.0.2", "POST", "/web/type", b"x"), 423)

    def test_pin_popup_survives_launch_errors(self):
        self.enable()
        with mock.patch.object(relay, "pin_popup_command",
                               return_value=["show-pin"]), \
                mock.patch.object(relay.subprocess, "Popen",
                                  side_effect=OSError("no powershell")):
            status, lines = self.text("GET", "/web/state")
        self.assertEqual(lines[:2], ["OK", "locked=1"])

    def test_pin_popup_command(self):
        with mock.patch.object(relay.os, "name", "posix"):
            self.assertIsNone(relay.pin_popup_command())
        with mock.patch.object(relay.os, "name", "nt"), \
                mock.patch.object(relay.os.path, "isfile", return_value=True):
            cmd = relay.pin_popup_command()
        self.assertEqual(cmd[0], "powershell.exe")
        self.assertEqual(cmd[-2:], ["-Reason", "psp"])
        self.assertTrue(cmd[-3].endswith("show_logins.ps1"))
        self.assertEqual(os.path.basename(os.path.dirname(cmd[-3])), "admin")
        with mock.patch.object(relay.os, "name", "nt"), \
                mock.patch.object(relay.os.path, "isfile", return_value=False):
            self.assertIsNone(relay.pin_popup_command())

    def test_validation_before_chrome(self):
        pin = self.enable(chrome_path=os.path.join(self.tmp.name, "nochrome"))
        self.text("POST", "/web/unlock", body=pin.encode())
        for method, path, body, status, msg in (
                ("POST", "/web/open", b"javascript:alert(1)", 403,
                 "ERR blocked: javascript: urls are not allowed"),
                ("POST", "/web/open", b"file:///etc/passwd", 403,
                 "ERR blocked: file: urls are not allowed"),
                ("POST", "/web/open", b"chrome://settings", 403,
                 "ERR blocked: chrome: urls are not allowed"),
                ("POST", "/web/open", b"http://192.168.1.1/", 403,
                 "ERR blocked: private or local address"),
                ("POST", "/web/open", b"http://127.0.0.1:%d/ping"
                 % self.port, 403, "ERR blocked: port used by the relay"),
                ("POST", "/web/open", b"", 400, "ERR nothing to open"),
                ("POST", "/web/key?k=F5", b"", 400, "ERR unknown key"),
                ("POST", "/web/mode?m=tablet", b"", 400,
                 "ERR mode must be mobile or desktop"),
                ("POST", "/web/click?x=abc&y=1", b"", 400,
                 "ERR bad x parameter"),
                ("POST", "/web/scroll", b"", 400, "ERR bad dy parameter"),
                ("GET", "/web/frame?since=xyz", None, 400,
                 "ERR bad since parameter")):
            st, lines = self.text(method, path, body=body)
            self.assertEqual((st, lines[0]), (status, msg), path)
        self.assertIsNone(self.srv.relay.web.proc)
        status, lines = self.text("POST", "/web/mode?m=desktop", body=b"")
        self.assertEqual(lines[0], "OK")
        self.assertEqual(self.text("GET", "/web/state")[1][4], "mode=desktop")
        with mock.patch.object(relay.socket, "getaddrinfo", fake_getaddrinfo(
                {"example.com": ["93.184.216.34"]})):
            status, lines = self.text("POST", "/web/open",
                                      body=b"example.com")
        self.assertEqual((status, lines[0]),
                         (503, "ERR chrome_path in config.json not found"))


def desktop_picture(w=2160, h=1440, shade=235):
    """A made-up desktop: flat ground, a grid of dark bars like text."""
    from PIL import Image, ImageDraw
    img = Image.new("RGB", (w, h), (shade, shade, shade))
    d = ImageDraw.Draw(img)
    for y in range(40, h - 40, 60):
        for x in range(40, w - 40, 90):
            d.rectangle((x, y, x + 50, y + 18), (20, 30, (x + y) % 200))
    return img


class FakeScreen:
    """Stands in for relay.WinScreen."""

    def __init__(self):
        self.image = desktop_picture()
        self.at = None
        self.is_locked = False
        self.windows = ["Notes", "Example page - Microsoft\u200b Edge", ""]
        self.grabs = 0
        self.on_grab = None

    def size(self):
        return self.image.size

    def grab(self):
        self.grabs += 1
        if self.on_grab:
            self.on_grab()
        return self.image

    def pointer(self):
        return self.at

    def locked(self):
        return self.is_locked

    def titles(self):
        return self.windows


class FakeNote:
    """Stands in for the corner note's process."""

    def __init__(self, stubborn=False):
        self.stdin = io.BytesIO()
        self.stubborn, self.killed = stubborn, False

    def poll(self):
        return None

    def wait(self, timeout=None):
        if self.stubborn:
            raise subprocess.TimeoutExpired("note", timeout)

    def kill(self):
        self.killed = True


class TestScreenHelpers(unittest.TestCase):
    def test_secret_titles(self):
        for title in ("ANY ENGINE Wi-Fi", "ANY ENGINE Wi\u2011Fi", "any engine logins",
                      "ANY ENGINE\u00a0Claude Key", "ANY ENGINE - JOIN", "JOIN",
                      "Join ANY ENGINE", "My key and PIN",
                      "1Password", "Vault - Bitwarden",
                      "home.kdbx - KeePassXC", "Windows Security",
                      "Sign in to your account", "Example - Log in",
                      "Change password - Example", "Credential Manager",
                      "User Account Control", "config.json - Notepad",
                      "Settings", " settings "):
            self.assertTrue(relay.secret_title(title), title)
        for title in ("", "ANY ENGINE", "ANY ENGINE screen", "Notes", "Joining wood",
                      "How to join a club", "Silence", "Signs in the park",
                      "PSP screen note", "Example page - Microsoft Edge",
                      "Settings - Google Chrome", "Game settings"):
            self.assertFalse(relay.secret_title(title), title)

    def test_extra_titles(self):
        self.assertTrue(relay.secret_title("My Bank - Edge", ["my bank"]))
        self.assertTrue(relay.secret_title("Пароль", ["пароль"]))
        self.assertFalse(relay.secret_title("Notes", ["", "  ", "bank"]))

    def test_box(self):
        size = (2160, 1440)
        self.assertEqual(relay.screen_box(size, 500, 500, 1),
                         (0, 0, 2160, 1440, 408, 272))     # letterboxed
        self.assertEqual(relay.screen_box(size, 0, 1000, 1),
                         relay.screen_box(size, 500, 500, 1))
        for z in (1, 1.5, 2, 3, 5, 8):
            for x in (-50, 0, 333, 1000, 9000):
                for y in (0, 777, 1000):
                    left, top, vw, vh, dw, dh = relay.screen_box(
                        size, x, y, z)
                    self.assertGreaterEqual(min(left, top), 0)
                    self.assertLessEqual(left + vw, 2160.001)
                    self.assertLessEqual(top + vh, 1440.001)
                    self.assertTrue(dw <= 480 and dh <= 272)
                    self.assertAlmostEqual(dw / vw, dh / vh, delta=0.004)
        self.assertEqual(relay.screen_box(size, 1000, 1000, 2)[4:],
                         (480, 272))                       # fills the PSP
        self.assertEqual(relay.screen_box(size, 5, 5, 99),
                         relay.screen_box(size, 5, 5, 8))
        self.assertEqual(relay.screen_box((1440, 2160), 500, 500, 1)[4:],
                         (181, 272))                       # turned upright

    def test_open_note_command(self):
        with mock.patch.object(relay.os, "name", "posix"):
            self.assertIsNone(relay.open_screen_note())
            self.assertIsNone(relay.windows_screen())
            self.assertEqual(relay.main(["screen-note"]), 1)
        with mock.patch.object(relay.os, "name", "nt"), \
                mock.patch.object(relay.subprocess, "Popen") as popen:
            relay.open_screen_note()
        cmd = popen.call_args[0][0]
        self.assertEqual(cmd[1:], [os.path.abspath(relay.__file__),
                                   "screen-note"])
        self.assertIs(popen.call_args[1]["stdin"], subprocess.PIPE)
        # a tap on STOP must reach the relay: the note ends at once, without
        # Python's own ending (that one crashed while a thread still read)
        with mock.patch.object(relay.os, "name", "nt"), \
                mock.patch.object(relay, "screen_note",
                                  lambda: relay.SCREEN_STOP), \
                mock.patch.object(relay.os, "_exit") as gone:
            relay.main(["screen-note"])
        gone.assert_called_once_with(relay.SCREEN_STOP)


@unittest.skipUnless(relay._pil_image(), "Pillow not installed")
class TestScreenPicture(unittest.TestCase):
    def decode(self, data):
        from PIL import Image
        self.assertEqual(relay.jpeg_info(data), (480, 272, 0xC0))
        return Image.open(io.BytesIO(data)).convert("RGB")

    def test_letterbox_crop_and_colours(self):
        from PIL import Image
        img = Image.new("RGB", (2160, 1440), (200, 30, 30))
        img.paste((30, 30, 200), (1080, 0, 2160, 1440))
        view = relay.screen_picture(img, relay.screen_box(
            img.size, 500, 500, 1))
        self.assertEqual(view.getpixel((10, 100)), (0, 0, 0))
        self.assertEqual(view.getpixel((470, 100)), (0, 0, 0))
        self.assertEqual(view.getpixel((40, 100)), (200, 30, 30))
        self.assertEqual(view.getpixel((440, 100)), (30, 30, 200))
        view = relay.screen_picture(img, relay.screen_box(
            img.size, 1000, 0, 4))
        self.assertEqual(view.getextrema(), ((30, 30), (30, 30), (200, 200)))

    def test_every_picture_is_baseline_420_and_fits(self):
        from PIL import Image
        noise = Image.frombytes("RGB", (2160, 1440), os.urandom(
            2160 * 1440 * 3))
        for img, z in ((noise, 8), (noise, 5), (noise, 1),
                       (desktop_picture(), 2)):
            data = relay.screen_jpeg(relay.screen_picture(
                img, relay.screen_box(img.size, 500, 500, z)))
            self.assertLessEqual(len(data), 60 * 1000)
            self.decode(data)
            sof = data.index(b"\xff\xc0")
            self.assertEqual(data[sof + 11], 0x22)        # 4:2:0 luma

    def test_pointer(self):
        img = desktop_picture()
        box = relay.screen_box(img.size, 500, 500, 2)
        plain = relay.screen_picture(img, box).tobytes()
        self.assertNotEqual(relay.screen_picture(img, box, (.5, .5))
                            .tobytes(), plain)
        self.assertEqual(relay.screen_picture(img, box, (.01, .01))
                         .tobytes(), plain)                # out of the view
        self.assertEqual(relay.screen_picture(img, box, (1.4, .5))
                         .tobytes(), plain)                # another monitor

    def test_note_picture(self):
        self.assertEqual(relay.screen_note_picture(1.5).size, (558, 90))


@unittest.skipUnless(relay._pil_image(), "Pillow not installed")
class TestScreen(RelayTestBase):
    config_extra = {"web_enabled": True, "pin_popup": False}

    def setUp(self):
        super().setUp()
        self.fake = FakeScreen()
        self.notes = []

        def open_note():
            self.notes.append(FakeNote())
            return self.notes[-1]
        self.screen = relay.ScreenShare(self.srv.relay.cfg, self.fake,
                                        open_note)
        self.srv.relay.screen = self.screen
        self.cfg = self.srv.relay.cfg.data
        self.text("POST", "/web/unlock", body=self.cfg["web_pin"].encode())

    def frame(self, query="", status=200):
        st, headers, data = self.req("GET", "/screen/frame" + query)
        self.assertEqual(st, status, data[:80])
        return headers, data

    def check(self, frame_status, state):
        """Both endpoints agree, and no picture leaves the laptop."""
        grabs = self.fake.grabs
        st, lines = self.text("GET", "/screen/frame")
        self.assertEqual(st, frame_status)
        self.assertTrue(lines[0].startswith("ERR "), lines)
        self.assertEqual(self.fake.grabs, grabs)
        self.assertIsNone(self.screen.shot)
        self.assertEqual(self.text("GET", "/screen/state"),
                         (200, ["OK", "2160 1440", state, ""]))
        return lines[0]

    def test_defaults(self):
        cfg = relay.Config(os.path.join(self.tmp.name, "new.json"))
        self.assertIs(cfg.get("screen_enabled"), False)
        self.assertIs(cfg.get("screen_pin"), True)
        self.assertEqual(cfg.get("screen_hide_titles"), [])

    def test_same_gate_as_web(self):
        paths = ("/screen/state", "/screen/frame?x=1&y=1&z=1&seq=0")
        for path in paths:
            self.assertEqual(self.text("GET", path, key="WRONG")[0], 403)
            self.assertEqual(self.text("POST", path, body=b"")[0], 405)
        self.srv.relay.web.unlocked.clear()
        with mock.patch.object(relay.Handler, "_pin_popup") as popup:
            for path in paths:
                st, lines = self.text("GET", path)
                self.assertEqual((st, lines[0]), (423, "ERR locked"))
        self.assertEqual(popup.call_count, 2)
        self.srv.relay.web.unlocked["127.0.0.1"] = time.time()
        for change in ({"web_clients": ["10.9.9.9"]},
                       {"web_clients": [], "web_enabled": False}):
            self.cfg.update(change)
            for path in paths:
                st, lines = self.text("GET", path)
                self.assertEqual((st, lines[0]), (403, "ERR web disabled"))
        self.assertEqual(self.fake.grabs, 0)

    def test_watching_is_not_input(self):
        web = self.srv.relay.web
        web.unlocked["127.0.0.1"] -= 9 * 60
        self.frame()
        self.assertFalse(web.is_locked("127.0.0.1"))
        web.unlocked["127.0.0.1"] -= 2 * 60
        self.assertEqual(self.text("GET", "/screen/frame")[0], 423)

    def test_state_live(self):
        self.assertEqual(self.text("GET", "/screen/state"),
                         (200, ["OK", "2160 1440", "live", ""]))
        self.assertEqual((self.fake.grabs, self.notes), (0, []))

    def test_off(self):
        for value in (False, "false", 0, None):
            self.cfg["screen_enabled"] = value
            self.assertEqual(self.check(403, "off"), "ERR screen is off")

    def test_not_available(self):
        self.screen.source = None
        for path in ("/screen/state", "/screen/frame"):
            self.assertEqual(self.text("GET", path), (503, [
                "ERR screen not available on this computer", ""]))
        self.cfg["screen_enabled"] = False
        self.assertEqual(self.text("GET", "/screen/state"),
                         (200, ["OK", "0 0", "off", ""]))
        self.cfg["screen_enabled"] = True
        self.screen.source = self.fake
        with mock.patch.object(relay, "_pil_image", return_value=None):
            self.assertEqual(self.text("GET", "/screen/frame")[0], 503)

    def test_frame_and_no_change(self):
        headers, data = self.frame("?x=500&y=500&z=1&seq=0")
        self.assertEqual(headers["content-type"], "image/jpeg")
        self.assertEqual(int(headers["content-length"]), len(data))
        self.assertEqual(relay.jpeg_info(data), (480, 272, 0xC0))
        seq = headers["x-ae-seq"]
        self.assertRegex(seq, r"^\d+$")
        self.assertLess(int(seq), 2 ** 31)
        for _ in range(2):
            h, body = self.frame("?x=500&y=500&z=1&seq=" + seq, 204)
            self.assertEqual((body, h["content-length"], h["x-ae-seq"]),
                             (b"", "0", seq))
        # a client that lost its picture gets the same one again
        h, again = self.frame("?x=500&y=500&z=1&seq=0")
        self.assertEqual((h["x-ae-seq"], again), (seq, data))
        self.fake.image = desktop_picture(shade=120)
        h, new = self.frame("?x=500&y=500&z=1&seq=" + seq)
        self.assertEqual(int(h["x-ae-seq"]), int(seq) + 1)
        self.assertNotEqual(new, data)

    def test_change_outside_the_view_is_no_change(self):
        view = "?x=0&y=0&z=4&seq="
        seq = self.frame(view + "0")[0]["x-ae-seq"]
        changed = self.fake.image.copy()
        changed.paste((255, 0, 0), (1500, 1000, 1600, 1100))
        self.fake.image = changed
        self.frame(view + seq, 204)
        self.frame("?x=-900&y=0&z=4&seq=" + seq, 204)   # same after clamping
        self.fake.at = (0.05, 0.05)                      # pointer moved in
        self.assertNotEqual(self.frame(view + seq)[0]["x-ae-seq"], seq)

    def test_new_view_always_gets_a_picture(self):
        from PIL import Image
        self.fake.image = Image.new("RGB", (2160, 1440), (90, 90, 90))
        seq = self.frame("?x=300&y=300&z=4&seq=0")[0]["x-ae-seq"]
        h, _ = self.frame("?x=600&y=600&z=4&seq=" + seq)
        self.assertNotEqual(h["x-ae-seq"], seq)
        self.assertEqual(self.fake.grabs, 1)

    def test_shared_and_limited_capture(self):
        self.screen.shot_at = 0
        for z in (1, 2, 3):
            self.frame("?z=%d&seq=0" % z)
        self.assertLessEqual(self.fake.grabs, 2)         # quick calls share
        self.fake.grabs, seq, calls = 0, "0", 0
        end = time.monotonic() + 1.0
        while time.monotonic() < end:
            h = self.req("GET", "/screen/frame?z=1&seq=" + seq)[1]
            seq, calls = h["x-ae-seq"], calls + 1
        self.assertLessEqual(self.fake.grabs, 6)
        self.assertLessEqual(calls, 8)                   # the wait paces it
        grabs = self.fake.grabs
        time.sleep(0.5)
        self.assertEqual(self.fake.grabs, grabs)         # nobody asks: none

    def test_bad_numbers(self):
        for query, name in (("?x=a", "x"), ("?y=nan", "y"), ("?z=", "z"),
                            ("?seq=1.5", "seq")):
            st, lines = self.text("GET", "/screen/frame" + query)
            self.assertEqual((st, lines[0]),
                             (400, "ERR bad %s parameter" % name))
        self.frame("?x=5000&y=-3&z=100")                 # clamped, not refused

    def test_hidden(self):
        self.frame()
        for windows in (["Notes", "ANY ENGINE Logins"], ["ANY ENGINE JOIN"], None):
            self.fake.windows = windows
            msg = self.check(409, "hidden")
            self.assertNotIn("ANY ENGINE", msg)               # never which window
            self.fake.windows = ["Notes"]
            self.check(409, "hidden")                    # still fading out
            self.screen.hold_until = 0
            self.frame()
        self.cfg["screen_hide_titles"] = "my bank"
        self.fake.windows = ["My Bank - Edge"]
        self.check(409, "hidden")

    def test_secret_window_opening_during_capture(self):
        def opens():
            self.fake.windows = ["ANY ENGINE Wi-Fi"]
        self.fake.on_grab = opens
        st, lines = self.text("GET", "/screen/frame")
        self.assertEqual((st, self.fake.grabs), (409, 1))
        self.assertIsNone(self.screen.shot)
        self.assertEqual(self.screen.views, {})

    def test_secret_window_opening_while_a_call_waits(self):
        seq = self.frame("?z=2&seq=0")[0]["x-ae-seq"]
        answers = []
        t = threading.Thread(target=lambda: answers.append(
            self.req("GET", "/screen/frame?z=2&seq=" + seq)[0]))
        t.start()
        time.sleep(0.05)
        self.fake.windows = ["Windows Security"]
        t.join(5)
        self.assertEqual(answers, [409])

    def test_windows_locked(self):
        self.fake.is_locked = True
        msg = self.check(423, "locked")
        self.assertNotIn("locked", msg)         # "ERR locked" = the web PIN

    def test_capture_failure(self):
        def fails():
            raise OSError("screen grab failed")
        self.fake.on_grab = fails
        start = time.monotonic()
        for _ in range(3):                      # failures are paced too
            self.assertEqual(self.text("GET", "/screen/frame"),
                             (503, ["ERR no screen picture; try again", ""]))
        self.assertGreater(time.monotonic() - start, 0.39)
        self.fake.on_grab = None
        self.frame()

    def test_logs_path_and_status_only(self):
        self.srv.quiet = False
        self.fake.windows = ["ANY ENGINE Logins"]
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self.req("GET", "/screen/frame?x=123&y=456&z=3&seq=789")
            self.req("GET", "/screen/state")
        self.assertRegex(err.getvalue(),
                         r"\A\S+ 127\.0\.0\.1 GET /screen/frame -> 409\n"
                         r"\S+ 127\.0\.0\.1 GET /screen/state -> 200\n\Z")

    def test_corner_note(self):
        with mock.patch.object(relay, "SCREEN_NOTE_KEEP", 0.6):
            for _ in range(3):
                self.frame()
            watcher = self.screen.watcher
            time.sleep(0.1)
            self.assertEqual(len(self.notes), 1)
            self.assertFalse(self.notes[0].stdin.closed)
            watcher.join(5)
            self.assertTrue(self.notes[0].stdin.closed)  # told to go away
            self.assertFalse(self.notes[0].killed)
            self.assertEqual((self.screen.shot, self.screen.views,
                              self.screen.watcher), (None, {}, None))
            self.frame()                                 # and it comes back
            time.sleep(0.1)
            self.assertEqual(len(self.notes), 2)
            self.screen.watcher.join(5)

    def test_note_trouble_never_stops_the_picture(self):
        stuck = FakeNote(stubborn=True)
        for opener in (mock.Mock(side_effect=OSError("no")),
                       mock.Mock(return_value=None),
                       mock.Mock(return_value=stuck)):
            self.screen.open_note = opener
            with mock.patch.object(relay, "SCREEN_NOTE_KEEP", 0.3):
                self.frame()
                watcher = self.screen.watcher
                time.sleep(0.1)
                self.frame()
                watcher.join(5)
                self.assertFalse(watcher.is_alive())
            opener.assert_called_once()                  # no retry storm
        self.assertTrue(stuck.killed)


class FakeSilence(http.server.ThreadingHTTPServer):
    """The three calls of Silence that the relay uses."""
    daemon_threads = True
    password, delay, drip = "pw-of-the-psp", 0.0, 0
    login_status, new_chat, forgetful, reply = 200, "/session", False, ""

    def __init__(self):
        super().__init__(("127.0.0.1", 0), _SilenceHandler)
        self.cookies, self.chats, self.calls = set(), {}, []
        threading.Thread(target=self.serve_forever, daemon=True).start()

    def handle_error(self, *a):
        pass                               # the relay hung up: expected

    def stop(self):
        self.shutdown()
        self.server_close()


class _SilenceHandler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def answer(self, status, obj, *headers):
        raw = json.dumps(obj).encode()
        self.send_response(status)
        for k, v in headers:
            self.send_header(k, v)
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_POST(self):
        s = self.server
        raw = self.rfile.read(int(self.headers["Content-Length"])).decode()
        s.calls.append(self.path)
        s.host = self.headers["Host"]
        if self.path == "/api/auth/login":
            got = json.loads(raw)
            if s.login_status != 200 or got["username"] != "psp" or \
                    got["password"] != s.password:
                self.answer(s.login_status if s.login_status != 200 else 401,
                            {"detail": "no"})
                return
            token = "tok%d==" % len(s.calls)
            if not s.forgetful:
                s.cookies.add(token)
            self.answer(200, {"ok": True}, ("Set-Cookie", "old=; Max-Age=0"),
                        ("Set-Cookie", "session=%s; HttpOnly" % token))
            return
        if (self.headers.get("Cookie") or "").partition("=")[2] \
                not in s.cookies:
            self.answer(302, {}, ("Location", "/login"))
            return
        if self.path in ("/session", "/api/session"):
            if self.path != s.new_chat:
                self.answer(404, {"detail": "Not Found"})
                return
            form = dict(urllib.parse.parse_qsl(raw))
            sid = "s%d" % (len(s.calls))
            s.chats[sid] = []
            s.form = form
            self.answer(200, {"id": sid})
            return
        got = json.loads(raw)
        if got["session"] not in s.chats:
            self.answer(404, {"detail": "no such chat"})
            return
        time.sleep(s.delay)
        s.chats[got["session"]].append(got["message"])
        s.endpoint = got["selected_endpoint_id"]
        if s.drip:                         # an answer that comes in drops
            self.send_response(200)
            self.send_header("Content-Length", str(s.drip))
            self.end_headers()
            for _ in range(s.drip):
                self.wfile.write(b" ")
                self.wfile.flush()
                time.sleep(0.25)
            return
        self.answer(200, {"response": s.reply or "## Hi\n**You** said *%s*"
                          % got["message"]})


class TestSilence(RelayTestBase):
    LINK = {"username": "psp", "password": FakeSilence.password,
            "endpoint_id": "ep1", "model": "qwen2.5:3b"}

    def extra_config(self):
        self.silence = FakeSilence()
        self.addCleanup(self.silence.stop)
        self.link = os.path.join(self.tmp.name, "psp_link.bin")
        self.write_link(self.LINK)
        fake = mock.patch.object(relay, "dpapi_unprotect", self.unprotect)
        fake.start()
        self.addCleanup(fake.stop)
        return {"ai_mode": "silence", "silence_link": self.link,
                "silence_port": self.silence.server_address[1]}

    @staticmethod
    def unprotect(blob):
        if not blob.startswith(b"SEALED"):
            raise OSError("wrong user")
        return bytes(b ^ 0x5A for b in blob[6:])

    def write_link(self, link):
        with open(self.link, "wb") as f:
            f.write(b"SEALED" + bytes(b ^ 0x5A for b in
                                      json.dumps(link).encode()))

    def ask(self, text="hello", conv="c1"):
        status, lines = self.text("POST", "/claude", body=text.encode(),
                                  headers={"X-AE-Conv": conv})
        return status, [x for x in lines if x]

    def local_answers(self):
        self.local_ai.side_effect = lambda m, url, *a, **k: (
            200, {} if url.endswith("/api/show")
            else {"message": {"content": "from the small one"}})

    def test_answers_with_one_chat_per_conversation(self):
        self.assertEqual(self.ask("one"),
                         (200, ["OK", "[Silence] Hi", "You said one"]))
        self.ask("two")
        self.ask("three", conv="c2")
        self.text("POST", "/claude/reset", headers={"X-AE-Conv": "c1"})
        self.ask("four")
        self.assertEqual(list(self.silence.chats.values()),
                         [["one", "two"], ["three"], ["four"]])
        self.assertEqual(self.silence.calls.count("/api/auth/login"), 1)
        self.assertEqual((self.silence.form["endpoint_id"],
                          self.silence.form["model"], self.silence.endpoint),
                         ("ep1", "qwen2.5:3b", "ep1"))
        self.assertTrue(self.silence.host.startswith("127.0.0.1:"))
        self.local_ai.assert_not_called()

    def test_old_cookie_and_deleted_chat(self):
        self.ask("one")
        self.silence.cookies.clear()               # Silence was restarted
        self.silence.chats.clear()                 # and the chat is gone
        self.assertEqual(self.ask("two")[1][1], "[Silence] Hi")
        self.assertEqual(self.silence.calls.count("/api/auth/login"), 2)

    def test_falls_back_with_one_line(self):
        self.local_answers()

        def why(line, conv="c1"):
            self.assertEqual(self.ask(conv=conv), (200, [
                "OK", "[Toughbook AI] from the small one", "[%s]" % line]))
        self.silence.login_status = 429
        why("Silence asks the PSP to wait before it signs in again")
        self.silence.login_status = 200
        self.write_link(dict(self.LINK, password="wrong"))
        why("Silence refused the PSP's login; link it again")
        n = len(self.silence.calls)
        self.ask()                                 # no second try at once
        self.assertEqual(len(self.silence.calls), n)
        self.write_link(self.LINK)                 # linked again: at once
        self.assertEqual(self.ask()[1][1], "[Silence] Hi")
        with open(self.link, "wb") as f:
            f.write(b"someone else's")
        why("the PSP's link cannot be opened; link it again")
        os.remove(self.link)                       # taken back by the owner
        why("Silence is not linked to the PSP yet")
        self.write_link(self.LINK)
        with mock.patch.object(relay, "SILENCE_WAIT", 1):
            self.silence.delay = 1.6
            why("Silence took too long")
            self.silence.delay, self.silence.drip = 0, 12
            started = time.monotonic()
            why("Silence took too long")
            self.assertLess(time.monotonic() - started, 2.5)
        self.silence.stop()
        why("Silence is not running")

    def test_twin_address_long_answer_and_a_cookie_that_fails(self):
        self.silence.new_chat = "/api/session"
        self.silence.reply = "word " * 5000
        lines = self.ask()[1]
        self.assertEqual(lines[1][:20], "[Silence] word word ")
        self.assertEqual(lines[-1],
                         "[cut here: the whole answer is in Silence]")
        self.assertLess(sum(len(x) + 1 for x in lines), 13000)
        self.silence.cookies.clear()               # every cookie is refused
        self.silence.forgetful = True
        self.local_answers()
        for _ in range(2):                         # one new login, not two
            self.assertEqual(self.ask()[1][-1], "[Silence refused the PSP's "
                             "login; link it again]")
        self.assertEqual(self.silence.calls.count("/api/auth/login"), 2)

    def test_nobody_answers(self):
        os.remove(self.link)
        status, lines = self.ask()
        self.assertEqual(status, 503)
        self.assertTrue(lines[0].startswith(
            "ERR Silence is not linked to the PSP yet; the Toughbook AI is"))

    def test_fallback_knows_the_conversation_and_the_time_left(self):
        self.ask("one")
        os.remove(self.link)
        self.local_answers()
        with mock.patch.object(relay, "PSP_WAIT", 100):
            self.ask("two")
        call = self.local_ai.call_args
        sent = json.loads(call.args[3])["messages"]
        self.assertEqual([m["content"] for m in sent[1:]],
                         ["one", "Hi\nYou said one", "two"])
        self.assertLessEqual(call.kwargs["timeout"], 100)

    def test_auto_never_calls_silence(self):
        self.srv.relay.cfg.data["ai_mode"] = "auto"
        self.local_answers()
        self.assertEqual(self.ask()[1],
                         ["OK", "[Toughbook AI] from the small one"])
        self.assertEqual(self.silence.calls, [])

    def test_nothing_secret_is_logged(self):
        self.srv.quiet = False
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self.ask("my secret words")
            self.write_link(dict(self.LINK, password="wrong-pw"))
            self.ask("my secret words")
            with open(self.link, "wb") as f:
                f.write(b"SEALED" + bytes(b ^ 0x5A for b in b'{"password":"x'))
            self.ask("my secret words")
            time.sleep(0.1)
        self.assertEqual(err.getvalue().count("POST /claude ->"), 3)
        for word in ("secret words", self.LINK["password"], "wrong-pw", "tok",
                     "Traceback"):
            self.assertNotIn(word, err.getvalue())

    def test_plain_text(self):
        self.assertEqual(relay.plain_text(
            "<think>x</think># Title\n* **a** b\n```py\n2 * 3 * 4\n```\n"
            "[Site](https://e.test/x) `code` __init__"),
            "Title\n- a b\n2 * 3 * 4\nSite (https://e.test/x) code __init__")

    @unittest.skipUnless(os.name == "nt", "needs Windows")
    def test_real_dpapi(self):
        mock.patch.stopall()
        import ctypes
        from ctypes import wintypes as wt

        class Blob(ctypes.Structure):
            _fields_ = [("n", wt.DWORD), ("p", ctypes.c_void_p)]
        raw = b'{"username": "psp"}'
        buf, out = ctypes.create_string_buffer(raw, len(raw)), Blob()
        self.assertTrue(ctypes.windll.crypt32.CryptProtectData(
            ctypes.byref(Blob(len(raw), ctypes.addressof(buf))), None, None,
            None, None, 1, ctypes.byref(out)))
        sealed = ctypes.string_at(out.p, out.n)
        self.assertNotIn(b"psp", sealed)
        self.assertEqual(REAL_UNPROTECT(sealed), raw)
        with self.assertRaises(OSError):
            REAL_UNPROTECT(sealed[:-9] + b"123456789")


REAL_UNPROTECT = relay.dpapi_unprotect


class TestLocalPsp(RelayTestBase):
    config_extra = {"web_enabled": True, "note_of_the_owner": "keep me"}

    def local(self, method="GET", body=None, source=None, **headers):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10,
                                          source_address=source)
        h = {"X-Novid-Local": "1"}
        h.update((k.replace("_", "-"), v) for k, v in headers.items())
        conn.request(method, "/local/psp", body=body and json.dumps(body),
                     headers={k: v for k, v in h.items() if v is not None})
        r = conn.getresponse()
        data = r.read()
        conn.close()
        self.assertIsNone(r.getheader("Access-Control-Allow-Origin"))
        self.assertEqual(r.getheader("Cache-Control"), "no-store")
        return r.status, json.loads(data)

    def test_state(self):
        status, got = self.local()
        self.assertEqual(status, 200)
        self.assertEqual(got, {
            "version": relay.VERSION,
            "psp": {"last_seen": "", "address": "", "app": "",
                    "watching_screen": False},
            "web": {"on": True, "locked": True},
            "screen_enabled": True, "card": {"on": True, "ready": True},
            "chat": "auto",
            "voice": {"on": True, "ready": got["voice"]["ready"]},
            "games": [
                {"id": "ex1", "title": "EXAMPLE One", "by": "Nobody",
                 "kind": "game", "size": "10 KB"},
                {"id": "ex2", "title": "Cafe / Pipe", "by": "Nobody",
                 "kind": "app", "size": "20 KB"}]})
        self.text("GET", "/ping")                   # a test on this laptop
        self.assertEqual(self.local()[1]["psp"]["last_seen"], "")
        conn = http.client.HTTPConnection("127.0.0.1", self.port,
                                          source_address=("127.0.0.2", 0))
        conn.request("GET", "/ping", headers={
            "X-AE-Key": KEY, "X-AE-App": "ANY ENGINE 05.10"})
        conn.getresponse().read()
        conn.close()
        psp = self.local()[1]["psp"]
        self.assertEqual((psp["address"], psp["app"]),
                         ("127.0.0.2", "ANY ENGINE 05.10"))
        self.assertRegex(psp["last_seen"],
                         r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d[+-]\d\d:\d\d$")
        self.assertEqual([relay.size_words(n) for n in (0, 999, 1536)],
                         ["", "999 KB", "1.5 MB"])

    def test_refused(self):
        good = "127.0.0.1:%d" % self.port
        self.assertEqual(self.local(Host="localhost:%d" % self.port)[0], 200)
        for case in ({"Host": "evil.test:%d" % self.port},
                     {"Host": "127.0.0.1"}, {"Host": good + ".evil.test"},
                     {"X_Novid_Local": None}, {"X_Novid_Local": "0"},
                     {"source": ("127.0.0.2", 0)},
                     {"X_Novid_Local": None, "X_AE_Key": KEY}):
            for method, body in (("GET", None),
                                 ("POST", {"screen_enabled": False})):
                self.assertEqual(self.local(method, body, **case),
                                 (403, {"error": "forbidden"}), case)
        self.assertIs(self.srv.relay.cfg.get("screen_enabled"), True)

    def test_change(self):
        with open(self.cfg_path, encoding="utf-8") as f:
            before = f.read()
        status, got = self.local("POST", {"screen_enabled": False,
                                          "chat": "silence"})
        self.assertEqual((status, got["screen_enabled"], got["chat"]),
                         (200, False, "silence"))
        with open(self.cfg_path, encoding="utf-8") as f:
            after = json.load(f)
        self.assertEqual((after["screen_enabled"], after["ai_mode"],
                          after["note_of_the_owner"], after["pairing_key"]),
                         (False, "silence", "keep me", KEY))
        with open(self.cfg_path + ".bak", encoding="utf-8") as f:
            self.assertEqual(f.read(), before)
        self.assertEqual(self.srv.relay.screen.state(), "off")
        self.assertEqual(self.local("POST", {"chat": "auto"})[1]["chat"],
                         "auto")
        self.assertEqual([x for x in os.listdir(self.tmp.name)
                          if x.endswith(".tmp")], [])

    def test_voice_typing_off_and_on(self):
        for on in (False, True):
            status, got = self.local("POST", {"voice": on})
            self.assertEqual((status, got["voice"]["on"]), (200, on))
            self.assertIs(self.srv.relay.cfg.get("voice"), on)
            with open(self.cfg_path, encoding="utf-8") as f:
                said = json.load(f)
            self.assertIs(said["voice"], on)
            self.assertEqual(said["note_of_the_owner"], "keep me")

    def test_back_from_silence_to_the_choice_of_the_owner(self):
        chat = lambda to: self.local("POST", {"chat": to})[1]["chat"]
        for own in ("local", "claude", "auto"):
            self.srv.relay.cfg.change({"ai_mode": own})
            self.assertEqual(chat("silence"), "silence")
            self.assertEqual(chat("silence"), "silence")    # linked twice
            self.assertEqual(chat("auto"), own)
            self.assertEqual(chat("auto"), own)             # and unlinked
            with open(self.cfg_path, encoding="utf-8") as f:
                self.assertEqual(json.load(f)["ai_mode"], own)

    def test_bad_changes_change_nothing(self):
        self.files_before = os.listdir(self.tmp.name)
        with open(self.cfg_path, "rb") as f:
            before = f.read()
        for body in ({"chat": "claude"}, {"screen_enabled": 1}, [], "x", {},
                     {"voice": 1}, {"voice": "off"},
                     {"screen_enabled": False, "pairing_key": "A"},
                     {"screen_enabled": False, "chat": 5}):
            status, got = self.local("POST", body or {"": 0})
            self.assertEqual((status, list(got)), (400, ["error"]), body)
        self.assertEqual(self.local("POST", {"chat": "x" * 9000})[0], 413)
        with open(self.cfg_path, "rb") as f:
            self.assertEqual(f.read(), before)
        with mock.patch.object(relay.os, "replace", side_effect=OSError):
            status, got = self.local("POST", {"screen_enabled": False})
        self.assertEqual((status, got),
                         (500, {"error": "config.json could not be saved"}))
        self.assertEqual(sorted(os.listdir(self.tmp.name)),
                         sorted(self.files_before))
        self.assertIs(self.local()[1]["screen_enabled"], True)


class TestPinWindow(RelayTestBase):
    config_extra = {"web_enabled": True, "web_pin": "123456"}

    def test_only_our_own_window_closes_and_only_after_the_pin(self):
        sleeper = [relay.sys.executable, "-c", "import time; time.sleep(60)"]
        other = subprocess.Popen(sleeper)          # opened by the owner
        self.addCleanup(other.wait)
        self.addCleanup(other.kill)
        with mock.patch.object(relay, "pin_popup_command",
                               return_value=sleeper):
            self.text("GET", "/web/state")
        ours, = self.srv.relay.pin_windows
        self.addCleanup(ours.wait)
        self.addCleanup(ours.kill)
        with mock.patch.object(relay.time, "sleep"):
            self.text("POST", "/web/unlock", body=b"000000")
        self.assertIsNone(ours.poll())
        self.assertEqual(self.text("POST", "/web/unlock", body=b"123456")[0],
                         200)
        ours.wait(10)
        self.assertIsNone(other.poll())
        self.assertEqual(self.srv.relay.pin_windows, [])

    @unittest.skipUnless(os.name == "nt", "needs Windows")
    def test_real_windows(self):
        """Two real windows: ours closes by itself (exit code 0, not ended
        by force), the other one stays."""
        import ctypes
        box = ("import ctypes; ctypes.windll.user32.MessageBoxW("
               "0, 'a test of the relay', %r, 0)")
        ours = subprocess.Popen([relay.sys.executable, "-c",
                                 box % "relay test: ours"])
        other = subprocess.Popen([relay.sys.executable, "-c",
                                  box % "relay test: somebody else's"])
        self.addCleanup(other.wait)
        self.addCleanup(other.kill)
        find = ctypes.windll.user32.FindWindowW
        for _ in range(150):
            if find(None, "relay test: ours") and \
                    find(None, "relay test: somebody else's"):
                break
            time.sleep(0.2)
        else:
            self.skipTest("no window can be opened here")
        relay.close_pin_window(ours, wait=15.0)
        self.assertEqual(ours.poll(), 0)
        self.assertIsNone(other.poll())
        self.assertTrue(find(None, "relay test: somebody else's"))

    def test_a_window_that_is_about_to_appear_is_asked_again(self):
        proc = mock.Mock(pid=7)
        proc.poll.return_value = None
        late = subprocess.TimeoutExpired("", 0)
        proc.wait.side_effect = [late, late, 0]
        with mock.patch.object(relay, "ask_windows_to_close") as asked:
            relay.close_pin_window(proc)
            self.assertEqual(asked.call_count, 3)
            proc.terminate.assert_not_called()
            proc.wait.side_effect = late           # it does not listen
            relay.close_pin_window(proc, wait=0.0)
            proc.terminate.assert_called_once_with()

    def test_asks_first_and_never_raises(self):
        proc = mock.Mock(pid=7)
        proc.poll.return_value = None
        with mock.patch.object(relay, "ask_windows_to_close") as asked:
            relay.close_pin_window(proc)           # it went by itself
            asked.assert_called_once_with(7)
            proc.terminate.assert_not_called()
            asked.side_effect = OSError
            proc.terminate.side_effect = OSError
            relay.close_pin_window(proc)
            proc.terminate.assert_called_once_with()


class TestCommands(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = os.path.join(self.tmp.name, "config.json")
        env = mock.patch.dict(os.environ, {"AE_RELAY_CONFIG": self.path})
        env.start()
        self.addCleanup(env.stop)

    def run_main(self, *argv):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rc = relay.main(list(argv))
        return rc, out.getvalue()

    def test_show_key_prints_key_and_pin(self):
        rc, out = self.run_main("show-key")
        cfg = relay.Config(self.path)
        self.assertEqual(rc, 0)
        self.assertEqual([line.split("  ")[-1] for line in out.splitlines()],
                         [cfg.get("web_pin"), cfg.get("pairing_key")])
        self.assertIn("not needed", out)
        cfg.change({"shared_key": True})
        self.assertNotIn("not needed", self.run_main("show-key")[1])
        cfg.change({"shared_key": False})
        self.assertEqual(self.run_main("show-key")[1], out)   # stable

    def test_browser_login_refusals(self):
        relay.Config(self.path).set("chrome_path",
                                    os.path.join(self.tmp.name, "none"))
        rc, out = self.run_main("browser-login")
        self.assertEqual(rc, 1)
        self.assertIn("No Chrome", out)
        exe = os.path.join(self.tmp.name, "chrome")
        with open(exe, "w") as f:
            f.write("#")
        cfg = relay.Config(self.path)
        cfg.set("chrome_path", exe)
        cfg.set("browser_profile", os.path.join(self.tmp.name, "prof"))
        for state, text in (("relay", "headless browser is running"),
                            ("busy", "already using")):
            with mock.patch.object(relay, "profile_in_use",
                                   return_value=state), \
                    mock.patch.object(relay.subprocess, "Popen") as popen:
                rc, out = self.run_main("browser-login")
            self.assertEqual(rc, 1)
            self.assertIn(text, out)
            popen.assert_not_called()
        with mock.patch.object(relay.subprocess, "Popen") as popen:
            popen.return_value.wait.return_value = 0
            rc, out = self.run_main("browser-login")
        self.assertEqual(rc, 0)
        args = popen.call_args[0][0]
        self.assertEqual(args[0], exe)
        self.assertIn("--user-data-dir=" + os.path.join(self.tmp.name,
                                                        "prof"), args)
        self.assertIn("https://accounts.google.com/", args)
        self.assertIn("https://discord.com/login", args)
        self.assertFalse([a for a in args if "headless" in a or
                          "remote-debugging" in a])


# ---- remote browser against a real Chromium -------------------------------

SITE_PAGE = ('<!doctype html><html><head><meta charset="utf-8">'
             '<meta name="viewport" content="width=device-width,'
             'initial-scale=1"><title>%s</title></head>'
             '<body style="margin:0">%s</body></html>')
SITE_PAGES = {
    "/link": ("Start", '<a href="/second" style="display:block;height:150px;'
              'background:#c00;color:#fff">go</a><p>text</p>'),
    "/second": ("Second", "<p>second page</p>"),
    "/button": ("Button", '<button style="display:block;width:100%;'
                'height:150px" onclick="document.title=\'Clicked\'">'
                'press</button>'),
    "/form": ("Form", '<form action="/result" method="get"><input name="q" '
              'style="width:90%;height:60px;font-size:24px"></form>'),
    "/keys": ("Keys", '<input id="i" style="width:90%;height:60px">'
              '<input id="j" style="width:90%;height:60px"><script>'
              'i.oninput=function(){document.title="V:"+i.value};'
              'j.onfocus=function(){document.title="Focus J"}</script>'),
    "/ua": ("UA", '<script>document.title=[innerWidth,innerHeight,'
            '/Mobile/.test(navigator.userAgent)?"M":"D",'
            'navigator.maxTouchPoints].join(",")</script>'),
    "/target": ("Target", '<div style="position:fixed;left:0;top:0;'
                'right:0;bottom:0;overflow:hidden"><button id="b" style="'
                'position:absolute;left:700px;top:350px;width:150px;'
                'height:120px" onclick="document.title=\'Hit\';'
                'event.stopPropagation()">b</button></div><script>'
                'document.onclick=function(e){document.title="Miss "+'
                'e.clientX+","+e.clientY}</script>'),
    "/tall": ("Tall", '<div style="height:5000px;background:linear-gradient('
              '#f00,#00f)"></div><script>onscroll=function(){'
              'document.title="Y"+Math.round(scrollY)}</script>'),
    "/popup": ("Opener", '<a href="/second" target="_blank" style="display:'
               'block;height:150px;background:#0c0">pop</a>'),
    "/dialog": ("Dialog", '<script>alert("hi");document.title=confirm('
                '"sure?")?"Yes":"No"</script>'),
    "/private": ("Private", '<a href="http://localhost:{port}/secret" style="'
                 'display:block;height:150px;background:#00c">x</a>'
                 '<img src="http://localhost:{port}/secret-img">'
                 '<iframe src="http://localhost:{port}/secret-frame">'
                 '</iframe><script>fetch("http://localhost:{port}/'
                 'secret-fetch").catch(function(){})</script>'),
}


class _SiteHandler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        self.server.hits.append(self.path)
        u = urllib.parse.urlsplit(self.path)
        q = urllib.parse.parse_qs(u.query)
        if u.path in ("/result", "/search"):
            title = ("Result " if u.path == "/result" else "Search ") + \
                q.get("q", [""])[0]
            body = SITE_PAGE % (html.escape(title), "<p>done</p>")
        elif u.path in SITE_PAGES:
            title, content = SITE_PAGES[u.path]
            body = SITE_PAGE % (title, content.replace(
                "{port}", str(self.server.server_address[1])))
        else:
            self.send_response(404)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        data = body.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


@unittest.skipUnless(relay.find_chrome(), "no Chrome/Chromium found")
class TestBrowserIntegration(RelayTestBase):
    """Drives a real headless Chromium through the /web endpoints.  Pages
    come from a local test server; web_allow_private lets the browser
    reach 127.0.0.1 for these tests only."""

    def setUp(self):
        self.site = http.server.ThreadingHTTPServer(("127.0.0.1", 0),
                                                   _SiteHandler)
        self.site.hits = []
        self.site_port = self.site.server_address[1]
        threading.Thread(target=self.site.serve_forever, daemon=True).start()
        self.addCleanup(self.site.server_close)
        self.addCleanup(self.site.shutdown)
        super().setUp()
        self.web = self.srv.relay.web
        self.seq = -1
        status, lines = self.text("POST", "/web/unlock",
                                  body=self.srv.relay.cfg.get("web_pin")
                                  .encode())
        self.assertEqual(lines[0], "OK")

    def extra_config(self):
        return {"web_enabled": True, "web_allow_private": ["127.0.0.1"],
                "web_home": "",
                "browser_profile": os.path.join(self.tmp.name, "profile"),
                "search_url": "http://127.0.0.1:%d/search?q={q}"
                % self.site_port}

    def url(self, path):
        return "http://127.0.0.1:%d%s" % (self.site_port, path)

    def wreq(self, method, path, body=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=60)
        conn.request(method, path, body=body, headers={"X-AE-Key": KEY})
        r = conn.getresponse()
        data = r.read()
        conn.close()
        headers = dict((k.lower(), v) for k, v in r.getheaders())
        self.assertEqual(int(headers.get("content-length", -1)), len(data))
        return r.status, headers, data

    def ok(self, method, path, body=b""):
        status, headers, data = self.wreq(method, path, body)
        self.assertEqual((status, data.split(b"\n")[0]), (200, b"OK"),
                         (path, data))
        return data.decode("ascii").split("\n")

    def open(self, path):
        lines = self.ok("POST", "/web/open", self.url(path).encode())
        self.assertEqual(lines[1], self.url(path))

    def frame(self, title=None, timeout=20, pred=None):
        """Next frames until X-AE-Title matches; returns (headers, jpeg)."""
        deadline = time.time() + timeout
        last = None
        while time.time() < deadline:
            status, headers, data = self.wreq(
                "GET", "/web/frame?since=%d" % self.seq)
            if status == 204:
                self.assertEqual(data, b"")
                continue
            self.assertEqual(status, 200, data[:80])
            self.assertEqual(headers["content-type"], "image/jpeg")
            seq = int(headers["x-ae-seq"])
            self.assertNotEqual(seq, self.seq)
            self.seq = seq
            last = headers["x-ae-title"]
            if (title is None or last == title) and \
                    (pred is None or pred(headers)):
                return headers, data
        self.fail("no frame titled %r (last %r)" % (title, last))

    def check_jpeg(self, data):
        w, h, sof = relay.jpeg_info(data)
        self.assertLessEqual((w, h), (480, 272))
        self.assertLessEqual(h, 272)
        self.assertEqual(sof, 0xC0)                       # baseline JPEG
        Image = relay._pil_image()
        if Image is not None:
            img = Image.open(io.BytesIO(data))
            img.load()
            self.assertEqual(img.format, "JPEG")
            self.assertLessEqual(img.size[0], 480)
            self.assertLessEqual(img.size[1], 272)
        return w, h

    def test_open_click_type_submit(self):
        self.open("/link")
        headers, data = self.frame("Start")
        self.assertEqual(self.check_jpeg(data), (480, 272))
        self.assertEqual(headers["x-ae-url"], self.url("/link"))
        # nothing new on a still page: 204 with the current seq
        for _ in range(3):
            t = time.time()
            status, h, body = self.wreq("GET",
                                        "/web/frame?since=%d" % self.seq)
            if status == 204:
                break
            self.seq = int(h["x-ae-seq"])
        self.assertEqual((status, body), (204, b""))
        self.assertEqual(h["x-ae-seq"], str(self.seq))
        self.assertGreater(time.time() - t, 1.0)          # it long-polled
        self.ok("POST", "/web/click?x=100&y=40")          # tap the link
        headers, data = self.frame("Second")
        self.assertEqual(headers["x-ae-url"], self.url("/second"))
        self.open("/button")
        self.frame("Button")
        self.ok("POST", "/web/click?x=240&y=60")
        self.frame("Clicked")
        self.open("/form")
        self.frame("Form")
        self.ok("POST", "/web/click?x=100&y=30")          # focus the input
        self.ok("POST", "/web/type", "hello w\u00f6rld".encode("utf-8"))
        self.ok("POST", "/web/key?k=Enter")
        headers, _ = self.frame("Result hello world")
        self.assertEqual(headers["x-ae-url"], self.url(
            "/result?q=hello+w%C3%B6rld"))
        lines = self.ok("GET", "/web/state")
        self.assertEqual(lines[1:5], ["locked=0", "url=" + self.url(
            "/result?q=hello+w%C3%B6rld"), "title=Result hello world",
            "mode=mobile"])
        self.ok("POST", "/web/back")
        self.frame("Form")
        self.ok("POST", "/web/forward")
        self.frame("Result hello world")
        loads = self.site.hits.count("/result?q=hello+w%C3%B6rld")
        self.ok("POST", "/web/reload")
        deadline = time.time() + 10
        while self.site.hits.count("/result?q=hello+w%C3%B6rld") == loads \
                and time.time() < deadline:
            time.sleep(0.1)
        self.assertGreater(self.site.hits.count(
            "/result?q=hello+w%C3%B6rld"), loads)

    def test_keys_scroll_search(self):
        self.open("/keys")
        self.frame("Keys")
        self.ok("POST", "/web/click?x=100&y=30")
        self.ok("POST", "/web/type", b"hello")
        self.frame("V:hello")
        self.ok("POST", "/web/key?k=Backspace")
        self.frame("V:hell")
        self.ok("POST", "/web/key?k=Tab")
        self.frame("Focus J")
        for k in ("Escape", "Up", "Down", "Left", "Right", "PageUp",
                  "PageDown"):
            self.ok("POST", "/web/key?k=" + k)
        self.open("/tall")
        self.frame("Tall")
        self.ok("POST", "/web/scroll?dy=300")
        self.frame("Y300")
        self.ok("POST", "/web/scroll?dy=-100")
        self.frame("Y200")
        lines = self.ok("POST", "/web/open", b"psp homebrew")
        self.assertEqual(lines[1], self.url("/search?q=psp+homebrew"))
        self.frame("Search psp homebrew")

    def test_modes_and_click_mapping(self):
        self.open("/ua")
        self.frame("480,272,M,1")                 # mobile layout and UA
        self.ok("POST", "/web/mode?m=desktop")
        headers, data = self.frame("960,544,D,0")
        self.assertEqual(self.check_jpeg(data), (480, 272))   # downscaled
        self.assertEqual(self.ok("GET", "/web/state")[4], "mode=desktop")
        self.open("/target")
        self.frame("Target")
        # frame pixel (375, 200) is CSS (751, 401) at 960x544: the button
        self.ok("POST", "/web/click?x=375&y=200")
        self.frame("Hit")
        self.ok("POST", "/web/mode?m=mobile")
        self.frame("Target")
        self.ok("POST", "/web/click?x=375&y=200")  # 1:1 now: misses it
        headers, _ = self.frame(pred=lambda h: h["x-ae-title"].startswith(
            "Miss "))
        x, y = map(float, headers["x-ae-title"][5:].split(","))
        self.assertLessEqual(abs(x - 375.5), 1)
        self.assertLessEqual(abs(y - 200.5), 1)

    def test_popup_then_back_and_dialogs(self):
        self.open("/dialog")
        self.frame("No")             # alert accepted, confirm cancelled
        self.open("/popup")
        self.frame("Opener")
        self.ok("POST", "/web/click?x=100&y=40")
        headers, _ = self.frame("Second")
        self.assertEqual(headers["x-ae-url"], self.url("/second"))
        self.assertEqual(len(self.web.pages), 2)
        self.ok("POST", "/web/back")              # closes the popup
        self.frame("Opener")
        deadline = time.time() + 10
        while len(self.web.pages) != 1 and time.time() < deadline:
            time.sleep(0.1)
        self.assertEqual(len(self.web.pages), 1)

    def test_lock_and_unlock(self):
        self.open("/link")
        self.frame("Start")
        self.srv.relay.cfg.data["web_idle_lock_min"] = 0.5 / 60
        time.sleep(0.7)
        for method, path in (("GET", "/web/frame?since=0"),
                             ("POST", "/web/click?x=1&y=1")):
            status, headers, data = self.wreq(method, path, b"")
            self.assertEqual((status, data), (423, b"ERR locked\n"))
        lines = self.ok("GET", "/web/state")
        self.assertEqual(lines[1:4], ["locked=1", "url=", "title="])
        status, headers, data = self.wreq("POST", "/web/unlock", b"999999"
                                          if self.srv.relay.cfg.get(
                                              "web_pin") != "999999"
                                          else b"111111")
        self.assertEqual((status, data), (403, b"ERR bad pin\n"))
        self.ok("POST", "/web/unlock",
                self.srv.relay.cfg.get("web_pin").encode())
        self.srv.relay.cfg.data["web_idle_lock_min"] = 10
        self.seq = -1                       # the picture has not changed
        headers, data = self.frame("Start")
        self.check_jpeg(data)

    def test_private_hosts_blocked(self):
        port = self.site_port
        for target, msg in (
                ("http://localhost:%d/secret" % port,
                 b"ERR blocked: private or local address"),
                ("http://10.0.0.1/", b"ERR blocked: private or local address"),
                ("http://[::1]:%d/" % port,
                 b"ERR blocked: private or local address"),
                ("chrome://settings", b"ERR blocked: chrome: urls are not "
                 b"allowed"),
                ("file:///etc/passwd", b"ERR blocked: file: urls are not "
                 b"allowed"),
                ("view-source:" + self.url("/link"),
                 b"ERR blocked: view-source: urls are not allowed")):
            status, headers, data = self.wreq("POST", "/web/open",
                                              target.encode())
            self.assertEqual((status, data.rstrip(b"\n")), (403, msg),
                             target)
        # in-page: link, image, iframe and fetch to a host that is not
        # allow-listed (localhost) never reach the server
        self.open("/private")
        self.frame("Private")
        devtools = self.web.port
        self.assertTrue(devtools)
        for p in (devtools, self.port):          # even though 127.0.0.1 is
            status, headers, data = self.wreq(   # allowed: relay's ports
                "POST", "/web/open", ("http://127.0.0.1:%d/json/version"
                                      % p).encode())
            self.assertEqual((status, data),
                             (403, b"ERR blocked: port used by the relay\n"))
        self.ok("POST", "/web/click?x=100&y=40")
        time.sleep(2)
        self.assertEqual([h for h in self.site.hits if "secret" in h], [])
        # without the allow-list entry the test server itself is off limits
        self.srv.relay.cfg.data["web_allow_private"] = []
        self.web.guard.cache.clear()
        status, headers, data = self.wreq("POST", "/web/open",
                                          self.url("/second").encode())
        self.assertEqual((status, data),
                         (403, b"ERR blocked: private or local address\n"))
        self.assertNotIn("/second", self.site.hits)
        with open(os.path.join(self.tmp.name, "logs", "web.log")) as f:
            log = f.read()
        self.assertIn("blocked http localhost", log)
        self.assertIn("nav http 127.0.0.1", log)
        for secret in ("/private", "/secret", "json", "view-source:http"):
            self.assertNotIn(secret, log)

    def test_browser_login_refused_while_running(self):
        self.open("/link")
        self.frame("Start")
        self.assertEqual(relay.profile_in_use(
            relay.browser_profile_dir(self.srv.relay.cfg)), "relay")
        out = io.StringIO()
        with contextlib.redirect_stdout(out), \
                mock.patch.object(relay.subprocess, "Popen") as popen:
            rc = relay.browser_login(self.srv.relay.cfg)
        self.assertEqual(rc, 1)
        self.assertIn("headless browser is running", out.getvalue())
        popen.assert_not_called()

    def test_fresh_browser_opens_home_page(self):
        self.assertIsNone(self.web.proc)          # not started by the PIN
        self.srv.relay.cfg.data["web_home"] = self.url("/second")
        self.frame("Second")
        self.assertIn("url=" + self.url("/second"),
                      self.ok("GET", "/web/state"))

    def test_restart_after_crash_and_idle_stop(self):
        self.open("/second")
        self.frame("Second")
        old = self.web.proc
        if os.name == "nt":
            old.kill()
        else:
            os.killpg(old.pid, signal.SIGKILL)
        old.wait(10)
        headers, _ = self.frame("Second")         # restarted, same page
        self.assertIsNot(self.web.proc, old)
        self.assertIsNotNone(old.poll())
        self.srv.relay.cfg.data["web_idle_stop_min"] = 0.2 / 60
        time.sleep(0.4)
        self.web.reap()
        self.assertIsNone(self.web.proc)
        self.assertEqual(relay.profile_in_use(
            relay.browser_profile_dir(self.srv.relay.cfg)), "")
        self.srv.relay.cfg.data["web_idle_stop_min"] = 20
        self.frame("Second")                      # transparently back
        with open(os.path.join(self.tmp.name, "logs", "web.log")) as f:
            log = f.read()
        self.assertTrue("browser restart after crash" in log or
                        "browser crashed" in log, log)
        self.assertIn("browser stop idle", log)


if __name__ == "__main__":
    unittest.main()
