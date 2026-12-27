"""`plugins install/update`: folder or git, two steps, origin and commit in plugins.json.

It also covers the security hardening:

- Git never does a `checkout`; a symbolic link is refused in the materialized
  content, not in the origin; `--yes` requires an `--expect <sha256>` that matches
  the preview; the manifest is validated and the tree is limited before everything
  is copied or cloned; a corrupt `plugins.json` refuses before any mutation; the
  folder swap of `update` is undone if the second half fails; `update` does not
  turn a disabled plugin back on; a git URL with a query or a fragment is refused.
- The size of the blob is checked (through `ls-tree -l`) before any `cat-file`,
  the early pass over the manifest included; EVERY `GIT_*` variable is removed
  from the environment of git, not only a fixed list, and the fallback
  `GIT_SSH_COMMAND` (SSH in `BatchMode`) only goes in when the person has no
  override at all; the sweep of leftover folders does not delete the only copy of
  a plugin and ignores a folder too young to be a real leftover; a path with a
  `.git` component is refused, and a name collision (upper or lower case) becomes
  a clear `ValueError` instead of a raw `OSError`.
- The name collision is detected directly in the `ls-tree` listing (casefold),
  without depending on the target disk to tell upper from lower case: a real write
  that collides on disk would go unnoticed on a case-sensitive disk (Linux/CI). An
  alias of `.git` on Windows is refused too (trailing dot or space, 8.3 short name
  `GIT~1`). The creation epoch goes in the NAME of the staging folder
  (`.install-<epoch>-<uuid>`, `.old-<epoch>-<id>-<uuid>`) instead of `st_mtime`
  (which `os.replace` and `shutil.copytree` keep from the source content, so a new
  folder would look old), and no file system error in the sweep aborts whoever
  called `install` or `update`. Also, `GIT_SSL_CAINFO`, `GIT_SSL_CAPATH` and
  `GIT_SSH_VARIANT` are kept after the cleanup of `GIT_*`, and
  `git_source.has_core_ssh_command` uses `--includes`.
"""

import atexit
import errno
import json
import os
import shutil
import subprocess
import tempfile
import time
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

import _isolation  # noqa: F401  (import effect: sets GB_HOME)  # pylint: disable=unused-import
from _cli import run_cli
from _symlink import needs_symlink
from test_sdk_loader import MANIFEST, PLUGIN_CODE, LoaderTestCase

from getbrolls import runtime
from getbrolls.sdk import git_source, loader, materialize, staging
from getbrolls.sdk import install as install_mod

HAS_GIT = shutil.which("git") is not None


# MANIFEST and PLUGIN_CODE are never mutated; they are only the shared default fixture.
def write_plugin(folder, manifest=MANIFEST, code=PLUGIN_CODE):  # pylint: disable=dangerous-default-value
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "getbrolls-plugin.json").write_text(json.dumps(manifest), encoding="utf-8")
    (folder / "plugin.py").write_text(code, encoding="utf-8")
    return folder


# The git of the TESTS (which builds the origin repository) must not inherit the config
# of whoever runs the suite: `commit.gpgsign=true` would ask for a password or an agent,
# and a global hook could fail or hang the commit. Empty global config, no system config,
# no hooks and no signing. The git of the PRODUCT has its own isolation
# (`git_source.git_env`), which these tests exercise separately.
_EMPTY_GITCONFIG_FD, _EMPTY_GITCONFIG = tempfile.mkstemp(prefix="gb-test-gitconfig-")
os.close(_EMPTY_GITCONFIG_FD)
atexit.register(lambda: Path(_EMPTY_GITCONFIG).unlink(missing_ok=True))
_GIT_ISOLATION = [
    "-c",
    "commit.gpgsign=false",
    "-c",
    "tag.gpgsign=false",
    "-c",
    f"core.hooksPath={os.devnull}",
    "-c",
    "user.name=Test",
    "-c",
    "user.email=test@example.invalid",
]


def _git_test_env():
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env["GIT_CONFIG_GLOBAL"] = _EMPTY_GITCONFIG
    env["GIT_CONFIG_NOSYSTEM"] = "1"
    return env


def git(folder, *args):
    subprocess.run(
        ["git", *_GIT_ISOLATION, *args],
        cwd=folder,
        check=True,
        capture_output=True,
        env=_git_test_env(),
    )


def head(folder):
    done = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=folder, check=True, capture_output=True, text=True, env=_git_test_env()
    )
    return done.stdout.strip()


class InstallTestCase(LoaderTestCase):
    def setUp(self):
        super().setUp()
        self.work = Path(tempfile.mkdtemp(prefix="gb-src-"))
        # Git for Windows writes read-only objects: `rmtree(ignore_errors=True)` would leave
        # `.git` and the staging behind. `force_rmtree` makes them writable and deletes them.
        self.addCleanup(runtime.force_rmtree, self.work)
        self.addCleanup(runtime.force_rmtree, self.home)

    def env(self):
        return {"GB_HOME": str(self.home)}

    def state(self):
        return json.loads((self.home / "plugins.json").read_text(encoding="utf-8"))

    def leftover_staging(self):
        root = self.home / "plugins"
        if not root.exists():
            return []
        return [p.name for p in root.iterdir() if p.name.startswith((".install-", ".old-"))]


class FolderInstallTests(InstallTestCase):
    def test_install_from_a_folder_is_two_steps(self):
        source = write_plugin(self.work / "demo_src")
        # Bytecode in the origin is now refused (test_sdk_pin_integrity); this is only the happy path.
        preview = run_cli("plugins", "--action", "install", "--source", source, env=self.env())
        self.assertFalse(preview["installed"])
        self.assertEqual("demo", preview["plugin"]["id"])
        self.assertEqual(["demo.example"], preview["plugin"]["permissions"]["network"])
        self.assertIsNone(preview["plugin"]["commit"])
        self.assertIsInstance(preview["plugin"]["sha256"], str)
        self.assertFalse((self.home / "plugins" / "demo").exists())
        self.assertEqual([], [p.name for p in (self.home / "plugins").iterdir()])

        done = run_cli(
            "plugins",
            "--action",
            "install",
            "--source",
            source,
            "--yes",
            "--expect",
            preview["plugin"]["sha256"],
            env=self.env(),
        )
        self.assertTrue(done["installed"])
        self.assertTrue((self.home / "plugins" / "demo" / "plugin.py").is_file())
        self.assertFalse((self.home / "plugins" / "demo" / "__pycache__").exists())
        state = self.state()
        self.assertEqual(done["plugin"]["sha256"], state["enabled"]["demo"]["sha256"])
        self.assertEqual({"source": str(source.resolve()), "commit": None}, state["sources"]["demo"])
        self.assertEqual("demo", run_cli("providers", env=self.env())["demo"]["plugin"])

    def test_already_installed_is_refused(self):
        source = write_plugin(self.work / "demo_src")
        preview = run_cli("plugins", "--action", "install", "--source", source, env=self.env())
        run_cli(
            "plugins",
            "--action",
            "install",
            "--source",
            source,
            "--yes",
            "--expect",
            preview["plugin"]["sha256"],
            env=self.env(),
        )
        err = run_cli("plugins", "--action", "install", "--source", source, expect=1, env=self.env())
        self.assertIn("--action update", err["error"])

    @needs_symlink
    def test_symlink_in_the_source_is_refused(self):
        source = write_plugin(self.work / "demo_src")
        (source / "shortcut.txt").symlink_to(Path(tempfile.gettempdir()))
        err = run_cli("plugins", "--action", "install", "--source", source, expect=1, env=self.env())
        self.assertIn("symbolic link", err["error"])
        self.assertFalse((self.home / "plugins" / "demo").exists())

    def test_bad_sources_are_refused_without_echoing_credentials(self):
        for source in (
            "does-not/exist",
            "https://user:s3cr3t@example.com/plugin.git",
            "ftp://example.com/p",
            "https://example.com/plugin.git?x=1",
            "https://example.com/plugin.git#frag",
            "git@example.com:org/repo.git?x=1",
        ):
            with self.subTest(source=source):
                err = run_cli("plugins", "--action", "install", "--source", source, expect=2, env=self.env())
                self.assertNotIn("s3cr3t", json.dumps(err, ensure_ascii=False))
        run_cli("plugins", "--action", "install", expect=2, env=self.env())

    def test_update_needs_a_recorded_origin(self):
        self.install()
        err = run_cli("plugins", "--action", "update", "--id", "demo", expect=1, env=self.env())
        self.assertIn("plugins --action install", err["error"])

    def test_update_with_a_missing_recorded_origin_names_it(self):
        """The origin folder is gone; the refusal talks about the recorded origin, not about a --source nobody typed."""
        source = write_plugin(self.work / "demo_src")
        sha = install_mod.install(str(source), confirm=False)["plugin"]["sha256"]
        install_mod.install(str(source), confirm=True, expect=sha)
        runtime.force_rmtree(source)
        err = run_cli("plugins", "--action", "update", "--id", "demo", expect=1, env=self.env())
        self.assertIn("recorded origin", err["error"])
        self.assertIn("the folder no longer exists", err["error"])
        self.assertIn("plugins --action remove --id demo --yes", err["error"])
        self.assertIn("plugins --action install --source", err["error"])
        self.assertNotIn("--source must be", err["error"])
        self.assertTrue((self.home / "plugins" / "demo" / "plugin.py").is_file())

    def test_update_with_a_broken_gitfile_in_the_origin_says_what_to_fix(self):
        """A broken `.git` in the origin folder can be fixed in place (take the `.git` out);
        the refusal says so, without telling anyone to remove the plugin or naming a --source nobody typed."""
        source = write_plugin(self.work / "demo_src")
        sha = install_mod.install(str(source), confirm=False)["plugin"]["sha256"]
        install_mod.install(str(source), confirm=True, expect=sha)
        (source / ".git").write_text(f"gitdir: {self.work / 'gone'}\n", encoding="utf-8")
        err = run_cli("plugins", "--action", "update", "--id", "demo", expect=1, env=self.env())
        self.assertEqual("INVALID_DATA", err["error_code"])
        self.assertIn("recorded origin", err["error"])
        self.assertIn(".git", err["error"])
        self.assertIn("remove the .git", err["error"])
        self.assertNotIn("plugins --action remove", err["error"])
        self.assertNotIn("--source", err["error"])
        (source / ".git").unlink()
        run_cli("plugins", "--action", "update", "--id", "demo", env=self.env())

    def test_update_commit_on_a_folder_origin_blames_the_flag_not_the_origin(self):
        """The recorded origin (a regular folder) still works; only the --commit is wrong.
        Telling the person to remove and reinstall would be a destructive step for nothing."""
        source = write_plugin(self.work / "demo_src")
        sha = install_mod.install(str(source), confirm=False)["plugin"]["sha256"]
        install_mod.install(str(source), confirm=True, expect=sha)
        err = run_cli("plugins", "--action", "update", "--id", "demo", "--commit", "a" * 40, expect=1, env=self.env())
        self.assertEqual("INVALID_DATA", err["error_code"])
        self.assertIn("--commit", err["error"])
        self.assertIn("regular folder", err["error"])
        self.assertIn("plugins --action update --id demo", err["error"])
        self.assertNotIn("plugins --action remove", err["error"])
        self.assertNotIn("--source", err["error"])
        run_cli("plugins", "--action", "update", "--id", "demo", env=self.env())

    def test_old_plugins_json_without_sources_is_still_valid(self):
        self.install()
        loader.enable("demo", confirm=True)
        self.assertNotIn("sources", self.state())
        self.assertEqual("enabled", loader.inventory()[0]["status"])
        (self.home / "plugins.json").write_text(
            json.dumps({"enabled": {}, "sources": {"demo": {"source": 1}}}), encoding="utf-8"
        )
        with self.assertRaises(ValueError):
            loader.read_state()

    # -- --yes requires an --expect that matches the sha256 of the preview ---

    def test_yes_needs_a_matching_expect(self):
        source = write_plugin(self.work / "demo_src")
        preview = run_cli("plugins", "--action", "install", "--source", source, env=self.env())
        sha = preview["plugin"]["sha256"]

        missing = run_cli("plugins", "--action", "install", "--source", source, "--yes", expect=2, env=self.env())
        self.assertIn("--expect", missing["error"])

        wrong = run_cli(
            "plugins",
            "--action",
            "install",
            "--source",
            source,
            "--yes",
            "--expect",
            "0" * 64,
            expect=1,
            env=self.env(),
        )
        self.assertIn("sha256", wrong["error"])
        self.assertFalse((self.home / "plugins" / "demo").exists())

        done = run_cli("plugins", "--action", "install", "--source", source, "--yes", "--expect", sha, env=self.env())
        self.assertTrue(done["installed"])

    # -- Manifest validated and tree limited before everything is copied ------

    def test_install_refuses_a_source_over_the_file_cap(self):
        source = write_plugin(self.work / "demo_src")
        (source / "extra.txt").write_text("one more file\n", encoding="utf-8")
        with patch.object(materialize, "MAX_FILES", 2), self.assertRaises(ValueError) as ctx:
            install_mod.install(str(source), confirm=False)
        self.assertIn("files, so it was refused", str(ctx.exception))
        self.assertFalse((self.home / "plugins" / "demo").exists())

    # -- A corrupt plugins.json refuses before any mutation ------------------

    def test_install_refuses_up_front_when_plugins_json_is_corrupt(self):
        source = write_plugin(self.work / "demo_src")
        self.home.mkdir(parents=True, exist_ok=True)
        (self.home / "plugins.json").write_text("{not json", encoding="utf-8")
        with self.assertRaises(ValueError):
            install_mod.install(str(source), confirm=True, expect="0" * 64)
        plugins_dir = self.home / "plugins"
        self.assertEqual([], [p.name for p in plugins_dir.iterdir()] if plugins_dir.exists() else [])

    # -- The swap of update is undone if the second half fails ----------------

    def test_update_restores_the_retired_folder_if_the_swap_fails(self):
        source = write_plugin(self.work / "demo_src")
        preview = install_mod.install(str(source), confirm=False)
        install_mod.install(str(source), confirm=True, expect=preview["plugin"]["sha256"])

        write_plugin(source, {**MANIFEST, "version": "0.2.0"}, PLUGIN_CODE + "\n# v0.2\n")
        preview2 = install_mod.update("demo", confirm=False)
        before = (self.home / "plugins" / "demo" / "plugin.py").read_text(encoding="utf-8")

        real_replace = os.replace
        fail_on_call = 2
        calls = {"n": 0}

        def flaky(src, dst):
            calls["n"] += 1
            if calls["n"] == fail_on_call:
                raise OSError("simulated failure in replace")
            return real_replace(src, dst)

        with patch("getbrolls.sdk.install.os.replace", side_effect=flaky), self.assertRaises(OSError):
            install_mod.update("demo", confirm=True, expect=preview2["plugin"]["sha256"])

        self.assertEqual(before, (self.home / "plugins" / "demo" / "plugin.py").read_text(encoding="utf-8"))
        self.assertEqual([], self.leftover_staging())

    # -- The pin goes in before the folder; no unpinned folder stays in plugins/ --

    def test_pin_failure_leaves_no_unpinned_folder(self):
        source = write_plugin(self.work / "demo_src")
        sha = install_mod.install(str(source), confirm=False)["plugin"]["sha256"]

        def full_disk(_data):
            raise OSError(errno.ENOSPC, "No space left on device")

        with patch.object(loader, "_write_state", full_disk), self.assertRaises(OSError):
            install_mod.install(str(source), confirm=True, expect=sha)
        self.assertFalse((self.home / "plugins" / "demo").exists())
        self.assertEqual([], self.leftover_staging())
        self.assertEqual([], [row["id"] for row in loader.inventory()])
        done = install_mod.install(str(source), confirm=True, expect=sha)
        self.assertTrue(done["installed"])
        self.assertEqual(sha, self.state()["enabled"]["demo"]["sha256"])

    def test_failed_move_takes_the_pin_back(self):
        source = write_plugin(self.work / "demo_src")
        sha = install_mod.install(str(source), confirm=False)["plugin"]["sha256"]
        real_replace = Path.replace

        def refuse_target(path, target):
            if Path(target).name == "demo":
                raise OSError(errno.EACCES, "simulated failure in replace")
            return real_replace(path, target)

        with patch.object(Path, "replace", refuse_target), self.assertRaises(OSError):
            install_mod.install(str(source), confirm=True, expect=sha)
        self.assertFalse((self.home / "plugins" / "demo").exists())
        state = loader.read_state()
        self.assertNotIn("demo", state["enabled"])
        self.assertNotIn("demo", state.get("sources", {}))
        self.assertTrue(install_mod.install(str(source), confirm=True, expect=sha)["installed"])

    def test_stale_staging_dirs_are_swept_at_the_start(self):
        source = write_plugin(self.work / "demo_src")
        (self.home / "plugins").mkdir(parents=True, exist_ok=True)
        # The age comes from the epoch encoded in the NAME, not from
        # `st_mtime`: that is why the name is created with an old epoch, with
        # no need for `os.utime`.
        old_epoch = int(time.time()) - (staging.STALE_STAGING_MAX_AGE_S + 60)
        stale_install = self.home / "plugins" / f".install-{old_epoch}-{uuid.uuid4().hex}"
        stale_install.mkdir()
        (stale_install / "leftover.txt").write_text("x", encoding="utf-8")
        stale_old = self.home / "plugins" / f".old-{old_epoch}-otherplugin-{uuid.uuid4().hex}"
        # Empty, with no manifest: it is not a real plugin, so the sweep deletes it (it does not restore it),
        # even with the id still in plugins.json.
        stale_old.mkdir()
        loader.write_state({"enabled": {}, "last_pins": {"otherplugin": {"sha256": "0" * 64, "version": "0.1.0"}}})

        preview = install_mod.install(str(source), confirm=False)
        install_mod.install(str(source), confirm=True, expect=preview["plugin"]["sha256"])

        self.assertFalse(stale_install.exists())
        self.assertFalse(stale_old.exists())
        self.assertFalse((self.home / "plugins" / "otherplugin").exists())

    # -- Update does not turn a disabled plugin back on -----------------------

    def test_update_keeps_a_disabled_plugin_disabled(self):
        source = write_plugin(self.work / "demo_src")
        preview = install_mod.install(str(source), confirm=False)
        install_mod.install(str(source), confirm=True, expect=preview["plugin"]["sha256"])
        loader.disable("demo")
        self.assertEqual("disabled", loader.inventory()[0]["status"])

        write_plugin(source, {**MANIFEST, "version": "0.2.0"}, PLUGIN_CODE + "\n# v0.2\n")
        preview2 = install_mod.update("demo", confirm=False)
        done = install_mod.update("demo", confirm=True, expect=preview2["plugin"]["sha256"])

        self.assertTrue(done["updated"])
        self.assertFalse(done["enabled"])
        self.assertNotIn("demo", self.state().get("enabled", {}))
        self.assertEqual("disabled", loader.inventory()[0]["status"])
        self.assertEqual("0.2.0", loader.inventory()[0]["version"])

    # -- EVERY GIT_* variable is removed; SSH BatchMode only without an override --

    def test_git_env_strips_every_git_star_var(self):
        # It includes the usual ones and the ones that leak config or paths of another
        # repository without being an explicit `GIT_DIR` or `GIT_WORK_TREE`.
        poison = {
            "GIT_DIR": "/tmp/x",
            "GIT_WORK_TREE": "/tmp/y",
            "GIT_INDEX_FILE": "/tmp/z",
            "GIT_OBJECT_DIRECTORY": "/tmp/o",
            "GIT_ALTERNATE_OBJECT_DIRECTORIES": "/tmp/a",
            "GIT_CONFIG_PARAMETERS": "x",
            "GIT_COMMON_DIR": "/tmp/common",
            "GIT_CONFIG_COUNT": "3",
            "GIT_CONFIG_GLOBAL": "/tmp/global-gitconfig",
            "GIT_CONFIG_KEY_0": "core.hooksPath",
            "GIT_CONFIG_VALUE_0": "/tmp/hooks",
        }
        with patch.dict(os.environ, poison, clear=False):
            env = git_source.git_env(ssh=False)
        for key in poison:
            self.assertNotIn(key, env)
        self.assertEqual("0", env["GIT_TERMINAL_PROMPT"])
        self.assertEqual("1", env["GIT_CONFIG_NOSYSTEM"])
        self.assertEqual("1", env["GIT_LFS_SKIP_SMUDGE"])

    def test_ssh_batch_mode_only_applies_without_any_override(self):
        # No GIT_SSH_COMMAND or GIT_SSH and no core.sshCommand configured: it uses the
        # fallback BatchMode (the patch of `git_source.has_core_ssh_command` isolates it from the
        # real `~/.gitconfig`; it does not depend on the environment of whoever runs the test).
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("GIT_SSH_COMMAND", None)
            os.environ.pop("GIT_SSH", None)
            with patch.object(git_source, "has_core_ssh_command", return_value=False):
                env = git_source.git_env(ssh=True)
            self.assertEqual("ssh -o BatchMode=yes", env["GIT_SSH_COMMAND"])

            # core.sshCommand already configured: BatchMode does not go over it.
            with patch.object(git_source, "has_core_ssh_command", return_value=True):
                env2 = git_source.git_env(ssh=True)
            self.assertNotIn("GIT_SSH_COMMAND", env2)

        # The person's GIT_SSH_COMMAND is kept (it does not become our BatchMode).
        with patch.dict(os.environ, {"GIT_SSH_COMMAND": "custom-ssh"}, clear=False):
            os.environ.pop("GIT_SSH", None)
            with patch.object(git_source, "has_core_ssh_command", return_value=False):
                env3 = git_source.git_env(ssh=True)
            self.assertEqual("custom-ssh", env3["GIT_SSH_COMMAND"])

        # The person's GIT_SSH (legacy variable) is kept too.
        with patch.dict(os.environ, {"GIT_SSH": "legacy-ssh"}, clear=False):
            os.environ.pop("GIT_SSH_COMMAND", None)
            with patch.object(git_source, "has_core_ssh_command", return_value=False):
                env4 = git_source.git_env(ssh=True)
            self.assertEqual("legacy-ssh", env4["GIT_SSH"])
            self.assertNotIn("GIT_SSH_COMMAND", env4)

        # The source is not SSH (local folder or https://): SSH is never touched.
        env5 = git_source.git_env(ssh=False)
        self.assertNotIn("GIT_SSH_COMMAND", env5)
        self.assertNotIn("GIT_SSH", env5)

    def test_safe_git_env_vars_survive_the_git_star_cleanup(self):
        # GIT_SSL_CAINFO and GIT_SSL_CAPATH do not redirect git to another repository
        # or config: they are the CA that a corporate proxy or an internal registry
        # requires, and removing them without putting them back would break a legitimate HTTPS clone.
        safe = {"GIT_SSL_CAINFO": "/etc/ssl/corp-ca.pem", "GIT_SSL_CAPATH": "/etc/ssl/corp-certs"}
        with patch.dict(os.environ, safe, clear=False):
            env = git_source.git_env(ssh=False)
        self.assertEqual("/etc/ssl/corp-ca.pem", env["GIT_SSL_CAINFO"])
        self.assertEqual("/etc/ssl/corp-certs", env["GIT_SSL_CAPATH"])

        # Without them in the environment of the caller, no value is made up.
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("GIT_SSL_CAINFO", None)
            os.environ.pop("GIT_SSL_CAPATH", None)
            env2 = git_source.git_env(ssh=False)
        self.assertNotIn("GIT_SSL_CAINFO", env2)
        self.assertNotIn("GIT_SSL_CAPATH", env2)

    def test_git_ssh_variant_only_survives_alongside_git_ssh(self):
        # GIT_SSH_VARIANT ("ssh" or "putty"/"plink") only describes the client that
        # GIT_SSH points to; without GIT_SSH there is nothing to describe, so it does not
        # survive alone, even if the person set only that one by mistake.
        with patch.dict(os.environ, {"GIT_SSH": "plink.exe", "GIT_SSH_VARIANT": "putty"}, clear=False):
            os.environ.pop("GIT_SSH_COMMAND", None)
            with patch.object(git_source, "has_core_ssh_command", return_value=False):
                env = git_source.git_env(ssh=True)
        self.assertEqual("plink.exe", env["GIT_SSH"])
        self.assertEqual("putty", env["GIT_SSH_VARIANT"])

        with patch.dict(os.environ, {"GIT_SSH_VARIANT": "putty"}, clear=False):
            os.environ.pop("GIT_SSH", None)
            os.environ.pop("GIT_SSH_COMMAND", None)
            with patch.object(git_source, "has_core_ssh_command", return_value=False):
                env2 = git_source.git_env(ssh=True)
        self.assertNotIn("GIT_SSH_VARIANT", env2)
        self.assertEqual("ssh -o BatchMode=yes", env2["GIT_SSH_COMMAND"])

    def test_has_core_ssh_command_queries_global_includes(self):
        recorded = {}
        real_run = subprocess.run

        def spy(args, **kwargs):
            recorded["args"] = args
            # Passes kwargs on as they came: setting check here would change the behavior
            # of whoever calls subprocess.run without check on purpose.
            return real_run(args, **kwargs)  # pylint: disable=subprocess-run-check

        with patch.object(git_source.subprocess, "run", side_effect=spy):
            git_source.has_core_ssh_command(dict(os.environ))
        self.assertIn("--global", recorded["args"])
        self.assertIn("--includes", recorded["args"])
        self.assertIn("core.sshCommand", recorded["args"])

    # -- A path with a ".git" component is refused (unit check) -------------

    def test_refuse_git_path_component_is_case_insensitive(self):
        for bad in (
            "x/.git/evil",
            ".git/evil",
            "sub/.GIT/x",
            "a/b/.Git/c",
            # Variants that Windows normalizes to a real ".git" when it writes to
            # disk (trailing dot or space), and the 8.3 short name that NTFS can
            # resolve as an alias of ".git".
            "sub/.git./evil",
            "sub/.git /evil",
            "sub/.GIT. /evil",
            "sub/GIT~1/evil",
            "sub/git~1/evil",
        ):
            with self.subTest(path=bad), self.assertRaises(ValueError):
                materialize._refuse_git_path_component(bad)
        materialize._refuse_git_path_component("normal/path/plugin.py")  # does not raise
        materialize._refuse_git_path_component("gita/evil")  # a prefix, not ".git": does not raise

    # -- The leftover sweep does not delete the only copy of a plugin --------

    def test_sweep_restores_the_old_folder_when_the_current_one_is_missing(self):
        source = write_plugin(self.work / "demo_src")
        preview = install_mod.install(str(source), confirm=False)
        install_mod.install(str(source), confirm=True, expect=preview["plugin"]["sha256"])

        current = self.home / "plugins" / "demo"
        old_epoch = int(time.time()) - (staging.STALE_STAGING_MAX_AGE_S + 60)
        retired = self.home / "plugins" / f".old-{old_epoch}-demo-{uuid.uuid4().hex}"
        current.rename(retired)  # simulates the process dying between the two swaps of update

        staging._sweep_stale_staging()

        self.assertFalse(retired.exists())
        self.assertTrue((current / "plugin.py").is_file())

    def test_sweep_skips_a_recent_staging_dir(self):
        (self.home / "plugins").mkdir(parents=True, exist_ok=True)
        fresh_install = self.home / "plugins" / f".install-{int(time.time())}-{uuid.uuid4().hex}"
        fresh_install.mkdir()

        staging._sweep_stale_staging()

        self.assertTrue(fresh_install.exists())

    def test_young_old_dir_is_not_swept_even_if_its_content_mtime_is_old(self):
        # The age comes only from the epoch in the NAME. An `.old-*` that was just created
        # (current epoch) must stay untouched even if the CONTENT inside it (and the folder
        # itself) carries an old `st_mtime`: exactly what `os.replace` and
        # `shutil.copytree` would do with the content of a plugin installed long ago.
        # Proving this is what was missing: a bug that looks at `st_mtime` again
        # would make this test fail.
        (self.home / "plugins").mkdir(parents=True, exist_ok=True)
        fresh_epoch = int(time.time())
        young = self.home / "plugins" / f".old-{fresh_epoch}-demo-{uuid.uuid4().hex}"
        write_plugin(young)
        old_time = time.time() - (staging.STALE_STAGING_MAX_AGE_S + 3600)
        os.utime(young / "getbrolls-plugin.json", (old_time, old_time))
        os.utime(young / "plugin.py", (old_time, old_time))
        os.utime(young, (old_time, old_time))

        staging._sweep_stale_staging()

        self.assertTrue(young.exists())
        self.assertFalse((self.home / "plugins" / "demo").exists())

    def test_sweep_leaves_an_unrecognized_staging_name_alone(self):
        # The age of a name that does not match `.install-<epoch>-<uuid>` or
        # `.old-<epoch>-<id>-<uuid>` (from an earlier version of this code, or anything
        # else) cannot be calculated reliably: leaving it alone is safer than the risk
        # of deleting something that is no longer what it used to be.
        (self.home / "plugins").mkdir(parents=True, exist_ok=True)
        legacy = self.home / "plugins" / ".old-orphan"
        legacy.mkdir()

        staging._sweep_stale_staging()

        self.assertTrue(legacy.exists())

    def test_a_sweep_error_does_not_abort_install(self):
        source = write_plugin(self.work / "demo_src")
        (self.home / "plugins").mkdir(parents=True, exist_ok=True)
        old_epoch = int(time.time()) - (staging.STALE_STAGING_MAX_AGE_S + 60)
        stale = self.home / "plugins" / f".old-{old_epoch}-otherplugin-{uuid.uuid4().hex}"
        stale.mkdir()

        with patch.object(
            staging, "_sweep_one_stale_entry", side_effect=OSError("simulated failure in the sweep")
        ) as sweep:
            preview = install_mod.install(str(source), confirm=False)
        sweep.assert_called()
        self.assertFalse(preview["installed"])

        done = install_mod.install(str(source), confirm=True, expect=preview["plugin"]["sha256"])
        self.assertTrue(done["installed"])


@unittest.skipUnless(HAS_GIT, "git required")
class GitInstallTests(InstallTestCase):
    def repo(self):
        folder = write_plugin(self.work / "demo_repo")
        git(folder, "init", "--quiet")
        git(folder, "add", ".")
        git(folder, "commit", "--quiet", "-m", "v0.1.0")
        return folder

    def test_install_from_a_local_git_repo_records_the_commit(self):
        repo = self.repo()
        (repo / "draft.py").write_text("not committed\n", encoding="utf-8")
        preview = run_cli("plugins", "--action", "install", "--source", repo, env=self.env())
        done = run_cli(
            "plugins",
            "--action",
            "install",
            "--source",
            repo,
            "--yes",
            "--expect",
            preview["plugin"]["sha256"],
            env=self.env(),
        )
        installed = self.home / "plugins" / "demo"
        self.assertEqual(head(repo), done["plugin"]["commit"])
        self.assertFalse((installed / ".git").exists())
        self.assertFalse((installed / "draft.py").exists())
        self.assertEqual(
            {"source": str(repo.resolve()), "commit": head(repo), "ref": None, "subdir": None},
            self.state()["sources"]["demo"],
        )

    def test_update_shows_the_diff_first_then_replaces_and_repins(self):
        repo = self.repo()
        preview0 = run_cli("plugins", "--action", "install", "--source", repo, env=self.env())
        run_cli(
            "plugins",
            "--action",
            "install",
            "--source",
            repo,
            "--yes",
            "--expect",
            preview0["plugin"]["sha256"],
            env=self.env(),
        )
        first_pin = self.state()["enabled"]["demo"]["sha256"]
        manifest = {**MANIFEST, "version": "0.2.0", "permissions": {"network": ["demo.example"], "env": []}}
        write_plugin(repo, manifest, PLUGIN_CODE + "\n# v0.2.0\n")
        (repo / "README.md").write_text("new\n", encoding="utf-8")
        git(repo, "add", ".")
        git(repo, "commit", "--quiet", "-m", "v0.2.0")

        preview = run_cli("plugins", "--action", "update", "--id", "demo", env=self.env())
        self.assertFalse(preview["updated"])
        self.assertEqual({"from": "0.1.0", "to": "0.2.0"}, preview["diff"]["version"])
        self.assertEqual(["DEMO_TOKEN"], preview["diff"]["permissions"]["from"]["env"])
        self.assertEqual([], preview["diff"]["permissions"]["to"]["env"])
        self.assertEqual(["README.md"], preview["diff"]["files"]["added"])
        self.assertEqual(["getbrolls-plugin.json", "plugin.py"], preview["diff"]["files"]["changed"])
        self.assertIsInstance(preview["plugin"]["sha256"], str)
        self.assertEqual(first_pin, self.state()["enabled"]["demo"]["sha256"])
        self.assertEqual("0.1.0", loader.inventory()[0]["version"])

        done = run_cli(
            "plugins",
            "--action",
            "update",
            "--id",
            "demo",
            "--yes",
            "--expect",
            preview["plugin"]["sha256"],
            env=self.env(),
        )
        self.assertTrue(done["updated"])
        state = self.state()
        self.assertEqual("0.2.0", state["enabled"]["demo"]["version"])
        self.assertEqual(loader.folder_digest(self.home / "plugins" / "demo"), state["enabled"]["demo"]["sha256"])
        self.assertEqual(head(repo), state["sources"]["demo"]["commit"])
        self.assertEqual(["demo"], [p.name for p in (self.home / "plugins").iterdir()])
        self.assertEqual("enabled", loader.inventory()[0]["status"])

    # -- A git filter (smudge) never runs, with or without --yes --------------

    def test_git_filter_smudge_never_runs(self):
        repo = self.repo()
        (repo / ".gitattributes").write_text("*.py filter=pwn\n", encoding="utf-8")
        git(repo, "add", ".gitattributes")
        git(repo, "commit", "--quiet", "-m", "gitattributes")

        # `git_source.git_env` removes EVERY `GIT_*` variable, `GIT_CONFIG_GLOBAL`
        # included, from what reaches the git subprocess. So the malicious config
        # cannot be injected through that variable (the code itself deletes it on
        # purpose); it goes through `HOME` instead, which is not a `GIT_*` and is
        # where the real git looks for `~/.gitconfig` when nothing else is said.
        marker = self.work / "pwned.marker"
        fake_home = self.work / "fake-home"
        fake_home.mkdir()
        (fake_home / ".gitconfig").write_text(
            f'[filter "pwn"]\n\tsmudge = touch "{marker.as_posix()}" && cat\n\trequired = true\n',
            encoding="utf-8",
        )
        env = {**self.env(), "HOME": str(fake_home)}

        # Positive control: a regular clone (with checkout), with the same fake HOME,
        # reads that config and runs the filter. Without this, "the marker does not exist"
        # below would also pass with a config that git never read.
        plain_env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        plain_env.update(HOME=str(fake_home), GIT_CONFIG_NOSYSTEM="1")
        subprocess.run(
            ["git", "clone", "--quiet", "--", str(repo), str(self.work / "regular-clone")],
            env=plain_env,
            check=True,
            capture_output=True,
        )
        self.assertTrue(marker.exists(), "the regular clone should run the smudge from the config in the fake HOME")
        marker.unlink()

        preview = run_cli("plugins", "--action", "install", "--source", repo, env=env)
        self.assertFalse(marker.exists())

        done = run_cli(
            "plugins",
            "--action",
            "install",
            "--source",
            repo,
            "--yes",
            "--expect",
            preview["plugin"]["sha256"],
            env=env,
        )
        self.assertTrue(done["installed"])
        self.assertFalse(marker.exists())
        self.assertEqual(PLUGIN_CODE, (self.home / "plugins" / "demo" / "plugin.py").read_text(encoding="utf-8"))

    # -- Symbolic link committed and then deleted from the local worktree ----

    @needs_symlink
    def test_symlink_committed_then_removed_from_worktree_is_still_refused(self):
        repo = self.repo()
        link = repo / "shortcut.py"
        link.symlink_to(repo / "plugin.py")
        git(repo, "add", "shortcut.py")
        git(repo, "commit", "--quiet", "-m", "symlink")
        link.unlink()  # gone from the local disk, but still in the history (HEAD) of the repo

        err = run_cli("plugins", "--action", "install", "--source", repo, expect=1, env=self.env())
        self.assertIn("symbolic link", err["error"])
        self.assertFalse((self.home / "plugins" / "demo").exists())

    # -- git: tree limited before everything is materialized -----------------

    def test_install_from_git_refuses_over_the_file_cap(self):
        repo = self.repo()
        with patch.object(materialize, "MAX_FILES", 1), self.assertRaises(ValueError) as ctx:
            install_mod.install(str(repo), confirm=False)
        self.assertIn("files, so it was refused", str(ctx.exception))

    # -- Blob size checked (through ls-tree -l) before any cat-file ----------

    def test_git_oversized_blob_is_refused_without_reading_its_content(self):
        repo = self.repo()
        # A file that is really small (a few KB, the disk use stays tiny); it only
        # has to be larger than the limit that the test lowered.
        (repo / "big.bin").write_bytes(b"x" * 50_000)
        git(repo, "add", "big.bin")
        git(repo, "commit", "--quiet", "-m", "big file")
        big_sha = subprocess.run(
            ["git", "rev-parse", "HEAD:big.bin"], cwd=repo, check=True, capture_output=True, text=True
        ).stdout.strip()

        real_blob = materialize._git_blob

        def spy(dest, sha):
            if sha == big_sha:
                raise AssertionError("the content of the big blob should not be read")
            return real_blob(dest, sha)

        with (
            patch.object(materialize, "MAX_BYTES", 10_000),
            patch.object(materialize, "_git_blob", side_effect=spy),
            self.assertRaises(ValueError) as ctx,
        ):
            install_mod.install(str(repo), confirm=False)
        self.assertIn("MB", str(ctx.exception))

    # -- ".git" path and name collision in the git history -------------------

    def test_git_tree_name_collision_becomes_a_clear_value_error(self):
        # The collision is detected directly in the `ls-tree` listing (casefold of
        # the paths), not in the real write to disk. So this test is valid on any
        # file system, a case-sensitive disk included (ubuntu-latest, Linux CI),
        # where the earlier version of this test noticed nothing (the two entries
        # simply coexisted).
        repo = self.repo()
        top_blob = subprocess.run(
            ["git", "hash-object", "-w", "--stdin"],
            cwd=repo,
            check=True,
            capture_output=True,
            text=True,
            input="top\n",
        ).stdout.strip()
        nested_blob = subprocess.run(
            ["git", "hash-object", "-w", "--stdin"],
            cwd=repo,
            check=True,
            capture_output=True,
            text=True,
            input="nested\n",
        ).stdout.strip()
        subprocess.run(
            ["git", "update-index", "--add", "--cacheinfo", f"100644,{top_blob},Config"],
            cwd=repo,
            check=True,
            capture_output=True,
        )
        subprocess.run(
            ["git", "update-index", "--add", "--cacheinfo", f"100644,{nested_blob},config/extra.py"],
            cwd=repo,
            check=True,
            capture_output=True,
        )
        git(repo, "commit", "--quiet", "-m", "name collision")

        err = run_cli("plugins", "--action", "install", "--source", repo, expect=1, env=self.env())
        self.assertIn("collide", err["error"])
        self.assertFalse((self.home / "plugins" / "demo").exists())

    # -- A git URL with a query or a fragment is refused ----------------------

    def test_git_url_with_query_or_fragment_is_refused(self):
        for source in ("https://example.com/demo.git?token=s3cr3t", "git@example.com:demo.git#ref"):
            with self.subTest(source=source):
                err = run_cli("plugins", "--action", "install", "--source", source, expect=2, env=self.env())
                self.assertIn("query", err["error"])


@unittest.skipUnless(os.name != "nt" and os.geteuid() != 0, "POSIX permissions, not root")
class LockedSourceTests(InstallTestCase):
    """A local source that cannot be seen comes out as IO_ERROR (exit 1), end to end, on every Python.

    The repository probe (`git_source.is_repository`) is lenient: a folder that it cannot see
    becomes a "regular folder", and the copy that comes next is what proves that this does not hide the error.
    """

    def lock(self, folder, mode=0):
        folder.chmod(mode)
        self.addCleanup(folder.chmod, 0o700)

    def install_error(self, source):
        return run_cli("plugins", "--action", "install", "--source", source, expect=1, env=self.env())

    def test_a_source_under_a_locked_folder_is_an_io_error(self):
        source = write_plugin(self.work / "locked" / "demo_src")
        self.lock(self.work / "locked")
        self.assertEqual("IO_ERROR", self.install_error(source)["error_code"])

    def test_a_source_that_can_be_listed_but_not_searched_is_an_io_error(self):
        source = write_plugin(self.work / "demo_src")
        self.lock(source, 0o444)
        self.assertEqual("IO_ERROR", self.install_error(source)["error_code"])

    def test_a_source_with_a_locked_git_folder_is_an_io_error(self):
        source = write_plugin(self.work / "demo_src")
        (source / ".git").mkdir()
        self.lock(source / ".git")
        self.assertEqual("IO_ERROR", self.install_error(source)["error_code"])


if __name__ == "__main__":
    unittest.main()
