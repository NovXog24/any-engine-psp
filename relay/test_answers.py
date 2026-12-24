"""Answers word by word, the MacBook first, and wishes: with a stand-in for
Ollama and for the model bridge."""
import http.client
import http.server
import json
import os
import socket
import tempfile
import threading
import time
import unittest
from unittest import mock

import relay
import test_novid_live as nl

LONG = ("Sure. **Here** is a longer answer with a list, so that the lines have "
        "to be broken somewhere:\n\n- first thing\n* second thing\n\nAnd a "
        "last sentence, with a `word` in it and an endash \u2013 like this.")


class FakeAi(http.server.ThreadingHTTPServer):
    """Speaks like Ollama; with `other` also like the model bridge."""
    daemon_threads = True

    def __init__(self):
        super().__init__(("127.0.0.1", 0), FakeAiHandler)
        self.text, self.pace, self.first = LONG, 0.0, 0.0
        self.asked, self.cut, self.status = [], [], None
        self.fail_after = None
        threading.Thread(target=self.serve_forever, daemon=True).start()
        self.url = "http://127.0.0.1:%d" % self.server_address[1]

    def handle_error(self, *a):
        pass


class FakeAiHandler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def reply(self, status, data):
        body = json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        ai = self.server
        if self.path == "/status" and ai.status is not None:
            time.sleep(ai.status.get("slow", 0))
            return self.reply(200, ai.status)
        self.reply(404, {"error": "no"})

    def do_POST(self):
        ai = self.server
        data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self.path == "/api/show":
            return self.reply(200, {"modelfile": "FROM blob\n"})
        ai.asked.append(data)
        time.sleep(ai.first)
        if data["stream"] is False:
            return self.reply(200, {"message": {"content": ai.text},
                                    "done": True, "done_reason": "stop"})
        self.send_response(200)
        self.send_header("Content-Type", "application/x-ndjson")
        self.send_header("Transfer-Encoding", "chunked")
        self.end_headers()

        def line(obj):
            b = json.dumps(obj).encode() + b"\n"
            self.wfile.write(b"%x\r\n%s\r\n" % (len(b), b))
            self.wfile.flush()
        most = data["options"]["num_predict"]
        try:
            words = [w + " " for w in ai.text.split(" ")]
            words[-1] = words[-1][:-1]
            for i, w in enumerate(words[:most]):
                if ai.fail_after == i:
                    self.connection.shutdown(socket.SHUT_RDWR)
                    return
                line({"message": {"role": "assistant", "content": w},
                      "done": False})
                time.sleep(ai.pace)
            line({"message": {"content": ""}, "done": True,
                  "done_reason": "stop" if most >= len(words) else "length"})
            self.wfile.write(b"0\r\n\r\n")
        except OSError:
            ai.cut.append(time.time())


Link = nl.LinkTestBase


class AnswersBase(Link):
    def setUp(self):
        super().setUp()
        self.here, self.there = FakeAi(), FakeAi()
        self.there.text = "From the Mac: " + LONG
        self.there.status = {"other": "mac", "other_online": True,
                             "models_other": ["x:1b", "qwen3.5:4b-q4_K_M"]}
        for a in (self.here, self.there):
            self.addCleanup(a.server_close)
            self.addCleanup(a.shutdown)
        self.srv.relay.cfg.data.update(
            local_ai_url=self.here.url, ai_mac_url=self.there.url,
            ai_mac=False)
        real = mock.patch.object(relay, "local_http_json", self.plain)
        real.start()
        self.addCleanup(real.stop)
        self.ai = self.srv.relay.claude

    @staticmethod
    def plain(method, url, headers=None, body=None, timeout=60):
        return relay._fetch_json(relay._LOCAL_OPENER, method, url, headers,
                                 body, timeout)

    def ask(self, words, stop_after=None, conv="c1", stream=True):
        """-> (status, head, whole body, seconds to the first words, seconds)"""
        p = self.psp()
        t0 = time.time()
        body = words.encode()
        p.sock.sendall(("POST /claude HTTP/1.0\r\nX-AE-Conv: %s\r\n%s"
                        "Content-Length: %d\r\n\r\n" % (
                            conv, "X-AE-Stream: 1\r\n" if stream else "",
                            len(body))).encode() + body)
        got, first = b"", None
        while True:
            try:
                more = p.sock.recv(65536)
            except OSError:
                more = b""
            if not more:
                break
            got += more
            if first is None and b"\r\n\r\n" in got and \
                    got.split(b"\r\n\r\n", 1)[1]:
                first = time.time() - t0
            if stop_after and len(got) > stop_after:
                p.close()
                break
        head, _, text = got.partition(b"\r\n\r\n")
        return (int(head.split()[1]), head.decode(), text.decode(), first,
                time.time() - t0)


class TestAnswers(AnswersBase):
    def test_word_by_word_and_the_same_text(self):
        self.here.pace = 0.03
        status, head, text, first, whole = self.ask("hello")
        self.assertEqual(status, 200)
        self.assertNotIn("content-length", head.lower())
        self.assertLess(first, 0.5)
        self.assertGreater(whole, first + 0.6)
        old = self.ask("hello", conv="c2", stream=False)
        self.assertEqual(self.here.asked[0]["stream"], True)
        want = "OK\n" + relay.wrap_prose("[Toughbook AI] " +
                                         relay.plain_text(LONG)) + "\n"
        self.assertEqual(text, want)
        self.assertTrue(all(len(x) <= 58 for x in text.split("\n")))
        self.assertEqual(old[0], 200)

    def test_history_is_kept(self):
        self.ask("one")
        self.ask("two")
        roles = [m["role"] for m in self.here.asked[1]["messages"]]
        self.assertEqual(roles, ["system", "user", "assistant", "user"])
        self.assertEqual(self.here.asked[1]["keep_alive"], -1)

    def test_the_macbook_answers_while_it_is_on(self):
        self.srv.relay.cfg.data["ai_mac"] = True
        status, head, text, *_ = self.ask("hello")
        self.assertTrue(text.startswith("OK\n[MacBook AI] From the Mac: "),
                        text)
        self.assertEqual(self.there.asked[0]["model"],
                         "qwen3.5:4b-q4_K_M@mac")
        self.assertEqual(self.here.asked, [])
        old = self.ask("hello", conv="c2", stream=False)       # app 6.1 too
        self.assertTrue(old[2].startswith("OK\n[MacBook AI] From the Mac"))

    def test_off_or_slow_to_say_so_costs_almost_nothing(self):
        self.srv.relay.cfg.data["ai_mac"] = True
        self.there.status = {"other": "mac", "other_online": False,
                             "models_other": [], "slow": 4}
        status, head, text, first, _ = self.ask("hello")
        self.assertTrue(text.startswith("OK\n[Toughbook AI] Sure."), text)
        self.assertLess(first, relay.MAC_AI_WAIT + 0.8)
        time.sleep(3.2)                                # now it is known
        *_, first, _ = self.ask("hello again")
        self.assertLess(first, 0.5)
        self.assertEqual(self.there.asked, [])

    def test_macbook_hangs_and_the_toughbook_takes_over(self):
        self.srv.relay.cfg.data["ai_mac"] = True
        self.there.first = 8
        with mock.patch.object(relay, "MAC_AI_FIRST", 1.0):
            status, head, text, first, _ = self.ask("hello")
        self.assertTrue(text.startswith("OK\n[Toughbook AI] Sure."), text)
        self.assertLess(first, 2.5)
        *_, first, _ = self.ask("again")               # it rests for a while
        self.assertLess(first, 0.5)

    def test_half_an_answer_is_kept_and_says_so(self):
        self.srv.relay.cfg.data["ai_mac"] = True
        self.there.fail_after = 9
        status, head, text, *_ = self.ask("hello")
        self.assertEqual(status, 200)
        self.assertIn("From the Mac: Sure.", text)
        self.assertIn("[cut off:", text)
        self.assertEqual(self.here.asked, [])

    def test_hanging_up_stops_the_model(self):
        self.here.pace, self.here.text = 0.05, "word " * 300
        t0 = time.time()
        self.ask("hello", stop_after=150)
        for _ in range(40):
            if self.here.cut:
                break
            time.sleep(0.05)
        self.assertTrue(self.here.cut, "the model kept writing")
        self.assertLess(self.here.cut[0] - t0, 3)

    def test_hanging_up_before_the_first_word(self):
        self.here.first, self.here.pace = 1.5, 0.1
        p = self.psp()
        p.sock.sendall(b"POST /claude HTTP/1.0\r\nX-AE-Stream: 1\r\n"
                       b"Content-Length: 2\r\n\r\nhi")
        time.sleep(0.4)
        p.close()
        time.sleep(2.4)
        self.assertTrue(self.here.cut, "the model kept writing")

    def test_nobody_there(self):
        self.srv.relay.cfg.data["local_ai_url"] = "http://127.0.0.1:9"
        status, head, text, *_ = self.ask("hello")
        self.assertEqual(status, 503)
        self.assertTrue(text.startswith("ERR "), text)

    def test_cut_at_the_limit(self):
        self.here.text = "word " * 400
        text = self.ask("hello")[2]
        self.assertTrue(text.endswith("\n[cut off - ask me to continue]\n"),
                        text[-60:])

    def test_opening_the_chat_warms_the_model(self):
        status, body = self.psp().ask("GET", "/ai?warm=1")
        self.assertEqual((status, body), (200, b"OK\nwho=Toughbook AI\n"))
        for _ in range(40):
            if self.here.asked:
                break
            time.sleep(0.05)
        self.assertEqual(self.here.asked[0]["options"]["num_predict"], 1)
        self.psp().ask("GET", "/ai?warm=1")
        time.sleep(0.3)
        self.assertEqual(len(self.here.asked), 1)       # not again so soon
        self.srv.relay.cfg.data["ai_mac"] = True
        status, body = self.psp().ask("GET", "/ai?warm=1")
        self.assertEqual(body, b"OK\nwho=MacBook AI\n")

    def test_thoughts_stay_here(self):
        self.here.text = "<think> hm hm </think> Hello there."
        self.assertEqual(self.ask("x")[2], "OK\n[Toughbook AI] Hello there.\n")


class FakeDoor(http.server.ThreadingHTTPServer):
    """Speaks like silence_door.py."""
    daemon_threads = True

    def __init__(self):
        super().__init__(("127.0.0.1", 0), FakeDoorHandler)
        self.asked, self.cut, self.first, self.pace = [], [], 0.0, 0.0
        self.events = [
            {"type": "step", "text": "Checking the web"},
            {"type": "sources", "rows": [{"site": "irs.gov"}, {"site": "A B"},
                                         {"site": "irs.gov"}]},
            {"type": "delta", "text": "*Mind"}, {"type": "delta",
                                                 "text": " this.*\n\n"},
            {"type": "delta", "text": "It is **7,000** dollars"},
            {"type": "delta", "text": " [1"}, {"type": "delta",
                                               "text": "][2]. And 5*3 stays"},
            {"type": "delta", "text": ".\n\n> Check it."},
            {"type": "done", "name": "Big one"}]
        threading.Thread(target=self.serve_forever, daemon=True).start()

    def handle_error(self, *a):
        pass


class FakeDoorHandler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_POST(self):
        s = self.server
        data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        ok = self.headers.get("X-Silence-Door") == "k" * 64
        silent = data.get("new") or data.get("ready")
        if silent:
            s.asked.append(data)
        elif ok:
            s.asked.append(data)
            time.sleep(s.first)
        self.send_response(200 if ok else 403)
        self.end_headers()
        try:
            for e in s.events if ok and not silent else []:
                self.wfile.write(json.dumps(e).encode() + b"\n")
                time.sleep(s.pace)
        except OSError:
            s.cut.append(time.time())


class TestSilence(AnswersBase):
    """Silence itself answers the PSP, through its own door."""
    WANT = ("[Silence] Mind this. It is 7,000 dollars. And 5*3 stays. "
            "Check it. From: irs.gov, A B")

    def setUp(self):
        super().setUp()
        self.door = FakeDoor()
        self.addCleanup(self.door.server_close)
        self.addCleanup(self.door.shutdown)
        f = tempfile.NamedTemporaryFile(delete=False)
        f.write(b"locked")
        f.close()
        self.addCleanup(os.remove, f.name)
        p = mock.patch.object(relay, "dpapi_unprotect",
                              lambda b: b"k" * 64 if b == b"locked" else b"?")
        p.start()
        self.addCleanup(p.stop)
        self.srv.relay.cfg.data.update(
            silence_key=f.name, silence_door=self.door.server_address[1])

    @staticmethod
    def one(body):
        return " ".join(body.split("\n", 1)[1].split())

    def test_one_device_does_not_hear_another(self):
        """The same name of a conversation, sent by two devices."""
        self.ask("mine")
        other = self.srv.relay.keys.add("another")
        self.mine = (other[0], bytes.fromhex(other[1]))
        self.ask("yours", conv="card-12345678.x")
        said = [d for d in self.door.asked if d.get("question")]
        self.assertEqual(len({d["talk"] for d in said}), 2)
        self.assertEqual(said[1]["talk"], other[0] + ".card-12345678.x")
        self.assertEqual({d["who"] for d in said}, {"psp"})

    def test_word_by_word_with_its_sources(self):
        status, head, body, first, took = self.ask("How much may I pay in?")
        self.assertEqual(status, 200)
        self.assertEqual(self.one(body), self.WANT)
        self.assertEqual(self.door.asked, [
            {"question": "How much may I pay in?",
             "talk": self.mine[0] + ".c1", "who": "psp"}])
        self.assertEqual(self.here.asked, [])
        status, head, body, first, took = self.ask("again", stream=False)
        self.assertEqual(self.one(body), self.WANT)

    def test_without_silence_the_models_answer(self):
        self.door.shutdown()
        self.door.server_close()
        body = self.ask("Hello")[2]
        self.assertIn("[Toughbook AI]", body)
        self.srv.relay.cfg.data["silence_key"] = "/nowhere"
        self.assertIn("[Toughbook AI]", self.ask("Hello")[2])

    def test_a_wrong_key_or_an_error_costs_nothing(self):
        with mock.patch.object(relay, "dpapi_unprotect",
                               lambda b: b"x" * 64):
            self.assertIn("[Toughbook AI]", self.ask("Hello")[2])
            self.assertFalse(self.ai.door.ready())        # it has a rest
        self.ai.door.not_before, self.ai.door.digest = 0, b""
        self.door.events = [{"type": "error", "text": "busy"}]
        self.assertIn("[Toughbook AI]", self.ask("Hello")[2])
        self.ai.door.not_before = 0
        self.srv.relay.cfg.data["ai_silence"] = False
        self.assertFalse(self.ai.door.ready())

    def test_half_an_answer_says_so(self):
        del self.door.events[-1]
        body = self.ask("Hello")[2]
        self.assertIn("5*3 stays", body)
        self.assertIn("[cut off", body)
        self.assertEqual(self.here.asked, [])

    def test_hanging_up_stops_silence(self):
        self.door.events[4:4] = [{"type": "delta", "text": "word "}] * 200
        self.door.pace = 0.02
        self.ask("Hello", stop_after=20)
        for _ in range(40):
            if self.door.cut:
                break
            time.sleep(0.05)
        self.assertEqual(len(self.door.cut), 1)

    def test_the_psp_sees_who_answers(self):
        for _ in range(2):                 # opened twice within a minute
            self.assertEqual(self.psp().ask("GET", "/ai?warm=1"),
                             (200, b"OK\nwho=Silence\n"))
            time.sleep(0.3)
        self.assertEqual(self.here.asked + self.there.asked, [])
        self.assertEqual(self.door.asked, [     # it reads ahead, once
            {"talk": self.door.asked[0]["talk"], "who": "psp",
             "ready": True}])
        self.srv.relay.cfg.data["ai_silence"] = False
        self.assertEqual(self.psp().ask("GET", "/ai")[1],
                         b"OK\nwho=Toughbook AI\n")

    def test_a_new_conversation(self):
        self.ask("Hello")
        self.ai.reset("c1")
        for _ in range(40):
            if self.door.asked[-1].get("new"):
                break
            time.sleep(0.05)
        self.assertEqual(self.door.asked[-1],
                         {"talk": "c1", "who": "psp", "new": True})

    def test_marks_cut_in_two(self):
        text = ("A [1][12] b *c d* **e** f.\n> g [3]\n* one\n5 * 3, 2*2 "
                "[see] [a](b) x*")
        want = None
        for n in (1, 2, 3, 5, 200):
            u = relay.Unmarked()
            got = "".join(u(text[i:i + n]) for i in range(0, len(text), n)
                          ) + u("", True)
            want = want or got
            self.assertEqual(got, want, n)
        self.assertEqual(want, "A b c d e f.\ng\n* one\n5 * 3, 2*2 [see] "
                               "[a](b) x")


class TestWishes(AnswersBase):
    def test_wishes(self):
        for say, go in (
                ("open youtube", "web https://m.youtube.com/"),
                ("Open YouTube please.", "web https://m.youtube.com/"),
                ("go to gamebrew.org", "web gamebrew.org"),
                ("Hey Silence, search the web for free psp games",
                 "web free psp games"),
                ("google how tall is everest", "web how tall is everest"),
                ("show me my screen", "desk"),
                ("can you show my toughbook screen?", "desk"),
                ("connect to my toughbook", "desk"),
                ("play my music", "spotify"), ("open spotify", "spotify"),
                ("open my movies", "movies"), ("show my games", "games"),
                ("open icloud", "icloud"), ("open my notes", "notes"),
                ("open the web", "web")):
            got = relay.spoken_wish(say)
            self.assertIsNotNone(got, say)
            self.assertEqual(got[1], go, say)

    def test_questions_stay_questions(self):
        for say in ("what is youtube", "how do I open a window?",
                    "open source software is what exactly",
                    "play a word game with me", "show me how to cook rice",
                    "is the web safe", "why does my screen flicker?",
                    "tell me about my music taste", "search", "open",
                    "start a story about a dragon", "watch out for spoilers",
                    "see you later", "load balancing explained"):
            self.assertIsNone(relay.spoken_wish(say), say)

    def test_the_psp_gets_the_page(self):
        status, head, text, *_ = self.ask("open youtube")
        self.assertEqual((status, text),
                         (200, "OK\n[Toughbook] Opening youtube.\n"))
        self.assertIn("X-AE-Go: web https://m.youtube.com/", head)
        self.assertEqual(self.here.asked, [])
        text = self.ask("open youtube", stream=False)[2]           # app 6.1
        self.assertTrue(text.startswith("OK\n[Toughbook AI]"))


del Link

if __name__ == "__main__":
    unittest.main()
