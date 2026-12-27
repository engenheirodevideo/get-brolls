"""The `requirements.txt` `setup` installs with `--require-hashes --only-binary :all:`: form, source and coverage."""

import re
import unittest

import _isolation  # noqa: F401  (import effect: sets GB_HOME)  # pylint: disable=unused-import
from _paths import ROOT


class HashedRequirementsTests(unittest.TestCase):
    """The `requirements.txt` that `setup` installs: each line with an exact version and hashes."""

    # Packages with a compiled extension: a lock file made on one machine would list only the wheel of that machine.
    COMPILED = ("brotli", "charset-normalizer", "pycryptodomex", "websockets")
    RUNTIME = (
        "yt-dlp",
        "yt-dlp-ejs",
        "brotli",
        "certifi",
        "charset-normalizer",
        "idna",
        "mutagen",
        "pycryptodomex",
        "requests",
        "urllib3",
        "websockets",
    )
    LINE = re.compile(
        r"([A-Za-z0-9_.\-]+)==([A-Za-z0-9_.!+]+)(?: ; ([^\s].*?))?\s+((?:--hash=sha256:[0-9a-f]{64}\s*)+)"
    )

    @classmethod
    def logical_lines(cls):
        """The requirement lines of the file, with the continuations (`\\`) joined and the comments left out."""
        text = (ROOT / "requirements.txt").read_text(encoding="utf-8").replace("\r\n", "\n")
        lines = [line for line in text.replace("\\\n", " ").splitlines() if line.strip()]
        return [line for line in lines if not line.lstrip().startswith("#")]

    @classmethod
    def entries(cls):
        """`{name: (version, marker, [hashes])}`; a line that is not in the pinned-with-hashes format fails the test."""
        found: dict[str, tuple[str, str, list[str]]] = {}
        for line in cls.logical_lines():
            match = cls.LINE.fullmatch(line.strip())
            assert match, f"line not in the pinned-with-hashes format: {line[:80]}"
            hashes = re.findall(r"[0-9a-f]{64}", match.group(4))
            found[match.group(1).lower()] = (match.group(2), match.group(3) or "", hashes)
        return found

    def test_every_requirement_is_pinned_and_carries_hashes(self):
        entries = self.entries()
        self.assertEqual(len(self.logical_lines()), len(entries))
        for name, (version, _marker, hashes) in entries.items():
            self.assertTrue(version, name)
            self.assertTrue(hashes, f"{name} without a hash: pip refuses the whole file with --require-hashes")
            self.assertEqual(len(hashes), len(set(hashes)), f"{name} repeats a hash")

    def test_the_file_holds_no_option_that_widens_the_install(self):
        for line in self.logical_lines():
            self.assertFalse(line.lstrip().startswith("-"), f"option in the file: {line[:60]}")
            self.assertNotIn("://", line)
            self.assertNotIn(" @ ", line, "a pin by URL or VCS stays out")

    def test_the_runtime_set_is_all_there(self):
        entries = self.entries()
        for name in self.RUNTIME:
            self.assertIn(name, entries)

    def test_requirements_in_is_the_source_of_the_top_level_pins(self):
        # `requirements.in` is what the command in the header compiles: its pins are those of the file with hashes.
        text = (ROOT / "requirements.in").read_text(encoding="utf-8")
        pins = {}
        for line in text.splitlines():
            if line.strip() and not line.startswith("#"):
                match = re.fullmatch(r"([A-Za-z0-9_.\-]+)(?:\[[a-z,]+\])?==([A-Za-z0-9_.!+]+)", line.strip())
                assert match, f"line not in the exact pin format: {line}"
                pins[match.group(1).lower()] = match.group(2)
        entries = self.entries()
        self.assertEqual(set(self.RUNTIME), set(pins))
        for name, version in pins.items():
            self.assertEqual(version, entries[name][0], name)
        header = (ROOT / "requirements.txt").read_text(encoding="utf-8")
        self.assertIn(
            "uv pip compile --universal --generate-hashes --python-version 3.11 requirements.in -o requirements.txt",
            header,
        )
        self.assertIn("--only-binary :all:", header)
        # The steps in CONTRIBUTING keep the header written by hand, which `uv` drops when it regenerates the file.
        contributing = (ROOT / "CONTRIBUTING.md").read_text(encoding="utf-8")
        self.assertIn(
            "uv pip compile --universal --generate-hashes --python-version 3.11 requirements.in", contributing
        )
        self.assertIn("header.tmp", contributing)

    def test_compiled_packages_list_the_wheels_of_every_platform(self):
        entries = self.entries()
        for name in self.COMPILED:
            self.assertGreaterEqual(len(entries[name][2]), 10, f"{name}: too few wheels for Linux, macOS and Windows")

    def test_only_pypy_dependencies_carry_a_marker(self):
        markers = {name: marker for name, (_version, marker, _hashes) in self.entries().items() if marker}
        self.assertEqual({"brotlicffi", "cffi", "pycparser"}, set(markers))
        for marker in markers.values():
            self.assertIn("implementation_name", marker)


if __name__ == "__main__":
    unittest.main()
