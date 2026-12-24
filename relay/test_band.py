"""The guard of the Wi-Fi band, with a stand-in for the Wi-Fi card."""
import json
import os
import tempfile
import threading
import types
import unittest

import novid_band as band

FAST, SLOW = (5220, -44, b"\\1\\1\\1\\1\\1\\1"), (2462, -37, b"\\1\\1\\1\\1\\1\\2")


class FakeRadio:
    def __init__(self):
        self.channel, self.did, self.own = 44, [], True
        self.may, self.listens = [], True          # Windows' own searches
        self.heard, self.takes, self.lost = [SLOW, FAST], True, False
        self.link_ = types.SimpleNamespace(
            profile="home", to=types.SimpleNamespace(name="home"))

    def link(self):
        return None if self.lost else (self.channel, self.link_)

    def look_around(self, name):
        self.did.append("look")

    def searches(self, on):
        self.may.append(on)
        return self.listens

    def senders(self, name):
        # while the own Wi-Fi is on, the card does not hear the other one
        return [s for s in self.heard if s[0] > 3000 or not self.own]

    def join(self, profile, mac=None):
        self.did.append(("join", profile, mac))
        if mac and self.takes:
            self.channel = 11
        elif mac:
            self.lost = True
        else:
            self.lost = False
        return 0


class FakeTurn:
    """Who may switch the own Wi-Fi: the guard or another program."""
    def __init__(self):
        self.other, self.mine = False, False

    def take(self):
        self.mine = not self.other
        return self.mine

    def free(self):
        assert self.mine
        self.mine = False


class TestBand(unittest.TestCase):
    def setUp(self):
        self.radio, self.now, self.said = FakeRadio(), 1000.0, []
        self.used, self.wanted, self.truth, self.logged = False, True, [], []

        def hotspot(on):
            self.radio.did.append("own on" if on else "own off")
            self.radio.own = on

        def sleep(seconds):
            self.now += seconds
        self.turn = FakeTurn()
        self.band = band.Band(
            self.radio, self.logged.append, lambda: self.used,
            self.said.append, hotspot, lambda: self.wanted,
            lambda: self.radio.own, self.truth.append, sleep,
            lambda: self.now, self.turn)

    def tearDown(self):
        self.assertFalse(self.turn.mine)           # always given back

    def test_puts_it_right_and_then_rests(self):
        self.assertTrue(self.band.step())
        self.assertEqual(self.radio.did, [
            "own off", "look", ("join", "home", SLOW[2]), "own on"])
        self.assertEqual((self.radio.channel, self.truth), (11, [True]))
        self.assertEqual(self.said, [band.SOON])
        self.assertLessEqual(len(band.SOON), 60)
        self.assertIn("2.4 GHz again", self.logged[0])
        self.assertFalse(self.band.step())         # all is well
        self.radio.channel = 44                    # again so soon? Later
        self.assertFalse(self.band.step())
        self.now += 301
        self.assertTrue(self.band.step())

    def test_somebody_looks_at_the_psp(self):
        self.used = True
        self.assertTrue(self.band.step())          # better once now
        self.radio.channel = 44
        self.now += 1800
        self.assertFalse(self.band.step())         # but not all the time
        self.used = False
        self.assertTrue(self.band.step())          # a quiet moment
        self.radio.channel, self.used = 44, True
        self.now += 3700
        self.assertTrue(self.band.step())

    def test_no_searches_while_the_psp_looks(self):
        r, self.radio.channel = self.radio, 11
        self.band.step()
        self.assertEqual(r.may, [])                # nobody looks: as always
        self.used = True
        self.band.step()
        self.band.step()
        self.assertEqual(r.may, [False])           # told once
        r.lost = True                              # out of the house: search!
        self.band.step()
        self.assertEqual(r.may, [False, True])
        r.lost = False
        self.band.step()
        self.used = False
        self.band.step()
        self.assertEqual(r.may, [False, True, False, True])
        self.used, r.listens = True, False         # Windows says no: again
        self.band.step()
        self.band.step()
        self.assertEqual(r.may[4:], [False, False])
        self.assertEqual((r.did, self.said), ([], []))

    def test_one_at_a_time(self):
        self.used, self.turn.other = True, True    # another program works
        self.assertFalse(self.band.step())
        self.assertEqual((self.radio.did, self.said), ([], []))
        self.turn.other = False
        self.now += 20
        self.assertTrue(self.band.step())          # the next look does it

    def test_switch_or_own_wifi_off(self):
        self.wanted = False
        self.assertFalse(self.band.step())
        self.wanted, self.radio.own = True, False
        self.assertFalse(self.band.step())
        self.radio.own, self.radio.lost = True, True
        self.assertFalse(self.band.step())
        self.assertEqual(self.radio.did, [])

    def test_nothing_to_go_to(self):
        self.radio.heard = [FAST, (2462, -85, SLOW[2])]
        gaps, before = [], self.now
        for _ in range(6):
            while not self.radio.did:
                self.band.step()
                self.now += 20
            self.assertEqual((self.radio.did[0], self.radio.did[-1]),
                             ("own off", "own on"))
            self.assertFalse([d for d in self.radio.did if d[0] == "join"])
            gaps.append(round((self.now - before) / 60))
            before = self.now
            self.radio.did.clear()
        self.assertEqual(self.truth, [False] * 6)
        self.assertLess(gaps[0], 2)
        self.assertEqual([round(g / 10) for g in gaps[1:]], [1, 2, 4, 8, 16])
        self.radio.channel = 6                     # it came by itself
        self.band.step()
        self.assertEqual(self.truth[-1], True)

    def test_never_without_wifi(self):
        self.radio.takes = False                   # the router says no
        self.assertFalse(self.band.step())
        self.assertEqual(self.radio.did[-2:], [("join", "home", None),
                                               "own on"])
        self.assertEqual(self.radio.link()[0], 44)
        self.assertEqual(self.truth, [False])

    def test_goes_on_after_a_mistake(self):
        done, tries = threading.Event(), []

        def hotspot(on):
            tries.append(on)
            if not on:
                raise OSError("no such script")
            done.set()
        self.band.hotspot = hotspot
        self.band.run(done)
        self.assertEqual(tries, [False, True])     # it starts in any case
        self.assertIn("no such script", self.logged[0])
        self.assertFalse(self.band.step())         # and not at once again

    def test_the_switch(self):
        with tempfile.TemporaryDirectory() as d:
            file = os.path.join(d, "radio.json")
            self.assertFalse(band.switched_on(file))
            band.show(False, file)
            self.assertFalse(os.path.exists(file))
            with open(file, "w", encoding="utf-8-sig") as f:
                json.dump({"on": True, "prefer": 1, "line": "x", "speed": 52,
                           "measured": {"after": [1]}}, f)
            self.assertTrue(band.switched_on(file))
            band.show(False, file)
            got = band.state(file)
            self.assertEqual((got["on"], got["line"], got["speed"],
                              got["measured"]),
                             (False, band.GONE, 52, {"after": [1]}))
            self.assertTrue(band.switched_on(file))    # still wanted
            band.show(True, file)
            self.assertIs(band.state(file)["on"], True)
            with open(file, "w") as f:
                f.write("{")
            self.assertFalse(band.switched_on(file))

    @unittest.skipIf(os.name == "nt", "there is a card")
    def test_a_computer_without_that(self):
        self.assertIsNone(band.start(None))


if __name__ == "__main__":
    unittest.main()
