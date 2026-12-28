"""The npm launcher: lean manifest, the same version as the Python package and behavior with fake `uvx`/`pipx`."""

import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
import zipfile
from pathlib import Path
from unittest import mock

import _isolation  # noqa: F401  (import effect: sets GB_HOME)  # pylint: disable=unused-import
from _paths import ROOT

from getbrolls import __version__

NPM = ROOT / "packaging" / "npm"
BIN = NPM / "bin" / "getbrolls.js"
NODE = shutil.which("node")
POSIX_ONLY = unittest.skipIf(os.name == "nt", "the fake executables are sh scripts")
NEEDS_NODE = unittest.skipUnless(NODE, "node is not on PATH")
# Each fake executable writes its argv (separated by NUL) and what it read from stdin, and exits with `FAKE_EXIT`.
FAKE = """#!/bin/sh
printf '%s\\0' "$@" > "$FAKE_LOG/$(basename "$0").argv"
cat > "$FAKE_LOG/$(basename "$0").stdin"
exit "${FAKE_EXIT:-0}"
"""


# A fake `uvx` that counts each SIGINT/SIGQUIT/SIGHUP received and stays alive long enough for a second one to arrive.
COUNTER = """#!{node}
'use strict';
const fs = require('node:fs');
for (const name of ['SIGINT', 'SIGQUIT', 'SIGHUP', 'SIGTERM']) {{
  process.on(name, () => fs.appendFileSync(process.env.FAKE_LOG + '/signals', name + '\\n'));
}}
fs.writeFileSync(process.env.FAKE_LOG + '/ready', '');
setTimeout(() => process.exit(0), 2500);
"""


# Windows system variables without which Node does not start its random generator
# and the `npm.cmd` shim does not find the command interpreter.
WINDOWS_SYSTEM_VARIABLES = ("SystemRoot", "SYSTEMROOT", "windir", "ComSpec", "PATHEXT", "TEMP", "TMP")


def _isolated_npm_env(home: str) -> dict:
    """Minimal environment for npm: profile and cache inside `home`, plus the Windows system variables."""
    env = {
        "PATH": os.environ.get("PATH", ""),
        "HOME": home,
        "USERPROFILE": home,
        "APPDATA": home,
        "LOCALAPPDATA": home,
        "npm_config_cache": str(Path(home) / "cache"),
        "npm_config_update_notifier": "false",
    }
    for name in WINDOWS_SYSTEM_VARIABLES:
        if name in os.environ:
            env[name] = os.environ[name]
    return env


def _manifest():
    return json.loads((NPM / "package.json").read_text(encoding="utf-8"))


class IsolatedNpmEnvTests(unittest.TestCase):
    def test_windows_system_variables_are_carried_over_when_present(self):
        with mock.patch.dict(os.environ, {"SystemRoot": r"C:\Windows", "PATH": "p"}, clear=True):
            env = _isolated_npm_env("/h")
        self.assertEqual(r"C:\Windows", env["SystemRoot"])
        self.assertNotIn("ComSpec", env)

    def test_absent_system_variables_stay_absent(self):
        with mock.patch.dict(os.environ, {"PATH": "p"}, clear=True):
            env = _isolated_npm_env("/h")
        self.assertFalse(set(WINDOWS_SYSTEM_VARIABLES) & set(env))

    def test_profile_directories_point_at_the_given_home(self):
        with mock.patch.dict(os.environ, {"HOME": "/real", "APPDATA": "/real"}, clear=True):
            env = _isolated_npm_env("/h")
        for key in ("HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA"):
            self.assertEqual("/h", env[key], key)


class ManifestTests(unittest.TestCase):
    def test_the_package_is_the_launcher_with_no_dependencies_and_no_scripts(self):
        manifest = _manifest()
        self.assertEqual("getbrolls", manifest["name"])
        self.assertEqual("AGPL-3.0-only", manifest["license"])
        self.assertEqual({"getbrolls": "bin/getbrolls.js", "get-brolls": "bin/getbrolls.js"}, manifest["bin"])
        for key in ("dependencies", "devDependencies", "optionalDependencies", "peerDependencies", "scripts"):
            self.assertNotIn(key, manifest, key)
        self.assertNotIn("bundleDependencies", manifest)

    def test_node_22_is_the_floor_and_only_the_launcher_files_are_published(self):
        manifest = _manifest()
        self.assertEqual(">=22", manifest["engines"]["node"])
        self.assertEqual(["bin", "lib", "README.md", "LICENSE"], manifest["files"])
        for name in ("README.md", "LICENSE"):
            self.assertTrue((NPM / name).is_file(), name)

    def test_the_license_is_the_repository_text_byte_for_byte(self):
        self.assertEqual((ROOT / "LICENSE").read_bytes(), (NPM / "LICENSE").read_bytes())

    def test_the_entry_point_has_a_node_shebang_and_the_package_stays_commonjs(self):
        self.assertTrue(BIN.read_text(encoding="utf-8").startswith("#!/usr/bin/env node\n"))
        self.assertNotIn("type", _manifest())

    def test_the_npm_version_is_the_python_version(self):
        self.assertEqual(__version__, _manifest()["version"])

    def test_the_launcher_never_goes_through_a_shell(self):
        source = (NPM / "lib" / "launcher.js").read_text(encoding="utf-8")
        self.assertNotRegex(source, r"shell:\s*true|\bexec(Sync|File|FileSync)?\(|\bfork\(")
        self.assertIn("shell: false", source)

    def test_the_description_and_readme_promise_nothing_about_pipx_or_permanent_installs(self):
        description = _manifest()["description"]
        self.assertIn("uvx", description)
        self.assertNotIn("pipx", description)
        text = (NPM / "README.md").read_text(encoding="utf-8")
        self.assertIn("No permanent CLI installation is required", text)
        self.assertNotIn("Nothing is installed permanently", text)

    def test_the_readme_names_the_python_package_the_launcher_runs(self):
        text = (NPM / "README.md").read_text(encoding="utf-8")
        for needle in ("uvx", "pipx", "uv tool install", "npx getbrolls", "AGPL-3.0-only"):
            self.assertIn(needle, text, needle)

    def test_the_npm_packlist_is_exactly_the_launcher_files(self):
        npm = shutil.which("npm")
        if not npm:
            self.skipTest("npm is not on PATH")
        with tempfile.TemporaryDirectory(prefix="gb-npm-pack-") as home:
            done = subprocess.run(
                [npm, "pack", "--dry-run", "--json", "--ignore-scripts"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                cwd=NPM,
                env=_isolated_npm_env(home),
                timeout=120,
                check=False,
            )
        self.assertEqual(0, done.returncode, done.stderr[-2000:])
        (packed,) = json.loads(done.stdout)
        self.assertEqual(
            ["LICENSE", "README.md", "bin/getbrolls.js", "lib/launcher.js", "package.json"],
            sorted(item["path"] for item in packed["files"]),
        )

    def test_the_unit_tests_of_the_launcher_pass(self):
        if not NODE:
            self.skipTest("node is not on PATH")
        done = subprocess.run(
            [NODE, "--test", str(NPM / "test" / "launcher.test.js")],
            capture_output=True,
            text=True,
            encoding="utf-8",
            cwd=NPM,
            timeout=120,
            check=False,
        )
        self.assertEqual(0, done.returncode, done.stdout[-2000:] + done.stderr[-2000:])


@NEEDS_NODE
@POSIX_ONLY
class LauncherProcessTests(unittest.TestCase):
    """The real `bin/getbrolls.js`, with fake `uvx` and `pipx` first on PATH (the rest comes from the system)."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="gb-npm-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.bin = self.tmp / "bin"
        self.log = self.tmp / "log"
        self.empty = self.tmp / "empty"
        self.bin.mkdir()
        self.log.mkdir()
        self.empty.mkdir()

    def fake(self, name, body=FAKE):
        path = self.bin / name
        path.write_text(body, encoding="utf-8")
        path.chmod(0o755)

    def env(self, **extra):
        return {"PATH": f"{self.bin}:/usr/bin:/bin", "FAKE_LOG": str(self.log), **extra}

    def run_launcher(self, *args, stdin="", cwd=None, path=None, **extra):
        env = self.env(**extra)
        if path is not None:
            env["PATH"] = path
        return subprocess.run(
            [str(NODE), str(BIN), *args],
            input=stdin,
            capture_output=True,
            text=True,
            encoding="utf-8",
            env=env,
            cwd=cwd,
            timeout=60,
            check=False,
        )

    def argv(self, name):
        raw = (self.log / f"{name}.argv").read_text(encoding="utf-8")
        return raw.split("\0")[:-1]

    def test_uvx_runs_exactly_this_version_with_the_arguments_untouched(self):
        self.fake("uvx")
        args = ["review", "--project", "/tmp/a b", "$(touch pwned)", "*", "", "--", "--x=1"]
        done = self.run_launcher(*args, stdin="input\n")
        self.assertEqual(0, done.returncode, done.stderr)
        self.assertEqual(["--isolated", "--python", "3.13", f"getbrolls=={__version__}", *args], self.argv("uvx"))
        self.assertEqual("input\n", (self.log / "uvx.stdin").read_text(encoding="utf-8"))
        self.assertFalse((Path.cwd() / "pwned").exists())

    def test_the_exit_code_of_the_runner_is_the_exit_code_of_the_launcher(self):
        self.fake("uvx")
        for code in (0, 1, 4, 7):
            self.assertEqual(code, self.run_launcher("doctor", FAKE_EXIT=str(code)).returncode, code)

    def test_pipx_is_never_started_when_uvx_is_missing(self):
        self.fake("pipx")
        done = self.run_launcher("doctor", "--live", path=str(self.bin))
        self.assertEqual(127, done.returncode)
        self.assertIn("pipx install getbrolls", done.stderr)
        self.assertEqual([], list(self.log.iterdir()))

    def test_a_failing_uvx_does_not_hand_the_command_to_pipx(self):
        self.fake("uvx")
        self.fake("pipx")
        done = self.run_launcher("doctor", FAKE_EXIT="4")
        self.assertEqual(4, done.returncode)
        self.assertFalse((self.log / "pipx.argv").exists())

    def test_a_uvx_planted_in_the_working_directory_never_runs(self):
        project = self.tmp / "project"
        project.mkdir()
        marker = self.tmp / "planted-ran"
        planted = project / "uvx"
        planted.write_text(f"#!/bin/sh\n: > '{marker}'\n", encoding="utf-8")
        planted.chmod(0o755)
        empty = str(self.empty)
        for path in ("", ":", ".", f":{empty}:", f"{project}", "relative/bin:./", f"{empty}:."):
            with self.subTest(path=path):
                marker.unlink(missing_ok=True)
                done = self.run_launcher("doctor", cwd=project, path=path)
                self.assertEqual(127, done.returncode, done.stderr)
                self.assertFalse(marker.exists())

    def test_the_program_does_not_find_a_tool_that_only_the_project_has(self):
        """npm puts `node_modules/.bin` first on the PATH: the program must not take its Python or FFmpeg from there."""
        self.fake("uvx", '#!/bin/sh\ncommand -v tool-of-the-test\necho "$PATH"\n')
        project = self.tmp / "project"
        npm_bin = project / "node_modules" / ".bin"
        for folder in (npm_bin, project, project / "bin"):
            folder.mkdir(parents=True, exist_ok=True)
            (folder / "tool-of-the-test").write_text("#!/bin/sh\n", encoding="utf-8")
            (folder / "tool-of-the-test").chmod(0o755)
        usual = f"{self.bin}:/usr/bin:/bin"
        for first in (str(npm_bin), str(project), ".", "", "bin"):
            with self.subTest(first=first):
                done = self.run_launcher("doctor", cwd=project, path=f"{first}:{usual}")
                self.assertEqual((0, f"{usual}\n"), (done.returncode, done.stdout), done.stderr)

    def test_without_uvx_or_pipx_it_says_how_to_install_uv_and_fails(self):
        # A PATH with only an empty folder: no `uvx` or `pipx` of the system can show up.
        done = self.run_launcher("doctor", path=str(self.empty))
        self.assertEqual(127, done.returncode)
        self.assertEqual("", done.stdout)
        for needle in (
            "brew install uv",
            "winget install --id=astral-sh.uv -e",
            "curl -LsSf https://astral.sh/uv/install.sh | sh",
        ):
            self.assertIn(needle, done.stderr)
        self.assertEqual([], list(self.log.iterdir()))

    def test_a_child_killed_by_a_signal_ends_the_launcher_with_that_signal(self):
        self.fake("uvx", "#!/bin/sh\nkill -TERM $$\nsleep 5\n")
        self.assertEqual(-signal.SIGTERM, self.run_launcher("doctor").returncode)

    def counter(self):
        self.fake("uvx", COUNTER.format(node=NODE))

    def wait_for(self, name):
        deadline = time.monotonic() + 30
        while not (self.log / name).exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        self.assertTrue((self.log / name).exists(), f"{name} did not appear")

    def received(self):
        path = self.log / "signals"
        return path.read_text(encoding="utf-8").split() if path.exists() else []

    def signal_when_ready(self, argv, action, *, parent_closes=(), **popen):
        """Starts `argv`, waits for the `ready` file of the fake, calls `action(process)` and returns the exit code.

        `parent_closes`: descriptors that only the child must keep open (the child end of the fake terminal)."""
        with subprocess.Popen(argv, env=self.env(), **popen) as process:
            for descriptor in parent_closes:
                os.close(descriptor)
            try:
                self.wait_for("ready")
                action(process)
                return process.wait(timeout=30)
            finally:
                if process.poll() is None:
                    process.kill()

    def test_a_signal_sent_to_the_launcher_reaches_the_child(self):
        self.fake(
            "uvx",
            "#!/bin/sh\ntrap 'echo got > \"$FAKE_LOG/got\"; exit 3' TERM\n"
            ': > "$FAKE_LOG/ready"\nwhile :; do sleep 0.1; done\n',
        )
        code = self.signal_when_ready(
            [str(NODE), str(BIN), "serve"],
            lambda process: process.send_signal(signal.SIGTERM),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        self.assertEqual(3, code)
        self.assertEqual("got\n", (self.log / "got").read_text(encoding="utf-8"))

    def test_ctrl_c_on_a_terminal_reaches_the_program_once(self):
        """The foreground group already gets the terminal's SIGINT: the launcher waits and does not forward it again."""
        if sys.platform == "win32":
            self.skipTest("the fake terminal (pty) exists only on POSIX")
        import pty  # pylint: disable=import-outside-toplevel  # exists only on POSIX

        self.counter()
        main_fd, tty_fd = pty.openpty()
        self.addCleanup(os.close, main_fd)
        code = (
            "import fcntl, os, sys, termios\n"
            "os.setsid()\n"
            "fcntl.ioctl(0, termios.TIOCSCTTY, 0)\n"
            "os.execv(sys.argv[1], sys.argv[1:])\n"
        )
        status = self.signal_when_ready(
            [sys.executable, "-I", "-c", code, str(NODE), str(BIN), "serve"],
            lambda _process: os.write(main_fd, b"\x03"),
            parent_closes=(tty_fd,),
            stdin=tty_fd,
            stdout=tty_fd,
            stderr=tty_fd,
        )
        self.assertEqual(0, status)
        self.assertEqual(["SIGINT"], self.received())

    def test_sigint_without_a_terminal_is_forwarded_once(self):
        self.counter()
        status = self.signal_when_ready(
            [str(NODE), str(BIN), "serve"],
            lambda process: process.send_signal(signal.SIGINT),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        self.assertEqual(0, status)
        self.assertEqual(["SIGINT"], self.received())

    def test_sigterm_is_forwarded_once(self):
        self.counter()
        status = self.signal_when_ready(
            [str(NODE), str(BIN), "serve"],
            lambda process: process.send_signal(signal.SIGTERM),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        self.assertEqual(0, status)
        self.assertEqual(["SIGTERM"], self.received())

    def test_the_version_comes_from_the_package_manifest_only(self):
        self.fake("uvx")
        source = (NPM / "bin" / "getbrolls.js").read_text(encoding="utf-8")
        self.assertIsNone(re.search(r"\d+\.\d+\.\d+", source))
        self.assertEqual(0, self.run_launcher().returncode)


UVX = shutil.which("uvx")
UV = shutil.which("uv")


def _wheel_with_entry_point(folder: Path, version: str) -> None:
    """A minimal wheel named `getbrolls`: the command prints the arguments and exits with `WHEEL_EXIT`."""
    dist_info = f"getbrolls-{version}.dist-info"
    files = {
        "getbrolls/__init__.py": "",
        "getbrolls/cli.py": (
            "import json, os, sys\n\ndef main():\n    print(json.dumps(sys.argv[1:]))\n"
            "    sys.exit(int(os.environ.get('WHEEL_EXIT', '0')))\n"
        ),
        f"{dist_info}/METADATA": (
            f"Metadata-Version: 2.1\nName: getbrolls\nVersion: {version}\nRequires-Python: >=3.11\n"
        ),
        f"{dist_info}/WHEEL": "Wheel-Version: 1.0\nGenerator: test\nRoot-Is-Purelib: true\nTag: py3-none-any\n",
        f"{dist_info}/entry_points.txt": "[console_scripts]\ngetbrolls = getbrolls.cli:main\n",
    }
    files[f"{dist_info}/RECORD"] = "".join(f"{name},,\n" for name in files) + f"{dist_info}/RECORD,,\n"
    with zipfile.ZipFile(folder / f"getbrolls-{version}-py3-none-any.whl", "w") as archive:
        for name, text in files.items():
            archive.writestr(name, text)


@NEEDS_NODE
@unittest.skipUnless(UVX and UV, "uv/uvx is not on PATH: the test with the real uvx needs it")
class RealUvxTests(unittest.TestCase):
    """The launcher with the real `uvx`, against a local wheel in place of PyPI (no network)."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="gb-uvx-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.links = self.tmp / "links"
        self.links.mkdir()
        _wheel_with_entry_point(self.links, __version__)
        self.env = {
            "PATH": os.pathsep.join([str(Path(UVX or "").parent), os.environ.get("PATH", "")]),
            "HOME": str(self.tmp),
            "USERPROFILE": str(self.tmp),
            "UV_CACHE_DIR": str(self.tmp / "cache"),
            "UV_TOOL_DIR": str(self.tmp / "tools"),
            "UV_PYTHON_DOWNLOADS": "never",
            # Only the wheel of `links`; an older uv does not know `UV_NO_INDEX`.
            "UV_NO_INDEX": "1",
            "UV_OFFLINE": "1",
            "UV_NO_CONFIG": "1",
            "UV_FIND_LINKS": str(self.links),
            "SYSTEMROOT": os.environ.get("SYSTEMROOT", ""),
            "PATHEXT": os.environ.get("PATHEXT", ""),
        }
        # `--system`: `uvx` does not use the Python of a virtual environment, even of the one that runs this suite.
        found = subprocess.run(
            [UV or "uv", "python", "find", "--system", "3.13"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            env=self.env,
            timeout=60,
            check=False,
        )
        if found.returncode != 0:
            self.skipTest("uv does not find an installed Python 3.13 and cannot download one")

    def run_launcher(self, *args, **extra):
        return subprocess.run(
            [str(NODE), str(BIN), *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            cwd=self.tmp,
            env={**self.env, **extra},
            timeout=240,
            check=False,
        )

    def test_the_launcher_runs_the_pinned_package_and_passes_the_arguments_and_the_exit_code(self):
        args = ["review", "--project", "a b", "--flag=$(x)", "--", "-q"]
        done = self.run_launcher(*args)
        self.assertEqual(0, done.returncode, done.stderr[-2000:])
        self.assertEqual(args, json.loads(done.stdout.splitlines()[-1]))
        self.assertEqual(7, self.run_launcher("doctor", WHEEL_EXIT="7").returncode)
        version = self.run_launcher("--version")
        self.assertEqual(0, version.returncode, version.stderr[-2000:])
        self.assertEqual(["--version"], json.loads(version.stdout.splitlines()[-1]))


if __name__ == "__main__":
    unittest.main()
