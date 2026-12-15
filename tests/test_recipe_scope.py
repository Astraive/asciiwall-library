"""Per-recipe change scope (docs/recipe-contract.md)."""
from __future__ import annotations

import unittest

from _support import load_script

scope = load_script("check-recipe-scope.py")


class RecipeScopeTests(unittest.TestCase):
    def test_recipe_and_its_review_are_in_scope(self) -> None:
        slug, errors = scope.scope_errors(["wallpapers/quiet-waves/scene.json", "wallpapers/quiet-waves/preview.png",
                                           "reviews/quiet-waves/1.0.0.json"])
        self.assertEqual((slug, errors), ("quiet-waves", []))

    def test_shared_files_and_other_recipes_are_out_of_scope(self) -> None:
        for path in ("collections/minimal.json", "reviews/collection-selection.json", "scripts/check-recipe.py",
                     "wallpapers/matrix-rain/scene.json", "receipts/quiet-waves-1.0.0.json"):
            with self.subTest(path=path):
                _, errors = scope.scope_errors(["wallpapers/quiet-waves/scene.json", path], "quiet-waves")
                self.assertEqual(len(errors), 1, errors)
                self.assertIn(path, errors[0])

    def test_two_slugs_without_a_named_slug_fail(self) -> None:
        slug, errors = scope.scope_errors(["wallpapers/a/scene.json", "wallpapers/b/scene.json"])
        self.assertIsNone(slug)
        self.assertTrue(errors)


if __name__ == "__main__":
    unittest.main()
