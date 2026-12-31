"""A pretend radio with a known clock error among pretend stations: what selfcheck finds, and that it leaves nothing changed."""
import os, random, tempfile, unittest
from unittest import mock
import selfcheck as sc

FALL = ((0, 0), (5, .5), (10, 5), (12, 8), (14, 13), (16, 22), (20, 40), (999, 40))  # kHz from the middle, dB
STATIONS = [392_000_000 + n * 500_000 for n in range(8)] + [426_000_000, 427_000_000, 428_000_000]  # made up
HOME = 428_000_000

def fall(khz):
    for (a, x), (b, y) in zip(FALL, FALL[1:]):
        if khz <= b:
            return x + (y - x) * (khz - a) / (b - a)
    return 40

class Pretend:
    def __init__(self, ppm=0.0, stations=STATIONS, flags=0, mode=sc.NFM, active=True, narrow=(), off={}, top={}, fails=None, mutes=True):
        self.ppm, self.stations, self.narrow, self.off, self.fails, self.mutes = ppm, stations, narrow, off, fails, mutes
        self.top = top
        self.flags, self.hz, self.mode, self.active, self.open = flags, HOME, mode, active, False
        self.rnd, self.asked, self.changed, self.loud, self.scope = random.Random(1), 0, False, False, False
        self.tilt = {f: self.rnd.gauss(0, .05) for f in stations}  # dB per kHz, by reflections

    def hears(self, told):
        at, best = told * (1 + self.ppm * 1e-6), -98
        for f in self.stations:
            khz = (at - f * (1 + self.off.get(f, 0) * 1e-6)) / 1000
            if abs(khz) < 40:
                best = max(best, self.top.get(f, -60) - fall(abs(khz)) + self.tilt[f] * khz * (abs(khz) < 12))
        for f in self.narrow:
            best = max(best, -55 - 6 * abs(at - f) / 1000)
        return best - 20 * (best < -78) + self.rnd.gauss(0, .5)  # the sudden drop of the real receiver

    def told(self, hz): return round(hz / 10) * 10
    def state(self):
        self.asked += 1
        if self.fails and self.asked == self.fails[0]:
            raise self.fails[1]
        return self.flags | sc.OPEN * self.open, self.hz, self.mode, self.hears(self.hz), self.active
    def tune(self, hz): self.hz, self.changed = hz, True
    def mute(self, on): self.flags, self.changed = sc.MUTED * bool(on and self.mutes), True
    def monitor(self):
        self.open, self.changed = not self.open, True
        self.loud |= self.open and not self.flags & sc.MUTED
    def sweep(self, centre, step, bars, count=1):
        self.scope = True
        return {f: self.hears(f) for f in range(centre - bars // 2 * step, centre + bars // 2 * step, step)}
    def scope_off(self): self.scope = False

    def as_before(self): return (self.flags, self.hz, self.open, self.scope, self.loud) == (0, HOME, False, False, False)

@mock.patch.object(sc, "READ", 0)
@mock.patch.object(sc.time, "sleep", lambda s: None)
class SelfCheck(unittest.TestCase):
    def run_on(self, r, rounds=8):
        self.said = []
        return sc.selfcheck(r, rounds, self.said.append)

    def stops(self, r, why):
        with self.assertRaisesRegex(sc.Stopped, why):
            self.run_on(r)

    def test_finds_the_error(self):
        for ppm in (-10, -3, -.2, 0, .1, 2, 10):
            r = Pretend(ppm)
            error, sure = self.run_on(r)
            self.assertAlmostEqual(error, ppm, delta=.15, msg=self.said)
            self.assertTrue(.15 <= sure < .2, sure)
            self.assertEqual(any("no correction" in s for s in self.said), abs(ppm) < .3)
            self.assertTrue(r.as_before())

    def test_leaves_out_what_is_no_accurate_station(self):
        voice, wrong = 425_000_000, STATIONS[2]
        error, _ = self.run_on(Pretend(1, stations=STATIONS[:10], narrow=[voice], off={wrong: 1.5}))
        self.assertAlmostEqual(error, 1, delta=.15)
        text = "\n".join(self.said)
        self.assertNotIn("425.0000", text)
        self.assertRegex(text, f"{wrong / 1e6:.4f} MHz .* left out")

    def test_leaves_out_a_weak_station_and_says_so(self):
        """Its edges fall off the cliff, which put the middle anywhere."""
        weak = STATIONS[0]
        error, _ = self.run_on(Pretend(1, stations=STATIONS[:10], top={weak: -66}))
        self.assertAlmostEqual(error, 1, delta=.15)
        self.assertIn(f"{weak / 1e6:.4f} MHz  no good edge", "\n".join(self.said))

    def test_no_result_rather_than_a_bad_one(self):
        for r, why in ((Pretend(stations=STATIONS[:5]), "at least 6"), (Pretend(stations=[]), "at least 6"),
                       (Pretend(off={f: (n % 5 - 2) * 1.2 for n, f in enumerate(STATIONS)}), "don't agree|could be used")):
            self.stops(r, why)
            self.assertTrue(r.as_before())

    def test_touches_nothing_unless_all_is_right(self):
        for wrong in (dict(flags=1), dict(flags=2), dict(flags=sc.OPEN), dict(flags=sc.MUTED), dict(flags=128), dict(mode=0),
                      dict(active=False)):
            r = Pretend(**wrong)
            self.stops(r, "slot A")
            self.assertFalse(r.changed or r.scope, wrong)

    def test_puts_everything_back(self):
        for n in (2, 3, 4, 100, 300):
            for what in (KeyboardInterrupt(), SystemExit(143), sc.Stopped("no answer")):
                r = Pretend(fails=(n, what))
                with self.assertRaises(type(what)):
                    self.run_on(r)
                self.assertTrue(r.as_before(), (n, what))

    def test_puts_everything_back_although_answers_get_lost(self):
        for lost in range(1, 6):
            r = Pretend(fails=(100, KeyboardInterrupt()))
            left = [lost]
            def shaky(real):
                def call(*args):
                    if r.asked >= 100 and left[0]:
                        left[0] -= 1
                        if not left[0]:
                            raise sc.Stopped("no answer")
                    return real(*args)
                return call
            for name in ("tune", "state", "monitor", "mute"):
                setattr(r, name, shaky(getattr(r, name)))
            with self.assertRaises(KeyboardInterrupt):
                self.run_on(r)
            self.assertTrue(r.as_before(), lost)

    def test_stops_when_the_radio_is_used(self):
        r = Pretend()
        real = r.state
        def state():
            if r.asked == 100:
                r.hz = 145_000_000
            return real()
        r.state = state
        self.stops(r, "changed on the radio")
        self.assertTrue(r.as_before())

    def test_no_monitor_without_the_mute(self):
        r = Pretend(mutes=False)
        self.stops(r, "can't be muted")
        self.assertTrue(r.as_before())

    def test_says_what_is_left_when_it_cannot(self):
        r = Pretend()
        real = r.mute
        r.mute = lambda on: real(on) if on else None
        self.stops(r, r"428\.00000 MHz.*mute")

class OverTheCable(unittest.TestCase):
    TOOL = """
import struct
SCOPE, SCOPE_STOP, SCOPE_START, EV_SCOPE, STATE, TUNE = 0x3C, 0, 1, 10, 0x34, 0x35
class RadioError(Exception): pass
class Radio:
    def __init__(self, port):
        import helper_of_the_link_tool
        self.sent, self.pressed, self.link, self.events = [], [], self, []
    def keys(self, k): self.pressed.append(k)
    def close(self): pass
    def _ok(self, kind, data):
        self.sent.append((kind, data))
        if kind == SCOPE: raise RadioError("in a menu: home first")
        return bytes([1, 0]) + bytes(14) + struct.pack("<BHHIBBh", 68, 65535, 65535, 42800000, 1, 0, -71) + bytes(74)
"""
    def test_reads_the_state_and_only_receives(self):
        with tempfile.TemporaryDirectory() as t:
            with open(os.path.join(t, "link.py"), "w") as f:
                f.write(self.TOOL)
            open(os.path.join(t, "helper_of_the_link_tool.py"), "w").close()
            c = sc.Cable(f.name, "", pretend=2)
            self.assertEqual(c.state(), (68, 428_000_000, 1, -71, True))
            self.assertEqual(c.told(400_000_000), 400_000_800)
            c.tune(145_250_000); c.mute(1); c.monitor()
            with self.assertRaisesRegex(sc.Stopped, "home first"):
                c.sweep(400_000_000, 5000, 30)
            self.assertEqual([k for k, _ in c.radio.sent], [0x34, 0x16, 0x35, 0x3C])  # never 0x30, which holds the PTT
            self.assertEqual(c.radio.pressed, ["SIDE1"])

if __name__ == "__main__":
    unittest.main()
