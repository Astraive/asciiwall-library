"""AST-037: recipe metadata, preset and preview-parameter contracts in recipe.json."""
from __future__ import annotations

import copy
import json
from pathlib import Path
import shutil
import tempfile
import unittest

from _support import ROOT, load_script

check_recipe = load_script("check-recipe.py")
EVENT_HORIZON = ROOT / "wallpapers" / "event-horizon"


class RecipeMetadataTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        self.recipe = self.tmp / "event-horizon"
        shutil.copytree(EVENT_HORIZON, self.recipe)
        self.meta = json.loads((EVENT_HORIZON / "recipe.json").read_text(encoding="utf-8"))

    def errors(self, meta: dict) -> list[str]:
        (self.recipe / "recipe.json").write_text(json.dumps(meta), encoding="utf-8")
        found: list[str] = []
        check_recipe.check_recipe_metadata(self.recipe, check_recipe.recipe_files(self.recipe), found)
        return found

    def mutated(self, change) -> list[str]:
        meta = copy.deepcopy(self.meta)
        change(meta)
        return self.errors(meta)

    def preset(self, meta: dict, preset_id: str) -> dict:
        return next(p for p in meta["presets"] if p["id"] == preset_id)

    def test_committed_metadata_is_complete(self) -> None:
        self.assertEqual(self.errors(self.meta), [])
        self.assertEqual(check_recipe.check_recipe(EVENT_HORIZON), [])

    def test_required_preset_roles(self) -> None:
        for preset_id in ("default", "low-power", "reduced-motion"):
            with self.subTest(preset=preset_id):
                errors = self.mutated(lambda m: m.update(presets=[p for p in m["presets"] if p["id"] != preset_id]))
                self.assertTrue(errors)

    def test_generic_quality_labels_and_invented_fields_are_refused(self) -> None:
        self.assertTrue(any("not a generic quality label" in e for e in
                            self.mutated(lambda m: self.preset(m, "calm").update(role="ultra"))))
        self.assertTrue(self.mutated(lambda m: self.preset(m, "calm").update(on_load="startAnimation()")))
        self.assertTrue(self.mutated(lambda m: m.update(script="x")))

    def test_settings_are_concrete_portable_settings(self) -> None:
        errors = self.mutated(lambda m: self.preset(m, "calm")["settings"].update({"network.enabled": True}))
        self.assertTrue(any("R-PERMISSION" in e for e in errors))
        self.assertTrue(self.mutated(lambda m: self.preset(m, "calm").update(settings={})))
        self.assertTrue(self.mutated(lambda m: self.preset(m, "calm")["settings"].update({"grid.columns": [1, 2]})))

    def test_low_power_and_featured_restraint(self) -> None:
        self.assertTrue(self.mutated(lambda m: self.preset(m, "low-power")["settings"].update({"playback.fps": 30})))
        featured = self.mutated(lambda m: (m.update(featured_candidate=True),
                                           self.preset(m, "intense")["settings"].update({"playback.fps": 60})))
        self.assertTrue(any("restrained defaults" in e for e in featured))
        self.assertEqual(self.mutated(lambda m: m.update(featured_candidate=True)), [])

    def test_capabilities_fallback_and_evidence(self) -> None:
        self.assertTrue(self.mutated(lambda m: self.preset(m, "calm")["capabilities"].update(required=["pointer-position"])))
        self.assertTrue(self.mutated(lambda m: self.preset(m, "calm")["capabilities"].update(optional=["window-rectangles"])))
        self.assertTrue(self.mutated(lambda m: self.preset(m, "calm").update(fallback="missing.png")))
        self.assertTrue(self.mutated(lambda m: self.preset(m, "calm").update(validated_by="trust-me")))
        self.assertTrue(self.mutated(lambda m: self.preset(m, "reduced-motion").update(fallback="preview.png")))

    def test_preview_parameters_match_the_engine_receipt(self) -> None:
        self.assertTrue(self.mutated(lambda m: m["previews"][0].update(seed=1)))
        self.assertTrue(self.mutated(lambda m: m["previews"][0].update(step=601)))
        self.assertTrue(self.mutated(lambda m: m["previews"][0].update(network=True)))
        self.assertTrue(self.mutated(lambda m: m.update(previews=m["previews"][:1])))

    def test_resource_observations_are_measured_never_invented(self) -> None:
        unmeasured = {"status": "unmeasured", "reason": "No reference-machine run yet.", "fps": 60}
        invented = self.mutated(lambda m: m.update(resource_observations=unmeasured))
        self.assertTrue(any("never invented" in e for e in invented))
        self.assertTrue(self.mutated(lambda m: m.update(resource_observations={"status": "measured", "measurements": []})))
        measurement = {
            "machine": "reference-desktop-1", "os_build": "Windows 11 26300", "cpu": "example CPU", "gpu": "example GPU",
            "gpu_driver": "1.0", "engine_commit": "4ab448608423ba2f4a3e281c950f6f1c6847ba69", "preset": "low-power",
            "layout": "wide", "columns": 120, "rows": 34, "fps": 10, "cpu_percent": 2.5, "memory_mib": 80,
            "gpu_percent": 1.0, "idle_redraw": False, "measured_at": "2026-12-01T00:00:00Z",
            "procedure": "asciiwall benchmark run, 10 minutes idle desktop",
        }
        measured = {"status": "measured", "measurements": [measurement]}
        self.assertEqual(self.mutated(lambda m: m.update(resource_observations=measured)), [])
        bad = copy.deepcopy(measured)
        bad["measurements"][0]["preset"] = "turbo"
        self.assertTrue(self.mutated(lambda m: m.update(resource_observations=bad)))


if __name__ == "__main__":
    unittest.main()
