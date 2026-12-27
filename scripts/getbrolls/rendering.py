"""Storyboard and credits generated from the canonical manifest."""

# pylint: disable=missing-function-docstring
# Legado: ocorrências pré-existentes em `safe_preview_url`, `segment_label`,
# `source_domain` e `script_bubble` (corpo idêntico ao código anterior à 2.6.0).

import html
from datetime import date
from pathlib import Path

from .models import signature
from .review import review_epoch
from .runtime import one_line


def safe_preview_url(value):
    from .http import public_url

    if not isinstance(value, str):
        return None
    if value.startswith("https://"):
        return public_url(value)
    if value.startswith(("previews/", "clips/")) and ".." not in Path(value).parts:
        return value
    return None


# Três botões: "outra fonte" virou opção dentro de "Pedir ajuste" — o valor exportado
# (`alternative`) continua o mesmo, só o caminho até ele ficou mais curto.
# Reprovar à esquerda e Aprovar à direita, só ícone; o nome fica no `aria-label` e na dica do mouse.
ICON_APPROVE = '<svg class="icon" viewBox="0 0 24 24" aria-hidden="true"><path d="m5 12.5 4.5 4.5L19 7.5"/></svg>'
ICON_REJECT = '<svg class="icon" viewBox="0 0 24 24" aria-hidden="true"><path d="m6.5 6.5 11 11m0-11-11 11"/></svg>'
REVIEW_PANEL = (
    '<section class="review-panel"><h2>Esse trecho serve?</h2>'
    '<div class="review-actions">'
    '<button data-decision="rejected" data-key="R" aria-keyshortcuts="R" aria-pressed="false"'
    ' aria-label="Reprovar" title="Reprovar: descarta o trecho. Eu não baixo ele.">'
    f"{ICON_REJECT}</button>"
    '<button data-decision="changes" data-key="J" aria-keyshortcuts="J" aria-pressed="false"'
    ' title="Você escreve o que mudar (outro pedaço do vídeo, ou outro vídeo) e eu refaço.">Pedir ajuste</button>'
    '<button data-decision="approved" data-key="A" aria-keyshortcuts="A" aria-pressed="false"'
    ' aria-label="Aprovar" title="Aprovar: marca o trecho como aprovado. Depois eu baixo ele pra sua pasta.">'
    f"{ICON_APPROVE}</button>"
    "</div>"
    '<button class="comment-toggle" type="button" aria-expanded="false">Comentar</button>'
    '<div class="review-fields" hidden>'
    '<label class="want-other" hidden><input type="checkbox" data-alternative>'
    " Não é esse vídeo: procure outro</label>"
    '<label>O que mudar<textarea data-comment rows="3"'
    ' placeholder="Me conta em uma linha o que você queria…"></textarea></label>'
    '<label class="other-url" hidden>Achou outro vídeo? cole o link (opcional)'
    '<input data-suggestion type="url" placeholder="https://…"></label>'
    '<button class="confirm-review" type="button" hidden>Confirmar pedido de ajuste</button>'
    "</div>"
    '<p data-review-status class="feedback" role="status"></p></section>'
)


def timecode(seconds):
    """Seconds → MM:SS.ff, the Storyboard's interval notation."""
    minutes, rest = divmod(float(seconds), 60)
    return f"{int(minutes):02d}:{rest:05.2f}"


def segment_label(c):
    if c["segment"]["start_s"] is not None:
        return f"{timecode(c['segment']['start_s'])}–{timecode(c['segment']['end_s'])}"
    if c.get("media", {}).get("kind") == "image":
        return "Imagem parada"
    return "vídeo inteiro"


def source_domain(url):
    from urllib.parse import urlsplit

    host = urlsplit(url).hostname or ""
    return host.removeprefix("www.")


def source_card(c, source, sheet, poster, esc):
    """Fonte coletada as a card: thumbnail (sheet when it exists), identity and link."""
    # The card shows the poster; the full contact sheet follows inline below it.
    thumb = poster or sheet
    image = (
        f'<img class="source-thumbnail" src="{esc(thumb)}" alt="" loading="lazy">'
        if thumb
        # O painel de detalhe é onde a frase comprida cabe: a galeria só mostra a
        # tarja "só imagem", e aqui a pessoa fica sabendo o que fazer a respeito.
        else (
            '<span class="source-thumbnail placeholder">Não consegui gerar o movimento — veja o original no link</span>'
        )
    )
    usage = {
        "unknown": "ainda não conferido",
        "permitted": "você anotou que pode",
        "restricted": "uso restrito",
    }.get(c["rights"]["status"], c["rights"]["status"])
    # O id é um hash: fica no title, fora do lugar nobre do card.
    details = [
        f"<strong>{esc(c['title'])}</strong>",
        f'<code title="Identificador interno deste trecho">{esc(c["id"])}</code>',
    ]
    if c["segment"]["start_s"] is not None:
        details.append(f"<p>{esc(cut_label(c))}</p>")
        duration = c.get("media", {}).get("duration_s")
        if duration:
            left = max(0.0, min(100.0, 100 * c["segment"]["start_s"] / duration))
            width = max(0.5, min(100.0 - left, 100 * (c["segment"]["end_s"] - c["segment"]["start_s"]) / duration))
            details.append(
                f'<span class="cut-position" role="img" aria-label="Posição do corte no vídeo">'
                f'<span style="left:{left:.2f}%;width:{width:.2f}%"></span></span>'
            )
    if c.get("creator", {}).get("name"):
        details.append(f"<p>Autor: {esc(c['creator']['name'])}</p>")
    if c.get("captured_at"):
        details.append(f"<p>Capturado em: {esc(c['captured_at'])}</p>")
    details.append(f"<p>Por que eu escolhi este: {esc(c.get('match', {}).get('reason') or 'ainda não registrei')}</p>")
    if c["rights"].get("attribution"):
        details.append(f"<p>{esc(c['rights']['attribution'])}</p>")
    details.append(f"<p>Pode usar? {esc(usage)} — quem confere a licença da fonte é você, antes de publicar.</p>")
    info = '<div class="source-link-info">'
    if source:
        info += f'<span class="source-domain">{esc(source_domain(source))}</span>'
    info += '<div class="source-details">' + "".join(details) + "</div>"
    info += (
        '<span class="source-link-label">Abrir fonte original ↗</span>'
        if source
        else '<span class="source-link-label">Gravação própria · sem fonte externa</span>'
    )
    info += "</div>"
    if source:
        return (
            f'<a class="source-link-card" href="{esc(source)}" target="_blank" rel="noopener noreferrer">'
            f"{image}{info}</a>"
        )
    return f'<div class="source-link-card">{image}{info}</div>'


def script_bubble(narration, esc):
    if not narration:
        return ""
    return (
        '<div class="caption-content review-script"><span class="script-label">Fala do roteiro</span>'
        f'<blockquote tabindex="0" role="region" aria-label="Fala do roteiro">“{esc(narration)}”</blockquote></div>'
    )


def format_seconds(value):
    """Seconds as a short pt-BR label: 7 → "7,0 s", 7.417 → "7,4 s"."""
    return f"{value:.1f}".replace(".", ",") + " s"


def cut_label(candidate):
    """Where the cut sits in the source: 'corte 0:59.0–1:05.0 de 2:02.4'."""
    from .media import clock

    seg = candidate["segment"]
    if seg["start_s"] is None:
        return "corte a definir"
    text = f"corte {clock(seg['start_s'])}–{clock(seg['end_s'])}"
    duration = candidate.get("media", {}).get("duration_s")
    if duration:
        text += f" de {clock(duration)}"
    return text


def contact_sheet_figure(candidate, sheet, esc):
    """Inline contact sheet with a per-cell time legend when ffmpeg drew no labels."""
    preview = candidate["preview"]
    times = preview.get("frame_times_s") or []
    grid = preview.get("sheet_grid") or []
    caption = f"Os quadros do trecho ({len(times)})" if times else "Os quadros do trecho"
    if len(grid) == 2:  # noqa: PLR2004 - `grid` is [columns, rows]
        caption += f" · grade {grid[0]}×{grid[1]}"
    caption += " · " + cut_label(candidate)
    legend = ""
    if times and not preview.get("sheet_labels"):
        cells = " · ".join(f"{i + 1} = {format_seconds(t)}" for i, t in enumerate(times))
        legend = f'<p class="sheet-legend">{esc(cells)}</p>'
    return (
        f'<figure class="contact-sheet"><a href="{esc(sheet)}" target="_blank" rel="noopener">'
        f'<img src="{esc(sheet)}" alt="Os quadros do trecho" loading="lazy"></a>'
        f"<figcaption>{esc(caption)} · abrir em tamanho real</figcaption>{legend}</figure>"
    )


def _render_credits_header():
    """Frontmatter e título de credits.md, com a data local de hoje."""
    today = date.today().isoformat()  # noqa: DTZ011 - local date; tz-aware would shift day near midnight
    return [
        "---",
        "type: credits",
        "status: current",
        "created: " + today,
        "updated: " + today,
        "tags: [get-brolls, credits]",
        "---",
        "",
        "# Créditos da coleta",
        "",
    ]


def _render_credit_lines(c, out):
    """Linhas de créditos deste item para credits.md, quando há arquivo coletado."""
    # `one_line`: nenhum valor do candidato quebra a linha e forja outro campo.
    from .delivery_render import evidence_line, inert, plugin_label, source_label

    plugin = plugin_label(c)
    return [
        f"## {one_line(c['id'])}",
        f"- Arquivo: {one_line(out)}",
        # Fonte de plugin: o título do arquivo na fonte (ex.: nome do arquivo da
        # pasta local) entra também — built-in segue sem esta linha.
        *([f"- Título na fonte: {inert(c.get('title') or 'não informado', plugin)}"] if plugin else []),
        f"- Fonte: {one_line(source_label(c, plugin))}",
        f"- Autor: {inert(c['creator'].get('name') or 'não informado', plugin)}",
        f"- Licença: {inert(c['rights'].get('license_name') or 'ver evidência', plugin)}",
        f"- Licença URL: {inert(c['rights'].get('license_url') or 'não informada', plugin)}",
        f"- Evidência: {evidence_line(c['rights']['evidence'], plugin)}",
        "",
    ]


def _person_in_scene(c):
    """O quadro da pessoa que entra na cena montada, ou None.

    Uma composição pronta (`full`) já traz a pessoa na imagem, e sem prévia local não
    há B-roll para montar: nesses casos o quadro fica só como contexto.
    """
    if c["preview"].get("scope") == "full" or not c["preview"].get("poster_path"):
        return None
    return safe_preview_url(c["preview"].get("context_path"))


def _render_item_content(c, esc):
    """HTML do painel deste item: fala, fonte com o contact sheet e, embaixo, a decisão."""
    p = safe_preview_url(c["preview"].get("poster_path") or c["preview"].get("poster_url"))
    sheet = safe_preview_url(c["preview"].get("contact_sheet_path"))
    source = safe_preview_url(c["source_url"])
    context = safe_preview_url(c["preview"].get("context_path"))
    content = source_card(c, source, sheet, p, esc)
    if context and not _person_in_scene(c):
        content += (
            f'<figure class="context-still"><img src="{esc(context)}" alt="Print da pessoa '
            'para contexto" loading="lazy"><figcaption>Você em cena (contexto)</figcaption></figure>'
        )
    if sheet:
        content += contact_sheet_figure(c, sheet, esc)
    if c["preview"].get("warning"):
        content += f'<p role="status">{esc(c["preview"]["warning"])}</p>'
    if not c.get("local_path"):
        content += (
            '<p class="source-note">Aqui só tenho a imagem da fonte: pra gerar o movimento '
            "eu precisaria do arquivo original no seu computador.</p>"
        )
    # A decisão fica por último: o `review.js` a prende no pé da tela, sempre à mão.
    return (
        script_bubble(c.get("narration"), esc)
        + f'<section class="review-source"><h2>Fonte coletada</h2>{content}</section>'
        + REVIEW_PANEL
    )


def _render_item_record(c, source, p, context):
    """Registro (`records[]`) deste item para o Storyboard: estado de revisão incluso."""
    return {
        "id": c["id"],
        "signature": signature(c),
        "state": "pending",
        "title": c["title"],
        "segment": c["segment"],
        "asset_type": c.get("asset_type", "video"),
        "captured_at": c.get("captured_at"),
        "source": source,
        "narration": c.get("narration"),
        "collection_reason": c.get("match", {}).get("reason"),
        "creator": c.get("creator", {}).get("name"),
        "poster": p,
        "context_poster": context,
        "review": (
            {**c.get("review", {}), "state": "approved"}
            if c["approval"]["status"] == "approved" and c["approval"].get("signature") == signature(c)
            else {
                **c.get("review", {}),
                "state": c.get("review", {}).get("state", "pending")
                if c.get("review", {}).get("signature") == signature(c)
                else "pending",
            }
        ),
        "reviewEpoch": review_epoch(c),
    }


def _render_item(c, esc):
    """Registro, item do storyboard e linhas de créditos (se houver arquivo) de um candidato."""
    p = safe_preview_url(c["preview"].get("poster_path") or c["preview"].get("poster_url"))
    out = safe_preview_url(c["output"]["path"])
    gif = safe_preview_url(c["preview"].get("gif_path"))
    source = safe_preview_url(c["source_url"])
    has_preview = bool(c["preview"].get("poster_path"))
    context = safe_preview_url(c["preview"].get("context_path"))
    content = _render_item_content(c, esc)
    record = _render_item_record(c, source, p, context)
    story_item = {
        "title": c["title"],
        "content": content,
        "presenter": p,
        "person": _person_in_scene(c),
        "presenterLabel": "Trecho do vídeo" if has_preview else "Imagem da fonte · sem prévia em movimento",
        "no_preview": not has_preview,
        "gif": gif,
        "poster": None,
        "time": segment_label(c),
        "status": c["state"],
        # A fala já está no painel de material como balão; nada a repetir.
        "narration": None,
    }
    credit_lines = _render_credit_lines(c, out) if out else []
    return record, story_item, credit_lines


# Layout 1 guarda o clipe final em `broll/`, fora de `brolls/`: a página aberta direto
# do disco não alcança essa pasta, e só `serve` sabe achar o clipe pelo caminho lógico.
FILE_NOTICE = (
    '<div id="gb-file-notice" hidden style="position:sticky;top:0;z-index:9;padding:10px 16px;'
    'background:#fff3cd;color:#3d2c00;font:14px/1.4 system-ui,sans-serif;border-bottom:1px solid #e0c36b">'
    "Este Storyboard é de um projeto com <code>project.json</code> (layout 1), que guarda os clipes finais "
    "em <code>broll/</code>: aberto direto do disco, eles não aparecem. Abra pelo <code>serve</code> do getbrolls."
    "</div>"
    '<script>if (location.protocol === "file:") '
    'document.getElementById("gb-file-notice").hidden = false;</script>'
)


def _with_file_notice(page, ledger):
    """A página do layout 1 avisa, quando aberta por `file://`, que precisa do `serve`; a do 0 fica igual."""
    from . import layout

    if layout.info(ledger.root.parent).version != 1:
        return page
    head, sep, rest = page.partition("<body")
    if not sep:
        return page.replace("</body>", FILE_NOTICE + "</body>", 1)
    tag_end = rest.find(">")
    if tag_end < 0:
        return page
    return head + sep + rest[: tag_end + 1] + FILE_NOTICE + rest[tag_end + 1 :]


def render(ledger):
    """Regenera review.html e credits.md a partir do manifesto; devolve o caminho de review.html."""
    records = []
    story_items = []
    credits_lines = _render_credits_header()

    def esc(s):
        return html.escape(str(s or ""))

    for c in ledger.data["items"]:
        record, story_item, credit_lines = _render_item(c, esc)
        records.append(record)
        story_items.append(story_item)
        credits_lines += credit_lines
    from .ledger import atomic_write
    from .review import enhance
    from .storyboard import render_page

    page = enhance(render_page(story_items), ledger, records)
    atomic_write(ledger.root / "review.html", _with_file_notice(page, ledger))
    atomic_write(ledger.root / "credits.md", "\n".join(credits_lines))
    return str(ledger.root / "review.html")
