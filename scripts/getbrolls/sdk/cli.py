"""Actions of the `plugins` command."""

from pathlib import Path

from .. import effects, runtime
from .._paths import strict_is_dir, strict_lexists
from ..command_policy import WRITING_ACTIONS
from ..errors import UsageError
from ..rules import home_dir
from . import git_source, loader, official
from .contracts import NAME_RE, SHIPPED_ENVIRONMENTS

# Pin flags (`--commit`, `--ref`, `--subdir`) and the actions in which each one applies. `update` accepts all three
# here and refuses `--ref`/`--subdir` with its own message.
_PIN_FLAGS = ("commit", "ref", "subdir")
_PIN_FLAG_ACTIONS = {
    "install": _PIN_FLAGS,
    "update": _PIN_FLAGS,
    "marketplace-add": ("commit", "ref"),
    "marketplace-update": ("commit",),
}
# Actions in which `--allow-rollback` applies.
_ROLLBACK_FLAG_ACTIONS = ("marketplace-update",)
PLUGINS_LOCK = ".plugins.lock"
_BUSY = (
    "Another plugins command is changing the plugins or marketplaces of this installation right now. "
    "Wait for it to finish, then try again."
)
# The only door of the official plugins: they come with getbrolls and no `plugins` action turns them on or off,
# updates, installs or removes them. `remove` still takes out a folder of `$GB_HOME/plugins` (or the state in
# plugins.json) that uses the id: it is a local leftover, never the official one.
OFFICIAL_DOOR_ACTIONS = ("enable", "disable", "update", "install", "remove")
OFFICIAL_DOOR = (
    "`{id}` is an official plugin and comes with getbrolls: see `environment --action list`. To turn it off, use "
    "GB_PLUGINS or the profile."
)
# Actions in which `--marketplace <name>` applies.
_MARKETPLACE_FLAG_ACTIONS = ("marketplace-remove", "marketplace-update", "search")


def kind_list():
    """`provider, route, command or exporter`: the types of `new`, in the scaffold order."""
    from .scaffold import KINDS

    return f"{', '.join(KINDS[:-1])} or {KINDS[-1]}"


def _list(_args):  # same signature as the other actions
    from .marketplace import portable_text
    from .marketplace_install import plugin_origins

    origins = plugin_origins()
    return {
        # No machine path: `$GB_HOME/plugins` and `~/…` (the local `source` written in plugins.json does not change).
        "plugins_dir": portable_text(loader.plugins_root()),
        "selection": loader.selection_source(),
        "plugins": [{**row, "origin": _portable_origin(origins.get(row["id"]))} for row in loader.inventory()],
        # The official ones come with getbrolls: no recorded origin, no pin in plugins.json, outside `plugins`.
        "official": [row for row, _folder, _manifest in official.entries()],
        "note": (
            "Status before loading (manifest + hash pin), without running plugin code. "
            "Run `doctor` for the real result of loading (register() executed)."
        ),
    }


def _portable_origin(origin):
    """The origin to show: a local `source` under the home folder becomes `~/…`; a URL stays as it came."""
    if not origin or not isinstance(origin.get("source"), str):
        return origin
    from .marketplace import portable_text

    return {**origin, "source": portable_text(origin["source"])}


def as_usage(check, *args, **kwargs):
    """`check(*args, **kwargs)`, with its `ValueError` turned into `UsageError`: a flag in the wrong format is a usage
    error (exit 2), not a content error. The refusal that `check` records in the log already goes out with
    `USAGE_ERROR` (`runtime.usage_errors`)."""
    with runtime.usage_errors():
        return check(*args, **kwargs)


def _require_id(args):
    if not args.id:
        raise UsageError(f"--id is required in plugins --action {args.action}.")
    if not NAME_RE.fullmatch(args.id):
        raise UsageError(
            f"--id of plugins --action {args.action} is not valid; use 2–32 characters a-z, 0-9 and _, starting with a "
            "letter."
        )
    return args.id


def _require_expect(args):
    """`--yes` without `--expect` in install/update is a usage error before anything is fetched."""
    if args.yes and not args.expect:
        as_usage(loader.check_expect, None, None)


def _enable(args):
    return loader.enable(_require_id(args), confirm=bool(args.yes), expect=args.expect)


def _disable(args):
    return loader.disable(_require_id(args))


def _check(args):
    if not args.path:
        raise UsageError("--path is required in plugins --action check.")
    folder = Path(args.path).expanduser().resolve()
    if not strict_is_dir(folder):
        raise UsageError("--path must be the plugin folder.")
    from . import testing

    return testing.check_plugin(folder)


def _pin_flags(args):
    # lenient: dynamic getattr over argparse flag names, not an existence check on a path
    return {name: getattr(args, name, None) for name in _PIN_FLAGS}


_PIN_FLAG_CHECKS = {
    "commit": git_source.validate_commit,
    "ref": git_source.validate_ref,
    "subdir": git_source.validate_repo_path,
}


def _check_pin_flags(args):
    for name, value in _pin_flags(args).items():
        if value is not None:
            as_usage(_PIN_FLAG_CHECKS[name], value)


def _install(args):
    result = _install_result(args)
    if isinstance(result.get("plugin"), dict):
        result = {**result, "plugin": _portable_origin(result["plugin"])}
    plugin_id = (result.get("plugin") or {}).get("id") if result.get("installed") else None
    warning = loader.selection_blocks(plugin_id) if plugin_id else None
    if warning:
        from ..runtime import record_warning

        record_warning("PLUGIN_SELECTION_BLOCKS", warning)
    return result


def _install_result(args):
    from . import install

    flags = _pin_flags(args)
    if args.id and "@" in args.id:
        from . import marketplace_install

        marketplace_install.reject_source_with_ref(args.source, flags)
        _require_expect(args)
        return marketplace_install.install(args.id, confirm=bool(args.yes), expect=args.expect)
    if not args.source:
        if any(value is not None for value in flags.values()):
            raise UsageError("--commit, --ref and --subdir need --source in plugins --action install.")
        if args.id:
            raise UsageError(
                f"plugins --action install --id {args.id}: use ID@MARKETPLACE (or --source for a folder/URL)."
            )
        raise UsageError(
            "--source is required in plugins --action install (a local folder or a git URL). "
            "To install from a marketplace, use --id ID@MARKETPLACE."
        )
    spec = as_usage(git_source.parse_source, args.source, **flags)
    _require_expect(args)
    return install.install_from(spec, confirm=bool(args.yes), expect=args.expect)


def _update(args):
    from . import install, marketplace_install

    flags = _pin_flags(args)
    if flags["ref"] is not None or flags["subdir"] is not None:
        raise UsageError(
            "--ref and --subdir only apply in plugins --action install (with --source); update uses the ones "
            "recorded at installation. To pin another commit, use --commit."
        )
    if getattr(args, "all", False):
        if args.id or flags["commit"] is not None:
            raise UsageError("--all cannot be used with --id or --commit in plugins --action update.")
        return marketplace_install.update_all(confirm=bool(args.yes), expect=args.expect)
    plugin_id = _require_id(args)
    _require_expect(args)
    if marketplace_install.marketplace_of(plugin_id) is not None:
        if flags["commit"] is not None:
            raise UsageError(
                "--commit cannot be used in the update of a plugin installed from a marketplace: the commit comes "
                "from the pinned index. To go back to an earlier index, use plugins --action marketplace-update "
                "--marketplace NAME --commit."
            )
        return marketplace_install.update(plugin_id, confirm=bool(args.yes), expect=args.expect)
    return install.update(plugin_id, confirm=bool(args.yes), expect=args.expect, commit=flags["commit"])


def _remove(args):
    from . import remove

    if args.expect:
        raise UsageError(
            "plugins --action remove does not use --expect: removing does not approve content. Use only --yes."
        )
    return remove.remove(_require_id(args), confirm=bool(args.yes))


def _new(args):
    from . import scaffold

    if not args.kind:
        raise UsageError(f"plugins --action new needs --kind ({kind_list()}).")
    return scaffold.new(_require_id(args), args.kind, args.path)


def _require_marketplace(args):
    if not getattr(args, "marketplace", None):
        raise UsageError(f"--marketplace NAME is required in plugins --action {args.action}.")
    return args.marketplace


def _marketplace_add(args):
    from . import marketplace

    if not args.source:
        raise UsageError(
            "--source is required in plugins --action marketplace-add (a git URL or a local folder that is a "
            "repository)."
        )
    as_usage(marketplace.spec_for_add, args.source, args.ref, args.commit)
    return marketplace.add(args.source, ref=args.ref, commit=args.commit)


def _marketplace_list(_args):  # same signature as the other actions
    from . import marketplace

    return marketplace.listing()


def _marketplace_remove(args):
    from . import marketplace

    return marketplace.remove(_require_marketplace(args))


def _marketplace_update(args):
    from . import marketplace

    return marketplace.refresh(
        getattr(args, "marketplace", None),
        commit=args.commit,
        allow_rollback=bool(getattr(args, "allow_rollback", False)),
    )


def _search(args):
    from . import marketplace

    return marketplace.search(args.query or "", getattr(args, "marketplace", None))


ACTIONS = {
    "list": _list,
    "enable": _enable,
    "disable": _disable,
    "check": _check,
    "install": _install,
    "update": _update,
    "remove": _remove,
    "new": _new,
    "marketplace-add": _marketplace_add,
    "marketplace-list": _marketplace_list,
    "marketplace-remove": _marketplace_remove,
    "marketplace-update": _marketplace_update,
    "search": _search,
}


def _leftover(plugin_id):
    """Is there a `$GB_HOME/plugins/<id>` folder or a plugins.json state with this id (a leftover, never official)?"""
    state = loader.read_state()
    in_state = any(plugin_id in state.get(key, {}) for key in ("enabled", "last_pins", "sources"))
    return in_state or strict_lexists(loader.plugins_root() / plugin_id)


def _official_door(args):
    """`UsageError` when the action would touch an official plugin (`hyperframes`, `hyperframes@MARKETPLACE`)."""
    plugin_id = (getattr(args, "id", None) or "").split("@", 1)[0]
    if args.action not in OFFICIAL_DOOR_ACTIONS or plugin_id not in SHIPPED_ENVIRONMENTS:
        return
    if args.action == "remove" and _leftover(plugin_id):
        return
    raise UsageError(OFFICIAL_DOOR.format(id=plugin_id))


def run(args):
    """Run the action of `plugins --action ...` and return the result."""
    allowed_flags = _PIN_FLAG_ACTIONS.get(args.action, ())
    misused = [
        f"--{name}" for name, value in _pin_flags(args).items() if value is not None and name not in allowed_flags
    ]
    if misused:
        raise UsageError(f"{', '.join(misused)} cannot be used in plugins --action {args.action}.")
    if getattr(args, "marketplace", None) is not None and args.action not in _MARKETPLACE_FLAG_ACTIONS:
        raise UsageError(f"--marketplace cannot be used in plugins --action {args.action}.")
    if getattr(args, "all", False) and args.action != "update":
        raise UsageError(f"--all only applies in plugins --action update, not in {args.action}.")
    if getattr(args, "query", None) is not None and args.action != "search":
        raise UsageError(f"--query only applies in plugins --action search, not in {args.action}.")
    if getattr(args, "allow_rollback", False) and args.action not in _ROLLBACK_FLAG_ACTIONS:
        raise UsageError(f"--allow-rollback only applies in plugins --action marketplace-update, not in {args.action}.")
    _check_pin_flags(args)
    _official_door(args)
    if args.action not in WRITING_ACTIONS:
        return ACTIONS[args.action](args)
    home = home_dir()
    effects.mkdir(home, parents=True, exist_ok=True)
    with runtime.exclusive_lock(home / PLUGINS_LOCK, _BUSY):
        return ACTIONS[args.action](args)
