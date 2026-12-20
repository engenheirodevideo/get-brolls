"""Python abaixo do 3.11: `gb.py` e os instaladores param com mensagem legível e código 4. Python 3.15 ou mais novo,
fora da faixa do pacote (`requires-python`): os instaladores param do mesmo jeito.

Não há um Python 3.10 garantido nesta máquina: o guarda do `gb.py` é testado pela função
dele (com uma versão de mentira) e por um `ast.parse` com a gramática mais antiga que o
`ast` aceita; o `install.sh`, com um `python3` de mentira no `PATH`.
"""

import ast
import contextlib
import importlib.util
import io
import os
import re
import subprocess
import sys
import tempfile
import tomllib
import unittest
from pathlib import Path
from unittest.mock import patch

import _isolation  # noqa: F401  (efeito de import: define GB_HOME)  # pylint: disable=unused-import
from _paths import ROOT

GB = ROOT / "scripts" / "gb.py"
MESSAGE = "getbrolls precisa de Python 3.11 ou mais novo; você tem 3.10."
NEWER_MESSAGE = "getbrolls roda com Python 3.11 a 3.14; você tem 3.15."


def _load_shim():
    spec = importlib.util.spec_from_file_location("gb_shim", GB)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class ShimGuardTests(unittest.TestCase):
    def test_old_python_gets_the_friendly_message(self):
        shim = _load_shim()
        self.assertEqual(MESSAGE, shim.python_too_old((3, 10, 14)))
        self.assertIsNone(shim.python_too_old((3, 11, 0)))
        self.assertIsNone(shim.python_too_old((3, 14, 0)))

    def test_old_python_exits_4_before_importing_the_package(self):
        shim = _load_shim()
        err = io.StringIO()
        with (
            patch.object(shim.sys, "version_info", (3, 10, 14, "final", 0)),
            patch.dict(shim.sys.modules, {"getbrolls.cli": None}),  # importar levantaria ImportError
            contextlib.redirect_stderr(err),
        ):
            self.assertEqual(4, shim.main())
        self.assertEqual(MESSAGE + "\n", err.getvalue())

    def test_shim_parses_with_an_old_grammar(self):
        """Nada de sintaxe nova antes do guarda: o Python antigo precisa chegar até ele."""
        ast.parse(GB.read_text(encoding="utf-8"), feature_version=(3, 6))


def _fake_python(version: tuple[int, int]) -> str:
    """Um `python3` de mentira: executa o `-c` do instalador num Python de verdade com `sys.version_info` trocado."""
    patch_version = f"import sys; sys.version_info = {version!r} + (0, 'final', 0); exec(sys.argv[1])"
    return f'#!/bin/sh\nexec "{sys.executable}" -c "{patch_version}" "$2"\n'


@unittest.skipIf(os.name == "nt", "install.sh é o instalador POSIX")
class InstallShGuardTests(unittest.TestCase):
    def check_with(self, version: tuple[int, int]) -> subprocess.CompletedProcess:
        with tempfile.TemporaryDirectory() as tmp:
            fake = Path(tmp) / "python3"
            fake.write_text(_fake_python(version), encoding="utf-8")
            fake.chmod(0o755)
            env = {"PATH": f"{tmp}:/usr/bin:/bin", "HOME": tmp}
            return subprocess.run(
                ["/bin/bash", str(ROOT / "scripts" / "install.sh"), "--check"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                env=env,
                timeout=60,
                check=False,
            )

    def test_install_sh_stops_with_the_friendly_message_and_exit_4(self):
        done = self.check_with((3, 10))
        self.assertEqual(4, done.returncode, done.stdout + done.stderr)
        self.assertIn(MESSAGE, done.stderr)

    def test_install_sh_check_refuses_a_python_newer_than_the_supported_range(self):
        for version in ((3, 15), (4, 0)):
            with self.subTest(version=version):
                done = self.check_with(version)
                self.assertEqual(4, done.returncode, done.stdout + done.stderr)
                self.assertIn("getbrolls roda com Python 3.11 a 3.14; você tem", done.stderr)
        self.assertIn(NEWER_MESSAGE, self.check_with((3, 15)).stderr)

    def test_install_sh_accepts_both_ends_of_the_supported_range(self):
        for version in ((3, 11), (3, 14)):
            with self.subTest(version=version):
                done = self.check_with(version)
                self.assertNotIn("getbrolls precisa", done.stderr)
                self.assertNotIn("getbrolls roda com", done.stderr)
                # Passou da guarda: segue para os executáveis (sem ffmpeg neste PATH, sai 1 com a lista), nunca 4.
                self.assertIn(done.returncode, (0, 1), done.stdout + done.stderr)
                self.assertRegex(done.stdout, r"MISSING: |Pré-requisitos do instalador encontrados")

    def test_install_ps1_has_the_same_guard(self):
        text = (ROOT / "scripts" / "install.ps1").read_text(encoding="utf-8")
        self.assertIn("getbrolls precisa de Python 3.11 ou mais novo; você tem", text)
        self.assertIn("exit 4", text)


class InstallerRangeTests(unittest.TestCase):
    """A faixa que os instaladores aceitam é a do `requires-python` do pacote."""

    def test_the_supported_range_matches_requires_python(self):
        requires = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["requires-python"]
        self.assertEqual(">=3.11,<3.15", requires)

    def test_install_ps1_guards_decide_like_the_supported_range(self):
        """Sem PowerShell: cada `python -c` da guarda roda de verdade e o `if` seguinte decide pelo operador dele."""
        lines = (ROOT / "scripts" / "install.ps1").read_text(encoding="utf-8-sig").splitlines()
        guards = []
        for index, line in enumerate(lines):
            check = re.fullmatch(r"\s*& python -c '(.+)' 2>\$null", line)
            if check is None or "sys.exit" not in check.group(1):
                continue
            condition = re.fullmatch(r"\s*if \(\$LASTEXITCODE -(ne|eq) 0\) \{", lines[index + 1])
            self.assertIsNotNone(condition, lines[index + 1])
            assert condition is not None
            block = "\n".join(lines[index + 2 : index + 7])
            self.assertIn("exit 4", block)
            guards.append((check.group(1).replace("''", "'"), condition.group(1), block))
        self.assertEqual(2, len(guards))

        def refusals(version: tuple[int, int]) -> list[str]:
            found = []
            for code, operator, block in guards:
                patched = f"import sys; sys.version_info = {version!r} + (0, 'final', 0); exec({code!r})"
                status = subprocess.run([sys.executable, "-c", patched], check=False, timeout=30).returncode
                if (status != 0) if operator == "ne" else (status == 0):
                    found.append(block[block.index("getbrolls ") : block.index(";", block.index("getbrolls ")) + 1])
            return found

        self.assertEqual(["getbrolls precisa de Python 3.11 ou mais novo;"], refusals((3, 10)))
        self.assertEqual([], refusals((3, 11)))
        self.assertEqual([], refusals((3, 14)))
        self.assertEqual(["getbrolls roda com Python 3.11 a 3.14;"], refusals((3, 15)))
        self.assertEqual(["getbrolls roda com Python 3.11 a 3.14;"], refusals((4, 0)))

    def test_install_ps1_refuses_a_python_newer_than_the_supported_range(self):
        text = (ROOT / "scripts" / "install.ps1").read_text(encoding="utf-8")
        self.assertIn("sys.version_info[:2] <= (3, 14)", text)
        self.assertIn("getbrolls roda com Python 3.11 a 3.14; você tem $PythonVersion.", text)
        newer = text.index("sys.version_info[:2] <= (3, 14)")
        self.assertIn("exit 4", text[newer : newer + 600])
        self.assertLess(newer, text.index("$Missing = $false"))


if __name__ == "__main__":
    unittest.main()
