"""Human curation, accessibility and permission review records (LCOM-002)."""
from __future__ import annotations

import copy
import json
from pathlib import Path
import shutil
import tempfile
import unittest

from _support import ROOT, load_script

reviews = load_script("check-reviews.py")
ENVIRONMENT = {
    "os": "Windows 11 Home 10.0.26300",
    "hardware": "reference laptop, x86_64",
    "host": "asciiwall desktop daemon, single monitor",
    "app_build": "asciiwall 0.1.0 at the pinned commit",
    "limitations": "",
}


class ReviewRecordTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="reviews-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        shutil.copytree(ROOT / "wallpapers" / "matrix-rain", self.tmp / "wallpapers" / "matrix-rain")
        (self.tmp / "collections").mkdir()
        self.facts = reviews.recipe_facts(self.tmp / "wallpapers" / "matrix-rain")
        self.pending = reviews.pending_record("matrix-rain", ["Click feed denied still produces ordinary rain"], self.tmp)

    def write(self, record: dict) -> Path:
        path = self.tmp / "reviews" / "matrix-rain" / f"{record['package']['version']}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(record, indent=2), encoding="utf-8")
        return path

    def codes(self, record: dict) -> list[str]:
        errors, _ = reviews.check_record(self.write(record), self.facts, self.tmp)
        return errors

    def approved(self) -> dict:
        record = copy.deepcopy(self.pending)
        record.update(status="approved", reviewer="@curator", reviewed_at="2026-12-15", environment=dict(ENVIRONMENT),
                      status_reason="All observations passed on the reference host.")
        for section in reviews.SECTIONS:
            for key in record[section]:
                record[section][key] = {"result": "pass", "notes": "Observed on the reference host."}
        record["rights"] = {"decision": "accepted", "notes": "Original CC0 work; ledger complete."}
        for case in record["recipe_cases"]:
            case.update(result="pass", notes="Observed.")
        return record

    def test_committed_records_pass_and_stay_pending(self) -> None:
        count, errors, pending = reviews.review_findings()
        self.assertEqual(errors, [])
        self.assertGreaterEqual(count, 2)
        self.assertTrue(any("matrix-rain/1.0.0.json" in note for note in pending))

    def test_pending_record_is_bound_to_the_receipt(self) -> None:
        self.assertEqual(self.codes(self.pending), [])
        self.assertEqual(self.pending["source"]["engine_receipt_sha256"], self.facts["receipt_sha256"])

    def test_stale_binding_is_rejected(self) -> None:
        record = copy.deepcopy(self.pending)
        record["source"]["engine_receipt_sha256"] = "0" * 64
        self.assertTrue(any(e.startswith("RV-STALE") for e in self.codes(record)))

    def test_pending_record_names_no_reviewer(self) -> None:
        record = copy.deepcopy(self.pending)
        record["reviewer"] = "@curator"
        self.assertTrue(any(e.startswith("RV-REVIEWER") for e in self.codes(record)))

    def test_complete_approval_passes(self) -> None:
        self.assertEqual(self.codes(self.approved()), [])

    def test_approval_needs_a_named_human(self) -> None:
        for reviewer in (None, "curator", "@renovate[bot]"):
            with self.subTest(reviewer=reviewer):
                record = self.approved()
                record["reviewer"] = reviewer
                self.assertTrue(any(e.startswith("RV-REVIEWER") for e in self.codes(record)))

    def test_failed_stop_blocks_approval(self) -> None:
        record = self.approved()
        record["playback"]["apply_stop"] = {"result": "fail", "notes": "Stop left the last frame on the desktop."}
        self.assertTrue(any("apply_stop" in e and e.startswith("RV-APPROVAL") for e in self.codes(record)))

    def test_reactive_candidate_needs_observer_denied_playback(self) -> None:
        record = self.approved()
        record["permissions"]["observer_denied"] = {"result": "not-applicable", "notes": "skipped"}
        self.assertTrue(any("observer_denied must pass" in e for e in self.codes(record)))

    def test_featured_candidate_needs_both_layouts_and_low_power(self) -> None:
        self.assertTrue(self.facts["featured"])
        record = self.approved()
        record["layouts"]["portrait"] = {"result": "not-applicable", "notes": "not tried"}
        self.assertTrue(any("layouts.portrait must pass" in e for e in self.codes(record)))

    def test_uncertain_rights_are_escalated_not_approved(self) -> None:
        record = self.approved()
        record["rights"] = {"decision": "escalated", "notes": "Contributor could not show the origin of the palette."}
        errors = self.codes(record)
        self.assertTrue(any(e.startswith("RV-RIGHTS") for e in errors))
        record.update(status="blocked", status_reason="Rights escalated to maintainers.")
        self.assertEqual(self.codes(record), [])

    def test_unsupported_needs_notes_and_blocks_must_name_a_failure(self) -> None:
        record = copy.deepcopy(self.pending)
        record["layouts"]["portrait"] = {"result": "unsupported", "notes": ""}
        self.assertTrue(any(e.startswith("RV-EVIDENCE") for e in self.codes(record)))
        record = self.approved()
        record.update(status="changes-requested", status_reason="Too bright.")
        self.assertTrue(any("names the failing" in e for e in self.codes(record)))

    def test_closed_shape(self) -> None:
        record = copy.deepcopy(self.pending)
        record["automated_pass"] = True
        self.assertTrue(any(e.startswith("RV-SHAPE") for e in self.codes(record)))

    def test_missing_record_and_unapproved_featured_member(self) -> None:
        _, errors, _ = reviews.review_findings(self.tmp)
        self.assertTrue(any(e.startswith("RV-MISSING") for e in errors), errors)
        self.write(self.pending)
        (self.tmp / "collections" / "reactive.json").write_text(json.dumps({"members": [
            {"id": "org.asciiwall.library.matrix-rain", "version": "1.0.0", "featured": True}]}), encoding="utf-8")
        _, errors, _ = reviews.review_findings(self.tmp)
        self.assertEqual([e[:11] for e in errors], ["RV-FEATURED"])
        self.write(self.approved())
        self.assertEqual(reviews.review_findings(self.tmp)[1], [])

    def test_schema_matches_the_checker(self) -> None:
        schema = json.loads((ROOT / "schemas" / "review-record.schema.json").read_text(encoding="utf-8"))
        self.assertEqual(set(schema["required"]), reviews.RECORD_KEYS)
        for section, keys in reviews.SECTIONS.items():
            self.assertEqual(set(schema["properties"][section]["required"]), set(keys))
        self.assertEqual(set(schema["$defs"]["result"]["enum"]), reviews.RESULTS)
        self.assertEqual(set(schema["properties"]["status"]["enum"]), reviews.STATUSES)


if __name__ == "__main__":
    unittest.main()
