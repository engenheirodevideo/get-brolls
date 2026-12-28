"""Audited diagnostics, the CLI JSON error envelope and command-level error surfacing."""

import argparse
import errno
import io
import json
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

# The skill's personal folder goes to a temporary one: no test touches ~/.getbrolls.
import _isolation  # noqa: F401  (import effect: sets GB_HOME)  # pylint: disable=unused-import
from _paths import ROOT

from getbrolls import cli, commands, providers, redaction, runtime
from getbrolls.acquisition import prepare_source
from getbrolls.ledger import Ledger
from getbrolls.runtime import OperationError, audited, internal_error_text


class WarningsOfTheResultTests(unittest.TestCase):
    """A warning recorded on the way never takes the place of what the command itself says in `warnings`."""

    def result(self, own, *recorded):
        def execute(_args):
            for code, message in recorded:
                runtime.record_warning(code, message)
            return {"warnings": own}

        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp) / "proj"
            (project / "brolls").mkdir(parents=True)
            return audited(argparse.Namespace(command="status", project=str(project)), execute)["warnings"]

    def test_the_texts_of_the_command_stay_before_the_recorded_warnings(self):
        shadowed = {"code": "ENV_FILE_SHADOWED", "message": "two files"}
        self.assertEqual(["the key is missing", shadowed], self.result(["the key is missing"], shadowed.values()))
        self.assertEqual(["the key is missing"], self.result(["the key is missing"]))
        self.assertEqual([shadowed], self.result([], shadowed.values()))

    def test_a_warning_that_the_command_also_returns_comes_once(self):
        long = {"code": "LONG_SOURCE", "message": "long source: 207 min"}
        ytdlp = ("YTDLP_WARNING", "slow")
        self.assertEqual(
            [{"code": "YTDLP_WARNING", "message": "slow"}, long], self.result([long], ytdlp, long.values())
        )
        self.assertEqual([long], self.result([long["message"]], long.values()))


    def test_a_warning_recorded_twice_comes_once_in_the_result_in_the_error_and_in_the_log(self):
        def execute(args):
            for _ in range(2):
                runtime.record_warning("YTDLP_WARNING", "slow")
            runtime.record_warning("YTDLP_WARNING", "slower")
            if args.command == "fetch":
                raise ValueError("no clip")
            return {}

        expected = [{"code": "YTDLP_WARNING", "message": text} for text in ("slow", "slower")]
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "brolls").mkdir()
            self.assertEqual(
                expected, audited(argparse.Namespace(command="preview", project=tmp), execute)["warnings"]
            )
            with self.assertRaises(runtime.OperationError) as caught:
                audited(argparse.Namespace(command="fetch", project=tmp), execute)
            self.assertEqual(expected, caught.exception.payload["warnings"])
            lines = (Path(tmp) / "brolls" / "diagnostics.jsonl").read_text(encoding="utf-8").splitlines()
            self.assertEqual([2, 2], [len(json.loads(line)["warnings"]) for line in lines])

    def test_the_warning_about_the_log_is_text_in_a_list_of_texts(self):
        """`export` says all its warnings as text; the other commands give the code too."""

        def execute(args):
            if args.command == "export":
                runtime.ACTIVE.get()["warnings_in_result"] = True
            return {"warnings": ["the key is missing"]}

        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(runtime, "_append_diagnostic_line", side_effect=OSError("disk full")),
        ):
            (Path(tmp) / "brolls").mkdir()
            said = {
                command: audited(argparse.Namespace(command=command, project=tmp), execute)["warnings"]
                for command in ("export", "roteiro")
            }
        self.assertEqual(["the key is missing", "Could not write diagnostics.jsonl"], [w[:33] for w in said["export"]])
        self.assertEqual("LOG_UNAVAILABLE", said["roteiro"][1]["code"])


class InternalErrorClassificationTests(unittest.TestCase):
    def _args(self, project):
        return argparse.Namespace(command="status", project=str(project))

    def test_key_error_becomes_internal_error_with_diagnostics_log(self):
        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp) / "proj"
            (project / "brolls").mkdir(parents=True)

            def boom(args):
                raise KeyError("missing_field")

            with self.assertRaises(OperationError) as ctx:
                audited(self._args(project), boom)
            self.assertEqual(ctx.exception.payload["error_code"], "INTERNAL_ERROR")
            self.assertIn("diagnostics.jsonl", ctx.exception.payload["message"])
            log = project / "brolls" / "diagnostics.jsonl"
            self.assertTrue(log.is_file())
            last = json.loads(log.read_text(encoding="utf-8").splitlines()[-1])
            self.assertEqual(last["type"], "KeyError")
            self.assertIn("traceback", last)
            self.assertIn("repr", last)

    def test_attribute_error_is_internal_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp) / "proj"
            (project / "brolls").mkdir(parents=True)

            def boom(args):
                raise AttributeError("no such attr")

            with self.assertRaises(OperationError) as ctx:
                audited(self._args(project), boom)
            self.assertEqual(ctx.exception.payload["error_code"], "INTERNAL_ERROR")

    def test_index_error_is_an_audited_internal_error(self):
        # An exception outside the list that `audited` knew (IndexError) left the event stuck in
        # "running", and the entrypoint fallback wrote a second event, without `operation`.
        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp) / "proj"
            (project / "brolls").mkdir(parents=True)
            err = io.StringIO()
            with (
                patch.object(commands, "execute", side_effect=IndexError("list index out of range")),
                patch("sys.stderr", err),
                patch("sys.stdout", io.StringIO()),
                patch("sys.argv", ["getbrolls", "status", "--project", str(project)]),
            ):
                code = cli.entrypoint()
            self.assertEqual(cli.EXIT_INTERNAL_ERROR, code)
            payload = json.loads(err.getvalue().strip().splitlines()[-1])
            self.assertEqual("status", payload["operation"])
            self.assertEqual("error", payload["status"])
            self.assertEqual("INTERNAL_ERROR", payload["error_code"])
            self.assertEqual("IndexError", payload["type"])
            lines = (project / "brolls" / "diagnostics.jsonl").read_text(encoding="utf-8").splitlines()
            self.assertEqual(1, len(lines), lines)
            event = json.loads(lines[0])
            self.assertEqual("error", event["status"])
            self.assertEqual("status", event["operation"])
            self.assertEqual("INTERNAL_ERROR", event["error_code"])

    def _logged_path(self, payload):
        """The diagnostics.jsonl that the internal error message names, by its label (`$GB_HOME/…`, `<project>/…`),
        turned back into the file path: the `log` of the envelope is what carries the absolute path."""
        found = re.search(r"\(([^()]*diagnostics\.jsonl)\)\.$", payload["message"])
        self.assertIsNotNone(found, payload["message"])
        assert found is not None
        self.assertEqual("$GB_HOME/diagnostics.jsonl", found[1])
        return str(Path(os.environ["GB_HOME"]) / "diagnostics.jsonl")

    def test_error_message_names_the_log_that_was_written(self):
        # `init` in a new folder: the folder never comes to exist, and the event goes to the
        # diagnostics.jsonl of $GB_HOME. The message has to name that file, not a
        # `<project>/brolls/diagnostics.jsonl` that nobody wrote.
        def boom(args):
            raise KeyError("x")

        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {"GB_HOME": str(Path(tmp) / "home")}):
            project = Path(tmp) / "new"
            with self.assertRaises(OperationError) as ctx:
                audited(argparse.Namespace(command="init", project=str(project)), boom)
            payload = ctx.exception.payload
            self.assertEqual(payload["log"], self._logged_path(payload))
            self.assertTrue(Path(payload["log"]).is_file())
            self.assertFalse(project.exists())

    def test_the_message_asks_for_two_fields_of_the_run_and_never_for_the_whole_file(self):
        for log in (Path(os.environ["GB_HOME"]) / "diagnostics.jsonl", None):
            text = internal_error_text("KeyError", log)
            self.assertIn("[type: KeyError]", text)
            self.assertIn("names, titles and other text of the project", text)
            self.assertNotIn("include diagnostics.jsonl", text)
        for name in ("docs/MANUAL.md", "docs/MANUAL.pt-BR.md", "docs/GUIDE.md", ".github/ISSUE_TEMPLATE/bug_report.md"):
            text = (ROOT / name).read_text(encoding="utf-8")
            asks = [line for line in text.splitlines() if "`traceback`" in line and "diagnostics.jsonl" in line]
            self.assertTrue(asks, f"{name}: says which fields to copy")
            self.assertTrue(
                all("ttach the file" in line or "attach it" in line or "nunca anexe" in line for line in asks)
            )

    def test_read_only_error_outside_a_project_tree_names_the_log_that_was_written(self):
        # `status` in a folder without `brolls/` never creates the tree only to log: the error goes
        # to the diagnostics.jsonl of $GB_HOME, and that is the one the message names.
        def boom(args):
            raise KeyError("x")

        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {"GB_HOME": str(Path(tmp) / "home")}):
            project = Path(tmp) / "folder"
            project.mkdir()
            with self.assertRaises(OperationError) as ctx:
                audited(self._args(project), boom)
            payload = ctx.exception.payload
            self.assertEqual(payload["log"], self._logged_path(payload))
            self.assertTrue(Path(payload["log"]).is_file())
            self.assertFalse((project / "brolls").exists())

    def test_an_interruption_says_when_a_write_is_pending_and_the_next_command_finishes_it(self):
        def stopped(args):
            with patch.object(Ledger, "_finish_transaction", side_effect=KeyboardInterrupt):
                Ledger(args.project).save("test")

        def stopped_before(_args):
            raise KeyboardInterrupt

        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp) / "proj"
            Ledger(project).save("start")
            args = argparse.Namespace(command="reject", project=str(project))
            for run, pending in ((stopped_before, False), (stopped, True)):
                with self.subTest(pending=pending):
                    with self.assertRaises(OperationError) as ctx:
                        audited(args, run)
                    payload = ctx.exception.payload
                    self.assertEqual(("INTERRUPTED", "interrupted"), (payload["error_code"], payload["status"]))
                    self.assertEqual(pending, payload["recovery_pending"])
                    self.assertEqual(pending, "recovery_pending=true" in payload.get("hint", ""))
                    self.assertEqual(pending, (project / "brolls" / ".pending-transaction.json").exists())
            result = audited(args, lambda _args: {"recovered": Ledger(project).recovered})
            self.assertTrue(result["recovered"])
            self.assertFalse((project / "brolls" / ".pending-transaction.json").exists())

    def test_traceback_keeps_the_frame_that_raised(self):
        # The end of the traceback (the frame that raised and the `KeyError: …` line) is what matters
        # to find the bug; a cut that kept the start of the text threw away exactly that part.
        def raise_from_the_deepest_frame():
            raise KeyError("the_absent_field")

        def descend(depth):
            if depth == 0:
                raise_from_the_deepest_frame()
            descend(depth - 1)

        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp) / "proj"
            (project / "brolls").mkdir(parents=True)
            with self.assertRaises(OperationError):
                audited(self._args(project), lambda _args: descend(30))
            event = json.loads((project / "brolls" / "diagnostics.jsonl").read_text(encoding="utf-8"))
            self.assertIn("raise_from_the_deepest_frame", event["traceback"])
            self.assertTrue(event["traceback"].rstrip().endswith("KeyError: 'the_absent_field'"), event["traceback"])

    def test_value_error_keeps_invalid_data_behavior(self):
        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp) / "proj"
            (project / "brolls").mkdir(parents=True)

            def boom(args):
                raise ValueError("bad input")

            with self.assertRaises(OperationError) as ctx:
                audited(self._args(project), boom)
            self.assertEqual(ctx.exception.payload["error_code"], "INVALID_DATA")
            self.assertIn("bad input", ctx.exception.payload["message"])


class CliEntrypointErrorEnvelopeTests(unittest.TestCase):
    def test_uncaught_exception_becomes_json_envelope_exit_3(self):
        with patch.object(cli, "main", side_effect=RuntimeError("kaboom")), patch("sys.stdout"):
            code = cli.entrypoint()
        self.assertEqual(code, 3)

    def test_envelope_is_valid_json_with_internal_error_code(self):
        buf = io.StringIO()
        with patch.object(cli, "main", side_effect=RuntimeError("kaboom")), patch("sys.stderr", buf):
            cli.entrypoint()
        payload = json.loads(buf.getvalue())
        self.assertEqual(payload["error_code"], "INTERNAL_ERROR")
        self.assertEqual(payload["type"], "RuntimeError")

    def test_uses_named_exit_code_constants(self):
        self.assertEqual(cli.EXIT_OPERATION_ERROR, 1)
        self.assertEqual(cli.EXIT_INTERNAL_ERROR, 3)
        with (
            patch.object(cli, "main", side_effect=RuntimeError("kaboom")),
            patch("sys.stdout"),
            patch("sys.stderr"),
        ):
            code = cli.entrypoint()
        self.assertEqual(code, cli.EXIT_INTERNAL_ERROR)

    def test_broken_pipe_does_not_become_internal_error(self):
        # A downstream `| head` closing the pipe must not be reported as an
        # unexpected bug (INTERNAL_ERROR); it's an ordinary, expected shutdown.
        buf = io.StringIO()
        with (
            patch.object(cli, "main", side_effect=BrokenPipeError()),
            patch("sys.stdout"),
            patch("sys.stderr", buf),
        ):
            code = cli.entrypoint()
        self.assertNotEqual(code, cli.EXIT_INTERNAL_ERROR)
        self.assertNotIn("INTERNAL_ERROR", buf.getvalue())

    def _closed_pipe_run(self, error):
        """`entrypoint()` with a stdout whose write raises `error`, like a pipe that is already closed."""

        class ClosedPipe(io.StringIO):
            def write(self, s):
                raise error

        def ran(argv=None):
            cli._RESULT_EXIT.set(cli.EXIT_PREREQUISITE)  # pylint: disable=protected-access
            return {"ready": False}

        buf = io.StringIO()
        with patch.object(cli, "main", side_effect=ran), patch("sys.stdout", ClosedPipe()), patch("sys.stderr", buf):
            code = cli.entrypoint()
        return code, buf.getvalue()

    def test_windows_closed_pipe_einval_keeps_the_pending_exit(self):
        # On Windows the closed pipe arrives as `OSError: [Errno 22] Invalid argument`
        # (ERROR_NO_DATA), not as BrokenPipeError: it is the same `| head`, not a bug.
        code, stderr = self._closed_pipe_run(OSError(errno.EINVAL, "Invalid argument"))
        self.assertEqual(cli.EXIT_PREREQUISITE, code)
        self.assertNotIn("INTERNAL_ERROR", stderr)

    def test_epipe_oserror_on_write_keeps_the_pending_exit(self):
        code, stderr = self._closed_pipe_run(OSError(errno.EPIPE, "Broken pipe"))
        self.assertEqual(cli.EXIT_PREREQUISITE, code)
        self.assertNotIn("INTERNAL_ERROR", stderr)

    def test_an_output_that_cannot_be_written_keeps_the_pending_exit(self):
        code, stderr = self._closed_pipe_run(OSError(errno.EBADF, "Bad file descriptor"))
        self.assertEqual((cli.EXIT_PREREQUISITE, ""), (code, stderr))

    def test_a_full_disk_on_write_is_an_io_error_and_not_a_bug(self):
        code, stderr = self._closed_pipe_run(OSError(errno.ENOSPC, "No space left on device"))
        self.assertEqual(cli.EXIT_OPERATION_ERROR, code)
        payload = json.loads(stderr)
        self.assertEqual("IO_ERROR", payload["error_code"])
        self.assertIn("its result could not be written to the output", payload["error"])

    def test_a_closed_stream_is_replaced_and_nothing_goes_to_the_other_one(self):
        # Python sets a closed standard stream to `None`, on Windows too (a program without a console).
        def ran(argv=None):
            cli._RESULT_EXIT.set(cli.EXIT_PREREQUISITE)  # pylint: disable=protected-access
            sys.stderr.write("a warning\n")
            return {"ready": False}

        for closed, other in (("stdout", "stderr"), ("stderr", "stdout")):
            with self.subTest(closed=closed):
                kept = io.StringIO()
                with (
                    patch.object(cli, "main", side_effect=ran),
                    patch.object(sys, closed, None),
                    patch.object(sys, other, kept),
                ):
                    code = cli.entrypoint()
                    getattr(sys, closed).close()
                self.assertEqual(cli.EXIT_PREREQUISITE, code)
                self.assertEqual("a warning" in kept.getvalue(), closed == "stdout")
                self.assertEqual("ready" in kept.getvalue(), closed == "stderr")
                self.assertNotIn("INTERNAL_ERROR", kept.getvalue())

    def test_einval_from_the_command_itself_is_still_internal_error(self):
        # Only writing the result to stdout is treated as a closed pipe.
        buf = io.StringIO()
        with (
            patch.object(cli, "main", side_effect=OSError(errno.EINVAL, "Invalid argument")),
            patch("sys.stdout", io.StringIO()),
            patch("sys.stderr", buf),
        ):
            code = cli.entrypoint()
        self.assertEqual(cli.EXIT_INTERNAL_ERROR, code)
        self.assertIn("INTERNAL_ERROR", buf.getvalue())

    def test_generic_fallback_keeps_the_traceback_out_of_stderr(self):
        with tempfile.TemporaryDirectory() as home:
            buf = io.StringIO()
            with (
                patch.dict(os.environ, {"GB_HOME": home}),
                patch.object(cli, "main", side_effect=RuntimeError("kaboom")),
                patch("sys.stderr", buf),
                patch("sys.argv", ["gb", "providers"]),
            ):
                cli.entrypoint()
            payload = json.loads(buf.getvalue())
            self.assertNotIn("traceback", payload)
            self.assertNotIn("repr", payload)
            event = json.loads((Path(home) / "diagnostics.jsonl").read_text(encoding="utf-8").splitlines()[-1])
            self.assertIn("RuntimeError", event["traceback"])

    def test_generic_fallback_never_creates_a_project_tree_to_keep_the_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "folder"
            folder.mkdir()
            home = Path(tmp) / "home"
            buf = io.StringIO()
            with (
                patch.dict(os.environ, {"GB_HOME": str(home)}),
                patch.object(cli, "main", side_effect=RuntimeError("kaboom")),
                patch("sys.stderr", buf),
                patch("sys.argv", ["gb", "status", "--project", str(folder)]),
            ):
                cli.entrypoint()
            payload = json.loads(buf.getvalue())
            self.assertFalse((folder / "brolls").exists())
            self.assertEqual(str(home / "diagnostics.jsonl"), payload["log"])
            self.assertTrue((home / "diagnostics.jsonl").is_file())

    def test_generic_fallback_writes_diagnostics_log_and_mentions_it(self):
        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp) / "proj"
            (project / "brolls").mkdir(parents=True)
            buf = io.StringIO()
            with (
                patch.object(cli, "main", side_effect=RuntimeError("kaboom")),
                patch("sys.stderr", buf),
                patch("sys.argv", ["gb", "status", "--project", str(project)]),
            ):
                cli.entrypoint()
            payload = json.loads(buf.getvalue())
            self.assertIn("diagnostics.jsonl", payload["error"])
            log = project / "brolls" / "diagnostics.jsonl"
            self.assertTrue(log.is_file())
            last = json.loads(log.read_text(encoding="utf-8").splitlines()[-1])
            self.assertEqual(last["type"], "RuntimeError")
            self.assertIn("traceback", last)


class DiagnosticsLineWriteTests(unittest.TestCase):
    """Both writers of `diagnostics.jsonl` append only the redacted line, to a private file."""

    # Synthetic value with a secret-looking key: what a dict `repr` in an error carries.
    PAIR_VALUE = "test-value-123"

    def _last_line(self, log):
        self.assertTrue(log.is_file())
        if os.name == "posix":
            self.assertEqual(0o600, log.stat().st_mode & 0o777)
        return log.read_text(encoding="utf-8").splitlines()[-1]

    def test_redact_quoted_pairs_hides_secret_keys_and_keeps_the_rest(self):
        text = f"{{'access_token': '{self.PAIR_VALUE}', 'profile_id': 'p1'}} {{\"api_key\": b'{self.PAIR_VALUE}'}}"
        hidden = redaction.redact_quoted_pairs(text)
        self.assertEqual(
            "{'access_token': '[REDACTED]', 'profile_id': 'p1'} {\"api_key\": '[REDACTED]'}",
            hidden,
        )
        self.assertEqual(hidden, redaction.redact_quoted_pairs(hidden))

    def test_write_diagnostics_log_appends_the_redacted_line(self):
        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp) / "proj"
            (project / "brolls").mkdir(parents=True)
            event = {"type": "KeyError", "repr": f"{{'password': '{self.PAIR_VALUE}'}}"}
            log = runtime.write_diagnostics_log(str(project), event)
            self.assertEqual(project.resolve() / "brolls" / "diagnostics.jsonl", log)
            line = self._last_line(project / "brolls" / "diagnostics.jsonl")
            self.assertNotIn(self.PAIR_VALUE, line)
            self.assertEqual("{'password': '[REDACTED]'}", json.loads(line)["repr"])

    def test_audited_failure_appends_the_redacted_line(self):
        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp) / "proj"
            (project / "brolls").mkdir(parents=True)

            def boom(args):
                raise KeyError({"client_secret": self.PAIR_VALUE})

            with self.assertRaises(OperationError):
                audited(argparse.Namespace(command="status", project=str(project)), boom)
            line = self._last_line(project / "brolls" / "diagnostics.jsonl")
            self.assertNotIn(self.PAIR_VALUE, line)
            self.assertIn("'client_secret': '[REDACTED]'", json.loads(line)["repr"])


def _search_args(project, query="cats", provider="pexels", limit=5, intent="illustrative"):
    return argparse.Namespace(
        command="search",
        project=str(project),
        provider=provider,
        query=query,
        limit=limit,
        intent=intent,
        env_file=None,
    )


class SearchAllProvidersFailTests(unittest.TestCase):
    def test_all_providers_failing_raises_human_readable_message_not_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp) / "proj"
            with (
                patch.object(providers, "search", side_effect=ValueError("missing key")),
                self.assertRaises(ValueError) as ctx,
            ):
                commands.execute(_search_args(project, provider="pexels"))
        message = str(ctx.exception)
        self.assertIn("pexels", message)
        self.assertIn("missing key", message)
        # Must not be a JSON blob (issue explicitly calls that out as the bug).
        self.assertFalse(message.strip().startswith("["))
        self.assertFalse(message.strip().startswith("{"))

    def test_provider_failure_records_a_warning(self):
        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp) / "proj"
            event = {"warnings": [], "state_committed": False}
            token = runtime.ACTIVE.set(event)
            try:
                with (
                    patch.object(providers, "search", side_effect=ValueError("boom")),
                    self.assertRaises(ValueError),
                ):
                    commands.execute(_search_args(project, provider="pexels"))
            finally:
                runtime.ACTIVE.reset(token)
            self.assertTrue(any(w["code"] == "PROVIDER_FAILED" for w in event["warnings"]))


class UnknownAcquisitionMethodTests(unittest.TestCase):
    def test_unknown_method_message_names_the_method(self):
        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp) / "proj"
            ledger = Ledger(project)
            candidate = {
                "id": "abc",
                "provider": "commons",
                "acquisition": {"method": "some-exotic-method"},
                "source_url": "https://commons.wikimedia.org/x",
            }
            with self.assertRaises(ValueError) as ctx:
                prepare_source(ledger, candidate, 0, 1)
        self.assertIn("some-exotic-method", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
