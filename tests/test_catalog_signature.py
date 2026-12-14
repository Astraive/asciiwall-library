"""CAT-005: exact-byte detached catalog signatures, strict Ed25519 and shared conformance vectors."""
from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from _support import ROOT, load_script
import _signature_vectors as generator

signature = load_script("catalog-signature.py")
validate_catalog = load_script("validate-catalog.py")
VECTORS = ROOT / "tests" / "catalog-fixtures" / "signature"

# RFC 8032 section 7.1, TEST 1..3 (secret seed, public key, message, signature).
RFC8032 = [
    (
        "9d61b19deffd5a60ba844af492ec2cc44449c5697b326919703bac031cae7f60",
        "d75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a",
        "",
        "e5564300c360ac729086e2cc806e828a84877f1eb8e5d974d873e065224901555fb8821590a33bacc61e39701cf9b46bd25bf5f0595bbe24655141438e7a100b",
    ),
    (
        "4ccd089b28ff96da9db6c346ec114e0f5b8a319f35aba624da8cf6ed4fb8a6fb",
        "3d4017c3e843895a92b70aa74d1b7ebc9c982ccf2ec4968cc0cd55f12af4660c",
        "72",
        "92a009a9f0d4cab8720e820b5f642540a2b27b5416503f8fb3762223ebdb69da085ac1e43e15996e458f3613d0f11d8c387b2eaeb4302aeeb00d291612bb0c00",
    ),
    (
        "c5aa8df43f9f837bedb7442f31dcb7b166d38535076f094b85ce3a2e0b4458f7",
        "fc51cd8e6218a1a38da47ed00230f0580816ed13ba3303ac5deb911548908025",
        "af82",
        "6291d657deec24024827e69c3abe01a30ce548a284743a445e3680d7db5ac3ac18ff9b538d16f290ae67f760984dc6594a7c15e9716ed28dc027beceea1ec40a",
    ),
]


class Ed25519Tests(unittest.TestCase):
    def test_rfc8032_vectors_sign_and_verify(self) -> None:
        for seed, public, message, expected in RFC8032:
            with self.subTest(public=public[:8]):
                self.assertEqual(signature.public_key(bytes.fromhex(seed)).hex(), public)
                produced = signature.sign_bytes(bytes.fromhex(seed), bytes.fromhex(message))
                self.assertEqual(produced.hex(), expected)
                self.assertTrue(signature.verify_strict(bytes.fromhex(public), bytes.fromhex(message), produced))
                self.assertFalse(signature.verify_strict(bytes.fromhex(public), bytes.fromhex(message) + b"x", produced))

    def test_small_order_and_non_canonical_keys_are_weak(self) -> None:
        identity = bytes([1]) + bytes(31)
        self.assertTrue(signature.is_weak_key(identity))
        self.assertTrue(signature.is_weak_key(b"\xff" * 32))  # y >= p is not a canonical encoding
        self.assertFalse(signature.is_weak_key(bytes.fromhex(RFC8032[0][1])))


class VectorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.document = json.loads((VECTORS / "vectors.json").read_text(encoding="utf-8"))
        cls.trusted = signature.load_trusted_keys(VECTORS / "trusted-keys.json")

    def test_committed_vectors_match_the_deterministic_generator(self) -> None:
        for name, data in generator.rendered().items():
            with self.subTest(file=name):
                self.assertEqual((VECTORS / name).read_bytes(), data, f"regenerate with python tests/_signature_vectors.py --write")

    def test_vectors_cover_every_required_rejection(self) -> None:
        names = {vector["name"] for vector in self.document["vectors"]}
        expects = {vector["expect"] for vector in self.document["vectors"]}
        for required in ("one-byte-change", "trailing-whitespace", "wrong-domain-version", "unknown-key-id",
                         "base64-invalid-character", "signature-63-bytes", "envelope-unknown-field",
                         "expired-still-verifies", "rollback-lower-sequence"):
            self.assertIn(required, names)
        self.assertLessEqual({"accept", "signature_invalid", "unknown_key", "invalid_key_id", "signature_encoding",
                              "signature_length", "envelope_malformed", "envelope_too_large", "unsupported_scheme",
                              "rollback", "catalog_too_large"}, expects)
        self.assertEqual(bytes.fromhex(self.document["domain_separator_hex"]), b"asciiwall-catalog-v1\x00")

    def test_every_vector_gives_its_expected_result(self) -> None:
        for vector in self.document["vectors"]:
            with self.subTest(vector=vector["name"]):
                now = validate_catalog.parse_utc(vector["now"]) if "now" in vector else None
                result = validate_catalog.validate_bytes(
                    generator.vector_catalog_bytes(vector),
                    policy="structural",
                    envelope=bytes.fromhex(vector["envelope_hex"]),
                    trusted_keys=self.trusted,
                    accepted_sequence=vector.get("accepted_sequence"),
                    now=now,
                )
                if vector["expect"] == "accept":
                    self.assertTrue(result.ok, result.diagnostics)
                    self.assertEqual(result.key_id, generator.TRUSTED_KEY_ID)
                    if "freshness" in vector:
                        self.assertEqual(result.freshness, vector["freshness"])
                        self.assertEqual(result.freshness == "fresh", vector["remote_install"])
                else:
                    self.assertEqual([d.as_tuple() for d in result.diagnostics][:1],
                                     [(vector["expect"], vector["location"])])

    def test_only_the_exact_bytes_verify(self) -> None:
        accepted = [v for v in self.document["vectors"] if v["expect"] == "accept"]
        catalogs = {v["catalog_hex"] for v in accepted}
        self.assertEqual(len(catalogs), 1, "every accepting vector signs the same exact bytes")


class TrustFileTests(unittest.TestCase):
    def _trust(self, records: list[dict[str, object]]) -> Path:
        handle = tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8")
        with handle:
            json.dump({"trust_version": 1, "keys": records}, handle)
        self.addCleanup(Path(handle.name).unlink)
        return Path(handle.name)

    def _record(self, **override: object) -> dict[str, object]:
        record: dict[str, object] = {
            "key_id": "org.asciiwall.library.test-x",
            "public_key": signature.public_key(generator.TRUSTED_SEED).hex(),
            "purpose": "catalog",
            "status": "nonproduction",
        }
        record.update(override)
        return record

    def assertTrustError(self, records: list[dict[str, object]], location: str) -> None:
        with self.assertRaises(signature.SignatureError) as caught:
            signature.load_trusted_keys(self._trust(records))
        self.assertEqual((caught.exception.code, caught.exception.location), ("invalid_trust_key", location))

    def test_weak_and_malformed_keys_are_refused(self) -> None:
        self.assertTrustError([self._record(public_key="01" + "00" * 31)], "$.keys[0].public_key")
        self.assertTrustError([self._record(public_key="AB" * 32)], "$.keys[0].public_key")
        self.assertTrustError([self._record(), self._record()], "$.keys[1].key_id")
        self.assertTrustError([self._record(extra=1)], "$.keys[0]")
        self.assertTrustError([self._record(purpose="package")], "$.keys[0]")

    def test_production_keys_never_publish_seeds_and_never_sign_here(self) -> None:
        self.assertTrustError([self._record(status="production", seed=generator.TRUSTED_SEED.hex())], "$.keys[0].seed")
        self.assertTrustError([self._record(seed=generator.UNTRUSTED_SEED.hex())], "$.keys[0].seed")
        production = signature.load_trusted_keys(self._trust([self._record(status="production")]))
        with self.assertRaises(signature.SignatureError) as caught:
            signature.sign_catalog(b"{}", production["org.asciiwall.library.test-x"])
        self.assertEqual(caught.exception.code, "signing_refused")

    def test_cli_round_trip_and_tamper_detection(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            catalog = Path(tmp) / "catalog.json"
            sig = Path(tmp) / "catalog.sig"
            catalog.write_bytes(bytes.fromhex(json.loads((VECTORS / "vectors.json").read_text())["vectors"][0]["catalog_hex"]))
            script = str(ROOT / "scripts" / "catalog-signature.py")
            keys = str(VECTORS / "trusted-keys.json")
            run = lambda *args: subprocess.run([sys.executable, script, *args], capture_output=True, text=True)
            self.assertEqual(run("sign-test", str(catalog), "--trusted-keys", keys, "--key-id",
                                 generator.TRUSTED_KEY_ID, "--out", str(sig)).returncode, 0)
            self.assertEqual(run("verify", str(catalog), str(sig), "--trusted-keys", keys).returncode, 0)
            checked = subprocess.run([sys.executable, str(ROOT / "scripts" / "validate-catalog.py"), str(catalog),
                                      "--signature", str(sig), "--trusted-keys", keys, "--now", "2026-12-12T00:00:00Z"],
                                     capture_output=True, text=True)
            self.assertEqual(checked.returncode, 0, checked.stderr)
            self.assertIn("new remote installs blocked", checked.stdout)
            catalog.write_bytes(catalog.read_bytes() + b"\n")
            tampered = run("verify", str(catalog), str(sig), "--trusted-keys", keys)
            self.assertEqual(tampered.returncode, 1)
            self.assertIn("signature_invalid", tampered.stderr)


if __name__ == "__main__":
    unittest.main()
