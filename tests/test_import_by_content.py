"""`resolve --file` and `fetch` go by the content of the file: broken files, files cut short and names that lie."""

import json
import random
import shutil
import subprocess
import tempfile
import tracemalloc
import unittest
from pathlib import Path

import _isolation  # noqa: F401  # pylint: disable=unused-import  # isolates GB_HOME before the getbrolls imports
from _cli import run_cli
from _media import skip_unless_ffmpeg, synth_video
from _paths import ROOT  # noqa: F401  # pylint: disable=unused-import  # puts scripts/ on sys.path

from getbrolls import fetch_commands, file_type, media
from getbrolls.ledger import Ledger
from getbrolls.models import approve, candidate, empty_output, shown_review, signature

PICTURE = ("ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=400x300", "-frames:v", "1")
APPROVE = ("--by", "reviewer", "--channel", "chat", "--statement", "yes")


@skip_unless_ffmpeg
class ImportCase(unittest.TestCase):
    def setUp(self):
        # The life cycle covers the whole test; the cleanup is done through addCleanup.
        tmp = tempfile.TemporaryDirectory()  # pylint: disable=consider-using-with
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.project = self.root / "project"

    def picture(self, name, start=".jpg"):
        """A photo in the format of `start` with any name."""
        made = self.root / ("made" + start)
        if not made.exists():
            subprocess.run([*PICTURE, made], check=True)
        path = self.root / name
        if path != made:
            shutil.copyfile(made, path)
        return path

    def video(self, name, *extra):
        path = self.root / name
        plain = self.root / "plain.mp4"
        if not plain.exists():
            synth_video(plain, size="160x90", duration=6, pattern="testsrc2")
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", plain, *extra, path], check=True)
        return path

    def cut_at(self, path, size):
        short = path.with_name("short-" + path.name)
        short.write_bytes(path.read_bytes()[:size])
        return short

    def resolve(self, path, *extra, expect=0):
        return run_cli("resolve", "--file", path, *extra, project=self.project, expect=expect)

    def refused(self, path, *extra):
        """The message of a `resolve` that refuses the file and leaves the project as it was."""
        before = self.items()
        answer = self.resolve(path, *extra, expect=1)
        self.assertEqual("INVALID_DATA", answer["error_code"])
        self.assertNotIn("stderr", answer["error"])
        self.assertNotIn("doctor", answer["error"])
        self.assertEqual(before, self.items())
        return answer["error"]

    def items(self):
        manifest = self.project / "brolls" / "manifest.json"
        return json.loads(manifest.read_text(encoding="utf-8"))["items"] if manifest.exists() else []


class BrokenFileTests(ImportCase):
    def test_a_photo_cut_short_is_refused_at_import(self):
        for suffix in (".jpg", ".png", ".bmp", ".tif"):
            whole = self.picture("photo" + suffix, suffix)
            size = whole.stat().st_size
            for kept in (min(600, size // 2), size // 2, size * 9 // 10):
                with self.subTest(suffix=suffix, kept=kept):
                    self.assertRegex(self.refused(self.cut_at(whole, kept)), "broken or cut short|cannot be read")

    def test_a_jpg_with_odd_metadata_or_bytes_after_its_end_is_accepted(self):
        whole = self.picture("photo.jpg").read_bytes()
        exif = b"Exif\0\0not a real block"
        for name, content in (
            ("bad-exif", whole[:2] + b"\xff\xe1" + (len(exif) + 2).to_bytes(2, "big") + exif + whole[2:]),
            ("bytes-after", whole + b"\0" * 400),
            ("photo-after", whole + whole),
            ("no-end-mark", whole[:-2]),
        ):
            with self.subTest(name):
                path = self.root / (name + ".jpg")
                path.write_bytes(content)
                self.assertEqual("image", self.resolve(path, "--shot", name)["media"]["kind"])

    def test_a_context_image_cut_short_is_refused_by_its_option(self):
        whole = self.picture("frame.jpg")
        error = self.refused(self.picture("photo.png", ".png"), "--context-image", self.cut_at(whole, 900))
        self.assertRegex(error, "^--context-image: The photo is broken or cut short")

    def test_a_video_cut_short_is_refused_at_import(self):
        for name, extra in (
            ("fast.mp4", ("-c", "copy", "-movflags", "+faststart")),
            ("a.mov", ("-c", "copy", "-movflags", "+faststart")),
            ("a.mkv", ("-c", "copy")),
        ):
            whole = self.video(name, *extra)
            with self.subTest(name=name):
                self.assertIn("cut short", self.refused(self.cut_at(whole, whole.stat().st_size // 2)))
                self.assertFalse(file_type.cut_short(whole))
                self.assertEqual("video", self.resolve(whole, "--shot", name.replace(".", "-"))["media"]["kind"])

    def test_an_avi_cut_short_is_imported_with_the_length_that_is_there(self):
        """FFmpeg measures an incomplete AVI again, so nobody can choose a range that does not exist."""
        whole = self.video("a.avi", "-c:v", "mpeg4", "-q:v", "3")
        recorded = self.resolve(self.cut_at(whole, whole.stat().st_size // 2))
        self.assertLess(recorded["media"]["duration_s"], 4)

    def test_a_gif_cut_in_the_middle_of_a_frame_is_seen(self):
        whole = self.video("a.gif")
        size = whole.stat().st_size
        self.assertFalse(file_type.cut_short(whole))
        for kept in (size // 2, size - 40):
            with self.subTest(kept=kept):
                self.assertTrue(file_type.cut_short(self.cut_at(whole, kept)))

    def test_a_file_with_zeros_in_place_of_its_end_is_refused(self):
        """A download that stopped may already have the final size, and FFmpeg takes the zeros for the picture."""
        fast = self.video("fast.mp4", "-c", "copy", "-movflags", "+faststart")
        photos = [self.picture("photo" + suffix, suffix) for suffix in (".jpg", ".png", ".gif")]
        for whole in (*photos, fast):
            data = whole.read_bytes()
            for kept in (len(data) // 3, len(data) * 4 // 5):
                with self.subTest(name=whole.name, kept=kept):
                    empty = whole.with_name("empty-" + whole.name)
                    empty.write_bytes(data[:kept] + bytes(len(data) - kept))
                    self.assertRegex(self.refused(empty), "cut short")

    def test_a_webp_with_zeros_in_place_of_its_end_is_seen(self):
        def webp(picture):
            chunk = b"VP8 " + len(picture).to_bytes(4, "little") + picture
            return b"RIFF" + (len(chunk) + 4).to_bytes(4, "little") + b"WEBP" + chunk

        picture = bytes(range(1, 256)) * 20
        path = self.root / "photo.webp"
        # A few dozen zeros at the end are normal in a good one.
        for content, expected in ((picture, False), (picture + bytes(50), False), (picture + bytes(3000), True)):
            with self.subTest(size=len(content)):
                path.write_bytes(webp(content))
                self.assertIs(expected, file_type.cut_short(path))

    def test_a_gif_that_lost_only_its_last_bytes_is_accepted(self):
        whole = self.root / "still.gif"
        subprocess.run([*PICTURE[:-1], "1", whole], check=True)
        data = whole.read_bytes()
        for name, content, expected in (
            ("no end mark", data[:-1], False),
            ("no end of the picture", data[:-2], False),
            ("a loose byte", data[:-1] + b"\0;", False),
            ("the last pixels", data[: len(data) - len(data) // 500], False),
            ("half of the picture", data[: len(data) // 2], True),
        ):
            with self.subTest(name):
                path = self.root / "short.gif"
                path.write_bytes(content)
                self.assertIs(expected, file_type.cut_short(path))

    def test_a_gif_with_a_wrong_color_size_is_refused_without_asking_for_memory(self):
        """The byte says how many colors the picture has: 26 asked for 658 MB, and 255 stopped the command."""
        # 10 x 10 pixels, no colors, one image with one block of data and no end mark.
        screen, image = b"GIF89a\x0a\0\x0a\0\0\0\0", b"\x2c\0\0\0\0\x0a\0\x0a\0\0"
        path = self.root / "a.gif"
        for size in (0, 9, 26, 30, 255):
            with self.subTest(size=size):
                path.write_bytes(screen + image + bytes([size]) + b"\x02\x44\x01\0")
                tracemalloc.start()
                self.addCleanup(tracemalloc.stop)
                self.assertTrue(file_type.cut_short(path))
                self.assertLess(tracemalloc.get_traced_memory()[1], 2_000_000)
                self.assertIn("cut short", self.refused(path))

    def test_a_gif_of_two_colors_without_its_end_mark_is_accepted(self):
        """Some programs write 1 as the size of the colors, below what the format says."""
        # Clear, nine pixels of the color 0 (1 + 1 + 2 + 2 + 3), and end.
        packed = 0
        for code, place in ((2, 0), (0, 2), (0, 4), (4, 7), (5, 10), (6, 13), (3, 16)):
            packed |= code << place
        path = self.root / "two.gif"
        for wide, expected in ((9, False), (40, True)):
            with self.subTest(wide=wide):
                screen = b"GIF89a" + bytes([wide, 0, 1, 0, 0x80, 0, 0]) + bytes(6)
                image = b"\x2c" + bytes([0, 0, 0, 0, wide, 0, 1, 0, 0, 1, 3]) + packed.to_bytes(3, "little") + b"\0"
                path.write_bytes(screen + image)
                self.assertIs(expected, file_type.cut_short(path))

    def test_bytes_that_mean_nothing_never_break_the_reading(self):
        """A size or a position inside a file may be any number, and the file may end anywhere."""
        chance = random.Random(4)
        path = self.root / "noise"
        starts = [b"\0\0\0\x18ftyp", b"\0\0\0\x01free", b"RIFF\xff\xff\xff\xffWEBP", b"RIFF\x10\0\0\0AVI "]
        starts += [b"GIF89a", b"\x89PNG\r\n\x1a\n", b"\xff\xd8\xff", b"\x1a\x45\xdf\xa3", b"FLV\x01", b"\0\0\x01"]
        starts += [b"\0\0\0\x01", file_type._ASF + file_type._ASF_FILE, file_type._MXF, b""]
        likely = (0, 1, 2, 8, 0x21, 0x2C, 0x3B, 0x80, 0xDA, 0xFF)
        for start in starts:
            for size in (0, 0, 1, 2, 5, 9, 17, 40, 120, 700):
                for body in (chance.randbytes(size), bytes(chance.choices(likely, k=size))):
                    path.write_bytes(start + body)
                    with self.subTest(content=path.read_bytes().hex()[:80]):
                        self.assertIsInstance(file_type.cut_short(path), bool)
                        self.assertIn(file_type.container(path), ("indexed", "raw", "loose"))

    def test_formats_that_keep_the_old_length_are_refused_when_cut_short(self):
        """FFmpeg gives a cut FLV, WMV or MXF the length of the whole one, and the scan would label frames that are not
        there."""
        for name, extra in (
            ("a.flv", ("-c:v", "flv1", "-ar", "44100")),
            ("a.wmv", ("-c:v", "wmv2")),
            ("a.mxf", ("-c:v", "mpeg2video", "-r", "25", "-ar", "48000")),
        ):
            whole = self.video(name, *extra)
            with self.subTest(name=name):
                self.assertIn("cut short", self.refused(self.cut_at(whole, whole.stat().st_size // 2)))
                self.assertEqual("video", self.resolve(whole, "--shot", name.replace(".", "-"))["media"]["kind"])

    def test_a_file_that_is_not_media_gets_a_plain_sentence(self):
        for name, content in (
            ("text.mp4", b"some text"),
            ("empty.mp4", b""),
            ("empty.png", b""),
            ("noise.jpg", b"x" * 900),
        ):
            path = self.root / name
            path.write_bytes(content)
            with self.subTest(name=name):
                self.assertEqual(media.UNREADABLE, self.refused(path))

    def test_an_mp4_without_its_index_gets_a_plain_sentence(self):
        whole = self.video("a.mp4", "-c", "copy")
        self.assertEqual(media.UNREADABLE, self.refused(self.cut_at(whole, whole.stat().st_size // 2)))


class LengthNotSaidTests(ImportCase):
    """The recording of a browser is a WebM that does not say how long it is."""

    def live(self):
        path = self.root / "recording.webm"
        whole = ("ffmpeg", "-v", "error", "-i", self.video("a.mp4"), "-c:v", "libvpx", "-f", "webm", "-live", "1", "-")
        path.write_bytes(subprocess.run(whole, check=True, capture_output=True).stdout)
        return path

    def test_it_is_measured_so_the_scan_works_and_no_range_goes_past_the_end(self):
        item = self.resolve(self.live())
        self.assertAlmostEqual(6, item["media"]["duration_s"], delta=0.2)
        scan = run_cli("preview", "--candidate", item["id"], "--scan", project=self.project)["scan"]
        self.assertAlmostEqual(6, scan["end_s"], delta=0.2)
        late = ("--start", "5", "--end", "9")
        error = run_cli("preview", "--candidate", item["id"], *late, project=self.project, expect=1)["error"]
        self.assertIn("goes past the end of the video", error)

    def test_a_record_of_an_earlier_version_without_the_length_works_too(self):
        ident = self.resolve(self.live())["id"]
        ledger = Ledger(self.project)
        item = ledger.get(ident)
        item["media"]["duration_s"] = 0.0
        ledger.save("resolve", item)
        run_cli("preview", "--candidate", ident, "--scan", project=self.project)
        for start in ("5", "20"):
            late = ("--start", start, "--end", str(int(start) + 4))
            error = run_cli("preview", "--candidate", ident, *late, project=self.project, expect=1)["error"]
            self.assertRegex(error, r"goes past the end of the video, which has 6\.\d s")


class NameAndContentTests(ImportCase):
    def test_a_jpg_with_another_of_its_names_is_a_photo(self):
        for suffix in (".jfif", ".jif", ".jpe", ".JFIF"):
            with self.subTest(suffix=suffix):
                recorded = self.resolve(self.picture("photo" + suffix), "--shot", "s" + suffix[1:])
                self.assertEqual("image", recorded["media"]["kind"])
                self.assertEqual([], recorded.get("warnings", []))

    def test_a_video_named_as_a_picture_is_imported_as_a_video_and_says_so(self):
        video = self.video("wrong.mp4", "-c", "copy")
        for name in ("wrong.png", "wrong.jpg"):
            with self.subTest(name=name):
                shutil.copyfile(video, self.root / name)
                recorded = self.resolve(self.root / name, "--shot", name[-3:])
                self.assertEqual("video", recorded["media"]["kind"])
                self.assertAlmostEqual(6, recorded["media"]["duration_s"], delta=0.1)
                (warning,) = recorded["warnings"]
                self.assertEqual("FILE_TYPE_MISMATCH", warning["code"])
                self.assertIn("its content is a video", warning["message"])

    def test_a_picture_named_as_a_video_is_collected_as_a_picture(self):
        recorded = self.resolve(self.picture("wrong.mp4", ".png"), "--shot", "s1")
        self.assertEqual("image", recorded["media"]["kind"])
        self.assertEqual(["FILE_TYPE_MISMATCH"], [warning["code"] for warning in recorded["warnings"]])
        clip = self.collect(recorded["id"])
        self.assertEqual(".png", clip.suffix)
        self.assertEqual((self.root / "wrong.mp4").read_bytes(), clip.read_bytes())

    def test_the_collected_photo_has_the_extension_of_its_content(self):
        for name, start, expected in (
            ("a.png", ".jpg", ".jpg"),
            ("b.jpeg", ".jpg", ".jpeg"),
            ("c.jfif", ".jpg", ".jfif"),
            ("d.TIFF", ".tif", ".tiff"),
            ("e", ".png", ".png"),
        ):
            with self.subTest(name=name):
                recorded = self.resolve(self.picture(name, start), "--shot", "s" + name[0])
                self.assertEqual(expected, self.collect(recorded["id"]).suffix)

    def collect(self, ident):
        """Run the item from the preview to the collection and return its file."""
        run_cli("preview", "--candidate", ident, project=self.project)
        run_cli("approve", "--candidate", ident, *APPROVE, project=self.project)
        run_cli("permit", "--candidate", ident, "--evidence", "own footage", project=self.project)
        collected = run_cli("fetch", "--candidate", ident, project=self.project)
        run_cli("verify", project=self.project)
        name = Path(collected["output"]["path"]).name
        (found,) = [path for path in self.project.rglob(name) if "entrega" not in path.parts]
        return found

    def test_photos_that_the_flow_does_not_take_are_refused_whatever_their_name(self):
        heic = self.root / "photo.jpg"
        heic.write_bytes(b"\0\0\0\x18ftypheic" + bytes(40))
        raw = self.picture("photo.nef", ".tif")
        portable = self.root / "photo.png"
        subprocess.run(["ffmpeg", "-v", "error", "-i", self.picture("p.jpg"), self.root / "p.ppm"], check=True)
        shutil.copyfile(self.root / "p.ppm", portable)
        for path in (heic, raw, portable):
            with self.subTest(path.name):
                self.assertEqual(file_type.UNSUPPORTED_PHOTO, self.refused(path))

    def test_a_jpg_named_heic_is_accepted(self):
        recorded = self.resolve(self.picture("photo.heic"), "--shot", "s1")
        self.assertEqual("image", recorded["media"]["kind"])

    def test_an_item_that_an_older_version_recorded_as_a_picture_is_not_delivered_as_one(self):
        """2.6.5 went by the extension: an MP4 named `.png` was approved and collected as a picture."""
        item = candidate("local", "wrong", "wrong.png")
        item["media"]["kind"] = "image"
        source = self.root / "wrong.png"
        shutil.copyfile(self.video("wrong.mp4", "-c", "copy"), source)
        ledger = Ledger(self.project)
        with self.assertRaisesRegex(ValueError, "imported as a picture, but its file is a video.*resolve --file"):
            fetch_commands._fetch_image_output(ledger, item, {"src": source, "temp": None})  # pylint: disable=protected-access
        self.assertEqual([], list(self.project.rglob("*.png*")))


class TypeFromTheNameTests(ImportCase):
    """2.6.5 went by the name: it recorded a photo named `.tif` as a video without duration."""

    def setUp(self):
        super().setUp()
        self.path = self.root

    def recorded(self, name="frame.tif", start=".tif", **fields):
        """Import a file and leave its record as 2.6.5 wrote it; `fields` changes the record."""
        self.path = self.picture(name, start)
        ident = self.resolve(self.path, "--shot", "s1")["id"]
        ledger = Ledger(self.project)
        item = ledger.get(ident)
        item["asset_type"] = "video"
        item["media"] = {"duration_s": 0.0, "width": 400, "height": 300, "fps": 25.0, "kind": "video"}
        item["segment"] = {"start_s": 0.0, "end_s": 0.04, "revision": 1}
        item["preview"]["poster_path"] = "previews/old-poster.jpg"
        item.update(fields)
        ledger.save("preview", item)
        return item

    def again(self, *extra):
        """The record and the text of the warnings after the same `resolve`."""
        answer = self.resolve(self.path, "--shot", "s1", *extra)
        warnings = answer.get("warnings", [])
        self.assertLessEqual({warning["code"] for warning in warnings}, {"FILE_TYPE_CORRECTED"})
        (item,) = self.items()
        return item, " ".join(warning["message"] for warning in warnings)

    def test_the_record_becomes_a_photo_and_follows_a_file_that_moved(self):
        for moved in (False, True):
            with self.subTest(moved=moved):
                self.project = self.root / f"project-{moved}"
                old = self.recorded()
                if moved:
                    (self.root / "photos").mkdir()
                    self.path = Path(shutil.move(self.path, self.root / "photos" / "frame.tif"))
                item, said = self.again()
                self.assertEqual((old["id"], "image", "image"), (item["id"], item["asset_type"], item["media"]["kind"]))
                self.assertEqual({"start_s": None, "end_s": None, "revision": 2}, item["segment"])
                self.assertIsNone(item["preview"]["poster_path"])
                self.assertEqual(str(self.path.resolve()), item["local_path"])
                self.assertIn("recorded it as a video", said)
                self.assertNotIn("approval that it had", said)
                self.assertEqual((item, ""), self.again())
                run_cli("preview", "--candidate", item["id"], project=self.project)
                self.assertEqual((self.items()[0], ""), self.again())

    def test_an_approval_of_the_video_is_asked_again_and_the_answer_says_so(self):
        item = self.recorded()
        approve(item, "reviewer", "chat", "yes")
        item["output"] = {"path": "clips/old-r1.mp4", "sha256": "0" * 64, "verified": True}
        item["review"] = {"state": "approved", "comment": "For the opening", "signature": item["approval"]["signature"]}
        self.recorded(**{field: item[field] for field in ("approval", "output", "review", "state")})
        item, said = self.again()
        self.assertEqual(("pending", "awaiting_approval"), (item["approval"]["status"], item["state"]))
        self.assertEqual(empty_output(), item["output"])
        shown = shown_review(item)
        self.assertEqual(("pending", "For the opening"), (shown["state"], shown["comment"]))
        self.assertIn("The approval that it had was about the video, and no longer counts", said)
        self.assertEqual((item, ""), self.again())

    def test_every_step_says_how_to_repair_the_record(self):
        """`status` asks for the next step of a video, which a photo never passes."""
        item = self.recorded()
        approve(item, "reviewer", "chat", "yes")
        self.recorded(**{field: item[field] for field in ("approval", "state")})
        run_cli("permit", "--candidate", item["id"], "--evidence", "own photo", project=self.project)
        for command in (("fetch",), ("preview", "--start", "0", "--end", "1"), ("preview", "--scan")):
            with self.subTest(command=command):
                name, *options = command
                error = run_cli(name, "--candidate", item["id"], *options, project=self.project, expect=1)["error"]
                self.assertIn("recorded as a video, but its file is a photo", error)
                self.assertIn("`resolve --file` again with the same options", error)
        self.again()
        run_cli("preview", "--candidate", item["id"], project=self.project)
        run_cli("approve", "--candidate", item["id"], *APPROVE, project=self.project)
        run_cli("permit", "--candidate", item["id"], "--evidence", "own photo", project=self.project)
        self.assertTrue(run_cli("fetch", "--candidate", item["id"], project=self.project)["output"]["verified"])

    def test_a_rejection_stays_as_it_was_given(self):
        given = {"status": "rejected", "by": "reviewer", "at": "2026-01-02T03:04:05+00:00", "revision": None}
        reason = {"reason": "Too dark", "at": given["at"], "invalidated_review": False}
        old = self.recorded(approval=given, rejection=reason, state="rejected")
        item, said = self.again()
        self.assertEqual("image", item["asset_type"])
        for field in ("approval", "rejection", "state", "output"):
            self.assertEqual(old[field], item[field])
        self.assertIn("still rejected", said)
        self.assertNotIn("preview", said)

    def test_a_request_of_the_person_keeps_its_words(self):
        item = self.recorded()
        asked = {"state": "changes", "comment": "Crop the sky", "by": "reviewer", "signature": signature(item)}
        self.recorded(review=asked)
        item, said = self.again()
        self.assertEqual(asked, item["review"])
        self.assertEqual("pending", shown_review(item)["state"])
        self.assertIn("the comment is kept", said)

    def test_the_size_and_length_of_the_old_clip_go_away_whatever_the_decision_was(self):
        """`fetch` measures no photo, so the export would take the numbers of the clip of the video."""
        for number, status in enumerate(("approved", "rejected")):
            with self.subTest(status=status):
                self.project = self.root / f"project-{number}"
                old = self.recorded(output_media={"duration_s": 0.04, "width": 400, "height": 300, "fps": 25.0})
                self.recorded(**{**old, "approval": {**old["approval"], "status": status}})
                item, _ = self.again()
                self.assertEqual("image", item["asset_type"])
                self.assertNotIn("output_media", item)

    def test_any_other_difference_is_still_refused_and_changes_nothing(self):
        frame = self.picture("frame.jpg")
        for number, (name, start, extra) in enumerate(
            (
                ("frame.tif", ".tif", ("--title", "Another title")),
                ("frame.tif", ".tif", ("--context-image", frame)),
                ("frame.tif", ".tif", ("--source-url", "https://example.com/photo")),
            )
        ):
            with self.subTest(name=name, extra=extra):
                self.project = self.root / f"project-{number}"
                self.recorded(name, start)
                self.assertIn("different metadata", self.refused(self.path, "--shot", "s1", *extra))

    def test_a_type_that_the_person_chose_is_not_corrected(self):
        self.recorded("page.png", ".png", asset_type="web_screenshot", source_url="https://example.com/page")
        self.assertIn(
            "different metadata", self.refused(self.path, "--shot", "s1", "--source-url", "https://example.com/page")
        )

    def test_every_name_that_was_read_wrong_is_corrected(self):
        for name, start in (("a.jfif", ".jpg"), ("b.jif", ".jpg"), ("c.jpe", ".jpg"), ("d.mp4", ".png")):
            with self.subTest(name=name):
                self.project = self.root / f"project-{name}"
                self.recorded(name, start)
                answer = self.resolve(self.path, "--shot", "s1")
                self.assertIn("FILE_TYPE_CORRECTED", [warning["code"] for warning in answer["warnings"]])
                (item,) = self.items()
                self.assertEqual(("image", "image"), (item["asset_type"], item["media"]["kind"]))
                run_cli("preview", "--candidate", item["id"], project=self.project)

    def test_a_video_recorded_as_a_photo_becomes_a_video(self):
        path = self.root / "clip.png"
        shutil.copyfile(self.video("clip.mp4"), path)
        ident = self.resolve(path, "--shot", "s1")["id"]
        ledger = Ledger(self.project)
        item = ledger.get(ident)
        item["asset_type"], item["media"]["kind"] = "image", "image"
        ledger.save("resolve", item)
        answer = self.resolve(path, "--shot", "s1")
        said = next(warning["message"] for warning in answer["warnings"] if warning["code"] == "FILE_TYPE_CORRECTED")
        self.assertIn("is a video, and version 2.6.5 or older recorded it as a photo", said)
        self.assertIn("with a range", said)
        run_cli("preview", "--candidate", ident, "--start", "1", "--end", "2", project=self.project)
        self.assertEqual("video", self.items()[0]["asset_type"])


if __name__ == "__main__":
    unittest.main()
