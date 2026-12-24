#!/usr/bin/env python3
"""The Toughbook's screen straight from its graphics chip.

Windows' own Desktop Duplication hands over the finished screen the moment it
changes; the chip shrinks it, and only that small picture is copied: a few
thousandths of a second instead of almost a tenth.  Nothing is installed and
nothing is stored: d3d11.dll belongs to Windows.  novid_live.Desk uses it and
takes its older, slower way whenever this one is not there.
"""
import ctypes as ct
import math
import uuid
from ctypes import wintypes as wt

PTR, UINT, LONG = ct.c_void_p, ct.c_uint32, ct.c_int32
NO_CHANGE = 0x887A0027 - (1 << 32)         # DXGI_ERROR_WAIT_TIMEOUT
BGRA = (87, 88, 91)                        # B8G8R8A8, B8G8R8X8, ..._SRGB
LEVELS = 5                                 # 1/1 ... 1/16


def _guid(text):
    return (ct.c_ubyte * 16).from_buffer_copy(uuid.UUID(text).bytes_le)


DXGI_DEVICE = _guid("54ec77fa-1377-44e6-8c32-88fd5f44c84c")
DXGI_OUTPUT1 = _guid("00cddea8-939b-4b83-a340-a685226666cc")
TEXTURE2D = _guid("6f15aaf2-d208-4e89-9ab4-489535d34f9c")


class OutputDesc(ct.Structure):
    _fields_ = [("name", ct.c_wchar * 32), ("area", wt.RECT),
                ("attached", wt.BOOL), ("rotation", UINT),
                ("monitor", PTR)]


class DuplDesc(ct.Structure):
    _fields_ = [("w", UINT), ("h", UINT), ("hz", UINT * 2),
                ("format", UINT), ("order", UINT), ("scaling", UINT),
                ("rotation", UINT), ("in_memory", wt.BOOL)]


class FrameInfo(ct.Structure):
    _fields_ = [("shown", ct.c_int64), ("mouse", ct.c_int64),
                ("frames", UINT), ("joined", wt.BOOL),
                ("masked", wt.BOOL), ("x", LONG), ("y", LONG),
                ("visible", wt.BOOL), ("meta", UINT), ("shape", UINT)]


class TextureDesc(ct.Structure):
    _fields_ = [(n, UINT) for n in (
        "w", "h", "levels", "count", "format", "samples", "quality",
        "usage", "bind", "cpu", "misc")]


class Box(ct.Structure):
    _fields_ = [(n, UINT) for n in (
        "left", "top", "front", "right", "bottom", "back")]


class Mapped(ct.Structure):
    _fields_ = [("data", PTR), ("pitch", UINT), ("depth", UINT)]


def _call(obj, index, types, *args, result=LONG):
    """Method number `index` of a COM object."""
    table = ct.cast(obj, ct.POINTER(PTR))[0]
    address = ct.cast(table, ct.POINTER(PTR))[index]
    return ct.WINFUNCTYPE(result, PTR, *types)(address)(obj, *args)


def _must(code, what):
    if code < 0:
        raise OSError("%s: 0x%08X" % (what, code & 0xFFFFFFFF))


def _ask(obj, guid):
    """The same object by another of its interfaces."""
    out = PTR()
    _must(_call(obj, 0, (PTR, PTR), ct.byref(guid), ct.byref(out)),
          "QueryInterface")
    return out


class ChipScreen:
    """The main screen.  One thread uses it, from __init__ to close()."""

    def __init__(self):
        self.device = self.context = self.dup = None
        self.full = self.view = self.small = None
        self.held = False
        self.size = (0, 0)
        try:
            self._open()
        except BaseException:
            self.close()
            raise

    def _open(self):
        make = ct.WinDLL("d3d11").D3D11CreateDevice
        make.restype = LONG
        make.argtypes = (PTR, UINT, PTR, UINT, PTR, UINT, UINT, PTR, PTR, PTR)
        device, context = PTR(), PTR()
        _must(make(None, 1, None, 0x20, None, 0, 7, ct.byref(device), None,
                   ct.byref(context)), "no graphics chip")
        self.device, self.context = device, context
        dxgi = _ask(device, DXGI_DEVICE)
        adapter = PTR()
        try:
            _must(_call(dxgi, 7, (PTR,), ct.byref(adapter)), "GetAdapter")
            self._duplicate(adapter)
        finally:
            for o in (adapter, dxgi):
                self._drop(o)

    def _duplicate(self, adapter):
        for n in range(16):
            out = PTR()
            _must(_call(adapter, 7, (UINT, PTR), n, ct.byref(out)),
                  "no main screen on this chip")
            try:
                d = OutputDesc()
                _must(_call(out, 7, (PTR,), ct.byref(d)), "GetDesc")
                if not d.attached or d.area.left or d.area.top:
                    continue               # not the main screen
                one = _ask(out, DXGI_OUTPUT1)
                try:
                    dup = PTR()
                    _must(_call(one, 22, (PTR, PTR), self.device,
                                ct.byref(dup)), "DuplicateOutput")
                    self.dup = dup
                finally:
                    self._drop(one)
                desc = DuplDesc()
                _call(dup, 7, (PTR,), ct.byref(desc), result=None)
                if desc.rotation > 1:
                    raise OSError("the screen is turned")
                self.size = desc.w, desc.h
                return
            finally:
                self._drop(out)

    @staticmethod
    def _drop(obj):
        if obj:
            _call(obj, 2, (), result=UINT)

    def close(self):
        if self.dup and self.held:
            _call(self.dup, 14, ())
        self.held = False
        for name in ("small", "view", "full", "dup", "context", "device"):
            obj = getattr(self, name)
            setattr(self, name, None)
            self._drop(obj)

    def _texture(self, w, h, levels, form, usage, bind, cpu, misc):
        d = TextureDesc(w, h, levels, 1, form, 1, 0, usage, bind, cpu, misc)
        out = PTR()
        _must(_call(self.device, 5, (PTR, PTR, PTR), ct.byref(d), None,
                    ct.byref(out)), "CreateTexture2D")
        return out

    def wait(self, seconds):
        """True when the screen changed; the chip has it then, in all sizes.
        OSError: another screen mode, the sign-in screen ...: open again."""
        if self.held:                      # as late as possible: Windows
            self.held = False              # collects the changes meanwhile
            _must(_call(self.dup, 14, ()), "ReleaseFrame")
        info, res = FrameInfo(), PTR()
        code = _call(self.dup, 8, (UINT, PTR, PTR),
                     max(0, int(seconds * 1000)), ct.byref(info),
                     ct.byref(res))
        if code == NO_CHANGE:
            return False
        _must(code, "AcquireNextFrame")
        self.held = True
        try:
            if not info.shown and self.full:
                return False               # only the mouse moved
            tex = _ask(res, TEXTURE2D)
            try:
                if not self.full:
                    self._prepare(tex)
                _call(self.context, 46, (PTR, UINT, UINT, UINT, UINT, PTR,
                                         UINT, PTR),
                      self.full, 0, 0, 0, 0, tex, 0, None, result=None)
            finally:
                self._drop(tex)
            _call(self.context, 54, (PTR,), self.view, result=None)
            return True
        finally:
            self._drop(res)

    def _prepare(self, tex):
        d = TextureDesc()
        _call(tex, 10, (PTR,), ct.byref(d), result=None)
        if d.format not in BGRA:
            raise OSError("screen format %d" % d.format)
        self.size = d.w, d.h
        self.levels = min(LEVELS, int(math.log2(min(d.w, d.h))))
        full = self._texture(d.w, d.h, self.levels, d.format, 0, 0x28, 0, 1)
        try:
            view = PTR()
            _must(_call(self.device, 7, (PTR, PTR, PTR), full, None,
                        ct.byref(view)), "CreateShaderResourceView")
            self.view = view
            self.room = (min(d.w, 1024), min(d.h, 1024))
            self.small = self._texture(self.room[0], self.room[1], 1,
                                       d.format, 3, 0, 0x20000, 0)
        except BaseException:
            self._drop(full)
            raise
        self.full = full

    def part(self, box):
        """(Pillow image, exact box in it) of this part of the screen, up to
        about twice as large as it will be drawn.
        box: left, top, width, height, drawn width, drawn height."""
        from PIL import Image
        left, top, vw, vh, dw, dh = box
        fine = max(1.0, min(vw / dw, vh / dh))
        level = min(self.levels - 1, int(math.log2(fine) + 0.02))
        while True:
            k = 1 << level
            w, h = max(1, self.size[0] >> level), max(1, self.size[1] >> level)
            x0, y0 = min(w - 1, int(left / k)), min(h - 1, int(top / k))
            x1 = min(w, max(x0 + 1, math.ceil((left + vw) / k)))
            y1 = min(h, max(y0 + 1, math.ceil((top + vh) / k)))
            if (x1 - x0 <= self.room[0] and y1 - y0 <= self.room[1]) or \
                    level + 1 >= self.levels:
                break
            level += 1
        x1, y1 = min(x1, x0 + self.room[0]), min(y1, y0 + self.room[1])
        area = Box(x0, y0, 0, x1, y1, 1)
        _call(self.context, 46, (PTR, UINT, UINT, UINT, UINT, PTR, UINT, PTR),
              self.small, 0, 0, 0, 0, self.full, level, ct.byref(area),
              result=None)
        m = Mapped()
        _must(_call(self.context, 14, (PTR, UINT, UINT, UINT, PTR),
                    self.small, 0, 1, 0, ct.byref(m)), "Map")
        try:
            raw = ct.string_at(m.data, m.pitch * (y1 - y0))
        finally:
            _call(self.context, 15, (PTR, UINT), self.small, 0, result=None)
        image = Image.frombuffer("RGB", (x1 - x0, y1 - y0), raw, "raw",
                                 "BGRX", m.pitch, 1)
        return image, (
            max(0.0, left / k - x0), max(0.0, top / k - y0),
            min(float(x1 - x0), (left + vw) / k - x0),
            min(float(y1 - y0), (top + vh) / k - y0))
