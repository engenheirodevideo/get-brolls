"""Every field that an outside source controls is escaped or checked in review.html."""

import html
import tempfile
import unittest
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

import _isolation  # noqa: F401  (import side effect: defines GB_HOME)  # pylint: disable=unused-import
import _paths  # noqa: F401  (import side effect: puts scripts/ on sys.path)  # pylint: disable=unused-import

from getbrolls.ledger import Ledger, validate_manifest
from getbrolls.models import candidate, set_segment
from getbrolls.rendering import _render_item, render, safe_preview_url
from getbrolls.storyboard import TrustedHtml, render_page

TEXT_PAYLOADS = (
    "<script>alert(1)</script>",
    '"><img src=x onerror=alert(1)>',
    "</template><script>alert(1)</script>",
)
URL_PAYLOADS = ("javascript:alert(1)", " JaVaScRiPt:alert(1)", "data:text/html,<script>alert(1)</script>")
# The two forms of a file URL: with no host (an empty authority) and with the host written.
FILE_URLS = tuple(urlunsplit(("file", host, "/etc/passwd", "", "")) for host in ("", "localhost"))
# Names that the manifest accepts and that the page gets as an encoded URL.
ENCODED_PATHS = {
    "previews/café.jpg": "previews/caf%C3%A9.jpg",
    "previews/my poster.jpg": "previews/my%20poster.jpg",
    "previews/-poster.jpg": "previews/-poster.jpg",
    "previews/写真/a (1) & b's.jpg": "previews/%E5%86%99%E7%9C%9F/a%20%281%29%20%26%20b%27s.jpg",
}
RAW_MARKERS = ("<script>alert", "<img src=x", "</template><script>alert", 'onerror=alert(1)>"')
URL_ATTRS = ("src", "href", "poster", "action", "formaction", "srcset", "xlink:href")
SAFE_DATA_PREFIXES = ("data:image/png;base64,", "data:,")
LOCAL_PATHS = ("poster_path", "gif_path", "contact_sheet_path", "context_path")


class AttributeCollector(HTMLParser):
    """The attributes of every tag of a page, as (tag, name, value)."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.attrs = []

    def handle_starttag(self, tag, attrs):
        self.attrs += [(tag, name, value or "") for name, value in attrs]


def attributes(page):
    collector = AttributeCollector()
    collector.feed(page)
    return collector.attrs


def escaped(value):
    return html.escape(str(value or ""))


def story_item(c):
    """What `render_page` gets for this candidate."""
    with tempfile.TemporaryDirectory() as folder:
        return _render_item(Ledger(folder), c, escaped)[1]


def hostile_candidate(text, url):
    c = candidate("youtube", "abc", text)
    set_segment(c, 7, 12)  # before the fields: a new range takes the preview and the clip out of the item
    c["id"] = f"youtube:{text}"
    c["source_id"] = text
    c["source_url"] = url
    c["creator"] = {"name": text, "url": url}
    c["match"] = {"kind": "literal", "reason": text}
    c["narration"] = text
    c["captured_at"] = text
    c["rights"].update(status=text, license_name=text, license_url=url, attribution=text, evidence=[text])
    c["preview"].update(
        **dict.fromkeys(LOCAL_PATHS, url),
        poster_url=url,
        embed_url=url,
        warning=text,
        frame_times_s=[7.0, 8.0],
        sheet_grid=[2, 1],
        sheet_labels=False,
    )
    c["output"]["path"] = url
    c["local_path"] = text
    return c


def page_of(c):
    """review.html of a project with this one candidate."""
    with tempfile.TemporaryDirectory() as folder:
        ledger = Ledger(folder)
        ledger.data["items"].append(c)
        return Path(render(ledger)).read_text(encoding="utf-8")


def render_hostile(text, url):
    """The page of the item with `url` in every field, and the page of the project with what the manifest takes.

    The manifest refuses a local path outside `previews/` and `clips/`: only the page builder gets it in those fields."""
    c = hostile_candidate(text, url)
    built = render_page([story_item(c)])
    c["preview"].update(dict.fromkeys(LOCAL_PATHS))
    c["output"]["path"] = None
    return built + page_of(c)


def render_clean_poster(text):
    """The same hostile text, with valid local paths, so that every part of the card is on the page."""
    c = hostile_candidate(text, "https://www.youtube.com/watch?v=abc")
    c["preview"].update(
        poster_path="previews/a.jpg",
        gif_path="previews/a.gif",
        contact_sheet_path="previews/a-sheet.jpg",
        context_path="previews/a-context.jpg",
    )
    c["output"]["path"] = "clips/a.mp4"
    return page_of(c)


class HostileTextTest(unittest.TestCase):
    def assert_inert(self, page):
        for marker in RAW_MARKERS:
            self.assertNotIn(marker, page)
        found = attributes(page)
        for tag, name, _ in found:
            self.assertFalse(name.startswith("on"), f"event handler attribute {name} on <{tag}>")
        self.assertNotIn(("img", "src", "x"), found)

    def test_free_text_fields_are_escaped(self):
        for payload in TEXT_PAYLOADS:
            with self.subTest(payload=payload):
                self.assert_inert(render_clean_poster(payload))

    def test_free_text_fields_are_escaped_without_previews(self):
        for payload in TEXT_PAYLOADS:
            with self.subTest(payload=payload):
                self.assert_inert(render_hostile(payload, "https://www.youtube.com/watch?v=abc"))

    def test_page_level_text_is_escaped(self):
        for payload in TEXT_PAYLOADS:
            with self.subTest(payload=payload):
                self.assert_inert(render_page([], title=payload, subtitle=payload, note=payload))

    def test_review_payload_escapes_markup(self):
        page = render_clean_poster(TEXT_PAYLOADS[2])
        payload = page.split("window.GETBROLLS_REVIEW=", 1)[1].split(";</script>", 1)[0]
        self.assertNotIn("<", payload)
        self.assertNotIn(">", payload)


class HostileUrlTest(unittest.TestCase):
    """A URL with a scheme that runs code never reaches an attribute."""

    def assert_no_script_url(self, page):
        for tag, name, value in attributes(page):
            if name in URL_ATTRS or name.startswith("data-"):
                cleaned = "".join(ch for ch in value if ch > " ").lower()
                for scheme in ("javascript:", "vbscript:"):
                    self.assertFalse(cleaned.startswith(scheme), f"<{tag} {name}={value!r}>")
                if cleaned.startswith("data:"):
                    self.assertTrue(value.startswith(SAFE_DATA_PREFIXES), f"<{tag} {name}={value[:60]!r}>")
                self.assertFalse(value.startswith("//"), f"<{tag} {name}={value!r}>")

    def test_every_url_field_rejects_script_capable_schemes(self):
        for url in URL_PAYLOADS:
            with self.subTest(url=url):
                page = render_hostile("plain title", url)
                self.assert_no_script_url(page)
                self.assertNotIn(url, page)

    def test_the_file_url_samples_cover_an_empty_and_an_explicit_host(self):
        self.assertEqual(["", "localhost"], [urlsplit(url).netloc for url in FILE_URLS])
        for url in FILE_URLS:
            with self.subTest(url=url):
                self.assertEqual(("file", "/etc/passwd"), (urlsplit(url).scheme, urlsplit(url).path))
                self.assertTrue(url.removeprefix("file:").startswith("//"), url)

    def test_only_https_and_the_local_folders_get_through(self):
        refused = (
            "javascript:alert(1)",
            " JaVaScRiPt:alert(1)",
            "JAVASCRIPT:alert(1)",
            "\tjavascript:alert(1)",
            "java\nscript:alert(1)",
            "data:text/html,<script>",
            "vbscript:msgbox(1)",
            "//example.org/x.js",
            "http://example.com/x",
            "HTTPS://example.com/x",
            " https://example.com/x",
            "/etc/passwd",
            "previews/../secret",
            "previews/..\\..\\x",
            "previews/a\\b.jpg",
            "previews/..%2f..%2fx",
            "previews/..%2F..%2Fx",
            "previews/%2e%2e/x",
            "previews/%2E%2E/x",
            "previews/a%5cb",
            "previews/a%5Cb",
            "previews//example.org/x.js",
            "clips//x.mp4",
            "previews/a\nb.jpg",
            "previews/a\x00b.jpg",
            "previews/a\x7fb.jpg",
            *FILE_URLS,
            "https://user:pw@example.com/x",
            "https://127.0.0.1/x",
            None,
            7,
        )
        for value in refused:
            with self.subTest(value=value):
                self.assertIsNone(safe_preview_url(value))
        for value in (
            "previews/a.jpg",
            "clips/a.mp4",
            "previews/0123456789abcdef-r3-sheet.jpg",
            "previews/0123456789abcdef-ref-poster.jpg",
            "https://i.ytimg.com/vi/a/hq.jpg",
        ):
            with self.subTest(value=value):
                self.assertEqual(value, safe_preview_url(value))

    def test_a_relative_path_is_accepted_only_as_named_files_inside_its_folder(self):
        """A browser reads `..` before `?` and `#`, and drops a space at the end: only plain names, none empty."""
        refused = (
            "clips/..?x",
            "clips/..#x",
            "previews/.. ",
            "previews/..\t",
            "previews/",
            "clips/",
            "clips/a/",
            "previews/.",
            "previews/./a.jpg",
            "previews/a/./b.jpg",
            "previews/a/../b.jpg",
            "previews/a.jpg?x=1",
            "previews/a.jpg#x",
            "previews/a.jpg ",
            "previews/ a.jpg",
            "previews/.hidden.jpg",
            "previews/a;b.jpg",
            "previews/a:b.jpg",
            "previewsx/a.jpg",
        )
        for value in refused:
            with self.subTest(value=value):
                self.assertIsNone(safe_preview_url(value))
        for value in ("previews/a.jpg", "previews/sub/0123456789abcdef-r1.jpg", "previews/a_b-c.d.gif"):
            with self.subTest(value=value):
                self.assertEqual(value, safe_preview_url(value))

    def test_letters_of_any_alphabet_spaces_and_a_leading_dash_are_percent_encoded(self):
        for value, url in ENCODED_PATHS.items():
            with self.subTest(value=value):
                self.assertEqual(url, safe_preview_url(value))

    def test_the_manifest_accepts_exactly_the_paths_that_the_storyboard_shows(self):
        """A clip has one more rule: it is one file name, in no folder of its own."""
        names = [f"a{chr(code)}b.jpg" for code in (*range(0x100), 0x200D, 0x2028, 0x2029, 0xD800, 0xFF0F, 0x1F600)]
        names += [
            "",
            ".",
            "..",
            "...",
            ".a",
            "a.",
            " a",
            "a ",
            "-a",
            "_a",
            "a/",
            "/a",
            "a//b",
            "a/./b",
            "a/../b",
            "a/.b",
        ]
        paths = [f"{folder}/{name}" for folder in ("previews", "clips") for name in names]
        paths += [*ENCODED_PATHS, "previews", "previewsx/a", "Previews/a", "/previews/a", "", *URL_PAYLOADS]
        for field in (*LOCAL_PATHS, "output"):
            for path in paths:
                with self.subTest(field=field, path=path):
                    c = candidate("youtube", "abc", "Title")
                    if field == "output":
                        c["output"]["path"] = path
                    else:
                        c["preview"][field] = path
                    expected = safe_preview_url(path) is not None
                    if field == "output":
                        expected = expected and path.startswith("clips/") and path.count("/") == 1
                    try:
                        validate_manifest({"schema_version": 1, "items": [c]})
                        accepted = True
                    except ValueError:
                        accepted = False
                    self.assertEqual(expected, accepted)

    def test_a_name_to_encode_reaches_the_page_and_the_credits(self):
        for value, url in ENCODED_PATHS.items():
            with self.subTest(value=value), tempfile.TemporaryDirectory() as folder:
                c = candidate("youtube", "abc", "Title")
                c["preview"].update(dict.fromkeys(LOCAL_PATHS, value))
                c["output"]["path"] = "clips/" + value.rpartition("/")[2]
                self.assertEqual(url, story_item(c)["presenter"])
                ledger = Ledger(folder)
                ledger.data["items"].append(c)
                page = Path(render(ledger)).read_text(encoding="utf-8")
                sources = {text for tag, name, text in attributes(page) if tag == "img" and name == "src"}
                self.assertIn(url, sources)
                self.assertEqual(url == value, value in sources)
                credit = (Path(folder) / "brolls" / "credits.md").read_text(encoding="utf-8")
                self.assertIn(f"- File: {c['output']['path']}\n", credit)

    def test_relative_path_cannot_break_out_of_the_attribute(self):
        page = render_hostile("plain title", 'previews/a.jpg" onerror="alert(1)')
        self.assertNotIn('" onerror="', page)
        for _, name, _ in attributes(page):
            self.assertFalse(name.startswith("on"))


class TrustedContentTest(unittest.TestCase):
    """`render_page` only takes a `content` that its builder marked as escaped."""

    def test_plain_string_content_is_refused(self):
        with self.assertRaises(TypeError):
            render_page([{"title": "t", "content": "<p>x</p>"}])

    def test_missing_content_is_refused(self):
        with self.assertRaises(TypeError):
            render_page([{"title": "t"}])

    def test_trusted_content_is_interpolated_verbatim(self):
        page = render_page([{"title": "t", "content": TrustedHtml("<p>x</p>")}])
        self.assertIn('<section class="pane material"><p>x</p></section>', page)

    def test_every_key_render_page_reads_is_escaped(self):
        c = hostile_candidate("plain title", "https://www.youtube.com/watch?v=abc")
        c["preview"].update(poster_path="previews/a.jpg", gif_path="previews/a.gif")
        keys = {*story_item(c), "title", "time", "narration", "presenter", "presenterLabel", "gif", "poster", "person"}
        keys.discard("content")
        for payload in TEXT_PAYLOADS:
            with self.subTest(payload=payload):
                item = {**dict.fromkeys(keys, payload), "content": TrustedHtml("")}
                page = render_page([item], title=payload, subtitle=payload, note=payload)
                for marker in RAW_MARKERS:
                    self.assertNotIn(marker, page)
                for tag, name, _ in attributes(page):
                    self.assertFalse(name.startswith("on"), f"<{tag} {name}>")

    def test_builder_returns_trusted_content(self):
        c = hostile_candidate("plain title", "https://www.youtube.com/watch?v=abc")
        self.assertIsInstance(story_item(c)["content"], TrustedHtml)


if __name__ == "__main__":
    unittest.main()
