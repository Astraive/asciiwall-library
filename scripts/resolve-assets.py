#!/usr/bin/env python3
"""Resolve only approved, digest-pinned recipe inputs within explicit budgets (LIB-004).

``wallpapers/<slug>/assets.lock.json`` lists every input a build fetches instead of committing it
(large original media lives in immutable versioned release storage, never in Git history)::

    {"lock_version": 1, "fetched": [{"path": "assets/aurora.png",
      "url": "https://github.com/Astraive/asciiwall-library/releases/download/sources-aurora-1/aurora.png",
      "version": "sources-aurora-1", "sha256": "<64 hex>", "size": 123456, "max_bytes": 131072,
      "media_type": "image/png", "license_ref": "assets/aurora.png"}]}

Original procedural recipes keep their sources checked in and lock nothing (``"fetched": []``).

Resolution runs in an isolated build-preparation phase and never writes into ``wallpapers/``:

1. **Lock checks** (no network): closed records, portable ``assets/`` paths, an approved HTTPS
   source origin and path prefix from ``schemas/approved-origins.json``, an immutable version that
   appears in the URL path, no mutable ``latest``/branch URLs, query strings, fragments, userinfo,
   ``file:`` or local targets, ``size <= max_bytes <=`` the hard ceiling, count and total-byte
   budgets, and a complete rights-ledger record (LLEG-002) whose digest equals the lock. A rights
   failure blocks the build even when the bytes would match.
2. **Cache**: a content-addressed cache entry is revalidated against the locked digest and byte
   limit before use; a mismatching entry is evicted and fetched again.
3. **Fetch**: every redirect hop must itself be approved (at most three), a declared
   ``Content-Length`` above ``max_bytes`` aborts before reading, the stream aborts the moment it
   exceeds ``max_bytes`` or the deadline, bytes land in a temporary file that is deleted on any
   failure or cancellation, and only a complete file with the exact size and SHA-256 is atomically
   moved into the cache.
4. **Materialize**: verified bytes are copied into the build staging directory and a resolution
   receipt records each asset's origin, digest, size and cache outcome.

Lock metadata is never proof of rights. Every failure names the asset and the action that fixes it.
Stdlib only; executes nothing it downloads.
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass
import hashlib
import importlib.util
import ipaddress
import json
import os
from pathlib import Path
import re
import shutil
import ssl
import sys
import tempfile
import time
from typing import Any, Callable, Protocol
from urllib.parse import urljoin, urlsplit
import urllib.error
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
ORIGINS_PATH = ROOT / "schemas" / "approved-origins.json"
LOCK_NAME = "assets.lock.json"
RECORD_KEYS = {"path", "url", "version", "sha256", "size", "max_bytes", "media_type", "license_ref"}
HEX64 = re.compile(r"^[0-9a-f]{64}$")
ASSET_PATH = re.compile(r"^assets/[a-z0-9][a-z0-9._-]*(?:/[a-z0-9][a-z0-9._-]*)*$")
VERSION = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,79}$")
MUTABLE_SEGMENTS = {"latest", "nightly", "main", "master", "head", "current", "snapshot", "trunk", "develop", "dev", "tip"}
MEDIA_TYPES = {
    ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webm": "video/webm",
    ".ascii-clip": "application/vnd.asciiwall.ascii-clip", ".txt": "text/plain", ".json": "application/json",
}
CHUNK = 64 * 1024
MAX_REDIRECTS = 3


class ResolveError(Exception):
    """A blocking failure with a stable code, the asset it concerns and the fixing action."""

    def __init__(self, code: str, asset: str, message: str, action: str) -> None:
        super().__init__(f"{code} {asset}: {message} (action: {action})")
        self.code, self.asset, self.message, self.action = code, asset, message, action


@dataclass(frozen=True)
class Policy:
    source_origins: tuple[tuple[str, str], ...]
    redirect_origins: tuple[str, ...]
    max_source_bytes: int
    reviewed_source_bytes: int
    max_fetched_assets: int
    max_fetch_seconds: float
    # Test-only escape hatch for loopback http fixtures; never read from the policy file.
    allow_insecure_loopback: bool = False


def load_policy(path: Path = ORIGINS_PATH) -> Policy:
    document = json.loads(path.read_text(encoding="utf-8"))
    limits = document["limits"]
    origins = tuple((rule["origin"], rule["path_prefix"]) for rule in document["source_origins"])
    for origin, prefix in origins:
        if not re.fullmatch(r"https://[a-z0-9.-]+", origin) or not prefix.startswith("/"):
            raise ValueError(f"{path}: source origin {origin!r} must be https://host with an absolute path prefix")
    return Policy(
        source_origins=origins,
        redirect_origins=tuple(rule["origin"] for rule in document["redirect_origins"]),
        max_source_bytes=int(limits["max_source_bytes"]),
        reviewed_source_bytes=int(limits["reviewed_source_bytes"]),
        max_fetched_assets=int(limits["max_fetched_assets"]),
        max_fetch_seconds=float(limits["max_fetch_seconds"]),
    )


# --- Lock checks -------------------------------------------------------------------------------


@dataclass(frozen=True)
class LockRecord:
    path: str
    url: str
    version: str
    sha256: str
    size: int
    max_bytes: int
    media_type: str
    license_ref: str


def _strict(raw: bytes) -> Any:
    def unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for key, value in pairs:
            if key in result:
                raise ValueError(f"duplicate key {key!r}")
            result[key] = value
        return result

    return json.loads(raw.decode("utf-8"), object_pairs_hook=unique)


def _local_target(host: str) -> bool:
    bare = host.strip("[]")
    try:
        ipaddress.ip_address(bare)
    except ValueError:
        return bare in {"localhost"} or bare.endswith((".localhost", ".local", ".internal", ".lan", ".home.arpa")) or "." not in bare
    return True  # any IP literal: sources come from approved DNS origins only


def url_problem(url: str, policy: Policy, *, redirect: bool = False) -> tuple[str, str] | None:
    """Returns (code, reason) when a URL may not be fetched, else None."""
    if any(ord(char) <= 0x20 or ord(char) >= 0x7F or char == "\\" for char in url):
        return "E-LOCK-URL", "URL contains whitespace, control, non-ASCII or backslash characters"
    parts = urlsplit(url)
    loopback_test = (policy.allow_insecure_loopback and parts.scheme == "http"
                     and parts.hostname in {"127.0.0.1", "::1"})
    if parts.scheme != "https" and not loopback_test:
        return "E-LOCK-URL", "only https URLs are fetched (no file:, http: or other schemes)"
    if parts.username is not None or parts.password is not None or "@" in parts.netloc:
        return "E-LOCK-URL", "URL userinfo is not allowed"
    if parts.query or parts.fragment or "?" in url or "#" in url:
        return "E-LOCK-MUTABLE", "query strings and fragments make a URL mutable"
    host = (parts.hostname or "").lower()
    if not host:
        return "E-LOCK-URL", "URL has no host"
    if not loopback_test and _local_target(host):
        return "E-LOCK-ORIGIN", f"{host} is a local, private or address-literal target"
    segments = [segment for segment in parts.path.split("/") if segment]
    if any(segment in {".", ".."} for segment in segments) or "%2f" in parts.path.lower() or "%2e" in parts.path.lower():
        return "E-LOCK-URL", "URL path has dot segments or encoded separators"
    origin = f"{parts.scheme}://{parts.netloc.lower()}"
    if redirect:
        if origin not in policy.redirect_origins and not any(origin == o for o, _ in policy.source_origins) and not loopback_test:
            return "E-FETCH-REDIRECT", f"redirect to unapproved origin {origin}"
        return None
    if host == "raw.githubusercontent.com" or any(segment.lower() in MUTABLE_SEGMENTS for segment in segments):
        return "E-LOCK-MUTABLE", "URL names a mutable branch or latest alias"
    if not loopback_test and not any(origin == o and parts.path.startswith(prefix) for o, prefix in policy.source_origins):
        return "E-LOCK-ORIGIN", f"{origin}{parts.path} is not under an approved source origin"
    if loopback_test and not any(parts.path.startswith(prefix) for _, prefix in policy.source_origins):
        return "E-LOCK-ORIGIN", "loopback test URL is not under an approved path prefix"
    return None


def parse_lock(recipe: Path, policy: Policy) -> list[LockRecord]:
    path = recipe / LOCK_NAME
    with path.open("rb") as handle:
        raw = handle.read((1 << 20) + 1)
    if len(raw) > 1 << 20:
        raise ResolveError("E-LOCK-SHAPE", LOCK_NAME, "lock exceeds 1 MiB", "split or trim the lock")
    try:
        document = _strict(raw)
    except (UnicodeError, ValueError) as exc:
        raise ResolveError("E-LOCK-SHAPE", LOCK_NAME, f"not strict JSON ({exc})", "fix the lock JSON") from None
    if not isinstance(document, dict) or set(document) != {"lock_version", "fetched"} or document["lock_version"] != 1 \
            or not isinstance(document["fetched"], list):
        raise ResolveError("E-LOCK-SHAPE", LOCK_NAME, "lock must be {lock_version: 1, fetched: [...]}", "fix the lock root")
    if len(document["fetched"]) > policy.max_fetched_assets:
        raise ResolveError("E-LOCK-BUDGET", LOCK_NAME, f"more than {policy.max_fetched_assets} fetched inputs",
                           "reduce the number of fetched inputs")
    records: list[LockRecord] = []
    seen: set[str] = set()
    total = 0
    for index, item in enumerate(document["fetched"]):
        where = f"{LOCK_NAME} fetched[{index}]"
        if not isinstance(item, dict) or set(item) != RECORD_KEYS:
            raise ResolveError("E-LOCK-SHAPE", where, f"record must hold exactly {sorted(RECORD_KEYS)}",
                               "use the closed lock record (dependency-install and script keys are never allowed)")
        asset = item["path"] if isinstance(item["path"], str) else where
        if not isinstance(item["path"], str) or not ASSET_PATH.fullmatch(item["path"]) or len(item["path"]) > 240 \
                or ".." in item["path"].split("/"):
            raise ResolveError("E-LOCK-PATH", asset, "path must be a portable lowercase assets/ path", "rename the asset")
        if item["path"] in seen:
            raise ResolveError("E-LOCK-PATH", asset, "duplicate locked path", "lock each asset once")
        seen.add(item["path"])
        if not isinstance(item["url"], str) or len(item["url"]) > 2048:
            raise ResolveError("E-LOCK-URL", asset, "url must be text of at most 2048 characters", "fix the url")
        problem = url_problem(item["url"], policy)
        if problem:
            raise ResolveError(problem[0], asset, problem[1], "pin an immutable versioned asset on an approved origin")
        if not isinstance(item["version"], str) or not VERSION.fullmatch(item["version"]) \
                or item["version"].lower() in MUTABLE_SEGMENTS or item["version"] not in urlsplit(item["url"]).path.split("/"):
            raise ResolveError("E-LOCK-MUTABLE", asset, "version must be an immutable release name that appears in the URL path",
                               "pin the exact release tag the bytes were uploaded under")
        if not isinstance(item["sha256"], str) or not HEX64.fullmatch(item["sha256"]):
            raise ResolveError("E-LOCK-SHAPE", asset, "sha256 must be 64 lowercase hex", "record the reviewed digest")
        for key in ("size", "max_bytes"):
            if not isinstance(item[key], int) or isinstance(item[key], bool) or item[key] < 1:
                raise ResolveError("E-LOCK-SHAPE", asset, f"{key} must be a positive integer", f"record {key}")
        if item["size"] > item["max_bytes"] or item["max_bytes"] > policy.max_source_bytes:
            raise ResolveError("E-LOCK-BUDGET", asset,
                               f"size {item['size']} must be <= max_bytes {item['max_bytes']} <= {policy.max_source_bytes}",
                               "lower the ceiling or keep the source under the hard limit")
        suffix = "." + item["path"].rsplit(".", 1)[-1] if "." in item["path"] else ""
        if item["path"].endswith(".ascii-clip"):
            suffix = ".ascii-clip"
        if MEDIA_TYPES.get(suffix) != item["media_type"]:
            raise ResolveError("E-LOCK-SHAPE", asset, f"media_type must be {MEDIA_TYPES.get(suffix)!r} for this extension",
                               "use a permitted media file type")
        if item["license_ref"] != item["path"]:
            raise ResolveError("E-LOCK-RIGHTS", asset, "license_ref must name this asset's rights-ledger record",
                               "set license_ref to the asset path and add the ledger record")
        total += item["size"]
        records.append(LockRecord(**item))
    if total > policy.reviewed_source_bytes:
        raise ResolveError("E-LOCK-BUDGET", LOCK_NAME,
                           f"locked inputs total {total} bytes, above the reviewed {policy.reviewed_source_bytes}",
                           "reduce source sizes or get a recorded maintainer budget decision")
    return records


def _load_script(filename: str):
    name = filename.removesuffix(".py").replace("-", "_")
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, Path(__file__).resolve().with_name(filename))
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def check_rights(recipe: Path, records: list[LockRecord]) -> None:
    """Every locked input needs a complete ledger record before any byte is fetched."""
    if not records:
        return
    findings = _load_script("check-attribution.py").ledger_findings(recipe)
    for record in records:
        blocking = [f for f in findings if f.asset == record.path]
        if blocking:
            first = blocking[0]
            raise ResolveError("E-LOCK-RIGHTS", record.path, f"rights ledger: {first.code} {first.message}", first.action)


# --- Transport ---------------------------------------------------------------------------------


class Response(Protocol):
    status: int
    headers: dict[str, str]

    def read(self, size: int) -> bytes: ...

    def close(self) -> None: ...


class Transport(Protocol):
    def open(self, url: str, timeout: float) -> Response: ...


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: ANN001
        return None


class _UrllibResponse:
    def __init__(self, raw: Any) -> None:
        self._raw = raw
        self.status = raw.status if hasattr(raw, "status") else raw.code
        self.headers = {key.lower(): value for key, value in raw.headers.items()}

    def read(self, size: int) -> bytes:
        return self._raw.read(size)

    def close(self) -> None:
        self._raw.close()


class UrllibTransport:
    """HTTPS with certificate and host verification, no automatic redirects, no proxies from the
    environment, no cookies and no credentials."""

    def __init__(self) -> None:
        context = ssl.create_default_context()
        self._opener = urllib.request.build_opener(
            _NoRedirect(), urllib.request.HTTPSHandler(context=context), urllib.request.ProxyHandler({})
        )

    def open(self, url: str, timeout: float) -> Response:
        request = urllib.request.Request(url, headers={"User-Agent": "asciiwall-library-resolver/1", "Accept-Encoding": "identity"})
        try:
            return _UrllibResponse(self._opener.open(request, timeout=timeout))
        except urllib.error.HTTPError as exc:
            return _UrllibResponse(exc)


# --- Resolution --------------------------------------------------------------------------------


def _hash_file(path: Path, limit: int) -> tuple[str, int] | None:
    digest, size = hashlib.sha256(), 0
    with path.open("rb") as handle:
        while True:
            chunk = handle.read(CHUNK)
            if not chunk:
                break
            size += len(chunk)
            if size > limit:
                return None
            digest.update(chunk)
    return digest.hexdigest(), size


def cache_path(cache: Path, digest: str) -> Path:
    return cache / "sha256" / digest[:2] / digest


def _fetch(record: LockRecord, cache: Path, policy: Policy, transport: Transport, deadline: float,
           cancelled: Callable[[], bool]) -> None:
    url = record.url
    response: Response | None = None
    for hop in range(MAX_REDIRECTS + 1):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise ResolveError("E-FETCH-TIMEOUT", record.path, "fetch deadline passed", "retry on a faster link")
        response = transport.open(url, timeout=min(60.0, remaining))
        if response.status in (301, 302, 303, 307, 308):
            location = response.headers.get("location", "")
            response.close()
            if hop == MAX_REDIRECTS:
                raise ResolveError("E-FETCH-REDIRECT", record.path, f"more than {MAX_REDIRECTS} redirects", "pin the final URL")
            next_url = urljoin(url, location)
            problem = url_problem(next_url, policy, redirect=True)
            if problem:
                raise ResolveError("E-FETCH-REDIRECT", record.path, problem[1], "approve the storage origin or pin another URL")
            url = next_url
            continue
        break
    assert response is not None
    try:
        if response.status != 200:
            raise ResolveError("E-FETCH-STATUS", record.path, f"HTTP {response.status}", "check the pinned URL still exists")
        declared = response.headers.get("content-length")
        if declared is not None and (not declared.isdigit() or int(declared) > record.max_bytes):
            raise ResolveError("E-FETCH-OVERSIZE", record.path, f"declared length {declared} exceeds max_bytes {record.max_bytes}",
                               "the origin serves different bytes than were reviewed")
        content_type = response.headers.get("content-type", "").split(";")[0].strip().lower()
        if content_type == "text/html" and record.media_type != "text/html":
            raise ResolveError("E-FETCH-STATUS", record.path, "the origin answered with an HTML page (captive portal?)",
                               "fetch from a direct network connection")
        temp_dir = cache / "tmp"
        temp_dir.mkdir(parents=True, exist_ok=True)
        handle = tempfile.NamedTemporaryFile(dir=temp_dir, prefix="partial-", delete=False)
        temp = Path(handle.name)
        try:
            digest, size = hashlib.sha256(), 0
            with handle:
                while True:
                    if cancelled():
                        raise ResolveError("E-FETCH-CANCELLED", record.path, "resolution was cancelled", "rerun the build")
                    if time.monotonic() > deadline:
                        raise ResolveError("E-FETCH-TIMEOUT", record.path, "fetch deadline passed", "retry on a faster link")
                    try:
                        chunk = response.read(CHUNK)
                    except (OSError, ValueError) as exc:
                        raise ResolveError("E-FETCH-INTERRUPTED", record.path, f"transfer interrupted ({exc})", "retry") from None
                    if not chunk:
                        break
                    size += len(chunk)
                    if size > record.max_bytes:
                        raise ResolveError("E-FETCH-OVERSIZE", record.path, f"stream exceeds max_bytes {record.max_bytes}",
                                           "the origin serves different bytes than were reviewed")
                    digest.update(chunk)
                    handle.write(chunk)
            if declared is not None and size != int(declared):
                raise ResolveError("E-FETCH-INTERRUPTED", record.path, f"received {size} of {declared} bytes", "retry")
            if size != record.size:
                raise ResolveError("E-FETCH-SIZE", record.path, f"received {size} bytes, locked {record.size}",
                                   "re-review the source before changing the lock")
            if digest.hexdigest() != record.sha256:
                raise ResolveError("E-FETCH-DIGEST", record.path, "SHA-256 differs from the locked digest",
                                   "re-review the source before changing the lock")
            final = cache_path(cache, record.sha256)
            final.parent.mkdir(parents=True, exist_ok=True)
            os.replace(temp, final)
        finally:
            if temp.exists():
                temp.unlink()
    finally:
        response.close()


def resolve(recipe: Path, out_dir: Path, cache: Path, policy: Policy | None = None, transport: Transport | None = None,
            *, cancelled: Callable[[], bool] = lambda: False) -> dict[str, Any]:
    """Checks, fetches or revalidates and materializes every locked input; returns a receipt."""
    policy = policy or load_policy()
    recipe, out_dir, cache = recipe.resolve(), out_dir.resolve(), cache.resolve()
    wallpapers = (ROOT / "wallpapers").resolve()
    for target, name in ((out_dir, "staging"), (cache, "cache")):
        if target == recipe or recipe in target.parents or wallpapers in target.parents or target == wallpapers:
            raise ResolveError("E-STAGING", name, "resolved bytes never enter a recipe or wallpapers/",
                               "use a build staging directory outside wallpapers/")
    records = parse_lock(recipe, policy)
    check_rights(recipe, records)
    deadline = time.monotonic() + policy.max_fetch_seconds
    results = []
    for record in records:
        entry = cache_path(cache, record.sha256)
        outcome = "fetched"
        if entry.is_file():
            checked = _hash_file(entry, record.max_bytes)
            if checked == (record.sha256, record.size):
                outcome = "cache-hit"
            else:
                entry.unlink()
                outcome = "cache-evicted-refetched"
        if outcome != "cache-hit":
            _fetch(record, cache, policy, transport or UrllibTransport(), deadline, cancelled)
            if _hash_file(entry, record.max_bytes) != (record.sha256, record.size):
                entry.unlink(missing_ok=True)
                raise ResolveError("E-FETCH-DIGEST", record.path, "cached bytes changed after verification", "rerun")
        destination = out_dir / record.path
        destination.parent.mkdir(parents=True, exist_ok=True)
        partial = destination.with_name(destination.name + ".partial")
        shutil.copyfile(entry, partial)
        if _hash_file(partial, record.max_bytes) != (record.sha256, record.size):
            partial.unlink(missing_ok=True)
            raise ResolveError("E-FETCH-DIGEST", record.path, "staged copy differs from the cache", "rerun")
        os.replace(partial, destination)
        results.append({"path": record.path, "url": record.url, "version": record.version, "sha256": record.sha256,
                        "size": record.size, "cache": outcome})
    return {"receipt_version": 1, "kind": "asset-resolution", "recipe": recipe.name, "assets": results}


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("recipe", type=Path)
    parser.add_argument("--check", action="store_true", help="check the lock and rights only; fetch nothing")
    parser.add_argument("--out", type=Path, help="staging directory for resolved inputs")
    parser.add_argument("--cache", type=Path, default=ROOT / "target" / "asset-cache")
    args = parser.parse_args(argv)
    policy = load_policy()
    try:
        if args.check:
            records = parse_lock(args.recipe, policy)
            check_rights(args.recipe, records)
            print(f"PASS: {args.recipe.name}: {len(records)} locked input(s) are approved, pinned and rights-checked.")
            return 0
        if args.out is None:
            parser.error("--out is required unless --check is given")
        receipt = resolve(args.recipe, args.out, args.cache, policy)
    except ResolveError as exc:
        print(f"FAIL {exc}", file=sys.stderr)
        return 1
    print(json.dumps(receipt, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
