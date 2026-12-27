"""`renamed`: a name that is gone is refused with a message that gives the new one, without an alias."""

import json
import subprocess
import unittest
from unittest.mock import patch

import _isolation  # noqa: F401  (import effect: sets GB_HOME)  # pylint: disable=unused-import
from _paths import (  # noqa: F401  (import effect: puts scripts/ on sys.path)  # pylint: disable=unused-import
    CLI_ARGV,
    ROOT,
)

from getbrolls import renamed, runtime
from getbrolls.errors import UsageError


class UsageTests(unittest.TestCase):
    def test_usage_names_the_old_and_the_new_and_is_a_usage_error(self):
        exc = renamed.usage("profile show", "profile --action show", reason="profile_positional", tail=" Only that.")
        self.assertIsInstance(exc, UsageError)
        self.assertEqual("`profile show` was renamed: it is now `profile --action show`. Only that.", str(exc))
        self.assertEqual("USAGE_ERROR", runtime.error_code_for(exc))


class UnavailableTests(unittest.TestCase):
    def test_a_name_with_no_replacement_yet_is_refused_without_naming_one(self):
        exc = renamed.unavailable("old thing", reason="r", tail=" Only x for now.")
        self.assertIsInstance(exc, UsageError)
        self.assertEqual("`old thing` was removed and has no replacement in this version. Only x for now.", str(exc))
        self.assertNotIn("it is now", str(exc))
        self.assertEqual("USAGE_ERROR", runtime.error_code_for(exc))

    def test_adopt_hint_names_migrate_as_adopting_not_converting(self):
        hint = renamed.adopt_hint("--project", "my-video")
        self.assertIn("migrate --action plan --project my-video", hint)
        self.assertNotIn("convert", hint)


class MessageTests(unittest.TestCase):
    def test_the_builders_are_pure_and_usage_uses_them(self):
        self.assertEqual("`a` was renamed: it is now `b`. T", renamed.message("a", "b", " T"))
        self.assertEqual("`a` was renamed: it is now `b`.", renamed.message_en("a", "b"))
        self.assertEqual(renamed.message("a", "b"), str(renamed.usage("a", "b", reason="r")))

    def test_refuse_logs_one_event_with_the_reason_only(self):
        found = renamed.Rename("old thing", "new thing", "some_reason", tail=" Hint.", suggestion="--x")
        with self.assertLogs("getbrolls", level="WARNING") as captured:
            exc = renamed.refuse(found)
        self.assertEqual("`old thing` was renamed: it is now `new thing`. Hint.", str(exc))
        self.assertEqual("USAGE_ERROR", runtime.error_code_for(exc))
        self.assertEqual(1, len(captured.records))
        text = captured.output[0]
        self.assertIn("event=renamed_refused", text)
        self.assertIn("reason=some_reason", text)
        self.assertNotIn("old thing", text)

    def test_refuse_at_parse_opens_the_log_read_only_and_closes_it(self):
        found = renamed.Rename("a", "b", "r")
        with patch.object(renamed.logs, "configure") as configure, patch.object(renamed.logs, "shutdown") as shutdown:
            exc = renamed.refuse_at_parse(found)
        self.assertEqual("`a` was renamed: it is now `b`.", str(exc))
        configure.assert_called_once_with(None, read_only=True)
        shutdown.assert_called_once_with()


class OldShapeTests(unittest.TestCase):
    def setUp(self):
        renamed.reset_old_shape_warnings()
        self.addCleanup(renamed.reset_old_shape_warnings)
        self.event = {"warnings": []}
        token = runtime.ACTIVE.set(self.event)
        self.addCleanup(runtime.ACTIVE.reset, token)

    def test_old_shape_warns_once_with_the_fix(self):
        renamed.old_shape(
            "assets/composicoes/ of the project", "Rename the folder `assets/composicoes/` to `assets/composicao/`."
        )
        renamed.old_shape("assets/composicoes/ of the project", "something else")
        self.assertEqual(1, len(self.event["warnings"]))
        warning = self.event["warnings"][0]
        self.assertEqual("OLD_SHAPE", warning["code"])
        self.assertIn("assets/composicoes/ of the project is in an old shape and is not read.", warning["message"])
        self.assertIn("Rename the folder `assets/composicoes/` to `assets/composicao/`.", warning["message"])
        self.assertNotIn("migrate", warning["message"])

    def test_each_place_warns_once_for_the_same_old_shape(self):
        renamed.old_shape("components/", "Hint.", where="/a")
        renamed.old_shape("components/", "Hint.", where="/b")
        renamed.old_shape("components/", "Hint.", where="/a")
        self.assertEqual(2, len(self.event["warnings"]))

    def test_a_call_with_no_active_event_does_not_silence_the_next(self):
        token = runtime.ACTIVE.set(None)
        try:
            renamed.old_shape("components/", "Hint.", where="/a")
        finally:
            runtime.ACTIVE.reset(token)
        self.assertEqual([], self.event["warnings"])
        renamed.old_shape("components/", "Hint.", where="/a")
        self.assertEqual(1, len(self.event["warnings"]))

    def test_reset_makes_the_same_old_shape_warn_again(self):
        renamed.old_shape("components/", "Hint.", where="/a")
        renamed.old_shape("components/", "Hint.", where="/a")
        self.assertEqual(1, len(self.event["warnings"]))
        renamed.reset_old_shape_warnings()
        renamed.old_shape("components/", "Hint.", where="/a")
        self.assertEqual(2, len(self.event["warnings"]))


def _init_line(*args):
    """`init` with `args`, without `--project`: (exit code, JSON from stderr)."""
    done = subprocess.run([*CLI_ARGV, "init", *args], capture_output=True, text=True, encoding="utf-8", check=False)
    return done.returncode, json.loads(done.stderr)


class InitTemplateAtParseTests(unittest.TestCase):
    """`init --template` is refused as renamed, even when the rest of the line is missing (`--project` or `--slug`)."""

    def test_the_rename_wins_over_the_missing_project(self):
        for line in (
            ["--template", "acme.foo@1", "--client", "acme", "--tema", "T"],
            ["--template=acme.foo@1", "--client", "acme", "--tema", "T"],
            ["--templ", "acme.foo@1", "--client", "acme", "--tema", "T"],
            ["--client", "acme", "--tema", "T", "--template", "acme.foo@1"],
        ):
            with self.subTest(line=line):
                code, found = _init_line(*line)
                self.assertEqual(2, code)
                self.assertEqual("USAGE_ERROR", found["error_code"])
                self.assertTrue(
                    found["error"].startswith("`init --template` was renamed: it is now `init --recipe RECIPE`")
                )
                self.assertIn("recipe --action list", found["error"])
                self.assertNotIn("migrate", found["error"])
                self.assertEqual("init", found["operation"])

    def test_a_short_prefix_is_the_tema_flag_and_never_names_the_removed_one(self):
        code, found = _init_line("--tem", "T", "--client", "acme", "--slug", "s")
        self.assertEqual(2, code)
        self.assertNotIn("--template", json.dumps(found))
        self.assertNotIn("ambiguous", found["error"])
        self.assertIn("--tema only applies with --recipe", found["error"])
