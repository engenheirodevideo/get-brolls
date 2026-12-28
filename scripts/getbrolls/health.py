"""Opt-in real provider smoke checks; never prints credentials or downloads video."""

import time

from . import labels, providers
from .config import env_is_set
from .http import ProviderError
from .runtime import REDACT_LIMIT, redact
from .sdk.contracts import CORE

METADATA_ONLY = "no_media_url (metadata-only source)"


def _plugin_detail(owner, error):
    """Text of the error of a plugin source ("Plugin <id>: …", already sanitized by the
    guard: no secret, one line) instead of the generic sentence; `None` for the others."""
    text = str(error) if isinstance(error, ProviderError) else ""
    if owner in (None, CORE) or not text.startswith(f"Plugin {owner}:"):
        return None
    return f"[{type(error).__name__}] {labels.for_log(redact(text, limit=None), REDACT_LIMIT)}"


def _plugin_refresh(source, owner, row):
    """Refresh of a plugin source without reporting a design choice as a failure: the
    route brings the file (it does not even call refresh), and a source without `media_url` in the search is
    metadata-only. A refresh that really fails becomes a field; it does not bring down a search that worked."""
    if source.capabilities.route:
        return {"refresh": "route"}
    if not row.get("media_url"):
        return {"refresh": METADATA_ONLY}
    try:
        fresh = providers.refresh(row)
    except ProviderError as error:
        detail = _plugin_detail(owner, error) or f"[{type(error).__name__}] The refresh returned no file."
        return {"refresh": "failed", "refresh_detail": detail}
    return {"refresh": "media_url_available" if fresh.get("media_url") else METADATA_ONLY}


def live_checks():
    """Real search (limit 1) and refresh on each loaded source, without downloading media."""
    results = []
    from .sdk.registry import get_registry

    reg = get_registry()
    builtin = ("commons", "nasa", "pexels", "pixabay", "youtube")
    extra = tuple(
        n
        for n in reg.provider_names()
        if n not in builtin and reg.provider(n).capabilities.search  # type: ignore[union-attr]
    )
    for name in builtin + extra:
        prov = reg.provider(name)
        key = prov.capabilities.env_key if prov else None  # type: ignore[union-attr]
        if key and not env_is_set(key, reg.owner("provider", name)):
            results.append({"provider": name, "status": "not_tested_missing_key", "env_key": key})
            continue
        start = time.monotonic()
        try:
            rows = providers.search(name, "earth", 1)
            result = {
                "provider": name,
                "status": "search_ok" if rows else "search_ok_empty",
                "count": len(rows),
            }
            if rows and name != "youtube":
                owner = reg.owner("provider", name)
                if owner != CORE:
                    result.update(_plugin_refresh(reg.provider(name), owner, rows[0]))
                else:
                    fresh = providers.refresh(rows[0])
                    result["refresh"] = "media_url_available" if fresh.get("media_url") else "no_media_url"
            result["seconds"] = round(time.monotonic() - start, 3)
            results.append(result)
        except (ValueError, OSError) as error:
            # Provider/network failures: arbitrary upstream response text, timeouts,
            # DNS, etc. Never a key, only the exception class name — except the text of
            # a plugin's own error, which the guard already sanitized for the person.
            results.append(
                {
                    "provider": name,
                    "status": "failed",
                    "seconds": round(time.monotonic() - start, 3),
                    "detail": _plugin_detail(reg.owner("provider", name), error)
                    or f"[{type(error).__name__}] Check the configuration, the connection and whether "
                    "the source is available; no key is shown.",
                }
            )
        except (KeyError, TypeError, AttributeError) as error:
            # Bug signatures, not provider/network trouble: keep them visibly distinct
            # so nobody goes looking for a connectivity problem instead.
            results.append(
                {
                    "provider": name,
                    "status": "failed",
                    "seconds": round(time.monotonic() - start, 3),
                    "detail": f"[{type(error).__name__}] Unexpected internal error (bug). It is not a problem with "
                    "the configuration or the connection of the source.",
                }
            )
    return {
        "checks": results,
        "scope": (
            "Real search with limit 1, and refresh. It does not check the full download, "
            "whether social links exist and play, or rights. It may use API quota."
        ),
    }
