# Development

## Set-up

| System | Packages |
|---|---|
| Arch | `rust shaderc v4l2loopback-dkms 7zip ffmpeg vulkan-icd-loader`, and headers for your kernel |
| Debian, Ubuntu 24.04 | `glslc v4l2loopback-dkms p7zip-full ffmpeg libvulkan1`, and Rust from [rustup.rs](https://rustup.rs) |
| Fedora | `rust cargo glslc p7zip-plugins ffmpeg-free vulkan-loader`, and v4l2loopback from RPM Fusion |

Only Arch-based Linux was tried. The other names come from the package lists. ffmpeg is needed only for saving pictures and for the picture tests. Tests also use the Python packages `keystone-engine`, `unicorn`, `numpy` and `pillow`:

```bash
python3 -m venv .venv && .venv/bin/pip install keystone-engine unicorn setuptools numpy pillow
make test PYTHON=.venv/bin/python
```

## Layout

| | |
|---|---|
| `brio` | The firmware tool. Plain Python, no packages |
| `firmware/brio/` | `build.py` patches, `flash.py` flasher, `image.py` image format and checks, `camera.py` USB controls and capture, `lz.py` compression |
| `firmware/safety-net.asm` | Source of the 192 bytes that run first |
| `engine/` | Brio Live. `src/` in Rust, `shaders/` in GLSL |
| `system/`, `install.sh` | Virtual webcam and service |
| `viewer/` | A page that shows the picture |
| `tools/simulate.py` | Picture quality without a camera |
| `tools/calibrate/` | Colour calibration with a phone |
| `tests/` | Flasher, safety net, image checks, docs |

## Tests

| | |
|---|---|
| `make test-tools` | The flasher against a simulated camera, the safety net in a processor emulator, the docs |
| `make test-engine` | Format, lints and unit tests of the engine |
| `make test-picture` | Picture quality. Without a graphics card: install Mesa's `lavapipe` and set `FRAMES=12` |
| `./brio test` | The real camera: raw video three times, then each normal mode |

With `stock.bin` in place, `make test-tools` also checks that the build gives exactly the known image.

To try the engine on real data without installing it: `cd engine && cargo run --release -- --seconds 10 --verbose --shot out.png` (stop the service first).

## Safety rules

- Never commit firmware, dumps, disassembly or recordings. `.gitignore` and the tests on GitHub guard this.
- Never send unknown controls to the camera, above all not to unit 6.
- Each flashed build needs a new note number. `./brio install` takes care of it.
- Whoever changes the flasher adds a test that fails without the change.

## Colour calibration

The numbers in the engine come from one camera and should fit others of the same model. To check yours, use a phone with a good screen:

1. On the phone: full brightness. Turn off True Tone, Night Shift and automatic brightness. Darken the room.
2. `python3 tools/calibrate/record.py run1.npz`, open the address it prints on the phone, hold the phone one finger away from the lens.
3. It starts by itself as soon as the phone covers the view, and takes a minute and a half. Do it twice.
4. `python3 tools/calibrate/fit.py run1.npz run2.npz` prints the numbers and says where they go.

Phone and computer must be in the same network. The page loads nothing from the internet.

`record.py` was tidied up after the two real runs. Since then it ran against a simulated phone only, up to the point where the phone must cover the lens.
`fit.py` gives the engine's matrix from the original recordings.
