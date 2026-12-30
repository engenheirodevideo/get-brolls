"""Observability: `status` answers where the project stands and the commands sum up their result."""

import copy
import hashlib
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from typing import ClassVar
from unittest import mock

# The skill's personal folder goes to a temp dir: no test touches ~/.getbrolls.
import _isolation  # noqa: F401  (import effect: sets GB_HOME)  # pylint: disable=unused-import
from _paths import CLI_ARGV, ROOT, split_command
from test_brief import VALID, write_brief
from test_brief_roteiro import fetched, store_at
from test_guidance import LADDER_PHRASES, LADDER_STATES

from getbrolls import delivery, serve
from getbrolls.commands import (
    FLOW_SUMMARIES,
    STATUS_STAGES,
    _flow_state,
    _step_candidates,
    status_next,
    summary_next,
    with_summary,
)
from getbrolls.guidance import next_action
from getbrolls.ledger import Ledger
from getbrolls.models import candidate, now, set_segment
from getbrolls.runtime import project_lock

# Audit infrastructure: `audited()` writes these files whatever the command.
AUDIT_FILES = {"diagnostics.jsonl", ".command.lock"}


def run_cli(test, *args):
    """A cheap CLI call: the real cycle with FFmpeg lives in tests/test_cli.py."""
    done = subprocess.run(
        [*CLI_ARGV, *map(str, args)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    test.assertEqual(0, done.returncode, done.stderr)
    return json.loads(done.stdout)


def fixture(root):
    """A synthetic project with one item in each stage of the flow."""
    ledger = Ledger(root)
    pending = candidate("local", "a", "No preview")
    set_segment(pending, 0, 1)

    delivered = candidate("local", "b", "Delivered")
    set_segment(delivered, 0, 2)
    delivered["preview"]["gif_path"] = "previews/b.gif"
    delivered["approval"] = {
        "status": "approved",
        "by": "reviewer",
        "at": now(),
        "revision": 1,
    }
    delivered["rights"]["status"] = "permitted"
    delivered["rights"]["evidence"] = ["Synthetic evidence of the test"]
    delivered["output"] = {"path": "clips/b.mp4", "sha256": "0" * 64, "verified": True}
    delivered["state"] = "verified"

    rejected = candidate("local", "c", "Rejected")
    set_segment(rejected, 0, 1)
    rejected["preview"]["contact_sheet_path"] = "previews/c.jpg"
    rejected["approval"]["status"] = "rejected"
    rejected["state"] = "rejected"

    # It has a frame and nobody decided: this is the only item with a decision that is really pending.
    undecided = candidate("local", "d", "Waiting for a decision")
    set_segment(undecided, 0, 1)
    undecided["preview"]["contact_sheet_path"] = "previews/d.jpg"
    undecided["state"] = "awaiting_approval"

    items = [ledger.add(item) for item in (pending, delivered, rejected, undecided)]
    ledger.save_many("fixture", items)
    return ledger


def put_in_delivery(root, item):
    """The clip of `item` in the project and, under the name of its delivery record, in `entrega/`."""
    for path in (Path(root) / "brolls" / item["output"]["path"], Path(root) / item["delivery"]["path"]):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"clip")


def snapshot(root):
    """Content and mtime of each project file, except the audit files of the CLI."""
    state = {}
    for path in sorted(root.rglob("*")):
        relative = str(path.relative_to(root))
        if path.is_dir():
            state[relative] = "dir"
            continue
        if path.name in AUDIT_FILES:
            continue
        state[relative] = (
            path.stat().st_mtime_ns,
            hashlib.sha256(path.read_bytes()).hexdigest(),
        )
    return state


class StatusCommandTests(unittest.TestCase):
    def call(self, *args):
        return run_cli(self, *args)

    def test_status_counts_and_lists_every_stage(self):
        with tempfile.TemporaryDirectory() as tmp:
            fixture(tmp)
            payload = self.call("status", "--project", tmp)
            self.assertEqual(
                {
                    "candidates": 4,
                    "previews": 3,
                    "pending": 1,
                    "approved": 1,
                    "rejected": 1,
                    "permitted": 1,
                    "delivered": 1,
                    "verified": 1,
                },
                payload["counts"],
            )
            # `local:a` has no frame: nobody can decide on it, so it is not
            # a pending decision. It is an item that still needs a preview.
            self.assertEqual(["local:d"], payload["stages"]["pending"])
            self.assertEqual(["local:b"], payload["stages"]["delivered"])
            self.assertEqual(["local:c"], payload["stages"]["rejected"])
            self.assertEqual(
                ["local:a", "local:b", "local:c", "local:d"],
                [item["id"] for item in payload["items"]],
            )
            self.assertEqual(4, payload["journal"]["events"])
            self.assertEqual("fixture", payload["journal"]["last"]["operation"])
            self.assertIsNone(payload["review_page"])

    def test_status_summary_comes_first_and_names_the_next_step(self):
        with tempfile.TemporaryDirectory() as tmp:
            fixture(tmp)
            payload = self.call("status", "--project", tmp)
            self.assertEqual("summary", next(iter(payload)))
            summary = payload["summary"]
            # `line/stages/next` still come first; `do` and `brief` are additive.
            self.assertEqual(["line", "stages", "next"], list(summary)[:3])
            self.assertLessEqual({"line", "stages", "next", "do", "brief"}, set(summary))
            self.assertIn("candidates found", summary["line"])
            self.assertEqual(
                [plural for _, _, plural in STATUS_STAGES],
                [stage["stage"] for stage in summary["stages"]],
            )
            # Item `d` has a preview and nobody decided: the human decision wins over the
            # rung that generates more previews for the items left without a frame.
            self.assertIn("human decision", summary["next"])
            # With no BRIEF.md and a preview waiting for a decision, `do` follows the same rule as
            # `next`: the pending human decision wins (the brief only leads before the
            # first preview), and `summary["brief"]` is None.
            self.assertEqual("approve", summary["do"]["step"])
            self.assertIn("approve", summary["do"]["command"])
            self.assertTrue(summary["do"]["for_human"])
            self.assertTrue(summary["do"]["blocking_human"])
            self.assertIsNone(summary["do"]["url"])
            self.assertIsNone(summary["brief"])

    def test_status_counts_brief_coverage_without_writing(self):

        with tempfile.TemporaryDirectory() as tmp:
            fixture(tmp)
            write_brief(tmp, VALID)
            before = sorted(p.name for p in Path(tmp).iterdir())
            payload = self.call("status", "--project", tmp)
            summary = payload["summary"]
            self.assertEqual({"beats": 2, "covered": 0, "missing": 2, "blocked": 0}, summary["brief"])
            # No beat has a candidate, but item `d` has a preview and nobody decided:
            # the human decision wins over the rung that searches footage for the first beat.
            self.assertEqual("approve", summary["do"]["step"])
            self.assertTrue(summary["do"]["blocking_human"])
            self.assertNotIn("opening", summary["do"]["for_human"])
            self.assertEqual(before, sorted(p.name for p in Path(tmp).iterdir()))

    def test_brief_search_comes_back_once_nobody_owes_a_decision(self):

        with tempfile.TemporaryDirectory() as tmp:
            ledger = fixture(tmp)
            # Decides the only item with a pending preview: the ladder goes back to the beat without footage.
            undecided = next(c for c in ledger.data["items"] if c["title"] == "Waiting for a decision")
            undecided["approval"]["status"] = "rejected"
            undecided["state"] = "rejected"
            ledger.save_many("decide", [undecided])
            write_brief(tmp, VALID)
            summary = self.call("status", "--project", tmp)["summary"]
            self.assertEqual("brief-search", summary["do"]["step"])
            self.assertIn("opening", summary["do"]["for_human"])
            self.assertIn("search --project", summary["do"]["command"])

    def test_status_tells_a_broken_brief_apart_from_a_missing_one(self):

        with tempfile.TemporaryDirectory() as tmp:
            fixture(tmp)
            broken = copy.deepcopy(VALID)
            broken["beats"][1]["id"] = broken["beats"][0]["id"]
            write_brief(tmp, broken)
            summary = self.call("status", "--project", tmp)["summary"]
            self.assertEqual("brief-invalid", summary["do"]["step"])
            self.assertIn("brief --validate", summary["do"]["command"])
            self.assertTrue(summary["do"]["why"])
            self.assertIsNone(summary["brief"])

    def test_status_command_points_at_the_same_project_it_reports(self):
        with tempfile.TemporaryDirectory() as tmp:
            fixture(tmp)
            payload = self.call("status", "--project", tmp)
            # `project` in the report is the brolls/ folder; the command points to its root,
            # without resolving symbolic links on its own.
            argv = split_command(payload["summary"]["do"]["command"])
            self.assertEqual(str(Path(payload["project"]).parent), argv[argv.index("--project") + 1])

    def test_status_next_step_follows_the_flow(self):
        base = dict.fromkeys(
            (
                "candidates",
                "previews",
                "pending",
                "approved",
                "rejected",
                "permitted",
                "delivered",
                "verified",
            ),
            0,
        )
        self.assertIn("search", status_next(base))
        self.assertIn("preview", status_next({**base, "candidates": 2}))
        self.assertIn("review", status_next({**base, "candidates": 2, "previews": 2}))
        self.assertIn(
            "permit",
            status_next({**base, "candidates": 2, "previews": 2, "approved": 2}),
        )
        self.assertIn(
            "fetch",
            status_next({**base, "candidates": 2, "previews": 2, "approved": 2, "permitted": 2}),
        )
        self.assertIn(
            "verify",
            status_next(
                {
                    **base,
                    "candidates": 2,
                    "previews": 2,
                    "approved": 2,
                    "permitted": 2,
                    "delivered": 2,
                }
            ),
        )
        self.assertIn(
            "All done",
            status_next(
                {
                    **base,
                    "candidates": 2,
                    "previews": 2,
                    "approved": 2,
                    "permitted": 2,
                    "delivered": 2,
                    "verified": 2,
                }
            ),
        )

    def test_a_candidate_without_a_preview_is_not_a_pending_decision(self):
        """Counting as a "pending decision" an item that nobody can decide on inflated the number."""
        with tempfile.TemporaryDirectory() as tmp:
            fixture(tmp)
            payload = self.call("status", "--project", tmp)
            self.assertNotIn("local:a", payload["stages"]["pending"])
            self.assertEqual(["local:d"], payload["stages"]["pending"])
            self.assertIn("human decision", payload["summary"]["next"])

    def test_a_storyboard_without_previews_is_reported_as_empty(self):
        with tempfile.TemporaryDirectory() as tmp:
            ledger = Ledger(tmp)
            bare = candidate("local", "a", "No preview")
            set_segment(bare, 0, 1)
            ledger.save_many("fixture", [ledger.add(bare)])
            reviewed = self.call("review", "--project", tmp)
            self.assertIn(
                "EMPTY_STORYBOARD",
                [w["code"] for w in reviewed.get("warnings", [])],
            )
            payload = self.call("status", "--project", tmp)
            self.assertTrue(any("Empty Storyboard" in w for w in payload["summary"]["warnings"]))

    def test_a_fully_delivered_project_reports_the_flow_as_complete(self):
        with tempfile.TemporaryDirectory() as tmp:
            ledger = Ledger(tmp)
            done = candidate("local", "b", "Delivered")
            set_segment(done, 0, 2)
            done["preview"]["gif_path"] = "previews/b.gif"
            done["approval"] = {"status": "approved", "by": "reviewer", "at": now(), "revision": 1}
            done["rights"]["status"] = "permitted"
            done["rights"]["evidence"] = ["Synthetic evidence"]
            done["output"] = {"path": "clips/b.mp4", "sha256": "0" * 64, "verified": True}
            done["delivery"] = {"path": "entrega/00-sem-beat/00-sem-beat.mp4", "method": "hardlink"}
            done["state"] = "verified"
            put_in_delivery(tmp, done)
            # A rejected item without a preview must not hold the ladder at "generate previews".
            out = candidate("local", "c", "Rejected")
            set_segment(out, 0, 1)
            out["approval"]["status"] = "rejected"
            out["state"] = "rejected"
            ledger.save_many("fixture", [ledger.add(done), ledger.add(out)])
            payload = self.call("status", "--project", tmp)
            self.assertIn("All done", payload["summary"]["next"])

    def test_a_finished_delivery_is_not_undone_by_an_undecided_candidate(self):
        """Regression: `do` said to inspect a discarded item after the delivery."""
        with tempfile.TemporaryDirectory() as tmp:
            ledger = Ledger(tmp)
            done = candidate("local", "b", "Delivered")
            set_segment(done, 0, 2)
            done["preview"]["gif_path"] = "previews/b.gif"
            done["approval"] = {"status": "approved", "by": "reviewer", "at": now(), "revision": 1}
            done["rights"]["status"] = "permitted"
            done["rights"]["evidence"] = ["Synthetic evidence"]
            done["output"] = {"path": "clips/b.mp4", "sha256": "0" * 64, "verified": True}
            done["delivery"] = {"path": "entrega/00-sem-beat/00-sem-beat.mp4", "method": "hardlink"}
            done["state"] = "verified"
            put_in_delivery(tmp, done)
            # A candidate that the agent left along the way: no preview, no duration, no decision.
            leftover = candidate("youtube", "leftover", "Livestream 24/7")
            leftover["source_url"] = "https://www.youtube.com/watch?v=leftoverXYZ"
            ledger.save_many("fixture", [ledger.add(done), ledger.add(leftover)])
            payload = self.call("status", "--project", tmp)
            self.assertIn("All done", payload["summary"]["next"])
            # The discarded item becomes an aside that names the way out, never the next step.
            self.assertIn("1 candidate was left without a decision", payload["summary"]["next"])
            self.assertIn("reject", payload["summary"]["next"])
            self.assertNotIn("preview", payload["summary"]["next"])

    def test_a_partial_approval_does_not_close_the_flow(self):
        """Approving 2 of 5 and delivering is not "all done": 3 previews are still without a decision."""
        with tempfile.TemporaryDirectory() as tmp:
            ledger = Ledger(tmp)
            items = []
            for index in range(2):
                done = candidate("local", f"ok{index}", f"Delivered {index}")
                set_segment(done, 0, 2)
                done["preview"]["gif_path"] = f"previews/ok{index}.gif"
                done["approval"] = {"status": "approved", "by": "reviewer", "at": now(), "revision": 1}
                done["rights"]["status"] = "permitted"
                done["rights"]["evidence"] = ["Synthetic evidence"]
                done["output"] = {"path": f"clips/ok{index}.mp4", "sha256": "0" * 64, "verified": True}
                done["delivery"] = {"path": f"entrega/00-ok{index}/ok{index}.mp4", "method": "hardlink"}
                done["state"] = "verified"
                items.append(done)
            for index in range(3):
                waiting = candidate("local", f"waiting{index}", f"Waiting {index}")
                set_segment(waiting, 0, 2)
                waiting["preview"]["contact_sheet_path"] = f"previews/waiting{index}.jpg"
                waiting["state"] = "awaiting_approval"
                items.append(waiting)
            ledger.save_many("fixture", [ledger.add(item) for item in items])
            payload = self.call("status", "--project", tmp)
            self.assertNotIn("All done", payload["summary"]["next"])
            self.assertIn("human decision", payload["summary"]["next"])
            self.assertEqual(
                3, next(s["count"] for s in payload["summary"]["stages"] if s["stage"] == "decisions pending")
            )

    def test_a_decision_waiting_on_the_human_outranks_more_previews(self):
        """With a preview on the table, the rung is to decide, not to generate a preview of what is left."""
        with tempfile.TemporaryDirectory() as tmp:
            ledger = Ledger(tmp)
            waiting = candidate("local", "b", "Waiting for a decision")
            set_segment(waiting, 0, 2)
            waiting["preview"]["gif_path"] = "previews/b.gif"
            leftover = candidate("youtube", "noframe", "No preview and no duration")
            leftover["source_url"] = "https://www.youtube.com/watch?v=noframeXYZ1"
            ledger.save_many("fixture", [ledger.add(waiting), ledger.add(leftover)])
            payload = self.call("status", "--project", tmp)
            self.assertIn("human decision", payload["summary"]["next"])
            self.assertNotIn("Generate previews", payload["summary"]["next"])

    def test_status_never_writes_to_the_project(self):
        with tempfile.TemporaryDirectory() as tmp:
            fixture(tmp)
            root = Path(tmp) / "brolls"
            before = snapshot(root)
            self.call("status", "--project", tmp)
            self.call("status", "--project", tmp)
            self.assertEqual(before, snapshot(root))
            self.assertTrue(before, "an empty fixture would prove nothing")

    def test_status_reports_pending_write_without_completing_it(self):
        with tempfile.TemporaryDirectory() as tmp:
            fixture(tmp)
            root = Path(tmp) / "brolls"
            pending = root / ".pending-transaction.json"
            pending.write_text(
                json.dumps({"data": {"schema_version": 1, "items": []}, "events": []}),
                encoding="utf-8",
            )
            before = snapshot(root)
            payload = self.call("status", "--project", tmp)
            self.assertEqual("pending", payload["journal"]["recovered_write"])
            self.assertIn("interrupted write", payload["summary"]["line"])
            self.assertTrue(pending.is_file(), "status completed the pending transaction")
            self.assertEqual(before, snapshot(root))
            self.assertEqual(4, payload["counts"]["candidates"])

    def test_status_on_missing_project_fails_without_creating_anything(self):
        with tempfile.TemporaryDirectory() as tmp:
            absent = Path(tmp) / "missing-project"
            done = subprocess.run(
                [*CLI_ARGV, "status", "--project", str(absent)],
                capture_output=True,
                text=True,
                encoding="utf-8",
                check=False,
            )
            self.assertEqual(1, done.returncode, done.stdout)
            self.assertIn("Project not found", done.stderr)
            self.assertIn("no file was created", done.stderr)
            self.assertEqual([], list(Path(tmp).iterdir()), "status created files")

    def test_status_answers_while_another_command_holds_the_lock(self):

        with tempfile.TemporaryDirectory() as tmp:
            fixture(tmp)
            with project_lock(tmp):
                payload = self.call("status", "--project", tmp)
            self.assertEqual(4, payload["counts"]["candidates"])

    def test_status_degrades_on_corrupt_journal_and_references(self):
        with tempfile.TemporaryDirectory() as tmp:
            fixture(tmp)
            root = Path(tmp) / "brolls"
            (root / "events.jsonl").write_text("{not json}\n", encoding="utf-8")
            (root / "references.json").write_text("[]", encoding="utf-8")
            payload = self.call("status", "--project", tmp)
            self.assertIsNone(payload["journal"]["last"])
            self.assertIn("events.jsonl", payload["journal"]["error"])
            self.assertEqual(0, payload["references"])
            self.assertIn("references.json", payload["references_error"])

    def test_status_warns_when_editorial_rules_changed_the_target_format(self):
        with tempfile.TemporaryDirectory() as tmp:
            fixture(tmp)
            rules = Path(tmp) / "RULES.md"
            source = json.loads(
                (ROOT / "docs" / "RULES.md").read_text(encoding="utf-8").split("```json")[1].split("```")[0]
            )
            source["video_format"] = "reels"
            rules.write_text(
                "# Rules\n\n```json\n" + json.dumps(source) + "\n```\n",
                encoding="utf-8",
            )
            payload = self.call("status", "--project", tmp)
            # The rejected item is only realigned (nothing to invalidate in it): the other three count.
            self.assertEqual(3, payload["format_pending"])
            self.assertIsNone(payload["rules_error"])
            pending = {item["id"]: item["format_pending"] for item in payload["items"]}
            self.assertEqual({"local:a": True, "local:b": True, "local:c": False, "local:d": True}, pending)
            self.assertIn("editorial rules changed", payload["summary"]["next"])

    def test_a_rejected_item_is_not_an_approval_the_format_change_invalidates(self):
        """A format change only realigns the rejected item: `status` does not ask for a decision on it."""
        with tempfile.TemporaryDirectory() as tmp:
            ledger = Ledger(tmp)
            seen = candidate("local", "seen", "Rejected")
            set_segment(seen, 0, 1)
            seen["preview"]["contact_sheet_path"] = "previews/seen.jpg"
            seen["approval"]["status"] = "rejected"
            seen["state"] = "rejected"
            ledger.add(seen)
            ledger.save("fixture", seen)
            self.call("init-rules", "--format", "reels", "--project", tmp)
            payload = self.call("status", "--project", tmp)
            self.assertEqual(0, payload["format_pending"])
            self.assertFalse(payload["items"][0]["format_pending"])
            self.assertNotEqual("format", payload["summary"]["do"]["step"])
            self.assertNotIn("will invalidate", payload["summary"]["next"])

    def test_status_reports_broken_rules_instead_of_failing(self):
        with tempfile.TemporaryDirectory() as tmp:
            fixture(tmp)
            (Path(tmp) / "RULES.md").write_text("no json block", encoding="utf-8")
            payload = self.call("status", "--project", tmp)
            self.assertIn("RULES.md", payload["rules_error"])
            self.assertEqual(0, payload["format_pending"])
            self.assertIsNone(payload["items"][0]["format_pending"])
            self.assertEqual(4, payload["counts"]["candidates"])


class BoardUrlTests(unittest.TestCase):
    """The board URL comes from the real server; `serve --background` uses a free port."""

    def project(self, tmp, *, pid_record=None):
        ledger = Ledger(tmp)
        item = candidate("local", "d", "With a preview")
        set_segment(item, 0, 1)
        item["preview"]["gif_path"] = "previews/d.gif"
        ledger.save_many("fixture", [ledger.add(item)])
        (ledger.root / "review.html").write_text("<html></html>", encoding="utf-8")
        if pid_record is not None:
            (ledger.root / ".serve.pid").write_text(json.dumps(pid_record), encoding="utf-8")
        return ledger

    def do(self, ledger):
        """The same `summary.do` as `status`, with the brief already taken as valid."""

        brief = {"beats": 1, "covered": 1, "missing": [], "conflicts": []}
        return next_action(_flow_state(ledger, None, brief=brief))

    def test_without_a_pid_file_no_port_is_promised(self):
        with tempfile.TemporaryDirectory() as tmp:
            do = self.do(self.project(tmp))
            self.assertEqual("approve", do["step"])
            self.assertIsNone(do["url"])
            self.assertIn("serve --background", do["for_human"])
            self.assertNotIn("127.0.0.1", do["for_human"])

    def test_a_stale_pid_file_does_not_become_a_url(self):
        """A dead PID: `serve.state` answers `running: False` and nothing is promised."""
        with tempfile.TemporaryDirectory() as tmp:
            record = {"pid": 999999999, "port": 57114, "session": "x", "urls": []}
            do = self.do(self.project(tmp, pid_record=record))
            self.assertIsNone(do["url"])
            self.assertNotIn("57114", do["for_human"])

    def test_a_running_server_lends_its_own_port(self):

        with tempfile.TemporaryDirectory() as tmp:
            record = {"pid": 4321, "port": 57219, "session": "s", "urls": []}
            ledger = self.project(tmp, pid_record=record)
            live = {
                "running": True,
                "pid": 4321,
                "port": 57219,
                "urls": [
                    "http://localhost:57219/review.html",
                    "http://127.0.0.1:57219/review.html",
                ],
                "pid_file": str(ledger.root / ".serve.pid"),
            }
            with mock.patch.object(serve, "state", return_value=live):
                do = self.do(ledger)
            self.assertEqual("http://127.0.0.1:57219/review.html", do["url"])
            self.assertIn("http://127.0.0.1:57219/review.html", do["for_human"])
            self.assertNotIn("8767", do["for_human"])

    def test_asking_the_server_never_writes_to_the_project(self):
        with tempfile.TemporaryDirectory() as tmp:
            record = {"pid": 999999999, "port": 57114, "session": "x", "urls": []}
            ledger = self.project(tmp, pid_record=record)
            before = snapshot(ledger.root)
            self.do(ledger)
            self.do(ledger)
            self.assertEqual(before, snapshot(ledger.root))


class ProgressSummaryTests(unittest.TestCase):
    def test_every_flow_command_declares_a_one_line_summary(self):
        for command in (
            "search",
            "resolve",
            "preview",
            "approve",
            "reject",
            "review",
            "import-review",
            "permit",
            "fetch",
            "verify",
            "status",
        ):
            self.assertIn(command, FLOW_SUMMARIES, command)

    def test_summary_is_additive_and_keeps_existing_keys(self):
        result = {"items": [{"id": "a"}], "errors": [], "excluded_by_rules": 2}
        enriched = with_summary("search", result)
        self.assertEqual(result, {k: v for k, v in enriched.items() if k != "summary"})
        self.assertNotIn("summary", result, "the original result must not be mutated")
        self.assertIn("1 recorded", enriched["summary"]["line"])
        self.assertIn("2 left out by the rules", enriched["summary"]["line"])

    def test_summary_lines_describe_verb_object_and_result(self):
        lines = {
            "preview": with_summary(
                "preview",
                {"id": "local:a", "state": "awaiting_approval", "approval": {"status": "pending"}},
            )["summary"]["line"],
            "fetch": with_summary("fetch", {"id": "local:a", "output": {"path": "clips/a.mp4"}})["summary"]["line"],
            "verify": with_summary("verify", {"verified": [], "count": 2})["summary"]["line"],
            "permit": with_summary("permit", {"id": "local:a", "rights": {"status": "permitted"}})["summary"]["line"],
            "import-review": with_summary("import-review", {"imported": 3, "by": "reviewer"})["summary"]["line"],
        }
        self.assertIn("Generated the preview of local:a", lines["preview"])
        self.assertIn("clips/a.mp4", lines["fetch"])
        self.assertIn("2 collected files", lines["verify"])
        self.assertIn("permitted", lines["permit"])
        self.assertIn("3 decisions", lines["import-review"])

    def test_import_review_says_which_shots_were_skipped(self):
        rows = [{"id": "local:a", "reason": "invalid_item"}, {"id": "local:b", "reason": "stale_epoch"}]
        one = with_summary("import-review", {"imported": 2, "by": "reviewer", "skipped": rows[:1]})["summary"]["line"]
        two = with_summary("import-review", {"imported": 1, "by": "reviewer", "skipped": rows})["summary"]["line"]
        self.assertIn("1 shot skipped: local:a.", one)
        self.assertIn("2 shots skipped: local:a, local:b.", two)
        clean = with_summary("import-review", {"imported": 1, "by": "reviewer", "skipped": []})["summary"]["line"]
        self.assertNotIn("skipped", clean)

    def test_unknown_and_already_summarised_results_are_untouched(self):
        self.assertEqual({"a": 1}, with_summary("doctor", {"a": 1}))
        self.assertEqual({"summary": {"line": "x"}}, with_summary("status", {"summary": {"line": "x"}}))

    def test_search_summary_keeps_the_provider_note(self):
        enriched = with_summary(
            "search",
            {"items": [], "errors": [], "note": "The current APIs search for videos."},
        )
        self.assertIn("0 recorded", enriched["summary"]["line"])
        self.assertIn("The current APIs search for videos.", enriched["summary"]["line"])

    def test_reference_only_preview_says_it_generated_static_reference(self):
        line = with_summary(
            "preview",
            {"id": "local:a", "state": "reference_only", "approval": {"status": "pending"}},
        )["summary"]["line"]
        self.assertIn("only the still reference", line)

    def test_singular_and_plural_agree_with_the_counts(self):
        self.assertIn(
            "1 collected file: intact and playable",
            with_summary("verify", {"verified": [], "count": 1})["summary"]["line"],
        )
        self.assertIn(
            "2 collected files: all intact and playable",
            with_summary("verify", {"verified": [], "count": 2})["summary"]["line"],
        )
        line = FLOW_SUMMARIES["status"]({"counts": {"candidates": 1, "previews": 2}})
        self.assertIn("1 candidate found", line)
        self.assertIn("2 previews generated", line)

    def test_approve_and_reject_have_their_own_summary(self):
        self.assertIn(
            "Recorded the human approval of local:a",
            with_summary(
                "approve",
                {"id": "local:a", "state": "approved", "approval": {"by": "reviewer"}},
            )["summary"]["line"],
        )
        rejected = with_summary("reject", {"id": "local:a", "state": "rejected"})["summary"]
        assert isinstance(rejected, dict)
        self.assertIn("Rejected local:a", rejected["line"])


class EverySummaryIsAnObjectWithALine(unittest.TestCase):
    """One read works for every command: `summary.line`."""

    SAMPLES: ClassVar = {
        "search": {"items": [], "errors": [], "excluded_by_rules": 0},
        "resolve": {"id": "local:a", "state": "registered"},
        "preview": {"id": "local:a", "state": "awaiting_approval", "approval": {"status": "pending"}},
        "approve": {"id": "local:a", "state": "approved", "approval": {"by": "reviewer"}},
        "reject": {"id": "local:a", "state": "rejected"},
        "review": {"items": 2, "path": "brolls/review.html"},
        "import-review": {"imported": 1, "by": "reviewer"},
        "permit": {"id": "local:a", "rights": {"status": "permitted"}},
        "fetch": {"id": "local:a", "output": {"path": "clips/a.mp4"}},
        "verify": {"verified": [], "count": 1},
        "status": {"counts": {"candidates": 1}},
    }

    def test_every_flow_command_answers_with_a_dict_carrying_line(self):
        for command in FLOW_SUMMARIES:
            with self.subTest(command=command):
                summary = with_summary(command, dict(self.SAMPLES.get(command, {})))["summary"]
                self.assertIsInstance(summary, dict, f"{command} returned a summary that is not an object")
                self.assertIn("line", summary)
                self.assertTrue(str(summary["line"]).strip())

    def test_a_command_that_already_built_its_own_summary_is_left_alone(self):
        self.assertEqual({"summary": {"line": "x"}}, with_summary("status", {"summary": {"line": "x"}}))


class StepCandidateTests(unittest.TestCase):
    """Each rung names an item of its own stage, never a rejected one that comes first."""

    def project(self, tmp):
        ledger = Ledger(tmp)
        # The decoy: rejected, first in the order of the manifest. It used to come out as the
        # `--candidate` of `permit`, and the CLI refused the command that the ladder handed over.
        decoy = candidate("local", "rejected", "Discarded")
        set_segment(decoy, 0, 1)
        decoy["preview"]["contact_sheet_path"] = "previews/r.jpg"
        decoy["approval"]["status"] = "rejected"
        decoy["state"] = "rejected"

        no_preview = candidate("local", "no-preview", "No frame")
        set_segment(no_preview, 0, 1)
        no_preview["source_url"] = "https://example.test/video"

        pending = candidate("local", "pending", "Waiting for a decision")
        set_segment(pending, 0, 1)
        pending["preview"]["contact_sheet_path"] = "previews/p.jpg"

        approved = candidate("local", "approved", "Approved without permit")
        set_segment(approved, 0, 1)
        approved["preview"]["gif_path"] = "previews/a.gif"
        approved["approval"] = {"status": "approved", "by": "reviewer", "at": now(), "revision": 1}

        permitted = candidate("local", "permitted", "Permitted without a cut")
        set_segment(permitted, 0, 1)
        permitted["preview"]["gif_path"] = "previews/pe.gif"
        permitted["approval"] = {"status": "approved", "by": "reviewer", "at": now(), "revision": 1}
        permitted["rights"]["status"] = "permitted"

        collected = candidate("local", "collected", "Collected without verify")
        set_segment(collected, 0, 1)
        collected["preview"]["gif_path"] = "previews/co.gif"
        collected["approval"] = {"status": "approved", "by": "reviewer", "at": now(), "revision": 1}
        collected["rights"]["status"] = "permitted"
        collected["output"] = {"path": "clips/co.mp4", "sha256": "0" * 64, "verified": False}

        order = (decoy, no_preview, pending, approved, permitted, collected)
        ledger.save_many("fixture", [ledger.add(item) for item in order])
        return ledger

    def test_each_rung_names_an_item_of_its_own_stage(self):

        with tempfile.TemporaryDirectory() as tmp:
            chosen = _step_candidates(self.project(tmp).data["items"])
        self.assertEqual(
            {
                "inspect": "local:no-preview",
                "preview": "local:no-preview",
                "approve": "local:pending",
                "permit": "local:approved",
                "fetch": "local:permitted",
                "verify": "local:collected",
            },
            chosen,
        )

    def test_no_rung_ever_names_the_rejected_decoy(self):

        with tempfile.TemporaryDirectory() as tmp:
            chosen = _step_candidates(self.project(tmp).data["items"])
        for step, ident in chosen.items():
            with self.subTest(step=step):
                self.assertNotEqual("local:rejected", ident)

    def test_the_permit_rung_command_carries_the_approved_item(self):
        """The real bug: `permit --candidate <rejected>` came out ready in `status.do`."""

        brief = {"beats": 1, "covered": 1, "missing": [], "conflicts": []}
        with tempfile.TemporaryDirectory() as tmp:
            ledger = self.project(tmp)
            # Discards what was open so that the ladder reaches the permit rung;
            # both become rejected and now compete with the decoy for the front of the order.
            for item in ledger.data["items"]:
                if item["id"] in ("local:pending", "local:no-preview"):
                    item["approval"]["status"] = "rejected"
                    item["state"] = "rejected"
            ledger.save_many("decide", ledger.data["items"])
            action = next_action(_flow_state(ledger, None, brief=brief))
        self.assertEqual("permit", action["step"])
        self.assertIn("--candidate local:approved", action["command"])
        self.assertNotIn("local:rejected", action["command"])

    def test_the_approve_rung_command_approves_instead_of_starting_a_server(self):
        """The rung and the command have to name the same action."""

        brief = {"beats": 1, "covered": 1, "missing": [], "conflicts": []}
        with tempfile.TemporaryDirectory() as tmp:
            ledger = self.project(tmp)
            (ledger.root / "review.html").write_text("<html></html>", encoding="utf-8")
            action = next_action(_flow_state(ledger, None, brief=brief))
        self.assertEqual("approve", action["step"])
        self.assertIn(" approve --project", action["command"])
        self.assertIn("--candidate local:pending", action["command"])
        self.assertNotIn(" serve ", action["command"])
        # The way to the board is still offered, but in the sentence and in the url, not in the command.
        self.assertIn("Storyboard", action["for_human"])


class SummaryNextFollowsDo(unittest.TestCase):
    """`summary.next` and `summary.do` are the same rung: the person never hears two steps."""

    # What the text of `next` names in each rung; outside `done`, never "All done".
    PHRASES: ClassVar = {
        **LADDER_PHRASES,
        "inspect": "inspect",
        "init-brief": "BRIEF.md",
        "brief-invalid": "BRIEF.md",
        "format": "editorial rules",
        "brief-search": "opening",
    }

    def test_summary_next_and_do_name_the_same_step(self):
        with tempfile.TemporaryDirectory() as tmp:
            data = json.loads(json.dumps(VALID))
            data["defaults"]["allowed_sources"] = ["youtube"]
            write_brief(tmp, data)
            store_at(Path(tmp), [fetched("a0", "Opening clip", "opening")])
            delivery.build_delivery(tmp)
            summary = run_cli(self, "status", "--project", tmp)["summary"]
        self.assertEqual("brief-search", summary["do"]["step"])
        self.assertNotIn("All done", summary["next"])
        self.assertIn("crowd-reaction", summary["next"])

    def test_every_ladder_rung_reads_the_same_in_next(self):
        for step, state in LADDER_STATES.items():
            with self.subTest(step=step):
                do = next_action(state)
                self.assertEqual(step, do["step"])
                text = summary_next(do, state)
                self.assertIn(self.PHRASES[step].lower(), text.lower(), (step, text))
                if step != "done":
                    self.assertNotIn("All done", text)


if __name__ == "__main__":
    unittest.main()
