# Flashing and recovery

Read this before `./brio install`. It takes five minutes.

## What is in the camera

The camera has 4 MB of flash memory. This project uses three parts of it:

| Address | What | Who writes it |
|---|---|---|
| `0x000000` | Bootloader | Nobody. The tool refuses images that ask for it |
| `0x00e000` | Copy 1: the firmware from the factory | Nobody. The camera's own updater leaves it alone on 4 MB cameras, and the tool checks that yours is one |
| `0x079000` | Copy 2: updates | Logitech's updates, and this project |
| `0x3f0000` | Notes: 16 bytes for each flashed build | Our safety net and `./brio confirm` |

At power-on the bootloader checks copy 2: header and checksum. If both are right it starts copy 2, otherwise copy 1. That is Logitech's own design,
and it already covers everything that goes wrong *while writing*. A half-written copy 2 is simply not started.

## The safety net

It does not cover a firmware that is complete but hangs. So every image built here starts with [192 bytes of our own](../firmware/safety-net.asm).
They run before anything else and look at this build's note in flash:

| Note | Meaning | What happens |
|---|---|---|
| blank | First start | Write `TRY1`, start the new firmware |
| `TRY1` | Was started before, nobody confirmed it | Erase the header of copy 2, start the factory firmware, now and from now on |
| `TRY1GOOD` | Confirmed | Start the firmware |

**So a bad build needs nothing but unplugging the camera and plugging it in again.** `./brio install` confirms a build only after raw video and all normal
modes that it offers have passed their tests.

## What `./brio install` does

1. Reads the notes and picks the first unused one.
2. Builds the image from `stock.bin`. Any other input than Logitech's 2.0.58 is refused.
3. Checks the image: container, both checksums, sizes, and that it does not ask to replace the bootloader.
4. Checks the camera: 4 MB of flash, a factory copy with a valid checksum, and exactly the bootloader that this image was made for.
5. Sends the image. Up to here nothing has been written, and stopping is harmless.
6. Tells the camera to write. This takes about 4 seconds, during which the camera works alone. **Do not unplug it now.** If the power fails anyway, it
   starts the factory firmware.
7. Reads copy 2 back and compares every byte. Reads the bootloader and the factory copy again and compares them with step 4.
8. Restarts the camera, tests it, confirms the build.

`./brio flash FILE --dry-run` runs all checks for an image and writes nothing.

## Requirements

- USB ID `046d:085e`. `./brio status` finds the camera and says what it runs.
- It does not matter which firmware version the camera has now. What matters is its bootloader, and step 4 checks it. The camera this was made with came with
  version 1.0.379.
- Read and write access to `/dev/video*`. On most systems the logged-in user has it. No admin rights are needed.

## Going back

```bash
./brio restore          # Logitech's 2.0.58, needs stock.bin (./brio fetch)
```

This uses the same checks. The factory firmware is still in copy 1 as well, and Logitech's own update program keeps working (not tried with an [only-raw](firmware.md#only-raw) build).

## If something goes wrong

| What you see | What to do |
|---|---|
| `STOP: ...` | A check failed and nothing was changed. The message says which one |
| `PROBLEM: copy 2 differs` | Do not restart the camera. Flash again |
| The camera does not come back after flashing | Unplug it, wait five seconds, plug it in. The safety net starts the factory firmware |
| Apps see the camera, but Brio Live says it sends no raw video | It fell back to the factory firmware. Run `./brio install` again |

## Has this been tested?

- On one real camera: eight builds flashed, all read back exactly, all started.
- The camera's real bootloader (from a backup, so not in this repository) ran in an emulator, with builds that hang, power cuts at 32 random moments
  while writing, a power cut while going back, and a flipped bit. It always ended on a working firmware.
- `make test-tools` repeats this without Logitech's code: the real flasher against a simulated camera that loses power at every step, and the real safety net in a
  processor emulator.

What was *not* tested on real hardware is a build that hangs. That happened only in the emulator.
