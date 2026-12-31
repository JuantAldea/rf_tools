"""A pretend radio: what is typed, and above all when it must not be keyed."""
import contextlib, io, os, signal, sys, tempfile, time, unittest
import rt950

class Pretend(rt950.Radio):
    def __init__(self, **state):
        super().__init__("", "", wait=0)
        self.s = dict(mhz=433.9, mode="NFM", power="low", tx=0, rx=0, offset=0.0, active="*", dry=1, screen="Home", lost=0) | state
        self.sent, self.typed, self.error = [], "", ["silence"]

    def run(self, *args, timeout=20):
        self.sent.append(args)
        s = self.s
        if args[0] == "keys":
            for k in args[1].split():
                if k == "BACK":
                    s["screen"], self.typed = "Home", ""
                elif k == "OK":
                    s["screen"], s["mhz"], self.typed = "Home", int(self.typed.ljust(8, "0")) / 1e5, ""
                else:
                    s["screen"], self.typed = "Entry", self.typed + k
            return ""
        if args[0] == "key":
            return "unkeyed: KEY off answered\n"
        if s["lost"]:
            s["lost"] -= 1
            return ""
        if args[0] == "ui":
            return f'screen {s["screen"]} "x" title=""\nbar low=0 dry={s["dry"]} lpm=0\n'
        return f'A{s["active"]} vfo {s["mhz"]:.5f} MHz {s["mode"]} {s["power"]} txtone {s["tx"]:#06x} rxtone {s["rx"]:#06x} offset {s["offset"]}\n'

    def keyed(self):
        return any(a[0] == "key" for a in self.sent)

class Control(unittest.TestCase):
    def test_keys_when_all_is_right(self):
        r = Pretend()
        r.key(433.9, 2)
        self.assertTrue(r.keyed())

    def test_never_keys_otherwise(self):
        for wrong in (dict(dry=0), dict(mhz=433.8), dict(mode="AM"), dict(power="high"), dict(tx=0x10), dict(rx=0x10),
                      dict(offset=0.6), dict(active="")):
            r = Pretend(**wrong)
            with self.assertRaises(rt950.Refused, msg=str(wrong)):
                r.key(433.9, 2)
            self.assertFalse(r.keyed(), wrong)

    def test_silence_never_keys(self):
        r = Pretend(lost=99)
        with self.assertRaises(rt950.Refused):
            r.key(433.9, 2)
        self.assertFalse(r.keyed())

    def test_types_a_frequency_once(self):
        """Keys get no answer; repeating them typed 111 444 555 on the real radio."""
        r = Pretend(screen="Menu", lost=2)
        r.set(145.25)
        self.assertEqual(r.s["mhz"], 145.25)
        self.assertEqual([a[1] for a in r.sent if a[0] == "keys"], ["BACK", "1 4 5 2 5 0", "OK"])

    def test_follows_the_measurement(self):
        """Keys only between the request and the last reading."""
        say = "import time; print('starting', flush=True); time.sleep(.3); {}time.sleep(.3)"
        ask = "print('Transmit a plain carrier on', flush=True); time.sleep(.5); print('30 good readings', flush=True); "
        for text, keyed in ((ask, True), ("", False)):
            r = Pretend()
            with contextlib.redirect_stdout(io.StringIO()) as out:
                self.assertEqual(rt950.follow(r, 433.9, [sys.executable, "-c", say.format(text)]), 0)
            self.assertEqual(r.keyed(), keyed)
            self.assertIn("starting", out.getvalue())

    def test_a_failed_transmission_is_an_error(self):
        """The link tool can fail after every check was right: it says so only in its exit code and on stderr."""
        with tempfile.TemporaryDirectory() as t:
            tool = os.path.join(t, "link.py")
            with open(tool, "w") as f:
                f.write("import sys\nwhat = sys.argv[2]\nif what == 'key': sys.exit('device disconnected')\n"
                        "print('bar dry=1' if what == 'ui' else 'A* vfo 433.90000 MHz NFM low txtone 0x0000 rxtone 0x0000 offset 0.0')")
            with self.assertRaisesRegex(rt950.Refused, "device disconnected"):
                rt950.Radio(tool, "", wait=0).key(433.9, 2)

    def test_ctrl_c_lets_the_measurement_close(self):
        """Ctrl-C reaches both programs: the measurement needs a moment to close the receiver."""
        with tempfile.TemporaryDirectory() as t:
            closed, pid = os.path.join(t, "closed"), os.path.join(t, "pid")
            program = ("import os, signal, time\nsignal.signal(signal.SIGINT, signal.default_int_handler)\n"
                       f"open({pid!r}, 'w').write(str(os.getpid()))\n"
                       "try:\n    print('Transmit a plain carrier on', flush=True); time.sleep(20)\n"
                       f"except KeyboardInterrupt:\n    time.sleep(.5); open({closed!r}, 'w')")
            class Interrupted(Pretend):
                def key(self, mhz, seconds):
                    os.kill(int(open(pid).read()), signal.SIGINT)
                    time.sleep(.1)
                    raise KeyboardInterrupt
            with contextlib.redirect_stdout(io.StringIO()), self.assertRaises(KeyboardInterrupt):
                rt950.follow(Interrupted(), 433.9, [sys.executable, "-c", program])
            self.assertTrue(os.path.exists(closed))

    def test_digits(self):
        self.assertEqual(rt950.digits_of(433.9), "433900")
        self.assertEqual(rt950.digits_of(433.8875), "43388750")
        self.assertRaises(rt950.Refused, rt950.digits_of, 14.2)

if __name__ == "__main__":
    unittest.main()
