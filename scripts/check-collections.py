#!/usr/bin/env python3
"""Curated collection descriptors (CAT-004).

``collections/<id>.json`` is maintainer-owned author input: a closed descriptor that lists exact
package ids and versions and never embeds media.

    {"collection_version": 1, "id": "low-power", "kind": "low-power", "name": "Low Power",
     "summary": "...", "featured_limit": 3,
     "members": [{"id": "org.asciiwall.library.event-horizon", "version": "2.0.0", "featured": true}]}

Checks (stable codes):

* ``C-SHAPE``: closed fields, strict JSON, file name equals ``id``, ``kind`` is ``minimal``,
  ``reactive`` or ``low-power``, ``0..200`` members, ``featured_limit`` ``0..12``.
* ``C-DUPLICATE`` / ``C-CONFLICT``: a package appears once per collection; two versions of one
  package in one collection conflict.
* ``C-MISSING``: every member resolves to an exact ``(id, version)``: in the selected release
  catalog (``--catalog``), or, for the repository gate, in a receipt-verified recipe under
  ``wallpapers/`` (``check-recipe.py`` must pass for it).
* ``C-FEATURED``: at most ``featured_limit`` featured members, and featured members must be
  featured candidates in their ``recipe.json`` (repository mode).
* ``C-NEAR-DUPLICATE``: two featured members of one collection with the same source kind and
  nearly the same tags (Jaccard similarity of at least 0.8) or the same normalized name would make
  near-duplicate featured slots.
* ``C-KIND``: ``reactive`` members declare at least one pointer or window capability;
  ``low-power`` members ship a ``low-power`` preset in ``recipe.json`` (repository mode).

No network, no execution; descriptors and catalogs are bounded strict JSON.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
from pathlib import Path
import re
import sys
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
COLLECTIONS = ROOT / "collections"
WALLPAPERS = ROOT / "wallpapers"
MAX_DESCRIPTOR_BYTES = 256 * 1024
MAX_MEMBERS = 200
MAX_FEATURED = 12
KINDS = {"minimal", "reactive", "low-power"}
KEYS = {"collection_version", "id", "kind", "name", "summary", "featured_limit", "members"}
MEMBER_KEYS = {"id", "version", "featured"}
COLLECTION_ID = re.compile(r"^[a-z0-9][a-z0-9-]{0,39}$")
PACKAGE_ID = re.compile(r"^[a-z0-9]+(?:[.-][a-z0-9]+)+$")
REACTIVE_CAPABILITIES = {"pointer-position", "pointer-buttons", "window-rectangles", "window-state"}
NEAR_DUPLICATE_TAGS = 0.8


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


class Finding(tuple):
    def __new__(cls, code: str, where: str, detail: str) -> "Finding":
        return super().__new__(cls, (code, where, detail))

    @property
    def code(self) -> str:
        return self[0]

    def __str__(self) -> str:
        return f"[{self[0]}] {self[1]}: {self[2]}"


def strict(raw: bytes, where: str, findings: list[Finding]) -> Any:
    try:
        return validate_catalog.strict_loads(raw.decode("utf-8"))
    except (UnicodeError, ValueError, RecursionError) as exc:
        findings.append(Finding("C-SHAPE", where, f"not strict UTF-8 JSON ({exc})"))
        return None


def normalized_name(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", name.casefold())


def similar(a: dict, b: dict) -> bool:
    if a["source_kind"] != b["source_kind"]:
        return False
    if normalized_name(a["name"]) == normalized_name(b["name"]):
        return True
    tags_a, tags_b = set(a["tags"]), set(b["tags"])
    union = tags_a | tags_b
    return bool(union) and len(tags_a & tags_b) / len(union) >= NEAR_DUPLICATE_TAGS


def catalog_index(path: Path) -> dict[tuple[str, str], dict]:
    raw = validate_catalog.read_bounded(path)
    result = validate_catalog.validate_bytes(raw, policy="structural")
    if not result.ok:
        first = result.diagnostics[0]
        raise SystemExit(f"FAIL: {path.name}: {first.code} at {first.path}: {first.message}")
    return {(entry["id"], entry["version"]): {**entry, "recipe": None} for entry in result.catalog["entries"]}


def recipe_index() -> dict[tuple[str, str], dict]:
    """Receipt-verified curated recipes, described with the same fields a catalog entry carries."""
    check_recipe = load_script("check-recipe.py")
    index: dict[tuple[str, str], dict] = {}
    for recipe in sorted(p for p in WALLPAPERS.iterdir() if p.is_dir()) if WALLPAPERS.is_dir() else []:
        if check_recipe.check_recipe(recipe):
            continue
        manifest = json.loads((recipe / "manifest-source.json").read_text(encoding="utf-8"))
        metadata = json.loads((recipe / "recipe.json").read_text(encoding="utf-8"))
        capabilities = manifest.get("capabilities", {})
        index[(manifest["id"], manifest["version"])] = {
            "id": manifest["id"], "version": manifest["version"], "name": manifest["name"],
            "source_kind": manifest["source"]["kind"], "tags": manifest.get("tags", []),
            "capabilities_required": capabilities.get("required", []),
            "capabilities_optional": capabilities.get("optional", []),
            "recipe": metadata,
        }
    return index


def check_descriptor(path: Path, index: dict[tuple[str, str], dict]) -> list[Finding]:
    where = f"collections/{path.name}"
    findings: list[Finding] = []
    if path.is_symlink() or path.stat().st_size > MAX_DESCRIPTOR_BYTES:
        return [Finding("C-SHAPE", where, f"must be a regular file of at most {MAX_DESCRIPTOR_BYTES} bytes")]
    doc = strict(path.read_bytes(), where, findings)
    if doc is None:
        return findings
    if not isinstance(doc, dict) or set(doc) != KEYS:
        return [Finding("C-SHAPE", where, f"descriptor must hold exactly {sorted(KEYS)}")]
    if doc["collection_version"] != 1:
        findings.append(Finding("C-SHAPE", where, "collection_version must be 1"))
    if not isinstance(doc["id"], str) or not COLLECTION_ID.fullmatch(doc["id"]) or path.name != f"{doc['id']}.json":
        findings.append(Finding("C-SHAPE", where, "id must be kebab-case and match the file name"))
    if doc["kind"] not in KINDS:
        findings.append(Finding("C-SHAPE", where, f"kind must be one of {sorted(KINDS)}"))
    for key, limit in (("name", 80), ("summary", 300)):
        if not isinstance(doc[key], str) or not doc[key].strip() or len(doc[key]) > limit:
            findings.append(Finding("C-SHAPE", f"{where}.{key}", f"must be 1..{limit} characters"))
    limit = doc["featured_limit"]
    if not isinstance(limit, int) or isinstance(limit, bool) or not 0 <= limit <= MAX_FEATURED:
        findings.append(Finding("C-SHAPE", f"{where}.featured_limit", f"must be an integer 0..{MAX_FEATURED}"))
        limit = 0
    members = doc["members"]
    if not isinstance(members, list) or len(members) > MAX_MEMBERS:
        return findings + [Finding("C-SHAPE", f"{where}.members", f"must be a list of at most {MAX_MEMBERS}")]
    seen: dict[str, str] = {}
    featured: list[dict] = []
    for position, member in enumerate(members):
        at = f"{where}.members[{position}]"
        if not isinstance(member, dict) or set(member) != MEMBER_KEYS or not isinstance(member["featured"], bool):
            findings.append(Finding("C-SHAPE", at, "member must be exactly {id, version, featured: bool}"))
            continue
        package, version = member["id"], member["version"]
        if not isinstance(package, str) or not PACKAGE_ID.fullmatch(package) or validate_catalog.semver_key(version) is None:
            findings.append(Finding("C-SHAPE", at, "id must be a package id and version full SemVer"))
            continue
        if package in seen:
            code = "C-DUPLICATE" if seen[package] == version else "C-CONFLICT"
            findings.append(Finding(code, at, f"{package} is already listed (version {seen[package]})"))
            continue
        seen[package] = version
        entry = index.get((package, version))
        if entry is None:
            findings.append(Finding("C-MISSING", at, f"{package} {version} is not in the selected release"))
            continue
        recipe = entry.get("recipe")
        if doc["kind"] == "reactive" and not (set(entry["capabilities_required"]) | set(entry["capabilities_optional"])) \
                & REACTIVE_CAPABILITIES:
            findings.append(Finding("C-KIND", at, "reactive members must declare a pointer or window capability"))
        if doc["kind"] == "low-power" and recipe is not None and not any(
                preset.get("role") == "low-power" for preset in recipe.get("presets", [])):
            findings.append(Finding("C-KIND", at, "low-power members must ship a low-power preset"))
        if member["featured"]:
            if recipe is not None and recipe.get("featured_candidate") is not True:
                findings.append(Finding("C-FEATURED", at, "only featured candidates (recipe.json) can take a featured slot"))
            for other in featured:
                if similar(entry, other):
                    findings.append(Finding("C-NEAR-DUPLICATE", at, f"near-duplicate featured slot with {other['id']}"))
            featured.append(entry)
    if len(featured) > limit:
        findings.append(Finding("C-FEATURED", where, f"{len(featured)} featured members exceed featured_limit {limit}"))
    return findings


def collection_findings(directory: Path = COLLECTIONS, catalog: Path | None = None) -> tuple[int, list[Finding]]:
    paths = sorted(p for p in directory.glob("*.json")) if directory.is_dir() else []
    if not paths:
        return 0, []
    index = catalog_index(catalog) if catalog else recipe_index()
    findings: list[Finding] = []
    for path in paths:
        findings += check_descriptor(path, index)
    return len(paths), findings


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("--collections", type=Path, default=COLLECTIONS)
    parser.add_argument("--catalog", type=Path, help="resolve members in this release catalog instead of wallpapers/")
    args = parser.parse_args(argv)
    count, findings = collection_findings(args.collections, args.catalog)
    for finding in findings:
        print(finding, file=sys.stderr)
    if findings:
        return 1
    print(f"PASS: {count} collection descriptor(s); every member resolves "
          f"{'in ' + args.catalog.name if args.catalog else 'to a receipt-verified recipe'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
