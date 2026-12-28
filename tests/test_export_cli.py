"""`gb export --to <exporter>` through the CLI: gates, plugin exporter, numbered folders, media, resolver and envelope.

The exporter here is a minimal test plugin (`demo_export`): the real HyperFrames has its own end-to-end test.
"""

import argparse
import errno
import hashlib
import json
import os
import re
import shutil
import stat
import tempfile
import types
import unicodedata
import unittest
import urllib.parse
from pathlib import Path, PureWindowsPath
from unittest import mock

import _isolation  # noqa: F401  (import effect: sets GB_HOME)  # pylint: disable=unused-import
from _cli import run_cli
from _listing import is_platform_lock
from _media import skip_unless_ffmpeg, synth_video
from _plugin_pins import pin_plugins
from _schemas import strict
from test_logging_trail import DEBUG_ENV, _events, _log_path
from test_roteiro_sync import SyncCase

from getbrolls import __version__, export, export_folder, models
from getbrolls.cli import build_parser
from getbrolls.ledger import Ledger
from getbrolls.runtime import project_lock
from getbrolls.sdk.exporters import ValidatedExport, find_local_paths, run_exporter, sample_plan
from getbrolls.sdk.jsonschema import errors
from getbrolls.sdk.registry import get_registry, reset_registry

# On Windows the core never clones (`export_place.can_clone`): the dry run predicts a copy for writable media.
WRITABLE_METHOD = "copy" if os.name == "nt" else "clone"
# What a command that writes leaves in brolls/ even in a dry run: the lock and the logs.
RUNTIME_FILES = {"brolls/.command.lock", "brolls/diagnostics.jsonl", "brolls/getbrolls.log"}
DEMO_CODE = """
from pathlib import Path

from getbrolls.sdk import ExportResult, MediaRequest, ResolverHit

MEDIA_DIR = Path({media_dir!r})


def export(plan, options):
    files = {{
        "index.html": "<p>" + str(len(plan["scenes"])) + " scenes</p>\\n",
        "EXPORT.md": "# Export " + plan["out_dir"] + "\\n",
    }}
    media = [
        MediaRequest(media_id, "assets/" + media_id.replace(":", "-") + row["ext"])
        for media_id, row in plan["media"].items()
        if row["available"]
    ]
    return ExportResult(files=files, media=media, notes=["note from the demo"])


def resolve(kind, name):
    path = MEDIA_DIR / (name + ".mp3")
    return ResolverHit(str(path), "Free track from the demo") if path.is_file() else None


def register(api):
    api.exporter("demo_export", export, "Test exporter")
    api.resolver("demo_export_media", resolve, ["sfx", "musica"])
"""
# An exporter that copies the script line into the file, as every real exporter does.
SPEECH_CODE = """
from getbrolls.sdk import ExportResult


def export(plan, options):
    return ExportResult(files={{"index.html": "\\n".join(s["speech_clean"] for s in plan["scenes"]) + "\\n"}})


def resolve(kind, name):
    return None


def register(api):
    api.exporter("demo_export", export, "Test exporter")
    api.resolver("demo_export_media", resolve, ["sfx", "musica"])
"""
# An exporter that copies the warnings of the plan into EXPORT.md, as HyperFrames does with the open items.
WARNINGS_CODE = """
from getbrolls.sdk import ExportResult


def export(plan, options):
    return ExportResult(files={{"EXPORT.md": "\\n".join(plan["warnings"]) + "\\n"}})


def resolve(kind, name):
    return None


def register(api):
    api.exporter("demo_export", export, "Test exporter")
    api.resolver("demo_export_media", resolve, ["sfx", "musica"])
"""
# Two files that differ only in case: on a disk that ignores case, the same file.
CASE_CODE = """
from getbrolls.sdk import ExportResult


def export(plan, options):
    return ExportResult(files={{"index.html": "a\\n", "INDEX.html": "b\\n"}})


def resolve(kind, name):
    return None


def register(api):
    api.exporter("demo_export", export, "Test exporter")
    api.resolver("demo_export_media", resolve, ["sfx", "musica"])
"""
# An exporter that keeps a copy of the plan it received: `getbrolls-plan.json` must be equal.
PLAN_COPY_CODE = """
import json

from getbrolls.sdk import ExportResult


def export(plan, options):
    return ExportResult(files={{"plan-copy.json": json.dumps(plan, ensure_ascii=False)}})


def resolve(kind, name):
    return None


def register(api):
    api.exporter("demo_export", export, "Test exporter")
    api.resolver("demo_export_media", resolve, ["sfx", "musica"])
"""


def tree(root):
    return {
        p.relative_to(root).as_posix(): (p.read_bytes() if p.is_file() else None)
        for p in sorted(Path(root).rglob("*"))
        if p.relative_to(root).as_posix() not in RUNTIME_FILES and not is_platform_lock(p.name)
    }


@skip_unless_ffmpeg
class ExportCase(SyncCase):
    """Reviewed and synced project, with a recorded A-ROLL and one collected clip; the demo plugin can be installed."""

    def setUp(self):
        super().setUp()
        self.home = Path(tempfile.mkdtemp(prefix="gb-export-home-"))
        self.addCleanup(shutil.rmtree, self.home, ignore_errors=True)
        self.media_dir = Path(tempfile.mkdtemp(prefix="gb-export-media-")).resolve()
        self.addCleanup(shutil.rmtree, self.media_dir, ignore_errors=True)
        env = mock.patch.dict(os.environ, {"GB_HOME": str(self.home), "GB_DELIVERY_COPY": ""})
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop("GB_PLUGINS", None)
        reset_registry()
        self.addCleanup(reset_registry)
        self.review()
        self.sync()
        (self.project / "aroll").mkdir()
        synth_video(self.project / "aroll" / "c01.mp4", size="160x284", duration=2)
        self.clip_id = self.collected("c02")

    def collected(self, shot, frozen=True):
        """Verified clip in `brolls/clips/`; `frozen` (the default) mimics what `deliver` would have left."""
        clip = self.project / "brolls" / "clips" / f"{shot}-clip.mp4"
        clip.parent.mkdir(parents=True, exist_ok=True)
        synth_video(clip, size="160x284", duration=3)
        if frozen:
            clip.chmod(0o444)
            self.addCleanup(clip.chmod, 0o644)
        ledger = Ledger(self.project)
        c = models.candidate("youtube", "abc", "Full timeline", "https://www.youtube.com/watch?v=abc")
        c["shot"] = shot
        models.set_segment(c, 0, 3)
        models.approve(c, "reviewer", "chat", "I approve")
        c["output"] = {
            "path": f"clips/{clip.name}",
            "sha256": hashlib.sha256(clip.read_bytes()).hexdigest(),
            "verified": True,
        }
        c["state"] = "verified"
        ledger.add(c)
        ledger.save("test", c)
        return c["id"]

    def install(self, enable=True, code=DEMO_CODE):
        folder = self.home / "plugins" / "demo_export"
        folder.mkdir(parents=True)
        manifest = {
            "id": "demo_export", "name": "Demo export", "version": "0.1.0", "sdk_api": 1,
            "requires_getbrolls": ">=2.5,<2.7", "entry": "plugin.py",
            "contributes": {"exporters": ["demo_export"], "resolvers": ["demo_export_media"]},
            "permissions": {"network": [], "env": [], "paths": [str(self.media_dir)]},
        }  # fmt: skip
        (folder / "getbrolls-plugin.json").write_text(json.dumps(manifest), encoding="utf-8")
        (folder / "plugin.py").write_text(code.format(media_dir=str(self.media_dir)), encoding="utf-8")
        if enable:
            pin_plugins("demo_export", home=self.home)
        return folder

    def export(self, *extra, expect=0):
        return run_cli("export", "--to", "demo_export", *extra, project=self.project, expect=expect)

    def folder(self, number):
        return self.project / "exports" / "demo_export" / number

    def args(self, dry_run=False):
        return argparse.Namespace(command="export", project=str(self.project), to="demo_export", dry_run=dry_run)


class ExportHappyPathTests(ExportCase):
    def test_first_export_writes_folder_latest_media_and_envelope(self):
        self.install()
        out = self.export()
        folder = self.folder("001")
        self.assertEqual(
            ("demo_export", "demo_export", "exports/demo_export/001", "001", True, False),
            (out["exporter"], out["plugin"], out["out"], out["number"], out["latest"], out["dry_run"]),
        )
        self.assertEqual(["EXPORT.md", "index.html"], out["files"])
        self.assertEqual(["Note from the plugin demo_export: note from the demo"], out["notes"])
        self.assertEqual("001\n", (folder.parent / "LATEST").read_text(encoding="utf-8"))
        self.assertEqual("# Export exports/demo_export/001\n", (folder / "EXPORT.md").read_text(encoding="utf-8"))
        methods = {m["dest"]: m["method"] for m in out["media"]}
        clip_dest = f"assets/clip-{self.clip_id.replace(':', '-')}.mp4"
        clip = self.project / "brolls" / "clips" / "c02-clip.mp4"
        self.assertEqual("hardlink", methods[clip_dest])
        self.assertTrue(clip.samefile(folder / clip_dest))
        voice = self.project / "aroll" / "c01.mp4"
        self.assertIn(methods["assets/aroll-c01.mp4"], ("clone", "reflink-auto", "copy"))
        self.assertFalse(voice.samefile(folder / "assets/aroll-c01.mp4"))
        marker = json.loads((folder / ".getbrolls-export.json").read_text(encoding="utf-8"))
        self.assertEqual(
            ("complete", "demo_export", "0.1.0"), (marker["state"], marker["plugin"], marker["plugin_version"])
        )
        self.assertRegex(
            out["summary"]["line"], r"^Export 001 in exports/demo_export/001: 2 file\(s\), 2 media file\(s\)"
        )

    def test_writable_clip_is_cloned_never_hardlinked_and_keeps_its_mode(self):
        """A clip that is still writable (no `deliver` went over it) follows the A-ROLL path: clone/copy.

        The original in `brolls/clips/` never becomes the same inode as the export, and the export never touches
        the mode of the file (frozen or writable, the mode is always the same before and after)."""
        self.install()
        clip = self.project / "brolls" / "clips" / "c02-clip.mp4"
        clip.chmod(0o644)
        self.addCleanup(clip.chmod, 0o644)
        before = stat.S_IMODE(clip.stat().st_mode)
        out = self.export()
        clip_dest = f"assets/clip-{self.clip_id.replace(':', '-')}.mp4"
        methods = {m["dest"]: m["method"] for m in out["media"]}
        self.assertIn(methods[clip_dest], ("clone", "reflink-auto", "copy"))
        dest_file = self.folder("001") / clip_dest
        self.assertFalse(clip.samefile(dest_file))
        self.assertEqual(clip.read_bytes(), dest_file.read_bytes())
        self.assertEqual(before, stat.S_IMODE(clip.stat().st_mode))

    def test_dry_run_predicts_clone_for_a_writable_clip_and_hardlink_for_a_frozen_one(self):
        self.install()
        clip = self.project / "brolls" / "clips" / "c02-clip.mp4"
        clip.chmod(0o644)
        self.addCleanup(clip.chmod, 0o644)
        clip_dest = f"assets/clip-{self.clip_id.replace(':', '-')}.mp4"
        out = self.export("--dry-run")
        self.assertIn({"media_id": f"clip:{self.clip_id}", "dest": clip_dest, "method": WRITABLE_METHOD}, out["media"])
        clip.chmod(0o444)
        out = self.export("--dry-run")
        self.assertIn({"media_id": f"clip:{self.clip_id}", "dest": clip_dest, "method": "hardlink"}, out["media"])

    def test_export_done_is_logged_with_the_right_fields(self):
        self.install()
        out = run_cli("export", "--to", "demo_export", project=self.project, env=DEBUG_ENV)
        text = _log_path(self.project).read_text(encoding="utf-8")
        event = _events(text, "export_done")[-1]
        self.assertIsNone(event["projeto_id"])  # a project without a plugin/board never got an id
        self.assertEqual("demo_export", event["exporter"])
        self.assertEqual("demo_export", event["plugin"])
        self.assertEqual(out["number"], event["number"])
        self.assertEqual(str(len(out["files"])), event["files"])
        self.assertEqual(str(len(out["media"])), event["media"])
        # The (frozen) clip is a hardlink (0 bytes); only the clone of the A-ROLL counts bytes.
        voice_size = (self.project / "aroll" / "c01.mp4").stat().st_size
        self.assertEqual(str(voice_size), event["bytes"])
        self.assertNotIn(str(self.project), text)

    def test_summary_counts_only_bytes_that_may_have_been_copied(self):
        self.install()
        out = self.export()
        voice = (self.project / "aroll" / "c01.mp4").stat().st_size
        shown = f"{voice / 1_000_000:.1f}"
        method = {m["dest"]: m["method"] for m in out["media"]}["assets/aroll-c01.mp4"]
        # The clone counts whole (on a disk that does not clone, `cp` really copies): "up to N MB".
        copied = f"up to {shown} MB copied" if method in ("clone", "reflink-auto") else f"{shown} MB actually copied"
        self.assertIn(f"({copied})", out["summary"]["line"])

    def test_warnings_carry_the_plan_warnings(self):
        self.install()
        out = self.export()
        self.assertIn("c03: B-roll without a collected clip (beat c03-a)", out["warnings"])

    def test_written_files_have_no_absolute_path(self):
        self.install()
        self.export()
        for path in self.folder("001").rglob("*"):
            if path.is_file() and path.suffix in (".html", ".md", ".json"):
                text = path.read_text(encoding="utf-8")
                self.assertNotIn(str(self.project), text, path.name)
                self.assertIsNone(re.search(r"/Users/|/home/|[A-Za-z]:\\\\", text), path.name)

    def test_second_export_is_a_new_folder_and_the_first_is_untouched(self):
        self.install()
        self.export()
        first = self.folder("001")
        (first / "index.html").write_text("edited", encoding="utf-8")
        (first / "renders").mkdir()
        before = tree(first)
        self.assertEqual("002", self.export()["number"])
        self.assertEqual(before, tree(first))

    def test_dry_run_writes_nothing_and_sweeps_nothing(self):
        self.install()
        abandoned = self.project / "exports" / "demo_export" / ".staging-deadbeef"
        abandoned.mkdir(parents=True)
        (abandoned / ".getbrolls-export.json").write_text(json.dumps({"marker": "getbrolls-export"}), encoding="utf-8")
        before = tree(self.project)
        out = self.export("--dry-run")
        self.assertEqual(before, tree(self.project))
        self.assertEqual((True, "exports/demo_export/001"), (out["dry_run"], out["out"]))
        self.assertIn(
            {"media_id": "aroll:c01", "dest": "assets/aroll-c01.mp4", "method": WRITABLE_METHOD}, out["media"]
        )
        self.assertIn("nothing was written", out["summary"]["line"])

    def test_dry_run_holds_the_project_lock(self):
        self.install()
        with project_lock(self.project):
            out = self.export("--dry-run", expect=1)
        self.assertIn("Another command is using this project", out["message"])

    def test_changed_voice_since_latest_is_a_warning_naming_the_new_folder(self):
        self.install()
        self.export()
        voice = self.project / "aroll" / "c01.mp4"
        voice.unlink()
        synth_video(voice, size="160x284", duration=3)
        self.assertIn(
            "aroll/c01.mp4 changed after export 001: export 002 uses the current version", self.export()["warnings"]
        )

    def test_pending_music_comes_from_the_plugin_resolver_as_a_copy(self):
        self.install()
        track = self.media_dir / "lofi.mp3"
        track.write_bytes(b"ID3" + b"\x00" * 64)
        self.edit("Everybody gets stuck.", "Everybody gets stuck.\n[MUSICA: lofi]")
        self.review()
        self.sync()
        out = self.export()
        placed = self.folder("001") / "assets" / "plugin-demo_export-musica-lofi.mp3"
        self.assertEqual(track.read_bytes(), placed.read_bytes())
        self.assertFalse(track.samefile(placed))
        self.assertIn(
            {
                "media_id": "plugin:demo_export:musica:lofi",
                "dest": placed.relative_to(self.folder("001")).as_posix(),
                "method": "copy",
            },
            out["media"],
        )


class ExportRefusalTests(ExportCase):
    def test_exporter_not_installed(self):
        out = self.export(expect=1)
        self.assertIn("There is no exporter demo_export installed", out["message"])
        self.assertNotIn("traceback", out)

    def test_installed_but_disabled(self):
        self.install(enable=False)
        out = self.export(expect=1)
        self.assertIn("Plugin demo_export is disabled", out["message"])
        self.assertIn("plugins --action enable --id demo_export", out["message"])

    def test_outside_gb_plugins_points_at_the_variable(self):
        self.install()
        with mock.patch.dict(os.environ, {"GB_PLUGINS": "other"}):
            out = self.export(expect=1)
        self.assertIn("GB_PLUGINS", out["message"])

    def test_suspended_after_the_content_changed(self):
        folder = self.install()
        with (folder / "plugin.py").open("a", encoding="utf-8") as stream:
            stream.write("\n# changed after the enable\n")
        self.assertIn("Plugin demo_export is suspended", self.export(expect=1)["message"])

    def test_gates_run_before_the_registry(self):
        self.install()
        self.edit("Everybody gets stuck.", "Everybody always gets stuck.")
        self.review()
        self.assertIn("BRIEF.md does not match the script", self.export(expect=1)["message"])
        self.assertFalse((self.project / "exports").exists())

    def test_invalid_brief_after_sync_gets_an_export_message(self):
        self.install()
        brief = self.project / "BRIEF.md"
        brief.write_text(brief.read_text(encoding="utf-8").replace('"version": 1', '"version": 2'), encoding="utf-8")
        out = self.export(expect=1)
        self.assertIn("The export could not check BRIEF.md against the script", out["message"])
        self.assertIn('"version"', out["message"])
        self.assertNotIn("traceback", out)
        self.assertFalse((self.project / "exports").exists())

    def test_dry_run_with_forced_copies_predicts_copy_for_clips(self):
        self.install()
        out = run_cli("export", "--to", "demo_export", "--dry-run", project=self.project, env={"GB_DELIVERY_COPY": "1"})
        clip_dest = f"assets/clip-{self.clip_id.replace(':', '-')}.mp4"
        self.assertEqual("copy", {m["dest"]: m["method"] for m in out["media"]}[clip_dest])

    def test_dry_run_on_windows_predicts_copy_for_person_media(self):
        # On Windows there is no `cp` that clones: `place` copies, and the dry run must say the same.
        self.install()
        with mock.patch.object(export.export_place, "sys", types.SimpleNamespace(platform="win32")):
            out = export.run(self.args(dry_run=True))
        methods = {m["media_id"]: m["method"] for m in out["media"]}
        self.assertEqual("copy", methods["aroll:c01"])
        self.assertEqual("hardlink", methods[f"clip:{self.clip_id}"])

    def test_bad_exporter_name_is_refused_before_loading_plugins(self):
        out = run_cli("export", "--to", "../x", project=self.project, expect=1)
        self.assertIn("--to needs the name of an exporter", out["message"])

    def test_path_like_speech_exports_with_one_warning(self):
        self.install(code=SPEECH_CODE)
        self.edit("Everybody gets stuck.", "Everybody gets stuck. Save it in ~/Movies/lesson.")
        self.review()
        self.sync()
        out = self.export()
        self.assertIn("~/Movies/lesson.", (self.folder("001") / "index.html").read_text(encoding="utf-8"))
        flagged = [w for w in out["warnings"] if "looks like a disk path" in w]
        self.assertEqual(1, len(flagged), out["warnings"])
        self.assertIn("index.html", flagged[0])
        self.assertNotIn("Plugin demo_export", flagged[0])

    def test_paths_equal_but_for_case_are_a_clear_refusal(self):
        self.install(code=CASE_CODE)
        out = self.export(expect=1)
        self.assertIn("same path", out["message"])
        self.assertNotIn("FileExistsError", json.dumps(out))
        self.assertFalse((self.project / "exports").exists())

    def test_help_lists_to_and_dry_run(self):

        text = build_parser().parse_args(["export", "--project", "p", "--to", "x"])
        self.assertEqual(("export", "x", False), (text.command, text.to, text.dry_run))


class ExportPlanFileTests(ExportCase):
    """Each export keeps the plan that the exporter received, and the folder knows which project it came from."""

    def saved(self, number="001"):
        return json.loads((self.folder(number) / export_folder.PLAN_FILE).read_text(encoding="utf-8"))

    def test_the_folder_keeps_the_exact_plan_given_to_the_exporter(self):
        self.install(code=PLAN_COPY_CODE)
        out = self.export()
        given = json.loads((self.folder("001") / "plan-copy.json").read_text(encoding="utf-8"))
        saved = self.saved()
        self.assertEqual(given, saved)
        self.assertEqual("exports/demo_export/001", saved["out_dir"])
        self.assertEqual(["plan-copy.json"], out["files"])
        text = (self.folder("001") / export_folder.PLAN_FILE).read_text(encoding="utf-8")
        self.assertEqual([], find_local_paths(saved))
        for path in (str(self.project), str(self.project.resolve()), str(self.home), str(Path.home())):
            self.assertNotIn(path, text)

    def test_a_project_without_an_id_gets_null_and_stays_untouched(self):
        self.install()
        manifest = self.project / "brolls" / "manifest.json"
        self.assertNotIn("project_id", json.loads(manifest.read_text(encoding="utf-8")))
        before = manifest.read_bytes()
        self.export()
        meta = self.saved()["meta"]
        self.assertEqual(
            (None, None, None, None, None),
            (meta["projeto_id"], meta["cliente"], meta["estilo"], meta["fps"], meta["canvas"]),
        )
        marker = json.loads((self.folder("001") / export_folder.MARKER).read_text(encoding="utf-8"))
        self.assertEqual((None, None, None), (marker["projeto_id"], marker["cliente"], marker["estilo"]))
        self.assertEqual(before, manifest.read_bytes())

    def test_estilo_from_the_roteiro_reaches_the_plan_and_the_marker(self):
        self.install()
        self.edit("tema:", "estilo: ramp-and-whip\ntema:")
        self.review()
        self.sync()
        self.export()
        self.assertEqual("ramp-and-whip", self.saved()["meta"]["estilo"])
        marker = json.loads((self.folder("001") / export_folder.MARKER).read_text(encoding="utf-8"))
        self.assertEqual("ramp-and-whip", marker["estilo"])

    def test_a_pending_journal_and_the_ledger_stay_byte_identical(self):
        self.install()
        brolls = self.project / "brolls"
        pending = brolls / ".pending-transaction.json"
        pending.write_text(json.dumps({"data": {"schema_version": 1, "items": []}, "events": []}), encoding="utf-8")
        watched = [p for p in (pending, brolls / "manifest.json", brolls / "events.jsonl") if p.exists()]
        before = {p: p.read_bytes() for p in watched}
        for extra in ((), ("--dry-run",)):
            with self.subTest(extra=extra):
                self.assertIn("interrupted write", self.export(*extra, expect=1)["message"].lower())
                self.assertEqual(before, {p: p.read_bytes() for p in watched})
        self.assertFalse((self.project / "exports").exists())

    def test_an_existing_project_id_is_reused(self):
        self.install()
        ledger = Ledger(self.project, recover=False)
        ledger.data["project_id"] = "id-that-already-existed"
        ledger.save("test")
        run_cli("export", "--to", "demo_export", project=self.project, env=DEBUG_ENV)
        self.assertEqual("id-that-already-existed", self.saved()["meta"]["projeto_id"])
        marker = json.loads((self.folder("001") / export_folder.MARKER).read_text(encoding="utf-8"))
        self.assertEqual("id-that-already-existed", marker["projeto_id"])
        # It is not a uuid, so the log never gets this value (only the plan/marker, which are local data).
        text = _log_path(self.project).read_text(encoding="utf-8")
        self.assertIsNone(_events(text, "export_done")[-1]["projeto_id"])
        self.export()
        self.assertEqual("id-that-already-existed", self.saved("002")["meta"]["projeto_id"])

    def test_a_uuid_project_id_is_reused_and_logged(self):
        self.install()
        uid = "3fae8e4a-4d9a-4d2e-8f3b-6a1c9c9d9c11"
        ledger = Ledger(self.project, recover=False)
        ledger.data["project_id"] = uid
        ledger.save("test")
        run_cli("export", "--to", "demo_export", project=self.project, env=DEBUG_ENV)
        self.assertEqual(uid, self.saved()["meta"]["projeto_id"])
        text = _log_path(self.project).read_text(encoding="utf-8")
        self.assertEqual(uid, _events(text, "export_done")[-1]["projeto_id"])

    def test_the_exporter_cannot_write_the_plan_file(self):
        self.install()
        for name in (export_folder.PLAN_FILE, "GETBROLLS-PLAN.json"):
            files = {"index.html": "<p>ok</p>\n", name: "{}"}
            with (
                self.subTest(name=name),
                mock.patch.object(export, "run_exporter", return_value=ValidatedExport(files, (), ())),
                self.assertRaises(ValueError) as caught,
            ):
                export.run(self.args())
            self.assertIn(f"{name}, a name reserved by getbrolls", str(caught.exception))
        self.assertFalse((self.project / "exports").exists())

    def test_a_machine_path_in_the_plan_is_refused_even_if_no_file_has_it(self):
        self.install(code=SPEECH_CODE.replace('s["speech_clean"]', '"scene"'))
        real_build = export.export_plan.build

        def build(*args, **kwargs):
            plan, sources = real_build(*args, **kwargs)
            plan["meta"]["tema"] = f"Save it in {self.project.resolve()}/x"
            return plan, sources

        with mock.patch.object(export.export_plan, "build", side_effect=build), self.assertRaises(ValueError) as caught:
            export.run(self.args())
        message = str(caught.exception)
        self.assertIn("a path of this computer", message)
        self.assertIn(export_folder.PLAN_FILE, message)
        self.assertFalse((self.project / "exports").exists())


class ExportWriteGuardTests(ExportCase):
    """In the same process: what happens between the exporter of the plugin and the writing."""

    def test_exporter_root_is_checked_again_after_the_plugin_ran(self):
        self.install()
        elsewhere = Path(tempfile.mkdtemp(prefix="gb-export-elsewhere-"))
        self.addCleanup(shutil.rmtree, elsewhere, ignore_errors=True)

        def swap_root(*args):
            validated = run_exporter(*args)
            (self.project / "exports").mkdir(exist_ok=True)
            (self.project / "exports" / "demo_export").symlink_to(elsewhere, target_is_directory=True)
            return validated

        with mock.patch.object(export, "run_exporter", side_effect=swap_root), self.assertRaises(ValueError) as caught:
            export.run(self.args())
        self.assertIn("exports/demo_export/ is a link", str(caught.exception))
        self.assertEqual([], list(elsewhere.iterdir()))

    def test_io_error_while_writing_is_short_and_has_no_absolute_path(self):
        self.install()
        target = self.project / "exports" / "demo_export" / "x"

        def denied(path, data):
            raise PermissionError(errno.EACCES, "Permission denied", str(target))

        with mock.patch.object(export_folder, "_write_new", side_effect=denied), self.assertRaises(OSError) as caught:
            export.run(self.args())
        message = str(caught.exception)
        self.assertIn("permission denied", message)
        self.assertIn("exports/demo_export/x", message)
        self.assertNotIn(str(self.project), message)
        self.assertNotIn("Errno", message)
        self.assertEqual([], [p.name for p in (self.project / "exports" / "demo_export").iterdir()])

    def test_plugin_copy_refuses_a_file_that_changed_since_the_plan(self):
        self.install()
        track = self.media_dir / "lofi.mp3"
        track.write_bytes(b"ID3" + b"\x00" * 64)
        info = track.stat()
        dest = Path(tempfile.mkdtemp(prefix="gb-export-dest-")) / "lofi.mp3"
        self.addCleanup(shutil.rmtree, dest.parent, ignore_errors=True)
        registry = get_registry()
        row = {
            "path": str(track), "st_dev": info.st_dev, "st_ino": info.st_ino, "st_mtime_ns": None,
            "st_size": info.st_size + 1, "method": "plugin", "store": "demo_export", "resolver": "demo_export_media",
        }  # fmt: skip
        with self.assertRaises(ValueError) as caught:
            export.copy_plugin(registry, row, dest)
        self.assertIn("lofi.mp3 changed during the export", str(caught.exception))
        self.assertNotIn(str(self.media_dir), str(caught.exception))
        self.assertFalse(dest.exists())
        export.copy_plugin(registry, {**row, "st_size": info.st_size}, dest)
        self.assertEqual(track.read_bytes(), dest.read_bytes())
        if os.name == "nt":  # on Windows there is no umask and a writable file is 0o666
            self.assertTrue(dest.stat().st_mode & stat.S_IWRITE)
        else:
            umask = os.umask(0)
            os.umask(umask)
            self.assertEqual(0o644 & ~umask, dest.stat().st_mode & 0o777)

    def plugin_row(self, path):
        info = path.lstat()
        return {
            "path": str(path), "st_dev": info.st_dev, "st_ino": info.st_ino, "st_mtime_ns": None,
            "st_size": info.st_size, "method": "plugin", "store": "demo_export", "resolver": "demo_export_media",
        }  # fmt: skip

    def test_plugin_copy_refuses_a_hit_with_a_second_name_on_disk(self):
        self.install()
        track = self.media_dir / "lofi.mp3"
        track.write_bytes(b"ID3" + b"\x00" * 64)
        os.link(track, self.media_dir / "other-name.mp3")
        dest = self.project / "copy.mp3"
        with self.assertRaises(ValueError) as caught:
            export.copy_plugin(get_registry(), self.plugin_row(track), dest)
        self.assertIn("lofi.mp3 has more than one name on disk (hardlink)", str(caught.exception))
        self.assertFalse(dest.exists())

    def test_plugin_copy_refuses_a_hit_swapped_for_a_link(self):
        self.install()
        track = self.media_dir / "lofi.mp3"
        track.write_bytes(b"ID3" + b"\x00" * 64)
        row = self.plugin_row(track)
        other = self.media_dir / "other.mp3"
        other.write_bytes(b"ID3" + b"\x01" * 64)
        track.unlink()
        track.symlink_to(other)
        dest = self.project / "copy.mp3"
        with self.assertRaises(ValueError) as caught:
            export.copy_plugin(get_registry(), row, dest)
        self.assertIn("lofi.mp3 changed during the export", str(caught.exception))
        self.assertNotIn(str(self.media_dir), str(caught.exception))
        self.assertFalse(dest.exists())

    def validated(self, files=None, notes=()):
        return ValidatedExport(files or {"index.html": "<p>ok</p>\n"}, (), tuple(notes))

    def test_real_machine_paths_in_files_are_refused(self):
        self.install()
        voice = self.project / "aroll" / "c01.mp4"
        machine = {
            "project": str(self.project.resolve()),
            "unresolved project": str(self.project),
            "personal folder": str(Path.home()) + "/Movies",
            "GB_HOME": str(self.home),
            "permissions.paths": str(self.media_dir),
            "source": str(voice.resolve()),
        }
        for label, text in machine.items():
            with self.subTest(label):
                files = {"index.html": f"<video src='{text}/x.mp4'></video>\n"}
                with (
                    mock.patch.object(export, "run_exporter", return_value=self.validated(files)),
                    self.assertRaises(ValueError) as caught,
                ):
                    export.run(self.args())
                message = str(caught.exception)
                self.assertIn("a path of this computer", message)
                self.assertIn("index.html", message)
                self.assertNotIn(text, message)
                self.assertFalse((self.project / "exports").exists())

    def test_a_windows_short_name_spelling_of_the_project_is_refused(self):
        # On Windows, TEMP comes with the short name (`C:\\Users\\RUNNER~1\\...`) and `realpath` with the long one.
        self.install()
        real = str(self.project.resolve())
        short = str(Path(real).parent / "PROJEC~1")
        files = {"index.html": f"<video src='{short}/x.mp4'></video>\n"}

        def spellings(path):
            return [path, short] if path == real else []

        with (
            mock.patch.object(export, "_windows_spellings", side_effect=spellings),
            mock.patch.object(export, "run_exporter", return_value=self.validated(files)),
            self.assertRaises(ValueError) as caught,
        ):
            export.run(self.args())
        message = str(caught.exception)
        self.assertIn("a path of this computer (the project folder)", message)
        self.assertNotIn(short, message)
        self.assertFalse((self.project / "exports").exists())
        if Path(real).is_relative_to(Path.home().resolve()):
            return  # TEMP inside the personal folder (Windows) is already refused because of the personal folder
        # Without the Windows spelling, the same text is not a known path: that spelling is what refuses it.
        with mock.patch.object(export, "run_exporter", return_value=self.validated(files)):
            self.assertEqual("001", export.run(self.args())["number"])

    def test_notes_never_show_a_machine_path(self):
        self.install()
        note = f"Open {self.project.resolve()}/exports and {self.home}/plugins"
        with mock.patch.object(export, "run_exporter", return_value=self.validated(notes=[note])):
            out = export.run(self.args(dry_run=True))
        # Without the Markdown escapes of `note_line` (`_` becomes `\_`), which would hide the path.
        shown = " ".join(out["notes"]).replace("\\", "")
        for text in (str(self.project.resolve()), str(self.project), str(self.home)):
            self.assertNotIn(text, shown)
        self.assertIn("Note from the plugin demo_export:", shown)

    def test_a_known_path_inside_a_longer_word_is_not_a_machine_path(self):
        # HOME=/root is not "/root" inside "github.com/rootless-containers".
        self.install()
        files = {"index.html": "<a>github.com/rootless-containers</a> and /rootfs\n"}
        with (
            mock.patch.object(export, "run_exporter", return_value=self.validated(files)),
            mock.patch.object(export.Path, "home", return_value=Path("/root")),
        ):
            out = export.run(self.args())
        self.assertEqual("001", out["number"])
        self.assertIn("rootless", (self.folder("001") / "index.html").read_text(encoding="utf-8"))

    def test_a_plugin_warning_with_a_machine_path_is_scrubbed_not_refused(self):
        self.install(code=WARNINGS_CODE)
        real_build = export.export_plan.build
        # `error:` before the path escapes the text filter of the plan; the filter of known paths catches it.
        warning = f"Plugin demo_export: failed at error:{self.media_dir}/lofi.mp3"

        def build(*args, **kwargs):
            plan, sources = real_build(*args, **kwargs)
            plan["warnings"].append(warning)
            return plan, sources

        with mock.patch.object(export.export_plan, "build", side_effect=build):
            out = export.run(self.args())
        text = (self.folder("001") / "EXPORT.md").read_text(encoding="utf-8")
        self.assertNotIn(str(self.media_dir), text)
        self.assertIn("error:<permissions.paths>/lofi.mp3", text)
        self.assertNotIn(str(self.media_dir), " ".join(out["warnings"]))

    def test_plugin_copy_refuses_a_file_outside_the_plugin_paths(self):
        self.install()
        outside = self.project / "lofi.mp3"
        outside.write_bytes(b"ID3" + b"\x00" * 64)
        info = outside.stat()
        dest = self.project / "copy.mp3"
        row = {
            "path": str(outside), "st_dev": info.st_dev, "st_ino": info.st_ino, "st_mtime_ns": None,
            "st_size": info.st_size, "method": "plugin", "store": "demo_export", "resolver": "demo_export_media",
        }  # fmt: skip
        with self.assertRaises(ValueError) as caught:
            export.copy_plugin(get_registry(), row, dest)
        self.assertIn("outside permissions.paths of the plugin demo_export", str(caught.exception))
        self.assertFalse(dest.exists())


class ExportTextTests(unittest.TestCase):
    """Text that the export shows: the summary and the system error."""

    def test_summary_points_at_export_md_only_when_it_was_written(self):
        written = {"number": "001", "media": [], "copied_bytes": 0}
        self.assertNotIn("EXPORT.md", export._summary("exports/x/001", {"index.html": ""}, written))
        self.assertIn("Open exports/x/001/EXPORT.md.", export._summary("exports/x/001", {"EXPORT.md": ""}, written))

    def test_summary_says_up_to_when_a_clone_ran_and_exact_otherwise(self):
        cloned = {"number": "001", "media": [{"method": "clone"}], "copied_bytes": 2_500_000}
        linked = {"number": "001", "media": [{"method": "hardlink"}, {"method": "copy"}], "copied_bytes": 1_000_000}
        self.assertIn("(up to 2.5 MB copied)", export._summary("exports/x/001", {"index.html": ""}, cloned))
        self.assertIn("(1.0 MB actually copied)", export._summary("exports/x/001", {"index.html": ""}, linked))

    def test_official_environment_names_the_tool_that_assembles_the_timeline(self):
        project = Path(tempfile.mkdtemp(prefix="gb-export-env-")).resolve()
        self.addCleanup(shutil.rmtree, project, ignore_errors=True)
        tail = "getbrolls does not assemble the timeline: HyperFrames (or your editor) assembles and renders the "
        tail += "video. Use the final cuts in broll/ (brolls/clips/ in layout 0); "
        tail += "`export --to` is only for plugin exporters."
        for name in ("hyperframes", "DaVinci"):
            with self.subTest(name=name):
                out = run_cli("export", "--to", name, project=project, expect=2)
                self.assertEqual("USAGE_ERROR", out["error_code"])
                self.assertEqual(
                    f"`export --to {name}` was removed and has no replacement in this version. {tail}", out["error"]
                )
                self.assertFalse((project / "exports").exists())

    def test_predicted_method_follows_the_platform(self):
        for platform, expected in (("darwin", "clone"), ("win32", "copy")):
            with self.subTest(platform=platform), mock.patch.object(export.export_place.sys, "platform", platform):
                self.assertEqual(expected, export._predicted({"method": "clone"}))
                self.assertEqual("hardlink", export._predicted({"method": "hardlink"}))
                self.assertEqual("copy", export._predicted({"method": "plugin"}))

    def test_os_errors_are_english_without_errno_type_or_absolute_path(self):
        project = Path(tempfile.mkdtemp(prefix="gb-export-oserr-")).resolve()
        self.addCleanup(shutil.rmtree, project, ignore_errors=True)
        inside = str(project / "exports" / "x" / "001")
        cases = (
            (FileExistsError(errno.EEXIST, "File exists", inside), "the file already exists"),
            (FileNotFoundError(errno.ENOENT, "No such file or directory", inside), "the file or folder does not exist"),
            (NotADirectoryError(errno.ENOTDIR, "Not a directory", inside), "a part of the path is not a folder"),
            (OSError(errno.EIO, "Input/output error", inside), "system error: Input/output error"),
            (OSError("no detail"), "system error with no description"),
        )
        for exc, fragment in cases:
            with self.subTest(fragment):
                message = str(export._os_error(exc, project))
                self.assertIn(fragment, message)
                self.assertNotIn(str(project), message)
                self.assertNotIn("Errno", message)
                self.assertNotIn("(OSError)", message)
                self.assertIsNone(re.search(r"\((?:File exists|No such file or directory|Not a directory)\)", message))


class MachinePathMatchTests(unittest.TestCase):
    """A known path only counts whole: it does not match inside another word, a URL or a longer name."""

    # Built at run time: the repository guard refuses a machine path written in the code.
    ROOT_HOME = "/root"
    BO = "/".join(("", "srv", "bo"))  # noqa: FLY002 - see the comment above
    AN = "/".join(("", "home", "an"))  # noqa: FLY002 - see the comment above

    def machine(self, path, tag="<personal folder>"):
        return {path: ("the personal folder", tag)}

    def hits(self, text, path):
        return export._machine_hits({"index.html": text}, self.machine(path), "files")

    def test_a_path_inside_a_longer_name_or_url_is_not_a_hit(self):
        cases = (
            ("see github.com/rootless-containers", self.ROOT_HOME),
            ("/rootfs and /root-old and /root.bak", self.ROOT_HOME),
            (f"{self.BO}b/Movies", self.BO),
            ("https://site.com/home/announcements", self.AN),
            (f"https://site.com{self.AN}/x", self.AN),
        )
        for text, path in cases:
            with self.subTest(text=text):
                self.assertEqual([], self.hits(text, path))
                self.assertEqual(text, export._scrub(text, self.machine(path)))

    def test_the_whole_path_is_a_hit_even_before_a_sentence_dot(self):
        cases = (
            (f"Save it in {self.BO}.", self.BO),
            (f"Save it in {self.BO}/lesson.mov", self.BO),
            (f"<video src='{self.ROOT_HOME}/x.mp4'>", self.ROOT_HOME),
            (f"path: {self.AN}", self.AN),
            (f"error:{self.AN}/x", self.AN),
            (f"SAVE IT IN {self.BO.upper()}.", self.BO),
        )
        for text, path in cases:
            with self.subTest(text=text):
                self.assertEqual([("files['index.html']", "the personal folder")], self.hits(text, path))
                self.assertNotIn(path.casefold(), export._scrub(text, self.machine(path)).casefold())

    def test_scrub_keeps_the_sentence_dot_and_the_rest_of_the_path(self):
        self.assertEqual(
            "Save it in <personal folder>. And <personal folder>/lesson.mov",
            export._scrub(f"Save it in {self.BO}. And {self.BO}/lesson.mov", self.machine(self.BO)),
        )

    def test_a_relative_path_through_dots_is_still_a_hit(self):
        # A relative path like "../../<folder>/x": a "." right before must no longer shield the path.
        text = f"../..{self.AN}/x"
        self.assertEqual([("files['index.html']", "the personal folder")], self.hits(text, self.AN))
        self.assertNotIn(self.AN.casefold(), export._scrub(text, self.machine(self.AN)).casefold())


class MachinePathSpellingTests(unittest.TestCase):
    """Another spelling of the same path (URI, percent-encoded, NFD, `//`, `\\/`, Windows) is refused too."""

    # Built at run time: the repository guard refuses a machine path written in the code.
    POSIX = "/".join(("", "home", "review team"))  # noqa: FLY002 - see the comment above
    ACCENT = "/".join(("", "home", "revis\u00e3o"))  # noqa: FLY002 - see the comment above
    WINDOWS = "\\".join(("C:", "Users", "Review Team"))  # noqa: FLY002 - see the comment above

    def machine(self, *paths):
        return dict.fromkeys(paths, ("the personal folder", "<personal folder>"))

    def assert_refused_and_scrubbed(self, text, path):
        machine = self.machine(path)
        self.assertEqual(
            [("files['index.html']", "the personal folder")],
            export._machine_hits({"index.html": text}, machine, "files"),
        )
        scrubbed = export._scrub(text, machine)
        self.assertIn("<personal folder>", scrubbed)
        self.assertEqual([], export._machine_hits({"index.html": scrubbed}, machine, "files"))

    def test_each_alternative_spelling_is_refused(self):
        cases = {
            "file URI with a space": (Path(self.POSIX).as_posix().replace(" ", "%20"), self.POSIX),
            "file:// URI": ("file://" + self.POSIX.replace(" ", "%20") + "/x.mp4", self.POSIX),
            "fully percent-encoded": (urllib.parse.quote(self.POSIX + "/x.mp4", safe=""), self.POSIX),
            "percent-encoded twice": (
                urllib.parse.quote(urllib.parse.quote(self.POSIX, safe=""), safe=""),
                self.POSIX,
            ),
            "accent in %XX": (urllib.parse.quote(self.ACCENT) + "/x.mp4", self.ACCENT),
            "NFD": (unicodedata.normalize("NFD", self.ACCENT) + "/x.mp4", self.ACCENT),
            "double slash": (self.POSIX.replace("/", "//") + "//x.mp4", self.POSIX),
            "JSON with \\/": (json.dumps({"src": self.POSIX + "/x.mp4"}).replace("/", "\\/"), self.POSIX),
            "Windows with /": ("C:/Users/Review Team/x.mp4", self.WINDOWS),
            "Windows file URI": ("file:///C:/Users/Review%20Team/x.mp4", self.WINDOWS),
            "Windows with \\\\ (JSON)": (json.dumps(self.WINDOWS + "\\x.mp4"), self.WINDOWS),
            "Windows in another case": ("c:/users/review team/x.mp4", self.WINDOWS),
        }
        for label, (text, path) in cases.items():
            with self.subTest(label, text=text):
                self.assert_refused_and_scrubbed(text, path)

    def test_normalizing_does_not_turn_a_longer_name_into_a_hit(self):
        for text in ("https://site.com/home/review team2/x", "/home/review%20teams/x", "C:/Users/Review Teams/x"):
            with self.subTest(text=text):
                machine = self.machine(self.POSIX, self.WINDOWS)
                self.assertEqual([], export._machine_hits({"index.html": text}, machine, "files"))
                self.assertEqual(text, export._scrub(text, machine))


class SamplePlanTests(unittest.TestCase):
    def test_sample_plan_follows_the_strict_export_plan_schema(self):
        plan = sample_plan()
        self.assertEqual([], errors(plan, strict()))
        self.assertEqual(__version__, plan["getbrolls_version"])


def fake_kernel32(short_names):
    """A fake `GetShortPathNameW`/`GetLongPathNameW`, folder by folder (`{long name: short name}`), with the API
    contract: a buffer too small returns the size with the NUL; a large enough one is written and returns it without."""
    long_names = {short: long for long, short in short_names.items()}

    def api(table):
        def call(path, buffer, size):
            pure = PureWindowsPath(path)
            name = str(PureWindowsPath(*(table.get(part, part) for part in pure.parts)))
            if buffer is None or size <= len(name):
                return len(name) + 1
            buffer.value = name
            return len(name)

        return call

    return types.SimpleNamespace(GetShortPathNameW=api(short_names), GetLongPathNameW=api(long_names))


class WindowsSpellingTests(unittest.TestCase):
    LONG = "C:\\Users\\runneradmin\\AppData\\Local\\Temp\\gb-sync-abc"
    TEMP = "C:\\Users\\RUNNER~1\\AppData\\Local\\Temp\\gb-sync-abc"

    def test_short_name_of_any_folder_is_a_spelling_on_windows(self):
        kernel32 = fake_kernel32({"runneradmin": "RUNNER~1", "gb-sync-abc": "GB-SYN~1"})
        found = export._windows_spellings(self.TEMP, platform="nt", kernel32=kernel32)
        self.assertEqual(self.LONG, found[0])
        self.assertIn(self.TEMP, found)
        self.assertIn("C:\\Users\\RUNNER~1\\AppData\\Local\\Temp\\GB-SYN~1", found)
        self.assertEqual(found, export._windows_spellings(self.LONG, platform="nt", kernel32=kernel32))

    def test_a_path_the_system_does_not_answer_is_kept_as_is(self):
        silent = types.SimpleNamespace(GetShortPathNameW=lambda *_: 0, GetLongPathNameW=lambda *_: 0)
        self.assertEqual([self.LONG], export._windows_spellings(self.LONG, platform="nt", kernel32=silent))

    def test_other_systems_have_no_short_names(self):
        kernel32 = fake_kernel32({"runneradmin": "RUNNER~1"})
        self.assertEqual([], export._windows_spellings(self.LONG, platform="posix", kernel32=kernel32))
        if os.name != "nt":
            self.assertEqual([], export._windows_spellings("/tmp/gb-x"))


if __name__ == "__main__":
    unittest.main()
