"""Trust in the marketplace: declared tier, confirmation of permissions and a commit that is not the tip.

- `tier` is what the index declares; `tier_verified` is true only for the official index
  (the name `getbrolls-plugins` AND an origin pinned to one of the official repositories, which do
  not exist in this line: the tests that check it replace the tuple with a local repository). Outside
  it, the output says "declared by the marketplace, not verified" and the tier never changes a rule;
- installing from the marketplace a plugin that asks for ANY permission requires the same derived
  value as an update that adds a permission: the sha256 of the index alone does not install;
- a `ref` given with a commit that is not its tip becomes a warning in the preview.
"""

import unittest
from unittest.mock import patch

import _isolation  # noqa: F401  (import effect: sets GB_HOME)  # pylint: disable=unused-import
from _cli import run_cli
from test_sdk_install import git, head, write_plugin
from test_sdk_install_commit import rev
from test_sdk_loader import MANIFEST
from test_sdk_marketplace_client import build_entry
from test_sdk_marketplace_install import REF, MarketInstallCase

from getbrolls.sdk import install as install_mod
from getbrolls.sdk import marketplace
from getbrolls.sdk import marketplace_install as mki

NOT_VERIFIED = "declared by the marketplace, not verified"


class TierTests(MarketInstallCase):
    def official_named(self, tier="official"):
        """A local marketplace that is called `getbrolls-plugins` and declares `tier`."""
        repo = self.index_repo(name=marketplace.OFFICIAL_INDEX_NAME, folder="official")
        entry = build_entry(repo, head(repo), tier=tier)
        self.commit_index(repo, marketplace.OFFICIAL_INDEX_NAME, [entry])
        return repo

    def test_official_repo_constants(self):
        # The 2.6 line has no remote official index: no origin is verified.
        self.assertEqual("getbrolls-plugins", marketplace.OFFICIAL_INDEX_NAME)
        self.assertEqual((), marketplace.OFFICIAL_INDEX_REPOS)
        for url in (
            "https://github.com/example/getbrolls-plugins",
            "https://github.com/example/get-brolls-plugins.git",
        ):
            self.assertFalse(marketplace.is_official(marketplace.OFFICIAL_INDEX_NAME, url))

    def test_a_spoofed_official_tier_is_shown_as_declared(self):
        repo = self.official_named()
        added = marketplace.add(str(repo))
        self.assertTrue(any("not an official index" in warning for warning in added["warnings"]))
        self.assertFalse(added["marketplace"]["official"])
        row = marketplace.search("demo")["results"][0]
        self.assertEqual(("official", False, NOT_VERIFIED), (row["tier"], row["tier_verified"], row["tier_note"]))
        preview = mki.install(f"demo@{marketplace.OFFICIAL_INDEX_NAME}", confirm=False, expect=None)
        block = preview["marketplace"]
        self.assertEqual(("official", False, NOT_VERIFIED), (block["tier"], block["tier_verified"], block["tier_note"]))
        # The field that a human summary shows never says "official" without the caveat.
        self.assertEqual("official (declared, not verified)", row["tier_label"])
        self.assertEqual("official (declared, not verified)", block["tier_label"])
        self.assertFalse(marketplace.summary()[0]["official"])

    def test_the_official_index_is_verified(self):
        repo = self.official_named()
        with patch.object(marketplace, "OFFICIAL_INDEX_REPOS", (str(repo.resolve()),)):
            added = marketplace.add(str(repo))
            self.assertEqual([], added["warnings"])
            self.assertTrue(added["marketplace"]["official"])
            row = marketplace.search("demo")["results"][0]
            self.assertEqual((True, None), (row["tier_verified"], row["tier_note"]))
            self.assertEqual(row["tier"], row["tier_label"])
            preview = mki.install(f"demo@{marketplace.OFFICIAL_INDEX_NAME}", confirm=False, expect=None)
            self.assertTrue(preview["marketplace"]["tier_verified"])
            mki.install(f"demo@{marketplace.OFFICIAL_INDEX_NAME}", confirm=True, expect=preview["expect"])
            origin = run_cli("plugins", "--action", "list", env=self.env())["plugins"][0]["origin"]
        self.assertEqual("official", origin["tier"])
        self.assertFalse(origin["tier_verified"], "outside the patch the local repository is not the official one")
        self.assertEqual(NOT_VERIFIED, origin["tier_note"])

    def test_same_name_from_another_source_is_not_verified(self):
        repo = self.official_named()
        with patch.object(marketplace, "OFFICIAL_INDEX_REPOS", ("https://example.com/other.git",)):
            marketplace.add(str(repo))
            self.assertFalse(marketplace.search("demo")["results"][0]["tier_verified"])

    def test_list_and_doctor_carry_tier_and_tier_verified(self):
        entry = self.market(tier="verified")
        preview = mki.install(REF, confirm=False, expect=None)
        mki.install(REF, confirm=True, expect=preview["expect"])
        self.assertNotEqual(entry["content_sha256"], preview["expect"])
        listed = run_cli("plugins", "--action", "list", env=self.env())["plugins"][0]["origin"]
        doctor = run_cli("doctor", env=self.env())["plugins"][0]["origin"]
        for origin in (listed, doctor):
            self.assertEqual(
                ("verified", False, NOT_VERIFIED), (origin["tier"], origin["tier_verified"], origin["tier_note"])
            )
            self.assertEqual("verified (declared, not verified)", origin["tier_label"])
        capabilities = run_cli("capabilities", env=self.env())
        self.assertFalse(capabilities["marketplaces"][0]["official"])

    def test_spoofed_tier_is_never_auto_update_eligible(self):
        self.market(tier="official")
        preview = mki.install(REF, confirm=False, expect=None)
        mki.install(REF, confirm=True, expect=preview["expect"])
        write_plugin(self.repo / "plugins" / "demo", {**MANIFEST, "version": "0.2.0"})
        git(self.repo, "add", ".")
        git(self.repo, "commit", "--quiet", "-m", "0.2.0")
        self.commit_index(self.repo, "example", [build_entry(self.repo, head(self.repo), tier="official")])
        marketplace.refresh("example")
        row = mki.update_all(confirm=False, expect=None)["plugins"][0]
        self.assertEqual(("official", False), (row["tier"], row["tier_verified"]))
        self.assertFalse(row["auto_update_eligible"])


class PermissionConfirmationTests(MarketInstallCase):
    def test_install_of_a_plugin_with_permissions_needs_the_derived_value(self):
        entry = self.market(tier="official")
        preview = mki.install(REF, confirm=False, expect=None)
        self.assertNotEqual(entry["content_sha256"], preview["expect"])
        self.assertEqual(entry["content_sha256"], preview["plugin"]["sha256"])
        self.assertEqual(["demo.example"], preview["permissions_added"]["network"])
        self.assertIn(f"--expect {preview['expect']}", preview["next"])
        self.assertIn("permiss", preview["note"])
        with self.assertRaises(ValueError) as ctx:
            mki.install(REF, confirm=True, expect=entry["content_sha256"])
        self.assertIn("permiss", str(ctx.exception))
        self.assertEqual([], self.plugin_dirs())
        done = mki.install(REF, confirm=True, expect=preview["expect"])
        self.assertTrue(done["installed"])

    def test_install_without_permissions_keeps_the_index_sha(self):
        repo = self.work / "no_permissions"
        write_plugin(repo / "plugins" / "demo", {**MANIFEST, "permissions": {}})
        git(repo, "init", "--quiet")
        git(repo, "add", ".")
        git(repo, "commit", "--quiet", "-m", "plugin")
        entry = build_entry(repo, head(repo))
        self.commit_index(repo, "example", [entry])
        marketplace.add(str(repo))
        preview = mki.install(REF, confirm=False, expect=None)
        self.assertEqual(entry["content_sha256"], preview["expect"])
        self.assertTrue(mki.install(REF, confirm=True, expect=entry["content_sha256"])["installed"])


class TipWarningTests(MarketInstallCase):
    def test_ref_whose_tip_is_another_commit_warns_in_the_preview(self):
        repo = self.index_repo(folder="tip")
        git(repo, "branch", "stable")  # tip of stable = the commit of the index, not that of the plugin
        entry = build_entry(repo, rev(repo, "HEAD~1"))
        self.commit_index(repo, "example", [{**entry, "source": {**entry["source"], "ref": "stable"}}])
        marketplace.add(str(repo))
        preview = mki.install(REF, confirm=False, expect=None)
        self.assertTrue(any("is not the tip of stable" in w for w in preview["plugin"]["warnings"]))

    def test_install_source_ref_tip_check(self):
        repo = write_plugin(self.work / "repo")
        git(repo, "init", "--quiet")
        git(repo, "add", ".")
        git(repo, "commit", "--quiet", "-m", "0.1.0")
        first = head(repo)
        write_plugin(repo, {**MANIFEST, "version": "0.2.0"})
        git(repo, "commit", "--quiet", "-am", "0.2.0")
        git(repo, "branch", "stable")
        old = install_mod.install(str(repo), confirm=False, commit=first, ref="stable")
        self.assertTrue(any("is not the tip of stable" in w for w in old["plugin"]["warnings"]))
        tip = install_mod.install(str(repo), confirm=False, commit=head(repo), ref="stable")
        self.assertFalse(any("the tip of" in w for w in tip["plugin"].get("warnings", [])))


if __name__ == "__main__":
    unittest.main()
