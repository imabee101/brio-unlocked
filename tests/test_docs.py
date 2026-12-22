"""Docs go stale quietly. Check every local link, and every command, make target and engine option they mention."""
import pathlib
import re
import subprocess
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
FILES = [*ROOT.glob("*.md"), *ROOT.glob("docs/*.md")]


def anchors(path):
    heads = re.findall(r"^#+ (.+)$", path.read_text(), re.M)
    return {re.sub(r"[^\w\- ]", "", h.lower()).replace(" ", "-") for h in heads}


class Docs(unittest.TestCase):
    def test_links(self):
        for file in FILES:
            for target in re.findall(r"\]\(([^)\s]+)\)", file.read_text()):
                if re.match(r"[a-z]+:", target):
                    continue
                path, _, anchor = target.partition("#")
                full = (file.parent / path).resolve() if path else file
                with self.subTest(file=file.name, link=target):
                    self.assertTrue(full.exists(), "no such file")
                    if anchor:
                        self.assertIn(anchor, anchors(full))

    def test_commands_exist(self):
        help_text = subprocess.run([ROOT / "brio", "help"], capture_output=True, text=True, check=True).stdout
        commands = set(re.findall(r"^  ([a-z]+) ", help_text, re.M))
        targets = set(re.findall(r"^([a-z-]+):", (ROOT / "Makefile").read_text(), re.M))
        engine = (ROOT / "engine/src/main.rs").read_text()
        for file in FILES:
            code = "\n".join(re.findall(r"```.*?```|`[^`\n]+`", file.read_text(), re.S))
            for command in re.findall(r"\./brio ([a-z]+)", code):
                self.assertIn(command, commands, file.name)
            for target in re.findall(r"(?:^|`|&& )make ([a-z-]+)", code, re.M):
                self.assertIn(target, targets, file.name)
            for option in re.findall(r"brio-live (--[a-z-]+)", code) + re.findall(r"`(--[a-z-]+)", code):
                self.assertTrue(option in help_text or f'"{option}"' in engine, f"{file.name}: nothing knows {option}")

    def test_nothing_personal_or_foreign(self):
        listed = subprocess.run(["git", "ls-files", "-co", "--exclude-standard"], cwd=ROOT, capture_output=True, text=True, check=True).stdout.split("\n")
        for name in filter(None, listed):
            data = (ROOT / name).read_bytes()
            self.assertLess(len(data), 1_000_000, name)
            self.assertNotIn(b"AIT842SF" + bytes(1), data, name)
            for pattern in (rb"/home/[a-z]+/", rb"192\.168\.\d+\.\d+"):
                self.assertIsNone(re.search(pattern, data), f"{name}: {pattern}")


if __name__ == "__main__":
    unittest.main()
