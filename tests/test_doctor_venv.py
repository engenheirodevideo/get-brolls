"""The doctor checks the `.venv` that the runtime uses against the pinned versions (F01 of the 2.5.1 QA)."""

import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import _isolation  # noqa: F401  (import effect: sets GB_HOME)  # pylint: disable=unused-import
from _paths import CLI_ARGV, ROOT, WHEEL_MODE, pinned_version

from getbrolls import _paths as gb_paths
from getbrolls import cli, runtime_parts, venv_check, venv_state
from getbrolls.config import PATH_KEYS
from getbrolls.errors import DataRootError

# The `requirements.txt` of 2.5.0: the venv of someone who updated the code without running the installer again.
PINS_2_5_0 = {
    "yt-dlp": "2026.8.19",
    "yt-dlp-ejs": "0.8.0",
    "brotli": "1.2.0",
    "certifi": "2026.7.22",
    "charset-normalizer": "3.5.1",
    "idna": "3.19",
    "mutagen": "1.48.1",
    "pycryptodomex": "3.23.0",
    "requests": "2.34.2",
    "urllib3": "2.8.0",
    "websockets": "17.1",
    "pip": "24.0",
}


def make_venv(folder, versions, ytdlp=True):
    """Real venv without pip, with a minimal `.dist-info` per package: what its `importlib.metadata` sees."""
    base = Path(folder).resolve() / ".venv"
    subprocess.run([sys.executable, "-m", "venv", "--without-pip", str(base)], check=True, timeout=120)
    python = venv_check.venv_python(base)
    assert python is not None
    purelib = subprocess.run(
        [str(python), "-I", "-c", "import sysconfig; print(sysconfig.get_path('purelib'))"],
        capture_output=True,
        text=True,
        check=True,
        timeout=60,
    ).stdout.strip()
    for name, version in versions.items():
        dist = Path(purelib) / f"{name.replace('-', '_')}-{version}.dist-info"
        dist.mkdir(parents=True)
        (dist / "METADATA").write_text(f"Metadata-Version: 2.1\nName: {name}\nVersion: {version}\n", encoding="utf-8")
    if ytdlp:
        scripts = base / ("Scripts" if os.name == "nt" else "bin")
        stub = scripts / "yt-dlp"
        stub.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        stub.chmod(stub.stat().st_mode | stat.S_IXUSR)
    return base


class VenvReportTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.pins = venv_check.pinned_versions(ROOT)

    def test_the_pins_come_from_both_requirements_files(self):
        self.assertEqual(pinned_version("certifi"), self.pins["certifi"])
        self.assertEqual(pinned_version("pip"), self.pins["pip"])
        for pypy_only in ("brotlicffi", "cffi", "pycparser"):
            self.assertNotIn(pypy_only, self.pins, "a PyPy-only dependency is not required on CPython")

    def test_a_venv_that_matches_the_pins_is_ok(self):
        base = make_venv(self.tmp, self.pins)
        report = venv_check.venv_report(base, ROOT)
        self.assertEqual("ok", report["status"], report)
        self.assertEqual([], report["differences"])
        self.assertEqual([], venv_check.missing_entries(report, "INSTALLER"))

    def test_a_2_5_0_venv_is_stale_and_names_the_emsign_root(self):
        base = make_venv(self.tmp, PINS_2_5_0)
        report = venv_check.venv_report(base, ROOT)
        self.assertEqual("stale", report["status"])
        self.assertIn(f"certifi 2026.7.22 (pinned {pinned_version('certifi')})", report["differences"])
        self.assertIn(f"pip 24.0 (pinned {pinned_version('pip')})", report["differences"])
        [entry] = venv_check.missing_entries(report, "INSTALLER")
        self.assertEqual("venv", entry["item"])
        self.assertEqual("INSTALLER", entry["fix"])
        self.assertIn("emSign ECC Root CA - G3", entry["note"])
        self.assertIn("GHSA-6q48-6c7w-9gw2", entry["note"])

    def test_versions_compare_without_leading_zeros(self):
        # certifi publishes `2026.07.22` in __version__ and `2026.7.22` in METADATA: it is the same version.
        padded = ".".join(part.zfill(3) for part in pinned_version("certifi").split("."))
        self.assertNotEqual(pinned_version("certifi"), padded)
        base = make_venv(self.tmp, {**self.pins, "certifi": padded})
        self.assertEqual("ok", venv_check.venv_report(base, ROOT)["status"])

    def test_a_half_built_venv_lists_what_is_absent(self):
        base = make_venv(self.tmp, {"pip": self.pins["pip"]}, ytdlp=False)
        report = venv_check.venv_report(base, ROOT)
        self.assertEqual("stale", report["status"])
        self.assertIn(f"certifi missing (pinned {pinned_version('certifi')})", report["differences"])
        self.assertIn(f"yt-dlp missing (pinned {pinned_version('yt-dlp')})", report["differences"])

    def test_no_venv_at_all_is_reported_but_left_to_the_ytdlp_entry(self):
        # With no venv at all, yt-dlp comes from the PATH (which is valid) or is missing, and then the `yt-dlp` item
        # already carries the fix.
        report = venv_check.venv_report(self.tmp / ".venv", ROOT)
        self.assertEqual("absent", report["status"])
        self.assertEqual([], venv_check.missing_entries(report, "INSTALLER"))

    @unittest.skipIf(os.name == "nt", "shell stub")
    def test_a_venv_whose_python_no_longer_runs_is_broken(self):
        # For example: the Homebrew Python was updated and the venv link points to an interpreter that is gone.
        base = self.tmp / ".venv"
        (base / "bin").mkdir(parents=True)
        python = base / "bin" / "python"
        python.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
        python.chmod(0o755)
        report = venv_check.venv_report(base, ROOT)
        self.assertEqual("broken", report["status"])
        [entry] = venv_check.missing_entries(report, "INSTALLER")
        self.assertIn("does not run", entry["note"])

    def test_two_versions_of_one_package_are_stale_whatever_the_listing_order(self):
        # Two `.dist-info` of certifi: which one `import` finds depends on the disk order; the doctor does not guess.
        base = make_venv(self.tmp, self.pins)
        purelib = next(base.glob("lib/python*/site-packages")) if os.name != "nt" else base / "Lib" / "site-packages"
        old = purelib / "certifi-2026.7.22.dist-info"
        old.mkdir()
        (old / "METADATA").write_text("Metadata-Version: 2.1\nName: certifi\nVersion: 2026.7.22\n", encoding="utf-8")
        report = venv_check.venv_report(base, ROOT)
        self.assertEqual("stale", report["status"])
        self.assertIn(f"certifi duplicated ({pinned_version('certifi')}, 2026.7.22)", report["differences"])
        self.assertTrue(report["certifi_distrusted_root"])

    @unittest.skipIf(os.name == "nt", "symlink")
    def test_a_dangling_python_symlink_is_broken_not_absent(self):
        # The Homebrew case: the venv points to a Python that the upgrade removed.
        base = self.tmp / ".venv"
        (base / "bin").mkdir(parents=True)
        (base / "bin" / "python").symlink_to(self.tmp / "python-that-vanished")
        report = venv_check.venv_report(base, ROOT)
        self.assertEqual("broken", report["status"])

    @unittest.skipIf(os.name == "nt", "shell stub")
    def test_a_python_that_prints_something_else_is_broken(self):
        base = self.tmp / ".venv"
        (base / "bin").mkdir(parents=True)
        python = base / "bin" / "python"
        python.write_text("#!/bin/sh\necho '[1, 2]'\necho detail >&2\n", encoding="utf-8")
        python.chmod(0o755)
        report = venv_check.venv_report(base, ROOT)
        self.assertEqual("broken", report["status"])

    def test_an_invalid_ytdlp_pin_skips_the_venv_instead_of_raising(self):
        with mock.patch.dict(os.environ, {"GB_YTDLP_PATH": str(self.tmp / "gb-missing-yt-dlp")}):
            report = venv_check.venv_report()
        self.assertEqual("skipped", report["status"])


class DoctorVenvTests(unittest.TestCase):
    """The real `doctor`, through the CLI: the runtime venv (or the GB_VENV_PATH one) against the pins."""

    def doctor(self, tmp, venv, path_ytdlp=True, argv=CLI_ARGV, **extra):
        empty = Path(tmp) / "empty.env"
        empty.write_text("", encoding="utf-8")
        decoy = Path(tmp) / "path-bin"
        decoy.mkdir(exist_ok=True)
        if path_ytdlp:
            # A yt-dlp outside the venv, on the PATH (pipx/uv/brew): the runtime ignores it when the venv has its own.
            stub = decoy / "yt-dlp"
            stub.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            stub.chmod(0o755)
        env = {k: v for k, v in os.environ.items() if k not in PATH_KEYS}
        env.update(PATH=str(decoy) + os.pathsep + env.get("PATH", ""))
        env.pop("GB_VENV_PATH", None)
        env.pop("GB_RUNTIME_DIR", None)
        # A personal folder for this test only: its shared runtime starts empty.
        env["GB_HOME"] = str(Path(tmp).resolve() / "gbhome")
        if venv is not None:
            env["GB_VENV_PATH"] = str(venv)
        env.update(extra)
        done = subprocess.run(
            [*argv, "--env-file", str(empty), "doctor"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            env=env,
            timeout=120,
            check=False,
        )
        payload = json.loads(done.stdout)
        # `doctor` exits with 4 when a required item is missing (`summary.missing`), and with 0 when nothing is missing.
        self.assertEqual(4 if payload["summary"]["missing"] else 0, done.returncode, done.stderr)
        return payload, decoy

    def test_code_of_2_5_1_on_a_venv_of_2_5_0_is_flagged(self):
        with tempfile.TemporaryDirectory() as tmp:
            venv = make_venv(tmp, PINS_2_5_0)
            payload, _decoy = self.doctor(tmp, venv)
            entries = [e for e in payload["summary"]["missing"] if e["item"] == "venv"]
            self.assertEqual(1, len(entries), payload["summary"])
            self.assertIn(f"certifi 2026.7.22 (pinned {pinned_version('certifi')})", entries[0]["note"])
            # The venv is the GB_VENV_PATH one: `setup` does not touch it, so the fix says what to do with it.
            self.assertIn("GB_VENV_PATH", entries[0]["fix"])
            self.assertIn("setup", entries[0]["fix"])
            self.assertEqual(entries[0]["fix"], payload["summary"]["do"])
            self.assertEqual("stale", payload["venv"]["status"])
            self.assertEqual("GB_VENV_PATH", payload["venv"]["source"])
            self.assertNotIn("venv", payload["summary"]["ok"])
            self.assertFalse(payload["ready"])

    def test_a_stale_managed_runtime_is_flagged_with_the_setup_fix(self):
        # The managed venv in $GB_HOME/runtime/<sha>/ is ready (`ready` marker) but has old versions.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve() / "gbhome" / "runtime" / str(gb_paths.part_sha("venv"))
            venv = make_venv(root, PINS_2_5_0)
            runtime_parts.write_marker("venv", root, "ready")
            payload, _decoy = self.doctor(tmp, None)
            self.assertEqual(str(venv), payload["venv"]["path"])
            self.assertEqual("gb_home", payload["venv"]["source"])
            self.assertEqual("stale", payload["venv"]["status"])
            [entry] = [e for e in payload["summary"]["missing"] if e["item"] == "venv"]
            self.assertIn(f"certifi 2026.7.22 (pinned {pinned_version('certifi')})", entry["note"])
            # The fix is the installer of this installation: the script of the system in the checkout, `setup` in the
            # package.
            script = "install.ps1" if os.name == "nt" else "install.sh"
            installer = "getbrolls setup" if WHEEL_MODE else str(ROOT / "scripts" / script)
            self.assertIn(installer, entry["fix"])
            self.assertIn(installer, payload["summary"]["do"])
            if WHEEL_MODE:
                self.assertNotIn("install.sh", entry["fix"], "the installed package does not have the checkout scripts")

    def test_doctor_and_setup_agree_after_setup_upgrade_ytdlp(self):
        # `setup --upgrade ytdlp` takes yt-dlp (and the EJS) past the pins and writes that in the marker; `doctor`
        # accepts that change, and the next `setup` sees the venv ready: neither of them sends you to the other.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve() / "gbhome" / "runtime" / str(gb_paths.part_sha("venv"))
            pins = venv_check.pinned_versions(ROOT)
            venv = make_venv(root, {**pins, "yt-dlp": "2026.12.1", "yt-dlp-ejs": "9.9.9"})
            purelib = (
                next(venv.glob("lib/python*/site-packages")) if os.name != "nt" else venv / "Lib" / "site-packages"
            )
            (purelib / "yt_dlp.py").write_text("", encoding="utf-8")
            # What `_upgrade` writes: the version that `yt-dlp --version` answered, with leading zeros.
            versions = {"yt-dlp": "2026.12.01", "yt-dlp-ejs": "9.9.9", "at": "now"}
            runtime_parts.write_marker("venv", root, "ready", {"upgraded": versions})
            payload, _decoy = self.doctor(tmp, None)
            self.assertEqual("ok", payload["venv"]["status"], payload["venv"])
            self.assertNotIn("venv", {e["item"] for e in payload["summary"]["missing"]})
            # `setup` sees the part ready and answers "already" without redoing anything.
            self.assertEqual("ready", venv_state._part_state("venv", root))  # pylint: disable=protected-access
            # A recorded EJS that differs from the installed one is still a difference.
            runtime_parts.write_marker("venv", root, "ready", {"upgraded": {**versions, "yt-dlp-ejs": "0.9.0"}})
            report = venv_check.venv_report(venv, ROOT)
            self.assertEqual("stale", report["status"])
            self.assertEqual(["yt-dlp-ejs 9.9.9 (pinned 0.9.0)"], report["differences"])
            self.assertEqual("owned", venv_state._part_state("venv", root))  # pylint: disable=protected-access
            # Marker of 2.6.2, with yt-dlp only: when the installed yt-dlp is the recorded one, the installed EJS is
            # valid.
            runtime_parts.write_marker("venv", root, "ready", {"upgraded": {"yt-dlp": "2026.12.01", "at": "now"}})
            self.assertEqual("ok", venv_check.venv_report(venv, ROOT)["status"])
            payload, _decoy = self.doctor(tmp, None)
            self.assertEqual("ok", payload["venv"]["status"], payload["venv"])
            self.assertNotIn("venv", {e["item"] for e in payload["summary"]["missing"]})
            self.assertEqual("ready", venv_state._part_state("venv", root))  # pylint: disable=protected-access
            # A change that the marker did not record is still a difference.
            runtime_parts.write_marker("venv", root, "ready", {"upgraded": {"yt-dlp": "2026.11.30", "at": "now"}})
            report = venv_check.venv_report(venv, ROOT)
            self.assertEqual("stale", report["status"])
            self.assertIn("yt-dlp 2026.12.1 (pinned 2026.11.30)", report["differences"])
            # Without the recorded yt-dlp installed, the old marker does not cover the EJS: back to the original pin.
            self.assertIn(f"yt-dlp-ejs 9.9.9 (pinned {pinned_version('yt-dlp-ejs')})", report["differences"])

    def test_an_upgrade_recorded_for_other_pins_does_not_hide_a_stale_venv(self):
        # The pins changed after `setup --upgrade ytdlp`: the marker belongs to another `requirements.txt` and `setup`
        # builds the venv again. `doctor` applies the same conditions as `setup` and also reports it as stale.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve() / "gbhome" / "runtime" / str(gb_paths.part_sha("venv"))
            pins = venv_check.pinned_versions(ROOT)
            venv = make_venv(root, {**pins, "yt-dlp": "2026.12.1", "yt-dlp-ejs": "9.9.9"})
            purelib = (
                next(venv.glob("lib/python*/site-packages")) if os.name != "nt" else venv / "Lib" / "site-packages"
            )
            (purelib / "yt_dlp.py").write_text("", encoding="utf-8")
            upgraded = {"upgraded": {"yt-dlp": "2026.12.01", "at": "now"}}
            runtime_parts.write_marker("venv", root, "ready", {**upgraded, "sha": "0" * 64})
            report = venv_check.venv_report(venv, ROOT)
            self.assertEqual("stale", report["status"], report)
            self.assertIn(f"yt-dlp 2026.12.1 (pinned {pinned_version('yt-dlp')})", report["differences"])
            self.assertNotEqual("ready", venv_state._part_state("venv", root))  # pylint: disable=protected-access
            # Marker of the current version, but not `ready` (the change did not finish): neither of them accepts it.
            runtime_parts.write_marker("venv", root, "upgrading", upgraded)
            self.assertEqual("stale", venv_check.venv_report(venv, ROOT)["status"])
            self.assertNotEqual("ready", venv_state._part_state("venv", root))  # pylint: disable=protected-access

    @unittest.skipIf(os.name == "nt", "shell stub on the PATH")
    def test_resolved_ytdlp_is_the_one_the_runtime_uses(self):
        with tempfile.TemporaryDirectory() as tmp:
            venv = make_venv(tmp, venv_check.pinned_versions(ROOT))
            payload, decoy = self.doctor(tmp, venv)
            self.assertEqual(str((venv / "bin" / "yt-dlp").resolve()), payload["resolved"]["yt-dlp"])
            self.assertNotEqual(str((decoy / "yt-dlp").resolve()), payload["resolved"]["yt-dlp"])

    def test_a_matching_venv_adds_nothing_to_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            venv = make_venv(tmp, venv_check.pinned_versions(ROOT))
            payload, _decoy = self.doctor(tmp, venv)
            self.assertEqual("ok", payload["venv"]["status"])
            self.assertNotIn("venv", {e["item"] for e in payload["summary"]["missing"]})
            self.assertIn("venv", payload["summary"]["ok"])

    @unittest.skipIf(os.name == "nt", "shell stub on the PATH")
    @unittest.skipIf(WHEEL_MODE, "the old `.venv` belongs to a checkout")
    def test_a_checkout_venv_without_ytdlp_falls_back_to_path_and_is_still_flagged(self):
        # Without a shared runtime ready, the old `.venv` of the checkout is used; when it is half built, the
        # runtime falls back to the yt-dlp on the PATH (with another certifi). A copy of the skill in a temporary root.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve() / "skill"
            shutil.copytree(ROOT / "scripts", root / "scripts", ignore=shutil.ignore_patterns("__pycache__"))
            for name in ("requirements.txt", "requirements-bootstrap.txt", "docs/RULES.md", "assets/brand-logo.png"):
                (root / name).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy(ROOT / name, root / name)
            venv = make_venv(root, {"pip": pinned_version("pip")}, ytdlp=False)
            payload, decoy = self.doctor(tmp, None, argv=(sys.executable, str(root / "scripts" / "gb.py")))
            self.assertEqual(str((decoy / "yt-dlp").resolve()), payload["resolved"]["yt-dlp"])
            self.assertEqual(str(venv), payload["venv"]["path"])
            self.assertEqual("checkout", payload["venv"]["source"])
            self.assertIn("venv", {e["item"] for e in payload["summary"]["missing"]})

    def test_an_invalid_ytdlp_pin_is_a_missing_entry_not_a_crash(self):
        # Regression: since 2.5.1 an invalid yt-dlp pin is an item of `missing`.
        with tempfile.TemporaryDirectory() as tmp:
            missing = str(Path(tmp).resolve() / "gb-missing-yt-dlp")
            payload, _decoy = self.doctor(tmp, None, GB_YTDLP_PATH=missing)
            self.assertIn("GB_YTDLP_PATH", {e["item"] for e in payload["summary"]["missing"]})
            # With no venv in use, `doctor` does not get the `venv` block (the 2.5 golden run pins yt-dlp and
            # stays the same).
            self.assertNotIn("venv", payload)
            self.assertNotIn("venv", {e["item"] for e in payload["summary"]["missing"]})

    def test_doctor_without_the_install_data_still_answers_with_an_explicit_venv(self):
        with tempfile.TemporaryDirectory() as tmp:
            venv = make_venv(tmp, PINS_2_5_0)
            env = {k: v for k, v in os.environ.items() if k not in PATH_KEYS}
            env.update(GB_VENV_PATH=str(venv), GB_HOME=str(Path(tmp).resolve() / "gbhome"))
            with (
                mock.patch.dict(os.environ, env, clear=True),
                mock.patch.object(gb_paths, "data_root", side_effect=DataRootError("no data")),
                mock.patch.object(gb_paths, "data_inventory", return_value=(["docs/RULES.md"], [])),
            ):
                result = cli.main(["doctor"])
            self.assertIs(False, result["ready"])
            self.assertEqual(4, cli.result_exit("doctor", result))
            self.assertIn("installation data", {e["item"] for e in result["summary"]["missing"]})
            self.assertNotIn("venv", {e["item"] for e in result["summary"]["missing"]})
            self.assertEqual("skipped", result["venv"]["status"])
            self.assertEqual("install_data_missing", result["venv"]["reason"])
            self.assertEqual(str(venv), result["venv"]["path"])


if __name__ == "__main__":
    unittest.main()
