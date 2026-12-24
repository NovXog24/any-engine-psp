"""Voice on the PSP, the list that never forgets, and why somebody was not let in.  python3 -m unittest test_voice"""
import json
import os
import socket
import ssl
import struct
import sys
import tempfile
import time
import unittest
import wave

import test_novid_live as t

relay, live, voice = t.relay, t.live, t.relay.voice
SPOKEN = os.path.join(os.environ.get("SPOKEN", ""), "")      # recordings, see ears/README.md
sys.path.insert(0, os.path.join(t.relay.HERE, "ears"))


def pack(pcm):
    """sound as the PSP sends it: blocks of 512 values, 4 bits each"""
    from novid_ears import STEP
    move, out, v, i = (-1, -1, -1, -1, 2, 4, 6, 8), bytearray(), 0, 0
    pcm, steps = pcm[:len(pcm) // 512 * 512].tolist(), STEP.tolist()
    for a in range(0, len(pcm), 512):
        out += struct.pack("<hBB", v, i, 0)
        acc = 0
        for k in range(512):
            step, d, c = steps[i], pcm[a + k] - v, 0
            up = step >> 3
            if d < 0:
                c, d = 8, -d
            for bit in (4, 2, 1):
                if d >= step:
                    c |= bit
                    d -= step
                    up += step
                step >>= 1
            v = max(-32768, min(32767, v - up if c & 8 else v + up))
            i = max(0, min(88, i + move[c & 7]))
            if k & 1:
                out.append(acc | c)
            else:
                acc = c << 4
    return bytes(out)


def packed(name):
    import numpy as np
    with wave.open(SPOKEN + name + ".wav") as w:
        return pack(np.frombuffer(w.readframes(w.getnframes()), np.int16))


class FakeEars(voice.Ears):
    """an engine that says what it is told, for the ways that need no model"""
    SCRIPT = r'''
import json, struct, sys, time
print(json.dumps({"ready": 5}), flush=True)
got = 0
while True:
    h = sys.stdin.buffer.read(9)
    if len(h) < 9: break
    n, k, size = struct.unpack("<IBI", h)
    d = sys.stdin.buffer.read(size)
    if k == 1: got += size
    if k in (2, 4):
        if %(die)r and k == 4: sys.exit(1)
        print(json.dumps({"n": n, "end": k == 4, "text": %(text)r, "err": %(err)r, "peak": %(peak)d, "seconds": got / 260 * 512 / 22050, "ms": 3}), flush=True)
'''

    def say(self, text="", err="", die=False, peak=9000):
        self.dir = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.program = os.path.join(self.dir.name, "e.py")
        self.base = self.dir.name
        with open(self.program, "w") as f:
            f.write(self.SCRIPT % dict(text=text, err=err, die=die, peak=peak))

    def missing(self):
        return ""

    def python(self):
        return sys.executable


class Base(t.LinkTestBase):
    def setUp(self):
        super().setUp()
        self.lines = []
        self.srv.relay.note = self.lines.append

    def open(self, place="page", who=None):
        p = self.psp(*(who or ()))
        p.request("GET", "/voice?rate=22050&for=" + place)
        while b"\r\n\r\n" not in p.data:
            more = p.sock.recv(65536)
            if not more:
                raise EOFError(p.data)
            p.data += more
        head, _, p.data = p.data.partition(b"\r\n\r\n")
        return p, int(head.split()[1])

    def record(self, p, seconds):
        """the next record, or None at the end"""
        p.sock.settimeout(max(0.1, seconds))
        while True:
            if len(p.data) >= 8:
                kind, flags, number, size = voice.REC.unpack_from(p.data)
                if len(p.data) >= 8 + size:
                    body, p.data = p.data[8:8 + size], p.data[8 + size:]
                    return kind, flags, number, body
            try:
                more = p.sock.recv(65536)
            except OSError:
                return None
            if not more:
                return None
            p.data += more

    def talk(self, p, blocks, facts="loud=9000\nlost=0\ngain=4096\n", pace=0.0):
        for k in range(0, len(blocks), 260):
            p.sock.sendall(voice.REC.pack(22, 0, 0, 260) + blocks[k:k + 260])
            if pace:
                time.sleep(pace)
        f = facts.encode()
        p.sock.sendall(voice.REC.pack(23, 0, 0, len(f)) + f)

    def book(self, n):
        """the log's lines about talking, at least n: the last one comes a moment after the words"""
        end = time.monotonic() + 5
        while True:
            got = [l for l in self.lines if l.startswith("voice")]
            if len(got) >= n or time.monotonic() > end:
                return got
            time.sleep(0.02)

    def words(self, p, seconds=20):
        """what comes back: every state, then how it ended"""
        out, end = [], time.monotonic() + seconds
        while time.monotonic() < end:
            r = self.record(p, end - time.monotonic())
            if r is None:
                break
            if r[0] == voice.STATE:
                d = dict(l.split("=", 1) for l in r[3].decode().splitlines())
                out.append(d)
                if d.get("final"):
                    break
            elif r[0] == voice.BYE:
                out.append({"bye": r[3].decode()})
                break
        return out


class TestRules(Base):
    def setUp(self):
        super().setUp()
        self.ears = self.srv.relay.ears = FakeEars(self.srv.relay.base)
        self.ears.say("Open YouTube.")
        self.addCleanup(self.ears.stop)

    def test_only_over_the_protected_link(self):
        status, *_ = self.req("GET", "/voice?for=chat")
        self.assertEqual(status, 403)

    def test_the_engine_is_awake_before_the_first_word(self):
        ask = lambda app: self.psp().ask("GET", "/ping", app=app)
        ask("ANY ENGINE 6.1")
        time.sleep(0.3)
        self.assertFalse(self.ears.running())
        self.srv.relay.cfg.data.update(voice=False)
        ask("ANY ENGINE 6.2")
        time.sleep(0.3)
        self.assertFalse(self.ears.running())
        self.srv.relay.cfg.data.update(voice=True)
        ask("ANY ENGINE 6.2")
        for _ in range(40):
            if self.ears.ready_ms:
                break
            time.sleep(0.05)
        self.assertTrue(self.ears.running() and self.ears.ready_ms)
        one = self.ears.p
        ask("ANY ENGINE 6.2")
        time.sleep(0.2)
        self.assertIs(self.ears.p, one)
        p, status = self.open()                        # and it hears as always
        self.assertEqual(status, 200)
        self.talk(p, bytes(260 * 60))
        self.assertEqual(self.words(p)[-1]["said"], "Open YouTube.")

    def test_a_wish_and_a_question(self):
        p, status = self.open()
        self.assertEqual(status, 200)
        self.talk(p, bytes(260 * 60))
        out = self.words(p)
        self.assertEqual((out[-1]["said"], out[-1]["go"], out[-1]["final"]), ("Open YouTube.", "web https://m.youtube.com/", "1"))
        self.assertNotIn("gain", out[-1])
        self.ears.stop()
        self.ears.say("Why is the sea salty?", peak=700)
        p, _ = self.open("chat")
        self.talk(p, bytes(260 * 60))
        out = self.words(p)
        self.assertEqual(out[-1]["said"], "Why is the sea salty?")
        self.assertNotIn("go", out[-1])
        self.assertEqual(out[-1]["gain"], "8192")               # too quiet: louder next time
        self.assertIn("5 words", self.book(2)[-1])
        self.assertNotIn("salty", " ".join(self.lines))         # what was said is nobody's business

    def test_words_while_talking(self):
        p, _ = self.open("chat")
        self.talk(p, bytes(260 * 90), pace=0.02)
        out = self.words(p)
        self.assertGreaterEqual(len(out), 2)
        self.assertNotIn("final", out[0])

    def test_engine_dies_and_comes_back(self):
        self.ears.say("x", die=True)
        p, _ = self.open("chat")
        self.talk(p, bytes(260 * 40))
        self.assertIn("stopped", self.words(p)[-1]["bye"])
        self.ears.say("Hello again.")
        p, _ = self.open("chat")
        self.talk(p, bytes(260 * 40))
        self.assertEqual(self.words(p)[-1]["said"], "Hello again.")

    def test_engine_has_a_problem(self):
        self.ears.say("", err="ValueError: broken")
        p, _ = self.open("chat")
        self.talk(p, bytes(260 * 40))
        self.assertIn("broken", self.words(p)[-1]["bye"])

    def test_the_link_breaks_while_talking(self):
        for _ in range(3):
            p, _ = self.open("chat")
            p.sock.sendall(voice.REC.pack(22, 0, 0, 260) + bytes(260))
            p.sock.close()
        time.sleep(0.4)
        p, _ = self.open("chat")
        self.talk(p, bytes(260 * 40))
        self.assertEqual(self.words(p)[-1]["said"], "Open YouTube.")

    def test_rubbish_and_second_talker(self):
        p, _ = self.open("chat")
        p.sock.sendall(voice.REC.pack(22, 0, 0, 5000) + bytes(300))
        self.assertIn("whole", self.words(p)[-1]["bye"])
        p, _ = self.open("chat")
        p.sock.sendall(voice.REC.pack(22, 0, 0, 260) + bytes(260))
        q, _ = self.open("chat")
        self.assertIn("somebody else", self.words(q)[-1]["bye"])
        self.talk(p, bytes(260 * 30))
        self.assertEqual(self.words(p)[-1]["said"], "Open YouTube.")

    def test_switched_off_and_not_there(self):
        self.srv.relay.cfg.data.update(voice=False)
        p, status = self.open()
        self.assertEqual(status, 403)
        self.srv.relay.cfg.data.update(voice=True)
        self.srv.relay.ears = voice.Ears(self.srv.relay.base)
        p, status = self.open()
        self.assertEqual(status, 503)

    def test_tidy_and_gain(self):
        for said, written in (("Open example dot com.", "Open example.com."), ("Open example d. com", "Open example.com"),
                              ("Go to my site dot org please", "Go to my site.org please"), ("The dot is red", "The dot is red")):
            self.assertEqual(voice.tidy(said), written)
        self.assertEqual([voice.better_gain(4096, p) for p in (0, 900, 9000, 32700)], [0, 8192, 0, 2730])
        self.assertEqual(voice.better_gain(16384, 900), 0)


@unittest.skipUnless(SPOKEN and os.path.isfile(os.path.join(t.relay.HERE, "ears", "model.int8.onnx")),
                     "needs the speech model and SPOKEN=<folder with the recordings>, see ears/README.md")
class TestRealEngine(Base):
    """the real engine and packed sound as the PSP sends it"""

    def setUp(self):
        super().setUp()
        os.symlink(os.path.join(os.path.dirname(os.path.abspath(relay.__file__)), "ears"), os.path.join(self.srv.relay.base, "ears"))
        self.srv.relay.cfg.data.update(voice_python=sys.executable)
        self.addCleanup(self.srv.relay.ears.stop)

    def test_sentences(self):
        for n, (name, place, want, go) in enumerate((("screen", "page", "Show my screen.", "desk"), ("youtube", "web", "Open YouTube.", "web https://m.youtube.com/"),
                                      ("dot", "web", "Open example.com", "web example.com"), ("cats", "web", "Funny cats jumping into boxes.", None),
                                      ("note", "text", "Remember to charge the big battery tonight.", None))):
            p, status = self.open(place)
            self.assertEqual(status, 200)
            began = time.monotonic()
            self.talk(p, packed(name))
            d = self.words(p)[-1]
            self.assertEqual((d["said"].rstrip("."), d.get("go")), (want.rstrip("."), go))
            print("  %-8s %.2f s" % (name, time.monotonic() - began), self.book(n + 1)[-1])


class TestDoorBook(Base):
    def test_why_somebody_was_not_let_in(self):
        for who, why in ((("psp-00000000", b"x" * 32), "not on the list"), ((self.mine[0], b"x" * 32), "key is wrong")):
            self.lines.clear()
            self.srv.failed = {}
            with self.assertRaises((ssl.SSLError, OSError)) as c:
                t.Psp(self.port, *who).ask("GET", "/ping")
            time.sleep(0.2)
            self.assertTrue(any(why in l for l in self.lines), self.lines)
            print("  the device reads:", c.exception)
        self.lines.clear()
        self.srv.failed = {}
        with socket.create_connection(("127.0.0.1", self.port), 5) as s:
            s.sendall(b"\x16\x03\x01\x00")
        time.sleep(0.4)
        self.assertTrue(any("broke off" in l for l in self.lines), self.lines)

    def test_one_line_not_a_hundred(self):
        for _ in range(4):
            with self.assertRaises((ssl.SSLError, OSError)):
                t.Psp(self.port, "psp-00000000", b"x" * 32).ask("GET", "/ping")
        time.sleep(0.2)
        self.assertEqual(len(self.lines), 1)


class TestNeverForgets(Base):
    def test_damaged_file(self):
        keys = self.srv.relay.keys
        self.assertEqual(self.psp().ask("GET", "/ping")[0], 200)
        for rubbish in (b"", b"{", b'{"devices": 5}', None):
            if rubbish is None:
                os.remove(keys.path)
            else:
                with open(keys.path, "wb") as f:
                    f.write(rubbish)
            self.assertEqual(self.psp().ask("GET", "/ping")[0], 200)     # in memory
            fresh = live.LinkKeys(self.srv.relay.base)                    # after a restart: the second copy
            self.assertEqual([r[0] for r in fresh.rows()], [self.mine[0]])
        ident, key = keys.add("another one")                             # and the list is whole again
        with open(keys.path) as f:
            self.assertEqual(sorted(json.load(f)["devices"]), sorted([ident, self.mine[0]]))

    def test_taken_back_is_taken_back(self):
        keys = self.srv.relay.keys
        self.assertTrue(keys.remove(self.mine[0]))
        self.assertEqual(live.LinkKeys(self.srv.relay.base).rows(), [])
        os.remove(keys.path)
        self.assertEqual(live.LinkKeys(self.srv.relay.base).rows(), [])

    def test_old_list_gets_its_copy(self):
        keys = self.srv.relay.keys
        os.remove(keys.copy)
        fresh = live.LinkKeys(self.srv.relay.base)
        self.assertEqual(len(fresh.rows()), 1)
        self.assertTrue(os.path.exists(keys.copy))


if __name__ == "__main__":
    unittest.main(verbosity=2)
