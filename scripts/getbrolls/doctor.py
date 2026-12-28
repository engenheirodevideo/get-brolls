"""`doctor`: the full report (executables, social engine, plugins, venv and installation) and the dispatch of
`providers`/`doctor`. The probing and the verdict come from `readiness`."""

import sys

from . import __version__, effects, install_report, labels, logs, venv_check
from .readiness import (
    INSTALLER,
    doctor_contact_sheet,
    doctor_plugin_problems,
    doctor_resolved,
    doctor_summary,
    python_problem,
    readiness_probe,
)


def _doctor_plugin_inventory(result, summary):
    """Put the real status/reason from the registry over the plugin inventory of `doctor`."""
    from getbrolls.sdk import loader as sdk_loader
    from getbrolls.sdk import requirements
    from getbrolls.sdk.marketplace_install import plugin_origins
    from getbrolls.sdk.registry import get_registry

    try:
        origins = plugin_origins()
        installed = [
            {**row, "requires": requirements.report(manifest)} if manifest is not None else row
            for row, _folder, manifest in sdk_loader.entries()
        ]
    except (ValueError, OSError) as exc:
        # Invalid content brings the hint to fix it; a file that cannot be read (a folder, no permission)
        # comes out as I/O, without telling the person to delete it. The report goes on in both cases.
        from getbrolls.sdk.marketplace import portable_text

        result["plugins_error"] = portable_text(labels.os_message(exc) if isinstance(exc, OSError) else exc)
        return
    installed = [{**row, "origin": origins.get(row["id"])} for row in installed]
    if not installed:
        return
    # `loader.inventory()` only reads the manifest and the pin (preload: it never runs
    # code). `get_registry().plugins` shows the real load
    # (it already ran, because `providers.capabilities()` above builds the registry
    # first): status/reason are overlaid, matched by id, without losing any folder
    # that the inventory saw.
    loaded = get_registry().plugins
    result["plugins"] = [
        {**row, "status": loaded[row["id"]]["status"], "reason": loaded[row["id"]]["reason"]}
        if row["id"] in loaded
        else row
        for row in installed
    ]
    problems = doctor_plugin_problems(result["plugins"])
    if problems:
        summary["plugins"] = problems
    # Only informs: a missing requirement does not change `ready` (the plugin loads anyway).
    lacking = requirements.missing_summary(result["plugins"])
    if lacking:
        summary["plugins_requires"] = lacking


def _doctor_marketplaces(result):
    """Pinned marketplaces (name, commit, plugins, allowed), only when there are any; no network."""
    from getbrolls.sdk import marketplace

    try:
        rows = marketplace.summary()
    except (ValueError, OSError) as exc:
        # A `marketplaces.json` that cannot be read (folder, FIFO, no permission) comes out as I/O, with no "delete it".
        result["marketplaces_error"] = marketplace.portable_text(
            labels.os_message(exc) if isinstance(exc, OSError) else exc
        )
        return
    if rows:
        result["marketplaces"] = rows


def _warn_old_env_names() -> None:
    """One `OLD_SHAPE` with the `GETBROLLS_X` of the environment that 2.6 no longer reads (only `doctor` warns)."""
    old_names = install_report.old_env_names()
    if old_names:
        from getbrolls import renamed

        renamed.old_shape(
            "The set of variables " + ", ".join(old_names) + " in the environment",
            "Replace each GETBROLLS_X with GB_X (only GETBROLLS_CACHE_DIR, from 2.5, is still valid).",
        )


def _doctor_proxy(install):
    """`install.proxy` only with a proxy variable in the environment (without a proxy, `doctor` is as before)."""
    from getbrolls import http

    install.update(http.proxy_install_entry())


def _doctor_venv(result):
    """The venv in use against the pins, in the `summary` and `ready` of `doctor`: new code on an old venv does not
    pass as "ok". The `venv` block only appears with a venv in use (not with a yt-dlp pinned by GB_YTDLP_PATH)."""
    summary = result["summary"]
    venv = venv_check.venv_report()
    missing = venv_check.missing_entries(venv, INSTALLER)
    summary["missing"] += missing
    result["ready"] = not summary["missing"]
    if venv["status"] == "ok":
        summary["ok"] = sorted([*summary["ok"], "venv"])
    if missing:
        summary["do"] = missing[0]["fix"]
    if venv["path"] is not None:
        result["venv"] = venv


def _doctor_python(result):
    """A Python that `setup` refuses is the first item, and the next step: no other fix can be made before this one."""
    python = python_problem()
    if python:
        result["summary"]["missing"].insert(0, python)
        result["summary"]["do"] = python["fix"]
        result["ready"] = False


def _doctor_report(config, providers_result, live, env_flag=None):
    """Build the full `doctor` report: executables, social engine, plugins and installation."""
    from getbrolls import profile

    overrides, pin_problems, social, executables, problems = readiness_probe()
    install = install_report.install_report(env_flag)
    _warn_old_env_names()
    # Where the installation's app log is written (the first command that changes the installation creates the file).
    install["app_log"] = str(logs.home_log_path())
    # The key of the `event=op` hashes (`$GB_HOME/.log-salt`): `missing` until the first line that uses it.
    install["log_salt"] = effects.salt_state()
    # Only with a proxy variable in the environment: `curl`/`yt-dlp` use it; the internal transport and browser do not.
    _doctor_proxy(install)
    install["profile"] = profile.report()
    # The personal folder in effect and where it came from (`env`, `env_file`, `profile` or `default`).
    install["gb_home_source"] = install["profile"]["values"]["home"]["source"]
    if social.get("problem"):
        problems["yt-dlp"] = social["problem"]
    summary = doctor_summary(
        executables, pin_problems, install.get("data_missing") or (), install.get("data_unreadable") or (), problems
    )
    summary["missing"] += profile.doctor_problems(profile.current())
    sheet = doctor_contact_sheet(executables.get("ffmpeg"))
    summary["optional"] += sheet["optional"]
    result = {
        # Verdict first: the JSON is still complete right below it. `ready` decides the
        # exit code (4 when something required is missing; see `cli.result_exit`).
        "summary": summary,
        "ready": not summary["missing"],
        "contact_sheet": sheet["status"],
        "get_brolls": __version__,
        "preview": config,
        "python": sys.version.split()[0],
        "tool_paths": overrides,
        "executables": executables,
        "resolved": doctor_resolved(overrides),
        "providers": providers_result,
        "social": social,
        "install": install,
    }
    _doctor_venv(result)
    _doctor_python(result)
    _doctor_plugin_inventory(result, summary)
    _doctor_marketplaces(result)
    if live:
        from getbrolls.health import live_checks

        result["live"] = live_checks()
    return result


def _execute_providers_or_doctor(args, config):
    """`providers`/`doctor`: the capabilities of the sources and, for `doctor`, the full diagnosis."""
    from getbrolls import providers

    result = providers.capabilities()
    if args.command != "doctor":
        return result
    return _doctor_report(config, result, args.live, getattr(args, "env_file", None))
