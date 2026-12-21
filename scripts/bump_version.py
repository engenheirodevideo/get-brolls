#!/usr/bin/env python3
"""Sincroniza a versão do projeto nas fontes que a declaram.

`python3 scripts/bump_version.py X.Y.Z [--date AAAA-MM-DD] [--check]`
escreve, numa passada só, a versão nova em:

- `scripts/getbrolls/__init__.py` (`__version__`);
- `package.json` (`version`, round-trip `json.dumps(indent=2)` + `\n`);
- `packaging/npm/package.json` (`version` do lançador npm, que roda o PyPI da mesma versão);
- `package-lock.json` (`version` na raiz e em `packages[""]`, duas
  ocorrências);
- `.claude-plugin/plugin.json` (`version`);
- `.claude-plugin/marketplace.json` (`plugins[0].version`);
- `SKILL.md` (`metadata.version` e `metadata.updated`);
- `README.md` / `README.en.md` (badge: URL e `alt`);
- `docs/QUALITY.md` (título `# Qualidade e evidências — GET B-ROLLS <v>`);
- `docs/MANUAL.md` (linha `Versão <v>.` do começo);
- as referências de instalação presas à versão: `#v<v>` do plugin e `--branch v<v>` do clone em `README.md`,
  `README.en.md`, `AGENTS.md`, `docs/GUIDE.md` e `docs/MANUAL.md`,
  o `requires = "==<v>"` do exemplo do `docs/GUIDE.md` e a saída
  `getbrolls <v> (Python …` de exemplo do `docs/MANUAL.md`;
- `schemas/*.schema.json` (`$id` de cada schema publicado, apontando para a tag
  `v<v>` em `SCHEMA_ID_BASE`; todo arquivo que casar com o glob entra);
- `skills/get-brolls/SKILL.md`, regerado chamando `gen_skill_mirror.py`;
- `plugins/bridges/<id>/getbrolls-plugin.json` e `plugins/getbrolls/<id>/getbrolls-plugin.json` (`version`
  de cada plugin oficial) e, por último,
  `scripts/getbrolls/sdk/official_pins.py`, regerado chamando `gen_official_pins.py`.

`--check` não escreve nada: lê as mesmas fontes e sai com código 1 quando
alguma delas divergir da versão pedida, listando todas as divergentes.
A opção `--date` aceita `AAAA-MM-DD` e usa a data local por padrão.
Em testes, `--root` aponta para uma cópia temporária do repositório.

Sem dependências externas (stdlib).
"""

# pylint: disable=missing-function-docstring,duplicate-code
# Legado: ocorrências pré-existentes (corpo idêntico ao código anterior à 2.6.0); a
# duplicação é o helper `_utf8_output`, repetido porque cada script standalone
# é autossuficiente e não importa dos outros.

from __future__ import annotations

import argparse
import contextlib
import json
import re
import subprocess
import sys
from dataclasses import dataclass
from datetime import date as _date
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable

VERSION_RE = re.compile(r"^\d+\.\d+\.\d+$")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _default_root() -> Path:
    return Path(__file__).resolve().parent.parent


@dataclass
class Target:
    """Uma fonte de versão: nome, checagem e escrita."""

    name: str
    check: Callable[[Path, str], bool]
    write: Callable[[Path, str, str], None]


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _write(path: Path, text: str) -> None:
    path.write_text(text, encoding="utf-8", newline="\n")


# -- scripts/getbrolls/__init__.py -------------------------------------

_INIT_RE = re.compile(r'__version__ = "(\d+\.\d+\.\d+)"')


def _init_path(root: Path) -> Path:
    return root / "scripts" / "getbrolls" / "__init__.py"


def _check_init(root: Path, version: str) -> bool:
    path = _init_path(root)
    match = _INIT_RE.search(_read(path))
    return bool(match) and match.group(1) == version


def _write_init(root: Path, version: str, _date_str: str) -> None:
    path = _init_path(root)
    text = _read(path)
    new_text, count = _INIT_RE.subn(f'__version__ = "{version}"', text)
    if count != 1:
        raise ValueError(f"__version__ não encontrado em {path}")
    _write(path, new_text)


# -- package.json, packaging/npm/package.json and .claude-plugin/plugin.json: a top-level "version" ------


def _json_version_target(rel: str) -> Target:
    """Alvo de um JSON cujo `version` de nível superior é a versão do produto."""

    def check(root: Path, version: str) -> bool:
        return json.loads(_read(root / rel)).get("version") == version

    def write(root: Path, version: str, _date_str: str) -> None:
        path = root / rel
        data = json.loads(_read(path))
        data["version"] = version
        _write(path, json.dumps(data, indent=2, ensure_ascii=False) + "\n")

    return Target(rel, check, write)


# -- package-lock.json ------------------------------------------------


def _package_lock_path(root: Path) -> Path:
    return root / "package-lock.json"


def _check_package_lock(root: Path, version: str) -> bool:
    data = json.loads(_read(_package_lock_path(root)))
    root_ok = data.get("version") == version
    packages_ok = data.get("packages", {}).get("", {}).get("version") == version
    return root_ok and packages_ok


def _write_package_lock(root: Path, version: str, _date_str: str) -> None:
    path = _package_lock_path(root)
    data = json.loads(_read(path))
    data["version"] = version
    if "" in data.get("packages", {}):
        data["packages"][""]["version"] = version
    _write(path, json.dumps(data, indent=2, ensure_ascii=False) + "\n")


# -- .claude-plugin/marketplace.json -----------------------------------


def _marketplace_json_path(root: Path) -> Path:
    return root / ".claude-plugin" / "marketplace.json"


def _check_marketplace_json(root: Path, version: str) -> bool:
    data = json.loads(_read(_marketplace_json_path(root)))
    plugins = data.get("plugins") or []
    return bool(plugins) and plugins[0].get("version") == version


def _write_marketplace_json(root: Path, version: str, _date_str: str) -> None:
    path = _marketplace_json_path(root)
    data = json.loads(_read(path))
    data["plugins"][0]["version"] = version
    _write(path, json.dumps(data, indent=2, ensure_ascii=False) + "\n")


# -- SKILL.md -------------------------------------------------------------

_SKILL_VERSION_RE = re.compile(r'(metadata:\s*\n\s*version:\s*)"(\d+\.\d+\.\d+)"')
_SKILL_UPDATED_RE = re.compile(r'(\n\s*updated:\s*)"(\d{4}-\d{2}-\d{2})"')


def _skill_md_path(root: Path) -> Path:
    return root / "SKILL.md"


def _check_skill_md(root: Path, version: str) -> bool:
    match = _SKILL_VERSION_RE.search(_read(_skill_md_path(root)))
    return bool(match) and match.group(2) == version


def _write_skill_md(root: Path, version: str, date_str: str) -> None:
    path = _skill_md_path(root)
    text = _read(path)
    text, count = _SKILL_VERSION_RE.subn(rf'\g<1>"{version}"', text)
    if count != 1:
        raise ValueError(f"metadata.version não encontrado em {path}")
    text, count = _SKILL_UPDATED_RE.subn(rf'\g<1>"{date_str}"', text)
    if count != 1:
        raise ValueError(f"metadata.updated não encontrado em {path}")
    _write(path, text)


# -- README.md / README.en.md --------------------------------------------

_BADGE_URL_RE = re.compile(r"(badge/version-)\d+\.\d+\.\d+(-blue)")


def _badge_alt_re(word: str) -> re.Pattern[str]:
    return re.compile(rf'(alt="{word} )\d+\.\d+\.\d+(")')


def _check_readme(path: Path, version: str, alt_word: str) -> bool:
    text = _read(path)
    url_match = re.search(r"badge/version-(\d+\.\d+\.\d+)-blue", text)
    alt_match = re.search(rf'alt="{alt_word} (\d+\.\d+\.\d+)"', text)
    return bool(url_match) and url_match.group(1) == version and bool(alt_match) and alt_match.group(1) == version


def _write_readme(path: Path, version: str, alt_word: str) -> None:
    text = _read(path)
    text, count = _BADGE_URL_RE.subn(rf"\g<1>{version}\g<2>", text)
    if count != 1:
        raise ValueError(f"badge de versão não encontrado em {path}")
    text, count = _badge_alt_re(alt_word).subn(rf"\g<1>{version}\g<2>", text)
    if count != 1:
        raise ValueError(f'alt="{alt_word} X.Y.Z" não encontrado em {path}')
    _write(path, text)


def _check_readme_pt(root: Path, version: str) -> bool:
    return _check_readme(root / "README.md", version, "Vers[ãa]o")


def _write_readme_pt(root: Path, version: str, _date_str: str) -> None:
    _write_readme(root / "README.md", version, "Versão")


def _check_readme_en(root: Path, version: str) -> bool:
    return _check_readme(root / "README.en.md", version, "Version")


def _write_readme_en(root: Path, version: str, _date_str: str) -> None:
    _write_readme(root / "README.en.md", version, "Version")


# -- docs/QUALITY.md --------------------------------------------------


_QUALITY_TITLE_RE = re.compile(r"^# Qualidade e evidências — GET B-ROLLS (\d+\.\d+\.\d+)$", re.MULTILINE)
_QUALITY_TITLE_SUB_RE = re.compile(r"^(# Qualidade e evidências — GET B-ROLLS )\d+\.\d+\.\d+$", re.MULTILINE)


def _quality_md_path(root: Path) -> Path:
    return root / "docs" / "QUALITY.md"


def _check_quality_md(root: Path, version: str) -> bool:
    match = _QUALITY_TITLE_RE.search(_read(_quality_md_path(root)))
    return bool(match) and match.group(1) == version


def _write_quality_md(root: Path, version: str, _date_str: str) -> None:
    path = _quality_md_path(root)
    text = _read(path)
    text, count = _QUALITY_TITLE_SUB_RE.subn(rf"\g<1>{version}", text)
    if count != 1:
        raise ValueError(f"título de versão não encontrado em {path}")
    _write(path, text)


_MANUAL_VERSION_RE = re.compile(r"^Versão (\d+\.\d+\.\d+)\.", re.MULTILINE)
_MANUAL_VERSION_SUB_RE = re.compile(r"^(Versão )\d+\.\d+\.\d+(\.)", re.MULTILINE)


def _manual_md_path(root: Path) -> Path:
    return root / "docs" / "MANUAL.md"


def _check_manual_md(root: Path, version: str) -> bool:
    match = _MANUAL_VERSION_RE.search(_read(_manual_md_path(root)))
    return bool(match) and match.group(1) == version


def _write_manual_md(root: Path, version: str, _date_str: str) -> None:
    path = _manual_md_path(root)
    text = _read(path)
    text, count = _MANUAL_VERSION_SUB_RE.subn(rf"\g<1>{version}\g<2>", text)
    if count != 1:
        raise ValueError(f"linha de versão não encontrada em {path}")
    _write(path, text)


# -- referências de instalação presas à versão (plugin, clone, exemplos) ---------------------

# Só o número, delimitado pelo texto de cada uso: `engenheirodevideo/get-brolls#v2.6.4` (plugin),
# `--branch v2.6.4 --depth 1 <url do repositório>` (clone), a chave `requires = "==2.6.4"` (exemplo de manifesto) e
# `getbrolls 2.6.4 (Python …` (saída de exemplo de `--version`). O número termina onde o texto da versão termina:
# `-rc1`, `+build` ou um quarto número não são deste repositório e não mudam.
REPOSITORY = "engenheirodevideo/get-brolls"
_NUMBER = r"\d+\.\d+\.\d+(?![\w+-]|\.\d)"
# O nome do repositório e o `getbrolls` da saída começam a palavra: `other-engenheirodevideo/get-brolls#v…` ou
# `other-getbrolls 2.6.4 (Python …` são de outro projeto e não mudam. A URL do clone termina logo depois de `.git`
# (fim do texto, espaço, aspas ou crase): `get-brolls.git-mirror` ou `get-brolls.git.-mirror.git` são outro
# repositório.
_REFERENCE_PATTERNS = {
    "plugin": re.compile(rf"(?<={re.escape(REPOSITORY)}#v)(?<![\w./-]{re.escape(REPOSITORY)}#v){_NUMBER}"),
    "clone": re.compile(
        rf"(?<=--branch v){_NUMBER}"
        rf"(?= --depth 1 https://github\.com/{re.escape(REPOSITORY)}\.git(?=$|[\s\x22\x27\x60]))"
    ),
    "requires": re.compile(rf'(?m)(?<=^requires = "==){_NUMBER}(?=")'),
    "saida": re.compile(rf"(?<=getbrolls )(?<![\w./-]getbrolls ){_NUMBER}(?= \(Python )"),
}
# Cada arquivo e as referências que ele tem de trazer (todas as ocorrências valem a versão).
REFERENCE_FILES = {
    "README.md": ("plugin", "clone"),
    "README.en.md": ("plugin", "clone"),
    "AGENTS.md": ("plugin",),
    "docs/GUIDE.md": ("plugin", "clone", "requires"),
    "docs/MANUAL.md": ("plugin", "clone", "saida"),
}


def _check_references(path: Path, kinds: tuple[str, ...], version: str) -> bool:
    text = _read(path)
    for kind in kinds:
        found = _REFERENCE_PATTERNS[kind].findall(text)
        if not found or set(found) != {version}:
            return False
    return True


def _write_references(path: Path, kinds: tuple[str, ...], version: str) -> None:
    text = _read(path)
    for kind in kinds:
        text, count = _REFERENCE_PATTERNS[kind].subn(version, text)
        if count == 0:
            raise ValueError(f"referência {kind!r} não encontrada em {path}")
    _write(path, text)


def reference_targets() -> list[Target]:
    """Um alvo por arquivo de `REFERENCE_FILES`."""
    return [
        Target(
            f"{rel} (referências de instalação)",
            lambda r, v, rel=rel, kinds=kinds: _check_references(r / rel, kinds, v),
            lambda r, v, _d, rel=rel, kinds=kinds: _write_references(r / rel, kinds, v),
        )
        for rel, kinds in REFERENCE_FILES.items()
    ]


# -- schemas/*.schema.json ($id de cada schema publicado aponta para a tag da versão) ---

# Endereço de onde os schemas são servidos. Quando o repositório mudar de nome, só esta
# constante muda: a escrita reescreve o `$id` inteiro, host antigo incluído, e a
# checagem exige exatamente este prefixo.
SCHEMA_ID_BASE = "https://raw.githubusercontent.com/engenheirodevideo/get-brolls"
# O primeiro `"$id": "..."` do arquivo, qualquer que seja o endereço atual.
_SCHEMA_ID_RE = re.compile(r'("\$id":\s*")[^"]*(")')


def _schema_id(version: str, name: str) -> str:
    return f"{SCHEMA_ID_BASE}/v{version}/schemas/{name}"


def _check_schema_id(path: Path, version: str) -> bool:
    try:
        schema = json.loads(_read(path))
    except (OSError, ValueError):
        return False
    return isinstance(schema, dict) and schema.get("$id") == _schema_id(version, path.name)


def _write_schema_id(path: Path, version: str) -> None:
    text = _read(path)
    # Substituição de texto, não round-trip por json.dumps: preserva a formatação
    # manual do schema (objetos numa linha só), que json.dumps quebraria em várias.
    text, count = _SCHEMA_ID_RE.subn(rf"\g<1>{_schema_id(version, path.name)}\g<2>", text, count=1)
    if count != 1:
        raise ValueError(f"$id não encontrado em {path}")
    _write(path, text)


def schema_targets(root: Path) -> list[Target]:
    """Um alvo por `schemas/*.schema.json` de `root`: schema novo entra sem editar este script."""
    return [
        Target(
            f"schemas/{path.name}",
            lambda r, v, name=path.name: _check_schema_id(r / "schemas" / name, v),
            lambda r, v, _d, name=path.name: _write_schema_id(r / "schemas" / name, v),
        )
        for path in sorted((root / "schemas").glob("*.schema.json"))
    ]


# -- skills/get-brolls/SKILL.md (regerado, não editado diretamente) ---


def _gen_skill_mirror(root: Path) -> Path:
    return root / "scripts" / "gen_skill_mirror.py"


def _check_skill_mirror(root: Path, _version: str) -> bool:
    result = subprocess.run(
        [sys.executable, str(_gen_skill_mirror(root)), "--check"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    return result.returncode == 0


def _write_skill_mirror(root: Path, _version: str, _date_str: str) -> None:
    result = subprocess.run(
        [sys.executable, str(_gen_skill_mirror(root))],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    if result.returncode != 0:
        raise ValueError(f"gen_skill_mirror.py falhou: {result.stderr.strip() or result.stdout.strip()}")


# -- plugins/{bridges,getbrolls}/<id>/getbrolls-plugin.json e o pin gerado ----------

# As pastas dos plugins oficiais (as mesmas de `getbrolls.sdk.plugin_digest.OFFICIAL_DIRS`).
OFFICIAL_DIRS = ("plugins/bridges", "plugins/getbrolls")

# O primeiro `"version": "..."` do manifesto: troca de texto, preserva a formatação.
_MANIFEST_VERSION_RE = re.compile(r'("version":\s*")[^"]*(")')


def _check_official_manifest(path: Path, version: str) -> bool:
    try:
        manifest = json.loads(_read(path))
    except (OSError, ValueError):
        return False
    return isinstance(manifest, dict) and manifest.get("version") == version


def _write_official_manifest(path: Path, version: str) -> None:
    text, count = _MANIFEST_VERSION_RE.subn(rf"\g<1>{version}\g<2>", _read(path), count=1)
    if count != 1:
        raise ValueError(f"version não encontrado em {path}")
    _write(path, text)


def _official_target(rel: Path) -> Target:
    return Target(
        rel.as_posix(),
        lambda r, v: _check_official_manifest(r / rel, v),
        lambda r, v, _d: _write_official_manifest(r / rel, v),
    )


def official_targets(root: Path) -> list[Target]:
    """Um alvo por `<pasta oficial>/<id>/getbrolls-plugin.json`: a versão do plugin oficial é a do getbrolls."""
    return [
        _official_target(path.relative_to(root))
        for folder in OFFICIAL_DIRS
        for path in sorted((root / folder).glob("*/getbrolls-plugin.json"))
    ]


def _official_pins(root: Path, *flags: str) -> subprocess.CompletedProcess:
    script = Path(__file__).resolve().parent / "gen_official_pins.py"
    return subprocess.run(
        [sys.executable, str(script), *flags, "--root", str(root)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )


def _write_official_pins(root: Path, _version: str, _date_str: str) -> None:
    result = _official_pins(root)
    if result.returncode != 0:
        raise ValueError(f"gen_official_pins.py falhou: {result.stderr.strip() or result.stdout.strip()}")


def pins_targets(root: Path) -> list[Target]:
    """O pin dos plugins oficiais, gerado de novo depois da versão nova (o manifesto entra no hash)."""
    if not any((root / folder).is_dir() for folder in OFFICIAL_DIRS):
        return []
    return [
        Target(
            "scripts/getbrolls/sdk/official_pins.py",
            lambda r, _v: _official_pins(r, "--check").returncode == 0,
            _write_official_pins,
        )
    ]


TARGETS: list[Target] = [
    Target("scripts/getbrolls/__init__.py", _check_init, _write_init),
    _json_version_target("package.json"),
    _json_version_target("packaging/npm/package.json"),
    Target("package-lock.json", _check_package_lock, _write_package_lock),
    _json_version_target(".claude-plugin/plugin.json"),
    Target(
        ".claude-plugin/marketplace.json",
        _check_marketplace_json,
        _write_marketplace_json,
    ),
    Target("SKILL.md", _check_skill_md, _write_skill_md),
    Target("README.md", _check_readme_pt, _write_readme_pt),
    Target("README.en.md", _check_readme_en, _write_readme_en),
    Target("docs/QUALITY.md", _check_quality_md, _write_quality_md),
    Target("docs/MANUAL.md", _check_manual_md, _write_manual_md),
    *reference_targets(),
]
# A regeneração do espelho depende do SKILL.md já escrito; roda por último tanto na
# checagem quanto na escrita.
MIRROR_TARGET = Target("skills/get-brolls/SKILL.md", _check_skill_mirror, _write_skill_mirror)


def targets(root: Path) -> list[Target]:
    """Todas as fontes de versão de `root`, na ordem de escrita."""
    return [*TARGETS, *schema_targets(root), *official_targets(root), MIRROR_TARGET, *pins_targets(root)]


def run(root: Path, version: str, date_str: str, check: bool) -> int:
    if not VERSION_RE.match(version):
        print(f"versão inválida: {version!r} (esperado X.Y.Z)", file=sys.stderr)
        return 2
    if not DATE_RE.match(date_str):
        print(f"data inválida: {date_str!r} (esperado AAAA-MM-DD)", file=sys.stderr)
        return 2

    if check:
        divergent = [t.name for t in targets(root) if not t.check(root, version)]
        if divergent:
            print("fora de sincronia com a versão " + version + ":", file=sys.stderr)
            for name in divergent:
                print(f"  - {name}", file=sys.stderr)
            return 1
        print(f"todas as fontes coerentes com a versão {version}.")
        return 0

    for target in targets(root):
        target.write(root, version, date_str)
    print(f"versão atualizada para {version}.")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("version", help="nova versão, no formato X.Y.Z")
    today = _date.today().isoformat()  # noqa: DTZ011 - local date; tz-aware would shift day near midnight
    parser.add_argument(
        "--date",
        default=today,
        help="data AAAA-MM-DD gravada em SKILL.md (padrão: hoje)",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="só compara; não escreve. Sai 1 se alguma fonte divergir.",
    )
    parser.add_argument(
        "--root",
        default=None,
        help=argparse.SUPPRESS,  # só para teste: raiz alternativa do repositório.
    )
    args = parser.parse_args(argv)

    root = Path(args.root).resolve() if args.root else _default_root()
    return run(root, args.version, args.date, args.check)


def _utf8_output() -> None:
    """Print Portuguese text as UTF-8 even where the console default is a legacy code page."""
    for stream in (sys.stdout, sys.stderr):
        # TextIO does not declare `reconfigure`; streams without it fall into the except.
        with contextlib.suppress(AttributeError, OSError):
            stream.reconfigure(encoding="utf-8")  # pyright: ignore[reportAttributeAccessIssue]


if __name__ == "__main__":
    _utf8_output()
    sys.exit(main())
