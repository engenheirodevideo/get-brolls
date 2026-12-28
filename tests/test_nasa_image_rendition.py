"""A NASA photo is delivered in the original version, not as the 1280 px copy.

`search --provider nasa --media image` → `fetch` delivered `~medium.jpg`
(1280x1018) even with `~orig.jpg` published in the same item. A video came in `~medium.mp4`,
which is 720p, even with the 1080p `~large.mp4` published.
"""

import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

# The skill's personal folder goes to a temp dir: no test touches ~/.getbrolls.
import _isolation  # noqa: F401  (import effect: sets GB_HOME)  # pylint: disable=unused-import
from _media import skip_unless_ffmpeg, synth_image
from _paths import ROOT  # noqa: F401  (import effect: puts scripts/ on sys.path)  # pylint: disable=unused-import

from getbrolls import acquisition, cli, http, providers
from getbrolls.ledger import Ledger
from getbrolls.models import approve, candidate

VIDEO_BASE = "https://images-assets.nasa.gov/video/KSC-1/KSC-1"
IMAGE_BASE = "https://images-assets.nasa.gov/image/S69-1/S69-1"


def assets(*hrefs):
    return {"collection": {"items": [{"href": href} for href in hrefs]}}


class NasaImageRendition(unittest.TestCase):
    def _urls(self, payload, suffixes):
        with patch.object(providers, "get_json", return_value=payload):
            return providers._nasa_asset_urls("S69-1", suffixes)

    def test_an_image_prefers_the_original_over_medium(self):
        payload = assets(
            IMAGE_BASE + "~thumb.jpg",
            IMAGE_BASE + "~medium.jpg",
            IMAGE_BASE + "~small.jpg",
            IMAGE_BASE + "~orig.jpg",
            IMAGE_BASE + "~large.jpg",
            IMAGE_BASE + "~metadata.json",
        )
        urls = self._urls(payload, providers.NASA_IMAGE_SUFFIXES)
        self.assertEqual(
            [IMAGE_BASE + tag + ".jpg" for tag in ("~orig", "~large", "~medium", "~small", "~thumb")],
            urls,
        )

    def test_without_an_original_the_largest_rendition_wins(self):
        payload = assets(IMAGE_BASE + "~small.jpg", IMAGE_BASE + "~medium.jpg", IMAGE_BASE + "~large.jpg")
        self.assertEqual(IMAGE_BASE + "~large.jpg", self._urls(payload, providers.NASA_IMAGE_SUFFIXES)[0])

    def test_refresh_used_by_fetch_hands_out_the_original_image(self):
        payload = assets(IMAGE_BASE + "~medium.jpg", IMAGE_BASE + "~orig.jpg")
        item = {"provider": "nasa", "source_id": "S69-1", "media": {"kind": "image"}}
        with patch.object(providers, "get_json", return_value=payload):
            self.assertEqual(IMAGE_BASE + "~orig.jpg", providers.refresh(item)["media_url"])

    def test_a_video_comes_in_the_1080p_copy_and_falls_back_to_the_others(self):
        tags = ("~orig", "~preview", "~medium", "~mobile", "~large", "~small")
        payload = assets(*(VIDEO_BASE + tag + ".mp4" for tag in tags), VIDEO_BASE + "~medium_thumb_00001.png")
        item = {"provider": "nasa", "source_id": "KSC-1", "media": {"kind": "video"}}
        with patch.object(providers, "get_json", return_value=payload):
            fresh = providers.refresh(item)
        self.assertEqual(VIDEO_BASE + "~large.mp4", fresh["media_url"])
        order = ("~medium", "~orig", "~small", "~mobile", "~preview")
        self.assertEqual([VIDEO_BASE + tag + ".mp4" for tag in order], fresh["media_url_fallbacks"])

    def test_a_video_without_the_1080p_copy_keeps_medium_before_the_heavy_original(self):
        payload = assets(VIDEO_BASE + "~orig.mp4", VIDEO_BASE + "~medium.mp4", VIDEO_BASE + "~small.mp4")
        self.assertEqual(VIDEO_BASE + "~medium.mp4", self._urls(payload, (".mp4",))[0])

    def test_a_tiff_original_loses_to_every_jpg(self):
        payload = assets(
            IMAGE_BASE + "~orig.tif",
            IMAGE_BASE + "~large.jpg",
            IMAGE_BASE + "~small.jpg",
        )
        self.assertEqual(
            [IMAGE_BASE + "~large.jpg", IMAGE_BASE + "~small.jpg", IMAGE_BASE + "~orig.tif"],
            self._urls(payload, providers.NASA_IMAGE_SUFFIXES),
        )

    def test_refresh_lists_the_smaller_renditions_as_fallbacks(self):
        payload = assets(IMAGE_BASE + "~medium.jpg", IMAGE_BASE + "~orig.jpg", IMAGE_BASE + "~large.jpg")
        item = {"provider": "nasa", "source_id": "S69-1", "media": {"kind": "image"}}
        with patch.object(providers, "get_json", return_value=payload):
            fresh = providers.refresh(item)
        self.assertEqual([IMAGE_BASE + "~large.jpg", IMAGE_BASE + "~medium.jpg"], fresh["media_url_fallbacks"])


class NasaDetailsMediaType(unittest.TestCase):
    """`resolve --url images.nasa.gov/details/<id>` accepts only photo and video."""

    def test_nasa_audio_item_is_refused(self):
        search = {"collection": {"items": [{"data": [{"nasa_id": "Apollo-11-audio", "media_type": "audio"}]}]}}
        with (
            patch.object(providers, "get_json", return_value=search) as fetched,
            self.assertRaises(http.ProviderError) as caught,
        ):
            providers.resolve("https://images.nasa.gov/details/Apollo-11-audio")
        self.assertIn("is audio", str(caught.exception))
        self.assertIn("Apollo-11-audio", str(caught.exception))
        # It refuses before looking for the files of the item.
        self.assertEqual(1, fetched.call_count)


class _Sized(io.BytesIO):
    """A minimal HTTPS response with the `Content-Length` that the test chooses."""

    def __init__(self, payload, length):
        super().__init__(payload)
        self.headers = {"Content-Length": str(length)}
        self.status = 200

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
        return False


class SizeCapFallsBackToASmallerRendition(unittest.TestCase):
    """An original over the download limit does not fail the collection; the next smaller version is used."""

    def test_fetch_uses_the_next_rendition_when_the_original_is_over_the_cap(self):

        body = b"\xff\xd8\xff\xe0" + b"0" * 64
        asked = []

        class Opener:
            def open(self, request, timeout=None):
                asked.append(request.full_url)
                huge = request.full_url.endswith("~orig.jpg")
                return _Sized(b"" if huge else body, 600 * 1024 * 1024 if huge else len(body))

        fresh = {
            "media_url": IMAGE_BASE + "~orig.jpg",
            "media_url_fallbacks": [IMAGE_BASE + "~large.jpg", IMAGE_BASE + "~medium.jpg"],
        }
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(http, "_opener", Opener),
            patch.object(http, "record_warning") as warned,
        ):
            target = Path(tmp) / "out.part"
            used = http.download_rendition(fresh, target)
            self.assertEqual(body, target.read_bytes())
        self.assertEqual(IMAGE_BASE + "~large.jpg", used)
        self.assertEqual([IMAGE_BASE + "~orig.jpg", IMAGE_BASE + "~large.jpg"], asked)
        warned.assert_called_once()
        self.assertEqual("SMALLER_VERSION", warned.call_args.args[0])
        self.assertIn("over the download limit of 512 MB", warned.call_args.args[1])

    def test_without_fallbacks_the_cap_error_is_kept(self):

        class Opener:
            def open(self, request, timeout=None):
                return _Sized(b"", 600 * 1024 * 1024)

        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(http, "_opener", Opener),
            self.assertRaises(http.ProviderError) as caught,
        ):
            http.download_rendition({"media_url": VIDEO_BASE + "~medium.mp4"}, Path(tmp) / "x.part")
        self.assertIn("over the download limit", str(caught.exception))

    @skip_unless_ffmpeg
    def test_fetch_of_a_nasa_photo_delivers_the_smaller_rendition_over_the_cap(self):
        """The real path of `fetch`: the NASA API (mocked) builds the versions, and the `~orig`
        over the limit falls back to `~large`, with nothing injected into `refresh`."""

        with tempfile.TemporaryDirectory() as tmp:
            jpg = Path(tmp) / "large.jpg"
            synth_image(jpg, size="96x64")
            body = jpg.read_bytes()
            asked = []

            class Opener:
                def open(self, request, timeout=None):
                    asked.append(request.full_url)
                    huge = request.full_url.endswith("~orig.jpg")
                    return _Sized(b"" if huge else body, 600 * 1024 * 1024 if huge else len(body))

            ledger = Ledger(tmp)
            item = candidate("nasa", "S69-1", "Saturn V", "https://images.nasa.gov/details/S69-1")
            item["media"]["kind"] = "image"
            item["asset_type"] = "image"
            item["media_url"] = IMAGE_BASE + "~medium.jpg"
            item["acquisition"].update({"status": "available", "method": "https", "evidence": []})
            approve(item, "reviewer")
            item["rights"].update(status="permitted", evidence=["Conditions checked on the item page"])
            ledger.save_many("fixture", [ledger.add(item)])
            payload = assets(
                IMAGE_BASE + "~thumb.jpg",
                IMAGE_BASE + "~orig.jpg",
                IMAGE_BASE + "~medium.jpg",
                IMAGE_BASE + "~large.jpg",
                IMAGE_BASE + "~metadata.json",
            )
            with patch.object(providers, "get_json", return_value=payload), patch.object(http, "_opener", Opener):
                result = cli.main(["fetch", "--project", tmp, "--candidate", item["id"]])
            delivered = Path(tmp) / "brolls" / result["output"]["path"]
            self.assertEqual(body, delivered.read_bytes())
        self.assertEqual([IMAGE_BASE + "~orig.jpg", IMAGE_BASE + "~large.jpg"], asked)

    @skip_unless_ffmpeg
    def test_static_preview_of_a_nasa_photo_uses_the_smaller_rendition_over_the_cap(self):
        """The static preview of the photo (`cache_direct_media`) follows the same versions as
        `fetch`: the `~orig` over the limit falls back to `~large` instead of failing."""
        with tempfile.TemporaryDirectory() as tmp:
            jpg = Path(tmp) / "large.jpg"
            synth_image(jpg, size="96x64")
            body = jpg.read_bytes()
            asked = []

            class Opener:
                def open(self, request, timeout=None):
                    asked.append(request.full_url)
                    huge = request.full_url.endswith("~orig.jpg")
                    return _Sized(b"" if huge else body, 600 * 1024 * 1024 if huge else len(body))

            item = candidate("nasa", "S69-1", "Saturn V", "https://images.nasa.gov/details/S69-1")
            item["media"]["kind"] = "image"
            item["media_url"] = IMAGE_BASE + "~medium.jpg"
            payload = assets(IMAGE_BASE + "~orig.jpg", IMAGE_BASE + "~medium.jpg", IMAGE_BASE + "~large.jpg")
            with patch.object(providers, "get_json", return_value=payload), patch.object(http, "_opener", Opener):
                cached = acquisition.cache_direct_media(Ledger(tmp), item)
            self.assertEqual(body, Path(cached).read_bytes())
            self.assertEqual(".jpg", Path(cached).suffix)
        self.assertEqual([IMAGE_BASE + "~orig.jpg", IMAGE_BASE + "~large.jpg"], asked)


if __name__ == "__main__":
    unittest.main()
