"""Original still-image recipes (AST-021..AST-023): reproducible generated sources, the image-recipe
draft gate and the exact settings-to-harness mapping."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import shutil
import tempfile
import unittest
import zlib

from _support import ROOT, load_script

check_recipe = load_script("check-recipe.py")
media = load_script("generate-still-media.py")
harness = load_script("still-harness.py")
SLUGS = ("mountain-study", "botanical-study", "city-outline")


class GeneratedSourceTests(unittest.TestCase):
    def test_every_committed_source_regenerates_from_its_record(self) -> None:
        recipes = media.image_recipes()
        self.assertEqual(sorted(r.name for r in recipes), sorted(SLUGS))
        for recipe in recipes:
            with self.subTest(recipe=recipe.name):
                self.assertEqual(media.check(recipe), [])

    def test_generation_is_deterministic_and_seed_dependent(self) -> None:
        record = media.load_record(ROOT / "wallpapers" / "city-outline")
        small = dict(record, width=160, height=160)
        first, second = media.generate(small), media.generate(small)
        self.assertEqual(first, second)
        reseeded = media.generate(dict(small, seed=small["seed"] + 1))
        self.assertNotEqual(first[0], reseeded[0])

    def test_encoded_png_round_trips_through_the_independent_decoder(self) -> None:
        record = media.load_record(ROOT / "wallpapers" / "botanical-study")
        pixels, png = media.generate(dict(record, width=96, height=64))
        self.assertEqual(media.decode_gray_png(png), (96, 64, pixels))

    def test_records_are_original_cc0_with_a_described_method(self) -> None:
        for slug in SLUGS:
            record = json.loads((ROOT / "wallpapers" / slug / "media-source.json").read_text(encoding="utf-8"))
            with self.subTest(slug=slug):
                self.assertEqual(record["license"], "CC0-1.0")
                self.assertEqual(record["author"], "AsciiWall contributors")
                self.assertEqual(record["generator"]["path"], "scripts/generate-still-media.py")
                self.assertGreater(len(record["method"]), 40)

    def test_a_tampered_record_or_asset_is_detected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            recipe = Path(tmp) / "mountain-study"
            shutil.copytree(ROOT / "wallpapers" / "mountain-study", recipe)
            path = recipe / "media-source.json"
            record = json.loads(path.read_text(encoding="utf-8"))
            record["parameters"]["moon"]["radius"] = record["parameters"]["moon"]["radius"] * 1.5
            path.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
            self.assertTrue(any("pixels differ" in f or "pixels_sha256" in f for f in media.check(recipe)))

    def test_unknown_generator_is_refused(self) -> None:
        record = media.load_record(ROOT / "wallpapers" / "mountain-study")
        with tempfile.TemporaryDirectory() as tmp:
            recipe = Path(tmp) / "mountain-study"
            recipe.mkdir()
            bad = dict(record, generator=dict(record["generator"], name="stock-photo"))
            (recipe / "media-source.json").write_text(json.dumps(bad), encoding="utf-8")
            with self.assertRaises(media.MediaError):
                media.load_record(recipe)


class ImageRecipeGateTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="still-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def copy(self, slug: str = "city-outline") -> Path:
        target = self.tmp / slug
        shutil.copytree(ROOT / "wallpapers" / slug, target)
        return target

    def edit_json(self, path: Path, change) -> None:
        data = json.loads(path.read_text(encoding="utf-8"))
        change(data)
        path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")

    def test_the_committed_image_recipes_are_accepted(self) -> None:
        for slug in SLUGS:
            with self.subTest(slug=slug):
                self.assertEqual(check_recipe.check_recipe(self.copy(slug)), [])

    def test_a_swapped_source_image_is_rejected(self) -> None:
        recipe = self.copy()
        source = recipe / "assets" / "city-outline.png"
        pixels = bytes(64 * 64)
        source.write_bytes(media.encode_png(64, 64, pixels))
        errors = "\n".join(check_recipe.check_recipe(recipe))
        self.assertIn("bytes differ from the generator record", errors)

    def test_an_image_recipe_with_a_scene_file_is_rejected(self) -> None:
        recipe = self.copy()
        shutil.copyfile(ROOT / "wallpapers" / "event-horizon" / "scene.json", recipe / "scene.json")
        self.assertTrue(check_recipe.check_recipe(recipe))

    def test_edge_strength_beyond_the_pinned_gain_is_rejected(self) -> None:
        recipe = self.copy()
        self.edit_json(recipe / "presets" / "low-power.json",
                       lambda doc: doc["settings"].__setitem__("conversion.edge-strength", 1.5))
        self.edit_json(recipe / "recipe.json",
                       lambda meta: meta["presets"][1]["settings"].__setitem__("conversion.edge-strength", 1.5))
        errors = "\n".join(check_recipe.check_recipe(recipe))
        self.assertIn("cannot render it exactly", errors)

    def test_preset_settings_must_equal_the_preset_file(self) -> None:
        recipe = self.copy()
        self.edit_json(recipe / "presets" / "reduced-motion.json",
                       lambda doc: doc["settings"].__setitem__("grid.columns", 200))
        self.assertIn("settings must equal presets/reduced-motion.json", "\n".join(check_recipe.check_recipe(recipe)))

    def test_a_receipt_from_another_harness_is_rejected(self) -> None:
        recipe = self.copy()
        self.edit_json(recipe / "engine-receipt.json",
                       lambda receipt: receipt["engine"].__setitem__("harness_sha256", "0" * 64))
        self.assertIn("harness_sha256", "\n".join(check_recipe.check_recipe(recipe)))

    def test_a_global_observer_capability_is_rejected(self) -> None:
        recipe = self.copy()
        self.edit_json(recipe / "recipe.json",
                       lambda meta: meta["presets"][0].__setitem__("capabilities", {"required": [],
                                                                                   "optional": ["pointer"]}))
        self.assertIn("consumes no capability", "\n".join(check_recipe.check_recipe(recipe)))

    def test_previews_cover_both_layouts_and_a_contain_fallback(self) -> None:
        for slug in SLUGS:
            meta = json.loads((ROOT / "wallpapers" / slug / "recipe.json").read_text(encoding="utf-8"))
            previews = {p["path"]: p for p in meta["previews"]}
            with self.subTest(slug=slug):
                self.assertEqual((previews["preview.png"]["layout"], previews["preview.png"]["columns"],
                                  previews["preview.png"]["rows"]), ("wide", 200, 56))
                self.assertEqual((previews["preview-portrait.png"]["layout"], previews["preview-portrait.png"]["columns"],
                                  previews["preview-portrait.png"]["rows"]), ("portrait", 68, 120))
                self.assertEqual(previews["fallback.png"]["fit"], "contain")


class HarnessMappingTests(unittest.TestCase):
    QUALITY = {
        "grid.columns": 240, "grid.fit": "cover", "grid.anchor-x": 0.5, "grid.anchor-y": 0.28,
        "conversion.matcher": "structural", "conversion.edge-strength": 0.5, "color.mode": "monochrome",
        "color.foreground": "#f2dfb8ff", "color.background": "#0a0a10ff", "charset.mode": "custom",
        "charset.custom": " .:#", "playback.fps": 1, "transition.on-resume": False,
    }

    def test_settings_map_to_exact_flags(self) -> None:
        self.assertEqual(harness.flags(self.QUALITY), [
            "--fit", "cover", "--anchor-x", "0.5", "--anchor-y", "0.28", "--matcher", "structural",
            "--edge", "0.5", "--contrast", "1.0", "--gamma", "1.0", "--foreground", "#f2dfb8",
            "--background", "#0a0a10", "--charset", " .:#"])

    def test_fit_override_is_used_for_the_contain_fallback(self) -> None:
        self.assertEqual(harness.flags(self.QUALITY, "contain")[:2], ["--fit", "contain"])

    def test_settings_the_harness_cannot_honour_are_refused(self) -> None:
        for key, value in (("conversion.edge-strength", 1.2), ("color.mode", "truecolor"),
                           ("color.foreground", "#f2dfb880"), ("charset.custom", " .@"),
                           ("charset.custom", ".:#"), ("grid.fit", "tile"), ("conversion.matcher", "neural"),
                           ("pointer.enabled", True), ("color.background", "#f2dfb8ff")):
            with self.subTest(key=key, value=value):
                with self.assertRaises(harness.HarnessError):
                    harness.flags(dict(self.QUALITY, **{key: value}))

    def test_receipt_commands_reproduce_the_committed_previews(self) -> None:
        for slug in SLUGS:
            recipe = ROOT / "wallpapers" / slug
            meta = json.loads((recipe / "recipe.json").read_text(encoding="utf-8"))
            receipt = json.loads((recipe / "engine-receipt.json").read_text(encoding="utf-8"))
            settings = {p["id"]: p["settings"] for p in meta["presets"]}
            for record in receipt["previews"]:
                with self.subTest(slug=slug, preview=record["path"]):
                    args = harness.flags(settings[record["preset"]], record["fit"])
                    self.assertEqual(record["command"], harness.command_text(
                        f"wallpapers/{slug}/assets/{slug}.png", record["layout"], args))
                    png = (recipe / record["path"]).read_bytes()
                    self.assertEqual(record["width"], record["columns"] * 8)
                    self.assertEqual(record["height"], record["rows"] * 16)
                    self.assertTrue(png.startswith(b"\x89PNG"))
            self.assertEqual(receipt["engine"]["harness_sha256"],
                             hashlib.sha256(harness.HARNESS_SOURCE.read_bytes()).hexdigest())
            self.assertEqual(receipt["validation"]["result"], "pass")


if __name__ == "__main__":
    unittest.main()
