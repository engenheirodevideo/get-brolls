"""Characterization test for `providers._pick_largest`, the helper extracted from
`_pexels_rows` and `_pixabay_rows`. The Pexels case (1080p is preferred to a 4K file) already
had coverage in `test_remote_providers.py`; this file covers the same behavior
on the Pixabay side, which had no test for the limit of 1920 px.
"""

import os
import unittest
from unittest.mock import patch

import _isolation  # noqa: F401  (import effect: sets GB_HOME)  # pylint: disable=unused-import
from _paths import ROOT  # noqa: F401  (import effect: puts scripts/ on sys.path)  # pylint: disable=unused-import
from _timing import best_of

from getbrolls import providers


class PixabayPicksLargestFittingVariantTests(unittest.TestCase):
    @patch.dict(os.environ, {"PIXABAY_API_KEY": "fixture-key"})
    @patch.object(providers, "get_json")
    def test_pixabay_falls_back_to_the_largest_when_nothing_fits(self, get):
        get.return_value = {
            "hits": [
                {
                    "id": 2,
                    "tags": "fixture",
                    "pageURL": "https://pixabay.com/videos/fixture-2/",
                    "user": "Fixture",
                    "duration": 9,
                    "videos": {
                        "large": {
                            "url": "https://cdn.pixabay.com/8k.mp4",
                            "width": 7680,
                            "height": 4320,
                            "thumbnail": "https://cdn.pixabay.com/8k-thumb.jpg",
                        },
                        "medium": {
                            "url": "https://cdn.pixabay.com/4k.mp4",
                            "width": 3840,
                            "height": 2160,
                            "thumbnail": "https://cdn.pixabay.com/4k-thumb.jpg",
                        },
                    },
                }
            ]
        }
        item = providers.search("pixabay", "laboratory", 1)[0]
        self.assertEqual(item["media_url"], "https://cdn.pixabay.com/8k.mp4")
        self.assertEqual(item["media"]["height"], 4320)

    @patch.dict(os.environ, {"PIXABAY_API_KEY": "fixture-key"})
    @patch.object(providers, "get_json")
    def test_pixabay_prefers_full_hd_over_4k(self, get):
        get.return_value = {
            "hits": [
                {
                    "id": 1,
                    "tags": "fixture",
                    "pageURL": "https://pixabay.com/videos/fixture-1/",
                    "user": "Fixture",
                    "duration": 9,
                    "videos": {
                        "large": {
                            "url": "https://cdn.pixabay.com/4k.mp4",
                            "width": 3840,
                            "height": 2160,
                            "thumbnail": "https://cdn.pixabay.com/4k-thumb.jpg",
                        },
                        "medium": {
                            "url": "https://cdn.pixabay.com/hd.mp4",
                            "width": 1920,
                            "height": 1080,
                            "thumbnail": "https://cdn.pixabay.com/hd-thumb.jpg",
                        },
                    },
                }
            ]
        }
        item = providers.search("pixabay", "laboratory", 1)[0]
        self.assertEqual(item["media_url"], "https://cdn.pixabay.com/hd.mp4")
        self.assertEqual(item["media"]["height"], 1080)


class PickLargestUnitTests(unittest.TestCase):
    def test_returns_empty_dict_for_no_variants(self):
        self.assertEqual({}, providers._pick_largest([]))

    def test_default_cap_is_1920(self):
        variants = [
            {"width": 1920, "height": 1080},
            {"width": 3840, "height": 2160},
        ]
        self.assertEqual({"width": 1920, "height": 1080}, providers._pick_largest(variants))

    def test_custom_cap_is_honoured(self):
        variants = [
            {"width": 1280, "height": 720},
            {"width": 1920, "height": 1080},
        ]
        self.assertEqual({"width": 1280, "height": 720}, providers._pick_largest(variants, cap=1280))


class FieldTextTests(unittest.TestCase):
    """`providers._text`: a field of the Commons metadata, which comes as HTML, as plain text."""

    def test_tags_go_and_an_open_angle_bracket_stays(self):
        for raw, text in (
            ('<a href="https://example.org/u">Author</a> &amp; <b>co</b>', "Author & co"),
            ("a < b", "a < b"),
            ("<b>a</b> < b", "a < b"),
            ("a <> b", "a <> b"),
            ("a < b <i>c</i>", "a c"),
            ("", ""),
            (None, ""),
        ):
            with self.subTest(raw=raw):
                self.assertEqual(text, providers._text(raw))

    def test_many_open_angle_brackets_cost_little(self):
        text = "<" * 100_000
        spent, out = best_of(lambda: providers._text(text), 1.0, samples=2)
        self.assertEqual(text, out)
        self.assertLess(spent, 1.0)


class MissingKeyTests(unittest.TestCase):
    def test_a_missing_key_says_where_to_put_it(self):
        for name, key in providers.KEYS.items():
            with (
                self.subTest(name),
                patch.dict(os.environ, clear=True),
                self.assertRaisesRegex(providers.ProviderError, f"{key} in the `.env` file .* to use {name}"),
            ):
                providers.search(name, "rocket")


if __name__ == "__main__":
    unittest.main()
