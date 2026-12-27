"""The `environments` kind: only the official source contributes it; the bridge output is checked (`sdk.bridges`)."""

import ast
import json
import shutil
import tempfile
import unittest
from pathlib import Path

import _isolation  # noqa: F401  (import effect: sets GB_HOME)  # pylint: disable=unused-import
from test_sdk_manifest import BASE, write_plugin

from getbrolls.sdk import bridges, contracts, loader
from getbrolls.sdk.manifest import ManifestError, read_manifest
from getbrolls.sdk.registry import Registry

# Test bridge: it exists only here. It echoes what it receives so that the tests can check the copies.
BRIDGE = {
    **BASE,
    "id": "test_bridge",
    "name": "Test bridge",
    "contributes": {"environments": ["test_bridge"]},
    "permissions": {"network": [], "env": [], "paths": [], "project_write": []},
}
BRIDGE_CODE = """
def package(handoff):
    handoff["touched"] = True
    return {"files": {"test_bridge/README.md": "# Request\\n" + handoff["id"]}, "notes": ["new\\nline"]}


def readback(view):
    state = "project" if view["entries"] else "waiting"
    return {"state": state, "artifacts": [], "renders": [], "scenes": {"total": 0, "seen": None, "method": "count"},
            "problems": [], "env_detail": {"seen": len(view["entries"])}}


def register(api):
    api.environment("test_bridge", package, readback, "Test bridge")
"""
# Returns a dict subclass whose `items()` raises whatever the test chooses (here, `RAISE_HERE`).
HOSTILE_CODE = """
class Hostile(dict):
    def items(self):
        RAISE_HERE
"""
READBACK = {
    "state": "waiting",
    "artifacts": [],
    "renders": [],
    "scenes": {"total": 0, "seen": None, "method": "count"},
    "problems": [],
    "env_detail": {},
}


def bridge_registry(code=BRIDGE_CODE):
    """Registry with the test bridge loaded through the official door (`official=True`) and marked as enabled."""
    tmp = tempfile.mkdtemp(prefix="gb-bridge-")
    folder = write_plugin(tmp, BRIDGE)
    (folder / "plugin.py").write_text(code, encoding="utf-8")
    registry = Registry()
    loader.register_plugin(folder, read_manifest(folder, official=True), registry)
    registry.plugins["test_bridge"] = {"id": "test_bridge", "status": "enabled"}
    return registry, tmp


class EnvironmentKindTests(unittest.TestCase):
    def test_a_third_party_manifest_cannot_contribute_environments(self):
        with tempfile.TemporaryDirectory() as tmp, self.assertRaises(ManifestError) as caught:
            read_manifest(write_plugin(tmp, BRIDGE))
        self.assertIn(
            "contributes.environments is reserved for official plugins in this version", str(caught.exception)
        )

    def test_only_the_official_door_accepts_an_official_id(self):
        official = {**BRIDGE, "id": "hyperframes", "contributes": {"environments": ["hyperframes"]}}
        with tempfile.TemporaryDirectory() as tmp:
            folder = write_plugin(tmp, official)
            self.assertEqual("hyperframes", read_manifest(folder, official=True)["id"])
            with self.assertRaises(ManifestError) as caught:
                read_manifest(folder)
        self.assertIn("reserved for official getbrolls plugins", str(caught.exception))

    def test_only_the_loader_opens_the_official_door(self):
        root = Path(loader.__file__).resolve().parents[1]
        callers = sorted(
            path.relative_to(root).as_posix()
            for path in root.rglob("*.py")
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
            if isinstance(node, ast.Call)
            and getattr(node.func, "attr", getattr(node.func, "id", None)) == "read_manifest"
            and any(kw.arg == "official" and not (isinstance(kw.value, ast.Constant) and kw.value.value is False)
                    for kw in node.keywords)
        )  # fmt: skip
        self.assertEqual(["sdk/official.py"], callers)

    def test_shipped_environments_are_official(self):
        self.assertLessEqual(set(contracts.SHIPPED_ENVIRONMENTS), set(contracts.OFFICIAL_ENVIRONMENTS))

    def test_a_manifest_with_bom_or_nan_says_why(self):
        for raw, phrase in ((b"\xef\xbb\xbf" + json.dumps(BASE).encode(), "without a BOM"), (b'{"id": NaN}', "NaN")):
            with self.subTest(phrase=phrase), tempfile.TemporaryDirectory() as tmp:
                folder = write_plugin(tmp, BASE)
                (folder / "getbrolls-plugin.json").write_bytes(raw)
                with self.assertRaises(ManifestError) as caught:
                    read_manifest(folder)
                self.assertIn(phrase, str(caught.exception))


class BridgeRunTests(unittest.TestCase):
    def setUp(self):
        self.registry, tmp = bridge_registry()
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)

    def test_package_gets_a_copy_and_its_output_is_checked(self):
        handoff = {"id": "002"}
        result = bridges.run_package(self.registry, "test_bridge", handoff)
        self.assertEqual({"test_bridge/README.md": "# Request\n002"}, result["files"])
        self.assertEqual(("new line",), result["notes"])
        self.assertEqual({"id": "002"}, handoff)

    def test_readback_output_follows_the_return_schema(self):
        result = bridges.run_readback(self.registry, "test_bridge", {"entries": [{"rel": "index.html"}]})
        self.assertEqual(("project", {"seen": 1}), (result["state"], result["env_detail"]))

    def test_an_unknown_or_disabled_environment_is_refused(self):
        with self.assertRaises(ValueError):
            bridges.run_package(self.registry, "other", {})
        self.registry.plugins["test_bridge"]["status"] = "disabled"
        with self.assertRaises(ValueError):
            bridges.run_package(self.registry, "test_bridge", {})
        with self.assertRaises(ValueError):
            bridges.run_package(self.registry, "../x", {})

    def test_a_failing_bridge_is_isolated(self):
        registry, tmp = bridge_registry(BRIDGE_CODE.replace('handoff["touched"] = True', "raise SystemExit(3)"))
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        with self.assertRaises(ValueError) as caught:
            bridges.run_package(registry, "test_bridge", {"id": "x"})
        self.assertIn("Plugin test_bridge: package failed (SystemExit)", str(caught.exception))
        registry, tmp = bridge_registry(BRIDGE_CODE.replace('"state": state', '"state": "all_set"'))
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        with self.assertRaises(ValueError) as caught:
            bridges.run_readback(registry, "test_bridge", {"entries": []})
        self.assertIn("readback returned a result that breaks the rules", str(caught.exception))

    def test_a_hostile_return_value_is_isolated(self):
        hostile = BRIDGE_CODE.replace(
            'return {"files": {"test_bridge/README.md": "# Request\\n" + handoff["id"]}, "notes": ["new\\nline"]}',
            "return Hostile(files={})",
        ).replace("def package", HOSTILE_CODE + "\n\ndef package")
        for body, phrase in (
            ("raise SystemExit(3)", "Plugin test_bridge: package failed (SystemExit)"),
            (
                'raise ValueError("x")',
                "package returned a result that breaks the rules: The result of package is not valid JSON",
            ),
        ):
            with self.subTest(phrase=phrase):
                registry, tmp = bridge_registry(hostile.replace("RAISE_HERE", body))
                self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
                with self.assertRaises(ValueError) as caught:
                    bridges.run_package(registry, "test_bridge", {"id": "x"})
                self.assertIs(ValueError, type(caught.exception))
                self.assertIn(phrase, str(caught.exception))
        registry, tmp = bridge_registry(BRIDGE_CODE.replace('"problems": []', '"problems": [float("nan")]'))
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        with self.assertRaises(ValueError) as caught:
            bridges.run_readback(registry, "test_bridge", {"entries": []})
        self.assertIn("The result of readback is not valid JSON", str(caught.exception))


class PackageRulesTests(unittest.TestCase):
    def refused(self, result, phrase):
        with self.assertRaises(bridges.BridgeResultError) as caught:
            bridges.check_package(result, "hyperframes")
        self.assertIn(phrase, str(caught.exception))

    def test_only_intent_text_inside_the_environment_folder(self):
        ok = {"files": {"hyperframes/BRIEF.md": "x", "hyperframes/a/b.json": "{}"}, "notes": []}
        self.assertEqual(ok["files"], bridges.check_package(ok, "hyperframes")["files"])
        self.refused({"files": {"hyperframes/index.html": "<x>"}}, "is not .md, .json, .txt")
        self.refused({"files": {"other/BRIEF.md": "x"}}, "must stay in hyperframes/")
        self.refused({"files": {"hyperframes/../BRIEF.md": "x"}}, "name that is not valid")
        self.refused({"files": {"hyperframes/a/b/c/d/e/f.md": "x"}}, "must stay in hyperframes/")
        self.refused(
            {"files": {"hyperframes/A.md": "x", "hyperframes/a.md": "y"}}, "differ only in uppercase and lowercase"
        )
        self.refused({"files": {"hyperframes/a.md": "a\x00"}}, "NUL")
        self.refused({"files": {"hyperframes/a.md": "\ud800"}}, "is not valid UTF-8")
        self.refused({"files": {"hyperframes/a.md": 3}}, "files must be a dict of path")
        self.refused({"files": [], "notes": []}, 'package must return {"files"')
        self.refused({"files": {}, "extra": 1}, 'package must return {"files"')
        self.refused({"files": {}, "notes": [1]}, "notes is a list")

    def test_the_ceilings(self):
        many = {f"hyperframes/{n}.md": "x" for n in range(bridges.FILES_MAX + 1)}
        self.refused({"files": many}, "more than 50 files")
        self.refused({"files": {"hyperframes/a.md": "x" * (bridges.FILE_MAX_BYTES + 1)}}, "over the limit of 256 KiB")
        big = {f"hyperframes/{n}.md": "x" * bridges.FILE_MAX_BYTES for n in range(5)}
        self.refused({"files": big}, "1024 KiB in total")


class ReadbackRulesTests(unittest.TestCase):
    def test_the_state_is_closed_and_the_detail_is_bounded(self):
        self.assertEqual(READBACK, bridges.check_readback(READBACK))
        for broken in ({**READBACK, "state": "all_set"}, {**READBACK, "extra": 1}, {"state": "waiting"}):
            with self.subTest(broken=broken), self.assertRaises(bridges.BridgeResultError):
                bridges.check_readback(broken)
        with self.assertRaises(bridges.BridgeResultError):
            bridges.check_readback({**READBACK, "env_detail": {"x": "y" * bridges.ENV_DETAIL_MAX_BYTES}})
        with self.assertRaises(bridges.BridgeResultError):
            bridges.check_readback({**READBACK, "problems": [float("nan")]})


if __name__ == "__main__":
    unittest.main()
