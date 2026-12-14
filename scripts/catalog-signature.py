#!/usr/bin/env python3
"""Exact-byte detached catalog signatures (CAT-005): strict Ed25519 over a domain-separated message.

Profile (``docs/signing-profile.md``):

* the signed message is ASCII ``asciiwall-catalog-v1`` followed by one zero byte, then the exact
  catalog bytes as published; JSON is never parsed, normalized or re-serialized before checking;
* the detached envelope ``catalog.sig`` is a closed JSON object of at most 1024 bytes with exactly
  ``scheme`` (fixed ``ed25519``), ``key_id`` (1..64 bytes of ``[a-z0-9._-]``) and ``signature``
  (canonical padded standard Base64 of exactly 64 bytes); unknown or duplicate fields reject;
* trusted public keys come from a trust file supplied out of band, never from the catalog itself;
* verification is strict: canonical point encodings, no small-order public key or ``R``, ``S`` below
  the group order, and the cofactorless equation ``encode([S]B - [k]A) == R``. This matches the
  ``verify_strict`` behaviour of the application verifier (``ascii-library::verify_catalog``).

Check order mirrors the application so both sides return the same error code for the same input:
catalog byte bound, envelope fields, signature decoding, trusted key lookup, signature, and only then
(in ``validate-catalog.py``) UTF-8/JSON parsing and semantic validation.

Signing exists for nonproduction test vectors and for the future trusted release job; this script
refuses to sign with any key whose trust record is not marked ``nonproduction``. Production key
custody is ``LREL-001``. This module is stdlib only and executes nothing.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
from pathlib import Path
import re
import sys

DOMAIN_SEPARATOR = b"asciiwall-catalog-v1\x00"
SCHEME = "ed25519"
SIGNATURE_BYTES = 64
SIGNATURE_BASE64_BYTES = 88
MAX_ENVELOPE_BYTES = 1024
MAX_KEY_ID_BYTES = 64
MAX_CATALOG_BYTES = 16 * 1024 * 1024
MAX_TRUST_FILE_BYTES = 64 * 1024
MAX_TRUSTED_KEYS = 64
KEY_ID = re.compile(r"^[a-z0-9._-]{1,64}$")
HEX64 = re.compile(r"^[0-9a-f]{64}$")

# --- Ed25519 (RFC 8032) arithmetic -----------------------------------------------------------

P = 2**255 - 19
L = 2**252 + 27742317777372353535851937790883648493
D = (-121665 * pow(121666, P - 2, P)) % P
SQRT_M1 = pow(2, (P - 1) // 4, P)
_BY = (4 * pow(5, P - 2, P)) % P


def _recover_x(y: int, sign: int) -> int | None:
    if y >= P:
        return None
    x2 = (y * y - 1) * pow(D * y * y + 1, P - 2, P) % P
    if x2 == 0:
        return None if sign else 0
    x = pow(x2, (P + 3) // 8, P)
    if (x * x - x2) % P:
        x = x * SQRT_M1 % P
    if (x * x - x2) % P:
        return None
    if (x & 1) != sign:
        x = P - x
    return x


_BX = _recover_x(_BY, 0)
BASE = (_BX, _BY, 1, _BX * _BY % P)
IDENTITY = (0, 1, 1, 0)


def _add(a: tuple[int, int, int, int], b: tuple[int, int, int, int]) -> tuple[int, int, int, int]:
    x1, y1, z1, t1 = a
    x2, y2, z2, t2 = b
    aa = (y1 - x1) * (y2 - x2) % P
    bb = (y1 + x1) * (y2 + x2) % P
    cc = 2 * t1 * t2 * D % P
    dd = 2 * z1 * z2 % P
    e, f, g, h = bb - aa, dd - cc, dd + cc, bb + aa
    return (e * f % P, g * h % P, f * g % P, e * h % P)


def _mul(scalar: int, point: tuple[int, int, int, int]) -> tuple[int, int, int, int]:
    result = IDENTITY
    while scalar > 0:
        if scalar & 1:
            result = _add(result, point)
        point = _add(point, point)
        scalar >>= 1
    return result


def _neg(point: tuple[int, int, int, int]) -> tuple[int, int, int, int]:
    x, y, z, t = point
    return ((-x) % P, y, z, (-t) % P)


def _encode(point: tuple[int, int, int, int]) -> bytes:
    x, y, z, _ = point
    zi = pow(z, P - 2, P)
    x, y = x * zi % P, y * zi % P
    return int.to_bytes(y | ((x & 1) << 255), 32, "little")


def _decode(data: bytes) -> tuple[int, int, int, int] | None:
    """Decodes a canonical point encoding; non-canonical ``y >= p`` or ``x = 0`` with sign fails."""
    if len(data) != 32:
        return None
    value = int.from_bytes(data, "little")
    sign, y = value >> 255, value & ((1 << 255) - 1)
    x = _recover_x(y, sign)
    if x is None:
        return None
    return (x, y, 1, x * y % P)


def _is_identity(point: tuple[int, int, int, int]) -> bool:
    x, y, z, _ = point
    return x % P == 0 and (y - z) % P == 0


def _small_order(point: tuple[int, int, int, int]) -> bool:
    return _is_identity(_mul(8, point))


def _hash_int(*parts: bytes) -> int:
    return int.from_bytes(hashlib.sha512(b"".join(parts)).digest(), "little")


def _expand_seed(seed: bytes) -> tuple[int, bytes]:
    if len(seed) != 32:
        raise ValueError("Ed25519 seeds are 32 bytes")
    digest = hashlib.sha512(seed).digest()
    scalar = int.from_bytes(digest[:32], "little")
    scalar &= (1 << 254) - 8
    scalar |= 1 << 254
    return scalar, digest[32:]


def public_key(seed: bytes) -> bytes:
    scalar, _ = _expand_seed(seed)
    return _encode(_mul(scalar, BASE))


def sign_bytes(seed: bytes, message: bytes) -> bytes:
    scalar, prefix = _expand_seed(seed)
    public = _encode(_mul(scalar, BASE))
    r = _hash_int(prefix, message) % L
    encoded_r = _encode(_mul(r, BASE))
    k = _hash_int(encoded_r, public, message) % L
    return encoded_r + int.to_bytes((r + k * scalar) % L, 32, "little")


def verify_strict(public: bytes, message: bytes, signature: bytes) -> bool:
    """Strict Ed25519: canonical encodings, no small-order A or R, S < L, cofactorless equation."""
    if len(public) != 32 or len(signature) != SIGNATURE_BYTES:
        return False
    point_a = _decode(public)
    encoded_r = signature[:32]
    point_r = _decode(encoded_r)
    s = int.from_bytes(signature[32:], "little")
    if point_a is None or point_r is None or s >= L:
        return False
    if _small_order(point_a) or _small_order(point_r):
        return False
    k = _hash_int(encoded_r, public, message) % L
    return _encode(_add(_mul(s, BASE), _neg(_mul(k, point_a)))) == encoded_r


def is_weak_key(public: bytes) -> bool:
    point = _decode(public)
    return point is None or _small_order(point)


# --- Envelope and trust ------------------------------------------------------------------------


class SignatureError(Exception):
    """A verification failure with a stable code (aligned with ``ascii-library`` ``ErrorCode``)."""

    def __init__(self, code: str, location: str, message: str) -> None:
        super().__init__(f"{code} at {location}: {message}")
        self.code = code
        self.location = location
        self.message = message


def _strict_object(raw: bytes) -> object:
    def unique(pairs: list[tuple[str, object]]) -> dict[str, object]:
        result: dict[str, object] = {}
        for key, value in pairs:
            if key in result:
                raise ValueError(f"duplicate key {key!r}")
            result[key] = value
        return result

    return json.loads(raw.decode("utf-8"), object_pairs_hook=unique)


def _validate_key_id(key_id: object) -> str:
    if not isinstance(key_id, str) or not KEY_ID.fullmatch(key_id):
        raise SignatureError("invalid_key_id", "$.key_id", "key_id must be 1..=64 bytes of [a-z0-9._-]")
    return key_id


def parse_envelope(raw: bytes) -> dict[str, str]:
    """Parses ``catalog.sig`` with strict byte and field limits; no cryptography runs here."""
    if len(raw) > MAX_ENVELOPE_BYTES:
        raise SignatureError("envelope_too_large", "$", "envelope exceeds its byte limit")
    try:
        value = _strict_object(raw)
    except (UnicodeError, ValueError):
        value = None
    if (
        not isinstance(value, dict)
        or set(value) != {"scheme", "key_id", "signature"}
        or not all(isinstance(item, str) for item in value.values())
    ):
        raise SignatureError(
            "envelope_malformed", "$", "envelope is not a closed JSON object with unique known fields"
        )
    if value["scheme"] != SCHEME:
        raise SignatureError("unsupported_scheme", "$.scheme", "only the ed25519 scheme is supported")
    _validate_key_id(value["key_id"])
    if len(value["signature"]) > SIGNATURE_BASE64_BYTES + 8:
        raise SignatureError(
            "signature_length", "$.signature", "signature text is far longer than a 64-byte signature"
        )
    return value


def decode_signature(text: str) -> bytes:
    try:
        raw = base64.b64decode(text.encode("ascii"), validate=True)
    except (ValueError, UnicodeError):
        raw = None
    if raw is None or base64.b64encode(raw).decode("ascii") != text:
        raise SignatureError("signature_encoding", "$.signature", "signature is not canonical padded Base64")
    if len(raw) != SIGNATURE_BYTES:
        raise SignatureError("signature_length", "$.signature", "signature must decode to exactly 64 bytes")
    return raw


def load_trusted_keys(path: Path) -> dict[str, dict[str, object]]:
    """Loads an out-of-band trust file: ``{"trust_version": 1, "keys": [{key_id, public_key, ...}]}``.

    Each key carries ``public_key`` (64 lowercase hex), ``purpose`` (``catalog``) and ``status``
    (``nonproduction`` for test keys, ``production`` only through ``LREL-001`` custody review).
    """
    raw = path.read_bytes()
    if len(raw) > MAX_TRUST_FILE_BYTES:
        raise SignatureError("invalid_trust_key", "$", "trust file exceeds its byte limit")
    try:
        document = _strict_object(raw)
    except (UnicodeError, ValueError) as exc:
        raise SignatureError("invalid_trust_key", "$", f"trust file is not strict JSON ({exc})") from None
    if not isinstance(document, dict) or set(document) != {"trust_version", "keys"} or document["trust_version"] != 1:
        raise SignatureError("invalid_trust_key", "$", "trust file must be {trust_version: 1, keys: [...]}")
    keys = document["keys"]
    if not isinstance(keys, list) or not 1 <= len(keys) <= MAX_TRUSTED_KEYS:
        raise SignatureError("invalid_trust_key", "$.keys", f"keys must hold 1..{MAX_TRUSTED_KEYS} records")
    trusted: dict[str, dict[str, object]] = {}
    for index, record in enumerate(keys):
        where = f"$.keys[{index}]"
        allowed = {"key_id", "public_key", "purpose", "status", "note", "seed"}
        if not isinstance(record, dict) or set(record) - allowed or {"key_id", "public_key", "purpose", "status"} - set(record):
            raise SignatureError("invalid_trust_key", where, "key record fields are not the closed set")
        key_id = _validate_key_id(record["key_id"])
        if key_id in trusted:
            raise SignatureError("invalid_trust_key", f"{where}.key_id", "duplicate key_id")
        public_hex = record["public_key"]
        if not isinstance(public_hex, str) or not HEX64.fullmatch(public_hex):
            raise SignatureError("invalid_trust_key", f"{where}.public_key", "public_key must be 64 lowercase hex")
        public = bytes.fromhex(public_hex)
        if is_weak_key(public):
            raise SignatureError(
                "invalid_trust_key", f"{where}.public_key", "public key is not a canonical, non-small-order point"
            )
        if record["purpose"] != "catalog" or record["status"] not in {"nonproduction", "production"}:
            raise SignatureError("invalid_trust_key", where, "purpose must be catalog; status nonproduction|production")
        if "seed" in record:
            seed = record["seed"]
            if record["status"] != "nonproduction":
                raise SignatureError("invalid_trust_key", f"{where}.seed", "only nonproduction test keys may publish a seed")
            if not isinstance(seed, str) or not HEX64.fullmatch(seed) or public_key(bytes.fromhex(seed)) != public:
                raise SignatureError("invalid_trust_key", f"{where}.seed", "seed does not derive the public key")
        trusted[key_id] = {"public": public, **record}
    return trusted


def verify(catalog_bytes: bytes, envelope_bytes: bytes, trusted: dict[str, dict[str, object]]) -> str:
    """Verifies exact catalog bytes against a detached envelope; returns the verifying key_id."""
    if len(catalog_bytes) > MAX_CATALOG_BYTES:
        raise SignatureError("catalog_too_large", "$", "catalog exceeds 16 MiB")
    envelope = parse_envelope(envelope_bytes)
    signature = decode_signature(envelope["signature"])
    key = trusted.get(envelope["key_id"])
    if key is None:
        raise SignatureError("unknown_key", "$.key_id", "key_id is not in the trust store")
    if not verify_strict(key["public"], DOMAIN_SEPARATOR + catalog_bytes, signature):
        raise SignatureError("signature_invalid", "$.signature", "signature does not match the exact signed bytes")
    return envelope["key_id"]


def envelope_bytes(key_id: str, signature: bytes) -> bytes:
    """Canonical envelope serialization (fixed field order, LF-terminated)."""
    document = {"scheme": SCHEME, "key_id": _validate_key_id(key_id), "signature": base64.b64encode(signature).decode("ascii")}
    return (json.dumps(document, indent=2) + "\n").encode("ascii")


def sign_catalog(catalog_bytes: bytes, key: dict[str, object]) -> bytes:
    """Signs exact catalog bytes with a nonproduction test key and returns envelope bytes."""
    if key.get("status") != "nonproduction" or not isinstance(key.get("seed"), str):
        raise SignatureError(
            "signing_refused", "$", "only nonproduction test keys sign here; production custody is LREL-001"
        )
    if len(catalog_bytes) > MAX_CATALOG_BYTES:
        raise SignatureError("catalog_too_large", "$", "catalog exceeds 16 MiB")
    signature = sign_bytes(bytes.fromhex(key["seed"]), DOMAIN_SEPARATOR + catalog_bytes)
    return envelope_bytes(str(key["key_id"]), signature)


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    check = sub.add_parser("verify", help="verify catalog bytes against a detached envelope")
    check.add_argument("catalog", type=Path)
    check.add_argument("envelope", type=Path)
    check.add_argument("--trusted-keys", type=Path, required=True)
    test_sign = sub.add_parser("sign-test", help="sign with a nonproduction test key (vectors only)")
    test_sign.add_argument("catalog", type=Path)
    test_sign.add_argument("--trusted-keys", type=Path, required=True)
    test_sign.add_argument("--key-id", required=True)
    test_sign.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        trusted = load_trusted_keys(args.trusted_keys)
        if args.command == "verify":
            catalog = args.catalog.read_bytes()[: MAX_CATALOG_BYTES + 1]
            key_id = verify(catalog, args.envelope.read_bytes()[: MAX_ENVELOPE_BYTES + 1], trusted)
            print(f"PASS: signature verified with trusted key {key_id} over the exact catalog bytes")
            return 0
        key = trusted.get(args.key_id)
        if key is None:
            raise SignatureError("unknown_key", "$.key_id", "key_id is not in the trust file")
        args.out.write_bytes(sign_catalog(args.catalog.read_bytes(), key))
        print(f"PASS: wrote nonproduction test signature {args.out}")
        return 0
    except SignatureError as exc:
        print(f"FAIL {exc.code} at {exc.location}: {exc.message}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
