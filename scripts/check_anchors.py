#!/usr/bin/env python3
"""Check that every `GUIDE.md#...` anchor cited in the plugin docs resolves to
a real heading of `docs/GUIDE.md`, and that the relative links of the README pages,
`docs/` and `references/` point to a file, and to a heading, that exists.

No external dependencies (stdlib). Usage:

    python3 scripts/check_anchors.py

Exits with code 0 and one confirmation line if everything resolves; otherwise
with code 1 and the list of broken anchors.
"""

# pylint: disable=missing-function-docstring,duplicate-code
# Legacy: occurrences that already existed (body identical to the code before 2.6.0); the
# duplication is the helper `_utf8_output`, repeated because each standalone script
# is self-contained and does not import from the others.

from __future__ import annotations

import contextlib
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
GUIDE_PATH = ROOT / "docs" / "GUIDE.md"

# Files where GUIDE.md#... anchors appear and must resolve.
TARGET_FILES = [
    ROOT / "SKILL.md",
    ROOT / "skills" / "get-brolls" / "SKILL.md",
    ROOT / "README.pt-BR.md",
    ROOT / "README.md",
    *sorted((ROOT / "docs").glob("*.md")),
    *sorted((ROOT / "commands").glob("*.md")),
    *sorted((ROOT / "references").glob("*.md")),
]

# Relative links of the README pages, `docs/` and `references/`: they must point to a
# file that exists, with an anchor that resolves when there is one.
RELATIVE_LINK_RE = re.compile(r"\]\((\.{1,2}/[^)\s]+|[\w./\-]+\.md(?:#[^)\s]+)?)\)")

# Matches `GUIDE.md#anchor` inside any link or text (example: `docs/GUIDE.md#installation)`,
# `${CLAUDE_PLUGIN_ROOT}/docs/GUIDE.md#storyboard)`), and stops at the first delimiter.
ANCHOR_REF_RE = re.compile(r"GUIDE\.md#([^\s)\"'\]`]+)")

HEADING_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*$")
FENCE_RE = re.compile(r"^\s*(```|~~~)")


def slugify(heading: str) -> str:
    """Reproduce the GitHub heading slug: lowercase, punctuation removed
    (accented letters, digits and `-`/`_` stay), spaces become hyphens."""
    text = heading.strip().lower()
    text = text.replace("`", "")
    text = re.sub(r"[^\w\s-]", "", text)
    return text.replace(" ", "-")


def extract_headings(markdown: str) -> set[str]:
    slugs: set[str] = set()
    seen: dict[str, int] = {}
    in_fence = False
    for line in markdown.splitlines():
        if FENCE_RE.match(line):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        match = HEADING_RE.match(line)
        if not match:
            continue
        slug = slugify(match.group(2))
        if slug in seen:
            seen[slug] += 1
            slug = f"{slug}-{seen[slug]}"
        else:
            seen[slug] = 0
        slugs.add(slug)
    return slugs


def find_anchor_refs(markdown: str) -> list[str]:
    return ANCHOR_REF_RE.findall(markdown)


def find_relative_links(markdown: str) -> list[str]:
    return RELATIVE_LINK_RE.findall(markdown)


def check_relative_links(path: Path, markdown: str) -> list[str]:
    """Every relative `.md` link of the file resolves to a real
    file; the anchor, when there is one, resolves to one of its headings."""
    problems: list[str] = []
    for link in find_relative_links(markdown):
        target, _, anchor = link.partition("#")
        if not target.endswith(".md"):
            continue
        resolved = (path.parent / target).resolve()
        if not resolved.exists():
            problems.append(f"{path.relative_to(ROOT).as_posix()}: broken link {link}")
            continue
        if anchor and anchor not in extract_headings(resolved.read_text(encoding="utf-8")):
            problems.append(f"{path.relative_to(ROOT).as_posix()}: broken anchor {link}")
    return problems


def check() -> list[str]:
    problems: list[str] = []
    if not GUIDE_PATH.exists():
        return [f"{GUIDE_PATH}: file not found"]
    guide_slugs = extract_headings(GUIDE_PATH.read_text(encoding="utf-8"))
    for path in TARGET_FILES:
        if not path.exists():
            continue
        text = path.read_text(encoding="utf-8")
        problems.extend(
            f"{path.relative_to(ROOT).as_posix()}: broken anchor GUIDE.md#{anchor}"
            for anchor in find_anchor_refs(text)
            if anchor not in guide_slugs
        )
        if path.parent.name in {"docs", "references"} or path.name.startswith("README"):
            problems.extend(check_relative_links(path, text))
    return problems


def main() -> int:
    problems = check()
    if problems:
        print("Broken anchors found:")
        for problem in problems:
            print(f"- {problem}")
        return 1
    print("Every cited anchor and relative link resolves.")
    return 0


def _utf8_output() -> None:
    """Print non-ASCII text as UTF-8 even where the console default is a legacy code page."""
    for stream in (sys.stdout, sys.stderr):
        # TextIO does not declare `reconfigure`; streams without it fall into the except.
        with contextlib.suppress(AttributeError, OSError):
            stream.reconfigure(encoding="utf-8")  # pyright: ignore[reportAttributeAccessIssue]


if __name__ == "__main__":
    _utf8_output()
    sys.exit(main())
