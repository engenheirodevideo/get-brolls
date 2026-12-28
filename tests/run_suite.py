"""Runs the whole suite and writes down which tests ran, so that a test that no job runs is found.

    python tests/run_suite.py run REPORT.json    # the same as `python -m unittest discover -s tests -v`
    python tests/run_suite.py check FOLDER       # reads every report in the folder together
    python tests/run_suite.py network            # the tests that ask PyPI, npm and YouTube for real

A skip is right where it belongs: a test of Windows has nothing to do on Linux. A test that every job skips checks
nothing, and the suite is green all the same. `check` fails and names each one, with the reasons that were given.

`network` runs apart from the suite: `GB_EVAL_NETWORK=1` takes the stand-in for yt-dlp out of every test, not only out
of the ones that need the real one.
"""

import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from collections.abc import Iterator
from pathlib import Path

# What no job of CI runs, by the start of the name, and why. `scripts/check.sh` runs these before each push.
ONLY_BEFORE_A_PUSH = {
    "test_inspect_network.": "YouTube often refuses the addresses of the machines of CI",
}
# YouTube also refuses a download now and then (HTTP 403) and accepts the next one, with the same yt-dlp.
YOUTUBE_TRIES = 3
YOUTUBE_PAUSE_S = 30


def names(test: unittest.TestSuite | unittest.TestCase) -> Iterator[str]:
    """The name of every test, before they run (afterwards the suite is empty)."""
    if isinstance(test, unittest.TestSuite):
        for item in test:
            yield from names(item)
    else:
        yield test.id()


class Result(unittest.TextTestResult):
    """The usual result, which also keeps the tests that started and the reason of each skip."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.found: list[str] = []
        self.started: set[str] = set()
        self.reasons: dict[str, str] = {}

    def startTest(self, test):  # noqa: N802 - name of `unittest`
        super().startTest(test)
        self.started.add(test.id())

    def addSkip(self, test, reason):  # noqa: N802 - name of `unittest`
        super().addSkip(test, reason)
        self.reasons[test.id()] = reason

    def report(self) -> dict:
        """The tests that ran, and the skipped ones with the reason of the test, or of its class."""
        skipped = {}
        for name in self.found:
            of_the_class = self.reasons.get(f"setUpClass ({name.rpartition('.')[0]})", "it did not start")
            if name in self.reasons or name not in self.started:
                skipped[name] = self.reasons.get(name, of_the_class)
        return {"ran": sorted(set(self.found) - set(skipped)), "skipped": skipped}


class Runner(unittest.TextTestRunner):
    """The usual runner, with the names of the tests taken before they run."""

    resultclass = Result

    def run(self, test):
        found = list(names(test))
        result = super().run(test)
        assert isinstance(result, Result)
        result.found = found
        return result


def run(report: Path) -> int:
    """Run the suite of the current folder as `python -m unittest` does, and write the report."""
    # `-m unittest` puts the current folder in the path, not the folder of this file, and the suite reads `sys.argv`.
    sys.path[0] = str(Path.cwd())
    sys.argv = [f"{Path(sys.executable).name} -m unittest", "discover", "-s", "tests", "-v"]
    result = unittest.main(module=None, testRunner=Runner, exit=False).result
    assert isinstance(result, Result)
    report.write_text(json.dumps(result.report(), indent=1), encoding="utf-8")
    return 0 if result.wasSuccessful() else 1


def never_ran(reports: list[dict]) -> dict[str, list[str]]:
    """Each test that is in no `ran` of the reports, with the different reasons of its skips."""
    ran = {name for report in reports for name in report["ran"]}
    reasons: dict[str, set[str]] = {}
    for report in reports:
        for name, reason in report["skipped"].items():
            if name not in ran:
                reasons.setdefault(name, set()).add(reason)
    return {name: sorted(reasons[name]) for name in sorted(reasons)}


def check(folder: Path) -> int:
    """Fail when a test ran in none of the reports, or when an exception of the list no longer has a test."""
    reports = [json.loads(path.read_text(encoding="utf-8")) for path in sorted(folder.rglob("*.json"))]
    if not reports:
        print(f"There is no report in {folder}.", file=sys.stderr)
        return 2
    missing = never_ran(reports)
    unused = [start for start in ONLY_BEFORE_A_PUSH if not any(name.startswith(start) for name in missing)]
    missing = {name: why for name, why in missing.items() if not name.startswith(tuple(ONLY_BEFORE_A_PUSH))}
    for name, why in missing.items():
        print(f"no job runs {name}: {'; '.join(why)}", file=sys.stderr)
    for start in unused:
        print(f"ONLY_BEFORE_A_PUSH has {start}, and no skipped test starts like that", file=sys.stderr)
    if missing or unused:
        return 1
    print(f"Every test runs in at least one of the {len(reports)} jobs.")
    return 0


def one_file(name: str, **variables: str) -> bool:
    """Whether the test file passes, in a process with these variables."""
    argv = [sys.executable, "-m", "unittest", "discover", "-s", "tests", "-p", name]
    return subprocess.run(argv, env={**os.environ, **variables}, check=False).returncode == 0


def network() -> int:
    """The real `setup`, and then YouTube with the yt-dlp of that same version, not with the one of the machine."""
    if not one_file("test_setup_real.py", GB_REAL_SETUP_TESTS="1"):
        return 1
    for name in ("GB_RUNTIME_DIR", "GB_VENV_PATH", "GB_YTDLP_PATH"):
        os.environ.pop(name, None)
    with tempfile.TemporaryDirectory() as home:
        os.environ["GB_HOME"] = home
        subprocess.run([sys.executable, "scripts/gb.py", "setup"], stdout=subprocess.DEVNULL, check=True)
        for attempt in range(1, YOUTUBE_TRIES + 1):
            if one_file("test_inspect_network.py", GB_EVAL_NETWORK="1"):
                return 0
            print(f"YouTube, try {attempt} of {YOUTUBE_TRIES}: failed", file=sys.stderr)
            if attempt < YOUTUBE_TRIES:
                time.sleep(YOUTUBE_PAUSE_S)
    return 1


if __name__ == "__main__":
    if sys.argv[1:] == ["network"]:
        sys.exit(network())
    if len(sys.argv) != 3 or sys.argv[1] not in ("run", "check"):  # noqa: PLR2004 - the command and its folder or file
        sys.exit(__doc__)
    sys.exit((run if sys.argv[1] == "run" else check)(Path(sys.argv[2]).resolve()))
