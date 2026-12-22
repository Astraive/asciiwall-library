"""LIB-005: compatibility matrix, version tracks, identities and pin-upgrade rehearsals."""
from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
import zipfile

from _support import ROOT, load_script

compat = load_script("check-compatibility.py")
build_engine = load_script("build-engine.py")
REVIEWED = "reviewed-0.1.0-01c4030c"
CANDIDATE = "candidate-0.1.0-ec3a265a"


def matrix() -> dict:
    return copy.deepcopy(compat.load_matrix())


def lock() -> dict:
    return json.loads((ROOT / "schemas" / "engine-schema-lock.json").read_text(encoding="utf-8"))


def profile(doc: dict, pin: str, name: str) -> dict:
    return next(p for p in next(x for x in doc["pins"] if x["name"] == pin)["profiles"] if p["name"] == name)


class SemVerTests(unittest.TestCase):
    def test_precedence_follows_semver_2(self) -> None:
        ordered = ["0.1.0-alpha", "0.1.0-alpha.1", "0.1.0-alpha.beta", "0.1.0-beta", "0.1.0-beta.2", "0.1.0-beta.11",
                   "0.1.0-rc.1", "0.1.0", "0.1.1-alpha.1", "0.1.1", "0.2.0", "1.0.0"]
        for lower, higher in zip(ordered, ordered[1:]):
            self.assertEqual(compat.semver_cmp(lower, higher), -1, (lower, higher))
            self.assertEqual(compat.semver_cmp(higher, lower), 1, (higher, lower))
        self.assertEqual(compat.semver_cmp("1.0.0+build.1", "1.0.0+build.2"), 0)

    def test_malformed_versions_are_refused(self) -> None:
        for bad in ("", "v1.0.0", "1.0", "1.0.0.0", "01.0.0", "1.0.0-", "1.0.0+", "1.0.0-01", "1.0.0-a..b",
                    " 1.0.0", "1.0.0-é", "1." + "1" * 300 + ".0", "18446744073709551616.0.0"):
            with self.assertRaises(compat.VersionError, msg=bad):
                compat.parse_semver(bad)

    def test_format_versions(self) -> None:
        self.assertTrue(compat.format_supported([[1, 2]], "1.2"))
        self.assertFalse(compat.format_supported([[1, 2]], "1.3"))
        self.assertFalse(compat.format_supported([[1, 2]], "2.0"))
        for bad in ("1", "1.0.0", "01.0", "a.b", "", None, "4294967296.0"):
            self.assertFalse(compat.format_supported([[1, 99]], bad), bad)


class MatrixTests(unittest.TestCase):
    def test_committed_matrix_corpus_and_docs_pass(self) -> None:
        errors, notes = compat.check()
        self.assertEqual(errors, [])
        self.assertTrue(any("compatibility case" in note for note in notes))

    def test_tracks_are_independent_and_settings_never_compared(self) -> None:
        doc = matrix()
        self.assertEqual([t["track"] for t in doc["tracks"]], list(compat.TRACKS))
        doc["tracks"][5]["compared_with"] = ["package-version"]
        self.assertTrue(any("never compared" in e for e in compat.matrix_errors(doc, lock())))

    def test_reviewed_pin_must_equal_the_lock(self) -> None:
        doc = matrix()
        reviewed = next(p for p in doc["pins"] if p["status"] == "reviewed")
        reviewed["commit"] = "1" * 40
        self.assertTrue(any("must equal schemas/engine-schema-lock.json" in e for e in compat.matrix_errors(doc, lock())))
        doc = matrix()
        doc["pins"][1]["commit"] = lock()["engine"]["commit"]
        self.assertTrue(any("candidate pin must differ" in e for e in compat.matrix_errors(doc, lock())))
        doc = matrix()
        doc["pins"][0]["commit"] = lock()["engine"]["commit"]
        self.assertTrue(any("superseded pin must differ" in e for e in compat.matrix_errors(doc, lock())))
        doc = matrix()
        doc["pins"][1]["status"] = "reviewed"
        self.assertTrue(any("exactly one reviewed pin" in e for e in compat.matrix_errors(doc, lock())))

    def test_profiles_cannot_claim_beyond_the_pinned_registry(self) -> None:
        doc = matrix()
        profile(doc, REVIEWED, "windows-default")["host"]["scene_versions"] = [[1, 4]]
        profile(doc, REVIEWED, "conformance-full")["host"]["features"].append("scene-program-v1")
        profile(doc, REVIEWED, "limited-preview")["host"]["budgets"]["max_total_asset_bytes"] = 1 << 40
        profile(doc, REVIEWED, "windows-observers-denied")["host"]["clip_binary_versions"] = [[1, 0]]
        errors = compat.matrix_errors(doc, lock())
        self.assertTrue(any("claims 1.4" in e for e in errors), errors)
        self.assertTrue(any("'scene-program-v1' is not a feature this engine defines" in e for e in errors), errors)
        self.assertTrue(any("expanded-size ceiling" in e for e in errors), errors)
        self.assertTrue(any("clip_binary_versions: claims 1.0" in e for e in errors), errors)

    def test_desktop_live_profile_must_be_the_engines_own(self) -> None:
        doc = matrix()
        profile(doc, CANDIDATE, "desktop-live")["host"]["codecs"] = ["image-decode"]
        self.assertTrue(any("differs from the engine's own profile" in e for e in compat.matrix_errors(doc, lock())))
        doc = matrix()
        pin = doc["pins"][1]
        pin["profiles"] = [p for p in pin["profiles"] if p["name"] != "desktop-live"]
        self.assertTrue(any("record it as desktop-live" in e for e in compat.matrix_errors(doc, lock())))

    def test_corpus_detects_a_wrong_expectation(self) -> None:
        cases = compat.strict_load(compat.CASES_PATH)
        cases["cases"][0]["expect"][f"{REVIEWED}/windows-default"]["activation"] = "blocked"
        _, errors = compat.case_errors(compat.load_matrix(), cases)
        self.assertEqual(len(errors), 1)
        self.assertIn("activation expected 'blocked'", errors[0])

    def test_unsupported_codec_observer_and_feature_differ_from_syntactic_validity(self) -> None:
        doc = compat.load_matrix()
        cases = compat.strict_load(compat.CASES_PATH)
        by_name = {c["name"]: c for c in cases["cases"]}
        host = profile(doc, REVIEWED, "windows-default")["host"]
        registry = doc["pins"][0]["registry"]
        results = {}
        for name in ("video-codec-disabled", "unknown-required-feature", "required-window-feed-denied", "newer-scene-on-older-pin"):
            manifest, scene = compat.materialize_case(cases["base"], by_name[name])
            facts = compat.package_facts(manifest, scene, registry, fallback_validated=True)
            denied = profile(doc, REVIEWED, "windows-observers-denied")["host"]
            results[name] = (facts["scene_valid"], compat.evaluate(facts, denied if "window" in name else host))
        self.assertEqual(results["video-codec-disabled"][1]["reasons"], ["codec-disabled"])
        self.assertEqual(results["unknown-required-feature"][1]["reasons"], ["feature-unknown"])
        self.assertEqual(results["required-window-feed-denied"][1]["reasons"], ["capability-required-unavailable"])
        self.assertEqual(results["newer-scene-on-older-pin"][0], False)  # syntactically rejected at this pin
        for name in ("unknown-required-feature", "required-window-feed-denied"):
            self.assertTrue(results[name][0], name)  # syntactically valid, yet not activatable
            self.assertEqual(compat.states(results[name][1])["importable"], True)
        self.assertTrue(compat.states(results["video-codec-disabled"][1])["fallback_only"])

    def test_docs_table_detects_staleness(self) -> None:
        doc = matrix()
        profile(doc, REVIEWED, "windows-default")["host"]["features"].remove("scene-event-horizon-v2")
        self.assertTrue(compat.doc_errors(doc))
        self.assertIn("feature-unknown", compat.render_table(doc))


def receipt(stem: str, package_id: str, version: str, data: bytes, commit: str) -> tuple[dict, bytes]:
    return ({"package": {"id": package_id, "version": version},
             "artifact": {"path": f"packages/{stem}.asciiwall", "sha256": hashlib.sha256(data).hexdigest(), "size": len(data)},
             "engine": {"commit": commit}}, data)


def archive(manifest: dict, scene: dict | None) -> bytes:
    path = Path(tempfile.mkdtemp()) / "a.zip"
    with zipfile.ZipFile(path, "w") as bundle:
        bundle.writestr("manifest.json", json.dumps(manifest))
        if scene is not None:
            bundle.writestr("scene.json", json.dumps(scene))
    return path.read_bytes()


def release(root: Path, name: str, packages: list[tuple[str, str, str, bytes, str]]) -> Path:
    out = root / name
    (out / "receipts").mkdir(parents=True)
    (out / "packages").mkdir()
    for stem, package_id, version, data, commit in packages:
        doc, data = receipt(stem, package_id, version, data, commit)
        (out / "packages" / f"{stem}.asciiwall").write_bytes(data)
        (out / "receipts" / f"{stem}.json").write_text(json.dumps(doc), encoding="utf-8")
    return out


class IdentityAndRehearsalTests(unittest.TestCase):
    def setUp(self) -> None:
        cases = compat.strict_load(compat.CASES_PATH)
        self.manifest = copy.deepcopy(cases["base"]["manifest"])
        self.scene = copy.deepcopy(cases["base"]["scenes"]["base"])
        self.root = Path(tempfile.mkdtemp())

    def package(self, version: str, scene_version: str = "1.0") -> bytes:
        manifest = dict(self.manifest, version=version)
        return archive(manifest, dict(self.scene, scene_version=scene_version))

    def test_identity_rules(self) -> None:
        a, b = "a" * 64, "b" * 64
        result = compat.classify_identities([
            {"id": "x", "version": "1.0.0", "sha256": a}, {"id": "x", "version": "1.0.0", "sha256": a},
            {"id": "x", "version": "1.0.1", "sha256": b}, {"id": "y", "version": "2.0.0", "sha256": a},
            {"id": "y", "version": "2.0.0", "sha256": b}])
        self.assertEqual(len(result["duplicates"]), 1)
        self.assertEqual([(c["id"], c["version"]) for c in result["conflicts"]], [("y", "2.0.0")])
        self.assertEqual(result["coexisting"], {"x": ["1.0.0", "1.0.1"]})

    def test_rehearsal_passes_with_new_versions_and_untouched_prior_bytes(self) -> None:
        old = release(self.root, "old", [("fixture-1.0.0", "org.x", "1.0.0", self.package("1.0.0"), "4" * 40)])
        new = release(self.root, "new", [("fixture-1.1.0", "org.x", "1.1.0", self.package("1.1.0", "1.4"), "e" * 40)])
        result = compat.rehearse(old, new, compat.load_matrix())
        self.assertEqual(result["result"], "pass", result["findings"])
        newer = {(e["pin"], e["profile"]): e for e in result["evaluations"]}
        self.assertEqual(newer[(REVIEWED, "conformance-full")]["activatable"], "blocked")
        self.assertIn("scene-version-unsupported", newer[(REVIEWED, "conformance-full")]["reasons"])
        self.assertEqual(newer[(CANDIDATE, "desktop-live")]["activatable"], "live")

    def test_rehearsal_reports_newer_formats_safely(self) -> None:
        old = release(self.root, "old", [("fixture-1.0.0", "org.x", "1.0.0", self.package("1.0.0"), "4" * 40)])
        future = archive(dict(self.manifest, version="2.0.0", format_version="2.0"), self.scene)
        new = release(self.root, "new", [("fixture-2.0.0", "org.x", "2.0.0", future, "e" * 40)])
        result = compat.rehearse(old, new, compat.load_matrix())
        self.assertEqual(result["result"], "pass")
        self.assertTrue(all(not e["importable"] and e["activatable"] == "blocked" for e in result["evaluations"]))

    def test_rehearsal_blocks_changed_prior_bytes_reused_versions_and_conflicts(self) -> None:
        old = release(self.root, "old", [("fixture-1.0.0", "org.x", "1.0.0", self.package("1.0.0"), "4" * 40)])
        new = release(self.root, "new", [("fixture-1.0.0", "org.x", "1.0.0", self.package("1.0.0", "1.4"), "e" * 40),
                                         ("fixture-0.9.0", "org.x", "0.9.0", self.package("0.9.0"), "e" * 40)])
        (old / "packages" / "fixture-1.0.0.asciiwall").write_bytes(b"tampered")
        findings = compat.rehearse(old, new, compat.load_matrix())["findings"]
        codes = {finding.split(":", 1)[0] for finding in findings}
        self.assertEqual(codes, {"E-PRIOR-BYTES-CHANGED", "E-IDENTITY-CONFLICT", "E-VERSION-NOT-NEWER"})

    def test_cli_identities_exit_code(self) -> None:
        a = release(self.root, "a", [("p-1.0.0", "org.x", "1.0.0", b"one", "4" * 40)])
        b = release(self.root, "b", [("p-1.0.0", "org.x", "1.0.0", b"two", "4" * 40)])
        self.assertEqual(compat.main(["identities", str(a)]), 0)
        self.assertEqual(compat.main(["identities", str(a), str(b)]), 1)


class RehearsalEvidenceTests(unittest.TestCase):
    def test_committed_rehearsal_passed_and_kept_prior_versions(self) -> None:
        evidence = json.loads((ROOT / "reviews" / "compatibility" / "pin-upgrade-rehearsal-ec3a265a.json").read_text(encoding="utf-8"))
        rehearsal = evidence["rehearsal"]
        self.assertEqual(rehearsal["result"], "pass")
        self.assertEqual(rehearsal["findings"], [])
        self.assertEqual(rehearsal["identities"]["coexisting"]["org.asciiwall.library.event-horizon"], ["2.0.0", "2.0.1", "3.0.0"])
        self.assertEqual({r["engine_commit"] for r in rehearsal["old"]}, {evidence["reviewed_pin"]["commit"]})
        self.assertIn(evidence["reviewed_pin"]["commit"], {p["commit"] for p in compat.load_matrix()["pins"]})
        self.assertEqual({r["engine_commit"] for r in rehearsal["new"]}, {evidence["candidate_pin"]["commit"]})
        doc = compat.load_matrix()
        self.assertIn(evidence["candidate_pin"]["commit"], {p["commit"] for p in doc["pins"]})
        newer = [e for e in rehearsal["evaluations"] if e["version"] == "3.0.0"]
        self.assertTrue(all(e["activatable"] == ("blocked" if e["pin"] == REVIEWED else "live") for e in newer))


class CandidateBuildTests(unittest.TestCase):
    def test_candidate_builds_cannot_be_checked_against_the_lock(self) -> None:
        self.assertEqual(build_engine.main(["--engine-checkout", str(ROOT), "--candidate", "--check"]), 1)


if __name__ == "__main__":
    unittest.main()
