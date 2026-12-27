"""Guard rails of the core over everything that a plugin returns.

A plugin suggests candidates; people approve, sign conditions of use and publish.
That is why approval, rights, output and state are always rewritten here, top-level
fields (and fields inside `preview`/`rights`/`acquisition`) outside the allowlist
are dropped, and URLs go through the core's `public_url` in strict mode. Every value that comes out of a
plugin goes first through a JSON round trip: a third-party object with a
hostile `__eq__`/`__deepcopy__`/`.get` never gets to run inside the sanitization.
"""

import builtins
import contextlib
import contextvars
import copy
import itertools
import json
import logging
import os
import re
import sys
import types
import unicodedata
from pathlib import Path
from typing import Any, NamedTuple

from .. import logs
from ..http import ProviderError
from ..http import public_url as _core_public_url
from ..models import empty_output
from ..runtime import redact
from .contracts import PluginError, RouteResult
from .errors import ApiError, RegistryError
from .jsonschema import errors
from .manifest import ManifestError
from .schemas import load

_log = logs.get("sdk")


def public_url(url):
    """URL that came from a plugin: the strict filter for secret query names."""
    return _core_public_url(url, strict=True)


# Simple Python identifier (used only to validate what `safe_type_name`
# returns, never to name anything itself).
_TYPE_NAME_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,63}")


def safe_type_name(exc):
    """Class name of `exc`, without running the plugin's code to get it.

    `type(exc).__name__` looks harmless, but a third-party metaclass can
    declare `__name__` as a property, which runs at access time and can
    raise (even `SystemExit`) or return any text (even a
    secret). That is why this reads the raw descriptor kept in `type.__dict__`, which
    points straight to the internal slot of the type (`tp_name`) and never goes through the
    exception's metaclass. Any failure in this read, or a result
    that does not look like a simple Python identifier, falls back to `"Exception"`: the
    caller always receives a text that is safe to repeat in a message/log.

    `isinstance(name, str)` would not be enough: CPython accepts a SUBCLASS of str
    as a class name and keeps that instance as it came (without normalizing it to a
    plain `str`), so `type.__dict__["__name__"].__get__(...)` can return
    exactly that subclass. A hostile subclass can override
    `__format__`/`__str__`/`__eq__` to raise (even `SystemExit`) or
    return a different text when it is formatted/logged. `type(name) is not str`
    (never `isinstance`) stops any subclass BEFORE doing anything else
    with it, even before the regex below, which only runs after this
    short circuit (`or`), so it never touches an object of an untrusted type.
    """
    # Reading the name cannot fail because of the plugin: deliberate
    # isolation, with no intent to go on processing anything beyond the fallback.
    try:
        name = type.__dict__["__name__"].__get__(type(exc))  # pylint: disable=unnecessary-dunder-call  # raw descriptor
    except BaseException:  # noqa: BLE001  # pylint: disable=broad-exception-caught  # deliberate isolation
        return "Exception"
    if type(name) is not str or not _TYPE_NAME_RE.fullmatch(name):
        return "Exception"
    return str(name)


# --- Uniform isolation ---------------------------------------------------------
#
# Every entry point of plugin code (search/resolve/refresh, Route.prepare,
# command handler, register() in the loader and in `plugins check`, the contract
# check and the normalization of what the plugin returned) goes through `attempt`/`isolated`:
#
# - it catches `BaseException` (except `KeyboardInterrupt`): `SystemExit`, `GeneratorExit`,
#   `asyncio.CancelledError` and a class that inherits directly from `BaseException` do not
#   bring the CLI down and do not come out as a raw traceback;
# - the type comes from `safe_type_name` (never `type(exc).__name__`, which runs a metaclass);
# - the text of the exception is only read when the EXACT TYPE is one of the trusted ones
#   (public `PluginError` or a refusal written by the core) and the only argument is a
#   plain `str`, never `str(exc)`/`repr(exc)`, which would run the plugin's `__str__`;
#   that text still goes through `sanitize_text` (one line, no control characters, `redact`,
#   values of `permissions.env` replaced with [REDACTED], limit of 300);
# - the new error is raised OUTSIDE the `except`, so neither `__cause__` nor `__context__`
#   carries the plugin's exception to `traceback.format_exc()` in `runtime.audited`.

MESSAGE_MAX_CHARS = 300

# plugin id → names of `permissions.env`; filled in by `PluginApi` at load time.
_ENV_KEYS: dict[str, tuple[str, ...]] = {}

# Built-in exception types: only `plugins check` (a tool for whoever writes the
# plugin, running the folder they pointed to themselves) shows their text, and only when
# the type is EXACTLY one of these (with a `__str__` that nobody overrode).
_BUILTIN_EXCEPTIONS = tuple(
    value for value in vars(builtins).values() if isinstance(value, type) and issubclass(value, BaseException)
)


class Failure(NamedTuple):
    """Failure of plugin code, already reduced to what is safe to repeat."""

    type_name: str
    text: str | None


def remember_env(owner, keys):
    """Keep the names of the plugin's `permissions.env` for `sanitize_text`."""
    _ENV_KEYS[owner] = tuple(key for key in keys if type(key) is str)


# plugin id → text values of its `settings.json` (read by `api.config()`),
# replaced with [REDACTED] in `sanitize_text` like the ones of `permissions.env`.
_CONFIG_VALUES: dict[str, frozenset[str]] = {}
_CONFIG_SECRET_MIN_CHARS = 8


def remember_config(owner, data):
    """Keep the texts (8+ characters, at any level) of the plugin's `settings.json`."""
    found = set()
    stack = [data]
    while stack:
        value = stack.pop()
        if type(value) is str and len(value) >= _CONFIG_SECRET_MIN_CHARS:
            found.add(value)
        elif type(value) is dict:
            stack.extend(value.values())
        elif type(value) is list:
            stack.extend(value)
    _CONFIG_VALUES[owner] = frozenset(found)


def _trusted_types():
    return (PluginError, ProviderError, ApiError, ManifestError, RegistryError)


def plain_line(text, limit=MESSAGE_MAX_CHARS):
    """A single line, without control/formatting characters (Unicode category `C*`,
    line/paragraph separators), spaces collapsed, up to `limit` characters."""
    # Cuts before classifying character by character: a 50 MB title
    # does not cost the whole classification to end up with 300 characters.
    text = text[: max(limit, 1) * 4]
    text = "".join(
        " " if unicodedata.category(char)[0] == "C" or unicodedata.category(char) in ("Zl", "Zp") else char
        for char in text
    )
    text = " ".join(text.split())
    if len(text) > limit:
        text = text[: limit - 1].rstrip() + "…"
    return text


EVIDENCE_MAX_CHARS = 300
# `delivery_render` escapes what follows these labels, by the same text: change both together.
PRESET_EVIDENCE_LABEL = "Conditions reported by the plugin"
LICENSE_EVIDENCE_LABEL = "License recorded by the plugin"


def plugin_evidence(label, owner, text):
    """Plugin text that becomes evidence (preset text, `RouteResult.license`).

    One line, without control or formatting characters (bidi U+200E/F,
    U+202A–202E, U+2066–2069, U+FEFF), up to 300 characters, and always with the prefix
    that says it came from the plugin. `;` and `|` become `,`/`/`: the evidence entries come out joined
    by `"; "` in ORIGEM.md/credits.md and the preset uses `" | Checked by the person
    who asked"`, so the plugin's text never becomes another entry or a separate "User
    declaration". Normal preset/license text passes unchanged, only with the prefix."""
    clean = plain_line(str(text)[: EVIDENCE_MAX_CHARS * 4], limit=EVIDENCE_MAX_CHARS)
    clean = clean.replace(";", ",").replace("|", "/")
    return f"{label} {owner}: {clean}"


def sanitize_text(owner, text):
    """One line, without control/formatting characters, without secrets, up to 300 characters."""
    from .. import config

    for key in _ENV_KEYS.get(owner, ()):
        for value in (config.plugin_env_value(owner, key), os.environ.get(key)):
            if value:
                text = text.replace(value, "[REDACTED]")
    for value in sorted(_CONFIG_VALUES.get(owner, ()), key=len, reverse=True):
        text = text.replace(value, "[REDACTED]")
    return plain_line(redact(plain_line(text, limit=len(text) + 1)))


def plugin_text(owner, exc, *, builtin=False):
    """Safe text of `exc`, or `None` when it cannot reach the person.

    Only exact types (`type(exc) is ...`, compared by identity, not even with `in` on a
    tuple, which would call `__eq__`/`__hash__` of a metaclass): a subclass from the plugin
    can have a hostile `__str__`/`args`. `builtin=True` (only in `plugins check`) also accepts
    the exact built-in types."""
    cls = type(exc)
    allowed = _trusted_types() + (_BUILTIN_EXCEPTIONS if builtin else ())
    if not any(cls is candidate for candidate in allowed):
        return None
    # Raw descriptor of `BaseException.args`: never an `args` property from the plugin.
    args = BaseException.__dict__["args"].__get__(exc)  # pylint: disable=unnecessary-dunder-call  # raw descriptor
    if type(args) is not tuple or len(args) != 1 or type(args[0]) is not str:
        return None
    return sanitize_text(owner, args[0]) or None


class Outcome(NamedTuple):
    """Result of `attempt`: `failure is None` when `fn` returned normally."""

    value: Any
    failure: Failure | None


def attempt(owner, fn, *args, builtin_text=False) -> Outcome:
    """`Outcome(result, None)` or `Outcome(None, Failure)`; only `KeyboardInterrupt` propagates.

    Everything that plugin code writes to `sys.stdout` (a `print` in the import, in
    `register`, in the search, in the route or in the command) goes to `sys.stderr`: the
    CLI's stdout is only the JSON envelope that the agent reads."""
    try:
        with contextlib.redirect_stdout(sys.stderr):
            value = fn(*args)
    except BaseException as exc:  # pylint: disable=broad-exception-caught  # deliberate isolation; see the block above
        # Only the real Ctrl+C propagates: a SUBCLASS of KeyboardInterrupt
        # raised by the plugin is a failure of the plugin, not an interruption by the person.
        if type(exc) is KeyboardInterrupt:
            raise
        return Outcome(None, Failure(safe_type_name(exc), plugin_text(owner, exc, builtin=builtin_text)))
    return Outcome(value, None)


def isolated(owner, fn, *args, on_failure, log_fields=None) -> Any:
    """Run `fn(*args)`; on failure, log `plugin_call_failed` (if `log_fields`) and
    raise `on_failure(Failure)`, outside the `except`, with no chain back to the plugin."""
    outcome = attempt(owner, fn, *args)
    if outcome.failure is None:
        return outcome.value
    if log_fields is not None:
        logs.event(
            _log, logging.WARNING, "plugin_call_failed", plugin=owner, **log_fields, error=outcome.failure.type_name
        )
    raise on_failure(outcome.failure) from None


def prefixed(owner, text):
    """`Plugin <id>: <text>`, without repeating the prefix when the text already has it."""
    prefix = f"Plugin {owner}:"
    return text if text.startswith(prefix) else f"{prefix} {text}"


def without_prefix(owner, text):
    """`text` without the prefix `Plugin <id>:` (when it is there)."""
    prefix = f"Plugin {owner}:"
    return text[len(prefix) :].strip() if text.startswith(prefix) else text


# Top-level fields that a plugin can fill in; the rest is dropped silently (but
# shows up in the log `plugin_candidate_sanitized`). approval/output/state/segment/
# errors are here because they are *accepted as a key*: the value is always
# rewritten by this function, never read from the plugin.
ALLOWED_TOP = (
    "schema_version",
    "id",
    "provider",
    "source_id",
    "source_url",
    "title",
    "creator",
    "query",
    "collected_at",
    "match",
    "media",
    "media_url",
    "preview",
    "rights",
    "acquisition",
    "segment",
    "approval",
    "output",
    "state",
    "errors",
)
CREATOR_KEYS = ("name", "url", "handle")
MATCH_KEYS = ("kind", "reason")
MEDIA_KEYS = ("duration_s", "width", "height", "fps", "kind")
# poster_path/contact_sheet_path stay in the allowlist (they are legitimate fields of the
# candidate) but the value is always forced to None: only the core writes a local path.
PREVIEW_KEYS = ("poster_path", "contact_sheet_path", "poster_url", "embed_url", "seek_mode")
RIGHTS_KEYS = ("status", "license_name", "license_url", "evidence", "attribution")
ACQUISITION_KEYS = ("status", "method", "evidence")
ACQUISITION_STATUSES = ("available", "unavailable")
ACQUISITION_METHODS = (None, "https", "yt-dlp")
UNAVAILABLE_ACQUISITION = {"status": "unavailable", "method": None, "evidence": []}
LICENSE_MAX_CHARS = 500
# A plugin's `source_id`: it becomes part of the candidate's id, which shows up in
# suggested commands and in the shared ledger. Only characters that are safe in a shell.
SOURCE_ID_RE = re.compile(r"[A-Za-z0-9._:-]{1,128}")
PENDING_SEGMENT = {"start_s": None, "end_s": None, "revision": 0}
PENDING_APPROVAL = {"status": "pending", "by": None, "at": None, "revision": None}


def call(owner, provider, fn, *args):
    """Run `fn(*args)` of a plugin source, isolated; a failure becomes `ProviderError` with the plugin id."""
    return isolated(
        owner,
        fn,
        *args,
        log_fields={"provider": provider},
        on_failure=lambda failure: ProviderError(
            prefixed(owner, failure.text)
            if failure.text
            else f"Plugin {owner}: failure in {provider} ({failure.type_name})."
        ),
    )


def rows(owner, provider, fn, *args, limit=None):
    """Like `call`, but it also materializes the list inside the same isolation: a
    generator that raises in the middle of the iteration, or a return value that is not a list,
    tuple or generator, becomes `ProviderError` here: a raw exception
    (or a `TypeError` from `list(int)`) never reaches whoever called `search`.

    With `limit`, it materializes at most that many through `itertools.islice`:
    an infinite generator from a misbehaving plugin does not hang `search`
    consuming the rest that nobody will read. Only the rows that were really materialized
    go through `plugin_candidate` later, so the cut also avoids the cost of
    sanitizing a candidate that the `[:limit]` at the end of `search` would drop."""

    def materialize():
        result = fn(*args)
        if not isinstance(result, (list, tuple)) and not isinstance(result, types.GeneratorType):
            raise ProviderError(f"{provider} must return a list of candidates.")
        return list(result) if limit is None else list(itertools.islice(result, limit))

    return call(owner, provider, materialize)


def _normalize(value, owner):
    """Only dict/list/str/number/bool/None survive this; anything else
    (a third-party object, a hostile dict subclass, a circular reference,
    NaN/Infinity/-Infinity, which a default `json.dumps` would let through as a
    non-JSON token) becomes `ProviderError` here, before any
    `.get`/comparison below. The `json.dumps` runs isolated: an `items()`/`__iter__`
    from the plugin can raise anything (even `SystemExit`)."""

    def failed(failure):
        if failure.type_name in ("TypeError", "ValueError", "RecursionError"):
            return ProviderError(
                f"Plugin {owner}: returned something that is not serializable to JSON ({failure.type_name})."
            )
        return ProviderError(f"Plugin {owner}: failure while normalizing the return value ({failure.type_name}).")

    return isolated(owner, lambda: json.loads(json.dumps(value, allow_nan=False)), on_failure=failed)


def _display_text(value):
    """Text field that the core shows (ORIGEM.md, credits.md, review): a single line,
    no control characters, up to 300 characters. Non-text passes as it came: the schema
    of the candidate refuses the wrong type right after."""
    return plain_line(value) if isinstance(value, str) else value


def _kept(raw, allowed):
    """Only the keys of `allowed` present in `raw`, plus the (sorted) list of what
    was dropped: used both to build the clean candidate and for
    the log of `plugin_candidate_sanitized`."""
    raw = raw if isinstance(raw, dict) else {}
    kept = {k: raw[k] for k in allowed if k in raw}
    dropped = sorted(k for k in raw if k not in allowed)
    return kept, dropped


def _section(item, key, allowed, tampered):
    """The section `key` of the candidate with only the keys of `allowed`; the others go into
    `tampered` as `<key>.<field>`."""
    kept, dropped = _kept(item.get(key), allowed)
    tampered.extend(f"{key}.{k}" for k in dropped)
    return kept


def _check_source_id(item, provider, owner):
    """Refuse a `source_id` outside the charset that is safe in a shell (it becomes part of the candidate's id)."""
    source_id = item.get("source_id")
    if type(source_id) is not str or not SOURCE_ID_RE.fullmatch(source_id):
        logs.event(
            _log, logging.WARNING, "plugin_candidate_refused", plugin=owner, provider=provider, reason="source_id"
        )
        raise ProviderError(
            f"Plugin {owner}: the source_id in {provider} is not valid; use 1 to 128 characters: letters without "
            "accents, numbers, '.', '_', ':' and '-'."
        )


def _clean_creator(item, tampered):
    """`creator` with the name and handle on one line and the URL in the strict filter."""
    creator = _section(item, "creator", CREATOR_KEYS, tampered)
    for key in ("name", "handle"):
        if key in creator:
            creator[key] = _display_text(creator[key])
    if "url" in creator:
        creator["url"] = public_url(creator["url"])
    return creator


def _clean_match(item, tampered):
    """`match` with the reason on one line."""
    match = _section(item, "match", MATCH_KEYS, tampered)
    if "reason" in match:
        match["reason"] = _display_text(match["reason"])
    return match


def _clean_preview(item, tampered, fetch_route):
    """`preview` without a local path (only the core writes one) and with URLs in the strict filter.

    `fetch_route`: the registered stage of the route is `fetch`. Written by the core, from
    the registry: `status`/guidance read this to never suggest `inspect`/a preview with a
    range for a source that only delivers the file in `fetch` (without building the registry
    or running a plugin)."""
    raw_preview = _section(item, "preview", PREVIEW_KEYS, tampered)
    if raw_preview.get("poster_path") is not None:
        tampered.append("preview.poster_path")
    if raw_preview.get("contact_sheet_path") is not None:
        tampered.append("preview.contact_sheet_path")
    preview = {
        "poster_path": None,
        "contact_sheet_path": None,
        "poster_url": public_url(raw_preview.get("poster_url")),
        "embed_url": public_url(raw_preview.get("embed_url")),
        "seek_mode": raw_preview.get("seek_mode", "unknown"),
    }
    if fetch_route:
        preview["route_stage"] = "fetch"
    return preview


def _clean_rights(item, tampered):
    """`rights` always `unknown` and with no evidence: only the human permit writes there."""
    raw_rights = _section(item, "rights", RIGHTS_KEYS, tampered)
    if raw_rights.get("status", "unknown") != "unknown":
        tampered.append("rights.status")
    if raw_rights.get("evidence") not in (None, []):
        # Evidence is the record that the person reads in ORIGEM.md/credits.md to decide
        # whether they can use it: only the human permit (and the license that the CORE records after it,
        # "License recorded by the plugin ...") writes there, never the candidate.
        tampered.append("rights.evidence")
    return {
        "status": "unknown",
        "license_name": _display_text(raw_rights.get("license_name")),
        "license_url": public_url(raw_rights.get("license_url")),
        "evidence": [],
        "attribution": _display_text(raw_rights.get("attribution")),
    }


def _clean_acquisition(item, tampered, download, route):
    """`acquisition` written by the core: the route of the capability or what the plugin declared, checked."""
    raw_acq = _section(item, "acquisition", ACQUISITION_KEYS, tampered)
    if route is not None:
        # capabilities.route: the core writes the route, from the capability
        # (checked in `api.finish()` as a route of the same plugin), never the candidate.
        acquisition = {"status": "available", "method": f"plugin:{route}", "evidence": []}
        if raw_acq not in ({}, UNAVAILABLE_ACQUISITION, acquisition):
            tampered.append("acquisition.route")
        return acquisition
    raw_status = raw_acq.get("status")
    raw_method = raw_acq.get("method")
    acq_status = raw_status if raw_status in ACQUISITION_STATUSES else "unavailable"
    acq_method = raw_method if raw_method in ACQUISITION_METHODS else None
    if acq_method != raw_method:
        tampered.append("acquisition.method")
        acq_status = "unavailable"
    if acq_status != raw_status:
        tampered.append("acquisition.status")
    raw_acq_evidence = raw_acq.get("evidence")
    acquisition = {
        "status": acq_status,
        "method": acq_method,
        "evidence": [v for v in raw_acq_evidence if isinstance(v, str)] if isinstance(raw_acq_evidence, list) else [],
    }
    if not download and acquisition != UNAVAILABLE_ACQUISITION:
        # Metadata-only source (capabilities.download=False, no route): the core will never
        # download through it, so "available" here would be a promise that nobody
        # keeps. The capability wins, not what the plugin tried to write.
        tampered.append("acquisition.download")
        acquisition = copy.deepcopy(UNAVAILABLE_ACQUISITION)
    return acquisition


def _flag_core_fields(item, tampered):
    """Note in `tampered` the fields that only the core writes and that the plugin tried to fill in."""
    if item.get("segment") not in (None, PENDING_SEGMENT):
        tampered.append("segment")
    if item.get("approval") not in (None, PENDING_APPROVAL):
        tampered.append("approval")
    if item.get("output") not in (None, empty_output()):
        tampered.append("output")
    if item.get("state", "candidate") != "candidate":
        tampered.append("state")
    if item.get("errors") not in (None, []):
        tampered.append("errors")


# Six parameters: it is the signature that the core (providers) calls; `route_stage` (keyword)
# writes the stage of the route in the preview.
def plugin_candidate(  # noqa: PLR0913  # pylint: disable=too-many-arguments  # signature called by the core
    item,
    provider,
    owner,
    download=True,
    route=None,
    *,
    route_stage=None,
):
    """The plugin's candidate rewritten by the core: allowlist, strict URLs, rights and approval pending.

    What the plugin tried to fill in outside the allowed fields is dropped and shows up in the log
    `plugin_candidate_sanitized`; the result has to pass the candidate schema."""
    item = _normalize(item, owner)
    if not isinstance(item, dict):
        raise ProviderError(f"Plugin {owner}: {provider} returned a candidate that is not an object.")
    _check_source_id(item, provider, owner)

    tampered = sorted(k for k in item if k not in ALLOWED_TOP)
    creator = _clean_creator(item, tampered)
    match = _clean_match(item, tampered)
    media = _section(item, "media", MEDIA_KEYS, tampered)
    preview = _clean_preview(item, tampered, route is not None and route_stage == "fetch")
    rights = _clean_rights(item, tampered)
    acquisition = _clean_acquisition(item, tampered, download, route)
    _flag_core_fields(item, tampered)

    if tampered:
        logs.event(
            _log,
            logging.WARNING,
            "plugin_candidate_sanitized",
            plugin=owner,
            provider=provider,
            fields=",".join(sorted(set(tampered))),
        )

    clean = {
        "schema_version": item.get("schema_version"),
        "id": item.get("id"),
        "provider": item.get("provider"),
        "source_id": item.get("source_id"),
        "source_url": public_url(item.get("source_url")),
        "title": _display_text(item.get("title")),
        "creator": creator,
        "query": item.get("query"),
        "collected_at": item.get("collected_at"),
        "match": match,
        "media": media,
        "media_url": public_url(item.get("media_url")),
        "preview": preview,
        "rights": rights,
        "acquisition": acquisition,
        "segment": copy.deepcopy(PENDING_SEGMENT),
        "approval": copy.deepcopy(PENDING_APPROVAL),
        "output": empty_output(),
        "state": "candidate",
        "errors": [],
    }
    if clean.get("provider") != provider or clean.get("id") != f"{provider}:{clean.get('source_id')}":
        raise ProviderError(
            f"Plugin {owner}: the id and the provider of the candidate are not consistent; use api.candidate()."
        )
    problems = errors(clean, load("candidate"))
    if problems:
        raise ProviderError(f"Plugin {owner}: the candidate does not match the schema ({'; '.join(problems[:3])}).")
    return clean


def refreshed(current, fresh, owner):
    """`current` with the `media_url` that the plugin's `refresh` returned, already filtered."""
    fresh = _normalize(fresh, owner)
    if not isinstance(fresh, dict):
        raise ProviderError(f"Plugin {owner}: refresh must return the candidate.")
    media_url = public_url(fresh.get("media_url"))
    if not media_url:
        raise ProviderError("The file is no longer available at the source")
    return {**current, "media_url": media_url}


def _route_result(result):
    """Extract (path, license) as plain `str` from inside the caller's `try`:
    no object of the plugin (a subclass, a hostile `__fspath__`) leaves here."""
    if not isinstance(result, RouteResult):
        raise ProviderError("the route must return RouteResult(path, license).")
    raw_path = os.fspath(result.path)
    if type(raw_path) is not str or not raw_path:
        raise ProviderError("RouteResult.path must be a file path.")
    license_text = result.license
    if license_text is not None:
        if type(license_text) is not str or not license_text.strip() or len(license_text) > LICENSE_MAX_CHARS:
            raise ProviderError(f"RouteResult.license must be text of up to {LICENSE_MAX_CHARS} characters.")
        license_text = license_text.strip()
    return str(raw_path), license_text


# (plugin id, working folder) of the route that is running. Only the core sets this, around
# `Route.prepare`; outside it `api.download`/`api.local_file` refuse.
_ACTIVE_ROUTE: contextvars.ContextVar[tuple[str, Path] | None] = contextvars.ContextVar(
    "getbrolls_active_route", default=None
)


@contextlib.contextmanager
def route_scope(plugin_id, workdir):
    """Bind `api.download`/`api.local_file` of the plugin `plugin_id` to the folder `workdir`."""
    token = _ACTIVE_ROUTE.set((plugin_id, Path(workdir).resolve()))
    try:
        yield
    finally:
        _ACTIVE_ROUTE.reset(token)


def active_route():
    """`(plugin id, working folder)` of the route that is running, or `None` outside one."""
    return _ACTIVE_ROUTE.get()


def route_call(owner, name, route, item, workdir):
    """Run `route.prepare(item, workdir)` with `api.download`/`api.local_file` bound
    to `workdir`; any failure (including SystemExit) becomes `ProviderError` with the plugin id."""

    def run():
        with route_scope(owner, workdir):
            return _route_result(route.prepare(item, workdir))

    return isolated(
        owner,
        run,
        log_fields={"route": name},
        on_failure=lambda failure: ProviderError(
            prefixed(owner, failure.text)
            if failure.text
            else f"Plugin {owner}: failure in the route {name} ({failure.type_name})."
        ),
    )
