# Community plugins

A community plugin is an SDK plugin written and maintained by third parties, not by getbrolls. It lives in the
git repository of whoever wrote it and reaches you through a marketplace: a git repository with a
`getbrolls-marketplace.json` at the root that lists the plugins, each one with its origin, commit and content
`sha256` (format in [`docs/SDK.md`](../../docs/SDK.md#marketplaces)). Anyone can publish a marketplace; the
`tier` of each entry is what the owner of the index declares, not a verification. This folder is the place
reserved for them in the `plugins/` tree of the repository (`plugins/community/<id>/`); today it has none.

The other folders in `plugins/` have another role: `plugins/bridges/` holds the official bridges to external
tools, `plugins/getbrolls/` the official plugins made for getbrolls itself (both ship in the package and run
only with the pin in the core) and `plugins/examples/` the SDK examples.

## Install

No community plugin runs on its own. On your machine, every installed plugin lives in `$GB_HOME/plugins/`
(default `~/.getbrolls/plugins/`), and it gets there in two steps:

```sh
getbrolls plugins --action install --source <plugin folder or git URL>
getbrolls plugins --action install --source <plugin folder or git URL> --yes --expect <sha256 from the preview>
```

The first one only shows the manifest, the permissions, the origin and the content `sha256`. After you read
the code and the permissions, the second one installs and enables the plugin. From a marketplace added with `plugins
--action marketplace-add --source <marketplace-git-url>`, the same goes for
`getbrolls plugins --action install --id <id>@<marketplace>`, also in two steps.

`plugins --action list` shows the origin of each installed plugin. A plugin with the id of a bridge or of an
official plugin is refused.

The plugin runs as local code on the computer of whoever uses the CLI: there is no sandbox. Before you
install, go through the security checklist in the
[plugin quickstart](../../docs/PLUGIN_DEV_QUICKSTART.md); the full reference is in
[`docs/SDK.md`](../../docs/SDK.md).
