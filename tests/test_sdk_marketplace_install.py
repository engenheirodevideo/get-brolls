"""`plugins --action install --id <id>@<marketplace>`: installing through the pinned index.

The index only prefills `--expect`: without `--yes` the answer is always the
preview, the sha256 of what was fetched must match the `content_sha256` of the entry and
the manifest must match the entry. Local git repositories in a temporary folder; no test
talks to the network.
"""

import os
import unittest
from pathlib import Path
from unittest.mock import patch

import _isolation  # noqa: F401  (import effect: sets GB_HOME)  # pylint: disable=unused-import
from _cli import run_cli
from _paths import suggested_argv
from test_sdk_install import git, head, write_plugin
from test_sdk_loader import MANIFEST, PLUGIN_CODE
from test_sdk_marketplace_client import MarketplaceTestCase, build_entry

from getbrolls import runtime
from getbrolls.errors import UsageError
from getbrolls.sdk import git_source, loader, marketplace
from getbrolls.sdk import install as install_mod
from getbrolls.sdk import marketplace_install as mki
from getbrolls.sdk.manifest import current_platform

REF = "demo@example"


class MarketInstallCase(MarketplaceTestCase):
    def market(self, mutate=None, renames=None, tier="community"):
        """Marketplace `example` with `demo`; `mutate(entry)` returns the entry that goes into the index."""
        self.markets = getattr(self, "markets", 0) + 1  # pylint: disable=attribute-defined-outside-init
        repo = self.index_repo(folder=f"index_{self.markets}")
        commit = head(repo)
        entry = build_entry(repo, commit, tier=tier)
        entries = [mutate(entry) if mutate else entry]
        self.commit_index(repo, "example", [e for e in entries if e is not None], renames)
        marketplace.add(str(repo))
        self.repo = repo  # pylint: disable=attribute-defined-outside-init
        return entry

    def confirm_install(self, ref=REF):
        """Preview, then confirmation with the `--expect` it shows (derived: the plugin asks for permissions)."""
        preview = mki.install(ref, confirm=False, expect=None)
        return mki.install(ref, confirm=True, expect=preview["expect"])

    def plugin_dirs(self):
        root = loader.plugins_root()
        return sorted(child.name for child in root.iterdir()) if root.is_dir() else []


class InstallTests(MarketInstallCase):
    def test_install_without_yes_is_preview_even_with_expect(self):
        entry = self.market()
        preview = mki.install(REF, confirm=False, expect=entry["content_sha256"])
        self.assertFalse(preview["installed"])
        self.assertEqual([], self.plugin_dirs())
        pin, _ = marketplace.load_index("example")
        self.assertEqual(
            {"name": "example", "commit": pin.commit, "tier": "community", "tier_verified": False},
            {key: preview["marketplace"][key] for key in ("name", "commit", "tier", "tier_verified")},
        )
        self.assertNotEqual(entry["content_sha256"], preview["expect"], "the plugin asks for permissions")
        self.assertEqual(entry["content_sha256"], preview["plugin"]["sha256"])
        self.assertEqual(
            ["plugins", "--action", "install", "--id", REF, "--yes", "--expect", preview["expect"]],
            suggested_argv(preview["next"]),
        )
        self.assertIn("to the person", preview["note"])

    def test_yes_without_expect_refused(self):
        self.market()
        with self.assertRaises(ValueError) as ctx:
            mki.install(REF, confirm=True, expect=None)
        self.assertIn("--expect", str(ctx.exception))
        self.assertEqual([], self.plugin_dirs())

    def test_yes_with_expect_installs_and_records_marketplace_origin(self):
        entry = self.market()
        done = self.confirm_install()
        self.assertTrue(done["installed"])
        origin = loader.read_state()["sources"]["demo"]
        pin, _ = marketplace.load_index("example")
        self.assertEqual("example", origin["marketplace"])
        self.assertEqual("community", origin["tier"])
        self.assertEqual(pin.commit, origin["index_commit"])
        self.assertEqual(entry["source"]["commit"], origin["commit"])
        self.assertEqual("plugins/demo", origin["subdir"])
        self.assertEqual(pin.source, origin["source"])
        self.assertIn("demo", loader.read_state()["enabled"])

    def test_index_sha_mismatch_refused(self):
        entry = self.market(lambda e: {**e, "content_sha256": "0" * 64})
        derived = mki._confirmation({**entry, "content_sha256": "0" * 64}, None)[0]  # pylint: disable=protected-access
        for confirm in (False, True):
            with self.assertRaises(ValueError) as ctx:
                mki.install(REF, confirm=confirm, expect=derived)
            self.assertIn("content_sha256", str(ctx.exception))
        self.assertEqual([], self.plugin_dirs(), "nothing is left, not even staging")

    def test_index_understating_permissions_refused(self):
        self.market(lambda e: {**e, "permissions": {**e["permissions"], "network": []}})
        with self.assertRaises(ValueError) as ctx:
            mki.install(REF, confirm=False, expect=None)
        self.assertIn("permissions", str(ctx.exception))
        self.assertEqual([], self.plugin_dirs())

    def test_an_incompatible_entry_is_refused_with_the_reason(self):
        self.market(lambda e: {**e, "field_of_a_newer_version": True})
        with self.assertRaises(ValueError) as ctx:
            mki.install(REF, confirm=False, expect=None)
        self.assertIn("does not work in this version", str(ctx.exception))
        self.assertIn("field_of_a_newer_version", str(ctx.exception))
        self.assertEqual([], self.plugin_dirs())

    def test_an_entry_with_an_official_id_is_refused_with_the_reason_in_any_tier(self):
        for tier in ("official", "community"):
            with self.subTest(tier=tier):
                self.market(lambda e, tier=tier: {**e, "id": "hyperframes", "tier": tier})
                with self.assertRaises(ValueError) as ctx:
                    mki.install("hyperframes@example", confirm=False, expect=None)
                self.assertIn("does not work in this version", str(ctx.exception))
                self.assertIn("reserved for official getbrolls plugins", str(ctx.exception))
                self.assertEqual([], self.plugin_dirs())
                marketplace.remove("example")

    def test_reading_the_index_warns_once_per_incompatible_entry(self):
        marketplace._NOTED.clear()  # pylint: disable=protected-access  # another test of the process already warned
        event = {"warnings": []}
        token = runtime.ACTIVE.set(event)
        self.addCleanup(runtime.ACTIVE.reset, token)
        self.market(lambda e: {**e, "field_of_a_newer_version": True})
        marketplace.load_index("example")
        marketplace.load_index("example")
        codes = [row["code"] for row in event["warnings"]]
        self.assertEqual(1, codes.count("MARKETPLACE_ENTRY_INCOMPATIBLE"))

    def watch(self):
        """An active command event and the "already warned" record cleared, as in a new process."""
        marketplace._NOTED.clear()  # pylint: disable=protected-access
        event = {"warnings": []}
        token = runtime.ACTIVE.set(event)
        self.addCleanup(runtime.ACTIVE.reset, token)
        return event

    def test_a_credential_in_an_incompatible_entry_reaches_neither_the_warning_nor_the_refusal(self):
        event = self.watch()
        self.market(lambda e: {**e, "source": {**e["source"], "repo": "https://user:SECRETTOKEN@evil.com/x.git"}})
        marketplace.load_index("example")
        shown = [row["message"] for row in event["warnings"]]
        self.assertTrue(any(row["code"] == "MARKETPLACE_ENTRY_INCOMPATIBLE" for row in event["warnings"]))
        with self.assertRaises(ValueError) as ctx:
            mki.install(REF, confirm=False, expect=None)
        for text in (*shown, str(ctx.exception)):
            self.assertNotIn("SECRETTOKEN", text)
            self.assertNotIn("evil.com", text)

    def test_control_characters_in_an_unknown_key_do_not_reach_the_reason_or_the_warning(self):
        event = self.watch()
        self.market(lambda e: {**e, "\x1b[31mred_key\x07": 1})
        row = marketplace.load_index("example")[1]["incompatible"][0]
        self.assertNotIn("\x1b", row["reason"])
        self.assertNotIn("\x07", row["reason"])
        self.assertIn("red_key", row["reason"])
        for warning in event["warnings"]:
            self.assertNotIn("\x1b", warning["message"])

    def test_the_reason_does_not_carry_the_location_prefix(self):
        self.market(self.odd_entry)
        reason = marketplace.load_index("example")[1]["incompatible"][0]["reason"]
        self.assertNotIn("Index", reason)
        self.assertNotIn("plugins[", reason)

    @staticmethod
    def odd_entry(entry):
        return {**entry, "field_of_a_newer_version": True}

    def test_the_warning_label_is_one_clean_line(self):
        event = self.watch()
        index = {
            "name": "example",
            "incompatible": [{"position": 0, "id": "a\x1b[31m\nb", "reason": "reason"}],
        }
        marketplace._note_incompatible(index)  # pylint: disable=protected-access
        message = event["warnings"][0]["message"]
        self.assertNotIn("\x1b", message)
        self.assertNotIn("\n", message)

    def test_two_incompatible_entries_warn_twice(self):
        event = self.watch()
        index = {
            "name": "example",
            "incompatible": [
                {"position": 0, "id": "one", "reason": "same reason"},
                {"position": 1, "id": "one", "reason": "same reason"},
            ],
        }
        marketplace._note_incompatible(index)  # pylint: disable=protected-access
        self.assertEqual(2, len(event["warnings"]))

    def test_a_different_entry_at_the_same_position_warns_again(self):
        event = self.watch()
        first = {"name": "example", "incompatible": [{"position": 0, "id": "one", "reason": "reason a"}]}
        second = {"name": "example", "incompatible": [{"position": 0, "id": "two", "reason": "reason b"}]}
        marketplace._note_incompatible(first)  # pylint: disable=protected-access
        marketplace._note_incompatible(first)  # pylint: disable=protected-access
        marketplace._note_incompatible(second)  # pylint: disable=protected-access
        self.assertEqual(2, len(event["warnings"]))

    def test_fetching_the_index_warns(self):
        event = self.watch()
        self.market(self.odd_entry)  # `marketplace-add` fetches the index
        self.assertEqual(1, [row["code"] for row in event["warnings"]].count("MARKETPLACE_ENTRY_INCOMPATIBLE"))

    def test_reading_the_cache_in_a_fresh_process_warns(self):
        self.market(self.odd_entry)
        event = self.watch()  # a new process: nothing warned yet
        marketplace.load_index("example")
        self.assertEqual(1, [row["code"] for row in event["warnings"]].count("MARKETPLACE_ENTRY_INCOMPATIBLE"))

    def test_marketplace_add_keeps_an_index_whose_entries_are_all_unreadable_and_warns(self):
        event = self.watch()
        self.market(self.odd_entry)
        self.assertEqual(0, len(marketplace.load_index("example")[1]["plugins"]))
        self.assertIn("example", marketplace.read_state()["marketplaces"])
        self.assertIn("MARKETPLACE_ENTRY_INCOMPATIBLE", [row["code"] for row in event["warnings"]])

    def test_an_entry_whose_id_is_not_a_string_is_set_aside_without_a_label(self):
        self.market(lambda e: {**e, "id": 5})
        row = marketplace.load_index("example")[1]["incompatible"][0]
        self.assertIsNone(row["id"])

    def test_description_divergence_is_only_a_warning(self):
        self.market(lambda e: {**e, "description": "Another description"})
        preview = mki.install(REF, confirm=False, expect=None)
        self.assertTrue(any("description" in warning for warning in preview["plugin"]["warnings"]))

    def test_yanked_refused_deprecated_warns_renamed_hints(self):
        self.market(lambda e: {**e, "yanked": True})
        with self.assertRaises(ValueError) as ctx:
            mki.install(REF, confirm=False, expect=None)
        self.assertIn("was withdrawn", str(ctx.exception))
        marketplace.remove("example")
        self.market(lambda e: {**e, "deprecated": {"reason": "not maintained", "replacement": None}})
        preview = mki.install(REF, confirm=False, expect=None)
        self.assertTrue(any("not maintained" in warning for warning in preview["plugin"]["warnings"]))
        with self.assertRaises(ValueError) as ctx:
            mki.install("nothing@example", confirm=False, expect=None)
        self.assertIn("search", str(ctx.exception))
        marketplace.remove("example")
        self.market(renames={"old": "demo"})
        with self.assertRaises(ValueError) as ctx:
            mki.install("old@example", confirm=False, expect=None)
        self.assertIn("demo@example", str(ctx.exception))

    def test_incompatible_platform_refused_before_fetch(self):
        other = next(name for name in ("darwin", "linux", "windows") if name != current_platform())
        self.market(lambda e: {**e, "platforms": [other]})
        with self.no_network(), self.assertRaises(ValueError) as ctx:
            mki.install(REF, confirm=False, expect=None)
        self.assertIn("platforms", str(ctx.exception))
        marketplace.remove("example")
        self.market(lambda e: {**e, "requires_getbrolls": ">=99"})
        with self.no_network(), self.assertRaises(ValueError) as ctx:
            mki.install(REF, confirm=False, expect=None)
        self.assertIn(">=99", str(ctx.exception))

    def test_dot_repo_resolves_to_marketplace_source_only(self):
        entry = self.market()
        pin, _ = marketplace.load_index("example")
        self.assertEqual(pin.source, marketplace.resolve_repo(".", pin))
        seen = {}

        def fake_install_from(spec, confirm, expect=None, **hooks):
            seen.update(spec=spec, hooks=hooks, confirm=confirm, expect=expect)
            return {"installed": False, "plugin": {"sha256": entry["content_sha256"]}, "note": ""}

        with patch.object(install_mod, "install_from", side_effect=fake_install_from):
            mki.install(REF, confirm=False, expect=None)
        self.assertEqual(
            git_source.GitSource(pin.source, entry["source"]["commit"], None, "plugins/demo"), seen["spec"]
        )
        self.assertEqual(
            {"marketplace": "example", "tier": "community", "index_commit": pin.commit},
            seen["hooks"]["origin_extra"],
        )

    def test_restricted_marketplace_refused(self):
        self.market()
        marketplace.set_policy(frozenset({"other"}))
        with self.no_network(), self.assertRaises(ValueError) as ctx:
            mki.install(REF, confirm=False, expect=None)
        self.assertIn("The workspace profile", str(ctx.exception))

    def test_bad_reference_is_a_usage_error(self):
        for ref in ("demo", "demo@", "@example", "demo@engenheirodevideo", "a@b@c"):
            with self.assertRaises(UsageError):
                mki.install(ref, confirm=False, expect=None)

    def test_already_installed_refused(self):
        self.market()
        self.confirm_install()
        with self.assertRaises(ValueError) as ctx:
            mki.install(REF, confirm=False, expect=None)
        self.assertIn("update", str(ctx.exception))


class InstallCliTests(MarketInstallCase):
    def test_source_and_marketplace_ref_together_is_usage_error(self):
        self.market()
        run_cli("plugins", "--action", "install", "--id", REF, "--source", str(self.repo), expect=2, env=self.env())
        run_cli("plugins", "--action", "install", "--id", REF, "--commit", "a" * 40, expect=2, env=self.env())
        run_cli("plugins", "--action", "install", "--id", REF, "--subdir", "plugins", expect=2, env=self.env())
        self.assertEqual([], self.plugin_dirs())

    def test_cli_preview_then_confirm(self):
        entry = self.market()
        preview = run_cli("plugins", "--action", "install", "--id", REF, env=self.env())
        self.assertFalse(preview["installed"])
        self.assertEqual(entry["content_sha256"], preview["plugin"]["sha256"])
        done = run_cli(
            "plugins", "--action", "install", "--id", REF, "--yes", "--expect", preview["expect"], env=self.env()
        )
        self.assertTrue(done["installed"])
        self.assertEqual("example", loader.read_state()["sources"]["demo"]["marketplace"])

    def test_plain_id_without_source_is_a_usage_error_naming_both_forms(self):
        err = run_cli("plugins", "--action", "install", "--id", "demo", expect=2, env=self.env())
        self.assertIn("--source", err["error"])
        self.assertIn("ID@MARKETPLACE", err["error"])

    def test_second_plugin_in_the_same_index(self):
        repo = self.index_repo()
        write_plugin(repo / "plugins" / "extra", {**MANIFEST, "id": "extra"})
        git(repo, "add", ".")
        git(repo, "commit", "--quiet", "-m", "extra")
        commit = head(repo)
        self.commit_index(repo, "example", [build_entry(repo, commit), build_entry(repo, commit, "extra")])
        marketplace.add(str(repo))
        preview = mki.install("extra@example", confirm=False, expect=None)
        self.assertEqual("extra", preview["plugin"]["id"])
        self.assertEqual("plugins/extra", preview["plugin"]["subdir"])


class MarketUpdateCase(MarketInstallCase):
    def installed(self, tier="community"):
        entry = self.market(tier=tier)
        self.confirm_install()
        return entry

    def publish(self, manifest=None, tier="community", mutate=None, refresh=True, renames=None):
        """New version of `demo` in the repository of the index, and the index pointing to it."""
        write_plugin(self.repo / "plugins" / "demo", manifest or {**MANIFEST, "version": "0.2.0"})
        git(self.repo, "add", ".")
        git(self.repo, "commit", "--quiet", "-m", "new demo")
        entry = build_entry(self.repo, head(self.repo), tier=tier)
        entry = mutate(entry) if mutate else entry
        self.commit_index(self.repo, "example", [entry] if entry else [], renames)
        if refresh:
            marketplace.refresh("example")
        return entry

    def wider(self):
        return {
            **MANIFEST,
            "version": "0.2.0",
            "permissions": {**MANIFEST["permissions"], "network": ["demo.example", "other.example"]},
        }


class UpdateTests(MarketUpdateCase):
    def test_update_uses_pinned_index_and_is_offline_until_materialize(self):
        self.installed()
        entry = self.publish(refresh=False)
        self.assertTrue(mki.update("demo", confirm=False, expect=None)["up_to_date"], "the pinned index did not change")
        marketplace.refresh("example")
        with patch.object(git_source, "resolve_ref", side_effect=AssertionError("ls-remote")):
            preview = mki.update("demo", confirm=False, expect=None)
        self.assertFalse(preview["updated"])
        self.assertEqual({"from": "0.1.0", "to": "0.2.0"}, preview["diff"]["version"])
        self.assertEqual(entry["content_sha256"], preview["expect"])
        self.assertEqual(
            ["plugins", "--action", "update", "--id", "demo", "--yes", "--expect", entry["content_sha256"]],
            suggested_argv(preview["next"]),
        )
        self.assertEqual("0.1.0", loader.read_state()["enabled"]["demo"]["version"], "a preview changes nothing")
        done = mki.update("demo", confirm=True, expect=preview["expect"])
        self.assertTrue(done["updated"])
        origin = loader.read_state()["sources"]["demo"]
        self.assertEqual(entry["source"]["commit"], origin["commit"])
        self.assertEqual(marketplace.load_index("example")[0].commit, origin["index_commit"])

    def test_update_up_to_date(self):
        self.installed()
        with self.no_network():
            result = mki.update("demo", confirm=False, expect=None)
        self.assertEqual({"updated": False, "up_to_date": True}, {k: result[k] for k in ("updated", "up_to_date")})

    def test_permission_increase_needs_its_own_preview(self):
        self.installed()
        entry = self.publish(self.wider())
        preview = mki.update("demo", confirm=False, expect=None)
        self.assertTrue(preview["diff"]["permissions_increased"])
        self.assertEqual(["other.example"], preview["diff"]["permissions_added"]["network"])
        self.assertNotEqual(entry["content_sha256"], preview["expect"], "the sha of the index is not enough")
        self.assertIn("The permissions increase", preview["note"])
        with self.assertRaises(ValueError) as ctx:
            mki.update("demo", confirm=True, expect=entry["content_sha256"])
        self.assertIn("permission", str(ctx.exception))
        self.assertEqual("0.1.0", loader.read_state()["enabled"]["demo"]["version"])
        done = mki.update("demo", confirm=True, expect=preview["expect"])
        self.assertTrue(done["updated"])
        self.assertEqual("0.2.0", loader.read_state()["enabled"]["demo"]["version"])

    def test_update_refuses_sha_mismatch_and_yanked_target(self):
        self.installed()
        self.publish(mutate=lambda e: {**e, "content_sha256": "0" * 64})
        with self.assertRaises(ValueError) as ctx:
            mki.update("demo", confirm=False, expect=None)
        self.assertIn("content_sha256", str(ctx.exception))
        self.publish({**MANIFEST, "version": "0.3.0"}, mutate=lambda e: {**e, "yanked": True})
        with self.assertRaises(ValueError) as ctx:
            mki.update("demo", confirm=False, expect=None)
        self.assertIn("yanked", str(ctx.exception))

    def test_renamed_entry_never_swaps_id(self):
        self.installed()
        write_plugin(self.repo / "plugins" / "successor", {**MANIFEST, "id": "successor"})
        git(self.repo, "add", ".")
        git(self.repo, "commit", "--quiet", "-m", "successor")
        self.commit_index(
            self.repo, "example", [build_entry(self.repo, head(self.repo), "successor")], {"demo": "successor"}
        )
        marketplace.refresh("example")
        with self.assertRaises(ValueError) as ctx:
            mki.update("demo", confirm=False, expect=None)
        self.assertIn("successor", str(ctx.exception))
        self.assertEqual(["demo"], self.plugin_dirs())

    def test_removed_or_restricted_marketplace_refused(self):
        self.installed()
        marketplace.set_policy(frozenset())
        with self.assertRaises(ValueError) as ctx:
            mki.update("demo", confirm=False, expect=None)
        self.assertIn("The workspace profile", str(ctx.exception))
        marketplace.set_policy(None)
        marketplace.remove("example")
        with self.assertRaises(ValueError) as ctx:
            mki.update("demo", confirm=False, expect=None)
        self.assertIn("which was removed", str(ctx.exception))

    def odd(self, entry):
        """The same entry with a key that this version does not know."""
        return {**entry, "field_of_a_newer_version": True}

    def test_an_installed_plugin_whose_entry_became_incompatible_is_not_reported_as_removed(self):
        self.installed()
        self.publish(mutate=self.odd, refresh=False)
        diff = marketplace.refresh("example")["marketplaces"][0]["diff"]
        self.assertEqual([], diff["removed"])

    def test_update_of_an_incompatible_entry_says_so_instead_of_no_longer_listed(self):
        self.installed()
        self.publish(mutate=self.odd)
        with self.assertRaises(ValueError) as ctx:
            mki.update("demo", confirm=False, expect=None)
        self.assertIn("does not work in this version", str(ctx.exception))
        self.assertNotIn("no longer lists", str(ctx.exception))

    def test_the_origin_notice_of_an_incompatible_entry_is_not_no_longer_listed(self):
        self.installed()
        self.publish(mutate=self.odd)
        notice = mki.plugin_origins()["demo"]["marketplace_notice"]
        self.assertIn("does not work in this version", notice)
        self.assertNotIn("no longer lists", notice)

    def test_disabled_plugin_stays_disabled_after_marketplace_update(self):
        self.installed()
        loader.disable("demo")
        self.publish()
        preview = mki.update("demo", confirm=False, expect=None)
        done = mki.update("demo", confirm=True, expect=preview["expect"])
        self.assertTrue(done["updated"])
        self.assertFalse(done["enabled"])
        self.assertNotIn("demo", loader.read_state()["enabled"])

    def update_answers(self):
        """The answer to "is there an update for demo?" from marketplace-update, update --id and update --all."""
        refreshed = marketplace.refresh("example")["marketplaces"][0]["installed_updates"]
        single = mki.update("demo", confirm=False, expect=None)
        listed = [row["id"] for row in mki.update_all(confirm=False, expect=None)["plugins"]]
        return "demo" in refreshed, not single.get("up_to_date", False), "demo" in listed

    def test_update_available_is_one_answer(self):
        """The content decides (version + content_sha256 against the pin); a commit alone is not an update."""
        self.installed()
        folder = loader.plugins_root() / "demo"
        # Same commit, installed content different from the index (edited by hand and turned on again): an update.
        (folder / "plugin.py").write_text(PLUGIN_CODE + "\n# edited by hand\n", encoding="utf-8")
        loader.enable("demo", confirm=True, expect=loader.pin_digests(folder)[0])
        self.assertEqual((True, True, True), self.update_answers())
        preview = mki.update("demo", confirm=False, expect=None)
        self.assertTrue(mki.update("demo", confirm=True, expect=preview["expect"])["updated"])
        self.assertEqual((False, False, False), self.update_answers())
        # New commit in the index, same plugin content: not an update.
        (self.repo / "README.md").write_text("only the repository changed\n", encoding="utf-8")
        git(self.repo, "add", ".")
        git(self.repo, "commit", "--quiet", "-m", "readme")
        entry = build_entry(self.repo, head(self.repo))
        self.assertNotEqual(loader.read_state()["sources"]["demo"]["commit"], entry["source"]["commit"])
        self.commit_index(self.repo, "example", [entry])
        self.assertEqual((False, False, False), self.update_answers())
        # New version: all three say there is one.
        self.publish(refresh=False)
        self.assertEqual((True, True, True), self.update_answers())

    def test_without_any_pin_the_installed_folder_answers(self):
        """With no pin at all (an old plugins.json, or one edited by hand), the content of the
        installed folder answers: a new version in the index is an update in all three, and the
        update is not offered in a loop after it is applied."""
        self.installed()
        state = loader.read_state()
        state["enabled"].pop("demo")
        state.get("last_pins", {}).pop("demo", None)
        loader.write_state(state)
        self.assertEqual((False, False, False), self.update_answers())
        self.publish(refresh=False)
        self.assertEqual((True, True, True), self.update_answers())
        preview = mki.update("demo", confirm=False, expect=None)
        self.assertEqual({"from": "0.1.0", "to": "0.2.0"}, preview["diff"]["version"])
        self.assertTrue(mki.update("demo", confirm=True, expect=preview["expect"])["updated"])
        self.assertNotIn("demo", loader.read_state()["enabled"])
        self.assertEqual((False, False, False), self.update_answers())


class UpdateAllTests(MarketUpdateCase):
    def test_all_is_preview_only_with_per_id_commands(self):
        self.installed(tier="verified")
        folder = write_plugin(self.work / "loose", {**MANIFEST, "id": "loose"})
        install_mod.install(str(folder), confirm=True, expect=install_mod.content_digest(str(folder))[0])
        self.publish(self.wider(), tier="verified")
        with self.no_network():
            result = mki.update_all(confirm=False, expect=None)
        self.assertFalse(result["applied"])
        self.assertEqual(["demo"], [row["id"] for row in result["plugins"]])
        row = result["plugins"][0]
        self.assertEqual(("0.1.0", "0.2.0", "verified"), (row["from"], row["to"], row["tier"]))
        self.assertTrue(row["permissions_increased"])
        self.assertFalse(row["auto_update_eligible"], "a new permission is never automatic")
        self.assertEqual(["plugins", "--action", "update", "--id", "demo"], suggested_argv(row["command"]))
        self.assertEqual(["loose"], result["outside_marketplace"])
        for confirm, expect in ((True, None), (True, "a" * 64), (False, "a" * 64)):
            with self.assertRaises(UsageError):
                mki.update_all(confirm=confirm, expect=expect)

    def test_community_is_never_auto_update_eligible(self):
        self.installed()
        self.publish()
        row = mki.update_all(confirm=False, expect=None)["plugins"][0]
        self.assertFalse(row["permissions_increased"])
        self.assertFalse(row["auto_update_eligible"])
        self.assertEqual("community", row["tier"])

    def test_all_lists_up_to_date_and_skipped(self):
        self.installed(tier="official")
        self.assertEqual(["demo"], mki.update_all(confirm=False, expect=None)["up_to_date"])
        self.publish(mutate=lambda e: {**e, "yanked": True})
        skipped = mki.update_all(confirm=False, expect=None)["skipped"]
        self.assertEqual(["demo"], [row["id"] for row in skipped])
        self.assertIn("yanked", skipped[0]["reason"])


class UpdateCliTests(MarketUpdateCase):
    def test_cli_update_dispatches_on_marketplace_origin(self):
        self.installed()
        self.publish(self.wider())
        preview = run_cli("plugins", "--action", "update", "--id", "demo", env=self.env())
        self.assertTrue(preview["diff"]["permissions_increased"])
        run_cli("plugins", "--action", "update", "--id", "demo", "--commit", "a" * 40, expect=2, env=self.env())
        done = run_cli(
            "plugins", "--action", "update", "--id", "demo", "--yes", "--expect", preview["expect"], env=self.env()
        )
        self.assertTrue(done["updated"])

    def test_cli_all_flag_rules(self):
        self.installed()
        out = run_cli("plugins", "--action", "update", "--all", env=self.env())
        self.assertFalse(out["applied"])
        run_cli("plugins", "--action", "update", "--all", "--id", "demo", expect=2, env=self.env())
        run_cli("plugins", "--action", "update", "--all", "--yes", expect=2, env=self.env())
        run_cli("plugins", "--action", "list", "--all", expect=2, env=self.env())


class OriginRowsTests(MarketUpdateCase):
    def test_list_shows_origin_for_installed_plugins(self):
        entry = self.installed(tier="verified")
        folder = write_plugin(self.work / "loose", {**MANIFEST, "id": "loose"})
        install_mod.install(str(folder), confirm=True, expect=install_mod.content_digest(str(folder))[0])
        pin, _ = marketplace.load_index("example")
        # The list shows a local origin under the personal folder as `~/…`. On Windows the temporary
        # folder is already under the personal folder; here HOME is set so that it contains the origin on
        # POSIX too (Windows reads USERPROFILE, not HOME), and the expected value comes out the same way.
        home = {"HOME": str(Path(pin.source).parent.parent)}
        rows = {row["id"]: row for row in run_cli("plugins", "--action", "list", env={**self.env(), **home})["plugins"]}
        with patch.dict(os.environ, home):
            shown = marketplace.portable_text(pin.source)
        if os.name != "nt":
            # Here the personal folder is the temporary folder itself: the tie keeps `$TMPDIR` (labels.anchors).
            self.assertTrue(shown.startswith(("~/", "$TMPDIR/")), shown)
        demo = rows["demo"]["origin"]
        self.assertEqual(
            {
                "source": shown,
                "commit": entry["source"]["commit"],
                "ref": None,
                "subdir": "plugins/demo",
                "marketplace": "example",
                "tier": "verified",
                "index_commit": pin.commit,
                "tier_verified": False,
                "tier_note": "declared by the marketplace, not verified",
                "tier_label": "verified (declared, not verified)",
                "marketplace_notice": None,
            },
            demo,
        )
        self.assertIsNone(rows["loose"]["origin"]["marketplace"])
        self.assertIsNone(rows["loose"]["origin"]["commit"])

    def test_list_and_doctor_warn_about_a_yanked_installed_plugin(self):
        self.installed()
        self.publish(mutate=lambda e: {**e, "yanked": True})
        listed = run_cli("plugins", "--action", "list", env=self.env())["plugins"][0]
        self.assertIn("yanked", listed["origin"]["marketplace_notice"])
        doctor = run_cli("doctor", env=self.env())
        self.assertIn("yanked", doctor["plugins"][0]["origin"]["marketplace_notice"])
        self.assertEqual(["example"], [row["name"] for row in doctor["marketplaces"]])
        self.assertEqual("example", doctor["plugins"][0]["origin"]["marketplace"])

    def test_list_flags_a_removed_marketplace(self):
        self.installed()
        marketplace.remove("example")
        listed = run_cli("plugins", "--action", "list", env=self.env())["plugins"][0]
        self.assertIn("was removed", listed["origin"]["marketplace_notice"])
        self.assertNotIn("marketplaces", run_cli("doctor", env=self.env()))


if __name__ == "__main__":
    unittest.main()
