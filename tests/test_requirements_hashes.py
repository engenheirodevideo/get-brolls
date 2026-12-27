"""The pip of the venv and the runtime set with hashes: the pip pin and the real `setup`, without network.

`tests/test_setup_hashes.py` checks the form of `requirements.txt`; here are the form of `requirements-bootstrap.txt`
(the pip of the venv) and the real `setup` refusing, on a local index, the file whose sha256 does not match.
"""

import base64
import contextlib
import hashlib
import io
import os
import re
import shutil
import tempfile
import unittest
import zipfile
from pathlib import Path
from typing import ClassVar
from unittest.mock import patch

import _isolation  # noqa: F401  (import side effect: defines GB_HOME)  # pylint: disable=unused-import
from _paths import ROOT

from getbrolls import _paths, bootstrap

LINE = re.compile(r"([A-Za-z0-9_.\-]+)==([A-Za-z0-9_.!+]+)(?: ; ([^\s].*?))?\s+((?:--hash=sha256:[0-9a-f]{64}\s*)+)")


def entries(name):
    """`{name: (version, marker, [hashes])}`; a line outside the format pinned with hashes fails the test."""
    text = (ROOT / name).read_text(encoding="utf-8").replace("\r\n", "\n")
    lines = [line for line in text.replace("\\\n", " ").splitlines() if line.strip()]
    found: dict[str, tuple[str, str, list[str]]] = {}
    for line in (line for line in lines if not line.lstrip().startswith("#")):
        match = LINE.fullmatch(line.strip())
        assert match, f"{name}: line outside the format pinned with hashes: {line[:80]}"
        hashes = re.findall(r"[0-9a-f]{64}", match.group(4))
        found[match.group(1).lower()] = (match.group(2), match.group(3) or "", hashes)
    return found


class BootstrapPinTests(unittest.TestCase):
    def test_the_bootstrap_pins_one_exact_pip_with_the_hashes_of_its_two_files(self):
        # Only the shape: the CI test jobs install this file with `--require-hashes`, which checks the real sha256. A
        # copy of the version and of the hashes here would check nothing more and would break each update of pip.
        pinned = entries("requirements-bootstrap.txt")
        self.assertEqual(["pip"], list(pinned))
        version, marker, hashes = pinned["pip"]
        self.assertRegex(version, r"\A\d+(\.\d+){1,2}\Z")
        self.assertEqual("", marker)
        self.assertEqual((2, 2), (len(hashes), len(set(hashes))), hashes)


class UpdateRecipeTests(unittest.TestCase):
    def test_the_requirements_files_name_the_document_that_has_the_recipe(self):
        for name in ("requirements.in", "requirements.txt"):
            lines = (ROOT / name).read_text(encoding="utf-8").splitlines()
            comments = " ".join(line.lstrip("# ") for line in lines if line.startswith("#"))
            with self.subTest(file=name):
                documents = re.findall(r"regenerate (?:from the repository root )?as (\S+\.md) says", comments)
                self.assertEqual(1, len(documents), documents)
                recipe = (ROOT / documents[0]).read_text(encoding="utf-8")
                self.assertIn("uv pip compile --universal --generate-hashes", recipe, documents[0])


def build_wheel(folder, project, modules, script=None):
    """Minimal pure wheel `<project>-1.0-py3-none-any.whl` with one `__init__.py` per module and, if asked, the
    `yt-dlp` executable (a console script that pip generates) answering `script`; return the sha256 of the file."""
    dist = f"{project}-1.0.dist-info"
    files = {f"{module}/__init__.py": b"" for module in modules}
    if script is not None:
        files[f"{project}_cli.py"] = f"def main():\n    print({script!r})\n".encode()
        files[f"{dist}/entry_points.txt"] = f"[console_scripts]\nyt-dlp = {project}_cli:main\n".encode()
    files[f"{dist}/METADATA"] = f"Metadata-Version: 2.1\nName: {project}\nVersion: 1.0\n".encode()
    files[f"{dist}/WHEEL"] = b"Wheel-Version: 1.0\nGenerator: test\nRoot-Is-Purelib: true\nTag: py3-none-any\n"
    record = []
    for path, data in files.items():
        digest = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b"=").decode()
        record.append(f"{path},sha256={digest},{len(data)}")
    record.append(f"{dist}/RECORD,,")
    files[f"{dist}/RECORD"] = ("\n".join(record) + "\n").encode()
    wheel = Path(folder) / f"{project}-1.0-py3-none-any.whl"
    with zipfile.ZipFile(wheel, "w") as archive:
        for path, data in files.items():
            archive.writestr(path, data)
    return hashlib.sha256(wheel.read_bytes()).hexdigest()


@unittest.skipIf(
    os.name == "nt", "the executable of a pure wheel needs its shebang rewritten; the Windows CI installs for real"
)
class SetupHashEnforcementTests(unittest.TestCase):
    """Real `setup` (real venv, pip and probes), without network: a local index in place of PyPI."""

    WRONG = "0" * 64
    # With no reachable index: pip searches at the address that does not answer.
    UNREACHABLE: ClassVar[dict] = {
        "PIP_NO_INDEX": None,
        "PIP_FIND_LINKS": None,
        "PIP_INDEX_URL": "http://127.0.0.1:9/simple",
        # One retry: its warning ("Retrying ... NewConnectionError") is what says network in the pip output.
        "PIP_RETRIES": "1",
        "PIP_TIMEOUT": "3",
    }

    def setup_venv(self, bootstrap_hash=None, runtime_hash=None, runtime_line=None, **pip_env):
        """Run `ensure_venv` with the two requirements files of a fake package; return (entry, venv)."""
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        wheels = tmp / "wheels"
        wheels.mkdir()
        bootstrap_sha = build_wheel(wheels, "gbbootstrap", ["gbbootstrap"])
        runtime_sha = build_wheel(wheels, "gbruntime", ["yt_dlp", "yt_dlp_ejs"], script="2026.1.1")
        data = tmp / "site" / "getbrolls" / "_data"
        data.mkdir(parents=True)
        (data / "MANIFEST").write_text("", encoding="utf-8")
        (data / "requirements-bootstrap.txt").write_text(
            f"gbbootstrap==1.0 --hash=sha256:{bootstrap_hash or bootstrap_sha}\n", encoding="utf-8"
        )
        (data / "requirements.txt").write_text(
            runtime_line or f"gbruntime==1.0 --hash=sha256:{runtime_hash or runtime_sha}\n", encoding="utf-8"
        )
        env = {key: value for key, value in os.environ.items() if not key.startswith(("PIP_", "GB_"))}
        env.update(
            GB_HOME=str(tmp / "home"),
            PIP_NO_INDEX="1",
            PIP_FIND_LINKS=str(wheels),
            PIP_CONFIG_FILE=os.devnull,
            PIP_DISABLE_PIP_VERSION_CHECK="1",
        )
        # `None` removes the variable: pip then searches the index in `PIP_INDEX_URL`.
        env.update({key: value for key, value in pip_env.items() if value is not None})
        for key in [key for key, value in pip_env.items() if value is None]:
            env.pop(key, None)
        with (
            patch.object(_paths, "install", return_value=_paths.detect(data.parent)),
            patch.dict(os.environ, env, clear=True),
            patch.dict(_paths._PROFILE_ENV, {}, clear=True),  # pylint: disable=protected-access
            contextlib.redirect_stderr(io.StringIO()),
        ):
            entry, _upgrade = bootstrap.ensure_venv()
        return entry, Path(entry["path"])

    def installed(self, venv):
        return sorted(path.name.split("-")[0] for path in venv.glob("lib/python*/site-packages/gb*.dist-info"))

    def test_matching_hashes_install_both_files(self):
        entry, venv = self.setup_venv()
        self.assertEqual("installed", entry["status"], entry)
        self.assertEqual("2026.1.1", entry["version"])
        self.assertEqual(["gbbootstrap", "gbruntime"], self.installed(venv))

    def test_a_wrong_bootstrap_hash_stops_before_the_requirements(self):
        entry, venv = self.setup_venv(bootstrap_hash=self.WRONG)
        self.assertEqual("failed", entry["status"], entry)
        self.assertEqual(bootstrap.PIP_HASH_FAILED.format(file="requirements-bootstrap.txt"), entry["error"])
        self.assertIn("DO NOT MATCH THE HASHES", "\n".join(entry["output_tail"]))
        # The venv that failed does not stay: nothing in it is ever used.
        self.assertFalse(venv.exists())

    def test_a_wrong_requirements_hash_fails_the_venv(self):
        entry, venv = self.setup_venv(runtime_hash=self.WRONG)
        self.assertEqual("failed", entry["status"], entry)
        self.assertEqual(bootstrap.PIP_HASH_FAILED.format(file="requirements.txt"), entry["error"])
        self.assertFalse(venv.exists())

    def test_a_requirement_without_a_hash_is_refused(self):
        # With no `--hash` in the file, pip does not turn on hash mode by itself: only the option of `setup` refuses.
        entry, _venv = self.setup_venv(runtime_line="gbruntime==1.0\n")
        self.assertEqual("failed", entry["status"], entry)
        self.assertIn("Hashes are required in --require-hashes mode", "\n".join(entry["output_tail"]))
        self.assertEqual(bootstrap.PIP_HASH_FAILED.format(file="requirements.txt"), entry["error"])

    def test_an_unreachable_index_at_the_bootstrap_says_network(self):
        entry, _venv = self.setup_venv(**self.UNREACHABLE)
        self.assertEqual("failed", entry["status"], entry)
        self.assertEqual(bootstrap.PIP_NETWORK_FAILED, entry["error"], entry["output_tail"])

    def test_no_distribution_without_network_errors_is_not_called_network(self):
        entry, _venv = self.setup_venv(runtime_line=f"gbabsent==1.0 --hash=sha256:{'1' * 64}\n")
        self.assertEqual("failed", entry["status"], entry)
        self.assertNotEqual(bootstrap.PIP_NETWORK_FAILED, entry["error"])
        self.assertNotEqual(bootstrap.PIP_HASH_FAILED.format(file="requirements.txt"), entry["error"])


if __name__ == "__main__":
    unittest.main()
