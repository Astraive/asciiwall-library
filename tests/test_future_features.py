"""AST-038: readiness matrix for the later-capability recipes, and the draft-v1 validator staying closed."""
from __future__ import annotations

import copy
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest import mock

from _support import ROOT, load_script

future = load_script("check-future-features.py")
check_recipe = load_script("check-recipe.py")

FIXTURES = ROOT / "tests" / "catalog-fixtures" / "future-features" / "cases.json"
SCHEMA = ROOT / "schemas" / "future-recipe-readiness.schema.json"
SLUGS = ["lorenz-attractor", "boid-garden", "reaction-diffusion", "cellular-life", "ascii-fire", "wireframe-torus",
         "audio-spectrum", "day-night-field"]


def load() -> tuple[dict, dict, dict]:
    return (copy.deepcopy(future.strict_load(future.MATRIX_PATH)), future.strict_load(future.LOCK_PATH),
            copy.deepcopy(future.strict_load(future.COMPAT_PATH)))


def errors_for(matrix: dict, lock: dict | None = None, compat: dict | None = None) -> list[str]:
    _, base_lock, base_compat = load()
    return future.matrix_errors(matrix, lock or base_lock, compat or base_compat)


def capability(matrix: dict, cap_id: str) -> dict:
    return next(cap for cap in matrix["capabilities"] if cap["id"] == cap_id)


def recipe(matrix: dict, slug: str) -> dict:
    return next(row for row in matrix["recipes"] if row["slug"] == slug)


class CommittedMatrixTests(unittest.TestCase):
    def test_committed_matrix_is_valid_and_docs_are_current(self) -> None:
        errors, notes = future.check()
        self.assertEqual(errors, [])
        self.assertTrue(any("8 blocked" in note for note in notes), notes)

    def test_all_eight_rows_are_blocked_and_unadvertised_with_named_bounds_and_conformance(self) -> None:
        matrix, _, _ = load()
        self.assertEqual(sorted(row["slug"] for row in matrix["recipes"]), sorted(SLUGS))
        for row in matrix["recipes"]:
            with self.subTest(slug=row["slug"]):
                self.assertEqual(row["status"], "blocked")
                self.assertFalse(row["advertised"])
                self.assertIsNone(row["minimum_version_declaration"])
                self.assertTrue(row["blocking_capabilities"])
                self.assertTrue(row["bounds"] and row["conformance"] and row["engine_interface"])

    def test_every_unavailable_capability_names_proof_of_absence_and_the_upstream_contract(self) -> None:
        matrix, _, _ = load()
        unavailable = [cap for cap in matrix["capabilities"] if cap["status"] == "unavailable"]
        self.assertGreaterEqual(len(unavailable), 8)
        for cap in unavailable:
            with self.subTest(capability=cap["id"]):
                self.assertTrue(cap["unavailable"]["absence_evidence"])
                self.assertTrue(cap["unavailable"]["required_upstream"])
                self.assertIsNone(cap["contract"])

    def test_every_available_capability_names_api_version_and_tests(self) -> None:
        matrix, _, _ = load()
        for cap in matrix["capabilities"]:
            if cap["status"] != "available":
                continue
            with self.subTest(capability=cap["id"]):
                self.assertTrue(cap["contract"]["api"])
                self.assertTrue(any(item["kind"] == "test" for item in cap["evidence"]))

    def test_audio_analysis_is_unavailable_and_microphone_stays_out_of_scope(self) -> None:
        matrix, _, _ = load()
        audio = capability(matrix, "audio-analysis-signal")
        self.assertEqual(audio["status"], "unavailable")
        self.assertIn("microphone", audio["unavailable"]["required_upstream"])
        self.assertIn("audio-analysis-signal", recipe(matrix, "audio-spectrum")["blocking_capabilities"])

    def test_the_closed_schema_and_the_validator_agree_on_every_key_set(self) -> None:
        schema = json.loads(SCHEMA.read_text(encoding="utf-8"))
        defs = schema["$defs"]

        def keys(node: dict) -> set[str]:
            self.assertFalse(node["additionalProperties"])
            self.assertEqual(set(node["required"]), set(node["properties"]))
            return set(node["properties"])

        contract = defs["capability"]["properties"]["contract"]["oneOf"][1]
        self.assertEqual(keys(schema), future.TOP_KEYS)
        self.assertEqual(keys(schema["properties"]["engine_pin"]), future.PIN_KEYS)
        self.assertEqual(keys(defs["capability"]), future.CAPABILITY_KEYS)
        self.assertEqual(keys(contract), future.CONTRACT_KEYS)
        self.assertEqual(keys(defs["capability"]["properties"]["unavailable"]["oneOf"][1]), future.UNAVAILABLE_KEYS)
        self.assertEqual(keys(defs["capability"]["properties"]["internal_implementation"]["oneOf"][1]), future.INTERNAL_KEYS)
        self.assertEqual(keys(defs["evidence"]), future.EVIDENCE_KEYS)
        self.assertEqual(keys(defs["bound"]), future.BOUND_KEYS)
        self.assertEqual(keys(defs["recipe"]), future.RECIPE_KEYS)
        self.assertEqual(keys(defs["recipe"]["properties"]["minimum_version_declaration"]["oneOf"][1]),
                         future.DECLARATION_KEYS)
        self.assertEqual(set(defs["recipe"]["properties"]["slug"]["enum"]), set(future.RECIPES))


class MatrixRuleTests(unittest.TestCase):
    def test_unknown_and_missing_keys_are_rejected(self) -> None:
        matrix, _, _ = load()
        matrix["extra"] = 1
        self.assertTrue(any("unknown ['extra']" in error for error in errors_for(matrix)))
        matrix, _, _ = load()
        del recipe(matrix, "boid-garden")["conformance"]
        self.assertTrue(any("missing ['conformance']" in error for error in errors_for(matrix)))

    def test_duplicate_json_keys_are_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "dup.json"
            path.write_text('{"a": 1, "a": 2}', encoding="utf-8")
            with self.assertRaises(future.FutureFeatureError):
                future.strict_load(path)

    def test_status_is_derived_and_cannot_be_edited(self) -> None:
        matrix, _, _ = load()
        recipe(matrix, "lorenz-attractor")["status"] = "ready-for-artifact-review"
        self.assertTrue(any("derived status is 'blocked'" in error for error in errors_for(matrix)))
        matrix, _, _ = load()
        recipe(matrix, "lorenz-attractor")["blocking_capabilities"] = []
        self.assertTrue(any("blocking_capabilities" in error for error in errors_for(matrix)))

    def test_no_recipe_may_be_advertised(self) -> None:
        matrix, _, _ = load()
        recipe(matrix, "ascii-fire")["advertised"] = True
        self.assertTrue(any("advertised" in error for error in errors_for(matrix)))

    def test_a_blocked_recipe_cannot_carry_a_minimum_version_declaration(self) -> None:
        matrix, _, _ = load()
        recipe(matrix, "wireframe-torus")["minimum_version_declaration"] = {
            "scene_version": "1.4", "features": ["scene-program-v1"], "min_engine": "0.1.0"}
        self.assertTrue(any("no declaration until a reviewed upstream contract" in error for error in errors_for(matrix)))

    def test_available_requires_evidence_and_unavailable_claims_none(self) -> None:
        matrix, _, _ = load()
        capability(matrix, "fixed-step-scene-clock")["evidence"] = []
        self.assertTrue(any("must list at least 1 evidence" in error for error in errors_for(matrix)))
        matrix, _, _ = load()
        capability(matrix, "ode-solver-contract")["evidence"] = copy.deepcopy(capability(matrix, "trails-bounded-history")["evidence"])
        self.assertTrue(any("claims no contract, evidence or bounds" in error for error in errors_for(matrix)))
        matrix, _, _ = load()
        capability(matrix, "ode-solver-contract")["unavailable"]["absence_evidence"] = []
        self.assertTrue(any("absence_evidence" in error for error in errors_for(matrix)))

    def test_flipping_a_capability_to_available_without_a_contract_is_rejected(self) -> None:
        matrix, _, _ = load()
        capability(matrix, "audio-analysis-signal")["status"] = "available"
        errors = errors_for(matrix)
        self.assertTrue(errors, "an unproven capability must not become available by editing its status")

    def test_internal_engine_code_is_never_availability(self) -> None:
        matrix, _, _ = load()
        cap = capability(matrix, "trails-bounded-history")
        cap["internal_implementation"] = copy.deepcopy(capability(matrix, "fire-portable-node")["internal_implementation"])
        self.assertTrue(any("internal_implementation records engine-internal code" in error for error in errors_for(matrix)))

    def test_unknown_capability_reference_and_orphans_are_rejected(self) -> None:
        matrix, _, _ = load()
        recipe(matrix, "boid-garden")["required_capabilities"].append("nonexistent-capability")
        self.assertTrue(any("unknown capability" in error for error in errors_for(matrix)))
        matrix, _, _ = load()
        for row in matrix["recipes"]:
            if "cube-wireframe-projection" in row["required_capabilities"]:
                row["required_capabilities"].remove("cube-wireframe-projection")
        self.assertTrue(any("required by no recipe" in error for error in errors_for(matrix)))

    def test_recipe_set_and_tickets_are_fixed(self) -> None:
        matrix, _, _ = load()
        matrix["recipes"].pop()
        self.assertTrue(any("exactly the eight later recipes" in error for error in errors_for(matrix)))
        matrix, _, _ = load()
        recipe(matrix, "cellular-life")["ticket"] = "AST-031"
        self.assertTrue(any("cellular-life is AST-032" in error for error in errors_for(matrix)))
        matrix, _, _ = load()
        recipe(matrix, "cellular-life")["slug"] = "matrix-rain"
        self.assertTrue(any("not one of the eight" in error for error in errors_for(matrix)))

    def test_pin_must_follow_the_engine_lock_and_the_reviewed_compatibility_pin(self) -> None:
        matrix, lock, compat = load()
        lock = copy.deepcopy(lock)
        lock["engine"]["commit"] = "1" * 40
        self.assertTrue(any("engine_pin.commit" in error for error in errors_for(matrix, lock, compat)))
        matrix, lock, compat = load()
        matrix["engine_pin"]["name"] = "reviewed-0.1.0-01c4030c"
        self.assertTrue(any("same commit" in error for error in errors_for(matrix, lock, compat)))
        matrix, lock, compat = load()
        matrix["engine_pin"]["name"] = "unknown-pin"
        self.assertTrue(any("not a pin" in error for error in errors_for(matrix, lock, compat)))

    def test_registry_kinds_and_features_must_exist_at_the_pin(self) -> None:
        matrix, lock, compat = load()
        capability(matrix, "program-field-per-cell")["contract"]["registry_kinds"].append("ghost-kind")
        self.assertTrue(any("ghost-kind" in error for error in errors_for(matrix, lock, compat)))
        matrix, lock, compat = load()
        capability(matrix, "program-field-per-cell")["contract"]["feature"] = "scene-other-v1"
        self.assertTrue(any("requires feature" in error for error in errors_for(matrix, lock, compat)))
        matrix, lock, compat = load()
        capability(matrix, "program-field-per-cell")["contract"]["scene_version"] = "1.3"
        self.assertTrue(any("needs scene 1.4" in error for error in errors_for(matrix, lock, compat)))

    def test_a_pin_refresh_that_names_a_later_recipe_kind_forces_a_rereview(self) -> None:
        matrix, lock, compat = load()
        pin = next(p for p in compat["pins"] if p["name"] == matrix["engine_pin"]["name"])
        pin["registry"]["node_kinds"].append({"kind": "lorenz-attractor", "required_feature": "scene-ode-v1", "scene_version": "1.5"})
        self.assertTrue(any("now names node kind 'lorenz-attractor'" in error for error in errors_for(matrix, lock, compat)))

    def test_advertising_a_blocked_recipe_anywhere_in_the_tree_is_rejected(self) -> None:
        matrix, _, _ = load()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "wallpapers" / "lorenz-attractor").mkdir(parents=True)
            (root / "collections").mkdir()
            (root / "collections" / "featured.json").write_text('{"members": ["boid-garden", "boid-garden-extra"]}', encoding="utf-8")
            (root / "catalog").mkdir()
            (root / "catalog" / "catalog.json").write_text('{"packages": [{"id": "ascii-fire"}]}', encoding="utf-8")
            with mock.patch.object(future, "ROOT", root):
                errors: list[str] = []
                future.check_advertising(matrix, errors)
        text = "\n".join(errors)
        self.assertIn("wallpapers/lorenz-attractor", text)
        self.assertIn("collections/featured.json: names boid-garden", text)
        self.assertIn("catalog/catalog.json: names ascii-fire", text)
        self.assertNotIn("boid-garden-extra", text)

    def test_stale_generated_tables_are_detected(self) -> None:
        matrix, _, _ = load()
        with tempfile.TemporaryDirectory() as tmp:
            doc = Path(tmp) / "doc.md"
            doc.write_text(future.DOC_PATH.read_text(encoding="utf-8").replace("| **blocked** |", "| **ready** |", 1), encoding="utf-8")
            with mock.patch.object(future, "DOC_PATH", doc):
                self.assertTrue(any("stale" in error for error in future.doc_errors(matrix)))
            doc.write_text("no markers", encoding="utf-8")
            with mock.patch.object(future, "DOC_PATH", doc):
                self.assertTrue(any("markers missing" in error for error in future.doc_errors(matrix)))


class EvidenceVerificationTests(unittest.TestCase):
    """The git-object verifier, exercised against a tiny repository so no engine checkout is required."""

    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="evidence-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        repo = self.tmp / "engine"
        (repo / "crates" / "demo" / "src").mkdir(parents=True)
        (repo / "crates" / "demo" / "tests").mkdir(parents=True)
        (repo / "crates" / "demo" / "src" / "limits.rs").write_text(
            "pub const MAX_THING: usize = 4 * 1024;\npub const BIG: u32 = 1 << 5;\npub const LIT: u16 = 8_192;\n"
            "pub const ROLE: &str = \"ld.state\";\n", encoding="utf-8")
        (repo / "crates" / "demo" / "tests" / "proof.rs").write_text("#[test]\nfn it_is_proven() {}\n", encoding="utf-8")
        env = {**{k: v for k, v in os.environ.items() if not k.startswith("GIT_")},
               "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid",
               "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.invalid"}
        for args in (["init", "-q"], ["add", "-A"], ["commit", "-q", "-m", "x"]):
            subprocess.run(["git", "-C", str(repo), *args], check=True, env=env, capture_output=True)
        self.repo = repo
        self.commit = subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"], check=True, capture_output=True,
                                     text=True, env=env).stdout.strip()

    def matrix(self, **changes: object) -> dict:
        evidence = [{"kind": "test", "path": "crates/demo/tests/proof.rs", "name": "it_is_proven"},
                    {"kind": "symbol", "path": "crates/demo/src/limits.rs", "name": "pub const ROLE"}]
        bounds = [{"name": "MAX_THING", "value": 4096, "source": "crates/demo/src/limits.rs"},
                  {"name": "BIG", "value": 32, "source": "crates/demo/src/limits.rs"},
                  {"name": "LIT", "value": 8192, "source": "crates/demo/src/limits.rs"}]
        cap = {"id": "demo", "status": "available", "evidence": evidence, "bounds": bounds, "unavailable": None,
               "internal_implementation": None}
        cap.update(changes)
        return {"engine_pin": {"commit": self.commit}, "capabilities": [cap]}

    def test_matching_tests_symbols_and_bounds_verify(self) -> None:
        checked, errors = future.evidence_errors(self.matrix(), self.repo)
        self.assertEqual((checked, errors), (5, []))

    def test_missing_test_symbol_file_and_wrong_bound_are_reported(self) -> None:
        matrix = self.matrix()
        cap = matrix["capabilities"][0]
        cap["evidence"] = [{"kind": "test", "path": "crates/demo/tests/proof.rs", "name": "it_is_unproven"},
                           {"kind": "symbol", "path": "crates/demo/src/limits.rs", "name": "pub const GHOST"},
                           {"kind": "test", "path": "crates/demo/tests/missing.rs", "name": "it_is_proven"}]
        cap["bounds"] = [{"name": "MAX_THING", "value": 4095, "source": "crates/demo/src/limits.rs"},
                         {"name": "NOPE", "value": 1, "source": "crates/demo/src/limits.rs"}]
        _, errors = future.evidence_errors(matrix, self.repo)
        text = "\n".join(errors)
        for needle in ("no function it_is_unproven", "'pub const GHOST' is not in", "does not exist at",
                       "bound MAX_THING: the pinned engine has 4096", "bound NOPE: the pinned engine has None"):
            self.assertIn(needle, text)

    def test_a_commit_that_does_not_hold_the_evidence_fails_every_item(self) -> None:
        matrix = self.matrix()
        matrix["engine_pin"]["commit"] = "0" * 40
        checked, errors = future.evidence_errors(matrix, self.repo)
        self.assertEqual(len(errors), checked)

    def test_constant_expressions_are_restricted_to_integer_arithmetic(self) -> None:
        self.assertEqual(future._const_value("4 * 1024 * 1024"), 4194304)
        self.assertEqual(future._const_value("1 << 25"), 33554432)
        self.assertEqual(future._const_value("8_192"), 8192)
        self.assertEqual(future._const_value("20_000u32"), 20000)
        self.assertIsNone(future._const_value("__import__('os').getcwd()"))
        self.assertIsNone(future._const_value("MAX_OTHER"))


@unittest.skipUnless(os.environ.get("LIBRARY_ENGINE_CHECKOUT"), "set LIBRARY_ENGINE_CHECKOUT to an Astraive/asciiwall checkout")
class PinnedEngineEvidenceTests(unittest.TestCase):
    def test_every_cited_test_symbol_and_bound_exists_at_the_pinned_commit(self) -> None:
        errors, notes = future.check(Path(os.environ["LIBRARY_ENGINE_CHECKOUT"]))
        self.assertEqual(errors, [])
        self.assertTrue(any("evidence item(s) verified" in note for note in notes))


class DraftV1StaysClosedTests(unittest.TestCase):
    """Unknown future kinds still fail the draft-v1 recipe validator; no shim accepts them."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.doc = json.loads(FIXTURES.read_text(encoding="utf-8"))

    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="future-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def copy(self) -> Path:
        target = self.tmp / self.doc["base_recipe"]
        shutil.copytree(ROOT / "wallpapers" / self.doc["base_recipe"], target)
        return target

    @staticmethod
    def edit(path: Path, change) -> None:
        data = json.loads(path.read_text(encoding="utf-8"))
        change(data)
        path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")

    def test_the_unmutated_base_recipe_passes(self) -> None:
        self.assertEqual(check_recipe.check_recipe(self.copy()), [])

    def test_every_future_capability_case_is_rejected_with_its_reason(self) -> None:
        for case in self.doc["cases"]:
            with self.subTest(case=case["id"]):
                recipe_dir = self.copy()
                scene, manifest = recipe_dir / "scene.json", recipe_dir / "manifest-source.json"
                value = case["value"]
                if case["mutation"] == "scene-node-kind":
                    self.edit(scene, lambda d: d["nodes"][0].update(kind=value))
                elif case["mutation"] == "scene-version":
                    self.edit(scene, lambda d: d.update(scene_version=value))
                elif case["mutation"] == "scene-key":
                    self.edit(scene, lambda d: d.update(value))
                elif case["mutation"] == "manifest-optional-capability":
                    self.edit(manifest, lambda d: d["capabilities"]["optional"].append(value))
                else:
                    self.fail(f"unknown mutation {case['mutation']}")
                errors = check_recipe.check_recipe(recipe_dir)
                self.assertTrue(any(case["expect"] in error for error in errors), (case["expect"], errors))
                shutil.rmtree(recipe_dir)

    def test_the_corpus_covers_every_later_recipe(self) -> None:
        covered = {case["recipe"] for case in self.doc["cases"]}
        self.assertEqual(covered, set(SLUGS))

    def test_no_later_recipe_slug_is_a_known_node_kind(self) -> None:
        known = set(check_recipe.SCENE_1_0_KINDS) | set(check_recipe.SCENE_EXTENSIONS)
        self.assertEqual(known & set(SLUGS), set())


if __name__ == "__main__":
    unittest.main()
