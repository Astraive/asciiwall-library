"""Maintainer receipt refresh: honest engine runs only, lossless PNG re-deflation."""
from __future__ import annotations

import unittest

from _support import ROOT, load_script

refresh = load_script("refresh-receipt.py")
EVENT_HORIZON = ROOT / "wallpapers" / "event-horizon"


class RefreshReceiptTests(unittest.TestCase):
    def test_redeflate_keeps_pixels_exactly(self) -> None:
        for name in ("preview.png", "preview-portrait.png", "fallback.png"):
            with self.subTest(png=name):
                raw = (EVENT_HORIZON / name).read_bytes()
                again = refresh.redeflate(raw)
                self.assertEqual(refresh.scanline_sha256(again), refresh.scanline_sha256(raw))
                self.assertEqual(refresh.redeflate(again), again, "re-deflation is idempotent")

    def test_committed_preview_matches_its_receipt_record(self) -> None:
        import json

        receipt = json.loads((EVENT_HORIZON / "engine-receipt.json").read_text(encoding="utf-8"))
        for record in receipt["previews"]:
            width, height, digest = refresh.scanline_sha256((EVENT_HORIZON / record["path"]).read_bytes())
            self.assertEqual((width, height, digest), (record["width"], record["height"], record["scanline_sha256"]))

    def test_refresh_refuses_a_checkout_off_the_pin(self) -> None:
        with self.assertRaises(refresh.RefreshError) as caught:
            refresh.refresh(EVENT_HORIZON, ROOT, update_previews=False)
        self.assertIn("E-PIN-MISMATCH", str(caught.exception))

    def test_preview_example_follows_the_scene(self) -> None:
        import json
        import tempfile
        from pathlib import Path

        with tempfile.TemporaryDirectory() as tmp:
            scene = Path(tmp) / "scene.json"
            # Draft-v1 graphs render through the whole-graph example.
            scene.write_text(json.dumps({"nodes": [{"id": "a", "kind": "matrix-rain"},
                                                   {"id": "b", "kind": "click-ripple"}]}), encoding="utf-8")
            self.assertEqual(refresh.preview_example(scene), refresh.GRAPH_PREVIEW)
            # Unknown generators have no example and fail closed.
            scene.write_text(json.dumps({"nodes": [{"id": "a", "kind": "lorenz-attractor"}]}), encoding="utf-8")
            with self.assertRaises(refresh.RefreshError):
                refresh.preview_example(scene)
        self.assertEqual(refresh.preview_example(EVENT_HORIZON / "scene.json"),
                         ("ascii-render", "event_horizon_preview"))

    def test_bake_parameters_come_from_recipe_metadata(self) -> None:
        records = refresh.preview_records(EVENT_HORIZON, {})
        self.assertEqual([r["path"] for r in records], ["preview.png", "preview-portrait.png", "fallback.png"])
        self.assertEqual(set(records[0]), {"path", "scene", "layout", "columns", "rows", "step", "simulation_hz"})
        identity = refresh.engine_identity(EVENT_HORIZON, {})
        self.assertEqual(identity["feature"], "scene-event-horizon-v2")
        self.assertEqual(identity["scene_version"], "1.2")
    def test_rendered_preview_digests_flow_into_the_rights_ledger(self) -> None:
        import hashlib
        import json
        import shutil
        import tempfile
        from pathlib import Path

        with tempfile.TemporaryDirectory() as tmp:
            recipe = Path(tmp) / "matrix-rain"
            shutil.copytree(ROOT / "wallpapers" / "matrix-rain", recipe)
            self.assertIsNone(refresh.rights_with_preview_digests(recipe, {}))
            same = (recipe / "preview.png").read_bytes()
            self.assertIsNone(refresh.rights_with_preview_digests(recipe, {"preview.png": same}))
            ledger = json.loads(refresh.rights_with_preview_digests(recipe, {"preview.png": b"new"}))
            digests = {a["path"]: a["sha256"] for a in ledger["assets"]}
            self.assertEqual(digests["preview.png"], hashlib.sha256(b"new").hexdigest())
            self.assertEqual(digests["scene.json"], hashlib.sha256((recipe / "scene.json").read_bytes()).hexdigest())


if __name__ == "__main__":
    unittest.main()
