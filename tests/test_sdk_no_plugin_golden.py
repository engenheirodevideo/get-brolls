"""Without an installed plugin, `providers` and `doctor` come out with the same fields as in 2.5.0
(`doctor` only gains `ready` and `install`, from 2.6).

The lists below were taken from the code of tag 2.5.0 (`providers.capabilities()` and
the `doctor` branch of `commands.execute`): no plugin key (`plugin`, `route`,
`plugins`) appears for someone who installed nothing.
"""

import shutil
import tempfile
import unittest
from pathlib import Path

import _isolation  # noqa: F401  (import effect: sets GB_HOME)  # pylint: disable=unused-import
from _cli import run_cli
from test_sdk_install import InstallTestCase, write_plugin
from test_sdk_loader import MANIFEST, LoaderTestCase

from getbrolls.sdk import install as install_mod
from getbrolls.sdk import loader

# `providers.capabilities()` of 2.5.0: sources in this order, these fields for each source.
V250_PROVIDERS = ["youtube", "instagram", "tiktok", "pexels", "pixabay", "commons", "nasa", "local"]
# 2.6.0 adds, at the end and with the same fields, the direct video link and the reader of pages with an embedded
# player; neither of the two is from a plugin.
V261_ADDED_PROVIDERS = ["direct_stream", "embedded_player"]
V250_PROVIDER_FIELDS = {
    "search",
    "resolve_url",
    "account_library",
    "embed",
    "seek",
    "download",
    "transport",
    "configured",
    "env_key",
}
# `doctor` (without --live) of 2.5.0.
V250_DOCTOR_FIELDS = {
    "summary",
    "contact_sheet",
    "get_brolls",
    "preview",
    "python",
    "tool_paths",
    "executables",
    "resolved",
    "providers",
    "social",
}
V250_DOCTOR_SUMMARY_FIELDS = {"ok", "missing", "optional"}
# 2.6 adds the verdict (`ready`) and the snapshot of the installation (`install`); neither
# of the two is from a plugin.
V260_DOCTOR_ADDED_FIELDS = {"ready", "install"}


class NoPluginGoldenTests(unittest.TestCase):
    def setUp(self):
        home = Path(tempfile.mkdtemp(prefix="gb-home-empty-"))
        self.addCleanup(shutil.rmtree, home, ignore_errors=True)
        self.env = {"GB_HOME": str(home)}

    def assert_v250_providers(self, providers):
        self.assertEqual(V250_PROVIDERS + V261_ADDED_PROVIDERS, list(providers))
        for name, row in providers.items():
            with self.subTest(provider=name):
                self.assertEqual(V250_PROVIDER_FIELDS, set(row))

    def test_providers_has_exactly_the_250_fields(self):
        self.assert_v250_providers(run_cli("providers", env=self.env))

    def test_doctor_has_exactly_the_250_fields(self):
        doctor = run_cli("doctor", env=self.env)
        self.assertEqual(V250_DOCTOR_FIELDS | V260_DOCTOR_ADDED_FIELDS, set(doctor))
        self.assertEqual(V250_DOCTOR_SUMMARY_FIELDS, set(doctor["summary"]))
        self.assert_v250_providers(doctor["providers"])


class PluginsListSelectionTests(LoaderTestCase):
    def test_selection_names_where_the_session_choice_comes_from(self):
        self.install()
        loader.enable("demo", confirm=True)
        env = {"GB_HOME": str(self.home)}
        self.assertEqual("plugins.json", run_cli("plugins", "--action", "list", env=env)["selection"])
        for value in ("demo", "off"):
            with self.subTest(GB_PLUGINS=value):
                listed = run_cli("plugins", "--action", "list", env={**env, "GB_PLUGINS": value})
                self.assertEqual("GB_PLUGINS", listed["selection"])
        switched_off = run_cli("plugins", "--action", "list", env={**env, "GB_PLUGINS": "off"})["plugins"]
        self.assertEqual([("demo", "disabled")], [(row["id"], row["status"]) for row in switched_off])


class UpdateKeepsTheIdTests(InstallTestCase):
    def test_update_refuses_a_source_that_now_carries_another_id(self):
        source = write_plugin(self.work / "demo_src")
        preview = install_mod.install(str(source), confirm=False)
        install_mod.install(str(source), confirm=True, expect=preview["plugin"]["sha256"])
        before = (self.home / "plugins" / "demo" / "plugin.py").read_text(encoding="utf-8")
        pinned = self.state()["enabled"]["demo"]["sha256"]

        write_plugin(source, {**MANIFEST, "id": "other"})
        with self.assertRaises(ValueError) as caught:
            install_mod.update("demo", confirm=False)
        self.assertIn("now has the plugin other", str(caught.exception))
        self.assertIn("nothing was replaced", str(caught.exception))
        self.assertEqual(before, (self.home / "plugins" / "demo" / "plugin.py").read_text(encoding="utf-8"))
        self.assertEqual(pinned, self.state()["enabled"]["demo"]["sha256"])
        self.assertEqual([], self.leftover_staging())
        self.assertFalse((self.home / "plugins" / "other").exists())


if __name__ == "__main__":
    unittest.main()
