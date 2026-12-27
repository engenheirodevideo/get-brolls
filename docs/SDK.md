---
type: documentation
status: current
created: 2026-09-23
updated: 2026-12-27
tags: [get-brolls, sdk, plugins]
---

# getbrolls extension SDK

> **Experimental:** `sdk_api` 1 may change in a minor version. Plugins declare
> `requires_getbrolls` with an upper limit at the next minor (`<2.7` in the 2.6 line;
> see [Manifest](#manifest)).

The examples in this document use the `getbrolls …` command (to run from a clone
without installing the package, see [Install as a package](GUIDE.md#install-as-a-package)).
A plugin that calls getbrolls in a subprocess uses `api.cli_argv()`, never a path
built by hand.

getbrolls accepts local extensions in Python: **plugins** installed in a personal
folder, with explicit opt-in, that contribute search sources (`providers`), routes
that bring the file (`routes`), commands of their own (`commands`) and license
presets. This document is the SDK reference. For the short path through creation,
security and tests, see
[`PLUGIN_DEV_QUICKSTART.md`](PLUGIN_DEV_QUICKSTART.md). For complete, working
examples, see
[`plugins/examples/pasta_local`](../plugins/examples/pasta_local/README.md)
(local archive, preview route and command) and
[`plugins/examples/banco_http`](../plugins/examples/banco_http/README.md)
(authenticated API, `fetch` route); for the exporter, see
[`plugins/examples/exporter_example`](../plugins/examples/exporter_example/README.md)
(a CSV cut list made from the export plan).

The CLI contract that a plugin command inherits (stdout, stderr, exit codes, error
codes, warnings) is in [CLI_CONTRACT.md](CLI_CONTRACT.md). The file formats that a
plugin reads or writes, with their versions and reserved names, are in
[SCHEMAS.md](SCHEMAS.md).

The principle: **the plugin brings the file; the core decides the rest.** Approval,
permit, hash, cut, ledger and delivery still belong only to the core.

## What a plugin is

A plugin is a folder with a manifest (`getbrolls-plugin.json`) and a Python entry
file that defines `register(api)`. It runs **as your own code**, with the same
permissions as whoever runs the CLI. It is not an isolated extension, and it is not
loaded from a remote repository. You write the plugin, review the manifest and decide
to enable it.

In this version of the SDK, a plugin can contribute six types of extension:

- **`providers`**: a new search source (`search`/`resolve`/`refresh`).
- **`routes`**: how a candidate's file arrives (`prepare(item, workdir)`), for sources that need a token, a signed URL or a local folder.
- **`commands`**: routines of your own, run with `getbrolls x <plugin> <command>` (for example: sync an archive, check a quota).
- **`presets`**: a license text preset, reused by `permit`.
- **`exporters`**: turns the reviewed script into an editing project, run by `getbrolls export --to <name>` (see [Exporters](#exporters)).
- **`resolvers`**: finds a sound or a piece of music that the project does not have, only inside `getbrolls export` (see [Resolvers](#resolvers)).

## Folder structure

```
~/.getbrolls/plugins/<id>/
├── getbrolls-plugin.json   # manifest
└── plugin.py                # entry file (any name, declared in "entry")
```

The folder name must be the same as the `id` in the manifest. Only folders directly
inside `$GB_HOME/plugins/` are considered (by default, `~/.getbrolls/plugins/`);
folders that start with `.` or `_` are ignored.

<a id="manifesto"></a>

## Manifest

Fields of `getbrolls-plugin.json` (the published format is
[`schemas/plugin_manifest.schema.json`](../schemas/plugin_manifest.schema.json); a manifest with the
`sdk_api` of this version is checked against it after the checks in the code, and `SDK_API` is equal
to the `sdk_api` of that schema). The file is JSON in UTF-8, with or without a BOM; the trust in the plugin
counts its bytes, so saving it again in another way asks for the trust again:

| Field | Type | Required | Description |
|---|---|---|---|
| `id` | string | yes | 2–32 characters `a-z0-9_`, starting with a letter. It cannot be a reserved id (`core`, `cliente`, `catalogo`, `direcao`, `template`, `projeto`, `estilo`, `recipe`, `receita`) or the id of an official plugin (`hyperframes`, `davinci`, `asr`, `analysis_vision`, `analysis_audio`, `analysis_ocr`, `analysis_game`): a manifest with one of them, or with the prefix `<official>_` (`hyperframes_media`), is refused in any plugins folder (an official plugin only loads from the getbrolls installation), and `plugins --action new` refuses it too. `davinci2` and `hyper_frames` do not start with `<official>_` and remain free. Same as the folder name. |
| `name` | string | yes | Display name, up to 80 characters. |
| `description` | string | no | Up to 500 characters. |
| `version` | string | yes | `X.Y.Z` of the plugin itself. |
| `sdk_api` | integer | yes | Version of the SDK contract that the plugin speaks; today `1`. If it differs from the one in the installed getbrolls, the plugin is refused. |
| `requires_getbrolls` | string | yes | Compatibility range, for example `">=2.6,<2.7"`. It needs an upper limit that closes the range by the next minor of the installed version (`manifest.LINE_CEILING`, `2.7` in the 2.6 line): `<2.7`, `<=2.6.9` and `==2.6.3` work; `<3`, `<=2.7` and a range with no upper limit accept a newer line and leave the plugin `incompatible`. |
| `entry` | string | yes | Name of the entry file at the root of the plugin folder: `[A-Za-z0-9_]{1,64}\.py` (no subfolder, hyphen or extra dot). |
| `contributes` | object | no (default `{}`) | Lists by contribution type; see below. A missing key counts as an empty list. |
| `permissions` | object | no (default `{}`) | `network` (hosts allowed for `get_json`/`download`), `env` (variables allowed for `env`), `paths` (folders allowed for `local_file`) and `project_write` (areas of the project where the plugin can write through the core API; today only `"analysis"`). Each missing key counts as an empty list. |
| `homepage` | string | no | Page of the plugin: an `https://` URL, with no user or password, up to 2048 characters. |
| `license` | string | no | License of the plugin's code, as an SPDX identifier or a short SPDX expression (`Apache-2.0`, `Apache-2.0 OR BSD-3-Clause`), up to 128 characters. The plugin's license is the author's choice, under the conditions of [PLUGIN_EXCEPTION.md](../PLUGIN_EXCEPTION.md). |
| `author` | string | no | Who maintains the plugin, up to 120 characters. |
| `keywords` | list | no | Up to 10 unique keywords, `a-z0-9` and hyphen (for example `["archive", "stock-video"]`). |
| `platforms` | list | no | Systems where the plugin runs: a non-empty subset of `darwin` (macOS), `linux` and `windows`, not `macos`. A missing key means all of them. On a system outside the list, the plugin becomes `incompatible` and `install` refuses it. |
| `requires` | object | no | What the plugin needs from outside itself; see [Dependencies (`requires`)](#dependencies-requires). |
| `metadata` | object | no | Free JSON object for third-party tools (catalog, hub). The core checks that it is an object and does not read the content. |

`contributes` accepts the keys `providers`, `presets`, `routes`, `commands`,
`exporters`, `resolvers`, `environments`, `analyzers`, `templates`, `styles`,
`recipes`, `rules`, `hooks`, `catalogs` and `eval_rubrics`, but **only `providers`,
`presets`, `routes`, `commands`, `exporters` and `resolvers` are supported for
third-party plugins in this version of the SDK**. `environments` (the bridge of an
environment, such as HyperFrames) is **reserved for official plugins in this version**:
a third-party manifest that declares it is refused with "contributes.environments is
reserved for official plugins in this version". Declaring any name in the other keys
gets the manifest refused with "is not supported yet in this version of the SDK". The
others are reserved names: `analyzers` (an analyzer that returns analysis data),
`templates` (stage templates), `styles` (editing styles), `recipes`, `rules`, `hooks`,
`catalogs` and `eval_rubrics`. Old names of these keys are not aliases: they are refused
with a message that gives the new name. They are `engines` (now `environments`),
`brief_templates` and `roteiro_templates` (now `templates`), `themes` (now `styles`) and
`capturers` (capture now belongs to the environment plugin, `environments`). `exporters`
(they export the reviewed script) and `resolvers` (they find sound and music; see
[Exporters](#exporters) and [Resolvers](#resolvers)) are contributions too: the plugin
registers them, `plugins --action check` checks them and `getbrolls export` uses them.
Names of providers, presets, routes, exporters and resolvers must be the same as the
plugin `id` or start with `<id>_`. Command names only follow the name rule
(`a-z0-9_`), because `getbrolls x <plugin> <command>` already gives them a namespace.
Everything that is declared must actually be registered in `register(api)`
(checked by `api.finish()`).

`permissions.paths` lists specific folders, absolute or starting with `~/`
(without `..`), for example `["~/Movies", "/Volumes/NAS/brolls", "D:\\Archive"]`. Only
files inside them pass through `api.local_file`. A root that is too broad is refused in
the manifest, because it would make the declaration meaningless: the system root (`/`,
`\`), the root of a drive (`C:\`, `C:/`, `C:`), `~` alone (`~`, `~/`) and the home
folder itself written in full. The whole `~` would cover `~/.ssh` and the
`plugin-data` of other plugins. The manifest is checked in the same way on any system
(an absolute POSIX or Windows path is valid on both); at the time of use, only the
roots that are absolute on the current system count (a `D:\Archive` is ignored on
macOS). At the time of use, the root is also checked against the real file: if it
resolves to the root of a disk, a mount point (`/Volumes/Backup`), the home folder or a
folder that contains it (a link, `/Volumes/Macintosh HD`, `/Users`, the home folder in
a different letter case), it is ignored and the log records `plugin_path_refused`. The
`enable`/`install` preview and `plugins --action check` list these roots in `warnings`.
On a disk that does not distinguish uppercase from lowercase, write the root in the
same letter case that the system shows.

The fields `schema` and `signed_fields` exist in the manifest format for future
versions of the SDK. In this version they must be missing or be the empty object `{}`:
any content, `[]`, `""` or `null` is refused with "is not supported yet in this version
of the SDK". The top-level field `engines` was retired: `{}` is still accepted (old
manifests), and any content is refused with "engines was replaced by requires
(requires.runtimes)". The version range of an engine goes in `requires.runtimes` (for
example `{"hyperframes": ">=0.8.73,<0.9"}`). The `engines` key inside `contributes` is
something else and is still reserved (see above).

**The top-level fields and the `permissions` keys are frozen in `sdk_api` 1.**
Any top-level field outside the table gets the manifest refused, and so does a
`permissions` key other than `network`, `env`, `paths` and `project_write`. A new field
can only come in two ways: inside `metadata` (which the core ignores) or with a new
`sdk_api` (2). This way a manifest that is valid today stays valid, and a plugin
written for a newer version is never half loaded in an older one.

The state of the plugins (`$GB_HOME/plugins.json`) stores `"schema": "getbrolls.plugins/1"`
([`schemas/plugins_state.schema.json`](../schemas/plugins_state.schema.json)). A file without the
field (the one from 2.5) counts as version 1, and a number higher than the supported one is refused
without touching the file.

### Plugin license

getbrolls and the plugins distributed in this repository use AGPL-3.0-only. The [additional permission under section 7 of the AGPL](../PLUGIN_EXCEPTION.md) allows you to distribute your plugin under the license you choose, provided that it interacts with getbrolls only through the documented public SDK interface and respects the copying limits of that permission.

In that plugin you may reuse the code generated by `plugins --action new`, the examples in `plugins/examples/` and the code samples in this document and in the [quickstart](PLUGIN_DEV_QUICKSTART.md). For uses outside that permission, such as copying other getbrolls modules, the rights and obligations depend on the applicable law and licenses.

### Dependencies (`requires`)

`requires` says what the plugin needs and getbrolls does not provide. An unknown key
gets the manifest refused; every key is optional:

```json
"requires": {
  "python":   ["psycopg[binary]>=3.1"],
  "binaries": ["node"],
  "runtimes": {"node": ">=18", "python": ">=3.11"},
  "services": ["postgres"]
}
```

- **`python`** (up to 20): Python distribution requirements. Use the name published on
  PyPI (which may differ from the `import` name), with optional extras and version
  clauses in the same grammar as `requires_getbrolls` (`>=`, `<=`, `==`, `>`,
  `<`). No URL, path or environment marker.
- **`binaries`** (up to 20): executable names looked up in `PATH`, never a
  path (`node`, not `/usr/bin/node`).
- **`runtimes`** (up to 20): `{name: version range}`. `python` is checked against
  the interpreter that runs getbrolls; the others stay as declared.
- **`services`** (up to 10): names of external services, for information only (`postgres`).

A missing requirement never prevents the plugin from loading: getbrolls does not install
anything and does not run the plugin's binaries to check. `plugins --action check` returns
the `requires` block with what was checked (`python[].installed`, `binaries[].found`,
`runtimes[].ok`, which is `null` when it is not verified) and, in `hint`, the command
to install the missing Python packages: when getbrolls is installed as a package,
`uv tool install getbrolls --with "<requirement>"`
(or `pipx inject getbrolls "<requirement>"`); in a checkout, `<python> -m pip install "<requirement>"` with the same
interpreter that runs getbrolls. `doctor` shows the same block in each entry
of `plugins[]` and, when something is missing, a `plugins_requires` line in `summary`;
`ready` does not change. The check uses the distribution name, which may differ from the
`import` name (`psycopg[binary]` installs the module `psycopg`; `Pillow` installs `PIL`).
Reserved ids: besides `core`, the ids `cliente`, `catalogo`, `direcao`,
`template`, `projeto`, `estilo`, `recipe` and `receita` belong to getbrolls, and
`hyperframes`, `davinci`, `asr`, `analysis_vision`, `analysis_audio`,
`analysis_ocr` and `analysis_game` belong to the official plugins. A manifest with a getbrolls id is
refused, and for that reason `install`, `enable` and `new` refuse it too: a plugin called
`direcao` would own the directive `[direcao:x]` in the script. `new` also refuses the id
of an official plugin and the prefix `<official>_`: a manifest with one of them is refused in any plugins folder,
and no marketplace index (not even in `renames`) can list them, because an official plugin only comes from the
getbrolls installation. A manifest with a repeated key is refused too.

## Provider contract

A provider is an object with two attributes and three methods:

```python
class Provider(Protocol):
    name: str
    capabilities: ProviderCapabilities

    def search(self, query: str, limit: int, media: str) -> list[dict]: ...
    def resolve(self, url: str) -> dict | None: ...
    def refresh(self, item: dict) -> dict: ...
```

`name` follows the same rule as `id` (2–32 characters `a-z0-9_`) and must
match the plugin `id`, or start with `<id>_`.

The core reads `capabilities` **once**, at registration. It checks the type of each field
(`bool` in `search`/`resolve_url`/`download`; a string in `match_kind`/`transport`/
`seek`; a tuple, or a list, of strings in `media_kinds`/`url_hosts`; `None` or a string
in `env_key`/`route`) and keeps a copy. After that it never reads the plugin's object
again: a `property` that changes value, raises or returns `bytes`/`NaN` instead
of a string makes the plugin fail at load time (`failed`, with the field in the
reason), not the core commands.

`ProviderCapabilities`, field by field:

| Field | Default | Meaning |
|---|---|---|
| `search` | `False` | The source implements `search()`. |
| `resolve_url` | `False` | The source implements `resolve()` for its own URLs. |
| `media_kinds` | `("video",)` | Media types that the source returns: `video`, `image`, or both. |
| `match_kind` | `"literal"` | How the core labels the match: `literal` (a named entity) or `illustrative` (a generic idea). |
| `env_key` | `None` | Name of the variable whose presence means "source configured" in `providers`, `doctor` and the BRIEF (for information; the real read goes through `api.env`). It counts the process environment and, from `.env`, only the value in this plugin's namespace: declaring another plugin's variable never shows the source as configured. |
| `transport` | `"https"` | Label of the transport used, for display (`https`, `local`, etc.). |
| `url_hosts` | `()` | Hosts that only this source can claim in `resolve`; a collision with another source (built-in or plugin) is refused at registration. |
| `seek` | `"unsupported"` | Label for the type of time seek that the source offers. |
| `download` | `True` | Whether the core can download the file through `https`/`yt-dlp` (`False` for metadata-only sources). With `route`, the route is what counts. |
| `route` | `None` | Name of the route **of the same plugin** that delivers the file of this source's candidates; checked in `api.finish()`. With it, the core writes `acquisition = {"status": "available", "method": "plugin:<route>", "evidence": []}`. |

`search(query, limit, media)` returns a list (or generator) of candidates
built with `api.candidate(...)`. `resolve(url)` returns a candidate for
a URL that the source recognizes, or `None`. `refresh(item)` receives the current
candidate and returns a version with a renewed `media_url` (useful for links that
expire).

## Routes

A route says how a candidate's file reaches the computer:

```python
class Route(Protocol):
    name: str
    stage: str  # "preview" or "fetch"

    def prepare(self, item: dict, workdir: Path) -> RouteResult: ...


@dataclass(frozen=True)
class RouteResult:
    path: Path
    license: str | None = None
```

- `stage="preview"`: the route can bring working media for `inspect`,
  `preview` and `preview --scan` (for example, a copy of a file from the local archive).
- `stage="fetch"`: bringing the file consumes a license or quota, so the core only
  calls the route in `fetch`, after the human approval and `permit`. In
  `inspect`/`preview`/scan it is refused with a message that says to use
  `preview --candidate ID --start ... --end ... --reference-only`; for a photo,
  `preview --candidate ID --reference-only`, without `--start/--end`. That
  reference is the source's thumbnail (`preview.poster_url`): fill in
  `poster_url` or `embed_url` in the candidate. A plugin candidate with no local
  preview, no `poster_url` and no `embed_url` has nothing that the person could have
  seen: `preview --reference-only` warns "No reference image" and
  `approve` refuses it.
- `item` is a **copy** of the candidate: changing it does not change anything in the project.
- `workdir` is created by the core in `.getbrolls-sources/plugin-<id>-<uuid>/` and
  deleted at the end, with or without an error. Use `api.download` or `api.local_file`
  to write into it.

What the route returns goes through the core's checks before any use:
a real file (a symbolic link is refused) inside `workdir`, not empty, up to the
512 MB limit and readable by `ffprobe` as video or image. After that the
flow is the usual one: sha256, private cache, preview, cut and ledger.

`RouteResult.license` (up to 500 characters) becomes extra evidence in
`rights.evidence`, as `"License recorded by the plugin <id>: <text>"`, when the
route runs in `fetch`, **after** the human permit; it never replaces the permit.
The text goes in on a single line, without control or direction (bidi) characters,
with up to 300 characters and with `;`/`|` replaced by `,`/`/`. This way it never
becomes another evidence item or a "User declaration" in ORIGEM.md or
credits.md. The text of a plugin preset goes through the same cleanup and is
written as `"Conditions reported by the plugin <id>: <text>"`.
A `stage="preview"` route that already left the working media ready does not run
again in `fetch`, so its license is not recorded.

A `stage="fetch"` route consumes a license or quota **only once**:

- The file that it brought goes to the project's private cache
  (`.getbrolls-sources/`, indexed by candidate + sha256, separate from the working
  media of `inspect`/`preview`), together with the license. The index keeps only the
  file name, always looked up in the cache of the current project: a project that was
  moved still finds the file, and a copy never reads the cache of the original
  project (an old entry with an absolute path counts by its file name).
- Before it cuts, `fetch` already writes to the ledger the license evidence and the
  marker `acquisition.route_consumed_at`. If the cut fails (for example, the
  approved range goes past the real duration that the source delivered; `fetch` reports
  the duration), the next `fetch` reuses the file from the cache: the route is
  not called again and the license appears only once.
- Before it calls the route, `fetch` writes to the ledger the marker
  `acquisition.route_started_at` (in `events.jsonl`, `fetch-route-start`). The
  mark is internal control: it does not count as a write of the state, so an error
  in that `fetch` comes out with `state_committed: false`. Only an error raised by the
  plugin itself before `prepare` returns undoes the mark
  (`fetch-route-undo`): the route said that it failed, and the next `fetch` calls it
  as usual. After `prepare` returns, the license or quota may already be
  spent and the mark stays: if the command is interrupted before the file enters
  the cache, or if the core refuses what the route returned (a file that is not a video
  or an image, an invalid license), the next `fetch` refuses without calling the route
  and says that it started and the file did not reach the cache. Only with the person's
  OK does `fetch --candidate <ID> --reacquire` run the route again; the date of the
  mark then counts as `route_consumed_at` (the first acquisition counts as consumed) and
  the new one goes into `acquisition.route_reacquired_at`.
- With `route_consumed_at` written and the file missing from the cache (the
  `.getbrolls-sources/` folder was deleted, or the project moved to another computer with
  only `brolls/`), `fetch` **refuses** without calling the route and says on which date the
  license was consumed. Restore `.getbrolls-sources/`. Or, only with the person's OK
  (because it is a new purchase or quota use), run
  `fetch --candidate <ID> --reacquire`: the route runs again, the new license goes into
  the evidence and the date goes to `acquisition.route_reacquired_at`. With the cache
  present, `--reacquire` does not change anything (the file is reused).
- The search writes `preview.route_stage = "fetch"` in the candidates of this source.
  `status`/guidance read it (without running the plugin) and never suggest `inspect` or a
  preview with media for them: they suggest `preview --reference-only`, then
  approve, permit and fetch.
- For an image delivered by the route, the extension comes from the **content** of the file
  (`media.image_suffix`), as with photos from Commons and NASA: `.jpg`, `.png`,
  `.webp`, `.gif`, `.tif` or `.bmp` (`SNIFFED_IMAGE_SUFFIXES`), and that is the one that
  goes into the name in `clips/`. The name that the plugin gave the file is ignored: a PNG
  saved as `photo.jpg` comes out as `.png`. Content in none of these formats
  is refused after the license and `route_consumed_at` are written, so the
  retry does not run the route again.

## PluginApi

`register(api)` receives the only way into the registry:

- `api.provider(provider)`: registers a `Provider`; its `name` must be in `contributes.providers`.
- `api.preset(name, url, text)`: registers a license preset; `text` must end with `"check the source page: {url}"`.
- `api.candidate(provider, source_id, title, source_url=None)`: builds an empty candidate, in the format that the core expects; use this instead of building the dictionary by hand.
- `api.env(key)`: reads an environment variable; `key` must be in `permissions.env` of the manifest, otherwise it raises an error.
  The variable can come from the environment or from the skill's `.env` (or `--env-file`). For an installed plugin, `.env` accepts only the `permissions.env` variables in **its own namespace**: the id in uppercase followed by `_` (`BANCO_HTTP_TOKEN` for `banco_http`, `PASTA_LOCAL_DIR` for `pasta_local`, `<ID>_TOKEN` in the scaffold). A variable of the core (`GB_*`) or of another plugin is refused, with a message that says why. The value of a plugin variable that comes from `.env` **never goes to the process environment**: it stays in a core map that only the `api.env` of the owning plugin reads. Subprocesses (ffmpeg, yt-dlp, git, playwright), OpenSSL and Python's `ssl` do not see it, and another plugin that asks for the same name receives `None`. The precedence is the same as for the core variables: if the variable has a value in the real process environment, `api.env` returns that value (the real environment is the person's choice and is not touched); if not, it returns the one from `.env`. A name that system tools read (`GIT_*`, `XDG_*`, `OPENSSL_*`, `SSL_*`, `LD_*`, `DYLD_*`, `NODE_*`, `PLAYWRIGHT_*`, `DENO_*`, `FONTCONFIG_*`, proxies...) is not refused, because it does not reach the environment, but it produces a warning when `.env` is read and in the preview. The `enable`/`install`/`check` preview includes `warnings` when `permissions.env` asks for a variable of the core, of a system tool, of another plugin or outside its own namespace, and when another installed plugin asks for a variable in this plugin's namespace (for example, `banco` asking for `BANCO_HTTP_TOKEN` with `banco_http` installed). For a line left in `.env` by a plugin that was removed, the message says to delete the line or reinstall the plugin.
- `api.get_json(url, params=None, headers=None, cache_ttl=0, keep_signed=False)`: makes an HTTP GET request with the same validated transport as the core (IP resolution, HTTPS, no redirect); the host of `url` must be in `permissions.network`. A plugin's response **never goes to the cache** on disk (`cache_ttl` is accepted and ignored) and goes through a stricter cleanup than the one for the built-ins: a signed URL becomes `None` (even with an uppercase scheme, `HTTPS://`) and a signed URL in the middle of a text becomes `[URL omitted]`. With `keep_signed=True`, the signed URL **stays** in the response. This is the case of an API that returns a pre-signed `download_url` for the licensed file (Envato style): read the `download_url` and pass it to `api.download` inside the route. The body of an HTTP error never appears in the message.

  A JSON key with the name of a credential is removed. The name is normalized before the comparison (lowercase, without `-`/`_`/space, so the spelling in `access_token`, `accessToken` or `X-Api-Key` makes no difference). It matches when it is equal to, or **ends** with, one of these strong markers: `access_token`, `refresh_token`, `id_token`, `auth_token`, `session_token`, `security_token`, `bearer_token`, `api_key`, `api_token`, `api_secret`, `client_secret`, `secret_key`, `secret_access_key`, `private_key`, `signing_key`, `encryption_key`, `password`, `passwd`, `credentials`, `jwt`, `secret`. Two more, `pwd` and `hmac`, match only as the whole name (they are too short to work as a suffix). Then there are `key`, `token`, `authorization`, `signature` and `sig` (these five are already removed for everyone, plugin or not, and they match only as the exact name, ignoring case). This covers real compound keys (`aws_secret_access_key`, `x-api-key`, `x-amz-security-token`) without depending on exact snake_case. **A pagination or id key survives**: `next_page_token`, `nextPageToken`, `page_token`, `continuation_token`, `sort_key`, `cursor_key`, `cursor`... none of them ends with the markers above. This is on purpose: a broader version of this check (the same regex used for URL parameter names) dropped any key just because it ended in `key`/`token`/`policy` alone, and that removed the pagination of real APIs. If your plugin uses a credential name outside this list, the API response is not rewritten before the scrub: the key comes out as it arrived. Another option is to handle the signed URL with `keep_signed`.
- `api.route(route)`: registers a `Route`; its `name` must be in `contributes.routes`.
- `api.command(name, handler, help)`: registers a command; `name` must be in `contributes.commands`, and `help` is a required sentence of 1 to 200 characters that says what the command does.
- `api.exporter(name, export, description)`: registers an exporter; `name` must be in `contributes.exporters`, `export(plan, options)` returns an `ExportResult(files, media=[], notes=[])` and `description` has 1 to 200 characters. See [Exporters](#exporters).
- `api.environment(name, package, readback, description)`: **reserved for official plugins in this version**. It registers the bridge of an environment. `package(handoff)` and `readback(view)` are pure functions (they never touch disk, network or process); the core checks what they return and writes everything.
- `api.resolver(name, resolve, kinds)`: registers a resolver; `name` must be in `contributes.resolvers`, `resolve(kind, name)` returns a `ResolverHit(path, license=None)` or `None`, and `kinds` is a non-empty list, without repetition, with `"sfx"` and/or `"musica"` (`RESOLVER_KINDS`). The folders where it can find a file are the ones in `permissions.paths`, checked as in `api.local_file`. See [Resolvers](#resolvers).
- `api.download(url, name, headers=None)`: only inside `Route.prepare`. It downloads `url` (https, host in `permissions.network`, public IP, no redirect, 512 MB limit) to `workdir/name` and returns the path. It accepts a signed URL (for example, an S3 link that the plugin itself signed) and headers such as `Authorization`; neither of them goes to a log or an error message. `name` is only a file name (`[A-Za-z0-9._-]`, without `/` or `..`).
- `api.local_file(path)`: only inside `Route.prepare`. It copies a file that
  is inside `permissions.paths` to `workdir`. It is always a copy, never a
  hardlink: the person's original does not change. On macOS and Linux, the
  `permissions.paths` folder is opened by going down from `/` one name at a time, without
  following links, along the path stored in the pin at `enable`/`install`/`update` (the
  preview shows that path), and from there to the file the descent continues in the same
  way, one folder at a time. Replacing the `permissions.paths` folder itself, a folder
  above it or a folder along the path with a link, before the call or while the file is
  being opened, no longer delivers a file from outside it. A `permissions.paths` folder
  that today does not match the one stored in the enable pin (it points somewhere else, or
  the pin did not store it) is ignored, with a warning. With a pin from an earlier version,
  without that field, the path resolved at load time counts, with a warning to enable the
  plugin again. The file itself opens with `O_NOFOLLOW` (a link swapped in there is not
  followed) and `O_NONBLOCK` (a FIFO does not hang), is checked through the descriptor
  itself (regular file, up to 512 MB) and is copied from it with the limit counted on the
  bytes read. The destination is created exclusively, without following a planted link. A
  hardlink is accepted (NAS snapshot, `rsync --link-dest`) and is recorded in the log
  (`plugin_path_hardlink`, only with the plugin id). The refusal names the file that
  the plugin asked for, never the resolved target. On Windows, where `O_NOFOLLOW` and
  `dir_fd` do not exist, the old check applies: resolution + root check before
  opening and again after. It still leaves a window for someone who swaps folders
  along the path while the file is being opened, and a folder junction
  (`mklink /J`) does not require an administrator or developer mode. For now, the descent
  without following links is only for macOS and Linux.
- `api.data_dir`: `$GB_HOME/plugin-data/<id>/` (0700), created on the first read: the plugin's state and cache. It is outside the plugin folder, so writing there does not change the hash pin.
- `api.cli_argv()`: argv (a list) to run this same installation in a subprocess: `[*api.cli_argv(), "status", "--project", p]`. Never build the path of `gb.py` by hand: it does not exist in the installed package.
- `api.config()`: reads `data_dir/settings.json` as a dictionary (`{}` without a file); JSON that is invalid or is not an object becomes an error with the relative path.
- `api.finish()`: called automatically by the loader after `register()`. It checks that everything declared in `contributes` was actually registered and that each `capabilities.route` points to a route registered by the plugin itself.

## Guardrails

Everything a provider returns goes through the core before it becomes a real
candidate. The core rewrites, and never reads from the plugin, the fields that
stand for a human decision or internal state: `segment`, `approval`, `output`,
`state` and `errors` always go back to their initial value (pending/empty), no
matter what the plugin put there.

Inside the fields that the plugin may fill in, only an allowlist of subfields
survives:

- `creator`: `name`, `url`, `handle`.
- `match`: `kind`, `reason`.
- `media`: `duration_s`, `width`, `height`, `fps`, `kind`.
- `preview`: only `poster_url`, `embed_url` and `seek_mode`. `poster_path` and `contact_sheet_path` are always `None` in the plugin's output; only the core writes a local path.
- `rights`: `license_name`, `license_url`, `evidence`, `attribution`. `status` always goes back to `"unknown"`; the decision on rights is human.
- `acquisition`: `status` and `method`, restricted to known values (`available`/`unavailable`, `https`/`yt-dlp`/`None`); `evidence`. A `method` `plugin:*` written by the plugin itself is refused. With `capabilities.route`, the core is the one that writes it: `{"status": "available", "method": "plugin:<route>", "evidence": []}`, no matter what the candidate brought. With no route and with `capabilities.download=False` (a metadata-only source), the core forces `{"status": "unavailable", "method": None, "evidence": []}`: the core will never download from that source, so that promise cannot reach the candidate.

Any top-level field or subfield outside these lists is dropped in silence
(from the point of view of what the CLI returns) and recorded in the structured
log as `plugin_candidate_sanitized`, with the names of the removed fields.
`media_url`, `source_url`, `preview.poster_url`/`embed_url`, `creator.url` and
`rights.license_url` always go through the core's `public_url()` in strict
mode: only public HTTPS, and a URL with a credential parameter in the query
(`key`, `token`, `signature`, `password`, `hmac`, `jwt`, `client_secret`,
`*_token`, Akamai `__token__`/`hdnts`/`hdnea`, CloudFront
`Policy`/`Key-Pair-Id`, `X-Amz-*`, `X-Goog-*`) becomes `None`. Built-in sources
keep their usual filter (only the exact names and the S3/GCS signatures). The
`source_id` of `api.candidate` must have 1 to 128 characters from `A-Z`, `a-z`,
`0-9`, `.`, `_`, `:` and `-`: it becomes part of the candidate id, which shows
up in suggested commands. Any other character refuses the candidate (event
`plugin_candidate_refused` in the log).

The provenance record that the person reads to decide (`ORIGEM.md`,
`credits.md`, Storyboard) does not accept plugin text as a decision:

- `rights.evidence` that comes from the plugin is **discarded**. Evidence only
  enters through the human `permit` and, after it, through the license that the
  core records from the `fetch` route.
- `title`, `creator.name`/`handle`, `rights.license_name`/`attribution` and
  `match.reason` become a single line, with no control character, of up to 300
  characters: a title with a line break cannot forge a "Rights:"/"Approved by:"
  line in `ORIGEM.md`. `ORIGEM.md`/`credits.md` themselves also write each value
  on a single line (normal text comes out identical), without the characters that nobody
  sees or that turn the direction of a text around (U+200C and U+200D stay). The Storyboard
  and the contact sheet leave them out too.
- For a plugin candidate, `ORIGEM.md`, `credits.md` and the table in
  `entrega/README.md` escape with a backslash the characters that open markup
  inside a line (`` \ ` * _ [ ] ( ) < > ! | % ~ = # $ { } ``) in the title,
  creator, license, license URL, source URL and in the license/preset text
  recorded by the plugin, and they break only the autolink trigger
  (`https\://`, `www\.`): an `<img>`, a `[link](url)`, a `**bold**`, an Obsidian
  `%%comment%%`/`==highlight==`, a `~~strikethrough~~`, a `#tag`, a `$math$` or
  a loose address comes out as text. Periods, commas, hyphens and colons stay
  as they are, so an ordinary title comes out identical. In the text of a
  built-in source, only what opens an image, a link or a tag is escaped
  (`` \ [ ] < ``); in an address it is percent-encoded, so that the link still
  works.

An exception raised inside `search`, `resolve`, `refresh` or `Route.prepare` never takes down
the CLI: it becomes a `ProviderError` with the message `Plugin <id>: ...`, and the search
goes on with the other sources. `refresh` can only change `media_url`: any
other difference between the current candidate and what the plugin returned is ignored.

## Error messages: `PluginError`

To tell the person what to do (set a token, run the search again), raise
`PluginError`. It is the **only** plugin exception whose text reaches the person
who is using the tool:

```python
from getbrolls.sdk import PluginError

token = api.env("MY_SOURCE_TOKEN")
if not token:
    raise PluginError("Set MY_SOURCE_TOKEN to your account token.")
```

- The core shows `Plugin <id>: <message>` in `search`, `resolve`, `refresh`,
  routes, commands (`getbrolls x`) and in the reason for a `register()` that failed.
- The message is sanitized first. It becomes a single line with no control
  character and goes through `redact()` (URLs, headers and known API keys are
  removed). The value of each variable declared in `permissions.env`, and every
  text of 8 characters or more from the `settings.json` read by `api.config()`,
  becomes `[REDACTED]`. The text is cut at 300 characters.
- Only the class itself counts, with a single text argument: a subclass of
  `PluginError` (or `PluginError(123)`) shows up only by its type.
- Any other exception (`ValueError`, `KeyError`, `requests`-like, a custom
  `BaseException`, `SystemExit`) shows up **only by its type**, for example:
  `Plugin <id>: failure in <source> (ValueError).` Its text never reaches the
  message, the traceback in `diagnostics.jsonl` or the log: this is what keeps a
  token pasted into an exception by mistake from leaking.
- Refusals from the core itself (a host outside `permissions.network`, a file
  outside `permissions.paths`, a name not declared in `contributes`) also show up
  in full, with the same sanitizing.
- `plugins --action check` is the exception to this rule: since it runs the
  folder that you pointed to yourself, it also shows the text of a built-in
  Python exception (for example `RuntimeError('boom')`), to make debugging easier.

Structured log events related to plugins. The load and execution events go to
the log of the command that loads the plugin (the project's
`brolls/getbrolls.log`, or the installation's log for a command that changes the
installation):
`plugin_loaded` (plugin, version, providers, presets and the number of routes and
commands registered), `plugin_skipped`, `plugin_failed`,
`plugin_request_refused`, `plugin_path_refused`, `plugin_path_hardlink`,
`plugin_call_failed`, `plugin_candidate_sanitized`, `plugin_candidate_refused`,
`plugin_resolved`, `plugin_route` (plugin, route, stage, bytes, ms),
`plugin_command` (plugin, command, number of arguments, ms),
`plugin_export`, `plugin_export_refused`, `plugin_bridge` (plugin, bridge,
`package` or `readback`) and `plugin_bridge_refused`.

The installation events come from the `plugins --action …` calls that change the
installation and go to `$GB_HOME/logs/getbrolls.log` (an action that only reads,
such as `list` and `search`, writes no file at all): `plugin_preview`,
`plugin_confirmed`, `plugin_confirm_refused`, `plugin_content_refused` (link,
bytecode, Git LFS pointer, size), `plugin_refused`, `plugin_installed`,
`plugin_updated`, `plugin_swap_failed`, `plugin_enabled`, `plugin_disabled`,
`plugin_remove_preview`, `plugin_remove_refused` and `plugin_removed`; from
marketplaces, `marketplace_added`, `marketplace_updated`, `marketplace_removed`,
`marketplace_cache_leftover` (the cached index that the removal did not delete),
`marketplace_refused`, `marketplace_update_failed`, `marketplace_update_all`,
`marketplace_index`, `marketplace_index_refused`, `marketplace_plugin_current` and
`marketplace_plugin_refused`; from the git source, `git_fetch_start`/`git_fetch_end`
(host and duration), `git_pin_verified`, `git_tip_warning`, `git_source_refused` and
one `subprocess` line per git call. A lock that is already held becomes `lock_busy`.

Every refusal carries a stable `reason` and the `error_code` that the CLI returns
for the same error. No event carries a token, a header, a URL (only the host), an
absolute media path or the value of an argument.

## Commands

```python
def recent(args: dict, ctx: CommandContext) -> dict: ...


api.command("recent", recent, "List the most recent videos in the folder")
```

- `getbrolls x --list` lists the commands of the enabled plugins, each one with
  its `help` and, in `run`, the whole command that starts it. The sentence comes from `register()`, so the enabled plugins are
  loaded, but no command runs. A plugin that does not load keeps its commands in
  the list, with `help` null. To list the names without running any code, use
  `capabilities --json`.
- `getbrolls capabilities --json` describes, in JSON, the getbrolls commands, the enabled `plugin_commands`, the `plugins_problems` (a plugin that is invalid, failed or suspended, with the reason), the pinned `marketplaces` (name, commit, plugins, `allowed`, `problem`; if they cannot be read, the reason goes in `marketplaces_error`) and the `environments` that ship with getbrolls (the official bridge, with its pin and state). It reads only the manifest and the cache of the indexes: plugins and agents find out what exists without reading `--help`.
- `getbrolls x <plugin> <command> [--project P] [--arg NAME=VALUE]...` loads the
  plugins, calls `handler(args, ctx)` and prints `{"plugin", "command",
  "result"}`. `args` is a dictionary of text; a repeated key is an error.
- `ctx.plugin_id`, `ctx.project` (or `None`), `ctx.candidates()` (copies of the
  project's candidates) and `ctx.brief()` (a copy of the JSON in BRIEF.md, or
  `None`). With a getbrolls `ROTEIRO.md` (`type: roteiro`), a beat retired by the
  script (`"retired": true`) leaves `beats`: the plugin sees the same beats as
  `status`. `ctx.retired_beat_ids()` returns exactly the ids that left, in the
  order of BRIEF.md; a beat marked `retired` whose id does not follow the format
  stays in `beats`.
  A command **only reads** the project: there is no way to write to the ledger,
  and `x` neither takes the exclusive lock nor creates `brolls/`. The only write
  possible is in `analysis/`, through `ctx.analysis` (see
  [Write to analysis/](#write-to-analysis)).
- The return value must be a JSON object (dict). An exception in the handler
  becomes the error `Plugin <id>: the command <name> failed (<type>)`, exit 1;
  with `PluginError`, the message is `Plugin <id>: <text>` (see
  [Error messages](#error-messages-pluginerror)).

### Write to analysis/

A plugin command can read and write the project's media analysis files
(`analysis/`, formats in `schemas/`: `transcript`, `scenes`, `silence`,
`speakers`, `visual` and `markers`; the map, `media_id` and time are in
[SCHEMAS.md](SCHEMAS.md#media-analysis-analysis)) through `ctx.analysis`:

```python
def transcribe(args: dict, ctx: CommandContext) -> dict:
    media_id = ctx.analysis.media_id("aroll/c01.mp4")
    ctx.analysis.write(media_id, "transcript", document, model="large-v3", version="0.3.0")
    return {"media_id": media_id}
```

- `ctx.analysis.media_id(rel)` returns the `media_id` (16 hex digits of the sha256
  of the bytes) of the media `rel`, relative to the project. With write
  permission, it registers the media when needed, like
  `analysis --action register`; without it, it only finds media that is already
  registered.
- `ctx.analysis.read(media_id, name)` returns a validated copy of the component,
  or `None`. Reading is always allowed.
- `ctx.analysis.write(media_id, name, doc, model=None, version=None)` writes the
  component. The media must be in the index (`analysis/index.json`), and `name`
  is never `media`: `media.json` belongs to the core. The core forces `schema`,
  `media_id`, `created`, `time_unit` and `producer` (`tool` is always the plugin
  id, even if the document says something else), validates against the schema and
  the rules between fields (`reason` in a failure state, `word_count`, times) and
  refuses an absolute path, a key that looks like a secret, NaN and a file above
  16 MiB, with the code of the problem in the message.
- `ctx.analysis.write_markers(markers, model=None, version=None)` replaces this
  plugin's markers in `analysis/markers.json`; the ones from other producers stay.

Writing requires `"project_write": ["analysis"]` in `permissions`, approved at
enable: what counts is the permission stored in the pin (`plugins.json`), not the
one in the manifest on disk. Without it, or without `--project`, `write` and
`write_markers` raise `ApiError` (`Plugin <id>: …`, exit 1). The write never
follows a link, replaces the file in one step and uses only the
`analysis/.lock` lock; `x` still does not take the project lock.

`project_write` is an auditable declaration, not a sandbox: the plugin runs in the
same process as getbrolls, and the permission says what it intends to write
through the core API, checked at enable and in the update diff. It does not stop a
malicious plugin from writing on its own; what protects you is the opt-in by id
and the pin of the content.

## Exporters

> **Experimental.** The plan format and the rules below may change in a minor
> version. Exporters are run by `getbrolls export --to <name> --project <project>`,
> on a reviewed and synced script (the steps and the gates are in
> [`references/roteiro.md`](../references/roteiro.md#export-from-the-script-to-the-editing-project)).

### Your exporter in 30 minutes

The minimum that passes the contract: a manifest that declares the exporter and a
pure function that returns an `index.html`, without asking for any media.
`plugins --action new --id my_exporter --kind exporter --path <folder>` generates
the same thing, with a doctype and a charset line in the HTML, a test and a README. The exporter
function takes two arguments, `plan` (the export plan, detailed
below) and `options` (today always `{"args": {}}`; reserved for future
options: the exporter in the examples below only declares it and does not use it).

`getbrolls-plugin.json`:

```json
{
  "id": "my_exporter",
  "name": "My exporter",
  "description": "Minimal exporter example: writes an HTML index with the title of each scene.",
  "version": "0.1.0",
  "sdk_api": 1,
  "requires_getbrolls": ">=2.6,<2.7",
  "entry": "plugin.py",
  "contributes": {"exporters": ["my_exporter"]},
  "permissions": {"network": [], "env": [], "paths": []}
}
```

`plugin.py`:

```python
"""Minimal exporter: an index with the title of each scene, with no media at all."""

from html import escape

from getbrolls.sdk import ExportResult, PluginError


def export_plan(plan, options):  # noqa: ARG001 - options stays reserved for the contract
    if plan["export_version"] != 2:
        raise PluginError(f"export_version {plan['export_version']} is not supported by this exporter.")
    lines = [f"<li>{escape(scene['title'])}</li>" for scene in plan["scenes"]]
    index = "<h1>" + escape(plan["meta"]["tema"]) + "</h1><ul>" + "".join(lines) + "</ul>"
    return ExportResult(files={"index.html": index})


def register(api):
    api.exporter("my_exporter", export_plan, "HTML index with the title of each scene")
```

Check the contract without installing anything, by running it against the local folder:

```
getbrolls plugins --action check --path /path/to/my_exporter
```

`"ok": true` means that the manifest is valid and that `export_plan()` really ran
against the sample plan
[`examples/plans/reels.plan.json`](../examples/plans/reels.plan.json) without
breaking any rule of `ExportResult` (see the table below). Only after that,
install it for real (`plugins --action install --source /path --yes --expect
<sha256>`) and run `getbrolls export --to my_exporter --project <project>` against a
reviewed and synced script.

With media (inside `def register(api):`, as in the previous example):

```python
from html import escape

from getbrolls.sdk import ExportResult, MediaRequest, PluginError


def export_plan(plan: dict, options: dict) -> ExportResult:
    if plan["export_version"] != 2:
        raise PluginError(
            f"export_version {plan['export_version']} is not supported by this exporter: update the plugin."
        )
    parts = ["<h1>" + escape(plan["meta"]["tema"]) + "</h1>"]
    parts += ["<h2>" + escape(scene["title"]) + "</h2>" for scene in plan["scenes"]]
    media = [
        MediaRequest(media_id, f"assets/media-{n}{row['ext']}")
        for n, (media_id, row) in enumerate(sorted(plan["media"].items()), start=1)
        if row["available"]
    ]
    return ExportResult(
        files={"index.html": "\n".join(parts)},
        media=media,
        notes=["Open index.html in the browser."],
    )


def register(api):
    api.exporter("my_exporter", export_plan, "Export the plan as an HTML page, with media")
```

- **The plan.** A JSON dict described in
  [`schemas/export_plan.schema.json`](../schemas/export_plan.schema.json):
  `export_version`, `exporter`, `out_dir` (`exports/<name>/NNN`, the folder that the
  core will create; in a delivery package, `handoffs/<bridge>/NNN`), `generated_at`, `getbrolls_version`, `plan_version`, `meta`
  (`aspecto`, `legenda`, `duracao_alvo_s`, `genero`, `tema`, `projeto_id`,
  `cliente`, `estilo`, `fps`, `canvas`), `total_s`, `timing`, `scenes`, `media`
  and `warnings`. There is no title at the top level: the name of the
  video is `plan["meta"]["tema"]`. Each scene has `id`, `title`, global time
  (`start_s`, `duration_s`), `layout` with the slots (`slots`), `voice_media_ids`,
  `words_timed` (word-by-word captions, or `None`), `layers`, `extensions` and
  `speech_clean`. `media` maps each logical id (`clip:…`, `aroll:…`,
  `asset:…`, `plugin:…`) to `kind`, `ext`, `available`, `credit` and the rest of the
  row; media with `available: false` has no file to place. An exporter
  must treat a `problem` that it does not know as unavailable: a new value may
  appear without changing `export_version`, and the current values are listed in the
  schema.
- **Fields that only give a name.** `meta.projeto_id` is the project id (the same
  `project_id` as in `brolls/manifest.json`; the export only reads the id and sends
  `null` when the project does not have one yet). `meta.cliente` and `meta.estilo`
  come from the script's frontmatter (slug or `null`). `meta.fps` (`{num, den}`, 30 is
  `{num: 30, den: 1}`) and `meta.canvas` (`{width, height}` in pixels) are `null`
  in this version: with `null`, the exporter uses its own default; with a value, it
  uses the value. Each layer has `ref` (catalog item id, always `null` for
  now), each scene has `direction` (direction intents, always `[]`) and the
  `origin` of media is `"client"` when the file comes from the folder of the client.
- **Saved plan.** Every `exports/<name>/NNN/` folder receives
  `getbrolls-plan.json`, the exact plan handed to the exporter. The name is
  reserved: a `files` that contains it (or `.getbrolls-export.json`) is refused.
- **Pure function.** The exporter receives copies of the plan and of the options (`options`
  is `{"args": {}}` for now) and returns text and media requests. It never
  touches the disk: the core is the one that writes the `files` and puts each media file at the
  requested `dest`. Changing the plan it received changes nothing outside the exporter.
- **Text in the plan is not trusted.** Titles, script lines, creators and credits come from
  sources, including other plugins. All text in the plan, including `credit`, is
  raw: the core does not escape anything for Markdown or HTML, from any source. The
  exporter escapes that text in the output format: HTML with `html.escape`,
  JSON with `json.dumps`, JavaScript only inside a JSON (never concatenated into the
  code), Markdown with the markup escaped. The core checks the structure of
  `files`, but it does **not** sanitize the content of the files.
- **No absolute path.** The plan has logical media ids and paths
  relative to the project (`exports/my_source_html/003`), never a path on the disk.
  An export is often shared, and a local path leaks the user name and
  folders: do not write one in `files`. Media enters only through `media`. `getbrolls export`
  refuses, without writing anything, a file that contains a real path of this computer (the
  project folder, the client folder, the home folder, `GB_HOME`, the path of a media
  file, a folder of `permissions.paths`), in any spelling: ignoring case, with `\` or `\\`
  in place of `/` (`C:/Users/…`), the JSON `\/`, percent-encoded (`file:///…%20…`,
  up to three times), NFD, with repeated slashes or, on Windows, with the short name
  (8.3, like `PROGRA~1`) of a folder in the path. Text that only looks like a path
  (from a script line, for example) comes out as it is, with a warning.
- **Failure.** An exception in the exporter becomes the error `Plugin <id>: …` (exit 1): the text
  of a `PluginError`, or only the type of any other exception. A result outside
  the rules below also becomes an error, which says which rule was broken.
- **Unavailable plugin.** Only an `enabled` plugin exports. With the plugin
  `suspended`, `failed` or outside `GB_PLUGINS`, the error names the plugin, the
  status and what to do.

What the core checks in the `ExportResult` (exact types; a subclass is refused):

| Rule | Value |
|---|---|
| Types | `files` is a `dict` from text to text; `media`, a `list` of `MediaRequest(media_id, dest)`; `notes`, a `list` of text. |
| Paths | Relative, with `/` (never `\`), up to 240 characters and 6 levels. Each part uses letters, numbers, `.`, `_` or `-`, does not start with `.`, is not `..`, does not end in `.` and is not a reserved Windows name (`CON`, `NUL`, `COM0`–`COM9`, `LPT0`–`LPT9`…). |
| Collisions | No repeated path, ignoring case, in `files`, in `media` and between the two; no file can be the folder of another (`a.html` and `a.html/b.css`). |
| `assets/` | Reserved for media: no file from `files` goes there, and every `media[].dest` stays inside it (`assets/<file>`). |
| Extensions | `files` only in `.html`, `.json`, `.css`, `.js`, `.md`, `.txt` or `.csv`, in lowercase. |
| Text | Without the NUL character and in valid UTF-8. |
| Limits | Up to 200 files, 2 MB per file and 8 MB in total; up to 500 media requests, with a `media_id` of up to 200 characters; up to 50 notes, each one sanitized to a line of up to 300 characters. |

The notes come out on one line, but with the markup as the plugin wrote it: whoever
shows them (`getbrolls export`, for example) passes each one through `delivery.inert`, with
`getbrolls.sdk.exporters.note_line(owner, text)`, which returns the line already inert
and with the prefix "Note from the plugin <id>:".

`plugins --action check` (and `sdk.testing.check_exporter`) runs the exporter
with the sample plan
[`examples/plans/reels.plan.json`](../examples/plans/reels.plan.json)
(`getbrolls.sdk.exporters.sample_plan()`: four scenes with different layouts,
a clip, A-ROLL, components, captions, layers and missing media) and passes the
result through the same validator: the broken rule shows up before any
export. Use the same file in the tests of your exporter.

After the validator, `getbrolls export` checks each media request against the plan:
the `media_id` exists in `plan["media"]` with `available: true`; the `dest` is in
`assets/…`, with no empty part, `.` or `..`, and ends in the media's extension `ext`
(ignoring case); two requests never go to the same `dest`.
If everything passes, the core writes the `files` and puts each media file in a new folder
`exports/<name>/NNN/` (a clip already frozen by `deliver`, by hardlink; one still
writable, by clone or copy, like the person's media; a resolver hit,
always by copy), and it never deletes or overwrites an
export folder. With `--dry-run`, the exporter runs, the result is checked and
nothing is written.

### Export plan evolution

The plan changes from one getbrolls version to the next. These rules say what an
exporter can expect:

- **A new key does not break.** The exporter ignores unknown keys at any
  level of the plan. Every object in the published schema stays open (top level, `meta`,
  `fps`, `canvas`, scene, `layout`, slot, word in `words_timed`, layer,
  extension and `media` entry); do not close these objects in your plugin's
  tests.
- **An unknown enum value is "not supported".** An aspect, `timing`,
  layout, slot role, layer type or media type that the exporter does not
  know becomes a clear `PluginError` that gives the value and says that this version of the
  plugin does not handle it, never a half-finished output. The exception is `problem`: an
  unknown value counts as unavailable media, as it already does today.
- **`export_version` checked.** The exporter refuses an `export_version` that it does not
  know, with `PluginError` (as in the example above): this is what protects your
  code from a plan with a breaking change.
- **Additive change.** A new field that is optional or `null` and a new enum value do not
  raise `export_version`. After 2.6.0, a new field
  enters the published schema outside `required`, so that a `getbrolls-plan.json`
  written by an earlier version stays valid; the 2.6.0 fields are the
  base and stay required.
- **Breaking change.** Removing, renaming or changing the meaning of a field
  raises `export_version`.
- **Two versions.** `export_version` is the contract between the core and the exporter: it
  is what says whether your code understands the plan. `plan_version` is the format of the
  script's scene plan (`roteiro --action plan`), where the scenes come from; it
  can go up without changing anything for the exporter. In the published schema,
  `plan_version` has a floor, `minimum` (`3`, what is still accepted), and a current version,
  `default` (`3`, what the core writes): the schema only requires `>= 3`, and the exporter
  must not refuse because of this value.
- **`$id` per version.** The schema's `$id` points to the tag of the version
  (`.../get-brolls/v<version>/schemas/export_plan.schema.json`), not to `main`.

No schema is applied at run time. The core tests check the
output against a closed variant of the schema, which refuses keys outside it and requires
every field: a new field enters the plan only together with the schema and the sample
plan
[`examples/plans/reels.plan.json`](../examples/plans/reels.plan.json).

## Resolvers

> **Experimental.** Resolvers run only inside `getbrolls export`, for the `SFX` and
> `MUSICA` of the script that the project folders and the personal library do not
> have. `assets --action list/where` does not ask them.

```python
from pathlib import Path

from getbrolls.sdk import ResolverHit

folder = Path("~/Sounds").expanduser()  # inside permissions.paths


def find(kind: str, name: str) -> ResolverHit | None:
    path = folder / f"{name}.wav"
    return ResolverHit(path, license="CC BY 4.0, Sound Archive") if path.is_file() else None


api.resolver("my_source", find, ["sfx", "musica"])
```

A resolver finds a sound file (`"sfx"`) or a music file (`"musica"`) by
name, inside the folders of `permissions.paths`. It never applies to the recording
(`aroll`) or to brand files. The core only asks the resolvers after the folders
of the project and of the person have found nothing.

- **Order.** By the id of the plugin that owns it and, within that plugin, by the order of
  registration. The first valid hit wins; a resolver that fails or returns something invalid
  becomes a warning `Plugin <id>: …` and the next one is asked.
- **Roots.** The same as in `api.local_file`: the folders of `permissions.paths`
  that count on the current system, checked when the plugin loads; a root that is too
  broad is ignored. "Inside the root" is checked by the real folder, not
  by the text: on a disk that ignores case, `.../SOUNDS/door.wav` is
  inside the root `.../Sounds`.
- **What the core checks.** An exact `ResolverHit`, with an absolute path; the path
  is not a symbolic link or a junction; once resolved, it is inside a root; it is a
  regular file with a single name on disk (a hardlink is refused, unlike in
  `api.local_file`); on macOS and Linux, the file is opened by going down from `/` to the root,
  along the path stored in the pin, and from the root to the file, one name at a time, without
  following links, as in `api.local_file`: replacing the root itself, a folder above
  it or a folder in the path with a link, before or during the opening, no longer
  delivers a file from outside it (on Windows the old check applies,
  with the same window as `api.local_file`); it has an extension accepted for the kind,
  compared without regard to case (`DOOR.WAV` counts as `.wav`); and it is at most
  512 MB.
- **Always a copy.** The file belongs to the person: the core never makes a hardlink or changes its
  permissions. At copy time, the core opens it again, checks that the device,
  inode and size are the same as in the hit and that the path is still inside the root, and
  copies from that descriptor.
- **Store.** The hit is recorded with `store` equal to the plugin id; the plugin
  does not choose this value. In the export plan it becomes the media
  `plugin:<id>:<kind>:<name>`, and each pair (kind, name) is asked only once
  per export.
- **Informational license.** `license` is text of up to 500 characters. In the export
  plan it becomes the `credit` of the media, on a single line, without secrets or control
  characters, with the prefix "License reported by the plugin <id>:" and cut at 300
  characters, prefix included; the markup stays raw, and the exporter is the one that escapes it.
  It never counts as `permit` and never enters `rights.evidence`.

## Install and update

For the person using a plugin, installing always takes two steps:

```sh
getbrolls plugins --action install --source <plugin folder or git URL>
getbrolls plugins --action install --source <plugin folder or git URL> --yes --expect <sha256 from the preview>
```

The first command only shows the manifest, the permissions, the origin and the `sha256`
of the content. After you read the code and the permissions, the second one installs and
enables the plugin. The plugin goes to `$GB_HOME/plugins/<id>/`. All the forms:

```sh
getbrolls plugins --action install --source <folder-or-git-url>
getbrolls plugins --action install --source <folder-or-git-url> --yes --expect <sha256>
getbrolls plugins --action update --id <id>
getbrolls plugins --action update --id <id> --yes --expect <sha256>
getbrolls plugins --action install --source <git-url> --ref <branch-or-tag> --subdir <folder>
getbrolls plugins --action install --source <git-url> --commit <sha> --yes --expect <sha256>
getbrolls plugins --action update --id <id> --commit <previous-sha>
```

- `--commit <sha>` pins the commit (the full sha, 40 lowercase hexadecimal
  characters; a short or uppercase sha is refused). Without it, `--ref` (a branch,
  a tag or `refs/...`; default `HEAD`) is resolved at the origin, and the preview
  shows the commit it points to now. A name that is a branch and a tag at the same
  time is ambiguous: use `refs/heads/<name>` or `refs/tags/<name>`. In `install`,
  `--commit`, `--ref` and `--subdir` are only valid with `--source` (otherwise,
  usage error, exit 2).
- The origin written to `plugins.json` (`sources.<id>`) keeps `source`,
  `commit`, `ref` and `subdir`. `update --id` fetches the same ref and subfolder
  again; `update --id <id> --commit <sha>` pins another commit (an earlier one
  too, to go back), always with the same preview and `--expect`. The `diff` in the
  preview has `permissions_added` (what is new in `network`, `env`, `paths` and
  `project_write`; a wider folder in `paths` counts as new) and
  `permissions_increased` (`true` when any permission was added).

- `--source` accepts a plain local folder, a folder that is a git repository (with
  `.git` or *bare*) or a git URL (`https://…` without user and password, or
  `git@host:path`). A repository is always pinned by commit: without `--commit`, the ref (`HEAD` by default) is
  resolved at the origin with `git ls-remote`, and only that commit is fetched
  (`git init` + `git fetch --depth 1 <sha>`; a server that does not deliver a
  commit by sha gets `fetch --depth 1 <ref>`, and the tip has to be the same sha,
  otherwise the install refuses). The install never runs `checkout` on a
  repository: it materializes the content itself, one blob at a time, straight
  from `git ls-tree`/`git cat-file blob`. Unlike a real `checkout`, these commands
  never apply a `clean`/`smudge` filter or a hook. They run with
  `GIT_TERMINAL_PROMPT=0`. Only what is committed goes in (for a local folder that
  is a repository, the preview warns that what was not committed is left out). The
  clone stays in a staging folder of its own, and the tree is written to another
  one, which never has a `.git`. Git runs only with the `https` and `ssh`
  transports (and `file` only for the local folder you gave),
  `transfer.fsckObjects=true`, no `init` template and no hooks.
  These are refused: a symbolic link, a submodule (gitlink), any path with a
  version control component (`.git`, `.hg`, `.svn`, also with trailing dots or
  spaces, and the short names `GIT~1`/`HG~1`/`SVN~1`), `:` or `\` in any component,
  more than 2000 files, or more than 200 MB (in total or in a single file).
- `--subdir <path>` installs only the folder `<path>` inside the repository (a
  monorepo with several plugins, for example). It has to be a folder (`tree`) in
  that commit. The path only accepts letters, digits and `. _ -` separated by `/`,
  without `.`/`..` and without going through `.git`/`.hg`/`.svn` in any spelling
  (`.GIT` too). For a plain folder, `--subdir` is refused: point `--source`
  straight at the plugin folder. The sha256 is the same as for a plain copy of
  that folder.
- These are also refused, from git or from a folder: a Git LFS pointer (the install
  never runs LFS, so you would get the pointer, not the file); a file name that is
  not in Unicode NFC form or is not UTF-8 (the same name would become different
  bytes on another system, and the sha256 would change); and, on every system, what
  Windows would not write under the same name. That last group is: two paths that
  Windows would treat as equal (they differ only in upper and lower case, or in a
  dot or space at the end, such as `plugin.py` and `plugin.py.`), a file or folder
  with a dot or space at the end, and a reserved Windows name (CON, PRN, AUX, NUL,
  CONIN$, CONOUT$, COM0–COM9 and LPT0–LPT9, also with ¹ ² ³, with or without an
  extension, for a file or a folder: `aux.py`, `data/con/x.json`). The content is
  the raw blob of the commit: `core.autocrlf`, `eol` and `.gitattributes` filters
  change nothing, so the sha256 is the same on macOS, Linux and Windows.
- A local folder is treated as a git repository when `.git` is a real folder, or
  when it is the `gitdir: …` file of a worktree (or submodule) that git itself
  confirms: the gitdir exists, the root of the worktree is the folder itself and,
  in a worktree, the gitdir points back to it. So `install --source` and
  `marketplace-add --source` accept a worktree (its commit is the one used). A folder
  with a link in place of `.git`, or with a gitfile that is broken or copied from
  another folder, is refused. A plain local folder is copied without a top-level
  `.hg`/`.svn` and without operating system junk files; a nested version control
  folder and Python bytecode (`__pycache__`/`.pyc`/`.pyo`) are refused.
- On Windows, `https://` uses the TLS configuration of Git for Windows, which
  lives in the **system** config. The install ignores that config on purpose
  (`GIT_CONFIG_NOSYSTEM=1`, so that no outside config redirects the clone). If the
  `https://` clone fails because of a certificate, set `GIT_SSL_CAINFO` (and, if
  needed, `GIT_SSL_CAPATH`) to the CA bundle: these two variables are passed on to
  git. Or install from a local folder.
- Without `--yes`, nothing gets installed: the answer shows the id, version,
  permissions (`network`, `env`, `paths`, `project_write`), contributions, origin, commit, the list
  of files (`files`: the total and up to 50 names) and the `sha256` of the content
  already materialized, for review.
- `--yes` alone is not enough: it has to come with `--expect <sha256>`, equal to
  the `sha256` that the preview (without `--yes`) showed. This confirms that the
  person is approving the same content they saw, not content that changed at the
  origin between the preview and the `--yes`. Without `--expect`, or with a value
  that does not match the current `sha256`, the command is refused and asks you to
  run the preview again (without `--yes`) and pass the updated value. When it
  matches, `install` moves the folder to `plugins/<id>`, enables it with a hash pin
  and writes the origin and commit to `plugins.json` (`sources`); `update --id`
  swaps the folder and redoes the pin.
- `update --id` requires the origin written by `install`. Without `--yes` it shows
  the difference in version, permissions and files (added, removed, changed)
  against the recorded origin. No plugin code runs during install or update: only
  the manifest is read.

## Marketplaces

A marketplace is a git repository with `getbrolls-marketplace.json` at the root
(format in `schemas/marketplace_index.schema.json`; JSON in UTF-8, with or without a BOM). The core reads the index only
at the pinned commit and keeps a copy checked by sha256; no marketplace command
runs plugin code.

```sh
getbrolls plugins --action marketplace-add --source <git-url-or-local-repo>
getbrolls plugins --action search --query <text>
getbrolls plugins --action install --id <id>@<marketplace>
getbrolls plugins --action install --id <id>@<marketplace> --yes --expect <sha256>
```

- `marketplace-add` pins the index to a commit (the one in `--commit`, or the one
  that `--ref`, default `HEAD`, points to now). `marketplace-list` and `search`
  only read the cache, with no network; `marketplace-update` fetches the ref again
  and shows what changed; `marketplace-remove` removes the marketplace (the plugins
  installed from it stay). If the cached index cannot be deleted completely, the
  removal still stands, the answer has `leftover` (`marketplaces/<name>`) and the
  `note` says what to delete by hand.
- `install --id <id>@<marketplace>` finds the entry in the pinned index and
  installs through the same path as `--source`: the repository and commit of the
  entry (`"."` is the marketplace's own repository), materialized without
  `checkout`. `--source`, `--commit`, `--ref` and `--subdir` together with
  `<id>@<marketplace>` are a usage error.
- Without `--yes` the answer is **always** the preview, even with `--expect`. It
  has `marketplace` (name, commit of the index, `tier`, `tier_verified`,
  `tier_note`), `permissions_added`, `expect` (the value to confirm) and `next`
  (the confirmation command). `--yes` without `--expect` is a usage error (exit 2).
- For a plugin that asks for any permission, `expect` is **not** the
  `content_sha256` of the index. It is the same derived value used by an update that
  adds a permission (sha256 of the content tied to the permissions); confirming with
  the sha from the index is refused. A plugin without permissions is confirmed with
  the sha from the index.
- A pinned commit with a `ref` (in the entry or in `--source`) that is not the tip
  of that ref at the origin gives a warning: check that the commit comes from the
  right repository.
- Before anything is fetched: the workspace profile has to allow the marketplace;
  a withdrawn entry (`yanked`) is refused; `sdk_api`, `requires_getbrolls`
  (including the upper bound, up to `manifest.LINE_CEILING`) and `platforms` of the
  entry have to fit this installation, with the same message as for a local plugin.
  An old id listed in `renames` is refused with the command for the current id;
  `deprecated` becomes a warning in the preview.
- The index is read with tolerance: an unknown top-level key is ignored, and an
  entry that this version does not understand (a new key or extension type, a
  reserved id, the id of an official plugin or one with the `<official>_` prefix,
  in any tier) is left out with the warning `MARKETPLACE_ENTRY_INCOMPATIBLE`,
  without dropping the others; `install` of that entry refuses and says why. The
  exception is deliberate: if a `renames` mentions an official id, or one with the
  `<official>_` prefix, on either side, the whole index is refused, because
  `search` would show `renamed_to` and `install` would point to the impostor.
- After materializing: a sha256 of the content that differs from the
  `content_sha256` of the entry is a hard refusal, with no new preview (the
  `content_sha256` is the hash of the folder used by the pin, in the framed format
  described under "hash pin" below, the same `sha256` that the preview of
  `install --source` shows). A manifest that differs from the entry in `id`,
  `version`, `sdk_api`, `requires_getbrolls`, `permissions`, `contributes`,
  `requires`, `platforms` or `license` is a hard refusal too. A difference only in
  `description` becomes a warning.
- The origin written to `plugins.json` also gets `marketplace`, `tier` and
  `index_commit` (the commit of the index that was used).
- The `tier` (`official`, `verified`, `community`) is what the index declares. It
  appears in the preview, in `search`, in `update --all` and in the origin, always
  with `tier_verified` and `tier_note`. `tier_verified` is true only for an entry of
  the official index whose range stays inside the line of this version; the official
  index has the name `getbrolls-plugins` and an origin pinned to one of the
  repositories in `marketplace.OFFICIAL_INDEX_REPOS`. In every other case
  `tier_note` says "declared by the marketplace, not verified". The 2.6 line has no
  remote official index: `OFFICIAL_INDEX_REPOS` is empty, no marketplace comes out
  verified, and what this version guarantees is the plugins in the package, pinned
  by hash in `official_pins`. The tier never loosens any of the checks above.
  `marketplace-add` from another origin warns, and each marketplace has `official`
  in `marketplace-list`, `capabilities` and `doctor`.
- A `marketplaces.json` that is not a regular file (a folder, a FIFO), or that the
  system does not let the command read, is an I/O refusal (`IO_ERROR`, exit 1) in
  the commands that need it, such as `marketplace-list`: "Could not access
  `$GB_HOME/marketplaces.json` (not a regular file). Check the path and the
  permissions and try again." `doctor` and `capabilities` carry on and report the
  reason in `marketplaces_error`, and the plugin inventory continues (see
  `marketplace_notice` below). A file that can be read but is bad (malformed
  content or more than 1 MiB) is still "not valid" (`INVALID_DATA`).
- `marketplace-update` lists in `diff.changed` the entries whose commit or
  `content_sha256` changed (from/to), even without a new version. An index commit
  that does not descend from the pinned one (it goes back, or the history was
  rewritten) is a usage error without `--allow-rollback`; with it, the row comes out
  with `rollback: true`. Without `--marketplace`, an error in one marketplace does
  not stop the others: it goes to `error` in its row and the name goes to `failed`.
  If all the allowed ones fail, the command exits with 1 and the error names each
  one. In `search`, a cache that does not match is left out, with the reason in
  `problems`.
- `update --id <id>` of a plugin installed from a marketplace uses the entry of the
  **pinned** index (run `marketplace-update` first to see what is new); the only
  network access is the materialization. If the version and the `content_sha256` are
  the same as in the installed pin, it answers `up_to_date: true` (a new commit with
  the same content is not an update). With no pin at all (an old
  `plugins.json`, or one edited by hand), the comparison uses the version in the
  manifest and the sha256 of the folder in `plugins/<id>`. It is the same comparison
  as in `installed_updates` of `marketplace-update` and in `update --all`. The same
  refusals as for install apply here (marketplace outside the ceiling or removed, a
  `yanked` or incompatible entry, a sha256 or manifest that does not match). A
  renamed id is never swapped on its own: the answer says how to remove the old one
  and install the new one. `--commit` is a usage error (the commit comes from the
  index; to go back, use `marketplace-update --commit`). A disabled plugin stays
  disabled.
- The `diff` in the preview has `permissions_added` and `permissions_increased`.
  When any permission increases, the `expect` in the preview is **not** the sha256
  of the index: it is a derived value that ties the sha256 of the content to the
  added permissions, and the index does not carry it. Confirming with the sha256 of
  the index is refused. The value is not secret (an agent can compute it): it gets
  in the way of copying the sha from the index, but it does not guarantee that a
  person read the preview.
- `update --all` only shows the preview (no network, no change). For each
  marketplace plugin with a new entry, it shows the version from/to, tier,
  `permissions_added`, `auto_update_eligible` and the preview command by id. It also
  has `up_to_date`, `skipped` (with the reason, for example `yanked`) and
  `outside_marketplace`. If `marketplaces.json` cannot be read (it is a folder or
  something else that is not a regular file, or there is no permission), `--all`
  does not stop: each plugin from that marketplace goes to `skipped`, with the I/O
  reason ("Could not access `$GB_HOME/marketplaces.json` ..."), and the command
  exits with 0. `auto_update_eligible` only shows the policy: an `official` or
  `verified` tier that is verified (only in the official index) and no new permission;
  `community` and a tier that is only declared are never eligible. `--all` with
  `--yes`, `--expect` or `--id` is a usage error; applying in a batch is left for a
  future version.
- `plugins --action list` and each row of `plugins[]` in `doctor` have `origin`
  (`source`, `commit`, `ref`, `subdir`, `marketplace`, `tier`, `index_commit`,
  `tier_verified`, `tier_note`; `null` for a plugin copied by hand). Inside it,
  `marketplace_notice` is what the pinned index says today about the installed
  plugin: withdrawn (`yanked`), deprecated, renamed, not in the index, marketplace
  removed, or a `marketplaces.json` that could not be read (the I/O reason, without
  telling you to delete anything); `null` when there is nothing to say. This uses no
  network and shows no path from your machine. `doctor` gets `marketplaces` (name,
  commit, plugins, `allowed`, `official`, `problem`) when there are any;
  `capabilities` always has the same list.
- **Profile ceiling.** By default `profile.marketplace_ceiling()` applies, read at
  every check: `None` does not restrict; a set (even an empty one) is the ceiling.
  `getbrolls.sdk.marketplace.set_policy(allowed)` replaces that ceiling with a
  `frozenset` of names, or with `None` (no restriction), until
  `set_policy(marketplace.PROFILE_POLICY)` gives the decision back to the profile;
  a plain string in place of the set is a `TypeError`. Outside the ceiling, a
  marketplace is not added, is not updated by name, disappears from `search`, is
  refused in `install` and `update`, and appears with `allowed: false` in
  `marketplace-list`, `capabilities` and `doctor`. The profile only narrows; it
  never adds a marketplace.
- **Known limit:** for a plugin without permissions, `expect` comes filled in from
  the index, and the derived value of the plugins with permissions can also be
  computed by an agent: neither one guarantees that someone read the preview. That
  is why `install` without `--yes` always stops at the preview, and the skill tells
  the agent to show it to the person before running `next`.
- Every `plugins` action that writes (`enable`, `disable`, `install`, `update`,
  `remove`, `marketplace-add|-remove|-update`) holds `$GB_HOME/.plugins.lock`;
  another process that tries to write in the meantime exits with `LOCKED` (exit 1). A
  missing flag, or one in the wrong format, is `USAGE_ERROR` (exit 2); bad content is
  exit 1.

## Install plugins from a private repository

`marketplace-add --source` and `install --id <id>@<marketplace>` work with a
private git repository. Access comes from the person's own git configuration, never
from the URL: an `https://` URL with a user, password or token is refused.

- **HTTPS:** the credential helper of your global git has to be authenticated
  already (for example, `gh auth login` and then `gh auth setup-git`). getbrolls
  never opens a login prompt: it runs git without an interactive terminal. It also
  ignores the system configuration of git, so the helper has to be in your
  `~/.gitconfig`.
- **SSH:** `git@github.com:owner/repo.git` uses your ssh agent or the
  `core.sshCommand` of your global configuration. ssh runs in non-interactive mode:
  the key has to be loaded in the agent, and the host has to be in `known_hosts`
  already.
- **Official index:** the 2.6 line does not recognize any repository as a verified
  official index; every marketplace comes out with its tier declared, not verified.
  The content checks (the `sha256`, the manifest and the permissions) apply in the
  same way to any marketplace.

```sh
getbrolls plugins --action marketplace-add --source git@github.com:owner/repo.git
getbrolls plugins --action install --id <id>@<marketplace>
```

## Remove

```sh
getbrolls plugins --action remove --id <id>
getbrolls plugins --action remove --id <id> --yes
```

- Without `--yes`, it only shows what goes away: the folder `plugins/<id>` (id,
  version, status) and what `plugins.json` keeps about the plugin (`enabled`,
  `last_pins`, `sources`). With `--yes`, it deletes the folder and those three
  entries. There is no `--expect` (removing does not approve content); passing it is
  a usage error.
- `plugin-data/<id>` (state and cache of the plugin) stays; the answer shows where
  (`kept.plugin_data`), so that you can delete it by hand if you want.
- If `plugins/<id>` is a symbolic link (or junction), only the link goes away; the
  target is not touched. An id that is left only in `plugins.json`, without a
  folder, can also be removed. A corrupted `plugins.json` refuses before anything is
  touched.
- If the folder cannot be moved, nothing changes (not even `plugins.json`). If it
  moves but is not deleted completely, the plugin is removed from `plugins.json` and
  the answer has `leftover` (the `.removed-*` that was left), which the sweep of a later
  install deletes once it is more than one hour old.

## Opt-in and trust

- Plugins are only discovered inside `$GB_HOME/plugins/<id>/` (by default,
  `~/.getbrolls/plugins/`). No other path is scanned.
- Enabling always takes two steps: `plugins --action enable --id <id>` without
  `--yes` only shows the manifest and the declared permissions, for human review;
  `--yes` actually enables it.
- `enable` × `install`/`update`: `install` already enables (with a pin) what it
  brought from the origin; to get a new version of a plugin installed this way,
  use `update --id`, which compares with the recorded origin. `enable` is for a
  plugin copied by hand to `plugins/` and for turning back on a plugin that you
  turned off with `disable`.
- **Enabling a `suspended` plugin again.** When the content changed since the pin,
  the preview of `enable` (without `--yes`) has the `diff`: version, permissions
  (`permissions.from`/`to`, with `network`, `env`, `paths` and `project_write`, as in
  `update`) and files added, removed and changed, compared with what the pin keeps in
  `plugins.json` (`enabled.<id>.permissions` and `.files`). Confirming requires
  `--yes --expect <sha256>`, the same value as in the preview; `--yes` alone is
  refused, as in install and update. A pin without `files` (from an old version) but
  with the hash in today's format is still valid; the preview only warns that the diff
  is unknown and asks you to check the folder. The first `enable` of a plugin that was
  never pinned still needs only `--yes`.
- **Pin in the old format (before 2.6.0).** The pin keeps the format of the hash in
  `digest` (today `2`). An entry without that key is in the old format, which did not
  tie the hash to the content: the plugin stays `suspended` with that reason until a
  new `plugins --action enable --id <id>`. The preview has the usual `diff`, but the
  files part can be empty (only the format changed), and the `note` of the `diff`
  says so; confirming requires `--yes --expect <sha256>`, as for any changed content.
  The same goes for an old `last_pins`. `list`, `remove` and `doctor` work with any
  number of old pins.
- The same goes after a `disable`: it takes the plugin out of `enabled` but keeps the
  last pin in `plugins.json` (`last_pins.<id>`). Turning it back on with the same
  folder needs only `--yes`; with a changed folder, the preview has the `diff` and
  confirming requires `--expect`. A `plugins.json` without `last_pins` is still valid.
- The per-file map has the same limit as `install` (2000 files): above that, the pin
  keeps only the total sha256 (`files_omitted`) and the preview says
  "many files, diff omitted"; `--expect` is still required.
- `--yes` writes a **hash pin**: a sha256 over every file in the plugin folder (format
  `2`: a domain label and, for each file, in path order, the length of the path in 8
  bytes, the path in UTF-8 and the sha256 of the file; two different folders never give
  the same value). The exceptions are operating system junk files (`.DS_Store`,
  `Thumbs.db`, `desktop.ini`) and the **top-level** `.git` folder. Only these stay out
  of the hash, and for that reason the plugin code **must not read or run** anything
  with those names, or anything inside the top-level `.git`. `install` never writes
  those names to `plugins/`. Any other change in the content of the folder, even in a
  file that is not code, a top-level `.hg`/`.svn` included, leaves the plugin
  `suspended` until a new `enable`. A nested version control folder (`vendor/.hg`,
  `sub/.svn`, `sub/.git`), a symbolic link or Python bytecode (`__pycache__/`, `*.pyc`,
  `*.pyo`) anywhere in the folder makes the plugin `invalid` (it never loads): it would
  be content outside the hash, or code different from the reviewed source. `install` and
  `update` refuse the same cases, from a folder or from a git repository.
- The files are hashed in chunks, with a limit of 200 MB per file and 400 MB in total.
  Over that (a cache left next to `__file__`, for example), the plugin becomes `suspended`
  with the reason, and `enable` refuses. Keep state in `api.data_dir`.
- The entry file always runs from the source (`.py`), and the core turns off bytecode
  writing before it loads plugins. Bytecode in the folder (`__pycache__`/`.pyc`/`.pyo`)
  is never read to run the plugin, because a folder that has it becomes `invalid`:
  delete it and enable the plugin again.
- `GB_PLUGINS=id1,id2` only **filters**: among the plugins already enabled with a valid
  pin in `plugins.json`, it chooses the ones this session loads. It never loads a plugin
  that has no pin, that was never enabled or whose content changed (that one stays
  `suspended`); an id in the list that was never enabled comes out `disabled`, with a
  reason that asks for `enable`. `GB_PLUGINS=off` turns off all plugins, even the ones
  enabled in `plugins.json`. With the variable in the environment, `plugins --action list`
  has `"selection": "GB_PLUGINS"`, and each plugin outside it comes out `disabled` with the
  reason "turned off by GB_PLUGINS"; a search on one of its sources tells you to adjust
  `GB_PLUGINS`, because `enable` does not change that selection. When the selection was
  set by `plugins` in a trusted `getbrolls.toml`, `list` has `"selection": "profile"` and
  the reason is "turned off by the workspace profile (getbrolls.toml `plugins`)"; the
  hint says to add the id to the profile. An `install` that ends with the plugin outside
  the selection gives the warning `PLUGIN_SELECTION_BLOCKS`.
- `doctor` shows the real result of loading in `plugins[]` and, when a plugin is
  `failed`/`suspended`/`invalid`/`incompatible`, a `plugins` line in `summary`.
  `doctor --live` also searches (limit 1) in each enabled plugin source. A metadata-only
  source (the search does not bring `media_url`) comes out `search_ok` with
  `refresh: "no_media_url (metadata-only source)"`; a source with a route comes out with
  `refresh: "route"` (the route brings the file, and refresh is not even called); a
  `PluginError` ("Set PASTA_LOCAL_DIR…") appears sanitized in `detail`.
- A plugin that does not load is marked `invalid` (invalid manifest), `incompatible` (the
  manifest asks for another SDK contract, getbrolls version or platform), `failed` (exception
  in `register()`) or `suspended` (hash that does not match), and the rest of getbrolls, built-ins
  included, keeps working normally.
- Every call to plugin code (`register`, `search`/`resolve`/`refresh`, `Route.prepare`,
  the command handler, `plugins check`) goes through the same isolation. Any exception,
  including `SystemExit`, `GeneratorExit`, `asyncio.CancelledError` and a class that
  inherits from `BaseException`, becomes a plugin error with only the **type** (see
  [`PluginError`](#error-messages-pluginerror)), with no chain to the original exception:
  its text never reaches the traceback in `diagnostics.jsonl`, `getbrolls.log` or the
  reason in `doctor`. Only a real `KeyboardInterrupt` passes (a subclass of it raised by
  the plugin is a plugin failure). A failure while building the plugin registry never
  brings down `providers`/`doctor`/`rules`/`search` of the built-ins. Everything the
  plugin code writes to `sys.stdout` (a `print`) goes to stderr: the stdout of the CLI is
  only the JSON.
- **There is no time limit** on calls to the plugin: a `search` or `Route.prepare` that
  hangs holds the command (and the project lock) until it is interrupted with Ctrl+C.
  Code that runs in the process cannot be cut off safely; that is left for a future
  subprocess model.
- Before it runs any plugin code, the core turns on `sys.dont_write_bytecode`: a plugin
  with a sibling module (`sys.path` + `import`) does not write `__pycache__` in its own
  folder, which would change the hash and suspend it after the first use.
- **The SDK is not a sandbox.** An enabled plugin runs with the same permissions as the
  process that runs the CLI. `permissions.network` and `permissions.env` limit what
  `api.get_json`/`api.env` accept, but they do not stop arbitrary code in the entry file
  from doing something else. Only enable plugins whose code you have read and that you
  trust.

## Test your plugin

Start with the scaffold, which already comes with a manifest, `plugin.py`, `README.md`
and a test that passes:

```sh
getbrolls plugins --action new --id my_source --kind route --path <folder>
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=<skill folder>/scripts python3 -m unittest discover -s <folder>/my_source/tests
```

In PowerShell, set the variables before the command (both fit on one line, separated by `;`). A value in `$env:` lasts until you close that PowerShell session:

```powershell
$env:PYTHONDONTWRITEBYTECODE = "1"; $env:PYTHONPATH = "<skill folder>\scripts"
python -m unittest discover -s <folder>\my_source\tests
```

`--kind` is `provider` (a source), `route` (a source + a `fetch` route with a token),
`command` or `exporter` (a pure exporter that writes an escaped `index.html`, without
media; see [Your exporter in 30 minutes](#your-exporter-in-30-minutes)). Without
`PYTHONDONTWRITEBYTECODE=1`, the test creates a `__pycache__`, and a plugin folder with
bytecode is refused.

`getbrolls.sdk.testing` has the contract checks: `check_provider`, `check_route`,
`check_command`, `check_exporter`, `check_resolver` (each one raises `AssertionError`
with what to fix) and `check_plugin(folder)`, which runs everything.
`command_context(plugin_id, folder, project_write=["analysis"])` builds the same
`CommandContext` that `x` provides, to test a handler against a temporary project folder
(`ctx.analysis` really writes to it). Before you install for real, validate the manifest
and run `register()` against a disposable registry (with the built-ins, to catch a name
collision), without enabling anything. `check` runs the same contract checks and lists
what it checked in `contracts`:

```sh
getbrolls plugins --action check --path <plugin-folder>
```

Once it is installed in `$GB_HOME/plugins/<id>/`, use `plugins --action list` to see the
status (`disabled`, `enabled`, `suspended`, `invalid`, `incompatible`) and
`plugins --action disable --id <id>` to turn it off. `list` never runs plugin code: the
status there is only the manifest + the hash pin (before loading), and the command
returns a `note` that says so. If the plugin's `register()` raises an exception, `list`
still shows `enabled`; run `doctor` for the real result of loading: only it shows
`failed`, with the reason. Asking for a search on a source of a plugin that is installed
but not loaded (`search --provider <name>`) names the plugin and its current status in
the error message.

## Schema evolution

The candidate and brief schemas (`schemas/*.schema.json`) already reserve an `ext` field
for extension data. It is reserved for future versions and ignored by the current
runtime. The schemas document the format; the runtime does not enforce them and is
permissive: in `BRIEF.md`, an unknown key (`ext` included) is accepted and ignored, and in
a candidate of `manifest.json` a key outside the schema is not refused. A candidate that
comes from a plugin is different: the guardrail drops every field outside the allowlist,
`ext` included (see [Guardrails](#guardrails)). Also in future versions: support for the
other types of `contributes` (`analyzers`, `templates`, `styles`, `recipes`, `rules`,
`hooks`, `catalogs`, `eval_rubrics`), `environments` open to third parties (with a
security review) and a way to promote a field born in `ext.<id>` of a plugin to the core
schema, when it makes sense for everyone. None of this is available in this version.
