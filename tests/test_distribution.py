"""LREL-002: static distribution contract and the v1 offline kit."""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest import mock

from _support import EVENT_HORIZON_VERSION, ROOT, load_script
from test_build_catalog import RELEASE, built_release

kit = load_script("build-offline-kit.py")
build_catalog = load_script("build-catalog.py")
validate_catalog = load_script("validate-catalog.py")
FIXTURES = ROOT / "tests" / "catalog-fixtures" / "distribution"


class OfflineKitTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.shared = Path(tempfile.mkdtemp(prefix="lib-kit-shared-"))
        built_release(cls.shared / "release")

    @classmethod
    def tearDownClass(cls) -> None:
        shutil.rmtree(cls.shared, ignore_errors=True)

    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="lib-kit-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.release = self.tmp / "release"
        shutil.copytree(self.shared / "release", self.release)
        self.kit = self.tmp / "kit"

    def refused(self, func, *args: object) -> str:
        with self.assertRaises(kit.KitError) as caught:
            func(*args)
        return caught.exception.code

    def test_kit_holds_ordinary_packages_checksums_and_attribution(self) -> None:
        files = kit.build_kit(self.release, self.kit)
        self.assertEqual(files, [f"attribution/event-horizon-{EVENT_HORIZON_VERSION}.txt", f"packages/event-horizon-{EVENT_HORIZON_VERSION}.asciiwall",
                                 f"previews/event-horizon-{EVENT_HORIZON_VERSION}-preview.png"])
        self.assertEqual((self.kit / files[1]).read_bytes(), (self.release / files[1]).read_bytes())
        self.assertEqual(kit.verify_kit(self.kit), sorted([*files, "README.txt"]))
        sums = (self.kit / "SHA256SUMS").read_text(encoding="ascii")
        self.assertNotIn("file:", sums)
        self.assertNotIn(str(self.tmp), sums)
        self.assertIn("Event Horizon scene by AsciiWall contributors", (self.kit / files[0]).read_text(encoding="utf-8"))
        again = self.tmp / "kit2"
        kit.build_kit(self.release, again)
        self.assertEqual((again / "SHA256SUMS").read_bytes(), (self.kit / "SHA256SUMS").read_bytes())

    def test_tampered_release_bytes_never_reach_a_kit(self) -> None:
        package = self.release / "packages" / f"event-horizon-{EVENT_HORIZON_VERSION}.asciiwall"
        package.write_bytes(package.read_bytes() + b"\0")
        self.assertEqual(self.refused(kit.build_kit, self.release, self.kit), "E-TAMPERED")
        self.assertFalse(self.kit.exists() and any(self.kit.iterdir()))

    def test_verification_refuses_changed_extra_missing_or_malformed_files(self) -> None:
        kit.build_kit(self.release, self.kit)
        package = self.kit / "packages" / f"event-horizon-{EVENT_HORIZON_VERSION}.asciiwall"
        original = package.read_bytes()
        package.write_bytes(original[:-1] + bytes([original[-1] ^ 1]))
        self.assertEqual(self.refused(kit.verify_kit, self.kit), "E-DIGEST")
        package.write_bytes(original)
        (self.kit / "packages" / "extra.asciiwall").write_bytes(b"PK")
        self.assertEqual(self.refused(kit.verify_kit, self.kit), "E-INVENTORY")
        (self.kit / "packages" / "extra.asciiwall").unlink()
        sums = self.kit / "SHA256SUMS"
        text = sums.read_text(encoding="ascii")
        sums.write_text(text.replace("packages/", "file:///C:/kit/packages/", 1), encoding="ascii", newline="\n")
        self.assertEqual(self.refused(kit.verify_kit, self.kit), "E-SUMS")
        sums.write_text(text.replace("\n", "\r\n"), encoding="ascii", newline="")
        self.assertEqual(self.refused(kit.verify_kit, self.kit), "E-SUMS")
        sums.unlink()
        self.assertEqual(self.refused(kit.verify_kit, self.kit), "E-SUMS")

    def test_verification_refuses_checksums_for_wrong_extensions(self) -> None:
        files = kit.build_kit(self.release, self.kit)
        sums = self.kit / "SHA256SUMS"
        text = sums.read_text(encoding="ascii")
        wrong_extensions = {"packages": ".png", "previews": ".txt", "attribution": ".asciiwall"}
        for rel in files:
            path = Path(rel)
            wrong = path.with_suffix(wrong_extensions[path.parent.name]).as_posix()
            (self.kit / rel).rename(self.kit / wrong)
            sums.write_text(text.replace(f"  {rel}\n", f"  {wrong}\n"), encoding="ascii", newline="\n")
            with self.subTest(path=wrong):
                self.assertEqual(self.refused(kit.verify_kit, self.kit), "E-SUMS")
            (self.kit / wrong).rename(self.kit / rel)

    def test_verification_requires_a_checksummed_readme_and_package(self) -> None:
        kit.build_kit(self.release, self.kit)
        sums = self.kit / "SHA256SUMS"
        lines = sums.read_text(encoding="ascii").splitlines(keepends=True)
        removed = self.tmp / "removed-kit-file"
        for rel in ("README.txt", f"packages/event-horizon-{EVENT_HORIZON_VERSION}.asciiwall"):
            path = self.kit / rel
            path.rename(removed)
            sums.write_text("".join(line for line in lines if not line.endswith(f"  {rel}\n")),
                            encoding="ascii", newline="\n")
            with self.subTest(path=rel):
                self.assertEqual(self.refused(kit.verify_kit, self.kit), "E-INVENTORY")
            removed.rename(path)

    def test_verification_refuses_a_duplicate_readme_checksum(self) -> None:
        kit.build_kit(self.release, self.kit)
        sums = self.kit / "SHA256SUMS"
        text = sums.read_text(encoding="ascii")
        readme = next(line for line in text.splitlines(keepends=True) if line.endswith("  README.txt\n"))
        sums.write_text(text + readme, encoding="ascii", newline="\n")
        self.assertEqual(self.refused(kit.verify_kit, self.kit), "E-SUMS")

    @unittest.skipUnless(os.environ.get("LIBRARY_ENGINE_BIN"), "set LIBRARY_ENGINE_BIN to the reviewed engine executable")
    def test_kit_imports_only_verified_packages_through_the_engine_offline(self) -> None:
        from test_build_catalog import CLEAN_SOURCE
        from test_build_release import EVENT_HORIZON

        build_library = load_script("build-library.py")
        engine = build_library.open_engine(Path(os.environ["LIBRARY_ENGINE_BIN"]), ROOT / "schemas" / "engine-schema-lock.json")
        release = self.tmp / "real-release"
        with mock.patch.object(build_library, "git_source", lambda recipe: CLEAN_SOURCE):
            build_library.build_release([EVENT_HORIZON], release, engine)
        kit.build_kit(release, self.kit)
        data_root = self.tmp / "data-root"
        verify = kit.verify_kit

        def verify_then_add_unlisted_package(path: Path) -> list[str]:
            verified = verify(path)
            (path / "packages" / "unlisted.asciiwall").write_bytes(b"not a package")
            return verified

        with mock.patch.object(kit, "verify_kit", side_effect=verify_then_add_unlisted_package):
            results = kit.import_kit(self.kit, Path(os.environ["LIBRARY_ENGINE_BIN"]), data_root)
        self.assertEqual([item["package"] for item in results], [f"event-horizon-{EVENT_HORIZON_VERSION}.asciiwall"])
        self.assertTrue(any(data_root.rglob("*")))


class RemoteCatalogTargetTests(unittest.TestCase):
    """A remote catalog names approved immutable HTTPS release URLs only: never local or relative paths."""

    def test_distribution_target_cases(self) -> None:
        base = json.loads((FIXTURES / "base-catalog.json").read_text(encoding="utf-8"))
        cases = json.loads((FIXTURES / "cases.json").read_text(encoding="utf-8"))["cases"]
        self.assertTrue(validate_catalog.validate_bytes(json.dumps(base).encode()).ok)
        for case in cases:
            with self.subTest(case=case["name"]):
                doc = json.loads(json.dumps(base))
                doc["entries"][0]["package"]["url"] = case["url"]
                result = validate_catalog.validate_bytes(json.dumps(doc).encode(), policy="curated")
                self.assertEqual([d.as_tuple() for d in result.diagnostics][:1],
                                 [(case["code"], "$.entries[0].package.url")] if case["code"] else [])

    def test_generated_catalog_urls_are_versioned_release_assets(self) -> None:
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp)
        release = built_release(tmp / "release")
        raw, _ = build_catalog.build_catalog(release, tag=RELEASE["tag"], catalog_id=RELEASE["catalog_id"], sequence=1,
                                             published_at=RELEASE["published_at"], expires_at=RELEASE["expires_at"])
        for entry in json.loads(raw)["entries"]:
            for role in ("package", "preview"):
                self.assertTrue(entry[role]["url"].startswith(
                    f"https://github.com/Astraive/asciiwall-library/releases/download/{RELEASE['tag']}/"))


if __name__ == "__main__":
    unittest.main()
