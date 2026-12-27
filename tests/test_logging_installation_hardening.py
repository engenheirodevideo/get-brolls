"""The installation log does not trust the folder it finds, and several CLIs write it at the same time.

`$GB_HOME` and `logs/` only appear with the first line, both 0700. A `logs/` that is a link, is not
a folder or belongs to another person is refused: the line is dropped and the command goes on as usual.
The file opens without following a link, and the rotation only renames: it never follows a link or changes
its mode. Checking whether `app_log` exists never raises, and the rotation between processes neither loses a
line nor rotates the same generation twice.
"""

import json
import logging
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path
from unittest.mock import patch

# The skill's personal folder goes to a temp dir: no test touches ~/.getbrolls.
import _isolation  # noqa: F401  (import effect: sets GB_HOME)  # pylint: disable=unused-import
from _cli import run_cli
from _logs import events
from _paths import CLI_ARGV, ROOT
from _posix import effective_uid

from getbrolls import _paths, logs, runtime

# pylint: disable=protected-access
# The handler and the rotation are internal to `logs`; here they are exercised directly, like two
# processes that write the same file.

POSIX = os.name != "nt"
ROOT_USER = POSIX and effective_uid() == 0


def _can_symlink(folder):
    probe = Path(folder) / "probe-link"
    try:
        probe.symlink_to(folder, target_is_directory=True)
    except (OSError, NotImplementedError):
        return False
    probe.unlink()
    return True


def _raw_run(*args, env):
    return subprocess.run(
        [*CLI_ARGV, *map(str, args)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env={**os.environ, **env},
        check=False,
    )


def _envelope(done):
    """The error JSON: the last line of stderr that is not empty (the ones before are from the log mirror)."""
    lines = [line for line in done.stderr.splitlines() if line.strip()]
    return json.loads(lines[-1])


class Scratch(unittest.TestCase):
    """A folder for one test only, with `GB_HOME` inside it (not created yet)."""

    def setUp(self):
        self.base = Path(tempfile.mkdtemp(prefix="gb-home-hardening-")).resolve()
        self.addCleanup(shutil.rmtree, self.base, ignore_errors=True)
        self.home = self.base / "gbhome"
        self.env = {"GB_HOME": str(self.home)}

    @property
    def folder(self):
        return self.home / "logs"

    @property
    def log(self):
        return self.folder / "getbrolls.log"

    def configure(self, **extra):
        env = {"GB_HOME": str(self.home), "GB_LOG_LEVEL": "DEBUG", "GB_LOG_STDERR": "", **extra}
        with patch.dict(os.environ, env):
            logs.configure(None, read_only=True, installation=True)
        self.addCleanup(logs.shutdown)

    def line(self, name="probe", **fields):
        logs.event(logs.get("probe"), logging.INFO, name, **fields)

    def refused_command(self, **extra):
        """A command that changes the installation and fails the usual way (a client that does not exist)."""
        done = _raw_run("client", "--action", "remove", "--slug", "nobody", env={**self.env, **extra})
        self.assertEqual(1, done.returncode, done.stderr)
        self.assertNotIn("Traceback", done.stderr)
        envelope = _envelope(done)
        self.assertEqual("INVALID_DATA", envelope["error_code"])
        return envelope


class FreshHomeTests(Scratch):
    @unittest.skipUnless(POSIX, "POSIX permissions")
    def test_a_missing_gb_home_and_its_logs_folder_are_created_0700(self):
        previous = os.umask(0o022)
        try:
            run_cli("plugins", "--action", "enable", "--id", "ghost", env=self.env, expect=1)
        finally:
            os.umask(previous)
        self.assertEqual(0o700, stat.S_IMODE(self.home.stat().st_mode))
        self.assertEqual(0o700, stat.S_IMODE(self.folder.stat().st_mode))
        self.assertEqual(0o600, stat.S_IMODE(self.log.stat().st_mode))

    def test_nothing_is_created_before_the_first_line(self):
        self.configure()
        self.assertFalse(self.home.exists())
        self.line()
        self.assertIn("event=probe", self.log.read_text(encoding="utf-8"))

    def test_a_level_that_filters_every_line_creates_nothing(self):
        self.configure(GB_LOG_LEVEL="ERROR")
        self.line()
        self.assertFalse(self.home.exists())


class RefusedFolderTests(Scratch):
    def setUp(self):
        super().setUp()
        self.home.mkdir()
        self.outside = self.base / "outside"
        self.outside.mkdir()

    def test_a_logs_link_is_refused_and_nothing_is_written_through_it(self):
        if not _can_symlink(self.base):
            self.skipTest("this system does not create symlinks")
        self.folder.symlink_to(self.outside, target_is_directory=True)
        envelope = self.refused_command()
        self.assertEqual([], list(self.outside.iterdir()), "the log wrote outside GB_HOME")
        self.assertIsNone(envelope["app_log"])

    def test_a_log_file_link_is_never_followed_nor_chmodded(self):
        if not _can_symlink(self.base):
            self.skipTest("this system does not create symlinks")
        self.folder.mkdir(mode=0o700)
        victim = self.outside / "victim.txt"
        victim.write_text("content of the victim\n", encoding="utf-8")
        victim.chmod(0o644)
        before = stat.S_IMODE(victim.stat().st_mode)
        self.log.symlink_to(victim)
        envelope = self.refused_command()
        self.assertEqual("content of the victim\n", victim.read_text(encoding="utf-8"))
        self.assertEqual(before, stat.S_IMODE(victim.stat().st_mode))
        self.assertIsNone(envelope["app_log"])

    @unittest.skipUnless(POSIX, "POSIX permissions")
    def test_an_existing_wider_logs_folder_is_tightened_to_0700(self):
        self.folder.mkdir()
        self.folder.chmod(0o755)
        self.refused_command()
        self.assertEqual(0o700, stat.S_IMODE(self.folder.stat().st_mode))
        self.assertIn("event=client_refused", self.log.read_text(encoding="utf-8"))

    def test_a_file_in_place_of_the_folder_never_breaks_the_command(self):
        self.folder.write_text("not a folder", encoding="utf-8")
        envelope = self.refused_command()
        self.assertEqual("not a folder", self.folder.read_text(encoding="utf-8"))
        self.assertIsNone(envelope["app_log"])

    @unittest.skipUnless(POSIX, "POSIX owner")
    def test_a_logs_folder_of_another_user_is_refused(self):
        self.folder.mkdir(mode=0o700)
        self.log.write_text("old line\n", encoding="utf-8")
        someone_else = effective_uid() + 1
        with patch.object(os, "geteuid", return_value=someone_else):
            self.configure()
            self.line()
            with patch.dict(os.environ, self.env):
                self.assertIsNone(logs.log_path(None))
        self.assertEqual("old line\n", self.log.read_text(encoding="utf-8"))

    def test_a_backup_link_is_moved_by_the_rotation_never_followed(self):
        if not _can_symlink(self.base):
            self.skipTest("this system does not create symlinks")
        self.folder.mkdir(mode=0o700)
        victim = self.outside / "victim.txt"
        victim.write_text("content of the victim\n", encoding="utf-8")
        victim.chmod(0o644)
        before = stat.S_IMODE(victim.stat().st_mode)
        (self.folder / "getbrolls.log.1").symlink_to(victim)
        with patch.object(logs, "MAX_BYTES", 400):
            self.configure()
            for index in range(40):
                self.line("filler", i=index, pad="x" * 40)
        self.assertEqual("content of the victim\n", victim.read_text(encoding="utf-8"))
        self.assertEqual(before, stat.S_IMODE(victim.stat().st_mode))


def _handler(path, max_bytes=400):
    handler = logs._PrivateFileHandler(path, max_bytes=max_bytes, backup_count=3, private_home=True)
    handler.setFormatter(logging.Formatter("%(message)s"))
    return handler


def _emit(handler, message):
    handler.handle(logging.makeLogRecord({"msg": message, "levelno": logging.INFO, "levelname": "INFO"}))


class RotationTests(Scratch):
    def setUp(self):
        super().setUp()
        self.folder.mkdir(parents=True, mode=0o700)
        for index in (1, 2, 3):
            (self.folder / f"getbrolls.log.{index}").write_text(f"generation {index}\n", encoding="utf-8")
        self.log.write_text("current\n", encoding="utf-8")

    def backup(self, index):
        return (self.folder / f"getbrolls.log.{index}").read_text(encoding="utf-8")

    def lines(self):
        return self.log.read_text(encoding="utf-8").splitlines()

    def test_a_rotation_that_cannot_move_the_active_file_keeps_every_line_and_every_backup(self):
        """On Windows, renaming a file that another program has open fails: nothing rotates and nothing is dropped."""
        original = Path.replace

        def busy(path, target):
            if path.name == "getbrolls.log":
                raise PermissionError(13, "in use by another process")
            return original(path, target)

        handler = _handler(self.log)
        with patch.object(Path, "replace", busy):
            for index in range(20):
                _emit(handler, f"line {index} " + "x" * 40)
        self.assertEqual(["current", *(f"line {index} " + "x" * 40 for index in range(20))], self.lines())
        self.assertEqual(["generation 1\n", "generation 2\n", "generation 3\n"], [self.backup(n) for n in (1, 2, 3)])
        self.assertFalse((self.folder / "getbrolls.log.rotating").exists())

    def test_a_writer_follows_a_rotation_made_by_another_one(self):
        """Two handlers on the same file are two processes: neither writes to the backup of the other."""
        first, second = _handler(self.log), _handler(self.log)
        _emit(second, "b-before")
        index = 0
        while self.backup(1) == "generation 1\n":
            _emit(first, f"a{index} " + "x" * 40)
            index += 1
        rotated = self.backup(1)
        _emit(second, "b-after")
        self.assertIn("b-after", self.lines())
        self.assertEqual(rotated, self.backup(1), "the second one wrote to the file already rotated")
        self.assertIn("b-before", rotated)
        self.assertEqual(("generation 1\n", "generation 2\n"), (self.backup(2), self.backup(3)))
        self.assertFalse((self.folder / "getbrolls.log.4").exists())

    def test_no_rotation_happens_without_the_lock_and_no_line_is_dropped(self):
        handler = _handler(self.log)
        with (
            patch.object(logs, "ROTATION_LOCK_WAIT_S", 0.05),
            runtime.try_lock(self.folder / logs.ROTATION_LOCK, 0) as held,
        ):
            self.assertTrue(held)
            for index in range(20):
                _emit(handler, f"locked {index} " + "x" * 40)
        self.assertEqual(20, sum(line.startswith("locked") for line in self.lines()))
        self.assertEqual("generation 1\n", self.backup(1), "rotated without the lock")
        _emit(handler, "free")
        self.assertEqual(["free"], self.lines())
        self.assertIn("locked 19", self.backup(1))

    def test_writers_in_separate_processes_lose_no_line(self):
        script = textwrap.dedent(
            """
            import logging, sys
            sys.path.insert(0, sys.argv[1])
            from getbrolls import logs
            logs.MAX_BYTES = 6000
            logs.configure(None, read_only=True, installation=True)
            for index in range(30):
                logs.event(logs.get("probe"), logging.INFO, "line", p=sys.argv[2], i=index, pad="x" * 60)
            logs.shutdown()
            """
        )
        env = {**os.environ, "GB_HOME": str(self.home), "GB_LOG_LEVEL": "INFO", "GB_LOG_STDERR": ""}
        workers = [
            subprocess.Popen(  # pylint: disable=consider-using-with
                [sys.executable, "-c", script, str(ROOT / "scripts"), str(n)], env=env
            )
            for n in range(4)
        ]
        for worker in workers:
            self.assertEqual(0, worker.wait(timeout=120))
        files = [path for path in (self.log, *(self.folder / f"getbrolls.log.{n}" for n in (1, 2, 3))) if path.exists()]
        rows = events([line for path in files for line in path.read_text(encoding="utf-8").splitlines()], "line")
        seen = sorted((row["p"], int(row["i"])) for row in rows)
        self.assertEqual(sorted((str(p), i) for p in range(4) for i in range(30)), seen)
        self.assertFalse(self.backup(1).startswith("generation"), "no rotation happened")
        self.assertFalse((self.folder / "getbrolls.log.4").exists())
        self.assertFalse((self.folder / "getbrolls.log.rotating").exists())


class ExistenceCheckTests(Scratch):
    def test_log_path_never_raises(self):
        def denied(*_args, **_kwargs):
            raise PermissionError(13, "no permission")

        # Python 3.11 and 3.12: `Path.is_file()` re-raises EACCES; a denied `stat` must not become a traceback.
        with patch.dict(os.environ, self.env), patch.object(os, "lstat", denied), patch.object(os, "stat", denied):
            self.assertIsNone(logs.log_path(None))
            self.assertIsNone(logs.log_path(str(self.base)))

    def test_a_log_file_link_is_not_reported(self):
        if not _can_symlink(self.base):
            self.skipTest("this system does not create symlinks")
        self.folder.mkdir(parents=True, mode=0o700)
        target = self.base / "other.log"
        target.write_text("x\n", encoding="utf-8")
        self.log.symlink_to(target)
        with patch.dict(os.environ, self.env):
            self.assertIsNone(logs.log_path(None))

    def tighten(self, path):
        path.chmod(0)
        self.addCleanup(path.chmod, 0o700)

    @unittest.skipUnless(POSIX and not ROOT_USER, "POSIX permissions, without root")
    def test_the_strict_checks_raise_on_an_unreadable_folder_in_every_python(self):
        # Since 3.14, `Path.exists()`/`is_dir()`/`is_file()` answer EACCES with `False`; the
        # strict checks raise as in 3.11, and something really absent is still `False`.
        locked = self.base / "locked"
        locked.mkdir()
        self.tighten(locked)
        for check in (_paths.strict_exists, _paths.strict_is_dir, _paths.strict_is_file):
            with self.subTest(check=check.__name__):
                with self.assertRaises(PermissionError):
                    check(locked / "x")
                self.assertFalse(check(self.base / "does-not-exist" / "x"))
                self.assertFalse(check(self.base / "x\0y"))

    @unittest.skipUnless(POSIX and not ROOT_USER, "POSIX permissions, without root")
    def test_an_unreadable_logs_folder_still_ends_in_the_json_envelope(self):
        self.folder.mkdir(parents=True, mode=0o700)
        self.tighten(self.folder)
        for args in (
            ("client", "--action", "show", "--slug", "nobody"),
            ("client", "--action", "remove", "--slug", "x"),
        ):
            with self.subTest(args=args):
                done = _raw_run(*args, env=self.env)
                self.assertEqual(1, done.returncode, done.stderr)
                self.assertNotIn("Traceback", done.stderr)
                envelope = _envelope(done)
                self.assertEqual("INVALID_DATA", envelope["error_code"])
                self.assertIsNone(envelope["app_log"])

    @unittest.skipUnless(POSIX and not ROOT_USER, "POSIX permissions, without root")
    def test_an_unreadable_gb_home_still_ends_in_the_json_envelope(self):
        self.home.mkdir()
        self.tighten(self.home)
        done = _raw_run("plugins", "--action", "remove", "--id", "nope", env=self.env)
        self.assertEqual(1, done.returncode, done.stderr)
        self.assertNotIn("Traceback", done.stderr)
        envelope = _envelope(done)
        # The refusal comes before the log (not even the `.env` of $GB_HOME can be checked), as an I/O error on
        # the person's side that is not about the `.env` itself: the early envelope, without `app_log`.
        self.assertEqual("IO_ERROR", envelope["error_code"])
        self.assertIn("$GB_HOME/.env (", envelope["error"])
        self.assertNotIn(str(self.home), envelope["error"])
        self.assertNotIn("app_log", envelope)

    @unittest.skipUnless(POSIX and not ROOT_USER, "POSIX permissions, without root")
    def test_an_unreadable_project_folder_still_ends_in_one_json_envelope(self):
        # Python 3.11 and 3.12: `Path.is_dir()` re-raises EACCES. A project folder without
        # permission is an I/O error on the person's side: neither the refusal of the stage command, nor
        # the destination of the diagnostics, nor the audit log may become a traceback.
        project = self.base / "locked"
        project.mkdir()
        self.tighten(project)
        tree = self.base / "locked-tree" / "brolls"
        tree.mkdir(parents=True)
        self.tighten(tree)
        for folder in (project, project / "p", tree.parent):
            for command in ("status", "references", "review", "deliver", "approve", "init"):
                with self.subTest(command=command, folder=folder.name):
                    args = ("--candidate", "x", "--by", "reviewer") if command == "approve" else ()
                    done = _raw_run(command, *args, "--project", folder, env=self.env)
                    self.assertNotIn("Traceback", done.stderr)
                    self.assertEqual(1, done.returncode, done.stderr)
                    self.assertEqual("IO_ERROR", _envelope(done)["error_code"])


if __name__ == "__main__":
    unittest.main()
