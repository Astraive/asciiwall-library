"""LREL-001: reviewed, immutable publication (``scripts/publish-library.py``).

The release set is built with the scripted packer (``test_build_catalog.built_release``), so every
path runs without the engine: staging from re-verified bytes, the review gate, signing rules, the
directory store's write-once activation and the GitHub store against an in-memory API.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest import mock

from _support import EVENT_HORIZON_VERSION, ROOT, load_script
from test_build_catalog import CLEAN_SOURCE, built_release

build_catalog = load_script("build-catalog.py")
publish = load_script("publish-library.py")
signature = load_script("catalog-signature.py")
PublishError = publish.PublishError
COMMIT = CLEAN_SOURCE["revision"]
TAG = "library-2026.12.15"
EVIDENCE = ROOT / "reviews" / "gates" / "L3" / "release-rehearsal.json"
PRODUCTION_SEED = hashlib.sha256(b"lrel-001 unit-test production key").hexdigest()


def with_catalog(release: Path, *, sequence: int = 2, expires_at: str = "2027-01-14T00:00:00Z", tag: str = TAG) -> Path:
    raw, receipt = build_catalog.build_catalog(release, tag=tag, catalog_id="org.asciiwall.library.curated",
                                               sequence=sequence, published_at="2026-12-15T00:00:00Z",
                                               expires_at=expires_at)
    (release / "catalog").mkdir(exist_ok=True)
    (release / "catalog" / "catalog.json").write_bytes(raw)
    (release / "catalog" / "catalog-receipt.json").write_text(build_catalog.format_json(receipt), encoding="utf-8",
                                                              newline="\n")
    return release


def approved(receipt: dict) -> tuple[dict, str]:
    return {"status": "approved", "reviewer": "@reviewer"}, "f" * 64


def production_trust(root: Path) -> Path:
    public = signature.public_key(bytes.fromhex(PRODUCTION_SEED)).hex()
    path = root / "production-keys.json"
    path.write_text(json.dumps({"trust_version": 1, "keys": [{"key_id": "org.asciiwall.library.catalog-unit",
                                                              "public_key": public, "purpose": "catalog",
                                                              "status": "production"}]}), encoding="utf-8")
    return path


class FakeGitHub:
    """Just enough of the Releases API: drafts, uploads with server-side digests, publish, delete, download."""

    def __init__(self) -> None:
        self.releases: list[dict] = []
        self.blobs: dict[int, bytes] = {}
        self.next_id = 1
        self.fail_upload: str | None = None
        self.omit_digest = False

    def __call__(self, method: str, url: str, body: bytes | None, content_type: str | None, accept: str) -> tuple[int, bytes]:
        path = url.split(".com", 1)[1]
        if method == "GET" and "/releases?" in path:
            page = int(path.rsplit("page=", 1)[1])
            return 200, json.dumps(self.releases if page == 1 else []).encode()
        if method == "POST" and path.endswith("/releases"):
            release = dict(json.loads(body), id=self.next_id, assets=[])
            self.next_id += 1
            self.releases.append(release)
            return 201, json.dumps(release).encode()
        if method == "POST" and "/assets?name=" in path:
            release_id = int(path.split("/releases/", 1)[1].split("/", 1)[0])
            name = path.rsplit("name=", 1)[1]
            if name == self.fail_upload:
                return 502, b""
            release = next(r for r in self.releases if r["id"] == release_id)
            asset = {"id": self.next_id, "name": name, "size": len(body),
                     **({} if self.omit_digest else {"digest": "sha256:" + hashlib.sha256(body).hexdigest()})}
            self.blobs[self.next_id] = body
            self.next_id += 1
            release["assets"].append(asset)
            return 201, json.dumps(asset).encode()
        if method == "PATCH":
            release_id = int(path.rsplit("/", 1)[1])
            next(r for r in self.releases if r["id"] == release_id).update(json.loads(body))
            return 200, b"{}"
        if method == "DELETE":
            asset_id = int(path.rsplit("/", 1)[1])
            for release in self.releases:
                release["assets"] = [a for a in release["assets"] if a["id"] != asset_id]
            return 204, b""
        if method == "GET" and "/releases/assets/" in path:
            return 200, self.blobs[int(path.rsplit("/", 1)[1])]
        raise AssertionError(f"unexpected {method} {url}")


class PublicationCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.shared = Path(tempfile.mkdtemp(prefix="lib-publish-shared-"))
        with_catalog(built_release(cls.shared / "release"))

    @classmethod
    def tearDownClass(cls) -> None:
        shutil.rmtree(cls.shared, ignore_errors=True)

    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="lib-publish-case-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.release = self.tmp / "release"
        shutil.copytree(self.shared / "release", self.release, ignore=shutil.ignore_patterns(".cache"))

    def rehearsal_publication(self) -> Path:
        pub = self.tmp / "pub"
        publish.stage(self.release, COMMIT, pub, rehearsal=True)
        publish.sign(pub, publish.TEST_TRUST, test_key="org.asciiwall.library.test-catalog-1")
        return pub

    def production_publication(self) -> tuple[Path, Path]:
        pub = self.tmp / "pub-production"
        with mock.patch.object(publish, "review_for", approved):
            publish.stage(self.release, COMMIT, pub)
        trust = production_trust(self.tmp)
        with mock.patch.dict(os.environ, {"CATALOG_KEY": PRODUCTION_SEED}):
            publish.sign(pub, trust, key_env="CATALOG_KEY")
        return pub, trust


class StageTests(PublicationCase):
    def test_publication_layout_matches_catalog_urls(self) -> None:
        pub = self.rehearsal_publication()
        stem = f"event-horizon-{EVENT_HORIZON_VERSION}"
        names = {p.name for p in pub.iterdir()}
        for name in (f"{stem}.asciiwall", f"{stem}.asciiwall.sha256", f"{stem}-preview.png", f"{stem}.attribution.txt",
                     f"{stem}.receipt.json", "catalog.json", "catalog.sig", "catalog-receipt.json", "changelog.md",
                     "build-manifest.json", "SHA256SUMS"):
            self.assertIn(name, names)
        catalog = json.loads((pub / "catalog.json").read_bytes())
        for entry in catalog["entries"]:
            self.assertEqual(entry["package"]["url"].rsplit("/", 1)[1], f"{stem}.asciiwall")
        manifest = json.loads((pub / "build-manifest.json").read_bytes())
        self.assertEqual(manifest["kind"], "rehearsal")
        self.assertEqual(manifest["source"]["revision"], COMMIT)
        self.assertEqual(manifest["engine"]["commit"], json.loads((ROOT / "schemas" / "engine-schema-lock.json")
                                                                  .read_text(encoding="utf-8"))["engine"]["commit"])
        self.assertEqual([r["status"] for r in manifest["reviews"]], ["pending"])
        checksum = (pub / f"{stem}.asciiwall.sha256").read_text(encoding="ascii")
        self.assertEqual(checksum, f"{hashlib.sha256((pub / f'{stem}.asciiwall').read_bytes()).hexdigest()}  {stem}.asciiwall\n")
        self.assertIn("## Added", (pub / "changelog.md").read_text(encoding="utf-8"))
        self.assertEqual(publish.verify_publication(pub, publish.TEST_TRUST, production=False)["key_status"], "nonproduction")

    def test_production_staging_requires_an_approved_review(self) -> None:
        with self.assertRaises(PublishError) as caught:
            publish.stage(self.release, COMMIT, self.tmp / "pub")
        self.assertEqual(caught.exception.code, "E-UNREVIEWED")

    def test_review_must_match_the_built_recipe(self) -> None:
        receipt = json.loads(next((self.release / "receipts").glob("*.json")).read_text(encoding="utf-8"))
        receipt["provenance"]["engine_receipt_sha256"] = "0" * 64
        with self.assertRaises(PublishError) as caught:
            publish.review_for(receipt)
        self.assertEqual(caught.exception.code, "E-REVIEW")

    def test_unprotected_commit_and_long_lifetime_are_refused(self) -> None:
        with self.assertRaises(PublishError) as caught:
            publish.stage(self.release, "e" * 40, self.tmp / "pub", rehearsal=True)
        self.assertEqual(caught.exception.code, "E-VERIFY")
        shutil.rmtree(self.release / "catalog")
        with_catalog(self.release, expires_at="2027-02-15T00:00:00Z")
        with self.assertRaises(PublishError) as caught:
            publish.stage(self.release, COMMIT, self.tmp / "pub", rehearsal=True)
        self.assertEqual(caught.exception.code, "E-LIFETIME")


class SigningTests(PublicationCase):
    def test_test_keys_never_sign_production_and_production_keys_need_the_environment(self) -> None:
        pub, trust = self.production_publication()
        checked = publish.verify_publication(pub, trust, production=True)
        self.assertEqual(checked["key_status"], "production")
        with self.assertRaises(PublishError) as caught:
            publish.sign(pub, publish.TEST_TRUST, test_key="org.asciiwall.library.test-catalog-1")
        self.assertEqual(caught.exception.code, "E-KEY")
        with mock.patch.dict(os.environ, {"CATALOG_KEY": ""}):
            with self.assertRaises(PublishError) as caught:
                publish.sign(pub, trust, key_env="CATALOG_KEY")
        self.assertEqual(caught.exception.code, "E-KEY")
        with mock.patch.dict(os.environ, {"CATALOG_KEY": hashlib.sha256(b"other").hexdigest()}):
            with self.assertRaises(PublishError):
                publish.sign(pub, trust, key_env="CATALOG_KEY")

    def test_rehearsal_publication_never_reaches_a_production_store(self) -> None:
        pub = self.rehearsal_publication()
        with self.assertRaises(PublishError) as caught:
            publish.verify_publication(pub, publish.TEST_TRUST, production=True)
        self.assertEqual(caught.exception.code, "E-REHEARSAL")

    def test_production_trust_file_is_checked(self) -> None:
        with self.assertRaises(PublishError):
            publish.check_trust(self.tmp / "missing.json")
        with self.assertRaises(PublishError):
            publish.check_trust(publish.TEST_TRUST)
        self.assertEqual(publish.check_trust(production_trust(self.tmp)), ["org.asciiwall.library.catalog-unit"])


class DirectoryStoreTests(PublicationCase):
    def test_full_rehearsal_passes_and_is_consistent(self) -> None:
        record = publish.rehearse(self.release, COMMIT, self.tmp / "rehearsal")
        self.assertEqual(record["result"], "pass", [c for c in record["cases"] if c["result"] != "pass"])
        self.assertEqual(publish.check_rehearsal(record), [])
        self.assertTrue(record["first_release_unchanged"])
        self.assertEqual([r["sequence"] for r in record["activated"]], [2, 5])

    def test_interrupted_publish_advertises_nothing(self) -> None:
        pub = self.rehearsal_publication()
        store_root = self.tmp / "store"
        with self.assertRaises(PublishError):
            publish.publish(pub, publish.DirectoryStore(store_root, fail_after=1), publish.TEST_TRUST)
        self.assertFalse((store_root / "index.json").exists())
        self.assertFalse((store_root / "releases").exists())
        result = publish.publish(pub, publish.DirectoryStore(store_root), publish.TEST_TRUST)
        self.assertEqual(result["status"], "published")
        self.assertEqual(publish.publish(pub, publish.DirectoryStore(store_root), publish.TEST_TRUST)["status"],
                         "already-published")


class GitHubStoreTests(PublicationCase):
    def test_publish_uploads_verifies_digests_then_publishes(self) -> None:
        pub, trust = self.production_publication()
        api = FakeGitHub()
        store = publish.GitHubStore("Astraive/asciiwall-library", "token", transport=api)
        result = publish.publish(pub, store, trust)
        self.assertEqual(result["status"], "published")
        [release] = api.releases
        self.assertFalse(release["draft"])
        self.assertEqual({a["name"] for a in release["assets"]}, {p.name for p in pub.iterdir()})
        self.assertEqual([a["name"] for a in release["assets"]][-2:], ["catalog.json", "catalog.sig"])
        history = store.history()
        self.assertEqual(history["releases"][0]["sequence"], 2)

    def test_failed_upload_keeps_the_release_a_draft(self) -> None:
        pub, trust = self.production_publication()
        api = FakeGitHub()
        api.fail_upload = "catalog.json"
        store = publish.GitHubStore("Astraive/asciiwall-library", "token", transport=api)
        with self.assertRaises(PublishError) as caught:
            publish.publish(pub, store, trust)
        self.assertEqual(caught.exception.code, "E-UPLOAD")
        self.assertTrue(api.releases[0]["draft"])
        api.fail_upload = None
        self.assertEqual(publish.publish(pub, store, trust)["status"], "published")

    def test_assets_without_a_server_digest_are_not_trusted(self) -> None:
        pub, trust = self.production_publication()
        api = FakeGitHub()
        api.omit_digest = True
        store = publish.GitHubStore("Astraive/asciiwall-library", "token", transport=api)
        with self.assertRaises(PublishError) as caught:
            publish.publish(pub, store, trust)
        self.assertEqual(caught.exception.code, "E-STORE")
        self.assertTrue(all(r["draft"] for r in api.releases))

    def test_a_published_version_cannot_change_bytes(self) -> None:
        pub, trust = self.production_publication()
        api = FakeGitHub()
        store = publish.GitHubStore("Astraive/asciiwall-library", "token", transport=api)
        publish.publish(pub, store, trust)
        api.releases[0]["tag_name"] = "library-2026.12.14"  # the same package already lives under an older tag
        for asset in api.releases[0]["assets"]:
            if asset["name"].endswith(".asciiwall"):
                asset["digest"] = "sha256:" + "0" * 64
        with self.assertRaises(PublishError) as caught:
            publish.publish(pub, store, trust)
        self.assertEqual(caught.exception.code, "E-IMMUTABLE")

    def test_store_spec_and_hosts(self) -> None:
        with self.assertRaises(PublishError):
            publish.open_store("ftp:somewhere")
        with self.assertRaises(PublishError):
            publish.open_store("github:Astraive/asciiwall-library", fail_after=1)
        store = publish.GitHubStore("Astraive/asciiwall-library", "token")
        with self.assertRaises(PublishError):
            store._urllib("GET", "https://attacker.example/x", None, None)


class EvidenceTests(unittest.TestCase):
    @unittest.skipUnless(EVIDENCE.is_file(), "no committed LREL-001 rehearsal record")
    def test_committed_rehearsal_is_consistent(self) -> None:
        record = json.loads(EVIDENCE.read_text(encoding="utf-8"))
        self.assertEqual(publish.check_rehearsal(record), [])
        self.assertEqual(record["result"], "pass")

    def test_rehearsal_rules(self) -> None:
        self.assertTrue(publish.check_rehearsal({"ticket": "LREL-001", "kind": "rehearsal", "cases": []}))


if __name__ == "__main__":
    unittest.main()
