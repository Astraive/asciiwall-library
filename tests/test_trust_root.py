"""LREL-003: trust-root parsing, threshold rotation, root-anchored catalogs, backups and the drill."""
from __future__ import annotations

import json
from pathlib import Path
import shutil
import tempfile
import unittest

from _support import ROOT, load_script

tr = load_script("trust-root.py")
CASES = ROOT / "tests" / "catalog-fixtures" / "rotation" / "cases.json"
NOW = tr._ts("2026-12-01T01:00:00Z")


def key(name: str) -> object:
    import hashlib
    return tr.Key(name, hashlib.sha256(f"unit {name}".encode()).digest())


R1, R2, R3, A, B = key("r1"), key("r2"), key("r3"), key("a"), key("b")


def root(version: int = 1, **override: object) -> bytes:
    options = dict(namespace=tr.NAMESPACE, version=version, issued_at="2026-12-01T00:00:00Z",
                   expires_at="2027-06-01T00:00:00Z", catalog_ids=[tr.CATALOG_ID], root_keys=[R1, R2, R3],
                   root_threshold=2, catalog_keys=[A], revoked=[], origins=tr.ORIGINS)
    options.update(override)
    return tr.root_bytes(**options)


def code(call) -> str:
    try:
        call()
    except tr.TrustError as exc:
        return exc.code
    return "accept"


class ParseTests(unittest.TestCase):
    def test_closed_document_and_limits(self) -> None:
        v1 = root()
        self.assertEqual(tr.TrustRoot.parse(v1).version, 1)
        doc = json.loads(v1)
        cases = {
            "trust_root_malformed": dict(doc, extra=1),
            "invalid_namespace": dict(doc, namespace="org.asciiwall.staging"),
            "lifetime_too_long": dict(doc, expires_at="2028-12-01T00:00:00Z"),
            "timestamp_order": dict(doc, expires_at="2026-11-01T00:00:00Z"),
            "invalid_timestamp": dict(doc, issued_at="2026-12-01 00:00:00"),
            "invalid_url": dict(doc, allowed_origins=["https://github.com/path"]),
        }
        for expected, document in cases.items():
            with self.subTest(expected):
                self.assertEqual(code(lambda: tr.TrustRoot.parse(json.dumps(document).encode())), expected)
        both_roles = dict(doc, catalog_keys=[R1.record()])
        self.assertEqual(code(lambda: tr.TrustRoot.parse(json.dumps(both_roles).encode())), "trust_root_invalid")
        still_listed = dict(doc, revoked_key_ids=["a"])
        self.assertEqual(code(lambda: tr.TrustRoot.parse(json.dumps(still_listed).encode())), "trust_root_invalid")
        threshold = dict(doc, root_threshold=4)
        self.assertEqual(code(lambda: tr.TrustRoot.parse(json.dumps(threshold).encode())), "trust_root_invalid")

    def test_producer_refuses_production_namespace(self) -> None:
        with self.assertRaises(tr.TrustError) as caught:
            root(namespace=tr.PRODUCTION_NAMESPACE)
        self.assertEqual(caught.exception.code, "signing_refused")

    def test_origins(self) -> None:
        self.assertEqual(tr.origin_of("https://Downloads.Example.test:8443/a?x#y"), "https://downloads.example.test:8443")
        for bad in ("http://example.test/a", "https://user@example.test/a", "https:///a", "https://bad_host.example/a"):
            self.assertIsNone(tr.origin_of(bad), bad)


class RotationTests(unittest.TestCase):
    def setUp(self) -> None:
        v1 = root()
        self.v1 = tr.TrustRoot.load_pinned(v1, tr.sign_root(v1, [R1, R2]), tr.NAMESPACE, NOW)

    def test_pinned_root_needs_threshold_and_namespace(self) -> None:
        v1 = root()
        self.assertEqual(code(lambda: tr.TrustRoot.load_pinned(v1, tr.sign_root(v1, [R1]), tr.NAMESPACE, NOW)),
                         "threshold_not_met")
        self.assertEqual(code(lambda: tr.TrustRoot.load_pinned(v1, tr.sign_root(v1, [R1, R2]),
                                                               "org.asciiwall.nonproduction.other", NOW)),
                         "namespace_mismatch")
        self.assertEqual(code(lambda: tr.TrustRoot.load_pinned(v1, tr.sign_root(v1, [R1, R2]), tr.NAMESPACE,
                                                               tr._ts("2027-07-01T00:00:00Z"))), "root_expired")

    def test_successor_needs_old_and_new_thresholds(self) -> None:
        v2 = root(2, catalog_keys=[A, B])
        self.assertEqual(self.v1.verify_rotation(v2, tr.sign_root(v2, [R2, R3]), NOW).version, 2)
        self.assertEqual(code(lambda: self.v1.verify_rotation(v2, tr.sign_root(v2, [B]), NOW)), "wrong_key_role")
        r4, r5 = key("r4"), key("r5")
        takeover = root(2, root_keys=[r4, r5])
        self.assertEqual(code(lambda: self.v1.verify_rotation(takeover, tr.sign_root(takeover, [r4, r5]), NOW)),
                         "threshold_not_met")
        # Old keys alone cannot install new root keys either: the new root's own threshold applies.
        self.assertEqual(code(lambda: self.v1.verify_rotation(takeover, tr.sign_root(takeover, [R1, R2]), NOW)),
                         "threshold_not_met")
        revoking = root(2, root_keys=[R2, R3, r4], revoked=["r1"])
        self.assertEqual(code(lambda: self.v1.verify_rotation(revoking, tr.sign_root(revoking, [R1, R2]), NOW)),
                         "threshold_not_met")
        self.assertEqual(code(lambda: self.v1.verify_rotation(root(3), tr.sign_root(root(3), [R1, R2]), NOW)),
                         "root_version_not_sequential")

    def test_catalogs_are_anchored_to_the_root(self) -> None:
        state = tr.CatalogTrustState()
        c1 = tr.drill_catalog(tr.CATALOG_ID, 1, "2026-12-01T00:00:00Z", "2026-12-29T00:00:00Z")
        verified = tr.verify_catalog_with_root(self.v1, state, c1, tr.sign_catalog(c1, A), NOW)
        self.assertEqual((verified["sequence"], verified["freshness"]), (1, "fresh"))
        state.commit(verified)
        self.assertEqual(code(lambda: tr.verify_catalog_with_root(self.v1, state, c1, tr.sign_catalog(c1, R1), NOW)),
                         "wrong_key_role")
        self.assertEqual(code(lambda: tr.verify_catalog_with_root(self.v1, state, c1, tr.sign_catalog(c1, B), NOW)),
                         "unknown_key")
        other = tr.drill_catalog("org.asciiwall.nonproduction.elsewhere", 1, "2026-12-01T00:00:00Z", "2026-12-29T00:00:00Z")
        self.assertEqual(code(lambda: tr.verify_catalog_with_root(self.v1, state, other, tr.sign_catalog(other, A), NOW)),
                         "unauthorized_catalog")
        changed = tr.drill_catalog(tr.CATALOG_ID, 1, "2026-12-01T00:00:00Z", "2026-12-29T00:00:00Z", label="x")
        self.assertEqual(code(lambda: tr.verify_catalog_with_root(self.v1, state, changed, tr.sign_catalog(changed, A), NOW)),
                         "sequence_reuse")


class BackupTests(unittest.TestCase):
    def test_any_two_of_three_shares_restore_the_key(self) -> None:
        shares = tr.backup_shares(R1, 2, ["one", "two", "three"])
        for pair in ((0, 1), (0, 2), (1, 2)):
            self.assertEqual(tr.restore_key([shares[i] for i in pair]).public, R1.public)
        self.assertEqual(code(lambda: tr.restore_key(shares[:1])), "backup_insufficient")
        self.assertEqual(code(lambda: tr.restore_key([shares[0], dict(shares[1], key_id="r2")])), "backup_mismatch")
        flipped = dict(shares[0], share=format(int(shares[0]["share"][:2], 16) ^ 1, "02x") + shares[0]["share"][2:])
        self.assertEqual(code(lambda: tr.restore_key([flipped, shares[1]])), "backup_mismatch")

    def test_three_of_five(self) -> None:
        secret = bytes(range(32))
        parts = tr.split_secret(secret, 3, 5)
        self.assertEqual(tr.combine_shares([parts[4], parts[0], parts[2]]), secret)
        self.assertNotEqual(tr.combine_shares(parts[:2]), secret)


class DrillTests(unittest.TestCase):
    def test_committed_corpus_replays(self) -> None:
        cases = json.loads(CASES.read_text(encoding="utf-8"))
        self.assertEqual(tr.check_cases(cases), [])
        names = {c["name"] for c in cases["cases"]}
        for required in ("self-signed-new-catalog-key-refused", "catalog-carrying-its-own-key-refused",
                         "compromise-root-v3-revokes-catalog-key-a", "emergency-root-v4-from-expired-v3",
                         "old-catalog-id-refused-after-emergency", "replayed-seq-2-rollback-refused"):
            self.assertIn(required, names)

    def test_tampered_corpus_is_detected(self) -> None:
        cases = json.loads(CASES.read_text(encoding="utf-8"))
        cases["cases"][0]["expect"] = "threshold_not_met"
        self.assertTrue(tr.check_cases(cases))

    def test_random_key_drill_preserves_local_files_and_leaks_no_seed(self) -> None:
        tmp = Path(tempfile.mkdtemp(prefix="lib-key-drill-"))
        self.addCleanup(shutil.rmtree, tmp, True)
        local = tmp / "local"
        local.mkdir()
        (local / "installed.asciiwall").write_bytes(b"installed artwork")
        receipt, cases = tr.drill(tmp / "work", local, deterministic=False)
        self.assertEqual(receipt["result"], "pass", [s for s in receipt["steps"] if not s["ok"]])
        self.assertEqual((local / "installed.asciiwall").read_bytes(), b"installed artwork")
        self.assertEqual(list((tmp / "work" / "custody").rglob("*.json")), [])
        self.assertEqual(tr.check_cases(cases), [])
        self.assertNotIn("seed", json.dumps(receipt))

    def test_recorded_drill_evidence(self) -> None:
        evidence = json.loads((ROOT / "reviews" / "security" / "key-drill-2026-12-15.json").read_text(encoding="utf-8"))
        self.assertEqual(evidence["result"], "pass")
        self.assertFalse(evidence["drill"]["deterministic_keys"])
        self.assertEqual(evidence["application_replay"]["engine"]["commit"],
                         json.loads((ROOT / "schemas" / "engine-schema-lock.json").read_text(encoding="utf-8"))["engine"]["commit"])
        self.assertEqual(evidence["application_replay"]["mismatches"], [])


if __name__ == "__main__":
    unittest.main()
