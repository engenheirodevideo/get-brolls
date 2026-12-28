"""`GB_TEST_WHEEL_DIST`: the wheel smoke test checks the files it received and builds no others.

Builds an sdist and a wheel once, hands the folder to `test_wheel_install.py` in a subprocess
and checks, through a `uv` that records its own calls, that no build happens: the complete
folder passes; a wheel without a required data file, an empty folder or a folder with an
extra file fail, even without `GB_REQUIRE_WHEEL_TESTS`.
"""

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

# The skill's personal folder goes to a temp dir: no test touches ~/.getbrolls.
import _isolation  # noqa: F401  (import effect: sets GB_HOME)  # pylint: disable=unused-import
from _paths import ROOT
from test_wheel_install import BUILD_PINS, BUILD_TIMEOUT, _export_tracked_tree, _tail, _unavailable

from getbrolls import __version__

REMOVED = "getbrolls/_data/docs/RULES.md"


def _without(source: Path, target: Path, member: str) -> None:
    """Copies the wheel without `member` (and without its line in RECORD): a valid wheel, but an incomplete one."""
    with zipfile.ZipFile(source) as original, zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as copy:
        for info in original.infolist():
            if info.filename == member:
                continue
            data = original.read(info)
            if info.filename.endswith(".dist-info/RECORD"):
                lines = data.decode("utf-8").splitlines(keepends=True)
                data = "".join(line for line in lines if not line.startswith(f"{member},")).encode("utf-8")
            copy.writestr(info, data)


@unittest.skipIf(os.name == "nt", "the uv that records the calls is an sh script")
class SuppliedDistTests(unittest.TestCase):
    tmp: Path
    good: Path
    uv_log: Path
    uv_bin: Path

    @classmethod
    def setUpClass(cls):
        uv = shutil.which("uv")
        if not uv:
            _unavailable("uv is not in PATH")
        cls.tmp = Path(tempfile.mkdtemp(prefix="gb-wheel-dist-"))
        try:
            source, cls.good = cls.tmp / "src", cls.tmp / "good"
            _export_tracked_tree(source)
            built = subprocess.run(
                [uv, "build", *BUILD_PINS, "-o", str(cls.good), str(source)],
                capture_output=True,
                text=True,
                encoding="utf-8",
                timeout=BUILD_TIMEOUT,
                check=False,
            )
            if built.returncode != 0:
                _unavailable(f"uv build failed (offline without hatchling?): {_tail(built)}")
            cls.uv_bin, cls.uv_log = cls.tmp / "bin", cls.tmp / "uv-calls.log"
            cls.uv_bin.mkdir()
            wrapper = cls.uv_bin / "uv"
            wrapper.write_text(f'#!/bin/sh\necho "$*" >> "{cls.uv_log}"\nexec "{uv}" "$@"\n', encoding="utf-8")
            wrapper.chmod(0o755)
        except BaseException:
            shutil.rmtree(cls.tmp, ignore_errors=True)
            raise

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def smoke(self, dist: Path, *, release=False) -> subprocess.CompletedProcess:
        """Runs `test_wheel_install.py` with the folder `dist`, without requiring the wheel tests."""
        self.uv_log.unlink(missing_ok=True)
        env = {key: value for key, value in os.environ.items() if key != "GB_REQUIRE_WHEEL_TESTS"}
        env["GB_TEST_WHEEL_DIST"] = str(dist)
        if release:
            env.update(GB_REQUIRE_WHEEL_TESTS="1", GB_RUNTIME_DIR=str(self.tmp / "missing-runtime"))
        env["PATH"] = f"{self.uv_bin}{os.pathsep}{env.get('PATH', '')}"
        return subprocess.run(
            [sys.executable, "-m", "unittest", "discover", "-v", "-s", "tests", "-p", "test_wheel_install.py"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            cwd=ROOT,
            env=env,
            timeout=BUILD_TIMEOUT,
            check=False,
        )

    def uv_calls(self) -> list[str]:
        return self.uv_log.read_text(encoding="utf-8").splitlines() if self.uv_log.exists() else []

    def copy_of_good(self, name: str) -> Path:
        target = self.tmp / name
        shutil.copytree(self.good, target)
        return target

    def test_complete_dist_passes_installing_the_supplied_wheel(self):
        dist = self.copy_of_good("complete")
        before = {path.name: path.read_bytes() for path in dist.iterdir()}
        done = self.smoke(dist)
        self.assertEqual(0, done.returncode, _tail(done))
        # Outside the release job, only the check of the real runtime is skipped; no wheel test passes without running.
        self.assertIn("OK (skipped=1)", done.stderr)
        self.assertRegex(
            done.stderr, r"test_release_wheel_finds_the_installed_runtime \([^)]*\)(\n[^\n]*)? \.\.\. skipped "
        )
        calls = self.uv_calls()
        self.assertFalse([call for call in calls if call.startswith("build")], calls)
        wheel = dist / f"getbrolls-{__version__}-py3-none-any.whl"
        installs = [call for call in calls if call.startswith("pip install")]
        self.assertTrue(installs)
        self.assertTrue(all(call.endswith(str(wheel)) for call in installs), installs)
        # The received files come out as they came in: they are what the workflow attests and uploads.
        self.assertEqual(before, {path.name: path.read_bytes() for path in dist.iterdir()})

    def test_release_refuses_a_missing_runtime_even_with_the_offline_ytdlp_pin(self):
        done = self.smoke(self.copy_of_good("missing-runtime-dist"), release=True)
        self.assertEqual(1, done.returncode, _tail(done))
        self.assertIn("FAIL: test_release_wheel_finds_the_installed_runtime", done.stderr)
        # The failure is the `doctor` of the wheel exiting with 4 (the runtime is missing), not just any error.
        self.assertIn("doctor exited with 4:", done.stderr)

    def test_wheel_missing_a_required_data_file_fails_without_building(self):
        dist = self.copy_of_good("incomplete")
        wheel = dist / f"getbrolls-{__version__}-py3-none-any.whl"
        complete = self.tmp / "complete.whl"
        wheel.rename(complete)
        _without(complete, wheel, REMOVED)
        done = self.smoke(dist)
        self.assertNotEqual(0, done.returncode, _tail(done))
        self.assertIn(REMOVED, done.stderr)
        self.assertFalse([call for call in self.uv_calls() if call.startswith("build")], self.uv_calls())

    def test_empty_or_unexpected_dist_fails_without_building(self):
        empty = self.tmp / "empty"
        empty.mkdir()
        extra = self.copy_of_good("extra")
        (extra / "getbrolls-0.0.1-py3-none-any.whl").write_bytes(b"old")
        for dist in (empty, extra, self.tmp / "missing"):
            with self.subTest(dist=dist.name):
                done = self.smoke(dist)
                self.assertNotEqual(0, done.returncode, _tail(done))
                self.assertIn("GB_TEST_WHEEL_DIST", done.stderr)
                self.assertNotIn("skipped", done.stderr)
                self.assertEqual([], self.uv_calls())


if __name__ == "__main__":
    unittest.main()
