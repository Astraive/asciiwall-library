"""LLEG-002: per-asset rights ledgers, inventory coverage, privacy and preserved attribution."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import shutil
import tempfile
import unittest

from _support import ROOT, load_script

attribution = load_script("check-attribution.py")
EVENT_HORIZON = ROOT / "wallpapers" / "event-horizon"
CC_BY_TEXT = (
    "Creative Commons Attribution 4.0 International Public License (test fixture excerpt). "
    "You are free to share and adapt the material for any purpose, provided you give appropriate credit, "
    "provide a link to the license and indicate if changes were made.\n"
)


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def tiny_png() -> bytes:
    import struct
    import zlib

    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    rows = b"".join(b"\x00" + bytes((x * 9 + y * 5) % 256 for x in range(12)) for y in range(4))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 4, 4, 8, 0, 0, 0, 0)[:13])
            + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b""))


class LedgerCase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)

    def codes(self, recipe: Path) -> list[tuple[str, str]]:
        return [finding.as_tuple() for finding in attribution.ledger_findings(recipe)]

    def ledger(self, recipe: Path) -> dict:
        return json.loads((recipe / "rights.json").read_text(encoding="utf-8"))

    def write_ledger(self, recipe: Path, ledger: dict) -> None:
        (recipe / "rights.json").write_text(json.dumps(ledger, indent=2) + "\n", encoding="utf-8")

    def record(self, recipe: Path, path: str) -> tuple[dict, dict]:
        ledger = self.ledger(recipe)
        return ledger, next(item for item in ledger["assets"] if item["path"] == path)


class OriginalRecipeTests(LedgerCase):
    def setUp(self) -> None:
        super().setUp()
        self.recipe = self.tmp / "event-horizon"
        shutil.copytree(EVENT_HORIZON, self.recipe)

    def test_committed_recipe_ledger_is_complete(self) -> None:
        self.assertEqual(self.codes(EVENT_HORIZON), [])
        self.assertEqual(self.codes(self.recipe), [])

    def test_missing_preview_font_or_fallback_record_blocks_publication(self) -> None:
        for path in ("preview.png", "preview-portrait.png", "fallback.png", "licenses/cc0-1.0.txt", "presets/low-power.json"):
            with self.subTest(path=path):
                ledger = self.ledger(EVENT_HORIZON)
                ledger["assets"] = [item for item in ledger["assets"] if item["path"] != path]
                self.write_ledger(self.recipe, ledger)
                self.assertIn(("RL-MISSING-RECORD", path), self.codes(self.recipe))

    def test_ledger_binds_actual_bytes(self) -> None:
        (self.recipe / "preview.png").write_bytes((self.recipe / "preview.png").read_bytes() + b"\x00")
        self.assertIn(("RL-DIGEST", "preview.png"), self.codes(self.recipe))

    def test_license_text_must_exist_and_be_shipped(self) -> None:
        (self.recipe / "licenses" / "cc0-1.0.txt").write_text("placeholder\n", encoding="utf-8")
        codes = self.codes(self.recipe)
        self.assertIn(("RL-LICENSE-TEXT", "licenses/cc0-1.0.txt"), codes)

    def test_ledger_and_manifest_must_agree_on_license(self) -> None:
        ledger, record = self.record(self.recipe, "scene.json")
        record["license"] = "MIT"
        self.write_ledger(self.recipe, ledger)
        codes = self.codes(self.recipe)
        self.assertIn(("RL-LICENSE-MISMATCH", "scene.json"), codes)
        self.assertIn(("RL-LICENSE-TEXT", "scene.json"), codes)

    def test_undeclared_files_and_records_are_refused(self) -> None:
        (self.recipe / "notes.txt").write_text("stray\n", encoding="utf-8")
        ledger, record = self.record(self.recipe, "scene.json")
        ledger["assets"].append(dict(record, path="extra/asset.png"))
        self.write_ledger(self.recipe, ledger)
        codes = self.codes(self.recipe)
        self.assertIn(("RL-UNDECLARED", "notes.txt"), codes)
        self.assertIn(("RL-UNDECLARED", "extra/asset.png"), codes)

    def test_personal_data_and_proof_never_enter_public_metadata(self) -> None:
        mutations = {
            "email": lambda r: r.update(author="Jane Doe <jane@example.org>"),
            "phone": lambda r: r.update(attribution_text="Call +1 555 010 9999 for permission"),
            "local-path": lambda r: r.update(modifications="exported from C:\\Users\\jane\\art"),
            "proof-flag": lambda r: r["evidence"].update(private_proof_public=True),
            "inline-proof": lambda r: r.update(private_evidence=[{"kind": "permission", "asset_sha256": r["sha256"],
                                                                 "evidence_sha256": "a" * 64, "custody": "maintainers",
                                                                 "document": "signed release form"}]),
            "wrong-binding": lambda r: r.update(private_evidence=[{"kind": "permission", "asset_sha256": "b" * 64,
                                                                  "evidence_sha256": "a" * 64, "custody": "maintainers"}]),
        }
        for name, mutate in mutations.items():
            with self.subTest(case=name):
                ledger, record = self.record(self.recipe, "scene.json")
                mutate(record)
                self.write_ledger(self.recipe, ledger)
                self.assertIn(("RL-PRIVATE", "scene.json"), self.codes(self.recipe))

    def test_identifiable_person_needs_private_consent_reference(self) -> None:
        ledger, record = self.record(self.recipe, "scene.json")
        record["depicts_person"] = True
        self.write_ledger(self.recipe, ledger)
        self.assertIn(("RL-CONSENT", "scene.json"), self.codes(self.recipe))
        record["evidence"]["subject_consent"] = True
        record["private_evidence"] = [{"kind": "subject-consent", "asset_sha256": record["sha256"],
                                       "evidence_sha256": "c" * 64, "custody": "maintainers"}]
        self.write_ledger(self.recipe, ledger)
        self.assertEqual(self.codes(self.recipe), [])

    def test_closed_record_shape(self) -> None:
        ledger, record = self.record(self.recipe, "scene.json")
        record["install"] = "npm install"
        self.write_ledger(self.recipe, ledger)
        self.assertIn(("RL-LEDGER", "scene.json"), self.codes(self.recipe))
        (self.recipe / "rights.json").write_text('{"ledger_version": 1, "assets": [], "assets": []}', encoding="utf-8")
        self.assertEqual(self.codes(self.recipe)[0][0], "RL-LEDGER")

    def test_sidecar_is_public_and_deterministic(self) -> None:
        first = attribution.export_sidecar(self.recipe)
        self.assertEqual(first, attribution.export_sidecar(self.recipe))
        text = first.decode("utf-8")
        for record in self.ledger(self.recipe)["assets"]:
            self.assertIn(record["attribution_text"], text)
        self.assertNotIn("evidence_sha256", text)


class ThirdPartyRecipeTests(LedgerCase):
    """A CC BY source plus an ASCII adaptation: credit and modification notices must survive."""

    def setUp(self) -> None:
        super().setUp()
        self.recipe = self.tmp / "aurora-study"
        (self.recipe / "licenses").mkdir(parents=True)
        (self.recipe / "assets").mkdir()
        photo = tiny_png()
        (self.recipe / "assets" / "photo.png").write_bytes(photo)
        (self.recipe / "licenses" / "cc-by-4.0.txt").write_bytes(CC_BY_TEXT.encode("utf-8"))
        self.credit = '"Aurora" by Example Photographer, CC BY 4.0'
        self.modifications = "Converted to ASCII by the AsciiWall engine; cropped to 16:9"
        manifest = {
            "id": "org.asciiwall.library.aurora-study", "name": "Aurora Study", "version": "1.0.0", "license": "CC-BY-4.0",
            "license_files": ["licenses/cc-by-4.0.txt"], "source": {"kind": "image", "path": "assets/photo.png"},
            "assets": [
                {"path": "assets/photo.png", "media_type": "image/png", "license": "CC-BY-4.0",
                 "attribution": f"{self.credit}. Modifications: {self.modifications}"},
                {"path": "licenses/cc-by-4.0.txt", "media_type": "text/plain", "license": "CC-BY-4.0"},
            ],
        }
        (self.recipe / "manifest-source.json").write_text(json.dumps(manifest), encoding="utf-8")
        (self.recipe / "assets.lock.json").write_text('{"lock_version": 1, "fetched": []}', encoding="utf-8")
        (self.recipe / "attribution.md").write_text(
            f"# Aurora Study\n\n`assets/photo.png`: {self.credit}. Modifications: {self.modifications}.\n\n"
            "`licenses/cc-by-4.0.txt`: license text.\n", encoding="utf-8")
        self.ledger_doc = {"ledger_version": 1, "assets": [
            {"path": "assets/photo.png", "sha256": sha(photo), "role": "source", "origin": "third-party",
             "author": "Example Photographer", "license": "CC-BY-4.0",
             "evidence": {"origin_url": "https://example.org/works/aurora", "rights_holder": "Example Photographer",
                          "license_file": "licenses/cc-by-4.0.txt"},
             "modifications": self.modifications, "redistribution": "Allowed with credit and license notice",
             "attribution_text": self.credit, "adaptation": True},
            {"path": "licenses/cc-by-4.0.txt", "sha256": sha(CC_BY_TEXT.encode()), "role": "license-text",
             "origin": "third-party", "author": "Creative Commons", "license": "CC-BY-4.0",
             "evidence": {"origin_url": "https://creativecommons.org/licenses/by/4.0/legalcode.txt",
                          "rights_holder": "Creative Commons"},
             "modifications": "None", "redistribution": "Verbatim copies may be shared",
             "attribution_text": "Creative Commons Attribution 4.0 legal code"},
        ]}
        self.write_ledger(self.recipe, self.ledger_doc)

    def test_complete_third_party_ledger_passes(self) -> None:
        self.assertEqual(self.codes(self.recipe), [])
        sidecar = attribution.export_sidecar(self.recipe).decode()
        self.assertIn(self.credit, sidecar)
        self.assertIn(self.modifications, sidecar)

    def test_credit_must_survive_into_the_packed_manifest_and_attribution(self) -> None:
        manifest = json.loads((self.recipe / "manifest-source.json").read_text())
        manifest["assets"][0]["attribution"] = "Photo"
        (self.recipe / "manifest-source.json").write_text(json.dumps(manifest), encoding="utf-8")
        self.assertIn(("RL-ATTRIBUTION", "assets/photo.png"), self.codes(self.recipe))

    def test_modification_notice_must_be_shown(self) -> None:
        (self.recipe / "attribution.md").write_text(f"`assets/photo.png`: {self.credit}\n`licenses/cc-by-4.0.txt`\n",
                                                    encoding="utf-8")
        self.assertIn(("RL-ATTRIBUTION", "assets/photo.png"), self.codes(self.recipe))

    def test_missing_origin_or_license_text_blocks(self) -> None:
        del self.ledger_doc["assets"][0]["evidence"]["origin_url"]
        self.write_ledger(self.recipe, self.ledger_doc)
        self.assertIn(("RL-POLICY", "assets/photo.png"), self.codes(self.recipe))

    def test_license_ref_needs_actual_text(self) -> None:
        record = self.ledger_doc["assets"][0]
        record["license"] = "LicenseRef-aurora"
        record["evidence"]["license_file"] = "licenses/aurora-license.txt"
        self.write_ledger(self.recipe, self.ledger_doc)
        codes = self.codes(self.recipe)
        self.assertIn(("RL-LICENSE-TEXT", "assets/photo.png"), codes)
        self.assertIn(("RL-POLICY", "assets/photo.png"), codes)

    def test_non_commercial_source_is_excluded(self) -> None:
        self.ledger_doc["assets"][0]["license"] = "CC-BY-NC-4.0"
        self.write_ledger(self.recipe, self.ledger_doc)
        self.assertIn(("RL-POLICY", "assets/photo.png"), self.codes(self.recipe))


if __name__ == "__main__":
    unittest.main()
