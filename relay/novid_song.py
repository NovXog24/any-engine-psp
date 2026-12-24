#!/usr/bin/env python3
"""Spotify's window on the PSP, and the song that plays on another device.

Stage: while a PSP shows Spotify, its window stands in front of all others and
is as small as Spotify allows, so that its text can be read on the PSP.
Afterwards it goes back to where it was.

here: Spotify's own window can bring a song from another device to this
computer: the icon "Connect to a device", then "This computer".  This file
finds both the way a screen reader does (Windows' UI Automation) and clicks
them like a finger.  novid_live.py starts it, as a program of its own, when the
PSP's TRIANGLE is pressed while the song is not to be heard here.  It knows no
account and no key, asks nothing on the internet and touches no other window.

    novid_song.py here     prints one word: moved, already (it plays here),
                           closed (no Spotify window), covered (something lies
                           on top of it), nolist (Spotify looks different)
    novid_song.py look     opens the list, says what is in it and closes it;
                           the names of your devices are not printed
"""
import ctypes as ct
import json
import os
import re
import sys
import threading
import time

PTR = ct.c_void_p
ICON, HERE = "Connect to a device", "This computer"
AWAY = re.compile(r"(Playing|Listening) on .")
BUTTON = 50000                             # UIA_ButtonControlTypeId


class Guid(ct.Structure):
    _fields_ = [("a", ct.c_uint32), ("b", ct.c_uint16), ("c", ct.c_uint16),
                ("d", ct.c_ubyte * 8)]

    def __init__(self, text):
        p = text.split("-")
        super().__init__(int(p[0], 16), int(p[1], 16), int(p[2], 16),
                         (ct.c_ubyte * 8)(*bytes.fromhex(p[3] + p[4])))


class Variant(ct.Structure):
    _fields_ = [("vt", ct.c_ushort), ("r", ct.c_ushort * 3),
                ("value", PTR), ("more", PTR)]


class Rect(ct.Structure):
    _fields_ = [(k, ct.c_long) for k in ("left", "top", "right", "bottom")]


class Point(ct.Structure):
    _fields_ = [("x", ct.c_long), ("y", ct.c_long)]


class Mouse(ct.Structure):
    _fields_ = [("dx", ct.c_long), ("dy", ct.c_long), ("data", ct.c_uint32),
                ("flags", ct.c_uint32), ("time", ct.c_uint32),
                ("extra", PTR)]


class Input(ct.Structure):
    _fields_ = [("type", ct.c_uint32), ("mouse", Mouse)]


class Com:
    """A COM object: call(number of the method, (types), values)."""

    def __init__(self, ptr):
        self.ptr = ptr

    def call(self, index, types=(), *values):
        table = ct.cast(self.ptr, ct.POINTER(ct.POINTER(PTR))).contents
        return ct.WINFUNCTYPE(ct.HRESULT, PTR, *types)(table[index])(
            self.ptr, *values)                            # raises OSError

    def __del__(self):
        if self.ptr:
            table = ct.cast(self.ptr, ct.POINTER(ct.POINTER(PTR))).contents
            ct.WINFUNCTYPE(ct.c_ulong, PTR)(table[2])(self.ptr)
            self.ptr = None


class Element(Com):
    def name(self):
        out = PTR()
        self.call(23, (PTR,), ct.byref(out))              # CurrentName
        if not out:
            return ""
        try:
            return ct.wstring_at(out)
        finally:
            ct.windll.oleaut32.SysFreeString(out)

    def rect(self):
        out = Rect()
        self.call(43, (PTR,), ct.byref(out))              # BoundingRectangle
        return out

    def kind(self):
        out = ct.c_int()
        self.call(21, (PTR,), ct.byref(out))              # ControlType
        return out.value


class Window:
    """Spotify's window: its parts by name, and a click on one of them."""

    def __init__(self, hwnd):
        self.hwnd = hwnd
        ole = ct.OleDLL("ole32")
        try:
            ole.CoInitializeEx(None, 0)
        except OSError:
            pass
        made = PTR()
        ole.CoCreateInstance(
            ct.byref(Guid("ff48dba4-60ef-4201-aa87-54103eef594e")), None, 1,
            ct.byref(Guid("30cbe57d-d9d0-452a-ab13-7ac5ac4825ee")),
            ct.byref(made))
        self.ui = Com(made)
        got = PTR()
        self.ui.call(6, (PTR, PTR), hwnd, ct.byref(got))  # ElementFromHandle
        self.top = Element(got)

    def _where(self, prop, vt, value):
        v, out = Variant(), PTR()
        v.vt, v.value = vt, value
        self.ui.call(23, (ct.c_int, Variant, PTR), prop, v, ct.byref(out))
        return Com(out)                                   # PropertyCondition

    def named(self, name):
        """The first part with this name, or None."""
        text = ct.windll.oleaut32.SysAllocString
        text.restype, text.argtypes = PTR, (ct.c_wchar_p,)
        where, got = self._where(30005, 8, text(name)), PTR()
        self.top.call(5, (ct.c_int, PTR, PTR), 4, where.ptr, ct.byref(got))
        return Element(got) if got else None

    def all(self, kind=BUTTON):
        """Every button, or with kind=None every part."""
        if kind is None:
            out = PTR()
            self.ui.call(21, (PTR,), ct.byref(out))
            where = Com(out)                              # TrueCondition
        else:
            where = self._where(30003, 3, kind)
        got, n = PTR(), ct.c_int()
        self.top.call(6, (ct.c_int, PTR, PTR), 4, where.ptr, ct.byref(got))
        rows = Com(got)
        rows.call(3, (PTR,), ct.byref(n))
        for i in range(n.value):
            one = PTR()
            rows.call(4, (ct.c_int, PTR), i, ct.byref(one))
            yield Element(one)

    def away(self):
        """True while the green bar says that another device plays."""
        for e in self.all():
            try:
                if AWAY.match(e.name()):
                    return True
            except OSError:                # gone while we looked
                continue
        return False

    def click(self, part):
        """Like a finger, but only where nothing covers Spotify."""
        user, r = ct.windll.user32, part.rect()
        at = Point((r.left + r.right) // 2, (r.top + r.bottom) // 2)
        user.WindowFromPoint.argtypes = (Point,)
        user.WindowFromPoint.restype = user.GetAncestor.restype = PTR
        user.GetAncestor.argtypes = (PTR, ct.c_uint)
        under = user.WindowFromPoint(at)
        if r.right <= r.left or not under or \
                user.GetAncestor(under, 2) != self.hwnd:
            return False
        user.SetCursorPos(at.x, at.y)
        time.sleep(0.05)
        for flag in (0x0002, 0x0004):                     # down, up
            one = Input(0, Mouse(0, 0, 0, flag, 0, None))
            user.SendInput(1, ct.byref(one), ct.sizeof(Input))
            time.sleep(0.05)
        return True


def spotify():
    """Spotify's main window: visible, with a title, of Spotify.exe."""
    user, kernel, found = ct.WinDLL("user32"), ct.WinDLL("kernel32"), []
    kernel.OpenProcess.restype = PTR
    kernel.OpenProcess.argtypes = (ct.c_uint32, ct.c_int, ct.c_uint32)
    kernel.CloseHandle.argtypes = (PTR,)
    kernel.QueryFullProcessImageNameW.argtypes = (PTR, ct.c_uint32,
                                                  ct.c_wchar_p, PTR)
    for name in ("IsWindowVisible", "GetWindowTextLengthW"):
        getattr(user, name).argtypes = (PTR,)
    user.GetWindowThreadProcessId.argtypes = (PTR, PTR)

    @ct.WINFUNCTYPE(ct.c_int, PTR, PTR)
    def look(hwnd, _):
        if user.IsWindowVisible(hwnd) and user.GetWindowTextLengthW(hwnd):
            pid = ct.c_uint32()
            user.GetWindowThreadProcessId(hwnd, ct.byref(pid))
            process = kernel.OpenProcess(0x1000, 0, pid)
            if process:
                path, size = ct.create_unicode_buffer(600), ct.c_uint32(600)
                if kernel.QueryFullProcessImageNameW(
                        process, 0, path, ct.byref(size)) and \
                        path.value.lower().endswith("\\spotify.exe"):
                    found.append(hwnd)
                kernel.CloseHandle(process)
        return 1

    user.EnumWindows(look, None)
    return found[0] if found else None


class Placement(ct.Structure):
    _fields_ = [("size", ct.c_uint), ("flags", ct.c_uint),
                ("show", ct.c_uint), ("small", Point), ("large", Point),
                ("normal", Rect)]


PUT_AWAY = "put away"


class Stage:
    """Spotify's window as long as a PSP looks at it."""

    WIDE, HIGH = 800, 600                  # Spotify's smallest, at 100 %
    AFTER = 15.0                           # a short gap moves nothing
    AGAIN = 1.0                            # looks for the window so often
    QUIET = 600.0                          # put away: new views leave it so

    def __init__(self, mark, user=None, find=None):
        self.mark = mark                   # where it was, on disk: a crash
        self.lock = threading.RLock()      # must not leave it in front
        self.users, self.hwnd, self.looked = 0, None, -9.0
        self.seen = False                  # it stood on the screen
        self.left, self.quiet = -9e9, False       # they wanted it out of the
        self.timer, self.find = None, find or spotify       # way; still do
        self.user = user or self._windows()
        if os.path.exists(mark):
            self._later()

    def _windows(self):
        user = ct.WinDLL("user32")
        for name, result, args in (
                ("SetThreadDpiAwarenessContext", PTR, (PTR,)),
                ("GetDpiForWindow", ct.c_uint, (PTR,)),
                ("IsWindow", ct.c_int, (PTR,)),
                ("IsIconic", ct.c_int, (PTR,)),
                ("IsWindowVisible", ct.c_int, (PTR,)),
                ("GetSystemMetrics", ct.c_int, (ct.c_int,)),
                ("GetWindowRect", ct.c_int, (PTR, PTR)),
                ("GetWindowPlacement", ct.c_int, (PTR, PTR)),
                ("SetWindowPlacement", ct.c_int, (PTR, PTR)),
                ("ShowWindowAsync", ct.c_int, (PTR, ct.c_int)),
                ("SetWindowPos", ct.c_int, (PTR, PTR) + (ct.c_int,) * 4 +
                 (ct.c_uint,)),
                ("GetForegroundWindow", PTR, ()),
                ("SetForegroundWindow", ct.c_int, (PTR,)),
                ("SystemParametersInfoW", ct.c_int,
                 (ct.c_uint, ct.c_uint, PTR, ct.c_uint)),
                ("keybd_event", None, (ct.c_ubyte, ct.c_ubyte, ct.c_uint32,
                                       PTR)),
                ("WindowFromPoint", PTR, (Point,)),
                ("GetAncestor", PTR, (PTR, ct.c_uint))):
            fn = getattr(user, name)
            fn.restype, fn.argtypes = result, args
        return user

    def _later(self):
        self.timer = threading.Timer(self.AFTER, self._empty)
        self.timer.daemon = True
        self.timer.start()

    def enter(self):
        """A view begins.  True when somebody at the Toughbook has put the
        window away: a view that comes back after a gap in the Wi-Fi must not
        lay it over their work again."""
        with self.lock:
            self.users += 1
            if self.timer:
                self.timer.cancel()
                self.timer = None
            self.user.SetThreadDpiAwarenessContext(-4)
            h = self.hwnd
            if h is None:                  # this program was started anew
                h, self.seen = self._marked(), True
            self.seen = h is not None and self.seen and \
                os.path.exists(self.mark) and self._place(h) is None
            if self.seen:
                self.hwnd = h
            self.quiet = not self.seen and \
                time.monotonic() - self.left < self.QUIET
            return self.seen or self.quiet

    def _marked(self):
        """The window that the file on the disk is about, if it still is."""
        try:
            with open(self.mark) as f:
                h = json.load(f)["window"]
            return h if h == self.find() else None
        except (OSError, ValueError, KeyError, TypeError):
            return None

    def leave(self):
        with self.lock:
            self.users -= 1
            if self.users <= 0 and self.timer is None:
                self._later()

    def _empty(self):
        with self.lock:
            self.timer = None
            if self.users <= 0:
                self._back()

    def spot(self):
        """(left, top, width, height) of the window, as small and in front as
        it should be; None while there is none.  PUT_AWAY when somebody at
        the Toughbook made it small or pushed it off the screen: it lay over
        their work, so it stays there until the PSP wants something from it
        (`front`)."""
        self.user.SetThreadDpiAwarenessContext(-4)
        if self.quiet:
            return PUT_AWAY
        h = self.hwnd
        there = h is not None and self.user.IsWindow(h)
        spot = self._place(h) if there else None
        if spot is None:
            if there and self.seen:
                return PUT_AWAY
            with self.lock:
                now = time.monotonic()
                if self.users <= 0 or now - self.looked < self.AGAIN:
                    return None
                self.looked = now
                self.hwnd = h = self.find()
                if h is None:
                    return None
                self._put(h)
            time.sleep(0.2)
            spot = self._place(h)
        self.seen = spot is not None
        return spot

    def _place(self, h):
        """(left, top, width, height); None when it is hidden or its middle
        is not on the screen."""
        r, user = Rect(), self.user
        if user.IsIconic(h) or not user.IsWindowVisible(h) or \
                not user.GetWindowRect(h, ct.byref(r)):
            return None
        w, tall = r.right - r.left, r.bottom - r.top
        if w < 200 or tall < 200 or \
                not 0 <= r.left + w // 2 < user.GetSystemMetrics(0) or \
                not 0 <= r.top + tall // 2 < user.GetSystemMetrics(1):
            return None
        return r.left, r.top, w, tall

    def front(self, typed=False):
        """May a press go to Spotify's window now?  When another window lies
        over it, the PSP shows that one: Spotify comes to the top again and
        the answer is no, that press was only for this.  The same when it
        was put away.  Keys also need the window to be the one that is typed
        into."""
        r, user = Rect(), self.user
        user.SetThreadDpiAwarenessContext(-4)
        if self.quiet:
            with self.lock:
                self.quiet, self.left, h = False, -9e9, self.find()
                self.hwnd = h
                if h is not None:
                    self._put(h)
            if h is not None:
                wait(0.6, lambda: self._place(h))
            return False
        h = self.hwnd
        if h is None or not user.GetWindowRect(h, ct.byref(r)):
            return True                    # the PSP shows the whole screen
        if self._place(h) is None:
            with self.lock:
                self._put(h)
            wait(0.6, lambda: self._place(h))
            return False
        at = Point((r.left + r.right) // 2, (r.top + r.bottom) // 2)

        def seen():
            under = user.WindowFromPoint(at)
            return h in (user.GetAncestor(under, 2), user.GetAncestor(under, 3))

        def ready():
            return seen() and (not typed or user.GetForegroundWindow() == h)

        was = seen()
        if was and ready():
            return True
        if not was:
            user.SetWindowPos(h, -1, 0, 0, 0, 0, 0x4000 | 0x13)
        self._foreground(h)
        return bool(wait(0.6, ready)) and was

    def _foreground(self, h):
        user = self.user
        if user.GetForegroundWindow() != h and not \
                user.SetForegroundWindow(h):          # closes the Start menu
            user.keybd_event(0x12, 0, 0, None)
            user.SetForegroundWindow(h)
            user.keybd_event(0x12, 0, 2, None)

    def _put(self, h):
        user, r, area = self.user, Rect(), Rect()
        if not os.path.exists(self.mark):
            was = Placement()
            was.size = ct.sizeof(was)
            user.GetWindowPlacement(h, ct.byref(was))
            user.GetWindowRect(h, ct.byref(r))
            under = user.WindowFromPoint(Point((r.left + r.right) // 2,
                                               (r.top + r.bottom) // 2))
            with open(self.mark, "w") as f:
                json.dump({"window": h, "show": was.show, "behind":
                           user.GetAncestor(under, 2) != h, "flags": was.flags,
                           "place": [was.small.x, was.small.y, was.large.x,
                                     was.large.y] + [
                               getattr(was.normal, k) for k, _ in
                               Rect._fields_]}, f)
        user.ShowWindowAsync(h, 9 if user.IsIconic(h) else 1)
        user.SystemParametersInfoW(0x30, 0, ct.byref(area), 0)
        dpi = user.GetDpiForWindow(h) or 96
        w, tall = self.WIDE * dpi // 96, self.HIGH * dpi // 96
        user.SetWindowPos(h, -1, area.right - w, area.top, w, tall,
                          0x4000 | 0x40 | 0x10)       # on top of everything
        self._foreground(h)

    def _back(self):
        """Where it was before, and behind the others if it was there.  When
        they put it away meanwhile, it does not pop up over their work now:
        it stays small, and is at its old place as soon as they open it."""
        try:
            with open(self.mark) as f:
                was = json.load(f)
            os.remove(self.mark)
        except (OSError, ValueError):
            was = None
        h, self.hwnd, user = self.hwnd, None, self.user
        if was is None or h not in (None, was["window"]):
            return
        user.SetThreadDpiAwarenessContext(-4)
        h, p, v = was["window"], Placement(), was["place"]
        away = self._place(h) is None
        self.left = time.monotonic() if away else -9e9
        if h != self.find():
            return
        p.size, p.flags = ct.sizeof(p), was["flags"] | 4       # asynchronous
        p.show = {1: 4, 2: 7}.get(was["show"], was["show"])    # takes no
        if away:                                               # focus
            p.show, p.flags = 7, p.flags | (2 if was["show"] == 3 else 0)
        p.small, p.large = Point(*v[:2]), Point(*v[2:4])
        p.normal = Rect(*v[4:])
        user.SetWindowPos(h, -2, 0, 0, 0, 0, 0x4000 | 0x13)
        user.SetWindowPlacement(h, ct.byref(p))
        if was["behind"]:
            user.SetWindowPos(h, 1, 0, 0, 0, 0, 0x4000 | 0x13)


def wait(seconds, look):
    end = time.monotonic() + seconds
    while True:
        try:
            got = look()
        except OSError:                    # Spotify draws its window anew
            got = None
        if got or time.monotonic() > end:
            return got
        time.sleep(0.12)


def opened(win):
    """The list of devices is open: its line for this computer, or a word
    that says why not."""
    line = win.named(HERE)
    if line:
        return line
    icon = win.named(ICON)
    if not icon:
        return "nolist"
    if not win.click(icon):
        os.startfile("spotify:")           # to the front, and once more
        time.sleep(0.8)
        icon = win.named(ICON)
        if not icon or not win.click(icon):
            return "covered"
    return wait(4, lambda: win.named(HERE)) or "nolist"


def shut(win):
    """The list closes by itself or with a second click on its icon."""
    if win.named(HERE):
        icon = win.named(ICON)
        if icon:
            win.click(icon)


def here(win):
    if not win.away():
        return "already"
    line = opened(win)
    if isinstance(line, str):
        return line
    time.sleep(0.3)                        # it still slides into its place
    line = win.named(HERE)
    if not line or not win.click(line):
        return "covered"
    moved = wait(7, lambda: not win.away())
    shut(win)
    return "moved" if moved else "nolist"


def look(win):
    print("plays on another device: %s" % win.away())
    before = {(e.kind(), e.name()) for e in win.all(None)}
    line = opened(win)
    time.sleep(0.4)
    for e in win.all(None):
        kind, name, r = e.kind(), e.name(), e.rect()
        if (kind, name) in before or not name:
            continue
        if not re.match(r"(This computer|Current device|Select another|Conn|"
                        r"No other|Close|What can|Don.t see|Start a|Audio)",
                        name):
            name = "<%d letters>" % len(name)
        print(kind, name, r.left, r.top, r.right - r.left, r.bottom - r.top)
    shut(win)
    return line if isinstance(line, str) else "the list opens"


def main(argv):
    try:
        ct.windll.user32.SetProcessDpiAwarenessContext(PTR(-4))
    except (AttributeError, OSError):
        pass
    hwnd = spotify()
    if not hwnd:
        print("closed")
        return 1
    print((look if argv[:1] == ["look"] else here)(Window(hwnd)))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
