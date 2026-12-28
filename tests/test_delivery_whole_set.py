"""`deliver` changes the files of a clip all together or not at all, and only the files that it wrote.

A name of the generator proves nothing by itself: a file of the person in `entrega/`, and one of ours that the person
changed, stay. What stands next to a clip (contact sheet, `ORIGEM.md`) is always of that clip, also after a failure
halfway, and the clip has the bytes that were collected.
"""

import json
import os
import re
import shutil
import unittest
from pathlib import Path
from unittest.mock import patch

import _isolation  # noqa: F401  (import effect: sets GB_HOME)  # pylint: disable=unused-import
from _logs import Rows
from _paths import ROOT
from _portable import unlink_frozen
from test_delivery_right_file import COPIES, NAMES, DeliveryCase, clip
from test_delivery_safety import _change_item
from test_delivery_same_path import _locked_file
from test_export_plan import fake_probe, min_project

from getbrolls import delivery, delivery_render, delivery_slot, delivery_sweep, export_plan
from getbrolls.commands import mark_rejected
from getbrolls.ledger import Ledger, digest
from getbrolls.runtime import force_rmtree
from getbrolls.status_report import status_report

BOTH = ({}, COPIES)


class WholeSetCase(DeliveryCase):
    def leaves(self, name):
        _change_item(self.tmp, clip(name), lambda c: mark_rejected(c, "not this one"))

    def media(self, tail=""):
        return self.folder() / f"{self.folder().name}{tail}.mp4"

    def write(self, rel, data=b"of the person"):
        path = self.tmp / "entrega" / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path

    def warnings_of(self, call):
        """What `call` warns about: [(code, message)]."""
        found = []
        with (
            patch.object(delivery, "record_warning", lambda *args: found.append(args)),
            patch.object(delivery_sweep, "record_warning", lambda *args: found.append(args)),
        ):
            call()
        return found


class FilesOfThePersonTests(WholeSetCase):
    def test_a_name_of_the_generator_in_another_place_is_a_file_of_the_person(self):
        for env in BOTH:
            with self.subTest(env=env), patch.dict(os.environ, env):
                self.setUp()
                self.same_beat("a", "b")
                name = self.folder().name
                clip_bytes = self.media().read_bytes()
                mine = [
                    self.write("notes/contact-sheet.psd"),
                    self.write("notes/contact-sheet.jpg", b"content of previews/a.jpg"),
                    self.write("notes/ORIGEM.md"),
                    self.write(f"{name}/contact-sheet.psd"),
                    self.write(f"{name}/more/contact-sheet.jpg", b"content of previews/a.jpg"),
                    self.write(f"backup/{name}/{name}.mp4", clip_bytes),
                    self.write("contact-sheet.jpg", b"content of previews/a.jpg"),
                ]
                self.leaves("a")
                self.leaves("b")
                report = delivery.build_delivery(self.tmp)
                self.assertEqual([True] * len(mine), [path.exists() for path in mine])
                self.assertEqual([], [rel for rel in report["removed"] if not rel.startswith(name)])
                self.assertEqual([], sorted(self.folder().glob("*.mp4")))

    def test_an_empty_folder_of_the_person_stays_whatever_its_name(self):
        self.same_beat("a")
        beat = self.folder().name
        mine = [self.tmp / "entrega" / name for name in ("02-to-review", "notes")]
        for path in mine:
            path.mkdir()
        self.leaves("a")
        report = delivery.build_delivery(self.tmp)
        self.assertEqual([True, True], [path.is_dir() for path in mine])
        self.assertIn(beat, report["removed"])

    def test_a_sheet_that_no_record_names_is_not_deleted_and_no_clip_goes_in_next_to_it(self):
        self.same_beat("a", "b")
        ledger = Ledger(self.tmp)
        for c in ledger.data["items"]:
            c["delivery"].pop("sheet_sha256")
            c["preview"]["contact_sheet_path"] = None
        ledger.save_many("fixture", ledger.data["items"])
        sheet = self.folder() / "contact-sheet.jpg"
        sheet.write_bytes(b"NOTES OF THE PERSON")
        delivery.build_delivery(self.tmp)  # in its place already: the file next to the clip stays as it is
        self.leaves("a")
        before = {path.name: path.read_bytes() for path in self.folder().iterdir()}
        self.assertIn("contact-sheet.jpg", self.refused())
        self.assertEqual(before, {path.name: path.read_bytes() for path in self.folder().iterdir()})

    def test_a_beat_folder_that_became_a_link_gets_nothing(self):
        self.same_beat("a")
        folder, elsewhere = self.folder(), self.tmp / "elsewhere"
        shutil.move(folder, elsewhere)
        try:
            folder.symlink_to(elsewhere, target_is_directory=True)
        except OSError:
            self.skipTest("this system does not create symlinks")
        before = {path.name: path.stat().st_mtime_ns for path in elsewhere.iterdir()}
        self.assertIn(f"{folder.name} is a link, so nothing was written there", self.refused())
        self.assertIn("the beat folder is a link", self.index())
        self.assertEqual(before, {path.name: path.stat().st_mtime_ns for path in elsewhere.iterdir()})
        folder.unlink()  # what the message says to do
        delivery.build_delivery(self.tmp)
        self.assertEqual(self.expected("a"), self.left_behind())


class TextsWithNotesTests(WholeSetCase):
    """`ORIGEM.md` and `README.md` are written again by each `deliver`; the ones with notes get another name first."""

    def test_an_origin_or_an_index_with_notes_is_kept_under_another_name(self):
        self.same_beat("a")
        origin, index = self.folder() / "ORIGEM.md", self.tmp / "entrega" / "README.md"
        fresh = {path: path.read_bytes() for path in (origin, index)}
        for note, suffix in ((b"\nCall the author on Monday.\n", ""), (b"\nPaid.\n", "-2")):
            for path in fresh:
                path.write_bytes(path.read_bytes() + note)
            found = self.warnings_of(lambda: delivery.build_delivery(self.tmp))
            self.assertEqual(["DELIVERY_KEPT_ASIDE"] * 2, [code for code, _ in found])
            for path, text in fresh.items():
                self.assertEqual(text, path.read_bytes())
                kept = path.with_name(f"{path.stem}-changed{suffix}.md")
                self.assertEqual(text + note, kept.read_bytes())
                self.assertTrue(any(kept.name in message for _, message in found))
        self.assertEqual([], self.warnings_of(lambda: delivery.build_delivery(self.tmp)))
        self.leaves("a")
        delivery.build_delivery(self.tmp)
        left = sorted(path.name for path in self.folder().iterdir())
        self.assertEqual(["ORIGEM-changed-2.md", "ORIGEM-changed.md"], left)

    def test_the_origin_with_notes_of_a_clip_that_leaves_stays(self):
        self.same_beat("a")
        origin = self.folder() / "ORIGEM.md"
        origin.write_bytes(origin.read_bytes() + b"Paid.\n")
        self.leaves("a")
        report = delivery.build_delivery(self.tmp)
        self.assertIn(b"Paid.", origin.read_bytes())
        self.assertIn(f"{self.folder().name}/ORIGEM.md", report["kept"])

    def test_the_mark_ignores_the_dates_and_the_line_endings_only(self):
        self.same_beat("a")
        path = self.folder() / "ORIGEM.md"
        text = path.read_text(encoding="utf-8")
        kind = delivery_render.ORIGIN_TYPE
        date = re.search(r"^created: (\S+)$", text, re.MULTILINE)
        assert date
        old = text.replace(f"created: {date[1]}", "created: 2026-01-02")
        same = {"as written": text, "another day": old, "windows": text.replace("\n", "\r\n"), "bom": "\ufeff" + text}
        for name, content in same.items():
            with self.subTest(name=name):
                path.write_bytes(content.encode("utf-8"))
                self.assertTrue(delivery_render.untouched(path, kind))
        body = text.index("# Origin")
        changed = {
            "a word": text.replace("Approved by", "Paid by"),
            "a line at the end": text + "\nnote",
            "a tag": text.replace("tags: [", "tags: [paid, "),
            "a date in the body": text[:body] + "created: 2026-01-02\n" + text[body:],
            "no mark": re.sub(r"fingerprint: .*\n", "", text),
            "the other kind": text.replace("delivery-origin", "delivery-index"),
            "empty": "",
        }
        for name, content in changed.items():
            with self.subTest(name=name):
                path.write_bytes(content.encode("utf-8"))
                self.assertFalse(delivery_render.untouched(path, kind))
        path.write_bytes(b"\xff\xfe\x00")
        self.assertFalse(delivery_render.untouched(path, kind))

    def test_the_texts_of_an_earlier_version_are_ours_until_somebody_adds_a_line(self):
        """2.4 to 2.6.5 wrote them in Portuguese and with no mark: the lines are the ones that they had."""
        fixtures = ROOT / "tests" / "fixtures"
        for project in (fixtures / "project_2_6_5" / "project", fixtures / "golden_v25" / "layout0" / "proj"):
            index = project / "entrega" / "README.md"
            texts = [(index, delivery_render.INDEX_TYPE)]
            texts += [(path, delivery_render.ORIGIN_TYPE) for path in (project / "entrega").glob("*/ORIGEM.md")]
            self.assertGreater(len(texts), 1)
            for path, kind in texts:
                with self.subTest(path=path.relative_to(fixtures).as_posix()):
                    self.assertTrue(delivery_render.untouched(path, kind))
                    text = path.read_text(encoding="utf-8")
                    copy = self.tmp / "copy.md"
                    for note in (text + "\nPago.\n", text.replace("\n# ", "\nPago.\n\n# ", 1), text[:-40]):
                        copy.write_text(note, encoding="utf-8")
                        self.assertFalse(delivery_render.untouched(copy, kind))


class TogetherOrNotAtAllTests(WholeSetCase):
    def test_a_failure_halfway_gives_the_earlier_set_back(self):
        """The disk fills up between the media and the sheet, or at the text: nothing of the next clip stays."""
        real = delivery.link_or_copy

        def no_sheet(src, dest, **options):
            if dest.name.startswith("contact-sheet"):
                raise OSError(28, "No space left on device")
            return real(src, dest, **options)

        def no_text(*_args, **_options):
            raise OSError(28, "No space left on device")

        for env in BOTH:
            for name, broken in (("link_or_copy", no_sheet), ("render_origin", no_text)):
                with self.subTest(env=env, name=name), patch.dict(os.environ, env):
                    self.setUp()
                    self.same_beat("a", "b")
                    files = {path.name: path.read_bytes() for path in self.folder().iterdir()}
                    record = [c.get("delivery") for c in Ledger(self.tmp, recover=False).data["items"]]
                    self.leaves("a")
                    with patch.object(delivery, name, broken), self.assertRaises(OSError):
                        delivery.build_delivery(self.tmp)
                    self.assertEqual(files, {path.name: path.read_bytes() for path in self.folder().iterdir()})
                    kept = [c.get("delivery") for c in Ledger(self.tmp, recover=False).data["items"]]
                    self.assertEqual(record, kept)
                    delivery.build_delivery(self.tmp)
                    self.assertEqual(self.expected("b"), self.left_behind())

    def test_the_clips_after_a_conflict_wait_with_their_own_files(self):
        """The first clip left, but its cut has the edit of the person: no other clip takes a name that is in use."""
        for env in BOTH:
            with self.subTest(env=env), patch.dict(os.environ, env):
                self.setUp()
                self.same_beat(*NAMES)
                unlink_frozen(self.media())
                self.media().write_bytes(b"cut of the person")
                before = self.left_behind()
                self.leaves("a")
                for _ in range(2):
                    planned = delivery.build_delivery(self.tmp, dry_run=True)
                    with self.assertRaises(ValueError) as caught, self.assertLogs("getbrolls", "WARNING") as cm:
                        delivery.build_delivery(self.tmp)
                    self.assertEqual(" ".join(planned["conflicts"]), str(caught.exception))
                    self.assertEqual(before, self.left_behind())
                    kinds = [row["kind"] for row in Rows(cm).all("deliver_conflict")]
                    self.assertEqual(["foreign_file", "waiting"], kinds)
                self.assertIn("still belongs to", str(caught.exception))
                self.media().rename(self.tmp / "my cut.mp4")
                delivery.build_delivery(self.tmp)
                self.assertEqual(self.expected("b", "c"), self.left_behind())

    def test_a_locked_file_of_a_clip_that_left_keeps_its_origin_and_its_sheet(self):
        with patch.dict(os.environ, COPIES):
            self.same_beat("a", "b")
            before = self.left_behind()
            self.leaves("b")
            lock, refused = _locked_file(self.media("-2"))
            with lock:
                found = self.warnings_of(lambda: delivery.build_delivery(self.tmp))
            self.assertTrue(refused)
            self.assertEqual(["DELIVERY_SWEEP_UNLINK_FAILED"], [code for code, _ in found])
            self.assertEqual(before, self.left_behind())
            delivery.build_delivery(self.tmp)
            self.assertEqual(self.expected("a"), self.left_behind())

    def test_a_clip_without_a_sheet_does_not_go_next_to_the_locked_sheet_of_another_one(self):
        for env in BOTH:
            with self.subTest(env=env), patch.dict(os.environ, env):
                self.setUp()
                self.same_beat("a", "b")
                (self.tmp / "brolls/previews/b.jpg").unlink()
                before = self.left_behind()
                self.leaves("a")
                lock, refused = _locked_file(self.folder() / "contact-sheet.jpg")
                with lock, self.assertRaisesRegex(ValueError, "Could not remove .*contact-sheet.jpg"):
                    delivery.build_delivery(self.tmp)
                self.assertTrue(refused)
                self.assertEqual(before, self.left_behind())
                planned = delivery.build_delivery(self.tmp, dry_run=True)
                done = delivery.build_delivery(self.tmp)
                self.assertEqual(planned["removed"], done["removed"])
                self.assertIn(f"{self.folder().name}/contact-sheet.jpg", done["removed"])
                self.assertEqual([], sorted(self.folder().glob("contact-sheet*")))

    def test_a_locked_text_is_a_conflict_and_the_rest_is_delivered_and_recorded(self):
        real = Path.replace
        for name, whole in (("ORIGEM-2.md", False), ("README.md", True)):
            with self.subTest(name=name):
                self.setUp()
                self.same_beat("a", "b", "c")
                (self.tmp / "entrega/README.md").unlink()
                self.leaves("a")

                def replace(path, target, name=name):
                    if name in (path.name, Path(target).name):
                        raise PermissionError(13, "The file is being used by another process", str(target))
                    return real(path, target)

                with patch.object(Path, "replace", replace), self.assertRaisesRegex(ValueError, name):
                    delivery.build_delivery(self.tmp)
                left = self.left_behind()
                self.assertEqual(self.expected("b", "c") if whole else {**self.expected("b", "b", "c")}, left)
                records = [(c.get("delivery") or {}).get("path") for c in Ledger(self.tmp).data["items"]]
                self.assertEqual([None, f"entrega/{self.folder().name}/{self.media().name}"], records[:2])
                delivery.build_delivery(self.tmp)
                self.assertEqual(self.expected("b", "c"), self.left_behind())

    def test_no_clip_is_seen_with_the_origin_of_another_one(self):
        """Killed between two files, the folder has no origin next to the clip: never the one of another shot."""
        self.same_beat("a", "b")
        self.leaves("a")
        real, seen = delivery.link_or_copy, []

        def link_or_copy(src, dest, **options):
            seen.append((dest.name, sorted(path.name for path in dest.parent.glob("ORIGEM*.md"))))
            return real(src, dest, **options)

        with patch.object(delivery, "link_or_copy", link_or_copy):
            delivery.build_delivery(self.tmp)
        self.assertIn((self.media().name, ["ORIGEM-2.md"]), seen)
        self.assertEqual(self.expected("b"), self.left_behind())

    def test_the_old_file_of_a_run_that_was_killed_goes_away_unless_the_person_changed_it(self):
        with patch.dict(os.environ, COPIES):
            self.same_beat("a")
            old = self.media().with_name(self.media().name + delivery_sweep.OLD_SUFFIX)
            for data, stays in ((clip("a"), False), ("the cut of the person", True)):
                with self.subTest(data=data):
                    old.write_bytes(f"content of {data}".encode())
                    delivery.build_delivery(self.tmp)
                    self.assertEqual(stays, old.exists())

    def test_a_file_that_the_person_saves_at_the_last_moment_goes_back_to_its_name(self):
        self.same_beat("a")
        dest = self.media()
        unlink_frozen(dest)
        dest.write_bytes(b"cut of the person")
        with self.assertRaises(ValueError), delivery_slot.Replacement() as files:
            files.make_room(dest, "the new revision", lambda _: False)
        self.assertEqual(b"cut of the person", dest.read_bytes())
        self.assertEqual([], [path.name for path in self.folder().iterdir() if path.name.endswith(".part")])


class OnlyTheCollectedBytesTests(WholeSetCase):
    """The file in the clip folder is no longer the one that was collected and approved: it does not go out."""

    def replace_clip(self, name="a"):
        path = self.tmp / "brolls" / clip(name)
        unlink_frozen(path)
        path.write_bytes(b"another video, with six seconds")
        return path

    def test_another_file_with_the_name_of_the_clip_is_not_delivered(self):
        self.same_beat("a", "b")
        force_rmtree(self.tmp / "entrega")
        ledger = Ledger(self.tmp)
        for c in ledger.data["items"]:
            del c["delivery"]
        ledger.save_many("fixture", ledger.data["items"])
        self.replace_clip()
        with self.assertLogs("getbrolls", "WARNING") as cm:
            message = self.refused()
        self.assertEqual(["clip_changed"] * 2, [row["kind"] for row in Rows(cm).all("deliver_conflict")])
        first = Ledger(self.tmp, recover=False).data["items"][0]
        for text in (message, self.index().split("## Conflicts", 1)[1]):
            self.assertIn("brolls/clips/a.mp4", text)
            self.assertIn(f"fetch --candidate {first['id']}", text)
        # The other clip of the beat went out, and the changed one has no record and no file.
        self.assertEqual([b"content of clips/b.mp4"], [path.read_bytes() for path in self.folder().glob("*.mp4")])
        self.assertNotIn("delivery", first)
        # `status` names the command that brings the clip back, and not `deliver` for ever.
        self.assertIs(False, first["output"]["verified"])
        self.assertEqual("fetch", status_report(Ledger(self.tmp, recover=False))["summary"]["do"]["step"])

    def test_a_copy_of_the_collected_clip_stays_when_the_clip_changes(self):
        with patch.dict(os.environ, COPIES):
            self.same_beat("a", "b")
            before = self.left_behind()
            self.replace_clip()
            for _ in range(2):
                self.assertIn("is the intact copy", self.refused())
                self.assertEqual(before, self.left_behind())

    def test_the_export_leaves_the_changed_clip_out_too(self):
        plan, items = min_project(self.tmp)
        path = self.tmp / "brolls" / items[0]["output"]["path"]
        for data, changed in ((path.read_bytes(), False), (b"another video, with six seconds", True)):
            unlink_frozen(path)
            path.write_bytes(data)
            with patch.object(export_plan, "probe_voice", fake_probe):
                result, sources = export_plan.build(self.tmp, plan, items, "exports/exporter_example/001")
            row = result["media"]["clip:pexels:123"]
            self.assertEqual((not changed, "changed" if changed else None), (row["available"], row["problem"]))
            self.assertEqual(changed, "clip:pexels:123" not in sources)
            told = [text for text in result["warnings"] if "the file changed after it was collected" in text]
            self.assertEqual(changed, bool(told))


class RecordOfTheDeliveryTests(WholeSetCase):
    def test_the_record_names_the_cut_that_was_delivered(self):
        self.same_beat("a")
        c = Ledger(self.tmp, recover=False).data["items"][0]
        self.assertEqual(digest(self.media()), c["delivery"]["sha256"])
        new = self.tmp / "brolls" / "clips" / "a-r2.mp4"
        new.write_bytes(b"the second cut")
        _change_item(
            self.tmp, clip("a"), lambda c: c["output"].update(path="clips/a-r2.mp4", sha256=digest(new), verified=True)
        )
        c = Ledger(self.tmp, recover=False).data["items"][0]
        self.assertNotEqual(c["output"]["sha256"], c["delivery"]["sha256"])
        delivery.build_delivery(self.tmp)
        c = Ledger(self.tmp, recover=False).data["items"][0]
        self.assertEqual(c["output"]["sha256"], c["delivery"]["sha256"])

    def test_a_record_without_the_digest_gets_it_in_the_next_delivery(self):
        self.same_beat("a")
        ledger = Ledger(self.tmp)
        c = ledger.data["items"][0]
        wanted = json.loads(json.dumps(c["delivery"]))
        del c["delivery"]["sha256"]
        ledger.save_many("fixture", [c])
        self.assertEqual(1, len(delivery.build_delivery(self.tmp)["items"]))
        self.assertEqual(wanted, Ledger(self.tmp, recover=False).data["items"][0]["delivery"])


if __name__ == "__main__":
    unittest.main()
