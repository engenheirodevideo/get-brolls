"""One answer to "which tool runs": `setup --where`, `setup --check`, `doctor`, the launchers and the installer."""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

import _isolation  # noqa: F401  (import effect: sets GB_HOME)  # pylint: disable=unused-import
from _paths import ROOT
from test_launchers import POSIX_BASH, RUNTIME_SH, LauncherCase, executable

from getbrolls import _paths, effects

CLI = "node_modules/.bin/playwright-cli"


@unittest.skipUnless(POSIX_BASH, "shell stubs on the PATH")
class ToolInUseTests(LauncherCase):
    """The machine has a yt-dlp and a Playwright CLI on the PATH; each test adds what competes with them."""

    def setUp(self):
        super().setUp()
        self.bin = self.tmp / "bin"
        self.ytdlp = executable(self.bin / "yt-dlp", '#!/bin/sh\necho "path-ytdlp $*"\n')
        self.playwright = executable(self.bin / "playwright-cli", '#!/bin/sh\necho "path-pw $*"\n')

    def path_env(self, **extra):
        environ = self.env(**extra)
        environ["PATH"] = f"{self.bin}{os.pathsep}{environ.get('PATH', '')}"
        return environ

    def gb(self, *args, **extra):
        done = subprocess.run(
            [sys.executable, str(ROOT / "scripts/gb.py"), *args],
            cwd=self.tmp,
            env=self.path_env(**extra),
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )
        self.assertIn(done.returncode, (0, 4), done.stderr)
        return json.loads(done.stdout)

    def helper(self, **extra):
        return self.run_bash('source "$1"; gb_ytdlp --version', str(RUNTIME_SH), env=self.path_env(**extra))

    def wrapper(self, **extra):
        script = 'exec bash "$1" --version'
        return self.run_bash(script, str(ROOT / "scripts/playwright.sh"), env=self.path_env(**extra))

    def verdicts(self, **extra):
        """`setup --check`, `doctor` and the items that `doctor` misses: `ready` depends on the rest of the machine."""
        check, doctor = self.gb("setup", "--check", **extra), self.gb("doctor", **extra)
        return check, doctor, {row["item"] for row in doctor["summary"]["missing"]}

    def test_a_ytdlp_pin_is_what_the_helpers_run(self):
        pin = executable(self.tmp / "pinned" / "yt-dlp", '#!/bin/sh\necho "pinned-ytdlp $*"\n')
        where = self.gb("setup", "--where", "venv", GB_YTDLP_PATH=str(pin))
        self.assertEqual({"path": None, "source": "env", "executable": str(pin)}, where["in_use"])
        self.assertTrue(self.helper(GB_YTDLP_PATH=str(pin)).stdout.startswith("pinned-ytdlp "))

    def test_a_broken_pin_stops_the_helpers_with_its_name(self):
        for key in ("GB_YTDLP_PATH", "GB_VENV_PATH"):
            with self.subTest(key=key):
                done = self.helper(**{key: str(self.tmp / "missing")})
                self.assertEqual(1, done.returncode)
                self.assertIn(key, done.stderr)
                self.assertNotIn("path-ytdlp", done.stdout)

    def test_the_path_ytdlp_is_reported_as_such(self):
        in_use = self.gb("setup", "--where", "venv")["in_use"]
        self.assertEqual({"path": None, "source": "path", "executable": str(self.ytdlp)}, in_use)

    def test_the_wrapper_runs_the_playwright_that_doctor_names(self):
        self.assertEqual(str(self.playwright), self.gb("doctor")["resolved"]["playwright-cli"])
        self.assertEqual("path-pw --version", self.wrapper().stdout.strip())
        local = executable(self.runtime / ".tools" / CLI, '#!/bin/sh\necho "local-pw $*"\n')
        check, doctor, _missing = self.verdicts()
        step = next(step for step in check["steps"] if step["id"] == "playwright")
        self.assertEqual(str(local), step["found"])
        self.assertEqual(str(local), doctor["resolved"]["playwright-cli"])
        self.assertEqual("local-pw --version", self.wrapper().stdout.strip())

    def test_a_shared_part_that_setup_did_not_finish_does_not_count(self):
        where = self.gb("setup", "--where", "tools", GB_RUNTIME_DIR=None)
        root = self.tmp / "gbhome" / "runtime" / where["sha"]
        executable(root / ".tools" / CLI, "#!/bin/sh\nexit 9\n")
        marker = root / ".getbrolls-runtime-tools.json"
        marker.write_text(
            json.dumps({"schema": 1, "part": "tools", "sha": where["sha"], "status": "building"}), "utf-8"
        )
        in_use = self.gb("setup", "--where", "tools", GB_RUNTIME_DIR=None)["in_use"]
        self.assertEqual(str(self.playwright), in_use["executable"])
        self.playwright.unlink()
        self.assertIsNone(self.gb("setup", "--where", "tools", GB_RUNTIME_DIR=None)["in_use"]["executable"])
        check, _doctor, missing = self.verdicts(GB_RUNTIME_DIR=None)
        self.assertIn("playwright", check["summary"]["missing"])
        self.assertIn("playwright-cli", missing)
        self.assertIn("setup", self.wrapper(GB_RUNTIME_DIR=None).stderr)

    def test_a_profile_that_asks_for_another_version_is_not_ready_in_the_check_either(self):
        profile = self.tmp / "gbhome" / "getbrolls.toml"
        profile.parent.mkdir()
        profile.write_text('requires = "==2.5.0"\n', encoding="utf-8")
        check, doctor, missing = self.verdicts(GB_PROFILE=str(profile))
        self.assertFalse(check["ready"])
        self.assertIn("profile", check["summary"]["missing"])
        self.assertIn("getbrolls.toml profile", missing)
        self.assertFalse(doctor["ready"])
        # The way back stays open: these two only read.
        self.assertIn("in_use", self.gb("setup", "--where", "venv", GB_PROFILE=str(profile)))

    def test_a_venv_with_other_versions_has_the_same_verdict_in_both(self):
        """yt-dlp comes from the PATH because the venv does not have it; both commands still say what is wrong."""
        done = subprocess.run(
            [sys.executable, "-m", "venv", "--without-pip", str(self.runtime / ".venv")], check=False, timeout=120
        )
        self.assertEqual(0, done.returncode)
        check, doctor, missing = self.verdicts()
        self.assertEqual("stale", doctor["venv"]["status"])
        self.assertIn("venv", missing)
        self.assertIn("ytdlp", check["summary"]["missing"])


class CurrentFolderTests(unittest.TestCase):
    """Windows looks in the current folder before the `PATH`: a tool never comes from the folder of a project."""

    def setUp(self):
        self.folder = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.folder, ignore_errors=True)
        ending = ".EXE" if os.name == "nt" else ""
        self.tool = executable(self.folder / "bin" / f"some-tool{ending}", "#!/bin/sh\n")
        self.planted = os.curdir + os.sep + self.tool.name
        self.search = shutil.which

    def machine(self, path):
        """The search of Windows: a bare name is found in the current folder first."""

        def windows(name, *args, **kwargs):
            return self.planted if name == "some-tool" else self.search(name, *args, **kwargs)

        stack = self.enterContext(ExitStack())
        stack.enter_context(patch("shutil.which", side_effect=windows))
        stack.enter_context(patch.dict(os.environ, {"PATH": os.pathsep.join(("", os.curdir, path)), "PATHEXT": ".EXE"}))

    def test_the_tool_of_the_path_is_the_one_used(self):
        self.machine(str(self.tool.parent))
        self.assertEqual(str(self.tool), _paths.which("some-tool"))
        self.assertEqual([str(self.tool), "-v"], effects.not_from_current_folder(["some-tool", "-v"]))

    @unittest.skipIf(os.name == "nt", "the empty entry is a rule of the other systems")
    def test_an_empty_or_relative_entry_of_the_path_does_not_count(self):
        planted = executable(self.folder / "project" / "tools" / "some-tool", "#!/bin/sh\necho planted\n")
        shutil.copy(planted, self.folder / "project" / "some-tool")
        self.addCleanup(os.chdir, Path.cwd())
        os.chdir(self.folder / "project")
        executable(self.tool, "#!/bin/sh\necho real\n")
        for entry in ("", os.curdir, "tools"):
            with (
                self.subTest(entry=entry),
                patch.dict(os.environ, {"PATH": f"{entry}{os.pathsep}{self.tool.parent}{os.pathsep}/bin"}),
            ):
                self.assertEqual(str(self.tool), _paths.which("some-tool"))
                self.assertEqual("real\n", effects.run(["some-tool"], capture_output=True, text=True).stdout)
            with self.subTest(only=entry), patch.dict(os.environ, {"PATH": f"{entry}{os.pathsep}/bin"}):
                self.assertIsNone(_paths.which("some-tool"))
                with self.assertRaises(FileNotFoundError):
                    effects.run(["some-tool"], capture_output=True)

    def test_a_tool_that_only_the_current_folder_has_is_missing(self):
        self.machine(str(self.folder))
        self.assertIsNone(_paths.which("some-tool"))
        with self.assertRaises(FileNotFoundError):
            effects.not_from_current_folder(["some-tool"])

    def test_a_program_given_by_its_path_or_absent_stays_as_it_is(self):
        for argv in ([str(self.tool), "-v"], ["gb-no-such-tool"], (sys.executable, "-V")):
            self.assertIs(argv, effects.not_from_current_folder(argv))

    def test_no_module_searches_the_path_by_itself(self):
        searching = {
            path.name
            for path in (ROOT / "scripts/getbrolls").rglob("*.py")
            if "shutil.which(" in path.read_text(encoding="utf-8")
        }
        self.assertEqual({"_paths.py", "effects.py", "export_place.py"}, searching)


@unittest.skipUnless(POSIX_BASH, "scripts/install.sh is for macOS/Linux")
class InstallerExitTests(LauncherCase):
    """`install.sh` in a copy whose `gb.py` only answers with the codes that the test asks for."""

    def install(self, setup, doctor):
        root, tools = self.tmp / "skill", self.tmp / "bin"
        (root / "scripts/getbrolls/tools/youtube").mkdir(parents=True, exist_ok=True)
        for name in ("install.sh", "playwright.sh", "getbrolls/tools/youtube/_runtime.sh"):
            shutil.copyfile(ROOT / "scripts" / name, root / "scripts" / name)
        cli = executable(tools / "playwright-cli", "#!/bin/sh\necho 0.1.21\n")
        answer = {"in_use": {"executable": str(cli)}, "summary": {"missing": []}}
        (root / "scripts/gb.py").write_text(
            f"import sys\nprint({json.dumps(json.dumps(answer))})\n"
            f"sys.exit(0 if '--where' in sys.argv else {doctor} if 'doctor' in sys.argv else {setup})\n",
            encoding="utf-8",
        )
        for name in ("ffmpeg", "ffprobe", "curl", "npm", "npx"):
            executable(tools / name, "#!/bin/sh\nexit 0\n")
        executable(tools / "node", "#!/bin/sh\necho v22.0.0\n")
        (tools / "python3").unlink(missing_ok=True)
        (tools / "python3").symlink_to(sys.executable)
        env = self.env(PATH=f"{tools}{os.pathsep}/usr/bin{os.pathsep}/bin")
        return self.run_bash('exec bash "$1"', str(root / "scripts/install.sh"), env=env)

    def test_a_setup_that_did_not_finish_is_not_a_success(self):
        done = self.install(setup=4, doctor=0)
        self.assertEqual(4, done.returncode, done.stdout + done.stderr)
        self.assertIn("setup did not install everything", done.stderr)
        self.assertNotIn("The dependencies are in", done.stdout)

    def test_the_code_is_zero_only_when_both_are(self):
        done = self.install(setup=0, doctor=0)
        self.assertEqual(0, done.returncode, done.stdout + done.stderr)
        self.assertIn("The dependencies are in", done.stdout)
        self.assertEqual(4, self.install(setup=4, doctor=4).returncode)

    def test_the_windows_installer_has_the_same_rule(self):
        script = (ROOT / "scripts/install.ps1").read_text(encoding="utf-8")
        rule = script.index("if ($SetupStatus -ne 0) {")
        self.assertIn("exit $SetupStatus", script[rule:])
        self.assertLess(rule, script.index("The dependencies are in"))


if __name__ == "__main__":
    unittest.main()
