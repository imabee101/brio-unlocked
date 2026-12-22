"""python3 -m unittest discover tests      The safety net tests also need the packages keystone-engine and unicorn."""
import contextlib
import io
import pathlib
import random
import struct
import sys
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "firmware"), str(ROOT / "tests")]
from brio import build, cli, image, lz  # noqa: E402
from brio.flash import confirm, flash, free_slot, running  # noqa: E402
from brio.image import CODE, CONTAINER, COPY1, COPY2, LOAD, NOTES, Refused  # noqa: E402
from fake_camera import FakeCamera, PowerCut, make_image  # noqa: E402


def quiet(*_):
    pass


def bootloader_accepts(memory, at):
    """The check the camera's bootloader makes before it starts a copy"""
    try:
        image.area(bytes(memory), at, "", quiet)
        return True
    except Refused:
        return False


class Packing(unittest.TestCase):
    def test_round_trip(self):
        r = random.Random(3)
        for size in (1, 2, 300, 5000):
            for data in (bytes(size), r.randbytes(size), bytes(r.choice(b"\0\0\0\1\xff") for _ in range(size)), b"abcabcabd" * (size // 9 + 1)):
                packed = lz.pack(data)
                self.assertEqual(lz.unpack(packed, len(data)), (data, len(packed)))


class Images(unittest.TestCase):
    def test_good_image(self):
        image.check(make_image(), quiet)

    def test_any_damage_is_refused(self):
        good = make_image()
        r = random.Random(1)
        for at in [0, 14, CONTAINER, CONTAINER + COPY1, CONTAINER + 0x1000] + [CONTAINER + COPY1 + CODE + r.randrange(0x10000) for _ in range(20)]:
            bad = bytearray(good)
            bad[at] ^= 4
            with self.assertRaises(Refused, msg=hex(at)):
                image.check(bytes(bad), quiet)

    def test_never_replaces_the_bootloader(self):
        bad = bytearray(make_image())
        bad[CONTAINER + 4] |= 2
        with self.assertRaises(Refused):
            image.check(bytes(bad), quiet)

    def test_build_refuses_other_input(self):
        with self.assertRaises(Refused):
            build.build(make_image(), 0, quiet)


class Flashing(unittest.TestCase):
    def test_flash(self):
        c, new = FakeCamera(), make_image(2)
        factory = bytes(c.flash[:COPY2])
        flash(c, new, say=quiet, sleep=quiet)
        self.assertEqual(c.flash[:COPY2], factory)
        self.assertTrue(bootloader_accepts(c.flash, COPY2))

    def test_dry_run_writes_nothing(self):
        c = FakeCamera()
        before = bytes(c.flash)
        flash(c, make_image(2), dry_run=True, say=quiet)
        self.assertEqual((bytes(c.flash), c.armed), (before, False))

    def test_wrong_bootloader_is_refused(self):
        c = FakeCamera()
        with self.assertRaises(Refused):
            flash(c, make_image(2, boot_seed=5), say=quiet, sleep=quiet)
        self.assertEqual(c.writes, 0)

    def test_broken_factory_copy_is_refused(self):
        c = FakeCamera()
        c.flash[COPY1 + CODE + 5] ^= 1
        with self.assertRaises(Refused):
            flash(c, make_image(2), say=quiet, sleep=quiet)
        self.assertEqual(c.writes, 0)

    def test_damage_in_flash_is_noticed(self):
        for at in (COPY2 + CODE + 77, 0x9000):
            with self.assertRaises(RuntimeError):
                flash(FakeCamera(flips=at), make_image(2), say=quiet, sleep=quiet)

    def test_reported_failure(self):
        with self.assertRaises(RuntimeError):
            flash(FakeCamera(fails=True), make_image(2), say=quiet, sleep=quiet)

    def test_power_cut_at_every_step(self):
        """Whenever the power goes, the camera has a firmware it can start"""
        new = make_image(2)
        c = FakeCamera()
        flash(c, new, say=quiet, sleep=quiet)
        started = 0
        for step in range(1, c.writes + 1):
            c = FakeCamera(power_cut_at=step)
            with self.assertRaises(PowerCut):
                flash(c, new, say=quiet, sleep=quiet)
            self.assertTrue(bootloader_accepts(c.flash, COPY1), step)
            started += bootloader_accepts(c.flash, COPY2)
        self.assertLessEqual(started, 1)  # copy 2 counts only once its header, written last, is complete


class Notes(unittest.TestCase):
    def test_slots(self):
        c = FakeCamera()
        self.assertEqual(free_slot(c), 0)
        c.program_note(NOTES, b"TRY1")
        c.program_note(NOTES + 4, b"GOOD")
        c.program_note(NOTES + 16, b"TRY1")
        self.assertEqual(free_slot(c), 2)

    def test_foreign_data_is_left_alone(self):
        c = FakeCamera()
        c.flash[NOTES + 100] = 0x55
        with self.assertRaises(Refused):
            free_slot(c)

    def test_only_the_notes_can_be_written(self):
        for at in (0, COPY1, COPY2, NOTES - 1, NOTES + 0x1000, NOTES + 62):
            with self.assertRaises(ValueError):
                FakeCamera().program_note(at, b"GOOD")

    def test_confirm(self):
        c = FakeCamera()
        self.assertEqual(running(c)[0], "empty")
        c.flash[COPY2 : COPY2 + 4] = struct.pack("<I", image.MAGIC)
        self.assertEqual(running(c)[0], "stock")
        with self.assertRaises(Refused):
            confirm(c, quiet)
        net = build.safety_net(7)
        at = COPY2 + CODE + build.NET_AT - LOAD
        c.flash[at : at + len(net)] = net
        self.assertEqual(running(c), ("unlocked", 7, False))
        with self.assertRaises(Refused):  # flashed, but the camera has not started it yet
            confirm(c, quiet)
        c.program_note(NOTES + 16 * 7, b"TRY1")
        confirm(c, quiet)
        self.assertEqual(running(c), ("unlocked", 7, True))


try:
    import keystone
    import unicorn
    import unicorn.arm_const as arm
except ImportError:
    keystone = None


@unittest.skipUnless(keystone, "needs keystone-engine and unicorn")
class SafetyNet(unittest.TestCase):
    """Runs the real machine code. The three flash routines of the bootloader are replaced by our own."""

    def test_source_matches(self):
        source = "\n".join(line.split("@")[0] for line in (ROOT / "firmware/safety-net.asm").read_text().splitlines())
        for slot in (0, 5, 255):
            text = source.replace("SLOT", hex(NOTES + 16 * slot))
            code = bytes(keystone.Ks(keystone.KS_ARCH_ARM, keystone.KS_MODE_ARM).asm(text, build.NET_AT)[0])
            self.assertEqual(code.hex(), build.safety_net(slot).hex())

    def start(self, flash, slot, cut_at=None):
        """One start of the camera: which firmware ends up in memory? Mimics the bootloader's choice of the copy, then runs the net"""
        copy = COPY2 if bootloader_accepts(flash, COPY2) else COPY1
        length = struct.unpack_from("<I", flash, copy + 0x14)[0]
        u = unicorn.Uc(unicorn.UC_ARCH_ARM, unicorn.UC_MODE_ARM)
        u.mem_map(0x100000, 0x50000)
        u.mem_map(LOAD, 0x200000)
        u.mem_write(LOAD, bytes(flash[copy + CODE : copy + CODE + length]))
        if copy == COPY1:
            return "factory"
        steps = 0
        reg = [arm.UC_ARM_REG_R0, arm.UC_ARM_REG_R1, arm.UC_ARM_REG_R2]
        saved = {r: 0x1111 * (i + 1) for i, r in enumerate((arm.UC_ARM_REG_R4, arm.UC_ARM_REG_R5, arm.UC_ARM_REG_R6))}

        def code(uc, address, _size, _user):
            nonlocal steps
            a, b, n = (uc.reg_read(r) for r in reg)
            if address == 0x10CAEC:
                uc.mem_write(b, bytes(flash[a : a + n]))
            elif address in (0x10CB5C, 0x10CBDC):
                steps += 1
                if address == 0x10CBDC:
                    flash[a : a + 4096] = b"\xff" * 4096
                else:
                    for i, v in enumerate(uc.mem_read(b, n)):
                        flash[a + i] &= v
                if steps == cut_at:
                    uc.emu_stop()
                    return
            else:
                return
            uc.reg_write(arm.UC_ARM_REG_PC, uc.reg_read(arm.UC_ARM_REG_LR))

        u.hook_add(unicorn.UC_HOOK_CODE, code, begin=0x108000, end=0x110000)
        u.reg_write(arm.UC_ARM_REG_SP, 0x104000)
        for r, v in saved.items():
            u.reg_write(r, v)
        u.emu_start(build.NET_AT, LOAD + 0x20, count=100000)
        if steps == cut_at and u.reg_read(arm.UC_ARM_REG_PC) != LOAD + 0x20:
            return "power cut"
        self.assertEqual(u.reg_read(arm.UC_ARM_REG_SP), 0x104000)
        self.assertEqual({r: u.reg_read(r) for r in saved}, saved)
        factory_length = struct.unpack_from("<I", flash, COPY1 + 0x14)[0]
        factory = bytes(flash[COPY1 + CODE : COPY1 + CODE + factory_length])
        return "factory" if u.mem_read(LOAD, factory_length) == factory else "new"

    def camera_with_build(self, slot):
        code = bytearray(random.Random(slot).randbytes(build.NET_AT - LOAD)) + build.safety_net(slot)
        from fake_camera import program_area

        c = FakeCamera()
        area = program_area(3, 0x70, bytes(code), LOAD)
        c.flash[COPY2 : COPY2 + len(area)] = area
        return c

    def test_unconfirmed_build_runs_once(self):
        c = self.camera_with_build(3)
        self.assertEqual([self.start(c.flash, 3) for _ in range(3)], ["new", "factory", "factory"])

    def test_confirmed_build_stays(self):
        c = self.camera_with_build(4)
        self.assertEqual(self.start(c.flash, 4), "new")
        confirm(c, quiet)
        self.assertEqual({self.start(c.flash, 4) for _ in range(5)}, {"new"})

    def test_power_cut_while_going_back(self):
        c = self.camera_with_build(5)
        self.start(c.flash, 5)
        self.assertEqual(self.start(c.flash, 5, cut_at=1), "power cut")
        self.assertEqual(self.start(c.flash, 5), "factory")

    def test_power_cut_at_first_start(self):
        c = self.camera_with_build(6)
        self.assertEqual(self.start(c.flash, 6, cut_at=1), "power cut")
        self.assertEqual(self.start(c.flash, 6), "factory")


class CommandLine(unittest.TestCase):
    def run_cli(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(cli, "to_ourselves", side_effect=AssertionError("touched the camera")):
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = cli.main(list(args))
        return code, out.getvalue(), err.getvalue()

    def test_help_never_does_anything(self):
        for args in (["help"], ["-h"], *([c, "--help"] for c in ("install", "flash", "backup", "fetch", "restore"))):
            code, out, _ = self.run_cli(*args)
            self.assertEqual(code, 0, args)
            self.assertIn("./brio COMMAND", out)

    def test_mistyped_dry_run_does_not_flash(self):
        code, _, err = self.run_cli("flash", __file__, "--dryrun")
        self.assertEqual(code, 1)
        self.assertIn("--dryrun", err)

    def test_missing_file_and_unknown_command(self):
        code, _, err = self.run_cli("install", "no-such-file.bin")
        self.assertEqual(code, 1)
        self.assertIn("no-such-file.bin", err)
        self.assertEqual(self.run_cli("instal")[0], 2)


def usb_description(firmware, speed):
    u, r = unicorn, arm
    program = firmware[image.CONTAINER + COPY1 + CODE :][:0x70000]
    state, out = 0x10401C0, {0: 0x10582BA, 1: 0x1057702, 2: 0x1058896}[speed]
    m = u.Uc(u.UC_ARCH_ARM, u.UC_MODE_ARM)
    for at, size in ((0, 0x10000), (0x100000, 0x100000), (LOAD, 0x200000), (0x2000000, 0x10000), (0x3000000, 0x1000)):
        m.mem_map(at, size)
    m.mem_write(LOAD, program)
    m.mem_write(0x104000, program[0x45020:0x6C020])  # the part that runs from fast memory
    m.mem_write(state, bytes([speed, 0, 1]))
    m.mem_write(state + 0xE, bytes([0, 0xB4, 2]))  # what the patched start-up leaves here: no microphone

    def back(m):
        m.reg_write(r.UC_ARM_REG_PC, m.reg_read(r.UC_ARM_REG_LR))

    def copy(m, *_):
        to, start, n = (m.reg_read(r.UC_ARM_REG_R0 + i) for i in range(3))
        m.mem_write(to, bytes(m.mem_read(start, n)))
        back(m)

    m.hook_add(u.UC_HOOK_CODE, lambda m, *_: back(m), begin=0x100412A, end=0x100412A)  # debug messages
    m.hook_add(u.UC_HOOK_CODE, copy, begin=0x3340, end=0x3340)  # copy routine in the chip's own memory

    def call(function, argument):
        for register, value in ((r.UC_ARM_REG_R0, argument), (r.UC_ARM_REG_SP, 0x2008000), (r.UC_ARM_REG_LR, 0x3000001)):
            m.reg_write(register, value)
        m.emu_start(function | 1, 0x3000000, count=5_000_000)

    call(0x1009468, min(speed, 1))
    length = struct.unpack("<H", m.mem_read(state + 0x26, 2))[0]
    call(0x1009B44, length)
    return bytes(m.mem_read(out, length))


@unittest.skipUnless((ROOT / "stock.bin").exists(), "needs stock.bin (./brio fetch)")
class RealBuild(unittest.TestCase):
    def test_known_result(self):
        import hashlib

        known = dict(reversed(line.split()) for line in (ROOT / "firmware/build.sha256").read_text().splitlines())
        out = build.build((ROOT / "stock.bin").read_bytes(), 0, quiet)
        image.check(out, quiet)
        self.assertEqual(hashlib.sha256(out).hexdigest(), known["slot-0"])
        out = build.build((ROOT / "stock.bin").read_bytes(), 0, quiet, only_raw=True)
        image.check(out, quiet)
        self.assertEqual(hashlib.sha256(out).hexdigest(), known["only-raw-slot-0"])

    @unittest.skipUnless(keystone, "needs keystone-engine and unicorn")
    def test_usb_description(self):
        """Runs the firmware's own code that puts the USB description together, at all three USB speeds"""
        stock = (ROOT / "stock.bin").read_bytes()
        for speed in (0, 1, 2):
            d = usb_description(build.build(stock, 0, quiet, only_raw=True), speed)
            pieces, interfaces, formats = [], set(), []
            while d:
                pieces.append(d[: d[0]])
                d = d[d[0] :]
            for p in pieces:
                if p[1] == 4:
                    interfaces.add((p[2], p[5], p[6]))
                    video = p[6] == 2
                elif p[1] == 0x24 and p[2] in (4, 6, 16) and video:
                    formats.append((p[4], p[5:9]))
                elif p[1] == 0x24 and p[2] in (5, 7, 17) and video and speed:
                    self.assertEqual(struct.unpack_from("<2H", p, 5), (1920, 1080))
            self.assertEqual(sum(map(len, pieces)), struct.unpack_from("<H", pieces[0], 2)[0])
            self.assertEqual(pieces[0][4], 2)
            self.assertEqual(interfaces, {(0, 14, 1), (1, 14, 2)})
            self.assertEqual(formats, [(1, b"GR16")])
            # the camera's own controls are how it is run, updated and restored: units 6, 9 and 11 must stay
            units = {p[3] for p in pieces if p[1:3] == b"\x24\x06"}
            self.assertLessEqual({6, 9, 11}, units)


if __name__ == "__main__":
    unittest.main()
