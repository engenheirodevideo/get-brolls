"""Minimal reader of this repository's GitHub Actions workflows, with no YAML dependency.

It covers only the format that `.github/workflows/*.yml` uses: jobs with 2 spaces, `steps:` with 4,
each step opened by `      - ` and its keys with 8; `run: |` as a literal block and
`env:`/`with:` as maps with one line per key. Enough for the tests to read the
steps and run the `run:` blocks as the runner would.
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
    """One step of a job: name, Action used, `env`, `with` and the `run` script."""

    name: str = ""
    uses: str = ""
    run: str = ""
    env: dict[str, str] = field(default_factory=dict)
    with_: dict[str, str] = field(default_factory=dict)
    keys: dict[str, str] = field(default_factory=dict)


def _scalar(value: str) -> str:
    value = value.strip()
    if not value.startswith(("'", '"')):
        value = re.sub(r"\s+#.*$", "", value)  # comment at the end of the line, like the one with the Action version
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
    """Steps of each job of the workflow, in file order."""
    text = path.read_text(encoding="utf-8")
    return {job: [_parse_step(chunk) for chunk in _step_chunks(body)] for job, body in _job_bodies(text).items()}


def job_text(path: Path, job: str) -> str:
    """The text of one job, without its name."""
    return "\n".join(_job_bodies(path.read_text(encoding="utf-8"))[job]) + "\n"


def job_map(path: Path, job: str, key: str) -> dict[str, str]:
    """A map of the job itself (`permissions`, `outputs`, `env`), without comments; empty when the job has none."""
    found = re.search(rf"(?m)^    {key}:\n((?:      .*\n)+)", job_text(path, job))
    lines = found.group(1).splitlines() if found else []
    pairs = (_KEY.match(line.strip()) for line in lines if not line.strip().startswith("#"))
    return {pair.group(1): _scalar(pair.group(2)) for pair in pairs if pair}


def carry_artifact(step: Step, runner_temp: Path, store: Path) -> None:
    """What `upload-artifact` and `download-artifact` do between two jobs, with `store` as the artifacts of the run."""
    path = Path(step.with_["path"].replace("${{ runner.temp }}", str(runner_temp)))
    folder = store / step.with_["name"]
    if step.uses.startswith("actions/upload-artifact@"):
        folder.mkdir(parents=True, exist_ok=True)
        for old in folder.iterdir():
            old.unlink()
        files = sorted(path.parent.glob(path.name))
        assert files, f"no file matches {path}"
        for file in files:
            (folder / file.name).write_bytes(file.read_bytes())
    elif step.uses.startswith("actions/download-artifact@"):
        path.mkdir(parents=True, exist_ok=True)
        for file in folder.iterdir():
            (path / file.name).write_bytes(file.read_bytes())
