"""`resolve_with_plugins`: what a plugin resolver may point to, and what the core refuses."""

import io
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

# Any only appears quoted in cast("Any", ...); pyright resolves the string, pylint does not.
from typing import Any, cast  # pylint: disable=unused-import
from unittest.mock import patch

import _isolation  # noqa: F401  (import effect: sets GB_HOME)  # pylint: disable=unused-import
from _paths import ROOT  # noqa: F401  (import effect: puts scripts/ on sys.path)  # pylint: disable=unused-import
from _posix import POSIX_OS
from _symlink import needs_symlink
from test_sdk_safe_copy import swap_before_open

from getbrolls import http
from getbrolls.sdk import PluginError, ResolverHit, ResolverSpec, safe_copy, testing
from getbrolls.sdk.api import PluginApi
from getbrolls.sdk.registry import Registry
from getbrolls.sdk.resolvers import license_line, resolve_with_plugins

POSIX = os.name != "nt"
AUDIO = (".wav", ".mp3")


class ResolverTestCase(unittest.TestCase):
    def setUp(self):
        self.base = Path(tempfile.mkdtemp(prefix="gb-resolver-")).resolve()
        self.addCleanup(shutil.rmtree, self.base, ignore_errors=True)
        self.root = self.base / "archive"
        self.outside = self.base / "outside"
        self.root.mkdir()
        self.outside.mkdir()
        self.sound = self.root / "door.wav"
        self.sound.write_bytes(b"creaking")
        (self.outside / "secret.wav").write_bytes(b"outside the root")
        self.registry = Registry()

    def add(self, resolve, owner="demo", name=None, kinds=("sfx",), roots=None):
        roots = (str(self.root),) if roots is None else roots
        spec = ResolverSpec(name or owner, kinds, resolve)
        self.registry.add_resolver(spec, owner=owner, roots=roots)

    def returns(self, value, **kwargs):
        self.add(lambda kind, name: value, **kwargs)

    def resolve(self, name="door"):
        return resolve_with_plugins(self.registry, "sfx", name, AUDIO)

    def refused(self, fragment):
        hit, warnings = self.resolve()
        self.assertIsNone(hit)
        self.assertEqual(1, len(warnings), warnings)
        self.assertIn(fragment, warnings[0])
        self.assertTrue(warnings[0].startswith("Plugin demo:"), warnings[0])
        return warnings[0]


class HitTests(ResolverTestCase):
    def test_valid_hit_carries_owner_identity_and_license(self):
        self.returns(ResolverHit(self.sound, "CC BY 4.0 — Archive\nsecond line"))
        hit, warnings = self.resolve()
        assert hit is not None
        info = self.sound.stat()
        self.assertEqual([], warnings)
        self.assertEqual(
            {
                "path": str(self.sound),
                "store": "demo",
                "license": "CC BY 4.0 — Archive second line",
                "resolver": "demo",
                "st_dev": info.st_dev,
                "st_ino": info.st_ino,
                "st_size": info.st_size,
            },
            hit,
        )

    def test_nothing_found_is_not_a_warning(self):
        self.returns(None)
        self.assertEqual((None, []), self.resolve())

    def test_resolvers_run_in_owner_order_and_the_first_valid_hit_wins(self):
        calls = []

        def resolver(owner, value):
            def resolve(kind, name):
                calls.append(owner)
                return value

            return resolve

        self.add(resolver("zeta", ResolverHit(self.sound)), owner="zeta")
        self.add(resolver("beta", ResolverHit(self.sound)), owner="beta")
        self.add(resolver("alpha", ResolverHit(self.outside / "secret.wav")), owner="alpha")
        hit, warnings = self.resolve()
        assert hit is not None
        self.assertEqual(["alpha", "beta"], calls)
        self.assertEqual("beta", hit["store"])
        self.assertEqual(1, len(warnings))
        self.assertIn("Plugin alpha:", warnings[0])

    def test_only_resolver_kinds_are_accepted(self):
        for kind in ("marca", "aroll", "beat"):
            with self.subTest(kind=kind), self.assertRaises(ValueError):
                resolve_with_plugins(self.registry, kind, "door", AUDIO)
        self.returns(ResolverHit(self.sound), kinds=("musica",))
        self.assertEqual((None, []), self.resolve())


class RefusedHitTests(ResolverTestCase):
    def test_outside_the_roots(self):
        self.returns(ResolverHit(self.outside / "secret.wav"))
        warning = self.refused("outside permissions.paths")
        self.assertNotIn(str(self.outside), warning)

    def test_parent_segments_cannot_climb_out(self):
        self.returns(ResolverHit(self.root / ".." / "outside" / "secret.wav"))
        self.refused("outside permissions.paths")

    @needs_symlink
    def test_symlink_even_inside_the_root(self):
        link = self.root / "shortcut.wav"
        link.symlink_to(self.sound)
        self.returns(ResolverHit(link))
        self.refused("is a link")

    @needs_symlink
    def test_folder_link_pointing_outside(self):
        (self.root / "sub").symlink_to(self.outside)
        self.returns(ResolverHit(self.root / "sub" / "secret.wav"))
        self.refused("outside permissions.paths")

    @unittest.skipUnless(os.name == "nt", "a junction is an NTFS feature")
    def test_junction_is_a_link(self):
        # _winapi only exists on Windows; the whole test is already skipped outside it.
        import _winapi  # type: ignore[import-not-found]  # pylint: disable=import-outside-toplevel,import-error

        junction = self.root / "shortcut.wav"
        _winapi.CreateJunction(str(self.outside), str(junction))  # type: ignore[attr-defined]
        self.returns(ResolverHit(junction))
        self.refused("is a link")

    def test_directory(self):
        (self.root / "folder.wav").mkdir()
        self.returns(ResolverHit(self.root / "folder.wav"))
        hit, warnings = self.resolve()
        self.assertIsNone(hit)
        self.assertEqual(1, len(warnings))

    @unittest.skipUnless(hasattr(os, "mkfifo"), "FIFO is POSIX only")
    def test_fifo_is_refused_without_blocking(self):
        POSIX_OS.mkfifo(self.root / "pipe.wav")
        self.returns(ResolverHit(self.root / "pipe.wav"))
        self.refused("is not a file")

    def test_hardlink_with_more_than_one_name(self):
        os.link(self.outside / "secret.wav", self.root / "copy.wav")
        self.returns(ResolverHit(self.root / "copy.wav"))
        self.refused("hardlink")

    def test_wrong_extension(self):
        (self.root / "notes.txt").write_text("x", encoding="utf-8")
        self.returns(ResolverHit(self.root / "notes.txt"))
        self.refused("extension")

    def test_missing_file(self):
        self.returns(ResolverHit(self.root / "nothing.wav"))
        self.refused("was not found")

    def test_oversize(self):
        self.returns(ResolverHit(self.sound))
        with patch.object(http, "DOWNLOAD_MAX_BYTES", 4):
            self.refused("over the limit")

    def test_not_a_resolver_hit_or_not_absolute(self):
        for value, fragment in (
            (str(self.sound), "ResolverHit"),
            (ResolverHit("door.wav"), "absolute"),
            (ResolverHit(""), "absolute"),
            (ResolverHit(self.sound, "x" * 501), "license"),
            (ResolverHit(self.sound, "  "), "license"),
        ):
            self.registry = Registry()
            self.returns(value)
            with self.subTest(fragment=fragment):
                self.refused(fragment)

    def test_subclass_of_resolver_hit_is_refused(self):
        class Hit(ResolverHit):
            pass

        self.returns(Hit(self.sound))
        self.refused("ResolverHit")

    def test_empty_roots(self):
        self.returns(ResolverHit(self.sound), roots=())
        self.refused("permissions.paths")

    def test_too_broad_root_is_ignored(self):
        manifest = {
            "id": "demo",
            "contributes": {"resolvers": ["demo"]},
            "permissions": {"network": [], "env": [], "paths": [str(self.base)]},
        }
        with patch.dict(os.environ, {"HOME": str(self.base), "USERPROFILE": str(self.base)}):
            api = PluginApi(manifest, self.registry)
            api.resolver("demo", lambda kind, name: ResolverHit(self.sound), ["sfx"])
        self.assertEqual((), self.registry.resolver_roots("demo"))
        self.refused("permissions.paths")


class SwapTests(ResolverTestCase):
    """A folder in the middle of the path, swapped for a link between the check of the root and the open."""

    def setUp(self):
        super().setUp()
        (self.root / "sub").mkdir()
        (self.root / "sub" / "echo.wav").write_bytes(b"echo from inside")
        (self.outside / "sub").mkdir()
        (self.outside / "sub" / "echo.wav").write_bytes(b"echo from outside")

    def swap_sub_for_a_link(self):
        (self.root / "sub").rename(self.base / "sub-original")
        (self.root / "sub").symlink_to(self.outside / "sub")

    @needs_symlink
    def test_folder_swapped_before_the_open_is_refused(self):
        self.returns(ResolverHit(self.root / "sub" / "echo.wav"))
        with swap_before_open(self.swap_sub_for_a_link):
            self.refused("outside permissions.paths")

    @needs_symlink
    def test_copy_step_rechecks_the_root(self):
        self.returns(ResolverHit(self.root / "sub" / "echo.wav"))
        hit, _ = self.resolve()
        assert hit is not None
        # The same file (same inode) is now reached through a link that leaves the root.
        (self.root / "sub").rename(self.outside / "moved")
        (self.root / "sub").symlink_to(self.outside / "moved")
        found = (hit["path"], hit["st_dev"], hit["st_ino"], hit["st_size"])
        with self.assertRaises(safe_copy.UnsafeFileError) as caught:
            safe_copy.recheck(*found, roots=self.registry.resolver_roots("demo"))
        self.assertEqual(safe_copy.OUTSIDE, caught.exception.reason)

    def test_case_variant_of_the_root_is_inside(self):
        variant = self.base / self.root.name.upper() / "door.wav"
        if not variant.exists():
            self.skipTest("the disk is case-sensitive")
        self.returns(ResolverHit(variant))
        hit, warnings = self.resolve()
        self.assertEqual([], warnings)
        assert hit is not None
        self.assertEqual(self.sound.stat().st_ino, hit["st_ino"])


class IsolationTests(ResolverTestCase):
    def test_exception_becomes_a_warning_and_the_next_resolver_runs(self):
        def says(kind, name):
            raise PluginError("Set up the archive.")

        def leaks(kind, name):
            raise RuntimeError("secret-of-the-plugin")

        def exits(kind, name):
            raise SystemExit(3)

        self.add(says, owner="alpha")
        self.add(leaks, owner="beta")
        self.add(exits, owner="gamma")
        self.add(lambda kind, name: ResolverHit(self.sound), owner="zeta")
        hit, warnings = self.resolve()
        assert hit is not None
        self.assertEqual("zeta", hit["store"])
        self.assertEqual("Plugin alpha: Set up the archive.", warnings[0])
        self.assertIn("RuntimeError", warnings[1])
        self.assertNotIn("secret-of-the-plugin", warnings[1])
        self.assertIn("SystemExit", warnings[2])

    def test_hostile_path_object_is_isolated(self):
        class HostilePath:
            def __fspath__(self):
                raise SystemExit(1)

        self.returns(ResolverHit(HostilePath()))  # type: ignore[arg-type]
        self.refused("SystemExit")

    def test_plugin_stdout_goes_to_stderr(self):
        def noisy(kind, name):
            sys.stdout.write("noise from the resolver\n")

        self.add(noisy)
        with patch("sys.stdout", new=io.StringIO()) as out, patch("sys.stderr", new=io.StringIO()) as err:
            self.resolve()
        self.assertNotIn("noise", out.getvalue())
        self.assertIn("noise", err.getvalue())


class CopyTests(ResolverTestCase):
    def hit(self):
        self.returns(ResolverHit(self.sound))
        hit, _ = self.resolve()
        assert hit is not None
        return hit

    def test_copy_rechecks_and_never_touches_the_original(self):
        hit = self.hit()
        target = self.base / "export" / "sound.wav"
        target.parent.mkdir()
        before = self.sound.stat()
        fd, _ = safe_copy.recheck(hit["path"], hit["st_dev"], hit["st_ino"], hit["st_size"])
        try:
            safe_copy.copy_from_fd(fd, target, http.DOWNLOAD_MAX_BYTES)
        finally:
            os.close(fd)
        self.assertEqual(b"creaking", target.read_bytes())
        self.assertNotEqual(before.st_ino, target.stat().st_ino)
        self.assertEqual(before.st_mode, self.sound.stat().st_mode)
        self.assertEqual(1, self.sound.stat().st_nlink)

    def test_file_swapped_after_the_hit_is_refused_at_copy_time(self):
        hit = self.hit()
        swapped = self.root / "swapped.wav"
        swapped.write_bytes(b"another sound")
        swapped.replace(self.sound)
        with self.assertRaises(safe_copy.UnsafeFileError) as caught:
            safe_copy.recheck(hit["path"], hit["st_dev"], hit["st_ino"], hit["st_size"])
        self.assertEqual(safe_copy.CHANGED, caught.exception.reason)


class LicenseLineTests(unittest.TestCase):
    def test_license_is_one_inert_line_with_the_plugin_prefix(self):
        line = license_line("demo", "CC BY [see](http://example.com) <img src=x>\n**free**")
        self.assertTrue(line.startswith("License reported by the plugin demo: "))
        self.assertNotIn("\n", line)
        # Markup comes out escaped with a backslash: it becomes text, never a link, image or emphasis.
        self.assertIn("\\[see\\]", line)
        self.assertIn("\\<img", line)
        self.assertIn("\\*\\*free\\*\\*", line)
        self.assertNotIn("http://example.com", line)


class CheckResolverTests(unittest.TestCase):
    def test_shape_failures_read_clearly(self):
        testing.check_resolver(ResolverSpec("demo", ("sfx",), lambda kind, name: None))
        for spec, fragment in (
            (object(), "api.resolver"),
            (ResolverSpec("demo", ("marca",), lambda kind, name: None), "kinds"),
            (ResolverSpec("demo", (), lambda kind, name: None), "kinds"),
            (ResolverSpec("demo", ("sfx",), cast("Any", lambda kind: None)), "(kind, name)"),
        ):
            with self.subTest(fragment=fragment), self.assertRaises(AssertionError) as caught:
                testing.check_resolver(spec)  # type: ignore[arg-type]
            self.assertIn(fragment, str(caught.exception))


if __name__ == "__main__":
    unittest.main()
