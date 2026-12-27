# Local B-roll folder

Example plugin for the getbrolls SDK: a `Provider` that searches for videos by
file name in a folder on your computer, without calling any external API. It is a
starting point for writing your own source: the whole code is in `plugin.py` and
uses only what [SDK.md](../../../docs/SDK.md) documents.

## What it does

`search` goes through `PASTA_LOCAL_DIR` recursively, looking for `.mp4`,
`.mov`, `.m4v` or `.webm` files whose name (without the extension) contains every
word of the search. The first files found, up to `--limit`, become candidates with metadata only.

The route `pasta_local` (`stage="preview"`) delivers the file when you ask for the
preview: `preview --candidate <ID> --start ... --end ...` works directly, without
`resolve --file`. The route finds the file by the id from the search and asks the
core for a working copy with `api.local_file`. The core refuses any file outside
`permissions.paths` and never touches the original. The plugin declares no host in
`permissions.network`, so `api.get_json`/`api.download` refuse any call. That is
not a sandbox: the plugin's code runs with your permissions.

The command `recentes` lists the newest videos in the folder and how many
candidates from it are already in the project:

```sh
getbrolls x pasta_local recentes --arg limite=5 --project <project>
```

## Installation

The example ships inside the getbrolls installation: `<install.data_root>` is the data folder that `doctor`
shows in `install.data_root` (in a clone or in the plugin, the root of the installation; in the package, its
`_data` folder). With the absolute path, the command works from any folder. Check
`permissions.paths` first (see below).

```sh
getbrolls plugins --action install --source <install.data_root>/plugins/examples/pasta_local
getbrolls plugins --action install --source <install.data_root>/plugins/examples/pasta_local --yes --expect <sha256 from the preview>
```

The first one only shows the manifest, the permissions, the origin and the content `sha256`. After you read
the code and the permissions, the second one installs and enables the plugin. It goes to
`$GB_HOME/plugins/pasta_local/` (`GB_HOME` default: `~/.getbrolls`).

If the plugin folder changes later, the plugin becomes `suspended`:
`getbrolls plugins --action enable --id pasta_local` shows what changed (files added, removed and changed)
and the new `sha256`; to turn it back on, confirm with `--yes --expect <sha256>`, using that value.

## Environment variable and roots

- `PASTA_LOCAL_DIR`: absolute path of the folder with the videos to search. Without
  this variable (or when it points to something that is not a folder), `search` fails
  with a message that asks you to set it.
- `permissions.paths` in the manifest comes with `["~/Movies"]` (the videos folder on
  macOS). On Windows, the equivalent folder is `~/Videos`: replace the entry with
  `"~/Videos"`. If your B-roll folder is somewhere else (a NAS, another
  disk), edit this list **before** `install`: the hash pin covers the manifest.
  `PASTA_LOCAL_DIR` has to be inside one of these roots for the preview to work.
- Outside the roots, the **search works** (it only reads file names, with the
  plugin's own code), but the **preview is refused**: the core's `api.local_file`
  copies the file, and it only accepts paths inside `permissions.paths`. If the
  search found the candidate and the preview failed with
  "outside permissions.paths", adjust the list (and confirm the `enable` of the
  suspended plugin again) or move the videos.

## Test before you enable

```sh
getbrolls plugins --action check --path <install.data_root>/plugins/examples/pasta_local
```

`check` validates the manifest and runs `register()` against a disposable registry,
without installing anything. It is useful to catch a name or manifest error before
`install`. It **runs** the code in the folder: use it only on a plugin that you have read.
