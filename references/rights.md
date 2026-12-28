---
type: reference
status: current
created: 2026-09-17
updated: 2026-12-27
tags: [get-brolls, rights, permit, license]
---

# Conditions of use: what to record before collecting

No final cut comes out until the conditions of use of the shot are on record. **Do not invent a license.** Whoever produces the video is responsible for the conditions of use of the material; the skill is responsible for the fidelity of the shot and for the origin record of each asset.

> **Paths.** The examples write `scripts/gb.py` to stay short. Always run it by the **absolute path of the skill installation** (in the plugin, `${CLAUDE_PLUGIN_ROOT}/scripts/gb.py`) and pass `--project` with the absolute path of the person's folder in every command. On Windows, use `python` instead of `python3`.

## The three `permit` routes

Real conditions that you read on the source's page:

```sh
python3 scripts/gb.py permit --candidate ID --evidence "real conditions, with what the page says" --project PROJECT
```

Generic text of the source, when it has standard terms:

```sh
python3 scripts/gb.py permit --candidate ID --preset youtube|nasa|commons|pexels|pixabay --project PROJECT
```

The preset fills in the generic conditions of the source and asks you to check the real page; `--evidence` used together with it appends the specific text.

Declaration made by the person responsible, in the chat:

```sh
python3 scripts/gb.py permit --candidate ID --declared-by "NAME" --declaration-text "the person's exact words" --project PROJECT
```

It requires a real name ("user" does not count) and a text of at least 20 characters. It records `rights.basis = user_declaration` and the person responsible.

One `permit` records one of these routes. `--evidence` together with a declaration is refused, and nothing is recorded: run `permit` once with each to keep both.

## Project mode

`RULES.md` sets the mode: `per_item_evidence` (each item needs its own evidence) or `user_declaration` (the declaration of the person responsible covers the project). Create it with the command below. When the project already has a `RULES.md`, edit the file, or add `--force`, which replaces it:

```sh
python3 scripts/gb.py init-rules --mode per_item_evidence --responsible "NAME" --declaration "TEXT" --project PROJECT
```

With a `RULES.md` already in the project, add `--force`: it replaces the file.

`copyright` is never inherited from a layer outside the project: responsibility and declaration are valid only in the project where the video is made.

## After the permit

```sh
python3 scripts/gb.py fetch --candidate ID --project PROJECT
python3 scripts/gb.py verify --project PROJECT
python3 scripts/gb.py deliver --project PROJECT
```

The cut uses the reviewed bytes and keeps the origin and the creator. `brolls/credits.md` holds the source, the creator, the license and the evidence; `entrega/` comes out with one folder per beat and an `ORIGEM.md` in each one, which also says who approved the shot.
