"""Refusals of the manifest and of the recovery journal: a corrupt candidate, a repeated insert
with a different origin, a journal with invalid events and an unreadable `events.jsonl`.

In every refusal the person's file stays as it was: nothing is reset or half written.
"""

import json
import shutil
import tempfile
import unittest
from pathlib import Path

import _isolation  # noqa: F401  (import side effect: defines GB_HOME)  # pylint: disable=unused-import
import _paths  # noqa: F401  (import side effect: puts scripts/ on sys.path)  # pylint: disable=unused-import
from _cli import run_cli

from getbrolls.ledger import Ledger, validate_manifest
from getbrolls.models import approve, candidate, id_stem, set_segment, signature

_DROP = object()


def _item(**changes):
    c = candidate("local", "a", "One")
    for path, value in changes.items():
        section, _, field = path.partition("__")
        if field:
            if value is _DROP:
                del c[section][field]
            else:
                c[section][field] = value
        else:
            c[section] = value
    return c


class ManifestCandidateValidationTests(unittest.TestCase):
    def setUp(self):
        self.project = Path(tempfile.mkdtemp(prefix="gb-ledger-validation-"))
        self.addCleanup(shutil.rmtree, self.project, ignore_errors=True)
        self.root = self.project / "brolls"
        self.root.mkdir()
        self.manifest = self.root / "manifest.json"

    def test_a_manifest_that_is_not_an_object_is_refused(self):
        for data in ([], "items", None):
            with self.subTest(data=data), self.assertRaisesRegex(ValueError, "manifest.json is not valid"):
                validate_manifest(data)

    def test_an_item_without_a_usable_id_is_refused(self):
        for label, items in {
            "id_missing": [{k: v for k, v in _item().items() if k != "id"}],
            "id_empty": [_item(id="")],
            "id_is_a_number": [_item(id=7)],
            "id_repeated": [_item(), _item()],
        }.items():
            with self.subTest(label), self.assertRaisesRegex(ValueError, "manifest.json is not valid"):
                validate_manifest({"schema_version": 1, "items": items})

    def test_a_valid_item_with_previews_and_output_loads(self):
        item = _item(output__path="clips/one.mp4", preview__poster_path="previews/one.jpg")
        self.manifest.write_text(json.dumps({"schema_version": 1, "items": [item]}), encoding="utf-8")
        self.assertEqual("clips/one.mp4", Ledger(self.project).get(item["id"])["output"]["path"])

    def test_a_corrupt_candidate_is_refused_and_the_manifest_is_untouched(self):
        cases = {
            "segment_without_revision": _item(segment__revision=_DROP),
            "segment_without_start": _item(segment__start_s=_DROP),
            "revision_is_text": _item(segment__revision="1"),
            "revision_is_bool": _item(segment__revision=True),
            "revision_is_negative": _item(segment__revision=-1),
            "evidence_is_text": _item(rights__evidence="proof"),
            "evidence_has_a_number": _item(rights__evidence=["ok", 3]),
            "evidence_missing": _item(rights__evidence=_DROP),
            "output_without_verified": _item(output__verified=_DROP),
            "output_without_path": _item(output__path=_DROP),
            "output_outside_the_tree": _item(output__path="/etc/passwd"),
            "output_climbs_out": _item(output__path="clips/../../outside.mp4"),
            "output_with_backslash": _item(output__path="clips\\outside.mp4"),
            "output_is_a_number": _item(output__path=7),
            "preview_outside_the_tree": _item(preview__gif_path="tmp/x.gif"),
        }
        for label, item in cases.items():
            with self.subTest(label):
                raw = json.dumps({"schema_version": 1, "items": [item]})
                self.manifest.write_text(raw, encoding="utf-8")
                with self.assertRaisesRegex(ValueError, "manifest.json is not valid"):
                    Ledger(self.project)
                self.assertEqual(raw, self.manifest.read_text(encoding="utf-8"))
                self.assertEqual([], list((self.root / "candidates").iterdir()))

    def test_the_record_and_the_field_with_a_name_no_page_can_show_are_said(self):
        """A `#`, a `?` or a `%` in a URL is not part of the name, and Windows keeps no file with the others."""
        fields = {
            "preview.poster_path": ("preview__poster_path", "previews/"),
            "preview.gif_path": ("preview__gif_path", "previews/"),
            "output.path": ("output__path", "clips/"),
        }
        for field, (key, folder) in fields.items():
            for name in ("shot #1.mp4", "50%.mp4", "a?.mp4", "a:b.mp4", ".hidden.mp4", " a.mp4", "a.mp4 ", "a\nb.mp4"):
                with self.subTest(field=field, name=name):
                    raw = json.dumps({"schema_version": 1, "items": [_item(**{key: folder + name})]})
                    self.manifest.write_text(raw, encoding="utf-8")
                    refused = run_cli("status", project=self.project, expect=1)
                    self.assertEqual("INVALID_DATA", refused["error_code"])
                    self.assertIn(f"in the record 'local:a', `{field}` is ", refused["error"])
                    self.assertIn("A name cannot start with a dot or a space", refused["error"])
                    self.assertEqual(raw, self.manifest.read_text(encoding="utf-8"))

    def test_the_names_that_the_commands_write_are_accepted(self):
        stem = id_stem("local:a")
        item = _item(
            preview__poster_path=f"previews/{stem}-ref-poster.jpg",
            preview__contact_sheet_path=f"previews/{stem}-r1-0a1b2c3d-sheet.jpg",
            preview__gif_path=f"previews/{stem}-r1-0a1b2c3d.gif",
            output__path=f"clips/{stem}-r1.jpeg",
        )
        validate_manifest({"schema_version": 1, "items": [item]})


class AddTests(unittest.TestCase):
    def setUp(self):
        self.project = Path(tempfile.mkdtemp(prefix="gb-ledger-add-"))
        self.addCleanup(shutil.rmtree, self.project, ignore_errors=True)
        self.ledger = Ledger(self.project)
        self.first = candidate("local", "a", "One", source_url="https://example.org/a")
        self.ledger.add(self.first)

    def test_the_same_insert_with_the_same_metadata_returns_the_stored_one(self):
        again = candidate("local", "a", "One", source_url="https://example.org/a")
        again["state"] = "approved"  # a field outside the origin: it does not count as new metadata
        self.assertIs(self.first, self.ledger.add(again))
        self.assertEqual([self.first], self.ledger.data["items"])

    def test_the_same_insert_with_different_metadata_is_refused(self):
        cases = {
            "title": candidate("local", "a", "Other", source_url="https://example.org/a"),
            "source_url": candidate("local", "a", "One", source_url="https://example.org/b"),
            "context_image_sha256": {
                **candidate("local", "a", "One", source_url="https://example.org/a"),
                "context_image_sha256": "abc",
            },
        }
        for label, other in cases.items():
            with self.subTest(label), self.assertRaisesRegex(ValueError, "different metadata. Use another --shot"):
                self.ledger.add(other)
        self.assertEqual([self.first], self.ledger.data["items"])
        self.assertEqual("One", self.ledger.get("local:a")["title"])

    def remote(self, ident, *, provider="nasa", **creator):
        """The same item of a source, as one resolve reads it."""
        c = candidate(provider, ident, "Launch", source_url=f"https://example.org/{ident}")
        c["creator"].update(creator)
        c["rights"]["attribution"] = c["creator"]["name"]
        return c

    def decided(self, c):
        """`c` with a range and the approval of a person."""
        approve(set_segment(c, 1, 4), "reviewer")
        return json.loads(json.dumps(c))

    def test_the_better_name_of_a_nasa_item_enters_only_while_nothing_was_decided(self):
        fresh = self.ledger.add(self.remote("new", name="KSC"))
        self.assertIs(fresh, self.ledger.add(self.remote("new", name="Rocket Lab (KSC)")))
        self.assertEqual("Rocket Lab (KSC)", fresh["creator"]["name"])
        self.assertEqual("Rocket Lab (KSC)", fresh["rights"]["attribution"])
        for label, prepare in (("approved", self.decided), ("on the open page", lambda c: set_segment(c, 1, 4))):
            with self.subTest(label):
                stored = self.ledger.add(self.remote(label, name="Third Party "))
                prepare(stored)
                before = json.loads(json.dumps(stored))
                self.assertIs(stored, self.ledger.add(self.remote(label, name="Third Party (KSC)")))
                self.assertEqual(before, stored, "the signature of the approval or of the page is still good")
        with self.assertRaisesRegex(ValueError, "different metadata"):
            self.ledger.add(self.remote("new", name="Other (KSC)"))
        with self.assertRaisesRegex(ValueError, "different metadata"):
            self.ledger.add(self.remote("approved", name="Third Party Films"), creator_given=True)

    def test_a_creator_that_was_missing_enters_only_while_nothing_was_decided(self):
        stored = self.ledger.add(self.remote("reel", provider="instagram"))
        set_segment(stored, 1, 4)
        given = self.remote("reel", provider="instagram", name="reviewer")
        self.assertIs(stored, self.ledger.add(given, creator_given=True))
        self.assertEqual("reviewer", stored["creator"]["name"])
        # Asking for the same link again, without the name, does not take it away.
        self.assertIs(stored, self.ledger.add(self.remote("reel", provider="instagram")))
        self.assertEqual("reviewer", stored["creator"]["name"])
        other = self.ledger.add(self.remote("other", provider="instagram"))
        before = self.decided(other)
        with self.assertRaisesRegex(ValueError, "Use another --shot"):
            self.ledger.add(self.remote("other", provider="instagram", name="reviewer"), creator_given=True)
        self.assertEqual(before, other)

    def test_the_account_number_of_an_older_version_gives_way_to_the_handle(self):
        stored = self.ledger.add(self.remote("clip", provider="tiktok", name="reviewer", handle="53279706535428096"))
        approval = self.decided(stored)["approval"]
        self.ledger.add(self.remote("clip", provider="tiktok", name="reviewer", handle="@reviewer"))
        self.assertEqual("@reviewer", stored["creator"]["handle"])
        self.assertEqual(approval, stored["approval"])
        self.assertEqual(approval["signature"], signature(stored))
        with self.assertRaisesRegex(ValueError, "different metadata"):
            self.ledger.add(self.remote("clip", provider="tiktok", name="reviewer", handle="@other"))

    def test_a_moved_file_takes_the_new_path_only_when_the_hash_is_the_same(self):
        files = ("local", "context_image", "full_preview")

        def imported(folder, sha256="a" * 64):
            c = candidate("local", "moved", "clip.mp4")
            for name in files:
                c.update({f"{name}_path": f"{folder}/{name}", f"{name}_sha256": sha256})
            return c

        stored = self.ledger.add(imported("/old"))
        self.assertIs(stored, self.ledger.add(imported("/new")))
        self.assertEqual([f"/new/{name}" for name in files], [stored[f"{name}_path"] for name in files])
        # The id has only the start of the hash: another file with the same id does not take the place of this one.
        other = {**imported("/other"), "local_sha256": "b" * 64}
        self.assertIs(stored, self.ledger.add(other))
        self.assertEqual(("/new/local", "a" * 64), (stored["local_path"], stored["local_sha256"]))

    def test_an_import_without_a_hash_never_changes_a_stored_path(self):
        self.first["local_path"] = "/old/clip.mp4"  # an old manifest: a path without its hash
        again = candidate("local", "a", "One", source_url="https://example.org/a")
        again["local_path"] = "/new/clip.mp4"
        self.assertEqual("/old/clip.mp4", self.ledger.add(again)["local_path"])


class RecoveryJournalTests(unittest.TestCase):
    def setUp(self):
        self.project = Path(tempfile.mkdtemp(prefix="gb-ledger-journal-"))
        self.addCleanup(shutil.rmtree, self.project, ignore_errors=True)
        self.root = self.project / "brolls"
        self.root.mkdir()
        self.pending = self.root / ".pending-transaction.json"
        self.item = candidate("local", "a", "One")
        self.data = {"schema_version": 1, "items": [self.item]}

    def _journal(self, events):
        raw = json.dumps({"data": self.data, "events": events})
        self.pending.write_text(raw, encoding="utf-8")
        return raw

    def test_a_journal_with_invalid_events_is_refused_and_kept(self):
        for label, events in {
            "events_is_text": "events",
            "event_is_a_number": [1],
            "transaction_is_a_number": [{"transaction": 7}],
            "transaction_missing": [{"operation": "resolve"}],
        }.items():
            with self.subTest(label):
                raw = self._journal(events)
                with self.assertRaisesRegex(ValueError, "The recovery journal is not valid"):
                    Ledger(self.project)
                self.assertEqual(raw, self.pending.read_text(encoding="utf-8"))
                self.assertFalse((self.root / "manifest.json").exists(), "nothing is written before the refusal")
                self.assertFalse((self.root / "events.jsonl").exists())

    def test_a_journal_that_is_not_a_json_object_is_refused_and_kept(self):
        for label, raw in {"not_json": "{journal", "a_list": "[]", "a_text": '"journal"'}.items():
            with self.subTest(label):
                self.pending.write_text(raw, encoding="utf-8")
                with self.assertRaisesRegex(ValueError, "The recovery journal is not valid"):
                    Ledger(self.project)
                self.assertEqual(raw, self.pending.read_text(encoding="utf-8"))
                self.assertFalse((self.root / "manifest.json").exists(), "nothing is written before the refusal")

    def test_an_unreadable_events_log_stops_the_recovery_and_keeps_both_files(self):
        for label, history in {
            "not_json": '{"transaction": "t:0"}\nnot json\n',
            "not_an_object": "[1, 2]\n",
        }.items():
            with self.subTest(label):
                events_log = self.root / "events.jsonl"
                events_log.write_text(history, encoding="utf-8")
                raw = self._journal([{"transaction": "new:0", "operation": "resolve"}])
                with self.assertRaisesRegex(ValueError, "events.jsonl is not valid. The history was kept"):
                    Ledger(self.project)
                self.assertEqual(raw, self.pending.read_text(encoding="utf-8"), "the journal stays for the next run")
                self.assertEqual(history, events_log.read_text(encoding="utf-8"), "the history is never rewritten")

    def test_the_cli_reports_an_unreadable_events_log_as_invalid_data(self):
        events_log = self.root / "events.jsonl"
        events_log.write_text("not json\n", encoding="utf-8")
        raw = self._journal([{"transaction": "new:0", "operation": "resolve"}])

        error = run_cli("permit", "--candidate", "local:a", "--evidence", "evidence", project=self.project, expect=1)

        self.assertEqual("INVALID_DATA", error["error_code"])
        self.assertEqual("ValueError", error["type"])
        self.assertIn("events.jsonl is not valid", error["error"])
        self.assertEqual(raw, self.pending.read_text(encoding="utf-8"))
        self.assertEqual("not json\n", events_log.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
