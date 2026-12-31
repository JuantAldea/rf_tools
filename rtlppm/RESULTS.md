# Calibration results

Two SDRs calibrated against commercial and professional stations (TV, mobile masts and TETRA), and an RT-950 Pro then measured
with both SDRs. The radio is never used as a reference. All on 31 December 2026, local time. In ppm, plus means too high.

| | Error | Its clock, nominally | Its clock, really | Clock correction |
|---|---|---|---|---|
| **RTL-SDR** (R820T) | reads **0.39 +- 0.02 ppm** high | 28,800,000 Hz | 28,799,988.8 Hz (slow) | **-11.2 +- 0.6 Hz** |
| **RSP1** clone (MSI.SDR) | reads **1.64 +- 0.03 ppm** high | 24,000,000 Hz | 23,999,960.6 Hz (slow) | **-39.4 +- 0.7 Hz** |
| **RT-950 Pro** | transmits **0.09 +- 0.02 ppm** high | 26,000,000 Hz | 26,000,002.3 Hz (fast) | **+2.3 +- 0.5 Hz**, not needed |

- **Clock correction:** what to add to the clock's nominal frequency to get the real one, for a program that asks for it.
- **The signs differ** because a receiver with a slow clock reads high, and a transmitter with a fast clock transmits high.
- **As ppm:** `--ppm 0.39` and `--ppm 1.64` here, and -1.64 in SDRplay's driver.
- **On the air,** the RT-950 Pro is 39 Hz high at 433 MHz and 13 Hz at 145 MHz.
- **The radio's own receiver** gives +0.05 +- 0.08 ppm from the stations: it agrees, but far less precisely
  ([part 3](#3-the-radios-own-check)).

## 1. The receivers

### Measurements

Each against the stations, with `rtlppm.py`. Runs marked * were made while measuring a transmitter.

| RTL-SDR | ppm | | RSP1 | ppm |
|---|---|---|---|---|
| 19:53 | +0.389 +- 0.056 | | 20:51 | +1.647 +- 0.008 |
| 19:56 | +0.394 +- 0.013 | | 20:54 * | +1.636 +- 0.020 |
| 19:59 * | +0.419 +- 0.025 | | 20:55 | +1.661 +- 0.013 |
| 20:10 | +0.380 +- 0.013 | | 21:02 * | +1.651 +- 0.013 |
| 21:39 * | +0.403 +- 0.014 | | 21:04 | +1.624 +- 0.012 |
| 21:44 * | +0.384 +- 0.017 | | 21:05 * | +1.637 +- 0.011 |
| 21:45 * | +0.409 +- 0.020 | | 21:22 | +1.619 +- 0.012 |
| | | | 21:26 * | +1.638 +- 0.013 |
| | | | 21:27 | +1.667 +- 0.010 |

One full run of each, by kind of station:

| | RTL-SDR, 19:56 | RSP1, 20:51 |
|---|---|---|
| TV | +0.398 +- 0.024 ppm | +1.672 +- 0.005 ppm |
| Mobile | +0.395 +- 0.021 ppm | +1.623 +- 0.021 ppm |
| TETRA | +0.389 +- 0.023 ppm | +1.646 +- 0.008 ppm |

The kinds differ by more than their own uncertainties, on the RSP1 by 0.05 ppm in this run and 0.1 ppm in a shorter one. That is
why the results at the top have wider limits than the averages of the runs.

### Calibration

| | RTL-SDR | RSP1 |
|---|---|---|
| Correction tried | 0.39 | 1.65 |
| **Left with it applied** | **+0.004 +- 0.023 ppm** | **-0.019 +- 0.026 ppm** |

Nothing is stored in the receivers: each program needs the correction.

- **RTL-SDR:** where only whole ppm can be set, leave it at 0.
- **RSP1:** the setting of SDRplay's driver, which CubicSDR and GNU Radio pass on, has the opposite sign: -1.64, or -2 where only
  whole numbers are taken. SDR++'s SDRplay source has no such setting.

## 2. The RT-950 Pro

### Measurements

In Dry TX (the power amplifier off). Error of the radio = as read - the receiver's own error, from the stations.

| | Receiver | As read | Receiver's own error | **The radio** |
|---|---|---|---|---|
| **UHF**, 19:16 | RTL-SDR | +0.402 | +0.326 | **+0.075 +- 0.030 ppm** |
| 21:02 | RSP1 | +1.738 | +1.651 | **+0.087 +- 0.013 ppm** |
| 21:05 | RSP1 | +1.735 | +1.637 | **+0.097 +- 0.011 ppm** |
| 21:26 | RSP1 | +1.736 | +1.638 | **+0.098 +- 0.013 ppm** |
| 21:39 | RTL-SDR | +0.520 | +0.403 | **+0.117 +- 0.018 ppm** |
| 21:45 | RTL-SDR | +0.489 | +0.409 | **+0.080 +- 0.022 ppm** |
| **VHF**, 21:33 | RSP1 | +1.727 | +1.642 | **+0.085 +- 0.017 ppm** |
| 21:44 | RTL-SDR | +0.457 | +0.384 | **+0.074 +- 0.024 ppm** |

| UHF - VHF, compared directly | |
|---|---|
| RTL-SDR, 10 pairs of transmissions | +0.037 +- 0.024 ppm |
| RSP1, 4 pairs | +0.009 +- 0.006 ppm |

- **UHF** on 433.9 MHz (the first on 433.89), **VHF** on 145.25 MHz.
- **The RSP1 on VHF:** its 120-250 MHz port hears no stations, so its own error is the average of the nine runs in part 1, which
  were made on its UHF port.
- **Not used:** VHF with the RTL-SDR at 19:30, -0.072 +- 0.040 ppm. The dongle's own error read +0.443 ppm in that run, against
  +0.39 in the others, which pulls the result down.
- The 19:16 run and the pairs were made with test scripts, and so was the RSP1's VHF run. The others are `rtlppm.py carrier`, all
  but the 21:02 run keyed by `rt950.py measure`.

### Calibration

**No correction is needed.** Both chips transmit about 0.09 ppm high, and both receivers agree. If a correction is ever possible,
it is -0.09 ppm. Ferrite 0.9.21 has no setting for it. Never write to the radio's factory calibration to get one.

## 3. The radio's own check

The RT-950 Pro can also measure stations itself, without an SDR. It can't follow their timing as `rtlppm.py` does: its receiver
passes only voice, up to about 3 kHz. But it measures levels, so it can compare a station's two edges and find the middle. Where
that lies too low, the radio's clock is fast by as much.

Ten TETRA stations, on UHF, with test scripts that aren't in this folder:

| | The radio | One station scatters |
|---|---|---|
| **Slot A tuned to each edge**, 0.16 s to settle, 0.24 s of readings | **+0.05 +- 0.08 ppm** | 0.26 ppm |
| The band scope over the cable, 10 ms a point (its slowest) | -0.21 +- 0.09 ppm | 0.28 ppm |

- **The slow way agrees with both SDRs** (+0.09 ppm). It is the one to trust: after a change of frequency the slot's level took
  about 0.1 s to settle.
- **The band scope doesn't agree.** The same stations came out up to 0.9 ppm apart in the two ways.
- **What it proves:** the radio is within some 0.3 ppm of the stations. It is too coarse to confirm the +0.09 itself, because
  reflections tilt each station's edges. The SDRs' result stands.
- **Not used:** a first slow run on seven stations, +0.06 +- 0.11 ppm. Its outer edges were partly in the noise.

### `selfcheck`

`rt950.py selfcheck` does the slow way by itself: see [RT950.md](RT950.md#without-an-sdr-selfcheck). To test it, the radio was
tuned off by a known amount, as if its clock were that much faster. It used eight stations each time:

| Offset | Found | Difference |
|---|---|---|
| none | -0.04 ppm | -0.04 |
| +0.28, hidden until the end | +0.23 ppm | -0.05 |
| +1.80, hidden until the end | +1.76 ppm | -0.04 |
| +3.00 | +2.96 ppm | -0.04 |
| -4.00 | -4.02 ppm | -0.02 |

It finds a change to within 0.05 ppm. But every run is some 0.13 ppm under the SDRs' +0.09, which is why it gives its results as
+- 0.16 ppm. These runs were on one radio, in one place.

**A wider weak-signal filter gives the same result.** On a weak signal the radio's chip changes to a much narrower filter, and the
level drops at once: 16 kHz from the middle of one station it read -102 dBm, and -76 with that filter as wide as the normal one.
`selfcheck` stays closer in because of that. The same evening, one run after the other, with the charger unplugged:

| Weak-signal filter | Edges measured | Error | Stations used | One scatters by |
|---|---|---|---|---|
| As Ferrite sets it | 13 to 14 kHz out | +0.02 +- 0.16 ppm | 8 of 9 | 0.13 ppm |
| Widened | 13 to 14 kHz out | -0.02 +- 0.16 ppm | 7 of 8 | 0.16 ppm |
| Widened | 15 to 17 kHz out | +0.07 +- 0.18 ppm | 7 of 8 | 0.24 ppm |

- On the seven good stations that the first two runs share, they differ by 0.05 +- 0.03 ppm: too little to be sure of.
- In the last run one station was left out by hand, the one the other two left out by themselves. With it: +0.15 ppm.
- Widened, weaker stations can be measured. In another test that changed the filter back and forth, it was 9 of 10 stations
  instead of 8.
- Further out is no better: the stations agree less.
- The station left out read 1.4 ppm low in the afternoon and 1.6 high that evening, when the signal levels were different too. A
  transmitter doesn't change like that: it is how its signal arrives.

`selfcheck` can't widen the filter itself. That took a test build of Ferrite, with its command `bk rxif 4808`.

**TV and mobile don't work for the radio.** It hears only a sliver of such wide signals. Inside the TV channels it read much the
same level as between them. Two mobile carriers near 783 and 816 MHz stood out by some 10 dB, but their edges were blurred and
changed between two looks. That TETRA is as good a reference shows in part 1: the SDRs measured all three kinds, and they agree
to 0.01 ppm on the RTL-SDR and 0.05 on the RSP1.

Another receiver or radio can differ, and all of them move with temperature: see the [calibration manual](CALIBRATION.md).
