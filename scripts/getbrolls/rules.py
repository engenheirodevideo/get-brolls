"""User-editable, local declarative rules. No YAML dependency or code evaluation."""

# pylint: disable=missing-function-docstring,cyclic-import
# Legado: ocorrências pré-existentes em `domain_matches`, `allowed` e
# `format_report` (corpo idêntico ao código anterior à 2.6.0). O ciclo
# (getbrolls.queue <-> getbrolls.rules) já existia antes da 2.6.0: quem quebra
# o ciclo em tempo de execução é o import tardio em `queue.report`.

import json
import logging
import os
import re
from pathlib import Path
from urllib.parse import urlsplit

from . import _paths, effects, labels, logs, versioning, vocab
from .brief import read_json_block
from .errors import PrerequisiteError
from .models import invalidate_approval
from .queue import validate_pacing_block

TYPES = {"video", "image", "news_screenshot", "web_screenshot"}

log = logs.get("rules")


def read_rules_block(path):
    """Único bloco ```json de um RULES.md, já validado como objeto."""
    return read_json_block(
        path,
        missing=(
            "RULES.md must have exactly one ```json block. Delete the extra blocks, "
            "or rename the file and run `init-rules --project PROJECT` to create a clean one."
        ),
        syntax=(
            "The json block in RULES.md has a typing mistake (an extra comma or quote). "
            "Fix it, or rename the file and run `init-rules --project PROJECT` to create a clean one."
        ),
        not_object=(
            "The json block in RULES.md must be an object in braces. "
            "Fix it, or rename the file and run `init-rules --project PROJECT` to create a clean one."
        ),
    )


# A camada global é conveniência editorial: ela nunca fala por uma pessoa. Quem
# assina a responsabilidade é sempre o projeto em que o vídeo está sendo feito.
NEVER_INHERITED = ("copyright",)


def home_dir():
    """Pasta pessoal da skill; `GB_HOME` existe para os testes não tocarem a real."""
    return _paths.gb_home()


def _merge(base, extra):
    """Listas unem (sem repetir, na ordem do mais geral ao mais específico)."""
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
    """Tira de uma camada de fora do projeto o que só o projeto pode dizer; `shown` nomeia a camada
    no aviso: a marca do RULES.md global, ou o `GB_RULES_FILE` como a pessoa o escreveu."""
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
    """Camadas na ordem geral → específica, com os avisos do que foi ignorado."""
    layers, warnings = [], []
    project_path = Path(project) / "RULES.md"
    template_base = not _paths.strict_exists(project_path)
    if template_base:
        # Sem arquivo no projeto, o modelo da skill é só o piso: quem está por cima
        # (global, GB_RULES_FILE) continua valendo mais que ele.
        template = _paths.data_path("docs", "RULES.md")
        layers.append((template, read_rules_block(template)))
        project_path = None
    global_path = home_dir() / "RULES.md"
    if _paths.strict_exists(global_path):
        # Uma camada global corrompida some, mas as restrições dela (blocked_domains,
        # asset_types...) somem junto — a pessoa continua achando que valem. Falha
        # travada: melhor parar o comando do que deixar de aplicar uma regra de
        # segurança sem avisar. Só o arquivo FALTANDO é inofensivo (o piso da skill
        # cobre isso); um arquivo presente e ilegível não pode ser tratado como ausente.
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
        middle = Path(middle)
        if not _paths.strict_exists(middle):
            raise ValueError(
                "GB_RULES_FILE points to a file that does not exist. Fix the path, "
                "or delete the variable to use the RULES.md in the project folder."
            )
        # GB_RULES_FILE também é de fora do projeto: não pode assinar por ninguém.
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
    """Nomes de fonte com busca habilitada, entre as carregadas no registro do SDK."""
    from .sdk.registry import get_registry

    reg = get_registry()
    return {
        n
        for n in reg.provider_names()
        if reg.provider(n).capabilities.search  # type: ignore[union-attr] - name veio de provider_names()
    }


def _declared_by_plugin(name):
    """Linha de status do plugin instalado que declara `name` em
    `contributes.providers`, ou `None`. `searchable_providers()` já tocou
    `get_registry()` logo acima, então este lookup só lê o que já foi montado —
    nunca executa código de plugin por conta própria."""
    from .sdk import loader

    return loader.declared_by(name)


def _merge_layers(layers):
    """Funde as camadas de RULES.md em um único dict, registrando a origem de cada chave."""
    r, sources = {}, {}
    for path, data in layers:
        for key, value in data.items():
            r[key] = _merge(r[key], value) if key in r else value
            sources[key] = str(path)
    return r, sources


def _schemas():
    from .sdk import schemas  # tardio: o sdk importa `rules` (home_dir)

    return schemas


def _validate_version(r):
    """Normaliza `version` do RULES.md: ausente vale 1; versão mais nova que a do schema sai com a frase padrão.

    `schema_version` não é sinônimo: é uma chave como outra
    qualquer, que o getbrolls ignora, como a 2.5 fazia.
    """
    declared = {versioning.FIELD: r["version"]} if "version" in r else {}
    r["version"] = versioning.read_version(
        declared,
        "RULES.md",
        _schemas().version("rules_block"),
        invalid='In RULES.md, "version" must be the number 1. Fix that line.',
    )


def _validate_schema(r):
    """Confere as regras fundidas contra `schemas/rules_block.schema.json`, depois das conferências acima."""
    from .sdk import jsonschema  # tardio: o sdk importa `rules` (home_dir)

    problems = jsonschema.errors(r, _schemas().load("rules_block"))
    if problems:
        raise ValueError("In RULES.md, the json block does not match the format: " + "; ".join(problems[:3]) + ".")


def _validate_asset_types(r):
    """Exige `asset_types` como lista não vazia de tipos conhecidos."""
    if (
        not isinstance(r.get("asset_types"), list)
        or not r["asset_types"]
        or any(not isinstance(t, str) or t not in TYPES for t in r["asset_types"])
    ):
        raise ValueError(
            'In RULES.md, "asset_types" must be a list with at least one of these: ' + ", ".join(sorted(TYPES)) + "."
        )


def _validate_video_format(r):
    """Exige `video_format` em um dos três valores aceitos."""
    if r.get("video_format") not in vocab.FORMATS:
        raise ValueError('In RULES.md, "video_format" must be "native", "reels" or "horizontal".')


def _effective_preferred_providers(intent, v, providers, warnings):
    """Filtra `preferred_providers[intent]`, avisando (sem quebrar) fontes de plugin suspenso."""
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
        # Fonte de um plugin instalado, só não carregada agora (falhou, está
        # suspensa etc.): tirar da lista efetiva com aviso, não quebrar toda busca
        # do projeto por causa de um plugin que vai voltar a carregar. Nome que
        # nenhum plugin instalado declara continua sendo erro de verdade.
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
    """Valida e filtra `preferred_providers.literal`/`.illustrative` contra as fontes carregáveis."""
    if not isinstance(r.get("preferred_providers"), dict):
        raise ValueError(  # noqa: TRY004 - contrato da CLI: dado inválido é ValueError (INVALID_DATA)
            'In RULES.md, "preferred_providers" must have the keys "literal" and '
            '"illustrative", each one with a list of sources.'
        )
    for intent in ("literal", "illustrative"):
        v = r["preferred_providers"].get(intent)
        r["preferred_providers"][intent] = _effective_preferred_providers(intent, v, providers, warnings)


def _validate_domains(r):
    """Exige `preferred_domains`/`blocked_domains` como listas de domínios em minúsculas."""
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
    """Exige `editorial_rules` como lista de frases."""
    if not isinstance(r.get("editorial_rules"), list) or any(not isinstance(v, str) for v in r["editorial_rules"]):
        raise ValueError('In RULES.md, "editorial_rules" must be a list of sentences in quotes.')


def _validate_copyright(r):
    """Valida o bloco `copyright`, incluindo os campos exigidos no modo `user_declaration`."""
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
    """Valida o bloco `browser` (viewport, full_page e as quatro dimensões)."""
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
        if type(value) is not int or not 240 <= value <= 3840:  # noqa: PLR2004 - ints do msg abaixo
            raise ValueError("In RULES.md, " + key + " must be a whole number between 240 and 3840.")


def load_rules(project):
    """Lê, funde e valida RULES.md (mais overrides), devolvendo o dict pronto para uso."""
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
    # Aditivo: `sources` diz de que arquivo veio cada campo e `rules_warnings` o que
    # foi ignorado pelo caminho. Nenhum consumidor existente lê essas duas chaves.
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
    """True quando ninguém escolheu o formato: sem RULES.md no projeto e `video_format` do modelo da skill.

    Aí o `aspecto` do ROTEIRO.md é a única escolha que a pessoa fez; o `check` não trava nele.
    """
    project_file = Path(project) / "RULES.md"
    if _paths.strict_lexists(project_file):
        return False
    return (rules or {}).get("sources", {}).get("video_format") == str(_template_path())


def seed_project_rules(project, video_format):
    """Cria o RULES.md do projeto a partir do modelo, com `video_format` do roteiro; None quando não precisa.

    Nunca sobrescreve: com RULES.md no projeto (até link quebrado), não faz nada. Também
    não cria quando as camadas em vigor (global, GB_RULES_FILE) já dão esse formato.
    É o mesmo arquivo que `init-rules --format <formato>` gravaria.
    """
    dest = Path(project) / "RULES.md"
    if _paths.strict_lexists(dest):
        return None
    try:
        if load_rules(project).get("video_format") == video_format:
            return None
    except (ValueError, OSError):
        return None  # camada externa quebrada: o `check` mostra o erro, aqui não se cria nada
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


def allowed(c, rules):
    if c.get("asset_type", "video") not in rules["asset_types"]:
        logs.event(
            log,
            logging.INFO,
            "rule_block",
            candidate=c.get("id"),
            rule="asset_type",
            provider=c.get("provider"),
            host=_host(c.get("source_url")),
        )
        return False
    if domain_matches(c.get("source_url"), rules["blocked_domains"]):
        logs.event(
            log,
            logging.INFO,
            "rule_block",
            candidate=c.get("id"),
            rule="blocked_domain",
            provider=c.get("provider"),
            host=_host(c.get("source_url")),
        )
        return False
    return True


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
    """Alinha o formato-alvo dos itens às regras em vigor.

    Quando a mudança apagaria decisões humanas já dadas, para antes de tocar em
    qualquer item e nomeia quem seria atingido: a pessoa decide se aceita revisar
    tudo de novo (`--confirm-format-change`) ou se prefere voltar o formato.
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
            # Uma rejeição é decisão humana sobre o material, não sobre o formato:
            # o item só passa a mirar o formato novo. Nada foi invalidado, então
            # também não há evento `format_invalidation`.
            c["format"] = new
            changed.append(c)
        elif old != new["target"]:
            invalidate_approval(c, bump_revision=True)
            c["format"] = new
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
