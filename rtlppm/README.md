# rtlppm

Measures how far off an RTL-SDR's frequency is, using transmitters that are already on the air: TV (DVB-T), mobile masts
(LTE, and 5G at 15 kHz spacing) and TETRA base stations. It can then measure your own transmitter's error too.

It only receives, and it decodes nothing: it uses the signals' fixed timing structure, not what they carry.

## You need

- An RTL-SDR with an antenna, and `rtl_tcp` (from the rtl-sdr package)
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
