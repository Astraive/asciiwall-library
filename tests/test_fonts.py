"""LLEG-003: embedded-font review, original fixtures and builtin fallback."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import shutil
import tempfile
import unittest

from _support import ROOT, load_script

fonts = load_script("check-fonts.py")
FIXTURES = ROOT / "tests" / "license-fixtures" / "fonts"
RECIPE = FIXTURES / "recipe"


def cases() -> dict[str, dict]:
    return {c["name"]: c for c in json.loads((FIXTURES / "cases.json").read_text(encoding="utf-8"))["cases"]}


class ReviewTests(unittest.TestCase):
    def test_committed_cases_and_fixture_fonts_pass(self) -> None:
        errors, notes = fonts.check()
        self.assertEqual(errors, [])
        self.assertIn("8 font review case(s)", notes[0])

    def test_approved_font_embeds_with_notices(self) -> None:
        review = fonts.review_font(cases()["approved-original-cc0-font"]["declaration"], RECIPE)
        self.assertEqual((review["decision"], review["codes"], review["face"], review["embed"]), ("approved", [], "package-font", True))
        self.assertTrue(any("CC0-1.0" in n and "licenses/cc0-1.0.txt" in n for n in review["notices"]))

    def test_blocked_fonts_fall_back_to_builtin_mono_without_embedding(self) -> None:
        for name, case in cases().items():
            if case["decision"] != "blocked":
                continue
            review = fonts.review_font(case["declaration"], RECIPE)
            self.assertEqual((review["face"], review["embed"], review["notices"]), ("builtin-mono", False, []), name)
            manifest = fonts.resolve_manifest(
                {"assets": [{"path": case["declaration"]["path"], "media_type": "font/ttf", "license": "CC0-1.0"}],
                 "license_files": [], "settings": {}, "font": {"path": case["declaration"]["path"]}},
                review, {}, None)
            self.assertNotIn("font", manifest, name)
            self.assertEqual(manifest["assets"], [], name)
            self.assertEqual(manifest["settings"]["font.face"], "builtin-mono", name)

    def test_each_failure_class_has_its_own_code(self) -> None:
        wanted = {"modified-ofl-font-keeps-reserved-name": "L-FONT-RESERVED-NAME", "restricted-embedding-font": "L-FONT-EMBEDDING",
                  "creator-local-system-font": "L-FONT-LOCAL-PATH", "font-digest-changed-after-review": "L-FONT-DIGEST",
                  "declared-license-disagrees-with-font": "L-FONT-LICENSE-MISMATCH", "path-escaping-the-recipe": "L-FONT-LOCAL-PATH"}
        for name, code in wanted.items():
            review = fonts.review_font(cases()[name]["declaration"], RECIPE)
            self.assertIn(code, review["codes"], name)

    def test_personal_use_and_unknown_licenses_are_blocked(self) -> None:
        declaration = dict(cases()["approved-original-cc0-font"]["declaration"])
        declaration["grant"] = "personal-use"
        self.assertIn("L-FONT-PERSONAL-USE", fonts.review_font(declaration, RECIPE)["codes"])
        declaration = dict(cases()["approved-original-cc0-font"]["declaration"], license="LicenseRef-commercial")
        self.assertIn("L-FONT-LICENSE-UNKNOWN", fonts.review_font(declaration, RECIPE)["codes"])

    def test_pointer_instead_of_license_text_is_blocked(self) -> None:
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, True)
        shutil.copytree(RECIPE, tmp / "recipe")
        (tmp / "recipe" / "licenses" / "cc0-1.0.txt").write_text("CC0-1.0", encoding="utf-8")
        review = fonts.review_font(cases()["approved-original-cc0-font"]["declaration"], tmp / "recipe")
        self.assertIn("L-FONT-LICENSE-TEXT", review["codes"])

    def test_truncated_and_malformed_fonts_are_blocked(self) -> None:
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, True)
        (tmp / "fonts").mkdir()
        (tmp / "licenses").mkdir()
        shutil.copyfile(RECIPE / "licenses" / "cc0-1.0.txt", tmp / "licenses" / "cc0-1.0.txt")
        good = (RECIPE / "fonts" / "asciiwall-fixture-mono.ttf").read_bytes()
        for label, data in (("truncated", good[:200]), ("garbage", b"not a font" * 20)):
            (tmp / "fonts" / "x.ttf").write_bytes(data)
            declaration = {"path": "fonts/x.ttf", "sha256": hashlib.sha256(data).hexdigest(), "license": "CC0-1.0",
                           "license_file": "licenses/cc0-1.0.txt", "grant": "redistribution"}
            review = fonts.review_font(declaration, tmp)
            self.assertEqual(review["decision"], "blocked", label)
            self.assertIn("L-FONT-MALFORMED", review["codes"], label)
            self.assertEqual(review["face"], "builtin-mono", label)

    def test_fixture_fonts_are_original_and_regenerate(self) -> None:
        for name, options in fonts.FIXTURE_FONTS.items():
            self.assertEqual((RECIPE / "fonts" / name).read_bytes(), fonts.build_font(**options), name)


class EngineReceiptTests(unittest.TestCase):
    def test_committed_engine_receipt_matches_the_reviewed_pin_and_cases(self) -> None:
        receipt = json.loads((FIXTURES / "engine-receipt.json").read_text(encoding="utf-8"))
        lock = json.loads((ROOT / "schemas" / "engine-schema-lock.json").read_text(encoding="utf-8"))
        self.assertEqual(receipt["result"], "pass")
        self.assertEqual(receipt["cases_sha256"], hashlib.sha256((FIXTURES / "cases.json").read_bytes()).hexdigest().replace("\r", ""))
        self.assertEqual(receipt["engine"]["sha256"], lock["executables"][0]["sha256"])
        by_case = {r["case"]: r for r in receipt["results"]}
        approved = by_case["approved-original-cc0-font"]
        self.assertEqual(approved["decision"], "approved")
        self.assertEqual(approved["face"], "package-font")
        # The refreshed pin verifies exports with the host's import validator and no host renders a package font.
        self.assertEqual(approved["engine"], "refused-package-font-host-unsupported")
        self.assertIn("pack.verification_failed", approved["detail"])
        self.assertFalse(approved["font_embedded"])
        for name in ("modified-ofl-font-keeps-reserved-name", "restricted-embedding-font"):
            self.assertFalse(by_case[name]["font_embedded"], name)
            self.assertEqual(by_case[name]["face"], "builtin-mono", name)
        self.assertEqual(by_case["package-font-without-font"]["engine"], "refused")
        self.assertIn("L-FONT-MALFORMED", by_case["truncated-font"]["library_codes"])
        self.assertTrue(all(r["ok"] for r in receipt["results"]))


@unittest.skipUnless(os.environ.get("LIBRARY_ENGINE_BIN"), "set LIBRARY_ENGINE_BIN to the reviewed engine executable")
class RealEngineTests(unittest.TestCase):
    def test_engine_packs_approved_and_blocked_fixtures_as_recorded(self) -> None:
        work = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, work, True)
        fresh = fonts.engine_evidence(Path(os.environ["LIBRARY_ENGINE_BIN"]), work / "w")
        recorded = json.loads((FIXTURES / "engine-receipt.json").read_text(encoding="utf-8"))
        self.assertEqual(fresh["result"], "pass")
        self.assertEqual(fresh, recorded)


if __name__ == "__main__":
    unittest.main()
