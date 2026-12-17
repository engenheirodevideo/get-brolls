"""O lançador npm: manifesto enxuto, a mesma versão do pacote Python e o comportamento com `uvx`/`pipx` de mentira."""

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
from pathlib import Path

import _isolation  # noqa: F401  (efeito de import: define GB_HOME)  # pylint: disable=unused-import
from _paths import ROOT

from getbrolls import __version__

NPM = ROOT / "packaging" / "npm"
BIN = NPM / "bin" / "getbrolls.js"
NODE = shutil.which("node")
POSIX_ONLY = unittest.skipIf(os.name == "nt", "os executáveis de mentira são scripts sh")
NEEDS_NODE = unittest.skipUnless(NODE, "node ausente no PATH")
# Cada executável de mentira grava o argv (separado por NUL) e o que leu da entrada, e sai com `FAKE_EXIT`.
FAKE = """#!/bin/sh
printf '%s\\0' "$@" > "$FAKE_LOG/$(basename "$0").argv"
cat > "$FAKE_LOG/$(basename "$0").stdin"
exit "${FAKE_EXIT:-0}"
"""


# Um `uvx` de mentira que conta cada SIGINT/SIGQUIT/SIGHUP recebido e fica vivo tempo suficiente para um segundo chegar.
COUNTER = """#!{node}
'use strict';
const fs = require('node:fs');
for (const name of ['SIGINT', 'SIGQUIT', 'SIGHUP', 'SIGTERM']) {{
  process.on(name, () => fs.appendFileSync(process.env.FAKE_LOG + '/signals', name + '\\n'));
}}
fs.writeFileSync(process.env.FAKE_LOG + '/ready', '');
setTimeout(() => process.exit(0), 2500);
"""


def _manifest():
    return json.loads((NPM / "package.json").read_text(encoding="utf-8"))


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

    def test_the_readme_names_the_python_package_the_launcher_runs(self):
        text = (NPM / "README.md").read_text(encoding="utf-8")
        for needle in ("uvx", "pipx", "uv tool install", "npx getbrolls", "AGPL-3.0-only"):
            self.assertIn(needle, text, needle)

    def test_the_unit_tests_of_the_launcher_pass(self):
        if not NODE:
            self.skipTest("node ausente no PATH")
        done = subprocess.run(
            [NODE, "--test", str(NPM / "test")],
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
    """O `bin/getbrolls.js` de verdade, com `uvx` e `pipx` de mentira à frente do PATH (o resto é só o do sistema, sem `uv`)."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="gb-npm-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.bin = self.tmp / "bin"
        self.log = self.tmp / "log"
        self.bin.mkdir()
        self.log.mkdir()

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
        done = self.run_launcher(*args, stdin="entrada\n")
        self.assertEqual(0, done.returncode, done.stderr)
        self.assertEqual(["--python", "3.13", f"getbrolls=={__version__}", *args], self.argv("uvx"))
        self.assertEqual("entrada\n", (self.log / "uvx.stdin").read_text(encoding="utf-8"))
        self.assertFalse((Path.cwd() / "pwned").exists())

    def test_the_exit_code_of_the_runner_is_the_exit_code_of_the_launcher(self):
        self.fake("uvx")
        for code in (0, 1, 4, 7):
            self.assertEqual(code, self.run_launcher("doctor", FAKE_EXIT=str(code)).returncode, code)

    def test_pipx_is_never_started_when_uvx_is_missing(self):
        self.fake("pipx")
        done = self.run_launcher("doctor", "--live")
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
        for path in ("", ":", ".", ":/usr/bin:", f"{project}", "relative/bin:./", "/usr/bin:/bin:."):
            with self.subTest(path=path):
                marker.unlink(missing_ok=True)
                done = self.run_launcher("doctor", cwd=project, path=path)
                self.assertEqual(127, done.returncode, done.stderr)
                self.assertFalse(marker.exists())

    def test_without_uvx_or_pipx_it_says_how_to_install_uv_and_fails(self):
        done = self.run_launcher("doctor")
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

    def test_a_signal_sent_to_the_launcher_reaches_the_child(self):
        ready = self.log / "ready"
        self.fake(
            "uvx",
            f"#!/bin/sh\ntrap 'echo got > \"$FAKE_LOG/got\"; exit 3' TERM\n: > '{ready}'\nwhile :; do sleep 0.1; done\n",
        )
        process = subprocess.Popen(
            [str(NODE), str(BIN), "serve"], env=self.env(), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
        )
        try:
            deadline = time.monotonic() + 30
            while not ready.exists() and time.monotonic() < deadline:
                time.sleep(0.05)
            self.assertTrue(ready.exists(), "o executável de mentira não subiu")
            process.send_signal(signal.SIGTERM)
            self.assertEqual(3, process.wait(timeout=30))
        finally:
            if process.poll() is None:
                process.kill()
                process.wait()
        self.assertEqual("got\n", (self.log / "got").read_text(encoding="utf-8"))

    def counter(self):
        self.fake("uvx", COUNTER.format(node=NODE))

    def wait_for(self, name):
        deadline = time.monotonic() + 30
        while not (self.log / name).exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        self.assertTrue((self.log / name).exists(), f"{name} não apareceu")

    def received(self):
        path = self.log / "signals"
        return path.read_text(encoding="utf-8").split() if path.exists() else []

    def test_ctrl_c_on_a_terminal_reaches_the_program_once(self):
        """O grupo em primeiro plano já recebe o SIGINT do terminal: o lançador espera e não repassa de novo."""
        import pty  # pylint: disable=import-outside-toplevel  # só existe em POSIX

        self.counter()
        main_fd, tty_fd = pty.openpty()
        self.addCleanup(os.close, main_fd)
        code = (
            "import fcntl, os, sys, termios\n"
            "os.setsid()\n"
            "fcntl.ioctl(0, termios.TIOCSCTTY, 0)\n"
            "os.execv(sys.argv[1], sys.argv[1:])\n"
        )
        process = subprocess.Popen(
            [sys.executable, "-I", "-c", code, str(NODE), str(BIN), "serve"],
            stdin=tty_fd,
            stdout=tty_fd,
            stderr=tty_fd,
            env=self.env(),
        )
        os.close(tty_fd)
        try:
            self.wait_for("ready")
            os.write(main_fd, b"\x03")
            self.assertEqual(0, process.wait(timeout=30))
        finally:
            if process.poll() is None:
                process.kill()
                process.wait()
        self.assertEqual(["SIGINT"], self.received())

    def test_sigint_without_a_terminal_is_forwarded_once(self):
        self.counter()
        process = subprocess.Popen(
            [str(NODE), str(BIN), "serve"],
            env=self.env(),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        try:
            self.wait_for("ready")
            process.send_signal(signal.SIGINT)
            self.assertEqual(0, process.wait(timeout=30))
        finally:
            if process.poll() is None:
                process.kill()
                process.wait()
        self.assertEqual(["SIGINT"], self.received())

    def test_sigterm_is_forwarded_once(self):
        self.counter()
        process = subprocess.Popen(
            [str(NODE), str(BIN), "serve"],
            env=self.env(),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        try:
            self.wait_for("ready")
            process.send_signal(signal.SIGTERM)
            self.assertEqual(0, process.wait(timeout=30))
        finally:
            if process.poll() is None:
                process.kill()
                process.wait()
        self.assertEqual(["SIGTERM"], self.received())

    def test_the_version_comes_from_the_package_manifest_only(self):
        self.fake("uvx")
        source = (NPM / "bin" / "getbrolls.js").read_text(encoding="utf-8")
        self.assertIsNone(re.search(r"\d+\.\d+\.\d+", source))
        self.assertEqual(0, self.run_launcher().returncode)


if __name__ == "__main__":
    unittest.main()
