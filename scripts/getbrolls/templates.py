"""`template`: the old name of the recipes command, which is now `recipe`.

Every action refuses (no alias, no double route). `list` and `show` point to the `recipe` that exists;
`freeze` has no substitute in this version: sealing a recipe is not in the CLI yet. The templates of
each stage (briefing, script, storyboard…) come to this command later.
"""

from typing import NoReturn

from . import renamed

_FREEZE_TAIL = (
    " A recipe is sealed by a step that this version of the CLI does not have yet. Today there are "
    "`recipe --action list` and `recipe --action show --ref RECIPE` (RECIPE in the format owner.slug@N)."
)


def run(args) -> NoReturn:
    """`template --action freeze|list|show`: refuse; `list` and `show` with the `recipe` that replaces them."""
    action = args.action
    old = f"template --action {action}"
    if action == "freeze":
        raise renamed.unavailable(old, reason="template_freeze", tail=_FREEZE_TAIL)
    if action == "list":
        raise renamed.usage(old, "recipe --action list", reason="template_list")
    raise renamed.usage(
        old,
        "recipe --action show --ref RECIPE",
        reason="template_show",
        tail=" RECIPE in the format owner.slug@N, as in acme.reels-split@1.",
    )
