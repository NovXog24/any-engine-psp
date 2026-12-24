"""PC-AI.html: the locking, the visits, and the page's whole way to an answer
and back, with a stand-in for Silence."""
import base64
import hashlib
import http.client
import json
import os
import re
import shutil
import time
import unittest
from unittest import mock

import novid_card as nc
import relay
import test_answers as ta


class Page:
    """What PC-AI.html does, in Python."""

    def __init__(self, port, ident, key):
        self.port, self.ident, self.n, self.visit = port, ident, 0, ""
        self.up, self.down = [hashlib.sha512(w + key).digest()[:32]
                              for w in (b"from the card", b"to the card")]

    def http(self, method, path, body=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=20)
        c.request(method, path, body, {"Content-Type": "text/plain",
                                       "Origin": "null"} if body else {})
        r = c.getresponse()
        data = r.read()
        c.close()
        return r, data

    def hello(self, said="s" * 32):
        r, data = self.http("GET", "/card?id=%s&said=%s" % (self.ident, said))
        if r.status != 200:
            return r.status, None
        d = json.loads(nc.unseal(self.down, base64.b64decode(data)))
        self.visit, self.n = d["visit"], 0
        return 200, d

    def body(self, what, sound=None):
        self.n += 1
        text = json.dumps(dict(what, visit=self.visit, n=self.n)).encode()
        return base64.b64encode(nc.seal(
            self.up, text if sound is None else text + b"\n" + sound))

    def post(self, body, path="/card"):
        r, data = self.http("POST", path + "?id=" + self.ident, body)
        rows = [json.loads(nc.unseal(self.down, base64.b64decode(x)))
                for x in data.split(b"\n") if x] if r.status == 200 else []
        return r.status, rows


class TestCardPage(ta.AnswersBase):
    def setUp(self):
        super().setUp()
        self.door = ta.FakeDoor()
        self.addCleanup(self.door.server_close)
        self.addCleanup(self.door.shutdown)
        path = os.path.join(self.tmp.name, "door.key")
        shutil.copytree(os.path.join(relay.HERE, "card"),
                        os.path.join(self.srv.relay.base, "card"))
        with open(path, "wb") as f:
            f.write(b"locked")
        real = relay.dpapi_unprotect
        p = mock.patch.object(relay, "dpapi_unprotect", lambda b: b"k" * 64
                              if b == b"locked" else real(b))
        p.start()
        self.addCleanup(p.stop)
        self.srv.relay.cfg.data.update(
            silence_key=path, silence_door=self.door.server_address[1])
        self.keys, self.cards = self.srv.relay.keys, self.srv.relay.cards
        self.ident = self.cards.key_of("the card of a test")
        self.page = Page(self.port, self.ident, self.keys.key_for(self.ident))

    def asked(self):
        """The questions that came through, without "the page was opened"."""
        return [d for d in self.door.asked if not d.get("ready")]

    def words(self, rows):
        return "".join(r["x"] for r in rows if r["t"] == "word")

    def test_silence_reads_ahead_when_the_page_opens(self):
        self.assertEqual(self.page.hello()[0], 200)
        time.sleep(0.3)                    # who only knows the card's number
        self.assertEqual(self.door.asked, [])                # wakes nobody
        self.assertEqual(self.page.post(self.page.body({"ready": True})),
                         (200, [{"t": "done", "n": 1, "i": 0,
                                 "v": self.page.visit}]))
        for _ in range(40):
            if self.door.asked:
                break
            time.sleep(0.05)
        self.assertEqual(self.door.asked, [
            {"talk": self.ident, "who": self.ident, "ready": True}])
        other = Page(self.port, "card-00000000", b"x" * 32)
        self.assertEqual(other.hello()[0], 403)
        self.assertEqual(other.post(other.body({"ready": True}))[0], 403)
        other = Page(self.port, self.ident, b"x" * 32)       # a wrong key
        other.visit = self.page.visit
        self.assertEqual(other.post(other.body({"ready": True}))[0], 403)
        time.sleep(0.2)
        self.assertEqual(len(self.door.asked), 1)

    def test_a_question_and_its_answer(self):
        self.assertEqual(self.page.hello()[0], 200)
        status, rows = self.page.post(self.page.body(
            {"q": "How much may I pay in?", "talk": "abc123"}))
        self.assertEqual(status, 200)
        self.assertEqual([r["i"] for r in rows], list(range(len(rows))))
        self.assertEqual({r["n"] for r in rows}, {1})
        self.assertEqual(rows[0]["x"], "Checking the web")
        self.assertEqual([r["site"] for r in rows[1]["rows"]],
                         ["irs.gov", "A B", "irs.gov"])
        self.assertEqual(self.words(rows), "*Mind this.*\n\nIt is **7,000** "
                         "dollars [1][2]. And 5*3 stays.\n\n> Check it.")
        self.assertEqual((rows[-1]["t"], rows[-1]["by"]), ("done", "Big one"))
        self.assertEqual(self.asked(), [
            {"question": "How much may I pay in?",
             "talk": self.ident + ".abc123", "who": self.ident}])

    def test_overheard_words_are_of_no_use(self):
        self.page.hello()
        body = self.page.body({"q": "Hello there", "talk": "a"})
        self.assertEqual(self.page.post(body)[0], 200)
        self.assertEqual(self.page.post(body)[0], 401)       # a second time
        self.srv.relay.cards.visits.clear()                  # a new start
        self.assertEqual(self.page.post(body)[0], 401)
        bad = bytearray(base64.b64decode(body))
        bad[50] ^= 1
        self.assertEqual(self.page.post(base64.b64encode(bytes(bad)))[0], 403)
        self.assertEqual(len(self.asked()), 1)
        other = Page(self.port, self.ident, b"x" * 32)
        self.assertEqual(other.http("GET", "/card?id=%s&said=%s" % (
            self.ident, "s" * 32))[0].status, 200)
        with self.assertRaises(TypeError):                   # cannot read it
            other.hello()

    def test_a_key_taken_back_is_over_at_once(self):
        self.page.hello()
        self.assertTrue(self.keys.remove(self.ident))
        self.assertEqual(self.page.post(self.page.body(
            {"q": "Hello", "talk": "a"}))[0], 403)
        self.assertEqual(self.page.hello()[0], 403)
        self.assertNotEqual(self.cards.key_of("the card of a test"),
                            self.ident)                      # a new one

    def test_the_card_key_opens_only_its_own_door(self):
        self.assertEqual(self.srv.relay.link._psk(self.ident), b"")
        for path in ("/ping", "/catalog", "/card/file", "/live?src=desk"):
            self.assertEqual(self.page.http("GET", path)[0].status, 403)
        r, data = self.page.http("GET", "/pc-ai")
        self.assertEqual(r.status, 200)
        self.assertNotIn(self.ident.encode(), data)
        self.assertIn(b"var CARD = null;", data)
        self.srv.relay.cfg.data["card_page"] = False
        for path in ("/pc-ai", "/card?id=%s&said=%s" % (self.ident,
                                                          "s" * 32)):
            self.assertEqual(self.page.http("GET", path)[0].status, 503)

    def test_the_psp_gets_the_page_for_its_card(self):
        status, body = self.psp().ask("GET", "/card/file?look=1")
        size, check, name = body.decode().split("\n")[1].split("|")
        self.assertEqual((status, name), (200, "PC-AI.html"))
        status, page = self.psp().ask("GET", "/card/file")
        self.assertEqual((len(page), "%08x" % relay.zlib.crc32(page)),
                         (int(size), check))
        self.assertEqual(page.count(b"@"), page.count(b"@font-face") +
                         page.count(b"@media"))
        d = json.loads(page.split(b"var CARD = ")[1].split(b";\n")[0])
        self.assertEqual(base64.urlsafe_b64decode(d["key"] + "="),
                         self.keys.key_for(d["id"]))
        self.assertEqual(self.psp().ask("GET", "/card/file")[1], page)
        self.assertNotEqual(d["id"], self.ident)

    def test_stop_ends_the_answer(self):
        self.door.events[4:4] = [{"type": "delta", "text": "word "}] * 300
        self.door.pace = 0.02
        self.page.hello()
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=20)
        c.request("POST", "/card?id=" + self.ident, self.page.body(
            {"q": "Hello there", "talk": "a"}))
        c.getresponse().read(400)
        c.sock.close() if c.sock else None
        c.close()
        for _ in range(60):
            if self.door.cut:
                break
            time.sleep(0.05)
        self.assertEqual(len(self.door.cut), 1)

    def test_without_silence_the_models_answer(self):
        self.srv.relay.cfg.data["ai_silence"] = False
        self.page.hello()
        rows = self.page.post(self.page.body({"q": "Hello", "talk": "a"}))[1]
        self.assertTrue(self.words(rows).startswith("Sure. **Here** is"))
        self.assertEqual(rows[-1]["by"], "Toughbook AI")

    def test_spoken(self):
        class Ears:
            def __init__(s): s.news, s.got = relay.voice.queue.Queue(), []
            def missing(s): return ""
            def wake(s): pass
            def stop(s): pass
            def begin(s): pass
            def end(s, whole): s.whole = whole
            def tell(s, kind, data=b""):
                s.got.append((kind, len(data)))
                if kind == 4:
                    s.news.put({"end": 1, "text": "what is new", "seconds": 1,
                                "ms": 200})
        self.srv.relay.ears = ears = Ears()
        self.assertTrue(self.page.hello()[1]["hears"])
        status, rows = self.page.post(self.page.body({}, b"\n" * 2600),
                                      "/card/voice")
        self.assertEqual((status, rows[0]["t"], rows[0]["x"]),
                         (200, "said", "what is new"))
        self.assertEqual((ears.got, ears.whole), ([(1, 2600), (4, 2)], True))
        self.assertEqual(self.page.post(self.page.body({}, b"x" * 77),
                                        "/card/voice")[1][0]["t"], "fail")

    def test_the_addresses(self):
        d = self.page.hello()[1]
        self.assertTrue(d["hosts"][-1].endswith(".local:%s" % (
            self.srv.relay.cfg.get("port") or 8765)))
        self.assertFalse([h for h in d["hosts"] if h.startswith("127.")])

    def test_the_phone_codes(self):
        """Home Wi-Fi and the Toughbook's own Wi-Fi, never the networks that
        Windows keeps inside the computer for WSL."""
        r = self.srv.relay
        rows = [(2, 1, 6, "", (a, 0)) for a in (
            "172.29.5.1", "192.168.1.50", "192.168.137.1", "169.254.3.3")]
        with open(os.path.join(r.base, "card_hosts.txt"), "w") as f:
            f.write("172.29.5.1\n192.168.0.7\n192.168.1.50")
        with mock.patch.object(relay, "lan_ip", lambda: "192.168.1.50"), \
                mock.patch.object(relay.socket, "getaddrinfo", lambda *a: rows):
            hosts = r.hosts("192.168.137.1")
            page = r.card_file("psp-00000001").decode()
            self.assertEqual(page, r.card_file("psp-00000001").decode())
        self.assertEqual(hosts[:3], ["192.168.137.1:8765", "192.168.0.7:8765",
                                     "192.168.1.50:8765"])
        self.assertNotIn("172.29.", page)
        links = re.findall(r'href="http://([^/]+)/pc-ai#[^"]+">.*?'
                           r'<figcaption>([^<]+)', page, re.S)
        self.assertEqual(links, [("192.168.1.50:8765", "My home Wi-Fi"),
                                 ("192.168.137.1:8765",
                                  "The Toughbook's own Wi-Fi")])
        with open(os.path.join(r.base, "card_hosts.txt")) as f:
            self.assertEqual(f.read().split(), [
                "192.168.0.7", "192.168.1.50", "192.168.137.1"])


class TestCode(unittest.TestCase):
    def test_official_values(self):            # NaCl's tests/secretbox.c
        key = bytes.fromhex("1b27556473e985d462cd51197a9a46c7"
                            "6009549eac6474f206c4ee0844f68389")
        nonce = bytes.fromhex("69696ee955b62b73cd62bda875fc73d6"
                              "8219e0036b7a0b37")
        text = bytes.fromhex(
            "be075fc53c81f2d5cf141316ebeb0c7b5228c52a4c62cbd44b66849b64244ffc"
            "e5ecbaaf33bd751a1ac728d45e6c61296cdc3c01233561f41db66cce314adb31"
            "0e3be8250c46f06dceea3a7fa1348057e2f6556ad6b1318a024a838f21af1fde"
            "048977eb48f59ffd4924ca1c60902e52f0a089bc76897040e082f93776384864"
            "5e0705")
        box = nc.seal(key, text, nonce)
        self.assertEqual(box[24:].hex(), (
            "f3ffc7703f9400e52a7dfb4b3d3305d98e993b9f48681273c29650ba32fc76ce"
            "48332ea7164d96a4476fb8c531a1186ac0dfc17c98dce87b4da7f011ec48c972"
            "71d2c20f9b928fe2270d6fb863d51738b48eeee314a7cc8ab932164548e526ae"
            "90224368517acfeabd6bb3732bc0e9da99832b61ca01b6de56244a9e88d5f9b3"
            "7973f622a43d14a6599b1f654cb45a74e355a5"))
        self.assertEqual(nc.unseal(key, box), text)


if __name__ == "__main__":
    unittest.main()
