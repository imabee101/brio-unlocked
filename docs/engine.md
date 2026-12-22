# Engine

`brio-live` takes raw frames from the camera, makes the picture in Vulkan compute shaders, and writes it to a virtual webcam. It is a single Rust program with two
dependencies, `ash` (Vulkan) and `libc`.

## Units

Everything between the first and the last stage is linear light in *scene units*: one unit is one step of the sensor at 33 ms and gain 4, whatever the current exposure is.
So frames with different exposures can be merged, and a change of exposure is not visible.

The noise of a pixel is known, not guessed: `variance = 0.129 · gain · signal + 0.37 + 0.145 · gain²` in sensor steps, measured. Nearly every decision below is a comparison
with that number.

## Stages

Times are for an RTX 4090 under load, 3.5 ms altogether. At 30 fps the card stays in a low power state, where a frame takes 6 to 9 ms.

| Stage | Shader | What it does |
|---|---|---|
| unpack | `unpack` | USB words to pixels, minus black level, minus this sensor's own fixed pattern |
| hot | `hot` | Known bad pixels and lone outliers get their neighbours' average |
| rows | `rows` | Every sensor row carries a small random offset in every frame. It is measured against the merged past and removed |
| pyramid, align | `pyr`, `align` | Finds how each part of the picture moved, coarse to fine |
| merge | `merge` | Averages with the past, but only where the difference is what noise alone would give. Up to 48 frames where nothing moves, up to 6 where something does |
| defects | `hot2` | A second look for bad pixels: with less noise, weaker ones stand out |
| green, colour | `green`, `colour` | Full colour for each pixel. Detail from another colour is used only as far as it stands clear of its noise |
| denoise | `wavelet` | Splits the picture into six sizes of detail and keeps, at each size, what stands clear of the noise expected there |
| tone | `tone` | Local brightness, smooth inside areas and sharp at edges, so shadows can be lifted without halos |
| final | `final` | Resize, colour matrix, shadow lift, highlight curve, vividness |
| output, stats | `output`, `stats` | Sharpening, dither, YUV; and the numbers for the automatic part |

Some choices worth knowing:

- **No grouping by similarity.** The first noise filter was a bilateral one. It turns noise into ragged edges and black specks, which look like cut paper on moving things. The
  wavelet filter blurs what it cannot tell from noise, and that looks natural.
- **Shadows are lifted only where the sensor saw light.** Lifting bare black gives grey mud.
- **Colour fades out near black.** Below about one step of light, colour is noise. Grey is the honest answer.

## The automatic part

[`auto.rs`](../engine/src/auto.rs) runs on the CPU, on 64 x 36 tiles per frame:

- **Exposure:** as much light as possible without losing highlights. Times are whole periods of the mains flicker where the light allows.
- **White balance:** a bright, less warm surface wins over a large warm one, because rooms are full of wood and skin and have few blue things.
- **Black level:** the sensor measures it again after each change of exposure and lands up to a step off, differently for each colour. In the dark that is a visible cast. What looks like
  dim light is left alone, and the rest counts as black.
- **Calm:** a change must stay for a moment before brightness or white follow it. Someone walking past changes nothing.

[`watch.rs`](../engine/src/watch.rs) finds out which exposure a frame was really taken with. The camera does not say, and gain and time arrive in different frames. Contrast gives it away.

## Service

`brio-live --service` shows apps a webcam that is always there. When an app starts watching, v4l2loopback sends an event, and the camera turns on: 1.6 seconds to the first picture. Three seconds
after the last app closed it, the camera turns off. If the camera is unplugged, apps see black until it is back. If the graphics driver gives up, the program ends and systemd
starts it again.

## Adding a stage

All picture buffers live in graphics memory that is exported on allocation, so CUDA, or another Vulkan program, can map them without a copy. `--cuda-check` maps the finished picture in CUDA and compares it.

- **As a shader:** write `engine/shaders/name.comp`, add a line to `stages` in `Engine::new()`. The bindings are listed in `common.glsl`. Before `final`, `A` holds linear camera colours at
  2088x1438 with the remaining noise variance in `.w`. After it, `rgb` holds the finished 1920x1080.
- **In CUDA:** `Gpu::export()` gives a file descriptor for any buffer. `cuda.rs` shows the import in 30 lines.
- **Ray tracing:** the engine reports whether the card offers `VK_KHR_ray_query`. Nothing uses it yet. Add the extension in `gpu.rs`.

There are about 29 ms left in every frame.
