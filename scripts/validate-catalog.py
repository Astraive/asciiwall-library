#!/usr/bin/env python3
"""Bounded structural and semantic validation of static catalogs (CAT-001, CAT-002, CAT-005).

Layers, in order (the first three mirror ``ascii-library::verify_catalog`` in ``Astraive/asciiwall``
so both sides give the same answer for the same bytes):

1. **Bounds before parsing:** more than 16 MiB is refused before any decoding; then strict UTF-8,
   a nesting-depth limit of 8 and duplicate-key, ``NaN``/``Infinity`` and float-as-integer refusal.
2. **Structure:** ``schemas/catalog.schema.json`` (the closed draft catalog 1.0 schema) is
   interpreted by a small fail-closed JSON Schema subset evaluator, so the schema file itself is the
   executable contract. Every diagnostic carries a stable code and an exact JSON path.
3. **Semantics:** real UTC instants (``YYYY-MM-DDTHH:MM:SS[.f]Z``, no offsets or leap seconds) with
   ``expires_at`` after ``published_at``; full SemVer for ``version`` and ``engine_min_version``;
   unique ``(id, version)`` pairs ignoring build metadata; package ID, tag, feature and capability
   syntax; unique array items; disjoint required/optional capabilities; ``scene-v1`` required exactly
   for ``scene`` entries; HTTPS URLs of at most 2048 bytes with a host and no userinfo, whitespace,
   control characters or backslashes; no control characters in any text.
4. **Curated policy** (``--policy curated``, the default for this repository): every package and
   preview URL must sit under an approved static origin in ``schemas/approved-origins.json``;
   IP literals, loopback/private/link-local/CGNAT/multicast/ULA targets and local-only host names are
   refused; query strings and fragments are refused; documentation placeholders (``.invalid`` hosts,
   repeated-character digests) never enter a curated catalog; capability names must be ones the
   engine knows; entries must be sorted by ``(id, version)`` so a catalog has one canonical order.
5. **Trust (optional):** ``--signature`` verifies the detached envelope over the exact bytes *before*
   parsing (``scripts/catalog-signature.py``); ``--accepted-sequence`` detects rollback; ``--now``
   reports freshness (expired metadata stays browsable but blocks new remote installs).

A pass proves shape and stated semantics only. It is not trust, freshness, rights approval or a
statement that any downloaded package matches its entry: clients revalidate every package after
download. This script performs no network access and executes nothing.
"""
from __future__ import annotations

import argparse
import importlib.util
import ipaddress
import json
from pathlib import Path
import re
import sys
from typing import Any
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
SCHEMA_PATH = ROOT / "schemas" / "catalog.schema.json"
ORIGINS_PATH = ROOT / "schemas" / "approved-origins.json"
MAX_CATALOG_BYTES = 16 * 1024 * 1024
MAX_JSON_DEPTH = 8
MAX_ENTRIES = 10_000
MAX_URL_BYTES = 2048
KNOWN_CAPABILITIES = {"pointer-position", "pointer-buttons", "window-rectangles", "window-state", "local-clock"}
PACKAGE_ID = re.compile(r"^[a-z0-9]+(?:[.-][a-z0-9]+)+$")
TAG = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
FEATURE = re.compile(r"^[a-z0-9][a-z0-9./-]*$")
SEMVER = re.compile(
    r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)"
    r"(?:-((?:0|[1-9]\d*|\d*[a-zA-Z-][0-9a-zA-Z-]*)(?:\.(?:0|[1-9]\d*|\d*[a-zA-Z-][0-9a-zA-Z-]*))*))?"
    r"(?:\+([0-9a-zA-Z-]+(?:\.[0-9a-zA-Z-]+)*))?$"
)
LOCAL_HOST_SUFFIXES = (".localhost", ".local", ".internal", ".lan", ".home", ".corp", ".intranet", ".home.arpa")
LOCAL_HOSTS = {"localhost", "localhost.localdomain", "ip6-localhost", "ip6-loopback"}


class Diagnostic:
    """One deterministic validation failure: stable code, exact JSON path and fixed message."""

    __slots__ = ("code", "path", "message")

    def __init__(self, code: str, path: str, message: str) -> None:
        self.code, self.path, self.message = code, path, message

    def __repr__(self) -> str:
        return f"{self.code} at {self.path}: {self.message}"

    def as_tuple(self) -> tuple[str, str]:
        return self.code, self.path


class Result:
    def __init__(self) -> None:
        self.diagnostics: list[Diagnostic] = []
        self.catalog: dict[str, Any] | None = None
        self.key_id: str | None = None
        self.freshness: str | None = None

    @property
    def ok(self) -> bool:
        return not self.diagnostics

    def add(self, code: str, path: str, message: str) -> None:
        self.diagnostics.append(Diagnostic(code, path, message))


def _load_module(filename: str):
    name = filename.removesuffix(".py").replace("-", "_")
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, Path(__file__).resolve().with_name(filename))
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


# --- Layer 1: bounded strict JSON ---------------------------------------------------------------


_DEPTH_TOKEN = re.compile(rb'"(?:[^"\\]|\\.)*"?|[\[\]{}]', re.S)
_CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f]")


def json_depth_exceeds(raw: bytes, limit: int = MAX_JSON_DEPTH) -> bool:
    """Same result as the application's byte scanner (string contents are skipped), at C speed."""
    depth = 0
    for token in _DEPTH_TOKEN.finditer(raw):
        char = token.group()[:1]
        if char in (b"{", b"["):
            depth += 1
            if depth > limit:
                return True
        elif char in (b"}", b"]"):
            depth = max(0, depth - 1)
    return False


class _StrictJsonError(ValueError):
    pass


def strict_loads(text: str) -> Any:
    def unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for key, value in pairs:
            if key in result:
                raise _StrictJsonError(f"duplicate key {key!r}")
            result[key] = value
        return result

    def no_constant(name: str) -> Any:
        raise _StrictJsonError(f"{name} is not JSON")

    return json.loads(text, object_pairs_hook=unique, parse_constant=no_constant)


# --- Layer 2: closed JSON Schema subset ---------------------------------------------------------

_SUPPORTED_KEYWORDS = {
    "$schema", "$id", "$comment", "title", "description", "type", "const", "enum", "properties",
    "required", "additionalProperties", "items", "minItems", "maxItems", "minLength", "maxLength",
    "pattern", "minimum", "maximum", "format",
}


def load_schema(path: Path = SCHEMA_PATH) -> dict[str, Any]:
    schema = strict_loads(path.read_text(encoding="utf-8"))
    _check_schema_keywords(schema, "#")
    return schema


def _check_schema_keywords(node: Any, where: str) -> None:
    """Fails closed when the schema uses a keyword this evaluator would silently ignore."""
    if not isinstance(node, dict):
        raise ValueError(f"{where}: schema node must be an object")
    unknown = set(node) - _SUPPORTED_KEYWORDS
    if unknown:
        raise ValueError(f"{where}: unsupported schema keyword(s) {sorted(unknown)}")
    for name, child in node.get("properties", {}).items():
        _check_schema_keywords(child, f"{where}/properties/{name}")
    if "items" in node:
        _check_schema_keywords(node["items"], f"{where}/items")


def _type_ok(value: Any, expected: str) -> bool:
    if expected == "object":
        return isinstance(value, dict)
    if expected == "array":
        return isinstance(value, list)
    if expected == "string":
        return isinstance(value, str)
    if expected == "integer":
        # Stricter than JSON Schema (1.0 is not an integer here), matching the u64 parser.
        return isinstance(value, int) and not isinstance(value, bool)
    if expected == "boolean":
        return isinstance(value, bool)
    raise ValueError(f"unsupported schema type {expected!r}")


def evaluate_schema(schema: dict[str, Any], value: Any, path: str, result: Result) -> None:
    if "type" in schema and not _type_ok(value, schema["type"]):
        result.add("wrong_type", path, f"must be of type {schema['type']}")
        return
    if "const" in schema and value != schema["const"]:
        result.add("schema_violation", path, f"must equal {schema['const']!r}")
        return
    if "enum" in schema and value not in schema["enum"]:
        result.add("schema_violation", path, f"must be one of {schema['enum']}")
        return
    if isinstance(value, str):
        if "minLength" in schema and len(value) < schema["minLength"] or "maxLength" in schema and len(value) > schema["maxLength"]:
            result.add("schema_violation", path, "string length is outside the schema bounds")
        if "pattern" in schema and not re.search(schema["pattern"], value):
            result.add("schema_violation", path, "string does not match the schema pattern")
    elif isinstance(value, int) and not isinstance(value, bool):
        if "minimum" in schema and value < schema["minimum"] or "maximum" in schema and value > schema["maximum"]:
            result.add("schema_violation", path, "integer is outside the schema bounds")
    elif isinstance(value, list):
        too_many = "maxItems" in schema and len(value) > schema["maxItems"]
        if too_many and path == "$.entries":
            result.add("too_many_entries", path, f"catalog has more than {schema['maxItems']} entries")
            return
        if too_many or "minItems" in schema and len(value) < schema["minItems"]:
            result.add("schema_violation", path, "array length is outside the schema bounds")
            return
        if "items" in schema:
            for index, item in enumerate(value):
                evaluate_schema(schema["items"], item, f"{path}[{index}]", result)
    elif isinstance(value, dict):
        properties = schema.get("properties", {})
        for name in value:
            if name not in properties and schema.get("additionalProperties") is False:
                result.add("unknown_field", f"{path}.{name}", "field is not part of the closed schema")
        for name in schema.get("required", []):
            if name not in value:
                result.add("missing_field", f"{path}.{name}", "required field is missing")
        for name, child in properties.items():
            if name in value:
                evaluate_schema(child, value[name], f"{path}.{name}", result)


# --- Layer 3: semantics -------------------------------------------------------------------------


def parse_utc(value: str) -> int | None:
    """Strict ``YYYY-MM-DDTHH:MM:SS[.fraction]Z`` real UTC instant -> Unix seconds (app-identical)."""
    if not isinstance(value, str) or not value.isascii() or len(value) < 20 or not value.endswith("Z"):
        return None
    if value[4] != "-" or value[7] != "-" or value[10] != "T" or value[13] != ":" or value[16] != ":":
        return None
    fields = (value[0:4], value[5:7], value[8:10], value[11:13], value[14:16], value[17:19])
    if not all(part.isdigit() and part.isascii() for part in fields):
        return None
    year, month, day, hour, minute, second = (int(part) for part in fields)
    fraction = value[19:-1]
    if fraction and (fraction[0] != "." or len(fraction) < 2 or not fraction[1:].isdigit()):
        return None
    leap = year % 4 == 0 and year % 100 != 0 or year % 400 == 0
    month_days = {1: 31, 2: 29 if leap else 28, 3: 31, 4: 30, 5: 31, 6: 30, 7: 31, 8: 31, 9: 30, 10: 31, 11: 30, 12: 31}
    if month not in month_days or year < 1 or not 1 <= day <= month_days[month] or hour > 23 or minute > 59 or second > 59:
        return None
    y = year - 1 if month <= 2 else year
    era = y // 400
    yoe = y - era * 400
    mp = (month + 9) % 12
    doy = (153 * mp + 2) // 5 + day - 1
    doe = yoe * 365 + yoe // 4 - yoe // 100 + doy
    return (era * 146_097 + doe - 719_468) * 86_400 + hour * 3600 + minute * 60 + second


def semver_key(value: str) -> tuple[int, int, int, str] | None:
    match = SEMVER.fullmatch(value) if isinstance(value, str) else None
    if not match:
        return None
    return int(match[1]), int(match[2]), int(match[3]), match[4] or ""


def semver_precedence(value: str) -> tuple[Any, ...] | None:
    """SemVer 2.0.0 precedence key: numeric core, a release after its prereleases, prerelease identifiers
    compared numerically when numeric and in ASCII order otherwise, build metadata ignored."""
    key = semver_key(value)
    if key is None:
        return None
    major, minor, patch, prerelease = key
    if not prerelease:
        return major, minor, patch, (1,)
    identifiers = tuple((0, int(part), "") if part.isdigit() else (1, 0, part) for part in prerelease.split("."))
    return major, minor, patch, (0, identifiers)


def _has_control(text: str) -> bool:
    return _CONTROL.search(text) is not None


def _walk_text(value: Any, path: str, result: Result) -> None:
    if isinstance(value, str):
        if _has_control(value):
            result.add("schema_violation", path, "control characters are not allowed")
    elif isinstance(value, list):
        for index, item in enumerate(value):
            _walk_text(item, f"{path}[{index}]", result)
    elif isinstance(value, dict):
        for key, item in value.items():
            _walk_text(item, f"{path}.{key}", result)


def url_host(url: str) -> str | None:
    if not url.startswith("https://"):
        return None
    authority = re.split(r"[/?#]", url[len("https://"):], maxsplit=1)[0]
    host, _, port = authority.rpartition(":")
    if not host or not port.isdigit():
        host = authority
    return host.lower()


def valid_https_url(url: str) -> bool:
    if any(ord(char) <= 0x20 or ord(char) == 0x7F or char == "\\" or ord(char) > 0x7F for char in url):
        return False
    if not url.startswith("https://"):
        return False
    authority = re.split(r"[/?#]", url[len("https://"):], maxsplit=1)[0]
    return bool(authority) and "@" not in authority and bool(url_host(url))


def is_placeholder(file: dict[str, Any]) -> bool:
    host = url_host(file.get("url", "")) or ""
    digest = file.get("sha256", "")
    return host == "invalid" or host.endswith(".invalid") or (len(digest) == 64 and len(set(digest)) == 1)


def _list_semantics(items: list[str], path: str, syntax: re.Pattern[str], result: Result) -> None:
    seen: set[str] = set()
    for index, item in enumerate(items):
        if not syntax.fullmatch(item):
            result.add("schema_violation", f"{path}[{index}]", "item violates its syntax rule")
        if item in seen:
            result.add("schema_violation", f"{path}[{index}]", "duplicate array item")
        seen.add(item)


def _remote_semantics(file: dict[str, Any], path: str, result: Result) -> None:
    url = file["url"]
    if len(url.encode("utf-8")) > MAX_URL_BYTES:
        result.add("invalid_url", f"{path}.url", "url exceeds 2048 bytes")
    elif not valid_https_url(url):
        result.add("invalid_url", f"{path}.url", "url must be https without userinfo, whitespace or control characters")
    if not re.fullmatch(r"[0-9a-f]{64}", file["sha256"]):
        result.add("schema_violation", f"{path}.sha256", "sha256 must be 64 lowercase hex characters")


def check_semantics(catalog: dict[str, Any], result: Result) -> None:
    _walk_text(catalog, "$", result)
    published = parse_utc(catalog["published_at"])
    expires = parse_utc(catalog["expires_at"])
    if published is None:
        result.add("invalid_timestamp", "$.published_at", "not a real UTC instant (YYYY-MM-DDTHH:MM:SS[.f]Z)")
    if expires is None:
        result.add("invalid_timestamp", "$.expires_at", "not a real UTC instant (YYYY-MM-DDTHH:MM:SS[.f]Z)")
    if published is not None and expires is not None and expires <= published:
        result.add("timestamp_order", "$.expires_at", "expires_at must be after published_at")
    seen: dict[tuple[str, int, int, int, str], int] = {}
    for index, entry in enumerate(catalog["entries"]):
        at = f"$.entries[{index}]"
        if not PACKAGE_ID.fullmatch(entry["id"]):
            result.add("schema_violation", f"{at}.id", "id violates package ID syntax")
        version = semver_key(entry["version"])
        if version is None:
            result.add("schema_violation", f"{at}.version", "version is not valid SemVer")
        if semver_key(entry["engine_min_version"]) is None:
            result.add("schema_violation", f"{at}.engine_min_version", "engine_min_version is not valid SemVer")
        _list_semantics(entry["authors"], f"{at}.authors", re.compile(r"(?s).+"), result)
        _list_semantics(entry["tags"], f"{at}.tags", TAG, result)
        for field in ("features_required", "capabilities_required", "capabilities_optional"):
            _list_semantics(entry[field], f"{at}.{field}", FEATURE, result)
        overlap = sorted(set(entry["capabilities_required"]) & set(entry["capabilities_optional"]))
        if overlap:
            result.add("schema_violation", f"{at}.capabilities_optional", "a capability cannot be both required and optional")
        if (entry["source_kind"] == "scene") != ("scene-v1" in entry["features_required"]):
            result.add("source_feature_mismatch", f"{at}.features_required", "scene-v1 must be required exactly for scene source kind")
        _remote_semantics(entry["package"], f"{at}.package", result)
        if "preview" in entry:
            _remote_semantics(entry["preview"], f"{at}.preview", result)
        if version is not None:
            key = (entry["id"], *version)
            if key in seen:
                result.add("duplicate_entry", f"{at}.id", f"duplicate id and version pair (first at $.entries[{seen[key]}])")
            else:
                seen[key] = index


# --- Layer 4: curated policy --------------------------------------------------------------------


def load_origins(path: Path = ORIGINS_PATH) -> list[dict[str, str]]:
    document = strict_loads(path.read_text(encoding="utf-8"))
    if not isinstance(document, dict) or document.get("policy_version") != 1:
        raise ValueError(f"{path}: policy_version must be 1")
    origins = document.get("artifact_origins")
    if not isinstance(origins, list) or not origins:
        raise ValueError(f"{path}: artifact_origins must be a non-empty list")
    for record in origins:
        if not isinstance(record, dict) or not {"origin", "path_prefix"} <= set(record):
            raise ValueError(f"{path}: each artifact origin needs origin and path_prefix")
        if not re.fullmatch(r"https://[a-z0-9.-]+", record["origin"]) or not record["path_prefix"].startswith("/"):
            raise ValueError(f"{path}: {record['origin']!r} must be https://host and path_prefix absolute")
    return origins


def private_target(host: str) -> str | None:
    """Explains why a host is a local or private target, or returns None for a public DNS name."""
    bare = host.strip("[]")
    try:
        address = ipaddress.ip_address(bare)
    except ValueError:
        address = None
    if address is not None:
        mapped = getattr(address, "ipv4_mapped", None)
        if mapped is not None:
            address = mapped
        if not address.is_global or address.is_multicast:
            return f"private or special-purpose address {bare}"
        return f"IP literal {bare} (catalog artifacts use approved DNS origins only)"
    if re.fullmatch(r"[0-9.]+", bare) or re.fullmatch(r"0x[0-9a-f.x]+", bare):
        return f"numeric host {bare} resolves to an address literal"
    if bare in LOCAL_HOSTS or bare.endswith(LOCAL_HOST_SUFFIXES) or "." not in bare:
        return f"local-only host name {bare}"
    return None


def check_curated(catalog: dict[str, Any], origins: list[dict[str, str]], result: Result) -> None:
    previous: tuple[str, tuple[Any, ...]] | None = None
    for index, entry in enumerate(catalog["entries"]):
        at = f"$.entries[{index}]"
        for name in entry["capabilities_required"] + entry["capabilities_optional"]:
            if name not in KNOWN_CAPABILITIES:
                result.add("unknown_capability", f"{at}", f"capability {name!r} is not a known engine capability")
        for field in ("package", "preview"):
            file = entry.get(field)
            if not isinstance(file, dict):
                continue
            where = f"{at}.{field}.url"
            if is_placeholder(file):
                result.add("placeholder_artifact", f"{at}.{field}", "documentation placeholder origin or digest is not a release receipt")
                continue
            url = file["url"]
            if not valid_https_url(url):
                continue
            host = url_host(url) or ""
            reason = private_target(host)
            if reason:
                result.add("private_address", where, reason)
                continue
            parts = urlsplit(url)
            if parts.query or parts.fragment or "#" in url or "?" in url:
                result.add("unapproved_origin", where, "artifact URLs carry no query string or fragment")
                continue
            origin = f"https://{parts.netloc.lower()}"
            if not any(origin == rule["origin"] and parts.path.startswith(rule["path_prefix"]) for rule in origins):
                result.add("unapproved_origin", where, f"{origin} with this path is not an approved artifact origin")
            elif "/../" in parts.path or parts.path.endswith("/..") or "/./" in parts.path or "%2f" in parts.path.lower():
                result.add("unapproved_origin", where, "artifact URL path must not contain dot segments or encoded slashes")
        version = semver_precedence(entry["version"])
        if version is not None:
            current = (entry["id"], version)
            if previous is not None and current <= previous:
                result.add("entry_order", f"{at}", "curated entries must be sorted by (id, version) with no repeats")
            previous = current


# --- Driver -------------------------------------------------------------------------------------


def validate_bytes(
    raw: bytes,
    *,
    policy: str = "curated",
    schema: dict[str, Any] | None = None,
    origins: list[dict[str, str]] | None = None,
    envelope: bytes | None = None,
    trusted_keys: dict[str, dict[str, object]] | None = None,
    accepted_sequence: int | None = None,
    now: int | None = None,
) -> Result:
    """Validates exact catalog bytes; returns every deterministic diagnostic in document order."""
    result = Result()
    if len(raw) > MAX_CATALOG_BYTES:
        result.add("catalog_too_large", "$", "catalog exceeds 16 MiB")
        return result
    if envelope is not None:
        signature = _load_module("catalog-signature.py")
        try:
            result.key_id = signature.verify(raw, envelope, trusted_keys or {})
        except signature.SignatureError as exc:
            result.add(exc.code, exc.location, exc.message)
            return result
    try:
        text = raw.decode("utf-8")
    except UnicodeError:
        result.add("catalog_not_utf8", "$", "catalog is not valid UTF-8")
        return result
    if text.startswith("﻿"):
        result.add("json_malformed", "$", "a byte order mark is not allowed")
        return result
    if json_depth_exceeds(raw):
        result.add("json_too_deep", "$", "JSON nesting exceeds the catalog depth limit")
        return result
    try:
        document = strict_loads(text)
    except (_StrictJsonError, json.JSONDecodeError, RecursionError) as exc:
        result.add("json_malformed", "$", f"catalog is not a closed JSON document with unique keys ({exc})")
        return result
    evaluate_schema(schema or load_schema(), document, "$", result)
    if not result.ok:
        return result
    check_semantics(document, result)
    if result.ok and policy == "curated":
        check_curated(document, origins if origins is not None else load_origins(), result)
    if not result.ok:
        return result
    if accepted_sequence is not None and document["sequence"] < accepted_sequence:
        result.add("rollback", "$.sequence", "sequence is lower than the highest accepted sequence")
        return result
    if now is not None:
        published, expires = parse_utc(document["published_at"]), parse_utc(document["expires_at"])
        result.freshness = "not-yet-published" if now < published else "expired" if now >= expires else "fresh"
    result.catalog = document
    return result


def read_bounded(path: Path, limit: int = MAX_CATALOG_BYTES) -> bytes:
    """Reads at most ``limit + 1`` bytes so an oversized file is refused without loading it all."""
    with path.open("rb") as handle:
        return handle.read(limit + 1)


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("catalog", type=Path)
    parser.add_argument("--policy", choices=("curated", "structural"), default="curated",
                        help="curated (default) adds approved-origin, placeholder, capability and order rules")
    parser.add_argument("--signature", type=Path, help="detached catalog.sig envelope to verify first")
    parser.add_argument("--trusted-keys", type=Path, help="out-of-band trust file for --signature")
    parser.add_argument("--accepted-sequence", type=int, help="highest sequence already accepted (rollback check)")
    parser.add_argument("--now", help="UTC instant for the freshness report (YYYY-MM-DDTHH:MM:SSZ)")
    parser.add_argument("--json", action="store_true", help="print a machine-readable report")
    args = parser.parse_args(argv)
    if args.signature and not args.trusted_keys:
        parser.error("--signature requires --trusted-keys")
    now = parse_utc(args.now) if args.now else None
    if args.now and now is None:
        parser.error("--now must be a real UTC instant")
    trusted = None
    if args.trusted_keys:
        signature = _load_module("catalog-signature.py")
        try:
            trusted = signature.load_trusted_keys(args.trusted_keys)
        except signature.SignatureError as exc:
            print(f"FAIL {exc.code} at {exc.location}: {exc.message}", file=sys.stderr)
            return 1
    result = validate_bytes(
        read_bounded(args.catalog),
        policy=args.policy,
        envelope=read_bounded(args.signature, 4096) if args.signature else None,
        trusted_keys=trusted,
        accepted_sequence=args.accepted_sequence,
        now=now,
    )
    if args.json:
        print(json.dumps({
            "valid": result.ok,
            "policy": args.policy,
            "signature_key_id": result.key_id,
            "freshness": result.freshness,
            "entries": len(result.catalog["entries"]) if result.catalog else None,
            "diagnostics": [{"code": d.code, "path": d.path, "message": d.message} for d in result.diagnostics],
        }, indent=2))
    for diagnostic in result.diagnostics:
        print(f"ERROR {diagnostic!r}", file=sys.stderr)
    if not result.ok:
        print(f"FAIL: {args.catalog.name}: {len(result.diagnostics)} catalog error(s).", file=sys.stderr)
        return 1
    if not args.json:
        trust = f"signed by {result.key_id}" if result.key_id else "signature not checked"
        fresh = f"; freshness {result.freshness}" if result.freshness else ""
        if result.freshness == "expired":
            fresh += " (browsable with a warning; new remote installs blocked)"
        print(f"PASS: {args.catalog.name}: {len(result.catalog['entries'])} entr(ies), {args.policy} policy, {trust}{fresh}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
