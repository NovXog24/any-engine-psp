#!/usr/bin/env python3
"""ANY ENGINE 6 against the real thing: the app (PC build, in real time) talks over the protected link to the real relay.py
with a real Chromium and ffmpeg behind it.  Only the Toughbook's own screen, mouse and keys are stood in for.

    python3 test/live6.py [Class[.test] ...]        needs ../relay beside this folder, or RELAY=<folder>

Pictures land in test/live6/. Parts can run at the same time."""
import json, os, shutil, subprocess, sys, tempfile, threading, time, unittest, wave

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RELAY = os.environ.get("RELAY") or os.path.join(os.path.dirname(ROOT), "relay")
sys.path.insert(0, RELAY)
import test_novid_live as t                                     # noqa: E402
relay, live, mock = t.relay, t.live, t.mock
OUT = os.path.join(ROOT, "test", "live6")
HOST = os.path.join(ROOT, "test", "bin", "host")
os.makedirs(OUT, exist_ok=True)
SELECT, START, UP, RIGHT, DOWN, LEFT, L, R = 0x1, 0x8, 0x10, 0x20, 0x40, 0x80, 0x100, 0x200
TRI, CIRCLE, CROSS, SQUARE = 0x1000, 0x2000, 0x4000, 0x8000
OFF, JOINING, ON, REFUSED, ENDED, LOST = range(6)
HOME, SILENCE, GAMES, MOVIES, MUSIC, SETUP, WEB, SCREEN, SPOTIFY, ICLOUD, FILM, NOTES, DRAW = range(13)


class App:
    """The app on a small card of its own."""

    def __init__(self, port, ident="", key="", pair="", **env):
        self.tmp = tempfile.TemporaryDirectory()
        self.card = os.path.join(self.tmp.name, "ms0", "PSP", "GAME", "ANY_ENGINE", "")
        os.makedirs(self.card)
        self.config = os.path.join(self.card, "config.txt")
        with open(self.config, "w") as f:
            f.write("theme=2\nrelay_ip=192.168.1.50\nrelay_port=%d\nrelay_key=%s\nwifi_profile=MYNET\nwifi=auto\nsound=1\nvolume=3\n" % (port, pair))
            if ident:
                f.write("link_id=%s\nlink_key=%s\n" % (ident, key))
        e = dict(os.environ, AE_JOIN_MS="200", AE_LIVE_WAV=os.path.join(self.tmp.name, "sound.wav"), **env)
        self.err = open(os.path.join(self.tmp.name, "err.txt"), "w+")
        self.p = subprocess.Popen([os.environ.get("HOST", HOST), "-", self.card], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=self.err, text=True, env=e, bufsize=1)
        self.slowest = 0

    def say(self, line):
        self.p.stdin.write(line + "\n")
        self.p.stdin.flush()

    def answer(self, line):
        self.say(line)
        got = self.p.stdout.readline()
        if not got:
            self.err.seek(0)
            raise AssertionError("the app ended: %s\n%s" % (self.p.wait(), self.err.read()[-3000:]))
        return got.rstrip("\n")

    def state(self):
        """busy, slow, net (relay.h's NS_), page, then what scr_view.c says"""
        s = self.answer("state")
        first, _, rest = s.partition(";busy:")
        busy, _, rest = rest.partition(";")
        f = rest.split("|", 9)
        d = {"busy": int(busy), "slow": int(first[5:]), "net": int(f[1]), "what": f[4], "todo": f[5]}
        self.slowest = max(self.slowest, d["slow"])
        for kv in f[9].split(";"):
            k, _, v = kv.partition(":")
            d[k] = int(v) if v.lstrip("-").isdigit() and k != "title" else v
        return d

    def tap(self, *masks, frames=4):
        for m in masks:
            self.say("tap %x %d" % (m, frames))
        self.until(lambda s: not s["busy"], 10)

    def wait(self, seconds):
        """by the app's own clock: a busy computer runs it in slow motion"""
        if "HOST" in os.environ:               # an older one that has no "frame"
            time.sleep(seconds)
            return
        frame = lambda: int(self.answer("frame")[6:])
        end = frame() + seconds * 60
        while frame() < end:
            time.sleep(0.01)

    def hold(self, mask, seconds):
        self.say("hold %x" % mask)
        self.wait(seconds)
        self.say("hold 0")
        time.sleep(0.05)

    def stick(self, x, y, seconds=None):
        self.say("stick %.3f %.3f" % (x, y))
        if seconds:
            self.wait(seconds)
            self.say("stick 0 0")
            time.sleep(0.05)

    def until(self, test, seconds=20):
        end = time.monotonic() + seconds
        while True:
            s = self.state()
            if test(s):
                return s
            if time.monotonic() > end:
                self.shot("FAILED")
                raise AssertionError("not reached: %r" % s)
            time.sleep(0.04)

    def shot(self, name):
        path = os.path.join(OUT, name + ".png")
        self.answer("shot " + path)
        return path

    def image(self, name):
        from PIL import Image
        return Image.open(self.shot(name)).convert("RGB")

    def go(self, page):
        """to HOME, then onto the tile"""
        keys = {WEB: [], SCREEN: [RIGHT], SILENCE: [DOWN], GAMES: [DOWN, RIGHT], MOVIES: [DOWN, LEFT], MUSIC: [DOWN, DOWN], ICLOUD: [DOWN, DOWN, RIGHT], SETUP: [DOWN, DOWN, LEFT]}
        self.tap(*keys[page], CROSS)
        return self.until(lambda s: s["page"] == page, 5)

    def close(self):
        if self.p.poll() is None:
            try:
                self.say("quit")
                self.p.wait(15)
            except (OSError, subprocess.TimeoutExpired):
                self.p.kill()
        self.err.seek(0)
        text = self.err.read()
        self.sound = None
        w = os.path.join(self.tmp.name, "sound.wav")
        if os.path.exists(w):
            with wave.open(w) as f:
                self.sound = (f.getframerate(), f.readframes(f.getnframes()))
        self.err.close()
        self.tmp.cleanup()
        return self.p.returncode, text


class Base(t.LinkTestBase):
    env = {}

    def app(self, own=True, **env):
        ident, key = self.srv.relay.keys.add("app")
        a = App(self.port, ident if own else "", key if own else "", t.KEY, **dict(self.env, **env))
        self.addCleanup(lambda: a.p.poll() is None and a.close())
        a.ident = ident
        a.until(lambda s: s["net"] >= 5 and s["what"].startswith("Connected"), 15)
        time.sleep(2.2)                        # the splash (longer when the test computer is busy)
        return a

    def finish(self, a):
        code, text = a.close()
        self.assertEqual(code, 0, text)
        return text


LAY = {"C": "etao", "N": "insh", "NE": "vk.,", "E": "rdlc", "SE": "'?!-", "S": "gypb", "SW": ":;/@", "W": "umwf", "NW": "jxqz"}
DIG = {"C": "1234", "N": "5678", "NE": "()#&", "E": "90.,", "SE": "+=*%", "S": "-:;/", "SW": "<>[]", "W": "?!'\"", "NW": "$_~@"}
DIR = {"C": (0, 0), "N": (0, -1), "NE": (.72, -.72), "E": (1, 0), "SE": (.72, .72), "S": (0, 1), "SW": (-.72, .72), "W": (-1, 0), "NW": (-.72, -.72)}


def write(a, text, digits=False):
    """the FLOWER keyboard: stick and one of four buttons a letter"""
    layer = "123" if digits else "abc"
    for ch in text:
        if ch == " ":
            a.tap(R)
            continue
        want = "123" if digits or not any(ch in s for s in LAY.values()) else "abc"
        if want != layer:
            a.tap(*[SELECT] * (3 if want == "123" else 1))
            layer = want
        g, s = next((g, s) for g, s in (DIG if want == "123" else LAY).items() if ch in s)
        a.stick(*DIR[g])
        time.sleep(0.06)
        a.tap([CROSS, SQUARE, CIRCLE, TRI][s.index(ch)])
        a.stick(0, 0)
        time.sleep(0.05)


def move(a, x, y):
    """the pointer, by stick, as a thumb does it"""
    for _ in range(400):
        s = a.state()
        dx, dy = x - float(s["px"]), y - float(s["py"])
        d = (dx * dx + dy * dy) ** 0.5
        if d < 2:
            break
        m = min(0.8, 0.27 + d / 130)
        a.stick(dx / d * m, dy / d * m)
    a.stick(0, 0)
    time.sleep(0.08)


class WebBase(Base):
    """a small website and a real Chromium"""

    def setUp(self):
        self.site = t.http.server.ThreadingHTTPServer(("127.0.0.1", 0), t.Site)
        threading.Thread(target=self.site.serve_forever, daemon=True).start()
        self.addCleanup(self.site.server_close)
        self.addCleanup(self.site.shutdown)
        super().setUp()

    def url(self, path="/"):
        return "http://127.0.0.1:%d%s" % (self.site.server_address[1], path)

    def extra_config(self):
        return {"web_enabled": True, "web_allow_private": ["127.0.0.1"], "web_home": "about:blank", "search_url": self.url("/find") + "?q={q}",
                "browser_profile": os.path.join(self.tmp.name, "profile")}

    def web(self, path=None):
        a = self.app()
        a.go(WEB)
        a.until(lambda s: s["state"] == ON and s["have"], 40)
        if path:
            self.open(a, path)
        return a

    def open(self, a, path):
        """an address, typed with the thumb"""
        a.tap(TRI)
        a.until(lambda s: s["sheet"] == 1)
        write(a, self.url(path))
        a.shot("address")
        a.tap(START)
        return a.until(lambda s: s["url"] == self.url(path), 20)


class Card(Base):
    """PC-AI.html comes onto the PSP's own card, and Silence's steps show in the chat"""

    def setUp(self):
        import shutil
        import test_answers as ta
        super().setUp()
        base = self.srv.relay.base
        shutil.copytree(os.path.join(relay.HERE, "card"), os.path.join(base, "card"))
        with open(os.path.join(base, "door.key"), "wb") as f:
            f.write(b"locked")
        real = relay.dpapi_unprotect
        p = mock.patch.object(relay, "dpapi_unprotect", lambda b: b"k" * 64 if b == b"locked" else real(b))
        p.start()
        self.addCleanup(p.stop)
        self.door = ta.FakeDoor()
        self.addCleanup(self.door.server_close)
        self.addCleanup(self.door.shutdown)
        self.srv.relay.cfg.data.update(silence_key=os.path.join(base, "door.key"), silence_door=self.door.server_address[1])

    def test_the_page_comes_onto_the_card(self):
        a = self.app()
        f = os.path.join(a.tmp.name, "ms0", "PC-AI.html")
        end = time.monotonic() + 12
        while not os.path.exists(f) and time.monotonic() < end:
            a.state()
            time.sleep(0.05)
        time.sleep(0.3)
        a.shot("card_page")
        with open(f, "rb") as h:
            page = h.read()
        self.assertEqual(page, self.srv.relay.card_file(self.who(a)))
        self.assertIn(b"var CARD = {", page)
        time.sleep(0.6)
        with open(a.config) as h:
            self.assertRegex(h.read(), r"card_page=%d\|[0-9a-f]{8}\n" % len(page))
        self.assertCountEqual(os.listdir(os.path.join(a.tmp.name, "ms0")), ["PSP", "PC-AI.html"])
        was = os.stat(f).st_mtime_ns
        a.say("again 1")                       # looks again: nothing to do
        time.sleep(2.5)
        a.state()
        self.assertEqual(os.stat(f).st_mtime_ns, was)
        self.srv.relay.keys.remove(self.srv.relay.keys.named("PC AI, card of " + self.who(a)))
        end = time.monotonic() + 8             # its key was taken back: a new page with a new key
        while os.stat(f).st_mtime_ns == was and time.monotonic() < end:
            a.state()
            time.sleep(0.05)
        self.assertNotEqual(os.stat(f).st_mtime_ns, was)

    def who(self, a):
        with open(a.config) as f:
            return f.read().split("link_id=")[1].split()[0]

    def test_what_silence_does_is_shown(self):
        self.door.events[0]["text"] = "Looking it up on the web"
        self.door.events.insert(1, {"type": "step", "text": "Reading irs.gov"})
        self.door.first, self.door.pace = 1.0, 0.9
        a = self.app()
        a.go(SILENCE)
        time.sleep(1.0)
        Chat.ask(self, a, "how much")
        time.sleep(1.7)
        a.shot("step_1")
        time.sleep(0.9)
        a.shot("step_2")
        said = Chat.said(self, a, "Check it.", 15)
        self.assertIn("SILENCE:\nMind this.\n\nIt is 7,000 dollars.", said)
        self.assertNotIn("Reading", said)

    def test_no_answer_after_the_first_step(self):
        self.door.events = [{"type": "step", "text": "Looking it up"}, {"type": "error", "text": "x"}]
        a = self.app()
        a.go(SILENCE)
        time.sleep(1.0)
        Chat.ask(self, a, "how much")
        said = Chat.said(self, a, "Not answered:", 15)
        self.assertIn("Not answered:", said)
        self.assertNotIn("Looking", said)


class Chat(Base):
    """the page SILENCE with stand-ins for the MacBook's and the Toughbook's AI, word by word"""

    def setUp(self):
        import test_answers as ta
        super().setUp()
        self.here, self.there = ta.FakeAi(), ta.FakeAi()
        self.there.status = {"other": "mac", "other_online": True, "models_other": ["qwen3.5:4b-q4_K_M"]}
        for ai in (self.here, self.there):
            self.addCleanup(ai.server_close)
            self.addCleanup(ai.shutdown)
        self.srv.relay.cfg.data.update(local_ai_url=self.here.url, ai_mac_url=self.there.url, ai_mac=True)
        real = mock.patch.object(relay, "local_http_json", ta.AnswersBase.plain)
        real.start()
        self.addCleanup(real.stop)

    def chat(self):
        a = self.app()
        a.go(SILENCE)
        time.sleep(1.2)
        return a

    def ask(self, a, words):
        a.tap(CROSS)
        time.sleep(0.3)
        write(a, words)
        a.hold(START, 0.9)

    def said(self, a, words="", seconds=0):
        """what the card keeps of the chat; waits until `words` are in it"""
        end = time.monotonic() + seconds
        while True:
            out = ""
            for d, _, names in os.walk(a.tmp.name):
                for n in names:
                    if n.startswith("CHAT_"):
                        with open(os.path.join(d, n), errors="replace") as f:
                            out += f.read()
            if words in out or time.monotonic() > end:
                return out
            a.state()
            time.sleep(0.1)

    def test_words_appear_while_they_are_written(self):
        self.there.text = ("The moon pulls at the sea. The water on the near side is pulled most, so it rises there. "
                           "On the far side it stays behind and rises too. The earth turns under both hills of water, and that makes two high tides a day.\n\n"
                           "- spring tides come with a full or a new moon\n- neap tides come with a half moon\n\nThe wind changes the height a little.")
        self.there.pace, self.there.first = 0.09, 1.5
        a = self.chat()
        a.shot("chat_open")
        self.ask(a, "why tides")
        time.sleep(0.7)
        a.shot("chat_thinking")
        time.sleep(3.2)
        a.shot("chat_writing_1")
        time.sleep(2.0)
        a.shot("chat_writing_2")
        said = self.said(a, "MACBOOK AI:", 20)
        time.sleep(0.8)
        a.shot("chat_written")
        self.assertIn("MACBOOK AI:", said)
        for words in ("near side is pulled most, so it rises there. On the far", "- neap tides come with a half moon", "changes the height a little."):
            self.assertIn(words, " ".join(said.split()))
        print("  slowest frame %d ms" % a.slowest)
        self.finish(a)

    def test_stop_keeps_what_is_there(self):
        self.there.text = " ".join("word%d" % i for i in range(400))
        self.there.pace = 0.05
        a = self.chat()
        self.ask(a, "count")
        time.sleep(2.5)
        a.tap(CIRCLE)
        self.said(a, "MACBOOK AI:", 5)
        time.sleep(0.8)
        a.shot("chat_stopped")
        self.assertIn("word5", self.said(a))
        self.assertNotIn("word200", self.said(a))
        self.assertTrue(self.there.cut, "the model wrote on")
        self.finish(a)

    def test_wishes_open_the_page(self):
        a = self.chat()
        self.ask(a, "show my screen")
        a.until(lambda s: s["page"] == SCREEN, 10)
        a.hold(START, 1.3)
        a.until(lambda s: s["page"] != SCREEN, 8)
        self.assertEqual(self.there.asked and [q for q in self.there.asked if "show my screen" in str(q)], [])
        self.finish(a)

    def test_the_macbook_is_off(self):
        self.there.status["other_online"] = False
        self.here.text = "The Toughbook says hello."
        a = self.chat()
        a.shot("chat_open_toughbook")
        self.ask(a, "hello")
        said = self.said(a, "TOUGHBOOK AI:", 12)
        self.assertIn("The Toughbook says hello.", said)
        self.finish(a)


SPOKEN = os.path.join(os.environ.get("SPOKEN", ""), "")      # recordings, see relay/ears/README.md


@unittest.skipUnless(SPOKEN, "needs SPOKEN=<folder with the recordings>, see relay/ears/README.md")
class Voice(Chat):
    """hold SQUARE and talk: the microphone is a recording, the words are found by the real engine"""

    def setUp(self):
        super().setUp()
        self.lines = []
        base = self.srv.relay.base
        os.symlink(os.path.join(RELAY, "ears"), os.path.join(base, "ears"))
        self.srv.relay.cfg.data.update(voice_python=sys.executable)
        real = self.srv.relay.note
        self.srv.relay.note = lambda text: (self.lines.append(text), real(text))
        self.addCleanup(self.srv.relay.ears.stop)

    def talk(self, a, seconds, button=SQUARE, shots=()):
        """hold, talk, let go; every picture at its second"""
        a.say("hold %x" % button)
        began = time.monotonic()
        for at, name in shots:
            time.sleep(max(0, began + at - time.monotonic()))
            a.shot(name)
        time.sleep(max(0, began + seconds - time.monotonic()))
        a.say("hold 0")
        time.sleep(0.05)
        return time.monotonic()

    def spoken(self, name):
        with wave.open(SPOKEN + name + ".wav") as w:
            return w.getnframes() / w.getframerate()

    def heard(self):
        return [l for l in self.lines if l.startswith("voice")]

    def test_question_in_the_chat(self):
        self.there.text = "Rivers carry salt from the rocks into the sea."
        a = self.app(AE_MIC_WAV=SPOKEN + "long.wav")
        a.go(SILENCE)
        time.sleep(1.2)
        a.shot("voice_chat_open")
        n = self.spoken("long")
        let = self.talk(a, n, shots=((0.5, "voice_talk_now"), (n * 0.45, "voice_words"), (n * 0.9, "voice_more_words")))
        a.shot("voice_let_go")
        said = self.said(a, "MACBOOK AI:", 15)
        print("  answered %.2f s after letting go" % (time.monotonic() - let), self.heard())
        self.assertIn("tesseract is built", said.lower())
        self.assertIn("keep in my head", said)
        time.sleep(0.8)
        a.shot("voice_answered")
        self.assertIn("four dimensions", str(self.there.asked))
        print("  slowest frame %d ms" % a.slowest)
        self.finish(a)

    def test_wishes_from_home(self):
        a = self.app(AE_MIC_WAV=SPOKEN + "screen.wav")
        a.shot("voice_home")
        let = self.talk(a, self.spoken("screen"), shots=((0.6, "voice_home_listens"),))
        a.until(lambda s: s["page"] == SCREEN, 10)
        print("  the page is open %.2f s after letting go" % (time.monotonic() - let), self.heard())
        a.shot("voice_home_done")
        self.finish(a)

    def test_question_from_home_goes_to_silence(self):
        self.there.text = "Rivers carry salt from the rocks into the sea."
        a = self.app(AE_MIC_WAV=SPOKEN + "sea.wav")
        self.talk(a, self.spoken("sea"))
        a.until(lambda s: s["page"] == SILENCE, 10)
        self.assertIn("sea salty?", self.said(a, "MACBOOK AI:", 10))
        self.finish(a)

    def test_tap_and_throw_away(self):
        a = self.app(AE_MIC_WAV=SPOKEN + "screen.wav")
        a.tap(SQUARE)                          # a tap: nothing on HOME
        time.sleep(0.5)
        s = a.state()
        self.assertEqual((s["page"], s["voice"], s["think"]), (HOME, 0, 0))
        a.say("hold %x" % SQUARE)
        a.until(lambda s: s["voice"] == 2, 3)
        time.sleep(1.0)
        a.say("hold %x" % (SQUARE | CIRCLE))   # throws it away
        a.until(lambda s: s["voice"] == 3, 3)
        a.shot("voice_thrown_away")
        a.say("hold 0")
        time.sleep(2.5)
        s = a.state()
        self.assertEqual((s["page"], s["voice"], s["think"]), (HOME, 0, 0))
        self.assertIn("thrown away", " ".join(self.heard()))
        self.finish(a)

    def test_into_the_keyboard(self):
        a = self.app(AE_MIC_WAV=SPOKEN + "note.wav")
        a.go(SILENCE)
        a.tap(CROSS)
        time.sleep(0.3)
        write(a, "at")
        a.tap(R)                               # still a space
        write(a, "ten")
        a.shot("voice_keyboard")
        self.talk(a, self.spoken("note"), button=R, shots=((1.5, "voice_keyboard_listens"),))
        a.until(lambda s: not s["think"] and s["voice"] == 0, 10)
        time.sleep(0.5)
        a.shot("voice_keyboard_done")
        a.hold(START, 0.9)
        said = self.said(a, "MACBOOK AI:", 10)
        self.assertIn("At ten remember to charge the big battery tonight.", " ".join(said.split()))
        self.finish(a)

    def test_no_microphone(self):
        a = self.app(AE_MIC_ERR="80260008")
        a.say("hold %x" % SQUARE)
        time.sleep(0.8)
        a.shot("voice_no_microphone")
        a.say("hold 0")
        time.sleep(0.5)
        self.assertEqual(a.state()["voice"], 0)
        self.finish(a)

    def test_switched_off(self):
        self.srv.relay.cfg.data.update(voice=False)
        a = self.app(AE_MIC_WAV=SPOKEN + "screen.wav")
        self.talk(a, 1.2)
        time.sleep(0.4)
        a.shot("voice_switched_off")
        s = a.state()
        self.assertEqual((s["page"], s["voice"], s["think"]), (HOME, 0, 0))
        self.finish(a)


@unittest.skipUnless(SPOKEN, "needs SPOKEN=<folder with the recordings>, see relay/ears/README.md")
class VoiceWeb(WebBase):
    setUp0 = WebBase.setUp

    def setUp(self):
        self.setUp0()
        self.lines = []
        os.symlink(os.path.join(RELAY, "ears"), os.path.join(self.srv.relay.base, "ears"))
        self.srv.relay.cfg.data.update(voice_python=sys.executable)
        self.addCleanup(self.srv.relay.ears.stop)

    def test_search_by_voice(self):
        a = self.app(AE_MIC_WAV=SPOKEN + "cats.wav")
        a.go(WEB)
        a.until(lambda s: s["state"] == ON and s["have"], 40)
        Voice.talk(self, a, Voice.spoken(self, "cats"), shots=((1.2, "voice_web_listens"),))
        s = a.until(lambda s: "/find" in s["url"], 15)
        print("  ", s["url"])
        self.assertIn("cats", s["url"].lower())
        time.sleep(1.0)
        a.shot("voice_web_done")
        self.finish(a)


class WebPages(WebBase):
    def test_address_click_field_scroll_back_menu(self):
        a = self.web("/")
        self.open_first = a
        time.sleep(1.2)
        a.shot("web_page")
        # the phone page is 480 wide here: the text field at 0..200 x 90..120 of its own coordinates
        w = self.srv.relay.web
        k = 480.0 / w.live_eval("innerWidth")
        move(a, 60 * k, 104 * k)
        a.tap(CROSS)
        a.until(lambda s: s["sheet"] == 2)              # the keyboard opens by itself
        write(a, "hi you")
        a.shot("web_typing")
        a.tap(START)
        a.until(lambda s: "typed:hi you" in s["title"])
        self.assertEqual(a.state()["sheet"], 0)
        move(a, 60 * k, 40 * k)
        a.tap(CROSS)
        a.until(lambda s: "click" in s["title"])
        img = a.image("web_clicked")
        self.assertGreater(img.getpixel((int(20 * k), int(60 * k)))[1], 180)      # the red box is green now
        a.tap(R)
        time.sleep(0.6)
        far = w.live_eval("scrollY")
        self.assertGreater(far, 60)
        a.tap(UP)
        time.sleep(0.6)
        self.assertLess(w.live_eval("scrollY"), far)
        self.open(a, "/moving")
        a.tap(CIRCLE)
        a.until(lambda s: s["url"] == self.url("/"), 10)
        a.tap(SELECT)
        a.until(lambda s: s["more"])
        time.sleep(0.4)
        a.shot("web_more")
        a.tap(*[DOWN] * 8)
        a.shot("web_more_mode")
        a.tap(CROSS)
        a.until(lambda s: s["mode"] == "desktop", 10)
        a.hold(START, 0.9)
        a.until(lambda s: s["page"] == HOME and s["view"] == -1, 5)
        time.sleep(1.0)
        self.assertEqual(self.srv.relay.web.watched, 0)
        print("  slowest frame %d ms" % a.slowest)
        self.finish(a)

    def test_search_words(self):
        t.Site.pages["/find"] = (b"<!doctype html><title>Found</title><meta name=viewport content='width=device-width'><form action=/find><input name=q autofocus></form><h1>results</h1>", "text/html")
        a = self.web()
        a.tap(TRI)
        a.until(lambda s: s["sheet"] == 1)
        write(a, "red cats")
        a.tap(START)
        a.until(lambda s: "/find?q=red" in s["url"], 20)
        time.sleep(0.8)
        # a tap into the page's own search field, new words, and Enter by itself
        k = 480.0 / self.srv.relay.web.live_eval("innerWidth")
        move(a, 40 * k, 20 * k)
        a.tap(CROSS)
        a.until(lambda s: s["sheet"] == 2 and s["field"] == 3)
        write(a, "dogs")
        a.tap(START)
        a.until(lambda s: "dogs" in s["url"], 10)
        a.shot("web_search")
        self.finish(a)


TONE = """import sys, math, struct, time, threading
sys.path.insert(0, %r)
import novid_sound as n
rate = int(sys.argv[1])
p, t0, i = n.Packer(rate), time.monotonic(), 0
threading.Thread(target=lambda: (sys.stdin.buffer.read(1), __import__('os')._exit(0)), daemon=True).start()
while True:
    k = rate // 100
    pcm = b''.join(struct.pack('<hh', int(9000 * math.sin(2 * math.pi * 440 * j / rate)), int(9000 * math.sin(2 * math.pi * 880 * j / rate))) for j in range(i, i + k))
    i += k
    for b in p.feed(pcm):
        sys.stdout.buffer.write(b)
    sys.stdout.buffer.flush()
    time.sleep(max(0, t0 + i / rate - time.monotonic()))
"""


def tones(rate, raw, f):
    """how much of the sound is the tone f: 0..1, the worst 1/20 second of the last three (it may run 1 % fast or slow)"""
    import numpy as np
    x = np.frombuffer(raw[:len(raw) // 4 * 4], "<i2").reshape(-1, 2).astype(float)[-int(rate * 3):]
    w, out = rate // 20, []
    i = np.arange(w)
    for c, want in enumerate(f):
        osc = np.exp(2j * np.pi * want * i / rate)
        out.append(min(abs((x[k:k + w, c] * osc).sum()) ** 2 * 2 / w / max(1.0, (x[k:k + w, c] ** 2).sum()) for k in range(0, len(x) - w, w)))
    return out


class WebMoving(WebBase):
    def test_speed_and_sound(self):
        for chip in os.environ.get("CHIPS", ",512,480,bad").split(","):
            with self.subTest(chip=chip):
                self.moving(chip)

    def moving(self, chip):
        code = os.path.join(self.tmp.name, "tone.py")
        with open(code, "w") as f:
            f.write(TONE % RELAY)
        self.env = {"AE_CHIP": chip} if chip else {}
        with mock.patch.object(live, "sound_command", lambda rate, mute=True: ["/usr/bin/python3.12", "-I", code, str(rate)]):
            a = self.app()
            a.go(WEB)
            a.until(lambda s: s["state"] == ON and s["have"], 40)
            self.srv.relay.web.open(self.url("/moving"))
            a.until(lambda s: s["url"] == self.url("/moving"))
            time.sleep(1.5)
            s0, t0 = a.state(), time.monotonic()
            a.stick(0.5, 0.2)
            time.sleep(5)
            a.stick(0, 0)
            s1, t1 = a.state(), time.monotonic()
            rate = (s1["shown"] - s0["shown"]) / (t1 - t0)
            a.shot("moving_" + (chip or "none"))
            print("  chip %-4s says %2d: %.1f pictures a second, sound %d ms, gaps %d, slowest frame %d ms" % (chip or "none", s1["chip"], rate, s1["sound"], s1["gaps"], a.slowest))
            self.assertEqual(s1["chip"], {"512": 1, "480": 1, "bad": -5}.get(chip, -4))
            self.assertGreater(rate, 9)
            self.assertLessEqual(s1["gaps"] - s0["gaps"], 1)
            self.finish(a)
            rate, raw = a.sound
            open(os.path.join(OUT, "sound_%s.raw" % (chip or "none")), "wb").write(raw)
            got = tones(rate, raw[:-rate * 4], (440, 880))
            print("  tones left %.2f right %.2f" % tuple(got))
            self.assertGreater(min(got), 0.8)
            self.assertFalse(os.path.exists(os.path.join(a.card, "picture_chip.txt")))


class Desktop(t.FakeDesk):
    """a desktop whose colour says where one is: red = x, green = y; blue windows"""

    def __init__(self):
        super().__init__()
        from PIL import Image, ImageDraw
        import numpy as np
        a = np.zeros((720, 1080, 3), "uint8")
        a[:, :, 0] = np.linspace(20, 235, 1080)[None, :]
        a[:, :, 1] = np.linspace(20, 235, 720)[:, None]
        self.base = Image.fromarray(a)
        d = ImageDraw.Draw(self.base)
        for i, name in enumerate(("0 HOME", "1 SILENCE", "2 PSP", "3 MOVIES")):
            d.rectangle((40, 40 + i * 90, 100, 100 + i * 90), fill=(250, 250, 250))
            d.text((44, 104 + i * 90), name, fill=(255, 255, 255))
        self.song = ""

    def look(self, box, seconds):
        self.n += 1
        return self.grab(box)

    def grab(self, box):
        left, top, vw, vh, dw, dh = box
        from PIL import Image
        img = self.base.resize((dw, dh), box=(left / 2, top / 2, (left + vw) / 2, (top + vh) / 2))
        full = Image.new("RGB", (480, 272))
        full.paste(img, ((480 - dw) // 2, (272 - dh) // 2))
        return full


class DeskViews(Base):
    def setUp(self):
        super().setUp()
        self.fake = t.base.FakeScreen()
        self.srv.relay.screen.source = self.fake
        self.desk = Desktop()
        for thing, name, new in ((live, "Desk", lambda: self.desk), (relay.ScreenShare, "_note", lambda s: None),
                                 (relay.ScreenShare, "playing", lambda s: self.desk.song)):
            patch = mock.patch.object(thing, name, new)
            patch.start()
            self.addCleanup(patch.stop)
        self.srv.relay.cfg.change({"web_enabled": True, "screen_enabled": True})

    def under(self, a, name):
        """what the picture shows under the pointer, as a place on the desktop 0..1; and where the mouse really is"""
        s = a.state()
        x, y = int(float(s["px"])), int(float(s["py"]))
        a.say("stick 0 0")
        img = a.image(name)
        # beside the arrow, not on it
        r, g, _ = img.getpixel((x - 3, y - 3))
        return ((r - 20) / 215, (g - 20) / 215), self.desk.at

    def test_screen_mouse_zoom_keys(self):
        a = self.app()
        a.go(SCREEN)
        a.until(lambda s: s["state"] == ON and s["have"], 15)
        a.shot("desk")
        time.sleep(6.3)                                   # the help line goes
        for step, (x, y, z) in enumerate(((330, 200, 0), (300, 90, 1), (200, 180, 2))):
            for _ in range(z):
                a.tap(R)
            move(a, x, y)
            time.sleep(0.8)
            seen, real = self.under(a, "desk_%d" % step)
            print("  zoom %s: the picture says %.3f %.3f, the mouse is at %.3f %.3f" % ((a.state()["cam"],) + seen + tuple(real)))
            self.assertAlmostEqual(seen[0], real[0], delta=0.02)
            self.assertAlmostEqual(seen[1], real[1], delta=0.02)
        a.stick(1, 0, 1.2)                                # pushed against the edge the view goes along
        time.sleep(0.4)
        self.assertGreater(self.desk.at[0], 0.95)
        n = len(self.desk.did)
        a.tap(CROSS)
        a.tap(CIRCLE)
        a.tap(TRI)
        a.tap(DOWN)
        a.tap(LEFT)
        time.sleep(0.4)
        did = self.desk.did[n:]
        self.assertEqual([d[3] for d in did if d[0] == "mouse" and d[3] and d[3] != 0x800], [2, 4, 8, 16])
        self.assertIn(("key", 0x0D, True), did)
        self.assertIn(("key", 0x25, False), did)
        self.assertEqual([d[4] for d in did if d[0] == "mouse" and d[3] == 0x800], [-120])
        a.tap(SQUARE)
        a.until(lambda s: s["sheet"] == 2)
        write(a, "hey")
        a.tap(START)
        time.sleep(0.4)
        self.assertIn(("type", "hey"), self.desk.did)
        a.tap(SELECT)
        time.sleep(0.3)
        a.shot("desk_more")
        a.tap(CIRCLE)
        self.fake.windows = ["Unlock password manager"]
        a.until(lambda s: s["hide"] == "password", 6)
        time.sleep(0.4)
        a.shot("desk_hidden")
        self.fake.windows = ["Notes"]
        a.until(lambda s: s["hide"] == "", 6)
        self.srv.relay.screen.stop_until = time.monotonic() + 2
        a.until(lambda s: s["state"] == ENDED, 6)
        time.sleep(0.4)
        a.shot("desk_stopped")
        time.sleep(2)
        a.tap(CROSS)
        a.until(lambda s: s["state"] == ON and s["have"], 10)
        a.hold(START, 0.9)
        a.until(lambda s: s["page"] == HOME)
        self.finish(a)

    def test_spotify(self):
        self.desk.song = "Artist - Song"
        here = mock.patch.object(live.DeskSource, "fetch_song", lambda s, begins: "already")     # the song plays on this computer
        here.start()
        self.addCleanup(here.stop)
        a = self.app()
        a.go(MUSIC)
        time.sleep(0.5)
        a.shot("music_spotify")
        a.tap(CROSS)
        a.until(lambda s: s["page"] == SPOTIFY and s["state"] == ON and s["have"], 15)
        a.until(lambda s: s["title"] == "Artist - Song")
        a.shot("spotify")
        n = len(self.desk.did)
        a.tap(TRI, R, L)
        time.sleep(0.5)
        self.assertEqual([d[1] for d in self.desk.did[n:] if d[0] == "key" and d[2]], [0xB3, 0xB0, 0xB1])
        n = len(self.desk.did)
        a.hold(START, 0.9)
        a.until(lambda s: s["page"] == MUSIC)
        end = time.monotonic() + 5
        while ("close",) not in self.desk.did and time.monotonic() < end:
            time.sleep(0.05)
        self.assertNotIn(("key", 0xB3, True), self.desk.did[n:])       # only a song that was heard on the PSP is paused
        self.finish(a)

    def test_link_drops_and_key_is_taken_back(self):
        a = self.app()
        a.go(SCREEN)
        a.until(lambda s: s["state"] == ON and s["have"], 15)
        for i in range(2):
            view = next(iter(self.srv.relay.views.values()))
            view.pipe.sock.shutdown(2)
            a.until(lambda s: s["state"] != ON, 6)
            if not i:
                a.shot("desk_away")
            began = time.monotonic()
            a.until(lambda s: s["state"] == ON and s["have"], 12)
            print("  back after %.1f s" % (time.monotonic() - began))
        keys = self.srv.relay.keys
        kept = dict(keys.devices)
        for k, *_ in keys.rows():
            keys.remove(k)
        a.until(lambda s: s["state"] == ENDED and "off its list" in s["why"], 5)
        time.sleep(0.4)
        a.shot("key_view_ends")
        a.tap(CROSS)
        a.until(lambda s: "did not let this PSP in" in s["what"], 15)
        a.shot("key_refused_once")
        a.until(lambda s: "not on the Toughbook any more" in s["what"], 40)
        time.sleep(0.4)
        a.shot("key_taken_back")
        with keys.lock:                        # the list is back: the PSP has kept its key and comes back by itself
            keys.devices = kept
            keys._save()
        a.until(lambda s: s["net"] == 10 and s["what"].startswith("Connected"), 40)
        with open(a.config) as f:
            self.assertIn("link_key=", f.read())
        self.finish(a)


class Paper(Desktop):
    """a page with text that scrolls, grows and plays a film in a corner; it says when something changed"""
    chip = "here"

    def __init__(self):
        super().__init__()
        self.sheet = t.Sheet()

    def look(self, box, seconds):
        return self.sheet.picture(seconds)


class Patched(DeskViews):
    """only what changed goes out: does the app's screen show what the Toughbook shows, block by block?"""

    def alike(self, a, what, seconds=4):
        from PIL import ImageChops
        s = a.state()
        px, py = int(float(s["px"])) // 16, int(float(s["py"])) // 16
        end = time.monotonic() + seconds
        while True:
            d = ImageChops.difference(a.image("patched_%s_%s" % (self.env.get("AE_CHIP"), what)), self.desk.sheet.now).convert("L").reduce(16).tobytes()
            wrong = [(i % 30, i // 30, v) for i, v in enumerate(d) if v > 14 and not (abs(i % 30 - px) < 3 and abs(i // 30 - py) < 3)]
            if not wrong:
                return
            if time.monotonic() > end:
                self.desk.sheet.now.save(os.path.join(OUT, "patched_want.png"))
                raise AssertionError("%s: %d blocks are wrong: %s" % (what, len(wrong), wrong[:12]))
            time.sleep(0.3)                               # a busy test computer: the app's clock must run, too

    def test_blocks(self):
        import random
        for chip in os.environ.get("CHIPS", ",512,480,bad,512s").split(","):
            with self.subTest(chip=chip):
                self.desk = Paper()
                self.blocks(chip, self.desk.sheet, random.Random(chip or "x"))

    def blocks(self, chip, sheet, r):
        self.env = {"AE_CHIP": chip} if chip else {}
        a = self.app()
        a.go(SCREEN)
        a.until(lambda s: s["state"] == ON and s["have"], 15)
        end = time.monotonic() + 20
        while not a.state()["patches"]:                   # the chip's trial needs pictures
            self.assertLess(time.monotonic(), end, a.state())
            sheet.top_line = (sheet.top_line + 5) % 2400
            sheet.news += 1
            time.sleep(0.03)
        move(a, 440, 250)
        time.sleep(6.5)                                   # the help line goes
        self.alike(a, "start")
        view = self.srv.relay.views[a.ident]              # not that of a chip that failed before
        n = view.count - view.patched
        for i in range(25):
            sheet.words = "abc def ghi jkl mno pqr stu"[:i]
            sheet.news += 1
            time.sleep(0.03)
        self.alike(a, "typed")
        for by in (3, 16, 40, -7, -100, 9, 9, 9, 9, 9, 9, 200, 1, 1, 1):
            sheet.top_line = min(2400, max(0, sheet.top_line + by))
            sheet.news += 1
            time.sleep(0.05)
        self.alike(a, "scrolled")
        s0, t0 = a.state(), time.monotonic()
        while time.monotonic() - t0 < 4:                  # everything at once, faster than it can go out
            k = r.randrange(5)
            if k == 0:
                sheet.words = "x" * r.randrange(28)
            elif k == 1:
                sheet.film = not sheet.film
            elif k == 2:
                sheet.fade = r.randrange(256)
            else:
                sheet.top_line = min(2400, max(0, sheet.top_line + r.randrange(-60, 70)))
            sheet.news += 1
            time.sleep(0.012)
        s1 = a.state()
        rate = (s1["shown"] - s0["shown"]) / (time.monotonic() - t0)
        self.alike(a, "wild")
        self.assertEqual(a.state()["asked"], 0)
        pack = view.patches.pack
        def not_onto_this(image, want, number):           # one that does not fit onto what the PSP has
            data = pack(image, want, number + 3)
            if data:
                view.patches.pack = pack
            return data
        view.patches.pack = not_onto_this
        sheet.words = "lost"
        sheet.news += 1
        a.until(lambda s: s["asked"] == 1, 3)
        self.alike(a, "lost")
        s = a.state()
        print("  chip %-4s says %2d: %.1f a second, %d shown, %d of them patches, %d whole ones asked for, strips %d" % (
            chip or "none", s["chip"], rate, s["shown"], s["patches"], s["asked"], s["strip"]))
        self.assertGreater(rate, 20)
        self.assertEqual(s["asked"], 1)
        self.assertEqual(s["strip"] > 0, chip in ("512", "480"))
        self.assertEqual(s["strip"] < 0, chip == "512s")
        a.hold(START, 0.9)                                # the next view starts with it at once
        a.until(lambda s: s["page"] == HOME)
        sheet.news += 1                                   # a desk's first look always brings a picture
        a.tap(CROSS)                                      # the same tile
        a.until(lambda s: s["state"] == ON and s["have"], 15)
        view = self.srv.relay.views[a.ident]
        self.assertIsNotNone(view.patches)
        time.sleep(6.5)
        self.alike(a, "again", 12)
        self.finish(a)


class Films(Base):
    setUp = lambda self: self.make()

    def make(self):
        Base.setUp(self)
        self.films = os.path.join(self.tmp.name, "films", "Movies")
        os.makedirs(self.films)
        for name in ("A.Night.To.Test.1961.1080p.mkv", "Second Film.mp4"):
            subprocess.run(["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc2=s=640x360:r=24:d=40", "-f", "lavfi", "-i", "sine=f=440:r=44100:d=40",
                            "-ac", "2", "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", os.path.join(self.films, name)], check=True)
        self.srv.relay.cfg.change({"movie_dirs": [self.films]})
        with open(os.path.join(self.srv.relay.base, "sites.txt"), "w") as f:
            f.write("films|Old films|Some Archive|since 1996|Films whose rights have ended|https://example.org/films\ngames|Homebrew|Some Games|since 1998|Free games|https://example.org/games\n")

    def test_film(self):
        a = self.app()
        a.go(MOVIES)
        a.until(lambda s: not s["busy"])
        time.sleep(1.2)
        a.shot("movies")
        a.tap(CROSS)
        s0 = a.until(lambda s: s["page"] == FILM and s["state"] == ON and s["have"] and s["at"] >= 2, 15)
        t0 = time.monotonic()
        time.sleep(5)
        s1 = a.state()
        print("  film: %.1f pictures a second, sound %d ms, gaps %d" % ((s1["shown"] - s0["shown"]) / (time.monotonic() - t0), s1["sound"], s1["gaps"]))
        self.assertGreater((s1["shown"] - s0["shown"]) / (time.monotonic() - t0), 14)
        self.assertLessEqual(s1["gaps"], 1)
        a.tap(RIGHT)
        a.until(lambda s: s["at"] >= 15, 6)
        a.shot("film")
        a.tap(CROSS)
        a.until(lambda s: s["video"] == 1, 5)
        time.sleep(0.5)
        a.shot("film_paused")
        a.tap(CROSS)
        a.until(lambda s: s["video"] == 2, 5)
        a.tap(CIRCLE)
        a.until(lambda s: s["page"] == MOVIES)
        a.tap(RIGHT)
        time.sleep(1.0)
        a.shot("movies_find")
        self.finish(a)
        got = tones(a.sound[0], a.sound[1][int(a.sound[0] * 4 * 0) // 4 * 4:a.sound[0] * 4 * 6], (440, 440))
        print("  tones %.2f %.2f" % tuple(got))
        self.assertGreater(min(got), 0.8)


    def test_film_while_windows_examines_ffmpeg(self):
        """its first start after a restart takes longer than the 9 s after which the app gives up on a silent server"""
        own = os.path.join(self.tmp.name, "ffmpeg")
        with open(own, "w") as f:
            f.write('#!/bin/sh\n[ -e "$0.seen" ] || sleep 14\n: > "$0.seen"\nexec ffmpeg "$@"\n')
        os.chmod(own, 0o755)
        relay_ = self.srv.relay
        relay_.movies.ffmpeg = lambda: own
        shown, show = [], relay_.show
        relay_.show = lambda *a, **k: (shown.append(time.monotonic()), show(*a, **k))
        a = self.app()
        a.go(MOVIES)
        a.until(lambda s: not s["busy"])
        a.tap(CROSS)
        a.until(lambda s: shown, 5)
        time.sleep(6)
        a.shot("film_waits")
        a.until(lambda s: s["page"] == FILM and s["state"] == ON and s["have"], 25)
        took = time.monotonic() - shown[0]
        print("  film: first picture after %.1f s, opened %d time(s)" % (took, len(shown)))
        self.assertGreater(took, 13)
        self.assertEqual(len(shown), 1)               # it never hung up
        a.until(lambda s: s["at"] >= 2, 8)
        self.finish(a)


class Rest(WebBase):
    def put_new_version(self, path, name):
        """as the owner does it: into the server's folder app-update"""
        there = self.srv.relay.games.own
        os.makedirs(there, exist_ok=True)
        shutil.copy(path, os.path.join(there, name))

    def test_game_from_the_web_to_the_card(self):
        z = t.io.BytesIO()
        with t.zipfile.ZipFile(z, "w") as f:
            f.writestr("PSP/GAME/GREAT/EBOOT.PBP", t.tiny_pbp())
            f.writestr("PSP/GAME/GREAT/data.bin", b"d" * 50000)
        t.Site.pages["/game.zip"] = (z.getvalue(), "application/zip")
        t.Site.pages["/list"] = (b"<!doctype html><title>Free games</title><meta name=viewport content='width=device-width'><a href=/game.zip style='display:block;font-size:40px;height:200px;background:#fd8'>Great Game</a>", "text/html")
        self.srv.relay.games.kept = os.path.join(self.tmp.name, "kept")
        with open(os.path.join(self.srv.relay.base, "sites.txt"), "w") as f:
            f.write("games|Homebrew|My games site|since 1998|Free games for the PSP|%s\ngames|Homebrew|Another|since 1999|More of them|https://example.org/\ngames|Text adventures|Third|since 1992|Stories|https://example.org/3\n" % self.url("/list"))
        a = self.app()
        a.go(GAMES)
        a.until(lambda s: not s["busy"])
        time.sleep(0.8)
        a.shot("games_get")
        a.tap(LEFT)
        a.until(lambda s: not s["busy"])
        time.sleep(0.8)
        a.shot("games_add")
        a.tap(CROSS)
        a.until(lambda s: s["page"] == WEB and s["title"] == "Free games", 40)
        time.sleep(0.8)
        move(a, 200, 80)
        a.tap(CROSS)
        a.until(lambda s: "is ready" in s["got"], 20)
        a.shot("games_downloaded")
        a.tap(SELECT, CROSS)
        a.until(lambda s: s["page"] == GAMES, 5)
        time.sleep(1.0)
        a.shot("games_new")
        a.tap(CROSS)
        there = os.path.join(os.path.dirname(os.path.dirname(a.card)), "GREAT")
        end = time.monotonic() + 15
        while time.monotonic() < end and not (os.path.exists(os.path.join(there, "EBOOT.PBP")) and os.path.exists(os.path.join(there, "data.bin"))):
            time.sleep(0.1)
        time.sleep(1.5)
        a.shot("games_installed")
        with open(os.path.join(there, "EBOOT.PBP"), "rb") as f:
            self.assertEqual(f.read(), t.tiny_pbp())
        with open(os.path.join(there, "data.bin"), "rb") as f:
            self.assertEqual(f.read(), b"d" * 50000)
        a.tap(RIGHT)
        time.sleep(0.8)
        a.shot("games_on_card")
        self.finish(a)

    def test_new_version_of_the_app(self):
        """HOME offers a newer ANY ENGINE from the Toughbook's list: one press puts it on the card, the old one stays as EBOOT.OLD"""
        self.srv.relay.games.kept = os.path.join(self.tmp.name, "kept")
        with open(self.srv.relay.catalog_path, "w") as f:
            f.write("")
        with open(os.path.join(ROOT, "src", "ui.h")) as f:
            now = f.read().split('#define APP_VERSION "')[1].split('"')[0]
        major, minor = map(int, now.split("."))
        new = {}
        for v in ("%d.%d" % (major, minor), "%d.%d" % (major, minor + 1), "%d.%d" % (major, minor - 1) if minor else "5.2"):     # only the one in the middle is newer
            z = os.path.join(self.tmp.name, "new%s.zip" % v)
            new[v] = t.tiny_pbp("ANY Engine v" + v) + b"n" * 900000 + v.encode()
            with t.zipfile.ZipFile(z, "w") as f:
                f.writestr("PSP/GAME/ANY_ENGINE/EBOOT.PBP", new[v])
            self.put_new_version(z, "ANY ENGINE %s.zip" % v)
        a = self.app()
        with open(os.path.join(a.card, "EBOOT.PBP"), "wb") as f:
            f.write(b"the old one")
        time.sleep(1.0)
        a.shot("self_ask")
        a.tap(CIRCLE)                                     # later: it stays away until SETUP asks
        a.go(GAMES)
        a.until(lambda s: not s["busy"])
        time.sleep(0.6)
        a.shot("self_not_a_game")
        a.tap(START)
        time.sleep(0.3)
        a.tap(SELECT)
        a.until(lambda s: s["page"] == SETUP)
        a.tap(DOWN, DOWN, DOWN, DOWN, DOWN)
        time.sleep(0.6)
        a.shot("self_setup")
        a.tap(CROSS)
        a.until(lambda s: s["page"] == HOME, 8)
        time.sleep(0.6)
        a.tap(CROSS)
        time.sleep(0.25)
        a.shot("self_runs")
        end = time.monotonic() + 15
        while time.monotonic() < end and not os.path.exists(os.path.join(a.card, "EBOOT.OLD")):
            time.sleep(0.1)
        time.sleep(1.0)
        a.shot("self_done")
        with open(os.path.join(a.card, "EBOOT.PBP"), "rb") as f:
            self.assertEqual(f.read(), new["%d.%d" % (major, minor + 1)])
        with open(os.path.join(a.card, "EBOOT.OLD"), "rb") as f:
            self.assertEqual(f.read(), b"the old one")
        self.assertFalse(os.path.exists(os.path.join(a.card, "EBOOT.NEW")))
        a.say("tap %x 4" % CROSS)                         # close it
        self.assertEqual(a.p.wait(5), 0)
        self.finish(a)

    def test_it_looks_again_by_itself(self):
        """the PSP lies there with HOME on; a version that comes to the Toughbook meanwhile is offered"""
        self.srv.relay.games.kept = os.path.join(self.tmp.name, "kept")
        with open(self.srv.relay.catalog_path, "w") as f:
            f.write("")
        a = self.app()
        with open(os.path.join(a.card, "EBOOT.PBP"), "wb") as f:
            f.write(b"the old one")
        a.say("again 1.5")
        time.sleep(3)
        a.shot("self_none_yet")
        z = os.path.join(self.tmp.name, "new.zip")
        with t.zipfile.ZipFile(z, "w") as f:
            f.writestr("PSP/GAME/ANY_ENGINE/EBOOT.PBP", t.tiny_pbp("ANY Engine v9.9") + b"n" * 90000)
        self.put_new_version(z, "ANY ENGINE 9.9.zip")
        time.sleep(3)
        a.shot("self_came")
        a.tap(CROSS)
        end = time.monotonic() + 15
        while time.monotonic() < end and not os.path.exists(os.path.join(a.card, "EBOOT.OLD")):
            time.sleep(0.1)
        time.sleep(0.3)
        with open(os.path.join(a.card, "EBOOT.PBP"), "rb") as f:
            self.assertIn(b"n" * 90000, f.read())
        self.finish(a)

    def test_newest_already(self):
        with open(self.srv.relay.catalog_path, "w") as f:
            f.write("")
        a = self.app()
        a.go(SETUP)
        a.tap(DOWN, DOWN, DOWN, DOWN, DOWN, CROSS)
        a.until(lambda s: not s["busy"])
        time.sleep(0.8)
        a.shot("self_newest")
        self.assertEqual(a.state()["page"], SETUP)
        a.tap(START)
        time.sleep(0.3)
        a.tap(SQUARE)
        time.sleep(0.5)
        a.shot("map_more")
        a.tap(CROSS)                                      # Find Wi-Fi from the START map
        a.until(lambda s: s["page"] == SETUP, 5)
        time.sleep(2.5)
        a.shot("map_wifi")
        self.finish(a)

    def test_icloud_asks_for_the_pin(self):
        with mock.patch.dict(relay.WINDOWS, {"icloud": self.url("/")}), mock.patch.object(relay.Handler, "_pin_popup", lambda *a, **k: None):
            a = self.app()
            a.go(ICLOUD)
            a.until(lambda s: s["pin"], 15)
            time.sleep(0.4)
            a.shot("icloud_pin")
            write(a, "000000", digits=True)
            a.tap(START)
            a.until(lambda s: s["pin"] and not s["pinned"], 10)
            time.sleep(1.2)
            write(a, str(self.srv.relay.cfg.get("web_pin")), digits=True)
            a.tap(START)
            a.until(lambda s: s["state"] == ON and s["title"] == "Little shop", 40)
            a.shot("icloud")
            self.assertIn("-icloud", self.srv.relay.windows["icloud"].profile if hasattr(self.srv.relay, "windows") else "-icloud")
            a.hold(START, 0.9)
            a.until(lambda s: s["page"] == HOME)
            self.finish(a)


class More(WebBase):
    def test_every_page(self):
        """each screen by its button on the START map"""
        a = self.app()
        for name, page, keys in (("home", HOME, (UP,)), ("silence", SILENCE, (TRI,)), ("games", GAMES, (CROSS,)), ("movies", MOVIES, (LEFT,)), ("music", MUSIC, (RIGHT,)),
                                 ("setup", SETUP, (SELECT,)), ("notes", NOTES, (SQUARE, LEFT)), ("draw", DRAW, (SQUARE, RIGHT))):
            a.tap(START)
            time.sleep(0.4)
            if page in (SILENCE, NOTES):
                if page == NOTES:
                    a.tap(SQUARE)
                    keys = keys[1:]
                    time.sleep(0.4)
                a.shot("map_%s" % name)
            a.tap(*keys)
            a.until(lambda s: s["page"] == page, 5)
            time.sleep(0.9)
            a.shot("page_" + name)
        self.finish(a)

    def test_video_fills_the_screen(self):
        film = os.path.join(self.tmp.name, "v.webm")
        subprocess.run(["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc2=s=640x360:r=24:d=30", "-f", "lavfi", "-i", "sine=f=440:d=30", "-c:v", "libvpx", "-deadline", "realtime", "-cpu-used", "8", "-b:v", "800k", film], check=True)
        with open(film, "rb") as f:
            t.Site.pages["/v.webm"] = (f.read(), "video/webm")
        t.Site.pages["/watch"] = (b"<!doctype html><title>Watch it</title><meta name=viewport content='width=device-width'><p>A film<p><video src=/v.webm width=300 controls></video><p style='height:900px'>more", "text/html")
        a = self.web("/watch")
        a.until(lambda s: s["video"] == 1, 10)
        time.sleep(0.6)
        a.shot("video_page")
        a.tap(SELECT)
        time.sleep(0.2)
        a.tap(CROSS)                                      # first line: fill the screen
        s = a.until(lambda s: s["fit"] == 1 and s["video"] == 2, 8)
        time.sleep(3)
        s1 = a.state()
        print("  video: at %s s of %s, %d pictures" % (s1["at"], s1["len"], s1["shown"] - s["shown"]))
        self.assertGreater(s1["at"], 1)
        a.shot("video_full")
        a.tap(CROSS)
        a.until(lambda s: s["video"] == 1, 5)
        a.tap(RIGHT)
        time.sleep(0.8)
        self.assertGreater(a.state()["at"], 9)
        a.tap(CROSS)
        a.until(lambda s: s["video"] == 2, 5)
        a.tap(CIRCLE)
        a.until(lambda s: s["fit"] == 0, 5)
        time.sleep(0.5)
        a.shot("video_back")
        self.finish(a)

    def test_only_the_pairing_key(self):
        with mock.patch.object(relay.Handler, "_pin_popup", lambda *a, **k: None):
            a = self.app(own=False)
            a.go(WEB)
            a.until(lambda s: s["pin"], 15)
            write(a, str(self.srv.relay.cfg.get("web_pin")), digits=True)
            a.tap(START)
            a.until(lambda s: s["state"] == ON and s["have"], 40)
            self.finish(a)


if __name__ == "__main__":
    unittest.main(verbosity=2)
