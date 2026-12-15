#!/usr/bin/env python3
"""Duplicate identities, byte clones and weakly differentiated featured variants (LQA-003).

Integrity conflicts block; similarity is only ever *flagged* for human curation, because a hash
or a structural comparison cannot prove two artworks are the same or different.

Blocking findings (stable codes):

* ``D-IDENTITY``  two source recipes, built packages or catalog entries claim one package id, or
  one ``(id, version)`` appears twice in a release or catalog;
* ``D-CONFLICT``  one ``(id, version)`` names different bytes: across the release receipts and the
  catalog, or, with ``--base REF``, a recipe that keeps its version while its receipted bytes
  changed since ``REF`` (an existing version is never overwritten: bump the version);
* ``D-CLONE``     byte-identical author content (scene, preset or preview bytes) under two
  identities, or a built package whose bytes alias another identity, unless a reviewed variant
  exception covers that pair;
* ``D-PRESET``    a recipe ships two presets (or a preset and ``scene.json``) with identical scene
  bytes and settings: weakly differentiated presets;
* ``D-SELECTION`` ``reviews/collection-selection.json`` must list, for every collection, the exact
  featured and excluded versions with a rationale; featured entries equal the descriptor's
  featured members, are never clones of one another (no padding by clone count), and any flagged
  near-duplicate featured pair needs a reviewed exception with a named reviewer.

Review flags (``D-NEAR-...``), reported but not blocking outside featured selections:

* ``D-NEAR-PALETTE``  two recipes' scenes share structure and every non-color parameter;
* ``D-NEAR-PARAMS``   same structure, every numeric parameter within 10%;
* ``D-NEAR-PREVIEW``  same-layout previews whose 16 x 9 luminance block grids correlate at 0.97 or
  more (the same composition, whatever the palette or overall brightness).

Reads repository files (and with ``--base`` the git object store) only; executes no engine code.
"""
from __future__ import annotations

import argparse
import hashlib
import itertools
import json
import math
import os
from pathlib import Path
import struct
import subprocess
import sys
from typing import Any
import zlib

ROOT = Path(__file__).resolve().parents[1]
SELECTION = Path("reviews") / "collection-selection.json"
MAX_JSON_BYTES = 4 * 1024 * 1024
MAX_PNG_PIXELS = 64_000_000
CLONE_ROLES = ("scene.json", "presets/", "preview.png", "preview-portrait.png", "fallback.png")
PREVIEW_LAYOUTS = ("preview.png", "preview-portrait.png")
GRID = (16, 9)
NEAR_CORRELATION = 0.97
NEAR_PARAMS = 0.10


class Finding(str):
    def __new__(cls, code: str, where: str, detail: str) -> "Finding":
        return super().__new__(cls, f"{code} {where}: {detail}")

    @property
    def code(self) -> str:
        return self.split(" ", 1)[0]


def _strict(raw: bytes) -> Any:
    def no_duplicates(pairs: list[tuple[str, object]]) -> dict[str, object]:
        result: dict[str, object] = {}
        for key, value in pairs:
            if key in result:
                raise ValueError(f"duplicate JSON key {key!r}")
            result[key] = value
        return result

    if len(raw) > MAX_JSON_BYTES:
        raise ValueError("JSON document too large")
    return json.loads(raw.decode("utf-8"), object_pairs_hook=no_duplicates)


def _load(path: Path) -> Any:
    try:
        return _strict(path.read_bytes())
    except (OSError, UnicodeError, ValueError):
        return None


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def pair(a: str, b: str) -> tuple[str, str]:
    return (a, b) if a <= b else (b, a)


# --- PNG luminance signature -----------------------------------------------------------------

def _paeth(a: int, b: int, c: int) -> int:
    p = a + b - c
    pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
    return a if pa <= pb and pa <= pc else b if pb <= pc else c


def decode_png(data: bytes) -> tuple[int, int, int, bytes]:
    """(width, height, bytes per pixel, unfiltered pixels) of an 8-bit non-interlaced PNG."""
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError("not a PNG")
    offset, idat, header = 8, bytearray(), None
    while offset + 8 <= len(data):
        length, kind = struct.unpack(">I4s", data[offset:offset + 8])
        body = data[offset + 8:offset + 8 + length]
        if kind == b"IHDR":
            header = struct.unpack(">IIBBBBB", body)
        elif kind == b"IDAT":
            idat += body
        elif kind == b"IEND":
            break
        offset += 12 + length
    if header is None:
        raise ValueError("PNG without IHDR")
    width, height, depth, color, _, _, interlace = header
    channels = {0: 1, 2: 3, 4: 2, 6: 4}.get(color)
    if depth != 8 or channels is None or interlace or not 0 < width * height <= MAX_PNG_PIXELS:
        raise ValueError("unsupported PNG (8-bit gray/RGB/RGBA, non-interlaced, bounded)")
    stride = width * channels
    raw = zlib.decompressobj().decompress(bytes(idat), (stride + 1) * height + 1)
    if len(raw) != (stride + 1) * height:
        raise ValueError("PNG data length does not match its header")
    out = bytearray(stride * height)
    previous = bytearray(stride)
    for row in range(height):
        start = row * (stride + 1)
        kind, line = raw[start], bytearray(raw[start + 1:start + 1 + stride])
        if kind == 1:
            for i in range(channels, stride):
                line[i] = (line[i] + line[i - channels]) & 255
        elif kind == 2:
            line = bytearray((x + y) & 255 for x, y in zip(line, previous))
        elif kind == 3:
            for i in range(stride):
                left = line[i - channels] if i >= channels else 0
                line[i] = (line[i] + ((left + previous[i]) >> 1)) & 255
        elif kind == 4:
            for i in range(stride):
                left = line[i - channels] if i >= channels else 0
                upper_left = previous[i - channels] if i >= channels else 0
                line[i] = (line[i] + _paeth(left, previous[i], upper_left)) & 255
        elif kind != 0:
            raise ValueError(f"unknown PNG filter {kind}")
        out[row * stride:(row + 1) * stride] = line
        previous = line
    return width, height, channels, bytes(out)


def luminance_grid(data: bytes) -> list[float]:
    """Mean luminance of each cell of a 16 x 9 grid, sampled every 4 pixels."""
    width, height, channels, pixels = decode_png(data)
    columns, rows = GRID
    sums = [0.0] * (columns * rows)
    counts = [0] * (columns * rows)
    for y in range(0, height, 4):
        cell_row = min(rows - 1, y * rows // height) * columns
        base = y * width * channels
        for x in range(0, width, 4):
            index = base + x * channels
            if channels >= 3:
                value = 0.2126 * pixels[index] + 0.7152 * pixels[index + 1] + 0.0722 * pixels[index + 2]
            else:
                value = float(pixels[index])
            cell = cell_row + min(columns - 1, x * columns // width)
            sums[cell] += value
            counts[cell] += 1
    return [total / count if count else 0.0 for total, count in zip(sums, counts)]


def preview_similarity(a: list[float], b: list[float]) -> tuple[float, float]:
    """(Pearson correlation of the grids, relative brightness difference)."""
    mean_a, mean_b = sum(a) / len(a), sum(b) / len(b)
    cov = sum((x - mean_a) * (y - mean_b) for x, y in zip(a, b))
    var_a = sum((x - mean_a) ** 2 for x in a)
    var_b = sum((y - mean_b) ** 2 for y in b)
    if var_a == 0 or var_b == 0:
        correlation = 1.0 if var_a == var_b and abs(mean_a - mean_b) < 1 else 0.0
    else:
        correlation = cov / math.sqrt(var_a * var_b)
    brightness = abs(mean_a - mean_b) / max(mean_a, mean_b, 1.0)
    return correlation, brightness


# --- scene structure ---------------------------------------------------------------------------

def scene_shape(scene: dict[str, Any]) -> tuple[Any, dict[str, Any], dict[str, Any]] | None:
    """(topology, colors, numbers) of a scene: topology is node kinds, non-numeric non-color
    parameters and edges; colors and numbers are keyed by node id and parameter name."""
    nodes = scene.get("nodes")
    if not isinstance(nodes, list):
        return None
    kinds, colors, numbers, others = [], {}, {}, []
    for node in nodes:
        if not isinstance(node, dict) or not isinstance(node.get("params"), dict):
            return None
        kinds.append((node.get("id"), node.get("kind")))
        for name, value in sorted(node["params"].items()):
            key = f"{node.get('id')}.{name}"
            if isinstance(value, str) and value.startswith("#"):
                colors[key] = value
            elif isinstance(value, (int, float)) and not isinstance(value, bool):
                numbers[key] = float(value)
            else:
                others.append((key, json.dumps(value, sort_keys=True)))
    edges = sorted(json.dumps(edge, sort_keys=True) for edge in scene.get("edges", []))
    topology = (tuple(sorted(kinds)), tuple(sorted(others)), tuple(edges), scene.get("output"), tuple(sorted(numbers)))
    return topology, colors, numbers


def near_scene(a: dict[str, Any], b: dict[str, Any]) -> str | None:
    shape_a, shape_b = scene_shape(a), scene_shape(b)
    if shape_a is None or shape_b is None or shape_a[0] != shape_b[0]:
        return None
    if shape_a[2] == shape_b[2]:
        return "D-NEAR-PALETTE" if shape_a[1] != shape_b[1] else "D-NEAR-PARAMS"
    for key, value in shape_a[2].items():
        other = shape_b[2][key]
        if abs(value - other) > NEAR_PARAMS * max(abs(value), abs(other), 1e-9):
            return None
    return "D-NEAR-PARAMS"


# --- recipes -----------------------------------------------------------------------------------

def recipe_index(root: Path) -> dict[str, dict[str, Any]]:
    recipes: dict[str, dict[str, Any]] = {}
    base = root / "wallpapers"
    for recipe in sorted(p for p in base.iterdir() if p.is_dir()) if base.is_dir() else []:
        manifest = _load(recipe / "manifest-source.json")
        if not isinstance(manifest, dict):
            continue  # check-recipe.py reports unreadable recipes
        files = {p.relative_to(recipe).as_posix(): p for p in recipe.rglob("*") if p.is_file()}
        meta = _load(recipe / "recipe.json")
        receipt_path = recipe / "engine-receipt.json"
        recipes[recipe.name] = {
            "id": manifest.get("id"), "version": manifest.get("version"), "files": files,
            "digests": {name: _sha256(path.read_bytes()) for name, path in files.items()},
            "presets": meta.get("presets", []) if isinstance(meta, dict) else [],
            "receipt": _sha256(receipt_path.read_bytes()) if receipt_path.is_file() else None,
        }
    return recipes


def _exceptions(selection: Any) -> set[tuple[str, str]]:
    covered: set[tuple[str, str]] = set()
    for item in selection.get("variant_exceptions", []) if isinstance(selection, dict) else []:
        members = item.get("members", []) if isinstance(item, dict) else []
        ids = [m.get("id") for m in members if isinstance(m, dict)]
        for a, b in itertools.combinations(sorted(str(i) for i in ids), 2):
            covered.add((a, b))
    return covered


def recipe_findings(recipes: dict[str, dict[str, Any]], exceptions: set[tuple[str, str]]) -> tuple[list[Finding], list[Finding], set[tuple[str, str]]]:
    """(blocking findings, review flags, flagged identity pairs) across the source recipes."""
    errors: list[Finding] = []
    flags: list[Finding] = []
    flagged: set[tuple[str, str]] = set()
    by_id: dict[str, list[str]] = {}
    for slug, recipe in recipes.items():
        by_id.setdefault(str(recipe["id"]), []).append(slug)
    for package_id, slugs in sorted(by_id.items()):
        if len(slugs) > 1:
            errors.append(Finding("D-IDENTITY", package_id, f"claimed by recipes {', '.join(slugs)}"))
    owners: dict[str, list[tuple[str, str]]] = {}
    for slug, recipe in recipes.items():
        for name, digest in recipe["digests"].items():
            if name.startswith(CLONE_ROLES):
                owners.setdefault(digest, []).append((slug, name))
        seen: dict[tuple[str, str], str] = {}
        for preset in recipe["presets"]:
            if not isinstance(preset, dict) or preset.get("scene") not in recipe["digests"]:
                continue
            key = (recipe["digests"][preset["scene"]], json.dumps(preset.get("settings"), sort_keys=True))
            if key in seen:
                errors.append(Finding("D-PRESET", f"wallpapers/{slug}/recipe.json",
                                      f"presets {seen[key]!r} and {preset.get('id')!r} have identical scene bytes and "
                                      "settings; differentiate or drop one"))
            seen[key] = str(preset.get("id"))
    for digest, places in sorted(owners.items()):
        slugs = sorted({slug for slug, _ in places})
        for a, b in itertools.combinations(slugs, 2):
            identities = pair(str(recipes[a]["id"]), str(recipes[b]["id"]))
            flagged.add(identities)
            if identities not in exceptions:
                names = ", ".join(f"{slug}/{name}" for slug, name in places)
                errors.append(Finding("D-CLONE", f"wallpapers/{a}", f"byte-identical content {digest[:12]} in {names}"))
    slugs = sorted(recipes)
    scenes = {slug: _load(recipes[slug]["files"]["scene.json"]) for slug in slugs if "scene.json" in recipes[slug]["files"]}
    grids: dict[tuple[str, str], list[float]] = {}
    for slug in slugs:
        for layout in PREVIEW_LAYOUTS:
            path = recipes[slug]["files"].get(layout)
            if path is not None:
                try:
                    grids[(slug, layout)] = luminance_grid(path.read_bytes())
                except (OSError, ValueError, zlib.error) as exc:
                    errors.append(Finding("D-IDENTITY", f"wallpapers/{slug}/{layout}", f"preview cannot be decoded ({exc})"))
    for a, b in itertools.combinations(slugs, 2):
        identities = pair(str(recipes[a]["id"]), str(recipes[b]["id"]))
        if isinstance(scenes.get(a), dict) and isinstance(scenes.get(b), dict):
            code = near_scene(scenes[a], scenes[b])
            if code:
                flagged.add(identities)
                flags.append(Finding(code, f"wallpapers/{a} ~ wallpapers/{b}",
                                     "scenes share structure; a reviewer must confirm the variants are clearly differentiated"))
        for layout in PREVIEW_LAYOUTS:
            if (a, layout) in grids and (b, layout) in grids:
                correlation, brightness = preview_similarity(grids[(a, layout)], grids[(b, layout)])
                if correlation >= NEAR_CORRELATION:
                    flagged.add(identities)
                    flags.append(Finding("D-NEAR-PREVIEW", f"wallpapers/{a}/{layout} ~ wallpapers/{b}/{layout}",
                                         f"luminance layout correlation {correlation:.3f}, brightness difference "
                                         f"{brightness:.1%}; review for a near-duplicate"))
    return errors, flags, flagged


def _git_env() -> dict[str, str]:
    """The environment without inherited repository overrides (a git hook exports GIT_DIR and
    GIT_INDEX_FILE), so ``git`` always reads the repository at ``root``."""
    return {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}


def base_conflicts(recipes: dict[str, dict[str, Any]], base: str, root: Path) -> list[Finding]:
    """An existing (id, version) at ``base`` must keep its exact receipted bytes."""
    errors = []
    for slug, recipe in recipes.items():
        def show(name: str) -> bytes | None:
            done = subprocess.run(["git", "show", f"{base}:wallpapers/{slug}/{name}"], cwd=root,
                                  capture_output=True, timeout=60, env=_git_env())
            return done.stdout if done.returncode == 0 else None

        old_manifest, old_receipt = show("manifest-source.json"), show("engine-receipt.json")
        if old_manifest is None or old_receipt is None:
            continue
        try:
            manifest = _strict(old_manifest)
        except (UnicodeError, ValueError):
            continue
        if (manifest.get("id"), manifest.get("version")) == (recipe["id"], recipe["version"]) and \
                _sha256(old_receipt) != recipe["receipt"]:
            errors.append(Finding("D-CONFLICT", f"wallpapers/{slug}",
                                  f"{recipe['id']} {recipe['version']} changed since {base}; an existing version is never "
                                  "overwritten, bump manifest-source.json version"))
    return errors


# --- built packages and catalogs ---------------------------------------------------------------

def artifact_findings(release: Path | None, catalog: Path | None) -> list[Finding]:
    errors: list[Finding] = []
    named: dict[tuple[str, str], str] = {}
    by_hash: dict[str, set[str]] = {}

    def record(where: str, package_id: str, version: str, digest: str) -> None:
        key = (package_id, version)
        if key in named and named[key] != digest:
            errors.append(Finding("D-CONFLICT", where, f"{package_id} {version} names different bytes "
                                  f"({named[key][:12]} and {digest[:12]})"))
        named.setdefault(key, digest)
        by_hash.setdefault(digest, set()).add(package_id)

    if release is not None:
        seen: set[tuple[str, str]] = set()
        for path in sorted((release / "receipts").glob("*.json")):
            receipt = _load(path)
            if not isinstance(receipt, dict) or not isinstance(receipt.get("package"), dict) or \
                    not isinstance(receipt.get("artifact"), dict):
                errors.append(Finding("D-IDENTITY", f"receipts/{path.name}", "not a readable ArtifactReceipt"))
                continue
            key = (str(receipt["package"].get("id")), str(receipt["package"].get("version")))
            if key in seen:
                errors.append(Finding("D-IDENTITY", f"receipts/{path.name}", f"{key[0]} {key[1]} built twice"))
            seen.add(key)
            record(f"receipts/{path.name}", *key, str(receipt["artifact"].get("sha256")))
    if catalog is not None:
        doc = _load(catalog)
        entries = doc.get("entries") if isinstance(doc, dict) else None
        if not isinstance(entries, list):
            return errors + [Finding("D-IDENTITY", catalog.name, "not a readable catalog")]
        seen = set()
        for index, entry in enumerate(entries):
            if not isinstance(entry, dict) or not isinstance(entry.get("package"), dict):
                continue
            key = (str(entry.get("id")), str(entry.get("version")))
            if key in seen:
                errors.append(Finding("D-IDENTITY", f"{catalog.name} entries[{index}]", f"{key[0]} {key[1]} listed twice"))
            seen.add(key)
            record(f"{catalog.name} entries[{index}]", *key, str(entry["package"].get("sha256")))
    for digest, ids in sorted(by_hash.items()):
        if len(ids) > 1:
            errors.append(Finding("D-CLONE", f"package {digest[:12]}", f"identical bytes published as {', '.join(sorted(ids))}"))
    return errors


# --- featured selection ------------------------------------------------------------------------

def selection_findings(root: Path, recipes: dict[str, dict[str, Any]], flagged: set[tuple[str, str]],
                       clones: set[tuple[str, str]]) -> list[Finding]:
    where = SELECTION.as_posix()
    path = root / SELECTION
    collections = {}
    for descriptor in sorted((root / "collections").glob("*.json")):
        doc = _load(descriptor)
        if isinstance(doc, dict) and isinstance(doc.get("members"), list):
            collections[str(doc.get("id"))] = doc
    if not path.is_file():
        return [Finding("D-SELECTION", where, "missing: record featured and excluded versions per collection")] \
            if collections else []
    selection = _load(path)
    if not isinstance(selection, dict) or set(selection) != {"selection_version", "collections", "variant_exceptions"} \
            or selection["selection_version"] != 1 or not isinstance(selection["collections"], dict) \
            or not isinstance(selection["variant_exceptions"], list):
        return [Finding("D-SELECTION", where, "must hold exactly selection_version 1, collections and variant_exceptions")]
    errors: list[Finding] = []
    known = {(str(r["id"]), str(r["version"])) for r in recipes.values()}
    reviewed: set[tuple[str, str]] = set()
    for index, item in enumerate(selection["variant_exceptions"]):
        at = f"{where} variant_exceptions[{index}]"
        members = item.get("members") if isinstance(item, dict) else None
        if not isinstance(item, dict) or set(item) != {"members", "rationale", "reviewer"} or not isinstance(members, list) \
                or len(members) < 2 or not str(item.get("rationale", "")).strip():
            errors.append(Finding("D-SELECTION", at, "needs members (2+ {id, version}), rationale and reviewer"))
            continue
        for member in members:
            if not isinstance(member, dict) or (member.get("id"), member.get("version")) not in known:
                errors.append(Finding("D-SELECTION", at, f"member {member!r} is not an exact recipe version"))
        if isinstance(item["reviewer"], str) and item["reviewer"].startswith("@") and len(item["reviewer"]) > 1:
            ids = sorted(str(m.get("id")) for m in members if isinstance(m, dict))
            reviewed |= {pair(a, b) for a, b in itertools.combinations(ids, 2)}
    if set(selection["collections"]) != set(collections):
        errors.append(Finding("D-SELECTION", where, f"collections must be exactly {sorted(collections)}"))
    for collection_id, doc in sorted(collections.items()):
        entry = selection["collections"].get(collection_id)
        at = f"{where} collections.{collection_id}"
        if not isinstance(entry, dict) or set(entry) != {"diversity_rationale", "featured", "excluded"} or \
                not str(entry.get("diversity_rationale", "")).strip():
            errors.append(Finding("D-SELECTION", at, "needs diversity_rationale, featured and excluded"))
            continue
        members = {(str(m.get("id")), str(m.get("version"))): m.get("featured") is True
                   for m in doc["members"] if isinstance(m, dict)}
        listed: dict[tuple[str, str], str] = {}
        for bucket, note in (("featured", "rationale"), ("excluded", "reason")):
            items = entry[bucket] if isinstance(entry[bucket], list) else []
            for item in items:
                if not isinstance(item, dict) or set(item) != {"id", "version", note} or not str(item.get(note, "")).strip():
                    errors.append(Finding("D-SELECTION", f"{at}.{bucket}", f"entries are {{id, version, {note}}}"))
                    continue
                key = (str(item["id"]), str(item["version"]))
                if key in listed:
                    errors.append(Finding("D-SELECTION", f"{at}.{bucket}", f"{key[0]} {key[1]} listed twice"))
                listed[key] = bucket
        if set(listed) != set(members):
            errors.append(Finding("D-SELECTION", at, "must list every member's exact version once, featured or excluded"))
        for key, bucket in listed.items():
            if key in members and members[key] != (bucket == "featured"):
                errors.append(Finding("D-SELECTION", at, f"{key[0]} {key[1]} is {bucket} here but not in the descriptor"))
        featured = sorted(key[0] for key, bucket in listed.items() if bucket == "featured")
        for a, b in itertools.combinations(featured, 2):
            if pair(a, b) in clones:
                errors.append(Finding("D-SELECTION", at, f"{a} and {b} are byte clones; a clone never fills a featured slot"))
            elif pair(a, b) in flagged and pair(a, b) not in reviewed:
                errors.append(Finding("D-SELECTION", at, f"featured {a} and {b} are flagged near-duplicates; "
                                      "record a reviewed variant exception or feature only one"))
    return errors


def duplicate_findings(root: Path = ROOT, base: str | None = None, release: Path | None = None,
                       catalog: Path | None = None) -> tuple[list[Finding], list[Finding]]:
    recipes = recipe_index(root)
    selection = _load(root / SELECTION) if (root / SELECTION).is_file() else {}
    exceptions = _exceptions(selection)
    errors, flags, flagged = recipe_findings(recipes, exceptions)
    clone_pairs: set[tuple[str, str]] = set()
    owners: dict[str, set[str]] = {}
    for recipe in recipes.values():
        for name, digest in recipe["digests"].items():
            if name.startswith(CLONE_ROLES):
                owners.setdefault(digest, set()).add(str(recipe["id"]))
    for ids in owners.values():
        clone_pairs |= {pair(a, b) for a, b in itertools.combinations(sorted(ids), 2)}
    if base:
        errors += base_conflicts(recipes, base, root)
    errors += artifact_findings(release, catalog)
    errors += selection_findings(root, recipes, flagged, clone_pairs)
    return errors, flags


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--base", help="git ref whose recipe versions must not be overwritten (e.g. origin/main)")
    parser.add_argument("--release", type=Path, help="release directory with receipts/ from build-library.py")
    parser.add_argument("--catalog", type=Path, help="generated catalog.json to check")
    args = parser.parse_args(argv)
    errors, flags = duplicate_findings(ROOT, args.base, args.release, args.catalog)
    for flag in flags:
        print(f"REVIEW {flag}")
    for error in errors:
        print(f"ERROR {error}", file=sys.stderr)
    if errors:
        print(f"FAIL: {len(errors)} duplicate or identity conflict(s).", file=sys.stderr)
        return 1
    print(f"PASS: no identity conflicts or byte clones; {len(flags)} near-duplicate flag(s) for human curation.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
