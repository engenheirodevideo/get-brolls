"""The searches of a beat that came back empty: what keeps the next step from suggesting the same one again."""

from .models import now

# Limit of the record of empty searches: it is memory for guidance, not history.
MAX_EMPTY_SEARCHES = 500


def _empty_log(data):
    """`empty_searches` of the manifest, only with readable entries; garbage becomes an empty list."""
    log = (data or {}).get("empty_searches") if isinstance(data, dict) else None
    if not isinstance(log, list):
        return []
    return [e for e in log if isinstance(e, dict)]


def record_empty_searches(ledger, shot, empty):
    """Keep in the manifest that `search --shot` came back empty in this source, with this query.

    This is what takes the `brief-search` step out of the loop: without the record, the ladder
    suggested the same source and the same query forever, and never tried the next allowed one.
    An unreadable record (edited by hand) is made again; it never breaks the search.
    """
    log = _empty_log(ledger.data)
    for provider, query in empty:
        entry = {"shot": shot, "provider": provider, "query": query}
        if not any({k: e.get(k) for k in entry} == entry for e in log):
            log.append({**entry, "at": now()})
    ledger.data["empty_searches"] = log[-MAX_EMPTY_SEARCHES:]
    ledger.save("search-empty")


def tried_searches(data, shot):
    """Pairs (source, query) in which the search for this beat already came back empty."""
    return {
        (e.get("provider"), e.get("query"))
        for e in _empty_log(data)
        if e.get("shot") == shot and isinstance(e.get("provider"), str) and isinstance(e.get("query"), str)
    }
