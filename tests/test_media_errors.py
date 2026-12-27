"""Legible failures of FFmpeg: what the person reads when a file, the disk or the tool is the problem."""

import contextlib
import errno
import io
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import _isolation  # noqa: F401  (import effect: sets GB_HOME)  # pylint: disable=unused-import
from _paths import ROOT  # noqa: F401  (import effect: puts scripts/ on sys.path)  # pylint: disable=unused-import

from getbrolls import instagram_pairs as ig
from getbrolls import media, runtime


def exit_message(exc):
    """instagram_pairs.die attaches a redacted `message`; SystemExit has none statically."""
    return getattr(exc, "message", "") or ""


def _cpe(stderr, returncode=1):
    return subprocess.CalledProcessError(returncode, ["yt-dlp"], output="", stderr=stderr)


class MediaErrorSeparationTests(unittest.TestCase):
    def test_called_process_error_includes_exit_code_and_stderr_tail(self):
        with (
            patch.object(
                media.subprocess,
                "run",
                side_effect=subprocess.CalledProcessError(5, ["ffmpeg"], output="", stderr="some detail"),
            ),
            self.assertRaises(ValueError) as ctx,
        ):
            media.run(["ffmpeg", "-x"])
        self.assertIn("exit 5", str(ctx.exception))
        self.assertIn("some detail", str(ctx.exception))
        self.assertIn("doctor", str(ctx.exception))

    def refusal(self, args, stderr):
        """The `OSError` of `media.run` when FFmpeg ends with this text."""
        failure = subprocess.CalledProcessError(243, args, output="", stderr=stderr)
        with patch.object(media.subprocess, "run", side_effect=failure), self.assertRaises(OSError) as ctx:
            media.run(args)
        return ctx.exception

    def test_a_full_disk_is_an_error_of_the_disk(self):
        folder = Path(tempfile.gettempdir()).resolve()
        args = ["ffmpeg", "-i", str(folder / "a.mp4"), str(folder / "b.mp4")]
        for stderr in (
            "[out#0/mp4 @ 0x1] Error muxing a packet\n[out#0/mp4 @ 0x1] Error closing file: No space left on device\n",
            "av_interleaved_write_frame(): No space left on device\nConversion failed!\n",
            "av_interleaved_write_frame(): Disk quota exceeded\r\nConversion failed!\r\n",
        ):
            with self.subTest(stderr):
                refused = self.refusal(args, stderr)
                self.assertEqual((errno.ENOSPC, str(folder)), (refused.errno, refused.filename))

    def test_a_missing_permission_names_the_file_or_the_folder_of_the_output(self):
        folder = Path(tempfile.gettempdir()).resolve()
        source, output = str(folder / "in put.mp4"), str(folder / "clips" / "x.staged.part.mp4")
        cut, check = ["ffmpeg", "-i", source, output], ["ffmpeg", "-i", source, "-f", "null", "-"]
        for args, stderr, code, name in (
            (
                cut,
                f"[out#0/mp4 @ 0x1] Error opening output {output}: Permission denied\n",
                errno.EACCES,
                folder / "clips",
            ),
            (cut, f"{output}: Permission denied\n", errno.EACCES, folder / "clips"),
            (cut, f"{output}: Read-only file system\n", errno.EROFS, folder / "clips"),
            (
                cut,
                f"[image2 @ 0x1] Could not open file : {output}\nav_interleaved_write_frame(): Permission denied\n",
                errno.EACCES,
                folder / "clips",
            ),
            (cut, f"{source}: Permission denied\n", errno.EACCES, source),
            (check, f"[in#0 @ 0x1] Error opening input: Operation not permitted\n{source}\n", errno.EPERM, source),
            (["ffprobe", "-v", "error", source], f"{source}: Permission denied\n", errno.EACCES, source),
        ):
            with self.subTest(stderr):
                refused = self.refusal(args, stderr)
                self.assertEqual((code, str(name)), (refused.errno, refused.filename))

    def test_a_refusal_that_names_no_file_stays_a_failure_of_the_media(self):
        for stderr in ("[abc @ 0x1] key: Permission denied\n", "x: Permission denied by the codec\n", ""):
            failure = subprocess.CalledProcessError(1, ["ffmpeg"], output="", stderr=stderr)
            with (
                self.subTest(stderr),
                patch.object(media.subprocess, "run", side_effect=failure),
                self.assertRaises(ValueError),
            ):
                media.run(["ffmpeg", "-i", "/x/a.mp4", "-f", "null", "-"])

    def test_timeout_expired_has_its_own_message(self):
        with (
            patch.object(media.subprocess, "run", side_effect=subprocess.TimeoutExpired(["ffmpeg"], 180)),
            self.assertRaises(ValueError) as ctx,
        ):
            media.run(["ffmpeg", "-x"])
        self.assertIn("180", str(ctx.exception))
        self.assertNotIn("exit", str(ctx.exception))


class DrawtextCacheTests(unittest.TestCase):
    def setUp(self):
        media._DRAWTEXT.clear()
        # The lifetime covers the whole test; addCleanup does the cleanup.
        self.tmp = tempfile.TemporaryDirectory()  # pylint: disable=consider-using-with
        self.addCleanup(self.tmp.cleanup)
        self.env_patch = patch.dict("os.environ", {"GB_CACHE_DIR": self.tmp.name})
        self.env_patch.start()
        self.addCleanup(self.env_patch.stop)
        # A real file on disk gives drawtext_available() a real, stable mtime to key its
        # cache on, instead of patching Path.stat globally for every Path in the process.
        self.ffmpeg_file = Path(self.tmp.name) / "ffmpeg-bin"
        self.ffmpeg_file.write_bytes(b"x")

    def test_probe_result_is_persisted_to_disk_and_reused(self):
        for name in ("GB_CACHE_DIR", "GETBROLLS_CACHE_DIR"):
            with self.subTest(env=name):
                other = "GETBROLLS_CACHE_DIR" if name == "GB_CACHE_DIR" else "GB_CACHE_DIR"
                media._DRAWTEXT.clear()
                # Both names point at the same tmp dir; clear the leftover disk cache
                # from the previous iteration so each name is probed from scratch.
                media._drawtext_cache_path(str(self.ffmpeg_file)).unlink(missing_ok=True)
                with patch.dict(os.environ, {name: self.tmp.name}):
                    os.environ.pop(other, None)
                    with (
                        patch.object(media, "tool_path", return_value=str(self.ffmpeg_file)),
                        patch.object(media, "run", return_value=" ... drawtext ... ") as run_mock,
                    ):
                        self.assertTrue(media.drawtext_available())
                        self.assertEqual(run_mock.call_count, 1)
                        media._DRAWTEXT.clear()
                        # Second call (new "process") must not re-invoke ffmpeg -filters; reads the disk cache.
                        self.assertTrue(media.drawtext_available())
                        self.assertEqual(run_mock.call_count, 1)

    def test_another_ffmpeg_first_on_the_path_is_probed_again(self):
        """Without a pin the name is only `ffmpeg`: the answer belongs to the file that it resolves to."""
        for filters, expected in ((" ... scale ... ", False), (" ... drawtext ... ", True)):
            folder = Path(self.tmp.name) / f"bin-{expected}"
            folder.mkdir()
            found = folder / "ffmpeg"
            found.write_bytes(b"x")
            media._DRAWTEXT.clear()
            with (
                self.subTest(expected=expected),
                patch.object(media, "tool_path", return_value="ffmpeg"),
                patch("shutil.which", return_value=str(found)),
                patch.object(media, "run", return_value=filters),
            ):
                self.assertEqual(expected, media.drawtext_available())

    def test_probe_failure_records_warning_distinct_from_missing_filter(self):
        event = {"warnings": [], "state_committed": False}
        token = runtime.ACTIVE.set(event)
        try:
            with (
                patch.object(media, "tool_path", return_value=str(self.ffmpeg_file)),
                patch.object(media, "run", side_effect=ValueError("ffmpeg not found")),
            ):
                self.assertFalse(media.drawtext_available())
        finally:
            runtime.ACTIVE.reset(token)
        self.assertTrue(any(w["code"] == "FFMPEG_PROBE_FAILED" for w in event["warnings"]))

    def test_missing_filter_does_not_record_a_warning(self):
        event = {"warnings": [], "state_committed": False}
        token = runtime.ACTIVE.set(event)
        try:
            with (
                patch.object(media, "tool_path", return_value=str(self.ffmpeg_file)),
                patch.object(media, "run", return_value="no such filter here"),
            ):
                self.assertFalse(media.drawtext_available())
        finally:
            runtime.ACTIVE.reset(token)
        self.assertEqual([], event["warnings"])


class RunErrorTests(unittest.TestCase):
    def test_run_dies_with_exit_code_and_stderr_tail(self):
        with (
            contextlib.redirect_stderr(io.StringIO()),
            patch.object(
                subprocess,
                "run",
                side_effect=subprocess.CalledProcessError(7, ["ffmpeg", "x"], output="", stderr="boom detail"),
            ),
            self.assertRaises(ig.CollectError) as ctx,
        ):
            ig.run(["ffmpeg", "x"], quiet=True)
        self.assertIn("ffmpeg failed (exit 7)", exit_message(ctx.exception))
        self.assertIn("boom detail", exit_message(ctx.exception))


class DrawtextProbeFailureNotCachedTests(unittest.TestCase):
    def setUp(self):
        media._DRAWTEXT.clear()
        # The lifetime covers the whole test; addCleanup does the cleanup.
        self.tmp = tempfile.TemporaryDirectory()  # pylint: disable=consider-using-with
        self.addCleanup(self.tmp.cleanup)
        self.env_patch = patch.dict("os.environ", {"GB_CACHE_DIR": self.tmp.name})
        self.env_patch.start()
        self.addCleanup(self.env_patch.stop)
        self.ffmpeg_file = Path(self.tmp.name) / "ffmpeg-bin"
        self.ffmpeg_file.write_bytes(b"x")

    def test_probe_failure_does_not_persist_false_to_disk(self):
        for name in ("GB_CACHE_DIR", "GETBROLLS_CACHE_DIR"):
            with self.subTest(env=name):
                other = "GETBROLLS_CACHE_DIR" if name == "GB_CACHE_DIR" else "GB_CACHE_DIR"
                media._DRAWTEXT.clear()
                # Both names point at the same tmp dir; clear the leftover disk cache
                # from the previous iteration so each name is probed from scratch.
                media._drawtext_cache_path(str(self.ffmpeg_file)).unlink(missing_ok=True)
                with patch.dict(os.environ, {name: self.tmp.name}):
                    os.environ.pop(other, None)
                    with (
                        patch.object(media, "tool_path", return_value=str(self.ffmpeg_file)),
                        patch.object(media, "run", side_effect=ValueError("ffmpeg not found")),
                    ):
                        self.assertFalse(media.drawtext_available())
                    cache_path = media._drawtext_cache_path(str(self.ffmpeg_file))
                    self.assertFalse(cache_path.exists())
                    media._DRAWTEXT.clear()
                    # A later working probe must not be short-circuited by a stale disk cache from the failure.
                    with (
                        patch.object(media, "tool_path", return_value=str(self.ffmpeg_file)),
                        patch.object(media, "run", return_value=" ... drawtext ... "),
                    ):
                        self.assertTrue(media.drawtext_available())


if __name__ == "__main__":
    unittest.main()
