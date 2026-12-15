"""LREL-004: the library 1.0 candidate bill of materials (``scripts/release-candidate.py``)."""
from __future__ import annotations

import copy
import json
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest import mock

from _support import ROOT, load_script
from test_build_catalog import CLEAN_SOURCE, built_release

candidate = load_script("release-candidate.py")
COMMIT = CLEAN_SOURCE["revision"]
BOM = ROOT / "reviews" / "gates" / "L3" / "release-candidate-1.0.json"
CHANGELOG = ROOT / "docs" / "releases" / "1-0-changelog.md"


def row(status: str = "approved", previews=("preview", "preview-portrait"), conformance: str = "imported-windows") -> dict:
    return {"id": "org.asciiwall.library.sample", "version": "1.0.0", "review": {"status": status},
            "previews": {role: {} for role in previews}, "resources": {"budget_findings": []}, "conformance": conformance}


CONFORMANCE = {"source_kinds": {k: {"status": "pass"} for k in ("scene", "image", "video", "ascii-clip", "rendered-video")},
               "platforms": {"windows": "exercised", "macos": "exercised", "linux": "exercised"}}


class BlockerTests(unittest.TestCase):
    def codes(self, rows, conformance=CONFORMANCE, rehearsal=None, environment="configured", keys=True) -> list[str]:
        with mock.patch.object(Path, "is_file", lambda self: keys if self.name == "catalog-signing-keys.json"
                               else Path.exists(self)):
            return [b["code"] for b in candidate.derive_blockers(rows, conformance, rehearsal or {"result": "pass"},
                                                                 environment)]

    def test_everything_resolved_has_no_blocker(self) -> None:
        self.assertEqual(self.codes([row()]), [])

    def test_each_missing_requirement_blocks(self) -> None:
        self.assertEqual(self.codes([row(status="pending")]), ["B-REVIEW"])
        self.assertEqual(self.codes([row(previews=("preview",))]), ["B-PREVIEW"])
        self.assertEqual(self.codes([row(conformance="not-in-conformance-run")]), ["B-CONFORMANCE"])
        self.assertEqual(self.codes([row()], rehearsal={"result": "fail"}), ["B-REHEARSAL"])
        self.assertEqual(self.codes([row()], environment="not configured"), ["B-ENVIRONMENT"])
        self.assertEqual(self.codes([row()], keys=False), ["B-SIGNING-KEY"])
        self.assertEqual(self.codes([row()], conformance=None), ["B-CONFORMANCE"])
        blocked = copy.deepcopy(CONFORMANCE)
        blocked["source_kinds"]["video"] = {"status": "blocked", "engine_probe": {"code": "cli.capability-unavailable"}}
        blocked["platforms"]["linux"] = "deferred by user decision"
        self.assertEqual(self.codes([row()], conformance=blocked), ["B-SOURCE-KINDS", "B-PLATFORMS"])

    def test_blockers_name_owners_and_start_unapproved(self) -> None:
        for item in candidate.derive_blockers([row(status="pending")], None, None, "not configured"):
            self.assertTrue(item["owner"])
            self.assertIsNone(item["approval"])


def bom(status: str = "candidate", blockers: list | None = None, review: str = "pending") -> dict:
    return {"bom_version": 1, "ticket": "LREL-004", "status": status, "library": {"revision": "a" * 40},
            "packages": [{"id": "org.asciiwall.library.sample", "review": {"status": review}}], "evidence": [],
            "blockers": [{"code": "B-REVIEW", "summary": "x", "owner": "@m", "approval": None}] if blockers is None else blockers}


NOTES = "# Notes\n\n## Downloadable wallpapers\n\n{}\n\n## Candidates\n\n`org.asciiwall.library.sample`\n"


class CheckTests(unittest.TestCase):
    def test_candidate_rules(self) -> None:
        self.assertEqual(candidate.check(bom(), strict=False), [])
        self.assertTrue(candidate.check(bom(status="ready-for-release"), strict=False))
        self.assertTrue(candidate.check(bom(blockers=[]), strict=False))
        self.assertEqual(candidate.check(bom(status="ready-for-release", blockers=[], review="approved"), strict=False), [])
        self.assertTrue(candidate.check(bom(status="ready-for-release", blockers=[]), strict=False))

    def test_release_notes_never_list_pending_wallpapers_as_downloadable(self) -> None:
        self.assertEqual(candidate.check(bom(), NOTES.format("None yet."), strict=False), [])
        self.assertTrue(candidate.check(bom(), NOTES.format("- `org.asciiwall.library.sample`"), strict=False))
        self.assertTrue(candidate.check(bom(), "# Notes without the section\n", strict=False))
        ready = bom(status="ready-for-release", blockers=[], review="approved")
        self.assertEqual(candidate.check(ready, NOTES.format("- `org.asciiwall.library.sample`"), strict=False), [])
        self.assertTrue(candidate.check(ready, NOTES.format("- `org.asciiwall.library.other`"), strict=False))

    @unittest.skipUnless(BOM.is_file(), "no committed LREL-004 bill of materials")
    def test_committed_bill_and_notes_are_consistent(self) -> None:
        document = json.loads(BOM.read_text(encoding="utf-8"))
        self.assertEqual(candidate.check(document, CHANGELOG.read_text(encoding="utf-8"), strict=False), [])
        self.assertEqual(document["status"], "candidate")


class AssembleTests(unittest.TestCase):
    def test_assemble_from_a_built_release(self) -> None:
        tmp = Path(tempfile.mkdtemp(prefix="lib-candidate-"))
        self.addCleanup(shutil.rmtree, tmp, True)
        release = built_release(tmp / "release")
        document = candidate.assemble(release, COMMIT, tmp / "kit", "not configured")
        self.assertEqual(document["status"], "candidate")
        [package] = document["packages"]
        self.assertEqual(package["source_kind"], "scene")
        self.assertIn("preview-portrait", package["previews"])
        self.assertEqual(document["offline_kit"]["packages"], 1)
        codes = {b["code"] for b in document["blockers"]}
        self.assertTrue({"B-REVIEW", "B-ENVIRONMENT", "B-SIGNING-KEY"} <= codes)
        with self.assertRaises(candidate.CandidateError):
            candidate.assemble(release, "e" * 40, tmp / "kit-2", "configured")


if __name__ == "__main__":
    unittest.main()
