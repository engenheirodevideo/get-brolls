"""search_commands.py: validation of the arguments of `resolve` (context, local metadata, origin, beat)."""

import shutil
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch

import _isolation  # noqa: F401  # pylint: disable=unused-import  # isolates GB_HOME before the getbrolls imports
from _cli import run_cli
from _media import mark_hdr, skip_unless_ffmpeg, synth_video
from _paths import ROOT  # noqa: F401  # pylint: disable=unused-import  # puts scripts/ on sys.path

from getbrolls import search_commands
from getbrolls.errors import PrerequisiteError


def _args(**changes):
    base = {
        "file": None,
        "context_image": None,
        "full_preview_file": None,
        "asset_type": None,
        "title": None,
        "captured_at": None,
        "source_url": None,
        "creator": None,
        "shot": None,
    }
    base.update(changes)
    return types.SimpleNamespace(**base)


def _candidate():
    return {"id": "c1", "media": {}, "creator": {}}


class ResolveFixtureCase(unittest.TestCase):
    def setUp(self):
        self.base = Path(tempfile.mkdtemp(prefix="gb-resolve-edges-")).resolve()
        self.addCleanup(self._cleanup)

    def _cleanup(self):
        shutil.rmtree(self.base, ignore_errors=True)

    def _file(self, name, data=b"x"):
        path = self.base / name
        path.write_bytes(data)
        return path


class ContextFileTests(ResolveFixtureCase):
    def test_no_context_argument_changes_nothing(self):
        item = _candidate()
        search_commands._resolve_context_files(item, _args())  # pylint: disable=protected-access
        self.assertEqual(_candidate(), item)

    def test_a_ready_composition_without_a_local_broll_is_refused(self):
        composition = self._file("composition.mp4")
        with self.assertRaisesRegex(ValueError, "needs a local B-roll"):
            search_commands._resolve_context_files(_candidate(), _args(full_preview_file=str(composition)))  # pylint: disable=protected-access

    def test_the_person_frame_is_accepted_for_a_remote_source(self):
        shot = self._file("frame.png", b"\x89PNG\r\n\x1a\n")
        item = _candidate()
        with (
            patch.object(search_commands, "probe", return_value={"width": 10}),
            patch.object(search_commands, "check_whole"),
        ):
            search_commands._resolve_context_files(item, _args(context_image=str(shot)))  # pylint: disable=protected-access
        self.assertEqual(str(shot.resolve()), item["context_image_path"])
        self.assertEqual(64, len(item["context_image_sha256"]))

    def test_a_folder_is_not_reported_as_a_missing_file(self):
        folder, clip = str(self.base), str(self._file("a.mp4"))
        cases = {
            "--file": lambda: search_commands._resolve_build_candidate(_args(file=folder)),  # pylint: disable=protected-access
            "--full-preview-file": lambda: search_commands._resolve_context_files(  # pylint: disable=protected-access
                _candidate(), _args(file=clip, full_preview_file=folder)
            ),
            "--context-image": lambda: search_commands._resolve_context_files(  # pylint: disable=protected-access
                _candidate(), _args(file=clip, context_image=folder)
            ),
        }
        for option, resolve in cases.items():
            with self.subTest(option=option), self.assertRaisesRegex(ValueError, f"^{option} points to a folder"):
                resolve()
        with self.assertRaisesRegex(ValueError, "The local file does not exist"):
            search_commands._resolve_build_candidate(_args(file=str(self.base / "none.mp4")))  # pylint: disable=protected-access

    def test_a_missing_context_file_is_refused(self):
        args = _args(file=str(self._file("a.mp4")), full_preview_file=str(self.base / "missing.mp4"))
        with self.assertRaisesRegex(ValueError, "was not found"):
            search_commands._resolve_context_files(_candidate(), args)  # pylint: disable=protected-access

    def test_a_context_image_must_be_a_picture(self):
        for name, start in (
            ("clip.mp4", b"\0\0\0\x18ftypisom"),
            ("clip.png", b"\0\0\0\x18ftypisom"),
            ("a.gif", b"GIF89a"),
        ):
            args = _args(file=str(self._file("a.mp4")), context_image=str(self._file(name, start)))
            with (
                self.subTest(name=name),
                patch.object(search_commands, "probe", return_value={"width": 10}),
                patch.object(search_commands, "check_whole"),
                self.assertRaisesRegex(ValueError, "PNG/JPG/WebP"),
            ):
                search_commands._resolve_context_files(_candidate(), args)  # pylint: disable=protected-access

    def test_an_auxiliary_file_that_cannot_be_read_is_refused_by_its_option(self):
        broken = str(self._file("broken.jpg"))
        for option, field in (("--context-image", "context_image"), ("--full-preview-file", "full_preview_file")):
            args = _args(file=str(self._file("a.mp4")), **{field: broken})
            with (
                self.subTest(option=option),
                patch.object(search_commands, "probe", side_effect=ValueError("The picture cannot be read")),
                self.assertRaisesRegex(ValueError, f"^{option}: The picture cannot be read"),
            ):
                search_commands._resolve_context_files(_candidate(), args)  # pylint: disable=protected-access

    def test_a_missing_ffprobe_is_not_blamed_on_the_auxiliary_file(self):
        """A `PrerequisiteError` is a `ValueError` too, and it is what gives the command its exit code 4."""
        args = _args(context_image=str(self._file("frame.png")))
        with (
            patch.object(search_commands, "probe", side_effect=PrerequisiteError("ffprobe not found")),
            self.assertRaisesRegex(PrerequisiteError, "^ffprobe not found"),
        ):
            search_commands._resolve_context_files(_candidate(), args)  # pylint: disable=protected-access

    def test_a_valid_context_image_is_recorded_with_its_hash_and_media(self):
        picture = self._file("screenshot.PNG", b"\x89PNG\r\n\x1a\n")
        item = _candidate()
        with (
            patch.object(search_commands, "probe", return_value={"width": 10}),
            patch.object(search_commands, "check_whole"),
        ):
            search_commands._resolve_context_files(  # pylint: disable=protected-access
                item, _args(file=str(self._file("a.mp4")), context_image=str(picture))
            )
        self.assertEqual(str(picture.resolve()), item["context_image_path"])
        self.assertEqual(search_commands.digest(picture), item["context_image_sha256"])
        self.assertEqual({"width": 10}, item["context_image_media"])


class LocalMetadataTests(ResolveFixtureCase):
    def test_metadata_without_a_file_is_refused_and_without_metadata_it_is_a_no_op(self):
        item = _candidate()
        search_commands._resolve_local_metadata(item, _args())  # pylint: disable=protected-access
        self.assertEqual(_candidate(), item)
        for changes in ({"asset_type": "video"}, {"title": "t"}, {"captured_at": "2026-01-01"}):
            with self.subTest(changes=changes), self.assertRaisesRegex(ValueError, "needs --file"):
                search_commands._resolve_local_metadata(_candidate(), _args(**changes))  # pylint: disable=protected-access

    def test_the_asset_type_is_inferred_from_the_file_and_must_agree_with_it(self):
        item = _candidate()
        photo = str(self._file("photo.jpg", b"\xff\xd8\xff\xe0"))
        search_commands._resolve_local_metadata(item, _args(file=photo))  # pylint: disable=protected-access
        self.assertEqual(("image", "image"), (item["asset_type"], item["media"]["kind"]))
        clip = _candidate()
        search_commands._resolve_local_metadata(clip, _args(file="/x/clip.mp4"))  # pylint: disable=protected-access
        self.assertEqual(("video", "video"), (clip["asset_type"], clip["media"]["kind"]))
        with self.assertRaisesRegex(ValueError, "asset-type does not match"):
            search_commands._resolve_local_metadata(
                _candidate(), _args(file="/x/clip.mp4", asset_type="web_screenshot")
            )  # pylint: disable=protected-access

    def test_every_image_format_of_the_cli_is_recorded_as_an_image(self):
        starts = (
            (b"\x89PNG\r\n\x1a\n", (".png", ".PNG", "")),
            (b"\xff\xd8\xff", (".jpg", ".jpeg", ".jfif", ".jif", ".jpe", ".png")),
            (b"RIFF\0\0\0\0WEBP", (".webp",)),
            (b"BM", (".bmp",)),
            (b"II*\0", (".tif", ".tiff", ".TIF")),
            (b"MM\0*", (".tif",)),
        )
        for start, suffix in ((start, suffix) for start, suffixes in starts for suffix in suffixes):
            with self.subTest(suffix=suffix):
                item = _candidate()
                photo = str(self._file("photo" + suffix, start))
                search_commands._resolve_local_metadata(item, _args(file=photo))  # pylint: disable=protected-access
                self.assertEqual(("image", "image"), (item["asset_type"], item["media"]["kind"]))

    def test_a_gif_is_still_recorded_as_a_video(self):
        item = _candidate()
        loop = str(self._file("loop.gif", b"GIF89a"))
        search_commands._resolve_local_metadata(item, _args(file=loop))  # pylint: disable=protected-access
        self.assertEqual(("video", "video"), (item["asset_type"], item["media"]["kind"]))

    def test_a_heic_heif_or_avif_photo_is_refused_before_it_is_read_and_says_what_to_do(self):
        for name in ("photo.HEIC", "photo.heif", "photo.avif", "photo.NEF", "photo.dng"):
            for asset_type in (None, "image"):
                args = _args(file=str(self._file(name)), asset_type=asset_type)
                with (
                    self.subTest(name=name, asset_type=asset_type),
                    patch.object(search_commands, "probe") as probed,
                    self.assertRaisesRegex(ValueError, "[Cc]onvert .* JPG or PNG"),
                ):
                    search_commands._resolve_build_candidate(args)  # pylint: disable=protected-access
                probed.assert_not_called()

    def test_title_and_capture_date_are_recorded_and_a_bad_date_is_refused(self):
        item = _candidate()
        search_commands._resolve_local_metadata(  # pylint: disable=protected-access
            item, _args(file="/x/clip.mp4", title="Rocket", captured_at="2026-03-04T05:06:07")
        )
        self.assertEqual(("Rocket", "2026-03-04T05:06:07"), (item["title"], item["captured_at"]))
        with self.assertRaises(ValueError):
            search_commands._resolve_local_metadata(  # pylint: disable=protected-access
                _candidate(), _args(file="/x/clip.mp4", captured_at="yesterday")
            )


@skip_unless_ffmpeg
class HdrFileTests(ResolveFixtureCase):
    def test_an_hdr_file_is_recorded_with_a_warning_about_its_colors(self):
        sdr, hdr = self.base / "sdr.mp4", self.base / "hdr.mp4"
        synth_video(sdr, duration=1)
        mark_hdr(sdr, hdr)
        for path, codes in ((sdr, []), (hdr, ["PREVIEW_LIMITATION"])):
            with self.subTest(path.name):
                recorded = run_cli("resolve", "--file", path, project=self.base / "project")
                self.assertEqual(codes, [warning["code"] for warning in recorded.get("warnings", [])])
        self.assertIn("HDR", recorded["warnings"][0]["message"])


class SourceInfoAndShotTests(unittest.TestCase):
    def test_the_source_url_must_be_public_https_and_the_creator_is_recorded(self):
        with (
            patch("getbrolls.http.public_url", return_value=None),
            self.assertRaisesRegex(ValueError, "public HTTPS URL"),
        ):
            search_commands._resolve_source_info(  # pylint: disable=protected-access
                _candidate(), _args(file="/x/a.mp4", source_url="http://user:pw@example.test/")
            )
        item = _candidate()
        with patch("getbrolls.http.public_url", return_value="https://example.test/a") as public:
            search_commands._resolve_source_info(  # pylint: disable=protected-access
                item, _args(file="/x/a.mp4", source_url="https://example.test/a", creator="creator")
            )
        public.assert_called_once_with("https://example.test/a")
        self.assertEqual(("https://example.test/a", "creator"), (item["source_url"], item["creator"]["name"]))

    def test_the_source_url_is_exclusive_to_a_local_file_and_the_creator_is_not(self):
        item = _candidate()
        search_commands._resolve_source_info(item, _args())  # pylint: disable=protected-access
        self.assertEqual(_candidate(), item)
        search_commands._resolve_source_info(item, _args(creator="creator"))  # pylint: disable=protected-access
        self.assertEqual("creator", item["creator"]["name"])
        with self.assertRaisesRegex(ValueError, "only applies with --file"):
            search_commands._resolve_source_info(  # pylint: disable=protected-access
                _candidate(), _args(source_url="https://example.test/a")
            )

    def test_only_a_creator_needs_no_url(self):
        item = _candidate()
        search_commands._resolve_source_info(item, _args(file="/x/a.mp4", creator="creator"))  # pylint: disable=protected-access
        self.assertEqual("creator", item["creator"]["name"])
        self.assertNotIn("source_url", item)

    def test_the_shot_suffixes_the_id_and_a_bad_shot_is_refused(self):
        item = _candidate()
        search_commands._resolve_shot_suffix(item, _args())  # pylint: disable=protected-access
        self.assertEqual("c1", item["id"])
        search_commands._resolve_shot_suffix(item, _args(shot="beat_1-a"))  # pylint: disable=protected-access
        self.assertEqual(("c1:shot:beat_1-a", "beat_1-a"), (item["id"], item["shot"]))
        for bad in ("with space", "x" * 81, "a:b"):
            with self.subTest(shot=bad), self.assertRaisesRegex(ValueError, "--shot"):
                search_commands._resolve_shot_suffix(_candidate(), _args(shot=bad))  # pylint: disable=protected-access


if __name__ == "__main__":
    unittest.main()
