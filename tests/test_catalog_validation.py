"""Closed draft catalog schema (CAT-001) and bounded semantic validation (CAT-002)."""
from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest

from _catalog_cases import FIXTURES, canonical, load_corpus, materialize
from _support import ROOT, load_script

validate_catalog = load_script("validate-catalog.py")


class CorpusMixin:
    corpus = ""

    def run_corpus(self) -> None:
        base, cases = load_corpus(self.corpus)
        self.assertTrue(cases)
        names = [case["name"] for case in cases]
        self.assertEqual(len(names), len(set(names)), "case names must be unique")
        for case in cases:
            with self.subTest(case=case["name"]):
                raw = materialize(base, case)
                now = validate_catalog.parse_utc(case["now"]) if "now" in case else None
                result = validate_catalog.validate_bytes(
                    raw,
                    policy=case.get("policy", "curated"),
                    accepted_sequence=case.get("accepted_sequence"),
                    now=now,
                )
                got = [list(d.as_tuple()) for d in result.diagnostics]
                self.assertEqual(got, case["expect"], result.diagnostics)
                if "freshness" in case:
                    self.assertEqual(result.freshness, case["freshness"])
                # Every diagnostic is deterministic: a second run gives identical output.
                again = validate_catalog.validate_bytes(raw, policy=case.get("policy", "curated"),
                                                        accepted_sequence=case.get("accepted_sequence"), now=now)
                self.assertEqual([repr(d) for d in again.diagnostics], [repr(d) for d in result.diagnostics])


class CatalogSchemaTests(CorpusMixin, unittest.TestCase):
    corpus = "schema"

    def test_boundary_corpus_gives_exact_codes_and_paths(self) -> None:
        self.run_corpus()

    def test_corpus_covers_every_required_field_and_limit(self) -> None:
        schema = validate_catalog.load_schema()
        _, cases = load_corpus("schema")
        names = {case["name"] for case in cases}
        for field in schema["required"]:
            self.assertIn(f"missing-root-{field}", names)
        entry = schema["properties"]["entries"]["items"]
        for field in entry["required"]:
            self.assertIn(f"missing-entry-{field}", names)
        for art in ("package", "preview"):
            for field in entry["properties"][art]["required"]:
                self.assertIn(f"missing-{art}-{field}", names)
        for kind in entry["properties"]["source_kind"]["enum"]:
            self.assertIn(f"source-kind-{kind}", names)
        for field, low, high in (("id", 120, 121), ("name", 120, 121), ("summary", 300, 301), ("license", 120, 121),
                                 ("version", 80, 81), ("engine_min_version", 80, 81)):
            self.assertTrue({f"{field}-{low}", f"{field}-{high}"} <= names, field)
        for name in ("entries-10000", "entries-10001", "authors-16", "authors-17", "tags-16", "tags-17", "features-32",
                     "features-33", "package-size-1gib-plus-1", "preview-url-2049", "unknown-root-field",
                     "unknown-entry-field", "unknown-package-field", "unknown-preview-field"):
            self.assertIn(name, names)

    def test_schema_matches_the_upstream_source_contract_and_stays_draft(self) -> None:
        schema = validate_catalog.load_schema()
        self.assertEqual(schema["$schema"], "https://json-schema.org/draft/2020-12/schema")
        self.assertEqual(schema["$id"], "urn:asciiwall:schema:catalog:1.0")
        self.assertTrue(schema["$comment"].startswith("DRAFT."))
        self.assertIn("never trust", schema["$comment"])
        self.assertFalse(schema["additionalProperties"])
        entry = schema["properties"]["entries"]["items"]
        self.assertFalse(entry["additionalProperties"])
        self.assertFalse(entry["properties"]["package"]["additionalProperties"])
        self.assertFalse(entry["properties"]["preview"]["additionalProperties"])
        self.assertNotIn("preview", entry["required"])

    def test_evaluator_refuses_schema_keywords_it_would_ignore(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "schema.json"
            schema = json.loads((ROOT / "schemas" / "catalog.schema.json").read_text(encoding="utf-8"))
            schema["properties"]["catalog_id"]["oneOf"] = [{"type": "string"}]
            path.write_text(json.dumps(schema), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "unsupported schema keyword"):
                validate_catalog.load_schema(path)

    def test_illustrative_example_is_schema_valid_but_never_a_curated_release(self) -> None:
        raw = (FIXTURES / "schema" / "illustrative-example-invalid.json").read_bytes()
        self.assertTrue(validate_catalog.validate_bytes(raw, policy="structural").ok)
        result = validate_catalog.validate_bytes(raw, policy="curated")
        self.assertEqual([d.code for d in result.diagnostics], ["placeholder_artifact"])


class CatalogSemanticTests(CorpusMixin, unittest.TestCase):
    corpus = "semantic"

    def test_semantic_corpus_gives_deterministic_diagnostics(self) -> None:
        self.run_corpus()

    def test_oversized_input_is_refused_before_parsing(self) -> None:
        calls = []
        original = validate_catalog.strict_loads
        validate_catalog.strict_loads = lambda text: calls.append(text) or original(text)
        try:
            raw = b"{" + b" " * validate_catalog.MAX_CATALOG_BYTES
            result = validate_catalog.validate_bytes(raw)
        finally:
            validate_catalog.strict_loads = original
        self.assertEqual([d.as_tuple() for d in result.diagnostics], [("catalog_too_large", "$")])
        self.assertEqual(calls, [])

    def test_bounded_reader_never_loads_more_than_the_limit_plus_one(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "big.json"
            with path.open("wb") as handle:
                handle.truncate(validate_catalog.MAX_CATALOG_BYTES + 4096)
            self.assertEqual(len(validate_catalog.read_bounded(path)), validate_catalog.MAX_CATALOG_BYTES + 1)

    def test_private_file_and_credentialed_urls_never_enter_the_curated_catalog(self) -> None:
        base, cases = load_corpus("semantic")
        blocked = {"url-file-scheme", "url-userinfo", "url-loopback-v4", "url-private-v4", "url-loopback-v6",
                   "url-link-local-metadata", "url-other-host", "url-other-repo"}
        for case in cases:
            if case["name"] in blocked:
                with self.subTest(case=case["name"]):
                    self.assertFalse(validate_catalog.validate_bytes(materialize(base, case)).ok)

    def test_semver_precedence_follows_semver_2(self) -> None:
        ordered = ["1.0.0-alpha", "1.0.0-alpha.1", "1.0.0-alpha.beta", "1.0.0-beta", "1.0.0-beta.2",
                   "1.0.0-beta.11", "1.0.0-rc.1", "1.0.0", "1.0.1", "1.2.0", "1.10.0", "2.0.0"]
        keys = [validate_catalog.semver_precedence(version) for version in ordered]
        self.assertEqual(keys, sorted(keys))
        self.assertEqual(validate_catalog.semver_precedence("1.0.0+build.7"), validate_catalog.semver_precedence("1.0.0"))
        self.assertIsNone(validate_catalog.semver_precedence("01.0.0"))

    def test_curated_order_uses_semver_precedence(self) -> None:
        base, _ = load_corpus("semantic")

        def entries(*versions: str) -> bytes:
            document = json.loads(canonical(base))
            template = document["entries"][0]
            document["entries"] = [dict(template, version=version) for version in versions]
            return canonical(document)

        self.assertTrue(validate_catalog.validate_bytes(entries("1.0.0-rc.1", "1.0.0", "1.10.0")).ok)
        wrong = validate_catalog.validate_bytes(entries("1.0.0", "1.0.0-rc.1"))
        self.assertEqual([d.as_tuple() for d in wrong.diagnostics], [("entry_order", "$.entries[1]")])
        textual = validate_catalog.validate_bytes(entries("1.10.0", "1.9.0"))
        self.assertEqual([d.code for d in textual.diagnostics], ["entry_order"])

    def test_cli_reports_failures_with_nonzero_exit(self) -> None:
        base, _ = load_corpus("semantic")
        with tempfile.TemporaryDirectory() as tmp:
            good = Path(tmp) / "catalog.json"
            good.write_bytes(canonical(base))
            self.assertEqual(validate_catalog.main([str(good), "--now", "2026-11-20T00:00:00Z"]), 0)
            bad = dict(base, expires_at=base["published_at"])
            good.write_bytes(canonical(bad))
            self.assertEqual(validate_catalog.main([str(good)]), 1)


if __name__ == "__main__":
    unittest.main()
