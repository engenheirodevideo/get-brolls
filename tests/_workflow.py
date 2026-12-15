"""Leitura mínima dos workflows do GitHub Actions deste repositório, sem dependência de YAML.

Cobre só o formato que `.github/workflows/*.yml` usa: jobs com 2 espaços, `steps:` com 4,
cada passo aberto por `      - ` e as chaves dele com 8; `run: |` em bloco literal e
`env:`/`with:` como mapas de uma linha por chave. O suficiente para os testes lerem os
passos e executarem os blocos `run:` como o runner faria.
"""

import re
from dataclasses import dataclass, field
from pathlib import Path

_JOB = re.compile(r"^  ([A-Za-z0-9_-]+):\s*$")
_STEP = re.compile(r"^      - (.*)$")
_KEY = re.compile(r"^([A-Za-z0-9_-]+):\s?(.*)$")
_STEP_KEY_INDENT = " " * 8
_BLOCK_INDENT = " " * 10


@dataclass
class Step:
    """Um passo de job: nome, Action usada, `env`, `with` e o script de `run`."""

    name: str = ""
    uses: str = ""
    run: str = ""
    env: dict[str, str] = field(default_factory=dict)
    with_: dict[str, str] = field(default_factory=dict)
    keys: dict[str, str] = field(default_factory=dict)


def _scalar(value: str) -> str:
    value = value.strip()
    if not value.startswith(("'", '"')):
        value = re.sub(r"\s+#.*$", "", value)  # comentário no fim da linha, como o da versão da Action
    if len(value) > 1 and value[0] == value[-1] and value[0] in "'\"":
        return value[1:-1]
    return value


def _job_bodies(text: str) -> dict[str, list[str]]:
    lines = text.splitlines()
    start = next(index for index, line in enumerate(lines) if line.rstrip() == "jobs:")
    bodies: dict[str, list[str]] = {}
    current: list[str] | None = None
    for line in lines[start + 1 :]:
        job = _JOB.match(line)
        if job:
            current = bodies.setdefault(job.group(1), [])
        elif line and not line.startswith(" "):
            break
        elif current is not None:
            current.append(line)
    return bodies


def _step_chunks(body: list[str]) -> list[list[str]]:
    chunks: list[list[str]] = []
    for line in body:
        opened = _STEP.match(line)
        if opened:
            chunks.append([_STEP_KEY_INDENT + opened.group(1)])
        elif chunks and (not line.strip() or line.startswith(_STEP_KEY_INDENT)):
            chunks[-1].append(line)
    return chunks


def _parse_step(chunk: list[str]) -> Step:
    step = Step()
    index = 0
    while index < len(chunk):
        line = chunk[index]
        index += 1
        if not line.startswith(_STEP_KEY_INDENT) or line.startswith(_STEP_KEY_INDENT + " "):
            continue
        found = _KEY.match(line[len(_STEP_KEY_INDENT) :])
        if not found:
            continue
        key, value = found.group(1), found.group(2)
        nested: list[str] = []
        while index < len(chunk) and (not chunk[index].strip() or chunk[index].startswith(_BLOCK_INDENT)):
            nested.append(chunk[index])
            index += 1
        if key == "run":
            block = [line[len(_BLOCK_INDENT) :] for line in nested]
            step.run = "\n".join(block).strip("\n") + "\n" if value.strip() == "|" else _scalar(value) + "\n"
        elif key in {"env", "with"}:
            mapping = {}
            for item in nested:
                pair = _KEY.match(item.strip())
                if pair:
                    mapping[pair.group(1)] = _scalar(pair.group(2))
            if key == "env":
                step.env = mapping
            else:
                step.with_ = mapping
        else:
            step.keys[key] = _scalar(value)
    step.name = step.keys.get("name", "")
    step.uses = step.keys.get("uses", "")
    return step


def workflow_steps(path: Path) -> dict[str, list[Step]]:
    """Passos de cada job do workflow, na ordem do arquivo."""
    text = path.read_text(encoding="utf-8")
    return {job: [_parse_step(chunk) for chunk in _step_chunks(body)] for job, body in _job_bodies(text).items()}
