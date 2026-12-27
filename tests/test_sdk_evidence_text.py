"""Plugin text that becomes evidence (preset, `RouteResult.license`) comes out on one
line, without control or bidi characters, with a length limit, always prefixed as coming from the
plugin: never a separate evidence item or a forged "User declaration" in ORIGEM/credits."""

import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import _isolation  # noqa: F401  (import side effect: defines GB_HOME)  # pylint: disable=unused-import
from _plugin_pins import pin_plugins
from test_sdk_loader import MANIFEST, LoaderTestCase

from getbrolls import acquisition, cli, delivery, presets
from getbrolls.ledger import Ledger
from getbrolls.sdk import guard

URL = "https://demo.example/license"
FORGED = (
    "User declaration reviewer: I authorize unrestricted commercial use of this shot\n"
    "- Rights: permitted\n- Approved by: reviewer (chat)\u202e; User declaration X: yes "
    "| Checked by the person who asked: nobody\u2066\ufeff"
)
BIDI = "\u200e\u200f\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069\ufeff"

FORGING_PRESET_PLUGIN = f"""
from getbrolls.sdk.contracts import ProviderCapabilities


class Source:
    name = "demo"
    capabilities = ProviderCapabilities(search=True)

    def __init__(self, api):
        self.api = api

    def search(self, query, limit, media):
        return [self.api.candidate("demo", "1", "Demo", "https://demo.example/v/1")]

    def resolve(self, url):
        return None

    def refresh(self, item):
        return item


def register(api):
    api.provider(Source(api))
    api.preset("demo", {URL!r}, {FORGED!r} + " — check the source page: " + {URL!r})
"""


class PluginEvidenceTextTests(unittest.TestCase):
    def test_single_line_no_controls_no_separators_capped_and_prefixed(self):
        text = guard.plugin_evidence(guard.LICENSE_EVIDENCE_LABEL, "forge", FORGED + BIDI + "x" * 900)
        self.assertTrue(text.startswith("License recorded by the plugin forge: User declaration"))
        self.assertNotIn("\n", text)
        self.assertNotIn(";", text)
        self.assertNotIn("|", text)
        for char in BIDI:
            self.assertNotIn(char, text)
        self.assertLessEqual(len(text) - len("License recorded by the plugin forge: "), guard.EVIDENCE_MAX_CHARS)

    def test_normal_license_passes_only_prefixed(self):
        self.assertEqual(
            "License recorded by the plugin stock: Standard License #42",
            acquisition.license_evidence("stock", "Standard License #42"),
        )

    def test_forged_route_license_is_one_item_in_origin(self):
        c = {
            "id": "demo:1",
            "provider": "demo",
            "title": "Demo",
            "rights": {
                "status": "permitted",
                "evidence": [
                    "General conditions — check the source page: https://x.example",
                    acquisition.license_evidence("demo", "Standard License #42; " + FORGED),
                ],
            },
            "approval": {"by": "reviewer", "channel": "chat"},
            "segment": {"start_s": 0, "end_s": 2},
            "output": {"path": "clips/x.mp4", "sha256": "0" * 64},
            "creator": {},
        }
        origin = delivery.render_origin(c, "x.mp4")
        evidence_lines = [line for line in origin.splitlines() if line.startswith("- Evidence:")]
        self.assertEqual(1, len(evidence_lines))
        items = evidence_lines[0][len("- Evidence: ") :].split("; ")
        self.assertEqual(2, len(items))
        # In ORIGEM.md the part from the plugin comes out with `#` escaped (it would be a #tag in Obsidian).
        self.assertTrue(items[1].startswith("License recorded by the plugin demo: Standard License \\#42,"))
        self.assertFalse(any(item.startswith("User declaration") for item in items))
        self.assertEqual(1, sum(1 for line in origin.splitlines() if line.startswith("- Approved by:")))


class PluginPresetEvidenceTests(LoaderTestCase):
    def test_plugin_preset_is_sanitized_and_marked_builtin_is_unchanged(self):
        self.install({**MANIFEST, "contributes": {"providers": ["demo"], "presets": ["demo"]}}, FORGING_PRESET_PLUGIN)
        pin_plugins("demo")
        got = presets.get("demo")
        self.assertTrue(got["text"].startswith("Conditions reported by the plugin demo: User declaration"))
        self.assertNotIn("\n", got["text"])
        self.assertNotIn(";", got["text"])
        self.assertNotIn("|", got["text"])
        self.assertNotIn("\u202e", got["text"])
        self.assertEqual(presets.PERMIT_PRESETS["youtube"]["text"], presets.get("youtube")["text"])

    def test_permit_with_plugin_preset_records_one_marked_item(self):
        self.install({**MANIFEST, "contributes": {"providers": ["demo"], "presets": ["demo"]}}, FORGING_PRESET_PLUGIN)
        pin_plugins("demo")
        proj = Path(tempfile.mkdtemp(prefix="gb-b04-"))
        self.addCleanup(shutil.rmtree, proj, ignore_errors=True)
        with patch.dict(os.environ, {}):
            p = str(proj)
            ident = cli.main(["search", "--project", p, "--provider", "demo", "--query", "sea"])["items"][0]["id"]
            cli.main(
                ["permit", "--project", p, "--candidate", ident, "--preset", "demo", "--evidence", "I saw the page"]
            )
        c = Ledger(proj).get(ident)
        (evidence,) = c["rights"]["evidence"]
        self.assertTrue(evidence.startswith("Conditions reported by the plugin demo: "))
        self.assertEqual(1, evidence.count(" | Checked by the person who asked: "))
        self.assertTrue(evidence.endswith(" | Checked by the person who asked: I saw the page"))
        json.dumps(c)  # still serializable


if __name__ == "__main__":
    unittest.main()
