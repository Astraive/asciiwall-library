"""Duplicate identities, byte clones and near-duplicate featured variants (LQA-003).

The fixture corpus is built from the committed recipes: identical archives, a same-version
altered archive, a palette-only variant and genuinely distinct recipes across two collections.
"""
from __future__ import annotations

import json
from pathlib import Path
import shutil
import struct
import subprocess
import tempfile
import unittest
import zlib

from _support import ROOT, load_script

dup = load_script("check-duplicates.py")


def png(width: int, height: int, pixels: bytes) -> bytes:
    def chunk(kind: bytes, body: bytes) -> bytes:
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))

    rows = b"".join(b"\x00" + pixels[y * width * 4:(y + 1) * width * 4] for y in range(height))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b""))


def recolor(data: bytes) -> bytes:
    """Same luminance layout, different hue: swap the red and green channels."""
    width, height, channels, pixels = dup.decode_png(data)
    out = bytearray(pixels)
    out[0::4], out[1::4] = pixels[1::4], pixels[0::4]
    return png(width, height, bytes(out))


class DuplicateTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp(prefix="duplicates-"))
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)
        for slug in ("matrix-rain", "event-horizon"):
            shutil.copytree(ROOT / "wallpapers" / slug, self.root / "wallpapers" / slug)
        (self.root / "collections").mkdir()
        (self.root / "reviews").mkdir()
        self.collection("reactive", [("org.asciiwall.library.matrix-rain", False)])
        self.collection("minimal", [("org.asciiwall.library.event-horizon", False)])
        self.select()

    def collection(self, name: str, members: list[tuple[str, bool]]) -> None:
        doc = {"id": name, "members": [{"id": i, "version": self.version(i), "featured": f} for i, f in members]}
        (self.root / "collections" / f"{name}.json").write_text(json.dumps(doc), encoding="utf-8")

    def version(self, package_id: str) -> str:
        for manifest in (self.root / "wallpapers").glob("*/manifest-source.json"):
            data = json.loads(manifest.read_text(encoding="utf-8"))
            if data["id"] == package_id:
                return data["version"]
        return "1.0.0"

    def select(self, exceptions: list[dict] | None = None) -> None:
        collections = {}
        for path in (self.root / "collections").glob("*.json"):
            doc = json.loads(path.read_text(encoding="utf-8"))
            featured = [{"id": m["id"], "version": m["version"], "rationale": "distinct"} for m in doc["members"] if m["featured"]]
            excluded = [{"id": m["id"], "version": m["version"], "reason": "pending"} for m in doc["members"] if not m["featured"]]
            collections[doc["id"]] = {"diversity_rationale": "fixture", "featured": featured, "excluded": excluded}
        (self.root / "reviews" / "collection-selection.json").write_text(json.dumps(
            {"selection_version": 1, "collections": collections, "variant_exceptions": exceptions or []}), encoding="utf-8")

    def variant(self, slug: str, package_id: str, palette: bool) -> Path:
        target = self.root / "wallpapers" / slug
        shutil.copytree(self.root / "wallpapers" / "matrix-rain", target)
        manifest = target / "manifest-source.json"
        data = json.loads(manifest.read_text(encoding="utf-8"))
        data["id"] = package_id
        manifest.write_text(json.dumps(data, indent=2), encoding="utf-8")
        if palette:
            for scene in [target / "scene.json", *(target / "presets").glob("*.json")]:
                scene.write_text(scene.read_text(encoding="utf-8").replace("#3ddc84ff", "#ffb547ff")
                                 .replace("#5cf29aff", "#ffc870ff"), encoding="utf-8")
            for name in ("preview.png", "preview-portrait.png", "fallback.png"):
                (target / name).write_bytes(recolor((target / name).read_bytes()))
        return target

    def findings(self, **kwargs) -> tuple[list[str], list[str]]:
        return dup.duplicate_findings(self.root, **kwargs)

    def test_committed_repository_is_clean(self) -> None:
        errors, _ = dup.duplicate_findings(ROOT)
        self.assertEqual(errors, [])

    def test_distinct_recipes_across_collections_pass_without_flags(self) -> None:
        self.assertEqual(self.findings(), ([], []))

    def test_identity_claimed_twice_blocks(self) -> None:
        self.variant("matrix-rain-copy", "org.asciiwall.library.matrix-rain", palette=True)
        errors, _ = self.findings()
        self.assertIn("D-IDENTITY", {e.code for e in errors})

    def test_byte_clone_under_a_new_identity_blocks(self) -> None:
        self.variant("matrix-rain-copy", "org.asciiwall.library.matrix-rain-copy", palette=False)
        errors, flags = self.findings()
        self.assertIn("D-CLONE", {e.code for e in errors})
        self.assertIn("D-NEAR-PREVIEW", {f.code for f in flags})

    def test_palette_only_variant_is_flagged_not_blocked(self) -> None:
        self.variant("matrix-rain-amber", "org.asciiwall.library.matrix-rain-amber", palette=True)
        errors, flags = self.findings()
        self.assertEqual(errors, [])
        self.assertIn("D-NEAR-PALETTE", {f.code for f in flags})
        self.assertIn("D-NEAR-PREVIEW", {f.code for f in flags})

    def test_featured_near_duplicates_need_a_reviewed_exception(self) -> None:
        self.variant("matrix-rain-amber", "org.asciiwall.library.matrix-rain-amber", palette=True)
        self.collection("reactive", [("org.asciiwall.library.matrix-rain", True), ("org.asciiwall.library.matrix-rain-amber", True)])
        self.select()
        errors, _ = self.findings()
        self.assertTrue(any("flagged near-duplicates" in e for e in errors), errors)
        members = [{"id": "org.asciiwall.library.matrix-rain", "version": "1.0.0"},
                   {"id": "org.asciiwall.library.matrix-rain-amber", "version": "1.0.0"}]
        self.select([{"members": members, "rationale": "Amber and green are intentional, distinct moods.", "reviewer": None}])
        self.assertTrue(any("flagged near-duplicates" in e for e in self.findings()[0]))
        self.select([{"members": members, "rationale": "Amber and green are intentional, distinct moods.", "reviewer": "@curator"}])
        self.assertEqual(self.findings()[0], [])

    def test_selection_lists_exact_versions(self) -> None:
        path = self.root / "reviews" / "collection-selection.json"
        doc = json.loads(path.read_text(encoding="utf-8"))
        doc["collections"]["reactive"]["excluded"][0]["version"] = "0.9.0"
        path.write_text(json.dumps(doc), encoding="utf-8")
        self.assertIn("D-SELECTION", {e.code for e in self.findings()[0]})
        path.unlink()
        self.assertIn("D-SELECTION", {e.code for e in self.findings()[0]})

    def test_weakly_differentiated_presets_block(self) -> None:
        recipe = self.root / "wallpapers" / "matrix-rain" / "recipe.json"
        meta = json.loads(recipe.read_text(encoding="utf-8"))
        calm = next(p for p in meta["presets"] if p["id"] == "calm")
        calm["scene"], calm["settings"] = "scene.json", meta["presets"][0]["settings"]
        recipe.write_text(json.dumps(meta), encoding="utf-8")
        self.assertIn("D-PRESET", {e.code for e in self.findings()[0]})

    def test_release_and_catalog_conflicts(self) -> None:
        release = self.root / "dist"
        (release / "receipts").mkdir(parents=True)

        def receipt(name: str, package_id: str, version: str, digest: str) -> None:
            (release / "receipts" / name).write_text(json.dumps(
                {"package": {"id": package_id, "version": version}, "artifact": {"sha256": digest}}), encoding="utf-8")

        receipt("a-1.0.0.json", "org.example.a", "1.0.0", "a" * 64)
        receipt("b-1.0.0.json", "org.example.b", "1.0.0", "b" * 64)
        self.assertEqual(dup.artifact_findings(release, None), [])
        receipt("b-1.0.0.json", "org.example.b", "1.0.0", "a" * 64)  # identical bytes, new identity
        self.assertEqual({e.code for e in dup.artifact_findings(release, None)}, {"D-CLONE"})
        receipt("b-1.0.0.json", "org.example.b", "1.0.0", "b" * 64)
        catalog = self.root / "catalog.json"
        catalog.write_text(json.dumps({"entries": [
            {"id": "org.example.a", "version": "1.0.0", "package": {"sha256": "c" * 64}}]}), encoding="utf-8")
        self.assertEqual({e.code for e in dup.artifact_findings(release, catalog)}, {"D-CONFLICT"})
        catalog.write_text(json.dumps({"entries": [
            {"id": "org.example.a", "version": "1.0.0", "package": {"sha256": "a" * 64}},
            {"id": "org.example.a", "version": "1.0.0", "package": {"sha256": "a" * 64}}]}), encoding="utf-8")
        self.assertEqual({e.code for e in dup.artifact_findings(release, catalog)}, {"D-IDENTITY"})

    def test_existing_version_is_never_overwritten(self) -> None:
        def git(*args: str) -> None:
            # Never inherit a hook's GIT_DIR / GIT_INDEX_FILE: they would point at the real repository.
            subprocess.run(["git", *args], cwd=self.root, check=True, capture_output=True, env=dup._git_env())

        git("init", "-q")
        git("-c", "user.email=t@example.invalid", "-c", "user.name=t", "add", "wallpapers")
        git("-c", "user.email=t@example.invalid", "-c", "user.name=t", "commit", "-q", "--no-verify", "-m", "base")
        self.assertEqual(dup.base_conflicts(dup.recipe_index(self.root), "HEAD", self.root), [])
        receipt = self.root / "wallpapers" / "matrix-rain" / "engine-receipt.json"
        receipt.write_text(receipt.read_text(encoding="utf-8").replace("Draft recipe", "Edited recipe"), encoding="utf-8")
        conflicts = dup.base_conflicts(dup.recipe_index(self.root), "HEAD", self.root)
        self.assertEqual([c.code for c in conflicts], ["D-CONFLICT"])


if __name__ == "__main__":
    unittest.main()
