"""Journey from the script to the export: rules → roteiro → human review → sync → B-roll collection → export.

The exporter is a minimal local plugin (`demo_export`); the real HyperFrames has its own test. What counts here is
the person's path and the refusals along it: without human review, with the script changed after it, with the plugin
off. Each refusal writes nothing to `exports/`, and repeating the command after the fix works.
"""

import unittest

# The skill's personal folder goes to a temp dir: no test touches ~/.getbrolls.
import _isolation  # noqa: F401  (import side effect: defines GB_HOME)  # pylint: disable=unused-import
from _journeys import BRIEF, JourneyCase, brief_with, install_plugin, write_brief
from _media import skip_unless_ffmpeg, synth_video

CLIP = "demo:1:shot:c02"
# One accented line on purpose: it has to reach the export unchanged.
ROTEIRO = (
    '---\ntype: roteiro\ngenero: reels\ntema: "sea"\n---\n\n'
    "## Hook\n[A-ROLL]\nThe sea was calm.\n\n"
    "## Turn\n[BROLL: calm sea at dawn]\nEntão o céu fechou.\n"
)
EXPORTER = """
from getbrolls.sdk import ExportResult, MediaRequest


def export(plan, options):
    speech = "\\n".join(scene["speech_clean"] for scene in plan["scenes"]) + "\\n"
    media = [
        MediaRequest(media_id, "assets/" + media_id.replace(":", "-") + row["ext"])
        for media_id, row in plan["media"].items()
        if row["available"]
    ]
    return ExportResult(files={"index.html": speech}, media=media, notes=["note from the demo"])


def resolve(kind, name):
    return None


def register(api):
    api.exporter("demo_export", export, "Test exporter")
    api.resolver("demo_export_media", resolve, ["sfx", "musica"])
"""
EXPORTER_MANIFEST = {
    "id": "demo_export",
    "name": "Demo export",
    "version": "0.1.0",
    "sdk_api": 1,
    "requires_getbrolls": ">=2.5,<2.7",
    "entry": "plugin.py",
    "contributes": {"exporters": ["demo_export"], "resolvers": ["demo_export_media"]},
    "permissions": {"network": [], "env": [], "paths": []},
}


@skip_unless_ffmpeg
class RoteiroToExportJourney(JourneyCase):
    def setUp(self):
        super().setUp()
        self.enable_demo()
        self.gb("init-rules", "--format", "reels")
        video = {**BRIEF["video"], "delivery": {"format": "reels", "duration_s": 45, "platform": None}}
        write_brief(self.project, brief_with(video=video, beats=[]))
        (self.project / "ROTEIRO.md").write_text(ROTEIRO, encoding="utf-8")

    def export(self, *extra, expect=0):
        return self.gb("export", "--to", "demo_export", *extra, expect=expect)

    def reviewed_and_synced(self):
        sha = self.gb("roteiro", "--action", "check")["review"]["sha256"]
        self.gb(
            "roteiro", "--action", "review", "--by", "reviewer", "--statement", "approved, go ahead", "--expect", sha
        )
        return self.gb("roteiro", "--action", "sync")

    def install_exporter(self, enable=True):
        install_plugin(self.home, EXPORTER_MANIFEST, EXPORTER)
        if enable:
            self.gb("plugins", "--action", "enable", "--id", "demo_export", "--yes", project=False)

    def exports(self):
        folder = self.project / "exports"
        return sorted(p.relative_to(folder).as_posix() for p in folder.rglob("*")) if folder.exists() else []

    def test_the_reviewed_script_with_a_collected_clip_becomes_a_numbered_export(self):
        # Without human review nothing moves: export refuses and does not create the folder.
        unreviewed = self.export(expect=1)
        self.assertEqual("INVALID_DATA", unreviewed["error_code"])
        self.assertIn("human review", unreviewed["error"])
        self.assertEqual([], self.exports())
        # sync requires the review too: it refuses and writes nothing to BRIEF.md.
        brief_before = (self.project / "BRIEF.md").read_bytes()
        no_sync = self.gb("roteiro", "--action", "sync", expect=1)
        self.assertIn("human review", no_sync["error"])
        self.assertEqual(brief_before, (self.project / "BRIEF.md").read_bytes())
        synced = self.reviewed_and_synced()
        self.assertEqual(["c02"], synced["new"])
        self.assertEqual(["ROTEIRO.md", "BRIEF.md", "brolls/roteiro-state.json"], synced["written"])
        # Plugin still off: it refuses, and the fix is what the message says to do.
        self.install_exporter(enable=False)
        refused = self.export(expect=1)
        self.assertIn("disabled", refused["error"])
        self.assertIn("plugins --action enable --id demo_export", refused["error"])
        self.assertEqual([], self.exports())
        self.gb("plugins", "--action", "enable", "--id", "demo_export", "--yes", project=False)
        # Dry run: it shows what it would do and writes nothing; the warning says that the B-roll clip is missing.
        dry = self.export("--dry-run")
        self.assertTrue(dry["dry_run"])
        self.assertIn("c02: B-roll without a collected clip (beat c02)", dry["warnings"])
        self.assertEqual([], self.exports())
        # B-roll of beat c02 collected by the common path, and the A-ROLL recording.
        found = self.search("calm sea", "c02")
        self.assertEqual(CLIP, found["items"][0]["id"])
        fetched = self.collect(CLIP, start=0, end=3)
        self.gb("deliver")
        (self.project / "aroll").mkdir()
        synth_video(self.project / "aroll" / "c01.mp4", size="160x284", duration=2)
        out = self.export()
        self.assertEqual(
            ("demo_export", "exports/demo_export/001", "001", True, False),
            (out["exporter"], out["out"], out["number"], out["latest"], out["dry_run"]),
        )
        self.assertEqual(["index.html"], out["files"])
        self.assertEqual(["Note from the plugin demo_export: note from the demo"], out["notes"])
        self.assertNotIn("c02: B-roll without a collected clip (beat c02)", out["warnings"])
        folder = self.project / out["out"]
        self.assertEqual(
            "The sea was calm.\nEntão o céu fechou.\n", (folder / "index.html").read_text(encoding="utf-8")
        )
        self.assertEqual("001\n", (folder.parent / "LATEST").read_text(encoding="utf-8"))
        clip = self.project / "brolls" / fetched["output"]["path"]
        copied = {row["dest"] for row in out["media"]}
        self.assertIn("assets/clip-demo-1-shot-c02.mp4", copied)
        self.assertEqual(clip.read_bytes(), (folder / "assets/clip-demo-1-shot-c02.mp4").read_bytes())
        self.assertIn("assets/aroll-c01.mp4", copied)
        # A new export is a new folder; the first one stays as it was.
        first = (folder / "index.html").read_bytes()
        again = self.export()
        self.assertEqual("002", again["number"])
        self.assertEqual(first, (folder / "index.html").read_bytes())
        self.assertEqual("002\n", (folder.parent / "LATEST").read_text(encoding="utf-8"))

    def test_editing_the_script_after_the_review_blocks_export_until_it_is_reviewed_again(self):
        self.reviewed_and_synced()
        self.install_exporter()
        self.assertEqual("001", self.export()["number"])
        exported = self.exports()
        text = (self.project / "ROTEIRO.md").read_text(encoding="utf-8")
        (self.project / "ROTEIRO.md").write_text(text.replace("calm.", "too calm."), encoding="utf-8")
        blocked = self.export(expect=1)
        self.assertIn("changed after the review", blocked["error"])
        self.assertEqual(exported, self.exports())
        self.reviewed_and_synced()
        second = self.export()
        self.assertEqual("002", second["number"])
        self.assertIn("too calm.", (self.project / second["out"] / "index.html").read_text(encoding="utf-8"))

    def test_an_exporter_that_was_never_installed_is_refused_by_name(self):
        self.reviewed_and_synced()
        error = self.export(expect=1)
        self.assertEqual("INVALID_DATA", error["error_code"])
        self.assertIn("demo_export", error["error"])
        self.assertEqual([], self.exports())
        self.install_exporter()
        self.assertEqual("001", self.export()["number"])


if __name__ == "__main__":
    unittest.main()
