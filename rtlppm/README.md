# rtlppm

Measures how far off an RTL-SDR's or SDRplay RSP1's frequency is, using transmitters that are already on the air: TV (DVB-T), mobile masts
(LTE, and 5G at 15 kHz spacing) and TETRA base stations. It can then measure your own transmitter's error too.

- **[Calibration manual](CALIBRATION.md):** step by step for the receiver, a radio and a UV-K5's correction.
- **[Controlling an RT-950 Pro](RT950.md):** a script that sets it up and keys it over the cable, and what can go wrong. Its
  `selfcheck` lets the radio measure its own error, without an SDR.
- **[Results](RESULTS.md):** an RTL-SDR and an RSP1 calibrated, and an RT-950 Pro measured with both.

`rtlppm.py` only receives, and it decodes nothing: it uses the signals' fixed timing structure, not what they carry.

## You need

- An RTL-SDR with an antenna, and `rtl_tcp` (from the rtl-sdr package). Or an [RSP1](#rsp1)
- Python 3.10 or newer, and numpy

Only one program can use the dongle at a time, so close SDR++ and the like first.

## Use

```sh
python3 rtlppm.py scan               # find stations, once per place: saved in stations.json
python3 rtlppm.py measure            # the dongle's error, one minute
python3 rtlppm.py check --ppm 0.39   # what is left with that correction
python3 rtlppm.py carrier 433.89     # a transmitter's own error, the dongle's taken out
python3 rtlppm.py tune 433.9 --ppm 0.39   # live reading while you adjust a transmitter
```

`stations.json` is read by all the other commands. Scan again when you move, or when `measure` finds too few good readings.
Keep several lists with `--stations FILE` before the command. The list shows roughly where you are, so git ignores it.

## RSP1

An SDRplay RSP1, or a clone such as the MSI.SDR, works too. Put `--radio rsp1` before the command:

```sh
python3 rtlppm.py --radio rsp1 scan
python3 rtlppm.py --radio rsp1 measure
```

- It needs SDRplay's driver (API 3) and [SoapySDR](https://github.com/pothosware/SoapySDR) with its
  [SDRplay module](https://github.com/pothosware/SoapySDRPlay3). `SoapySDRUtil --find="driver=sdrplay"` should list it.
- It keeps its own list, `stations-rsp1.json`.
- On a clone with a connector for each band, use the UHF one (400 or 420 to 1000 MHz).
- **The sign changes in other programs.** `measure` gives the error, and `--ppm` here takes that same number. The PPM setting
  of SDRplay's driver, which CubicSDR and GNU Radio pass on, takes the opposite: for a receiver that reads 1.7 ppm high, -1.7.
  `measure` prints that number too.
- `--gain` goes from 0 to 65 dB.
- "no RSP1 found" after using libmirisdr: unplug it and plug it in again.

## Transmitting

`carrier` asks you to transmit. Use a frequency you are allowed to use, low power, a plain carrier, and a dummy load if you
have one. Keep the transmitter well away: a strong signal can damage the dongle. It starts at the lowest gain; if it sees
nothing, raise `--gain`.

## How accurate it is

- Averages repeat to a few hundredths of a ppm. A single reading scatters by about 0.1 ppm, because the tuner lands
  slightly differently each time.
- The dongle drifts as it warms up. For the best figure, let it run for half an hour.
- It is relative to the transmitters. Using three kinds shows up one that is off.
- Whole-number PPM settings are too coarse for this. The tool corrects the crystal's frequency in the driver instead, in
  steps of 0.035 ppm.

## Limits

- TV: DVB-T with 8K carriers in 8 MHz channels, 474 to 690 MHz. Not DVB-T2, ATSC or ISDB-T.
- Mobile: 729-821, 869-894 and 925-960 MHz.
- TETRA: 380-400 and 410-430 MHz, on a 12.5 kHz raster.
- `scan` needs at least three TV or mobile stations: one alone can't tell errors a few ppm apart.

## Tests

```sh
python3 -m unittest
```

They use made-up signals and need no dongle.
