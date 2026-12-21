"""O wheel de verdade: monta, instala num venv limpo e usa a CLI fora do repositório.

O build sai de uma cópia temporária só com os arquivos que o git rastreia (conteúdo da
árvore de trabalho), nunca da raiz: nada não rastreado entra no sdist e nenhum `dist/`
aparece no repositório. Sem `uv`, sem `git` ou sem rede para baixar o hatchling, o
módulo é pulado com o motivo — a não ser com `GB_REQUIRE_WHEEL_TESTS=1` (job `package`
do CI), em que a falta vira falha.

Com `GB_TEST_WHEEL_DIST=<pasta>` nada é montado: a pasta precisa ter exatamente o sdist e o
wheel desta versão, o wheel com todos os dados obrigatórios, e são esses arquivos que se
instalam e testam (o workflow de release atesta e publica os mesmos). Qualquer falta vira
falha, nunca pulo nem build no lugar. Junto com `GB_REQUIRE_WHEEL_TESTS=1`, a pasta recebida
ativa a conferência do runtime real de `GB_RUNTIME_DIR` no job de release.

Tudo roda com `GB_HOME` próprio, sem `PYTHONPATH` e com a pasta atual fora do repositório.
"""

import io
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import tomllib
import unittest
import urllib.request
import warnings
import zipfile
from pathlib import Path
from typing import NoReturn
from unittest import mock

# A pasta pessoal da skill vai para um temporário: nenhum teste toca ~/.getbrolls.
import _isolation  # noqa: F401  (efeito de import: define GB_HOME)  # pylint: disable=unused-import
from _paths import ROOT, split_command

from getbrolls import __version__
from getbrolls import _paths as install_paths

REQUIRED = os.environ.get("GB_REQUIRE_WHEEL_TESTS") == "1"
SUPPLIED_DIST = os.environ.get("GB_TEST_WHEEL_DIST")
BUILD_TIMEOUT = 600
RUN_TIMEOUT = 120
# O que o sdist pode trazer além da allowlist do pyproject: metadados que o hatchling gera.
LOCATE_PACKAGE = "import getbrolls, pathlib; print(pathlib.Path(getbrolls.__file__).parent)"
SDIST_EXTRAS = ("pyproject.toml", "PKG-INFO", ".gitignore")
FORBIDDEN_IN_SDIST = ("CLAUDE.md", "AGENTS.md", "GEMINI.md", "eval", "tests", ".github")
# Nomes que nunca entram num arquivo publicado, mesmo que alguém os rastreie por engano.
SENSITIVE_NAME = re.compile(
    r"(^|/)(\.env(\..*)?|\.netrc|\.npmrc|\.pypirc|\.DS_Store|__pycache__|cookies\.txt"
    r"|id_(rsa|dsa|ecdsa|ed25519)(\.pub)?)(/|$)"
    r"|\.(pem|key|p12|pfx|crt|cer|keystore|jks|sqlite3?|db|pyc|log|mp4|mov|zip)$",
    re.IGNORECASE,
)

PLUGIN_MANIFEST = {
    "id": "chama_cli",
    "name": "Chama a CLI",
    "description": "Teste do wheel: o register() chama esta mesma instalação pela api.",
    "version": "0.1.0",
    "sdk_api": 1,
    "requires_getbrolls": ">=2.6,<2.7",
    "entry": "plugin.py",
    "contributes": {"commands": ["versao"]},
    "permissions": {"network": [], "env": [], "paths": []},
}
PLUGIN_CODE = """import subprocess

from getbrolls.sdk import PluginError


def versao(args, ctx):
    return {"ok": True}


def register(api):
    done = subprocess.run([*api.cli_argv(), "--version"], capture_output=True, text=True, check=False)
    if done.returncode != 0 or "dados: wheel" not in done.stdout:
        raise PluginError(f"api.cli_argv() não rodou o wheel: {done.returncode} {done.stdout!r}")
    api.command("versao", versao, "Confere a CLI desta instalação")
"""


BUILD_CONSTRAINTS = ROOT / "packaging" / "build-constraints.txt"


def uv_build_command(uv: str, out: Path, source: Path) -> list[str]:
    """O `uv build` dos testes, com as mesmas restrições do build isolado que os workflows usam."""
    return [uv, "build", "--build-constraints", str(BUILD_CONSTRAINTS), "-o", str(out), str(source)]


def _sdist_allowlist():
    config = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    return tuple(config["tool"]["hatch"]["build"]["targets"]["sdist"]["only-include"])


def _unavailable(reason) -> NoReturn:
    """Pula o módulo inteiro, ou falha quando o CI exige os testes do wheel ou entregou os arquivos."""
    if SUPPLIED_DIST:
        raise AssertionError(f"GB_TEST_WHEEL_DIST={SUPPLIED_DIST}, mas o wheel não pôde ser testado: {reason}")
    if REQUIRED:
        raise AssertionError(f"GB_REQUIRE_WHEEL_TESTS=1, mas o wheel não pôde ser testado: {reason}")
    raise unittest.SkipTest(reason)


def _tail(done):
    return (done.stderr or done.stdout or "")[-2000:]


def _tracked_files(*paths: str, root: Path = ROOT) -> list[str]:
    """Os arquivos que o git rastreia em `paths` e que existem na árvore de trabalho (os apagados ficam de fora).

    Falha com um link simbólico rastreado (modo 120000 no índice): o export copiaria o destino dele e o inventário
    aprovaria um arquivo que o repositório não tem.
    """
    git = shutil.which("git")
    if not git:
        _unavailable("git ausente: sem ele não há como listar só os arquivos rastreados")
    listed = subprocess.run(
        [git, "-C", str(root), "ls-files", "-z", "--stage", "--", *paths], capture_output=True, check=False
    )
    if listed.returncode != 0:
        _unavailable(f"git ls-files falhou: {listed.stderr.decode('utf-8', 'replace')[-500:]}")
    entries = [entry.split("\t", 1) for entry in filter(None, listed.stdout.decode("utf-8").split("\0"))]
    links = [name for info, name in entries if info.split(" ", 1)[0] == "120000"]
    if links:
        raise AssertionError(f"links simbólicos rastreados no que vai para o pacote: {links}")
    return [name for _info, name in entries if (root / name).is_file()]


def _expected_sdist() -> set[str]:
    """O inventário do sdist, arquivo por arquivo: os rastreados da allowlist (os extras gerados ficam à parte)."""
    return set(_tracked_files(*_sdist_allowlist()))


def _expected_wheel(version: str) -> set[str]:
    """O inventário do wheel, arquivo por arquivo: as fontes mapeadas, os arquivos forçados e o dist-info."""
    config = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    wheel = config["tool"]["hatch"]["build"]["targets"]["wheel"]
    sources: dict[str, str] = wheel["sources"]
    expected = set(wheel["force-include"].values())
    for name in _tracked_files(*wheel["only-include"]):
        source = next(item for item in sources if name.startswith(f"{item}/"))
        expected.add(sources[source] + name[len(source) :])
    info = f"getbrolls-{version}.dist-info"
    expected |= {f"{info}/{name}" for name in ("METADATA", "RECORD", "WHEEL", "entry_points.txt")}
    expected |= {f"{info}/licenses/{name}" for name in config["project"]["license-files"]}
    return expected


def _repeated(names: list[str]) -> list[str]:
    seen: set[str] = set()
    return sorted({name for name in names if name in seen or seen.add(name)})


def _unsafe_path(name: str) -> bool:
    """Caminho que não é relativo e limpo: absoluto, com unidade, barra invertida ou parte vazia, `.` ou `..`."""
    if name.startswith("/") or "\\" in name or re.match(r"^[A-Za-z]:", name):
        return True
    return any(part in ("", ".", "..") for part in name.split("/"))


def _empty_folders(folders: list[str], files: list[str]) -> list[str]:
    """As pastas sem nenhum arquivo listado abaixo delas: não chegariam ao inventário, que compara só arquivos."""
    return [folder for folder in folders if not any(name.startswith(folder.rstrip("/") + "/") for name in files)]


def _wheel_members(wheel: Path) -> set[str]:
    """Os arquivos do wheel. Todo membro é conferido antes de qualquer filtro: falha com nome repetido (o instalador
    fica com um só), caminho inseguro (no nome gravado no arquivo), tipo que não seja arquivo comum ou pasta (link,
    FIFO, dispositivo, socket) e pasta que traga dados."""
    with zipfile.ZipFile(wheel) as archive:
        infos = archive.infolist()
    repeated = _repeated([info.filename for info in infos])
    if repeated:
        raise AssertionError(f"{wheel.name}: membros repetidos {repeated}")
    for info in infos:
        folder = info.filename.endswith("/")
        # `orig_filename` é o nome gravado no arquivo: onde `os.sep` é a barra invertida, o zipfile a troca por `/`
        # em `filename` ao ler, e só o nome gravado mostra a barra invertida.
        stored = info.orig_filename
        if _unsafe_path(stored.removesuffix("/")):
            raise AssertionError(f"{wheel.name}: caminho inseguro: {stored}")
        kind = stat.S_IFMT(info.external_attr >> 16)
        if stat.S_ISLNK(info.external_attr >> 16):
            raise AssertionError(f"{wheel.name}: links simbólicos {[info.filename]}")
        if kind not in (0, stat.S_IFDIR if folder else stat.S_IFREG):
            raise AssertionError(f"{wheel.name}: membro de tipo {oct(kind)} não aceito: {info.filename}")
        if folder and (info.file_size or info.compress_size):
            raise AssertionError(f"{wheel.name}: pasta com dados: {info.filename}")
    files = [info.filename for info in infos if not info.is_dir()]
    empty = _empty_folders([info.filename for info in infos if info.is_dir()], files)
    if empty:
        raise AssertionError(f"{wheel.name}: pastas sem arquivo listado {empty}")
    return set(files)


def _sdist_members(sdist: Path, version: str) -> set[str]:
    """Os arquivos do sdist, relativos à raiz `getbrolls-<versão>/`. Todo membro é conferido antes de qualquer
    filtro: falha com nome repetido, caminho inseguro, membro fora da raiz ou tipo que não seja arquivo comum ou
    pasta (link, dispositivo, FIFO)."""
    root = f"getbrolls-{version}"
    with tarfile.open(sdist) as archive:
        members = archive.getmembers()
    repeated = _repeated([member.name for member in members])
    if repeated:
        raise AssertionError(f"{sdist.name}: membros repetidos {repeated}")
    unsafe = [member.name for member in members if _unsafe_path(member.name)]
    if unsafe:
        raise AssertionError(f"{sdist.name}: caminhos inseguros {unsafe}")
    outside = [member.name for member in members if member.name != root and not member.name.startswith(f"{root}/")]
    if outside:
        raise AssertionError(f"{sdist.name}: membros fora de {root}/: {outside}")
    odd = [member.name for member in members if not (member.isfile() or member.isdir())]
    if odd:
        raise AssertionError(f"{sdist.name}: membros que não são arquivo nem pasta: {odd}")
    loaded = [member.name for member in members if member.isdir() and member.size]
    if loaded:
        raise AssertionError(f"{sdist.name}: pastas com dados: {loaded}")
    files = [member.name for member in members if member.isfile()]
    empty = _empty_folders([member.name for member in members if member.isdir()], files)
    if empty:
        raise AssertionError(f"{sdist.name}: pastas sem arquivo listado {empty}")
    return {name[len(root) + 1 :] for name in files}


def _export_tracked_tree(target):
    """Copia para `target` só os arquivos rastreados da allowlist, com o conteúdo atual."""
    for name in _tracked_files(*_sdist_allowlist(), *SDIST_EXTRAS):
        source = ROOT / name
        dest = target / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, dest)


def _supplied_files(dist: Path) -> tuple[Path, Path]:
    """O sdist e o wheel desta versão em `dist`, conferidos; qualquer desvio é falha."""
    if not dist.is_dir():
        raise AssertionError(f"GB_TEST_WHEEL_DIST não é uma pasta: {dist}")
    sdist, wheel = dist / f"getbrolls-{__version__}.tar.gz", dist / f"getbrolls-{__version__}-py3-none-any.whl"
    # O `uv build` deixa um `.gitignore` na pasta de saída; fora ele, só os dois arquivos.
    found = sorted(path.name for path in dist.iterdir() if path.name != ".gitignore")
    if found != sorted((sdist.name, wheel.name)):
        raise AssertionError(f"GB_TEST_WHEEL_DIST deve ter só {sdist.name} e {wheel.name}; tem {found}")
    with zipfile.ZipFile(wheel) as archive:
        names = set(archive.namelist())
    expected = ["MANIFEST", *install_paths.REQUIRED_DATA]
    missing = [f"getbrolls/_data/{entry}" for entry in expected if f"getbrolls/_data/{entry}" not in names]
    if missing:
        raise AssertionError(f"GB_TEST_WHEEL_DIST: wheel incompleto, faltam {missing}")
    return wheel, sdist


class ArchiveReaderTests(unittest.TestCase):
    """A leitura dos arquivos publicados recusa o que um conjunto de nomes esconderia (arquivos sintéticos)."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="gb-archive-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def zip_with(self, entries: list[tuple[str, bytes, int]]) -> Path:
        path = self.tmp / "x.whl"
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", UserWarning)  # o zipfile avisa do nome repetido, que é o caso testado
            with zipfile.ZipFile(path, "w") as archive:
                for name, data, mode in entries:
                    # O nome entra depois de criar o `ZipInfo`: onde `os.sep` é a barra invertida, o construtor a
                    # trocaria por `/`, e o arquivo gravado não teria o nome do caso testado.
                    info = zipfile.ZipInfo()
                    info.filename = name
                    info.external_attr = mode << 16
                    archive.writestr(info, data)
        return path

    def tar_with(self, entries: list[tuple[str, bytes, bytes]]) -> Path:
        path = self.tmp / "x.tar.gz"
        with tarfile.open(path, "w:gz") as archive:
            for name, data, kind in entries:
                info = tarfile.TarInfo(name)
                info.type = kind
                if kind == tarfile.SYMTYPE:
                    info.linkname = "../outside"
                else:
                    info.size = len(data)
                carries = kind == tarfile.REGTYPE or (kind == tarfile.DIRTYPE and data)
                archive.addfile(info, io.BytesIO(data) if carries else None)
        return path

    def test_a_wheel_member_listed_twice_is_rejected(self):
        wheel = self.zip_with([("getbrolls/a.py", b"1", 0o100644), ("getbrolls/a.py", b"2", 0o100644)])
        with self.assertRaisesRegex(AssertionError, "getbrolls/a.py"):
            _wheel_members(wheel)

    def test_a_wheel_symlink_is_rejected(self):
        wheel = self.zip_with([("getbrolls/a.py", b"x", 0o120777)])
        with self.assertRaisesRegex(AssertionError, "getbrolls/a.py"):
            _wheel_members(wheel)

    def test_a_clean_wheel_lists_its_files(self):
        wheel = self.zip_with([("getbrolls/", b"", 0o040755), ("getbrolls/a.py", b"x", 0o100644)])
        self.assertEqual({"getbrolls/a.py"}, _wheel_members(wheel))

    def test_an_sdist_member_outside_the_versioned_root_is_rejected(self):
        for name in ("other-1.0/a.py", "getbrolls-1.0x/a.py", "a.py"):
            sdist = self.tar_with([("getbrolls-1.0/PKG-INFO", b"x", tarfile.REGTYPE), (name, b"x", tarfile.REGTYPE)])
            with self.subTest(name=name), self.assertRaisesRegex(AssertionError, re.escape(name)):
                _sdist_members(sdist, "1.0")

    def test_an_sdist_symlink_or_device_is_rejected(self):
        for kind in (tarfile.SYMTYPE, tarfile.CHRTYPE, tarfile.FIFOTYPE):
            sdist = self.tar_with([("getbrolls-1.0/link", b"", kind)])
            with self.subTest(kind=kind), self.assertRaisesRegex(AssertionError, "getbrolls-1.0/link"):
                _sdist_members(sdist, "1.0")

    def test_a_wheel_member_of_an_unsupported_type_is_rejected(self):
        for mode in (0o010644, 0o020644, 0o060644, 0o140755):  # FIFO, dispositivo de caractere e de bloco, socket
            wheel = self.zip_with([("getbrolls/a.py", b"x", 0o100644), ("getbrolls/odd", b"", mode)])
            with self.subTest(mode=oct(mode)), self.assertRaisesRegex(AssertionError, "getbrolls/odd"):
                _wheel_members(wheel)

    def test_a_wheel_folder_entry_carrying_data_is_rejected(self):
        wheel = self.zip_with([("getbrolls/", b"hidden", 0o040755), ("getbrolls/a.py", b"x", 0o100644)])
        with self.assertRaisesRegex(AssertionError, "getbrolls/"):
            _wheel_members(wheel)

    def test_a_wheel_member_with_an_unsafe_path_is_rejected(self):
        for name in (
            "/etc/x",
            "getbrolls/../x",
            "../x",
            "getbrolls/./a.py",
            "getbrolls//a.py",
            "C:/x",
            "getbrolls\\a.py",
        ):
            wheel = self.zip_with([(name, b"x", 0o100644)])
            with self.subTest(name=name), self.assertRaisesRegex(AssertionError, re.escape(name)):
                _wheel_members(wheel)

    def test_a_backslash_member_name_is_rejected_where_zipfile_rewrites_the_separator(self):
        # Onde `os.sep` é a barra invertida, o zipfile troca a barra invertida do nome por `/` ao criar o `ZipInfo` e
        # ao ler o arquivo: o nome gravado continua com a barra invertida e só aparece em `orig_filename`.
        with mock.patch("os.sep", "\\"):
            wheel = self.zip_with([("getbrolls\\a.py", b"x", 0o100644)])
            self.assertIn(b"getbrolls\\a.py", wheel.read_bytes())
            with self.assertRaisesRegex(AssertionError, re.escape("getbrolls\\a.py")):
                _wheel_members(wheel)

    def test_an_sdist_member_with_a_parent_component_is_rejected_even_as_a_folder(self):
        for name, kind in (("getbrolls-1.0/..", tarfile.DIRTYPE), ("getbrolls-1.0/a/../../x", tarfile.REGTYPE)):
            sdist = self.tar_with([("getbrolls-1.0/PKG-INFO", b"x", tarfile.REGTYPE), (name, b"", kind)])
            with self.subTest(name=name), self.assertRaisesRegex(AssertionError, re.escape(name)):
                _sdist_members(sdist, "1.0")

    def test_an_sdist_member_with_an_absolute_or_empty_component_is_rejected(self):
        for name in ("getbrolls-1.0//a.py", "getbrolls-1.0/./a.py"):
            sdist = self.tar_with([(name, b"x", tarfile.REGTYPE)])
            with self.subTest(name=name), self.assertRaisesRegex(AssertionError, re.escape(name)):
                _sdist_members(sdist, "1.0")

    def test_an_sdist_folder_carrying_data_is_rejected(self):
        sdist = self.tar_with(
            [
                ("getbrolls-1.0/PKG-INFO", b"x", tarfile.REGTYPE),
                ("getbrolls-1.0/sub/a.py", b"x", tarfile.REGTYPE),
                ("getbrolls-1.0/sub", b"abc", tarfile.DIRTYPE),
            ]
        )
        with self.assertRaisesRegex(AssertionError, "getbrolls-1.0/sub"):
            _sdist_members(sdist, "1.0")

    def test_an_sdist_folder_without_any_listed_file_is_rejected(self):
        # Uma pasta vazia não chega ao inventário de arquivos: é conferida antes de as pastas saírem da lista.
        sdist = self.tar_with(
            [
                ("getbrolls-1.0/PKG-INFO", b"x", tarfile.REGTYPE),
                ("getbrolls-1.0/tests/unexpected", b"", tarfile.DIRTYPE),
            ]
        )
        with self.assertRaisesRegex(AssertionError, "getbrolls-1.0/tests/unexpected"):
            _sdist_members(sdist, "1.0")

    def test_a_wheel_folder_without_any_listed_file_is_rejected(self):
        wheel = self.zip_with([("getbrolls/a.py", b"x", 0o100644), ("tests/", b"", 0o040755)])
        with self.assertRaisesRegex(AssertionError, "tests/"):
            _wheel_members(wheel)

    def test_an_sdist_member_listed_twice_is_rejected(self):
        sdist = self.tar_with(
            [("getbrolls-1.0/a.py", b"1", tarfile.REGTYPE), ("getbrolls-1.0/a.py", b"2", tarfile.REGTYPE)]
        )
        with self.assertRaisesRegex(AssertionError, "getbrolls-1.0/a.py"):
            _sdist_members(sdist, "1.0")

    def test_a_clean_sdist_lists_its_files_under_the_root(self):
        sdist = self.tar_with(
            [
                ("getbrolls-1.0", b"", tarfile.DIRTYPE),
                ("getbrolls-1.0/assets", b"", tarfile.DIRTYPE),
                ("getbrolls-1.0/assets/a.json", b"x", tarfile.REGTYPE),
            ]
        )
        self.assertEqual({"assets/a.json"}, _sdist_members(sdist, "1.0"))

    def test_every_known_sensitive_name_is_caught_and_ordinary_names_are_not(self):
        sensitive = [
            "getbrolls/_data/.env",
            "getbrolls-1.0/.env.local",
            "assets/server.pem",
            "assets/private.KEY",
            "a/cert.p12",
            "a/cert.pfx",
            "a/id_rsa",
            "a/id_ed25519.pub",
            "a/.netrc",
            "a/.npmrc",
            "a/.pypirc",
            "a/.DS_Store",
            "getbrolls/__pycache__/x.cpython-313.pyc",
            "a/cookies.txt",
            "a/state.sqlite3",
            "a/state.db",
            "a/run.log",
            "a/clip.mp4",
            "a/clip.mov",
            "a/bundle.zip",
        ]
        # `.env.example` também fica de fora: o build já exclui `**/.env.*`, e nenhum arquivo publicado traz um.
        self.assertTrue(SENSITIVE_NAME.search("a/.env.example"))
        ordinary = [
            "getbrolls/cli.py",
            "getbrolls/_data/assets/logo.svg",
            "a/keys.md",
            "a/dbx.json",
            "a/environment.py",
        ]
        self.assertEqual([], [name for name in sensitive if not SENSITIVE_NAME.search(name)])
        self.assertEqual([], [name for name in ordinary if SENSITIVE_NAME.search(name)])


@unittest.skipUnless(shutil.which("git"), "git ausente")
class TrackedFilesTests(unittest.TestCase):
    """O inventário esperado vem do índice do git: um link simbólico rastreado é recusado, não seguido."""

    def setUp(self):
        self.repo = Path(tempfile.mkdtemp(prefix="gb-tracked-"))
        self.addCleanup(shutil.rmtree, self.repo, True)
        self.git("init", "-q")
        (self.repo / "assets").mkdir()
        (self.repo / "assets" / "a.json").write_text("{}\n", encoding="utf-8")
        self.git("add", "assets/a.json")

    def git(self, *args: str, stdin: str = "") -> str:
        done = subprocess.run(
            ["git", "-C", str(self.repo), *args],
            input=stdin,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=60,
            check=True,
        )
        return done.stdout.strip()

    def test_regular_tracked_files_are_listed(self):
        self.assertEqual(["assets/a.json"], _tracked_files("assets", root=self.repo))

    def test_a_tracked_symlink_is_rejected_even_without_one_on_disk(self):
        # Só no índice (modo 120000): o mesmo resultado em qualquer sistema, com ou sem suporte a links no checkout.
        blob = self.git("hash-object", "-w", "--stdin", stdin="../outside.json")
        self.git("update-index", "--add", "--cacheinfo", f"120000,{blob},assets/link.json")
        with self.assertRaisesRegex(AssertionError, "assets/link.json"):
            _tracked_files("assets", root=self.repo)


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
                "uv ausente no PATH (só o job do pacote o instala; lá a falta vira erro com GB_REQUIRE_WHEEL_TESTS=1)"
            )
        if SUPPLIED_DIST:
            # Os arquivos são conferidos antes de qualquer pasta temporária: a recebida nunca é apagada.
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
            uv_build_command(uv, cls.dist, source),
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=BUILD_TIMEOUT,
            check=False,
        )
        if built.returncode != 0:
            _unavailable(f"uv build falhou (offline sem hatchling?): {_tail(built)}")
        cls.wheel = next(cls.dist.glob("getbrolls-*.whl"))
        cls.sdist = next(cls.dist.glob("getbrolls-*.tar.gz"))

    @classmethod
    def _install(cls, uv):
        venv, compiled = cls.tmp / "venv", cls.tmp / "venv-compiled"
        # Duas instalações: a do `uv pip install` (não compila) e a que compila o .py do wheel, como o `pip`
        # comum faz (`--compile-bytecode`): o `__pycache__` aparece ao lado da ponte oficial e dos exemplos.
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
                _unavailable(f"{' '.join(step[:3])} falhou: {_tail(done)}")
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

    # -- o que o build produz ---------------------------------------------------------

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

    def test_wheel_holds_exactly_the_tracked_inventory(self):
        names = _wheel_members(self.wheel)
        expected = _expected_wheel(__version__)
        self.assertEqual(set(), names - expected, "arquivos no wheel fora do inventário")
        self.assertEqual(set(), expected - names, "arquivos do inventário fora do wheel")

    def test_sdist_holds_exactly_the_tracked_inventory(self):
        members = _sdist_members(self.sdist, __version__)
        expected = _expected_sdist()
        self.assertEqual(set(), members - expected - set(SDIST_EXTRAS), "arquivos no sdist fora do inventário")
        self.assertEqual(set(), expected - members, "arquivos do inventário fora do sdist")
        self.assertLessEqual({"pyproject.toml", "PKG-INFO"}, members)
        for name in members:
            self.assertNotIn(name.split("/", 1)[0], FORBIDDEN_IN_SDIST, name)

    def test_no_archive_carries_a_sensitive_name(self):
        with zipfile.ZipFile(self.wheel) as archive:
            names = archive.namelist()
        with tarfile.open(self.sdist) as archive:
            names += [member.name for member in archive.getmembers()]
        self.assertEqual([], [name for name in names if SENSITIVE_NAME.search(name)])

    # -- a CLI instalada --------------------------------------------------------------

    def test_console_script_and_module_report_the_wheel(self):
        for argv in ([self.console_script(), "--version"], [self.venv_python, "-m", "getbrolls", "--version"]):
            done = self.run_argv(argv)
            self.assertEqual(0, done.returncode, _tail(done))
            self.assertTrue(done.stdout.startswith(f"getbrolls {__version__}"), done.stdout)
            self.assertIn("dados: wheel", done.stdout)

    def test_the_hyphenated_command_is_the_same_program(self):
        script = self.venv_bin / ("get-brolls.exe" if os.name == "nt" else "get-brolls")
        done = self.run_argv([script, "--version"])
        self.assertEqual(0, done.returncode, _tail(done))
        self.assertTrue(done.stdout.startswith(f"getbrolls {__version__}"), done.stdout)

    def test_rules_init_rules_init_brief_review(self):
        project = self.project("fluxo")
        self.gb_json("rules", "--project", project)
        self.gb_json("init-rules", "--project", project)
        self.gb_json("init-brief", "--project", project)
        review = self.gb_json("review", "--project", project)
        self.assertEqual((ROOT / "docs/RULES.md").read_bytes(), (project / "RULES.md").read_bytes())
        self.assertEqual((ROOT / "docs/BRIEF.md").read_bytes(), (project / "BRIEF.md").read_bytes())
        self.assertIn("data:image/png;base64,", Path(review["review"]).read_text(encoding="utf-8"))

    def test_serve_background_and_stop(self):
        project = self.project("servidor")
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
        project = self.project("sugestao")
        self.gb_json("init-rules", "--project", project)
        env = {**self.env, "PATH": f"{self.venv_bin}{os.pathsep}{self.env.get('PATH', '')}"}
        do = self.gb_json("status", "--project", project, env=env)["summary"]["do"]
        self.assertEqual("init-brief", do["step"])
        argv = split_command(do["command"])
        if argv[0] == "getbrolls":
            found = shutil.which("getbrolls", path=str(self.venv_bin))
            self.assertIsNotNone(found)
            # O terminal acha `getbrolls` pelo PATH dele; o CreateProcess do Windows procura
            # pelo PATH deste processo, não pelo `env` passado. Resolve como o terminal faria.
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
        """No job de release, o próprio wheel encontra a venv e as ferramentas instaladas antes do smoke."""
        if not (SUPPLIED_DIST and REQUIRED):
            self.skipTest("só no job de release: exige GB_TEST_WHEEL_DIST e GB_REQUIRE_WHEEL_TESTS=1")
        runtime = Path(self.env["GB_RUNTIME_DIR"]).resolve()
        # Só estes dois diagnósticos locais usam a venv real. O resto da suíte continua isolado.
        env = {key: value for key, value in self.env.items() if key not in {"GB_YTDLP_PATH", "GB_VENV_PATH"}}
        done = self.gb("doctor", env=env)
        self.assertNotIn("Traceback", done.stderr)
        # A mensagem traz o código: sem o runtime, o `doctor` do wheel sai com 4.
        self.assertEqual(0, done.returncode, f"doctor saiu com {done.returncode}: {_tail(done)}")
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
        project = self.project("erros")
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
        # Um arquivo só apagado do `_data` instalado; volta no fim para os outros testes.
        template = self.data_dir / "docs" / "RULES.md"
        hidden = template.with_name("RULES.md.hidden")
        template.rename(hidden)
        try:
            refused = self.gb_json("rules", "--project", self.project("sem-dados"), expect=4)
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
