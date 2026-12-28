"""getbrolls.toml after the gates: warnings of the trust preview and the `GB_HOME` of the profile.

A `home`/`runtime_dir`/`cache_dir` inside the folder of the toml can be written by whoever can write to
the repository; the `.env` and the `plugins.json` of that `GB_HOME` are not part of the profile's sha.
So the preview warns and, when `GB_HOME` comes from the profile, those two files go through the same
refusals as the toml itself (link, another owner, writable by group/others).
"""

import json
import os
import stat
import types
import unittest
import unittest.mock

import _isolation  # noqa: F401  (import effect: sets GB_HOME)  # pylint: disable=unused-import
from test_profile_cli import ProfileCliCase, write

from getbrolls import profile, profile_load
from getbrolls.errors import UsageError
from getbrolls.sdk import marketplace, plugin_state

POSIX = os.name != "nt"


class TrustPreviewWarningTests(ProfileCliCase):
    def test_dirs_inside_the_profile_folder_are_warned(self):
        write(self.toml, 'home = "state"\nruntime_dir = "rt"\ncache_dir = "../outside"\n')
        preview = self.json_out(self.run_cli("profile", "--action", "trust"))
        warnings = "\n".join(preview["warnings"])
        self.assertIn("`home`", warnings)
        self.assertIn("`runtime_dir`", warnings)
        self.assertNotIn("`cache_dir`", warnings)
        self.assertIn(".env", warnings)

    def test_absolute_dirs_outside_the_folder_are_not_warned(self):
        write(self.toml, f'home = "{(self.tmp / "elsewhere").as_posix()}"\n')
        preview = self.json_out(self.run_cli("profile", "--action", "trust"))
        self.assertEqual([], preview["warnings"])

    def test_unknown_plugin_ids_are_warned(self):
        (self.home / "plugins" / "known_plugin").mkdir(parents=True)
        write(self.toml, 'plugins = ["known_plugin", "ghost_plugin"]\n')
        preview = self.json_out(self.run_cli("profile", "--action", "trust"))
        warnings = "\n".join(preview["warnings"])
        self.assertIn("ghost_plugin", warnings)
        self.assertNotIn("known_plugin", warnings)


@unittest.skipUnless(POSIX, "owner and group/other permissions exist only on POSIX")
class ProfileHomeGuardTests(ProfileCliCase):
    def trusted_home(self):
        write(self.toml, 'home = "h"\n')
        env = self.env(GB_HOME=None, GB_GIF_WIDTH=None)
        self.trust(env=env)
        return self.ws / "h", env

    def test_world_writable_env_in_the_profile_home_is_refused(self):
        home, env = self.trusted_home()
        dotenv = write(home / ".env", "GB_GIF_WIDTH=333\n")
        dotenv.chmod(0o666)
        done = self.run_cli("status", "--project", self.project(), env=env)
        self.assertEqual(2, done.returncode, done.stdout + done.stderr)
        self.assertIn("can be written by other users", done.stderr)

    def test_symlinked_env_in_the_profile_home_is_refused(self):
        home, env = self.trusted_home()
        real = write(self.tmp / "real.env", "GB_GIF_WIDTH=333\n")
        home.mkdir(parents=True, exist_ok=True)
        (home / ".env").symlink_to(real)
        done = self.run_cli("status", "--project", self.project(), env=env)
        self.assertEqual(2, done.returncode, done.stdout + done.stderr)
        self.assertIn("link", done.stderr)

    def test_world_writable_plugins_json_in_the_profile_home_is_refused(self):
        home, env = self.trusted_home()
        state = write(home / "plugins.json", '{"enabled": {}}\n')
        state.chmod(0o666)
        done = self.run_cli("plugins", "--action", "list", env=env)
        self.assertEqual(2, done.returncode, done.stdout + done.stderr)
        self.assertIn("plugins.json", done.stderr)

    def test_a_record_of_marketplaces_that_is_a_link_or_that_others_can_write_is_refused(self):
        """It says where the plugins come from: the same refusals as `plugins.json`."""
        home, env = self.trusted_home()
        real = write(self.tmp / "real.json", '{"schema": "getbrolls.marketplaces/1", "marketplaces": {}}\n')
        home.mkdir(parents=True, exist_ok=True)
        record = home / "marketplaces.json"
        record.symlink_to(real)
        done = self.run_cli("plugins", "--action", "marketplace-list", env=env)
        self.assertEqual(2, done.returncode, done.stdout + done.stderr)
        self.assertIn("marketplaces.json", done.stderr)
        self.assertIn("link", done.stderr)
        record.unlink()
        write(record, real.read_text(encoding="utf-8")).chmod(0o664)
        done = self.run_cli("plugins", "--action", "marketplace-list", env=env)
        self.assertEqual(2, done.returncode, done.stdout + done.stderr)
        self.assertIn("can be written by other users", done.stderr)
        record.chmod(0o644)
        done = self.run_cli("plugins", "--action", "marketplace-list", env=env)
        self.assertEqual(0, done.returncode, done.stdout + done.stderr)

    def test_the_state_of_the_plugins_is_never_writable_by_the_group(self):
        """With the umask 002 of many Linux systems, the program refused in a profile what it had just written."""
        with unittest.mock.patch.dict(os.environ, {"GB_HOME": str(self.home)}):
            before = os.umask(0o002)
            try:
                plugin_state.write_state({"enabled": {}})
                marketplace._write_state({"marketplaces": {}})
                marketplace._write_cache("example", b"{}")
            finally:
                os.umask(before)
        for name in ("plugins.json", "marketplaces.json", "marketplaces", "marketplaces/example"):
            with self.subTest(name=name):
                self.assertEqual(0, (self.home / name).stat().st_mode & 0o022)

    def test_symlinked_marketplaces_in_the_profile_home_is_refused(self):
        home, env = self.trusted_home()
        (self.tmp / "outside").mkdir()
        home.mkdir(parents=True, exist_ok=True)
        (home / "marketplaces").symlink_to(self.tmp / "outside", target_is_directory=True)
        done = self.run_cli("plugins", "--action", "marketplace-list", env=env)
        self.assertEqual(2, done.returncode, done.stdout + done.stderr)
        self.assertIn("marketplaces", done.stderr)
        self.assertIn("link", done.stderr)

    def test_a_marketplaces_folder_in_the_profile_home_is_accepted(self):
        home, env = self.trusted_home()
        (home / "marketplaces").mkdir(parents=True)
        done = self.run_cli("plugins", "--action", "marketplace-list", env=env)
        self.assertEqual(0, done.returncode, done.stdout + done.stderr)
        self.assertEqual([], json.loads(done.stdout)["marketplaces"])

    def test_a_marketplaces_folder_others_can_write_or_a_file_in_its_place_is_refused(self):
        home, env = self.trusted_home()
        folder = home / "marketplaces"
        folder.mkdir(parents=True)
        folder.chmod(0o777)
        done = self.run_cli("plugins", "--action", "marketplace-list", env=env)
        self.assertEqual(2, done.returncode, done.stdout + done.stderr)
        self.assertIn("can be written by other users", done.stderr)
        folder.rmdir()
        write(folder, "not a folder\n")
        done = self.run_cli("plugins", "--action", "marketplace-list", env=env)
        self.assertEqual(2, done.returncode, done.stdout + done.stderr)
        self.assertIn("is not a folder", done.stderr)

    def test_the_marketplaces_folder_the_program_creates_passes_the_guard_with_any_umask(self):
        for mask in (0o022, 0o002, 0):
            home = self.tmp / f"home-{mask:o}"
            before = os.umask(mask)
            try:
                with unittest.mock.patch.dict(os.environ, {"GB_HOME": str(home)}):
                    marketplace._write_cache("example", b"{}")  # pylint: disable=protected-access
            finally:
                os.umask(before)
            with self.subTest(umask=oct(mask)):
                profile_load._guard_file(home / "marketplaces", "marketplaces", folder=True)

    def test_a_junction_in_place_of_the_marketplaces_folder_is_refused(self):
        """On Windows, `lstat` shows a junction as a folder; only the reparse tag says that it leads elsewhere."""
        owner = self.tmp.stat().st_uid
        for tag, refused in ((0xA0000003, True), (0x9000001A, False)):  # a junction and a OneDrive folder
            info = types.SimpleNamespace(st_mode=stat.S_IFDIR | 0o700, st_uid=owner, st_reparse_tag=tag)
            with self.subTest(tag=hex(tag)), unittest.mock.patch("os.lstat", return_value=info):
                if not refused:
                    profile_load._guard_file(self.tmp / "marketplaces", "marketplaces", folder=True)
                    continue
                with self.assertRaisesRegex(UsageError, "is a link"):
                    profile_load._guard_file(self.tmp / "marketplaces", "marketplaces", folder=True)

    def test_marketplace_remove_refuses_a_linked_cache_folder(self):
        (self.tmp / "outside" / "example").mkdir(parents=True)
        (self.home / "marketplaces").symlink_to(self.tmp / "outside", target_is_directory=True)
        with unittest.mock.patch.dict(os.environ, {"GB_HOME": str(self.home)}), self.assertRaises(ValueError) as raised:
            marketplace.remove("example")
        self.assertIn("link", str(raised.exception))
        self.assertTrue((self.tmp / "outside" / "example").is_dir(), "nothing outside $GB_HOME is deleted")

    def test_a_private_env_in_the_profile_home_still_works(self):
        home, env = self.trusted_home()
        write(home / ".env", "GB_GIF_WIDTH=333\n")
        done = self.run_cli("doctor", env=env)
        self.assertIn(done.returncode, (0, 4), done.stderr)
        self.assertEqual(333, json.loads(done.stdout)["preview"]["width"])

    def test_the_guard_is_only_for_a_home_from_the_profile(self):
        dotenv = write(self.home / ".env", "GB_GIF_WIDTH=333\n")
        dotenv.chmod(0o666)
        done = self.run_cli("--profile", "off", "status", "--project", self.project())
        self.assertEqual(0, done.returncode, done.stderr)
        self.assertFalse(profile.PROFILE_NAME in done.stderr)


if __name__ == "__main__":
    unittest.main()
