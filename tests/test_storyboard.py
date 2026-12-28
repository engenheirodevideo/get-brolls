import base64
import re
import tempfile
import unittest
from html import escape
from pathlib import Path

import _isolation  # noqa: F401  (import effect: sets GB_HOME)  # pylint: disable=unused-import
from _paths import ROOT

from getbrolls.ledger import Ledger
from getbrolls.models import candidate, set_segment
from getbrolls.rendering import REVIEW_PANEL, contact_sheet_figure, render, source_card
from getbrolls.storyboard import TrustedHtml, render_page


class StoryboardTest(unittest.TestCase):
    def test_empty_and_escaped_portable_review(self):
        page = render_page([], title="Test <script>")
        self.assertIn("Nothing here yet", page)
        self.assertIn("Test &lt;script&gt;", page)
        self.assertNotIn("data:font/ttf;base64,", page)
        self.assertIn("system-ui", page)

    def test_gallery_and_detail_share_items(self):
        page = render_page(
            [
                {
                    "title": "Shot <1>",
                    "content": TrustedHtml("<p>Verified source</p>"),
                    "narration": "Line & context",
                    "time": "2–8 s",
                }
            ]
        )
        self.assertIn("Shot &lt;1&gt;", page)
        self.assertIn('data-index="0"', page)
        self.assertIn('id="shot-0"', page)
        self.assertIn("Line &amp; context", page)

    def test_rendered_storyboard_uses_current_logo(self):
        logo = ROOT / "assets" / "brand-logo.png"
        self.assertTrue(logo.is_file())
        encoded = base64.b64encode(logo.read_bytes()).decode("ascii")
        page = render_page([])
        self.assertIn('class="brand-logo"', page)
        self.assertIn(f'src="data:image/png;base64,{encoded}"', page)
        self.assertNotIn('<div class="brand"><svg', page)


def render_one(**overrides):
    """A YouTube candidate rendered by the real pipeline, from the ledger to the HTML."""

    with tempfile.TemporaryDirectory() as d:
        ledger = Ledger(d)
        c = candidate("youtube", "abc", "Rocket lifting off")
        c["source_url"] = "https://www.youtube.com/watch?v=abc"
        set_segment(c, 7, 12)
        c["preview"].update(overrides)
        ledger.data["items"].append(c)
        return Path(render(ledger)).read_text(encoding="utf-8")


class ContactSheetRenderingTest(unittest.TestCase):
    def render_item(self, **overrides):
        return render_one(**overrides)

    def test_contact_sheet_is_inline_with_legend_when_unlabelled(self):
        page = self.render_item(
            poster_path="previews/a-poster.jpg",
            contact_sheet_path="previews/a-sheet.jpg",
            frame_times_s=[7.0, 8.3, 9.5, 10.8],
            sheet_grid=[4, 1],
            sheet_labels=False,
        )
        self.assertIn('<figure class="contact-sheet">', page)
        self.assertIn('<img src="previews/a-sheet.jpg"', page)
        self.assertIn("1 = 7.0 s · 2 = 8.3 s · 3 = 9.5 s · 4 = 10.8 s", page)
        self.assertIn("Frames of the shot (4) · 4×1 grid · cut 0:07.0–0:12.0", page)
        self.assertIn("Shot from the video", page)
        self.assertNotIn("Contact sheet", page)
        self.assertNotIn("No preview", page)
        self.assertNotIn("View contact sheet", page)

    def test_labelled_sheet_has_no_legend(self):
        page = self.render_item(
            poster_path="previews/a-poster.jpg",
            contact_sheet_path="previews/a-sheet.jpg",
            frame_times_s=[7.0, 9.5],
            sheet_grid=[2, 1],
            sheet_labels=True,
        )
        self.assertIn('<figure class="contact-sheet">', page)
        self.assertNotIn('<p class="sheet-legend">', page)

    def test_source_thumbnail_is_never_called_a_preview(self):
        page = self.render_item(poster_url="https://i.ytimg.com/vi/abc/hq.jpg")
        self.assertIn("Source image · no moving preview", page)
        self.assertIn('<span class="preview-badge">image only</span>', page)
        self.assertNotIn("Shot from the video", page)
        self.assertNotIn('alt="Preview', page)
        self.assertIn('alt="Source thumbnail: Rocket lifting off"', page)


class StoryboardV2Test(unittest.TestCase):
    """The generator ships the approved V2 template (source card, speech bubble, decisions)."""

    def render_two(self):

        with tempfile.TemporaryDirectory() as d:
            ledger = Ledger(d)
            bare = candidate("youtube", "one", "No preview yet")
            bare["source_url"] = "https://www.youtube.com/watch?v=one"
            bare["preview"]["poster_url"] = "https://i.ytimg.com/vi/one/hq.jpg"
            shown = candidate("youtube", "two", "Rocket <lifting off>")
            shown["source_url"] = "https://www.youtube.com/watch?v=two"
            shown["creator"]["name"] = "KHOU 11"
            shown["media"]["duration_s"] = 122.0
            set_segment(shown, 59, 65)
            shown["narration"] = "and the rocket left the ground in Alcântara"
            shown["preview"].update(
                poster_path="previews/b-poster.jpg",
                gif_path="previews/b.gif",
                contact_sheet_path="previews/b-sheet.jpg",
                frame_times_s=[59.0, 62.0],
                sheet_grid=[2, 1],
                sheet_labels=True,
            )
            ledger.data["items"] += [bare, shown]
            return Path(render(ledger)).read_text(encoding="utf-8")

    def test_header_gallery_and_panels_follow_v2(self):
        page = self.render_two()
        self.assertIn('<header class="artifact-header">', page)
        self.assertIn('<span class="wordmark">engenheiro<span>de vídeo<b>.</b></span></span>', page)
        self.assertIn("<span>2 shots</span>", page)
        self.assertIn('<div class="gallery-head"><h2>Storyboard</h2>', page)
        self.assertIn('data-storyboard-mode="hover"', page)
        self.assertIn('id="pending-only"', page)
        # Source card, speech bubble and the three decisions.
        self.assertIn('<a class="source-link-card" href="https://www.youtube.com/watch?v=two"', page)
        self.assertIn('<span class="source-domain">youtube.com</span>', page)
        self.assertIn("<strong>Rocket &lt;lifting off&gt;</strong>", page)
        self.assertIn("<p>Cut 0:59.0–1:05.0 of 2:02.0</p>", page)
        self.assertIn("Why this one:", page)
        self.assertIn("Can you use it? Not checked yet. You check", page)
        self.assertIn('<span class="cut-position"', page)
        self.assertIn("Open the original source ↗", page)
        self.assertIn('<span class="script-label">Script line</span>', page)
        self.assertIn("“and the rocket left the ground in Alcântara”", page)
        # Three buttons: "another source" became a checkbox inside "Ask for changes"; the exported
        # value `alternative` still exists in the JS and in the schema.
        for decision in ("approved", "changes", "rejected"):
            self.assertIn(f'data-decision="{decision}"', page)
        self.assertNotIn('data-decision="alternative"', page)
        self.assertIn("<h2>Does this shot work?</h2>", page)
        self.assertIn("data-alternative", page)
        self.assertIn('title="Reject: drops this shot. It will not be downloaded."', page)
        self.assertIn('class="comment-toggle"', page)
        # Presenter interval in MM:SS.ff and the first frame with a preview flagged.
        self.assertIn("00:59.00–01:05.00", page)
        self.assertIn('id="shot-0" data-preview="0"', page)
        self.assertIn('id="shot-1" data-preview="1"', page)
        self.assertIn('data-animated-thumb="previews/b.gif"', page)
        # The old toolbar and the "Review shot" panel are gone.
        self.assertNotIn('<section class="review-toolbar">', page)
        self.assertNotIn("Review shot", page)

    def card(self, reason=None, status="unknown"):
        c = candidate("youtube", "one", "Rocket", source_url="https://www.youtube.com/watch?v=one")
        set_segment(c, 59, 65)
        c["match"]["reason"], c["rights"]["status"] = reason, status
        return source_card(c, c["source_url"], None, None, escape), c

    def test_every_answer_of_the_card_starts_with_a_capital_letter(self):
        for status, answer in (
            ("unknown", "Not checked yet"),
            ("permitted", "You noted that you can use it"),
            ("restricted", "Restricted use"),
            ("expired", "Expired"),
        ):
            with self.subTest(status=status):
                self.assertIn(f"<p>Can you use it? {answer}. You check", self.card(status=status)[0])
        for reason, answer in (
            (None, "Not recorded yet"),
            ("the rocket leaves the ground", "The rocket leaves the ground"),
            ("é o lançamento", "É o lançamento"),
            ("Already right", "Already right"),
            # A name or an address keeps the letters that make it what it is.
            ("iPhone launch", "iPhone launch"),
            ("https://example.org/a", "https://example.org/a"),
            ("4 frames", "4 frames"),
        ):
            with self.subTest(reason=reason):
                self.assertIn(f"<p>Why this one: {answer}</p>", self.card(reason)[0])

    def test_the_cut_keeps_its_small_letter_in_the_middle_of_a_line(self):
        page, c = self.card()
        self.assertIn("<p>Cut 0:59.0–1:05.0</p>", page)
        c["preview"]["frame_times_s"] = [59.0, 62.0]
        self.assertIn("(2) · cut 0:59.0–1:05.0 · open full size", contact_sheet_figure(c, "previews/a.jpg", escape))

    def test_brand_logo_is_not_cropped(self):
        page = self.render_two()
        css = page.split("</style>")[0]
        self.assertIn(".brand-logo{display:block;width:48px;height:48px;max-width:none;object-fit:contain", css)
        self.assertNotIn("brand-logo-frame", page)


class PanelStringsSnapshotTest(unittest.TestCase):
    """The sentences of the decision panel: changing them is a product decision, not a refactor.

    `REVIEW_PANEL` and the `review.js` messages are pinned here: whoever changes a
    text sees the test go red and decides on purpose.
    """

    ASSETS = ROOT / "assets"

    def page(self):
        return render_one(
            poster_path="previews/a-poster.jpg",
            contact_sheet_path="previews/a-sheet.jpg",
        )

    def test_panel_placeholders_and_labels_are_exactly_these(self):
        page = self.page()
        self.assertIn('placeholder="Say in one line what you wanted…"', page)
        self.assertIn('<input data-suggestion type="url" placeholder="https://…">', page)
        self.assertIn("<h2>Does this shot work?</h2>", page)
        self.assertIn("<label>What to change<textarea data-comment", page)
        self.assertIn("Found another video? Paste the link (optional)", page)
        self.assertIn(" Not this video: find another one</label>", page)
        self.assertIn(
            '<button class="confirm-review" type="button" hidden>Confirm the change request</button>',
            page,
        )
        self.assertIn('<button class="comment-toggle" type="button" aria-expanded="false">Comment</button>', page)

    def test_the_three_decision_buttons_say_what_each_one_causes(self):
        page = self.page()
        self.assertIn(
            'aria-label="Approve" title="Approve: marks this shot as approved. It is downloaded to your folder later.">'
            '<svg class="icon"',
            page,
        )
        self.assertIn(
            'title="You write what to change (another part of the video, or another video) and the agent redoes it.">'
            "Ask for changes</button>",
            page,
        )
        self.assertIn(
            'aria-label="Reject" title="Reject: drops this shot. It will not be downloaded."><svg class="icon"', page
        )

    def test_review_js_error_and_confirm_strings_are_exactly_these(self):
        js = (self.ASSETS / "review.js").read_text(encoding="utf-8")
        self.assertIn('status.textContent = "Say in one line what you wanted.";', js)
        self.assertIn('wanted() === "changes" ? "Confirm the change request" : "Confirm: find another video"', js)
        self.assertIn('const fallback = "Could not save to the project, so the file was downloaded instead.";', js)
        self.assertIn('note(error.reason ? fallback + " Reason: " + error.reason : fallback, true);', js)
        self.assertIn("`Decisions saved to ${name} (in your Downloads folder). `", js)
        self.assertIn('"Now go back to the chat and say where you saved it."', js)
        self.assertIn('copy.textContent = "Copy path";', js)
        for state, label in (
            ("pending", "Pending"),
            ("approved", "Approved"),
            ("changes", "Changes requested"),
            ("rejected", "Rejected"),
            ("alternative", "Another video requested"),
        ):
            self.assertIn(f'{state}: "{label}"', js)

    def test_a_refused_save_shows_the_server_reason_after_the_download(self):
        """`serve` answers a refused save with `{"error": …}`; the page reads that
        reason and writes it only after the download, which clears the notice when it ends."""
        js = (self.ASSETS / "review.js").read_text(encoding="utf-8")
        self.assertIn(".catch(() => ({}))", js)
        self.assertIn("throw Object.assign(new Error(String(response.status)), { reason: body.error });", js)
        failure = js[js.index(".catch((error) => {") :]
        failure = failure[: failure.index("return;")]
        self.assertLess(failure.index("download(result);"), failure.index("note(error.reason"))

    def test_the_live_region_is_mounted_empty_at_load_without_a_timer(self):
        """Determinism: the live region exists from load on, and the export only changes the text."""
        js = (self.ASSETS / "review.js").read_text(encoding="utf-8")
        self.assertIn('<p class="export-done" role="status" aria-live="polite"></p>', js)
        self.assertIn('const done = document.querySelector(".export-done");', js)
        # The `setTimeout(…, 100)` that delayed the announcement is gone.
        self.assertNotIn("bar.after(done)", js)
        self.assertNotIn("}, 100);", js)
        # The only `setTimeout` left is the one for `revokeObjectURL`, which is not an announcement.
        self.assertEqual(1, js.count("setTimeout("))
        self.assertIn("setTimeout(() => URL.revokeObjectURL(url), 1000);", js)
        # Empty, it paints no strip on the page.
        self.assertIn(".export-done:empty{display:none}", (self.ASSETS / "review.css").read_text(encoding="utf-8"))

    def test_the_panel_column_has_no_fixed_width_that_would_overflow_375px(self):
        """375 px without overflow: nothing in the panel may have a fixed width larger than that."""

        css = (self.ASSETS / "review.css").read_text(encoding="utf-8")
        for value in re.findall(r"(?:^|[;{])\s*(?:min-)?width:\s*(\d+)px", css):
            self.assertLessEqual(int(value), 375, f"a fixed width of {value}px overflows the 375 px screen")


class AssembledSceneTest(unittest.TestCase):
    """With the person's frame, the hero and the card show the scene: B-roll on top, person below."""

    def local(self, **overrides):
        return {
            "poster_path": "previews/a-poster.jpg",
            "gif_path": "previews/a.gif",
            "contact_sheet_path": "previews/a-sheet.jpg",
            "context_path": "previews/a-context-poster.jpg",
            **overrides,
        }

    def split(self, page):
        gallery = page.split('<div class="gallery">')[1].split("<template")[0]
        return gallery, page[page.index("<template") :].split("</template>")[0]

    def test_the_hero_and_the_card_draw_the_same_scene(self):
        for part in self.split(render_one(**self.local())):
            self.assertEqual(1, part.count('<div class="scene">'))
            self.assertLess(part.index('class="scene-broll"'), part.index('class="scene-person"'))
            self.assertIn('src="previews/a-context-poster.jpg" alt="You on camera"', part)

    def test_the_hero_can_go_back_to_the_whole_broll(self):
        gallery, panel = self.split(render_one(**self.local()))
        self.assertIn('data-scene-view="scene" aria-pressed="true">In the scene</button>', panel)
        self.assertIn('data-scene-view="broll" aria-pressed="false">B-roll only</button>', panel)
        self.assertNotIn("data-scene-view", gallery)

    def test_the_frame_is_not_repeated_as_a_loose_context_picture(self):
        self.assertNotIn("context-still", self.split(render_one(**self.local()))[1])

    def test_without_the_person_there_is_no_scene_and_no_toggle(self):
        page = render_one(**self.local(context_path=None))
        self.assertNotIn('class="scene"', page)
        self.assertNotIn('data-scene-view="', page.split("<script")[0])

    def test_a_ready_composition_is_shown_as_it_is(self):
        gallery, panel = self.split(render_one(**self.local(scope="full")))
        self.assertNotIn('class="scene"', gallery + panel)
        self.assertIn('class="context-still"', panel)

    def test_a_remote_poster_alone_does_not_make_a_scene(self):
        page = render_one(poster_url="https://i.ytimg.com/vi/abc/hq.jpg", context_path="previews/a-context-poster.jpg")
        gallery, panel = self.split(page)
        self.assertNotIn('class="scene"', gallery + panel)
        self.assertIn('class="context-still"', panel)


class CreditOfTheCardTest(unittest.TestCase):
    def test_the_credit_shows_once_and_apart_from_the_creator_only_when_it_says_more(self):
        for credit, lines in (
            ("NASA/One (JSC)", ["Creator: NASA/One (JSC)"]),
            ("Two, for the archive", ["Creator: NASA/One (JSC)", "Credit: Two, for the archive"]),
            (None, ["Creator: NASA/One (JSC)"]),
        ):
            with self.subTest(credit), tempfile.TemporaryDirectory() as folder:
                c = candidate("nasa", "a", "Launch", "https://images.nasa.gov/details/a")
                c["creator"]["name"] = "NASA/One (JSC)"
                c["rights"]["attribution"] = credit
                ledger = Ledger(folder)
                ledger.add(c)
                page = Path(render(ledger)).read_text(encoding="utf-8")
                card = page[page.index('<div class="source-details">') :].partition("</div>")[0]
                self.assertEqual(lines, re.findall(r"<p>((?:Creator|Credit): [^<]*|NASA[^<]*)</p>", card))


class ReviewFlowTest(unittest.TestCase):
    """The decision stays at the bottom, has a key, moves on by itself and can be undone."""

    ASSETS = ROOT / "assets"

    def test_line_then_source_then_decision(self):
        with tempfile.TemporaryDirectory() as d:
            ledger = Ledger(d)
            c = candidate("youtube", "abc", "Rocket lifting off")
            c["source_url"] = "https://www.youtube.com/watch?v=abc"
            c["narration"] = "and the rocket left the ground in Alcântara"
            set_segment(c, 7, 12)
            c["preview"].update(poster_path="previews/a-poster.jpg", contact_sheet_path="previews/a-sheet.jpg")
            ledger.data["items"].append(c)
            page = Path(render(ledger)).read_text(encoding="utf-8")
        panel = page[page.index("<template") :].split("</template>")[0]
        order = [
            panel.index(mark)
            for mark in (
                "and the rocket left the ground in Alcântara",
                "source-link-card",
                "contact-sheet",
                'data-decision="approved"',
            )
        ]
        self.assertEqual(sorted(order), order)

    def test_each_decision_announces_its_key(self):
        page = render_one(poster_path="previews/a-poster.jpg")
        for state, key in (("approved", "A"), ("changes", "J"), ("rejected", "R")):
            self.assertIn(f'data-decision="{state}" data-key="{key}" aria-keyshortcuts="{key}"', page)

    def test_the_selector_says_the_position(self):
        page = render_page([{"title": name, "content": TrustedHtml("")} for name in ("One", "Two")])
        self.assertIn('<option value="0">1 of 2 · One</option>', page)
        self.assertIn('<option value="1">2 of 2 · Two</option>', page)

    def test_navigation_keeps_working_after_the_controls_move_into_the_viewer(self):
        """`review.js` moves prev/select/next; looking them up again by id after the viewer was
        emptied found nothing, and the page stopped halfway through the change."""
        js = (self.ASSETS / "storyboard.js").read_text(encoding="utf-8")
        for control in ("prev", "next"):
            self.assertEqual(1, js.count(f'document.getElementById("{control}")'))
        self.assertLess(js.index('document.getElementById("next")'), js.index("viewer.replaceChildren"))

    def test_shortcuts_are_ignored_while_typing(self):
        js = (self.ASSETS / "review.js").read_text(encoding="utf-8")
        handler = js[js.index('document.addEventListener("keydown"') :]
        guard = handler[: handler.index("const letter")]
        self.assertIn("/INPUT|SELECT|TEXTAREA/.test(e.target.tagName)", guard)
        for modifier in ("e.repeat", "e.altKey", "e.ctrlKey", "e.metaKey"):
            self.assertIn(modifier, guard)

    def test_the_decision_is_docked_at_the_bottom_of_the_window(self):
        js = (self.ASSETS / "review.js").read_text(encoding="utf-8")
        css = (self.ASSETS / "review.css").read_text(encoding="utf-8")
        self.assertIn("viewer.after(dock);", js)
        self.assertIn("slot.replaceChildren(panel);", js)
        self.assertIn(".decision-dock{position:sticky;bottom:0;", css)

    def test_the_arrows_sit_on_both_sides_of_the_decision(self):
        js = (self.ASSETS / "review.js").read_text(encoding="utf-8")
        css = (self.ASSETS / "review.css").read_text(encoding="utf-8")
        self.assertIn('[document.querySelector("#prev"), slot, document.querySelector("#next")]', js)
        self.assertIn('"prev title actions toggle next"', css)
        self.assertIn('"prev actions next"', css)

    def test_reject_is_on_the_left_and_approve_on_the_right(self):
        """Light red and light green, no letters on the buttons and no brand orange."""
        page = REVIEW_PANEL
        order = [page.index(f'data-decision="{state}"') for state in ("rejected", "changes", "approved")]
        self.assertEqual(sorted(order), order)
        js = (self.ASSETS / "review.js").read_text(encoding="utf-8")
        cards = [js.index(f'["{state}", "') for state in ("rejected", "changes", "approved")]
        self.assertEqual(sorted(cards), cards)
        css = (self.ASSETS / "review.css").read_text(encoding="utf-8")
        self.assertNotIn("attr(data-key)", css)
        self.assertNotRegex(css, r"-actions[^{}]*\{[^}]*--orange")

    def test_every_card_has_its_own_named_decision_buttons(self):
        js = (self.ASSETS / "review.js").read_text(encoding="utf-8")
        for state, label in (("approved", "Approve"), ("changes", "Ask for changes"), ("rejected", "Reject")):
            self.assertIn(f'["{state}", "{label}", ', js)
        self.assertIn('button.setAttribute("aria-label", label);', js)
        self.assertIn('quick.setAttribute("aria-label", `Decide: ${data.items[i].title}`);', js)

    def test_the_last_decision_can_be_undone(self):
        js = (self.ASSETS / "review.js").read_text(encoding="utf-8")
        self.assertIn('id="undo-decision" aria-keyshortcuts="Z" hidden>Undo</button>', js)
        # Only the decision goes back, and the undo is a newer version of it for the other tabs.
        self.assertIn("decisions[id].state = previous.state;\n    touch(data.items[index]);", js)


class GalleryThumbnailFallbackTest(unittest.TestCase):
    """Without an image, the thumbnail says only that; the long sentence stays in the detail."""

    def test_the_gallery_fallback_is_short_and_the_panel_keeps_the_long_one(self):
        page = render_page([{"title": "No image", "content": TrustedHtml("<p>x</p>"), "no_preview": True}])
        self.assertIn('<div class="thumbs"><span class="placeholder">no preview yet</span></div>', page)
        # There is no image to say "image only" about.
        self.assertNotIn("image only", page)
        # The gallery card does not repeat the long explanation.
        gallery = page.split('<div class="gallery">')[1].split("<template")[0]
        self.assertNotIn("No moving preview", gallery)

    def test_the_detail_panel_still_carries_the_full_explanation(self):
        page = render_one()
        panel = page[page.index("<template") :]
        self.assertIn("No moving preview. See the original at the link.", panel)
        self.assertNotIn("no image from the source", page)


class LabelTests(unittest.TestCase):
    """The words next to an image, or in its place, are about what the page really has."""

    def page(self, kind="video", source=None, **preview):
        with tempfile.TemporaryDirectory() as tmp:
            ledger = Ledger(Path(tmp))
            c = candidate("local", "a", "Shot a")
            c["media"]["kind"] = kind
            c["source_url"] = source
            c["preview"].update(preview)
            ledger.add(c)
            return Path(render(ledger)).read_text(encoding="utf-8")

    def test_a_photo_is_called_a_still_image_and_only_once(self):
        page = self.page("image", poster_path="previews/a.jpg")
        self.assertIn("<figcaption><span>Still image</span><span></span></figcaption>", page)
        self.assertIn('<div class="time">Still image</div>', page)
        self.assertNotIn("Shot from the video", page)
        self.assertNotIn("moving preview", page)

    def test_a_video_still_has_its_caption_and_its_range(self):
        page = self.page(poster_path="previews/a.jpg")
        self.assertIn("<figcaption><span>Shot from the video</span><span>Whole video</span></figcaption>", page)

    def test_without_a_link_and_an_image_nobody_is_sent_to_a_link(self):
        page = self.page()
        self.assertIn('<span class="source-thumbnail placeholder">No preview yet.</span>', page)
        self.assertIn("<figcaption><span>No preview yet</span>", page)
        self.assertNotIn("See the original at the link", page)
        self.assertNotIn("image only", page)
        self.assertNotIn("Only the source's image is available here", page)

    def test_a_photo_with_only_a_link_never_talks_about_a_moving_preview(self):
        page = self.page("image", source="https://example.com/photo")
        self.assertIn("No preview yet. See the original at the link.", page)
        self.assertNotIn("moving preview", page)


if __name__ == "__main__":
    unittest.main()
