#!/usr/bin/env python3
"""Tests of the protected live link (novid_live.py and its hooks in relay.py).
A small client here talks exactly like live.c in the PSP app.

    python3 test_novid_live.py            everything (needs Chromium, ffmpeg)
"""
import contextlib
import ctypes
import http.client
import http.server
import io
import json
import os
import re
import shutil
import socket
import ssl
import struct
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
import zipfile
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import novid_patch                                              # noqa: E402
import novid_screen                                             # noqa: E402
import relay                                                    # noqa: E402
import test_relay as base                                       # noqa: E402

live = relay.live
KEY = base.KEY


def psk_client(identity, key):
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.check_hostname, ctx.verify_mode = False, ssl.CERT_NONE
    ctx.maximum_version = ssl.TLSVersion.TLSv1_2
    ctx.set_ciphers("PSK-CHACHA20-POLY1305")
    ctx.set_psk_client_callback(lambda hint: (identity, key))
    return ctx


class Psp:
    """The PSP's end of the link."""

    def __init__(self, port, identity=None, key=None, source="127.0.0.1"):
        import hashlib
        if identity is None:
            identity, key = "pair", hashlib.pbkdf2_hmac(
                "sha256", KEY.encode(), live.PAIR_SALT, live.PAIR_ROUNDS)
        raw = socket.create_connection(("127.0.0.1", port), 10, (source, 0))
        self.sock = psk_client(identity, key).wrap_socket(raw)
        self.sock.settimeout(10)
        self.data = b""
        self.pictures, self.stills, self.sounds = [], 0, []
        self.state, self.said, self.bye = {}, [], None
        self.part = b""
        self.ack, self.alive = True, 0
        self.patches, self.shown, self.number = [], None, 0
        self.asked = 0                     # how often it wanted a whole one

    def request(self, method, path, body=b"", app=""):
        self.sock.sendall(("%s %s HTTP/1.0\r\n%sContent-Length: %d\r\n\r\n" % (
            method, path, "X-AE-App: %s\r\n" % app if app else "",
            len(body))).encode() + body)

    def ask(self, method, path, body=b"", app=""):
        """One plain request: (status, body)."""
        self.request(method, path, body, app)
        got = b""
        while True:
            try:
                more = self.sock.recv(65536)
            except ssl.SSLEOFError:
                more = b""
            if not more:
                break
            got += more
        self.sock.close()
        head, _, rest = got.partition(b"\r\n\r\n")
        return int(head.split()[1]), rest

    def live(self, query, **more):
        self.request("GET", "/live?" + query, **more)
        while b"\r\n\r\n" not in self.data:
            more = self.sock.recv(65536)
            if not more:
                raise EOFError(self.data)
            self.data += more
        head, _, self.data = self.data.partition(b"\r\n\r\n")
        self.status = int(head.split()[1])
        self.head = head
        return self.status

    def send(self, kind, body=b"", flags=0, number=0):
        self.sock.sendall(live.REC.pack(kind, flags, number, len(body)) + body)

    def do(self, command):
        self.send(live.DO, command.encode())

    def point(self, x, y, buttons):
        self.send(live.POINT, struct.pack("<hhB", int(x * 16), int(y * 16),
                                          buttons))

    def tap(self, x, y, button=1):
        self.point(x, y, button)
        self.point(x, y, 0)

    def step(self, seconds):
        """Reads for a while; False once the connection is over."""
        end = time.monotonic() + seconds
        while True:
            while len(self.data) >= live.REC.size:
                kind, flags, number, size = live.REC.unpack_from(self.data)
                if len(self.data) < live.REC.size + size:
                    break
                body = self.data[live.REC.size:live.REC.size + size]
                self.data = self.data[live.REC.size + size:]
                self.take(kind, flags, number, body)
            left = end - time.monotonic()
            if left <= 0:
                return True
            self.sock.settimeout(left)
            try:
                more = self.sock.recv(65536)
            except (TimeoutError, socket.timeout):
                return True
            except (ssl.SSLError, OSError):
                more = b""
            finally:
                self.sock.settimeout(10)
            if not more:
                return False
            self.data += more

    def take(self, kind, flags, number, body):
        if kind == live.PICTURE:
            self.part += body
            if flags & live.MORE:
                return
            self.pictures.append((time.monotonic(), self.part))
            self.stills += flags & 1
            self.part = b""
            self.shown, self.number = None, number
            if self.ack:
                self.send(live.GOT, number=number)
        elif kind == live.PATCH:
            self.part += body
            if flags & live.MORE:
                return
            patch, self.part = self.part, b""
            self.patches.append((time.monotonic(), patch))
            onto = struct.unpack_from("<H", patch, 132)[0]
            if onto != self.number:        # not onto what is here
                self.asked += 1
                self.send(live.GOT, flags=1, number=number)
                return
            self.shown = novid_patch.put_together(self.image(), patch)
            self.number = number
            if self.ack:
                self.send(live.GOT, number=number)
        elif kind == live.SOUND:
            self.sounds.append((time.monotonic(), body))
        elif kind == live.STATE:
            self.state = dict(line.split("=", 1) for line in
                              body.decode().split("\n") if "=" in line)
        elif kind == live.STILL_THERE:
            self.alive += 1
        elif kind == live.SAY:
            self.said.append((flags, body.decode()))
        elif kind == live.BYE:
            self.bye = body.decode()

    def until(self, test, seconds=20):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            if test():
                return True
            if not self.step(0.1):
                return test()
        return False

    def image(self):
        """What its screen shows now."""
        from PIL import Image
        return self.shown or Image.open(
            io.BytesIO(self.pictures[-1][1])).convert("RGB")

    def close(self):
        self.sock.close()


class LinkTestBase(base.RelayTestBase):
    def setUp(self):
        super().setUp()
        ident, key = self.srv.relay.keys.add("test")
        self.mine = (ident, bytes.fromhex(key))
        self.open_ones = []
        self.addCleanup(lambda: [p.close() for p in self.open_ones])

    def psp(self, *who):
        p = Psp(self.port, *(who or self.mine))
        self.open_ones.append(p)
        return p


class TestDoor(LinkTestBase):
    def test_protected_and_plain(self):
        status, body = self.psp().ask("GET", "/ping")
        self.assertEqual((status, body[:2]), (200, b"OK"))
        status, body = Psp(self.port).ask("GET", "/ping")
        self.assertEqual((status, body[:2]), (200, b"OK"))
        status, *_ = self.req("GET", "/ping")           # the old app
        self.assertEqual(status, 200)

    def test_wrong_keys_and_names(self):
        for who in ((self.mine[0], b"x" * 32), ("psp-00000000", b"x" * 32),
                    ("pair", b"y" * 32), ("", b"z" * 32)):
            with self.assertRaises((ssl.SSLError, OSError)):
                p = Psp(self.port, *who)
                p.ask("GET", "/ping")

    def test_remove_works_at_once(self):
        self.assertEqual(self.psp().ask("GET", "/ping")[0], 200)
        self.assertTrue(self.srv.relay.keys.remove(self.mine[0]))
        with self.assertRaises((ssl.SSLError, OSError)):
            Psp(self.port, *self.mine)

    def test_no_certificate_ciphers(self):
        ctx = ssl.create_default_context()
        ctx.check_hostname, ctx.verify_mode = False, ssl.CERT_NONE
        with self.assertRaises((ssl.SSLError, OSError)):
            with socket.create_connection(("127.0.0.1", self.port), 5) as s:
                ctx.wrap_socket(s)

    def test_silent_and_rubbish_connections(self):
        with socket.create_connection(("127.0.0.1", self.port), 5) as s:
            s.sendall(b"\x16\x03\x01\x00\x05hello")
            s.settimeout(5)
            try:
                s.recv(100)
            except OSError:
                pass
        with socket.create_connection(("127.0.0.1", self.port), 5):
            pass
        self.assertEqual(self.psp().ask("GET", "/ping")[0], 200)

    def test_link_only(self):
        self.srv.relay.cfg.change({"link_only": True})
        self.assertEqual(self.req("GET", "/ping")[0], 200)   # this computer
        with mock.patch.object(relay.Handler, "address_string",
                               lambda s: "x"), \
                mock.patch.object(relay, "ip_in_list", lambda a, b: False), \
                mock.patch.object(relay.socket.socket, "getsockname",
                                  lambda s: ("192.168.1.50", 1),
                                  create=True):
            self.assertEqual(self.req("GET", "/ping")[0], 403)
            self.assertEqual(self.psp().ask("GET", "/ping")[0], 200)

    def test_own_key_needs_no_pin_but_the_pairing_key_does(self):
        self.srv.relay.cfg.change({"web_enabled": True})
        with mock.patch.object(relay.Handler, "_pin_popup",
                               lambda *a, **k: None):
            got = self.psp().ask("GET", "/web/state")[1].decode()
            self.assertIn("locked=0", got)
            got = self.psp().ask("GET", "/web/state?pin=1")[1].decode()
            self.assertIn("locked=1", got)
            got = Psp(self.port).ask("GET", "/web/state")[1].decode()
            self.assertIn("locked=1", got)
            status, body = self.psp().ask("GET", "/live?src=icloud")
            self.assertEqual(status, 423, body)

    def test_live_needs_the_link(self):
        self.assertEqual(self.req("GET", "/live?src=web")[0], 403)
        self.assertEqual(self.psp().ask("GET", "/live?src=nothing")[0], 404)


class Still(live.Source):
    """A test picture that can move."""

    def __init__(self, blur=0):
        from PIL import Image, ImageFilter
        import random
        r = random.Random(1)
        noise = bytes(r.randrange(256) for _ in range(120 * 68 * 3))
        self.base = Image.frombytes("RGB", (120, 68), noise).resize(
            (480, 272), Image.Resampling.BICUBIC).filter(
                ImageFilter.GaussianBlur(blur))
        self.moving, self.n, self.sent = True, 0, False
        self.did = []

    def picture(self, seconds):
        from PIL import ImageChops
        if not self.moving:
            time.sleep(seconds)
            return None
        time.sleep(0.02)
        self.n += 5
        return ImageChops.offset(self.base, self.n, 0)

    def state(self):
        return {"kind": "test", "n": len(self.did)}

    def point(self, x, y, buttons):
        self.did.append(("point", x, y, buttons))

    def scroll(self, dx, dy):
        self.did.append(("scroll", dx, dy))

    def key(self, name, how):
        self.did.append(("key", name, how))

    def text(self, text):
        self.did.append(("text", text))

    def do(self, command):
        if command == "bad":
            raise relay.RelayError("not today", 400)
        if command == "slow":
            time.sleep(1.5)
        if command == "end":
            raise live.Closed("the end")
        self.did.append(("do", command))
        return "done " + command


class Beep:
    """Sound blocks at the right pace."""
    rate = 22050

    def __init__(self):
        self.over = False

    def blocks(self):
        n, zero = 0, time.monotonic()
        while not self.over:
            due = zero + n * 512 / 22050
            wait = due - time.monotonic()
            if wait > 0:
                time.sleep(wait)
            n += 1
            yield struct.pack("<I", n) + b"s" * 520

    def close(self):
        self.over = True


class TestView(LinkTestBase):
    def start(self, source, sound=None, patch_mode=False, hint=""):
        p = self.psp()
        got = {}

        def ep(handler, q):
            handler.send_response(200)
            handler.end_headers()
            view = live.LiveView(live.Pipe(handler.connection), source, sound)
            if patch_mode:
                view.take_patches()
            view.hint = hint
            got["view"] = view
            view.run()
        patch = mock.patch.dict(relay.ROUTES, {("GET", "/live"): ep})
        patch.start()
        self.addCleanup(patch.stop)
        self.assertEqual(p.live("src=x"), 200)
        self.assertTrue(p.until(lambda: p.pictures))
        return p, got["view"]

    def test_the_hint_comes_again_when_somebody_comes_back(self):
        """A new version is there: it is said at the start, and again to
        whoever presses something after a long while."""
        with mock.patch.object(live, "AWAY", 1.0):
            p, view = self.start(Still(), hint="Version 9.9 is ready")
            view.began -= 20                    # the start is long over
            told = lambda: sum("9.9" in text for _, text in p.said)
            self.assertTrue(p.until(lambda: told() == 3))
            p.do("note nobody pressed anything")
            p.step(1.6)
            p.do("note still nobody")
            p.step(0.8)
            self.assertEqual(told(), 3)
            p.send(live.KEY, b"Right", 2)
            self.assertTrue(p.until(lambda: told() == 4))
            p.send(live.KEY, b"Right", 2)       # goes on pressing: no more,
            p.step(0.9)                         # but two reminders later
            self.assertEqual(told(), 4)
            view.began -= 20
            self.assertTrue(p.until(lambda: told() == 6))
            view.hint = ""                      # the newest version: silence
            p.step(1.2)
            p.send(live.KEY, b"Right", 2)
            p.step(0.9)
            self.assertEqual(told(), 6)

    def test_a_slow_start_is_not_silence(self):
        """Windows looks a big program through before its first start: the
        first film of the day took 25 s.  The PSP hangs up after 9 s without
        a word, and the server must not take the wait for the PSP's."""
        source, seen = Still(), []

        def slow():
            time.sleep(1.2)
            seen[0].last_in -= 25                  # as if it had been 25 s
        source.open, source.slow = slow, "One moment"
        make = live.LiveView.__init__

        def init(view, *a, **k):
            make(view, *a, **k)
            seen.append(view)
        with mock.patch.object(live, "PATIENCE", 0.2), \
                mock.patch.object(live.LiveView, "__init__", init):
            p, view = self.start(source)
        self.assertGreater(p.alive, 3)
        self.assertEqual(p.said, [(0, "One moment")])
        self.assertTrue(p.until(lambda: len(p.pictures) > 10, 5), view.err)

    def test_who_leaves_while_it_opens(self):
        """The source hears it at once, and nothing of it stays behind."""
        source, seen, gone = Still(), [], threading.Event()

        def slow():
            seen.append("opens")
            seen.append(gone.wait(20))
            raise OSError("it was cut off")
        source.open, source.leave = slow, gone.set
        source.close = lambda: seen.append("closed")
        log, views = [], []

        def ep(handler, q):
            handler.send_response(200)
            handler.end_headers()
            views.append(live.LiveView(live.Pipe(handler.connection), source,
                                       None, log.append))
            views[0].run()
        with mock.patch.dict(relay.ROUTES, {("GET", "/live"): ep}), \
                mock.patch.object(live, "PATIENCE", 60):   # it only listens
            p = self.psp()
            self.assertEqual(p.live("src=x"), 200)
            p.point(3, 3, 1)               # is kept until it is open
            p.step(0.5)
            p.close()
            self.assertTrue(views[0].ended.wait(5))
        self.assertEqual(seen, ["opens", True, "closed"])
        self.assertIn("the PSP left", log[-1])

    def test_what_was_never_opened_is_not_closed(self):
        """Else it would take away what another view has opened."""
        source, seen = Still(), []
        source.open = lambda: seen.append("open")
        source.close = lambda: seen.append("close")
        view = live.LiveView(mock.Mock(), source)
        view.stop("opened again")
        view.run()
        self.assertEqual(seen, [])
        self.assertTrue(view.ended.is_set())

    def test_the_wait_for_the_last_view_is_not_silent_either(self):
        """A device opens something else, and the first needs its time to
        end.  Both together must not be 9 s without a word."""
        old, new = Still(), Still()
        old.close = lambda: time.sleep(3)
        sources = [old, new]

        def ep(handler, q):
            handler.send_response(200)
            handler.end_headers()
            handler.server.relay.show(handler.seat, handler.connection,
                                      sources.pop(0), 0, handler.who, "x")
        with mock.patch.dict(relay.ROUTES, {("GET", "/live"): ep}), \
                mock.patch.object(live, "PATIENCE", 0.2):
            p, q = self.psp(), self.psp()
            p.live("src=x")
            self.assertTrue(p.until(lambda: p.pictures))
            q.live("src=x")
            self.assertTrue(q.until(lambda: q.alive > 3, 2.5))
            self.assertFalse(q.pictures)           # one after the other
            self.assertTrue(q.until(lambda: q.pictures, 5))
            q.close()

    def test_a_picture_that_goes_wrong_does_not_end_the_view(self):
        source, log = Still(), []
        p, view = self.start(source)
        view.log = log.append
        good, source.picture = source.picture, mock.Mock(
            side_effect=ValueError("box can't be empty"))
        p.step(1.5)
        self.assertIsNone(p.bye)
        self.assertFalse(view.done.is_set())
        self.assertEqual(len([t for t in log if "went wrong" in t]), 1, log)
        self.assertIn("ValueError box can't be empty", log[0])
        source.picture, n = good, len(p.pictures)
        source.n = 5                                # something changes
        self.assertTrue(p.until(lambda: len(p.pictures) > n, 3))

    def test_nothing_but_wrong_pictures_lets_the_psp_begin_anew(self):
        """No last words then: the app comes back by itself when the line
        breaks, but waits for a button after a goodbye."""
        with mock.patch.object(live, "WRONG", 1.0):
            source = Still()
            p, view = self.start(source)
            source.picture = mock.Mock(side_effect=ValueError("no"))
            start = time.monotonic()
            while p.step(0.2) and time.monotonic() - start < 8:
                pass
            self.assertLess(time.monotonic() - start, 4)
            self.assertIsNone(p.bye)
            self.assertIn("ValueError", view.err)

    def test_pictures_sound_and_buttons_together(self):
        source, sound = Still(), Beep()
        p, view = self.start(source, sound)
        p.pictures, p.sounds = [], []
        began = time.monotonic()
        for i in range(30):
            p.point(i * 10, 50.5, 1)
            p.step(0.1)
        p.send(live.SCROLL, struct.pack("<hh", 0, 40))
        p.send(live.SCROLL, struct.pack("<hh", 0, -10))
        p.send(live.KEY, b"Control+c", 2)
        p.send(live.TEXT, "h\u00e9llo".encode())
        p.do("something")
        p.do("bad")
        p.do("slow")
        p.step(1.0)
        during = len([t for t, _ in p.pictures
                      if t > time.monotonic() - 0.8])
        self.assertGreater(during, 8, "a slow button stops the picture")
        p.until(lambda: len(p.said) >= 3)
        took = time.monotonic() - began
        self.assertGreater(len(p.pictures) / took, 12)
        for _, jpeg in p.pictures:
            w, h, nc, sof = 480, 272, 3, jpeg.index(b"\xff\xc0")
            self.assertEqual(jpeg[sof + 5:sof + 9], struct.pack(">HH", h, w))
        want = took * 22050 / 512
        self.assertGreater(len(p.sounds), want * 0.9)
        order = [struct.unpack("<I", s[:4])[0] for _, s in p.sounds]
        self.assertEqual(order, sorted(order))
        gaps = [b[0] - a[0] for a, b in zip(p.sounds, p.sounds[1:])]
        self.assertLess(max(gaps), 0.25)
        self.assertEqual(sum(d[2] for d in source.did if d[0] == "scroll"), 30)
        self.assertIn(("key", "Control+c", 2), source.did)
        self.assertIn(("text", "h\u00e9llo"), source.did)
        self.assertIn(("point", 290.0, 50.5, 1), source.did)
        self.assertIn((0, "done something"), p.said)
        self.assertIn((1, "not today"), p.said)
        p.do("end")
        p.until(lambda: p.bye is not None)
        self.assertEqual(p.bye, "the end")
        self.assertTrue(view.ended.wait(5))
        self.assertTrue(sound.over)

    def test_the_last_words_arrive(self):
        """Also when the PSP still says something that nobody reads now."""
        p, view = self.start(Still())
        p.until(lambda: p.pictures)
        p.do("end")
        self.assertTrue(view.done.wait(5))
        for i in range(50):
            p.point(i, i, 0)
        self.assertTrue(p.until(lambda: p.bye is not None, 5))
        self.assertEqual(p.bye, "the end")
        self.assertEqual(p.sock.recv(1), b"")      # an end, not a reset

    def test_still_picture_gets_sharp(self):
        source = Still()
        p, view = self.start(source)
        p.step(0.5)
        source.moving = False
        self.assertTrue(p.until(lambda: p.stills == 1, 5))
        n = len(p.pictures)
        p.step(1.0)
        self.assertEqual(len(p.pictures), n)

    def test_slow_psp_gets_fewer_and_smaller_pictures(self):
        source = Still(3)
        p, view = self.start(source)
        p.ack = False
        p.step(0.3)
        n = len(p.pictures)
        p.step(1.0)
        self.assertLessEqual(len(p.pictures) - n, 0)      # waits for a GOT
        # as if the Wi-Fi took 100 KB a second; every picture is answered
        # with its own number, as the app does it
        p.pictures, arrived, take = [], [], p.take

        def keep(kind, flags, number, body):
            take(kind, flags, number, body)
            if kind == live.PICTURE and not flags & live.MORE:
                arrived.append((number, len(p.pictures[-1][1])))
        p.take = keep
        end = time.monotonic() + 7
        p.send(live.GOT, number=view.number)
        while time.monotonic() < end:
            p.step(0.005)
            while arrived:
                number, size = arrived.pop(0)
                time.sleep(size / 100e3)
                p.send(live.GOT, number=number)
        # it measured the Wi-Fi and went down to the smallest pictures it makes
        self.assertLess(view.pace.rate, 130e3)
        self.assertEqual(view.pace.q, live.MIN_Q)
        self.assertGreater(len(p.pictures) / 7, 7)

    def follow(self, p, sheet, seconds=2.0):
        """What the PSP shows becomes what the page shows, as good as a JPEG
        of small letters can be."""
        def like():
            if sheet.seen != sheet.news:
                return False
            mean, worst = far(p.image(), sheet.now)
            return mean < 3 and worst < 13
        self.assertTrue(p.until(like, seconds),
                        sheet.now and far(p.image(), sheet.now))

    def test_only_what_changed(self):
        sheet = Sheet()
        p, view = self.start(sheet, patch_mode=True)
        self.assertEqual(sheet.exacts, 1)
        self.follow(p, sheet)              # got sharp without a second one
        self.assertEqual(len(p.pictures), 1)
        n = len(p.patches)
        for i in range(40):                # somebody types
            sheet.words = "a line that grows and grows"[:i]
            sheet.news += 1
            p.step(0.04)
        self.follow(p, sheet)
        self.assertEqual(len(p.pictures), 1)
        typed = [len(d) for _, d in p.patches[n:]]
        self.assertGreater(len(typed), 20)
        self.assertLess(sum(typed) / len(typed), 6000)
        n, began = len(p.patches), time.monotonic()
        for i in range(90):                # the page moves up
            sheet.top_line += 7
            sheet.news += 1
            p.step(0.03)
        took = time.monotonic() - began
        moved = [len(d) for _, d in p.patches[n:]]
        self.follow(p, sheet)
        print("\n%.0f bytes while typing, %.0f while it scrolls, "
              "%.1f a second" % (sum(typed) / len(typed),
                                 sum(moved) / len(moved),
                                 len(moved) / took))
        self.assertEqual(len(p.pictures), 1)
        self.assertGreater(len(moved) / took, 20)
        self.assertTrue(p.until(lambda: not view.patches.poor(), 3))
        self.assertTrue(p.until(lambda: len(p.pictures) == 2, 3))
        self.follow(p, sheet)              # one whole, good one at the end
        n = len(p.patches)
        p.step(3.0)                        # then rest costs nothing
        self.assertEqual((len(p.pictures), len(p.patches)), (2, n))
        self.assertGreaterEqual(p.alive, 1)
        self.assertEqual(p.asked, 0)

    def test_from_whole_pictures_to_patches(self):
        """the app says "patch 1" as soon as it can"""
        sheet = Sheet()
        p, view = self.start(sheet)
        sheet.news += 1
        p.step(0.3)
        self.assertEqual(p.patches, [])
        p.do("patch 1")
        p.do("patch 1")
        self.assertTrue(p.until(lambda: view.patches is not None, 2))
        self.assertEqual(sheet.exacts, 1)
        n = len(p.pictures)
        for i in range(20):
            sheet.words = "w" * i
            sheet.news += 1
            p.step(0.04)
        self.follow(p, sheet)
        self.assertEqual(len(p.pictures), n)
        self.assertGreater(len(p.patches), 10)
        self.assertEqual(p.said, [])

    def test_a_lost_picture(self):
        """a patch that does not fit: a whole picture comes, only one"""
        sheet = Sheet()
        p, view = self.start(sheet, patch_mode=True)
        self.follow(p, sheet)
        p.step(0.3)
        p.number = 999
        for i in range(12):
            sheet.words = "v" * (i + 1)
            sheet.news += 1
            p.step(0.05)
        self.follow(p, sheet)
        self.assertGreaterEqual(p.asked, 1)
        self.assertEqual(len(p.pictures), 2)

    def test_everything_moves(self):
        """a film over the whole screen: whole pictures, small enough"""
        source = Still(3)
        p, view = self.start(source, patch_mode=True)
        view.pace.rate = 200e3
        p.pictures, began = [], time.monotonic()
        p.step(3)
        rate = len(p.pictures) / (time.monotonic() - began)
        sizes = [len(d) for _, d in p.pictures[5:]]
        print("\n%.1f whole ones a second, %.0f bytes" % (
            rate, sum(sizes) / len(sizes)))
        self.assertGreater(rate, 20)
        self.assertEqual(p.stills, 0)
        source.moving = False
        want = source.picture(0) or None
        self.assertIsNone(want)
        n = len(p.patches)
        self.assertTrue(p.until(lambda: not view.patches.poor(), 4))
        self.assertGreater(len(p.patches), n)

    def test_leaving(self):
        source, sound = Still(), Beep()
        p, view = self.start(source, sound)
        p.close()
        self.assertTrue(view.ended.wait(6))
        self.assertTrue(sound.over)

    def test_rubbish_ends_the_view(self):
        p, view = self.start(Still())
        p.sock.sendall(live.REC.pack(live.TEXT, 0, 0, 1 << 30))
        self.assertTrue(view.ended.wait(6))


PAGE = b"""<!doctype html><title>Little shop</title><meta name=viewport
content="width=device-width"><style>body{margin:0;font:20px sans-serif}
#a{position:absolute;left:0;top:0;width:200px;height:80px;background:#f00}
#b{position:absolute;left:0;top:90px;width:200px;height:30px}
canvas{position:absolute;left:210px;top:0;background:#00f}
#long{position:absolute;top:600px}</style>
<div id=a></div><input id=b><canvas id=c width=200 height=120></canvas>
<div id=long>far down</div><div style="height:3000px"></div><script>
window.log=[];const say=t=>{log.push(t);document.title=log.slice(-8).join(' ')};
a.onclick=()=>{a.style.background='#0f0';say('click')};
a.oncontextmenu=e=>{say('menu');e.preventDefault()};
a.onmousemove=()=>{if(!log.includes('hover'))say('hover')};
addEventListener('keydown',e=>{if(e.target!==b)say('+'+e.code+(e.repeat?'*':''))});
addEventListener('keyup',e=>{if(e.target!==b)say('-'+e.code)});
b.oninput=()=>say('typed:'+b.value);
c.addEventListener('touchstart',e=>{say('ts');e.preventDefault()});
c.addEventListener('touchmove',e=>{if(!log.includes('tm'))say('tm')});
c.addEventListener('touchend',()=>say('te'));
</script>"""
MOVING = b"""<!doctype html><title>Moving</title><body style="margin:0">
<canvas id=c width=480 height=272></canvas><script>const x=c.getContext('2d');
let n=0;(function f(){n++;x.fillStyle='hsl('+n*3%360+',80%,50%)';
x.fillRect(0,0,480,272);x.fillStyle='#fff';x.fillRect(n*7%480,0,40,272);
requestAnimationFrame(f)})()</script>"""


def far(a, b):
    """How far two pictures are apart: the mean, and the worst block's."""
    from PIL import ImageChops
    d = ImageChops.difference(a, b).convert("L")
    small = d.reduce(16).tobytes()
    return sum(small) / len(small), max(small)


class Sheet(live.Source):
    """A page with text that scrolls, blinks, plays a video in a corner."""

    def __init__(self):
        from PIL import Image, ImageDraw
        import random
        r = random.Random(3)
        self.page = Image.new("RGB", (480, 2720), (250, 250, 245))
        d = ImageDraw.Draw(self.page)
        for y in range(4, 2710, 14):
            d.text((8, y), " ".join(
                "".join(r.choice("abcdefghijklmnoprstuvw") for _ in range(
                    r.randrange(2, 9))) for _ in range(12)), (20, 20, 30))
            if r.random() < 0.1:
                d.rectangle((300, y, 460, y + 12), tuple(
                    r.randrange(256) for _ in range(3)))
        self.top_line, self.words, self.film, self.fade = 0, "", 0, 0
        self.news, self.seen, self.exacts = 1, 0, 0
        self.now = None

    def exact(self):
        super().exact()
        self.exacts += 1

    def paint(self):
        from PIL import Image, ImageDraw
        img = self.page.crop((0, self.top_line, 480, self.top_line + 272))
        d = ImageDraw.Draw(img)
        if self.words:
            d.rectangle((20, 100, 300, 118), (255, 255, 255))
            d.text((24, 103), self.words, (0, 0, 0))
        if self.film:
            img.paste(Image.effect_noise((60, 40), 60).resize(
                (160, 96)).convert("RGB"), (300, 20))
        if self.fade:
            d.rectangle((100, 200, 260, 260), (self.fade, 0, 0))
        return img

    def picture(self, seconds):
        end = time.monotonic() + seconds
        while self.seen == self.news:
            if time.monotonic() > end:
                return None
            time.sleep(0.001)
        self.seen = self.news
        self.now = self.paint()
        return self.now


class TestPatches(unittest.TestCase):
    """novid_patch.py alone."""

    def test_letters_scrolling_and_a_film_in_a_corner(self):
        sheet, p = Sheet(), novid_patch.Patches()
        first = sheet.paint()
        self.assertIsNone(p.pack(first, 12e3, 1))          # nothing there yet
        p.whole(first, 85)
        self.assertEqual(p.pack(sheet.paint(), 12e3, 1), b"")
        shows = first
        sheet.words = "hello"
        patch = p.pack(sheet.paint(), 1e3, 7)
        self.assertEqual(struct.unpack_from("<H", patch, 132)[0], 7)
        self.assertLess(len(patch), 2500)
        self.assertLess(p.new, 40)         # a white field of 280 x 18
        sheet.words = "hello you"
        shows = novid_patch.put_together(shows, p.pack(sheet.paint(), 1e3, 7))
        self.assertLess(p.new, 5)
        shows = novid_patch.put_together(shows, patch)
        self.assertLess(far(shows, sheet.paint())[1], 40)
        for by in (40, 3, -17, 100):
            sheet.top_line += by
            patch = p.pack(sheet.paint(), 8e3, 8)
            shows = novid_patch.put_together(shows, patch)
            self.assertGreater(p.moved, 150, by)
            self.assertEqual(struct.unpack_from("<hh", patch, 128), (0, by))
            self.assertLess(far(shows, sheet.paint())[1], 40, by)
        for _ in range(3):
            sheet.film += 1
            patch = p.pack(sheet.paint(), 9e3, 9)
            shows = novid_patch.put_together(shows, patch)
            self.assertLess(p.new, 140)
        self.assertIsNone(p.pack(Still().picture(0), 9e3, 9))   # all is new

    def test_it_gets_better_while_nothing_moves(self):
        sheet, p = Sheet(), novid_patch.Patches()
        want = sheet.paint()
        low = io.BytesIO()
        want.save(low, "JPEG", quality=22)
        from PIL import Image
        shows = Image.open(low).convert("RGB")
        p.whole(want, 22, low.tell())
        before, n = far(shows, want)[0], 0
        while p.poor():
            patch = p.finer(12e3, 1)
            self.assertLess(len(patch), 26e3)
            shows = novid_patch.put_together(shows, patch)
            n += 1
        self.assertLess(n, 12)
        self.assertLess(far(shows, want)[0], before / 2)
        self.assertEqual(p.finer(12e3, 1), b"")

    def test_a_slow_fade_gets_there(self):
        """each step is too small to be seen; all of them are not"""
        sheet, p = Sheet(), novid_patch.Patches()
        p.whole(sheet.paint(), 85)
        shows, sheet.fade = sheet.paint(), 1
        shows = novid_patch.put_together(shows, p.pack(sheet.paint(), 9e3, 1))
        for i in range(2, 200):
            sheet.fade, sheet.words = i, "x" * (i % 20)
            patch = p.pack(sheet.paint(), 9e3, 1)
            if patch:
                shows = novid_patch.put_together(shows, patch)
            red = shows.getpixel((180, 230))[0]
            self.assertLess(abs(red - i), 9)

    def test_lost(self):
        sheet, p = Sheet(), novid_patch.Patches()
        p.whole(sheet.paint(), 85)
        p.lost()
        self.assertIsNone(p.pack(sheet.paint(), 9e3, 1))
        self.assertFalse(p.poor())
        self.assertEqual(p.finer(9e3, 1), b"")


class Site(http.server.BaseHTTPRequestHandler):
    pages = {"/": (PAGE, "text/html"), "/moving": (MOVING, "text/html")}

    def do_GET(self):
        path = self.path.split("?")[0]
        body, kind = self.pages.get(path, (b"no", "text/plain"))
        part = self.headers.get("Range", "")
        if kind == "video/webm" and part.startswith("bytes="):
            first, _, last = part[6:].partition("-")
            first, whole = int(first), len(body)
            body = body[first:int(last) + 1 if last else whole]
            self.send_response(206)
            self.send_header("Content-Range", "bytes %d-%d/%d" % (
                first, first + len(body) - 1, whole))
        else:
            self.send_response(200)
        self.send_header("Content-Type", kind)
        if kind == "application/zip":
            self.send_header("Content-Disposition",
                             'attachment; filename="My Game.zip"')
        if kind == "video/x-matroska":
            self.send_header("Content-Disposition",
                             'attachment; filename="Old_Film.1950.mkv"')
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        try:
            self.wfile.write(body)
        except OSError:
            pass

    def log_message(self, *a):
        pass


@unittest.skipUnless(relay.find_chrome(), "no Chrome/Chromium found")
class TestWebLive(LinkTestBase):
    """A real Chromium."""

    def setUp(self):
        self.site = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Site)
        threading.Thread(target=self.site.serve_forever, daemon=True).start()
        self.addCleanup(self.site.server_close)
        self.addCleanup(self.site.shutdown)
        super().setUp()

    def extra_config(self):
        return {"web_enabled": True,
                "web_allow_private": ["127.0.0.1", "localhost"],
                "web_home": "about:blank",
                "browser_profile": os.path.join(self.tmp.name, "profile")}

    def url(self, path="/"):
        return "http://127.0.0.1:%d%s" % (self.site.server_address[1], path)

    def view(self, path="/", more=""):
        p = self.psp()
        self.assertEqual(p.live("src=web&url=" + self.url(path) + more), 200,
                         p.data)
        self.assertTrue(p.until(lambda: p.state.get("url") == self.url(path),
                                40), (p.state, p.bye))
        self.assertTrue(p.until(lambda: p.pictures))
        return p

    def titled(self, p, text):
        self.assertTrue(p.until(lambda: text in p.state.get("title", ""), 8),
                        (text, p.state))

    def test_page_pointer_keys_and_text(self):
        p = self.view()
        p.do("mode desktop")
        self.assertTrue(p.until(lambda: p.state["mode"] == "desktop"))
        p.step(1.0)
        # red box at 0..200 x 0..80 css of a 960 x 544 window
        self.assertGreater(p.image().getpixel((40, 20))[0], 200)
        p.point(40, 20, 0)
        self.titled(p, "hover")
        p.tap(40, 20, 2)
        self.titled(p, "menu")
        p.tap(40, 20)
        self.titled(p, "click")
        self.assertTrue(p.until(lambda: p.image().getpixel((40, 20))[1] > 200))
        p.send(live.KEY, b"Up", 1)
        p.send(live.KEY, b"Up", 1)
        p.send(live.KEY, b"Up", 0)
        p.send(live.KEY, b"z", 2)
        p.send(live.KEY, b"Space", 2)
        self.titled(p, "+ArrowUp +ArrowUp* -ArrowUp +KeyZ -KeyZ +Space -Space")
        p.send(live.KEY, b"Home", 2)           # Space scrolled the page down
        p.step(0.8)
        before = p.state["field"]
        p.tap(40, 52)                          # the text field
        self.assertTrue(p.until(lambda: p.state["field"] != before, 5))
        self.assertTrue(p.state["field"].endswith(":1"))
        p.send(live.TEXT, "h\u00e9 you".encode())
        self.assertTrue(p.until(lambda: "typed:" in p.state["title"]))
        # touch: a drag on the canvas
        p.do("mode mobile")
        self.assertTrue(p.until(lambda: p.state["mode"] == "mobile"))
        p.step(0.8)
        p.point(260, 40, 1)
        p.point(280, 60, 1)
        p.point(300, 70, 1)
        p.point(300, 70, 0)
        self.titled(p, "ts tm te")

    def test_words_instead_of_an_empty_page(self):
        p = self.psp()                         # no first page is set
        self.assertEqual(p.live("src=web"), 200, p.data)
        self.titled(p, "Ready")
        self.assertIn("to search", self.srv.relay.web.live_eval(
            "document.body.innerText"))
        self.assertTrue(p.until(lambda: p.pictures))
        self.assertTrue(p.until(
            lambda: sum(p.image().getpixel((5, 5))) < 150, 8))

    def test_it_sleeps_when_nobody_looks(self):
        """A page goes on moving when the PSP has gone, and the computer has
        to work for it.  So it stands still until somebody looks again."""
        page = b"""<body><p id=p>0</p><script>let n = 0
setInterval(() => { p.textContent = ++n }, 20)</script>"""
        for path in ("/count", "/other"):
            Site.pages[path] = (page, "text/html")
            self.addCleanup(Site.pages.pop, path)
        patch = mock.patch.object(relay, "WEB_REST", 0.4)
        patch.start()
        self.addCleanup(patch.stop)
        web, p = self.srv.relay.web, self.view("/count")

        def moves():
            before = web.live_eval("n")
            time.sleep(0.5)
            return web.live_eval("n") - before

        def wait(look):
            end = time.monotonic() + 8
            while not look() and time.monotonic() < end:
                time.sleep(0.05)
            self.assertTrue(look())

        def rest():
            wait(lambda: not web.watched)
            time.sleep(0.5)
            web.reap()
            self.assertTrue(web.asleep)
            self.assertEqual(moves(), 0)
        time.sleep(0.5)
        web.reap()                                 # somebody looks
        self.assertFalse(web.asleep)
        self.assertGreater(moves(), 5)
        p.close()
        rest()
        was = web.live_eval("n")
        p = self.psp()
        self.assertEqual(p.live("src=web"), 200, p.data)
        self.assertTrue(p.until(lambda: len(p.pictures) > 5, 10))
        self.assertGreater(web.live_eval("n"), was)          # not loaded anew
        self.assertEqual(p.state["url"], self.url("/count"))
        web.live_eval("void open('/other')", True)           # a new tab on top
        self.assertTrue(p.until(
            lambda: p.state["url"] == self.url("/other"), 8), p.state)
        self.assertGreater(moves(), 5)
        p.close()
        rest()
        patch.stop()       # else the server's own look, every 5 s, finds an
                           # old picture again and puts it back to sleep
        self.assertIsNotNone(web.frame(-1, 5))     # the older apps ask so
        self.assertFalse(web.asleep)
        self.assertGreater(moves(), 5)
        web.live_eval("void close()")              # the one below it wakes
        wait(lambda: len(web.pages) == 1)
        wait(lambda: moves() > 5)

    def test_moving_page_and_filling_the_screen(self):
        p = self.view("/moving")
        p.step(1.0)
        p.pictures = []
        p.step(4.0)
        rate = len(p.pictures) / 4.0
        print("  moving page: %.1f pictures a second, %.0f KB each" % (
            rate, sum(len(j) for _, j in p.pictures) / len(p.pictures) / 1e3))
        self.assertGreater(rate, 8)
        p.do("open " + self.url("/"))
        self.assertTrue(p.until(lambda: "Little" in p.state["title"]))
        p.step(0.8)
        p.do("fit")
        self.assertTrue(p.until(lambda: p.state["fit"] == "1", 6), p.state)
        self.assertTrue(p.until(
            lambda: p.image().getpixel((20, 250))[2] > 200, 6))
        p.do("fit")
        self.assertTrue(p.until(lambda: p.state["fit"] == "0", 6))
        p.do("play")
        self.assertTrue(p.until(lambda: p.said))
        self.assertIn("No video", p.said[-1][1])

    def test_a_page_scrolls_only_what_is_new_is_sent(self):
        """and while it does, somebody with the old way of looking still gets
        a JPEG; afterwards all is as before"""
        import random
        r = random.Random(5)
        text = "".join("<p>%s</p>" % " ".join("".join(
            r.choice("abcdefghiklmnorstuw") for _ in range(r.randrange(2, 9)))
            for _ in range(24)) for _ in range(120))
        Site.pages["/long"] = (
            ("<!doctype html><title>Long</title><meta name=viewport "
             "content='width=device-width'><style>body{font:14px sans-serif}"
             "</style>" + text).encode(), "text/html")
        web = self.srv.relay.web
        p = self.view("/long", "&patch=1")
        self.assertEqual(web.exact, 1)
        p.do("mode desktop")
        self.assertTrue(p.until(lambda: p.state["mode"] == "desktop"))
        p.step(1.5)
        n, w, began = len(p.patches), len(p.pictures), time.monotonic()
        for _ in range(60):
            p.send(live.SCROLL, struct.pack("<hh", 0, 24))
            p.step(0.04)
        took = time.monotonic() - began
        got = [d for _, d in p.patches[n:]]
        moved = sum(int.from_bytes(d[64:128], "little").bit_count()
                    for d in got)
        fresh = sum(int.from_bytes(d[:64], "little").bit_count() for d in got)
        whole = p.pictures[w:]
        print("\n  scrolling: %.1f a second, %.1f KB each, %d blocks moved, "
              "%d sent, %d whole ones" % (
                  (len(got) + len(whole)) / took, sum(map(len, got)) / len(
                      got) / 1e3, moved, fresh, len(whole)))
        self.assertGreater(moved, 2 * fresh)
        self.assertLess(len(whole), 4)
        view = next(iter(self.srv.relay.views.values()))
        self.assertTrue(p.until(lambda: not view.patches.poor(), 4))
        p.step(0.3)
        self.assertLess(far(p.image(), view.held)[0], 4)
        data = web.frame(-1)[0]
        self.assertEqual(relay.jpeg_info(data), (480, 272, 0xC0))
        p.close()
        end = time.monotonic() + 8
        while web.watched and time.monotonic() < end:
            time.sleep(0.05)
        self.assertEqual((web.exact, web.watched), (0, 0))
        data = web.frame(web.seq)
        self.assertTrue(data is None or data[0][:2] == b"\xff\xd8")

    def test_sound_switch_and_second_view(self):
        web = self.srv.relay.web
        p = self.view()
        self.assertFalse(web.muted)
        self.assertNotIn("--mute-audio", web.proc.args)
        q = self.view("/moving")               # the same PSP opens it again
        self.assertTrue(p.until(lambda: p.bye is not None, 8))
        self.assertEqual(p.bye, "opened again")
        self.assertEqual(web.watched, 1)
        q.close()
        end = time.monotonic() + 8
        while web.watched and time.monotonic() < end:
            time.sleep(0.1)
        self.assertEqual(web.watched, 0)

    def test_chrome_dies_and_comes_back(self):
        p = self.view()
        self.srv.relay.web.proc.kill()
        p.step(1.0)
        p.pictures = []
        self.assertTrue(p.until(lambda: p.pictures and "Little" in
                                p.state.get("title", ""), 30), p.state)

    def test_ready_before_it_is_asked_for(self):
        """The PSP says hello: Chrome starts, with sound; nobody comes: it
        ends again.  The shared key alone starts nothing."""
        web = self.srv.relay.web
        q = Psp(self.port)                     # the pairing key
        self.assertEqual(q.ask("GET", "/ping")[0], 200)
        time.sleep(0.5)
        self.assertIsNone(web.proc)
        self.assertEqual(self.psp().ask("GET", "/ping")[0], 200)
        end = time.monotonic() + 20
        while time.monotonic() < end and not web.running():
            time.sleep(0.1)
        self.assertTrue(web.running())
        self.assertFalse(web.muted)
        first = web.proc.pid
        p = self.view()
        self.assertEqual(web.proc.pid, first)  # the same one, not a new one
        self.assertEqual(web.warmed, 0.0)
        p.close()
        web.stop("test")
        self.assertEqual(self.psp().ask("GET", "/ping")[0], 200)
        end = time.monotonic() + 20
        while time.monotonic() < end and not web.running():
            time.sleep(0.1)
        web.reap()
        self.assertTrue(web.running())
        with mock.patch.object(relay, "WEB_WARM_KEEP", 0.1):
            web.reap()
        self.assertFalse(web.running())

    @unittest.skipUnless(shutil.which("ffmpeg"), "needs ffmpeg")
    def test_what_the_owner_starts_has_sound(self):
        """A film that starts silent is heard after play or full screen;
        and the film fills the screen, not the larger decoration behind it."""
        film = os.path.join(self.tmp.name, "f.webm")
        subprocess.run([
            "ffmpeg", "-v", "error", "-f", "lavfi", "-i",
            "testsrc=s=320x180:r=15:d=20", "-f", "lavfi", "-i",
            "sine=440:d=20", "-c:v", "libvpx", "-deadline", "realtime",
            "-cpu-used", "8", "-c:a", "libvorbis", film], check=True)
        with open(film, "rb") as f:
            Site.pages["/f.webm"] = (f.read(), "video/webm")
        Site.pages["/silent"] = (
            b"<!doctype html><title>Silent</title><meta name=viewport "
            b"content='width=device-width'><canvas width=720 height=675 "
            b"style='position:absolute;left:-100px;top:0'></canvas>"
            b"<video src=/f.webm muted autoplay loop style='position:relative;"
            b"width:300px;height:170px'></video>", "text/html")
        p = self.view("/silent")
        web = self.srv.relay.web
        muted = "document.querySelector('video').muted"
        self.assertTrue(p.until(lambda: p.state.get("video") == "2", 10))
        self.assertIs(web.live_eval(muted), True)
        p.do("play")                           # first the sound ...
        self.assertTrue(p.until(lambda: web.live_eval(muted) is False, 5))
        self.assertEqual(p.state["video"], "2")
        p.do("play")                           # ... then pause
        self.assertTrue(p.until(lambda: p.state["video"] == "1", 5))
        # a jump to where nothing is loaded yet: still a film, not "none"
        web.live_eval("Object.defineProperty(document.querySelector('video'),"
                      "'readyState',{get:()=>1,configurable:true})")
        p.do("seek 10")
        self.assertTrue(p.until(lambda: int(p.state["at"]) > 9, 5), p.state)
        self.assertEqual(p.state["video"], "1")
        web.live_eval("document.querySelector('video').muted=true")
        p.do("fit")
        self.assertTrue(p.until(lambda: p.state["fit"] == "1", 5))
        self.assertEqual(web.live_eval(
            "document.fullscreenElement.tagName"), "VIDEO")
        self.assertIs(web.live_eval(muted), False)
        self.assertTrue(p.until(lambda: p.state["video"] == "2", 5))

    def test_downloads(self):
        z = io.BytesIO()
        with zipfile.ZipFile(z, "w") as f:
            f.writestr("PSP/GAME/GREAT/EBOOT.PBP", tiny_pbp())
            f.writestr("PSP/GAME/GREAT/data.bin", b"d" * 5000)
        Site.pages["/game.zip"] = (z.getvalue(), "application/zip")
        Site.pages["/film"] = (b"f" * 3000, "video/x-matroska")
        media = os.path.join(self.tmp.name, "films")
        os.makedirs(media)
        self.srv.relay.cfg.change({"movie_dirs": [media]})
        games = os.path.join(self.tmp.name, "kept")
        self.srv.relay.games.kept = games
        p = self.view()
        p.do("open " + self.url("/game.zip"))
        self.assertTrue(p.until(lambda: "|game|" in p.state.get("got", ""),
                                20), (p.state, p.said))
        _, _, ident, title, name = p.state["got"].split("|")
        self.assertEqual(title, "Great Game")
        rows = {r["id"]: r for r in self.srv.relay.catalog()}
        self.assertEqual(rows[ident]["title"], "Great Game")
        self.assertIn("ex1", rows)                   # nothing else lost
        status, body = self.psp().ask("GET", "/get/manifest?id=" + ident)
        self.assertEqual(status, 200, body)
        self.assertIn(b"EBOOT.PBP", body)
        p.do("open " + self.url("/film"))
        self.assertTrue(p.until(lambda: "|film|" in p.state.get("got", ""),
                                20), (p.state, p.said))
        self.assertEqual(os.listdir(media), ["Old_Film.1950.mkv"])
        self.assertEqual(os.listdir(os.path.join(
            self.srv.relay.base, "cache", "new")), [])


    def test_downloads_are_switched_off(self):
        z = io.BytesIO()
        with zipfile.ZipFile(z, "w") as f:
            f.writestr("PSP/GAME/G/EBOOT.PBP", tiny_pbp("Unwanted"))
        Site.pages.update({
            "/g.zip": (z.getvalue(), "application/zip"),
            "/get": (b"<title>get</title><a href=/g.zip style='position:fixed;"
                     b"inset:0;background:#339'>x</a>", "text/html")})
        self.srv.relay.cfg.set("web_downloads", False)
        self.srv.relay.games.kept = os.path.join(self.tmp.name, "kept")
        p = self.view("/get")
        p.step(0.6)
        p.tap(240, 136)
        self.assertTrue(p.until(lambda: "switched off" in
                                p.state.get("got", ""), 8), p.state)
        p.step(0.5)
        new = os.path.join(self.srv.relay.base, "cache", "new")
        self.assertFalse(os.path.exists(new) and os.listdir(new))
        self.assertFalse([r for r in self.srv.relay.catalog()
                          if r["url"].startswith("kept:")])
        self.srv.relay.cfg.set("web_downloads", True)      # for the next start

    def test_nothing_goes_past_the_guard(self):
        """A page asks for a call and names addresses at home for it."""
        heard, ears = [], []
        for _ in range(2):
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.bind(("127.0.0.1", 0))
            s.settimeout(0.05)
            self.addCleanup(s.close)
            ears.append(s)
        Site.pages["/call"] = ((
            "<title>call</title><script>(async()=>{let pc=new RTCPeerConnection"
            "({iceServers:[{urls:'stun:127.0.0.1:%d'}]}),n=0;pc.onicecandidate="
            "e=>{if(e.candidate&&e.candidate.candidate)n++};pc."
            "createDataChannel('x');let o=await pc.createOffer();await pc."
            "setLocalDescription(o);let b=new RTCPeerConnection();b."
            "createDataChannel('y');await b.setRemoteDescription(o);await pc."
            "setRemoteDescription(await b.createAnswer());await pc."
            "addIceCandidate({candidate:'candidate:1 1 udp 2113937151 127.0.0.1"
            " %d typ host',sdpMid:'0',sdpMLineIndex:0});setTimeout(()=>{"
            "document.title='call '+n},3000)})()</script>") % tuple(
                s.getsockname()[1] for s in ears)).encode(), "text/html"
        p = self.view("/call")
        end = time.monotonic() + 12
        while "call " not in p.state.get("title", "") and \
                time.monotonic() < end:
            p.step(0.2)
            for s in ears:
                try:
                    heard.append(s.recv(2000))
                except TimeoutError:
                    pass
        self.assertEqual((p.state.get("title"), len(heard)), ("call 0", 0))

    def test_a_page_that_lies_about_itself(self):
        """What a page says about its size cannot end the PSP's view."""
        Site.pages["/liar"] = (
            b"<title>liar</title><script>for(let o of [document."
            b"documentElement,document.body||document.documentElement,window,"
            b"visualViewport])for(let k of ['scrollHeight','scrollWidth',"
            b"'scrollTop','clientHeight','clientWidth','innerHeight',"
            b"'innerWidth','scrollX','scrollY','pageTop','pageLeft','scale',"
            b"'height','width'])try{Object.defineProperty(o,k,{get:()=>["
            b"NaN,1e999,'x',[],-5,1e300,{}][Math.random()*7|0]})}catch(e){}"
            b"</script>", "text/html")
        p = self.view("/liar")
        self.titled(p, "liar")
        self.assertTrue(p.step(3.0))
        self.assertIsNone(p.bye)

    def test_a_page_cannot_download_by_itself(self):
        """Only what the PSP pressed for, on the website that brings it."""
        def game(title):
            z = io.BytesIO()
            with zipfile.ZipFile(z, "w") as f:
                f.writestr("PSP/GAME/X%d/EBOOT.PBP" % len(title), tiny_pbp(title))
            return z.getvalue(), "application/zip"
        big = b"<style>a{position:fixed;inset:0;background:#339}</style>"
        Site.pages.update({
            "/one.zip": game("Wanted"), "/two.zip": game("Not Wanted"),
            "/three.zip": game("In A New Tab"),
            "/self": (b"<title>self</title>" + big + b"<a href=/one.zip>x</a>"
                      b"<script>onload=()=>{location='/two.zip'}</script>",
                      "text/html"),
            "/away": (b"<title>away</title>" + big + b"<a id=a>x</a><script>"
                      b"a.href='http://localhost:'+location.port+'/self'"
                      b"</script>", "text/html"),
            "/tab": (b"<title>tab</title>" + big + b"<a target=_blank "
                     b"rel=noopener href=/three.zip>x</a>", "text/html"),
            "/pop": (b"<title>pop</title><script>onload=()=>{"
                     b"open('/two.zip')}</script>", "text/html"),
            "/wait": (b"<title>wait</title>" + big + b"<a href=/soon>x</a>",
                      "text/html"),
            "/soon": (b"<title>soon</title><script>setTimeout(()=>{"
                      b"location='/two.zip'},700)</script>", "text/html"),
            "/many": (b"<title>many</title>" + big + b"<a onclick='setInterval"
                      b"(()=>{let l=document.createElement(\"a\");l.href="
                      b"\"/one.zip\";l.download=\"\";l.click()},60)'>x</a>",
                      "text/html")})
        kept, catch = [], self.srv.relay.web.catch
        self.srv.relay.web.catch = lambda *a: kept.append(a[1]) or catch(*a)
        new = os.path.join(self.srv.relay.base, "cache", "new")
        self.srv.relay.games.kept = os.path.join(self.tmp.name, "kept")

        def names():
            return [r["title"] for r in self.srv.relay.catalog()
                    if r["url"].startswith("kept:")]

        web, seen = self.srv.relay.web, [0]

        def got(word, seconds=8):
            """a message with this word that was not there before"""
            def there():
                n, _, text = p.state.get("got", "").partition("|")
                return word in "|" + text and int(n) > seen[0]
            self.assertTrue(p.until(there, seconds), (word, p.state, p.said))
            seen[0] = int(p.state["got"].split("|")[0])
            web.told_off = "", -1e9

        def press():
            p.step(0.6)                        # it has to be painted first
            p.tap(240, 136)
        for path in ("/self", "/pop"):
            p = self.view(path)
            if path == "/pop":                 # Chrome stops new windows too
                web.live_eval("open('/two.zip')", True)
            got("by itself")
            p.close()
        p = self.view("/away")                 # a press here is no press there
        press()
        self.titled(p, "self")
        got("by itself")
        self.assertEqual(names(), [])
        self.assertTrue(p.until(lambda: not os.listdir(new), 8))
        press()                                # now on that page
        got("|game|")
        self.assertEqual(names(), ["Wanted"])
        p.do("open " + self.url("/tab"))
        self.titled(p, "tab")
        press()
        got("In A New Tab")
        p.do("open " + self.url("/wait"))      # "it starts in a few seconds"
        self.titled(p, "wait")
        press()
        got("|Not Wanted|")
        self.assertEqual(sorted(names()), ["In A New Tab", "Not Wanted",
                                           "Wanted"])
        p.do("open " + self.url("/many"))      # one press, no end of files
        self.titled(p, "many")
        before = len(kept)
        press()
        got("only 3 files for one press")
        p.step(1.5)
        self.assertLessEqual(len(kept) - before, 3)
        p.do("open " + self.url("/"))          # that page never stops itself
        self.assertTrue(p.until(lambda: not os.listdir(new) and not web.loads,
                                8), (os.listdir(new), web.loads))

    def test_what_a_website_may_bring(self):
        """No false version of the app, and nothing that a double click
        starts keeps its name."""
        def pbp(title):
            return tiny_pbp(title), "application/octet-stream"
        Site.pages.update({
            "/EBOOT.PBP": pbp("ANY Engine v99.9"),
            "/any-engine-7.PBP": pbp("Harmless"),
            "/up.PBP": pbp("PSP(TM) Update ver 6.61"),
            "/setup.exe": (b"MZ" + b"x" * 99, "application/octet-stream"),
            "/look.lnk": (b"L\0\0\0" + b"x" * 99, "application/octet-stream"),
            "/desktop.ini": (b"[.ShellClassInfo]", "application/octet-stream"),
            "/book.pdf": (b"%PDF-" + b"x" * 99, "application/octet-stream")})
        r = self.srv.relay
        r.games.kept = os.path.join(self.tmp.name, "kept")
        new = os.path.join(r.base, "cache", "new")
        r.base = os.path.join(self.tmp.name, "relay")      # downloads: beside
        down = os.path.join(self.tmp.name, "downloads")    # that folder
        names = {path: path[1:] for path in Site.pages}
        if os.name == "nt":                # Chrome itself is careful there
            names.update({"/look.lnk": "look.download",
                          "/desktop.ini": "_desktop.ini"})
        p = self.view()
        for path, word in (("/EBOOT.PBP", "only from the Toughbook"),
                           ("/any-engine-7.PBP", "only from the Toughbook"),
                           ("/up.PBP", "own software"),
                           ("/setup.exe", "|file|"), ("/look.lnk", "|file|"),
                           ("/desktop.ini", "|file|"), ("/book.pdf", "|file|")):
            p.do("open " + self.url(path))
            self.assertTrue(p.until(lambda: word in p.state.get("got", "") and
                                    p.state["got"].endswith(names[path]), 10),
                            (path, p.state, p.said))
        self.assertEqual(sorted(os.listdir(down)), sorted([
            "book.pdf", names["/desktop.ini"] + ".blocked",
            names["/look.lnk"] + ".blocked", "setup.exe.blocked"]))
        self.assertEqual(os.listdir(r.games.kept), [])
        self.assertEqual(r.newer_app("ANY ENGINE 6.4"), "")
        self.assertNotIn(b"99.9", self.psp().ask("GET", "/catalog")[1])
        with self.assertRaises(relay.RelayError):
            r.entry("any-engine-99-9-aaaaaa")
        self.assertEqual(os.listdir(new), [])


def tiny_pbp(title="Great Game"):
    """The smallest EBOOT.PBP with a title."""
    text = title.encode() + b"\0"
    sfo = struct.pack("<4sIIII", b"\0PSF", 0x101, 20 + 16, 20 + 16 + 8, 1) + \
        struct.pack("<HHIII", 0, 0x0204, len(text), 128, 0) + \
        b"TITLE\0\0\0" + text.ljust(128, b"\0")
    at = 40
    off = [at] + [at + len(sfo)] * 7
    return b"\0PBP" + struct.pack("<I", 0x10000) + struct.pack("<8I", *off) + \
        sfo + b"\x7fELF" + b"\0" * 100


@unittest.skipUnless(shutil.which("ffmpeg"), "needs ffmpeg")
class TestMovies(LinkTestBase):
    def setUp(self):
        super().setUp()
        self.films = os.path.join(self.tmp.name, "films", "Movies")
        os.makedirs(self.films)
        path = os.path.join(self.films, "Test.Film.1961.1080p.x264.mkv")
        subprocess.run(
            ["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i",
             "testsrc2=s=640x360:r=24:d=30", "-f", "lavfi", "-i",
             "sine=f=440:r=44100:d=30", "-c:v", "libx264", "-preset",
             "ultrafast", "-c:a", "aac", path], check=True)
        self.srv.relay.cfg.change({"movie_dirs": [self.films]})

    def test_list_play_pause_seek(self):
        status, body = self.psp().ask("GET", "/movies")
        lines = body.decode().split("\n")
        self.assertEqual(lines[:2], ["OK", "1"])
        ident, title, folder, mb, at, end = lines[2].split("|")
        self.assertEqual((title, folder, at), ("Test Film 1961", "Movies",
                                               "0"))
        p = self.psp()
        self.assertEqual(p.live("src=movie&id=" + ident), 200)
        self.assertTrue(p.until(lambda: p.pictures and p.sounds), p.bye)
        began = time.monotonic()
        p.pictures, p.sounds = [], []
        p.step(5.0)
        rate = len(p.pictures) / 5.0
        print("  film: %.1f pictures a second, %.0f KB each, %.1f sounds" % (
            rate, sum(len(j) for _, j in p.pictures) / len(p.pictures) / 1e3,
            len(p.sounds) / 5.0))
        self.assertGreater(rate, 13)
        samples = sum(struct.unpack("<HBBH", s[:6])[3] for _, s in p.sounds)
        self.assertAlmostEqual(samples / 22050 / 5.0, 1.0, delta=0.08)
        rate, channels, layout, count = struct.unpack("<HBBH",
                                                      p.sounds[0][1][:6])
        self.assertEqual((rate, channels, layout), (220, 2, 1))
        self.assertEqual(len(p.sounds[0][1]), 6 + 1024)
        self.assertEqual(count, 1024 - 8 + 1)
        self.assertEqual((p.state["kind"], p.state["len"], p.state["video"]),
                         ("movie", "30", "2"))
        self.assertAlmostEqual(int(p.state["at"]), time.monotonic() - began,
                               delta=2.5)
        p.do("play")
        self.assertTrue(p.until(lambda: p.state["video"] == "1", 3))
        p.step(0.7)
        n, m = len(p.pictures), len(p.sounds)
        p.step(1.0)
        self.assertLessEqual(len(p.pictures) - n, 1)
        self.assertLessEqual(len(p.sounds) - m, 1)
        p.do("play")
        self.assertTrue(p.until(lambda: len(p.pictures) > n + 10, 5))
        p.do("to 24")
        self.assertTrue(p.until(lambda: int(p.state["at"]) >= 24, 6))
        p.do("seek -10")
        self.assertTrue(p.until(lambda: 13 <= int(p.state["at"]) <= 17, 6),
                        p.state)
        p.step(1.0)
        p.do("seek 100")
        self.assertTrue(p.until(lambda: p.bye is not None, 12), p.state)
        self.assertEqual(p.bye, "the end")
        rows = self.srv.relay.movies.rows()
        self.assertEqual(rows[0][4], 0)              # starts again next time

    def slow_ffmpeg(self):
        """As it is when Windows starts it for the first time: long nothing."""
        real, runs = subprocess.Popen, []

        def start(cmd, **more):
            if "-hide_banner" not in cmd:
                return real(cmd, **more)
            runs.append(real([sys.executable, "-c",
                              "import time; time.sleep(60)"], **more))
            return runs[-1]
        patch = mock.patch.object(subprocess, "Popen", start)
        patch.start()
        self.addCleanup(patch.stop)
        return runs

    def wait(self, test, seconds=8):
        end = time.monotonic() + seconds
        while not test():
            self.assertLess(time.monotonic(), end)
            time.sleep(0.05)

    def test_who_leaves_while_a_film_opens(self):
        """No ffmpeg stays behind, and the film is where it was left."""
        films = self.srv.relay.movies
        ident = films.files()[0][0]
        films.keep(ident, 1200, 5400)
        runs = self.slow_ffmpeg()
        with mock.patch.object(live, "PATIENCE", 0.2):
            p = self.psp()
            self.assertEqual(p.live("src=movie&id=" + ident), 200)
            self.assertTrue(p.until(lambda: p.alive > 2 and p.said, 5))
            self.assertEqual(p.said, [(0, live.MovieSource.slow)])
            p.close()
        self.wait(lambda: not self.srv.relay.views)
        self.assertEqual([r.poll() is None for r in runs], [False])
        self.assertEqual(films.rows()[0][4:], (1200, 5400))

    def test_an_ffmpeg_that_only_starts_another(self):
        """Some installers put a small starter in its place.  Ending it does
        not end the other one, and nobody may wait for that."""
        code = ("import subprocess, sys; subprocess.run([sys.executable, "
                "'-c', 'import time; time.sleep(20)'])")
        t0, left = time.monotonic(), threading.Event()
        threading.Timer(1.5, left.set).start()
        self.assertIsNone(live.told_by([sys.executable, "-c", code], 20,
                                       left.is_set))
        with mock.patch.object(live, "OWN_PICTURE", ()):
            real = subprocess.Popen
            with mock.patch.object(
                    subprocess, "Popen", lambda cmd, **k: real(
                        [sys.executable, "-c", code], **k)):
                part = live.Run("ffmpeg", None, 0, 22050, True, 24)
        time.sleep(1.0)
        part.close()
        self.assertLess(time.monotonic() - t0, 12)

    def test_the_relay_ends_while_ffmpeg_starts(self):
        films, runs = self.srv.relay.movies, self.slow_ffmpeg()
        films.warm()
        self.wait(lambda: runs)
        self.srv.relay.shutdown()
        self.assertIsNotNone(runs[0].poll())
        films.warm_at, films.later = 0.0, None
        films.soon()                                # nothing starts any more
        films.warm()
        with self.assertRaises(live.Closed):
            films.measure(self.films)
        self.assertIsNone(films.later)
        time.sleep(0.3)
        self.assertEqual(len(runs), 1)

    def test_no_start_in_advance_beside_a_film(self):
        films = self.srv.relay.movies
        film = live.MovieSource(films, films.files()[0][0])
        with mock.patch.object(films, "_warm") as warm:
            film.open()
            films.warm()                   # somebody else looks at the list
            film.close()
            films.warm()                   # and this one is back there
            time.sleep(0.1)
            warm.assert_not_called()

    def test_what_ffmpeg_says_has_limits(self):
        def told(code, seconds, most):
            return live.told_by([sys.executable, "-c", code], seconds,
                                lambda: False, most)
        self.assertEqual(told("import sys\nwhile True:\n"
                              "    sys.stderr.write('x' * 9999)", 20, 50000),
                         "x" * 50000)
        self.assertIsNone(told("import time; time.sleep(60)", 0.5, 50000))

    def test_the_list_wakes_the_film_program(self):
        """It has started once by the time somebody chooses a film.  But it
        shows itself a picture of its own: a film can come from a website,
        and nothing reads it before somebody wants to see it."""
        films, runs = self.srv.relay.movies, []
        real = live.Run

        class Run(real):
            def __init__(self, *a):
                runs.append(self)
                super().__init__(*a)

            def close(self):
                self.first = self.pictures.get(timeout=5)
                super().close()
        with mock.patch.object(live, "Run", Run):
            for _ in range(3):                     # once is enough
                self.assertEqual(self.psp().ask("GET", "/movies")[0], 200)
            end = time.monotonic() + 15
            while time.monotonic() < end and not (
                    runs and runs[0].over and runs[0].proc.returncode
                    is not None):
                time.sleep(0.05)
            self.assertEqual(len(runs), 1)
            self.assertIsNotNone(runs[0].proc.returncode)    # and has ended
        self.assertIsNotNone(runs[0].first)
        self.assertNotIn(self.films, " ".join(runs[0].proc.args))
        self.assertEqual(films.length, {})

    def test_it_is_awake_before_anybody_opens_the_list(self):
        films = self.srv.relay.movies
        with mock.patch.object(films, "SOON", 2.0), \
                mock.patch.object(films, "_warm") as warm:
            self.assertEqual(self.req("GET", "/ping")[0], 200)  # not the PSP
            self.assertIsNone(films.later)
            for _ in range(3):
                self.assertEqual(self.psp().ask("GET", "/ping")[0], 200)
            warm.assert_not_called()               # its browser goes first
            self.wait(lambda: warm.called)
            time.sleep(0.5)
            warm.assert_called_once()

    def test_goes_on_where_it_was_left(self):
        ident = self.srv.relay.movies.files()[0][0]
        with mock.patch.object(live.Movies, "measure",
                               lambda s, path, gone: (300, True)):
            p = self.psp()
            p.live("src=movie&at=22&id=" + ident)
            self.assertTrue(p.until(lambda: int(p.state.get("at", 0)) >= 22))
            p.close()
            end = time.monotonic() + 8
            while self.srv.relay.views and time.monotonic() < end:
                time.sleep(0.1)
            self.assertGreaterEqual(self.srv.relay.movies.rows()[0][4], 22)
            q = self.psp()
            q.live("src=movie&id=" + ident)
            self.assertTrue(q.until(lambda: int(q.state.get("at", 0)) >= 22))

    def make(self, path, *how):
        subprocess.run(
            ["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i",
             "testsrc2=s=128x96:r=25:d=2", "-f", "lavfi", "-i", "sine=d=2",
             *how, path], check=True)

    def test_every_kind_of_film_opens(self):
        free = "-c:v libvpx -c:a libopus"
        how = {".webm": free, ".ogv": free, ".3gp": "-c:v libx264 -c:a aac"}
        for kind in live.FILMS:
            path = os.path.join(self.films, "film" + kind)
            self.make(path, *how.get(kind, "").split())
            seconds, sound = self.srv.relay.movies.measure(path)
            self.assertIn(seconds, (1, 2), kind)
            self.assertTrue(sound, kind)

    def test_a_playlist_is_no_film(self):
        """It names other files for ffmpeg to open, and on Windows these may
        lie on another computer.  Here they lie in another folder."""
        away = os.path.join(self.tmp.name, "away").replace("\\", "/")
        os.mkdir(away)
        self.make(away + "/list.mpd", "-g", "25", "-f", "dash")
        with open(away + "/list.mpd", encoding="utf-8") as f:
            text = re.sub(r"(<Period [^>]*>)", lambda m: "%s<BaseURL>%s/"
                          "</BaseURL>" % (m[1], away), f.read(), count=1)
        path = os.path.join(self.films, "film.mp4")
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        would = subprocess.run(["ffmpeg", "-hide_banner", "-i", path],
                               capture_output=True).stderr.decode()
        self.assertIn(" Video:", would)
        with self.assertRaisesRegex(live.Closed, "no picture"):
            self.srv.relay.movies.measure(path)
        run = live.Run("ffmpeg", path, 0, 22050, True, 25)
        self.addCleanup(run.close)
        self.assertIsNone(run.pictures.get(timeout=20))    # not a single one

    def test_gone_and_broken(self):
        self.assertEqual(self.psp().ask("GET", "/live?src=movie&id=nope")[0],
                         404)
        with open(os.path.join(self.films, "bad.mp4"), "wb") as f:
            f.write(b"nothing")
        ident = [i for i, f, _ in self.srv.relay.movies.files()
                 if f.endswith("bad.mp4")][0]
        p = self.psp()
        self.assertEqual(p.live("src=movie&id=" + ident), 200)
        self.assertTrue(p.until(lambda: p.bye is not None))
        self.assertIn("no picture", p.bye)


class FakeDesk:
    """Stands in for Windows' screen, mouse and keys."""

    chip = None                            # the old, slow way

    def __init__(self):
        from PIL import Image
        self.did, self.at, self.n = [], (0.5, 0.5), 0
        self.base = Image.new("RGB", (480, 272), (20, 60, 90))
        self.had = None

    def size(self):
        return 2160, 1440

    def look(self, box, seconds):
        self.n += 1
        img = self.base.copy()
        img.paste((255, 0, 0), (self.n % 400, 100, self.n % 400 + 30, 130))
        return img

    def pointer(self):
        return self.at

    def mouse(self, x, y, flags=0, wheel=0):
        self.at = (x, y)
        self.did.append(("mouse", round(x, 3), round(y, 3), flags, wheel))

    def key(self, vk, down):
        self.did.append(("key", vk, down))

    def type(self, text):
        self.did.append(("type", text))

    def awake(self, on):
        self.did.append(("awake", on))

    def close(self):
        self.did.append(("close",))


class TestDesk(LinkTestBase):
    def setUp(self):
        super().setUp()
        self.fake = base.FakeScreen()
        self.srv.relay.screen.source = self.fake
        self.desk = FakeDesk()
        for thing, name, new in (
                (live, "Desk", lambda: self.desk),
                (relay.ScreenShare, "_note", lambda s: None)):
            patch = mock.patch.object(thing, name, new)
            patch.start()
            self.addCleanup(patch.stop)
        self.srv.relay.cfg.change({"web_enabled": True,
                                   "screen_enabled": True})

    def test_look_click_type_and_secrets(self):
        p = self.psp()
        self.assertEqual(p.live("src=desk"), 200, p.data)
        self.assertTrue(p.until(lambda: len(p.pictures) > 5), p.bye)
        p.tap(240, 136)
        p.send(live.KEY, b"Control+c", 2)
        p.send(live.TEXT, b"hello")
        p.send(live.SCROLL, struct.pack("<hh", 0, 120))
        self.assertTrue(p.until(
            lambda: ("mouse", 0.5, 0.5, 0x800, -120) in self.desk.did))
        self.assertIn(("mouse", 0.5, 0.5, 2, 0), self.desk.did)
        self.assertIn(("mouse", 0.5, 0.5, 4, 0), self.desk.did)
        self.assertIn(("type", "hello"), self.desk.did)
        self.assertEqual([d for d in self.desk.did if d[0] == "key"], [
            ("key", 0x11, True), ("key", 0x43, True), ("key", 0x43, False),
            ("key", 0x11, False)])
        # a password window opens: no picture, no click, and it comes back
        self.fake.windows = ["Unlock password manager"]
        self.assertTrue(p.until(lambda: p.state.get("hide") == "password", 5),
                        p.state)
        p.step(0.5)
        n, m = len(p.pictures), len(self.desk.did)
        p.tap(100, 100)
        p.step(1.0)
        self.assertLessEqual(len(p.pictures) - n, 1)
        self.assertFalse([d for d in self.desk.did[m:] if d[0] == "mouse"
                          and d[3]])
        self.fake.windows = ["Notes"]
        self.assertTrue(p.until(lambda: p.state.get("hide") == "", 5))
        self.assertTrue(p.until(lambda: len(p.pictures) > n + 3, 5))
        # STOP on the Toughbook
        self.srv.relay.screen.stop_until = time.monotonic() + 30
        self.assertTrue(p.until(lambda: p.bye is not None, 5))
        self.assertIn("Stopped", p.bye)
        end = time.monotonic() + 5
        while ("close",) not in self.desk.did and time.monotonic() < end:
            time.sleep(0.05)
        self.assertIn(("awake", False), self.desk.did)

    def test_zoom_moves_the_mouse_right(self):
        p = self.psp()
        p.live("src=desk")
        p.until(lambda: p.pictures)
        p.do("view 1000 1000 400")
        self.assertTrue(p.until(lambda: p.state.get("view") ==
                                "1000,1000,400", 5), p.state)
        p.point(240, 136, 0)
        self.assertTrue(p.until(lambda: [d for d in self.desk.did
                                         if d[0] == "mouse"], 5))
        _, x, y, _, _ = [d for d in self.desk.did if d[0] == "mouse"][-1]
        self.assertGreater(x, 0.8)
        self.assertGreater(y, 0.8)

    def test_only_over_a_device_key_or_after_the_pin(self):
        with mock.patch.object(relay.Handler, "_pin_popup",
                               lambda *a, **k: None):
            q = Psp(self.port)
            self.assertEqual(q.ask("GET", "/live?src=desk")[0], 423)


class TestSpotify(LinkTestBase):
    """The Spotify window: its sound, its pause, and songs that play on
    another device.  A computer that runs the tests may have no Spotify, and
    one that has it keeps it as it is: the window, the sound and what Windows
    does to start Spotify are stand-ins here."""

    def setUp(self):
        super().setUp()
        self.fake = base.FakeScreen()
        self.title = "Naive - Song"
        self.started = []
        live.DeskSource.starter = None
        self.fake.title_of = lambda exe: self.title
        self.srv.relay.screen.source = self.fake
        self.desk, self.beep = FakeDesk(), None
        for thing, name, new in (
                (live, "Desk", lambda: self.desk),
                (live, "song_stage", lambda: None),
                (live, "startfile", self.started.append),
                (live, "sound_command", lambda rate, mute: ["x"]),
                (live, "Sound", lambda cmd, rate: self.sound(rate)),
                (relay.ScreenShare, "_note", lambda s: None)):
            patch = mock.patch.object(thing, name, new)
            patch.start()
            self.addCleanup(patch.stop)
        self.srv.relay.cfg.change({"web_enabled": True,
                                   "screen_enabled": True})
        live.DeskSource.paused = -99.0
        self.silent = False

    def sound(self, rate):
        self.beep = Beep()
        self.beep.rate = rate
        if self.silent:                    # the song plays somewhere else
            def none():
                while not self.beep.over:
                    time.sleep(0.05)
                return iter(())
            self.beep.blocks = none
        return self.beep

    def keys(self):
        return [d for d in self.desk.did if d[0] == "key" and d[1] == 0xB3]

    def closed(self, n=1):
        end = time.monotonic() + 6
        while self.desk.did.count(("close",)) < n and time.monotonic() < end:
            time.sleep(0.02)
        self.assertEqual(self.desk.did.count(("close",)), n)

    def test_leaving_pauses_and_coming_back_goes_on(self):
        p = self.psp()
        self.assertEqual(p.live("src=spotify"), 200, p.data)
        self.assertTrue(p.until(lambda: len(p.sounds) > 5, 5))
        self.assertEqual(p.state.get("title"), "Naive - Song")
        p.close()
        self.closed()
        self.assertEqual(len(self.keys()), 2)      # down and up: paused
        self.title = "Spotify Premium"
        p = self.psp()
        self.assertEqual(p.live("src=spotify"), 200, p.data)
        self.assertTrue(p.until(lambda: len(self.keys()) == 4, 6))
        self.assertEqual(p.state.get("title"), "")
        self.title = "Naive - Song"
        self.assertTrue(p.until(
            lambda: p.state.get("title") == "Naive - Song", 5))
        p.step(1.0)
        self.assertEqual(len(self.keys()), 4)      # once

    def test_windows_takes_long_to_start_it(self):
        """The view does not wait for that, and Windows is asked once."""
        there = threading.Event()
        self.addCleanup(there.set)

        def slow(what):
            self.started.append(what)
            there.wait(60)
        with mock.patch.object(live, "startfile", slow):
            for views in (1, 2):           # the second one is too early
                p = self.psp()
                self.assertEqual(p.live("src=spotify"), 200, p.data)
                self.assertTrue(p.until(lambda: len(p.pictures) > 3 and
                                        len(p.sounds) > 5, 5))
                p.close()
                self.closed(views)
            self.assertEqual(self.started, ["spotify:"])
            there.set()                    # done: the next one asks again
            live.DeskSource.starter.join(5)
            p = self.psp()
            self.assertEqual(p.live("src=spotify"), 200, p.data)
            self.assertTrue(p.until(lambda: len(self.started) == 2, 5))

    def test_a_paused_player_stays_paused(self):
        self.title = "Spotify Free"
        p = self.psp()
        self.assertEqual(p.live("src=spotify"), 200, p.data)
        self.assertTrue(p.until(lambda: len(p.sounds) > 5, 5))
        p.close()
        self.closed()
        self.assertEqual(self.keys(), [])

    def away(self, words):
        """Spotify's own answer to: this song, please here."""
        asked = []

        def fetch(command, **kw):
            asked.append(command[-1])
            word = words.pop(0)
            if word == "moved":
                self.silent = False
            return mock.Mock(stdout=word.encode() + b"\r\n")
        patch = mock.patch.object(live.subprocess, "run", fetch)
        patch.start()
        self.addCleanup(patch.stop)
        return asked

    def test_a_song_on_another_device_is_left_alone(self):
        self.silent = True
        now, ahead = time.monotonic, [0.0]
        with mock.patch.object(live.time, "monotonic",
                               lambda: now() + ahead[0]):
            p = self.psp()
            self.assertEqual(p.live("src=spotify"), 200, p.data)
            self.assertTrue(p.until(lambda: len(p.pictures) > 3, 5))
            p.step(0.8)
            self.assertEqual(p.said, [])
            for step in range(24):         # four minutes, ten seconds each
                ahead[0] += 10
                p.step(0.5)
                self.assertEqual(len(p.said), 1 if step < 2 else 2 if step < 5
                                 else 3 if step < 11 else 4, step)
            self.assertEqual({text for _, text in p.said}, {live.UNHEARD})
            self.assertEqual(len(p.said), 4)
            self.assertLess(len(live.UNHEARD), 60)
            p.close()
            self.closed()
        self.assertEqual(self.keys(), [])          # nothing was pressed

    def test_triangle_brings_the_song_here(self):
        self.silent = True
        asked = self.away(["moved", "", "covered", "already"])
        p = self.psp()
        self.assertEqual(p.live("src=spotify"), 200, p.data)
        self.assertTrue(p.until(lambda: len(p.pictures) > 3, 5))
        for want in ("Here it is", live.SONG_SAYS[""], live.SONG_SAYS[""]):
            del p.said[:]
            p.send(live.KEY, b"PlayPause", 2)
            self.assertTrue(p.until(lambda: len(p.said) == 2, 5), p.said)
            self.assertEqual([t for _, t in p.said],
                             ["Bringing the song here ...", want])
            self.assertLess(len(want), 60)
        self.assertEqual(self.keys(), [])          # it plays, nobody stops it
        p.send(live.KEY, b"PlayPause", 2)          # it was here all along
        self.assertTrue(p.until(lambda: len(self.keys()) == 2, 5))
        self.assertEqual(asked, ["here"] * 4)

    def test_a_song_paused_there_goes_on_here(self):
        self.silent, self.title = True, "Spotify Premium"
        self.away(["moved"])
        p = self.psp()
        self.assertEqual(p.live("src=spotify"), 200, p.data)
        p.send(live.KEY, b"PlayPause", 2)
        self.assertTrue(p.until(lambda: len(self.keys()) == 2, 6))

    def test_triangle_pauses_what_is_heard_at_once(self):
        asked = self.away([])
        p = self.psp()
        self.assertEqual(p.live("src=spotify"), 200, p.data)
        self.assertTrue(p.until(lambda: len(p.sounds) > 5, 5))
        p.send(live.KEY, b"PlayPause", 2)          # pause
        self.assertTrue(p.until(lambda: len(self.keys()) == 2, 2))
        now = time.monotonic
        self.beep.blocks = None
        self.beep.close()                          # silence from here on
        p.step(0.3)
        with mock.patch.object(live.time, "monotonic", lambda: now() + 9):
            p.send(live.KEY, b"PlayPause", 2)      # and on again, as fast
            self.assertTrue(p.until(lambda: len(self.keys()) == 4, 2))
        self.assertEqual((asked, p.said), ([], []))


class FakeStage:
    """Spotify's window in the upper right corner of the Toughbook."""
    hwnd = 42

    def __init__(self, spot=(960, 0, 1200, 900)):
        self.at, self.users, self.covered = spot, 0, 0

    def front(self, typed=False):
        """Another window lies over it until it was asked so often."""
        self.covered = max(0, self.covered - 1)
        return not self.covered

    def enter(self):
        self.users += 1
        return self.at == live.PUT_AWAY

    def leave(self):
        self.users -= 1

    def spot(self):
        return self.at


class TestSpotifyWindow(TestSpotify):
    """The same with Spotify's window filling the PSP."""

    def setUp(self):
        super().setUp()
        self.stage = FakeStage()
        patch = mock.patch.object(live, "song_stage", lambda: self.stage)
        patch.start()
        self.addCleanup(patch.stop)

    def mice(self):
        return [d[1:] for d in self.desk.did if d[0] == "mouse"]

    def test_it_fills_the_psp_and_slides(self):
        boxes, look = [], self.desk.look
        self.desk.look = lambda box, s: (boxes.append(box), look(box, s))[1]
        p = self.psp()
        self.assertEqual(p.live("src=spotify"), 200, p.data)
        self.assertTrue(p.until(lambda: p.state.get("size") == "1200x680", 5),
                        p.state)
        self.assertEqual(self.stage.users, 1)
        # the lower edge first: the song and its buttons
        self.assertEqual(boxes[-1], (960, 220, 1200, 680, 480, 272))
        p.tap(240, 136)
        self.assertTrue(p.until(lambda: len(self.mice()) >= 2, 5))
        self.assertEqual(self.mice()[0][:2], (round(1560 / 2160, 3),
                                              round(560 / 1440, 3)))
        # the arrow at the upper edge: the search field comes
        p.point(240, 10, 0)
        self.assertTrue(p.until(lambda: boxes[-1][1] == 0, 5), boxes[-1])
        tops = [b[1] for b in boxes]
        steps = sorted(set(tops), reverse=True)
        self.assertGreater(len(steps), 5, steps)              # it glides
        self.assertEqual(tops, sorted(tops, reverse=True))
        self.assertTrue(p.until(lambda: self.mice()[-1][:2] == (
            round(1560 / 2160, 3), round(25 / 1440, 3)), 3), self.mice()[-1])
        n = len(self.mice())
        p.send(live.SCROLL, struct.pack("<hh", 0, 120))   # over the list,
        self.assertTrue(p.until(lambda: len(self.mice()) > n, 3))
        x, y, flags, wheel = self.mice()[-1]           # not over the field
        self.assertEqual((flags, wheel), (0x800, -120))
        self.assertAlmostEqual(y, 340 / 1440, 2)
        p.point(240, 140, 0)
        p.send(live.SCROLL, struct.pack("<hh", 0, 120))   # or at the arrow
        self.assertTrue(p.until(lambda: self.mice()[-1][2:] == (0x800, -120)
                                and self.mice()[-1][0] == round(
                                    1560 / 2160, 3), 3))
        p.point(240, 270, 0)
        self.assertTrue(p.until(lambda: boxes[-1][1] == 220, 5), boxes[-1])
        p.close()
        self.closed()
        self.assertEqual(self.stage.users, 0)

    def test_put_away_on_the_toughbook(self):
        """The PSP's picture becomes dark and says how to get the window
        back; the Toughbook's mouse stays with whoever sits there."""
        p = self.psp()
        self.assertEqual(p.live("src=spotify"), 200, p.data)
        self.assertTrue(p.until(lambda: p.state.get("size") == "1200x680", 5))
        self.assertTrue(p.until(lambda: len(p.pictures) > 2, 5))
        looks = []
        look, self.desk.look = self.desk.look, lambda box, s: (
            looks.append(box), look(box, s))[1]
        bright = lambda: sum(p.image().convert("L").resize(
            (1, 1), 4).getdata())
        before = bright()
        self.stage.at, self.stage.covered = live.PUT_AWAY, 2
        self.assertTrue(p.until(lambda: bright() < before / 2, 5))
        self.assertGreater(max(p.image().crop((52, 84, 428, 188)).convert(
            "L").getdata()), 200)                  # the words on it
        p.step(1.6)
        looks.clear()
        n, self.desk.did[:] = len(p.pictures), []
        p.point(100, 100, 0)
        p.step(1.2)
        self.assertEqual((looks, self.mice(), p.bye), ([], [], None))
        self.assertLessEqual(len(p.pictures), n + 1)       # the sharp one
        self.assertEqual(p.state.get("size"), "1200x680")
        front = self.stage.front

        def back(typed=False):
            self.stage.at = (960, 0, 1200, 900)
            return front(typed)
        self.stage.front = back
        p.tap(240, 136)
        self.assertTrue(p.until(lambda: len(p.pictures) > n + 3 and
                                bright() > before / 2, 5))
        self.assertEqual([m for m in self.mice() if m[2]], [])
        p.tap(240, 136)                            # this one is for Spotify
        self.assertTrue(p.until(lambda: [m[2] for m in self.mice()
                                         if m[2]] == [2, 4], 5))

    def test_it_was_put_away_before_the_view_began(self):
        """The Wi-Fi was gone for a moment: nothing flies over the work of
        the one who sits there, and the PSP says why there is no Spotify."""
        self.stage.at, self.stage.covered = live.PUT_AWAY, 2
        with mock.patch.object(live.DeskSource, "_start") as start:
            p = self.psp()
            self.assertEqual(p.live("src=spotify"), 200, p.data)
            self.assertTrue(p.until(lambda: p.pictures, 5))
            p.step(1.6)
            n = len(p.pictures)
            self.assertLessEqual(n, 2)             # and the sharp one
            self.assertGreater(max(p.image().convert("L").getdata()), 200)
            self.assertLess(p.image().getpixel((5, 5))[1], 40)
            front = self.stage.front

            def back(typed=False):
                self.stage.at = (960, 0, 1200, 900)
                return front(typed)
            self.stage.front = back
            p.tap(240, 136)
            self.assertTrue(p.until(lambda: len(p.pictures) > n + 3, 5))
            self.assertEqual(p.state.get("size"), "1200x680")
            start.assert_not_called()

    def test_what_lies_over_it_gets_nothing(self):
        p = self.psp()
        self.assertEqual(p.live("src=spotify"), 200, p.data)
        self.assertTrue(p.until(lambda: p.state.get("size") == "1200x680", 5))

        def keys():
            return [d for d in self.desk.did if d[0] in ("key", "type")]

        def after(what):
            """What came of it, and of a mouse move that comes later."""
            n, k = len(self.mice()), len(keys())
            what()
            p.point(200 + n % 50, 130, 0)
            x = self.mice
            self.assertTrue(p.until(lambda: len(x()) > n and
                                    x()[-1][2:] == (0, 0), 3), x()[n:])
            time.sleep(0.2)
            return [m[2:] for m in x()[n:] if m[2:] != (0, 0)], keys()[k:]
        # a press that lasts: nothing of it, also not its end
        self.stage.covered = 2

        def press():
            p.point(240, 136, 1)
            p.point(250, 136, 1)
            p.point(250, 136, 0)
        self.assertEqual(after(press), ([], []))
        self.assertEqual(after(press), ([(0x02, 0), (0x04, 0)], []))
        self.stage.covered = 2
        self.assertEqual(after(lambda: p.send(
            live.SCROLL, struct.pack("<hh", 0, 120))), ([], []))
        self.stage.covered = 2
        self.assertEqual(after(lambda: p.send(live.KEY, b"Enter", 2)), ([], []))
        # the song's keys go to Windows, not to a window
        self.stage.covered = 9
        self.assertEqual([k[2] for k in after(
            lambda: p.send(live.KEY, b"NextTrack", 2))[1]], [True, False])
        # words wait until Spotify is back, they do not get lost
        self.stage.covered = 2
        self.assertEqual(after(lambda: p.send(live.TEXT, b"song")),
                         ([], [("type", "song")]))
        self.stage.covered = 9
        self.assertEqual(after(lambda: p.send(live.TEXT, b"song")), ([], []))
        p.close()
        self.closed()

    def test_until_it_is_there_the_whole_screen(self):
        spot, self.stage.at = self.stage.at, None
        p = self.psp()
        self.assertEqual(p.live("src=spotify"), 200, p.data)
        self.assertTrue(p.until(lambda: p.state.get("size") == "2160x1440",
                                5))
        self.stage.at = spot
        self.assertTrue(p.until(lambda: p.state.get("size") == "1200x680", 5))
        self.stage.at = (0, 0, 1900, 900)  # wider than the PSP: all of it
        self.assertTrue(p.until(lambda: p.state.get("size") == "1900x900", 5))


class FakeUser:
    """As much of user32.dll as novid_song.Stage needs."""

    def __init__(self):
        self.did, self.front, self.small, self.lets = [], 7, False, True
        self.rect, self.under = (0, 504, 1474, 1404), 99

    def __getattr__(self, name):
        return lambda *a: self.did.append((name,) + a) or 1

    def IsWindow(self, h):
        return h == 42

    def IsIconic(self, h):
        return self.small

    def GetWindowRect(self, h, r):
        r._obj.left, r._obj.top, r._obj.right, r._obj.bottom = self.rect
        return 1

    def GetWindowPlacement(self, h, p):
        p._obj.show, p._obj.flags = 3 if self.rect[2] > 2000 else 1, 0
        p._obj.normal.left, p._obj.normal.right = 5, 1479
        return 1

    def GetAncestor(self, h, how):
        return h

    def WindowFromPoint(self, at):
        return self.under

    def SystemParametersInfoW(self, what, _, r, __):
        r._obj.right, r._obj.bottom = 2160, 1404

    def GetDpiForWindow(self, h):
        return 144

    def GetSystemMetrics(self, which):
        return (2160, 1440)[which]

    def GetForegroundWindow(self):
        return self.front

    def SetForegroundWindow(self, h):
        if self.lets:
            self.front = h
        self.lets = True                   # after the Alt key it lets us
        return self.front == h

    def SetWindowPos(self, h, after, x, y, w, tall, flags):
        self.did.append(("place", h, after, x, y, w, tall))
        if not flags & 1:
            self.rect = (x, y, x + w, y + tall)

    def SetWindowPlacement(self, h, p):
        self.did.append(("back", h, p._obj.show, p._obj.normal.right))


class PaperScreen(novid_screen.ChipScreen):
    """The chip's screen, but the picture on it is a Pillow image: `part`
    is the real one."""

    def __init__(self, image):
        self.image, self.size, self.levels = image, image.size, 5
        self.room = (1024, 1024)
        self.full = self.small = self.context = "there"

    def wait(self, seconds):
        return True

    def call(self, obj, index, types, *args, result=None):
        if index == 46:                    # CopySubresourceRegion
            level, box = args[6], args[7]._obj
            w, h = (max(1, v >> level) for v in self.size)
            if not (box.left < box.right <= w and box.top < box.bottom <= h):
                return None                # Windows copies nothing then
            self.cut = self.image.resize((w, h), 4).crop(
                (box.left, box.top, box.right, box.bottom))
        elif index == 14:                  # Map
            self.raw = self.cut.convert("RGBA").tobytes("raw", "BGRA")
            m = args[4]._obj
            m.data = ctypes.cast(ctypes.c_char_p(self.raw), ctypes.c_void_p)
            m.pitch = self.cut.width * 4
        return 0


class TestScreenPart(unittest.TestCase):
    """What the PSP gets of a window that does not lie on the screen as a
    whole: 23 December 2026, 23:11, 23:45 and 00:23, the end of the view."""

    def setUp(self):
        from PIL import Image
        wide = Image.linear_gradient("L").rotate(90)       # 0 left, 255 right
        self.screen = Image.merge("RGB", [c.resize((2160, 1440)) for c in (
            wide, Image.linear_gradient("L"), Image.new("L", (256, 256), 200))])
        self.chip = PaperScreen(self.screen)
        patch = mock.patch.object(novid_screen, "_call", self.chip.call)
        patch.start()
        self.addCleanup(patch.stop)

    def look(self, left, top, w=1200, h=680):
        box = relay.screen_box((w, h), 500, 500, 1)
        box = (left + box[0], top + box[1]) + tuple(box[2:])
        desk = types.SimpleNamespace(chip=self.chip, had=None)
        return live.Desk.look(desk, box, 0), box

    def check(self, left, top, w=1200, h=680):
        """Every spot of the PSP's picture shows what lies there on the
        Toughbook, or black where its screen ends."""
        got, (bx, by, vw, vh, dw, dh) = self.look(left, top, w, h)
        self.assertEqual(got.size, (480, 272))
        for x in range(8, 480, 29):
            for y in range(8, 272, 23):
                sx = bx + (x + 0.5 - (480 - dw) // 2) * vw / dw
                sy = by + (y + 0.5 - (272 - dh) // 2) * vh / dh
                if min(sx, sy) > 12 and sx < 2148 and sy < 1428:
                    want = self.screen.getpixel((int(sx), int(sy)))
                elif sx < -12 or sy < -12 or sx > 2172 or sy > 1452:
                    want = (0, 0, 0)
                else:
                    continue               # the edge itself
                near = max(abs(a - b) for a, b in zip(got.getpixel((x, y)),
                                                      want))
                self.assertLess(near, 9, (left, top, x, y))

    def test_as_always(self):
        self.check(960, 220)
        self.check(0, 0, 2160, 1440)

    def test_partly_beside_the_screen(self):
        for left, top in ((1500, 220), (-500, 100), (960, 1100), (960, -300),
                          (1700, 1300), (-900, -500)):
            with self.subTest(left=left, top=top):
                self.check(left, top)

    def test_wholly_beside_the_screen(self):
        for left, top in ((2160, 0), (2500, 100), (960, 1440), (960, 1610),
                          (-1200, 0), (0, -680), (-32000, -32000)):
            with self.subTest(left=left, top=top):
                got, _ = self.look(left, top)
                self.assertEqual(got.getextrema(), ((0, 0),) * 3)


class TestStage(unittest.TestCase):
    def setUp(self):
        self.song = live.beside("novid_song")
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir)
        self.mark = os.path.join(self.dir, "novid_song.place")
        self.user, self.there = FakeUser(), 42
        patch = mock.patch.object(self.song.Stage, "AFTER", 0.3)
        patch.start()
        self.addCleanup(patch.stop)
        patch = mock.patch.object(self.song.Stage, "AGAIN", 0.05)
        patch.start()
        self.addCleanup(patch.stop)

    def stage(self):
        return self.song.Stage(self.mark, self.user, lambda: self.there)

    def test_in_front_and_back_again(self):
        s, u = self.stage(), self.user
        self.assertIsNone(s.spot())                # nobody looks
        self.assertEqual([d for d in u.did if d[0] == "place"], [])
        u.lets = False
        s.enter()
        self.assertEqual(s.spot(), (960, 0, 1200, 900))
        self.assertIn(("place", 42, -1, 960, 0, 1200, 900), u.did)
        self.assertEqual(u.front, 42)              # only with the Alt key
        self.assertEqual([d[3] for d in u.did if d[0] == "keybd_event"],
                         [0, 2])
        self.assertTrue(os.path.exists(self.mark))
        n = len(u.did)
        s.spot()
        self.assertEqual([d for d in u.did[n:] if d[0] == "place"], [])
        s.leave()                                  # gone for a moment
        time.sleep(0.1)
        s.enter()
        time.sleep(0.5)
        self.assertEqual([d for d in u.did if d[0] == "back"], [])
        s.leave()
        time.sleep(0.6)
        self.assertIn(("back", 42, 4, 1479), u.did)
        self.assertEqual([d[2] for d in u.did if d[0] == "place"][-2:],
                         [-2, 1])                  # not on top, but behind
        self.assertFalse(os.path.exists(self.mark))

    def test_another_window_lies_over_it(self):
        s, u = self.stage(), self.user
        self.assertTrue(s.front())                 # not there: all is shown
        s.enter()
        s.spot()
        place = u.SetWindowPos

        def on_top(h, after, *more):
            place(h, after, *more)
            u.under = h if after == -1 else u.under
        u.SetWindowPos, u.under, u.front, n = on_top, 99, 99, len(u.did)
        self.assertFalse(s.front())                # that press only for this
        self.assertIn(("place", 42, -1, 0, 0, 0, 0), u.did[n:])
        self.assertEqual(u.rect, (960, 0, 2160, 900))      # it did not move
        self.assertEqual(u.front, 42)
        n = len(u.did)
        self.assertTrue(s.front())
        self.assertTrue(s.front(True))
        self.assertEqual([d for d in u.did[n:] if d[0] == "place"], [])
        u.front = 99                               # seen, but the keys go to
        self.assertTrue(s.front())                 # another one: they wait
        self.assertEqual(u.front, 99)              # until it has them
        self.assertTrue(s.front(True))
        self.assertEqual(u.front, 42)
        u.SetForegroundWindow = lambda h: 0        # Windows says no
        u.front = 99
        t = time.monotonic()
        self.assertFalse(s.front(True))
        self.assertLess(time.monotonic() - t, 1.5)
        s.leave()

    def test_large_and_in_front_before(self):
        self.user.rect, self.user.under = (0, 0, 2160, 1404), 42
        s = self.stage()
        s.enter()
        s.spot()
        s.leave()
        time.sleep(0.6)
        self.assertIn(("back", 42, 3, 1479), self.user.did)
        self.assertEqual([d[2] for d in self.user.did
                          if d[0] == "place"], [-1, -2])

    def test_after_a_crash(self):
        s = self.stage()
        s.enter()
        s.spot()                                   # and then the power ...
        self.user.did.clear()
        self.user.rect = (960, 0, 2160, 900)
        t = self.stage()                           # the server starts anew
        t.enter()                                  # and the PSP is back
        self.assertEqual(t.spot(), (960, 0, 1200, 900))
        t.leave()
        time.sleep(0.6)
        self.assertEqual([d for d in self.user.did if d[0] == "back"],
                         [("back", 42, 4, 1479)])  # where it really was
        self.assertFalse(os.path.exists(self.mark))
        s.leave()

    def test_nobody_comes_back_after_a_crash(self):
        s = self.stage()
        s.enter()
        s.spot()
        self.stage()
        time.sleep(0.6)
        self.assertIn(("back", 42, 4, 1479), self.user.did)

    def test_put_away_by_somebody_at_the_toughbook(self):
        """It lies over their work, so they make it small or push it down.
        It stays there until the PSP wants something from it."""
        away = self.song.PUT_AWAY
        for how in ("small", "hidden", "down", "right"):
            with self.subTest(how=how):
                u = self.user = FakeUser()
                s = self.stage()
                s.enter()
                self.assertEqual(s.spot(), (960, 0, 1200, 900))
                n = len(u.did)
                if how == "small":
                    u.small = True
                elif how == "hidden":
                    u.IsWindowVisible = lambda h: 0
                else:
                    u.rect = (960, 1390, 2160, 2290) if how == "down" else \
                        (2100, 0, 3300, 900)
                time.sleep(0.1)
                for _ in range(4):
                    self.assertEqual(s.spot(), away)
                    time.sleep(0.03)
                self.assertEqual([d for d in u.did[n:] if d[0] in (
                    "place", "ShowWindowAsync")], [])     # nobody fights
                show = u.ShowWindowAsync

                def shown(h, what):
                    u.small, u.IsWindowVisible = False, lambda h: 1
                    return show(h, what)
                u.ShowWindowAsync, u.under = shown, 42
                self.assertFalse(s.front())        # that press only for this
                self.assertEqual(s.spot(), (960, 0, 1200, 900))
                self.assertTrue(s.front())
                u.small = True                     # and once more, but now a
                self.assertEqual(s.spot(), away)   # new view begins
                s.leave()
                self.assertTrue(s.enter())
                time.sleep(0.1)
                self.assertEqual(s.spot(), away)
                self.assertFalse(s.front())
                self.assertEqual(s.spot(), (960, 0, 1200, 900))
                s.leave()
                time.sleep(0.5)
                self.assertFalse(os.path.exists(self.mark))
                self.assertFalse(s.enter())        # nobody put it away
                self.assertEqual(s.spot(), (960, 0, 1200, 900))
                s.leave()
                time.sleep(0.5)

    def test_put_away_and_then_a_gap(self):
        """Neither a restart of the server nor a longer break of the Wi-Fi
        lays the window over their work again."""
        u, away = self.user, self.song.PUT_AWAY
        s = self.stage()
        self.assertFalse(s.enter())
        self.assertEqual(s.spot(), (960, 0, 1200, 900))
        u.rect = (960, 1390, 2160, 2290)
        self.assertEqual(s.spot(), away)
        s = self.stage()                           # the server starts anew
        n = len(u.did)
        self.assertTrue(s.enter())
        self.assertEqual(s.spot(), away)
        self.assertEqual([d for d in u.did[n:] if d[0] == "place"], [])
        s.leave()
        time.sleep(0.5)                            # it goes back meanwhile
        self.assertFalse(os.path.exists(self.mark))
        u.rect, n = (0, 504, 1474, 1404), len(u.did)
        self.assertTrue(s.enter())                 # and the PSP comes again
        self.assertEqual(s.spot(), away)
        self.assertEqual([d for d in u.did[n:] if d[0] == "place"], [])
        self.assertFalse(s.front())                # X
        self.assertEqual(s.spot(), (960, 0, 1200, 900))
        self.assertTrue(s.front() or u.under != 42)
        u.rect = (960, 1390, 2160, 2290)
        self.assertEqual(s.spot(), away)
        s.leave()
        time.sleep(0.5)
        with mock.patch.object(self.song.Stage, "QUIET", 0.05):
            self.assertFalse(s.enter())            # that was long ago
            time.sleep(0.1)
            self.assertEqual(s.spot(), (960, 0, 1200, 900))
        s.leave()
        self.there = None                          # Spotify was closed
        s.quiet = True
        self.assertFalse(s.front())
        self.assertIsNone(s.hwnd)
        time.sleep(0.5)

    def test_put_away_stays_out_of_the_way(self):
        """The PSP has gone, and they still work there: the window does not
        pop up now, but is where it was when they open it."""
        for rect, show, off in (((0, 504, 1474, 1404), 4, "small"),
                                ((0, 0, 2160, 1404), 6, "small"),
                                ((0, 0, 2160, 1404), 6, "down")):
            with self.subTest(show=show, off=off):
                u, kept = FakeUser(), []
                self.user, u.rect = u, rect
                u.SetWindowPlacement = lambda h, p: kept.append(
                    (p._obj.show, p._obj.flags, p._obj.normal.right))
                s = self.stage()
                s.enter()
                self.assertEqual(s.spot(), (960, 0, 1200, 900))
                u.small = off == "small"
                u.rect = u.rect if u.small else (960, 1390, 2160, 2290)
                self.assertEqual(s.spot(), self.song.PUT_AWAY)
                s.leave()
                time.sleep(0.5)
                self.assertEqual(kept, [(7, show, 1479)])
                self.assertFalse(os.path.exists(self.mark))
                self.assertTrue(s.enter())
                s.leave()
                time.sleep(0.5)
        u = self.user = FakeUser()                 # closed for good
        s = self.stage()
        s.enter()
        s.spot()
        u.IsWindowVisible, self.there = lambda h: 0, None
        s.leave()
        time.sleep(0.5)
        self.assertEqual([d for d in u.did if d[0] == "back"], [])
        self.assertTrue(s.enter())                 # X opens it again
        self.assertEqual(s.spot(), self.song.PUT_AWAY)
        self.assertFalse(s.front())
        self.assertIsNone(s.spot())
        s.leave()
        time.sleep(0.5)

    def test_a_slow_computer_is_not_somebody(self):
        """It takes its time until the window is there: no reason to give up."""
        u = self.user
        u.small = True
        s = self.stage()
        s.enter()
        self.assertIsNone(s.spot())
        time.sleep(0.1)
        self.assertIsNone(s.spot())
        self.assertEqual(len([d for d in u.did
                              if d[0] == "ShowWindowAsync"]), 2)
        u.small = False
        self.assertEqual(s.spot(), (960, 0, 1200, 900))
        s.leave()

    def test_not_open_yet(self):
        self.there = None
        s = self.stage()
        s.enter()
        self.assertIsNone(s.spot())
        self.there = 42
        time.sleep(0.1)
        self.assertEqual(s.spot(), (960, 0, 1200, 900))
        s.leave()


class ChipDesk(FakeDesk):
    """A desk whose graphics chip says when something changed."""

    chip = "here"

    def __init__(self):
        super().__init__()
        self.news, self.looked, self.broken = 1, 0, False
        self.same = False                  # it moves, but not in the box

    def look(self, box, seconds):
        self.looked += 1
        if self.broken:
            raise OSError("AcquireNextFrame: 0x887A0026")
        if self.same:
            time.sleep(0.004)
            return self.base.copy()
        if self.news == self.n and box == self.had:
            time.sleep(seconds)
            return None
        self.n, self.had = self.news, box
        img = self.base.copy()
        img.paste((255, 0, 0), (self.n * 7 % 400, 100,
                                self.n * 7 % 400 + 30, 130))
        return img


class TestDeskChip(LinkTestBase):
    def setUp(self):
        super().setUp()
        self.fake = base.FakeScreen()
        self.srv.relay.screen.source = self.fake
        self.desk = ChipDesk()
        for thing, name, new in (
                (live, "Desk", lambda: self.desk),
                (relay.ScreenShare, "_note", lambda s: None)):
            patch = mock.patch.object(thing, name, new)
            patch.start()
            self.addCleanup(patch.stop)
        self.srv.relay.cfg.change({"web_enabled": True,
                                   "screen_enabled": True})

    def test_a_change_comes_at_once_and_rest_costs_nothing(self):
        p = self.psp()
        self.assertEqual(p.live("src=desk"), 200, p.data)
        self.assertTrue(p.until(lambda: len(p.pictures) >= 2), p.bye)
        p.step(1.2)                        # the sharp one came, then silence
        n = len(p.pictures)
        p.step(1.0)
        self.assertEqual(len(p.pictures), n)
        took = []
        for _ in range(12):
            n, start = len(p.pictures), time.monotonic()
            self.desk.news += 1
            while len(p.pictures) == n and time.monotonic() - start < 2:
                p.step(0.002)
            took.append(time.monotonic() - start)
            p.step(0.12)
        print("\nfrom the change to the PSP: %.0f ms mid, %.0f ms worst" % (
            sorted(took)[6] * 1e3, max(took) * 1e3))
        self.assertLess(sorted(took)[6], 0.06)
        n = len(p.pictures)                # the Toughbook's own mouse moves
        self.desk.at = (0.25, 0.25)
        self.assertTrue(p.until(lambda: len(p.pictures) > n, 2))
        n = len(p.pictures)                # another part: at once as well
        p.do("view 100 100 300")
        self.assertTrue(p.until(lambda: len(p.pictures) > n, 2))

    def test_what_moves_elsewhere_does_not_silence_it(self):
        """zoomed in on a quiet corner while a film runs beside it: the PSP
        still hears that the Toughbook is there, gets the sharp picture, and
        the view ends at once when it leaves"""
        self.desk.same = True
        p = self.psp()
        self.assertEqual(p.live("src=desk"), 200, p.data)
        self.assertTrue(p.until(lambda: len(p.pictures) >= 1), p.bye)
        p.step(5)
        self.assertEqual(p.stills, 1)
        self.assertGreaterEqual(p.alive, 1)
        p.close()
        end = time.monotonic() + 2
        while self.srv.relay.views and time.monotonic() < end:
            time.sleep(0.01)
        self.assertFalse(self.srv.relay.views)

    def test_fast_changes_stay_at_the_limit(self):
        p = self.psp()
        self.assertEqual(p.live("src=desk"), 200, p.data)
        self.assertTrue(p.until(lambda: len(p.pictures) >= 1), p.bye)
        n, start = len(p.pictures), time.monotonic()
        while time.monotonic() - start < 3:
            self.desk.news += 1            # far more than the PSP can show
            p.step(0.004)
        rate = (len(p.pictures) - n) / 3
        print("\n%.1f pictures a second" % rate)
        self.assertGreater(rate, 20)
        self.assertLess(rate, 31)

    def test_a_password_window_never_shows(self):
        p = self.psp()
        self.assertEqual(p.live("src=desk"), 200, p.data)
        self.assertTrue(p.until(lambda: len(p.pictures) >= 2), p.bye)
        self.fake.windows = ["Unlock password manager"]
        self.assertTrue(p.until(lambda: p.state.get("hide") == "password", 5),
                        p.state)
        p.step(0.3)
        n = len(p.pictures)
        for _ in range(10):                # it changes all the time
            self.desk.news += 1
            p.step(0.1)
        self.assertEqual(len(p.pictures), n)
        self.fake.windows = ["Notes"]      # and nothing changes afterwards
        self.assertTrue(p.until(lambda: p.state.get("hide") == "", 5))
        self.assertTrue(p.until(lambda: len(p.pictures) > n, 3))

    def test_an_app_without_pictures_hears_what_to_press(self):
        def entry(title):
            return [{"id": "a", "title": title, "author": "", "category": "",
                     "size_kb": 1, "url": "x", "license_note": "",
                     "icon_url": ""}]
        for app, title, told in (
                ("ANY ENGINE 6.1", "ANY Engine v6.2", False),
                ("ANY ENGINE 6.0", "Another game", False),
                ("", "ANY Engine v6.1", False),
                ("ANY ENGINE 5.2", "ANY Engine v6.2", True),
                ("ANY ENGINE 6.0", "ANY Engine v6.1", True)):
            self.srv.relay.tell(app_fetched="")
            with mock.patch.object(self.srv.relay, "catalog",
                                   lambda: entry(title)):
                words = self.srv.relay.old_app(app)
                self.assertEqual(bool(words), told, (app, title))
                if told:
                    self.assertIn("GAMES", words[0])
                    self.srv.relay.tell(app_fetched=title.split("v")[-1])
                    words = self.srv.relay.old_app(app)
                    self.assertNotIn("GAMES", words[0])
                    self.assertIn("Leave this app: PS button", words[0])
                self.assertTrue(all(len(t) < (190 if i == 0 else 60)
                                    for i, t in enumerate(words)))
        with mock.patch.object(self.srv.relay, "catalog",
                               lambda: entry("ANY Engine v6.1")):
            # 6.0 confirms pictures that it cannot show: the reason stays
            # on its screen; a newer app is left alone
            for app, told in (("ANY ENGINE 6.0", True),
                              ("ANY ENGINE 6.1", False)):
                p = self.psp()
                self.assertEqual(p.live("src=desk", app=app), 200)
                self.desk.news += 1
                self.assertEqual(p.until(lambda: p.bye is not None, 7), told)
                if told:
                    self.assertIn("PS button", p.bye)
                p.close()

    def test_a_waiting_version_is_named_on_the_picture(self):
        rows = [{"id": "x-1", "title": "ANY Engine v6.2", "author": "",
                 "category": "", "size_kb": 1, "url": "x",
                 "license_note": "", "icon_url": ""}]
        with mock.patch.object(self.srv.relay, "catalog", lambda: rows):
            for app, want in (("ANY ENGINE 6.1", True), ("ANY ENGINE 6.2", False),
                              ("ANY ENGINE 6.0", False), ("", False)):
                words = self.srv.relay.newer_app(app)
                self.assertEqual(bool(words), want, app)
                self.assertLess(len(words), 56)
            p = self.psp()
            self.assertEqual(p.live("src=desk", app="ANY ENGINE 6.1"), 200)
            self.assertTrue(p.until(lambda: any("6.2 is ready" in s[1]
                                                for s in p.said), 6), p.said)
            n = len(p.pictures)
            self.desk.news += 1            # and the view simply goes on
            self.assertTrue(p.until(lambda: len(p.pictures) > n, 3))
            self.assertIsNone(p.bye)
            p.close()

    def test_the_version_on_its_list_was_replaced(self):
        """6.2 read its list in the morning, with 6.3; in the evening 6.3 is
        gone and 6.4 is there: "update now" has to work all the same"""
        rows = [{"id": "any-engine-6-1-aaaaaa", "title": "ANY Engine v6.1"},
                {"id": "any-engine-6-4-bbbbbb", "title": "ANY Engine v6.4"},
                {"id": "a-game-cccccc", "title": "A game"}]
        r = self.srv.relay
        with mock.patch.object(r, "catalog", lambda: rows):
            for asked, got in (("any-engine-6-3-cb7867", 1),
                               ("any-engine-6-1-aaaaaa", 0),
                               ("any-engine-6-4-bbbbbb", 1),
                               ("a-game-cccccc", 2)):
                self.assertIs(r.entry(asked), rows[got], asked)
            for asked in ("a-game-dddddd", "", "any-engine"):
                with self.assertRaises(relay.RelayError):
                    r.entry(asked)
        with mock.patch.object(r, "catalog", lambda: rows[2:]), \
                self.assertRaises(relay.RelayError):
            r.entry("any-engine-6-3-cb7867")

    def test_the_list_and_the_chat_say_it_too(self):
        """6.0 fetched the new version four times and was never left"""
        rows = [{"id": "x-1", "title": "ANY Engine v6.2", "author": "",
                 "category": "homebrew", "size_kb": 1, "url": "x",
                 "license_note": "", "icon_url": ""},
                {"id": "x-2", "title": "A game", "author": "",
                 "category": "homebrew", "size_kb": 1, "url": "x",
                 "license_note": "", "icon_url": ""}]
        r = self.srv.relay
        r.tell(app_fetched="6.1")

        def ask(method, path, app, body=b""):
            p = self.psp()
            p.sock.sendall(("%s %s HTTP/1.0\r\nX-AE-App: %s\r\n"
                            "Content-Length: %d\r\n\r\n" % (
                                method, path, app, len(body))).encode() + body)
            got = b""
            while True:
                try:
                    more = p.sock.recv(65536)
                except OSError:
                    more = b""
                if not more:
                    return got.decode().partition("\r\n\r\n")[2]
                got += more
        with mock.patch.object(r, "catalog", lambda: rows):
            got = ask("GET", "/catalog", "ANY ENGINE 6.1").split("\n")
            self.assertEqual((got[0], got[1], len(got)), ("OK", "3", 6), got)
            row = got[2].split("|")
            self.assertEqual(row[:4], ["new-version", "6.2: SETUP, Update, X",
                                       "the new version is ready", "update"])
            self.assertLess(max(map(len, row)), 29)      # more has no room
            self.assertTrue(got[3].startswith("x-1|ANY Engine v6.2|"))
            for path in ("/get/manifest", "/get/file", "/game/info"):
                self.assertTrue(ask("GET", path + "?id=new-version",
                                    "ANY ENGINE 6.1").startswith(
                    "ERR Version 6.2 is ready: SETUP page, Update, X"))
                self.assertIn("unknown", ask("GET", path + "?id=new-version",
                                             "ANY ENGINE 6.2"))
            for app in ("ANY ENGINE 6.2", "ANY ENGINE 5.2", ""):
                got = ask("GET", "/catalog", app).split("\n")
                self.assertEqual((got[1], len(got)), ("2", 5), got)
                self.assertNotIn("new-version", "".join(got))
        with mock.patch.object(r, "catalog", lambda: rows), \
                mock.patch.object(r.claude, "ask", lambda *a: "[X] Hello."), \
                mock.patch.object(relay.Handler, "_game", lambda s, q: (
                    r, rows[int(q["id"][0][-1]) - 1],
                    {"folder": "F", "files": [{"path": "a", "size": 1}]}, "")):
            for app, told in (("ANY ENGINE 6.0", True),
                              ("ANY ENGINE 6.1", False)):
                got = ask("GET", "/catalog", app)
                self.assertEqual("v6.1 is on the card: PS button" in got, told)
                self.assertEqual("ANY Engine v6.2" in got, not told)
                self.assertIn("A game", got)
                got = ask("GET", "/get/manifest?id=x-1", app)
                self.assertEqual(got.startswith("ERR it is on the card. PS "),
                                 told, got)
                self.assertLess(len(got), 100)
                self.assertTrue(ask("GET", "/get/manifest?id=x-2",
                                    app).startswith("OK\nF"))
                got = " ".join(ask("POST", "/claude", app, b"hello").split())
                self.assertIn("Hello.", got)
                self.assertEqual("Then in the PSP menu: Game, Memory Stick, "
                                 "ANY Engine v6.1." in got, told, got)

    def test_sign_in_screen_and_back(self):
        p = self.psp()
        self.assertEqual(p.live("src=desk"), 200, p.data)
        self.assertTrue(p.until(lambda: len(p.pictures) >= 2), p.bye)
        self.desk.broken = True
        p.step(1.5)
        self.assertIsNone(p.bye)
        n = len(p.pictures)
        self.desk.had, self.desk.broken = None, False
        self.desk.news += 1
        self.assertTrue(p.until(lambda: len(p.pictures) > n, 3))
        self.desk.broken = True
        self.assertTrue(p.until(lambda: p.bye is not None, 12))
        self.assertIn("cannot be read", p.bye)


class TestStatus(LinkTestBase):
    def test_status_file(self):
        """What the home screen of this computer may read about the PSP."""
        path = os.path.join(self.srv.relay.base, "logs", "psp_status.json")

        def got():
            try:
                with open(path) as f:
                    return json.load(f)
            except (OSError, ValueError):
                return {}
        r = self.srv.relay
        ours, theirs = socket.socketpair()
        self.addCleanup(theirs.close)
        t = threading.Thread(target=r.show, args=(
            "psp-1", ours, Still(), 0, None, "web"), daemon=True)
        t.start()
        end = time.monotonic() + 5
        while got().get("now") != "web" and time.monotonic() < end:
            time.sleep(0.05)
        self.assertEqual(got()["now"], "web")
        note = (b"note 12.5 pictures a second, 11 ms each, chip 1, bad 0, "
                b"sound 0 ms, gaps 0, battery 64+")
        theirs.sendall(live.REC.pack(live.DO, 0, 0, len(note)) + note)
        while got().get("battery") != 64 and time.monotonic() < end:
            time.sleep(0.05)
        now = got()
        self.assertEqual((now["battery"], now["charging"],
                          now["pictures_a_second"]), (64, True, 12.5))
        self.assertLess(abs(now["seen"] - time.time()), 5)
        theirs.close()
        t.join(8)
        self.assertEqual(got()["now"], "")
        self.assertLessEqual(set(got()), {
            "now", "seen", "seen_text", "battery", "charging", "address",
            "protected", "pictures_a_second"})


class TestSwap(unittest.TestCase):
    """Windows does not let a file go while somebody reads it."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.new, self.old = (os.path.join(tmp.name, n) for n in ("new", "old"))
        for path in (self.new, self.old):
            with open(path, "w") as f:
                f.write(os.path.basename(path))

    def test_a_reader_goes_away(self):
        reader = open(self.old)
        timer = threading.Timer(0.3, reader.close)
        timer.start()
        self.addCleanup(timer.join)
        live.swap(self.new, self.old)
        with open(self.old) as f:
            self.assertEqual(f.read(), "new")

    def test_a_few_tries_and_no_more(self):
        real, tries = os.replace, []

        def busy(new, old):
            tries.append(new)
            if len(tries) < 4:
                raise PermissionError(13, "Access denied")
            real(new, old)
        with mock.patch.object(live.os, "replace", busy), \
                mock.patch.object(live.time, "sleep") as waits:
            live.swap(self.new, self.old)
        self.assertEqual((len(tries), waits.call_count), (4, 3))
        with mock.patch.object(live.os, "replace", side_effect=PermissionError) as never, \
                mock.patch.object(live.time, "sleep"):
            self.assertRaises(PermissionError, live.swap, self.new, self.old)
        self.assertEqual(never.call_count, 8)


class TestLists(LinkTestBase):
    def test_sites(self):
        with open(os.path.join(self.srv.relay.base, "sites.txt"), "w") as f:
            f.write("# kind|group|name|since|what|address\n"
                    "games|PSP|One|1998|Puzzles, racing|https://one.example/\n"
                    "films|Free|Two|2001|Old films|https://two.example/\n"
                    "games|bad line\n")
        body = self.psp().ask("GET", "/sites?kind=games")[1].decode()
        self.assertEqual(body.strip().split("\n"), [
            "OK", "1", "PSP|One|1998|Puzzles, racing|https://one.example/"])
        self.assertEqual(self.psp().ask("GET", "/sites")[1].split(b"\n")[1],
                         b"2")

    def test_versions_of_the_app_come_from_one_folder(self):
        r = self.srv.relay
        self.assertEqual(r.versions(), [])
        with open(r.catalog_path, "a") as f:   # somebody wrote it into the list
            f.write("bad,ANY Engine v99.9,,homebrew,1,https://evil.example/x"
                    ".zip,,\nbad2,any  engine V88.8,,homebrew,1,kept:x-aaaaaa."
                    "zip,,\n")
        top = os.path.join(r.base, "app-update")
        os.makedirs(top)
        for name, title in (("ANY_ENGINE_6.3.zip", "ANY Engine v6.3"),
                            ("ANY_ENGINE_6.4.zip", "ANY Engine v6.4"),
                            ("game.zip", "Some Game")):
            with zipfile.ZipFile(os.path.join(top, name), "w") as z:
                z.writestr("PSP/GAME/ANY_ENGINE/EBOOT.PBP", tiny_pbp(title))
        with open(os.path.join(top, "half.zip"), "wb") as f:
            f.write(b"PK\3\4")
        body = self.psp().ask("GET", "/catalog")[1].decode()
        self.assertEqual(body.count("ny"), 1, body)
        self.assertRegex(body, r"any-engine-6-4-[0-9a-f]{6}\|ANY Engine v6\.4")
        self.assertIn("6.4 is ready", r.newer_app("ANY ENGINE 6.2"))
        self.assertEqual(r.newer_app("ANY ENGINE 6.4"), "")
        ident = r.versions()[0]["id"]
        for asked in (ident, "any-engine-6-3-cb7867"):
            status, body = self.psp().ask("GET", "/get/manifest?id=" + asked)
            self.assertEqual(status, 200, body)
            self.assertIn(b"ANY_ENGINE", body)
        for gone in ("ANY_ENGINE_6.4.zip", "ANY_ENGINE_6.3.zip"):
            os.remove(os.path.join(top, gone))
        self.assertEqual(r.versions(), [])
        with open(os.path.join(top, "EBOOT 6.5.PBP"), "wb") as f:
            f.write(tiny_pbp("ANY Engine v6.5"))    # just as it was built
        body = self.psp().ask("GET", "/get/manifest?id=" +
                              r.versions()[0]["id"])[1].decode()
        self.assertEqual(body.split("\n")[:3], ["OK", "ANY_ENGINE", "1"])

    def test_new_key_and_new_installation(self):
        r = self.srv.relay
        self.assertIs(r.cfg.get("link_only"), False)       # as it was
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "config.json")
            self.assertIs(relay.Config(path).get("link_only"), True)
            self.assertIs(relay.Config(path).get("link_only"), True)
        old = Psp(self.port)
        self.assertEqual(old.ask("GET", "/ping")[0], 200)
        with mock.patch.dict(os.environ, {"AE_RELAY_CONFIG": r.cfg.path}), \
                contextlib.redirect_stdout(io.StringIO()) as said:
            self.assertEqual(relay.main(["new-key"]), 0)
        key = said.getvalue().split()[-1]
        self.assertNotEqual(key, KEY)
        self.assertEqual(self.psp().ask("GET", "/ping")[0], 200)  # its own key
        with self.assertRaises((ssl.SSLError, OSError)):
            Psp(self.port).ask("GET", "/ping")
        self.assertEqual(r.cfg.get("pairing_key"), key)

    def test_a_removed_psp_takes_its_card_along(self):
        keys = self.srv.relay.keys
        one, two = keys.add("PSP")[0], keys.add("PSP")[0]
        cards = [self.srv.relay.cards.key_of(live.CARD_OF + i)
                 for i in (one, two)]
        self.assertTrue(all(keys.key_for(c) for c in cards))
        self.assertTrue(keys.remove(one))
        self.assertEqual([bool(keys.key_for(c)) for c in cards], [False, True])
        self.assertFalse(keys.remove(one))
        self.assertTrue(keys.remove("all"))
        os.remove(keys.path)                   # and the second copy is empty too
        self.assertEqual(live.LinkKeys(self.srv.relay.base).rows(), [])

    def test_keep_refuses_other_files(self):
        path = os.path.join(self.tmp.name, "x")
        for data, status in ((b"hello", 415), (b"PK\5\6" + b"\0" * 18, 415)):
            with open(path, "wb") as f:
                f.write(data)
            with self.assertRaises(relay.RelayError) as e:
                self.srv.relay.games.keep(path, "x.zip",
                                          self.srv.relay.catalog_path)
            self.assertEqual(e.exception.status, status)
        self.assertNotIn("x-", [r["id"][:2] for r in
                                self.srv.relay.catalog()])


def read(path):
    with open(path, "rb") as f:
        return f.read()


class TestCard(unittest.TestCase):
    def test_add_card(self):
        with tempfile.TemporaryDirectory() as tmp:
            at = os.path.join(tmp, "card", "PSP", "GAME", "ANY_ENGINE")
            os.makedirs(at)
            cfg = os.path.join(at, "config.txt")
            with open(cfg, "wb") as f:
                f.write(b"theme=noir\r\nrelay_key=abc\r\nodd line\r\n")
            keys = live.LinkKeys(tmp)
            ident = live.add_card(keys, os.path.join(tmp, "card"))
            text = read(cfg)
            self.assertIn(b"theme=noir\r\nrelay_key=abc\r\nodd line\r\n",
                          text)
            self.assertIn(b"link_id=" + ident.encode() + b"\r\n", text)
            key = text.split(b"link_key=")[1].split()[0].decode()
            self.assertEqual(keys.key_for(ident).hex(), key)
            again = live.add_card(keys, os.path.join(tmp, "card"), "10.0.0.9")
            text = read(cfg)
            self.assertEqual(text.count(b"link_id="), 1)
            self.assertNotEqual(again, ident)
            self.assertEqual(keys.key_for(ident), b"")    # the old one is off
            self.assertIn(b"relay_ip=10.0.0.9\r\n", text)

    def test_a_card_that_was_never_used(self):
        with tempfile.TemporaryDirectory() as tmp:
            card = os.path.join(tmp, "card")
            keys = live.LinkKeys(tmp)
            with self.assertRaises(OSError):              # the wrong drive
                live.add_card(keys, card, "10.0.0.9")
            self.assertEqual(keys.rows(), [])
            self.assertFalse(os.path.exists(card))
            at = os.path.join(card, "PSP", "GAME", "ANY_ENGINE")
            os.makedirs(at)
            ident = live.add_card(keys, card, "10.0.0.9")
            text = read(os.path.join(at, "config.txt")).decode()
            self.assertEqual(text, "relay_ip=10.0.0.9\nrelay_key=\n"
                             "link_id=%s\nlink_key=%s\n" % (
                                 ident, keys.key_for(ident).hex()))
            self.assertEqual(os.listdir(at), ["config.txt"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
