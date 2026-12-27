"""Export plan: global time, slots with logical media, voice, captions, layers, injected resolver and fixtures."""

import json
import os
import re
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import _isolation  # noqa: F401  (import effect: sets GB_HOME)  # pylint: disable=unused-import
from _logs import events
from _media import skip_unless_ffmpeg, synth_video
from _paths import ROOT
from _schemas import strict

from getbrolls import (
    analysis,
    assets,
    delivery_sweep,
    export_plan,
    export_voice,
    layout,
    roteiro,
    roteiro_plan,
    runtime,
)
from getbrolls.sdk.exporters import find_local_paths
from getbrolls.sdk.jsonschema import errors

FIXTURES = ROOT / "tests" / "fixtures"
# Closed variant of the published schema: a new field in the plan only passes with the schema updated.
SCHEMA = strict()
PLUGINS = frozenset({"exporter_example", "other"})
UPDATE = os.environ.get("GB_UPDATE_EXPORT_FIXTURES") == "1"
# Fields that change on each run or version: outside the comparison with the fixture.
VOLATILE = ("generated_at", "getbrolls_version")

MIN_ROTEIRO = """---
type: roteiro
genero: reels
tema: "Minimal reels"
---

## Hook <!-- c01 -->
[A-ROLL]
I say the topic.
[SFX: whoosh]
And it finds.

## Problem <!-- c02 -->
[BROLL: full timeline]
Hours cutting.

## Card <!-- c03 -->
[FULL: "Comment BROLL"]
"""

# Hostile input without an HTML element (the script refuses `<` followed by a letter): loose `<`, `>` and `/`.
FULL_ROTEIRO = """---
type: roteiro
genero: reels
tema: "AI <editing> reels"
---

## Hook < script >alert(1)< /script > <!-- c01 -->
[A-ROLL]
I say the topic < /script> and it finds.
[LETTERING: "3x more <3 fast>" | highlight]
Cut and deliver.
[SFX: whoosh]

## Problem <!-- c02 -->
[BROLL: full timeline]
Hours cutting one café video.
[MUSICA: lofi]
[exporter_example:zoom-in: 1.2]
[other:glow]

## Proof <!-- c03 -->
[SPLIT: get-brolls screen | A-ROLL]
It finds, cuts and organizes.
[COMP: chart]

## Pair <!-- c04 -->
[SPLIT: A-ROLL: t2 | A-ROLL]
We both talk.

## Brand <!-- c05 -->
[FULL: seal]
[SFX: pop]

## Card <!-- c06 -->
[FULL: "Comment BROLL"]

## Testimonial <!-- c07 -->
[UGC: woman at the café]
I loved it.

## CTA <!-- c08 -->
[FULL: logo]
Follow for more.
[LETTERING: "Follow"]
"""

SHA256_OF_X = "2d711642b726b04401627ca9fbac32f5c8530fb1903cc4db02258717921a4881"  # what `Project.write` writes
# Fake voice by file name: the real ffprobe runs only in the tests marked with FFmpeg.
PROBES = {
    "c01.MOV": {"duration_s": 5.2, "width": 1080, "height": 1920, "has_audio": True},
    "c01.mov": {"duration_s": 2.5, "width": 1080, "height": 1920, "has_audio": True},
    "c03.mp4": {"duration_s": 4.0, "width": 1080, "height": 1920, "has_audio": True},
    "c04-a-t2.mov": {"duration_s": 3.0, "width": 1080, "height": 1920, "has_audio": True},
    "c04-b.mov": {"duration_s": 3.9, "width": 1080, "height": 1920, "has_audio": False},
}


def fake_probe(path):
    name = Path(path).name
    if name not in PROBES:
        raise ValueError("ffprobe failed")
    return dict(PROBES[name])


def clip(ident, shot, rel, **extra):
    base = {
        "id": ident, "shot": shot, "title": f"Clip {ident}", "provider": ident.split(":")[0],
        "source_url": f"https://example.com/{ident.split(':')[-1]}",
        "output": {"path": rel, "sha256": SHA256_OF_X, "verified": True},
        "output_media": {"duration_s": 4.5, "width": 1080, "height": 1920},
        "approval": {"status": "approved"},
    }  # fmt: skip
    return {**base, **extra}


def fake_resolver(calls):
    def resolve(kind, name, extensions):
        calls.append((kind, name, tuple(extensions)))
        if name == "lofi":
            hit = {
                "path": "/outside/the/plan/lofi.mp3", "store": "exporter_example",
                "license": "media-use bgm [x](http://a)",
                "resolver": "example_media", "st_dev": 1, "st_ino": 2, "st_size": 3,
            }  # fmt: skip
            return hit, []
        return None, [f"Plugin exporter_example: {kind} {name} not found"]

    return resolve


class Project:
    """Synthetic project on disk: script, voice, clips and components."""

    def __init__(self, root):
        self.root = root

    def write(self, relative, data: bytes | str = b"x", mtime_ns=None):
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists():
            path.chmod(0o644)  # writes again even over a clip frozen by an earlier run of this helper
        path.write_bytes(data if isinstance(data, bytes) else data.encode("utf-8"))
        if mtime_ns is not None:
            os.utime(path, ns=(mtime_ns, mtime_ns))
        return path

    def license(self, relative):
        data = {"origem": "freesound", "licenca": "CC0", "credito": Path(relative).stem.title()}
        self.write(Path(relative).with_suffix(".licenca.json"), json.dumps(data))

    def voice(self, relative, words=None):
        self.write(relative, b"voice", mtime_ns=1_000_000_000_000)
        if words is not None:
            sidecar = Path(relative).with_name(Path(relative).stem + ".transcript.json")
            self.write(sidecar, json.dumps(words), mtime_ns=2_000_000_000_000)

    def plan(self, text):
        self.write("ROTEIRO.md", text)
        return roteiro_plan.scene_plan(self.root, roteiro.parse(text, plugins=PLUGINS))


def min_project(root):
    project = Project(root)
    project.voice(
        "aroll/c01.mov", [{"text": "Eu", "start": 0.1, "end": 0.3}, {"text": "digo", "start": 0.3, "end": 0.6}]
    )
    project.write("assets/sfx/whoosh.wav")
    project.license("assets/sfx/whoosh.wav")
    project.write("brolls/clips/c02-pexels-123.mp4").chmod(0o444)  # frozen, as `deliver` leaves it
    items = [clip("pexels:123", "c02", "clips/c02-pexels-123.mp4")]
    return project.plan(MIN_ROTEIRO), items


def full_project(root):
    project = Project(root)
    project.voice(
        "aroll/c01.MOV", [{"text": "Eu", "start": 0.0, "end": 0.4}, {"text": "digo", "start": 0.4, "end": 0.9}]
    )
    project.voice("aroll/c03.mp4")
    project.voice("aroll/c04-a-t2.mov")
    project.voice("aroll/c04-b.mov")
    for name in ("whoosh.wav",):
        project.write(f"assets/sfx/{name}")
        project.license(f"assets/sfx/{name}")
    project.write("assets/marca/seal.png")
    project.license("assets/marca/seal.png")
    for rel in ("c02-a.mp4", "c02-b.mov", "c02-rej.mp4", "c02-unv.mp4"):
        project.write(f"brolls/clips/{rel}").chmod(0o444)  # frozen, as `deliver` leaves it
    rejected = clip("pexels:3", "c02", "clips/c02-rej.mp4", approval={"status": "rejected"})
    unverified = clip("pexels:4", "c02", "clips/c02-unv.mp4")
    unverified["output"]["verified"] = False
    items = [
        clip("pexels:1", "c02", "clips/c02-a.mp4"),
        rejected,
        unverified,
        clip("pixabay:2", "c02", "clips/c02-b.mov", title="Segundo <b>clipe</b>"),
    ]
    return project.plan(FULL_ROTEIRO), items


def build(root, maker, out_dir="exports/exporter_example/003", resolve_media=None):
    plan, items = maker(root)
    with mock.patch.object(export_plan, "probe_voice", fake_probe):
        return export_plan.build(root, plan, items, out_dir, resolve_media=resolve_media)


def stable(plan):
    return {key: value for key, value in plan.items() if key not in VOLATILE}


class ExportPlanTestCase(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="gb-export-plan-"))
        # The clip stays frozen (read-only, as `deliver` leaves it), and Windows does not
        # delete a read-only file: `force_rmtree` gives write permission back first.
        self.addCleanup(runtime.force_rmtree, self.root)

    def full(self, calls=None):
        plan, sources = build(self.root, full_project, resolve_media=fake_resolver([] if calls is None else calls))
        return plan, sources, {s["id"]: s for s in plan["scenes"]}


class TimingAndVoiceTests(ExportPlanTestCase):
    def test_scene_starts_are_cumulative_and_real_voice_wins(self):
        plan, _, scenes = self.full()
        durations = [(s["id"], s["start_s"], s["duration_s"], s["duration_source"]) for s in plan["scenes"]]
        self.assertEqual(("c01", 0.0, 5.2, "aroll"), durations[0])
        self.assertEqual(("c02", 5.2, scenes["c02"]["estimate_s"], "estimate"), durations[1])
        for previous, current in zip(plan["scenes"], plan["scenes"][1:], strict=False):
            self.assertEqual(round(previous["start_s"] + previous["duration_s"], 3), current["start_s"])
        self.assertEqual(round(sum(s["duration_s"] for s in plan["scenes"]), 3), plan["total_s"])
        self.assertEqual("mixed", plan["timing"])

    def test_timing_is_estimate_without_any_voice_file(self):
        plan, items = full_project(self.root)
        shutil.rmtree(self.root / "aroll")
        with mock.patch.object(export_plan, "probe_voice", fake_probe):
            result, _ = export_plan.build(self.root, plan, items, "exports/exporter_example/001")
        self.assertEqual("estimate", result["timing"])

    def test_uppercase_extension_is_lowercased_and_source_is_cloned(self):
        plan, sources, scenes = self.full()
        voice = plan["media"]["aroll:c01"]
        self.assertEqual(
            (".mov", True, True, 5.2), (voice["ext"], voice["available"], voice["has_audio"], voice["duration_s"])
        )
        self.assertEqual(["aroll:c01"], scenes["c01"]["voice_media_ids"])
        self.assertEqual("clone", sources["aroll:c01"]["method"])
        self.assertTrue(sources["aroll:c01"]["path"].endswith("c01.MOV"))

    def test_sidecar_words_are_global_and_other_scenes_estimate(self):
        _, _, scenes = self.full()
        self.assertEqual("transcript", scenes["c01"]["words_source"])
        self.assertEqual(
            [{"text": "Eu", "start": 0.0, "end": 0.4}, {"text": "digo", "start": 0.4, "end": 0.9}],
            scenes["c01"]["words_timed"],
        )
        self.assertEqual(("estimate", None), (scenes["c03"]["words_source"], scenes["c03"]["words_timed"]))

    def test_analysis_transcript_times_a_scene_without_sidecar_and_never_hashes_the_recording(self):
        plan, items = full_project(self.root)
        media_id = analysis.ensure_media(self.root, "aroll/c03.mp4", probe=False)["media_id"]
        spoken = [{"text": "Hello", "start": 0.1, "end": 0.5, "probability": 0.9, "speaker": None}]
        doc = {"status": "done", "reason": None, "language": "en", "text": "Hello", "word_count": 1, "words": spoken}
        producer = {"tool": "whisper_local", "model": None, "version": None}
        analysis.write_component(self.root, media_id, "transcript", doc, producer=producer)
        with (
            mock.patch.object(export_plan, "probe_voice", fake_probe),
            mock.patch.object(analysis.ledger, "digest", wraps=analysis.ledger.digest) as digest,
        ):
            result, _ = export_plan.build(self.root, plan, items, "exports/exporter_example/001")
        # Only the collected clips are compared with their record: a recording can have many gigabytes.
        self.assertEqual({"clips"}, {call.args[0].parent.name for call in digest.call_args_list})
        c03 = {s["id"]: s for s in result["scenes"]}["c03"]
        said = {"text": "Hello", "start": round(c03["start_s"] + 0.1, 3), "end": round(c03["start_s"] + 0.5, 3)}
        self.assertEqual(("transcript", [said]), (c03["words_source"], c03["words_timed"]))
        self.assertEqual([], errors(result, SCHEMA))

    def test_split_with_two_presenters_only_side_a_speaks_and_longest_side_sets_time(self):
        plan, _, scenes = self.full()
        c04 = scenes["c04"]
        self.assertEqual(["aroll:c04-a-t2"], c04["voice_media_ids"])
        self.assertEqual(["aroll:c04-a-t2", "aroll:c04-b"], [s["media_id"] for s in c04["layout"]["slots"]])
        self.assertEqual((3.9, "aroll"), (c04["duration_s"], c04["duration_source"]))
        self.assertIn("c04: two voices in the same scene: only the left side has sound", plan["warnings"])

    def test_missing_presenter_and_missing_narration_are_expected_with_warnings(self):
        plan, _, scenes = self.full()
        self.assertEqual(["aroll:c02"], scenes["c02"]["voice_media_ids"])
        narration = plan["media"]["aroll:c02"]
        self.assertEqual(
            (False, "missing", "aroll/c02.(mp4|mov|m4v)"),
            (narration["available"], narration["problem"], narration["expected"]),
        )
        self.assertIn("c02: script line without a recorded narration (record aroll/c02.mp4|mov|m4v)", plan["warnings"])
        self.assertEqual("missing", plan["media"]["aroll:c07"]["problem"])
        self.assertIn("c07: A-ROLL not recorded (record aroll/c07.(mp4|mov|m4v))", plan["warnings"])
        self.assertEqual([], scenes["c06"]["voice_media_ids"])

    def test_voice_without_audio_track_and_unreadable_and_link(self):
        plan, items = full_project(self.root)
        PROBES["c03.mp4"]["has_audio"] = False
        self.addCleanup(PROBES["c03.mp4"].__setitem__, "has_audio", True)
        (self.root / "aroll" / "c07.mov").write_bytes(b"junk")
        (self.root / "aroll" / "real-c08.mp4").write_bytes(b"x")
        try:
            (self.root / "aroll" / "c08.mp4").symlink_to(self.root / "aroll" / "real-c08.mp4")
        except OSError:
            self.skipTest("this system does not create symlinks")
        text = FULL_ROTEIRO.replace("## CTA <!-- c08 -->\n[FULL: logo]", "## CTA <!-- c08 -->\n[A-ROLL]")
        plan = Project(self.root).plan(text)
        with mock.patch.object(export_plan, "probe_voice", fake_probe):
            result, sources = export_plan.build(self.root, plan, items, "exports/exporter_example/001")
        self.assertIn("c03: aroll/c03.mp4 has no audio track", result["warnings"])
        self.assertEqual("unreadable", result["media"]["aroll:c07"]["problem"])
        self.assertIn("c07: could not read aroll/c07.mov (ffprobe): check the file", result["warnings"])
        self.assertEqual("link", result["media"]["aroll:c08"]["problem"])
        self.assertNotIn("aroll:c08", sources)


class SlotAndClipTests(ExportPlanTestCase):
    def test_broll_takes_first_clip_and_the_rest_as_extras(self):
        plan, sources, scenes = self.full()
        slot = scenes["c02"]["layout"]["slots"][0]
        self.assertEqual(("clip:pexels:1", ["clip:pixabay:2"]), (slot["media_id"], slot["extra_media_ids"]))
        self.assertNotIn("clip:pexels:3", plan["media"])
        self.assertNotIn("clip:pexels:4", plan["media"])
        self.assertEqual(".mov", plan["media"]["clip:pixabay:2"]["ext"])
        self.assertEqual("hardlink", sources["clip:pexels:1"]["method"])
        self.assertEqual("Clip pexels:1 — pexels (https://example.com/1)", plan["media"]["clip:pexels:1"]["credit"])

    def test_writable_clip_is_planned_as_clone_frozen_one_as_hardlink(self):
        """A frozen `brolls/clips/` (as `deliver` leaves it) becomes a hardlink; still writable, clone/copy."""
        plan, items = full_project(self.root)
        clip_path = self.root / "brolls" / "clips" / "c02-a.mp4"
        self.assertEqual("hardlink", self.build(plan, items)[1]["clip:pexels:1"]["method"])
        clip_path.chmod(0o644)
        self.addCleanup(clip_path.chmod, 0o444)
        self.assertEqual("clone", self.build(plan, items)[1]["clip:pexels:1"]["method"])

    def build(self, plan, items):
        with mock.patch.object(export_plan, "probe_voice", fake_probe):
            return export_plan.build(
                self.root, plan, items, "exports/exporter_example/001", resolve_media=fake_resolver([])
            )

    def test_broll_without_clip_is_a_warning_and_no_media(self):
        plan, _, scenes = self.full()
        slots = scenes["c03"]["layout"]["slots"]
        self.assertEqual(("broll", "c03-a", None), (slots[0]["role"], slots[0]["beat_id"], slots[0]["media_id"]))
        self.assertIn("c03: B-roll without a collected clip (beat c03-a)", plan["warnings"])

    def test_vanished_clip_is_kept_as_changed_after_the_good_ones(self):
        plan, items = full_project(self.root)
        # Frozen clip: on Windows, a read-only file only goes away after it is thawed.
        delivery_sweep.thaw_unlink(self.root / "brolls" / "clips" / "c02-a.mp4")
        with mock.patch.object(export_plan, "probe_voice", fake_probe):
            result, _ = export_plan.build(self.root, plan, items, "exports/exporter_example/001")
        slot = result["scenes"][1]["layout"]["slots"][0]
        self.assertEqual(("clip:pixabay:2", ["clip:pexels:1"]), (slot["media_id"], slot["extra_media_ids"]))
        self.assertEqual("changed", result["media"]["clip:pexels:1"]["problem"])
        self.assertIn("c02: clip pexels:1 left out of the export (the file is missing)", result["warnings"])

    def test_clip_outside_clips_folder_or_link_is_refused(self):
        plan, items = full_project(self.root)
        items[0]["output"]["path"] = "../outside.mp4"
        delivery_sweep.thaw_unlink(self.root / "brolls" / "clips" / "c02-b.mov")
        try:
            (self.root / "brolls" / "clips" / "c02-b.mov").symlink_to(self.root / "ROTEIRO.md")
        except OSError:
            self.skipTest("this system does not create symlinks")
        with mock.patch.object(export_plan, "probe_voice", fake_probe):
            result, _ = export_plan.build(self.root, plan, items, "exports/exporter_example/001")
        self.assertIn("c02: clip pexels:1 left out of the export (path outside clips/)", result["warnings"])
        self.assertIn("c02: clip pixabay:2 left out of the export (is a link)", result["warnings"])
        problems = {name: result["media"][name]["problem"] for name in ("clip:pexels:1", "clip:pixabay:2")}
        self.assertEqual({"clip:pexels:1": "changed", "clip:pixabay:2": "link"}, problems)

    def test_retired_beat_clip_is_skipped_with_the_export_event(self):
        plan, items = full_project(self.root)
        brief = {"version": 1, "beats": [{"id": "c02", "target": "x", "retired": True}]}
        (self.root / "BRIEF.md").write_text("```json\n" + json.dumps(brief) + "\n```\n", encoding="utf-8")
        with (
            mock.patch.object(export_plan, "probe_voice", fake_probe),
            mock.patch.object(export_plan.delivery.logs, "event") as event,
        ):
            result, _ = export_plan.build(self.root, plan, items, "exports/exporter_example/001")
        self.assertIsNone(result["scenes"][1]["layout"]["slots"][0]["media_id"])
        names = {call.args[2] for call in event.call_args_list}
        self.assertEqual({"export_skipped"}, names)

    def test_brand_found_pending_and_card(self):
        plan, _, scenes = self.full()
        self.assertEqual("asset:marca:seal", scenes["c05"]["layout"]["slots"][0]["media_id"])
        self.assertEqual(
            ("image", ".png", "Seal — CC0 (freesound)"),
            tuple(plan["media"]["asset:marca:seal"][k] for k in ("kind", "ext", "credit")),
        )
        logo = plan["media"][scenes["c08"]["layout"]["slots"][0]["media_id"]]
        self.assertEqual((False, "missing"), (logo["available"], logo["problem"]))
        self.assertTrue(logo["expected"].startswith("assets/marca/logo."))
        self.assertIn(
            'c08: brand "logo" is pending (put the file in assets/marca/logo.<png|svg|webp|jpg|jpeg|mp4|mov>)',
            plan["warnings"],
        )
        self.assertFalse(any(w.startswith("c05: brand") for w in plan["warnings"]))
        card = scenes["c06"]["layout"]["slots"][0]
        self.assertEqual(("card", "Comment BROLL", None), (card["role"], card["text"], card["media_id"]))

    def test_slots_drop_the_component_index(self):
        _, _, scenes = self.full()
        for scene in scenes.values():
            for slot in scene["layout"]["slots"]:
                self.assertEqual(
                    ["slot", "role", "text", "beat_id", "take", "prompt", "media_id", "extra_media_ids"], list(slot)
                )


class LayoutOneClipTests(ExportPlanTestCase):
    """Layout 1: the clip lives in `broll/`; the old `brolls/clips/` is still valid; the plan does not change shape."""

    def layout_one(self, move=True):
        plan, items = min_project(self.root)
        layout.write_project(self.root, layout.new_project_doc())
        legacy = self.root / "brolls" / "clips" / "c02-pexels-123.mp4"
        if move:
            (self.root / "broll").mkdir()
            legacy.rename(self.root / "broll" / legacy.name)
        return plan, items

    def build_plan(self, plan, items):
        with mock.patch.object(export_plan, "probe_voice", fake_probe):
            return export_plan.build(self.root, plan, items, "exports/exporter_example/001")

    def test_clip_in_broll_is_exported_with_the_same_plan_row(self):
        plan0, items0 = min_project(self.root)
        before, _ = self.build_plan(plan0, items0)
        runtime.force_rmtree(self.root)
        self.root.mkdir()
        plan, items = self.layout_one()
        result, sources = self.build_plan(plan, items)
        self.assertEqual(before["media"]["clip:pexels:123"], result["media"]["clip:pexels:123"])
        self.assertEqual(before["export_version"], result["export_version"])
        self.assertEqual(self.root.resolve() / "broll" / "c02-pexels-123.mp4", Path(sources["clip:pexels:123"]["path"]))
        self.assertEqual("hardlink", sources["clip:pexels:123"]["method"])

    def test_clip_left_in_the_legacy_folder_is_still_exported(self):
        plan, items = self.layout_one(move=False)
        result, sources = self.build_plan(plan, items)
        self.assertTrue(result["media"]["clip:pexels:123"]["available"])
        self.assertEqual(
            self.root.resolve() / "brolls" / "clips" / "c02-pexels-123.mp4", Path(sources["clip:pexels:123"]["path"])
        )

    def test_linked_broll_folder_is_not_followed(self):
        plan, items = self.layout_one()
        outside = Path(tempfile.mkdtemp(prefix="gb-export-outside-"))
        self.addCleanup(runtime.force_rmtree, outside)
        target = outside / "broll"
        shutil.move(self.root / "broll", target)
        try:
            (self.root / "broll").symlink_to(target, target_is_directory=True)
        except OSError:
            self.skipTest("this system does not create symlinks")
        with self.assertLogs("getbrolls", "DEBUG") as cm:
            result, sources = self.build_plan(plan, items)
        # The clip only leaves the plan: the refusal of the folder does not name the code of an error that the
        # CLI does not give.
        refused = events([record.getMessage() for record in cm.records], "layout_refused")
        self.assertEqual({None}, {row["error_code"] for row in refused})
        self.assertEqual(
            (False, "link"),
            (result["media"]["clip:pexels:123"]["available"], result["media"]["clip:pexels:123"]["problem"]),
        )
        self.assertNotIn("clip:pexels:123", sources)
        self.assertIn("c02: clip pexels:123 left out of the export (the folder broll/ is a link)", result["warnings"])

    def test_same_name_in_both_folders_without_a_matching_hash_is_left_out(self):
        plan, items = self.layout_one()
        (self.root / "brolls" / "clips" / "c02-pexels-123.mp4").write_bytes(b"other")
        items[0]["output"]["sha256"] = "ab" * 32
        with self.assertLogs("getbrolls", "DEBUG") as cm:
            result, sources = self.build_plan(plan, items)
        rows = events([record.getMessage() for record in cm.records], "clip_conflict")
        self.assertEqual([None], [row["error_code"] for row in rows])
        self.assertEqual("changed", result["media"]["clip:pexels:123"]["problem"])
        self.assertNotIn("clip:pexels:123", sources)
        self.assertIn(
            "c02: clip pexels:123 left out of the export (the same name in broll/ and in brolls/clips/)",
            result["warnings"],
        )


class LayerTests(ExportPlanTestCase):
    def test_layers_carry_global_time_text_name_and_media(self):
        _, _, scenes = self.full()
        c01 = scenes["c01"]
        lettering, sfx = c01["layers"]
        self.assertEqual(
            ("LETTERING", "3x more <3 fast>", "highlight", None),
            (lettering["kind"], lettering["text"], lettering["name"], lettering["media_id"]),
        )
        # 11 words in the scene (the "script" of < /script> counts), 8 before the layer, real voice of 5.2 s.
        self.assertEqual(11, c01["words"])
        self.assertEqual(round(5.2 * 8 / 11, 3), lettering["at_s"])
        self.assertEqual(
            ("fim", 5.2, "asset:sfx:whoosh", "found"),
            (sfx["anchor"], sfx["at_s"], sfx["media_id"], sfx["component_status"]),
        )
        c05 = scenes["c05"]  # a layer with no line after it: anchor "fim", at the end of the scene
        self.assertEqual(
            ("fim", round(c05["start_s"] + c05["duration_s"], 3)),
            (c05["layers"][0]["anchor"], c05["layers"][0]["at_s"]),
        )
        comp = scenes["c03"]["layers"][0]
        self.assertEqual(
            ("COMP", "chart", None, "pending"),
            (comp["kind"], comp["name"], comp["media_id"], comp["component_status"]),
        )
        follow = scenes["c08"]["layers"][0]
        self.assertEqual(("Follow", None, None), (follow["text"], follow["name"], follow["component_status"]))

    def test_estimate_time_matches_words_per_second(self):
        _, _, scenes = self.full()
        c02 = scenes["c02"]
        self.assertEqual("estimate", c02["duration_source"])
        for placed in (*c02["layers"], *c02["extensions"]):
            self.assertAlmostEqual(c02["start_s"] + placed["word_offset"] / 2.5, placed["at_s"], places=3)

    def test_resolver_is_injected_only_for_pending_sfx_and_music(self):
        calls = []
        plan, sources, scenes = self.full(calls)
        self.assertEqual([("musica", "lofi"), ("sfx", "pop")], [(k, n) for k, n, _ in calls])
        self.assertIn(".mp3", calls[0][2])
        music = scenes["c02"]["layers"][0]
        self.assertEqual("plugin:exporter_example:musica:lofi", music["media_id"])
        row = plan["media"]["plugin:exporter_example:musica:lofi"]
        self.assertEqual(("plugin_store", "exporter_example", ".mp3"), (row["source"], row["store"], row["ext"]))
        self.assertEqual("License reported by the plugin exporter_example: media-use bgm [x](http://a)", row["credit"])
        self.assertEqual(
            ("plugin", 1, 2),
            (
                sources[music["media_id"]]["method"],
                sources[music["media_id"]]["st_dev"],
                sources[music["media_id"]]["st_ino"],
            ),
        )
        # The copy opens the hit again in the roots of this resolver, not in those of another one of the same plugin.
        self.assertEqual(
            ("exporter_example", "example_media"),
            (sources[music["media_id"]]["store"], sources[music["media_id"]]["resolver"]),
        )
        self.assertIsNone(scenes["c05"]["layers"][0]["media_id"])
        self.assertIn("c05: Plugin exporter_example: sfx pop not found", plan["warnings"])
        self.assertIn('c05: SFX "pop" is pending (not found in sfx)', plan["warnings"])

    def test_without_resolver_nothing_from_plugins(self):
        plan, _ = build(self.root, full_project)
        self.assertFalse([m for m in plan["media"] if m.startswith("plugin:")])

    def test_other_plugin_extension_is_a_warning_and_kept(self):
        plan, _, scenes = self.full()
        self.assertEqual(["exporter_example", "other"], [e["plugin"] for e in scenes["c02"]["extensions"]])
        self.assertIn(
            "c02: the directive [other:glow] is not handled by the exporter exporter_example", plan["warnings"]
        )
        self.assertNotIn("zoom-in", " ".join(plan["warnings"]))


class ContractTests(ExportPlanTestCase):
    def test_top_level_shape_and_versions(self):
        plan, _, _ = self.full()
        self.assertEqual(
            ["export_version", "exporter", "out_dir", "generated_at", "getbrolls_version", "plan_version", "meta",
             "total_s", "timing", "scenes", "media", "warnings"],
            list(plan),
        )  # fmt: skip
        self.assertEqual(
            (2, "exporter_example", "exports/exporter_example/003", 3),
            (plan["export_version"], plan["exporter"], plan["out_dir"], plan["plan_version"]),
        )
        self.assertRegex(plan["generated_at"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")

    def test_plan_matches_the_schema_and_refs(self):
        plan, _, _ = self.full()
        self.assertEqual([], errors(plan, SCHEMA))
        self.assertEqual([], export_plan.check_refs(plan))

    def test_check_refs_finds_bad_ids_and_dangling_refs(self):
        plan, _, _ = self.full()
        plan["media"]["clip:with space"] = plan["media"].pop("clip:pixabay:2")
        problems = export_plan.check_refs(plan)
        self.assertIn("the media id does not follow the pattern: 'clip:with space'", problems)
        self.assertIn("c02: the media 'clip:pixabay:2' is not in the table", problems)

    def test_media_id_grammar(self):
        for good in ("clip:pexels:123", "aroll:c01-a-t2", "asset:sfx:my%20track", "plugin:hf:musica:lofi"):
            self.assertTrue(export_plan.valid_media_id(good), good)
        for bad in ("clip:a/b", "aroll:c 1", "asset:x\\y", "other:x", "clip:" + "x" * 200, "clip:\x00"):
            self.assertFalse(export_plan.valid_media_id(bad), bad)
        self.assertEqual("my%20track", export_plan.id_name("My  Track"))

    def test_no_absolute_path_anywhere(self):
        plan, _, _ = self.full()
        raw = json.dumps(plan, ensure_ascii=False)
        for needle in (
            str(self.root),
            str(self.root.resolve()),
            os.environ["GB_HOME"],
            str(Path.home()),
            "/outside/the/plan",
        ):
            self.assertNotIn(needle, raw)
        self.assertIsNone(re.search(r"/Users/|/home/|[A-Za-z]:\\\\", raw))
        # The same detector that the core applies to the result of the exporter (it looks at the keys too).
        self.assertEqual([], find_local_paths(plan))

    def test_out_dir_must_be_a_numbered_export_folder(self):
        plan, items = min_project(self.root)
        for bad in (
            "exports/exporter_example",
            "/abs/exports/exporter_example/001",
            "exports/HF/001",
            "exports/exporter_example/01",
        ):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                export_plan.build(self.root, plan, items, bad)

    def test_same_input_same_plan(self):
        first = stable(build(self.root, full_project, resolve_media=fake_resolver([]))[0])
        second = stable(build(self.root, full_project, resolve_media=fake_resolver([]))[0])
        self.assertEqual(first, second)


class LinkedFolderTests(ExportPlanTestCase):
    """Project folder swapped for an outside link: the export does not follow it; the personal library may be a link."""

    def link_out(self, relative):
        outside = Path(tempfile.mkdtemp(prefix="gb-export-outside-"))
        self.addCleanup(runtime.force_rmtree, outside)
        folder = self.root / relative
        target = outside / folder.name
        shutil.move(folder, target)
        try:
            folder.symlink_to(target, target_is_directory=True)
        except OSError:
            self.skipTest("this system does not create symlinks")
        return target

    def linked(self, relative):
        plan, items = full_project(self.root)
        target = self.link_out(relative)
        with mock.patch.object(export_plan, "probe_voice", fake_probe):
            result, sources = export_plan.build(
                self.root, plan, items, "exports/exporter_example/001", resolve_media=fake_resolver([])
            )
        self.assertEqual([], errors(result, SCHEMA))
        self.assertEqual([], export_plan.check_refs(result))
        for source in sources.values():
            self.assertFalse(Path(source["path"]).is_relative_to(target), source)
        return result, sources

    def assert_link(self, result, sources, media_id):
        row = result["media"][media_id]
        self.assertEqual((False, "link"), (row["available"], row["problem"]), media_id)
        self.assertNotIn(media_id, sources)

    def test_linked_assets_folder_is_not_followed(self):
        result, sources = self.linked("assets")
        self.assert_link(result, sources, "asset:sfx:whoosh")
        self.assert_link(result, sources, "asset:marca:seal")
        self.assertIn(
            "c01: the folder assets/ is a link: the export does not follow links; replace it with the real folder",
            result["warnings"],
        )

    def test_linked_aroll_folder_is_not_followed_nor_its_transcript(self):
        result, sources = self.linked("aroll")
        for media_id in ("aroll:c01", "aroll:c03", "aroll:c04-a-t2", "aroll:c04-b"):
            self.assert_link(result, sources, media_id)
        scenes = {s["id"]: s for s in result["scenes"]}
        self.assertEqual(("estimate", None), (scenes["c01"]["words_source"], scenes["c01"]["words_timed"]))
        self.assertEqual("estimate", result["timing"])
        self.assertIn(
            "c01: the folder aroll/ is a link: the export does not follow links; replace it with the real folder",
            result["warnings"],
        )

    def test_linked_brolls_folder_is_not_followed(self):
        result, sources = self.linked("brolls")
        self.assert_link(result, sources, "clip:pexels:1")
        self.assert_link(result, sources, "clip:pixabay:2")
        self.assertIn("c02: clip pexels:1 left out of the export (the folder brolls/ is a link)", result["warnings"])

    def test_linked_asset_kind_folder_is_not_followed(self):
        result, sources = self.linked("assets/sfx")
        self.assert_link(result, sources, "asset:sfx:whoosh")
        self.assertTrue(result["media"]["asset:marca:seal"]["available"])
        self.assertIn(
            "c01: the folder assets/sfx/ is a link: the export does not follow links; replace it with the real folder",
            result["warnings"],
        )

    def test_linked_clips_folder_is_not_followed(self):
        result, sources = self.linked("brolls/clips")
        self.assert_link(result, sources, "clip:pexels:1")
        self.assertIn(
            "c02: clip pexels:1 left out of the export (the folder brolls/clips/ is a link)", result["warnings"]
        )

    def test_personal_library_may_be_a_link_and_is_cloned(self):
        disk = Path(tempfile.mkdtemp(prefix="gb-export-disk-"))
        home = Path(tempfile.mkdtemp(prefix="gb-export-home-"))
        for folder in (disk, home):
            self.addCleanup(shutil.rmtree, folder, ignore_errors=True)
        (disk / "sfx").mkdir()
        (disk / "sfx" / "pop.wav").write_bytes(b"x")
        try:
            (home / "assets").symlink_to(disk, target_is_directory=True)
        except OSError:
            self.skipTest("this system does not create symlinks")
        with mock.patch.object(assets, "home_dir", return_value=home):
            plan, sources, _ = self.full()
        row = plan["media"]["asset:sfx:pop"]
        self.assertEqual((True, "personal", None), (row["available"], row["origin"], row["problem"]))
        self.assertEqual("clone", sources["asset:sfx:pop"]["method"])


class LongNameTests(ExportPlanTestCase):
    """A long valid name in a non-Latin script does not break the plan; a long id gets a stable hash suffix."""

    CJK = "编辑" * 15  # 30 characters
    GREEK = "αβγδεζηθικ" * 4  # 40 characters

    def test_non_latin_brand_and_sfx_names_fit_the_id_grammar(self):
        project = Project(self.root)
        project.write(f"assets/marca/{self.CJK}.png")
        project.write(f"assets/sfx/{self.GREEK}.wav")
        text = (
            f'---\ntype: roteiro\ngenero: reels\ntema: "x"\n---\n\n'
            f"## Brand <!-- c01 -->\n[FULL: {self.CJK}]\n[SFX: {self.GREEK}]\n"
        )
        plan = project.plan(text)
        with mock.patch.object(export_plan, "probe_voice", fake_probe):
            result, sources = export_plan.build(self.root, plan, [], "exports/exporter_example/001")
        brand, sfx = f"asset:marca:{self.CJK}", f"asset:sfx:{self.GREEK}"
        self.assertEqual(brand, result["scenes"][0]["layout"]["slots"][0]["media_id"])
        self.assertEqual(sfx, result["scenes"][0]["layers"][0]["media_id"])
        self.assertTrue(result["media"][brand]["available"] and result["media"][sfx]["available"])
        self.assertEqual({brand, sfx}, set(sources))
        self.assertEqual([], errors(result, SCHEMA))

    def test_id_name_escapes_only_space_and_percent(self):
        self.assertEqual(self.CJK, export_plan.id_name(self.CJK))
        self.assertEqual("acao%20rapida%2550", export_plan.id_name("Ação  Rápida%50"))

    def test_too_long_id_gets_a_stable_hash_suffix(self):
        prefix = "plugin:" + "s" * 32 + ":musica:"
        name = "a " * 39 + "a"
        other = "a " * 39 + "b"
        first = export_plan.named_id(prefix, name)
        self.assertTrue(export_plan.valid_media_id(first), first)
        self.assertTrue(first.startswith(prefix))
        self.assertEqual(first, export_plan.named_id(prefix, name))
        self.assertNotEqual(first, export_plan.named_id(prefix, other))
        self.assertEqual("asset:sfx:pop", export_plan.named_id("asset:sfx:", "Pop"))


class ResolverHygieneTests(ExportPlanTestCase):
    def test_plugin_warning_paths_are_scrubbed(self):
        # Built at run time: the repository guard refuses a machine path written in the code.
        posix = "/".join(("", "Users", "reviewer", "x"))  # noqa: FLY002 - see the comment above
        windows = "\\".join(("C:", "Users", "reviewer", "a.mp3"))  # noqa: FLY002 - see the comment above
        uri = "file://" + "/".join(("", "home", "reviewer", "a.mp3"))  # noqa: FLY002 - see the comment above

        def resolve(kind, name, extensions):
            text = (
                f"Plugin exporter_example: {kind} {name}: error at {posix}/{name}.mp3, {windows}, ~/lib/a.mp3 and {uri}"
            )
            return None, [text + " (see https://example.com/a)"]

        plan, _ = build(self.root, full_project, resolve_media=resolve)
        raw = json.dumps(plan["warnings"], ensure_ascii=False)
        self.assertNotIn("reviewer", raw)
        self.assertEqual([], find_local_paths(plan))
        self.assertIn("https://example.com/a", raw)
        self.assertIn("<path>", raw)

    def test_resolver_is_called_once_per_kind_and_name(self):
        calls = []
        plan, items = full_project(self.root)
        text = FULL_ROTEIRO.replace('[FULL: "Comment BROLL"]', '[FULL: "Comment BROLL"]\n[SFX: pop]\n[MUSICA: lofi]')
        plan = Project(self.root).plan(text)
        with mock.patch.object(export_plan, "probe_voice", fake_probe):
            result, _ = export_plan.build(
                self.root, plan, items, "exports/exporter_example/001", resolve_media=fake_resolver(calls)
            )
        self.assertEqual([("musica", "lofi"), ("sfx", "pop")], [(k, n) for k, n, _ in calls])
        self.assertEqual(1, sum("sfx pop not found" in w for w in result["warnings"]))
        c06 = next(s for s in result["scenes"] if s["id"] == "c06")
        self.assertEqual([None, "plugin:exporter_example:musica:lofi"], [layer["media_id"] for layer in c06["layers"]])
        self.assertIn('c06: SFX "pop" is pending (not found in sfx)', result["warnings"])


class MissingProbeTests(ExportPlanTestCase):
    def test_missing_ffprobe_is_one_warning_and_every_voice_is_estimated(self):
        plan, items = full_project(self.root)
        with mock.patch.object(export_voice.media.subprocess, "run", side_effect=FileNotFoundError):
            result, sources = export_plan.build(self.root, plan, items, "exports/exporter_example/001")
        self.assertEqual([], errors(result, SCHEMA))
        self.assertEqual(1, result["warnings"].count(export_plan.NO_FFPROBE))
        self.assertEqual(
            "ffprobe not found: install FFmpeg/ffprobe or set GB_FFMPEG_PATH/GB_FFPROBE_PATH; "
            "check with `doctor`; the durations are estimated",
            export_plan.NO_FFPROBE,
        )
        self.assertFalse(any("could not read" in w for w in result["warnings"]), result["warnings"])
        for name in ("aroll:c01", "aroll:c03", "aroll:c04-a-t2", "aroll:c04-b"):
            row = result["media"][name]
            self.assertEqual((False, "no_ffprobe"), (row["available"], row["problem"]), name)
            self.assertNotIn(name, sources)
        self.assertEqual({"estimate"}, {s["duration_source"] for s in result["scenes"]})
        self.assertEqual("missing", result["media"]["aroll:c02"]["problem"])


class CreditTests(ExportPlanTestCase):
    """`credit` is always raw text, from every source: the exporter does the escaping, in its own format."""

    HOSTILE = "T <b>x</b> [l](http://e) *a* www.site"

    def test_every_credit_in_the_plan_is_raw_text(self):
        _, items = full_project(self.root)
        project = Project(self.root)
        project.write("brolls/clips/c02-plug.mp4")
        items.append(clip("myplug:9", "c02", "clips/c02-plug.mp4", title=self.HOSTILE, source_url="https://e.com/[x]"))
        data = {"origem": "library [y](http://b)", "licenca": "CC0", "credito": self.HOSTILE}
        project.write("assets/sfx/whoosh.licenca.json", json.dumps(data))
        plan = project.plan(FULL_ROTEIRO)  # the license goes into the scene plan: read again after the sidecar changed
        with mock.patch.object(export_plan, "probe_voice", fake_probe):
            result, _ = export_plan.build(
                self.root, plan, items, "exports/exporter_example/001", resolve_media=fake_resolver([])
            )
        media = result["media"]
        self.assertEqual(f"{self.HOSTILE} — myplug (https://e.com/[x])", media["clip:myplug:9"]["credit"])
        self.assertEqual("Segundo <b>clipe</b> — pixabay (https://example.com/2)", media["clip:pixabay:2"]["credit"])
        self.assertEqual(f"{self.HOSTILE} — CC0 (library [y](http://b))", media["asset:sfx:whoosh"]["credit"])
        self.assertEqual(
            "License reported by the plugin exporter_example: media-use bgm [x](http://a)",
            media["plugin:exporter_example:musica:lofi"]["credit"],
        )
        self.assertNotIn("\\", json.dumps([row["credit"] for row in media.values()], ensure_ascii=False))

    def test_only_http_and_https_links_enter_the_credit(self):
        _, items = full_project(self.root)
        project = Project(self.root)
        urls = {
            "js": "javascript:alert(1)", "data": "data:text/html,<b>x</b>", "file": "file:///etc/passwd",
            "ftp": "ftp://e.com/x", "http": "http://e.com/x", "https": "HTTPS://e.com/y",
        }  # fmt: skip
        for name, url in urls.items():
            project.write(f"brolls/clips/c02-{name}.mp4")
            items.append(clip(f"myplug:{name}", "c02", f"clips/c02-{name}.mp4", title="T", source_url=url))
        plan = project.plan(FULL_ROTEIRO)
        with mock.patch.object(export_plan, "probe_voice", fake_probe):
            result, _ = export_plan.build(
                self.root, plan, items, "exports/exporter_example/001", resolve_media=fake_resolver([])
            )
        shown = {name: result["media"][f"clip:myplug:{name}"]["credit"] for name in urls}
        for name in ("js", "data", "file", "ftp"):
            with self.subTest(name=name):
                self.assertEqual("T — myplug (link without http/https omitted)", shown[name])
        self.assertEqual("T — myplug (http://e.com/x)", shown["http"])
        self.assertEqual("T — myplug (HTTPS://e.com/y)", shown["https"])


class MetaIdentityTests(ExportPlanTestCase):
    """`meta` names project, client, direction, fps and frame size; only the project id comes filled in."""

    def test_meta_names_the_project_and_reserves_the_rest(self):
        plan, items = min_project(self.root)
        with mock.patch.object(export_plan, "probe_voice", fake_probe):
            result, _ = export_plan.build(
                self.root, plan, items, "exports/exporter_example/001", project_id="id-of-the-project"
            )
        self.assertEqual(
            [
                "aspecto",
                "legenda",
                "duracao_alvo_s",
                "genero",
                "tema",
                "projeto_id",
                "cliente",
                "estilo",
                "fps",
                "canvas",
            ],
            list(result["meta"]),
        )
        meta = result["meta"]
        self.assertEqual(
            ("id-of-the-project", None, None, None, None),
            (meta["projeto_id"], meta["cliente"], meta["estilo"], meta["fps"], meta["canvas"]),
        )
        self.assertEqual([], errors(result, SCHEMA))

    def test_layers_and_scenes_reserve_ref_and_direction(self):
        plan, _, _ = self.full()
        self.assertTrue(any(scene["layers"] for scene in plan["scenes"]))
        for scene in plan["scenes"]:
            self.assertEqual([], scene["direction"])
            self.assertEqual([], [layer for layer in scene["layers"] if layer["ref"] is not None])
            self.assertTrue(all("ref" in layer for layer in scene["layers"]))

    def test_client_and_direction_come_from_the_frontmatter(self):
        project = Project(self.root)
        text = MIN_ROTEIRO.replace(
            'tema: "Minimal reels"', 'tema: "Minimal reels"\ncliente: acme\nestilo: ramp-and-whip'
        )
        with mock.patch.object(export_plan, "probe_voice", fake_probe):
            result, _ = export_plan.build(self.root, project.plan(text), [], "exports/exporter_example/001")
        self.assertEqual(("acme", "ramp-and-whip"), (result["meta"]["cliente"], result["meta"]["estilo"]))
        self.assertEqual(
            [
                "aspecto",
                "legenda",
                "duracao_alvo_s",
                "genero",
                "tema",
                "projeto_id",
                "cliente",
                "estilo",
                "fps",
                "canvas",
            ],
            list(result["meta"]),
        )
        self.assertEqual([], errors(result, SCHEMA))

    def test_without_a_project_id_it_stays_null(self):
        plan, _ = build(self.root, min_project)
        self.assertIsNone(plan["meta"]["projeto_id"])
        self.assertEqual([], errors(plan, SCHEMA))


class FixtureTests(ExportPlanTestCase):
    """The fixtures of the example exporter plugin come out of this builder: frozen, and checked on each run."""

    def check_fixture(self, name, maker, resolve_media=None):
        plan, _ = build(self.root, maker, resolve_media=resolve_media)
        path = FIXTURES / name
        if UPDATE:
            frozen = {**plan, "generated_at": "2026-09-25T18:00:00Z", "getbrolls_version": "2.5.0"}
            path.write_text(json.dumps(frozen, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        fixture = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual([], errors(fixture, SCHEMA))
        self.assertEqual([], export_plan.check_refs(fixture))
        self.assertEqual(stable(fixture), stable(plan), f"run with GB_UPDATE_EXPORT_FIXTURES=1 to regenerate {name}")

    def test_min_fixture_is_what_the_builder_makes(self):
        self.check_fixture("export_plan_min.json", min_project)

    def test_full_fixture_is_what_the_builder_makes(self):
        self.check_fixture("export_plan_full.json", full_project, fake_resolver([]))


class RealVoiceTests(ExportPlanTestCase):
    @skip_unless_ffmpeg
    def test_real_ffprobe_sets_the_duration(self):
        plan, items = min_project(self.root)
        (self.root / "aroll" / "c01.mov").unlink()
        synth_video(self.root / "aroll" / "c01.mov", duration=3)
        result, _ = export_plan.build(self.root, plan, items, "exports/exporter_example/001")
        self.assertAlmostEqual(3.0, result["scenes"][0]["duration_s"], delta=0.15)
        self.assertFalse(result["media"]["aroll:c01"]["has_audio"])
        self.assertEqual("estimate", result["scenes"][0]["words_source"])


if __name__ == "__main__":
    unittest.main()
