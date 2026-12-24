"""PC-AI.html: Silence on the memory card, and on phones.

One file on the card opens in the browser of any computer and talks to this
one over the home Wi-Fi or the Toughbook's own.  A page from a card cannot
have a certificate for an address at home, so it locks every word itself:
XSalsa20-Poly1305 (secretbox of NaCl) with a key that only this card has.
What comes out is Silence's quick lane: general questions, web search, the
owner's AI models.  Nothing personal, and nothing can be changed through it.

    python novid_card.py fetch            the two open parts of the page
    python novid_card.py page <file>      write a page with a key of its own
    python novid_live.py list | remove <id>      who may; take a key back
"""
import base64
import hashlib
import io
import json
import os
import re
import secrets
import struct
import tarfile
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
M = 0xffffffff
SIGMA = struct.unpack("<4I", b"expand 32-byte k")

# ---- XSalsa20-Poly1305 ----------------------------------------------------


def _rounds(k, n):
    """Salsa20's 20 rounds.  k: 8 words of the key, n: the 4 other words."""
    x0, x5, x10, x15 = SIGMA
    x1, x2, x3, x4, x11, x12, x13, x14 = k
    x6, x7, x8, x9 = n
    for _ in range(10):
        a = x0 + x12 & M; x4 ^= (a << 7 | a >> 25) & M
        a = x5 + x1 & M; x9 ^= (a << 7 | a >> 25) & M
        a = x10 + x6 & M; x14 ^= (a << 7 | a >> 25) & M
        a = x15 + x11 & M; x3 ^= (a << 7 | a >> 25) & M
        a = x4 + x0 & M; x8 ^= (a << 9 | a >> 23) & M
        a = x9 + x5 & M; x13 ^= (a << 9 | a >> 23) & M
        a = x14 + x10 & M; x2 ^= (a << 9 | a >> 23) & M
        a = x3 + x15 & M; x7 ^= (a << 9 | a >> 23) & M
        a = x8 + x4 & M; x12 ^= (a << 13 | a >> 19) & M
        a = x13 + x9 & M; x1 ^= (a << 13 | a >> 19) & M
        a = x2 + x14 & M; x6 ^= (a << 13 | a >> 19) & M
        a = x7 + x3 & M; x11 ^= (a << 13 | a >> 19) & M
        a = x12 + x8 & M; x0 ^= (a << 18 | a >> 14) & M
        a = x1 + x13 & M; x5 ^= (a << 18 | a >> 14) & M
        a = x6 + x2 & M; x10 ^= (a << 18 | a >> 14) & M
        a = x11 + x7 & M; x15 ^= (a << 18 | a >> 14) & M
        a = x0 + x3 & M; x1 ^= (a << 7 | a >> 25) & M
        a = x5 + x4 & M; x6 ^= (a << 7 | a >> 25) & M
        a = x10 + x9 & M; x11 ^= (a << 7 | a >> 25) & M
        a = x15 + x14 & M; x12 ^= (a << 7 | a >> 25) & M
        a = x1 + x0 & M; x2 ^= (a << 9 | a >> 23) & M
        a = x6 + x5 & M; x7 ^= (a << 9 | a >> 23) & M
        a = x11 + x10 & M; x8 ^= (a << 9 | a >> 23) & M
        a = x12 + x15 & M; x13 ^= (a << 9 | a >> 23) & M
        a = x2 + x1 & M; x3 ^= (a << 13 | a >> 19) & M
        a = x7 + x6 & M; x4 ^= (a << 13 | a >> 19) & M
        a = x8 + x11 & M; x9 ^= (a << 13 | a >> 19) & M
        a = x13 + x12 & M; x14 ^= (a << 13 | a >> 19) & M
        a = x3 + x2 & M; x0 ^= (a << 18 | a >> 14) & M
        a = x4 + x7 & M; x5 ^= (a << 18 | a >> 14) & M
        a = x9 + x8 & M; x10 ^= (a << 18 | a >> 14) & M
        a = x14 + x13 & M; x15 ^= (a << 18 | a >> 14) & M
    return (x0, x1, x2, x3, x4, x5, x6, x7, x8, x9, x10, x11, x12, x13, x14,
            x15)


def _stream(key, nonce, length):
    """`length` bytes of XSalsa20's stream for a 24-byte nonce."""
    x = _rounds(struct.unpack("<8I", key), struct.unpack("<4I", nonce[:16]))
    k = (x[0], x[5], x[10], x[15], x[6], x[7], x[8], x[9])
    n = struct.unpack("<2I", nonce[16:])
    out, pack = [], struct.Struct("<16I").pack
    for i in range((length + 63) // 64):
        given = (SIGMA[0], *k[:4], SIGMA[1], *n, i & M, i >> 32, SIGMA[2],
                 *k[4:], SIGMA[3])
        x = _rounds(k, (*n, i & M, i >> 32))
        out.append(pack(*[a + b & M for a, b in zip(x, given)]))
    return b"".join(out)[:length]


def _tag(key, data):
    """Poly1305."""
    r = int.from_bytes(key[:16], "little") & 0x0ffffffc0ffffffc0ffffffc0fffffff
    a, p = 0, (1 << 130) - 5
    for i in range(0, len(data), 16):
        a = (a + int.from_bytes(data[i:i + 16] + b"\1", "little")) * r % p
    return ((a + int.from_bytes(key[16:], "little")) & ((1 << 128) - 1)
            ).to_bytes(16, "little")


def _xor(a, b):
    return (int.from_bytes(a, "little") ^ int.from_bytes(b, "little")
            ).to_bytes(len(a), "little")


def seal(key, text, nonce=None):
    """-> nonce + tag + locked text (NaCl's secretbox after the nonce)"""
    nonce = nonce or secrets.token_bytes(24)
    s = _stream(key, nonce, 32 + len(text))
    locked = _xor(text, s[32:])
    return nonce + _tag(s[:32], locked) + locked


def unseal(key, sealed):
    """The text, or None when it was not locked with this key."""
    if len(sealed) < 40:
        return None
    nonce, tag, locked = sealed[:24], sealed[24:40], sealed[40:]
    if not secrets.compare_digest(_tag(_stream(key, nonce, 32), locked), tag):
        return None
    return _xor(locked, _stream(key, nonce, 32 + len(locked))[32:])


# ---- visits ---------------------------------------------------------------

class Refused(Exception):
    """This key is not, or no longer, good."""


class Again(Exception):
    """The page has to say hello again."""


class Cards:
    """The pages with a key, and their visits.  A visit begins with a hello
    that only the real computer can answer, and each message in it has a
    number, so nothing that was overheard can be sent a second time."""
    LASTS, MOST = 12 * 3600, 200

    def __init__(self, keys):
        self.keys, self.visits, self.lock = keys, {}, threading.Lock()
        self.busy = threading.Semaphore(3)

    def both(self, ident):
        """(key for what comes in, key for what goes out)"""
        key = self.keys.key_for(ident) if re.fullmatch(
            r"card-[0-9a-f]{8}", ident) else b""
        if not key:
            raise Refused("no such card")
        return [hashlib.sha512(w + key).digest()[:32]
                for w in (b"from the card", b"to the card")]

    def line(self, ident, what):
        """One locked line for the page."""
        text = json.dumps(what, separators=(",", ":")).encode()
        return base64.b64encode(seal(self.both(ident)[1], text)) + b"\n"

    def hello(self, ident, said, about):
        if not re.fullmatch(r"[A-Za-z0-9_-]{16,64}", said):
            raise Refused("bad hello")
        visit, now = secrets.token_urlsafe(16), time.monotonic()
        line = self.line(ident, dict(about, said=said, visit=visit))
        with self.lock:
            for v in [v for v, (_, _, t) in self.visits.items()
                      if now - t > self.LASTS]:
                del self.visits[v]
            while len(self.visits) >= self.MOST:
                del self.visits[min(self.visits, key=lambda v:
                                    self.visits[v][2])]
            self.visits[visit] = [ident, 0, now]
        return line

    def take(self, ident, body):
        """What the page says, unlocked and checked: (words, sound)."""
        try:
            text = unseal(self.both(ident)[0],
                          base64.b64decode(body, validate=True))
            text, _, sound = (text or b"").partition(b"\n")
            d = json.loads(text)
            visit, number = str(d["visit"]), int(d["n"])
        except (ValueError, TypeError, KeyError):
            raise Refused("not locked with this card's key") from None
        with self.lock:
            v = self.visits.get(visit)
            if not v or v[0] != ident or number <= v[1]:
                raise Again("say hello first")
            v[1], v[2] = number, time.monotonic()
        return d, sound

    def key_of(self, owner):
        """(id, key) of the page on this device's card, made once."""
        with self.lock:
            ident = self.keys.named(owner)
            return ident or self.keys.add(owner, "card")[0]


# ---- a QR code (byte mode, level M, up to 106 characters) -------------------

_QR = {1: (1, 16, 10), 2: (1, 28, 16), 3: (1, 44, 26), 4: (2, 32, 18),
       5: (2, 43, 24), 6: (4, 27, 16)}      # blocks, data and check bytes each


def _check_bytes(data, n):
    exp, log, x = [0] * 512, [0] * 256, 1
    for i in range(255):
        exp[i] = exp[i + 255] = x
        log[x] = i
        x = x << 1 ^ (0x11d if x > 127 else 0)
    gen = [1]
    for i in range(n):
        gen = [(gen[j] if j < len(gen) else 0) ^ (
            exp[log[gen[j - 1]] + i] if j and gen[j - 1] else 0)
            for j in range(len(gen) + 1)]
    rest = list(data) + [0] * n
    for i in range(len(data)):
        if rest[i]:
            for j, g in enumerate(gen):
                if g:
                    rest[i + j] ^= exp[log[rest[i]] + log[g]] if j else 0
            rest[i] = 0
    return rest[-n:]


def qr(text):
    """The dark squares as rows of 0 and 1."""
    raw = text.encode()
    v = next((v for v, (b, d, _) in _QR.items() if b * d >= len(raw) + 2), 0)
    if not v:
        raise ValueError("too long for a QR code")
    blocks, size, check = _QR[v]
    bits = "0100" + format(len(raw), "08b") + "".join(
        format(b, "08b") for b in raw) + "0000"
    bits = bits[:blocks * size * 8]
    bits += "0" * (-len(bits) % 8)
    data = [int(bits[i:i + 8], 2) for i in range(0, len(bits), 8)]
    data += [(236, 17)[i % 2] for i in range(blocks * size - len(data))]
    parts = [data[i * size:(i + 1) * size] for i in range(blocks)]
    checks = [_check_bytes(p, check) for p in parts]
    out = [p[i] for i in range(size) for p in parts] + \
        [c[i] for i in range(check) for c in checks]
    stream = "".join(format(b, "08b") for b in out) + "0" * 7
    n = 17 + 4 * v
    grid = [[None] * n for _ in range(n)]

    def put(y, x, dark):
        if 0 <= y < n and 0 <= x < n:
            grid[y][x] = int(dark)
    for cy, cx in ((3, 3), (3, n - 4), (n - 4, 3)):
        for dy in range(-4, 5):
            for dx in range(-4, 5):
                put(cy + dy, cx + dx, max(abs(dy), abs(dx)) in (0, 1, 3))
    if v > 1:
        for dy in range(-2, 3):
            for dx in range(-2, 3):
                put(n - 7 + dy, n - 7 + dx, max(abs(dy), abs(dx)) != 1)
    for i in range(8, n - 8):
        grid[6][i] = grid[i][6] = 1 - i % 2
    spots = [(8, i) for i in (0, 1, 2, 3, 4, 5, 7, 8)] + [
        (i, 8) for i in (7, 5, 4, 3, 2, 1, 0)]
    twins = [(n - 1 - i, 8) for i in range(7)] + [
        (8, n - 8 + i) for i in range(8)]
    for y, x in spots + twins:
        grid[y][x] = 0
    grid[n - 8][8] = 1
    free, up, x = [], True, n - 1
    while x > 0:
        x -= x == 6
        for y in (range(n - 1, -1, -1) if up else range(n)):
            free += [(y, x - i) for i in (0, 1) if grid[y][x - i] is None]
        up, x = not up, x - 2
    masks = (lambda y, x: (y + x) % 2, lambda y, x: y % 2,
             lambda y, x: x % 3, lambda y, x: (y + x) % 3,
             lambda y, x: (y // 2 + x // 3) % 2,
             lambda y, x: y * x % 2 + y * x % 3,
             lambda y, x: (y * x % 2 + y * x % 3) % 2,
             lambda y, x: ((y + x) % 2 + y * x % 3) % 2)
    best = None
    for m, flip in enumerate(masks):
        g = [row[:] for row in grid]
        for (y, x), b in zip(free, stream):
            g[y][x] = int(b) ^ (not flip(y, x))
        f = m << 10                        # level M is 00
        for i in range(4, -1, -1):
            f ^= 0x537 << i if f >> 10 + i & 1 else 0
        f = (m << 10 | f) ^ 0x5412
        for i in range(15):
            for y, x in (spots[i], twins[i]):
                g[y][x] = f >> 14 - i & 1
        score = _ugly(g, n)
        if best is None or score < best[0]:
            best = (score, g)
    return best[1]


def _ugly(g, n):
    total = 0
    for rows in (g, list(zip(*g))):
        for row in rows:
            s = "".join(map(str, row))
            total += sum(len(r) - 2 for r in re.findall(r"0{5,}|1{5,}", s))
            total += 40 * sum(s.startswith(p, i) for i in range(n - 10)
                              for p in ("10111010000", "00001011101"))
    total += 3 * sum(g[y][x] == g[y][x + 1] == g[y + 1][x] == g[y + 1][x + 1]
                     for y in range(n - 1) for x in range(n - 1))
    dark = sum(map(sum, g)) * 100 // (n * n)
    return total + 10 * (abs(dark - 50) // 5)


def qr_svg(text):
    g = qr(text)
    n = len(g)
    path = "".join("M%d %dh%dv1h-%dz" % (m.start(), y, len(m[0]), len(m[0]))
                   for y, row in enumerate(g)
                   for m in re.finditer("1+", "".join(map(str, row))))
    return ('<svg viewBox="-4 -4 %d %d" role="img" aria-label="Code for the '
            'camera of your phone"><path fill="#fff" d="M-4-4h%dv%dh-%dz"/>'
            '<path d="%s"/></svg>' % (n + 8, n + 8, n + 8, n + 8, n + 8, path))


# ---- the page ---------------------------------------------------------------

PARTS = {                                  # both open and free to pass on
    "nacl.js": ("https://registry.npmjs.org/tweetnacl/-/tweetnacl-1.0.3.tgz",
                "package/nacl-fast.min.js", "@NACL@"),
    "lexend.woff2": ("https://registry.npmjs.org/@fontsource-variable/lexend/"
                     "-/lexend-5.3.1.tgz",
                     "package/files/lexend-latin-wght-normal.woff2", "@FONT@")}
# sha256 of these two public files, exactly as they were tested; not a secret
WANT = {"nacl.js": "3ec535c004aeeb225785d8e93fb33bf99f52e399bd7dfc01969b5629baea5131", "lexend.woff2": "b7e7538f59bff1812841d7627f8e49e70fe86438f9f7b397a028c0d05301c874"}


def fetch(folder):
    """The locking library and the typeface, from npm's public registry, and
    only if they are exactly the ones this page was tested with."""
    import urllib.request
    from relay import site_tls
    os.makedirs(folder, exist_ok=True)
    for name, (url, inside, _) in PARTS.items():
        with urllib.request.urlopen(url, timeout=60,
                                    context=site_tls()) as r:
            packed = r.read(4 << 20)
        with tarfile.open(fileobj=io.BytesIO(packed), mode="r:gz") as t:
            data = t.extractfile(inside).read()
        if hashlib.sha256(data).hexdigest() != WANT[name]:
            raise ValueError(name + " is not the file that was tested")
        with open(os.path.join(folder, name), "wb") as f:
            f.write(data)
        print(name, len(data), "bytes, as tested")


def page(folder, card=None):
    """The whole page as bytes.  card: {"id", "key" (bytes), "hosts"} for the
    memory card; None for phones, which have theirs behind the # of the
    address."""
    with open(os.path.join(folder, "page.html"), encoding="utf-8") as f:
        text = f.read()
    with open(os.path.join(folder, "nacl.js"), encoding="utf-8") as f:
        text = text.replace("@NACL@", f.read().replace("</", "<\\/"))
    with open(os.path.join(folder, "lexend.woff2"), "rb") as f:
        text = text.replace("@FONT@", base64.b64encode(f.read()).decode())
    data, phones = "null", ""
    if card:
        key = base64.urlsafe_b64encode(card["key"]).decode().rstrip("=")
        data = json.dumps({"id": card["id"], "key": key,
                           "hosts": card["hosts"]})
        for name, host in card["phones"]:
            url = "http://%s/pc-ai#%s.%s" % (host, card["id"], key)
            phones += ('<figure><a href="%s">%s</a><figcaption>%s'
                       '</figcaption></figure>' % (url, qr_svg(url), name))
    return text.replace("@CARD@", data).replace("@PHONES@", phones).encode()


if __name__ == "__main__":                 # once, when it is installed
    fetch(os.path.join(os.path.dirname(os.path.abspath(__file__)), "card"))
