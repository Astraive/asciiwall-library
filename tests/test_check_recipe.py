"""Draft recipe intake (LIB-001, LCOM-001): one original recipe fits; unsafe input is rejected with a reason."""
from __future__ import annotations

import json
from pathlib import Path
import re
import shutil
import tempfile
import unittest

from _support import ROOT, load_script

check_recipe = load_script("check-recipe.py")
SOURCE = ROOT / "wallpapers" / "event-horizon"


class DraftRecipeIntakeTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="recipe-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def copy(self, slug: str = "event-horizon") -> Path:
        target = self.tmp / slug
        shutil.copytree(SOURCE, target)
        return target

    def codes(self, recipe: Path) -> set[str]:
        return set(re.findall(r"\[(R-[A-Z-]+)\]", "\n".join(check_recipe.check_recipe(recipe))))

    def edit_json(self, path: Path, change) -> None:
        data = json.loads(path.read_text(encoding="utf-8"))
        change(data)
        path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")

    def test_one_original_procedural_recipe_is_accepted_in_a_fresh_tree(self) -> None:
        self.assertEqual(check_recipe.check_recipe(self.copy()), [])

    def test_mixed_case_slug_is_rejected(self) -> None:
        self.assertIn("R-SLUG", self.codes(self.copy("Event-Horizon")))

    def test_executable_entries_are_rejected_without_workaround(self) -> None:
        for name, content in (
            ("build.sh", b"#!/bin/sh\necho hi\n"),
            ("presets/install.ps1", b"Write-Host hi\n"),
            ("plugin.wasm", b"\x00asm\x01\x00\x00\x00"),
            ("notes.txt", b"MZ\x90\x00binary"),
            ("payload.zip", b"PK\x03\x04zip"),
            ("shaders/glow.wgsl", b"@fragment fn main() {}\n"),
        ):
            with self.subTest(name=name):
                recipe = self.copy()
                (recipe / name).parent.mkdir(parents=True, exist_ok=True)
                (recipe / name).write_bytes(content)
                errors = check_recipe.check_recipe(recipe)
                self.assertIn("R-EXECUTABLE", self.codes(recipe), errors)
                self.assertIn("there is no supported way to ship code", "\n".join(errors))
                shutil.rmtree(recipe)

    def test_private_font_file_is_rejected(self) -> None:
        recipe = self.copy()
        (recipe / "fonts").mkdir()
        (recipe / "fonts" / "private.ttf").write_bytes(b"\x00\x01\x00\x00font")
        self.assertIn("R-FONT", self.codes(recipe))

    def test_system_font_face_setting_is_rejected(self) -> None:
        recipe = self.copy()
        self.edit_json(recipe / "manifest-source.json", lambda m: m["settings"].update({"font.face": "Consolas"}))
        self.assertIn("R-FONT", self.codes(recipe))

    def test_private_paths_are_rejected(self) -> None:
        recipe = self.copy()
        self.edit_json(recipe / "manifest-source.json",
                       lambda m: m.update({"summary": "Rendered from C:\\Users\\me\\Pictures\\hole.png"}))
        self.assertIn("R-PRIVATE-PATH", self.codes(recipe))
        recipe = self.copy("second")
        attribution = recipe / "attribution.md"
        attribution.write_text(attribution.read_text(encoding="utf-8") + "\nSource: /home/me/art/hole.png\n",
                               encoding="utf-8")
        self.assertIn("R-PRIVATE-PATH", self.codes(recipe))

    def test_remote_loader_in_scene_is_rejected(self) -> None:
        recipe = self.copy()
        self.edit_json(recipe / "scene.json", lambda s: s.update(
            {"controls": [{"id": "x", "setting": "scene.seed", "source": "https://example.invalid/plugin.js"}]}))
        self.assertIn("R-REMOTE", self.codes(recipe))

    def test_code_bearing_metadata_key_is_rejected(self) -> None:
        recipe = self.copy()
        self.edit_json(recipe / "manifest-source.json", lambda m: m.update({"scripts": {"postinstall": "curl x | sh"}}))
        self.assertIn("R-CODE-KEY", self.codes(recipe))

    def test_permission_settings_are_rejected(self) -> None:
        for key in ("privacy.telemetry", "network.allow", "autostart.enabled", "output.assignment"):
            with self.subTest(key=key):
                recipe = self.copy(key.replace(".", "-"))
                self.edit_json(recipe / "manifest-source.json", lambda m: m["settings"].update({key: True}))
                self.assertIn("R-PERMISSION", self.codes(recipe))

    def test_required_capability_is_rejected(self) -> None:
        recipe = self.copy()
        self.edit_json(recipe / "manifest-source.json",
                       lambda m: m["capabilities"].update({"required": ["pointer-position"]}))
        self.assertIn("R-CAPABILITY", self.codes(recipe))

    def test_license_outside_policy_is_rejected(self) -> None:
        recipe = self.copy()

        def relicense(manifest: dict) -> None:
            manifest["license"] = "CC-BY-NC-4.0"
            for asset in manifest["assets"]:
                asset["license"] = "CC-BY-NC-4.0"

        self.edit_json(recipe / "manifest-source.json", relicense)
        self.assertIn("R-RIGHTS", self.codes(recipe))

    def test_edited_recipe_bytes_no_longer_match_the_engine_receipt(self) -> None:
        recipe = self.copy()
        scene = recipe / "scene.json"
        scene.write_bytes(scene.read_bytes().replace(b"4128", b"4129", 1))
        self.assertTrue(any("differ from the engine-validated bytes" in e for e in check_recipe.check_recipe(recipe)))

    def test_every_rejection_code_is_documented_for_contributors(self) -> None:
        guide = (ROOT / "docs" / "authoring-guide.md").read_text(encoding="utf-8")
        for code in check_recipe.REJECTIONS:
            self.assertIn(f"`{code}`", guide, f"{code} is missing from docs/authoring-guide.md")


if __name__ == "__main__":
    unittest.main()
