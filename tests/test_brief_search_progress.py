"""A search for a beat that comes back empty does not become the same command forever.

The `brief-search` step always suggested the first searchable source of the beat.
When that source came back with nothing, `status` repeated the identical command in a
loop and never tried the next allowed source. Now the empty search is recorded in the
project, the step moves on to the next source and, once all of them are used up, it
tells the person so.
"""

import copy
import tempfile
import unittest
from unittest.mock import patch

# The skill's personal folder goes to a temp dir: no test touches ~/.getbrolls.
import _isolation  # noqa: F401  (import effect: sets GB_HOME)  # pylint: disable=unused-import
from _paths import (  # noqa: F401  (import effect: puts scripts/ on sys.path)  # pylint: disable=unused-import
    ROOT,
    split_command,
    suggested_argv,
)
from test_brief import VALID, write_brief

from getbrolls import _paths, cli, providers
from getbrolls.cli import build_parser
from getbrolls.empty_searches import record_empty_searches
from getbrolls.ledger import Ledger
from getbrolls.models import approve, candidate, set_segment


def one_beat_brief(project, sources, **beat):
    data = copy.deepcopy(VALID)
    data["beats"] = [dict(data["beats"][0], allowed_sources=sources, **beat)]
    if "pexels" in sources:
        data["rights"]["stock_allowed"] = True
    write_brief(project, data)
    # `status` reads an existing project; the `brolls/` tree is created by the first command.
    Ledger(project)


def has_option(command, flag, value):
    """`flag value` is in the command, read the way the system's terminal would read it."""
    argv = split_command(command)
    return any(argv[i : i + 2] == [flag, value] for i in range(len(argv) - 1))


def status_do(project):
    return cli.main(["status", "--project", project])["summary"]["do"]


def run(command):
    return cli.main(suggested_argv(command))


class EmptySearchesMoveOn(unittest.TestCase):
    def test_the_same_empty_search_is_recorded_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            ledger = Ledger(tmp)
            for shot in ("opening", "opening", "closing"):
                record_empty_searches(ledger, shot, [("commons", "eclipse")])
            recorded = Ledger(tmp, recover=False).data["empty_searches"]
            self.assertEqual(["opening", "closing"], [entry["shot"] for entry in recorded])

    def test_following_do_through_two_empty_searches_reaches_the_person(self):
        with tempfile.TemporaryDirectory() as tmp:
            one_beat_brief(tmp, ["commons", "nasa"])
            commands, providers_asked = [], []
            with patch.object(
                providers,
                "search",
                side_effect=lambda name, *a, **k: providers_asked.append(name) or [],
            ):
                for _ in range(2):
                    action = status_do(tmp)
                    self.assertEqual("brief-search", action["step"])
                    commands.append(action["command"])
                    run(action["command"])
                final = status_do(tmp)
            # Two searches, two different sources: no command is repeated.
            self.assertEqual(["commons", "nasa"], providers_asked)
            self.assertEqual(2, len(set(commands)), commands)
            self.assertIn("--provider commons", commands[0])
            self.assertIn("--provider nasa", commands[1])
            # Every source is empty: the person decides, and there is no command that would fail again.
            self.assertEqual("brief-exhausted", final["step"])
            self.assertIsNone(final["command"])
            self.assertTrue(final["blocking_human"])
            self.assertIn("opening", final["for_human"])
            self.assertIn("commons", final["for_human"])
            self.assertIn("nasa", final["for_human"])
            self.assertIn("allowed_sources", final["for_human"])

    def test_a_search_that_found_something_is_not_recorded_as_empty(self):

        found = [candidate("commons", "1", "Found", "https://commons.wikimedia.org/wiki/File:A.jpg")]
        with tempfile.TemporaryDirectory() as tmp:
            one_beat_brief(tmp, ["commons", "nasa"])
            command = status_do(tmp)["command"]
            with patch.object(providers, "search", return_value=found):
                run(command)
            self.assertNotEqual("brief-search", status_do(tmp)["step"])

    def test_a_search_that_brings_only_rejected_shots_moves_on_too(self):
        found = [candidate("commons", "1", "Found", "https://commons.wikimedia.org/wiki/File:A.jpg")]
        found[0]["id"] += ":shot:opening"
        with tempfile.TemporaryDirectory() as tmp:
            one_beat_brief(tmp, ["commons", "nasa"])
            command = status_do(tmp)["command"]
            with patch.object(providers, "search", side_effect=lambda *a, **k: copy.deepcopy(found)):
                run(command)
                ident = Ledger(tmp, recover=False).data["items"][0]["id"]
                cli.main(["reject", "--candidate", ident, "--project", tmp])
                self.assertEqual(command, status_do(tmp)["command"], "nobody repeated the search yet")
                run(command)
            again = status_do(tmp)
            self.assertEqual("brief-search", again["step"])
            self.assertIn("--provider nasa", again["command"])

    def test_dry_run_does_not_count_as_a_tried_source(self):
        with tempfile.TemporaryDirectory() as tmp:
            one_beat_brief(tmp, ["commons", "nasa"])
            command = status_do(tmp)["command"]
            with patch.object(providers, "search", return_value=[]):
                run(command + " --dry-run")
            self.assertEqual(command, status_do(tmp)["command"])

    def test_the_brief_command_also_moves_to_the_next_source(self):
        with tempfile.TemporaryDirectory() as tmp:
            one_beat_brief(tmp, ["commons", "nasa"])
            with patch.object(providers, "search", return_value=[]):
                run(status_do(tmp)["command"])
            beat = cli.main(["brief", "--project", tmp])["beats"][0]
            self.assertIn("--provider nasa", beat["commands"]["search"])


def exhaust(project):
    """Follows `do` until the beat is exhausted, with every source answering empty."""
    with patch.object(providers, "search", return_value=[]):
        for _ in range(6):
            action = status_do(project)
            if action["step"] != "brief-search":
                return action
            run(action["command"])
    raise AssertionError("the beat was not exhausted")


def add_approved_item(project):

    ledger = Ledger(project)
    item = candidate("youtube", "approved123", "Approved", "https://www.youtube.com/watch?v=approved123")
    item["acquisition"].update(status="available", method="yt-dlp")
    set_segment(item, 0, 2)
    item["preview"]["contact_sheet_path"] = "previews/approved.jpg"
    approve(item, "reviewer")
    ledger.save_many("fixture", [ledger.add(item)])


class ExhaustedBeatWaitsForApprovedWork(unittest.TestCase):
    """An exhausted beat must not block an item that is already approved and on its way to delivery."""

    def test_an_approved_item_goes_to_permit_before_the_exhausted_question(self):
        with tempfile.TemporaryDirectory() as tmp:
            one_beat_brief(tmp, ["commons", "nasa"])
            self.assertEqual("brief-exhausted", exhaust(tmp)["step"])
            add_approved_item(tmp)
            self.assertEqual("permit", status_do(tmp)["step"])

    def test_the_question_names_every_way_out(self):
        with tempfile.TemporaryDirectory() as tmp:
            one_beat_brief(tmp, ["commons", "nasa"])
            text = exhaust(tmp)["for_human"]
        for option in ('"queries"', "allowed_sources", "your own footage", "remove the beat from BRIEF.md"):
            self.assertIn(option, text)


class NewQueriesAreTried(unittest.TestCase):
    """A new search in `queries` counts at the start or at the end of the list."""

    def _after_exhausting(self, queries):
        with tempfile.TemporaryDirectory() as tmp:
            one_beat_brief(tmp, ["commons", "nasa"], queries=["eclipse footage"])
            exhaust(tmp)
            one_beat_brief(tmp, ["commons", "nasa"], queries=queries)
            return status_do(tmp)

    def test_a_query_appended_at_the_end_is_searched(self):
        for os_name in ("posix", "nt"):  # the quotes in the command follow the system's terminal
            with self.subTest(os_name=os_name), patch.object(_paths, "_os_name", return_value=os_name):
                action = self._after_exhausting(["eclipse footage", "shadow of the moon"])
                self.assertEqual("brief-search", action["step"])
                self.assertTrue(has_option(action["command"], "--query", "shadow of the moon"), action["command"])
                self.assertTrue(has_option(action["command"], "--provider", "commons"), action["command"])

    def test_a_query_prepended_at_the_start_is_searched(self):
        for os_name in ("posix", "nt"):
            with self.subTest(os_name=os_name), patch.object(_paths, "_os_name", return_value=os_name):
                action = self._after_exhausting(["shadow of the moon", "eclipse footage"])
                self.assertEqual("brief-search", action["step"])
                self.assertTrue(has_option(action["command"], "--query", "shadow of the moon"), action["command"])


class SourcesWithoutKeyAreSkipped(unittest.TestCase):
    """M-a: a source with no API key is not suggested; if only that is left, the person hears which key is missing."""

    def test_the_keyless_source_is_skipped_and_then_named(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict("os.environ", {"PEXELS_API_KEY": ""}):
            one_beat_brief(tmp, ["pexels", "commons"], stock=True)
            first = status_do(tmp)
            self.assertIn("--provider commons", first["command"])
            with patch.object(providers, "search", return_value=[]):
                run(first["command"])
            after = status_do(tmp)
        self.assertNotIn("--provider pexels", after["command"] or "")
        self.assertIn("PEXELS_API_KEY", after["for_human"])

    def test_only_keyless_sources_left_is_a_question_without_command(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict("os.environ", {"PEXELS_API_KEY": ""}):
            one_beat_brief(tmp, ["pexels", "commons"], stock=True)
            with patch.object(providers, "search", return_value=[]):
                run(status_do(tmp)["command"])
            action = status_do(tmp)
        self.assertEqual("brief-unavailable", action["step"])
        self.assertIsNone(action["command"])
        self.assertTrue(action["blocking_human"])
        self.assertIn("PEXELS_API_KEY", action["for_human"])

    def test_all_sources_keyless_from_the_start_is_the_same_question(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict("os.environ", {"PEXELS_API_KEY": ""}):
            one_beat_brief(tmp, ["pexels"], stock=True)
            action = status_do(tmp)
        self.assertEqual("brief-unavailable", action["step"])
        self.assertIsNone(action["command"])
        self.assertIn("PEXELS_API_KEY", action["for_human"])

    def test_an_approved_item_goes_to_permit_before_the_key_question(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict("os.environ", {"PEXELS_API_KEY": ""}):
            one_beat_brief(tmp, ["pexels"], stock=True)
            add_approved_item(tmp)
            self.assertEqual("permit", status_do(tmp)["step"])


class BeatsWithoutApiSearch(unittest.TestCase):
    """Beat with only Instagram, TikTok or your own footage: the step is to bring the link or the file."""

    def _do(self, sources, **extra):
        with tempfile.TemporaryDirectory() as tmp, patch.dict("os.environ", {"PEXELS_API_KEY": ""}):
            one_beat_brief(tmp, sources, **extra)
            return status_do(tmp)

    def test_an_instagram_only_beat_asks_for_the_url_with_resolve(self):
        action = self._do(["instagram"])
        self.assertEqual("brief-resolve", action["step"])
        self.assertTrue(action["blocking_human"])
        self.assertIn(" resolve ", action["command"])
        self.assertIn("--url PUBLIC_URL", action["command"])
        self.assertIn("--shot opening", action["command"])
        self.assertNotIn("SEARCH_TERMS", action["command"])
        self.assertNotIn(" search ", action["command"])
        build_parser().parse_args(suggested_argv(action["command"]))

    def test_a_local_only_beat_asks_for_the_file_with_resolve(self):
        action = self._do(["local"])
        self.assertEqual("brief-resolve", action["step"])
        self.assertIn("--file FILE", action["command"])
        self.assertIn("--shot opening", action["command"])
        self.assertIn("your own file", action["for_human"])

    def test_a_mixed_keyless_beat_does_not_claim_earlier_searches(self):
        """Pexels without a key + Instagram: nothing was searched, and the link is still a way out."""
        action = self._do(["pexels", "instagram"], stock=True)
        self.assertEqual("brief-unavailable", action["step"])
        self.assertIsNone(action["command"])
        self.assertIn("PEXELS_API_KEY", action["for_human"])
        self.assertNotIn("already came back empty", action["for_human"])
        self.assertIn("resolve --url", action["for_human"])


class MixedBeatsSayWhatWasReallySearched(unittest.TestCase):
    """Beat with a searchable source and a link-only or file-only one: the sentence does not make up a search."""

    def _exhausted(self, sources, env=None, **extra):
        with tempfile.TemporaryDirectory() as tmp, patch.dict("os.environ", env or {}):
            one_beat_brief(tmp, sources, **extra)
            return exhaust(tmp)

    def test_youtube_plus_instagram_exhausted_offers_the_link_route(self):
        action = self._exhausted(["youtube", "instagram"])
        self.assertEqual("brief-exhausted", action["step"])
        self.assertNotIn("every source that BRIEF.md allows", action["for_human"])
        self.assertIn("every source that I can search", action["for_human"])
        self.assertIn("resolve --url PUBLIC_URL --shot opening", action["for_human"])

    def test_pexels_with_key_plus_instagram_exhausted_offers_the_link_route(self):
        action = self._exhausted(["pexels", "instagram"], env={"PEXELS_API_KEY": "test-key"}, stock=True)
        self.assertEqual("brief-exhausted", action["step"])
        self.assertNotIn("every source that BRIEF.md allows", action["for_human"])
        self.assertIn("resolve --url PUBLIC_URL --shot opening", action["for_human"])

    def test_a_record_from_a_source_removed_from_the_brief_is_not_an_earlier_search(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict("os.environ", {"PEXELS_API_KEY": ""}):
            one_beat_brief(tmp, ["youtube", "instagram"])
            with patch.object(providers, "search", return_value=[]):
                run(status_do(tmp)["command"])
            one_beat_brief(tmp, ["pexels", "instagram"], stock=True)
            action = status_do(tmp)
        self.assertEqual("brief-unavailable", action["step"])
        self.assertNotIn("already came back empty", action["for_human"])

    def test_own_files_are_offered_with_resolve_file(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict("os.environ", {"PEXELS_API_KEY": ""}):
            one_beat_brief(tmp, ["pexels", "local"], stock=True)
            action = status_do(tmp)
        self.assertEqual("brief-unavailable", action["step"])
        self.assertIn("resolve --file FILE --shot opening", action["for_human"])
        self.assertNotIn("--url", action["for_human"])
        self.assertNotIn("footage from local", action["for_human"])

    def test_link_and_file_sources_get_both_routes(self):
        with tempfile.TemporaryDirectory() as tmp:
            one_beat_brief(tmp, ["instagram", "local"])
            action = status_do(tmp)
        self.assertEqual("brief-resolve", action["step"])
        self.assertIn("resolve --url PUBLIC_URL --shot opening", action["for_human"])
        self.assertIn("resolve --file FILE --shot opening", action["for_human"])

    def test_steps_that_wait_for_the_person_offer_a_way_out(self):
        for sources, extra, step in (
            (["instagram"], {}, "brief-resolve"),
            (["pexels"], {"stock": True}, "brief-unavailable"),
        ):
            with (
                self.subTest(step=step),
                tempfile.TemporaryDirectory() as tmp,
                patch.dict("os.environ", {"PEXELS_API_KEY": ""}),
            ):
                one_beat_brief(tmp, sources, **extra)
                action = status_do(tmp)
                self.assertEqual(step, action["step"])
                self.assertIn("remove the beat from BRIEF.md or go on without it", action["for_human"])


class EmptySearchRecord(unittest.TestCase):
    def test_a_malformed_record_is_tolerated_and_rebuilt(self):
        """M-b: a record edited by hand never becomes a TypeError."""
        for broken in (None, "x", 7, [1, None, "a", {"shot": "opening"}]):
            with self.subTest(broken=broken), tempfile.TemporaryDirectory() as tmp:
                one_beat_brief(tmp, ["commons", "nasa"])
                ledger = Ledger(tmp)
                ledger.data["empty_searches"] = broken
                ledger.save("fixture")
                self.assertEqual("brief-search", status_do(tmp)["step"])
                with patch.object(providers, "search", return_value=[]):
                    run(status_do(tmp)["command"])
                self.assertIn("--provider nasa", status_do(tmp)["command"])

    def test_the_record_is_its_own_journal_operation(self):
        """M-c: writing the record does not show up as a `search` without a candidate."""
        with tempfile.TemporaryDirectory() as tmp:
            one_beat_brief(tmp, ["commons", "nasa"])
            with patch.object(providers, "search", return_value=[]):
                run(status_do(tmp)["command"])
            journal = cli.main(["status", "--project", tmp])["journal"]
        self.assertEqual("search-empty", journal["last"]["operation"])

    def test_only_an_empty_final_result_is_recorded(self):
        """M-d: if the shortened query found something, the search was not empty."""

        long_query = "real footage of the total eclipse seen from the city at noon"
        found = [candidate("commons", "9", "Found", "https://commons.wikimedia.org/wiki/File:B.jpg")]

        def answer(name, query, *args, **kwargs):
            return [] if query == long_query else found

        with tempfile.TemporaryDirectory() as tmp:
            one_beat_brief(tmp, ["commons", "nasa"])
            with patch.object(providers, "search", side_effect=answer):
                result = cli.main(
                    ["search", "--project", tmp, "--provider", "commons", "--query", long_query, "--shot", "opening"]
                )
            self.assertEqual(1, len(result["items"]))
            self.assertEqual([], Ledger(tmp).data.get("empty_searches", []))


if __name__ == "__main__":
    unittest.main()
