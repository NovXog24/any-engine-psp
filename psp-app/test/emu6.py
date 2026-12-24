#!/usr/bin/env python3
"""The PSP program itself (EBOOT.PBP) in the PPSSPP emulator, over the protected link, against the real relay and a real Chromium.
    PPSSPP=<PPSSPPHeadless> python3 test/emu6.py [Emu.test_pages]       pictures in test/live6/emu_*.png"""
import os, shutil, subprocess, sys, threading, time, unittest
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import live6 as L
EMU = os.environ.get("PPSSPP", "PPSSPPHeadless")               # built from github.com/hrydgard/ppsspp with -DHEADLESS=ON
PBP = os.path.abspath(os.environ.get("PBP") or os.path.join(L.ROOT, "EBOOT.PBP"))


class Emu(L.WebBase):
    def emu(self, press, shots, secs, config=""):
        ident, key = self.srv.relay.keys.add("emu")
        card = os.path.join(self.tmp.name, "card")
        app = os.path.join(card, "PSP", "GAME", "ANY_ENGINE")
        os.makedirs(app)
        shutil.copy(PBP, os.path.join(app, "EBOOT.PBP"))
        with open(os.path.join(app, "config.txt"), "w") as f:
            f.write("relay_ip=127.0.0.1\nrelay_port=%d\nrelay_key=%s\nlink_id=%s\nlink_key=%s\n%s" % (self.port, L.t.KEY, ident, key, config))
        ini = os.path.join(self.tmp.name, "on.ini")
        with open(ini, "w") as f:
            f.write("[Network]\nEnableWlan = True\n")
        cmd = [EMU, "--graphics=software", "--memstick=" + card, "--appendconfig=" + ini, "--timeout-emulated=%d" % secs, "--press=" + ",".join("%g:0x%x" % p for p in press),
               "--screenshot-at=" + ",".join("%g:%s/%s.raw.png" % (s, self.tmp.name, n) for s, n in shots), os.path.join(app, "EBOOT.PBP")]
        t0 = time.time()
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=100)
        print("  emulated %d s in %.0f s" % (secs, time.time() - t0), (r.stdout + r.stderr)[-200:].replace("\n", " | "))
        from PIL import Image
        for _, n in shots:
            p = os.path.join(self.tmp.name, n + ".raw.png")
            self.assertTrue(os.path.exists(p), n)
            Image.open(p).convert("RGB").crop((0, 0, 480, 272)).save(os.path.join(L.OUT, "emu_%s.png" % n))
        with open(os.path.join(app, "config.txt")) as f:
            return card, f.read()

    def test_web(self):
        L.t.Site.pages["/"] = L.t.Site.pages["/moving"]
        self.srv.relay.cfg.change({"web_home": self.url("/moving")})
        card, cfg = self.emu([(8, L.START), (8.6, L.CIRCLE)], [(1.0, "splash"), (7, "home"), (8.5, "map"), (16, "web1"), (22, "web2")], 24)
        logs = "".join(open(os.path.join(dp, f), errors="replace").read() for dp, _, fs in os.walk(self.srv.relay.base) for f in fs if f.endswith(".log"))
        for l in logs.splitlines():
            if "live" in l:
                print("   ", l[-200:])
        print("  files in the app's folder:", sorted(os.listdir(os.path.join(card, "PSP/GAME/ANY_ENGINE"))))

    def test_pages(self):
        self.emu([(7, L.START), (7.5, L.CROSS), (10, L.START), (10.5, L.LEFT), (13, L.START), (13.5, L.RIGHT), (16, L.START), (16.5, L.TRI), (19, L.START), (19.5, L.SELECT)],
                 [(9.5, "games"), (12.5, "movies"), (15.5, "music"), (18.5, "silence"), (21.5, "setup")], 23)


if __name__ == "__main__":
    unittest.main(verbosity=2)
