"""`template`: o nome antigo do comando das receitas, que agora são `recipe`.

Toda ação recusa (sem alias, sem rota dupla). `list` e `show` apontam para o `recipe` que existe;
`freeze` não tem substituto nesta versão: a selagem da receita ainda não está na CLI. Os modelos de
etapa (briefing, roteiro, storyboard…) chegam a este comando depois.
"""

from typing import NoReturn

from . import renamed

_FREEZE_TAIL = (
    " A recipe is sealed by a step that this version of the CLI does not have yet. Today there are "
    "`recipe --action list` and `recipe --action show --ref RECIPE` (RECIPE in the format owner.slug@N)."
)


def run(args) -> NoReturn:
    """`template --action freeze|list|show`: recusa; `list` e `show` com o `recipe` que os substitui."""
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
