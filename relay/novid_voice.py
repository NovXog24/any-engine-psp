"""Voice for the PSP: hold a button, talk, and the words are there.

The PSP sends what its microphone hears over its own protected link.  The
words are found on this computer by ears/novid_ears.py, a program of its own
that runs only while somebody talks and for a few minutes after.  Neither the
sound nor the words are kept, and neither ever leaves this computer.

    listen(pipe, ears, wish, log, ...)      one spoken sentence
"""
import importlib.util
import json
import os
import queue
import re
import struct
import subprocess
import sys
import threading
import time

HEAR, HEARD = 22, 23                       # PSP -> here (novid_live.py)
REC = struct.Struct("<BBHI")
STATE, STILL_THERE, BYE = 3, 5, 6
BLOCK = 260                                # 512 samples, 4 bits each
RATE = 22050
LONGEST = 45.0                             # seconds that one sentence may take
IDLE = 600.0                               # then the engine leaves the memory
QUIET = getattr(subprocess, "CREATE_NO_WINDOW", 0)


class Deaf(Exception):
    """Why nobody listens, as the PSP shows it."""


class Ears:
    """The speech engine: one helper program, one sentence at a time."""

    def __init__(self, base, python=None):
        self.base = os.path.join(base, "ears")
        self.program = os.path.join(self.base, "novid_ears.py")
        self.given = python or (lambda: "")
        self.lock = threading.Lock()       # start, end, what is being asked
        self.turn_lock = threading.Lock()  # one sentence at a time
        self.p = None
        self.ready_ms = 0
        self.turn, self.news = 0, queue.Queue()
        self.used = 0.0

    def python(self):
        """The Python that has the speech runtime: the one in the settings,
        Silence's own copy, or this one."""
        home = os.path.dirname(os.path.dirname(self.base))
        for p in (self.given(), os.path.join(home, "silence-full", "python",
                                             "python.exe")):
            if p and os.path.isfile(p):
                return p
        here = all(map(importlib.util.find_spec, ("numpy", "onnxruntime")))
        return sys.executable if here else ""

    def missing(self):
        """Empty, or what is not there."""
        model = os.path.join(self.base, "model.int8.onnx")
        if not (os.path.isfile(self.program) and os.path.isfile(model) and
                os.path.isfile(os.path.join(self.base, "tokens.txt"))):
            return "voice typing is not installed on the Toughbook yet"
        return "" if self.python() else "the speech engine has no Python"

    def running(self):
        return self.p is not None and self.p.poll() is None

    def _start(self):
        if self.running():
            return
        self.ready_ms = 0
        p = self.p = subprocess.Popen(
            [self.python(), "-I", "-u", self.program], cwd=self.base,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, creationflags=QUIET)
        threading.Thread(target=self._read, args=(p,), daemon=True).start()
        threading.Thread(target=self._rest, args=(p,), daemon=True).start()

    def _read(self, p):
        for line in p.stdout:
            try:
                d = json.loads(line)
            except ValueError:
                continue
            if "ready" in d:
                self.ready_ms = max(1, int(d["ready"]))
            elif d.get("n") == self.turn:
                self.news.put(d)
        self.news.put({"gone": True})

    def _rest(self, p):
        while p.poll() is None:
            time.sleep(5)
            with self.lock:
                if time.monotonic() - self.used > IDLE:
                    self._end(p)

    @staticmethod
    def _end(p):
        try:
            p.stdin.close()                # it ends by itself, else by force
            p.wait(3)
        except (OSError, subprocess.TimeoutExpired):
            p.kill()

    def stop(self):
        with self.lock:
            if self.running():
                self._end(self.p)

    def tell(self, kind, data=b""):
        with self.lock:
            self.used = time.monotonic()
            try:
                self._start()
                self.p.stdin.write(struct.pack("<IBI", self.turn, kind,
                                               len(data)) + data)
                self.p.stdin.flush()
            except (OSError, ValueError):
                raise Deaf("the speech engine stopped. Try again") from None

    def begin(self):
        """A new sentence; the engine wakes up while it is spoken."""
        if not self.turn_lock.acquire(timeout=3):
            raise Deaf("somebody else is talking to the Toughbook")
        self.turn = self.turn % 0xFFFFFF + 1
        self.news = queue.Queue()
        try:
            self.tell(3)
        except Deaf:
            self.turn_lock.release()
            raise

    def wake(self):
        """A PSP is here: so the first words need not wait for the engine."""
        def run():
            if self.turn_lock.acquire(timeout=0):
                try:
                    if not self.running():
                        self.tell(3)
                except Deaf:
                    pass
                finally:
                    self.turn_lock.release()
        if not self.running() and not self.missing():
            threading.Thread(target=run, name="ears-wake",
                             daemon=True).start()

    def end(self, whole):
        try:
            if not whole and self.running():
                self.tell(5)
        except Deaf:
            pass
        self.turn_lock.release()


def tidy(text):
    """What was said, as it is written: "youtube dot com" -> youtube.com"""
    t = " ".join(str(text).split())
    return re.sub(r"(?i)\b([a-z0-9-]+) (?:dot|d\.) ?(com|org|net|io|gov|edu|"
                  r"tv|co|me)\b", lambda m: m.group(1).lower() + "." +
                  m.group(2).lower(), t)[:600]


def better_gain(gain, peak):
    """The microphone's gain for the next sentence, 0 = leave it."""
    if not 256 <= gain <= 32767 or peak <= 0:
        return 0
    if peak < 1500:
        new = min(16384, gain * 2)
    elif peak > 32000:
        new = max(1024, gain * 2 // 3)
    else:
        return 0
    return 0 if new == gain else new


def heard(ears, blocks, log, seconds=40):
    """One whole sentence that is there already (PC-AI.html): its words."""
    if len(blocks) < BLOCK * 8 or len(blocks) % BLOCK:
        raise Deaf("the sound did not arrive whole")
    began, whole, how = time.monotonic(), False, "no answer"
    ears.begin()
    try:
        ears.tell(1, blocks)
        ears.tell(4, b"[]")
        while True:
            left = began + seconds - time.monotonic()
            if left <= 0:
                raise Deaf("that took too long")
            try:
                d = ears.news.get(timeout=left)
            except queue.Empty:
                continue
            if d.get("gone") or d.get("err"):
                raise Deaf("the speech engine stopped. Try again")
            if d.get("end"):
                whole, text = True, tidy(d["text"])
                how = "%.1f s of speech, %d words found in %d ms" % (
                    d["seconds"], len(text.split()), d["ms"])
                return text
    finally:
        ears.end(whole)
        log("voice (card page): " + how)


def listen(pipe, ears, wish, log, place="", hints=(), seconds=LONGEST):
    """One sentence: sound comes up until the button is let go, the words so
    far and then the final ones go down.  Returns the words ("" = none)."""
    began = last_sent = time.monotonic()
    buf, facts, n = b"", {}, 0
    said, asked, over = None, 0.0, 0.0     # over: when the button was let go
    fresh = 0                              # blocks since the last question
    rest = 0.0                             # no further question before this
    how = "thrown away"
    begun = whole = False
    try:
        ears.begin()
        begun = True
        while True:
            now = time.monotonic()
            if now - began > seconds + 30:
                raise Deaf("that took too long")
            data = pipe.recv(0.02 if over or asked else 0.05)
            if data == b"":
                return ""                  # thrown away, or the link broke
            if data:
                buf += data
                sound = []
                while len(buf) >= REC.size:
                    kind, _, _, size = REC.unpack_from(buf)
                    if size > 4096:
                        raise Deaf("the sound did not arrive whole")
                    if len(buf) < REC.size + size:
                        break
                    body, buf = buf[REC.size:REC.size + size], \
                        buf[REC.size + size:]
                    if kind == HEAR and size == BLOCK and not over:
                        sound.append(body)
                    elif kind == HEARD and not over:
                        over = time.monotonic()
                        for line in body.decode("ascii", "replace").split(
                                "\n"):
                            k, eq, v = line.partition("=")
                            if eq:
                                facts[k] = v.strip()
                if sound:
                    n += len(sound)
                    fresh += len(sound)
                    ears.tell(1, b"".join(sound))
                if over and "end" not in facts:
                    facts["end"] = "1"
                    ears.tell(4, json.dumps(list(hints)).encode())
            now = time.monotonic()
            # the words so far, as often as this computer manages easily
            if not over and not asked and ears.ready_ms and now > rest and \
                    fresh * 512 > RATE * 0.45 and n * 512 > RATE * 0.8:
                asked, fresh = now, 0
                ears.tell(2)
            try:
                d = ears.news.get_nowait()
            except queue.Empty:
                d = None
            if d is not None:
                if d.get("gone"):
                    raise Deaf("the speech engine stopped. Try again")
                if d.get("err"):
                    raise Deaf("the speech engine: " + d["err"][:90])
                text = tidy(d["text"])
                if d.get("end"):
                    whole = True
                    how = "%.1f s of speech, %d %s found in %d ms" % (
                        d["seconds"], len(text.split()),
                        "word" if len(text.split()) == 1 else "words",
                        d["ms"])
                    facts.update(peak=str(d.get("peak", 0)),
                                 wait="%.1f" % (now - over))
                    out = "said=%s\nfinal=1\n" % text
                    go = wish(text) if text else None
                    if go:
                        out += "go=%s\n" % go[1]
                    try:
                        new = better_gain(int(facts.get("gain") or 0),
                                          int(d.get("peak") or 0))
                    except ValueError:
                        new = 0
                    if new:
                        out += "gain=%d\n" % new
                    pipe.send(STATE, out.encode("ascii", "replace"))
                    return text
                asked = 0.0
                rest = now + max(0.15, d["ms"] / 1000.0 * 1.2)
                if text != said and not over:
                    said, last_sent = text, now
                    pipe.send(STATE, ("said=%s\n" % text).encode(
                        "ascii", "replace"))
            if now - last_sent > 4:
                last_sent = now
                pipe.send(STILL_THERE)
    except Deaf as e:
        how = str(e)
        try:
            pipe.send(BYE, how.encode("ascii", "replace"))
        except OSError:
            pass
        return ""
    finally:
        if begun:
            ears.end(whole)
        log("voice (%s): %s%s" % (place or "?", how, "".join(
            ", %s %s" % (label, facts[k]) for k, label in (
                ("loud", "loudest"), ("wait", "answer after s"),
                ("lost", "lost"), ("err", "err"), ("gain", "gain"))
            if facts.get(k) not in (None, "", "0", "00000000"))))
