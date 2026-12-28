"""CLI of `roteiro` and of the component routes, end to end (subprocess)."""

import contextlib
import io
import json
import os
import re
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

# The skill's personal folder goes to a temp dir: no test touches ~/.getbrolls.
import _isolation  # noqa: F401  (import effect: sets GB_HOME)  # pylint: disable=unused-import
from _cli import run_cli
from _paths import (  # noqa: F401  (import effect: puts scripts/ on sys.path)  # pylint: disable=unused-import
    ROOT,
    suggested_argv,
)
from test_logging_trail import DEBUG_ENV, _events, _log_path

from getbrolls import layout, models, roteiro, roteiro_commands, roteiro_review
from getbrolls.cli import build_parser
from getbrolls.guidance import command_for
from getbrolls.ledger import Ledger
from getbrolls.runtime import READ_ONLY_ACTIONS

BRIEF = {
    "version": 1,
    "video": {"title": "T", "objective": "O", "audience": None,
              "delivery": {"format": "reels", "duration_s": 45, "platform": None}},
    "rights": {"posture": "per_item_evidence", "stock_allowed": False, "notes": None},
    "defaults": {"allowed_sources": ["youtube"], "intent": "literal", "duration_hint_s": 4, "stock": False},
    "beats": [],
}  # fmt: skip
AUDIT_TRAIL = "brolls/diagnostics.jsonl"
MISSING = "has no ROTEIRO.md"
REVIEW = ("--by", "reviewer", "--statement", "approved, go ahead")


def tree(root):
    return {p.relative_to(root).as_posix(): (p.read_bytes() if p.is_file() else None) for p in sorted(root.rglob("*"))}


class CliCase(unittest.TestCase):
    def setUp(self):
        self.project = Path(tempfile.mkdtemp(prefix="gb-rcli-"))
        self.addCleanup(shutil.rmtree, self.project, ignore_errors=True)

    def cli(self, *args, expect=0, env=None):
        return run_cli(*args, project=self.project, expect=expect, env=env)

    def fill_skeleton(self, path=None):
        path = path or self.project / "ROTEIRO.md"
        text = path.read_text(encoding="utf-8")
        # Two of the lines stay in Portuguese, one of them with accents: test_logging_analysis_roteiro.py quotes them.
        for old, new in (
            ("{hook: the line that holds people in the first 3 seconds}", "Você não precisa editar 4 horas."),
            ("{what the person sees while you talk}", "full timeline"),
            ("{the pain, in one sentence}", "Everyone gets stuck."),
            ("{screen or b-roll}", "app screen"),
            ("{what proves that it works}", "It finds and cuts."),
            ("{what the person does now}", "Comment BROLL."),
        ):
            text = text.replace(old, new)
        # `newline="\n"`: on Windows text mode would write CRLF, and review/sync keep the CRLF of the person.
        path.write_text(text, encoding="utf-8", newline="\n")

    def review(self, expect=0):
        """`review` with `--expect` set to the hash that `check` shows, as the skill does after it shows the script."""
        sha = self.cli("roteiro", "--action", "check")["review"]["sha256"]
        return self.cli("roteiro", "--action", "review", *REVIEW, "--expect", sha, expect=expect)

    def write_brief(self):
        (self.project / "BRIEF.md").write_text(
            "# Brief\n\n```json\n" + json.dumps(BRIEF, indent=2) + "\n```\n", encoding="utf-8", newline="\n"
        )

    def reviewed(self):
        """A project with RULES.md in reels, a filled and reviewed script, and BRIEF.md without beats."""
        self.cli("init-rules", "--format", "reels")
        self.cli("roteiro", "--action", "new", "--genero", "reels", "--tema", "AI")
        self.fill_skeleton()
        self.write_brief()
        self.review()

    def ready(self):
        """A reviewed and synced project."""
        self.reviewed()
        return self.cli("roteiro", "--action", "sync")

    def edit(self, old, new):
        path = self.project / "ROTEIRO.md"
        text = path.read_text(encoding="utf-8")
        self.assertIn(old, text)
        path.write_text(text.replace(old, new), encoding="utf-8", newline="\n")

    def approved(self, shot, source_id="abc"):
        ledger = Ledger(self.project)
        c = models.candidate("youtube", source_id, "t", f"https://www.youtube.com/watch?v={source_id}")
        c["shot"] = shot
        models.set_segment(c, 0, 4)
        models.approve(c, "reviewer", "chat", "I approve")
        ledger.add(c)
        ledger.save("test", c)
        return c["id"]


class RoteiroCliTests(CliCase):
    def test_new_check_review_plan_sync_flow(self):
        created = self.cli("roteiro", "--action", "new", "--genero", "reels", "--tema", "AI")
        for folder in (
            "aroll",
            "assets/marca",
            "assets/lettering",
            "assets/sfx",
            "assets/musica",
            "assets/imagem",
            "assets/composicao",
            "assets/outros",
        ):
            self.assertTrue((self.project / folder).is_dir(), folder)
        self.assertEqual(["aroll", *(f"assets/{n}" for n in layout.ASSET_FOLDERS)], created["folders"])
        self.assertIsNone(created["backup"])
        refused = self.cli("roteiro", "--action", "new", "--genero", "reels", "--tema", "AI", expect=1)
        self.assertIn("--force", refused["error"])
        (self.project / "ROTEIRO.md").write_text(
            (self.project / "ROTEIRO.md").read_text(encoding="utf-8") + "\n", encoding="utf-8"
        )
        forced = self.cli("roteiro", "--action", "new", "--genero", "reels", "--tema", "AI", "--force")
        self.assertTrue(Path(forced["backup"]).read_text(encoding="utf-8").endswith("\n\n"))

        # Without RULES.md, `new` creates one in the format of the script: check does not get stuck on "native".
        self.assertIn('"video_format": "reels"', (self.project / "RULES.md").read_text(encoding="utf-8"))
        skeleton = self.cli("roteiro", "--action", "check")
        self.assertIn("looks like starter text", " ".join(skeleton["warnings"]))
        self.fill_skeleton()
        checked = self.cli("roteiro", "--action", "check")
        self.assertEqual(len(checked["scenes"]), 4)
        self.assertFalse(checked["review"]["reviewed"])
        self.assertNotIn("starter text", " ".join(checked["warnings"]))

        self.assertIn("human review", self.cli("roteiro", "--action", "sync", expect=1)["error"])
        self.cli("roteiro", "--action", "review", "--by", "reviewer", expect=1)
        self.review()
        self.assertIn("status: revisado", (self.project / "ROTEIRO.md").read_text(encoding="utf-8"))
        self.assertIn("/get-brolls:get-brolls-brief", self.cli("roteiro", "--action", "sync", expect=1)["error"])

        self.write_brief()
        planned = self.cli("roteiro", "--action", "plan")
        self.assertEqual((planned["written"], planned["new"]), ([], ["c02", "c03-a"]))
        synced = self.cli("roteiro", "--action", "sync")
        self.assertEqual(synced["new"], ["c02", "c03-a"])
        self.assertIn("Synced", synced["summary"]["line"])
        validated = self.cli("brief", "--validate")
        self.assertEqual(validated["beats"], 2)

    def test_check_and_plan_are_read_only_on_a_synced_project(self):
        self.ready()
        for action in ("check", "plan"):
            with self.subTest(action=action):
                before = tree(self.project)
                before.pop(AUDIT_TRAIL, None)
                self.cli("roteiro", "--action", action)
                after = tree(self.project)
                self.assertIn(AUDIT_TRAIL, after)  # only the audit trail grows, as in `status`
                after.pop(AUDIT_TRAIL)
                self.assertEqual(before, after)

    def test_assets_are_read_only_on_a_synced_project(self):
        self.ready()
        (self.project / "assets/sfx/whoosh.wav").write_text("x", encoding="utf-8")
        for argv in (
            ("assets", "--action", "list"),
            ("assets", "--action", "where", "--kind", "sfx", "--name", "whoosh"),
        ):
            with self.subTest(argv=argv):
                before = tree(self.project)
                before.pop(AUDIT_TRAIL, None)
                self.cli(*argv)
                after = tree(self.project)
                after.pop(AUDIT_TRAIL, None)
                self.assertEqual(before, after)

    def test_read_only_actions_refuse_a_pending_transaction(self):
        self.ready()
        (self.project / "brolls" / ".pending-transaction.json").write_text("{}", encoding="utf-8")
        for action in ("check", "plan"):
            with self.subTest(action=action):
                self.assertIn("interrupted write", self.cli("roteiro", "--action", action, expect=1)["error"])

    def test_unknown_plugin_prefix_is_refused_end_to_end(self):
        self.ready()
        path = self.project / "ROTEIRO.md"
        path.write_text(
            path.read_text(encoding="utf-8").replace("[A-ROLL]", "[A-ROLL]\n[hf:zoom-in]", 1), encoding="utf-8"
        )
        self.assertIn("is not enabled", self.cli("roteiro", "--action", "check", expect=1)["error"])

    def test_assets_list_and_where(self):
        (self.project / "assets/sfx").mkdir(parents=True)
        (self.project / "assets/sfx/whoosh.wav").write_text("x", encoding="utf-8")
        listed = self.cli("assets", "--action", "list")
        self.assertEqual([r["name"] for r in listed["assets"]], ["whoosh"])
        where = self.cli("assets", "--action", "where", "--kind", "sfx", "--name", "whoosh")
        self.assertEqual(where["status"], "found")
        self.cli("assets", "--action", "where", "--kind", "sfx", "--name", "../x", expect=1)
        self.assertFalse((self.project / "brolls").exists())


class FrontmatterCliTests(CliCase):
    OBSIDIAN = (
        "created: 2026-09-26\nupdated: 2026-09-26\ntags:\n  - get-brolls\n  - reels\n"
        "aliases:\n  - AI script\ncssclasses:\n  - wide\n"
    )

    def with_head(self, extra):
        self.cli("init-rules", "--format", "reels")
        self.cli("roteiro", "--action", "new", "--genero", "reels", "--tema", "AI")
        self.fill_skeleton()
        self.edit("type: roteiro\n", "type: roteiro\n" + extra)

    def test_a_full_obsidian_frontmatter_passes_check(self):
        self.with_head(self.OBSIDIAN + "cliente: acme-corp\nestilo: ramp-and-whip\n")
        checked = self.cli("roteiro", "--action", "check")
        self.assertEqual(4, len(checked["scenes"]))
        self.assertEqual(("acme-corp", "ramp-and-whip"), (checked["meta"]["cliente"], checked["meta"]["estilo"]))
        self.assertFalse({"tags", "aliases", "created", "updated", "cssclasses"} & set(checked["meta"]))

    def test_a_client_that_is_not_a_slug_is_a_clear_error(self):
        self.with_head("cliente: Acme Corp\n")
        error = self.cli("roteiro", "--action", "check", expect=1)["error"]
        self.assertIn('"cliente" must be a slug', error)
        self.assertIn("acme-corp", error)


class GuidanceCommandTests(CliCase):
    def test_status_sync_command_parses_and_runs(self):
        self.reviewed()
        do = self.cli("status")["summary"]["do"]
        self.assertEqual(do["step"], "roteiro-sync")
        argv = suggested_argv(do["command"])
        parsed = build_parser().parse_args(argv)
        self.assertEqual((parsed.command, parsed.action), ("roteiro", "sync"))
        synced = run_cli(*argv)
        self.assertEqual(synced["new"], ["c02", "c03-a"])
        self.assertEqual(self.cli("brief", "--validate")["beats"], 2)

    def test_command_for_roteiro_sync_parses(self):
        command = command_for("roteiro-sync", "/tmp/x y")
        assert command is not None
        parsed = build_parser().parse_args(suggested_argv(command))
        self.assertEqual((parsed.command, parsed.action, parsed.project), ("roteiro", "sync", "/tmp/x y"))


class NewForceBackupTests(CliCase):
    def new(self, *extra, expect=0):
        return self.cli("roteiro", "--action", "new", "--genero", "reels", "--tema", "AI", *extra, expect=expect)

    def test_force_never_overwrites_a_backup_nor_the_sync_backup(self):
        self.new()
        path = self.project / "ROTEIRO.md"
        sync_bak = self.project / "ROTEIRO.md.sync.bak"
        sync_bak.write_text("from the sync", encoding="utf-8")
        contents = []
        for round_ in range(3):
            path.write_text(f"version {round_}\n", encoding="utf-8")
            contents.append(f"version {round_}\n")
            forced = self.new("--force")
            self.assertIsNotNone(forced["backup"])
        self.assertEqual((self.project / "ROTEIRO.md.bak").read_text(encoding="utf-8"), "version 0\n")
        backups = sorted(self.project.glob("ROTEIRO.md.*.bak"))
        stamped = [p for p in backups if p.name != "ROTEIRO.md.sync.bak"]
        self.assertEqual(len(stamped), 2, [p.name for p in backups])
        for p in stamped:
            self.assertRegex(p.name, r"^ROTEIRO\.md\.\d{8}-\d{6}(-\d+)?\.bak$")
        saved = sorted(p.read_text(encoding="utf-8") for p in [self.project / "ROTEIRO.md.bak", *stamped])
        self.assertEqual(saved, contents)
        self.assertEqual(sync_bak.read_text(encoding="utf-8"), "from the sync")

    def test_force_writes_through_a_roteiro_link(self):
        notes = self.project / "notes"
        notes.mkdir()
        real = notes / "script.md"
        real.write_text("old\n", encoding="utf-8")
        (self.project / "ROTEIRO.md").symlink_to(real)
        forced = self.new("--force")
        self.assertTrue((self.project / "ROTEIRO.md").is_symlink())
        self.assertIn("type: roteiro", real.read_text(encoding="utf-8"))
        self.assertEqual(Path(forced["backup"]).read_text(encoding="utf-8"), "old\n")


class ReviewWriteTests(CliCase):
    def base(self):
        self.cli("init-rules", "--format", "reels")
        self.cli("roteiro", "--action", "new", "--genero", "reels", "--tema", "AI")
        self.fill_skeleton()
        self.write_brief()

    def test_review_keeps_bom_and_crlf_and_sync_accepts_it(self):
        self.base()
        path = self.project / "ROTEIRO.md"
        path.write_bytes(b"\xef\xbb\xbf" + path.read_text(encoding="utf-8").replace("\n", "\r\n").encode("utf-8"))
        self.review()
        raw = path.read_bytes()
        self.assertTrue(raw.startswith(b"\xef\xbb\xbf"))
        self.assertNotRegex(raw, rb"(?<!\r)\n")
        self.assertIn(b"status: revisado", raw)
        self.assertTrue(self.cli("roteiro", "--action", "check")["review"]["reviewed"])
        self.assertIn("Synced", self.cli("roteiro", "--action", "sync")["summary"]["line"])

    def test_review_writes_through_a_roteiro_link(self):
        self.base()
        notes = self.project / "notes"
        notes.mkdir()
        real = notes / "script.md"
        shutil.move(self.project / "ROTEIRO.md", real)
        (self.project / "ROTEIRO.md").symlink_to(real)
        self.review()
        self.assertTrue((self.project / "ROTEIRO.md").is_symlink())
        self.assertIn("status: revisado", real.read_text(encoding="utf-8"))


class ReviewExpectTests(CliCase):
    CHANGED = "The script changed after the version that was reviewed. Show it again and review it."

    def setUp(self):
        super().setUp()
        self.cli("init-rules", "--format", "reels")
        self.cli("roteiro", "--action", "new", "--genero", "reels", "--tema", "AI")
        self.fill_skeleton()
        self.write_brief()
        self.path = self.project / "ROTEIRO.md"

    def reviews(self):
        return self.project / "brolls" / "roteiro-reviews.jsonl"

    def test_review_requires_the_hash_that_check_and_plan_show(self):
        refused = self.cli("roteiro", "--action", "review", *REVIEW, expect=1)
        self.assertIn("--expect", refused["error"])
        self.assertIn("review.sha256", refused["error"])
        checked = self.cli("roteiro", "--action", "check")["review"]["sha256"]
        planned = self.cli("roteiro", "--action", "plan")["review"]["sha256"]
        self.assertEqual(checked, planned)
        self.assertRegex(checked, r"^[0-9a-f]{64}$")
        entry = self.cli("roteiro", "--action", "review", *REVIEW, "--expect", checked.upper())["review"]
        self.assertEqual(entry["sha256"], checked)
        self.assertTrue(self.cli("roteiro", "--action", "plan")["review"]["reviewed"])

    def test_review_of_another_version_is_refused_without_writing(self):
        sha = self.cli("roteiro", "--action", "check")["review"]["sha256"]
        self.edit("Everyone gets stuck.", "Everyone gives up.")
        before = self.path.read_bytes()
        refused = self.cli("roteiro", "--action", "review", *REVIEW, "--expect", sha, expect=1)
        self.assertIn(self.CHANGED, refused["error"])
        self.assertEqual(before, self.path.read_bytes())
        self.assertFalse(self.reviews().exists())

    def test_edit_during_the_review_is_refused_without_writing(self):
        sha = self.cli("roteiro", "--action", "check")["review"]["sha256"]
        edited = self.path.read_text(encoding="utf-8").replace("Everyone gets stuck.", "Everyone gives up.")
        real_set_status = roteiro_review.set_status

        def autosave_in_the_middle(text, status):
            self.path.write_text(edited, encoding="utf-8")  # Obsidian saves between the read and the write
            return real_set_status(text, status)

        args = build_parser().parse_args(
            ["roteiro", "--action", "review", *REVIEW, "--expect", sha, "--project", str(self.project)]
        )
        with (
            mock.patch.object(roteiro_review, "set_status", autosave_in_the_middle),
            self.assertRaises(ValueError) as ctx,
        ):
            roteiro_commands.run(args)
        self.assertIn(self.CHANGED, str(ctx.exception))
        self.assertEqual(edited, self.path.read_text(encoding="utf-8"))
        self.assertFalse(self.reviews().exists())


class TargetGateSummaryTests(CliCase):
    def test_plan_lists_and_confirmed_sync_echoes_invalidated_approvals(self):
        self.ready()
        candidate = self.approved("c02")
        self.edit("[BROLL: full timeline]", "[BROLL: editing desk]")
        self.review()
        planned = self.cli("roteiro", "--action", "plan")
        self.assertEqual(planned["affected_approvals"], [{"candidate": candidate, "beat": "c02"}])
        self.assertIn(candidate, planned["summary"]["line"])
        refused = self.cli("roteiro", "--action", "sync", expect=1)
        self.assertIn("--confirm-target-change", refused["error"])
        synced = self.cli("roteiro", "--action", "sync", "--confirm-target-change")
        self.assertEqual(synced["invalidated"], [candidate])
        self.assertIn(candidate, synced["summary"]["line"])
        self.assertIn("pending", synced["summary"]["line"])

    def test_refused_plan_says_refused_and_never_zero_beats(self):
        self.ready()
        self.approved("c03-a", source_id="proof")
        self.edit("## Proof <!-- c03 -->\n[SPLIT: app screen | A-ROLL]", "## Proof\n[SPLIT: new screen | A-ROLL]")
        planned = self.cli("roteiro", "--action", "plan")
        self.assertIsNone(planned["beats"])
        self.assertIsNone(planned["total_s"])
        line = planned["summary"]["line"]
        self.assertTrue(line.startswith("Plan refused: "), line)
        self.assertIn("c03", line)
        self.assertNotIn("0 new beat", line)


class BrokenRoteiroPathTests(CliCase):
    """ROTEIRO.md that exists but is not a file: never "create it with new" (that would lead to new --force)."""

    ACTIONS = (
        ("check",),
        ("plan",),
        ("review", *REVIEW, "--expect", "0" * 64),
        ("sync",),
        ("new", "--genero", "reels", "--tema", "AI"),
        ("new", "--genero", "reels", "--tema", "AI", "--force"),
    )

    def setUp(self):
        super().setUp()
        self.cli("init-rules", "--format", "reels")
        self.write_brief()

    def assert_refused(self, expected):
        for action in self.ACTIONS:
            with self.subTest(action=action):
                before = self.content()
                error = self.cli("roteiro", "--action", *action, expect=1)["error"]
                self.assertNotIn(MISSING, error)
                self.assertNotIn("Create it with", error)
                self.assertIn("ROTEIRO.md", error)
                self.assertIn(expected, error)
                self.assertEqual(before, self.content())

    def content(self):
        """The tree outside brolls/ (the lock, logs and audit trail of the commands that write live there)."""
        return {name: data for name, data in tree(self.project).items() if not name.startswith("brolls")}

    def test_dangling_link(self):
        (self.project / "ROTEIRO.md").symlink_to(self.project / "gone.md")
        self.assert_refused("broken link")
        self.assertIn("gone.md", self.cli("roteiro", "--action", "check", expect=1)["error"])
        self.assertTrue((self.project / "ROTEIRO.md").is_symlink())

    def test_looping_link(self):
        (self.project / "ROTEIRO.md").symlink_to(self.project / "ROTEIRO.md")
        self.assert_refused("broken link")

    def test_directory(self):
        (self.project / "ROTEIRO.md").mkdir()
        self.assert_refused("is a folder")


@unittest.skipIf(os.name == "nt" or (hasattr(os, "geteuid") and os.geteuid() == 0), "needs POSIX permissions")
class WriteErrorTests(CliCase):
    def lock_project_root(self):
        self.project.chmod(0o555)  # read-only root on purpose; the cleanup makes it writable again
        self.addCleanup(self.project.chmod, 0o755)

    def assert_clean(self, error):
        self.assertEqual(error["error_code"], "IO_ERROR")
        self.assertIn("(permission denied)", error["error"])
        self.assertNotIn("Errno", error["error"])
        self.assertNotIn("Traceback", error["error"])

    def test_review_new_and_sync_render_permission_errors_in_plain_words(self):
        self.cli("init-rules", "--format", "reels")
        self.cli("roteiro", "--action", "new", "--genero", "reels", "--tema", "AI")
        self.fill_skeleton()
        self.write_brief()
        sha = self.cli("roteiro", "--action", "check")["review"]["sha256"]  # creates brolls/ before the root is locked
        (self.project / "brolls").mkdir(exist_ok=True)
        self.lock_project_root()
        self.assert_clean(self.cli("roteiro", "--action", "review", *REVIEW, "--expect", sha, expect=1))
        # A review that did not write ROTEIRO.md records nothing; the sync below needs a valid review.
        self.assertFalse((self.project / "brolls" / "roteiro-reviews.jsonl").exists())
        doc = roteiro.parse(roteiro.load_text(self.project))
        roteiro_review.record_review(self.project, doc, "reviewer", "chat", "approved, go ahead")
        self.assert_clean(
            self.cli("roteiro", "--action", "new", "--genero", "reels", "--tema", "AI", "--force", expect=1)
        )
        self.assert_clean(self.cli("roteiro", "--action", "sync", expect=1))


class RoteiroLoggingTests(CliCase):
    """`roteiro_review` and `roteiro_sync` in `getbrolls.log`: base fields, without a path or text of the script."""

    def test_review_and_sync_log_the_right_fields(self):
        self.cli("init-rules", "--format", "reels")
        self.cli("roteiro", "--action", "new", "--genero", "reels", "--tema", "AI")
        self.fill_skeleton()
        self.write_brief()
        sha = self.cli("roteiro", "--action", "check")["review"]["sha256"]
        self.cli("roteiro", "--action", "review", *REVIEW, "--expect", sha, env=DEBUG_ENV)
        synced = self.cli("roteiro", "--action", "sync", env=DEBUG_ENV)

        text = _log_path(self.project).read_text(encoding="utf-8")
        review_event = _events(text, "roteiro_review")[-1]
        self.assertEqual(sha, review_event["sha256"])
        self.assertEqual("chat", review_event["channel"])
        self.assertIsNone(review_event["projeto_id"])  # a project without a plugin or board never got an id

        sync_event = _events(text, "roteiro_sync")[-1]
        self.assertIsNone(sync_event["projeto_id"])
        self.assertEqual(str(len(synced["new"])), sync_event["beats_criados"])
        changed = len(set(synced["target_changed"]) | set(synced["speech_changed"]))
        self.assertEqual(str(changed), sync_event["beats_alterados"])
        self.assertEqual(str(len(synced["retired"])), sync_event["beats_aposentados"])

        self.assertNotIn(str(self.project), text)
        self.assertNotIn(REVIEW[3], text)  # the review statement never leaks
        self.assertNotIn("Você não precisa editar 4 horas", text)  # nor does the line of the script


class SkeletonGateTests(CliCase):
    def setUp(self):
        super().setUp()
        self.cli("init-rules", "--format", "reels")
        self.cli("roteiro", "--action", "new", "--genero", "reels", "--tema", "AI")
        self.write_brief()

    def test_check_warns_with_a_distinct_code_and_lists_the_scenes(self):
        checked = self.cli("roteiro", "--action", "check")
        coded = [w for w in checked["warnings"] if w.startswith("ROTEIRO_ESQUELETO")]
        self.assertEqual(1, len(coded))
        self.assertEqual(4, len(checked["skeleton_scenes"]))
        self.fill_skeleton()
        clean = self.cli("roteiro", "--action", "check")
        self.assertEqual([], clean["skeleton_scenes"])
        self.assertFalse([w for w in clean["warnings"] if w.startswith("ROTEIRO_ESQUELETO")])

    def test_review_and_sync_refuse_the_skeleton_and_name_the_scenes(self):
        sha = self.cli("roteiro", "--action", "check")["review"]["sha256"]
        before = (self.project / "ROTEIRO.md").read_bytes()
        refused = self.cli("roteiro", "--action", "review", *REVIEW, "--expect", sha, expect=1)
        self.assertIn("starter text", refused["error"])
        self.assertIn("what the person sees while you talk", refused["error"])
        self.assertIn("real content", refused["error"])
        synced = self.cli("roteiro", "--action", "sync", expect=1)
        self.assertIn("starter text", synced["error"])
        # The three answers name the same lines, the ones where the text is.
        warned = re.findall(r"line (\d+): \{", " ".join(self.cli("roteiro", "--action", "check")["warnings"]))
        self.assertTrue(warned)
        for answer in (refused, synced):
            self.assertEqual(warned, re.findall(r"line (\d+) \(\{", answer["error"]))
        self.assertEqual(before, (self.project / "ROTEIRO.md").read_bytes())
        self.assertFalse((self.project / "brolls" / "roteiro-reviews.jsonl").exists())

    def test_one_leftover_placeholder_still_blocks(self):
        self.fill_skeleton()
        self.edit("full timeline", "{what the person sees while you talk}")
        self.assertIn("starter text", self.cli("roteiro", "--action", "sync", expect=1)["error"])
        self.edit("{what the person sees while you talk}", "full timeline")
        self.review()
        self.assertEqual([], self.cli("roteiro", "--action", "sync")["problems"])


class ParserTests(unittest.TestCase):
    def test_read_only_actions_are_registered(self):
        for pair in (("roteiro", "check"), ("roteiro", "plan"), ("assets", "list"), ("assets", "where")):
            self.assertIn(pair, READ_ONLY_ACTIONS)
        for pair in (("roteiro", "sync"), ("roteiro", "new"), ("roteiro", "review")):
            self.assertNotIn(pair, READ_ONLY_ACTIONS)

    def test_roteiro_and_assets_do_not_take_the_format_flag(self):
        parser = build_parser()
        for argv in (
            ["roteiro", "--project", "/tmp/x", "--action", "check", "--confirm-format-change"],
            ["assets", "--project", "/tmp/x", "--action", "list", "--confirm-format-change"],
        ):
            with self.subTest(argv=argv), self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
                parser.parse_args(argv)
        parsed = parser.parse_args(["roteiro", "--project", "/tmp/x", "--action", "sync", "--confirm-target-change"])
        self.assertTrue(parsed.confirm_target_change)


if __name__ == "__main__":
    unittest.main()
