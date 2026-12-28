"""The `fetch` journal carries the final name of the clip: after a SIGKILL at any point, the project can be recovered.

The child process dies with `os._exit` (without `finally` or `except`, like a SIGKILL) at one point of
`save_many`; the test opens the project again and checks what was left.
"""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

# The skill's personal folder goes to a temp dir: no test touches ~/.getbrolls.
import _isolation  # noqa: F401  (import effect: sets GB_HOME)  # pylint: disable=unused-import
from _cli import run_cli
from _media import skip_unless_ffmpeg, synth_video
from _paths import ROOT

from getbrolls.ledger import Ledger
from getbrolls.models import id_stem

KILLED = 137
STATEMENT = "I approve this shot for the video."
EVIDENCE = "Our own synthetic test material."

# Runs `fetch` and kills the process at one point: `after_journal` (journal on disk, nothing else) or
# `after_rename` (clip with the final name, manifest not written yet).
CHILD = """
import os
import sys
from pathlib import Path

sys.path.insert(0, sys.argv[1])
from getbrolls import cli, ledger

where = sys.argv[2]
real_write = ledger.atomic_write


def die(*_args, **_kwargs):
    os._exit(137)


if where == "after_journal":
    ledger.Ledger._finish_transaction = die
else:

    def write(path, text, *, unique=False):
        if Path(path).name == "manifest.json":
            die()
        return real_write(path, text, unique=unique)

    ledger.atomic_write = write
cli.main(sys.argv[3:])
"""


def _prepared(tmp, *options):
    """Project with a cut approved and permitted, ready for `fetch`: (folder, id, arguments).

    `options` go to `resolve`, which imports the original."""
    root = Path(tmp)
    src = root / "original.mp4"
    synth_video(src, size="160x90", duration=3, rate=10)
    cid = run_cli("resolve", "--file", src, *options, project=root)["id"]
    base = ["--candidate", cid, "--project", str(root)]
    run_cli("preview", *base, "--start", "0", "--end", "1")
    run_cli("approve", *base, "--start", "0", "--end", "1", "--by", "reviewer", "--statement", STATEMENT)
    run_cli("permit", *base, "--evidence", EVIDENCE)
    return root, cid, base


def _fetch_killed_at(base, where):
    done = subprocess.run(
        [sys.executable, "-c", CHILD, str(ROOT / "scripts"), where, "fetch", *base],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    assert done.returncode == KILLED, done.stderr


def _item(root, cid):
    manifest = json.loads((root / "brolls" / "manifest.json").read_text(encoding="utf-8"))
    return next(c for c in manifest["items"] if c["id"] == cid)


def _clip_names(root):
    return sorted(path.name for path in (root / "brolls" / "clips").iterdir())


@skip_unless_ffmpeg
class MovedOriginalTests(unittest.TestCase):
    def test_a_renamed_project_folder_is_reconnected_by_resolve_and_keeps_the_approval(self):
        with tempfile.TemporaryDirectory() as tmp:
            old = Path(tmp) / "first"
            old.mkdir()
            _, cid, _ = _prepared(old)
            new = old.rename(Path(tmp) / "second")
            refused = run_cli("fetch", "--candidate", cid, project=new, expect=1)
            self.assertEqual("IO_ERROR", refused["error_code"])
            self.assertIn("`resolve --file`", refused["message"])
            again = run_cli("preview", "--candidate", cid, "--start", "0", "--end", "1", project=new, expect=1)
            self.assertEqual(("IO_ERROR", refused["message"]), (again["error_code"], again["message"]))
            found = run_cli("resolve", "--file", new / "original.mp4", project=new)
            self.assertEqual(cid, found["id"])
            self.assertEqual(str((new / "original.mp4").resolve()), found["local_path"])
            self.assertEqual("approved", found["state"])
            run_cli("fetch", "--candidate", cid, project=new)
            self.assertTrue(_item(new, cid)["output"]["verified"])

    def test_the_advice_of_fetch_reconnects_a_renamed_file_imported_with_options(self):
        options = ("--shot", "c01", "--source-url", "https://example.org/video")
        with tempfile.TemporaryDirectory() as tmp:
            root, cid, base = _prepared(tmp, *options)
            renamed = (root / "original.mp4").rename(root / "renamed.mp4")
            message = run_cli("fetch", *base, expect=1)["message"]
            self.assertIn("same options as the first time", message)
            self.assertIn("--title", message)
            found = run_cli("resolve", "--file", renamed, *options, "--title", "original.mp4", project=root)
            self.assertEqual((cid, "approved"), (found["id"], found["state"]))
            run_cli("fetch", *base)
            self.assertTrue(_item(root, cid)["output"]["verified"])


@skip_unless_ffmpeg
class KilledFetchTests(unittest.TestCase):
    def test_a_kill_after_the_rename_only_writes_the_manifest(self):
        """The cut has its final name when the manifest is written: no manifest ever names a missing clip."""
        with tempfile.TemporaryDirectory() as tmp:
            root, cid, base = _prepared(tmp)
            stem = f"{id_stem(cid)}-r{_item(root, cid)['segment']['revision']}"
            _fetch_killed_at(base, "after_rename")
            self.assertIsNone(_item(root, cid)["output"]["path"])
            self.assertEqual([f"{stem}.mp4"], _clip_names(root))
            Ledger(root)
            self.assertEqual(f"clips/{stem}.mp4", _item(root, cid)["output"]["path"])
            self.assertEqual(1, run_cli("verify", project=root)["count"])

    def test_a_kill_after_the_journal_is_finished_by_the_next_open(self):
        """Journal on disk, cut still provisional: opening the project gives the final name and writes the manifest."""
        with tempfile.TemporaryDirectory() as tmp:
            root, cid, base = _prepared(tmp)
            stem = f"{id_stem(cid)}-r{_item(root, cid)['segment']['revision']}"
            _fetch_killed_at(base, "after_journal")
            self.assertTrue((root / "brolls" / ".pending-transaction.json").exists())
            self.assertEqual([f"{stem}.staged.mp4"], _clip_names(root))
            Ledger(root)  # the next command that writes finishes the journal
            item = _item(root, cid)
            self.assertTrue(item["output"]["verified"])
            self.assertEqual([f"{stem}.mp4"], _clip_names(root))
            self.assertEqual(f"clips/{stem}.mp4", item["output"]["path"])
            self.assertEqual(1, run_cli("verify", project=root)["count"])

    def test_a_file_put_in_the_place_of_the_cut_is_not_overwritten_by_the_recovery(self):
        """The file, the cut and the journal all stay until the person moves the file; then the write is finished."""
        with tempfile.TemporaryDirectory() as tmp:
            root, cid, base = _prepared(tmp)
            _fetch_killed_at(base, "after_journal")
            clips = root / "brolls" / "clips"
            stem = f"{id_stem(cid)}-r{_item(root, cid)['segment']['revision']}"
            staged, final = clips / f"{stem}.staged.mp4", clips / f"{stem}.mp4"
            cut = staged.read_bytes()
            final.write_bytes(b"a file of the person")
            for _ in range(2):
                refused = run_cli("review", project=root, expect=1)
                self.assertEqual("INVALID_DATA", refused["error_code"])
                self.assertIn(f"`brolls/clips/{stem}.mp4`", refused["message"])
                self.assertNotIn(tmp, refused["message"])
                self.assertEqual(b"a file of the person", final.read_bytes())
                self.assertEqual(cut, staged.read_bytes())
                self.assertTrue((root / "brolls" / ".pending-transaction.json").exists())
            final.rename(root / "mine.mp4")
            run_cli("review", project=root)
            self.assertEqual(cut, final.read_bytes())
            self.assertEqual([f"{stem}.mp4"], _clip_names(root))
            self.assertEqual(1, run_cli("verify", project=root)["count"])

    def test_the_cut_already_in_its_place_finishes_the_recovery(self):
        """A kill between the new name and the end of the provisional one leaves both, with the same bytes."""
        with tempfile.TemporaryDirectory() as tmp:
            root, cid, base = _prepared(tmp)
            _fetch_killed_at(base, "after_journal")
            stem = f"{id_stem(cid)}-r{_item(root, cid)['segment']['revision']}"
            clips = root / "brolls" / "clips"
            (clips / f"{stem}.mp4").write_bytes((clips / f"{stem}.staged.mp4").read_bytes())
            run_cli("review", project=root)
            self.assertEqual([f"{stem}.mp4"], _clip_names(root))
            self.assertEqual(1, run_cli("verify", project=root)["count"])


class PublishJournalTests(unittest.TestCase):
    def _journal(self, root, publish):
        (root / "brolls").mkdir()
        journal = {"data": {"schema_version": 1, "items": []}, "events": [], "publish": publish}
        (root / "brolls" / ".pending-transaction.json").write_text(json.dumps(journal), encoding="utf-8")

    def test_a_journal_that_names_something_else_than_a_clip_is_refused_and_kept(self):
        for bad in (
            "../outside.mp4", "clips/../outside.mp4", "clips/..", "clips/a/b.mp4", "clips/a\\b.mp4",
            "clips/x.staged.mp4", "clips/", "outside.mp4", 3,
        ):  # fmt: skip
            with self.subTest(bad=bad), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                self._journal(root, [bad])
                with self.assertRaisesRegex(ValueError, "The recovery journal is not valid"):
                    Ledger(root)
                self.assertTrue((root / "brolls" / ".pending-transaction.json").exists())

    def test_a_clip_that_is_neither_provisional_nor_final_does_not_block_the_recovery(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._journal(root, ["clips/gone.mp4"])
            Ledger(root)
            self.assertFalse((root / "brolls" / ".pending-transaction.json").exists())
            self.assertEqual([], _clip_names(root))

    def test_a_provisional_clip_swapped_for_a_link_is_refused_and_the_journal_kept(self):
        """Live or broken link in place of the provisional clip: no rename, journal kept, no path in the message."""
        for dangling in (False, True):
            with self.subTest(dangling=dangling), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                self._journal(root, ["clips/c.mp4"])
                clips = root / "brolls" / "clips"
                clips.mkdir()
                target = clips / "target.bin"
                if not dangling:
                    target.write_bytes(b"x")
                link = clips / "c.staged.mp4"
                try:
                    link.symlink_to(target)
                except (OSError, NotImplementedError):
                    self.skipTest("no support for symbolic links")
                with self.assertRaises(ValueError) as caught:
                    Ledger(root)
                self.assertIn("is not a regular file", str(caught.exception))
                self.assertNotIn(tmp, str(caught.exception))
                self.assertTrue((root / "brolls" / ".pending-transaction.json").exists())
                self.assertTrue(link.is_symlink())
                self.assertFalse((clips / "c.mp4").exists())
                self.assertFalse((clips / "c.mp4").is_symlink())

    def test_a_provisional_clip_that_is_a_folder_is_refused_and_the_journal_kept(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._journal(root, ["clips/c.mp4"])
            (root / "brolls" / "clips" / "c.staged.mp4").mkdir(parents=True)
            with self.assertRaisesRegex(ValueError, "is not a regular file"):
                Ledger(root)
            self.assertTrue((root / "brolls" / ".pending-transaction.json").exists())

    def test_a_journal_without_publish_keeps_the_old_shape(self):
        seen = []
        real = Ledger._finish_transaction

        def spy(ledger):
            seen.append(json.loads(ledger.pending.read_text(encoding="utf-8")))
            return real(ledger)

        with tempfile.TemporaryDirectory() as tmp, patch.object(Ledger, "_finish_transaction", spy):
            Ledger(tmp).save("fixture")
        self.assertEqual({"schema_version", "data", "events"}, set(seen[0]))


if __name__ == "__main__":
    unittest.main()
