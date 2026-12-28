"""`init`: creates a layout 1 project in a new folder or in one that has no project yet.

It writes `project.json` with a new id and creates the working folders: `aroll/`, the seven
folders of `assets/`, `broll/` (final clips) and `analysis/`. `--client` has to be a
registered client; with `--recipe`, the project starts from a version of a recipe of the
client (`recipe_init`). It creates no manifest,
candidates or clips in `brolls/`; a project that already has `brolls/manifest.json` is
adopted by `migrate`, never created again here.
"""

import contextlib
import functools
import logging
from pathlib import Path

from . import effects, labels, layout, logs, renamed, runtime
from ._paths import strict_exists, strict_is_dir, strict_lexists
from .errors import UsageError
from .sdk.files import is_link

_log = logs.get("project_init")

FOLDERS = layout.PROJECT_FOLDERS


def _refused(reason, exc):
    """Log the refusal (`init_refused`: reason and `error_code`) and return `exc` to raise."""
    return logs.refusal(_log, "init_refused", exc, reason=reason)


def _recipe_args(args):
    """`--recipe` needs `--client` and `--tema`; `--tema` only with `--recipe`; `--template` is gone (usage error)."""
    if getattr(args, "old_template", None):
        raise renamed.refuse(renamed.init_template())
    # lenient: dynamic getattr over argparse flag names, not an existence check on a path
    recipe, client, tema = (getattr(args, name, None) for name in ("recipe", "client", "tema"))
    if recipe and not client:
        raise _refused(
            "recipe_needs_client",
            UsageError("init --recipe needs --client SLUG: the recipe belongs to a registered client."),
        )
    if recipe and tema is None:
        raise _refused("recipe_needs_tema", UsageError("init --recipe needs --tema: the topic of the new script."))
    if tema is not None and not recipe:
        raise _refused(
            "tema_without_recipe",
            UsageError(
                "--tema only applies with --recipe (without a recipe, the script starts with roteiro --action new)."
            ),
        )
    return recipe


def _refuse_existing(project, typed):
    """Refuse to create where there is already something (`layout.refuse_existing`) or a working folder is a link."""
    layout.refuse_existing(project, typed, _refused)
    layout.refuse_linked_folders(project)


def _remove_if_empty(path):
    with contextlib.suppress(OSError):
        effects.rmdir(path)


@contextlib.contextmanager
def creating(project):
    """Project lock for writing, which also undoes what only it created when the write fails.

    Everything is validated BEFORE this point: a refused `init` does not even create the project
    folder or `brolls/`. If the write fails after that, the lock and the folders that
    this run created (empty) are removed; nothing that already existed is touched.
    """
    had_project = strict_exists(project)
    had_brolls = strict_lexists(project / "brolls")
    try:
        with runtime.project_lock(project):
            yield
    except BaseException:
        if not had_brolls:
            with contextlib.suppress(OSError):
                effects.unlink(project / "brolls" / runtime.COMMAND_LOCK)
            _remove_if_empty(project / "brolls")
        if not had_project:
            _remove_if_empty(project)
        raise


@contextlib.contextmanager
def _labelled_lookup(path, root):
    """Give an `OSError` from a look at `path` (locked folder: 3.11 raises it, 3.14 only later) the create message."""
    try:
        yield
    except OSError as exc:
        where = labels.shown(path, extra=[(root, "<client>")])
        raise OSError(f"Could not create {where} ({labels.reason(exc)}). Check the permissions and try again.") from exc


def _target(args):
    """(project folder, how the messages name it): `--project` or `<client folder>/projetos/<slug>/`."""
    if args.project:
        typed = getattr(args, "project_typed", None) or args.project
        # The last part as typed, before resolving: a link (live or broken) would take the project to its target.
        if is_link(Path(args.project).expanduser()):
            raise _refused(
                "project_link",
                ValueError(f"{typed} is a link; getbrolls does not create projects through links."),
            )
        return Path(args.project).expanduser().resolve(), typed
    from . import clients

    root = clients.client_root(args.client)
    if root is None:  # `run` already loaded the client; only for pyright
        raise _refused("client_unregistered", ValueError(f'The client "{args.client}" is not registered.'))
    projects = root / clients.PROJECTS
    with _labelled_lookup(projects / args.slug, root):
        projects_linked = is_link(projects)
        projects_odd = strict_lexists(projects) and not strict_is_dir(projects)
        target_linked = is_link(projects / args.slug)
    if projects_linked:
        raise _refused(
            "projects_link",
            ValueError(
                f"{labels.shown(projects, extra=[(root, '<client>')])} is a link; "
                "getbrolls does not create projects through links."
            ),
        )
    if projects_odd:
        raise _refused(
            "projects_not_a_folder",
            ValueError(f"{labels.shown(projects, extra=[(root, '<client>')])} exists and is not a folder."),
        )
    target = projects / args.slug
    typed = labels.shown(target, extra=[(root, "<client>")])
    if target_linked:  # a broken link too: creating the project would follow the link out of the client
        raise _refused(
            "project_link",
            ValueError(f"{typed} is a link; getbrolls does not create projects through links."),
        )
    return target, typed


@contextlib.contextmanager
def _labelled_io(args, typed):
    """With `--client --slug`, the `OSError` of creating the project says `<client>/…`, without the machine path."""
    try:
        yield
    except OSError as exc:
        if args.project:  # a typed `--project` already comes out in the command's I/O message, with its path
            raise
        raise OSError(f"Could not create {typed} ({labels.reason(exc)}). Check the permissions and try again.") from exc


def run(args):
    """Create the project in `args.project`; `ValueError` when there is already one there."""
    recipe = _recipe_args(args)
    client = getattr(args, "client", None)
    if client:
        from . import clients

        clients.load_client(client)
    project, typed = _target(args)
    canvas, fps = getattr(args, "canvas", None), getattr(args, "fps", None)
    applied = None
    if recipe:
        from . import recipe_init

        plan = recipe_init.plan_instance(project, recipe, client, args.tema, canvas=canvas, fps=fps, typed=typed)
        with _labelled_io(args, typed), creating(project):
            result = recipe_init.write_instance(plan, typed=args.project and typed)
        applied = functools.partial(recipe_init.log_applied, plan, result)
    else:
        with _labelled_io(args, typed):
            result = _create(project, client, canvas, fps, typed=typed)
    # Only now does the project have `brolls/`: this is the moment to turn on its log and record what was created.
    logs.enable_project(project)
    logs.event(
        _log,
        logging.INFO,
        "init_created",
        projeto_id=result["id"],
        layout=result["layout"],
        folders=len(result["folders"]),
        recipe=bool(recipe),
        client_set=bool(client),
        canvas_set=canvas is not None,
        fps_set=fps is not None,
    )
    if applied is not None:
        applied()
    return result


def _create(project, client, canvas, fps, *, typed):
    """`init` without a recipe: `project.json` and the working folders; returns the result of the command."""
    _refuse_existing(project, typed)
    doc = layout.new_project_doc(client=client, canvas=canvas, fps=fps)
    with creating(project):
        created = []
        try:
            for folder in FOLDERS:
                here = project
                for part in folder.split("/"):
                    here = here / part
                    if not strict_exists(here):
                        effects.mkdir(here)
                        created.append(here)
            layout.write_project(project, doc)
        except BaseException:
            for path in reversed(created):
                _remove_if_empty(path)
            raise
    return {
        "project": str(project),
        "id": doc["id"],
        "layout": doc["layout"],
        "folders": list(FOLDERS),
        "summary": {
            "line": (
                "Created the project with init (layout 1): project.json and the folders aroll/, assets/, broll/ and "
                "analysis/. Next step: roteiro --action new or init-brief."
            )
        },
    }
