"""Public contracts of the SDK: what an extension hands to the registry."""

import copy
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

from .. import vocab
from .._paths import strict_is_dir, strict_is_file
from ..http import ProviderError
from . import names
from .errors import ApiError

# Changes only in a major version of getbrolls. A plugin declares the same number in `sdk_api`. Public constant of
# the SDK, equal to the `sdk_api` of `schemas/plugin_manifest.schema.json` (the registry test checks both).
SDK_API = 1
# Owner of the built-ins in the registry; no plugin can use this id.
CORE = "core"
# Ids that no plugin can use: the one of the core and the names that getbrolls keeps for its own
# concepts (client, catalog, direction, template, project, style and recipe), so that `[cliente:x]`
# or `[estilo:x]` in a script never becomes a directive of a plugin.
RESERVED_IDS = (CORE, "cliente", "catalogo", "direcao", "template", "projeto", "estilo", "recipe", "receita")
# Official plugins: the environments and the analyzers that come with getbrolls. No plugins folder
# loads one of these ids (the manifest is refused); `plugins --action new` and every marketplace index,
# of any tier, refuse them too (and the prefix `<official>_`, see `official_claim`).
OFFICIAL_ENVIRONMENTS = ("hyperframes", "davinci")
OFFICIAL_IDS = (*OFFICIAL_ENVIRONMENTS, "asr", "analysis_vision", "analysis_audio", "analysis_ocr", "analysis_game")
# Environments whose official bridge comes in the package of this version: the `choices` of `--env` come from here
# (a constant of the core: building the parser never reads data or runs plugin code). The test checks that it is
# equal to `official_pins.PINS` and to the manifests in `plugins/bridges/` and `plugins/getbrolls/`.
SHIPPED_ENVIRONMENTS = ("hyperframes",)


def official_claim(ident: str) -> str | None:
    """The official id that `ident` claims (the id itself or the prefix `<official>_`), or `None`.

    `hyperframes` and `hyperframes_media` belong to getbrolls; `davinci2` and `hyper_frames` do not start with
    `<official>_` and stay free."""
    for official in OFFICIAL_IDS:
        if ident == official or ident.startswith(f"{official}_"):
            return official
    return None


# The pattern lives in the leaf module `names` (the script reads it without going through here); the
# same object is still accessible as `contracts.NAME_RE`.
NAME_RE = names.NAME_RE
MATCH_KINDS = vocab.MATCH_KINDS
MEDIA_KINDS = vocab.MEDIA_KINDS
# Areas of the project where a plugin command can write through the core API, when the approved
# pin has them in `permissions.project_write`.
ANALYSIS_AREA = "analysis"
# "preview": the route can bring working media for review. "fetch": bringing the
# file consumes a license or quota, so it only runs in `fetch`, after approval and permit.
ROUTE_STAGES = ("preview", "fetch")
# Types of media that a plugin resolver can find. Never "aroll" (the recording
# belongs to the person) or "marca" (brand and beat are decided only by the roots of the core).
RESOLVER_KINDS = ("sfx", "musica")


class PluginError(ProviderError):
    """The only plugin exception whose text reaches the person: `raise PluginError("Set X...")`.

    The core shows `Plugin <id>: <message>`, on one line, without control characters,
    with `redact()` applied, the value of each `permissions.env` variable replaced by
    `[REDACTED]` and at most 300 characters. Use the class itself (a subclass does not
    count) with a single text argument. Any other exception appears only by its type.

    Args:
        message: a sentence for the person that says what to do (for example, which variable to set).
    """


@dataclass(frozen=True)
class ProviderCapabilities:  # pylint: disable=too-many-instance-attributes  # public contract: one field per capability
    """What a source can do: search, URL, media types, transport, hosts and route.

    Attributes:
        search: the source answers `search`.
        resolve_url: the source turns one of its URLs into a candidate (`resolve`).
        media_kinds: media types that it returns (`"video"`, `"image"`).
        match_kind: `"literal"` (what the search asked for) or `"illustrative"` (it illustrates the topic).
        env_key: environment variable that the source needs, or `None`.
        transport: label of the transport (`https`, `local`...), only for display.
        url_hosts: hosts whose URLs `resolve` accepts; each host has a single owner.
        seek: label of the type of time seek that the source offers, only for display.
        download: the core can download `media_url` directly; `False` in a metadata-only source.
        route: name of the route (of the same plugin) that delivers the file, or `None`.
    """

    search: bool = False
    resolve_url: bool = False
    media_kinds: tuple[str, ...] = ("video",)
    match_kind: str = "literal"
    env_key: str | None = None
    transport: str = "https"
    url_hosts: tuple[str, ...] = ()
    seek: str = "unsupported"
    download: bool = True
    # Name of the route (of the same plugin) that delivers the file of this source's candidates.
    route: str | None = None


@dataclass(frozen=True)
class Preset:
    """Known conditions of use of a source, with the page where you check them.

    Attributes:
        name: name of the preset, used in `permit --preset`.
        url: page of the source with the conditions.
        text: the conditions; it ends in `check the source page: <url>`.
    """

    name: str
    url: str
    text: str


class Provider(Protocol):
    """Source of candidates: it searches, resolves a URL and refreshes the file of a candidate.

    Attributes:
        name: name of the source (the plugin id or `<id>_...`).
        capabilities: what the source can do.
    """

    name: str
    capabilities: ProviderCapabilities

    def search(self, query: str, limit: int, media: str) -> list[dict]:
        """Search for candidates for `query`.

        Args:
            query: the text of the search.
            limit: how many candidates, at most.
            media: `"video"` or `"image"`.

        Returns:
            Candidates built with `api.candidate` (the core rewrites what does not belong to the source).

        Raises:
            PluginError: with the sentence that says what the person has to do (for example, set the key).
        """
        ...

    def resolve(self, url: str) -> dict | None:
        """Turn a URL of this source into a candidate.

        Args:
            url: URL of a host in `capabilities.url_hosts`.

        Returns:
            The candidate, or `None` when the URL is not of a known item.

        Raises:
            PluginError: with the sentence that says what the person has to do.
        """
        ...

    def refresh(self, item: dict) -> dict:
        """Refresh the address of the file of a candidate.

        Args:
            item: copy of the candidate stored in the project.

        Returns:
            The candidate with the current `media_url` (the core only uses that field).

        Raises:
            PluginError: with the sentence that says what the person has to do.
        """
        ...


@dataclass(frozen=True)
class RouteResult:
    """The file that the route brought to the working folder, and the license that it recorded.

    Attributes:
        path: file inside the working folder of the route.
        license: text of the license (up to 500 characters), or `None`.
    """

    path: Path
    license: str | None = None


class Route(Protocol):  # pylint: disable=too-few-public-methods  # Protocol of the public contract
    """Brings the file of a candidate to the working folder, in the stage `stage`.

    Attributes:
        name: name of the route (the plugin id or `<id>_...`).
        stage: `"preview"` (working media for review) or `"fetch"` (only after
            approval and permit, when bringing the file consumes a license or quota).
    """

    name: str
    stage: str

    def prepare(self, item: dict, workdir: Path) -> RouteResult:
        """Write the file of `item` inside `workdir` and say where it is.

        Args:
            item: copy of the candidate.
            workdir: working folder of this route; use `api.download`/`api.local_file`.

        Returns:
            The file that it brought and the recorded license.

        Raises:
            PluginError: with the sentence that says what the person has to do.
        """
        ...


def _has_text_id(beat: object) -> bool:
    """The beat is an object with a text `id`: only that one can be in a set of retired ids."""
    return isinstance(beat, dict) and isinstance(beat.get("id"), str)


class AnalysisAccess:
    """`ctx.analysis`: the files in `analysis/` of the project, through the core API.

    Reading is always allowed. Writing requires `"analysis"` in `permissions.project_write` of
    the pin approved at enable (not of the manifest on disk) and `--project`. The core validates each
    document, forces `schema`, `media_id`, `created`, `time_unit` and `producer.tool` (the plugin
    id), and writes without following a link and only under the lock `analysis/.lock`. `media.json` belongs
    to the core and never goes through here. The permission is an auditable declaration, not a
    sandbox: the plugin runs in the same process as getbrolls.

    Attributes:
        plugin_id: id of the plugin that owns the command.
        writable: whether the approved pin gave `project_write: ["analysis"]` to the plugin.
    """

    def __init__(self, plugin_id: str, project: Path | None, writable: bool) -> None:
        """Access of `plugin_id` to `analysis/` of `project`.

        Args:
            plugin_id: id of the plugin that owns the command.
            project: project folder already resolved, or `None` without `--project`.
            writable: whether the approved pin allows writing to `analysis/`.
        """
        self.plugin_id = plugin_id
        self.writable = writable
        self._root = project

    def _refuse(self, text: str) -> ApiError:
        return ApiError(f"Plugin {self.plugin_id}: {text}")

    def _project(self) -> Path:
        if self._root is None:
            raise self._refuse("ctx.analysis needs --project.")
        return self._root

    def _can_write(self) -> Path:
        project = self._project()
        if not self.writable:
            raise self._refuse(
                'writing to analysis/ needs permissions.project_write with "analysis" in the manifest, approved when '
                f"the plugin was enabled (plugins --action enable --id {self.plugin_id})."
            )
        return project

    def media_id(self, rel: str) -> str:
        """The `media_id` of the media `rel` (a path relative to the project, such as `aroll/c01.mp4`).

        With write permission, it registers the media when needed (the full sha256 only
        runs when the file changed); without it, it only finds media that is already registered.

        Args:
            rel: path relative to the project, with `/`.

        Returns:
            The 16 hex digits of the `media_id`.

        Raises:
            ApiError: without `--project`, an unsafe path, or media that is not registered (without permission).
        """
        from .. import analysis

        project = self._project()
        try:
            if self.writable:
                return analysis.ensure_media(project, rel)["media_id"]
            entry = analysis.lookup(project, rel)
        except ValueError as exc:
            raise self._refuse(str(exc)) from None
        if entry is None:
            raise self._refuse(f"{rel} is not registered in analysis/; run analysis --action register --path {rel}.")
        return entry["media_id"]

    def read(self, media_id: str, name: str) -> dict | None:
        """Validated copy of the component `name` (`transcript`, `scenes`...) of the media.

        Returns:
            The document, or `None` when it does not exist yet.

        Raises:
            ApiError: without `--project`, or a file outside the contract.
        """
        from .. import analysis

        project = self._project()
        try:
            return analysis.read_component(project, media_id, name)
        except ValueError as exc:
            raise self._refuse(str(exc)) from None

    def write(
        self, media_id: str, name: str, doc: dict, *, model: str | None = None, version: str | None = None
    ) -> None:
        """Write the component `name` of the media, with the plugin as `producer.tool`.

        Args:
            media_id: `media_id` of a media file already in the index (`media_id(rel)`).
            name: `transcript`, `scenes`, `silence`, `speakers` or `visual`; never `media`.
            doc: the document; `schema`, `media_id`, `created`, `time_unit` and `producer` belong to the core.
            model: model used (goes to `producer.model`).
            version: version of the model or of the plugin (goes to `producer.version`).

        Raises:
            ApiError: without permission or without `--project`, media outside the index, an invalid `name`
                or a document outside the contract (with the code, such as `MISSING_REASON`).
        """
        from .. import analysis

        project = self._can_write()
        if name == "media":
            raise self._refuse("media.json belongs to the core; write the other components (transcript, scenes...).")
        producer = {"tool": self.plugin_id, "model": model, "version": version}
        try:
            analysis.write_component(project, media_id, name, doc, producer=producer)
        except ValueError as exc:
            raise self._refuse(str(exc)) from None

    def write_markers(self, markers: list[dict], *, model: str | None = None, version: str | None = None) -> None:
        """Replace the markers of this plugin in `analysis/markers.json`; the ones from other producers stay.

        Args:
            markers: markers from `schemas/markers.schema.json`; `producer` belongs to the core.
            model: model used (goes to `producer.model`).
            version: version of the model or of the plugin (goes to `producer.version`).

        Raises:
            ApiError: without permission or without `--project`, media outside the index or an invalid marker.
        """
        from .. import analysis

        project = self._can_write()
        producer = {"tool": self.plugin_id, "model": model, "version": version}
        try:
            analysis.write_markers(project, producer, markers)
        except ValueError as exc:
            raise self._refuse(str(exc)) from None


def _approved_areas(permissions: dict | None) -> tuple[str, ...]:
    areas = permissions.get("project_write") if isinstance(permissions, dict) else None
    return tuple(area for area in areas if isinstance(area, str)) if isinstance(areas, list) else ()


class CommandContext:
    """What a plugin command sees of the project: copies, and `analysis/` through the core API.

    Attributes:
        plugin_id: id of the plugin that owns the command.
        project: project folder (`--project`), or `None`.
    """

    def __init__(self, plugin_id: str, project: Path | None, permissions: dict | None = None) -> None:
        """Context of the command of `plugin_id` on `project`.

        Args:
            plugin_id: id of the plugin that owns the command.
            project: project folder already resolved, or `None` without `--project`.
            permissions: the permissions approved in the pin of the plugin (not the ones in the manifest on disk).
        """
        self.plugin_id = plugin_id
        self.project = project
        self._analysis = AnalysisAccess(plugin_id, project, ANALYSIS_AREA in _approved_areas(permissions))

    @property
    def analysis(self) -> AnalysisAccess:
        """Read (always) and write (with `project_write: ["analysis"]` approved) in `analysis/`."""
        return self._analysis

    def candidates(self) -> list[dict]:
        """Copy of the candidates of the project.

        Returns:
            The candidates, or an empty list without a project or without `brolls/`.
        """
        if self.project is None or not strict_is_dir(self.project / "brolls"):
            return []
        from ..ledger import Ledger

        return copy.deepcopy(Ledger(self.project, recover=False).data["items"])

    def brief(self) -> dict | None:
        """The JSON of BRIEF.md without the beats retired by the script: the same beats as `status`.

        It leaves out exactly what `retired_beat_ids()` lists (a single predicate); a beat marked
        `retired` whose id does not follow the format stays visible and never disappears silently.

        Returns:
            A copy of the brief, or `None` without a project or without BRIEF.md.
        """
        if self.project is None:
            return None
        from ..brief_source import brief_path, load_brief

        if not strict_is_file(brief_path(self.project)):
            return None
        data = copy.deepcopy(load_brief(self.project))
        beats = data.get("beats") if isinstance(data, dict) else None
        retired = set(self.retired_beat_ids())
        if isinstance(beats, list) and retired:
            # An id that is not text (list, object, number) is never retired and never breaks the read.
            data["beats"] = [b for b in beats if not (_has_text_id(b) and b["id"] in retired)]
        return data

    def retired_beat_ids(self) -> list[str]:
        """Ids of the retired beats (`"retired": true`), for a plugin that needs the history.

        Returns:
            The ids, in the order of BRIEF.md and without repetition; empty without a project.
        """
        if self.project is None:
            return []
        from ..brief_source import load_brief, retired_beat_ids

        retired = retired_beat_ids(self.project)
        if not retired:
            return []
        beats = load_brief(self.project).get("beats") or []
        ordered = [b["id"] for b in beats if _has_text_id(b) and b["id"] in retired]
        return list(dict.fromkeys(ordered))


@dataclass(frozen=True)
class CommandSpec:
    """Plugin command: name, one-line help and `handler(args, ctx) -> dict`.

    Attributes:
        name: name of the command (`x <plugin> <command>`).
        help: required sentence of 1 to 200 characters that says what the command does.
        handler: receives each `--arg NAME=VALUE` and the `CommandContext`; returns a JSON object.
    """

    name: str
    help: str
    handler: Callable[[dict, CommandContext], dict]


@dataclass(frozen=True)
class MediaRequest:
    """Media that the export needs: the core resolves `media_id` and writes it to `dest`.

    Attributes:
        media_id: logical id in the media table of the plan, never a path.
        dest: relative POSIX path, inside `assets/`.
    """

    media_id: str  # logical id in the media table of the plan, never a path
    dest: str  # relative POSIX path, inside "assets/"


@dataclass(frozen=True)
class ExportResult:
    """What an exporter returns: text and media requests; the core is the one that writes.

    Attributes:
        files: relative path → UTF-8 text of each file of the export.
        media: media requests that the core copies to `assets/`.
        notes: one-line warnings for the person.
    """

    files: dict[str, str]  # relative path -> UTF-8 text
    media: list[MediaRequest] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class ResolverHit:
    """File that a resolver found inside `permissions.paths`.

    Attributes:
        path: absolute path, inside `permissions.paths`.
        license: reported license, only as text: it never counts as a permit.
    """

    path: str | Path  # absolute, inside permissions.paths
    license: str | None = None  # for information only: it never counts as a permit


class Exporter(Protocol):  # pylint: disable=too-few-public-methods  # Protocol of the public contract
    """Function that turns a plan into text files and media requests."""

    def __call__(self, plan: dict, options: dict) -> ExportResult:
        """Export a copy of the plan.

        Args:
            plan: copy of the export plan (`schemas/export_plan.schema.json`).
            options: copy of the options of the command (`{"args": {...}}`).

        Returns:
            The text files and the media requests of the export.

        Raises:
            PluginError: with the sentence that says what the person has to do.
        """
        ...


class Resolver(Protocol):  # pylint: disable=too-few-public-methods  # Protocol of the public contract
    """Function that finds a sound or music file by name inside `permissions.paths`."""

    def __call__(self, kind: str, name: str) -> ResolverHit | None:
        """Look for the file `name` of the type `kind`.

        Args:
            kind: one of `RESOLVER_KINDS` (`"sfx"`, `"musica"`).
            name: the name that the plan asked for.

        Returns:
            The file that it found, or `None`.

        Raises:
            PluginError: with the sentence that says what the person has to do.
        """
        ...


@dataclass(frozen=True)
class ExporterSpec:
    """Plugin exporter: name, one-line description and `export(plan, options)`.

    Attributes:
        name: name of the exporter.
        description: sentence of 1 to 200 characters.
        export: the `Exporter` function.
    """

    name: str
    description: str
    export: Callable[[dict, dict], ExportResult]


@dataclass(frozen=True)
class ResolverSpec:
    """Plugin resolver: name, accepted media types and `resolve(kind, name)`.

    Attributes:
        name: name of the resolver.
        kinds: types in `RESOLVER_KINDS` that it handles.
        resolve: the `Resolver` function.
    """

    name: str
    kinds: tuple[str, ...]
    resolve: Callable[[str, str], ResolverHit | None]


@dataclass(frozen=True)
class EnvironmentSpec:
    """Bridge of an environment (reserved for official plugins in this version): two pure functions.

    The core writes everything; the bridge never touches disk, network or process. `package(handoff)` receives a
    copy of `handoff.json` and returns `{"files": {path: text}, "notes": [...]}`, with the paths
    inside `<environment>/`; `readback(view)` receives the view of the project folder built by the core's
    single reader and returns `{"state", "artifacts", "renders", "scenes", "problems", "env_detail"}`
    (`sdk.bridges` checks both outputs).

    Attributes:
        name: id of the environment (the same as the official plugin).
        description: sentence of 1 to 200 characters.
        package: `package(handoff) -> dict`.
        readback: `readback(view) -> dict`.
    """

    name: str
    description: str
    package: Callable[[dict], dict]
    readback: Callable[[dict], dict]
