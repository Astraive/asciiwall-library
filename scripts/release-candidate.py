#!/usr/bin/env python3
"""Compatible library 1.0 candidate: bill of materials and release evidence bundle (LREL-004).

``assemble --release DIR --commit SHA --kit DIR --out FILE [--environment-status STATUS]``
    Builds the release-candidate bill of materials from a ``build-library.py build`` output made at
    the clean, protected commit SHA:

    * every candidate package: identity, source kind, licence, the exact archive digest and size,
      its ArtifactReceipt, wide and portrait preview digests and dimensions, attribution and rights
      ledger digests, its human review status and record digest, resource budget result and
      measured-resource status, and whether the Windows conformance run imported these exact bytes;
    * the v1 offline kit built from those packages (``build-offline-kit.py``), verified;
    * the starter collections and their featured selection;
    * every gate evidence file with its digest (conformance, release rehearsal, compatibility
      matrix, key drill, moderation tabletop, dependency licence review, earlier gate records);
    * the blockers, each with the evidence that raised it and its decision owner.

    ``status`` is ``ready-for-release`` only when there is no blocker; otherwise ``candidate``.
    Blockers are derived, never typed by hand: pending reviews, blocked source kinds (from the
    conformance record), a missing production catalog key, an unverified release environment, a
    missing portrait or wide preview, packages outside their budgets, and missing conformance (which
    also holds the draft-format freeze). Each blocker
    carries ``approval: null`` until a named owner records a decision.

``check FILE [--changelog FILE]``
    Re-validates a committed bill of materials against the repository: every evidence digest equals
    the committed bytes (stale evidence means the bill must be reassembled), ``ready-for-release`` has no blocker and only approved packages, and the
    release notes list as downloadable only packages the bill marks approved and published.

Offline: reads repository files and local build outputs; executes nothing but the offline kit's
verification.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
BOM_VERSION = 1
COMMIT = re.compile(r"^[0-9a-f]{40}$")
CONFORMANCE = "reviews/gates/L3/conformance-windows.json"
REHEARSAL = "reviews/gates/L3/release-rehearsal.json"
EVIDENCE_FILES = (
    (CONFORMANCE, "LQA-004", "Windows source-kind, malformed-package, clean-import and signed-catalog conformance"),
    (REHEARSAL, "LREL-001", "trusted release rehearsal with the nonproduction key and a local store"),
    ("schemas/compatibility-matrix.json", "LIB-005", "compatibility matrix replayed through the engine at each pin"),
    ("reviews/compatibility/pin-upgrade-rehearsal-ec3a265a.json", "LIB-005", "pin-upgrade rehearsal"),
    ("reviews/security/key-drill-2026-12-15.json", "LREL-003", "nonproduction key rotation and recovery drill"),
    ("reviews/moderation/tabletop-2026-12-15.json", "LCOM-003", "moderation and takedown tabletop"),
    ("docs/dependency-license-review.md", "LLEG-003", "font and native media dependency licence review"),
    ("reviews/gates/L0/signoff.json", "LQA-L0", "L0 gate record"),
    ("reviews/gates/L1/signoff.json", "LQA-L1", "L1 gate record"),
    ("schemas/engine-schema-lock.json", "LIB-002", "reviewed engine and schema pin"),
)
OWNERS = {"curator": "@NeerajCodz", "maintainers": "@NeerajCodz", "user": "repository owner (user decision)"}


def load_script(filename: str):
    name = filename.replace("-", "_").removesuffix(".py")
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / filename)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


class CandidateError(Exception):
    pass


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def blocker(code: str, summary: str, owner: str, evidence: list[str], items: list[str] | None = None) -> dict:
    return {"code": code, "summary": summary, "owner": owner, "evidence": evidence, "items": items or [],
            "approval": None}


def package_rows(release: Path, commit: str, conformance: dict | None) -> list[dict]:
    build_catalog = load_script("build-catalog.py")
    budgets_module = load_script("check-budgets.py")
    lock = load_script("verify-engine.py").load_lock()
    budgets, budget_errors = budgets_module.load_budgets()
    if budgets is None:
        raise CandidateError(f"recipe budgets do not load: {budget_errors}")
    imported = {}
    if conformance:
        imported = {(row["id"], row["version"]): row for row in conformance["clean_import"]["packages"]}
    rows = []
    receipts = sorted((release / "receipts").glob("*.json"))
    if not receipts:
        raise CandidateError("the release holds no receipt")
    for path in receipts:
        receipt = read_json(path)
        where = f"receipts/{path.name}"
        try:
            build_catalog.check_receipt_shape(receipt, where, lock)
        except build_catalog.CatalogError as exc:
            raise CandidateError(str(exc)) from exc
        if receipt["source"]["revision"] != commit:
            raise CandidateError(f"{where}: built from {receipt['source']['revision']}, not {commit}")
        for item in [receipt["artifact"], *receipt["previews"], receipt["attribution"]]:
            data = (release / item["path"]).read_bytes()
            if (hashlib.sha256(data).hexdigest(), len(data)) != (item["sha256"], item["size"]):
                raise CandidateError(f"{item['path']} does not match its receipt")
        package = receipt["package"]
        slug = package["id"].rsplit(".", 1)[-1]
        recipe = ROOT / "wallpapers" / slug
        review_path = ROOT / "reviews" / slug / f"{package['version']}.json"
        review = read_json(review_path) if review_path.is_file() else {}
        meta = read_json(recipe / "recipe.json") if (recipe / "recipe.json").is_file() else {}
        observations = meta.get("resource_observations") or {}
        previews = {p["role"]: {"sha256": p["sha256"], "size": p["size"], "width": p["width"], "height": p["height"]}
                    for p in receipt["previews"]}
        conformance_row = imported.get((package["id"], package["version"]))
        rows.append({
            "id": package["id"], "version": package["version"], "name": package["name"],
            "source_kind": package["source_kind"], "license": package["license"],
            "package": {"name": Path(receipt["artifact"]["path"]).name, "sha256": receipt["artifact"]["sha256"],
                        "size": receipt["artifact"]["size"]},
            "receipt_sha256": sha256_file(path),
            "previews": previews,
            "attribution_sha256": receipt["attribution"]["sha256"],
            "rights_ledger_sha256": receipt["provenance"]["rights_ledger_sha256"],
            "review": {"status": review.get("status", "missing"), "reviewer": review.get("reviewer"),
                       "record_sha256": sha256_file(review_path) if review_path.is_file() else None},
            "resources": {"budget_findings": budgets_module.recipe_findings(recipe, budgets),
                          "measured": observations.get("status", "not-measured"),
                          "measurements": len(observations.get("measurements", []) or [])},
            "conformance": ("imported-windows" if conformance_row and conformance_row["sha256"] ==
                            receipt["artifact"]["sha256"] and conformance_row["result"] == "pass"
                            else "not-in-conformance-run"),
        })
    return rows


def collections() -> dict:
    selection = read_json(ROOT / "reviews" / "collection-selection.json")
    result = {}
    for path in sorted((ROOT / "collections").glob("*.json")):
        doc = read_json(path)
        result[doc["id"]] = {"members": [(m["id"], m["version"]) for m in doc.get("members", [])],
                             "featured": selection["collections"].get(doc["id"], {}).get("featured", []),
                             "descriptor_sha256": sha256_file(path)}
    return result


def evidence() -> list[dict]:
    return [{"path": rel, "ticket": ticket, "what": what, "sha256": sha256_file(ROOT / rel) if (ROOT / rel).is_file() else None}
            for rel, ticket, what in EVIDENCE_FILES]


def derive_blockers(rows: list[dict], conformance: dict | None, rehearsal: dict | None, environment: str) -> list[dict]:
    blockers = []
    pending = [f"{r['id']} {r['version']} ({r['review']['status']})" for r in rows if r["review"]["status"] != "approved"]
    if pending:
        blockers.append(blocker("B-REVIEW", f"{len(pending)} of {len(rows)} candidate packages have no approved human "
                                            "review; only approved packages can be staged for production",
                                OWNERS["curator"], ["reviews/<slug>/<version>.json", "docs/review-policy.md"], pending))
    missing_previews = [f"{r['id']} ({', '.join(sorted({'preview', 'preview-portrait'} - set(r['previews'])))})"
                        for r in rows if not {"preview", "preview-portrait"} <= set(r["previews"])]
    if missing_previews:
        blockers.append(blocker("B-PREVIEW", "packages without both a wide and a portrait preview", OWNERS["curator"],
                                ["receipts"], missing_previews))
    over = [f"{r['id']}: {r['resources']['budget_findings'][0]}" for r in rows if r["resources"]["budget_findings"]]
    if over:
        blockers.append(blocker("B-RESOURCES", "packages outside the reviewed resource budgets", OWNERS["curator"],
                                ["schemas/recipe-budgets.json"], over))
    if conformance is None:
        blockers.append(blocker("B-CONFORMANCE", "no LQA-004 conformance record", OWNERS["maintainers"], [CONFORMANCE]))
    else:
        blocked = sorted(k for k, v in conformance["source_kinds"].items() if v["status"] != "pass")
        if blocked:
            blockers.append(blocker(
                "B-SOURCE-KINDS", "required source-kind conformance is missing: the pinned engine cannot produce or "
                                  "decode these kinds on the review host (no WebM encoder or FFmpeg worker, no ascii-clip "
                                  "writer with a built-in font); the draft format cannot be frozen",
                OWNERS["maintainers"], [CONFORMANCE, "docs/conformance-matrix.md"],
                [f"{k}: {conformance['source_kinds'][k].get('engine_probe', {}).get('code')}" for k in blocked]))
        if conformance["platforms"].get("macos", "").startswith("deferred") or \
                conformance["platforms"].get("linux", "").startswith("deferred"):
            blockers.append(blocker("B-PLATFORMS", "macOS and Linux conformance runs are deferred by user decision; "
                                                   "library 1.0 cannot claim those platforms",
                                    OWNERS["user"], [CONFORMANCE]))
        missing = [f"{r['id']} {r['version']}" for r in rows if r["conformance"] != "imported-windows"]
        if missing:
            blockers.append(blocker("B-CONFORMANCE", "candidate packages whose exact bytes were not imported by the "
                                                     "conformance run", OWNERS["maintainers"], [CONFORMANCE], missing))
    if rehearsal is None or rehearsal.get("result") != "pass":
        blockers.append(blocker("B-REHEARSAL", "no passing trusted release rehearsal", OWNERS["maintainers"], [REHEARSAL]))
    if not (ROOT / "schemas" / "catalog-signing-keys.json").is_file():
        blockers.append(blocker("B-SIGNING-KEY", "no production catalog key is pinned (schemas/catalog-signing-keys.json); "
                                                 "custodians and the catalog signer are undecided", OWNERS["user"],
                                ["docs/key-management-runbook.md", "docs/release-runbook.md"]))
    if environment != "configured":
        blockers.append(blocker("B-ENVIRONMENT", f"the protected library-release environment is {environment}; the "
                                                 "release workflow stops at preflight", OWNERS["maintainers"],
                                ["docs/ci-and-release.md#maintainer-setup-one-time-repository-admin"]))
    return blockers


def assemble(release: Path, commit: str, kit: Path, environment: str) -> dict:
    if not COMMIT.fullmatch(commit):
        raise CandidateError("--commit must be a 40-hex commit")
    offline_kit = load_script("build-offline-kit.py")
    conformance = read_json(ROOT / CONFORMANCE) if (ROOT / CONFORMANCE).is_file() else None
    rehearsal = read_json(ROOT / REHEARSAL) if (ROOT / REHEARSAL).is_file() else None
    rows = package_rows(release, commit, conformance)
    kit_files = offline_kit.build_kit(release, kit)
    offline_kit.verify_kit(kit)
    lock = load_script("verify-engine.py").load_lock()
    blockers = derive_blockers(rows, conformance, rehearsal, environment)
    return {
        "bom_version": BOM_VERSION,
        "ticket": "LREL-004",
        "candidate": "library-1.0-rc",
        "status": "candidate" if blockers else "ready-for-release",
        "library": {"repository": "Astraive/asciiwall-library", "revision": commit},
        "engine": {"commit": lock["engine"]["commit"], "version": lock["engine"]["version"],
                   "toolchain": lock["engine"]["toolchain"], "lock_sha256": lock["_sha256"],
                   "executables": [{"target": e["target"], "sha256": e["sha256"]} for e in lock["executables"]]},
        "scope": {"briefs": 36, "implemented_as_candidates": len(rows),
                  "not_implemented": "the 8 rights-cleared media briefs and the 8 later-capability briefs are not "
                                     "implemented; they are not part of this candidate and are not downloadable"},
        "packages": rows,
        "collections": collections(),
        "offline_kit": {"files": len(kit_files), "packages": sum(1 for f in kit_files if f.startswith("packages/")),
                        "sha256sums_sha256": sha256_file(kit / "SHA256SUMS"), "verified": True},
        "conformance": None if conformance is None else {
            "result": conformance["result"], "library_revision": conformance["library"]["revision"],
            "source_kinds": {k: v["status"] for k, v in conformance["source_kinds"].items()},
            "malformed_cases": len(conformance["malformed_corpus"]["cases"]),
            "signed_catalog_sha256": conformance["signed_catalog"]["catalog_sha256"]},
        "rehearsal": None if rehearsal is None else {
            "result": rehearsal["result"], "library_revision": rehearsal["library"]["revision"],
            "catalog_sha256": rehearsal["publication"]["catalog_sha256"],
            "signature_sha256": rehearsal["publication"]["signature_sha256"],
            "activated": rehearsal["activated"]},
        "evidence": evidence(),
        "unsupported": ["macOS and Linux (deferred by user decision; not exercised)",
                        "video, rendered-video and ascii-clip source kinds (blocked at the reviewed engine pin)",
                        "the 16 media and later-capability briefs (not implemented)"],
        "blockers": blockers,
    }


DOWNLOADABLE = re.compile(r"^## Downloadable wallpapers\s*$", re.MULTILINE)


def check(bom: dict, changelog: str | None = None, *, strict: bool = True) -> list[str]:
    """Honesty rules always; with ``strict`` (release time) also that every evidence digest still equals
    the committed bytes. The repository gate runs non-strict, so an unrelated change to an evidence file
    elsewhere does not break ``main``; it makes the bill stale until it is reassembled."""
    problems = []
    if bom.get("bom_version") != BOM_VERSION or bom.get("ticket") != "LREL-004":
        return ["an LREL-004 bill of materials (bom_version 1) is required"]
    if not COMMIT.fullmatch(str(bom.get("library", {}).get("revision"))):
        problems.append("library revision must be a 40-hex commit")
    for item in bom.get("evidence", []):
        path = ROOT / item["path"]
        actual = sha256_file(path) if path.is_file() else None
        if strict and actual != item["sha256"]:
            problems.append(f"{item['path']}: digest differs from the committed bytes; reassemble the bill")
    for name in (CONFORMANCE, REHEARSAL) if strict else ():
        if not (ROOT / name).is_file():
            problems.append(f"{name} is missing")
    blockers = bom.get("blockers", [])
    if bom.get("status") == "ready-for-release":
        if blockers:
            problems.append("ready-for-release with open blockers")
        if any(p["review"]["status"] != "approved" for p in bom.get("packages", [])):
            problems.append("ready-for-release with an unapproved package")
    elif bom.get("status") != "candidate":
        problems.append("status must be candidate or ready-for-release")
    elif not blockers:
        problems.append("a candidate without blockers must be ready-for-release")
    for item in blockers:
        if not item.get("owner") or not item.get("summary"):
            problems.append(f"{item.get('code')}: every blocker names its owner and what it blocks")
        approval = item.get("approval")
        if approval is not None and not re.fullmatch(r"@[A-Za-z0-9-]+", str(approval.get("by", ""))):
            problems.append(f"{item.get('code')}: an approval names a @login")
    if changelog is not None:
        match = DOWNLOADABLE.search(changelog)
        if not match:
            problems.append("release notes need a '## Downloadable wallpapers' section")
        else:
            section = changelog[match.end():].split("\n## ", 1)[0]
            listed = set(re.findall(r"`(org\.asciiwall\.library\.[a-z0-9-]+)`", section))
            approved = {p["id"] for p in bom.get("packages", []) if p["review"]["status"] == "approved"}
            if bom.get("status") != "ready-for-release" and listed:
                problems.append(f"release notes list downloadable wallpapers before release: {sorted(listed)}")
            elif listed - approved:
                problems.append(f"release notes list unapproved packages as downloadable: {sorted(listed - approved)}")
    return problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    commands = parser.add_subparsers(dest="command", required=True)
    build = commands.add_parser("assemble")
    build.add_argument("--release", type=Path, required=True)
    build.add_argument("--commit", required=True)
    build.add_argument("--kit", type=Path, required=True)
    build.add_argument("--out", type=Path, required=True)
    build.add_argument("--environment-status", default="not configured",
                       help="observed state of the library-release environment (configured / not configured)")
    checker = commands.add_parser("check")
    checker.add_argument("bom", type=Path)
    checker.add_argument("--changelog", type=Path)
    args = parser.parse_args(argv)
    try:
        if args.command == "assemble":
            bom = assemble(args.release, args.commit, args.kit, args.environment_status)
            args.out.write_text(json.dumps(bom, indent=2) + "\n", encoding="utf-8", newline="\n")
            print(f"{bom['status'].upper()}: {len(bom['packages'])} package(s), {len(bom['blockers'])} blocker(s): "
                  f"{', '.join(b['code'] for b in bom['blockers'])}", file=sys.stderr)
            return 0
        problems = check(read_json(args.bom), args.changelog.read_text(encoding="utf-8") if args.changelog else None)
        for problem in problems:
            print(f"FAIL: {problem}", file=sys.stderr)
        if not problems:
            print(f"PASS: {args.bom.name} is a consistent LREL-004 bill of materials", file=sys.stderr)
        return 1 if problems else 0
    except CandidateError as exc:
        print(f"FAIL: {exc}", file=sys.stderr)
        return 1
    except Exception as exc:
        if type(exc).__name__ == "KitError":
            print(f"FAIL: {exc}", file=sys.stderr)
            return 1
        raise


if __name__ == "__main__":
    sys.exit(main())
