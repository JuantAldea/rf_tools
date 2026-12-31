#!/usr/bin/env python3
"""Control an RT-950 Pro on Ferrite over its cable, to measure its frequency error. It keys only with Dry TX on.

    rt950.py status              what the radio shows and slot A's settings; changes nothing
    rt950.py set 433.9           put slot A on a frequency
    rt950.py key 433.9           one Dry TX transmission, 5 seconds
    rt950.py measure 433.9       rtlppm.py's carrier command, keying the radio when it asks
    rt950.py selfcheck           the radio's error by its own receiver, from TETRA stations; it never transmits

It runs Ferrite's own tools/ferrite_link.py, which is not part of this project: give its path with --link, or in the
FERRITE_LINK variable. That tool needs pyserial. See RT950.md.
"""
import argparse, os, re, signal, subprocess, sys, threading, time
import selfcheck

HERE = os.path.dirname(os.path.abspath(__file__))
SLOT = re.compile(r"^A(\*?) vfo (\d+\.\d+) MHz (\w+) (\w+) txtone (0x[0-9A-Fa-f]+) rxtone (0x[0-9A-Fa-f]+) offset (-?[\d.]+)", re.M)

class Refused(Exception):
    pass

class Radio:
    def __init__(self, link, port, wait=0.5):
        self.link, self.port, self.wait, self.code = link, port, wait, 0

    def run(self, *args, timeout=20):
        try:
            p = subprocess.run([sys.executable, self.link, self.port, *args], capture_output=True, text=True, timeout=timeout)
        except subprocess.TimeoutExpired:
            raise Refused(f"no answer from the radio in {timeout:.0f} s")
        self.code, self.error = p.returncode, p.stderr.strip().splitlines()[-1:] or ["no answer"]
        return p.stdout

    def read(self, *args):
        """For commands that only read: these can be repeated when an answer is lost."""
        for _ in range(4):
            if (t := self.run(*args)).strip():
                return t
            time.sleep(self.wait)
        raise Refused(f"the radio doesn't answer: {self.error[0]}")

    def press(self, keys):
        """Once only. The tool prints nothing for keys, so silence is not a failure: repeating would type them twice."""
        self.run("keys", keys)
        time.sleep(self.wait)

    def screen(self):
        return self.read("ui").split()[1]

    def dry(self):
        return re.search(r"\bdry=1\b", self.read("ui")) is not None

    def slot(self):
        m = SLOT.search(self.read("slot", "A"))
        if not m:
            raise Refused("slot A is not a plain frequency (VFO)")
        return dict(active=m[1] == "*", mhz=float(m[2]), mode=m[3], power=m[4], tones=(int(m[5], 16), int(m[6], 16)),
                    offset=float(m[7]))

    def set(self, mhz):
        """Types the frequency on the Home screen and reads it back."""
        digits = digits_of(mhz)
        for _ in range(3):
            for _ in range(5):
                if self.screen() == "Home":
                    break
                self.press("BACK")
            else:
                raise Refused("the radio doesn't get back to its Home screen")
            if not self.slot()["active"]:
                raise Refused("slot A is not the active one: choose it on the radio")
            self.press(" ".join(digits))
            if self.screen() == "Entry":
                self.press("OK")
            if abs(self.slot()["mhz"] - mhz) < 1e-5:
                return
        raise Refused(f"the radio reads {self.slot()['mhz']:.5f} MHz, not {mhz}: does it fit the step?")

    def ready(self, mhz):
        """Everything that has to be right before keying."""
        s = self.slot()
        for wrong, why in ((not s["active"], "slot A is not the active one"),
                           (abs(s["mhz"] - mhz) > 1e-5, f"slot A is on {s['mhz']:.5f} MHz, not {mhz}: use set"),
                           (s["mode"] not in ("FM", "NFM"), f"slot A is on {s['mode']}: it has to be FM or NFM"),
                           (s["power"].lower() != "low", f"slot A's power is {s['power']}: it has to be low"),
                           (any(s["tones"]), "slot A has a tone: switch CTCSS and DCS off"),
                           (s["offset"] != 0, "slot A has an offset: switch it off")):
            if wrong:
                raise Refused(why)
        if not self.dry():
            raise Refused("Dry TX is off, so this would really transmit: switch it on at MENU 0 8 8 5")

    def key(self, mhz, seconds):
        self.ready(mhz)
        t = self.run("key", "--slot", "a", "--seconds", f"{seconds:g}", timeout=seconds + 20)
        if m := re.search(r"^(refused|the radio unkeyed): .*", t, re.M):
            raise Refused(m[0])
        if self.code:
            raise Refused(f"the transmission failed: {self.error[0]}")
        return t

def digits_of(mhz):
    if not 100 <= mhz < 1000:
        raise Refused("frequencies from 100 to 999 MHz only")
    d = f"{mhz:.5f}".replace(".", "")
    return d[:6] if d.endswith("00") else d

def measure(radio, mhz, extra):
    """Starts rtlppm.py carrier and keys the radio, a few seconds at a time, from when it asks until it has enough."""
    radio.ready(mhz)
    before, after = [], extra
    if extra[:1] == ["--radio"]:  # rtlppm.py wants its general options before the command
        before, after = extra[:2], extra[2:]
    return follow(radio, mhz, [sys.executable, "-u", os.path.join(HERE, "rtlppm.py"), *before, "carrier", str(mhz), *after])

def follow(radio, mhz, command):
    p = subprocess.Popen(command, stdout=subprocess.PIPE, text=True)
    asked, enough = threading.Event(), threading.Event()
    def listen():
        for line in p.stdout:
            print(line, end="", flush=True)
            if "Transmit a plain carrier" in line:
                asked.set()
            if "good readings" in line:
                enough.set()
    t = threading.Thread(target=listen, daemon=True)
    t.start()
    try:
        while p.poll() is None:
            if asked.is_set() and not enough.is_set():
                radio.key(mhz, 4)
            else:
                time.sleep(0.2)
    except KeyboardInterrupt:
        try:
            p.wait(10)  # it got the same Ctrl-C, and is closing the receiver
        except subprocess.TimeoutExpired:
            pass
        raise
    finally:
        if p.poll() is None:
            p.terminate()  # rtlppm.py closes the receiver on this too
        p.wait()
        t.join(5)
    return p.returncode

def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--link", default=os.environ.get("FERRITE_LINK"), metavar="FILE", help="Ferrite's tools/ferrite_link.py")
    ap.add_argument("--port", default="/dev/ttyUSB0", help="the radio's cable (%(default)s)")
    sub = ap.add_subparsers(dest="cmd", required=True, metavar="COMMAND")
    sub.add_parser("status", help="show the radio's state; changes nothing")
    for name, text in (("set", "put slot A on a frequency"), ("key", "one Dry TX transmission"),
                       ("measure", "measure the radio's error; what follows the frequency goes to rtlppm.py carrier")):
        p = sub.add_parser(name, help=text)
        p.add_argument("mhz", type=float, metavar="MHZ")
        if name == "key":
            p.add_argument("--seconds", type=float, default=5, help="(%(default)g)")
        if name == "measure":
            p.add_argument("extra", nargs=argparse.REMAINDER, help="for example --gain 14.4, or first --radio rsp1")
    p = sub.add_parser("selfcheck", help="measure the radio's error with its own receiver, about 2 minutes")
    p.add_argument("--rounds", type=int, default=2, choices=range(1, 21), metavar="N",
                   help="times round the stations (%(default)s)")
    p.add_argument("--pretend", type=float, default=0, metavar="PPM",
                   help="to test the command: act as if the radio's clock were this much faster")
    a = ap.parse_args()
    if not a.link or not os.path.isfile(a.link):
        sys.exit("Ferrite's ferrite_link.py not found: give its path with --link or in FERRITE_LINK")
    radio = Radio(a.link, a.port)
    try:
        if a.cmd == "status":
            s = radio.slot()
            print(f"screen {radio.screen()}, Dry TX {'on' if radio.dry() else 'OFF'}, slot A {'active' if s['active'] else 'not active'}")
            print(f"{s['mhz']:.5f} MHz {s['mode']} power {s['power']}, tones {'on' if any(s['tones']) else 'off'}, offset {s['offset']:g}")
        elif a.cmd == "set":
            radio.set(a.mhz)
            print(f"slot A is on {a.mhz} MHz")
        elif a.cmd == "key":
            print(radio.key(a.mhz, a.seconds).strip())
        elif a.cmd == "selfcheck":
            signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))  # so that it puts slot A back on this too
            cable = selfcheck.Cable(a.link, a.port, a.pretend)
            try:
                selfcheck.selfcheck(cable, a.rounds, lambda text: print(text, flush=True))
            finally:
                cable.close()
        else:
            sys.exit(measure(radio, a.mhz, a.extra))
    except (Refused, selfcheck.Stopped) as e:
        sys.exit(f"stopped: {e}")
    except KeyboardInterrupt:
        sys.exit("stopped")

if __name__ == "__main__":
    main()
