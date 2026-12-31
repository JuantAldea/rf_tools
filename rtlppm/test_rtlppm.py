"""python3 -m unittest: made-up signals with a known error, no dongle needed."""
import json, os, signal, socket, subprocess, sys, tempfile, time, unittest
import numpy as np
import rtlppm as r

def noisy(x, rng, level=0.1):
    x = x / np.abs(x).std()
    return x + level * (rng.normal(size=len(x)) + 1j * rng.normal(size=len(x)))

def ofdm(rng, n, guards, count):
    out = []
    for i in range(count):
        s = np.fft.ifft(rng.choice([1, -1, 1j, -1j], n))
        out += [s[-guards[i % len(guards)]:], s]
    return np.concatenate(out)

def shifted(x, hz, rate):
    return x * np.exp(2j * np.pi * hz * np.arange(len(x)) / rate)

class Signals(unittest.TestCase):
    def setUp(self):
        self.rng = np.random.default_rng(1)

    def test_mobile(self):
        x = ofdm(self.rng, 128, [10, 9, 9, 9, 9, 9, 9], 4000)
        for err in (-1800, -35, 0, 300, 2100):
            f, step, q = r.mobile(noisy(shifted(x, 806e6 + err - 806.04e6, r.LTE_FS), self.rng), 806.04e6)
            self.assertAlmostEqual(f, err, delta=5)
            self.assertGreater(q, 0.5)

    def test_tv(self):
        x = ofdm(self.rng, 1792, [448], 250)
        for err in (-400, 0, 190, 500):
            f, step, q = r.tv(noisy(shifted(x, 546e6 + err - 546.07e6, r.DVB_FS), self.rng), 546.07e6)
            self.assertAlmostEqual(f, err, delta=5)
            self.assertGreater(q, 0.5)

    def test_tetra(self):
        n, sps = 9000, r.TETRA_FS / r.SYM
        ph = np.cumsum(self.rng.choice([1, 3, -1, -3], n)) * np.pi / 4
        t = np.arange(int((n - 2) * sps)) / sps
        k = t.astype(int); w = (1 - np.cos(np.pi * (t - k))) / 2
        x = np.exp(1j * ph[k]) * (1 - w) + np.exp(1j * ph[k + 1]) * w
        for err in (-900, 0, 170):
            f, step, q = r.tetra(noisy(shifted(x, 400e6 + err - 400.2e6, r.TETRA_FS), self.rng), 400.2e6, 400e6)
            self.assertAlmostEqual(f, err, delta=15)
            self.assertGreater(q, 0.5)

    def test_noise_is_no_station(self):
        x = self.rng.normal(size=800_000) + 1j * self.rng.normal(size=800_000)
        self.assertLess(r.mobile(x, 806e6)[2], 0.3)
        self.assertLess(r.tv(x, 546e6)[2], 0.1)
        self.assertLess(r.tetra(x, 400.2e6, 400e6)[2], 0.3)
        self.assertIsNone(r.carrier(x, r.TETRA_FS, 0))

    def test_blocks(self):
        """A TETRA-wide block is found; a plain carrier beside it is not."""
        n = 400_000
        y = np.fft.ifft(np.fft.fft(self.rng.normal(size=n) + 1j * self.rng.normal(size=n)) * (np.abs(np.fft.fftfreq(n, 1 / r.TETRA_FS)) < 9000))
        x = shifted(y / y.std(), 200e3, r.TETRA_FS) + shifted(np.ones(n), -300e3, r.TETRA_FS)
        x = 20 * noisy(x, self.rng, 0.3) + 127.5 * (1 + 1j)
        raw = np.stack([x.real, x.imag], 1).ravel().clip(0, 255).astype(np.uint8).tobytes()
        found = r.blocks(raw, 400e6)
        self.assertEqual(len(found), 1)
        self.assertAlmostEqual(found[0], 400.2e6, delta=1500)

    def test_rsp1_samples(self):
        """The RSP1's 16-bit samples at its one rate read the same as the dongle's bytes at each signal's own."""
        fs = r.RSP1.FS
        def raw(x, rate):
            x = 20_000 * x / np.abs(x).max()
            return np.stack([x.real, x.imag], 1).ravel().round().astype(np.int16), rate
        tone = raw(shifted(np.ones(800_000), 250_123, fs), r.TETRA_FS)
        x, clip = r.iq(tone)
        self.assertEqual((len(x), clip), (409_600, 0))
        self.assertAlmostEqual(r.carrier(x, r.TETRA_FS, 250_000), 123, delta=1)
        for kind, n, guard, at in (("tv", 1792, 448, 546e6), ("mobile", 128, 9, 806e6)):
            rate = r.KINDS[kind][0]
            x = ofdm(self.rng, n, [guard + 1] + [guard] * 6 if kind == "mobile" else [guard], 480_000 // (n + guard))
            m = len(x) // 24 * 24
            f = np.fft.fft(shifted(x[:m], 170, rate))
            f = np.concatenate([f[:m // 2], np.zeros(m * fs // rate - m), f[m // 2:]])
            got, step, q, clip = r.read(kind, raw(np.fft.ifft(f), rate), int(at), at / 1e6)
            self.assertAlmostEqual(got, 170, delta=5)
            self.assertGreater(q, 0.5)

    def test_rsp1_clipping(self):
        a = np.zeros(80_000, np.int16)
        a[:800] = 32767
        self.assertAlmostEqual(r.iq((a, r.DVB_FS))[1], 0.01)

    def test_outliers(self):
        v = [("tv", 0.0, 500.0, 0, 0.4 + self.rng.normal(0, 0.1)) for _ in range(30)]
        self.assertEqual(r.agreeing(v + [("tetra", 0.0, 428.15, 0, 4.4)]), v)

    def test_carrier(self):
        x = shifted(np.ones(200_000), 250_123, r.TETRA_FS)
        self.assertAlmostEqual(r.carrier(noisy(x, self.rng, 0.02), r.TETRA_FS, 250_000), 123, delta=1)

    def test_coarse(self):
        """Large errors are found although each station alone repeats every few ppm."""
        st = [(1116.07, f) for f in (482, 514, 546, 634, 682)] + [(5000, f) for f in (783, 806, 816)]
        for ppm in (-63.4, -7.7, 0.39, 28.1, 71.0):
            rows = [(r.wrap(ppm * f + self.rng.normal(0, 60), s), s, f) for s, f in st]
            got, clear = r.coarse(rows)
            self.assertAlmostEqual(got, ppm, delta=0.2)
            self.assertGreater(clear, 0.05)

RTL_TCP = """#!{python}
import os, socket, sys, time
s = socket.create_server(("127.0.0.1", int(sys.argv[sys.argv.index("-p") + 1])))
c = s.accept()[0]
open({pid!r}, "w").write(str(os.getpid()))
try:
    c.sendall(b"RTL0" + bytes(8))
    while True:
        c.sendall(bytes(range(256)) * 400)
        time.sleep(0.02)
except OSError:
    time.sleep(60)  # like the real one, it stays when its client goes
"""

class Ending(unittest.TestCase):
    def test_closes_the_dongle_when_ended(self):
        """Ended by another program (rt950.py, timeout), it must not leave rtl_tcp holding the dongle."""
        with tempfile.TemporaryDirectory() as t:
            tool, pid, stations = (os.path.join(t, n) for n in ("rtl_tcp", "pid", "stations.json"))
            with open(tool, "w") as f:
                f.write(RTL_TCP.format(python=sys.executable, pid=pid))
            os.chmod(tool, 0o755)
            with open(stations, "w") as f:
                json.dump(dict(coarse_ppm=0, stations=[dict(kind="tv", mhz=474.0, quality=0.5, gain=14.4)]), f)
            with socket.create_server(("127.0.0.1", 0)) as free:
                port = free.getsockname()[1]
            p = subprocess.Popen([sys.executable, r.__file__, "--port", str(port), "--stations", stations, "measure"],
                                 env=os.environ | {"PATH": t + os.pathsep + os.environ["PATH"]},
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
            try:
                for _ in range(100):
                    if os.path.exists(pid) and os.path.getsize(pid):
                        break
                    time.sleep(0.1)
                time.sleep(0.5)
                p.send_signal(signal.SIGTERM)
                self.assertNotEqual(p.wait(15), 0)
                with open(pid) as f, self.assertRaises(ProcessLookupError, msg="rtl_tcp is still running"):
                    os.kill(int(f.read()), 0)
            finally:
                if p.poll() is None:
                    p.kill()
                    p.wait()
                try:
                    os.killpg(p.pid, signal.SIGKILL)  # its helpers, if it left any
                except ProcessLookupError:
                    pass
                try:
                    with open(pid) as f:
                        os.kill(int(f.read()), signal.SIGKILL)
                except (OSError, ValueError):
                    pass

if __name__ == "__main__":
    unittest.main()
