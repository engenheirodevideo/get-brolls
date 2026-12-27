"""Guard: no CLI output carries a path of this machine outside the fields that the contract keeps absolute.

It runs the golden matrix (`fluxo` and `layout0`) and a matrix of the 2.6 commands (client, template,
`init`, components, analysis, script, export, plugins, profile, runtime), with refusals, in a closed
environment where the personal folder, `$GB_HOME`, the project and the temporary folder are sibling folders: none
inside another, so `~` hides nothing. The golden normalization replaces the run folder (in both
spellings, raw and escaped in JSON) with `<T>`; any `<T>` in stdout, stderr, a JSON field or a
line appended to a log is a path of the machine. Only the fields of `ALLOWED_FIELDS` and `ERROR_FIELDS` (data that the
machine uses and the contract lists: `docs/CLI_CONTRACT.md`, "No machine paths") may carry it.
"""

import hashlib
import json
import os
import re
import shutil
import sys
import tempfile
import unittest
import unittest.mock
import urllib.parse
from collections.abc import Set as AbstractSet
from pathlib import Path

import _golden
import _isolation  # noqa: F401  (import effect: sets GB_HOME)  # pylint: disable=unused-import
import test_sdk_install
import test_sdk_marketplace_client
from _media import synth_image
from _paths import CLI_ARGV, ROOT
from test_sdk_loader import MANIFEST

from getbrolls import labels, recipes

MACHINE = "<T>"
# The other marks of the golden normalization that stand for a path of this machine: the installation, the Python
# and the pinned tools. The one place where the installation may show is the program of a suggested command.
INSTALLED = ("<CODE>", "<PY>", "<FFMPEG>", "<FFPROBE>")
_PROGRAM = re.compile(r'<PYNAME> "<CODE>/scripts/gb\.py"')
# The commands of the message about a getbrolls.toml that is not trusted name the file, to run from any folder.
_TOML = re.compile(r"(profile --action (?:show|trust) --path )[^\s`]+/getbrolls\.toml(?=`)")

# The fields that stay absolute, exact per command (`stdout.json.` + path, `[]` in place of the indexes):
# the file or folder that the machine (or the person) opens or passes back, and what the person typed (the
# suggested command lines repeat the `--project`). It is the table of `docs/CLI_CONTRACT.md`
# ("Fields that stay absolute"): `test_the_allowlist_is_the_contract_table` ties one to the other.
ALLOWED_FIELDS = frozenset(
    {
        ("approve", "stdout.json.context_image_path"),
        ("approve", "stdout.json.full_preview_path"),
        ("approve", "stdout.json.local_path"),
        ("assets list", "stdout.json.assets[].path"),
        ("assets where", "stdout.json.path"),
        ("brief", "stdout.json.beats[].commands.inspect"),
        ("brief", "stdout.json.beats[].commands.preview"),
        ("brief", "stdout.json.beats[].commands.resolve"),
        ("brief", "stdout.json.beats[].commands.search"),
        ("brief", "stdout.json.brief"),
        ("browser-plan", "stdout.json.cwd"),
        ("browser-plan", "stdout.json.output"),
        ("client add", "stdout.json.client.root"),
        ("client list", "stdout.json.clients[].root"),
        ("client show", "stdout.json.client.root"),
        ("deliver", "stdout.json.delivery"),
        ("deliver", "stdout.json.readme"),
        ("doctor", "stdout.json.install.app_log"),
        ("doctor", "stdout.json.install.cli.argv[]"),
        ("doctor", "stdout.json.install.cli.command[]"),
        ("doctor", "stdout.json.install.data_root"),
        ("doctor", "stdout.json.install.env_file.ignored[]"),
        ("doctor", "stdout.json.install.env_file.path"),
        ("doctor", "stdout.json.install.env_file.searched[]"),
        ("doctor", "stdout.json.install.gb_home"),
        ("doctor", "stdout.json.install.package_dir"),
        ("doctor", "stdout.json.install.profile.path"),
        ("doctor", "stdout.json.install.profile.searched[]"),
        ("doctor", "stdout.json.install.profile.trust_file"),
        ("doctor", "stdout.json.install.profile.values.cache_dir.value"),
        ("doctor", "stdout.json.install.profile.values.home.value"),
        ("doctor", "stdout.json.install.profile.values.runtime_dir.value"),
        ("doctor", "stdout.json.install.profile.values.tools.ffmpeg.value"),
        ("doctor", "stdout.json.install.profile.values.tools.ffprobe.value"),
        ("doctor", "stdout.json.install.profile.values.tools.ytdlp.value"),
        ("doctor", "stdout.json.install.runtime.tools.path"),
        ("doctor", "stdout.json.install.runtime.venv.path"),
        ("doctor", "stdout.json.plugins[].origin.source"),
        ("doctor", "stdout.json.resolved.ffmpeg"),
        ("doctor", "stdout.json.resolved.ffprobe"),
        ("doctor", "stdout.json.resolved.yt-dlp"),
        ("doctor", "stdout.json.social.executable"),
        ("doctor", "stdout.json.summary.missing[].fix"),
        ("doctor", "stdout.json.summary.missing[].note"),
        ("doctor", "stdout.json.tool_paths.GB_FFMPEG_PATH"),
        ("doctor", "stdout.json.tool_paths.GB_FFPROBE_PATH"),
        ("doctor", "stdout.json.tool_paths.GB_YTDLP_PATH"),
        ("doctor", "stdout.json.venv.path"),
        ("doctor", "stdout.json.venv.python"),
        ("fetch", "stdout.json.context_image_path"),
        ("fetch", "stdout.json.full_preview_path"),
        ("fetch", "stdout.json.local_path"),
        ("import-review", "stdout.json.file"),
        ("import-review", "stdout.json.review"),
        ("init", "stdout.json.project"),
        ("init", "stdout.json.summary.do.command"),
        ("init-brief", "stdout.json.brief"),
        ("init-rules", "stdout.json.rules"),
        ("migrate plan", "stdout.json.project"),
        ("permit", "stdout.json.context_image_path"),
        ("permit", "stdout.json.full_preview_path"),
        ("permit", "stdout.json.local_path"),
        ("plugins marketplace-list", "stdout.json.marketplaces[].source"),
        ("plugins marketplace-remove", "stdout.json.marketplace.source"),
        ("plugins new", "stdout.json.created"),
        ("plugins new", "stdout.json.next"),
        ("plugins remove", "stdout.json.state.source.source"),
        ("preview", "stdout.json.context_image_path"),
        ("preview", "stdout.json.files.contact_sheet"),
        ("preview", "stdout.json.files.gif"),
        ("preview", "stdout.json.files.poster"),
        ("preview", "stdout.json.files.review"),
        ("preview", "stdout.json.files.scan"),
        ("preview", "stdout.json.full_preview_path"),
        ("preview", "stdout.json.local_path"),
        ("profile show", "stdout.json.env_file.ignored[]"),
        ("profile show", "stdout.json.env_file.path"),
        ("profile show", "stdout.json.env_file.searched[]"),
        ("profile show", "stdout.json.profile.message"),
        ("profile show", "stdout.json.profile.path"),
        ("profile show", "stdout.json.profile.searched[]"),
        ("profile show", "stdout.json.profile.trust_file"),
        ("profile show", "stdout.json.profile.values.cache_dir.value"),
        ("profile show", "stdout.json.profile.values.home.value"),
        ("profile show", "stdout.json.profile.values.runtime_dir.value"),
        ("profile show", "stdout.json.profile.values.tools.ffmpeg.value"),
        ("profile show", "stdout.json.profile.values.tools.ffprobe.value"),
        ("profile show", "stdout.json.profile.values.tools.ytdlp.value"),
        ("profile trust", "stdout.json.confirm.command"),
        ("profile trust", "stdout.json.path"),
        ("profile trust", "stdout.json.would_set.GB_CACHE_DIR"),
        ("profile trust", "stdout.json.would_set.GB_HOME"),
        ("profile trust", "stdout.json.would_set.GB_RUNTIME_DIR"),
        ("profile untrust", "stdout.json.path"),
        ("queue add", "stdout.json.queue"),
        ("queue mark", "stdout.json.queue"),
        ("queue next", "stdout.json.queue"),
        ("queue resume", "stdout.json.queue"),
        ("queue resume", "stdout.json.summary.do.command"),
        ("queue status", "stdout.json.queue"),
        ("recipe show", "stdout.json.path"),
        ("reject", "stdout.json.context_image_path"),
        ("reject", "stdout.json.full_preview_path"),
        ("reject", "stdout.json.local_path"),
        ("resolve", "stdout.json.context_image_path"),
        ("resolve", "stdout.json.full_preview_path"),
        ("resolve", "stdout.json.local_path"),
        ("review", "stdout.json.review"),
        ("roteiro check", "stdout.json.scenes[].components[].path"),
        ("roteiro new", "stdout.json.backup"),
        ("roteiro new", "stdout.json.roteiro"),
        ("roteiro new", "stdout.json.rules"),
        ("roteiro new", "stdout.json.summary.do.command"),
        ("rules", "stdout.json.sources.asset_types"),
        ("rules", "stdout.json.sources.blocked_domains"),
        ("rules", "stdout.json.sources.browser"),
        ("rules", "stdout.json.sources.copyright"),
        ("rules", "stdout.json.sources.editorial_rules"),
        ("rules", "stdout.json.sources.preferred_domains"),
        ("rules", "stdout.json.sources.preferred_providers"),
        ("rules", "stdout.json.sources.version"),
        ("rules", "stdout.json.sources.video_format"),
        ("serve", "stdout.json.executable"),
        ("serve", "stdout.json.log"),
        ("serve", "stdout.json.pid_file"),
        ("setup", "stdout.json.app_log"),
        ("setup", "stdout.json.gb_home"),
        ("setup", "stdout.json.runtime.tools.path"),
        ("setup", "stdout.json.runtime.venv.path"),
        ("setup", "stdout.json.steps[].commands[]"),
        ("setup", "stdout.json.steps[].found"),
        ("setup", "stdout.json.tools.in_use.executable"),
        ("setup", "stdout.json.tools.in_use.path"),
        ("setup", "stdout.json.tools.path"),
        ("setup", "stdout.json.tools.root"),
        ("setup", "stdout.json.venv.in_use.executable"),
        ("setup", "stdout.json.venv.in_use.path"),
        ("setup", "stdout.json.venv.path"),
        ("setup", "stdout.json.venv.root"),
        ("status", "stdout.json.log"),
        ("status", "stdout.json.project"),
        ("status", "stdout.json.review_page"),
        ("status", "stdout.json.summary.do.command"),
    }
)
# In the error of any command (`stderr.json.`): the diagnostics.jsonl and the getbrolls.log that kept the event.
ERROR_FIELDS = frozenset(
    {
        "log",
        "app_log",
    }
)
_TOKEN = re.compile(re.escape(MACHINE) + r"""[^\s'"`),;:\]}]*""")


def _typed_echo(text, argv):
    """Every machine path in `text` is exactly an argument that the person typed in this case."""
    tokens = [token.rstrip(".") for token in _TOKEN.findall(text)]
    return bool(tokens) and all(token in argv for token in tokens)


def command_of(record):
    """The command of a case, as the contract table writes it: `status`, `client add`, `queue next`…"""
    argv: list[str] = [str(arg) for arg in record.get("argv") or ()]
    if not argv:
        return ""
    if "--action" in argv[:-1]:
        return f"{argv[0]} {argv[argv.index('--action') + 1]}"
    return argv[0]


def allowed(command, where):
    """Is the place `where` (with indexes) a field that the contract keeps absolute for `command`?"""
    plain = re.sub(r"\[\d+\]", "[]", where)
    if plain.startswith("stderr.json.") and plain.removeprefix("stderr.json.") in ERROR_FIELDS:
        return True
    return (command, plain) in ALLOWED_FIELDS


def encoded_roots(tmp):
    """The forms of the run folder that the golden normalization does not replace with `<T>`: URL (with and without
    an encoded `/`, encoded twice, `file://`) and JSON with `\\/`, `\\\\/` and `\\u002f`, in both spellings; the
    comparison ignores case (a lowercase `%2f` counts too)."""
    real = os.path.realpath(tmp)
    forms = set()
    for spelling in (str(tmp), real, real.removeprefix("/private")):
        quoted = urllib.parse.quote(spelling, safe="")
        forms |= {urllib.parse.quote(spelling), quoted, urllib.parse.quote(quoted, safe="")}
        # A Windows folder has no `/`: the JSON that escapes the slash starts from the spelling with `/` (`as_posix`).
        forms |= {Path(spelling).as_posix().replace("/", sep) for sep in ("\\/", "\\\\/", "\\u002f")}
    forms.discard(str(tmp))
    forms.discard(real)
    return {form.lower() for form in forms}


def _leaks(text, argv, encoded):
    if MACHINE in text and not _typed_echo(text, argv):
        return True
    if any(mark in _PROGRAM.sub("", text) for mark in INSTALLED):
        return True
    seen = text.lower()
    return any(form in seen for form in encoded)


def _walk(value, where, record, encoded, found):
    """Adds to `found` each text of `value` with a machine path outside the allowed fields."""
    if allowed(command_of(record), where):
        return
    if isinstance(value, dict):
        for key, item in value.items():
            _walk(item, f"{where}.{key}", record, encoded, found)
    elif isinstance(value, list):
        for index, item in enumerate(value):
            _walk(item, f"{where}[{index}]", record, encoded, found)
    elif isinstance(value, str) and _leaks(_TOML.sub(r"\1", value), set(record.get("argv") or ()), encoded):
        found.append((where, value))


def machine_hits(record, encoded: AbstractSet[str] = frozenset()):
    """`(case, where, text)` of each machine path outside the allowed fields in a golden record.

    `encoded` holds the encoded forms of the run folder (`encoded_roots`), searched for in every text."""
    found = []
    argv = set(record.get("argv") or ())
    for stream in ("stdout", "stderr"):
        _walk(record[stream], stream, record, encoded, found)
    for log, lines in record["appends"].items():
        found += [(f"log {Path(log).name}", line) for line in lines if _leaks(line, argv, encoded)]
    return [(record["case"], where, text[:300]) for where, text in found]


def extra_cases(tmp, state):
    """The 2.6 matrix; `state` has the JSON answer of each case that already ran, for a case that confirms it."""
    work = tmp / "work"
    yield from _project_cases(tmp)
    yield from _media_cases(work, state)
    yield from _setup_cases()
    yield from _profile_cases(work)
    yield from _plugin_cases(work, state)
    if shutil.which("git"):
        yield from _marketplace_cases(work, state)


def _project_cases(tmp):
    """Commands of 2.6, with refusals, in a layout 1 project and in a client folder."""
    work = tmp / "work"
    p, v2, clients_root = str(work / "proj"), str(work / "v2"), str(work / "Clients")
    yield "capabilities", ["capabilities"], {}
    yield "setup_where", ["setup", "--where"], {"bare": True}
    yield "profile_show", ["profile", "--action", "show", "--json"], {}
    yield "client_add", ["client", "--action", "add", "--slug", "acme", "--root", clients_root], {}
    yield "client_add_again", ["client", "--action", "add", "--slug", "acme", "--root", clients_root], {}
    yield "client_list", ["client", "--action", "list"], {}
    yield "client_show", ["client", "--action", "show", "--slug", "acme"], {}
    yield "init", ["init", "--project", v2, "--client", "acme"], {}
    yield "init_again", ["init", "--project", v2, "--client", "acme"], {}
    yield "status_v2", ["status", "--project", v2], {}
    yield "roteiro_new", ["roteiro", "--action", "new", "--genero", "reels", "--tema", "Test", "--project", v2], {}
    yield "roteiro_check", ["roteiro", "--action", "check", "--project", v2], {}
    yield "roteiro_plan", ["roteiro", "--action", "plan", "--project", v2], {}
    yield "assets_list", ["assets", "--action", "list", "--project", v2], {}
    yield "assets_where_logo", ["assets", "--action", "where", "--kind", "marca", "--name", "logo", "--project", v2], {}
    yield "assets_where", ["assets", "--action", "where", "--kind", "sfx", "--name", "whoosh", "--project", v2], {}
    # The queue stopped and resumed: `--expect` is the `at` that `status` showed, read from disk between the cases.
    q = str(work / "qproj")
    yield "queue_add_q", ["queue", "--action", "add", "--provider", "instagram", *REELS, "--project", q], {}
    yield "queue_next_q", ["queue", "--action", "next", "--project", q], {}
    yield (
        "queue_mark_q",
        ["queue", "--action", "mark", "--id", "instagram:ABC123xyz", "--failed", "--reason", "login", "--project", q],
        {},
    )
    yield "queue_next_stopped_q", ["queue", "--action", "next", "--project", q], {}
    yield "queue_status_stopped_q", ["queue", "--action", "status", "--project", q], {}
    stopped_at = json.loads((work / "qproj" / "work" / "queue.json").read_text(encoding="utf-8"))["providers"][
        "instagram"
    ]["stopped"]["at"]
    yield (
        "queue_resume_q",
        [
            *("queue", "--action", "resume", "--provider", "instagram", "--by", "reviewer"),
            *("--phrase", "signed in again", "--expect", stopped_at, "--project", q),
        ],
        {},
    )
    yield "analysis_register", ["analysis", "--action", "register", "--path", "aroll/c01.mp4", "--project", v2], {}
    # A tool that fails and says the path on stderr (ffprobe on broken media): the error carries the label.
    yield "resolve_broken_media", ["resolve", "--file", "v2/aroll/broken.mp4", "--project", v2], {}
    yield "analysis_list", ["analysis", "--action", "list", "--project", v2], {}
    yield "analysis_check", ["analysis", "--action", "check", "--project", v2], {}
    yield "template_freeze", ["template", "--action", "freeze", "--from", v2, "--slug", "reels-acme"], {}
    yield "recipe_list", ["recipe", "--action", "list"], {}
    yield "recipe_show", ["recipe", "--action", "show", "--ref", REF], {}
    # `init --recipe`: with `--project` (the suggested command repeats what the person typed) and `--client --slug`.
    yield (
        "init_recipe_project",
        ["init", "--recipe", REF, "--client", "acme", "--project", str(work / "v4"), "--tema", "T"],
        {},
    )
    yield (
        "init_recipe_slug",
        ["init", "--recipe", "reels-acme@1", "--client", "acme", "--slug", "rx", "--tema", "T"],
        {},
    )
    yield "export_dry", ["export", "--to", "my_exporter", "--dry-run", "--project", v2], {}
    yield "migrate_plan", ["migrate", "--action", "plan", "--project", p], {}
    yield "plugins_list", ["plugins", "--action", "list"], {}
    yield "plugins_missing", ["plugins", "--action", "install", "--source", str(work / "no-plugin")], {}
    yield "x_list", ["x", "--list"], {}
    yield "status_missing_v3", ["status", "--project", str(work / "v3")], {}
    # `--project` with `~` (the personal folder of the run): the refusal returns `~/…` as typed, never the folder.
    yield "status_tilde", ["status", "--project", "~/no-project"], {}
    yield "review_tilde", ["review", "--project", "~/no-project"], {}
    yield "assets_ambiguous", ["assets", "--action", "where", "--kind", "marca", "--name", "logo", "--project", v2], {}
    yield "roteiro_check_ambiguous", ["roteiro", "--action", "check", "--project", v2], {}


def _media_cases(work, state):
    """A shot with a context image and a finished composition, its scan, the script made again and the server."""
    v2, media = str(work / "v2"), str(work / "media" / "original.mp4")
    still = str(work / "media" / "presenter.png")
    yield (
        "resolve_with_context",
        [*("resolve", "--file", media, "--context-image", still, "--full-preview-file", media), "--project", v2],
        {},
    )
    cand = ["--candidate", state["resolve_with_context"]["id"], "--project", v2]
    yield "preview_scan", ["preview", *cand, "--scan"], {}
    yield "inspect_context", ["inspect", *cand], {}
    by = ("--by", "reviewer", "--channel", "chat", "--statement", "ok")
    yield "preview_context", ["preview", *cand, "--start", "0.5", "--end", "1.5"], {}
    yield "approve_context", ["approve", *cand, *by], {}
    yield "permit_context", ["permit", *cand, "--evidence", "made for this test"], {}
    yield "fetch_context", ["fetch", *cand], {}
    yield "status_context", ["status", "--project", v2], {}
    yield "deliver_context", ["deliver", "--project", v2], {}
    yield "reject_context", ["reject", *cand, "--reason", "another shot"], {}
    yield "roteiro_new_force", ["roteiro", "--action", "new", "--force", *ROTEIRO, "--project", v2], {}
    yield "review_v2", ["review", "--project", v2], {}
    yield "serve_background", ["serve", "--background", "--project", v2], {}
    yield "serve_again", ["serve", "--background", "--project", v2], {}
    yield "serve_stop", ["serve", "--stop", "--project", v2], {}
    yield "serve_stop_again", ["serve", "--stop", "--project", v2], {}


def _setup_cases():
    yield "doctor_pinned", ["doctor"], {}
    yield "setup_where_pinned", ["setup", "--where"], {}
    yield "setup_check", ["setup", "--check"], {}
    yield "setup_check_bare", ["setup", "--check"], {"bare": True}


def _profile_cases(work):
    """The `getbrolls.toml` of the current folder, which names its own folders, before and after the trust."""
    env = {"env": {"GB_PROFILE": ""}}
    yield "profile_show_untrusted", ["profile", "--action", "show"], env
    yield "doctor_untrusted", ["doctor"], env
    yield "status_untrusted", ["status", "--project", str(work / "v2")], env
    yield "profile_trust", ["profile", "--action", "trust"], env
    sha = hashlib.sha256((work / "getbrolls.toml").read_bytes()).hexdigest()
    yield "profile_trust_yes", ["profile", "--action", "trust", "--yes", "--expect", sha], env
    yield "profile_show_trusted", ["profile", "--action", "show"], env
    yield "doctor_trusted", ["doctor"], env
    yield "profile_untrust", ["profile", "--action", "untrust"], env


def _confirmed(argv, preview):
    """`argv` with the confirmation of the content that its preview showed."""
    return [*argv, "--yes", "--expect", preview.get("expect") or preview["plugin"]["sha256"]]


def _plugin_cases(work, state):
    """A plugin made, checked, installed from its folder, listed and removed."""
    made = work / "made"
    yield "plugins_new", ["plugins", "--action", "new", "--kind", "command", "--id", "my_plug", "--path", str(made)], {}
    yield "plugins_check", ["plugins", "--action", "check", "--path", str(made / "my_plug")], {}
    install = ["plugins", "--action", "install", "--source", str(made / "my_plug")]
    yield "plugins_install", install, {}
    yield "plugins_install_yes", _confirmed(install, state["plugins_install"]), {}
    yield "plugins_list_installed", ["plugins", "--action", "list"], {}
    yield "x_list_installed", ["x", "--list"], {}
    yield "plugins_disable", ["plugins", "--action", "disable", "--id", "my_plug"], {}
    remove = ["plugins", "--action", "remove", "--id", "my_plug"]
    yield "plugins_remove", remove, {}
    yield "plugins_remove_yes", [*remove, "--yes"], {}


def _marketplace_cases(work, state):
    """A marketplace in a git repository of this machine: pinned, searched, its plugin installed and updated."""
    env = {"env": {"PATH": os.environ["PATH"]}}
    source = str(marketplace_repo(work / "index_repo"))
    yield "marketplace_add", ["plugins", "--action", "marketplace-add", "--source", source], env
    yield "marketplace_list", ["plugins", "--action", "marketplace-list"], env
    yield "marketplace_search", ["plugins", "--action", "search", "--query", "demo"], env
    install = ["plugins", "--action", "install", "--id", "demo@example"]
    yield "marketplace_install", install, env
    yield "marketplace_install_yes", _confirmed(install, state["marketplace_install"]), env
    yield "plugins_list_marketplace", ["plugins", "--action", "list"], env
    yield "plugins_update", ["plugins", "--action", "update", "--id", "demo"], env
    yield "plugins_update_all", ["plugins", "--action", "update", "--all"], env
    yield "capabilities_marketplace", ["capabilities"], env
    yield "doctor_marketplace", ["doctor"], env
    yield "marketplace_update", ["plugins", "--action", "marketplace-update"], env
    remove = ["plugins", "--action", "marketplace-remove", "--marketplace", "example"]
    yield "marketplace_remove", remove, env
    yield "plugins_remove_demo", ["plugins", "--action", "remove", "--id", "demo"], env


def marketplace_repo(repo):
    """An index repository with the plugin `demo`, as the marketplace tests build it."""
    test_sdk_install.write_plugin(repo / "plugins" / "demo", MANIFEST)
    test_sdk_install.git(repo, "init", "--quiet")
    for step in ("plugin", "index"):
        if step == "index":
            entry = test_sdk_marketplace_client.build_entry(repo, test_sdk_install.head(repo))
            test_sdk_marketplace_client.write_index(repo, "example", [entry])
        test_sdk_install.git(repo, "add", ".")
        test_sdk_install.git(repo, "commit", "--quiet", "-m", step)
    return repo


ROTEIRO = ("--genero", "reels", "--tema", "Test")
REF = "cat:getbrolls/recipe/acme.reels-acme@1"
PROFILE = """home = "gb"
cache_dir = "cache"
runtime_dir = "runtime"
plugins = ["not_there"]
"""
REELS = ("https://www.instagram.com/reel/ABC123xyz/", "https://www.instagram.com/reel/DEF456uvw/")


def prepare_extra(tmp):
    """What the 2.6 matrix finds on disk: the clients folder, the duplicate logo of the client and a media file."""
    work = tmp / "work"
    (work / "proj").mkdir(parents=True, exist_ok=True)
    (work / "Clients").mkdir(parents=True, exist_ok=True)
    (work / "media").mkdir(parents=True, exist_ok=True)
    (work / "no-plugin").mkdir(parents=True, exist_ok=True)
    (work / "made").mkdir(parents=True, exist_ok=True)
    (work / "getbrolls.toml").write_text(PROFILE, encoding="utf-8")  # read only by the cases with `GB_PROFILE` empty
    shutil.copy2(_golden.MEDIA, work / "media" / "original.mp4")
    synth_image(work / "media" / "presenter.png")


def _seal_recipe(tmp):
    """The recipe `reels-acme` of the client `acme`, sealed from the project `v2` (which already has the script)."""
    with unittest.mock.patch.dict(os.environ, {"GB_HOME": str(tmp / "gbhome")}):
        recipes.seal_project(tmp / "work" / "v2", "reels-acme", client="acme", title="Reels")


def after_case(tmp, case):
    """Prepares the disk between cases: the A-ROLL media and the client's logo after `init`; at the end, a
    second logo, which makes the name ambiguous."""
    marca = tmp / "work" / "Clients" / "acme" / "assets" / "marca"
    if case == "init":
        v2 = tmp / "work" / "v2"
        (v2 / "aroll").mkdir(parents=True, exist_ok=True)
        shutil.copy2(_golden.MEDIA, v2 / "aroll" / "c01.mp4")
        (v2 / "aroll" / "broken.mp4").write_bytes(b"this is not an mp4")
        (marca / "logo.svg").write_bytes(b"<svg/>")
    if case == "roteiro_new":
        _seal_recipe(tmp)
    if case == "status_missing_v3":
        (marca / "logo.png").write_bytes(b"png")


def record_extra(tmp):
    prepare_extra(tmp)
    _golden.plant_log_salt(tmp / "gbhome")
    executables = {"<PY>": sys.executable, "<FFMPEG>": _golden.ffmpeg_pin(tmp), "<FFPROBE>": shutil.which("ffprobe")}
    roots = _golden.Roots(tmp, ROOT, executables)
    run = _golden.Run(
        list(CLI_ARGV), tmp, _golden.Normalizer(roots, _golden.version_of(ROOT), today=_golden.run_date(tmp))
    )
    records, state = [], {}
    for case, argv, options in extra_cases(tmp, state):
        records.append(_golden._record_case(run, case, argv, options))  # pylint: disable=protected-access
        state[case] = (records[-1]["stdout"] or {}).get("json") or {}
        after_case(tmp, case)
    return records


class NoMachinePathTests(unittest.TestCase):
    maxDiff = None

    def run_dir(self):
        raw = tempfile.mkdtemp(prefix="gb-guard-")
        self.addCleanup(shutil.rmtree, raw, ignore_errors=True)
        tmp = Path(raw)
        # The roots of the run are siblings: none inside another, nor inside its temporary folder.
        for name in ("userhome", "gbhome", "tmp", "work"):
            (tmp / name).mkdir(parents=True, exist_ok=True)
        return tmp

    def assert_clean(self, records, tmp):
        encoded = encoded_roots(tmp)
        hits = [hit for record in records for hit in machine_hits(record, encoded)]
        self.assertEqual([], hits, "\n".join(f"{case} | {where} | {text}" for case, where, text in hits))

    def test_the_golden_matrix_leaks_no_machine_path(self):
        for scenario in ("fluxo", "layout0"):
            with self.subTest(scenario=scenario):
                tmp = self.run_dir()
                self.assert_clean(_golden.record_scenario(list(CLI_ARGV), ROOT, scenario, tmp), tmp)

    def test_the_2_6_matrix_leaks_no_machine_path(self):
        tmp = self.run_dir()
        records = record_extra(tmp)
        # The matrix really runs: the client, the project and the template exist at the end.
        self.assertTrue((tmp / "work" / "Clients" / "acme" / "client.json").is_file())
        self.assertTrue((tmp / "work" / "v2" / "project.json").is_file())
        self.assert_clean(records, tmp)

    def test_the_allowlist_is_the_contract_table(self):
        # The guard lets no field through that the contract does not list: adding `message` or `warnings` here without
        # changing the table of docs/CLI_CONTRACT.md (and the contract with the person) fails.
        text = (ROOT / "docs" / "CLI_CONTRACT.md").read_text(encoding="utf-8")
        table = text.split("<!-- absolute-fields -->", 1)[1].split("<!-- /absolute-fields -->", 1)[0]
        fields, errors = set(), set()
        for line in table.splitlines()[3:]:
            command, cells = (cell.strip() for cell in line.strip("|").split("|"))
            names = re.findall(r"`([^`]+)`", cells)
            if command == "any command, on error":
                errors |= {name.removeprefix("stderr.") for name in names}
            else:
                fields |= {(command.strip("`"), "stdout.json." + name) for name in names}
        self.assertEqual(set(ERROR_FIELDS), errors)
        self.assertEqual(set(ALLOWED_FIELDS), fields)

    def test_the_guard_sees_a_machine_path_in_a_message(self):
        record = {
            "case": "probe",
            "argv": ["status"],
            "stdout": {"json": {"summary": {"line": f"Wrote to {MACHINE}/work/proj/x."}, "project": f"{MACHINE}/p"}},
            "stderr": {"text": [f"warning: {MACHINE}/gbhome/plugins.json"]},
            "appends": {"work/proj/brolls/getbrolls.log": [f"level=INFO event=x note={MACHINE}/y"]},
        }
        self.assertEqual(
            ["stdout.json.summary.line", "stderr.text[0]", "log getbrolls.log"],
            [where for _, where, _ in machine_hits(record)],
        )

    def test_the_guard_sees_an_encoded_run_folder(self):
        tmp = self.run_dir()
        quoted = urllib.parse.quote(str(tmp / "work"), safe="")
        record = {
            "case": "probe",
            "stdout": {"json": {"q": f"a={quoted}", "url": f"file://{MACHINE}/work/x"}},
            "stderr": {"json": {"error": tmp.as_posix().replace("/", "\\/") + "\\/x"}},
            "appends": {},
        }
        self.assertEqual(
            ["stdout.json.q", "stdout.json.url", "stderr.json.error"],
            [where for _, where, _ in machine_hits(record, encoded_roots(tmp))],
        )


class FreeTextPathTests(unittest.TestCase):
    """Free text (message, log line, diagnostics.jsonl): a path outside every known folder becomes only the
    hash of the name, with a space in the name, on Windows, encoded, glued to an option or in brackets. These
    tests use only strings, so they run on any system."""

    HASH = re.escape(labels.OUTSIDE) + r"/#[0-9a-f]{8}"

    def assert_hidden(self, text, pattern, *gone):
        for run in (labels.outside, labels.for_log):
            with self.subTest(run=run.__name__, text=text):
                shown = run(text)
                self.assertRegex(shown, pattern)
                for word in gone:
                    self.assertNotIn(word, shown)

    def test_a_path_with_spaces_goes_whole(self):
        for text, tail, gone in (
            ("/Volumes/Disk 1/x.mp4", r"\.mp4", ("Disk", "x.mp4")),
            ("/Volumes/person/Meus Vídeos/c.mp4", r"\.mp4", ("Meus", "Vídeos", "person")),
            ("/Volumes/External/another area/none.json", r"\.json", ("another", "area", "none")),
            ("/Volumes/External/My final video.mp4", r"\.mp4", ("My", "final")),
        ):
            self.assert_hidden(text, "^" + self.HASH + tail + "$", *gone)
            # The text after the path goes with it: the extension is no longer the end of the name.
            self.assert_hidden(f"failed at {text} again", "^failed at " + self.HASH + "$", *gone, "again")
            self.assert_hidden(f"'{text}'", "^'" + self.HASH + tail + "'$", *gone)
            self.assert_hidden(f"[Errno 2] No such file or directory: '{text}'", ": '" + self.HASH + tail + "'$", *gone)

    def test_the_text_after_an_unanchored_path_goes_with_it(self):
        # The old contract kept the prose after a path (up to six words were guessed to belong to the name). The
        # name of a path outside every folder is not known, so the path now runs to the end of its line: losing
        # the prose is accepted, leaking a part of the path is not.
        for text, head in (
            ("failed at /Volumes/External/folder because the disk filled", "failed at "),
            ("failed at /Volumes/External/folder, and other/or this", "failed at "),
            ("failed at /Volumes/External/a.mp4 não achei", "failed at "),
            ("failed at /Volumes/External/folder. See more/below", "failed at "),
            ("failed at /Volumes/External/folder (again) ok", "failed at "),
        ):
            self.assert_hidden(text, "^" + re.escape(head) + self.HASH + r"(?:\.[a-z0-9]+)?$", "External", "ok")

    def test_the_prose_before_and_the_next_line_stay(self):
        for run in (labels.outside, labels.for_log):
            with self.subTest(run=run.__name__):
                shown = run("Error: copying /Volumes/External/My Videos/a b.mp4 failed\nsecond line /tmp-x")
                self.assertRegex(shown, "^Error: copying " + self.HASH + r"(?:\.[a-z0-9]+)?\nsecond line /tmp-x$")

    def test_no_part_of_an_unanchored_path_leaks(self):
        nbsp, em_space = "\u00a0", "\u2003"
        for text, head, tail in (
            ("/Volumes/person/My Videos/clip final.mp4 failed", "", ""),
            ("C:\\Users\\person\\My Videos\\a b.mp4", "", ""),
            ("/Volumes/person/A/B C/D E F.mp4", "", ""),
            ("Folder /Volumes/person/My Videos does not exist", "Folder ", ""),
            ("/Volumes/person/a b c d e f g h i.mp4", "", ""),
            (f"/Volumes/person/My{nbsp}Videos/clip{em_space}final.mp4", "", ""),
            (f"error in /Volumes/person/a{em_space}b/c d{nbsp}e.mp4 failed", "error in ", ""),
            ("'/Volumes/person/It\\'s mine/a.mp4'", "'", "'"),
            ('"/Volumes/person/it\\"s mine/a.mp4" after', '"', '" after'),
            ('{"p": "/Volumes/person/it\\"s mine/a.mp4"}', '{"p": "', '"}'),
            ("'/Volumes/person/a b/c.mp4 failed", "'", ""),
            ("(/Volumes/person/a (1) b.mp4) after", "(", ") after"),
            ("[/Volumes/person/My Videos/a.mp4], after", "[", "], after"),
            ("\u201c/Volumes/person/My Videos/a.mp4\u201d end", "\u201c", "\u201d end"),
            ("\\Users\\person\\a.mp4", "", ""),
            ("error in \\Users\\person\\My Videos\\a b.mp4 failed", "error in ", ""),
            ("'\\Users\\person\\My Videos\\a b.mp4'", "'", "'"),
            ("file:///Volumes/person/My Videos/a b.mp4 failed", "", ""),
            ("-i /Volumes/person/My Videos/a.mov -o /Volumes/person/out dir/b.mp4", "-i ", ""),
        ):
            for run in (labels.outside, labels.for_log, lambda value: labels.message_of(ValueError(value))):
                with self.subTest(text=text):
                    shown = run(text)
                    pattern = "^" + re.escape(head) + self.HASH + r"(?:\.[a-z0-9]+)?" + re.escape(tail) + "$"
                    self.assertRegex(shown, pattern)
                    for word in ("person", "My", "Videos", "clip", "final", "mine", "Volumes", "failed", "(1)"):
                        self.assertNotIn(word, shown)

    def test_a_single_backslash_needs_two_names_to_be_a_path(self):
        for kept in (
            "a regex \\n\\d+ and \\w+\\.mp4 stays",
            "text \\u00e9\\u00e3 and \\x1b\\x00 end",
            "line\\nwith\\tescapes",
            "\\Users alone",
        ):
            with self.subTest(kept=kept):
                self.assertEqual(kept, labels.outside(kept))

    def test_a_path_from_an_os_error_goes_by_its_own_name(self):
        name = "/Volumes/External/o'brien area/x.json"
        typed = tempfile.gettempdir()
        for exc, project in (
            (FileNotFoundError(2, "No such file or directory", name), None),
            (OSError(18, "Invalid cross-device link", name, None, "/Volumes/Other disk/y z.json"), None),
            (FileNotFoundError(2, "No such file or directory", name), typed),  # a typed project elsewhere
        ):
            with self.subTest(exc=repr(exc), project=project):
                if project is not None:
                    labels.note_typed_project(project, project)
                    self.addCleanup(labels.forget_typed_project)
                out = labels.message_of(exc)
                for word in ("External", "brien", "Other", "disk", "x.json", "y z"):
                    self.assertNotIn(word, out)
                self.assertRegex(out, self.HASH)

    def test_windows_paths_go_with_every_prefix(self):
        for text, gone in (
            ("C:\\Users\\person\\a.mp4", ("person",)),
            ("c:/Volumes/person/a.mp4", ("person",)),
            ("\\\\server\\data\\a.mp4", ("server", "data")),
            ("\\\\?\\C:\\Users\\person\\a.mp4", ("person", "Users")),
            ("\\\\?\\UNC\\server\\data\\a.mp4", ("server", "data")),
            ("\\\\.\\C:\\Users\\person\\a.mp4", ("person",)),
            ("C:\\Users\\person\\Meus Vídeos\\c.mp4", ("person", "Meus", "Vídeos")),
            ("\\\\?\\C:\\Users\\person\\My Videos\\c.mp4", ("person", "My", "Videos")),
        ):
            self.assert_hidden(text, "^" + self.HASH + r"\.mp4$", *gone)
            self.assert_hidden(f"error in {text}.", "^error in " + self.HASH + r"\.mp4\.$", *gone)

    def test_an_encoded_path_goes_whole(self):
        for text, tail, gone in (
            ("%2FUsers%2Fperson%2Fa.mp4", "$", ("person", "Users")),
            ("%2fvolumes%2fExternal%2fx%20y.mp4&b=1", "&b=1$", ("External", "x%20y")),
            ("a=%2FUsers%2Fperson%2Fa.mp4", "$", ("person",)),
            ("%252FUsers%252Fperson%252Fa.mp4", "$", ("person",)),
            ("C%3A%5CUsers%5Cperson%5Ca.mp4", "$", ("person",)),
            ("%5C%5Cserver%5Cdata%5Ca.mp4", "$", ("server",)),
        ):
            self.assert_hidden(text, self.HASH + r"\.mp4" + tail, *gone)
        for kept in ("a%2Fb", "x=1%2F2", "https://h/a%2Fb/c", "100%25"):
            self.assertEqual(kept, labels.outside(kept))

    def test_a_root_in_any_case_goes_on_every_system(self):
        # The text comes from anywhere (encoded URL, Windows, log of another machine), not only from this disk:
        # the known roots count in any case, whether or not the disk tells `Users` from `USERS`.
        for caseless in (False, True):
            with self.subTest(caseless=caseless), unittest.mock.patch.object(labels._paths, "_CASELESS", caseless):  # pylint: disable=protected-access
                labels._roots.cache_clear()  # pylint: disable=protected-access
                self.addCleanup(labels._roots.cache_clear)  # pylint: disable=protected-access
                for text in (
                    "/volumes/External/x.mp4",
                    "/VOLUMES/External/x.mp4",
                    "/USERS/person/a.mp4",
                    "/uSeRs/person/a.mp4",
                    "%2fvolumes%2fExternal%2fx.mp4",
                    "%2FUSERS%2Fperson%2Fa.mp4",
                    "C%3A%5Cusers%5Cperson%5Ca.mp4",
                ):
                    self.assert_hidden(text, "^" + self.HASH + r"\.mp4$", "person", "External", "USERS", "volumes")
                for kept in ("a%2Fb", "x=1%2F2", "https://h/a%2Fb/c", "100%25", "/v1/search", "/review/save"):
                    self.assertEqual(kept, labels.outside(kept))

    def test_a_path_glued_to_an_option_goes(self):
        for text, head in (
            ("-o/Volumes/person/a.mp4", "-o"),
            ("ffmpeg -i/Volumes/person/a.mp4", "ffmpeg -i"),
            ("--out=/Volumes/person/a.mp4", "--out="),
            ("-o=/Volumes/person/a.mp4", "-o="),
            ("x=/Volumes/person/a.mp4", "x="),
            ("-oC:\\Users\\person\\a.mp4", "-o"),
        ):
            self.assert_hidden(text, "^" + re.escape(head) + self.HASH + r"\.mp4$", "person")
        for kept in (
            "ssh://u@h/Volumes/person/a.mp4",
            "https://h/Volumes/person/a.mp4",
            "see ftp://h/Volumes/x/y",
            "a-o/Volumes/x/y",
        ):
            self.assertEqual(kept, labels.outside(kept))

    def test_a_closing_mark_after_a_path_stays_out_of_the_name(self):
        for text, head, tail in (
            ("[/Volumes/person/a.mp4]", "[", "]"),
            ("(/Volumes/person/a.mp4)", "(", ")"),
            ("{/Volumes/person/a.mp4}", "{", "}"),
            ("(/Volumes/person/a.mp4);", "(", ");"),
            ("/Volumes/person/a.mp4,", "", ","),
            ("/Volumes/person/a.mp4;", "", ";"),
            ("/Volumes/person/a.mp4:", "", ":"),
            ("'/Volumes/person/a.mp4'", "'", "'"),
            ('"/Volumes/person/a.mp4"', '"', '"'),
            ("[/Volumes/person/Meus Vídeos/a.mp4]", "[", "]"),
            ("\u201c/Volumes/person/My Videos/a.mp4\u201d", "\u201c", "\u201d"),
            ("\u2018/Volumes/person/a.mp4\u2019", "\u2018", "\u2019"),
        ):
            self.assert_hidden(text, "^" + re.escape(head) + self.HASH + r"\.mp4" + re.escape(tail) + "$", "person")

    def test_a_climb_out_of_a_label_is_an_unanchored_path(self):
        # The `..` leaves the folder the label stands for: what follows is the name of another folder.
        for text in (
            "<project>/../Reserved Clients/film.mp4",
            "<client>/folder/../../Other Person/film.mp4",
            "~/../Other Person/film.mp4",
            "$TMPDIR/../Reserved/a.mp4",
            "$GB_HOME/../Reserved/a.mp4",
        ):
            self.assert_hidden(text, "^" + self.HASH + r"\.mp4$", "Reserved", "Other", "Person", "Clients")
            self.assert_hidden(
                f"failed at {text}: no access", "^failed at " + self.HASH + r"\.mp4: no access$", "Reserved"
            )
        for kept in ("<project>/../", "<project>/a/../b/y.mp4", "~/a/b/../c.mp4", "<project>/./y.mp4"):
            with self.subTest(kept=kept):
                self.assertEqual(kept, labels.outside(kept))

    def test_the_reason_after_a_path_stays(self):
        for text, reason in (
            (
                "/Volumes/Disk/in.mp4: Invalid data found when processing input",
                "Invalid data found when processing input",
            ),
            ("Unable to open /Volumes/person/cookies.txt: Permission denied", "Permission denied"),
            ("error /Volumes/Disk/My Videos/a b.mp4:\tpermissão negada", "permissão negada"),
        ):
            for run in (labels.outside, labels.for_log, lambda value: labels.message_of(ValueError(value))):
                with self.subTest(text=text):
                    shown = run(text)
                    self.assertRegex(shown, r":\s" + re.escape(reason) + "$")
                    for word in ("Disk", "person", "cookies", "My", "in.mp4"):
                        self.assertNotIn(word, shown)
        # A drive letter is not a colon followed by a blank, and a colon without a blank is part of the name.
        self.assert_hidden("C:\\Users\\person\\a.mp4", "^" + self.HASH + r"\.mp4$", "person")
        self.assert_hidden("/Volumes/person/a:b.mp4 failed", "^" + self.HASH + "$", "person", "failed")

    def test_a_credential_after_the_path_goes_even_when_the_text_was_not_redacted(self):
        # The path now ends at `: `, so what follows it is no longer swallowed with it.
        for text in (
            "/Volumes/person/a b.mp4: password=hunter2 failed",
            "/Volumes/person/a b.mp4: senha: abc123",
            "error in /Volumes/person/a.mp4: token: abcdefghijkl",
        ):
            for run in (labels.outside, labels.for_log, labels.text):
                with self.subTest(text=text, run=run.__name__):
                    shown = run(text)
                    for word in ("hunter2", "abc123", "abcdefghijkl"):
                        self.assertNotIn(word, shown)

    def test_an_unanchored_path_after_a_colon_goes(self):
        for text, head in (
            ("PATH=/usr/bin:/Volumes/person/bin", "PATH="),
            ("PATH=/bin:/Volumes/person/bin", "PATH=/bin:"),
            ("path:/Volumes/person/a b.mp4", "path:"),
            ("error:/Volumes/person/a.mp4", "error:"),
            ("FILE:///Volumes/person/a.mp4", ""),
            ("File://localhost/Volumes/person/a.mp4", ""),
            ('{"p": "\\/Users\\/person\\/a.mp4"}', '{"p": "'),
            ("//server/data/a.mp4", ""),
            ("..\\..\\Users\\person\\a.mp4", ""),
            ("../../Volumes/person/a.mp4", ""),
        ):
            pattern = "^" + re.escape(head) + self.HASH + r"(?:\.[a-z0-9]+)?(?:\"\})?$"
            self.assert_hidden(text, pattern, "person", "server", "data")
        for kept in ("https://h/data/a.mp4", "https://h:80/Volumes/x/y", "// a comment", "a//b/c"):
            with self.subTest(kept=kept):
                self.assertEqual(kept, labels.outside(kept))

    def test_an_encoded_path_is_decoded_until_it_is_stable(self):
        text = "/Volumes/person/a.mp4"
        for depth in range(1, 9):
            encoded = text
            for _round in range(depth):
                encoded = urllib.parse.quote(encoded, safe="")
            with self.subTest(depth=depth):
                self.assert_hidden(encoded, "^" + self.HASH + r"\.mp4$", "person")
        # Past the cap it is left as it is, in bounded time.
        encoded = text
        for _round in range(12):
            encoded = urllib.parse.quote(encoded, safe="")
        self.assertNotIn("Volumes/person", labels.outside(encoded))

    def test_a_rename_error_hides_both_names_whole(self):
        first, second = "/Volumes/External/person/a.mp4", "/Volumes/External/person/a.mp42"
        for exc in (
            OSError(18, "Invalid cross-device link", first, None, second),
            OSError(18, "Invalid cross-device link", second, None, first),
        ):
            with self.subTest(exc=repr(exc)):
                out = labels.message_of(exc)
                self.assertEqual(2, len(re.findall(self.HASH, out)), out)
                for word in ("External", "person", "mp42"):
                    self.assertNotIn(word, out)

    def test_the_other_line_terminators_end_a_path(self):
        for end in ("\r", "\x0b", "\x0c", "\x1c", "\x1d", "\x1e", "\x85", "\u2028", "\u2029"):
            with self.subTest(end=repr(end)):
                pattern = "^at " + self.HASH + r"(?:\.[a-z0-9]+)?" + re.escape(end) + "second line$"
                self.assert_hidden(f"at /Volumes/person/a b.mp4 failed{end}second line", pattern, "person", "failed")

    def test_a_multi_word_first_folder_of_a_backslash_root_is_a_path(self):
        for text in ("\\Documents and Settings\\Review Team\\a.mp4", "\\Arquivos de Programas\\Review\\a.mp4"):
            self.assert_hidden(text, "^" + self.HASH + r"\.mp4$", "Documents", "Review", "Settings")
        self.assertEqual("a \\one two three four five\\x", labels.outside("a \\one two three four five\\x"))

    def test_a_backtick_closes_a_quoted_path(self):
        self.assert_hidden("`/Volumes/person/a b.mp4` and after", "^`" + self.HASH + r"\.mp4` and after$", "person")


if __name__ == "__main__":
    os.environ.setdefault("PYTHONUTF8", "1")
    unittest.main()
