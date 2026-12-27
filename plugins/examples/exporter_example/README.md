# Example exporter (`exporter_example`)

Example plugin for the getbrolls SDK: the smallest useful exporter. The exporter `exporter_example`
turns the reviewed and synced script into a cut list:

- `cortes.csv`: a CSV spreadsheet with `;` and a BOM (it opens in Excel set to Portuguese), one row per scene,
  with start and duration in seconds, the layout, the title and the script line;
- `EXPORT.md`: the topic, the scenes and the open items of the plan.

It is a pure function: it receives the export plan from the core (`export_version` 2) and returns text. It
asks for no media, uses no network, reads no folder and has no permissions; the core is the one that writes
the folder in `exports/exporter_example/NNN/`. Use it as a starting point for an exporter for your editor
(see [`SDK.md#exporters`](../../../docs/SDK.md#exporters)).

All text in the plan is untrusted data. In the CSV, a cell that would start with `=`, `+`, `-` or `@` gets an
apostrophe in front (the spreadsheet does not read it as a formula) and never breaks the row (runs of
spaces, tabs and line breaks in the `fala` column and in the title become a single space). In `EXPORT.md`,
the markup comes out escaped.

## Installation

The example ships inside the getbrolls installation, in `plugins/examples/exporter_example` of its data
folder: the `install.data_root` that `doctor` shows (in a clone or in the Claude Code plugin, the root of the
installation itself; in the package, its `_data` folder). Pass the absolute path in `--source`, from any
folder. In the package:

```sh
getbrolls plugins --action install --source <install.data_root>/plugins/examples/exporter_example
getbrolls plugins --action install --source <install.data_root>/plugins/examples/exporter_example --yes --expect <sha256 from the preview>
```

The first one only shows the manifest, the permissions, the origin and the content `sha256`. After you read
the code and the permissions, the second one installs and enables the plugin.

In a clone or in the plugin, run the script of the installation itself by its absolute path (and use it in
place of `getbrolls` in the commands below):

```sh
python3 <installation root>/scripts/gb.py plugins --action install --source <installation root>/plugins/examples/exporter_example
```

## Usage

With the script reviewed and synced:

```sh
getbrolls export --to exporter_example --project <project>
```

The result goes to `exports/exporter_example/NNN/`, with the exact plan that the exporter received
(`getbrolls-plan.json`).
