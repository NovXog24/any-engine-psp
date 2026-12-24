"""Ears: turns speech into words on this computer.  Nothing is sent
anywhere and nothing is kept.

Started by the relay (novid_voice.py) when somebody holds the button on the
PSP and talks.  Reads from stdin "<IBI" turn, kind, length + data:
  1 more sound: blocks as the PSP packs them, 22050 Hz, 4 bits a sample
  2 the words so far, please     3 only wake up
  4 that was all: the words; the data may be a JSON list of wishes that are
    likely here ("show my screen")   5 forget this turn
and answers on stdout, one line of JSON each:
  {"ready": ms}   {"n": turn, "end": 0 or 1, "text": "...", "ms": 210, ...}

Speech model: Parakeet TDT-CTC 110M (English) by NVIDIA, licence CC-BY-4.0,
int8 build for ONNX Runtime by VocaHQ."""
import json, os, struct, sys, time
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
RATE, WIN, HOP, FFT, MELS = 16000, 400, 160, 512, 80
FROM, BLOCK = 22050, 260                   # the PSP's blocks: 4 + 256 bytes
STEP = np.array([
    7, 8, 9, 10, 11, 12, 13, 14, 16, 17, 19, 21, 23, 25, 28, 31, 34, 37, 41,
    45, 50, 55, 60, 66, 73, 80, 88, 97, 107, 118, 130, 143, 157, 173, 190,
    209, 230, 253, 279, 307, 337, 371, 408, 449, 494, 544, 598, 658, 724,
    796, 876, 963, 1060, 1166, 1282, 1411, 1552, 1707, 1878, 2066, 2272,
    2499, 2749, 3024, 3327, 3660, 4026, 4428, 4871, 5358, 5894, 6484, 7132,
    7845, 8630, 9493, 10442, 11487, 12635, 13899, 15289, 16818, 18500, 20350,
    22385, 24623, 27086, 29794, 32767], np.int32)
MOVE = np.array([-1, -1, -1, -1, 2, 4, 6, 8] * 2, np.int32)


def unpack(data):
    """IMA ADPCM -> 16-bit samples.  Every block starts anew, so all of them
    are worked through side by side."""
    n = len(data) // BLOCK
    b = np.frombuffer(data[:n * BLOCK], np.uint8).reshape(n, BLOCK)
    v = b[:, :2].copy().view("<i2")[:, 0].astype(np.int32)
    i = np.minimum(b[:, 2], 88).astype(np.int32)
    code = np.empty((n, 2 * (BLOCK - 4)), np.int32)
    code[:, 0::2], code[:, 1::2] = b[:, 4:] >> 4, b[:, 4:] & 15
    out = np.empty(code.shape, np.int16)
    for k in range(code.shape[1]):
        c, s = code[:, k], STEP[i]
        d = (s >> 3) + np.where(c & 4, s, 0) + np.where(c & 2, s >> 1, 0) + \
            np.where(c & 1, s >> 2, 0)
        v = np.clip(np.where(c & 8, v - d, v + d), -32768, 32767)
        i = np.clip(i + MOVE[c], 0, 88)
        out[:, k] = v
    return out.reshape(-1)


class To16k:
    """22050 -> 16000 samples a second, piece by piece (320 for every 441)."""
    UP, DOWN, TAPS = 320, 441, 32

    def __init__(self):
        t = np.arange(self.TAPS) - self.TAPS / 2 + 1
        p = np.arange(self.UP)[:, None] / self.UP - t[None]     # distance
        cut = 0.94 * self.UP / self.DOWN
        w = 0.5 + 0.5 * np.cos(np.pi * np.clip(p / (self.TAPS / 2), -1, 1))
        h = np.sinc(cut * p) * w
        self.h = (h / h.sum(1, keepdims=True)).astype(np.float32)
        self.x = np.zeros(self.TAPS // 2 - 1, np.float32)       # what waits
        self.k = 0                                              # phase
        self.first = 0

    def add(self, pcm):
        x = self.x = np.concatenate((self.x, pcm.astype(np.float32) / 32768))
        # output k stands at k * 441 / 320 samples behind x[TAPS / 2 - 1]
        last = (len(x) - self.TAPS) * self.UP // self.DOWN
        if last <= self.k:
            return np.zeros(0, np.float32)
        at = np.arange(self.k, last) * self.DOWN
        rows = np.lib.stride_tricks.sliding_window_view(x, self.TAPS)
        out = np.einsum("ij,ij->i", rows[at // self.UP], self.h[at % self.UP])
        # forget whole periods only, so that the phase stays a whole number
        gone = last // self.UP
        self.x, self.k = x[gone * self.DOWN:], last - gone * self.UP
        return out.astype(np.float32)


def mel_filters():
    """Slaney's mel scale with equal areas, as the model was trained with."""
    def to_mel(f):
        f = np.asarray(f, float)
        return np.where(f < 1000, f * 3 / 200, 15 + np.log(
            np.maximum(f, 1e-9) / 1000) / (np.log(6.4) / 27))

    def to_hz(m):
        return np.where(m < 15, m * 200 / 3,
                        1000 * np.exp((np.log(6.4) / 27) * (m - 15)))
    bins = np.linspace(0, RATE / 2, FFT // 2 + 1)
    edge = to_hz(np.linspace(to_mel(0), to_mel(RATE / 2), MELS + 2))
    out = np.zeros((MELS, len(bins)))
    for i in range(MELS):
        a, b, c = edge[i:i + 3]
        out[i] = np.maximum(0, np.minimum(
            (bins - a) / (b - a), (c - bins) / (c - b))) * 2 / (c - a)
    return out.astype(np.float32)


class Ears:
    def __init__(self, folder=HERE, threads=2):
        import onnxruntime as ort
        o = ort.SessionOptions()
        o.intra_op_num_threads, o.inter_op_num_threads = threads, 1
        # never burn the processor while waiting
        o.add_session_config_entry("session.intra_op.allow_spinning", "0")
        self.net = ort.InferenceSession(
            os.path.join(folder, "model.int8.onnx"), o,
            providers=["CPUExecutionProvider"])
        with open(os.path.join(folder, "tokens.txt"), encoding="utf-8") as f:
            self.words = [l.rstrip("\n").rsplit(" ", 1)[0] for l in f]
        self.blank, self.mel = len(self.words) - 1, mel_filters()
        n = np.arange(WIN)
        self.window = np.zeros(FFT, np.float32)
        self.window[(FFT - WIN) // 2:(FFT + WIN) // 2] = \
            0.5 - 0.5 * np.cos(2 * np.pi * n / (WIN - 1))

    def look(self, x):
        """Sound (-1..1) -> 80 rows of log energy, every row around zero."""
        x = np.concatenate(([x[0]], x[1:] - 0.97 * x[:-1])).astype(np.float32)
        x = np.pad(x, FFT // 2)
        n = 1 + (len(x) - FFT) // HOP
        f = np.lib.stride_tricks.sliding_window_view(x, FFT)[::HOP][:n]
        p = np.abs(np.fft.rfft(f * self.window, axis=1)).astype(
            np.float32) ** 2
        m = np.log(self.mel @ p.T + 2.0 ** -24)
        return (m - m.mean(1, keepdims=True)) / (
            m.std(1, ddof=1, keepdims=True) + 1e-5)

    def hear(self, x, hints=()):
        if len(x) < RATE // 5:
            return ""
        m = self.look(x)[None].astype(np.float32)
        p = self.net.run(None, {
            "audio_signal": m,
            "length": np.array([m.shape[2]], np.int64)})[0][0]
        out, last = [], -1
        for t in p.argmax(1):
            if t != last and t != self.blank:
                out.append(self.words[t])
            last = t
        text = "".join(out).replace("\u2581", " ").replace(
            "<unk>", "").strip()
        return self.near(p, text, hints) if text and len(text) < 48 else text

    # A few words alone give the model little to go by ("Chow my screen").
    # So the wishes the PSP knows are measured against the same sound; one that
    # fits nearly as well as the free text is what was meant.
    NEAR = 18.0

    def near(self, p, text, hints):
        p = p - np.logaddexp.reduce(p, axis=1, keepdims=True)
        free, best = p.max(1).sum(), (-self.NEAR, "")
        plain = "".join(c for c in text.lower() if c.isalnum())
        for h in hints:
            if abs(len(h) - len(text)) > 6:
                continue
            if "".join(c for c in h.lower() if c.isalnum()) == plain:
                return text                # it already says that
            best = max(best, (self.fits(p, h.lower()) - free, h))
        return best[1][:1].upper() + best[1][1:] or text

    def fits(self, p, phrase):
        """How well these words fit the sound (log): the best way through all
        spellings that the model has for them."""
        s = "\u2581" + phrase.replace(" ", "\u2581")
        n = len(s)
        nodes = []                         # (from, to, piece)
        for a in range(n):
            for b in range(a + 1, min(n, a + 14) + 1):
                nodes += [(a, b, t) for t in self.pieces().get(s[a:b], ())]
        nodes += [(n, n + 1, t) for t in self.pieces().get(".", ())]
        low = -1e30
        fro = np.array([v[0] for v in nodes])
        to = np.array([v[1] for v in nodes])
        tok = np.array([v[2] for v in nodes])
        piece = np.full(len(nodes), low)   # the last frame was this piece
        gap = np.full(n + 2, low)          # it was nothing, at this place
        gap[0] = 0.0
        # twice the same piece in a row needs a gap between
        twins = [(k, a, np.nonzero((to == a) & (tok != t))[0])
                 for k, (a, _, t) in enumerate(nodes)
                 if ((to == a) & (tok == t)).any()]
        for row in p:
            best = np.full(n + 2, low)
            np.maximum.at(best, to, piece)
            start = np.maximum(gap, best)[fro]
            for k, a, others in twins:
                start[k] = max(gap[a], piece[others].max(initial=low))
            new_gap = np.maximum(gap, best) + row[self.blank]
            piece = np.maximum(piece, start) + row[tok]
            gap = new_gap
        return max(piece[to >= n].max(initial=low), gap[n], gap[n + 1])

    def pieces(self):
        """What is written like this, in small letters -> the model's pieces"""
        if not hasattr(self, "by_text"):
            self.by_text = {}
            for t, w in enumerate(self.words[:self.blank]):
                self.by_text.setdefault(w.lower(), []).append(t)
        return self.by_text


def main():
    t = time.time()
    ears = Ears()
    ears.hear(np.zeros(RATE, np.float32))  # the first run is slow: do it now

    def say(**k):
        sys.stdout.write(json.dumps(k) + "\n")
        sys.stdout.flush()
    say(ready=round((time.time() - t) * 1000))
    f, turn, raw, parts, peak = sys.stdin.buffer, None, None, [], 0
    while True:
        h = f.read(9)
        if len(h) < 9:
            return
        n, kind, size = struct.unpack("<IBI", h)
        data = f.read(size)
        if n != turn:
            turn, raw, parts, peak = n, To16k(), [], 0
        if kind == 1 and len(data) >= BLOCK:
            pcm = unpack(data)
            peak = max(peak, int(np.abs(pcm.astype(np.int32)).max()))
            parts.append(raw.add(pcm))
        elif kind in (2, 4):
            t = time.time()
            x = np.concatenate(parts) if parts else np.zeros(0, np.float32)
            parts = [x]
            err = ""
            try:
                hints = json.loads(data or b"[]") if kind == 4 else ()
                text = ears.hear(x, hints)
            except Exception as e:         # said on the PSP, not hidden
                text, err = "", "%s: %s" % (type(e).__name__, str(e)[:120])
            say(n=n, end=int(kind == 4), text=text, err=err, peak=peak,
                seconds=round(len(x) / RATE, 2),
                ms=round((time.time() - t) * 1000))
        if kind in (4, 5):
            turn = raw = None
            parts = []


if __name__ == "__main__":
    main()
