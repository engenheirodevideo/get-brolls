"""The real wheel: build it, install it in a clean venv and use the CLI outside the repository.

The build comes from a temporary copy with only the files that git tracks (content of the
working tree), never from the root: nothing untracked enters the sdist and no `dist/`
appears in the repository. Without `uv`, without `git` or without network to download hatchling, the
module is skipped with the reason, except with `GB_REQUIRE_WHEEL_TESTS=1` (CI job
`package`), where what is missing becomes a failure.

With `GB_TEST_WHEEL_DIST=<folder>` nothing is built: the folder must have exactly the sdist and the
wheel of this version, the wheel with all the required data, and those are the files that get
installed and tested (the release workflow attests and publishes the same ones). Anything missing
becomes a failure, never a skip or a build in its place. Together with `GB_REQUIRE_WHEEL_TESTS=1`, the
given folder turns on the check of the real runtime of `GB_RUNTIME_DIR` in the release job.

Everything runs with its own `GB_HOME`, without `PYTHONPATH` and with the current folder outside the repository.
"""

import json
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import tomllib
import unittest
import urllib.request
import zipfile
from pathlib import Path
from typing import NoReturn

# The skill's personal folder goes to a temp dir: no test touches ~/.getbrolls.
import _isolation  # noqa: F401  (import side effect: defines GB_HOME)  # pylint: disable=unused-import
from _paths import ROOT, split_command

from getbrolls import __version__
from getbrolls import _paths as install_paths

REQUIRED = os.environ.get("GB_REQUIRE_WHEEL_TESTS") == "1"
SUPPLIED_DIST = os.environ.get("GB_TEST_WHEEL_DIST")
BUILD_TIMEOUT = 600
# The same pinned build tools as the workflows.
BUILD_PINS = ("--build-constraints", str(ROOT / "packaging" / "build-constraints.txt"), "--require-hashes")
RUN_TIMEOUT = 120
# What the sdist may carry besides the pyproject allowlist: metadata that hatchling generates.
LOCATE_PACKAGE = "import getbrolls, pathlib; print(pathlib.Path(getbrolls.__file__).parent)"
SDIST_EXTRAS = ("pyproject.toml", "PKG-INFO", ".gitignore")
FORBIDDEN_IN_SDIST = ("CLAUDE.md", "AGENTS.md", "GEMINI.md", "eval", "tests", ".github")

PLUGIN_MANIFEST = {
    "id": "call_cli",
    "name": "Call the CLI",
    "description": "Wheel test: register() calls this same installation through the api.",
    "version": "0.1.0",
    "sdk_api": 1,
    "requires_getbrolls": ">=2.6,<2.7",
    "entry": "plugin.py",
    "contributes": {"commands": ["cli_version"]},
    "permissions": {"network": [], "env": [], "paths": []},
}
PLUGIN_CODE = """import subprocess

from getbrolls.sdk import PluginError


def cli_version(args, ctx):
    return {"ok": True}


def register(api):
    done = subprocess.run([*api.cli_argv(), "--version"], capture_output=True, text=True, check=False)
    if done.returncode != 0 or "data: wheel" not in done.stdout:
        raise PluginError(f"api.cli_argv() did not run the wheel: {done.returncode} {done.stdout!r}")
    api.command("cli_version", cli_version, "Checks the CLI of this installation")
"""


def _sdist_allowlist():
    config = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    return tuple(config["tool"]["hatch"]["build"]["targets"]["sdist"]["only-include"])


def _unavailable(reason) -> NoReturn:
    """Skips the whole module, or fails when CI requires the wheel tests or handed over the files."""
    if SUPPLIED_DIST:
        raise AssertionError(f"GB_TEST_WHEEL_DIST={SUPPLIED_DIST}, but the wheel could not be tested: {reason}")
    if REQUIRED:
        raise AssertionError(f"GB_REQUIRE_WHEEL_TESTS=1, but the wheel could not be tested: {reason}")
    raise unittest.SkipTest(reason)


def _tail(done):
    return (done.stderr or done.stdout or "")[-2000:]


def _export_tracked_tree(target):
    """Copies to `target` only the tracked files of the allowlist, with their current content."""
    git = shutil.which("git")
    if not git:
        _unavailable("git not found: without it there is no way to export only the tracked files")
    listed = subprocess.run(
        [git, "-C", str(ROOT), "ls-files", "-z", "--", *_sdist_allowlist(), *SDIST_EXTRAS],
        capture_output=True,
        check=False,
    )
    if listed.returncode != 0:
        _unavailable(f"git ls-files failed: {listed.stderr.decode('utf-8', 'replace')[-500:]}")
    for name in filter(None, listed.stdout.decode("utf-8").split("\0")):
        source = ROOT / name
        if not source.is_file():  # deleted in the working tree: left out, as in the commit
            continue
        dest = target / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, dest)


def _supplied_files(dist: Path) -> tuple[Path, Path]:
    """The sdist and the wheel of this version in `dist`, checked; any deviation is a failure."""
    if not dist.is_dir():
        raise AssertionError(f"GB_TEST_WHEEL_DIST is not a folder: {dist}")
    sdist, wheel = dist / f"getbrolls-{__version__}.tar.gz", dist / f"getbrolls-{__version__}-py3-none-any.whl"
    # `uv build` leaves a `.gitignore` in the output folder; apart from it, only the two files.
    found = sorted(path.name for path in dist.iterdir() if path.name != ".gitignore")
    if found != sorted((sdist.name, wheel.name)):
        raise AssertionError(f"GB_TEST_WHEEL_DIST must have only {sdist.name} and {wheel.name}; it has {found}")
    with zipfile.ZipFile(wheel) as archive:
        names = set(archive.namelist())
    expected = ["MANIFEST", *install_paths.REQUIRED_DATA]
    missing = [f"getbrolls/_data/{entry}" for entry in expected if f"getbrolls/_data/{entry}" not in names]
    if missing:
        raise AssertionError(f"GB_TEST_WHEEL_DIST: incomplete wheel, missing {missing}")
    return wheel, sdist


class WheelInstallTests(unittest.TestCase):
    tmp: Path
    dist: Path
    wheel: Path
    sdist: Path
    venv_python: Path
    venv_bin: Path
    data_dir: Path
    compiled_python: Path
    compiled_data: Path
    env: dict

    @classmethod
    def setUpClass(cls):
        uv = shutil.which("uv")
        if not uv:
            _unavailable(
                "uv not on PATH (the package job of CI installs it; there it is an error with GB_REQUIRE_WHEEL_TESTS=1)"
            )
        if SUPPLIED_DIST:
            # The files are checked before any temporary folder: the given one is never deleted.
            cls.dist = Path(SUPPLIED_DIST).resolve()
            cls.wheel, cls.sdist = _supplied_files(cls.dist)
        cls.tmp = Path(tempfile.mkdtemp(prefix="gb-wheel-"))
        try:
            if not SUPPLIED_DIST:
                cls._build(uv)
            cls._install(uv)
        except BaseException:
            shutil.rmtree(cls.tmp, ignore_errors=True)
            raise

    @classmethod
    def _build(cls, uv):
        source, cls.dist = cls.tmp / "src", cls.tmp / "dist"
        _export_tracked_tree(source)
        built = subprocess.run(
            [uv, "build", *BUILD_PINS, "-o", str(cls.dist), str(source)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=BUILD_TIMEOUT,
            check=False,
        )
        if built.returncode != 0:
            _unavailable(f"uv build failed (offline without hatchling?): {_tail(built)}")
        cls.wheel = next(cls.dist.glob("getbrolls-*.whl"))
        cls.sdist = next(cls.dist.glob("getbrolls-*.tar.gz"))

    @classmethod
    def _install(cls, uv):
        venv, compiled = cls.tmp / "venv", cls.tmp / "venv-compiled"
        # Two installations: the `uv pip install` one (does not compile) and one that compiles the .py of the wheel, as
        # plain `pip` does (`--compile-bytecode`): `__pycache__` appears next to the official bridge and the examples.
        for step in (
            [uv, "venv", "--quiet", str(venv), "--python", sys.executable],
            [uv, "pip", "install", "--quiet", "--python", str(cls._python_in(venv)), str(cls.wheel)],
            [uv, "venv", "--quiet", str(compiled), "--python", sys.executable],
            [
                uv,
                "pip",
                "install",
                "--quiet",
                "--compile-bytecode",
                "--python",
                str(cls._python_in(compiled)),
                str(cls.wheel),
            ],
        ):
            done = subprocess.run(
                step, capture_output=True, text=True, encoding="utf-8", timeout=BUILD_TIMEOUT, check=False
            )
            if done.returncode != 0:
                _unavailable(f"{' '.join(step[:3])} failed: {_tail(done)}")
        cls.venv_python = cls._python_in(venv)
        cls.venv_bin = cls.venv_python.parent
        located = subprocess.run(
            [str(cls.venv_python), "-P", "-c", LOCATE_PACKAGE],
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=True,
        )
        cls.data_dir = Path(located.stdout.strip()) / "_data"
        cls.compiled_python = cls._python_in(compiled)
        located = subprocess.run(
            [str(cls.compiled_python), "-P", "-c", LOCATE_PACKAGE],
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=True,
        )
        cls.compiled_data = Path(located.stdout.strip()) / "_data"
        (cls.tmp / "home").mkdir()
        (cls.tmp / "work").mkdir()
        cls.env = {key: value for key, value in os.environ.items() if key != "PYTHONPATH"}
        cls.env["GB_HOME"] = str(cls.tmp / "home")

    @staticmethod
    def _python_in(venv):
        return venv / ("Scripts/python.exe" if os.name == "nt" else "bin/python")

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    # -- helpers -----------------------------------------------------------------

    def run_argv(self, argv, env=None):
        return subprocess.run(
            [str(part) for part in argv],
            capture_output=True,
            text=True,
            encoding="utf-8",
            cwd=self.tmp / "work",
            env=env or self.env,
            timeout=RUN_TIMEOUT,
            check=False,
        )

    def gb(self, *args, env=None):
        return self.run_argv([self.venv_python, "-P", "-m", "getbrolls", *args], env=env)

    def gb_json(self, *args, expect=0, env=None):
        done = self.gb(*args, env=env)
        self.assertEqual(expect, done.returncode, _tail(done))
        self.assertNotIn("Traceback", done.stderr)
        return json.loads(done.stdout if expect == 0 else done.stderr)

    def project(self, name):
        path = self.tmp / "work" / name
        path.mkdir()
        return path

    def console_script(self):
        return self.venv_bin / ("getbrolls.exe" if os.name == "nt" else "getbrolls")

    # -- what the build produces ------------------------------------------------------

    def test_build_leaves_no_dist_in_the_repository(self):
        self.assertFalse((ROOT / "dist").exists())

    def test_wheel_ships_the_manifest_and_every_data_file(self):
        with zipfile.ZipFile(self.wheel) as archive:
            names = set(archive.namelist())
        self.assertIn("getbrolls/_data/MANIFEST", names)
        for entry in install_paths.REQUIRED_DATA:
            self.assertIn(f"getbrolls/_data/{entry}", names, entry)
        for name in names:
            self.assertFalse(name.startswith(("tests/", ".github/", "eval/", "getbrolls/tests/")), name)

    def test_wheel_metadata_carries_the_dedicated_description_and_the_project_urls(self):
        with zipfile.ZipFile(self.wheel) as archive:
            name = next(item for item in archive.namelist() if item.endswith(".dist-info/METADATA"))
            metadata = archive.read(name).decode("utf-8")
        header, _, body = metadata.partition("\n\n")
        self.assertEqual((ROOT / "packaging/PYPI.md").read_text(encoding="utf-8").strip(), body.strip())
        self.assertIn("Description-Content-Type: text/markdown", header)
        for label in ("Documentation", "Source", "Issues", "Security"):
            self.assertIn(f"Project-URL: {label}, https://github.com/engenheirodevideo/get-brolls", header)

    def test_sdist_has_only_the_allowlist(self):
        allowed = (*_sdist_allowlist(), *SDIST_EXTRAS)
        with tarfile.open(self.sdist) as archive:
            members = [member.name.split("/", 1)[1] for member in archive.getmembers() if member.isfile()]
        self.assertTrue(members)
        for name in members:
            self.assertTrue(any(name == item or name.startswith(f"{item}/") for item in allowed), name)
            self.assertNotIn(name.split("/", 1)[0], FORBIDDEN_IN_SDIST, name)

    # -- the installed CLI ------------------------------------------------------------

    def test_console_script_and_module_report_the_wheel(self):
        for argv in ([self.console_script(), "--version"], [self.venv_python, "-m", "getbrolls", "--version"]):
            done = self.run_argv(argv)
            self.assertEqual(0, done.returncode, _tail(done))
            self.assertTrue(done.stdout.startswith(f"getbrolls {__version__}"), done.stdout)
            self.assertIn("data: wheel", done.stdout)

    def test_the_hyphenated_command_is_the_same_program(self):
        script = self.venv_bin / ("get-brolls.exe" if os.name == "nt" else "get-brolls")
        done = self.run_argv([script, "--version"])
        self.assertEqual(0, done.returncode, _tail(done))
        self.assertTrue(done.stdout.startswith(f"getbrolls {__version__}"), done.stdout)

    def test_rules_init_rules_init_brief_review(self):
        project = self.project("flow")
        self.gb_json("rules", "--project", project)
        self.gb_json("init-rules", "--project", project)
        self.gb_json("init-brief", "--project", project)
        review = self.gb_json("review", "--project", project)
        self.assertEqual((ROOT / "docs/RULES.md").read_bytes(), (project / "RULES.md").read_bytes())
        self.assertEqual((ROOT / "docs/BRIEF.md").read_bytes(), (project / "BRIEF.md").read_bytes())
        self.assertIn("data:image/png;base64,", Path(review["review"]).read_text(encoding="utf-8"))

    def test_serve_background_and_stop(self):
        project = self.project("server")
        self.gb_json("review", "--project", project)
        started = self.gb_json("serve", "--background", "--project", project)
        try:
            url = next(url for url in started["urls"] if "127.0.0.1" in url)
            with urllib.request.urlopen(url, timeout=30) as response:
                self.assertEqual(200, response.status)
        finally:
            stopped = self.gb_json("serve", "--stop", "--project", project)
        self.assertTrue(stopped["stopped"])

    def test_plugins_check_exporter_example_from_the_installed_data(self):
        example = self.data_dir / "plugins" / "examples" / "exporter_example"
        self.assertTrue(example.is_dir())
        report = self.gb_json("plugins", "--action", "check", "--path", example)
        self.assertTrue(report["ok"])
        self.assertEqual("exporter_example", report["id"])

    def test_official_bridge_is_intact_after_a_compiling_install(self):
        probe = (
            "import pathlib, sys; from getbrolls.sdk import loader, official_pins; f = pathlib.Path(sys.argv[1]); "
            "print(loader.official_digest(f) == official_pins.PINS[f.name], "
            "loader.content_problem(f, loader.installer_bytecode(f)))"
        )
        self.assertTrue((self.compiled_data / "plugins" / "bridges" / "hyperframes" / "__pycache__").is_dir())
        for python, data in ((self.venv_python, self.data_dir), (self.compiled_python, self.compiled_data)):
            with self.subTest(python=python.parent.parent.name):
                done = self.run_argv([python, "-P", "-c", probe, data / "plugins" / "bridges" / "hyperframes"])
                self.assertEqual("True None", done.stdout.strip(), _tail(done))

    def test_environment_list_reports_the_bridge_enabled_on_both_installs(self):
        for python in (self.venv_python, self.compiled_python):
            with self.subTest(python=python.parent.parent.name):
                done = self.run_argv([python, "-P", "-m", "getbrolls", "environment", "--action", "list"])
                self.assertEqual(0, done.returncode, _tail(done))
                rows = json.loads(done.stdout)["environments"]
                self.assertEqual([("hyperframes", "enabled")], [(row["id"], row["status"]) for row in rows])

    def test_the_shipped_example_checks_after_a_compiling_install(self):
        example = self.compiled_data / "plugins" / "examples" / "exporter_example"
        self.assertTrue((example / "__pycache__").is_dir())
        done = self.run_argv(
            [self.compiled_python, "-P", "-m", "getbrolls", "plugins", "--action", "check", "--path", example]
        )
        self.assertEqual(0, done.returncode, _tail(done))
        self.assertTrue(json.loads(done.stdout)["ok"])

    def test_official_files_are_lf_in_the_wheel(self):
        with zipfile.ZipFile(self.wheel) as archive:
            names = [name for name in archive.namelist() if name.startswith("getbrolls/_data/plugins/bridges/")]
            self.assertTrue(names)
            for name in names:
                self.assertNotIn(b"\r\n", archive.read(name), name)

    def test_status_suggestion_runs_as_printed(self):
        project = self.project("suggestion")
        self.gb_json("init-rules", "--project", project)
        env = {**self.env, "PATH": f"{self.venv_bin}{os.pathsep}{self.env.get('PATH', '')}"}
        do = self.gb_json("status", "--project", project, env=env)["summary"]["do"]
        self.assertEqual("init-brief", do["step"])
        argv = split_command(do["command"])
        if argv[0] == "getbrolls":
            found = shutil.which("getbrolls", path=str(self.venv_bin))
            self.assertIsNotNone(found)
            # The terminal finds `getbrolls` through its own PATH; CreateProcess on Windows searches
            # the PATH of this process, not the `env` passed. Resolve it as the terminal would.
            argv[0] = str(found)
        else:
            self.assertEqual(Path(argv[0]), self.venv_python)
        done = self.run_argv(argv, env=env)
        self.assertEqual(0, done.returncode, _tail(done))
        self.assertTrue((project / "BRIEF.md").is_file())

    def test_doctor_and_setup_check_exit_codes_match_ready(self):
        for args in (("doctor",), ("setup", "--check")):
            done = self.gb(*args)
            self.assertNotIn("Traceback", done.stderr)
            payload = json.loads(done.stdout)
            self.assertEqual(0 if payload["ready"] else 4, done.returncode, args)
            self.assertEqual(payload["ready"], not payload["summary"]["missing"], args)
        doctor = json.loads(self.gb("doctor").stdout)
        self.assertEqual("wheel", doctor["install"]["origin"])
        self.assertEqual([], doctor["install"]["data_missing"])

    def test_release_wheel_finds_the_installed_runtime(self):
        """In the release job, the wheel itself finds the venv and the tools installed before the smoke test."""
        if not (SUPPLIED_DIST and REQUIRED):
            self.skipTest("only in the release job: needs GB_TEST_WHEEL_DIST and GB_REQUIRE_WHEEL_TESTS=1")
        runtime = Path(self.env["GB_RUNTIME_DIR"]).resolve()
        # Only these two local diagnostics use the real venv. The rest of the suite stays isolated.
        env = {key: value for key, value in self.env.items() if key not in {"GB_YTDLP_PATH", "GB_VENV_PATH"}}
        done = self.gb("doctor", env=env)
        self.assertNotIn("Traceback", done.stderr)
        # The message carries the code: without the runtime, the `doctor` of the wheel exits with 4.
        self.assertEqual(0, done.returncode, f"doctor exited with {done.returncode}: {_tail(done)}")
        doctor = json.loads(done.stdout)
        self.assertTrue(doctor["ready"], doctor["summary"])
        self.assertEqual("wheel", doctor["install"]["origin"])
        self.assertEqual("venv", doctor["social"]["source"])
        self.assertEqual("ok", doctor["venv"]["status"])
        for part, folder in (("venv", ".venv"), ("tools", ".tools")):
            info = doctor["install"]["runtime"][part]
            self.assertEqual("GB_RUNTIME_DIR", info["source"])
            self.assertTrue(info["managed"], info)
            self.assertEqual(runtime / folder, Path(info["path"]).resolve())
        check = self.gb_json("setup", "--check", env=env)
        self.assertTrue(check["ready"], check["summary"])

    def test_capabilities_json(self):
        manifest = self.gb_json("capabilities", "--json")
        self.assertEqual("getbrolls", manifest["prog"])
        self.assertEqual(__version__, manifest["version"])
        names = {command["name"] for command in manifest["commands"]}
        self.assertLessEqual({"doctor", "status", "capabilities"}, names)

    def test_instagram_pairs_module_help(self):
        done = self.run_argv([self.venv_python, "-P", "-m", "getbrolls.instagram_pairs", "--help"])
        self.assertEqual(0, done.returncode, _tail(done))
        self.assertIn("usage:", done.stdout)

    def test_usage_error_json_and_no_traceback(self):
        project = self.project("errors")
        typo = self.gb("serch", "--project", project)
        self.assertEqual(2, typo.returncode, _tail(typo))
        payload = json.loads(typo.stderr)
        self.assertEqual("USAGE_ERROR", payload["error_code"])
        self.assertEqual("search", payload["suggestion"])
        missing = self.gb_json("fetch", "--candidate", "nope", "--project", project, expect=1)
        self.assertEqual("INVALID_DATA", missing["error_code"])
        self.assertNotIn("traceback", missing)

    def test_env_file_from_gb_home_is_read(self):
        home = self.tmp / "home-env"
        home.mkdir()
        env = {**self.env, "GB_HOME": str(home)}
        (home / ".env").write_text("GB_GIF_WIDTH=321\n", encoding="utf-8")
        doctor = json.loads(self.gb("doctor", env=env).stdout)
        self.assertEqual("gb_home", doctor["install"]["env_file"]["source"])
        (home / ".env").write_text(f"GB_HOME={home}\n", encoding="utf-8")
        refused = self.gb_json("doctor", expect=2, env=env)
        self.assertEqual("USAGE_ERROR", refused["error_code"])

    def test_plugin_can_call_the_cli_through_api(self):
        plugin = self.tmp / "plugin"
        plugin.mkdir()
        (plugin / "getbrolls-plugin.json").write_text(json.dumps(PLUGIN_MANIFEST), encoding="utf-8")
        (plugin / "plugin.py").write_text(PLUGIN_CODE, encoding="utf-8")
        report = self.gb_json("plugins", "--action", "check", "--path", plugin)
        self.assertTrue(report["ok"])

    def test_missing_data_file_exits_4_with_a_reinstall_hint(self):
        # A single file removed from the installed `_data`; it comes back at the end for the other tests.
        template = self.data_dir / "docs" / "RULES.md"
        hidden = template.with_name("RULES.md.hidden")
        template.rename(hidden)
        try:
            refused = self.gb_json("rules", "--project", self.project("no-data"), expect=4)
            doctor = json.loads(self.gb("doctor").stdout)
        finally:
            hidden.rename(template)
        self.assertEqual("PREREQUISITE_MISSING", refused["error_code"])
        self.assertIn("docs/RULES.md", refused["error"])
        self.assertIn("reinstall", refused["error"])
        self.assertNotIn(str(self.data_dir), refused["error"])
        self.assertEqual(["docs/RULES.md"], doctor["install"]["data_missing"])
        self.assertFalse(doctor["ready"])


if __name__ == "__main__":
    unittest.main()
