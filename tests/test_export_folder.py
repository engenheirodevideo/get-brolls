"""Numbered export folders: never deletes or mixes, `LATEST`, staging, sweep and race."""

import errno
import json
import os
import shutil
import stat
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import _isolation  # noqa: F401  (import effect: sets GB_HOME)  # pylint: disable=unused-import
from _paths import ROOT  # noqa: F401  (import effect: puts scripts/ on sys.path)  # pylint: disable=unused-import
from _posix import open_follows_links
from _symlink import needs_symlink

from getbrolls import export_folder, export_place
from getbrolls.runtime import force_rmtree

BASE = {
    "export_version": 1, "exporter": "exporter_example", "plugin": "exporter_example", "plugin_version": "0.1.0",
    "getbrolls_version": "2.5.0", "created": "2026-09-25T18:00:00Z",
}  # fmt: skip
FILES = {
    "index.html": "<html></html>\n",
    "compositions/scene-c01.html": "<template></template>\n",
    "EXPORT.md": "# ok\n",
}


def tree(root):
    """{relative path: bytes} of everything below `root` (empty folders become an empty entry)."""
    found = {}
    for path in sorted(Path(root).rglob("*")):
        rel = path.relative_to(root).as_posix()
        found[rel] = path.read_bytes() if path.is_file() else None
    return found


class FolderTestCase(unittest.TestCase):
    def setUp(self):
        self.project = Path(tempfile.mkdtemp(prefix="gb-export-folder-")).resolve()
        self.addCleanup(shutil.rmtree, self.project, ignore_errors=True)
        env = mock.patch.dict(os.environ, {"GB_DELIVERY_COPY": ""})
        env.start()
        self.addCleanup(env.stop)
        self.clip = self.project / "brolls" / "clips" / "a.mp4"
        self.clip.parent.mkdir(parents=True)
        self.clip.write_bytes(b"clip")
        self.clip.chmod(0o444)
        self.addCleanup(self.clip.chmod, 0o644)

    def root(self):
        return export_folder.exporter_root(self.project, "exporter_example")

    def source(self, path, method="hardlink"):
        info = Path(path).lstat()
        return {
            "path": str(path), "st_dev": info.st_dev, "st_ino": info.st_ino, "st_mtime_ns": info.st_mtime_ns,
            "st_size": info.st_size, "method": method,
        }  # fmt: skip

    def export(self, files=None, placements=None, place=export_place.place):
        root = self.root()
        number = export_folder.next_number(root)
        if placements is None:
            placements = [("clip:p:1", "assets/clips/c02-main.mp4", self.source(self.clip))]
        content = {"files": FILES if files is None else files, "placements": placements}
        return export_folder.write_export(root, number, content, BASE, place)


class NumberingTests(FolderTestCase):
    def test_first_export_is_001_with_latest_and_marker(self):
        result = self.export()
        folder = self.project / "exports" / "exporter_example" / "001"
        self.assertEqual("001", result["number"])
        self.assertTrue(result["latest"])
        self.assertEqual("001\n", (folder.parent / "LATEST").read_text(encoding="utf-8"))
        self.assertEqual("<html></html>\n", (folder / "index.html").read_text(encoding="utf-8"))
        marker = json.loads((folder / export_folder.MARKER).read_text(encoding="utf-8"))
        self.assertEqual(("getbrolls-export", "complete", "001"), (marker["marker"], marker["state"], marker["number"]))
        row = marker["media"]["assets/clips/c02-main.mp4"]
        self.assertEqual(
            ("clip:p:1", "hardlink", self.clip.stat().st_ino), (row["media_id"], row["method"], row["source_ino"])
        )
        self.assertEqual(
            [{"media_id": "clip:p:1", "dest": "assets/clips/c02-main.mp4", "method": "hardlink"}], result["media"]
        )
        self.assertEqual(0, result["copied_bytes"])
        self.assertEqual([], [p.name for p in folder.parent.iterdir() if p.name.startswith(".staging-")])

    def test_second_export_never_touches_the_first_even_after_edits(self):
        self.export()
        first = self.project / "exports" / "exporter_example" / "001"
        (first / "renders").mkdir()
        (first / "renders" / "draft.mp4").write_bytes(b"render")
        (first / "transcript.json").write_text("[]", encoding="utf-8")
        (first / ".thumbnails").mkdir()
        (first / ".DS_Store").write_bytes(b"\x00")
        (first / "compositions" / "scene-c01.html").write_text("edited by hand", encoding="utf-8")
        before = tree(first)
        result = self.export()
        self.assertEqual("002", result["number"])
        self.assertEqual(before, tree(first))
        self.assertEqual("002\n", (first.parent / "LATEST").read_text(encoding="utf-8"))

    def test_numbers_are_monotonic_even_after_deleting_a_folder(self):
        self.export()
        self.export()
        second = self.project / "exports" / "exporter_example" / "002"
        # The frozen clip came in by hardlink: Windows deletes a read-only file only after a thaw.
        force_rmtree(second)
        self.assertFalse(second.exists())
        self.assertEqual("003", self.export()["number"])

    def test_latest_that_is_garbage_or_a_folder_is_ignored_with_a_warning(self):
        self.export()
        latest = self.project / "exports" / "exporter_example" / "LATEST"
        latest.write_text("garbage\n", encoding="utf-8")
        self.assertEqual("002", self.export()["number"])
        latest.unlink()
        latest.mkdir()
        result = self.export()
        self.assertEqual("003", result["number"])
        self.assertIn("exports/exporter_example/LATEST is not a file: it was not changed", result["warnings"])
        self.assertTrue(latest.is_dir())

    def test_folder_created_in_the_middle_moves_to_the_next_number(self):
        root = self.root()
        number = export_folder.next_number(root)
        (root / "001").mkdir(parents=True)
        (root / "001" / "from-the-person.txt").write_text("mine", encoding="utf-8")
        content = {"files": FILES, "placements": []}
        result = export_folder.write_export(root, number, content, BASE, export_place.place)
        self.assertEqual("002", result["number"])
        self.assertEqual("mine", (root / "001" / "from-the-person.txt").read_text(encoding="utf-8"))
        self.assertIn("replace 001 with 002", result["warnings"][0])
        marker = json.loads((root / "002" / export_folder.MARKER).read_text(encoding="utf-8"))
        self.assertEqual("002", marker["number"])

    def test_five_taken_numbers_refuse_and_leave_nothing(self):
        root = self.root()
        for n in range(1, 6):
            (root / f"{n:03d}").mkdir(parents=True)
        content = {"files": FILES, "placements": []}
        with self.assertRaisesRegex(ValueError, "5 numbers in a row"):
            export_folder.write_export(root, 1, content, BASE, export_place.place)
        self.assertEqual([f"{n:03d}" for n in range(1, 6)], sorted(p.name for p in root.iterdir()))


class FailureAndSweepTests(FolderTestCase):
    def test_failure_in_the_middle_removes_staging_and_creates_nothing(self):
        def broken(source, dest):
            raise ValueError("a.mp4 changed during the export. Try again.")

        with self.assertRaisesRegex(ValueError, "changed during the export"):
            self.export(place=broken)
        root = self.project / "exports" / "exporter_example"
        self.assertEqual([], sorted(p.name for p in root.iterdir()))
        self.assertEqual(0o444, stat.S_IMODE(self.clip.stat().st_mode))

    def test_frozen_hardlink_that_resists_unlink_is_refrozen_at_the_source(self):
        real_unlink = Path.unlink
        state = {"raised": False}

        def stubborn(path, missing_ok=False):
            if path.name == "c02-main.mp4" and not state["raised"]:
                state["raised"] = True
                raise PermissionError("read-only (Windows)")
            return real_unlink(path, missing_ok=missing_ok)

        def place_then_fail(source, dest):
            export_place.place(source, dest)
            raise ValueError("failed after linking the clip")

        with (
            mock.patch.object(Path, "unlink", autospec=True, side_effect=stubborn),
            mock.patch.object(
                export_folder.delivery_files, "_freeze", wraps=export_folder.delivery_files._freeze
            ) as freeze,
            self.assertRaises(ValueError),
        ):
            self.export(place=place_then_fail)
        freeze.assert_called_once_with(str(self.clip), "hardlink")
        self.assertTrue(self.clip.exists())
        self.assertEqual(0o444, stat.S_IMODE(self.clip.stat().st_mode))

    def test_sweep_never_thaws_an_unregistered_hardlink_to_a_file_outside(self):
        # Planted staging with a valid marker and a hardlink to a read-only file that is not ours:
        # on Windows the `unlink` raises `PermissionError`, and a thaw would take the protection off the outside file.
        outside = self.project / "not-ours.txt"
        outside.write_text("from someone else", encoding="utf-8")
        outside.chmod(0o444)
        self.addCleanup(outside.chmod, 0o644)
        planted = self.root() / ".staging-cccc3333"
        planted.mkdir(parents=True)
        (planted / export_folder.MARKER).write_text(
            json.dumps({"marker": "getbrolls-export", "state": "staging"}), encoding="utf-8"
        )
        os.link(outside, planted / "not-ours.txt")
        real_unlink = Path.unlink

        def windows_like(path, missing_ok=False):
            if path.name == "not-ours.txt" and path.parent == planted:
                raise PermissionError("read-only (Windows)")
            return real_unlink(path, missing_ok=missing_ok)

        with mock.patch.object(Path, "unlink", autospec=True, side_effect=windows_like):
            result = self.export()
        self.assertEqual(0o444, stat.S_IMODE(outside.stat().st_mode))
        self.assertTrue((planted / "not-ours.txt").exists())
        self.assertTrue(any(".staging-cccc3333 is an abandoned getbrolls export" in w for w in result["warnings"]))

    def test_sweep_removes_only_staging_with_the_core_marker(self):
        root = self.root()
        ours = root / ".staging-aaaa1111"
        ours.mkdir(parents=True)
        (ours / export_folder.MARKER).write_text(
            json.dumps({"marker": "getbrolls-export", "state": "staging"}), encoding="utf-8"
        )
        (ours / "index.html").write_text("x", encoding="utf-8")
        theirs = root / ".staging-bbbb2222"
        theirs.mkdir()
        (theirs / "mine.txt").write_text("mine", encoding="utf-8")
        result = self.export()
        self.assertFalse(ours.exists())
        self.assertEqual("mine", (theirs / "mine.txt").read_text(encoding="utf-8"))
        self.assertIn(
            "exports/exporter_example/.staging-bbbb2222 does not have the getbrolls marker: "
            "it stayed where it is (delete it if it is yours)",
            result["warnings"],
        )

    def test_paths_outside_the_folder_are_refused(self):
        for bad in ("../outside.html", "/abs.html", "a\\b.html"):
            with self.subTest(bad=bad), self.assertRaisesRegex(ValueError, "The export path is not valid"):
                self.export(files={bad: "x"}, placements=[])

    def test_lone_surrogate_in_text_is_refused_with_a_clear_message(self):
        # A broken transcript can bring a lone surrogate ("\ud800"): never UnicodeEncodeError.
        files = {**FILES, "compositions/scene-c01.html": "line \ud800 cut short"}
        with self.assertRaisesRegex(ValueError, r"compositions/scene-c01\.html.*UTF-8"):
            self.export(files=files, placements=[])
        self.assertEqual([], sorted(p.name for p in self.root().iterdir()))

    def test_lone_surrogate_in_a_path_or_in_the_marker_is_refused(self):
        with self.assertRaisesRegex(ValueError, "The export path is not valid"):
            self.export(files={"scene-\ud800.html": "x"}, placements=[])
        placements = [("clip:\udcff", "assets/clips/c02-main.mp4", self.source(self.clip))]
        with self.assertRaisesRegex(ValueError, "UTF-8"):
            self.export(placements=placements)
        self.assertEqual([], sorted(p.name for p in self.root().iterdir()))
        self.assertEqual(0o444, stat.S_IMODE(self.clip.stat().st_mode))

    def test_links_and_files_in_place_of_the_export_folders_are_refused(self):
        exports = self.project / "exports"
        exports.mkdir()
        (exports / "exporter_example").write_text("I am not a folder", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "exports/exporter_example/ is a file"):
            self.root()
        shutil.rmtree(exports)
        elsewhere = self.project / "elsewhere"
        elsewhere.mkdir()
        try:
            exports.symlink_to(elsewhere)
        except OSError:
            self.skipTest("this system does not create symlinks")
        with self.assertRaisesRegex(ValueError, "exports/ is a link"):
            self.root()


class ChangedSourceTests(FolderTestCase):
    def test_source_changed_since_latest_is_a_warning(self):
        voice = self.project / "aroll" / "c01.mov"
        voice.parent.mkdir()
        voice.write_bytes(b"voice")
        source = self.source(voice, "clone")
        self.export(placements=[("aroll:c01", "assets/aroll/c01.mov", source)])
        marker = export_folder.latest_marker(self.root())
        self.assertEqual([], export_folder.changed_sources(marker, {"aroll:c01": source}, self.project))
        voice.write_bytes(b"voice recorded again")
        warnings = export_folder.changed_sources(marker, {"aroll:c01": self.source(voice, "clone")}, self.project)
        self.assertEqual(["aroll/c01.mov changed after export 001: this export uses the current version"], warnings)

    def test_no_latest_no_warning(self):
        self.assertIsNone(export_folder.latest_marker(self.root()))
        self.assertEqual([], export_folder.changed_sources(None, {}, self.project))

    def test_warning_names_the_new_folder_number_when_given(self):
        voice = self.project / "aroll" / "c01.mov"
        voice.parent.mkdir()
        voice.write_bytes(b"voice")
        self.export(placements=[("aroll:c01", "assets/aroll/c01.mov", self.source(voice, "clone"))])
        marker = export_folder.latest_marker(self.root())
        voice.write_bytes(b"voice recorded again")
        sources = {"aroll:c01": self.source(voice, "clone")}
        warnings = export_folder.changed_sources(marker, sources, self.project, number=3)
        self.assertEqual(["aroll/c01.mov changed after export 001: export 003 uses the current version"], warnings)


def staging_of(path):
    """The `.staging-*` folder that contains `path`."""
    return next(p for p in Path(path).parents if p.name.startswith(export_folder.STAGING_PREFIX))


def marked_staging(root, name=".staging-aaaa1111", media=None):
    staging = root / name
    staging.mkdir(parents=True)
    body = {"marker": "getbrolls-export", "state": "staging", "media": media or {}}
    (staging / export_folder.MARKER).write_text(json.dumps(body), encoding="utf-8")
    return staging


class CrashSafeRemovalTests(FolderTestCase):
    def locked_subfolder(self, staging):
        """Read-only subfolder with a file inside: deleting that file fails on POSIX."""
        if os.name == "nt":
            self.skipTest("on Windows, a read-only folder does not stop the file inside from being deleted")
        locked = staging / "compositions"
        locked.mkdir()
        (locked / "scene.html").write_text("x", encoding="utf-8")
        locked.chmod(0o555)
        self.addCleanup(locked.chmod, 0o755)
        return locked

    def test_sweep_failure_is_a_relative_warning_and_the_export_goes_on(self):
        root = self.root()
        staging = marked_staging(root)
        self.locked_subfolder(staging)
        result = self.export()
        self.assertEqual("001", result["number"])
        warning = next(w for w in result["warnings"] if ".staging-aaaa1111" in w)
        self.assertTrue(warning.startswith("exports/exporter_example/.staging-aaaa1111 "), warning)
        self.assertIn("delete it by hand", warning)
        self.assertNotIn(str(self.project), " ".join(result["warnings"]))
        self.assertTrue((staging / export_folder.MARKER).is_file())

    def test_marker_is_removed_last_so_a_failed_removal_stays_marked(self):
        staging = marked_staging(self.root())
        self.locked_subfolder(staging)
        with self.assertRaises(OSError):
            export_folder.remove_staging(staging)
        self.assertTrue((staging / export_folder.MARKER).is_file())

    def test_numbered_folders_are_never_swept_even_with_a_staging_marker(self):
        root = self.root()
        numbered = marked_staging(root, name="002")
        (numbered / "index.html").write_text("from the person", encoding="utf-8")
        before = tree(numbered)
        self.assertEqual("003", self.export()["number"])
        self.assertEqual(before, tree(numbered))

    def test_stray_latest_temp_files_are_swept(self):
        root = self.root()
        root.mkdir(parents=True)
        stray = root / "LATEST.tmp-abcd1234"
        stray.write_text("009\n", encoding="utf-8")
        other = root / "LATEST.tmp-mine"
        other.write_text("mine", encoding="utf-8")
        self.export()
        self.assertFalse(stray.exists())
        self.assertTrue(other.exists())

    def test_thaw_that_still_fails_refreezes_the_source(self):
        def place_then_fail(source, dest):
            export_place.place(source, dest)
            self.clip.chmod(0o644)  # what `_thaw_unlink` does on Windows before it fails again
            raise ValueError("failed after linking the clip")

        real_unlink = Path.unlink

        def locked(path, missing_ok=False):
            if path.name == "c02-main.mp4":
                raise PermissionError("in use (Windows)")
            return real_unlink(path, missing_ok=missing_ok)

        with (
            mock.patch.object(Path, "unlink", autospec=True, side_effect=locked),
            mock.patch.object(export_folder.delivery_sweep, "thaw_unlink", side_effect=PermissionError("in use")),
            self.assertRaisesRegex(ValueError, "failed after linking the clip"),
        ):
            self.export(place=place_then_fail)
        self.assertEqual(0o444, stat.S_IMODE(self.clip.stat().st_mode))

    def test_staging_marker_records_the_relative_source_before_placing(self):
        seen = {}

        def spy(source, dest):
            marker = json.loads((staging_of(dest) / export_folder.MARKER).read_text(encoding="utf-8"))
            seen.update(marker)
            return export_place.place(source, dest)

        self.export(place=spy)
        self.assertEqual(("getbrolls-export", "staging"), (seen["marker"], seen["state"]))
        row = seen["media"]["assets/clips/c02-main.mp4"]
        self.assertEqual(("clip:p:1", "brolls/clips/a.mp4"), (row["media_id"], row["refreeze_source"]))

    def test_sweep_refreezes_the_source_recorded_in_the_staging_marker(self):
        media = {"assets/clips/c02-main.mp4": {"media_id": "clip:p:1", "refreeze_source": "brolls/clips/a.mp4"}}
        staging = marked_staging(self.root(), media=media)
        (staging / "assets" / "clips").mkdir(parents=True)
        os.link(self.clip, staging / "assets" / "clips" / "c02-main.mp4")
        real_unlink = Path.unlink
        state = {"raised": False}

        def stubborn(path, missing_ok=False):
            if path.name == "c02-main.mp4" and not state["raised"]:
                state["raised"] = True
                raise PermissionError("read-only (Windows)")
            return real_unlink(path, missing_ok=missing_ok)

        with (
            mock.patch.object(Path, "unlink", autospec=True, side_effect=stubborn),
            mock.patch.object(
                export_folder.delivery_files, "_freeze", wraps=export_folder.delivery_files._freeze
            ) as freeze,
        ):
            self.assertEqual([], export_folder.sweep_abandoned(self.root()))
        freeze.assert_called_once_with(str(self.clip), "hardlink")
        self.assertFalse(staging.exists())
        self.assertEqual(0o444, stat.S_IMODE(self.clip.stat().st_mode))

    def test_sweep_never_refreezes_a_recorded_path_that_is_not_the_staged_link(self):
        # Outside the project, or inside it but not the same inode as the file in the staging folder.
        for index, recorded in enumerate(("../outside.mp4", "brolls/clips/a.mp4")):
            with self.subTest(recorded=recorded):
                media = {"assets/x.mp4": {"media_id": "m", "refreeze_source": recorded}}
                staging = marked_staging(self.root(), name=f".staging-0000000{index}", media=media)
                (staging / "assets").mkdir()
                (staging / "assets" / "x.mp4").write_bytes(b"x")
                with (
                    mock.patch.object(Path, "unlink", autospec=True, side_effect=[PermissionError("x"), None, None]),
                    mock.patch.object(export_folder.delivery_sweep, "thaw_unlink"),
                    mock.patch.object(export_folder.delivery_files, "_freeze") as freeze,
                ):
                    export_folder.sweep_abandoned(self.root())
                freeze.assert_not_called()
                shutil.rmtree(staging)


class RenameTests(FolderTestCase):
    def setUp(self):
        super().setUp()
        sleep = mock.patch.object(export_folder.time, "sleep")
        sleep.start()
        self.addCleanup(sleep.stop)

    def test_busy_folder_is_an_honest_message_not_a_collision(self):
        with (
            mock.patch.object(Path, "rename", autospec=True, side_effect=PermissionError("in use")) as rename,
            self.assertRaisesRegex(ValueError, "Close the preview or the antivirus"),
        ):
            self.export()
        targets = {call.args[1].name for call in rename.call_args_list}
        self.assertEqual({"001"}, targets)
        self.assertEqual([], sorted(p.name for p in self.root().iterdir()))

    def test_busy_once_then_free_keeps_the_same_number(self):
        real_rename = Path.rename
        state = {"raised": False}

        def busy_once(path, target):
            if not state["raised"]:
                state["raised"] = True
                raise PermissionError("in use")
            return real_rename(path, target)

        with mock.patch.object(Path, "rename", autospec=True, side_effect=busy_once):
            result = self.export()
        self.assertEqual("001", result["number"])
        self.assertFalse(any("replace" in w for w in result["warnings"]))

    def test_other_rename_errors_are_honest_and_leave_nothing(self):
        with (
            mock.patch.object(Path, "rename", autospec=True, side_effect=OSError(5, "Input/output error")),
            self.assertRaisesRegex(ValueError, r"Could not rename the export folder \(Input/output error\)"),
        ):
            self.export()
        self.assertEqual([], sorted(p.name for p in self.root().iterdir()))


class LatestAndMarkerTests(FolderTestCase):
    def test_latest_write_failure_is_a_warning_and_cleans_its_temp_file(self):
        real_replace = Path.replace

        def refuse_latest(path, target):
            if Path(target).name == export_folder.LATEST:
                raise PermissionError(13, "Permission denied")
            return real_replace(path, target)

        with mock.patch.object(Path, "replace", autospec=True, side_effect=refuse_latest):
            result = self.export()
        root = self.root()
        self.assertEqual("001", result["number"])
        self.assertFalse(result["latest"])
        self.assertTrue((root / "001" / "index.html").is_file())
        warning = next(w for w in result["warnings"] if "LATEST" in w)
        self.assertTrue(warning.endswith(", and LATEST was not changed"), warning)
        self.assertNotIn(str(self.project), warning)
        self.assertEqual(["001"], sorted(p.name for p in root.iterdir()))

    def test_latest_that_is_a_symlink_is_left_alone_with_a_warning(self):
        self.export()
        root = self.root()
        latest = root / export_folder.LATEST
        latest.unlink()
        target = self.project / "my-latest.txt"
        target.write_text("001\n", encoding="utf-8")
        try:
            latest.symlink_to(target)
        except OSError:
            self.skipTest("this system does not create symlinks")
        result = self.export()
        self.assertEqual("002", result["number"])
        self.assertFalse(result["latest"])
        self.assertIn("exports/exporter_example/LATEST is not a file: it was not changed", result["warnings"])
        self.assertTrue(latest.is_symlink())
        self.assertEqual("001\n", target.read_text(encoding="utf-8"))

    def test_marker_has_no_absolute_paths(self):
        self.export()
        text = (self.root() / "001" / export_folder.MARKER).read_text(encoding="utf-8")
        self.assertNotIn(str(self.project), text)
        self.assertNotIn(Path(self.project).as_posix(), text)

    def test_marker_base_cannot_override_the_identity_keys(self):
        base = {**BASE, "marker": "other", "state": "complete", "number": "999", "media": "x"}
        seen = {}

        def spy(source, dest):
            seen.update(json.loads((staging_of(dest) / export_folder.MARKER).read_text(encoding="utf-8")))
            return export_place.place(source, dest)

        root = self.root()
        content = {"files": FILES, "placements": [("clip:p:1", "assets/clips/c02-main.mp4", self.source(self.clip))]}
        export_folder.write_export(root, 1, content, base, spy)
        self.assertEqual(("getbrolls-export", "staging", "001"), (seen["marker"], seen["state"], seen["number"]))
        marker = json.loads((root / "001" / export_folder.MARKER).read_text(encoding="utf-8"))
        self.assertEqual(("getbrolls-export", "complete", "001"), (marker["marker"], marker["state"], marker["number"]))
        self.assertIn("assets/clips/c02-main.mp4", marker["media"])

    def test_plan_is_written_next_to_the_marker(self):
        root = self.root()
        content = {"files": FILES, "plan": '{"out_dir": "exports/exporter_example/001"}\n', "placements": []}
        export_folder.write_export(root, 1, content, BASE, export_place.place)
        saved = root / "001" / export_folder.PLAN_FILE
        self.assertEqual("getbrolls-plan.json", export_folder.PLAN_FILE)
        self.assertEqual(content["plan"], saved.read_text(encoding="utf-8"))

    def test_marker_names_are_reserved(self):
        names = (export_folder.MARKER, f"{export_folder.MARKER}.tmp", ".GETBROLLS-EXPORT.json")
        for name in (*names, export_folder.PLAN_FILE, "GetBrolls-Plan.JSON"):
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, "a name reserved by getbrolls"):
                self.export(files={**FILES, name: "{}"}, placements=[])
        self.assertEqual([], sorted(p.name for p in self.root().iterdir()))

    def test_marker_rewrite_never_recreates_a_vanished_staging(self):
        def vanish(source, dest):
            shutil.rmtree(staging_of(dest))
            return ("copy", 0)

        with self.assertRaises(OSError):
            self.export(place=vanish)
        self.assertEqual([], sorted(p.name for p in self.root().iterdir()))

    def test_every_written_file_and_the_marker_are_fsynced(self):
        with mock.patch.object(export_folder.os, "fsync", wraps=os.fsync) as fsync:
            self.export()
        # 3 texts + staging marker + rewrite before the hardlink + complete marker + LATEST
        self.assertGreaterEqual(fsync.call_count, len(FILES) + 3)


class WriteNewLinkTests(FolderTestCase):
    """`_write_new` creates the file or fails: a link at the name is never written through."""

    @needs_symlink
    def test_a_dangling_link_is_refused_where_the_open_would_follow_it(self):
        planted = self.project / "planted.txt"
        target = self.project / "marker.txt"
        target.symlink_to(planted)
        with open_follows_links(), self.assertRaises(FileExistsError):
            export_folder._write_new(target, b"data")
        self.assertFalse(planted.exists())
        self.assertTrue(target.is_symlink())

    @needs_symlink
    def test_a_link_to_a_file_leaves_the_file_alone(self):
        victim = self.project / "from-the-person.txt"
        victim.write_bytes(b"from the person")
        target = self.project / "marker.txt"
        target.symlink_to(victim)
        with open_follows_links(), self.assertRaises(FileExistsError):
            export_folder._write_new(target, b"data")
        self.assertEqual(b"from the person", victim.read_bytes())

    def test_a_new_name_is_written(self):
        target = self.project / "new.txt"
        export_folder._write_new(target, b"data")
        self.assertEqual(b"data", target.read_bytes())

    def test_a_failed_fdopen_closes_the_descriptor_once_and_keeps_the_error(self):
        target = self.project / "new.txt"
        with (
            mock.patch.object(export_folder.os, "fdopen", side_effect=OSError(errno.ENOSPC, "full")),
            mock.patch.object(export_folder.os, "close", wraps=os.close) as closed,
            self.assertRaises(OSError) as caught,
        ):
            export_folder._write_new(target, b"data")
        self.assertEqual(errno.ENOSPC, caught.exception.errno)
        self.assertEqual(1, closed.call_count)
        with self.assertRaises(OSError):  # the descriptor was given back
            os.fstat(closed.call_args.args[0])


if __name__ == "__main__":
    unittest.main()
