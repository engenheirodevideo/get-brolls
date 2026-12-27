# AGPL-3.0-only. See PLUGIN_EXCEPTION.md to reuse this example in your plugin.
"""Example for the getbrolls SDK: a source that searches for videos by name in a local folder.

Point PASTA_LOCAL_DIR to the folder; it has to be inside one of the roots of
`permissions.paths` in the manifest. The search returns only metadata. The route
`pasta_local` (stage="preview") copies the chosen file to the core's working folder
with `api.local_file`: `preview --start/--end` works without `resolve --file`.
The command `recentes` lists the newest videos in the folder (`getbrolls x pasta_local recentes`).
Messages for the person go out in `PluginError` (for any other exception the core shows only the type).
"""

import hashlib
from pathlib import Path

from getbrolls.sdk import PluginError, ProviderCapabilities, RouteResult

VIDEO_SUFFIXES = (".mp4", ".mov", ".m4v", ".webm")
DEFAULT_RECENT = 5
MAX_RECENT = 50


def _ident(path):
    return hashlib.sha256(path.as_posix().encode()).hexdigest()[:16]


class LocalFolder:
    """Provider of the local folder: searches for videos by file name and lists the most recent ones."""

    name = "pasta_local"
    capabilities = ProviderCapabilities(search=True, transport="local", seek="local", route="pasta_local")

    def __init__(self, api):
        self.api = api

    def _folder(self):
        raw = self.api.env("PASTA_LOCAL_DIR")
        if not raw or not Path(raw).is_dir():
            raise PluginError("Set PASTA_LOCAL_DIR to the folder with your B-rolls.")
        return Path(raw)

    def videos(self):
        """Videos in the configured folder, in a stable order, by the extensions in `VIDEO_SUFFIXES`."""
        return [p for p in sorted(self._folder().rglob("*")) if p.is_file() and p.suffix.lower() in VIDEO_SUFFIXES]

    def search(self, query, limit, media):  # pylint: disable=unused-argument  # noqa: ARG002 - fixed Provider.search signature; this source only has video
        """Candidates whose file name contains all the words of `query`."""
        words = [w for w in query.lower().split() if w]
        found = [path for path in self.videos() if all(w in path.stem.lower() for w in words)]
        return [self.api.candidate(self.name, _ident(path), path.stem) for path in found[:limit]]

    def resolve(self, url):  # pylint: disable=unused-argument  # noqa: ARG002 - fixed Provider.resolve signature; this source recognizes no URL
        """This source does not recognize a URL pasted from outside: always `None`."""
        return

    def refresh(self, item):
        """Return `item` unchanged: this source does not need to update metadata later."""
        return item

    def recent(self, args, ctx):
        """`getbrolls x pasta_local recentes [--arg limite=N] [--project P]`: read only."""
        try:
            limit = min(max(int(args.get("limite", DEFAULT_RECENT)), 1), MAX_RECENT)
        except ValueError:
            raise PluginError("--arg limite=N must be a whole number.") from None
        newest = sorted(self.videos(), key=lambda p: p.stat().st_mtime, reverse=True)[:limit]
        in_project = sum(1 for item in ctx.candidates() if item.get("provider") == self.name)
        return {"arquivos": [p.name for p in newest], "candidatos_no_projeto": in_project}


class FolderCopy:  # pylint: disable=too-few-public-methods  # SDK contract: a route is just one `prepare`
    """Preview route: finds the file by the id from the search and asks the core for a working copy."""

    name = "pasta_local"
    stage = "preview"

    def __init__(self, source, api):
        self.source = source
        self.api = api

    def prepare(self, item, workdir):  # pylint: disable=unused-argument  # noqa: ARG002 - the core takes care of the workdir; api.local_file writes to it
        """Copy the file already found in the search to the core's working folder."""
        for path in self.source.videos():
            if _ident(path) == item["source_id"]:
                return RouteResult(self.api.local_file(path))
        raise PluginError("The file is no longer in the folder. Run the search again.")


def register(api):
    """SDK entry point: registers the provider `pasta_local`, the preview route and the command `recentes`."""
    source = LocalFolder(api)
    api.provider(source)
    api.route(FolderCopy(source, api))
    api.command("recentes", source.recent, "List the most recent videos in the folder (--arg limite=N)")
