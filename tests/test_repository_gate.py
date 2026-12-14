"""Fail-closed art gate and foundation layout (LIB-001)."""
from __future__ import annotations

import unittest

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

    def test_collections_catalog_and_packages_stay_fail_closed(self) -> None:
        for name in ("collections/minimal.json", "catalog/catalog.json", "catalog/catalog.sig",
                     "packages/x.asciiwall", "docs/clip.ascii-clip", "collections/readme.md"):
            with self.subTest(name=name):
                self.assertTrue(any("fail-closed" in e for e in self.gate(name)))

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


if __name__ == "__main__":
    unittest.main()
