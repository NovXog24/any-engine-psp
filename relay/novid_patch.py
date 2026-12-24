"""Only what changed.  A picture for the PSP is mostly the one before: letters
appear, a page moves up, a video plays in one corner.  This finds the blocks
(16 x 16, the picture chip's own size) that are new, packs only those into a
small JPEG, and says which others only moved.  novid_live.py uses it for apps
that ask for it ("patch 1", from 6.3 on); stream.c puts the picture together.

A patch: 64 bytes, one bit for each of the 30 x 17 blocks: comes in the JPEG
         64 bytes, the same: is a piece of the picture before, moved
         2 x int16: from how far (x, y) a moved block comes
         uint16: the number of the picture that all this belongs onto
         58 bytes nothing, then the JPEG: 480 wide, the new blocks in rows
"""
import collections
import io
import struct

W, H, SIDE = 480, 272, 16
COLS, ROWS = W // SIDE, H // SIDE
BLOCKS = COLS * ROWS
HEAD = 192
FIXED = HEAD + 620                 # bytes of a patch that are always there
MOST = 420                         # more new blocks than these: a whole one
SURE = 3                           # a smaller difference cannot be seen
FINE_Q, FIRST_Q, LOW_Q = 88, 85, 22
# how the size of a JPEG grows with its quality (1 = at 50), measured
CURVE = ((22, .63), (30, .75), (40, .89), (50, 1.0), (60, 1.13), (70, 1.33),
         (78, 1.57), (85, 1.88), (90, 2.27), (94, 2.8))
SEEN = [0] * SURE + [255] * (256 - SURE)


def grows(q):
    for (a, x), (b, y) in zip(CURVE, CURVE[1:]):
        if q <= b:
            return x + (y - x) * (max(q, a) - a) / (b - a)
    return CURVE[-1][1]


def differ(a, b):
    """One byte for each block: 0 when nobody could see a difference."""
    from PIL import ImageChops
    r, g, c = ImageChops.difference(a, b).split()
    m = ImageChops.lighter(ImageChops.lighter(r, g), c)
    return m.point(SEEN).reduce(SIDE).tobytes()


def bits(blocks):
    got = bytearray(64)
    for i in blocks:
        got[i >> 3] |= 1 << (i & 7)
    return bytes(got)


def _mask(blocks):
    """White where these blocks are."""
    from PIL import Image
    small = bytearray(BLOCKS)
    for i in blocks:
        small[i] = 255
    return Image.frombytes("L", (COLS, ROWS), bytes(small)).resize(
        (W, H), Image.Resampling.NEAREST)


def scrolled(old, new):
    """How many lines further down in the old picture the new one's lines
    were (0: it did not scroll).  Lines that exist only once decide."""
    votes, third = collections.Counter(), W  # bytes: a third of a line
    for x in range(0, 3 * W, third):
        where = {}
        for y in range(H):
            line = old[y * 3 * W + x:y * 3 * W + x + third]
            where[line] = -1 if line in where else y
        for y in range(H):
            at = where.get(new[y * 3 * W + x:y * 3 * W + x + third], -1)
            if at >= 0 and at != y:
                votes[at - y] += 1
    if not votes:
        return 0
    by, n = votes.most_common(1)[0]
    return by if n >= 24 else 0


class Patches:
    """What the PSP shows, and what brings it up to date."""

    def __init__(self):
        self.has = None                    # its picture, as it was here
        self.good = [0] * BLOCKS           # the quality of each block there
        self.each = 45.0                   # bytes a block needs at 50
        self.new = self.moved = 0          # of the last patch, for the log

    def lost(self):
        """The PSP cannot go on from what it has: the next one is whole."""
        self.has = None

    def whole(self, image, quality, size=0):
        """A whole picture goes out instead."""
        self.has = image
        self.good = [int(quality)] * BLOCKS
        if size:
            self._learn(size, BLOCKS, quality)

    def _learn(self, size, blocks, q):
        each = min(400.0, max(4.0, (size - 620) / (blocks * grows(q))))
        self.each += (each - self.each) * 0.3

    def quality(self, want, blocks=BLOCKS, best=FIRST_Q, lowest=LOW_Q):
        """The best one with which so many blocks fit into `want` bytes."""
        room, q = max(400.0, want - FIXED) / (blocks * self.each), best
        while q > lowest and grows(q) > room:
            q -= 3
        return max(q, lowest)

    def poor(self):
        """Something could look better."""
        return self.has is not None and min(self.good) < FINE_Q

    def pack(self, image, want, before):
        """The patch that makes `image` of the PSP's picture, in about `want`
        bytes; b"" when it is the same, None when a whole one is better.
        `before`: the number of the picture that went out last."""
        from PIL import Image
        if self.has is None:
            return None
        diff = differ(self.has, image)
        new = [i for i in range(BLOCKS) if diff[i]]
        if not new:
            return b""
        by, moved = 0, []
        if len(new) > 60:                  # did the page move?
            by = scrolled(self.has.tobytes(), image.tobytes())
        if by:
            old = Image.new("RGB", (W, H))
            old.paste(self.has, (0, -by))
            left = differ(old, image)
            for i in new:
                y = i // COLS * SIDE + by
                if not left[i] and 0 <= y <= H - SIDE:
                    moved.append(i)
            gone = set(moved)
            new = [i for i in new if i not in gone]
        if len(new) > MOST:
            return None
        q = self.quality(want, len(new) or 1)
        was = list(self.good)
        for i in moved:                    # a moved block takes its quality
            y = i // COLS * SIDE + by      # along: that of the worse half
            a = (y // SIDE) * COLS + i % COLS
            b = min(BLOCKS - COLS, (y + SIDE - 1) // SIDE * COLS) + i % COLS
            self.good[i] = min(was[a], was[b])
        spare = int((want - FIXED - len(new) * self.each * grows(q)) /
                    (self.each * grows(q)) / 2)
        if new and spare > 8:              # room left: something old, better
            old = sorted((self.good[i], i) for i in range(BLOCKS)
                         if not diff[i] and self.good[i] < q - 15)
            new += [i for _, i in old[:min(spare, 60)]]
        return self._made(image, sorted(new), moved, by, q, before)

    def finer(self, want, before):
        """Nothing moves: the worst blocks once more, better.  b"": all of
        them are good."""
        if self.has is None:
            return b""
        poor = sorted((g, i) for i, g in enumerate(self.good) if g < FINE_Q)
        n = int((want - FIXED) / (self.each * grows(FINE_Q)))
        new = sorted(i for _, i in poor[:max(20, n)])
        return self._made(self.has, new, [], 0, FINE_Q, before) if new else b""

    def _made(self, image, new, moved, by, q, before):
        from PIL import Image
        out = [bits(new), bits(moved), struct.pack("<hhH", 0, by, before),
               bytes(HEAD - 134)]
        if new:
            strip = Image.new("RGB", (W, (len(new) + COLS - 1) // COLS * SIDE))
            at = 0
            while at < len(new):           # neighbours go in one piece
                n, i = 1, new[at]
                while at + n < len(new) and new[at + n] == i + n and \
                        (i + n) % COLS and (at + n) % COLS:
                    n += 1
                x, y = i % COLS * SIDE, i // COLS * SIDE
                strip.paste(image.crop((x, y, x + n * SIDE, y + SIDE)),
                            (at % COLS * SIDE, at // COLS * SIDE))
                at += n
            data = io.BytesIO()
            strip.save(data, "JPEG", quality=int(q), subsampling="4:2:0")
            data = data.getvalue()
            out.append(data)
            self._learn(len(data), len(new), q)
            for i in new:
                self.good[i] = int(q)
        # what went out, nothing else: a difference too small to be sent
        # stays one, or a slow change would never get there
        if moved:
            old = Image.new("RGB", (W, H))
            old.paste(self.has, (0, -by))
            self.has = Image.composite(old, self.has, _mask(moved))
        self.has = Image.composite(image, self.has, _mask(new)) if new \
            else self.has
        self.new, self.moved = len(new), len(moved)
        return b"".join(out)


def put_together(before, patch):
    """What the PSP makes of it (stream.c does the same); for the tests."""
    from PIL import Image
    a, b = patch[:64], patch[64:128]
    dx, dy, _ = struct.unpack_from("<hhH", patch, 128)
    out, at = before.copy(), 0
    strip = Image.open(io.BytesIO(patch[HEAD:])).convert("RGB") \
        if len(patch) > HEAD else None
    for i in range(BLOCKS):
        x, y = i % COLS * SIDE, i // COLS * SIDE
        if a[i >> 3] >> (i & 7) & 1:
            sx, sy = at % COLS * SIDE, at // COLS * SIDE
            out.paste(strip.crop((sx, sy, sx + SIDE, sy + SIDE)), (x, y))
            at += 1
        elif b[i >> 3] >> (i & 7) & 1:
            out.paste(before.crop((x + dx, y + dy, x + dx + SIDE,
                                   y + dy + SIDE)), (x, y))
    return out
