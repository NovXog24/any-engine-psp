"""Keeps the home Wi-Fi on 2.4 GHz while this Toughbook's own Wi-Fi is on.

This computer has one radio, and its own Wi-Fi has to be on 2.4 GHz for the PSP.
With the home Wi-Fi on 5 GHz the radio jumps between the two: the router answers
after 60 ms instead of 5, and the PSP's picture stands still for seconds.  Windows
can be asked to prefer 2.4 GHz (Device Manager, the Wi-Fi card, Advanced, Preferred
Band), but the author's card went back to 5 GHz by itself after six hours.  So the
relay looks every 20 seconds, and when that has happened it joins the same home
network again, only through its 2.4 GHz sender.  It does that only when the file
logs/radio.json beside this one holds {"prefer": 1}.  The own Wi-Fi has
to rest for that (about 25 seconds): while it is on, the card does not hear the
router's 2.4 GHz sender.  No administrator is needed, nothing is stored in
Windows, and nothing happens while the switch or the own Wi-Fi is off.

And while somebody looks at the PSP, Windows does not search for other networks
by itself: one search takes this card 10 seconds, and for 8 of them the PSP hears
nothing.  That wish ends with this program, and without a connection at once.

    python novid_band.py           what the radio does now
    python novid_band.py now       puts it right once"""
import ctypes as ct
import json
import socket
import os
import subprocess
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
STATE = os.path.join(HERE, "logs", "radio.json")     # {"prefer": 1}: join 2.4 GHz again when it is needed
SWITCH = os.path.join(HERE, "novid_band.ps1")        # rests and starts the own Wi-Fi
OWN = "192.168.137.1"
LOOK = 20.0                                    # seconds
WEAKEST = -78                                  # dBm: below it 2.4 GHz is worse
SEEK, HOUR = 14.0, 3600.0
GONE = "It went back to two bands by itself. Switch it on once more: now it stays."
SOON = "Repairing the Wi-Fi. Back in one or two minutes"
P, U = ct.c_void_p, ct.c_ulong


class Guid(ct.Structure):
    _fields_ = [("b", ct.c_ubyte * 16)]


class Name(ct.Structure):
    _fields_ = [("size", U), ("text", ct.c_ubyte * 32)]


class Card(ct.Structure):
    _fields_ = [("guid", Guid), ("about", ct.c_wchar * 256), ("state", ct.c_uint)]


class Cards(ct.Structure):
    _fields_ = [("count", U), ("index", U), ("rows", Card * 1)]


class Joined(ct.Structure):
    _fields_ = [("name", Name), ("kind", ct.c_uint), ("mac", ct.c_ubyte * 6), ("phy", ct.c_uint), ("index", U), ("quality", U), ("down", U),
                ("up", U)]


class Link(ct.Structure):
    _fields_ = [("state", ct.c_uint), ("mode", ct.c_uint), ("profile", ct.c_wchar * 256), ("to", Joined)]


class Sender(ct.Structure):
    _fields_ = [("name", Name), ("phy_id", U), ("mac", ct.c_ubyte * 6), ("kind", ct.c_uint), ("phy", ct.c_uint), ("dbm", ct.c_long), ("quality", U),
                ("domain", ct.c_ubyte), ("beacon", ct.c_ushort), ("stamp", ct.c_ulonglong), ("host_stamp", ct.c_ulonglong), ("can", ct.c_ushort),
                ("khz", U), ("rate_count", U), ("rates", ct.c_ushort * 126), ("more_at", U), ("more_size", U)]


class Only(ct.Structure):                      # DOT11_BSSID_LIST with one sender
    _fields_ = [("type", ct.c_ubyte), ("revision", ct.c_ubyte), ("size", ct.c_ushort), ("count", U), ("total", U), ("mac", ct.c_ubyte * 6)]


class Join(ct.Structure):
    _fields_ = [("mode", ct.c_uint), ("profile", ct.c_wchar_p), ("name", P), ("only", P), ("kind", ct.c_uint), ("flags", U)]


class Radio:
    """The Wi-Fi card, through Windows' own Wi-Fi service."""

    def __init__(self):
        self.dll = d = ct.WinDLL("wlanapi")
        for name, args in (("WlanOpenHandle", (U, P, P, P)), ("WlanEnumInterfaces", (P, P, P)), ("WlanScan", (P, P, P, P, P)),
                           ("WlanQueryInterface", (P, P, ct.c_uint, P, P, P, P)), ("WlanConnect", (P, P, P, P)), ("WlanFreeMemory", (P,)),
                           ("WlanGetNetworkBssList", (P, P, P, ct.c_uint, ct.c_int, P, P)), ("WlanSetInterface", (P, P, ct.c_uint, U, P, P))):
            getattr(d, name).argtypes = args
        self.hold, seen = P(), U()
        if d.WlanOpenHandle(2, None, ct.byref(seen), ct.byref(self.hold)):
            raise OSError("no Wi-Fi service")
        at = ct.POINTER(Cards)()
        if d.WlanEnumInterfaces(self.hold, None, ct.byref(at)):
            raise OSError("no Wi-Fi card")
        self.card = Guid.from_buffer_copy(at.contents.rows[0].guid) if at.contents.count else None
        d.WlanFreeMemory(at)
        if self.card is None:
            raise OSError("no Wi-Fi card")

    def _ask(self, what, kind):
        size, at = U(), P()
        if self.dll.WlanQueryInterface(self.hold, ct.byref(self.card), what, None, ct.byref(size), ct.byref(at), None):
            return None
        try:
            return kind.from_buffer_copy(ct.string_at(at, size.value))
        finally:
            self.dll.WlanFreeMemory(at)

    def link(self):
        """(channel, connection), or None while there is no connection."""
        c = self._ask(7, Link)
        n = self._ask(8, U)
        return (n.value, c) if c is not None and c.state == 1 and n is not None else None

    def searches(self, on):
        """May Windows search for other networks by itself, every minute?  This
        belongs to our handle: Windows takes it back when the relay ends."""
        value = ct.c_int(bool(on))
        return self.dll.WlanSetInterface(self.hold, ct.byref(self.card), 2, 4, ct.byref(value), None) == 0

    def look_around(self, name):
        self.dll.WlanScan(self.hold, ct.byref(self.card), ct.byref(name), None, None)

    def senders(self, name):
        """[(MHz, dBm, address)] of this one network, the strongest first."""
        at, out = P(), []
        if self.dll.WlanGetNetworkBssList(self.hold, ct.byref(self.card), ct.byref(name), 1, 1, None, ct.byref(at)):
            return out
        try:
            count = ct.cast(at, ct.POINTER(U * 2)).contents[1]
            for s in ct.cast(at.value + 8, ct.POINTER(Sender * count)).contents if count else ():
                out.append((s.khz // 1000, s.dbm, bytes(s.mac)))
        finally:
            self.dll.WlanFreeMemory(at)
        return sorted(out, key=lambda s: -s[1])

    def join(self, profile, mac=None):
        """The saved network again; with ``mac`` only through that sender."""
        only = None
        if mac:
            only = Only(0x80, 1, ct.sizeof(Only), 1, 1, (ct.c_ubyte * 6)(*mac))
        how = Join(0, profile, None, ct.cast(ct.pointer(only), P) if only else None, 1, 0)
        return self.dll.WlanConnect(self.hold, ct.byref(self.card), ct.byref(how), None)


def state(file=STATE):
    try:
        with open(file, encoding="utf-8-sig") as f:
            got = json.load(f)
        return got if isinstance(got, dict) else {}
    except (OSError, ValueError):
        return {}


def switched_on(file=STATE):
    """Does the owner want one band?  ("on" there tells whether it is so.)"""
    return state(file).get("prefer") == 1


def show(good, file=STATE):
    """The truth for the page with the switches."""
    got = state(file)
    if not got or got.get("on") is good:
        return
    line = "One Wi-Fi band for everything." if good else GONE
    got.update(on=good, line=line, text=line, at=time.strftime("%Y-%m-%dT%H:%M:%S"))
    try:
        with open(file + ".new", "w", encoding="utf-8") as f:
            json.dump(got, f, indent=1)
        os.replace(file + ".new", file)
    except OSError:
        pass


def not_wanted():
    """Did the owner switch the own Wi-Fi off on the home screen just now?"""
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\NovidSwitchedOff") as k:
            return winreg.QueryValueEx(k, "wifi")[0] == 1
    except (ImportError, OSError):
        return False


def own_wifi_to(on):
    """Starts or rests the own Wi-Fi (Windows' mobile hotspot)."""
    if on and not_wanted():
        return
    subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-WindowStyle", "Hidden", "-File", SWITCH] + ["-Start"] * on,
                   stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=60, creationflags=0x08000000)


class Alone:
    """Only one program at a time switches the own Wi-Fi: another one that
    does so, for example to keep it on, has to ask for the same name."""

    def __init__(self):
        k = self.k = ct.WinDLL("kernel32")
        k.CreateMutexW.restype, k.CreateMutexW.argtypes = P, (P, ct.c_int, ct.c_wchar_p)
        k.WaitForSingleObject.restype, k.WaitForSingleObject.argtypes = U, (P, U)
        k.ReleaseMutex.argtypes = (P,)
        self.name = k.CreateMutexW(None, 0, "Local\\NovidOwnWifi")

    def take(self):
        return self.k.WaitForSingleObject(self.name, 0) in (0, 0x80)     # 0x80: its last owner ended without a word

    def free(self):
        self.k.ReleaseMutex(self.name)


def own_wifi():
    """Is this computer's own Wi-Fi on?"""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.bind((OWN, 0))
        return True
    except OSError:
        return False
    finally:
        s.close()


class Band:
    """Looks now and then, and repairs.  ``busy``: somebody looks at a picture
    on the PSP; then a repair comes at most once an hour, and he is told."""

    def __init__(self, radio, log=print, busy=lambda: False, say=lambda text: None, hotspot=own_wifi_to, on=switched_on, own=own_wifi,
                 shown=show, sleep=time.sleep, clock=time.monotonic, alone=None):
        self.radio, self.log, self.busy, self.say, self.hotspot = radio, log, busy, say, hotspot
        self.on, self.own, self.shown, self.sleep, self.clock, self.alone = on, own, shown, sleep, clock, alone or Alone()
        self.last, self.rest, self.failed, self.searches = -HOUR, 0.0, 0, True

    def _calm(self, connected):
        """No searches while somebody looks at the PSP and all is connected."""
        want = not (connected and self.busy())
        if want != self.searches and self.radio.searches(want):
            self.searches = want

    def step(self):
        """One look.  True when the home Wi-Fi was brought back to 2.4 GHz."""
        now = self.radio.link()
        self._calm(now is not None)
        if now is None:
            return False
        if now[0] <= 14:
            if self.failed:                    # it came back without us
                self.failed = 0
                self.shown(True)
            return False
        t = self.clock()
        if t < self.rest or not self.on() or not self.own() or (self.busy() and t < self.last + HOUR):
            return False
        return self.repair(now[1])

    def repair(self, c):
        if not self.alone.take():              # its own program is at work: next look
            return False
        self.last = self.clock()
        self.say(SOON)
        self.sleep(1.5)                        # so that it can be read
        done, why = False, "its 2.4 GHz sender is not in reach"
        try:
            self.hotspot(False)
            good = self._find(c.to.name)
            if good is not None:
                done, why = self._join(c, good[2]), "did not come to 2.4 GHz"
        finally:
            self.hotspot(True)
            self.alone.free()
        if done:
            self.failed, self.rest = 0, self.clock() + 300
            self.log("the home Wi-Fi had gone to 5 GHz: on 2.4 GHz again after %.0f s" % (self.clock() - self.last))
        else:                                  # 10, 20, 40 ... minutes, 6 hours at most
            self.failed += 1
            self.rest = self.clock() + min(6 * HOUR, 300 * 2 ** self.failed)
            self.log("the home Wi-Fi is on 5 GHz and " + why)
        self.shown(done)
        return done

    def _find(self, name):
        """The strongest 2.4 GHz sender of this network."""
        end = self.clock() + SEEK
        while self.clock() < end:
            self.radio.look_around(name)
            soon = self.clock() + 3.5          # Windows takes up to 4 s for it
            while self.clock() < soon:
                self.sleep(0.25)
                good = [s for s in self.radio.senders(name) if s[0] < 3000 and s[1] >= WEAKEST]
                if good:
                    return good[0]
        return None

    def _join(self, c, mac):
        if not self.radio.join(c.profile, mac):
            end = self.clock() + 15
            while self.clock() < end:
                self.sleep(1)
                now = self.radio.link()
                if now and now[0] <= 14:
                    return True
        if self.radio.link() is None:          # never leave it without Wi-Fi
            self.radio.join(c.profile)
            self.sleep(6)
        return False

    def run(self, done=None):
        while done is None or not done.is_set():
            try:
                self.step()
            except Exception as e:
                self.log("%s: %s" % (type(e).__name__, str(e)[:80]))
                self.rest = self.clock() + 1800
            self.sleep(LOOK)


def start(relay):
    """The guard as a thread of the relay; None where there is no such card."""
    def log(text):
        print("%s Wi-Fi: %s" % (time.strftime("%H:%M:%S"), text), flush=True)

    def say(text):
        for view in list(relay.views.values()):
            view.tell(text)

    def busy():                                # a picture is open, or it did
        return bool(relay.views) or time.time() - relay.status.get("seen", 0) < 45      # something a moment ago
    try:
        band = Band(Radio(), log, busy, say)
    except (OSError, AttributeError):
        return None
    threading.Thread(target=band.run, name="wifi-band", daemon=True).start()
    return band


def pings(ip, n=20):
    """(answers, middle, slowest) in ms, by Windows' own ping."""
    r = subprocess.run(["ping", "-n", str(n), "-w", "800", ip], capture_output=True, text=True, creationflags=0x08000000).stdout
    t = sorted(int("".join(x for x in p.split("ms")[0] if x.isdigit()) or 0) for p in r.replace("<", "=").split("time=")[1:])
    return (len(t), t[len(t) // 2], t[-1]) if t else (0, 0, 0)


def main(argv):
    radio = Radio()
    now = radio.link()
    if now is None:
        print("no connection")
        return 1
    print("channel %d, signal %d %%, %d Mbps | switch %s, own Wi-Fi %s" % (now[0], now[1].to.quality, now[1].to.down // 1000,
                                                                          "on" if switched_on() else "off", "on" if own_wifi() else "off"))
    print("this network's senders:", ", ".join("%d MHz %d dBm" % s[:2] for s in radio.senders(now[1].to.name)))
    if argv[1:] == ["now"]:
        ways = ("192.168.1.1",)
        print("before:", [pings(a, 12) for a in ways], flush=True)
        done = now[0] > 14 and Band(radio).repair(now[1])
        time.sleep(8)
        print("moved" if done else "not moved", "| after:", [pings(a, 12) for a in ways], "channel", (radio.link() or (0,))[0], flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
