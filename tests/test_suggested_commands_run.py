"""Every command that a message or a field suggests runs as written, from a folder that is not the checkout.

The shell reads the text exactly as the person would paste it: the program is the one of this installation, each
argument is quoted, and the project is the real one.
"""

import contextlib
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
import unittest.mock
from pathlib import Path

import _isolation  # noqa: F401  (import effect: sets GB_HOME)  # pylint: disable=unused-import
from _cli import run_cli
from _paths import CLI, CLI_ARGV, ROOT, WHEEL_MODE, suggested_argv

from getbrolls import _paths as paths
from getbrolls import labels, renamed

ODD_NAMES = ("plain", "old proj", "reviewer's", 'say "hi"')
MIGRATE = "To adopt layout 1 without moving anything: "


def in_shell(command, cwd):
    """The answer of `command`, pasted as it is in a shell whose current folder is `cwd`.

    On Windows the system itself splits the line, by the same rules that the quoting follows. The folder of this
    Python goes first on `PATH`: the `python3` of the line must be one that getbrolls accepts."""
    path = os.pathsep.join((str(Path(sys.executable).parent), os.environ.get("PATH", "")))
    done = subprocess.run(
        command if os.name == "nt" else ["/bin/sh", "-c", command],
        cwd=cwd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        env={**os.environ, "PATH": path},
        check=False,
    )
    assert done.returncode == 0, (command, done.stderr or done.stdout)
    return json.loads(done.stdout)


@unittest.skipIf(WHEEL_MODE, "the program of the checkout")
class PastedInAShellTests(unittest.TestCase):
    def setUp(self):
        # pylint: disable-next=consider-using-with
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.elsewhere = self.tmp / "elsewhere"
        self.elsewhere.mkdir()

    def odd_names(self):
        """The folder names that this system accepts."""
        return [name for name in ODD_NAMES if os.name != "nt" or '"' not in name]

    def test_init_on_an_old_project_suggests_a_migrate_that_runs(self):
        for name in self.odd_names():
            # From a folder beside it: on Windows, a path relative to another disk does not exist.
            with self.subTest(name=name), contextlib.chdir(self.elsewhere):
                project = self.tmp / name
                (project / "brolls").mkdir(parents=True)
                (project / "brolls" / "manifest.json").write_text('{"candidates": []}', encoding="utf-8")
                refused = run_cli("init", project=os.path.relpath(project), expect=1)
                self.assertTrue(refused["message"].startswith(f"{os.path.relpath(project)} is already"), refused)
                command = refused["message"].partition(MIGRATE)[2].removesuffix(".")
                self.assertEqual(
                    ["migrate", "--action", "plan", "--project", str(project)], suggested_argv(command), refused
                )
                self.assertEqual("plan", in_shell(command, self.elsewhere)["action"])

    def test_the_command_after_a_new_plugin_checks_it_in_a_folder_with_quotes(self):
        for name in self.odd_names():
            with self.subTest(name=name):
                parent = self.tmp / name
                parent.mkdir()
                made = run_cli("plugins", "--action", "new", "--kind", "command", "--id", "my_plug", "--path", parent)
                checked = in_shell(made["next"], self.elsewhere)
                self.assertEqual((True, "my_plug"), (checked["ok"], checked["id"]))

    def test_the_refusal_of_an_untrusted_profile_gives_the_two_commands_that_run(self):
        (self.elsewhere / "getbrolls.toml").write_text('cache_dir = "c"\n', encoding="utf-8")
        env = {**os.environ, "GB_PROFILE": ""}
        done = subprocess.run(
            [*CLI_ARGV, "providers"], cwd=self.elsewhere, env=env, capture_output=True, text=True, check=False
        )
        self.assertEqual(2, done.returncode, done.stderr)
        show, trust = re.findall(r"`([^`]+profile --action [a-z]+ --path [^`]+)`", json.loads(done.stderr)["error"])
        with unittest.mock.patch.dict(os.environ, {"GB_PROFILE": ""}):
            self.assertEqual("untrusted", in_shell(show, self.elsewhere)["profile"]["trust"])
            self.assertFalse(in_shell(trust, self.elsewhere)["trusted"])


class ProgramInMessagesTests(unittest.TestCase):
    def test_the_message_keeps_the_program_and_the_log_line_does_not(self):
        text = renamed.adopt_hint("--project", "my-video")
        self.assertIn(paths.cli_prefix_text(), labels.message_of(ValueError(text)))
        self.assertIn(paths.cli_prefix_text(), labels.reason(ValueError(text)))
        if not WHEEL_MODE:
            self.assertNotIn(str(ROOT), labels.for_log(text))
            self.assertNotIn(str(ROOT), labels.text(text))

    def test_another_path_next_to_the_program_still_goes_out_by_its_label(self):
        secret = str(Path(tempfile.gettempdir()) / "folder of the machine")
        message = labels.message_of(ValueError(f"{secret} is not readable; run {paths.cli_hint('doctor')}."))
        self.assertNotIn(secret, message)
        self.assertIn(paths.cli_hint("doctor"), message)

    def test_a_text_that_only_names_the_program_file_is_a_path_like_any_other(self):
        self.assertNotIn(str(CLI), labels.message_of(ValueError(f"could not read {CLI}")))
