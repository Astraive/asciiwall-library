"""Preview, aggregate resource and measured budgets (LQA-002)."""
from __future__ import annotations

import json
from pathlib import Path
import shutil
import tempfile
import unittest

from _support import ROOT, load_script

budgets_mod = load_script("check-budgets.py")
dup = load_script("check-duplicates.py")


def codes(errors: list[str]) -> set[str]:
    return {error.split(" ", 1)[0] for error in errors}


class BudgetTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="budgets-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.recipe = self.tmp / "matrix-rain"
        shutil.copytree(ROOT / "wallpapers" / "matrix-rain", self.recipe)
        self.budgets, errors = budgets_mod.load_budgets()
        self.assertEqual(errors, [])

    def edit(self, name: str, change) -> None:
        path = self.recipe / name
        data = json.loads(path.read_text(encoding="utf-8"))
        change(data)
        path.write_text(json.dumps(data, indent=2), encoding="utf-8")

    def findings(self) -> list[str]:
        return budgets_mod.recipe_findings(self.recipe, self.budgets)

    def test_committed_recipes_are_within_budget(self) -> None:
        count, errors = budgets_mod.budget_findings()
        self.assertEqual(errors, [])
        self.assertGreaterEqual(count, 2)

    def test_budgets_sit_beneath_upstream_ceilings(self) -> None:
        path = self.tmp / "budgets.json"
        doc = json.loads((ROOT / "schemas" / "recipe-budgets.json").read_text(encoding="utf-8"))
        doc["static"]["static_preview_bytes"] = doc["upstream_ceilings"]["static_preview_bytes"]
        path.write_text(json.dumps(doc), encoding="utf-8")
        self.assertIn("B-POLICY", codes(budgets_mod.load_budgets(path)[1]))
        self.assertEqual(doc["upstream_ceilings"]["json_nesting"], 32)
        self.assertEqual(doc["upstream_ceilings"]["decoded_image_pixels"], 64_000_000)

    def test_wrong_preview_dimensions_are_rejected(self) -> None:
        self.edit("recipe.json", lambda meta: meta["previews"][0].update(columns=199))
        self.assertTrue(any("is not the declared" in e for e in self.findings()))

    def test_undecodable_and_oversized_previews_are_rejected(self) -> None:
        (self.recipe / "preview.png").write_bytes(b"\x89PNG\r\n\x1a\nbroken")
        self.assertTrue(any("does not decode" in e for e in self.findings()))
        (self.recipe / "preview.png").write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * (2 * 1024 * 1024 + 1))
        self.assertTrue(any("bytes exceed" in e and "preview.png" in e for e in self.findings()))

    def test_over_budget_composite_graph_is_rejected(self) -> None:
        def explode(scene: dict) -> None:
            for index in range(5):
                scene["nodes"].append({"id": f"stars-{index}", "kind": "starfield",
                                       "params": {"count": 5000, "speed": 1, "depth": 2, "color": "#ffffffff"}})
        self.edit("presets/intense.json", explode)
        found = [e for e in self.findings() if e.startswith("B-GRAPH")]
        self.assertTrue(any("generators exceed" in e for e in found), found)
        self.assertTrue(any("starfield particles exceed" in e for e in found), found)

    def test_preset_cell_budget_and_low_power_rules(self) -> None:
        self.edit("recipe.json", lambda meta: meta["presets"][3]["settings"].update({"grid.columns": 480}))
        errors = self.findings()
        self.assertTrue(any("cell updates/s" in e for e in errors), errors)
        self.assertTrue(any("low-power preset costs more" in e for e in errors), errors)

    def test_deep_json_nesting_is_rejected(self) -> None:
        deep: object = 0
        for _ in range(20):
            deep = [deep]
        self.edit("assets.lock.json", lambda lock: lock.update(fetched=[]))
        (self.recipe / "assets.lock.json").write_text(json.dumps({"lock_version": 1, "fetched": deep}), encoding="utf-8")
        self.assertTrue(any("JSON nesting" in e for e in self.findings()))

    def test_measurements_must_fit_and_cover_every_preset(self) -> None:
        receipt = json.loads((self.recipe / "engine-receipt.json").read_text(encoding="utf-8"))
        meta = json.loads((self.recipe / "recipe.json").read_text(encoding="utf-8"))

        def record(preset: dict, **overrides: object) -> dict:
            columns = preset["settings"]["grid.columns"]
            base = {
                "machine": "astraive-ref-win-01", "os_build": "10.0.26300", "cpu": "cpu", "gpu": "gpu",
                "gpu_driver": "driver", "engine_commit": receipt["engine"]["commit"], "preset": preset["id"],
                "layout": f"{columns}x{budgets_mod.preset_rows(columns, self.budgets)}", "columns": columns,
                "rows": budgets_mod.preset_rows(columns, self.budgets), "fps": preset["settings"]["playback.fps"],
                "cpu_percent": 0.2, "memory_mib": 70.0, "gpu_percent": None,
                "idle_redraw": "frame unchanged across 600 steps", "measured_at": "2026-12-15", "procedure": "test",
            }
            base.update(overrides)
            return base

        records = [record(p) for p in meta["presets"]]
        self.edit("recipe.json", lambda m: m.update(resource_observations={"status": "measured", "measurements": records}))
        self.assertEqual([e for e in self.findings() if e.startswith("B-MEASURED")], [])
        records[0]["cpu_percent"] = 50.0
        records[1]["machine"] = "unnamed laptop"
        records[2]["engine_commit"] = "0" * 40
        records[4]["idle_redraw"] = "frame changed"
        self.edit("recipe.json", lambda m: m.update(resource_observations={"status": "measured", "measurements": records[:-1] + [records[4]]}))
        found = "\n".join(e for e in self.findings() if e.startswith("B-MEASURED"))
        for needle in ("exceeds the quality budget", "reference machine", "measure again", "unchanged frame"):
            self.assertIn(needle, found)
        self.edit("recipe.json", lambda m: m.update(resource_observations={"status": "measured", "measurements": records[:2]}))
        self.assertIn("has no measurement", "\n".join(self.findings()))

    def test_archive_budget(self) -> None:
        import zipfile

        release = self.tmp / "dist"
        (release / "packages").mkdir(parents=True)
        with zipfile.ZipFile(release / "packages" / "big-1.0.0.asciiwall", "w") as archive:
            for index in range(70):
                archive.writestr(f"f{index}.txt", "x")
        self.assertIn("B-ARCHIVE", codes(budgets_mod.archive_findings(release, self.budgets)))


if __name__ == "__main__":
    unittest.main()
