"""The range of a clip and of its previews, compared frame by frame with the source, in many kinds of file."""

import bisect
import itertools
import json
import math
import subprocess
import tempfile
import unittest
from pathlib import Path
from typing import ClassVar
from unittest.mock import patch

import _isolation  # noqa: F401  # pylint: disable=unused-import  # isolates GB_HOME before the getbrolls imports
from _media import skip_unless_ffmpeg, synth_video
from _paths import ROOT  # noqa: F401  # pylint: disable=unused-import  # puts scripts/ on sys.path

from getbrolls import file_type, media, social, source_clock

RATE = 10
# The brightness of each frame is its number: 20, 21, 22... (it starts again after 200 frames).
NUMBERED = "color=c=black:s=64x64:r={rate}:d={seconds},format=yuv420p,geq=lum='20+mod(N,200)':cb=128:cr=128"
H264 = ("-c:v", "libx264", "-g", "250", "-bf", "3", "-sc_threshold", "0", "-qp", "8")


def ffmpeg(*args):
    return subprocess.run(
        ["ffmpeg", "-nostdin", "-y", "-v", "error", *map(str, args)], check=True, capture_output=True
    ).stdout


def numbered(path, *codec, seconds=12, rate=RATE, sound=True):
    """A video whose frames carry their number."""
    tone = ("-f", "lavfi", "-i", f"sine=d={seconds}") if sound else ()
    ffmpeg("-f", "lavfi", "-i", NUMBERED.format(rate=rate, seconds=seconds), *tone, *codec, path)
    return path


def frames(path):
    """The number of every frame of a clip, from the brightness of its first pixel."""
    planes = ffmpeg("-i", path, "-map", "0:v:0", "-vf", "scale=2:2,format=yuv420p", "-f", "rawvideo", "-")
    return [planes[at] - 20 for at in range(0, len(planes), 6)]


def picture_of(path):
    """(start, duration) of the picture of a clip."""
    shown = "stream=start_time,duration"
    asked = ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", shown, "-of", "json", str(path)]
    stream = json.loads(subprocess.run(asked, check=True, capture_output=True).stdout)["streams"][0]
    return float(stream["start_time"]), float(stream["duration"])


def cell(path, at, across, down):
    """The number of the frame in one cell of a contact sheet."""
    found = media.probe(path)
    width, height = found["width"], found["height"]
    x, y = int((at % across + 0.5) * width / across), int((at // across + 0.5) * height / down)
    dot = ffmpeg("-i", path, "-vf", f"crop=2:2:{x}:{y},format=gray", "-frames:v", "1", "-f", "rawvideo", "-")[0]
    # A JPG uses the whole scale from 0 to 255, and a video goes from 16 to 235.
    return round(dot * 219 / 255 + 16) - 20


# The number of each frame in 16 squares, white for a bit that is 1: exact after any compression.
WHITE = 127
CODED = "color=c=black:s=64x64:r={rate}:d={seconds},format=yuv420p,geq=lum='{squares}':cb=128:cr=128"
SQUARES = "if(bitand(N,pow(2,floor(X/16)+4*floor(Y/16))),235,16)"


def coded(path, *codec, rate: float | str = RATE, seconds=6.0, choose=""):
    """A video whose frames carry their exact number; `choose` leaves some of them out."""
    shown = CODED.format(rate=rate, seconds=seconds, squares=SQUARES) + choose
    ffmpeg("-f", "lavfi", "-i", shown, "-fps_mode", "passthrough", *(codec or H264), path)
    return path


def codes(path):
    """The number of every frame of a `coded` video."""
    small = "scale=4:4:flags=area,format=gray"
    dots = ffmpeg("-i", path, "-map", "0:v:0", "-fps_mode", "passthrough", "-vf", small, "-f", "rawvideo", "-")
    frames_of = (dots[at : at + 16] for at in range(0, len(dots), 16))
    return [sum((dot > WHITE) << bit for bit, dot in enumerate(frame)) for frame in frames_of]


def cell_codes(path, count, side, gap, columns=4):
    """The number of the frame in each cell of a sheet of a `coded` video, with `columns` columns of `side` pixels."""
    dots = ffmpeg("-i", path, "-vf", "format=gray", "-f", "rawvideo", "-")
    columns, square = min(columns, count), side // 4
    width = columns * (side + gap) + gap
    # The title is above the cells when this FFmpeg can write text.
    title = len(dots) // width - (math.ceil(count / columns) * (side + gap) + gap)
    found = []
    for at in range(count):
        left, top = (gap + place * (side + gap) + square // 2 for place in (at % columns, at // columns))
        top += title
        places = ((top + bit // 4 * square) * width + left + bit % 4 * square for bit in range(16))
        found.append(sum((dots[place] > WHITE) << bit for bit, place in enumerate(places)))
    return found


def shown_times(path):
    """When each frame of a video begins, counted from the start of the file, as FFmpeg counts it."""
    asked = "frame=best_effort_timestamp_time:format=start_time"
    args = ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", asked, "-of", "json", str(path)]
    found = json.loads(subprocess.run(args, check=True, capture_output=True).stdout)
    start = float(found["format"]["start_time"])
    return [float(frame["best_effort_timestamp_time"]) - start for frame in found["frames"]]


class RangeCase(unittest.TestCase):
    def setUp(self):
        # The life cycle covers the whole test; the cleanup is done through addCleanup.
        tmp = tempfile.TemporaryDirectory()  # pylint: disable=consider-using-with
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def cut(self, source, start, end):
        clip = self.root / f"clip-{source.name}-{start}-{end}.mp4"
        media.cut(source, clip, start, end)
        return clip

    def assert_range(self, source, start, end, *, slack=0):
        """The clip of `source` has the frames of `[start, end]` in order, from its first instant."""
        clip = self.cut(source, start, end)
        shown = frames(clip)
        first = round(start * RATE)
        self.assertAlmostEqual(first, shown[0], delta=slack + 1, msg=str(shown))
        self.assertAlmostEqual(round((end - start) * RATE), len(shown), delta=1, msg=str(shown))
        for before, after in itertools.pairwise(shown):
            self.assertAlmostEqual(before + 1, after, delta=1, msg=str(shown))
        self.assertLessEqual(picture_of(clip)[0], 0.1)


@skip_unless_ffmpeg
class ContentNotNameTests(RangeCase):
    def test_mpeg_content_with_any_name_keeps_the_whole_range(self):
        transport = numbered(self.root / "a.ts", *H264, "-c:a", "aac")
        program = numbered(self.root / "a.mpg", "-c:v", "mpeg2video", "-g", "250", "-r", "25", "-q:v", "2")
        for source, names in ((transport, ("a.mp4", "a.mkv", "a")), (program, ("b.mp4", "b.m2p", "b.vro"))):
            for name in names:
                with self.subTest(name=name):
                    named = self.root / name
                    named.write_bytes(source.read_bytes())
                    start, length = picture_of(self.cut(named, 4.6, 7.6))
                    self.assertLessEqual(start, 0.1)
                    self.assertAlmostEqual(3, length, delta=0.15)

    def test_the_first_frame_of_mpeg_content_named_mp4_is_the_one_asked_for(self):
        named = self.root / "camera.mp4"
        numbered(named, *H264, "-c:a", "aac", "-f", "mpegts")
        for start in (0, 0.5, 4.6, 11):
            with self.subTest(start=start):
                self.assert_range(named, start, start + 1)

    def test_an_mp4_named_like_a_camera_file_is_cut_in_the_same_way(self):
        named = self.root / "camera.mts"
        numbered(named, *H264, "-f", "mp4")
        self.assert_range(named, 4.6, 7.6)

    def test_avi_and_flv_from_the_start(self):
        # In an AVI with B-frames FFmpeg itself places the pictures one or two frames later than the file says.
        avi = numbered(self.root / "a.avi", "-c:v", "mpeg4", "-bf", "2", "-g", "250", "-q:v", "2")
        flv = numbered(self.root / "a.flv", *H264, "-ar", "44100")
        for source in (avi, flv):
            for start in (0, 0.1, 2):
                with self.subTest(source=source.name, start=start):
                    self.assert_range(source, start, start + 3, slack=2)

    def test_a_keyframe_far_from_the_range_is_still_found(self):
        source = numbered(self.root / "long.ts", *("-c:v", "libx264", "-g", "1000", "-sc_threshold", "0"), seconds=45)
        shown = frames(self.cut(source, 39, 40))
        self.assertAlmostEqual(190, shown[0], delta=1)
        self.assertEqual(10, len(shown))

    def test_the_preview_and_the_clip_show_the_same_moment_when_another_stream_starts_first(self):
        # FFmpeg counts the time of an MPEG from the first stream that the command uses.
        early = ("-f", "lavfi", "-i", "sine=d=12"), ("-f", "lavfi", "-i", f"color=c=red:s=64x64:r={RATE}:d=12")
        picture = ("-itsoffset", "2", "-f", "lavfi", "-i", NUMBERED.format(rate=RATE, seconds=10))
        (self.root / "previews").mkdir()
        for name, other in (("sound.ts", early[0]), ("unused.ts", early[1])):
            source = self.root / name
            ffmpeg(*other, *picture, "-map", "1:v", "-map", "0", *H264, "-c:a", "aac", source)
            for start in (2.5, 6):
                with self.subTest(name=name, start=start):
                    shown = frames(self.cut(source, start, start + 2))
                    self.assertAlmostEqual((start - 2) * RATE, shown[0], delta=1)
                    media.review_preview(
                        source, self.root / "previews", "a", start, start + 2, PreviewLookTests.SETTINGS
                    )
                    poster = cell(self.root / "previews/a-poster.jpg", 0, 1, 1)
                    self.assertAlmostEqual((start - 2) * RATE, poster, delta=1)
            with self.subTest(name=name, scan=True):
                made = media.scan_sheet(source, self.root / "previews", "a", 0, 12, frames=4)
                # Before 2 s there is no picture: the first cell has the first one, and its time.
                self.assertEqual([2, 3, 6, 9], [round(at, 1) for at in made["frame_times_s"]])
                shown = [cell(self.root / "previews/a-scan.jpg", at, 4, 1) for at in range(1, 4)]
                for wanted, found in zip((10, 40, 70), shown, strict=True):
                    self.assertAlmostEqual(wanted, found, delta=1)

    def test_a_picture_that_starts_a_little_late_keeps_its_time_in_the_sheet(self):
        (self.root / "previews").mkdir()
        for name in ("late.ts", "late.mkv"):
            with self.subTest(name=name):
                source = self.root / name
                late = ("-itsoffset", "0.4", "-f", "lavfi", "-i", NUMBERED.format(rate=RATE, seconds=6))
                ffmpeg("-f", "lavfi", "-i", "sine=d=6", *late, "-map", "1:v", "-map", "0:a", *H264, source)
                media.review_preview(source, self.root / "previews", "a", 0, 4, PreviewLookTests.SETTINGS)
                sheet = self.root / "previews/a-sheet.jpg"
                for at, wanted in ((1, 6), (2, 16), (3, 26)):
                    self.assertAlmostEqual(wanted, cell(sheet, at, 4, 1), delta=1)

    def test_a_raw_video_stream_without_times_is_read_from_its_start(self):
        ffmpeg("-f", "lavfi", "-i", NUMBERED.format(rate=25, seconds=6), *H264, self.root / "raw.h264")
        shown = frames(self.cut(self.root / "raw.h264", 3, 4))
        self.assertEqual((75, 25), (shown[0], len(shown)))

    def test_a_64_bit_size_at_the_start_of_an_mp4_is_not_a_raw_stream(self):
        (self.root / "a").write_bytes(b"\0\0\0\x01mdat" + bytes(24))
        self.assertEqual("indexed", file_type.container(self.root / "a"))

    def test_a_range_from_zero_has_no_seek(self):
        source = numbered(self.root / "a.mp4", *H264, seconds=2)
        real = media.run
        with patch.object(media, "run", side_effect=real) as calls:
            self.cut(source, 0, 1)
        (encoder,) = [call.args[0] for call in calls.call_args_list if call.kwargs["op"] == "cut"]
        self.assertNotIn("-ss", encoder)

    def test_a_start_that_python_writes_with_an_exponent_is_accepted(self):
        source = numbered(self.root / "a.mp4", *H264, seconds=2)
        self.assertEqual(0, frames(self.cut(source, 0.00001, 1))[0])


@skip_unless_ffmpeg
class HeldFrameTests(RangeCase):
    """Slides and screen recordings: one frame stays on screen for seconds, and a range may start in the middle."""

    def slides(self, name, *extra):
        """One new picture per second, stored with one frame each."""
        return numbered(self.root / name, *H264, *extra, rate=1)

    def test_the_picture_on_screen_at_the_start_opens_the_clip(self):
        for name in ("slides.mp4", "slides.mkv", "slides.ts"):
            with self.subTest(name=name):
                clip = self.cut(self.slides(name), 3.5, 6.2)
                start, length = picture_of(clip)
                self.assertLessEqual(start, 0.05)
                self.assertAlmostEqual(2.7, length, delta=0.1)
                shown = frames(clip)
                self.assertEqual([3, 4, 5, 6], sorted(set(shown)))
                self.assertAlmostEqual(15, shown.count(3), delta=2)
                self.assertAlmostEqual(30, shown.count(4), delta=2)

    def test_no_picture_from_outside_the_range_enters_the_clip(self):
        """A frame of the clip has what is on screen at its time, not the picture that begins after the range."""
        slides = coded(self.root / "slides.mp4", rate=1)
        for start, end, wanted in ((3.01, 5, {3, 4}), (3, 5, {3, 4}), (2.01, 4.5, {2, 3, 4})):
            with self.subTest(start=start, end=end):
                self.assertEqual(wanted, set(codes(self.cut(slides, start, end))))
        # A phone or a screen recorder: 30 frames per second, and some of them are not there.
        some = ",select='not(between(mod(n,30),20,24))'"
        phone = coded(self.root / "phone.mp4", rate=30, choose=some)
        for first in (12, 7, 90):
            with self.subTest(first=first):
                self.assertEqual(first, codes(self.cut(phone, round(first / 30, 6), first / 30 + 1.2))[0])

    def test_a_range_inside_one_picture_is_that_picture(self):
        for start in (4.3, 11.2):
            with self.subTest(start=start):
                self.assertEqual({int(start)}, set(frames(self.cut(self.slides(f"s{start}.mp4"), start, start + 0.5))))

    def test_the_previews_show_the_picture_that_is_on_screen(self):
        previews = self.root / "previews"
        previews.mkdir()
        settings = {"mode": "gif", "frames": 4, "width": 64, "fps": 5, "colors": 64, "max_mb": 5, "max_seconds": 15}
        with patch.object(media, "drawtext_available", return_value=False):
            made = media.review_preview(self.slides("slides.mp4"), previews, "x", 3.5, 6.5, settings)
        # 3.5, 4.25, 5.0 and 5.75 s.
        sheet = self.root / made["contact_sheet_path"]
        self.assertEqual([3, 4, 5, 5], [cell(sheet, at, 4, 1) for at in range(4)])
        self.assertEqual(3, cell(self.root / made["poster_path"], 0, 1, 1))
        scan = media.scan_sheet(self.slides("scan.mp4"), previews, "x", 3.5, 8, frames=4)
        shown = [cell(self.root / scan["scan_path"], at, 4, 1) for at in range(4)]
        self.assertEqual([int(at) for at in scan["frame_times_s"]], shown)


@skip_unless_ffmpeg
class LabelsTests(RangeCase):
    def test_each_cell_shows_the_frame_of_its_label(self):
        """The person takes `--start` from these times: the picture half a step later belongs to another moment."""
        source = numbered(self.root / "a.mp4", *H264)
        previews = self.root / "previews"
        scan = media.scan_sheet(source, previews, "x", 0, 12, frames=4)
        shown = [cell(self.root / scan["scan_path"], at, 4, 1) for at in range(4)]
        for label, number in zip(scan["frame_times_s"], shown, strict=True):
            self.assertAlmostEqual(label * RATE, number, delta=1)

    def labels_and_cells(self, source, start, end, count):
        """`(name, times, numbers of the frames)` of the sheet and of the scan of a range."""
        previews = self.root / "previews"
        previews.mkdir(exist_ok=True)
        settings = {**PreviewLookTests.SETTINGS, "frames": count, "max_seconds": 30}
        with patch.object(media, "drawtext_available", return_value=False):
            sheet = media.review_preview(source, previews, "x", start, end, settings)
        yield "sheet", sheet["frame_times_s"], cell_codes(self.root / sheet["contact_sheet_path"], count, 480, 10)
        scan = media.scan_sheet(source, previews, "x", start, end - start, frames=count)
        yield "scan", scan["frame_times_s"], cell_codes(self.root / scan["scan_path"], count, 240, 6)

    def assert_labels(self, source, *ranges):
        """In the sheet and in the scan of each `(start, end, cells)`, a cell has the frame on screen at its time."""
        times, numbers = shown_times(source), codes(source)
        self.assertEqual(len(times), len(numbers))
        for start, end, count in ranges:
            for name, labels, shown in self.labels_and_cells(source, start, end, count):
                for at, label in enumerate(labels):
                    with self.subTest(source=source.name, picture=name, start=start, end=end, cell=at, label=label):
                        # The labels have three decimals: a frame that begins at 4.6667 s is the one of 4.666 s too.
                        near = (bisect.bisect_right(times, label + side) - 1 for side in (-0.001, 0.001))
                        self.assertIn(shown[at], [numbers[max(0, one)] for one in near])
                        # Only the first label may move, up to the first picture of the clip.
                        wanted = start + at * (end - start) / count
                        self.assertAlmostEqual(wanted, label, delta=0.001 if at else 0.11)

    def test_every_cell_is_the_frame_on_screen_at_its_time_at_any_frame_rate(self):
        whole = [(0, 4, 4), (1.234, 3.7, 7), (4, 6, 4)]
        for name, rate in (("24.mp4", 24), ("23.mp4", "24000/1001"), ("29.mkv", "30000/1001"), ("60.mp4", 60)):
            self.assert_labels(coded(self.root / name, rate=rate), *whole)
        self.assert_labels(coded(self.root / "25.ts", rate=25), *whole)
        self.assert_labels(coded(self.root / "25.avi", "-c:v", "mpeg4", "-q:v", "2", rate=25), *whole)

    def test_every_cell_is_the_frame_on_screen_at_its_time_when_the_frame_rate_varies(self):
        some = ",select='not(eq(mod(n,7),3)+eq(mod(n,11),5)+between(mod(n,90),40,44))'"
        vary = coded(self.root / "vary.mp4", rate=30, choose=some)
        self.assert_labels(vary, (0, 4, 4), (0.5, 4.152, 8), (1.3, 5.9, 6))

    def test_every_cell_is_the_frame_on_screen_at_its_time_when_the_times_of_the_file_start_later(self):
        plain = coded(self.root / "plain.mp4", rate=24)
        ffmpeg("-copyts", "-itsoffset", "5", "-i", plain, "-c", "copy", self.root / "later.mkv")
        self.assert_labels(self.root / "later.mkv", (0, 4, 4), (1.234, 5, 5))

    def test_the_last_cells_show_the_last_frame_when_the_picture_ends_before_the_sound(self):
        short = coded(self.root / "short.mp4", rate="24000/1001", seconds=5.4)
        tone = ("-f", "lavfi", "-i", "sine=d=6")
        ffmpeg("-i", short, *tone, "-map", "0:v", "-map", "1:a", "-c:v", "copy", self.root / "sound.mp4")
        self.assert_labels(self.root / "sound.mp4", (0, 6, 12), (4, 6, 4), (5, 6, 8))

    def test_the_first_time_of_a_sheet_is_the_one_of_the_first_picture(self):
        source = coded(self.root / "a.mp4", rate="24000/1001")
        (self.root / "previews").mkdir()
        for start, wanted in ((2.002, 2.002), (2.01, 2.044)):
            with self.subTest(start=start):
                made = media.review_preview(
                    source, self.root / "previews", "x", start, start + 2, PreviewLookTests.SETTINGS, {"offset": 100}
                )
                self.assertEqual([100 + wanted, round(100.5 + start, 3)], made["frame_times_s"][:2])
                shown = codes(self.root / made["poster_path"])
                self.assertEqual(shown, codes(self.cut(source, start, start + 2))[:1])


@skip_unless_ffmpeg
class ShortRangeTests(RangeCase):
    def test_two_frames_give_a_preview_and_a_clip_anywhere_in_the_video(self):
        previews = self.root / "previews"
        previews.mkdir()
        for name, rate, codec in (("a.mp4", 25, ()), ("b.mkv", 25, ()), ("c.ts", 25, ()), ("d.mp4", 10, ())):
            source = numbered(self.root / name, *codec, seconds=4, rate=rate)
            end, frame = media.probe(source)["duration_s"], 1 / rate
            for start in (0, frame / 2, 1, 1 + frame / 2, 1 + frame * 0.9, end - 2 * frame, end - 1.5 * frame):
                with self.subTest(name=name, start=start):
                    shown = frames(self.cut(source, start, start + 2 * frame))
                    self.assertIn(len(shown), (1, 2, 3))
                    self.assertAlmostEqual(min(start * rate, 4 * rate - 1), shown[0], delta=1.01)
                    media.review_preview(source, previews, "x", start, start + 2 * frame, PreviewLookTests.SETTINGS)

    def test_a_range_that_starts_just_after_the_last_frame_shows_it(self):
        (self.root / "previews").mkdir()
        for name in ("a.mp4", "a.ts"):
            source = numbered(self.root / name, *H264, seconds=3, rate=25)
            last = max(at for at, _key in media._packets(source, 0, 4).pictures)
            for after in (0, 0.0004, 0.002):
                with self.subTest(name=name, after=after):
                    start = last + after
                    self.assertEqual(74, frames(self.cut(source, start, start + 0.08))[0])
                    media.review_preview(
                        source, self.root / "previews", "a", start, start + 0.08, PreviewLookTests.SETTINGS
                    )

    def test_a_range_without_a_whole_frame_says_so(self):
        source = numbered(self.root / "a.mp4", seconds=3, rate=25)
        with self.assertRaisesRegex(ValueError, "no whole frame of the video. Choose a longer range"):
            self.cut(source, 1.02, 1.06)
        self.assertEqual([], list(self.root.glob("clip*")))


@skip_unless_ffmpeg
class PictureGuardTests(RangeCase):
    """The length of a clip may be the length of its sound: its picture is measured too."""

    def late(self, name, *, seconds, delay):
        """A video whose picture starts `delay` seconds after its sound."""
        picture = numbered(self.root / "picture.mp4", *H264, seconds=seconds, sound=False)
        tone = ("-f", "lavfi", "-i", f"sine=d={seconds + delay}")
        tracks = ("-map", "0:v", "-map", "1:a", "-c:v", "copy")
        ffmpeg("-itsoffset", delay, "-i", picture, *tone, *tracks, self.root / name)
        return self.root / name

    def test_a_clip_that_lost_its_start_is_refused(self):
        clip = self.late("clip.mp4", seconds=1, delay=2)
        window = source_clock.Window(0.0, 0.0, 3.0)
        with self.assertRaisesRegex(ValueError, "does not cover the approved range"):
            media.check_picture(clip, window)

    def test_a_clip_that_lost_its_end_is_refused(self):
        tone = ("-f", "lavfi", "-i", "sine=d=3")
        picture = numbered(self.root / "picture.mp4", *H264, seconds=1, sound=False)
        ffmpeg("-i", picture, *tone, "-map", "0:v", "-map", "1:a", "-c:v", "copy", self.root / "clip.mp4")
        with self.assertRaisesRegex(ValueError, "does not cover the approved range"):
            media.check_picture(self.root / "clip.mp4", source_clock.Window(0.0, 0.0, 3.0))

    def test_a_cut_that_loses_the_start_leaves_no_file(self):
        """Whatever the reason of the loss is: here, a seek that lands after the keyframe."""
        source = numbered(self.root / "a.ts", *H264, "-c:a", "aac")
        lost = source_clock.Window(4.6, 0.0, 6.0)
        with (
            patch.object(media, "_window", return_value=lost),
            self.assertRaisesRegex(ValueError, "does not cover the approved range"),
        ):
            media.cut(source, self.root / "clip.mp4", 4.6, 10.6)
        self.assertEqual([source], list(self.root.iterdir()))

    def test_a_source_whose_picture_starts_much_later_than_the_range_is_refused(self):
        source = self.late("late.mp4", seconds=4, delay=3)
        with self.assertRaisesRegex(ValueError, "The picture of the file starts 3.0 s after the start of the range"):
            self.cut(source, 0, 5)
        self.assertEqual(0, frames(self.cut(source, 3, 5))[0])

    def test_a_file_shorter_than_it_says_is_refused_with_the_reason(self):
        whole = numbered(self.root / "a.flv", *H264, "-ar", "44100").read_bytes()
        short = self.root / "short.flv"
        short.write_bytes(whole[: len(whole) // 2])
        with self.assertRaisesRegex(ValueError, "before the end of the range.*complete copy"):
            self.cut(short, 9, 12)

    def test_good_clips_are_accepted(self):
        whole = numbered(self.root / "a.mp4", *H264)
        silent = numbered(self.root / "silent.mp4", *H264, sound=False)
        for name, source, start, end in (
            ("last second", whole, 11, 12),
            ("last frames", whole, 11.8, 12),
            ("a little past the end", whole, 11, 12.05),
            ("one frame", whole, 5, 5.1),
            ("silent", silent, 3, 5),
            ("whole file", whole, 0, 12),
        ):
            with self.subTest(name):
                self.assert_range(source, start, end)


@skip_unless_ffmpeg
class PreviewLookTests(RangeCase):
    SETTINGS: ClassVar = {
        "mode": "gif",
        "frames": 4,
        "width": 360,
        "fps": 5,
        "colors": 64,
        "max_mb": 5,
        "max_seconds": 15,
    }

    def previews(self, source, start, end):
        folder = self.root / "previews"
        folder.mkdir(exist_ok=True)
        with patch.object(media, "drawtext_available", return_value=False):
            made = media.review_preview(source, folder, source.stem, start, end, self.SETTINGS)
        return {name: self.root / made[name] for name in ("poster_path", "contact_sheet_path", "gif_path")}

    def test_pixels_that_are_not_square_do_not_squeeze_the_preview(self):
        source = self.root / "dvd.vob"
        pattern = ("-f", "lavfi", "-i", "testsrc2=s=640x480:r=25:d=3", "-vf", "setsar=4/3")
        ffmpeg(*pattern, "-c:v", "mpeg2video", "-q:v", "3", source)
        made = self.previews(source, 0, 2)
        for name in ("poster_path", "gif_path"):
            found = media.probe(made[name])
            self.assertEqual((360, 202), (found["width"], found["height"]), name)
        scan = media.scan_sheet(source, self.root / "previews", "x", 0, 3, frames=1)
        found = media.probe(self.root / scan["scan_path"])
        # One cell of 240 with the margin of the sheet around it.
        self.assertEqual((252, 136 + 12), (found["width"], found["height"]))
        poster = media.image_preview(source, self.root / "previews", "still")
        found = media.probe(self.root / poster["poster_path"])
        self.assertAlmostEqual(16 / 9, found["width"] / found["height"], delta=0.02)

    def test_a_video_with_square_pixels_or_without_that_mark_keeps_its_proportion(self):
        for mark in ("1", "0"):
            source = self.root / f"sar{mark}.mp4"
            ffmpeg("-f", "lavfi", "-i", "testsrc2=s=640x360:r=10:d=2", "-vf", f"setsar={mark}", source)
            found = media.probe(self.previews(source, 0, 1)["gif_path"])
            self.assertEqual((360, 202), (found["width"], found["height"]), mark)

    def test_the_gif_lasts_as_long_as_the_range(self):
        # What comes before the range is decoded too, and `fps` repeats the last frame up to the end that it is given.
        for name, start in (("a.ts", 8), ("a.mp4", 8), ("b.ts", 0)):
            with self.subTest(name=name, start=start):
                source = numbered(self.root / name, *H264)
                made = self.previews(source, start, start + 2)["gif_path"]
                self.assertAlmostEqual(2, media.probe(made)["duration_s"], delta=0.21)

    def test_the_scan_of_a_file_with_a_wrong_clock_ends(self):
        # An FLV cannot write a time before zero: the first frames say that they come weeks later.
        source = self.root / "wrong.flv"
        early = ("-itsoffset", "-0.7", "-f", "lavfi", "-i")
        media_in = (*early, NUMBERED.format(rate=25, seconds=8), *early, "sine=d=8")
        ffmpeg(*media_in, "-c:v", "libx264", "-avoid_negative_ts", "disabled", source)
        (self.root / "previews").mkdir()
        self.assertEqual(4, media.scan_sheet(source, self.root / "previews", "a", 0, 4, frames=4)["frames"])

    def test_what_appears_over_a_still_picture_is_in_the_gif(self):
        """A screen recording: a red box opens over a page that does not move."""
        source = self.root / "screen.mp4"
        box = "drawbox=x=100:y=60:w=120:h=60:color=red:t=fill:enable='gte(t,2)'"
        ffmpeg("-f", "lavfi", "-i", f"color=0xf0f0f0:s=320x180:r=10:d=3,{box}", source)
        gif = self.previews(source, 0, 3)["gif_path"]
        shown = ffmpeg("-i", gif, "-vf", "crop=2:2:160:90,format=rgb24", "-f", "rawvideo", "-")[-12:]
        self.assertGreater(shown[0], 200)
        self.assertLess(shown[1], 60)


PREVIEW = {"scope": "broll", "mode": "gif", "width": 160, "fps": 5, "colors": 32, "max_mb": 5}
PREVIEW |= {"max_seconds": 30, "frames": 4}


class HoleTests(unittest.TestCase):
    """How long the picture is missing, from the times that FFmpeg could read."""

    def hole(self, *times, span=2.0, late=0.0, longest: float | None = 0.1):
        printed = "".join(f"frame:{at} pts:1 pts_time:{time}\nshown=1\n" for at, time in enumerate(times))
        return source_clock.hole(printed, source_clock.Window(5.0, 0.0, span, late=late, longest=longest))

    def test_the_whole_range_is_missing_when_nothing_of_it_or_of_its_start_was_read(self):
        self.assertEqual(2, self.hole())
        self.assertEqual(2, self.hole(3, 3.1, 3.2), "FFmpeg 8 gives the pictures after the range")
        self.assertEqual(2, self.hole(1, 1.1, 1.9))
        self.assertEqual(0.2, self.hole(0.3, span=0.2, longest=None))

    def test_a_picture_that_stops_says_for_how_long(self):
        self.assertAlmostEqual(1.5, self.hole(0, 0.1, 0.2, 1.7, 1.8, 1.9))
        self.assertAlmostEqual(1.8, self.hole(-0.1, 0, 0.1, 0.2))
        self.assertAlmostEqual(1.8, self.hole(0, 0.1, 0.2, 7), msg="a picture after the range does not count")

    def test_a_good_range_has_no_hole(self):
        whole = [at / 10 for at in range(20)]
        self.assertEqual(0, self.hole(*whole))
        self.assertEqual(0, self.hole(*whole[:8], *whole[10:]), "two frames")
        self.assertEqual(0, self.hole(*whole[4:], late=0.4), "the source itself starts later")
        self.assertEqual(0, self.hole(-3, longest=None), "a picture that is held")


@skip_unless_ffmpeg
class DamagedVideoTests(RangeCase):
    """A file that is damaged in one part: that part says so in simple words, and the rest of the file works."""

    def with_a_hole(self, start, end):
        """A video whose frames of `[start, end]` are only zeros."""
        source = numbered(self.root / "hole.mp4", "-c:v", "libx264", "-g", "10", "-bf", "0", sound=False)
        asked = ["-select_streams", "v:0", "-show_entries", "packet=pts_time,pos,size", "-of", "json", str(source)]
        listed = subprocess.run(["ffprobe", "-v", "error", *asked], check=True, capture_output=True).stdout
        data = bytearray(source.read_bytes())
        for packet in json.loads(listed)["packets"]:
            if start <= float(packet["pts_time"]) < end:
                at, size = int(packet["pos"]), int(packet["size"])
                data[at : at + size] = bytes(size)
        source.write_bytes(data)
        return source

    def test_a_range_inside_the_damage_says_so_in_the_preview_and_in_the_cut(self):
        source = self.with_a_hole(4, 8)
        (self.root / "previews").mkdir()
        for name, build in (
            ("preview", lambda: media.review_preview(source, self.root / "previews", "a", 5, 7, PREVIEW)),
            ("cut", lambda: self.cut(source, 5, 7)),
        ):
            with self.subTest(name), self.assertRaises(ValueError) as caught:
                build()
            self.assertEqual(
                "The video is damaged in this range and cannot be read. "
                "Choose another range, or use another copy of the file.",
                str(caught.exception),
            )
        self.assertEqual([], list((self.root / "previews").iterdir()))
        self.assertEqual([], list(self.root.glob("clip-*")))
        self.assert_range(source, 1, 3)
        self.assert_range(source, 9, 11)

    def test_a_damaged_part_anywhere_in_the_range_is_named_by_every_command(self):
        """FFmpeg 8 jumps over what it cannot read and goes on, also past the end of the range, without a failure."""
        folder = self.root / "previews"
        folder.mkdir()
        web = self.root / "web.mp4"
        for hole, ranges in (
            ((4, 8), ((5, 7), (5, 9), (2, 6), (2, 10))),
            ((4, 12), ((5, 7), (2, 6))),
            ((0, 4), ((1, 3), (0, 6))),
        ):
            source = self.with_a_hole(*hole)
            for start, end in ranges:
                for name, build, args in (
                    ("preview", media.review_preview, (source, folder, "a", start, end, PREVIEW)),
                    ("cut", self.cut, (source, start, end)),
                    ("web cut", social.cut_local, (source, web, start, end)),
                ):
                    with (
                        self.subTest(name, hole=hole, start=start, end=end),
                        self.assertRaisesRegex(ValueError, "^The video is damaged in this range"),
                    ):
                        build(*args)
        self.assertEqual([], list(folder.iterdir()))
        self.assertEqual([], list(self.root.glob("clip-*")))

    def test_the_scan_shows_what_can_be_read_and_refuses_a_part_without_a_picture(self):
        folder = self.root / "previews"
        source = self.with_a_hole(4, 8)
        found = media.scan_sheet(source, folder, "a", 0, 12, frames=4)
        self.assertEqual([0, 3, 6, 9], [round(at) for at in found["frame_times_s"]])
        with self.assertRaisesRegex(ValueError, "^The video is damaged in this range"):
            media.scan_sheet(source, folder, "b", 5, 2, frames=4)
        self.assertEqual(["a-scan.jpg"], [path.name for path in folder.iterdir()])

    def test_one_lost_frame_does_not_refuse_the_range(self):
        source = self.with_a_hole(4.85, 4.95)
        (self.root / "previews").mkdir()
        made = media.review_preview(source, self.root / "previews", "a", 4, 6, PREVIEW)
        self.assertEqual(4, made["frame_times_s"][0])
        self.assertAlmostEqual(20, len(frames(self.cut(source, 4, 6))), delta=1)

    def test_a_clip_whose_picture_stops_in_the_middle_is_refused(self):
        source = self.with_a_hole(4, 7)
        with self.assertRaisesRegex(ValueError, r"damaged in this range: its picture stops for 3\.\d s"):
            self.cut(source, 2, 9)
        self.assertEqual([], list(self.root.glob("clip-*")))

    def test_a_failure_of_ffmpeg_with_a_good_file_still_points_to_doctor(self):
        source = numbered(self.root / "good.mp4", *H264, sound=False)
        with self.assertRaisesRegex(ValueError, "doctor"):
            media.encode_range(source, self.root / "clip.unknown", 1, 2)

    def test_one_wrong_time_in_a_file_does_not_hide_what_comes_after_it(self):
        source = numbered(self.root / "a.ts", "-c:v", "libx264", "-g", "20", "-bf", "0", seconds=40, sound=False)
        data = bytearray(source.read_bytes())
        # The time of a picture is in the 5 bytes after the 9 of its header, in the first packet of 188 bytes of it.
        starts = [at for at in range(0, len(data), 188) if data[at + 1] & 0x40 and b"\0\0\1\xe0" in data[at : at + 188]]
        self.assertEqual(400, len(starts))
        at = data.index(b"\0\0\1\xe0", starts[200]) + 9
        data[at : at + 5] = b"\x2f\xff\xff\xff\xff"
        source.write_bytes(data)
        shown = frames(self.cut(source, 30, 32))
        self.assertAlmostEqual(300 % 200, shown[0], delta=1)
        self.assertAlmostEqual(20, len(shown), delta=1)


@skip_unless_ffmpeg
class OpenWebCutTests(RangeCase):
    """`cut_local` cuts what yt-dlp downloaded, with the same rules, and every program gets the same limits."""

    def test_the_range_of_a_downloaded_transport_stream_named_mp4(self):
        source = self.root / "full.mp4"
        numbered(source, *H264, "-c:a", "aac", "-f", "mpegts")
        for start in (0, 4.6):
            with self.subTest(start=start):
                output = self.root / f"out-{start}.mp4"
                social.cut_local(source, output, start, start + 2)
                self.assertAlmostEqual(start * RATE, frames(output)[0], delta=1)

    def test_a_range_past_the_end_stops_where_the_video_does(self):
        source = self.root / "full.mp4"
        synth_video(source, duration=3)
        social.cut_local(source, self.root / "out.mp4", 1, 8)
        self.assertAlmostEqual(2, media.probe(self.root / "out.mp4")["duration_s"], delta=0.2)

    def test_ffprobe_and_ffmpeg_open_only_local_files_and_known_formats(self):
        source = self.root / "full.mp4"
        synth_video(source, duration=3)
        real = media.run
        with patch.object(media, "run", side_effect=real) as calls:
            social.cut_local(source, self.root / "out.mp4", 1, 2)
        for call in calls.call_args_list:
            args = call.args[0]
            if str(source) in args:
                with self.subTest(op=call.kwargs["op"]):
                    self.assertEqual("file", args[args.index("-protocol_whitelist") + 1])
                    self.assertIn("-format_whitelist", args)


if __name__ == "__main__":
    unittest.main()
