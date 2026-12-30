---
type: documentation
status: current
created: 2026-09-30
updated: 2026-12-27
tags: [getbrolls, schemas, contract]
---

# getbrolls file formats

This document lists every file that getbrolls writes or reads as a contract: where it
lives, how it declares its version, what writes it, what reads it and where its format is.
It is the reference for anyone who writes a plugin, a script or a tool that reads a project.
The command-line contract (output, exit codes and error codes) is in
[CLI_CONTRACT.md](CLI_CONTRACT.md).

The tests in the repository (`tests/test_schemas_doc.py`) check that every
`schemas/*.schema.json` is listed here and that the reserved names and the states
mentioned here match the code.

## Version rule

Each file family declares its version in one of two ways:

- **New families** (from 2.6 on: project, analysis, client, recipe,
  marketplace) write a single, self-describing field:
  `"schema": "getbrolls.<family>/<N>"`, for example `"getbrolls.project/1"`.
- **Families that already existed** keep their own field: `schema_version` (manifest,
  candidates, references, queue, library, script state, export marker,
  profile), `version` (`BRIEF.md`, `RULES.md`), `export_version` and `plan_version`
  (export plan). `plan_version` has a floor (`minimum`) and a current version
  (`default`): the floor is what an old plan may still carry, the `default` is
  what the core writes.

Reading works the same way for both:

- an **absent field counts as 1** when the schema does not require the field (a file written
  before the field existed), and in `client.json` and `clients.json`; other files whose schema
  requires it, such as `BRIEF.md`, `project.json` or the review decisions, are refused without it;
- a version **higher than the supported one is refused without touching the file**, with the
  sentence "was written by a newer version of getbrolls (…); update before you
  continue.";
- any other value (text, `true`, `1.0`, zero, negative, another family) is
  not valid;
- every new write declares the version.

`NaN` and `Infinity` are refused in the new families; the analysis files and the
marketplace index also refuse a repeated key. The JSONL log files have no
version per line.

### The version lives in the schema

Every JSON that getbrolls writes or reads as data has a schema in `schemas/` (except
`aroll/<name>.transcript.json` and `<name>.licenca.json`, checked only in code), and the version
number comes from it: the code asks `getbrolls.sdk.schemas.version(<name>)` instead of repeating
a literal. The schema declares the version in the property of the family's version field: a
`maximum` when the family already had earlier versions (queue and library: `1` and `2`, an absent
field counts as `1`), otherwise a `const`; in the `getbrolls.<family>/<N>` families, the version is the `N` of the constant.
To change the format of a file, raise the version in the schema and describe the new format on this page;
`tests/test_schema_registry.py` checks that no version literal is left in the code and that nothing
writes a file without a schema.

### `$id` of the schemas

The `$id` of each `schemas/*.schema.json` points to the tag of the version:
`https://raw.githubusercontent.com/engenheirodevideo/get-brolls/v<version>/schemas/<file>`.
The base address lives in a single constant (`SCHEMA_ID_BASE`, in
`scripts/bump_version.py`), which `bump_version.py` uses to rewrite every
`$id` for each version; when the repository is renamed, only that constant changes.

## Families and version field

| Family | Version field | Current value | Schema |
|---|---|---|---|
| project | `schema` | `getbrolls.project/1` | [`project.schema.json`](../schemas/project.schema.json) |
| analysis index | `schema` | `getbrolls.analysis_index/1` | [`analysis_index.schema.json`](../schemas/analysis_index.schema.json) |
| analyzed media | `schema` | `getbrolls.media/1` | [`media.schema.json`](../schemas/media.schema.json) |
| transcript | `schema` | `getbrolls.transcript/1` | [`transcript.schema.json`](../schemas/transcript.schema.json) |
| scenes | `schema` | `getbrolls.scenes/1` | [`scenes.schema.json`](../schemas/scenes.schema.json) |
| silence | `schema` | `getbrolls.silence/1` | [`silence.schema.json`](../schemas/silence.schema.json) |
| speakers | `schema` | `getbrolls.speakers/1` | [`speakers.schema.json`](../schemas/speakers.schema.json) |
| visual analysis | `schema` | `getbrolls.visual/1` | [`visual.schema.json`](../schemas/visual.schema.json) |
| markers | `schema` | `getbrolls.markers/1` | [`markers.schema.json`](../schemas/markers.schema.json) |
| client folder | `schema` | `getbrolls.client/1` | [`client.schema.json`](../schemas/client.schema.json) |
| client registry | `schema` | `getbrolls.clients/1` | [`clients.schema.json`](../schemas/clients.schema.json) |
| recipe | `schema` (and `version` = number of the recipe version) | `getbrolls.recipe/1` | [`recipe.schema.json`](../schemas/recipe.schema.json) |
| recipe components | `schema` | `getbrolls.components/1` | [`components.schema.json`](../schemas/components.schema.json) |
| recipe lock | `schema` | `getbrolls.recipe_lock/1` | [`recipe_lock.schema.json`](../schemas/recipe_lock.schema.json) |
| draft | `schema` | `getbrolls.draft/1` | [`draft.schema.json`](../schemas/draft.schema.json) |
| delivery package | `schema` | `getbrolls.handoff/1` | [`handoff.schema.json`](../schemas/handoff.schema.json) |
| package return | `schema` | `getbrolls.handoff_return/1` | [`handoff_return.schema.json`](../schemas/handoff_return.schema.json) |
| marketplace index | `schema` | `getbrolls.marketplace_index/1` | [`marketplace_index.schema.json`](../schemas/marketplace_index.schema.json) |
| marketplaces state | `schema` | `getbrolls.marketplaces/1` | [`marketplaces.schema.json`](../schemas/marketplaces.schema.json) |
| candidate | `schema_version` | `1` | [`candidate.schema.json`](../schemas/candidate.schema.json) |
| brief | `version` | `1` | [`brief.schema.json`](../schemas/brief.schema.json) |
| export plan | `export_version` (and `plan_version` of the scene plan, floor `3` and current `3`) | `2` | [`export_plan.schema.json`](../schemas/export_plan.schema.json) |
| manifest | `schema_version` | `1` | [`manifest.schema.json`](../schemas/manifest.schema.json) |
| references | `schema_version` | `1` | [`references.schema.json`](../schemas/references.schema.json) |
| script state | `schema_version` | `1` | [`roteiro_state.schema.json`](../schemas/roteiro_state.schema.json) |
| export marker | `schema_version` | `1` | [`export_marker.schema.json`](../schemas/export_marker.schema.json) |
| profile (`getbrolls.toml`) | `schema_version` | `1` | [`profile_toml.schema.json`](../schemas/profile_toml.schema.json) |
| trust (`trusted-profiles.json`) | `schema_version` | `1` | [`trusted_profiles.schema.json`](../schemas/trusted_profiles.schema.json) |
| queue (`work/queue.json`) | `schema_version` | `2` (reads `1` and `2`; rewrites `1` as `2`) | [`queue.schema.json`](../schemas/queue.schema.json) |
| library (`library/index.json`) | `schema_version` | `2` (reads `1` and `2`; rewrites `1` as `2`) | [`library_index.schema.json`](../schemas/library_index.schema.json) |
| `RULES.md` | `version` | `1` | [`rules_block.schema.json`](../schemas/rules_block.schema.json) |
| runtime marker | `schema` (integer) | `1` | [`runtime_marker.schema.json`](../schemas/runtime_marker.schema.json) |

`getbrolls.permissions_increase/1` is not a file: it is the domain of the sha256 that the
preview of a marketplace `update` shows when the plugin asks for a new permission.

## Schemas by area

One schema per persisted file. The field is the one that carries the version, and the value is what the schema
declares today (`getbrolls.sdk.schemas.version`).

### Project: manifest, queue and library

| File | Schema | Field | Value | Status |
|---|---|---|---|---|
| `brolls/manifest.json` | [`manifest.schema.json`](../schemas/manifest.schema.json) | `schema_version` | `1` | top level validated on read; each item follows `candidate` on write |
| `brolls/references.json` | [`references.schema.json`](../schemas/references.schema.json) | `schema_version` | `1` | validated on read |
| `brolls/roteiro-state.json` | [`roteiro_state.schema.json`](../schemas/roteiro_state.schema.json) | `schema_version` | `1` | validated on read |
| `brolls/.pending-transaction.json` | [`pending_transaction.schema.json`](../schemas/pending_transaction.schema.json) | `schema_version` | `1` (without the field, `1`) | validated on read |
| `work/queue.json` | [`queue.schema.json`](../schemas/queue.schema.json) | `schema_version` | `2` (reads `1` and `2`) | validated on read |
| `$GB_HOME/library/index.json` | [`library_index.schema.json`](../schemas/library_index.schema.json) | `schema_version` | `2` (reads `1` and `2`) | validated on read |
| `.getbrolls-sources/index.json` | [`source_index.schema.json`](../schemas/source_index.schema.json) | `schema_version` | `1` (without the field, `1`) | validated on write; reading stays lenient |

Optional field of the candidate, with no change to `schema_version` (the `acquisition` object was already open): `acquisition.referer`
is the HTTPS page that the video came from, for an embedded player or for a `resolve --url <.m3u8/.mp4 link> --referer <page>`,
stored without query or fragment. yt-dlp receives it as `--referer` in the preview, in `inspect` and in `fetch`; for a candidate without
the field, no referer is sent.

### Project: export, review and reports

| File | Schema | Field | Value | Status |
|---|---|---|---|---|
| `exports/<exporter>/<NNN>/.getbrolls-export.json` | [`export_marker.schema.json`](../schemas/export_marker.schema.json) | `schema_version` | `1` (absent counts as `1`) | complete format, which the core writes (checked in the tests); on read only `marker` and the version count: a newer version counts as a folder without a marker (it is not read and the staging folder is not deleted) |
| decisions from the review page | [`review_decisions.schema.json`](../schemas/review_decisions.schema.json) | `templateVersion` | `2` | envelope in the schema, read against it; the items stay open and the reader checks them one by one; a higher `templateVersion` is refused with the newer version sentence |
| `--summary-json` of the Instagram batch | [`instagram_summary.schema.json`](../schemas/instagram_summary.schema.json) | `schema_version` | `1` | complete format; only the core writes it (the write is checked against the schema in the tests) |

### Installation, personal folder and SDK

| File | Schema | Field | Value | Status |
|---|---|---|---|---|
| `RULES.md` (JSON block) | [`rules_block.schema.json`](../schemas/rules_block.schema.json) | `version` | `1` | read against the schema after the layers are merged and after the checks in the code; open object |
| `$GB_HOME/trusted-profiles.json` | [`trusted_profiles.schema.json`](../schemas/trusted_profiles.schema.json) | `schema_version` | `1` | strict: an absent version, another version or a document outside the schema is `store_corrupt`; without the data folder, only the shape is checked and no profile is trusted |
| `getbrolls.toml` | [`profile_toml.schema.json`](../schemas/profile_toml.schema.json) | `schema_version` | `1` | read against the schema after the checks in the code; absent counts as `1` |
| output of `capabilities --json` | [`capabilities.schema.json`](../schemas/capabilities.schema.json) | `schema_version` | `1` | output that only grows: the schema binds whoever writes it, and the objects are open |
| marker `.getbrolls-runtime-<part>.json` | [`runtime_marker.schema.json`](../schemas/runtime_marker.schema.json) | `schema` (integer) | `1` | the version is the startup constant `MARKER_SCHEMA_VERSION`, equal to the one in the schema; a newer marker means a part that is not ready and belongs to another version (runtime conflict, never installed over) |
| `$GB_HOME/plugins.json` | [`plugins_state.schema.json`](../schemas/plugins_state.schema.json) | `schema` | `getbrolls.plugins/1` | read against the schema; absent counts as `1` (the 2.5 file); `digest: 2` in the pin is the format of the hash, not the version of the file |
| `$GB_HOME/marketplaces.json` | [`marketplaces.schema.json`](../schemas/marketplaces.schema.json) | `schema` | `getbrolls.marketplaces/1` | read against the schema after the checks in the code |
| `getbrolls-plugin.json` | [`plugin_manifest.schema.json`](../schemas/plugin_manifest.schema.json) | `sdk_api` | `1` | read against the schema when it declares the `sdk_api` of this version; a plugin with another `sdk_api` becomes incompatible, with the reason. `SDK_API` is a public constant of the SDK, equal to the one in the schema |

## Contract map

Paths are relative to the project folder, except `$GB_HOME/…` (the personal folder, default
`~/.getbrolls`) and the files of plugins, clients and marketplaces.

### Project

| File | Version | Written by | Read by | Format |
|---|---|---|---|---|
| `project.json` | `schema` | `init`, `migrate --action apply` | every project command (`layout`) | [`project.schema.json`](../schemas/project.schema.json) |
| `brolls/manifest.json` | `schema_version` | collection commands (`search`, `resolve`, `preview`, `approve`, `permit`, `fetch`, `verify`, `deliver`…) | `status`, `brief`, `review`, `export`, plugins (`ctx`) | [`manifest.schema.json`](../schemas/manifest.schema.json); each item follows [`candidate.schema.json`](../schemas/candidate.schema.json) |
| `brolls/candidates/<id>.json` | `schema_version` | the same ones, on every write of the manifest | whoever reads a single candidate | [`candidate.schema.json`](../schemas/candidate.schema.json) |
| `brolls/references.json` | `schema_version` | `remember` | `references`, `learn --from-candidate` | [`references.schema.json`](../schemas/references.schema.json) |
| `brolls/roteiro-state.json` | `schema_version` | `roteiro --action sync` | `roteiro`, `status` | [`roteiro_state.schema.json`](../schemas/roteiro_state.schema.json) |
| `work/queue.json` | `schema_version` | `queue` | `queue --action status`, `status` | [`queue.schema.json`](../schemas/queue.schema.json) |
| `.getbrolls-sources/index.json` | `schema_version` (without the field, `1`) | `preview`, `inspect`, `fetch` (private cache of sources) | the same ones | [`source_index.schema.json`](../schemas/source_index.schema.json); unreadable, or from a newer version, it becomes an empty index |
| `BRIEF.md` (JSON block) | `version` | `init-brief`, `roteiro --action sync` | `brief`, `status`, `search --shot` | [`brief.schema.json`](../schemas/brief.schema.json) |
| `RULES.md` (JSON block) | `version` | `init-rules` | every command that applies rules | [`rules_block.schema.json`](../schemas/rules_block.schema.json); see [RULES.md](RULES.md) |
| `ROTEIRO.md` (frontmatter) | no field; `type: roteiro` | `roteiro --action new`, `init --recipe` | `roteiro`, `status`, `export`, sealing the recipe | validated in code; see [`references/roteiro.md`](../references/roteiro.md) |
| `aroll/<name>.transcript.json` | no field | the person (for example, with `transcribe` from HyperFrames) | `export` | words `[{"text", "start", "end"}]` in seconds |
| `assets/<type>/<name>.licenca.json` | optional `schema_version` | the person | `assets`, `export`, sealing the recipe | validated in code |
| `recipe.lock.json` | `schema` | `init --recipe` | `status`, `export` | [`recipe_lock.schema.json`](../schemas/recipe_lock.schema.json) |

### Media analysis (`analysis/`)

| File | Version | Written by | Read by | Format |
|---|---|---|---|---|
| `analysis/index.json` | `schema` | `analysis --action register`, plugins with `project_write` | `analysis`, `export`, plugins | [`analysis_index.schema.json`](../schemas/analysis_index.schema.json) |
| `analysis/media/<media_id>/media.json` | `schema` | only the core (`analysis --action register`) | `analysis`, `export`, plugins | [`media.schema.json`](../schemas/media.schema.json) |
| `analysis/media/<media_id>/transcript.json` | `schema` | plugins with `project_write` | `export` (captions), plugins | [`transcript.schema.json`](../schemas/transcript.schema.json) |
| `analysis/media/<media_id>/scenes.json` | `schema` | plugins with `project_write` | plugins | [`scenes.schema.json`](../schemas/scenes.schema.json) |
| `analysis/media/<media_id>/silence.json` | `schema` | plugins with `project_write` | plugins | [`silence.schema.json`](../schemas/silence.schema.json) |
| `analysis/media/<media_id>/speakers.json` | `schema` | plugins with `project_write` | plugins | [`speakers.schema.json`](../schemas/speakers.schema.json) |
| `analysis/media/<media_id>/visual.json` | `schema` | plugins with `project_write` | plugins | [`visual.schema.json`](../schemas/visual.schema.json) |
| `analysis/markers.json` | `schema` | plugins with `project_write` (each one replaces only its own markers) | plugins | [`markers.schema.json`](../schemas/markers.schema.json) |

In this version the core writes only `index.json` and `media.json`; the formats of
transcript, scenes, silence, speakers, visual and markers are published for
the plugins that produce them. The reader refuses a link, a repeated key, `NaN`, a key
that looks like a secret, an absolute path and a file above 16 MiB.

### Export

| File | Version | Written by | Read by | Format |
|---|---|---|---|---|
| `exports/<exporter>/<NNN>/getbrolls-plan.json` | `export_version` | `export` (the exact plan that the exporter received) | whoever audits the export | [`export_plan.schema.json`](../schemas/export_plan.schema.json) |
| `exports/<exporter>/<NNN>/.getbrolls-export.json` | `schema_version` | `export` (marker of the core) | `export` (next folder, sweep) | [`export_marker.schema.json`](../schemas/export_marker.schema.json) |
| `exports/<exporter>/LATEST` | text | `export` | the person | number of the newest folder |

### Installation and personal folder

| File | Version | Written by | Read by | Format |
|---|---|---|---|---|
| `getbrolls.toml` | `schema_version` | the person | every command (workspace profile) | [`profile_toml.schema.json`](../schemas/profile_toml.schema.json); see [MANUAL.md](MANUAL.md) |
| `$GB_HOME/trusted-profiles.json` | `schema_version` | `profile --action trust\|untrust` | every command | [`trusted_profiles.schema.json`](../schemas/trusted_profiles.schema.json) |
| `$GB_HOME/library/index.json` | `schema_version` | `learn` and `search` (automatic learning from a search with no results) | `search`, `library` | [`library_index.schema.json`](../schemas/library_index.schema.json) |
| `$GB_HOME/clients.json` | `schema` | `client --action add\|remove` | `client`, `assets`, `init`, `migrate`, `recipe` | [`clients.schema.json`](../schemas/clients.schema.json) |
| `<client folder>/client.json` | `schema` | `client --action add` | `client`, `assets`, `recipe` | [`client.schema.json`](../schemas/client.schema.json) |
| `<client folder>/recipes/<slug>/<N>/getbrolls-recipe.json` | `schema` + `version` | sealing the recipe | `recipe --action list\|show`, `init --recipe` | [`recipe.schema.json`](../schemas/recipe.schema.json) |
| `<client folder>/recipes/<slug>/<N>/getbrolls-recipe.sha256` | `sha256sum` format | sealing the recipe | `recipe --action show`, `init --recipe` | one line: sha256 of `getbrolls-recipe.json` |
| `<client folder>/recipes/<slug>/<N>/components.json` | `schema` | sealing the recipe | `recipe --action show`, `init --recipe` | [`components.schema.json`](../schemas/components.schema.json) |
| `$GB_HOME/runtime/<version>/.getbrolls-runtime-<part>.json` | `schema` (integer) | `setup` | `setup`, `doctor`, the whole CLI | [`runtime_marker.schema.json`](../schemas/runtime_marker.schema.json): `building`, `upgrading` or `ready`. When one of the two versions changes, `upgraded` records `yt-dlp`, `yt-dlp-ejs` and `at`. When the `yt-dlp-ejs` field is absent, the installed EJS counts if the installed yt-dlp is the recorded one; otherwise, the version pinned in `requirements.txt` counts. |

### Plugins and marketplaces

| File | Version | Written by | Read by | Format |
|---|---|---|---|---|
| `getbrolls-plugin.json` | `sdk_api` | the author of the plugin (`plugins --action new` generates one) | `plugins`, the whole CLI | [`plugin_manifest.schema.json`](../schemas/plugin_manifest.schema.json); see [SDK.md](SDK.md#manifest) |
| `$GB_HOME/plugins.json` | `schema` (absent counts as `1`) | `plugins --action enable\|disable\|install\|update\|remove` | the whole CLI | [`plugins_state.schema.json`](../schemas/plugins_state.schema.json): pins, last pins and origins; each pin stores `digest: 2`, the hash of the folder framed file by file, with domain `getbrolls.plugin_folder/2` (a pin without the key is in the old format and suspends the plugin until a new `enable`) |
| `$GB_HOME/plugin-data/<id>/` | the plugin's own | the plugin (`api.data_dir`) | the plugin | free |
| `getbrolls-marketplace.json` (root of the marketplace repository) | `schema` | whoever publishes the marketplace | `plugins --action marketplace-*`, `search`, `install --id <id>@<marketplace>` | [`marketplace_index.schema.json`](../schemas/marketplace_index.schema.json) |
| `$GB_HOME/marketplaces.json` | `schema` | `plugins --action marketplace-add\|update\|remove` | `plugins`, `capabilities`, `doctor` | [`marketplaces.schema.json`](../schemas/marketplaces.schema.json) |
| `$GB_HOME/marketplaces/<name>/` | that of the index | `marketplace-add`, `marketplace-update` | the same ones | cache checked by sha256 on every read |

## Project layouts

A project has layout **0** or **1**:

- **Layout 0**: without `project.json`. It is the 2.5 project and it stays exactly the same;
  layout 0 is inferred from the absence of the file and is never written.
- **Layout 1**: with `project.json` (`layout: 1`). It is created by `init` or by
  `migrate --action apply`, which only adds `project.json` and moves nothing.

getbrolls never guesses at a broken `project.json`: the project counts as layout 0 and
`status` shows the reason in `layout.problem`.

**Layout 1 requires getbrolls 2.6 or newer.** Version 2.5 does not know `project.json` or
`broll/`. It would treat the project as layout 0 and would not find the final clips.

### Layout 0

```text
video-01/
├── RULES.md
├── BRIEF.md
├── ROTEIRO.md               # optional
├── aroll/  assets/          # only with roteiro --action new
├── entrega/
├── exports/                 # only after the first export
└── brolls/
    ├── manifest.json
    ├── candidates/
    ├── previews/
    ├── clips/               # final clips
    ├── references.json
    ├── roteiro-state.json
    ├── events.jsonl
    ├── roteiro-reviews.jsonl
    ├── diagnostics.jsonl
    ├── getbrolls.log
    ├── credits.md
    └── review.html
```

### Layout 1

```text
video-01/
├── project.json             # schema getbrolls.project/1, layout 1, id, client, recipe, canvas, fps
├── recipe.lock.json         # only in a project created from a recipe
├── RULES.md
├── BRIEF.md
├── ROTEIRO.md
├── aroll/
├── assets/
│   └── marca/  lettering/  sfx/  musica/  imagem/  composicao/  outros/
├── broll/                   # final clips (fetch writes here)
├── analysis/
│   ├── index.json
│   ├── markers.json
│   └── media/<media_id>/media.json, transcript.json, …
├── entrega/
├── exports/
└── brolls/                  # state: manifest, candidates, previews, logs
    ├── manifest.json
    ├── candidates/
    ├── previews/
    └── …                    # no clips/
```

In layout 1, the manifest still stores the **logical** path `clips/<file>`
(the candidate schema does not change); the physical file is in `broll/<file>`. The old
folder `brolls/clips/`, when it exists, is still read. The same name in both
folders never becomes a silent choice: the recorded `sha256` decides, and the copy that differs
is named in the warning `CLIP_LEFTOVER_COPY`. `broll/` or `analysis/` as a link is
refused. In layout 0, a `broll/` folder that the person has in the project is never
read.

The `id` in `project.json` is the same as the `project_id` in `brolls/manifest.json`: the project
has a single identity, and whoever reads it prefers the one in `project.json`.

Tools that look for projects in a folder tree must use `project.json`
as the project marker and must not go down into `broll/` or `analysis/`.

## Logs and state files

| File | Role |
|---|---|
| `brolls/events.jsonl` | History of the manifest: one line per write (transaction). Append only; the recovery of an interrupted write uses it to check what already went in. When a write takes away or replaces an approval, its line keeps the old one in `replaced_approval` (name, words, channel and date). |
| `brolls/roteiro-reviews.jsonl` | Human reviews of the script (who, channel, words, reviewed sha256). Append only. |
| `brolls/diagnostics.jsonl` | One audit event per command in the project (success or error), with traceback and `repr` redacted when there is an error. Private: it also keeps text of the project, such as names of people, titles and lines of the script. A read-only command does not create the folder just for this. Without a project, `$GB_HOME/diagnostics.jsonl`, with errors only. |
| `brolls/getbrolls.log` | App log in `key=value`, one line per event, with rotation. It never carries a machine path or text from the script; warnings are logged only by their code. `GB_LOG_LEVEL` controls the level. `init` and `migrate` on a project without `brolls/` turn the log on only after they create the folder. |
| `$GB_HOME/logs/getbrolls.log` | App log of the installation: the same format, the same rotation (~1 MB, 3 copies), the same redaction and the same `GB_LOG_LEVEL`, for what happens outside a project. Only a command that changes the installation writes to it: `plugins` (`install`, `update`, `remove`, `enable`, `disable` and the `marketplace-*` actions that write), `client --action add\|remove`, `profile --action trust --yes`, `profile --action untrust` and `setup` (without `--check` or `--where`), with or without `--project`. A command that only reads (`list`, `show`, `search`, the preview of `profile --action trust`, `doctor`, `capabilities`…) never creates the `logs/` folder (0700) or the file (0600). Nothing is created before the first line; at that point a missing `$GB_HOME` is also created with 0700. A `logs/` that is a link, is not a folder or belongs to another user is refused (the line is not written and the command goes on), a `logs/` of yours with wider permissions goes back to 0700, and the file is opened without following a link. Each line opens the file, appends and closes it, and the rotation happens under `logs/.getbrolls.log.lock`. It never carries a machine path, URL, client name or typed text: only ids, counts, short hashes and codes. The error of a command that writes this log points to the file in `app_log`, and `doctor` and `setup --where` say where it is. |
| `brolls/.pending-transaction.json` | Journal of a write in progress. If it is left behind, the next command resumes it (`recovery_pending`). In a `fetch`, it also stores the final name of the clip (`publish`): the command that resumes gives that name to the provisional cut (`<name>.staged<ext>`) before it writes the manifest. If another file has that name by then, nothing is overwritten: the command stops and names the file, and the journal and the cut wait until you move it. Do not delete it. |
| `brolls/.command.lock` | Exclusive lock of the project: only one writing command runs at a time. |
| `analysis/.lock` | Separate lock for writes in `analysis/`. |
| `recipes/.lock` | Lock of a client's recipes folder while a recipe is sealed. |
| `$GB_HOME/.clients.lock` | Lock of the client registry. |
| `$GB_HOME/logs/.getbrolls.log.lock` | Lock for the rotation of the installation log: held only around each line, by the process that writes it. |
| `.getbrolls-setup.lock` | Lock of `setup` in the runtime folder. |
| `$GB_HOME/library/index.lock` | Lock of the personal library index: one write at a time; `learn` waits up to 10 s for it before it refuses with `LOCKED`. The `event=library` and `event=library_lock` lines of `getbrolls.log` are described in [CLI_CONTRACT.md](CLI_CONTRACT.md#eventlibrary-and-eventlibrary_lock-lines). |
| `brolls/.serve.lock` | Lock of `serve --background`: held only while the server starts, so that two starts at the same time give one server. |
| `$GB_HOME/ports/<sha256 of the project path>` | Last port of the Storyboard server of a project, in plain text: one number. `serve` writes it and reads it; it is never inside the project, so that a folder from somebody else does not choose the address of the page. Without it, `serve` starts on 8767. |
| `brolls/.serve.pid`, `brolls/.serve.log` (and `.serve.log.1`) | Background server of `serve --background`: PID, and the log of the current run and of the previous one. |

The JSONL files have no version per line: each line is an independent object, and
whoever reads them ignores unknown keys.

## Conventions

### Domain in Portuguese, contract in English

The names that the person sees and handles every day stay in Portuguese: the folders `aroll/`,
`assets/marca`, `assets/musica` and `entrega/` (delivery), `ROTEIRO.md` (the script), the frontmatter keys
(`genero`, `tema`, `cliente`, `estilo`: genre, topic, client, style) and the license keys (`origem`, `licenca`,
`credito`: origin, license, credit). Machine data stays in English: JSON keys (`media_id`,
`time_unit`, `components`), roles, states and codes. Renaming one side to match the other
is an incompatible change and is left for a major version.

The `assets/` folders are fixed:

| Folder | Use |
|---|---|
| `marca` | logos and brand elements |
| `lettering` | text styles |
| `sfx` | sound effects |
| `musica` | music tracks |
| `imagem` | images (png, svg, webp, jpg, jpeg) |
| `composicao` | ready-made compositions |
| `outros` | folder only; nothing is resolved in it |

### `media_id` and time

- `media_id` is the **first 16 hex digits of the sha256 of the bytes** of the media. The same
  bytes in any folder give the same id; any change to the file gives another one. An
  external ingestion contract that calls the same value `asset_id`, derived in the
  same way, can use it as a key without conversion.
- Time in the analysis is in **seconds** (`time_unit: "s"`), a finite number, relative
  to the start of the file. An external contract that counts in whole milliseconds
  converts with `ms = round(s * 1000)` and `s = ms / 1000`.
- The fast key of the index (size, mtime and sha256 of 1 MiB from the start and 1 MiB from the
  end) is only a cache: the `media_id` always comes from the whole file.

### States

States of an analysis component (`components` in the index and `status` in each
file):

| State | Meaning |
|---|---|
| `done` | Complete. |
| `done_partial` | Partial; usable with a warning. |
| `unavailable` | Tool missing (requires `reason`). |
| `failed` | The tool failed (requires `reason`). |
| `blocked` | Blocked by permission or policy (requires `reason`). |
| `not_run_by_this_script` | Not produced by this producer (requires `reason`). |
| `no_speech` | Transcript without speech. |

Media roles (`role`): `aroll`, `broll`, `footage`, `music`, `sfx`,
`narration`, `title`, `animation` and `unknown`.

### `pattern`

`$` in a `pattern` is only the end of the text, as JSON Schema defines it. A value with a line break after its last
character is refused, and the message names the field.

### File names in the manifest

`output.path` is `clips/<file>`, one file name with no folder. `preview.poster_path`, `preview.gif_path`,
`preview.contact_sheet_path` and `preview.context_path` are files inside `previews/` (a path inside `clips/` is accepted
too). The Storyboard shows these files by their URL, and a project goes from one system to another, so a name cannot start
with a dot or a space, end with a space, or have a line break or any of `\ % ? # ; : * < > " |`. A manifest with another
name is refused with `INVALID_DATA`; the message says the record, the field and this rule. Letters with accents, any
alphabet and spaces in the middle are accepted.

### Component license

`<name>.licenca.json`, next to the component, is read with the keys in Portuguese
(`origem`, `licenca`, `credito`), with an optional `schema_version: 1`. The keys in English
(`source`, `license_name`, `attribution`) are not accepted: a file that has them is refused in the row of the component,
and the refusal names the Portuguese key to use.

**Recipes never carry a license or an approval**: sealing never copies `.licenca.json`,
approvals, A-ROLL, `brolls/` or clips, and `init --recipe` copies components without a license,
with the warning `LICENCE_NOT_TRANSFERRED`.

### Open and closed enums

A value that this version does not know in an **open** enum is not an error: the item is not used, with the
warning `ENUM_UNKNOWN`, and the rest goes on. In a component of an unknown type the bytes are checked like those
of the others: the sealed version is verified as a whole. Open: component type (`kind`) and level (`tier`) of the
recipes and of the lock; bridge, `origin.class`, scene role, transition, analysis, `stages`,
`needs_human.kind` and `reason_code` follow the same rule when they arrive. Closed (an unknown
value is an error): `licence`, `media.role`, the review channel, `exec` and
`rights_basis`.

### Recipe version: sealed folders, system files and listing

Once sealed, the version `recipes/<slug>/<N>/` is read-only as a whole: files at `0444` and
folders (the one of the version, `assets/` and `assets/<type>/`) at `0555`, so that Finder, a zip or a sync tool
does not drop clutter inside. To delete a version, allow writing first (`chmod -R u+w`). On Windows the folders
stay writable. If something cannot be made read-only, that is the warning `RECIPE_FREEZE`, never an error.

The check (`show`) compares the paths in NFC on both sides: the disk may store the name in NFD (HFS+, SMB,
zip) and the seal stores NFC; the file is opened by the name that is on the disk. A `.DS_Store` and the `._<name>`
(AppleDouble) of a file of the version are system clutter: they become the warning `RECIPE_CLUTTER` (and the `warnings`
list of the result), they are not opened and do not count in any sha256, and the version is still intact. Any other extra item is a problem.

The listing (`list`) does not calculate the sha256 again: each row of `recipes` carries `owner`, `slug`, `version`, `ref`, `title`,
`problem` (text in English) and `problem_code` (for machines; `null` without a problem). The codes:

| `problem_code` | When |
|---|---|
| `unreadable` | `getbrolls-recipe.json` is not a regular file, is too large or is not readable JSON. |
| `schema` | The JSON is outside the `getbrolls.recipe/1` schema or is from a version that this one does not read. |
| `io_error` | The system did not allow access to the folder or the file (permission, disk error). |
| `link` | The version folder (`recipes/<slug>/<N>/`) is a link: getbrolls does not read recipes through links. |

`clients_with_problems` lists the clients whose `recipes/` folder (or the folder of one recipe) could not be read, with
`owner`, `problem` and `problem_code`: `io_error` (including a locked client folder), `link` (the folder `recipes/<slug>/` is a link) or `unavailable` when the client does not exist or the `recipes/` folder is a link. A client with problems of more than one type appears once per type.
A locked folder never breaks the listing. To know whether a version is intact, use `show` (`intact`, `problems`).

### Reserved names

Reserved for future versions; each item says what is accepted today:

- **Script frontmatter keys** `cliente` and `estilo`: accepted as a slug and
  carried to the export plan (`meta.cliente`, `meta.estilo`), with no feature behind them
  yet. `direcao` was removed (it is now `estilo`): `check` refuses it and gives the new name.
- **Script directives** `[DIRECAO: …]`, `[TRANSICAO: …]`, `[RITMO: …]` and
  `[VELOCIDADE: …]`: `roteiro --action check` refuses the line.
- **Plugin ids** `core`, `cliente`, `catalogo`, `direcao`, `template`, `projeto`,
  `estilo`, `recipe` and `receita`: `install`, `enable` and `new` refuse them. The ids of the
  official plugins (`hyperframes`, `davinci`, `asr`, `analysis_vision`,
  `analysis_audio`, `analysis_ocr`, `analysis_game`) are refused by `new`.
- **Types of `contributes`** `analyzers`, `templates`, `styles`,
  `recipes`, `rules`, `hooks`, `catalogs` and `eval_rubrics`: refused as
  "not supported yet". `environments` is accepted only in the official plugins. `engines`, `brief_templates`, `roteiro_templates`, `themes` and
  `capturers` were removed: they are refused, and the message gives the new name.
- **Local refs** `scene:`, `beat:`, `candidate:`, `clip:`, `aroll:`, `export:`, `doc:` and
  `task:`: refused. Already valid: `asset:<type>:<name>`, `handoff:<bridge>/<NNN>`,
  `seg:<id>` and `media:<id>`, alongside `cat:<engine>/<type>/<id>@<version>`; the recipe is
  `cat:getbrolls/recipe/<owner>.<slug>@<N>`, and `<slug>[@N]` or `<owner>.<slug>[@N]` are also valid
  on the command line.
- **The `ext` field** in the candidate and brief schemas, for extension data.
