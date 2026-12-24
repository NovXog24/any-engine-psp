#!/usr/bin/env python3
"""The live link: the Toughbook's picture and sound on the PSP, the PSP's
buttons on the Toughbook.  relay.py uses this file; it runs nothing by itself.

One connection carries everything, always inside TLS 1.2 with a pre-shared
key (PSK-CHACHA20-POLY1305): no certificate, no account, no outside service.
Each device has its own 256-bit key in link_keys.json, locked to this Windows
user, and can be taken off the list at any time:

    python novid_live.py list              the devices that may connect
    python novid_live.py add-card D:\\      give the PSP card in D: its own key
                                          (and, if it has none, this address)
    python novid_live.py remove <id>       that device can never connect again
    python novid_live.py remove all        and none of the others

Records both ways: kind (1 byte), flags (1), number (2), length (4, little
endian), then the data.  live.c in the PSP app is the other end.
"""
import base64
import collections
import hashlib
import importlib.util
import io
import json
import os
import queue
import re
import secrets
import select
import shutil
import ssl
import struct
import subprocess
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
W, H = 480, 272                    # the PSP's screen
REC = struct.Struct("<BBHI")
# to the PSP
PICTURE, SOUND, STATE, SAY, STILL_THERE, BYE, PATCH = 1, 2, 3, 4, 5, 6, 7
MORE = 0x80                        # flag: the picture goes on in the next one
# from the PSP
GOT, POINT, SCROLL, KEY, TEXT, DO = 16, 17, 18, 19, 20, 21
# 22 and 23, on a connection of their own: spoken sentences (novid_voice.py)
MAX_IN = 4096                      # largest record accepted from the PSP

PAIR = "pair"                      # identity of a PSP that only has the key
PAIR_SALT = b"NOVID PSP link 1"
PAIR_ROUNDS = 10000                # the PSP needs half a second for these
SENDBUF = 24 * 1024                # little on its way: buttons act at once
PIECE = 4096 - REC.size            # of a picture: sound goes in between

WINDOW = 2                         # pictures on their way at the same time
FPS = 18.0                         # pictures a second that are aimed for
TOP_FPS = 20.0                     # and never more than these
DESK_FPS, DESK_TOP = 24.0, 30.0    # the same for the Toughbook's own screen
PATCH_FPS = 30.0                   # both, when only what changed goes out
REST = 1.2                         # seconds; then a whole one, as good as REST_Q
REST_Q = 90
MIN_Q, MAX_Q, STILL_Q = 22, 78, 86
STILL_AFTER = 0.35                 # nothing moves: send it once more, sharp


class Closed(Exception):
    """The live view ends; the text is shown on the PSP."""


def swap(new, old):
    """os.replace that waits a moment for whoever has the file open: Windows
    says no while a virus scanner or another thread reads it."""
    for tries in range(8):
        try:
            return os.replace(new, old)
        except PermissionError:
            if tries == 7:
                raise
            time.sleep(0.1)


# --------------------------------------------------------------------------
# Who may connect
# --------------------------------------------------------------------------

def dpapi(blob, lock):
    """Encrypt (lock) or decrypt with this Windows user's own key."""
    if os.name != "nt":
        return blob                        # tests on other systems
    import ctypes
    from ctypes import wintypes as wt

    class Blob(ctypes.Structure):
        _fields_ = [("size", wt.DWORD), ("data", ctypes.c_void_p)]

    crypt = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel = ctypes.WinDLL("kernel32")
    ptr = ctypes.c_void_p
    fn = crypt.CryptProtectData if lock else crypt.CryptUnprotectData
    fn.restype = wt.BOOL
    fn.argtypes = (ctypes.POINTER(Blob), ptr, ptr, ptr, ptr, wt.DWORD,
                   ctypes.POINTER(Blob))
    kernel.LocalFree.restype, kernel.LocalFree.argtypes = ptr, (ptr,)
    buf = ctypes.create_string_buffer(blob, len(blob))
    given, out = Blob(len(blob), ctypes.addressof(buf)), Blob()
    if not fn(ctypes.byref(given), None, None, None, None, 1,
              ctypes.byref(out)):
        raise OSError("DPAPI error %d" % ctypes.get_last_error())
    try:
        return ctypes.string_at(out.data, out.size)
    finally:
        ctypes.memset(out.data, 0, out.size)
        kernel.LocalFree(out.data)


CARD_OF = "PC AI, card of "              # and the PSP it belongs to


class LinkKeys:
    """link_keys.json: the devices that may connect, each with its own key.
    Read again whenever the file changes, so `remove` works at once."""

    def __init__(self, base, pairing_key=None):
        self.path = os.path.join(base, "link_keys.json")
        self.copy = self.path + ".copy"    # in case the first one is damaged
        self.pairing_key = pairing_key or (lambda: "")
        self.lock = threading.Lock()
        self.stamp, self.devices = None, {}
        self.pair_for, self.pair_key = None, b""

    def _load(self):
        stamp = self._stamp()
        if stamp is not None and stamp == self.stamp:
            return
        # A file that is damaged or in use for a moment never costs a device
        # its place: what is known stays, else the second copy has it.
        found = self._read(self.path)
        if found is None:
            if self.stamp is None:
                self.devices = self._read(self.copy) or self.devices
            return
        self.stamp, self.devices = stamp, found
        try:
            if not os.path.exists(self.copy):
                shutil.copyfile(self.path, self.copy)
        except OSError:
            pass

    def _stamp(self):
        try:
            st = os.stat(self.path)
            return st.st_mtime_ns, st.st_size
        except OSError:
            return None

    @staticmethod
    def _read(path):
        found = {}
        try:
            with open(path, "r", encoding="utf-8") as f:
                rows = json.load(f)["devices"]
            for name, row in rows.items():
                key = dpapi(base64.b64decode(row["key"]), False)
                if len(key) == 32:
                    found[name] = dict(row, key=key)
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            return None
        return found

    def _save(self):
        rows = {n: dict(d, key=base64.b64encode(dpapi(d["key"], True)).decode())
                for n, d in self.devices.items()}
        for path in (self.path, self.copy):    # a removed one leaves both
            tmp = path + ".tmp"
            if os.path.exists(tmp):
                os.remove(tmp)
            with open(tmp, "w", encoding="utf-8", opener=lambda p, flags:
                      os.open(p, flags, 0o600)) as f:    # only for its owner
                json.dump({"devices": rows}, f, indent=2)
                f.flush()
                os.fsync(f.fileno())
            swap(tmp, path)
        self.stamp = None

    def key_for(self, identity):
        """The 32-byte key of this device, b"" when it may not connect."""
        with self.lock:
            if identity == PAIR:
                text = str(self.pairing_key() or "")
                if text and text != self.pair_for:
                    self.pair_key = hashlib.pbkdf2_hmac(
                        "sha256", text.encode(), PAIR_SALT, PAIR_ROUNDS)
                    self.pair_for = text
                return self.pair_key if text else b""
            self._load()
            d = self.devices.get(identity)
            return d["key"] if d else b""

    def add(self, name, kind="psp"):
        """A new device: (id, key as 64 hex digits)."""
        with self.lock:
            self._load()
            ident = "%s-%s" % (kind, secrets.token_hex(4))
            key = secrets.token_bytes(32)
            self.devices[ident] = {
                "name": name[:40], "key": key,
                "added": time.strftime("%Y-%m-%d %H:%M")}
            self._save()
            return ident, key.hex()

    def named(self, name, kind="card"):
        """The device of this kind with this name, or ""."""
        with self.lock:
            self._load()
            return next((i for i, d in self.devices.items()
                         if i.startswith(kind + "-") and
                         d.get("name") == name[:40]), "")

    def remove(self, ident):
        """This device is out, and with a PSP the page on its memory card.
        "all": every device."""
        with self.lock:
            self._load()
            if ident == "all":
                self.devices = {}
            elif self.devices.pop(ident, None) is None:
                return False
            else:
                for i in [i for i, d in self.devices.items()
                          if d.get("name") == CARD_OF + ident]:
                    del self.devices[i]
            self._save()
            return True

    def rows(self):
        with self.lock:
            self._load()
            return [(n, d.get("name", ""), d.get("added", ""))
                    for n, d in sorted(self.devices.items())]


class Link:
    """TLS with a key both sides already have."""

    def __init__(self, keys):
        self.keys = keys
        self.seen = threading.local()
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.minimum_version = ctx.maximum_version = ssl.TLSVersion.TLSv1_2
        ctx.set_ciphers("PSK-CHACHA20-POLY1305")
        ctx.options |= ssl.OP_NO_TICKET
        ctx.set_psk_server_callback(self._psk)
        self.ctx = ctx

    def _psk(self, identity):
        self.seen.name = None
        if (identity or "").startswith("card-"):
            return b""                     # PC-AI.html: only its own door
        key = self.keys.key_for(identity or "")
        if key:
            self.seen.name = identity
        return key

    def wrap(self, sock):
        """The protected socket.  Nothing has been said on it yet: next comes
        its do_handshake(), in the same thread, and then who()."""
        self.seen.name = None
        return self.ctx.wrap_socket(sock, server_side=True,
                                    do_handshake_on_connect=False)

    def who(self):
        return self.seen.name


class Pipe:
    """Records over the protected connection, both directions at once.
    Sound never waits longer than for one piece of a picture."""

    def __init__(self, sock):
        sock.setblocking(False)
        self.sock = sock
        self.tls = threading.Lock()        # one TLS call at a time
        self.turn = threading.Condition()  # one record at a time
        self.busy = False
        self.hurry = 0

    def _wait(self, write, seconds):
        r, w, _ = select.select([] if write else [self.sock],
                                [self.sock] if write else [], [], seconds)
        return bool(r or w)

    def send(self, kind, data=b"", number=0, flags=0, seconds=8.0):
        """One record.  A picture goes out in pieces."""
        view = memoryview(data)
        size = PIECE if kind == PICTURE else max(1, len(view))
        while True:
            part, view = view[:size], view[size:]
            more = MORE if len(view) else 0
            self._one(REC.pack(kind, flags | more, number & 0xFFFF,
                               len(part)) + bytes(part),
                      kind != PICTURE, time.monotonic() + seconds)
            if not more:
                return

    def _one(self, piece, first, end):
        with self.turn:
            self.hurry += first
            while self.busy or (self.hurry and not first):
                self.turn.wait(1.0)
            self.hurry -= first
            self.busy = True
        try:
            self._out(memoryview(piece), end)
        finally:
            with self.turn:
                self.busy = False
                self.turn.notify_all()

    def _out(self, piece, end):
        while len(piece):
            write = True
            with self.tls:
                try:
                    n = self.sock.send(piece)
                except (ssl.SSLWantWriteError, BlockingIOError):
                    n = 0
                except ssl.SSLWantReadError:
                    n, write = 0, False
            if n:
                piece = piece[n:]
                continue
            left = end - time.monotonic()
            if left <= 0:
                raise TimeoutError("the PSP does not take the picture")
            self._wait(write, min(left, 0.5))

    def numbers(self):
        """What Windows knows about this connection, for the log."""
        if os.name != "nt":
            return ""
        import ctypes as ct
        ask = ct.WinDLL("ws2_32").WSAIoctl
        ask.argtypes = (ct.c_size_t, ct.c_uint32, ct.c_void_p, ct.c_uint32,
                        ct.c_void_p, ct.c_uint32, ct.c_void_p, ct.c_void_p,
                        ct.c_void_p)
        out, got = ct.create_string_buffer(88), ct.c_uint32()
        if ask(self.sock.fileno(), 0xD8000027, ct.byref(ct.c_uint32(0)), 4,
               out, 88, ct.byref(got), None, None):        # SIO_TCP_INFO
            return ""
        v = struct.unpack("<IIQB3xIIIIIIIQQIIIIIB3x", out.raw)
        return "tcp %d ms (best %d), may send %d of %d KB, on its way %d, " \
            "again %d KB of %d, quick %d, stalls %d" % (
                v[4] // 1000, v[5] // 1000, v[7] >> 10, v[8] >> 10,
                v[6] >> 10, v[14] >> 10, v[11] >> 10, v[15], v[17])

    def recv(self, seconds):
        """Bytes, b"" at the end of the connection, None for nothing yet."""
        for again in (True, False):
            with self.tls:
                try:
                    return self.sock.recv(4096)
                except (ssl.SSLWantReadError, ssl.SSLWantWriteError,
                        BlockingIOError):
                    pass
                except (ssl.SSLEOFError, ssl.SSLZeroReturnError):
                    return b""
            if again and not self._wait(False, seconds):
                return None
        return None


# --------------------------------------------------------------------------
# Pictures
# --------------------------------------------------------------------------

def beside(name):
    """The module `name` that lies beside this file."""
    if name not in sys.modules:
        spec = importlib.util.spec_from_file_location(
            name, os.path.join(HERE, name + ".py"))
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        try:
            spec.loader.exec_module(module)
        except BaseException:
            del sys.modules[name]
            raise
    return sys.modules[name]


def fit(image):
    """The picture as the PSP shows it: 480x272, in the middle."""
    from PIL import Image
    if image.mode != "RGB":
        image = image.convert("RGB")
    if image.size != (W, H):
        w, h = image.size
        k = min(W / w, H / h)
        size = max(1, round(w * k)), max(1, round(h * k))
        part = image if size == image.size else \
            image.resize(size, Image.Resampling.BILINEAR)
        image = Image.new("RGB", (W, H))
        image.paste(part, ((W - size[0]) // 2, (H - size[1]) // 2))
    return image


def psp_jpeg(image, quality, fine=False):
    """A 480x272 baseline JPEG with the standard tables: the PSP's own
    picture chip decodes no other kind."""
    image = fit(image)
    out = io.BytesIO()
    image.save(out, "JPEG", quality=int(quality), optimize=False,
               progressive=False, subsampling="4:2:2" if fine else "4:2:0")
    return out.getvalue()


class Pace:
    """Measures the Wi-Fi and says how good the next picture may be."""

    def __init__(self, sound=0, fps=FPS):
        self.rate = 230e3                  # bytes a second, measured
        self.sound = sound                 # of them needed for the sound
        self.fps = fps
        self.q = 50.0
        self.out = {}                      # number -> (size, started)
        self.last_got = 0.0
        self.trips = collections.deque(maxlen=500)    # (size, seconds)

    def want(self):
        """How many bytes the next picture may have."""
        return max(3e3, (self.rate * 0.85 - self.sound) / self.fps)

    def sent(self, number, size, start, counted=True):
        self.out[number] = (size, start)
        if not counted:
            return
        self.q *= min(1.15, max(0.8, (self.want() / size) ** 0.45))
        self.q = min(MAX_Q, max(MIN_Q, self.q))

    def got(self, number, now):
        """The PSP has picture `number` (and all before it)."""
        if number not in self.out:
            return
        for n in sorted(self.out, key=lambda n: self.out[n][1]):
            size, start = self.out.pop(n)
            took = now - max(start, self.last_got)
            self.trips.append((size, now - start))
            if took > 0.002 and size > 4000:
                self.rate += (min(size / took, 2.5e6) - self.rate) * 0.2
            self.last_got = now
            if n == number:
                break

    def quality(self, quiet):
        """After a quiet moment the first picture may be a good one."""
        return max(self.q, 66.0) if quiet > 0.6 else self.q


# --------------------------------------------------------------------------
# One live view
# --------------------------------------------------------------------------

_looking = [0, threading.Lock()]


def first_in_line(on):
    """While a PSP looks, Windows serves this program before the ones that
    can wait: pictures and buttons come at once although the computer is
    busy.  None: at the start, because a scheduled task runs behind all
    others, and so would the Chrome it opens."""
    if os.name != "nt":
        return
    import ctypes
    with _looking[1]:
        _looking[0] += {True: 1, False: -1, None: 0}[on]
        kernel = ctypes.WinDLL("kernel32")
        kernel.SetPriorityClass.argtypes = (ctypes.c_void_p, ctypes.c_uint32)
        kernel.SetPriorityClass(ctypes.c_void_p(-1),    # above normal, normal
                                0x8000 if _looking[0] > 0 else 0x20)


WRONG = 10.0                       # s with nothing but failing pictures
AWAY = 300                         # s without a button: nobody was there
PATIENCE = 2.0                     # s: how often the PSP hears that it goes on
UNHEARD = "Plays on another device. TRIANGLE brings it here"
SONG_SAYS = {"moved": "Here it is", "closed": "Spotify is not open there yet",
             "": "Did not work: use the device icon, bottom right"}


class LiveView:
    """Runs until the PSP leaves, the source ends or the Wi-Fi is gone."""

    def __init__(self, pipe, source, sound=None, log=None, may=None):
        self.pipe, self.source, self.sound = pipe, source, sound
        self.may = may or (lambda: True)   # is this device still allowed
        self.locked = None                 # locked(s since the last button):
        #                                    is the PIN needed again
        self.log = log or (lambda text: None)
        self.done = threading.Event()
        self.ended = threading.Event()
        self.tried = False                 # to open the source
        self.why = ""                      # shown on the PSP at the end
        self.err = ""                      # only for the log
        self.room = threading.Condition()
        self.pace = Pace(sound.rate if sound else 0, source.fps)
        self.todo = collections.deque()    # what the PSP's buttons asked for
        self.wake = threading.Condition()
        self.buttons = 0
        self.paused = False                # by TRIANGLE, while it was heard
        self.number = 0
        self.last_out = self.last_in = time.monotonic()
        self.looked = 0.0                  # when the last look began
        self.count = self.bytes = self.heard = 0
        self.heard_at = -99.0
        self.began = time.monotonic()
        self.noted = self.began, 0, 0      # when, pictures and bytes by then
        self.steps = collections.deque(maxlen=500)    # what a picture takes
        self.wrong = None                  # since when no picture succeeds
        self.wrong_told = -99.0
        self.patches = None                # what the PSP has (novid_patch)
        self.takes = False                 # it can put patches together
        self.lost = False                  # ... and lost the thread
        self.held = None                   # the newest picture, for patches
        self.whole, self.whole_at = 0, -9.0    # number and time of the last
        self.patched, self.pieced = 0, False   #   whole one; patches since?
        self.hint = ""                     # shown three times at the start,
        self.touched = self.began          #   and again when somebody who was
        self.back = False                  #   away presses something
        self.notice = ()                   # to an app that shows no picture:
        #                                    the last words, then lines in turn

    def stop(self, why=""):
        self.why = self.why or why
        self.done.set()
        for c in (self.room, self.wake):
            with c:
                c.notify_all()

    # ---- to the PSP ---------------------------------------------------------

    def _picture(self, data, flags=0, counted=True, kind=PICTURE):
        self.number = self.number % 0xFFFF + 1
        with self.room:
            self.pace.sent(self.number, len(data), time.monotonic(), counted)
        self.pipe.send(kind, data, self.number, flags)
        self.last_out = time.monotonic()
        self.count += 1
        self.bytes += len(data)

    def _room(self, seconds):
        """True when the next picture may go out."""
        with self.room:
            if len(self.pace.out) >= WINDOW:
                self.room.wait(seconds)
            return len(self.pace.out) < WINDOW

    def run(self, before=None):
        """In the thread of the connection.  before: the last view of this
        device, which has been told to end."""
        first_in_line(True)
        try:
            self._run(before)
        finally:
            first_in_line(False)

    def _run(self, before):
        threads = [threading.Thread(target=self._guard, args=(job,),
                                    daemon=True)
                   for job in (self._read, self._act, self._tell, self._hear)]
        try:
            threads[0].start()             # so it is noticed when it leaves
            self._open(before)
            for t in threads[1:]:
                t.start()
            self._show()
        except Exception as e:
            self._over(e)
        finally:
            self.stop()
            try:                           # after a goodbye the PSP waits for
                if self.why:               # a button; a line that just ends
                    self.pipe.send(        # it opens again by itself
                        BYE, self.why.encode("ascii", "replace"), seconds=1.5)
            except (OSError, ValueError):
                pass
            self.source.heard = time.monotonic() - self.heard_at < 30
            for thing in (self.sound, self.source if self.tried else None):
                try:
                    if thing is not None:
                        thing.close()
                except Exception:
                    pass
            for t in threads:
                if t.ident:
                    t.join(3)
            self.ended.set()
            took = max(0.1, time.monotonic() - self.began)
            self.log("live end: %.0f s, %d pictures, %.0f KB/s, %d sounds, "
                     "%s" % (took, self.count, self.bytes / took / 1000,
                             self.heard, self.why or self.err or
                             "the PSP left"))

    def _open(self, before):
        """A source can need half a minute when its program starts for the
        first time (Windows looks it through before).  The PSP gives up after
        9 s of silence, so it hears something meanwhile.  When it leaves, the
        source hears that, and stops trying."""
        ready = threading.Event()

        def wait():
            words, due = self.source.slow, time.monotonic() + PATIENCE
            while not ready.wait(max(0.0, min(0.1, due - time.monotonic()))):
                if self.done.is_set():
                    self.source.leave()
                    return
                if time.monotonic() < due:
                    continue
                due += PATIENCE
                try:
                    self.pipe.send(STILL_THERE)
                    if words:
                        self.pipe.send(SAY, words.encode("ascii", "replace"))
                        words = ""
                except (OSError, ValueError):
                    self.stop()            # it left
        t = threading.Thread(target=wait, daemon=True)
        t.start()
        try:
            if before is not None:
                before.ended.wait(6)
            if not self.done.is_set():
                self.tried = True
                self.source.open()
        except Exception:
            if not self.done.is_set():     # else nobody waits for it
                raise
        finally:
            ready.set()
            t.join(3)
        self.last_in = time.monotonic()    # it had nothing to answer so far

    def _over(self, e):
        """The words for the PSP; nothing when it was the PSP that left."""
        self.err = self.err or "%s %s" % (type(e).__name__, str(e)[:60])
        self.stop(str(e) if isinstance(e, Closed) or
                  type(e).__name__ == "RelayError" else "")

    def _guard(self, job):
        try:
            job()
        except Exception as e:
            self._over(e)

    def _look(self, seconds):
        """The source's next picture.  One that goes wrong is left out, the
        PSP keeps the last; when nothing else comes the view begins anew."""
        try:
            image = self.source.picture(seconds)
            self.wrong = None
            return image
        except Exception as e:
            if isinstance(e, Closed) or type(e).__name__ == "RelayError":
                raise
            now = time.monotonic()
            self.wrong = self.wrong or now
            if now - self.wrong_told > 60:
                self.wrong_told, at = now, e.__traceback__
                while at.tb_next is not None:
                    at = at.tb_next
                self.log("a picture went wrong: %s %s (%s, line %d)" % (
                    type(e).__name__, str(e)[:80], os.path.basename(
                        at.tb_frame.f_code.co_filename), at.tb_lineno))
            if now - self.wrong > WRONG:
                raise
            self.done.wait(0.1)
            return None

    def _show(self):
        held, held_q, held_at = None, 0, 0.0
        while not self.done.is_set():
            if time.monotonic() - self.last_in > 20:
                self.err = "nothing from the PSP for 20 s"
                return                     # it says something every 5 s
            began = time.monotonic()
            if not self._room(0.2):
                continue
            free = time.monotonic()
            wait = self.looked + 1 / self.source.top - free
            if wait > 0:                   # from look to look: what a
                time.sleep(wait)           # picture takes is not on top
            self.looked = time.monotonic()
            if self.takes and self.patches is None:
                self.patches = beside("novid_patch").Patches()
                if held is not None:       # they go on from what it has
                    self.held = fit(held)
                    self.patches.whole(self.held, held_q)
            if self.patches is not None:
                poor = self.patches.poor() and not self.pace.out
                image = self._look(0.03 if poor else 0.1)
                now = time.monotonic()
                ready = self._change(image, now)
                if ready:
                    self.steps.append((free - began, now - free, ready - now,
                                       time.monotonic() - ready))
                elif now - self.last_out > 2:
                    self.pipe.send(STILL_THERE)
                    self.last_out = now
                continue
            image = self._look(0.1)
            now = time.monotonic()
            if image is not None:
                held, held_at = image, now
                held_q = self.pace.quality(now - self.last_out)
                data = psp_jpeg(image, held_q)
                ready = time.monotonic()
                self._picture(data)
                self.steps.append((free - began, now - free, ready - now,
                                   time.monotonic() - ready))
            elif held is not None and held_q < STILL_Q and \
                    now - held_at > STILL_AFTER and not self.pace.out:
                held_q = STILL_Q           # nothing moves: once more, sharp
                self._picture(psp_jpeg(held, STILL_Q, True), 1, False)
            elif now - self.last_out > 2:
                self.pipe.send(STILL_THERE)
                self.last_out = now

    def take_patches(self):
        """The PSP can put patches together: from now on only what changed
        goes out, and more often."""
        if not self.takes:
            self.source.exact()
            self.pace.fps = self.source.fps
            self.takes = True

    def _change(self, image, now):
        """What brings the PSP's picture up to date goes out.  When it was
        ready, None when there was nothing to send."""
        p = self.patches
        if self.lost:
            self.lost = False
            p.lost()
        fresh = image is not None
        if fresh:
            self.held = fit(image)
        if self.held is None:
            return None
        want, data = self.pace.want(), b""
        if p.has is None:                  # not again and again
            data = None if now - self.whole_at > 0.25 else b""
        elif fresh:
            data = p.pack(self.held, want, self.number)
        q = 0
        if data == b"" and p.has is not None and not self.pace.out:
            data = p.finer(want, self.number)     # nothing moves: better
            if not data and self.pieced and now - self.last_out > REST:
                data, q = None, REST_Q     # and one from a single piece: a
        if data == b"":                    # chip may mix the colours where
            return None                    # blocks meet
        if data is not None:
            ready = time.monotonic()
            self._picture(data, 0, False, PATCH)
            self.patched, self.pieced = self.patched + 1, True
            return ready
        q = q or p.quality(want * 1.5)
        data = psp_jpeg(self.held, q)
        ready = time.monotonic()
        p.whole(self.held, q, len(data))
        self._picture(data, 0, False)
        self.whole, self.whole_at, self.pieced = self.number, ready, False
        return ready

    def _inside(self):
        """Where the time of a picture goes, for the log."""
        trips, steps = list(self.pace.trips), list(self.steps)
        self.pace.trips.clear()
        self.steps.clear()
        if len(trips) < 5 or len(steps) < 5:
            return
        def mid(k):
            return sorted(row[k] for row in steps)[len(steps) // 2] * 1000
        sizes = [t[0] / 1024 for t in trips]
        times = sorted(t[1] * 1000 for t in trips)
        mx, my = sum(sizes) / len(sizes), sum(times) / len(times)
        slope = sum((t[0] / 1024 - mx) * (t[1] * 1000 - my) for t in trips) / (
            sum((x - mx) ** 2 for x in sizes) or 1)
        self.log("inside: a picture has %.1f KB and is back after %.0f ms "
                 "(%.0f ... %.0f; %.1f more for each KB); room %.0f, look "
                 "%.0f, pack %.0f, send %.0f ms; %s" % (
                     mx, times[len(times) // 2], times[len(times) // 10],
                     times[len(times) * 9 // 10], slope, mid(0), mid(1),
                     mid(2), mid(3), self.pipe.numbers()) + (
                         "" if self.patches is None else
                         "; %d patches of %d, the last: %d new, %d moved" % (
                             self.patched, self.count, self.patches.new,
                             self.patches.moved)))

    def tell(self, text):
        """A line on the PSP's picture, from another part of the server."""
        try:
            self.pipe.send(SAY, text.encode("ascii", "replace")[:200])
        except (OSError, ValueError):
            pass

    def _tell(self):
        shown, told, told_at = None, 0, 0.0
        hints = [3, 8, 13]
        unheard, elsewhere = None, [6, 25, 60, 120]
        again = 0.0                        # what the source has to say
        while not self.done.is_set():
            now = time.monotonic()
            if not self.count:
                told_at = now + 2.0        # nothing sent yet: no verdict
            if self.notice and now - told_at > 3.0:
                if now - self.heard_at > 10:     # nothing to hear, either
                    raise Closed(self.notice[0])       # that text stays there
                told_at = now
                self.pipe.send(SAY, self.notice[1 + told % (
                    len(self.notice) - 1)].encode("ascii", "replace"))
                told += 1
            if self.back:
                self.back = False
                hints = [now - self.began + more for more in (0, 5, 10)]
            if self.hint and hints and self.count and \
                    now - self.began > hints[0]:
                hints.pop(0)
                self.pipe.send(SAY, self.hint.encode("ascii", "replace"))
            if self.sound is None or now - self.heard_at < 3 or \
                    not self.source.plays():
                unheard = None
            elif unheard is None:
                unheard = now
            elif elsewhere and now - unheard > elsewhere[0]:
                self.pipe.send(SAY, UNHEARD.encode())
                if len(elsewhere) == 4:
                    self.log("a song runs, but no sound comes from this "
                             "computer: it plays on another device")
                elsewhere.pop(0)
            line = self.source.says()
            if line and now >= again:
                self.pipe.send(SAY, line.encode("ascii", "replace"))
            if not line or now >= again:
                again = now + 8 if line else 0.0
            if not self.may():
                raise Closed("The Toughbook took this PSP off its list")
            if self.locked is not None and self.locked(now - self.touched):
                raise Closed("The PIN is needed again. Press X")
            text = "\n".join("%s=%s" % kv
                             for kv in self.source.state().items())
            if text != shown:
                shown = text
                self.pipe.send(STATE, text.encode("ascii", "replace"))
            self.done.wait(0.35)

    def _hear(self):
        if self.sound is None:
            return
        for block in self.sound.blocks():
            if self.done.is_set():
                return
            self.pipe.send(SOUND, block)
            self.heard += 1
            self.heard_at = time.monotonic()

    # ---- from the PSP -------------------------------------------------------

    def _read(self):
        data = b""
        while not self.done.is_set():
            more = self.pipe.recv(0.5)
            if more is None:
                continue
            if not more:
                self.stop()
                return
            self.last_in = time.monotonic()
            data += more
            while len(data) >= REC.size:
                kind, flags, number, size = REC.unpack_from(data)
                if size > MAX_IN:
                    raise ValueError("record too large")
                if len(data) < REC.size + size:
                    break
                body = data[REC.size:REC.size + size]
                data = data[REC.size + size:]
                if kind == GOT:
                    with self.room:
                        self.pace.got(number, time.monotonic())
                        if flags & 1 and \
                                (number - self.whole) % 0xFFFF < 0x7FFF:
                            self.lost = True       # a whole one, please
                        self.room.notify_all()
                else:
                    self._note(kind, flags, body)

    def _note(self, kind, flags, body):
        """Queue it; pointer moves and wheel turns that wait are joined.
        Where a button went down or up is never lost."""
        if kind in (POINT, SCROLL, KEY, TEXT):
            now = time.monotonic()
            self.back = self.back or now - self.touched > AWAY
            self.touched = now
        with self.wake:
            last = self.todo[-1] if self.todo else (0, 0, b"")
            if kind == POINT and len(body) == 5:
                flags = body[4] == self.buttons        # only a move
                self.buttons = body[4]
                if last[0] == POINT and flags and last[1]:
                    self.todo.pop()
            elif kind == SCROLL == last[0] and len(body) == 4:
                a, b = struct.unpack("<hh", body)
                c, d = struct.unpack("<hh", last[2])
                body = struct.pack("<hh", max(-9999, min(9999, a + c)),
                                   max(-9999, min(9999, b + d)))
                self.todo.pop()
            if len(self.todo) < 200:
                self.todo.append((kind, flags, body))
            self.wake.notify()

    def _act(self):
        while not self.done.is_set():
            with self.wake:
                if not self.todo:
                    self.wake.wait(0.5)
                if not self.todo:
                    continue
                kind, flags, body = self.todo.popleft()
            try:
                said = self._take(kind, flags, body)
                if said:
                    self.pipe.send(SAY, said.encode("ascii", "replace")[:200])
            except Closed:
                raise
            except Exception as e:         # one bad click never ends the view
                text = str(e) if type(e).__name__ == "RelayError" else \
                    "that did not work"
                self.pipe.send(SAY, text.encode("ascii", "replace")[:200],
                               0, 1)

    def _song(self, how):
        """TRIANGLE: pause, or go on.  But a song that is not to be heard,
        because it plays on another device, comes to this one first."""
        s = self.source
        if time.monotonic() - self.heard_at < 3:
            self.paused = True             # it sounds here, so it is here
            return s.key("PlayPause", how)
        if self.paused:
            self.paused = False
            return s.key("PlayPause", how)
        word = s.fetch_song(lambda: self.pipe.send(
            SAY, b"Bringing the song here ..."))
        if word is None or word == "already":
            return s.key("PlayPause", how)
        self.log("the song to this computer: %s" % (word or "no answer"))
        if word == "moved":
            time.sleep(0.8)
            if not s.plays():              # it was paused there
                s.key("PlayPause", 2)
        return SONG_SAYS.get(word, SONG_SAYS[""])

    def _take(self, kind, flags, body):
        s = self.source
        if kind == POINT and len(body) == 5:
            x, y, buttons = struct.unpack("<hhB", body)
            return s.point(x / 16.0, y / 16.0, buttons)
        if kind == SCROLL and len(body) == 4:
            return s.scroll(*struct.unpack("<hh", body))
        if kind == KEY and body == b"PlayPause" and flags and \
                self.sound is not None:
            return self._song(flags)
        if kind == KEY and body:
            return s.key(body.decode("ascii", "ignore"), flags)
        if kind == TEXT and body:
            return s.text(body.decode("utf-8", "ignore"))
        if kind == DO and body:
            if body.startswith(b"note "):      # how well it runs on the PSP
                now, last = time.monotonic(), self.noted
                self.noted = now, self.count, self.bytes
                took = max(0.5, now - last[0])
                self._inside()
                return self.log("live view on the PSP: %s | sent %.1f a "
                                "second, %.0f KB/s of %.0f, quality %.0f" % (
                                    "".join(chr(c) for c in body[5:245]
                                            if 31 < c < 127),
                                    (self.count - last[1]) / took,
                                    (self.bytes - last[2]) / took / 1000,
                                    self.pace.rate / 1000, self.pace.q))
            if body == b"patch 1":
                return self.take_patches()
            return s.do(body.decode("utf-8", "ignore"))


class Source:
    """What a live view shows.  Every method may be left out."""
    fps, top = FPS, TOP_FPS            # pictures a second: aim and limit
    heard = False                      # at the end: its sound reached the PSP
    slow = ""                          # what to say when open() takes long

    def open(self):
        pass

    def leave(self):
        """While open() runs, from another thread: nobody waits for it any
        more.  close() comes in any case."""

    def close(self):
        pass

    def exact(self):
        """The PSP takes only what changed: more pictures a second then, and
        nothing in them may differ that did not change."""
        self.fps = self.top = PATCH_FPS

    def picture(self, seconds):
        """The newest picture as a Pillow image, None when nothing changed."""
        time.sleep(seconds)

    def state(self):
        return {}

    def plays(self):
        """The song that should be heard now, "" when none runs."""
        return ""

    def says(self):
        """A line for the PSP as long as something is the matter."""
        return ""

    def point(self, x, y, buttons):
        pass

    def scroll(self, dx, dy):
        pass

    def key(self, name, how):
        """how: 1 down, 0 up, 2 pressed and let go"""

    def fetch_song(self, begins):
        """A song that plays on another device: to this one.  A word how it
        went; None when this source has no such thing."""

    def text(self, text):
        pass

    def do(self, command):
        pass


# --------------------------------------------------------------------------
# The web: the relay's own Chrome (relay.WebBrowser)
# --------------------------------------------------------------------------

LOOK_JS = """(()=>{let e=document.activeElement;
while(e&&e.shadowRoot&&e.shadowRoot.activeElement)e=e.shadowRoot.activeElement;
let t=0;const no='button checkbox radio submit reset range color file image hidden';
if(e){if(e.tagName==='INPUT'){if(!no.split(' ').includes(e.type))
t=e.type==='password'?2:e.type==='search'||/search|go/.test(e.enterKeyHint)||
/^(q|s|query|search.*|keywords?)$/i.test(e.name||e.id)||
/searchbox|combobox/.test(e.getAttribute('role')||'')||
e.closest('[role=search]')?3:1}
else if(e.isContentEditable||e.tagName==='TEXTAREA')
t=/^(q|query|search)$/i.test(e.name||'')||e.closest('[role=search]')?3:1}
let v=[...document.querySelectorAll('video')].filter(x=>(x.readyState>1||
x.seeking||x.currentTime>0)&&x.clientWidth>60).sort((a,b)=>b.clientWidth*b.clientHeight-
a.clientWidth*a.clientHeight)[0];
const L=location;                          // YouTube starts silent: once per film, sound on
if(v&&v.muted&&!v.paused&&/(^|\\.)youtube\\.com$/.test(L.hostname)&&
/^\\/(watch|shorts|live)/.test(L.pathname)&&window.__novidHeard!==L.href){
window.__novidHeard=L.href;v.muted=false;v.volume=v.volume||1}
return [t,v?(v.paused?1:2):0,v?Math.floor(v.currentTime):0,
v&&isFinite(v.duration)?Math.floor(v.duration):0,
document.fullscreenElement||window.__novidFit?1:0]})()"""

# The largest video, game or player fills the PSP's screen, or goes back.
FIT_JS = """(async()=>{const W=window,D=document;
if(W.__novidFit){W.__novidFit();return 'off'}
if(D.fullscreenElement){await D.exitFullscreen();return 'off'}
const area=e=>{const r=e.getBoundingClientRect(),s=getComputedStyle(e),
a=r.width*r.height;return a<6000||s.visibility==='hidden'||s.opacity==='0'?0:
a*(e.readyState>1||e.currentTime>0?20:1)*(s.pointerEvents==='none'?.01:1)};    // a film beats decoration
const e=[...D.querySelectorAll('video,canvas,iframe,embed,object,ruffle-player')]
.sort((a,b)=>area(b)-area(a))[0];if(!e||!area(e))return 'none';
if(e.play){e.muted=false;if(e.paused){const q=e.play();q&&q.catch(()=>{})}}
try{await Promise.race([(e.requestFullscreen||e.webkitRequestFullscreen).call(e),
new Promise((a,b)=>setTimeout(b,700))])}catch(x){}
if(D.fullscreenElement)return 'on';
const old=e.getAttribute('style'),root=D.documentElement.style.overflow;
const up=[];for(let p=e.parentElement;p;p=p.parentElement){up.push([p,
p.getAttribute('style')]);p.style.setProperty('transform','none','important');
p.style.setProperty('filter','none','important');
p.style.setProperty('contain','none','important');
p.style.setProperty('z-index','2147483646','important')}
e.style.cssText+=';position:fixed!important;left:0!important;top:0!important;'+
'width:100vw!important;height:100vh!important;max-width:none!important;'+
'max-height:none!important;margin:0!important;z-index:2147483647!important;'+
'object-fit:contain!important;background:#000!important';
D.documentElement.style.overflow='hidden';
W.__novidFit=()=>{const put=(n,v)=>v===null?n.removeAttribute('style'):
n.setAttribute('style',v);put(e,old);up.forEach(([n,v])=>put(n,v));
D.documentElement.style.overflow=root;W.__novidFit=null};
W.dispatchEvent(new Event('resize'));return 'on'})()"""

CLEAR_JS = """(()=>{let e=document.activeElement;
while(e&&e.shadowRoot&&e.shadowRoot.activeElement)e=e.shadowRoot.activeElement;
if(!e)return 'none';if(e.select){e.select();return 'ok'}
if(e.isContentEditable){getSelection().selectAllChildren(e);return 'ok'}
return 'none'})()"""

VIDEO_JS = """((what)=>{const v=[...document.querySelectorAll('video,audio')]
.sort((a,b)=>b.clientWidth*b.clientHeight-a.clientWidth*a.clientHeight)[0];
if(!v)return 'none';if(what===0){if(v.paused){v.muted=false;v.volume=v.volume||1;v.play()}
else if(v.muted)v.muted=false;else v.pause();return 'ok'}
v.currentTime=Math.max(0,v.currentTime+what);return 'ok'})(%d)"""

WEB_CODES = {"Space": (" ", "Space", 32, " "),
             "Enter": ("Enter", "Enter", 13, "\r"),
             "Shift": ("Shift", "ShiftLeft", 16, ""),
             "Control": ("Control", "ControlLeft", 17, ""),
             "Alt": ("Alt", "AltLeft", 18, ""),
             "Escape": ("Escape", "Escape", 27, ""),
             "Tab": ("Tab", "Tab", 9, ""),
             "Backspace": ("Backspace", "Backspace", 8, ""),
             "Delete": ("Delete", "Delete", 46, ""),
             "PageUp": ("PageUp", "PageUp", 33, ""),
             "PageDown": ("PageDown", "PageDown", 34, ""),
             "End": ("End", "End", 35, ""), "Home": ("Home", "Home", 36, ""),
             "Left": ("ArrowLeft", "ArrowLeft", 37, ""),
             "Up": ("ArrowUp", "ArrowUp", 38, ""),
             "Right": ("ArrowRight", "ArrowRight", 39, ""),
             "Down": ("ArrowDown", "ArrowDown", 40, "")}
WEB_CODES.update({c: (c, "Key" + c.upper(), ord(c.upper()), c)
                  for c in "abcdefghijklmnopqrstuvwxyz"})
WEB_CODES.update({c: (c, "Digit" + c, ord(c), c) for c in "0123456789"})


class WebSource(Source):
    """A page in the relay's Chrome: picture, touch or mouse, keys."""

    def __init__(self, web, start=""):
        self.web, self.start = web, start
        self.seq = -1
        self.down = 0
        self.at = (240.0, 136.0)
        self.held = {}
        self.fields = 0                    # counts taps into a text field
        self.field = 0
        self.look = [0, 0, 0, 0, 0]
        self.look_at = 0.0
        self.lossless = self.opened = False

    def open(self):
        self.opened = True
        if self.lossless:
            self.web.live_exact(True)
        self.web.live(True)
        self.web.ensure()
        if self.start:
            self.do("open " + self.start)

    def exact(self):
        """A JPEG of a page that moved up differs everywhere, a PNG does
        not."""
        super().exact()
        if not self.lossless:
            self.lossless = True
            if self.opened:
                self.web.live_exact(True)

    def close(self):
        for name in list(self.held):
            self.key(name, 0)
        if self.lossless:
            self.web.live_exact(False)
        self.web.live(False)

    def picture(self, seconds):
        from PIL import Image
        got = self.web.live_frame(self.seq, seconds)
        if got is None:
            return None
        data, self.seq = got
        try:
            image = Image.open(io.BytesIO(data))
            image.load()
        except (OSError, ValueError):
            return None
        return image

    def state(self):
        self.web.ensure()                  # after a crash: where it was
        url, title, mode = self.web.live_info()
        now = time.monotonic()
        if now >= self.look_at:
            self.look_at = now + 1.0
            got = self.web.live_eval(LOOK_JS)
            if isinstance(got, list) and len(got) == 5:
                self.look = [           # the page itself can write in there
                    int(v) if isinstance(v, (int, float)) and
                    0 <= v < 1e6 else 0 for v in got]
        return {"kind": "web", "url": url, "title": title, "mode": mode,
                "field": "%d:%d" % (self.fields, self.field),
                "video": self.look[1], "at": self.look[2],
                "len": self.look[3], "fit": self.look[4],
                "got": self.web.live_got()}

    def point(self, x, y, buttons):
        w = self.web
        cdp, tid, sid = w._page()
        cx, cy = w._css(x - 0.5, y - 0.5)
        was, self.down, self.at = self.down, buttons, (x, y)
        w.point = (tid, cx, cy)
        if was != buttons:
            w.pressed()
        if w.mode == "mobile":
            kind = "touchMove" if was & buttons & 1 else \
                "touchStart" if buttons & 1 else "touchEnd" if was & 1 else ""
            if kind:
                w._send(cdp, sid, "Input.dispatchTouchEvent", {
                    "type": kind, "touchPoints": [] if kind == "touchEnd" else
                    [{"x": cx, "y": cy, "radiusX": 1, "radiusY": 1,
                      "force": 1, "id": 0}]})
        else:
            ev = {"x": cx, "y": cy, "buttons": buttons & 3}
            w._send(cdp, sid, "Input.dispatchMouseEvent",
                    dict(ev, type="mouseMoved", button="none"))
            for bit, name in ((1, "left"), (2, "right")):
                if (was ^ buttons) & bit:
                    w._send(cdp, sid, "Input.dispatchMouseEvent", dict(
                        ev, type="mousePressed" if buttons & bit else
                        "mouseReleased", button=name, clickCount=1))
        if was & 1 and not buttons & 1:    # let go: a text field to type in?
            time.sleep(0.12)
            got = w.live_eval(LOOK_JS)
            if isinstance(got, list) and got and got[0]:
                self.fields += 1
                self.field = int(got[0])

    def scroll(self, dx, dy):
        w = self.web
        cdp, tid, sid = w._page()
        cx, cy = w._css(*self.at)
        with w.cond:
            k = w.device[1] / float(w.frame_size[1] or H)
        w._send(cdp, sid, "Input.dispatchMouseEvent", {
            "type": "mouseWheel", "x": cx, "y": cy, "deltaX": dx * k,
            "deltaY": dy * k})

    def key(self, name, how):
        w = self.web
        got = WEB_CODES.get(name)
        if got is None:
            return
        cdp, tid, sid = w._page()
        if how:
            w.pressed()
        key, code, vk, text = got
        ev = {"key": key, "code": code, "windowsVirtualKeyCode": vk,
              "nativeVirtualKeyCode": vk}
        if how:
            down = dict(ev, type="keyDown" if text else "rawKeyDown",
                        autoRepeat=name in self.held)
            if text:
                down.update(text=text, unmodifiedText=text)
            w._send(cdp, sid, "Input.dispatchKeyEvent", down)
            if how == 1:
                self.held[name] = True
        if how != 1:
            w._send(cdp, sid, "Input.dispatchKeyEvent", dict(ev, type="keyUp"))
            self.held.pop(name, None)

    def text(self, text):
        self.web.type_text(text)

    def do(self, command):
        word, _, rest = command.partition(" ")
        w = self.web
        if word == "open":
            w.open(rest)
        elif word in ("back", "forward"):
            w.history(-1 if word == "back" else 1)
        elif word == "reload":
            w.reload()
        elif word == "mode":
            w.set_mode(rest)
        elif word == "say":                # spoken words: into the text
            got = w.live_eval(LOOK_JS)     # field, else they are looked up
            kind = int(got[0] or 0) if isinstance(got, list) and got else 0
            if kind == 2:
                return "A password has to be typed"
            if not kind:
                w.open(rest)
            else:
                w.type_text(rest)
                if kind == 3:
                    self.key("Enter", 2)
        elif word == "clear":              # empties the text field
            if w.live_eval(CLEAR_JS) == "ok":
                self.key("Backspace", 2)
        elif word == "fit":
            if w.live_eval(FIT_JS, True) == "none":
                return "Nothing on this page to enlarge"
            self.look_at = 0
        elif word in ("play", "seek"):
            by = int(float(rest or 0)) if word == "seek" else 0
            if w.live_eval(VIDEO_JS % by, True) == "none":
                return "No video on this page"
            self.look_at = 0


# --------------------------------------------------------------------------
# The Toughbook's own screen, mouse and keys
# --------------------------------------------------------------------------

VK = {"Up": 0x26, "Down": 0x28, "Left": 0x25, "Right": 0x27, "Enter": 0x0D,
      "Escape": 0x1B, "Tab": 0x09, "Space": 0x20, "Backspace": 0x08,
      "Delete": 0x2E, "PageUp": 0x21, "PageDown": 0x22, "Home": 0x24,
      "End": 0x23, "Shift": 0x10, "Control": 0x11, "Alt": 0x12, "Win": 0x5B,
      "PlayPause": 0xB3, "NextTrack": 0xB0, "PrevTrack": 0xB1,
      "VolumeUp": 0xAF, "VolumeDown": 0xAE, "Mute": 0xAD}
VK.update({"F%d" % i: 0x6F + i for i in range(1, 13)})
VK.update({c: ord(c.upper()) for c in "abcdefghijklmnopqrstuvwxyz0123456789"})
FAR_KEYS = {0x21, 0x22, 0x23, 0x24, 0x25, 0x26, 0x27, 0x28, 0x2E, 0x5B,
            0xAD, 0xAE, 0xAF, 0xB0, 0xB1, 0xB3}    # "extended" keys


def on_screen(box, size):
    """What of a box (as from relay.screen_box) is on a screen of this size:
    (that box, its place in the PSP's picture).  A window can stand half
    beside the screen, or wholly: (None, None) then."""
    left, top, vw, vh, dw, dh = box
    x, y = (W - dw) // 2, (H - dh) // 2
    a, b = max(left, 0), max(top, 0)
    w, h = min(left + vw, size[0]) - a, min(top + vh, size[1]) - b
    if a == left and b == top and w > vw - 0.01 and h > vh - 0.01:
        return box, (x, y)
    if w < 2 or h < 2:
        return None, None
    return (a, b, w, h, max(1, round(w * dw / vw)), max(1, round(
        h * dh / vh))), (x + round((a - left) * dw / vw),
                         y + round((b - top) * dh / vh))


class Desk:
    """Windows' screen and SendInput.  The graphics chip hands the screen
    over (novid_screen.py); without it GDI does, ten times slower."""

    def __init__(self):
        import ctypes
        from ctypes import wintypes as wt
        self.ct = ct = ctypes

        class MouseIn(ct.Structure):
            _fields_ = [("dx", wt.LONG), ("dy", wt.LONG),
                        ("data", wt.DWORD), ("flags", wt.DWORD),
                        ("time", wt.DWORD), ("extra", ct.c_size_t)]

        class KeyIn(ct.Structure):
            _fields_ = [("vk", wt.WORD), ("scan", wt.WORD),
                        ("flags", wt.DWORD), ("time", wt.DWORD),
                        ("extra", ct.c_size_t)]

        class Either(ct.Union):
            _fields_ = [("mouse", MouseIn), ("key", KeyIn)]

        class Input(ct.Structure):
            _anonymous_ = ("either",)
            _fields_ = [("type", wt.DWORD), ("either", Either)]

        class Header(ct.Structure):
            _fields_ = [("size", wt.DWORD), ("w", wt.LONG), ("h", wt.LONG),
                        ("planes", wt.WORD), ("bits", wt.WORD),
                        ("compression", wt.DWORD), ("image", wt.DWORD),
                        ("xppm", wt.LONG), ("yppm", wt.LONG),
                        ("used", wt.DWORD), ("important", wt.DWORD)]

        class Cursor(ct.Structure):
            _fields_ = [("size", wt.DWORD), ("flags", wt.DWORD),
                        ("cursor", wt.HANDLE), ("pos", wt.POINT)]

        self.Input, self.Cursor = Input, Cursor
        self.user = user = ct.WinDLL("user32", use_last_error=True)
        self.gdi = gdi = ct.WinDLL("gdi32", use_last_error=True)
        ptr, i = ct.c_void_p, ct.c_int
        self.kernel = ct.WinDLL("kernel32")
        for dll, name, result, args in (
                (self.kernel, "SetThreadExecutionState", wt.DWORD,
                 (wt.DWORD,)),
                (user, "SetThreadDpiAwarenessContext", ptr, (ptr,)),
                (user, "GetSystemMetrics", i, (i,)),
                (user, "GetDC", wt.HDC, (wt.HWND,)),
                (user, "ReleaseDC", i, (wt.HWND, wt.HDC)),
                (user, "GetCursorInfo", wt.BOOL, (ptr,)),
                (user, "SendInput", wt.UINT, (wt.UINT, ptr, i)),
                (user, "MapVirtualKeyW", wt.UINT, (wt.UINT, wt.UINT)),
                (gdi, "CreateCompatibleDC", wt.HDC, (wt.HDC,)),
                (gdi, "CreateDIBSection", wt.HBITMAP,
                 (wt.HDC, ptr, wt.UINT, ct.POINTER(ptr), wt.HANDLE,
                  wt.DWORD)),
                (gdi, "SelectObject", wt.HGDIOBJ, (wt.HDC, wt.HGDIOBJ)),
                (gdi, "SetStretchBltMode", i, (wt.HDC, i)),
                (gdi, "SetBrushOrgEx", wt.BOOL, (wt.HDC, i, i, ptr)),
                (gdi, "StretchBlt", wt.BOOL,
                 (wt.HDC, i, i, i, i, wt.HDC, i, i, i, i, wt.DWORD)),
                (gdi, "PatBlt", wt.BOOL, (wt.HDC, i, i, i, i, wt.DWORD)),
                (gdi, "GdiFlush", wt.BOOL, ()),
                (gdi, "DeleteObject", wt.BOOL, (wt.HGDIOBJ,)),
                (gdi, "DeleteDC", wt.BOOL, (wt.HDC,))):
            fn = getattr(dll, name)
            fn.restype, fn.argtypes = result, args
        head = Header(ct.sizeof(Header), W, -H, 1, 32, 0, 0, 0, 0, 0, 0)
        self.bits = ptr()
        self.dc = gdi.CreateCompatibleDC(None)
        self.bmp = gdi.CreateDIBSection(self.dc, ct.byref(head), 0,
                                        ct.byref(self.bits), None, 0)
        if not self.dc or not self.bmp:
            raise OSError("no memory picture")
        self.old = gdi.SelectObject(self.dc, self.bmp)
        gdi.SetStretchBltMode(self.dc, 4)          # HALFTONE: small text stays
        gdi.SetBrushOrgEx(self.dc, 0, 0, None)
        self.chip, self.chip_at = None, 0.0        # when to ask for it again
        self.had = None                            # the part it gave last

    def close(self):
        if self.chip is not None:
            self.chip.close()
            self.chip = None
        if self.dc:
            self.gdi.SelectObject(self.dc, self.old)
            self.gdi.DeleteObject(self.bmp)
            self.gdi.DeleteDC(self.dc)
            self.dc = None

    def awake(self, on):
        """The display stays on while the PSP looks at it."""
        self.kernel.SetThreadExecutionState(0x80000002 if on else 0x80000000)

    def size(self):
        self.user.SetThreadDpiAwarenessContext(-4)
        return (self.user.GetSystemMetrics(0) or 1,
                self.user.GetSystemMetrics(1) or 1)

    def look(self, box, seconds):
        """This part of the screen (box as from relay.screen_box) as a new
        480x272 picture, black where the screen ends; None when nothing
        changed for so long.  OSError while Windows shows its sign-in screen
        or changes the mode."""
        from PIL import Image
        if self.chip is None and time.monotonic() >= self.chip_at:
            self.chip_at = time.monotonic() + 10
            self.had = None
            self.size()
            try:
                self.chip = beside("novid_screen").ChipScreen()
            except (OSError, AttributeError, ImportError, ValueError):
                pass                       # the old way until then
        if self.chip is None:
            return self.grab(box)
        try:
            new = self.chip.wait(seconds if box == self.had else 0)
            if not self.chip.full or not new and box == self.had:
                return None
            cut, at = on_screen(box, self.chip.size)
            if cut is not None:
                part, area = self.chip.part(cut)
        except OSError:
            self.chip.close()
            self.chip, self.chip_at = None, time.monotonic() + 0.3
            raise
        self.had = box
        image = Image.new("RGB", (W, H))
        if cut is not None:
            way = Image.Resampling.BILINEAR if box[2] > 4 * box[4] else \
                Image.Resampling.BICUBIC   # sharper where text can be read
            image.paste(part.resize(cut[4:], way, box=area), at)
        return image

    def grab(self, box):
        """The same by GDI, whether it changed or not."""
        from PIL import Image
        left, top, vw, vh, dw, dh = box
        self.size()
        screen = self.user.GetDC(None)
        if not screen:
            raise OSError("no screen")
        try:
            self.gdi.PatBlt(self.dc, 0, 0, W, H, 0x42)            # black
            ok = self.gdi.StretchBlt(
                self.dc, (W - dw) // 2, (H - dh) // 2, dw, dh, screen,
                int(left), int(top), int(round(vw)), int(round(vh)),
                0x00CC0020)
            self.gdi.GdiFlush()
        finally:
            self.user.ReleaseDC(None, screen)
        if not ok:
            raise OSError("no screen picture")
        raw = self.ct.string_at(self.bits, W * H * 4)
        return Image.frombuffer("RGB", (W, H), raw, "raw", "BGRX", W * 4, 1)

    def pointer(self):
        w, h = self.size()
        info = self.Cursor(size=self.ct.sizeof(self.Cursor))
        if not self.user.GetCursorInfo(self.ct.byref(info)):
            return None
        return info.pos.x / w, info.pos.y / h

    def _send(self, *events):
        n = len(events)
        row = (self.Input * n)(*events)
        if self.user.SendInput(n, row, self.ct.sizeof(self.Input)) != n:
            raise Closed("Windows does not let the PSP click here")

    def mouse(self, fx, fy, flags=0, data=0):
        """To this place (fractions of the screen), with button flags."""
        e = self.Input(type=0)
        e.mouse.dx = int(min(max(fx, 0), 1) * 65535)
        e.mouse.dy = int(min(max(fy, 0), 1) * 65535)
        e.mouse.data = data & 0xFFFFFFFF
        e.mouse.flags = 0x8001 | flags             # absolute, move
        self._send(e)

    def key(self, vk, down):
        e = self.Input(type=1)
        e.key.vk = vk
        e.key.scan = self.user.MapVirtualKeyW(vk, 0)
        e.key.flags = (0 if down else 2) | (1 if vk in FAR_KEYS else 0)
        self._send(e)

    def type(self, text):
        events = []
        for unit in struct.iter_unpack("<H", text.encode("utf-16-le")):
            if unit[0] in (10, 13):
                for d in (True, False):
                    e = self.Input(type=1)
                    e.key.vk, e.key.flags = 0x0D, 0 if d else 2
                    events.append(e)
                continue
            for flags in (4, 6):                   # unicode down, up
                e = self.Input(type=1)
                e.key.scan, e.key.flags = unit[0], flags
                events.append(e)
        for at in range(0, len(events), 40):
            self._send(*events[at:at + 40])


_stage = []


PUT_AWAY = "put away"                      # as in novid_song


def song_stage():
    """Spotify's window, made ready for the PSP (novid_song.py); None on a
    computer without Windows."""
    if not _stage:
        try:
            _stage.append(beside("novid_song").Stage(
                os.path.join(HERE, "novid_song.place"))
                if os.name == "nt" else None)
        except (OSError, AttributeError):
            _stage.append(None)
    return _stage[0]


def song_command():
    own = os.path.join(os.path.dirname(HERE), "silence-full", "python",
                       "python.exe")
    return [own if os.path.isfile(own) else sys.executable, "-I",
            os.path.join(HERE, "novid_song.py"), "here"]


startfile = getattr(os, "startfile", None)     # only Windows has it


class DeskSource(Source):
    """The whole Toughbook, or one window of it: look, click, scroll, type.
    Spotify's window fills the PSP from left to right; what does not fit in
    comes when the arrow touches the upper or the lower edge."""
    fps, top = DESK_FPS, DESK_TOP
    paused = -99.0                     # when the end of a view paused a song
    starter = None                     # asks Windows to start Spotify

    def __init__(self, share, box, app="", desk=None):
        self.share, self.box_of = share, box       # relay.ScreenShare
        self.app, self.desk = app, desk
        self.x, self.y, self.z = 500.0, 500.0, 1.0
        self.down = 0
        self.at = (240.0, 136.0)
        self.put = None                    # where the PSP left the mouse
        self.last = self.clean = self.clean_box = self.arrow = None
        self.last_at = self.moved = 0.0    # last looked, last change or touch
        self.asked = self.blind = 0.0      # last allowed, blind since
        self.hide = ""
        self.held = set()
        self.resume = 0.0                  # that song goes on again
        self.stage = None                  # Spotify's window, if it can be
        self.slid, self.slide = 1.0, 1.0   # 0 its top, 1 its lower edge
        self.over = 0                      # lines of it that do not fit in
        self.spot = self.away = None       # where it was seen; put away now
        self.deaf = False                  # this press only brought it back
        self.note = None                   # the picture that says "put away"

    def _ours(self, typed=False):
        """False when another window lies over Spotify's: what the PSP does
        must not land there, so it only brings Spotify back."""
        if self.stage is None or self.stage.front(typed):
            return True
        if self.stage.hwnd is None:
            self._start()
        return False

    @staticmethod
    def _start():
        """Spotify, if it does not run yet.  In a thread of its own: Windows
        can take many seconds for that, and the PSP must not wait for them.
        It opens the view anew when it hears nothing for nine."""
        def ask():
            try:
                startfile("spotify:")
            except OSError:
                pass
        busy = DeskSource.starter
        if startfile is None or busy is not None and busy.is_alive():
            return
        DeskSource.starter = threading.Thread(target=ask, daemon=True)
        DeskSource.starter.start()

    def open(self):
        if self.desk is None:
            self.desk = Desk()
        self.desk.awake(True)
        if self.app == "spotify":
            self.stage = song_stage()
            if self.stage is None or not self.stage.enter():
                self._start()
            if time.monotonic() - DeskSource.paused < 20:
                self.resume = DeskSource.paused      # gone for a moment

    def close(self):
        if self.stage is not None:
            self.stage.leave()
        if self.desk is None:
            return
        try:
            for vk in list(self.held):
                self.desk.key(vk, False)
            if self.down:
                self.point(self.at[0], self.at[1], 0)
        except (OSError, Closed, RuntimeError):
            pass
        if self.resume:
            DeskSource.paused = time.monotonic()
        elif self.heard and self.plays():  # nobody listens any more; what
            try:                           # plays elsewhere stays alone
                self.key("PlayPause", 2)
                DeskSource.paused = time.monotonic()
            except Exception:
                pass
        self.desk.awake(False)
        self.desk.close()

    def _spot(self):
        """(left, top, width, height) of what the PSP shows: the part of
        Spotify's window that fits in, else the whole screen."""
        spot = self.stage.spot() if self.stage is not None else None
        self.away = spot == PUT_AWAY
        if self.away:
            spot = self.spot               # the PSP keeps what it has
        if spot is None:
            self.over = 0
            return (0, 0) + tuple(self.desk.size())
        self.spot = left, top, w, h = spot
        seen = min(h, round(w * H / W))
        self.over = h - seen
        return left, top + round(self.over * self.slid), w, seen

    def _box(self):
        left, top, w, h = self._spot()
        box = self.box_of((w, h), self.x, self.y, self.z)
        return (left + box[0], top + box[1]) + tuple(box[2:])

    def _slide(self):
        """Some lines nearer to where the arrow wants to go."""
        if self.slid == self.slide or not self.over:
            self.slid = self.slide
            return
        step = max(0.07, abs(self.slide - self.slid) * 0.3)
        self.slid = min(self.slide, self.slid + step) \
            if self.slide > self.slid else max(self.slide, self.slid - step)
        self.moved = time.monotonic()
        if self.slid == self.slide:        # the mouse is still where the
            self._mouse(*self.at)          # arrow was

    def _allowed(self):
        """relay.RelayError while a password window is open or Windows is
        locked: no picture then, and no clicks."""
        try:
            self.share.live_check()
        except Exception as e:
            status = getattr(e, "status", 0)
            if status not in (409, 423):
                raise Closed(str(e))
            self.hide = "locked" if status == 423 else "password"
            raise
        self.hide = ""

    def picture(self, seconds):
        """As soon as something changes: the newest picture."""
        end = time.monotonic() + seconds
        while True:
            if self.desk.chip is None:     # the old way is slow: look less
                rate = 15.0 if time.monotonic() - self.moved < 1.5 else 5.0
                wait = self.last_at + 1 / rate - time.monotonic()
                if wait > 0:
                    time.sleep(wait)
            self.last_at = time.monotonic()
            self._slide()
            box = self._box()
            if self.away:
                image = self._put_away()
                raw = image.tobytes()
                if raw != self.last:
                    self.last, self.moved = raw, time.monotonic()
                    return image
                if time.monotonic() >= end:
                    return None
                time.sleep(0.05)
                continue
            self.note = None
            try:
                new = self.desk.look(box, 0.01)
                self.blind = 0.0
            except OSError:                # sign-in screen, another mode ...
                self.blind = self.blind or self.last_at
                if self.last_at - self.blind > 8:
                    raise Closed("The Toughbook's screen cannot be read")
                new = self.clean = None
            arrow = self._arrow(box)
            now = time.monotonic()
            if new is not None:
                self.clean, self.clean_box = new, box
            fresh = self.clean is not None and self.clean_box == box and (
                new is not None or arrow != self.arrow)
            if not fresh and now - self.asked < 0.2:
                if now >= end:
                    return None
                continue
            try:                           # after the picture was taken
                self._allowed()
            except Closed:
                raise
            except Exception:              # it may show what must stay here
                self.last = self.clean = self.desk.had = None
                time.sleep(0.2)
                return None
            self.asked = time.monotonic()
            if not fresh:
                continue
            self.arrow = arrow
            image = self.clean
            if arrow is not None:
                image = self._with(arrow)
            raw = image.tobytes()
            if raw != self.last:
                self.last, self.moved = raw, time.monotonic()
                return image
            if time.monotonic() >= end:    # it moves, but not where the PSP
                return None                # looks

    def _arrow(self, box):
        """Where the mouse is in the picture; None when the PSP draws it."""
        at = self.desk.pointer()
        if at is None:
            return None
        w, h = self.desk.size()
        if self.put is not None and abs(at[0] - self.put[0]) * w < 3 and \
                abs(at[1] - self.put[1]) * h < 3:
            return None
        left, top, vw, vh, dw, dh = box
        return (round((at[0] * w - left) * dw / vw + (W - dw) // 2, 1),
                round((at[1] * h - top) * dh / vh + (H - dh) // 2, 1))

    def _with(self, arrow):
        from PIL import ImageDraw
        px, py = arrow
        image = self.clean.copy()
        ImageDraw.Draw(image).polygon(
            [(px + a, py + b) for a, b in (
                (0, 0), (0, 16), (4, 12.5), (6.5, 18), (9, 17),
                (6.5, 11.5), (11, 11.5))],
            fill=(255, 255, 255), outline=(0, 0, 0))
        return image

    def _put_away(self):
        """Somebody at the Toughbook made the window small or pushed it off
        the screen: the last picture, dark, and how to get it back."""
        if self.note is None:
            from PIL import Image, ImageDraw, ImageFont
            image = self.clean.point([v // 4 for v in range(256)] * 3) \
                if self.clean is not None else \
                Image.new("RGB", (W, H), (14, 6, 12))
            draw = ImageDraw.Draw(image)
            draw.rounded_rectangle((52, 84, W - 53, H - 85), 14,
                                   (34, 10, 27), (255, 92, 178), 2)
            for y, size, colour, text in (
                    (118, 20, (255, 255, 255),
                     "Spotify is put away on the Toughbook"),
                    (152, 18, (255, 150, 206), "Press X to bring it back")):
                draw.text((W // 2, y), text, colour,
                          ImageFont.load_default(size), "mm")
            self.note = image
        return self.note

    def plays(self):
        return self.share.playing() if self.app == "spotify" else ""

    def state(self):
        if self.resume and time.monotonic() - self.resume > 2:
            self.resume = 0.0
            if not self.plays():
                self.key("PlayPause", 2)
        w, h = self._spot()[2:]
        got = {"kind": "desk", "size": "%dx%d" % (w, h), "hide": self.hide,
               "view": "%d,%d,%d" % (self.x, self.y, round(self.z * 100))}
        if self.app == "spotify":
            got["title"] = self.plays()
        return got

    def point(self, x, y, buttons):
        self.moved = time.monotonic()
        if self.away and not buttons and not self.down and not self.deaf:
            return                         # the mouse is theirs who sit there
        if buttons:
            self._allowed()
        if buttons & ~self.down and not self.deaf and not self._ours():
            self.deaf = True
        if self.deaf:
            self.deaf, buttons = bool(buttons), self.down
        self.at = (x, y)
        if self.over and not buttons and not self.down:
            if y < 30:
                self.slide = 0.0
            elif y > H - 26:
                self.slide = 1.0
        flags = 0
        for bit, on, off in ((1, 0x02, 0x04), (2, 0x08, 0x10),
                             (4, 0x20, 0x40)):
            if buttons & bit and not self.down & bit:
                flags |= on
            elif self.down & bit and not buttons & bit:
                flags |= off
        self.down = buttons
        self._mouse(x, y, flags)

    def _mouse(self, x, y, flags=0, wheel=0):
        """The mouse to this place of the PSP's picture."""
        left, top, vw, vh, dw, dh = self._box()
        w, h = self.desk.size()
        fx = (left + (x - (W - dw) // 2) * vw / dw) / w
        fy = (top + (y - (H - dh) // 2) * vh / dh) / h
        self.put = (min(max(fx, 0.0), 1.0), min(max(fy, 0.0), 1.0))
        self.desk.mouse(fx, fy, flags, wheel)

    def scroll(self, dx, dy):
        self.moved = time.monotonic()
        self._allowed()
        if not dy or not self._ours():
            return
        if self.over:                      # Spotify: the list, also while
            x, y = self.at                 # the arrow is on its buttons
            return self._mouse(*((x, y) if 40 < y < H - 66 else
                                 (W * 0.62, H * 0.5)), 0x800, -dy)
        at = self.desk.pointer() or (0.5, 0.5)
        self.desk.mouse(at[0], at[1], 0x800, -dy)

    def fetch_song(self, begins):
        if self.app != "spotify":
            return None
        self._allowed()
        begins()
        if self.away:
            self._ours()                   # its buttons are needed for this
        try:
            word = subprocess.run(
                song_command(), stdin=subprocess.DEVNULL, timeout=20,
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                creationflags=QUIET).stdout.decode("ascii", "ignore").strip()
        except (OSError, subprocess.SubprocessError):
            word = ""
        self.put = self.desk.pointer()     # no second arrow in the picture
        return word

    def key(self, name, how):
        """One key, or several at once: Control+c"""
        media = name in ("PlayPause", "NextTrack", "PrevTrack", "VolumeUp",
                         "VolumeDown", "Mute")
        self.moved = time.monotonic()
        if how and not media:
            self._allowed()
        keys = [VK.get(k) for k in name.split("+")]
        if None in keys or how and not media and not self._ours(True):
            return
        if how:
            for vk in keys:
                self.desk.key(vk, True)
                self.held.add(vk)
        if how != 1:
            for vk in reversed(keys):
                if vk in self.held:        # one that never went down stays
                    self.desk.key(vk, False)
                    self.held.discard(vk)

    def text(self, text):
        self._allowed()
        if self._ours(True) or self._ours(True):       # nothing gets lost
            self.desk.type(text)

    def do(self, command):
        word, _, rest = command.partition(" ")
        self.moved = time.monotonic()
        if word == "view":
            x, y, z = (float(v) for v in rest.split())
            self.x = min(max(x, 0.0), 1000.0)
            self.y = min(max(y, 0.0), 1000.0)
            self.z = min(max(z / 100.0, 1.0), 8.0)


# --------------------------------------------------------------------------
# Movies: a file on the Toughbook, decoded by ffmpeg
# --------------------------------------------------------------------------

FILMS = (".mp4", ".mkv", ".avi", ".mov", ".m4v", ".webm", ".wmv", ".mpg",
         ".mpeg", ".ts", ".ogv", ".flv", ".3gp", ".vob", ".m2ts")
LATE = 0.12      # the PSP holds this much more sound than picture
# A playlist can call itself a film, and it names other files for ffmpeg to
# open, even on other computers.  So only what has its pictures and its sound
# inside, and nothing from a network.
ONE_FILE = ("-protocol_whitelist", "file,pipe", "-format_whitelist",
            "mov,matroska,avi,asf,mpeg,mpegvideo,mpegts,ogg,flv,"
            "mp3,flac,wav,aac")
# With this ffmpeg shows itself something: a small picture and a tone.
OWN_PICTURE = ("-f", "lavfi", "-i",
               "testsrc2=s=64x36:r=24:d=1[out0];sine=d=1[out1]")
LOOKED_THROUGH = 90.0              # s: Windows looks ffmpeg.exe through before
#                                    its first start, 25 s on the Toughbook
QUIET = getattr(subprocess, "CREATE_NO_WINDOW", 0)
AHEAD = getattr(subprocess, "HIGH_PRIORITY_CLASS", 0)    # sound never waits


def film_title(path):
    """"Some.Film.1968.1080p.x264.mkv" -> "Some Film 1968"."""
    name = os.path.splitext(os.path.basename(path))[0]
    name = re.sub(r"[._]+", " ", name)
    cut = re.search(r"(?i)[ \[(]*\b(\d{3,4}p|4k|uhd|bluray|brrip|bdrip|webrip|"
                    r"web-?dl|hdrip|dvdrip|x26[45]|h ?26[45]|hevc|aac|512kb)"
                    r"\b", name)
    if cut and cut.start() > 1:
        name = name[:cut.start()]
    return " ".join(name.split()) or "Movie"


def told_by(cmd, seconds, gone, most=1 << 20):
    """What a program writes to its error output.  None when that takes too
    long or nobody waits for it any more.  It is ended in any case then."""
    if gone():
        return None
    p = subprocess.Popen(cmd, stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                         creationflags=QUIET)
    got = []

    def read():
        with p.stderr:                     # who reads also closes it: the
            got.append(p.stderr.read(most))    # program can have started
    t = threading.Thread(target=read, daemon=True)     # another that lives on
    t.start()
    end = time.monotonic() + seconds
    while t.is_alive() and time.monotonic() < end and not gone():
        t.join(0.1)
    late = t.is_alive()
    p.kill()
    p.wait()
    return None if late or not got else got[0].decode("utf-8", "replace")


class Movies:
    """The films in the media server's folders, and where each was left."""
    SOON = 40.0                        # s after the PSP came: its browser first
    WARM = 600.0                       # s: ffmpeg starts quickly for so long

    def __init__(self, base, folders, ffmpeg):
        self.folders, self.ffmpeg = folders, ffmpeg      # functions
        self.path = os.path.join(base, "movies_seen.json")
        self.lock = threading.Lock()
        self.length = {}
        self.down = threading.Event()      # the server ends
        self.warm_at = 0.0                 # not again before
        self.later = self.warming = None   # a timer and a thread

    def files(self):
        found, seen = [], set()
        for top in self.folders():
            for at, dirs, names in os.walk(top):
                dirs[:] = sorted(d for d in dirs if not d.startswith("."))
                for n in sorted(names):
                    full = os.path.join(at, n)
                    if not n.lower().endswith(FILMS) or n.startswith(".") or \
                            full in seen:
                        continue
                    seen.add(full)
                    label = os.path.relpath(at, top)
                    found.append((hashlib.sha1(full.encode(
                        "utf-8", "surrogatepass")).hexdigest()[:12], full,
                        os.path.basename(top) if label == "." else label))
                    if len(found) >= 2000:
                        return found
        return found

    def find(self, ident):
        return next((f for i, f, _ in self.files() if i == ident), None)

    def _seen(self):
        try:
            with open(self.path, "r", encoding="utf-8") as f:
                got = json.load(f)
            return got if isinstance(got, dict) else {}
        except (OSError, ValueError):
            return {}

    def rows(self):
        """id, title, folder, megabytes, seconds seen, length."""
        seen, out = self._seen(), []
        for ident, full, label in self.files():
            try:
                size = os.path.getsize(full)
            except OSError:
                continue
            at = seen.get(ident) or [0, 0]
            out.append((ident, film_title(full), label, size >> 20,
                        int(at[0]), int(at[1])))
        return out

    def keep(self, ident, at, length):
        """Where it was left; at the end it starts again next time."""
        with self.lock:
            seen = self._seen()
            if length and at > length - 60 or at < 20:
                seen.pop(ident, None)
            else:
                seen[ident] = [int(at), int(length)]
            tmp = self.path + ".tmp"
            try:
                with open(tmp, "w", encoding="utf-8") as f:
                    json.dump(seen, f)
                os.replace(tmp, self.path)
            except OSError:
                pass

    def soon(self):
        """The PSP is here: once, a little later, ffmpeg starts for a moment.
        Its next start is quick then."""
        with self.lock:
            if self.later is not None or self.down.is_set():
                return
            self.later = threading.Timer(self.SOON, self.warm)
            self.later.daemon = True
            self.later.start()

    def warm(self):
        """The PSP shows the list: ffmpeg starts once now, for a moment, so
        that the film somebody chooses opens at once."""
        with self.lock:
            now = time.monotonic()
            if now < self.warm_at or self.down.is_set():
                return
            self.warm_at = now + self.WARM
            self.warming = threading.Thread(target=self._warm, daemon=True)
            self.warming.start()

    def awake(self):
        """A film starts or ends: ffmpeg needs no start in advance."""
        with self.lock:
            self.warm_at = time.monotonic() + self.WARM

    def _warm(self):
        """Shows itself a picture of its own, never one of the films: such a
        file can come from a website, and nobody has chosen it yet."""
        if not self.files():
            return
        try:
            part = Run(self.ffmpeg(), None, 0, MovieSource.RATE, True,
                       MovieSource.FILM)
        except (OSError, TypeError):       # there is no ffmpeg
            return
        end = time.monotonic() + LOOKED_THROUGH
        while part.pictures.empty() and time.monotonic() < end and \
                not self.down.wait(0.1):
            pass
        part.close()

    def shutdown(self):
        """Nothing starts any more, and no ffmpeg stays behind."""
        with self.lock:
            self.down.set()
            later, warming = self.later, self.warming
        if later is not None:
            later.cancel()
        if warming is not None:
            warming.join(3)

    def measure(self, path, gone=lambda: False):
        """(seconds, has sound) as ffmpeg sees them."""
        if path not in self.length:
            try:
                text = told_by(
                    [self.ffmpeg(), "-hide_banner", "-nostdin", *ONE_FILE,
                     "-i", path], LOOKED_THROUGH,
                    lambda: gone() or self.down.is_set())
            except (OSError, TypeError):
                text = None
            if text is None:
                raise Closed("the Toughbook cannot open this film")
            if " Video:" not in text:
                raise Closed("there is no picture in this file")
            m = re.search(r"Duration: (\d+):(\d\d):(\d\d)", text)
            self.length[path] = (
                int(m[1]) * 3600 + int(m[2]) * 60 + int(m[3]) if m else 0,
                " Audio:" in text)
        return self.length[path]


def read_exact(f, n):
    parts = []
    while n > 0:
        b = f.read(n)
        if not b:
            return None
        parts.append(b)
        n -= len(b)
    return b"".join(parts)


def avi_chunks(f):
    """The (name, data) pieces of an AVI stream as ffmpeg writes it."""
    head = read_exact(f, 12)
    if not head or head[:4] != b"RIFF":
        return
    while True:
        head = read_exact(f, 8)
        if not head:
            return
        name, size = head[:4], struct.unpack("<I", head[4:])[0]
        if name in (b"LIST", b"RIFF"):
            if not read_exact(f, 4):
                return
            continue                       # its pieces follow one by one
        data = read_exact(f, size + (size & 1))
        if data is None:
            return
        yield name, data[:size]


class Run:
    """One start of ffmpeg, from one place in the film.  path None: with a
    picture of its own."""

    def __init__(self, ffmpeg, path, at, rate, sound, fps):
        self.fps = fps
        what = OWN_PICTURE if path is None else (*ONE_FILE, "-i", path)
        cmd = [ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin",
               "-hwaccel", "auto", "-ss", "%.2f" % at, *what,
               "-map", "0:v:0"]
        if sound:
            cmd += ["-map", "0:a:0", "-c:a", "adpcm_ima_wav", "-block_size",
                    "1024", "-ar", str(rate), "-ac", "2"]
        cmd += ["-sn", "-dn", "-vf",
                "fps=%d,scale=%d:%d:force_original_aspect_ratio=decrease:"
                "flags=bilinear,pad=%d:%d:(ow-iw)/2:(oh-ih)/2,setsar=1"
                % (fps, W, H, W, H), "-pix_fmt", "yuvj420p",
                "-c:v", "mjpeg", "-q:v", "3", "-f", "avi", "pipe:1"]
        self.at, self.rate = at, rate
        self.pictures = queue.Queue(fps)   # one second
        self.sounds = queue.Queue(60)
        self.over = False
        self.proc = subprocess.Popen(
            cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, creationflags=QUIET)
        self.reader = threading.Thread(target=self._read, daemon=True)
        self.reader.start()

    def _put(self, where, thing):
        while not self.over:
            try:
                return where.put(thing, timeout=0.5)
            except queue.Full:
                pass

    def _read(self):
        n = samples = 0
        try:
            for name, data in avi_chunks(self.proc.stdout):
                if name[2:] in (b"dc", b"db") and data:
                    self._put(self.pictures,
                              (self.at + n / self.fps, data))
                if name[2:] in (b"dc", b"db"):
                    n += 1                 # an empty one repeats the last
                elif name[2:] == b"wb" and len(data) > 8:
                    count = len(data) - 8 + 1
                    self._put(self.sounds, (
                        self.at + samples / self.rate,
                        struct.pack("<HBBH", self.rate // 100, 2, 1, count) +
                        data))
                    samples += count
                if self.over:
                    return
        except (OSError, ValueError):
            pass
        finally:
            self._put(self.pictures, None)
            self._put(self.sounds, None)
            self.proc.stdout.close()

    def close(self):
        self.over = True
        self.proc.kill()
        self.proc.wait()
        self.reader.join(2)


class MovieSource(Source):
    """A film with its sound, in step, that can be stopped and moved in."""
    FPS, FILM = 18, 24                 # by the software, by the picture chip
    RATE = 22050
    slow = "The first film takes a little longer to start"

    def __init__(self, movies, ident, start=None):
        self.movies, self.ident = movies, ident
        self.left = threading.Event()      # nobody waits for it any more
        self.opened = False
        self.file = movies.find(ident)
        if self.file is None:
            raise Closed("that film is gone")
        seen = movies._seen().get(ident)
        self.now = float(start if start is not None else
                         seen[0] if seen else 0)
        self.length = 0
        self.lock = threading.RLock()
        self.part = None
        self.zero = None                   # when second 0 of the film was
        self.paused = False
        self.next = None

    def open(self):
        self.length, self.has_sound = self.movies.measure(self.file,
                                                          self.left.is_set)
        if self.left.is_set():
            return
        self.movies.awake()
        self._from(self.now)
        self.opened = True

    def leave(self):
        self.left.set()

    def exact(self):
        """As many pictures as the film has; from the next start of ffmpeg
        on, when it runs already."""
        self.FPS = self.FILM
        self.fps, self.top = float(self.FILM), self.FILM + 6.0

    def _from(self, at):
        at = min(max(0.0, at), max(0.0, self.length - 5.0)) \
            if self.length else max(0.0, at)
        with self.lock:
            old, self.part = self.part, None
            if old is not None:
                old.close()
            self.now, self.zero, self.next = at, None, None
            self.part = Run(self.movies.ffmpeg(), self.file, at, self.RATE,
                            self.has_sound, self.FPS)

    def close(self):
        with self.lock:
            part, self.part = self.part, None
        if part is not None:
            part.close()
        if self.opened:                    # else it stays as it was
            self.movies.awake()
            self.movies.keep(self.ident, self.now, self.length)

    def _time(self):
        """Second of the film that is due now, None before it runs."""
        return None if self.zero is None or self.paused else \
            time.monotonic() - self.zero

    def picture(self, seconds):
        from PIL import Image
        end, best = time.monotonic() + seconds, None
        while True:
            with self.lock:
                part, now = self.part, self._time()
                if part is None:
                    raise Closed("")
                if self.next is None:
                    try:
                        self.next = part.pictures.get_nowait()
                    except queue.Empty:
                        pass
                    else:
                        if self.next is None:       # the film is over
                            self.now = self.length or self.now
                            raise Closed("the end")
                        if self.zero is None:       # the first one: go
                            self.zero = time.monotonic() - self.next[0] + 0.1
                            now = self._time()
                        elif now is not None and self.next[0] < now - 0.6:
                            # the Toughbook was too slow: the film waits
                            self.zero += now - self.next[0]
                            now = self._time()
                if self.next is not None and now is not None and \
                        self.next[0] + LATE <= now:
                    self.now, best = self.next
                    self.next = None
                    if part.pictures.qsize():
                        continue                    # is a newer one due too?
            if best is not None:
                image = Image.open(io.BytesIO(best))
                image.load()
                return image
            if time.monotonic() >= end:
                return None
            time.sleep(0.008)

    def blocks(self):
        """The sound, each block when its moment has come."""
        while True:
            with self.lock:
                part = self.part
            if part is None:
                return
            try:
                got = part.sounds.get(timeout=0.2)
            except queue.Empty:
                continue
            if got is None:
                time.sleep(0.2)
                continue
            at, block = got
            while part is self.part and not part.over:
                now = self._time()
                if now is not None and at <= now + 0.03:
                    if at > now - 0.5:
                        yield block
                    break
                time.sleep(0.006)

    def state(self):
        return {"kind": "movie", "title": film_title(self.file),
                "video": 1 if self.paused else 2, "at": int(self.now),
                "len": self.length}

    def do(self, command):
        word, _, rest = command.partition(" ")
        if word == "play":
            with self.lock:
                if self.paused:
                    self.zero = time.monotonic() - self.now - LATE
                self.paused = not self.paused
        elif word in ("seek", "to"):
            by = float(rest or 0)
            self.paused = False
            self._from(by if word == "to" else self.now + by)


class FilmSound:
    """The sound that belongs to a film."""

    def __init__(self, film):
        self.film, self.rate = film, film.RATE
        self.blocks = film.blocks

    def close(self):
        pass


# --------------------------------------------------------------------------
# Sound
# --------------------------------------------------------------------------

class Sound:
    """What the Toughbook plays, as IMA ADPCM blocks.  novid_sound.py does
    the listening in its own process, so it can never take the relay down."""

    def __init__(self, command, rate, channels=2):
        self.command, self.rate = command, rate * channels // 2
        self.proc = None
        self.closed = False

    def blocks(self):
        self.proc = subprocess.Popen(
            self.command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, creationflags=QUIET | AHEAD)
        if self.closed:
            self.close()
        while True:
            head = read_exact(self.proc.stdout, 2)
            if not head:
                return
            block = read_exact(self.proc.stdout, struct.unpack("<H", head)[0])
            if block is None:
                return
            yield block

    def close(self):
        self.closed = True
        p = self.proc
        if p is None:
            return
        try:
            p.stdin.close()                # it puts the volume back and ends
        except OSError:
            pass
        try:
            p.wait(3)
        except subprocess.TimeoutExpired:
            p.kill()
            if self.command[-1] == "mute":           # so it could not do it
                subprocess.run(self.command[:-2] + ["unmute"], timeout=15,
                               stdin=subprocess.DEVNULL,
                               stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL, creationflags=QUIET)


def sound_command(rate, mute=True):
    """How to start novid_sound.py: Python 3.12 has the fast sound functions."""
    script = os.path.join(HERE, "novid_sound.py")
    if not os.path.isfile(script):
        return None
    own = os.path.join(os.path.dirname(HERE), "silence-full", "python",
                       "python.exe")
    cmd = [own if os.path.isfile(own) else sys.executable, "-I", script,
           str(rate)]
    return cmd + ["mute"] if mute else cmd


# --------------------------------------------------------------------------
# Command line
# --------------------------------------------------------------------------

def add_card(keys, root, address=""):
    """Give the PSP memory card in `root` its own key.  Nothing secret is
    printed.  Only the two link lines of the app's config.txt change; a card
    that has no such file yet gets one, with this computer's address."""
    folder = os.path.join(root, "PSP", "GAME", "ANY_ENGINE")
    path = os.path.join(folder, "config.txt")
    if not os.path.isdir(folder):
        raise FileNotFoundError("there is no folder PSP/GAME/ANY_ENGINE in "
                                "%s: copy the app there first" % root)
    try:
        with open(path, "rb") as f:
            raw = f.read()
    except FileNotFoundError:
        raw = b""
    text = raw.decode("ascii", "replace")
    old = re.search(r"(?m)^link_id=(\S+)", text)
    ident, key = keys.add("PSP")
    end = "\r\n" if "\r\n" in text else "\n"
    lines = [l for l in text.splitlines()
             if not re.match(r"link_(id|key)=", l)]
    if address and not re.search(r"(?m)^relay_ip=\S", text):
        lines = [l for l in lines if not l.startswith("relay_ip=")]
        lines.append("relay_ip=" + address)
    if not re.search(r"(?m)^relay_key=", text):
        lines.append("relay_key=")     # the app takes a file without this
                                       # line for one that was cut off
    lines += ["link_id=" + ident, "link_key=" + key]
    if raw:
        shutil.copyfile(path, path + ".before_link")
    tmp = path + ".new"
    with open(tmp, "wb") as f:
        f.write((end.join(lines) + end).encode("ascii", "replace"))
        f.flush()
        os.fsync(f.fileno())
    swap(tmp, path)
    if raw:
        os.remove(path + ".before_link")
    if old:
        keys.remove(old.group(1))          # the card's earlier key is over
    return ident


def main(argv):
    keys = LinkKeys(HERE)
    if argv[:1] == ["list"]:
        for row in keys.rows():
            print("%s  %s  added %s" % row)
        print("%d device(s) may connect" % len(keys.rows()))
    elif argv[:1] == ["add-card"] and len(argv) in (2, 3):
        if len(argv) == 2:
            from relay import lan_ip
            argv = argv + [lan_ip()]
        try:
            ident = add_card(keys, argv[1], argv[2])
        except OSError as e:
            print("That did not work: %s" % e)
            return 1
        print("the card has its own key now: %s" % ident)
    elif argv[:1] == ["remove"] and len(argv) == 2:
        if keys.remove(argv[1]):
            print("removed: it can never connect again\n"
                  "A new PIN as well:  start.bat new-key")
        else:
            print("no such device, see:  start.bat devices")
    else:
        print(__doc__)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
