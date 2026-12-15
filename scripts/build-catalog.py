#!/usr/bin/env python3
"""Receipt-derived static catalog generation and trusted-boundary reverification (CAT-003).

``build --release DIR --release-tag TAG --catalog-id ID --sequence N --published-at T --expires-at T
[--ledger FILE] [--record] [--out DIR]``
    ``build_catalog`` consumes the ArtifactReceipts that ``build-library.py build`` wrote into
    ``DIR/receipts`` and never an author assertion. Every receipt must be closed and complete,
    curated (``check-recipe``, never a fixture), deterministic and engine-validated, built by the
    engine and schemas the reviewed lock pins today, and its package and preview bytes in ``DIR`` are
    re-hashed: a byte changed after receipt creation fails the build. Identity, version, name,
    summary, license, authors, tags, compatibility and capabilities come from the ``manifest.json``
    inside the verified archive and must agree with the receipt. Duplicate ``(id, version)`` pairs,
    conflicting digests for one pair, a missing preview, a fixture or unvalidated output and a
    placeholder digest are refused. Entries are sorted by id and SemVer precedence and serialized
    once into canonical bytes (UTF-8, two-space indentation, fixed key order, LF, final newline),
    which ``validate-catalog.py`` must accept under the curated policy before anything is written.

    The sequence ledger makes sequences monotonic: a new catalog needs a sequence above every
    recorded one and a ``published_at`` no earlier than the last; retrying a recorded sequence is
    allowed only for byte-identical output, so a retry can never reuse a sequence for different
    bytes. ``--record`` (the trusted release job) appends the release to the ledger.

    Outputs: ``OUT/catalog.json`` and ``OUT/catalog-receipt.json`` (catalog digest, sequence, entry
    receipts, engine and schema pins, library revisions, validation result) for trusted revalidation.

``verify --catalog FILE --release DIR [--receipt FILE]``
    Trusted-boundary recheck: validates the catalog bytes, then re-hashes every package and preview
    file in ``DIR`` named by the entries' URLs and compares exact sizes and digests (and the catalog
    receipt, when given), never trusting an earlier job's status.

Nothing here fetches or executes metadata; all reads are bounded.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
from pathlib import Path
import re
import sys
from typing import Any
import zipfile

ROOT = Path(__file__).resolve().parents[1]
RECEIPT_VERSION = 1
CATALOG_RECEIPT_VERSION = 1
LEDGER_VERSION = 1
MAX_RECEIPT_BYTES = 256 * 1024
MAX_RECEIPTS = 10_000
MAX_MANIFEST_BYTES = 1024 * 1024
MAX_VALIDITY_SECONDS = 400 * 86400
RELEASE_BASE = "https://github.com/Astraive/asciiwall-library/releases/download/"
RELEASE_TAG = re.compile(r"^library-[0-9]{4}\.[0-9]{2}\.[0-9]{2}(?:-[0-9]{1,3})?$")
CATALOG_ID = re.compile(r"^[a-z0-9][a-z0-9.-]{0,119}$")
SHA256 = re.compile(r"^[0-9a-f]{64}$")
COMMIT = re.compile(r"^[0-9a-f]{40}$")
ARTIFACT_PATH = re.compile(r"^(?:packages|previews|attribution)/[a-z0-9][a-z0-9.-]*\.(?:asciiwall|png|txt)$")
RECEIPT_KEYS = {"receipt_version", "package", "artifact", "previews", "attribution", "engine", "schemas", "source",
                "provenance", "validation"}
ENTRY_ORDER = ("id", "version", "name", "summary", "source_kind", "license", "authors", "tags", "engine_min_version",
               "features_required", "capabilities_required", "capabilities_optional", "package", "preview")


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


class CatalogError(Exception):
    def __init__(self, code: str, where: str, message: str) -> None:
        self.code, self.where = code, where
        super().__init__(f"[{code}] {where}: {message}")


def strict_json(raw: bytes, where: str) -> Any:
    try:
        return validate_catalog.strict_loads(raw.decode("utf-8"))
    except (UnicodeError, ValueError, RecursionError) as exc:
        raise CatalogError("E-JSON", where, f"not strict UTF-8 JSON ({exc})") from exc


def read_bounded(path: Path, limit: int, where: str) -> bytes:
    if path.is_symlink() or not path.is_file():
        raise CatalogError("E-MISSING", where, "file is missing or not a regular file")
    with path.open("rb") as handle:
        data = handle.read(limit + 1)
    if len(data) > limit:
        raise CatalogError("E-BOUNDS", where, f"exceeds {limit} bytes")
    return data


def file_digest(path: Path, where: str) -> tuple[str, int]:
    if path.is_symlink() or not path.is_file():
        raise CatalogError("E-MISSING", where, "artifact file is missing")
    digest, size = hashlib.sha256(), 0
    with path.open("rb") as handle:
        while chunk := handle.read(1 << 20):
            digest.update(chunk)
            size += len(chunk)
    return digest.hexdigest(), size


def require(condition: bool, code: str, where: str, message: str) -> None:
    if not condition:
        raise CatalogError(code, where, message)


def placeholder(digest: str) -> bool:
    return len(set(digest)) <= 2


def check_receipt_shape(receipt: Any, where: str, lock: dict) -> None:
    require(isinstance(receipt, dict) and set(receipt) == RECEIPT_KEYS, "E-RECEIPT", where,
            "receipt must hold exactly the ArtifactReceipt fields")
    require(receipt["receipt_version"] == RECEIPT_VERSION, "E-RECEIPT", where, "unsupported receipt_version")
    artifact = receipt["artifact"]
    require(isinstance(artifact, dict) and set(artifact) == {"path", "sha256", "size"}, "E-RECEIPT", where,
            "artifact must be {path, sha256, size}")
    for item in [artifact, *receipt["previews"], receipt["attribution"]]:
        require(isinstance(item.get("path"), str) and bool(ARTIFACT_PATH.fullmatch(item["path"])), "E-RECEIPT", where,
                f"artifact path {item.get('path')!r} is not a release-relative output path")
        require(isinstance(item.get("sha256"), str) and bool(SHA256.fullmatch(item["sha256"])), "E-RECEIPT", where,
                "digests must be 64 lowercase hex")
        require(not placeholder(item["sha256"]), "E-PLACEHOLDER", where, "placeholder digest")
        require(isinstance(item.get("size"), int) and item["size"] > 0, "E-RECEIPT", where, "sizes must be positive")
    validation = receipt["validation"]
    require(validation.get("curation") == "check-recipe", "E-NOT-PUBLISHABLE", where,
            f"curation {validation.get('curation')!r}: only curated recipes enter a catalog")
    require(validation.get("deterministic") is True and validation.get("builds", 0) >= 2, "E-UNVALIDATED", where,
            "the package was not proven reproducible")
    engine_validate = validation.get("engine_validate") or {}
    require(engine_validate.get("valid") is True and engine_validate.get("network") is False, "E-UNVALIDATED", where,
            "the pinned engine did not validate the archive")
    require((validation.get("independent") or {}).get("inventory_match") is True, "E-UNVALIDATED", where,
            "independent archive inspection is missing")
    engine = receipt["engine"]
    require(engine.get("commit") == lock["engine"]["commit"], "E-PIN", where, "built by an engine commit the lock no longer pins")
    pinned = {entry["target"]: entry["sha256"] for entry in lock["executables"]}
    require(pinned.get(engine.get("target")) == engine.get("executable_sha256"), "E-PIN", where,
            "built by an engine executable the lock does not pin")
    require(engine.get("identity", "reviewed-digest") == "reviewed-digest", "E-PIN", where,
            f"engine identity {engine.get('identity')!r}: only the reviewed executable digest is publishable")
    require(receipt["schemas"] == [{"id": e["id"], "sha256": e["sha256"]} for e in lock["schemas"]], "E-PIN", where,
            "schema pins differ from the reviewed lock")
    source = receipt["source"]
    require(source.get("repository") == "Astraive/asciiwall-library" and isinstance(source.get("revision"), str)
            and bool(COMMIT.fullmatch(source["revision"])) and source.get("recipe_clean") is True, "E-PROVENANCE", where,
            "curated packages must come from a clean, recorded library revision")


def archive_manifest(path: Path, where: str) -> dict:
    try:
        with zipfile.ZipFile(path) as bundle:
            info = bundle.getinfo("manifest.json")
            require(info.file_size <= MAX_MANIFEST_BYTES, "E-BOUNDS", where, "manifest.json exceeds 1 MiB")
            manifest = strict_json(bundle.read(info), f"{where}:manifest.json")
    except (zipfile.BadZipFile, KeyError) as exc:
        raise CatalogError("E-ARCHIVE", where, f"cannot read manifest.json ({exc})") from exc
    require(isinstance(manifest, dict), "E-ARCHIVE", where, "manifest.json is not an object")
    return manifest


def entry_from(receipt: dict, release: Path, tag: str, where: str) -> dict:
    artifact = receipt["artifact"]
    digest = file_digest(release / artifact["path"], artifact["path"])
    require(digest == (artifact["sha256"], artifact["size"]), "E-TAMPERED", artifact["path"],
            f"package bytes are now {digest[0]} ({digest[1]} bytes), the receipt recorded {artifact['sha256']} "
            f"({artifact['size']} bytes)")
    previews = {item["role"]: item for item in receipt["previews"]}
    require("preview" in previews, "E-NO-PREVIEW", where, "a final static preview is required")
    for item in receipt["previews"]:
        digest = file_digest(release / item["path"], item["path"])
        require(digest == (item["sha256"], item["size"]), "E-TAMPERED", item["path"],
                "preview bytes changed after the receipt was created")
    manifest = archive_manifest(release / artifact["path"], artifact["path"])
    package = receipt["package"]
    derived = (manifest.get("id"), manifest.get("version"), manifest.get("name"),
               (manifest.get("source") or {}).get("kind"), manifest.get("license"))
    require(derived == (package["id"], package["version"], package["name"], package["source_kind"], package["license"]),
            "E-RECEIPT-MISMATCH", where, "the archive manifest and the receipt disagree on identity or license")
    engine = manifest.get("engine") or {}
    capabilities = manifest.get("capabilities") or {}
    preview = previews["preview"]
    return {
        "id": manifest["id"], "version": manifest["version"], "name": manifest["name"],
        "summary": manifest.get("summary", ""), "source_kind": package["source_kind"], "license": manifest["license"],
        "authors": [author["name"] if isinstance(author, dict) else author for author in manifest.get("authors", [])],
        "tags": list(manifest.get("tags", [])), "engine_min_version": engine.get("min_version"),
        "features_required": list(engine.get("features_required", [])),
        "capabilities_required": list(capabilities.get("required", [])),
        "capabilities_optional": list(capabilities.get("optional", [])),
        "package": {"url": f"{RELEASE_BASE}{tag}/{Path(artifact['path']).name}", "sha256": artifact["sha256"],
                    "size": artifact["size"]},
        "preview": {"url": f"{RELEASE_BASE}{tag}/{Path(preview['path']).name}", "sha256": preview["sha256"],
                    "size": preview["size"]},
    }


def canonical_bytes(document: dict) -> bytes:
    ordered = {key: document[key] for key in ("catalog_version", "catalog_id", "sequence", "published_at",
                                              "expires_at", "entries")}
    ordered["entries"] = [{key: entry[key] for key in ENTRY_ORDER if key in entry} for entry in document["entries"]]
    return (json.dumps(ordered, indent=2, ensure_ascii=False) + "\n").encode("utf-8")


def load_ledger(path: Path | None) -> dict:
    if path is None or not path.exists():
        return {"ledger_version": LEDGER_VERSION, "releases": []}
    ledger = strict_json(read_bounded(path, 4 * 1024 * 1024, path.name), path.name)
    require(isinstance(ledger, dict) and set(ledger) == {"ledger_version", "releases"}
            and ledger["ledger_version"] == LEDGER_VERSION and isinstance(ledger["releases"], list),
            "E-LEDGER", path.name, "ledger must be {ledger_version: 1, releases: [...]}")
    previous = 0
    for index, item in enumerate(ledger["releases"]):
        require(isinstance(item, dict) and set(item) == {"catalog_id", "sequence", "sha256", "size", "published_at",
                                                         "expires_at", "release_tag"}, "E-LEDGER",
                f"releases[{index}]", "closed release record required")
        require(isinstance(item["sequence"], int) and item["sequence"] > previous, "E-LEDGER", f"releases[{index}]",
                "recorded sequences must strictly increase")
        previous = item["sequence"]
    return ledger


def check_sequence(ledger: dict, catalog_id: str, sequence: int, published_at: str, digest: str) -> str:
    """Returns ``new`` or ``retry``; raises when the sequence would roll back or be reused for other bytes."""
    records = [item for item in ledger["releases"] if item["catalog_id"] == catalog_id]
    for item in records:
        if item["sequence"] == sequence:
            require(item["sha256"] == digest, "E-SEQUENCE-REUSE", "sequence",
                    f"sequence {sequence} was already released with different bytes ({item['sha256']})")
            return "retry"
    if records:
        last = records[-1]
        require(sequence > last["sequence"], "E-SEQUENCE", "sequence",
                f"sequence {sequence} does not exceed the last released sequence {last['sequence']}")
        require(validate_catalog.parse_utc(published_at) >= validate_catalog.parse_utc(last["published_at"]),
                "E-SEQUENCE", "published_at", "published_at moves backwards relative to the last release")
    return "new"


def build_catalog(release: Path, *, tag: str, catalog_id: str, sequence: int, published_at: str, expires_at: str,
                  ledger: dict | None = None, advisories: list[dict] | None = None) -> tuple[bytes, dict]:
    """``build_catalog(validated_artifacts)``: canonical catalog bytes plus the catalog provenance receipt."""
    lock = load_script("verify-engine.py").load_lock()
    require(bool(RELEASE_TAG.fullmatch(tag)), "E-RELEASE", "release_tag", "tag must look like library-YYYY.MM.DD[-N]")
    require(bool(CATALOG_ID.fullmatch(catalog_id)), "E-RELEASE", "catalog_id", "catalog id must be lowercase dotted")
    require(isinstance(sequence, int) and sequence >= 1, "E-SEQUENCE", "sequence", "sequence must be >= 1")
    published, expires = validate_catalog.parse_utc(published_at), validate_catalog.parse_utc(expires_at)
    require(published is not None and expires is not None, "E-TIME", "validity", "times must be real UTC instants")
    require(published < expires <= published + MAX_VALIDITY_SECONDS, "E-TIME", "validity",
            "expires_at must follow published_at by at most 400 days")
    receipt_dir = release / "receipts"
    paths = sorted(receipt_dir.glob("*.json")) if receipt_dir.is_dir() else []
    require(bool(paths), "E-MISSING", "receipts", "no artifact receipts: nothing validated, nothing to publish")
    require(len(paths) <= MAX_RECEIPTS, "E-BOUNDS", "receipts", "too many receipts")
    entries: dict[tuple[str, str], dict] = {}
    digests: dict[tuple[str, str], str] = {}
    receipt_refs = []
    for path in paths:
        raw = read_bounded(path, MAX_RECEIPT_BYTES, f"receipts/{path.name}")
        receipt = strict_json(raw, f"receipts/{path.name}")
        where = f"receipts/{path.name}"
        check_receipt_shape(receipt, where, lock)
        key = (receipt["package"]["id"], receipt["package"]["version"].split("+", 1)[0])
        if key in digests:
            code = "E-DUPLICATE" if digests[key] == receipt["artifact"]["sha256"] else "E-CONFLICT"
            raise CatalogError(code, where, f"{key[0]} {key[1]} is already provided by another receipt")
        entries[key] = entry_from(receipt, release, tag, where)
        digests[key] = receipt["artifact"]["sha256"]
        receipt_refs.append({"path": where, "sha256": hashlib.sha256(raw).hexdigest(), "package": key[0],
                             "version": receipt["package"]["version"], "artifact_sha256": receipt["artifact"]["sha256"],
                             "source_revision": receipt["source"]["revision"]})
    # LCOM-003: hash-specific advisories (withdrawn or de-recommended archives) never enter a new catalog.
    moderated = []
    advised = {(a["package"]["id"], a["package"]["version"], a["package"]["sha256"]): a for a in advisories or []}
    for key in sorted(entries):
        advisory = advised.get((key[0], entries[key]["version"], entries[key]["package"]["sha256"]))
        if advisory is not None:
            moderated.append({"id": key[0], "version": entries[key]["version"], "sha256": entries[key]["package"]["sha256"],
                              "advisory": advisory["id"], "action": advisory["action"]})
            del entries[key]
    require(bool(entries), "E-MISSING", "receipts", "every validated artifact is under an advisory: nothing to publish")
    ordered = sorted(entries.values(), key=lambda e: (e["id"], validate_catalog.semver_precedence(e["version"])))
    document = {"catalog_version": "1.0", "catalog_id": catalog_id, "sequence": sequence, "published_at": published_at,
                "expires_at": expires_at, "entries": ordered}
    raw = canonical_bytes(document)
    result = validate_catalog.validate_bytes(raw, policy="curated")
    if not result.ok:
        first = result.diagnostics[0]
        raise CatalogError("E-CATALOG-INVALID", first.path, f"{first.code}: {first.message}")
    digest = hashlib.sha256(raw).hexdigest()
    status = check_sequence(ledger or load_ledger(None), catalog_id, sequence, published_at, digest)
    receipt = {
        "catalog_receipt_version": CATALOG_RECEIPT_VERSION,
        "catalog": {"path": "catalog.json", "sha256": digest, "size": len(raw), "catalog_id": catalog_id,
                    "sequence": sequence, "published_at": published_at, "expires_at": expires_at, "release_tag": tag,
                    "entries": len(ordered), "sequence_status": status},
        "engine": {"commit": lock["engine"]["commit"], "toolchain": lock["engine"]["toolchain"],
                   "lock_sha256": lock["_sha256"]},
        "schemas": [{"id": e["id"], "sha256": e["sha256"]} for e in lock["schemas"]],
        "catalog_schema_sha256": hashlib.sha256((ROOT / "schemas" / "catalog.schema.json").read_bytes()).hexdigest(),
        "approved_origins_sha256": hashlib.sha256((ROOT / "schemas" / "approved-origins.json").read_bytes()).hexdigest(),
        "artifact_receipts": receipt_refs,
        "moderated": moderated,
        "validation": {"validator": "scripts/validate-catalog.py", "policy": "curated", "result": "pass"},
    }
    return raw, receipt


def record_release(ledger: dict, receipt: dict) -> dict:
    catalog = receipt["catalog"]
    if catalog["sequence_status"] == "retry":
        return ledger
    item = {key: catalog[key] for key in ("catalog_id", "sequence", "sha256", "size", "published_at", "expires_at",
                                          "release_tag")}
    return {"ledger_version": LEDGER_VERSION, "releases": [*ledger["releases"], item]}


def verify_release(catalog_path: Path, release: Path, receipt_path: Path | None = None) -> int:
    raw = validate_catalog.read_bounded(catalog_path)
    result = validate_catalog.validate_bytes(raw, policy="curated")
    if not result.ok:
        first = result.diagnostics[0]
        raise CatalogError("E-CATALOG-INVALID", first.path, f"{first.code}: {first.message}")
    if receipt_path is not None:
        receipt = strict_json(read_bounded(receipt_path, MAX_RECEIPT_BYTES * 4, receipt_path.name), receipt_path.name)
        require((receipt.get("catalog") or {}).get("sha256") == hashlib.sha256(raw).hexdigest()
                and receipt["catalog"].get("size") == len(raw), "E-TAMPERED", "catalog.json",
                "catalog bytes differ from the catalog receipt")
    checked = 0
    for index, entry in enumerate(result.catalog["entries"]):
        for role in ("package", "preview"):
            if role not in entry:
                continue
            name = entry[role]["url"].rsplit("/", 1)[-1]
            folder = "packages" if role == "package" else "previews"
            digest = file_digest(release / folder / name, f"{folder}/{name}")
            require(digest == (entry[role]["sha256"], entry[role]["size"]), "E-TAMPERED", f"$.entries[{index}].{role}",
                    f"{folder}/{name} does not match the signed entry")
            checked += 1
    return checked


def format_json(value: Any) -> str:
    return json.dumps(value, indent=2, sort_keys=True, ensure_ascii=True) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    commands = parser.add_subparsers(dest="command", required=True)
    build = commands.add_parser("build")
    build.add_argument("--release", type=Path, required=True)
    build.add_argument("--release-tag", required=True)
    build.add_argument("--catalog-id", required=True)
    build.add_argument("--sequence", type=int, required=True)
    build.add_argument("--published-at", required=True)
    build.add_argument("--expires-at", required=True)
    build.add_argument("--ledger", type=Path)
    build.add_argument("--record", action="store_true", help="append the release to the ledger (trusted job)")
    build.add_argument("--out", type=Path, help="output directory (default: --release)")
    build.add_argument("--advisories", type=Path, help="hash-specific advisories to exclude (LCOM-003; default: advisories/)",
                       default=ROOT / "advisories")
    build.add_argument("--rights-disputes", type=Path, default=ROOT / "docs" / "moderation-records",
                       help="rights dispute records whose active cases withhold their hashes (LLEG-004)")
    verify = commands.add_parser("verify")
    verify.add_argument("--catalog", type=Path, required=True)
    verify.add_argument("--release", type=Path, required=True)
    verify.add_argument("--receipt", type=Path)
    args = parser.parse_args(argv)
    try:
        if args.command == "verify":
            checked = verify_release(args.catalog, args.release, args.receipt)
            print(f"PASS: catalog valid; {checked} artifact file(s) match their signed entries")
            return 0
        ledger = load_ledger(args.ledger)
        moderation = load_script("check-moderation.py")
        logins, problems = moderation.maintainers_errors(moderation.strict_load(moderation.MAINTAINERS_PATH))
        advisories, advisory_problems = moderation.load_advisories(args.advisories, logins)
        if problems or advisory_problems:
            raise CatalogError("E-MODERATION", "advisories", "; ".join((problems + advisory_problems)[:3]))
        try:
            advisories += moderation.load_rights_exclusions(args.rights_disputes)
        except moderation.ModerationError as exc:
            raise CatalogError("E-MODERATION", "rights-disputes", str(exc)) from exc
        raw, receipt = build_catalog(args.release, tag=args.release_tag, catalog_id=args.catalog_id,
                                     sequence=args.sequence, published_at=args.published_at,
                                     expires_at=args.expires_at, ledger=ledger, advisories=advisories)
        out = args.out or args.release
        out.mkdir(parents=True, exist_ok=True)
        (out / "catalog.json").write_bytes(raw)
        (out / "catalog-receipt.json").write_text(format_json(receipt), encoding="utf-8", newline="\n")
        if args.record:
            if args.ledger is None:
                raise CatalogError("E-LEDGER", "--ledger", "--record needs --ledger")
            args.ledger.write_text(format_json(record_release(ledger, receipt)), encoding="utf-8", newline="\n")
        print(f"PASS: catalog.json sha256={receipt['catalog']['sha256']} size={receipt['catalog']['size']} "
              f"entries={receipt['catalog']['entries']} sequence={args.sequence} ({receipt['catalog']['sequence_status']})")
        return 0
    except CatalogError as exc:
        print(f"FAIL: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
