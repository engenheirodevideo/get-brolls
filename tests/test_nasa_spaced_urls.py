"""The NASA archive publishes ids with spaces, and the whole flow broke because of that.

Against the real API, `search --provider nasa --query "Artemis I launch SLS"` returns
items whose file lives at `.../Artemis I Launch 2022 CU tracking from Press Site_
compressed~medium.mp4`. The next `inspect --candidate` and `preview` died in
`http.download` with `InvalidURL: URL can't contain control characters`, and the search
report still showed `media.kind: None`. This test repeats the exact sequence with the
API and the network mocked: it proves that the URL comes out percent-encoded and that the three
commands get to the end.
"""

import io
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

# The skill's personal folder goes to a temp dir: no test touches ~/.getbrolls.
import _isolation  # noqa: F401  (import effect: sets GB_HOME)  # pylint: disable=unused-import
from _media import synth_video
from _paths import ROOT  # noqa: F401  (import effect: puts scripts/ on sys.path)  # pylint: disable=unused-import

from getbrolls import cli, http, providers

NASA_ID = "Artemis I Launch 2022 CU tracking from Press Site_compressed"
BASE = "https://images-assets.nasa.gov/video/" + NASA_ID + "/" + NASA_ID
MEDIA_URL = BASE + "~medium.mp4"
POSTER_URL = BASE + "~thumb.jpg"


def _search_payload():
    return {
        "collection": {
            "items": [
                {
                    "data": [
                        {
                            "nasa_id": NASA_ID,
                            "title": "Artemis I Launch",
                            "media_type": "video",
                            "center": "KSC",
                        }
                    ],
                    "links": [{"rel": "preview", "href": POSTER_URL}],
                }
            ]
        }
    }


def _asset_payload():
    return {
        "collection": {
            "items": [
                {"href": BASE + "~orig.mp4"},
                {"href": MEDIA_URL},
                {"href": BASE + "~metadata.json"},
            ]
        }
    }


class _Response(io.BytesIO):
    """The minimum that `http.download` uses from an HTTPS response."""

    def __init__(self, payload):
        super().__init__(payload)
        self.headers = {"Content-Length": str(len(payload))}

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
        return False


@unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg required")
class NasaSpacedUrlFlow(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # It lives for the whole test (or class); addCleanup/tearDownClass already does the cleanup.
        cls._tmp = tempfile.TemporaryDirectory()  # pylint: disable=consider-using-with
        source = Path(cls._tmp.name) / "fixture.mp4"
        synth_video(source, size="320x180", duration=6, rate=10)
        cls.media_bytes = source.read_bytes()

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def _get_json(self, url, params=None, headers=None, cache_ttl=0):
        if url.startswith("https://images-api.nasa.gov/search"):
            return _search_payload()
        if url.startswith("https://images-api.nasa.gov/asset/"):
            return _asset_payload()
        raise AssertionError(f"unexpected request to the API: {url}")

    def test_search_inspect_and_preview_survive_an_id_with_spaces(self):
        requested = []
        media = self.media_bytes

        class _Opener:
            def open(self, request, timeout=None):
                requested.append(request.full_url)
                return _Response(media)

        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(providers, "get_json", side_effect=self._get_json),
            patch.object(http, "_opener", _Opener),
        ):
            found = cli.main(
                ["search", "--project", tmp, "--provider", "nasa", "--query", "Artemis I launch SLS", "--limit", "1"]
            )
            item = found["items"][0]
            # The search already hands over the usable file and says what it is.
            self.assertNotIn(" ", item["media_url"])
            self.assertIn("%20", item["media_url"])
            self.assertNotIn(" ", item["preview"]["poster_url"])
            self.assertEqual("video", item["media"]["kind"])

            looked = cli.main(["inspect", "--project", tmp, "--candidate", item["id"], "--query", "Artemis"])
            self.assertAlmostEqual(6.0, looked["duration_s"], delta=0.5)

            preview = cli.main(["preview", "--project", tmp, "--candidate", item["id"], "--start", "0", "--end", "5"])
            sheet = preview["preview"]["contact_sheet_path"]
            self.assertTrue((Path(tmp) / "brolls" / sheet).is_file(), preview)

        # No request went out with a raw space, and the file whose id has spaces was really requested.
        self.assertTrue(requested)
        for url in requested:
            self.assertNotIn(" ", url, requested)
        self.assertIn(MEDIA_URL.replace(" ", "%20"), requested)

    def test_an_already_encoded_path_is_left_alone(self):
        encoded = "https://images-assets.nasa.gov/video/a%20b/a%20b~medium.mp4"
        self.assertEqual(encoded, http.encoded_url(encoded))
        self.assertEqual(encoded, http.encoded_url(http.encoded_url(encoded.replace("%20", " "))))
        # Query and host stay as they are; only the path is escaped.
        self.assertEqual(
            "https://host.example/a%20b?q=a b",
            http.encoded_url("https://host.example/a b?q=a b"),
        )


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
