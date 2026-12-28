"""Object handed to the plugin's `register(api)`: the only way into the registry."""

import json
import logging
import os
import re
from collections.abc import Callable, Sequence
from pathlib import Path, PurePath
from typing import TYPE_CHECKING, Any, cast
from urllib.parse import urlsplit

from .. import _paths, effects, logs
from .. import http as core_http
from ..http import ProviderError, get_json, public_url
from ..models import candidate as core_candidate
from ..rules import home_dir
from ..runtime import record_warning
from . import guard, safe_copy
from .contracts import (
    CommandContext,
    CommandSpec,
    EnvironmentSpec,
    Exporter,
    ExporterSpec,
    Provider,
    Resolver,
    ResolverSpec,
    Route,
)
from .errors import ApiError
from .files import bad_file_name, checked_roots, resolved_roots
from .kinds import SUPPORTED_PLURAL, singular

if TYPE_CHECKING:
    from .registry import Registry

_log = logs.get("sdk")

# Binds `api.download`/`api.local_file` of a plugin to the folder of the running route. It lives in
# `guard`, which uses it in `route_call`; it is still reachable here as it always was.
route_scope = guard.route_scope

# Simple extension (a dot + 1-8 lowercase letters/digits) used to name the file
# copied by `api.local_file` as `local<suffix>`; anything else becomes `.bin`.
SUFFIX_RE = re.compile(r"\.[a-z0-9]{1,8}")

# Name of an HTTP header (RFC 7230 token): letters, digits and the symbols below, without
# a space or a colon, which is what `http.client.putheader` accepts as a name.
HEADER_NAME_RE = re.compile(r"[!#$%&'*+.^_`|~0-9A-Za-z-]+")

# Transport names that a plugin never chooses: letting Host through would open domain
# fronting outside permissions.network (the TLS connection goes to the validated host,
# but the origin server routes by whatever Host it gets); the others change how the
# body/keep-alive of the connection is read, which is not for the plugin to decide either.
_FORBIDDEN_HEADER_NAMES = frozenset({"host", "content-length", "transfer-encoding", "connection"})

# Character ranges forbidden in the value of an HTTP header: control chars (including
# `\r`/`\n`/NUL) and DEL, plus everything outside latin-1.
_HEADER_CONTROL_MAX = 0x1F
_HEADER_DEL = 0x7F
_HEADER_LATIN1_MAX = 0xFF


def _bad_header_value_char(value):
    """`True` when `value` has a character that cannot go in an HTTP header.

    Control chars (`0x00`-`0x1f`, including `\\r`/`\\n`/NUL, and `0x7f`) or outside
    latin-1 (`>0xff`), checked character by character, never with
    `value.encode("latin-1")` inside a `try/except UnicodeEncodeError`: the stdlib
    `UnicodeEncodeError` includes the value itself in its `repr`, and an
    `except` that catches it leaves that in `exc.__context__` even when the new
    exception is raised with `from None` (which only clears `__cause__`/`__suppress_context__`).
    """
    return any(
        ord(char) <= _HEADER_CONTROL_MAX or ord(char) == _HEADER_DEL or ord(char) > _HEADER_LATIN1_MAX for char in value
    )


def ignored_paths(manifest):
    """Entries of `permissions.paths` that, on this system, point to the root of a
    disk, a mount point, the home folder or a folder above it, and that `api.local_file`
    ignores. It only reads the manifest and the disk; it does not run plugin code."""
    try:
        return checked_roots(manifest["permissions"]["paths"])[1]
    except (OSError, RuntimeError, ValueError):
        return []


class PluginApi:  # pylint: disable=too-many-instance-attributes  # the official origin changes only the data folder
    """What the plugin's `register(api)` receives.

    It registers only what the manifest declared, with the id as prefix, and gives access to the
    network, variables and files within the permissions of the manifest.

    Attributes:
        plugin_id: id of the plugin, as in the manifest.
    """

    def __init__(
        self, manifest: dict, registry: "Registry", *, pin: dict | None = None, official: bool = False
    ) -> None:
        """Prepare the API of the plugin `manifest["id"]` on top of `registry`.

        Args:
            manifest: manifest already validated by `read_manifest`.
            registry: registry where the plugin will register what it declared.
            pin: entry of the plugin in `plugins.json`, passed by the core at load; with
                it, a root of `permissions.paths` that today resolves to a place other than
                the one at enable is ignored. Without it (`plugins check`), the root
                resolved now counts.
            official: official plugin; its data folder is `plugin-data/_official/<id>`, never the
                `plugin-data/<id>` that a local plugin with the same id may have left behind.
        """
        self.plugin_id = manifest["id"]
        self._data_parts = ("_official", manifest["id"]) if official else (manifest["id"],)
        self._manifest = manifest
        self._registry = registry
        self._registered = {kind: set() for kind in SUPPORTED_PLURAL}
        # Roots of `permissions.paths` resolved only once per instance (at first
        # use): a root swapped for a link after that does not change where `local_file` looks.
        self._root_cache: tuple[list[Path], list[str]] | None = None
        self._pin = pin
        # Some root was ignored because it changed since enable (this changes the refusal of local_file).
        self._roots_changed = False
        guard.remember_env(self.plugin_id, manifest["permissions"]["env"])

    def _own(self, kind, name):
        if name not in self._manifest["contributes"][kind]:
            raise ApiError(f"Plugin {self.plugin_id}: {singular(kind)} {name!r} is not declared in contributes.{kind}.")
        if name != self.plugin_id and not str(name).startswith(self.plugin_id + "_"):
            raise ApiError(f"Plugin {self.plugin_id}: names must be {self.plugin_id} or start with {self.plugin_id}_.")

    def provider(self, provider: Provider) -> None:
        """Register a source declared in `contributes.providers`.

        Args:
            provider: object with `name`, `capabilities` and the methods of `Provider`.

        Raises:
            ApiError: the name is not in `contributes.providers`, or it is not the plugin id
                and does not start with `<id>_`.
            RegistryError: the registry refused the source (name or host already taken,
                capabilities outside the contract).
        """
        name = getattr(provider, "name", None)
        self._own("providers", name)
        self._registry.add_provider(provider, owner=self.plugin_id)
        self._registered["providers"].add(name)

    def preset(self, name: str, url: str, text: str) -> None:
        """Register a conditions preset declared in `contributes.presets`.

        Args:
            name: name of the preset (the plugin id or `<id>_...`).
            url: page of the source where the person checks the conditions.
            text: conditions; must end with `check the source page: <url>`.

        Raises:
            ApiError: the name is not declared or does not have the plugin's prefix.
            RegistryError: the registry refused the preset (name taken, text out of format).
        """
        self._own("presets", name)
        self._registry.add_preset(name, url, text, owner=self.plugin_id)
        self._registered["presets"].add(name)

    def route(self, route: Route) -> None:
        """Register a route declared in `contributes.routes`.

        Args:
            route: object with `name`, `stage` (`"preview"` or `"fetch"`) and `prepare(item, workdir)`.

        Raises:
            ApiError: the name is not declared or does not have the plugin's prefix.
            RegistryError: the registry refused the route (name taken, invalid stage, no `prepare`).
        """
        name = getattr(route, "name", None)
        self._own("routes", name)
        self._registry.add_route(route, owner=self.plugin_id)
        self._registered["routes"].add(name)

    # `help` is the name of the field in the public contract (CommandSpec) and the keyword of this API.
    def command(
        self,
        name: str,
        handler: Callable[[dict, CommandContext], dict],
        help: str,  # noqa: A002  # pylint: disable=redefined-builtin  # public keyword of the API
    ) -> None:
        """Register a command declared in `contributes.commands`.

        Args:
            name: name of the command, called as `x <plugin> <command>`.
            handler: `handler(args, ctx) -> dict`, with `args` coming from `--arg NAME=VALUE`.
            help: required sentence of 1 to 200 characters that says what the command does.

        Raises:
            ApiError: the name is not in `contributes.commands`.
            RegistryError: the registry refused the command (invalid or taken name, empty help).
        """
        # A command does not follow the prefix rule: `getbrolls x <plugin> <command>` already gives the namespace.
        if name not in self._manifest["contributes"]["commands"]:
            raise ApiError(f"Plugin {self.plugin_id}: command {name!r} is not declared in contributes.commands.")
        self._registry.add_command(CommandSpec(name, help, handler), owner=self.plugin_id)
        self._registered["commands"].add(name)

    def exporter(self, name: str, export: Exporter, description: str) -> None:
        """Register an exporter.

        Args:
            name: name of the exporter (the plugin id or `<id>_...`).
            export: `export(plan, options) -> ExportResult`.
            description: sentence of 1 to 200 characters.

        Raises:
            ApiError: the name is not declared or does not have the plugin's prefix.
            RegistryError: the registry refused the exporter.
        """
        self._own("exporters", name)
        self._registry.add_exporter(ExporterSpec(name, description, export), owner=self.plugin_id)
        self._registered["exporters"].add(name)

    def environment(
        self, name: str, package: Callable[[dict], dict], readback: Callable[[dict], dict], description: str
    ) -> None:
        """Register the bridge of an environment (only an official plugin contributes `environments` in this version).

        Args:
            name: the id of the environment (the id of the official plugin).
            package: `package(handoff) -> {"files": {...}, "notes": [...]}`, a pure function.
            readback: `readback(view) -> {"state", ...}`, a pure function.
            description: sentence of 1 to 200 characters.

        Raises:
            ApiError: the name is not declared or does not have the plugin's prefix.
            RegistryError: the registry refused the bridge.
        """
        self._own("environments", name)
        self._registry.add_environment(EnvironmentSpec(name, description, package, readback), owner=self.plugin_id)
        self._registered["environments"].add(name)

    def resolver(self, name: str, resolve: Resolver, kinds: Sequence[str]) -> None:
        """Register a resolver.

        The roots are those of `permissions.paths` that are valid on this system, checked
        as in `api.local_file` and kept in the registry together with the resolver.

        Args:
            name: name of the resolver (the plugin id or `<id>_...`).
            resolve: `resolve(kind, name) -> ResolverHit | None`.
            kinds: non-empty list, without repetition, of `RESOLVER_KINDS`.

        Raises:
            ApiError: the name is not declared, does not have the plugin's prefix, or
                `permissions.paths` could not be resolved.
            RegistryError: the registry refused the resolver.
        """
        self._own("resolvers", name)
        try:
            roots = tuple(str(root) for root in self._roots())
        except (OSError, RuntimeError, ValueError) as exc:
            raise ApiError(
                f"Plugin {self.plugin_id}: permissions.paths could not be resolved ({type(exc).__name__})."
            ) from None
        spec = ResolverSpec(name, cast("tuple[str, ...]", kinds), resolve)
        self._registry.add_resolver(spec, owner=self.plugin_id, roots=roots, roots_changed=self._roots_changed)
        self._registered["resolvers"].add(name)

    def candidate(self, provider: str, source_id: object, title: str, source_url: str | None = None) -> dict:
        """Empty candidate of the source `provider` (the plugin's own), in the format of the core.

        Args:
            provider: name of a source in `contributes.providers`.
            source_id: id of the item at the source (becomes text).
            title: title of the item.
            source_url: public page of the item; a URL that has a credential or is not https becomes `None`.

        Returns:
            The candidate, with `id` `"<provider>:<source_id>"`, ready for `search`/`resolve` to return.

        Raises:
            ApiError: `provider` is not in `contributes.providers`.
        """
        if provider not in self._manifest["contributes"]["providers"]:
            raise ApiError(f"Plugin {self.plugin_id}: candidate from an undeclared source {provider!r}.")
        return core_candidate(provider, str(source_id), title, public_url(source_url, strict=True))

    def env(self, key: str) -> str | None:
        """Value of the variable `key`, which must be in `permissions.env`.

        Same precedence as the variables of the core: the real environment of the process wins
        when it has a value; otherwise, what `.env` kept for THIS plugin (never
        exported to the environment).

        Args:
            key: name of the variable.

        Returns:
            The value, or `None` when it is not set anywhere.

        Raises:
            ApiError: `key` is not in `permissions.env`.
        """
        if key not in self._manifest["permissions"]["env"]:
            raise ApiError(f"Plugin {self.plugin_id}: the variable {key} is not in permissions.env.")
        from .. import config

        real = os.environ.get(key)
        return real or config.plugin_env_value(self.plugin_id, key)

    def _check_host(self, url):
        try:
            host = (urlsplit(url).hostname or "").lower()
        except ValueError as exc:
            # `urlsplit` can raise on a malformed URL (for example, an IPv6 without the
            # closing bracket) instead of only returning an empty host; even then the raw
            # URL is never echoed, because it can carry a token/sensitive query.
            logs.event(_log, logging.WARNING, "plugin_request_refused", plugin=self.plugin_id, host="-")
            raise ProviderError(f"Plugin {self.plugin_id}: the URL is not valid ({type(exc).__name__}).") from exc
        if host not in self._manifest["permissions"]["network"]:
            logs.event(_log, logging.WARNING, "plugin_request_refused", plugin=self.plugin_id, host=host or "-")
            # `host or "-"` in both places: never the raw URL (it can carry a
            # token/sensitive query), only the host, or "-" when there is no host at all.
            raise ProviderError(f"Plugin {self.plugin_id}: host {host or '-'} is not in permissions.network.")

    def _validate_headers(self, headers):
        """Header names/values from a plugin, before they go to the transport.

        Used by `get_json` and `download`: the error message never echoes the value of the
        header (only the name, when the name itself was already validated as a token, see
        below, and the type of the problem).
        """
        if headers is None:
            return {}
        if not isinstance(headers, dict):
            raise ProviderError(f"Plugin {self.plugin_id}: headers must be a dict of text to text.")
        cleaned = {}
        for position, (name, value) in enumerate(headers.items(), start=1):
            if not isinstance(name, str) or not isinstance(value, str):
                raise ProviderError(f"Plugin {self.plugin_id}: headers must be a dict of text to text.")
            if not HEADER_NAME_RE.fullmatch(name):
                # `name` never appears in the message: before this check it can
                # carry the whole header smuggled inside it. For example,
                # {"Authorization: Bearer <secret>": ""} has an invalid name (it has ":" and
                # a space), but echoing `{name!r}` would leak the secret in the message/traceback.
                # Only the position in the dict is safe to say.
                raise ProviderError(f"Plugin {self.plugin_id}: the header name is not valid (position {position}).")
            if name.lower() in _FORBIDDEN_HEADER_NAMES:
                # `name` already passed the `fullmatch` above (only the token charset, without
                # a space/":"/CR/LF), so echoing it here is safe.
                raise ProviderError(
                    f"Plugin {self.plugin_id}: header {name!r} is reserved for the transport and cannot be set."
                )
            if _bad_header_value_char(value):
                # Same guarantee: `name` is safe (token already validated); `value` never
                # goes into the message. The check is per character, without try/except: a
                # caught `UnicodeEncodeError` would leave the raw value in the `repr` of
                # `exc.__context__` even with `from None` (`from None` only clears
                # `__cause__`/`__suppress_context__`, not `__context__`).
                raise ProviderError(
                    f"Plugin {self.plugin_id}: the value of the header {name!r} has a character that is not valid."
                )
            cleaned[name] = value
        return cleaned

    # `cache_ttl` stays in the public signature for compatibility; a plugin never writes to the cache (see below).
    def get_json(
        self,
        url: str,
        params: dict | None = None,
        headers: dict[str, str] | None = None,
        cache_ttl: int = 0,  # noqa: ARG002  # pylint: disable=unused-argument  # public keyword, accepted and ignored
        keep_signed: bool = False,
    ) -> Any:
        """GET of JSON from a host in `permissions.network`; the response never goes to the cache on disk.

        Args:
            url: https URL whose host is in `permissions.network`.
            params: query parameters.
            headers: text headers (for example, `Authorization`); they never go to a log or a message.
            cache_ttl: accepted for compatibility and ignored.
            keep_signed: keeps in the response the signed URL that the cleanup would replace with `None`.

        Returns:
            The JSON of the response, already with the strict cleanup of URLs and secrets.

        Raises:
            ProviderError: host outside `permissions.network`, invalid URL or header,
                or a failed request (without the body of the error in the message).
        """
        self._check_host(url)
        headers = self._validate_headers(headers)
        # The response of a plugin NEVER goes to the cache on disk: it can bring a
        # signed URL or a secret field that the cleanup does not recognize, and the cache is
        # shared by the whole process. `cache_ttl` is accepted and ignored.
        # `quiet_errors=True` always: a plugin's error body is never assumed safe to
        # echo, unlike a built-in provider's (which never sets this and keeps its
        # exact previous message: "without plugins, identical output"). `strict_scrub`
        # matches a scheme in any letter case, a URL in the middle of a text and a key named like a secret.
        return get_json(
            url, params, headers, cache_ttl=0, keep_signed=keep_signed, quiet_errors=True, strict_scrub=True
        )

    def _workdir(self, operation):
        active = guard.active_route()
        if active is None or active[0] != self.plugin_id:
            raise ProviderError(f"Plugin {self.plugin_id}: api.{operation} only works inside Route.prepare.")
        return active[1]

    def download(self, url: str, name: str, headers: dict[str, str] | None = None) -> Path:
        """Download `url` (https, host in permissions.network) to `workdir/name`.

        Works only inside `Route.prepare`. Accepts a signed URL and headers (for example,
        Authorization); neither of them goes to a log or an error message. The limit is the
        same as the core's (`http.DOWNLOAD_MAX_BYTES`).

        Args:
            url: https URL whose host is in `permissions.network`.
            name: simple file name (`[A-Za-z0-9._-]`, without a folder or a name reserved by Windows).
            headers: text headers of the request.

        Returns:
            The path of the downloaded file inside the working folder of the route.

        Raises:
            ProviderError: outside a route, invalid name or header, host outside
                `permissions.network`, file over the limit or a failed download.
        """
        workdir = self._workdir("download")
        if bad_file_name(name):
            raise ProviderError(
                f"Plugin {self.plugin_id}: the file name is not valid; use letters, numbers, '.', '_' or '-', "
                "without a folder, not ending in '.' and not a name reserved by Windows "
                "(CON, PRN, AUX, NUL, COM0-9, LPT0-9)."
            )
        headers = self._validate_headers(headers)
        self._check_host(url)
        target = workdir / name
        core_http.download(url, target, allow_signed=True, headers=headers)
        return target

    def _roots(self):
        """Roots of `permissions.paths` that are valid on THIS system, resolved.

        The manifest accepts a POSIX root (`/Volumes/...`) and a Windows root (`C:\\...`) on any
        platform, because it travels between machines; only the one that is absolute on the
        current system goes in here (a `C:\\archive` read on macOS would be a path relative to the
        current folder, so it is ignored)."""
        # The manifest passed the text check, but the real folder can be the root
        # of the disk, a mount point, the home folder or a folder above it (a link,
        # `/Volumes/Macintosh HD`, `/Users`, the same name in another letter case): ignored.
        if self._root_cache is None:
            self._root_cache = self._resolve_roots()
        roots, ignored = self._root_cache
        for _raw in ignored:
            logs.event(_log, logging.WARNING, "plugin_path_refused", plugin=self.plugin_id, reason="too_broad")
        return list(roots)

    def _resolve_roots(self):
        """`(roots that count, entries that are too broad)`, checked against the pin.

        Without a pin (`plugins check`), it is `checked_roots`. With a pin that kept
        `roots_resolved`, a root that today resolves to another path (or that the pin did not
        keep) is ignored, with a warning that names the entry as it is written in the
        manifest, never the resolved path, and the root used is the one written in the pin. An
        old pin, WITHOUT the field: the root resolved now counts, with a warning to enable
        again. A field that is present but malformed: no root matches (all ignored, with a warning)."""
        paths = self._manifest["permissions"]["paths"]
        if self._pin is None:
            return checked_roots(paths)
        pairs, ignored = resolved_roots(paths)
        if "roots_resolved" not in self._pin:
            if paths:
                record_warning(
                    "PLUGIN_PIN_OUTDATED",
                    f"Plugin {self.plugin_id}: the pin is from an old version and did not store the folders of "
                    f"permissions.paths. Run plugins --action enable --id {self.plugin_id} so that the core can "
                    "check that they did not change.",
                )
            return [resolved for _raw, resolved in pairs], ignored
        recorded = self._pin["roots_resolved"]
        if not isinstance(recorded, dict) or not all(
            type(key) is str and type(value) is str for key, value in recorded.items()
        ):
            # The field is present but malformed (edited by hand, corrupted): no root matches.
            recorded = {}
        roots = []
        for raw, resolved in pairs:
            pinned = recorded.get(raw)
            if pinned is not None and Path(pinned) == resolved:
                roots.append(Path(pinned))
                continue
            self._roots_changed = True
            logs.event(_log, logging.WARNING, "plugin_path_refused", plugin=self.plugin_id, reason="changed")
            record_warning(
                "PLUGIN_PATH_CHANGED",
                f"Plugin {self.plugin_id}: the folder {raw} of permissions.paths does not match the one recorded "
                "when the plugin was enabled and is ignored. Check the folder and run "
                f"plugins --action enable --id {self.plugin_id}.",
            )
        return roots, ignored

    def _refuse(self, text):
        return ProviderError(f"Plugin {self.plugin_id}: {text}")

    def _local_source(self, path):
        """(resolved path, name that can be shown, roots) of `path` inside a root; everything that
        can fail here (NUL, wrong type, a root that does not resolve) becomes a `ProviderError`."""
        try:
            roots = self._roots()
        except (OSError, RuntimeError, ValueError) as exc:
            raise self._refuse(f"permissions.paths could not be resolved ({type(exc).__name__}).") from None
        if not roots and self._roots_changed:
            raise self._refuse(
                "the permissions.paths folders changed after the plugin was enabled and are ignored. "
                f"Check them and run plugins --action enable --id {self.plugin_id}."
            )
        if not roots:
            raise self._refuse("permissions.paths is empty; declare the folder in the manifest to use api.local_file.")
        try:
            raw = os.fspath(path)
            if type(raw) is not str:
                raise TypeError
            shown = PurePath(raw).name or "the file"
            source = Path(raw).expanduser().resolve(strict=True)
        except (OSError, RuntimeError, TypeError, ValueError) as exc:
            raise self._refuse(f"local file not found ({type(exc).__name__}).") from None
        shown = guard.plain_line(shown, limit=120)
        if not any(source.is_relative_to(root) for root in roots):
            logs.event(_log, logging.WARNING, "plugin_path_refused", plugin=self.plugin_id)
            raise self._refuse(f"{shown} is outside permissions.paths.")
        return source, shown, roots

    def local_file(self, path: str | os.PathLike[str]) -> Path:
        """Copy a file from inside `permissions.paths` to the working folder.

        The roots of `permissions.paths` are resolved once per instance, at first
        use; the requested path is resolved (symbolic links followed) before the
        root is checked: a link inside the folder that points outside is refused. On
        POSIX, the root is opened by going down from `/` one name at a time, without following
        links, and the file by going down from the root in the same way: the root, a folder above
        it or a folder in the middle swapped for a link after the resolution never leads to a file
        outside. The file is opened with `O_NOFOLLOW` and `O_NONBLOCK` (a FIFO does not hang),
        checked by its own descriptor (`fstat`: a regular file, within the limit) and
        copied from it with a limit on the bytes actually read: a file that grows during the
        copy does not get past the limit. The target is created with `O_CREAT|O_EXCL|O_NOFOLLOW`:
        it never follows a link planted in the workdir. Always a copy, never a hardlink: the core
        adjusts the permissions and moves the working file, and that must not reach the person's
        original. A file with more than one name on disk (a hardlink) is accepted and recorded
        in the log (`plugin_path_hardlink`, without a path). Refusal messages name the
        file that the plugin asked for, never the resolved target.

        On Windows, which lacks `O_NOFOLLOW` and `dir_fd`, what counts is the resolution
        and the root check done before, and a link or junction in the last name of the
        resolved path is refused before the open; the check after the open still
        leaves a window for someone who swaps folders during the open (a junction does not need
        administrator privilege). A link planted at the target of the copy is also
        refused before the creation (`O_EXCL` on Windows does not stop a dangling link); between
        that check and the creation the same window remains. `O_BINARY` guarantees a byte-for-byte
        copy. The open and the copy are the ones of `sdk.safe_copy`.

        Args:
            path: path of the file, inside a root of `permissions.paths`.

        Returns:
            The path of the copy in the working folder of the route (`local<extension>`).

        Raises:
            ProviderError: outside a route, `permissions.paths` empty or not resolved, or a
                file that is outside the roots, does not exist, is not a file, is over the limit or
                changed while it was being opened.
        """
        workdir = self._workdir("local_file")
        cap = core_http.DOWNLOAD_MAX_BYTES
        source, shown, roots = self._local_source(path)
        too_big = f"{shown} is over the limit of {cap // (1024 * 1024)} MB for a working file."
        refusals = {
            safe_copy.NOT_REGULAR: f"{shown} is not a file.",
            safe_copy.TOO_BIG: too_big,
            safe_copy.TARGET_EXISTS: "api.local_file already brought a file in this route.",
            safe_copy.OUTSIDE: f"{shown} is outside permissions.paths.",
            safe_copy.CHANGED: f"{shown} changed while it was being opened. Try again.",
        }
        try:
            # It does not require a single name on disk (`single_link=False`): the route always accepted
            # a hardlink inside the root, and the copy never touches the original. `open_under`
            # opens by going down from the root one folder at a time, without following links (a folder
            # in the middle swapped for a link after the check is refused).
            source_fd, info = safe_copy.open_under(source, roots, single_link=False)
        except safe_copy.UnsafeFileError as exc:
            if exc.reason == safe_copy.OUTSIDE:
                logs.event(_log, logging.WARNING, "plugin_path_refused", plugin=self.plugin_id)
            text = refusals.get(exc.reason) or f"{shown} could not be opened ({exc.type_name})."
            raise self._refuse(text) from None
        if info.st_nlink > 1:
            # A hardlink is still accepted (a NAS snapshot, `rsync --link-dest`): the log only
            # records, without a path, that the file has another name on disk.
            logs.event(_log, logging.INFO, "plugin_path_hardlink", plugin=self.plugin_id)
        try:
            if info.st_size > cap:
                raise self._refuse(too_big)
            suffix = source.suffix.lower()
            target = workdir / ("local" + (suffix if SUFFIX_RE.fullmatch(suffix) else ".bin"))
            try:
                safe_copy.copy_from_fd(source_fd, target, cap)
            except safe_copy.UnsafeFileError as exc:
                text = refusals.get(exc.reason) or f"could not create the working file ({exc.type_name})."
                raise self._refuse(text) from None
        finally:
            os.close(source_fd)
        return target

    @property
    def data_dir(self) -> Path:
        """`$GB_HOME/plugin-data/<id>/` (0700): state and cache of the plugin, outside the plugin folder.

        Writing there does not change the hash of enable. Refuses a symbolic link planted at
        `plugin-data/<id>` (or at the `plugin-data` folder itself, since `<id>` is inside
        it): following the link in `mkdir`/`chmod` would apply 0700 to an outside folder
        chosen by whoever planted the link, not by the person. Same logic as
        `serve.save_review`.

        Returns:
            The folder, created if it did not exist yet.

        Raises:
            ApiError: `plugin-data` or `plugin-data/<id>` is a symbolic link.
        """
        where = "plugin-data/" + "/".join(self._data_parts)
        root = home_dir() / "plugin-data"
        folder = root.joinpath(*self._data_parts)
        # lenient(2): link refusal; the open, copy or mkdir that follows raises the EACCES of a locked folder
        if root.is_symlink() or folder.is_symlink():
            raise ApiError(
                f"Plugin {self.plugin_id}: {where} is a symbolic link. Delete that link before you use the plugin."
            )
        effects.mkdir(folder, mode=0o700, parents=True, exist_ok=True)
        folder.chmod(0o700)
        return folder

    def cli_argv(self) -> list[str]:
        """argv that runs this same getbrolls installation in a subprocess (a new list at each call).

        Returns:
            `[python, path/gb.py]` in a checkout or `[python, "-P", "-m", "getbrolls"]` in the installed
            package; add the subcommand and the arguments.
        """
        return _paths.cli_argv()

    def config(self) -> dict:
        """`settings.json` of `data_dir` as a dict; without a file, `{}`.

        From then on, the texts that were read are replaced with `[REDACTED]` in the plugin's messages.

        Returns:
            The content of the file, or `{}` when it does not exist.

        Raises:
            ApiError: the file could not be read, is not JSON in UTF-8 or is not an object.
        """
        path = self.data_dir / "settings.json"
        where = f"plugin-data/{self.plugin_id}/settings.json"
        if not _paths.strict_exists(path):
            return {}
        try:
            raw = path.read_text(encoding="utf-8-sig")  # the person writes it: an editor may add a BOM
        except UnicodeDecodeError as exc:
            raise ApiError(f"Plugin {self.plugin_id}: {where} is not valid JSON in UTF-8.") from exc
        except OSError as exc:
            # For example, `settings.json` is a folder, or the file cannot be read
            # (permission): never echo the absolute path, only the type of the error.
            raise ApiError(f"Plugin {self.plugin_id}: {where} could not be read ({type(exc).__name__}).") from exc
        try:
            data = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise ApiError(f"Plugin {self.plugin_id}: {where} is not valid JSON in UTF-8.") from exc
        if not isinstance(data, dict):
            raise ApiError(f"Plugin {self.plugin_id}: {where} must be a JSON object.")
        guard.remember_config(self.plugin_id, data)
        return data

    def finish(self) -> None:
        """Check, after `register`, that the plugin registered everything that it declared.

        Also checks that each `capabilities.route` points to a route of the plugin itself.

        Raises:
            ApiError: something declared in `contributes` was not registered, or a source
                points to a route that is not from this plugin.
        """
        for kind, names in self._registered.items():
            missing = set(self._manifest["contributes"].get(kind, [])) - names
            if missing:
                raise ApiError(
                    f"Plugin {self.plugin_id}: declared in contributes.{kind} and not registered: "
                    f"{', '.join(sorted(missing))}."
                )
        for name in sorted(self._registered["providers"]):
            # `name` only goes into `_registered` after `add_provider` accepted it.
            route = cast("Provider", self._registry.provider(name)).capabilities.route
            if route is not None and route not in self._registered["routes"]:
                raise ApiError(
                    f"Plugin {self.plugin_id}: {name} sets capabilities.route={route!r}, "
                    "which is not a route registered by this plugin."
                )
