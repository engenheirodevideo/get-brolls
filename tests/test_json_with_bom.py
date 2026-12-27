"""A JSON file that a person writes may start with a BOM: Notepad and PowerShell on Windows add one.

The BOM says nothing about the data, so the file is read as without it; what counts bytes (the trust in a plugin, the
digest of an index) still counts them.
"""

import json
import tempfile
import unittest
from pathlib import Path

import _isolation  # noqa: F401  (import effect: sets GB_HOME)  # pylint: disable=unused-import
from _cli import run_cli
from test_sdk_install import InstallTestCase, git, write_plugin
from test_sdk_manifest import BASE
from test_sdk_manifest import write_plugin as manifest_folder
from test_sdk_marketplace_index import entry, index

from getbrolls import clients, json_read, layout
from getbrolls.sdk import loader, marketplace_index
from getbrolls.sdk.manifest import ManifestError, read_manifest

BOM = b"\xef\xbb\xbf"


def add_bom(path):
    """The file as Notepad saves it."""
    path.write_bytes(BOM + path.read_bytes())


class PluginFilesTests(InstallTestCase):
    def test_a_manifest_is_read_and_the_trust_counts_its_bytes(self):
        folder = manifest_folder(self.work, BASE)
        plain, digest = read_manifest(folder), loader.folder_digest(folder)
        add_bom(folder / "getbrolls-plugin.json")
        self.assertEqual(plain, read_manifest(folder))
        self.assertNotEqual(digest, loader.folder_digest(folder))
        add_bom(folder / "getbrolls-plugin.json")  # a second one is not a BOM: it is a character out of place
        with self.assertRaisesRegex(ManifestError, "not valid JSON"):
            read_manifest(folder)

    def test_a_plugin_is_installed_from_a_folder_and_from_git(self):
        source = write_plugin(self.work / "demo_src")
        add_bom(source / "getbrolls-plugin.json")
        for repository in (False, True):
            with self.subTest(repository=repository):
                if repository:
                    git(source, "init", "--quiet")
                    git(source, "add", ".")
                    git(source, "commit", "--quiet", "-m", "first")
                preview = run_cli("plugins", "--action", "install", "--source", source, env=self.env())
                self.assertEqual("demo", preview["plugin"]["id"])
                self.assertEqual(repository, bool(preview["plugin"].get("commit")))

    def test_the_index_of_a_marketplace_is_read(self):
        data = json.dumps(index(entry())).encode("utf-8")
        self.assertEqual(marketplace_index.parse_index(data), marketplace_index.parse_index(BOM + data))


class FilesOfThePersonTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix="gb-bom-")  # pylint: disable=consider-using-with
        self.addCleanup(folder.cleanup)
        self.tmp = Path(folder.name)

    def test_the_project_file_is_read(self):
        doc = layout.new_project_doc()
        layout.write_project(self.tmp, doc)
        add_bom(self.tmp / "project.json")
        self.assertEqual(doc, layout.load_project(self.tmp))

    def test_the_list_of_clients_is_read(self):
        (self.tmp / "root").mkdir()
        clients.add("acme", str(self.tmp / "root"), name="ACME Inc")
        self.addCleanup(clients.remove, "acme")
        add_bom(clients.registry_path())
        self.assertEqual(["acme"], [row["slug"] for row in clients.load_registry()["clients"]])

    def test_the_single_reader_of_the_state_and_of_the_decisions_takes_one(self):
        self.assertEqual({"a": "é"}, json_read.loads(BOM + '{"a": "é"}'.encode()))
        with self.assertRaises(json_read.JsonReadError) as caught:
            json_read.loads(BOM + BOM + b"{}")
        self.assertEqual("syntax", caught.exception.reason)


if __name__ == "__main__":
    unittest.main()
