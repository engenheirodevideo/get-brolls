"""Built-in sources go back to the URL filter of 2.5.0; the broad filter of secret queries
only applies to a URL that came from a plugin. A plugin `source_id` has only safe
characters, and the id of a candidate is quoted in a suggested command."""

import unittest
from unittest.mock import patch

import _isolation  # noqa: F401  (import effect: sets GB_HOME)  # pylint: disable=unused-import
from _paths import ROOT  # noqa: F401  (import effect: puts scripts/ on sys.path)  # pylint: disable=unused-import

from getbrolls import _paths, acquisition, http
from getbrolls.http import ProviderError
from getbrolls.models import candidate
from getbrolls.sdk import guard

BUILTIN_SHAPES = (
    "https://v16-webapp.tiktok.com/v/abc.mp4?x-signature=AbC123&x-expires=9",
    "https://scontent.cdninstagram.com/v/t51/p.jpg?ig_cache_key=MzA5ODc%3D&stp=dst",
    "https://example.org/list?page_token=2",
    "https://example.org/list?sort_key=date",
    "https://example.org/doc?doc_key=1&share_token=abc",
    "https://example.org/p?policy=privacy&pwd=1",
)


class PublicUrlScopeTests(unittest.TestCase):
    def test_builtin_paths_keep_the_250_filter(self):
        for url in BUILTIN_SHAPES:
            with self.subTest(url=url):
                self.assertEqual(url, http.public_url(url))

    def test_strict_filter_still_drops_them_for_plugins(self):
        for url in BUILTIN_SHAPES:
            with self.subTest(url=url):
                self.assertIsNone(http.public_url(url, strict=True))
                self.assertIsNone(guard.public_url(url))

    def test_exact_secret_names_are_dropped_everywhere(self):
        for url in (
            "https://x.example/v?token=1",
            "https://x.example/v?X-Amz-Signature=1",
            "https://x.example/v?sig=a",
        ):
            with self.subTest(url=url):
                self.assertIsNone(http.public_url(url))
                self.assertIsNone(http.public_url(url, strict=True))


def raw(source_id):
    item = candidate("demo", "1", "Demo", "https://demo.example/v/1")
    item["source_id"] = source_id
    item["id"] = f"demo:{source_id}"
    return item


class SourceIdTests(unittest.TestCase):
    def test_unsafe_source_ids_are_refused_and_logged(self):
        for bad in ("a1$(touch${IFS}/x)", "with space", "a;b", "x" * 129, "", "a/b", "ação"):
            with self.subTest(bad=bad):
                with (
                    self.assertLogs("getbrolls.sdk", level="WARNING") as cm,
                    self.assertRaises(ProviderError) as caught,
                ):
                    guard.plugin_candidate(raw(bad), "demo", "demo")
                self.assertIn("the source_id in demo is not valid", str(caught.exception))
                self.assertIn("event=plugin_candidate_refused", "\n".join(cm.output))

    def test_safe_source_ids_pass(self):
        for good in ("abc-1.2:x_y", "0" * 128, "a1b2c3d4e5f6a7b8"):
            with self.subTest(good=good):
                self.assertEqual(f"demo:{good}", guard.plugin_candidate(raw(good), "demo", "demo")["id"])


class SuggestedCommandQuotingTests(unittest.TestCase):
    def test_an_unsafe_id_is_quoted_whatever_its_source(self):
        for provider, ident in (("inj", "inj:a1$(touch x)"), ("nasa", "nasa:Ultimate Saturn V:shot:space")):
            c = {"id": ident, "provider": provider, "media": {"kind": "video"}}
            # On Windows no quotes keep `$(` out of PowerShell and Git Bash: it never goes into the command.
            for os_name, quoted in (("posix", f"'{ident}'"), ("nt", f'"{ident.replace("$(", "?(")}"')):
                with (
                    self.subTest(provider=provider, os_name=os_name),
                    patch.object(_paths, "_os_name", return_value=os_name),
                ):
                    self.assertIn(f"preview --candidate {quoted} --start", acquisition.fetch_stage_message(c))

    def test_a_safe_id_is_unchanged(self):
        youtube = {"id": "youtube:a-b_C1:shot:opening", "provider": "youtube"}
        self.assertEqual(youtube["id"], acquisition.candidate_arg(youtube))
        safe = {"id": "demo:abc-1", "provider": "demo", "media": {"kind": "image"}}
        self.assertIn("preview --candidate demo:abc-1 --reference-only", acquisition.fetch_stage_message(safe))


if __name__ == "__main__":
    unittest.main()
