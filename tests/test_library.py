"""Global library: an editorial pointer between projects, never a license or an approval."""

import json
import os
import re
import shlex
import stat
import tempfile

# Reimport under an alias only to isolate the setup of the test that needs it
# (same reason as redefined-outer-name in tests/pylintrc).
import tempfile as tf  # pylint: disable=reimported
import threading
import unittest
from pathlib import Path
from typing import Any
from unittest.mock import patch

# The skill's personal folder goes to a temporary one: no test touches ~/.getbrolls.
import _isolation
from _cli import run_cli
from _paths import ROOT

from getbrolls import library
from getbrolls.cli import SUMMARIES, build_parser
from getbrolls.commands import execute
from getbrolls.guidance import next_action
from getbrolls.ledger import Ledger
from getbrolls.memory import remember
from getbrolls.models import approve, candidate, require_fetch, set_segment
from getbrolls.review import project_id


def approved_candidate(project, source_url="https://www.youtube.com/watch?v=abc"):
    ledger = Ledger(project)
    c = ledger.add(candidate("youtube", "abc", "NASA rocket lifting off", source_url))
    c["creator"] = {"name": "NASA", "url": "https://www.nasa.gov"}
    c["media"]["duration_s"] = 120.0
    set_segment(c, 10.0, 14.0)
    c["preview"]["contact_sheet_path"] = "previews/abc.jpg"
    approve(c, "reviewer", channel="chat", statement="I approve this one, you can use it.")
    ledger.save("approve", c)
    return ledger, c


class LibraryBase(unittest.TestCase):
    def setUp(self):
        # The lifetime covers the whole test (or class); the cleanup is already done through addCleanup/tearDownClass.
        self.tmp = tempfile.TemporaryDirectory()  # pylint: disable=consider-using-with
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name) / "home"
        self.project = Path(self.tmp.name) / "project"
        self.project.mkdir(parents=True)
        for key in ("GB_HOME", "GB_LIBRARY", "GB_RULES_FILE"):
            old = os.environ.get(key)
            self.addCleanup(
                lambda k=key, v=old: os.environ.__setitem__(k, v) if v is not None else os.environ.pop(k, None)
            )
            os.environ.pop(key, None)
        os.environ["GB_HOME"] = str(self.home)


class LibraryTests(LibraryBase):
    def test_every_answer_says_rights_do_not_travel(self):
        for answer in (
            library.learn_query("rocket launching", "youtube", "hit"),
            library.learn_preference("I prefer a wide shot of the rocket."),
            library.search("rocket"),
        ):
            self.assertTrue(answer["rights_not_transferable"])

    def test_a_query_is_capped_and_stripped_of_control_characters_before_it_is_stored(self):
        raw = "rocket\x00 with\nred\r\tstripes\x1b[31m " + "z" * 500
        entry = library.learn_query(raw, "youtube", "hit")["entry"]
        stored = json.loads(library.index_path().read_text(encoding="utf-8"))["queries"][0]["query"]
        self.assertEqual(stored, entry["query"])
        self.assertLessEqual(len(stored), library.MAX_QUERY_CHARS)
        self.assertTrue(stored.startswith("rocket with red stripes"))
        self.assertTrue(all(ch.isprintable() for ch in stored))

    def test_the_index_is_written_atomically_and_private(self):
        library.learn_query("rocket launching", "youtube", "hit")
        path = library.index_path()
        if os.name != "nt":  # Windows has no POSIX permission bits
            self.assertEqual(0o600, stat.S_IMODE(path.stat().st_mode))
        self.assertFalse(list(path.parent.glob("*.tmp")))
        data = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(2, data["schema_version"])
        self.assertEqual("hit", data["queries"][0]["outcome"])
        self.assertEqual({"hit": 1, "miss": 0}, data["providers"]["youtube"]["outcomes"])

    def test_a_note_becomes_a_file_under_notes(self):
        answer = library.learn_query("rocket launching", "youtube", "miss", note="Only simulations from São Paulo.")
        note = library.library_dir() / answer["entry"]["note"]
        self.assertIn("São Paulo", note.read_text(encoding="utf-8"))
        if os.name != "nt":  # Windows has no POSIX permission bits
            self.assertEqual(0o600, stat.S_IMODE(note.stat().st_mode))

    def test_off_disables_reading_and_writing(self):
        os.environ["GB_LIBRARY"] = "off"
        answer = library.learn_query("rocket", "youtube", "hit")
        self.assertFalse(answer["enabled"])
        self.assertTrue(answer["rights_not_transferable"])
        self.assertFalse(library.index_path().exists())
        self.assertEqual([], library.search("rocket")["assets"])

    def test_from_candidate_copies_the_pointer_and_never_the_rights(self):
        ledger, c = approved_candidate(self.project)
        remember(ledger, c, "approved", "The exact wide shot for the line.", "reviewer")
        answer = library.learn_from_candidate(self.project, c["id"])
        entry = answer["entry"]
        self.assertTrue(answer["rights_not_transferable"])
        self.assertEqual(c["source_url"], entry["source_url"])
        self.assertEqual({"start_s": 10.0, "end_s": 14.0}, {k: entry["clip"][k] for k in ("start_s", "end_s")})
        self.assertIn("signature", entry["clip"])
        for forbidden in ("evidence", "approval", "rights"):
            self.assertNotIn(forbidden, entry)
        self.assertEqual([], [k for k in entry if "evidence" in k])

    def test_a_commons_file_recorded_by_2_6_6_is_kept_and_shown_by_its_title(self):
        ledger = Ledger(self.project)
        page = "https://commons.wikimedia.org/wiki/File:Full_Moon.jpg"
        c = ledger.add(candidate("commons", "7", "File:Full Moon.jpg", page))
        set_segment(c, 1.0, 2.0)
        c["preview"]["contact_sheet_path"] = "previews/abc.jpg"
        approve(c, "reviewer", channel="chat", statement="Yes.")
        ledger.save("approve", c)
        remember(ledger, c, "approved", "Good light.", "reviewer")
        library.learn_from_candidate(self.project, c["id"])
        stored = json.loads(library.index_path().read_text(encoding="utf-8"))
        self.assertEqual("Full Moon", stored["assets"][0]["title"])
        self.assertNotIn("jpg", stored["assets"][0]["tags"])
        # What 2.6.6 stored has the name of the page.
        stored["assets"][0]["title"] = "File:Full Moon.jpg"
        library.index_path().write_text(json.dumps(stored), encoding="utf-8")
        self.assertEqual(["Full Moon"], [row["title"] for row in library.hints("full moon")])

    def test_the_ledger_of_a_project_never_names_another_project_path(self):
        ledger, c = approved_candidate(self.project)
        remember(ledger, c, "approved", "The exact wide shot for the line.", "reviewer")
        identity = project_id(ledger)
        library.learn_from_candidate(self.project, c["id"], shot="beat-01")
        raw = library.index_path().read_text(encoding="utf-8")
        self.assertNotIn(str(self.project), raw)
        self.assertNotIn("project_path", raw)
        used = json.loads(raw)["assets"][0]["used_by"][0]
        self.assertEqual({"project_id", "shot", "at"}, set(used), used)
        self.assertEqual(identity, used["project_id"])
        self.assertEqual("beat-01", used["shot"])

    def test_reusing_the_same_asset_only_adds_a_use(self):
        ledger, c = approved_candidate(self.project)
        remember(ledger, c, "approved", "The exact wide shot for the line.", "reviewer")
        first = library.learn_from_candidate(self.project, c["id"], shot="beat-01")
        second = library.learn_from_candidate(self.project, c["id"], shot="beat-02")
        self.assertEqual(first["entry"]["asset_id"], second["entry"]["asset_id"])
        data = json.loads(library.index_path().read_text(encoding="utf-8"))
        self.assertEqual(1, len(data["assets"]))
        self.assertEqual(2, len(data["assets"][0]["used_by"]))

    def test_a_candidate_without_a_reference_is_refused(self):
        _, c = approved_candidate(self.project)
        with self.assertRaisesRegex(ValueError, "remember"):
            library.learn_from_candidate(self.project, c["id"])

    def test_a_library_entry_never_makes_fetch_pass_in_another_project(self):
        ledger, c = approved_candidate(self.project)
        remember(ledger, c, "approved", "The exact wide shot for the line.", "reviewer")
        library.learn_from_candidate(self.project, c["id"])
        other = Path(self.tmp.name) / "other"
        other.mkdir()
        fresh = Ledger(other).add(candidate("youtube", "abc", "NASA rocket lifting off", c["source_url"]))
        hits = library.search("rocket")["assets"]
        self.assertTrue(hits)
        with self.assertRaises(ValueError):
            require_fetch(fresh)
        self.assertEqual([], fresh["rights"]["evidence"])
        self.assertEqual("pending", fresh["approval"]["status"])

    def test_two_writers_at_once_keep_both_entries(self):

        errors = []

        def write(n):
            try:
                library.learn_query(f"search {n}", "youtube", "hit")
            # The test wants the real failure, to make sure that none happened.
            except Exception as e:  # noqa: BLE001  # pylint: disable=broad-exception-caught
                errors.append(e)

        threads = [threading.Thread(target=write, args=(n,)) for n in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual([], errors)
        data = json.loads(library.index_path().read_text(encoding="utf-8"))
        self.assertEqual(8, len(data["queries"]))
        self.assertFalse(list(library.library_dir().glob("*.tmp")))
        self.assertFalse((library.library_dir() / "index.lock").exists())

    def test_the_same_query_counts_up_instead_of_piling_lines(self):
        for _ in range(3):
            library.learn_query("rocket launching", "pexels", "miss", auto=True)
        data = json.loads(library.index_path().read_text(encoding="utf-8"))
        self.assertEqual(1, len(data["queries"]))
        self.assertEqual(3, data["queries"][0]["count"])
        self.assertEqual(3, data["providers"]["pexels"]["outcomes"]["miss"])

    def test_the_query_list_has_a_ceiling_and_drops_automatic_ones_first(self):
        library.learn_query("search written by a person", "youtube", "hit")
        for n in range(library.MAX_QUERIES + 10):
            library.learn_query(f"automatic {n}", "pexels", "miss", auto=True)
        data = json.loads(library.index_path().read_text(encoding="utf-8"))
        self.assertEqual(library.MAX_QUERIES, len(data["queries"]))
        self.assertIn("search written by a person", [q["query"] for q in data["queries"]])

    def test_hints_never_repeat_free_text_from_another_project(self):
        ledger, c = approved_candidate(self.project)
        remember(ledger, c, "approved", "Client X asked for this shot.", "reviewer")
        library.learn_from_candidate(self.project, c["id"])
        for hint in library.hints("rocket"):
            self.assertNotIn("reason", hint)
            self.assertNotIn("by", hint)
        explicit = library.search("rocket")["assets"][0]
        self.assertEqual("Client X asked for this shot.", explicit["reason"])

    def test_an_unreadable_index_never_breaks_search(self):
        library.learn_query("rocket launching", "youtube", "hit")
        library.index_path().write_text("{ this is not json", encoding="utf-8")
        self.assertEqual([], library.hints("rocket"))

    def test_the_tests_never_point_at_the_real_home(self):

        os.environ.pop("GB_HOME", None)

        os.environ["GB_HOME"] = str(_isolation.GB_HOME)
        # `GB_HOME` may be spelled through a link (`/var` is `/private/var` on macOS) while `gettempdir()` is not.
        home, temp = (os.path.realpath(path) for path in (library.home_dir(), tf.gettempdir()))
        self.assertTrue(home.startswith(temp), library.home_dir())
        self.assertNotEqual(Path.home() / ".getbrolls", library.home_dir())

    def test_search_finds_assets_queries_and_preferences(self):
        ledger, c = approved_candidate(self.project)
        remember(ledger, c, "approved", "The exact wide shot for the line.", "reviewer")
        library.learn_from_candidate(self.project, c["id"])
        library.learn_query("rocket launching", "youtube", "hit")
        library.learn_preference("Rocket always in a wide shot.")
        answer = library.search("ROCKET")
        self.assertTrue(answer["assets"] and answer["queries"] and answer["preferences"])
        self.assertEqual([], library.search("sushi")["assets"])


class LibraryCommandTests(LibraryBase):
    def test_both_subcommands_are_summarised_and_take_project(self):
        for name in ("learn", "library"):
            self.assertIn(name, SUMMARIES)
            args = build_parser().parse_args(
                [name, "--project", "/tmp/x"] + (["--preference", "x"] if name == "learn" else ["--search", "x"])
            )
            self.assertEqual("/tmp/x", args.project)

    def test_learn_and_library_through_the_cli(self):
        env = {"GB_HOME": str(self.home)}
        run_cli("init-rules", "--project", self.project, env=env)
        answer = run_cli(
            "learn",
            "--project",
            self.project,
            "--query",
            "rocket launching",
            "--provider",
            "youtube",
            "--outcome",
            "hit",
            env=env,
        )
        self.assertTrue(answer["rights_not_transferable"])
        found = run_cli("library", "--project", self.project, "--search", "rocket", env=env)
        self.assertTrue(found["rights_not_transferable"])
        self.assertEqual(1, len(found["queries"]))

    def test_a_search_does_not_match_by_the_words_that_every_sentence_has(self):
        env = {"GB_HOME": str(self.home)}
        run_cli("init-rules", "--project", self.project, env=env)
        for query in ("the crew of the ship", "rocket launching"):
            run_cli(
                *("learn", "--project", self.project, "--query", query, "--provider", "youtube", "--outcome", "hit"),
                env=env,
            )
        found = run_cli("library", "--project", self.project, "--search", "the smoke of the rocket", env=env)
        self.assertEqual(["rocket launching"], [q["query"] for q in found["queries"]])

    def test_search_appends_hints_and_records_a_failed_provider(self):

        args = build_parser().parse_args(
            [
                "search",
                "--project",
                str(self.project),
                "--query",
                "rocket launching",
                "--provider",
                "pexels",
            ]
        )
        library.learn_query("rocket launching", "youtube", "hit")
        with (
            patch("getbrolls.providers.search", side_effect=ValueError("missing key")),
            self.assertRaises(ValueError),
        ):
            execute(args)
        data = json.loads(library.index_path().read_text(encoding="utf-8"))
        automatic = [q for q in data["queries"] if q.get("auto")]
        self.assertEqual(["pexels"], [q["provider"] for q in automatic])
        self.assertEqual("miss", automatic[0]["outcome"])
        with patch("getbrolls.providers.search", return_value=[]):
            result: Any = execute(args)
        hints = result["library_hints"]
        self.assertTrue(all(h["rights_not_transferable"] for h in hints))
        self.assertLessEqual(len(hints), 5)
        self.assertIn("rocket launching", [h.get("query") for h in hints])

    def test_the_search_rung_mentions_the_library_without_changing_the_command(self):

        state = {
            "project": str(self.project),
            "counts": {"candidates": 0},
            "brief": {"beats": 1, "covered": 1, "missing": [], "conflicts": []},
        }
        plain = next_action(state)
        self.assertNotIn("check the library", plain["for_human"])
        library.learn_query("rocket launching", "youtube", "hit")
        with_library = next_action(state)
        self.assertIn("check the library", with_library["for_human"])
        self.assertEqual(plain["command"], with_library["command"])
        build_parser().parse_args(shlex.split(with_library["command"])[2:])

    def test_the_cli_refuses_learn_without_anything_to_learn(self):
        error = run_cli("learn", "--project", self.project, expect=1)
        self.assertIn("--query", error["error"])


class IsolationIsStructural(unittest.TestCase):
    """`tests/_isolation.py` was a convention: six modules imported it, the rest relied on luck.

    `discover -s tests` does not import `tests/__init__.py`, and unittest has no session
    hook, so this cannot live in one place. What a test can do is guarantee it:
    every module that reaches the library, the `next_action` ladder or the CLI, directly or
    indirectly, imports `_isolation` first, and no run touches `~/.getbrolls`.
    """

    # `import execute`/`import main` catch the case where `execute`/`cli.main` come in only
    # as a reference (such as `audited(args, execute)`), with no literal "execute(" in the text;
    # `load_rules` is the very point that reads `~/.getbrolls/RULES.md` in `rules.py`.
    REACHES_HOME = re.compile(
        r"\blibrary\b|\bguidance\b|next_action|commands\.execute|\bexecute\(|run_cli|gb\.py"
        r"|load_rules|import execute\b|from getbrolls\.cli import main\b"
    )

    def test_every_module_that_can_reach_the_personal_folder_imports_isolation(self):
        offenders = []
        for path in sorted((ROOT / "tests").glob("test_*.py")):
            text = path.read_text(encoding="utf-8")
            if self.REACHES_HOME.search(text) and "import _isolation" not in text:
                offenders.append(path.name)
        self.assertEqual([], offenders)

    def test_isolation_points_gb_home_away_from_the_real_one(self):
        self.assertEqual(os.environ["GB_HOME"], str(_isolation.GB_HOME))
        self.assertNotEqual(Path.home() / ".getbrolls", _isolation.GB_HOME)


if __name__ == "__main__":
    unittest.main()
