"""Maintenance cycles (LREL-006): pin comparison, honest dispositions, metadata renewal and record rules."""
from __future__ import annotations

import copy
import datetime
import json
import os
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest import mock

from _support import ROOT, load_script

cycle = load_script("maintenance-cycle.py")
verify_engine = load_script("verify-engine.py")
build_library = load_script("build-library.py")
resolver = load_script("resolve-assets.py")

POLICY = cycle.load_policy()
EVENT_HORIZON = ROOT / "wallpapers" / "event-horizon"
DATE = datetime.date(2026, 12, 22)
SHA_A, SHA_B = "a" * 64, "b" * 64


def lock_pair() -> tuple[dict, dict]:
    current = verify_engine.load_lock()
    previous = copy.deepcopy(current)
    previous["engine"]["commit"] = "1" * 40
    previous["schemas"] = [s for s in previous["schemas"] if s["id"] != previous["schemas"][-1]["id"]]
    return previous, current


def healthy_entry(slug: str = "alpha") -> dict:
    return {
        "slug": slug, "version": "1.0.0", "source_kind": "scene", "receipt_commit_before": "1" * 40, "blocked": [],
        "recipe_gate": {"result": "pass", "errors": []}, "rights": {"ledger_findings": 0},
        "assets": {"locked_inputs": 0, "checked": []}, "engine_support": "supported",
        "rebuild": {"runs": 2, "deterministic": True, "package_sha256": [SHA_A, SHA_A]},
        "previews": [{"path": "preview.png", "committed_scanline_sha256": SHA_A, "render_1_scanline_sha256": SHA_A,
                      "render_2_scanline_sha256": SHA_A, "deterministic": True, "pixels": "unchanged"}],
        "disposition": "receipt-refreshed", "refresh_eligible": True,
        "receipt": {"commit": "2" * 40, "sha256": SHA_B, "previews": 1, "files": 3},
    }


def base_record() -> dict:
    lock = verify_engine.load_lock()
    exe = cycle.lock_summary(lock)
    previous = dict(exe, commit="1" * 40)
    entries = [healthy_entry("alpha"), healthy_entry("beta")]
    return {
        "cycle_version": 1, "kind": "library-maintenance-cycle", "ticket": "LREL-006", "id": "cycle-2026-12-22",
        "date": "2026-12-22", "environment": "test", "status": "blocked", "accountable": cycle.accountable(POLICY),
        "pin": {"previous": previous, "current": exe, "engine_commits_ahead": 1, "previous_is_ancestor": True,
                "schemas": {"added": [], "removed": [], "changed": [], "unchanged": []}, "interface_changes": [],
                "executable_builds": [{"sha256": exe["executable_sha256"], "size": 1}] * 2, "executable_reproducible": True},
        "recipes": entries,
        "metadata": {"as_of": "2026-12-22", "items": [], "cadence": {}, "renewed": [], "due_soon": []},
        "catalog": {"previous_sequence": None, "next_sequence": 1, "previous_state": "none-published", "decision": "hold", "reason": "x"},
        "blocked": [],
        "summary": {"recipes": 2, "receipt_unchanged": 0, "receipt_refresh_pending": 0, "receipt_refreshed": 2, "needs_visual_decision": 0,
                    "blocked": 0, "blocked_entries": 0, "roles_without_person": len(POLICY["roles"])},
    }


class PolicyTests(unittest.TestCase):
    def test_committed_policy_is_valid_and_names_the_roles(self) -> None:
        self.assertEqual(cycle.policy_errors(POLICY), [])
        self.assertEqual([r["id"] for r in POLICY["roles"]],
                         ["pin-steward", "curator", "rights-reviewer", "security-contact", "release-manager"])
        for person in cycle.accountable(POLICY):
            self.assertIsNone(person["person"])
            self.assertTrue(person["todo"].startswith("TODO"))

    def test_policy_rejects_unknown_roles_keys_and_inconsistent_renewal(self) -> None:
        for mutate in (
            lambda p: p["metadata"][0].update(role="nobody"),
            lambda p: p["metadata"][0].update(kind="whenever"),
            lambda p: p["metadata"][0].update(renewal="cycle"),
            lambda p: p["metadata"][0].update(path="../escape.json"),
            lambda p: p.update(extra=1),
            lambda p: p["roles"].append(dict(p["roles"][0])),
        ):
            policy = copy.deepcopy(POLICY)
            mutate(policy)
            self.assertTrue(cycle.policy_errors(policy))


class PinComparisonTests(unittest.TestCase):
    def test_schema_delta_names_added_changed_and_removed(self) -> None:
        delta = cycle.schema_delta([{"id": "scene-1.0", "sha256": SHA_A}, {"id": "scene-1.1", "sha256": SHA_A}],
                                   [{"id": "scene-1.0", "sha256": SHA_A}, {"id": "scene-1.1", "sha256": SHA_B},
                                    {"id": "scene-1.2", "sha256": SHA_A}])
        self.assertEqual(delta, {"added": ["scene-1.2"], "removed": [], "changed": ["scene-1.1"], "unchanged": ["scene-1.0"]})

    def test_a_reproducible_pin_with_only_additions_is_clean(self) -> None:
        previous, current = lock_pair()
        exe = current["executables"][0]
        section, blocked = cycle.compare_pins(previous, current, checkout=None,
                                              builds=[(exe["sha256"], exe["size"])] * 2)
        self.assertEqual(blocked, [])
        self.assertTrue(section["executable_reproducible"])
        self.assertEqual(len(section["schemas"]["added"]), 1)

    def test_one_build_or_different_builds_are_never_reproducible(self) -> None:
        previous, current = lock_pair()
        exe = current["executables"][0]
        _, one = cycle.compare_pins(previous, current, checkout=None, builds=[(exe["sha256"], exe["size"])])
        self.assertEqual([b["code"] for b in one], ["E-ENGINE-NOT-REPRODUCIBLE"])
        section, two = cycle.compare_pins(previous, current, checkout=None,
                                          builds=[(exe["sha256"], exe["size"]), (SHA_B, exe["size"])])
        self.assertFalse(section["executable_reproducible"])
        self.assertIn("E-ENGINE-NOT-REPRODUCIBLE", {b["code"] for b in two})
        self.assertIn("E-PIN-MISMATCH", {b["code"] for b in two})

    def test_removed_or_changed_schemas_and_regressed_interfaces_block_the_pin(self) -> None:
        previous, current = lock_pair()
        exe = current["executables"][0]
        builds = [(exe["sha256"], exe["size"])] * 2
        grown = copy.deepcopy(previous)
        grown["schemas"].append({"id": "scene-9.9", "path": "x", "sha256": SHA_A, "size": 1, "git_blob": "0" * 40})
        _, removed = cycle.compare_pins(grown, current, checkout=None, builds=builds)
        self.assertTrue(any("scene-9.9" in b["subject"] for b in removed))
        altered = copy.deepcopy(current)
        altered["schemas"][0]["sha256"] = SHA_B
        _, changed = cycle.compare_pins(previous, altered, checkout=None, builds=builds)
        self.assertTrue(any(b["code"] == "E-PIN-REGRESSION" and b["subject"].startswith("schema") for b in changed))
        worse = copy.deepcopy(current)
        worse["interfaces"][0]["status"] = "implemented"
        _, regressed = cycle.compare_pins(previous, worse, checkout=None, builds=builds)
        self.assertTrue(any("regressed" in b["action"] for b in regressed))

    def test_pin_lock_refuses_irreproducible_builds(self) -> None:
        with self.assertRaises(cycle.CycleError) as caught:
            cycle.pin_lock(ROOT, [(SHA_A, 1), (SHA_B, 1)], verify_engine.load_lock())
        self.assertEqual(caught.exception.code, "E-ENGINE-NOT-REPRODUCIBLE")


class MetadataTests(unittest.TestCase):
    def tree(self, date: str, expires: str | None = None) -> Path:
        root = Path(tempfile.mkdtemp(prefix="asciiwall-meta-"))
        self.addCleanup(shutil.rmtree, root, True)
        (root / "reviews").mkdir()
        (root / "reviews" / "drill.json").write_text(json.dumps({"date": date, "window": {"expires_at": expires or "2030-01-01T00:00:00Z"}}), encoding="utf-8")
        return root

    def policy(self, **item: object) -> dict:
        policy = copy.deepcopy(POLICY)
        base = {"id": "drill", "path": "reviews/drill.json", "field": ["date"], "kind": "age", "limit_days": 90,
                "role": "security-contact", "renewal": "human", "renews_with": None, "action": "rerun the drill"}
        base.update(item)
        policy["metadata"] = [base]
        self.assertEqual(cycle.policy_errors(policy), [])
        return policy

    def settle(self, policy: dict, root: Path, phases: dict[str, bool]) -> tuple[dict, list[dict]]:
        review = cycle.review_metadata(policy, DATE, root)
        return cycle.settle_metadata(review, phases, policy, DATE, None)

    def test_current_and_due_soon_are_listed_not_blocked(self) -> None:
        review, blocked = self.settle(self.policy(), self.tree("2026-12-15"), {})
        self.assertEqual((review["items"][0]["state"], blocked), ("current", []))
        review, blocked = self.settle(self.policy(limit_days=30), self.tree("2026-11-30"), {})
        self.assertEqual((review["items"][0]["state"], review["due_soon"], blocked), ("due-soon", ["drill"], []))

    def test_an_expired_human_record_is_a_blocked_entry_for_its_role(self) -> None:
        review, blocked = self.settle(self.policy(), self.tree("2026-01-01"), {"pin": True, "recipes": True})
        self.assertEqual(review["items"][0]["state"], "expired")
        self.assertEqual([(b["code"], b["role"], b["subject"]) for b in blocked],
                         [("E-METADATA-EXPIRED", "security-contact", "reviews/drill.json")])
        self.assertIn("rerun the drill", blocked[0]["action"])

    def test_a_cycle_renewable_record_renews_only_when_its_phase_passed(self) -> None:
        policy = self.policy(renewal="cycle", renews_with="pin", role="pin-steward")
        root = self.tree("2026-01-01")
        review, blocked = self.settle(policy, root, {"pin": True})
        self.assertEqual((review["items"][0]["state"], review["renewed"], blocked), ("renewed", ["drill"], []))
        self.assertIn("pin phase passed", review["items"][0]["renewed_by"])
        review, blocked = self.settle(policy, root, {"pin": False})
        self.assertEqual((review["items"][0]["state"], len(blocked)), ("expired", 1))

    def test_expiry_kind_and_unreadable_records(self) -> None:
        policy = self.policy(kind="expiry", field=["window", "expires_at"], limit_days=0)
        review, blocked = self.settle(policy, self.tree("2026-12-01", "2026-12-20T00:00:00Z"), {})
        self.assertEqual((review["items"][0]["state"], len(blocked)), ("expired", 1))
        review, blocked = self.settle(policy, self.tree("2026-12-01", "2027-01-05T00:00:00Z"), {})
        self.assertEqual(review["items"][0]["state"], "due-soon")
        missing = self.policy(path="reviews/missing.json")
        review, blocked = self.settle(missing, self.tree("2026-12-01"), {})
        self.assertEqual((review["items"][0]["state"], blocked[0]["code"]), ("unreadable", "E-METADATA-EXPIRED"))

    def test_the_cadence_flags_an_overdue_cycle(self) -> None:
        policy = self.policy()
        review = cycle.review_metadata(policy, DATE, self.tree("2026-12-15"))
        done, _ = cycle.settle_metadata(review, {}, policy, DATE, {"id": "cycle-2026-10-01", "date": "2026-10-01"})
        self.assertEqual(done["cadence"]["state"], "overdue")

    def test_committed_records_are_current_as_of_the_cycle_date(self) -> None:
        review = cycle.review_metadata(POLICY, DATE)
        self.assertNotIn("unreadable", {i["state"] for i in review["items"]})
        self.assertNotIn("expired", {i["state"] for i in review["items"]})


class CatalogDecisionTests(unittest.TestCase):
    def catalog(self, sequence: object, expires: str) -> Path:
        directory = Path(tempfile.mkdtemp(prefix="asciiwall-cat-"))
        self.addCleanup(shutil.rmtree, directory, True)
        path = directory / "catalog.json"
        path.write_text(json.dumps({"sequence": sequence, "expires_at": expires}), encoding="utf-8")
        return path

    def test_nothing_published_means_sequence_one_and_a_hold_while_work_is_open(self) -> None:
        decision = cycle.catalog_decision(None, DATE, 2)
        self.assertEqual((decision["next_sequence"], decision["decision"], decision["previous_sequence"]), (1, "hold", None))
        self.assertEqual(cycle.catalog_decision(None, DATE, 0)["decision"], "none-needed")

    def test_the_next_sequence_always_increases(self) -> None:
        valid = cycle.catalog_decision(self.catalog(7, "2027-12-01T00:00:00Z"), DATE, 0)
        self.assertEqual((valid["next_sequence"], valid["previous_state"], valid["decision"]), (8, "valid", "none-needed"))
        expired = cycle.catalog_decision(self.catalog(7, "2026-12-01T00:00:00Z"), DATE, 0)
        self.assertEqual((expired["next_sequence"], expired["previous_state"], expired["decision"]), (8, "expired", "publish-next"))
        repair = cycle.catalog_decision(self.catalog(7, "2027-12-01T00:00:00Z"), DATE, 1)
        self.assertEqual(repair["decision"], "publish-next")
        with self.assertRaises(cycle.CycleError):
            cycle.catalog_decision(self.catalog(0, "2027-12-01T00:00:00Z"), DATE, 0)


class RecipeCheckTests(unittest.TestCase):
    def test_unchanged_deterministic_previews_have_no_findings(self) -> None:
        receipt = json.loads((EVENT_HORIZON / "engine-receipt.json").read_text(encoding="utf-8"))
        record = receipt["previews"][0]
        png = (EVENT_HORIZON / record["path"]).read_bytes()
        facts, blocked, nondeterministic, changed = cycle.preview_comparison(EVENT_HORIZON, [(record, png, png)])
        self.assertEqual((blocked, nondeterministic, changed), ([], False, False))
        self.assertEqual(facts[0]["pixels"], "unchanged")

    def test_changed_pixels_are_a_visual_decision_never_a_pass(self) -> None:
        receipt = json.loads((EVENT_HORIZON / "engine-receipt.json").read_text(encoding="utf-8"))
        record = receipt["previews"][0]
        other = (ROOT / "wallpapers" / "matrix-rain" / "preview.png").read_bytes()
        facts, blocked, nondeterministic, changed = cycle.preview_comparison(EVENT_HORIZON, [(record, other, other)])
        self.assertEqual((nondeterministic, changed, facts[0]["pixels"]), (False, True, "changed"))
        self.assertEqual([(b["code"], b["role"]) for b in blocked], [("E-VISUAL-DECISION", "curator")])

    def test_two_different_renders_are_nondeterministic(self) -> None:
        receipt = json.loads((EVENT_HORIZON / "engine-receipt.json").read_text(encoding="utf-8"))
        record = receipt["previews"][0]
        one = (EVENT_HORIZON / record["path"]).read_bytes()
        two = (ROOT / "wallpapers" / "matrix-rain" / "preview.png").read_bytes()
        _, blocked, nondeterministic, _ = cycle.preview_comparison(EVENT_HORIZON, [(record, one, two)])
        self.assertTrue(nondeterministic)
        self.assertEqual([b["code"] for b in blocked], ["E-NONDETERMINISTIC"])

    def test_package_twice_reports_differing_builds_and_refusals(self) -> None:
        def receipt(sha: str) -> dict:
            return {"artifact": {"sha256": sha, "size": 3}, "package": {"id": "org.x", "version": "1.0.0"}}

        with mock.patch.object(build_library, "build_one", side_effect=[receipt(SHA_A), receipt(SHA_B)]):
            facts, blocked = cycle.package_twice(EVENT_HORIZON, object(), Path("."))
        self.assertEqual((facts["deterministic"], [b["code"] for b in blocked]), (False, ["E-NONDETERMINISTIC"]))
        with mock.patch.object(build_library, "build_one", side_effect=[receipt(SHA_A), receipt(SHA_A)]):
            facts, blocked = cycle.package_twice(EVENT_HORIZON, object(), Path("."))
        self.assertEqual((facts["deterministic"], blocked), (True, []))
        refused = build_library.BuildRefused([build_library.Finding("E-NONDETERMINISTIC", "x", "two packs differ")])
        with mock.patch.object(build_library, "build_one", side_effect=refused):
            _, blocked = cycle.package_twice(EVENT_HORIZON, object(), Path("."))
        self.assertEqual([b["code"] for b in blocked], ["E-NONDETERMINISTIC"])
        other = build_library.BuildRefused([build_library.Finding("E-ENGINE-RUN", "x", "boom")])
        with mock.patch.object(build_library, "build_one", side_effect=other):
            _, blocked = cycle.package_twice(EVENT_HORIZON, object(), Path("."))
        self.assertEqual([b["code"] for b in blocked], ["E-BUILD-REFUSED"])

    def test_package_twice_never_resolves_inputs_over_the_network(self) -> None:
        seen = {}

        def fake(recipe, engine, work, cache, allow_fixture):  # noqa: ANN001, ANN202
            seen["resolve"] = build_library.resolve_inputs
            return {"artifact": {"sha256": SHA_A, "size": 1}, "package": {"id": "i", "version": "1"}}

        original = build_library.resolve_inputs
        with mock.patch.object(build_library, "build_one", side_effect=fake):
            cycle.package_twice(EVENT_HORIZON, object(), Path("."))
        self.assertIsNot(seen["resolve"], original)
        self.assertIs(build_library.resolve_inputs, original, "the offline resolver is restored afterwards")

    def lock_record(self, digest: str, size: int) -> object:
        return resolver.LockRecord("assets/a.png", "https://example.invalid/a.png", "1", digest, size, size, "image/png", "cc0")

    def test_locked_inputs_are_verified_from_the_cache_only(self) -> None:
        data = b"locked bytes"
        digest = cycle.sha256_bytes(data)
        record = self.lock_record(digest, len(data))
        cache = Path(tempfile.mkdtemp(prefix="asciiwall-cache-"))
        self.addCleanup(shutil.rmtree, cache, True)
        with mock.patch.object(resolver, "parse_lock", return_value=[record]), mock.patch.object(resolver, "check_rights"):
            facts, blocked, buildable = cycle.asset_checks(EVENT_HORIZON, cache)
            self.assertEqual((facts["checked"][0]["state"], [b["code"] for b in blocked], buildable),
                             ("origin-unverified", ["E-ORIGIN-UNVERIFIED"], False))
            entry = resolver.cache_path(cache, digest)
            entry.parent.mkdir(parents=True)
            entry.write_bytes(b"different bytes!")
            facts, blocked, buildable = cycle.asset_checks(EVENT_HORIZON, cache)
            self.assertEqual((facts["checked"][0]["state"], [b["code"] for b in blocked]), ("digest-changed", ["E-ASSET-DIGEST-CHANGED"]))
            self.assertEqual(entry.read_bytes(), b"different bytes!", "a changed cache entry is never evicted or replaced")
            entry.write_bytes(data)
            facts, blocked, buildable = cycle.asset_checks(EVENT_HORIZON, cache)
            self.assertEqual((facts["checked"][0]["state"], blocked, buildable), ("verified-from-cache", [], True))
            _, blocked, buildable = cycle.asset_checks(EVENT_HORIZON, None)
            self.assertEqual(([b["code"] for b in blocked], buildable), (["E-ORIGIN-UNVERIFIED"], False))

    def test_procedural_recipes_lock_nothing_and_pass_the_asset_check(self) -> None:
        facts, blocked, buildable = cycle.asset_checks(EVENT_HORIZON, None)
        self.assertEqual((facts["locked_inputs"], blocked, buildable), (0, [], True))

    def test_rights_checks_pass_on_a_committed_recipe_and_flag_a_missing_license_text(self) -> None:
        facts, blocked = cycle.rights_checks(EVENT_HORIZON)
        self.assertEqual((blocked, facts["ledger_findings"]), ([], 0))
        self.assertTrue(facts["license_texts"])
        copy_dir = Path(tempfile.mkdtemp(prefix="asciiwall-rights-")) / "event-horizon"
        self.addCleanup(shutil.rmtree, copy_dir.parent, True)
        shutil.copytree(EVENT_HORIZON, copy_dir)
        shutil.rmtree(copy_dir / "licenses")
        _, blocked = cycle.rights_checks(copy_dir)
        self.assertIn("E-LICENSE-TEXT", {b["code"] for b in blocked})


class RecordRuleTests(unittest.TestCase):
    def errors(self, record: dict) -> list[str]:
        return cycle.record_errors(record, POLICY, lock=verify_engine.load_lock(), latest=True)

    def test_a_consistent_record_with_unassigned_people_is_blocked_and_valid(self) -> None:
        self.assertEqual(self.errors(base_record()), [])

    def test_people_are_never_invented(self) -> None:
        record = base_record()
        record["accountable"][0]["person"] = "Alice Example"
        self.assertTrue(any("@login" in e for e in self.errors(record)))
        record = base_record()
        record["accountable"][0]["todo"] = "assigned"
        self.assertTrue(any("TODO" in e for e in self.errors(record)))
        record = base_record()
        record["accountable"] = record["accountable"][:-1]
        self.assertTrue(any("policy roles" in e for e in self.errors(record)))

    def test_complete_status_needs_named_people_and_no_blocked_entries(self) -> None:
        record = base_record()
        record["status"] = "complete"
        self.assertTrue(any("status must be blocked" in e for e in self.errors(record)))
        for person in record["accountable"]:
            person["person"], person["todo"] = "@maintainer", "set by the maintainer"
        record["status"] = "complete"
        self.assertEqual(self.errors(record), [])
        record["blocked"].append({"code": "E-RIGHTS", "subject": "alpha", "action": "fix", "role": "rights-reviewer"})
        record["summary"]["blocked_entries"] = 1
        self.assertTrue(any("status must be blocked" in e for e in self.errors(record)))

    def test_changed_pixels_cannot_be_recorded_as_healthy(self) -> None:
        record = base_record()
        record["recipes"][0]["previews"][0]["pixels"] = "changed"
        self.assertTrue(any("changed pixels can never be healthy" in e for e in self.errors(record)))

    def test_nondeterministic_or_single_builds_cannot_be_healthy(self) -> None:
        record = base_record()
        record["recipes"][0]["rebuild"]["deterministic"] = False
        self.assertTrue(any("two deterministic builds" in e for e in self.errors(record)))
        record = base_record()
        record["recipes"][1]["rebuild"]["runs"] = 1
        self.assertTrue(any("two deterministic builds" in e for e in self.errors(record)))

    def test_unverified_origins_cannot_be_healthy(self) -> None:
        record = base_record()
        record["recipes"][0]["assets"]["checked"] = [{"path": "assets/a.png", "state": "origin-unverified"}]
        self.assertTrue(any("verified from the cache" in e for e in self.errors(record)))

    def test_a_visual_decision_needs_its_blocked_entry_and_summary(self) -> None:
        record = base_record()
        entry = record["recipes"][0]
        entry["previews"][0]["pixels"] = "changed"
        entry["disposition"] = "needs-visual-decision"
        self.assertTrue(any("requires a blocked entry" in e for e in self.errors(record)))
        item = {"code": "E-VISUAL-DECISION", "subject": "alpha", "action": "compare", "role": "curator"}
        entry["blocked"], record["blocked"] = [item], [item]
        entry.pop("receipt")
        record["summary"].update(receipt_refreshed=1, needs_visual_decision=1, blocked_entries=1)
        self.assertEqual(self.errors(record), [])

    def test_summary_pin_and_catalog_must_be_consistent(self) -> None:
        record = base_record()
        record["summary"]["receipt_refreshed"] = 1
        self.assertTrue(any("summary.receipt_refreshed" in e for e in self.errors(record)))
        record = base_record()
        record["pin"]["executable_builds"] = record["pin"]["executable_builds"][:1]
        self.assertTrue(any("reproducible executable" in e for e in self.errors(record)))
        record = base_record()
        record["catalog"].update(previous_sequence=3, next_sequence=3)
        self.assertTrue(any("exceed the previous sequence" in e for e in self.errors(record)))
        record = base_record()
        record["pin"]["current"]["commit"] = "9" * 40
        self.assertTrue(any("different engine pin" in e for e in self.errors(record)))

    def test_expired_metadata_needs_a_blocked_entry(self) -> None:
        record = base_record()
        record["metadata"]["items"] = [{"id": "x", "path": "reviews/x.json", "state": "expired"}]
        self.assertTrue(any("without a blocked entry" in e for e in self.errors(record)))

    def test_unknown_codes_and_roles_are_refused(self) -> None:
        record = base_record()
        record["blocked"] = [{"code": "E-FINE", "subject": "x", "action": "none", "role": "nobody"}]
        record["summary"]["blocked_entries"] = 1
        self.assertTrue(any("known code" in e for e in self.errors(record)))


class PackageHistoryTests(unittest.TestCase):
    REBUILD = {"package_sha256": [SHA_A, SHA_A], "package_id": "org.x.alpha", "package_version": "1.0.0"}

    def test_a_changed_digest_for_an_unpublished_candidate_is_reported_not_blocked(self) -> None:
        facts, blocked = cycle.package_history("alpha", self.REBUILD, {"alpha": SHA_B}, {})
        self.assertEqual((facts["package_bytes_vs_previous_candidate"], blocked), ("changed", []))
        facts, _ = cycle.package_history("alpha", self.REBUILD, {"alpha": SHA_A}, {})
        self.assertEqual(facts["package_bytes_vs_previous_candidate"], "unchanged")
        facts, _ = cycle.package_history("alpha", self.REBUILD, None, {})
        self.assertEqual(facts["package_bytes_vs_previous_candidate"], "unknown")

    def test_a_published_version_never_changes_bytes(self) -> None:
        _, blocked = cycle.package_history("alpha", self.REBUILD, None, {("org.x.alpha", "1.0.0"): SHA_B})
        self.assertEqual([(b["code"], b["role"]) for b in blocked], [("E-VERSION-BYTES-CHANGED", "release-manager")])
        self.assertIn("new version", blocked[0]["action"])
        _, blocked = cycle.package_history("alpha", self.REBUILD, None, {("org.x.alpha", "1.0.0"): SHA_A})
        self.assertEqual(blocked, [])
        _, blocked = cycle.package_history("alpha", self.REBUILD, None, {("org.x.alpha", "1.0.1"): SHA_B})
        self.assertEqual(blocked, [], "a different version is a different identity")


class MaintenanceRehearsalTests(unittest.TestCase):
    """Issue #78 test plan: change a schema pin, remove an asset origin, expire metadata and report a
    compromised hash; each failure is identified with its disposition and nothing is reported healthy."""

    def test_every_failure_is_a_blocked_entry_and_the_record_stays_blocked(self) -> None:
        previous, current = lock_pair()
        altered = copy.deepcopy(current)
        altered["schemas"][0]["sha256"] = SHA_B
        exe = current["executables"][0]
        _, pin_blocked = cycle.compare_pins(previous, altered, checkout=None, builds=[(exe["sha256"], exe["size"])] * 2)
        record = base_record()
        entry = record["recipes"][0]
        origin = cycle.block("E-ORIGIN-UNVERIFIED", "alpha/assets/a.png", "restore the origin", "rights-reviewer")
        entry["assets"] = {"locked_inputs": 1, "checked": [{"path": "assets/a.png", "state": "origin-unverified"}]}
        entry["disposition"], entry["blocked"] = "blocked", [origin]
        entry.pop("receipt")
        entry["rebuild"] = {"runs": 0, "deterministic": None, "skipped": "an earlier check blocked this recipe"}
        entry["previews"] = []
        tampered = base_record()["recipes"][1]
        digest = cycle.block("E-ASSET-DIGEST-CHANGED", "beta/assets/b.png", "treat as changed upstream", "rights-reviewer")
        tampered["disposition"], tampered["blocked"] = "blocked", [digest]
        tampered.pop("receipt")
        record["recipes"][1] = tampered
        tampered["slug"] = "beta"
        root = Path(tempfile.mkdtemp(prefix="asciiwall-rehearsal-"))
        self.addCleanup(shutil.rmtree, root, True)
        (root / "reviews").mkdir()
        (root / "reviews" / "drill.json").write_text(json.dumps({"date": "2026-01-01"}), encoding="utf-8")
        policy = copy.deepcopy(POLICY)
        policy["metadata"] = [{"id": "drill", "path": "reviews/drill.json", "field": ["date"], "kind": "age", "limit_days": 90,
                               "role": "security-contact", "renewal": "human", "renews_with": None, "action": "rerun the drill"}]
        metadata, meta_blocked = cycle.settle_metadata(cycle.review_metadata(policy, DATE, root), {"pin": False, "recipes": False},
                                                       policy, DATE, None)
        hash_report = cycle.block("E-ASSET-DIGEST-CHANGED", "alpha", "a reported compromised hash is withheld by the next advisory-driven catalog",
                                  "security-contact")
        blocked = pin_blocked + [origin, digest] + meta_blocked + [hash_report]
        record["blocked"], record["metadata"] = blocked, metadata
        record["pin"]["executable_reproducible"] = True
        record["summary"].update(receipt_refreshed=0, blocked=2, blocked_entries=len(blocked))
        self.assertEqual({b["code"] for b in blocked},
                         {"E-PIN-REGRESSION", "E-ORIGIN-UNVERIFIED", "E-ASSET-DIGEST-CHANGED", "E-METADATA-EXPIRED"})
        self.assertEqual(cycle.record_errors(record, POLICY, lock=verify_engine.load_lock(), latest=True), [])
        self.assertEqual(record["status"], "blocked")
        record["blocked"] = [b for b in blocked if b["code"] != "E-METADATA-EXPIRED"]
        record["summary"]["blocked_entries"] = len(record["blocked"])
        self.assertTrue(any("without a blocked entry" in e for e in cycle.record_errors(record, POLICY, lock=verify_engine.load_lock())),
                        "an expired record cannot be dropped from the blocked list")


class SameDayCycleTests(unittest.TestCase):
    """A pin refresh after another cycle on the same date is cycle-YYYY-MM-DD-N, ordered after the first."""

    def test_record_order_puts_a_later_same_day_cycle_after_the_first(self) -> None:
        names = ["cycle-2026-12-22-2.json", "cycle-2026-12-23.json", "cycle-2026-12-22.json", "cycle-2026-12-22-10.json"]
        self.assertEqual(sorted(names, key=cycle.record_order),
                         ["cycle-2026-12-22.json", "cycle-2026-12-22-2.json", "cycle-2026-12-22-10.json",
                          "cycle-2026-12-23.json"])
        for bad in ("cycle-2026-12-22-1.json", "cycle-2026-12-22-02.json", "cycle-2026-12-22-0.json", "cycle-x.json"):
            self.assertIsNone(cycle.RECORD_NAME.fullmatch(bad), bad)

    def test_ids_name_the_date_and_optional_sequence(self) -> None:
        for good in ("cycle-2026-12-22", "cycle-2026-12-22-2"):
            record = base_record()
            record["id"] = good
            self.assertFalse(any("id must be" in e for e in cycle.record_errors(record, POLICY, lock=verify_engine.load_lock())), good)
        for bad in ("cycle-2026-12-23", "cycle-2026-12-22-1", "cycle-2026-12-22-"):
            record = base_record()
            record["id"] = bad
            self.assertTrue(any("id must be" in e for e in cycle.record_errors(record, POLICY, lock=verify_engine.load_lock())), bad)

    def test_the_previous_cycle_of_a_later_same_day_cycle_is_the_first(self) -> None:
        root = Path(tempfile.mkdtemp(prefix="asciiwall-root-"))
        self.addCleanup(shutil.rmtree, root, True)
        directory = root / "reviews" / "maintenance"
        directory.mkdir(parents=True)
        for name, date in (("cycle-2026-12-20.json", "2026-12-20"), ("cycle-2026-12-22.json", "2026-12-22")):
            (directory / name).write_text(json.dumps({"id": name[:-5], "date": date}), encoding="utf-8")
        day = datetime.date(2026, 12, 22)
        self.assertEqual(cycle.previous_cycle(day, root)["id"], "cycle-2026-12-20")
        self.assertEqual(cycle.previous_cycle(day, root, sequence=2)["id"], "cycle-2026-12-22")
        self.assertEqual(cycle.previous_cycle(datetime.date(2026, 12, 20), root), None)


class CommittedRecordTests(unittest.TestCase):
    def test_the_committed_records_and_policy_pass(self) -> None:
        errors, notes = cycle.check()
        self.assertEqual(errors, [])
        self.assertTrue(notes)

    def test_a_stray_file_in_reviews_maintenance_is_refused(self) -> None:
        root = Path(tempfile.mkdtemp(prefix="asciiwall-root-"))
        self.addCleanup(shutil.rmtree, root, True)
        (root / "schemas").mkdir()
        (root / "reviews" / "maintenance").mkdir(parents=True)
        shutil.copyfile(ROOT / "schemas" / "maintenance-policy.json", root / "schemas" / "maintenance-policy.json")
        shutil.copyfile(ROOT / "schemas" / "engine-schema-lock.json", root / "schemas" / "engine-schema-lock.json")
        (root / "reviews" / "maintenance" / "notes.txt").write_text("hi", encoding="utf-8")
        errors, _ = cycle.check(root)
        self.assertTrue(any("only cycle-YYYY-MM-DD.json" in e for e in errors))


@unittest.skipUnless(os.environ.get("LIBRARY_ENGINE_BIN"), "set LIBRARY_ENGINE_BIN to the pinned engine executable")
class RealEngineTests(unittest.TestCase):
    def test_a_real_recipe_builds_twice_to_the_same_package(self) -> None:
        engine = build_library.open_engine(Path(os.environ["LIBRARY_ENGINE_BIN"]), ROOT / "schemas" / "engine-schema-lock.json")
        scratch = Path(tempfile.mkdtemp(prefix="asciiwall-real-"))
        self.addCleanup(shutil.rmtree, scratch, True)
        facts, blocked = cycle.package_twice(ROOT / "wallpapers" / "matrix-rain", engine, scratch)
        self.assertEqual(blocked, [])
        self.assertTrue(facts["deterministic"])
        self.assertEqual(facts["package_sha256"][0], facts["package_sha256"][1])


if __name__ == "__main__":
    unittest.main()
