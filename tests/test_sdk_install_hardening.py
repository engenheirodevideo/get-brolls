"""Hardened install/pin: nested VCS, ":"/"\\\\" and a separate clone, a sweep that
checks, the scaffold README, a `.git` that is not a folder, the list of files in the preview and
plugin bytecode."""

import os
import subprocess
import sys
import tempfile
import time
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

import _isolation  # noqa: F401  (import effect: sets GB_HOME)  # pylint: disable=unused-import
from test_repository import _logical_units
from test_sdk_install import HAS_GIT, InstallTestCase, git, head, write_plugin
from test_sdk_loader import MANIFEST, PLUGIN_CODE

from getbrolls import runtime
from getbrolls.sdk import git_source, loader, materialize, plugin_state, remove, scaffold, staging
from getbrolls.sdk import install as install_mod
from getbrolls.sdk.files import counted_files
from getbrolls.sdk.registry import get_registry, reset_registry


class VcsComponentTests(unittest.TestCase):
    def test_every_vcs_component_and_windows_alias_is_refused(self):
        for bad in (
            "x/.hg/store",
            ".svn/entries",
            "a/.HG./x",
            "a/.svn /x",
            "a/HG~1/x",
            "a/SVN~1/x",
            ".git/config",
            "a/b:c/d.py",
            "a/.git::$INDEX_ALLOCATION/config",
            "a\\b.py",
        ):
            with self.subTest(path=bad), self.assertRaises(ValueError):
                materialize._refuse_git_path_component(bad)
        for good in ("plugin.py", "hgrc.txt", "svnkit/a.py", ".gitattributes", "docs/.hgignore"):
            materialize._refuse_git_path_component(good)


class FolderInstallHardeningTests(InstallTestCase):
    def test_nested_vcs_folder_is_refused_and_junk_is_not_copied(self):
        source = write_plugin(self.work / "demo_src")
        (source / "desktop.ini").write_text("[.ShellClassInfo]\n", encoding="utf-8")
        (source / "Thumbs.db").write_bytes(b"x")
        preview = install_mod.install(str(source), confirm=False)
        install_mod.install(str(source), confirm=True, expect=preview["plugin"]["sha256"])
        installed = self.home / "plugins" / "demo"
        self.assertFalse((installed / "desktop.ini").exists())
        self.assertFalse((installed / "Thumbs.db").exists())

        other = write_plugin(self.work / "other_src", {**MANIFEST, "id": "other"})
        (other / "vendor" / ".hg").mkdir(parents=True)
        (other / "vendor" / ".hg" / "hgrc").write_text("[hooks]\n", encoding="utf-8")
        with self.assertRaises(ValueError) as caught:
            install_mod.install(str(other), confirm=False)
        self.assertIn(".hg", str(caught.exception))

    def test_preview_lists_the_files(self):
        source = write_plugin(self.work / "demo_src")
        (source / "README.md").write_text("hi\n", encoding="utf-8")
        preview = install_mod.install(str(source), confirm=False)
        files = preview["plugin"]["files"]
        self.assertEqual(3, files["count"])
        self.assertEqual(["README.md", "getbrolls-plugin.json", "plugin.py"], files["names"])
        self.assertFalse(files["truncated"])

    def test_unconfirmed_gitfile_is_refused(self):
        source = write_plugin(self.work / "demo_src")
        (source / ".git").write_text("gitdir: /in/another/place\n", encoding="utf-8")
        with self.assertRaises(ValueError) as context:
            install_mod.install(str(source), confirm=False)
        self.assertIn(".git", str(context.exception))
        self.assertEqual([], self.leftover_staging())


class CountedFilesOrderTests(InstallTestCase):
    """The order of `files.counted_files` (and with it `folder_digest` and the preview of
    files) must not depend on `Path.__lt__`: in the real `WindowsPath` that comparison
    ignores case, so `getbrolls-plugin.json` would come before `README.md`. A patch
    simulates that comparison, to prove that the code still sorts by code point."""

    @staticmethod
    def _casefold_lt(path_obj, other):
        return str(path_obj).casefold() < str(other).casefold()

    def test_order_is_code_point_stable_even_if_path_comparison_is_case_insensitive(self):
        folder = self.work / "mixed_case"
        folder.mkdir()
        for name in ("getbrolls-plugin.json", "README.md", "plugin.py"):
            (folder / name).write_text("x", encoding="utf-8")

        with patch.object(Path, "__lt__", self._casefold_lt):
            names = [rel.as_posix() for rel, _path in counted_files(folder)]
            digest_under_case_insensitive_cmp = loader.folder_digest(folder)

        self.assertEqual(["README.md", "getbrolls-plugin.json", "plugin.py"], names)
        self.assertEqual(digest_under_case_insensitive_cmp, loader.folder_digest(folder))

    def test_sub_directory_sorts_before_sibling_file_matching_the_previous_posix_order(self):
        """Sorting by the whole POSIX string (`rel.as_posix()`) would invert this
        pair, because `.` comes before `/` in a string comparison. That would change
        the pin on POSIX too, not only on Windows. `rel.parts` (a tuple per
        component) gives the SAME order that `sorted(Path...)` always gave:
        `sub/x.py` before `sub.py`, because the tuple compares `"sub"` with
        `"sub.py"` first (and `"sub"` is a prefix, so it is "smaller")."""
        folder = self.work / "sub_vs_file"
        folder.mkdir()
        (folder / "sub").mkdir()
        (folder / "sub" / "x.py").write_text("x", encoding="utf-8")
        (folder / "sub.py").write_text("x", encoding="utf-8")

        names = [rel.as_posix() for rel, _path in counted_files(folder)]
        self.assertEqual(["sub/x.py", "sub.py"], names)


class LoaderVcsTests(InstallTestCase):
    def test_nested_vcs_in_an_installed_plugin_makes_it_invalid(self):
        folder = self.install()
        loader.enable("demo", confirm=True)
        (folder / "vendor" / ".svn").mkdir(parents=True)
        (folder / "vendor" / ".svn" / "x.py").write_text("print('outside the hash')\n", encoding="utf-8")
        row = loader.inventory()[0]
        self.assertEqual("invalid", row["status"])
        self.assertIn(".svn", row["reason"])

    def test_only_the_top_level_git_is_left_out_of_the_digest(self):
        folder = self.install()
        before = loader.folder_digest(folder)
        (folder / ".hg").mkdir()
        (folder / ".hg" / "hgrc").write_text("[x]\n", encoding="utf-8")
        self.assertNotEqual(before, loader.folder_digest(folder))


class SweepTests(InstallTestCase):
    """`.old-*` goes back to its place only if its manifest can be read and the id matches."""

    def stale_old(self, plugin_id):
        (self.home / "plugins").mkdir(parents=True, exist_ok=True)
        epoch = int(time.time()) - (staging.STALE_STAGING_MAX_AGE_S + 60)
        return self.home / "plugins" / f".old-{epoch}-{plugin_id}-{uuid.uuid4().hex}"

    def test_empty_or_foreign_old_folder_is_deleted_not_restored(self):
        empty = self.stale_old("demo")
        empty.mkdir()
        foreign = self.stale_old("foreign")
        write_plugin(foreign, {**MANIFEST, "id": "other"})
        # Both ids are still in plugins.json: the check of the content (`_restorable`) refuses
        # them, not the rule about the removed id.
        pin = {"sha256": "0" * 64, "version": "0.1.0"}
        loader.write_state({"enabled": {"demo": pin}, "last_pins": {"foreign": pin}})
        staging._sweep_stale_staging()
        self.assertFalse(empty.exists())
        self.assertFalse(foreign.exists())
        self.assertFalse((self.home / "plugins" / "demo").exists())
        self.assertFalse((self.home / "plugins" / "foreign").exists())

    def test_old_folder_with_an_invalid_plugin_id_in_its_name_is_left_alone(self):
        corrupt = self.stale_old("Bad Name")
        corrupt.mkdir()
        staging._sweep_stale_staging()
        self.assertTrue(corrupt.is_dir(), "a name that is no plugin id is never used as a path")

    def test_old_folder_is_deleted_when_the_plugin_is_back_in_place(self):
        retired = self.stale_old("demo")
        write_plugin(retired)
        write_plugin(self.home / "plugins" / "demo")
        loader.write_state({"enabled": {"demo": {"sha256": "0" * 64, "version": "0.1.0"}}})
        staging._sweep_stale_staging()
        self.assertFalse(retired.exists())
        self.assertTrue((self.home / "plugins" / "demo" / "plugin.py").is_file())

    def test_old_folder_is_left_alone_when_the_state_file_cannot_be_read(self):
        retired = self.stale_old("demo")
        write_plugin(retired)
        with patch.object(loader, "read_state", side_effect=ValueError("corrupt")):
            staging._sweep_stale_staging()
        self.assertTrue((retired / "plugin.py").is_file())
        self.assertFalse((self.home / "plugins" / "demo").exists())

    def test_a_folder_that_cannot_be_swept_does_not_stop_the_caller(self):
        retired = self.stale_old("demo")
        write_plugin(retired)
        loader.write_state({"enabled": {"demo": {"sha256": "0" * 64, "version": "0.1.0"}}})
        with patch.object(staging.effects, "replace", side_effect=OSError("racing process")):
            staging._sweep_stale_staging()
        self.assertTrue((retired / "plugin.py").is_file(), "left for the next sweep")

    def test_a_staging_name_is_hidden_even_from_an_error_type_with_its_own_constructor(self):
        class PickyError(ValueError):
            def __init__(self, code, detail):
                super().__init__(f"{code}: {detail}")

        name = f".install-{int(time.time())}-{uuid.uuid4().hex}"
        with self.assertRaises(ValueError) as raised, staging._staging_names_hidden():
            raise PickyError("E1", f"Plugin {name}: broken")
        self.assertEqual("E1: Plugin from the origin: broken", str(raised.exception))
        self.assertNotIn(name, str(raised.exception))
        self.assertNotIn(".install-", str(raised.exception))

    def test_matching_old_folder_is_restored(self):
        retired = self.stale_old("demo")
        write_plugin(retired)
        # As an interrupted update leaves it: plugins.json still pins the plugin.
        loader.write_state({"enabled": {"demo": {"sha256": loader.folder_digest(retired), "version": "0.1.0"}}})
        staging._sweep_stale_staging()
        self.assertTrue((self.home / "plugins" / "demo" / "plugin.py").is_file())

    def test_stale_old_folder_never_resurrects_a_removed_plugin(self):
        """An update interrupted during the cleanup leaves an `.old-*`; `remove --yes` takes the
        plugin out; the sweep hours later must not bring it back."""
        source = write_plugin(self.work / "demo_src")
        sha = install_mod.install(str(source), confirm=False)["plugin"]["sha256"]
        install_mod.install(str(source), confirm=True, expect=sha)
        write_plugin(source, {**MANIFEST, "version": "0.2.0"}, PLUGIN_CODE + "\n# v0.2\n")
        sha2 = install_mod.update("demo", confirm=False)["plugin"]["sha256"]
        real_rmtree = runtime.force_rmtree

        def interrupted(path):
            if Path(path).name.startswith(".old-"):
                raise KeyboardInterrupt
            return real_rmtree(path)

        with patch.object(runtime, "force_rmtree", interrupted), self.assertRaises(KeyboardInterrupt):
            install_mod.update("demo", confirm=True, expect=sha2)
        self.assertEqual(1, len([p for p in (self.home / "plugins").iterdir() if p.name.startswith(".old-")]))
        remove.remove("demo", confirm=True)

        later = time.time() + 2 * 3600
        with patch("time.time", return_value=later):
            staging._sweep_stale_staging()
        self.assertFalse((self.home / "plugins" / "demo").exists())
        self.assertEqual([], self.leftover_staging())
        self.assertEqual([], loader.inventory())

    def test_double_failure_rollback_names_both_folders_and_keeps_the_old_content(self):
        source = write_plugin(self.work / "demo_src")
        preview = install_mod.install(str(source), confirm=False)
        install_mod.install(str(source), confirm=True, expect=preview["plugin"]["sha256"])
        write_plugin(source, {**MANIFEST, "version": "0.2.0"}, PLUGIN_CODE + "\n# v0.2\n")
        preview2 = install_mod.update("demo", confirm=False)

        real_replace = os.replace

        def flaky(src, dst):
            # Moving the current folder out (and writing plugins.json) works; the new swap (`.install-*`) and
            # the rollback (`.old-*`) fail.
            if Path(src).name.startswith((".install-", ".old-")):
                raise OSError("simulated failure")
            return real_replace(src, dst)

        with patch("getbrolls.sdk.install.os.replace", side_effect=flaky), self.assertRaises(ValueError) as caught:
            install_mod.update("demo", confirm=True, expect=preview2["plugin"]["sha256"])
        self.assertIn("undoing it also failed", str(caught.exception))
        retired = [p for p in (self.home / "plugins").iterdir() if p.name.startswith(".old-")]
        self.assertEqual(1, len(retired))
        self.assertEqual(PLUGIN_CODE, (retired[0] / "plugin.py").read_text(encoding="utf-8"))


class UpdatePinThenMoveTests(InstallTestCase):
    """`update` writes the pin before it swaps the folder, like `install`: no failure leaves new code
    with the old pin (or the other way round)."""

    def installed_with_update(self):
        source = write_plugin(self.work / "demo_src")
        sha = install_mod.install(str(source), confirm=False)["plugin"]["sha256"]
        install_mod.install(str(source), confirm=True, expect=sha)
        write_plugin(source, {**MANIFEST, "version": "0.2.0"}, PLUGIN_CODE + "\n# v0.2\n")
        return sha, install_mod.update("demo", confirm=False)["plugin"]["sha256"]

    def assert_old_plugin_still_runs(self, sha):
        reset_registry()
        row = loader.inventory()[0]
        self.assertEqual(("enabled", "0.1.0"), (row["status"], row["version"]))
        self.assertEqual(sha, loader.read_state()["enabled"]["demo"]["sha256"])
        self.assertEqual(PLUGIN_CODE, (self.home / "plugins" / "demo" / "plugin.py").read_text(encoding="utf-8"))
        self.assertIn("demo", get_registry().provider_names())
        self.assertEqual([], [p.name for p in (self.home / "plugins").iterdir() if p.name.startswith(".")])

    def test_a_pin_that_cannot_be_written_leaves_the_old_content_in_place(self):
        sha, sha2 = self.installed_with_update()
        with (
            patch.object(plugin_state, "write_state", side_effect=OSError(28, "No space left on device")),
            self.assertRaises(OSError),
        ):
            install_mod.update("demo", confirm=True, expect=sha2)
        self.assert_old_plugin_still_runs(sha)

    def test_a_failed_swap_puts_the_old_pin_back(self):
        sha, sha2 = self.installed_with_update()
        real_replace = os.replace

        def swap_fails(src, dst):
            if Path(src).name.startswith(".install-"):
                raise OSError("simulated failure")
            return real_replace(src, dst)

        with patch("getbrolls.sdk.install.os.replace", side_effect=swap_fails), self.assertRaises(OSError):
            install_mod.update("demo", confirm=True, expect=sha2)
        self.assert_old_plugin_still_runs(sha)

    def test_a_successful_update_pins_the_new_content(self):
        _sha, sha2 = self.installed_with_update()
        install_mod.update("demo", confirm=True, expect=sha2)
        reset_registry()
        row = loader.inventory()[0]
        self.assertEqual(("enabled", "0.2.0"), (row["status"], row["version"]))
        self.assertEqual(sha2, loader.read_state()["enabled"]["demo"]["sha256"])


class ScaffoldReadmeTests(unittest.TestCase):
    """The README that the scaffold generates never says `--yes` without `--expect`."""

    def test_generated_readme_pairs_yes_with_expect(self):
        action_re = __import__("re").compile(r"--action\s+(install|update)\b")
        for kind in scaffold.KINDS:
            with self.subTest(kind=kind), tempfile.TemporaryDirectory() as tmp:
                out = scaffold.new("my_plugin", kind, tmp)
                text = (Path(out["created"]) / "README.md").read_text(encoding="utf-8")
                for unit in _logical_units(text):
                    if action_re.search(unit) and "--yes" in unit:
                        self.assertIn("--expect", unit, unit)


class BytecodeTests(InstallTestCase):
    """A plugin with a sibling module must not suspend itself with `__pycache__`."""

    def test_two_module_plugin_stays_enabled_after_use(self):
        code = (
            "import sys\nfrom pathlib import Path\n\n"
            "sys.path.insert(0, str(Path(__file__).parent))\n"
            "import helper_demo_bytecode\n\n" + PLUGIN_CODE
        )
        folder = self.install(code=code)
        (folder / "helper_demo_bytecode.py").write_text("VALUE = 1\n", encoding="utf-8")
        loader.enable("demo", confirm=True)
        previous = sys.dont_write_bytecode
        sys.dont_write_bytecode = False
        self.addCleanup(setattr, sys, "dont_write_bytecode", previous)
        self.addCleanup(sys.modules.pop, "helper_demo_bytecode", None)
        self.addCleanup(lambda: sys.path.remove(str(folder)) if str(folder) in sys.path else None)
        self.assertIn("demo", get_registry().provider_names())
        self.assertFalse((folder / "__pycache__").exists())
        reset_registry()
        self.assertEqual("enabled", loader.inventory()[0]["status"])


class BytecodeOnlyWhenPluginLoadsTests(InstallTestCase):
    """`disable_bytecode()` touches `sys.dont_write_bytecode` only when there is an
    `enabled` row to load. Before, it ran at the top of `load_enabled` even with no
    plugin at all, which turned off the `.pyc` cache, in an installation without
    plugins, for the core's own modules that `providers`/`search`/`doctor` import
    later (lazily)."""

    def test_no_enabled_plugin_leaves_the_flag_untouched(self):
        previous = sys.dont_write_bytecode
        sys.dont_write_bytecode = False
        self.addCleanup(setattr, sys, "dont_write_bytecode", previous)
        get_registry()
        self.assertFalse(sys.dont_write_bytecode)

    def test_an_enabled_plugin_still_turns_it_on(self):
        self.install(code=PLUGIN_CODE)
        loader.enable("demo", confirm=True)
        reset_registry()
        previous = sys.dont_write_bytecode
        sys.dont_write_bytecode = False
        self.addCleanup(setattr, sys, "dont_write_bytecode", previous)
        get_registry()
        self.assertTrue(sys.dont_write_bytecode)


@unittest.skipUnless(HAS_GIT, "git required")
class GitTestHelperIsolationTests(InstallTestCase):
    """The `git()` helper of the tests ignores gpgsign and hooks from the config of whoever runs them."""

    def test_helper_commit_survives_a_hostile_global_config(self):
        hooks = self.work / "hooks"
        hooks.mkdir()
        hook = hooks / "pre-commit"
        hook.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
        hook.chmod(0o755)
        cfg = self.work / "hostile.gitconfig"
        cfg.write_text(f"[commit]\n\tgpgsign = true\n[core]\n\thooksPath = {hooks.as_posix()}\n", encoding="utf-8")
        with patch.dict(os.environ, {"GIT_CONFIG_GLOBAL": str(cfg)}):
            folder = write_plugin(self.work / "hostile_repo")
            git(folder, "init", "--quiet")
            git(folder, "add", ".")
            git(folder, "commit", "--quiet", "-m", "ok")
        self.assertEqual(40, len(head(folder)))


@unittest.skipUnless(HAS_GIT, "git required")
class GitHardeningTests(InstallTestCase):
    def repo(self, name="demo_repo"):
        folder = write_plugin(self.work / name)
        git(folder, "init", "--quiet")
        git(folder, "add", ".")
        git(folder, "commit", "--quiet", "-m", "v0.1.0")
        return folder

    def add_blob(self, repo, path, text):
        blob = subprocess.run(
            ["git", "hash-object", "-w", "--stdin"], cwd=repo, check=True, capture_output=True, text=True, input=text
        ).stdout.strip()
        subprocess.run(
            ["git", "update-index", "--add", "--cacheinfo", f"100644,{blob},{path}"],
            cwd=repo,
            check=True,
            capture_output=True,
        )
        git(repo, "commit", "--quiet", "-m", f"add {path}")

    def test_hg_and_svn_from_git_history_are_refused(self):
        for index, path in enumerate(("vendor/.hg/hgrc", ".svn/entries")):
            with self.subTest(path=path):
                # One folder per subtest: a repository left over from the previous one (Git
                # for Windows leaves read-only objects) never contaminates the next.
                repo = self.repo(f"demo_repo_{index}")
                self.add_blob(repo, path, "x\n")
                with self.assertRaises(ValueError):
                    install_mod.install(str(repo), confirm=False)
                self.assertEqual([], self.leftover_staging())

    def test_materialized_tree_never_shares_the_clone_folder(self):
        repo = self.repo()
        seen = {}
        real_write = materialize._write_tree_entry

        def spy(dest, root, path, mode, content):
            seen.setdefault("git_in_dest", (Path(dest) / ".git").exists())
            return real_write(dest, root, path, mode, content)

        with patch.object(materialize, "_write_tree_entry", side_effect=spy):
            preview = install_mod.install(str(repo), confirm=False)
        self.assertIs(False, seen["git_in_dest"])
        self.assertIsInstance(preview["plugin"]["commit"], str)
        self.assertEqual([], self.leftover_staging())


@unittest.skipUnless(HAS_GIT, "git required")
class WorktreeSourceTests(InstallTestCase):
    """A git worktree (`.git` is a `gitdir: …` file) is a repository, checked by git
    itself; a link in place of `.git` and a broken gitfile are still refused."""

    def worktree(self):
        repo = write_plugin(self.work / "main_repo")
        git(repo, "init", "--quiet")
        git(repo, "add", ".")
        git(repo, "commit", "--quiet", "-m", "plugin")
        tree = self.work / "side"
        git(repo, "worktree", "add", "--quiet", "-b", "side", str(tree))
        write_plugin(tree, {**MANIFEST, "version": "0.2.0"})
        git(tree, "commit", "--quiet", "-am", "side")
        return repo, tree

    def test_worktree_folder_installs_by_commit(self):
        repo, tree = self.worktree()
        self.assertTrue((tree / ".git").is_file())
        self.assertIsInstance(git_source.parse_source(str(tree)), git_source.GitSource)
        preview = install_mod.install(str(tree), confirm=False)
        self.assertEqual(head(tree), preview["plugin"]["commit"])
        self.assertNotEqual(head(repo), preview["plugin"]["commit"])
        self.assertEqual("0.2.0", preview["plugin"]["version"])
        self.assertEqual(str(tree.resolve()), preview["plugin"]["source"])
        done = install_mod.install(str(tree), confirm=True, expect=preview["plugin"]["sha256"])
        self.assertTrue(done["installed"])
        self.assertFalse((loader.plugins_root() / "demo" / ".git").exists())

    def test_subfolder_of_a_worktree_with_a_copied_gitfile_is_refused(self):
        _repo, tree = self.worktree()
        inner = write_plugin(tree / "inside")
        (inner / ".git").write_text((tree / ".git").read_text(encoding="utf-8"), encoding="utf-8")
        with self.assertRaises(ValueError):
            git_source.parse_source(str(inner))

    def test_symlinked_git_file_is_refused(self):
        _repo, tree = self.worktree()
        linked = write_plugin(self.work / "linked")
        try:
            (linked / ".git").symlink_to(tree / ".git")
        except (OSError, NotImplementedError):
            self.skipTest("no symbolic links on this system")
        with self.assertRaises(ValueError):
            git_source.parse_source(str(linked))

    def test_worktree_with_a_relative_back_link_is_a_repository(self):
        _repo, tree = self.worktree()
        git_dir = Path((tree / ".git").read_text(encoding="utf-8").split(":", 1)[1].strip())
        back = git_dir / "gitdir"
        relative = os.path.relpath(tree.resolve() / ".git", git_dir.resolve())
        self.assertFalse(Path(relative).is_absolute())
        back.write_text(relative + "\n", encoding="utf-8")
        self.assertIsInstance(git_source.parse_source(str(tree)), git_source.GitSource)

    def test_gitfile_without_back_link_counts_only_for_a_submodule(self):
        _repo, tree = self.worktree()
        git_dir = Path((tree / ".git").read_text(encoding="utf-8").split(":", 1)[1].strip())
        (git_dir / "gitdir").unlink()
        with self.assertRaises(ValueError):
            git_source.parse_source(str(tree))

    def test_submodule_folder_is_a_repository(self):
        sub = write_plugin(self.work / "sub_origin")
        git(sub, "init", "--quiet")
        git(sub, "add", ".")
        git(sub, "commit", "--quiet", "-m", "sub")
        sup = self.work / "super"
        sup.mkdir()
        git(sup, "init", "--quiet")
        git(sup, "-c", "protocol.file.allow=always", "submodule", "add", "--quiet", str(sub), "plug")
        git(sup, "commit", "--quiet", "-m", "sub")
        folder = sup / "plug"
        self.assertTrue((folder / ".git").is_file())
        self.assertIsInstance(git_source.parse_source(str(folder)), git_source.GitSource)


if __name__ == "__main__":
    unittest.main()
