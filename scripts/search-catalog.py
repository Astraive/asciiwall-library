#!/usr/bin/env python3
"""Offline search and filtering over a downloaded static catalog (CAT-004).

``python scripts/search-catalog.py CATALOG [--collections DIR] [filters...] [--json]``

Everything happens on local bytes: the catalog is bounded, strictly parsed and validated (and,
with ``--signature``/``--trusted-keys``, authenticated) before any filter runs. There is no
server query, account, analytics, database or network access, and nothing in the metadata is
executed or fetched; previews named by the catalog are not downloaded.

Filters combine with AND; repeated options of one filter combine with OR:

* ``--text WORDS``: every word appears (case-folded) in the name, summary, authors or tags;
* ``--tag TAG``, ``--license SPDX``, ``--source-kind KIND``, ``--author NAME``;
* ``--collection ID``: members of ``collections/<ID>.json`` (exact id and version);
* ``--feature NAME``: entries requiring this engine feature;
* ``--no-required-capabilities``: entries that need no global observer capability;
* ``--engine-version X.Y.Z``: entries whose ``engine_min_version`` is at most this host version.

Results are sorted by id and SemVer precedence. A license filter selects declared SPDX ids; it is
not legal approval.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
from pathlib import Path
import sys
from typing import Any

ROOT = Path(__file__).resolve().parents[1]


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


class SearchError(Exception):
    pass


def load_catalog(path: Path, *, policy: str = "curated", signature: Path | None = None,
                 trusted_keys: Path | None = None) -> dict[str, Any]:
    raw = validate_catalog.read_bounded(path)
    envelope = trusted = None
    if signature is not None:
        signing = load_script("catalog-signature.py")
        envelope = validate_catalog.read_bounded(signature, 4096)
        trusted = signing.load_trusted_keys(trusted_keys) if trusted_keys else {}
    result = validate_catalog.validate_bytes(raw, policy=policy, envelope=envelope, trusted_keys=trusted)
    if not result.ok:
        first = result.diagnostics[0]
        raise SearchError(f"{path.name}: {first.code} at {first.path}: {first.message}")
    return result.catalog


def load_collection(directory: Path, collection_id: str) -> set[tuple[str, str]]:
    path = directory / f"{collection_id}.json"
    if not path.is_file() or path.stat().st_size > 256 * 1024:
        raise SearchError(f"collection {collection_id!r} is not a bounded descriptor in {directory.name}/")
    doc = validate_catalog.strict_loads(path.read_text(encoding="utf-8"))
    return {(member["id"], member["version"]) for member in doc.get("members", [])}


def search(catalog: dict[str, Any], *, text: list[str] | None = None, tags: list[str] | None = None,
           licenses: list[str] | None = None, source_kinds: list[str] | None = None,
           authors: list[str] | None = None, features: list[str] | None = None,
           collection: set[tuple[str, str]] | None = None, no_required_capabilities: bool = False,
           engine_version: str | None = None) -> list[dict[str, Any]]:
    host = validate_catalog.semver_precedence(engine_version) if engine_version else None
    if engine_version and host is None:
        raise SearchError(f"--engine-version {engine_version!r} is not SemVer")
    words = [word.casefold() for phrase in text or [] for word in phrase.split()]
    found = []
    for entry in catalog["entries"]:
        haystack = " ".join([entry["name"], entry["summary"], *entry["authors"], *entry["tags"]]).casefold()
        if any(word not in haystack for word in words):
            continue
        if tags and not set(tags) & set(entry["tags"]):
            continue
        if licenses and entry["license"] not in licenses:
            continue
        if source_kinds and entry["source_kind"] not in source_kinds:
            continue
        if authors and not {a.casefold() for a in authors} & {a.casefold() for a in entry["authors"]}:
            continue
        if features and not set(features) & set(entry["features_required"]):
            continue
        if collection is not None and (entry["id"], entry["version"]) not in collection:
            continue
        if no_required_capabilities and entry["capabilities_required"]:
            continue
        if host is not None and validate_catalog.semver_precedence(entry["engine_min_version"]) > host:
            continue
        found.append(entry)
    return sorted(found, key=lambda e: (e["id"], validate_catalog.semver_precedence(e["version"])))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("catalog", type=Path)
    parser.add_argument("--policy", choices=("curated", "structural"), default="curated")
    parser.add_argument("--signature", type=Path)
    parser.add_argument("--trusted-keys", type=Path)
    parser.add_argument("--collections", type=Path, default=ROOT / "collections")
    parser.add_argument("--collection")
    parser.add_argument("--text", action="append")
    parser.add_argument("--tag", action="append")
    parser.add_argument("--license", action="append")
    parser.add_argument("--source-kind", action="append")
    parser.add_argument("--author", action="append")
    parser.add_argument("--feature", action="append")
    parser.add_argument("--no-required-capabilities", action="store_true")
    parser.add_argument("--engine-version")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    try:
        catalog = load_catalog(args.catalog, policy=args.policy, signature=args.signature, trusted_keys=args.trusted_keys)
        members = load_collection(args.collections, args.collection) if args.collection else None
        results = search(catalog, text=args.text, tags=args.tag, licenses=args.license, source_kinds=args.source_kind,
                         authors=args.author, features=args.feature, collection=members,
                         no_required_capabilities=args.no_required_capabilities, engine_version=args.engine_version)
    except (SearchError, ValueError, OSError) as exc:
        print(f"FAIL: {exc}", file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps([{"id": e["id"], "version": e["version"]} for e in results], indent=2))
    else:
        for entry in results:
            print(f"{entry['id']} {entry['version']}  {entry['name']}  [{entry['source_kind']}, {entry['license']}]")
    return 0


if __name__ == "__main__":
    sys.exit(main())
