# Brio Unlocked

**Custom firmware that gets the raw sensor data out of a Logitech Brio, and an engine that turns it into the picture the camera
should have made. Clean colour in a room lit only by a PC's own lights, at a steady 30 frames a second.**

[![test](https://github.com/imabee101/brio-unlocked/actions/workflows/test.yml/badge.svg)](https://github.com/imabee101/brio-unlocked/actions/workflows/test.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

![The same scene twice: one noisy frame from the sensor on the left, the finished picture on the right](docs/before-after.jpg)

<sub>A drawn scene, with the noise measured on the real sensor added, processed by the real engine. The round card is swinging.
Run `tools/simulate.py` to make it yourself.</sub>

The Brio has a good sensor and a good lens. But a small chip inside has to make the picture, and in the evening you get noise, or 15 frames
a second, or both. Phones do better in the dark because they merge many frames, and that takes computing power.

Your PC has plenty of it. It just never got to see the raw data. Now it does.

![The path from the sensor to your app](docs/stack.svg)

## What you get

- **Colour in the dark.** Up to 48 frames are merged where nothing moves. Moving things are followed and get their own, shorter memory.
- **A steady 30 frames a second, also in the dark.** No more slow motion as soon as the lamp is off.
- **Colours that were measured, not guessed.** An iPhone screen showed the camera 82 known colours. Two runs agreed to within 0.2% of white.
- **Nothing to set.** Exposure, white balance, black level and brightness run by themselves, and hold still when someone walks past.
- **Works in every app.** It is an ordinary webcam called **Brio Live**. The camera turns on when an app opens it and off again afterwards.
- **A way back.** The factory firmware stays in the camera, untouched. A build that does not work is gone after unplugging.

## Measured, not promised

A room lit only by a PC's lights, same place, same moment:

| | Camera's own picture | Its default in the dark | Brio Live |
|---|---|---|---|
| Frames a second | 30 | 15 | **30** |
| Contrast compared to noise | 35 | 52 | **246** |
| Average brightness (0–255) | 57 | 52 | **109** |

And with a simulated scene, where the perfect picture is known (signal to noise, higher is better):

| | One frame, still parts | Brio Live | One frame, moving card | Brio Live |
|---|---|---|---|---|
| Lamp-lit room | 23.3 dB | **31.6 dB** | 26.5 dB | **33.6 dB** |
| Evening | 18.2 dB | **27.1 dB** | 20.8 dB | **29.3 dB** |
| One small lamp | 15.5 dB | **23.5 dB** | 15.9 dB | **23.6 dB** |

Six minutes without a break: 10,709 frames, none late by more than half a frame. How all this was measured, and what did *not* help:
[docs/measurements.md](docs/measurements.md).

**What it does not do:** 4K. The sensor's 2x2 mode collects the light of four pixels in one, and that is what makes the dark work. The
result is a sharp 1080p. The camera's own 4K mode stays available to apps that pick the original camera, unless you choose [only raw](#only-raw).

## How the camera was opened up

- **It had a raw mode all along.** A factory test mode sends sensor data, but only 5 huge frames a second. A few small changes turn that into
  30 frames a second of the sensor's most sensitive mode. [Every change](docs/firmware.md)
- **The diagonal line.** A faint cut ran through every picture. The camera sends 2088 pixels a line, not the 2084 that
  I had measured, and the four missing ones wandered through the image. [The story](docs/firmware.md#the-diagonal-line)
- **It has a safety net.** Before the firmware starts, 192 bytes of our own look for a note in flash. If this build was started before and never
  confirmed, they put the factory firmware back. A build that hangs needs nothing but pulling the plug. [How that works](docs/flashing.md)
- **The tests pull the plug, too.** The real flasher runs against a simulated camera that loses power at every single step.
- **The picture is tested like code.** Every change is measured on a simulated scene, on a software graphics driver, on GitHub.

## Before you start

- A **Logitech Brio**, the 4K one: `lsusb` shows `046d:085e`. The Brio 100, 300 and 500 are different cameras.
- A **USB 3** port and cable. Raw video is 120 MB a second.
- **Linux**, and a graphics card with **Vulkan 1.3**. Developed on an NVIDIA RTX 4090; a frame takes it 3.5 ms, so far smaller cards should do.
- [Rust](https://rustup.rs), `glslc` (package shaderc or glslc), `v4l2loopback`, `7z`, Python 3.10+. [Packages per system](docs/development.md#set-up)

> [!WARNING]
> Flashing firmware is at your own risk and probably ends the warranty. The process is built to be undone and was tested on one
> camera. Read [how flashing works](docs/flashing.md) first. It takes five minutes.

No firmware is included here, because it belongs to Logitech. The tool gets it from Logitech's own download page.

## Install

```bash
git clone https://github.com/imabee101/brio-unlocked.git && cd brio-unlocked

# 1. Optional, but wise: a copy of everything in the camera. Takes 2 minutes, changes nothing.
./brio backup my-brio.bin

# 2. Get Logitech's firmware from Logitech, then build, check, flash, test and confirm.
./brio fetch
./brio install

# 3. The engine, the virtual webcam, and the service that connects them.
./install.sh
```

Choose **Brio Live** in your apps, or open [`viewer/index.html`](viewer/index.html) in a Chromium-based browser to just look at it.

**To undo everything:** `./install.sh --remove`, then `./brio restore`. [Details](docs/flashing.md#going-back)

## Only raw

```bash
./brio install --only-raw
```

Now the camera offers its raw video and nothing else: no Logitech modes, no 4K, no infrared camera, no microphone, no button. Ordinary apps have nothing left
to pick but **Brio Live**. It stays that way on any computer, so choose this for a camera that lives on your Linux PC. A plain `./brio install`
brings the other modes back. [What changes](docs/firmware.md#only-raw)

## Make it yours

The defaults are meant to be right. If you disagree, put options into `~/.config/brio-live.conf` and restart the service:

```bash
echo 'BRIO_LIVE_OPTIONS=--vivid 0.2 --mains 50' > ~/.config/brio-live.conf
systemctl --user restart brio-live
```

`--mains 50` is for countries with 50 Hz mains, so that lamps do not flicker. `brio-live --help` lists the rest.

## Room for more

Every picture stays in graphics memory, and CUDA can map the same memory without a copy: `--cuda-check` proves it. So a neural network, a ray-traced
relight or a better background blur can go between two stages without costing a frame. [Where to hook in](docs/engine.md#adding-a-stage)

## Documentation

| | |
|---|---|
| [Flashing and recovery](docs/flashing.md) | How it works, why it is hard to break, what to do if it stops |
| [Firmware](docs/firmware.md) | Every change, the raw format, and the story behind it |
| [Engine](docs/engine.md) | From raw data to picture, stage by stage |
| [Measurements](docs/measurements.md) | What was tested, how, and what did not work |
| [Hardware](docs/hardware.md) | What is known about the camera, its registers and its controls |
| [Troubleshooting](docs/troubleshooting.md) | When something is wrong |
| [Development](docs/development.md) | Layout, tests, safety rules, colour calibration |

## Status

Working on one camera and one computer. Not tested: other graphics cards, other Linux distributions, suspend, and very bright daylight.
[Reports are welcome](CONTRIBUTING.md).

Its sibling does the same for a microphone: [SoloCast Unlocked](https://github.com/imabee101/solocast-unlocked).

[MIT license](LICENSE). Independent project, not affiliated with Logitech: see [NOTICE](NOTICE.md).
