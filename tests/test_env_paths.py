"""Offline coverage for the optional GB_*_PATH tool pins."""

import json
import os
import re
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

# The skill's personal folder goes to a temp dir: no test touches ~/.getbrolls.
import _isolation  # noqa: F401  (import side effect: defines GB_HOME)  # pylint: disable=unused-import
from _cli import run_cli
from _paths import CLI_ARGV, ROOT

from getbrolls import _paths as paths
from getbrolls import bootstrap, config, env_loader, labels, media, profile, social
from getbrolls.errors import UsageError
from getbrolls.rules import load_rules

PATH_KEYS = config.PATH_KEYS


def clean_environ(**values):
    """Environment dict with every GB_*_PATH removed, plus the given overrides."""
    return {
        **{k: v for k, v in os.environ.items() if k not in PATH_KEYS},
        **values,
    }


def clean_env(**values):
    """Environment with every GB_*_PATH removed, plus the given overrides."""
    return patch.dict(os.environ, clean_environ(**values), clear=True)


def make_executable(directory, name):
    # Real path: the pins resolve symlinks, and /var is a symlink on macOS.
    path = Path(directory).resolve() / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR)
    return path


class DefaultsUnchangedTests(unittest.TestCase):
    def test_no_override_keeps_plain_tool_names(self):
        with clean_env():
            self.assertIsNone(config.executable_override("GB_FFMPEG_PATH"))
            self.assertIsNone(config.venv_override())
            self.assertEqual(config.tool_path("ffmpeg"), "ffmpeg")
            self.assertEqual(config.tool_path("ffprobe"), "ffprobe")
            self.assertEqual(config.tool_path("yt-dlp"), "yt-dlp")
            self.assertEqual(config.active_overrides(), {})

    def test_media_run_keeps_default_command(self):
        with clean_env(), patch("getbrolls.media.subprocess.run") as runner:
            runner.return_value = subprocess.CompletedProcess([], 0, stdout="{}")
            media.run(["ffprobe", "-v", "error"])
            self.assertEqual(runner.call_args[0][0], ["ffprobe", "-v", "error"])

    def test_local_ytdlp_keeps_venv_discovery(self):
        with clean_env(), tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            self.assertIsNone(social.local_ytdlp(root))
            binary = make_executable(root / ".venv/bin", "yt-dlp")
            self.assertEqual(social.local_ytdlp(root), binary)


class ExecutableOverrideTests(unittest.TestCase):
    def test_ffmpeg_and_ffprobe_pins_are_used(self):
        with tempfile.TemporaryDirectory() as d:
            ffmpeg = make_executable(d, "ffmpeg-pinned")
            ffprobe = make_executable(d, "ffprobe-pinned")
            with (
                clean_env(GB_FFMPEG_PATH=str(ffmpeg), GB_FFPROBE_PATH=str(ffprobe)),
                patch("getbrolls.media.subprocess.run") as runner,
            ):
                runner.return_value = subprocess.CompletedProcess([], 0, stdout="{}")
                media.run(["ffmpeg", "-v", "error"])
                self.assertEqual(runner.call_args[0][0][0], str(ffmpeg))
                media.run(["ffprobe", "-v", "error"])
                self.assertEqual(runner.call_args[0][0][0], str(ffprobe))

    def test_ytdlp_pin_wins_over_venv(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d).resolve() / "skill"
            make_executable(root / ".venv/bin", "yt-dlp")
            pinned = make_executable(Path(d) / "pinned", "yt-dlp")
            with clean_env(GB_YTDLP_PATH=str(pinned)):
                self.assertEqual(social.local_ytdlp(root), pinned)

    def test_missing_path_fails_naming_variable_and_path(self):
        missing = str(Path(tempfile.gettempdir()) / "gb-missing-ffmpeg")
        with clean_env(GB_FFMPEG_PATH=missing):
            with self.assertRaises(config.PinError) as caught:
                config.tool_path("ffmpeg")
            self.assertIn("GB_FFMPEG_PATH", str(caught.exception))
            self.assertIn(missing, caught.exception.note)

    @unittest.skipIf(os.name == "nt", "On Windows, the extension decides whether a file is executable.")
    def test_non_executable_path_fails(self):
        with tempfile.TemporaryDirectory() as d:
            plain = Path(d) / "ffprobe.txt"
            plain.write_text("nothing", encoding="utf-8")
            plain.chmod(0o644)
            with clean_env(GB_FFPROBE_PATH=str(plain)):
                with self.assertRaises(config.PinError) as caught:
                    config.tool_path("ffprobe")
                self.assertIn("GB_FFPROBE_PATH", str(caught.exception))
                self.assertIn(str(plain), caught.exception.note)

    def test_empty_value_behaves_as_unset(self):
        with clean_env(GB_FFMPEG_PATH="", GB_VENV_PATH="   "):
            self.assertEqual(config.tool_path("ffmpeg"), "ffmpeg")
            self.assertIsNone(config.venv_override())

    def test_relative_pin_resolves_to_an_absolute_path(self):
        with tempfile.TemporaryDirectory() as d:
            directory = Path(d).resolve()
            ffmpeg = make_executable(directory, "ffmpeg-pinned")
            cwd = Path.cwd()
            os.chdir(directory)
            try:
                with clean_env(GB_FFMPEG_PATH="ffmpeg-pinned"):
                    resolved = config.tool_path("ffmpeg")
            finally:
                os.chdir(cwd)
            self.assertEqual(str(ffmpeg), resolved)
            self.assertTrue(Path(resolved).is_absolute())

    def test_directory_pin_says_it_is_not_an_executable_file(self):
        with tempfile.TemporaryDirectory() as d:
            with clean_env(GB_FFMPEG_PATH=d), self.assertRaises(ValueError) as caught:
                config.tool_path("ffmpeg")
            msg = str(caught.exception)
            self.assertIn("is not an executable file", msg)
            self.assertNotIn("does not exist", msg)


class VenvOverrideTests(unittest.TestCase):
    def test_posix_layout(self):
        with tempfile.TemporaryDirectory() as d:
            venv = Path(d).resolve() / "shared-venv"
            binary = make_executable(venv / "bin", "yt-dlp")
            with clean_env(GB_VENV_PATH=str(venv)):
                self.assertEqual(social.local_ytdlp(Path(d) / "ignored"), binary)

    def test_windows_layout(self):
        # The Windows layout is probed by path, so it resolves on any host.
        for name in ("yt-dlp.exe", "yt-dlp"):
            with tempfile.TemporaryDirectory() as d:
                venv = Path(d).resolve() / "shared-venv"
                binary = make_executable(venv / "Scripts", name)
                with clean_env(GB_VENV_PATH=str(venv)):
                    self.assertEqual(social.local_ytdlp(Path(d) / "ignored"), binary)

    def test_pinned_venv_without_ytdlp_fails_instead_of_falling_back(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d).resolve() / "skill"
            make_executable(root / ".venv/bin", "yt-dlp")
            empty = Path(d).resolve() / "empty"
            empty.mkdir()
            with clean_env(GB_VENV_PATH=str(empty)), self.assertRaises(config.PinError) as caught:
                social.local_ytdlp(root)
            msg = caught.exception.note
            self.assertIn("GB_VENV_PATH", msg)
            self.assertIn(str(empty), msg)
            self.assertIn("yt-dlp", msg)

    def test_missing_directory_fails(self):
        missing = str(Path(tempfile.gettempdir()) / "gb-missing-venv")
        with clean_env(GB_VENV_PATH=missing):
            with self.assertRaises(config.PinError) as caught:
                social.local_ytdlp()
            self.assertIn("GB_VENV_PATH", str(caught.exception))
            self.assertIn(missing, caught.exception.note)

    def test_a_venv_without_ytdlp_says_what_to_do_and_hides_only_its_path(self):
        with tempfile.TemporaryDirectory() as d, clean_env(GB_VENV_PATH=d):
            with self.assertRaises(config.PinError) as caught:
                social.local_ytdlp()
            shown = labels.for_log(str(caught.exception))
            self.assertRegex(
                shown, "^GB_VENV_PATH: .+ does not contain yt-dlp .*Install yt-dlp in that venv or remove the"
            )
            self.assertNotIn(d, shown)


class EnvFileTests(unittest.TestCase):
    def test_env_file_supplies_tool_paths(self):
        with tempfile.TemporaryDirectory() as d:
            ffmpeg = make_executable(d, "ffmpeg-pinned")
            env_file = Path(d) / ".env"
            env_file.write_text("GB_FFMPEG_PATH=" + str(ffmpeg) + "\nGB_VENV_PATH=\n", encoding="utf-8")
            with clean_env():
                env_loader.load_env(env_file)
                self.assertEqual(os.environ["GB_FFMPEG_PATH"], str(ffmpeg))
                self.assertEqual(config.tool_path("ffmpeg"), str(ffmpeg))

    def test_process_environment_wins_over_env_file(self):
        with tempfile.TemporaryDirectory() as d:
            from_file = make_executable(d, "ffmpeg-file")
            from_process = make_executable(d, "ffmpeg-process")
            env_file = Path(d) / ".env"
            env_file.write_text("GB_FFMPEG_PATH=" + str(from_file) + "\n", encoding="utf-8")
            with clean_env(GB_FFMPEG_PATH=str(from_process)):
                env_loader.load_env(env_file)
                self.assertEqual(config.tool_path("ffmpeg"), str(from_process))


class EnvFileVocabularyTests(unittest.TestCase):
    def test_unknown_variable_names_itself_and_the_accepted_set(self):
        with tempfile.TemporaryDirectory() as d:
            env_file = Path(d) / ".env"
            env_file.write_text("GB_MADE_UP=1\n", encoding="utf-8")
            with self.assertRaises(ValueError) as raised:
                env_loader.load_env(env_file)
        msg = str(raised.exception)
        self.assertIn("GB_MADE_UP", msg)
        self.assertIn("GB_FONT_FILE", msg)
        self.assertIn("PEXELS_API_KEY", msg)

    def test_font_file_is_accepted_by_the_env_loader(self):
        with tempfile.TemporaryDirectory() as d:
            font = Path(d) / "font.ttf"
            font.write_text("fixture", encoding="utf-8")
            env_file = Path(d) / ".env"
            env_file.write_text(f"GB_FONT_FILE={font}\n", encoding="utf-8")
            environment = {k: v for k, v in os.environ.items() if k != "GB_FONT_FILE"}
            with patch.dict(os.environ, environment, clear=True):
                env_loader.load_env(env_file)
                self.assertEqual(str(font), os.environ["GB_FONT_FILE"])
        self.assertIn("GB_FONT_FILE", config.KEYS)


class DoctorReportTests(unittest.TestCase):
    def doctor(self, directory, **values):
        """doctor with a neutral `.env`: the developer's `.env` stays out of the test."""
        empty = Path(directory) / "empty.env"
        empty.write_text("", encoding="utf-8")
        done = subprocess.run(
            [*CLI_ARGV, "--env-file", str(empty), "doctor"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            env=clean_environ(**values),
            timeout=120,
            check=False,
        )
        payload = json.loads(done.stdout)
        # 4 is `doctor` saying that something required is missing, with the JSON on stdout.
        self.assertEqual(4 if payload["summary"]["missing"] else 0, done.returncode, done.stderr)
        return payload

    def test_doctor_without_override_reports_nothing(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(self.doctor(d)["tool_paths"], {})

    def test_doctor_reports_active_override(self):
        with tempfile.TemporaryDirectory() as d:
            ffmpeg = make_executable(d, "ffmpeg-pinned")
            payload = self.doctor(d, GB_FFMPEG_PATH=str(ffmpeg))
            self.assertEqual(payload["tool_paths"], {"GB_FFMPEG_PATH": str(ffmpeg.resolve())})
            self.assertTrue(payload["executables"]["ffmpeg"])

    def test_doctor_turns_an_invalid_pin_into_a_missing_entry(self):
        with tempfile.TemporaryDirectory() as d:
            missing = str(Path(d) / "gb-missing-ffmpeg")
            payload = self.doctor(d, GB_FFMPEG_PATH=missing)
            entry = next(e for e in payload["summary"]["missing"] if e["item"] == "GB_FFMPEG_PATH")
            self.assertIn(missing, entry["note"])
            self.assertEqual({}, payload["tool_paths"])

    def test_the_fix_of_a_wrong_pin_is_the_variable_and_not_the_installer(self):
        with tempfile.TemporaryDirectory() as d:
            for key in ("GB_VENV_PATH", "GB_FFMPEG_PATH", "GB_FFPROBE_PATH", "GB_YTDLP_PATH"):
                with self.subTest(key=key):
                    payload = self.doctor(d, **{key: str(Path(d) / "no such place")})
                    [entry] = [e for e in payload["summary"]["missing"] if e["item"] == key]
                    self.assertEqual(f"correct {key} or remove the variable", entry["fix"])
                    self.assertIn(str(Path(d) / "no such place"), entry["note"])
                    self.assertTrue(entry["note"].endswith("or remove the variable."), entry["note"])
                    for other in payload["summary"]["missing"]:
                        if other["item"] == "yt-dlp" and key in ("GB_VENV_PATH", "GB_YTDLP_PATH"):
                            self.assertEqual(entry["fix"], other["fix"])

    def test_doctor_and_setup_name_the_venv_pin_that_has_no_ytdlp(self):
        with tempfile.TemporaryDirectory() as d:
            payload = self.doctor(d, GB_VENV_PATH=d)
            missing = {entry["item"]: entry for entry in payload["summary"]["missing"]}
            self.assertIn("does not contain yt-dlp", missing["GB_VENV_PATH"]["note"])
            for item in ("GB_VENV_PATH", "yt-dlp"):
                self.assertEqual("correct GB_VENV_PATH or remove the variable", missing[item]["fix"])
            with clean_env(GB_HOME=str(Path(d) / "home"), GB_VENV_PATH=d):
                steps = {step["id"]: step for step in bootstrap.check()["steps"]}
            self.assertEqual([], steps["ytdlp"]["commands"])
            self.assertIn("does not contain yt-dlp", steps["ytdlp"]["note"])

    def test_the_error_of_a_wrong_pin_keeps_its_sentence_and_hides_only_the_path(self):
        with tempfile.TemporaryDirectory() as d:
            plain = Path(d) / "a tool.txt"
            plain.write_text("x", encoding="utf-8")
            for key, value, reason in (
                ("GB_FFPROBE_PATH", "/opt/no such/ffprobe", "does not exist. Point it to the right executable"),
                ("GB_FFPROBE_PATH", '/opt/a "b": c/ffprobe', "does not exist. Point it to the right executable"),
                ("GB_FFPROBE_PATH", d, "is not an executable file. Point it to the right executable"),
                ("GB_FFMPEG_PATH", "ffmpegg", "does not exist. Point it to the right executable"),
                ("GB_VENV_PATH", str(plain), "is not an existing folder. Point it to the .venv folder"),
            ):
                with self.subTest(key=key, value=value), patch.dict(os.environ, {key: value}):
                    with self.assertRaises(ValueError) as caught:
                        config.pin_override(key)
                    shown = labels.for_log(str(caught.exception))
                    self.assertRegex(shown, f"^{key}: .+ {reason} or remove the variable\\.$")
                    if "/" in value or "\\" in value:
                        self.assertNotIn(value, shown)

    def test_doctor_resolves_each_tool_to_an_absolute_executable(self):
        with tempfile.TemporaryDirectory() as d:
            ffmpeg = make_executable(d, "ffmpeg-pinned")
            payload = self.doctor(d, GB_FFMPEG_PATH=str(ffmpeg))
            resolved = payload["resolved"]
            for name in ("ffmpeg", "ffprobe", "yt-dlp"):
                self.assertIn(name, resolved)
            self.assertEqual(str(ffmpeg.resolve()), resolved["ffmpeg"])
            for name, path in resolved.items():
                if path is not None:
                    self.assertTrue(Path(path).is_absolute(), name)


class GbHomeTildeTests(unittest.TestCase):
    def test_gb_home_with_tilde_is_expanded(self):
        # Quoted in a `.env`, or coming from PowerShell, the `~` arrives raw: without expanding it, the
        # personal folder became `./~/x`, relative to the current folder.
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {"HOME": tmp, "USERPROFILE": tmp}):
            os.environ["GB_HOME"] = "~/x"
            self.assertEqual(Path(tmp) / "x", paths.gb_home())
            self.assertTrue(paths.gb_home().is_absolute())

    def test_gb_home_with_tilde_in_a_given_environment_is_expanded(self):
        # A raw `~` is also expanded in a `GB_HOME` read from an environment that is not the process's own (the
        # one of the profile activation): `trusted-profiles.json` lives in that personal folder.
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {"HOME": tmp, "USERPROFILE": tmp}):
            self.assertEqual(Path(tmp) / "x", profile.trust_home({"GB_HOME": "~/x"}))


# Preview variable → field of `config.settings()`.
PREVIEW_SETTINGS = {
    "GB_GIF_SCOPE": "scope",
    "GB_PREVIEW_MODE": "mode",
    "GB_GIF_WIDTH": "width",
    "GB_GIF_FPS": "fps",
    "GB_GIF_COLORS": "colors",
    "GB_GIF_MAX_MB": "max_mb",
    "GB_PREVIEW_MAX_SECONDS": "max_seconds",
    "GB_STATIC_FRAMES": "frames",
    "GB_SCAN_MAX_SECONDS": "scan_max_seconds",
}


class EmptySettingTests(unittest.TestCase):
    # `GB_GIF_WIDTH=` (empty) in a `.env` means the default, as `GB_LOG_LEVEL=` and `GB_CACHE_DIR=`
    # already did: an `int("")` broke every command.

    def test_empty_setting_means_default(self):
        unset = {k: v for k, v in os.environ.items() if k not in PREVIEW_SETTINGS}
        with patch.dict(os.environ, unset, clear=True):
            defaults = config.settings()
        for key, field in PREVIEW_SETTINGS.items():
            with self.subTest(key=key), patch.dict(os.environ, {**unset, key: ""}, clear=True):
                self.assertEqual(defaults[field], config.settings()[field])

    def test_a_blank_value_still_means_default_and_a_wrong_one_still_fails(self):
        with patch.dict(os.environ, {"GB_GIF_WIDTH": "  "}):
            self.assertEqual(360, config.settings()["width"])
        with patch.dict(os.environ, {"GB_GIF_WIDTH": "wide"}), self.assertRaises(ValueError):
            config.settings()


class DeclaredKeys(unittest.TestCase):
    """Every `GB_*` that the code reads must be in `config.KEYS` and in `.env.example`.

    A variable outside `KEYS` makes `load_env` refuse the whole `.env`: the person puts
    in the file the variable that the documentation promises and every command stops running.
    """

    # `_setting`/`integer` are the readers of the preview settings in `config.settings`.
    READER = re.compile(r'(?:os\.environ\.get|os\.getenv|os\.environ\[|_setting|integer)\(?"(GB_[A-Z0-9_]+)"')

    def _read_keys(self):
        found = {}
        for path in sorted((ROOT / "scripts" / "getbrolls").glob("*.py")):
            for key in self.READER.findall(path.read_text(encoding="utf-8")):
                found.setdefault(key, path.name)
        return found

    def test_every_gb_variable_the_code_reads_is_declared_in_keys(self):
        found = self._read_keys()
        self.assertTrue(found)
        self.assertLessEqual(set(PREVIEW_SETTINGS), set(found))
        undeclared = {
            key: where for key, where in found.items() if key not in config.KEYS and key not in config.PROCESS_ONLY_KEYS
        }
        self.assertEqual({}, undeclared)

    def test_every_declared_key_appears_in_the_env_example(self):
        example = (ROOT / ".env.example").read_text(encoding="utf-8")
        missing = [key for key in sorted(config.KEYS) if key not in example]
        self.assertEqual([], missing)

    SETTING = re.compile(r"^(# )?([A-Z][A-Z0-9_]*=.*)$")

    def _settings(self, name):
        """`KEY=value` lines of the example, in order, marking the commented ones."""
        lines = (ROOT / name).read_text(encoding="utf-8").splitlines()
        found = [self.SETTING.match(line) for line in lines]
        return [(bool(m.group(1)), m.group(2)) for m in found if m]

    def test_the_portuguese_example_only_differs_in_the_comments(self):
        """The two examples say the same thing in different languages: same keys,
        same order, same values and the same state (active or commented). A new
        variable in only one file is the mistake that this test exists to catch."""
        english = self._settings(".env.example")
        self.assertTrue(english)
        self.assertEqual(english, self._settings(".env.example.pt-BR"))

    def test_both_examples_name_both_log_files_gb_log_level_controls(self):
        for name in (".env.example", ".env.example.pt-BR"):
            with self.subTest(example=name):
                text = (ROOT / name).read_text(encoding="utf-8")
                self.assertIn("brolls/getbrolls.log", text)
                self.assertIn("$GB_HOME/logs/getbrolls.log", text)

    def test_both_examples_load_as_they_are(self):
        for name in (".env.example", ".env.example.pt-BR"):
            with self.subTest(example=name), patch.dict(os.environ, {}, clear=False):
                env_loader.load_env(ROOT / name)

    def test_gb_profile_in_a_dot_env_is_refused(self):
        for key in ("GB_PROFILE", "GB_PROFILE_SHA256"):
            with self.subTest(key=key), tempfile.TemporaryDirectory() as tmp:
                env_file = Path(tmp) / ".env"
                env_file.write_text(f"{key}=off\n", encoding="utf-8")
                with patch.dict(os.environ, {}, clear=False), self.assertRaises(UsageError) as caught:
                    env_loader.load_env(env_file)
                self.assertIn("only works in the process environment", str(caught.exception))

    def test_gb_brief_file_in_a_dot_env_does_not_break_every_command(self):
        with tempfile.TemporaryDirectory() as tmp:
            env_file = Path(tmp) / ".env"
            env_file.write_text("GB_BRIEF_FILE=\nGB_SCAN_MAX_SECONDS=120\n", encoding="utf-8")
            with patch.dict(os.environ, {}, clear=False):
                env_loader.load_env(env_file)


class BriefAndRulesOutsideTheProjectTests(unittest.TestCase):
    """`GB_BRIEF_FILE`/`GB_RULES_FILE` can live anywhere on the machine."""

    def test_init_brief_creates_the_parent_dirs_of_an_outside_path(self):
        with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryDirectory() as vault:
            # Outside the project and with two folders that do not exist yet.
            target = (Path(vault) / "clients" / "acme" / "reel-01.md").resolve()
            result = run_cli("init-brief", "--project", tmp, env={"GB_BRIEF_FILE": str(target)})
            self.assertEqual(str(target), result["brief"])
            self.assertTrue(target.is_file())
            # Nothing was created in the project folder: the file that counts is the one pointed to.
            self.assertFalse((Path(tmp) / "BRIEF.md").exists())
            # And `brief` reads exactly that file.
            report = run_cli("brief", "--project", tmp, env={"GB_BRIEF_FILE": str(target)})
            self.assertTrue(report["beats"])

    def test_init_rules_always_writes_the_project_file_not_gb_rules_file(self):
        with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryDirectory() as vault:
            layer = (Path(vault) / "layer" / "RULES.md").resolve()
            layer.parent.mkdir(parents=True)
            layer.write_text(
                (ROOT / "docs" / "RULES.md").read_text(encoding="utf-8"),
                encoding="utf-8",
            )
            result = run_cli("init-rules", "--project", tmp, env={"GB_RULES_FILE": str(layer)})
            self.assertEqual(str(Path(tmp) / "RULES.md"), result["rules"])
            self.assertEqual(
                (ROOT / "docs" / "RULES.md").read_text(encoding="utf-8"),
                (Path(tmp) / "RULES.md").read_text(encoding="utf-8"),
            )
            self.assertTrue((Path(tmp) / "RULES.md").is_file())

    def test_a_missing_gb_rules_file_fails_naming_the_variable(self):

        with tempfile.TemporaryDirectory() as tmp:
            missing = str(Path(tmp) / "not" / "there" / "RULES.md")
            with patch.dict(os.environ, {"GB_RULES_FILE": missing}), self.assertRaises(ValueError) as caught:
                load_rules(tmp)
            self.assertIn("GB_RULES_FILE", str(caught.exception))

    def test_a_missing_gb_brief_file_fails_naming_the_variable(self):
        with tempfile.TemporaryDirectory() as tmp:
            missing = str(Path(tmp) / "not" / "there" / "BRIEF.md")
            error = run_cli("brief", "--project", tmp, env={"GB_BRIEF_FILE": missing}, expect=1)
            self.assertIn("GB_BRIEF_FILE", error["error"])


if __name__ == "__main__":
    unittest.main()
