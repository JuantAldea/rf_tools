# Calibration manual

How to find a receiver's frequency error, then a radio's, and correct both. The [README](README.md) lists the commands.
For an RSP1, add `--radio rsp1` straight after `rtlppm.py` in every command here.

## 1. The receiver

1. Connect an antenna that receives TV and mobile signals. Close other programs that use the receiver.
2. Let it run for half an hour. `measure --seconds 1800` does that, and its drift figure shows whether it has settled.
3. Once per place: `python3 rtlppm.py scan`
4. `python3 rtlppm.py measure`. Write down the ppm, its uncertainty and the date.
5. Check it, with your own figure: `python3 rtlppm.py check --ppm 0.39`. What is left should be zero, give or take two or
   three times its uncertainty.

Good signs: the three kinds of station agree within a few hundredths of a ppm, and few readings are left out. A station left
out every time is probably not what `scan` took it for: delete it from the station list.

Measure again on another day, or when the room is warmer or colder. The crystal moves with temperature.

## 2. A radio

You don't need to correct the receiver first: `carrier` measures its error before and after the radio's, and takes it out.

1. Choose a frequency you may transmit on. It has to fit the radio's step: with 12.5 kHz, 433.900 MHz does and 433.890
   doesn't.
2. Set the radio to FM, its lowest power, no offset and **no CTCSS or DCS**: with a tone, every reading is refused.
   Narrow or wide doesn't matter.
3. Put it a few metres from the antenna. Leave the antenna connected: the stations are needed too.
4. `python3 rtlppm.py carrier 433.9`
5. For the first half minute it reads the stations: don't transmit. When it says so, hold PTT for about 15 seconds without
   talking. Several short presses add up.
6. The last line is the radio's own error. Minus means that it transmits low.

| It says | Do |
|---|---|
| too strong | move the radio away. Stay at the lowest gain |
| no steady carrier seen | check the frequency, tones off and silence; then raise `--gain` a little |
| fewer readings than wanted | press again, or give it longer with `--wait 240` |

Warm-up matters here too. Measure the radio at the temperature it is normally used at, and twice, some minutes apart.

An RT-950 Pro on Ferrite can be set up and keyed over its cable instead of by hand: see [RT950.md](RT950.md).

## 3. Correcting a UV-K5

These radios have one crystal setting for everything, in steps of 5 Hz in 26 MHz: **0.1923 ppm**, or 83 Hz at 433 MHz.
Firmware from the egzumer and F4HWN family can change it in the menu item `FrCali`, if built with `ENABLE_F_CAL_MENU=1`.

1. **Write down the value that `FrCali` shows.** It is the factory's, and saving a new one replaces it.
2. New value = old value + error in ppm / 0.1923, rounded. An error of -0.96 ppm gives -5 steps: from 4, that is -1.
3. Save it, and measure again. What is left should be under about 0.1 ppm, half a step, plus the uncertainty.
4. If the error has doubled instead, the sign is the other way round: go back to the old value and move the other way.

The menu allows -50 to +50, about 9.6 ppm each way.

Not yet done on a radio: the step and the sign come from the firmware's source, where the setting is the crystal's real
frequency. Update this section after the first correction.

### Results on one radio

31 December 2026, 433.900 MHz, FM wide, lowest power, one press of about 12 seconds, with an RTL-SDR at its lowest gain:

| | ppm |
|---|---|
| The radio as read, 11 readings | -0.578 +- 0.022 |
| The dongle's own error, measured a few minutes later | +0.380 +- 0.013 |
| **The radio's own error, before correction** | **-0.958 +- 0.026**, or 416 Hz low |
| Correction worked out | -5 steps of `FrCali` |
| After correction | not done yet |

At this distance, gains of 14.4 and 28 dB overloaded the dongle: over a third of the samples clipped. Even so, their readings
(-0.614 and -0.603) agreed within 0.04 ppm. The radio was not warmed up first, and this was one short measurement. It was made
with a test script and `measure`, not with `carrier`.

### Other radios

For another radio you need the same two facts: the size of a step in ppm, and its direction. If they aren't documented,
measure, move the setting by a few steps, and measure again.

## 4. How it works

- **TV and mobile:** each symbol starts with a copy of its own end. How far the phase turns between the two copies gives the
  frequency error. That repeats every 1116 Hz (TV) or 5 kHz (mobile), so `scan` looks for the one ppm that fits all stations.
- **TETRA:** each symbol turns the phase by an odd multiple of 45 degrees. The fourth power removes the data and leaves the
  error, which repeats every 4.5 kHz.
- **A radio:** the slope of the carrier's phase over 0.1 s. Quiet microphone noise averages out.
- **Together:** each kind of station counts the same, however many there are.

## 5. What we learnt

- **The tuner sets the limit, not the 8-bit samples.** With an RTL-SDR (R820T), readings at one tuning repeat within about
  0.01 ppm, but tunings differ by up to 0.2 ppm. So every reading uses a slightly different tuning, and many are averaged.
- **One station isn't enough.** Three kinds show up a wrong one.
- **Whole ppm are too coarse.** Setting the crystal's frequency in the RTL-SDR's driver gives steps of 0.035 ppm.
- **Don't correct twice.** After correcting in one program, leave the PPM setting at 0 in the others on the same chain.
- **In `rtl_sdr` and `rtl_tcp`, `-g 0` means automatic gain**, not the lowest. The lowest is 0.9.
- **Plain carriers can pass for TETRA stations.** `scan` rejects them by their shape.

## 6. Keeping a record

Note these each time, and keep them out of the repository together with the station lists, which show where you are:
date, receiver, warm-up time, room temperature, each kind's ppm, the total and its uncertainty; for a radio also its
frequency, power, firmware, and the setting before and after.
