"""Plugin marketplaces: `marketplace-add|list|remove|update` and `search`, pinned by commit.

The test index is a local git repository (`getbrolls-marketplace.json` at the root and
`plugins/demo`), built in a temp dir: no test talks to the network.
"""

import hashlib
import json
import unittest
from unittest.mock import patch

import _isolation  # noqa: F401  (import effect: sets GB_HOME)  # pylint: disable=unused-import
from _cli import run_cli
from _logs import events
from _paths import suggested_argv
from test_sdk_install import HAS_GIT, InstallTestCase, git, head, write_plugin
from test_sdk_loader import MANIFEST

from getbrolls import runtime
from getbrolls.errors import UsageError
from getbrolls.sdk import git_source, loader, marketplace, marketplace_install, materialize
from getbrolls.sdk import install as install_mod
from getbrolls.sdk import marketplace_index as mi


def build_entry(repo, commit, manifest_id="demo", tier="community"):
    spec = git_source.GitSource(str(repo), commit, None, f"plugins/{manifest_id}")
    sha, manifest = install_mod.content_digest(spec)
    source = {"repo": ".", "ref": None, "commit": commit, "subdir": f"plugins/{manifest_id}"}
    return mi.entry_from_manifest(manifest, source=source, content_sha256=sha, tier=tier, maintainers=["reviewer"])


def write_index(repo, name, entries, renames=None):
    doc = {
        "schema": "getbrolls.marketplace_index/1",
        "name": name,
        "description": f"Índice {name}",  # accented on purpose: the index is written and read as UTF-8
        "plugins": entries,
        "renames": renames or {},
    }
    (repo / mi.INDEX_NAME).write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


@unittest.skipUnless(HAS_GIT, "git required")
class MarketplaceTestCase(InstallTestCase):
    def setUp(self):
        super().setUp()
        marketplace.set_policy(marketplace.PROFILE_POLICY)
        self.addCleanup(marketplace.set_policy, marketplace.PROFILE_POLICY)

    def index_repo(self, name="example", folder="index_repo"):
        """Index repository: commit 1 with `plugins/demo`, commit 2 with the index that points to it."""
        repo = self.work / folder
        write_plugin(repo / "plugins" / "demo", {**MANIFEST, "description": "Demonstration source"})
        git(repo, "init", "--quiet")
        git(repo, "add", ".")
        git(repo, "commit", "--quiet", "-m", "plugin")
        plugin_commit = head(repo)
        write_index(repo, name, [build_entry(repo, plugin_commit)])
        git(repo, "add", ".")
        git(repo, "commit", "--quiet", "-m", "index")
        return repo

    def commit_index(self, repo, name, entries, renames=None):
        write_index(repo, name, entries, renames)
        git(repo, "add", ".")
        git(repo, "commit", "--quiet", "-m", "index update")
        return head(repo)

    def no_network(self):
        return patch.object(git_source, "run_git", side_effect=AssertionError("git must not run here"))


class AddListRemoveTests(MarketplaceTestCase):
    def test_add_with_ref_and_commit(self):
        repo = self.index_repo()
        first = head(repo)
        git(repo, "branch", "stable")
        self.commit_index(repo, "example", [])
        marketplace.add(str(repo), ref="stable")
        self.assertEqual(first, marketplace.read_state()["marketplaces"]["example"]["commit"])
        self.assertEqual("stable", marketplace.read_state()["marketplaces"]["example"]["ref"])
        marketplace.remove("example")
        marketplace.add(str(repo), commit=first)
        self.assertEqual(first, marketplace.read_state()["marketplaces"]["example"]["commit"])

    def test_add_pins_commit_and_caches_index(self):
        repo = self.index_repo()
        done = marketplace.add(str(repo))
        self.assertTrue(done["added"])
        self.assertEqual(1, done["plugins"])
        record = marketplace.read_state()["marketplaces"]["example"]
        self.assertEqual(head(repo), record["commit"])
        self.assertEqual(str(repo.resolve()), record["source"])
        self.assertIsNone(record["ref"])
        cache = marketplace.cache_path("example")
        self.assertEqual(self.home / "marketplaces" / "example" / mi.INDEX_NAME, cache)
        self.assertEqual(hashlib.sha256(cache.read_bytes()).hexdigest(), record["index_sha256"])
        self.assertEqual((repo / mi.INDEX_NAME).read_bytes(), cache.read_bytes())
        state = json.loads(marketplace.state_path().read_text(encoding="utf-8"))
        self.assertEqual("getbrolls.marketplaces/1", state["schema"])
        self.assertEqual(self.home / "marketplaces.json", marketplace.state_path())
        pin, index = marketplace.load_index("example")
        self.assertEqual(head(repo), pin.commit)
        self.assertEqual("demo", index["plugins"][0]["id"])

    def test_add_refuses_plain_folder_reserved_name_and_duplicate_name(self):
        plain = write_plugin(self.work / "folder")
        (plain / mi.INDEX_NAME).write_text("{}", encoding="utf-8")
        with self.assertRaises(ValueError) as ctx:
            marketplace.add(str(plain))
        self.assertIn("git repository", str(ctx.exception))
        reserved = self.index_repo(name="example", folder="reserved")
        self.commit_index(reserved, "engenheirodevideo", [])
        with self.assertRaises(ValueError) as ctx:
            marketplace.add(str(reserved))
        self.assertIn("is reserved", str(ctx.exception))
        marketplace.add(str(self.index_repo()))
        other = self.index_repo(folder="other")
        with self.assertRaises(ValueError) as ctx:
            marketplace.add(str(other))
        self.assertIn("already exists", str(ctx.exception))
        self.assertEqual(["example"], sorted(marketplace.read_state()["marketplaces"]))

    def test_add_refuses_missing_or_invalid_index(self):
        repo = self.work / "empty"
        write_plugin(repo)
        git(repo, "init", "--quiet")
        git(repo, "add", ".")
        git(repo, "commit", "--quiet", "-m", "x")
        with self.assertRaises(ValueError):
            marketplace.add(str(repo))
        (repo / mi.INDEX_NAME).write_text('{"schema": "getbrolls.marketplace_index/1"}', encoding="utf-8")
        git(repo, "add", ".")
        git(repo, "commit", "--quiet", "-m", "y")
        with self.assertRaises(mi.MarketplaceIndexError):
            marketplace.add(str(repo))
        self.assertFalse(marketplace.state_path().exists())

    def test_add_and_install_from_a_git_worktree(self):
        repo = self.index_repo()
        tree = self.work / "index_side"
        git(repo, "worktree", "add", "--quiet", "-b", "side", str(tree))
        done = marketplace.add(str(tree))
        self.assertTrue(done["added"])
        pin, index = marketplace.load_index("example")
        self.assertEqual(str(tree.resolve()), pin.source)
        entry = index["plugins"][0]
        preview = marketplace_install.install("demo@example", confirm=False, expect=None)
        self.assertEqual(entry["content_sha256"], preview["plugin"]["sha256"])

    def test_url_with_credentials_refused(self):
        for source in (
            "https://user:pass@example.com/idx.git",
            "https://example.com/idx.git?x=1",
            "file:///tmp/idx",
            "ext::sh -c x",
            "http://example.com/idx.git",
        ):
            with self.subTest(source=source), self.no_network(), self.assertRaises(ValueError):
                marketplace.add(source)
        self.assertFalse(marketplace.state_path().exists())

    def test_list_is_sorted_and_offline(self):
        marketplace.add(str(self.index_repo(name="zeta", folder="z")))
        marketplace.add(str(self.index_repo(name="alpha", folder="a")))
        with self.no_network():
            listed = marketplace.listing()
        self.assertEqual(["alpha", "zeta"], [row["name"] for row in listed["marketplaces"]])
        row = listed["marketplaces"][0]
        self.assertTrue(row["allowed"])
        self.assertEqual(1, row["plugins"])
        self.assertEqual(40, len(row["commit"]))
        self.assertIsNone(row["problem"])

    def test_tampered_cache_is_detected(self):
        marketplace.add(str(self.index_repo()))
        cache = marketplace.cache_path("example")
        cache.write_bytes(cache.read_bytes().replace(b"reviewer", b"tampered"))
        with self.assertRaises(ValueError) as ctx:
            marketplace.load_index("example")
        self.assertIn("marketplace-update", str(ctx.exception))
        row = marketplace.listing()["marketplaces"][0]
        self.assertIsNone(row["plugins"])
        self.assertIn("sha256", row["problem"])
        cache.unlink()
        with self.assertRaises(ValueError):
            marketplace.load_index("example")
        marketplace.refresh("example")
        self.assertEqual("example", marketplace.load_index("example")[0].name)

    def test_corrupt_marketplaces_json_refuses_mutation(self):
        repo = self.index_repo()
        path = marketplace.state_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        for garbage in (
            "{not json",
            '{"schema": "getbrolls.marketplaces/9", "marketplaces": {}}',
            '{"schema": "getbrolls.marketplaces/1", "marketplaces": {"x": {"source": 1}}}',
        ):
            with self.subTest(garbage=garbage):
                path.write_text(garbage, encoding="utf-8")
                with self.assertRaises(ValueError):
                    marketplace.add(str(repo))
                with self.assertRaises(ValueError):
                    marketplace.remove("x")
                self.assertEqual(garbage, path.read_text(encoding="utf-8"))
        self.assertFalse((self.home / "marketplaces").exists())

    def test_remove_keeps_installed_plugins(self):
        marketplace.add(str(self.index_repo()))
        state = loader.read_state()
        state.setdefault("sources", {})["demo"] = {"source": "x", "commit": "a" * 40, "marketplace": "example"}
        loader.write_state(state)
        done = marketplace.remove("example")
        self.assertTrue(done["removed"])
        self.assertEqual(["demo"], done["installed_plugins"])
        self.assertFalse(marketplace.cache_path("example").parent.exists())
        self.assertEqual({}, marketplace.read_state()["marketplaces"])
        self.assertIn("demo", loader.read_state()["sources"])
        with self.assertRaises(ValueError):
            marketplace.remove("example")
        with self.assertRaises(ValueError):
            marketplace.remove("../outside")

    def test_remove_failure_keeps_cache_and_state_consistent(self):
        """The state is written before the cache goes; if it cannot be written, both stay as they were."""
        marketplace.add(str(self.index_repo()))
        cache = marketplace.cache_path("example")
        before = cache.read_bytes()

        def failing_write(_data):
            raise OSError("disk full (simulated)")

        with patch.object(marketplace, "_write_state", failing_write), self.assertRaises(OSError):
            marketplace.remove("example")
        self.assertIn("example", marketplace.read_state()["marketplaces"])
        self.assertEqual(before, cache.read_bytes())
        self.assertEqual("demo", marketplace.load_index("example")[1]["plugins"][0]["id"])
        self.assertTrue(marketplace.remove("example")["removed"])
        self.assertFalse(cache.parent.exists())

    def test_remove_reports_the_cache_it_could_not_delete(self):
        """The marketplace leaves the state even if the cache cannot be fully deleted; the answer says what
        was left and the log gets `marketplace_cache_leftover` (without a path)."""
        repo = self.index_repo()
        cache = marketplace.cache_path("example").parent

        def refuse(_path):
            raise PermissionError("denied (simulated)")

        # The real `force_rmtree` never raises (it only leaves files behind); the `unlink` of a link does.
        for stub, error in ((lambda _path: None, "incomplete"), (refuse, "PermissionError")):
            with self.subTest(error=error):
                marketplace.add(str(repo))
                with patch.object(marketplace, "force_rmtree", stub), self.assertLogs("getbrolls", "INFO") as cm:
                    done = marketplace.remove("example")
                self.assertTrue(done["removed"])
                self.assertEqual(f"{marketplace.CACHE_DIRNAME}/example", done["leftover"])
                self.assertIn(f"$GB_HOME/{marketplace.CACHE_DIRNAME}/example", done["note"])
                self.assertNotIn(str(cache), done["note"])
                self.assertTrue(cache.exists())
                self.assertNotIn("example", marketplace.read_state()["marketplaces"])
                rows = events(cm.output, "marketplace_cache_leftover")
                self.assertEqual([("example", error)], [(row["marketplace"], row["error"]) for row in rows])
                self.assertIn("WARNING", next(line for line in cm.output if "marketplace_cache_leftover" in line))
                self.assertNotIn(str(self.home), "\n".join(cm.output))
        marketplace.add(str(repo))
        self.assertIsNone(marketplace.remove("example")["leftover"])
        self.assertFalse(cache.exists())


class RefreshTests(MarketplaceTestCase):
    def test_update_moves_pin_and_reports_diff(self):
        repo = self.index_repo()
        marketplace.add(str(repo))
        old = head(repo)
        write_plugin(repo / "plugins" / "demo", {**MANIFEST, "version": "0.2.0"})
        write_plugin(repo / "plugins" / "fresh", {**MANIFEST, "id": "fresh"})
        git(repo, "add", ".")
        git(repo, "commit", "--quiet", "-m", "0.2.0")
        plugins = head(repo)
        demo = build_entry(repo, plugins)
        fresh = {**build_entry(repo, plugins, "fresh"), "yanked": True}
        state = loader.read_state()
        state["enabled"]["demo"] = {"sha256": "c" * 64, "version": "0.1.0"}
        state.setdefault("sources", {})["demo"] = {"source": "x", "commit": old, "marketplace": "example"}
        loader.write_state(state)
        new = self.commit_index(repo, "example", [demo, fresh])
        done = marketplace.refresh("example")
        self.assertEqual(1, len(done["marketplaces"]))
        result = done["marketplaces"][0]
        self.assertEqual((old, new), (result["from"], result["to"]))
        self.assertTrue(result["changed"])
        self.assertEqual(["fresh"], result["diff"]["added"])
        self.assertEqual([], result["diff"]["removed"])
        self.assertEqual([{"id": "demo", "from": "0.1.0", "to": "0.2.0"}], result["diff"]["updated"])
        self.assertEqual(["fresh"], result["diff"]["yanked"])
        self.assertEqual(["demo"], result["installed_updates"])
        self.assertEqual(new, marketplace.read_state()["marketplaces"]["example"]["commit"])
        again = marketplace.refresh()
        self.assertFalse(again["marketplaces"][0]["changed"])

    def test_update_with_commit_rolls_back(self):
        repo = self.index_repo()
        first = head(repo)
        marketplace.add(str(repo))
        self.commit_index(repo, "example", [])
        marketplace.refresh("example")
        self.assertEqual([], marketplace.load_index("example")[1]["plugins"])
        done = marketplace.refresh("example", commit=first, allow_rollback=True)
        self.assertTrue(done["marketplaces"][0]["rollback"])
        self.assertEqual(first, done["marketplaces"][0]["to"])
        self.assertEqual(["demo"], done["marketplaces"][0]["diff"]["added"])
        self.assertEqual(first, marketplace.read_state()["marketplaces"]["example"]["commit"])
        with self.assertRaises(UsageError):
            marketplace.refresh(None, commit=first)
        with self.assertRaises(ValueError):
            marketplace.refresh("example", commit="abc")

    def test_update_refuses_an_index_that_renamed_itself(self):
        repo = self.index_repo()
        marketplace.add(str(repo))
        self.commit_index(repo, "other-name", [])
        with self.assertRaises(ValueError) as ctx:
            marketplace.refresh("example")
        self.assertIn("other-name", str(ctx.exception))
        self.assertNotEqual(head(repo), marketplace.read_state()["marketplaces"]["example"]["commit"])

    def test_update_exits_1_when_every_marketplace_failed(self):
        """Without --marketplace, a run where all failed used to exit with 0; one ok and one failed is still 0."""
        alpha = self.index_repo(name="alpha", folder="a")
        beta = self.index_repo(name="beta", folder="b")
        marketplace.add(str(alpha))
        marketplace.add(str(beta))
        runtime.force_rmtree(alpha)
        partial = run_cli("plugins", "--action", "marketplace-update", env=self.env())
        self.assertEqual(["alpha"], partial["failed"])
        self.assertIn("error", partial["marketplaces"][0])
        self.assertFalse(partial["marketplaces"][1]["changed"])

        runtime.force_rmtree(beta)
        err = run_cli("plugins", "--action", "marketplace-update", expect=1, env=self.env())
        self.assertIn("alpha", err["error"])
        self.assertIn("beta", err["error"])
        self.assertIn("No marketplace was updated", err["error"])
        with self.assertRaises(ValueError):
            marketplace.refresh()

    def test_a_disk_error_in_one_marketplace_does_not_stop_the_others(self):
        alpha = self.index_repo(name="alpha", folder="a")
        beta = self.index_repo(name="beta", folder="b")
        marketplace.add(str(alpha))
        marketplace.add(str(beta))
        new_alpha = self.commit_index(alpha, "alpha", [])
        new_beta = self.commit_index(beta, "beta", [])
        real_write = marketplace._write_cache

        def alpha_cannot_write(name, data):
            if name == "alpha":
                raise PermissionError(13, "Permission denied", str(marketplace.cache_path(name)))
            return real_write(name, data)

        with patch.object(marketplace, "_write_cache", side_effect=alpha_cannot_write):
            done = marketplace.refresh()
        self.assertEqual(["alpha"], done["failed"])
        rows = {row["name"]: row for row in done["marketplaces"]}
        self.assertIn("permission denied", rows["alpha"]["error"])
        self.assertNotIn(str(self.home), rows["alpha"]["error"])
        self.assertTrue(rows["beta"]["changed"])
        commits = {name: record["commit"] for name, record in marketplace.read_state()["marketplaces"].items()}
        self.assertEqual(new_beta, commits["beta"])
        self.assertNotEqual(new_alpha, commits["alpha"])

        self.commit_index(beta, "beta", [build_entry(beta, head(beta))])
        with (
            patch.object(marketplace, "_write_cache", side_effect=PermissionError(13, "Permission denied")),
            self.assertRaises(ValueError) as ctx,
        ):
            marketplace.refresh()
        self.assertIn("No marketplace was updated", str(ctx.exception))


class PolicyTests(MarketplaceTestCase):
    def test_policy_hides_restricted_marketplace(self):
        marketplace.add(str(self.index_repo(name="alpha", folder="a")))
        marketplace.add(str(self.index_repo(name="beta", folder="b")))
        marketplace.set_policy(frozenset({"alpha"}))
        self.assertTrue(marketplace.allowed("alpha"))
        self.assertFalse(marketplace.allowed("beta"))
        self.assertEqual(["alpha"], [pin.name for pin, _ in marketplace.pinned_indexes()])
        rows = {row["name"]: row["allowed"] for row in marketplace.listing()["marketplaces"]}
        self.assertEqual({"alpha": True, "beta": False}, rows)
        with self.assertRaises(ValueError):
            marketplace.refresh("beta")
        skipped = marketplace.refresh()
        self.assertEqual(
            {"alpha": False, "beta": True}, {r["name"]: r.get("skipped", False) for r in skipped["marketplaces"]}
        )
        marketplace.set_policy(frozenset())
        self.assertEqual([], marketplace.pinned_indexes())
        with self.assertRaises(ValueError) as ctx:
            marketplace.add(str(self.index_repo(name="gamma", folder="g")))
        self.assertIn("The workspace profile", str(ctx.exception))
        marketplace.set_policy(None)
        self.assertEqual(["alpha", "beta"], [pin.name for pin, _ in marketplace.pinned_indexes()])

    def test_set_policy_none_restores_all(self):
        marketplace.add(str(self.index_repo(name="alpha", folder="a")))
        marketplace.add(str(self.index_repo(name="beta", folder="b")))
        marketplace.set_policy(frozenset())
        self.assertEqual([], marketplace.pinned_indexes())
        self.assertEqual([False, False], [row["allowed"] for row in marketplace.summary()])
        marketplace.set_policy(None)
        self.assertEqual(["alpha", "beta"], [pin.name for pin, _ in marketplace.pinned_indexes()])
        self.assertEqual([True, True], [row["allowed"] for row in marketplace.summary()])
        with self.assertRaises(TypeError):
            marketplace.set_policy("alpha")

    def test_default_policy_reads_the_profile_ceiling(self):
        marketplace.add(str(self.index_repo()))
        with patch("getbrolls.profile.marketplace_ceiling", return_value=frozenset({"other"})):
            self.assertFalse(marketplace.allowed("example"))
            self.assertEqual([], marketplace.pinned_indexes())
        with patch("getbrolls.profile.marketplace_ceiling", return_value=None):
            self.assertTrue(marketplace.allowed("example"))


class CliTests(MarketplaceTestCase):
    def test_cli_add_list_update_remove(self):
        repo = self.index_repo()
        added = run_cli("plugins", "--action", "marketplace-add", "--source", str(repo), env=self.env())
        self.assertTrue(added["added"])
        listed = run_cli("plugins", "--action", "marketplace-list", env=self.env())
        self.assertEqual(["example"], [row["name"] for row in listed["marketplaces"]])
        updated = run_cli("plugins", "--action", "marketplace-update", "--marketplace", "example", env=self.env())
        self.assertFalse(updated["marketplaces"][0]["changed"])
        removed = run_cli("plugins", "--action", "marketplace-remove", "--marketplace", "example", env=self.env())
        self.assertTrue(removed["removed"])

    def test_marketplace_list_is_read_only(self):
        self.assertIn(("plugins", "marketplace-list"), runtime.READ_ONLY_ACTIONS)
        self.assertNotIn(("plugins", "marketplace-add"), runtime.READ_ONLY_ACTIONS)

    def test_cli_flag_misuse_is_a_usage_error(self):
        for args in (
            ("--action", "marketplace-add"),
            ("--action", "marketplace-add", "--source", "x", "--subdir", "a"),
            ("--action", "marketplace-remove"),
            ("--action", "marketplace-list", "--commit", "a" * 40),
            ("--action", "list", "--marketplace", "example"),
            ("--action", "install", "--source", "x", "--marketplace", "example"),
            ("--action", "marketplace-update", "--ref", "main"),
            ("--action", "marketplace-update", "--commit", "a" * 40),
        ):
            with self.subTest(args=args):
                run_cli("plugins", *args, expect=2, env=self.env())

    def test_invalid_marketplace_name_is_a_usage_error_everywhere(self):
        """The same invalid name used to be exit 2 in remove, and exit 1 in update and in search."""
        for action, extra in (
            ("marketplace-remove", ()),
            ("marketplace-update", ()),
            ("search", ("--query", "demo")),
        ):
            with self.subTest(action=action):
                err = run_cli(
                    "plugins", "--action", action, "--marketplace", "Bad Name!", *extra, expect=2, env=self.env()
                )
                self.assertEqual("USAGE_ERROR", err["error_code"])
                self.assertIn("Bad Name!", err["error"])
        for call in (lambda: marketplace.refresh("Bad Name!"), lambda: marketplace.load_index("Bad Name!")):
            with self.assertRaises(UsageError):
                call()


class SearchTests(MarketplaceTestCase):
    def two_marketplaces(self):
        """`alpha`: demo (installed), old→demo renamed, extra yanked and deprecated; `beta`: demo and zeta."""
        alpha = self.index_repo(name="alpha", folder="a")
        write_plugin(alpha / "plugins" / "extra", {**MANIFEST, "id": "extra", "description": "Rain sounds"})
        git(alpha, "add", ".")
        git(alpha, "commit", "--quiet", "-m", "extra")
        commit = head(alpha)
        extra = {
            **build_entry(alpha, commit, "extra"),
            "yanked": True,
            "deprecated": {"reason": "use demo", "replacement": "demo"},
        }
        self.commit_index(alpha, "alpha", [build_entry(alpha, commit), extra], renames={"old": "demo"})
        beta = self.index_repo(name="beta", folder="b")
        write_plugin(beta / "plugins" / "zeta", {**MANIFEST, "id": "zeta", "description": "Local DEMO archive"})
        git(beta, "add", ".")
        git(beta, "commit", "--quiet", "-m", "zeta")
        commit = head(beta)
        self.commit_index(beta, "beta", [build_entry(beta, commit, "zeta"), build_entry(beta, commit)])
        marketplace.add(str(alpha))
        marketplace.add(str(beta))
        (loader.plugins_root() / "demo").mkdir(parents=True)
        state = loader.read_state()
        state["enabled"]["demo"] = {"sha256": "c" * 64, "version": "0.1.0"}
        state.setdefault("sources", {})["demo"] = {"source": "x", "commit": "a" * 40, "marketplace": "alpha"}
        loader.write_state(state)

    def test_search_matches_id_and_description_sorted(self):
        self.two_marketplaces()
        found = marketplace.search("demo")
        keys = [(row["id"], row["marketplace"]) for row in found["results"]]
        self.assertEqual([("demo", "alpha"), ("demo", "beta"), ("zeta", "beta")], keys)
        self.assertEqual(["alpha", "beta"], found["marketplaces"])
        self.assertEqual(["extra"], [row["id"] for row in marketplace.search("RAIN")["results"]])
        self.assertEqual(3 + 1, len(marketplace.search("provider")["results"]))
        self.assertEqual([], marketplace.search("none-of-that")["results"])
        with self.assertRaises(UsageError):
            marketplace.search("  ")

    def test_search_flags_installed_yanked_deprecated_renamed(self):
        self.two_marketplaces()
        rows = {(row["id"], row["marketplace"]): row for row in marketplace.search("e")["results"]}
        demo = rows[("demo", "alpha")]
        self.assertEqual({"version": "0.1.0", "marketplace": "alpha"}, demo["installed"])
        self.assertEqual("community", demo["tier"])
        self.assertFalse(demo["yanked"])
        self.assertEqual(["plugins", "--action", "install", "--id", "demo@alpha"], suggested_argv(demo["install"]))
        self.assertEqual({"version": "0.1.0", "marketplace": "alpha"}, rows[("demo", "beta")]["installed"])
        self.assertIsNone(rows[("zeta", "beta")]["installed"])
        extra = rows[("extra", "alpha")]
        self.assertTrue(extra["yanked"])
        self.assertIsNone(extra["install"])
        self.assertEqual({"reason": "use demo", "replacement": "demo"}, extra["deprecated"])
        renamed = marketplace.search("old")["results"]
        self.assertEqual(1, len(renamed))
        self.assertEqual(
            ("old", "alpha", "demo"), (renamed[0]["id"], renamed[0]["marketplace"], renamed[0]["renamed_to"])
        )
        self.assertEqual(demo["install"], renamed[0]["install"])

    def test_search_never_touches_network(self):
        self.two_marketplaces()
        with self.no_network(), patch.object(materialize, "_run_git", side_effect=AssertionError("network")):
            self.assertEqual(3, len(marketplace.search("demo")["results"]))
            run = run_cli("plugins", "--action", "search", "--query", "demo", env=self.env())
        self.assertEqual(3, len(run["results"]))

    def test_search_respects_policy_and_marketplace_filter(self):
        self.two_marketplaces()
        only_beta = marketplace.search("demo", marketplace="beta")
        self.assertEqual({"beta"}, {row["marketplace"] for row in only_beta["results"]})
        with self.assertRaises(ValueError):
            marketplace.search("demo", marketplace="gamma")
        marketplace.set_policy(frozenset({"alpha"}))
        self.assertEqual({"alpha"}, {row["marketplace"] for row in marketplace.search("demo")["results"]})
        with self.assertRaises(ValueError):
            marketplace.search("demo", marketplace="beta")

    def test_search_cli_flags(self):
        self.assertIn(("plugins", "search"), runtime.READ_ONLY_ACTIONS)
        run_cli("plugins", "--action", "search", expect=2, env=self.env())
        run_cli("plugins", "--action", "list", "--query", "x", expect=2, env=self.env())
        run_cli("plugins", "--action", "search", "--query", "x", "--commit", "a" * 40, expect=2, env=self.env())
        empty = run_cli("plugins", "--action", "search", "--query", "x", env=self.env())
        self.assertEqual([], empty["results"])


if __name__ == "__main__":
    unittest.main()
