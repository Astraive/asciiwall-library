#!/usr/bin/env python3
"""Optional offline collection bundle index: generator, verifier and importer handoff (LREL-005).

A bundle is a plain directory (or a copy on removable media) that needs no server:

    BUNDLE/bundle-index.json                  the separately versioned index (``bundle_version`` 1.0)
    BUNDLE/packages/<slug>-<version>.asciiwall
    BUNDLE/attribution/<slug>-<version>.txt

There is no ZIP, no URL and no file scheme: the remote catalog schema stays HTTPS-only and unchanged.
Ordinary multi-file ``.asciiwall`` import (the v1 kit, ``build-offline-kit.py``) remains the supported
baseline; a bundle is optional. The format, importer handoff and failure table are specified in
``docs/offline-bundle.md`` and the index shape in ``schemas/offline-bundle.schema.json``.

``build --release DIR --catalog catalog.json --out BUNDLE``
    Takes the ArtifactReceipts of a ``build-library.py build`` release, re-hashes every package and
    attribution file against its receipt and the catalog entry, keeps only members the (moderated)
    catalog lists, and writes a canonical index. Two builds of the same inputs are byte-identical.

``verify BUNDLE [--catalog FILE ...] [--installed FILE] [--now UTC] [--moderation]``
    The importer handoff. Nothing is installed. It bounds and strictly parses the index, enforces
    the declared and hard budgets, safe relative paths, exact inventory, sizes and digests,
    complete attribution, manifest identity, duplicate/conflicting identities, the signed catalog's
    entries and optionally installed versions and withheld hashes. It prints the verified plan.

``import BUNDLE --engine-bin EXE --data-root DIR [verify options]``
    ``verify``, then every member through the normal import validator into a scratch data root;
    only when all pass are they imported into the real data root, so a failure or cancel before the
    commit phase leaves the data root byte-identical.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import sys
import tempfile
from typing import Any, Callable
import zipfile

ROOT = Path(__file__).resolve().parents[1]
SCHEMA_PATH = ROOT / "schemas" / "offline-bundle.schema.json"
INDEX_NAME = "bundle-index.json"
BUNDLE_VERSION = "1.0"
MAX_INDEX_BYTES = 1024 * 1024
MAX_MEMBERS = 256
MAX_MEMBER_BYTES = 1024 * 1024 * 1024
MAX_TOTAL_BYTES = 8 * 1024 * 1024 * 1024
MAX_ATTRIBUTION_BYTES = 1024 * 1024
MAX_MANIFEST_BYTES = 1024 * 1024
MAX_INSTALLED = 100_000
MAX_INVENTORY = MAX_MEMBERS * 2 + 64
PACKAGE_PATH = re.compile(r"^packages/[a-z0-9][a-z0-9.-]{0,100}\.asciiwall$")
ATTRIBUTION_PATH = re.compile(r"^attribution/[a-z0-9][a-z0-9.-]{0,100}\.txt$")
SHA256 = re.compile(r"^[0-9a-f]{64}$")
RESERVED_NAMES = {"con", "prn", "aux", "nul", *(f"com{i}" for i in range(1, 10)), *(f"lpt{i}" for i in range(1, 10))}


class BundleError(Exception):
    def __init__(self, code: str, where: str, message: str) -> None:
        self.code, self.where = code, where
        super().__init__(f"[{code}] {where}: {message}")


def load_script(filename: str):
    name = filename.removesuffix(".py").replace("-", "_")
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / filename)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


validate_catalog = load_script("validate-catalog.py")
build_catalog = load_script("build-catalog.py")


def require(condition: bool, code: str, where: str, message: str) -> None:
    if not condition:
        raise BundleError(code, where, message)


# --------------------------------------------------------------------------------------------
# Safe relative paths and bounded reads.

def safe_member_path(path: object, kind: str, where: str) -> str:
    """A bundle path is lowercase ASCII ``packages/`` or ``attribution/`` plus one portable file name.

    The patterns already exclude separators other than ``/``, ``..``, absolute and drive-letter forms,
    NTFS stream and trailing-dot names, spaces and upper case (so no case-insensitive collisions).
    Device names that Windows resolves specially are refused on every platform.
    """
    pattern = PACKAGE_PATH if kind == "package" else ATTRIBUTION_PATH
    require(isinstance(path, str) and pattern.fullmatch(path) is not None, "E-PATH", where,
            f"{path!r} is not a contained, normalized relative {kind} path")
    stem = path.rsplit("/", 1)[1].split(".", 1)[0]
    require(stem not in RESERVED_NAMES and not path.rsplit("/", 1)[1].endswith("."), "E-PATH", where,
            f"{path!r} names a reserved device")
    return path


def is_link(path: Path) -> bool:
    return path.is_symlink() or (hasattr(path, "is_junction") and path.is_junction())


def read_bounded(path: Path, limit: int, where: str) -> bytes:
    require(not is_link(path) and path.is_file(), "E-MISSING-MEMBER", where, "file is missing or not a regular file")
    with path.open("rb") as handle:
        data = handle.read(limit + 1)
    require(len(data) <= limit, "E-BUDGET", where, f"exceeds {limit} bytes")
    return data


def digest_file(path: Path, expected_size: int, where: str) -> str:
    """Hashes at most ``expected_size + 1`` bytes, so a file that grew cannot be read in full."""
    require(not is_link(path) and path.is_file(), "E-MISSING-MEMBER", where, "file is missing or not a regular file")
    actual = path.stat().st_size
    require(actual == expected_size, "E-SIZE", where, f"is {actual} bytes, the index says {expected_size}")
    digest, seen = hashlib.sha256(), 0
    with path.open("rb") as handle:
        while chunk := handle.read(min(1 << 20, expected_size + 1 - seen) or 1):
            digest.update(chunk)
            seen += len(chunk)
            if seen > expected_size:
                raise BundleError("E-SIZE", where, "grew while it was being hashed")
    return digest.hexdigest()


def package_manifest(path: Path, where: str) -> dict:
    try:
        with zipfile.ZipFile(path) as archive:
            info = archive.getinfo("manifest.json")
            require(info.file_size <= MAX_MANIFEST_BYTES, "E-MANIFEST", where, "manifest.json exceeds 1 MiB")
            return build_catalog.strict_json(archive.read(info), f"{where}:manifest.json")
    except (zipfile.BadZipFile, KeyError, build_catalog.CatalogError) as exc:
        raise BundleError("E-MANIFEST", where, f"cannot read the package manifest ({exc})") from exc


# --------------------------------------------------------------------------------------------
# Canonical index.

MEMBER_ORDER = ("id", "version", "source_kind", "license", "authors", "package", "attribution", "provenance")
ROOT_ORDER = ("bundle_version", "bundle_id", "created_at", "source", "limits", "members")


def canonical_index(document: dict) -> bytes:
    ordered = {key: document[key] for key in ROOT_ORDER}
    ordered["members"] = [{key: member[key] for key in MEMBER_ORDER} for member in document["members"]]
    return (json.dumps(ordered, indent=2, ensure_ascii=False) + "\n").encode("utf-8")


def member_sort_key(member: dict) -> tuple:
    return member["id"], validate_catalog.semver_precedence(member["version"]) or ()


def assemble(out: Path, members: list[dict], files: dict[str, Path], *, bundle_id: str, created_at: str, source: dict,
             limits: dict) -> list[str]:
    """Writes a bundle from validated ``members`` and the source ``files`` (relative path -> file).

    The bundle is built in a scratch directory inside ``out`` and moved into place only when its
    own verifier accepts it, so a failed build leaves ``out`` empty.
    """
    require(not out.exists() or not any(out.iterdir()), "E-OUTPUT", out.name, "bundle directory must be new or empty")
    document = {"bundle_version": BUNDLE_VERSION, "bundle_id": bundle_id, "created_at": created_at, "source": source,
                "limits": limits, "members": sorted(members, key=member_sort_key)}
    out.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix=".bundle-", dir=out))
    try:
        for rel in sorted(files):
            (work / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(files[rel], work / rel)
        (work / INDEX_NAME).write_bytes(canonical_index(document))
        verify_bundle(work)
        for item in sorted(work.iterdir()):
            os.replace(item, out / item.name)
        return sorted(files)
    finally:
        shutil.rmtree(work, ignore_errors=True)


def build_bundle(release: Path, catalog_path: Path, out: Path, *, bundle_id: str, created_at: str | None = None,
                 limits: dict | None = None, only: set[str] | None = None,
                 withheld: list[dict] | None = None) -> tuple[list[str], list[str]]:
    """Derives a bundle from release receipts and the catalog. Returns ``(files, skipped_members)``.

    ``withheld`` (advisories and active rights disputes) removes exact hashes even if the catalog
    still lists them, so a bundle never carries bytes a newer moderation decision withholds.
    """
    blocked = {(w["package"]["id"], w["package"]["version"], w["package"]["sha256"]) for w in withheld or []}
    lock = load_script("verify-engine.py").load_lock()
    raw_catalog = read_bounded(catalog_path, validate_catalog.MAX_CATALOG_BYTES, catalog_path.name)
    checked = validate_catalog.validate_bytes(raw_catalog, policy="structural")
    require(checked.ok, "E-CATALOG", catalog_path.name, f"catalog is invalid: {checked.diagnostics[0]!r}" if checked.diagnostics else "")
    catalog = checked.catalog
    listed = {(e["id"], e["version"]): e for e in catalog["entries"]}
    receipts = sorted((release / "receipts").glob("*.json")) if (release / "receipts").is_dir() else []
    require(bool(receipts), "E-MISSING-MEMBER", "receipts", "no artifact receipts in the release")
    members: list[dict] = []
    files: dict[str, Path] = {}
    skipped: list[str] = []
    try:
        for path in receipts:
            where = f"receipts/{path.name}"
            raw = build_catalog.read_bounded(path, build_catalog.MAX_RECEIPT_BYTES, where)
            receipt = build_catalog.strict_json(raw, where)
            build_catalog.check_receipt_shape(receipt, where, lock)
            package = receipt["package"]
            if only is not None and f"{package['id']}@{package['version']}" not in only:
                continue
            entry = listed.get((package["id"], package["version"]))
            if entry is None or entry["package"]["sha256"] != receipt["artifact"]["sha256"] or \
                    (package["id"], package["version"], receipt["artifact"]["sha256"]) in blocked:
                skipped.append(f"{package['id']}@{package['version']}")  # moderated out, superseded or unlisted: never bundled
                continue
            built = build_catalog.entry_from(receipt, release, "library-bundle", where)
            artifact, attribution = receipt["artifact"], receipt["attribution"]
            members.append({
                "id": built["id"], "version": built["version"], "source_kind": built["source_kind"], "license": built["license"],
                "authors": built["authors"],
                "package": {"path": artifact["path"], "sha256": artifact["sha256"], "size": artifact["size"]},
                "attribution": {"path": attribution["path"], "sha256": attribution["sha256"], "size": attribution["size"]},
                "provenance": {"receipt_sha256": hashlib.sha256(raw).hexdigest(), "source_revision": receipt["source"]["revision"],
                               "engine_commit": receipt["engine"]["commit"]},
            })
            for item in (artifact, attribution):
                require(item["path"] not in files, "E-DUPLICATE-PATH", item["path"], "two receipts name the same file")
                digest = build_catalog.file_digest(release / item["path"], item["path"])
                require(digest == (item["sha256"], item["size"]), "E-DIGEST", item["path"], "bytes changed after the receipt was created")
                files[item["path"]] = release / item["path"]
    except build_catalog.CatalogError as exc:
        raise BundleError(exc.code, exc.where, str(exc)) from exc
    require(bool(members), "E-EMPTY", "members", "no receipt matches an entry of the catalog")
    source = {"catalog_id": catalog["catalog_id"], "sequence": catalog["sequence"],
              "catalog_sha256": hashlib.sha256(raw_catalog).hexdigest(), "published_at": catalog["published_at"],
              "expires_at": catalog["expires_at"]}
    declared = limits or {"max_members": MAX_MEMBERS, "max_member_bytes": MAX_MEMBER_BYTES, "max_total_bytes": MAX_TOTAL_BYTES}
    return assemble(out, members, files, bundle_id=bundle_id, created_at=created_at or catalog["published_at"],
                    source=source, limits=declared), skipped


# --------------------------------------------------------------------------------------------
# Verification (the importer handoff).

def load_index(bundle: Path) -> tuple[dict, bytes]:
    require(bundle.is_dir() and not is_link(bundle), "E-MISSING-MEMBER", bundle.name, "bundle must be a directory")
    raw = read_bounded(bundle / INDEX_NAME, MAX_INDEX_BYTES, INDEX_NAME)
    if validate_catalog.json_depth_exceeds(raw, 6):
        raise BundleError("E-INDEX", INDEX_NAME, "JSON nesting exceeds the index depth limit")
    try:
        text = raw.decode("utf-8")
        require(not text.startswith("﻿"), "E-INDEX", INDEX_NAME, "a byte order mark is not allowed")
        document = validate_catalog.strict_loads(text)
    except (UnicodeError, ValueError, RecursionError) as exc:
        raise BundleError("E-INDEX", INDEX_NAME, f"not strict UTF-8 JSON with unique keys ({exc})") from exc
    result = validate_catalog.Result()
    validate_catalog.evaluate_schema(validate_catalog.load_schema(SCHEMA_PATH), document, "$", result)
    if not result.ok:
        first = result.diagnostics[0]
        # A path that fails the schema pattern is a containment failure (traversal, absolute, URL, ...).
        code = "E-PATH" if re.fullmatch(r"\$\.members\[\d+\]\.(?:package|attribution)\.path", first.path) else "E-SCHEMA"
        raise BundleError(code, INDEX_NAME, f"{first.code} at {first.path}: {first.message}")
    return document, raw


def check_semantics(document: dict) -> None:
    parse = validate_catalog.parse_utc
    for label, stamp in (("created_at", document["created_at"]), ("source.published_at", document["source"]["published_at"]),
                         ("source.expires_at", document["source"]["expires_at"])):
        require(parse(stamp) is not None, "E-INDEX", label, "not a real UTC instant")
    require(parse(document["source"]["expires_at"]) > parse(document["source"]["published_at"]), "E-INDEX", "source.expires_at",
            "must be after published_at")
    limits = document["limits"]
    members = document["members"]
    require(len(members) <= limits["max_members"], "E-BUDGET", "members", f"{len(members)} members exceed the declared {limits['max_members']}")
    total = 0
    paths: set[str] = set()
    identities: dict[tuple[str, str], str] = {}
    digests: dict[str, tuple[str, str]] = {}
    for index, member in enumerate(members):
        where = f"members[{index}]"
        require(validate_catalog.PACKAGE_ID.fullmatch(member["id"]) is not None, "E-INDEX", f"{where}.id", "not a package identifier")
        require(validate_catalog.semver_key(member["version"]) is not None, "E-INDEX", f"{where}.version", "not SemVer")
        package, attribution = member["package"], member["attribution"]
        safe_member_path(package["path"], "package", f"{where}.package.path")
        safe_member_path(attribution["path"], "attribution", f"{where}.attribution.path")
        for item, label in ((package, "package"), (attribution, "attribution")):
            require(item["path"] not in paths, "E-DUPLICATE-PATH", f"{where}.{label}.path", f"{item['path']} is named twice")
            paths.add(item["path"])
        require(package["size"] <= limits["max_member_bytes"], "E-BUDGET", f"{where}.package.size",
                f"{package['size']} bytes exceed the declared member limit {limits['max_member_bytes']}")
        total += package["size"] + attribution["size"]
        identity = (member["id"], member["version"])
        if identity in identities:
            same = identities[identity] == package["sha256"]
            raise BundleError("E-DUPLICATE-MEMBER" if same else "E-VERSION-CONFLICT", f"{where}",
                              f"{member['id']} {member['version']} appears twice" +
                              ("" if same else " with different bytes; a version is immutable"))
        identities[identity] = package["sha256"]
        if package["sha256"] in digests:
            raise BundleError("E-DUPLICATE-BYTES", where, f"the same package bytes are listed as {digests[package['sha256']][0]} "
                                                          f"{digests[package['sha256']][1]} and {member['id']} {member['version']}")
        digests[package["sha256"]] = identity
        require(len(set(member["authors"])) == len(member["authors"]), "E-INDEX", f"{where}.authors", "duplicate author")
    require(total <= limits["max_total_bytes"], "E-BUDGET", "members",
            f"aggregate {total} bytes exceed the declared total limit {limits['max_total_bytes']}")
    ordered = sorted(members, key=member_sort_key)
    require(ordered == members, "E-ORDER", "members", "members must be sorted by id, then SemVer precedence")


def inventory(bundle: Path, expected: set[str]) -> None:
    found: set[str] = set()
    for directory, dirs, names in os.walk(bundle, followlinks=False):
        base = Path(directory)
        for name in list(dirs):
            if is_link(base / name):
                raise BundleError("E-LINK", (base / name).relative_to(bundle).as_posix(), "links and junctions are not allowed in a bundle")
        for name in names:
            path = base / name
            rel = path.relative_to(bundle).as_posix()
            require(not is_link(path), "E-LINK", rel, "links are not allowed in a bundle")
            found.add(rel)
            require(len(found) <= MAX_INVENTORY, "E-BUDGET", bundle.name, "too many files in the bundle")
    extra, missing = sorted(found - expected), sorted(expected - found)
    require(not missing, "E-MISSING-MEMBER", missing[0] if missing else "", f"listed but absent: {missing}")
    require(not extra, "E-INVENTORY", extra[0] if extra else "", f"present but not listed by the index (never imported): {extra}")


def attribution_complete(text: str, member: dict) -> bool:
    return bool(text.strip()) and member["license"] in text and all(author in text for author in member["authors"])


def check_catalog_binding(document: dict, catalog_raw: bytes, *, envelope: bytes | None, trusted_keys: dict | None) -> dict:
    checked = validate_catalog.validate_bytes(catalog_raw, policy="structural", envelope=envelope, trusted_keys=trusted_keys)
    if not checked.ok:
        first = checked.diagnostics[0]
        raise BundleError("E-CATALOG", "catalog", f"{first.code} at {first.path}: {first.message}")
    catalog = checked.catalog
    source = document["source"]
    require(hashlib.sha256(catalog_raw).hexdigest() == source["catalog_sha256"], "E-CATALOG-MISMATCH", "source.catalog_sha256",
            "the catalog bytes are not the ones this bundle was built from")
    require((catalog["catalog_id"], catalog["sequence"]) == (source["catalog_id"], source["sequence"]), "E-CATALOG-MISMATCH",
            "source", "catalog id or sequence differs from the index")
    listed = {(e["id"], e["version"]): e for e in catalog["entries"]}
    for index, member in enumerate(document["members"]):
        entry = listed.get((member["id"], member["version"]))
        require(entry is not None, "E-NOT-IN-CATALOG", f"members[{index}]",
                f"{member['id']} {member['version']} is not in catalog sequence {catalog['sequence']} (removed or never published)")
        require(entry["package"]["sha256"] == member["package"]["sha256"] and entry["package"]["size"] == member["package"]["size"],
                "E-CATALOG-MISMATCH", f"members[{index}].package", "digest or size differs from the catalog entry")
        require((entry["license"], entry["authors"], entry["source_kind"]) == (member["license"], member["authors"], member["source_kind"]),
                "E-CATALOG-MISMATCH", f"members[{index}]", "license, authors or source kind differ from the catalog entry")
    return catalog


def verify_bundle(bundle: Path, *, catalog: bytes | None = None, envelope: bytes | None = None, trusted_keys: dict | None = None,
                  installed: list[dict] | None = None, withheld: list[dict] | None = None, now: str | None = None) -> dict:
    """Verifies a bundle and returns the importer plan; installs and changes nothing."""
    document, raw = load_index(bundle)
    check_semantics(document)
    expected = {INDEX_NAME}
    for member in document["members"]:
        expected |= {member["package"]["path"], member["attribution"]["path"]}
    inventory(bundle, expected)
    limits = document["limits"]
    checked_bytes = 0
    for index, member in enumerate(document["members"]):
        where = f"members[{index}]"
        package, attribution = member["package"], member["attribution"]
        require(digest_file(bundle / package["path"], package["size"], package["path"]) == package["sha256"], "E-DIGEST",
                package["path"], "SHA-256 does not match the index; do not import this file")
        require(digest_file(bundle / attribution["path"], attribution["size"], attribution["path"]) == attribution["sha256"],
                "E-DIGEST", attribution["path"], "SHA-256 does not match the index")
        checked_bytes += package["size"] + attribution["size"]
        require(checked_bytes <= limits["max_total_bytes"], "E-BUDGET", where, "aggregate verified bytes exceed the declared limit")
        notice = read_bounded(bundle / attribution["path"], min(attribution["size"], MAX_ATTRIBUTION_BYTES), attribution["path"])
        require(hashlib.sha256(notice).hexdigest() == attribution["sha256"], "E-DIGEST", attribution["path"],
                "attribution changed while it was being verified")
        try:
            text = notice.decode("utf-8")
        except UnicodeError as exc:
            raise BundleError("E-ATTRIBUTION", attribution["path"], "attribution is not UTF-8 text") from exc
        require(attribution_complete(text, member), "E-ATTRIBUTION", attribution["path"],
                "attribution must name the license and every author of the member")
        manifest = package_manifest(bundle / package["path"], package["path"])
        require((manifest.get("id"), manifest.get("version"), manifest.get("license")) == (member["id"], member["version"], member["license"]),
                "E-MANIFEST", package["path"], "the package manifest disagrees with the index on identity or license")
    source = document["source"]
    freshness = "unchecked"
    if catalog is not None:
        check_catalog_binding(document, catalog, envelope=envelope, trusted_keys=trusted_keys)
    if now is not None:
        instant = validate_catalog.parse_utc(now)
        require(instant is not None, "E-INDEX", "--now", "not a real UTC instant")
        require(instant < validate_catalog.parse_utc(source["expires_at"]), "E-EXPIRED", "source.expires_at",
                "the catalog this bundle was selected from has expired; refresh instead of trusting stale metadata")
        freshness = "fresh"
    plan_members = []
    present = {(i["id"], i["version"]): i["sha256"] for i in installed or []}
    blocked = {(w["package"]["id"], w["package"]["version"], w["package"]["sha256"]): w for w in withheld or []}
    for index, member in enumerate(document["members"]):
        key = (member["id"], member["version"])
        current = present.get(key)
        require(current is None or current == member["package"]["sha256"], "E-VERSION-CONFLICT", f"members[{index}]",
                f"{member['id']} {member['version']} is already installed with different bytes; bytes under a version never change")
        item = blocked.get((member["id"], member["version"], member["package"]["sha256"]))
        require(item is None, "E-WITHHELD", f"members[{index}]",
                f"{member['id']} {member['version']} is withheld by {item['id'] if item else ''}; it stays out of new installs")
        plan_members.append({"id": member["id"], "version": member["version"], "sha256": member["package"]["sha256"],
                             "size": member["package"]["size"], "path": member["package"]["path"],
                             "state": "already-installed" if current else "new"})
    return {"bundle_version": document["bundle_version"], "bundle_id": document["bundle_id"], "index_sha256": hashlib.sha256(raw).hexdigest(),
            "catalog_sequence": source["sequence"], "freshness": freshness,
            "catalog_binding": "verified" if catalog is not None else "not-checked",
            "bytes": checked_bytes, "members": plan_members}


# --------------------------------------------------------------------------------------------
# Import: staged all-or-nothing handoff to the normal validator.

Importer = Callable[[Path, Path], dict]


def import_bundle(bundle: Path, plan: dict, importer: Importer, data_root: Path, *,
                  cancelled: Callable[[], bool] = lambda: False) -> list[dict]:
    """Hand every new member to the normal import validator, all or nothing before the commit phase.

    1. Copy each new member into a private staging directory and hash the copy against the plan, so
       bytes that change on removable media after ``verify`` are never imported.
    2. Run ``importer(copy, scratch_data_root)`` for every copy: the full engine validation and
       install against a throwaway data root.
    3. Only when every member passed, import the same copies into ``data_root``.

    A failure or cancel in phases 1-2 leaves ``data_root`` untouched. Engine installs are individually
    atomic and idempotent, so a failure inside phase 3 is reported with the exact installed list and
    rerunning the same bundle finishes it. Nothing is ever applied, replaced or deleted.
    """
    todo = [m for m in plan["members"] if m["state"] == "new"]
    sizes = {m["path"]: m["size"] for m in plan["members"]}
    stage = Path(tempfile.mkdtemp(prefix="bundle-stage-"))
    try:
        copies: dict[str, Path] = {}
        for member in todo:
            require(not cancelled(), "E-CANCELLED", member["path"], "cancelled before the commit phase; nothing was installed")
            copy = stage / "members" / member["path"]
            copy.parent.mkdir(parents=True, exist_ok=True)
            source = bundle / member["path"]
            require(not is_link(source) and source.is_file(), "E-MISSING-MEMBER", member["path"], "disappeared after verification")
            shutil.copyfile(source, copy)
            require(digest_file(copy, sizes[member["path"]], member["path"]) == member["sha256"], "E-DIGEST", member["path"],
                    "bytes changed after verification; nothing was installed")
            copies[member["path"]] = copy
        scratch = stage / "data-root"
        scratch.mkdir()
        for member in todo:
            require(not cancelled(), "E-CANCELLED", member["path"], "cancelled before the commit phase; nothing was installed")
            try:
                result = importer(copies[member["path"]], scratch)
            except BundleError:
                raise
            except Exception as exc:  # the importer's own refusal reaches the caller with the member named
                raise BundleError("E-IMPORT", member["path"], f"the import validator refused the package; nothing was installed: {exc}") from exc
            require(isinstance(result, dict) and result.get("status", "ok") == "ok", "E-IMPORT", member["path"],
                    "the import validator refused the package; nothing was installed")
        done: list[dict] = []
        for member in todo:
            try:
                done.append({"package": member["path"], "result": importer(copies[member["path"]], data_root)})
            except BaseException as exc:
                installed = [d["package"] for d in done]
                raise BundleError("E-COMMIT-PARTIAL", member["path"],
                                  f"import stopped ({type(exc).__name__}) after installing {installed}; the installs are "
                                  "individually atomic, rerun the same bundle to finish") from exc
        return done
    finally:
        shutil.rmtree(stage, ignore_errors=True)


def offline_engine(engine_bin: Path):
    kit = load_script("build-offline-kit.py")
    try:
        return kit.OfflineEngine(engine_bin)
    except kit.KitError as exc:
        raise BundleError(exc.code, engine_bin.name, str(exc).split(": ", 1)[-1]) from exc


def engine_importer(engine) -> Importer:
    kit = load_script("build-offline-kit.py")

    def run(package: Path, data_root: Path) -> dict:
        try:
            return engine.import_package(package, data_root)
        except kit.KitError as exc:
            raise BundleError(exc.code, package.name, str(exc).split(": ", 1)[-1]) from exc
    return run


def engine_installed(engine, data_root: Path) -> list[dict]:
    kit = load_script("build-offline-kit.py")
    try:
        return engine.installed(data_root)
    except kit.KitError as exc:
        raise BundleError(exc.code, "library list", str(exc).split(": ", 1)[-1]) from exc


# --------------------------------------------------------------------------------------------
# Repository check.

CODES = {"E-INDEX", "E-SCHEMA", "E-PATH", "E-BUDGET", "E-DUPLICATE-PATH", "E-DUPLICATE-MEMBER", "E-DUPLICATE-BYTES",
         "E-VERSION-CONFLICT", "E-ORDER", "E-MISSING-MEMBER", "E-INVENTORY", "E-LINK", "E-SIZE", "E-DIGEST", "E-ATTRIBUTION",
         "E-MANIFEST", "E-CATALOG", "E-CATALOG-MISMATCH", "E-NOT-IN-CATALOG", "E-EXPIRED", "E-WITHHELD"}
CORPUS = ROOT / "tests" / "catalog-fixtures" / "offline-bundle" / "cases.json"
REQUIRED_CASES = ("traversal", "size mismatch", "duplicate", "oversized index", "same-version conflict", "over-budget aggregate",
                  "missing member", "mismatched digest")


def check() -> tuple[list[str], list[str]]:
    """Static checks run by ``check-repository.py``: the index schema is closed and loadable by the
    shared evaluator and never admits a location scheme, and the malformed-bundle corpus is well formed."""
    errors: list[str] = []
    try:
        schema = validate_catalog.load_schema(SCHEMA_PATH)
    except (OSError, ValueError) as exc:
        return [f"{SCHEMA_PATH.name}: {exc}"], []
    member = schema["properties"]["members"]["items"]
    if schema.get("additionalProperties") is not False or member.get("additionalProperties") is not False:
        errors.append(f"{SCHEMA_PATH.name}: the index and its members must be closed")
    if schema["properties"]["bundle_version"].get("const") != BUNDLE_VERSION:
        errors.append(f"{SCHEMA_PATH.name}: bundle_version must be the constant {BUNDLE_VERSION!r}")
    for kind, pattern in (("package", PACKAGE_PATH), ("attribution", ATTRIBUTION_PATH)):
        if member["properties"][kind]["properties"]["path"].get("pattern") != pattern.pattern:
            errors.append(f"{SCHEMA_PATH.name}: {kind}.path pattern must equal the verifier's {pattern.pattern!r}")
    if re.search(r'"(?:url|href|uri)"|file:|https?:', json.dumps(schema["properties"])):
        errors.append(f"{SCHEMA_PATH.name}: a bundle index never names a URL or file scheme")
    try:
        corpus = validate_catalog.strict_loads(CORPUS.read_text(encoding="utf-8"))
        cases = corpus["cases"]
        names = [case["name"] for case in cases]
    except (OSError, ValueError, KeyError, TypeError) as exc:
        return errors + [f"{CORPUS.name}: {exc}"], []
    if len(names) != len(set(names)):
        errors.append(f"{CORPUS.name}: case names must be unique")
    for case in cases:
        if case.get("code") is not None and case["code"] not in CODES:
            errors.append(f"{CORPUS.name}: {case['name']}: unknown failure code {case.get('code')!r}")
    missing = [need for need in REQUIRED_CASES if not any(need in name for name in names)]
    if missing:
        errors.append(f"{CORPUS.name}: the corpus must cover {missing}")
    if not any(case.get("code") is None for case in cases):
        errors.append(f"{CORPUS.name}: the corpus needs a valid baseline case")
    return errors, [f"offline bundle index {BUNDLE_VERSION} schema and {len(cases)} conformance case(s)"]


# --------------------------------------------------------------------------------------------
# CLI.

def moderation_exclusions() -> list[dict]:
    moderation = load_script("check-moderation.py")
    logins, problems = moderation.maintainers_errors(moderation.strict_load(moderation.MAINTAINERS_PATH))
    advisories, advisory_problems = moderation.load_advisories(moderation.ADVISORIES, logins)
    if problems or advisory_problems:
        raise BundleError("E-MODERATION", "advisories", "; ".join((problems + advisory_problems)[:3]))
    try:
        return advisories + moderation.load_rights_exclusions(moderation.RIGHTS_DISPUTES)
    except moderation.ModerationError as exc:
        raise BundleError("E-MODERATION", "rights-disputes", str(exc)) from exc


def load_installed(path: Path) -> list[dict]:
    raw = read_bounded(path, 16 * 1024 * 1024, path.name)
    try:
        items = validate_catalog.strict_loads(raw.decode("utf-8"))
    except (UnicodeError, ValueError) as exc:
        raise BundleError("E-INSTALLED", path.name, f"not strict JSON ({exc})") from exc
    require(isinstance(items, list) and len(items) <= MAX_INSTALLED and all(
        isinstance(i, dict) and set(i) == {"id", "version", "sha256"} and all(isinstance(v, str) for v in i.values())
        and SHA256.fullmatch(i["sha256"]) for i in items), "E-INSTALLED", path.name,
        "expected a list of {id, version, sha256} for the installed packages")
    return items


def add_verify_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--catalog", type=Path, help="the catalog this bundle was selected from (bytes are bound by SHA-256)")
    parser.add_argument("--signature", type=Path, help="detached signature envelope for --catalog")
    parser.add_argument("--trusted-keys", type=Path, help="trusted keys JSON for --signature")
    parser.add_argument("--installed", type=Path, help="JSON list of installed {id, version, sha256} for conflict checks")
    parser.add_argument("--now", help="UTC instant: refuse a bundle whose source catalog has expired by then")
    parser.add_argument("--moderation", action="store_true", help="refuse members under an advisory or active rights dispute")


def run_verify(args: argparse.Namespace, installed: list[dict] | None = None) -> dict:
    catalog = read_bounded(args.catalog, validate_catalog.MAX_CATALOG_BYTES, args.catalog.name) if args.catalog else None
    envelope = trusted = None
    if args.signature:
        require(catalog is not None and args.trusted_keys is not None, "E-CATALOG", "--signature", "needs --catalog and --trusted-keys")
        envelope = read_bounded(args.signature, 64 * 1024, args.signature.name)
        trusted = load_script("catalog-signature.py").load_trusted_keys(args.trusted_keys)
    return verify_bundle(args.bundle, catalog=catalog, envelope=envelope, trusted_keys=trusted,
                         installed=[*(load_installed(args.installed) if args.installed else []), *(installed or [])],
                         withheld=moderation_exclusions() if args.moderation else None, now=args.now)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    commands = parser.add_subparsers(dest="command", required=True)
    build = commands.add_parser("build")
    build.add_argument("--release", type=Path, required=True)
    build.add_argument("--catalog", type=Path, required=True)
    build.add_argument("--out", type=Path, required=True)
    build.add_argument("--bundle-id", required=True)
    build.add_argument("--created-at")
    build.add_argument("--only", action="append", help="include only id@version (repeatable)")
    build.add_argument("--max-members", type=int, default=MAX_MEMBERS)
    build.add_argument("--max-member-bytes", type=int, default=MAX_MEMBER_BYTES)
    build.add_argument("--max-total-bytes", type=int, default=MAX_TOTAL_BYTES)
    build.add_argument("--no-moderation", action="store_true",
                       help="do not drop hashes withheld by advisories/ and active rights disputes (default: drop them)")
    verify = commands.add_parser("verify")
    verify.add_argument("bundle", type=Path)
    add_verify_options(verify)
    importer = commands.add_parser("import")
    importer.add_argument("bundle", type=Path)
    importer.add_argument("--engine-bin", type=Path, required=True)
    importer.add_argument("--data-root", type=Path, required=True)
    add_verify_options(importer)
    args = parser.parse_args(argv)
    try:
        if args.command == "build":
            limits = {"max_members": args.max_members, "max_member_bytes": args.max_member_bytes,
                      "max_total_bytes": args.max_total_bytes}
            files, skipped = build_bundle(args.release, args.catalog, args.out, bundle_id=args.bundle_id, created_at=args.created_at,
                                          limits=limits, only=set(args.only) if args.only else None,
                                          withheld=None if args.no_moderation else moderation_exclusions())
            print(f"PASS: offline bundle with {len(files)} file(s) and {INDEX_NAME}; skipped {len(skipped)} receipt(s) not in the catalog")
        elif args.command == "verify":
            plan = run_verify(args)
            print(json.dumps(plan, indent=2))
            print(f"PASS: {len(plan['members'])} member(s) verified; nothing was installed", file=sys.stderr)
        else:
            engine = offline_engine(args.engine_bin)
            present = engine_installed(engine, args.data_root) if args.data_root.exists() else []
            plan = run_verify(args, present)
            done = import_bundle(args.bundle, plan, engine_importer(engine), args.data_root)
            for item in plan["members"]:
                if item["state"] == "already-installed":
                    print(f"PASS: {item['path']} is already installed with the same bytes")
            for item in done:
                print(f"PASS: imported {item['package']}")
        return 0
    except (BundleError, build_catalog.CatalogError, OSError) as exc:
        print(f"FAIL: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
