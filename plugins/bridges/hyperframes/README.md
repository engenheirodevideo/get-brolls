# HyperFrames bridge (official plugin)

## What it is

The bridge between getbrolls and HyperFrames. getbrolls collects, shows the preview and delivers the clips
with their origin and conditions of use; HyperFrames itself assembles and renders the video. The bridge only
takes care of the handoff between the two.

## What it does for you

- It comes installed with getbrolls: you do not install or enable anything.
- `getbrolls environment --action list` shows its version and whether it is on (`status`).
- It has two functions. One writes the request for the HyperFrames side (a `LEIA-ME.md` that says to keep
  the reviewed lines as they are and not to publish or render without the person's approval). The other
  uses the files to tell the state of the HyperFrames project folder (waiting, project ready or broken). In
  this version, no getbrolls command calls these functions: the bridge comes checked and listed.
- To turn it off, use `GB_PLUGINS=off` or `plugins = []` in the `getbrolls.toml` profile.

## What it does not do

- It does not assemble a timeline, compose or render: that is the job of HyperFrames.
- getbrolls does not export a HyperFrames timeline, and that is on purpose. `getbrolls export --to
  hyperframes` is refused (exit `2`); `export` is for plugin exporters.
- It does not touch the disk, the network or any process, and it asks for no permissions.

## Trust

The core pins the hash of this folder: one changed byte, one extra file, a link or bytecode other than what
the installer compiles makes the bridge `invalid`, and it never runs. A copy with the id `hyperframes` in
`$GB_HOME/plugins/` is refused; details in [SECURITY.md](../../../docs/SECURITY.md#plugins).
