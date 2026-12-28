"""media.py: refusals and simulated ffmpeg/ffprobe failures, without depending on an installed ffmpeg."""

import json
import os
import struct
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import _isolation  # noqa: F401  # pylint: disable=unused-import  # isolates GB_HOME before the getbrolls imports
import _logs
from _media import mark_hdr, skip_unless_ffmpeg, synth_image, synth_video
from _paths import ROOT  # noqa: F401  # pylint: disable=unused-import  # puts scripts/ on sys.path

from getbrolls import media, rules, social


class TempCase(unittest.TestCase):
    def setUp(self):
        # The life cycle covers the whole test; the cleanup is done through addCleanup.
        tmp = tempfile.TemporaryDirectory()  # pylint: disable=consider-using-with
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)


class RunFailureTests(unittest.TestCase):
    def test_an_oserror_from_the_tool_becomes_a_media_failure_and_is_logged(self):
        with (
            patch.object(media.effects, "run", side_effect=PermissionError("no permission")),
            self.assertLogs("getbrolls.media", level="WARNING") as cm,
            self.assertRaisesRegex(ValueError, "Media failure") as raised,
        ):
            media.run(["ffprobe", "-version"], op="probe")
        self.assertIsInstance(raised.exception.__cause__, PermissionError)
        event = _logs.events(cm.output, "subprocess")[0]
        self.assertEqual(
            ("ffprobe", "probe", "error", None), (event["tool"], event["op"], event["status"], event["exit"])
        )


class DrawtextCacheEdgeTests(TempCase):
    def setUp(self):
        super().setUp()
        media._DRAWTEXT.clear()
        self.addCleanup(media._DRAWTEXT.clear)
        env = patch.dict(os.environ, {"GB_CACHE_DIR": str(self.root / "cache")})
        env.start()
        self.addCleanup(env.stop)
        self.ffmpeg = self.root / "ffmpeg-bin"
        self.ffmpeg.write_bytes(b"x")

    def test_a_corrupt_disk_cache_is_ignored_and_replaced_by_a_fresh_probe(self):
        cache = media._drawtext_cache_path(str(self.ffmpeg))
        cache.parent.mkdir(parents=True)
        cache.write_text("{ not json", encoding="utf-8")
        with (
            patch.object(media, "tool_path", return_value=str(self.ffmpeg)),
            patch.object(media, "run", return_value=" ... drawtext ... ") as run_mock,
        ):
            self.assertTrue(media.drawtext_available())
        run_mock.assert_called_once()
        self.assertTrue(json.loads(cache.read_text(encoding="utf-8"))["available"])

    def test_a_cache_that_cannot_be_written_still_returns_the_probe_answer(self):
        with (
            patch.object(media, "tool_path", return_value=str(self.ffmpeg)),
            patch.object(media, "run", return_value=" ... scale ... "),
            patch.object(media.effects, "mkdir", side_effect=PermissionError("read-only")),
        ):
            self.assertFalse(media.drawtext_available())
        self.assertFalse(media._drawtext_cache_path(str(self.ffmpeg)).exists())
        self.assertFalse(media._DRAWTEXT[str(self.ffmpeg)])

    def test_an_ffmpeg_that_cannot_be_inspected_still_gets_a_cache_key(self):
        missing = self.root / "does-not-exist"
        path = media._drawtext_cache_path(str(missing))
        self.assertTrue(path.name.startswith("drawtext-"))
        self.assertEqual(path, media._drawtext_cache_path(str(missing)))
        self.assertNotEqual(path, media._drawtext_cache_path(str(self.ffmpeg)))


class FindFontTests(TempCase):
    def test_a_pinned_font_file_is_returned_resolved(self):
        font = self.root / "font.ttf"
        font.write_bytes(b"ttf")
        with (
            patch.dict(os.environ, {"GB_FONT_FILE": str(font)}),
            self.assertLogs("getbrolls.media", level="DEBUG") as cm,
        ):
            found = media.find_font()
        self.assertEqual(str(font.resolve()), found)
        event = _logs.events(cm.output, "font")[0]
        self.assertEqual(("True", "env"), (event["found"], event["source"]))

    def test_a_pinned_font_that_does_not_exist_is_refused(self):
        with (
            patch.dict(os.environ, {"GB_FONT_FILE": str(self.root / "gone.ttf")}),
            self.assertRaisesRegex(ValueError, "GB_FONT_FILE"),
        ):
            media.find_font()

    def test_the_first_existing_system_font_is_used_when_nothing_is_pinned(self):
        font = self.root / "system.ttf"
        font.write_bytes(b"ttf")
        with (
            patch.dict(os.environ, {"GB_FONT_FILE": ""}),
            patch.object(media, "DEFAULT_FONTS", (str(self.root / "missing.ttf"), str(font))),
        ):
            self.assertEqual(str(font.resolve()), media.find_font())


def with_orientation(jpeg, orientation):
    """The same JPEG with an EXIF block that has only the orientation mark."""
    entry = struct.pack(">HHIHH", 0x0112, 3, 1, orientation, 0)
    exif = b"Exif\0\0MM\0*" + struct.pack(">IH", 8, 1) + entry + bytes(4)
    return jpeg[:2] + b"\xff\xe1" + struct.pack(">H", len(exif) + 2) + exif + jpeg[2:]


class ProbeAndCutRefusalTests(TempCase):
    def test_probe_refuses_a_file_without_a_video_stream(self):
        audio_only = json.dumps({"streams": [{"codec_type": "audio"}], "format": {"duration": "3"}})
        with patch.object(media, "run", return_value=audio_only), self.assertRaisesRegex(ValueError, "has no video"):
            media.probe(self.root / "a.m4a")

    def test_probe_refuses_a_picture_or_video_without_dimensions(self):
        """ffprobe accepts a broken picture by its extension and reports 0x0, with exit 0."""
        for size in ({"width": 0, "height": 0}, {"width": 640, "height": 0}, {}):
            stream = {"codec_type": "video", "avg_frame_rate": "25/1", **size}
            answer = json.dumps({"streams": [stream], "format": {"duration": "0.04"}})
            with (
                self.subTest(size=size),
                patch.object(media, "run", return_value=answer),
                self.assertRaisesRegex(ValueError, "cannot be read"),
            ):
                media.probe(self.root / "a.jpg")

    @skip_unless_ffmpeg
    def test_probe_names_the_transfer_of_an_hdr_file_and_says_nothing_about_sdr(self):
        sdr = self.root / "sdr.mp4"
        synth_video(sdr, duration=1)
        self.assertNotIn("color_transfer", media.probe(sdr))
        for transfer in media.HDR_TRANSFERS:
            with self.subTest(transfer=transfer):
                marked = self.root / f"{transfer}.mp4"
                mark_hdr(sdr, marked, transfer)
                self.assertEqual(transfer, media.probe(marked)["color_transfer"])

    @skip_unless_ffmpeg
    def test_probe_reads_the_size_of_a_photo_with_an_orientation_mark_as_people_see_it(self):
        photo = self.root / "photo.jpg"
        synth_image(photo, size="64x32")
        self.assertEqual((64, 32), (media.probe(photo)["width"], media.probe(photo)["height"]))
        for orientation, expected in ((1, (64, 32)), (3, (64, 32)), (6, (32, 64)), (8, (32, 64))):
            with self.subTest(orientation=orientation):
                turned = self.root / f"turned-{orientation}.jpg"
                turned.write_bytes(with_orientation(photo.read_bytes(), orientation))
                found = media.probe(turned)
                self.assertEqual(expected, (found["width"], found["height"]))

    @skip_unless_ffmpeg
    def test_cut_of_a_transport_stream_has_the_whole_range(self):
        """In MPEG-TS a seek at the input lands after the keyframe, and the start of the range was lost."""
        source, stream = self.root / "camera.mp4", self.root / "camera.mts"
        synth_video(source, duration=20, rate=25, pattern="testsrc2")
        remux = ["ffmpeg", "-v", "error", "-i", str(source), "-c", "copy", "-f", "mpegts", str(stream)]
        subprocess.run(remux, check=True)
        for start in (0.5, 3.4, 11):
            with self.subTest(start=start):
                final = self.root / f"final-{start}.mp4"
                media.cut(stream, final, start, start + 3)
                self.assertAlmostEqual(3, media.probe(final)["duration_s"], delta=0.05)

    @skip_unless_ffmpeg
    def test_cut_of_every_mpeg_file_of_a_camera_or_a_dvd_has_the_whole_range(self):
        """A program stream (.mpg, .vob) loses the start of the range in the same way as a transport stream."""
        source, program = self.root / "camera.mp4", self.root / "camera.mpg"
        synth_video(source, duration=12, rate=25, pattern="testsrc2")
        convert = ["ffmpeg", "-v", "error", "-i", str(source), "-c:v", "mpeg2video", "-g", "50", str(program)]
        subprocess.run(convert, check=True)
        transport = self.root / "camera.ts"
        remux = ["ffmpeg", "-v", "error", "-i", str(source), "-c", "copy", "-f", "mpegts", str(transport)]
        subprocess.run(remux, check=True)
        for original, suffixes in ((program, (".mpg", ".mpeg", ".vob", ".mod")), (transport, (".m2t", ".tod"))):
            for suffix in suffixes:
                with self.subTest(suffix=suffix):
                    named = self.root / f"named{suffix}"
                    named.write_bytes(original.read_bytes())
                    final = self.root / f"final{suffix}.mp4"
                    media.cut(named, final, 4.6, 7.6)
                    self.assertAlmostEqual(3, media.probe(final)["duration_s"], delta=0.05)

    @skip_unless_ffmpeg
    def test_the_previews_of_a_transport_stream_show_the_same_frames_as_the_mp4(self):
        source, stream = self.root / "camera.mp4", self.root / "camera.m2ts"
        synth_video(source, duration=40, rate=10, pattern="testsrc2")
        remux = ["ffmpeg", "-v", "error", "-i", str(source), "-c", "copy", "-f", "mpegts", str(stream)]
        subprocess.run(remux, check=True)
        settings = {"mode": "gif", "frames": 4, "width": 160, "fps": 5, "colors": 32, "max_mb": 5, "max_seconds": 15}
        made = {}
        for path in (source, stream):
            folder = self.root / path.suffix[1:] / "previews"
            folder.mkdir(parents=True)
            media.review_preview(path, folder, "shot", 34, 37, settings)
            media.scan_sheet(path, folder, "shot", 33, 6, frames=4)
            media.preview(path, folder / "grid.jpg", 34, 37)
            made[path.suffix] = {found.name: found.read_bytes() for found in sorted(folder.iterdir())}
        self.assertEqual(5, len(made[".mp4"]), sorted(made[".mp4"]))
        for name, content in made[".mp4"].items():
            with self.subTest(name=name):
                self.assertEqual(content, made[".m2ts"][name])

    def test_cut_refuses_to_overwrite_an_existing_file(self):
        dst = self.root / "final.mp4"
        dst.write_bytes(b"original")
        with patch.object(media, "run") as run_mock, self.assertRaisesRegex(ValueError, "already exists"):
            media.cut(self.root / "src.mp4", dst, 1, 3)
        run_mock.assert_not_called()
        self.assertEqual(b"original", dst.read_bytes())

    def test_cut_refuses_a_duration_that_does_not_match_the_interval_and_leaves_nothing(self):
        dst = self.root / "final.mp4"
        probed = {"duration_s": 9.0, "width": 160, "height": 90, "fps": 10.0}
        with (
            patch.object(media, "run") as run_mock,
            patch.object(media, "probe", return_value=probed),
            self.assertRaisesRegex(ValueError, "The duration of the cut"),
        ):
            media.cut(self.root / "src.mp4", dst, 1, 3)
        self.assertEqual(["cut", "decode_check"], [call.kwargs["op"] for call in run_mock.call_args_list])
        self.assertEqual([], list(self.root.iterdir()))

    def test_preview_fails_when_ffmpeg_wrote_no_image(self):
        dst = self.root / "prev.jpg"
        with patch.object(media, "run"), self.assertRaisesRegex(ValueError, "Could not create the preview"):
            media.preview(self.root / "src.mp4", dst, 0, 2)
        self.assertFalse(dst.exists())


@skip_unless_ffmpeg
class RotatedVideoTests(TempCase):
    """A phone stores a vertical video lying down, with a rotation mark: the size is the one that people see."""

    # Display matrix of the MP4 track header (cos, sin, -sin, cos in 16.16) for each quarter turn.
    TURNS = ((0, (1, 0, 0, 1)), (90, (0, 1, -1, 0)), (180, (-1, 0, 0, -1)), (270, (0, -1, 1, 0)))

    def rotated(self, turn, matrix):
        """A 160x90 video with the rotation mark written in its track header."""
        path = self.root / f"turned-{turn}.mp4"
        synth_video(path, size="160x90", duration=1)
        data = bytearray(path.read_bytes())
        a, b, c, d = (value * 0x10000 for value in matrix)
        start = data.index(b"tkhd") + 44  # name, version, times, track, duration, layer and volume come before it
        data[start : start + 36] = struct.pack(">9i", a, b, 0, c, d, 0, 0, 0, 0x40000000)
        path.write_bytes(data)
        return path

    def test_the_size_and_the_format_report_follow_the_rotation_mark(self):
        for turn, matrix in self.TURNS:
            with self.subTest(turn=turn):
                upright = turn in (90, 270)
                source = self.rotated(turn, matrix)
                found = media.probe(source)
                self.assertEqual((90, 160) if upright else (160, 90), (found["width"], found["height"]))
                fitting = "reels" if upright else "horizontal"
                for video_format in ("reels", "horizontal"):
                    fit = rules.format_report({"media": found}, {"video_format": video_format})["fit"]
                    self.assertEqual("matches" if video_format == fitting else "needs_layout_review", fit)
                output = self.root / f"cut-{turn}.mp4"
                media.cut(source, output, 0, 1)
                final = media.probe(output)
                self.assertEqual((found["width"], found["height"]), (final["width"], final["height"]))


@skip_unless_ffmpeg
class CutSizeTests(TempCase):
    """H.264 in 4:2:0 needs even sizes: an odd source loses one line or column instead of failing after the approval."""

    CUTS = (("cut", media.cut), ("cut_local", social.cut_local))

    def test_an_odd_source_is_cut_to_the_even_size_below(self):
        for size, expected in (("161x91", (160, 90)), ("161x90", (160, 90)), ("160x91", (160, 90))):
            source = self.root / f"{size}.mp4"
            # 4:4:4 accepts an odd size with the encoder that every FFmpeg of the suite has.
            pattern = f"testsrc=size={size}:duration=2:rate=10"
            made = ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", pattern, "-c:v", "libx264", "-pix_fmt", "yuv444p"]
            subprocess.run([*made, str(source)], check=True)
            for name, cut in self.CUTS:
                with self.subTest(size=size, cut=name):
                    output = self.root / f"{size}-{name}.mp4"
                    cut(source, output, 0, 1)
                    found = media.probe(output)
                    self.assertEqual(expected, (found["width"], found["height"]))

    def test_an_even_source_keeps_its_size(self):
        source = self.root / "source.mp4"
        synth_video(source, size="90x160", duration=2)
        for name, cut in self.CUTS:
            with self.subTest(cut=name):
                output = self.root / f"even-{name}.mp4"
                cut(source, output, 0, 1)
                found = media.probe(output)
                self.assertEqual((90, 160), (found["width"], found["height"]))


class ScanSheetRefusalTests(TempCase):
    def test_scan_refuses_a_span_of_zero(self):
        with patch.object(media, "run") as run_mock, self.assertRaisesRegex(ValueError, "known duration"):
            media.scan_sheet(self.root / "src.mp4", self.root / "previews", "x", 0, 0)
        run_mock.assert_not_called()

    def test_scan_fails_when_ffmpeg_wrote_no_sheet_and_leaves_no_file(self):
        directory = self.root / "previews"
        with patch.object(media, "run"), self.assertRaisesRegex(ValueError, "Could not scan the video"):
            media.scan_sheet(self.root / "src.mp4", directory, "x", 0, 30)
        self.assertEqual([], list(directory.iterdir()))


class SniffAndCopyImageTests(TempCase):
    def test_sniff_suffix_gives_the_default_when_the_file_cannot_be_read(self):
        self.assertEqual(".bin", media.sniff_suffix(self.root / "does-not-exist", ".bin"))

    def test_sniff_suffix_recognises_webp_by_content(self):
        path = self.root / "file-without-extension"
        path.write_bytes(b"RIFF\x00\x00\x00\x00WEBPVP8 ")
        self.assertEqual(".webp", media.sniff_suffix(path, ".bin"))

    def test_copy_image_refuses_to_overwrite_an_existing_file(self):
        src = self.root / "src.png"
        src.write_bytes(b"new")
        dst = self.root / "dst.png"
        dst.write_bytes(b"old")
        with self.assertRaisesRegex(ValueError, "already exists"):
            media.copy_image(src, dst)
        self.assertEqual(b"old", dst.read_bytes())

    def test_copy_image_refuses_a_copy_that_differs_from_the_original(self):
        src = self.root / "src.png"
        src.write_bytes(b"original")
        dst = self.root / "dst.png"

        def corrupting_copy(source, target):
            Path(target).write_bytes(Path(source).read_bytes() + b"?")

        with (
            patch.object(media.effects, "copy_file", corrupting_copy),
            patch.object(media, "probe"),
            patch.object(media, "run"),
            self.assertRaisesRegex(ValueError, "does not match the original"),
        ):
            media.copy_image(src, dst)
        self.assertFalse(dst.exists())
        self.assertEqual(b"original", src.read_bytes())


if __name__ == "__main__":
    unittest.main()
