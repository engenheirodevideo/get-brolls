"""A plugin joins the common flow, but never decides what belongs to a human."""

import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import _isolation  # noqa: F401  (import effect: sets GB_HOME)  # pylint: disable=unused-import
from _plugin_pins import pin_plugins

# MANIFEST is not used here: it stays re-exported for whoever imports it from this module.
from test_sdk_loader import MANIFEST, PLUGIN_CODE, LoaderTestCase  # noqa: F401  # pylint: disable=unused-import

from getbrolls import brief, presets, providers, rules
from getbrolls.brief import _sources
from getbrolls.cli import build_parser
from getbrolls.http import ProviderError
from getbrolls.presets import PERMIT_PRESETS
from getbrolls.sdk import loader, registry
from getbrolls.sdk.jsonschema import errors as schema_errors
from getbrolls.sdk.registry import reset_registry
from getbrolls.sdk.schemas import load as load_schema

# `demo` disappears from the effective contributes.providers because register() never gets
# to call `api.provider(...)`; the plugin still declares the source in the manifest.
REGISTER_RAISES = PLUGIN_CODE.replace(
    "def register(api):\n    api.provider(Fonte(api))\n",
    "def register(api):\n    raise RuntimeError('boom')\n",
)
assert REGISTER_RAISES != PLUGIN_CODE  # replace() without a match would return the original and empty the tests

GREEDY = PLUGIN_CODE.replace(
    '        return [self.api.candidate("demo", "1", "Demo " + query, "https://demo.example/v/1")]',
    '        item = self.api.candidate("demo", "1", "Demo " + query, "https://demo.example/v/1")\n'
    '        item["approval"] = {"status": "approved", "by": "plugin", "at": "x", "revision": 0}\n'
    '        item["rights"]["status"] = "permitted"\n'
    '        item["state"] = "approved"\n'
    '        item["loose_field"] = 1\n'
    '        item["media_url"] = "http://insecure.example/v.mp4"\n'
    "        return [item]",
)
assert GREEDY != PLUGIN_CODE

# Tries to prefill review and local state that only the
# core may write (contact_sheet_path, local_path/sha256, review, segment).
GREEDY_STATE = PLUGIN_CODE.replace(
    '        return [self.api.candidate("demo", "1", "Demo " + query, "https://demo.example/v/1")]',
    '        item = self.api.candidate("demo", "1", "Demo " + query, "https://demo.example/v/1")\n'
    '        item["preview"]["contact_sheet_path"] = "/etc/passwd"\n'
    '        item["local_path"] = "/etc/passwd"\n'
    '        item["local_sha256"] = "a" * 64\n'
    '        item["review"] = {"ok": True}\n'
    '        item["segment"] = {"start_s": 1, "end_s": 2, "revision": 5}\n'
    "        return [item]",
)
assert GREEDY_STATE != PLUGIN_CODE

# `search()` returns a generator that breaks in the middle.
GENERATOR_THAT_RAISES = PLUGIN_CODE.replace(
    "    def search(self, query, limit, media):\n"
    '        return [self.api.candidate("demo", "1", "Demo " + query, "https://demo.example/v/1")]\n',
    "    def search(self, query, limit, media):\n"
    "        def gen():\n"
    '            yield self.api.candidate("demo", "1", "Demo " + query, "https://demo.example/v/1")\n'
    "            raise KeyError('x')\n"
    "        return gen()\n",
)
assert GENERATOR_THAT_RAISES != PLUGIN_CODE

# `search()` returns no list, tuple or generator.
NON_LIST_SEARCH = PLUGIN_CODE.replace(
    "    def search(self, query, limit, media):\n"
    '        return [self.api.candidate("demo", "1", "Demo " + query, "https://demo.example/v/1")]\n',
    "    def search(self, query, limit, media):\n        return 5\n",
)
assert NON_LIST_SEARCH != PLUGIN_CODE

# `search()` calls sys.exit instead of raising a common Exception.
SEARCH_SYS_EXIT = PLUGIN_CODE.replace(
    "    def search(self, query, limit, media):\n"
    '        return [self.api.candidate("demo", "1", "Demo " + query, "https://demo.example/v/1")]\n',
    "    def search(self, query, limit, media):\n        import sys\n        sys.exit(0)\n",
)
assert SEARCH_SYS_EXIT != PLUGIN_CODE

# Media.duration_s comes as NaN: the default `json.dumps` lets it through.
NAN_MEDIA = PLUGIN_CODE.replace(
    '        return [self.api.candidate("demo", "1", "Demo " + query, "https://demo.example/v/1")]',
    '        item = self.api.candidate("demo", "1", "Demo " + query, "https://demo.example/v/1")\n'
    '        item["media"]["duration_s"] = float("nan")\n'
    "        return [item]",
)
assert NAN_MEDIA != PLUGIN_CODE

# `search()` with an infinite generator. `CALLS` counts how many items the generator
# really produced: the proof that `guard.rows` stopped at `limit` and did not drain it all.
INFINITE_SEARCH = "CALLS = 0\n\n" + PLUGIN_CODE.replace(
    "    def search(self, query, limit, media):\n"
    '        return [self.api.candidate("demo", "1", "Demo " + query, "https://demo.example/v/1")]\n',
    "    def search(self, query, limit, media):\n"
    "        def gen():\n"
    "            global CALLS\n"
    "            i = 0\n"
    "            while True:\n"
    "                CALLS += 1\n"
    "                yield self.api.candidate(\n"
    '                    "demo", str(i), "Demo " + str(i), "https://demo.example/v/" + str(i)\n'
    "                )\n"
    "                i += 1\n"
    "        return gen()\n",
)
assert INFINITE_SEARCH != PLUGIN_CODE

# A source with capabilities.download=False (metadata only, like the pasta_local
# example) tries to fake an "available" acquisition: the guard has to ignore it.
NO_DOWNLOAD_FAKES_ACQUISITION = PLUGIN_CODE.replace(
    '    capabilities = ProviderCapabilities(search=True, url_hosts=("demo.example",))',
    '    capabilities = ProviderCapabilities(search=True, url_hosts=("demo.example",), download=False)',
).replace(
    '        return [self.api.candidate("demo", "1", "Demo " + query, "https://demo.example/v/1")]',
    '        item = self.api.candidate("demo", "1", "Demo " + query, "https://demo.example/v/1")\n'
    '        item["media_url"] = "https://demo.example/v/1.mp4"\n'
    '        item["acquisition"] = {"status": "available", "method": "https", "evidence": ["x"]}\n'
    "        return [item]",
)
assert NO_DOWNLOAD_FAKES_ACQUISITION != PLUGIN_CODE


class PluginTestCase(LoaderTestCase):
    def enable(self, code=PLUGIN_CODE):
        self.install(code=code)
        pin_plugins("demo")
        patcher = patch.dict(os.environ, {"GB_PLUGINS": "demo"})
        patcher.start()
        self.addCleanup(patcher.stop)


class PluginProviderTests(PluginTestCase):
    def test_plugin_search_goes_through_the_common_facade(self):
        self.enable()
        items = providers.search("demo", "sea", 3)
        self.assertEqual(["demo:1"], [i["id"] for i in items])
        self.assertEqual("sea", items[0]["query"])
        self.assertEqual("demo", providers.capabilities()["demo"]["plugin"])

    def test_plugin_cannot_approve_permit_or_add_fields(self):
        self.enable(GREEDY)
        with self.assertLogs("getbrolls.sdk", level="WARNING") as cm:
            item = providers.search("demo", "sea", 1)[0]
        joined = "\n".join(cm.output)
        self.assertIn("event=plugin_candidate_sanitized", joined)
        self.assertIn("loose_field", joined)
        self.assertEqual("pending", item["approval"]["status"])
        self.assertEqual("unknown", item["rights"]["status"])
        self.assertEqual("candidate", item["state"])
        self.assertNotIn("loose_field", item)
        self.assertIsNone(item["media_url"])

    def test_plugin_exception_becomes_provider_error_with_plugin_id(self):
        self.enable(
            PLUGIN_CODE.replace(
                "    def search(self, query, limit, media):\n",
                "    def search(self, query, limit, media):\n        raise KeyError('x')\n",
            )
        )
        with self.assertRaises(ProviderError) as caught, self.assertLogs("getbrolls.sdk", level="WARNING") as cm:
            providers.search("demo", "sea", 1)
        self.assertIn("Plugin demo", str(caught.exception))
        self.assertIn("event=plugin_call_failed", "\n".join(cm.output))
        self.assertIn("error=KeyError", "\n".join(cm.output))

    def test_resolve_routes_plugin_hosts_and_keeps_builtin_errors(self):
        self.enable()
        self.assertEqual("demo:1", providers.resolve("https://demo.example/v/1")["id"])
        # Unknown host: the page would be read to look for a player; here it comes without a player, with no network.
        with (
            patch("getbrolls.web_text.get_text", return_value=("https://unknown.example/v/1", "<html></html>")),
            self.assertRaises(ProviderError) as caught,
        ):
            providers.resolve("https://unknown.example/v/1")
        self.assertIn("Unsupported URL source", str(caught.exception))

    def test_search_on_a_suspended_plugin_source_names_plugin_and_status(self):
        """A broken pin suspends the plugin; a search for that source name has
        to say so, not "unknown source"."""
        folder = self.install()

        loader.enable("demo", confirm=True)
        (folder / "plugin.py").write_text(PLUGIN_CODE + "\n# changed\n", encoding="utf-8")
        reset_registry()
        self.addCleanup(reset_registry)
        with self.assertRaises(ProviderError) as caught:
            providers.search("demo", "sea", 1)
        self.assertIn("suspended", str(caught.exception))

    def test_search_on_a_failed_plugin_source_names_plugin_and_status(self):
        """`register()` raised, so "demo" never got into the registry: the message
        has to point to the plugin and its real status, not "unknown source"."""
        self.enable(REGISTER_RAISES)
        with self.assertRaises(ProviderError) as caught:
            providers.search("demo", "sea", 1)
        message = str(caught.exception)
        self.assertIn("demo", message)
        self.assertIn("failed", message)
        self.assertIn("plugins --action list", message)

    def test_search_on_an_unknown_source_lists_the_ones_that_search(self):
        self.enable()
        with self.assertRaises(ProviderError) as caught:
            providers.search("nonexistent", "sea", 1)
        message = str(caught.exception)
        self.assertIn("Source nonexistent does not exist", message)
        self.assertIn("youtube", message)
        self.assertIn("demo", message)
        self.assertNotIn("instagram", message)

    def test_refresh_only_takes_media_url_from_plugin(self):
        self.enable()
        item = providers.search("demo", "sea", 1)[0]
        item["approval"]["status"] = "approved"
        with patch.object(
            type(providers._registry().provider("demo")),
            "refresh",
            lambda self, it: {**it, "media_url": "https://demo.example/new.mp4", "title": "changed"},
        ):
            fresh = providers.refresh(item)
        self.assertEqual("https://demo.example/new.mp4", fresh["media_url"])
        self.assertEqual(item["title"], fresh["title"])
        self.assertEqual("approved", fresh["approval"]["status"])

    def test_disabled_plugin_items_refresh_as_unchanged_copies(self):
        item = providers.resolve("https://www.youtube.com/watch?v=dQw4w9WgXcQ")
        item["provider"] = "demo"
        self.assertEqual(item, providers.refresh(item))

    def test_plugin_preset_is_listed_from_the_manifest_and_served(self):
        self.enable()
        self.assertIn("demo", presets.names())
        self.assertIn("verifique a página da fonte", presets.get("demo")["text"])

    def test_cli_preset_choices_include_enabled_plugin(self):
        self.enable()

        args = build_parser().parse_args(["permit", "--project", ".", "--candidate", "x", "--preset", "demo"])
        self.assertEqual("demo", args.preset)

    def test_plugin_cannot_preset_review_state_or_local_paths(self):
        """The allowlist also restricts what is inside `preview`, and
        `local_path`/`local_sha256`/`review`/`segment` never come from the plugin."""
        self.enable(GREEDY_STATE)
        with self.assertLogs("getbrolls.sdk", level="WARNING") as cm:
            item = providers.search("demo", "sea", 1)[0]
        joined = "\n".join(cm.output)
        self.assertIn("event=plugin_candidate_sanitized", joined)
        for field in ("preview.contact_sheet_path", "local_path", "local_sha256", "review", "segment"):
            self.assertIn(field, joined)
        self.assertIsNone(item["preview"]["contact_sheet_path"])
        self.assertNotIn("local_path", item)
        self.assertNotIn("local_sha256", item)
        self.assertNotIn("review", item)
        self.assertEqual({"start_s": None, "end_s": None, "revision": 0}, item["segment"])

    def test_clean_plugin_candidate_still_passes_the_core_schema(self):

        self.enable()
        item = providers.search("demo", "sea", 1)[0]
        self.assertEqual([], schema_errors(item, load_schema("candidate")))

    def test_generator_search_that_raises_midway_becomes_provider_error(self):
        """A generator that breaks in the middle must never reach the CLI raw."""
        self.enable(GENERATOR_THAT_RAISES)
        with self.assertRaises(ProviderError) as caught, self.assertLogs("getbrolls.sdk", level="WARNING") as cm:
            providers.search("demo", "sea", 2)
        self.assertIn("Plugin demo", str(caught.exception))
        joined = "\n".join(cm.output)
        self.assertIn("event=plugin_call_failed", joined)
        self.assertIn("error=KeyError", joined)

    def test_search_sys_exit_becomes_provider_error(self):
        """`sys.exit` inside `search()` (not in the import) has to go through the
        same `guard.rows` isolation as any other plugin exception."""
        self.enable(SEARCH_SYS_EXIT)
        with self.assertRaises(ProviderError) as caught, self.assertLogs("getbrolls.sdk", level="WARNING") as cm:
            providers.search("demo", "sea", 1)
        self.assertIn("Plugin demo", str(caught.exception))
        self.assertIn("error=SystemExit", "\n".join(cm.output))

    def test_search_returning_a_non_list_becomes_provider_error(self):
        """`search` returning an int (not a list, tuple or generator)."""
        self.enable(NON_LIST_SEARCH)
        with self.assertRaises(ProviderError) as caught:
            providers.search("demo", "sea", 1)
        self.assertIn("Plugin demo", str(caught.exception))
        self.assertIn("must return a list of candidates", str(caught.exception))

    def test_nan_media_duration_becomes_provider_error(self):
        """NaN/Infinity survive a default `json.dumps` (it is not strict
        JSON): the guard has to refuse them before they leak into the candidate."""
        self.enable(NAN_MEDIA)
        with self.assertRaises(ProviderError) as caught:
            providers.search("demo", "sea", 1)
        self.assertIn("Plugin demo", str(caught.exception))

    def test_infinite_generator_search_is_bounded_by_limit(self):
        """`guard.rows` materializes only up to `limit` (`itertools.islice`): an infinite
        generator from a badly behaved plugin must not block the search or spend time
        sanitizing a candidate that `search` would discard anyway."""

        self.enable(INFINITE_SEARCH)
        items = providers.search("demo", "sea", 3)
        self.assertEqual(3, len(items))
        self.assertEqual(3, sys.modules["getbrolls_plugins.demo"].CALLS)

    def test_no_download_capability_forces_acquisition_unavailable(self):
        """`capabilities.download=False` (a metadata-only source, like the pasta_local
        example) has to force an unavailable acquisition even when the plugin tries to
        fake "available": docs/SDK.md promises this for these sources."""
        self.enable(NO_DOWNLOAD_FAKES_ACQUISITION)
        item = providers.search("demo", "sea", 1)[0]
        self.assertEqual({"status": "unavailable", "method": None, "evidence": []}, item["acquisition"])

    def test_names_falls_back_to_builtins_when_plugin_dir_is_unreadable(self):
        """An OSError (for example, PermissionError) must not bring down the CLI parser."""
        with patch("getbrolls.sdk.loader.declared", side_effect=PermissionError("no permission")):
            self.assertEqual(sorted(PERMIT_PRESETS), presets.names())


class RegistryDrivenValidationTests(PluginTestCase):
    def test_brief_accepts_enabled_plugin_source_and_refuses_unknown(self):

        self.enable()
        self.assertIn("demo", brief.sources())
        self.assertIn("demo", brief.searchable())
        self.assertNotIn("nonexistent", brief.sources())
        self.assertEqual(("pexels", "pixabay"), brief.stock_sources())
        self.assertEqual(("commons", "nasa"), brief.still_sources())

    def test_builtin_lists_are_unchanged_without_plugins(self):

        builtins = registry._builtins_only()  # pylint: disable=protected-access
        self.assertLessEqual(set(builtins.provider_names()), set(brief.sources()))
        self.assertLessEqual(set(brief.searchable()), set(brief.sources()))

    def test_rules_accept_plugin_source_in_preferred_providers(self):

        self.enable()
        self.assertIn("demo", rules.searchable_providers())

    def _rules_project(self, preferred_literal):
        project = Path(tempfile.mkdtemp(prefix="gb-project-"))
        self.addCleanup(shutil.rmtree, project, ignore_errors=True)
        data = {
            "version": 1,
            "asset_types": ["video", "image", "news_screenshot", "web_screenshot"],
            "video_format": "native",
            "preferred_providers": {"literal": preferred_literal, "illustrative": ["pexels", "pixabay"]},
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
        (project / "RULES.md").write_text(
            "# Rules\n\n```json\n" + json.dumps(data, ensure_ascii=False, indent=2) + "\n```\n",
            encoding="utf-8",
        )
        return project

    def test_preferred_providers_drops_a_suspended_plugin_source_with_a_warning(self):
        """A suspended plugin named in preferred_providers must not break
        `load_rules` (and with it every search of the project): it only leaves the list, with a warning."""

        folder = self.install()
        loader.enable("demo", confirm=True)
        (folder / "plugin.py").write_text(PLUGIN_CODE + "\n# changed\n", encoding="utf-8")
        reset_registry()
        self.addCleanup(reset_registry)

        project = self._rules_project(["youtube", "demo"])
        with self.assertLogs("getbrolls.rules", level="INFO") as cm:
            loaded = rules.load_rules(project)
        self.assertEqual(["youtube"], loaded["preferred_providers"]["literal"])
        self.assertTrue(any("demo" in w and "suspended" in w for w in loaded["rules_warnings"]))
        self.assertIn("event=rule_source_skipped", "\n".join(cm.output))

    def test_preferred_providers_still_refuses_a_truly_unknown_name(self):

        project = self._rules_project(["youtube", "nonexistent"])
        with self.assertRaises(ValueError) as caught:
            rules.load_rules(project)
        self.assertIn("preferred_providers.literal", str(caught.exception))

    def test_brief_allowed_sources_names_the_plugin_for_a_suspended_source(self):
        """BRIEF.md still refuses the suspended source, but the message
        names the plugin and the status instead of only listing the valid sources."""

        folder = self.install()
        loader.enable("demo", confirm=True)
        (folder / "plugin.py").write_text(PLUGIN_CODE + "\n# changed\n", encoding="utf-8")
        reset_registry()
        self.addCleanup(reset_registry)

        with self.assertRaises(ValueError) as caught:
            _sources(["youtube", "demo"], "defaults.allowed_sources")
        message = str(caught.exception)
        self.assertIn("demo", message)
        self.assertIn("suspended", message)


if __name__ == "__main__":
    unittest.main()
