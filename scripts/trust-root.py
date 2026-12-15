#!/usr/bin/env python3
"""Authenticated catalog trust roots, key rotation, revocation and backup drills (LREL-003).

This is the library-side producer and verifier for the application's trust-root contract
(``ascii_library::trust_root`` in ``Astraive/asciiwall``, SEC-008). Both sides give the same answer
(same stable error code) for the same bytes; ``scripts/app-conformance.py --rotation`` replays the
cases through ``TrustRoot::load_pinned``, ``TrustRoot::verify_rotation`` and
``verify_catalog_with_root`` to prove it.

Contract summary (see ``docs/key-management-runbook.md``):

* A trust root is a closed JSON document (``trust_root_version`` ``1.0``) naming a namespace
  (``org.asciiwall.production`` or ``org.asciiwall.nonproduction.<name>``), a version starting at 1,
  a validity window of at most 400 days, the catalog IDs it trusts, offline ``root_keys`` with a
  ``root_threshold``, online ``catalog_keys``, ``revoked_key_ids`` and ``allowed_origins``. A key ID
  and a public key appear once, in one role; a revoked key is never still listed.
* Root signatures are ``{"signatures": [envelope...]}`` over ``asciiwall-trust-root-v1\\0 || bytes``.
  A pinned root needs a threshold of its own root keys. A successor must keep the namespace, take
  exactly the next version and be approved by a threshold of the *current* root's keys **and** a
  threshold of its *own* root keys; keys the successor revokes count toward neither. An expired
  current root can still approve its successor, so long-offline clients recover.
* Catalogs are verified with the root's catalog keys only (root keys sign roots, catalog keys sign
  catalogs), the catalog ID must be trusted, a sequence below the accepted one is ``rollback``, other
  bytes at an accepted sequence are ``sequence_reuse``, the catalog lifetime is at most 31 days and
  every download URL must sit under an allowed origin and never name executable code.
* Structural catalog diagnostics keep the library's finer codes; where the application reports a
  coarser one (an unknown field is ``json_malformed`` to its closed serde types), the case records
  it as ``app``, exactly like the CAT-001 corpus.
* A catalog can never introduce a key: the catalog schema is closed, and a root signed only by a
  key it introduces (or by a catalog key) is rejected.

Commands::

    trust-root.py drill --work DIR --local-root DIR --receipt FILE [--deterministic]
    trust-root.py check-cases tests/catalog-fixtures/rotation/cases.json
    trust-root.py split --seed-file F --threshold 2 --shares 3 --out DIR      (nonproduction only)
    trust-root.py restore SHARE... --out FILE

Signing here is restricted to ``org.asciiwall.nonproduction.*`` namespaces and freshly generated or
fixture keys. Production keys are generated and held offline by the custodians named in the runbook;
this script never sees them. Stdlib only; nothing is fetched or executed.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import secrets
import sys
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
TRUST_ROOT_DOMAIN_SEPARATOR = b"asciiwall-trust-root-v1\x00"
TRUST_ROOT_FORMAT_VERSION = "1.0"
PRODUCTION_NAMESPACE = "org.asciiwall.production"
NONPRODUCTION_PREFIX = "org.asciiwall.nonproduction."
MAX_TRUST_ROOT_BYTES = 64 * 1024
MAX_ROOT_SIGNATURES_BYTES = 16 * 1024
MAX_ROOT_SIGNATURES = 16
MAX_KEYS_PER_ROLE = 16
MAX_REVOKED_KEYS = 256
MAX_ALLOWED_ORIGINS = 16
MAX_TRUSTED_CATALOG_IDS = 16
MAX_TRUST_ROOT_LIFETIME = 400 * 86_400
MAX_CATALOG_LIFETIME = 31 * 86_400
MAX_CLOCK_SKEW = 300
MAX_NAMESPACE_BYTES = 96
ROOT_FIELDS = ("trust_root_version", "namespace", "version", "issued_at", "expires_at", "catalog_ids", "root_keys",
               "root_threshold", "catalog_keys", "revoked_key_ids", "allowed_origins")
EXECUTABLE_EXTENSIONS = (".exe", ".msi", ".msix", ".msixbundle", ".appx", ".appinstaller", ".dll", ".sys", ".scr",
                         ".com", ".bat", ".cmd", ".ps1", ".vbs", ".js", ".jar", ".lnk", ".dmg", ".pkg", ".app", ".so",
                         ".dylib", ".appimage", ".deb", ".rpm", ".sh", ".run", ".bin", ".wasm")
NAMESPACE_SUFFIX = re.compile(r"^[a-z0-9._-]+$")
SHARE_SCHEME = "shamir-gf256-v1"


def load_script(filename: str):
    name = filename.removesuffix(".py").replace("-", "_")
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / filename)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


signature = load_script("catalog-signature.py")
validate_catalog = load_script("validate-catalog.py")


class TrustError(Exception):
    """Stable ``ascii_library::ErrorCode`` string plus JSON location."""

    def __init__(self, code: str, location: str, message: str) -> None:
        super().__init__(f"{code} at {location}: {message}")
        self.code, self.location, self.message = code, location, message


def invalid(location: str, message: str) -> TrustError:
    return TrustError("trust_root_invalid", location, message)


def revoked_error() -> TrustError:
    return TrustError("revoked_key", "$.key_id", "the signing key has been revoked")


def wrong_role_error() -> TrustError:
    return TrustError("wrong_key_role", "$.key_id", "the key is not trusted for this document kind")


def validate_namespace(namespace: object, location: str) -> None:
    ok = isinstance(namespace, str) and len(namespace.encode()) <= MAX_NAMESPACE_BYTES and (
        namespace == PRODUCTION_NAMESPACE
        or (namespace.startswith(NONPRODUCTION_PREFIX)
            and bool(NAMESPACE_SUFFIX.fullmatch(namespace[len(NONPRODUCTION_PREFIX):]))))
    if not ok:
        raise TrustError("invalid_namespace", location, "namespace must be production or org.asciiwall.nonproduction.<name>")


def origin_of(url: str) -> str | None:
    """``https://authority`` in lowercase for an https URL without userinfo (ports kept)."""
    if not url.startswith("https://"):
        return None
    authority = re.split(r"[/?#]", url[len("https://"):], maxsplit=1)[0]
    host, _, port = authority.rpartition(":")
    host = host if port.isdigit() and host else authority
    if not authority or not host or not all(c.isascii() and (c.isalnum() or c in ".-:") for c in authority):
        return None
    return f"https://{authority.lower()}"


def b64_key(public: bytes) -> str:
    return base64.b64encode(public).decode("ascii")


def strict_json(raw: bytes) -> Any:
    return signature._strict_object(raw)


# --------------------------------------------------------------------------------------------
# Trust roots.

class TrustRoot:
    def __init__(self, raw: bytes, doc: dict, root_keys: dict[str, bytes], catalog_keys: dict[str, bytes],
                 revoked: set[str], issued: int, expires: int) -> None:
        self.raw = raw
        self.namespace: str = doc["namespace"]
        self.version: int = doc["version"]
        self.issued_at, self.expires_at = issued, expires
        self.catalog_ids = set(doc["catalog_ids"])
        self.root_keys, self.catalog_keys, self.revoked = root_keys, catalog_keys, revoked
        self.root_threshold: int = doc["root_threshold"]
        self.allowed_origins = set(doc["allowed_origins"])
        self.digest = hashlib.sha256(raw).hexdigest()

    @classmethod
    def parse(cls, raw: bytes) -> "TrustRoot":
        if len(raw) > MAX_TRUST_ROOT_BYTES:
            raise TrustError("trust_root_too_large", "$", "trust root exceeds its byte limit")
        try:
            doc = strict_json(raw)
        except (UnicodeError, ValueError):
            doc = None
        if not isinstance(doc, dict) or set(doc) != set(ROOT_FIELDS) or not _typed(doc):
            raise TrustError("trust_root_malformed", "$", "trust root is not a closed JSON object with unique known fields")
        if doc["trust_root_version"] != TRUST_ROOT_FORMAT_VERSION:
            raise invalid("$.trust_root_version", "unsupported trust root version")
        validate_namespace(doc["namespace"], "$.namespace")
        if doc["version"] == 0:
            raise invalid("$.version", "root version starts at 1")
        issued = validate_catalog.parse_utc(doc["issued_at"])
        if issued is None:
            raise TrustError("invalid_timestamp", "$.issued_at", "issued_at must be a strict UTC timestamp")
        expires = validate_catalog.parse_utc(doc["expires_at"])
        if expires is None:
            raise TrustError("invalid_timestamp", "$.expires_at", "expires_at must be a strict UTC timestamp")
        if expires <= issued:
            raise TrustError("timestamp_order", "$.expires_at", "expires_at must be after issued_at")
        if expires - issued > MAX_TRUST_ROOT_LIFETIME:
            raise TrustError("lifetime_too_long", "$.expires_at", "trust root validity window is too long")
        ids = doc["catalog_ids"]
        if not 1 <= len(ids) <= MAX_TRUSTED_CATALOG_IDS:
            raise invalid("$.catalog_ids", "1..=16 catalog IDs are required")
        if any(not i or len(i.encode()) > 120 or any(ord(c) < 32 or 127 <= ord(c) < 160 for c in i) for i in ids):
            raise invalid("$.catalog_ids", "catalog IDs are 1..=120 printable bytes")
        if len(doc["revoked_key_ids"]) > MAX_REVOKED_KEYS:
            raise invalid("$.revoked_key_ids", "too many revoked key IDs")
        revoked = set(doc["revoked_key_ids"])
        publics: set[bytes] = set()
        root_keys = _build_role(doc["root_keys"], "$.root_keys", revoked, publics, set())
        catalog_keys = _build_role(doc["catalog_keys"], "$.catalog_keys", revoked, publics, set(root_keys))
        if not 1 <= doc["root_threshold"] <= len(root_keys):
            raise invalid("$.root_threshold", "root threshold must be between 1 and the number of root keys")
        if not 1 <= len(doc["allowed_origins"]) <= MAX_ALLOWED_ORIGINS:
            raise invalid("$.allowed_origins", "1..=16 allowed origins are required")
        for origin in doc["allowed_origins"]:
            if origin_of(origin) != origin:
                raise TrustError("invalid_url", "$.allowed_origins",
                                 "allowed origins are lowercase https://host[:port] without a path")
        return cls(raw, doc, root_keys, catalog_keys, revoked, issued, expires)

    @classmethod
    def load_pinned(cls, raw: bytes, signatures: bytes, expected_namespace: str, now: int) -> "TrustRoot":
        validate_namespace(expected_namespace, "$")
        root = cls.parse(raw)
        if root.namespace != expected_namespace:
            raise TrustError("namespace_mismatch", "$.namespace", "trust root belongs to another namespace")
        envelopes = parse_root_signatures(signatures)
        root.check_threshold(raw, envelopes, root.revoked, [root])
        root.ensure_valid_at(now)
        return root

    def verify_rotation(self, raw: bytes, signatures: bytes, now: int) -> "TrustRoot":
        nxt = TrustRoot.parse(raw)
        if nxt.namespace != self.namespace:
            raise TrustError("namespace_mismatch", "$.namespace", "a trust root cannot move to another namespace")
        if nxt.version != self.version + 1:
            raise TrustError("root_version_not_sequential", "$.version", "successor root must use exactly the next version")
        envelopes = parse_root_signatures(signatures)
        self.check_threshold(raw, envelopes, nxt.revoked, [self, nxt])
        nxt.check_threshold(raw, envelopes, nxt.revoked, [self, nxt])
        nxt.ensure_valid_at(now)
        return nxt

    def check_threshold(self, raw: bytes, envelopes: list[dict], revoked: set[str], known: list["TrustRoot"]) -> None:
        valid: set[str] = set()
        worst: tuple[int, TrustError] | None = None
        for envelope in envelopes:
            key_id = envelope["key_id"]
            rank_error: tuple[int, TrustError] | None = None
            if key_id in revoked:
                rank_error = (4, revoked_error())
            elif key_id in self.root_keys:
                decoded = _decode_signature(envelope["signature"])
                if signature.verify_strict(self.root_keys[key_id], TRUST_ROOT_DOMAIN_SEPARATOR + raw, decoded):
                    valid.add(key_id)
                else:
                    rank_error = (3, TrustError("signature_invalid", "$.signature",
                                                "signature does not match the exact signed bytes"))
            elif any(key_id in root.catalog_keys for root in known):
                rank_error = (2, wrong_role_error())
            elif not any(key_id in root.root_keys for root in known):
                rank_error = (1, TrustError("unknown_key", "$.signatures", "trust root signed by an unknown key"))
            if rank_error and (worst is None or rank_error[0] > worst[0]):
                worst = rank_error
        if len(valid) >= self.root_threshold:
            return
        if worst is not None and not valid:
            raise worst[1]
        raise TrustError("threshold_not_met", "$.signatures", "too few distinct root keys approved this trust root")

    def ensure_valid_at(self, now: int) -> None:
        if now >= self.expires_at:
            raise TrustError("root_expired", "$.expires_at", "trust root has expired; obtain a rotation through a trusted path")
        if self.issued_at > now + MAX_CLOCK_SKEW:
            raise TrustError("timestamp_order", "$.issued_at", "trust root is issued in the future")

    def key_role(self, key_id: str) -> str | None:
        return "root" if key_id in self.root_keys else "catalog" if key_id in self.catalog_keys else None


def _typed(doc: dict) -> bool:
    def strings(value: object) -> bool:
        return isinstance(value, list) and all(isinstance(item, str) for item in value)

    def keys(value: object) -> bool:
        return isinstance(value, list) and all(
            isinstance(k, dict) and set(k) == {"key_id", "scheme", "public_key"} and all(isinstance(v, str) for v in k.values())
            for k in value)

    return (all(isinstance(doc[k], str) for k in ("trust_root_version", "namespace", "issued_at", "expires_at"))
            and all(isinstance(doc[k], int) and not isinstance(doc[k], bool) and doc[k] >= 0
                    for k in ("version", "root_threshold"))
            and all(strings(doc[k]) for k in ("catalog_ids", "revoked_key_ids", "allowed_origins"))
            and keys(doc["root_keys"]) and keys(doc["catalog_keys"]))


def _build_role(raw: list[dict], location: str, revoked: set[str], publics: set[bytes], other: set[str]) -> dict[str, bytes]:
    if not 1 <= len(raw) <= MAX_KEYS_PER_ROLE:
        raise invalid(location, "each role needs 1..=16 keys")
    ids: dict[str, bytes] = {}
    for key in raw:
        if key["scheme"] != signature.SCHEME:
            raise TrustError("unsupported_scheme", location, "only ed25519 trust keys are supported")
        try:
            public = base64.b64decode(key["public_key"], validate=True)
        except ValueError:
            public = b""
        if len(public) != 32 or base64.b64encode(public).decode() != key["public_key"]:
            raise TrustError("invalid_trust_key", location, "public_key must be padded Base64 of 32 bytes")
        if not signature.KEY_ID.fullmatch(key["key_id"]):
            raise TrustError("invalid_key_id", location, "key_id must be 1..=64 bytes of [a-z0-9._-]")
        if signature.is_weak_key(public):
            raise TrustError("invalid_trust_key", location, "public key is not a valid, non-weak Ed25519 point")
        if key["key_id"] in revoked:
            raise invalid(location, "a revoked key is still listed as trusted")
        if key["key_id"] in other or key["key_id"] in ids or public in publics:
            raise invalid(location, "a key appears only once and in only one role")
        ids[key["key_id"]] = public
        publics.add(public)
    return ids


def _decode_signature(text: str) -> bytes:
    try:
        return signature.decode_signature(text)
    except signature.SignatureError as exc:
        raise TrustError(exc.code, exc.location, exc.message) from None


def parse_root_signatures(raw: bytes) -> list[dict]:
    if len(raw) > MAX_ROOT_SIGNATURES_BYTES:
        raise TrustError("envelope_too_large", "$", "root signature list exceeds its byte limit")
    try:
        doc = strict_json(raw)
    except (UnicodeError, ValueError):
        doc = None
    malformed = TrustError("envelope_malformed", "$", "root signature list is not a closed JSON object with unique known fields")
    if not isinstance(doc, dict) or set(doc) != {"signatures"} or not isinstance(doc["signatures"], list):
        raise malformed
    envelopes = doc["signatures"]
    if any(not isinstance(e, dict) or set(e) != {"scheme", "key_id", "signature"}
           or not all(isinstance(v, str) for v in e.values()) for e in envelopes):
        raise malformed
    if not 1 <= len(envelopes) <= MAX_ROOT_SIGNATURES:
        raise TrustError("envelope_malformed", "$.signatures", "root signature list needs 1..=16 signatures")
    for envelope in envelopes:
        try:
            signature.parse_envelope(json.dumps(envelope).encode())
            signature.decode_signature(envelope["signature"])
        except signature.SignatureError as exc:
            raise TrustError(exc.code, exc.location, exc.message) from None
    return envelopes


# --------------------------------------------------------------------------------------------
# Root-anchored catalog verification.

class CatalogTrustState:
    """Highest accepted ``(sequence, sha256)`` per catalog ID; commit only after verification."""

    def __init__(self) -> None:
        self.accepted: dict[str, tuple[int, str]] = {}

    def commit(self, verified: dict) -> None:
        current = self.accepted.get(verified["catalog_id"])
        if current is None or verified["sequence"] >= current[0]:
            self.accepted[verified["catalog_id"]] = (verified["sequence"], verified["sha256"])

    def as_json(self) -> dict:
        return {key: {"sequence": seq, "sha256": digest} for key, (seq, digest) in sorted(self.accepted.items())}


def verify_catalog_with_root(root: TrustRoot, state: CatalogTrustState, raw: bytes, envelope: bytes, now: int) -> dict:
    root.ensure_valid_at(now)
    try:
        parsed = signature.parse_envelope(envelope)
        signature.decode_signature(parsed["signature"])
    except signature.SignatureError as exc:
        raise TrustError(exc.code, exc.location, exc.message) from None
    if parsed["key_id"] in root.revoked:
        raise revoked_error()
    if parsed["key_id"] in root.root_keys:
        raise wrong_role_error()
    trusted = {key_id: {"public": public} for key_id, public in root.catalog_keys.items()}
    peek = None
    try:
        peek = json.loads(raw.decode("utf-8")).get("catalog_id")
    except (UnicodeError, ValueError, AttributeError):
        pass
    accepted = state.accepted.get(peek) if isinstance(peek, str) else None
    result = validate_catalog.validate_bytes(raw, policy="structural", envelope=envelope, trusted_keys=trusted,
                                             accepted_sequence=accepted[0] if accepted else None, now=now)
    if not result.ok:
        first = result.diagnostics[0]
        raise TrustError(first.code, first.path, first.message)
    catalog = result.catalog
    if catalog["catalog_id"] not in root.catalog_ids:
        raise TrustError("unauthorized_catalog", "$.catalog_id", "catalog_id is not trusted by the current trust root")
    digest = hashlib.sha256(raw).hexdigest()
    if accepted and accepted[0] == catalog["sequence"] and accepted[1] != digest:
        raise TrustError("sequence_reuse", "$.sequence", "different catalog bytes reuse an accepted sequence")
    published = validate_catalog.parse_utc(catalog["published_at"])
    expires = validate_catalog.parse_utc(catalog["expires_at"])
    if expires - published > MAX_CATALOG_LIFETIME:
        raise TrustError("lifetime_too_long", "$.expires_at", "catalog validity window is too long")
    for index, entry in enumerate(catalog["entries"]):
        for field in ("package", "preview"):
            if field not in entry:
                continue
            url = entry[field]["url"]
            location = f"$.entries[{index}].{field}.url"
            if origin_of(url) not in root.allowed_origins:
                raise TrustError("unauthorized_origin", location, "download origin is not allowed by the trust root")
            if re.split(r"[?#]", url, maxsplit=1)[0].lower().endswith(EXECUTABLE_EXTENSIONS):
                raise TrustError("executable_url", location, "catalog entries cannot reference executable code")
    return {"catalog_id": catalog["catalog_id"], "sequence": catalog["sequence"], "sha256": digest,
            "freshness": result.freshness, "root_version": root.version, "key_id": result.key_id}


# --------------------------------------------------------------------------------------------
# Producer (nonproduction only).

class Key:
    def __init__(self, key_id: str, seed: bytes) -> None:
        self.key_id, self.seed = key_id, seed
        self.public = signature.public_key(seed)

    def record(self) -> dict:
        return {"key_id": self.key_id, "scheme": signature.SCHEME, "public_key": b64_key(self.public)}

    def envelope(self, domain: bytes, message: bytes) -> dict:
        sig = signature.sign_bytes(self.seed, domain + message)
        return {"scheme": signature.SCHEME, "key_id": self.key_id, "signature": base64.b64encode(sig).decode("ascii")}


def root_bytes(*, namespace: str, version: int, issued_at: str, expires_at: str, catalog_ids: list[str],
               root_keys: list[Key], root_threshold: int, catalog_keys: list[Key], revoked: list[str],
               origins: list[str]) -> bytes:
    if not namespace.startswith(NONPRODUCTION_PREFIX):
        raise TrustError("signing_refused", "$.namespace", "this tool only produces nonproduction trust roots")
    doc = {"trust_root_version": TRUST_ROOT_FORMAT_VERSION, "namespace": namespace, "version": version,
           "issued_at": issued_at, "expires_at": expires_at, "catalog_ids": catalog_ids,
           "root_keys": [k.record() for k in root_keys], "root_threshold": root_threshold,
           "catalog_keys": [k.record() for k in catalog_keys], "revoked_key_ids": revoked, "allowed_origins": origins}
    return (json.dumps(doc, indent=2) + "\n").encode("utf-8")


def sign_root(raw: bytes, signers: list[Key]) -> bytes:
    if not json.loads(raw)["namespace"].startswith(NONPRODUCTION_PREFIX):
        raise TrustError("signing_refused", "$.namespace", "this tool only signs nonproduction trust roots")
    doc = {"signatures": [k.envelope(TRUST_ROOT_DOMAIN_SEPARATOR, raw) for k in signers]}
    return (json.dumps(doc, indent=2) + "\n").encode("ascii")


def sign_catalog(raw: bytes, key: Key) -> bytes:
    sig = signature.sign_bytes(key.seed, signature.DOMAIN_SEPARATOR + raw)
    return signature.envelope_bytes(key.key_id, sig)


# --------------------------------------------------------------------------------------------
# Shamir secret sharing over GF(2^8) (AES polynomial) for offline root-key backups.

def _gf_mul(a: int, b: int) -> int:
    product = 0
    while b:
        if b & 1:
            product ^= a
        a <<= 1
        if a & 0x100:
            a ^= 0x11B
        b >>= 1
    return product


def _gf_inv(a: int) -> int:
    result, power, exponent = 1, a, 254
    while exponent:
        if exponent & 1:
            result = _gf_mul(result, power)
        power = _gf_mul(power, power)
        exponent >>= 1
    return result


def split_secret(secret: bytes, threshold: int, shares: int, rng=secrets.token_bytes) -> list[tuple[int, bytes]]:
    if not 2 <= threshold <= shares <= 255:
        raise ValueError("need 2 <= threshold <= shares <= 255")
    coefficients = [rng(len(secret)) for _ in range(threshold - 1)]
    out = []
    for x in range(1, shares + 1):
        share = bytearray()
        for index, byte in enumerate(secret):
            value, power = byte, 1
            for coefficient in coefficients:
                power = _gf_mul(power, x)
                value ^= _gf_mul(coefficient[index], power)
            share.append(value)
        out.append((x, bytes(share)))
    return out


def combine_shares(parts: list[tuple[int, bytes]]) -> bytes:
    xs = [x for x, _ in parts]
    if len(set(xs)) != len(xs) or any(not 1 <= x <= 255 for x in xs) or len({len(s) for _, s in parts}) != 1:
        raise ValueError("shares need distinct indices 1..255 and equal lengths")
    secret = bytearray(len(parts[0][1]))
    for i, (xi, share) in enumerate(parts):
        basis = 1
        for j, (xj, _) in enumerate(parts):
            if i != j:
                basis = _gf_mul(basis, _gf_mul(xj, _gf_inv(xi ^ xj)))
        for index, byte in enumerate(share):
            secret[index] ^= _gf_mul(byte, basis)
    return bytes(secret)


def backup_shares(key: Key, threshold: int, custodians: list[str], rng=secrets.token_bytes) -> list[dict]:
    return [{"share_version": 1, "scheme": SHARE_SCHEME, "key_id": key.key_id, "public_key": b64_key(key.public),
             "threshold": threshold, "shares": len(custodians), "index": x, "custodian": custodian,
             "share": share.hex()}
            for (x, share), custodian in zip(split_secret(key.seed, threshold, len(custodians), rng), custodians)]


def restore_key(shares: list[dict]) -> Key:
    first = shares[0]
    if any(s["scheme"] != SHARE_SCHEME or (s["key_id"], s["public_key"], s["threshold"]) !=
           (first["key_id"], first["public_key"], first["threshold"]) for s in shares):
        raise TrustError("backup_mismatch", "$", "shares belong to different keys or schemes")
    if len({s["index"] for s in shares}) < first["threshold"]:
        raise TrustError("backup_insufficient", "$", f"{first['threshold']} distinct shares are required")
    seed = combine_shares([(s["index"], bytes.fromhex(s["share"])) for s in shares[: first["threshold"]]])
    key = Key(first["key_id"], seed)
    if b64_key(key.public) != first["public_key"]:
        raise TrustError("backup_mismatch", "$", "restored seed does not derive the recorded public key")
    return key


# --------------------------------------------------------------------------------------------
# The drill.

NAMESPACE = "org.asciiwall.nonproduction.key-drill"
CATALOG_ID = "org.asciiwall.nonproduction.key-drill.curated"
EMERGENCY_CATALOG_ID = "org.asciiwall.nonproduction.key-drill.emergency-1"
ORIGINS = ["https://github.com"]
DOWNLOAD = "https://github.com/Astraive/asciiwall-library/releases/download/drill/"


def _ts(text: str) -> int:
    value = validate_catalog.parse_utc(text)
    assert value is not None, text
    return value


def drill_catalog(catalog_id: str, sequence: int, published: str, expires: str, *, label: str = "a",
                  extra: dict | None = None, url_suffix: str = ".asciiwall") -> bytes:
    build_catalog = load_script("build-catalog.py")
    digest = hashlib.sha256(f"drill {catalog_id} {sequence} {label}".encode()).hexdigest()
    entry = {"id": "org.asciiwall.nonproduction.drill-wallpaper", "version": f"1.0.{sequence}", "name": "Drill Wallpaper",
             "summary": "Nonproduction key-drill entry; never a release asset.", "source_kind": "scene",
             "license": "CC0-1.0", "authors": ["AsciiWall contributors"], "tags": ["drill"], "engine_min_version": "0.1.0",
             "features_required": ["scene-v1"], "capabilities_required": [], "capabilities_optional": [],
             "package": {"url": f"{DOWNLOAD}drill-{sequence}{url_suffix}", "sha256": digest, "size": 4096}}
    doc = {"catalog_version": "1.0", "catalog_id": catalog_id, "sequence": sequence, "published_at": published,
           "expires_at": expires, "entries": [entry]}
    raw = build_catalog.canonical_bytes(doc)
    if extra:
        text = raw.decode("utf-8")
        raw = text.replace('{\n  "catalog_version"', "{\n" + "".join(f'  "{k}": {json.dumps(v)},\n' for k, v in extra.items())
                           + '  "catalog_version"', 1).encode("utf-8")
    return raw


class Drill:
    def __init__(self, deterministic: bool) -> None:
        self.deterministic = deterministic
        self.steps: list[dict] = []
        self.cases: list[dict] = []
        self.root: TrustRoot | None = None
        self.state = CatalogTrustState()

    def key(self, key_id: str) -> Key:
        seed = (hashlib.sha256(f"asciiwall nonproduction rotation fixture {key_id}".encode()).digest()
                if self.deterministic else secrets.token_bytes(32))
        return Key(key_id, seed)

    def rng(self, label: str):
        if not self.deterministic:
            return secrets.token_bytes
        counter = [0]

        def take(n: int) -> bytes:
            counter[0] += 1
            return hashlib.sha256(f"asciiwall nonproduction share {label} {counter[0]}".encode()).digest()[:n]
        return take

    def record(self, name: str, op: str, expect: str, actual: str, detail: dict, case: dict) -> None:
        self.steps.append({"step": len(self.steps) + 1, "name": name, "op": op, "expect": expect, "result": actual,
                           "ok": expect == actual, **detail})
        self.cases.append({"name": name, "op": op, **case, "expect": expect})

    def pinned(self, name: str, raw: bytes, sigs: bytes, now: str, expect: str = "accept",
               namespace: str = NAMESPACE) -> None:
        try:
            root = TrustRoot.load_pinned(raw, sigs, namespace, _ts(now))
            actual, detail = "accept", {"root_version": root.version, "root_sha256": root.digest}
            self.root = root
        except TrustError as exc:
            actual, detail = exc.code, {}
        self.record(name, "load_pinned", expect, actual, detail,
                    {"root_hex": raw.hex(), "signatures_hex": sigs.hex(), "namespace": namespace, "now": _ts(now)})

    def rotate(self, name: str, raw: bytes, sigs: bytes, now: str, expect: str = "accept") -> None:
        try:
            nxt = self.root.verify_rotation(raw, sigs, _ts(now))
            actual, detail = "accept", {"root_version": nxt.version, "root_sha256": nxt.digest,
                                        "signed_by": [e["key_id"] for e in json.loads(sigs)["signatures"]]}
            self.root = nxt
        except TrustError as exc:
            actual, detail = exc.code, {"signed_by": [e["key_id"] for e in json.loads(sigs)["signatures"]]}
        self.record(name, "rotate", expect, actual, detail, {"root_hex": raw.hex(), "signatures_hex": sigs.hex(),
                                                              "now": _ts(now)})

    def catalog(self, name: str, raw: bytes, env: bytes, now: str, expect: str = "accept", *,
                commit: bool = True, freshness: str | None = None, app: str | None = None) -> None:
        try:
            verified = verify_catalog_with_root(self.root, self.state, raw, env, _ts(now))
            actual = "accept"
            if freshness is not None and verified["freshness"] != freshness:
                actual = f"freshness:{verified['freshness']}"
            detail = {k: verified[k] for k in ("catalog_id", "sequence", "sha256", "freshness", "key_id", "root_version")}
            if commit and actual == "accept":
                self.state.commit(verified)
        except TrustError as exc:
            actual, detail = exc.code, {"key_id": json.loads(env)["key_id"]}
        case = {"catalog_hex": raw.hex(), "envelope_hex": env.hex(), "now": _ts(now), "commit": commit}
        if freshness is not None:
            case["freshness"] = freshness
        if app is not None:
            case["app"] = app
        self.record(name, "catalog", expect, actual, detail, case)

    def note(self, name: str, op: str, expect: str, actual: str, detail: dict) -> None:
        self.steps.append({"step": len(self.steps) + 1, "name": name, "op": op, "expect": expect, "result": actual,
                           "ok": expect == actual, **detail})


def run_drill(deterministic: bool, work: Path) -> tuple[Drill, dict]:
    d = Drill(deterministic)
    r1, r2, r3 = d.key("drill-root-1"), d.key("drill-root-2"), d.key("drill-root-3")
    a, b = d.key("drill-catalog-a"), d.key("drill-catalog-b")
    common = {"namespace": NAMESPACE, "origins": ORIGINS}

    # 1. Offline backup of every root key: 2-of-3 Shamir shares with three custodians.
    custodians = ["custodian-1", "custodian-2", "custodian-3"]
    backups = {k.key_id: backup_shares(k, 2, custodians, d.rng(k.key_id)) for k in (r1, r2, r3)}
    share_dir = work / "custody"
    for key_id, shares in backups.items():
        for share in shares:
            folder = share_dir / share["custodian"]
            folder.mkdir(parents=True, exist_ok=True)
            (folder / f"{key_id}.share.json").write_text(json.dumps(share, indent=2) + "\n", encoding="utf-8", newline="\n")

    # 2. Root v1, distributed only inside an authenticated application release (pinned).
    v1 = root_bytes(version=1, issued_at="2026-12-01T00:00:00Z", expires_at="2027-06-01T00:00:00Z",
                    catalog_ids=[CATALOG_ID], root_keys=[r1, r2, r3], root_threshold=2, catalog_keys=[a], revoked=[],
                    **common)
    d.pinned("pin-root-v1-in-app-release", v1, sign_root(v1, [r1, r2]), "2026-12-01T01:00:00Z")
    d.pinned("pinned-root-under-one-signature-refused", v1, sign_root(v1, [r1]), "2026-12-01T01:00:00Z",
             "threshold_not_met")
    d.pinned("pinned-root-other-namespace-refused", v1, sign_root(v1, [r1, r2]), "2026-12-01T01:00:00Z",
             "namespace_mismatch", namespace="org.asciiwall.nonproduction.other")
    d.pinned("pin-root-v1-in-app-release", v1, sign_root(v1, [r1, r2]), "2026-12-01T01:00:00Z")

    # 3. Catalog key A signs sequence 1.
    c1 = drill_catalog(CATALOG_ID, 1, "2026-12-01T00:00:00Z", "2026-12-29T00:00:00Z")
    d.catalog("catalog-seq-1-signed-by-a", c1, sign_catalog(c1, a), "2026-12-02T00:00:00Z")

    # 4. Lose root key 1, then restore it from two custodian shares (one share is not enough).
    del r1
    one = [json.loads((share_dir / "custodian-3" / "drill-root-1.share.json").read_text(encoding="utf-8"))]
    try:
        restore_key(one)
        outcome = "accept"
    except TrustError as exc:
        outcome = exc.code
    d.note("restore-root-1-from-one-share-refused", "restore", "backup_insufficient", outcome, {"custodians": ["custodian-3"]})
    two = [json.loads((share_dir / c / "drill-root-1.share.json").read_text(encoding="utf-8")) for c in ("custodian-1", "custodian-3")]
    tampered = [dict(two[0], share=("00" + two[0]["share"][2:]) if not two[0]["share"].startswith("00") else ("01" + two[0]["share"][2:])), two[1]]
    try:
        restore_key(tampered)
        outcome = "accept"
    except TrustError as exc:
        outcome = exc.code
    d.note("restore-root-1-from-tampered-share-refused", "restore", "backup_mismatch", outcome,
           {"custodians": ["custodian-1", "custodian-3"]})
    r1 = restore_key(two)
    d.note("restore-root-1-from-two-shares", "restore", "accept", "accept",
           {"custodians": ["custodian-1", "custodian-3"], "public_key": b64_key(r1.public)})

    # 5. Normal rollover: root v2 adds catalog key B, approved by the restored key and key 2.
    v2 = root_bytes(version=2, issued_at="2026-12-05T00:00:00Z", expires_at="2027-06-05T00:00:00Z",
                    catalog_ids=[CATALOG_ID], root_keys=[r1, r2, r3], root_threshold=2, catalog_keys=[a, b], revoked=[],
                    **common)
    d.rotate("rollover-root-v2-adds-catalog-key-b", v2, sign_root(v2, [r1, r2]), "2026-12-05T01:00:00Z")
    c2 = drill_catalog(CATALOG_ID, 2, "2026-12-05T00:00:00Z", "2027-01-02T00:00:00Z")
    d.catalog("catalog-seq-2-signed-by-b", c2, sign_catalog(c2, b), "2026-12-05T02:00:00Z")

    # 6. Self-authorization attempts: a new key cannot vouch for itself, a catalog cannot carry keys.
    c_key = d.key("drill-attacker-c")
    forged = root_bytes(version=3, issued_at="2026-12-06T00:00:00Z", expires_at="2027-06-06T00:00:00Z",
                        catalog_ids=[CATALOG_ID], root_keys=[r1, r2, r3], root_threshold=2, catalog_keys=[a, b, c_key],
                        revoked=[], **common)
    d.rotate("self-signed-new-catalog-key-refused", forged, sign_root(forged, [c_key]), "2026-12-06T00:00:00Z",
             "wrong_key_role")
    d.rotate("catalog-key-approving-a-root-refused", forged, sign_root(forged, [b]), "2026-12-06T00:00:00Z",
             "wrong_key_role")
    d.rotate("single-root-key-below-threshold-refused", forged, sign_root(forged, [r2]), "2026-12-06T00:00:00Z",
             "threshold_not_met")
    stranger = d.key("drill-stranger-root")
    hijack = root_bytes(version=3, issued_at="2026-12-06T00:00:00Z", expires_at="2027-06-06T00:00:00Z",
                        catalog_ids=[CATALOG_ID], root_keys=[stranger, c_key], root_threshold=2, catalog_keys=[a, b],
                        revoked=[], **common)
    d.rotate("new-root-keys-approving-themselves-refused", hijack, sign_root(hijack, [stranger, c_key]),
             "2026-12-06T00:00:00Z", "threshold_not_met")
    skip = root_bytes(version=4, issued_at="2026-12-06T00:00:00Z", expires_at="2027-06-06T00:00:00Z",
                      catalog_ids=[CATALOG_ID], root_keys=[r1, r2, r3], root_threshold=2, catalog_keys=[a, b], revoked=[],
                      **common)
    d.rotate("root-version-skip-refused", skip, sign_root(skip, [r1, r2]), "2026-12-06T00:00:00Z",
             "root_version_not_sequential")
    c3c = drill_catalog(CATALOG_ID, 3, "2026-12-06T00:00:00Z", "2027-01-03T00:00:00Z", label="c")
    d.catalog("catalog-signed-by-unlisted-key-refused", c3c, sign_catalog(c3c, c_key), "2026-12-06T00:00:00Z",
              "unknown_key")
    smuggle = drill_catalog(CATALOG_ID, 3, "2026-12-06T00:00:00Z", "2027-01-03T00:00:00Z", label="s",
                            extra={"trusted_keys": [c_key.record()]})
    d.catalog("catalog-carrying-its-own-key-refused", smuggle, sign_catalog(smuggle, b), "2026-12-06T00:00:00Z",
              "unknown_field", app="json_malformed")
    d.catalog("root-key-signing-a-catalog-refused", c3c, sign_catalog(c3c, r2), "2026-12-06T00:00:00Z",
              "wrong_key_role")

    # 7. Compromise of catalog key A: root v3 revokes it (approved by keys 2 and 3).
    v3 = root_bytes(version=3, issued_at="2026-12-07T00:00:00Z", expires_at="2027-06-07T00:00:00Z",
                    catalog_ids=[CATALOG_ID], root_keys=[r1, r2, r3], root_threshold=2, catalog_keys=[b], revoked=[a.key_id],
                    **common)
    d.rotate("compromise-root-v3-revokes-catalog-key-a", v3, sign_root(v3, [r2, r3]), "2026-12-07T01:00:00Z")
    c3a = drill_catalog(CATALOG_ID, 3, "2026-12-07T00:00:00Z", "2027-01-04T00:00:00Z", label="a")
    d.catalog("catalog-signed-by-revoked-a-refused", c3a, sign_catalog(c3a, a), "2026-12-07T02:00:00Z", "revoked_key")
    c3 = drill_catalog(CATALOG_ID, 3, "2026-12-07T00:00:00Z", "2027-01-04T00:00:00Z", label="b")
    d.catalog("catalog-seq-3-signed-by-b", c3, sign_catalog(c3, b), "2026-12-07T02:00:00Z")

    # 8. Sequence and expiry recovery.
    d.catalog("replayed-seq-2-rollback-refused", c2, sign_catalog(c2, b), "2026-12-08T00:00:00Z", "rollback")
    c3x = drill_catalog(CATALOG_ID, 3, "2026-12-07T00:00:00Z", "2027-01-04T00:00:00Z", label="other")
    d.catalog("other-bytes-at-seq-3-refused", c3x, sign_catalog(c3x, b), "2026-12-08T00:00:00Z", "sequence_reuse")
    long = drill_catalog(CATALOG_ID, 4, "2026-12-08T00:00:00Z", "2027-02-08T00:00:00Z")
    d.catalog("catalog-valid-for-more-than-31-days-refused", long, sign_catalog(long, b), "2026-12-08T01:00:00Z",
              "lifetime_too_long")
    d.catalog("expired-catalog-browsable-but-not-installable", c3, sign_catalog(c3, b), "2027-01-10T00:00:00Z",
              commit=False, freshness="expired")
    c4 = drill_catalog(CATALOG_ID, 4, "2027-01-10T00:00:00Z", "2027-02-07T00:00:00Z")
    d.catalog("fresh-seq-4-recovers-installs", c4, sign_catalog(c4, b), "2027-01-10T01:00:00Z", freshness="fresh")
    d.catalog("catalog-on-expired-root-refused", c4, sign_catalog(c4, b), "2027-07-01T00:00:00Z", "root_expired",
              commit=False)

    # 9. Emergency replacement after the root has expired offline: revoke catalog key B and lost root
    #    key 1, add root key 4 and catalog key D, and move to a new catalog_id.
    r4, dkey = d.key("drill-root-4"), d.key("drill-catalog-d")
    v4 = root_bytes(version=4, issued_at="2027-06-30T00:00:00Z", expires_at="2027-12-30T00:00:00Z",
                    catalog_ids=[EMERGENCY_CATALOG_ID], root_keys=[r2, r3, r4], root_threshold=2, catalog_keys=[dkey],
                    revoked=[a.key_id, b.key_id, r1.key_id], **common)
    d.rotate("emergency-root-v4-signed-by-revoked-root-1-refused", v4, sign_root(v4, [r1, r2]), "2027-07-01T00:00:00Z",
             "threshold_not_met")
    d.rotate("emergency-root-v4-from-expired-v3", v4, sign_root(v4, [r2, r3, r4]), "2027-07-01T00:00:00Z")
    old_id = drill_catalog(CATALOG_ID, 5, "2027-07-01T00:00:00Z", "2027-07-29T00:00:00Z")
    d.catalog("old-catalog-id-refused-after-emergency", old_id, sign_catalog(old_id, dkey), "2027-07-01T01:00:00Z",
              "unauthorized_catalog")
    d.catalog("catalog-signed-by-revoked-b-refused", old_id, sign_catalog(old_id, b), "2027-07-01T01:00:00Z",
              "revoked_key")
    e1 = drill_catalog(EMERGENCY_CATALOG_ID, 1, "2027-07-01T00:00:00Z", "2027-07-29T00:00:00Z")
    d.catalog("emergency-catalog-seq-1-signed-by-d", e1, sign_catalog(e1, dkey), "2027-07-01T01:00:00Z")
    exe = drill_catalog(EMERGENCY_CATALOG_ID, 2, "2027-07-02T00:00:00Z", "2027-07-30T00:00:00Z", url_suffix=".exe")
    d.catalog("executable-download-refused", exe, sign_catalog(exe, dkey), "2027-07-02T01:00:00Z", "executable_url")

    keys = {k.key_id: {"role": role, "public_key": b64_key(k.public)}
            for k, role in ((r1, "root"), (r2, "root"), (r3, "root"), (r4, "root"), (a, "catalog"), (b, "catalog"),
                            (dkey, "catalog"), (c_key, "attacker"), (stranger, "attacker"))}
    seeds = [k.seed.hex() for k in (r1, r2, r3, r4, a, b, dkey, c_key, stranger)]
    return d, {"keys": keys, "seeds": seeds, "state": d.state.as_json()}


def snapshot(root: Path) -> dict[str, str]:
    found = {}
    for directory, dirs, names in os.walk(root):
        dirs.sort()
        for name in sorted(names):
            path = Path(directory) / name
            found[path.relative_to(root).as_posix()] = hashlib.sha256(path.read_bytes()).hexdigest()
    return found


def drill(work: Path, local_root: Path, deterministic: bool) -> tuple[dict, dict]:
    work.mkdir(parents=True, exist_ok=True)
    before = snapshot(local_root)
    d, facts = run_drill(deterministic, work)
    after = snapshot(local_root)
    d.note("local-artwork-untouched", "snapshot", "accept", "accept" if before == after and before else "changed",
           {"files": len(before), "sha256": hashlib.sha256(json.dumps(before, sort_keys=True).encode()).hexdigest()})
    cases = {"description": "LREL-003 nonproduction key drill: an ordered, stateful replay. load_pinned/rotate update "
                            "the current root on success; catalog commits the accepted (sequence, sha256) when commit "
                            "is true. expect is 'accept' or the stable ascii_library ErrorCode. Keys are nonproduction "
                            f"({'deterministic fixture seeds derived from their key_id' if deterministic else 'random, discarded'}).",
             "namespace": NAMESPACE, "cases": d.cases}
    receipt = {
        "drill_receipt_version": 1,
        "ticket": "LREL-003",
        "namespace": NAMESPACE,
        "deterministic_keys": deterministic,
        "keys": facts["keys"],
        "steps": d.steps,
        "final_state": facts["state"],
        "result": "pass" if all(step["ok"] for step in d.steps) else "fail",
    }
    text = json.dumps(receipt)
    if not deterministic and any(seed in text for seed in facts["seeds"]):
        raise TrustError("private_key_leak", "$", "the drill receipt must not contain private key material")
    for share_file in (work / "custody").rglob("*.json"):
        share_file.unlink()
    return receipt, cases


def check_cases(cases: dict) -> list[str]:
    """Replays a stateful case list through the Python verifier; returns disagreements."""
    problems, root, state = [], None, CatalogTrustState()
    for case in cases["cases"]:
        try:
            if case["op"] == "load_pinned":
                root = TrustRoot.load_pinned(bytes.fromhex(case["root_hex"]), bytes.fromhex(case["signatures_hex"]),
                                             case["namespace"], case["now"])
            elif case["op"] == "rotate":
                root = root.verify_rotation(bytes.fromhex(case["root_hex"]), bytes.fromhex(case["signatures_hex"]), case["now"])
            else:
                verified = verify_catalog_with_root(root, state, bytes.fromhex(case["catalog_hex"]),
                                                    bytes.fromhex(case["envelope_hex"]), case["now"])
                if case.get("freshness") and verified["freshness"] != case["freshness"]:
                    raise TrustError(f"freshness:{verified['freshness']}", "$", "freshness differs")
                if case["commit"]:
                    state.commit(verified)
            actual = "accept"
        except TrustError as exc:
            actual = exc.code
        if actual != case["expect"]:
            problems.append(f"{case['name']}: expected {case['expect']}, got {actual}")
    return problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    commands = parser.add_subparsers(dest="command", required=True)
    run = commands.add_parser("drill", help="run the nonproduction rotation and recovery drill")
    run.add_argument("--work", type=Path, required=True)
    run.add_argument("--local-root", type=Path, required=True, help="app-owned local library to prove untouched")
    run.add_argument("--receipt", type=Path, required=True)
    run.add_argument("--cases", type=Path, help="write the stateful replay cases (for app-conformance --rotation)")
    run.add_argument("--deterministic", action="store_true", help="fixture keys derived from key IDs (public seeds)")
    check = commands.add_parser("check-cases", help="replay a rotation case file through the Python verifier")
    check.add_argument("cases", type=Path)
    split = commands.add_parser("split", help="split a nonproduction seed into custodian shares")
    split.add_argument("--seed-file", type=Path, required=True)
    split.add_argument("--key-id", required=True)
    split.add_argument("--threshold", type=int, default=2)
    split.add_argument("--custodian", action="append", required=True)
    split.add_argument("--out", type=Path, required=True)
    restore = commands.add_parser("restore", help="restore a seed from custodian shares and check its public key")
    restore.add_argument("shares", type=Path, nargs="+")
    restore.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        if args.command == "drill":
            receipt, cases = drill(args.work, args.local_root, args.deterministic)
            args.receipt.parent.mkdir(parents=True, exist_ok=True)
            args.receipt.write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8", newline="\n")
            if args.cases:
                args.cases.parent.mkdir(parents=True, exist_ok=True)
                args.cases.write_text(json.dumps(cases, indent=1) + "\n", encoding="utf-8", newline="\n")
            failed = [s["name"] for s in receipt["steps"] if not s["ok"]]
            if failed:
                print(f"FAIL: drill steps did not behave as expected: {failed}", file=sys.stderr)
                return 1
            print(f"PASS: {len(receipt['steps'])} drill step(s); only authenticated transitions succeeded; "
                  "local artwork untouched; no private key material in the receipt.")
            return 0
        if args.command == "check-cases":
            problems = check_cases(json.loads(args.cases.read_text(encoding="utf-8")))
            for problem in problems:
                print(f"MISMATCH {problem}", file=sys.stderr)
            print("PASS: every rotation case matches." if not problems else f"FAIL: {len(problems)} mismatch(es).")
            return 1 if problems else 0
        if args.command == "split":
            seed = bytes.fromhex(args.seed_file.read_text(encoding="utf-8").strip())
            shares = backup_shares(Key(args.key_id, seed), args.threshold, args.custodian)
            args.out.mkdir(parents=True, exist_ok=True)
            for share in shares:
                (args.out / f"{args.key_id}.{share['custodian']}.share.json").write_text(
                    json.dumps(share, indent=2) + "\n", encoding="utf-8", newline="\n")
            print(f"PASS: {len(shares)} share(s), threshold {args.threshold}; hand each to its custodian offline.")
            return 0
        key = restore_key([json.loads(p.read_text(encoding="utf-8")) for p in args.shares])
        args.out.write_text(key.seed.hex() + "\n", encoding="utf-8", newline="\n")
        print(f"PASS: restored {key.key_id}; public key {b64_key(key.public)} matches the backup record.")
        return 0
    except (TrustError, ValueError, OSError) as exc:
        print(f"FAIL: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
