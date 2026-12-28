"""Base of the journey tests: the whole product through the real CLI, with no network and without touching ~/.getbrolls.

Each journey test gets its own personal folder (`GB_HOME`), project and synthetic video.
The search source is a local `demo` plugin (a provider plus a preview route that copies the synthetic video):
the path `brief → search → preview → approve → permit → fetch → deliver` runs for real, with the real FFmpeg,
and the only thing missing is the internet. Everything goes through a subprocess (`_cli.run_cli`), as the person
or the agent would use it, so the exit code, the success JSON (stdout) and the error JSON (stderr) are the real ones.
"""

import copy
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

# The skill's personal folder goes to a temp dir: no test touches ~/.getbrolls.
import _isolation  # noqa: F401  (import effect: sets GB_HOME)  # pylint: disable=unused-import
from _cli import run_cli
from _media import synth_video
from _paths import CLI_ARGV

from getbrolls.ledger import Ledger

EVIDENCE = "Own synthetic test material."
APPROVAL = "I approve this shot for the video."

# The beats are in Portuguese on purpose: a brief can be in Portuguese, and its accents go through the whole
# journey. The journey tests quote their ids and queries.
BRIEF = {
    "version": 1,
    "video": {
        "title": "Reel about the sea",
        "objective": "Show the calm sea before the storm",
        "audience": "People who edit video",
        "delivery": {"format": "native", "duration_s": 30, "platform": "instagram"},
    },
    "rights": {"posture": "per_item_evidence", "stock_allowed": False, "notes": None},
    "defaults": {"allowed_sources": ["demo"], "intent": "literal", "duration_hint_s": 4, "stock": False},
    "beats": [
        {
            "id": "abertura",
            "narration": "O mar estava calmo naquela manhã.",
            "target": "Mar calmo ao amanhecer",
            "queries": ["mar calmo"],
        },
        {
            "id": "tempestade",
            "narration": "Então o céu fechou de repente.",
            "target": "Nuvens escuras sobre o mar",
            "queries": ["nuvens escuras"],
        },
    ],
}

# Fake source: two answers per search (ids 1 and 2), none for the word "nada". The preview route copies the
# synthetic video that the test points to in DEMO_SOURCE and writes down each call in DEMO_CALLS.
PLUGIN_CODE = """
import os
import shutil
from pathlib import Path

from getbrolls.sdk import ProviderCapabilities, RouteResult


class Source:
    name = "demo"
    capabilities = ProviderCapabilities(search=True, route="demo")

    def __init__(self, api):
        self.api = api

    def one(self, number, query):
        item = self.api.candidate("demo", number, "Demo " + query + " " + number, "https://demo.example/v/" + number)
        item["preview"]["embed_url"] = "https://demo.example/embed/" + number
        item["media"]["duration_s"] = 6
        item["media"]["kind"] = "video"
        return item

    def search(self, query, limit, media):
        if "nada" in query:
            return []
        return [self.one("1", query), self.one("2", query)][:limit]

    def resolve(self, url):
        return None

    def refresh(self, item):
        return item


class Copy:
    name = "demo"
    stage = "preview"

    def prepare(self, item, workdir):
        with Path(os.environ["DEMO_CALLS"]).open("a", encoding="utf-8") as calls:
            calls.write(item["id"] + "\\n")
        target = workdir / "v.mp4"
        shutil.copyfile(os.environ["DEMO_SOURCE"], target)
        return RouteResult(target, None)


def register(api):
    api.provider(Source(api))
    api.route(Copy())
"""
PLUGIN_MANIFEST = {
    "id": "demo",
    "name": "Demo",
    "version": "0.1.0",
    "sdk_api": 1,
    "requires_getbrolls": ">=2.5,<2.7",
    "entry": "plugin.py",
    "contributes": {"providers": ["demo"], "routes": ["demo"]},
    "permissions": {"network": ["demo.example"], "env": []},
}


def write_brief(project, data=None):
    """BRIEF.md with a single JSON block (the format that `brief` reads)."""
    body = json.dumps(BRIEF if data is None else data, ensure_ascii=False, indent=2)
    path = Path(project) / "BRIEF.md"
    path.write_text("---\ntype: brief\n---\n\n# Brief\n\n```json\n" + body + "\n```\n", encoding="utf-8")
    return path


def brief_with(**changes):
    """Copy of the journey BRIEF with `changes` at the root."""
    data = copy.deepcopy(BRIEF)
    data.update(changes)
    return data


def install_plugin(home, manifest, code):
    """Writes a plugin to `<home>/plugins/<id>` (still off)."""
    folder = Path(home) / "plugins" / manifest["id"]
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "getbrolls-plugin.json").write_text(json.dumps(manifest), encoding="utf-8")
    (folder / "plugin.py").write_text(code, encoding="utf-8")
    return folder


class JourneyCase(unittest.TestCase):
    """A personal folder, a project and a synthetic video per test; `gb(...)` runs the real CLI against them."""

    def setUp(self):
        base = Path(tempfile.mkdtemp(prefix="gb-journey-")).resolve()
        self.addCleanup(shutil.rmtree, base, ignore_errors=True)
        self.home = base / "home"
        self.project = base / "project"
        self.project.mkdir()
        self.calls = base / "calls.txt"
        self.source = base / "source.mp4"
        synth_video(self.source, size="160x90", duration=6, rate=10)
        self.env = {
            "GB_HOME": str(self.home),
            "GB_CACHE_DIR": str(base / "cache"),
            "DEMO_SOURCE": str(self.source),
            "DEMO_CALLS": str(self.calls),
            "GB_PACE_MIN_S": "0",
            "GB_PACE_MAX_S": "0",
        }

    def gb(self, *args, expect=0, project=True):
        """Runs `gb.py <args> --project <project>`; returns the JSON of stdout (expect=0) or of stderr."""
        return run_cli(*args, project=self.project if project else None, expect=expect, env=self.env)

    def raw(self, *args):
        """The raw subprocess (for what does not come out as JSON, such as the argparse usage)."""
        return subprocess.run(
            [*CLI_ARGV, *map(str, args), "--project", str(self.project)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            env={**os.environ, **self.env},
            check=False,
        )

    def enable_demo(self):
        """Installs and turns on the `demo` plugin through the CLI, like a person (`plugins --action enable --yes`)."""
        install_plugin(self.home, PLUGIN_MANIFEST, PLUGIN_CODE)
        done = self.gb("plugins", "--action", "enable", "--id", "demo", "--yes", project=False)
        self.assertTrue(done["enabled"], done)

    def search(self, query, shot, expect=0):
        return self.gb("search", "--provider", "demo", "--query", query, "--shot", shot, expect=expect)

    def manifest(self):
        return json.loads((self.project / "brolls" / "manifest.json").read_text(encoding="utf-8"))

    def item(self, ident):
        return next(row for row in self.manifest()["items"] if row["id"] == ident)

    def ledger_bytes(self):
        """The manifest as it is on disk: proof that a refusal wrote nothing."""
        return (self.project / "brolls" / "manifest.json").read_bytes()

    def approve(self, ident, expect=0):
        return self.gb("approve", "--candidate", ident, "--by", "reviewer", "--statement", APPROVAL, expect=expect)

    def permit(self, ident, expect=0):
        return self.gb("permit", "--candidate", ident, "--evidence", EVIDENCE, expect=expect)

    def collect(self, ident, start=0, end=2):
        """preview → approve → permit → fetch of one candidate; returns the JSON of the fetch."""
        self.gb("preview", "--candidate", ident, "--start", start, "--end", end)
        self.approve(ident)
        self.permit(ident)
        return self.gb("fetch", "--candidate", ident)

    def calls_made(self):
        return self.calls.read_text(encoding="utf-8").splitlines() if self.calls.exists() else []

    def ledger(self):
        return Ledger(self.project, recover=False)
