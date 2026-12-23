"""LQA-004: source-kind and package/catalog conformance (``scripts/conformance-run.py``).

The pure tests cover the corpus mutations, the image fixtures and the evidence honesty rules. The
real-engine tests run when ``LIBRARY_ENGINE_BIN`` names the reviewed executable: they build one
curated recipe, replay the whole malformed corpus through ``package validate`` and an offline
``package import`` into fresh data roots, and probe the blocked source kinds.
"""
from __future__ import annotations

import copy
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import tempfile
import unittest
import zipfile

import _media
from _support import ROOT, load_script

conformance = load_script("conformance-run.py")
build_library = load_script("build-library.py")
check_attribution = load_script("check-attribution.py")
EVIDENCE = ROOT / "reviews" / "gates" / "L3" / "conformance-windows.json"


def small_package() -> bytes:
    """A structurally valid package-shaped archive (not engine-built) for the pure mutation tests."""
    license_text = b"license"
    scene = b'{"scene_version": "1.0"}\n'
    manifest = {"id": "org.asciiwall.library.sample", "version": "1.0.0", "license": "CC0-1.0",
                "engine": {"min_version": "0.1.0", "features_required": ["scene-v1"]},
                "source": {"kind": "scene", "path": "scene.json"},
                "assets": [{"path": "scene.json", "media_type": "application/json",
                            "sha256": hashlib.sha256(scene).hexdigest(), "size": len(scene), "license": "CC0-1.0"}]}
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("manifest.json", json.dumps(manifest))
        archive.writestr("scene.json", scene)
        archive.writestr("licenses/cc0-1.0.txt", license_text)
    return buffer.getvalue()


def names(data: bytes) -> list[str]:
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        return [info.filename for info in archive.infolist()]


def manifest_of(data: bytes) -> dict:
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        return json.loads(archive.read("manifest.json"))


class CorpusTests(unittest.TestCase):
    def setUp(self) -> None:
        self.base = small_package()
        self.corpus = json.loads(conformance.CORPUS.read_text(encoding="utf-8"))

    def test_every_case_mutates_the_base(self) -> None:
        seen = set()
        for case in self.corpus["cases"]:
            with self.subTest(case=case["case"]):
                self.assertNotIn(case["case"], seen)
                seen.add(case["case"])
                self.assertNotEqual(conformance.mutate(self.base, case["mutation"]), self.base)
                self.assertTrue(case["validate"] and case["import"])

    def test_windows_portable_path_cases_are_present(self) -> None:
        entries = {case["mutation"].get("entry") for case in self.corpus["cases"]}
        for required in ("../evil.txt", "/abs.txt", "C:/x.txt", "licenses\\x.txt", "con.txt", "aux.png",
                         "notes.txt.", "notes.txt:stream", "Notes.txt"):
            self.assertIn(required, entries)
        self.assertIn("case-collision", {case["mutation"]["op"] for case in self.corpus["cases"]})

    def test_declared_entry_is_listed_with_its_digest(self) -> None:
        data = conformance.mutate(self.base, {"op": "add-declared", "entry": "con.txt"})
        self.assertIn("con.txt", names(data))
        declared = {a["path"]: a for a in manifest_of(data)["assets"]}
        self.assertEqual(declared["con.txt"]["sha256"], hashlib.sha256(b"x").hexdigest())

    def test_case_collision_declares_both_spellings(self) -> None:
        data = conformance.mutate(self.base, {"op": "case-collision", "entry": "a.txt"})
        self.assertTrue({"a.txt", "A.TXT"} <= set(names(data)))

    def test_flip_byte_changes_exactly_one_entry(self) -> None:
        data = conformance.mutate(self.base, {"op": "flip-byte", "entry": "licenses/cc0-1.0.txt"})
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            self.assertEqual(archive.read("licenses/cc0-1.0.txt"), b"micense")
            self.assertEqual(archive.read("scene.json"), b'{"scene_version": "1.0"}\n')

    def test_manifest_mutations(self) -> None:
        appended = manifest_of(conformance.mutate(self.base, {"op": "manifest", "field": "engine.features_required",
                                                              "append": "teleport-v9"}))
        self.assertEqual(appended["engine"]["features_required"], ["scene-v1", "teleport-v9"])
        future = manifest_of(conformance.mutate(self.base, {"op": "manifest", "field": "format_version", "value": "9.0"}))
        self.assertEqual(future["format_version"], "9.0")

    def test_video_source_is_a_negative_fixture(self) -> None:
        data = conformance.mutate(self.base, {"op": "video-source", "kind": "rendered-video"})
        manifest = manifest_of(data)
        self.assertEqual(manifest["source"], {"kind": "rendered-video", "path": "clip.webm"})
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            self.assertEqual(len(archive.read("clip.webm")), 64)

    def test_structural_cases(self) -> None:
        self.assertEqual(len(conformance.mutate(self.base, {"op": "truncate"})), len(self.base) // 2)
        self.assertNotIn("manifest.json", names(conformance.mutate(self.base, {"op": "drop-entry", "entry": "manifest.json"})))
        self.assertEqual(names(conformance.mutate(self.base, {"op": "duplicate-entry", "entry": "scene.json"})).count("scene.json"), 2)
        with zipfile.ZipFile(io.BytesIO(conformance.mutate(self.base, {"op": "deflate"}))) as archive:
            self.assertTrue(all(info.compress_type == zipfile.ZIP_DEFLATED for info in archive.infolist()))
        with self.assertRaises(conformance.ConformanceError):
            conformance.mutate(self.base, {"op": "rename"})


class ImageFixtureTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def test_fixtures_pass_the_rights_ledger_and_plan(self) -> None:
        for scene in (False, True):
            with self.subTest(scene=scene):
                recipe = conformance.write_image_fixture(self.tmp, f"still-{int(scene)}", scene=scene)
                self.assertEqual(check_attribution.ledger_findings(recipe), [])
                plan = build_library.build_plan(recipe)
                kinds = json.loads((recipe / "manifest-source.json").read_text(encoding="utf-8"))["source"]["kind"]
                self.assertEqual(kinds, "scene" if scene else "image")
                self.assertIn("assets/still.png", {entry["path"] for entry in plan["files"]})

    def test_fixture_pixels_are_the_committed_engine_render(self) -> None:
        recipe = conformance.write_image_fixture(self.tmp, "still", scene=False)
        origin = ROOT / "wallpapers" / conformance.STILL_RECIPE / "fallback.png"
        self.assertEqual((recipe / "assets" / "still.png").read_bytes(), origin.read_bytes())

    def test_clip_fixture_is_an_ascii_clip_package_source(self) -> None:
        clip = _media.encode_ascii_clip(2, 1, [" ", "#"], [[0, 1]])
        recipe = conformance.write_image_fixture(self.tmp, "clip", scene=False, clip=clip)
        manifest = json.loads((recipe / "manifest-source.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["source"], {"kind": "ascii-clip", "path": "assets/clip.ascii-clip"})
        self.assertEqual(manifest["engine"]["features_required"], ["ascii-clip-v1"])
        self.assertEqual((recipe / "assets" / "clip.ascii-clip").read_bytes(), clip)
        self.assertFalse((recipe / "assets" / "still.png").exists())
        self.assertEqual(check_attribution.ledger_findings(recipe), [])
        plan = build_library.build_plan(recipe)
        self.assertIn("assets/clip.ascii-clip", {entry["path"] for entry in plan["files"]})

    def test_fixture_is_deterministic(self) -> None:
        first = conformance.write_image_fixture(self.tmp / "a", "still", scene=True)
        second = conformance.write_image_fixture(self.tmp / "b", "still", scene=True)
        digest = lambda root: {p.relative_to(root).as_posix(): p.read_bytes() for p in root.rglob("*") if p.is_file()}
        self.assertEqual(digest(first), digest(second))


def record() -> dict:
    kinds = {kind: {"status": "blocked", "reason": "no worker", "engine_probe": {"code": "x"}}
             for kind in ("video", "rendered-video")}
    kinds["scene"] = {"status": "pass", "packages": [{"id": "a"}]}
    kinds["image"] = {"status": "pass", "packages": [{"id": "b"}]}
    kinds["ascii-clip"] = {"status": "pass", "packages": [{"id": "c"}], "inspection": [{"codec": "raw"}],
                           "bake": {"deterministic": True, "doctor_status": "conformant", "writer_validation": True,
                                    "font": {"source": "builtin"}, "clip_sha256": "d" * 64}}
    return {"evidence_version": 1, "ticket": "LQA-004", "evidence": True, "result": "partial", "result_reason": "blocked",
            "library": {"revision": "a" * 40, "clean": True}, "engine": {"commit": "b" * 40, "executable_sha256": "c" * 64},
            "host": {}, "platforms": {"windows": "exercised", "macos": "deferred", "linux": "deferred"},
            "source_kinds": kinds, "determinism": {}, "clean_import": {},
            "malformed_corpus": {"cases": [{"case": "x", "result": "pass"}]}, "signed_catalog": {}, "fixtures": {}}


class EvidenceRuleTests(unittest.TestCase):
    def test_partial_record_is_consistent(self) -> None:
        self.assertEqual(conformance.check_record(record()), [])

    def test_blocked_kinds_cannot_be_a_pass(self) -> None:
        doc = record()
        doc["result"] = "pass"
        self.assertTrue(conformance.check_record(doc))

    def test_blocked_kind_needs_reason_and_probe(self) -> None:
        doc = record()
        del doc["source_kinds"]["video"]["reason"]
        self.assertTrue(conformance.check_record(doc))

    def test_disagreeing_case_is_not_partial(self) -> None:
        doc = record()
        doc["malformed_corpus"]["cases"][0]["result"] = "fail"
        self.assertTrue(conformance.check_record(doc))

    def test_dirty_or_deferred_platform_pass_rejected(self) -> None:
        doc = record()
        doc["library"]["clean"] = False
        self.assertTrue(conformance.check_record(doc))
        doc = record()
        doc["platforms"]["linux"] = "pass"
        self.assertTrue(conformance.check_record(doc))

    def test_an_ascii_clip_pass_needs_its_bake_evidence(self) -> None:
        for edit in (lambda b: b.update(deterministic=False), lambda b: b.update(doctor_status="implemented"),
                     lambda b: b.update(writer_validation=False), lambda b: b.update(font={"source": "local-file"}),
                     lambda b: b.update(clip_sha256="x")):
            doc = record()
            edit(doc["source_kinds"]["ascii-clip"]["bake"])
            self.assertTrue(conformance.check_record(doc))
        doc = record()
        doc["source_kinds"]["ascii-clip"]["inspection"] = []
        self.assertTrue(conformance.check_record(doc))

    def test_missing_kind_rejected(self) -> None:
        doc = copy.deepcopy(record())
        del doc["source_kinds"]["ascii-clip"]
        self.assertTrue(conformance.check_record(doc))

    @unittest.skipUnless(EVIDENCE.is_file(), "no committed LQA-004 evidence")
    def test_committed_evidence_is_consistent_with_the_lock(self) -> None:
        doc = json.loads(EVIDENCE.read_text(encoding="utf-8"))
        self.assertEqual(conformance.check_record(doc), [])
        lock = json.loads((ROOT / "schemas" / "engine-schema-lock.json").read_text(encoding="utf-8"))
        self.assertEqual(doc["engine"]["commit"], lock["engine"]["commit"])
        self.assertEqual(doc["malformed_corpus"]["corpus_sha256"],
                         hashlib.sha256(conformance.CORPUS.read_bytes()).hexdigest())


@unittest.skipUnless(os.environ.get("LIBRARY_ENGINE_BIN"), "set LIBRARY_ENGINE_BIN to the reviewed engine executable")
class RealEngineConformanceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = Path(tempfile.mkdtemp())
        cls.engine = build_library.open_engine(Path(os.environ["LIBRARY_ENGINE_BIN"]), build_library.LOCK_PATH)
        cls.release = cls.tmp / "release"
        build_library.build_release([ROOT / "wallpapers" / conformance.STILL_RECIPE], cls.release, cls.engine)

    @classmethod
    def tearDownClass(cls) -> None:
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_malformed_corpus_matches_the_pinned_engine(self) -> None:
        base = next((self.release / "packages").glob("*.asciiwall"))
        results = conformance.run_corpus(self.engine, base, self.tmp / "corpus")
        failed = [(r["case"], r["observed"]) for r in results if r["result"] != "pass"]
        self.assertEqual(failed, [])
        refused = [r for r in results if not r["observed"]["import"].startswith("ok")]
        self.assertTrue(refused and all(r["observed"]["installed"] == 0 for r in refused))

    def test_blocked_kinds_stay_blocked(self) -> None:
        probes = conformance.blocked_kind_probes(self.engine, self.tmp / "probes")
        self.assertEqual(set(probes), {"video", "rendered-video"})
        for kind, probe in probes.items():
            with self.subTest(kind=kind):
                self.assertEqual(probe["status"], "blocked")
                self.assertIn("E-SOURCE-BLOCKED", {item["code"] for item in probe["library"]})
                self.assertFalse(probe["engine_probe"]["produced_output"])

    def test_image_fixture_imports_offline_into_a_clean_root(self) -> None:
        recipe = conformance.write_image_fixture(self.tmp / "fixtures", "conformance-still", scene=False)
        out = self.tmp / "fixture-release"
        build_library.build_release([recipe], out, self.engine, allow_fixture=True)
        receipts = conformance.read_receipts(out)
        root = self.tmp / "fixture-root"
        answer = conformance.engine_json(self.engine, "package", "import", str(out / receipts[0]["artifact"]["path"]),
                                         data_root=root, offline=True)
        self.assertEqual(answer["status"], "ok", answer)
        rows = conformance.installed_matches(self.engine, root, out, receipts)
        self.assertEqual([(r["source_kind"], r["result"]) for r in rows], [("image", "pass")])

    def test_ascii_clip_is_baked_deterministically_packed_and_imported_offline(self) -> None:
        clip, evidence = conformance.bake_clip(self.engine, self.tmp / "clip-work")
        self.assertTrue(evidence["deterministic"])
        self.assertEqual((evidence["font"]["source"], evidence["font"]["face"], evidence["font"]["license"]),
                         ("builtin", "builtin-mono", "MIT"))
        self.assertEqual(evidence["doctor_status"], "conformant")
        self.assertTrue(evidence["writer_validation"])
        self.assertEqual(evidence["clip_sha256"], hashlib.sha256(clip).hexdigest())
        recipe = conformance.write_image_fixture(self.tmp / "fixtures", "conformance-clip", scene=False, clip=clip)
        out = self.tmp / "clip-release"
        build_library.build_release([recipe], out, self.engine, allow_fixture=True)
        receipts = conformance.read_receipts(out)
        [report] = receipts[0]["validation"]["media"]["clips"]
        self.assertEqual((report["codec"], report["columns"], report["frames"]),
                         ("raw", conformance.CLIP_COLUMNS, 5))
        root = self.tmp / "clip-root"
        answer = conformance.engine_json(self.engine, "package", "import", str(out / receipts[0]["artifact"]["path"]),
                                         data_root=root, offline=True)
        self.assertEqual(answer["status"], "ok", answer)
        rows = conformance.installed_matches(self.engine, root, out, receipts)
        self.assertEqual([(r["source_kind"], r["result"]) for r in rows], [("ascii-clip", "pass")])


if __name__ == "__main__":
    unittest.main()
