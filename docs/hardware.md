# Hardware

What is known about the camera, all of it learned from one Logitech Brio (046d:085e).

| Part | |
|---|---|
| Main chip | Alpha Imaging AIT842. ARM code, 4 MB flash, USB 3 |
| Image processor | onsemi AP1302, between sensor and main chip |
| Sensor | 13 megapixels, 4208 x 3120, colour filter green-red / blue-green. 2x2 mode: 2088 x 1440 |
| Second camera | infrared, for face login. Untouched, or hidden by an [only-raw](firmware.md#only-raw) build |

## Sensor, measured

| | |
|---|---|
| Gain | 0.5 to 4. Higher values are accepted and do nothing |
| Noise, variance in steps | `0.129 · gain · signal + 0.37 + 0.145 · gain²` |
| Black level | 42.75, 42.55, 42.45, 42.7 for green, red, blue, green. Strays by up to a step after each change of exposure, steady otherwise |
| Rows | a random offset of 0.3 to 0.4 steps for each row in each frame |
| New exposure arrives | gain after about 3 frames, time often one frame later |
| White in daylight | red x 1.54, blue x 1.67 to match green |
| Lens | passes 10 to 15% less red in the corners |

## Vendor controls

All are UVC extension unit controls, reachable without admin rights. Only controls whose effect is known are listed, and only those are used.

| Unit | Control | Effect |
|---|---|---|
| 9 | 5, 6 | Address and value of an image processor register |
| 9 | 7, 8, 9 | Memory kind (`0x80` = flash), address and length, data. Reading is harmless. **Setting control 9 writes to flash** |
| 9 | 13 | Raw mode on or off |
| 6 | 3, 4, 5 | Firmware update: data in blocks of 32 bytes, command, status |
| 11 | 17 | Restart |

> [!CAUTION]
> Unit 6 has more controls. It is the unit that writes firmware, so do not try them blindly.

## Image processor registers

| Register | |
|---|---|
| `0x2000`, `0x2002` | Picture width and height |
| `0x2014` | 1: preview context, here the sensor's 2x2 mode |
| `0x2020` | Highest frame rate, times 256 |
| `0x5002` | Lowest four bits: automatic exposure mode, 0 is manual |
| `0x500c`, `0x500e` | Exposure time in microseconds, high and low half |
| `0x5006` | Gain, times 512 |
| `0x0006` | Error counter |
