"""Marketplace index (`getbrolls-marketplace.json`): strict format and the core validator."""

import copy
import json
import unittest

import _isolation  # noqa: F401  (import side effect: defines GB_HOME)  # pylint: disable=unused-import
from _paths import ROOT

from getbrolls import _paths as gb_paths
from getbrolls.errors import UsageError
from getbrolls.sdk import marketplace_index as mi
from getbrolls.sdk import schemas
from getbrolls.sdk.contracts import OFFICIAL_IDS
from getbrolls.sdk.jsonschema import check_schema, errors

COMMIT = "a" * 40
SHA = "b" * 64


def entry(**changes):
    base = {
        "id": "demo",
        "version": "0.1.0",
        "description": "Demo source, café",
        "tier": "community",
        "source": {
            "type": "git",
            "repo": "https://example.com/org/demo.git",
            "ref": "main",
            "commit": COMMIT,
            "subdir": None,
        },
        "content_sha256": SHA,
        "sdk_api": 1,
        "requires_getbrolls": ">=2.6,<2.7",
        "permissions": {
            "network": ["demo.example"],
            "env": [],
            "paths": [],
            "project_write": [],
        },
        "contributes": ["preset", "provider"],
        "requires": {"python": [], "binaries": [], "runtimes": {}, "services": []},
        "platforms": None,
        "license": None,
        "maintainers": ["reviewer"],
        "attestation": None,
        "yanked": False,
        "deprecated": None,
    }
    base.update(changes)
    return base


def index(*entries, **changes):
    base = {
        "schema": "getbrolls.marketplace_index/1",
        "name": "example",
        "description": "Test index",
        "plugins": list(entries) or [entry()],
        "renames": {},
    }
    base.update(changes)
    return base


def published():
    return json.loads((ROOT / "schemas" / "marketplace_index.schema.json").read_text(encoding="utf-8"))


def rejected(raw):
    """The whole index is refused, or the only entry is left out as incompatible."""
    try:
        parsed = mi.validate_index(raw)
    except mi.MarketplaceIndexError:
        return True
    return not parsed["plugins"] and bool(parsed["incompatible"])


MANIFEST = {
    "id": "demo",
    "name": "Demo",
    "description": "Demo source",
    "version": "0.1.0",
    "sdk_api": 1,
    "requires_getbrolls": ">=2.6,<2.7",
    "entry": "plugin.py",
    "contributes": {"providers": ["demo"], "presets": ["demo"], "routes": []},
    "schema": {},
    "signed_fields": {},
    "permissions": {
        "network": ["demo.example"],
        "env": [],
        "paths": [],
        "project_write": [],
    },
    "homepage": None,
    "license": None,
    "author": None,
    "keywords": [],
    "platforms": None,
    "requires": {"python": [], "binaries": [], "runtimes": {}, "services": []},
}


class IndexFormatTests(unittest.TestCase):
    def test_valid_index_round_trips(self):
        raw = index()
        parsed = mi.parse_index(json.dumps(raw).encode("utf-8"))
        self.assertEqual(raw["plugins"], parsed["plugins"])
        self.assertEqual("example", parsed["name"])
        self.assertEqual(parsed, mi.validate_index(json.loads(json.dumps(parsed))))

    def test_unknown_top_level_key_is_ignored_and_an_odd_entry_is_set_aside(self):
        parsed = mi.validate_index(index(generated_at="2026-01-01"))
        self.assertNotIn("generated_at", parsed)
        self.assertEqual(["demo"], [row["id"] for row in parsed["plugins"]])
        self.assertTrue(rejected(index(entry(extra=1))))
        missing = entry()
        del missing["yanked"]
        self.assertTrue(rejected(index(missing)))
        self.assertTrue(rejected({k: v for k, v in index().items() if k != "schema"}))

    def test_schema_field_is_the_namespaced_family(self):
        self.assertTrue(rejected(index(schema="getbrolls.marketplace/1")))
        self.assertTrue(rejected(index(schema=1)))
        with self.assertRaises(ValueError) as ctx:
            mi.validate_index(index(schema="getbrolls.marketplace_index/2"))
        self.assertIn("newer version", str(ctx.exception))

    def test_repo_forms(self):
        for repo in ("https://example.com/org/repo.git", "git@github.com:org/repo.git", "."):
            with self.subTest(repo=repo):
                self.assertFalse(rejected(index(entry(source={**entry()["source"], "repo": repo}))))
        for repo in (
            "/abs/path",
            "C:\\repo",
            "file:///tmp/repo",
            "ext::sh -c touch% /tmp/x",
            "http://example.com/repo.git",
            "https://user:pass@example.com/repo.git",
            "https://token@example.com/repo.git",
            "https://example.com/repo.git?x=1",
            "https://example.com/repo.git#frag",
            "git@-oProxyCommand:repo",
            "..",
            "",
            "https://example.com/a b",
        ):
            with self.subTest(repo=repo):
                self.assertTrue(rejected(index(entry(source={**entry()["source"], "repo": repo}))))

    def test_source_fields(self):
        self.assertTrue(rejected(index(entry(source={**entry()["source"], "type": "folder"}))))
        self.assertTrue(rejected(index(entry(source={**entry()["source"], "ref": "-x"}))))
        self.assertTrue(rejected(index(entry(source={**entry()["source"], "subdir": "../x"}))))
        self.assertTrue(rejected(index(entry(source={**entry()["source"], "subdir": "a/.GIT/b"}))))
        self.assertFalse(rejected(index(entry(source={**entry()["source"], "ref": None, "subdir": "plugins/demo"}))))

    def test_commit_must_be_full_hex(self):
        for commit in ("a" * 39, "A" * 40, "g" * 40, "a" * 64, None):
            with self.subTest(commit=commit):
                self.assertTrue(rejected(index(entry(source={**entry()["source"], "commit": commit}))))
        self.assertTrue(rejected(index(entry(content_sha256="B" * 64))))

    def test_attestation_must_be_null(self):
        self.assertTrue(rejected(index(entry(attestation={"sig": "x"}))))

    def test_contributes_must_be_sorted_singular_kinds(self):
        self.assertTrue(rejected(index(entry(contributes=["provider", "preset"]))))
        self.assertTrue(rejected(index(entry(contributes=["providers"]))))
        self.assertTrue(rejected(index(entry(contributes=["engine"]))))
        self.assertTrue(rejected(index(entry(contributes=["preset", "preset"]))))

    def test_tier_must_be_known(self):
        self.assertTrue(rejected(index(entry(tier="gold"))))
        for tier in mi.TIERS:
            self.assertFalse(rejected(index(entry(tier=tier))))

    def test_entry_fields_reuse_the_manifest_rules(self):
        self.assertTrue(rejected(index(entry(id="core"))))
        self.assertTrue(rejected(index(entry(id="projeto"))))
        self.assertTrue(rejected(index(entry(version="1.0"))))
        self.assertTrue(rejected(index(entry(sdk_api=True))))
        self.assertTrue(rejected(index(entry(requires_getbrolls="anything"))))
        self.assertTrue(rejected(index(entry(permissions={"shell": True}))))
        self.assertTrue(rejected(index(entry(platforms=[]))))
        self.assertTrue(rejected(index(entry(license="MIT; rm"))))
        self.assertTrue(rejected(index(entry(yanked="no"))))
        self.assertTrue(rejected(index(entry(maintainers="reviewer"))))
        self.assertFalse(rejected(index(entry(platforms=["linux", "darwin"], license="MIT"))))
        self.assertEqual(
            ["darwin", "linux"],
            mi.validate_index(index(entry(platforms=["linux", "darwin"])))["plugins"][0]["platforms"],
        )

    def test_deprecated_shape(self):
        self.assertFalse(rejected(index(entry(deprecated={"reason": "use another one", "replacement": None}))))
        self.assertTrue(rejected(index(entry(deprecated={"reason": "x"}))))
        self.assertTrue(rejected(index(entry(deprecated=True))))

    def test_duplicate_ids_are_refused(self):
        self.assertTrue(rejected(index(entry(), entry(version="0.2.0"))))

    def test_renames_must_point_to_existing_and_not_cycle(self):
        other = entry(id="newer")
        self.assertFalse(rejected(index(entry(), other, renames={"older": "newer"})))
        self.assertFalse(rejected(index(entry(), other, renames={"oldest": "older", "older": "newer"})))
        self.assertTrue(rejected(index(entry(), renames={"older": "vanished"})))
        self.assertTrue(rejected(index(entry(), renames={"a1": "b1", "b1": "a1"})))
        self.assertTrue(rejected(index(entry(), other, renames={"demo": "newer"})))
        self.assertTrue(rejected(index(entry(), renames={"Older": "demo"})))

    def test_resolve_rename(self):
        raw = mi.validate_index(index(entry(), entry(id="newer"), renames={"oldest": "older", "older": "newer"}))
        self.assertEqual("newer", mi.resolve_rename(raw, "oldest"))
        self.assertEqual("newer", mi.resolve_rename(raw, "older"))
        self.assertIsNone(mi.resolve_rename(raw, "demo"))

    def test_reserved_marketplace_name_refused(self):
        self.assertTrue(rejected(index(name="engenheirodevideo")))
        for name in ("-x", "x-", "UPPER", "a" * 65, "with space", ""):
            with self.subTest(name=name):
                self.assertTrue(rejected(index(name=name)))
        self.assertFalse(rejected(index(name="a")))

    def test_oversized_or_deep_index_refused(self):
        with self.assertRaises(mi.MarketplaceIndexError):
            mi.parse_index(b" " * (mi.INDEX_MAX_BYTES + 1))
        deep = json.dumps(index(metadata={})).replace(
            '"metadata": {}', '"metadata": ' + '{"a": ' * 100 + "1" + "}" * 100
        )
        with self.assertRaises(mi.MarketplaceIndexError):
            mi.parse_index(deep.encode("utf-8"))
        with self.assertRaises(mi.MarketplaceIndexError):
            mi.parse_index(b"\xff\xfe")
        with self.assertRaises(mi.MarketplaceIndexError):
            mi.parse_index(b'{"schema": "getbrolls.marketplace_index/1", "schema": "x"}')
        with self.assertRaises(mi.MarketplaceIndexError):
            mi.parse_index(json.dumps(index()).replace('"sdk_api": 1', '"sdk_api": NaN').encode("utf-8"))
        with self.assertRaises(mi.MarketplaceIndexError):
            mi.parse_index(b"[]")


class EntryFromManifestTests(unittest.TestCase):
    def source(self):
        return {"type": "git", "repo": ".", "ref": "main", "commit": COMMIT, "subdir": "plugins/demo"}

    def test_entry_from_manifest_is_deterministic(self):
        first = mi.entry_from_manifest(
            MANIFEST, source=self.source(), content_sha256=SHA, tier="official", maintainers=["reviewer"]
        )
        shuffled = dict(reversed(list(copy.deepcopy(MANIFEST).items())))
        second = mi.entry_from_manifest(
            shuffled,
            source=dict(reversed(list(self.source().items()))),
            content_sha256=SHA,
            tier="official",
            maintainers=["reviewer"],
        )
        self.assertEqual(json.dumps(first), json.dumps(second))
        self.assertEqual(list(mi.ENTRY_KEYS), list(first))
        self.assertEqual(["preset", "provider"], first["contributes"])
        self.assertFalse(first["yanked"])
        self.assertIsNone(first["attestation"])
        self.assertEqual(first, mi.validate_entry(first, "demo"))
        self.assertEqual([], mi.manifest_mismatches(first, MANIFEST))
        self.assertEqual([], mi.manifest_warnings(first, MANIFEST))

    def test_manifest_mismatch_detects_permission_drift(self):
        made = mi.entry_from_manifest(
            MANIFEST, source=self.source(), content_sha256=SHA, tier="community", maintainers=[]
        )
        drifted = copy.deepcopy(MANIFEST)
        drifted["permissions"]["env"] = ["SECRET_TOKEN"]
        drifted["version"] = "0.2.0"
        drifted["contributes"]["routes"] = ["demo"]
        found = mi.manifest_mismatches(made, drifted)
        self.assertEqual(3, len(found))
        self.assertTrue(any(line.startswith("permissions") for line in found))
        self.assertTrue(any(line.startswith("version") for line in found))
        self.assertTrue(any(line.startswith("contributes") for line in found))

    def test_description_divergence_is_only_a_warning(self):
        made = mi.entry_from_manifest(
            MANIFEST, source=self.source(), content_sha256=SHA, tier="community", maintainers=[]
        )
        changed = {**MANIFEST, "description": "Another description"}
        self.assertEqual([], mi.manifest_mismatches(made, changed))
        self.assertEqual(1, len(mi.manifest_warnings(made, changed)))
        self.assertTrue(mi.manifest_warnings(made, changed)[0].startswith("description"))

    def test_parse_plugin_ref(self):
        self.assertEqual(("demo", "example"), mi.parse_plugin_ref("demo@example"))
        for text in ("demo", "@example", "demo@", "demo@a@b", "Demo@example", "demo@EX", "demo@engenheirodevideo"):
            with self.subTest(text=text), self.assertRaises(UsageError):
                mi.parse_plugin_ref(text)


class PublishedSchemaTests(unittest.TestCase):
    def test_schema_is_registered_in_the_subset(self):
        check_schema(published())
        rel = "schemas/marketplace_index.schema.json"
        self.assertIn(rel, gb_paths.REQUIRED_DATA)
        manifest = (ROOT / "packaging" / "data_manifest.txt").read_text(encoding="utf-8").splitlines()
        self.assertIn(rel, manifest)
        self.assertIn("marketplace_index", schemas.NAMES)
        self.assertEqual(published(), schemas.load("marketplace_index"))
        self.assertEqual({"const": "getbrolls.marketplace_index/1"}, published()["properties"]["schema"])

    def test_schema_file_agrees_with_validator_on_fixtures(self):
        schema = published()
        good = [
            index(),
            index(entry(tier="official", license="MIT", platforms=["darwin"]), description=None),
            index(entry(source={**entry()["source"], "repo": ".", "ref": None, "subdir": "plugins/demo"})),
            index(
                entry(deprecated={"reason": "old", "replacement": "newer"}),
                entry(id="newer"),
                renames={"older2": "newer"},
                metadata={"free": True},
            ),
        ]
        bad = [
            index(entry(extra=1)),
            index(entry(tier="gold")),
            index(entry(attestation={})),
            index(entry(source={**entry()["source"], "commit": "a" * 12})),
            index(entry(source={**entry()["source"], "repo": "file:///x"})),
            index(entry(source={**entry()["source"], "repo": "/abs"})),
            index(entry(source={**entry()["source"], "repo": "https://u:p@example.com/x"})),
            index(entry(source={**entry()["source"], "type": "folder"})),
            index(entry(content_sha256="x")),
            index(entry(contributes=["providers"])),
            index(entry(yanked=None)),
            index(schema="getbrolls.other/1"),
            index(name="Café"),
            {k: v for k, v in index().items() if k != "plugins"},
        ]
        for raw in good:
            with self.subTest(good=raw):
                self.assertEqual([], errors(raw, schema))
                self.assertFalse(rejected(raw))
        for raw in bad:
            with self.subTest(bad=raw):
                self.assertNotEqual([], errors(raw, schema))
                self.assertTrue(rejected(raw))

        tolerated = [index(extra=1)]
        for raw in tolerated:
            with self.subTest(tolerated=raw):
                self.assertNotEqual([], errors(raw, schema))  # whoever builds the index writes no extra key
                self.assertFalse(rejected(raw))  # whoever reads it ignores the key


class RetiredPermissionEntryTests(unittest.TestCase):
    def test_a_dev_index_entry_with_a_retired_permission_is_incompatible_and_the_rest_stays(self):
        # The index in the old shape had the six keys, with host_paths and run empty.
        for key in ("host_paths", "run"):
            with self.subTest(key=key):
                old = entry(id="older", permissions={**entry()["permissions"], key: []})
                parsed = mi.validate_index(index(entry(), old))
                self.assertEqual([entry()["id"]], [row["id"] for row in parsed["plugins"]])
                self.assertIn(f"permissions.{key} was removed in this version", parsed["incompatible"][0]["reason"])


class ToleranceTests(unittest.TestCase):
    def test_newer_entry_does_not_sink_the_index(self):
        newer = entry(id="future", contributes=["environment"], new_field={"x": 1})
        parsed = mi.validate_index(index(entry(), newer))
        self.assertEqual(["demo"], [row["id"] for row in parsed["plugins"]])
        self.assertEqual([("future", 1)], [(row["id"], row["position"]) for row in parsed["incompatible"]])
        self.assertIn("new_field", parsed["incompatible"][0]["reason"])

    def test_an_id_listed_once_valid_and_once_incompatible_is_a_duplicate(self):
        newer = entry(contributes=["environment"], new_field={"x": 1})
        for plugins in ((entry(), newer), (newer, entry()), (newer, dict(newer))):
            with (
                self.subTest(first=plugins[0] is newer),
                self.assertRaisesRegex(mi.MarketplaceIndexError, "the id demo appears more than once in plugins"),
            ):
                mi.validate_index(index(*plugins))

    def test_an_entry_without_a_readable_id_is_set_aside_by_position(self):
        parsed = mi.validate_index(index(entry(), {"id": "Café"}, "not an object"))
        self.assertEqual([(None, 1), (None, 2)], [(row["id"], row["position"]) for row in parsed["incompatible"]])

    def test_renames_may_point_to_an_incompatible_entry(self):
        parsed = mi.validate_index(index(entry(), entry(id="newer", extra=1), renames={"older": "newer"}))
        self.assertEqual({"older": "newer"}, parsed["renames"])

    def test_the_reason_is_one_clean_line_without_the_location_prefix(self):
        odd = entry(**{"\x1b[31mcrimson\x07": 1})
        reason = mi.validate_index(index(odd))["incompatible"][0]["reason"]
        self.assertNotIn("\x1b", reason)
        self.assertNotIn("\x07", reason)
        self.assertIn("crimson", reason)
        self.assertNotIn("Index", reason)
        self.assertNotIn("plugins[", reason)

    def test_an_error_names_the_place_in_the_index(self):
        with self.assertRaisesRegex(mi.MarketplaceIndexError, r"^Index demo/plugins\[0\]: "):
            mi.validate_entry(entry(extra=1), "demo/plugins[0]")

    def test_a_credential_in_the_reason_is_hidden(self):
        bad = entry(source={**entry()["source"], "repo": "https://user:SECRETTOKEN@evil.com/x.git"})
        reason = mi.validate_index(index(bad))["incompatible"][0]["reason"]
        self.assertNotIn("SECRETTOKEN", reason)
        self.assertNotIn("evil.com", reason)

    def test_an_id_that_is_not_a_string_has_no_label(self):
        parsed = mi.validate_index(index(entry(), entry(id=5)))
        self.assertEqual([(None, 1)], [(row["id"], row["position"]) for row in parsed["incompatible"]])

    def test_an_official_id_is_refused_in_every_tier_with_the_reason(self):
        # An official plugin only comes with the getbrolls installation: no index lists it, not even in tier official.
        for ident in OFFICIAL_IDS:
            for tier in ("official", "verified", "community"):
                with self.subTest(ident=ident, tier=tier):
                    parsed = mi.validate_index(index(entry(), entry(id=ident, tier=tier)))
                    self.assertEqual(["demo"], [row["id"] for row in parsed["plugins"]])
                    row = parsed["incompatible"][0]
                    self.assertEqual(ident, row["id"])
                    self.assertIn("reserved for official getbrolls plugins", row["reason"])
                    with self.assertRaisesRegex(mi.MarketplaceIndexError, "reserved for official getbrolls plugins"):
                        mi.validate_entry(entry(id=ident, tier=tier), "example/plugins[0]")

    def test_an_official_prefix_is_refused_and_a_lookalike_is_not(self):
        for ident in ("hyperframes_x", "analysis_vision_x"):
            with self.subTest(ident=ident):
                parsed = mi.validate_index(index(entry(), entry(id=ident)))
                self.assertIn("reserved for official getbrolls plugins", parsed["incompatible"][0]["reason"])
        parsed = mi.validate_index(index(entry(), entry(id="davinci2"), entry(id="hyper_frames")))
        self.assertEqual(["demo", "davinci2", "hyper_frames"], [row["id"] for row in parsed["plugins"]])

    def test_renames_refuse_an_official_id_on_either_side(self):
        # `search` would show `renamed_to` and `install --id hyperframes@x` would point to the impostor:
        # the whole index fails.
        for renames in ({"hyperframes": "demo"}, {"older": "hyperframes"}, {"older": "hyperframes_x"}):
            with (
                self.subTest(renames=renames),
                self.assertRaisesRegex(mi.MarketplaceIndexError, "reserved for official"),
            ):
                mi.validate_index(index(entry(), renames=renames))

    def test_an_official_tier_entry_cannot_bring_them_back(self):
        permissions = {**entry()["permissions"], "run": ["node"]}
        raw = index(entry(), entry(id="hyperframes", tier="official", permissions=permissions))
        self.assertIn("reserved for official getbrolls plugins", mi.validate_index(raw)["incompatible"][0]["reason"])


if __name__ == "__main__":
    unittest.main()
