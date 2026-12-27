"""A project made by version 2.6.5, in Portuguese, still opens, reviews, delivers and verifies.

`fixtures/project_2_6_5/` was written by the 2.6.5 code (its README.md lists the commands). Every test copies it to a
temporary folder and runs the current commands there. Only data is compared: states, ids, hashes, files. The text of
the messages is free to change, so no test reads it.

Layout 0, the project with no `project.json`, has its own recording in `test_golden_v25.py`.
"""

import hashlib
import json
import os
import re
import shutil
import socket
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import _isolation  # noqa: F401  (import effect: sets GB_HOME)  # pylint: disable=unused-import
from _cli import run_cli
from _media import skip_unless_ffmpeg
from _paths import ROOT
from _portable import unlink_frozen

from getbrolls import __version__, cli, models, review
from getbrolls.ledger import Ledger

FIXTURE = ROOT / "tests" / "fixtures" / "project_2_6_5"
PLACEHOLDER = "<PROJECT>"  # stands for the project folder in the stored `local_path` fields

DELIVERED = "local:bbdecd2f2fecf3f0:shot:c02"
READY = "local:c8c06451953218d1:shot:abertura"  # approved and permitted, never collected
REJECTED = "local:18a686f55b360d9b:shot:c02"
CHANGES = "local:1c1b377f3812a279:shot:c03-a"
DIRECT_LINK = "direct_stream:aed936d9896cd22e:shot:encerramento"
SEARCHED = "youtube:gbFixture01:shot:passo-a-passo"
IDS = {DELIVERED, READY, REJECTED, CHANGES, DIRECT_LINK, SEARCHED}
APPROVED = {DELIVERED, READY, DIRECT_LINK, SEARCHED}

DELIVERED_FOLDER = "01-c02-capsulas-de-cafe-usadas-numa-pia"
READY_FOLDER = "03-abertura-xicara-fumegando-na-mesa"
BEATS = ["c02", "c03-a", "abertura", "passo-a-passo", "encerramento"]

REFUSED = 1  # exit code of a command that refuses the data it was given
A_DAY = 1_000_000_000  # any fixed instant, for the file times that git does not keep
OLD_DATE = "2001-02-03"
RUNTIME_FILES = {".command.lock", ".getbrolls.log.lock", "diagnostics.jsonl", "getbrolls.log"}
PAGE_DATA = re.compile(r"window\.GETBROLLS_REVIEW=(\{.*?\});</script>", re.DOTALL)
DRAFTS_KEY = re.compile(r"getbrolls-v\d+:")  # where the browser keeps the decisions not saved yet
BRIEF_BLOCK = re.compile(r"```json\n(.*?)\n```", re.DOTALL)

EXPORTER = """
from getbrolls.sdk import ExportResult


def export(plan, options):
    return ExportResult(files={"EXPORT.md": "# Export\\n"})


def register(api):
    api.exporter("frozen_plan", export, "Keeps the plan of the project")
"""


def sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def contents(folder):
    """{relative path: bytes} of every file, without the locks and the logs that any command writes."""
    return {
        path.relative_to(folder).as_posix(): path.read_bytes()
        for path in sorted(folder.rglob("*"))
        if path.is_file() and path.name not in RUNTIME_FILES
    }


def page_data(project):
    """What the Storyboard page of `project` hands to its script."""
    [found] = PAGE_DATA.findall((project / "brolls" / "review.html").read_text(encoding="utf-8"))
    return json.loads(found)


def page_items(project):
    """(project id, {candidate id: record}) of the Storyboard page of `project`."""
    data = page_data(project)
    return data["project"], {item["id"]: item for item in data["items"]}


def drafts_keys(project):
    """The browser storage names that the Storyboard page of `project` uses."""
    return set(DRAFTS_KEY.findall((project / "brolls" / "review.html").read_text(encoding="utf-8")))


def copy_project(target):
    """The frozen project as it was on disk in 2.6.5.

    Git keeps neither the project folder inside the manifest, nor the file times that say which decision file is the
    newest, nor the hard link between a clip and its delivered copy. The three come back here."""
    shutil.copytree(FIXTURE / "project", target)
    brolls = target / "brolls"
    folder = json.dumps(str(target), ensure_ascii=False)[1:-1]
    for path in (brolls / "manifest.json", *(brolls / "candidates").glob("*.json")):
        path.write_text(path.read_text(encoding="utf-8").replace(PLACEHOLDER, folder), encoding="utf-8", newline="\n")
    for number, path in enumerate(sorted((brolls / "reviews").glob("*.json"))):
        os.utime(path, (A_DAY + number, A_DAY + number))
    [clip] = (target / "broll").glob("*.mp4")
    delivered = target / "entrega" / DELIVERED_FOLDER / f"{DELIVERED_FOLDER}.mp4"
    delivered.unlink()
    os.link(clip, delivered)
    clip.chmod(0o444)
    return target


class FrozenProjectCase(unittest.TestCase):
    """A copy of the frozen project and a personal folder for each test; `gb(...)` runs the real command line."""

    def setUp(self):
        base = Path(tempfile.mkdtemp(prefix="gb-265-")).resolve()
        self.addCleanup(shutil.rmtree, base, ignore_errors=True)
        self.base = base
        self.env = {"GB_HOME": str(base / "home"), "GB_CACHE_DIR": str(base / "cache"), "GB_DELIVERY_COPY": ""}
        self.project = copy_project(base / "project")

    def gb(self, *args, expect=0, project=None):
        return run_cli(*args, project=project or self.project, expect=expect, env=self.env)

    def items(self):
        """{id: item} of the manifest, read by the current code."""
        return {item["id"]: item for item in Ledger(self.project, recover=False).data["items"]}

    def assert_contains(self, recorded, current, where="plan"):
        """Every recorded value is in `current`; a key that a later version adds is fine."""
        if isinstance(recorded, dict):
            self.assertIsInstance(current, dict, where)
            for key, value in recorded.items():
                self.assertIn(key, current, where)
                self.assert_contains(value, current[key], f"{where}.{key}")
        elif isinstance(recorded, list):
            self.assertIsInstance(current, list, where)
            self.assertEqual(len(recorded), len(current), where)
            for number, value in enumerate(recorded):
                self.assert_contains(value, current[number], f"{where}[{number}]")
        else:
            self.assertEqual(recorded, current, where)


class ReadTests(FrozenProjectCase):
    def test_status_and_brief_report_the_same_states_and_write_nothing(self):
        before = contents(self.project)
        status = self.gb("status")
        self.assertEqual(
            {
                "candidates": 6, "previews": 4, "pending": 1, "approved": 4,
                "rejected": 1, "permitted": 3, "delivered": 1, "verified": 1,
            },
            status["counts"],
        )  # fmt: skip
        stages = {name: set(ids) for name, ids in status["stages"].items()}
        self.assertEqual(IDS, stages["candidates"])
        self.assertEqual({CHANGES}, stages["pending"])
        self.assertEqual(APPROVED, stages["approved"])
        self.assertEqual({REJECTED}, stages["rejected"])
        self.assertEqual({DELIVERED, READY, SEARCHED}, stages["permitted"])
        self.assertEqual({DELIVERED}, stages["delivered"])
        self.assertEqual({DELIVERED}, stages["verified"])
        self.assertEqual({"beats": 5, "covered": 5, "missing": 0, "blocked": 0}, status["summary"]["brief"])
        # The change that the person asked for on the page of 2.6.5 is the next step, in their words.
        self.assertEqual("change-request", status["summary"]["do"]["step"])
        self.assertIn(self.items()[CHANGES]["review"]["comment"], status["summary"]["do"]["for_human"])
        self.assertEqual([CHANGES], [row["id"] for row in status["change_requests"]])
        self.assertEqual({"version": 1, "source": "project.json", "problem": None}, status["layout"])
        self.assertEqual((2, None, None), (status["references"], status["references_error"], status["rules_error"]))
        brief = self.gb("brief")
        self.assertEqual(BEATS, [beat["id"] for beat in brief["beats"]])
        self.assertEqual([], brief["summary"]["problems"])
        self.assertEqual(before, contents(self.project))

    def test_every_approval_still_matches_the_signature_recorded_with_it(self):
        items = self.items()
        self.assertEqual(APPROVED, {ident for ident, c in items.items() if c["approval"]["status"] == "approved"})
        for ident in sorted(APPROVED):
            with self.subTest(candidate=ident):
                self.assertEqual(items[ident]["approval"]["signature"], models.signature(items[ident]))
        # The gate before any collection accepts both approved items that have their conditions of use on record.
        models.require_fetch(items[READY])
        models.require_fetch(items[SEARCHED])
        references = json.loads((self.project / "brolls" / "references.json").read_text(encoding="utf-8"))["items"]
        self.assertEqual({DELIVERED: "approved", REJECTED: "rejected"}, {r["id"]: r["decision"] for r in references})
        for row in references:
            self.assertEqual(models.signature(items[row["id"]]), row["signature"])

    def test_the_reviewed_script_is_still_reviewed_and_in_sync(self):
        recorded = json.loads((self.project / "brolls" / "roteiro-reviews.jsonl").read_text(encoding="utf-8"))
        before = contents(self.project)
        check = self.gb("roteiro", "--action", "check")
        self.assertEqual(
            (True, "reviewer", recorded["sha256"]),
            (check["review"]["reviewed"], check["review"]["by"], check["review"]["sha256"]),
        )
        self.assertEqual(([], []), (check["problems"], check["skeleton_scenes"]))
        # The hash of the review covers these names of the layout.
        self.assertEqual([None, None, None, "cartela", "marca"], [s["layout"]["full_role"] for s in check["scenes"]])
        for action in ("plan", "sync"):
            with self.subTest(action=action):
                result = self.gb("roteiro", "--action", action)
                self.assertEqual(BEATS, result["beats"])
                for change in ("new", "target_changed", "speech_changed", "retired", "invalidated", "written"):
                    self.assertEqual([], result[change], change)
        self.assertEqual(before, contents(self.project))


class UntouchedTemplateTests(FrozenProjectCase):
    """The Portuguese files that 2.6.5 creates, before anybody fills them in: still seen as not filled in."""

    def alone(self, name):
        """A folder that holds only the untouched file `name`."""
        folder = self.base / f"only-{name}"
        folder.mkdir()
        shutil.copyfile(FIXTURE / "untouched" / name, folder / name)
        return folder

    def test_an_untouched_script_is_refused_by_review_and_sync(self):
        folder = self.alone("ROTEIRO.md")
        before = (folder / "ROTEIRO.md").read_bytes()
        check = self.gb("roteiro", "--action", "check", project=folder)
        self.assertEqual(4, len(check["scenes"]))
        self.assertEqual(4, len(check["skeleton_scenes"]))
        self.assertFalse(check["review"]["reviewed"])
        said = ("--by", "reviewer", "--channel", "chat", "--statement", "Pode seguir.")
        expect = ("--expect", check["review"]["sha256"])
        for args in (("review", *said, *expect), ("sync",)):
            with self.subTest(action=args[0]):
                refused = self.gb("roteiro", "--action", *args, project=folder, expect=REFUSED)
                self.assertEqual("INVALID_DATA", refused["error_code"])
        self.assertEqual(before, (folder / "ROTEIRO.md").read_bytes())
        self.assertFalse((folder / "brolls" / "roteiro-reviews.jsonl").exists())

    def test_an_untouched_brief_has_its_four_example_texts_named(self):
        report = self.gb("brief", "--validate", project=self.alone("BRIEF.md"))
        self.assertEqual((True, 1), (report["valid"], report["beats"]))
        self.assertEqual(4, len(report["summary"]["problems"]))

    def test_untouched_rules_are_read(self):
        rules = self.gb("rules", project=self.alone("RULES.md"))
        self.assertEqual("native", rules["video_format"])
        self.assertEqual("per_item_evidence", rules["copyright"]["mode"])
        self.assertEqual([], rules["editorial_rules"])


class ReviewTests(FrozenProjectCase):
    def test_the_new_storyboard_carries_the_records_of_the_old_one(self):
        old_project, old = page_items(self.project)
        drafts = drafts_keys(self.project)
        self.assertEqual(1, len(drafts))
        self.gb("review")
        project, new = page_items(self.project)
        self.assertEqual((old_project, set(old)), (project, set(new)))
        # Signature, epoch, last review, title, line, preview file: everything the old page had.
        for ident, record in old.items():
            with self.subTest(candidate=ident):
                self.assert_contains(record, new[ident], ident)
        # A decision taken in the browser and not saved yet is found again under the same name.
        self.assertEqual(drafts, drafts_keys(self.project))

    def test_decisions_saved_in_the_old_page_are_imported(self):
        # The newest file was saved by the 2.6.5 page and 2.6.5 never imported it.
        before = self.items()
        self.assertEqual("pending", before[CHANGES]["approval"]["status"])
        result = self.gb("import-review", "--by", "reviewer")
        # On that page only one shot was decided again: the file has the other five as the page got them.
        self.assertEqual((1, 5, []), (result["imported"], result["unchanged"], result["skipped"]))
        items = self.items()
        self.assertEqual({CHANGES}, {ident for ident, c in items.items() if c != before[ident]})
        self.assertEqual(
            {**dict.fromkeys(APPROVED | {CHANGES}, "approved"), REJECTED: "rejected"},
            {ident: c["approval"]["status"] for ident, c in items.items()},
        )
        self.assertEqual(models.signature(items[CHANGES]), items[CHANGES]["approval"]["signature"])
        self.assertTrue(items[DELIVERED]["output"]["verified"])
        self.assertEqual({DELIVERED}, set(self.gb("status")["stages"]["delivered"]))

    def test_a_page_of_2_6_5_that_is_still_open_gives_decisions_that_are_accepted(self):
        data = page_data(self.project)
        chosen = {
            READY: ("changes", "Começa mais perto da xícara."),
            CHANGES: ("alternative", "Prefiro um coador de papel."),
            DIRECT_LINK: ("rejected", ""),
            SEARCHED: ("pending", ""),
        }
        for item in data["items"]:
            state, comment = chosen.get(item["id"], (item["review"]["state"], item["review"]["comment"]))
            item.update(state=state, comment=comment, suggestion="")
        saved = self.base / "getbrolls-review.json"
        saved.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        result = self.gb("import-review", "--by", "reviewer", "--file", saved)
        self.assertEqual((4, 2, []), (result["imported"], result["unchanged"], result["skipped"]))
        items = self.items()
        for ident, (state, comment) in chosen.items():
            with self.subTest(candidate=ident):
                self.assertEqual((state, comment), (items[ident]["review"]["state"], items[ident]["review"]["comment"]))
        stages = {name: set(ids) for name, ids in self.gb("status")["stages"].items()}
        self.assertEqual({DELIVERED}, stages["approved"])
        self.assertEqual({REJECTED, DIRECT_LINK}, stages["rejected"])
        self.assertEqual({DELIVERED}, stages["verified"])

    def test_decisions_that_2_6_5_already_imported_are_not_applied_again(self):
        applied = min((self.project / "brolls" / "reviews").glob("*.json"))
        saved = {item["id"]: item for item in json.loads(applied.read_text(encoding="utf-8"))["items"]}
        for ident, c in self.items().items():
            self.assertEqual(saved[ident]["signature"], models.signature(c))
            self.assertNotEqual(saved[ident]["reviewEpoch"], review.review_epoch(c))
        before = (self.project / "brolls" / "manifest.json").read_bytes()
        refused = self.gb("import-review", "--by", "reviewer", "--file", applied, expect=REFUSED)
        self.assertEqual(("INVALID_DATA", False), (refused["error_code"], refused["state_committed"]))
        self.assertEqual(before, (self.project / "brolls" / "manifest.json").read_bytes())


class CollectAgainTests(FrozenProjectCase):
    def test_the_same_direct_link_gives_the_stored_item_unchanged(self):
        before = self.items()[DIRECT_LINK]
        answer = [(socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", ("93.184.215.14", 443))]
        argv = ["resolve", "--url", before["source_url"], "--shot", before["shot"], "--project", str(self.project)]
        with patch.dict(os.environ, self.env), patch.object(socket, "getaddrinfo", return_value=answer):
            row = cli.main(argv)
        self.assertEqual((DIRECT_LINK, before["title"]), (row["id"], row["title"]))
        after = self.items()
        self.assertEqual(IDS, set(after))
        self.assertEqual(before, after[DIRECT_LINK])


@skip_unless_ffmpeg
class DeliverTests(FrozenProjectCase):
    def setUp(self):
        super().setUp()
        self.entrega = self.project / "entrega"

    def assert_kept(self, files, items):
        """What the person wrote, and the text stored with each item, are still as in `files` and `items`."""
        now, after = contents(self.project), self.items()
        for name, body in files.items():
            if name.split("/", 1)[0] not in {"broll", "brolls", "entrega"} or name == "entrega/anotacoes.txt":
                self.assertEqual(body, now.get(name), name)
        for ident, item in items.items():
            for field in ("title", "creator", "match", "narration", "rights", "local_path"):
                self.assertEqual(item.get(field), after[ident].get(field), f"{ident} {field}")

    def test_the_approved_item_is_collected_and_delivered_next_to_the_old_one(self):
        note = self.entrega / "anotacoes.txt"
        note.write_text("Trocar a ordem no corte final.\n", encoding="utf-8")
        generated = (self.entrega / "README.md", self.entrega / DELIVERED_FOLDER / "ORIGEM.md")
        for path in generated:
            text = path.read_text(encoding="utf-8")
            path.write_text(re.sub(r"(?m)^created: .*$", f"created: {OLD_DATE}", text), encoding="utf-8", newline="\n")
        before, files = self.items(), contents(self.project)

        self.gb("import-review", "--by", "reviewer")
        fetched = self.gb("fetch", "--candidate", READY)
        self.assertEqual(("verified", True), (fetched["state"], fetched["output"]["verified"]))
        delivered = self.gb("deliver")
        self.assertEqual(
            {
                DELIVERED: ("c02", f"entrega/{DELIVERED_FOLDER}/{DELIVERED_FOLDER}.mp4", "hardlink"),
                READY: ("abertura", f"entrega/{READY_FOLDER}/{READY_FOLDER}.mp4", "hardlink"),
            },
            {row["id"]: (row["beat"], row["path"], row["method"]) for row in delivered["items"]},
        )
        self.assertEqual([], delivered["removed"])
        self.assertEqual({DELIVERED, READY}, {row["id"] for row in self.gb("verify")["verified"]})
        self.assertEqual({DELIVERED, READY}, set(self.gb("status")["stages"]["delivered"]))

        after = self.items()
        self.assertEqual(before[DELIVERED]["output"], after[DELIVERED]["output"])
        for ident in (DELIVERED, READY):
            self.assertEqual(after[ident]["output"]["sha256"], sha256(self.project / after[ident]["delivery"]["path"]))
        self.assertEqual({DELIVERED_FOLDER, READY_FOLDER}, {p.name for p in self.entrega.iterdir() if p.is_dir()})
        for path in generated:
            self.assertIn(f"created: {OLD_DATE}", path.read_text(encoding="utf-8").splitlines())
        self.assert_kept(files, before)

    def test_the_delivered_item_is_still_verified(self):
        [row] = self.gb("verify")["verified"]
        self.assertEqual(DELIVERED, row["id"])
        output = self.items()[DELIVERED]["output"]
        self.assertTrue(output["verified"])
        self.assertEqual(output["sha256"], sha256(self.entrega / DELIVERED_FOLDER / f"{DELIVERED_FOLDER}.mp4"))

    def test_a_delivered_file_that_the_person_edited_is_kept(self):
        delivered = self.entrega / DELIVERED_FOLDER / f"{DELIVERED_FOLDER}.mp4"
        unlink_frozen(delivered)
        delivered.write_bytes(b"edited by the person")
        refused = self.gb("deliver", expect=REFUSED)
        self.assertEqual("INVALID_DATA", refused["error_code"])
        self.assertEqual(b"edited by the person", delivered.read_bytes())
        self.assertEqual({DELIVERED}, {row["id"] for row in self.gb("verify")["verified"]})

    def test_a_folder_that_2_6_5_delivered_moves_when_its_beat_changes_place(self):
        note = self.entrega / DELIVERED_FOLDER / "ideia.txt"
        note.write_text("Testar em câmera lenta.\n", encoding="utf-8")
        old = {path.name for path in note.parent.iterdir()} - {note.name}
        self.assertEqual({f"{DELIVERED_FOLDER}.mp4", "ORIGEM.md", "contact-sheet.jpg"}, old)
        path = self.project / "BRIEF.md"
        text = path.read_text(encoding="utf-8")
        [block] = BRIEF_BLOCK.findall(text)
        brief = json.loads(block)
        brief["beats"].insert(0, brief["beats"].pop(BEATS.index("abertura")))
        block_now = json.dumps(brief, ensure_ascii=False, indent=2)
        path.write_text(text.replace(block, block_now), encoding="utf-8", newline="\n")

        result = self.gb("deliver")
        moved = DELIVERED_FOLDER.replace("01-", "02-", 1)
        self.assertEqual([f"entrega/{moved}/{moved}.mp4"], [row["path"] for row in result["items"]])
        # What 2.6.5 generated leaves the old place; the note of the person stays there.
        self.assertEqual({f"{DELIVERED_FOLDER}/{name}" for name in old}, set(result["removed"]))
        self.assertEqual([f"{DELIVERED_FOLDER}/{note.name}"], result["kept"])
        self.assertEqual([note], list(note.parent.iterdir()))
        self.assertEqual("Testar em câmera lenta.\n", note.read_text(encoding="utf-8"))
        self.assertEqual({DELIVERED}, {row["id"] for row in self.gb("verify")["verified"]})

    def install_exporter(self):
        """A plugin with one exporter, `frozen_plan`, turned on for this release line."""
        major, minor = map(int, __version__.split(".")[:2])
        plugin = Path(self.env["GB_HOME"]) / "plugins" / "frozen_plan"
        plugin.mkdir(parents=True)
        manifest = {
            "id": "frozen_plan", "name": "Frozen plan", "version": "0.1.0", "sdk_api": 1,
            "requires_getbrolls": f">={major}.{minor},<{major}.{minor + 1}", "entry": "plugin.py",
            "contributes": {"exporters": ["frozen_plan"]}, "permissions": {"network": [], "env": []},
        }  # fmt: skip
        (plugin / "getbrolls-plugin.json").write_text(json.dumps(manifest), encoding="utf-8")
        (plugin / "plugin.py").write_text(EXPORTER, encoding="utf-8")
        run_cli("plugins", "--action", "enable", "--id", "frozen_plan", "--yes", env=self.env)

    def test_the_export_plan_has_the_scenes_and_media_that_2_6_5_recorded(self):
        self.install_exporter()
        out = self.gb("export", "--to", "frozen_plan")["out"]
        current = json.loads((self.project / out / "getbrolls-plan.json").read_text(encoding="utf-8"))
        recorded = json.loads((FIXTURE / "export_plan.json").read_text(encoding="utf-8"))
        for row in recorded["media"].values():
            del row["credit"]  # a line of text for a person
        for key in ("meta", "scenes", "media", "total_s", "timing"):
            self.assert_contains(recorded[key], current[key], key)
        # The license file that the person wrote next to the logo is still read: its three values are in the credit.
        license_file = self.project / "assets" / "marca" / "logo.licenca.json"
        for key, value in json.loads(license_file.read_text(encoding="utf-8")).items():
            with self.subTest(license=key):
                self.assertIn(value, current["media"]["asset:marca:logo"]["credit"] or "")


if __name__ == "__main__":
    unittest.main()
