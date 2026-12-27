"""A fake `gh release`, so that the tests run the steps of the release workflow without network.

Runs as `python _fake_gh.py <gh args>`. The state is a JSON file (`FAKE_GH_STATE`): the
releases (tag, draft or published, pre-release, attached files) and every call received,
with the state of the release at that moment. `fail_upload` makes the upload of that file fail
after the previous ones are already up, like a connection that drops in the middle of the upload.

Like the real `gh`: `view`/`download` also find the draft of the tag;
a release that does not exist ends with `release not found`; two drafts with the same tag are allowed
(GitHub accepts them), and the upload does not refuse a published release: the workflow does that.
"""

import hashlib
import json
import os
import shutil
import sys
from pathlib import Path

NOT_FOUND = "release not found"
# `release <action> <tag>`: the fewest arguments that any accepted call has.
MIN_ARGS = 3


def _state_path() -> Path:
    return Path(os.environ["FAKE_GH_STATE"])


def load_state(path: Path) -> dict:
    """The saved state, or an empty one."""
    if path.is_file():
        return json.loads(path.read_text(encoding="utf-8"))
    return {"releases": [], "calls": [], "fail_upload": None}


def save_state(path: Path, state: dict) -> None:
    """Write the whole state."""
    path.write_text(json.dumps(state, indent=2), encoding="utf-8")


def asset_dir(path: Path, release: dict) -> Path:
    """Folder with the bytes of the files attached to a release."""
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
        return _fail(f"view not supported by the fake gh: {args}", 2)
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
    """POST by ID through curl. The API does not replace an attached file with the same name."""
    release = _find(state, args[0])
    source = Path((_option(args, "--data-binary") or "")[1:])
    expected = (
        f"https://uploads.github.com/repos/example/getbrolls/releases/{release['id']}/assets?name={source.name}"
        if release
        else None
    )
    if release is None or args[-1] != expected or sys.stdin.read().strip() != "Authorization: Bearer test-token":
        return _fail("upload with an invalid destination or authorization")
    if source.name == state.get("fail_upload"):
        return _fail(f"HTTP 502: upload of {source.name} interrupted")
    if source.name in release["assets"]:
        return _fail("the attached file already exists")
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


def _api(state: dict, args: list[str], path: Path) -> int:
    """Read the tag, or the release by its ID, and accept only the PATCH that publishes."""
    tag, *options = args
    root = f"repos/{os.environ['GITHUB_REPOSITORY']}"
    passed = f"branch=main&event=push&status=success&head_sha={os.environ['GITHUB_SHA']}"
    if options == [f"{root}/actions/workflows/test.yml/runs?{passed}", "--jq", ".total_count"]:
        sys.stdout.write(f"{state.get('tests_passed', 1)}\n")
        return 0
    if options == [f"{root}/git/ref/tags/{tag}", "--jq", ".object.sha"]:
        sys.stdout.write(state.get("sha", os.environ["GITHUB_SHA"]) + "\n")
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
        return _fail(f"unexpected API operation: {options}")
    sys.stdout.write(f"{release['tag']}\n{json.dumps(release['draft'])}\n")
    for name in release["assets"]:
        digest = hashlib.sha256((asset_dir(path, release) / name).read_bytes()).hexdigest()
        sys.stdout.write(f"sha256:{digest}  {name}\n")
    return 0


def _after_download(state: dict, release: dict, path: Path) -> None:
    """Simulate outside changes between the check of the bytes and the PATCH."""
    match state.get("after_download"):
        case "tag":
            state["sha"] = "b" * 40
        case "release":
            release["id"] += 1
        case "published":
            release["draft"] = False
        case "asset":
            (asset_dir(path, release) / release["assets"][0]).write_bytes(b"changed")


def main(argv: list[str]) -> int:
    """Run a gh or curl call against the saved state."""
    path = _state_path()
    state = load_state(path)
    if len(argv) < MIN_ARGS or not os.environ.get("GH_TOKEN"):
        return _fail(f"invalid command or no token: {argv}", 2)
    if argv[0] in ("api", "curl"):
        action = "upload" if argv[0] == "curl" else "edit" if "--method" in argv else "api"
        args = [os.environ.get("TAG", os.environ["GITHUB_REF_NAME"]), *argv[1:]]
    elif argv[0] == "release":
        action, args = argv[1], argv[2:]
    else:
        return _fail(f"command not supported by the fake gh: {argv}", 2)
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
    code = handler() if handler else _fail(f"action not supported by the fake gh: {action}", 2)
    if action == "download" and before and not code:
        _after_download(state, before, path)
    save_state(path, state)
    return code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
