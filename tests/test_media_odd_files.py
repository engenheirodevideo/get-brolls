"""Files that do not say what they hold: two videos, a cover, no length, times that start before or after zero."""

import json
import subprocess
import unittest
from unittest.mock import patch

import _isolation  # noqa: F401  # pylint: disable=unused-import  # isolates GB_HOME before the getbrolls imports
from _media import skip_unless_ffmpeg
from _paths import ROOT  # noqa: F401  # pylint: disable=unused-import  # puts scripts/ on sys.path
from test_media_range import H264, RATE, RangeCase, cell_codes, coded, codes, ffmpeg, frames, numbered, shown_times

from getbrolls import effects, file_type, media

CONFIG = {
    "mode": "gif",
    "frames": 4,
    "width": 64,
    "fps": 10,
    "colors": 32,
    "max_mb": 5,
    "max_seconds": 10,
    "scope": "broll",
}
SIDE, GAP = 480, 10


class OddFileCase(RangeCase):
    def setUp(self):
        super().setUp()
        self.previews = self.root / "previews"
        self.previews.mkdir()

    def preview(self, source, start, end):
        """(codes of the poster, of the cells of the sheet, of the GIF) of a range of a `coded` video."""
        made = media.review_preview(source, self.previews, "p", start, end, CONFIG)
        poster, sheet, gif = (self.root / made[name] for name in ("poster_path", "contact_sheet_path", "gif_path"))
        return codes(poster), cell_codes(sheet, CONFIG["frames"], SIDE, GAP), codes(gif)

    def two_videos(self, name):
        """A file whose second video is larger than the first one, which starts at the number 0."""
        small, large = coded(self.root / "small.mp4"), self.root / "large.mp4"
        ffmpeg("-i", small, "-vf", "scale=256:256:flags=neighbor,negate", *H264, large)
        both = self.root / name
        ffmpeg("-i", small, "-i", large, "-map", "0:v", "-map", "1:v", "-c", "copy", both)
        return both


@skip_unless_ffmpeg
class TwoVideosTests(OddFileCase):
    def test_the_previews_and_the_clip_come_from_the_same_video(self):
        for name in ("two.mp4", "two.mkv", "two.ts"):
            with self.subTest(name=name):
                source = self.two_videos(name)
                poster, cells, gif = self.preview(source, 2, 4)
                clip = codes(self.cut(source, 2, 4))
                self.assertEqual(list(range(20, 40)), clip)
                self.assertEqual([20], poster)
                self.assertEqual([20, 25, 30, 35], cells)
                self.assertEqual(clip, gif)

    def test_the_scan_and_the_small_sheet_too(self):
        source = self.two_videos("two.mp4")
        media.scan_sheet(source, self.previews, "p", 0, 6, 4)
        self.assertEqual([0, 15, 30, 45], cell_codes(self.previews / "p-scan.jpg", 4, 240, 6))
        media.preview(source, self.root / "small.jpg", 0, 4)
        self.assertEqual([0, 10, 20, 30], cell_codes(self.root / "small.jpg", 4, 480, 0, columns=2))

    def test_a_still_reference_shows_that_video(self):
        made = media.image_preview(self.two_videos("two.mp4"), self.previews, "still")
        self.assertEqual([0], codes(self.root / made["poster_path"]))


@skip_unless_ffmpeg
class CoverTests(OddFileCase):
    def cover(self):
        return coded(self.root / "cover.jpg", "-frames:v", "1", "-update", "1")

    def test_a_song_with_a_cover_has_no_video(self):
        for name, codec in (("song.mp3", "libmp3lame"), ("song.m4a", "aac")):
            with self.subTest(name=name):
                song = self.root / name
                picture = (
                    "-i",
                    self.cover(),
                    "-map",
                    "0",
                    "-map",
                    "1",
                    "-c:v",
                    "copy",
                    "-disposition:v",
                    "attached_pic",
                )
                ffmpeg("-f", "lavfi", "-i", "sine=d=3", *picture, "-c:a", codec, song)
                with self.assertRaisesRegex(media.NoVideoError, "has no video"):
                    media.probe(song)

    def test_a_video_with_a_cover_is_the_video(self):
        source = self.root / "with-cover.mp4"
        cover = ("-i", self.cover(), "-map", "0", "-map", "1", "-c", "copy", "-disposition:v:1", "attached_pic")
        ffmpeg("-i", coded(self.root / "a.mp4"), *cover, source)
        self.assertEqual(list(range(10, 20)), codes(self.cut(source, 1, 2)))


@skip_unless_ffmpeg
class CoarseClockTests(OddFileCase):
    """AVI, and some MP4 files, count time in whole frames."""

    def test_a_slow_video_keeps_the_first_picture_of_the_range(self):
        avi, slow = ("-c:v", "mjpeg", "-q:v", "2"), ("-video_track_timescale",)
        for name, rate, codec in (
            ("a.avi", 1, avi),
            ("b.avi", 4, avi),
            ("c.avi", 8, avi),
            ("d.mp4", 1, (*H264, *slow, "1")),
            ("e.mov", 2, (*H264, *slow, "2")),
        ):
            with self.subTest(name=name, rate=rate):
                source = coded(self.root / name, *codec, rate=rate, seconds=20)
                poster, cells, gif = self.preview(source, 10, 14)
                clip = codes(self.cut(source, 10, 14))
                numbers = range(10 * rate, 14 * rate)
                self.assertEqual([10 * rate], poster)
                self.assertEqual([number * rate for number in range(10, 14)], cells)
                self.assertEqual(list(numbers), sorted(set(gif)))
                self.assertEqual(list(numbers), sorted(set(clip)))

    def test_a_first_picture_that_comes_one_frame_late_does_not_shorten_the_clip(self):
        """FFmpeg gives the first picture of an AVI with B-frames one frame after the start of the file."""
        for rate in (1, 2, 4):
            with self.subTest(rate=rate):
                name = self.root / f"b{rate}.avi"
                source = coded(name, "-c:v", "libx264", "-bf", "1", "-qp", "8", rate=rate, seconds=20)
                self.preview(source, 0, 6)
                clip = self.cut(source, 0, 6)
                self.assertAlmostEqual(6, media.probe(clip)["duration_s"], delta=0.1)
                self.assertEqual(0, codes(clip)[0])


@skip_unless_ffmpeg
class TrimmedTests(OddFileCase):
    def test_a_video_trimmed_without_a_new_encoding_is_used_from_its_start(self):
        whole = self.root / "whole.mp4"
        numbered(whole, "-c:v", "libx264", "-g", "40", "-keyint_min", "40", "-sc_threshold", "0", "-qp", "8")
        for name in ("trim.mp4", "trim.mov"):
            source = self.root / name
            ffmpeg("-ss", "3.3", "-i", whole, "-c", "copy", source)
            for start in (0, 0.02, 0.4, 0.9, 5):
                with self.subTest(name=name, start=start):
                    clip = self.cut(source, start, start + 2)
                    shown = frames(clip)
                    self.assertAlmostEqual(33 + start * RATE, shown[0], delta=1)
                    self.assertAlmostEqual(2 * RATE, len(shown), delta=1)


@skip_unless_ffmpeg
class LengthTests(OddFileCase):
    def live(self, seconds=8):
        """A WebM as a browser records it: it does not say how long it is."""
        path = self.root / "live.webm"
        path.write_bytes(
            ffmpeg(
                "-i",
                coded(self.root / "a.mp4", seconds=seconds),
                "-c:v",
                "libvpx",
                "-b:v",
                "2M",
                "-f",
                "webm",
                "-live",
                "1",
                "-",
            )
        )
        return path

    def test_the_length_of_a_recording_that_does_not_say_it_is_measured(self):
        source = self.live()
        said = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "json", source],
            check=True,
            capture_output=True,
        ).stdout
        self.assertEqual({}, json.loads(said)["format"])
        self.assertAlmostEqual(8, media.probe(source)["duration_s"], delta=0.15)

    def test_the_length_of_a_video_stream_without_a_container_is_measured(self):
        for name, codec in (("a.h264", ("libx264",)), ("a.m2v", ("mpeg2video", "-r", "25"))):
            with self.subTest(name=name):
                source = numbered(self.root / name, "-c:v", *codec, sound=False)
                self.assertAlmostEqual(12, media.probe(source)["duration_s"], delta=0.15)

    def test_times_that_start_later_do_not_make_the_video_longer(self):
        for name in ("later.mkv", "later.mp4", "later.ts", "later.webm"):
            with self.subTest(name=name):
                source = self.root / name
                codec = ("-c:v", "libvpx") if name.endswith(".webm") else ("-c", "copy")
                ffmpeg("-i", coded(self.root / "a.mp4"), *codec, "-output_ts_offset", "5", source)
                self.assertAlmostEqual(6, media.probe(source)["duration_s"], delta=0.15)
                self.assertAlmostEqual(6, shown_times(source)[-1], delta=0.25)

    def test_a_normal_file_is_not_read_to_the_end(self):
        source = coded(self.root / "a.mp4")
        asked, run = [], media.run
        with patch.object(media, "run", side_effect=lambda args, **more: asked.append(args) or run(args, **more)):
            media.probe(source)
        self.assertEqual(1, len(asked))

    def test_a_range_past_the_end_is_refused_also_when_the_record_has_no_length(self):
        source = self.live()
        for start, end in ((7, 10), (20, 23)):
            with (
                self.subTest(start=start),
                self.assertRaisesRegex(ValueError, r"past the end of the video, which has 8\.\d s"),
            ):
                self.preview(source, start, end)

    def test_a_range_long_before_the_first_picture_says_when_the_picture_starts(self):
        source = self.root / "late.mp4"
        delayed = ("-itsoffset", "3", "-i", coded(self.root / "a.mp4"), "-map", "0", "-map", "1")
        ffmpeg("-f", "lavfi", "-i", "sine=d=9", *delayed, "-c:v", "copy", "-c:a", "aac", source)
        for end in (0.9, 1.5, 2.5):
            with self.subTest(end=end), self.assertRaisesRegex(ValueError, "picture of the file starts 3.0 s after"):
                self.preview(source, 0, end)


@skip_unless_ffmpeg
class FolderNameTests(OddFileCase):
    def test_a_percent_sign_in_the_folder_is_only_a_character(self):
        source, photo = coded(self.root / "a.mp4"), coded(self.root / "a.png", "-frames:v", "1", "-update", "1")
        moving = coded(self.root / "moving.gif", "-c:v", "gif")
        for name in ("promo 50%desconto", "Google%20drive", "take %03d", "100%"):
            with self.subTest(name=name):
                folder = self.root / name / "previews"
                folder.mkdir(parents=True)
                here = folder.parent / "photo.png"
                here.write_bytes(photo.read_bytes())
                media.review_preview(source, folder, "video", 0, 2, CONFIG)
                media.scan_sheet(source, folder, "video", 0, 6, 4)
                media.preview(source, folder / "small.jpg", 0, 2)
                media.image_preview(here, folder, "photo")
                media.copy_image(here, folder / "copy.png")
                made = {path.name for path in folder.iterdir()}
                pictures = {"video-poster.jpg", "video-sheet.jpg", "video.gif", "video-scan.jpg", "photo-poster.jpg"}
                self.assertEqual(pictures | {"small.jpg", "copy.png"}, made)
                animation = folder.parent / "moving.gif"
                animation.write_bytes(moving.read_bytes())
                self.assertEqual(6, round(media.probe(animation)["duration_s"]))
                self.assertEqual(list(range(10, 20)), codes(self.cut(animation, 1, 2)))
                animation.unlink()
                (self.root / "clip-moving.gif-1-2.mp4").unlink()

    def test_the_format_of_a_photo_is_said_only_when_its_path_has_a_percent_sign(self):
        """FFmpeg 8 reads `%d` in the path of a photo as the number of a picture, unless it knows the format."""
        photo = coded(self.root / "a.png", "-frames:v", "1", "-update", "1").read_bytes()
        for folder, said in (("50%desconto", ["-f", "png_pipe"]), ("plain", [])):
            with self.subTest(folder=folder), patch.object(effects, "run", wraps=effects.run) as ran:
                here = self.root / folder / "photo.jpg"
                here.parent.mkdir()
                here.write_bytes(photo)
                media.probe(here)
                media.decode_photo(here)
                asked, decoded = (call.args[0] for call in ran.call_args_list)
                self.assertEqual(["json", *said, str(here)], asked[-2 - len(said) :])
                self.assertEqual([*said, "-i", str(here)], decoded[decoded.index("-i") - len(said) :][: 2 + len(said)])


@skip_unless_ffmpeg
class PhotoTests(OddFileCase):
    def poster(self, source):
        """The brightness of the middle and of the corner of the poster of a photo."""
        made = self.root / media.image_preview(source, self.previews, "photo")["poster_path"]
        dots = ffmpeg("-i", made, "-vf", "scale=64:64,format=gray", "-f", "rawvideo", "-")
        return dots[32 * 64 + 32], dots[0]

    def logo(self, name, color, *codec):
        path = self.root / name
        square = "geq=r='r(X,Y)':g='g(X,Y)':b='b(X,Y)':a='255*between(X,16,47)*between(Y,16,47)'"
        shape = f"color=c={color}:s=64x64,format=rgba,{square}"
        ffmpeg("-f", "lavfi", "-i", shape, "-frames:v", "1", "-update", "1", *codec, path)
        return path

    def test_a_transparent_logo_can_be_seen_whatever_its_color(self):
        for name, codec in (("a.png", ()), ("b.tif", ())):
            for color, bright in (("black", 0), ("white", 255)):
                with self.subTest(name=name, color=color):
                    middle, corner = self.poster(self.logo(f"{color}-{name}", color, *codec))
                    self.assertAlmostEqual(bright, middle, delta=12)
                    self.assertAlmostEqual(128, corner, delta=12)

    def test_a_photo_without_transparency_keeps_its_picture(self):
        opaque = self.root / "opaque.png"
        ffmpeg("-f", "lavfi", "-i", "color=c=0x404040:s=64x64,format=rgb24", "-frames:v", "1", "-update", "1", opaque)
        middle, corner = self.poster(opaque)
        self.assertAlmostEqual(0x40, middle, delta=6)
        self.assertEqual(middle, corner)

    def test_a_gif_or_a_video_with_one_picture_says_to_save_it_as_a_photo(self):
        for name in ("still.gif", "still.mp4"):
            with self.subTest(name=name):
                still = coded(self.root / name, "-frames:v", "1")
                with self.assertRaisesRegex(ValueError, "only one picture.*PNG or JPG"):
                    media.check_whole(still, media.probe(still))
        moving = coded(self.root / "moving.gif", "-frames:v", "2")
        media.check_whole(moving, media.probe(moving))


def webp(*chunks):
    body = b"WEBP" + b"".join(
        kind + len(content).to_bytes(4, "little") + content + b"\0" * (len(content) % 2) for kind, content in chunks
    )
    return b"RIFF" + len(body).to_bytes(4, "little") + body


class CutWebpTests(RangeCase):
    def test_an_animated_webp_without_its_end_is_cut_short(self):
        frame = (b"ANMF", b"\x07" * 41)
        whole = webp((b"VP8X", b"\x02" * 10), (b"ANIM", b"\x01" * 6), frame, frame, frame)
        path = self.root / "a.webp"
        for size, short in ((len(whole), False), (len(whole) - 9, True), (len(whole) // 2, True)):
            with self.subTest(size=size):
                path.write_bytes(whole[:size])
                self.assertEqual(short, file_type.cut_short(path))


if __name__ == "__main__":
    unittest.main()
