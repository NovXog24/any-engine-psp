#!/usr/bin/env python3
"""What this Toughbook plays, handed on as small sound blocks.

novid_live.py starts this file while a PSP listens and closes its input when
the PSP leaves.  Nothing is recorded or kept: every block goes straight out.
It listens to the speakers' own output (WASAPI loopback), never to the
microphone, and needs audioop: Python 3.12 or older, or the package audioop-lts.

    novid_sound.py <rate> [mute]    blocks on standard output
    novid_sound.py check            does it work here?  (no audible sound)
    novid_sound.py unmute           speakers back on if a crash left them off

A block: length (2 bytes), then rate/100 (2), channels (1), 0 (1), samples per
channel (2), per channel its start value (2), step (1) and 0 (1), then the
samples as IMA ADPCM, first one in the high half of each byte.
"""
import ctypes as ct
import os
import struct
import sys
import threading
import time
import warnings

warnings.simplefilter("ignore")
import audioop                                                  # noqa: E402

MARK = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                    "novid_sound.muted")
CHANNELS = 2


class Guid(ct.Structure):
    _fields_ = [("a", ct.c_uint32), ("b", ct.c_uint16), ("c", ct.c_uint16),
                ("d", ct.c_ubyte * 8)]

    def __init__(self, text):
        p = text.split("-")
        super().__init__(int(p[0], 16), int(p[1], 16), int(p[2], 16),
                         (ct.c_ubyte * 8)(*bytes.fromhex(p[3] + p[4])))


class Format(ct.Structure):
    _pack_ = 1
    _fields_ = [("tag", ct.c_uint16), ("channels", ct.c_uint16),
                ("rate", ct.c_uint32), ("bytes", ct.c_uint32),
                ("align", ct.c_uint16), ("bits", ct.c_uint16),
                ("extra", ct.c_uint16)]


ENUMERATOR = "BCDE0395-E52F-467C-8E3D-C4579291692E"
I_ENUMERATOR = "A95664D2-9614-4F35-A746-DE8DB63617E6"
I_CLIENT = "1CB9AD4C-DBFA-4C32-B178-C2F568A703B2"
I_CAPTURE = "C8ADBD64-E71E-48A0-A4DE-185C395CD317"
I_VOLUME = "5CDF2C82-841E-4546-9722-0CF74078229A"
PTR = ct.c_void_p


class Com:
    """A COM object: call(number of the method, (types), values)."""

    def __init__(self, ptr):
        self.ptr = ptr

    def call(self, index, types=(), *values):
        table = ct.cast(self.ptr, ct.POINTER(ct.POINTER(PTR))).contents
        fn = ct.WINFUNCTYPE(ct.HRESULT, PTR, *types)(table[index])
        return fn(self.ptr, *values)                  # raises OSError

    def get(self, index, iid):
        """GetService and the like: another object."""
        out, want = PTR(), Guid(iid)
        self.call(index, (PTR, PTR), ct.byref(want), ct.byref(out))
        return Com(out)

    def done(self):
        if self.ptr:
            table = ct.cast(self.ptr, ct.POINTER(ct.POINTER(PTR))).contents
            ct.WINFUNCTYPE(ct.c_ulong, PTR)(table[2])(self.ptr)
            self.ptr = None


def speakers():
    """The device Windows plays on now."""
    ole = ct.OleDLL("ole32")
    try:
        ole.CoInitializeEx(None, 0)
    except OSError:
        pass
    made, cls, iid = PTR(), Guid(ENUMERATOR), Guid(I_ENUMERATOR)
    ole.CoCreateInstance(ct.byref(cls), None, 23, ct.byref(iid),
                         ct.byref(made))
    enum, dev = Com(made), PTR()
    enum.call(4, (ct.c_int, ct.c_int, PTR), 0, 0, ct.byref(dev))
    enum.done()
    return Com(dev)


def activate(device, iid):
    out, want = PTR(), Guid(iid)
    device.call(3, (PTR, ct.c_uint32, PTR, PTR), ct.byref(want), 23, None,
                ct.byref(out))
    return Com(out)


class Volume:
    """Speakers off while the PSP listens, as with a pair of headphones."""

    def __init__(self):
        dev = speakers()
        self.end = activate(dev, I_VOLUME)
        dev.done()

    def muted(self):
        on = ct.c_int()
        self.end.call(15, (PTR,), ct.byref(on))
        return bool(on.value)

    def mute(self, on):
        self.end.call(14, (ct.c_int, PTR), 1 if on else 0, None)


def quiet(on):
    """Mute, and remember it in a file, so that nothing stays muted after a
    crash.  Speakers the owner has muted stay as they are."""
    if on:
        v = Volume()
        if not v.muted():
            with open(MARK, "w") as f:
                f.write("the PSP is listening")
            v.mute(True)
    elif os.path.exists(MARK):
        Volume().mute(False)
        os.remove(MARK)


class Listener:
    """Packets of 16-bit stereo from the speakers' output."""

    def __init__(self, rate):
        dev = speakers()
        self.client = activate(dev, I_CLIENT)
        dev.done()
        f = Format(1, CHANNELS, rate, rate * 2 * CHANNELS, 2 * CHANNELS, 16, 0)
        # loopback; Windows converts to this format itself
        self.client.call(3, (ct.c_int, ct.c_uint32, ct.c_int64, ct.c_int64,
                             PTR, PTR),
                         0, 0x00020000 | 0x80000000 | 0x08000000,
                         2000000, 0, ct.byref(f), None)
        self.capture = self.client.get(14, I_CAPTURE)
        self.client.call(10)

    def read(self):
        """What has been played since the last call (may be b"")."""
        parts = []
        while True:
            n = ct.c_uint32()
            self.capture.call(5, (PTR,), ct.byref(n))
            if not n.value:
                return b"".join(parts)
            data, flags = PTR(), ct.c_uint32()
            self.capture.call(3, (PTR, PTR, PTR, PTR, PTR), ct.byref(data),
                              ct.byref(n), ct.byref(flags), None, None)
            size = n.value * 2 * CHANNELS
            parts.append(bytes(size) if flags.value & 2 else
                         ct.string_at(data, size))
            self.capture.call(4, (ct.c_uint32,), n.value)

    def close(self):
        try:
            self.client.call(11)
        except OSError:
            pass
        self.capture.done()
        self.client.done()


class Packer:
    """16-bit stereo in, blocks out.  Silence costs nothing."""

    def __init__(self, rate, samples=None):
        self.rate = rate
        self.samples = samples or (1024 if rate > 30000 else 512)
        self.rest = b""
        self.state = [(0, 0)] * CHANNELS
        self.silent = 99

    def feed(self, data):
        data = self.rest + data
        size = self.samples * 2 * CHANNELS
        at = 0
        while len(data) - at >= size:
            block = self.pack(data[at:at + size])
            at += size
            if block:
                yield block
        self.rest = data[at:]

    def pack(self, pcm):
        self.silent = 0 if audioop.max(pcm, 2) > 1 else self.silent + 1
        if self.silent > 20:                  # half a second of nothing
            return None
        heads, bodies = b"", b""
        for c in range(CHANNELS):
            one = audioop.tomono(pcm, 2, 1 - c, c)
            value, step = self.state[c]
            heads += struct.pack("<hBB", value, step, 0)
            body, self.state[c] = audioop.lin2adpcm(one, 2, self.state[c])
            bodies += body
        body = struct.pack("<HBBH", self.rate // 100, CHANNELS, 0,
                           self.samples) + heads + bodies
        return struct.pack("<H", len(body)) + body


def run(rate, mute, out=None, seconds=None):
    """Until standard input closes (or for some seconds)."""
    out = out or sys.stdout.buffer
    stop = threading.Event()
    if seconds is None:
        def wait():
            try:
                while sys.stdin.buffer.read(1):
                    pass
            except (OSError, ValueError):
                pass
            stop.set()
        threading.Thread(target=wait, daemon=True).start()
    end = time.monotonic() + (seconds or 1e9)
    packer = Packer(rate)
    try:
        if mute:
            quiet(True)
        while not stop.is_set() and time.monotonic() < end:
            try:
                ear = Listener(rate)
            except OSError:                   # no speakers at the moment
                stop.wait(1.0)
                continue
            try:
                while not stop.is_set() and time.monotonic() < end:
                    got = ear.read()
                    if not got:
                        stop.wait(0.008)
                        continue
                    for block in packer.feed(got):
                        out.write(block)
                    out.flush()
            except (BrokenPipeError, ValueError):
                break
            except OSError:                   # headphones in or out: again
                stop.wait(0.2)
            finally:
                ear.close()
    finally:
        if mute:
            quiet(False)


def check():
    """Plays a tone with the speakers off and listens to it."""
    import io
    import math
    import wave
    import winsound
    rate, buf = 44100, io.BytesIO()
    w = wave.open(buf, "wb")
    w.setparams((1, 2, rate, 0, "NONE", ""))
    w.writeframes(b"".join(struct.pack("<h", int(
        6000 * math.sin(2 * math.pi * 440 * i / rate)))
        for i in range(rate)))
    w.close()
    path = MARK + ".wav"
    with open(path, "wb") as f:
        f.write(buf.getvalue())
    peak = total = 0
    quiet(True)
    try:
        print("speakers off:", Volume().muted())
        ear = Listener(22050)
        winsound.PlaySound(path, winsound.SND_FILENAME | winsound.SND_ASYNC |
                           winsound.SND_NODEFAULT)
        end = time.monotonic() + 1.4
        while time.monotonic() < end:
            got = ear.read()
            if got:
                peak = max(peak, audioop.max(got, 2))
                total += len(got)
            time.sleep(0.01)
        winsound.PlaySound(None, 0)
        ear.close()
    finally:
        quiet(False)
        os.remove(path)
    print("heard %.2f s, loudest %d of 32767" % (total / 88200, peak))
    print("speakers off now:", Volume().muted())
    print("WORKS" if peak > 300 else "NO SOUND ARRIVES")
    return 0 if peak > 300 else 1


def main(argv):
    if argv[:1] == ["check"]:
        return check()
    if argv[:1] == ["unmute"]:
        quiet(False)
        return 0
    if not argv or not argv[0].isdigit():
        print(__doc__)
        return 2
    if os.path.exists(MARK):
        quiet(False)                          # left over from a crash
    run(min(max(int(argv[0]), 8000), 48000), "mute" in argv[1:])
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
