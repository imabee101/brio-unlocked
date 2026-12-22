# Firmware

`./brio build` takes Logitech's 2.0.58, applies the patches in [`firmware/brio/build.py`](../firmware/brio/build.py) and writes an image. Every patch
names the bytes that it expects to find, 2 to 12 of them. Anything unexpected stops the build.

## What is changed

| | Before | After |
|---|---|---|
| Raw video | 4208x3120, one frame in five, 5 frames a second | 2088x1440, every frame, 30 a second |
| Uncompressed 1280x720 | up to 30 fps | up to 60 fps |
| Uncompressed 1920x1080 | up to 30 fps | up to 60 fps |
| Start-up | straight into the firmware | through the [safety net](flashing.md#the-safety-net) |

Everything else is as Logitech made it: 4K, the compressed modes, autofocus, microphone, the infrared camera. Unless you want them gone:

## Only raw

`./brio install --only-raw` makes the camera describe itself over USB as one raw video mode and nothing else.

| | Before | After |
|---|---|---|
| Interfaces | 6: control, video, infrared, 2 for the microphone, button | 2: control, video |
| Kinds of video | YUYV, MJPEG, NV12, infrared | raw |
| Modes at USB 3 speed | 43, and one infrared | 1 |
| Length of the description | 3484 bytes | 680 bytes |

The firmware puts this description together at every start, from a list of 66 pieces and a few tables. So nothing has to be cut out of the program: the patches point
25 pieces to nothing, shorten the tables to one entry, choose a layout without infrared that Logitech left in the code, and turn the microphone off the way
Logitech does it for cameras without one. `make test-tools` runs that part of the firmware in an emulator and checks the description at all three USB speeds.

- The video is called `GR16`, raw data that starts with green and red. Linux knows the name, browsers and call apps skip it. So they show only Brio Live.
- The code for the old modes is still in the flash memory, but nothing leads to it. Removing it would free space that nothing needs.
- The controls for exposure, updates and flash memory stay. They are how Brio Live runs the camera, and how `./brio restore` gets back in.
- The factory firmware in copy 1 stays too. It runs only if ours can not. Without it, a failed update would be the end of the camera.

## Why not more?

Because it would not help. These were looked at and dropped:

- **60 fps raw.** The sensor can do it. The chip that packs the data for USB gives up at about 176 MB a second, and a full view needs more.
- **50 fps raw** of a 16:9 view would fit, but stutters in apps that show 30, which is nearly all of them.
- **More gain in the sensor.** It stops at 4x, and there the noise of the electronics is already as small as it gets.
- **90 fps at 720p.** The camera offers it once the table allows it, then loses every eleventh frame.
- **Removing the microphone** to make room. It costs nothing while no app uses it. (To get it out of the list of microphones: [only raw](#only-raw).)

## The raw mode

Vendor control 13 of extension unit 9 switches it on. After that, asking for `YUYV 1920x1080` (`GR16` in an only-raw build) starts raw video. The sensor's fast 2x2 mode comes from the image
processor's registers ([list](hardware.md#image-processor-registers)): width 1920, height 1440, 30 fps, preview context on.

A frame has 4,008,960 bytes, packed twice:

1. **USB words.** Four bytes hold three 10-bit words: bytes 0–2 are bits 2–9 of the three words, byte 3 holds their lowest two bits.
2. **Link bytes.** Those words are not pixels. They are the byte stream of the camera's internal link, cut into tens: four words make five bytes, with the fifth
   byte put together from the lowest two bits of the four words.
3. **Lines.** The link bytes form lines of 2612: 2088 pixels of 10 bits (2610 bytes, four pixels in five) and a 2-byte checksum.
4. **Pixels.** 1440 lines, 1438 with a picture. Colour filter: green-red in even lines, blue-green in odd ones. Black is near 42.5 of 1023.

[`unpack.comp`](../engine/shaders/unpack.comp) does it in 0.04 ms.

## The diagonal line

The first raw build used 2084 pixels a line. That number came from measuring: with 2084, vertical things in the picture were vertical. There was
a faint diagonal cut from the bottom left to the top right, but only in some scenes, and tests of the raw data found nothing.

The camera really sends 2088 pixels a line. The capture unit was told to expect 2084, so it dropped four pixels of each line, at a place that moved a little to the
left with each line. Everything left of that place was right, and so was everything right of it. Only *across* the line was the picture shifted by
four pixels, too little to notice in anything but fine print. A screenshot of a printed box gave it away.

What it teaches: a stream that is short by a fixed amount can look perfect almost everywhere. Now the tests count the bytes.

## Stopping

If raw video stops while the sensor runs at full speed, the camera restarts itself. Slowing the sensor to 5 frames a second and waiting 0.4 seconds avoids it. The engine
and the tool both do this. If the program is killed, the camera restarts, and is back after a few seconds.

## Making your own build

1. Change `PATCHES` in `build.py`. Find places with your own copy of the firmware. Do not commit any of it.
2. `./brio build stock.bin my.bin N`, with a number N that no build on this camera used before (`./brio status` shows the current one).
3. `./brio flash my.bin --dry-run`, then without `--dry-run`.
4. Test. If it is good: `./brio confirm`. If not: unplug the camera, plug it in, and the factory firmware is back.
5. The known checksum in `firmware/build.sha256` must be updated, or `make test-tools` fails on purpose.
