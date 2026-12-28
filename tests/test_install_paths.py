"""Where the installation lives: data, CLI, runtime and `.env`, by sentinel and without guessing."""

import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path, PurePosixPath
from types import SimpleNamespace
from unittest.mock import patch

# The skill's personal folder goes to a temp dir: no test touches ~/.getbrolls.
import _isolation  # noqa: F401  (import effect: sets GB_HOME)  # pylint: disable=unused-import
from _paths import ROOT, command_text, split_command, suggested_argv

from getbrolls import _paths as paths
from getbrolls import install_report, runtime_parts
from getbrolls.errors import DataRootError, PrerequisiteError, UsageError

GB = ROOT / "scripts" / "gb.py"


def _touch(path, text=""):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="")  # exact bytes, on Windows too
    return path


def _fake_wheel(base, entries=paths.REQUIRED_DATA):
    """An installed package with `_data/MANIFEST` and the files asked for."""
    pkg = base / "site" / "getbrolls"
    data = pkg / "_data"
    _touch(data / "MANIFEST", "# header\n" + "".join(f"{entry}\n" for entry in paths.REQUIRED_DATA))
    for entry in entries:
        _touch(data / entry, entry)
    return paths.detect(pkg)


def _fake_checkout(base):
    """A minimal checkout: only the sentinels of the repository."""
    root = base / "repo"
    for sentinel in ("scripts/gb.py", "docs/RULES.md", "assets/brand-logo.png"):
        _touch(root / sentinel)
    pkg = root / "scripts" / "getbrolls"
    pkg.mkdir(parents=True)
    return paths.detect(pkg)


def _dir(path):
    """A folder that the fake installation always has (pyright does not know that)."""
    assert path is not None
    return path


def _clean_env(**values):
    names = ("GB_HOME", "GETBROLLS_HOME", "GB_RUNTIME_DIR", "GB_ENV_FILE")
    env = {key: value for key, value in os.environ.items() if key not in names}
    env.update(values)
    return env


class DetectTests(unittest.TestCase):
    def setUp(self):
        paths.install.cache_clear()
        self.addCleanup(paths.install.cache_clear)

    def test_checkout_is_recognized_by_repo_sentinels(self):
        inst = paths.install()
        self.assertEqual("checkout", inst.origin)
        self.assertEqual(ROOT, inst.data_root)
        self.assertEqual(ROOT, inst.checkout_root)
        self.assertEqual("checkout", paths.origin())

    def test_wheel_sentinel_wins(self):
        with tempfile.TemporaryDirectory() as tmp:
            inst = _fake_wheel(Path(tmp))
            self.assertEqual("wheel", inst.origin)
            self.assertEqual(Path(tmp) / "site" / "getbrolls" / "_data", inst.data_root)
            self.assertIsNone(inst.checkout_root)

    def test_lib_python_parent_is_never_a_checkout(self):
        with tempfile.TemporaryDirectory() as tmp:
            lib = Path(tmp) / "lib" / "python3.11"
            pkg = lib / "site-packages" / "getbrolls"
            pkg.mkdir(parents=True)
            _touch(lib / "docs" / "RULES.md")
            _touch(lib / "assets" / "brand-logo.png")
            inst = paths.detect(pkg)
            self.assertEqual("unknown", inst.origin)
            self.assertIsNone(inst.data_root)
            self.assertIsNone(inst.checkout_root)
            with patch.object(paths, "install", return_value=inst):
                self.assertEqual("unknown", paths.origin())
                with self.assertRaises(DataRootError) as caught:
                    paths.data_root()
                self.assertIsInstance(caught.exception, PrerequisiteError)
                message = str(caught.exception)
                self.assertIn("Reinstall", message)
                self.assertNotIn(tmp, message)
                self.assertNotIn(str(Path.home()), message)
                with self.assertRaises(DataRootError):
                    paths.verify_data()

    def test_damaged_checkout_points_to_tag_even_when_assets_and_rules_are_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pkg = root / "scripts" / "getbrolls"
            pkg.mkdir(parents=True)
            self.assertEqual("unknown", paths.detect(pkg).origin)
            _touch(root / "scripts" / "gb.py")
            self.assertEqual("unknown", paths.detect(pkg).origin)
            _touch(root / paths.CHECKOUT_MANIFEST)
            inst = paths.detect(pkg)
            self.assertEqual("checkout", inst.origin)
            with patch.object(paths, "install", return_value=inst):
                for name in ("assets/brand-logo.png", "docs/RULES.md", "assets/storyboard.js"):
                    self.assertIn(name, paths.verify_data())
                    with self.assertRaises(DataRootError) as caught:
                        paths.data_path(*name.split("/"))
                    self.assertIn(paths.CHECKOUT_RESTORE, str(caught.exception))
                    self.assertNotIn("uv tool", str(caught.exception))

    def test_manifest_file_equals_required_data(self):
        self.assertEqual(tuple(sorted(paths.REQUIRED_DATA)), paths.REQUIRED_DATA)
        self.assertEqual(paths.REQUIRED_DATA, paths.manifest_entries(paths.install()))
        for entry in paths.REQUIRED_DATA:
            self.assertTrue((ROOT / entry).is_file(), entry)
        self.assertEqual([], paths.verify_data())

    def test_verify_data_names_missing_entries(self):
        with tempfile.TemporaryDirectory() as tmp:
            present = [entry for entry in paths.REQUIRED_DATA if entry != "docs/BRIEF.md"]
            inst = _fake_wheel(Path(tmp), present)
            self.assertEqual(paths.REQUIRED_DATA, paths.manifest_entries(inst))
            with patch.object(paths, "install", return_value=inst):
                self.assertEqual(["docs/BRIEF.md"], paths.verify_data())
                self.assertEqual(_dir(inst.data_root) / "docs" / "RULES.md", paths.data_path("docs", "RULES.md"))

    def test_one_missing_data_file_is_a_prerequisite_error_without_the_path(self):
        # A single file deleted from the installed `_data`: a prerequisite error (exit 4) that
        # names the entry and says to reinstall, never `FileNotFoundError` with the path.
        with tempfile.TemporaryDirectory() as tmp:
            present = [entry for entry in paths.REQUIRED_DATA if entry != "docs/RULES.md"]
            inst = _fake_wheel(Path(tmp), present)
            with patch.object(paths, "install", return_value=inst), self.assertRaises(DataRootError) as caught:
                paths.data_path("docs", "RULES.md")
        message = str(caught.exception)
        self.assertIn("docs/RULES.md", message)
        self.assertIn("Reinstall", message)
        self.assertNotIn(tmp, message)


class HomeAndRuntimeTests(unittest.TestCase):
    def test_gb_home_reads_only_the_canonical_name(self):
        with patch.dict(os.environ, _clean_env(GETBROLLS_HOME="/b"), clear=True):
            self.assertEqual(Path.home() / ".getbrolls", paths.gb_home())

    def test_gb_home_wins_then_the_default_and_the_old_name_is_ignored(self):
        with patch.dict(os.environ, _clean_env(GB_HOME="/a", GETBROLLS_HOME="/b"), clear=True):
            self.assertEqual(Path("/a"), paths.gb_home())
        with patch.dict(os.environ, _clean_env(GETBROLLS_HOME="/b"), clear=True):
            self.assertEqual(Path.home() / ".getbrolls", paths.gb_home())

    def test_empty_gb_home_is_ignored(self):
        with patch.dict(os.environ, _clean_env(GB_HOME=""), clear=True):
            self.assertEqual(Path.home() / ".getbrolls", paths.gb_home())

    def test_the_alias_helpers_and_the_report_key_are_gone(self):
        for name in ("apply_env_aliases", "aliased_env_names"):
            self.assertFalse(hasattr(paths, name), name)
        self.assertNotIn("env_aliases", install_report.install_report())

    def test_old_env_names_lists_the_ignored_getbrolls_variables(self):
        environ = {
            "GETBROLLS_GIF_WIDTH": "400",
            "GETBROLLS_CACHE_DIR": "/c",
            "GETBROLLS_NO_PAIR": "x",
            "GB_HOME": "/h",
        }
        self.assertEqual(["GETBROLLS_GIF_WIDTH"], install_report.old_env_names(environ))
        self.assertEqual([], install_report.old_env_names({"GB_GIF_WIDTH": "400"}))
        with patch.dict(os.environ, _clean_env(GETBROLLS_LOG_LEVEL="DEBUG"), clear=True):
            self.assertEqual(["GETBROLLS_LOG_LEVEL"], install_report.old_env_names())

    def test_runtime_dir_env_wins(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, _clean_env(GB_RUNTIME_DIR=tmp), clear=True):
            self.assertEqual(paths.RuntimePart(Path(tmp) / ".venv", "GB_RUNTIME_DIR"), paths.venv_dir())
            self.assertEqual(paths.RuntimePart(Path(tmp) / ".tools", "GB_RUNTIME_DIR"), paths.tools_dir())
            self.assertTrue(paths.runtime_info()["explicit"])

    def test_part_sha_ignores_crlf_line_endings(self):
        # A Windows checkout (`text=auto`) brings requirements.txt with CRLF: the same
        # version of the runtime has to give the same key on any system.
        with tempfile.TemporaryDirectory() as tmp:
            inst = _fake_wheel(Path(tmp))
            with patch.object(paths, "install", return_value=inst):
                requirements = _dir(inst.data_root) / "requirements.txt"
                requirements.write_bytes(b"yt-dlp==1\n")
                lf = paths.part_sha("venv")
                requirements.write_bytes(b"yt-dlp==1\r\n")
                os.utime(requirements, ns=(1, 1))  # cache by mtime/size: forces a new read
                self.assertEqual(lf, paths.part_sha("venv"))
                # The key joins the two files of the venv, the one for pip first (the fake one holds its own name).
                expected = hashlib.sha256(b"requirements-bootstrap.txt" + b"\0" + b"yt-dlp==1\n").hexdigest()[:16]
                self.assertEqual(expected, lf)

    def test_shared_runtime_is_keyed_by_the_part_sha(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            inst = _fake_wheel(base)
            home = base / "home"
            with (
                patch.object(paths, "install", return_value=inst),
                patch.dict(os.environ, _clean_env(GB_HOME=str(home)), clear=True),
            ):
                _touch(_dir(inst.data_root) / "requirements.txt", "yt-dlp==1\n")
                _touch(_dir(inst.data_root) / "assets/playwright/package-lock.json", "{}\n")
                first = paths.part_sha("venv")
                expected = hashlib.sha256(b"requirements-bootstrap.txt" + b"\0" + b"yt-dlp==1\n").hexdigest()[:16]
                self.assertEqual(expected, first)
                tools = paths.part_sha("tools")
                expected = hashlib.sha256(b"assets/playwright/package.json" + b"\0" + b"{}\n").hexdigest()[:16]
                self.assertEqual(expected, tools)
                assert tools is not None
                _touch(_dir(inst.data_root) / "requirements.txt", "yt-dlp==22\n")
                second = paths.part_sha("venv")
                assert second is not None
                self.assertNotEqual(first, second)
                venv = home / "runtime" / second / ".venv"
                (venv.parent / ".tools").mkdir(parents=True)
                (venv / "pyvenv.cfg").parent.mkdir(parents=True)
                (venv / "pyvenv.cfg").write_text(f"home = {Path(sys.executable).parent}\n", encoding="utf-8")
                paths.venv_python(venv).parent.mkdir(parents=True)
                paths.venv_python(venv).write_text("", encoding="utf-8")
                runtime_parts.write_marker("venv", venv.parent, "ready")
                self.assertEqual(paths.RuntimePart(venv, "gb_home"), paths.venv_dir())
                self.assertEqual(paths.RuntimePart(home / "runtime" / tools / ".tools", "gb_home"), paths.tools_dir())
                info = paths.runtime_info()
                self.assertEqual({"venv": second, "tools": tools}, info["shas"])
                self.assertEqual(str(venv), info["venv"]["path"])
                self.assertEqual("gb_home", info["venv"]["source"])
                self.assertTrue(info["venv"]["managed"])
                self.assertFalse(info["tools"]["managed"])
                self.assertFalse(info["explicit"])

    def test_part_sha_is_none_without_data(self):
        with tempfile.TemporaryDirectory() as tmp:
            inst = _fake_wheel(Path(tmp), ())
            with patch.object(paths, "install", return_value=inst):
                self.assertIsNone(paths.part_sha("venv"))
                self.assertIsNone(paths.part_sha("tools"))

    def test_checkout_venv_is_the_fallback_only_for_checkout(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            checkout = _fake_checkout(base)
            (_dir(checkout.checkout_root) / ".venv").mkdir()
            wheel = _fake_wheel(base)
            (wheel.package_dir.parent / ".venv").mkdir()
            with patch.dict(os.environ, _clean_env(GB_HOME=str(base / "home")), clear=True):
                with patch.object(paths, "install", return_value=checkout):
                    self.assertEqual(
                        paths.RuntimePart(_dir(checkout.checkout_root) / ".venv", "checkout"), paths.venv_dir()
                    )
                with patch.object(paths, "install", return_value=wheel):
                    self.assertEqual("gb_home", paths.venv_dir().source)

    def test_shared_runtime_beats_the_checkout_venv_once_it_exists(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            checkout = _fake_checkout(base)
            _touch(_dir(checkout.checkout_root) / "requirements-bootstrap.txt", "pip==1\n")
            _touch(_dir(checkout.checkout_root) / "requirements.txt", "yt-dlp\n")
            _touch(_dir(checkout.checkout_root) / "assets/playwright/package-lock.json", "{}\n")
            (_dir(checkout.checkout_root) / ".venv").mkdir()
            home = base / "home"
            with (
                patch.object(paths, "install", return_value=checkout),
                patch.dict(os.environ, _clean_env(GB_HOME=str(home)), clear=True),
            ):
                shared = home / "runtime" / str(paths.part_sha("venv")) / ".venv"
                shared.mkdir(parents=True)
                self.assertEqual("checkout", paths.venv_dir().source)
                (shared / "pyvenv.cfg").write_text(f"home = {Path(sys.executable).parent}\n", encoding="utf-8")
                paths.venv_python(shared).parent.mkdir(parents=True)
                paths.venv_python(shared).write_text("", encoding="utf-8")
                runtime_parts.write_marker("venv", shared.parent, "ready")
                self.assertEqual(paths.RuntimePart(shared, "gb_home"), paths.venv_dir())


class EnvFileOrderTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()  # pylint: disable=consider-using-with  # cleaned up by addCleanup
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.checkout = _fake_checkout(self.base)
        self.home = self.base / "home"
        self.checkout_env = _touch(_dir(self.checkout.checkout_root) / ".env")
        self.home_env = _touch(self.home / ".env")
        self.explicit = _touch(self.base / "explicit.env")
        env_patch = patch.dict(os.environ, _clean_env(GB_HOME=str(self.home)), clear=True)
        env_patch.start()
        self.addCleanup(env_patch.stop)
        install_patch = patch.object(paths, "install", return_value=self.checkout)
        self.install = install_patch.start()
        self.addCleanup(install_patch.stop)

    def test_flag_beats_everything(self):
        os.environ["GB_ENV_FILE"] = str(self.home_env)
        choice = paths.env_file(str(self.explicit))
        self.assertEqual(self.explicit, choice.path)
        self.assertEqual("flag", choice.source)

    def test_gb_env_file_beats_checkout_and_home(self):
        os.environ["GB_ENV_FILE"] = str(self.explicit)
        choice = paths.env_file()
        self.assertEqual(self.explicit, choice.path)
        self.assertEqual("GB_ENV_FILE", choice.source)

    def test_checkout_env_beats_home_and_lists_it_as_ignored(self):
        choice = paths.env_file()
        self.assertEqual(self.checkout_env, choice.path)
        self.assertEqual("checkout", choice.source)
        self.assertEqual((self.home_env,), choice.ignored)

    def test_home_env_is_used_by_a_wheel_install(self):
        self.install.return_value = _fake_wheel(self.base)
        choice = paths.env_file()
        self.assertEqual(self.home_env, choice.path)
        self.assertEqual("gb_home", choice.source)
        self.assertEqual((), choice.ignored)

    def test_missing_gb_env_file_is_a_usage_error(self):
        os.environ["GB_ENV_FILE"] = str(self.base / "missing.env")
        with self.assertRaises(UsageError) as caught:
            paths.env_file()
        self.assertEqual(
            "GB_ENV_FILE points to a file that does not exist. Check the path or remove the variable.",
            str(caught.exception),
        )

    def test_missing_flag_is_a_usage_error_with_the_2_5_text(self):
        with self.assertRaises(UsageError) as caught:
            paths.env_file(str(self.base / "missing.env"))
        self.assertIsInstance(caught.exception, ValueError)
        self.assertEqual("The file given in --env-file does not exist. Check the path.", str(caught.exception))

    def test_a_folder_is_not_reported_as_a_missing_file(self):
        with self.assertRaisesRegex(UsageError, "^--env-file points to a folder, not to a file"):
            paths.env_file(str(self.base))
        os.environ["GB_ENV_FILE"] = str(self.base)
        with self.assertRaisesRegex(UsageError, "^GB_ENV_FILE points to a folder, not to a file"):
            paths.env_file()

    def test_nothing_found_is_reported_not_silent(self):
        self.checkout_env.unlink()
        self.home_env.unlink()
        choice = paths.env_file()
        self.assertIsNone(choice.path)
        self.assertIsNone(choice.source)
        self.assertGreaterEqual(len(choice.searched), 1)
        self.assertIn(self.checkout_env, choice.searched)
        self.assertIn(self.home_env, choice.searched)

    def test_install_report_never_raises_on_a_bad_env_file(self):
        os.environ["GB_ENV_FILE"] = str(self.base / "missing.env")
        report = install_report.install_report()
        self.assertIn("error", report["env_file"])
        self.assertEqual("checkout", report["origin"])
        self.assertEqual(str(self.home), report["gb_home"])


class CliInvocationTests(unittest.TestCase):
    def setUp(self):
        paths.install.cache_clear()
        self.addCleanup(paths.install.cache_clear)

    def _wheel(self):
        tmp = tempfile.TemporaryDirectory()  # pylint: disable=consider-using-with  # cleaned up by addCleanup
        self.addCleanup(tmp.cleanup)
        return _fake_wheel(Path(tmp.name))

    def test_checkout_argv_runs_the_script(self):
        argv = paths.cli_argv()
        self.assertEqual([sys.executable, str(GB)], argv)
        done = subprocess.run(
            [*argv, "--version"], capture_output=True, text=True, encoding="utf-8", timeout=60, check=False
        )
        self.assertEqual(0, done.returncode, done.stderr)

    def test_wheel_argv_is_isolated_module_mode(self):
        with patch.object(paths, "install", return_value=self._wheel()):
            self.assertEqual([sys.executable, "-P", "-m", "getbrolls"], paths.cli_argv())

    def test_cli_argv_returns_a_fresh_list(self):
        first = paths.cli_argv()
        first.append("x")
        self.assertNotIn("x", paths.cli_argv())

    def test_checkout_prefix_is_byte_identical_on_posix(self):
        script = PurePosixPath("/opt/my skills/get-brolls/scripts/gb.py")  # the same text on every system
        with patch.object(paths, "_gb_script", return_value=script):
            self.assertEqual(f'python3 "{script}"', paths.cli_prefix_text("posix"))
            self.assertEqual(["python3", str(script)], paths.cli_command("posix"))

    def test_windows_prefix_uses_python(self):
        self.assertEqual(f'python "{GB}"', paths.cli_prefix_text("nt"))
        self.assertEqual(["python", str(GB)], paths.cli_command("nt"))

    def test_wheel_prefix_prefers_console_script(self):
        script = str(Path(sys.executable).parent / "getbrolls")
        with (
            patch.object(paths, "install", return_value=self._wheel()),
            patch.object(paths.shutil, "which", return_value=script),
        ):
            self.assertEqual(["getbrolls"], paths.cli_command("posix"))
            self.assertEqual("getbrolls", paths.cli_prefix_text("posix"))

    def test_wheel_prefix_falls_back_to_python_dash_m(self):
        fallback = [sys.executable, "-P", "-m", "getbrolls"]
        with patch.object(paths, "install", return_value=self._wheel()):
            with patch.object(paths.shutil, "which", return_value=None):
                self.assertEqual(fallback, paths.cli_command("posix"))
                self.assertEqual(
                    " ".join(paths.quote_arg(a, "posix") for a in fallback), paths.cli_prefix_text("posix")
                )
            # Another `getbrolls` on PATH (another installation) is not the one of this interpreter.
            with (
                tempfile.TemporaryDirectory() as tmp,
                patch.object(paths.shutil, "which", return_value=str(Path(tmp) / "getbrolls")),
            ):
                self.assertEqual(fallback, paths.cli_command("posix"))


class WindowsConsoleScriptTests(unittest.TestCase):
    """On Windows the `getbrolls.exe` on PATH may live far from the python (`uv tool`, for example):
    it counts when it is the file that started this process."""

    def setUp(self):
        paths.install.cache_clear()
        self.addCleanup(paths.install.cache_clear)
        tmp = Path(tempfile.mkdtemp(prefix="gb-nt-script-"))
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        self.bin = tmp / "bin"
        self.wheel = _fake_wheel(tmp)

    def command(self, which, argv0, os_name="nt"):
        with (
            patch.object(paths, "install", return_value=self.wheel),
            patch.object(paths.shutil, "which", return_value=str(which)),
            patch.object(paths.sys, "argv", [str(argv0)]),
        ):
            return paths.cli_command(os_name)

    def test_nt_accepts_the_console_script_that_started_this_process(self):
        exe = self.bin / "getbrolls.exe"
        self.assertEqual(["getbrolls"], self.command(exe, exe))
        self.assertEqual(["getbrolls"], self.command(exe, self.bin / "getbrolls"))

    def test_nt_refuses_a_console_script_that_did_not_start_this_process(self):
        other = self.bin / "other" / "getbrolls.exe"
        self.assertEqual([sys.executable, "-P", "-m", "getbrolls"], self.command(other, self.bin / "getbrolls.exe"))

    def test_posix_keeps_the_same_folder_rule(self):
        exe = self.bin / "getbrolls"
        self.assertEqual([sys.executable, "-P", "-m", "getbrolls"], self.command(exe, exe, os_name="posix"))


class QuotingTests(unittest.TestCase):
    CASES = ("a b", r"C:\Program Files\x y\gb.py", "it's", "", "ação", "tail\\", r"C:\a\b")

    def setUp(self):
        paths.install.cache_clear()
        self.addCleanup(paths.install.cache_clear)

    def test_round_trip_posix_and_nt(self):
        for os_name in ("posix", "nt"):
            prefix = paths.cli_command(os_name)
            for case in self.CASES:
                with self.subTest(os_name=os_name, case=case):
                    text = command_text(case, os_name=os_name)
                    self.assertEqual([case], split_command(text, os_name)[len(prefix) :])
            with self.subTest(os_name=os_name, case="all"):
                text = command_text(*self.CASES, os_name=os_name)
                self.assertEqual(list(self.CASES), split_command(text, os_name)[len(prefix) :])

    def test_a_double_quote_only_goes_where_a_terminal_keeps_it(self):
        text = command_text('say "hi"', os_name="posix")
        self.assertEqual('say "hi"', split_command(text, "posix")[-1])

    def test_nt_quotes_any_backslash_for_bash(self):
        self.assertEqual('"C:\\a\\b"', paths.quote_arg(r"C:\a\b", "nt"))
        self.assertEqual("plain-name_1.txt", paths.quote_arg("plain-name_1.txt", "nt"))
        self.assertEqual('""', paths.quote_arg("", "nt"))
        self.assertEqual('"tail\\\\"', paths.quote_arg("tail\\", "nt"))
        self.assertEqual('"say ?hi?"', paths.quote_arg('say "hi"', "nt"))

    def test_hint_runs_from_any_folder_with_its_arguments_quoted(self):
        self.assertEqual(command_text("doctor"), paths.cli_hint("doctor"))
        self.assertEqual(
            ["check", "--path", "/a b/it's"], suggested_argv(paths.cli_hint("check", "--path", "/a b/it's"))
        )
        with tempfile.TemporaryDirectory() as tmp, patch.object(paths, "install", return_value=_fake_wheel(Path(tmp))):
            self.assertEqual(paths.cli_prefix_text() + " doctor", paths.cli_hint("doctor"))
            self.assertTrue(paths.cli_hint("doctor").endswith("getbrolls doctor"))

    def test_installer_hint_by_origin(self):
        for system, script, start in (
            ("posix", "install.sh", "bash "),
            ("nt", "install.ps1", "powershell -ExecutionPolicy RemoteSigned -File "),
        ):
            with self.subTest(system=system), patch.object(paths, "_os_name", return_value=system):
                self.assertEqual(start + paths.quote_arg(str(ROOT / "scripts" / script)), paths.installer_hint())
        with tempfile.TemporaryDirectory() as tmp, patch.object(paths, "install", return_value=_fake_wheel(Path(tmp))):
            self.assertIn("getbrolls setup", paths.installer_hint())

    @unittest.skipIf(os.name == "nt", "a POSIX shell reads the command")
    def test_the_folder_name_of_the_checkout_is_never_read_as_a_command(self):
        root = Path("/a b/$(echo x)/`echo y`/it's")
        found = SimpleNamespace(origin="checkout", checkout_root=root)
        with patch.object(paths, "install", return_value=found):
            hint = paths.installer_hint()
        self.assertTrue(hint.startswith("bash "), hint)
        read = subprocess.run(
            ["/bin/sh", "-c", "printf %s " + hint.removeprefix("bash ")], capture_output=True, text=True, check=True
        )
        self.assertEqual(str(root / "scripts" / "install.sh"), read.stdout)


class BuildInfoTests(unittest.TestCase):
    def setUp(self):
        paths.install.cache_clear()
        self.addCleanup(paths.install.cache_clear)

    def test_build_info_names_the_checkout(self):
        info = install_report.build_info()
        self.assertEqual("checkout", info["origin"])
        self.assertEqual(str(ROOT), info["data_root"])
        self.assertEqual(".".join(map(str, sys.version_info[:3])), info["python"])

    def test_install_report_for_an_unknown_install_lists_every_file_as_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            pkg = Path(tmp) / "getbrolls"
            pkg.mkdir()
            with patch.object(paths, "install", return_value=paths.detect(pkg)):
                report = install_report.install_report()
        self.assertEqual("unknown", report["origin"])
        self.assertIsNone(report["data_root"])
        self.assertEqual(list(paths.REQUIRED_DATA), report["data_missing"])
        self.assertEqual({"venv": None, "tools": None}, report["runtime"]["shas"])


# The only owner of "where the installation lives". Outside it, each occurrence below is an exact
# line, with the reason; a new line that finds data or the CLI on its own breaks
# the wheel (the installed package has no `scripts/gb.py` and no folders above it).
LOCATOR_OWNER = "_paths.py"
LOCATOR_PATTERNS = ("parents[", "gb.py", "__file__")
LOCATOR_ALLOWLIST = {
    (
        "instagram_pairs.py",
        "_package_dir = Path(__file__).resolve().parent",
    ): "fallback of the script mode (`python3 scripts/getbrolls/instagram_pairs.py`): takes the folder "
    "of the package out of sys.path and imports the package itself; it does not locate data",
    (
        "sdk/api.py",
        '`[python, path/gb.py]` in a checkout or `[python, "-P", "-m", "getbrolls"]` in the installed',
    ): "docstring of `PluginApi.cli_argv`, which delegates to `_paths.cli_argv`",
    (
        "sdk/scaffold.py",
        "FOLDER = Path(__file__).resolve().parent.parent",
    ): "text of the test generated for the new plugin: it points to the folder of the plugin, not of getbrolls",
    (
        "sdk/plugin_digest.py",
        "# to its `__file__`) must not cost its memory/time on every command: past the",
    ): "comment about the loaded plugin",
    (
        "sdk/loader.py",
        "module.__file__ = str(entry_path)",
    ): "sets the `__file__` of the plugin module, does not read the one of getbrolls",
}


class LocatorGuardTests(unittest.TestCase):
    """Static guard: `parents[`, `gb.py` and `__file__` only in `_paths.py` or in the allowlist."""

    def test_only_paths_locates_the_install(self):
        package = ROOT / "scripts" / "getbrolls"
        seen, problems = set(), []
        for path in sorted(package.rglob("*.py")):
            rel = path.relative_to(package).as_posix()
            if rel == LOCATOR_OWNER:
                continue
            for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
                if not any(pattern in line for pattern in LOCATOR_PATTERNS):
                    continue
                key = (rel, line.strip())
                if key in LOCATOR_ALLOWLIST:
                    seen.add(key)
                else:
                    problems.append(f"{rel}:{number}: {line.strip()}")
        self.assertEqual([], problems, "use getbrolls._paths (or give the reason in LOCATOR_ALLOWLIST)")
        self.assertEqual(set(LOCATOR_ALLOWLIST), seen, "allowlist entry that no longer exists: remove it")

    def test_guard_catches_a_new_parents_lookup(self):
        line = 'ROOT = Path(__file__).resolve().parents[2] / "docs"'
        self.assertTrue(any(pattern in line for pattern in LOCATOR_PATTERNS))
        self.assertNotIn(("commands.py", line), LOCATOR_ALLOWLIST)


if __name__ == "__main__":
    unittest.main()
