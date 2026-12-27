"""SDK UX: what the person and the agent read names the command that works; leftover secret names."""

import argparse
import json
import os
import re
import tempfile
from argparse import Namespace
from pathlib import Path
from unittest.mock import patch

import _isolation  # noqa: F401  (import effect: sets GB_HOME)  # pylint: disable=unused-import
from _cli import run_cli
from _media import skip_unless_ffmpeg
from _paths import ROOT
from test_delivery import fetched, project, with_brief
from test_sdk_loader import MANIFEST, PLUGIN_CODE, LoaderTestCase
from test_sdk_route_acquisition import ROUTE_MANIFEST, ROUTE_PLUGIN
from test_sdk_route_fetch import FetchRouteCase

from getbrolls import delivery, inspect_commands, providers, rules
from getbrolls.brief import _sources
from getbrolls.cli import build_parser
from getbrolls.commands import inspect_warnings, provider_error_text
from getbrolls.errors import UnreachableError
from getbrolls.health import live_checks
from getbrolls.http import ProviderError, _scrub
from getbrolls.models import candidate
from getbrolls.rendering import render
from getbrolls.runtime import OperationError, audited
from getbrolls.sdk import install, loader, materialize, plugin_digest
from getbrolls.sdk.registry import get_registry, reset_registry
from getbrolls.sdk.scaffold import README


def _state(home):
    return json.loads((home / "plugins.json").read_text(encoding="utf-8"))


class PinFileMapTests(LoaderTestCase):
    """The pin keeps a per-file map so that the re-enable shows what changed."""

    def test_enable_stores_a_per_file_sha_map_next_to_the_pin(self):
        folder = self.install()
        loader.enable("demo", confirm=True)
        pin = _state(self.home)["enabled"]["demo"]
        self.assertEqual({"getbrolls-plugin.json", "plugin.py"}, set(pin["files"]))
        self.assertEqual(loader.file_digests(folder), pin["files"])
        self.assertEqual(loader.folder_digest(folder), pin["sha256"])

    def test_pin_from_install_path_stores_the_map_too(self):
        folder = self.install()
        loader.pin(MANIFEST, folder, {"source": str(folder), "commit": None})
        self.assertEqual(loader.file_digests(folder), _state(self.home)["enabled"]["demo"]["files"])

    def test_current_pin_without_the_map_stays_valid(self):
        folder = self.install()
        old = {
            "enabled": {
                "demo": {"version": "0.1.0", "sha256": loader.folder_digest(folder), "digest": loader.DIGEST_FORMAT}
            }
        }
        (self.home / "plugins.json").write_text(json.dumps(old), encoding="utf-8")
        self.assertEqual("enabled", loader.inventory()[0]["status"])


class ReenableSuspendedTests(LoaderTestCase):
    """The re-enable of a suspended plugin shows the diff and requires --expect, like install/update."""

    def _suspend(self):
        folder = self.install()
        loader.enable("demo", confirm=True)
        (folder / "plugin.py").write_text(PLUGIN_CODE + "\n# changed\n", encoding="utf-8")
        (folder / "extra.py").write_text("X = 1\n", encoding="utf-8")
        reset_registry()
        self.assertEqual("suspended", loader.inventory()[0]["status"])
        return folder

    def test_preview_lists_added_removed_and_changed_files(self):
        folder = self._suspend()
        preview = loader.enable("demo", confirm=False)
        self.assertFalse(preview["enabled"])
        self.assertEqual(
            {"added": ["extra.py"], "removed": [], "changed": ["plugin.py"]},
            preview["diff"]["files"],
        )
        self.assertEqual(loader.folder_digest(folder), preview["plugin"]["sha256"])
        self.assertIn("--expect", preview["note"])

    def test_yes_alone_is_refused_and_keeps_the_plugin_suspended(self):
        self._suspend()
        with self.assertRaises(ValueError) as caught:
            loader.enable("demo", confirm=True)
        self.assertIn("--expect", str(caught.exception))
        self.assertEqual("suspended", loader.inventory()[0]["status"])

    def test_wrong_expect_is_refused(self):
        self._suspend()
        with self.assertRaises(ValueError) as caught:
            loader.enable("demo", confirm=True, expect="0" * 64)
        self.assertIn("sha256", str(caught.exception))
        self.assertEqual("suspended", loader.inventory()[0]["status"])

    def test_matching_expect_re_pins_with_the_new_map(self):
        folder = self._suspend()
        sha = loader.enable("demo", confirm=False)["plugin"]["sha256"]
        done = loader.enable("demo", confirm=True, expect=sha)
        self.assertTrue(done["enabled"])
        self.assertNotIn("run it again", done["note"])
        self.assertEqual("enabled", loader.inventory()[0]["status"])
        self.assertEqual(loader.file_digests(folder), _state(self.home)["enabled"]["demo"]["files"])

    def test_old_pin_without_the_map_still_requires_expect_and_says_the_diff_is_unknown(self):
        folder = self.install()
        old = {"enabled": {"demo": {"version": "0.1.0", "sha256": "f" * 64}}}
        (self.home / "plugins.json").write_text(json.dumps(old), encoding="utf-8")
        preview = loader.enable("demo", confirm=False)
        self.assertIsNone(preview["diff"]["files"])
        self.assertIn("--expect", preview["note"])
        with self.assertRaises(ValueError):
            loader.enable("demo", confirm=True)
        self.assertTrue(loader.enable("demo", confirm=True, expect=loader.folder_digest(folder))["enabled"])

    def test_cli_enable_accepts_expect(self):
        self._suspend()
        env = {"GB_HOME": str(self.home)}
        preview = run_cli("plugins", "--action", "enable", "--id", "demo", env=env)
        err = run_cli("plugins", "--action", "enable", "--id", "demo", "--yes", expect=2, env=env)
        self.assertIn("--expect", err["error"])
        sha = preview["plugin"]["sha256"]
        done = run_cli("plugins", "--action", "enable", "--id", "demo", "--yes", "--expect", sha, env=env)
        self.assertTrue(done["enabled"])

    def test_first_enable_of_a_never_pinned_plugin_keeps_the_yes_flow(self):
        self.install()
        preview = loader.enable("demo", confirm=False)
        self.assertNotIn("diff", preview)
        self.assertIn("--yes", preview["note"])
        self.assertNotIn("--expect", preview["note"])
        self.assertTrue(loader.enable("demo", confirm=True)["enabled"])

    def test_re_enable_of_an_unchanged_pin_needs_no_expect(self):
        self.install()
        loader.enable("demo", confirm=True)
        self.assertNotIn("diff", loader.enable("demo", confirm=False))
        self.assertTrue(loader.enable("demo", confirm=True)["enabled"])


class NoteTests(LoaderTestCase):
    """The preview gives the command that works; the success does not say to run it again."""

    def _source(self):
        source = self.home / "source" / "demo"
        source.mkdir(parents=True)
        (source / "getbrolls-plugin.json").write_text(json.dumps(MANIFEST), encoding="utf-8")
        (source / "plugin.py").write_text(PLUGIN_CODE, encoding="utf-8")
        return source

    def test_install_preview_names_expect_and_success_does_not_ask_to_rerun(self):

        source = self._source()
        preview = install.install(str(source), confirm=False)
        self.assertIn("--yes --expect", preview["note"])
        self.assertIn("is not a sandbox", preview["note"])
        done = install.install(str(source), confirm=True, expect=preview["plugin"]["sha256"])
        self.assertNotIn("run it again", done["note"].lower())

    def test_update_preview_names_expect_and_success_does_not_ask_to_rerun(self):

        source = self._source()
        sha = install.install(str(source), confirm=False)["plugin"]["sha256"]
        install.install(str(source), confirm=True, expect=sha)
        (source / "plugin.py").write_text(PLUGIN_CODE + "\n# v2\n", encoding="utf-8")
        preview = install.update("demo", confirm=False)
        self.assertIn("--yes --expect", preview["note"])
        done = install.update("demo", confirm=True, expect=preview["plugin"]["sha256"])
        self.assertNotIn("run it again", done["note"].lower())

    def test_enable_success_does_not_ask_to_rerun(self):
        self.install()
        self.assertNotIn("run it again", loader.enable("demo", confirm=True)["note"].lower())


class GbPluginsSelectionTests(LoaderTestCase):
    """A plugin outside GB_PLUGINS says why; the search points to GB_PLUGINS, not to enable."""

    def test_list_row_names_gb_plugins_as_the_reason(self):
        self.install()
        loader.enable("demo", confirm=True)
        for val in ("off", "other"):
            with self.subTest(GB_PLUGINS=val), patch.dict(os.environ, {"GB_PLUGINS": val}):
                row = loader.inventory()[0]
                self.assertEqual("disabled", row["status"])
                self.assertIn("turned off by GB_PLUGINS", row["reason"])

    def test_search_error_points_to_gb_plugins(self):

        self.install()
        loader.enable("demo", confirm=True)
        with patch.dict(os.environ, {"GB_PLUGINS": "off"}):
            reset_registry()
            with self.assertRaises(ProviderError) as caught:
                providers.search("demo", "sea", 1)
        message = str(caught.exception)
        self.assertIn("GB_PLUGINS", message)
        self.assertNotIn("--action enable", message)

    def test_cli_list_under_gb_plugins_off(self):
        self.install()
        loader.enable("demo", confirm=True)  # GB_PLUGINS only filters enabled plugins
        out = run_cli("plugins", "--action", "list", env={"GB_HOME": str(self.home), "GB_PLUGINS": "off"})
        self.assertIn("turned off by GB_PLUGINS", out["plugins"][0]["reason"])


FAILS_WITH_PLUGIN_ERROR = PLUGIN_CODE.replace(
    "def register(api):\n",
    "def register(api):\n    from getbrolls.sdk import PluginError\n\n"
    "    raise PluginError('Configure DEMO_DIR with the folder.')\n",
)
assert FAILS_WITH_PLUGIN_ERROR != PLUGIN_CODE
FAILS_WITH_RUNTIME_ERROR = PLUGIN_CODE.replace(
    "def register(api):\n", "def register(api):\n    raise RuntimeError('x')\n"
)
assert FAILS_WITH_RUNTIME_ERROR != PLUGIN_CODE

RULES_DATA = {
    "version": 1,
    "asset_types": ["video", "image", "news_screenshot", "web_screenshot"],
    "video_format": "native",
    "preferred_providers": {"literal": ["youtube", "demo"], "illustrative": ["pexels", "pixabay"]},
    "preferred_domains": [],
    "blocked_domains": [],
    "editorial_rules": [],
    "copyright": {"mode": "per_item_evidence", "responsible_person": None, "declaration": None},
    "browser": {
        "viewport": "mobile",
        "mobile_width": 390,
        "mobile_height": 844,
        "desktop_width": 1440,
        "desktop_height": 900,
        "full_page": False,
    },
}


class UnavailableSourceMessageTests(LoaderTestCase):
    """No ".." and no "Plugin X: Plugin X:" in the messages of an unavailable source
    (the search, BRIEF.md and RULES.md use the same status sentence)."""

    def _messages(self):

        reset_registry()
        get_registry()  # the built registry is what says "failed" (register() raised)
        with self.assertRaises(ProviderError) as searched:
            providers.search("demo", "sea", 1)
        with self.assertRaises(ValueError) as briefed:
            _sources(["youtube", "demo"], "defaults.allowed_sources")
        project = self.home / "project"
        project.mkdir(exist_ok=True)
        (project / "RULES.md").write_text("# Rules\n\n```json\n" + json.dumps(RULES_DATA) + "\n```\n", encoding="utf-8")
        warned = [w for w in rules.load_rules(project)["rules_warnings"] if "demo" in w]
        self.assertEqual(1, len(warned))
        return [str(searched.exception), str(briefed.exception), warned[0]]

    def _assert_clean(self, messages):
        for message in messages:
            with self.subTest(message=message):
                self.assertNotIn("..", message)
                self.assertNotIn(".;", message)
                self.assertNotIn(": Plugin demo:", message)

    def test_suspended_plugin(self):
        folder = self.install()
        loader.enable("demo", confirm=True)
        (folder / "plugin.py").write_text(PLUGIN_CODE + "\n# changed\n", encoding="utf-8")
        messages = self._messages()
        self.assertIn("suspended", messages[0])
        self._assert_clean(messages)

    def test_failed_plugin_with_a_plugin_error(self):
        self.install(code=FAILS_WITH_PLUGIN_ERROR)
        loader.enable("demo", confirm=True)
        messages = self._messages()
        self.assertIn("failed", messages[0])
        self.assertIn("Configure DEMO_DIR", messages[0])
        self._assert_clean(messages)

    def test_failed_plugin_with_a_generic_exception(self):
        self.install(code=FAILS_WITH_RUNTIME_ERROR)
        loader.enable("demo", confirm=True)
        messages = self._messages()
        self.assertIn("(RuntimeError)", messages[0])
        self._assert_clean(messages)


SEARCH_RAISES_PLUGIN_ERROR = PLUGIN_CODE.replace(
    '        return [self.api.candidate("demo", "1", "Demo " + query, "https://demo.example/v/1")]',
    "        from getbrolls.sdk import PluginError\n\n        raise PluginError('Configure DEMO_DIR with the folder.')",
)
assert SEARCH_RAISES_PLUGIN_ERROR != PLUGIN_CODE


class SearchPluginErrorTests(LoaderTestCase):
    """`search` does not repeat the source name in front of "Plugin <source>: …"."""

    def test_search_error_and_warning_have_a_single_prefix(self):

        self.install(code=SEARCH_RAISES_PLUGIN_ERROR)
        loader.enable("demo", confirm=True)
        project = tempfile.mkdtemp(prefix="gb-project-", dir=self.home)
        env = {"GB_HOME": str(self.home)}
        run_cli("init-rules", "--project", project, env=env)
        err = run_cli("search", "--provider", "demo", "--query", "sea", "--project", project, expect=1, env=env)
        self.assertIn("Plugin demo: Configure DEMO_DIR with the folder.", err["error"])
        self.assertNotIn("demo: Plugin demo:", err["error"])
        self.assertNotIn("demo: Plugin demo:", json.dumps(err["warnings"], ensure_ascii=False))


def _unavailable(name):
    """The error of `providers` for the source `name` of a plugin that is not loaded now."""
    with patch.object(loader, "declared_by", return_value={"id": name, "status": "failed", "reason": None}):
        return providers._source_unavailable_error(name)


class PluginErrorHintTests(LoaderTestCase):
    """A plugin error gets the hint about plugins; a built-in one only the hint that its own error brings."""

    def _message(self, error):

        def boom(_args):
            raise error

        with self.assertRaises(OperationError) as caught:
            audited(Namespace(command="providers", project=None), boom)
        return caught.exception.payload["message"]

    def test_plugin_provider_error_gets_a_plugin_hint(self):

        message = self._message(ProviderError("Plugin my_route: Could not resolve the address of the source"))
        self.assertNotIn("RULES.md", message)
        self.assertIn("Plugin my_route: Could not resolve the address of the source.", message)
        self.assertIn("docs/SDK.md", message)
        self.assertNotIn("..", message)

    def test_plugin_error_already_ending_with_a_period(self):

        message = self._message(ProviderError("Plugin demo: Configure DEMO_DIR with the folder."))
        self.assertNotIn("RULES.md", message)
        self.assertNotIn("..", message)

    def test_unavailable_plugin_source_keeps_its_own_hint_only(self):

        text = "Source demo belongs to the plugin demo, which is failed. Run plugins --action list / doctor."
        self.assertEqual(text, self._message(ProviderError(text)))

    def test_the_message_that_providers_writes_keeps_its_own_hint_only(self):

        error = _unavailable("demo")
        self.assertEqual(str(error), self._message(error))

    def test_a_builtin_message_ends_with_the_hint_of_its_own_error_and_never_with_the_rules(self):

        for error, message in (
            (
                UnreachableError("Could not resolve the address of the source"),
                "Could not resolve the address of the source. Check the link and your connection.",
            ),
            (ProviderError("The limit must be from 1 to 50"), "The limit must be from 1 to 50."),
            (ProviderError("The source did not answer in time."), "The source did not answer in time."),
        ):
            with self.subTest(message):
                self.assertEqual(message, self._message(error))


BUILTIN_LIVE = ("commons", "nasa", "pexels", "pixabay", "youtube")
WITH_MEDIA_URL = PLUGIN_CODE.replace(
    '        return [self.api.candidate("demo", "1", "Demo " + query, "https://demo.example/v/1")]',
    '        item = self.api.candidate("demo", "1", "Demo " + query, "https://demo.example/v/1")\n'
    '        item["media_url"] = "https://demo.example/v/1.mp4"\n'
    '        item["acquisition"] = {"status": "available", "method": "https", "evidence": []}\n'
    "        return [item]",
)
assert WITH_MEDIA_URL != PLUGIN_CODE


class LivePluginChecksTests(LoaderTestCase):
    """`doctor --live` does not mark as "failed" a plugin source that is metadata-only or
    has a route, and shows the (sanitized) message of the PluginError instead of a generic one."""

    def _live(self):

        original = providers.search

        def only_plugins(name, query, limit=8, media="any"):
            return [] if name in BUILTIN_LIVE else original(name, query, limit, media)

        reset_registry()
        with patch.object(providers, "search", only_plugins):
            checks = live_checks()["checks"]
        return {row["provider"]: row for row in checks}

    def test_metadata_only_source_is_search_ok_without_media_url(self):
        self.install()
        loader.enable("demo", confirm=True)
        row = self._live()["demo"]
        self.assertEqual("search_ok", row["status"])
        self.assertEqual("no_media_url (metadata-only source)", row["refresh"])

    def test_route_source_reports_the_route(self):

        self.install(ROUTE_MANIFEST, ROUTE_PLUGIN)
        loader.enable("demo", confirm=True)
        row = self._live()["demo"]
        self.assertEqual("search_ok", row["status"])
        self.assertEqual("route", row["refresh"])

    def test_source_with_media_url_still_refreshes(self):
        self.install(code=WITH_MEDIA_URL)
        loader.enable("demo", confirm=True)
        row = self._live()["demo"]
        self.assertEqual("search_ok", row["status"])
        self.assertEqual("media_url_available", row["refresh"])

    def test_plugin_error_text_reaches_the_detail_sanitized(self):
        self.install(
            code=SEARCH_RAISES_PLUGIN_ERROR.replace("Configure DEMO_DIR", "Configure DEMO_DIR (token=SECRET123)")
        )
        loader.enable("demo", confirm=True)
        row = self._live()["demo"]
        self.assertEqual("failed", row["status"])
        self.assertIn("Configure DEMO_DIR", row["detail"])
        self.assertNotIn("SECRET123", row["detail"])
        self.assertNotIn("Check the configuration", row["detail"])


class DoctorSummaryPluginsTests(LoaderTestCase):
    """The `summary` of doctor names a failed/suspended/invalid plugin."""

    def env(self):
        return {"GB_HOME": str(self.home)}

    def test_failed_and_suspended_plugins_show_in_the_summary(self):
        self.install(code=FAILS_WITH_RUNTIME_ERROR)
        loader.enable("demo", confirm=True)
        other = self.install({**MANIFEST, "id": "other", "contributes": {"providers": ["other"]}}, code="X = 1\n")
        loader.enable("other", confirm=True)
        (other / "plugin.py").write_text("X = 2\n", encoding="utf-8")
        doctor = run_cli("doctor", env=self.env())
        line = doctor["summary"]["plugins"]
        self.assertIn("2", line)
        self.assertIn("demo (failed)", line)
        self.assertIn("other (suspended)", line)

    def test_invalid_plugin_shows_in_the_summary(self):
        (self.home / "plugins" / "broken").mkdir(parents=True)
        doctor = run_cli("doctor", env=self.env())
        self.assertIn("broken (invalid)", doctor["summary"]["plugins"])

    def test_no_summary_line_without_plugins_or_when_all_are_fine(self):
        self.assertNotIn("plugins", run_cli("doctor", env=self.env())["summary"])
        self.install()
        loader.enable("demo", confirm=True)
        self.assertNotIn("plugins", run_cli("doctor", env=self.env())["summary"])


class InspectLocalCopyTests(LoaderTestCase):
    """`inspect` of a source that came through a route does not say "download the whole file (0.0 MB)"."""

    def test_route_copy_is_named_and_small_sizes_use_kb(self):

        found = inspect_warnings({"duration_s": 3.0, "downloaded_bytes": 51 * 1024, "local_copy": "pasta_local"})
        self.assertEqual(["LOCAL_COPY_READ"], [w["code"] for w in found])
        told = found[0]["message"]
        self.assertIn("local copy", told)
        self.assertIn("pasta_local", told)
        self.assertIn("51 KB", told)
        self.assertNotIn("download", told)
        self.assertNotIn("0.0 MB", told)

    def test_route_copy_of_a_big_file_keeps_mb(self):

        found = inspect_warnings({"downloaded_bytes": 3 * 1024 * 1024, "local_copy": "pasta_local"})
        self.assertIn("3.0 MB", found[0]["message"])

    def test_probe_direct_marks_the_route_copy(self):

        item = candidate("demo", "1", "Beach")
        item["acquisition"] = {"status": "available", "method": "plugin:pasta_local", "evidence": []}
        target = self.home / "v.mp4"
        target.write_bytes(b"x" * 2048)
        ledger = type("L", (), {})()
        with (
            patch("getbrolls.acquisition.cache_direct_media", return_value=str(target)),
            patch.object(inspect_commands, "probe", return_value={"duration_s": 3.0}),
        ):
            probe = inspect_commands.probe_direct(ledger, item)
        self.assertEqual("pasta_local", probe["local_copy"])

    def test_builtin_direct_source_is_unchanged(self):

        found = inspect_warnings({"downloaded_bytes": 51 * 1024})
        self.assertIn("download the whole file (0.0 MB)", found[0]["message"])


def _plugin_fetched():

    c = fetched("a", "sunset_on_the_beach")
    c["provider"] = "demo"
    c["id"] = "demo:a"
    c["source_url"] = None
    c["creator"]["name"] = None
    c["acquisition"] = {"status": "available", "method": "plugin:demo", "evidence": []}
    return c


class PluginProvenanceTests(LoaderTestCase):
    """ORIGEM.md/credits.md of a plugin candidate name the plugin and the file."""

    def test_origin_names_the_plugin_and_local_file(self):

        self.install()
        loader.enable("demo", confirm=True)
        lines = delivery.render_origin(_plugin_fetched(), "00-sem-beat.mp4").splitlines()
        self.assertIn("- Source: plugin demo (local file)", lines)
        # Plugin text comes out with its Markdown escaped (the `_` becomes `\_`, and renders the same).
        self.assertIn("- Title at the source: sunset\\_on\\_the\\_beach", lines)

    def test_origin_with_a_public_url_keeps_it_next_to_the_plugin(self):

        self.install()
        c = _plugin_fetched()
        c["source_url"] = "https://demo.example/v/1"
        # A plugin URL comes out with the autolink trigger broken (`https\\://`), and renders the same.
        self.assertIn(
            "- Source: plugin demo (https\\://demo.example/v/1)",
            delivery.render_origin(c, "a.mp4").splitlines(),
        )

    def test_credits_name_the_plugin_and_title(self):

        self.install()
        with tempfile.TemporaryDirectory() as tmp:
            ledger = project(tmp, [_plugin_fetched()])
            render(ledger)
            lines = (ledger.root / "credits.md").read_text(encoding="utf-8").splitlines()
        self.assertIn("- Source: plugin demo (local file)", lines)
        # Plugin text comes out with its Markdown escaped (the `_` becomes `\_`, and renders the same).
        self.assertIn("- Title at the source: sunset\\_on\\_the\\_beach", lines)

    def test_builtin_lines_are_unchanged(self):

        c = fetched("a", "Stage")
        c["source_url"] = None
        self.assertIn("- Source: local original", delivery.render_origin(c, "a.mp4").splitlines())
        with tempfile.TemporaryDirectory() as tmp:
            ledger = project(tmp, [c])
            render(ledger)
            text = (ledger.root / "credits.md").read_text(encoding="utf-8")
        self.assertIn("- Source: local original", text.splitlines())
        self.assertNotIn("Title at the source", text)


class SearchHelpTests(LoaderTestCase):
    """`search --help` names plugin sources and says to run `providers`."""

    def test_provider_help_mentions_plugins_and_providers(self):

        subparsers = next(a for a in build_parser()._actions if isinstance(a, argparse._SubParsersAction))
        search = subparsers.choices["search"]
        provider = next(action for action in search._actions if "--provider" in action.option_strings)
        self.assertIn("plugin", provider.help or "")
        self.assertIn("providers", provider.help or "")


@skip_unless_ffmpeg
class StatusNextAgreesWithDoTests(FetchRouteCase):
    """With a candidate of a `fetch` route, `summary.next` does not contradict `summary.do`."""

    def test_next_says_reference_only_when_do_does(self):

        self.enable(duration="0")
        with_brief(str(self.project))
        # `search --shot` only queries the sources of the beat: the plugin source goes into the list.
        brief = self.project / "BRIEF.md"
        brief.write_text(
            brief.read_text(encoding="utf-8").replace(
                '"allowed_sources": [', '"allowed_sources": [\n        "demo",', 1
            ),
            encoding="utf-8",
        )
        self.gb("search", "--provider", "demo", "--query", "sea", "--shot", "opening")
        summary = run_cli("status", project=self.project, env=self.env)["summary"]
        self.assertEqual("preview", summary["do"]["step"])
        self.assertIn("--reference-only", summary["do"]["command"])
        self.assertIn("--reference-only", summary["next"])
        self.assertNotIn("Generate previews with preview for the candidates that still have no frame", summary["next"])


class StrictScrubResidualNamesTests(LoaderTestCase):
    """`api_token`/`apiToken`, `pwd`, `hmac`, `signing_key` and `encryption_key` are
    dropped by the strict scrub too; pagination keys survive."""

    def test_residual_credential_names_drop(self):

        payload = dict.fromkeys(
            (
                "api_token",
                "apiToken",
                "API-Token",
                "pwd",
                "PWD",
                "hmac",
                "HMAC",
                "signing_key",
                "signingKey",
                "encryption_key",
                "encryptionKey",
            ),
            "SECRET",
        )
        self.assertEqual({}, _scrub(payload, strict=True))

    def test_pagination_and_lookalike_keys_survive(self):

        keep = (
            "next_page_token",
            "nextPageToken",
            "page_token",
            "continuation_token",
            "sort_key",
            "cursor_key",
            "cursor",
            "hmac_algorithm",
            "pwd_policy",
            "signing_key_id",
            "encryption_key_id",
            "api_token_expires_at",
        )
        payload = dict.fromkeys(keep, "v")
        self.assertEqual(payload, _scrub(payload, strict=True))

    def test_builtin_path_is_unchanged(self):

        payload = {"api_token": "v", "pwd": "v", "hmac": "v", "signing_key": "v"}
        self.assertEqual(payload, _scrub(payload))


class PluginsEnvelopeTests(LoaderTestCase):
    """An error in `plugins`/`x` comes out without the recovery_pending hint; no command shows a traceback."""

    def test_plugins_and_x_user_errors_have_no_traceback_or_recovery_hint(self):
        env = {"GB_HOME": str(self.home)}
        for args, code in ((("plugins", "--action", "enable"), 2), (("x", "does_not_exist", "cmd"), 1)):
            with self.subTest(args=args):
                err = run_cli(*args, expect=code, env=env)
                self.assertNotIn("traceback", err)
                self.assertNotIn("hint", err)
                self.assertTrue(err["error"])

    def test_other_commands_never_show_the_traceback(self):
        project = tempfile.mkdtemp(prefix="gb-project-", dir=self.home)
        err = run_cli("inspect", "--url", " ", project=project, expect=1, env={"GB_HOME": str(self.home)})
        # Nothing pending: no recovery hint (it only comes with recovery_pending=true).
        self.assertNotIn("hint", err)
        self.assertNotIn("traceback", err)
        self.assertNotIn("repr", err)
        log = Path(project) / "brolls" / "diagnostics.jsonl"
        event = json.loads(log.read_text(encoding="utf-8").splitlines()[-1])
        self.assertIn("traceback", event)


class DocsGapsTests(LoaderTestCase):
    """What the agent reads first names the command that works."""

    @staticmethod
    def read(relative):

        return (ROOT / relative).read_text(encoding="utf-8")

    def test_skill_names_expect_for_plugin_install_and_suspended_enable(self):
        for relative in ("SKILL.md", "skills/get-brolls/SKILL.md"):
            text = self.read(relative)
            self.assertIn("plugins --yes --expect SHA256", text, relative)
            self.assertIn("suspended plugin", text, relative)

    def test_guide_and_sdk_cover_reenable_gb_plugins_and_live(self):
        for relative in ("docs/GUIDE.md", "docs/SDK.md"):
            text = self.read(relative)
            with self.subTest(relative=relative):
                self.assertIn("turned off by GB_PLUGINS", text)
                self.assertIn("no_media_url (metadata-only source", text)
                self.assertIn('refresh: "route"', text)
                self.assertIn("`diff`", text)
        self.assertIn("`enable` × `install`/`update`", self.read("docs/SDK.md"))

    def test_pasta_local_readme_is_gb_home_aware_and_explains_search_vs_preview(self):
        text = self.read("plugins/examples/pasta_local/README.md")
        self.assertIn("GB_HOME", text)
        self.assertNotIn("cp -r plugins/examples/pasta_local ~/.getbrolls/plugins/", text)
        self.assertIn("the **search works**", text)
        self.assertIn("the **preview is refused**", text)

    def test_scaffold_readme_says_to_run_tests_from_the_plugin_folder(self):

        self.assertIn("current directory", README)

    def test_development_shows_how_to_run_one_test_file(self):
        self.assertIn('discover -s tests -p "test_x.py"', self.read("docs/DEVELOPMENT.md"))


class MessageFollowUpTests(LoaderTestCase):
    """Small text and flow changes in the SDK messages."""

    def env(self):
        return {"GB_HOME": str(self.home)}

    def test_pin_map_is_capped_like_install(self):

        self.assertEqual(materialize.MAX_FILES, plugin_digest.PIN_MAP_MAX_FILES)
        folder = self.install()
        with patch.object(plugin_digest, "PIN_MAP_MAX_FILES", 1):
            loader.enable("demo", confirm=True)
            pin = _state(self.home)["enabled"]["demo"]
            self.assertNotIn("files", pin)
            self.assertTrue(pin["files_omitted"])
            self.assertEqual(loader.folder_digest(folder), pin["sha256"])
            (folder / "plugin.py").write_text(PLUGIN_CODE + "\n# changed\n", encoding="utf-8")
            preview = loader.enable("demo", confirm=False)
        self.assertIsNone(preview["diff"]["files"])
        self.assertIn("many files, diff omitted", preview["diff"]["note"])
        with self.assertRaises(ValueError):
            loader.enable("demo", confirm=True)

    def test_current_folder_over_the_cap_omits_the_diff_too(self):
        folder = self.install()
        loader.enable("demo", confirm=True)
        (folder / "extra.py").write_text("X = 1\n", encoding="utf-8")
        with patch.object(plugin_digest, "PIN_MAP_MAX_FILES", 2):
            preview = loader.enable("demo", confirm=False)
        self.assertIsNone(preview["diff"]["files"])
        self.assertIn("many files, diff omitted", preview["diff"]["note"])

    def test_disable_keeps_the_last_pin_and_a_changed_re_enable_needs_expect(self):
        folder = self.install()
        loader.enable("demo", confirm=True)
        pinned = _state(self.home)["enabled"]["demo"]
        loader.disable("demo")
        state = _state(self.home)
        self.assertNotIn("demo", state["enabled"])
        self.assertEqual(pinned, state["last_pins"]["demo"])
        self.assertEqual("disabled", loader.inventory()[0]["status"])
        (folder / "plugin.py").write_text(PLUGIN_CODE + "\n# changed\n", encoding="utf-8")
        preview = loader.enable("demo", confirm=False)
        self.assertEqual(["plugin.py"], preview["diff"]["files"]["changed"])
        self.assertIn("--expect", preview["note"])
        with self.assertRaises(ValueError):
            loader.enable("demo", confirm=True)
        self.assertTrue(loader.enable("demo", confirm=True, expect=preview["plugin"]["sha256"])["enabled"])
        self.assertNotIn("demo", _state(self.home).get("last_pins", {}))

    def test_disable_then_unchanged_re_enable_keeps_plain_yes(self):
        self.install()
        loader.enable("demo", confirm=True)
        loader.disable("demo")
        preview = loader.enable("demo", confirm=False)
        self.assertNotIn("diff", preview)
        self.assertTrue(loader.enable("demo", confirm=True)["enabled"])

    def test_state_without_last_pins_stays_valid_and_a_bad_one_is_refused(self):
        folder = self.install()
        sha = loader.folder_digest(folder)
        (self.home / "plugins.json").write_text(
            json.dumps({"enabled": {"demo": {"version": "0.1.0", "sha256": sha, "digest": loader.DIGEST_FORMAT}}}),
            encoding="utf-8",
        )
        self.assertEqual("enabled", loader.inventory()[0]["status"])
        (self.home / "plugins.json").write_text(json.dumps({"enabled": {}, "last_pins": {"demo": 1}}), encoding="utf-8")
        with self.assertRaises(ValueError):
            loader.read_state()

    def test_update_of_a_disabled_plugin_refreshes_its_last_pin(self):

        source = self.home / "source" / "demo"
        source.mkdir(parents=True)
        (source / "getbrolls-plugin.json").write_text(json.dumps(MANIFEST), encoding="utf-8")
        (source / "plugin.py").write_text(PLUGIN_CODE, encoding="utf-8")
        install.install(
            str(source), confirm=True, expect=install.install(str(source), confirm=False)["plugin"]["sha256"]
        )
        loader.disable("demo")
        (source / "plugin.py").write_text(PLUGIN_CODE + "\n# v2\n", encoding="utf-8")
        install.update("demo", confirm=True, expect=install.update("demo", confirm=False)["plugin"]["sha256"])
        # The person already approved this content in the update (--expect): turning it back on takes only --yes.
        self.assertNotIn("diff", loader.enable("demo", confirm=False))

    def test_search_does_not_prefix_the_source_name_to_an_unavailable_plugin_message(self):

        for text in (
            "Source pasta_local belongs to the plugin pasta_local, which is suspended. Run plugins --action list.",
            str(_unavailable("pasta_local")),
        ):
            self.assertEqual(text, provider_error_text("pasta_local", text))
        self.assertEqual("youtube: failed", provider_error_text("youtube", "failed"))

    def test_expect_help_mentions_the_suspended_enable(self):

        subparsers = next(a for a in build_parser()._actions if isinstance(a, argparse._SubParsersAction))
        expect = next(a for a in subparsers.choices["plugins"]._actions if "--expect" in a.option_strings)
        self.assertIn("enable", expect.help or "")

    def test_pasta_local_readme_install_steps_install_and_enable_on_a_fresh_gb_home(self):

        text = (ROOT / "plugins/examples/pasta_local/README.md").read_text(encoding="utf-8")
        self.assertNotIn("cp -r", text)
        block = next(b for b in re.findall(r"```sh\n(.*?)```", text, re.DOTALL) if "--action install" in b)
        preview_line, confirm_line = block.strip().splitlines()
        fresh = self.home / "new-home"
        env = {"GB_HOME": str(fresh)}

        def argv(line):
            words = line.replace("<install.data_root>", str(ROOT)).split()
            self.assertEqual("getbrolls", words[0])
            return words[1:]

        preview = run_cli(*argv(preview_line), env=env)
        self.assertFalse(preview["installed"])
        self.assertFalse((fresh / "plugins" / "pasta_local").exists())
        sha = preview["plugin"]["sha256"]
        self.assertIn("--yes --expect <sha256 from the preview>", confirm_line)
        done = run_cli(*argv(confirm_line.replace("<sha256 from the preview>", sha)), env=env)
        self.assertTrue(done["installed"])
        plugins = fresh / "plugins"
        self.assertTrue((plugins / "pasta_local" / "getbrolls-plugin.json").is_file())
        self.assertEqual(
            [plugins / "pasta_local" / "getbrolls-plugin.json"], sorted(plugins.rglob("getbrolls-plugin.json"))
        )
        listed = run_cli("plugins", "--action", "list", env=env)
        self.assertEqual(["enabled"], [row["status"] for row in listed["plugins"] if row["id"] == "pasta_local"])
