"""CAT-003: catalogs derived from ArtifactReceipts and final bytes, monotonic sequences, trusted recheck."""
from __future__ import annotations

import json
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest import mock

from _support import EVENT_HORIZON_VERSION, ROOT, load_script
from test_build_release import EVENT_HORIZON, ScriptedEngine, image_fixture

build_library = load_script("build-library.py")
build_catalog = load_script("build-catalog.py")
validate_catalog = load_script("validate-catalog.py")
signature = load_script("catalog-signature.py")
CatalogError = build_catalog.CatalogError
CLEAN_SOURCE = {"repository": "Astraive/asciiwall-library", "revision": "0123456789abcdef0123456789abcdef01234567",
                "recipe": "wallpapers/event-horizon", "recipe_clean": True}
RELEASE = {"tag": "library-2026.12.15", "catalog_id": "org.asciiwall.library.curated", "sequence": 3,
           "published_at": "2026-12-15T00:00:00Z", "expires_at": "2027-03-15T00:00:00Z"}


def built_release(root: Path, recipes: list[Path] | None = None, **kwargs: object) -> Path:
    with mock.patch.object(build_library, "git_source", lambda recipe: dict(CLEAN_SOURCE, recipe=f"wallpapers/{recipe.name}")):
        build_library.build_release(recipes or [EVENT_HORIZON], root, ScriptedEngine(), **kwargs)
    return root


class CatalogCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.shared = Path(tempfile.mkdtemp(prefix="lib-catalog-shared-"))
        built_release(cls.shared / "release")

    @classmethod
    def tearDownClass(cls) -> None:
        shutil.rmtree(cls.shared, ignore_errors=True)

    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="lib-catalog-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.release = self.tmp / "release"
        shutil.copytree(self.shared / "release", self.release)
        self.receipt_path = self.release / "receipts" / f"event-horizon-{EVENT_HORIZON_VERSION}.json"

    def build(self, **override: object) -> tuple[bytes, dict]:
        options = dict(RELEASE, **override)
        ledger = options.pop("ledger", None)
        return build_catalog.build_catalog(self.release, tag=options["tag"], catalog_id=options["catalog_id"],
                                           sequence=options["sequence"], published_at=options["published_at"],
                                           expires_at=options["expires_at"], ledger=ledger)

    def refused(self, **override: object) -> str:
        with self.assertRaises(CatalogError) as caught:
            self.build(**override)
        return caught.exception.code

    def edit_receipt(self, change) -> None:
        receipt = json.loads(self.receipt_path.read_text(encoding="utf-8"))
        change(receipt)
        self.receipt_path.write_text(json.dumps(receipt, indent=2), encoding="utf-8")


class CatalogBuildTests(CatalogCase):
    def test_catalog_matches_final_bytes_and_validates_independently(self) -> None:
        raw, receipt = self.build()
        result = validate_catalog.validate_bytes(raw, policy="curated")
        self.assertTrue(result.ok, result.diagnostics)
        [entry] = result.catalog["entries"]
        package = self.release / "packages" / f"event-horizon-{EVENT_HORIZON_VERSION}.asciiwall"
        preview = self.release / "previews" / f"event-horizon-{EVENT_HORIZON_VERSION}-preview.png"
        self.assertEqual((entry["package"]["sha256"], entry["package"]["size"]), build_catalog.file_digest(package, "p"))
        self.assertEqual((entry["preview"]["sha256"], entry["preview"]["size"]), build_catalog.file_digest(preview, "p"))
        self.assertEqual(entry["package"]["url"],
                         "https://github.com/Astraive/asciiwall-library/releases/download/library-2026.12.15/"
                         f"event-horizon-{EVENT_HORIZON_VERSION}.asciiwall")
        self.assertEqual((entry["id"], entry["version"], entry["source_kind"]),
                         ("org.asciiwall.library.event-horizon", EVENT_HORIZON_VERSION, "scene"))
        self.assertEqual(entry["features_required"], ["scene-v1", "scene-event-horizon-v2"])
        self.assertEqual(receipt["catalog"]["entries"], 1)
        self.assertEqual(receipt["catalog"]["sequence_status"], "new")
        self.assertEqual(raw, self.build()[0], "one release has exactly one canonical byte form")
        self.assertEqual(raw, build_catalog.canonical_bytes(json.loads(raw)))

    def test_signed_bytes_verify_and_any_edit_breaks_them(self) -> None:
        raw, _ = self.build()
        trust = signature.load_trusted_keys(ROOT / "tests" / "catalog-fixtures" / "signature" / "trusted-keys.json")
        key = trust["org.asciiwall.library.test-catalog-1"]
        envelope = signature.sign_catalog(raw, key)
        self.assertTrue(validate_catalog.validate_bytes(raw, envelope=envelope, trusted_keys=trust).ok)
        edited = raw.replace(b'"sequence": 3', b'"sequence": 4')
        self.assertEqual(validate_catalog.validate_bytes(edited, envelope=envelope, trusted_keys=trust).diagnostics[0].code,
                         "signature_invalid")

    def test_changed_package_or_preview_bytes_invalidate_the_build(self) -> None:
        for name in (f"packages/event-horizon-{EVENT_HORIZON_VERSION}.asciiwall", f"previews/event-horizon-{EVENT_HORIZON_VERSION}-preview.png",
                     f"previews/event-horizon-{EVENT_HORIZON_VERSION}-fallback.png"):
            with self.subTest(file=name):
                path = self.release / name
                original = path.read_bytes()
                path.write_bytes(original[:-1] + bytes([original[-1] ^ 1]))
                self.assertEqual(self.refused(), "E-TAMPERED")
                path.write_bytes(original)
        (self.release / "packages" / f"event-horizon-{EVENT_HORIZON_VERSION}.asciiwall").unlink()
        self.assertEqual(self.refused(), "E-MISSING")

    def test_duplicate_and_conflicting_receipts_block_publication(self) -> None:
        shutil.copy(self.receipt_path, self.release / "receipts" / "event-horizon-copy.json")
        self.assertEqual(self.refused(), "E-DUPLICATE")
        conflict = json.loads(self.receipt_path.read_text(encoding="utf-8"))
        package = self.release / "packages" / f"event-horizon-{EVENT_HORIZON_VERSION}.asciiwall"
        other = self.release / "packages" / f"event-horizon-{EVENT_HORIZON_VERSION}-rebuilt.asciiwall"
        other.write_bytes(package.read_bytes() + b"\0")
        conflict["artifact"] = {"path": f"packages/event-horizon-{EVENT_HORIZON_VERSION}-rebuilt.asciiwall",
                                "sha256": build_catalog.file_digest(other, "o")[0], "size": other.stat().st_size}
        (self.release / "receipts" / "event-horizon-copy.json").write_text(json.dumps(conflict), encoding="utf-8")
        self.assertEqual(self.refused(), "E-CONFLICT")

    def test_receipt_gaps_block_publication(self) -> None:
        cases = {
            "E-NO-PREVIEW": lambda r: r.update(previews=[p for p in r["previews"] if p["role"] != "preview"]),
            "E-UNVALIDATED": lambda r: r["validation"]["engine_validate"].update(valid=False),
            "E-NOT-PUBLISHABLE": lambda r: r["validation"].update(curation="fixture"),
            "E-PLACEHOLDER": lambda r: r["artifact"].update(sha256="a" * 64),
            "E-RECEIPT-MISMATCH": lambda r: r["package"].update(name="Renamed Without Rebuild"),
            "E-PIN": lambda r: r["engine"].update(commit="f" * 39 + "0"),
            "E-PROVENANCE": lambda r: r["source"].update(recipe_clean=False),
            "E-RECEIPT": lambda r: r.update(signed_off_by="author"),
        }
        original = self.receipt_path.read_bytes()
        for code, change in cases.items():
            with self.subTest(code=code):
                self.receipt_path.write_bytes(original)
                self.edit_receipt(change)
                self.assertEqual(self.refused(), code)
        self.receipt_path.write_bytes(original)
        self.receipt_path.unlink()
        self.assertEqual(self.refused(), "E-MISSING")

    def test_fixture_receipts_never_enter_a_catalog(self) -> None:
        release = built_release(self.tmp / "fixture-release", [image_fixture(self.tmp / "src")], allow_fixture=True)
        with self.assertRaises(CatalogError) as caught:
            build_catalog.build_catalog(release, tag=RELEASE["tag"], catalog_id=RELEASE["catalog_id"], sequence=1,
                                        published_at=RELEASE["published_at"], expires_at=RELEASE["expires_at"])
        self.assertEqual(caught.exception.code, "E-NOT-PUBLISHABLE")

    def test_source_build_engine_receipts_never_enter_a_catalog(self) -> None:
        engine = ScriptedEngine()
        engine.identity_kind = "source-build"  # an engine compiled in CI whose bytes are not the reviewed digest
        with mock.patch.object(build_library, "git_source", lambda recipe: dict(CLEAN_SOURCE)):
            [receipt] = build_library.build_release([EVENT_HORIZON], self.tmp / "ci-release", engine)
        self.assertEqual(receipt["engine"]["identity"], "source-build")
        with self.assertRaises(CatalogError) as caught:
            build_catalog.build_catalog(self.tmp / "ci-release", tag=RELEASE["tag"], catalog_id=RELEASE["catalog_id"],
                                        sequence=1, published_at=RELEASE["published_at"], expires_at=RELEASE["expires_at"])
        self.assertEqual(caught.exception.code, "E-PIN")
        self.assertEqual(json.loads(self.receipt_path.read_text(encoding="utf-8"))["engine"]["identity"], "reviewed-digest")

    def test_release_inputs_are_checked(self) -> None:
        self.assertEqual(self.refused(tag="latest"), "E-RELEASE")
        self.assertEqual(self.refused(expires_at="2026-12-14T00:00:00Z"), "E-TIME")
        self.assertEqual(self.refused(expires_at="2028-12-14T00:00:00Z"), "E-TIME")
        self.assertEqual(self.refused(published_at="2026-02-30T00:00:00Z"), "E-TIME")
        self.assertEqual(self.refused(sequence=0), "E-SEQUENCE")


class SequenceLedgerTests(CatalogCase):
    def test_sequences_are_monotonic_and_never_reused_for_other_bytes(self) -> None:
        raw, receipt = self.build()
        ledger = build_catalog.record_release(build_catalog.load_ledger(None), receipt)
        self.assertEqual([item["sequence"] for item in ledger["releases"]], [3])
        retry_raw, retry = self.build(ledger=ledger)
        self.assertEqual((retry_raw, retry["catalog"]["sequence_status"]), (raw, "retry"))
        self.assertEqual(build_catalog.record_release(ledger, retry), ledger)
        self.assertEqual(self.refused(ledger=ledger, published_at="2026-12-16T00:00:00Z"), "E-SEQUENCE-REUSE")
        self.assertEqual(self.refused(ledger=ledger, sequence=2), "E-SEQUENCE")
        self.assertEqual(self.refused(ledger=ledger, sequence=4, published_at="2026-12-01T00:00:00Z"), "E-SEQUENCE")
        _, nxt = self.build(ledger=ledger, sequence=4, published_at="2026-12-20T00:00:00Z")
        self.assertEqual(nxt["catalog"]["sequence_status"], "new")

    def test_ledger_file_is_closed_and_ordered(self) -> None:
        path = self.tmp / "ledger.json"
        path.write_text(json.dumps({"ledger_version": 1, "releases": [], "note": "x"}), encoding="utf-8")
        with self.assertRaises(CatalogError):
            build_catalog.load_ledger(path)
        item = {"catalog_id": "c", "sequence": 2, "sha256": "1" * 64, "size": 1, "published_at": "2026-01-01T00:00:00Z",
                "expires_at": "2026-02-01T00:00:00Z", "release_tag": "library-2026.01.01"}
        path.write_text(json.dumps({"ledger_version": 1, "releases": [item, dict(item, sequence=1)]}), encoding="utf-8")
        with self.assertRaises(CatalogError):
            build_catalog.load_ledger(path)


class TrustedBoundaryTests(CatalogCase):
    def test_trusted_job_rehashes_every_artifact_named_by_the_catalog(self) -> None:
        raw, receipt = self.build()
        (self.release / "catalog.json").write_bytes(raw)
        (self.release / "catalog-receipt.json").write_text(json.dumps(receipt), encoding="utf-8")
        self.assertEqual(build_catalog.verify_release(self.release / "catalog.json", self.release,
                                                      self.release / "catalog-receipt.json"), 2)
        preview = self.release / "previews" / f"event-horizon-{EVENT_HORIZON_VERSION}-preview.png"
        preview.write_bytes(preview.read_bytes() + b"forged")
        with self.assertRaises(CatalogError) as caught:
            build_catalog.verify_release(self.release / "catalog.json", self.release)
        self.assertEqual(caught.exception.code, "E-TAMPERED")
        (self.release / "catalog.json").write_bytes(raw.replace(b"\n", b"\r\n"))
        with self.assertRaises(CatalogError) as caught:
            build_catalog.verify_release(self.release / "catalog.json", self.release, self.release / "catalog-receipt.json")
        self.assertEqual(caught.exception.code, "E-TAMPERED")

    def test_cli_build_and_verify(self) -> None:
        out = self.tmp / "out"
        ledger = self.tmp / "ledger.json"
        args = ["build", "--release", str(self.release), "--release-tag", RELEASE["tag"], "--catalog-id",
                RELEASE["catalog_id"], "--sequence", "1", "--published-at", RELEASE["published_at"], "--expires-at",
                RELEASE["expires_at"], "--ledger", str(ledger), "--record", "--out", str(out)]
        self.assertEqual(build_catalog.main(args), 0)
        self.assertEqual(json.loads(ledger.read_text())["releases"][0]["sequence"], 1)
        shutil.copytree(self.release / "packages", out / "packages")
        shutil.copytree(self.release / "previews", out / "previews")
        self.assertEqual(build_catalog.main(["verify", "--catalog", str(out / "catalog.json"), "--release", str(out),
                                             "--receipt", str(out / "catalog-receipt.json")]), 0)


if __name__ == "__main__":
    unittest.main()
