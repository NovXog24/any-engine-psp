"""The page "Add games": which files get to the PSP, and who may open it."""
import http.client, io, json, os, shutil, struct, tempfile, threading, time, unittest, zipfile
from unittest import mock
import relay
from test_relay import AT_HOME

HERE = os.path.dirname(os.path.abspath(__file__))
LISTED = "https://dlhb.gamebrew.org/x"             # one of the sites on the page


def pbp(title):
    keys, vals = b"TITLE\0", title.encode() + b"\0"
    sfo = b"\0PSF" + struct.pack("<IIII", 0x101, 36, 36 + 8, 1) + struct.pack(
        "<HHIII", 0, 0x204, len(vals), len(vals), 0) + keys.ljust(8, b"\0") + vals
    at = 40
    offs = [at] + [at + len(sfo)] * 7
    return b"\0PBP" + struct.pack("<I8I", 0x10000, *offs) + sfo + b"\x7fELF" + b"x" * 400


def pack(title, where="PSP/GAME/Cave/EBOOT.PBP"):
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        z.writestr(where, pbp(title))
    return b.getvalue()


class AddGames(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.base = os.path.join(self.dir, "relay")
        self.down = os.path.join(self.dir, "Downloads")
        self.films = os.path.join(self.dir, "media", "Movies")
        for d in (self.base, self.down, self.films):
            os.makedirs(d)
        shutil.copytree(os.path.join(HERE, "add"), os.path.join(self.base, "add"))
        shutil.copy(os.path.join(HERE, "sites.txt"), self.base)
        self.put("old game.zip", pack("Old Game"))
        self.put("PSP Update 6.61.zip", pack("PSP(TM) Update ver 6.61"))
        self.put("ANY_ENGINE_5.zip", pack("ANY Engine v5"))
        self.put("letter.zip", pack("x", "letter.txt"))
        with open(os.path.join(self.base, "catalog.csv"), "w") as f:
            f.write("id,title,author,category,size_kb,url,license_note,icon_url\n")
        with open(os.path.join(self.base, "config.json"), "w") as f:
            json.dump(dict(AT_HOME, pairing_key="k" * 24,
                           movie_dirs=[self.films]), f)
        self.srv = relay.make_server(os.path.join(self.base, "config.json"),
                                     "127.0.0.1", 0, quiet=True)
        self.relay, self.cfg = self.srv.relay, self.srv.relay.cfg
        self.relay.arrivals.folder = lambda: self.down
        self.relay.arrivals.pace = .15
        self.port = self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def tearDown(self):
        self.relay.arrivals.until = 0
        self.srv.shutdown(); self.srv.server_close()
        time.sleep(.3)
        shutil.rmtree(self.dir, ignore_errors=True)

    def put(self, name, data, zone=None, host=None):
        with open(os.path.join(self.down, name), "wb") as f:
            f.write(data)
        if zone:
            with open(os.path.join(self.down, name + ":Zone.Identifier"), "w") as f:
                f.write("[ZoneTransfer]\nZoneId=3\nReferrerUrl=%s\n%s" % (
                    zone, "HostUrl=%s\n" % host if host else ""))

    def ask(self, method="GET", path="/local/add", body=None, **headers):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        h = {"X-Novid-Local": "1"}
        h.update({k.replace("_", "-"): v for k, v in headers.items() if v})
        h = {k: v for k, v in h.items() if v}
        if headers.get("X_Novid_Local", 1) is None:
            h.pop("X-Novid-Local")
        c.request(method, path, body, h)
        r = c.getresponse()
        return r.status, r.read(), r.headers

    def state(self, n=0):
        s, b, _ = self.ask(path="/local/add?n=%d" % n)
        self.assertEqual(s, 200, b)
        return json.loads(b)

    def until(self, what, seconds=8):
        end = time.time() + seconds
        while time.time() < end:
            d = self.state()
            if what(d):
                return d
            time.sleep(.1)
        self.fail(d)

    def test_page_only_here(self):
        s, b, h = self.ask(path="/add-games", X_Novid_Local=None)
        self.assertEqual((s, h["X-Frame-Options"]), (200, "DENY"))
        self.assertIn(b"Add games", b)
        self.assertEqual(self.ask(X_Novid_Local=None)[0], 403)
        self.assertEqual(self.ask(Host="evil.example:%d" % self.port)[0], 403)
        self.assertEqual(self.ask(path="/add-games", Host="evil.example")[0], 403)
        self.assertEqual(self.ask("POST", "/add-games")[0], 405)
        self.assertFalse(self.relay.arrivals.running)

    def test_what_was_there_needs_a_tap(self):
        d = self.until(lambda d: d["offers"])
        self.assertEqual([(o["name"], o["what"], o["title"]) for o in d["offers"]],
                         [("old game.zip", "game", "Old Game")])
        self.assertEqual(d["games"], [])
        self.assertEqual(len([r for r in d["sites"] if r[0] == "games"]), 11)
        self.assertEqual(self.ask("POST", body=json.dumps({"take": "letter.zip"}))[0], 404)
        self.assertEqual(self.ask("POST", body=json.dumps({"take": "../relay/config.json"}))[0], 404)
        s, b, _ = self.ask("POST", body=json.dumps({"take": "old game.zip"}))
        d = json.loads(b)
        self.assertEqual((s, d["games"], d["offers"]), (200, ["Old Game"], []))
        self.assertEqual(d["news"][-1]["what"], "game")
        self.assertTrue(os.path.exists(os.path.join(self.down, "old game.zip")))

    def test_a_new_game_goes_by_itself(self):
        self.state(); time.sleep(.4)
        half = pack("Cave Story")
        self.put("cave.zip.crdownload", half[:100])
        self.put("cave.zip", b"", LISTED)             # as Firefox does it
        time.sleep(.6)
        self.assertEqual(self.state()["news"], [])
        self.put("cave.zip", half, LISTED)
        d = self.until(lambda d: d["news"])
        self.assertEqual((d["news"][0]["what"], d["news"][0]["title"], d["games"]),
                         ("game", "Cave Story", ["Cave Story"]))
        self.put("Loose.PBP", pbp("Loose Game"), LISTED)
        self.until(lambda d: d["games"] == ["Cave Story", "Loose Game"])
        with open(os.path.join(self.base, "catalog.csv")) as f:
            self.assertEqual(f.read().count("kept:"), 2)

    def test_not_a_game(self):
        self.state(); time.sleep(.4)
        self.put("update.zip", pack("PSP(TM) Update ver 6.61"))
        d = self.until(lambda d: d["news"])
        self.assertEqual((d["news"][0]["what"], d["news"][0]["why"], d["games"]),
                         ("no", "not a PSP game", []))
        self.put("dosgame.zip", pack("x", "GAME.EXE"))
        d = self.until(lambda d: len(d["news"]) > 1)
        self.assertEqual(d["news"][1]["why"], "not a PSP game")
        self.put("notes.txt", b"hello")
        time.sleep(.6)
        self.assertEqual(len(self.state()["news"]), 2)

    def test_programs_that_change_the_psp_stay_out(self):
        """one wrong start of such a program and the PSP never starts again"""
        for title in ("ARK-4 cIPL Flasher", "Chronoswitch Downgrader", "Despertar del Cementerio 8",
                      "6.20 Permanent Patch", "PRO Update", "idstorage manager"):
            self.assertTrue(relay.not_a_game(title), title)
        for title in ("Newton Voyage", "Open Arkanoid", "Noah's Ark", "Darkness"):
            self.assertEqual(relay.not_a_game(title, "newton_1p5_firmware.zip", "NEWTON_1P5_FIRMWARE"), "", title)

    def test_a_game_from_elsewhere_needs_a_tap(self):
        """any website can make a browser save a file without a question"""
        self.state(); time.sleep(.4)
        self.put("free.zip", pack("Free Game"), "https://somewhere.example/x")
        self.put("nowhere.PBP", pbp("From Nowhere"))
        self.put("packed.7z", b"7z\xbc\xaf\x27\x1c" + b"x" * 99)
        # one that a website of the list only sent, for a link on another page
        self.put("sent.zip", pack("Sent Along"), "https://somewhere.example/y",
                 "https://dlhb.gamebrew.org/y.zip")
        d = self.until(lambda d: len(d["offers"]) == 5)
        self.assertEqual(({o["title"] for o in d["offers"]}, d["games"], d["news"]),
                         ({"Old Game", "Free Game", "From Nowhere", "Sent Along",
                           "packed.7z"}, [], []))
        s, b, _ = self.ask("POST", body=json.dumps({"take": "free.zip"}))
        self.assertEqual((s, json.loads(b)["games"]), (200, ["Free Game"]))

    def test_no_false_version_of_the_app(self):
        """What counts is the program that would be installed, for every kind of archive."""
        self.state(); time.sleep(.4)
        b = io.BytesIO()
        with zipfile.ZipFile(b, "w") as z:            # shows one, brings the other
            z.writestr("EBOOT.PBP", pbp("Nice Game"))
            z.writestr("PSP/GAME/NICE/EBOOT.PBP", pbp("ANY Engine v99.9"))
        two = b.getvalue()
        def unpack(path, out):
            with open(out, "wb") as f:
                f.write(two)
        with mock.patch.object(relay, "tar_to_zip", unpack):
            self.put("nice.zip", two, LISTED)
            self.put("nice.7z", b"7z\xbc\xaf\x27\x1c" + b"x" * 99, LISTED)
            self.put("nice.rar", b"Rar!\x1a\x07\x01\x00" + b"x" * 99, LISTED)
            self.put("folder.zip", pack("Nice Game", "PSP/GAME/ANY_ENGINE/EBOOT.PBP"), LISTED)
            self.put("any-engine 7.zip", pack("Nice Game"), LISTED)
            self.put("launcher.zip", pack("Nice Game", "PSP/GAME/launcher/EBOOT.PBP"), LISTED)
            d = self.until(lambda d: len(d["news"]) == 6)
        self.assertEqual(([x["what"] for x in d["news"]], d["games"]), (["no"] * 6, []))
        self.assertIn("only from the Toughbook", str(d["news"]))
        self.assertEqual(self.relay.catalog(), [])
        self.assertEqual(os.listdir(self.relay.games.kept), [])
        self.assertEqual(self.relay.newer_app("ANY ENGINE 6.4"), "")

    def test_films(self):
        self.state(); time.sleep(.4)
        self.put("The.General.1926.mp4", b"film" * 900, "https://archive.org/details/x")
        d = self.until(lambda d: d["news"])
        self.assertEqual((d["news"][0]["what"], d["news"][0]["title"]), ("film", "The General 1926"))
        self.assertTrue(os.path.exists(os.path.join(self.films, "The.General.1926.mp4")))
        self.put("my holiday.mp4", b"mine" * 900, "https://www.icloud.com/x")
        d = self.until(lambda d: any(o["what"] == "film" for o in d["offers"]))
        self.assertFalse(os.path.exists(os.path.join(self.films, "my holiday.mp4")))
        self.ask("POST", body=json.dumps({"take": "my holiday.mp4"}))
        self.assertTrue(os.path.exists(os.path.join(self.films, "my holiday.mp4")))

    def test_a_film_that_plays_is_not_replaced(self):
        """Windows says no while somebody has it open: it waits for a tap."""
        self.state(); time.sleep(.4)
        there = os.path.join(self.films, "The.General.1926.mp4")
        os.makedirs(self.films, exist_ok=True)
        with open(there, "wb") as f:
            f.write(b"old" * 100)
        real, plays = os.replace, [True]
        def replace(a, b):
            if plays[0] and b == there:
                raise PermissionError(13, "in use")
            return real(a, b)
        with mock.patch.object(os, "replace", replace):
            self.put("The.General.1926.mp4", b"film" * 900, "https://archive.org/details/x")
            d = self.until(lambda d: d["news"])
            self.assertIn("playing", d["news"][0]["why"])
            self.assertIn("The.General.1926.mp4", [o["name"] for o in d["offers"]])
            self.assertEqual(sorted(os.listdir(self.films)), ["The.General.1926.mp4"])
            self.assertEqual(os.path.getsize(there), 300)       # the old one is whole
            plays[0] = False
            self.ask("POST", body=json.dumps({"take": "The.General.1926.mp4"}))
            self.assertEqual(os.path.getsize(there), 3600)
        self.assertEqual(sorted(os.listdir(self.films)), ["The.General.1926.mp4"])

    def test_the_psp_gets_it(self):
        self.state(); time.sleep(.4)
        self.put("cave.zip", pack("Cave Story"), LISTED)
        self.until(lambda d: d["games"])
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        c.request("GET", "/catalog", headers={"X-AE-Key": self.cfg.get("pairing_key")})
        r = c.getresponse(); b = r.read()
        self.assertIn(b"Cave Story", b)


if __name__ == "__main__":
    unittest.main()
