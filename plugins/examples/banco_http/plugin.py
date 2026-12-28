# AGPL-3.0-only. See PLUGIN_EXCEPTION.md to reuse this example in your plugin.
"""Example for the getbrolls SDK: a video stock library with an authenticated API.

`search` asks the API for the list with the token from BANCO_HTTP_TOKEN. Downloading the
original consumes a license of the account, so the route `banco_http` has `stage="fetch"`: the
core only calls it in `fetch`, after the human approval and `permit`. The route records the
license that the API returns (it becomes extra evidence in `rights.evidence`) and downloads the
file with `api.download`, with the token in the header, never in the URL or in the log.

Guidance for the person goes out in `PluginError`: it is the only exception whose text the core
shows (`Plugin banco_http: ...`); any other one appears only by its type.
"""

from getbrolls.sdk import PluginError, ProviderCapabilities, RouteResult

API = "https://api.banco.example/v1"


class HttpLibrary:
    """Provider of the stock library: searches through the API and builds the authenticated header of the calls."""

    name = "banco_http"
    capabilities = ProviderCapabilities(
        search=True, match_kind="illustrative", env_key="BANCO_HTTP_TOKEN", transport="banco_http", route="banco_http"
    )

    def __init__(self, api):
        self.api = api

    def headers(self):
        """`Authorization` header with the token of the account, or `PluginError` if it is not configured."""
        token = self.api.env("BANCO_HTTP_TOKEN")
        if not token:
            raise PluginError("Set BANCO_HTTP_TOKEN to your account token at the stock library.")
        return {"Authorization": f"Bearer {token}"}

    def search(self, query, limit, media):  # pylint: disable=unused-argument  # noqa: ARG002 - fixed Provider.search signature; this library only has video
        """Video candidates from the API for `query`, limited to `limit`."""
        data = self.api.get_json(f"{API}/search", {"q": query, "limit": limit}, headers=self.headers())
        found = []
        for row in data.get("items", [])[:limit]:
            item = self.api.candidate(self.name, row["id"], row["title"], row.get("page_url"))
            item["media"].update(duration_s=row.get("duration"), kind="video")
            # What the person sees before approving: with no thumbnail and no player, the core
            # refuses to approve a plugin candidate (there is nothing to show).
            item["preview"].update(poster_url=row.get("thumb_url"), embed_url=row.get("embed_url"))
            found.append(item)
        return found

    def resolve(self, url):  # pylint: disable=unused-argument  # noqa: ARG002 - fixed Provider.resolve signature; this example recognizes no URL
        """This stock library does not recognize a URL pasted from outside: always `None`."""
        return

    def refresh(self, item):
        """Return `item` unchanged: this stock library does not need to update metadata later."""
        return item


class LicensedDownload:  # pylint: disable=too-few-public-methods  # SDK contract: a route is just one `prepare`
    """Fetch route: records the license that the API returns and downloads the original with Authorization."""

    name = "banco_http"
    stage = "fetch"

    def __init__(self, source, api):
        self.source = source
        self.api = api

    def prepare(self, item, workdir):  # pylint: disable=unused-argument  # noqa: ARG002 - the core handles the workdir; api.download writes to it
        """Download the licensed video from the API and return the path and the text of the license."""
        ident = item["source_id"]
        license_info = self.api.get_json(f"{API}/videos/{ident}/license", headers=self.source.headers())
        path = self.api.download(f"{API}/videos/{ident}/file", "original.mp4", headers=self.source.headers())
        text = license_info.get("text")
        return RouteResult(path, license=text if isinstance(text, str) and text.strip() else None)


def register(api):
    """Entry point of the SDK: registers the provider `banco_http` and the licensed fetch route."""
    source = HttpLibrary(api)
    api.provider(source)
    api.route(LicensedDownload(source, api))
