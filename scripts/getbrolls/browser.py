"""Reviewable Playwright CLI capture plan; browser interactions stay with agent."""

# pylint: disable=missing-function-docstring
# Legacy: occurrences that already existed (body identical to the code before 2.6.0).

import json
from datetime import UTC

from . import _paths, effects
from .http import public_url
from .review import project_id
from .rules import domain_matches


def playwright_spec():
    """`@playwright/cli@<version>`: the version that `setup` installs, read from its `package.json` (one source)."""
    manifest = json.loads(_paths.data_path("assets/playwright/package.json").read_text(encoding="utf-8"))
    return "@playwright/cli@" + manifest["dependencies"]["@playwright/cli"]


def plan(ledger, url, rules):
    if not public_url(url):
        raise ValueError("Use a public HTTPS URL without credentials.")
    if domain_matches(url, rules["blocked_domains"]):
        raise ValueError("This domain is blocked by the user.")
    if not any(t in rules["asset_types"] for t in ("web_screenshot", "news_screenshot")):
        raise ValueError("Screenshots are turned off in RULES.md.")
    asset_type = "news_screenshot" if "news_screenshot" in rules["asset_types"] else "web_screenshot"
    b = rules["browser"]
    mode = b["viewport"]
    w = b[mode + "_width"]
    h = b[mode + "_height"]
    session = "gb-" + project_id(ledger)[:8]
    project = ledger.root.parent
    effects.mkdir(project / "output/playwright", parents=True, exist_ok=True)
    from datetime import datetime

    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
    # The commands run in the project folder (`cwd`): the file path is relative, without the path of this machine.
    capture = "output/playwright/capture-" + stamp + ".png"
    prefix = [
        "npx",
        "--yes",
        "--package",
        playwright_spec(),
        "playwright-cli",
        "-s=" + session,
    ]
    commands = [
        [*prefix, "open", url, "--headed"],
        [*prefix, "resize", str(w), str(h)],
        [*prefix, "snapshot"],
        prefix + ["screenshot", "--filename=" + capture] + (["--full-page"] if b["full_page"] else []),
    ]
    return {
        "asset_type": asset_type,
        "url": url,
        "viewport": {"width": w, "height": h, "kind": mode, "emulates_device": False},
        "output": str(project / capture),
        "cwd": str(project),
        "commands": commands,
        "editorial_rules": rules["editorial_rules"],
        "preferred_domains": rules["preferred_domains"],
        "instructions": [
            "Run the commands in the project folder (cwd).",
            "Run open/resize and read the snapshot before you interact.",
            "Confirm the headline, the date, the author, the URL and that the content loaded.",
            "If you need to, interact through the refs of the snapshot and take a new snapshot.",
            "A capture does not get past a paywall/login and does not confirm the authorship by itself.",
            (
                f"Import the PNG with resolve --file --asset-type {asset_type} --source-url URL --title TITLE "
                "--captured-at ISO --shot ID."
            ),
            "Preview, human review, permit and fetch are still required.",
        ],
    }
