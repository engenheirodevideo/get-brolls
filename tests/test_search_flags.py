"""`search --shot` and `search --dry-run`: link to the beat, and diagnose without dirtying the project.

`search --shot` was refused although SKILL.md, `references/` and `brief --beat` promised
the flag, and searches meant only to diagnose polluted the `status` counts.
"""

import json
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch

# The skill's personal folder goes to a temp dir: no test touches ~/.getbrolls.
import _isolation  # noqa: F401  (import side effect: defines GB_HOME)  # pylint: disable=unused-import
from _cli import run_cli
from _paths import ROOT  # noqa: F401  (import side effect: puts scripts/ on sys.path)  # pylint: disable=unused-import

from getbrolls import library, providers, social
from getbrolls.brief import beat_commands, search_query
from getbrolls.commands import execute
from getbrolls.ledger import Ledger
from getbrolls.models import candidate
from getbrolls.rules import format_report, load_rules
from getbrolls.runtime import OperationError, audited


def found(n=2):
    return [
        candidate("youtube", f"id{i}", f"Video {i}", f"https://www.youtube.com/watch?v=aaaaaaaaaa{i}") for i in range(n)
    ]


def args(project, **extra):
    base = {
        "command": "search",
        "project": str(project),
        "env_file": None,
        "confirm_format_change": False,
        "provider": "youtube",
        "query": "SLS rocket lifting off",
        "limit": 5,
        "intent": "literal",
        "shot": None,
        "dry_run": False,
    }
    base.update(extra)
    return types.SimpleNamespace(**base)


def manifest(project):
    """Manifest as it is on disk; `{"items": []}` when the project was not even created."""
    path = Path(project) / "brolls" / "manifest.json"
    if not path.is_file():
        return {"items": []}
    return json.loads(path.read_text(encoding="utf-8"))


class ShotFlag(unittest.TestCase):
    def test_shot_suffixes_the_id_and_records_the_beat_like_resolve_does(self):
        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(providers, "search", return_value=found()):
                result = audited(args(tmp, shot="opening"), execute)
            for item in result["items"]:
                self.assertTrue(item["id"].endswith(":shot:opening"), item["id"])
                self.assertEqual("opening", item["shot"])
            saved = manifest(tmp)["items"]
            self.assertEqual({"opening"}, {c["shot"] for c in saved})

    def test_without_shot_nothing_changes(self):
        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(providers, "search", return_value=found(1)):
                result = audited(args(tmp), execute)
            self.assertNotIn("shot", result["items"][0])
            self.assertNotIn(":shot:", result["items"][0]["id"])

    def test_a_shot_with_a_path_separator_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            for bad in ("../escape", "with space", "a/b", ""):
                with self.subTest(bad=bad):
                    with patch.object(providers, "search", return_value=found(1)):
                        if bad == "":
                            # Empty means "not given", not an error: the old behavior.
                            audited(args(tmp + "/empty", shot=bad), execute)
                            continue
                        with self.assertRaises(Exception) as caught:
                            audited(args(tmp, shot=bad), execute)
                    self.assertIn("--shot", str(caught.exception))


class DryRun(unittest.TestCase):
    def test_dry_run_lists_results_without_touching_the_manifest(self):
        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(providers, "search", return_value=found(3)):
                first = audited(args(tmp), execute)
            before = manifest(tmp)
            self.assertEqual(3, len(before["items"]))
            with patch.object(providers, "search", return_value=found(3)):
                result = audited(args(tmp, dry_run=True), execute)
            self.assertTrue(result["dry_run"])
            self.assertEqual(3, len(result["items"]))
            self.assertIn("nothing was recorded", result["note"])
            # Byte for byte: a diagnostic search must not touch the project.
            self.assertEqual(before, manifest(tmp))
            self.assertEqual(len(first["items"]), len(before["items"]))

    def test_dry_run_on_an_empty_project_registers_nothing_at_all(self):
        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(providers, "search", return_value=found(2)):
                result = audited(args(tmp, dry_run=True), execute)
            self.assertEqual(2, len(result["items"]))
            self.assertEqual([], manifest(tmp)["items"])

    def test_dry_run_still_carries_the_shot_in_the_listing(self):
        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(providers, "search", return_value=found(1)):
                result = audited(args(tmp, dry_run=True, shot="opening"), execute)
            self.assertEqual("opening", result["items"][0]["shot"])
            self.assertEqual([], manifest(tmp)["items"])

    def test_dry_run_does_not_learn_the_automatic_miss(self):
        """A diagnostic run does not become editorial memory: the source that failed in the trial is not marked."""
        boom = providers.ProviderError("missing key")
        query = "query only for the dry-run test"

        def learned():
            return [q for q in library.load_index()["queries"] if q.get("query") == query]

        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(providers, "search", side_effect=boom), self.assertRaises(OperationError):
                audited(args(tmp, dry_run=True, query=query), execute)
            self.assertEqual([], learned())
            # Without `--dry-run`, the same failure is still learned.
            with patch.object(providers, "search", side_effect=boom), self.assertRaises(OperationError):
                audited(args(tmp, query=query), execute)
            rows = learned()
            self.assertEqual(1, len(rows))
            self.assertTrue(rows[0]["auto"])
            self.assertEqual("miss", rows[0]["outcome"])

    def test_search_dry_run_never_rewrites_the_manifest(self):
        """Neither the format gate nor the recovery writes during a diagnostic search."""
        with tempfile.TemporaryDirectory() as tmp:
            ledger = Ledger(tmp)
            c = candidate("local", "seen", "Synthetic", "https://example.org/a")
            c["media"].update(kind="image", width=1920, height=1080)
            c["format"] = format_report(c, load_rules(tmp))
            c["preview"]["poster_path"] = "previews/seen.jpg"
            ledger.add(c)
            ledger.save("fixture", c)
            run_cli("init-rules", "--format", "reels", project=tmp)
            brolls = Path(tmp) / "brolls"
            for folder in ("previews", "candidates"):
                for child in (brolls / folder).iterdir():
                    child.unlink()
                (brolls / folder).rmdir()

            logs = ("getbrolls.log", "diagnostics.jsonl")

            def snapshot():
                # The logs change with every command; the rest of `brolls/` must not change.
                return {
                    str(path.relative_to(brolls)): None if path.is_dir() or path.name in logs else path.read_bytes()
                    for path in brolls.rglob("*")
                }

            before = snapshot()
            self.assertIn("events.jsonl", before)
            with patch.object(providers, "search", return_value=found(1)):
                result = audited(args(tmp, dry_run=True), execute)
            self.assertTrue(result["dry_run"])
            self.assertEqual(before, snapshot())

    def test_a_normal_search_reports_dry_run_false(self):
        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(providers, "search", return_value=found(1)):
                result = audited(args(tmp), execute)
            self.assertFalse(result["dry_run"])
            self.assertNotIn("nothing was recorded", result.get("note") or "")


# One accented title on purpose: it has to reach the summary line unchanged.
YTDLP_FLAT = {
    "entries": [
        {
            "id": "AV8Rv74TPGE",
            "title": "SLS liftoff",
            "channel": "NASA",
            "duration": 95,
            "thumbnails": [{"url": "https://i.ytimg.com/vi/AV8Rv74TPGE/hq.jpg"}],
        },
        {
            "id": "BV8Rv74TPGF",
            "title": "Separação dos boosters",
            "uploader": "Space Channel",
            "duration": 42,
            "thumbnails": [],
        },
        {"id": "CV8Rv74TPGH", "title": "View from orbit", "duration": 12, "thumbnails": []},
        {"id": "DV8Rv74TPGI", "title": "Capsule return", "duration": 8, "thumbnails": []},
    ]
}


class ProviderFactsInTheListing(unittest.TestCase):
    """What YouTube already answers in the search: channel and duration, without another call."""

    def stub(self, tmp, **extra):

        with patch.object(social, "run", return_value=(json.dumps(YTDLP_FLAT), [])):
            return audited(args(tmp, limit=5, **extra), execute)

    def test_channel_uploader_and_duration_reach_the_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = self.stub(tmp)
            rows = {r["id"]: r for r in result["items"]}
            first = rows["youtube:AV8Rv74TPGE"]
            self.assertEqual("NASA", first["channel"])
            self.assertEqual("NASA", first["uploader"])
            self.assertEqual(95, first["duration_s"])
            # `uploader` counts when the source does not send `channel`.
            self.assertEqual("Space Channel", rows["youtube:BV8Rv74TPGF"]["channel"])
            # With no channel at all, the key is not made up.
            self.assertNotIn("channel", rows["youtube:CV8Rv74TPGH"])

    def test_the_shortcuts_do_not_leak_into_the_manifest(self):
        expected = {"youtube:" + row["id"]: row["duration"] for row in YTDLP_FLAT["entries"]}
        with tempfile.TemporaryDirectory() as tmp:
            self.stub(tmp)
            items = manifest(tmp)["items"]
            self.assertEqual(sorted(expected), sorted(c["id"] for c in items))
            for item in items:
                self.assertNotIn("channel", item)
                self.assertNotIn("uploader", item)
                self.assertNotIn("duration_s", item)
                # The duration stays in its usual place, with the literal value of the stub.
                self.assertEqual(expected[item["id"]], item["media"]["duration_s"])

    def test_summary_line_counts_and_names_the_first_three(self):
        with tempfile.TemporaryDirectory() as tmp:
            line = self.stub(tmp)["summary"]["line"]
            self.assertIn("4 candidates", line)
            self.assertIn("SLS liftoff", line)
            self.assertIn("Separação dos boosters", line)
            self.assertIn("View from orbit", line)
            # The fourth becomes a count, not a title.
            self.assertNotIn("Capsule return", line)
            self.assertIn("+1", line)

    def test_summary_line_says_when_nothing_came_and_flags_the_dry_run(self):
        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(providers, "search", return_value=[]):
                empty = audited(args(tmp), execute)
            self.assertIn("returned no candidates", empty["summary"]["line"])
            with patch.object(providers, "search", return_value=found(1)):
                dry = audited(args(tmp, dry_run=True), execute)
            self.assertIn("1 candidate:", dry["summary"]["line"])
            self.assertIn("Dry run: nothing was recorded", dry["summary"]["line"])


class RerunTests(unittest.TestCase):
    """The same search again: what is already in the manifest stays as it was recorded."""

    def test_rerun_after_the_source_edited_a_title_reuses_the_candidate(self):
        titles = {"v1": "First video", "v2": "Second video"}

        def fake(name, query, limit, media="any"):
            return [
                candidate("commons", sid, title, f"https://commons.wikimedia.org/wiki/File:{sid}.webm")
                for sid, title in titles.items()
            ]

        with tempfile.TemporaryDirectory() as tmp, patch.object(providers, "search", side_effect=fake):
            audited(args(tmp, provider="commons", query="test"), execute)
            titles["v2"] = "Second video (official version)"
            titles["v3"] = "Third video"
            result = audited(args(tmp, provider="commons", query="test"), execute)
            self.assertEqual(["commons:v1", "commons:v2", "commons:v3"], sorted(item["id"] for item in result["items"]))
            saved = {c["id"]: c for c in manifest(tmp)["items"]}
            self.assertEqual(["commons:v1", "commons:v2", "commons:v3"], sorted(saved))
            self.assertEqual("Second video", saved["commons:v2"]["title"])
            rows = {item["id"]: item for item in result["items"]}
            self.assertEqual("Second video", rows["commons:v2"]["title"])


class LongQueryRetry(unittest.TestCase):
    """A whole sentence comes back empty; the search shortens it once and says that it did."""

    # In Portuguese on purpose: shortening drops the Portuguese stopwords.
    LONG = "print da página de preços do concorrente com o valor em destaque"

    def test_zero_items_with_a_long_query_retries_once_with_six_tokens(self):
        seen = []

        def fake(name, query, limit, media="any"):
            seen.append(query)
            # The 6 is SEARCH_QUERY_TOKENS, from search_commands.py.
            return found(2) if len(query.split()) <= 6 else []  # noqa: PLR2004

        with tempfile.TemporaryDirectory() as tmp, patch.object(providers, "search", side_effect=fake):
            result = audited(args(tmp, query=self.LONG), execute)
        self.assertEqual([self.LONG, "print página preços concorrente valor destaque"], seen)
        self.assertEqual(2, len(result["items"]))
        self.assertEqual(self.LONG, result["query"])
        self.assertEqual("print página preços concorrente valor destaque", result["query_used"])
        self.assertEqual(self.LONG, result["retry"]["from"])
        self.assertIn("it was repeated once", result["summary"]["line"])

    def test_shortened_retry_keeps_the_excluded_count(self):
        """What the rules blocked for the whole sentence is still counted after the retry."""
        seen = []

        def fake(name, query, limit, media="any"):
            seen.append(query)
            if len(seen) > 1:
                return []
            return [candidate("youtube", f"id{i}", f"Video {i}", f"https://blocked.example/v{i}") for i in range(5)]

        with tempfile.TemporaryDirectory() as tmp:
            rules = {**load_rules(tmp), "blocked_domains": ["blocked.example"]}
            Path(tmp, "RULES.md").write_text("```json\n" + json.dumps(rules) + "\n```\n", encoding="utf-8")
            with patch.object(providers, "search", side_effect=fake):
                result = audited(args(tmp, query=self.LONG), execute)
        self.assertEqual(2, len(seen))
        self.assertEqual([], result["items"])
        self.assertEqual(5, result["excluded_by_rules"])
        self.assertIn("5 left out by the rules", result["summary"]["line"])

    def test_shortened_retry_counts_each_excluded_video_once(self):
        """The short query is broader and returns the same blocked ones: each video counts once."""
        seen = []

        def fake(name, query, limit, media="any"):
            seen.append(query)
            return [candidate("youtube", f"id{i}", f"Video {i}", f"https://blocked.example/v{i}") for i in range(5)]

        with tempfile.TemporaryDirectory() as tmp:
            rules = {**load_rules(tmp), "blocked_domains": ["blocked.example"]}
            Path(tmp, "RULES.md").write_text("```json\n" + json.dumps(rules) + "\n```\n", encoding="utf-8")
            with patch.object(providers, "search", side_effect=fake):
                result = audited(args(tmp, query=self.LONG), execute)
        self.assertEqual(2, len(seen))
        self.assertEqual(5, result["excluded_by_rules"])
        self.assertIn("5 left out by the rules", result["summary"]["line"])
        # Results came back, all blocked: the note does not say that the search "returned nothing".
        self.assertNotIn("returned nothing", result["retry"]["note"])
        self.assertIn("blocked by the rules", result["retry"]["note"])

    def test_a_short_query_is_never_retried(self):
        seen = []

        def fake(name, query, limit, media="any"):
            seen.append(query)
            return []

        with tempfile.TemporaryDirectory() as tmp, patch.object(providers, "search", side_effect=fake):
            result = audited(args(tmp, query="SLS rocket lifting off"), execute)
        self.assertEqual(["SLS rocket lifting off"], seen)
        self.assertNotIn("retry", result)

    def test_the_zero_is_never_silent(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(providers, "search", return_value=[]):
            result = audited(args(tmp, query="SLS rocket lifting off"), execute)
        line = result["summary"]["line"]
        self.assertEqual([], result["items"])
        self.assertIn("returned no candidates", line)
        self.assertIn("SLS rocket lifting off", line)
        self.assertIn("resolve --url", line)

    def test_a_retry_that_also_comes_back_empty_still_explains_itself(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(providers, "search", return_value=[]):
            result = audited(args(tmp, query=self.LONG), execute)
        self.assertEqual([], result["items"])
        self.assertIn("it was repeated once", result["summary"]["line"])
        self.assertEqual("print página preços concorrente valor destaque", result["query_used"])


class BeatQueryIsEntityAndAction(unittest.TestCase):
    """`brief --beat` sends entity + action, not the sentence written for people."""

    def beat(self, target, queries=None):
        return {
            "id": "opening",
            "target": target,
            "queries": queries or [],
            "intent": "literal",
            "allowed_sources": ["youtube"],
            "stock": False,
            "narration": None,
        }

    def test_a_long_target_is_trimmed_to_six_meaningful_tokens(self):

        beat = self.beat("print da página de preços do concorrente com o valor em destaque")
        self.assertEqual("print página preços concorrente valor destaque", search_query(beat))
        self.assertLessEqual(len(search_query(beat).split()), 6)
        command = beat_commands("/tmp/project", beat)["search"]
        self.assertIn("print página preços concorrente valor destaque", command)
        self.assertNotIn("da página", command)

    def test_an_explicit_query_from_the_person_goes_through_untouched(self):

        beat = self.beat("anything", queries=["exatamente o que eu quero buscar aqui agora"])
        self.assertEqual("exatamente o que eu quero buscar aqui agora", search_query(beat))


class UnknownSourceTests(unittest.TestCase):
    def test_a_source_that_does_not_exist_is_not_a_source_without_search(self):
        with tempfile.TemporaryDirectory() as tmp:
            for name, said, unsaid in (
                ("nonexistent", "Source nonexistent does not exist", "has no search"),
                ("instagram", "This source has no search", "does not exist"),
            ):
                with self.subTest(provider=name):
                    refused = run_cli("search", "--provider", name, "--query", "sea", project=tmp, expect=1)
                    self.assertEqual("INVALID_DATA", refused["error_code"])
                    self.assertIn(said, refused["error"])
                    self.assertNotIn(unsaid, refused["error"])


if __name__ == "__main__":
    unittest.main()
