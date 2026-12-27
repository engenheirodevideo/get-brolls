"""`gb x`: namespaced plugin commands, read-only access to the project and isolated failure."""

import os
import shutil
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import _isolation  # noqa: F401  (import effect: sets GB_HOME)  # pylint: disable=unused-import
from _cli import run_cli
from _offline import OFFLINE_YTDLP
from _paths import command_text, suggested_argv
from _plugin_pins import pin_plugins
from test_sdk_loader import MANIFEST, LoaderTestCase

from getbrolls.sdk import plugin_commands

COMMAND_MANIFEST = {**MANIFEST, "contributes": {"commands": ["count", "crash", "listing", "peek"]}}

COMMAND_CODE = """
def count(args, ctx):
    items = ctx.candidates()
    for item in items:
        item["approval"] = {"status": "approved"}
    return {"plugin": ctx.plugin_id, "candidates": len(items), "args": args, "brief": ctx.brief()}


def crash(args, ctx):
    raise RuntimeError("it went wrong in the plugin")


def listing(args, ctx):
    return [1, 2]


def peek(args, ctx):
    return {"ok": ctx.candidates()[0]["approval"]["status"]}


def register(api):
    api.command("count", count, "Counts the candidates of the project")
    api.command("crash", crash, "Always fails")
    api.command("listing", listing, "Returns a list, not an object")
    api.command("peek", peek, "Reads the project again after another command")
"""


class PluginCommandCliTests(LoaderTestCase):
    def setUp(self):
        super().setUp()
        self.install(COMMAND_MANIFEST, code=COMMAND_CODE)
        self.project = Path(tempfile.mkdtemp(prefix="gb-project-"))
        self.addCleanup(shutil.rmtree, self.project, ignore_errors=True)

    def env(self):
        pin_plugins("demo")
        return {"GB_HOME": str(self.home), "GB_PLUGINS": "demo"}

    def test_list_shows_the_help_that_each_command_registers(self):
        out = run_cli("x", "--list", env=self.env())
        self.assertEqual(
            {
                "plugin": "demo",
                "command": "count",
                "help": "Counts the candidates of the project",
                "run": command_text("x", "demo", "count"),
            },
            out["commands"][0],
        )
        self.assertEqual("Always fails", out["commands"][1]["help"])

    def test_list_keeps_the_commands_of_a_plugin_that_does_not_load(self):
        broken = COMMAND_CODE + "\nraise SystemExit('does not load')\n"
        self.install(COMMAND_MANIFEST, code=broken)
        out = run_cli("x", "--list", env=self.env())
        self.assertEqual(
            [["x", "demo", name] for name in ("count", "crash", "listing", "peek")],
            [suggested_argv(row["run"]) for row in out["commands"]],
        )
        self.assertEqual({None}, {row["help"] for row in out["commands"]})

    def test_command_returns_json_and_reads_the_project_by_copy(self):
        run_cli(
            "resolve",
            "--url",
            "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
            project=self.project,
            env={**self.env(), **OFFLINE_YTDLP},
        )
        out = run_cli("x", "demo", "count", "--arg", "name=reviewer team", project=self.project, env=self.env())
        self.assertEqual("demo", out["plugin"])
        self.assertEqual(
            {"plugin": "demo", "candidates": 1, "args": {"name": "reviewer team"}, "brief": None}, out["result"]
        )
        again = run_cli("x", "demo", "peek", project=self.project, env=self.env())
        self.assertEqual({"ok": "pending"}, again["result"])

    def test_command_without_project_sees_nothing(self):
        out = run_cli("x", "demo", "count", env=self.env())
        self.assertEqual(0, out["result"]["candidates"])

    def test_read_only_command_does_not_create_the_project_tree(self):
        run_cli("x", "demo", "count", project=self.project, env=self.env())
        self.assertFalse((self.project / "brolls").exists())

    def test_failing_command_is_exit_1_with_the_plugin_id(self):
        err = run_cli("x", "demo", "crash", expect=1, env=self.env())
        self.assertIn("Plugin demo", err["error"])
        self.assertIn("RuntimeError", err["error"])
        self.assertNotEqual("INTERNAL_ERROR", err.get("error_code"))

    def test_non_object_result_is_refused(self):
        err = run_cli("x", "demo", "listing", expect=1, env=self.env())
        self.assertIn("JSON object", err["error"])

    def test_unknown_command_and_disabled_plugin_are_named(self):
        err = run_cli("x", "demo", "missing", expect=1, env=self.env())
        self.assertIn("x --list", err["error"])
        run_cli("plugins", "--action", "disable", "--id", "demo", env={"GB_HOME": str(self.home)})
        err = run_cli("x", "demo", "count", expect=1, env={"GB_HOME": str(self.home)})
        self.assertIn("disabled", err["error"])

    def test_bad_args_are_refused(self):
        for bad in (("--arg", "no_equals"), ("--arg", "Key=1"), ("--arg", "a=1", "--arg", "a=2")):
            with self.subTest(bad=bad):
                run_cli("x", "demo", "count", *bad, expect=2, env=self.env())
        run_cli("x", expect=2, env=self.env())


class PluginCommandLoggingTests(LoaderTestCase):
    def args(self, name, *pairs):
        return SimpleNamespace(list=False, plugin_id="demo", plugin_command=name, project=None, arg=list(pairs))

    def test_success_and_failure_are_logged_without_values(self):
        self.install(COMMAND_MANIFEST, code=COMMAND_CODE)
        pin_plugins("demo")
        with (
            patch.dict(os.environ, {"GB_PLUGINS": "demo"}),
            self.assertLogs("getbrolls.sdk", level="INFO") as cm,
        ):
            plugin_commands.run(self.args("count", "token=secret"))
            with self.assertRaises(ValueError):
                plugin_commands.run(self.args("crash"))
        joined = "\n".join(cm.output)
        self.assertIn("event=plugin_command", joined)
        self.assertIn("command=count", joined)
        self.assertIn("args=1", joined)
        self.assertIn("event=plugin_call_failed", joined)
        self.assertNotIn("secret", joined)
        self.assertNotIn("went wrong", joined)

    def test_parse_pairs(self):
        self.assertEqual({"a": "1", "b": "x=y"}, plugin_commands.parse_pairs(["a=1", "b=x=y"]))
        self.assertEqual({}, plugin_commands.parse_pairs(None))


class ArgParsingNeverEchoesTheValueTests(unittest.TestCase):
    """An invalid `--arg` never echoes the raw pair or the value:
    a mistyped `--arg` (without `--arg`, or as `=value`) can carry a
    secret pasted where the key should be."""

    def test_missing_equals_sign_does_not_echo_the_pair(self):
        with self.assertRaises(ValueError) as ctx:
            plugin_commands.parse_pairs(["s3cr3t"])
        message = str(ctx.exception)
        self.assertNotIn("s3cr3t", message)
        self.assertIn("NAME=VALUE; the '=' is missing", message)

    def test_empty_key_does_not_echo_the_value(self):
        with self.assertRaises(ValueError) as ctx:
            plugin_commands.parse_pairs(["=s3cr3t"])
        message = str(ctx.exception)
        self.assertNotIn("s3cr3t", message)
        self.assertIn("NAME=VALUE; the name is empty", message)

    def test_invalid_key_charset_does_not_echo_the_value(self):
        with self.assertRaises(ValueError) as ctx:
            plugin_commands.parse_pairs(["Key=s3cr3t"])
        self.assertNotIn("s3cr3t", str(ctx.exception))


class PluginNameValidationTests(unittest.TestCase):
    """An id/name outside the charset `^[a-z][a-z0-9_]{1,31}$` is
    refused BEFORE `get_registry()`, which builds the registry of the enabled
    plugins and really runs `register()` on the first query of the process."""

    def args(self, plugin_id, command):
        return SimpleNamespace(list=False, plugin_id=plugin_id, plugin_command=command, project=None, arg=None)

    def test_invalid_plugin_id_never_touches_the_registry(self):
        with patch("getbrolls.sdk.plugin_commands.get_registry") as mocked, self.assertRaises(ValueError) as ctx:
            plugin_commands.run(self.args("../../etc", "foo"))
        mocked.assert_not_called()
        message = str(ctx.exception)
        self.assertIn("id is not valid", message)
        self.assertNotIn("../../etc", message)

    def test_invalid_command_name_never_touches_the_registry(self):
        with patch("getbrolls.sdk.plugin_commands.get_registry") as mocked, self.assertRaises(ValueError) as ctx:
            plugin_commands.run(self.args("demo", "../../../etc/passwd"))
        mocked.assert_not_called()
        message = str(ctx.exception)
        self.assertIn("The command name is not valid", message)
        self.assertNotIn("passwd", message)


ISOLATION_MANIFEST = {
    **MANIFEST,
    "id": "isolated",
    "contributes": {
        "commands": [
            "hostile",
            "blow_up",
            "generator",
            "nan",
            "dict_exit",
            "dict_runtime",
            "meta_boom",
            "meta_leak",
            "escape_base",
            "big",
            "weird_name_exit",
            "weird_name_leak",
            "genexit",
            "deep",
        ]
    },
}

ISOLATION_CODE = """
class Hostile(Exception):
    def __str__(self):
        raise SystemExit(0)


def hostile(args, ctx):
    raise Hostile("secret-that-should-not-appear")


def blow_up(args, ctx):
    raise SystemExit("left-the-plugin")


def generator(args, ctx):
    return (x for x in [1, 2])


def nan(args, ctx):
    return {"value": float("nan")}


class DictExitDuringDump(dict):
    def items(self):
        raise SystemExit(0)


def dict_exit(args, ctx):
    return DictExitDuringDump({"a": 1})


class DictRuntimeDuringDump(dict):
    def items(self):
        raise RuntimeError("SECRET2")


def dict_runtime(args, ctx):
    return DictRuntimeDuringDump({"a": 1})


class _MetaBoom(type):
    @property
    def __name__(cls):
        raise SystemExit(0)


class ExcMetaBoom(Exception, metaclass=_MetaBoom):
    pass


def meta_boom(args, ctx):
    raise ExcMetaBoom("should-not-appear-meta-boom")


class _MetaLeak(type):
    @property
    def __name__(cls):
        return "SECRET3"


class ExcMetaLeak(Exception, metaclass=_MetaLeak):
    pass


def meta_leak(args, ctx):
    raise ExcMetaLeak("should-not-appear-meta-leak")


class Fugitive(BaseException):
    pass


def escape_base(args, ctx):
    raise Fugitive("should-not-appear-escape-base")


def big(args, ctx):
    return {"items": ["x" * 1000 for _ in range(2000)]}


class _WeirdNameStr(str):
    def __format__(self, spec):
        raise SystemExit(0)


ExcWeirdNameExit = type(_WeirdNameStr("BoomExit"), (Exception,), {})


def weird_name_exit(args, ctx):
    raise ExcWeirdNameExit("should-not-appear-weird-name-exit")


class _WeirdNameLeakStr(str):
    def __format__(self, spec):
        return "SECRET7"


ExcWeirdNameLeak = type(_WeirdNameLeakStr("BoomLeak"), (Exception,), {})


def weird_name_leak(args, ctx):
    raise ExcWeirdNameLeak("should-not-appear-weird-name-leak")


def genexit(args, ctx):
    raise GeneratorExit("should-not-propagate-raw")


def deep(args, ctx):
    value = "end"
    for _ in range(200):
        value = [value]
    return {"nested": value}


def register(api):
    api.command("hostile", hostile, "Raises an exception with a hostile __str__")
    api.command("blow_up", blow_up, "Exits through SystemExit")
    api.command("generator", generator, "Returns a generator, not serializable")
    api.command("nan", nan, "Returns NaN, not allowed in JSON")
    api.command("dict_exit", dict_exit, "Returns a dict whose items() exits through SystemExit")
    api.command("dict_runtime", dict_runtime, "Returns a dict whose items() raises RuntimeError")
    api.command("meta_boom", meta_boom, "Raises an exception whose metaclass __name__ exits through SystemExit")
    api.command("meta_leak", meta_leak, "Raises an exception whose metaclass __name__ returns arbitrary text")
    api.command("escape_base", escape_base, "Raises BaseException directly (not Exception, not SystemExit)")
    api.command("big", big, "Returns a result larger than the JSON limit")
    api.command(
        "weird_name_exit", weird_name_exit, "The class name is a str subclass whose __format__ exits through SystemExit"
    )
    api.command(
        "weird_name_leak",
        weird_name_leak,
        "The class name is a str subclass whose __format__ returns arbitrary text",
    )
    api.command("genexit", genexit, "Raises GeneratorExit directly")
    api.command("deep", deep, "Returns a result nested beyond the depth limit")
"""


class PluginFailureIsolationTests(LoaderTestCase):
    """A hostile `__str__`, SystemExit and a return value that is not
    serializable (generator, NaN) never escape raw: they are isolated in a plugin of their own
    (`isolated`) so as not to touch the existing assertions of `COMMAND_MANIFEST`."""

    def setUp(self):
        super().setUp()
        self.install(ISOLATION_MANIFEST, code=ISOLATION_CODE)

    def args(self, name):
        return SimpleNamespace(list=False, plugin_id="isolated", plugin_command=name, project=None, arg=None)

    def test_hostile_str_never_runs_and_message_carries_only_the_type(self):
        pin_plugins("isolated")
        with patch.dict(os.environ, {"GB_PLUGINS": "isolated"}), self.assertRaises(ValueError) as ctx:
            plugin_commands.run(self.args("hostile"))
        message = str(ctx.exception)
        self.assertIn("Plugin isolated", message)
        self.assertIn("Hostile", message)
        self.assertNotIn("secret-that-should-not-appear", message)

    def test_system_exit_from_handler_is_isolated_and_logged(self):
        pin_plugins("isolated")
        with (
            patch.dict(os.environ, {"GB_PLUGINS": "isolated"}),
            self.assertLogs("getbrolls.sdk", level="WARNING") as cm,
            self.assertRaises(ValueError) as ctx,
        ):
            plugin_commands.run(self.args("blow_up"))
        self.assertIn("SystemExit", str(ctx.exception))
        joined = "\n".join(cm.output)
        self.assertIn("event=plugin_call_failed", joined)
        self.assertIn("error=SystemExit", joined)
        self.assertNotIn("left-the-plugin", joined)

    def test_generator_result_is_refused_as_not_json(self):
        pin_plugins("isolated")
        with patch.dict(os.environ, {"GB_PLUGINS": "isolated"}), self.assertRaises(ValueError) as ctx:
            plugin_commands.run(self.args("generator"))
        self.assertIn("JSON object", str(ctx.exception))

    def test_nan_result_is_refused_as_not_json(self):
        pin_plugins("isolated")
        with patch.dict(os.environ, {"GB_PLUGINS": "isolated"}), self.assertRaises(ValueError) as ctx:
            plugin_commands.run(self.args("nan"))
        self.assertIn("JSON object", str(ctx.exception))

    def test_dict_result_raising_runtime_error_during_serialization_hides_the_message(self):
        # The message never echoes the text of the third-party exception.
        pin_plugins("isolated")
        with patch.dict(os.environ, {"GB_PLUGINS": "isolated"}), self.assertRaises(ValueError) as ctx:
            plugin_commands.run(self.args("dict_runtime"))
        message = str(ctx.exception)
        self.assertIn("JSON object", message)
        self.assertNotIn("SECRET2", message)

    def test_dict_result_raising_system_exit_during_serialization_is_isolated(self):
        # The JSON round trip (not only the call of the handler)
        # also has to isolate BaseException from third-party code: here, the
        # `.items()` of a third-party dict running during `json.dumps`.
        pin_plugins("isolated")
        with patch.dict(os.environ, {"GB_PLUGINS": "isolated"}), self.assertRaises(ValueError) as ctx:
            plugin_commands.run(self.args("dict_exit"))
        self.assertIn("JSON object", str(ctx.exception))

    def test_metaclass_name_raising_system_exit_never_runs_the_hostile_property(self):
        # `type(exc).__name__` can run plugin code
        # (a metaclass with `__name__` as a property); the safe read uses the
        # raw descriptor of `type` and never invokes the hostile property, so its
        # `SystemExit` never fires, and the true name (not the message
        # of the plugin) is still safe to show.
        pin_plugins("isolated")
        with (
            patch.dict(os.environ, {"GB_PLUGINS": "isolated"}),
            self.assertLogs("getbrolls.sdk", level="WARNING") as cm,
            self.assertRaises(ValueError) as ctx,
        ):
            plugin_commands.run(self.args("meta_boom"))
        message = str(ctx.exception)
        self.assertIn("Plugin isolated", message)
        self.assertIn("ExcMetaBoom", message)
        self.assertNotIn("should-not-appear", message)
        joined = "\n".join(cm.output)
        self.assertIn("event=plugin_call_failed", joined)
        self.assertIn("error=ExcMetaBoom", joined)
        self.assertNotIn("should-not-appear", joined)

    def test_metaclass_name_returning_arbitrary_text_is_not_trusted(self):
        # The safe read never invokes the property of the
        # metaclass: the arbitrary text that it would return ("SECRET3") never
        # reaches the message; the true name of the type shows up instead.
        pin_plugins("isolated")
        with patch.dict(os.environ, {"GB_PLUGINS": "isolated"}), self.assertRaises(ValueError) as ctx:
            plugin_commands.run(self.args("meta_leak"))
        message = str(ctx.exception)
        self.assertNotIn("SECRET3", message)
        self.assertIn("ExcMetaLeak", message)

    def test_base_exception_subclass_never_escapes_raw(self):
        # A class that inherits BaseException directly (not
        # Exception, not SystemExit) must not escape as a raw traceback.
        pin_plugins("isolated")
        with (
            patch.dict(os.environ, {"GB_PLUGINS": "isolated"}),
            self.assertLogs("getbrolls.sdk", level="WARNING") as cm,
            self.assertRaises(ValueError) as ctx,
        ):
            plugin_commands.run(self.args("escape_base"))
        message = str(ctx.exception)
        self.assertIn("Plugin isolated", message)
        self.assertIn("Fugitive", message)
        self.assertNotIn("should-not-appear", message)
        joined = "\n".join(cm.output)
        self.assertIn("event=plugin_call_failed", joined)
        self.assertIn("error=Fugitive", joined)

    def test_oversized_result_is_refused(self):
        # A result larger than the
        # JSON limit is refused, not written whole to stdout/diagnostics,
        # and the message is the exact one (the old math `1_000_000 // (1024*1024)`
        # gave "> 0 MB"; the limit is now an exact multiple of 1024*1024).
        pin_plugins("isolated")
        with patch.dict(os.environ, {"GB_PLUGINS": "isolated"}), self.assertRaises(ValueError) as ctx:
            plugin_commands.run(self.args("big"))
        self.assertEqual(
            "Plugin isolated: the command big returned a result that is too large (> 1 MB of JSON).",
            str(ctx.exception),
        )

    def test_deeply_nested_result_is_refused_by_depth_not_size(self):
        # Narrow and deep nesting (200 levels)
        # fits easily under the compact size limit, but it would blow up when
        # indented (what the CLI really writes): the depth limit
        # refuses it fast, without ever building the large output.
        pin_plugins("isolated")
        with patch.dict(os.environ, {"GB_PLUGINS": "isolated"}), self.assertRaises(ValueError) as ctx:
            plugin_commands.run(self.args("deep"))
        self.assertEqual(
            "Plugin isolated: the command deep returned a result with too many levels of nesting (> 64 levels).",
            str(ctx.exception),
        )

    def test_class_name_that_is_a_str_subclass_raising_system_exit_falls_back(self):
        # `isinstance(name, str)` accepts a SUBCLASS of
        # str: CPython keeps that instance as the real name of the class. A
        # hostile subclass that overrides __format__ must not fire (a silent
        # exit 0) or be repeated: `type(name) is not str` goes to the fallback
        # BEFORE any formatting touches the hostile object.
        pin_plugins("isolated")
        with (
            patch.dict(os.environ, {"GB_PLUGINS": "isolated"}),
            self.assertLogs("getbrolls.sdk", level="WARNING") as cm,
            self.assertRaises(ValueError) as ctx,
        ):
            plugin_commands.run(self.args("weird_name_exit"))
        message = str(ctx.exception)
        self.assertIn("Plugin isolated", message)
        self.assertIn("Exception", message)
        self.assertNotIn("should-not-appear", message)
        joined = "\n".join(cm.output)
        self.assertIn("event=plugin_call_failed", joined)
        self.assertIn("error=Exception", joined)
        self.assertNotIn("should-not-appear", joined)

    def test_class_name_that_is_a_str_subclass_returning_arbitrary_text_is_not_trusted(self):
        # The same protection when the hostile __format__ does not
        # raise, and only returns different text ("SECRET7"): it never reaches
        # the message/log either; the safe fallback shows up instead.
        pin_plugins("isolated")
        with patch.dict(os.environ, {"GB_PLUGINS": "isolated"}), self.assertRaises(ValueError) as ctx:
            plugin_commands.run(self.args("weird_name_leak"))
        message = str(ctx.exception)
        self.assertNotIn("SECRET7", message)
        self.assertIn("Exception", message)

    def test_generator_exit_from_handler_is_converted_not_propagated(self):
        # Only KeyboardInterrupt still propagates;
        # GeneratorExit from a handler (which is not called as a generator here)
        # also becomes ValueError, not a raw traceback.
        pin_plugins("isolated")
        with (
            patch.dict(os.environ, {"GB_PLUGINS": "isolated"}),
            self.assertLogs("getbrolls.sdk", level="WARNING") as cm,
            self.assertRaises(ValueError) as ctx,
        ):
            plugin_commands.run(self.args("genexit"))
        message = str(ctx.exception)
        self.assertIn("Plugin isolated", message)
        self.assertIn("GeneratorExit", message)
        self.assertNotIn("should-not-propagate-raw", message)
        joined = "\n".join(cm.output)
        self.assertIn("event=plugin_call_failed", joined)
        self.assertIn("error=GeneratorExit", joined)


if __name__ == "__main__":
    unittest.main()
