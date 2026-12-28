"""`getbrolls.effects`: one `event=op` line per operation, with the keys of the schema, the `error_code`
of the CLI, the redacted target, and never breaking the operation when the log fails.

The emitter (`logs.event`) is replaced by a recorder: the tests check the fields it
received, never the text of a line.
"""

import contextlib
import errno
import hashlib
import http.server
import os
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.request
from pathlib import Path
from unittest import mock

import _isolation  # noqa: F401  (import effect: sets GB_HOME)  # pylint: disable=unused-import
import _paths as _test_paths  # noqa: F401  (import effect: puts scripts/ on sys.path)  # pylint: disable=unused-import
from _fake_secrets import joined
from _listing import visible_names
from _override import override
from _posix import effective_uid

from getbrolls import delivery, delivery_files, delivery_sweep, effects, effects_salt, logs, runtime
from getbrolls.bootstrap import StepResult, _StepFailedError
from getbrolls.errors import LockedError, PrerequisiteError, UsageError
from getbrolls.instagram_pairs import CollectError
from getbrolls.sdk.safe_copy import UnsafeFileError

# pylint: disable=protected-access

POSIX = os.name != "nt"


class Recorder:
    """Stands in for `logs.event`: keeps `(level, event, fields)` of each call."""

    def __init__(self):
        self.calls = []

    def __call__(self, _logger, level, name, **fields):
        self.calls.append((level, name, fields))

    def ops(self):
        return [fields for _level, name, fields in self.calls if name == "op"]

    def one(self):
        found = self.ops()
        if len(found) != 1:
            raise AssertionError(f"expected 1 op line, found {len(found)}: {found}")
        return found[0]


class EffectsCase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="gb-effects-")).resolve()
        self.addCleanup(_rmtree_quiet, self.tmp)
        self.recorder = Recorder()
        patcher = mock.patch.object(logs, "event", self.recorder)
        patcher.start()
        self.addCleanup(patcher.stop)
        # The logger of effects says that it wants the line even with no handler configured.
        enabled = mock.patch.object(effects._logger, "isEnabledFor", return_value=True)
        enabled.start()
        self.addCleanup(enabled.stop)
        # No project configured by another test: the paths of the temp folder do not become relative to it.
        state = mock.patch.dict(logs._state, {"project": None, "command": None})
        state.start()
        self.addCleanup(state.stop)


def target_of(value):
    """`effects.redact_target(value)`, which is never `None` for a path, URL or command."""
    text = effects.redact_target(value)
    if text is None:
        raise AssertionError(f"no target for {value!r}")
    return text


def _rmtree_quiet(path):
    with contextlib.suppress(OSError):
        for child in sorted(Path(path).rglob("*"), reverse=True):
            if child.is_dir() and not child.is_symlink():
                child.rmdir()
            else:
                child.unlink()
        Path(path).rmdir()


class OneLinePerOperationTests(EffectsCase):
    def test_a_successful_operation_logs_one_line_with_every_required_key(self):
        target = self.tmp / "a.txt"
        effects.write_text(target, "olá", encoding="utf-8")
        row = self.recorder.one()
        self.assertEqual(list(effects.FIELDS), list(row)[: len(effects.FIELDS)])
        self.assertEqual(
            ("fs.write", "ok", None, None), (row["operation"], row["outcome"], row["error_code"], row["error"])
        )
        self.assertIsInstance(row["duration_ms"], int)
        self.assertNotIn("bytes", row)  # the size of a state file does not go into the line
        self.assertEqual("olá", target.read_text(encoding="utf-8"))

    def test_info_on_success_and_warning_on_failure(self):
        effects.mkdir(self.tmp / "new")
        with self.assertRaises(FileNotFoundError):
            effects.rmdir(self.tmp / "missing")
        levels = [level for level, name, _fields in self.recorder.calls if name == "op"]
        self.assertEqual([20, 30], levels)

    def test_each_helper_logs_exactly_its_own_operation(self):
        source = self.tmp / "src.txt"
        source.write_text("x", encoding="utf-8")
        steps = {
            "fs.copy": lambda: effects.copy_file(source, self.tmp / "copy.txt"),
            "fs.replace": lambda: effects.replace(self.tmp / "copy.txt", self.tmp / "replaced.txt"),
            "fs.rename": lambda: effects.rename(self.tmp / "replaced.txt", self.tmp / "renamed.txt"),
            "fs.link": lambda: effects.link(source, self.tmp / "link.txt"),
            "fs.unlink": lambda: effects.unlink(self.tmp / "link.txt"),
            "fs.mkdir": lambda: effects.mkdir(self.tmp / "folder" / "deep", parents=True),
            "fs.rmdir": lambda: effects.rmdir(self.tmp / "folder" / "deep"),
            "fs.rmtree": lambda: effects.rmtree(self.tmp / "folder"),
            "proc.run": lambda: effects.run([sys.executable, "-c", "pass"], check=True),
        }
        for operation, step in steps.items():
            with self.subTest(operation=operation):
                self.recorder.calls.clear()
                step()
                self.assertEqual(operation, self.recorder.one()["operation"])

    def test_move_new_never_replaces_what_has_the_name_with_or_without_hardlinks(self):
        for links in (True, False):
            broken = mock.patch.object(effects.os, "link", side_effect=OSError(errno.ENOTSUP, "no hardlinks here"))
            with self.subTest(links=links), contextlib.nullcontext() if links else broken:
                source, taken, free = (self.tmp / f"{name}-{links}.txt" for name in ("source", "taken", "free"))
                source.write_text("new", encoding="utf-8")
                taken.write_text("old", encoding="utf-8")
                with self.assertRaises(FileExistsError):
                    effects.move_new(source, taken)
                self.assertEqual(("new", "old"), (source.read_text("utf-8"), taken.read_text("utf-8")))
                self.recorder.calls.clear()
                effects.move_new(source, free)
                self.assertEqual("fs.rename", self.recorder.one()["operation"])
                self.assertEqual((False, "new"), (source.exists(), free.read_text("utf-8")))

    def test_on_windows_a_read_only_file_is_renamed_in_one_step(self):
        """There, a file without write permission can be renamed and not deleted: a second name would stay behind."""
        source, taken, free = (self.tmp / f"{name}.mp4" for name in ("source", "taken", "free"))
        source.write_text("new", encoding="utf-8")
        taken.write_text("old", encoding="utf-8")
        refused = PermissionError(errno.EACCES, "read-only")
        with (
            mock.patch.object(effects, "_is_windows", return_value=True),
            mock.patch.object(Path, "unlink", side_effect=refused),
        ):
            with self.assertRaises(FileExistsError):
                effects.move_new(source, taken)
            effects.move_new(source, free)
        self.assertEqual((False, "new", "old"), (source.exists(), free.read_text("utf-8"), taken.read_text("utf-8")))

    def test_a_checked_process_that_fails_still_logs_its_exit_code(self):
        with self.assertRaises(subprocess.CalledProcessError):
            effects.run([sys.executable, "-c", "raise SystemExit(5)"], check=True)
        row = self.recorder.one()
        self.assertEqual(
            ("error", "INVALID_DATA", "CalledProcessError", 5),
            (row["outcome"], row["error_code"], row["error"], row["exit"]),
        )

    def test_a_process_line_carries_its_exit_code_and_still_counts_as_ran(self):
        effects.run([sys.executable, "-c", "raise SystemExit(3)"], check=False)
        row = self.recorder.one()
        self.assertEqual(("proc.run", "ok", 3), (row["operation"], row["outcome"], row["exit"]))

    def test_an_atomic_write_is_one_line_for_the_final_name(self):
        path = self.tmp / "brolls" / "manifest.json"
        path.parent.mkdir()
        with mock.patch.dict(logs._state, {"project": self.tmp}):
            effects.write_atomic(path, "{}\n", unique=True)
        row = self.recorder.one()
        self.assertEqual(("fs.write", "brolls/manifest.json"), (row["operation"], row["target"]))
        self.assertEqual(["manifest.json"], [p.name for p in path.parent.iterdir()])

    def test_nothing_to_do_logs_nothing(self):
        existing = self.tmp / "already-there"
        existing.mkdir()
        effects.mkdir(existing, exist_ok=True)
        effects.unlink(self.tmp / "gone", missing_ok=True)
        effects.rmtree(self.tmp / "never-was", ignore_errors=True)
        with self.assertRaises(FileExistsError):
            effects.mkdir(existing)
        with self.assertRaises(FileNotFoundError):
            effects.unlink(self.tmp / "gone")
        self.assertEqual([], self.recorder.ops())

    def test_a_batch_folds_its_nested_operations_into_one_line_with_a_count(self):
        with effects.batch("ledger.commit", self.tmp / "manifest.json"):
            for name in ("a", "b", "c"):
                effects.write_atomic(self.tmp / f"{name}.json", "{}")
            effects.unlink(self.tmp / "a.json")
        row = self.recorder.one()
        self.assertEqual(("ledger.commit", 4), (row["operation"], row["count"]))

    def test_a_failure_inside_a_batch_is_never_silent_even_when_the_caller_suppresses_it(self):
        folder = self.tmp / "brolls"
        folder.mkdir()
        with effects.batch("fs.rmtree", folder):
            effects.write_atomic(folder / "a.json", "{}")
            with contextlib.suppress(OSError):
                effects.unlink(folder)  # a folder: unlink fails
        rows = self.recorder.ops()
        self.assertEqual(["fs.unlink", "fs.rmtree"], [row["operation"] for row in rows])
        self.assertEqual("error", rows[0]["outcome"])
        self.assertEqual(30, next(level for level, name, _ in self.recorder.calls if name == "op"))
        self.assertEqual((1, 1), (rows[1]["count"], rows[1]["errors"]))

    def test_an_expected_failure_before_a_fallback_is_an_info_skip_with_its_reason(self):
        with self.assertRaises(FileExistsError), effects.op("fs.copy", self.tmp / "x", fallback=(FileExistsError,)):
            raise FileExistsError(errno.EEXIST, "exists")
        with self.assertRaises(OSError), effects.op("fs.rename", self.tmp / "y", fallback=(errno.ENOTEMPTY,)):
            raise OSError(errno.ENOTEMPTY, "not empty")
        with self.assertRaises(PermissionError), effects.op("fs.unlink", self.tmp / "z", fallback=(FileExistsError,)):
            raise PermissionError(errno.EACCES, "denied")
        rows = self.recorder.ops()
        self.assertEqual(
            [("skipped", "eexist", None), ("skipped", "enotempty", None), ("error", None, "IO_ERROR")],
            [(row["outcome"], row.get("fallback"), row["error_code"]) for row in rows],
        )
        self.assertEqual([20, 20, 30], [level for level, name, _ in self.recorder.calls if name == "op"])

    def test_a_hardlink_across_volumes_falls_back_to_a_copy_without_an_error_line(self):
        source = self.tmp / "clip.mp4"
        source.write_bytes(b"video")
        with mock.patch.object(os, "link", side_effect=OSError(errno.EXDEV, "another volume")):
            method = delivery.link_or_copy(source, self.tmp / "entrega" / "clip.mp4", allow_symlink=False)
        self.assertEqual("copy", method)
        rows = self.recorder.ops()
        self.assertEqual(
            ("fs.link", "skipped", "exdev"), (rows[1]["operation"], rows[1]["outcome"], rows[1]["fallback"])
        )
        self.assertFalse([row for row in rows if row["outcome"] == "error"], rows)

    def test_a_thaw_retry_is_not_an_error(self):
        path = self.tmp / "frozen.mp4"
        path.write_bytes(b"x")
        real = Path.unlink
        calls = []

        def windows_like(target, missing_ok=False):
            calls.append(target)
            if len(calls) == 1:
                raise PermissionError(errno.EACCES, "read-only")
            return real(target, missing_ok=missing_ok)

        with mock.patch.object(Path, "unlink", windows_like):
            delivery_sweep.thaw_unlink(path)
        rows = self.recorder.ops()
        self.assertEqual([("skipped", "eacces"), ("ok", None)], [(row["outcome"], row.get("fallback")) for row in rows])

    def test_a_thaw_whose_chmod_fails_still_logs_an_error(self):
        path = self.tmp / "frozen.mp4"
        path.write_bytes(b"x")
        with (
            mock.patch.object(Path, "unlink", side_effect=PermissionError(errno.EACCES, "read-only")),
            mock.patch.object(Path, "chmod", side_effect=PermissionError(errno.EPERM, "not yours")),
            self.assertRaises(PermissionError),
        ):
            delivery_sweep.thaw_unlink(path)
        rows = self.recorder.ops()
        self.assertEqual(
            [("skipped", "eacces"), ("error", None)], [(row["outcome"], row.get("fallback")) for row in rows]
        )

    def test_a_real_permission_error_when_taking_the_name_is_an_error(self):
        folder = self.tmp / "entrega"
        folder.mkdir()
        part = folder / "clip.mp4.part"
        part.write_bytes(b"x")
        with (
            mock.patch.object(Path, "replace", side_effect=PermissionError(errno.EACCES, "locked folder")),
            self.assertRaises(PermissionError),
        ):
            delivery_files._take_name(part, folder / "clip.mp4", linked=self.tmp / "src.mp4")
        row = self.recorder.one()
        self.assertEqual(("fs.replace", "error", "IO_ERROR"), (row["operation"], row["outcome"], row["error_code"]))

    def test_the_windows_retry_when_taking_the_name_is_a_skip_then_ok(self):
        folder = self.tmp / "entrega"
        folder.mkdir()
        part, dest, source = folder / "clip.mp4.part", folder / "clip.mp4", self.tmp / "src.mp4"
        part.write_bytes(b"new")
        source.write_bytes(b"old")
        dest.hardlink_to(source)
        real = Path.replace
        calls = []

        def windows_like(path, target):
            calls.append(path)
            if len(calls) == 1:
                raise PermissionError(errno.EACCES, "read-only")
            return real(path, target)

        with mock.patch.object(Path, "replace", windows_like):
            delivery_files._take_name(part, dest, linked=source)
        rows = [row for row in self.recorder.ops() if row["operation"] == "fs.replace"]
        self.assertEqual([("skipped", "eacces"), ("ok", None)], [(row["outcome"], row.get("fallback")) for row in rows])
        self.assertEqual(b"new", dest.read_bytes())

    def test_a_link_that_fails_for_an_unexpected_reason_is_an_error(self):
        source = self.tmp / "clip.mp4"
        source.write_bytes(b"video")
        with mock.patch.object(os, "link", side_effect=OSError(errno.EIO, "disk")):
            delivery.link_or_copy(source, self.tmp / "entrega" / "clip.mp4", allow_symlink=False)
        link = next(row for row in self.recorder.ops() if row["operation"] == "fs.link")
        self.assertEqual(("error", "IO_ERROR"), (link["outcome"], link["error_code"]))

    def test_a_skip_by_the_caller_is_an_ok_level_line(self):
        with effects.op("server.stop", "127.0.0.1:1") as handle:
            handle.skip()
        self.assertEqual("skipped", self.recorder.one()["outcome"])
        self.assertEqual(20, self.recorder.calls[0][0])

    def test_only_known_extras_reach_the_line(self):
        with effects.op("fs.write", self.tmp / "x", bytes=3, count=2, sha12="abc", query="q=secret") as handle:
            handle.set(exit=0, env="PATH=/x")
        row = self.recorder.one()
        self.assertTrue({"bytes", "count", "sha12", "exit"} <= set(row))
        self.assertFalse({"query", "env"} & set(row))
        self.assertLessEqual(set(row), set(effects.FIELDS) | effects.EXTRAS)

    def test_the_command_comes_from_the_running_cli_command(self):
        token = runtime.ACTIVE.set({"operation": "fetch", "warnings": []})
        try:
            effects.mkdir(self.tmp / "inside")
        finally:
            runtime.ACTIVE.reset(token)
        effects.mkdir(self.tmp / "outside")
        self.assertEqual(["fetch", None], [row["command"] for row in self.recorder.ops()])

    def test_a_temporary_folder_logs_its_creation_and_removal_by_its_parent(self):
        with effects.temp_dir(prefix="gb-x-", folder=self.tmp) as raw:
            made = Path(raw)
            (made / "a.txt").write_text("x", encoding="utf-8")
            self.assertTrue(made.is_dir())
        self.assertFalse(made.exists())
        with self.assertRaises(KeyError), effects.temp_dir(folder=self.tmp) as raw:
            second = Path(raw)
            raise KeyError("bug")
        self.assertFalse(second.exists())
        rows = self.recorder.ops()
        self.assertEqual(["fs.mkdir", "fs.rmtree"] * 2, [row["operation"] for row in rows])
        self.assertEqual({effects.redact_target(self.tmp)}, {row["target"] for row in rows})

    def test_kill_logs_its_target_and_pid_and_demands_a_target(self):
        with mock.patch.object(effects.os, "kill") as killed:
            effects.kill(4321, 15, target="serve")
            with self.assertRaises(TypeError):
                effects.kill(4321, 15)  # pyright: ignore[reportCallIssue]  # pylint: disable=missing-kwoa  # no target
        killed.assert_called_once_with(4321, 15)
        row = self.recorder.one()
        self.assertEqual(("proc.kill", "serve", 4321), (row["operation"], row["target"], row["pid"]))

    def test_a_plugin_load_block_logs_the_plugin_id(self):
        with effects.load_plugin("demo_export"):
            pass
        row = self.recorder.one()
        self.assertEqual(("plugin.load", "demo_export"), (row["operation"], row["target"]))

    def test_a_server_stopped_with_ctrl_c_logs_an_ok_stop_and_still_interrupts(self):
        server = mock.Mock()
        server.serve_forever.side_effect = KeyboardInterrupt
        with self.assertRaises(KeyboardInterrupt):
            effects.serve(server, address="127.0.0.1:8767")
        row = self.recorder.one()
        self.assertEqual(("server.stop", "127.0.0.1:8767", "ok"), (row["operation"], row["target"], row["outcome"]))

    def test_a_server_shut_down_from_another_thread_logs_an_ok_stop_and_returns(self):
        # `server.shutdown()` makes `serve_forever` return normally: no interrupt to re-raise.
        server = http.server.HTTPServer(("127.0.0.1", 0), http.server.BaseHTTPRequestHandler)
        self.addCleanup(server.server_close)
        stopper = threading.Timer(0.05, server.shutdown)
        stopper.start()
        self.addCleanup(stopper.join)
        self.assertIsNone(effects.serve(server, address="127.0.0.1:8767"))
        row = self.recorder.one()
        self.assertEqual(("server.stop", "127.0.0.1:8767", "ok"), (row["operation"], row["target"], row["outcome"]))

    @mock.patch.dict(os.environ)
    def test_open_url_logs_one_net_line_with_the_host_for_a_string_and_for_a_request(self):
        # The proxy of the environment must not divert the loopback GET.
        for name in ("HTTP_PROXY", "http_proxy", "HTTPS_PROXY", "https_proxy", "ALL_PROXY", "all_proxy"):
            os.environ.pop(name, None)

        class Handler(http.server.BaseHTTPRequestHandler):
            @override
            def do_GET(self):  # pylint: disable=invalid-name
                self.send_response(200)
                self.send_header("Content-Length", "5")
                self.end_headers()
                self.wfile.write(b"hello")

            def log_message(self, format, *args):  # noqa: A002  # pylint: disable=redefined-builtin
                pass

        server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
        self.addCleanup(server.server_close)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)
        url = f"http://127.0.0.1:{server.server_address[1]}/clip"
        for label, request in (("string", url), ("request", urllib.request.Request(url))):
            with self.subTest(request=label):
                self.recorder.calls.clear()
                with effects.open_url(request, timeout=5) as response:
                    self.assertEqual(b"hello", response.read())
                row = self.recorder.one()
                self.assertEqual(("net.get", "ok"), (row["operation"], row["outcome"]))
                self.assertIn("127.0.0.1", row["target"])

    def test_open_url_logs_the_operation_the_caller_names(self):
        response = mock.MagicMock()
        with mock.patch.object(effects.urllib.request, "urlopen", return_value=response):
            self.assertIs(response, effects.open_url("http://127.0.0.1:1/clip", timeout=5, operation="net.download"))
        row = self.recorder.one()
        self.assertEqual(("net.download", "ok"), (row["operation"], row["outcome"]))

    def test_every_operation_name_used_by_a_helper_is_known(self):
        self.assertTrue(effects.OPERATIONS)
        for name in effects.OPERATIONS:
            with self.subTest(name=name):
                area, _, verb = name.partition(".")
                self.assertTrue(area and verb and name == name.lower())


class OnlyOursTests(unittest.TestCase):
    @unittest.skipUnless(POSIX, "Windows has no write bit for the group")
    def test_the_group_and_the_others_lose_the_write_bit(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "state.json"
            with path.open("w", encoding="utf-8") as stream:
                path.chmod(0o666)
                effects.keep_ours(stream)
            self.assertEqual(0o644, stat.S_IMODE(path.stat().st_mode))

    def test_windows_does_not_ask_for_what_it_does_not_have(self):
        stream = mock.Mock()
        with mock.patch.object(effects.os, "name", "nt"):
            effects.keep_ours(stream)
        stream.fileno.assert_not_called()


class ErrorCodeTests(EffectsCase):
    """The `error_code` of the line is what the CLI would give the exception if it got there as it is."""

    def failing(self, exc):
        with self.assertRaises(type(exc)) as caught, effects.op("fs.write", self.tmp / "x"):
            raise exc
        self.assertIs(exc, caught.exception)
        return self.recorder.one()

    def test_exception_class_maps_to_the_cli_code_and_outcome(self):
        cases = [
            (PermissionError(errno.EACCES, "denied"), "IO_ERROR", "error"),
            (FileNotFoundError(errno.ENOENT, "gone"), "IO_ERROR", "error"),
            (ValueError("bad data"), "INVALID_DATA", "refused"),
            (UsageError("usage"), "USAGE_ERROR", "refused"),
            (PrerequisiteError("ffmpeg is missing"), "PREREQUISITE_MISSING", "refused"),
            (LockedError("busy"), "LOCKED", "refused"),
            (KeyError("bug"), "INTERNAL_ERROR", "error"),
            # An external tool that failed or ran out of time: an operation error, not a bug.
            (subprocess.TimeoutExpired(["x"], 1), "INVALID_DATA", "error"),
            (subprocess.CalledProcessError(2, ["yt-dlp"]), "INVALID_DATA", "error"),
            # Refusals of the core that are not a `ValueError`.
            (UnsafeFileError("link"), "INVALID_DATA", "refused"),
            (CollectError("failed"), "INVALID_DATA", "refused"),
            # A pip step that failed is a failure, not a refusal: the class says `outcome = "error"`.
            (_StepFailedError("pip failed", StepResult(1, ()), code="venv_failed"), "INVALID_DATA", "error"),
            (RuntimeError("bug"), "INTERNAL_ERROR", "error"),
            (KeyboardInterrupt(), "INTERRUPTED", "error"),
        ]
        for exc, code, outcome in cases:
            with self.subTest(exc=type(exc).__name__):
                self.recorder.calls.clear()
                row = self.failing(exc)
                self.assertEqual((code, outcome, type(exc).__name__), (row["error_code"], row["outcome"], row["error"]))

    def test_a_value_error_inside_usage_errors_logs_usage_error(self):
        with runtime.usage_errors(), contextlib.suppress(Exception):
            self.failing(ValueError("flag"))
        self.assertEqual("USAGE_ERROR", self.recorder.ops()[0]["error_code"])

    def test_the_line_never_carries_the_message_of_the_exception(self):
        self.failing(OSError(errno.EIO, "/path/secret token=abc123"))
        self.assertNotIn("abc123", repr(self.recorder.calls))
        self.assertNotIn("secret", repr(self.recorder.calls))


class RedactionTests(EffectsCase):
    def test_a_path_inside_the_project_is_relative_to_it(self):
        with mock.patch.dict(logs._state, {"project": self.tmp}):
            self.assertEqual("brolls/manifest.json", target_of(self.tmp / "brolls" / "manifest.json"))
            self.assertEqual("brolls", target_of(str(self.tmp / "brolls")))

    def test_a_name_the_core_does_not_give_itself_is_hashed_with_its_extension(self):
        # The beat folder comes from the title of the candidate and the clip from the shot name: none of it is logged.
        path = self.tmp / "entrega" / "01-show-ac-dc-live" / "opening-clip.MP4"
        with mock.patch.dict(logs._state, {"project": self.tmp}):
            shown = target_of(path)
            again = target_of(str(path))
        self.assertRegex(shown, r"^entrega/#[0-9a-f]{8}/#[0-9a-f]{8}\.mp4$")
        self.assertEqual(shown, again)
        self.assertNotIn("ac-dc", shown)
        self.assertNotIn("opening", shown)

    def test_a_path_inside_gb_home_is_relative_to_it(self):
        home = Path(os.environ["GB_HOME"])
        self.assertEqual("$GB_HOME/plugins.json", target_of(home / "plugins.json"))
        self.assertRegex(target_of(home / "plugins" / "demo_secret"), r"^\$GB_HOME/plugins/#[0-9a-f]{8}$")

    def test_a_path_outside_the_project_and_gb_home_is_only_a_hash(self):
        outside = self.tmp / "Clients" / "secret-client" / "clip.mov"
        shown = target_of(outside)
        self.assertRegex(shown, r"^#[0-9a-f]{8}\.mov$")
        self.assertEqual(shown, target_of(str(outside)))
        self.assertNotIn("secret-client", shown)

    def test_a_path_in_the_home_folder_is_never_spelled_out(self):
        with mock.patch.object(Path, "home", return_value=self.tmp / "person"):
            shown = target_of(self.tmp / "person" / "Videos" / "vacation.mp4")
        self.assertRegex(shown, r"^#[0-9a-f]{8}\.mp4$")

    def test_a_url_is_only_its_host(self):
        # The path of a URL can be the credential (Slack webhook, Dropbox link, Drive id,
        # token in the path): as in all the rest of the log, only the host.
        cases = {
            "https://user:password@api.example.com/v1/videos/123?api_key=SECRET&token=abc#frag": "api.example.com",
            "https://www.dropbox.com/s/a1b2c3d4e5f6g7h/Client_Acme_final.mp4?dl=1": "www.dropbox.com",
            joined(
                "https://hooks.slack.com/", "services/T00000000/B00000000/XXXXXXXXXXXXXXXXXXXXXXXX"
            ): "hooks.slack.com",
            "https://drive.google.com/file/d/1AbCdEfGhIjKlMnOpQrStUvWxYz012345/view": "drive.google.com",
            "https://api.example.com/v1/sk-proj-abcdefghijklmnopqrstuvwxyz0123/x": "api.example.com",
            "https://api.example.com/bot123456:AAHdqTcvCH1vGWJxfSeofSAs0K5PALDsaw/getMe": "api.example.com",
            "HTTPS://user:pw@Example.COM/a": "example.com",
            "http://127.0.0.1:8767/__ping": "127.0.0.1",
        }
        for url, host in cases.items():
            with self.subTest(url=url):
                self.assertEqual(host, target_of(url))

    def test_a_command_is_the_name_of_its_executable_only(self):
        argv = ["/opt/tools/bin/yt-dlp", "--add-header", "Authorization: Bearer SECRET", "https://x.test/?sig=1"]
        self.assertEqual("yt-dlp", target_of(argv))

    def test_a_list_command_is_an_exact_path_never_split_into_words(self):
        """argv[0] of a list is one path: a blank in a folder name is part of it, a backslash is no escape."""
        cases = {
            r"C:\ProgramData\chocolatey\bin\ffmpeg.exe": "ffmpeg",
            r"C:/ProgramData/chocolatey/bin/ffmpeg.EXE": "ffmpeg",
            r"C:\Program Files\ffmpeg\bin\ffmpeg.exe": "ffmpeg",
            r"C:\Program Files (x86)\ff\ffmpeg.exe": "ffmpeg",
            r"\\server\my share\bin\ffmpeg.exe": "ffmpeg",
            r"\\server\share\bin\ffprobe.exe": "ffprobe",
            r".\ffmpeg.exe": "ffmpeg",
            r"bin\ffmpeg.exe": "ffmpeg",
            r"..\tools\yt-dlp.exe": "yt-dlp",
            r"node_modules\.bin\playwright-cli.cmd": "playwright-cli.cmd",
            "/Users/Review Team/bin/yt-dlp": "yt-dlp",
            "/usr/local/bin/ffmpeg": "ffmpeg",
            "/usr/bin/python3.14": "python3.14",
            "ffmpeg": "ffmpeg",
            "C:\\": "-",
            "C:/": "-",
            r"\\server\share": "-",
            "": "-",
        }
        for command, tool in cases.items():
            for kind in (list, tuple):
                with self.subTest(command=command, kind=kind.__name__):
                    shown = target_of(kind([command, "-version"]))
                    self.assertEqual(tool, shown)
                    self.assertEqual(tool, effects._executable(command))
                    for fragment in ("Program", "Team", "Review", "server", "my share", "chocolatey"):
                        self.assertNotIn(fragment, shown)

    def test_only_a_shell_text_is_split_into_words(self):
        cases = {
            r"C:\ProgramData\chocolatey\bin\ffmpeg.exe -i x": "ffmpeg",
            r'"C:\Program Files\ff\ffmpeg.exe" -i x': "ffmpeg",
            r'"C:\Program Files (x86)\ff\ffmpeg.exe" -i x': "ffmpeg",
            r"C:\Tools\yt-dlp.exe --cookies x": "yt-dlp",
            r"bin\ffmpeg.exe -i x": "ffmpeg",
            r".\ffmpeg.exe -i x": "ffmpeg",
            r"\\server\share\bin\ffprobe.exe -v": "ffprobe",
            "/opt/tools/bin/yt-dlp --cookies x": "yt-dlp",
            "echo --api-key=SECRET": "echo",
            'ffmpeg -i "/srv/client/secret.mov': "ffmpeg",
            "C:/tools/ffmpeg.EXE 'no end": "ffmpeg",
            "   ": "-",
            "": "-",
            "C:\\ -x": "-",
        }
        for command, tool in cases.items():
            with self.subTest(command=command):
                self.assertEqual(tool, effects._executable(command, shell_text=True))
                shown = target_of([effects.ShellText(command)])
                self.assertEqual(tool, shown)
                self.assertNotIn("SECRET", shown)
                self.assertNotIn("client", shown)
                self.assertNotIn("secret", shown)

    def test_run_marks_a_string_command_as_shell_text_and_a_path_as_a_path(self):
        with (
            mock.patch.object(effects.subprocess, "run", return_value=subprocess.CompletedProcess([], 0)),
            mock.patch.object(effects, "op", wraps=effects.op) as spy,
        ):
            effects.run("echo --api-key=SECRET", shell=True)  # noqa: S604
            effects.run(Path("/Users/Review Team/bin/yt-dlp"))
            effects.run(["/Users/Review Team/bin/yt-dlp", "-x"])
            seen = [call.args[1] for call in spy.call_args_list]
        self.assertIsInstance(seen[0][0], effects.ShellText)
        self.assertNotIsInstance(seen[1][0], effects.ShellText)
        self.assertNotIsInstance(seen[2][0], effects.ShellText)
        self.assertEqual(["echo", "yt-dlp", "yt-dlp"], [row["target"] for row in self.recorder.ops()])
        self.assertNotIn("Team", repr(self.recorder.calls))

    def test_a_logged_operation_carries_only_the_redacted_target(self):
        argv = [sys.executable, "-c", "pass", "--password=SECRET"]
        effects.run(argv, check=True)
        row = self.recorder.one()
        self.assertEqual(Path(sys.executable).name.removesuffix(".exe"), row["target"])
        self.assertNotIn("SECRET", repr(self.recorder.calls))

    def test_a_shell_string_command_logs_only_its_first_word(self):
        effects.run("echo --api-key=SECRET", shell=True, check=False, capture_output=True)  # noqa: S604
        row = self.recorder.one()
        self.assertEqual("echo", row["target"])
        self.assertNotIn("SECRET", repr(self.recorder.calls))
        self.assertEqual("yt-dlp", target_of((effects.ShellText("/opt/bin/yt-dlp --cookies x"),)))

    def test_a_plain_text_target_that_is_not_an_id_is_hashed(self):
        for text in (
            joined("Client Acme secret ghp_", "ABCDEF1234567890abcdef1234567890abcd"),
            joined("ghp_", "ABCDEF1234567890abcdef1234567890abcd"),
            "sk-live-SECRET1234567890abcdefgh",
            joined("xoxb-", "1234-5678-abcdefghijkl"),
            "token=abc123",
        ):
            with self.subTest(text=text):
                shown = target_of(text)
                self.assertRegex(shown, r"^#[0-9a-f]{8}$")
        for text in ("demo_export", "127.0.0.1:8767", "getbrolls.profile", "serve-12", "local:abc:shot:x"):
            with self.subTest(text=text):
                self.assertEqual(text, target_of(text))

    def test_an_id_stays_as_it_is_and_a_long_text_is_hashed(self):
        self.assertEqual("demo_export", target_of("demo_export"))
        self.assertRegex(target_of("x" * 500), r"^#[0-9a-f]{8}$")  # too long for an id: only the hash

    def test_redaction_never_raises(self):
        class Broken(os.PathLike):
            def __fspath__(self):
                raise RuntimeError("broken")

        self.assertEqual("-", target_of(Broken()))


class SaltedHashTests(EffectsCase):
    """The hash of a name is an HMAC with the salt of this installation, and only the last name keeps its extension."""

    def setUp(self):
        super().setUp()
        self.home = self.tmp / "gbhome"
        env = mock.patch.dict(os.environ, {"GB_HOME": str(self.home)})
        env.start()
        self.addCleanup(env.stop)
        self.project = self.tmp / "proj"
        salts = mock.patch.dict(effects_salt._salts, clear=True)
        salts.start()
        self.addCleanup(salts.stop)
        effects_salt._salt_warned.clear()
        state = mock.patch.dict(logs._state, {"project": self.project})
        state.start()
        self.addCleanup(state.stop)

    def salt_file(self):
        return self.home / effects_salt.SALT_FILE

    def test_the_salt_is_created_once_private_and_never_logged(self):
        self.assertFalse(self.salt_file().exists())
        first = target_of(self.project / "entrega" / "reviewer.notes")
        salt = self.salt_file().read_text(encoding="utf-8").strip()
        self.assertRegex(salt, r"^[0-9a-f]{64}$")
        if POSIX:
            self.assertEqual(0o600, stat.S_IMODE(self.salt_file().stat().st_mode))
        self.assertEqual(first, target_of(self.project / "entrega" / "reviewer.notes"))
        effects.mkdir(self.project / "entrega" / "reviewer.notes", parents=True)
        self.assertNotIn(salt, repr(self.recorder.calls))

    def test_the_hash_is_not_a_plain_sha256_of_the_name(self):
        shown = target_of(self.project / "entrega" / "reviewer-notes")
        plain = "#" + hashlib.sha256(b"reviewer-notes").hexdigest()[:8]
        self.assertNotEqual(f"entrega/{plain}", shown)
        self.assertRegex(shown, r"^entrega/#[0-9a-f]{8}$")

    def test_another_installation_gets_other_hashes(self):
        shown = target_of(self.project / "entrega" / "reviewer-notes")
        with mock.patch.dict(os.environ, {"GB_HOME": str(self.tmp / "other")}):
            self.assertNotEqual(shown, target_of(self.project / "entrega" / "reviewer-notes"))

    def test_an_unreadable_salt_never_falls_back_to_an_unsalted_hash(self):
        self.home.mkdir()
        self.salt_file().write_text("short\n", encoding="utf-8")
        shown = target_of(self.project / "entrega" / "reviewer-notes")
        self.assertNotEqual("entrega/#" + hashlib.sha256(b"reviewer-notes").hexdigest()[:8], shown)
        self.assertRegex(self.salt_file().read_text(encoding="utf-8"), r"^[0-9a-f]{64}\n$")  # replaced, not edited

    def warnings(self):
        return [fields["reason"] for _level, name, fields in self.recorder.calls if name == "log_salt_unavailable"]

    def fresh_process(self):
        effects_salt._salts.clear()
        effects_salt._salt_warned.clear()

    def test_a_linked_salt_is_never_followed_and_warns_once(self):
        self.home.mkdir()
        elsewhere = self.tmp / "other-salt"
        elsewhere.write_text("ab" * 32 + "\n", encoding="ascii")
        self.salt_file().symlink_to(elsewhere)
        target_of(self.project / "entrega" / "a")
        target_of(self.project / "entrega" / "b")
        self.assertEqual(["link"], self.warnings())
        self.assertTrue(self.salt_file().is_symlink())
        self.assertEqual("link", effects.salt_state())

    def test_a_malformed_salt_warns_and_is_replaced_by_a_good_one(self):
        self.home.mkdir()
        self.salt_file().write_text("not-a-salt\n", encoding="utf-8")
        self.assertEqual("malformed", effects.salt_state())
        first = target_of(self.project / "entrega" / "a")
        self.assertEqual(["malformed"], self.warnings())
        self.assertRegex(self.salt_file().read_text(encoding="ascii").strip(), r"^[0-9a-f]{64}$")
        self.fresh_process()
        self.assertEqual(first, target_of(self.project / "entrega" / "a"))
        self.assertEqual("ok", effects.salt_state())

    def repair_into(self, results):
        results.append(effects_salt._create_salt(self.salt_file(), swap=True))

    def test_without_flock_two_racing_repairers_keep_the_same_salt(self):
        """Without `fcntl` (Windows), the repair of the salt goes through a lock file in `$GB_HOME`."""
        self.home.mkdir()
        real_aside = effects_salt._set_aside

        def slow_aside(path):
            time.sleep(0.02)  # widens the window between check and swap, where the race happens
            real_aside(path)

        with mock.patch.object(logs, "fcntl", None), mock.patch.object(effects_salt, "_set_aside", slow_aside):
            for round_number in range(15):
                self.salt_file().write_text("not-a-salt\n", encoding="utf-8")
                results = []
                workers = [threading.Thread(target=self.repair_into, args=(results,)) for _ in range(2)]
                for worker in workers:
                    worker.start()
                for worker in workers:
                    worker.join()
                final = effects_salt._inspect_salt(self.salt_file())
                with self.subTest(round=round_number):
                    self.assertEqual([final, final], results)
        self.assertFalse([p for p in self.home.iterdir() if p.name.startswith(effects_salt.SALT_FILE + ".")])
        lock = self.home / effects_salt.SALT_REPAIR_LOCK
        self.assertTrue(lock.exists())
        self.assertFalse(lock.name.startswith(effects_salt.SALT_FILE))

    def test_a_repair_removes_the_malformed_file_and_old_leftovers(self):
        self.home.mkdir()
        self.salt_file().write_text("not-a-salt\n", encoding="utf-8")
        (self.home / f"{effects_salt.SALT_FILE}.bad-old").write_text("x", encoding="utf-8")
        target_of(self.project / "entrega" / "a")
        self.assertEqual([effects_salt.SALT_FILE], visible_names(self.home))
        self.assertEqual("ok", effects.salt_state())

    @unittest.skipUnless(POSIX and effective_uid() != 0, "POSIX permissions, without root")
    def test_a_read_only_home_warns_and_uses_a_salt_of_the_process(self):
        self.home.mkdir()
        self.home.chmod(0o500)
        self.addCleanup(self.home.chmod, 0o700)
        shown = target_of(self.project / "entrega" / "reviewer-notes")
        self.assertRegex(shown, r"^entrega/#[0-9a-f]{8}$")
        self.assertEqual(["readonly"], self.warnings())
        self.assertEqual("readonly", effects.salt_state())
        self.assertEqual([], sorted(self.home.iterdir()))

    @unittest.skipUnless(POSIX and effective_uid() != 0, "POSIX permissions, without root")
    def test_doctor_tells_a_home_that_cannot_hold_the_salt_from_one_that_will(self):
        self.assertEqual("missing", effects.salt_state())  # `$GB_HOME` does not exist yet: the 1st line creates it
        locked = self.tmp / "locked"
        locked.mkdir()
        locked.chmod(0o500)
        self.addCleanup(locked.chmod, 0o700)
        with mock.patch.dict(os.environ, {"GB_HOME": str(locked / "home")}):
            self.assertEqual("readonly", effects.salt_state())
        self.assertFalse(self.home.exists())

    def test_without_hardlinks_the_salt_is_created_in_place_and_stays_stable(self):
        with mock.patch.object(Path, "hardlink_to", side_effect=OSError(errno.ENOTSUP, "no links")):
            first = target_of(self.project / "entrega" / "a")
            self.fresh_process()
            second = target_of(self.project / "entrega" / "a")
        self.assertEqual(first, second)
        self.assertEqual([effects_salt.SALT_FILE], sorted(p.name for p in self.home.iterdir()))
        self.assertEqual([], self.warnings())
        if POSIX:
            self.assertEqual(0o600, stat.S_IMODE(self.salt_file().stat().st_mode))

    def test_a_reader_waits_for_a_salt_still_being_written(self):
        self.home.mkdir()
        self.salt_file().write_text("", encoding="ascii")
        salt = "cd" * 32

        def finish():
            time.sleep(0.05)
            self.salt_file().write_text(salt + "\n", encoding="ascii")

        writer = threading.Thread(target=finish)
        writer.start()
        state, found = effects_salt._inspect_salt(self.salt_file())
        writer.join()
        self.assertEqual(("ok", bytes.fromhex(salt)), (state, found))

    def test_only_the_last_name_keeps_an_extension_and_only_a_known_one(self):
        cases = {
            ("entrega", "reviewer.notes"): r"^entrega/#[0-9a-f]{8}$",
            ("entrega", "reviewer.notes", "clip.MP4"): r"^entrega/#[0-9a-f]{8}/#[0-9a-f]{8}\.mp4$",
            ("entrega", "Client.Acme", "note.secret"): r"^entrega/#[0-9a-f]{8}/#[0-9a-f]{8}$",
            ("entrega", "captions.srt"): r"^entrega/#[0-9a-f]{8}\.srt$",
        }
        for parts, pattern in cases.items():
            with self.subTest(parts=parts):
                shown = target_of(self.project.joinpath(*parts))
                self.assertRegex(shown, pattern)
                self.assertNotIn("notes", shown)
                self.assertNotIn("Acme", shown)


class LoggingNeverBreaksTheOperationTests(unittest.TestCase):
    def test_a_failing_emitter_does_not_break_nor_change_the_operation(self):
        with tempfile.TemporaryDirectory() as raw:
            path = Path(raw) / "a.txt"
            with (
                mock.patch.object(logs, "event", side_effect=RuntimeError("broken log")),
                mock.patch.object(effects._logger, "isEnabledFor", return_value=True),
            ):
                effects.write_text(path, "content", encoding="utf-8")
                with self.assertRaises(FileExistsError):
                    effects.write_text(path, "other", exclusive=True, encoding="utf-8")
            self.assertEqual("content", path.read_text(encoding="utf-8"))

    def test_an_unwritable_log_file_drops_the_line_and_the_operation_goes_on(self):
        with tempfile.TemporaryDirectory() as raw:
            project = Path(raw) / "proj"
            (project / "brolls").mkdir(parents=True)
            # A folder in place of the log file: the handler cannot open it, the line is dropped.
            (project / "brolls" / logs.LOG_FILENAME).mkdir()
            logs.configure(project, read_only=False)
            try:
                effects.write_text(project / "brolls" / "x.txt", "ok", encoding="utf-8")
            finally:
                logs.shutdown()
            self.assertEqual("ok", (project / "brolls" / "x.txt").read_text(encoding="utf-8"))

    def test_a_disabled_logger_skips_redaction_entirely(self):
        with (
            tempfile.TemporaryDirectory() as raw,
            mock.patch.object(effects._logger, "isEnabledFor", return_value=False),
            mock.patch.object(effects, "redact_target", side_effect=AssertionError("redacted without need")),
        ):
            effects.mkdir(Path(raw) / "new")


if __name__ == "__main__":
    unittest.main()
