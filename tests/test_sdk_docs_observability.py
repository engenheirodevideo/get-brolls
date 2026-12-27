"""Documentation and observability of the SDK."""

import dataclasses
import os
import re
import unittest
from unittest.mock import patch

import _isolation  # noqa: F401  (import effect: sets GB_HOME)  # pylint: disable=unused-import
from _paths import ROOT
from _plugin_pins import pin_plugins
from test_sdk_loader import LoaderTestCase
from test_sdk_routes_contracts import ROUTE_MANIFEST, route_code

from getbrolls.commands import PLUGIN_PROBLEM_STATUSES
from getbrolls.media import SNIFFED_IMAGE_SUFFIXES
from getbrolls.sdk.api import PluginApi
from getbrolls.sdk.contracts import AnalysisAccess, ProviderCapabilities
from getbrolls.sdk.registry import get_registry

SDK_DOC = ROOT / "docs" / "SDK.md"
# `logs.event(_log, logging.X, "name"…)`, `logs.refusal(_log, "name"…)` and `logs.timed(_log, "name"…)`.
_EVENT_CALL = re.compile(r'logs\.(?:event|refusal|timed)\(\s*\w+,\s*(?:logging\.[A-Z]+,\s*)?"([a-z_]+)"')
_PLUGIN_FAMILIES = ("plugin_", "marketplace_", "git_")


def sdk_log_events():
    """Every plugin, marketplace and git source event that the SDK code logs."""
    found = set()
    for path in (ROOT / "scripts" / "getbrolls" / "sdk").rglob("*.py"):
        found.update(_EVENT_CALL.findall(path.read_text(encoding="utf-8")))
    return {name for name in found if name.startswith(_PLUGIN_FAMILIES)}


class PluginLoadedLogTests(LoaderTestCase):
    def test_plugin_loaded_counts_routes_and_commands(self):
        self.install(ROUTE_MANIFEST, code=route_code())
        pin_plugins("demo")
        with patch.dict(os.environ, {"GB_PLUGINS": "demo"}), self.assertLogs("getbrolls.sdk", level="INFO") as cm:
            get_registry()
        line = next(entry for entry in cm.output if "event=plugin_loaded" in entry)
        self.assertIn("routes=1", line)
        self.assertIn("commands=1", line)


class SdkDocTests(unittest.TestCase):
    """Every SDK behavior that a plugin author needs to know is written in SDK.md."""

    def test_sdk_doc_covers_plugin_behaviors(self):
        text = SDK_DOC.read_text(encoding="utf-8")
        for marker in (
            "keep_signed=True",  # signed download_url (Envato)
            "PluginError",  # the only exception whose text reaches the person
            "never goes to the cache",  # a plugin response stays out of the disk cache
            "C:\\",  # refused roots
            "nested version control folder",
            "dont_write_bytecode",
            "time limit",  # no timeout on plugin calls
            "GIT_SSL_CAINFO",
            "route_consumed_at",
            "preview.route_stage",
            "rights.evidence",
            "auditable declaration, not a sandbox",  # project_write runs in-process
        ):
            with self.subTest(marker=marker):
                self.assertIn(marker, text)
        self.assertNotRegex(text, r"(?i)signed\s+URL\s+inside\s+the\s+JSON\s+(?:is\s+(?:removed|dropped)|disappears)\.")

    def test_sdk_doc_lists_every_plugin_marketplace_and_git_log_event(self):
        """A new plugin, marketplace or git source event only goes into the code together with its name in SDK.md."""
        text = SDK_DOC.read_text(encoding="utf-8")
        events = sdk_log_events()
        self.assertGreater(len(events), 30)
        self.assertIn("$GB_HOME/logs/getbrolls.log", text)
        for name in sorted(events):
            with self.subTest(event=name):
                self.assertIn(f"`{name}`", text)

    def test_sdk_doc_follows_the_code(self):
        """The list comes from the code, not from a sentence of the document itself: accepted photo
        extension, field of `ProviderCapabilities`, method of `PluginApi` and plugin status.
        What changes in the code and not in SDK.md breaks here."""

        text = SDK_DOC.read_text(encoding="utf-8")
        expected = [f"`{suffix}`" for suffix in SNIFFED_IMAGE_SUFFIXES]
        expected += [f"| `{field.name}` |" for field in dataclasses.fields(ProviderCapabilities)]
        expected += [f"`api.{name}" for name in dir(PluginApi) if not name.startswith("_")]
        expected += [
            f"`ctx.analysis.{name}("
            for name in dir(AnalysisAccess)
            if not name.startswith("_") and callable(getattr(AnalysisAccess, name))
        ]
        expected += [f"`{status}`" for status in ("disabled", "enabled", *PLUGIN_PROBLEM_STATUSES)]
        for marker in expected:
            with self.subTest(marker=marker):
                self.assertIn(marker, text)


if __name__ == "__main__":
    unittest.main()
