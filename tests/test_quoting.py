"""No text of a project becomes a command of the terminal where somebody pastes the line that getbrolls suggests."""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import _isolation  # noqa: F401  (import effect: sets GB_HOME)  # pylint: disable=unused-import
from _cli import run_cli
from _paths import split_command
from test_brief import VALID

from getbrolls import _paths, quoting
from getbrolls.brief import beat_commands, validate_brief
from getbrolls.cli import build_parser
from getbrolls.guidance import command_for
from getbrolls.guidance_shots import link_for_command
from getbrolls.ledger import Ledger, validate_manifest
from getbrolls.models import candidate

# What ends the double quotes or runs inside them, in PowerShell, in cmd or in Git Bash.
HOSTILE = (
    "$(touch marker)",
    "`touch marker`",
    '"; touch marker; "',
    "\u201d; touch marker; \u201c",
    '" & touch marker & "',
    "${x:-$(touch marker)}",
    "one\ntouch marker\n",
    "one\r\ntouch marker\r\n",
    "$HOME and $env:SECRET",
    "%DATABASE_URL%",
    "%PATH:~0,3%",
    "a%b%ProgramFiles(x86)%",
    "tail\\",
    'tail\\"; touch marker; \\"',
    "again!touch",
    "again!\ngb.py?:1:h; touch marker #",
    "again!\u2028gb.py?:1:h; touch marker #",
    "$\n(touch marker)",
    "Wow!, (Wow!) Wow!; Wow!.",
    "\x03touch marker\x1b[2K",
)
KEPT = (
    "Olá! Custa 50% menos: R$ 20, à vista (só hoje).",
    "100% of the 5% that was left",
    "Rock & roll <live> | part 2^3, 'quoted' @home #1",
    "C:\\Users\\Ana Maria\\vídeo 1\\",
    "https://example.com/caf%C3%A9?a=1&b=2",
)


def _windows():
    return patch.object(_paths, "_os_name", return_value="nt")


class QuoteTests(unittest.TestCase):
    def test_on_windows_nothing_that_a_terminal_reads_is_left(self):
        with patch.dict(os.environ, {"DATABASE_URL": "secret"}):
            for value in HOSTILE:
                with self.subTest(value=value):
                    quoted = _paths.quote_arg(value, "nt")
                    inside = quoted.removeprefix('"').removesuffix('"')
                    self.assertNotRegex(inside, '["`\u201c\u201d\u201e\x00-\x1f]')
                    self.assertNotRegex(inside, r"\$[\w({?]")
                    self.assertNotRegex(inside, r"!(?![ =]|\Z)", "the history of Git Bash reads it")
                    self.assertNotRegex(inside, r"%[A-Za-z][\w()]*(?::[^%]*)?%")
                    self.assertEqual(value == "tail\\", _paths.quotes_keep(value, "nt"))

    def test_common_text_and_paths_stay_as_they_are(self):
        for value in KEPT:
            with self.subTest(value=value):
                self.assertTrue(_paths.quotes_keep(value, "nt"))
                self.assertEqual([value], split_command(_paths.quote_arg(value, "nt"), "nt"))

    @unittest.skipIf(os.name == "nt", "it needs a POSIX shell")
    def test_a_real_shell_runs_nothing_of_the_value(self):
        """Git Bash reads the line for Windows; `sh` reads the one for macOS and Linux."""
        for os_name in ("nt", "posix"):
            for value in HOSTILE + KEPT:
                with self.subTest(os_name=os_name, value=value), tempfile.TemporaryDirectory() as folder:
                    line = f"printf %s {_paths.quote_arg(value, os_name)}"
                    done = subprocess.run(["/bin/bash", "-c", line], cwd=folder, capture_output=True, check=False)
                    self.assertEqual((0, b""), (done.returncode, done.stderr))
                    self.assertEqual([], list(Path(folder).iterdir()), "the value ran a command")
                    if os_name == "posix":
                        shown = quoting.without_active(value, "?", windows=False)
                        self.assertEqual(shown, done.stdout.decode())

    def test_macos_and_linux_keep_everything_but_control_characters(self):
        for value in HOSTILE[:-1] + KEPT:
            with self.subTest(value=value):
                self.assertEqual("\r" not in value, _paths.quotes_keep(value, "posix"))
        self.assertFalse(_paths.quotes_keep(HOSTILE[-1], "posix"))

    def test_the_control_characters_that_leave_a_line_are_these_and_no_other(self):
        """Every one of them but the tab and the line break, which are safe between single quotes."""
        control = {*range(0x20), *range(0x7F, 0xA0)} - {0x09, 0x0A}
        every = [chr(code) for code in range(sys.maxunicode + 1)]
        gone = {ord(char) for char in every if quoting.without_active(char, "", windows=False) != char}
        self.assertEqual(control, gone)

    def test_the_two_letters_of_a_percent_form_count_only_as_the_name_of_a_real_variable(self):
        with patch.dict(os.environ, {"DB": "secret"}):
            self.assertTrue(_paths.quotes_keep("https://example.com/%C3%A9", "nt"))
            self.assertFalse(_paths.quotes_keep("https://example.com/%DB%80", "nt"))
        self.assertFalse(_paths.quotes_keep("https://example.com/%CD%BE", "nt"), "cmd makes up CD by itself")

    @unittest.skipIf(os.name == "nt", "it needs a POSIX shell")
    def test_the_history_of_an_interactive_terminal_runs_nothing(self):
        earlier = 'echo "C:/skills/get-brolls/scripts/gb.py"\n'
        for value in HOSTILE:
            with self.subTest(value=value), tempfile.TemporaryDirectory() as folder:
                script = f"{earlier}printf %s {_paths.quote_arg(value, 'nt')}\n"
                line = ["/bin/bash", "--norc", "--noprofile", "-i"]
                env = {**os.environ, "HISTFILE": "/dev/null", "PS1": ""}
                done = subprocess.run(
                    line, input=script.encode(), cwd=folder, capture_output=True, env=env, check=False
                )
                self.assertNotIn(b"event not found", done.stderr)
                self.assertEqual([], list(Path(folder).iterdir()), "the value ran a command")

    def test_a_value_that_zsh_reads_as_a_program_is_quoted(self):
        for value in ("=ls", "=word", "="):
            self.assertEqual(f"'{value}'", _paths.quote_arg(value, "posix"))
            self.assertEqual([value], split_command(_paths.quote_arg(value, "posix"), "posix"))
        self.assertEqual("a=b", _paths.quote_arg("a=b", "posix"))


class ProgramTests(unittest.TestCase):
    def prefix(self, script, os_name):
        with (
            patch.object(_paths, "_gb_script", return_value=script),
            patch.object(_paths, "_interpreter", return_value="python3"),
        ):
            return _paths.cli_prefix_text(os_name)

    def test_the_name_of_the_folder_of_the_program_is_not_read_by_the_terminal(self):
        plain = "/opt/it's fine/gb.py"
        self.assertEqual(f'python3 "{plain}"', self.prefix(plain, "posix"))
        for name in ("we$HOME ird", "ap`touch marker`p", "q $(touch marker) z", "wow!dir", 'a"b', "a\\b"):
            with self.subTest(name=name), tempfile.TemporaryDirectory() as folder:
                line = self.prefix(f"/x/{name}/gb.py", "posix").replace("python3", "printf %s", 1)
                self.assertEqual(["printf", "%s", f"/x/{name}/gb.py"], split_command(line, "posix"))
                if os.name != "nt":
                    done = subprocess.run(["/bin/bash", "-c", line], cwd=folder, capture_output=True, check=False)
                    self.assertEqual(f"/x/{name}/gb.py", done.stdout.decode())
                    self.assertEqual([], list(Path(folder).iterdir()), "the name ran a command")

    def test_on_windows_the_program_follows_the_rules_of_every_other_argument(self):
        plain = "C:\\Program Files\\100% mine, wow! ok\\gb.py"
        self.assertEqual(f'python3 "{plain}"', self.prefix(plain, "nt"))
        with patch.dict(os.environ, {"DATABASE_URL": "secret"}):
            for value in HOSTILE:
                script = f"C:\\{value}\\gb.py"
                if _paths.quotes_keep(script, "nt"):
                    continue
                with self.subTest(value=value):
                    self.assertEqual(f"python3 {_paths.quote_arg(script, 'nt')}", self.prefix(script, "nt"))

    def test_on_windows_a_package_out_of_the_path_starts_with_a_bare_name(self):
        """PowerShell reads a line that starts with a path in quotes as a text, not as a program."""
        with (
            patch.object(_paths, "_gb_script", return_value=None),
            patch.object(_paths, "_console_script_is_ours", return_value=False),
        ):
            with patch.object(_paths, "which", return_value=sys.executable):
                self.assertEqual("python -P -m getbrolls", _paths.cli_prefix_text("nt"))
                self.assertEqual(sys.executable, _paths.cli_command("posix")[0])
            for other in (None, "/another/python"):
                with patch.object(_paths, "which", return_value=other):
                    self.assertEqual(sys.executable, _paths.cli_command("nt")[0])


class SuggestedCommandTests(unittest.TestCase):
    def commands(self, **beat):
        with tempfile.TemporaryDirectory() as tmp:
            data = json.loads(json.dumps(VALID))
            data["beats"][0].update(beat)
            return beat_commands(tmp, validate_brief(data)[0]["beats"][0]["resolved"])

    def test_a_line_that_the_terminal_cannot_take_is_left_for_the_person(self):
        line = 'He said "$(touch marker)" and left'
        with _windows():
            commands = self.commands(narration=line)
        self.assertTrue(commands["preview"].endswith(" --narration NARRATION"), commands["preview"])
        self.assertIn('--query "He said (touch marker) and left"', commands["inspect"])
        for os_name, quoted in (("posix", "'A plain line'"), ("nt", '"A plain line"')):
            with patch.object(_paths, "_os_name", return_value=os_name):
                self.assertTrue(self.commands(narration="A plain line")["preview"].endswith(f" {quoted}"))

    def test_a_line_that_starts_with_a_hyphen_is_not_read_as_an_option(self):
        """A line of dialogue: the command that is suggested runs as written."""
        for os_name in ("posix", "nt"):
            for line in ("-hoje vamos falar", "-h", "--project=/etc", "- a line"):
                with self.subTest(os_name=os_name, line=line), patch.object(_paths, "_os_name", return_value=os_name):
                    commands = self.commands(narration=line)
                    step = command_for("inspect", "p", "local:x", query=line) or ""
                    preview = build_parser().parse_args(split_command(commands["preview"])[2:])
                    self.assertEqual(line, preview.narration)
                    for command in (commands["inspect"], step):
                        self.assertEqual(line, build_parser().parse_args(split_command(command)[2:]).query)

    def test_the_place_to_fill_in_is_never_recorded_as_the_line(self):
        with tempfile.TemporaryDirectory() as tmp:
            error = run_cli(
                "preview", "--candidate", "local:x", "--narration", "NARRATION", project=Path(tmp), expect=2
            )
        self.assertIn("NARRATION is a place to fill in", error["error"])

    def test_no_variable_of_the_machine_goes_into_the_address_of_a_link(self):
        host = "https://example.com"
        cases = {
            f"{host}/%DATABASE_URL%": f"{host}/%DA%54ABASE_URL%25",
            f"{host}/?q=%DB_PASSWORD%20": f"{host}/?q=%DB%5FPASSWORD%20",
            f"{host}/%C3%ADDRESS%20": f"{host}/%C3%AD%44RESS%20",
            f"{host}/caf%C3%A9.html": f"{host}/caf%C3%A9.html",
        }
        names = {"DATABASE_URL": "secret", "DB_PASSWORD": "secret", "ADDRESS": "secret"}
        with patch.dict(os.environ, names):
            for link, address in cases.items():
                with self.subTest(link=link):
                    self.assertEqual(address, link_for_command(link))
                    self.assertTrue(_paths.quotes_keep(address, "nt"))
        self.assertFalse(_paths.quotes_keep(link_for_command(f"{host}/%CD%") or "", "nt"))

    def test_a_range_is_quoted_too(self):
        command = command_for("preview", "p", "local:x", span=("1; touch marker", 2.5)) or ""
        self.assertEqual(["--start", "1; touch marker", "--end", "2.5"], split_command(command)[-4:])

    def test_a_value_that_holds_the_word_to_fill_in_stays_inside_its_quotes(self):
        """The id and the folder may hold the text of the template; only the real place gets the value."""
        text = "; touch marker #"
        words = ("--query NARRATION_OR_TARGET", "PUBLIC_URL", "--start 0 --end 5", "{query} {url} {start}")
        for os_name in ("posix", "nt"):
            for word in words:
                with (
                    self.subTest(os_name=os_name, word=word),
                    patch.object(_paths, "_os_name", return_value=os_name),
                ):
                    ident, project = f"local:x {word}{text}", f"/tmp/p {word}{text}"
                    inspect = split_command(command_for("inspect", project, ident, query=text) or "")
                    preview = split_command(command_for("preview", project, ident, span=(1, 2)) or "")
                    resolve = split_command(command_for("resolve", project, url="https://example.com/a") or "")
                    known = ["--project", project, "--candidate", ident]
                    self.assertEqual(["inspect", *known, "--query", text.strip()], inspect[-7:])
                    self.assertEqual(["preview", *known, "--start", "1", "--end", "2"], preview[-9:])
                    self.assertEqual(["--project", project, "--url", "https://example.com/a"], resolve[-4:])


class ManifestTimesTests(unittest.TestCase):
    def test_a_time_that_is_not_a_number_is_a_damaged_manifest(self):
        with tempfile.TemporaryDirectory() as tmp:
            ledger = Ledger(tmp)
            c = candidate("local", "one", "", "A cup")
            ledger.data["items"] = [c]
            validate_manifest(ledger.data)
            for place, field in ((c["segment"], "start_s"), (c["segment"], "end_s"), (c, "local_start_s")):
                for value in ("1; touch marker", "3", True, [1], float("nan"), float("inf"), 10**400):
                    with self.subTest(field=field, value=str(value)[:20]), patch.dict(place, {field: value}):
                        self.assertRaisesRegex(ValueError, "manifest", validate_manifest, ledger.data)
                with patch.dict(place, {field: 3}):
                    validate_manifest(ledger.data)


if __name__ == "__main__":
    unittest.main()
