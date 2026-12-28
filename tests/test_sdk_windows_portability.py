"""Portability for the Windows CI job.

Git for Windows writes objects as read-only, and `shutil.rmtree(...,
ignore_errors=True)` leaves those files behind in silence: a `.git` stayed
inside the installed plugin and `.install-*` folders piled up. `force_rmtree` clears the
read-only bit and tries again; here the same effect is also reproduced on
POSIX with a folder without write permission.
"""

import os
import shutil
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import _isolation  # noqa: F401  (import effect: sets GB_HOME)  # pylint: disable=unused-import
from _posix import effective_uid
from test_sdk_install import HAS_GIT, InstallTestCase, _git_test_env, git, write_plugin
from test_sdk_loader import PLUGIN_CODE

from getbrolls import runtime
from getbrolls.sdk import install as install_mod
from getbrolls.sdk import loader, materialize

IS_ROOT = hasattr(os, "geteuid") and effective_uid() == 0


def add_blob(repo, path, content):
    """Commit `content` at `path` through the index only. `core.protectNTFS=false`: git for Windows
    would refuse, in `update-index`, the name that the test wants in the history (`CON`, `x.py.`)."""
    blob = subprocess.run(
        ["git", "hash-object", "-w", "--stdin"],
        cwd=repo,
        check=True,
        capture_output=True,
        input=content,
        env=_git_test_env(),
    ).stdout.decode("ascii")
    entry = f"100644,{blob.strip()},{path}"
    subprocess.run(
        ["git", "-c", "core.protectNTFS=false", "update-index", "--add", "--cacheinfo", entry],
        cwd=repo,
        check=True,
        capture_output=True,
        env=_git_test_env(),
    )
    git(repo, "-c", "core.protectNTFS=false", "commit", "--quiet", "-m", f"add {path}")


def _read_only_tree(base):
    """A folder with a read-only file inside a subfolder without write permission: the
    POSIX equivalent (and the Windows one, by the file attribute) of a git object."""
    sub = base / "objects" / "ab"
    sub.mkdir(parents=True)
    obj = sub / "cdef"
    obj.write_bytes(b"blob")
    obj.chmod(stat.S_IREAD)
    sub.chmod(stat.S_IREAD | stat.S_IEXEC)
    return sub


class ForceRmtreeTests(unittest.TestCase):
    @unittest.skipIf(IS_ROOT, "root ignores write permission")
    def test_read_only_entries_are_removed(self):
        base = Path(tempfile.mkdtemp(prefix="gb-ro-"))
        sub = _read_only_tree(base)
        self.addCleanup(shutil.rmtree, base, ignore_errors=True)
        self.addCleanup(lambda: sub.exists() and sub.chmod(stat.S_IRWXU))
        runtime.force_rmtree(base)
        self.assertFalse(base.exists())

    @unittest.skipIf(IS_ROOT, "root ignores write permission")
    @unittest.skipIf(os.name == "nt", "the fd-based rmtree walk (func=os.open) is POSIX-only")
    def test_dirs_without_read_or_execute_permission_are_fully_removed(self):
        """In a subfolder without read/execute permission (0 or write only), the fd-based
        walk of shutil.rmtree calls the retry with func=os.open, not
        os.unlink/os.rmdir/os.remove. Calling `func(failed)` without flags raised
        TypeError, which escaped the old `suppress(OSError)` and broke the "never
        raises" of the docstring: each retry left the tree behind."""
        base = Path(tempfile.mkdtemp(prefix="gb-b2-"))
        self.addCleanup(shutil.rmtree, base, ignore_errors=True)

        no_perm = base / "locked000"
        no_perm.mkdir()
        (no_perm / "inner.txt").write_text("x", encoding="utf-8")
        no_perm.chmod(0o000)
        self.addCleanup(lambda: no_perm.exists() and no_perm.chmod(stat.S_IRWXU))

        write_only = base / "locked200"
        write_only.mkdir()
        (write_only / "inner.txt").write_text("x", encoding="utf-8")
        write_only.chmod(0o200)
        self.addCleanup(lambda: write_only.exists() and write_only.chmod(stat.S_IRWXU))

        runtime.force_rmtree(base)
        self.assertFalse(base.exists())

    def test_missing_folder_is_fine(self):
        runtime.force_rmtree(Path(tempfile.gettempdir()) / "gb-really-does-not-exist-xyz")


@unittest.skipUnless(HAS_GIT, "git required")
class GitCleanupTests(InstallTestCase):
    def repo(self):
        folder = write_plugin(self.work / "demo_repo")
        git(folder, "init", "--quiet")
        git(folder, "add", ".")
        git(folder, "commit", "--quiet", "-m", "v0.1.0")
        return folder

    def test_install_cleans_clone_and_staging_with_the_forced_removal(self):
        repo = self.repo()
        removed = []
        real = runtime.force_rmtree

        def spy(path):
            removed.append(Path(path).name)
            return real(path)

        with patch.object(runtime, "force_rmtree", side_effect=spy):
            preview = install_mod.install(str(repo), confirm=False)
            install_mod.install(str(repo), confirm=True, expect=preview["plugin"]["sha256"])
        self.assertTrue(all(name.startswith(".install-") for name in removed), removed)
        self.assertGreaterEqual(len(removed), 4)  # clone + staging, in each of the two calls
        self.assertEqual([], self.leftover_staging())
        self.assertFalse((self.home / "plugins" / "demo" / ".git").exists())

    def test_git_config_written_by_tests_uses_forward_slashes(self):
        # A `.gitconfig` with a Windows path (`C:\\Users\\...`) breaks the parser
        # of git ("bad config line"); the smudge test writes the path in POSIX form.
        source = Path(__file__).with_name("test_sdk_install.py").read_text(encoding="utf-8")
        self.assertIn('touch "{marker.as_posix()}"', source)


@unittest.skipUnless(HAS_GIT, "git required")
class WindowsNameTests(InstallTestCase):
    """Windows drops periods and spaces at the end of a name and does not write a reserved name (`CON`,
    `aux.txt`). `plugin.py.` would land on top of the reviewed `plugin.py`; both go in only through the
    git index, without touching the disk, so that the test is also valid in the Windows job."""

    def repo_with(self, path, content):
        repo = write_plugin(self.work / f"repo_{len(list(self.work.iterdir()))}")
        git(repo, "init", "--quiet")
        git(repo, "add", ".")
        git(repo, "commit", "--quiet", "-m", "v0.1.0")
        add_blob(repo, path, content)
        return repo

    def test_trailing_dot_and_reserved_names_are_refused(self):
        evil = (PLUGIN_CODE + "\n# variant that would overwrite plugin.py on Windows\n").encode("utf-8")
        cases = (
            ("plugin.py.", evil, "plugin.py."),
            ("plugin.py ", evil, "plugin.py "),
            ("CON", b"x", "reserved by Windows"),
            ("aux.txt", b"x", "reserved by Windows"),
            ("data/Nul.json", b"{}", "reserved by Windows"),
        )
        for path, content, expected in cases:
            with self.subTest(path=path):
                repo = self.repo_with(path, content)
                with self.assertRaises(ValueError) as caught:
                    install_mod.install(str(repo), confirm=False)
                self.assertIn(expected, str(caught.exception))
                self.assertEqual([], self.leftover_staging())
                self.assertFalse((self.home / "plugins" / "demo").exists())

    def test_a_lone_trailing_dot_or_space_and_the_other_device_names_are_refused(self):
        """With no sibling to collide with, `README.md.` would still reach Windows as `README.md`, with
        another sha256 (the install from the marketplace would fail only there). `CONIN$`, `CONOUT$`, `COM¹`–`COM³`
        and `LPT¹`–`LPT³` are also devices on Windows, as a file or as a folder."""
        cases = (
            ("README.md.", "a period or a space at the end"),
            ("data./x.json", "a period or a space at the end"),
            ("notes /a.txt", "a period or a space at the end"),
            ("CONIN$", "reserved by Windows"),
            ("conout$.txt", "reserved by Windows"),
            ("COM¹.txt", "reserved by Windows"),
            ("lpt³/x.py", "reserved by Windows"),
            ("data/aux/x.py", "reserved by Windows"),
        )
        for path, expected in cases:
            with self.subTest(path=path):
                repo = self.repo_with(path, b"x")
                with self.assertRaises(ValueError) as caught:
                    install_mod.install(str(repo), confirm=False)
                self.assertIn(expected, str(caught.exception))
                self.assertIn("Rename the file or the folder", str(caught.exception))
                self.assertEqual([], self.leftover_staging())
                self.assertFalse((self.home / "plugins" / "demo").exists())
        materialize._refuse_tree_collisions(["a.b/c.py", ".hidden/x.txt", "com10.txt", "lpt.txt", "conin.txt"])

    def test_collision_key_drops_trailing_dots_and_spaces(self):
        for pair in (["plugin.py", "plugin.py."], ["Data/x.py", "data. /x.py"], ["a.txt", "A.TXT .."]):
            with self.subTest(pair=pair):
                with self.assertRaises(ValueError) as caught:
                    materialize._refuse_tree_collisions(pair)
                self.assertIn("collide", str(caught.exception))
        materialize._refuse_tree_collisions(["plugin.py", "plugin.pyc.txt", "console.py", "auxiliary/x.py"])


@unittest.skipUnless(os.name == "nt", "an NTFS junction only exists on Windows")
class NtfsJunctionTests(InstallTestCase):
    """A junction is not `is_symlink()`, but it points to content outside the hash of the pin,
    as a link does: the loader marks the folder `invalid` and the install refuses it."""

    def plugin_with_junction(self, folder):
        # _winapi only exists on Windows; the whole class is already skipped elsewhere.
        import _winapi  # pylint: disable=import-outside-toplevel,import-error

        write_plugin(folder)
        outside = self.work / "outside"
        outside.mkdir()
        (outside / "secret.py").write_text("x = 1\n", encoding="utf-8")
        _winapi.CreateJunction(str(outside), str(folder / "vendor"))  # type: ignore[attr-defined] - only on Windows
        return folder

    def test_loader_marks_a_folder_with_a_junction_invalid(self):

        self.plugin_with_junction(self.home / "plugins" / "demo")
        self.assertEqual(("link", "vendor"), loader.content_problem(self.home / "plugins" / "demo"))
        self.assertEqual("invalid", loader.inventory()[0]["status"])

    def test_install_refuses_a_source_with_a_junction(self):
        source = self.plugin_with_junction(self.work / "demo_src")
        with self.assertRaises(ValueError) as caught:
            install_mod.install(str(source), confirm=False)
        self.assertIn("vendor", str(caught.exception))
        self.assertEqual([], self.leftover_staging())


class ReparseTagTests(unittest.TestCase):
    """Only a "name surrogate" reparse point (a junction, an NTFS link) counts as a link.
    OneDrive files on demand and deduplication are reparse points too, but
    they hold their own content: a synced folder must not become `invalid`.
    The Windows logic runs on any system with a fake `lstat`."""

    CLOUD = 0x9000001A  # IO_REPARSE_TAG_CLOUD (OneDrive Files On-Demand)
    DEDUP = 0x80000013  # IO_REPARSE_TAG_DEDUP
    MOUNT_POINT = 0xA0000003  # IO_REPARSE_TAG_MOUNT_POINT (junction)
    SYMLINK = 0xA000000C  # IO_REPARSE_TAG_SYMLINK

    def is_link_with_tag(self, tag, windows=True):

        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "folder"
            folder.mkdir()
            real = os.lstat(folder)
            fake = type("FakeStat", (), {"st_mode": real.st_mode, "st_reparse_tag": tag})()
            with patch.object(loader.os, "lstat", return_value=fake):
                return loader._is_link(folder, windows=windows)

    def test_name_surrogate_tags_are_links(self):
        for tag in (self.MOUNT_POINT, self.SYMLINK):
            with self.subTest(tag=hex(tag)):
                self.assertTrue(self.is_link_with_tag(tag))

    def test_other_reparse_points_are_not_links(self):
        for tag in (self.CLOUD, self.DEDUP, 0):
            with self.subTest(tag=hex(tag)):
                self.assertFalse(self.is_link_with_tag(tag))

    def test_posix_ignores_the_reparse_tag(self):
        # On POSIX only `is_symlink()` decides; the tag (which does not even exist there) is not read.
        self.assertFalse(self.is_link_with_tag(self.MOUNT_POINT, windows=False))


if __name__ == "__main__":
    unittest.main()
