"""A lock held by someone else is `LockedError` (LOCKED, exit 1), not a usage error or a data error.

The store of trusted profiles and the index of the personal library belong to the same family
as the other locks (project, analysis/, runtime, plugins, clients, templates).
"""

import argparse
import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import _isolation  # noqa: F401  (import effect: sets GB_HOME)  # pylint: disable=unused-import
import _paths  # noqa: F401  (import effect: puts scripts/ on sys.path)  # pylint: disable=unused-import
from _cli import run_cli

from getbrolls import library, profile, profile_trust, runtime
from getbrolls.errors import LockedError


class LockedErrorTests(unittest.TestCase):
    def setUp(self):
        self.home = Path(tempfile.mkdtemp(prefix="gb-locks-"))
        self.addCleanup(shutil.rmtree, self.home, ignore_errors=True)

    def test_busy_trust_store_is_locked_error(self):
        with (
            patch.object(profile_trust, "LOCK_TIMEOUT_S", 0.0),
            patch.object(runtime, "_acquire_lock", side_effect=BlockingIOError),
            self.assertRaises(LockedError) as raised,
        ):
            profile._update_store(self.home, lambda _profiles: False)  # pylint: disable=protected-access
        self.assertIn(profile.TRUST_FILE, str(raised.exception))

    def test_busy_library_index_is_locked_error(self):
        with patch.dict(os.environ, {"GB_HOME": str(self.home)}):
            lock = library.library_dir() / "index.lock"
            lock.parent.mkdir(parents=True, exist_ok=True)
            lock.write_text("", encoding="utf-8")
            with (
                patch.object(library, "LOCK_TIMEOUT_S", 0.0),
                self.assertRaises(LockedError) as raised,
                library._locked(),  # pylint: disable=protected-access
            ):
                pass
        self.assertIn("index.lock", str(raised.exception))
        self.assertTrue(lock.exists(), "the lock of another process is not deleted")


class MissingProjectTests(unittest.TestCase):
    def test_stage_command_on_a_missing_project_creates_nothing(self):
        # A typo in the `--project` of a stage command must not create an empty project
        # (no `brolls/`, no lock, no log) only to refuse the candidate afterwards.
        with tempfile.TemporaryDirectory() as tmp:
            missing = Path(tmp) / "missing"
            error = run_cli("approve", "--candidate", "x", "--by", "reviewer", project=missing, expect=1)
            self.assertEqual("INVALID_DATA", error["error_code"])
            self.assertIn("Project not found at", error["error"])
            self.assertIn("no file was created", error["error"])
            self.assertFalse(missing.exists())

    def test_every_stage_command_refuses_a_folder_that_does_not_exist(self):
        with tempfile.TemporaryDirectory() as tmp:
            missing = Path(tmp) / "folder"
            for command in runtime.STAGE_COMMANDS:
                with self.subTest(command=command):
                    with self.assertRaises(runtime.OperationError) as raised:
                        runtime.audited(
                            argparse.Namespace(command=command, project=str(missing)),
                            lambda _args: self.fail("the command must not run"),
                        )
                    self.assertIn("Project not found at", raised.exception.payload["message"])
                    self.assertFalse(missing.exists())

    def test_a_stage_command_still_runs_in_an_existing_folder_without_brolls(self):
        # Only the typo (a folder that does not exist) is refused: in a folder that already exists, `review`
        # builds the empty Storyboard and `verify`/`deliver` answer with zero items, as before.
        for command in ("review", "verify", "deliver"):
            with self.subTest(command=command), tempfile.TemporaryDirectory() as tmp:
                run_cli(command, project=tmp)
                self.assertTrue((Path(tmp) / "brolls").is_dir())


class ConsultCommandTests(unittest.TestCase):
    CONSULTS = (("rules",), ("library", "--search", "drone"), ("references",))

    def test_consult_commands_take_no_lock_and_create_nothing(self):
        # `rules`, `library --search` and `references` only look things up: they must not wait for the
        # lock of a long `fetch`, nor create `brolls/` in any folder given as --project.
        with tempfile.TemporaryDirectory() as tmp:
            busy = Path(tmp) / "busy"
            (busy / "brolls").mkdir(parents=True)
            fresh = Path(tmp) / "fresh"
            fresh.mkdir()
            with runtime.project_lock(busy):
                for argv in self.CONSULTS:
                    with self.subTest(argv=argv, project="busy"):
                        run_cli(*argv, project=busy)
            for argv in self.CONSULTS:
                with self.subTest(argv=argv, project="fresh"):
                    run_cli(*argv, project=fresh)
            self.assertEqual([], list(fresh.iterdir()))

    def test_references_leaves_the_pending_write_of_the_lock_holder_alone(self):
        # Without the lock, `references` must not finish the journal of an `approve` or `fetch` that
        # is still writing: the journal stays for whoever wrote it, and the manifest does not change.
        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp) / "busy"
            brolls = project / "brolls"
            brolls.mkdir(parents=True)
            pending = brolls / ".pending-transaction.json"
            journal = {
                "data": {"schema_version": 1, "items": []},
                "events": [{"transaction": "t:0", "at": "x", "operation": "approve", "id": None}],
            }
            pending.write_text(json.dumps(journal), encoding="utf-8")
            with runtime.project_lock(project):
                result = run_cli("references", project=project)
            self.assertTrue(pending.exists(), "the journal belongs to whoever holds the lock")
            self.assertFalse((brolls / "manifest.json").exists())
            codes = [warning.get("code") for warning in result.get("warnings", [])]
            self.assertNotIn("RECOVERED_WRITE", codes)


if __name__ == "__main__":
    unittest.main()
