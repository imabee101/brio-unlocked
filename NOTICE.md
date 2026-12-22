# Notice

This is an independent project. It is not made, approved or supported by Logitech. Logitech and Brio are trademarks of Logitech and are used here only to say
which camera this works with.

## No vendor code is included

The repository contains no Logitech firmware, in any form: no images, no dumps, no disassembly listings. It contains original code, the short byte sequences
(2 to 12 bytes each) needed to recognise the places that are patched, and facts learned by studying one camera.

A built image does contain Logitech's code. Build it for your own camera, and do not publish it. `.gitignore` keeps images out of the repository. `./brio fetch`
downloads the original from Logitech's own server and nowhere else.

## Risk

Changing firmware is at your own risk and probably ends the warranty. The process here is built so that a failure can be undone (see
[docs/flashing.md](docs/flashing.md)), and it was tested on one camera. That is not a guarantee.

## Privacy

Everything runs on your computer. Pictures are never stored or sent, except where you ask for a file with `--shot`. This firmware does not change how the
camera's own light works.
