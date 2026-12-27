"""O que o `doctor` e o `setup --check` sondam: executáveis obrigatórios e opcionais, pins, dados da instalação
e o veredito humano. A sondagem é uma só (`readiness_probe`), para o `ready` dos dois bater."""

# pylint: disable=fixme
# `fixme` é o comentário "Todo executável..." (não é um TODO de verdade, é o nome da variável).

import os
import re
import shutil
import subprocess
from pathlib import Path

from . import _paths, effects, venv_state
from .bootstrap_messages import MIN_NODE_MAJOR, NODE_TOO_OLD, STEP_TIMEOUT_S
from .bootstrap_steps import _install_env
from .errors import DataRootError

# Raiz real da skill/plugin: o comando sugerido não pode depender da pasta atual.
INSTALLER = _paths.installer_hint()
# O que fazer quando os arquivos de dados existem mas não abrem: nenhum reinstalar resolve.
DATA_PERMISSION_FIX = "Check the permissions of the getbrolls data folder (`install.data_root`) and try again."
SYSTEM_TOOLS = "install it with the package manager of your system; see docs/GUIDE.md#installation"

# Executável obrigatório → (comando que resolve, impacto real da ausência).
REQUIRED_EXECUTABLES = {
    "ffmpeg": (SYSTEM_TOOLS, "Preview, cut and verification are not available without it"),
    "ffprobe": (SYSTEM_TOOLS, "Preview, cut and verification are not available without it"),
    "curl": (SYSTEM_TOOLS, "The download of the Instagram CDN pairs is not available without it"),
    "node": (SYSTEM_TOOLS, "The Playwright CLI and the EJS runtime of yt-dlp are not available without it"),
    "npx": (SYSTEM_TOOLS, "The Playwright CLI cannot be installed or run without it"),
    "yt-dlp": (INSTALLER, "YouTube and TikTok are not available without it"),
    "playwright-cli": (INSTALLER, "Instagram is not available without it"),
}

# Ausência esperada em parte dos ambientes: não bloqueia o fluxo principal.
OPTIONAL_EXECUTABLES = {
    "deno": "Alternative to Node for the EJS runtime only",
    "bash": "Only for the optional YouTube helpers; the CLI does not depend on it",
}

OPTIONAL_KEYS = {
    "PEXELS_API_KEY": "Pexels search is off; set the key in the environment or in .env",
    "PIXABAY_API_KEY": "Pixabay search is off; set the key in the environment or in .env",
}


# Todo executável que o doctor sonda: obrigatórios mais opcionais, sem duplicar.
PROBED_EXECUTABLES = tuple(sorted(set(REQUIRED_EXECUTABLES) | set(OPTIONAL_EXECUTABLES)))


def doctor_overrides():
    """Pins válidos e pins inválidos: um pin quebrado não derruba o diagnóstico."""
    from getbrolls.config import PATH_KEYS, pin_override

    active = {}
    problems = []
    for key in PATH_KEYS:
        try:
            val = pin_override(key)
        except ValueError as exc:
            problems.append({"item": key, "fix": INSTALLER, "note": str(exc)})
            continue
        if val:
            active[key] = str(val)
    return active, problems


def doctor_resolved(overrides):
    """Executável absoluto realmente usado por ferramenta, ou None quando ausente."""
    from getbrolls.config import TOOL_PATH_KEYS

    resolved = {}
    for name in PROBED_EXECUTABLES:
        if name == "yt-dlp":
            # O que `social.command()` usaria (pin, venv, PATH), nunca o PATH na frente da venv.
            from .social import ytdlp_in_use

            try:
                found = ytdlp_in_use()[0]
            except ValueError:
                found = None
            resolved[name] = str(Path(found).resolve()) if found else None
            continue
        found = overrides.get(TOOL_PATH_KEYS.get(name) or "") or shutil.which(name)
        if not found and name == "playwright-cli":
            found = _local_playwright()
        resolved[name] = str(Path(found).resolve()) if found else None
    return resolved


def data_fix():
    """Como repor os arquivos de dados, em texto: a cópia da tag no checkout (o instalador não repõe arquivo do
    repositório), reinstalar no pacote."""
    return _paths.CHECKOUT_RESTORE if _paths.origin() == "checkout" else _paths.REINSTALL_HINT + "."


def data_commands():
    """O comando que repõe os arquivos de dados, executável como está; no checkout a escolha é da pessoa (clonar de
    novo ou reinstalar o plugin) e fica só no texto de `data_fix`."""
    return [] if _paths.origin() == "checkout" else [_paths.REINSTALL_COMMAND]


def data_problems():
    """(faltam, sem permissão de leitura) dos arquivos de dados; todos faltam sem a pasta."""
    try:
        return _paths.data_inventory()
    except DataRootError:
        return list(_paths.REQUIRED_DATA), []


def data_problem_notes(missing, unreadable):
    """As frases do `doctor` e do `setup --check` para os dados: o que falta e o que não abre."""
    notes = ["Missing: " + ", ".join(missing)] if missing else []
    return notes + (["No read permission: " + ", ".join(unreadable)] if unreadable else [])


def node_problem(version, ran=True):
    """Por que o Node não serve ao Playwright CLI, ou `None`: a regra única do `setup` (antes de montar a `.tools`),
    do `setup --check` e do `doctor`. `version` é a última linha de `node --version`; `ran` diz se ele saiu 0."""
    match = re.match(r"v?(\d+)\.", version or "") if ran else None
    if match and int(match.group(1)) >= MIN_NODE_MAJOR:
        return None
    return NODE_TOO_OLD.format(major=MIN_NODE_MAJOR, version=version or "unknown")


def _node_version_problem(node):
    """`node_problem` do Node em `node`, rodando `node --version` (sem shell, tempo curto)."""
    try:
        done = effects.run(
            [node, "--version"],
            env=_install_env(),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=STEP_TIMEOUT_S["probe"],
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return node_problem(None, ran=False)
    lines = [line.strip() for line in done.stdout.splitlines() if line.strip()]
    return node_problem(lines[-1] if lines else None, ran=done.returncode == 0)


def readiness_probe():
    """A sondagem que decide o `ready` do `doctor` e do `setup --check`: pins, engine social
    e a presença de cada executável sondado, pela mesma regra nos dois.

    O quinto item é `{executável: motivo}` de quem está no PATH mas não serve (o Node abaixo do mínimo),
    que também sai como ausente em `executables`."""
    from .social import doctor as social_doctor

    # Pin inválido vira item de `missing`, não morte do diagnóstico.
    overrides, pin_problems = doctor_overrides()
    try:
        social = social_doctor()
    except ValueError as exc:
        social = {"engine": "yt-dlp", "installed": False, "error": str(exc)}
    _judge_ytdlp(social)
    executables = _doctor_executables(overrides, social)
    problems = {}
    node = shutil.which("node") if executables.get("node") else None
    if node:
        problem = _node_version_problem(node)
        if problem:
            executables["node"] = False
            problems["node"] = problem
    return overrides, pin_problems, social, executables, problems


def _judge_ytdlp(social):
    """O yt-dlp em uso só conta se funciona: a venv dele importa o `yt_dlp` e, sem venv
    em uso, nenhuma venv gerenciada ficou pela metade (`venv_state.ytdlp_problem`)."""
    problem = venv_state.ytdlp_problem(social.get("source"), social.get("executable"))
    if problem:
        social["installed"] = False
        social["problem"] = problem


def doctor_summary(executables, pins=(), data_missing=(), data_unreadable=(), problems=None):
    """Veredito humano do doctor: o que funciona, o que falta e o que é opcional; `problems` troca a nota de um
    executável que está no PATH mas não serve (ver `readiness_probe`)."""
    problems = problems or {}
    ok = sorted(name for name, present in executables.items() if present)
    missing = [
        {
            "item": name,
            "fix": REQUIRED_EXECUTABLES[name][0],
            "note": problems.get(name) or REQUIRED_EXECUTABLES[name][1],
        }
        for name in sorted(REQUIRED_EXECUTABLES)
        if not executables.get(name)
    ]
    missing += list(pins)
    # Um `item` por linha: o arquivo que falta e o que não abre têm conserto diferente.
    rows = {
        "Missing": ("installation data", data_fix()),
        "No read permission": ("installation data (no permission)", DATA_PERMISSION_FIX),
    }
    for note in data_problem_notes(data_missing, data_unreadable):
        item, fix = rows[note.partition(":")[0]]
        missing.append({"item": item, "fix": fix, "note": note})
    optional = [
        {"item": name, "note": note} for name, note in sorted(OPTIONAL_EXECUTABLES.items()) if not executables.get(name)
    ]
    optional += [{"item": key, "note": note} for key, note in sorted(OPTIONAL_KEYS.items()) if not os.environ.get(key)]
    return {"ok": ok, "missing": missing, "optional": optional}


PLUGIN_PROBLEM_STATUSES = ("failed", "suspended", "invalid", "incompatible")


def doctor_plugin_problems(rows):
    """Uma linha para o `summary` quando algum plugin não carregou: quem lê
    só o veredito vê a falha sem abrir `plugins[]`. `None` quando está tudo certo."""
    broken = [row for row in rows if row.get("status") in PLUGIN_PROBLEM_STATUSES]
    if not broken:
        return None
    names = ", ".join(f"{row['id']} ({row['status']})" for row in broken)
    label = "plugin with a problem" if len(broken) == 1 else "plugins with problems"
    return (
        f"{len(broken)} {label}: {names}. The reason for each one is in plugins[] of this doctor report. "
        "Fix the plugin folder (or reinstall the plugin) and enable it again with plugins --action enable."
    )


def doctor_contact_sheet(ffmpeg_present):
    """Whether the contact sheet can be numbered by ffmpeg (drawtext + TrueType font)."""
    from .media import drawtext_available, find_font

    status = {"drawtext": False, "font": None, "labels": False}
    optional = []
    if not ffmpeg_present:
        return {"status": status, "optional": optional}
    status["drawtext"] = drawtext_available()
    try:
        status["font"] = find_font()
    except ValueError as exc:
        optional.append({"item": "GB_FONT_FILE", "note": str(exc)})
    status["labels"] = bool(status["drawtext"] and status["font"])
    if not status["drawtext"]:
        optional.append(
            {
                "item": "drawtext",
                "note": (
                    "This FFmpeg does not have the drawtext filter (libfreetype), so the contact sheet has no number "
                    "or timecode in the cells; the Storyboard prints the list of frame times. "
                    "Reinstall FFmpeg with freetype (Homebrew: brew reinstall ffmpeg; "
                    "Windows: gyan.dev/BtbN build; Ubuntu: apt install ffmpeg)."
                ),
            }
        )
    elif not status["font"]:
        optional.append(
            {
                "item": "font",
                "note": (
                    "No TrueType font was found to label the contact sheet; install "
                    "DejaVu/Liberation/Arial or set GB_FONT_FILE."
                ),
            }
        )
    return {"status": status, "optional": optional}


def _local_playwright(root=None):
    """Playwright CLI instalado em `.tools`, ou None quando não há um."""
    if root is not None:
        bin_dir = Path(root) / ".tools/node_modules/.bin"
    else:
        bin_dir = _paths.tools_dir().path / "node_modules/.bin"
    for name in ("playwright-cli.cmd", "playwright-cli"):
        # lenient: tool discovery: try the next candidate name
        if (bin_dir / name).is_file():
            return bin_dir / name
    return None


def _doctor_executables(overrides, social):
    """Presença de cada executável sondado: pin, `PATH` ou o runtime da instalação."""
    from getbrolls.config import TOOL_PATH_KEYS

    executables = {
        name: bool(overrides.get(TOOL_PATH_KEYS.get(name) or "") or shutil.which(name)) for name in PROBED_EXECUTABLES
    }
    executables["yt-dlp"] = social["installed"]
    executables["playwright-cli"] = bool(_local_playwright() or shutil.which("playwright-cli"))
    return executables
