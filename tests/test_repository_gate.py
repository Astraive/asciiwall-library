"""Fail-closed art gate and foundation layout (LIB-001)."""
from __future__ import annotations

import unittest
import unittest.mock

from _support import ROOT, load_script

repository = load_script("check-repository.py")


class ArtGateTests(unittest.TestCase):
    def gate(self, *relative: str) -> list[str]:
        files, _ = repository.repository_files()
        errors: list[str] = []
        repository.check_art_gate_fail_closed(files + [ROOT / name for name in relative], errors)
        return errors

    def test_current_tree_passes(self) -> None:
        self.assertEqual(self.gate(), [])

    def test_directory_ownership_notes_are_admitted(self) -> None:
        self.assertEqual(self.gate("collections/README.md", "catalog/README.md"), [])

    def test_catalog_and_packages_stay_fail_closed(self) -> None:
        for name in ("catalog/catalog.json", "catalog/catalog.sig", "packages/x.asciiwall", "docs/clip.ascii-clip",
                     "collections/readme.md", "collections/nested/minimal.json"):
            with self.subTest(name=name):
                self.assertTrue(any("fail-closed" in e for e in self.gate(name)))

    def test_collection_descriptors_are_admitted_only_through_the_collection_gate(self) -> None:
        self.assertEqual(self.gate("collections/minimal.json"), [])
        mock_findings = [load_script("check-collections.py").Finding("C-MISSING", "collections/x.json", "gone")]
        with unittest.mock.patch.object(load_script("check-collections.py"), "collection_findings",
                                        lambda: (1, mock_findings)):
            self.assertTrue(any("C-MISSING" in e for e in self.gate()))

    def test_planned_layout_exists(self) -> None:
        for name in ("collections/README.md", "catalog/README.md", "schemas/engine-schema-lock.json",
                     "licenses/repository-metadata-license.txt", "docs/repository-layout.md",
                     "docs/license-policy.md", "docs/authoring-guide.md"):
            self.assertTrue((ROOT / name).is_file(), name)
        self.assertTrue(any((ROOT / "tests" / "catalog-fixtures").iterdir()))
        self.assertTrue(any((ROOT / "tests" / "license-fixtures").iterdir()))

    def test_layout_table_names_every_top_level_directory(self) -> None:
        table = (ROOT / "docs" / "repository-layout.md").read_text(encoding="utf-8")
        for directory in ("wallpapers/", "collections/", "catalog/", "schemas/", "scripts/", "tests/catalog-fixtures/",
                          "tests/license-fixtures/", "reviews/gates/", ".github/workflows/", "licenses/"):
            self.assertIn(directory, table)


class WorkflowPolicyTests(unittest.TestCase):
    """LQA-001: secret-access and pull_request_target regression fixtures."""

    def test_untrusted_execution_patterns_are_refused(self) -> None:
        import json

        fixtures = ROOT / "tests" / "workflow-fixtures"
        expected = json.loads((fixtures / "expected.json").read_text(encoding="utf-8"))["cases"]
        self.assertEqual(sorted(expected), sorted(p.name for p in fixtures.glob("*.yml")))
        for name, messages in expected.items():
            with self.subTest(fixture=name):
                errors: list[str] = []
                text = (fixtures / name).read_text(encoding="utf-8")
                repository.check_yaml_and_workflow(f".github/workflows/{name}", text, errors)
                for message in messages:
                    self.assertTrue(any(message in error for error in errors), f"{message!r} not in {errors}")
                if not messages:
                    self.assertEqual(errors, [])

    def test_committed_workflows_hold_no_release_privileges(self) -> None:
        for path in sorted((ROOT / ".github" / "workflows").glob("*.yml")):
            errors: list[str] = []
            repository.check_yaml_and_workflow(f".github/workflows/{path.name}", path.read_text(encoding="utf-8"), errors)
            self.assertEqual(errors, [], path.name)


if __name__ == "__main__":
    unittest.main()
