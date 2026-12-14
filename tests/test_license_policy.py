"""License policy decision table (LLEG-001)."""
from __future__ import annotations

import json
from pathlib import Path
import re
import shutil
import tempfile
import unittest

from _support import ROOT, load_script

policy = load_script("check-license-policy.py")
FIXTURES = ROOT / "tests" / "license-fixtures" / "policy"
DOC = (ROOT / "docs" / "license-policy.md").read_text(encoding="utf-8")


class LicensePolicyTests(unittest.TestCase):
    def test_every_fixture_matches_the_decision_table(self) -> None:
        count, errors = policy.fixture_errors()
        self.assertEqual(errors, [])
        self.assertGreaterEqual(count, 20)

    def test_required_classes_are_covered_by_fixtures(self) -> None:
        classes = {policy.evaluate(json.loads(p.read_text(encoding="utf-8"))["submission"]).policy_class
                   for p in FIXTURES.glob("*.json")}
        for required in ("original", "cc0", "cc-by", "cc-by-sa", "license-ref", "uncertain", "nc-nd",
                         "search-engine", "branded-media", "silent-relicense"):
            self.assertIn(required, classes)

    def test_every_reason_code_is_documented(self) -> None:
        for code in policy.REASONS:
            self.assertIn(f"`{code}`", DOC, f"{code} missing from docs/license-policy.md")

    def test_documented_walkthrough_fixtures_exist(self) -> None:
        section = DOC.split("## Walkthrough of the Review Cases", 1)[1].split("\n## ", 1)[0]
        names = re.findall(r"`([a-z0-9-]+\.json)`", section)
        self.assertGreaterEqual(len(names), 6)
        for name in names:
            self.assertTrue((FIXTURES / name).is_file(), name)

    def test_only_accept_proceeds_and_disputes_stay_unpublishable(self) -> None:
        for path in FIXTURES.glob("*.json"):
            fixture = json.loads(path.read_text(encoding="utf-8"))
            decision = policy.evaluate(fixture["submission"])
            if "L-UNCERTAIN" in decision.reasons or "L-SEARCH-ENGINE" in decision.reasons:
                self.assertNotEqual(decision.outcome, "accept", path.name)

    def test_repository_license_never_relicenses_assets(self) -> None:
        for license_id in ("inherit", "repository", "same-as-repository"):
            decision = policy.evaluate({"asset": "a.png", "role": "source", "origin": "original",
                                        "license": license_id, "evidence": {"author_declaration": True}})
            self.assertEqual(decision.outcome, "reject")
            self.assertIn("L-SILENT-RELICENSE", decision.reasons)

    def test_metadata_example_declares_per_asset_licenses(self) -> None:
        block = DOC.split("```json", 1)[1].split("```", 1)[0]
        example = json.loads(block)
        self.assertTrue(all("license" in asset for asset in example["assets"]))

    def test_search_engine_origin_is_detected_from_url(self) -> None:
        decision = policy.evaluate({"asset": "a.png", "role": "source", "origin": "third-party", "license": "CC0-1.0",
                                    "evidence": {"origin_url": "https://images.google.com/imgres?x=1",
                                                 "license_file": "licenses/cc0-1.0.txt"}})
        self.assertEqual(decision.outcome, "reject")

    def test_malformed_submissions_are_rejected_not_raised(self) -> None:
        for submission in (None, [], {"bogus": 1}, {"evidence": []}, {"role": "virus"}):
            self.assertEqual(policy.evaluate(submission).outcome, "reject")

    def test_fixture_runner_detects_a_wrong_expectation(self) -> None:
        tmp = Path(tempfile.mkdtemp(prefix="policy-"))
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        fixture = json.loads((FIXTURES / "nc-source.json").read_text(encoding="utf-8"))
        fixture["expected"]["outcome"] = "accept"
        (tmp / "nc-source.json").write_text(json.dumps(fixture), encoding="utf-8")
        _, errors = policy.fixture_errors(tmp)
        self.assertTrue(errors)


if __name__ == "__main__":
    unittest.main()
