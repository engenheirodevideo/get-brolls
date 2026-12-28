"""Characterization tests for the audit trail's remaining edges: delivery path
collisions, project-lock contention between write commands, malformed
manifest.json (schema version and item shape), and the JSON error envelope
that `runtime.audited()` produces per failure class.

These go through the real CLI (`tests/_cli.py::run_cli`, a subprocess over
`scripts/gb.py`) wherever feasible, so they also pin argument wiring, the
project lock and the format gate around `commands.execute()` — not just the
underlying helper functions. Where a scenario is already exercised this way
elsewhere in the suite, this file says so instead of duplicating it.
"""

import hashlib
import json
import tempfile
import unittest
from pathlib import Path

# The skill's personal folder goes to a temp dir: no test touches ~/.getbrolls.
import _isolation  # noqa: F401  (import effect: sets GB_HOME)  # pylint: disable=unused-import
from _cli import run_cli
from _paths import ROOT  # noqa: F401  (import effect: puts scripts/ on sys.path)  # pylint: disable=unused-import

from getbrolls.ledger import Ledger
from getbrolls.models import candidate, now, set_segment
from getbrolls.runtime import project_lock


def fetched_candidate(source_id, title, shot=None, clip="clips/x.mp4", sheet="previews/x.jpg"):
    """A candidate already through search/approve/permit/fetch, built directly
    (same shape as tests/test_delivery.py::fetched) so `deliver` has real,
    verified media to place without needing network or ffmpeg.
    """
    c = candidate("local", source_id, title, source_url="https://example.org/" + source_id)
    set_segment(c, 0, 2)
    c["creator"]["name"] = "creator"
    c["preview"]["contact_sheet_path"] = sheet
    c["approval"] = {
        "status": "approved",
        "by": "reviewer",
        "at": now(),
        "revision": 1,
        "channel": "chat",
        "statement": "I approve",
    }
    c["rights"]["status"] = "permitted"
    c["rights"]["evidence"] = ["Conditions checked on the source page"]
    c["output"] = {"path": clip, "sha256": hashlib.sha256(f"content of {clip}".encode()).hexdigest(), "verified": True}
    c["state"] = "verified"
    if shot:
        c["shot"] = shot
        c["id"] += ":shot:" + shot
    return c


def deliverable_project(tmp):
    """A project with one fetched candidate and its media already on disk,
    ready for `deliver`.
    """
    ledger = Ledger(tmp)
    stored = ledger.add(fetched_candidate("a", "Stage", shot="opening"))
    ledger.save_many("fixture", [stored])
    for rel in (stored["output"]["path"], stored["preview"].get("contact_sheet_path")):
        if rel:
            path = ledger.root / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"content of " + rel.encode())
    return ledger


class DeliveryDestinationConflictTests(unittest.TestCase):
    """entrega/<beat>/... already holds a different file someone else put there.

    tests/test_delivery.py already pins this at the `delivery.build_delivery()`
    unit level (`test_a_file_the_person_edited_is_never_overwritten`,
    `test_one_edited_file_does_not_abort_the_rest_of_the_batch`). What is new
    here is driving the same collision through the real CLI subprocess (exit
    code, JSON envelope) and pinning that `--dry-run` reports the same
    conflict the real run raises without ever touching the foreign file,
    even when the collision already exists on disk.
    """

    def _plant_conflict(self, tmp):
        """Ask `deliver --dry-run` where a file would land, then put a foreign
        file there before any real delivery ever ran.
        """
        plan = run_cli("deliver", "--dry-run", project=tmp)
        dest = Path(tmp) / plan["items"][0]["path"]
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(b"cut that the person edited by hand")
        return dest

    def test_deliver_refuses_to_overwrite_a_foreign_file_at_the_destination(self):
        with tempfile.TemporaryDirectory() as tmp:
            deliverable_project(tmp)
            dest = self._plant_conflict(tmp)

            error = run_cli("deliver", project=tmp, expect=1)

            self.assertEqual("INVALID_DATA", error["error_code"])
            self.assertEqual("ValueError", error["type"])
            self.assertIn(dest.name, error["error"])
            # The person's file survives exactly as they left it.
            self.assertEqual(b"cut that the person edited by hand", dest.read_bytes())

    def test_dry_run_reports_the_same_conflict_without_touching_it(self):
        with tempfile.TemporaryDirectory() as tmp:
            ledger = deliverable_project(tmp)
            manifest_before = (ledger.root / "manifest.json").read_bytes()
            dest = self._plant_conflict(tmp)

            plan = run_cli("deliver", "--dry-run", project=tmp)

            self.assertTrue(plan["dry_run"])
            # The dry run sees the conflict the real run raises, so it no
            # longer promises to deliver the item the real run refuses.
            self.assertEqual([], plan["items"])
            self.assertEqual(1, len(plan["conflicts"]))
            self.assertIn(dest.name, plan["conflicts"][0])
            self.assertIn("it looks like your edit", plan["conflicts"][0])
            self.assertEqual(b"cut that the person edited by hand", dest.read_bytes())
            self.assertFalse((Path(tmp) / "entrega" / "README.md").exists())
            self.assertEqual(manifest_before, (ledger.root / "manifest.json").read_bytes())


class ConcurrentWriteCommandTests(unittest.TestCase):
    """Two write commands competing for the same project's lock
    (`runtime.project_lock`/`file_locks._acquire_lock`, a non-blocking flock on
    `brolls/.command.lock`).

    tests/test_queue_integrity.py::QueueActionReadOnlyTests already proves,
    in-process via `audited()` directly, that a read-only action succeeds
    under a held lock and that a write action conflicts. tests/test_status.py
    ::test_status_answers_while_another_command_holds_the_lock proves the
    read-only side through the real CLI. What's new here: holding the lock
    from this test process exactly like the production code does, then
    driving a second *write* command through a real CLI subprocess (not
    `audited()` called directly) to pin its exit code and JSON error class,
    alongside a read-only command from the same subprocess path so both
    sides of the same lock episode are proven together.
    """

    def test_second_write_command_fails_fast_while_a_read_only_command_still_works(self):
        with tempfile.TemporaryDirectory() as tmp:
            Ledger(tmp)  # creates brolls/ so status has a project to read
            with project_lock(tmp):
                status = run_cli("status", project=tmp)
                self.assertIn("counts", status)

                error = run_cli(
                    "queue",
                    "--action",
                    "add",
                    "--provider",
                    "instagram",
                    "--url",
                    "https://www.instagram.com/reel/ABC123xyz/",
                    project=tmp,
                    expect=1,
                )
            self.assertEqual("LOCKED", error["error_code"])
            self.assertEqual("LockedError", error["type"])
            # Nothing got queued: the write never reached queue.json.
            queue_file = Path(tmp) / "work" / "queue.json"
            self.assertFalse(queue_file.exists())

            # With the lock released, the same write now goes through.
            ok = run_cli(
                "queue",
                "--action",
                "add",
                "--provider",
                "instagram",
                "--url",
                "https://www.instagram.com/reel/ABC123xyz/",
                project=tmp,
            )
            self.assertEqual("add", ok["action"])


class ManifestSchemaVersionTests(unittest.TestCase):
    """manifest.json with a top-level `schema_version` other than 1, and with
    a structurally invalid item, both refused by `ledger.validate_manifest()`
    before `status` ever changes the file.

    Item-level `schema_version` is written by `models.candidate()` but is
    NOT checked by `validate_manifest()` today (it only validates provider/
    source_id/title/state/segment/output/rights shape) — so there is no
    item-level schema_version behavior to pin here without inventing one.
    """

    def _manifest_path(self, tmp):
        root = Path(tmp) / "brolls"
        root.mkdir(parents=True, exist_ok=True)
        return root / "manifest.json"

    def test_an_unknown_top_level_schema_version_is_refused_and_the_file_is_untouched(self):
        for schema_version in (0, 2, 99):
            with self.subTest(schema_version=schema_version), tempfile.TemporaryDirectory() as tmp:
                path = self._manifest_path(tmp)
                raw = json.dumps({"schema_version": schema_version, "items": []})
                path.write_text(raw, encoding="utf-8")

                error = run_cli("status", project=tmp, expect=1)

                self.assertEqual("INVALID_DATA", error["error_code"])
                self.assertEqual("ValueError", error["type"])
                self.assertEqual(raw, path.read_text(encoding="utf-8"))

    def test_a_structurally_invalid_item_is_refused_and_the_file_is_untouched(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = self._manifest_path(tmp)
            # A real item shape, missing the required "media" mapping.
            item = candidate("local", "a", "No media")
            del item["media"]
            raw = json.dumps({"schema_version": 1, "items": [item]})
            path.write_text(raw, encoding="utf-8")

            error = run_cli("status", project=tmp, expect=1)

            self.assertEqual("INVALID_DATA", error["error_code"])
            self.assertEqual("ValueError", error["type"])
            self.assertEqual(raw, path.read_text(encoding="utf-8"))

    def test_a_wrong_type_is_refused_as_invalid_data_not_as_an_internal_error(self):
        # `validate_manifest` raises `TypeError` for a wrong type and catches it itself:
        # the person's manifest gives the usual `ValueError` (INVALID_DATA, exit 1),
        # never INTERNAL_ERROR (exit 3).
        def manifest(**fields):
            return {"schema_version": 1, "items": [{**candidate("local", "a", "Wrong type"), **fields}]}

        cases = {
            "items_is_text": {"schema_version": 1, "items": "text"},
            "provider_is_a_number": manifest(provider=7),
            "media_is_null": manifest(media=None),
            "segment_is_a_list": manifest(segment=[]),
        }
        for label, data in cases.items():
            with self.subTest(label), tempfile.TemporaryDirectory() as tmp:
                path = self._manifest_path(tmp)
                raw = json.dumps(data)
                path.write_text(raw, encoding="utf-8")

                error = run_cli("status", project=tmp, expect=1)

                self.assertEqual("INVALID_DATA", error["error_code"])
                self.assertEqual("ValueError", error["type"])
                self.assertIn("manifest.json is not valid", error["error"])
                self.assertEqual(raw, path.read_text(encoding="utf-8"))

    def test_a_wrong_type_in_the_recovery_journal_is_refused_as_invalid_data(self):
        with tempfile.TemporaryDirectory() as tmp:
            pending = self._manifest_path(tmp).with_name(".pending-transaction.json")
            raw = json.dumps({"data": {"schema_version": 1, "items": "text"}, "events": []})
            pending.write_text(raw, encoding="utf-8")

            error = run_cli("permit", "--candidate", "ghost", "--evidence", "evidence", project=tmp, expect=1)

            self.assertEqual("INVALID_DATA", error["error_code"])
            self.assertEqual("ValueError", error["type"])
            self.assertIn("The recovery journal is not valid", error["error"])
            self.assertEqual(raw, pending.read_text(encoding="utf-8"))


class FailureEnvelopeClassesTests(unittest.TestCase):
    """One real example per failure class that `runtime.audited()` distinguishes
    in its except clauses, produced through the real CLI where feasible offline.
    Pins `error_code`/`type` (the exception class name) and the exit code —
    not the message text.

    Not reproduced here (already covered elsewhere, or not feasible offline):
    - KeyError/TypeError/AttributeError -> INTERNAL_ERROR: covered directly
      against `runtime.audited()` by tests/test_runtime_diagnostics.py
      (`InternalErrorClassificationTests`), and the CLI-entrypoint envelope/
      exit-3 wrapping by the same file's `CliEntrypointErrorEnvelopeTests`.
    - `ProviderError` -> INVALID_DATA with a PROVIDER_ERROR warning: covered
      by tests/test_error_reporting.py (around `test_provider_error_...`,
      line ~414-435); reproducing it needs a provider network call to mock,
      which duplicates that file's own setup.
    - KeyboardInterrupt -> INTERRUPTED: not reproducible through a real CLI
      subprocess offline without sending a live signal.
    """

    def test_invalid_argument_value_is_invalid_data(self):
        with tempfile.TemporaryDirectory() as tmp:
            error = run_cli("resolve", "--file", str(Path(tmp) / "missing.mp4"), project=tmp, expect=1)
        self.assertEqual("INVALID_DATA", error["error_code"])
        self.assertEqual("ValueError", error["type"])

    def test_missing_project_folder_is_invalid_data(self):
        with tempfile.TemporaryDirectory() as tmp:
            error = run_cli("status", project=str(Path(tmp) / "never-created"), expect=1)
        self.assertEqual("INVALID_DATA", error["error_code"])
        self.assertEqual("ValueError", error["type"])

    def test_unknown_candidate_id_is_invalid_data(self):
        with tempfile.TemporaryDirectory() as tmp:
            error = run_cli("permit", "--candidate", "does-not-exist", "--evidence", "x", project=tmp, expect=1)
        self.assertEqual("INVALID_DATA", error["error_code"])
        self.assertEqual("ValueError", error["type"])

    def test_corrupted_manifest_is_invalid_data(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "brolls"
            root.mkdir(parents=True)
            (root / "manifest.json").write_text("{not json", encoding="utf-8")
            error = run_cli("status", project=tmp, expect=1)
        self.assertEqual("INVALID_DATA", error["error_code"])
        self.assertEqual("ValueError", error["type"])

    def test_lock_held_is_locked_and_exits_1(self):
        with tempfile.TemporaryDirectory() as tmp:
            Ledger(tmp)
            with project_lock(tmp):
                error = run_cli("permit", "--candidate", "x", "--evidence", "y", project=tmp, expect=1)
        self.assertEqual("LOCKED", error["error_code"])
        self.assertEqual("LockedError", error["type"])

    def test_io_error_from_a_project_path_that_cannot_hold_a_folder(self):
        """A regular file where the project directory should be: the project
        lock's own `mkdir` raises a real OSError before `execute()` runs.
        """
        with tempfile.TemporaryDirectory() as tmp:
            blocked = Path(tmp) / "im-a-file"
            blocked.write_text("not a directory", encoding="utf-8")
            error = run_cli("init-rules", project=str(blocked), expect=1)
        self.assertEqual("IO_ERROR", error["error_code"])
        self.assertIn(error["type"], ("NotADirectoryError", "FileExistsError"))


if __name__ == "__main__":
    unittest.main()
