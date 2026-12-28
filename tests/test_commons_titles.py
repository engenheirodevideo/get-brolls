"""The title of a Wikimedia Commons file is its name for people: no `File:` and no extension.

The address, the credit link and each new request still use the real page, and an item that was recorded with the
name of the page keeps that title, because the approval signs it.
"""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import _isolation  # noqa: F401  (import effect: sets GB_HOME)  # pylint: disable=unused-import
import _paths  # noqa: F401  (import effect: puts scripts/ on sys.path)  # pylint: disable=unused-import
from _media import skip_unless_ffmpeg
from test_delivery import fetched
from test_delivery import project as write_project
from test_remote_images import COMMONS_MEDIA, RemoteImageFlowBase

from getbrolls import cli, delivery, delivery_render, models, previewing, providers
from getbrolls.config import settings
from getbrolls.export_plan import _clip_credit
from getbrolls.ledger import Ledger
from getbrolls.memory import load_references, remember
from getbrolls.models import approval_in_force

PAGE = "https://commons.wikimedia.org/wiki/File:FullMoon2010.jpg"
OLD, NEW = "File:FullMoon2010.jpg", "FullMoon2010"


def as_in_2_6_6():
    """Record the name of the page as the title, as version 2.6.6 did."""
    return patch.object(providers, "commons_title", lambda page: page)


class TitleTests(unittest.TestCase):
    def test_the_title_has_no_prefix_and_no_extension(self):
        for page, title in {
            "File:Apollo 11 bootprint.jpg": "Apollo 11 bootprint",
            "File:Riding on a Sounding Rocket.webm": "Riding on a Sounding Rocket",
            "File:St. Mark's Sq. 1.5 km (2010).JPEG": "St. Mark's Sq. 1.5 km (2010)",
            "File:Feira São João – 東京.ogv": "Feira São João – 東京",
            "File:Archive.tar.png": "Archive.tar",
            "File:Dr. Smith": "Dr. Smith",
            "File:.jpg": ".jpg",
            "File:  .png": ".png",
            "File:": "File:",
            "Moon.jpg": "Moon.jpg",
        }.items():
            with self.subTest(page=page):
                self.assertEqual(title, models.commons_title(page))

    def test_only_a_commons_item_is_read_this_way(self):
        for provider, title, shown in (("commons", OLD, NEW), ("commons", NEW, NEW), ("nasa", OLD, OLD)):
            with self.subTest(provider=provider, title=title):
                item = providers.candidate(provider, "1", title, PAGE)
                self.assertEqual(shown, models.shown_title(item))
                self.assertEqual(title, item["title"])


class CommandTests(RemoteImageFlowBase):
    def stored(self, cid):
        return Ledger(self.project).get(cid)

    def approved(self):
        """A photo that was previewed, approved and permitted; return its id."""
        cid = self.found("commons")["id"]
        self.gb("preview", "--candidate", cid)
        self.approve_and_permit(cid, "commons")
        return cid

    def test_search_and_resolve_show_the_title_and_keep_the_page(self):
        found = self.gb("search", "--provider", "commons", "--query", "moon", "--media", "image", "--limit", "1")
        self.assertEqual("1 candidate: FullMoon2010.", found["summary"]["line"])
        resolved = self.gb("resolve", "--url", PAGE)
        for item in (found["items"][0], resolved, self.stored(resolved["id"])):
            self.assertEqual((NEW, PAGE), (item["title"], item["source_url"]))

    def test_a_request_uses_the_page_or_its_number_and_never_the_title(self):
        item = self.found("commons")
        with patch.object(providers, "get_json", wraps=providers.get_json) as asked:
            providers.resolve(PAGE)
            fresh = providers.refresh(item)
        params = [call.args[1] for call in asked.call_args_list]
        self.assertEqual((OLD, "11901243"), (params[0]["titles"], params[1]["pageids"]))
        self.assertEqual(COMMONS_MEDIA, fresh["media_url"])

    def test_a_refusal_names_the_file_as_its_page_does(self):
        with (
            patch.object(providers, "get_json", return_value={"query": {"pages": {"-1": {"missing": ""}}}}),
            self.assertRaisesRegex(providers.ProviderError, "does not have the file 'File:Not here.jpg'"),
        ):
            providers.resolve("https://commons.wikimedia.org/wiki/File:Not_here.jpg")

    @skip_unless_ffmpeg
    def test_the_storyboard_and_the_credits_have_the_title_and_the_link_of_the_page(self):
        cid = self.approved()
        self.gb("fetch", "--candidate", cid)
        self.gb("deliver")
        self.gb("review")
        page = (self.project / "brolls" / "review.html").read_text(encoding="utf-8")
        origin = next((self.project / "entrega").rglob("ORIGEM.md")).read_text(encoding="utf-8")
        for text in (page, origin):
            self.assertIn(NEW, text)
            self.assertNotIn(OLD, text.replace(PAGE, ""))
            self.assertIn(PAGE, text)
        self.assertEqual(f"{NEW} — commons ({PAGE})", _clip_credit(self.stored(cid)))

    @skip_unless_ffmpeg
    def test_an_item_of_2_6_6_keeps_its_title_and_its_approval(self):
        with as_in_2_6_6():
            cid = self.approved()
        before = self.stored(cid)
        self.assertEqual(OLD, before["title"])
        found = self.gb("search", "--provider", "commons", "--query", "moon", "--media", "image", "--limit", "1")
        self.assertEqual("1 candidate: FullMoon2010.", found["summary"]["line"])
        self.assertEqual([(cid, NEW)], [(item["id"], item["title"]) for item in found["items"]])
        self.assertEqual((cid, NEW), tuple(self.gb("resolve", "--url", PAGE)[key] for key in ("id", "title")))
        self.assertEqual(before, self.stored(cid))
        self.assertTrue(approval_in_force(self.stored(cid)))
        self.assertTrue(self.gb("fetch", "--candidate", cid)["output"]["verified"])

    @skip_unless_ffmpeg
    def test_a_delivery_of_2_6_6_gets_the_title_and_no_file_counts_as_changed(self):
        with as_in_2_6_6(), patch.object(delivery_render, "shown_title", lambda c: c["title"]):
            cid = self.approved()
            self.gb("fetch", "--candidate", cid)
            self.gb("deliver")
        origin = next((self.project / "entrega").rglob("ORIGEM.md"))
        self.assertIn(f"Title at the source: {OLD}\n", origin.read_text(encoding="utf-8"))
        before = self.stored(cid)
        self.assertEqual([], self.gb("deliver").get("warnings", []))
        text = origin.read_text(encoding="utf-8")
        self.assertIn(f"Title at the source: {NEW}\n", text)
        self.assertNotIn(OLD, text.replace(PAGE, ""))
        self.assertEqual([origin], list(origin.parent.glob("ORIGEM*")))
        self.assertEqual(f"{NEW} — commons ({PAGE})", _clip_credit(before))
        self.gb("review")
        for name in ("review.html", "credits.md"):
            text = (self.project / "brolls" / name).read_text(encoding="utf-8")
            self.assertIn(NEW, text)
            self.assertNotIn(OLD, text.replace(PAGE, ""), name)
        self.assertEqual([NEW], [row["title"] for row in self.gb("status")["items"]])
        self.assertEqual((OLD, before["approval"]), tuple(self.stored(cid)[key] for key in ("title", "approval")))

    @skip_unless_ffmpeg
    def test_the_references_show_the_title_of_an_item_of_2_6_6(self):
        with as_in_2_6_6():
            cid = self.approved()
        ledger = Ledger(self.project)
        remember(ledger, ledger.get(cid), "approved", "Good light.", "reviewer")
        self.assertEqual([NEW], [row["title"] for row in load_references(ledger.root)["items"]])

    @skip_unless_ffmpeg
    def test_the_answer_of_the_approval_names_an_item_of_2_6_6_by_its_title(self):
        with as_in_2_6_6():
            cid = self.found("commons")["id"]
        self.gb("preview", "--candidate", cid)
        done = self.gb("approve", "--all", "--by", "reviewer", "--statement", "Yes.")
        self.assertEqual([NEW], [row["title"] for row in done["approved_items"]])

    def test_another_file_under_the_same_number_is_still_refused(self):
        with as_in_2_6_6():
            cid = self.found("commons")["id"]
        manifest = self.project / "brolls" / "manifest.json"
        data = json.loads(manifest.read_text(encoding="utf-8"))
        data["items"][0]["title"] = "File:Another photo.jpg"
        manifest.write_text(json.dumps(data), encoding="utf-8")
        with self.assertRaisesRegex(Exception, "different metadata"):
            self.gb("resolve", "--url", PAGE)
        self.assertEqual("File:Another photo.jpg", self.stored(cid)["title"])


class DeliveryIndexTests(unittest.TestCase):
    def test_a_beat_with_no_target_shows_the_title_and_its_folder_keeps_the_name(self):
        item = fetched("7", OLD, shot="opening") | {"provider": "commons"}
        with tempfile.TemporaryDirectory() as tmp:
            write_project(tmp, [item])
            row = delivery.build_delivery(tmp)["rows"][0]
            self.assertEqual((NEW, "01-opening-file-fullmoon2010-jpg"), (row["target"], row["file"].split("/")[0]))
            index = (Path(tmp) / "entrega" / "README.md").read_text(encoding="utf-8")
            self.assertIn(f"| {NEW} |", index)
            self.assertNotIn(OLD, index)


class InspectTests(unittest.TestCase):
    def test_the_contact_sheet_of_an_old_item_has_the_title(self):
        with tempfile.TemporaryDirectory() as tmp:
            item = providers.candidate("commons", "7", "File:Rocket.webm", PAGE)
            item.update(local_path="rocket.webm", local_sha256="sha")
            item["media"].update(kind="video", duration_s=12.0)
            models.set_segment(item, 0, 2)
            with (
                patch.object(previewing, "digest", return_value="sha"),
                patch.object(previewing, "original_digest", return_value="sha"),
                patch.object(previewing, "review_preview", return_value={}) as drawn,
            ):
                previewing.prepare_preview(Ledger(tmp), item, 0, 2, settings() | {"scope": "broll"})
            self.assertEqual("Rocket", drawn.call_args.kwargs["label"]["title"])

    def test_the_analysis_of_an_old_item_shows_the_title(self):
        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp) / "project"
            cli.main(["init", "--project", str(project)])
            ledger = Ledger(project)
            item = providers.candidate("commons", "7", "File:Rocket.webm", PAGE)
            item["media"].update(kind="video", duration_s=12.0)
            item["media_url"] = "https://upload.wikimedia.org/rocket.webm"
            item["acquisition"].update(status="available", method="https")
            ledger.save("fixture", ledger.add(item))
            shown = cli.main(["inspect", "--project", str(project), "--candidate", "commons:7"])
            self.assertEqual(("Rocket", 12.0), (shown["title"], shown["duration_s"]))
            self.assertEqual("File:Rocket.webm", Ledger(project).get("commons:7")["title"])


if __name__ == "__main__":
    unittest.main()
