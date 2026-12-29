"""Regression tests for `scripts/getbrolls/delivery.py` safety fixes.

Covers: refusing a symlinked `entrega/` root, confining every sweep deletion to the
real `entrega/` directory, only treating a symlink as generator-owned when it both
matches the naming pattern and resolves into this project's `brolls/`, distinguishing
an I/O failure from a real content difference when comparing delivered files, surfacing
a failed read-only chmod through the project's warning channel instead of swallowing
it, and never delivering an item whose `output.verified` is explicitly `False` or whose
approval was rejected.
"""

import hashlib
import json
import os
import re
import shutil
import stat as stat_module
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

# The skill's personal folder goes to a temp dir: no test touches ~/.getbrolls.
import _isolation  # noqa: F401  (import effect: sets GB_HOME)  # pylint: disable=unused-import
from _paths import ROOT  # `_paths` also puts scripts/ on sys.path
from _portable import unlink_frozen
from _symlink import needs_symlink

from getbrolls import delivery, delivery_files, logs, runtime
from getbrolls.commands import mark_rejected
from getbrolls.ledger import Ledger, digest
from getbrolls.models import candidate, invalidate_approval, now, set_segment

# The advice of a file the person can recreate ("Rename or delete it"): never given when the file in `entrega/`
# may be the only copy.
SUGGESTS_DELETING = r"\bdelete\b"


def fetched(source_id, title, shot=None, clip: str | None = "clips/x.mp4", sheet: str | None = "previews/x.jpg"):
    """Same shape `tests/test_delivery.py` uses: an approved, verified, collected candidate."""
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
    # The bytes that `project` writes, so that the record is true.
    c["output"] = {"path": clip, "sha256": hashlib.sha256(f"content of {clip}".encode()).hexdigest(), "verified": True}
    c["state"] = "verified"
    if shot:
        c["shot"] = shot
        c["id"] += ":shot:" + shot
    return c


def project(tmp, items):
    """Synthetic project with the files of `brolls/` really on disk."""
    ledger = Ledger(tmp)
    stored = [ledger.add(c) for c in items]
    ledger.save_many("fixture", stored)
    for c in stored:
        for rel in (c["output"].get("path"), c["preview"].get("contact_sheet_path")):
            if rel:
                path = ledger.root / rel
                path.parent.mkdir(parents=True, exist_ok=True)
                if not path.exists():
                    path.write_bytes(b"content of " + rel.encode())
    return ledger


def _force_rmtree(path):
    """Remove `path` even if a frozen (read-only) delivered file ended up inside it.

    Only needed for the negative-proof cleanup: a fixed `build_delivery` never writes
    here, but this keeps teardown robust regardless.
    """

    def _on_error(func, target, exc_info):
        Path(target).chmod(stat_module.S_IWRITE | stat_module.S_IREAD)
        func(target)

    # onerror (not onexc) for compatibility with Python 3.11, as in runtime.retry().
    shutil.rmtree(path, onerror=_on_error)  # pylint: disable=deprecated-argument


def _symlinks_available(tmp):
    """True when this environment can really create a symlink (a clean failure otherwise)."""
    probe_target = Path(tmp) / "probe-target"
    probe_target.write_bytes(b"x")
    probe_link = Path(tmp) / "probe-link"
    try:
        probe_link.symlink_to(probe_target)
    except (OSError, NotImplementedError):
        return False
    return True


@needs_symlink
class SymlinkedDeliveryRoot(unittest.TestCase):
    """Regression: `entrega/` as a symlink let the sweep delete files from another folder."""

    def test_deliver_refuses_when_entrega_itself_is_a_symlink(self):
        with tempfile.TemporaryDirectory() as tmp:
            if not _symlinks_available(tmp):
                self.skipTest("symlinks are not available in this environment")
            project(tmp, [fetched("a", "Stage", shot="opening")])
            victim = Path(tmp).parent / (Path(tmp).name + "-victim")
            victim.mkdir()
            (victim / "ORIGEM.md").write_text("do not touch", encoding="utf-8")
            (victim / "file-of-the-victim.txt").write_text("do not touch", encoding="utf-8")
            entrega = Path(tmp) / delivery.DELIVERY_DIR
            entrega.symlink_to(victim, target_is_directory=True)
            try:
                with self.assertRaises(ValueError) as caught:
                    delivery.build_delivery(tmp)
                self.assertIn("symbolic link", str(caught.exception))
                # Nothing in the target folder was touched: the refusal happens before any write.
                self.assertEqual(
                    {"ORIGEM.md", "file-of-the-victim.txt"},
                    {p.name for p in victim.iterdir()},
                )
                self.assertEqual("do not touch", (victim / "ORIGEM.md").read_text(encoding="utf-8"))
            finally:
                entrega.unlink()
                _force_rmtree(victim)

    def test_deliver_refuses_even_in_dry_run(self):
        """A dry run refuses too: just reporting would already follow the link out of the project."""
        with tempfile.TemporaryDirectory() as tmp:
            if not _symlinks_available(tmp):
                self.skipTest("symlinks are not available in this environment")
            project(tmp, [fetched("a", "Stage", shot="opening")])
            victim = Path(tmp).parent / (Path(tmp).name + "-victim-dry")
            victim.mkdir()
            entrega = Path(tmp) / delivery.DELIVERY_DIR
            entrega.symlink_to(victim, target_is_directory=True)
            try:
                with self.assertRaises(ValueError):
                    delivery.build_delivery(tmp, dry_run=True)
            finally:
                entrega.unlink()
                _force_rmtree(victim)

    def test_sweep_never_deletes_through_a_symlinked_beat_directory(self):
        """Even when `entrega/` itself is not a link, a beat folder turned into a link is not a confined path."""
        with tempfile.TemporaryDirectory() as tmp:
            if not _symlinks_available(tmp):
                self.skipTest("symlinks are not available in this environment")
            root = Path(tmp) / "entrega"
            root.mkdir()
            victim = Path(tmp) / "victim"
            victim.mkdir()
            (victim / "ORIGEM.md").write_text("do not touch", encoding="utf-8")
            beat_link = root / "01-opening-target"
            beat_link.symlink_to(victim, target_is_directory=True)
            try:
                # `01-opening-target` is no longer in the plan (`expected` is empty): without the
                # confinement, `_sweep` would delete `ORIGEM.md` inside the target of the link.
                removed, _kept = delivery._sweep(root, expected=set(), dry_run=False, owned=(), brolls_root=None)
                self.assertEqual([], removed)
                self.assertTrue((victim / "ORIGEM.md").is_file())
                self.assertEqual("do not touch", (victim / "ORIGEM.md").read_text(encoding="utf-8"))
            finally:
                beat_link.unlink()

    def test_a_real_empty_beat_directory_rmdir_failure_is_a_warning_not_a_crash(self):
        """The same non-fatal contract `_freeze` already has: an `OSError` while
        removing an empty, orphaned beat directory must not abort `_sweep`."""

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "entrega"
            root.mkdir()
            beat_dir = root / "01-opening-target"
            beat_dir.mkdir()

            def refuse(*_args, **_kwargs):
                raise OSError(13, "Permission denied")

            event = {"warnings": [], "state_committed": False}
            token = runtime.ACTIVE.set(event)
            try:
                with patch.object(Path, "rmdir", refuse):
                    # The manifest still names a file of this folder: it is the folder of a beat, not the person's.
                    owned = ("01-opening-target/01-opening-target.mp4",)
                    removed, kept = delivery._sweep(root, expected=set(), dry_run=False, owned=owned, brolls_root=None)
            finally:
                runtime.ACTIVE.reset(token)
            self.assertEqual([], removed)
            self.assertEqual([], kept)
            self.assertTrue(beat_dir.is_dir())
            self.assertTrue(any(w["code"] == "DELIVERY_SWEEP_RMDIR_FAILED" for w in event["warnings"]))

    def test_an_empty_symlinked_beat_directory_is_kept_not_crashed_on(self):
        """Regression: `path.is_dir()` follows symlinks, so a symlink named like a beat
        directory pointing at an EMPTY outside directory used to satisfy the
        `rmdir` gate and then raise `NotADirectoryError`, breaking `deliver` for
        good until someone found and removed the link by hand."""
        with tempfile.TemporaryDirectory() as tmp:
            if not _symlinks_available(tmp):
                self.skipTest("symlinks are not available in this environment")
            root = Path(tmp) / "entrega"
            root.mkdir()
            empty_outside = Path(tmp) / "empty-outside"
            empty_outside.mkdir()
            beat_link = root / "01-opening-target"
            beat_link.symlink_to(empty_outside, target_is_directory=True)
            try:
                removed, kept = delivery._sweep(root, expected=set(), dry_run=False, owned=(), brolls_root=None)
                self.assertEqual([], removed)
                self.assertEqual(["01-opening-target"], kept)
                self.assertTrue(beat_link.is_symlink())
                self.assertTrue(empty_outside.is_dir())
            finally:
                beat_link.unlink()


@needs_symlink
class ForeignSymlinksSurviveSweep(unittest.TestCase):
    """Regression: any symlink in `entrega/` was treated as an orphan of the generator."""

    def test_a_symlink_the_generator_would_make_into_brolls_is_still_swept_as_orphan(self):
        """It keeps pruning what is its own: a link into `brolls/` goes away when it becomes an orphan."""
        with tempfile.TemporaryDirectory() as tmp:
            if not _symlinks_available(tmp):
                self.skipTest("symlinks are not available in this environment")
            ledger = project(tmp, [fetched("a", "Stage", shot="opening")])
            delivery.build_delivery(tmp)
            beat_dir = next(p for p in (Path(tmp) / "entrega").iterdir() if p.is_dir() and p.name != delivery.NO_BEAT)
            inside_brolls = ledger.root / "clips" / "x.mp4"
            generator_like_link = beat_dir / f"{beat_dir.name}-2.mp4"
            generator_like_link.symlink_to(inside_brolls)
            # Renaming the beat makes the whole folder an orphan in the next run.
            ledger.data["items"][0]["shot"] = "closing"
            ledger.save_many("fixture", ledger.data["items"])
            delivery.build_delivery(tmp)
            self.assertFalse(beat_dir.exists())

    def test_a_symlink_the_user_made_to_something_outside_brolls_is_kept(self):
        with tempfile.TemporaryDirectory() as tmp:
            if not _symlinks_available(tmp):
                self.skipTest("symlinks are not available in this environment")
            project(tmp, [fetched("a", "Stage", shot="opening")])
            delivery.build_delivery(tmp)
            beat_dir = next(p for p in (Path(tmp) / "entrega").iterdir() if p.is_dir() and p.name != delivery.NO_BEAT)
            outside = Path(tmp) / "my-café-media.mp4"
            outside.write_bytes(b"not from get-brolls")
            # A name that matches the media pattern of the beat (`<folder>-2.<ext>`), but the target
            # is not inside `brolls/`: it is still a link of the person.
            user_link = beat_dir / f"{beat_dir.name}-2.mp4"
            user_link.symlink_to(outside)
            report = delivery.build_delivery(tmp)
            self.assertTrue(user_link.is_file() or user_link.is_symlink())
            self.assertIn(f"{beat_dir.name}/{user_link.name}", report["kept"])
            self.assertTrue(outside.is_file())


class ComparisonIOFailureIsNotAnEditClaim(unittest.TestCase):
    """Regression: an `OSError` while comparing became "it looks like your edit"."""

    def test_link_or_copy_reports_the_os_error_instead_of_blaming_an_edit(self):
        """Wiring test: `link_or_copy` must translate `_CompareError` into an IO message,
        never into the "it looks like your edit" content-mismatch message."""

        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "src.mp4"
            dest = Path(tmp) / "dest.mp4"
            src.write_bytes(b"same content")
            dest.write_bytes(b"same content")

            broken = delivery_files._CompareError(f"[Errno 13] Permission denied: '{dest}'")
            with (
                patch.object(delivery_files, "_same_file", side_effect=broken),
                self.assertRaises(ValueError) as caught,
            ):
                delivery.link_or_copy(src, dest)
            message = str(caught.exception)
            self.assertNotIn("it looks like your edit", message)
            self.assertIn(str(dest), message)
            self.assertIn("Permission denied", message)

    def test_same_file_raises_compare_error_instead_of_silently_returning_false(self):
        with tempfile.TemporaryDirectory() as tmp:
            missing = Path(tmp) / "missing.mp4"
            other = Path(tmp) / "other.mp4"
            other.write_bytes(b"x")
            with self.assertRaises(delivery_files._CompareError):
                delivery_files._same_file(missing, other)

    def test_same_bytes_raises_compare_error_instead_of_silently_returning_false(self):
        with tempfile.TemporaryDirectory() as tmp:
            missing = Path(tmp) / "missing.mp4"
            other = Path(tmp) / "other.mp4"
            other.write_bytes(b"x")
            with self.assertRaises(delivery_files._CompareError):
                delivery_files._same_bytes(missing, other)


class InterruptedCopy(unittest.TestCase):
    """A copy interrupted midway (Ctrl+C) must not leave a truncated file in `entrega/`."""

    def test_interrupted_copy_leaves_no_partial_file(self):
        real_copy = shutil.copy2

        def interrupted(src, dst, *_args, **_kwargs):
            with Path(src).open("rb") as source, Path(dst).open("wb") as target:
                target.write(source.read(5))
            raise KeyboardInterrupt

        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {"GB_DELIVERY_COPY": "1"}):
            project(tmp, [fetched("a", "Stage", shot="opening")])
            plan = delivery.build_delivery(tmp, dry_run=True)
            dest = Path(tmp) / plan["items"][0]["path"]
            with patch.object(shutil, "copy2", interrupted), self.assertRaises(KeyboardInterrupt):
                delivery.build_delivery(tmp)
            self.assertFalse(dest.exists())
            self.assertEqual([], [p.name for p in dest.parent.iterdir()] if dest.parent.is_dir() else [])
            self.assertIs(real_copy, shutil.copy2)
            # The next run does not claim "your edit": nothing half done was left.
            report = delivery.build_delivery(tmp)
            self.assertEqual(["copy"], [i["method"] for i in report["items"]])
            self.assertEqual((Path(tmp) / "brolls" / "clips" / "x.mp4").read_bytes(), dest.read_bytes())


class MissingClip(unittest.TestCase):
    """A clip gone from `clips/` with the manifest saying `verified` does not become "delivered"."""

    def test_missing_clip_is_a_conflict_not_a_delivery(self):
        for delivered_before in (False, True):
            with self.subTest(delivered_before=delivered_before), tempfile.TemporaryDirectory() as tmp:
                ledger = project(
                    tmp,
                    [
                        fetched("a", "Stage", shot="opening", clip="clips/a.mp4", sheet="previews/a.jpg"),
                        fetched("b", "Audience", shot="closing", clip="clips/b.mp4", sheet="previews/b.jpg"),
                    ],
                )
                if delivered_before:
                    delivery.build_delivery(tmp)
                before = {c["id"]: c.get("delivery") for c in Ledger(tmp, recover=False).data["items"]}
                unlink_frozen(ledger.root / "clips" / "a.mp4")
                with self.assertRaises(ValueError) as caught:
                    delivery.build_delivery(tmp)
                message = str(caught.exception)
                self.assertIn("clips/a.mp4", message)
                self.assertIn("verify", message)
                stored = {c["output"]["path"]: c for c in Ledger(tmp, recover=False).data["items"]}
                missing = stored["clips/a.mp4"]
                # The record stays, and says that this delivery waits for the person.
                told = {**before[missing["id"]], "stopped": True} if delivered_before else None
                self.assertEqual(told, missing.get("delivery"))
                # The other item is still delivered as usual.
                self.assertTrue((stored["clips/b.mp4"].get("delivery") or {}).get("method"))
                index = (Path(tmp) / "entrega" / "README.md").read_text(encoding="utf-8")
                self.assertIn("## Conflicts", index)
                conflicts = index.split("## Conflicts", 1)[1]
                self.assertIn("clips/a.mp4", conflicts)
                self.assertIn("verify", conflicts)
                # Outside the table: the line of the conflicting item does not say that it was delivered.
                self.assertNotIn("01-opening", index.split("## Conflicts", 1)[0].split("|---|", 1)[1])
                self.assertIn("01-opening", conflicts)
                if delivered_before:
                    # What was already in `entrega/` stays: the sweep does not delete the conflicting item.
                    self.assertTrue((Path(tmp) / before[missing["id"]]["path"]).is_file())


def _brief_with_target(tmp, target):
    """A valid BRIEF.md with a single beat (the `opening` of the template), with the given target."""
    raw = (ROOT / "docs" / "BRIEF.md").read_text(encoding="utf-8")
    block = re.findall(r"```json\s*\n(.*?)\n```", raw, re.DOTALL)[0]
    data = json.loads(block)
    data["beats"] = [{**data["beats"][0], "target": target}]
    Path(tmp, "BRIEF.md").write_text(
        raw.replace(block, json.dumps(data, ensure_ascii=False, indent=2), 1), encoding="utf-8"
    )
    return data["beats"][0]["id"]


class SweepKeepsEditedCopies(unittest.TestCase):
    """With `GB_DELIVERY_COPY=1`, the edited copy in a folder that left the plan is never deleted."""

    def _delivered_copy(self, tmp):
        beat = _brief_with_target(tmp, "Main stage")
        c = fetched("a", "Stage", shot=beat)
        project(tmp, [c])
        first = delivery.build_delivery(tmp)
        self.assertEqual(["copy"], [i["method"] for i in first["items"]])
        return Path(tmp) / first["items"][0]["path"]

    def test_sweep_never_deletes_an_edited_copy(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {"GB_DELIVERY_COPY": "1"}):
            media = self._delivered_copy(tmp)
            # The copy is independent: editing it is what COPY_NOTE invites the person to do.
            media.write_bytes(b"MY EDITED CUT")
            # The target of the beat changes and the delivery folder changes its name.
            _brief_with_target(tmp, "Another target, completely different")
            with self.assertRaises(ValueError) as caught:
                delivery.build_delivery(tmp)
            self.assertIn(media.relative_to(Path(tmp) / "entrega").as_posix(), str(caught.exception))
            # Without a source that matches, the message does not suggest deleting anything.
            self.assertNotRegex(str(caught.exception), SUGGESTS_DELETING)
            self.assertEqual(b"MY EDITED CUT", media.read_bytes())
            # The ORIGEM.md of the edited copy stays with it: origin and conditions of use do not vanish.
            self.assertIn("Candidate:", (media.parent / "ORIGEM.md").read_text(encoding="utf-8"))
            stored = Ledger(tmp, recover=False).data["items"][0]["delivery"]["path"]
            new = Path(tmp) / stored
            self.assertNotEqual(media, new)
            self.assertEqual(b"content of clips/x.mp4", new.read_bytes())
            index = (Path(tmp) / "entrega" / "README.md").read_text(encoding="utf-8")
            conflicts = index.split("## Conflicts", 1)[1]
            self.assertIn(media.name, conflicts)
            self.assertNotRegex(conflicts, SUGGESTS_DELETING)
            # The dry run sees the same conflict and does not delete anything either.
            dry = delivery.build_delivery(tmp, dry_run=True)
            self.assertEqual([str(caught.exception)], dry["conflicts"])
            self.assertEqual(b"MY EDITED CUT", media.read_bytes())
            self.assertTrue((media.parent / "ORIGEM.md").is_file())

    def test_sweep_still_removes_an_untouched_copy(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {"GB_DELIVERY_COPY": "1"}):
            media = self._delivered_copy(tmp)
            _brief_with_target(tmp, "Another target, completely different")
            report = delivery.build_delivery(tmp)
            self.assertFalse(media.exists())
            self.assertFalse(media.parent.exists())
            self.assertIn(media.relative_to(Path(tmp) / "entrega").as_posix(), report["removed"])
            self.assertTrue((Path(tmp) / report["items"][0]["path"]).is_file())


def _two_delivered(tmp):
    """Two delivered items (`a` in the `opening` beat, `b` in `closing`): {id: file in `entrega/`}."""
    project(
        tmp,
        [
            fetched("a", "Stage", shot="opening", clip="clips/a.mp4", sheet="previews/a.jpg"),
            fetched("b", "Audience", shot="closing", clip="clips/b.mp4", sheet="previews/b.jpg"),
        ],
    )
    first = delivery.build_delivery(tmp)
    return {i["id"]: Path(tmp) / i["path"] for i in first["items"]}


def _change_item(tmp, clip, change):
    """Applies `change` to the item whose clip is `clip` and writes the manifest; returns the item."""
    ledger = Ledger(tmp, recover=False)
    c = next(x for x in ledger.data["items"] if x["output"]["path"] == clip)
    change(c)
    ledger.save_many("test", [c])
    return c


class OrphanMessageUsesSlashes(unittest.TestCase):
    """The text of a conflict names the file with `/` on every system, and never with the folder of this computer."""

    def orphan(self, vanished):
        """The conflict of `a/b.mp4`, in a project that is the one of the running command."""
        # pylint: disable-next=consider-using-with
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        ctx = SimpleNamespace(root=root / "entrega", delivered={})
        with (
            patch.object(delivery, "_vanished_clip", return_value=vanished),
            patch.object(logs, "project_root", return_value=root),
        ):
            message, _rel, _note = delivery._edited_orphan(ctx, "a/b.mp4", None)
        self.assertTrue(message.startswith("<project>/entrega/a/b.mp4 is no longer in the delivery plan"), message)
        self.assertNotIn("\\", message)
        self.assertNotIn(root.as_posix(), message)

    def test_an_edited_orphan_with_no_clip_is_named_with_slashes(self):
        with patch.object(delivery, "_good_copy", return_value=None):
            self.orphan(None)

    def test_an_edited_orphan_whose_clip_vanished_is_named_with_slashes(self):
        self.orphan("brolls/x.mp4")


class SweepKnowsEveryRevision(unittest.TestCase):
    """The untouched link (or copy) of a clip that left the manifest is still ours.

    `reject`, a new cut (`set_segment`), a change of format (`invalidate_approval`) and a
    `fetch` of another revision take the path of the clip out of the manifest, but the file stays
    in `brolls/clips/`: the sweep deletes what is left of it in `entrega/` without claiming an edit.
    """

    CHANGES = (
        ("reject", lambda c: mark_rejected(c, "does not work anymore")),
        ("set_segment", lambda c: set_segment(c, 0, 1.5)),
        ("invalidate_approval", lambda c: invalidate_approval(c, bump_revision=True)),
    )

    def test_deliver_after_the_clip_left_the_manifest_sweeps_the_untouched_files(self):
        for env in ({}, {"GB_DELIVERY_COPY": "1"}):
            for name, change in self.CHANGES:
                with (
                    self.subTest(change=name, env=env),
                    tempfile.TemporaryDirectory() as tmp,
                    patch.dict(os.environ, env),
                ):
                    delivered = _two_delivered(tmp)
                    c = _change_item(tmp, "clips/a.mp4", change)
                    media = delivered[c["id"]]
                    self.assertTrue(media.is_file())
                    report = delivery.build_delivery(tmp)
                    self.assertFalse(media.exists())
                    self.assertFalse(media.parent.exists())
                    self.assertIn(media.relative_to(Path(tmp) / "entrega").as_posix(), report["removed"])
                    self.assertEqual([], report["kept"])
                    # The canonical clip stays in brolls/, untouched.
                    self.assertEqual(b"content of clips/a.mp4", (Path(tmp) / "brolls/clips/a.mp4").read_bytes())

    def test_a_new_revision_and_a_renamed_beat_sweep_the_old_link(self):
        with tempfile.TemporaryDirectory() as tmp:
            beat = _brief_with_target(tmp, "Main stage")
            ledger = project(tmp, [fetched("a", "Stage", shot=beat, clip="clips/a-r1.mp4", sheet="previews/a.jpg")])
            first = delivery.build_delivery(tmp)
            old = Path(tmp) / first["items"][0]["path"]
            # A `fetch` of another cut writes a new `-r2`; the `-r1` stays on disk.
            (ledger.root / "clips" / "a-r2.mp4").write_bytes(b"bytes of revision 2")
            new = digest(ledger.root / "clips" / "a-r2.mp4")
            _change_item(tmp, "clips/a-r1.mp4", lambda c: c["output"].update(path="clips/a-r2.mp4", sha256=new))
            _brief_with_target(tmp, "Another different target")
            report = delivery.build_delivery(tmp)
            self.assertFalse(old.exists())
            self.assertIn(old.relative_to(Path(tmp) / "entrega").as_posix(), report["removed"])
            self.assertEqual(b"bytes of revision 2", (Path(tmp) / report["items"][0]["path"]).read_bytes())

    def test_a_regenerated_contact_sheet_in_a_renamed_beat_is_swept(self):
        """`preview` rewrites the sheet at the same path (new inode): the one in `entrega/` is just an old preview."""
        with tempfile.TemporaryDirectory() as tmp:
            beat = _brief_with_target(tmp, "Main stage")
            ledger = project(tmp, [fetched("a", "Stage", shot=beat)])
            first = delivery.build_delivery(tmp)
            old_sheet = (Path(tmp) / first["items"][0]["path"]).parent / "contact-sheet.jpg"
            self.assertTrue(old_sheet.is_file())
            staged = ledger.root / "previews" / "stage.jpg"
            staged.write_bytes(b"rewritten sheet")
            staged.replace(ledger.root / "previews" / "x.jpg")
            _brief_with_target(tmp, "Another different target")
            report = delivery.build_delivery(tmp)
            self.assertFalse(old_sheet.exists())
            self.assertFalse(old_sheet.parent.exists())
            self.assertIn(old_sheet.relative_to(Path(tmp) / "entrega").as_posix(), report["removed"])

    def test_the_last_copy_of_a_vanished_clip_is_kept_with_its_own_message(self):
        """The clip is gone and `verify` marked it as not verified: the file in `entrega/` may be the only copy."""
        with tempfile.TemporaryDirectory() as tmp:
            delivered = _two_delivered(tmp)
            c = _change_item(tmp, "clips/a.mp4", lambda c: c["output"].update(verified=False))
            media = delivered[c["id"]]
            unlink_frozen(Path(tmp) / "brolls" / "clips" / "a.mp4")
            with self.assertRaises(ValueError) as caught:
                delivery.build_delivery(tmp)
            message = str(caught.exception)
            self.assertIn(media.relative_to(Path(tmp) / "entrega").as_posix(), message)
            self.assertIn("brolls/clips/a.mp4", message)
            self.assertIn("only copy", message)
            self.assertNotRegex(message, r"\byour edit\b")
            self.assertNotRegex(message, SUGGESTS_DELETING)
            self.assertEqual(b"content of clips/a.mp4", media.read_bytes())
            self.assertTrue((media.parent / "ORIGEM.md").is_file())
            conflicts = (Path(tmp) / "entrega" / "README.md").read_text(encoding="utf-8").split("## Conflicts", 1)[1]
            self.assertIn(media.name, conflicts)
            self.assertIn("only copy", conflicts)
            dry = delivery.build_delivery(tmp, dry_run=True)
            self.assertEqual([message], dry["conflicts"])
            # Putting the file back in brolls/ is the way back: the next `deliver` passes.
            shutil.copy2(media, Path(tmp) / "brolls" / "clips" / "a.mp4")
            _change_item(tmp, "clips/a.mp4", lambda c: c["output"].update(verified=True))
            report = delivery.build_delivery(tmp)
            self.assertEqual(2, len(report["items"]))


class LeftoverPartFiles(unittest.TestCase):
    """The `.part` that a forced kill left belongs to the generator, not "what you created there"."""

    def test_a_leftover_part_file_is_swept_inside_and_outside_the_plan(self):
        with tempfile.TemporaryDirectory() as tmp:
            beat = _brief_with_target(tmp, "Main stage")
            project(tmp, [fetched("a", "Stage", shot=beat)])
            first = delivery.build_delivery(tmp)
            media = Path(tmp) / first["items"][0]["path"]
            planned = media.with_name(media.name + ".part")
            planned.write_bytes(media.read_bytes()[:4])
            sheet_part = media.parent / "contact-sheet.jpg.gb0a1b2c3d.part"
            sheet_part.write_bytes((media.parent / "contact-sheet.jpg").read_bytes()[:4])
            _brief_with_target(tmp, "Another different target")
            report = delivery.build_delivery(tmp)
            self.assertFalse(planned.exists())
            self.assertFalse(sheet_part.exists())
            self.assertFalse(media.parent.exists())
            self.assertEqual([], report["kept"])
            # Inside a folder that is still in the plan, the leftover goes away too.
            current = Path(tmp) / report["items"][0]["path"]
            leftover = current.with_name(current.name + ".part")
            leftover.write_bytes(current.read_bytes()[:4])
            again = delivery.build_delivery(tmp)
            self.assertFalse(leftover.exists())
            self.assertEqual([], again["kept"])

    def test_a_part_file_the_person_named_outside_the_generator_names_is_kept(self):
        with tempfile.TemporaryDirectory() as tmp:
            project(tmp, [fetched("a", "Stage", shot="opening")])
            first = delivery.build_delivery(tmp)
            mine = (Path(tmp) / first["items"][0]["path"]).parent / "my-video.mp4.part"
            mine.write_bytes(b"mine")
            report = delivery.build_delivery(tmp)
            self.assertTrue(mine.exists())
            self.assertIn(mine.relative_to(Path(tmp) / "entrega").as_posix(), report["kept"])


class CopyReadOnlyWarning(unittest.TestCase):
    """A copy that cannot be made editable becomes a warning, with the final name of the file."""

    def _frozen_clip(self, tmp):
        src = Path(tmp) / "clip.mp4"
        src.write_bytes(b"bytes of the clip")
        src.chmod(0o444)
        return src

    def test_a_chmod_failure_on_the_copy_is_a_warning_naming_the_final_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = self._frozen_clip(tmp)
            dest = Path(tmp) / "entrega" / "01-a" / "01-a.mp4"
            dest.parent.mkdir(parents=True)

            def refuse(*_args, **_kwargs):
                raise OSError(13, "Permission denied")

            event = {"warnings": [], "state_committed": False}
            token = runtime.ACTIVE.set(event)
            try:
                with patch.object(Path, "chmod", refuse):
                    delivery_files._copy_whole(src, dest)
            finally:
                runtime.ACTIVE.reset(token)
            warning = next(w for w in event["warnings"] if w["code"] == "DELIVERY_COPY_READ_ONLY")
            # The final file by its label (`labels.shown`), never the machine path nor the `.part`.
            self.assertIn("/entrega/01-a/01-a.mp4 editable", warning["message"])
            self.assertNotIn(str(dest.parent), warning["message"])
            self.assertNotIn(".part", warning["message"])
            self.assertEqual(b"bytes of the clip", dest.read_bytes())

    def test_a_copy_outside_entrega_keeps_the_mode_and_records_nothing(self):
        """`export` uses the same ladder without chmod: the copy of a frozen clip comes out like the clip."""
        with tempfile.TemporaryDirectory() as tmp:
            src = self._frozen_clip(tmp)
            dest = Path(tmp) / "export" / "clip.mp4"
            event = {"warnings": [], "state_committed": False}
            token = runtime.ACTIVE.set(event)
            try:
                with patch.object(os, "link", side_effect=OSError("another volume")):
                    method = delivery.link_or_copy(src, dest, allow_symlink=False, editable_copy=False)
            finally:
                runtime.ACTIVE.reset(token)
            self.assertEqual("copy", method)
            self.assertEqual(0o444, stat_module.S_IMODE(dest.stat().st_mode))
            self.assertEqual([], event["warnings"])
            dest.chmod(0o644)


class FreezeFailureIsSurfacedAsAWarning(unittest.TestCase):
    """Regression: `_freeze` swallowed `OSError`, which made the read-only promise false."""

    def test_a_chmod_failure_records_a_warning_instead_of_vanishing(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "frozen.mp4"
            path.write_bytes(b"bytes")

            def refuse(*args, **kwargs):
                raise OSError(13, "Permission denied")

            original = os.chmod
            os.chmod = refuse
            event = {"warnings": [], "state_committed": False}
            token = runtime.ACTIVE.set(event)
            try:
                delivery_files._freeze(path, "hardlink")
            finally:
                runtime.ACTIVE.reset(token)
                os.chmod = original
            self.assertTrue(any(w["code"] == "DELIVERY_FREEZE_FAILED" for w in event["warnings"]))
            warning = next(w for w in event["warnings"] if w["code"] == "DELIVERY_FREEZE_FAILED")
            self.assertIn(f"/{path.name} read-only", warning["message"])
            self.assertNotIn(str(path.parent), warning["message"])

    def test_a_successful_freeze_records_no_warning(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "frozen.mp4"
            path.write_bytes(b"bytes")
            event = {"warnings": [], "state_committed": False}
            token = runtime.ACTIVE.set(event)
            try:
                delivery_files._freeze(path, "hardlink")
            finally:
                runtime.ACTIVE.reset(token)
            self.assertEqual([], event["warnings"])


class UnverifiedAndRejectedItemsAreNeverDelivered(unittest.TestCase):
    """Regression: `_plan` delivered by `output.path` alone, without looking at integrity/approval."""

    def test_an_item_with_verified_explicitly_false_is_skipped_with_a_reason(self):
        with tempfile.TemporaryDirectory() as tmp:
            bad = fetched("a", "Stage", shot="opening")
            bad["output"]["verified"] = False
            project(tmp, [bad])
            report = delivery.build_delivery(tmp)
            self.assertEqual([], report["items"])
            self.assertEqual(1, len(report["skipped"]))
            self.assertEqual(bad["id"], report["skipped"][0]["id"])
            self.assertTrue(report["skipped"][0]["reason"])
            # It does not land in `entrega/`: no beat folder, no media written.
            self.assertFalse(any((Path(tmp) / "entrega").rglob("*.mp4")))

    def test_a_rejected_item_is_skipped_even_if_output_still_has_a_path(self):
        """Extra defense: even if `reject` has not cleared `output` yet, `_plan` refuses."""
        with tempfile.TemporaryDirectory() as tmp:
            bad = fetched("a", "Stage", shot="opening")
            bad["approval"]["status"] = "rejected"
            project(tmp, [bad])
            report = delivery.build_delivery(tmp)
            self.assertEqual([], report["items"])
            self.assertEqual(1, len(report["skipped"]))
            self.assertEqual(bad["id"], report["skipped"][0]["id"])

    def test_falsy_but_not_the_false_singleton_is_also_skipped(self):
        """Regression: the old guard used `is False`, so `0`/`None` (falsy, but not the
        `False` singleton) slipped through and were delivered anyway, while
        `STAGE_TESTS["verified"]` in summaries.py (which uses `bool(...)`) already
        reported the same item as unverified — an inconsistent reader."""
        for falsy in (0, None, 0.0, ""):
            with self.subTest(verified=falsy), tempfile.TemporaryDirectory() as tmp:
                bad = fetched("a", "Stage", shot="opening")
                bad["output"]["verified"] = falsy
                project(tmp, [bad])
                report = delivery.build_delivery(tmp)
                self.assertEqual([], report["items"])
                self.assertEqual(1, len(report["skipped"]))
                self.assertEqual(bad["id"], report["skipped"][0]["id"])

    def test_an_item_with_verified_true_still_delivers_normally(self):
        with tempfile.TemporaryDirectory() as tmp:
            fine = fetched("a", "Stage", shot="opening")
            fine["output"]["verified"] = True
            project(tmp, [fine])
            report = delivery.build_delivery(tmp)
            self.assertEqual(1, len(report["items"]))
            self.assertEqual([], report["skipped"])

    def test_an_item_whose_output_has_no_verified_key_still_delivers(self):
        """Older manifests written before `verified` existed must keep delivering:
        the rule is about a falsy value that IS present, not about absence."""
        with tempfile.TemporaryDirectory() as tmp:
            fine = fetched("a", "Stage", shot="opening")
            del fine["output"]["verified"]
            # `validate_manifest` requires the key, so this bypasses the ledger and
            # calls `_plan` directly, the way a hand-edited old manifest would look.
            groups, skipped = delivery._plan(tmp, [fine])
            self.assertEqual([], skipped)
            self.assertEqual(1, sum(len(g["items"]) for g in groups))

    def test_a_freshly_fetched_clip_with_no_shot_still_delivers_as_an_orphan(self):
        """`fetch` writes `verified: True`; the check must not exclude clips that were just fetched."""
        with tempfile.TemporaryDirectory() as tmp:
            fresh = fetched("a", "No beat")
            project(tmp, [fresh])
            report = delivery.build_delivery(tmp)
            self.assertEqual(1, len(report["items"]))
            self.assertEqual([], report["skipped"])


if __name__ == "__main__":
    unittest.main()
