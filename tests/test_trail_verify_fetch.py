"""Characterization tests for the `verify`/`fetch` audit trail seam.

Pins current behavior that a refactor of `commands.py::execute()` (the dispatcher this
suite exists to protect) could silently change:

- `verify` detecting a tampered or deleted output file.
- Changing an approved segment invalidating the approval, and `fetch` staying refused
  until the candidate is approved again at the new interval.
- `permit` recording rights independently of approval/rejection state, and `fetch`
  still being gated purely by a missing/stale approval.
- The download size cap surfacing through the real `fetch` command for a remote
  candidate, not just inside `http.download` itself.

Every test drives the real CLI dispatch (`run_cli`, a subprocess over `scripts/gb.py`,
or `getbrolls.cli.main` in-process where a mock is required) so an argument-wiring or
lock-ordering change in the dispatcher would fail these, not just a unit-level call.
"""

import contextlib
import errno
import json
import tempfile
import unittest
from pathlib import Path
from typing import ClassVar
from unittest.mock import patch

# The skill's personal folder goes to a temp dir: no test touches ~/.getbrolls.
import _isolation  # noqa: F401  (import side effect: defines GB_HOME)  # pylint: disable=unused-import
from _cli import run_cli
from _media import skip_unless_ffmpeg, synth_image, synth_video

# import side effect: inserts scripts/ into sys.path
from _paths import ROOT  # noqa: F401  # pylint: disable=unused-import
from _posix import skip_unless_modes

from getbrolls import cli, fetch_commands, http, providers
from getbrolls.errors import PrerequisiteError
from getbrolls.ledger import Ledger, digest
from getbrolls.models import approve, candidate, id_stem, set_segment
from getbrolls.runtime import OperationError, exit_code_for

EVIDENCE = "Own synthetic test material."
APPROVAL_STATEMENT = "I approve this shot for the video."


def _project(tmp, duration=3):
    """A project folder with one synthetic local source video."""
    root = Path(tmp)
    src = root / "original.mp4"
    synth_video(src, size="160x90", duration=duration, rate=10)
    return root, src


def _approve(root, base, start, end):
    run_cli("preview", *base, "--start", start, "--end", end)
    run_cli("approve", *base, "--start", start, "--end", end, "--by", "reviewer", "--statement", APPROVAL_STATEMENT)


def _collected_candidate(root, src, start=0, end=1):
    """Resolve, preview, approve, permit and fetch one local candidate through the CLI."""
    resolved = run_cli("resolve", "--file", src, project=root)
    cid = resolved["id"]
    base = ["--candidate", cid, "--project", str(root)]
    _approve(root, base, start, end)
    run_cli("permit", *base, "--evidence", EVIDENCE)
    out = run_cli("fetch", *base)
    return cid, base, out


def _manifest(root):
    return json.loads((Path(root) / "brolls/manifest.json").read_text(encoding="utf-8"))


def _item(root, cid):
    for c in _manifest(root)["items"]:
        if c["id"] == cid:
            return c
    raise AssertionError(f"candidate {cid} missing from manifest")


@skip_unless_ffmpeg
class VerifyTamperTests(unittest.TestCase):
    """`verify` re-hashes every collected clip against the sha256 recorded at fetch time."""

    def test_tampered_output_is_refused_and_verified_is_cleared(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, src = _project(tmp)
            cid, _base, out = _collected_candidate(root, src)
            self.assertTrue(out["output"]["verified"])
            clip = root / "brolls" / out["output"]["path"]
            original_sha = out["output"]["sha256"]

            data = bytearray(clip.read_bytes())
            data[len(data) // 2] ^= 0xFF
            clip.write_bytes(bytes(data))

            error = run_cli("verify", project=root, expect=1)
            self.assertEqual(error["error_code"], "INVALID_DATA")
            self.assertIn(f"File changed after collection: {cid}", error["message"])
            log = (root / "brolls" / "getbrolls.log").read_text(encoding="utf-8")
            self.assertRegex(log, r"event=verify candidate=\S+ result=mismatch")

            # A failed re-check clears the stale `verified: True` before raising, so a
            # later `deliver` cannot ship the tampered clip claiming it is still good.
            # `sha256` is left as-is — it is the record of what was actually collected.
            item = _item(root, cid)
            self.assertFalse(item["output"]["verified"])
            self.assertEqual(item["output"]["sha256"], original_sha)

    def test_a_deleted_output_file_fails_distinctly_from_a_byte_tamper(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, src = _project(tmp)
            cid, base, out = _collected_candidate(root, src)
            clip = root / "brolls" / out["output"]["path"]
            clip.unlink()

            error = run_cli("verify", project=root, expect=1)
            self.assertEqual(error["error_code"], "INVALID_DATA")
            # A missing file is noticed before any tool runs: the message says so and names the
            # step that brings the clip back, not the tamper wording and not the text of ffprobe.
            self.assertNotIn("File changed after collection", error["message"])
            self.assertIn("is missing", error["message"])
            self.assertNotIn("ffprobe", error["message"])
            self.assertIn(f"`fetch --candidate {cid}`", error["message"])
            # Compare by file name: on Windows `tempfile` may hand out the 8.3 short form of the
            # folder while the tool reports the long one, so the full path text can differ.
            self.assertIn(clip.name, error["message"])

            # Same reset as the byte-tamper case: a missing file cannot stay verified=True.
            item = _item(root, cid)
            self.assertFalse(item["output"]["verified"])
            # The message offers `fetch`: it collects the same cut again.
            self.assertTrue(run_cli("fetch", *base)["output"]["verified"])
            self.assertTrue(clip.is_file())

    def test_a_clip_that_does_not_play_is_named_and_can_be_collected_again(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, src = _project(tmp)
            cid, base, out = _collected_candidate(root, src)
            clip = root / "brolls" / out["output"]["path"]
            clip.chmod(0o600)
            clip.write_bytes(clip.read_bytes()[:900])
            manifest = root / "brolls/manifest.json"
            text = manifest.read_text(encoding="utf-8")
            manifest.write_text(text.replace(out["output"]["sha256"], digest(clip)), encoding="utf-8")

            error = run_cli("verify", project=root, expect=1)
            self.assertIn("does not play to its end", error["message"])
            self.assertIn(clip.name, error["message"])
            self.assertIn(cid, error["message"])
            for word in ("stderr", "doctor", "moov"):
                self.assertNotIn(word, error["message"])
            clip.rename(root / "broken.mp4")
            self.assertTrue(run_cli("fetch", *base)["output"]["verified"])

    @skip_unless_modes
    def test_a_clip_that_nobody_can_read_stays_verified(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, src = _project(tmp)
            cid, _base, out = _collected_candidate(root, src)
            clip = root / "brolls" / out["output"]["path"]
            clip.chmod(0)
            error = run_cli("verify", project=root, expect=1)
            clip.chmod(0o400)
            self.assertEqual("IO_ERROR", error["error_code"])
            self.assertIn("permission denied", error["message"])
            self.assertTrue(_item(root, cid)["output"]["verified"])
            self.assertEqual(1, run_cli("verify", project=root)["count"])

    def test_verify_with_nothing_collected_yet_reports_zero_and_does_not_fail(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, src = _project(tmp)
            run_cli("resolve", "--file", src, project=root)
            result = run_cli("verify", project=root)
            self.assertEqual(result["count"], 0)
            self.assertEqual(result["verified"], [])
            self.assertIn("Nothing was collected yet", result["summary"]["line"])
            self.assertNotIn("intact", result["summary"]["line"])

    def test_verify_without_ffprobe_keeps_every_clip_verified(self):
        """A missing tool is not a defect of the clip; nothing in the manifest changes."""
        with tempfile.TemporaryDirectory() as tmp:
            root, src = _project(tmp)
            cid, _base, out = _collected_candidate(root, src)
            self.assertTrue(out["output"]["verified"])
            events = (root / "brolls" / "events.jsonl").read_bytes()
            with (
                patch.object(fetch_commands, "probe", side_effect=PrerequisiteError("ffprobe not found.")),
                self.assertRaises(OperationError) as ctx,
            ):
                cli.main(["verify", "--project", str(root)])
            self.assertEqual("PREREQUISITE_MISSING", ctx.exception.payload["error_code"])
            self.assertEqual(4, exit_code_for(ctx.exception.payload["error_code"]))
            item = _item(root, cid)
            self.assertTrue(item["output"]["verified"])
            self.assertEqual("verified", item["state"])
            self.assertEqual(events, (root / "brolls" / "events.jsonl").read_bytes())


@skip_unless_ffmpeg
class StaleApprovalTests(unittest.TestCase):
    """Changing an approved segment must invalidate approval end to end, through `fetch`."""

    def test_fetch_is_refused_after_segment_change_until_reapproved_at_the_new_interval(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, src = _project(tmp, duration=5)
            resolved = run_cli("resolve", "--file", src, project=root)
            cid = resolved["id"]
            base = ["--candidate", cid, "--project", str(root)]
            _approve(root, base, 0, 1)
            run_cli("permit", *base, "--evidence", EVIDENCE)

            before = _item(root, cid)
            self.assertEqual(before["approval"]["status"], "approved")
            self.assertEqual(before["segment"]["revision"], 1)

            # A new preview interval is the exact seam the refactor threatens: it bumps
            # segment.revision and resets approval to pending (models.set_segment ->
            # invalidate_approval), through the real `preview` dispatch, not a direct
            # models.py call.
            run_cli("preview", *base, "--start", 2, "--end", 3)
            after = _item(root, cid)
            self.assertEqual(after["approval"], {"status": "pending", "by": None, "at": None, "revision": None})
            self.assertEqual(after["segment"]["revision"], 2)
            self.assertEqual(after["state"], "awaiting_approval")
            # permit was never rerun; the segment change does not touch rights at all —
            # the only thing blocking fetch is the stale/missing approval.
            self.assertEqual(after["rights"]["status"], "permitted")

            refused = run_cli("fetch", *base, expect=1)
            self.assertEqual(refused["error_code"], "INVALID_DATA")
            self.assertIn("There is no valid human approval", refused["message"])
            still_nothing = _item(root, cid)
            self.assertIsNone(still_nothing["output"]["path"])

            _approve(root, base, 2, 3)
            collected = run_cli("fetch", *base)
            self.assertTrue(collected["output"]["verified"])
            final = _item(root, cid)
            self.assertEqual(final["approval"]["status"], "approved")
            self.assertEqual(final["segment"]["revision"], 2)
            self.assertEqual(final["state"], "verified")

    def test_permit_on_a_rejected_candidate_records_rights_but_fetch_stays_blocked(self):
        """permit does not gate on candidate state: it records evidence even after a
        reject, but fetch is still refused because approval — not rights — is missing.
        This is current behavior, not a claim that it is the intended design."""
        with tempfile.TemporaryDirectory() as tmp:
            root, src = _project(tmp)
            resolved = run_cli("resolve", "--file", src, project=root)
            cid = resolved["id"]
            base = ["--candidate", cid, "--project", str(root)]
            run_cli("preview", *base, "--start", 0, "--end", 1)
            run_cli("reject", *base)
            rejected = _item(root, cid)
            self.assertEqual(rejected["approval"]["status"], "rejected")
            self.assertEqual(rejected["state"], "rejected")

            permitted = run_cli("permit", *base, "--evidence", EVIDENCE)
            self.assertEqual(permitted["rights"]["status"], "permitted")
            self.assertEqual(permitted["state"], "rejected")

            refused = run_cli("fetch", *base, expect=1)
            self.assertEqual(refused["error_code"], "INVALID_DATA")
            self.assertIn("There is no valid human approval", refused["message"])


class FetchSizeCapTests(unittest.TestCase):
    """The size cap lives in `http.download`; a local-file candidate's `fetch` branch
    never calls it (it copies/cuts straight from `local_path`), so it cannot be exercised
    offline through a purely local-file fetch. This drives it at the narrowest real seam
    that still goes through the `fetch` command dispatch: a manually-built remote
    (`method: https`) candidate with the response opener mocked, calling
    `getbrolls.cli.main` in-process (the same in-process pattern `test_nasa_spaced_urls.py`
    and `test_runtime_diagnostics.py` use) since a subprocess run_cli call cannot see a
    mock in this process. This pins that the cap surfaces as the command's own
    INVALID_DATA/exit-2 envelope, and that a rejected download leaves the ledger
    untouched, not just that `http.download` itself raises."""

    def test_fetch_refuses_a_remote_file_over_the_download_size_cap(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ledger = Ledger(root)
            c = candidate("commons", "12345", "Synthetic remote", "https://commons.wikimedia.org/wiki/File:x.mp4")
            c["media_url"] = "https://commons.wikimedia.org/x.mp4"
            c["acquisition"] = {"status": "available", "method": "https", "evidence": [c["source_url"]]}
            c["media"].update(width=640, height=360, duration_s=3.0)
            set_segment(c, 0, 1)
            approve(c, "reviewer", "chat", APPROVAL_STATEMENT)
            c["rights"]["status"] = "permitted"
            c["rights"]["evidence"].append(EVIDENCE)
            ledger.add(c)
            ledger.save("fixture", c)

            class OversizedResponse:
                headers: ClassVar = {"Content-Length": str(700 * 1024 * 1024)}

                def __enter__(self):
                    return self

                def __exit__(self, *exc_info):
                    return False

                def read(self, _n):
                    return b""

            class OversizedOpener:
                def open(self, *_args, **_kwargs):
                    return OversizedResponse()

            with (
                patch.object(providers, "refresh", return_value={**c, "media_url": c["media_url"]}),
                patch.object(http, "_opener", return_value=OversizedOpener()),
                self.assertRaises(OperationError) as ctx,
            ):
                cli.main(["fetch", "--candidate", c["id"], "--project", str(root)])

            self.assertEqual(ctx.exception.payload["error_code"], "INVALID_DATA")
            self.assertIn("over the download limit", ctx.exception.payload["message"])
            self.assertIn("700.0 MB", ctx.exception.payload["message"])

            item = _item(root, c["id"])
            self.assertIsNone(item["output"]["path"])
            self.assertFalse(item["output"]["verified"])


class _BytesResponse:
    """Fake HTTP response that returns the whole `data`, with the right Content-Length."""

    def __init__(self, data):
        self.headers = {"Content-Length": str(len(data))}
        self.status = 200
        self._data = data

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        return False

    def read(self, n):
        chunk, self._data = self._data[:n], self._data[n:]
        return chunk


class _BytesOpener:
    def __init__(self, data):
        self.data = data

    def open(self, *_args, **_kwargs):
        return _BytesResponse(self.data)


def _remote_approved(root, duration=3.0):
    """Remote candidate (`https`), approved and permitted, ready for `fetch`."""
    ledger = Ledger(root)
    c = candidate("commons", "12345", "Synthetic remote", "https://commons.wikimedia.org/wiki/File:x.mp4")
    c["media_url"] = "https://commons.wikimedia.org/x.mp4"
    c["acquisition"] = {"status": "available", "method": "https", "evidence": [c["source_url"]]}
    c["media"].update(width=160, height=90, duration_s=duration)
    set_segment(c, 0, 1)
    approve(c, "reviewer", "chat", APPROVAL_STATEMENT)
    c["rights"]["status"] = "permitted"
    c["rights"]["evidence"].append(EVIDENCE)
    ledger.add(c)
    ledger.save("fixture", c)
    return c


@contextlib.contextmanager
def _fail_after_fetch_journal(failure):
    """Raise `failure` in the middle of the snapshots of the `fetch` save, with the journal already on disk."""
    real_save_many, real_finish = Ledger.save_many, Ledger._finish_transaction
    armed = []

    def save_many(ledger, operation, candidates, **kwargs):
        armed.append(operation == "fetch")
        return real_save_many(ledger, operation, candidates, **kwargs)

    def finish(ledger):
        if armed and armed.pop():
            raise failure
        return real_finish(ledger)

    with patch.object(Ledger, "save_many", save_many), patch.object(Ledger, "_finish_transaction", finish):
        yield


@skip_unless_ffmpeg
class FetchDownloadLeftoverTests(unittest.TestCase):
    """What a `fetch` killed halfway leaves behind must not block the next one."""

    def test_fetch_ignores_a_stale_part_from_a_killed_download(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, src = _project(tmp)
            c = _remote_approved(root)
            # SIGTERM in the middle of the download: the `.part` stays in previews/.
            stale = root / "brolls" / "previews" / ("download-" + id_stem(c["id"]) + ".part")
            stale.write_bytes(b"half of a download")
            with (
                patch.object(providers, "refresh", return_value={**c, "media_url": c["media_url"]}),
                patch.object(http, "_opener", return_value=_BytesOpener(src.read_bytes())),
            ):
                cli.main(["fetch", "--candidate", c["id"], "--project", str(root)])
            item = _item(root, c["id"])
            self.assertTrue(item["output"]["verified"])
            self.assertEqual("verified", item["state"])
            self.assertFalse(stale.exists())

    def test_interrupted_fetch_leaves_no_orphan_clip(self):
        """Ctrl+C between the cut and the journal leaves no clip that the manifest does not know."""
        with tempfile.TemporaryDirectory() as tmp:
            root, src = _project(tmp, duration=4)
            cid = run_cli("resolve", "--file", src, project=root)["id"]
            base = ["--candidate", cid, "--project", str(root)]
            _approve(root, base, "0", "2")
            run_cli("permit", *base, "--evidence", EVIDENCE)
            real_save = Ledger.save

            def interrupted_save(ledger, operation, c=None, **kwargs):
                if operation == "fetch":
                    raise KeyboardInterrupt
                return real_save(ledger, operation, c, **kwargs)

            with patch.object(Ledger, "save", interrupted_save), self.assertRaises(OperationError) as ctx:
                cli.main(["fetch", *base])
            self.assertEqual("INTERRUPTED", ctx.exception.payload["error_code"])
            clips = root / "brolls" / "clips"
            self.assertEqual([], sorted(path.name for path in clips.iterdir()))
            self.assertIsNone(_item(root, cid)["output"]["path"])

            out = run_cli("fetch", *base)
            self.assertTrue(out["output"]["verified"])
            self.assertEqual(1, run_cli("verify", project=root)["count"])
            self.assertEqual([Path(out["output"]["path"]).name], sorted(path.name for path in clips.iterdir()))

    def test_interrupted_image_fetch_leaves_no_orphan_clip(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / "image.png"
            synth_image(src)
            cid = run_cli("resolve", "--file", src, project=root)["id"]
            base = ["--candidate", cid, "--project", str(root)]
            run_cli("preview", *base)
            run_cli("approve", *base, "--by", "reviewer", "--statement", APPROVAL_STATEMENT)
            run_cli("permit", *base, "--evidence", EVIDENCE)
            real_save = Ledger.save

            def interrupted_save(ledger, operation, c=None, **kwargs):
                if operation == "fetch":
                    raise KeyboardInterrupt
                return real_save(ledger, operation, c, **kwargs)

            with patch.object(Ledger, "save", interrupted_save), self.assertRaises(OperationError):
                cli.main(["fetch", *base])
            clips = root / "brolls" / "clips"
            self.assertEqual([], list(clips.iterdir()))
            out = run_cli("fetch", *base)
            self.assertEqual(1, run_cli("verify", project=root)["count"])
            self.assertEqual([Path(out["output"]["path"]).name], sorted(path.name for path in clips.iterdir()))

    def test_fetch_interrupted_after_the_journal_keeps_the_clip(self):
        """Journal already on disk: the recovery records the cut, so the cut keeps its final name."""
        failures = {
            "ctrl_c": KeyboardInterrupt,
            "disk_full": OSError(errno.ENOSPC, "No space left on device"),
        }
        for label, failure in failures.items():
            with self.subTest(label), tempfile.TemporaryDirectory() as tmp:
                root, src = _project(tmp)
                cid = run_cli("resolve", "--file", src, project=root)["id"]
                base = ["--candidate", cid, "--project", str(root)]
                _approve(root, base, "0", "1")
                run_cli("permit", *base, "--evidence", EVIDENCE)
                with _fail_after_fetch_journal(failure), self.assertRaises(OperationError):
                    cli.main(["fetch", *base])
                self.assertTrue((root / "brolls" / ".pending-transaction.json").exists())
                Ledger(root)  # the next command that writes completes the journal
                item = _item(root, cid)
                self.assertTrue(item["output"]["verified"])
                self.assertTrue((root / "brolls" / item["output"]["path"]).is_file())
                self.assertEqual(
                    [Path(item["output"]["path"]).name],
                    sorted(path.name for path in (root / "brolls" / "clips").iterdir()),
                )
                self.assertEqual(1, run_cli("verify", project=root)["count"])

    def test_fetch_drops_the_staged_leftover_of_a_killed_fetch(self):
        """SIGKILL between the cut and the journal: the staged file stays, and the next `fetch` drops it."""
        with tempfile.TemporaryDirectory() as tmp:
            root, src = _project(tmp)
            cid = run_cli("resolve", "--file", src, project=root)["id"]
            base = ["--candidate", cid, "--project", str(root)]
            _approve(root, base, "0", "1")
            run_cli("permit", *base, "--evidence", EVIDENCE)
            c = _item(root, cid)
            clips = root / "brolls" / "clips"
            leftover = clips / f"{id_stem(cid)}-r{c['segment']['revision']}.staged.mp4"
            leftover.write_bytes(b"half of a cut")
            out = run_cli("fetch", *base)
            self.assertEqual([Path(out["output"]["path"]).name], sorted(path.name for path in clips.iterdir()))
            self.assertEqual(1, run_cli("verify", project=root)["count"])


if __name__ == "__main__":
    unittest.main()
