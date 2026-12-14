"""Milestone gate records (LQA-L0): approval needs a named reviewer and complete, unchanged evidence."""
from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path
import shutil
import tempfile
import unittest

from _support import ROOT, load_script

gate = load_script("check-gate-signoff.py")
RECORD = ROOT / "reviews" / "gates" / "L0" / "signoff.json"


class GateSignoffTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="gate-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        (self.tmp / "reviews" / "gates" / "L0").mkdir(parents=True)
        (self.tmp / "docs").mkdir()
        (self.tmp / "docs" / "evidence.md").write_bytes(b"evidence\n")
        self.base = json.loads(RECORD.read_text(encoding="utf-8"))

    def check(self, record: dict) -> list[str]:
        path = self.tmp / "reviews" / "gates" / "L0" / "signoff.json"
        path.write_text(json.dumps(record), encoding="utf-8")
        return gate.check_record(path, self.tmp)

    def approved(self) -> dict:
        record = copy.deepcopy(self.base)
        record.update(status="approved", reviewer="@reviewer", candidate_revision="a" * 40)
        digest = hashlib.sha256(b"evidence\n").hexdigest()
        for blocker in record["blockers"]:
            blocker["evidence"] = [{"kind": "pull-request", "ref": "Astraive/asciiwall-library#88"},
                                   {"kind": "file", "ref": "docs/evidence.md", "sha256": digest}]
        return record

    def test_committed_l0_record_is_consistent_and_blocked(self) -> None:
        self.assertEqual(gate.check_record(RECORD), [])
        self.assertEqual(self.base["status"], "blocked")
        self.assertIsNone(self.base["reviewer"])

    def test_complete_approval_passes(self) -> None:
        self.assertEqual(self.check(self.approved()), [])

    def test_approval_without_named_reviewer_or_revision_fails(self) -> None:
        record = self.approved()
        record["reviewer"] = None
        record["candidate_revision"] = "main"
        errors = "\n".join(self.check(record))
        self.assertIn("named reviewer", errors)
        self.assertIn("candidate revision", errors)

    def test_approval_with_blocked_or_unsupported_blocker_fails(self) -> None:
        record = self.approved()
        record["blockers"][0].update(status="unsupported", reason="needs macOS")
        self.assertTrue(any("cannot include unsupported" in e for e in self.check(record)))

    def test_approval_on_failed_evidence_fails(self) -> None:
        record = self.approved()
        record["blockers"][1]["evidence"].append({"kind": "command", "ref": "x", "result": "fail"})
        self.assertTrue(any("fail evidence" in e for e in self.check(record)))

    def test_changed_evidence_file_invalidates_approval(self) -> None:
        record = self.approved()
        (self.tmp / "docs" / "evidence.md").write_bytes(b"edited\n")
        self.assertTrue(any("changed since the gate was approved" in e for e in self.check(record)))

    def test_missing_hard_blocker_fails(self) -> None:
        record = copy.deepcopy(self.base)
        record["blockers"] = [b for b in record["blockers"] if b["ticket"] != "LIB-002"]
        self.assertTrue(any("LIB-002" in e for e in self.check(record)))

    def test_blocked_entries_need_reasons(self) -> None:
        record = copy.deepcopy(self.base)
        record["status_reason"] = ""
        record["blockers"][0].update(status="blocked", reason=None)
        errors = "\n".join(self.check(record))
        self.assertIn("must say why", errors)
        self.assertIn("must record its reason", errors)

    def test_file_evidence_must_exist_inside_the_repository(self) -> None:
        record = copy.deepcopy(self.base)
        record["blockers"][0]["evidence"] = [{"kind": "file", "ref": "../outside.txt"}]
        self.assertTrue(any("escapes" in e for e in self.check(record)))


if __name__ == "__main__":
    unittest.main()
