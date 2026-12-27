#!/usr/bin/env python3
"""Synchronize the project version in the sources that declare it.

`python3 scripts/bump_version.py X.Y.Z [--date YYYY-MM-DD] [--check]`
writes the new version, in one pass, in:

- `scripts/getbrolls/__init__.py` (`__version__`);
- `package.json` (`version`, round trip `json.dumps(indent=2)` + `\n`);
- `packaging/npm/package.json` (`version` of the npm launcher, which runs the PyPI package of the same version);
- `package-lock.json` (`version` at the root and in `packages[""]`, two
  occurrences);
- `.claude-plugin/plugin.json` (`version`);
- `.claude-plugin/marketplace.json` (`plugins[0].version`);
- `SKILL.md` (`metadata.version` and `metadata.updated`);
- `README.pt-BR.md` / `README.md` (badge: URL and `alt`);
- `docs/QUALITY.md` (title `# Quality and evidence: GET B-ROLLS <v>`);
- `docs/MANUAL.md` (line `Version <v>.` at the top) and `docs/MANUAL.pt-BR.md` (line `Versão <v>.`; its note
  "conferida com a versão" stays as it is: only whoever reviews the translation changes it);
- the installation references tied to the version: `#v<v>` of the plugin and `--branch v<v>` of the clone in
  `README.pt-BR.md`, `README.md`, `AGENTS.md`, `docs/GUIDE.md`, `docs/MANUAL.md` and `docs/MANUAL.pt-BR.md`,
  the `requires = "==<v>"` of the example in `docs/GUIDE.md` and the sample output
  `getbrolls <v> (Python …` of the two manuals;
- `schemas/*.schema.json` (`$id` of each published schema, which points to the tag
  `v<v>` in `SCHEMA_ID_BASE`; every file that matches the glob is included);
- `skills/get-brolls/SKILL.md`, generated again by calling `gen_skill_mirror.py`;
- `plugins/bridges/<id>/getbrolls-plugin.json` and `plugins/getbrolls/<id>/getbrolls-plugin.json` (`version`
  of each official plugin) and, last,
  `scripts/getbrolls/sdk/official_pins.py`, generated again by calling `gen_official_pins.py`.

`--check` writes nothing: it reads the same sources and exits with code 1 when
any of them differs from the requested version, listing every one that differs.
The `--date` option accepts `YYYY-MM-DD` and uses the local date by default.
In tests, `--root` points to a temporary copy of the repository.

No external dependencies (stdlib).
"""

# pylint: disable=missing-function-docstring,duplicate-code
# Legacy: occurrences that already existed (body identical to the code before 2.6.0); the
# duplication is the helper `_utf8_output`, repeated because each standalone script
# is self-contained and does not import from the others.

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
    """A version source: name, check and write."""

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
        raise ValueError(f"__version__ not found in {path}")
    _write(path, new_text)


# -- package.json, packaging/npm/package.json and .claude-plugin/plugin.json: a top-level "version" ------


def _json_version_target(rel: str) -> Target:
    """Target of a JSON file whose top-level `version` is the product version."""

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
        raise ValueError(f"metadata.version not found in {path}")
    text, count = _SKILL_UPDATED_RE.subn(rf'\g<1>"{date_str}"', text)
    if count != 1:
        raise ValueError(f"metadata.updated not found in {path}")
    _write(path, text)


# -- README.pt-BR.md / README.md --------------------------------------------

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
        raise ValueError(f"version badge not found in {path}")
    text, count = _badge_alt_re(alt_word).subn(rf"\g<1>{version}\g<2>", text)
    if count != 1:
        raise ValueError(f'alt="{alt_word} X.Y.Z" not found in {path}')
    _write(path, text)


def _check_readme_pt(root: Path, version: str) -> bool:
    return _check_readme(root / "README.pt-BR.md", version, "Vers[ãa]o")


def _write_readme_pt(root: Path, version: str, _date_str: str) -> None:
    _write_readme(root / "README.pt-BR.md", version, "Versão")


def _check_readme_en(root: Path, version: str) -> bool:
    return _check_readme(root / "README.md", version, "Version")


def _write_readme_en(root: Path, version: str, _date_str: str) -> None:
    _write_readme(root / "README.md", version, "Version")


# -- docs/QUALITY.md --------------------------------------------------


_QUALITY_TITLE_RE = re.compile(r"^# Quality and evidence: GET B-ROLLS (\d+\.\d+\.\d+)$", re.MULTILINE)
_QUALITY_TITLE_SUB_RE = re.compile(r"^(# Quality and evidence: GET B-ROLLS )\d+\.\d+\.\d+$", re.MULTILINE)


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
        raise ValueError(f"version title not found in {path}")
    _write(path, text)


_MANUAL_VERSION_RE = re.compile(r"^(?:Version|Versão) (\d+\.\d+\.\d+)\.", re.MULTILINE)
_MANUAL_VERSION_SUB_RE = re.compile(r"^((?:Version|Versão) )\d+\.\d+\.\d+(\.)", re.MULTILINE)


def _check_manual(path: Path, version: str) -> bool:
    match = _MANUAL_VERSION_RE.search(_read(path))
    return bool(match) and match.group(1) == version


def _write_manual(path: Path, version: str) -> None:
    text = _read(path)
    text, count = _MANUAL_VERSION_SUB_RE.subn(rf"\g<1>{version}\g<2>", text)
    if count != 1:
        raise ValueError(f"version line not found in {path}")
    _write(path, text)


def manual_targets() -> list[Target]:
    """The manual in English and its Portuguese edition."""
    return [
        Target(
            rel,
            lambda r, v, rel=rel: _check_manual(r / rel, v),
            lambda r, v, _d, rel=rel: _write_manual(r / rel, v),
        )
        for rel in ("docs/MANUAL.md", "docs/MANUAL.pt-BR.md")
    ]


# -- installation references tied to the version (plugin, clone, examples) -------------------

# Only the number, bounded by the text of each use: `engenheirodevideo/get-brolls#v2.6.4` (plugin),
# `--branch v2.6.4 --depth 1 <repository url>` (clone), the key `requires = "==2.6.4"` (manifest example) and
# `getbrolls 2.6.4 (Python …` (sample output of `--version`). The number ends where the version text ends:
# `-rc1`, `+build` or a fourth number are not from this repository and do not change.
REPOSITORY = "engenheirodevideo/get-brolls"
_NUMBER = r"\d+\.\d+\.\d+(?![\w+-]|\.\d)"
_REFERENCE_PATTERNS = {
    "plugin": re.compile(rf"(?<={re.escape(REPOSITORY)}#v){_NUMBER}"),
    "clone": re.compile(rf"(?<=--branch v){_NUMBER}(?= --depth 1 https://github\.com/{re.escape(REPOSITORY)}\.git)"),
    "requires": re.compile(rf'(?m)(?<=^requires = "==){_NUMBER}(?=")'),
    "output": re.compile(rf"(?<![\w.-])(?<=getbrolls ){_NUMBER}(?= \(Python )"),
}
# Each file and the references that it must contain (every occurrence has the version).
REFERENCE_FILES = {
    "README.pt-BR.md": ("plugin", "clone"),
    "README.md": ("plugin", "clone"),
    "AGENTS.md": ("plugin",),
    "docs/GUIDE.md": ("plugin", "clone", "requires"),
    "docs/MANUAL.md": ("plugin", "clone", "output"),
    "docs/MANUAL.pt-BR.md": ("plugin", "clone", "output"),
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
            raise ValueError(f"reference {kind!r} not found in {path}")
    _write(path, text)


def reference_targets() -> list[Target]:
    """One target per file of `REFERENCE_FILES`."""
    return [
        Target(
            f"{rel} (installation references)",
            lambda r, v, rel=rel, kinds=kinds: _check_references(r / rel, kinds, v),
            lambda r, v, _d, rel=rel, kinds=kinds: _write_references(r / rel, kinds, v),
        )
        for rel, kinds in REFERENCE_FILES.items()
    ]


# -- schemas/*.schema.json ($id of each published schema points to the tag of the version) ---

# Address that the schemas are served from. When the repository changes its name, only this
# constant changes: the write replaces the whole `$id`, the old host included, and the
# check requires exactly this prefix.
SCHEMA_ID_BASE = "https://raw.githubusercontent.com/engenheirodevideo/get-brolls"
# The first `"$id": "..."` of the file, whatever the current address is.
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
    # Text replacement, not a round trip through json.dumps: it keeps the hand-written
    # formatting of the schema (objects on one line), which json.dumps would break into several.
    text, count = _SCHEMA_ID_RE.subn(rf"\g<1>{_schema_id(version, path.name)}\g<2>", text, count=1)
    if count != 1:
        raise ValueError(f"$id not found in {path}")
    _write(path, text)


def schema_targets(root: Path) -> list[Target]:
    """One target per `schemas/*.schema.json` of `root`: a new schema is included without editing this script."""
    return [
        Target(
            f"schemas/{path.name}",
            lambda r, v, name=path.name: _check_schema_id(r / "schemas" / name, v),
            lambda r, v, _d, name=path.name: _write_schema_id(r / "schemas" / name, v),
        )
        for path in sorted((root / "schemas").glob("*.schema.json"))
    ]


# -- skills/get-brolls/SKILL.md (generated again, not edited directly) ---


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
        raise ValueError(f"gen_skill_mirror.py failed: {result.stderr.strip() or result.stdout.strip()}")


# -- plugins/{bridges,getbrolls}/<id>/getbrolls-plugin.json and the generated pin ----------

# The folders of the official plugins (the same as `getbrolls.sdk.plugin_digest.OFFICIAL_DIRS`).
OFFICIAL_DIRS = ("plugins/bridges", "plugins/getbrolls")

# The first `"version": "..."` of the manifest: a text replacement, which keeps the formatting.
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
        raise ValueError(f"version not found in {path}")
    _write(path, text)


def _official_target(rel: Path) -> Target:
    return Target(
        rel.as_posix(),
        lambda r, v: _check_official_manifest(r / rel, v),
        lambda r, v, _d: _write_official_manifest(r / rel, v),
    )


def official_targets(root: Path) -> list[Target]:
    """One target per `<official folder>/<id>/getbrolls-plugin.json`: an official plugin has the getbrolls version."""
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
        raise ValueError(f"gen_official_pins.py failed: {result.stderr.strip() or result.stdout.strip()}")


def pins_targets(root: Path) -> list[Target]:
    """The pin of the official plugins, generated again after the new version (the manifest is part of the hash)."""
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
    Target("README.pt-BR.md", _check_readme_pt, _write_readme_pt),
    Target("README.md", _check_readme_en, _write_readme_en),
    Target("docs/QUALITY.md", _check_quality_md, _write_quality_md),
    *manual_targets(),
    *reference_targets(),
]
# Generating the mirror depends on SKILL.md being written already; it runs last, both in the
# check and in the write.
MIRROR_TARGET = Target("skills/get-brolls/SKILL.md", _check_skill_mirror, _write_skill_mirror)


def targets(root: Path) -> list[Target]:
    """Every version source of `root`, in the order of writing."""
    return [*TARGETS, *schema_targets(root), *official_targets(root), MIRROR_TARGET, *pins_targets(root)]


def run(root: Path, version: str, date_str: str, check: bool) -> int:
    if not VERSION_RE.match(version):
        print(f"the version is not valid: {version!r} (expected X.Y.Z)", file=sys.stderr)
        return 2
    if not DATE_RE.match(date_str):
        print(f"the date is not valid: {date_str!r} (expected YYYY-MM-DD)", file=sys.stderr)
        return 2

    if check:
        divergent = [t.name for t in targets(root) if not t.check(root, version)]
        if divergent:
            print("out of sync with version " + version + ":", file=sys.stderr)
            for name in divergent:
                print(f"  - {name}", file=sys.stderr)
            return 1
        print(f"every source matches version {version}.")
        return 0

    for target in targets(root):
        target.write(root, version, date_str)
    print(f"version updated to {version}.")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("version", help="new version, in the format X.Y.Z")
    today = _date.today().isoformat()  # noqa: DTZ011 - local date; tz-aware would shift day near midnight
    parser.add_argument(
        "--date",
        default=today,
        help="date YYYY-MM-DD written in SKILL.md (default: today)",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="only compares; writes nothing. Exits with 1 if any source differs.",
    )
    parser.add_argument(
        "--root",
        default=None,
        help=argparse.SUPPRESS,  # only for tests: another root for the repository.
    )
    args = parser.parse_args(argv)

    root = Path(args.root).resolve() if args.root else _default_root()
    return run(root, args.version, args.date, args.check)


def _utf8_output() -> None:
    """Print non-ASCII text as UTF-8 even where the console default is a legacy code page."""
    for stream in (sys.stdout, sys.stderr):
        # TextIO does not declare `reconfigure`; streams without it fall into the except.
        with contextlib.suppress(AttributeError, OSError):
            stream.reconfigure(encoding="utf-8")  # pyright: ignore[reportAttributeAccessIssue]


if __name__ == "__main__":
    _utf8_output()
    sys.exit(main())
