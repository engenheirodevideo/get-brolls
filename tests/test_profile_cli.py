"""getbrolls.toml in the CLI: `--profile`, `profile show|trust|untrust`, order of the layers and `doctor`."""

import contextlib
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from argparse import Namespace
from pathlib import Path
from unittest.mock import patch

import _isolation  # noqa: F401  (import effect: sets GB_HOME)  # pylint: disable=unused-import
from _paths import cli, split_command, suggested_argv
from _plugin_pins import pin_plugins
from test_sdk_loader import MANIFEST, PLUGIN_CODE

from getbrolls import _paths, capabilities, cli_parser, config, env_loader, profile, serve
from getbrolls import cli as gb_cli
from getbrolls.errors import UsageError
from getbrolls.sdk import loader

POSIX = os.name != "nt"
# What the environment of whoever runs this must not decide for these tests.
_DROPPED = {*profile.FIELDS.values(), "GB_PROFILE", "GB_PROFILE_SHA256", "GB_ENV_FILE"}


def write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    if POSIX:
        path.chmod(0o644)
    return path


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


class ProfileCliCase(unittest.TestCase):
    """A temporary workspace with getbrolls.toml, a GB_HOME of its own and discovery on."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()  # pylint: disable=consider-using-with
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name).resolve()
        self.ws = self.tmp / "ws"
        self.ws.mkdir()
        self.home = self.tmp / "gbhome"
        self.home.mkdir()
        self.toml = self.ws / profile.PROFILE_NAME

    def env(self, **extra):
        environ = {key: value for key, value in os.environ.items() if key not in _DROPPED}
        environ["GB_HOME"] = str(self.home)
        # Default folders (cache, `~/.getbrolls`) land in a fake user, never in the real one.
        environ["HOME"] = environ["USERPROFILE"] = str(self.tmp / "user")
        for key, value in extra.items():
            if value is None:
                environ.pop(key, None)
            else:
                environ[key] = value
        return environ

    def run_cli(self, *args, env=None, cwd=None):
        return subprocess.run(
            cli(*args),
            cwd=cwd or self.ws,
            env=env if env is not None else self.env(),
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )

    def json_out(self, done, code=0):
        self.assertEqual(code, done.returncode, done.stderr or done.stdout)
        return json.loads(done.stdout if done.stdout.strip() else done.stderr)

    def project(self):
        """A project that `status` recognizes (it already has `brolls/`)."""
        (self.ws / "p" / "brolls").mkdir(parents=True, exist_ok=True)
        return self.ws / "p"

    def trust(self, path=None, env=None):
        path = path or self.toml
        done = self.run_cli("profile", "--action", "trust", "--path", path, "--yes", "--expect", sha(path), env=env)
        self.assertTrue(self.json_out(done)["trusted"])


class StrictCommandTests(ProfileCliCase):
    def test_untrusted_profile_blocks_a_project_command_before_touching_it(self):
        write(self.toml, 'cache_dir = "c"\n')
        (self.ws / "p").mkdir()
        done = self.run_cli("status", "--project", self.ws / "p")
        self.assertEqual(2, done.returncode, done.stderr)
        error = json.loads(done.stderr)
        self.assertEqual("USAGE_ERROR", error["error_code"])
        self.assertIn("profile --action trust", error["error"])
        self.assertFalse((self.ws / "p" / "brolls").exists())
        self.assertFalse((self.ws / "c").exists())

    def test_a_profile_saved_with_a_bom_is_read_and_trusted_by_its_own_bytes(self):
        self.toml.write_bytes(b"\xef\xbb\xbf" + b'requires = ">=2.6,<3"\ncache_dir = "c"\n')
        preview = self.json_out(self.run_cli("profile", "--action", "trust"))
        self.assertEqual((">=2.6,<3", sha(self.toml)), (preview["requires"], preview["sha256"]))
        self.trust()
        shown = self.json_out(self.run_cli("profile", "--action", "show"))["profile"]
        self.assertEqual(("trusted", None), (shown["trust"], shown["error"]))
        self.json_out(self.run_cli("status", "--project", self.project()))

    def test_profile_trust_preview_then_confirm(self):
        write(self.toml, 'cache_dir = "c"\n')
        preview = self.json_out(self.run_cli("profile", "--action", "trust"))
        self.assertIs(False, preview["trusted"])
        self.assertEqual(sha(self.toml), preview["sha256"])
        self.assertEqual({"GB_CACHE_DIR": str(self.ws / "c")}, preview["would_set"])
        argv = split_command(preview["confirm"]["command"])
        self.assertEqual(["profile", "--action", "trust"], argv[argv.index("profile") : argv.index("profile") + 3])
        confirmed = self.json_out(self.run_cli(*argv[argv.index("profile") :]))
        self.assertIs(True, confirmed["trusted"])
        store = json.loads((self.home / profile.TRUST_FILE).read_text(encoding="utf-8"))
        self.assertEqual([sha(self.toml)], [entry["sha256"] for entry in store["profiles"].values()])
        self.assertEqual(0, self.run_cli("status", "--project", self.project()).returncode)

    def test_edited_profile_needs_trust_again_and_untrust_undoes(self):
        write(self.toml, 'cache_dir = "c"\n')
        self.trust()
        self.assertEqual(0, self.run_cli("status", "--project", self.project()).returncode)
        write(self.toml, 'cache_dir = "other"\n')
        done = self.run_cli("status", "--project", self.ws / "p")
        self.assertEqual(2, done.returncode, done.stderr)
        self.assertIn("changed after", json.loads(done.stderr)["error"])
        self.trust()
        removed = self.json_out(self.run_cli("profile", "--action", "untrust"))
        self.assertIs(True, removed["removed"])
        self.assertEqual(2, self.run_cli("status", "--project", self.ws / "p").returncode)

    def test_requires_mismatch_is_exit_4_for_commands_and_missing_in_doctor(self):
        write(self.toml, 'requires = ">=99"\n')
        self.trust()
        (self.ws / "p").mkdir()
        done = self.run_cli("status", "--project", self.ws / "p")
        self.assertEqual(4, done.returncode, done.stderr)
        self.assertEqual("PREREQUISITE_MISSING", json.loads(done.stderr)["error_code"])
        doctor = self.json_out(self.run_cli("doctor"), 4)
        entry = next(e for e in doctor["summary"]["missing"] if e["item"] == "getbrolls.toml profile")
        self.assertIn(">=99", entry["note"])
        self.assertIs(False, doctor["install"]["profile"]["requires"]["ok"])

    def test_tolerant_commands_report_instead_of_failing(self):
        write(self.toml, 'cache_dir = "c"\n')
        self.assertEqual(0, self.run_cli("capabilities").returncode)
        self.assertIn(self.run_cli("setup", "--check").returncode, (0, 4))
        shown = self.json_out(self.run_cli("profile", "--action", "show"))
        self.assertEqual("untrusted", shown["profile"]["trust"])
        self.assertEqual([], shown["profile"]["applied"])

    def test_setup_where_and_check_answer_under_an_untrusted_profile_but_install_stops(self):
        # The launchers ask `setup --where` from any folder: an untrusted profile
        # on the way must not bring them down. Installing still requires trust.
        write(self.toml, 'runtime_dir = "rt"\n')
        where = self.json_out(self.run_cli("setup", "--where", "venv"))
        self.assertEqual("venv", where["part"])
        self.assertEqual("gb_home", where["source"])  # the untrusted runtime_dir does not count
        self.assertIn("in_use", where)
        self.assertIn(self.run_cli("setup", "--check").returncode, (0, 4))
        done = self.run_cli("setup")
        self.assertEqual(2, done.returncode, done.stderr)
        self.assertIn("profile --action trust", json.loads(done.stderr)["error"])
        self.assertFalse((self.ws / "rt").exists())
        self.assertFalse((self.home / "runtime").exists())


class DoctorTests(ProfileCliCase):
    def test_trusted_profile_reaches_doctor(self):
        ffprobe = shutil.which("ffprobe")
        if not ffprobe:
            self.skipTest("ffprobe is not on PATH")
        write(self.toml, f"[tools]\nffprobe = {json.dumps(ffprobe)}\n")
        self.trust()
        doctor = json.loads(self.run_cli("doctor").stdout)
        self.assertEqual(str(Path(ffprobe).resolve()), doctor["tool_paths"]["GB_FFPROBE_PATH"])
        block = doctor["install"]["profile"]
        self.assertEqual("cwd", block["source"])
        self.assertEqual("trusted", block["trust"])
        self.assertEqual("profile", block["values"]["tools.ffprobe"]["source"])
        self.assertEqual(str(self.home / profile.TRUST_FILE), block["trust_file"])
        self.assertNotIn("getbrolls.toml profile", [e["item"] for e in doctor["summary"]["missing"]])

    def test_doctor_reports_an_untrusted_profile_as_missing_and_exits_4(self):
        write(self.toml, 'cache_dir = "c"\n')
        doctor = self.json_out(self.run_cli("doctor"), 4)
        self.assertIs(False, doctor["ready"])
        self.assertEqual("untrusted", doctor["install"]["profile"]["trust"])
        entry = next(e for e in doctor["summary"]["missing"] if e["item"] == "getbrolls.toml profile")
        self.assertIn("profile --action trust", entry["fix"])
        self.assertFalse((self.ws / "c").exists())

    def test_the_commands_of_an_untrusted_profile_run_from_another_folder(self):
        """The folder has the shape of a password (`Basic ...`): the command names it all the same."""
        ws = self.tmp / "Basic course one"
        (ws / "p" / "brolls").mkdir(parents=True)
        toml = ws / profile.PROFILE_NAME
        write(toml, 'cache_dir = "c"\n')
        refused = self.json_out(self.run_cli("status", "--project", ws / "p", cwd=self.tmp), 2)
        commands = re.findall(r"`([^`]*profile --action \w+ [^`]*)`", refused["error"])
        self.assertEqual(2, len(commands), refused["error"])
        shown, trusted = (self.json_out(self.run_cli(*suggested_argv(command), cwd=self.home)) for command in commands)
        self.assertEqual(str(toml), shown["profile"]["path"])
        self.assertEqual((str(toml), False), (trusted["path"], trusted["trusted"]))
        nowhere = self.json_out(self.run_cli("profile", "--action", "trust", cwd=self.home), 2)
        self.assertIn("give the file with `--path`", nowhere["error"])

    def test_doctor_reports_an_invalid_profile_without_crashing(self):
        write(self.toml, "field_that_does_not_exist = 1\n")
        doctor = self.json_out(self.run_cli("doctor"), 4)
        block = doctor["install"]["profile"]
        self.assertEqual("invalid", block["trust"])
        self.assertIn("field_that_does_not_exist", block["error"])
        entry = next(e for e in doctor["summary"]["missing"] if e["item"] == "getbrolls.toml profile")
        self.assertIn("profile --action show", entry["fix"])


class LayerOrderTests(ProfileCliCase):
    def test_profile_show_lists_every_field_with_its_source(self):
        user = self.tmp / "user"
        write(self.toml, 'home = "h"\ncache_dir = "c"\n')
        env = self.env(GB_HOME=None, HOME=str(user), USERPROFILE=str(user), GB_CACHE_DIR=str(self.tmp / "cache"))
        self.trust(env=env)
        shown = self.json_out(self.run_cli("profile", "--action", "show", env=env))
        values = shown["profile"]["values"]
        self.assertEqual({"source": "profile", "env": "GB_HOME", "value": str(self.ws / "h")}, values["home"])
        self.assertEqual("env", values["cache_dir"]["source"])
        self.assertEqual("default", values["runtime_dir"]["source"])
        self.assertEqual(set(profile.FIELDS), set(values))
        self.assertIn("source", shown["env_file"])
        self.assertEqual(str(user / ".getbrolls" / profile.TRUST_FILE), shown["profile"]["trust_file"])
        env_file = write(self.tmp / "neutral.env", "")
        flagged = self.json_out(self.run_cli("--env-file", env_file, "profile", "--action", "show", env=env))
        self.assertEqual("flag", flagged["env_file"]["source"])

    def test_profile_home_decides_which_home_env_is_read(self):
        user = self.tmp / "user"
        write(self.toml, 'home = "h"\n')
        write(self.ws / "h" / ".env", "GB_GIF_WIDTH=333\n")
        env = self.env(GB_HOME=None, HOME=str(user), USERPROFILE=str(user), GB_GIF_WIDTH=None)
        self.trust(env=env)
        doctor = json.loads(self.run_cli("doctor", env=env).stdout)
        self.assertEqual("gb_home", doctor["install"]["env_file"]["source"])
        self.assertEqual(str(self.ws / "h" / ".env"), doctor["install"]["env_file"]["path"])
        self.assertEqual(333, doctor["preview"]["width"])
        self.assertEqual(str(self.ws / "h"), doctor["install"]["gb_home"])
        self.assertEqual("profile", doctor["install"]["gb_home_source"])
        block = doctor["install"]["profile"]
        self.assertEqual((str(self.toml), "trusted"), (block["path"], block["trust"]))
        self.assertIn("GB_HOME", block["applied"])
        self.assertEqual("env", json.loads(self.run_cli("doctor").stdout)["install"]["gb_home_source"])

    def test_profile_home_beats_gb_home_from_an_env_file_and_warns(self):
        user = self.tmp / "user"
        write(self.toml, 'home = "h"\n')
        env_file = write(self.tmp / "other.env", f"GB_HOME={self.tmp / 'from-env'}\n")
        env = self.env(GB_HOME=None, HOME=str(user), USERPROFILE=str(user))
        self.trust(env=env)
        doctor = json.loads(self.run_cli("--env-file", env_file, "doctor", env=env).stdout)
        self.assertEqual(
            (str(self.ws / "h"), "profile"), (doctor["install"]["gb_home"], doctor["install"]["gb_home_source"])
        )
        codes = [w["code"] for w in doctor.get("warnings", [])]
        self.assertIn("ENV_GB_HOME_IGNORED", codes)
        # Without `home` in the profile, the GB_HOME of the .env counts as before (with only a deprecation warning).
        write(self.toml, 'cache_dir = "c"\n')
        self.trust(env=env)
        doctor = json.loads(self.run_cli("--env-file", env_file, "doctor", env=env).stdout)
        self.assertEqual(str(self.tmp / "from-env"), doctor["install"]["gb_home"])
        self.assertNotIn("ENV_GB_HOME_IGNORED", [w["code"] for w in doctor.get("warnings", [])])

    def test_env_file_beats_profile(self):
        write(self.home / ".env", f"GB_CACHE_DIR={self.tmp / 'from-env'}\n")
        write(self.toml, 'cache_dir = "c"\n')
        self.trust()
        values = self.json_out(self.run_cli("profile", "--action", "show"))["profile"]["values"]
        self.assertEqual(
            {"env": "GB_CACHE_DIR", "value": str(self.tmp / "from-env"), "source": "env_file"}, values["cache_dir"]
        )

    def test_profile_flag_and_off(self):
        write(self.toml, 'cache_dir = "c"\n')
        other = write(self.tmp / "other" / "other.toml", 'cache_dir = "d"\n')
        self.trust(other)
        shown = self.json_out(self.run_cli("--profile", other, "profile", "--action", "show"))["profile"]
        self.assertEqual(("flag", "trusted"), (shown["source"], shown["trust"]))
        self.assertEqual(str(self.tmp / "other" / "d"), shown["values"]["cache_dir"]["value"])
        off = self.json_out(self.run_cli("--profile", "off", "profile", "--action", "show"))["profile"]
        self.assertEqual(("disabled", None), (off["trust"], off["path"]))
        self.assertEqual(0, self.run_cli("--profile", "off", "status", "--project", self.project()).returncode)

    def test_child_rejects_an_inherited_profile_that_changed(self):
        write(self.toml, 'cache_dir = "c"\n')
        self.project()
        inherited = self.env(GB_PROFILE=str(self.toml), GB_PROFILE_SHA256=sha(self.toml))
        self.assertEqual(0, self.run_cli("status", "--project", self.ws / "p", env=inherited).returncode)
        write(self.toml, 'cache_dir = "other"\n')
        done = self.run_cli("status", "--project", self.ws / "p", env=inherited)
        self.assertEqual(2, done.returncode, done.stderr)
        self.assertIn("changed after", json.loads(done.stderr)["error"])


class PluginCeilingTests(ProfileCliCase):
    def test_plugins_ceiling_reaches_the_loader(self):
        folder = self.home / "plugins" / MANIFEST["id"]
        write(folder / "getbrolls-plugin.json", json.dumps(MANIFEST))
        write(folder / "plugin.py", PLUGIN_CODE)
        pin_plugins(MANIFEST["id"], home=self.home)
        write(self.toml, "plugins = []\n")
        self.trust()
        listed = self.json_out(self.run_cli("plugins", "--action", "list"))
        # The ceiling is the profile's, not a GB_PLUGINS that the person set: the reason says so.
        self.assertEqual("profile", listed["selection"])
        self.assertTrue(listed["plugins"])
        for row in listed["plugins"]:
            self.assertEqual(("disabled", loader.PROFILE_PLUGINS_REASON), (row["status"], row["reason"]), row)
            self.assertIn("turned off by the workspace profile (getbrolls.toml `plugins`)", row["reason"])
            self.assertNotIn("GB_PLUGINS", row["reason"])
        doctor = json.loads(self.run_cli("doctor").stdout)
        rows = [row for row in doctor["plugins"] if row.get("id") == MANIFEST["id"]]
        self.assertTrue(rows, doctor["plugins"])
        self.assertNotIn("GB_PLUGINS", json.dumps(rows, ensure_ascii=False))
        self.assertIn("workspace profile", json.dumps(rows, ensure_ascii=False))
        # With GB_PLUGINS from the environment itself (no profile), the reason is still the variable's.
        env = self.env(GB_PLUGINS="off", GB_PROFILE="off")
        listed = self.json_out(self.run_cli("plugins", "--action", "list", env=env))
        self.assertEqual("GB_PLUGINS", listed["selection"])
        self.assertEqual(loader.GB_PLUGINS_REASON, listed["plugins"][0]["reason"])

    def test_install_warns_when_the_profile_ceiling_blocks_the_plugin(self):
        source = self.tmp / "src" / MANIFEST["id"]
        write(source / "getbrolls-plugin.json", json.dumps(MANIFEST))
        write(source / "plugin.py", PLUGIN_CODE)
        write(self.toml, "plugins = []\n")
        self.trust()
        preview = self.json_out(self.run_cli("plugins", "--action", "install", "--source", source))
        self.assertNotIn("PLUGIN_SELECTION_BLOCKS", [w["code"] for w in preview.get("warnings", [])])
        done = self.json_out(
            self.run_cli(
                "plugins", "--action", "install", "--source", source, "--yes", "--expect", preview["plugin"]["sha256"]
            )
        )
        self.assertTrue(done["installed"])
        warning = next(w for w in done["warnings"] if w["code"] == "PLUGIN_SELECTION_BLOCKS")
        self.assertIn("workspace profile", warning["message"])

    def test_loader_hint_names_the_profile_when_the_ceiling_is_its(self):
        row = {"id": "demo", "status": "disabled", "reason": loader.GB_PLUGINS_REASON}
        with patch.dict(os.environ, {"GB_PLUGINS": "off"}), patch.dict(_paths._PROFILE_ENV, {}, clear=True):  # pylint: disable=protected-access
            self.assertIn("Include demo in GB_PLUGINS", loader.status_hint(row, "default"))
            _paths.note_profile_env({"GB_PLUGINS": "off"})
            hint = loader.status_hint(row, "default")
        self.assertIn("getbrolls.toml profile", hint)
        self.assertNotIn("Include demo in GB_PLUGINS", hint)


class InProcessCase(ProfileCliCase):
    """`cli.main` and `load_environment` in this very process, with an isolated environment and state."""

    def setUp(self):
        super().setUp()
        patcher = patch.dict(os.environ, self.env(), clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)
        profile.reset_state()
        self.addCleanup(profile.reset_state)
        saved = dict(config._ENV_APPLIED)  # pylint: disable=protected-access
        self.addCleanup(lambda: (config._ENV_APPLIED.clear(), config._ENV_APPLIED.update(saved)))  # pylint: disable=protected-access
        self.addCleanup(env_loader.load_env, self.tmp / "does-not-exist.env")

    def trust_here(self, path=None):
        path = path or self.toml
        located = profile.locate(None, str(path))
        profile.trust(path, located=located, yes=True, expect=sha(path))

    def main(self, *argv):
        with contextlib.redirect_stderr(io.StringIO()), contextlib.chdir(self.ws):
            return gb_cli.main(list(argv))

    @staticmethod
    def args(**values):
        return Namespace(**{"command": "status", "project": None, "env_file": None, "profile": None, **values})


class InProcessTests(InProcessCase):
    def test_runtime_dir_from_the_profile_reports_source_profile(self):
        write(self.toml, 'runtime_dir = "rt"\n')
        self.trust_here()
        doctor = self.main("--profile", str(self.toml), "doctor")
        self.assertEqual("profile", doctor["install"]["runtime"]["venv"]["source"])
        self.assertEqual(str(self.ws / "rt" / ".venv"), doctor["install"]["runtime"]["venv"]["path"])

    def test_second_load_in_execute_keeps_the_discovery_source(self):
        write(self.toml, 'cache_dir = "c"\n')
        self.trust_here()
        doctor = self.main("doctor")
        self.assertEqual(
            ("cwd", "trusted"), (doctor["install"]["profile"]["source"], doctor["install"]["profile"]["trust"])
        )

    def test_children_inherit_the_active_profile(self):
        write(self.toml, 'cache_dir = "c"\n')
        self.trust_here()
        with contextlib.chdir(self.ws):
            env_loader.load_environment(self.args(), warn=False)
        self.assertEqual(str(self.toml), os.environ["GB_PROFILE"])
        self.assertEqual(sha(self.toml), os.environ["GB_PROFILE_SHA256"])
        self.assertEqual(str(self.ws / "c"), os.environ["GB_CACHE_DIR"])
        child = serve._child_environment(os.environ, None)  # pylint: disable=protected-access
        self.assertEqual(str(self.toml), child["GB_PROFILE"])
        self.assertEqual(sha(self.toml), child["GB_PROFILE_SHA256"])

    def test_no_profile_exports_off_to_children(self):
        with contextlib.chdir(self.ws):
            env_loader.load_environment(self.args(), warn=False)
        self.assertEqual("off", os.environ["GB_PROFILE"])
        self.assertNotIn("GB_PROFILE_SHA256", os.environ)

    def test_a_new_activation_never_trusts_what_this_process_exported(self):
        write(self.toml, 'cache_dir = "c"\n')
        self.trust_here()
        with contextlib.chdir(self.ws):
            env_loader.load_environment(self.args(), warn=False)
            self.assertEqual(str(self.toml), os.environ["GB_PROFILE"])
            profile.untrust(self.toml, located=profile.locate(None, str(self.toml)))
            with self.assertRaises(UsageError):
                profile.activate(self.args())
        self.assertNotIn("GB_PROFILE", os.environ)
        self.assertNotIn("GB_CACHE_DIR", os.environ)

    def test_same_args_reuse_the_activation(self):
        write(self.toml, 'cache_dir = "c"\n')
        self.trust_here()
        args = self.args()
        with contextlib.chdir(self.ws):
            first = profile.activate(args)
            self.assertIs(first, profile.activate(args))
            self.assertIsNot(first, profile.activate(self.args()))

    def test_tolerance_table(self):
        self.assertTrue(profile.tolerant(self.args(command="doctor")))
        self.assertTrue(profile.tolerant(self.args(command="capabilities")))
        self.assertTrue(profile.tolerant(self.args(command="setup", check=True)))
        self.assertTrue(profile.tolerant(self.args(command="setup", check=False, where="venv")))
        self.assertFalse(profile.tolerant(self.args(command="setup", check=False, where=None)))
        self.assertFalse(profile.tolerant(self.args(command="status")))

    def test_active_ceilings_follow_the_applied_profile(self):
        write(self.toml, 'plugins = ["beta"]\nmarketplaces = ["official"]\n')
        self.assertIsNone(profile.plugin_ceiling())
        with contextlib.chdir(self.ws):
            profile.activate(self.args(command="doctor"))
            self.assertIsNone(profile.marketplace_ceiling())  # untrusted: nothing counts
            self.trust_here()
            profile.activate(self.args())
        self.assertEqual(frozenset({"beta"}), profile.plugin_ceiling())
        self.assertEqual(frozenset({"official"}), profile.marketplace_ceiling())


class ProfileGrammarTests(ProfileCliCase):
    def test_old_positional_form_names_the_new_flag(self):
        for word in ("show", "trust", "untrust"):
            with self.subTest(word=word):
                done = self.run_cli("profile", word)
                self.assertEqual(2, done.returncode, done.stderr)
                error = json.loads(done.stderr.strip().splitlines()[-1])
                self.assertEqual("USAGE_ERROR", error["error_code"])
                self.assertIn(f"profile --action {word}", error["error"])
                self.assertEqual(f"--action {word}", error["suggestion"])
                self.assertEqual("", done.stdout)

    def test_old_path_positional_is_refused_with_the_path_flag(self):
        write(self.toml, 'cache_dir = "c"\n')
        done = self.run_cli("profile", "--action", "show", self.toml)
        self.assertEqual(2, done.returncode, done.stderr)
        self.assertIn("--path", json.loads(done.stderr.strip().splitlines()[-1])["error"])

    def test_path_flag_names_the_file(self):
        write(self.toml, 'cache_dir = "c"\n')
        preview = self.json_out(self.run_cli("profile", "--action", "trust", "--path", self.toml))
        self.assertEqual(str(self.toml), preview["path"])
        self.assertIn("profile --action trust --path", preview["confirm"]["command"])

    def test_the_renamed_hook_only_answers_the_positional_form(self):
        hook = cli_parser._profile_renamed  # pylint: disable=protected-access
        self.assertIsNone(hook(("--action=show", "show")))
        self.assertIsNone(hook(("--action", "bogus")))
        self.assertIsNone(hook(("--project", "p")))
        found = hook(("untrust", "x.toml"))
        assert found is not None
        self.assertEqual(("profile untrust", "profile --action untrust"), (found.old, found.new))
        self.assertEqual("profile_positional", found.reason)
        self.assertEqual("--action untrust", found.suggestion)
        done = self.run_cli("profile", "--action", "bogus")
        self.assertEqual(2, done.returncode, done.stderr)
        self.assertNotIn("was renamed", json.loads(done.stderr.strip().splitlines()[-1])["error"])

    def test_a_word_that_is_the_value_of_a_flag_is_not_the_old_command(self):
        for args in (
            ("--path", "trust"),
            ("--project", "show"),
            ("--expect", "untrust"),
            ("--pa", "trust"),
            ("--path=trust",),
        ):
            with self.subTest(args=args):
                done = self.run_cli("profile", *args)
                self.assertEqual(2, done.returncode, done.stderr)
                error = json.loads(done.stderr.strip().splitlines()[-1])
                self.assertNotIn("was renamed", error["error"])
                self.assertIn("--action", error["error"])
        for args in (("--yes", "trust"), ("--path", "x.toml", "show"), ("--pa", "x", "show")):
            with self.subTest(args=args):
                done = self.run_cli("profile", *args)
                self.assertIn("was renamed", json.loads(done.stderr.strip().splitlines()[-1])["error"], args)

    def test_an_ambiguous_flag_prefix_does_not_hide_the_old_command(self):
        done = self.run_cli("profile", "--p", "trust")  # `--p` abbreviates --path and --project
        self.assertEqual(2, done.returncode, done.stderr)
        self.assertIn("was renamed", json.loads(done.stderr.strip().splitlines()[-1])["error"])

    def test_the_parse_time_refusal_has_the_full_envelope(self):
        done = self.run_cli("profile", "show")
        error = json.loads(done.stderr.strip().splitlines()[-1])
        legacy = json.loads(self.run_cli("profile", "--action", "show", "x").stderr.strip().splitlines()[-1])
        self.assertEqual(2, done.returncode)
        self.assertEqual(
            ("profile", "error", "USAGE_ERROR"), (error["operation"], error["status"], error["error_code"])
        )
        self.assertTrue(error["at"])
        self.assertEqual(error["error"], error["message"])
        self.assertIn("`profile show` was renamed", error["error"])
        self.assertIn("renamed", error["error_en"])
        self.assertIn("`profile --action show`", error["error_en"])
        self.assertNotIn("required", error["error_en"])
        for key in ("operation", "status", "error_code", "at", "message", "error"):
            self.assertIn(key, legacy)


class CapabilitiesTests(unittest.TestCase):
    def test_capabilities_lists_profile_and_the_global_flag(self):
        manifest = capabilities.describe(gb_cli.build_parser())
        rows = {row["name"]: row for row in manifest["commands"]}
        self.assertIn("profile", rows)
        self.assertIs(True, rows["profile"]["read_only"])
        self.assertFalse(rows["profile"]["requires_project"])
        self.assertEqual(gb_cli.SUMMARIES["profile"], rows["profile"]["summary"])
        flags = {flag for option in manifest["global_options"] for flag in option["flags"]}
        self.assertIn("--profile", flags)
        action = next(o for o in rows["profile"]["options"] if o["dest"] == "action")
        self.assertEqual(["show", "trust", "untrust"], action["choices"])
        self.assertTrue(action["required"])


if __name__ == "__main__":
    unittest.main()
