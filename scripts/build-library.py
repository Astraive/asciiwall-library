#!/usr/bin/env python3
"""Build-input validation, source plan and pinned-packer gate for library packages (LIB-003).

Two commands, both fail-closed:

``plan RECIPE_DIR [--lock PATH] [--out FILE]``
    Strictly parses the build-input descriptor ``manifest-source.json`` (never a published
    manifest), refuses build commands and hook keys anywhere in it, incomplete or unknown
    licences, absolute creator paths, traversal, symlinks, undeclared-but-referenced files and
    budget overruns, then prints a deterministic source plan. The plan lists only files the
    descriptor declares, each with the SHA-256 and size of the bytes actually on disk. Files
    present in the directory but not declared are excluded and only counted.

``gate [--lock PATH]``
    Exits 0 only when the reviewed engine lock marks ``package pack`` and ``package validate`` as
    ``conformant``. Until LIB-003 conformance evidence flips those statuses, no packer use is
    permitted; the lock is the only authority and nothing on the command line can override it.

Packing itself is deliberately absent: the pinned packer's argument contract is not yet
conformance-verified, and inventing one here would be a shadow runtime. The plan emitted here is
the only input a later packer step may consume.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
LOCK_PATH = ROOT / "schemas" / "engine-schema-lock.json"
DESCRIPTOR = "manifest-source.json"
PLAN_VERSION = 1
MAX_DESCRIPTOR_BYTES = 256 * 1024
MAX_FILE_BYTES = 64 * 1024 * 1024
MAX_PACKAGE_BYTES = 256 * 1024 * 1024
MAX_FILES = 256
REQUIRED_INTERFACES = ("package pack", "package validate")
ALLOWED_TOP_KEYS = frozenset({
    "format", "format_version", "id", "version", "name", "summary", "authors", "license", "license_files",
    "engine", "source", "assets", "settings", "capabilities", "tags", "preview", "fallback",
})
BUILD_KEYS = frozenset({
    "command", "commands", "build", "build_command", "build_script", "script", "scripts", "exec", "run",
    "hook", "hooks", "shell", "install", "preinstall", "postinstall", "post_install", "pre_install",
})
PACKAGE_ID = re.compile(r"^org\.asciiwall\.library\.[a-z0-9][a-z0-9-]{0,62}$")
SEMVER = re.compile(r"^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$")
SPDX = re.compile(r"^[A-Za-z0-9][A-Za-z0-9.+-]{0,63}$")
LICENSE_REF = re.compile(r"^LicenseRef-[A-Za-z0-9.-]{1,60}$")
SAFE_REL = re.compile(r"^[A-Za-z0-9._-]+(?:/[A-Za-z0-9._-]+)*$")
COMMIT = re.compile(r"^[0-9a-f]{40}$")
CREATOR_PATH = re.compile(r"^(?:[A-Za-z]:[\\/]|\\\\|/(?:home|Users|root|tmp|var|etc|mnt|opt|private)/)")


class Finding(tuple):
    """A stable ``(code, where, detail)`` triple; tuples keep output and tests simple."""

    def __new__(cls, code: str, where: str, detail: str) -> "Finding":
        return super().__new__(cls, (code, where, detail))

    @property
    def code(self) -> str:
        return self[0]

    def __str__(self) -> str:
        return f"[{self[0]}] {self[1]}: {self[2]}"


class BuildRefused(Exception):
    """Raised when any input fails closed; carries every finding collected in the pass."""

    def __init__(self, findings: list[Finding]) -> None:
        self.findings = findings
        super().__init__("; ".join(str(finding) for finding in findings))


def strict_json(raw: bytes, where: str) -> object:
    def no_duplicates(pairs: list[tuple[str, object]]) -> dict[str, object]:
        result: dict[str, object] = {}
        for key, value in pairs:
            if key in result:
                raise ValueError(f"duplicate key {key!r}")
            result[key] = value
        return result

    def no_constants(token: str) -> object:
        raise ValueError(f"non-finite number {token}")

    try:
        return json.loads(raw.decode("utf-8"), object_pairs_hook=no_duplicates, parse_constant=no_constants)
    except (UnicodeError, ValueError) as exc:
        raise BuildRefused([Finding("E-JSON", where, f"invalid strict UTF-8 JSON ({exc})")]) from exc


def read_regular_file(path: Path, limit: int, where: str) -> bytes:
    if path.is_symlink() or not path.is_file():
        raise BuildRefused([Finding("E-PATH-LINK", where, "must be a regular file, not a link or directory")])
    size = path.stat().st_size
    if size > limit:
        raise BuildRefused([Finding("E-BUDGET", where, f"{size} bytes exceeds the {limit} byte limit")])
    return path.read_bytes()


def check_tree(value: object, where: str, findings: list[Finding]) -> None:
    """Refuses build hooks at any depth and creator-machine absolute paths in any string."""
    if isinstance(value, dict):
        for key, child in value.items():
            if key.lower() in BUILD_KEYS:
                findings.append(Finding("E-BUILD-COMMAND", f"{where}.{key}", "build commands and hooks are not allowed in package inputs"))
            check_tree(child, f"{where}.{key}", findings)
    elif isinstance(value, list):
        for index, child in enumerate(value):
            check_tree(child, f"{where}[{index}]", findings)
    elif isinstance(value, str) and CREATOR_PATH.search(value):
        findings.append(Finding("E-PATH-ABSOLUTE", where, "creator absolute paths must not appear in package inputs"))


def license_ok(value: object) -> bool:
    return isinstance(value, str) and bool(SPDX.match(value))


def check_descriptor(desc: object, findings: list[Finding]) -> None:
    where = "manifest-source"
    if not isinstance(desc, dict):
        findings.append(Finding("E-SCHEMA", where, "descriptor must be a JSON object"))
        return
    check_tree(desc, where, findings)
    unknown = set(desc) - ALLOWED_TOP_KEYS
    missing = ALLOWED_TOP_KEYS - set(desc)
    if unknown:
        findings.append(Finding("E-SCHEMA", where, f"unknown top-level keys {sorted(unknown)} (the descriptor is closed-world)"))
    if missing:
        findings.append(Finding("E-SCHEMA", where, f"missing keys {sorted(missing)}"))
    if desc.get("format") != "asciiwall" or desc.get("format_version") != "1.0":
        findings.append(Finding("E-SCHEMA", where, "format must be 'asciiwall' and format_version '1.0'"))
    if not isinstance(desc.get("id"), str) or not PACKAGE_ID.match(desc["id"]):
        findings.append(Finding("E-SCHEMA", f"{where}.id", "must match org.asciiwall.library.<slug>"))
    if not isinstance(desc.get("version"), str) or not SEMVER.match(desc["version"]):
        findings.append(Finding("E-SCHEMA", f"{where}.version", "must be strict MAJOR.MINOR.PATCH"))
    if not isinstance(desc.get("authors"), list) or not desc.get("authors"):
        findings.append(Finding("E-SCHEMA", f"{where}.authors", "at least one author is required"))

    top_license = desc.get("license")
    if not license_ok(top_license):
        findings.append(Finding("E-BUILD-LICENSE", f"{where}.license", "must be an SPDX identifier"))
    license_files = desc.get("license_files")
    if not isinstance(license_files, list) or not license_files:
        findings.append(Finding("E-BUILD-LICENSE", f"{where}.license_files", "at least one licence text file is required"))

    engine = desc.get("engine")
    if not isinstance(engine, dict) or not isinstance(engine.get("min_version"), str) or not SEMVER.match(engine["min_version"]):
        findings.append(Finding("E-SCHEMA", f"{where}.engine", "min_version must be strict semver"))
    elif not isinstance(engine.get("features_required"), list) or not all(isinstance(f, str) for f in engine["features_required"]):
        findings.append(Finding("E-SCHEMA", f"{where}.engine.features_required", "must be a list of feature names"))

    assets = desc.get("assets")
    asset_paths: set[str] = set()
    if not isinstance(assets, list) or not assets:
        findings.append(Finding("E-SCHEMA", f"{where}.assets", "at least one declared asset is required"))
        return
    for index, asset in enumerate(assets):
        at = f"{where}.assets[{index}]"
        if not isinstance(asset, dict) or not isinstance(asset.get("path"), str):
            findings.append(Finding("E-SCHEMA", at, "asset must be an object with a path"))
            continue
        if asset["path"] in asset_paths:
            findings.append(Finding("E-SCHEMA", at, f"duplicate asset path {asset['path']!r}"))
        asset_paths.add(asset["path"])
        asset_license = asset.get("license")
        if asset_license is None:
            findings.append(Finding("E-BUILD-LICENSE", at, "every asset must declare its licence"))
        elif not license_ok(asset_license):
            findings.append(Finding("E-BUILD-LICENSE", at, "asset licence must be an SPDX identifier"))
        elif asset_license != top_license and not (LICENSE_REF.match(asset_license) and isinstance(license_files, list) and license_files):
            findings.append(Finding("E-BUILD-LICENSE", at, f"asset licence {asset_license!r} differs from the package licence and is not a LicenseRef with licence text"))
        if not isinstance(asset.get("media_type"), str):
            findings.append(Finding("E-SCHEMA", at, "media_type is required"))

    for role in ("source", "preview", "fallback"):
        entry = desc.get(role)
        if not isinstance(entry, dict) or not isinstance(entry.get("path"), str):
            findings.append(Finding("E-SCHEMA", f"{where}.{role}", "must reference a path"))
        elif entry["path"] not in asset_paths:
            findings.append(Finding("E-SCHEMA", f"{where}.{role}", f"path {entry['path']!r} must also be a declared asset"))


def declared_paths(desc: dict) -> list[str]:
    paths = {asset["path"] for asset in desc["assets"]}
    paths.update(desc["license_files"])
    return sorted(paths)


def plan_files(recipe: Path, desc: dict, findings: list[Finding]) -> list[dict[str, object]]:
    licence_of = {asset["path"]: asset.get("license") for asset in desc["assets"] if isinstance(asset, dict) and "path" in asset}
    root = recipe.resolve()
    entries: list[dict[str, object]] = []
    total = 0
    paths = declared_paths(desc)
    if len(paths) > MAX_FILES:
        raise BuildRefused([Finding("E-BUDGET", "manifest-source", f"{len(paths)} files exceeds {MAX_FILES}")])
    for rel in paths:
        where = f"file {rel}"
        if ".." in rel.split("/") or "\\" in rel or rel.startswith("/") or ":" in rel:
            findings.append(Finding("E-PATH-UNSAFE", where, "paths must be relative, forward-slash and free of traversal"))
            continue
        if not SAFE_REL.match(rel):
            findings.append(Finding("E-PATH-UNSAFE", where, "path characters outside [A-Za-z0-9._-] are not allowed"))
            continue
        full = recipe / rel
        if not full.exists():
            findings.append(Finding("E-MISSING-FILE", where, "declared file is absent from the recipe directory"))
            continue
        try:
            full.resolve().relative_to(root)
        except ValueError:
            findings.append(Finding("E-PATH-UNSAFE", where, "resolves outside the recipe directory"))
            continue
        try:
            raw = read_regular_file(full, MAX_FILE_BYTES, where)
        except BuildRefused as exc:
            findings.extend(exc.findings)
            continue
        total += len(raw)
        if total > MAX_PACKAGE_BYTES:
            raise BuildRefused([Finding("E-BUDGET", where, f"package inputs exceed {MAX_PACKAGE_BYTES} bytes")])
        entries.append({
            "path": rel,
            "sha256": hashlib.sha256(raw).hexdigest(),
            "size": len(raw),
            "license": licence_of.get(rel, desc["license"]),
        })
    return entries


def count_undeclared(recipe: Path, declared: list[str]) -> int:
    present = {p.relative_to(recipe).as_posix() for p in recipe.rglob("*") if p.is_file()}
    return len(present - set(declared) - {DESCRIPTOR})


def build_plan(recipe: Path) -> dict[str, object]:
    if not recipe.is_dir():
        raise BuildRefused([Finding("E-RECIPE", str(recipe), "recipe directory does not exist")])
    raw = read_regular_file(recipe / DESCRIPTOR, MAX_DESCRIPTOR_BYTES, DESCRIPTOR)
    desc = strict_json(raw, DESCRIPTOR)
    findings: list[Finding] = []
    check_descriptor(desc, findings)
    if findings:
        raise BuildRefused(findings)
    assert isinstance(desc, dict)
    files = plan_files(recipe, desc, findings)
    if findings:
        raise BuildRefused(findings)
    return {
        "plan_version": PLAN_VERSION,
        "descriptor_sha256": hashlib.sha256(raw).hexdigest(),
        "package": {
            "id": desc["id"],
            "version": desc["version"],
            "name": desc["name"],
            "license": desc["license"],
            "license_files": sorted(desc["license_files"]),
        },
        "engine": {
            "min_version": desc["engine"]["min_version"],
            "features_required": sorted(desc["engine"]["features_required"]),
        },
        "source": {"kind": desc["source"].get("kind"), "path": desc["source"]["path"]},
        "settings": {key: desc["settings"][key] for key in sorted(desc["settings"])},
        "files": sorted(files, key=lambda entry: entry["path"]),
        "undeclared_files_excluded": count_undeclared(recipe, declared_paths(desc)),
    }


def load_lock(path: Path) -> dict[str, object]:
    lock = strict_json(read_regular_file(path, 1024 * 1024, path.name), path.name)
    if not isinstance(lock, dict):
        raise BuildRefused([Finding("E-GATE", path.name, "lock must be a JSON object")])
    return lock


def gate_findings(lock: dict[str, object]) -> list[Finding]:
    findings: list[Finding] = []
    engine = lock.get("engine")
    commit = engine.get("commit") if isinstance(engine, dict) else None
    if not isinstance(commit, str) or not COMMIT.match(commit):
        findings.append(Finding("E-GATE", "engine.commit", "the lock must pin a 40-hex engine commit"))
    interfaces = lock.get("interfaces")
    statuses: dict[str, object] = {}
    if isinstance(interfaces, list):
        for entry in interfaces:
            if isinstance(entry, dict) and isinstance(entry.get("command"), str):
                statuses[entry["command"]] = entry.get("status")
    for command in REQUIRED_INTERFACES:
        status = statuses.get(command)
        if status != "conformant":
            findings.append(Finding(
                "E-BUILD-GATE", command,
                f"status is {status!r}; library builds may use it only after LIB-003 conformance marks it 'conformant'",
            ))
    return findings


def format_json(value: object) -> str:
    return json.dumps(value, indent=2, sort_keys=True, ensure_ascii=True) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    commands = parser.add_subparsers(dest="command", required=True)
    plan = commands.add_parser("plan", help="validate a recipe and print its source plan")
    plan.add_argument("recipe", type=Path)
    plan.add_argument("--lock", type=Path, default=LOCK_PATH)
    plan.add_argument("--out", type=Path)
    gate = commands.add_parser("gate", help="exit 0 only when the pinned packer is conformant")
    gate.add_argument("--lock", type=Path, default=LOCK_PATH)
    args = parser.parse_args(argv)
    try:
        if args.command == "gate":
            findings = gate_findings(load_lock(args.lock))
            for finding in findings:
                print(finding, file=sys.stderr)
            return 1 if findings else 0
        plan_doc = build_plan(args.recipe)
        plan_doc["packer_gate"] = "open" if not gate_findings(load_lock(args.lock)) else "closed"
        text = format_json(plan_doc)
        if args.out:
            args.out.write_text(text, encoding="utf-8", newline="\n")
        else:
            sys.stdout.write(text)
        return 0
    except BuildRefused as exc:
        for finding in exc.findings:
            print(finding, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
