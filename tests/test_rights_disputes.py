"""LLEG-004: rights disputes, hash-chained audit trail and the non-destructive catalog effect."""
from __future__ import annotations

import copy
import json
from pathlib import Path
import shutil
import tempfile
import unittest

from _support import ROOT, load_script

disputes = load_script("check-rights-disputes.py")
moderation = load_script("check-moderation.py")
build_catalog = load_script("build-catalog.py")
validate_catalog = load_script("validate-catalog.py")
FIXTURES = ROOT / "tests" / "catalog-fixtures" / "rights-disputes"
RECORDS = FIXTURES / "records"
ROLES = {"@NeerajCodz": {"curator", "moderator", "rights-reviewer", "security-contact"}}


def record(name: str) -> dict:
    return json.loads((RECORDS / name).read_text(encoding="utf-8"))


def patched(doc: dict, case: dict) -> dict:
    doc = copy.deepcopy(doc)

    def walk(path: str) -> tuple[object, object]:
        *head, last = [int(p) if p.isdigit() else p for p in path.split(".")]
        node = doc
        for key in head:
            node = node[key]
        return node, last

    for path, value in case.get("set", {}).items():
        node, last = walk(path)
        if value is None:
            del node[last]
        elif isinstance(node, list) and last == len(node):
            node.append(value)
        else:
            node[last] = value
    for path in case.get("drop", []):
        node, last = walk(path)
        del node[last]
    if case.get("reseal", True):
        disputes.seal(doc)
    return doc


class RecordTests(unittest.TestCase):
    def test_committed_records_pass(self) -> None:
        errors, notes = disputes.check()
        self.assertEqual(errors, [])
        self.assertIn("rights dispute record(s)", notes[0])

    def test_public_report_route_is_a_real_form_matching_the_schema(self) -> None:
        self.assertEqual(disputes.report_form_errors(), [])
        with tempfile.TemporaryDirectory() as tmp:
            self.assertIn("is missing", disputes.report_form_errors(Path(tmp) / "rights-dispute.yml")[0])
            form = Path(tmp) / "rights-dispute.yml"
            text = disputes.REPORT_FORM.read_text(encoding="utf-8")
            form.write_text(text.replace("        - other-rights\n", "        - other-rights\n        - trademark\n"), encoding="utf-8")
            self.assertTrue(any("must equal the schema enum" in e for e in disputes.report_form_errors(form)))
            form.write_text(text.replace("Do not post private proof", "Post your proof"), encoding="utf-8")
            self.assertTrue(any("Do not post private proof" in e for e in disputes.report_form_errors(form)))

    def test_tabletop_records_are_valid_and_cover_every_outcome(self) -> None:
        records, errors = disputes.load_records(RECORDS, ROLES)
        self.assertEqual(errors, [])
        self.assertEqual(sorted((r["id"], r["status"]) for r in records),
                         [("RD-2026-0001", "under-investigation"), ("RD-2026-0002", "upheld"), ("RD-2026-0003", "reinstated")])
        self.assertTrue(all(r["local_files"] == "untouched" and r["track"] == "rights" for r in records))

    def test_invalid_record_corpus(self) -> None:
        corpus = json.loads((FIXTURES / "invalid-records.json").read_text(encoding="utf-8"))
        self.assertGreaterEqual(len(corpus["cases"]), 35)
        for case in corpus["cases"]:
            with self.subTest(case["name"]):
                doc = patched(record(case["base"]), case)
                errors = disputes.record_errors(doc, case["name"], ROLES)
                self.assertTrue(any(case["error"] in error for error in errors), errors)

    def test_decision_needs_a_rights_reviewer(self) -> None:
        roles = {"@NeerajCodz": {"curator", "moderator"}}
        errors = disputes.record_errors(record("rd-2026-0002.json"), "x", roles)
        self.assertTrue(any("rights-reviewer role" in e for e in errors), errors)

    def test_file_name_must_follow_the_id(self) -> None:
        errors = disputes.record_errors(record("rd-2026-0001.json"), "x", ROLES, "rd-2026-0009.json")
        self.assertTrue(any("file name must be rd-2026-0001.json" in e for e in errors), errors)

    def test_audit_chain_binds_case_identity(self) -> None:
        doc = record("rd-2026-0001.json")
        self.assertEqual(disputes.chain_errors(doc, "x"), [])
        self.assertEqual(doc["audit"][0]["prev"], disputes.genesis(doc))
        other = copy.deepcopy(doc)
        other["packages"][0]["sha256"] = "3" * 64
        self.assertNotEqual(disputes.genesis(other), disputes.genesis(doc))
        self.assertTrue(disputes.chain_errors(other, "x"))

    def test_seal_cli_repairs_an_appended_chain(self) -> None:
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, True)
        doc = record("rd-2026-0003.json")
        doc["audit"].append({**doc["audit"][-1], "seq": 4, "at": "2026-12-12T16:00:00Z", "event": "note",
                             "detail": "Reporting party informed that the review is closed."})
        target = tmp / "rd-2026-0003.json"
        target.write_text(json.dumps(doc), encoding="utf-8")
        self.assertTrue(disputes.chain_errors(json.loads(target.read_text(encoding="utf-8")), "x"))
        self.assertEqual(disputes.main(["seal", str(target)]), 0)
        sealed = json.loads(target.read_text(encoding="utf-8"))
        self.assertEqual(disputes.chain_errors(sealed, "x"), [])
        self.assertEqual(sealed["audit"][:3], record("rd-2026-0003.json")["audit"])


class AppendOnlyTests(unittest.TestCase):
    def test_appending_an_event_is_allowed(self) -> None:
        old = record("rd-2026-0003.json")
        new = copy.deepcopy(old)
        new["audit"].append({**old["audit"][-1], "seq": 4, "at": "2026-12-12T16:00:00Z", "event": "note",
                             "detail": "Reporting party informed that the review is closed."})
        disputes.seal(new)
        self.assertEqual(disputes.append_only_errors(old, new, "x"), [])

    def test_history_cannot_be_rewritten(self) -> None:
        old = record("rd-2026-0002.json")
        for label, mutate, needle in (
                ("rewritten event", lambda d: d["audit"][1].update(detail="Evidence was never received by anyone."), "sealed events are immutable"),
                ("swapped evidence", lambda d: d["evidence"][0].update(sha256="4" * 64), "sealed evidence commitments are immutable"),
                ("moved hash", lambda d: d["packages"][0].update(sha256="5" * 64), "packages: cannot change"),
                ("changed decision", lambda d: d["resolution"].update(rationale="A different rationale recorded afterwards."), "recorded decision is immutable"),
                ("withdrawn notice", lambda d: d["notice"].update(state="draft"), "cannot be withdrawn silently")):
            with self.subTest(label):
                new = copy.deepcopy(old)
                mutate(new)
                disputes.seal(new)
                self.assertTrue(any(needle in e for e in disputes.append_only_errors(old, new, "x")))

    def test_deleting_a_recorded_case_is_refused(self) -> None:
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, True)
        previous = {"rd-2026-0001.json": record("rd-2026-0001.json")}
        errors = disputes.history_errors(previous, tmp)
        self.assertTrue(any("cannot be deleted" in e for e in errors), errors)
        shutil.copy(RECORDS / "rd-2026-0001.json", tmp / "rd-2026-0001.json")
        self.assertEqual(disputes.history_errors(previous, tmp), [])

    def test_base_revision_is_read_from_git(self) -> None:
        found = disputes.base_records("HEAD", disputes.RECORDS)
        self.assertIsInstance(found, dict)
        with self.assertRaises(disputes.DisputeError):
            disputes.base_records("no-such-revision-0000", disputes.RECORDS)


class CatalogEffectTests(unittest.TestCase):
    def setUp(self) -> None:
        self.records, errors = disputes.load_records(RECORDS, ROLES)
        self.assertEqual(errors, [])
        self.previous = (FIXTURES / "catalog-seq-1.json").read_bytes()

    def test_only_active_cases_withhold_their_exact_hashes(self) -> None:
        excluded = {(e["package"]["id"], e["package"]["sha256"]): e for e in disputes.exclusions(self.records)}
        self.assertEqual(sorted(i for i, _ in excluded), ["org.asciiwall.fixture.ember-drift", "org.asciiwall.fixture.quiet-grid"])
        self.assertEqual([e["action"] for _, e in sorted(excluded.items())], ["withhold", "withdraw"])
        self.assertTrue(all(e["classification"] == "rights-dispute" and e["local_files"] == "untouched" for e in excluded.values()))

    def test_next_catalog_excludes_with_reason_and_evidence_references(self) -> None:
        raw, receipt = moderation.next_catalog(self.previous, disputes.exclusions(self.records),
                                               published_at="2026-12-15T00:00:00Z", expires_at="2027-01-14T00:00:00Z")
        result = validate_catalog.validate_bytes(raw, policy="structural")
        self.assertTrue(result.ok, result.diagnostics)
        self.assertEqual([[e["id"], e["version"]] for e in result.catalog["entries"]],
                         [["org.asciiwall.fixture.glass-rain", "1.2.0"], ["org.asciiwall.fixture.quiet-grid", "1.1.0"],
                          ["org.asciiwall.fixture.signal-noise", "2.0.0"]])
        self.assertEqual([(r["id"], r["version"], r["classification"], r["advisory"]) for r in receipt["removed"]],
                         [("org.asciiwall.fixture.ember-drift", "1.0.0", "rights-dispute", "RD-2026-0001"),
                          ("org.asciiwall.fixture.quiet-grid", "1.0.0", "rights-dispute", "RD-2026-0002")])
        for removed in receipt["removed"]:
            case = next(r for r in self.records if r["id"] == removed["advisory"])
            self.assertEqual(removed["evidence"], [{"id": e["id"], "sha256": e["sha256"]} for e in case["evidence"]])
            self.assertTrue(removed["evidence"])
        self.assertEqual(self.previous, (FIXTURES / "catalog-seq-1.json").read_bytes())

    def test_a_reinstated_case_no_longer_withholds(self) -> None:
        doc = [r for r in self.records if r["id"] == "RD-2026-0003"]
        self.assertEqual(disputes.exclusions(doc), [])
        with self.assertRaises(moderation.ModerationError) as caught:
            moderation.next_catalog(self.previous, disputes.exclusions(doc),
                                    published_at="2026-12-15T00:00:00Z", expires_at="2027-01-14T00:00:00Z")
        self.assertEqual(caught.exception.code, "M-NO-CHANGE")

    def test_a_new_version_is_a_different_identity(self) -> None:
        other = copy.deepcopy(self.records[0])
        other["packages"][0]["version"] = "1.0.1"
        with self.assertRaises(moderation.ModerationError) as caught:
            moderation.next_catalog(self.previous, disputes.exclusions([other]),
                                    published_at="2026-12-15T00:00:00Z", expires_at="2027-01-14T00:00:00Z")
        self.assertEqual(caught.exception.code, "M-NO-CHANGE")

    def test_cli_withholds_and_proves_historic_and_local_files_unchanged(self) -> None:
        tmp = Path(tempfile.mkdtemp(prefix="lib-rights-"))
        self.addCleanup(shutil.rmtree, tmp, True)
        release, local = tmp / "release", tmp / "local-library"
        release.mkdir()
        local.mkdir()
        shutil.copy(FIXTURES / "catalog-seq-1.json", release / "catalog.json")
        (release / "ember-drift-1.0.0.asciiwall").write_bytes(b"historic immutable bytes")
        (local / "ember-drift-1.0.0").mkdir()
        (local / "ember-drift-1.0.0" / "manifest.json").write_text("{}", encoding="utf-8")
        snapshot = {p: moderation.snapshot(p) for p in (release, local)}
        out = tmp / "out"
        code = moderation.main(["next-catalog", "--previous", str(release / "catalog.json"), "--advisories", str(tmp / "no-advisories"),
                                "--rights-disputes", str(RECORDS), "--published-at", "2026-12-15T00:00:00Z",
                                "--expires-at", "2027-01-14T00:00:00Z", "--out", str(out),
                                "--release", str(release), "--local-root", str(local)])
        self.assertEqual(code, 0)
        self.assertEqual(snapshot, {p: moderation.snapshot(p) for p in (release, local)})
        receipt = json.loads((out / "moderation-receipt.json").read_text(encoding="utf-8"))
        self.assertEqual(receipt["local_files"], "untouched")
        self.assertEqual(len(receipt["removed"]), 2)

    def test_an_invalid_record_blocks_publication(self) -> None:
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, True)
        broken = record("rd-2026-0001.json")
        broken["audit"][1]["detail"] = "Rewritten after it was sealed by somebody."
        (tmp / "rd-2026-0001.json").write_text(json.dumps(broken), encoding="utf-8")
        with self.assertRaises(moderation.ModerationError) as caught:
            moderation.load_rights_exclusions(tmp)
        self.assertEqual(caught.exception.code, "M-DISPUTE")

    def test_build_catalog_excludes_a_disputed_archive(self) -> None:
        from test_build_catalog import RELEASE, built_release

        tmp = Path(tempfile.mkdtemp(prefix="lib-rights-build-"))
        self.addCleanup(shutil.rmtree, tmp, True)
        release = built_release(tmp / "release")
        receipt = json.loads(next((release / "receipts").glob("*.json")).read_text(encoding="utf-8"))
        case = copy.deepcopy(self.records[0])
        case["packages"] = [{"id": receipt["package"]["id"], "version": receipt["package"]["version"],
                             "sha256": receipt["artifact"]["sha256"], "assets": []}]
        with self.assertRaises(build_catalog.CatalogError) as caught:
            build_catalog.build_catalog(release, tag=RELEASE["tag"], catalog_id=RELEASE["catalog_id"], sequence=1,
                                        published_at=RELEASE["published_at"], expires_at=RELEASE["expires_at"],
                                        advisories=disputes.exclusions([case]))
        self.assertIn("under an advisory", str(caught.exception))


class TabletopTests(unittest.TestCase):
    def test_committed_tabletop_is_current_and_privacy_safe(self) -> None:
        report = disputes.tabletop()
        self.assertEqual(json.loads(disputes.TABLETOP.read_text(encoding="utf-8")), report)
        self.assertEqual(disputes.main(["tabletop", "--check"]), 0)
        self.assertEqual(report["next_catalog"]["sequence"], 2)
        self.assertEqual([(r["id"], r["action"]) for r in report["removed"]],
                         [("org.asciiwall.fixture.ember-drift", "withhold"), ("org.asciiwall.fixture.quiet-grid", "withdraw")])
        self.assertTrue(all(r["evidence"] and r["reason"] for r in report["removed"]))
        text = json.dumps(report)
        for needle in ("@", "http", "passport", "proof of ownership"):
            self.assertNotIn(needle, text)

    def test_public_notices_explain_offline_limits_and_omit_private_proof(self) -> None:
        for path in sorted(RECORDS.glob("*.json")):
            doc = json.loads(path.read_text(encoding="utf-8"))
            notice = doc["notice"]
            self.assertIn("offline", notice["offline_limitation"].lower())
            self.assertIn("not changed or removed", notice["offline_limitation"])
            self.assertEqual(disputes.privacy_errors(doc, path.name), [])


if __name__ == "__main__":
    unittest.main()
