# Troubleshooting

Start with these two:

```bash
./brio status                                # camera and firmware
journalctl --user -u brio-live -n 30         # what the engine says
```

| What you see | Reason | What to do |
|---|---|---|
| "Brio Live" is not in the list of cameras | The virtual webcam is not loaded, or the service does not run | `systemctl --user status brio-live`, `lsmod \| grep v4l2loopback`. After a kernel update the module may need rebuilding |
| `waiting for the virtual webcam` | v4l2loopback was loaded with other settings | Close apps that use it, then `sudo modprobe -r v4l2loopback && sudo modprobe v4l2loopback` |
| The picture stays black | No camera, or another app has it | The log says which. Choose "Brio Live" in that app, not "Logitech BRIO" |
| `the camera is not sending raw video` | It runs Logitech's firmware | `./brio status`, then `./brio install` |
| `Device or resource busy` | An app uses the camera directly | Close it, or let it use "Brio Live" |
| The Brio's microphone, 4K or infrared camera is gone | An only-raw build | `./brio install` without `--only-raw` |
| Stripes that move under lamps | 50 Hz mains | `--mains 50`, [see README](../README.md#make-it-yours) |
| Faint fixed specks in the dark | The sensor's pattern was not learned, or with lamps in view | See below |
| Frames are lost | USB 2 port or cable | `lsusb -t` must show `5000M` for the camera |
| Another program wants the same camera at the same time | Only one app can watch the virtual webcam | Use OBS or PipeWire to share it |

## Learning the sensor's pattern again

Every sensor has pixels that are a bit brighter or darker than others. The installer learns them once, in 20 seconds. It works best without any light:

```bash
systemctl --user stop brio-live
# put the camera face down on something dark
brio-live --learn-dark
systemctl --user start brio-live
```

The result is in `~/.local/share/brio-live`, one file for each camera.
