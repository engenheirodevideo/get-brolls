"""The `entrega/` layer: the same collection, organized by beat, without touching what is canonical.

`brolls/` is still the source of truth; `entrega/` is derived and can be generated again. So the
tests cover: a stable name, repeating without damage, an orphan link removed, falling back
to a copy when the system does not allow links, a dry run that does not write, a dangerous path
refused, a file edited by the person preserved and `verify`, which warns instead of failing.
"""

import errno
import hashlib
import json
import os
import re
import shutil
import stat
import tempfile
import types
import unittest
from pathlib import Path
from typing import ClassVar
from unittest.mock import patch

# The skill's personal folder goes to a temporary one: no test touches ~/.getbrolls.
import _isolation  # noqa: F401  (import effect: sets GB_HOME)  # pylint: disable=unused-import
from _paths import ROOT
from _symlink import needs_symlink

from getbrolls import delivery, delivery_files, delivery_plan, delivery_sweep

# Imported again with an alias only to isolate the setup of the test that needs it
# (same reason as redefined-outer-name in tests/pylintrc).
from getbrolls import delivery as module  # pylint: disable=reimported
from getbrolls.commands import execute
from getbrolls.ledger import Ledger
from getbrolls.models import candidate, now, set_segment
from getbrolls.runtime import audited


def fetched(source_id, title, shot=None, clip: str | None = "clips/x.mp4", sheet: str | None = "previews/x.jpg"):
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


def with_brief(tmp):
    """Valid BRIEF.md with an `opening` beat, so that the next-step ladder has somewhere to go."""

    raw = (ROOT / "docs" / "BRIEF.md").read_text(encoding="utf-8")
    block = re.findall(r"```json\s*\n(.*?)\n```", raw, re.DOTALL)[0]
    data = json.loads(block)
    data["beats"] = [data["beats"][0]]
    Path(tmp, "BRIEF.md").write_text(
        raw.replace(block, json.dumps(data, ensure_ascii=False, indent=2), 1),
        encoding="utf-8",
    )


def project(tmp, items):
    """Synthetic project with the `brolls/` files really on disk."""
    ledger = Ledger(tmp)
    stored = [ledger.add(c) for c in items]
    ledger.save_many("fixture", stored)
    for c in stored:
        for rel in (c["output"]["path"], c["preview"].get("contact_sheet_path")):
            if rel:
                path = ledger.root / rel
                path.parent.mkdir(parents=True, exist_ok=True)
                if not path.exists():
                    path.write_bytes(b"content of " + rel.encode())
    return ledger


class DirectoryNames(unittest.TestCase):
    def test_slug_is_ascii_lowercase_and_bounded(self):
        name = delivery.beat_dir_name(1, "opening", "Apresentação na GTC — palco, luzes & público")
        self.assertTrue(name.startswith("01-opening-"))
        self.assertLessEqual(len(name), 60)
        self.assertRegex(name, r"^[a-z0-9-]+$")
        # Same target, same name: the folder does not move between two runs.
        self.assertEqual(
            name,
            delivery.beat_dir_name(1, "opening", "Apresentação na GTC — palco, luzes & público"),
        )

    def test_path_separators_and_parent_refs_are_refused(self):
        for bad in ("../escape", "..", "a/b", "a\\b"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                delivery.beat_dir_name(1, bad, "target")
        with self.assertRaises(ValueError):
            delivery.beat_dir_name(1, "beat", "../escape")

    def test_the_number_of_the_folder_goes_past_99(self):
        self.assertEqual("99-c099-desk", delivery.beat_dir_name(99, "c099", "desk"))
        self.assertEqual("100-c100-desk", delivery.beat_dir_name(100, "c100", "desk"))
        self.assertEqual("999-c999-desk", delivery.beat_dir_name(999, "c999", "desk"))


class Build(unittest.TestCase):
    def test_a_project_with_100_beats_is_delivered_and_beat_100_is_swept_when_it_leaves(self):
        with tempfile.TemporaryDirectory() as tmp:
            shots = [f"c{number:02d}" for number in range(1, 101)]
            project(tmp, [fetched(shot, "Desk", shot=shot, clip=f"clips/{shot}.mp4", sheet=None) for shot in shots])
            report = delivery.build_delivery(tmp)
            self.assertEqual(shots, [item["beat"] for item in report["items"]])
            last = Path(tmp) / "entrega" / "100-c100-desk"
            self.assertEqual(["100-c100-desk.mp4", "ORIGEM.md"], sorted(path.name for path in last.iterdir()))
            self.assertEqual([], delivery.build_delivery(tmp)["removed"])
            ledger = Ledger(tmp)
            ledger.data["items"][-1]["output"]["path"] = None
            ledger.save("fixture")
            removed = delivery.build_delivery(tmp)["removed"]
            self.assertIn("100-c100-desk", removed)
            self.assertFalse(last.exists())
            self.assertTrue((Path(tmp) / "entrega" / "99-c99-desk" / "99-c99-desk.mp4").is_file())

    def test_creates_one_folder_per_beat_with_media_sheet_and_origin(self):
        with tempfile.TemporaryDirectory() as tmp:
            project(
                tmp,
                [
                    fetched("a", "Stage", shot="opening", clip="clips/a.mp4", sheet="previews/a.jpg"),
                    fetched("b", "No beat", clip="clips/b.mp4", sheet="previews/b.jpg"),
                ],
            )
            report = delivery.build_delivery(tmp)
            root = Path(tmp) / "entrega"
            self.assertTrue((root / "README.md").is_file())
            folders = sorted(p.name for p in root.iterdir() if p.is_dir())
            self.assertEqual(2, len(folders))
            self.assertIn(delivery.NO_BEAT, folders)
            beat_dir = next(p for p in root.iterdir() if p.is_dir() and p.name != delivery.NO_BEAT)
            self.assertTrue((beat_dir / (beat_dir.name + ".mp4")).exists())
            self.assertTrue((beat_dir / "contact-sheet.jpg").exists())
            origin = (beat_dir / "ORIGEM.md").read_text(encoding="utf-8")
            self.assertIn("type: delivery-origin", origin)
            self.assertIn("https://example.org/a", origin)
            self.assertIn(hashlib.sha256(b"content of clips/a.mp4").hexdigest(), origin)
            readme = (root / "README.md").read_text(encoding="utf-8")
            self.assertIn("Stage", readme)
            self.assertIn("| Beat |", readme)
            # The manifest keeps where the file ended up and how it was linked.
            fresh = Ledger(tmp, recover=False).data["items"]
            for c in fresh:
                self.assertIn(c["delivery"]["method"], ("hardlink", "symlink", "copy"))
                self.assertTrue(c["delivery"]["path"].startswith("entrega/"))
            self.assertEqual(2, len(report["items"]))

    def test_the_text_of_the_brief_has_no_effect_in_the_index(self):
        text = "[x](https://bad.example) <script>alert(1)</script> | ![i](https://bad.example/a.png)"
        with tempfile.TemporaryDirectory() as tmp:
            project(tmp, [fetched("a", "Stage", shot="opening")])
            beat = {"id": "opening", "narration": text, "target": text}
            with patch.object(delivery_plan, "brief_beats", return_value=[beat]):
                delivery.build_delivery(tmp)
            index = (Path(tmp) / "entrega/README.md").read_text(encoding="utf-8")
        line = next(line for line in index.splitlines() if "bad.example" in line)
        self.assertNotRegex(line, r"(?<!\\)[<\[]")
        self.assertIn("| opening | ", line)
        self.assertIn(".mp4 | verified | permitted | ".rstrip(), line)

    def test_running_twice_changes_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            project(tmp, [fetched("a", "Stage", shot="opening")])
            first = delivery.build_delivery(tmp)
            before = {
                str(p.relative_to(tmp)): (p.read_bytes() if p.is_file() else None)
                for p in sorted((Path(tmp) / "entrega").rglob("*"))
            }
            second = delivery.build_delivery(tmp)
            after = {
                str(p.relative_to(tmp)): (p.read_bytes() if p.is_file() else None)
                for p in sorted((Path(tmp) / "entrega").rglob("*"))
            }
            self.assertEqual(before, after)
            self.assertEqual([i["path"] for i in first["items"]], [i["path"] for i in second["items"]])
            self.assertEqual([], second["removed"])

    def test_orphan_links_are_removed_when_the_beat_changes(self):
        with tempfile.TemporaryDirectory() as tmp:
            ledger = project(tmp, [fetched("a", "Stage", shot="opening")])
            delivery.build_delivery(tmp)
            old = sorted(p.name for p in (Path(tmp) / "entrega").iterdir() if p.is_dir())
            ledger.data["items"][0]["shot"] = "closing"
            ledger.save_many("fixture", ledger.data["items"])
            report = delivery.build_delivery(tmp)
            new = sorted(p.name for p in (Path(tmp) / "entrega").iterdir() if p.is_dir())
            self.assertNotEqual(old, new)
            self.assertTrue(report["removed"])
            for name in old:
                self.assertFalse((Path(tmp) / "entrega" / name).exists())

    def test_copy_is_the_last_resort_when_the_system_refuses_to_link(self):
        with tempfile.TemporaryDirectory() as tmp:
            project(tmp, [fetched("a", "Stage", shot="opening")])

            def refuse(*args, **kwargs):
                raise OSError("no privilege to link")

            original = (os.link, os.symlink)
            os.link, os.symlink = refuse, refuse
            try:
                report = delivery.build_delivery(tmp)
            finally:
                os.link, os.symlink = original
            self.assertEqual(["copy"], [i["method"] for i in report["items"]])
            media = Path(tmp) / report["items"][0]["path"]
            self.assertTrue(media.is_file() and not media.is_symlink())

    def test_dry_run_writes_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            project(tmp, [fetched("a", "Stage", shot="opening")])
            report = delivery.build_delivery(tmp, dry_run=True)
            self.assertTrue(report["dry_run"])
            self.assertEqual(1, len(report["items"]))
            self.assertFalse((Path(tmp) / "entrega").exists())
            self.assertNotIn("delivery", Ledger(tmp, recover=False).data["items"][0])

    def test_dry_run_leaves_the_manifest_byte_identical(self):
        # The dry run takes the same path as `deliver`, `sync_formats` included:
        # none of its steps may rewrite the manifest.

        with tempfile.TemporaryDirectory() as tmp:
            project(tmp, [fetched("a", "Stage", shot="opening")])
            Path(tmp, "RULES.md").write_text((ROOT / "docs" / "RULES.md").read_text(encoding="utf-8"), encoding="utf-8")
            manifest = Path(tmp) / "brolls" / "manifest.json"
            before = manifest.read_bytes()
            args = types.SimpleNamespace(
                command="deliver",
                project=tmp,
                env_file=None,
                dry_run=True,
                confirm_format_change=False,
            )
            report = audited(args, execute)
            self.assertEqual(before, manifest.read_bytes())
            self.assertFalse((Path(tmp) / "entrega").exists())
            self.assertEqual(["planned"], [i["method"] for i in report["items"]])

    def test_dry_run_reports_the_conflict_the_real_run_raises(self):
        """The dry run sees the edited file that the real run refuses."""
        with tempfile.TemporaryDirectory() as tmp:
            project(tmp, [fetched("a", "Stage", shot="opening")])
            first = delivery.build_delivery(tmp)
            media = Path(tmp) / first["items"][0]["path"]
            media.chmod(0o644)
            media.unlink()
            media.write_bytes(b"edit by the person")
            snapshot = {
                str(p.relative_to(tmp)): (p.read_bytes() if p.is_file() else None) for p in sorted(Path(tmp).rglob("*"))
            }
            dry = delivery.build_delivery(tmp, dry_run=True)
            after_dry = {
                str(p.relative_to(tmp)): (p.read_bytes() if p.is_file() else None) for p in sorted(Path(tmp).rglob("*"))
            }
            self.assertEqual(snapshot, after_dry)
            with self.assertRaises(ValueError) as caught:
                delivery.build_delivery(tmp)
            self.assertEqual([str(caught.exception)], dry.get("conflicts"))
            self.assertEqual(b"edit by the person", media.read_bytes())

    def test_delivered_media_is_read_only_because_the_inode_is_shared(self):
        with tempfile.TemporaryDirectory() as tmp:
            project(tmp, [fetched("a", "Stage", shot="opening")])
            report = delivery.build_delivery(tmp)
            self.assertEqual("hardlink", report["items"][0]["method"])
            media = Path(tmp) / report["items"][0]["path"]
            self.assertFalse(media.stat().st_mode & stat.S_IWUSR)
            index = (Path(tmp) / "entrega" / "README.md").read_text(encoding="utf-8")
            self.assertIn("editing the original", index)
            origin = next((Path(tmp) / "entrega").rglob("ORIGEM.md")).read_text(encoding="utf-8")
            self.assertIn("editing the original", origin)

    def test_copies_are_forced_by_env_for_people_who_edit_in_place(self):
        with tempfile.TemporaryDirectory() as tmp:
            project(tmp, [fetched("a", "Stage", shot="opening")])
            os.environ["GB_DELIVERY_COPY"] = "1"
            try:
                report = delivery.build_delivery(tmp)
            finally:
                del os.environ["GB_DELIVERY_COPY"]
            self.assertEqual(["copy"], [i["method"] for i in report["items"]])
            media = Path(tmp) / report["items"][0]["path"]
            source = Path(tmp) / "brolls" / "clips" / "x.mp4"
            self.assertFalse(os.path.samestat(media.stat(), source.stat()))
            # The promise of the variable is exactly that you can edit inside `entrega/`.
            self.assertTrue(media.stat().st_mode & stat.S_IWUSR)
            media.write_bytes(b"edited right here")
            origin = next((Path(tmp) / "entrega").rglob("ORIGEM.md")).read_text(encoding="utf-8")
            self.assertIn("independent copy", origin)
            self.assertNotIn("editing the original", origin)
            index = (Path(tmp) / "entrega" / "README.md").read_text(encoding="utf-8")
            self.assertIn("independent copy", index)

    def test_forced_copy_replaces_a_hardlink_with_a_writable_copy(self):
        """`GB_DELIVERY_COPY=1` after a hardlink delivery becomes a real copy."""
        with tempfile.TemporaryDirectory() as tmp:
            project(tmp, [fetched("a", "Stage", shot="opening")])
            first = delivery.build_delivery(tmp)
            self.assertEqual(["hardlink"], [i["method"] for i in first["items"]])
            media = Path(tmp) / first["items"][0]["path"]
            source = Path(tmp) / "brolls" / "clips" / "x.mp4"
            original = source.read_bytes()
            with patch.dict(os.environ, {"GB_DELIVERY_COPY": "1"}):
                report = delivery.build_delivery(tmp)
            self.assertEqual(["copy"], [i["method"] for i in report["items"]])
            self.assertEqual(1, media.stat().st_nlink)
            self.assertFalse(os.path.samestat(media.stat(), source.stat()))
            # The copy is editable from the start, even when it comes from a clip frozen by the hardlink.
            self.assertTrue(media.stat().st_mode & stat.S_IWUSR)
            origin = (media.parent / "ORIGEM.md").read_text(encoding="utf-8")
            self.assertIn("independent copy", origin)
            self.assertNotIn("editing the original", origin)
            # The canonical clip is still there, with the same bytes.
            self.assertEqual(original, source.read_bytes())
            media.write_bytes(b"edited the copy")
            self.assertEqual(original, source.read_bytes())

    def test_forced_copy_keeps_the_clip_frozen_when_unlinking_needs_the_write_bit(self):
        """On Windows, deleting the read-only name in `entrega/` does not unfreeze the clip.

        On Windows, moving the `.part` over a read-only name is refused, and so is the `unlink` of that
        name: `thaw_unlink` gives the write bit back to the inode, which is the same one as the clip in
        `brolls/`. The mode of the clip goes back to what it was.
        """
        with tempfile.TemporaryDirectory() as tmp:
            project(tmp, [fetched("a", "Stage", shot="opening")])
            first = delivery.build_delivery(tmp)
            # The same path that `build_delivery` builds (resolved root: /var → /private/var on macOS).
            media = Path(tmp).resolve() / first["items"][0]["path"]
            source = Path(tmp) / "brolls" / "clips" / "x.mp4"
            frozen = stat.S_IMODE(source.stat().st_mode)
            self.assertFalse(frozen & 0o222)
            real_unlink = Path.unlink
            real_replace = Path.replace
            refused = []

            def windows_unlink(path, missing_ok=False):
                # The first `unlink` of the read-only name fails, as on Windows.
                if path == media and not refused and not path.stat().st_mode & stat.S_IWUSR:
                    refused.append(path)
                    raise PermissionError(13, "Access is denied", str(path))
                return real_unlink(path, missing_ok=missing_ok)

            def windows_replace(path, target):
                # `MoveFileEx` refuses to replace a read-only destination.
                if Path(target) == media and media.exists() and not media.stat().st_mode & stat.S_IWUSR:
                    raise PermissionError(13, "Access is denied", str(target))
                return real_replace(path, target)

            with (
                patch.dict(os.environ, {"GB_DELIVERY_COPY": "1"}),
                patch.object(Path, "unlink", windows_unlink),
                patch.object(Path, "replace", windows_replace),
            ):
                report = delivery.build_delivery(tmp)
            self.assertEqual([media], refused)
            self.assertEqual(["copy"], [i["method"] for i in report["items"]])
            self.assertEqual(frozen, stat.S_IMODE(source.stat().st_mode))
            self.assertTrue(media.stat().st_mode & stat.S_IWUSR)

    @needs_symlink
    def test_forced_copy_replaces_a_symlink_with_a_writable_copy(self):
        """The symlink to the clip is also the original; with a forced copy it goes away."""
        with tempfile.TemporaryDirectory() as tmp:
            project(tmp, [fetched("a", "Stage", shot="opening")])
            with patch.object(os, "link", side_effect=OSError("another volume")):
                first = delivery.build_delivery(tmp)
            if first["items"][0]["method"] != "symlink":
                self.skipTest("symlinks are not available in this environment")
            media = Path(tmp) / first["items"][0]["path"]
            with patch.dict(os.environ, {"GB_DELIVERY_COPY": "1"}):
                report = delivery.build_delivery(tmp)
            self.assertEqual(["copy"], [i["method"] for i in report["items"]])
            self.assertFalse(media.is_symlink())
            self.assertTrue(media.stat().st_mode & stat.S_IWUSR)

    def test_a_forced_copy_that_cannot_be_written_keeps_the_hardlink(self):
        """Full disk or Ctrl+C in the middle of the forced copy: the hardlink that worked is still there.

        The copy is written to a `.part` and only takes the name when it is whole; before that, nothing is
        removed. A full disk is a conflict of the item (the rest of the delivery goes on), and the delivery
        record still points to a file that exists.
        """
        for failure in (OSError(errno.ENOSPC, "No space left on device"), KeyboardInterrupt()):
            with self.subTest(failure=type(failure).__name__), tempfile.TemporaryDirectory() as tmp:
                project(tmp, [fetched("a", "Stage", shot="opening")])
                first = delivery.build_delivery(tmp)
                media = Path(tmp) / first["items"][0]["path"]
                source = Path(tmp) / "brolls" / "clips" / "x.mp4"
                frozen = stat.S_IMODE(source.stat().st_mode)
                expected = ValueError if isinstance(failure, OSError) else KeyboardInterrupt
                with (
                    patch.dict(os.environ, {"GB_DELIVERY_COPY": "1"}),
                    patch.object(shutil, "copy2", side_effect=failure),
                    self.assertRaises(expected) as caught,
                ):
                    delivery.build_delivery(tmp)
                self.assertTrue(media.samefile(source))
                self.assertEqual(frozen, stat.S_IMODE(source.stat().st_mode))
                self.assertEqual([], list(media.parent.glob("*.part")))
                stored = Ledger(tmp, recover=False).data["items"][0]["delivery"]
                self.assertTrue((Path(tmp) / stored["path"]).samefile(source))
                if expected is ValueError:
                    self.assertIn(media.name, str(caught.exception))
                    index = (Path(tmp) / "entrega" / "README.md").read_text(encoding="utf-8")
                    self.assertIn(media.name, index.split("## Conflicts", 1)[1])

    def test_forced_copy_makes_a_read_only_copy_from_an_older_run_editable(self):
        """The 0444 copy that the old version left (same bytes) becomes editable again."""
        with tempfile.TemporaryDirectory() as tmp:
            project(tmp, [fetched("a", "Stage", shot="opening")])
            plan = delivery.build_delivery(tmp, dry_run=True)
            media = Path(tmp) / plan["items"][0]["path"]
            source = Path(tmp) / "brolls" / "clips" / "x.mp4"
            media.parent.mkdir(parents=True)
            shutil.copy2(source, media)
            media.chmod(0o444)
            with patch.dict(os.environ, {"GB_DELIVERY_COPY": "1"}):
                report = delivery.build_delivery(tmp)
            self.assertEqual(["copy"], [i["method"] for i in report["items"]])
            self.assertTrue(media.stat().st_mode & stat.S_IWUSR)

    def test_a_same_bytes_hardlink_of_another_clip_stays_frozen(self):
        """Same bytes, but another name of a frozen clip: a write bit there would unfreeze `brolls/`."""
        with tempfile.TemporaryDirectory() as tmp:
            project(tmp, [fetched("a", "Stage", shot="opening")])
            plan = delivery.build_delivery(tmp, dry_run=True)
            media = Path(tmp) / plan["items"][0]["path"]
            twin = Path(tmp) / "brolls" / "clips" / "x-r0.mp4"
            shutil.copy2(Path(tmp) / "brolls" / "clips" / "x.mp4", twin)
            twin.chmod(0o444)
            media.parent.mkdir(parents=True)
            os.link(twin, media)
            with patch.dict(os.environ, {"GB_DELIVERY_COPY": "1"}):
                report = delivery.build_delivery(tmp)
            self.assertEqual(["copy"], [i["method"] for i in report["items"]])
            self.assertEqual(0o444, stat.S_IMODE(twin.stat().st_mode))

    def test_the_index_points_at_what_comes_after_the_delivery(self):

        with tempfile.TemporaryDirectory() as tmp:
            project(tmp, [fetched("a", "Stage", shot="opening")])
            Path(tmp, "RULES.md").write_text((ROOT / "docs" / "RULES.md").read_text(encoding="utf-8"), encoding="utf-8")
            with_brief(tmp)
            args = types.SimpleNamespace(
                command="deliver",
                project=tmp,
                env_file=None,
                dry_run=False,
                confirm_format_change=False,
            )
            audited(args, execute)
            index = (Path(tmp) / "entrega" / "README.md").read_text(encoding="utf-8")
            # With a valid brief and everything checked, the step before the delivery would be
            # `deliver` itself: the index has to describe the state AFTER it.
            self.assertNotIn("organize the checked clips", index)
            self.assertIn("All done", index)

    def test_the_summary_of_a_dry_run_does_not_say_that_a_link_was_removed(self):
        with tempfile.TemporaryDirectory() as tmp:
            ledger = project(tmp, [fetched("a", "Stage", shot="opening")])
            Path(tmp, "RULES.md").write_text((ROOT / "docs" / "RULES.md").read_text(encoding="utf-8"), encoding="utf-8")
            delivery.build_delivery(tmp)
            ledger.data["items"][0]["shot"] = "closing"
            ledger.save_many("fixture", ledger.data["items"])
            args = types.SimpleNamespace(command="deliver", project=tmp, env_file=None, confirm_format_change=False)
            lines = {}
            for dry_run in (True, False):
                args.dry_run = dry_run
                report = audited(args, execute)
                self.assertTrue(report["removed"])
                lines[dry_run] = report["summary"]["line"]
            self.assertRegex(lines[True], r" Would remove \d+ orphan links?\.")
            self.assertNotIn("removed", lines[True])
            self.assertRegex(lines[False], r" \d+ orphan links? removed\.")

    def test_the_index_never_points_at_a_candidate_the_human_never_saw(self):
        """Regression: a new README told the person to inspect a discarded candidate."""

        with tempfile.TemporaryDirectory() as tmp:
            leftover = candidate("youtube", "discarded", "Livestream 24/7")
            leftover["source_url"] = "https://www.youtube.com/watch?v=discardedXYZ"
            project(tmp, [fetched("a", "Stage", shot="opening"), leftover])
            Path(tmp, "RULES.md").write_text((ROOT / "docs" / "RULES.md").read_text(encoding="utf-8"), encoding="utf-8")
            with_brief(tmp)
            args = types.SimpleNamespace(
                command="deliver",
                project=tmp,
                env_file=None,
                dry_run=False,
                confirm_format_change=False,
            )
            audited(args, execute)
            index = (Path(tmp) / "entrega" / "README.md").read_text(encoding="utf-8")
            self.assertIn("All done", index)
            # The discarded candidate becomes a side note that names the way out (`reject`), never the next step.
            self.assertIn("1 candidate was left without a decision", index)
            self.assertIn("reject", index)
            self.assertNotIn("Before I generate a preview", index)
            self.assertNotIn("inspect --project", index)

    def test_the_index_asks_for_the_pending_decision_instead_of_saying_it_is_done(self):
        """Delivering what was approved does not close the flow while a preview has no decision."""

        with tempfile.TemporaryDirectory() as tmp:
            waiting = candidate("local", "waiting", "Preview waiting for a decision")
            set_segment(waiting, 0, 2)
            waiting["preview"]["contact_sheet_path"] = "previews/waiting.jpg"
            waiting["state"] = "awaiting_approval"
            project(tmp, [fetched("a", "Stage", shot="opening"), waiting])
            Path(tmp, "RULES.md").write_text((ROOT / "docs" / "RULES.md").read_text(encoding="utf-8"), encoding="utf-8")
            with_brief(tmp)
            args = types.SimpleNamespace(
                command="deliver",
                project=tmp,
                env_file=None,
                dry_run=False,
                confirm_format_change=False,
            )
            audited(args, execute)
            index = (Path(tmp) / "entrega" / "README.md").read_text(encoding="utf-8")
            self.assertNotIn("All done", index)
            # The "Next step" section says what is ready and what is still pending.
            self.assertIn(
                "The delivery is ready (1 clip). The project has 1 preview without a decision: decide or reject.",
                index,
            )
            # Whoever reads this file is in the folder, not in the conversation: promising here that the
            # agent "will start the Storyboard" is a promise the README cannot keep.
            self.assertNotIn("I will start the Storyboard", index)
            self.assertNotIn("Now it is your turn", index)

    def test_a_stray_note_inside_a_beat_folder_is_preserved(self):
        with tempfile.TemporaryDirectory() as tmp:
            project(tmp, [fetched("a", "Stage", shot="opening")])
            report = delivery.build_delivery(tmp)
            folder = Path(tmp) / report["items"][0]["path"]
            note = folder.parent / "my-notes.txt"
            note.write_text("remember to cut at 3 s", encoding="utf-8")
            again = delivery.build_delivery(tmp)
            self.assertTrue(note.is_file())
            self.assertIn(f"{folder.parent.name}/{note.name}", again["kept"])
            self.assertEqual("remember to cut at 3 s", note.read_text(encoding="utf-8"))

    def test_one_edited_file_does_not_abort_the_rest_of_the_batch(self):
        with tempfile.TemporaryDirectory() as tmp:
            project(
                tmp,
                [
                    fetched("a", "Stage", shot="opening", clip="clips/a.mp4", sheet="previews/a.jpg"),
                    fetched("b", "Audience", shot="closing", clip="clips/b.mp4", sheet="previews/b.jpg"),
                ],
            )
            # The dry run says where each file would land; a conflict is planted before the
            # first delivery, so that the item never had a valid record.
            plan = delivery.build_delivery(tmp, dry_run=True)
            first = Path(tmp) / plan["items"][0]["path"]
            second = Path(tmp) / plan["items"][1]["path"]
            first.parent.mkdir(parents=True, exist_ok=True)
            first.write_bytes(b"cut the person changed by hand")
            with self.assertRaises(ValueError) as caught:
                delivery.build_delivery(tmp)
            self.assertIn(first.name, str(caught.exception))
            # The healthy item was materialized even with the conflict of the other one.
            self.assertTrue(second.exists())
            self.assertEqual(b"cut the person changed by hand", first.read_bytes())
            # The item in conflict does not count as delivered and leaves the table, so that
            # `status` keeps asking for `deliver` instead of saying that it is finished.
            stored = Ledger(tmp, recover=False).data["items"]
            delivered = [c["id"] for c in stored if (c.get("delivery") or {}).get("path")]
            conflicted = next(c for c in stored if c["output"]["path"] == "clips/a.mp4")
            self.assertNotIn(conflicted["id"], delivered)
            index = (Path(tmp) / "entrega" / "README.md").read_text(encoding="utf-8")
            self.assertIn("## Conflicts", index)
            self.assertIn(first.name, index.split("## Conflicts", 1)[1])
            self.assertNotIn(first.name, index.split("## Conflicts", 1)[0])

    def test_a_file_the_person_edited_is_never_overwritten(self):
        with tempfile.TemporaryDirectory() as tmp:
            project(tmp, [fetched("a", "Stage", shot="opening")])
            report = delivery.build_delivery(tmp)
            media = Path(tmp) / report["items"][0]["path"]
            media.chmod(0o644)
            media.unlink()
            media.write_bytes(b"cut the person changed by hand")
            with self.assertRaises(ValueError) as caught:
                delivery.build_delivery(tmp)
            self.assertIn(media.name, str(caught.exception))
            self.assertEqual(b"cut the person changed by hand", media.read_bytes())


def _json_block(path):
    raw = Path(path).read_text(encoding="utf-8")
    block = re.findall(r"```json\s*\n(.*?)\n```", raw, re.DOTALL)[0]
    return raw, block, json.loads(block)


class BriefOrder(unittest.TestCase):
    """The order and the names in `entrega/` come from the BRIEF.md validated with the RULES.md."""

    def test_delivery_follows_the_brief_with_user_declaration_rules(self):
        raw, block, data = _json_block(ROOT / "docs" / "BRIEF.md")
        first = {**data["beats"][0], "id": "opening", "target": "Bridge at dawn"}
        last = {**first, "id": "closing", "target": "Statue seen from the sea"}
        data["beats"] = [first, last]
        data["rights"]["posture"] = "user_declaration"
        rules_raw, rules_block, rules = _json_block(ROOT / "docs" / "RULES.md")
        rules["copyright"].update(
            mode="user_declaration", responsible_person="reviewer team", declaration="I am responsible for the rights."
        )
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "BRIEF.md").write_text(
                raw.replace(block, json.dumps(data, ensure_ascii=False, indent=2), 1), encoding="utf-8"
            )
            Path(tmp, "RULES.md").write_text(
                rules_raw.replace(rules_block, json.dumps(rules, ensure_ascii=False, indent=2), 1), encoding="utf-8"
            )
            # The manifest order is the reverse of the brief order.
            project(
                tmp,
                [
                    fetched("b", "Title of video B", shot="closing", clip="clips/b.mp4", sheet="previews/b.jpg"),
                    fetched("a", "Title of video A", shot="opening", clip="clips/a.mp4", sheet="previews/a.jpg"),
                ],
            )
            report = delivery.build_delivery(tmp)
            self.assertEqual(["opening", "closing"], [i["beat"] for i in report["items"]])
            self.assertEqual(
                ["entrega/01-opening-bridge-at-dawn", "entrega/02-closing-statue-seen-from-the-sea"],
                [i["path"].rsplit("/", 1)[0] for i in report["items"]],
            )

    def test_broken_brief_refuses_and_keeps_entrega(self):
        with tempfile.TemporaryDirectory() as tmp:
            with_brief(tmp)
            project(tmp, [fetched("a", "Main stage of the event", shot="opening")])
            delivery.build_delivery(tmp)
            entrega = Path(tmp) / "entrega"
            before = sorted(p.relative_to(entrega).as_posix() for p in entrega.rglob("*"))
            brief = Path(tmp, "BRIEF.md")
            brief.write_text(
                brief.read_text(encoding="utf-8").replace('"version": 1,', '"version": 1,,', 1), encoding="utf-8"
            )
            for dry_run in (True, False):
                with self.subTest(dry_run=dry_run):
                    with self.assertRaises(ValueError) as caught:
                        delivery.build_delivery(tmp, dry_run=dry_run)
                    self.assertIn("BRIEF.md", str(caught.exception))
                    self.assertIn("entrega/", str(caught.exception))
                    # Nothing was renamed or swept: the previous delivery stays as it was.
                    self.assertEqual(before, sorted(p.relative_to(entrega).as_posix() for p in entrega.rglob("*")))

    def test_guide_states_that_a_broken_brief_keeps_entrega(self):
        guide = " ".join((ROOT / "docs" / "GUIDE.md").read_text(encoding="utf-8").split())
        self.assertIn("With an invalid `BRIEF.md`, `deliver` refuses before it touches `entrega/`", guide)

    def test_without_a_brief_the_manifest_order_still_applies(self):
        with tempfile.TemporaryDirectory() as tmp:
            project(
                tmp,
                [
                    fetched("b", "Audience", shot="closing", clip="clips/b.mp4", sheet=None),
                    fetched("a", "Stage", shot="opening", clip="clips/a.mp4", sheet=None),
                ],
            )
            report = delivery.build_delivery(tmp)
            self.assertEqual(["closing", "opening"], [i["beat"] for i in report["items"]])


class FrozenFiles(unittest.TestCase):
    """What `deliver` freezes must still be deletable, on Windows too."""

    def test_thaw_unlink_removes_a_read_only_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "frozen.mp4"
            path.write_bytes(b"bytes")
            delivery_files._freeze(path, "hardlink")
            self.assertFalse(os.access(path, os.W_OK))
            delivery_sweep.thaw_unlink(path)
            self.assertFalse(path.exists())

    def test_thaw_unlink_gives_the_write_bit_back_when_unlink_is_refused(self):
        """Simulates Windows: the read-only attribute blocks the first `unlink`."""
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "frozen.mp4"
            path.write_bytes(b"bytes")
            delivery_files._freeze(path, "hardlink")
            real = Path.unlink
            refused = []

            def windowsish(self, *args, **kwargs):
                if not refused and not os.access(self, os.W_OK):
                    refused.append(str(self))
                    raise PermissionError(13, "read-only file")
                return real(self, *args, **kwargs)

            Path.unlink = windowsish
            try:
                delivery_sweep.thaw_unlink(path)
            finally:
                Path.unlink = real
            self.assertEqual([str(path)], refused)
            self.assertFalse(path.exists())

    def test_thaw_unlink_is_used_when_a_frozen_link_becomes_an_orphan(self):
        """Renaming the beat deletes the old link even when it is read-only."""
        with tempfile.TemporaryDirectory() as tmp:
            ledger = project(tmp, [fetched("a", "Stage", shot="opening")])
            delivery.build_delivery(tmp)
            old = sorted(p.name for p in (Path(tmp) / "entrega").iterdir() if p.is_dir())
            frozen = list((Path(tmp) / "entrega").rglob("*.mp4"))
            self.assertTrue(frozen and not os.access(frozen[0], os.W_OK))
            ledger.data["items"][0]["shot"] = "closing"
            ledger.save_many("fixture", ledger.data["items"])
            delivery.build_delivery(tmp)
            for name in old:
                self.assertFalse((Path(tmp) / "entrega" / name).exists())


class OriginAuthor(unittest.TestCase):
    def test_channel_is_the_credit_when_the_provider_gave_no_creator_name(self):
        c = fetched("a", "Stage", shot="opening")
        c["creator"]["name"] = None
        c["channel"] = "Example Channel"
        self.assertIn("- Creator: Example Channel", delivery.render_origin(c, "a.mp4"))

    def test_creator_name_still_wins_over_the_channel(self):
        c = fetched("a", "Stage", shot="opening")
        c["channel"] = "Example Channel"
        self.assertIn("- Creator: creator", delivery.render_origin(c, "a.mp4"))

    def test_without_any_credit_the_line_stays_explicit(self):
        c = fetched("a", "Stage", shot="opening")
        c["creator"]["name"] = None
        self.assertIn("- Creator: not provided", delivery.render_origin(c, "a.mp4"))


class VerifyHook(unittest.TestCase):
    def test_delivery_failure_only_warns_and_verify_still_succeeds(self):

        with tempfile.TemporaryDirectory() as tmp:
            project(tmp, [fetched("a", "Stage", shot="opening", clip=None)])
            Path(tmp, "RULES.md").write_text((ROOT / "docs" / "RULES.md").read_text(encoding="utf-8"), encoding="utf-8")
            original = module.build_delivery

            def boom(*args, **kwargs):
                raise OSError("disk full")

            module.build_delivery = boom
            try:
                args = types.SimpleNamespace(
                    command="verify",
                    project=tmp,
                    env_file=None,
                    confirm_format_change=False,
                )
                result = audited(args, execute)
            finally:
                module.build_delivery = original
            self.assertEqual(0, result["count"])
            self.assertIn("DELIVERY_LINK_FAILED", [w["code"] for w in result.get("warnings", [])])


class MixedDeliveryIndex(unittest.TestCase):
    """Part link, part copy: no global warning is true for both."""

    ROWS: ClassVar[list] = [
        {
            "beat": "opening",
            "narration": "Line 1",
            "target": "Stage",
            "file": "01/a.mp4",
            "state": "verified",
            "rights": "permitted",
            "method": "hardlink",
        },
        {
            "beat": "middle",
            "narration": "Line 2",
            "target": "Audience",
            "file": "02/b.mp4",
            "state": "verified",
            "rights": "permitted",
            "method": "copy",
        },
    ]

    def test_the_column_answers_per_row_instead_of_one_global_warning(self):
        index = delivery.render_index(self.ROWS, "nothing pending")
        self.assertIn("| Beat | Narration | Target | File | State | Rights | Editing |", index)
        self.assertIn("| 01/a.mp4 | verified | permitted | shared original |", index)
        self.assertIn("| 02/b.mp4 | verified | permitted | editable |", index)
        self.assertIn("**This delivery has both cases.**", index)
        # The global warnings would be false for half of the files.
        self.assertNotIn("**Editing here is editing the original.**", index)
        self.assertNotIn("**This is an independent copy**", index)

    def test_a_uniform_delivery_keeps_the_single_warning_and_no_column(self):
        links = delivery.render_index([self.ROWS[0]], "x")
        self.assertIn("**Editing here is editing the original.**", links)
        self.assertNotIn("Editing |", links)
        self.assertNotIn("shared original", links)
        copies = delivery.render_index([self.ROWS[1]], "x", copies=True)
        self.assertIn("**This is an independent copy**", copies)
        self.assertNotIn("Editing |", copies)

    def test_a_real_mixed_delivery_produces_the_column(self):

        real = delivery.link_or_copy
        calls = {"n": 0}

        def alternating(src, dest, read_only=False):
            # The first file becomes a link, the second falls back to a copy. The real case is
            # the system refusing the link of a single file (another volume, for example).
            calls["n"] += 1
            if calls["n"] == 2:  # noqa: PLR2004 - second file of the pair (see the comment above)
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, dest)
                return "copy"
            return real(src, dest, read_only=read_only)

        with tempfile.TemporaryDirectory() as tmp:
            project(
                tmp,
                [
                    fetched("a", "Stage", shot="opening", clip="clips/a.mp4", sheet=None),
                    fetched("b", "Audience", shot="middle", clip="clips/b.mp4", sheet=None),
                ],
            )
            with patch.object(delivery, "link_or_copy", alternating):
                report = delivery.build_delivery(tmp)
            self.assertEqual({"hardlink", "copy"}, {i["method"] for i in report["items"]})
            index = Path(report["readme"]).read_text(encoding="utf-8")
            self.assertIn("| Editing |", index)
            self.assertIn("shared original", index)
            self.assertIn("editable", index)
            self.assertIn("**This delivery has both cases.**", index)


class EmptyDeliveryIndex(unittest.TestCase):
    """Project with no clip yet: the README table must still be a table."""

    def cells(self, line):
        return [cell.strip() for cell in line.strip().strip("|").split("|")]

    def test_the_empty_row_has_exactly_one_cell_per_header(self):
        index = delivery.render_index([], "nothing pending")
        table = [line for line in index.splitlines() if line.startswith("|")]
        header, divider, row = table
        self.assertEqual(len(self.cells(header)), len(self.cells(row)))
        self.assertEqual(len(self.cells(header)), len(self.cells(divider)))
        # The message goes in the file column, and the others stay blank.
        self.assertEqual(["—", "—", "—", "no clip delivered yet", "—", "—"], self.cells(row))

    def test_a_real_empty_project_writes_the_same_table(self):
        with tempfile.TemporaryDirectory() as tmp:
            project(tmp, [])
            report = delivery.build_delivery(tmp)
            self.assertEqual([], report["rows"])
            table = [
                line for line in Path(report["readme"]).read_text(encoding="utf-8").splitlines() if line.startswith("|")
            ]
            self.assertEqual(3, len(table))
            self.assertEqual({6}, {len(self.cells(line)) for line in table})


if __name__ == "__main__":
    unittest.main()
