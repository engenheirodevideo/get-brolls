#!/usr/bin/env python3
"""Looks for published advisories about the versions pinned in this repository, and for a yt-dlp that fell behind.

Usage (from any folder; it needs the network):

    python3 scripts/check_pins.py

It reads the pins from their own files and asks, in one request each: OSV (https://osv.dev) about the packages, GitHub
about the Actions (OSV does not compare their versions) and PyPI for the newest yt-dlp. It changes nothing.
`.github/workflows/pins.yml` runs it every week. Only GitHub receives the `GITHUB_TOKEN` of the environment: without
one, it answers 60 questions per hour to each address.

Exit 0 with nothing found; 1 when a pinned version has an advisory or yt-dlp is too old; 2 when a file or a service
could not be read, so nothing is known.
"""

from __future__ import annotations

import dataclasses
import http.client
import json
import os
import re
import sys
import time
import urllib.request
from collections.abc import Callable, Iterator
from datetime import date
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

ROOT = Path(__file__).resolve().parent.parent
OSV = "https://api.osv.dev/v1/querybatch"
GITHUB = "https://api.github.com/advisories"
GITHUB_PAGE = 100
NEWEST_YTDLP = "https://pypi.org/pypi/yt-dlp/json"
# The sites change often and an old yt-dlp stops working. Dependabot does not raise it: see .github/dependabot.yml.
MAX_DAYS_BEHIND = 60
ATTEMPTS = 3

REQUIREMENTS = (
    "requirements.txt",
    "requirements-bootstrap.txt",
    "requirements-dev.txt",
    "packaging/build-constraints.txt",
)
NPM_LOCK = "assets/playwright/package-lock.json"
WORKFLOWS = ".github/workflows"

_REQUIREMENT = re.compile(r"(?m)^([\w.-]+)(?:\[[\w,.-]+\])?==([^\s;]+)")
_PIP_INSTALL = re.compile(r'pip install "([\w.-]+)==([^"]+)"')
_ACTION = re.compile(r"uses: ([\w.-]+/[\w.-]+)[\w./-]*@[0-9a-f]{40} # v(\S+)")

ACTIONS = "GitHub Actions"
Fetch = Callable[[str, dict | None], Any]


class CheckError(Exception):
    """A file or a service that could not be read."""


@dataclasses.dataclass(frozen=True, order=True)
class Pin:
    """One pinned version, with the ecosystem as OSV names it, and the file that pins it."""

    ecosystem: str
    name: str
    version: str
    source: str


def _pins_of_file(root: Path, source: str) -> Iterator[Pin]:
    text = (root / source).read_text(encoding="utf-8")
    if source == NPM_LOCK:
        for path, package in json.loads(text)["packages"].items():
            if path:  # the empty one is this repository
                yield Pin("npm", path.rpartition("node_modules/")[2], package["version"], source)
        return
    if source in REQUIREMENTS:
        yield from (Pin("PyPI", name, version, source) for name, version in _REQUIREMENT.findall(text))
        return
    yield from (Pin("PyPI", name, version, source) for name, version in _PIP_INSTALL.findall(text))
    yield from (Pin(ACTIONS, name, version, source) for name, version in _ACTION.findall(text))


def pins(root: Path) -> list[Pin]:
    """Every pinned version; `CheckError` for a file with none, which this script then no longer understands."""
    workflows = sorted(path.relative_to(root).as_posix() for path in (root / WORKFLOWS).glob("*.yml"))
    found: set[Pin] = set()
    for source in (*REQUIREMENTS, NPM_LOCK, *workflows):
        try:
            of_file = set(_pins_of_file(root, source))
        except (OSError, ValueError, KeyError) as exc:
            raise CheckError(f"{source} could not be read: {exc!r}") from exc
        if not of_file:
            raise CheckError(f"{source} has no pinned version that this script can read.")
        found |= of_file
    return sorted(found)


def fetch_json(url: str, body: dict | None = None) -> Any:
    """The JSON that `url` answers, to a POST when there is a body; it tries again before it gives up."""
    data = None if body is None else json.dumps(body).encode()
    headers = {"Content-Type": "application/json"}
    request = urllib.request.Request(url, data=data, headers=headers)  # noqa: S310 - the three fixed addresses
    token = os.environ.get("GITHUB_TOKEN")
    if token and url.startswith(GITHUB):
        request.add_unredirected_header("Authorization", f"Bearer {token}")
    for attempt in range(1, ATTEMPTS + 1):
        try:
            with urllib.request.urlopen(request, timeout=30) as answer:  # noqa: S310 - the same
                return json.load(answer)
        except (OSError, ValueError, http.client.HTTPException) as exc:
            if attempt == ATTEMPTS:
                raise CheckError(f"{url} did not answer: {exc}") from exc
            time.sleep(5 * attempt)
    raise AssertionError("unreachable")


def advisories(found: list[Pin], fetch: Fetch) -> list[str]:
    """One line for each pin with a published advisory, the Actions apart: see `action_advisories`."""
    found = [pin for pin in found if pin.ecosystem != ACTIONS]
    queries = [{"package": {"ecosystem": pin.ecosystem, "name": pin.name}, "version": pin.version} for pin in found]
    results = fetch(OSV, {"queries": queries}).get("results")
    if not isinstance(results, list) or len(results) != len(found):
        raise CheckError("OSV did not answer about every pinned version.")
    # A slow query comes back with only a token for its next page: that is not "no advisory".
    if any(result.get("next_page_token") and not result.get("vulns") for result in results):
        raise CheckError("OSV gave an incomplete answer.")
    return [
        f"{pin.name} {pin.version} ({pin.source}) has a published advisory: "
        + ", ".join(f"https://osv.dev/vulnerability/{item['id']}" for item in result["vulns"])
        for pin, result in zip(found, results, strict=True)
        if result.get("vulns")
    ]


def action_advisories(found: list[Pin], fetch: Fetch) -> list[str]:
    """One line for each Action with a published advisory: GitHub compares the versions and answers what applies."""
    actions = [pin for pin in found if pin.ecosystem == ACTIONS]
    if not actions:
        return []
    affects = ",".join(sorted({f"{pin.name}@{pin.version}" for pin in actions}))
    answer = fetch(f"{GITHUB}?{urlencode({'ecosystem': 'actions', 'affects': affects, 'per_page': GITHUB_PAGE})}", None)
    if not isinstance(answer, list) or len(answer) >= GITHUB_PAGE:
        raise CheckError("GitHub gave an incomplete answer.")
    try:
        links = [(item["html_url"], {v["package"]["name"].lower() for v in item["vulnerabilities"]}) for item in answer]
    except (KeyError, TypeError) as exc:
        raise CheckError(f"GitHub gave an answer that this script cannot read: {exc!r}.") from exc
    return [
        f"{pin.name} {pin.version} ({pin.source}) has a published advisory: {link}"
        for link, names in links
        for pin in actions
        if pin.name.lower() in names
    ]


def _release_day(version: str) -> date:
    """The version of yt-dlp is the day of its release, sometimes with one more number: `2026.12.12`."""
    try:
        year, month, day = (int(part) for part in version.split(".")[:3])
        return date(year, month, day)
    except ValueError as exc:
        raise CheckError(f"the yt-dlp version {version!r} is not a date.") from exc


def old_ytdlp(found: list[Pin], fetch: Fetch) -> list[str]:
    """One line when the pinned yt-dlp is too far behind the newest release."""
    pinned = next((pin.version for pin in found if pin.name == "yt-dlp"), "")
    newest = str(fetch(NEWEST_YTDLP, None).get("info", {}).get("version"))
    behind = (_release_day(newest) - _release_day(pinned)).days
    if behind <= MAX_DAYS_BEHIND:
        return []
    problem = f"yt-dlp {pinned} is {behind} days behind {newest} (the limit is {MAX_DAYS_BEHIND})"
    return [f"{problem}: raise it with yt-dlp-ejs in requirements.in, as docs/DEVELOPMENT.md explains."]


def main(root: Path = ROOT, fetch: Fetch = fetch_json) -> int:
    """Entry point; `root` and `fetch` are seams for the tests."""
    try:
        found = pins(root)
        problems = advisories(found, fetch) + action_advisories(found, fetch) + old_ytdlp(found, fetch)
    except CheckError as exc:
        print(f"check_pins: {exc} Nothing is known about the pinned versions; run it again.", file=sys.stderr)
        return 2
    for problem in problems:
        print(f"- {problem}", file=sys.stderr)
    if problems:
        return 1
    print(f"{len(found)} pinned versions: no published advisory, and yt-dlp is recent.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
