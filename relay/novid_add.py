"""The page "Add games" for the Toughbook's own browser: well-known websites
by category, and what is downloaded there gets to the PSP by itself.

While the page is open, and for two hours after, new files in the owner's
Downloads folder are looked at.  A PSP game goes onto the PSP's list and a film
to the films after one tap on this page.  With "add_by_itself" that tap is not
needed for a file that was clicked on one of the websites of the page.  The file
in Downloads stays where it is, and nothing is ever run.
"""
import base64
import ctypes
import os
import re
import shutil
import threading
import time
import urllib.parse
import uuid

WAIT = 2 * 3600
GAMES = (".zip", ".pbp", ".7z", ".rar")


def downloads():
    """The owner's Downloads folder, wherever Windows keeps it."""
    try:
        guid = (ctypes.c_ubyte * 16)(*uuid.UUID(
            "374DE290-123F-4565-9164-39C4925E467B").bytes_le)
        p = ctypes.c_wchar_p()
        if not ctypes.windll.shell32.SHGetKnownFolderPath(
                ctypes.byref(guid), 0, None, ctypes.byref(p)):
            path = p.value
            ctypes.windll.ole32.CoTaskMemFree(p)
            return path
    except (AttributeError, OSError):
        pass
    return os.path.join(os.path.expanduser("~"), "Downloads")


def came_from(path, noted="ReferrerUrl|HostUrl"):
    """The websites Windows noted for a download: the one with the link that
    was clicked (ReferrerUrl) and the one that sent the file (HostUrl)."""
    try:
        with open(path + ":Zone.Identifier", encoding="utf-8",
                  errors="replace") as f:
            urls = re.findall(r"^(?:%s)=(\S+)" % noted, f.read(8192), re.M)
        return [site(u) for u in urls if site(u)]
    except (OSError, ValueError):
        return []


def site(url):
    try:
        return re.sub(r"^www\.", "", (urllib.parse.urlsplit(url).hostname
                                      or "").lower())[:80]
    except ValueError:
        return ""


class Arrivals:
    """game(path): the name of the game in a zip or PBP, None when there is
    none (relay.game_inside: it looks at the program that would be installed)."""

    def __init__(self, relay, films, title, game, wrong, folder=downloads):
        self.relay, self.films, self.film_title = relay, films, title
        self.game, self.wrong, self.folder = game, wrong, folder
        self.pace, self.lock, self.turn = 2.0, threading.Lock(), \
            threading.Lock()
        self.until, self.running, self.known = 0, False, {}
        self.news = []          # what came, newest last
        self.offers = {}        # file name -> {"what", "title"}: needs a tap

    def _files(self):
        out = {}
        try:
            with os.scandir(self.folder()) as d:
                for e in d:
                    if e.is_file():
                        s = e.stat()
                        out[e.name] = (s.st_size, s.st_mtime_ns)
        except OSError:
            pass
        return out

    def opened(self):
        """The page is open: watch from now on."""
        with self.lock:
            self.until = time.monotonic() + WAIT
            if self.running:
                return
            self.running, self.known = True, self._files()
        threading.Thread(target=self._run, name="downloads",
                         daemon=True).start()

    def _run(self):
        try:
            self._older()
            before = {}
            while time.monotonic() < self.until:
                time.sleep(self.pace)
                now = self._files()
                for name, it in now.items():
                    if self.known.get(name) == it:
                        continue
                    kind = name.lower().endswith(GAMES + self.films)
                    if not kind or it[0] and before.get(name) == it:
                        self.known[name] = it          # it is whole
                        if kind:
                            self.arrived(name)
                before = now
        finally:
            with self.lock:
                self.running = False

    def _older(self):
        """PSP games that were in Downloads before, newest first."""
        have = {(r["url"][5:].rsplit("-", 1)[0], str(r["size_kb"]))
                for r in self.relay.catalog()}
        for name in sorted(self.known, key=lambda n: -self.known[n][1])[:200]:
            if len(self.offers) >= 8:
                break
            if not name.lower().endswith(GAMES[:2]) or (
                    self.stem(name), str(max(1, self.known[name][0] >> 10))
                    ) in have:
                continue
            title = self.game(os.path.join(self.folder(), name))
            if title:
                self.offers[name] = {"what": "game", "title": title[:80]}

    @staticmethod
    def stem(name):                        # as GameStore.keep names it
        return re.sub(r"[^a-z0-9]+", "-", os.path.splitext(name)[0].lower()
                      ).strip("-")[:20].strip("-") or "game"

    def listed(self, path, kind):
        """Was this file clicked on one of the websites on the page?  Who sent
        it is not enough: some of them keep files for everybody, and any other
        website can start such a download."""
        if self.relay.cfg.get("add_by_itself") is not True:
            return False
        good = [site(r[5]) for r in self.relay.sites(kind)]
        return any(s == g or s.endswith("." + g)
                   for s in came_from(path, "ReferrerUrl") for g in good if g)

    def arrived(self, name):
        path = os.path.join(self.folder(), name)
        if name.lower().endswith(self.films):
            if not self.listed(path, "films"):
                self.offers[name] = {"what": "film",
                                     "title": self.film_title(name)[:80]}
                return
        elif not self.listed(path, "games"):
            title = self.game(path) if name.lower().endswith(GAMES[:2]) \
                else name                  # what is in there shows with the tap
            if title:
                self.offers[name] = {"what": "game", "title": title[:80]}
                return
        self.take(name)

    def tapped(self, name):
        """The owner's tap on something the page offered."""
        if name not in self.offers:
            raise self.wrong("that file is not on the list any more", 404)
        self.take(name)

    def take(self, name):
        path = os.path.join(self.folder(), name)
        with self.turn:
            offer = self.offers.pop(name, None)
            what, title, why = "no", name, ""
            try:
                if name.lower().endswith(self.films):
                    offer = offer or {"what": "film",
                                      "title": self.film_title(name)[:80]}
                    self._film(path, name)
                    what, title = "film", self.film_title(name)
                elif name.lower().endswith(GAMES[:2]) and \
                        not self.game(path):
                    why = "not a PSP game"
                else:
                    e = self.relay.games.keep(
                        path, name, self.relay.catalog_path,
                        (came_from(path) or [""])[-1])
                    what, title = "game", e["title"]
            except self.wrong as e:
                why = "not a PSP game" if e.status == 415 else str(e)
            except OSError as e:
                why = e.strerror or "it could not be read"
            if why and offer:
                self.offers[name] = offer
            self.news.append({"n": len(self.news) + 1, "what": what,
                              "title": title[:120], "why": why[:120]})

    def _film(self, path, name):
        top = (self.relay.movie_dirs() or [
            os.path.join(self.relay.base, "movies")])[0]
        os.makedirs(top, exist_ok=True)
        to = os.path.join(top, name)
        there = os.path.exists(to)
        if there and os.path.getsize(to) == os.path.getsize(path):
            return
        if not there:
            try:                # the same file in both folders: no space used
                return os.link(path, to)
            except OSError:
                pass
        part = to + ".part"
        try:
            shutil.copyfile(path, part)
            for tries in range(8):      # Windows: a scanner can have it open
                try:
                    return os.replace(part, to)
                except PermissionError:
                    if tries == 7:
                        raise self.wrong("the film with this name is playing. "
                                         "Stop it, then tap here again", 409)
                    time.sleep(0.1)
        finally:
            if os.path.exists(part):
                os.remove(part)

    def state(self, after):
        return {"alone": self.relay.cfg.get("add_by_itself") is True,
                "news": [x for x in self.news if x["n"] > after],
                "offers": [dict(x, name=n) for n, x in
                           list(self.offers.items())]}


def page(folder, fonts):
    """The page as bytes; the font is the one of the card page."""
    with open(os.path.join(folder, "page.html"), encoding="utf-8") as f:
        text = f.read()
    try:
        with open(os.path.join(fonts, "lexend.woff2"), "rb") as f:
            font = base64.b64encode(f.read()).decode()
    except OSError:
        font = ""
    return text.replace("@FONT@", font).encode()
