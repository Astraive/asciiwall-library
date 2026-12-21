#!/usr/bin/env python3
"""Maintainer accountability, hash-specific advisories and non-destructive moderation (LCOM-003).

Records:

* ``reviews/maintainers.json``: named maintainers and their roles, the report routes (security,
  rights, compatibility, quality, moderation) and one entry per curated candidate under
  ``wallpapers/``: responsible maintainer, review owner, exact package identity and archive digest
  from the reproducible build, author credit and the compatibility status that
  ``scripts/check-compatibility.py`` computes for it on every named engine pin.
* ``advisories/*.json``: one closed, hash-specific advisory per moderation decision. The
  classification fixes the action, so a compromised archive, an unsupported version and an
  aesthetic quality concern can never be handled the same way:

  ============== ============= =====================================================================
  classification action        meaning
  ============== ============= =====================================================================
  compromised    withdraw      dangerous bytes: omitted from the next catalog sequence and published
                               as a critical/high advisory through the authenticated release channel
  unsupported    de-recommend  incompatible with the recorded engine pins (reason codes required):
                               omitted from the next catalog sequence and from collections
  quality        de-recommend  aesthetic or accessibility concern: omitted from the next catalog
                               sequence and from collections; no security claim is made
  ============== ============= =====================================================================

  Every advisory states the offline limitation (an offline client learns of it only at its next
  authenticated catalog refresh; nothing is revoked instantly) and that local files are untouched.
  Text that instructs deleting, uninstalling or wiping a user's files is refused.

Commands::

    check-moderation.py check                         # maintainers, candidates and advisories (CI)
    check-moderation.py next-catalog --previous CATALOG --advisories DIR --published-at T --expires-at T
        --out DIR [--ledger FILE] [--record] [--release DIR] [--local-root DIR]

``next-catalog`` turns the decisions into a new catalog sequence: it drops exactly the advised
``(id, version, sha256)`` entries from the previous catalog, increments the sequence, writes
canonical bytes that ``validate-catalog.py`` accepts and a moderation receipt, and proves that the
previous catalog, the historic release files and any app-owned local library it is pointed at are
byte-for-byte unchanged. It never deletes or rewrites anything outside ``--out``.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
MAINTAINERS_PATH = ROOT / "reviews" / "maintainers.json"
ADVISORIES = ROOT / "advisories"
RIGHTS_DISPUTES = ROOT / "docs" / "moderation-records"
WALLPAPERS = ROOT / "wallpapers"
MAX_RECORD_BYTES = 256 * 1024
MAX_ADVISORIES = 1024
MAX_SNAPSHOT_FILES = 100_000

LOGIN = re.compile(r"^@[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})$")
SHA256 = re.compile(r"^[0-9a-f]{64}$")
ADVISORY_ID = re.compile(r"^ADV-(\d{4})-(\d{4})$")
DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
PACKAGE_ID = re.compile(r"^[a-z0-9]+(?:[.-][a-z0-9]+)+$")
ROLES = {"curator", "moderator", "rights-reviewer", "security-contact", "release-signer"}
ROUTES = {"security", "rights", "compatibility", "quality", "moderation"}
CLASSIFICATIONS = {
    "compromised": {"action": "withdraw", "severity": {"critical", "high"}},
    "unsupported": {"action": "de-recommend", "severity": {None}},
    "quality": {"action": "de-recommend", "severity": {None}},
}
COMPAT_CODES = {"engine-too-old", "engine-version-invalid", "feature-unknown", "package-format-unsupported",
                "scene-version-unsupported", "clip-version-unsupported", "codec-disabled", "font-unavailable",
                "budget-exceeded", "capability-required-unavailable"}
DESTRUCTIVE = re.compile(r"\b(delete|deleting|deletes|erase|wipe|uninstall|purge|rm\s+-|remove\s+(?:the\s+)?(?:installed|local|your)\s+files?)\b",
                         re.IGNORECASE)
OFFLINE_WORDS = ("offline", "refresh")


class ModerationError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code


def load_script(filename: str):
    name = filename.removesuffix(".py").replace("-", "_")
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / filename)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def strict_load(path: Path) -> object:
    raw = path.read_bytes()
    if len(raw) > MAX_RECORD_BYTES:
        raise ModerationError("M-TOO-LARGE", f"{path.name} exceeds {MAX_RECORD_BYTES} bytes")

    def no_duplicates(pairs: list[tuple[str, object]]) -> dict:
        result: dict = {}
        for key, value in pairs:
            if key in result:
                raise ModerationError("M-JSON", f"{path.name}: duplicate key {key!r}")
            result[key] = value
        return result

    try:
        return json.loads(raw.decode("utf-8"), object_pairs_hook=no_duplicates)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ModerationError("M-JSON", f"{path.name}: {exc}") from exc


def closed(value: object, keys: set[str], where: str, errors: list[str]) -> bool:
    if not isinstance(value, dict):
        errors.append(f"{where}: must be an object")
        return False
    if set(value) != keys:
        errors.append(f"{where}: missing {sorted(keys - set(value))} unknown {sorted(set(value) - keys)}")
        return False
    return True


def text(value: object, low: int = 10, high: int = 600) -> bool:
    return isinstance(value, str) and low <= len(value) <= high and not any(ord(c) < 32 for c in value)


# --------------------------------------------------------------------------------------------
# Maintainers and curated candidates.

def compatibility_status(slug: str) -> str:
    """``live on N/M`` pin/profile combinations, plus the distinct blocking reasons if any."""
    compat = load_script("check-compatibility.py")
    rows = [row for row in compat.recipe_rows(compat.load_matrix()) if row["recipe"] == slug]
    live = sum(1 for row in rows if row["activatable"] == "live")
    reasons = sorted({reason for row in rows for reason in row["reasons"]})
    return f"live on {live}/{len(rows)} recorded pin profiles" + (f"; blocked by {', '.join(reasons)}" if reasons else "")


def maintainers_errors(doc: object) -> tuple[set[str], list[str]]:
    errors: list[str] = []
    if not closed(doc, {"maintainers_version", "maintainers", "routes", "candidates"}, "maintainers.json", errors):
        return set(), errors
    if doc["maintainers_version"] != 1:
        errors.append("maintainers.json: maintainers_version must be 1")
    logins: set[str] = set()
    for index, person in enumerate(doc["maintainers"] if isinstance(doc["maintainers"], list) else []):
        where = f"maintainers[{index}]"
        if not closed(person, {"login", "roles", "areas", "since"}, where, errors):
            continue
        if not isinstance(person["login"], str) or not LOGIN.fullmatch(person["login"]) or person["login"] in logins:
            errors.append(f"{where}.login: unique GitHub login required")
        logins.add(person["login"])
        if not isinstance(person["roles"], list) or not person["roles"] or any(r not in ROLES for r in person["roles"]):
            errors.append(f"{where}.roles: non-empty subset of {sorted(ROLES)}")
        if not isinstance(person["areas"], list) or not person["areas"]:
            errors.append(f"{where}.areas: at least one area")
        if not isinstance(person["since"], str) or not DATE.fullmatch(person["since"]):
            errors.append(f"{where}.since: YYYY-MM-DD")
    if not logins:
        errors.append("maintainers.json: at least one named maintainer is required")
    routes = doc["routes"]
    if not isinstance(routes, dict) or set(routes) != ROUTES:
        errors.append(f"routes: exactly {sorted(ROUTES)}")
    else:
        for name, route in routes.items():
            if closed(route, {"channel", "owner", "private"}, f"routes.{name}", errors):
                if route["owner"] not in logins:
                    errors.append(f"routes.{name}.owner: must be a listed maintainer")
                if not text(route["channel"], 5, 300) or not isinstance(route["private"], bool):
                    errors.append(f"routes.{name}: channel text and private flag required")
                if name == "security" and route["private"] is not True:
                    errors.append("routes.security: security reports must use a private channel")
    candidates = doc["candidates"] if isinstance(doc["candidates"], list) else []
    recipes = sorted(p.name for p in WALLPAPERS.iterdir() if p.is_dir()) if WALLPAPERS.is_dir() else []
    seen = [c.get("slug") for c in candidates if isinstance(c, dict)]
    if sorted(seen) != recipes:
        errors.append(f"candidates: every curated recipe needs exactly one entry (recipes {recipes}, entries {sorted(map(str, seen))})")
    for index, cand in enumerate(candidates):
        where = f"candidates[{index}]"
        keys = {"slug", "package_id", "version", "package_sha256", "maintainer", "review_owner", "authors", "credit",
                "compatibility", "report_route"}
        if not closed(cand, keys, where, errors):
            continue
        recipe = WALLPAPERS / str(cand["slug"])
        if not recipe.is_dir():
            continue
        manifest = strict_load(recipe / "manifest-source.json")
        if cand["package_id"] != manifest["id"] or cand["version"] != manifest["version"]:
            errors.append(f"{where}: identity must equal the recipe ({manifest['id']} {manifest['version']})")
        if not isinstance(cand["package_sha256"], str) or not SHA256.fullmatch(cand["package_sha256"]):
            errors.append(f"{where}.package_sha256: the reproducible archive digest (64 hex) is required")
        for key in ("maintainer", "review_owner"):
            if cand[key] not in logins:
                errors.append(f"{where}.{key}: must be a listed maintainer")
        if cand["authors"] != [a["name"] for a in manifest["authors"]]:
            errors.append(f"{where}.authors: must equal the manifest's author credit")
        attribution = (recipe / "attribution.md").read_text(encoding="utf-8") if (recipe / "attribution.md").is_file() else ""
        if not text(cand["credit"], 5, 300) or cand["credit"] not in attribution:
            errors.append(f"{where}.credit: must quote the credit line from attribution.md")
        expected = compatibility_status(cand["slug"])
        if cand["compatibility"] != expected:
            errors.append(f"{where}.compatibility: stale; the matrix says {expected!r}")
        if cand["report_route"] not in ROUTES:
            errors.append(f"{where}.report_route: one of {sorted(ROUTES)}")
    return logins, errors


def verify_candidates(doc: dict, release: Path) -> list[str]:
    """Maintainer-side: each candidate's recorded digest equals the reproducible build's receipt."""
    receipts = {}
    for path in sorted((release / "receipts").glob("*.json")):
        receipt = json.loads(path.read_text(encoding="utf-8"))
        receipts[(receipt["package"]["id"], receipt["package"]["version"])] = receipt["artifact"]["sha256"]
    problems = []
    for cand in doc["candidates"]:
        built = receipts.get((cand["package_id"], cand["version"]))
        if built is None:
            problems.append(f"{cand['slug']}: no receipt for {cand['package_id']} {cand['version']} in {release}")
        elif built != cand["package_sha256"]:
            problems.append(f"{cand['slug']}: recorded {cand['package_sha256']} but the reproducible build is {built}")
    return problems


# --------------------------------------------------------------------------------------------
# Advisories.

def advisory_errors(doc: object, where: str, logins: set[str], name: str | None = None) -> list[str]:
    errors: list[str] = []
    keys = {"advisory_version", "id", "recorded_at", "package", "classification", "action", "severity", "reason",
            "maintainer", "reported_via", "compatibility", "user_guidance", "offline_limitation", "local_files",
            "effective_sequence"}
    if not closed(doc, keys, where, errors):
        return errors
    if doc["advisory_version"] != 1:
        errors.append(f"{where}.advisory_version: must be 1")
    if not isinstance(doc["id"], str) or not ADVISORY_ID.fullmatch(doc["id"]):
        errors.append(f"{where}.id: ADV-YYYY-NNNN")
    elif name is not None and name != f"{doc['id'].lower()}.json":
        errors.append(f"{where}: file name must be {doc['id'].lower()}.json")
    if not isinstance(doc["recorded_at"], str) or not DATE.fullmatch(doc["recorded_at"]):
        errors.append(f"{where}.recorded_at: YYYY-MM-DD")
    package = doc["package"]
    if closed(package, {"id", "version", "sha256"}, f"{where}.package", errors):
        compat = load_script("check-compatibility.py")
        if not isinstance(package["id"], str) or not PACKAGE_ID.fullmatch(package["id"]):
            errors.append(f"{where}.package.id: package identifier required")
        try:
            compat.parse_semver(package["version"])
        except compat.VersionError:
            errors.append(f"{where}.package.version: SemVer required")
        if not isinstance(package["sha256"], str) or not SHA256.fullmatch(package["sha256"]):
            errors.append(f"{where}.package.sha256: advisories are hash-specific (64 hex)")
    rule = CLASSIFICATIONS.get(doc["classification"])
    if rule is None:
        errors.append(f"{where}.classification: one of {sorted(CLASSIFICATIONS)}")
        return errors
    if doc["action"] != rule["action"]:
        errors.append(f"{where}.action: a {doc['classification']} package is handled by {rule['action']!r}")
    if doc["severity"] not in rule["severity"]:
        allowed = sorted(s for s in rule["severity"] if s) or ["null"]
        errors.append(f"{where}.severity: {doc['classification']} requires {allowed}")
    if doc["maintainer"] not in logins:
        errors.append(f"{where}.maintainer: must be a listed maintainer")
    if doc["reported_via"] not in ROUTES:
        errors.append(f"{where}.reported_via: one of {sorted(ROUTES)}")
    compatibility = doc["compatibility"]
    if doc["classification"] == "unsupported":
        if not isinstance(compatibility, list) or not compatibility or any(c not in COMPAT_CODES for c in compatibility):
            errors.append(f"{where}.compatibility: unsupported packages name the engine reason codes")
    elif compatibility != []:
        errors.append(f"{where}.compatibility: only unsupported packages carry compatibility reason codes")
    for key in ("reason", "user_guidance", "offline_limitation"):
        if not text(doc[key]):
            errors.append(f"{where}.{key}: 10..600 characters of plain text required")
        elif DESTRUCTIVE.search(doc[key]):
            errors.append(f"{where}.{key}: moderation never instructs deleting or uninstalling a user's files")
    if text(doc["offline_limitation"]) and not all(word in doc["offline_limitation"].lower() for word in OFFLINE_WORDS):
        errors.append(f"{where}.offline_limitation: must say that offline clients learn of it only at their next refresh")
    if doc["local_files"] != "untouched":
        errors.append(f"{where}.local_files: always 'untouched'; moderation cannot erase installed artwork")
    if doc["effective_sequence"] is not None and (not isinstance(doc["effective_sequence"], int) or doc["effective_sequence"] < 2):
        errors.append(f"{where}.effective_sequence: null until published, then the first catalog sequence (>= 2) without it")
    return errors


def load_advisories(directory: Path, logins: set[str]) -> tuple[list[dict], list[str]]:
    errors: list[str] = []
    advisories: list[dict] = []
    if not directory.is_dir():
        return advisories, errors
    paths = sorted(directory.glob("*.json"))
    if len(paths) > MAX_ADVISORIES:
        return advisories, [f"{directory.name}: more than {MAX_ADVISORIES} advisories"]
    ids, hashes = set(), {}
    for path in paths:
        try:
            doc = strict_load(path)
        except ModerationError as exc:
            errors.append(str(exc))
            continue
        problems = advisory_errors(doc, f"{directory.name}/{path.name}", logins, path.name)
        errors += problems
        if problems:
            continue
        if doc["id"] in ids:
            errors.append(f"{path.name}: duplicate advisory id {doc['id']}")
        ids.add(doc["id"])
        key = (doc["package"]["id"], doc["package"]["version"], doc["package"]["sha256"])
        if key in hashes and hashes[key] != doc["classification"]:
            errors.append(f"{path.name}: {key[0]} {key[1]} is already classified {hashes[key]}")
        hashes[key] = doc["classification"]
        advisories.append(doc)
    return advisories, errors


def load_rights_exclusions(directory: Path, maintainers: Path | None = None) -> list[dict]:
    """Active rights disputes (LLEG-004) as advisory-shaped exclusions; invalid records stop the publication."""
    disputes = load_script("check-rights-disputes.py")
    records, problems = disputes.load_records(directory, disputes.maintainer_roles(maintainers))
    if problems:
        raise ModerationError("M-DISPUTE", "; ".join(problems[:5]))
    return disputes.exclusions(records)


def check() -> tuple[list[str], list[str]]:
    try:
        doc = strict_load(MAINTAINERS_PATH)
    except (OSError, ModerationError) as exc:
        return [f"reviews/maintainers.json: {exc}"], []
    logins, errors = maintainers_errors(doc)
    advisories, advisory_problems = load_advisories(ADVISORIES, logins)
    errors += advisory_problems
    notes = [f"{len(logins)} maintainer(s), {len(doc.get('candidates', []))} curated candidate record(s), "
             f"{len(advisories)} advisory record(s)"]
    return errors, notes


# --------------------------------------------------------------------------------------------
# Next catalog sequence.

def snapshot(root: Path) -> dict[str, str]:
    """``relative path -> sha256`` of every regular file below ``root`` (bounded)."""
    found: dict[str, str] = {}
    for directory, dirs, names in os.walk(root, followlinks=False):
        dirs.sort()
        for name in sorted(names):
            path = Path(directory) / name
            if path.is_symlink() or not path.is_file():
                continue
            if len(found) >= MAX_SNAPSHOT_FILES:
                raise ModerationError("M-BOUNDS", f"{root}: more than {MAX_SNAPSHOT_FILES} files")
            digest = hashlib.sha256()
            with path.open("rb") as handle:
                for chunk in iter(lambda: handle.read(1 << 20), b""):
                    digest.update(chunk)
            found[path.relative_to(root).as_posix()] = digest.hexdigest()
    return found


def next_catalog(previous: bytes, advisories: list[dict], *, published_at: str, expires_at: str,
                 ledger: dict | None = None) -> tuple[bytes, dict]:
    build_catalog = load_script("build-catalog.py")
    validate = load_script("validate-catalog.py")
    result = validate.validate_bytes(previous, policy="structural")
    if not result.ok:
        first = result.diagnostics[0]
        raise ModerationError("M-PREVIOUS", f"previous catalog is invalid: {first.code} at {first.path}")
    document = json.loads(previous.decode("utf-8"))
    advised = {(a["package"]["id"], a["package"]["version"], a["package"]["sha256"]): a for a in advisories}
    kept, removed = [], []
    for entry in document["entries"]:
        advisory = advised.get((entry["id"], entry["version"], entry["package"]["sha256"]))
        if advisory is None:
            kept.append(entry)
        else:
            item = {"id": entry["id"], "version": entry["version"], "sha256": entry["package"]["sha256"],
                    "advisory": advisory["id"], "classification": advisory["classification"],
                    "action": advisory["action"]}
            if "evidence" in advisory:  # rights disputes (LLEG-004) cite immutable evidence commitments, never the proof
                item["evidence"] = advisory["evidence"]
            removed.append(item)
    if not removed:
        raise ModerationError("M-NO-CHANGE", "no advised (id, version, sha256) is listed in the previous catalog")
    unmatched = sorted(set(a["id"] for a in advisories) - {r["advisory"] for r in removed})
    sequence = document["sequence"] + 1
    published, expires = validate.parse_utc(published_at), validate.parse_utc(expires_at)
    if published is None or expires is None or expires <= published:
        raise ModerationError("M-TIME", "published_at and expires_at must be UTC instants in order")
    if published < validate.parse_utc(document["published_at"]):
        raise ModerationError("M-TIME", "the next catalog cannot be published before the previous one")
    nxt = dict(document, sequence=sequence, published_at=published_at, expires_at=expires_at, entries=kept)
    raw = build_catalog.canonical_bytes(nxt)
    checked = validate.validate_bytes(raw, policy="structural")
    if not checked.ok:
        first = checked.diagnostics[0]
        raise ModerationError("M-CATALOG", f"{first.code} at {first.path}")
    digest = hashlib.sha256(raw).hexdigest()
    try:
        status = build_catalog.check_sequence(ledger or build_catalog.load_ledger(None), document["catalog_id"], sequence,
                                              published_at, digest)
    except build_catalog.CatalogError as exc:
        raise ModerationError("M-SEQUENCE", str(exc)) from exc
    receipt = {
        "moderation_receipt_version": 1,
        "catalog_id": document["catalog_id"],
        "previous": {"sequence": document["sequence"], "sha256": hashlib.sha256(previous).hexdigest(),
                     "entries": len(document["entries"])},
        "next": {"sequence": sequence, "sha256": digest, "size": len(raw), "entries": len(kept),
                 "published_at": published_at, "expires_at": expires_at, "sequence_status": status},
        "removed": removed,
        "advisories_not_in_catalog": unmatched,
        "local_files": "untouched",
    }
    return raw, receipt


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("check", help="validate maintainers, curated candidates and advisories")
    verify = commands.add_parser("verify-candidates", help="compare candidate digests with a reproducible release")
    verify.add_argument("--release", type=Path, required=True)
    nxt = commands.add_parser("next-catalog", help="publish moderation decisions as the next catalog sequence")
    nxt.add_argument("--previous", type=Path, required=True)
    nxt.add_argument("--advisories", type=Path, default=ADVISORIES)
    nxt.add_argument("--rights-disputes", type=Path, default=RIGHTS_DISPUTES,
                     help="rights dispute records whose active cases withhold their hashes (LLEG-004)")
    nxt.add_argument("--published-at", required=True)
    nxt.add_argument("--expires-at", required=True)
    nxt.add_argument("--out", type=Path, required=True)
    nxt.add_argument("--ledger", type=Path)
    nxt.add_argument("--record", action="store_true", help="append the new sequence to the ledger (trusted job)")
    nxt.add_argument("--release", type=Path, action="append", default=[], help="historic release files to prove unchanged")
    nxt.add_argument("--local-root", type=Path, action="append", default=[], help="app-owned local content to prove unchanged")
    nxt.add_argument("--maintainers", type=Path, default=MAINTAINERS_PATH)
    args = parser.parse_args(argv)
    try:
        if args.command == "check":
            errors, notes = check()
            for error in errors:
                print(f"ERROR {error}", file=sys.stderr)
            if errors:
                print(f"FAIL: {len(errors)} moderation record error(s).", file=sys.stderr)
                return 1
            print(f"PASS: {'; '.join(notes)}.")
            return 0
        doc = strict_load(MAINTAINERS_PATH)
        if args.command == "verify-candidates":
            problems = verify_candidates(doc, args.release)
            for problem in problems:
                print(f"MISMATCH {problem}", file=sys.stderr)
            print("PASS: every curated candidate digest matches the reproducible build." if not problems
                  else f"FAIL: {len(problems)} candidate digest problem(s).")
            return 1 if problems else 0
        logins, errors = maintainers_errors(strict_load(args.maintainers)) if args.maintainers != MAINTAINERS_PATH \
            else maintainers_errors(doc)
        advisories, problems = load_advisories(args.advisories, logins)
        if problems:
            raise ModerationError("M-ADVISORY", "; ".join(problems[:5]))
        advisories += load_rights_exclusions(args.rights_disputes, args.maintainers)
        guarded = [*args.release, *args.local_root, args.previous.parent]
        before = {str(path): snapshot(path) for path in guarded}
        out = args.out.resolve()
        if any(out == path.resolve() or path.resolve() in out.parents for path in guarded):
            raise ModerationError("M-OUT", "--out must be a new directory outside the previous catalog, releases and local roots")
        build_catalog = load_script("build-catalog.py")
        ledger = build_catalog.load_ledger(args.ledger)
        raw, receipt = next_catalog(args.previous.read_bytes(), advisories, published_at=args.published_at,
                                    expires_at=args.expires_at, ledger=ledger)
        out.mkdir(parents=True, exist_ok=True)
        (out / "catalog.json").write_bytes(raw)
        after = {str(path): snapshot(path) for path in guarded}
        changed = sorted(key for key in before if before[key] != after[key])
        if changed:
            raise ModerationError("M-HISTORIC-CHANGED", f"historic or local files changed: {changed}")
        receipt["unchanged"] = {Path(key).name: {"files": len(value),
                                                 "sha256": hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()}
                                for key, value in before.items()}
        (out / "moderation-receipt.json").write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8", newline="\n")
        if args.record and args.ledger:
            item = {"catalog_id": receipt["catalog_id"], "sequence": receipt["next"]["sequence"], "sha256": receipt["next"]["sha256"],
                    "size": receipt["next"]["size"], "published_at": args.published_at, "expires_at": args.expires_at,
                    "release_tag": "moderation"}
            if receipt["next"]["sequence_status"] == "new":
                ledger = {"ledger_version": ledger["ledger_version"], "releases": [*ledger["releases"], item]}
                args.ledger.write_text(json.dumps(ledger, indent=2) + "\n", encoding="utf-8", newline="\n")
        print(f"PASS: catalog sequence {receipt['previous']['sequence']} -> {receipt['next']['sequence']}: "
              f"removed {len(receipt['removed'])} advised entr(ies); historic and local files unchanged.")
        return 0
    except (ModerationError, OSError, KeyError, ValueError) as exc:
        print(f"FAIL: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
