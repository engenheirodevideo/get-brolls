"""Official getbrolls bridge to HyperFrames.

Two pure functions: `package` writes the request that goes into the package (the core is the one that writes the
file) and `readback` says what state the project folder is in, from the files that the core's reader listed. Nothing
here touches the disk, the network or a process (`tests/test_official_plugins_purity.py`). In this version the
request is only the LEIA-ME.
"""

LEIA_ME = """# Package for HyperFrames

Paths in this package are relative to this folder. The script was already reviewed by a person: keep the
reviewed lines as they are, and do not publish or render without their approval.
"""


def package(_handoff):
    """The request to the HyperFrames skill, in `hyperframes/LEIA-ME.md`."""
    return {"files": {"hyperframes/LEIA-ME.md": LEIA_ME}, "notes": []}


def readback(view):
    """No file in the project folder: `waiting`; `hyperframes.json` and `index.html`: `project`; otherwise: `broken`."""
    names = {entry["rel"] for entry in view.get("entries", []) if entry.get("kind") == "file"}
    if not names:
        state, problems = "waiting", []
    elif {"hyperframes.json", "index.html"} <= names:
        state, problems = "project", []
    else:
        state, problems = "broken", ["The project folder does not have both hyperframes.json and index.html."]
    return {
        "state": state,
        "artifacts": [],
        "renders": [],
        "scenes": {"total": 0, "seen": None, "method": "count"},
        "problems": problems,
        "env_detail": {},
    }


def register(api):
    """Register the bridge `hyperframes`."""
    api.environment(
        "hyperframes",
        package,
        readback,
        "Bridge to HyperFrames: writes the request and reads the project state from its files",
    )
