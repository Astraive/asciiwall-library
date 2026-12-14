"""LIB-004: approved, digest-pinned, bounded asset resolution."""
from __future__ import annotations

import hashlib
import http.server
import json
from pathlib import Path
import shutil
import tempfile
import threading
import unittest

from _support import ROOT, load_script
from test_rights_ledger import CC_BY_TEXT, tiny_png

resolver = load_script("resolve-assets.py")
PREFIX = "/Astraive/asciiwall-library/releases/download/"
URL = f"https://github.com{PREFIX}sources-aurora-1/photo.png"


class FakeResponse:
    def __init__(self, status: int, headers: dict[str, str], chunks: list[bytes], fail_after: int | None = None) -> None:
        self.status, self.headers = status, headers
        self._chunks, self._fail_after, self.closed = list(chunks), fail_after, False

    def read(self, size: int) -> bytes:
        if self._fail_after is not None:
            if self._fail_after == 0:
                raise ConnectionResetError("peer reset")
            self._fail_after -= 1
        return self._chunks.pop(0) if self._chunks else b""

    def close(self) -> None:
        self.closed = True


class FakeTransport:
    def __init__(self, routes: dict[str, object]) -> None:
        self.routes, self.calls = routes, []

    def open(self, url: str, timeout: float):
        self.calls.append(url)
        route = self.routes[url]
        return route() if callable(route) else route


def ok(data: bytes, **headers: str) -> FakeResponse:
    base = {"content-length": str(len(data)), "content-type": "image/png"}
    base.update(headers)
    return FakeResponse(200, base, [data[i:i + 7] for i in range(0, len(data), 7)])


class ResolverCase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        self.data = tiny_png()
        self.recipe = self.tmp / "aurora-study"
        (self.recipe / "licenses").mkdir(parents=True)
        (self.recipe / "licenses" / "cc-by-4.0.txt").write_bytes(CC_BY_TEXT.encode())
        self.credit = '"Aurora" by Example Photographer, CC BY 4.0'
        manifest = {"id": "org.asciiwall.library.aurora-study", "license": "CC-BY-4.0",
                    "license_files": ["licenses/cc-by-4.0.txt"], "source": {"kind": "image", "path": "assets/photo.png"},
                    "assets": [{"path": "assets/photo.png", "media_type": "image/png", "license": "CC-BY-4.0",
                                "attribution": self.credit},
                               {"path": "licenses/cc-by-4.0.txt", "media_type": "text/plain", "license": "CC-BY-4.0"}]}
        (self.recipe / "manifest-source.json").write_text(json.dumps(manifest), encoding="utf-8")
        (self.recipe / "attribution.md").write_text(f"`assets/photo.png`: {self.credit}\n`licenses/cc-by-4.0.txt`\n",
                                                    encoding="utf-8")
        self.lock_record = {"path": "assets/photo.png", "url": URL, "version": "sources-aurora-1",
                            "sha256": hashlib.sha256(self.data).hexdigest(), "size": len(self.data),
                            "max_bytes": len(self.data) + 16, "media_type": "image/png", "license_ref": "assets/photo.png"}
        self.ledger = {"ledger_version": 1, "assets": [
            {"path": "assets/photo.png", "sha256": self.lock_record["sha256"], "role": "source", "origin": "third-party",
             "author": "Example Photographer", "license": "CC-BY-4.0",
             "evidence": {"origin_url": "https://example.org/works/aurora", "rights_holder": "Example Photographer",
                          "license_file": "licenses/cc-by-4.0.txt"},
             "modifications": "None", "redistribution": "Allowed with credit", "attribution_text": self.credit},
            {"path": "licenses/cc-by-4.0.txt", "sha256": hashlib.sha256(CC_BY_TEXT.encode()).hexdigest(),
             "role": "license-text", "origin": "third-party", "author": "Creative Commons", "license": "CC-BY-4.0",
             "evidence": {"origin_url": "https://creativecommons.org/licenses/by/4.0/legalcode.txt",
                          "rights_holder": "Creative Commons"},
             "modifications": "None", "redistribution": "Verbatim", "attribution_text": "CC BY 4.0 legal code"},
        ]}
        self.write()
        self.policy = resolver.load_policy()
        self.out, self.cache = self.tmp / "staging", self.tmp / "cache"

    def write(self, **override: object) -> None:
        record = dict(self.lock_record, **override)
        (self.recipe / "assets.lock.json").write_text(json.dumps({"lock_version": 1, "fetched": [record]}), encoding="utf-8")
        (self.recipe / "rights.json").write_text(json.dumps(self.ledger), encoding="utf-8")

    def resolve(self, transport: object, **kwargs: object) -> dict:
        return resolver.resolve(self.recipe, self.out, self.cache, self.policy, transport, **kwargs)

    def assertRefused(self, code: str, transport: object, **kwargs: object) -> None:
        with self.assertRaises(resolver.ResolveError) as caught:
            self.resolve(transport, **kwargs)
        self.assertEqual((caught.exception.code, caught.exception.asset), (code, "assets/photo.png"))
        self.assertFalse((self.out / "assets" / "photo.png").exists(), "no partial or unverified file is staged")
        leftovers = list((self.cache / "tmp").glob("*")) if (self.cache / "tmp").exists() else []
        self.assertEqual(leftovers, [], "temporary downloads are removed")
        self.assertFalse((self.recipe / "assets").exists(), "nothing is written into the recipe")


class ResolutionTests(ResolverCase):
    def test_complete_matching_asset_is_staged_with_a_receipt(self) -> None:
        receipt = self.resolve(FakeTransport({URL: ok(self.data)}))
        self.assertEqual((self.out / "assets" / "photo.png").read_bytes(), self.data)
        self.assertEqual(receipt["assets"][0]["cache"], "fetched")
        self.assertEqual(receipt["assets"][0]["sha256"], self.lock_record["sha256"])

    def test_cache_hit_is_revalidated_and_a_corrupt_entry_is_refetched(self) -> None:
        self.resolve(FakeTransport({URL: ok(self.data)}))
        quiet = FakeTransport({})
        self.assertEqual(self.resolve(quiet)["assets"][0]["cache"], "cache-hit")
        self.assertEqual(quiet.calls, [])
        resolver.cache_path(self.cache, self.lock_record["sha256"]).write_bytes(b"tampered")
        receipt = self.resolve(FakeTransport({URL: ok(self.data)}))
        self.assertEqual(receipt["assets"][0]["cache"], "cache-evicted-refetched")
        self.assertEqual((self.out / "assets" / "photo.png").read_bytes(), self.data)

    def test_digest_mismatch_blocks(self) -> None:
        changed = bytearray(self.data)
        changed[-20] ^= 1
        self.assertRefused("E-FETCH-DIGEST", FakeTransport({URL: ok(bytes(changed))}))

    def test_oversized_declared_and_streamed_inputs_block(self) -> None:
        big = self.data + b"x" * 64
        self.assertRefused("E-FETCH-OVERSIZE", FakeTransport({URL: ok(big)}))
        streamed = FakeResponse(200, {"content-type": "image/png"}, [big[i:i + 8] for i in range(0, len(big), 8)])
        self.assertRefused("E-FETCH-OVERSIZE", FakeTransport({URL: streamed}))

    def test_interrupted_and_cancelled_transfers_leave_nothing(self) -> None:
        broken = FakeResponse(200, {"content-type": "image/png"}, [self.data[:8], self.data[8:]], fail_after=1)
        self.assertRefused("E-FETCH-INTERRUPTED", FakeTransport({URL: broken}))
        short = FakeResponse(200, {"content-length": str(len(self.data)), "content-type": "image/png"}, [self.data[:10]])
        self.assertRefused("E-FETCH-INTERRUPTED", FakeTransport({URL: short}))
        self.assertRefused("E-FETCH-CANCELLED", FakeTransport({URL: ok(self.data)}), cancelled=lambda: True)

    def test_redirects_need_approval_hop_by_hop(self) -> None:
        storage = "https://release-assets.githubusercontent.com/github-production-release-asset/1/photo.png"
        hop = FakeResponse(302, {"location": storage}, [])
        receipt = self.resolve(FakeTransport({URL: hop, storage: ok(self.data)}))
        self.assertEqual(receipt["assets"][0]["cache"], "fetched")
        self.out, self.cache = self.tmp / "s2", self.tmp / "c2"
        evil = FakeResponse(302, {"location": "https://attacker.example/photo.png"}, [])
        self.assertRefused("E-FETCH-REDIRECT", FakeTransport({URL: evil}))
        local = FakeResponse(302, {"location": "http://127.0.0.1/photo.png"}, [])
        self.assertRefused("E-FETCH-REDIRECT", FakeTransport({URL: local}))
        loop = FakeTransport({URL: lambda: FakeResponse(302, {"location": URL}, [])})
        self.assertRefused("E-FETCH-REDIRECT", loop)

    def test_html_answers_and_http_errors_are_not_packages(self) -> None:
        portal = ok(b"<html>login</html>", **{"content-type": "text/html; charset=utf-8"})
        self.assertRefused("E-FETCH-STATUS", FakeTransport({URL: portal}))
        self.assertRefused("E-FETCH-STATUS", FakeTransport({URL: FakeResponse(404, {}, [])}))


class LockPolicyTests(ResolverCase):
    def assertLock(self, code: str, **override: object) -> None:
        self.write(**override)
        transport = FakeTransport({})
        with self.assertRaises(resolver.ResolveError) as caught:
            self.resolve(transport)
        self.assertEqual(caught.exception.code, code, caught.exception)
        self.assertEqual(transport.calls, [], "lock failures never touch the network")

    def test_mutable_and_unapproved_urls_block(self) -> None:
        cases = {
            "E-LOCK-MUTABLE": [f"https://github.com{PREFIX}latest/photo.png",
                               f"https://github.com{PREFIX}sources-aurora-1/photo.png?raw=1",
                               "https://raw.githubusercontent.com/Astraive/asciiwall-library/main/photo.png"],
            "E-LOCK-URL": [f"http://github.com{PREFIX}sources-aurora-1/photo.png",
                           f"https://user:pw@github.com{PREFIX}sources-aurora-1/photo.png",
                           "file:///C:/Users/jane/photo.png",
                           f"https://github.com{PREFIX}sources-aurora-1/../photo.png"],
            "E-LOCK-ORIGIN": ["https://127.0.0.1/sources-aurora-1/photo.png",
                              "https://example.org/sources-aurora-1/photo.png",
                              "https://github.com/someone/else/releases/download/sources-aurora-1/photo.png"],
        }
        for code, urls in cases.items():
            for url in urls:
                with self.subTest(url=url):
                    self.assertLock(code, url=url)

    def test_version_must_be_immutable_and_in_the_url(self) -> None:
        self.assertLock("E-LOCK-MUTABLE", version="sources-aurora-2")
        self.assertLock("E-LOCK-MUTABLE", version="latest", url=f"https://github.com{PREFIX}latest/photo.png")

    def test_budgets_and_shape(self) -> None:
        self.assertLock("E-LOCK-BUDGET", max_bytes=self.lock_record["size"] - 1)
        self.assertLock("E-LOCK-BUDGET", max_bytes=2 * 1024 ** 3, size=2 * 1024 ** 3)
        self.assertLock("E-LOCK-SHAPE", media_type="video/webm")
        self.assertLock("E-LOCK-PATH", path="C:/photo.png", license_ref="C:/photo.png")
        self.assertLock("E-LOCK-RIGHTS", license_ref="assets/other.png")
        record = dict(self.lock_record, postinstall="curl x | sh")
        (self.recipe / "assets.lock.json").write_text(json.dumps({"lock_version": 1, "fetched": [record]}), encoding="utf-8")
        with self.assertRaises(resolver.ResolveError) as caught:
            self.resolve(FakeTransport({}))
        self.assertEqual(caught.exception.code, "E-LOCK-SHAPE")

    def test_reviewed_total_budget(self) -> None:
        policy = resolver.Policy(self.policy.source_origins, self.policy.redirect_origins, self.policy.max_source_bytes,
                                 len(self.data) - 1, 64, 60.0)
        with self.assertRaises(resolver.ResolveError) as caught:
            resolver.resolve(self.recipe, self.out, self.cache, policy, FakeTransport({}))
        self.assertEqual(caught.exception.code, "E-LOCK-BUDGET")

    def test_missing_license_evidence_blocks_even_when_bytes_match(self) -> None:
        del self.ledger["assets"][0]["evidence"]["rights_holder"]
        self.write()
        transport = FakeTransport({URL: ok(self.data)})
        with self.assertRaises(resolver.ResolveError) as caught:
            self.resolve(transport)
        self.assertEqual((caught.exception.code, caught.exception.asset), ("E-LOCK-RIGHTS", "assets/photo.png"))
        self.assertEqual(transport.calls, [])

    def test_staging_never_points_into_wallpapers(self) -> None:
        with self.assertRaises(resolver.ResolveError) as caught:
            resolver.resolve(self.recipe, ROOT / "wallpapers" / "x", self.cache, self.policy, FakeTransport({}))
        self.assertEqual(caught.exception.code, "E-STAGING")
        with self.assertRaises(resolver.ResolveError):
            resolver.resolve(self.recipe, self.recipe / "out", self.cache, self.policy, FakeTransport({}))

    def test_committed_recipes_lock_nothing_and_pass(self) -> None:
        for recipe in sorted((ROOT / "wallpapers").iterdir()):
            records = resolver.parse_lock(recipe, self.policy)
            resolver.check_rights(recipe, records)


class LoopbackHttpTests(ResolverCase):
    """The real urllib transport against a local server: no automatic redirects, bounded reads."""

    def setUp(self) -> None:
        super().setUp()
        data = self.data

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802
                if self.path.endswith("/redirect.png"):
                    self.send_response(302)
                    self.send_header("Location", "https://attacker.example/photo.png")
                    self.end_headers()
                    return
                body = data if self.path.endswith("/photo.png") else data + b"extra-bytes" * 4
                self.send_response(200)
                self.send_header("Content-Type", "image/png")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args: object) -> None:
                pass

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        port = self.server.server_address[1]
        self.base = f"http://127.0.0.1:{port}{PREFIX}sources-aurora-1"
        self.policy = resolver.Policy(self.policy.source_origins, self.policy.redirect_origins, self.policy.max_source_bytes,
                                      self.policy.reviewed_source_bytes, 64, 30.0, allow_insecure_loopback=True)

    def test_real_transport_fetches_verifies_and_refuses(self) -> None:
        self.write(url=f"{self.base}/photo.png")
        receipt = self.resolve(resolver.UrllibTransport())
        self.assertEqual(receipt["assets"][0]["cache"], "fetched")
        self.assertEqual((self.out / "assets" / "photo.png").read_bytes(), self.data)
        self.out, self.cache = self.tmp / "s2", self.tmp / "c2"
        self.write(url=f"{self.base}/redirect.png")
        self.assertRefused("E-FETCH-REDIRECT", resolver.UrllibTransport())
        self.write(url=f"{self.base}/oversized.png")
        self.assertRefused("E-FETCH-OVERSIZE", resolver.UrllibTransport())

    def test_loopback_http_is_refused_without_the_test_only_policy(self) -> None:
        self.write(url=f"{self.base}/photo.png")
        with self.assertRaises(resolver.ResolveError) as caught:
            resolver.resolve(self.recipe, self.out, self.cache, resolver.load_policy(), resolver.UrllibTransport())
        self.assertEqual(caught.exception.code, "E-LOCK-URL")


if __name__ == "__main__":
    unittest.main()
