"""Helpers for the log tests: they read `key=value` lines as dictionaries and check what must never leak.

They work for the lines of a `getbrolls.log` (with `level=` and `logger=` in front) and for the messages that
`assertLogs` hands over (only `event=… key=value`): in both, `event` is the name of the event.
"""

import json
import re
import unittest
from pathlib import Path

_KV = re.compile(r'(\w+)=("(?:[^"\\]|\\.)*"|-|\S+)')


def parse_line(line):
    """The `key=value` pairs of a line: `-` becomes `None` and a quoted value is decoded."""
    fields = {}
    for match in _KV.finditer(line):
        key, raw = match.group(1), match.group(2)
        if raw == "-":
            value = None
        elif raw.startswith('"'):
            value = json.loads(raw)
        else:
            value = raw
        fields[key] = value
    return fields


def events(lines, name=None):
    """Every line with `event=`, in order, as a dictionary; with `name`, only the events of that name."""
    rows = []
    for line in lines:
        fields = parse_line(line)
        if "event" in fields and (name is None or fields["event"] == name):
            rows.append(fields)
    return rows


def home_log(home):
    """The `$GB_HOME/logs/getbrolls.log` of `home`."""
    return Path(home) / "logs" / "getbrolls.log"


def home_log_lines(home):
    """The lines of the installation log of `home` (an empty list when the file does not exist)."""
    path = home_log(home)
    return path.read_text(encoding="utf-8").splitlines() if path.is_file() else []


class Rows:
    """Reads the lines that `assertLogs` captured."""

    def __init__(self, capture):
        self.capture = capture

    def lines(self):
        return [record.getMessage() for record in self.capture.records]

    def text(self):
        return "\n".join(self.lines())

    def all(self, name=None):
        return events(self.lines(), name)

    def one(self, name, **expected):
        found = [row for row in self.all(name) if all(row.get(key) == value for key, value in expected.items())]
        if len(found) != 1:
            raise AssertionError(f"expected 1 {name} event {expected}, found {len(found)} in:\n{self.text()}")
        return found[0]

    def level_of(self, name, **expected):
        for record in self.capture.records:
            row = events([record.getMessage()], name)
            if row and all(row[0].get(key) == value for key, value in expected.items()):
                return record.levelno
        raise AssertionError(f"no {name} event {expected}")


class LogCase(unittest.TestCase):
    """Base for tests that capture the `getbrolls` events and check that nothing sensitive leaked."""

    def captured(self, level="DEBUG"):
        return self.assertLogs("getbrolls", level=level)

    def rows(self, manager):
        return Rows(manager)

    def assert_clean(self, rows, *sentinels):
        text = rows.text()
        for sentinel in sentinels:
            self.assertNotIn(str(sentinel), text)
