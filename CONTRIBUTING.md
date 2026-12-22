# Contributing

Reports from other cameras, graphics cards and systems are the most useful thing right now: this was developed on one of each.

**Reporting a result or a problem:** include the output of `./brio status`, `./brio test` and `journalctl --user -u brio-live -n 30`. Say which graphics card and which Linux you
use. Never attach firmware images or dumps: they contain Logitech's code. Remove the serial number if you do not want it public.

**Changing something:** [docs/development.md](docs/development.md) explains the layout, the tests and the safety rules. In short:

- `make test` must pass.
- A claim about picture quality needs numbers from `tools/simulate.py table`, before and after.
- Changes to the flasher need a test that fails without them.
- Keep the docs in step. `make test-tools` checks their links and commands.

**Porting to another camera:** do not flash this image to it. Start with reading, and prove the way back before the first write, the way
[docs/flashing.md](docs/flashing.md) describes.
