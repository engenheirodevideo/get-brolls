"""Ask the plugin resolvers for a sound or music file.

Only the command that exports calls this, only for the kinds in `RESOLVER_KINDS` and only
after the project's and the person's folders found nothing. The resolver says
where the file is; the core checks everything on disk and through the open descriptor. The
copy happens later, with `safe_copy.recheck(..., roots=...)` + `safe_copy.copy_from_fd`: always
a copy, never a hardlink or a permission change on the person's original.
"""

import logging
import os
from pathlib import Path

from .. import http as core_http
from .. import logs
from ..http import ProviderError
from . import guard, safe_copy
from .contracts import RESOLVER_KINDS, ResolverHit
from .files import is_link

_log = logs.get("sdk")

LICENSE_LABEL = "License reported by the plugin"


def _plain_hit(result):
    """`(path, license)` as plain `str`, or `None` when the resolver found nothing.

    It runs inside the isolation: `os.fspath` of a plugin object can run the plugin's
    code. Nothing that is not a plain `str` leaves here."""
    if result is None:
        return None
    if type(result) is not ResolverHit:
        raise ProviderError("the resolver must return ResolverHit(path, license) or None.")
    raw_path, license_text = result.path, result.license
    raw = os.fspath(raw_path)
    if type(raw) is not str or not raw or "\x00" in raw or not Path(raw).is_absolute():
        raise ProviderError("ResolverHit.path must be an absolute path to a file.")
    if license_text is not None:
        if type(license_text) is not str or not license_text.strip() or len(license_text) > guard.LICENSE_MAX_CHARS:
            raise ProviderError(f"ResolverHit.license must be text of up to {guard.LICENSE_MAX_CHARS} characters.")
        license_text = license_text.strip()
    return str(raw), license_text


class _RefusedError(Exception):
    error_code = "INVALID_DATA"  # the code of the `event=op` line (`logs.error_code`): a refusal, not a bug


def _checked_file(owner, raw, roots, extensions, roots_changed=False):
    """Check the file on disk (no plugin code runs here) and return
    `(resolved path, stat)`; the descriptor opened for the check is already closed.
    `roots` are the roots stored with the resolver, as text; `roots_changed`, whether
    one was left out because it did not match the pin recorded by `enable`."""
    roots = [Path(root) for root in roots]
    shown = guard.plain_line(Path(raw).name or "the file", limit=120)
    if not roots and roots_changed:
        raise _RefusedError(
            "the permissions.paths folders changed after the plugin was enabled and are ignored. Check them and run "
            f"plugins --action enable --id {owner}."
        )
    if not roots:
        raise _RefusedError("no folder of permissions.paths is valid on this system.")
    if is_link(Path(raw)):
        raise _RefusedError(f"{shown} is a link; point to the real file.")
    try:
        resolved = Path(raw).resolve(strict=True)
    except (OSError, RuntimeError, ValueError) as exc:
        raise _RefusedError(f"{shown} was not found ({type(exc).__name__}).") from None
    if not safe_copy.within_roots(resolved, roots):
        logs.event(_log, logging.WARNING, "plugin_path_refused", plugin=owner, reason="resolver_outside_roots")
        raise _RefusedError(f"{shown} is outside permissions.paths.")
    if resolved.suffix.lower() not in extensions:
        raise _RefusedError(f"{shown} does not have an accepted extension ({', '.join(extensions)}).")
    try:
        # `open_under`: with the file open, the path must still be inside the root: a
        # middle folder replaced with a link after the check above is refused.
        fd, info = safe_copy.open_under(resolved, roots)
    except safe_copy.UnsafeFileError as exc:
        if exc.reason == safe_copy.OUTSIDE:
            logs.event(_log, logging.WARNING, "plugin_path_refused", plugin=owner, reason="resolver_outside_roots")
        reasons = {
            safe_copy.NOT_REGULAR: f"{shown} is not a file.",
            safe_copy.LINKED: f"{shown} has more than one name on disk (hardlink) and was refused.",
            safe_copy.OUTSIDE: f"{shown} is outside permissions.paths.",
            safe_copy.CHANGED: f"{shown} changed while it was being opened.",
        }
        raise _RefusedError(reasons.get(exc.reason) or f"{shown} could not be opened ({exc.type_name}).") from None
    os.close(fd)
    cap = core_http.DOWNLOAD_MAX_BYTES
    if info.st_size > cap:
        raise _RefusedError(f"{shown} is over the limit of {cap // (1024 * 1024)} MB.")
    return resolved, info


def _failure_warning(owner, spec, failure):
    """Record `plugin_call_failed` and return the warning of a resolver that failed."""
    logs.event(_log, logging.WARNING, "plugin_call_failed", plugin=owner, resolver=spec.name, error=failure.type_name)
    if failure.text:
        return guard.prefixed(owner, failure.text)
    return f"Plugin {owner}: the resolver {spec.name} failed ({failure.type_name})."


def resolve_with_plugins(registry, kind, name, extensions):
    """`(hit, warnings)`: the first valid file that a resolver found for
    `name`, or `None`; each resolver that failed or returned something invalid becomes a
    warning `Plugin <id>: …` and the next one is asked. It never raises because of a plugin.

    The hit is `{"path", "store", "license", "resolver", "st_dev", "st_ino",
    "st_size"}`: `store` is always the id of the plugin that owns it; `license` is only informative
    (use `license_line` to show it); `st_*` are checked again when the file is copied."""
    if kind not in RESOLVER_KINDS:
        raise ValueError(f"A plugin resolver only applies to {', '.join(RESOLVER_KINDS)}; got {kind!r}.")
    if type(name) is not str or not name:
        raise ValueError("The name to look for must be non-empty text.")
    wanted = tuple(sorted({(ext if ext.startswith(".") else "." + ext).lower() for ext in map(str, extensions)}))
    warnings = []
    for owner, spec in registry.resolvers_for(kind):
        outcome = guard.attempt(owner, lambda spec=spec: _plain_hit(spec.resolve(kind, name)))
        if outcome.failure is not None:
            warnings.append(_failure_warning(owner, spec, outcome.failure))
            continue
        if outcome.value is None:
            continue
        raw, license_text = outcome.value
        try:
            resolved, info = _checked_file(
                owner, raw, registry.resolver_roots(spec.name), wanted, registry.resolver_roots_changed(spec.name)
            )
        except _RefusedError as exc:
            warnings.append(f"Plugin {owner}: the resolver {spec.name} was ignored: {exc}")
            continue
        hit = {
            "path": str(resolved),
            "store": owner,
            "license": guard.sanitize_text(owner, license_text) if license_text else None,
            "resolver": spec.name,
            "st_dev": info.st_dev,
            "st_ino": info.st_ino,
            "st_size": info.st_size,
        }
        logs.event(_log, logging.INFO, "plugin_resolved", plugin=owner, resolver=spec.name, kind=kind)
        return hit, warnings
    return None, warnings


def license_line(owner, text):
    """The license that the plugin reported, on one line and without active markup (link, image and
    emphasis come out escaped), always with the prefix that says who reported it. It never counts
    as `permit` and never goes into `rights.evidence`."""
    from ..delivery_render import inert

    clean = guard.sanitize_text(owner, str(text))
    return f"{LICENSE_LABEL} {owner}: {inert(clean, plugin=owner)}"
