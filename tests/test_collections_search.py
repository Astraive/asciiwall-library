"""CAT-004: collection descriptors resolve exactly; offline search over static data is deterministic."""
from __future__ import annotations

import json
from pathlib import Path
import shutil
import socket
import tempfile
import unittest
from unittest import mock

from _support import EVENT_HORIZON_VERSION, ROOT, load_script

collections = load_script("check-collections.py")
search = load_script("search-catalog.py")
FIXTURES = ROOT / "tests" / "catalog-fixtures" / "search"
CATALOG = FIXTURES / "catalog.json"


def no_network(*args: object, **kwargs: object):
    raise AssertionError("offline search attempted network access")


class OfflineSearchTests(unittest.TestCase):
    def test_documented_fixture_queries_return_exact_ids_with_the_network_blocked(self) -> None:
        queries = json.loads((FIXTURES / "queries.json").read_text(encoding="utf-8"))["queries"]
        with mock.patch.object(socket, "socket", no_network), mock.patch.object(socket, "create_connection", no_network):
            catalog = search.load_catalog(CATALOG, policy="structural")
            for query in queries:
                with self.subTest(query=query["name"]):
                    filters = dict(query["filters"])
                    if "collection" in filters:
                        filters["collection"] = search.load_collection(FIXTURES / "collections", filters["collection"])
                    found = [f"{e['id']}@{e['version']}" for e in search.search(catalog, **filters)]
                    self.assertEqual(found, query["expect"])

    def test_fixture_is_never_a_curated_release(self) -> None:
        with self.assertRaises(search.SearchError) as caught:
            search.load_catalog(CATALOG)
        self.assertIn("placeholder_artifact", str(caught.exception))

    def test_tampered_or_oversized_metadata_is_refused_before_filtering(self) -> None:
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp)
        doc = json.loads(CATALOG.read_text(encoding="utf-8"))
        doc["entries"][0]["download_hook"] = "https://tracker.invalid"
        (tmp / "unknown.json").write_text(json.dumps(doc), encoding="utf-8")
        (tmp / "big.json").write_bytes(b" " * (16 * 1024 * 1024 + 1))
        for name, code in (("unknown.json", "unknown_field"), ("big.json", "catalog_too_large")):
            with self.subTest(name=name), self.assertRaises(search.SearchError) as caught:
                search.load_catalog(tmp / name, policy="structural")
            self.assertIn(code, str(caught.exception))

    def test_cli_output_is_deterministic(self) -> None:
        args = [str(CATALOG), "--policy", "structural", "--collections", str(FIXTURES / "collections"),
                "--collection", "low-power", "--source-kind", "scene", "--license", "CC0-1.0", "--json"]
        with mock.patch("sys.stdout") as stdout:
            self.assertEqual(search.main(args), 0)
        printed = "".join(call.args[0] for call in stdout.write.call_args_list)
        self.assertEqual(json.loads(printed), [{"id": "org.asciiwall.fixture.aurora-lines", "version": "1.2.0"}])


class CollectionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        self.dir = self.tmp / "collections"
        shutil.copytree(FIXTURES / "collections", self.dir)

    def codes(self, catalog: Path = CATALOG) -> list[str]:
        return [finding.code for finding in collections.collection_findings(self.dir, catalog)[1]]

    def edit(self, name: str, change) -> None:
        path = self.dir / f"{name}.json"
        doc = json.loads(path.read_text(encoding="utf-8"))
        change(doc)
        path.write_text(json.dumps(doc), encoding="utf-8")

    def test_fixture_collections_resolve_in_the_catalog(self) -> None:
        self.assertEqual(self.codes(), [])

    def test_missing_member_or_version_fails(self) -> None:
        self.edit("minimal", lambda d: d["members"].append(
            {"id": "org.asciiwall.fixture.ghost", "version": "1.0.0", "featured": False}))
        self.edit("low-power", lambda d: d["members"][1].update(version="9.9.9"))
        self.assertEqual(self.codes().count("C-MISSING"), 2)

    def test_duplicate_and_conflicting_members_fail(self) -> None:
        self.edit("minimal", lambda d: d["members"].append(dict(d["members"][1])))
        self.edit("low-power", lambda d: d["members"].append(
            {"id": "org.asciiwall.fixture.still-night", "version": "1.0.0", "featured": False}))
        codes = self.codes()
        self.assertIn("C-DUPLICATE", codes)
        self.assertIn("C-CONFLICT", codes)

    def test_near_duplicate_featured_slots_and_limits(self) -> None:
        def feature_both(doc: dict) -> None:
            doc["members"] = [{"id": "org.asciiwall.fixture.paper-grain", "version": "1.1.0", "featured": True},
                              {"id": "org.asciiwall.fixture.still-night", "version": "2.0.0", "featured": True}]
        self.edit("minimal", feature_both)
        self.assertEqual(self.codes(), [])  # different source kinds are distinct slots
        doc = json.loads(CATALOG.read_text(encoding="utf-8"))
        twin = dict(doc["entries"][4], id="org.asciiwall.fixture.still-night-copy", name="Still  Night!")
        doc["entries"].insert(6, twin)
        catalog = self.tmp / "catalog.json"
        catalog.write_text(json.dumps(doc, indent=2), encoding="utf-8")
        self.edit("minimal", lambda d: d["members"].append(
            {"id": "org.asciiwall.fixture.still-night-copy", "version": "1.0.0", "featured": True}))
        self.assertIn("C-NEAR-DUPLICATE", self.codes(catalog))
        self.edit("minimal", lambda d: d.update(featured_limit=1))
        self.assertIn("C-FEATURED", self.codes(catalog))

    def test_kind_rules_and_closed_shape(self) -> None:
        self.edit("reactive", lambda d: d["members"].append(
            {"id": "org.asciiwall.fixture.ink-loop", "version": "1.0.0", "featured": False}))
        self.assertIn("C-KIND", self.codes())
        self.edit("reactive", lambda d: d.update(query_url="https://search.invalid"))
        self.assertIn("C-SHAPE", self.codes())
        (self.dir / "renamed.json").write_text((self.dir / "minimal.json").read_text(encoding="utf-8"), encoding="utf-8")
        self.assertIn("C-SHAPE", self.codes())

    def test_committed_collections_resolve_to_receipt_verified_recipes(self) -> None:
        count, findings = collections.collection_findings()
        self.assertEqual(findings, [])
        self.assertEqual(count, 3)

    def test_repository_mode_enforces_low_power_presets_and_featured_candidates(self) -> None:
        self.dir = self.tmp / "repo-collections"
        self.dir.mkdir()
        member = {"id": "org.asciiwall.library.event-horizon", "version": EVENT_HORIZON_VERSION, "featured": True}
        (self.dir / "reactive.json").write_text(json.dumps({
            "collection_version": 1, "id": "reactive", "kind": "reactive", "name": "Reactive", "summary": "x",
            "featured_limit": 1, "members": [member]}), encoding="utf-8")
        found = [f.code for f in collections.collection_findings(self.dir)[1]]
        self.assertIn("C-KIND", found)
        self.assertIn("C-FEATURED", found)


if __name__ == "__main__":
    unittest.main()
