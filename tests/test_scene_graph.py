"""Draft-v1 scene graph checks (AST-001): registry parameters, topology, capabilities and motion."""
from __future__ import annotations

import json
from pathlib import Path
import shutil
import tempfile
import unittest

from _support import ROOT, load_script

check_recipe = load_script("check-recipe.py")
MATRIX_RAIN = ROOT / "wallpapers" / "matrix-rain"


def rain(node_id: str = "rain", **params: object) -> dict[str, object]:
    values = {"density": 0.5, "speed": 4.0, "trail_cells": 18, "color": "#3ddc84ff"}
    values.update(params)
    return {"id": node_id, "kind": "matrix-rain", "params": values}


def ripple(node_id: str = "ripple") -> dict[str, object]:
    return {"id": node_id, "kind": "click-ripple", "params": {"radius_cells": 10, "duration_ms": 900, "strength": 1}}


def scene(nodes: list[dict[str, object]], edges: list[dict[str, object]], output: str) -> dict[str, object]:
    return {"scene_version": "1.0", "seed": 7, "nodes": nodes, "edges": edges, "output": output, "controls": []}


def edge(source: str, target: str, slot: int = 0) -> dict[str, object]:
    return {"from": source, "to": target, "slot": slot}


class SceneGraphTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="scene-graph-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def check(self, document: dict[str, object]) -> tuple[list[str], set[str]]:
        path = self.tmp / "scene.json"
        path.write_text(json.dumps(document), encoding="utf-8")
        errors: list[str] = []
        consumed = check_recipe.check_scene(path, {"scene-v1"}, errors)
        return errors, consumed

    def test_matrix_rain_recipe_is_accepted(self) -> None:
        self.assertEqual(check_recipe.check_recipe(MATRIX_RAIN), [])

    def test_valid_chain_reports_the_feeds_its_reaction_consumes(self) -> None:
        errors, consumed = self.check(scene([rain(), ripple()], [edge("rain", "ripple")], "ripple"))
        self.assertEqual(errors, [])
        self.assertEqual(consumed, {"pointer-buttons", "pointer-position"})

    def test_parameters_are_exact_and_bounded(self) -> None:
        for bad, needle in (
            (rain(density=1.5), "density must be a number in 0.0..1.0"),
            (rain(trail_cells=0), "trail_cells must be an integer in 1..200"),
            (rain(trail_cells=2.5), "trail_cells must be an integer"),
            (rain(color="#3DDC84FF"), "lowercase #rrggbbaa"),
            (rain(speed=True), "speed must be a number"),
            ({"id": "rain", "kind": "matrix-rain", "params": {"density": 0.5}}, "must carry exactly params"),
            ({**rain(), "extra": 1}, "must carry exactly params"),
        ):
            with self.subTest(needle=needle):
                errors, _ = self.check(scene([bad], [], "rain"))
                self.assertTrue(any(needle in error for error in errors), errors)

    def test_topology_is_a_well_formed_dag_feeding_output(self) -> None:
        cases = (
            (scene([rain(), ripple()], [], "ripple"), "needs input slots [0]"),
            (scene([rain(), ripple()], [edge("rain", "ripple", 1)], "ripple"), "needs input slots [0]"),
            (scene([rain(), ripple()], [edge("rain", "ripple"), edge("rain", "ripple")], "ripple"), "twice"),
            (scene([rain(), ripple()], [edge("ghost", "ripple")], "ripple"), "unknown node"),
            (scene([rain(), rain("other"), ripple()], [edge("rain", "ripple")], "ripple"), "does not contribute"),
            (scene([rain(), ripple("a"), ripple("b")], [edge("b", "a"), edge("a", "b")], "a"), "cycle"),
            (scene([rain(), ripple()], [edge("ripple", "rain"), edge("rain", "ripple")], "ripple"), "needs input slots []"),
            (scene([rain("Rain")], [], "Rain"), "must match"),
        )
        for document, needle in cases:
            with self.subTest(needle=needle):
                errors, _ = self.check(document)
                self.assertTrue(any(needle in error for error in errors), errors)

    def test_composite_needs_both_slots(self) -> None:
        composite = {"id": "mix", "kind": "composite", "params": {"mode": "over", "opacity": 1.0}}
        errors, _ = self.check(scene([rain("a"), rain("b"), composite], [edge("a", "mix", 0), edge("b", "mix", 1)], "mix"))
        self.assertEqual(errors, [])
        errors, _ = self.check(scene([rain("a"), composite], [edge("a", "mix", 0)], "mix"))
        self.assertTrue(any("needs input slots [0, 1]" in error for error in errors), errors)

    def test_reduced_motion_rejects_moving_generators_and_reactions(self) -> None:
        path = self.tmp / "reduced-motion.json"
        path.write_text(json.dumps(scene([rain(speed=0.0)], [], "rain")), encoding="utf-8")
        self.assertEqual(check_recipe.motion_errors(path), [])
        path.write_text(json.dumps(scene([rain(speed=1.0)], [], "rain")), encoding="utf-8")
        self.assertTrue(any("rain.speed must be 0" in e for e in check_recipe.motion_errors(path)))
        path.write_text(json.dumps(scene([rain(speed=0.0), ripple()], [edge("rain", "ripple")], "ripple")), encoding="utf-8")
        self.assertTrue(any("reaction node 'ripple'" in e for e in check_recipe.motion_errors(path)))

    def test_capabilities_match_what_reactions_consume(self) -> None:
        recipe = self.tmp / "matrix-rain"
        shutil.copytree(MATRIX_RAIN, recipe)
        manifest = recipe / "manifest-source.json"
        data = json.loads(manifest.read_text(encoding="utf-8"))
        data["capabilities"]["optional"] = ["pointer-position", "pointer-buttons", "window-rectangles"]
        manifest.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
        errors = check_recipe.check_recipe(recipe)
        self.assertTrue(any("declares window-rectangles but no scene consumes it" in e for e in errors), errors)


if __name__ == "__main__":
    unittest.main()
