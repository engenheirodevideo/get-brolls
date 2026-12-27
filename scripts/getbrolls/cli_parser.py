"""The argparse parser of the command line: its usage text, the toolchain subcommands and `build_parser`."""

# pylint: disable=missing-function-docstring
# Legado: ocorrência pré-existente em `parse_args` (corpo idêntico ao código anterior à 2.6.0).

import argparse
import difflib
import json
import os
import platform
import re
import sys
from collections.abc import Callable
from gettext import gettext
from typing import NoReturn, cast

from . import __version__, _paths, presets
from .cli_project_args import _add_project_subcommand_args, _checked, _recipe_ref
from .cli_summaries import EXIT_USAGE_ERROR, SUMMARIES
from .models import now
from .renamed import Rename, message_en, refuse_at_parse
from .sdk.scaffold import KINDS as SCAFFOLD_KINDS

# Cor que o argparse do Python 3.14+ pode pôr no `usage`: fora do JSON.
_ANSI = re.compile(r"\x1b\[[0-9;]*m")


def _stderr_is_tty():
    """Stderr (para onde o erro de uso vai) num terminal? Stream fechado ou sem `isatty` conta como não."""
    try:
        return sys.stderr.isatty()
    except (AttributeError, ValueError):
        return False


def _close_match(bad, candidates):
    found = difflib.get_close_matches(bad, candidates, n=1, cutoff=0.6)
    return found[0] if found else None


def _suggest_option(root, ns, extras):
    """A opção mais parecida com a primeira `--flag` desconhecida, no subcomando e na raiz."""
    bad = next((token.split("=", 1)[0] for token in extras if token.startswith("--")), None)
    if bad is None:
        return None
    parsers = [_SUBPARSERS.get(str(getattr(ns, "command", ""))), root]
    candidates = [
        option
        for parser in parsers
        if parser is not None
        for action in parser._actions  # pylint: disable=protected-access
        for option in action.option_strings
        if option.startswith("--")
    ]
    return _close_match(bad, candidates)


# Corte mais frouxo quando o candidato é uma das opções obrigatórias que faltaram:
# `library --query x` → `--search` (o que a pessoa quis dizer é o que falta).
_MISSING_REQUIRED_CUTOFF = 0.5


def _missing_required(parser, args):
    """Opções obrigatórias de `parser` que não aparecem em `args`."""
    given = {token.split("=", 1)[0] for token in args if token.startswith("--")}
    return [
        next(option for option in action.option_strings if option.startswith("--"))
        for action in parser._actions  # pylint: disable=protected-access
        if action.required and action.option_strings and not given & set(action.option_strings)
    ]


def _suggest_missing_required(parser, args):
    """Para "the following arguments are required": a opção parecida com a `--flag` desconhecida."""
    known = {option for action in parser._actions for option in action.option_strings}  # pylint: disable=protected-access
    bad = next((t.split("=", 1)[0] for t in args if t.startswith("--") and t.split("=", 1)[0] not in known), None)
    if bad is None:
        return None
    missing = _missing_required(parser, args)
    found = _close_match(bad, [option for option in known if option.startswith("--")])
    if found is None:
        close = difflib.get_close_matches(bad, missing, n=1, cutoff=_MISSING_REQUIRED_CUTOFF)
        found = close[0] if close else (missing[0] if len(missing) == 1 else None)
    return found


class GbArgumentParser(argparse.ArgumentParser):
    """ArgumentParser cujo erro de uso sai em JSON fora do terminal e sugere o nome parecido.

    `error` and `error_en` both carry the argparse message, byte for byte; `error_en` stays for the tools
    that read it. Only the refusal of a renamed command or flag has its own text in each (`renamed`). The exit
    code is 2. On a terminal, the `usage` and `prog: error: …` come out and, when a name is close, a line
    "Did you mean: …?".
    """

    _bad_choice: tuple[str, tuple[str, ...]] | None = None
    _args: tuple[str, ...] = ()
    # Gancho do subcomando: forma antiga reconhecida nos tokens (sem o valor de cada flag que o tem)
    # → o `renamed.Rename` dela. Quem recusa é `renamed`, nunca o parser.
    renamed: Callable[[tuple[str, ...]], Rename | None] | None = None

    def parse_known_args(self, args=None, namespace=None):  # pyright: ignore[reportIncompatibleMethodOverride]
        """Guarda os tokens recebidos para o erro de opção obrigatória sugerir a opção quase digitada."""
        # O argparse não passa ao `error` os tokens que sobraram; guardá-los aqui deixa o
        # erro de opção obrigatória sugerir a opção que a pessoa quase digitou.
        self._args = tuple(sys.argv[1:] if args is None else map(str, args))
        return super().parse_known_args(args, namespace)

    def _check_value(self, action, value):
        try:
            super()._check_value(action, value)
        except argparse.ArgumentError:
            self._bad_choice = (str(value), tuple(map(str, action.choices or ())))
            raise

    def parse_args(self, args=None, namespace=None):  # pyright: ignore[reportIncompatibleMethodOverride]
        """Interpreta os argumentos e recusa tokens soltos com a mensagem de erro do parser."""
        self._bad_choice = None
        ns, extras = self.parse_known_args(args, namespace)
        if extras:
            self.error(
                gettext("unrecognized arguments: %s") % " ".join(extras), suggestion=_suggest_option(self, ns, extras)
            )
        return ns

    def _get_option_tuples(self, option_string):
        """Abreviações de `option_string`: a flag escondida (retirada) não disputa o prefixo com as visíveis.

        `init --tem` é `--tema`, não "`--tema` ou `--template`": o argparse listaria a flag que saiu. Um prefixo
        que só cabe em flags escondidas continua levando a elas (a recusa de `renamed`).
        """
        found = super()._get_option_tuples(option_string)  # pyright: ignore[reportAttributeAccessIssue]
        shown = [item for item in found if item[0].help != argparse.SUPPRESS]
        return shown or found

    def _option_action(self, arg):
        """A opção que `arg` nomeia (nome inteiro ou prefixo único, como o argparse aceita) ou `None`."""
        known = self._option_string_actions
        if arg in known:
            return known[arg]
        found = {id(action): action for name, action in known.items() if arg.startswith("--") and name.startswith(arg)}
        return next(iter(found.values())) if len(found) == 1 else None

    def _without_flag_values(self, args):
        """`args` sem o token que é o valor de uma flag que recebe valor (`--path trust`: o `trust` sai)."""
        kept = []
        takes_value = False
        for arg in args:
            if takes_value:
                takes_value = False
                continue
            kept.append(arg)
            if arg.startswith("-") and "=" not in arg:
                action = self._option_action(arg)
                takes_value = action is not None and action.nargs != 0
        return tuple(kept)

    def error(self, message, suggestion=None) -> NoReturn:
        """Aborta com a mensagem no formato da CLI, sugerindo a opção parecida quando há."""
        found = self.renamed(self._without_flag_values(self._args)) if self.renamed is not None else None
        if suggestion is None and self._bad_choice is not None:
            suggestion = _close_match(*self._bad_choice)
        if suggestion is None and message.startswith(gettext("the following arguments are required: %s") % ""):
            suggestion = _suggest_missing_required(self, self._args)
        self._bad_choice = None
        shown = message
        if found is not None:
            # Mesma recusa e mesmo `renamed_refused` da execução: o parser só passa o `Rename` adiante.
            shown, suggestion, message = (
                str(refuse_at_parse(found)),
                found.suggestion,
                message_en(found.old, found.new),
            )
        if _stderr_is_tty():
            self.print_usage(sys.stderr)
            sys.stderr.write(f"{self.prog}: error: {shown}\n")
            if suggestion:
                sys.stderr.write(f"Did you mean: {suggestion}?\n")
        else:
            payload = {
                "error": shown,
                "error_en": message,
                "error_code": "USAGE_ERROR",
                "usage": _ANSI.sub("", self.format_usage()).strip(),
                "suggestion": suggestion,
                "prog": self.prog,
            }
            if found is not None:
                # O envelope que a execução dá à mesma recusa: qual comando, quando, e a mensagem.
                payload |= {
                    "operation": self.prog.rpartition(" ")[2],
                    "status": "error",
                    "at": now(),
                    "message": shown,
                }
            print(json.dumps(payload, ensure_ascii=False), file=sys.stderr)
        self.exit(EXIT_USAGE_ERROR)


def version_line():
    """`getbrolls <version> (Python <x.y.z>; data: wheel|checkout|missing)`."""
    origin = _paths.origin()
    label = "missing" if origin == "unknown" else origin
    return f"getbrolls {__version__} (Python {platform.python_version()}; data: {label})"


class _VersionAction(argparse.Action):
    """`--version`: imprime `version_line()` em stdout e sai com 0."""

    def __init__(self, option_strings, **kwargs):
        kwargs.setdefault("dest", argparse.SUPPRESS)
        kwargs.setdefault("default", argparse.SUPPRESS)
        super().__init__(option_strings, nargs=0, **kwargs)

    def __call__(self, parser, namespace, values, option_string=None):
        del namespace, values, option_string  # só imprime e sai
        print(version_line())
        parser.exit(0)


# Subparsers da última `build_parser()`: um erro de uso validado depois do parse
# (ex.: `permit --preset`) sai no mesmo formato do argparse daquele subcomando.
_SUBPARSERS: dict[str, argparse.ArgumentParser] = {}


def _check_preset_name(args):
    """`permit --preset <nome>` desconhecido é erro de uso, como no 2.5.0: sai
    antes de abrir, travar ou registrar o projeto — nenhum `brolls/` é criado. Nome
    embutido nem olha plugin; os de plugin vêm do manifesto (sem rodar código)."""
    name = getattr(args, "preset", None) if args.command == "permit" else None
    if not name or name in presets.PERMIT_PRESETS:
        return
    valid = presets.names()
    parser = _SUBPARSERS.get("permit")
    if name in valid or parser is None:
        return
    # O próprio argparse monta a mensagem, byte a byte como no 2.5.0 (quando `--preset`
    # tinha `choices=`), em qualquer versão do Python: aspas em cada nome e tudo.
    action = next(a for a in parser._actions if a.dest == "preset")  # pylint: disable=protected-access
    action.choices = valid
    try:
        parser._check_value(action, name)  # pylint: disable=protected-access
    except argparse.ArgumentError as exc:
        parser.error(str(exc))


def _add_client_arguments(p):
    """Flags de `client`: a pasta de cada cliente fica onde a pessoa escolher, registrada no GB_HOME."""
    p.add_argument(
        "--action",
        required=True,
        choices=["add", "list", "show", "remove"],
        help=(
            "add: create (or reuse) <root>/<slug>/ and register it; list/show: only read the registry and "
            "client.json; remove: unregister, without deleting the folder"
        ),
    )
    p.add_argument("--slug", help="Client slug: lowercase letters, numbers and - (add/show/remove)")
    p.add_argument("--name", help="Display name of the new client (add); without it, the slug")
    p.add_argument("--root", help="Existing folder, as an absolute path, where <root>/<slug>/ is created (add)")


def _add_template_arguments(p):
    """Flags de `template`: as receitas saíram daqui (agora `recipe`); as ações antigas só dizem o comando novo."""
    p.add_argument(
        "--action",
        required=True,
        choices=["freeze", "list", "show"],
        help="Old actions, which now only name the new command: freeze, list and show → recipe",
    )
    # A linha antiga inteira (`template --action freeze --from P --slug S …`) chega à recusa, nunca a
    # "argumentos não reconhecidos": as flags dela ficam aceitas e escondidas.
    for flag, dest in (("--from", "source"), ("--slug", "slug"), ("--client", "client"), ("--ref", "ref"),
                       ("--title", "title"), ("--by", "by")):  # fmt: skip
        p.add_argument(flag, dest=dest, help=argparse.SUPPRESS)
    p.add_argument("--engine-ref", dest="engine_ref", action="append", help=argparse.SUPPRESS)


def _add_recipe_arguments(p):
    """Flags de `recipe` (list e show só leem as pastas de receita dos clientes registrados)."""
    p.add_argument(
        "--action",
        required=True,
        choices=["list", "show"],
        help="list: the recipe versions of the registered clients; show: one version, with the sha256 of each file",
    )
    p.add_argument(
        "--ref",
        type=_checked(_recipe_ref),
        help="Recipe: <client>.<slug>[@N] or cat:getbrolls/recipe/<client>.<slug>@<N>; without @N, the latest (show)",
    )


def _add_environment_arguments(p):
    """Flags de `environment` (list só lê o inventário das pontes oficiais)."""
    p.add_argument(
        "--action",
        required=True,
        choices=["list"],
        help="list: the bridges of this installation, with version, sha256 of the pin and state",
    )


# Os comandos que já mostravam `--json` na ajuda. Nos outros ele é aceito e fica fora da ajuda e do
# `usage`: o erro de uso de um comando da 2.5 traz o `usage`, e o ouro da 2.5 o confere byte a byte.
_JSON_SHOWN = ("doctor", "setup", "capabilities", "profile")


def _add_json_flag(p, name):
    """`--json` em todo subcomando (contrato §2): a saída já é JSON; não muda nada nesta versão."""
    shown = "Accepted; the output is already JSON (reserved for the human mode)"
    p.add_argument("--json", action="store_true", help=shown if name in _JSON_SHOWN else argparse.SUPPRESS)


def machine_output(args, environ=None):
    """A saída tem que ser JSON de máquina? `--json` ou `GB_OUTPUT=json` (sem contar espaços em volta, como o aviso
    do `config`); outro valor não muda nada."""
    environ = os.environ if environ is None else environ
    return bool(getattr(args, "json", False)) or environ.get("GB_OUTPUT", "").strip() == "json"


def _add_setup_args(p):
    """Flags de `setup`: `--check`, `--upgrade` e `--where` se excluem."""
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="Only check, without installing anything")
    mode.add_argument(
        "--upgrade",
        choices=["ytdlp"],
        help="Update the yt-dlp of the managed runtime beyond the pinned version",
    )
    mode.add_argument(
        "--where",
        nargs="?",
        const="all",
        choices=["all", "venv", "tools"],
        help="Show where each part of the runtime is (JSON), without installing; with no value, all of them",
    )


def _add_doctor_args(p):
    """Flags de `doctor`."""
    # O SKILL.md diz que `--project` vai em todo comando, e a primeira chamada
    # do fluxo é o `doctor`: recusá-lo ali é contradizer a instrução logo na
    # largada. Aceito e ignorado — o diagnóstico é da instalação, não do projeto.
    p.add_argument(
        "--project",
        help="Accepted for consistency and ignored: doctor checks the installation, not the project",
    )
    p.set_defaults(project_not_operated=True)
    p.add_argument(
        "--live",
        action="store_true",
        help="Test real searches/refresh; may use API quota",
    )


def _add_plugins_more_args(p):
    """As flags de `plugins --action` depois do filtro de busca: `--all`, o pin, a confirmação."""
    p.add_argument(
        "--all",
        action="store_true",
        help=(
            "update: preview the updates of every plugin installed from a marketplace, with the command for "
            "each one (preview only; confirm by id)"
        ),
    )
    p.add_argument(
        "--commit",
        help=(
            "install/update: full sha (40 hex characters) of the commit to install; without it, the ref is "
            "resolved at the origin (update with --commit can go back to an earlier commit); "
            "marketplace-add/-update: commit of the index"
        ),
    )
    p.add_argument(
        "--ref",
        help=(
            "install/marketplace-add: branch, tag or refs/... to resolve at the origin (default HEAD); update "
            "resolves the same one"
        ),
    )
    p.add_argument("--subdir", help="install: plugin folder inside the git repository (example: plugins/demo)")
    p.add_argument(
        "--allow-rollback",
        action="store_true",
        help=(
            "marketplace-update: accept pinning a commit of the index that does not descend from the one pinned "
            "today (going back, or rewritten history)"
        ),
    )
    p.add_argument(
        "--path",
        help="check: folder of the plugin to validate (runs its register()); new: folder where the plugin is created",
    )
    p.add_argument(
        "--kind",
        choices=list(SCAFFOLD_KINDS),
        help="Type of the plugin generated by new: source, source with a download route, command or exporter",
    )
    p.add_argument(
        "--yes",
        action="store_true",
        help=(
            "Confirm enable/install/update/remove after showing the person the manifest, the permissions and the "
            "origin (or what is removed)"
        ),
    )
    p.add_argument(
        "--expect",
        help=(
            "sha256 shown in the preview (without --yes) of install/update, and of the enable of a plugin whose "
            "content changed after the pin (suspended or disabled); required with --yes, to confirm that the "
            "content did not change after the preview"
        ),
    )


def _add_plugins_args(p):
    """Flags de `plugins --action`: a ação, o plugin e de onde vem."""
    p.add_argument(
        "--action",
        required=True,
        choices=[
            "list",
            "enable",
            "disable",
            "check",
            "install",
            "update",
            "remove",
            "new",
            "marketplace-add",
            "marketplace-list",
            "marketplace-remove",
            "marketplace-update",
            "search",
        ],
        help=(
            "list: inventory, without running code; enable/disable: turn on/off by id; check: validate a folder; "
            "install/update: get the plugin from a folder or git, in two steps; remove: remove the folder and the "
            "state, in two steps; new: generate a minimal plugin; marketplace-add/-list/-remove/-update: plugin "
            "indexes pinned by commit; search: look in the cached indexes, with no network"
        ),
    )
    p.add_argument(
        "--id",
        help="Plugin id (enable/disable/update/remove/new); install: <id>@<marketplace> installs from the index",
    )
    p.add_argument(
        "--source",
        help=(
            "Local folder or git URL (https:// or git@) of the plugin to install (install) or of the marketplace "
            "repository (marketplace-add)"
        ),
    )
    p.add_argument(
        "--marketplace",
        help=("Marketplace name (marketplace-remove; marketplace-update and search, which use all of them without it)"),
    )
    p.add_argument("--query", help="search: part of the id, of the description or of the extension type to look for")
    _add_plugins_more_args(p)


def _add_x_args(p):
    """Flags de `x`: o plugin, o comando dele e os argumentos."""
    p.add_argument("plugin_id", nargs="?", metavar="plugin", help="Id of the plugin that owns the command")
    p.add_argument("plugin_command", nargs="?", metavar="command", help="Name of the plugin command")
    p.add_argument("--list", action="store_true", help="List the commands of the enabled plugins, without running them")
    p.add_argument("--project", help="Project folder that the command can read (read-only)")
    p.set_defaults(project_not_operated=True)
    p.add_argument(
        "--arg",
        action="append",
        metavar="KEY=VALUE",
        help="Command argument; repeat the flag to pass several",
    )


# Os subcomandos sem `--project` obrigatório, na ordem em que o parser os registra.
_TOOLCHAIN_NAMES = (
    "providers",
    "doctor",
    "plugins",
    "x",
    "setup",
    "capabilities",
    "profile",
    "client",
    "template",
    "recipe",
    "environment",
)


def _add_toolchain_subcommands(sub):
    """Acrescenta os subcomandos sem `--project` obrigatório.

    São eles: providers, doctor, plugins, x, setup, capabilities, profile, client, template, recipe e environment.
    """
    for name in _TOOLCHAIN_NAMES:
        p = sub.add_parser(name, help=SUMMARIES[name], description=SUMMARIES[name])
        _SUBPARSERS[name] = p
        _add_json_flag(p, name)
        adder = _TOOLCHAIN_ARGUMENTS.get(name)
        if adder is not None:
            adder(p)


PROFILE_ACTIONS = ("show", "trust", "untrust")


def _profile_renamed(args):
    """`profile <ação> [arquivo]`, a forma posicional antiga: o `Rename` dela ou `None`."""
    # `arg`, nunca `token`: o ruff (S105) lê `token == "--action"` como senha escrita no código.
    if any(arg == "--action" or arg.startswith("--action=") for arg in args):
        return None
    word = next((arg for arg in args if arg in PROFILE_ACTIONS), None)
    if word is None:
        return None
    return Rename(
        f"profile {word}",
        f"profile --action {word}",
        "profile_positional",
        tail=" The getbrolls.toml goes in `--path`.",
        suggestion=f"--action {word}",
    )


def _add_profile_args(p):
    """Flags de `profile --action show|trust|untrust`."""
    p.add_argument(
        "--action",
        required=True,
        choices=list(PROFILE_ACTIONS),
        help="show: value and origin of each field; trust: trust it (preview, then --yes --expect); untrust: undo it",
    )
    p.add_argument("--path", help="Path of the getbrolls.toml (default: the one found)")
    p.add_argument("--project", help="Folder where the search for getbrolls.toml starts (before the current folder)")
    # `--project` só dá o ponto de partida da busca: o comando não opera sobre o projeto nem lê o seu layout.
    p.set_defaults(project_not_operated=True)
    p.add_argument("--yes", action="store_true", help="trust: confirm after showing the preview to the person")
    p.add_argument("--expect", help="trust: sha256 shown in the preview; required with --yes")
    # A forma posicional antiga (`profile show [arquivo]`) recusa com o comando novo.
    p.add_argument("legacy", nargs="*", help=argparse.SUPPRESS)
    p.renamed = _profile_renamed


# Comandos de projeto em que um grupo de flags (os `dest` do argparse) substitui `--project`:
# `init --client C --slug S` cria o projeto em `<pasta do cliente>/projetos/<slug>/`.
PROJECT_ALTERNATIVES: dict[str, tuple[tuple[str, ...], ...]] = {"init": (("client", "slug"),)}
_PROJECT_HELP = "Project folder that holds brolls/, outside the skill installation"


# As flags próprias de cada subcomando de `_add_toolchain_subcommands` (os demais só têm `--json`).
_TOOLCHAIN_ARGUMENTS = {
    "doctor": _add_doctor_args,
    "plugins": _add_plugins_args,
    "x": _add_x_args,
    "setup": _add_setup_args,
    "profile": _add_profile_args,
    "client": _add_client_arguments,
    "template": _add_template_arguments,
    "recipe": _add_recipe_arguments,
    "environment": _add_environment_arguments,
}


def build_parser():
    """Monta o parser: opções globais e um subparser por subcomando, com as flags específicas de cada um."""
    parser = GbArgumentParser(
        prog="getbrolls",
        description="getbrolls: search, review and collect shots by source.",
        epilog="Use `<subcommand> --help` for the arguments of each stage.",
    )
    parser.add_argument(
        "--env-file",
        help="Explicit .env file; without it: GB_ENV_FILE, then the .env of the checkout, then $GB_HOME/.env",
    )
    parser.add_argument(
        "--profile",
        help=(
            "Explicit getbrolls.toml, or `off` to use no profile; without it: GB_PROFILE, then the "
            "getbrolls.toml found from --project and from the current folder"
        ),
    )
    parser.add_argument(
        "--version",
        action=_VersionAction,
        help="Show the installed version, the Python version and the origin of the data (wheel or checkout), and exit",
    )
    sub = parser.add_subparsers(dest="command", required=True)
    _add_toolchain_subcommands(sub)
    for name in (
        "status",
        "search",
        "resolve",
        "inspect",
        "preview",
        "approve",
        "permit",
        "reject",
        "fetch",
        "verify",
        "review",
        "import-review",
        "init",
        "migrate",
        "init-rules",
        "rules",
        "init-brief",
        "brief",
        "remember",
        "references",
        "learn",
        "library",
        "browser-plan",
        "queue",
        "serve",
        "deliver",
        "roteiro",
        "assets",
        "export",
        "analysis",
    ):
        p = sub.add_parser(name, help=SUMMARIES[name], description=SUMMARIES[name])
        _SUBPARSERS[name] = p
        _add_json_flag(p, name)
        alternatives = PROJECT_ALTERNATIVES.get(name, ())
        p.add_argument(
            "--project",
            required=not alternatives,
            help=_PROJECT_HELP
            if not alternatives
            else "Folder of the new project (or --client and --slug: <client folder>/projetos/<slug>/)",
        )
        _add_project_subcommand_args(p, name)

    return parser


def _check_project_alternatives(args):
    """`--project` ou um grupo completo de `PROJECT_ALTERNATIVES`, nunca nenhum; `--slug` nunca com `--project`."""
    groups = PROJECT_ALTERNATIVES.get(args.command, ())
    if not groups:
        return
    # Cada subparser é um `GbArgumentParser` (o `add_subparsers` herda a classe): o `error` aceita `suggestion`.
    parser = cast("GbArgumentParser", _SUBPARSERS[args.command])
    project = getattr(args, "project", None)
    if project == "":
        parser.error("argument --project: must not be empty (give the project folder)", suggestion="--project")
    # lenient: dynamic getattr over argparse flag names, not an existence check on a path
    if project is None and not any(all(getattr(args, dest, None) for dest in group) for group in groups):
        named = " or ".join(" and ".join(f"--{dest.replace('_', '-')}" for dest in group) for group in groups)
        parser.error(f"the following arguments are required: --project (or {named})", suggestion="--project")
    if project is not None and getattr(args, "slug", None):
        parser.error(
            "argument --slug: not allowed with argument --project (with --project, the folder is already the project)"
        )


def parse_args(argv=None):
    """Interpreta o argv da CLI e valida as alternativas de projeto."""
    args = build_parser().parse_args(argv)
    _check_project_alternatives(args)
    return args
