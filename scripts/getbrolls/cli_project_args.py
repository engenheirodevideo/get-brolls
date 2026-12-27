"""The per-subcommand argument adders of the project commands."""

# pylint: disable=duplicate-code
# `FORMAT_GATE_SUBCOMMANDS` repeats, on purpose, the subcommand names that `cli_parser.build_parser` registers.

import argparse

from . import presets, renamed, vocab

# Subcommands that `execute()` (commands.py) really takes to `sync_formats(ledger, rules, confirm=...)`: the others
# leave before that (serve, queue, init-rules, init-brief, brief, learn, library, rules) or are in READ_ONLY_CONSULTS
# (references, inspect), where `--confirm-format-change` has no effect at all.
FORMAT_GATE_SUBCOMMANDS = (
    "search",
    "resolve",
    "preview",
    "approve",
    "permit",
    "reject",
    "fetch",
    "verify",
    "review",
    "import-review",
    "remember",
    "browser-plan",
    "deliver",
)


def _recipe_ref(text):
    from .refs import recipe_parts

    recipe_parts(text)
    return text


def _add_confirm_format_change_arg(p, name):
    """`--confirm-format-change`, visible only in the commands that reach `sync_formats`."""
    # `roteiro`, `assets`, `export` and `analysis` were created without the flag: they never reach `sync_formats`.
    if name in ("status", "init", "migrate", "roteiro", "assets", "export", "analysis"):
        return
    # Changing the target format drops human approvals; any command that syncs the format needs this explicit yes
    # before it erases them. But `execute()` only reaches `sync_formats` (commands.py) after the early returns of
    # serve/queue/init-rules/init-brief/brief/learn/library/rules and past READ_ONLY_CONSULTS (references, inspect).
    # In those the flag is still accepted (scripts and agents already pass it to them) but is not in `--help`, because
    # it never had an effect there.
    reaches_sync_formats = name in FORMAT_GATE_SUBCOMMANDS
    p.add_argument(
        "--confirm-format-change",
        action="store_true",
        help="Confirm that approvals already given may be invalidated by the format change"
        if reaches_sync_formats
        else argparse.SUPPRESS,
    )


def _add_roteiro_args(p, name):
    """Flags of `roteiro` (new/check/review/plan/sync)."""
    if name != "roteiro":
        return
    from .roteiro import GENRES

    p.add_argument(
        "--action",
        required=True,
        choices=["new", "check", "review", "plan", "sync"],
        help=(
            "new: write the starter text; check: validate and show the scene plan; review: record the human "
            "review; plan: show the sync without writing; sync: write ids and beats"
        ),
    )
    p.add_argument("--genero", choices=sorted(GENRES), help="Genre of the content (new)")
    p.add_argument("--tema", help="Topic of the video, in one line (new)")
    p.add_argument(
        "--force",
        action="store_true",
        help=(
            "Start again from the starter text; the current file becomes ROTEIRO.md.bak, or "
            "a copy with the date in its name if that one already exists (new)"
        ),
    )
    p.add_argument("--by", help="Name of the person who reviewed the script (review)")
    p.add_argument("--channel", choices=["chat"], default="chat", help="How the review arrived (review)")
    p.add_argument("--statement", help="The reviewer's exact words (review)")
    p.add_argument(
        "--expect",
        help=(
            "The review.sha256 that check and plan show, of the version that the person saw; required in review, "
            "which refuses if the script changed after that (review)"
        ),
    )
    p.add_argument(
        "--confirm-target-change",
        action="store_true",
        help="Accept that approvals of beats with a new target go back to pending (sync)",
    )


def _add_assets_args(p, name):
    """Flags of `assets` (list/where)."""
    if name != "assets":
        return
    from .assets import ASSET_KINDS

    p.add_argument(
        "--action",
        required=True,
        choices=["list", "where"],
        help="list: inventory; where: where a name resolves",
    )
    p.add_argument("--kind", choices=sorted(ASSET_KINDS), help="Component type")
    p.add_argument("--name", help="Component name, without the extension (where)")


def _add_analysis_args(p, name):
    """Flags of `analysis` (list/check/register)."""
    if name != "analysis":
        return
    from .vocab import MEDIA_ROLES

    p.add_argument(
        "--action",
        required=True,
        choices=["list", "check", "register"],
        help=(
            "list: registered media; check: check the files of analysis/; register: calculate the id from the "
            "content and write media.json (list and check only read)"
        ),
    )
    p.add_argument(
        "--path",
        help="Media to register, as a path relative to the project, with / (example: aroll/c01.mp4) (register)",
    )
    p.add_argument(
        "--role",
        choices=list(MEDIA_ROLES),
        help=(
            "Role of the media (register); without it, the folder gives it: aroll/, broll/, assets/musica/, assets/sfx/"
        ),
    )


def _add_export_args(p, name):
    """Flags of `export`."""
    if name != "export":
        return
    p.add_argument(
        "--to", required=True, help="Target exporter, from an enabled third-party plugin (example: my_exporter)"
    )
    p.add_argument(
        "--dry-run",
        action="store_true",
        help="Show the folder, the files and the media that the export would write, without writing anything",
    )


def _add_serve_args(p, name):
    """Flags of `serve`."""
    if name != "serve":
        return
    g = p.add_mutually_exclusive_group()
    g.add_argument(
        "--background",
        action="store_true",
        help="Start the server in a separate process and return the URL right away (PID in brolls/.serve.pid)",
    )
    g.add_argument(
        "--stop",
        action="store_true",
        help="Stop the background server, using the PID written in brolls/.serve.pid",
    )
    p.add_argument(
        "--port",
        type=_IntOption(_port),
        default=None,
        help="Local port for the server (default: the last one of this project, or 8767; if in use, another one)",
    )


def _add_deliver_args(p, name):
    """Flags of `deliver`."""
    if name != "deliver":
        return
    p.add_argument(
        "--dry-run",
        action="store_true",
        help="Show what would go into entrega/ without creating, linking or deleting anything",
    )


def _add_queue_args(p, name):
    """Flags of `queue` (add/next/mark/status)."""
    if name != "queue":
        return
    mark_help = (
        "mark: the item failed; a reason with 429, 'rate limit', 'request limit' or 'too many requests' opens a "
        "cooldown (pacing); a reason with login, challenge, checkpoint, captcha, 401/403, unauthorized, "
        "forbidden, 'access denied' or the skill's own block messages ('signed-in session', 'blocked the IP', "
        "'IP blocked') stops the provider's queue, with no cooldown and no set time to resume"
    )
    p.add_argument(
        "--action",
        choices=["add", "next", "mark", "status", "resume"],
        required=True,
        help=(
            "add: queue URLs; next: next item or how long to wait; mark: record the result; status: counts, "
            "cooldown and stops; resume: with --provider, --by, --phrase and --expect, clear the stop of a "
            "provider after the person confirmed, in the chat, that access is back"
        ),
    )
    p.add_argument(
        "--provider",
        choices=["instagram", "tiktok", "youtube"],
        help="Source of the URLs in add; in next, limits the queue to that source; in resume, the provider to resume",
    )
    p.add_argument("urls", nargs="*", help="Public URLs to queue (add); repeated ones are ignored")
    p.add_argument("--url", action="append", help="Public URL to queue (add); can be repeated")
    p.add_argument("--id", help="Id of the item returned by next (mark)")
    g = p.add_mutually_exclusive_group()
    g.add_argument("--done", action="store_true", help="mark: item collected successfully; resets the cooldown")
    g.add_argument("--failed", action="store_true", help=mark_help)
    g.add_argument("--skipped", action="store_true", help="mark: item skipped without trying")
    p.add_argument("--reason", help="Real reason recorded in the item (mark)")
    p.add_argument("--by", help="resume: name of the person who confirmed, in the chat, that access is back")
    p.add_argument("--phrase", dest="statement", help="resume: that person's exact words, recorded literally")
    p.add_argument("--expect", help="resume: the time `at` of the stop that the person saw (status: stopped.at)")


def _add_candidate_arg(p, name):
    """`--candidate`, with the right requirement and repetition for each command."""
    if name == "approve":
        # Repeatable on purpose: a person's "I approved all of them" means "the ones that you showed me", and only
        # whoever showed them knows which ones they were. Listing the ids is cheaper than finding out later that
        # `--all` picked up a discarded one with a forgotten preview on disk.
        p.add_argument(
            "--candidate",
            action="append",
            help="Id of the candidate to approve; repeat the flag to approve several (or use --all)",
        )
    elif name == "reject":
        # Repeatable like `approve`, and for the same reason: whoever discards does it in batches, looking at the same
        # list that was shown. Without `--all`: rejecting in bulk what nobody saw would drop a good candidate by
        # mistake, and no `--all` is worth that risk here.
        p.add_argument(
            "--candidate",
            action="append",
            required=True,
            help="Id of the candidate to reject; repeat the flag to reject several",
        )
    elif name in ("preview", "permit", "fetch", "remember"):
        p.add_argument(
            "--candidate",
            required=True,
            help="Id of the candidate returned by search/resolve",
        )


def _add_fetch_args(p, name):
    """Flags of `fetch`."""
    if name != "fetch":
        return
    p.add_argument(
        "--reacquire",
        action="store_true",
        help=(
            "Plugin route whose license was already used and whose file is gone from the cache: run the route "
            "again (new license/quota), only if the person agrees"
        ),
    )


def _add_start_end_args(p, name):
    """`--start`/`--end`, shared by `preview` and `approve`."""
    if name not in ("preview", "approve"):
        return
    p.add_argument("--start", type=float, help="Start of the range in the source, in seconds")
    p.add_argument("--end", type=float, help="End of the range in the source, in seconds")


def _add_inspect_args(p, name):
    """Flags of `inspect`."""
    if name != "inspect":
        return
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument(
        "--candidate",
        help="Id of a recorded candidate; writes only media.duration_s",
    )
    g.add_argument("--url", help="Public URL of the source, without recording a candidate")
    p.add_argument(
        "--query",
        help="Line or target of the shot; scores the candidate windows",
    )
    p.add_argument(
        "--max-windows",
        type=int,
        default=3,
        help="How many candidate windows to return, 1–20 (default 3)",
    )


def _add_preview_args(p, name):
    """Flags of `preview` other than `--candidate`/`--start`/`--end`."""
    if name != "preview":
        return
    p.add_argument(
        "--scan",
        action="store_true",
        help="Scan the whole video into a low-resolution contact sheet, without setting a range",
    )
    p.add_argument(
        "--reference-only",
        action="store_true",
        help="Generate only a still reference, without getting the remote footage",
    )
    p.add_argument("--narration", help="Exact line of the script")
    p.add_argument("--reason", help="Reason for collecting from this source")


def _add_import_review_args(p, name):
    """Flags of `import-review`."""
    if name != "import-review":
        return
    p.add_argument(
        "--file",
        help="Decisions JSON; without this flag, the most recent one in brolls/reviews/ is used",
    )
    p.add_argument("--by", required=True, help="Name of the person who reviewed and signed the decisions")


def _add_approve_args(p, name):
    """Flags of `approve` other than `--candidate`/`--start`/`--end`."""
    if name != "approve":
        return
    p.add_argument(
        "--by",
        required=True,
        help="Name of the person who already approved the shot explicitly",
    )
    p.add_argument(
        "--all",
        action="store_true",
        help=(
            "Apply the same approval to every candidate with a generated preview and no valid approval; use it "
            "only when all of them were shown to the person"
        ),
    )
    p.add_argument(
        "--channel",
        choices=["chat", "storyboard"],
        default="chat",
        help="How the human decision arrived; default chat",
    )
    p.add_argument(
        "--statement",
        help="The exact words of the person who approved, recorded literally",
    )


def _add_permit_args(p, name):
    """Flags of `permit`."""
    if name != "permit":
        return
    p.add_argument(
        "--preset",
        # No `choices=`: that would require hashing the folder of every installed plugin (`presets.names()` ->
        # `loader.declared`) on each command, `--help` included, and would ignore the `GB_PLUGINS`/`GB_HOME` of an
        # `--env-file` (read after the parser). `main()` validates right after the `.env`, before it opens the project
        # (`_check_preset_name`), with the argparse message.
        help=(
            "Generic conditions of the source, always with the request to check the original page; built-in "
            "names: " + ", ".join(sorted(presets.PERMIT_PRESETS)) + "; or the name of a preset of an enabled plugin"
        ),
    )
    g = p.add_mutually_exclusive_group()
    g.add_argument("--evidence", help="Real evidence, provided or verified")
    g.add_argument(
        "--declaration",
        action="store_true",
        help="Record the declaration that the person wrote in RULES.md",
    )
    p.add_argument(
        "--declared-by",
        help="Name, given in the chat, of the person who declared responsibility for the use",
    )
    p.add_argument(
        "--declaration-text",
        help="Literal words of the declaration of responsibility, with 20 characters or more",
    )


def _add_remember_args(p, name):
    """Flags of `remember`."""
    if name != "remember":
        return
    p.add_argument(
        "--decision",
        choices=["approved", "rejected"],
        required=True,
        help="Human decision recorded for this reference",
    )
    p.add_argument("--reason", required=True, help="Real reason for the recorded decision")
    p.add_argument("--by", required=True, help="Name of the person who decided")


def _add_learn_args(p, name):
    """Flags of `learn`."""
    if name != "learn":
        return
    p.add_argument("--query", help="Real search that you ran, as typed in the source")
    p.add_argument("--provider", help="Source where that search ran (needs --query)")
    p.add_argument(
        "--outcome",
        choices=["hit", "miss"],
        help="hit: the search gave usable footage; miss: it did not (needs --query)",
    )
    p.add_argument("--preference", help="Editorial preference stated by the person, literal")
    p.add_argument(
        "--from-candidate",
        help="Id of a candidate already saved with `remember`, kept as a pointer",
    )
    p.add_argument("--shot", help="Beat where that shot was used")
    p.add_argument("--note", help="Free note, written to notes/<sha>.md")
    p.add_argument("--by", help="Name of the person who stated the preference")


def _add_library_args(p, name):
    """Flags of `library`."""
    if name != "library":
        return
    p.add_argument(
        "--search",
        required=True,
        help="Term to look for in the saved assets, searches and preferences",
    )
    p.add_argument(
        "--limit",
        type=int,
        default=5,
        help="Maximum number of results per type, 1–20 (default 5)",
    )


def _checked(parse):
    """An argparse type made from a parser that raises `ValueError`: a bad value is a usage error."""

    def convert(text):
        try:
            return parse(text)
        except ValueError as exc:
            raise argparse.ArgumentTypeError(str(exc)) from None

    convert.__name__ = parse.__name__
    return convert


class _IntOption:  # pylint: disable=too-few-public-methods
    """The argparse type of an integer validated by `parse` (like `_checked`).

    `value_type` makes `capabilities` still describe the option as `int`, like an option with `type=int`."""

    value_type = "int"

    def __init__(self, parse):
        self._convert = _checked(parse)
        self.__name__ = parse.__name__

    def __call__(self, text):
        return self._convert(text)


PORT_RANGE = (1, 65535)


def _port(text):
    """TCP port of `--port`: 1 to 65535. Outside that range the bind would raise `OverflowError` (exit 3), and 0 would
    silently become the default port."""
    low, high = PORT_RANGE
    try:
        value = int(text)
    except ValueError:
        raise ValueError(f"invalid port value: {text!r}; use a number from {low} to {high}.") from None
    if not low <= value <= high:
        raise ValueError(f"port {value} is out of range; use a number from {low} to {high}.")
    return value


def _project_slug(text):
    from .layout import check_client

    return check_client(text, "--slug")


def _client_slug(text):
    from .layout import check_client

    return check_client(text, "--client")


def _parse_canvas(text):
    from .layout import parse_canvas

    return parse_canvas(text)


def _parse_fps(text):
    from .layout import parse_fps

    return parse_fps(text)


def _init_renamed(args):
    """`init --template` (also abbreviated, from `--templ` on): its `Rename`, before any other error."""
    for arg in args:
        flag = arg.split("=", 1)[0]
        if flag.startswith("--templ") and "--template".startswith(flag):
            return renamed.init_template()
    return None


def _add_init_args(p, name):
    """Flags of `init`."""
    if name != "init":
        return
    p.add_argument(
        "--client",
        type=_checked(_client_slug),
        help="Slug of the registered client of the project (example: acme); required with --recipe",
    )
    p.add_argument(
        "--slug",
        type=_checked(_project_slug),
        help=(
            "Slug of the new project; with --client, it is created in <client folder>/projetos/<slug>/ (in place "
            "of --project)"
        ),
    )
    p.add_argument(
        "--recipe",
        type=_checked(_recipe_ref),
        help=(
            "Create the project from a recipe of the client in --client: <slug>[@N], <client>.<slug>[@N] or "
            "cat:getbrolls/recipe/<client>.<slug>@<N> (without @N, the latest version)"
        ),
    )
    # `--template`, the old name: refused with a message that names `--recipe` (exit 2), never read.
    p.add_argument("--template", dest="old_template", help=argparse.SUPPRESS)
    p.renamed = _init_renamed
    p.add_argument("--tema", help="Topic of the ROTEIRO.md created from the recipe (required with --recipe)")
    p.add_argument(
        "--canvas", type=_checked(_parse_canvas), help="Canvas size in pixels, WIDTHxHEIGHT (example: 1080x1920)"
    )
    p.add_argument(
        "--fps", type=_checked(_parse_fps), help="Frames per second: whole number (30) or fraction (30000/1001)"
    )


def _add_migrate_args(p, name):
    """Flags of `migrate`."""
    if name != "migrate":
        return
    p.add_argument(
        "--action",
        required=True,
        choices=["plan", "apply"],
        help="plan: show the project.json that would be written, without writing it; apply: write it",
    )
    p.add_argument(
        "--client",
        type=_checked(_client_slug),
        help="Client slug (default: the client in the frontmatter of ROTEIRO.md, if there is one)",
    )


def _add_init_rules_args(p, name):
    """Flags of `init-rules`."""
    if name != "init-rules":
        return
    p.add_argument(
        "--mode",
        choices=["per_item_evidence", "user_declaration"],
        help="Rights mode written in the JSON block; default per_item_evidence",
    )
    p.add_argument(
        "--responsible",
        help="Name of the person who takes responsibility in user_declaration mode",
    )
    p.add_argument(
        "--declaration",
        help="Literal text of the person's declaration of responsibility",
    )
    p.add_argument(
        "--format",
        dest="video_format",
        choices=list(vocab.FORMATS),
        help="Target format written in video_format; writing it again needs --force",
    )
    p.add_argument(
        "--force",
        action="store_true",
        help="Write the existing RULES.md again with the choices given",
    )


def _add_brief_args(p, name):
    """Flags of `brief`."""
    if name != "brief":
        return
    p.add_argument(
        "--validate",
        action="store_true",
        help="Only check BRIEF.md and say what is wrong, without listing commands",
    )
    p.add_argument(
        "--beat",
        help="Show only this beat, by the id written in BRIEF.md",
    )


def _add_browser_plan_args(p, name):
    """Flags of `browser-plan`."""
    if name != "browser-plan":
        return
    p.add_argument("--url", required=True, help="Public URL of the page to capture")


def _add_search_args(p, name):
    """Flags of `search`."""
    if name != "search":
        return
    p.add_argument(
        "--provider",
        default="auto",
        help=(
            "Source: youtube, pexels, pixabay, commons, nasa, a source of an enabled plugin or auto (default); "
            "run `providers` to list the available ones, plugin sources included"
        ),
    )
    p.add_argument("--query", required=True, help="Search terms for the source")
    p.add_argument("--limit", type=int, default=8, help="Maximum number of candidates, 1–50 (default 8)")
    p.add_argument(
        "--intent",
        choices=["literal", "illustrative"],
        default="literal",
        help="literal: named entity; illustrative: generic idea",
    )
    p.add_argument(
        "--media",
        choices=["image", "video", "any"],
        default="any",
        help="File type in the source: image, video or any (default); only NASA and Commons have both",
    )
    p.add_argument(
        "--shot",
        help="Beat of BRIEF.md that these candidates belong to, example: opening",
    )
    p.add_argument(
        "--dry-run",
        action="store_true",
        help="List what the source returned without recording anything in the project",
    )


def _add_reject_args(p, name):
    """Flags of `reject` other than `--candidate`."""
    if name != "reject":
        return
    p.add_argument(
        "--reason",
        help="Why this footage was discarded; recorded in the candidate",
    )


def _add_resolve_args(p, name):
    """Flags of `resolve`."""
    if name != "resolve":
        return
    p.add_argument(
        "--context-image", help="Frame of the presenter (PNG/JPG/WebP) for the scene assembled in the Storyboard"
    )
    p.add_argument(
        "--full-preview-file",
        help="Finished composition with only this insert, used in GB_GIF_SCOPE=full",
    )
    p.add_argument(
        "--asset-type",
        choices=["video", "image", "news_screenshot", "web_screenshot"],
        help="Type of the local file; the default is inferred from the extension",
    )
    p.add_argument("--title", help="Title of the asset/news story")
    p.add_argument("--captured-at", help="Capture date, ISO 8601")
    p.add_argument("--source-url", help="Original public URL of the local file")
    p.add_argument("--creator", help="Name of who made it, when the source does not say it or you import a file")
    p.add_argument(
        "--referer",
        help="HTTPS page where the direct .m3u8/.mp4 link came from (goes to yt-dlp as the referer); only with --url",
    )
    p.add_argument("--shot", help="Unique identifier of the insert, example: insert-02")
    p.add_argument(
        "--intent",
        choices=["literal", "illustrative"],
        default="literal",
        help="literal: named entity; illustrative: generic idea",
    )
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument(
        "--url",
        help="Public URL of the source (YouTube, Instagram, TikTok, Wikimedia Commons, NASA)",
    )
    g.add_argument("--file", help="Local file already authorized for import")


_PROJECT_SUBCOMMAND_ARG_ADDERS = (
    _add_confirm_format_change_arg,
    _add_roteiro_args,
    _add_assets_args,
    _add_analysis_args,
    _add_export_args,
    _add_serve_args,
    _add_deliver_args,
    _add_queue_args,
    _add_candidate_arg,
    _add_fetch_args,
    _add_start_end_args,
    _add_inspect_args,
    _add_preview_args,
    _add_import_review_args,
    _add_approve_args,
    _add_permit_args,
    _add_remember_args,
    _add_learn_args,
    _add_library_args,
    _add_init_args,
    _add_migrate_args,
    _add_init_rules_args,
    _add_brief_args,
    _add_browser_plan_args,
    _add_search_args,
    _add_reject_args,
    _add_resolve_args,
)


def _add_project_subcommand_args(p, name):
    """Add the specific flags of `name` to the subparser (every command with `--project`)."""
    for add_args in _PROJECT_SUBCOMMAND_ARG_ADDERS:
        add_args(p, name)
