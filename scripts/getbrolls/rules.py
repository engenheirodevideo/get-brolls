"""User-editable, local declarative rules. No YAML dependency or code evaluation."""

# pylint: disable=missing-function-docstring,cyclic-import
# Legacy: occurrences that already existed in `domain_matches`, `allowed` and
# `format_report` (body identical to the code before 2.6.0). The cycle
# (getbrolls.queue <-> getbrolls.rules) already existed before 2.6.0: what breaks
# the cycle at run time is the late import in `queue.hint`.

import json
import logging
import os
import re
from pathlib import Path
from urllib.parse import urlsplit

from . import _paths, effects, labels, logs, versioning, vocab
from .brief import read_json_block
from .errors import PrerequisiteError
from .models import invalidate_approval, signature
from .queue import validate_pacing_block

TYPES = {"video", "image", "news_screenshot", "web_screenshot"}

log = logs.get("rules")


BLOCK_MISSING = (
    "RULES.md has no ```json block, or the block is not closed with ```. The rules go in it: put the block back, "
    "or rename the file and run `init-rules --project PROJECT` to create a clean one."
)
BLOCK_REPEATED = (
    "RULES.md must have exactly one ```json block. Delete the extra blocks, "
    "or rename the file and run `init-rules --project PROJECT` to create a clean one."
)
BLOCK_SYNTAX = (
    "The json block in RULES.md has a typing mistake{where} (an extra comma or quote, or one that is missing). "
    "Fix it, or rename the file and run `init-rules --project PROJECT` to create a clean one."
)
BLOCK_NOT_OBJECT = (
    "The json block in RULES.md must be an object in braces. "
    "Fix it, or rename the file and run `init-rules --project PROJECT` to create a clean one."
)


def read_rules_block(path):
    """The only ```json block of a RULES.md, already validated as an object."""
    return read_json_block(
        path,
        missing=BLOCK_MISSING,
        repeated=BLOCK_REPEATED,
        syntax=BLOCK_SYNTAX,
        not_object=BLOCK_NOT_OBJECT,
    )


# The global layer is an editorial convenience: it never speaks for a person. The
# responsibility is always signed in the project where the video is being made.
NEVER_INHERITED = ("copyright",)


def home_dir():
    """Personal folder of the skill; `GB_HOME` exists so that the tests do not touch the real one."""
    return _paths.gb_home()


def _merge(base, extra):
    """Lists are joined (without repetition, in order from the most general to the most specific)."""
    if isinstance(base, list) and isinstance(extra, list):
        joined = list(base)
        for value in extra:
            if value not in joined:
                joined.append(value)
        return joined
    if isinstance(base, dict) and isinstance(extra, dict):
        merged = dict(base)
        for key, value in extra.items():
            merged[key] = _merge(base[key], value) if key in base else value
        return merged
    return extra


def _strip_never_inherited(shown, data, warnings, label):
    """Remove from a layer outside the project what only the project may say; `shown` names the layer
    in the warning: the mark of the global RULES.md, or `GB_RULES_FILE` as the person wrote it."""
    for key in NEVER_INHERITED:
        if key in data:
            del data[key]
            warnings.append(
                f'"{key}" in the {label} RULES.md ({shown}) was ignored: '
                "responsibility and declaration only count in the project where the "
                "video is made. Set it in the RULES.md of this project."
            )
            logs.event(log, logging.INFO, "rules_key_not_inherited", rule=key, layer=label)
    return data


def rules_layers(project):
    """Layers in the order general → specific, with the warnings about what was ignored."""
    layers, warnings = [], []
    project_path = Path(project) / "RULES.md"
    template_base = not _paths.strict_exists(project_path)
    if template_base:
        # With no file in the project, the skill's template is only the floor: what is above it
        # (global, GB_RULES_FILE) still wins over it.
        template = _paths.data_path("docs", "RULES.md")
        layers.append((template, read_rules_block(template)))
        project_path = None
    global_path = home_dir() / "RULES.md"
    if _paths.strict_exists(global_path):
        # Skipping a corrupted global layer would also drop its restrictions (blocked_domains,
        # asset_types...) while the person still thinks that they apply. It fails closed:
        # better to stop the command than to stop applying a safety rule without a
        # warning. Only a MISSING file is harmless (the skill's floor covers it); a file
        # that is there and cannot be read must not be treated as absent.
        try:
            data = read_rules_block(global_path)
        except PrerequisiteError:
            raise
        except ValueError as e:
            raise ValueError(
                f"The global RULES.md ({labels.shown(global_path)}) could not be read: {labels.reason(e)} Fix "
                "that file, or delete it to use only the rules of this project."
            ) from None
        layers.append(
            (
                global_path,
                _strip_never_inherited(labels.shown(global_path), data, warnings, "global"),
            )
        )
    middle = os.environ.get("GB_RULES_FILE")
    if middle:
        labels.note_typed_file(middle)
        middle = Path(middle)
        if not _paths.strict_exists(middle):
            raise ValueError(
                "GB_RULES_FILE points to a file that does not exist. Fix the path, "
                "or delete the variable to use the RULES.md in the project folder."
            )
        # GB_RULES_FILE is also from outside the project: it cannot sign for anyone.
        layers.append(
            (
                middle,
                _strip_never_inherited(str(middle), read_rules_block(middle), warnings, "GB_RULES_FILE"),
            )
        )
    if project_path is not None:
        layers.append((project_path, read_rules_block(project_path)))
    logs.event(
        log,
        logging.DEBUG,
        "rules_layers",
        # lenient: log field; the strict check above already answered for this path
        **{"global": global_path.exists()},
        env_file=bool(middle),
        project=project_path is not None,
        template_base=template_base,
    )
    return layers, warnings


def searchable_providers():
    """Names of the sources with search enabled, among those loaded in the SDK registry."""
    from .sdk.registry import get_registry

    reg = get_registry()
    return {
        n
        for n in reg.provider_names()
        if reg.provider(n).capabilities.search  # type: ignore[union-attr] - the name came from provider_names()
    }


def _declared_by_plugin(name):
    """Status row of the installed plugin that declares `name` in
    `contributes.providers`, or `None`. `searchable_providers()` already touched
    `get_registry()` just above, so this lookup only reads what is already built
    and never runs plugin code on its own."""
    from .sdk import loader

    return loader.declared_by(name)


def _merge_layers(layers):
    """Merge the RULES.md layers into a single dict, recording where each key came from."""
    r, sources = {}, {}
    for path, data in layers:
        for key, value in data.items():
            r[key] = _merge(r[key], value) if key in r else value
            sources[key] = str(path)
    return r, sources


def _schemas():
    from .sdk import schemas  # late import: the sdk imports `rules` (home_dir)

    return schemas


def _validate_version(r):
    """Normalize `version` of RULES.md: absent counts as 1; one newer than the schema's raises the standard message.

    `schema_version` is not a synonym: it is a key like any other,
    which getbrolls ignores, as 2.5 did.
    """
    declared = {versioning.FIELD: r["version"]} if "version" in r else {}
    r["version"] = versioning.read_version(
        declared,
        "RULES.md",
        _schemas().version("rules_block"),
        invalid='In RULES.md, "version" must be the number 1. Fix that line.',
    )


def _validate_schema(r):
    """Check the merged rules against `schemas/rules_block.schema.json`, after the checks above."""
    from .sdk import jsonschema  # late import: the sdk imports `rules` (home_dir)

    problems = jsonschema.errors(r, _schemas().load("rules_block"))
    if problems:
        raise ValueError("In RULES.md, the json block does not match the format: " + "; ".join(problems[:3]) + ".")


def _validate_asset_types(r):
    """Require `asset_types` to be a non-empty list of known types."""
    if (
        not isinstance(r.get("asset_types"), list)
        or not r["asset_types"]
        or any(not isinstance(t, str) or t not in TYPES for t in r["asset_types"])
    ):
        raise ValueError(
            'In RULES.md, "asset_types" must be a list with at least one of these: ' + ", ".join(sorted(TYPES)) + "."
        )


def _validate_video_format(r):
    """Require `video_format` to be one of the three accepted values."""
    if r.get("video_format") not in vocab.FORMATS:
        raise ValueError('In RULES.md, "video_format" must be "native", "reels" or "horizontal".')


def _effective_preferred_providers(intent, v, providers, warnings):
    """Filter `preferred_providers[intent]`, warning (without failing) about sources of a suspended plugin."""
    base_error = ValueError(
        'In RULES.md, the list "preferred_providers.' + intent + '" only accepts, '
        "without repetition: " + ", ".join(sorted(providers)) + "."
    )
    if not isinstance(v, list) or any(not isinstance(x, str) for x in v) or len(set(v)) != len(v):
        raise base_error
    effective = []
    for name in v:
        if name in providers:
            effective.append(name)
            continue
        # Source of an installed plugin that just is not loaded now (it failed, it is
        # suspended and so on): take it out of the effective list with a warning, without
        # breaking every search of the project for a plugin that will load again. A name
        # that no installed plugin declares is still a real error.
        row = _declared_by_plugin(name)
        if row is None:
            raise base_error
        from .sdk.loader import status_hint, status_phrase

        hint = status_hint(row, "Run plugins --action list / doctor.")
        message = (
            f'In RULES.md, "preferred_providers.{intent}" listed "{name}", a source of the '
            f"plugin {row['id']}, {status_phrase(row)}; it was removed from the "
            f"effective list until the plugin loads again. {hint}"
        )
        warnings.append(message)
        logs.event(log, logging.INFO, "rule_source_skipped", provider=name, plugin=row["id"], status=row["status"])
    return effective


def _validate_preferred_providers(r, warnings, providers):
    """Validate and filter `preferred_providers.literal`/`.illustrative` against the sources that can load."""
    if not isinstance(r.get("preferred_providers"), dict):
        raise ValueError(  # noqa: TRY004 - CLI contract: invalid data is a ValueError (INVALID_DATA)
            'In RULES.md, "preferred_providers" must have the keys "literal" and '
            '"illustrative", each one with a list of sources.'
        )
    for intent in ("literal", "illustrative"):
        v = r["preferred_providers"].get(intent)
        r["preferred_providers"][intent] = _effective_preferred_providers(intent, v, providers, warnings)


def _validate_domains(r):
    """Require `preferred_domains`/`blocked_domains` to be lists of lowercase domains."""
    for key in ("preferred_domains", "blocked_domains"):
        if not isinstance(r.get(key), list) or any(
            not isinstance(v, str) or not re.fullmatch(r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}", v)
            for v in r[key]
        ):
            raise ValueError(
                "In RULES.md, " + key + " only accepts domains in lowercase, like "
                '"youtube.com", without "https://" and without a path after the slash.'
            )


def _validate_editorial_rules(r):
    """Require `editorial_rules` to be a list of sentences."""
    if not isinstance(r.get("editorial_rules"), list) or any(not isinstance(v, str) for v in r["editorial_rules"]):
        raise ValueError('In RULES.md, "editorial_rules" must be a list of sentences in quotes.')


def _validate_copyright(r):
    """Validate the `copyright` block, including the fields required in the `user_declaration` mode."""
    rights = r.get("copyright", {})
    if not isinstance(rights, dict) or rights.get("mode") not in (
        "per_item_evidence",
        "user_declaration",
    ):
        raise ValueError(
            'In RULES.md, "copyright.mode" must be "per_item_evidence" (you check '
            'source by source) or "user_declaration" (you take responsibility).'
        )
    for key in ("responsible_person", "declaration"):
        if rights.get(key) is not None and not isinstance(rights[key], str):
            raise ValueError(
                'In RULES.md, "copyright.responsible_person" and "copyright.declaration" '
                "must be text in quotes (or null)."
            )
    if rights["mode"] == "user_declaration" and any(
        not (rights.get(k) or "").strip() for k in ("responsible_person", "declaration")
    ):
        raise ValueError(
            "In the user_declaration mode, someone takes responsibility: run "
            '`init-rules --responsible "YOUR NAME" --declaration "..." '
            "--mode user_declaration --force`, or fill in these two fields in RULES.md."
        )


def _validate_browser(r):
    """Validate the `browser` block (viewport, full_page and the four dimensions)."""
    browser = r.get("browser", {})
    if (
        not isinstance(browser, dict)
        or browser.get("viewport") not in ("mobile", "desktop")
        or not isinstance(browser.get("full_page"), bool)
    ):
        raise ValueError(
            'In RULES.md, "browser" needs "viewport" ("mobile" or "desktop") and "full_page" (true or false).'
        )
    for key in ("mobile_width", "mobile_height", "desktop_width", "desktop_height"):
        value = browser.get(key)
        if type(value) is not int or not 240 <= value <= 3840:  # noqa: PLR2004 - the numbers of the message below
            raise ValueError("In RULES.md, " + key + " must be a whole number between 240 and 3840.")


def load_rules(project):
    """Read, merge and validate RULES.md (plus overrides), returning the dict ready to use."""
    layers, warnings = rules_layers(project)
    r, sources = _merge_layers(layers)
    _validate_version(r)
    _validate_asset_types(r)
    _validate_video_format(r)
    providers = searchable_providers()
    _validate_preferred_providers(r, warnings, providers)
    _validate_domains(r)
    _validate_editorial_rules(r)
    _validate_copyright(r)
    _validate_browser(r)
    # Optional `pacing` block for the social queue; the environment still wins.
    validate_pacing_block(r.get("pacing"))
    _validate_schema(r)
    # Additive: `sources` says which file each field came from, and `rules_warnings` what was
    # ignored on the way. Code that is older than these two keys does not read them.
    r["sources"] = sources
    r["rules_warnings"] = warnings
    if warnings:
        from .runtime import record_warning

        for message in warnings:
            record_warning("RULES_LAYER_IGNORED", message)
    return r


def _template_path():
    return _paths.data_path("docs", "RULES.md")


def video_format_unchosen(project, rules):
    """True when nobody chose the format: no RULES.md in the project and `video_format` from the skill's template.

    Then the `aspecto` of ROTEIRO.md is the only choice the person made; `check` does not block on it.
    """
    project_file = Path(project) / "RULES.md"
    if _paths.strict_lexists(project_file):
        return False
    return (rules or {}).get("sources", {}).get("video_format") == str(_template_path())


def seed_project_rules(project, video_format):
    """Create the project's RULES.md from the template, with the script's `video_format`; None when not needed.

    It never overwrites: with a RULES.md in the project (even a broken link), it does nothing. It also
    creates nothing when the layers in effect (global, GB_RULES_FILE) already give that format.
    It is the same file that `init-rules --format <format>` would write.
    """
    dest = Path(project) / "RULES.md"
    if _paths.strict_lexists(dest):
        return None
    try:
        if load_rules(project).get("video_format") == video_format:
            return None
    except (ValueError, OSError):
        return None  # broken outer layer: `check` shows the error, nothing is created here
    template = _template_path().read_text(encoding="utf-8")
    blocks = re.findall(r"```json\s*\n(.*?)\n```", template, re.DOTALL)
    data = json.loads(blocks[0])
    data["video_format"] = video_format
    text = template.replace(blocks[0], json.dumps(data, ensure_ascii=False, indent=2), 1)
    with effects.op("fs.write", dest) as writing:
        try:
            with dest.open("x", encoding="utf-8", newline="\n") as handle:
                handle.write(text)
        except FileExistsError:
            writing.skip()
            return None
    logs.event(log, logging.INFO, "rules_seeded", video_format=video_format)
    return dest


def domain_matches(url, domains):
    host = (urlsplit(url or "").hostname or "").lower()
    return any(host == d or host.endswith("." + d) for d in domains)


def _host(url):
    """Host only, never the full URL: safe to log."""
    hostname = urlsplit(url or "").hostname
    return hostname.lower() if hostname else None


def blocking_rule(c, rules):
    """The rule that refuses this shot, `asset_type` or `blocked_domain`, or None. It logs nothing."""
    if c.get("asset_type", "video") not in rules["asset_types"]:
        return "asset_type"
    if domain_matches(c.get("source_url"), rules["blocked_domains"]):
        return "blocked_domain"
    return None


def allowed(c, rules):
    rule = blocking_rule(c, rules)
    if rule is None:
        return True
    logs.event(
        log,
        logging.INFO,
        "rule_block",
        candidate=c.get("id"),
        rule=rule,
        provider=c.get("provider"),
        host=_host(c.get("source_url")),
    )
    return False


def format_report(c, rules):
    w = c.get("media", {}).get("width")
    h = c.get("media", {}).get("height")
    target = rules["video_format"]
    fit = (
        "unknown"
        if not w or not h
        else "native"
        if target == "native"
        else "matches"
        if abs(w / h - (9 / 16 if target == "reels" else 16 / 9)) < 0.025  # noqa: PLR2004 - aspect-ratio tolerance
        else "needs_layout_review"
    )
    return {
        "target": target,
        "source_width": w,
        "source_height": h,
        "fit": fit,
        "transform": "preserve_native",
    }


def sync_formats(ledger, rules, confirm=False):
    """Align the target format of the items with the rules in effect.

    When the change would erase human decisions already made, it stops before touching any
    item and names the ones that would be affected: the person decides whether to review
    everything again (`--confirm-format-change`) or to go back to the old format.
    """
    invalidated = [
        c["id"]
        for c in ledger.data["items"]
        if c.get("format", {}).get("target", "native") != format_report(c, rules)["target"]
        and (c.get("approval") or {}).get("status") == "approved"
    ]
    if invalidated and not confirm:
        raise ValueError(
            "Changing the target format to "
            + rules["video_format"]
            + " would invalidate "
            + str(len(invalidated))
            + " approval(s) already given: "
            + ", ".join(invalidated)
            + ". If that is what you want, run the command again with --confirm-format-change; "
            "if not, put back the old video_format in RULES.md before you continue."
        )
    invalidated_ids = set(invalidated)
    changed = []
    for c in ledger.data["items"]:
        new = format_report(c, rules)
        old = c.get("format", {}).get("target", "native")
        if old != new["target"] and (c.get("approval") or {}).get("status") == "rejected":
            # A rejection is a human decision about the footage, not about the format:
            # the item only starts to aim at the new format. Nothing was invalidated, so
            # there is no `format_invalidation` event either.
            c["format"] = new
            changed.append(c)
        elif old != new["target"]:
            said = c.get("review") or {}
            standing = c["approval"].get("status") != "approved" and said.get("signature") == signature(c)
            invalidate_approval(c, bump_revision=True)
            c["format"] = new
            if standing:
                # A request or a comment is about the footage: it waits for its answer in the new format too.
                c["review"] = {**said, "signature": signature(c)}
            changed.append(c)
            logs.event(
                log,
                logging.INFO,
                "format_invalidation",
                candidate=c["id"],
                **{"from": old, "to": new["target"]},
                confirmed=c["id"] in invalidated_ids,
            )
        else:
            c["format"] = new
    if changed:
        ledger.save_many("format_changed", changed)
