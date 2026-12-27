"""`fetch` route: license consumed only once, stage visible to status/guidance, and the inspect CLI.

The file of the route goes to the private cache, license and marker are written before the cut,
a retry reuses them; status never suggests `inspect`, or a preview with a range, for a source that
only delivers at fetch; extension of the routed image; a single limit; and
`inspect --candidate/--url` in the CLI.
"""

import json
import os
import shlex
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import _isolation  # noqa: F401  (import side effect: defines GB_HOME)  # pylint: disable=unused-import
from _cli import run_cli
from _media import skip_unless_ffmpeg, synth_image, synth_video
from _plugin_pins import pin_plugins
from _posix import effective_uid
from test_sdk_loader import MANIFEST, LoaderTestCase

from getbrolls import acquisition, cli, commands, http
from getbrolls.cli import build_parser
from getbrolls.guidance import next_action
from getbrolls.ledger import Ledger
from getbrolls.runtime import OperationError

ROUTE_MANIFEST = {**MANIFEST, "contributes": {"providers": ["demo"], "routes": ["demo"]}}

FETCH_PLUGIN = """
import os
import shutil
from pathlib import Path

from getbrolls.sdk import ProviderCapabilities, RouteResult

KIND = "video"
TARGET = "v.mp4"


class Source:
    name = "demo"
    capabilities = ProviderCapabilities(search=True, url_hosts=("demo.example",), route="demo")

    def __init__(self, api):
        self.api = api

    def item(self):
        item = self.api.candidate("demo", "1", "Demo", "https://demo.example/v/1")
        item["preview"]["embed_url"] = "https://demo.example/embed/1"  # something for the person to see
        item["media"]["kind"] = KIND
        if KIND == "video":
            item["media"]["duration_s"] = float(os.environ.get("DEMO_DURATION", "30"))
        return item

    def search(self, query, limit, media):
        return [self.item()]

    def resolve(self, url):
        return self.item()

    def refresh(self, item):
        return item


class Licensed:
    name = "demo"
    stage = "fetch"

    def prepare(self, item, workdir):
        with Path(os.environ["DEMO_CALLS"]).open("a", encoding="utf-8") as calls:
            calls.write(item["id"] + "\\n")
        target = workdir / TARGET
        shutil.copyfile(os.environ["DEMO_SOURCE"], target)
        return RouteResult(target, "Standard License #42")


def register(api):
    api.provider(Source(api))
    api.route(Licensed())
"""

# The route leaves a plain folder (not a git object) with no permission at all inside
# the workdir. force_rmtree must clean that up in the `finally` of plugin_source without
# raising; otherwise the fetch becomes INTERNAL_ERROR even with the file already verified.
LOCKED_DIR_FETCH_PLUGIN = FETCH_PLUGIN.replace(
    '        return RouteResult(target, "Standard License #42")',
    '        (workdir / "locked").mkdir(mode=0)\n        return RouteResult(target, "Standard License #42")',
)
assert LOCKED_DIR_FETCH_PLUGIN != FETCH_PLUGIN


def image_plugin(target):
    """The same `fetch` route, delivering a photo with the name `target`."""
    code = FETCH_PLUGIN.replace('KIND = "video"', 'KIND = "image"').replace('TARGET = "v.mp4"', f"TARGET = {target!r}")
    assert code != FETCH_PLUGIN
    return code


@skip_unless_ffmpeg
class FetchRouteCase(LoaderTestCase):
    @classmethod
    def setUpClass(cls):
        # The life cycle covers the whole test (or class); the cleanup is already done through addCleanup/tearDownClass.
        cls._media = tempfile.TemporaryDirectory()  # pylint: disable=consider-using-with
        cls.video = Path(cls._media.name) / "source.mp4"
        synth_video(cls.video, duration=3)
        cls.image = Path(cls._media.name) / "photo.png"
        synth_image(cls.image)
        # PPM decodes in FFmpeg, but it has no known photo signature.
        cls.ppm = Path(cls._media.name) / "photo.ppm"
        synth_image(cls.ppm)
        cls.tif = Path(cls._media.name) / "photo.tif"
        synth_image(cls.tif)

    @classmethod
    def tearDownClass(cls):
        cls._media.cleanup()

    def setUp(self):
        super().setUp()
        self.project = Path(tempfile.mkdtemp(prefix="gb-project-"))
        self.addCleanup(shutil.rmtree, self.project, ignore_errors=True)
        self.calls = self.project.parent / (self.project.name + "-calls.txt")
        self.addCleanup(self.calls.unlink, missing_ok=True)
        self.env = None

    def enable(self, code=FETCH_PLUGIN, source=None, duration="30"):
        self.install(ROUTE_MANIFEST, code=code)
        pin_plugins("demo")
        self.env = {
            "GB_HOME": str(self.home),
            "GB_PLUGINS": "demo",
            "DEMO_SOURCE": str(source or self.video),
            "DEMO_CALLS": str(self.calls),
            "DEMO_DURATION": duration,
        }
        patcher = patch.dict(os.environ, self.env)
        patcher.start()
        self.addCleanup(patcher.stop)

    def gb(self, *args):
        return cli.main([args[0], "--project", str(self.project), *args[1:]])

    def calls_made(self):
        return self.calls.read_text(encoding="utf-8").splitlines() if self.calls.exists() else []

    def manifest_item(self, ident):
        data = json.loads((self.project / "brolls" / "manifest.json").read_text(encoding="utf-8"))
        return next(item for item in data["items"] if item["id"] == ident)

    def approve_range(self, ident, start, end):
        self.gb("preview", "--candidate", ident, "--start", str(start), "--end", str(end), "--reference-only")
        self.gb("approve", "--candidate", ident, "--by", "reviewer", "--statement", "you can use this one")
        self.gb("permit", "--candidate", ident, "--evidence", "Annual plan of the Demo account")


@skip_unless_ffmpeg
class LicenseConsumedOnceTests(FetchRouteCase):
    def test_failed_cut_keeps_the_license_and_retry_never_calls_the_route_again(self):
        self.enable()
        ident = self.gb("search", "--provider", "demo", "--query", "sea")["items"][0]["id"]
        self.approve_range(ident, 10, 15)
        for _attempt in range(2):
            with self.assertRaises(OperationError) as caught:
                self.gb("fetch", "--candidate", ident)
            self.assertIn("the real duration is shorter", str(caught.exception))
            self.assertEqual(["demo:1"], self.calls_made())
            stored = self.manifest_item(ident)
            self.assertEqual(
                1, stored["rights"]["evidence"].count("License recorded by the plugin demo: Standard License #42")
            )
            self.assertIsInstance(stored["acquisition"].get("route_consumed_at"), str)
        self.approve_range(ident, 0, 2)
        done = self.gb("fetch", "--candidate", ident)
        self.assertTrue(done["output"]["verified"])
        self.assertEqual(["demo:1"], self.calls_made())
        self.assertEqual(
            1, done["rights"]["evidence"].count("License recorded by the plugin demo: Standard License #42")
        )
        self.assertEqual([], sorted((self.project / ".getbrolls-sources").glob("plugin-demo-*")))
        self.assertEqual([], sorted((self.project / "brolls" / "previews").glob("download-*")))

    def test_a_license_stored_in_portuguese_by_an_older_version_is_not_added_again_in_english(self):
        self.enable()
        ident = self.gb("search", "--provider", "demo", "--query", "sea")["items"][0]["id"]
        self.approve_range(ident, 10, 15)
        with self.assertRaises(OperationError):
            self.gb("fetch", "--candidate", ident)
        english = "License recorded by the plugin demo: Standard License #42"
        portuguese = "Licença registrada pelo plugin demo: Standard License #42"
        manifest = self.project / "brolls" / "manifest.json"
        text = manifest.read_text(encoding="utf-8")
        self.assertEqual(1, text.count(english))
        manifest.write_text(text.replace(english, portuguese), encoding="utf-8")
        with self.assertRaises(OperationError):
            self.gb("fetch", "--candidate", ident)
        evidence = self.manifest_item(ident)["rights"]["evidence"]
        self.assertEqual(1, evidence.count(portuguese))
        self.assertNotIn(english, evidence)
        self.assertEqual(["demo:1"], self.calls_made())

    def test_fetch_cache_is_never_used_as_a_preview_source(self):
        self.enable()
        ident = self.gb("search", "--provider", "demo", "--query", "sea")["items"][0]["id"]
        self.approve_range(ident, 0, 2)
        self.gb("fetch", "--candidate", ident)
        with self.assertRaises(OperationError) as caught:
            self.gb("preview", "--candidate", ident, "--start", "0", "--end", "1")
        self.assertIn("--reference-only", str(caught.exception))


@skip_unless_ffmpeg
class RoutedImageExtensionTests(FetchRouteCase):
    def image_plugin(self, target):
        return image_plugin(target)

    def test_image_with_unrecognized_content_is_refused(self):
        self.enable(self.image_plugin("photo.jpg"), source=self.ppm)
        ident = self.gb("search", "--provider", "demo", "--query", "sea")["items"][0]["id"]
        self.gb("preview", "--candidate", ident, "--reference-only")
        self.gb("approve", "--candidate", ident, "--by", "reviewer", "--statement", "you can use this one")
        self.gb("permit", "--candidate", ident, "--evidence", "Annual plan of the Demo account")
        with self.assertRaises(OperationError) as caught:
            self.gb("fetch", "--candidate", ident)
        self.assertIn(".jpg", str(caught.exception))
        self.assertEqual([], sorted((self.project / "brolls" / "clips").glob("*")))

    def test_unrecognized_content_does_not_call_the_route_again_on_retry(self):
        """The route already ran and returned a verified file; the refusal for the
        format cannot cost the license again on each retry: the cache and the
        license were already written before that check."""
        self.enable(self.image_plugin("photo.jpg"), source=self.ppm)
        ident = self.gb("search", "--provider", "demo", "--query", "sea")["items"][0]["id"]
        self.gb("preview", "--candidate", ident, "--reference-only")
        self.gb("approve", "--candidate", ident, "--by", "reviewer", "--statement", "you can use this one")
        self.gb("permit", "--candidate", ident, "--evidence", "Annual plan of the Demo account")
        for _attempt in range(2):
            with self.assertRaises(OperationError) as caught:
                self.gb("fetch", "--candidate", ident)
            self.assertIn(".jpg", str(caught.exception))
        self.assertEqual(["demo:1"], self.calls_made())  # the route ran only once
        stored = self.manifest_item(ident)
        self.assertEqual(
            1, stored["rights"]["evidence"].count("License recorded by the plugin demo: Standard License #42")
        )
        self.assertIsInstance(stored["acquisition"].get("route_consumed_at"), str)
        self.assertEqual([], sorted((self.project / "brolls" / "clips").glob("*")))

    def test_listed_image_extension_is_kept(self):
        self.enable(self.image_plugin("photo.PNG"), source=self.image)
        ident = self.gb("search", "--provider", "demo", "--query", "sea")["items"][0]["id"]
        self.gb("preview", "--candidate", ident, "--reference-only")
        self.gb("approve", "--candidate", ident, "--by", "reviewer", "--statement", "you can use this one")
        self.gb("permit", "--candidate", ident, "--evidence", "Annual plan of the Demo account")
        done = self.gb("fetch", "--candidate", ident)
        self.assertTrue(done["output"]["path"].endswith(".png"))

    def collect(self, target, source):
        self.enable(self.image_plugin(target), source=source)
        ident = self.gb("search", "--provider", "demo", "--query", "sea")["items"][0]["id"]
        self.gb("preview", "--candidate", ident, "--reference-only")
        self.gb("approve", "--candidate", ident, "--by", "reviewer", "--statement", "you can use this one")
        self.gb("permit", "--candidate", ident, "--evidence", "Annual plan of the Demo account")
        return self.gb("fetch", "--candidate", ident)

    def test_extension_comes_from_the_content_not_the_plugin_file_name(self):
        done = self.collect("photo.jpg", self.image)
        self.assertTrue(done["output"]["path"].endswith(".png"))

    def test_tiff_is_accepted(self):
        done = self.collect("photo.tif", self.tif)
        self.assertTrue(done["output"]["path"].endswith(".tif"))

    def test_preview_stage_photo_is_cached_and_collected_by_its_content(self):
        """Photo route with `stage="preview"`: the static preview (`prepare_image_source`)
        keeps the photo in the cache with the extension of its content, and `fetch` takes it to `clips/`."""
        code = self.image_plugin("photo.jpg").replace('stage = "fetch"', 'stage = "preview"')
        self.enable(code, source=self.image)
        ident = self.gb("search", "--provider", "demo", "--query", "sea")["items"][0]["id"]
        self.gb("preview", "--candidate", ident)
        stored = self.manifest_item(ident)
        self.assertEqual(".png", Path(stored["local_path"]).suffix)
        self.gb("approve", "--candidate", ident, "--by", "reviewer", "--statement", "you can use this one")
        self.gb("permit", "--candidate", ident, "--evidence", "Annual plan of the Demo account")
        done = self.gb("fetch", "--candidate", ident)
        self.assertTrue(done["output"]["path"].endswith(".png"))
        self.assertEqual(["demo:1"], self.calls_made())


@skip_unless_ffmpeg
@unittest.skipIf(os.name == "nt", "the walk by fd (func=os.open) of force_rmtree is POSIX-only")
@unittest.skipIf(hasattr(os, "geteuid") and effective_uid() == 0, "root ignores write permission")
class LockedWorkdirCleanupTests(FetchRouteCase):
    """The route leaves `workdir/locked` (mode 0) behind. force_rmtree
    (called in the `finally` of `plugin_source`) cannot raise TypeError: the
    file had already been moved to the cache before the cleanup, so an
    INTERNAL_ERROR here would lose `_save_index` and the route would never run
    (the cache already exists), or the license marker would never be written."""

    def test_a_permission_locked_leftover_in_the_workdir_does_not_cause_internal_error(self):
        self.enable(LOCKED_DIR_FETCH_PLUGIN)
        ident = self.gb("search", "--provider", "demo", "--query", "sea")["items"][0]["id"]
        self.approve_range(ident, 0, 2)
        done = self.gb("fetch", "--candidate", ident)
        self.assertTrue(done["output"]["verified"])
        self.assertEqual(["demo:1"], self.calls_made())  # the route ran only once
        self.assertEqual(
            1, done["rights"]["evidence"].count("License recorded by the plugin demo: Standard License #42")
        )
        self.assertIsInstance(self.manifest_item(ident)["acquisition"].get("route_consumed_at"), str)
        # workdir (and the `locked` folder inside it) are clean: nothing is left in .getbrolls-sources/
        self.assertEqual([], sorted((self.project / ".getbrolls-sources").glob("plugin-demo-*")))

        # `verify` checks the same cached file again without calling the route again.
        again = self.gb("verify")
        self.assertEqual(1, again["count"])
        self.assertEqual(["demo:1"], self.calls_made())
        self.assertTrue(self.manifest_item(ident)["output"]["verified"])


class FetchStageGuidanceTests(FetchRouteCase):
    """`status`/`guidance` suggest `preview --reference-only`, never `inspect` or a preview with a range."""

    def test_candidate_carries_the_fetch_stage_and_guidance_recommends_reference_only(self):

        self.enable(duration="0")
        item = self.gb("search", "--provider", "demo", "--query", "sea")["items"][0]
        stored = self.manifest_item(item["id"])
        self.assertEqual("fetch", stored["preview"].get("route_stage"))
        items = Ledger(self.project).data["items"]
        self.assertEqual([], commands._uninspected(items))
        self.assertEqual([item["id"]], commands._reference_only(items))
        state = {
            "project": str(self.project),
            "counts": {"candidates": 1, "previews": 0, "approved": 0, "permitted": 0, "delivered": 0, "verified": 0},
            "format_pending": 0,
            "brief": {"beats": 1, "covered": 1, "missing": [], "conflicts": []},
            "review_page": False,
            "rights_mode": "per_item_evidence",
            "candidates": commands._step_candidates(items),
            "duration_unknown": len(commands._uninspected(items)),
            "inspect_candidate": None,
            "reference_only": commands._reference_only(items),
        }
        action = next_action(state)
        self.assertEqual("preview", action["step"])
        self.assertIn("--reference-only", action["command"])
        parsed = build_parser().parse_args(shlex.split(action["command"])[2:])
        self.assertTrue(parsed.reference_only)
        self.assertEqual(item["id"], parsed.candidate)

    def test_fetch_stage_photo_reference_preview_has_no_range(self):

        self.enable(image_plugin("photo.png"), source=self.image)
        item = self.gb("search", "--provider", "demo", "--query", "sea")["items"][0]
        items = Ledger(self.project).data["items"]
        state = {
            "project": str(self.project),
            "counts": {"candidates": 1, "previews": 0, "approved": 0, "permitted": 0, "delivered": 0, "verified": 0},
            "format_pending": 0,
            "brief": {"beats": 1, "covered": 1, "missing": [], "conflicts": []},
            "review_page": False,
            "rights_mode": "per_item_evidence",
            "candidates": commands._step_candidates(items),
            "duration_unknown": len(commands._uninspected(items)),
            "inspect_candidate": None,
            "reference_only": commands._reference_only(items),
            "preview_image": commands._preview_is_image(items),
        }
        action = next_action(state)
        self.assertEqual("preview", action["step"])
        self.assertNotIn("--start", action["command"])
        parsed = build_parser().parse_args(shlex.split(action["command"])[2:])
        self.assertTrue(parsed.reference_only)
        self.assertEqual(item["id"], parsed.candidate)
        # The suggested command really works on a photo.
        self.gb("preview", "--candidate", item["id"], "--reference-only")
        self.assertEqual([], self.calls_made())

    def test_fetch_stage_message_for_a_photo_has_no_range(self):
        self.enable(image_plugin("photo.png"), source=self.image)
        ident = self.gb("search", "--provider", "demo", "--query", "sea")["items"][0]["id"]
        with self.assertRaises(OperationError) as caught:
            self.gb("preview", "--candidate", ident)
        msg = str(caught.exception)
        self.assertIn(f"preview --candidate {ident} --reference-only", msg)
        self.assertNotIn("--start", msg)
        self.assertEqual([], self.calls_made())
        video = acquisition.fetch_stage_message({"id": "demo:1", "provider": "demo", "media": {"kind": "video"}})
        self.assertIn("--start START --end END --reference-only", video)

    def test_route_stage_survives_a_new_segment(self):
        self.enable()
        ident = self.gb("search", "--provider", "demo", "--query", "sea")["items"][0]["id"]
        self.gb("preview", "--candidate", ident, "--start", "0", "--end", "2", "--reference-only")
        self.gb("preview", "--candidate", ident, "--start", "1", "--end", "3", "--reference-only")
        self.assertEqual("fetch", self.manifest_item(ident)["preview"].get("route_stage"))

    def test_status_summary_do_never_suggests_inspect(self):
        self.enable(duration="0")
        self.gb("search", "--provider", "demo", "--query", "sea")
        status = run_cli("status", project=self.project, env=self.env)
        self.assertNotIn(" inspect ", status["summary"]["do"]["command"] or "")


class InspectCliTests(FetchRouteCase):
    """`inspect --candidate` and `inspect --url` refuse the fetch route before running the plugin."""

    def test_inspect_candidate_and_url_are_refused_without_calling_the_plugin(self):
        self.enable()
        ident = self.gb("search", "--provider", "demo", "--query", "sea")["items"][0]["id"]
        for args in (("--candidate", ident), ("--url", "https://demo.example/v/1")):
            with self.subTest(args=args):
                err = run_cli("inspect", *args, project=self.project, expect=1, env=self.env)
                self.assertIn("--reference-only", err["error"])
        self.assertEqual([], self.calls_made())


class SingleCapTests(LoaderTestCase):
    def test_route_cap_is_the_download_cap(self):
        self.assertEqual(http.DOWNLOAD_MAX_BYTES, acquisition.ROUTE_MAX_BYTES)
        self.assertNotIn("512 * 1024 * 1024", Path(acquisition.__file__).read_text(encoding="utf-8"))
