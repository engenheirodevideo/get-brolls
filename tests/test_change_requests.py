"""What the person asked for on the page reaches the agent: in the answer of the import and as the next step."""

import tempfile
import unittest
from argparse import Namespace
from pathlib import Path
from typing import Any
from unittest.mock import patch

import _isolation  # noqa: F401  (import effect: sets GB_HOME)  # pylint: disable=unused-import
from _paths import suggested_argv
from test_review_loop import exported, save_review

from getbrolls import _paths, status_report
from getbrolls.candidate_commands import approve_all, mark_rejected
from getbrolls.cli import build_parser
from getbrolls.ledger import Ledger, digest
from getbrolls.models import approve, candidate, set_segment
from getbrolls.review import import_review
from getbrolls.rules import load_rules, sync_formats
from getbrolls.summaries import with_summary

LATER = "Start one second later;\n$(it) starts too early"
LINK = "https://example.com/watch?v=1&t=2"


class ChangeRequestCase(unittest.TestCase):
    """Shots with a preview, in a folder whose name needs quotes in a command."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix="gb change ")  # pylint: disable=consider-using-with
        self.addCleanup(folder.cleanup)
        # The suggested command names the real folder: on macOS the temporary one is reached through a link.
        self.folder = str(Path(folder.name).resolve())

    def project(self, *names, images=()):
        ledger = Ledger(self.folder)
        for name in names:
            c = candidate("local", name, f"Title of {name}")
            c["shot"] = f"beat-{name}"
            if name in images:
                c["media"]["kind"] = "image"
            else:
                set_segment(c, 3.0, 8.5)
            c["preview"]["contact_sheet_path"] = f"previews/{name}.jpg"
            ledger.add(c)
        return ledger

    def answer(self, ledger, **decisions):
        payload = exported(ledger, "pending")
        for item in payload["items"]:
            item.update({"comment": "", "suggestion": "", **decisions.get(item["id"].partition(":")[2], {})})
        return with_summary("import-review", import_review(ledger, save_review(ledger, payload), "reviewer"))

    def status(self, ledger):
        return status_report.status_report(ledger)

    def parsed(self, command):
        return build_parser().parse_args(suggested_argv(command))


class TheFileOfTheRequestTests(ChangeRequestCase):
    """The answer to a request is a new preview, and `preview` refuses a file that is gone or was edited since."""

    def files(self, *names):
        """A project whose shots `names` came from files of the person, and those files."""
        ledger, paths = self.project(*names), {}
        for name in names:
            paths[name] = path = Path(self.folder) / f"{name}.mp4"
            path.write_text(name, encoding="utf-8")
            ledger.get(f"local:{name}").update(local_path=str(path), local_sha256=digest(path))
        return ledger, paths

    def test_a_request_whose_file_is_gone_or_edited_is_a_question(self):
        changes = {
            "is no longer where it was on your computer. Where is the file now?": Path.unlink,
            "changed on your computer after I recorded it. Shall I record the new version": lambda path: (
                path.write_text("edited", encoding="utf-8")
            ),
        }
        for text, change in changes.items():
            with self.subTest(text):
                self.setUp()
                ledger, paths = self.files("one", "two")
                self.answer(ledger, one={"state": "changes", "comment": LATER})
                do = self.status(ledger)["summary"]["do"]
                self.assertEqual("preview", self.parsed(do["command"]).command)
                change(paths["one"])
                status = self.status(ledger)
                do = status["summary"]["do"]
                self.assertEqual(("change-request", True, None), (do["step"], do["blocking_human"], do["command"]))
                self.assertIn(
                    "You asked for a change that I cannot make yet, in the shot “Title of one”", do["for_human"]
                )
                self.assertIn(f"Its file `one.mp4` {text}", do["for_human"])
                self.assertIn("1 more shot(s) still wait for your decision", do["for_human"])
                self.assertIn("local:one: its file `one.mp4`", do["why"])
                self.assertEqual(1, len(status["change_requests"]))
                paths["one"].write_text("one", encoding="utf-8")
                self.assertEqual("preview", self.parsed(self.status(ledger)["summary"]["do"]["command"]).command)

    def test_the_requests_that_can_go_on_come_first(self):
        ledger, paths = self.files("one", "two", "three")
        asked = {"state": "changes", "comment": LATER}
        self.answer(ledger, one=asked, two=asked, three=asked)
        paths["one"].unlink()
        do = self.status(ledger)["summary"]["do"]
        self.assertEqual((False, "local:two"), (do["blocking_human"], self.parsed(do["command"]).candidate))
        self.assertIn("You asked for changes in 2 shots:", do["for_human"])
        self.assertIn("You asked for one in 1 more shot(s) too", do["for_human"])
        self.assertNotIn("Title of one", do["for_human"])
        for name in ("two", "three"):
            paths[name].unlink()
        do = self.status(ledger)["summary"]["do"]
        self.assertEqual((True, None), (do["blocking_human"], do["command"]))
        self.assertIn("You asked for changes in 3 shots, and I cannot make them yet:", do["for_human"])
        for name in ("one", "two", "three"):
            self.assertIn(f"`{name}.mp4` is no longer where it was", do["for_human"])

    def test_the_other_video_that_answers_it_needs_its_own_file_and_not_the_one_of_the_shot(self):
        ledger, paths = self.files("one", "two")
        two = ledger.get("local:two")
        two.update(shot="beat-one", source_url=LINK)
        two["preview"]["contact_sheet_path"] = None
        self.answer(ledger, one={"state": "alternative", "comment": "Another cup", "suggestion": LINK})
        paths["one"].unlink()
        do = self.status(ledger)["summary"]["do"]
        args = self.parsed(do["command"])
        self.assertEqual(("preview", "local:two", False), (args.command, args.candidate, do["blocking_human"]))
        paths["two"].unlink()
        do = self.status(ledger)["summary"]["do"]
        self.assertEqual(("change-request", True, None), (do["step"], do["blocking_human"], do["command"]))
        self.assertIn("“Title of two” (beat beat-one): its file `two.mp4` is no longer where it was", do["for_human"])
        two["preview"]["contact_sheet_path"] = "previews/two.jpg"
        self.assertEqual("reject", self.parsed(self.status(ledger)["summary"]["do"]["command"]).command)


class NextStepTests(ChangeRequestCase):
    def test_the_request_is_the_next_step_before_any_question(self):
        ledger = self.project("one", "two", "three")
        self.answer(ledger, one={"state": "changes", "comment": LATER})
        status = self.status(ledger)
        do = status["summary"]["do"]
        self.assertEqual(("change-request", False), (do["step"], do["blocking_human"]))
        for text in ("Title of one", "beat-one", "Start one second later; $(it) starts too early", "2 more shot(s)"):
            self.assertIn(text, do["for_human"])
        self.assertIn("local:one", do["why"])
        self.assertIn("Start one second later", status["summary"]["next"])
        self.assertIn("local:one", status["summary"]["line"])
        self.assertEqual(
            [("local:one", "beat-one", "changes", LATER, "", "reviewer")],
            [
                tuple(row[key] for key in ("id", "shot", "state", "comment", "suggestion", "by"))
                for row in status["change_requests"]
            ],
        )
        # The counts keep their meaning: the shot has no approval and no rejection.
        self.assertEqual(3, status["counts"]["pending"])

    def test_the_command_starts_from_the_current_range(self):
        ledger = self.project("one")
        self.answer(ledger, one={"state": "changes", "comment": LATER})
        args = self.parsed(self.status(ledger)["summary"]["do"]["command"])
        self.assertEqual(
            ("preview", "local:one", 3.0, 8.5, self.folder),
            (args.command, args.candidate, args.start, args.end, args.project),
        )

    def test_another_video_is_recorded_from_the_link_or_searched_for_its_beat(self):
        for link, command, field, value in (
            (LINK, "resolve", "url", LINK),
            ("", "search", "query", "SEARCH_TERMS"),
        ):
            with self.subTest(command), tempfile.TemporaryDirectory() as folder:
                self.folder = folder
                ledger = self.project("one")
                self.answer(ledger, one={"state": "alternative", "comment": "Another cup", "suggestion": link})
                do = self.status(ledger)["summary"]["do"]
                args = self.parsed(do["command"])
                self.assertEqual((command, value), (args.command, getattr(args, field)))
                self.assertEqual("beat-one", args.shot)
                self.assertIn("another video", do["for_human"])
                self.assertIn(link, do["for_human"])
                self.assertIn("`reject` this one", do["why"])

    def test_a_link_with_shell_text_names_the_same_page_and_runs_nothing(self):
        """Windows has the command in double quotes, where PowerShell and Git Bash still run `$(...)`."""
        host = "https://example.com"
        cases = (
            (f"{host}/$(touch marker)/a?x=`touch marker`", f"{host}/%24%28touch%20marker%29/a?x=%60touch%20marker%60"),
            (f"{host}/a\";touch marker;'b", f"{host}/a%22%3Btouch%20marker%3B%27b"),
            (f"{host}/a|b<c>d^e!f", f"{host}/a%7Cb%3Cc%3Ed%5Ee%21f"),
            (f"{host}/%PATH%/%41", f"{host}/%25PATH%25/%41"),
            (f"{host}/\u201cfoto\u201d", f"{host}/%E2%80%9Cfoto%E2%80%9D"),
            (f"{host}/wiki/File:Launch_(2).jpg?a=1&b=2,3#top", f"{host}/wiki/File:Launch_%282%29.jpg?a=1&b=2,3#top"),
            ("https://v\u00eddeo.example/a", "https://xn--vdeo-vpa.example/a"),
        )
        for os_name in ("posix", "nt"):
            for link, address in cases:
                with (
                    self.subTest(os_name=os_name, link=link),
                    tempfile.TemporaryDirectory() as folder,
                    patch.object(_paths, "_os_name", return_value=os_name),
                ):
                    self.folder = folder
                    ledger = self.project("one")
                    self.answer(ledger, one={"state": "alternative", "comment": "Another cup", "suggestion": link})
                    do = self.status(ledger)["summary"]["do"]
                    self.assertEqual(address, self.parsed(do["command"]).url)
                    self.assertIn(f" --url {_paths.quote_arg(address)} --shot", do["command"])
                    self.assertFalse(set("$`'\"();|<>^! ") & set(address))
                    if any(char in address for char in "&?#,"):
                        self.assertNotIn(f" {address} ", do["command"], "these need the quotes in a terminal")

    def test_a_link_without_a_safe_form_stays_out_of_the_command(self):
        ledger = self.project("one")
        link = "https://" + "\u00ed" * 60 + ".example/a"
        self.answer(ledger, one={"state": "alternative", "comment": "Another cup", "suggestion": link})
        do = self.status(ledger)["summary"]["do"]
        self.assertEqual("PUBLIC_URL", self.parsed(do["command"]).url)
        self.assertIn(link, do["for_human"])

    def test_a_beat_that_left_the_script_does_not_go_into_the_command(self):
        ledger = self.project("one")
        self.answer(ledger, one={"state": "alternative", "comment": "Another cup"})
        with patch.object(status_report, "_retired_shots", return_value={"beat-one"}):
            command = self.status(ledger)["summary"]["do"]["command"]
        self.assertNotIn("--shot", command)

    def test_a_photo_has_no_range_to_change(self):
        ledger = self.project("one", images=("one",))
        self.answer(ledger, one={"state": "changes", "comment": "A wider one"})
        do = self.status(ledger)["summary"]["do"]
        self.assertEqual("search", self.parsed(do["command"]).command)
        self.assertIn("a photo has no range", str(do["why"]))

    def test_several_requests_come_together(self):
        names = [f"n{number}" for number in range(7)]
        ledger = self.project(*names)
        self.answer(ledger, **{name: {"state": "changes", "comment": f"Fix {name}"} for name in names})
        text = self.status(ledger)["summary"]["do"]["for_human"]
        self.assertIn("7 shots", text)
        self.assertIn("“Fix n4”", text)
        self.assertNotIn("“Fix n5”", text)
        self.assertIn("+2 more", text)
        self.assertNotIn("wait for your decision", text)

    def test_a_request_on_a_shot_with_no_preview_is_not_lost(self):
        ledger = self.project("one")
        ledger.get("local:one")["preview"]["contact_sheet_path"] = None
        self.answer(ledger, one={"state": "changes", "comment": "Too dark"})
        self.assertEqual("change-request", self.status(ledger)["summary"]["do"]["step"])

    def test_a_shot_that_is_ready_does_not_hide_the_request_in_the_delivery_index(self):
        ledger = self.project("one", "two", "three")
        self.answer(ledger, one={"state": "changes", "comment": "Too dark"})
        ledger.get("local:three")["delivery"] = {"path": "entrega/x.mp4", "method": "hardlink"}
        text = str(status_report._delivery_next(ledger, None))
        self.assertIn("2 previews without a decision", text)
        self.assertIn("1 shot has a change that you asked for", text)


class TheOtherOneIsOnRecord(ChangeRequestCase):
    """The person asked for another video: the step moves on with what the project already has of it."""

    def asked(self, link=LINK):
        ledger = self.project("one", "two")
        self.answer(ledger, one={"state": "alternative", "comment": "Another cup", "suggestion": link})
        return ledger

    def other(self, ledger, *, ident="other", url=LINK, preview=False, shot="beat-one"):
        c = candidate("demo", ident, "The other one", url)
        c["shot"] = shot
        c["acquisition"].update(status="available", method="plugin:demo")
        if preview:
            set_segment(c, 1.0, 4.0)
            c["preview"]["contact_sheet_path"] = "previews/other.jpg"
        ledger.add(c)
        return c

    def step(self, ledger):
        do = self.status(ledger)["summary"]["do"]
        self.assertEqual("change-request", do["step"])
        args = self.parsed(do["command"])
        named = args.candidate if isinstance(args.candidate, str) or args.candidate is None else args.candidate[0]
        return args.command, named, do["why"]

    def test_the_link_is_recorded_once_then_previewed_and_then_the_first_one_leaves(self):
        ledger = self.asked()
        self.assertEqual("resolve", self.parsed(self.status(ledger)["summary"]["do"]["command"]).command)
        c = self.other(ledger)
        command, named, why = self.step(ledger)
        self.assertEqual(("preview", "demo:other"), (command, named))
        self.assertIn("already on record as demo:other", why)
        set_segment(c, 1.0, 4.0)
        c["preview"]["contact_sheet_path"] = "previews/other.jpg"
        self.assertEqual(("reject", "local:one"), self.step(ledger)[:2])
        mark_rejected(ledger.get("local:one"))
        self.assertEqual([], self.status(ledger)["change_requests"])

    def test_a_video_is_known_by_the_id_of_its_source(self):
        ident = "dQw4w9WgXcQ"
        ledger = self.asked(f"https://youtu.be/{ident}?si=abc")
        self.other(ledger, ident=ident, url=f"https://www.youtube.com/watch?v={ident}")
        self.assertEqual(("preview", f"demo:{ident}"), self.step(ledger)[:2])

    def test_a_shot_approved_after_the_request_answers_it_whatever_its_link(self):
        ledger = self.asked("")
        c = self.other(ledger, url="https://example.com/found", preview=True)
        self.assertEqual("search", self.parsed(self.status(ledger)["summary"]["do"]["command"]).command)
        approve(c, "reviewer", "chat", "this one")
        self.assertEqual(("reject", "local:one"), self.step(ledger)[:2])
        c["approval"]["at"] = "2020-01-01T00:00:00+00:00"
        self.assertEqual("search", self.parsed(self.status(ledger)["summary"]["do"]["command"]).command)

    def test_what_does_not_answer_the_request(self):
        changes: tuple[tuple[str, dict[str, Any]], ...] = (
            ("another beat", {"shot": "beat-two"}),
            ("another page", {"url": "https://example.com/other"}),
            ("no page", {"url": None}),
        )
        for name, change in changes:
            with self.subTest(name), tempfile.TemporaryDirectory() as self.folder:
                ledger = self.asked()
                self.other(ledger, **change)
                self.assertEqual("resolve", self.parsed(self.status(ledger)["summary"]["do"]["command"]).command)
        with tempfile.TemporaryDirectory() as self.folder:
            ledger = self.asked()
            mark_rejected(self.other(ledger, preview=True))
            self.assertEqual("resolve", self.parsed(self.status(ledger)["summary"]["do"]["command"]).command)

    def test_a_link_to_the_same_video_asks_for_another_range_of_it(self):
        ledger = self.project("one", "two")
        ledger.get("local:one")["source_url"] = "https://example.com/watch"
        self.answer(ledger, one={"state": "alternative", "comment": "The end of it", "suggestion": LINK})
        self.assertEqual(("preview", "local:one"), self.step(ledger)[:2])


class AnsweredTests(ChangeRequestCase):
    """What takes the request out of the list."""

    def asked(self):
        ledger = self.project("one", "two")
        self.answer(ledger, one={"state": "changes", "comment": "Later"})
        self.assertEqual(1, len(self.status(ledger)["change_requests"]))
        return ledger

    def test_a_new_range_a_rejection_or_an_approval_answers_it(self):
        answers = {
            "range": lambda c: set_segment(c, 4.0, 8.5),
            "rejection": mark_rejected,
            "approval": lambda c: approve(c, "reviewer", "chat", "it is fine as it is"),
        }
        for name, answer in answers.items():
            with self.subTest(name), tempfile.TemporaryDirectory() as folder:
                self.folder = folder
                ledger = self.asked()
                answer(ledger.get("local:one"))
                status = self.status(ledger)
                self.assertEqual([], status["change_requests"])
                self.assertNotIn("already asked", status["summary"]["line"])
                self.assertEqual("approve", status["summary"]["do"]["step"])

    def test_a_new_format_does_not_answer_it(self):
        """The new format takes approvals away, after the yes of the person: what they wrote is not an approval."""
        ledger = self.asked()
        later = {"state": "changes", "comment": "Later"}
        self.answer(ledger, one=later, two={"state": "pending", "comment": "Only the cup"})
        said = {name: dict(ledger.get(f"local:{name}")["review"]) for name in ("one", "two")}
        sync_formats(ledger, {**load_rules(self.folder), "video_format": "reels"})
        status = self.status(Ledger(self.folder))
        self.assertEqual(["Later"], [row["comment"] for row in status["change_requests"]])
        self.assertEqual("change-request", status["summary"]["do"]["step"])
        for name, before in said.items():
            now = Ledger(self.folder).get(f"local:{name}")["review"]
            self.assertEqual({**before, "signature": now["signature"]}, now)

    def test_a_new_format_does_not_bring_back_a_request_about_an_earlier_range(self):
        ledger = self.asked()
        ledger.get("local:one")["review"]["signature"] = "of an earlier range"
        sync_formats(ledger, {**load_rules(self.folder), "video_format": "reels"})
        self.assertEqual([], self.status(ledger)["change_requests"])

    def test_the_batch_without_ids_does_not_approve_what_was_sent_back(self):
        ledger = self.asked()
        args = Namespace(by="reviewer", channel="chat", statement="approve them all")
        rules = {"asset_types": ["video"], "blocked_domains": []}
        result = approve_all(ledger, args, rules)
        self.assertEqual(["local:two"], result["approved"])
        self.assertIn("asked for a change", result["skipped"][0]["reason"])
        self.assertEqual("pending", Ledger(self.folder).get("local:one")["approval"]["status"])
        self.assertEqual(["local:one"], approve_all(ledger, args, rules, only=["local:one"])["approved"])


class ImportLineTests(ChangeRequestCase):
    def test_the_line_quotes_each_request(self):
        ledger = self.project("one", "two", "three")
        result = self.answer(
            ledger,
            one={"state": "changes", "comment": LATER},
            two={"state": "alternative", "comment": "Another cup", "suggestion": LINK},
            three={"state": "approved"},
        )
        line = result["summary"]["line"]
        self.assertIn("Imported 3 decisions signed by reviewer.", line)
        self.assertIn("local:one: “Start one second later; $(it) starts too early”", line)
        self.assertIn(f"local:two: “Another cup”, with the link {LINK}", line)
        self.assertEqual(LATER, result["applied"][0]["comment"])

    def test_the_reason_of_a_rejection_made_on_the_page_shows_in_status(self):
        ledger = self.project("one", "two")
        self.answer(ledger, one={"state": "rejected", "comment": "Wrong city"}, two={"state": "rejected"})
        self.assertEqual(["Wrong city", None], [row["rejection_reason"] for row in self.status(ledger)["items"]])


class DocumentedTests(unittest.TestCase):
    def test_the_agent_is_told_where_the_request_is(self):
        guide = (Path(__file__).parents[1] / "commands" / "get-brolls-review.md").read_text(encoding="utf-8")
        for name in ("applied[]", "change_requests", "already_imported"):
            self.assertIn(name, guide)


if __name__ == "__main__":
    unittest.main()
