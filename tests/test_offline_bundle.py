"""LREL-005: optional offline collection bundle index, malformed-bundle corpus and importer handoff."""
from __future__ import annotations

import copy
import hashlib
import json
import os
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest import mock

from _support import EVENT_HORIZON_VERSION, ROOT, load_script
from test_build_catalog import CLEAN_SOURCE, RELEASE, built_release

bundle = load_script("build-offline-bundle.py")
build_catalog = load_script("build-catalog.py")
validate_catalog = load_script("validate-catalog.py")
moderation = load_script("check-moderation.py")
FIXTURES = ROOT / "tests" / "catalog-fixtures" / "offline-bundle"
CASES = json.loads((FIXTURES / "cases.json").read_text(encoding="utf-8"))["cases"]
BUNDLE_ID = "org.asciiwall.library.offline-sample"
PKG = f"packages/event-horizon-{EVENT_HORIZON_VERSION}.asciiwall"
ATT = f"attribution/event-horizon-{EVENT_HORIZON_VERSION}.txt"
PACKAGE_ID = "org.asciiwall.library.event-horizon"


def catalog_bytes(release: Path) -> bytes:
    raw, _ = build_catalog.build_catalog(release, tag=RELEASE["tag"], catalog_id=RELEASE["catalog_id"], sequence=RELEASE["sequence"],
                                         published_at=RELEASE["published_at"], expires_at=RELEASE["expires_at"])
    return raw


def placeholders(value: object) -> object:
    if isinstance(value, str):
        return value.replace("{pkg}", PKG).replace("{att}", ATT).replace("{version}", EVENT_HORIZON_VERSION)
    if isinstance(value, list):
        return [placeholders(item) for item in value]
    if isinstance(value, dict):
        return {key: placeholders(item) for key, item in value.items()}
    return value


def walk(document: object, dotted: str) -> tuple[object, object]:
    parts = [int(p) if p.isdigit() else p for p in dotted.split(".")]
    node = document
    for part in parts[:-1]:
        node = node[part]
    return node, parts[-1]


def set_path(document: object, dotted: str, value: object) -> None:
    parent, key = walk(document, dotted)
    if value is None:
        del parent[key]
    else:
        parent[key] = value


def apply_case(root: Path, case: dict) -> None:
    """Mutates the valid bundle at ``root`` as the corpus case describes."""
    case = placeholders(case)
    index_path = root / bundle.INDEX_NAME
    document = json.loads(index_path.read_text(encoding="utf-8"))
    for item in case.get("files", []):
        path = root / item["path"]
        if item["op"] == "append":
            path.write_bytes(path.read_bytes() + b"\0")
        elif item["op"] == "flip":
            data = path.read_bytes()
            path.write_bytes(data[:-1] + bytes([data[-1] ^ 1]))
        elif item["op"] == "delete":
            path.unlink()
        elif item["op"] == "add":
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(item["text"], encoding="utf-8")
        elif item["op"] == "copy":
            shutil.copyfile(path, root / item["to"])
        elif item["op"] == "write":
            path.write_bytes(item["text"].encode("utf-8"))
            if item.get("reindex"):
                for member in document["members"]:
                    for kind in ("package", "attribution"):
                        if member[kind]["path"] == item["path"]:
                            member[kind]["size"] = path.stat().st_size
                            member[kind]["sha256"] = hashlib.sha256(path.read_bytes()).hexdigest()
        else:
            raise AssertionError(f"unknown file op {item['op']}")
    if "append_member" in case:
        member = copy.deepcopy(document["members"][0])
        for dotted, value in case["append_member"].items():
            set_path(member, dotted, value)
        document["members"].append(member)
    for dotted, value in case.get("set", {}).items():
        set_path(document, dotted, value)
    for dotted, delta in case.get("add", {}).items():
        parent, key = walk(document, dotted)
        parent[key] += delta
    text = json.dumps(document, indent=2, ensure_ascii=False) + "\n"
    raw = case.get("raw", {})
    if "replace" in raw:
        old, new = raw["replace"]
        assert old in text, old
        text = text.replace(old, new, 1)
    if "prefix" in raw:
        text = raw["prefix"] + text
    data = text.encode("utf-8")
    if "pad_to" in raw:
        data = data.rstrip(b"\n") + b" " * (raw["pad_to"] - len(data)) + b"\n"
    index_path.write_bytes(data)


class BundleCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.shared = Path(tempfile.mkdtemp(prefix="lib-bundle-shared-"))
        release = built_release(cls.shared / "release")
        cls.catalog = catalog_bytes(release)
        (cls.shared / "catalog.json").write_bytes(cls.catalog)
        bundle.build_bundle(release, cls.shared / "catalog.json", cls.shared / "bundle", bundle_id=BUNDLE_ID)

    @classmethod
    def tearDownClass(cls) -> None:
        shutil.rmtree(cls.shared, ignore_errors=True)

    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="lib-bundle-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.bundle = self.tmp / "bundle"
        shutil.copytree(self.shared / "bundle", self.bundle)

    def refused(self, func, *args: object, **kwargs: object) -> str:
        with self.assertRaises(bundle.BundleError) as caught:
            func(*args, **kwargs)
        return caught.exception.code

    def verify_case(self, case: dict) -> dict:
        options = placeholders(case.get("verify", {}))
        return bundle.verify_bundle(self.bundle, catalog=self.catalog if options.get("catalog") else None,
                                    installed=options.get("installed"), now=options.get("now"))


class BundleFormatTests(BundleCase):
    def test_bundle_holds_only_contained_members_with_exact_digests_and_attribution(self) -> None:
        files = sorted(p.relative_to(self.bundle).as_posix() for p in self.bundle.rglob("*") if p.is_file())
        self.assertEqual(files, [ATT, "bundle-index.json", PKG])
        index = json.loads((self.bundle / "bundle-index.json").read_text(encoding="utf-8"))
        self.assertEqual((index["bundle_version"], index["bundle_id"]), ("1.0", BUNDLE_ID))
        self.assertEqual(index["source"]["catalog_sha256"], hashlib.sha256(self.catalog).hexdigest())
        [member] = index["members"]
        self.assertEqual((member["id"], member["version"], member["license"]), (PACKAGE_ID, EVENT_HORIZON_VERSION, "CC0-1.0"))
        for kind, path in (("package", PKG), ("attribution", ATT)):
            data = (self.bundle / path).read_bytes()
            self.assertEqual((member[kind]["path"], member[kind]["sha256"], member[kind]["size"]),
                             (path, hashlib.sha256(data).hexdigest(), len(data)))
        self.assertEqual(set(member["provenance"]), {"receipt_sha256", "source_revision", "engine_commit"})
        self.assertEqual(member["provenance"]["source_revision"], CLEAN_SOURCE["revision"])
        attribution = (self.bundle / ATT).read_text(encoding="utf-8")
        self.assertIn("CC0-1.0", attribution)
        self.assertIn("AsciiWall contributors", attribution)
        text = (self.bundle / "bundle-index.json").read_text(encoding="utf-8")
        for forbidden in ("file:", "://", "..", "\\", str(self.tmp), str(self.shared)):
            self.assertNotIn(forbidden, text)
        plan = bundle.verify_bundle(self.bundle, catalog=self.catalog, now="2027-01-01T00:00:00Z")
        self.assertEqual((plan["catalog_binding"], plan["freshness"]), ("verified", "fresh"))
        self.assertEqual([(m["path"], m["state"]) for m in plan["members"]], [(PKG, "new")])

    def test_index_is_canonical_and_validates_against_the_published_schema(self) -> None:
        raw = (self.bundle / "bundle-index.json").read_bytes()
        document = json.loads(raw)
        self.assertEqual(bundle.canonical_index(document), raw)
        result = validate_catalog.Result()
        validate_catalog.evaluate_schema(validate_catalog.load_schema(bundle.SCHEMA_PATH), document, "$", result)
        self.assertTrue(result.ok, result.diagnostics)

    def test_build_is_byte_reproducible(self) -> None:
        again = self.tmp / "again"
        bundle.build_bundle(self.shared / "release", self.shared / "catalog.json", again, bundle_id=BUNDLE_ID)
        for path in ("bundle-index.json", PKG, ATT):
            self.assertEqual((again / path).read_bytes(), (self.bundle / path).read_bytes(), path)

    def test_remote_catalog_schema_stays_https_only(self) -> None:
        schema = json.loads((ROOT / "schemas" / "catalog.schema.json").read_text(encoding="utf-8"))
        url = schema["properties"]["entries"]["items"]["properties"]["package"]["properties"]["url"]
        self.assertTrue(url["pattern"].startswith("^https://"), url)
        self.assertNotIn("file", json.dumps(url))
        index_schema = (ROOT / "schemas" / "offline-bundle.schema.json").read_text(encoding="utf-8")
        self.assertNotIn('"url"', index_schema)


class RepositoryCheckTests(unittest.TestCase):
    def test_schema_and_corpus_pass_the_repository_check(self) -> None:
        errors, notes = bundle.check()
        self.assertEqual(errors, [])
        self.assertIn("conformance case(s)", notes[0])

    def test_a_schema_that_admits_a_url_is_refused(self) -> None:
        schema = json.loads(bundle.SCHEMA_PATH.read_text(encoding="utf-8"))
        schema["properties"]["members"]["items"]["properties"]["package"]["properties"]["url"] = {
            "type": "string", "pattern": "^(?:https|file)://"}
        schema["properties"]["members"]["items"]["properties"]["package"]["properties"]["path"]["pattern"] = "^.+$"
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "offline-bundle.schema.json"
            path.write_text(json.dumps(schema), encoding="utf-8")
            with mock.patch.object(bundle, "SCHEMA_PATH", path):
                errors, _ = bundle.check()
        self.assertTrue(any("never names a URL" in e for e in errors), errors)
        self.assertTrue(any("package.path pattern" in e for e in errors), errors)


class MalformedBundleCorpusTests(BundleCase):
    def test_corpus_covers_every_required_failure(self) -> None:
        names = [case["name"] for case in CASES]
        self.assertEqual(len(names), len(set(names)))
        codes = {case["code"] for case in CASES}
        for code in ("E-PATH", "E-SIZE", "E-DIGEST", "E-MISSING-MEMBER", "E-DUPLICATE-MEMBER", "E-DUPLICATE-PATH",
                     "E-VERSION-CONFLICT", "E-BUDGET", "E-INVENTORY", "E-ATTRIBUTION", None):
            self.assertIn(code, codes)
        self.assertTrue(any("oversized index" in name for name in names))
        self.assertTrue(any("traversal" in name for name in names))

    def test_every_case(self) -> None:
        for case in CASES:
            with self.subTest(case=case["name"]):
                target = self.tmp / "case"
                shutil.rmtree(target, ignore_errors=True)
                shutil.copytree(self.shared / "bundle", target)
                self.bundle = target
                apply_case(target, case)
                if case["code"] is None:
                    self.assertTrue(self.verify_case(case)["members"])
                else:
                    self.assertEqual(self.refused(self.verify_case, case), case["code"])

    def test_cli_refuses_a_malformed_bundle_and_installs_nothing(self) -> None:
        apply_case(self.bundle, {"set": {"members.0.package.path": "packages/../../outside.asciiwall"}})
        calls: list[Path] = []
        with mock.patch.object(bundle, "offline_engine", lambda path: object()), \
                mock.patch.object(bundle, "engine_installed", lambda engine, root: []), \
                mock.patch.object(bundle, "engine_importer", lambda engine: lambda p, r: calls.append(p) or {"status": "ok"}):
            code = bundle.main(["import", str(self.bundle), "--engine-bin", "asciiwall.exe", "--data-root", str(self.tmp / "data")])
        self.assertEqual(code, 1)
        self.assertEqual(calls, [])
        self.assertEqual(bundle.main(["verify", str(self.bundle)]), 1)

    def test_a_link_inside_the_bundle_is_refused(self) -> None:
        outside = self.tmp / "outside"
        outside.mkdir()
        try:
            (self.bundle / "previews").symlink_to(outside, target_is_directory=True)
        except (OSError, NotImplementedError):
            self.skipTest("this host cannot create symbolic links")
        self.assertEqual(self.refused(bundle.verify_bundle, self.bundle), "E-LINK")


class BundleModerationTests(BundleCase):
    def withheld(self, sha256: str) -> list[dict]:
        return [{"id": "RD-2026-0009", "package": {"id": PACKAGE_ID, "version": EVENT_HORIZON_VERSION, "sha256": sha256},
                 "classification": "rights-dispute", "action": "withhold"}]

    def test_a_withheld_hash_never_enters_a_bundle(self) -> None:
        sha = json.loads((self.bundle / "bundle-index.json").read_text(encoding="utf-8"))["members"][0]["package"]["sha256"]
        self.assertEqual(self.refused(bundle.build_bundle, self.shared / "release", self.shared / "catalog.json", self.tmp / "b",
                                      bundle_id=BUNDLE_ID, withheld=self.withheld(sha)), "E-EMPTY")
        self.assertFalse((self.tmp / "b").exists() and any((self.tmp / "b").iterdir()))

    def test_verify_refuses_a_member_withheld_after_the_bundle_was_built(self) -> None:
        sha = json.loads((self.bundle / "bundle-index.json").read_text(encoding="utf-8"))["members"][0]["package"]["sha256"]
        self.assertEqual(self.refused(bundle.verify_bundle, self.bundle, withheld=self.withheld(sha)), "E-WITHHELD")
        self.assertTrue(bundle.verify_bundle(self.bundle, withheld=self.withheld("0" * 64))["members"])

    def test_a_member_removed_from_a_later_catalog_sequence_is_refused(self) -> None:
        sha = json.loads((self.bundle / "bundle-index.json").read_text(encoding="utf-8"))["members"][0]["package"]["sha256"]
        nxt, _ = moderation.next_catalog(self.catalog, self.withheld(sha), published_at="2026-12-16T00:00:00Z",
                                         expires_at="2027-03-16T00:00:00Z")
        index = json.loads((self.bundle / "bundle-index.json").read_text(encoding="utf-8"))
        index["source"].update(sequence=RELEASE["sequence"] + 1, catalog_sha256=hashlib.sha256(nxt).hexdigest(),
                               published_at="2026-12-16T00:00:00Z", expires_at="2027-03-16T00:00:00Z")
        (self.bundle / "bundle-index.json").write_bytes(bundle.canonical_index(index))
        self.assertEqual(self.refused(bundle.verify_bundle, self.bundle, catalog=nxt), "E-NOT-IN-CATALOG")

    def test_catalog_that_lists_nothing_from_the_release_yields_no_bundle(self) -> None:
        catalog = json.loads(self.catalog)
        catalog["entries"][0]["package"]["sha256"] = "6" * 64
        (self.tmp / "other.json").write_bytes(build_catalog.canonical_bytes(catalog))
        self.assertEqual(self.refused(bundle.build_bundle, self.shared / "release", self.tmp / "other.json", self.tmp / "b",
                                      bundle_id=BUNDLE_ID), "E-EMPTY")


class ImporterHandoffTests(BundleCase):
    """Every member reaches the normal import validator; failures before the commit phase install nothing."""

    def plan(self) -> dict:
        return bundle.verify_bundle(self.bundle)

    def snapshot(self, root: Path) -> dict[str, bytes]:
        return {p.relative_to(root).as_posix(): p.read_bytes() for p in root.rglob("*") if p.is_file()}

    def fake_importer(self, refuse: set[str] = frozenset(), fail_commit: bool = False):
        calls: list[tuple[str, str]] = []

        def run(package: Path, data_root: Path) -> dict:
            phase = "commit" if data_root == self.data_root else "stage"
            calls.append((phase, package.name))
            if package.name in refuse:
                raise RuntimeError("archive failed validation")
            if phase == "commit" and fail_commit:
                raise KeyboardInterrupt
            data_root.mkdir(parents=True, exist_ok=True)
            (data_root / package.name).write_bytes(package.read_bytes())
            return {"status": "ok", "result": {"id": PACKAGE_ID}}
        return run, calls

    def setUp(self) -> None:
        super().setUp()
        self.data_root = self.tmp / "data-root"
        self.data_root.mkdir()
        (self.data_root / "existing.asciiwall").write_bytes(b"an installed package that must survive")

    def test_valid_bundle_is_validated_in_scratch_then_committed(self) -> None:
        importer, calls = self.fake_importer()
        done = bundle.import_bundle(self.bundle, self.plan(), importer, self.data_root)
        name = PKG.rsplit("/", 1)[1]
        self.assertEqual(calls, [("stage", name), ("commit", name)])
        self.assertEqual([d["package"] for d in done], [PKG])
        self.assertEqual((self.data_root / name).read_bytes(), (self.bundle / PKG).read_bytes())
        self.assertEqual((self.data_root / "existing.asciiwall").read_bytes(), b"an installed package that must survive")

    def test_validator_refusal_leaves_the_data_root_untouched(self) -> None:
        before = self.snapshot(self.data_root)
        importer, calls = self.fake_importer(refuse={PKG.rsplit("/", 1)[1]})
        self.assertEqual(self.refused(bundle.import_bundle, self.bundle, self.plan(), importer, self.data_root), "E-IMPORT")
        self.assertEqual([c[0] for c in calls], ["stage"])
        self.assertEqual(self.snapshot(self.data_root), before)

    def test_cancel_before_commit_installs_nothing(self) -> None:
        before = self.snapshot(self.data_root)
        importer, calls = self.fake_importer()
        self.assertEqual(self.refused(bundle.import_bundle, self.bundle, self.plan(), importer, self.data_root,
                                      cancelled=lambda: True), "E-CANCELLED")
        self.assertEqual(calls, [])
        self.assertEqual(self.snapshot(self.data_root), before)

    def test_bytes_changed_after_verification_are_never_imported(self) -> None:
        plan = self.plan()
        package = self.bundle / PKG
        data = package.read_bytes()
        package.write_bytes(data[:-1] + bytes([data[-1] ^ 1]))
        before = self.snapshot(self.data_root)
        importer, calls = self.fake_importer()
        self.assertEqual(self.refused(bundle.import_bundle, self.bundle, plan, importer, self.data_root), "E-DIGEST")
        self.assertEqual(calls, [])
        self.assertEqual(self.snapshot(self.data_root), before)

    def test_interrupted_commit_reports_exactly_what_was_installed(self) -> None:
        importer, _ = self.fake_importer(fail_commit=True)
        with self.assertRaises(bundle.BundleError) as caught:
            bundle.import_bundle(self.bundle, self.plan(), importer, self.data_root)
        self.assertEqual(caught.exception.code, "E-COMMIT-PARTIAL")
        self.assertIn("after installing []", str(caught.exception))

    def test_already_installed_identical_member_is_skipped(self) -> None:
        sha = json.loads((self.bundle / "bundle-index.json").read_text(encoding="utf-8"))["members"][0]["package"]["sha256"]
        plan = bundle.verify_bundle(self.bundle, installed=[{"id": PACKAGE_ID, "version": EVENT_HORIZON_VERSION, "sha256": sha}])
        self.assertEqual(plan["members"][0]["state"], "already-installed")
        importer, calls = self.fake_importer()
        self.assertEqual(bundle.import_bundle(self.bundle, plan, importer, self.data_root), [])
        self.assertEqual(calls, [])


@unittest.skipUnless(os.environ.get("LIBRARY_ENGINE_BIN"), "set LIBRARY_ENGINE_BIN to the reviewed engine executable")
class RealEngineBundleTests(unittest.TestCase):
    """End to end through ``asciiwall --offline package import`` of the reviewed engine."""

    def setUp(self) -> None:
        from test_build_release import EVENT_HORIZON

        self.tmp = Path(tempfile.mkdtemp(prefix="lib-bundle-engine-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.engine_bin = Path(os.environ["LIBRARY_ENGINE_BIN"])
        build_library = load_script("build-library.py")
        engine = build_library.open_engine(self.engine_bin, ROOT / "schemas" / "engine-schema-lock.json")
        self.release = self.tmp / "release"
        with mock.patch.object(build_library, "git_source", lambda recipe: CLEAN_SOURCE):
            build_library.build_release([EVENT_HORIZON], self.release, engine)
        self.catalog = self.tmp / "catalog.json"
        self.catalog.write_bytes(catalog_bytes(self.release))
        self.bundle = self.tmp / "bundle"
        bundle.build_bundle(self.release, self.catalog, self.bundle, bundle_id=BUNDLE_ID)
        self.data_root = self.tmp / "data-root"

    def run_cli(self, *extra: str) -> int:
        return bundle.main(["import", str(self.bundle), "--engine-bin", str(self.engine_bin), "--data-root", str(self.data_root),
                            "--catalog", str(self.catalog), *extra])

    def installed(self) -> list[dict]:
        return bundle.engine_installed(bundle.offline_engine(self.engine_bin), self.data_root)

    def test_bundle_imports_through_the_normal_validator_and_is_idempotent(self) -> None:
        self.assertEqual(self.run_cli(), 0)
        sha = json.loads((self.bundle / "bundle-index.json").read_text(encoding="utf-8"))["members"][0]["package"]["sha256"]
        self.assertEqual(self.installed(), [{"id": PACKAGE_ID, "version": EVENT_HORIZON_VERSION, "sha256": sha}])
        before = {p: p.read_bytes() for p in self.data_root.rglob("*") if p.is_file()}
        plan = bundle.verify_bundle(self.bundle, installed=self.installed())
        self.assertEqual(plan["members"][0]["state"], "already-installed")
        self.assertEqual(self.run_cli(), 0)
        self.assertEqual({p: p.read_bytes() for p in self.data_root.rglob("*") if p.is_file()}, before)

    def test_engine_refusal_is_atomic_and_existing_packages_survive(self) -> None:
        self.assertEqual(self.run_cli(), 0)
        before = {p: p.read_bytes() for p in self.data_root.rglob("*") if p.is_file()}
        # A different archive under the same id and version: the importer must refuse before the engine sees it.
        index = json.loads((self.bundle / "bundle-index.json").read_text(encoding="utf-8"))
        package = self.bundle / PKG
        import zipfile
        with zipfile.ZipFile(package, "a") as archive:
            archive.writestr("notes.txt", "extra entry")
        index["members"][0]["package"].update(size=package.stat().st_size, sha256=hashlib.sha256(package.read_bytes()).hexdigest())
        (self.bundle / "bundle-index.json").write_bytes(bundle.canonical_index(index))
        self.assertEqual(bundle.main(["import", str(self.bundle), "--engine-bin", str(self.engine_bin),
                                      "--data-root", str(self.data_root)]), 1)
        self.assertEqual({p: p.read_bytes() for p in self.data_root.rglob("*") if p.is_file()}, before)
        # Into an empty data root, the engine's own validator refuses the undeclared entry in the scratch phase.
        fresh = self.tmp / "fresh-root"
        self.assertEqual(bundle.main(["import", str(self.bundle), "--engine-bin", str(self.engine_bin), "--data-root", str(fresh)]), 1)
        self.assertFalse(fresh.exists() and any(fresh.rglob("*.asciiwall")))


if __name__ == "__main__":
    unittest.main()
