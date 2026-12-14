"""Builds the CAT-005 detached-signature conformance vectors deterministically.

Ed25519 signatures are deterministic (RFC 8032), so regenerating from the nonproduction test seeds
below yields byte-identical vectors. ``tests/test_catalog_signature.py`` fails if the committed
``tests/catalog-fixtures/signature/vectors.json`` drifts from this generator, and
``scripts/app-conformance.py`` replays the same file through ``ascii-library::verify_catalog`` in
``Astraive/asciiwall`` so both verifiers are held to one byte-exact answer.

Regenerate with ``python tests/_signature_vectors.py --write``.
"""
from __future__ import annotations

import base64
import copy
import hashlib
import json
from pathlib import Path
import sys
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _catalog_cases import canonical, load_corpus  # noqa: E402
from _support import ROOT, load_script  # noqa: E402

signature = load_script("catalog-signature.py")

VECTOR_DIR = ROOT / "tests" / "catalog-fixtures" / "signature"
TRUSTED_KEY_ID = "org.asciiwall.library.test-catalog-1"
UNTRUSTED_KEY_ID = "org.asciiwall.library.test-catalog-untrusted"
INSIDE_VALIDITY = "2026-11-20T12:00:00Z"
AFTER_EXPIRY = "2026-12-11T00:00:00Z"
BEFORE_PUBLICATION = "2026-11-10T23:59:59Z"


def _seed(label: str) -> bytes:
    """Nonproduction seeds derived from public labels: anyone can recompute them, so they can never be
    mistaken for custody keys."""
    return hashlib.sha256(f"asciiwall-library nonproduction catalog test key: {label}".encode("ascii")).digest()


TRUSTED_SEED = _seed(TRUSTED_KEY_ID)
UNTRUSTED_SEED = _seed(UNTRUSTED_KEY_ID)


def trusted_keys_document() -> dict[str, Any]:
    return {
        "trust_version": 1,
        "keys": [
            {
                "key_id": TRUSTED_KEY_ID,
                "public_key": signature.public_key(TRUSTED_SEED).hex(),
                "purpose": "catalog",
                "status": "nonproduction",
                "seed": TRUSTED_SEED.hex(),
                "note": "Nonproduction test key for CAT-005 vectors only. Its seed is public; it must never be trusted by a shipped client.",
            }
        ],
    }


def catalog_document() -> dict[str, Any]:
    base, _ = load_corpus("semantic")
    document = copy.deepcopy(base)
    document["catalog_id"] = "org.asciiwall.fixtures.signature"
    document["sequence"] = 7
    return document


def _sign(seed: bytes, message: bytes) -> bytes:
    return signature.sign_bytes(seed, message)


def _envelope(key_id: str, signature_text: str, **extra: Any) -> bytes:
    document: dict[str, Any] = {"scheme": "ed25519", "key_id": key_id, "signature": signature_text}
    document.update(extra)
    return (json.dumps(document, indent=2) + "\n").encode("utf-8")


def _b64(raw: bytes) -> str:
    return base64.b64encode(raw).decode("ascii")


def build_vectors() -> dict[str, Any]:
    document = catalog_document()
    catalog = canonical(document)
    domain = signature.DOMAIN_SEPARATOR
    good = _sign(TRUSTED_SEED, domain + catalog)
    good_text = _b64(good)
    good_envelope = signature.envelope_bytes(TRUSTED_KEY_ID, good)

    # Catalog-byte mutations that keep the original signature.
    one_byte = catalog.replace(b'"sequence": 7', b'"sequence": 8', 1)
    whitespace = catalog + b" "
    crlf = catalog.replace(b"\n", b"\r\n")
    reserialized = (json.dumps(document, separators=(",", ":"), ensure_ascii=False)).encode("utf-8")

    # Envelope mutations.
    s_value = int.from_bytes(good[32:], "little")
    non_canonical_s = good[:32] + int.to_bytes(s_value + signature.L, 32, "little")
    identity_r = bytes([1]) + bytes(31) + good[32:]
    alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/"
    assert good_text.endswith("==") and alphabet.index(good_text[-3]) & 0x0F == 0
    trailing_bits = good_text[:-3] + alphabet[alphabet.index(good_text[-3]) | 1] + "=="  # non-zero padding bits
    semantic_bad = copy.deepcopy(document)
    semantic_bad["expires_at"] = "2026-11-01T00:00:00Z"
    semantic_bad_bytes = canonical(semantic_bad)

    vectors: list[dict[str, Any]] = []

    def add(name: str, catalog_bytes: bytes, envelope: bytes, expect: str, location: str | None = None,
            purpose: str = "", **context: Any) -> None:
        vector: dict[str, Any] = {"name": name, "purpose": purpose}
        if "catalog_pad_to" in context:
            vector["catalog_pad_to"] = context.pop("catalog_pad_to")
        vector["catalog_hex"] = catalog_bytes.hex()
        vector["envelope_hex"] = envelope.hex()
        vector.update(context)
        vector["expect"] = expect
        if location is not None:
            vector["location"] = location
        vectors.append(vector)

    add("valid-exact-bytes", catalog, good_envelope, "accept", purpose="exact published bytes verify",
        now=INSIDE_VALIDITY, freshness="fresh", remote_install=True)
    add("valid-envelope-whitespace-and-order", catalog,
        (json.dumps({"signature": good_text, "scheme": "ed25519", "key_id": TRUSTED_KEY_ID}) + "\n").encode(),
        "accept", purpose="the envelope is parsed JSON; only the catalog bytes are exact")
    add("expired-still-verifies", catalog, good_envelope, "accept",
        purpose="expired metadata stays browsable with a warning but blocks new remote installs",
        now=AFTER_EXPIRY, freshness="expired", remote_install=False)
    add("not-yet-published", catalog, good_envelope, "accept",
        purpose="a forward-dated catalog verifies but is not fresh",
        now=BEFORE_PUBLICATION, freshness="not-yet-published", remote_install=False)
    add("same-sequence-accepted", catalog, good_envelope, "accept",
        purpose="re-reading the highest accepted sequence is not a rollback", accepted_sequence=7)
    add("rollback-lower-sequence", catalog, good_envelope, "rollback", "$.sequence",
        purpose="a validly signed older catalog is a rollback once sequence 8 was accepted", accepted_sequence=8)
    add("one-byte-change", one_byte, good_envelope, "signature_invalid", "$.signature",
        purpose="changing one byte of the catalog breaks the signature")
    add("trailing-whitespace", whitespace, good_envelope, "signature_invalid", "$.signature",
        purpose="semantically equal JSON with one extra space is different bytes")
    add("crlf-line-endings", crlf, good_envelope, "signature_invalid", "$.signature",
        purpose="line-ending conversion changes the signed bytes")
    add("reserialized-json", reserialized, good_envelope, "signature_invalid", "$.signature",
        purpose="verifiers never reserialize JSON before checking")
    add("wrong-domain-version", catalog,
        signature.envelope_bytes(TRUSTED_KEY_ID, _sign(TRUSTED_SEED, b"asciiwall-catalog-v2\x00" + catalog)),
        "signature_invalid", "$.signature", purpose="a different domain separator does not verify")
    add("domain-missing-zero-byte", catalog,
        signature.envelope_bytes(TRUSTED_KEY_ID, _sign(TRUSTED_SEED, b"asciiwall-catalog-v1" + catalog)),
        "signature_invalid", "$.signature", purpose="the zero byte after the prefix is part of the message")
    add("no-domain-separator", catalog,
        signature.envelope_bytes(TRUSTED_KEY_ID, _sign(TRUSTED_SEED, catalog)),
        "signature_invalid", "$.signature", purpose="bare catalog bytes are not the signed message")
    add("signed-by-other-key", catalog,
        signature.envelope_bytes(TRUSTED_KEY_ID, _sign(UNTRUSTED_SEED, domain + catalog)),
        "signature_invalid", "$.signature", purpose="a key cannot borrow a trusted key_id")
    add("unknown-key-id", catalog, _envelope(UNTRUSTED_KEY_ID, good_text), "unknown_key", "$.key_id",
        purpose="keys come from the out-of-band trust file, never from the envelope")
    add("key-id-uppercase", catalog, _envelope("Org.Asciiwall.Test", good_text), "invalid_key_id", "$.key_id",
        purpose="key_id is lowercase [a-z0-9._-]")
    add("key-id-empty", catalog, _envelope("", good_text), "invalid_key_id", "$.key_id",
        purpose="key_id needs at least one byte")
    add("key-id-65-bytes", catalog, _envelope("k" * 65, good_text), "invalid_key_id", "$.key_id",
        purpose="key_id is at most 64 bytes")
    add("scheme-not-ed25519", catalog, _envelope(TRUSTED_KEY_ID, good_text).replace(b'"ed25519"', b'"Ed25519"'),
        "unsupported_scheme", "$.scheme", purpose="the scheme is the fixed lowercase string ed25519")
    add("base64-invalid-character", catalog, _envelope(TRUSTED_KEY_ID, "!" + good_text[1:]),
        "signature_encoding", "$.signature", purpose="malformed Base64 rejects")
    add("base64-unpadded", catalog, _envelope(TRUSTED_KEY_ID, good_text.rstrip("=")),
        "signature_encoding", "$.signature", purpose="only canonical padded standard Base64 is accepted")
    add("base64-url-alphabet", catalog, _envelope(TRUSTED_KEY_ID, "-" + good_text[1:]),
        "signature_encoding", "$.signature", purpose="the URL-safe alphabet is not standard Base64")
    add("base64-non-zero-padding-bits", catalog, _envelope(TRUSTED_KEY_ID, trailing_bits),
        "signature_encoding", "$.signature", purpose="non-canonical trailing bits reject")
    add("signature-63-bytes", catalog, _envelope(TRUSTED_KEY_ID, _b64(good[:63])), "signature_length",
        "$.signature", purpose="a signature is exactly 64 bytes")
    add("signature-65-bytes", catalog, _envelope(TRUSTED_KEY_ID, _b64(good + b"\x00")), "signature_length",
        "$.signature", purpose="a signature is exactly 64 bytes")
    add("signature-text-too-long", catalog, _envelope(TRUSTED_KEY_ID, good_text + "A" * 12), "signature_length",
        "$.signature", purpose="far-too-long signature text rejects before decoding")
    add("non-canonical-s", catalog, signature.envelope_bytes(TRUSTED_KEY_ID, non_canonical_s),
        "signature_invalid", "$.signature", purpose="strict verification rejects S >= L (malleability)")
    add("small-order-r", catalog, signature.envelope_bytes(TRUSTED_KEY_ID, identity_r),
        "signature_invalid", "$.signature", purpose="strict verification rejects a small-order R")
    add("envelope-unknown-field", catalog, _envelope(TRUSTED_KEY_ID, good_text, comment="x"),
        "envelope_malformed", "$", purpose="the envelope is closed")
    add("envelope-duplicate-field", catalog,
        good_envelope.replace(b'  "scheme": "ed25519",', b'  "scheme": "ed25519",\n  "scheme": "ed25519",', 1),
        "envelope_malformed", "$", purpose="duplicate envelope fields reject")
    add("envelope-missing-field", catalog,
        (json.dumps({"scheme": "ed25519", "key_id": TRUSTED_KEY_ID}) + "\n").encode(),
        "envelope_malformed", "$", purpose="all three envelope fields are required")
    add("envelope-not-json", catalog, b"ed25519 " + good_text.encode() + b"\n", "envelope_malformed", "$",
        purpose="the envelope is a JSON object")
    add("envelope-non-string-field", catalog,
        (json.dumps({"scheme": "ed25519", "key_id": TRUSTED_KEY_ID, "signature": 7}) + "\n").encode(),
        "envelope_malformed", "$", purpose="envelope fields are strings")
    add("envelope-over-1024-bytes", catalog, good_envelope.rstrip(b"\n") + b" " * (1025 - len(good_envelope)) + b"\n",
        "envelope_too_large", "$", purpose="the envelope is bounded before parsing")
    add("signed-but-semantically-invalid", semantic_bad_bytes,
        signature.envelope_bytes(TRUSTED_KEY_ID, _sign(TRUSTED_SEED, domain + semantic_bad_bytes)),
        "timestamp_order", "$.expires_at",
        purpose="a valid signature is not semantic validity: parsing and semantics still run after it")
    add("catalog-over-16-mib", b"", good_envelope, "catalog_too_large", "$",
        purpose="the catalog byte bound runs before any signature work",
        catalog_pad_to=16 * 1024 * 1024 + 1)

    for vector in vectors:
        if vector["name"] == "envelope-over-1024-bytes":
            assert len(bytes.fromhex(vector["envelope_hex"])) == 1025, len(bytes.fromhex(vector["envelope_hex"]))

    return {
        "description": (
            "CAT-005 exact-byte detached signature vectors. Message = ASCII 'asciiwall-catalog-v1' + one zero byte "
            "+ the exact catalog bytes. catalog_hex/envelope_hex are the exact bytes; catalog_pad_to (when present) "
            "means the catalog is catalog_hex followed by ASCII spaces up to that many bytes. Keys come from "
            "trusted-keys.json (nonproduction, public seeds). 'expect' is 'accept' or the stable ascii-library "
            "ErrorCode string, with 'location' its JSON path. accepted_sequence feeds rollback detection; now, "
            "freshness and remote_install label expiry. Generated by tests/_signature_vectors.py; replayed against "
            "the application by scripts/app-conformance.py."
        ),
        "domain_separator_hex": domain.hex(),
        "trusted_keys": "trusted-keys.json",
        "vectors": vectors,
    }


def rendered() -> dict[str, bytes]:
    return {
        "vectors.json": (json.dumps(build_vectors(), indent=1) + "\n").encode("ascii"),
        "trusted-keys.json": (json.dumps(trusted_keys_document(), indent=2) + "\n").encode("ascii"),
    }


def vector_catalog_bytes(vector: dict[str, Any]) -> bytes:
    raw = bytes.fromhex(vector["catalog_hex"])
    if "catalog_pad_to" in vector:
        raw += b" " * (vector["catalog_pad_to"] - len(raw))
    return raw


if __name__ == "__main__":
    if sys.argv[1:] != ["--write"]:
        print("usage: python tests/_signature_vectors.py --write", file=sys.stderr)
        raise SystemExit(2)
    VECTOR_DIR.mkdir(parents=True, exist_ok=True)
    for name, data in rendered().items():
        (VECTOR_DIR / name).write_bytes(data)
        print(f"wrote {VECTOR_DIR / name} ({len(data)} bytes)")
