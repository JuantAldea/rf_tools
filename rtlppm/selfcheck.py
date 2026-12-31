"""rt950.py selfcheck: the radio measures TETRA stations with its own receiver, to see how far off its UHF clock is.

It only receives. TETRA stations are accurate, and transmit on a 12.5 kHz grid, so the nearest grid point is a station's
true frequency. A radio whose clock is fast finds every station too low, by the same share of its frequency.

The receiver passes only voice, so it can't follow a station's timing as rtlppm.py does. It measures levels: where both
edges of a station are equally strong, its middle is halfway. 13 to 14 kHz out the level falls steeply, and reflections, which
tilt the top of a station, matter less. Further out it drops by 10 to 30 dB at once, on a weak station sooner: no use here.
"""
import importlib.util, os, signal, statistics, struct, sys, time

BANDS = ((390_000_000, 400_000_000), (420_000_000, 430_000_000), (460_000_000, 470_000_000))
GRID = 12_500
EDGES = (13_000, 13_500, 14_000)
DROP = 6                        # dB from the first edge to the last: 2 to 4 is right, more is that drop
MOST, FEWEST = 10, 6            # stations measured, and needed for a result
SETTLE, READ = 0.16, 0.24       # seconds: a slot's level needs about 0.1 to settle after a change of frequency
PLACE = 0.15                    # ppm: what reflections can add. It is the same in every run, so repeating doesn't help
CLOCK = 26_000_000
OPEN, MUTED, NFM = 4, 64, 1     # slot flags and mode in the radio's state record

class Stopped(Exception):
    pass

class Cable:
    """The radio over its cable. `pretend` (ppm) makes every frequency it is told too high, as a clock that fast would."""
    def __init__(self, link, port, pretend=0.0):
        sys.path.append(os.path.dirname(os.path.abspath(link)))  # it loads other files of its folder
        spec = importlib.util.spec_from_file_location("ferrite_link", link)
        self.fl = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.fl)
        self.pretend, self.errors = pretend, (self.fl.RadioError, TimeoutError, OSError)
        self.radio = self.ask(self.fl.Radio, port)

    def ask(self, what, *args):
        try:
            return what(*args)
        except self.errors as e:
            raise Stopped(f"the radio says: {e}" if isinstance(e, self.fl.RadioError) else f"no answer from the radio: {e}")

    def send(self, kind, data=b""):
        return self.ask(self.radio._ok, kind, data)

    def told(self, hz):
        return round(hz * (1 + self.pretend * 1e-6) / 10) * 10

    def state(self):
        """Slot A's flags, frequency, mode and level (dBm), and whether it is the active slot."""
        b = self.send(self.fl.STATE)
        if len(b) < 45 or b[0] != 1:
            raise Stopped("this Ferrite's state record is another version")
        return b[16], struct.unpack_from("<I", b, 21)[0] * 10, b[25], struct.unpack_from("<h", b, 27)[0], b[1] == 0

    def tune(self, hz):
        self.send(0x16, struct.pack("<BBI", 0, 1, hz // 10))

    def mute(self, on):
        self.send(self.fl.TUNE, bytes([0, 6, on]))

    def monitor(self):
        self.ask(self.radio.keys, "SIDE1")
        time.sleep(0.3)

    def sweep(self, centre, step, bars, count=1):
        """The band scope: {frequency: mean level in dBm} over `count` sweeps."""
        fl, link, told = self.fl, self.radio.link, self.told(centre)
        link.events.clear()
        self.send(fl.SCOPE, struct.pack("<BIHB", fl.SCOPE_START, told // 10, step // 10, bars))
        join, got, end = fl.ScopeJoin(), [], time.time() + 3 + count * bars * 0.02
        while len(got) < count:
            if time.time() > end:
                raise Stopped("the band scope sent nothing")
            self.ask(link.answers)
            while link.events:
                _, p = link.events.pop(0)
                if p[0] != fl.EV_SCOPE:
                    continue
                h = fl.parse_scope(p[1:])
                if not h["yours"]:
                    raise Stopped("the band scope was closed on the radio")
                if h["sweep"] and (h["centre"], h["step"], h["bars"]) == (told, step, bars) and (whole := join.add(h)):
                    got.append(whole["sweep"][3])
            time.sleep(0.005)
        return {centre + (i - bars // 2) * step: statistics.fmean(v) for i, v in enumerate(zip(*got[:count])) if None not in v}

    def scope_off(self):
        self.send(self.fl.SCOPE, bytes([self.fl.SCOPE_STOP]))

    def close(self):
        self.radio.close()

def strong(levels):
    """The peaks at least 20 dB over the band's floor: [(level, frequency)]."""
    floor, none = statistics.median(levels.values()), -999
    near = lambda f, k: levels.get(f + k * GRID, none)
    return [(v, f) for f, v in levels.items()
            if v >= floor + 20 and v > max(near(f, -1), near(f, -2)) and v >= max(near(f, 1), near(f, 2))]

def shape(levels, f):
    """A signal's (width, middle - f) in Hz, 12 dB under its top, or None if an edge can't be found."""
    top = [levels.get(f + k * 5000) for k in (-1, 0, 1)]
    if None in top:
        return None
    line = statistics.fmean(top) - 12
    ends = []
    for way in (-1, 1):
        for k in range(1, 7):
            inner, outer = levels.get(f + way * (k - 1) * 5000), levels.get(f + way * k * 5000)
            if inner is None or outer is None:
                return None
            if outer < line <= inner:
                ends.append(way * 5000 * (k - 1 + (inner - line) / (inner - outer)))
                break
        else:
            return None
    return ends[1] - ends[0], sum(ends) / 2

def find(c, say):
    """The strongest TETRA stations, a rough error of the radio (ppm) and an empty frequency."""
    seen, empty = [], []
    for low, high in BANDS:
        levels = {}
        for centre in range(low + 120 * GRID, high + 120 * GRID, 240 * GRID):
            levels |= {f: v for f, v in c.sweep(centre, GRID, 240).items() if low <= f <= high}
        if levels:
            seen += strong(levels)
            empty.append(min((max(levels.get(f + k * GRID, 0) for k in (-1, 0, 1)), f) for f in levels))
    found = []
    for level, f in sorted(seen, reverse=True)[:2 * MOST]:
        s = shape(c.sweep(f, 5000, 30, 2), f)
        if s and 22_000 <= s[0] <= 32_000:  # TETRA is some 27 kHz wide here; voice and data channels are narrower
            found.append((level, f, s[1]))
    say(f"{len(seen)} strong signals, {len(found)} of the strongest look like TETRA stations")
    found = found[:MOST]
    if len(found) < FEWEST:
        raise Stopped(f"it needs at least {FEWEST} stations: try a better place or antenna")
    return [f for _, f, _ in found], -statistics.median(m / f * 1e6 for _, f, m in found), min(empty)[1]

class Slot:
    """Slot A borrowed: muted, with the monitor on so that it always gives its level. Leaving puts everything back."""
    def __init__(self, c, empty):
        self.c, self.empty = c, empty

    def __enter__(self):
        self.home = check(self.c)
        try:
            self.c.mute(1)
            time.sleep(0.2)
            if not self.c.state()[0] & MUTED:  # the monitor would be loud
                raise Stopped("slot A can't be muted")
            self.c.tune(self.empty)
            self.c.monitor()
        except BaseException:
            self.__exit__()
            raise
        return self

    def __exit__(self, *_):
        before = signal.signal(signal.SIGINT, signal.SIG_IGN)  # a second Ctrl-C must not stop this
        try:
            for tries in range(3):  # an answer can get lost
                try:
                    return self.put_back()
                except Stopped as e:
                    why = e
            raise Stopped(f"{why}. Slot A isn't as it was: check its frequency ({self.home / 1e6:.5f} MHz), its mute (*) "
                          "and the monitor (SIDE1)")
        finally:
            signal.signal(signal.SIGINT, before)

    def put_back(self):
        c = self.c
        c.tune(self.empty)
        time.sleep(0.3)
        if c.state()[0] & OPEN:  # on an empty frequency only the monitor opens it
            c.monitor()
            if c.state()[0] & OPEN:  # unmuted it would be loud
                raise Stopped("the monitor stays on")
        c.tune(self.home)
        c.mute(0)
        time.sleep(0.3)
        flags, hz, *_ = c.state()
        if hz != self.home or flags & MUTED:
            raise Stopped("slot A doesn't read back right")

    def level(self, hz):
        told = self.c.told(hz)
        self.c.tune(told)
        time.sleep(SETTLE)
        got, end = [], time.time() + READ
        while not got or time.time() < end:
            flags, at, _, dbm, _ = self.c.state()
            if at != told or flags & (OPEN | MUTED) != OPEN | MUTED:
                raise Stopped("slot A was changed on the radio, or its monitor or mute didn't take")
            got.append(dbm)
        return statistics.fmean(got)

def check(c):
    """Slot A's frequency, if the radio is ready."""
    flags, hz, mode, _, active = c.state()
    for wrong, why in ((not active, "slot A is not the active one"),
                       (flags & OPEN, "slot A is receiving something: choose a quiet frequency"),
                       (flags, "slot A has to be on a plain frequency (VFO), on, and not muted or scanning"),
                       (mode != NFM, "slot A has to be on NFM: its filter decides where the edges are")):
        if wrong:
            raise Stopped(why)
    return hz

def centre(slot, stations, rough):
    """The rough error, improved until the edges are level: lopsided ones would falsify the measurement."""
    for _ in range(5):
        lean = []
        for f in stations:
            at = f * (1 - rough * 1e-6)
            lean.append((slot.level(at + 12_000) - slot.level(at - 12_000)) / 2 / 0.002 / f * 1e6)  # some 2 dB per kHz there
        step = max(-5, min(5, statistics.median(lean)))
        rough -= step
        if abs(step) < 0.5:
            return rough
    raise Stopped("the stations' middles can't be found: no result")

def edges(slot, stations, rough, rounds, say):
    """Each station's error of the radio in ppm; None where an edge isn't right."""
    at = {f: f * (1 - rough * 1e-6) for f in stations}
    got = {(f, x): [] for f in stations for e in EDGES for x in (-e, e)}
    order = [x for i, e in enumerate(EDGES) for x in ((-e, e) if i % 2 else (e, -e))]
    for n in range(rounds):
        for f in stations:
            for x in order if n % 2 else order[::-1]:
                got[f, x].append(slot.level(at[f] + x))
        say(f"round {n + 1} of {rounds} done")
    result = {}
    for f in stations:
        up, down = ([statistics.fmean(got[f, way * e]) for e in EDGES] for way in (1, -1))
        slope = (up[0] + down[0] - up[-1] - down[-1]) / 2 / (EDGES[-1] - EDGES[0])  # dB per Hz
        if max(up[0] - up[-1], down[0] - down[-1]) > DROP or slope < 0.001:
            result[f] = None
            continue
        off = statistics.fmean(u - d for u, d in zip(up, down)) / 2 / slope
        result[f] = (1 - (at[f] + off) / f) * 1e6
    return result

def agree(result):
    """The stations that agree with each other."""
    good = {f: p for f, p in result.items() if p is not None}
    if not good:
        return good
    mid = statistics.median(good.values())
    limit = max(0.3, 3 * 1.4826 * statistics.median(abs(p - mid) for p in good.values()))
    return {f: p for f, p in good.items() if abs(p - mid) <= limit}

def judge(good):
    """(error, its uncertainty, one station's scatter), or Stopped."""
    if len(good) < FEWEST:
        raise Stopped(f"only {len(good)} stations could be used, and it needs {FEWEST}: no result")
    scatter = statistics.stdev(good.values())
    if scatter > 0.6:
        raise Stopped(f"the stations don't agree (they scatter by {scatter:.1f} ppm): no result")
    return statistics.fmean(good.values()), (scatter ** 2 / len(good) + PLACE ** 2) ** 0.5, scatter

def selfcheck(c, rounds=2, say=print):
    check(c)
    say("Looking for TETRA stations with the band scope, about 40 s. Leave the radio alone until the end")
    try:
        stations, rough, empty = find(c, say)
    finally:
        c.scope_off()
    say(f"Measuring {len(stations)} of them with slot A, muted, about {len(stations) * (6 * rounds + 3) * 0.42:.0f} s")
    with Slot(c, empty) as slot:
        result = edges(slot, stations, centre(slot, stations, rough), rounds, say)
    used = agree(result)
    for f, p in result.items():
        say(f"  {f / 1e6:.4f} MHz  " + ("no good edge" if p is None else f"{p:+.2f} ppm" + ("" if f in used else "  left out")))
    error, sure, scatter = judge(used)
    say(f"The radio's UHF clock is {abs(error):.2f} +- {sure:.2f} ppm {'fast' if error >= 0 else 'slow'} "
        f"({len(used)} stations; one scatters by {scatter:.2f})")
    say(f"= {CLOCK * error * 1e-6:+.1f} Hz at its {CLOCK // 1_000_000} MHz clock, "
        f"{433.9 * error:+.0f} Hz when it transmits on 433.9 MHz")
    if abs(error) < 2 * sure:
        say("That is too little to be sure of: it needs no correction")
    return error, sure
