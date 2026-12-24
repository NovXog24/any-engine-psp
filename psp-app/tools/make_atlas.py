#!/usr/bin/env python3
"""Bake fonts + UI sprites into one 512x512 alpha atlas -> src/atlas.h"""
import sys, math
from PIL import Image, ImageDraw, ImageFont, ImageFilter

OUT = sys.argv[1]
W = H = 512
atlas = Image.new("L", (W, H), 0)
cx = cy = 2; rowh = 0
PAD = 3

def place(img):
    global cx, cy, rowh
    w, h = img.size
    if cx + w + PAD > W:
        cx = 2; cy += rowh + PAD; rowh = 0
    if cy + h > H:
        raise SystemExit("atlas full")
    atlas.paste(img, (cx, cy))
    r = (cx, cy, w, h)
    cx += w + PAD; rowh = max(rowh, h)
    return r

IN = "/usr/share/fonts/opentype/inter/"
JB = "/usr/share/fonts/truetype/jetbrains-mono/"
FONTS = [
    ("F_SMALL", IN + "Inter-SemiBold.otf", 10),
    ("F_BODY",  IN + "Inter-Medium.otf", 12),
    ("F_HEAD",  IN + "Inter-Bold.otf", 15),
    ("F_BIG",   IN + "InterDisplay-Bold.otf", 30),
    ("F_MONO",  JB + "JetBrainsMono-Medium.ttf", 10),
    ("F_TITLE", IN + "InterDisplay-Black.otf", 20),
    ("F_KEY",   IN + "Inter-Bold.otf", 13),
]

# ---- sprites (drawn at 4x, downsampled for clean anti-aliasing) ----
def ss(size, fn, scale=4):
    big = Image.new("L", (size * scale, size * scale), 0)
    d = ImageDraw.Draw(big)
    fn(d, size * scale, scale)
    return big.resize((size, size), Image.LANCZOS)

sprites = {}
white = Image.new("L", (8, 8), 255)
sprites["WHITE"] = place(white)
sprites["DISC"] = place(ss(32, lambda d, s, k: d.ellipse((0, 0, s - 1, s - 1), fill=255)))
sprites["RING"] = place(ss(32, lambda d, s, k: d.ellipse((k, k, s - 1 - k, s - 1 - k), outline=255, width=2 * k)))
g = Image.new("L", (64, 64), 0)
for y in range(64):
    for x in range(64):
        r = math.hypot(x - 31.5, y - 31.5) / 32.0
        g.putpixel((x, y), int(255 * max(0.0, 1 - r) ** 2.2))
sprites["GLOW"] = place(g)
sprites["THINRING"] = place(ss(64, lambda d, s, k: d.ellipse((2 * k, 2 * k, s - 1 - 2 * k, s - 1 - 2 * k), outline=255, width=int(2.5 * k))))
def sparkle(d, s, k):
    c = s / 2
    pts = []
    for i in range(16):
        a = math.pi * 2 * i / 16 - math.pi / 2
        r = c * (0.98 if i % 4 == 0 else (0.13 if i % 2 else 0.22))
        pts.append((c + r * math.cos(a), c + r * math.sin(a)))
    d.polygon(pts, fill=255)
sprites["SPARKLE"] = place(ss(32, sparkle))
def hexo(d, s, k):
    c = s / 2; r = c * 0.9
    pts = [(c + r * math.cos(math.pi / 3 * i), c + r * math.sin(math.pi / 3 * i)) for i in range(6)]
    d.polygon(pts, outline=255, width=int(1.6 * k))
sprites["HEX"] = place(ss(32, hexo))
def blob(d, s, k):
    c = s / 2
    pts = []
    for i in range(48):
        a = math.pi * 2 * i / 48
        r = c * (0.78 + 0.12 * math.sin(3 * a) + 0.07 * math.cos(5 * a + 1))
        pts.append((c + r * math.cos(a), c + r * math.sin(a)))
    d.polygon(pts, fill=255)
sprites["BLOB"] = place(ss(64, blob))

def icon(name, fn, size=16):
    sprites[name] = place(ss(size, fn))

def cross(d, s, k):
    w = int(s * 0.13)
    m = s * 0.22
    d.line((m, m, s - m, s - m), fill=255, width=w)
    d.line((s - m, m, m, s - m), fill=255, width=w)
def circ(d, s, k):
    m = s * 0.18
    d.ellipse((m, m, s - m, s - m), outline=255, width=int(s * 0.12))
def tri(d, s, k):
    m = s * 0.16
    d.polygon([(s / 2, m), (s - m, s - m * 1.2), (m, s - m * 1.2)], outline=255, width=int(s * 0.11))
def sq(d, s, k):
    m = s * 0.2
    d.rectangle((m, m, s - m, s - m), outline=255, width=int(s * 0.11))
def check(d, s, k):
    d.line((s * .2, s * .52, s * .42, s * .74, s * .82, s * .28), fill=255, width=int(s * .14), joint="curve")
def lock(d, s, k):
    d.rounded_rectangle((s * .2, s * .45, s * .8, s * .88), radius=s * .08, fill=255)
    d.arc((s * .3, s * .14, s * .7, s * .62), 180, 360, fill=255, width=int(s * .1))
    d.line((s * .3, s * .38, s * .3, s * .47), fill=255, width=int(s * .1))
    d.line((s * .7, s * .38, s * .7, s * .47), fill=255, width=int(s * .1))
def chev(d, s, k):
    d.line((s * .38, s * .22, s * .64, s * .5, s * .38, s * .78), fill=255, width=int(s * .13), joint="curve")
def shield(d, s, k):
    d.polygon([(s * .5, s * .08), (s * .86, s * .22), (s * .8, s * .62), (s * .5, s * .92), (s * .2, s * .62), (s * .14, s * .22)], fill=255)
def card(d, s, k):
    d.polygon([(s * .22, s * .1), (s * .64, s * .1), (s * .8, s * .26), (s * .8, s * .9), (s * .22, s * .9)], outline=255, width=int(s * .09))
    for i in range(3):
        y = s * (.3 + i * .14)
        d.line((s * .38, y, s * .44, y), fill=255, width=int(s * .07))
def laptop(d, s, k):
    d.rounded_rectangle((s * .18, s * .2, s * .82, s * .66), radius=s * .05, outline=255, width=int(s * .09))
    d.rectangle((s * .06, s * .72, s * .94, s * .8), fill=255)
def psp(d, s, k):
    d.rounded_rectangle((s * .04, s * .28, s * .96, s * .72), radius=s * .2, outline=255, width=int(s * .08))
    d.rectangle((s * .3, s * .36, s * .7, s * .64), fill=255)
def bolt(d, s, k):
    d.polygon([(s * .56, s * .06), (s * .2, s * .56), (s * .46, s * .56), (s * .4, s * .94), (s * .8, s * .42), (s * .54, s * .42)], fill=255)
def nowifi(d, s, k):
    for i, r in enumerate((.42, .28)):
        d.arc((s * (.5 - r), s * (.62 - r), s * (.5 + r), s * (.62 + r)), 215, 325, fill=255, width=int(s * .08))
    d.ellipse((s * .44, s * .62, s * .56, s * .74), fill=255)
    d.line((s * .14, s * .14, s * .86, s * .86), fill=255, width=int(s * .09))
def refresh(d, s, k):
    d.arc((s * .18, s * .18, s * .82, s * .82), 40, 330, fill=255, width=int(s * .11))
    d.polygon([(s * .86, s * .18), (s * .86, s * .48), (s * .58, s * .36)], fill=255)

for n, f in [("I_CROSS", cross), ("I_CIRCLE", circ), ("I_TRI", tri), ("I_SQUARE", sq),
             ("I_CHECK", check), ("I_LOCK", lock), ("I_CHEV", chev), ("I_SHIELD", shield),
             ("I_CARD", card), ("I_LAPTOP", laptop), ("I_PSP", psp), ("I_BOLT", bolt),
             ("I_NOWIFI", nowifi), ("I_REFRESH", refresh),
             ("I_NOTE", lambda d, s, k: (d.rounded_rectangle((s*.18, s*.1, s*.82, s*.9), radius=s*.08, outline=255, width=int(s*.09)), [d.line((s*.32, s*(.32+i*.16), s*.68, s*(.32+i*.16)), fill=255, width=int(s*.07)) for i in range(3)])),
             ("I_PEN", lambda d, s, k: (d.polygon([(s*.72, s*.1), (s*.9, s*.28), (s*.36, s*.82), (s*.12, s*.88), (s*.18, s*.64)], fill=255))),
             ("I_SPRAY", lambda d, s, k: [d.ellipse((s*x-s*.06, s*y-s*.06, s*x+s*.06, s*y+s*.06), fill=255) for x, y in [(.5,.5),(.3,.35),(.7,.3),(.25,.68),(.68,.72),(.5,.2),(.82,.52),(.18,.5),(.45,.82)]]),
             ("I_RAINBOW", lambda d, s, k: [d.arc((s*(.1+i*.09), s*(.25+i*.09), s*(.9-i*.09), s*(1.05-i*.09)), 180, 360, fill=255, width=int(s*.07)) for i in range(3)]),
             ("I_BUBBLE", lambda d, s, k: [d.ellipse((s*x-s*r, s*y-s*r, s*x+s*r, s*y+s*r), outline=255, width=int(s*.07)) for x, y, r in [(.38,.6,.26),(.72,.32,.18),(.76,.76,.12)]]),
             ("I_ERASER", lambda d, s, k: (d.polygon([(s*.12, s*.6), (s*.5, s*.2), (s*.88, s*.58), (s*.55, s*.9), (s*.38, s*.9)], outline=255, width=int(s*.08)), d.line((s*.3, s*.42, s*.68, s*.78), fill=255, width=int(s*.08)))),
             ("I_MIRROR", lambda d, s, k: (d.line((s*.5, s*.08, s*.5, s*.92), fill=255, width=int(s*.06)), d.polygon([(s*.42, s*.25), (s*.42, s*.75), (s*.1, s*.75)], fill=255), d.polygon([(s*.58, s*.25), (s*.58, s*.75), (s*.9, s*.75)], outline=255, width=int(s*.06)))),
             ("I_NEON", lambda d, s, k: (d.ellipse((s*.2, s*.2, s*.8, s*.8), outline=255, width=int(s*.1)), d.ellipse((s*.4, s*.4, s*.6, s*.6), fill=255))),
             ("I_PALETTE", lambda d, s, k: (d.ellipse((s*.08, s*.12, s*.92, s*.88), outline=255, width=int(s*.09)), [d.ellipse((s*x-s*.07, s*y-s*.07, s*x+s*.07, s*y+s*.07), fill=255) for x, y in [(.32,.36),(.52,.28),(.7,.42),(.36,.6)]]))]:
    icon(n, f, 24)

# ---- fonts ----
fontdata = []
for fname, path, size in FONTS:
    f = ImageFont.truetype(path, size)
    asc, desc = f.getmetrics()
    glyphs = []
    for c in range(32, 127):
        ch = chr(c)
        adv = f.getlength(ch)
        l, t, r, b = f.getbbox(ch, anchor="ls")
        if r - l <= 0 or b - t <= 0:
            glyphs.append((0, 0, 0, 0, 0, 0, adv)); continue
        im = Image.new("L", (r - l, b - t), 0)
        ImageDraw.Draw(im).text((-l, -t), ch, font=f, fill=255, anchor="ls")
        x, y, w, h = place(im)
        glyphs.append((x, y, w, h, l, t, adv))
    fontdata.append((fname, size, asc, desc, glyphs))

# ---- v4 icons (placed after the fonts so the v3 layout above stays byte-identical) ----
def wifi(d, s, k):
    for r in (.42, .29, .16):
        d.arc((s * (.5 - r), s * (.7 - r), s * (.5 + r), s * (.7 + r)), 225, 315, fill=255, width=int(s * .085))
    d.ellipse((s * .43, s * .66, s * .57, s * .8), fill=255)
def chat(d, s, k):
    d.rounded_rectangle((s * .08, s * .14, s * .92, s * .7), radius=s * .16, outline=255, width=int(s * .085))
    d.polygon([(s * .26, s * .66), (s * .44, s * .66), (s * .22, s * .9)], fill=255)
    for x in (.32, .5, .68):
        d.ellipse((s * (x - .055), s * .37, s * (x + .055), s * .48), fill=255)
def globe(d, s, k):
    w = int(s * .075)
    d.ellipse((s * .08, s * .08, s * .92, s * .92), outline=255, width=w)
    d.ellipse((s * .3, s * .08, s * .7, s * .92), outline=255, width=w)
    d.line((s * .1, s * .5, s * .9, s * .5), fill=255, width=w)
    d.arc((s * .14, s * -.12, s * .86, s * .42), 30, 150, fill=255, width=w)
    d.arc((s * .14, s * .58, s * .86, s * 1.12), 210, 330, fill=255, width=w)
def gamepad(d, s, k):
    d.rounded_rectangle((s * .04, s * .26, s * .96, s * .78), radius=s * .24, outline=255, width=int(s * .08))
    d.rectangle((s * .2, s * .47, s * .4, s * .55), fill=255)
    d.rectangle((s * .26, s * .41, s * .34, s * .61), fill=255)
    d.ellipse((s * .62, s * .38, s * .72, s * .48), fill=255)
    d.ellipse((s * .72, s * .5, s * .82, s * .6), fill=255)
def music(d, s, k):
    d.polygon([(s * .36, s * .14), (s * .86, s * .06), (s * .86, s * .2), (s * .36, s * .28)], fill=255)
    d.rectangle((s * .33, s * .2, s * .41, s * .74), fill=255)
    d.rectangle((s * .8, s * .12, s * .88, s * .64), fill=255)
    d.ellipse((s * .1, s * .62, s * .41, s * .86), fill=255)
    d.ellipse((s * .57, s * .52, s * .88, s * .76), fill=255)
def gear(d, s, k):
    c = s / 2
    pts = []
    for i in range(64):
        a = math.pi * 2 * i / 64
        tooth = (i // 4) % 2 == 0
        r = c * (0.92 if tooth else 0.7)
        pts.append((c + r * math.cos(a), c + r * math.sin(a)))
    d.polygon(pts, fill=255)
    d.ellipse((c - c * .3, c - c * .3, c + c * .3, c + c * .3), fill=0)
def play(d, s, k):
    d.polygon([(s * .26, s * .12), (s * .86, s * .5), (s * .26, s * .88)], fill=255)
def pause(d, s, k):
    d.rounded_rectangle((s * .22, s * .14, s * .42, s * .86), radius=s * .05, fill=255)
    d.rounded_rectangle((s * .58, s * .14, s * .78, s * .86), radius=s * .05, fill=255)
def nxt(d, s, k):
    d.polygon([(s * .14, s * .16), (s * .66, s * .5), (s * .14, s * .84)], fill=255)
    d.rectangle((s * .68, s * .16, s * .82, s * .84), fill=255)
def prv(d, s, k):
    d.polygon([(s * .86, s * .16), (s * .34, s * .5), (s * .86, s * .84)], fill=255)
    d.rectangle((s * .18, s * .16, s * .32, s * .84), fill=255)
def download(d, s, k):
    w = int(s * .1)
    d.line((s * .5, s * .08, s * .5, s * .6), fill=255, width=w)
    d.polygon([(s * .24, s * .42), (s * .76, s * .42), (s * .5, s * .7)], fill=255)
    d.line((s * .12, s * .66, s * .12, s * .88, s * .88, s * .88, s * .88, s * .66), fill=255, width=int(s * .09), joint="curve")
def key(d, s, k):
    d.ellipse((s * .06, s * .3, s * .46, s * .7), outline=255, width=int(s * .1))
    d.line((s * .44, s * .5, s * .94, s * .5), fill=255, width=int(s * .1))
    d.line((s * .78, s * .5, s * .78, s * .7), fill=255, width=int(s * .1))
    d.line((s * .64, s * .5, s * .64, s * .66), fill=255, width=int(s * .1))
def send(d, s, k):
    d.polygon([(s * .06, s * .46), (s * .94, s * .1), (s * .6, s * .92), (s * .46, s * .58)], fill=255)
    d.line((s * .46, s * .58, s * .94, s * .1), fill=0, width=int(s * .06))
def speaker(d, s, k):
    d.polygon([(s * .08, s * .36), (s * .28, s * .36), (s * .52, s * .14), (s * .52, s * .86), (s * .28, s * .64), (s * .08, s * .64)], fill=255)
    for r in (.2, .34):
        d.arc((s * (.52 - r), s * (.5 - r), s * (.52 + r), s * (.5 + r)), 300, 60, fill=255, width=int(s * .08))
def mute(d, s, k):
    d.polygon([(s * .06, s * .36), (s * .26, s * .36), (s * .5, s * .14), (s * .5, s * .86), (s * .26, s * .64), (s * .06, s * .64)], fill=255)
    d.line((s * .62, s * .36, s * .9, s * .64), fill=255, width=int(s * .09))
    d.line((s * .9, s * .36, s * .62, s * .64), fill=255, width=int(s * .09))
def pointer(d, s, k):
    pts = [(s * .14, s * .04), (s * .14, s * .82), (s * .34, s * .64), (s * .48, s * .96), (s * .62, s * .9), (s * .48, s * .58), (s * .74, s * .58)]
    d.polygon(pts, fill=255)
def pointer_ol(d, s, k):
    pts = [(s * .14, s * .04), (s * .14, s * .82), (s * .34, s * .64), (s * .48, s * .96), (s * .62, s * .9), (s * .48, s * .58), (s * .74, s * .58)]
    d.polygon(pts, outline=255, width=int(s * .07))
def folder(d, s, k):
    d.polygon([(s * .06, s * .2), (s * .4, s * .2), (s * .5, s * .32), (s * .94, s * .32), (s * .94, s * .84), (s * .06, s * .84)], outline=255, width=int(s * .085))
def lst(d, s, k):
    for i in range(3):
        y = s * (.24 + i * .26)
        d.ellipse((s * .06, y - s * .07, s * .2, y + s * .07), fill=255)
        d.line((s * .32, y, s * .94, y), fill=255, width=int(s * .1))
def link(d, s, k):
    w = int(s * .085)
    d.rounded_rectangle((s * .04, s * .34, s * .56, s * .66), radius=s * .16, outline=255, width=w)
    d.rounded_rectangle((s * .44, s * .34, s * .96, s * .66), radius=s * .16, outline=255, width=w)
def agent(d, s, k):
    P = [(.5, .2), (.18, .76), (.82, .76)]
    for a in range(3):
        for b in range(a + 1, 3):
            d.line((s * P[a][0], s * P[a][1], s * P[b][0], s * P[b][1]), fill=255, width=int(s * .07))
    for x, y in P:
        d.ellipse((s * (x - .15), s * (y - .15), s * (x + .15), s * (y + .15)), fill=255)
def search(d, s, k):
    d.ellipse((s * .08, s * .08, s * .64, s * .64), outline=255, width=int(s * .1))
    d.line((s * .58, s * .58, s * .9, s * .9), fill=255, width=int(s * .13))
def arrow(d, s, k):
    d.line((s * .2, s * .5, s * .88, s * .5), fill=255, width=int(s * .11))
    d.polygon([(s * .06, s * .5), (s * .42, s * .2), (s * .42, s * .8)], fill=255)
def disc(d, s, k):
    d.ellipse((s * .06, s * .06, s * .94, s * .94), outline=255, width=int(s * .09))
    d.ellipse((s * .38, s * .38, s * .62, s * .62), fill=255)
    d.arc((s * .2, s * .2, s * .8, s * .8), 200, 250, fill=255, width=int(s * .06))
def keyboard(d, s, k):
    d.rounded_rectangle((s * .04, s * .22, s * .96, s * .78), radius=s * .1, outline=255, width=int(s * .08))
    for j in range(2):
        for i in range(4):
            x, y = .22 + i * .19, .4 + j * .17
            d.rectangle((s * (x - .05), s * (y - .04), s * (x + .05), s * (y + .04)), fill=255)
def plus(d, s, k):
    d.line((s * .5, s * .14, s * .5, s * .86), fill=255, width=int(s * .14))
    d.line((s * .14, s * .5, s * .86, s * .5), fill=255, width=int(s * .14))
def alert(d, s, k):
    d.polygon([(s * .5, s * .08), (s * .96, s * .88), (s * .04, s * .88)], fill=255)
    d.line((s * .5, s * .34, s * .5, s * .62), fill=0, width=int(s * .1))
    d.ellipse((s * .45, s * .7, s * .55, s * .8), fill=0)

cx = W  # start the v4 icons on a fresh row (two rows of 24 px fit under the fonts)
for n, f in [("I_WIFI", wifi), ("I_CHAT", chat), ("I_GLOBE", globe), ("I_GAMEPAD", gamepad), ("I_MUSIC", music),
             ("I_GEAR", gear), ("I_PLAY", play), ("I_PAUSE", pause), ("I_NEXT", nxt), ("I_PREV", prv),
             ("I_DOWNLOAD", download), ("I_KEY", key), ("I_SEND", send), ("I_SPEAKER", speaker), ("I_MUTE", mute),
             ("I_POINTER", pointer), ("I_POINTER_OL", pointer_ol), ("I_FOLDER", folder), ("I_LIST", lst), ("I_LINK", link),
             ("I_AGENT", agent), ("I_SEARCH", search), ("I_ARROW", arrow), ("I_DISC", disc), ("I_KEYBOARD", keyboard),
             ("I_PLUS", plus), ("I_ALERT", alert)]:
    icon(n, f, 24)

atlas.save(OUT.replace(".h", ".png"))
px = atlas.tobytes()
with open(OUT, "w") as o:
    o.write("/* generated by tools/make_atlas.py - do not edit */\n#pragma once\n")
    o.write("#define ATLAS_W %d\n#define ATLAS_H %d\n" % (W, H))
    o.write("typedef struct { short x, y, w, h; } Spr;\n")
    o.write("typedef struct { short x, y, w, h, ox, oy; float adv; } Glyph;\n")
    o.write("typedef struct { int size, asc, desc; Glyph g[95]; } Font;\n")
    for n, (x, y, w, h) in sprites.items():
        o.write("static const Spr %s = {%d,%d,%d,%d};\n" % (n, x, y, w, h))
    for fname, size, asc, desc, glyphs in fontdata:
        o.write("static const Font %s_DATA = {%d,%d,%d,{\n" % (fname, size, asc, desc))
        o.write(",\n".join("{%d,%d,%d,%d,%d,%d,%.3ff}" % g for g in glyphs))
        o.write("}};\n")
    o.write("static const unsigned char atlas_alpha[%d] = {\n" % len(px))
    for i in range(0, len(px), 32):
        o.write(",".join(str(b) for b in px[i:i + 32]) + ",\n")
    o.write("};\n")
print("atlas used up to row", cy + rowh, "of", H)
