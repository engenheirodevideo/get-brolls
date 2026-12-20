"""`gh release` de mentira para executar os passos do workflow de release sem rede.

Roda como `python _fake_gh.py <args do gh>`. O estado fica num JSON (`FAKE_GH_STATE`): as
releases (tag, rascunho ou publicada, pré-release, arquivos anexados) e cada chamada recebida,
com o estado da release naquele momento. `fail_upload` faz o envio daquele arquivo falhar,
depois de os anteriores já terem subido, como uma queda no meio do upload.

Como o `gh` de verdade: `view`/`download` acham também o rascunho da tag;
release inexistente sai com `release not found`; dois rascunhos com a mesma tag são permitidos
(o GitHub aceita), e o upload não recusa release publicada — quem recusa é o workflow.
"""

import hashlib
import json
import os
import shutil
import sys
from pathlib import Path

NOT_FOUND = "release not found"
# `release <ação> <tag>`: o mínimo de argumentos de toda chamada aceita.
MIN_ARGS = 3


def _state_path() -> Path:
    return Path(os.environ["FAKE_GH_STATE"])


def load_state(path: Path) -> dict:
    """Estado gravado, ou um estado vazio."""
    if path.is_file():
        return json.loads(path.read_text(encoding="utf-8"))
    return {"releases": [], "calls": [], "fail_upload": None}


def save_state(path: Path, state: dict) -> None:
    """Grava o estado inteiro."""
    path.write_text(json.dumps(state, indent=2), encoding="utf-8")


def asset_dir(path: Path, release: dict) -> Path:
    """Pasta com os bytes dos arquivos anexados a uma release."""
    return path.parent / f"{path.name}.assets" / str(release["id"])


def _find(state: dict, tag: str) -> dict | None:
    published = [item for item in state["releases"] if item["tag"] == tag and not item["draft"]]
    drafts = [item for item in state["releases"] if item["tag"] == tag and item["draft"]]
    found = published or drafts
    return found[0] if found else None


def _option(args: list[str], name: str) -> str | None:
    return args[args.index(name) + 1] if name in args else None


def _fail(message: str, code: int = 1) -> int:
    sys.stderr.write(f"{message}\n")
    return code


def _view(state: dict, args: list[str]) -> int:
    release = _find(state, args[0])
    if release is None:
        return _fail(NOT_FOUND)
    if _option(args, "--json") == "databaseId" and _option(args, "--jq") == ".databaseId":
        sys.stdout.write(f"{release['id']}\n")
        return 0
    if _option(args, "--json") != "isDraft" or _option(args, "--jq") != ".isDraft":
        return _fail(f"view sem suporte no gh de mentira: {args}", 2)
    sys.stdout.write("true\n" if release["draft"] else "false\n")
    return 0


def _create(state: dict, args: list[str]) -> int:
    tag = args[0]
    if any(item["tag"] == tag and not item["draft"] for item in state["releases"]):
        return _fail("a release with the same tag name already exists")
    state["releases"].append(
        {
            "id": len(state["releases"]) + 1,
            "tag": tag,
            "draft": "--draft" in args,
            "prerelease": "--prerelease" in args,
            "title": _option(args, "--title"),
            "notes": _option(args, "--notes"),
            "assets": [],
        }
    )
    return 0


def _upload(state: dict, args: list[str], path: Path) -> int:
    """POST pelo ID via curl. A API não substitui um anexo com o mesmo nome."""
    release = _find(state, args[0])
    source = Path((_option(args, "--data-binary") or "")[1:])
    expected = (
        f"https://uploads.github.com/repos/example/getbrolls/releases/{release['id']}/assets?name={source.name}"
        if release
        else None
    )
    if release is None or args[-1] != expected or sys.stdin.read().strip() != "Authorization: Bearer token-de-teste":
        return _fail("upload com destino ou autorização inválida")
    if source.name == state.get("fail_upload"):
        return _fail(f"HTTP 502: upload de {source.name} interrompido")
    if source.name in release["assets"]:
        return _fail("anexo já existe")
    target = asset_dir(path, release)
    target.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source, target / source.name)
    release["assets"].append(source.name)
    if state.get("publish_after_upload"):
        release["draft"] = False
    return 0


def _download(state: dict, args: list[str], path: Path) -> int:
    release = _find(state, args[0])
    if release is None:
        return _fail(NOT_FOUND)
    if not release["assets"]:
        return _fail("no assets to download")
    target = Path(_option(args, "--dir") or ".")
    target.mkdir(parents=True, exist_ok=True)
    for name in release["assets"]:
        shutil.copyfile(asset_dir(path, release) / name, target / name)
    return 0


def _main_api(state: dict, options: list[str], root: str) -> str | None:
    """A ponta da main (`git/ref/heads/main`) e a comparação dela com o commit da tag; `None` para outra chamada."""
    main = state.get("main_sha", "c" * 40)
    if options == [f"{root}/git/ref/heads/main", "--jq", ".object.sha"]:
        return main
    if options == [f"{root}/compare/{main}...{os.environ['GITHUB_SHA']}", "--jq", ".status"]:
        # `identical` (a ponta da main) ou `behind` (um ancestral); `diverged` quando a main foi reescrita.
        return state.get("compare", "identical")
    return None


def _api(state: dict, args: list[str], path: Path) -> int:
    """Lê a tag ou a release pelo ID e aceita somente o PATCH de publicação."""
    tag, *options = args
    root = f"repos/{os.environ['GITHUB_REPOSITORY']}"
    if options == [f"{root}/git/ref/tags/{tag}", "--jq", ".object.sha"]:
        sys.stdout.write(state.get("sha", os.environ["GITHUB_SHA"]) + "\n")
        return 0
    answer = _main_api(state, options, root)
    if answer is not None:
        sys.stdout.write(answer + "\n")
        return 0
    release = _find(state, tag)
    if not release:
        return _fail(NOT_FOUND)
    endpoint = f"{root}/releases/{release['id']}"
    if options == ["--method", "PATCH", endpoint, "-F", "draft=false", "--silent"]:
        release["draft"] = False
        return 0
    query = '.tag_name, (.draft | tostring), (.assets[] | ((.digest // "missing") + "  " + .name))'
    if options != [endpoint, "--jq", query]:
        return _fail(f"operação de API inesperada: {options}")
    sys.stdout.write(f"{release['tag']}\n{json.dumps(release['draft'])}\n")
    for name in release["assets"]:
        if name in state.get("missing_digest", []):
            sys.stdout.write(f"missing  {name}\n")  # anexo sem `digest` na API: o `// "missing"` da consulta
            continue
        digest = hashlib.sha256((asset_dir(path, release) / name).read_bytes()).hexdigest()
        sys.stdout.write(f"sha256:{digest}  {name}\n")
    return 0


def _after_download(state: dict, release: dict, path: Path) -> None:
    """Simula alterações externas entre a conferência dos bytes e o PATCH."""
    match state.get("after_download"):
        case "tag":
            state["sha"] = "b" * 40
        case "release":
            release["id"] += 1
        case "published":
            release["draft"] = False
        case "asset":
            (asset_dir(path, release) / release["assets"][0]).write_bytes(b"changed")
        case "main":
            state["compare"] = "diverged"


def main(argv: list[str]) -> int:
    """Executa uma chamada gh ou curl contra o estado gravado."""
    path = _state_path()
    state = load_state(path)
    if len(argv) < MIN_ARGS or not os.environ.get("GH_TOKEN"):
        return _fail(f"comando inválido ou sem token: {argv}", 2)
    if argv[0] in ("api", "curl"):
        action = "upload" if argv[0] == "curl" else "edit" if "--method" in argv else "api"
        args = [os.environ["TAG"], *argv[1:]]
    elif argv[0] == "release":
        action, args = argv[1], argv[2:]
    else:
        return _fail(f"comando sem suporte no gh de mentira: {argv}", 2)
    before = _find(state, args[0])
    state["calls"].append({"action": action, "argv": argv, "draft_before": None if before is None else before["draft"]})
    handlers = {
        "view": lambda: _view(state, args),
        "create": lambda: _create(state, args),
        "upload": lambda: _upload(state, args, path),
        "download": lambda: _download(state, args, path),
        "edit": lambda: _api(state, args, path),
        "api": lambda: _api(state, args, path),
    }
    handler = handlers.get(action)
    code = handler() if handler else _fail(f"ação sem suporte no gh de mentira: {action}", 2)
    if action == "download" and before and not code:
        _after_download(state, before, path)
    save_state(path, state)
    return code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
