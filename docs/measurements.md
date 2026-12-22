# Measurements

One camera, one computer (RTX 4090, Linux). Commands are given where the measurement can be repeated.

## Against the camera's own picture

A room at night, lit by the white lights of a PC case and a little by a screen. Camera fixed, three measurements within a minute. Noise is the change from frame to frame in areas of medium
brightness, contrast the distance between the 10% darkest and the 10% brightest parts.

| | fps | Brightness | Noise | Contrast | Contrast / noise |
|---|---|---|---|---|---|
| Camera, NV12 1080p, fixed frame rate | 30 | 57 | 2.37 | 83 | 35 |
| Camera, NV12 1080p, frame rate may drop | 15 | 52 | 1.76 | 92 | 52 |
| Brio Live | 30 | 109 | 0.51 | 125 | 246 |

This comparison flatters any engine that merges frames, because nothing moved. That is why there is also a simulation with movement.

## Simulated scene

`tools/simulate.py table`. It draws a scene, blurs it like the lens and the moving object do, applies the colour filter, adds the measured noise, packs it like the camera, and runs the engine on it.
The truth is known, so errors are errors: lost detail counts as much as noise. "One frame" has the same colours and tones, without noise processing.

| | Still: one frame | Still: Brio Live | Moving: one frame | Moving: Brio Live |
|---|---|---|---|---|
| Lamp-lit room | 23.3 dB | 31.6 dB | 26.5 dB | 33.6 dB |
| Evening | 18.2 dB | 27.1 dB | 20.8 dB | 29.3 dB |
| One small lamp | 15.5 dB | 23.5 dB | 15.9 dB | 23.6 dB |

The card swings 1.1 times a second over a fifth of the picture. `make test-picture` fails if the gain shrinks. A software Vulkan driver gives the same numbers as the graphics card, to 0.1 dB.

## Steady running

| | |
|---|---|
| 10,709 frames in 6 minutes, read like an app does | 30.0 fps, longest gap 42 ms, brightness drifted by 3.4 of 255 over the whole run, never by more than 0.15 at once |
| Finished picture after the camera starts sending a frame | 40 to 45 ms, of which the camera sends for 33 |
| App opens the camera, first picture | 1.6 s |
| Camera unplugged and back while an app watches | picture back by itself in a few seconds |
| Exposure changes by 8x, `--test-exposure 8` | largest step in brightness 0.3 of 255 |

The delay from light to screen was not measured. Add the exposure time (up to 33 ms) and whatever the app and the screen need.

## Colour

A phone showed 82 Display P3 colours one finger away from the lens, twice. [How to repeat it](development.md#colour-calibration)

| | |
|---|---|
| Run 1 against run 2 | 0.01% of white typical, 0.2% worst |
| Colour error after the fit (CIE 1976) | mean 4.2, median 2.1 |
| With the matrix that was guessed before | mean 19.7 |

The worst patches are strong colours close to the edge of what this sensor can tell apart.

White balance, tested on simulated rooms in daylight (1.00 is perfect): wooden table and grey wall, red 1.00 and blue 1.03. Wooden table and beige wall, 0.94 and 1.11. Blue wall, 1.03 and 0.96. In warm
light a blue wall is still wrong by about 20%.

## How noise spreads over sizes of detail

Share of a pixel's noise variance after colour reconstruction, per level of the wavelet filter. The same at every brightness and gain, and that is why the filter can rely on it.

| Level (pixels) | 1 | 2 | 4 | 8 | 16 | 32 |
|---|---|---|---|---|---|---|
| Brightness | 1.05 | 0.135 | 0.028 | 0.0067 | 0.0016 | 0.0004 |
| Colour | 0.60 | 0.31 | 0.093 | 0.024 | 0.0061 | 0.0015 |

## Things that did not help

- **A bilateral noise filter**, in five variants. Black specks and ragged edges on moving things, whatever the settings.
- **A longer memory for moving things.** More than 6 frames turns small matching errors into large soft patches.
- **Removing row offsets everywhere.** They are measured against the past, so this freezes the first frame's offsets for good.
- **Taking the darkest spot for black.** Without anything black in view it is wrong by up to 0.8 steps, differently for each colour: green shadows.
- **Averaging every surface that could be white.** A wooden table turned the room blue-green.
- **Higher frame rates and more gain** in the firmware: [why](firmware.md#what-is-changed).
