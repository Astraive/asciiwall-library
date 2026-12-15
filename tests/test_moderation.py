"""LCOM-003: maintainers, hash-specific advisories and non-destructive moderation sequences."""
from __future__ import annotations

import copy
import json
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest import mock

from _support import ROOT, load_script

moderation = load_script("check-moderation.py")
validate_catalog = load_script("validate-catalog.py")
build_catalog = load_script("build-catalog.py")
FIXTURES = ROOT / "tests" / "catalog-fixtures" / "moderation"
LOGINS = {"@NeerajCodz"}


def advisories() -> list[dict]:
    loaded, errors = moderation.load_advisories(FIXTURES / "advisories", LOGINS)
    assert not errors, errors
    return loaded


def maintainers() -> dict:
    return json.loads((ROOT / "reviews" / "maintainers.json").read_text(encoding="utf-8"))


class RecordTests(unittest.TestCase):
    def test_committed_records_pass(self) -> None:
        errors, notes = moderation.check()
        self.assertEqual(errors, [])
        recipes = [path for path in (ROOT / "wallpapers").iterdir() if path.is_dir()]
        self.assertIn(f"{len(recipes)} curated candidate record(s)", notes[0])

    def test_tabletop_advisories_are_valid_and_distinct(self) -> None:
        loaded = advisories()
        self.assertEqual(sorted((a["classification"], a["action"]) for a in loaded),
                         [("compromised", "withdraw"), ("quality", "de-recommend"), ("unsupported", "de-recommend")])
        self.assertTrue(all(a["local_files"] == "untouched" for a in loaded))
        self.assertEqual(len({a["package"]["sha256"] for a in loaded}), 3)

    def test_invalid_advisory_corpus(self) -> None:
        corpus = json.loads((FIXTURES / "invalid-advisories.json").read_text(encoding="utf-8"))
        for case in corpus["cases"]:
            with self.subTest(case["name"]):
                doc = json.loads((FIXTURES / "advisories" / case["base"]).read_text(encoding="utf-8"))
                doc.update(copy.deepcopy(case["patch"]))
                errors = moderation.advisory_errors(doc, case["name"], LOGINS)
                self.assertTrue(any(case["error"] in error for error in errors), errors)

    def test_one_hash_cannot_carry_two_classifications(self) -> None:
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, True)
        for path in (FIXTURES / "advisories").glob("*.json"):
            shutil.copy(path, tmp / path.name)
        twin = json.loads((tmp / "adv-2026-0002.json").read_text(encoding="utf-8"))
        twin.update(id="ADV-2026-0009", classification="compromised", action="withdraw", severity="high", reported_via="security")
        (tmp / "adv-2026-0009.json").write_text(json.dumps(twin), encoding="utf-8")
        _, errors = moderation.load_advisories(tmp, LOGINS)
        self.assertTrue(any("already classified quality" in e for e in errors), errors)

    def test_candidates_require_identity_credit_maintainer_and_current_compatibility(self) -> None:
        doc = maintainers()
        cand = doc["candidates"][0]
        cand.update(version="9.9.9", credit="somebody else", maintainer="@nobody", compatibility="live everywhere",
                    package_sha256="unknown")
        _, errors = moderation.maintainers_errors(doc)
        for needle in ("identity must equal the recipe", "quote the credit line", "must be a listed maintainer",
                       "stale; the matrix says", "reproducible archive digest"):
            self.assertTrue(any(needle in e for e in errors), (needle, errors))
        doc = maintainers()
        doc["candidates"] = []
        self.assertTrue(any("every curated recipe needs exactly one entry" in e for e in moderation.maintainers_errors(doc)[1]))
        doc = maintainers()
        doc["routes"]["security"]["private"] = False
        self.assertTrue(any("private channel" in e for e in moderation.maintainers_errors(doc)[1]))

    def test_candidate_digest_is_checked_against_a_release(self) -> None:
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, True)
        (tmp / "receipts").mkdir()
        candidates = maintainers()["candidates"]
        receipts = [{"package": {"id": c["package_id"], "version": c["version"]}, "artifact": {"sha256": "0" * 64}} for c in candidates]

        def write() -> None:
            for index, receipt in enumerate(receipts):
                (tmp / "receipts" / f"r{index}.json").write_text(json.dumps(receipt), encoding="utf-8")

        write()
        self.assertEqual(len(moderation.verify_candidates(maintainers(), tmp)), len(candidates))
        for receipt, cand in zip(receipts, candidates):
            receipt["artifact"]["sha256"] = cand["package_sha256"]
        write()
        self.assertEqual(moderation.verify_candidates(maintainers(), tmp), [])
        receipts[1]["artifact"]["sha256"] = "0" * 64
        write()
        self.assertEqual(len(moderation.verify_candidates(maintainers(), tmp)), 1)


class NextCatalogTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="lib-moderation-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.release = self.tmp / "release"
        self.local = self.tmp / "local-library"
        self.release.mkdir()
        self.local.mkdir()
        shutil.copy(FIXTURES / "catalog-seq-1.json", self.release / "catalog.json")
        (self.release / "signal-noise-2.0.0.asciiwall").write_bytes(b"historic immutable bytes")
        (self.local / "signal-noise-2.0.0").mkdir()
        (self.local / "signal-noise-2.0.0" / "manifest.json").write_text("{}", encoding="utf-8")

    def run_cli(self, *extra: str) -> int:
        return moderation.main(["next-catalog", "--previous", str(self.release / "catalog.json"),
                                "--advisories", str(FIXTURES / "advisories"), "--published-at", "2026-12-15T00:00:00Z",
                                "--expires-at", "2027-01-14T00:00:00Z", *extra])

    def test_tabletop_produces_the_expected_next_sequence(self) -> None:
        expected = json.loads((FIXTURES / "expected.json").read_text(encoding="utf-8"))
        previous = (FIXTURES / "catalog-seq-1.json").read_bytes()
        raw, receipt = moderation.next_catalog(previous, advisories(), published_at="2026-12-15T00:00:00Z",
                                               expires_at="2027-01-14T00:00:00Z")
        result = validate_catalog.validate_bytes(raw, policy="structural")
        self.assertTrue(result.ok, result.diagnostics)
        self.assertEqual(result.catalog["sequence"], expected["next_sequence"])
        self.assertEqual([[e["id"], e["version"]] for e in result.catalog["entries"]], expected["kept"])
        self.assertEqual([[r["id"], r["version"], r["classification"], r["action"]] for r in receipt["removed"]],
                         expected["removed"])
        self.assertEqual(previous, (FIXTURES / "catalog-seq-1.json").read_bytes())

    def test_cli_proves_historic_and_local_files_unchanged(self) -> None:
        before_release = sorted(p.read_bytes() for p in self.release.iterdir())
        out = self.tmp / "out"
        self.assertEqual(self.run_cli("--out", str(out), "--release", str(self.release), "--local-root", str(self.local)), 0)
        receipt = json.loads((out / "moderation-receipt.json").read_text(encoding="utf-8"))
        self.assertEqual(receipt["local_files"], "untouched")
        self.assertEqual(set(receipt["unchanged"]), {"release", "local-library"})
        self.assertEqual(before_release, sorted(p.read_bytes() for p in self.release.iterdir()))
        self.assertTrue((self.local / "signal-noise-2.0.0" / "manifest.json").is_file())

    def test_output_inside_guarded_trees_is_refused(self) -> None:
        self.assertEqual(self.run_cli("--out", str(self.release / "next"), "--release", str(self.release)), 1)
        self.assertEqual(self.run_cli("--out", str(self.local / "next"), "--local-root", str(self.local)), 1)

    def test_ledger_refuses_reusing_a_sequence_for_other_bytes(self) -> None:
        ledger_path = self.tmp / "ledger.json"
        self.assertEqual(self.run_cli("--out", str(self.tmp / "a"), "--ledger", str(ledger_path), "--record"), 0)
        self.assertEqual(json.loads(ledger_path.read_text(encoding="utf-8"))["releases"][0]["sequence"], 2)
        # Retrying with the identical decision reproduces the same bytes and is accepted.
        self.assertEqual(self.run_cli("--out", str(self.tmp / "b"), "--ledger", str(ledger_path)), 0)
        # A different decision at the same sequence would be different bytes: refused.
        ledger = build_catalog.load_ledger(ledger_path)
        with self.assertRaises(moderation.ModerationError) as caught:
            moderation.next_catalog((FIXTURES / "catalog-seq-1.json").read_bytes(), advisories()[:1],
                                    published_at="2026-12-15T00:00:00Z", expires_at="2027-01-14T00:00:00Z", ledger=ledger)
        self.assertEqual(caught.exception.code, "M-SEQUENCE")

    def test_no_matching_hash_is_not_a_silent_success(self) -> None:
        other = copy.deepcopy(advisories())
        for advisory in other:
            advisory["package"]["sha256"] = "f" * 64
        with self.assertRaises(moderation.ModerationError) as caught:
            moderation.next_catalog((FIXTURES / "catalog-seq-1.json").read_bytes(), other,
                                    published_at="2026-12-15T00:00:00Z", expires_at="2027-01-14T00:00:00Z")
        self.assertEqual(caught.exception.code, "M-NO-CHANGE")

    def test_cannot_publish_before_the_previous_catalog(self) -> None:
        with self.assertRaises(moderation.ModerationError) as caught:
            moderation.next_catalog((FIXTURES / "catalog-seq-1.json").read_bytes(), advisories(),
                                    published_at="2026-11-01T00:00:00Z", expires_at="2026-11-20T00:00:00Z")
        self.assertEqual(caught.exception.code, "M-TIME")


class CatalogBuildModerationTests(unittest.TestCase):
    def test_build_catalog_excludes_an_advised_archive(self) -> None:
        from test_build_catalog import RELEASE, built_release

        tmp = Path(tempfile.mkdtemp(prefix="lib-moderation-build-"))
        self.addCleanup(shutil.rmtree, tmp, True)
        release = built_release(tmp / "release")
        receipt = json.loads(next((release / "receipts").glob("*.json")).read_text(encoding="utf-8"))
        advisory = copy.deepcopy(advisories()[2])
        advisory["package"] = {"id": receipt["package"]["id"], "version": receipt["package"]["version"],
                               "sha256": receipt["artifact"]["sha256"]}
        with self.assertRaises(build_catalog.CatalogError) as caught:
            build_catalog.build_catalog(release, tag=RELEASE["tag"], catalog_id=RELEASE["catalog_id"], sequence=1,
                                        published_at=RELEASE["published_at"], expires_at=RELEASE["expires_at"],
                                        advisories=[advisory])
        self.assertIn("under an advisory", str(caught.exception))
        raw, out = build_catalog.build_catalog(release, tag=RELEASE["tag"], catalog_id=RELEASE["catalog_id"], sequence=1,
                                               published_at=RELEASE["published_at"], expires_at=RELEASE["expires_at"],
                                               advisories=advisories())
        self.assertEqual(out["moderated"], [])
        self.assertEqual(out["catalog"]["entries"], 1)


if __name__ == "__main__":
    unittest.main()
