# HTTP stock library (example)

Example plugin for the getbrolls SDK: a video stock library with an
authenticated API. It shows the complete path of a file that **consumes a
license**: the search returns metadata, and the original is downloaded only in
`fetch`, after the human approval and `permit`, through the route `banco_http`
(`stage="fetch"`).

`api.banco.example` is an example host: to use it for real, replace the URL in
`plugin.py` and the host in `permissions.network` with those of your stock
library's API.

## What it does

- `search` calls `GET /v1/search` with `Authorization: Bearer $BANCO_HTTP_TOKEN`
  and returns one candidate per item (title, public page, duration, thumbnail
  `thumb_url` and player `embed_url`). With no thumbnail and no player, there is
  nothing to show the person, and `approve` refuses the candidate.
- The route `banco_http` calls `GET /v1/videos/<id>/license` and records the text
  that comes back as the license; then it downloads `GET /v1/videos/<id>/file` with
  `api.download`, which writes the file to the work folder that the core created.
- The core checks the file (inside the work folder, up to 512 MB, readable by
  `ffprobe`), cuts the approved range and writes it to `broll/` (in a 2.5 project,
  `brolls/clips/`). The license goes into `rights.evidence` as
  `License recorded by the plugin banco_http: …`,
  **after** the human permit.
- The token goes only in the header: it never appears in the URL, in the log or in an error message.

## Workflow

```sh
getbrolls search --provider banco_http --query "beach" --project <project>
getbrolls preview --candidate banco_http:<id> --start 0 --end 4 --reference-only --project <project>
getbrolls approve --candidate banco_http:<id> --by NAME --channel chat --statement "exact words" --project <project>
getbrolls permit --candidate banco_http:<id> --evidence "real conditions of the plan" --project <project>
getbrolls fetch --candidate banco_http:<id> --project <project>
```

`preview` without `--reference-only` is refused with a message that says so:
downloading the preview would spend the license before the human decision.

## Installation

The example ships inside the getbrolls installation: `<install.data_root>` is the
data folder that `doctor` shows in `install.data_root` (in a clone or in the
plugin, the root of the installation; in the package, its `_data` folder). With the
absolute path, the command works from any folder.

```sh
getbrolls plugins --action install --source <install.data_root>/plugins/examples/banco_http
getbrolls plugins --action install --source <install.data_root>/plugins/examples/banco_http --yes --expect <sha256 from the preview>
```

The first one only shows the manifest, the permissions, the origin and the content `sha256`. After you read
the code and the permissions, the second one installs and enables the plugin. Before you run them, replace the
example host (see the start of this README): the `sha256` covers the manifest. Set `BANCO_HTTP_TOKEN` in
`.env` or in the environment.
