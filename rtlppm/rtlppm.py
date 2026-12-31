#!/usr/bin/env python3
"""Measure and correct an RTL-SDR's or RSP1's frequency error from TV, mobile and TETRA transmitters. Receive only.

    rtlppm.py scan                  find usable stations here (once per place)
    rtlppm.py measure               the receiver's error in ppm
    rtlppm.py check --ppm 0.39      the error left with a correction applied, against none
    rtlppm.py carrier 433.89        a transmitter's own error, the receiver's taken out
    rtlppm.py tune 433.9            live reading of a nearby transmitter while you adjust it

For an SDRplay RSP1 or a clone, put --radio rsp1 before the command. Each command has its own help: rtlppm.py tune -h

Only the signals' fixed timing structure is used: nothing is decoded. Needs numpy, and rtl_tcp (from rtl-sdr) or, for the
RSP1, SoapySDR with its SDRplay module.
"""
import argparse, atexit, ctypes, ctypes.util, json, math, os, signal, socket, struct, subprocess, sys, time
from concurrent.futures import ProcessPoolExecutor
import numpy as np

XTAL = 28_800_000
LTE_FS, DVB_FS, TETRA_FS = 1_920_000, 2_000_000, 2_048_000
DVB_U = 1792  # samples in an 8K symbol's useful part (896 us, 8 MHz channels)
SYM = 18_000  # TETRA symbols a second
LTE_BANDS = [(729, 821), (869, 894), (925, 960)]
TETRA_BANDS = [(380, 400), (410, 430)]
KINDS = {"mobile": (LTE_FS, 0.45), "tv": (DVB_FS, 0.4), "tetra": (TETRA_FS, 0.6)}


# ---- signals: each gives (offset in Hz, the step it repeats at, quality 0-1) ----

def iq(raw):
    """Samples and the share of them that clip. The dongle gives bytes, the RSP1 (16-bit samples, the rate wanted)."""
    if isinstance(raw, tuple):
        a, rate = raw
        x = (a[::2] + 1j * a[1::2]).astype(np.complex64) / 32768
        return slower(x - x.mean(), RSP1.FS, rate), float(np.mean(np.abs(a.astype(np.int32)) > 31000))
    a = np.frombuffer(raw, np.uint8).astype(np.float32) - 127.5
    x = (a[::2] + 1j * a[1::2]) / 127.5
    return x - x.mean(), float(np.mean(np.abs(a) > 126))

def slower(x, have, want):
    """The same signal at a lower rate: the middle of its spectrum."""
    g = math.gcd(have, want)
    n = len(x) // (2 * have // g) * (2 * have // g)
    m = n * want // have
    f = np.fft.fft(x[:n])
    return np.fft.ifft(np.concatenate([f[:m // 2], f[n - m // 2:]])) * (m / n)

def wrap(v, step):
    return (v + step / 2) % step - step / 2

def mobile(x, centre):
    """LTE, or 5G at 15 kHz spacing: each symbol starts with a copy of its end, 128 samples later. Any part of the
    channel will do: channels sit on a 100 kHz raster and tones every 15 kHz, so the reading repeats every 5 kHz."""
    n = (len(x) - 128) // 960 * 960
    m = (np.conj(x[:n]) * x[128:n + 128]).reshape(-1, 960).mean(0)
    rel = np.abs(m) / np.mean(np.abs(x[:n]) ** 2)
    top = rel.max()
    f = float(np.angle(m[rel > 0.6 * top].sum())) / (2 * np.pi * 128 / LTE_FS)  # in single precision, 64 Hz steps
    return wrap(f + centre, 5000), 5000, float(min(top, 1)) if top > 5 * np.median(rel) else 0.0

def tv(x, centre):
    """DVB-T, 8K carriers: the same idea, with a guard of 1/4 to 1/32."""
    best = (0, 0, 0)
    for guard in (448, 224, 112, 56):
        p = DVB_U + guard
        n = (len(x) - DVB_U) // p * p
        m = (np.conj(x[:n]) * x[DVB_U:n + DVB_U]).reshape(-1, p).mean(0)
        s = np.convolve(np.concatenate([m, m[:guard]]), np.ones(guard) / guard, "valid")[:p]
        i = int(np.argmax(np.abs(s)))
        q = abs(s[i]) / np.mean(np.abs(x[:n]) ** 2)
        if q > best[0] and q > 8 * np.median(np.abs(s)) / np.mean(np.abs(x[:n]) ** 2):
            best = (q, np.angle(s[i]) / (2 * np.pi * DVB_U / DVB_FS), guard)
    step = DVB_FS / DVB_U
    return wrap(best[1] + centre - 474e6, step), step, float(min(best[0], 1))

def tetra(x, centre, f):
    """TETRA: every symbol turns the phase by an odd multiple of 45 degrees; the 4th power removes the data."""
    dec = 32
    y = x * np.exp(-2j * np.pi * (f - centre) * np.arange(len(x)) / TETRA_FS)
    k = np.arange(-1024, 1025)
    h = np.sinc(k * 24000 / TETRA_FS) * np.hamming(len(k))
    n = 1 << int(np.ceil(np.log2(len(y) + 2048)))
    y = np.fft.ifft(np.fft.fft(y, n) * np.fft.fft(h / h.sum(), n))[1024:len(x)][::dec]
    t = TETRA_FS / dec / SYM
    i = np.arange(len(y) - 10)
    a = np.arange(len(y))
    d = (np.interp(i + t, a, y.real) + 1j * np.interp(i + t, a, y.imag)) * np.conj(y[:len(i)])
    u = (d / (np.abs(d) + 1e-12)) ** 4
    ph = (i / t) % 1
    z = max((np.mean(u[(ph >= b / 16) & (ph < (b + 1) / 16)]) for b in range(16)), key=abs)
    return np.angle(-z) / (8 * np.pi) * SYM, SYM / 4, float(abs(z))

def read(kind, raw, centre, mhz):
    x, clip = iq(raw)
    r = mobile(x, centre) if kind == "mobile" else tv(x, centre) if kind == "tv" else tetra(x, centre, mhz * 1e6)
    return (*r, clip)

def coarse(rows, limit=100):
    """The ppm that all the stations agree on. One reading alone repeats every few ppm; together they don't.
    rows: (offset Hz, step Hz, MHz). Returns ppm and how clearly it beats the next best (0-1)."""
    p = np.arange(-limit, limit, 0.02)
    s = sum(np.cos(2 * np.pi * (r - p * f) / step) for r, step, f in rows) / len(rows) - 1e-4 * np.abs(p)
    i = int(np.argmax(s))
    return float(p[i]), float(s[i] - s[np.abs(p - p[i]) > 0.8].max())

def carrier(x, rate, offset):
    """A plain carrier's frequency from `offset`, Hz; None if it is not steady and alone. FM speech averages out."""
    y = x * np.exp(-2j * np.pi * offset * np.arange(len(x)) / rate)
    y = y[:len(y) // 64 * 64].reshape(-1, 64).mean(1)
    m, t = np.abs(y), np.arange(len(y)) * 64 / rate
    ph = np.unwrap(np.angle(y))
    k = np.polyfit(t, ph, 1)
    if m.min() < 0.6 * np.median(m) or np.median(m) < 0.01 or np.std(ph - np.polyval(k, t)) > 0.5:
        return None
    return k[0] / (2 * np.pi)


# ---- the receivers ----

class Dongle:
    """An RTL-SDR, through rtl_tcp."""
    NAME = "the dongle"
    GAINS = (40.2, 28.0, 14.4, 0.9)  # to try on a station, highest first
    LOOK, NEAR, TUNE = 36.4, 0.9, 14.4  # to look for TETRA, for a transmitter close by, and to adjust one

    def __init__(self, port, ppm=0.0):
        if socket.socket().connect_ex(("127.0.0.1", port)) == 0:
            sys.exit(f"port {port} is in use: another rtl_tcp? Choose one with --port")
        try:
            self.p = subprocess.Popen(["rtl_tcp", "-a", "127.0.0.1", "-p", str(port)], stdout=subprocess.DEVNULL,
                                      stderr=subprocess.DEVNULL, start_new_session=True)
        except FileNotFoundError:
            sys.exit("rtl_tcp not found: install rtl-sdr")
        self.s = None
        atexit.register(self.close)
        for _ in range(30):
            time.sleep(0.2)
            try:
                self.s = socket.create_connection(("127.0.0.1", port), 2)
                break
            except OSError:
                if self.p.poll() is not None:
                    break
        if self.s is None:
            sys.exit("the dongle did not start: is another program using it?")
        self.s.settimeout(5)
        self.need(12)
        self.cmd(3, 1)  # gain by hand
        self.crystal(ppm)

    def cmd(self, c, v):
        self.s.sendall(struct.pack(">BI", c, int(v)))

    def crystal(self, ppm):
        """Tell the driver the crystal's real frequency. Reads high: the crystal is slow. 1 Hz is 0.035 ppm."""
        hz = round(XTAL * (1 - ppm * 1e-6))
        self.cmd(0x0B, hz)
        self.cmd(0x0C, hz)

    def need(self, n):
        b = bytearray()
        while len(b) < n:
            try:
                g = self.s.recv(min(1 << 18, n - len(b)))
            except TimeoutError:
                g = b""
            if not g:
                sys.exit("the dongle stopped answering")
            b += g
        return bytes(b)

    def advice(self, ppm):
        return f"crystal {round(XTAL * (1 - ppm * 1e-6))} Hz"

    def take(self, centre, rate, gain, sec):
        self.cmd(2, rate)
        self.cmd(4, round(gain * 10))
        self.cmd(1, centre)
        self.need(int(rate * 0.22) * 2)  # what was still on its way
        return self.need(int(rate * sec) * 2)

    def close(self):
        if self.s:
            self.s.close()
        self.p.terminate()
        try:
            self.p.wait(2)
        except subprocess.TimeoutExpired:
            self.p.kill()

class RSP1:
    """An SDRplay RSP1 or a clone, through SoapySDR's C library and SDRplay's driver. Always at one sample rate, which
    iq() brings down to the one each signal needs: the driver has none between 1 and 2 MS/s."""
    NAME = "the RSP1"
    FS = 4_000_000
    GAINS = (56, 46, 36, 20)
    LOOK, NEAR, TUNE = 52, 0, 20
    RX = 1

    def __init__(self, ppm=0.0):
        name = ctypes.util.find_library("SoapySDR")
        if not name:
            sys.exit("SoapySDR not found: install it and its SDRplay module (SoapySDRPlay3)")
        self.lib = lib = ctypes.CDLL(name)
        ptr, num, size, text = ctypes.c_void_p, ctypes.c_double, ctypes.c_size_t, ctypes.c_char_p
        for f, gives, takes in (("makeStrArgs", ptr, [text]), ("unmake", ctypes.c_int, [ptr]), ("lastError", text, []),
                                ("setSampleRate", ctypes.c_int, [ptr, ctypes.c_int, size, num]),
                                ("setBandwidth", ctypes.c_int, [ptr, ctypes.c_int, size, num]),
                                ("setGainMode", ctypes.c_int, [ptr, ctypes.c_int, size, ctypes.c_bool]),
                                ("setGainElement", ctypes.c_int, [ptr, ctypes.c_int, size, text, num]),
                                ("setFrequencyComponent", ctypes.c_int, [ptr, ctypes.c_int, size, text, num, ptr]),
                                ("setupStream", ptr, [ptr, ctypes.c_int, text, ptr, size, ptr]),
                                ("activateStream", ctypes.c_int, [ptr, ptr, ctypes.c_int, ctypes.c_longlong, size]),
                                ("deactivateStream", ctypes.c_int, [ptr, ptr, ctypes.c_int, ctypes.c_longlong]),
                                ("closeStream", ctypes.c_int, [ptr, ptr]),
                                ("readStream", ctypes.c_int, [ptr, ptr, ptr, size, ptr, ptr, ctypes.c_long])):
            f = getattr(lib, "SoapySDRDevice_" + f)
            f.restype, f.argtypes = gives, takes
        call = ctypes.CFUNCTYPE(None, ctypes.c_int, text)
        self.log = call(lambda level, m: level <= 3 and print(m.decode(errors="replace"), file=sys.stderr))  # errors only
        lib.SoapySDR_registerLogHandler(self.log)
        self.d = self.s = None
        atexit.register(self.close)
        self.d = lib.SoapySDRDevice_makeStrArgs(b"driver=sdrplay")
        if not self.d:
            sys.exit("no RSP1 found: is another program using it? If libmirisdr had it last, unplug it and plug it in again")
        self.ok(lib.SoapySDRDevice_setSampleRate(self.d, self.RX, 0, self.FS))
        self.ok(lib.SoapySDRDevice_setBandwidth(self.d, self.RX, 0, 5e6))
        self.ok(lib.SoapySDRDevice_setGainMode(self.d, self.RX, 0, False))
        self.set("RF", 500e6)
        self.crystal(ppm)
        self.s = lib.SoapySDRDevice_setupStream(self.d, self.RX, b"CS16", None, 0, None)
        if not self.s:
            self.ok(-1)
        self.ok(lib.SoapySDRDevice_activateStream(self.d, self.s, 0, 0, 0))

    def ok(self, r):
        if r:
            sys.exit(f"the RSP1 refused: {(self.lib.SoapySDRDevice_lastError() or b'').decode() or r}")

    def set(self, what, v):
        self.ok(self.lib.SoapySDRDevice_setFrequencyComponent(self.d, self.RX, 0, what.encode(), float(v), None))

    def crystal(self, ppm):
        """The driver's own correction has the other sign: reads high, so correct downwards."""
        self.set("CORR", -ppm)

    def advice(self, ppm):
        return f"PPM setting for SDRplay's driver {-ppm:+.2f}"

    def gain(self, db):
        """0 to 65 dB. Below 26 the front end is turned down too: that protects it from a transmitter close by."""
        db = round(min(max(db, 0), 65))
        for name, cut in ((b"RFGR", 0 if db >= 26 else 3), (b"IFGR", 85 - db if db >= 26 else 59 - db)):
            self.ok(self.lib.SoapySDRDevice_setGainElement(self.d, self.RX, 0, name, cut))

    def need(self, n):
        """n samples in one piece: starts again if some were lost."""
        a, got, bad, flags, t = np.empty(2 * n, np.int16), 0, 0, ctypes.c_int(), ctypes.c_longlong()
        while got < n:
            to = (ctypes.c_void_p * 1)(a.ctypes.data + 4 * got)
            r = self.lib.SoapySDRDevice_readStream(self.d, self.s, to, n - got, ctypes.byref(flags), ctypes.byref(t),
                                                   500_000)
            if r > 0:
                got += r
            else:
                got, bad = 0, bad + 1
                if bad > 20:
                    sys.exit("the RSP1 stopped answering")
        return a

    def take(self, centre, rate, gain, sec):
        self.gain(gain)
        self.set("RF", centre)
        self.need(int(self.FS * 0.22))  # what was still on its way
        return self.need(int(self.FS * sec)), rate

    def close(self):
        if self.s:
            self.lib.SoapySDRDevice_deactivateStream(self.d, self.s, 0, 0)
            self.lib.SoapySDRDevice_closeStream(self.d, self.s)
        if self.d:
            self.lib.SoapySDRDevice_unmake(self.d)
        self.d = self.s = None

def radio(a, ppm=0.0):
    return RSP1(ppm) if a.radio == "rsp1" else Dongle(a.port, ppm)


# ---- commands ----

def say(t):
    if sys.stdout.isatty():
        print("\r\033[K" + t, end="", flush=True)

def usable(d, kind, centre, mhz=None):
    """A reading at the highest gain that doesn't clip, and that gain."""
    rate, sec = KINDS[kind]
    for gain in d.GAINS:
        raw = d.take(int(centre), rate, gain, sec)
        if iq(raw)[1] < 1e-3:
            break
    return read(kind, raw, int(centre), mhz)[:3], gain

def blocks(raw, centre):
    """Signals about 20 kHz wide and 12 dB over the noise: their middles, Hz."""
    x, _ = iq(raw)
    n = 8192
    k = len(x) // n
    p = np.fft.fftshift(np.mean(np.abs(np.fft.fft(x[:k * n].reshape(k, n) * np.hanning(n), axis=1)) ** 2, 0))
    f = np.fft.fftshift(np.fft.fftfreq(n, 1 / TETRA_FS)) + centre
    s = np.convolve(p, np.ones(72) / 72, "same")
    floor, w, out = np.median(s), 80, []
    for i in range(w, n - w):
        if s[i] == s[i - w:i + w + 1].max() and s[i] > 16 * floor and abs(f[i] - centre) < 900e3:
            q = slice(i - 50, i + 51)
            if p[q].max() > 0.12 * p[q].sum():
                continue  # a plain carrier, not a block
            out.append(float((f[q] * p[q]).sum() / p[q].sum()))
    return out

def scan(a):
    d, found = radio(a), []
    todo = [("tv", 474e6 + 8e6 * i) for i in range(28)]
    todo += [("mobile", m * 1e6) for lo, hi in LTE_BANDS for m in np.arange(lo + 1, hi, 1.7)]
    for i, (kind, c) in enumerate(todo):
        say(f"looking for {kind} {c / 1e6:.1f} MHz, {100 * i // len(todo)}%, {len(found)} found")
        (r, step, q), gain = usable(d, kind, c + 40e3)
        if q > (0.1 if kind == "tv" else 0.3):
            found.append(dict(kind=kind, mhz=round(c / 1e6, 4), gain=gain, quality=round(q, 2), r=r, step=step))
    keep = []  # one channel is seen at several tunings: the best of each 8 MHz
    for s in sorted(found, key=lambda s: -s["quality"]):
        if all(s["kind"] != k["kind"] or abs(s["mhz"] - k["mhz"]) > 7.9 for k in keep):
            keep.append(s)
    if len(keep) < 3:
        say("")
        sys.exit(f"only {len(keep)} TV or mobile stations found; 3 are needed. Try a better antenna or place")
    ppm, clear = coarse([(s["r"], s["step"], s["mhz"]) for s in keep])
    seen = {}
    for lo, hi in TETRA_BANDS:
        for c in np.arange(lo + 0.8, hi, 1.6) * 1e6:
            say(f"looking for tetra {c / 1e6:.1f} MHz, {len(keep)} stations so far")
            for f in blocks(d.take(int(c), TETRA_FS, d.LOOK, 0.4), c):
                mhz = round(f / (1 + ppm * 1e-6) / 12500) * 0.0125
                if round(mhz, 4) in seen:
                    continue
                (r, step, q), gain = usable(d, "tetra", mhz * 1e6 + 200e3, mhz)
                seen[round(mhz, 4)] = q
                if q > 0.5:
                    keep.append(dict(kind="tetra", mhz=round(mhz, 4), gain=gain, quality=round(q, 2)))
    d.close()
    say("")
    keep = [{k: v for k, v in s.items() if k not in ("r", "step")} for s in sorted(keep, key=lambda s: s["mhz"])]
    json.dump(dict(coarse_ppm=round(ppm, 2), stations=keep), open(a.stations, "w"), indent=1)
    for s in keep:
        print(f"{s['kind']:7} {s['mhz']:9.4f} MHz  quality {s['quality']:.2f}  gain {s['gain']}")
    print(f"{len(keep)} stations saved in {a.stations}; {d.NAME}'s error is about {ppm:+.1f} ppm")
    if clear < 0.1:
        print("not certain: other values fit almost as well. Compare with a frequency you know")

def load(a):
    try:
        s = json.load(open(a.stations))
    except FileNotFoundError:
        sys.exit(f"no {a.stations} yet: run  rtlppm.py scan  first")
    return s["stations"], s["coarse_ppm"]

class References:
    """Readings of the stations, a kind at a time, each at a slightly different tuning."""
    def __init__(self, a, d, pool):
        self.st, self.coarse = load(a)
        self.d, self.pool, self.rng, self.jobs, self.n = d, pool, np.random.default_rng(), [], 0
        self.kinds = sorted({s["kind"] for s in self.st})

    def round(self, tags=(0.0,)):
        """One reading of each kind, repeated for each crystal correction in `tags` at the same tuning."""
        for kind in self.kinds:
            of = [s for s in self.st if s["kind"] == kind]
            s = of[self.n % len(of)]
            rate, sec = KINDS[kind]
            c = int(s["mhz"] * 1e6 + (200e3 if kind == "tetra" else 0) + self.rng.integers(-120_000, 120_000))
            for tag in tags if self.n % 2 else tags[::-1]:
                self.d.crystal(tag)
                raw = self.d.take(c, rate, s["gain"], sec)
                self.jobs.append((kind, tag, s["mhz"], time.time(), self.pool.submit(read, kind, raw, c, s["mhz"])))
        self.n += 1

    def results(self):
        """[(kind, tag, MHz, time, ppm)], poor readings left out."""
        out = []
        for kind, tag, mhz, t, job in self.jobs:
            r, step, q, clip = job.result()
            if q > (0.1 if kind == "tv" else 0.3) and clip < 0.01:
                want = (self.coarse - tag) * mhz
                out.append((kind, tag, mhz, t, (want + wrap(r - want, step)) / mhz))
        return agreeing(out)

def agreeing(res):
    """The readings within five spreads of the others' middle, for each correction; says which it left out."""
    keep = []
    for tag in {r[1] for r in res}:
        v = [r for r in res if r[1] == tag]
        mid = np.median([r[4] for r in v])
        far = 5 * max(0.05, 1.48 * np.median([abs(r[4] - mid) for r in v]))
        keep += [r for r in v if abs(r[4] - mid) <= far]
    if out := [r for r in res if r not in keep]:
        say("")
        print("left out, far from the rest: " + ", ".join(f"{r[0]} {r[2]:.4f} MHz ({r[4]:+.2f})" for r in out))
    return keep

def stat(v):
    v = np.asarray(v)
    return v.mean(), v.std(ddof=1) / len(v) ** 0.5 if len(v) > 1 else float("nan")

def together(res, kinds):
    """The kinds' means averaged, so that no kind counts more for having more stations."""
    m = np.array([stat([r[4] for r in res if r[0] == k]) for k in kinds if sum(r[0] == k for r in res) > 1])
    if not len(m):
        sys.exit("no good readings: run scan again")
    return m[:, 0].mean(), (m[:, 1] ** 2).sum() ** 0.5 / len(m)

def measure(a):
    with ProcessPoolExecutor(4) as pool:
        list(pool.map(abs, range(4)))  # its processes started before the dongle
        d = radio(a)
        ref, t0 = References(a, d, pool), time.time()
        while time.time() - t0 < a.seconds:
            ref.round()
            say(f"measuring, {min(100, 100 * (time.time() - t0) / a.seconds):.0f}%")
        d.close()
        res = ref.results()
    say("")
    if a.verbose:
        for f in sorted({r[2] for r in res}):
            v = [r[4] for r in res if r[2] == f]
            print(f"  {f:9.4f} MHz  {np.mean(v):+.3f} ppm  ({len(v)} readings)")
    for k in ref.kinds:
        v = [r[4] for r in res if r[0] == k]
        if len(v) > 1:
            m, e = stat(v)
            print(f"{k:7} {m:+.3f} +- {e:.3f} ppm   one reading scatters {np.std(v, ddof=1):.3f}   ({len(v)} readings)")
    m, e = together(res, ref.kinds)
    t = np.array([r[3] - t0 for r in res]) / 60
    drift = np.polyfit(t, [r[4] for r in res], 1)[0]
    print(f"{d.NAME} reads {m:+.3f} +- {e:.3f} ppm {'high' if m > 0 else 'low'}   (drift {drift:+.3f} ppm a minute)")
    print(f"real frequency = reading x (1 {'-' if m > 0 else '+'} {abs(m) * 1e-6:.3e}); {d.advice(m)}")

def check(a):
    with ProcessPoolExecutor(4) as pool:
        list(pool.map(abs, range(4)))
        d = radio(a)
        ref, t0 = References(a, d, pool), time.time()
        while time.time() - t0 < a.seconds:
            ref.round((0.0, a.ppm))
            say(f"checking, {min(100, 100 * (time.time() - t0) / a.seconds):.0f}%")
        d.close()
        res = ref.results()
    say("")
    for k in ref.kinds:
        v = [stat([r[4] for r in res if r[0] == k and r[1] == t]) for t in (0.0, a.ppm)]
        print(f"{k:7} without {v[0][0]:+.3f} +- {v[0][1]:.3f}   corrected {v[1][0]:+.3f} +- {v[1][1]:.3f} ppm")
    m, e = together([r for r in res if r[1] == a.ppm], ref.kinds)
    print(f"left after correcting by {a.ppm:+.3f}: {m:+.3f} +- {e:.3f} ppm")

def measure_carrier(a):
    f = a.mhz * 1e6
    with ProcessPoolExecutor(4) as pool:
        list(pool.map(abs, range(4)))
        d = radio(a)
        gain = d.NEAR if a.gain is None else a.gain
        ref, rng, got, clipped, tries = References(a, d, pool), np.random.default_rng(), [], 0, 0
        def refs(sec):
            t0 = time.time()
            while time.time() - t0 < sec:
                ref.round()
                say(f"reading the stations, {min(100, 100 * (time.time() - t0) / sec):.0f}%")
        refs(a.seconds / 2)
        d.crystal(0)
        say("")
        print(f"Transmit a plain carrier on {a.mhz} MHz now, in one go or several (need {a.readings} readings)", flush=True)
        end = time.time() + a.wait
        while len(got) < a.readings and time.time() < end:
            c = int(f - 250e3 + rng.integers(-60_000, 60_000))
            x, clip = iq(d.take(c, TETRA_FS, gain, 0.1))
            clipped += clip > 1e-3
            if clip <= 1e-3 and (v := carrier(x, TETRA_FS, f - c)) is not None:
                got.append(v / a.mhz)
            tries += 1
            now = f"{len(got)} of {a.readings} readings" + ("; too strong: move it away or lower --gain" if clip > 1e-3 else "")
            say(now)
            if not sys.stdout.isatty() and tries % 15 == 0:  # in a log, a line every few seconds
                print(now, flush=True)
        say("")
        print(f"{len(got)} good readings, {clipped} too strong", flush=True)
        if len(got) < 5:
            sys.exit(f"too strong for {d.NAME}: move it away or lower --gain" if clipped else "no steady carrier seen")
        print("got it, you can stop transmitting", flush=True)
        refs(a.seconds / 2)
        d.close()
        res = ref.results()
    say("")
    m, e = together(res, ref.kinds)
    v, ve = stat(got)
    print(f"as read {v:+.3f} +- {ve:.3f} ppm; {d.NAME} {m:+.3f} +- {e:.3f}")
    print(f"the transmitter is {v - m:+.3f} +- {np.hypot(e, ve):.3f} ppm = {(v - m) * a.mhz:+.0f} Hz at {a.mhz} MHz")

def tune(a):
    goal, step, rate = a.mhz * 1e6, 1.6e6, TETRA_FS
    n = max(0, int(np.ceil((a.span / 2 * 1e6 - step / 2) / step)))
    centres = [int(goal + 0.4e6 + k * step) for k in range(-n - 1, n + 1)]  # never on the goal: a false peak is there
    d, gain = radio(a, a.ppm), a.gain
    gain = d.TUNE if gain is None else gain
    print(f"Goal {a.mhz} MHz, crystal corrected by {a.ppm} ppm. Hold the button; Ctrl-C ends", flush=True)
    def look(c, sec):
        x, _ = iq(d.take(c, rate, gain, sec))
        e = (np.abs(x[:len(x) // 32 * 32]) ** 2).reshape(-1, 32).mean(1)
        return x, float(e.max()), float(np.median(e))
    def peak(x, c):
        e = np.repeat((np.abs(x[:len(x) // 32 * 32]) ** 2).reshape(-1, 32).mean(1), 32)
        s = np.abs(np.fft.fft(x[:len(e)] * (e > e.max() / 4), 1 << 19))
        return c + np.fft.fftfreq(1 << 19, 1 / rate)[int(np.argmax(s))]
    while True:
        best, floor = None, None
        for i, c in enumerate(centres, 1):
            x, top, low = look(c, 0.08)
            floor = low if floor is None else min(floor, low)
            if best is None or top > best[0]:
                best = (top, c)
            say(f"searching [{'#' * (30 * i // len(centres)):.<30}] {c / 1e6:.1f} MHz")
        c = best[1]
        while best[0] > 300 * floor:
            x, top, _ = look(c, 0.25)
            if top < 300 * floor:
                break
            f = peak(x, c)
            k = round((f - goal) / a.width / 1e3 * 20)
            g = ["-"] * 41
            g[20] = "|"
            g[max(0, min(40, 20 + k))] = "<" if k < -20 else ">" if k > 20 else "O"
            say("")
            print(f"{f / 1e6:.4f} MHz  [{''.join(g)}]  {(f - goal) / 1e3:+.1f} kHz", flush=True)
            if abs(f - c) > 850e3:
                break

def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    here = os.path.dirname(os.path.abspath(__file__))
    ap.add_argument("--radio", choices=("rtl", "rsp1"), default="rtl", help="the receiver: an RTL-SDR, or an SDRplay RSP1")
    ap.add_argument("--port", type=int, default=17235, help="local port for rtl_tcp, RTL-SDR only (%(default)s)")
    ap.add_argument("--stations", metavar="FILE",
                    help="the list scan writes: stations.json, or stations-rsp1.json for the RSP1, beside this script")
    sub = ap.add_subparsers(dest="cmd", required=True, metavar="COMMAND")
    def command(name, run, text):
        p = sub.add_parser(name, help=text, description=text[0].upper() + text[1:] + ".")
        p.set_defaults(run=run)
        return p
    seconds = "how long to measure (%(default)g)"
    gain = "dB, up to about 50 on an RTL-SDR and 65 on an RSP1"
    command("scan", scan, "find usable stations here and save them; takes a few minutes, once per place")
    p = command("measure", measure, "measure the receiver's error in ppm from the saved stations")
    p.add_argument("--seconds", type=float, default=60, help=seconds)
    p.add_argument("--verbose", action="store_true", help="show each station too")
    p = command("check", check, "measure the error left with a correction applied, against none")
    p.add_argument("--ppm", type=float, required=True, help="the correction to try: the number measure gave, same sign")
    p.add_argument("--seconds", type=float, default=60, help=seconds)
    p = command("carrier", measure_carrier, "measure a transmitter's own error, the receiver's taken out; it asks you to transmit")
    p.add_argument("mhz", type=float, metavar="MHZ", help="the frequency the transmitter is set to")
    p.add_argument("--gain", type=float, metavar="DB", help=f"{gain}; starts low, the transmitter is close "
                   f"({Dongle.NEAR}, RSP1 {RSP1.NEAR})")
    p.add_argument("--readings", type=int, default=30, metavar="N", help="readings of the transmitter to take (%(default)s)")
    p.add_argument("--wait", type=float, default=90, metavar="SECONDS", help="how long to wait for them (%(default)g)")
    p.add_argument("--seconds", type=float, default=60, help="time on the stations, half before and half after (%(default)g)")
    p = command("tune", tune, "show a nearby transmitter's frequency live while you adjust it; Ctrl-C ends")
    p.add_argument("mhz", type=float, metavar="MHZ", help="the frequency wanted")
    p.add_argument("--ppm", type=float, default=0.0, help="the receiver's error, from measure (%(default)g)")
    p.add_argument("--span", type=float, default=10, metavar="MHZ", help="width to search round it (%(default)g)")
    p.add_argument("--width", type=float, default=100, metavar="KHZ", help="each side of the gauge (%(default)g)")
    p.add_argument("--gain", type=float, metavar="DB", help=f"{gain} ({Dongle.TUNE}, RSP1 {RSP1.TUNE})")
    a = ap.parse_args()
    a.stations = a.stations or os.path.join(here, "stations-rsp1.json" if a.radio == "rsp1" else "stations.json")
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))  # ended by another program: close the receiver first
    try:
        a.run(a)
    except KeyboardInterrupt:
        say("")

if __name__ == "__main__":
    main()
