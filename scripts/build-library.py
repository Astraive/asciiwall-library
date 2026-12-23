#!/usr/bin/env python3
"""Reproducible library package builds through the pinned engine (LIB-003).

Four commands, all fail-closed:

``plan RECIPE_DIR [--lock PATH] [--out FILE]``
    Strictly parses the build-input descriptor ``manifest-source.json`` (never a published
    manifest), refuses build commands and hook keys anywhere in it, incomplete or unknown
    licences, absolute creator paths, traversal, symlinks, undeclared-but-referenced files and
    budget overruns, then prints a deterministic source plan of the declared files with the
    SHA-256 and size of the bytes actually on disk.

``gate [--lock PATH]``
    Exits 0 only when the reviewed engine lock marks ``package pack`` and ``package validate`` as
    ``conformant``. The lock is the only authority; nothing on the command line overrides it.

``kinds [--lock PATH]``
    Prints which source kinds and media types can be built and, for each blocked one, why. ``scene``
    and ``image`` (``image/png``, ``image/jpeg``, also as scene ``image-source`` media) are buildable;
    ``ascii-clip`` (``application/vnd.asciiwall.ascii-clip``, written by ``bake --format ascii-clip``) is
    buildable once the reviewed lock marks ``bake`` ``conformant``; the clip is structurally decoded by the
    isolated inspector (``inspect-media.py``) before the engine runs. ``video`` and ``rendered-video`` are
    refused (``E-SOURCE-BLOCKED``) because library builds have no FFmpeg video worker and the pinned
    engine has no WebM encoder, so original engine-generated media of those kinds cannot be produced or
    inspected.

``build RECIPE_DIR... --engine-bin EXE --out DIR [--cache DIR] [--fixture] [--lock PATH]``
    For each recipe: the curation gate (``check-recipe.py`` for ``wallpapers/``; fixtures only with
    ``--fixture``, receipts marked non-publishable), resolution of locked inputs
    (``resolve-assets.py``), the source plan, a staging directory holding exactly the planned files
    plus the translated ``manifest.source.json``, an independent inspection of every media file in an
    isolated decoder worker (``inspect-media.py --batch`` under ``bounded-run.py``: magic, extension,
    PNG/JPEG structure and the engine's pixel budgets; a hang, memory blow-up or output flood kills
    the worker and refuses the recipe), scene media references, two ``asciiwall package pack`` runs whose archives
    must be byte-identical, ``asciiwall package validate``, and an independent inspection of the
    archive (inventory, digests, closed manifest, preserved credits, no creator path, private
    setting or self-digest). The engine executable is verified against the lock's digest before it
    is started, every engine run is bounded (``bounded-run.py``: timeout, output and memory caps,
    whole process tree), and contributions can supply no command. The release set is all or
    nothing: ``DIR/packages``, ``previews``, ``attribution`` and ``receipts`` receive the outputs only
    when every recipe passed. Each ``receipts/<slug>-<version>.json`` ArtifactReceipt is derived
    from the actual output and holds no timestamp or local path, so equivalent builds produce
    byte-identical receipts.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sys
import tempfile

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

# Source kinds the library can build today, with the media types each source may carry. Every
# media file is inspected independently before the engine runs (scripts/inspect-media.py).
SOURCE_KINDS = {
    "scene": ("application/json",),
    "image": ("image/png", "image/jpeg"),
    "ascii-clip": ("application/vnd.asciiwall.ascii-clip",),
}
# Source kinds that need an extra interface to be ``conformant`` in the reviewed lock before they build:
# the engine writes them with ``bake`` (LQA-002), so the lock must say that writer was exercised.
KIND_INTERFACES = {"ascii-clip": "bake"}
# Source kinds that are refused, with the reason. The library publishes only original,
# engine-generated media, and it never packs media it cannot inspect.
BLOCKED_SOURCE_KINDS = {
    "video": "video sources (video/webm) need the restricted FFmpeg video worker to decode, inspect and "
             "preview them; library builds have no FFmpeg and the pinned engine refuses to validate WebM "
             "without that worker",
    "rendered-video": "rendered-video sources are WebM written by 'bake --format video'; the pinned engine has no "
                      "video encoder (VID-012/VID-013), 'bake' is not conformant in the lock and FFmpeg is not "
                      "available to library builds",
}
CLIP_TYPE = "application/vnd.asciiwall.ascii-clip"
# Scene nodes that reference media, with the media types they may reference.
SCENE_MEDIA_NODES = {"image-source": ("image/png", "image/jpeg")}
BLOCKED_SCENE_NODES = {"video-source": BLOCKED_SOURCE_KINDS["video"]}
MAX_SCENE_BYTES = 1024 * 1024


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
    check_media_policy(desc, findings)


def check_media_policy(desc: dict, findings: list[Finding]) -> None:
    """Source kind and declared media types, before any byte is read: blocked kinds and uninspectable
    media are refused, the source's media type must suit its kind and every extension must match."""
    media = _load_script("inspect-media.py")
    where = "manifest-source"
    types = {asset["path"]: asset.get("media_type") for asset in desc["assets"]
             if isinstance(asset, dict) and isinstance(asset.get("path"), str)}
    for index, asset in enumerate(desc["assets"]):
        if not isinstance(asset, dict) or not isinstance(asset.get("media_type"), str) or not isinstance(asset.get("path"), str):
            continue
        at = f"{where}.assets[{index}]"
        media_type = asset["media_type"]
        if media_type in media.UNINSPECTABLE:
            findings.append(Finding("E-MEDIA-BLOCKED", at, media.UNINSPECTABLE[media_type]))
        elif media_type not in media.MEDIA_EXTENSIONS:
            findings.append(Finding("E-MEDIA-TYPE", at, f"media type {media_type!r} is not permitted by package policy"))
        elif asset["path"].rsplit(".", 1)[-1] not in media.MEDIA_EXTENSIONS[media_type]:
            findings.append(Finding("E-MEDIA-TYPE", at, f"extension does not match {media_type}"))
    source = desc.get("source")
    kind = source.get("kind") if isinstance(source, dict) else None
    if kind in BLOCKED_SOURCE_KINDS:
        findings.append(Finding("E-SOURCE-BLOCKED", f"{where}.source", f"{kind}: {BLOCKED_SOURCE_KINDS[kind]}"))
    elif kind not in SOURCE_KINDS:
        findings.append(Finding("E-SCHEMA", f"{where}.source.kind", f"unknown source kind {kind!r}"))
    elif isinstance(source.get("path"), str) and source["path"] in types:
        if types[source["path"]] not in SOURCE_KINDS[kind]:
            findings.append(Finding("E-MEDIA-TYPE", f"{where}.source",
                                    f"a {kind} source must be {' or '.join(SOURCE_KINDS[kind])}, not {types[source['path']]!r}"))
    for role in ("preview", "fallback"):
        entry = desc.get(role)
        if isinstance(entry, dict) and types.get(entry.get("path")) not in (None, "image/png", "image/jpeg"):
            findings.append(Finding("E-MEDIA-TYPE", f"{where}.{role}", "previews and fallbacks must be still images"))


def declared_paths(desc: dict) -> list[str]:
    paths = {asset["path"] for asset in desc["assets"]}
    paths.update(desc["license_files"])
    return sorted(paths)


def plan_files(recipe: Path, desc: dict, findings: list[Finding],
               resolved: dict[str, Path] | None = None) -> list[dict[str, object]]:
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
        if not full.exists() and resolved and rel in resolved:
            full = resolved[rel]
        elif not full.exists():
            findings.append(Finding("E-MISSING-FILE", where, "declared file is absent from the recipe directory"))
            continue
        else:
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


def build_plan(recipe: Path, resolved: dict[str, Path] | None = None) -> dict[str, object]:
    if not recipe.is_dir():
        raise BuildRefused([Finding("E-RECIPE", str(recipe), "recipe directory does not exist")])
    raw = read_regular_file(recipe / DESCRIPTOR, MAX_DESCRIPTOR_BYTES, DESCRIPTOR)
    desc = strict_json(raw, DESCRIPTOR)
    findings: list[Finding] = []
    check_descriptor(desc, findings)
    if findings:
        raise BuildRefused(findings)
    assert isinstance(desc, dict)
    files = plan_files(recipe, desc, findings, resolved)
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


# ---------------------------------------------------------------------------------------------
# build: pinned-engine packing, independent verification and ArtifactReceipts
# ---------------------------------------------------------------------------------------------

RECEIPT_VERSION = 1
LIBRARY_REPOSITORY = "Astraive/asciiwall-library"
WALLPAPERS = ROOT / "wallpapers"
ENGINE_TIMEOUT_SECONDS = 600
ENGINE_OUTPUT_LIMIT = 1024 * 1024
ENGINE_MEMORY_LIMIT = 2 * 1024 * 1024 * 1024
# The media decoder never runs in the build controller: it is an isolated, bounded worker.
MEDIA_TIMEOUT_SECONDS = 300
MEDIA_OUTPUT_LIMIT = 4 * 1024 * 1024
MEDIA_MEMORY_LIMIT = 1024 * 1024 * 1024
MAX_ARCHIVE_BYTES = MAX_PACKAGE_BYTES + 16 * 1024 * 1024
MAX_MANIFEST_BYTES = 1024 * 1024
PREVIEW_ROLES = (("preview", "preview.png"), ("preview-portrait", "preview-portrait.png"), ("fallback", "fallback.png"))
PRIVATE_SETTING = re.compile(r"^(?:network|privacy|telemetry|autostart|startup|output|permission|update|account|"
                             r"proxy|cache|log|data-root|path)[.]", re.I)


def _load_script(filename: str):
    import importlib.util

    name = filename.replace("-", "_").removesuffix(".py")
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / filename)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def sha256_file(path: Path) -> tuple[str, int]:
    digest = hashlib.sha256()
    size = 0
    with path.open("rb") as handle:
        while chunk := handle.read(1 << 20):
            digest.update(chunk)
            size += len(chunk)
    return digest.hexdigest(), size


class Engine:
    """The pinned packer, verified by digest before its first start; every run is bounded.

    ``identity_kind`` is ``reviewed-digest`` when the executable equals the lock's reviewed digest, the
    only identity whose receipts can enter a catalog. :meth:`source_built` accepts ``source-build``: an
    executable compiled in the same isolated CI job from a clean checkout at the pinned commit whose
    bytes differ from the reviewed build only through the host linker. Its receipts record the actual
    digest and identity, and ``build-catalog.py`` refuses them (``E-PIN``)."""

    identity_kind = "reviewed-digest"

    def __init__(self, binary: Path, lock: dict, target: str) -> None:
        verify_engine = _load_script("verify-engine.py")
        try:
            self.identity = verify_engine.verify_executable(lock, binary, target)
        except verify_engine.PinError as exc:
            raise BuildRefused([Finding("E-ENGINE", binary.name, str(exc))]) from exc
        self.binary, self.lock, self.target = binary, lock, target

    @classmethod
    def source_built(cls, binary: Path, lock: dict, target: str, checkout: Path) -> "Engine":
        build_engine = _load_script("build-engine.py")
        try:
            build_engine.check_checkout(lock, checkout)
        except (build_engine.BuildError, build_engine.verify_engine.PinError) as exc:
            raise BuildRefused([Finding("E-ENGINE", checkout.name, str(exc))]) from exc
        if binary.is_symlink() or not binary.is_file():
            raise BuildRefused([Finding("E-ENGINE", binary.name, "engine executable is not a regular file")])
        engine = cls.__new__(cls)
        digest, size = sha256_file(binary)
        engine.identity = {"target": target, "binary": binary.name, "sha256": digest, "size": size}
        engine.binary, engine.lock, engine.target = binary, lock, target
        engine.identity_kind = "source-build"
        return engine

    def command(self, args: tuple[str, ...]) -> list[str]:
        return [str(self.binary), "--json", "--no-color", *args]

    def run(self, *args: str) -> dict:
        bounded = _load_script("bounded-run.py")
        try:
            result = bounded.run(self.command(args), timeout=ENGINE_TIMEOUT_SECONDS,
                                 max_output=ENGINE_OUTPUT_LIMIT, max_memory=ENGINE_MEMORY_LIMIT, env=child_env())
        except bounded.BoundedError as exc:
            raise BuildRefused([Finding("E-ENGINE-RUN", " ".join(args[:2]), str(exc))]) from exc
        try:
            status = json.loads(result.stdout.decode("utf-8"))
        except (UnicodeError, ValueError):
            status = None
        if result.returncode != 0 or not isinstance(status, dict) or status.get("status") != "ok":
            detail = (result.stdout + result.stderr).decode("utf-8", "replace").strip()[-800:]
            raise BuildRefused([Finding("E-ENGINE-RUN", " ".join(args[:2]), f"exited {result.returncode}: {detail}")])
        return status.get("result") or {}

    def pack(self, source: Path, output: Path) -> dict:
        return self.run("package", "pack", str(source), "--output", str(output))

    def validate(self, archive: Path) -> dict:
        return self.run("package", "validate", str(archive))


def child_env() -> dict[str, str]:
    """The only environment a bounded child sees: enough to start, nothing a contribution could steer."""
    return {name: os.environ[name] for name in ("SYSTEMROOT", "WINDIR", "PATH", "TEMP", "TMP") if name in os.environ}


def media_inspector() -> list[str]:
    """The isolated decoder worker: this interpreter in isolated mode (no site, no user paths, no
    ``PYTHON*`` variables) running ``inspect-media.py --batch``."""
    return [sys.executable, "-I", "-S", str(ROOT / "scripts" / "inspect-media.py"), "--batch"]


def inspect_media_isolated(files: list[tuple[str, str, Path]], where: str) -> list[dict]:
    """Decodes ``(name, media_type, path)`` files in one bounded worker (wall-clock, memory and output
    ceilings; the whole process tree is killed on any breach). A breach, crash or malformed reply is a
    refusal of the whole recipe (``E-MEDIA-TIMEOUT``/``-MEMORY``/``-OUTPUT``/``-WORKER``); it is never
    retried in-process. Returns one result per file, in order."""
    if not files:
        return []
    bounded = _load_script("bounded-run.py")
    request = json.dumps({"files": [{"name": name, "media_type": media_type, "path": str(path)}
                                    for name, media_type, path in files]}).encode("utf-8")
    try:
        result = bounded.run(media_inspector(), timeout=MEDIA_TIMEOUT_SECONDS, max_output=MEDIA_OUTPUT_LIMIT,
                             max_memory=MEDIA_MEMORY_LIMIT, env=child_env(), stdin=request)
    except bounded.BoundedError as exc:
        code = {"E-TIMEOUT": "E-MEDIA-TIMEOUT", "E-MEMORY": "E-MEDIA-MEMORY", "E-OUTPUT": "E-MEDIA-OUTPUT"}.get(
            exc.code, "E-MEDIA-WORKER")
        raise BuildRefused([Finding(code, where, f"isolated media inspection was terminated: {exc}")]) from exc
    try:
        reply = json.loads(result.stdout.decode("utf-8")) if result.returncode == 0 else None
    except (UnicodeError, ValueError):
        reply = None
    results = reply.get("results") if isinstance(reply, dict) else None
    if (not isinstance(results, list) or len(results) != len(files)
            or any(not isinstance(item, dict) or item.get("name") != name for item, (name, _, _) in zip(results, files))):
        detail = result.stderr.decode("utf-8", "replace").strip()[-400:]
        raise BuildRefused([Finding("E-MEDIA-WORKER", where, f"media worker exited {result.returncode} without a "
                                    f"complete reply{': ' + detail if detail else ''}")])
    return results


def git_source(recipe: Path) -> dict[str, object]:
    """The library revision a curated recipe was built from; fixtures outside the repository have none."""
    try:
        relative = recipe.resolve().relative_to(ROOT.resolve()).as_posix()
    except ValueError:
        return {"repository": None, "revision": None, "recipe": f"fixture:{recipe.name}", "recipe_clean": None}
    verify_engine = _load_script("verify-engine.py")
    try:
        revision = verify_engine.git(ROOT, "rev-parse", "HEAD", limit=256).decode().strip()
        dirty = verify_engine.git(ROOT, "status", "--porcelain", "--untracked-files=all", "--", relative, limit=1 << 20)
    except verify_engine.PinError:
        return {"repository": LIBRARY_REPOSITORY, "revision": None, "recipe": relative, "recipe_clean": None}
    return {"repository": LIBRARY_REPOSITORY, "revision": revision if COMMIT.match(revision) else None,
            "recipe": relative, "recipe_clean": not dirty.strip()}


def curation_gate(recipe: Path, allow_fixture: bool) -> str:
    """Curated recipes pass the full draft-recipe intake; fixtures pass the rights ledger only and are
    marked so that catalog emission refuses them."""
    try:
        recipe.resolve().relative_to(WALLPAPERS.resolve())
        curated = True
    except ValueError:
        curated = False
    if curated:
        errors = _load_script("check-recipe.py").check_recipe(recipe)
        if errors:
            raise BuildRefused([Finding("E-RECIPE-GATE", recipe.name, error) for error in errors])
        return "check-recipe"
    if not allow_fixture:
        raise BuildRefused([Finding("E-RECIPE-GATE", recipe.name, "only recipes under wallpapers/ can be built for release; "
                                    "pass --fixture to build a test fixture whose receipt is marked non-publishable")])
    findings = _load_script("check-attribution.py").ledger_findings(recipe)
    if findings:
        raise BuildRefused([Finding("E-RIGHTS", item.as_tuple()[1], str(item)) for item in findings])
    return "fixture"


def resolve_inputs(recipe: Path, staging: Path, cache: Path) -> tuple[dict[str, Path], dict]:
    resolver = _load_script("resolve-assets.py")
    try:
        receipt = resolver.resolve(recipe, staging, cache, resolver.load_policy(), resolver.UrllibTransport())
    except resolver.ResolveError as exc:
        raise BuildRefused([Finding(exc.code, exc.asset or recipe.name, str(exc))]) from exc
    resolved = {item["path"]: staging / item["path"] for item in receipt["assets"]}
    return resolved, receipt


def stage_source(recipe: Path, plan: dict, desc: dict, resolved: dict[str, Path], source: Path) -> None:
    """Copies exactly the planned files (re-hashing every copy) and writes the strict package source
    contract ``manifest.source.json``; nothing else enters the packer's view."""
    for entry in plan["files"]:
        rel = entry["path"]
        origin = recipe / rel if (recipe / rel).is_file() else resolved[rel]
        target = source / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(origin, target)
        if sha256_file(target) != (entry["sha256"], entry["size"]):
            raise BuildRefused([Finding("E-STAGING", rel, "file changed between planning and staging")])
    (source / "manifest.source.json").write_bytes(translate_descriptor(desc))


def translate_descriptor(desc: dict) -> bytes:
    """``manifest-source.json`` -> the engine's ``manifest.source.json`` (format 1.0 source contract).

    The v1 descriptor already uses the strict source field set (checked closed-world above); the
    translation drops nothing and adds nothing, and the packer computes every digest and size."""
    contract = {key: desc[key] for key in (
        "format", "format_version", "id", "version", "name", "summary", "authors", "license", "license_files",
        "engine", "source", "assets", "settings", "capabilities", "tags", "preview", "fallback")}
    return (json.dumps(contract, indent=2, ensure_ascii=False) + "\n").encode("utf-8")


def inspect_archive(archive: Path, plan: dict, desc: dict, recipe: Path) -> dict[str, object]:
    """Independent of the engine: the finished archive holds exactly the planned bytes, a closed
    manifest naming them, preserved credits, and no creator path, private setting or self-hash."""
    import zipfile

    findings: list[Finding] = []
    size = archive.stat().st_size
    if size > MAX_ARCHIVE_BYTES:
        raise BuildRefused([Finding("E-ARCHIVE", archive.name, f"{size} bytes exceeds {MAX_ARCHIVE_BYTES}")])
    archive_sha = sha256_file(archive)[0]
    planned = {entry["path"]: entry for entry in plan["files"]}
    try:
        with zipfile.ZipFile(archive) as bundle:
            infos = bundle.infolist()
            if len(infos) > MAX_FILES + 1:
                raise BuildRefused([Finding("E-ARCHIVE", archive.name, "too many entries")])
            names = [info.filename for info in infos]
            if len(set(names)) != len(names):
                findings.append(Finding("E-ARCHIVE", archive.name, "duplicate entry names"))
            for info in infos:
                name = info.filename
                if (name.startswith("/") or "\\" in name or ".." in name.split("/") or ":" in name
                        or not SAFE_REL.match(name)):
                    findings.append(Finding("E-ARCHIVE", name, "entry name is not a portable relative path"))
                # The engine admits Store and Deflate only (ascii_package::archive); anything else, or a stored
                # entry whose sizes disagree, is refused. Deflated bytes are verified by decompressing below,
                # bounded by the declared (planned) size.
                if info.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
                    findings.append(Finding("E-ARCHIVE", name, "entries must be stored or deflated"))
                elif info.compress_type == zipfile.ZIP_STORED and info.compress_size != info.file_size:
                    findings.append(Finding("E-ARCHIVE", name, "a stored entry's sizes disagree"))
                elif name in planned and info.file_size != planned[name]["size"]:
                    findings.append(Finding("E-INVENTORY", name, "declared size differs from the planned input"))
            if "manifest.json" not in names:
                raise BuildRefused([Finding("E-ARCHIVE", archive.name, "manifest.json is missing")])
            manifest_info = bundle.getinfo("manifest.json")
            if manifest_info.file_size > MAX_MANIFEST_BYTES:
                raise BuildRefused([Finding("E-ARCHIVE", "manifest.json", "manifest exceeds 1 MiB")])
            manifest_raw = bundle.read("manifest.json")
            manifest = strict_json(manifest_raw, "manifest.json")
            if set(names) - {"manifest.json"} != set(planned):
                extra = sorted(set(names) - {"manifest.json"} - set(planned))
                missing = sorted(set(planned) - set(names))
                findings.append(Finding("E-INVENTORY", archive.name, f"undeclared {extra}, missing {missing}"))
            for name in sorted(set(names) & set(planned)):
                if bundle.getinfo(name).file_size != planned[name]["size"]:
                    continue  # already reported above; never inflate an entry whose declared size is wrong
                data = bundle.read(name)
                if hashlib.sha256(data).hexdigest() != planned[name]["sha256"] or len(data) != planned[name]["size"]:
                    findings.append(Finding("E-INVENTORY", name, "archive bytes differ from the planned input"))
    except zipfile.BadZipFile as exc:
        raise BuildRefused([Finding("E-ARCHIVE", archive.name, f"not a readable zip ({exc})")]) from exc
    if not isinstance(manifest, dict):
        raise BuildRefused([Finding("E-ARCHIVE", "manifest.json", "manifest must be an object")])
    if (manifest.get("id"), manifest.get("version"), (manifest.get("source") or {}).get("kind")) != (
            desc["id"], desc["version"], desc["source"]["kind"]):
        findings.append(Finding("E-MANIFEST", "manifest.json", "id, version or source kind differ from the recipe"))
    manifest_assets = {item.get("path"): item for item in manifest.get("assets", []) if isinstance(item, dict)}
    for path, entry in planned.items():
        if path in manifest_assets and (manifest_assets[path].get("sha256"), manifest_assets[path].get("size")) != (
                entry["sha256"], entry["size"]):
            findings.append(Finding("E-MANIFEST", path, "manifest digest or size differs from the packed bytes"))
    declared = set(manifest_assets) | set(manifest.get("license_files", []))
    if declared != set(planned):
        findings.append(Finding("E-MANIFEST", "manifest.json", "manifest inventory differs from the planned files"))
    text = manifest_raw.decode("utf-8")
    if archive_sha in text:
        findings.append(Finding("E-MANIFEST", "manifest.json", "the manifest must not embed the archive's own digest"))
    tree: list[Finding] = []
    check_tree(manifest, "manifest", tree)
    findings += [Finding("E-MANIFEST", item[1], item[2]) for item in tree]
    local_path = _load_script("check-attribution.py").LOCAL_PATH

    def scan(value: object, where: str) -> None:
        if isinstance(value, dict):
            for key, child in value.items():
                scan(child, f"{where}.{key}")
        elif isinstance(value, list):
            for index, child in enumerate(value):
                scan(child, f"{where}[{index}]")
        elif isinstance(value, str) and local_path.search(value):
            findings.append(Finding("E-MANIFEST", where, "a creator-local path survived into the published manifest"))

    scan(manifest, "manifest")
    private = sorted(key for key in (manifest.get("settings") or {}) if PRIVATE_SETTING.match(str(key)))
    if private:
        findings.append(Finding("E-MANIFEST", "manifest.settings", f"private or host settings {private} cannot ship"))
    credits = 0
    ledger_path = recipe / "rights.json"
    if ledger_path.is_file():
        attribution = _load_script("check-attribution.py")
        ledger = strict_json(ledger_path.read_bytes(), "rights.json")
        records = {r["path"]: r for r in ledger.get("assets", [])}
        for record in records.values():
            asset = manifest_assets.get(record.get("path"))
            if asset is None:
                continue
            if attribution.requires_credit(record, records):
                credits += 1
                if record["attribution_text"] not in str(asset.get("attribution", "")):
                    findings.append(Finding("E-ATTRIBUTION", record["path"], "required credit did not survive packing"))
    if findings:
        raise BuildRefused(findings)
    return {"entries": len(names), "inventory_match": True, "credits_checked": credits, "creator_paths": 0,
            "private_settings": 0, "self_digest": False}


def inspect_inputs(recipe: Path, plan: dict, desc: dict, resolved: dict[str, Path]) -> dict[str, object]:
    """Independent, bounded inspection of every planned file before the engine is started: magic and
    extension agree with the declared media type, every PNG and JPEG is structurally decoded under the
    engine's pixel and canvas budgets, and scene media nodes reference declared still images. The
    decoding happens in an isolated bounded worker, which must report the planned digest of every
    file it inspected."""
    types = {asset["path"]: asset["media_type"] for asset in desc["assets"]}
    findings: list[Finding] = []
    images: list[dict[str, object]] = []
    clips: list[dict[str, object]] = []
    contents: dict[str, bytes] = {}
    requested: list[tuple[str, str, Path]] = []
    for entry in plan["files"]:
        rel = entry["path"]
        origin = recipe / rel if (recipe / rel).is_file() else resolved[rel]
        data = read_regular_file(origin, MAX_FILE_BYTES, f"file {rel}")
        if hashlib.sha256(data).hexdigest() != entry["sha256"]:
            findings.append(Finding("E-STAGING", rel, "file changed between planning and inspection"))
            continue
        requested.append((rel, types.get(rel, "text/plain"), origin))
        if rel == desc["source"]["path"]:
            contents[rel] = data
    if findings:
        raise BuildRefused(findings)
    planned = {entry["path"]: (entry["sha256"], entry["size"]) for entry in plan["files"]}
    for result in inspect_media_isolated(requested, desc["id"]):
        rel = result["name"]
        error = result.get("error")
        if isinstance(error, dict):
            findings.append(Finding(str(error.get("code")), rel, str(error.get("message"))))
        elif (result.get("sha256"), result.get("size")) != planned[rel]:
            findings.append(Finding("E-STAGING", rel, "the media worker inspected bytes other than the planned file"))
        elif result.get("report") is not None:
            (clips if types[rel] == CLIP_TYPE else images).append({"path": rel, "media_type": types[rel], **result["report"]})
    if findings:
        raise BuildRefused(findings)
    kind = desc["source"]["kind"]
    scene_media: list[dict[str, str]] = []
    if kind == "scene":
        scene_media = check_scene_media(contents[desc["source"]["path"]], types)
    report = {"source_kind": kind, "source_media_type": types[desc["source"]["path"]],
              "images": sorted(images, key=lambda item: item["path"]), "scene_media": scene_media}
    if clips:
        report["clips"] = sorted(clips, key=lambda item: item["path"])
    return report


def check_scene_media(raw: bytes, types: dict[str, str]) -> list[dict[str, str]]:
    """Every media node in the scene graph names a declared asset of a buildable media type."""
    if len(raw) > MAX_SCENE_BYTES:
        raise BuildRefused([Finding("E-BUDGET", "scene", f"scene exceeds {MAX_SCENE_BYTES} bytes")])
    scene = strict_json(raw, "scene")
    nodes = scene.get("nodes") if isinstance(scene, dict) else None
    if not isinstance(nodes, list):
        raise BuildRefused([Finding("E-SCENE-MEDIA", "scene", "scene must hold a nodes list")])
    findings: list[Finding] = []
    references: list[dict[str, str]] = []
    for index, node in enumerate(nodes):
        if not isinstance(node, dict):
            continue
        kind, at = node.get("kind"), f"scene.nodes[{index}]"
        if kind in BLOCKED_SCENE_NODES:
            findings.append(Finding("E-SOURCE-BLOCKED", at, f"{kind}: {BLOCKED_SCENE_NODES[kind]}"))
        elif kind in SCENE_MEDIA_NODES:
            path = (node.get("params") or {}).get("path") if isinstance(node.get("params"), dict) else None
            if not isinstance(path, str) or path not in types:
                findings.append(Finding("E-SCENE-MEDIA", at, f"{kind} must reference a declared asset"))
            elif types[path] not in SCENE_MEDIA_NODES[kind]:
                findings.append(Finding("E-SCENE-MEDIA", at, f"{kind} cannot reference {types[path]}"))
            else:
                references.append({"node": str(node.get("id")), "kind": kind, "path": path, "media_type": types[path]})
    if findings:
        raise BuildRefused(findings)
    return sorted(references, key=lambda item: (item["node"], item["path"]))


def inspect_preview(path: Path, role: str, recipe: Path) -> tuple[int, int]:
    """A static preview is a still PNG that decodes under the budgets and, for curated recipes, has
    exactly the dimensions the engine render receipt recorded. A failed preview fails the set."""
    try:
        [result] = inspect_media_isolated([(path.name, "image/png", path)], role)
    except BuildRefused as exc:
        raise BuildRefused([Finding("E-PREVIEW", role, f"static preview failed inspection: {exc}")]) from exc
    error, report = result.get("error"), result.get("report")
    if isinstance(error, dict) or not isinstance(report, dict):
        detail = f"[{error.get('code')}] {error.get('message')}" if isinstance(error, dict) else "no image report"
        raise BuildRefused([Finding("E-PREVIEW", role, f"static preview failed inspection: {detail}")])
    receipt_path = recipe / "engine-receipt.json"
    if receipt_path.is_file():
        receipt = strict_json(read_regular_file(receipt_path, MAX_DESCRIPTOR_BYTES, receipt_path.name), receipt_path.name)
        recorded = [item for item in (receipt.get("previews") or []) if isinstance(item, dict) and item.get("path") == path.name]
        if recorded and (recorded[0].get("width"), recorded[0].get("height")) != (report["width"], report["height"]):
            raise BuildRefused([Finding("E-PREVIEW", role, f"{report['width']}x{report['height']} differs from the engine "
                                        f"render receipt's {recorded[0].get('width')}x{recorded[0].get('height')}")])
    return report["width"], report["height"]


def schema_pins(lock: dict, desc: dict) -> list[dict[str, str]]:
    return [{"id": entry["id"], "sha256": entry["sha256"]} for entry in lock["schemas"]]


def kind_gate_findings(lock: dict[str, object], kind: object) -> list[Finding]:
    """A buildable source kind that depends on another interface (``ascii-clip`` on ``bake``) is refused
    unless the reviewed lock marks that interface ``conformant``."""
    command = KIND_INTERFACES.get(kind) if isinstance(kind, str) else None
    if command is None:
        return []
    statuses = {entry.get("command"): entry.get("status") for entry in lock.get("interfaces", [])
                if isinstance(entry, dict)}
    if statuses.get(command) == "conformant":
        return []
    return [Finding("E-SOURCE-BLOCKED", "manifest-source.source",
                    f"{kind}: needs {command!r} to be conformant in the reviewed lock (status "
                    f"{statuses.get(command)!r}, LQA-002)")]


def build_one(recipe: Path, engine: Engine, work: Path, cache: Path, allow_fixture: bool) -> dict:
    curation = curation_gate(recipe, allow_fixture)
    desc = strict_json(read_regular_file(recipe / DESCRIPTOR, MAX_DESCRIPTOR_BYTES, DESCRIPTOR), DESCRIPTOR)
    if isinstance(desc, dict) and isinstance(desc.get("source"), dict):
        refused = kind_gate_findings(engine.lock, desc["source"].get("kind"))
        if refused:
            raise BuildRefused(refused)
    slug = desc["id"].rsplit(".", 1)[-1] if isinstance(desc, dict) and isinstance(desc.get("id"), str) else recipe.name
    # Versions of one package may share a release (pin-upgrade rehearsals, LIB-005): scratch per version.
    scratch = work / ".scratch" / f"{slug}-{desc['version'] if isinstance(desc, dict) else 'unknown'}"
    resolved, resolution = resolve_inputs(recipe, scratch / "resolved", cache)
    plan = build_plan(recipe, resolved)
    media = inspect_inputs(recipe, plan, desc, resolved)
    source = scratch / "source"
    stage_source(recipe, plan, desc, resolved, source)
    stem = f"{slug}-{desc['version']}"
    first, second = scratch / "first.asciiwall", scratch / "second.asciiwall"
    packed = engine.pack(source, first)
    engine.pack(source, second)
    first_digest, second_digest = sha256_file(first), sha256_file(second)
    if first_digest != second_digest:
        raise BuildRefused([Finding("E-NONDETERMINISTIC", stem, f"two packs differ: {first_digest[0]} vs {second_digest[0]}")])
    if packed.get("id") != desc["id"] or packed.get("version") != desc["version"]:
        raise BuildRefused([Finding("E-ENGINE-RUN", stem, "packer reported a different package identity")])
    validation = engine.validate(first)
    if validation.get("valid") is not True or validation.get("network") is not False:
        raise BuildRefused([Finding("E-VALIDATE", stem, f"engine validation did not pass: {validation}")])
    independent = inspect_archive(first, plan, desc, recipe)

    package_rel = f"packages/{stem}.asciiwall"
    (work / "packages").mkdir(parents=True, exist_ok=True)
    os.replace(first, work / package_rel)
    previews = []
    for role, name in PREVIEW_ROLES:
        path = recipe / name
        if not path.is_file():
            continue
        rel = f"previews/{stem}-{role}.png"
        (work / "previews").mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, work / rel)
        width, height = inspect_preview(work / rel, role, recipe)
        digest, size = sha256_file(work / rel)
        previews.append({"role": role, "path": rel, "sha256": digest, "size": size, "width": width, "height": height})
    if not any(item["role"] == "preview" for item in previews):
        raise BuildRefused([Finding("E-PREVIEW", stem, "a static preview.png is required")])
    attribution_rel = f"attribution/{stem}.txt"
    (work / "attribution").mkdir(parents=True, exist_ok=True)
    (work / attribution_rel).write_bytes(_load_script("check-attribution.py").export_sidecar(recipe))
    inputs = hashlib.sha256("".join(f"{e['path']}\0{e['sha256']}\0{e['size']}\n" for e in plan["files"]).encode()).hexdigest()

    def optional_digest(name: str) -> str | None:
        return sha256_file(recipe / name)[0] if (recipe / name).is_file() else None

    artifact_sha, artifact_size = first_digest
    lock = engine.lock
    receipt = {
        "receipt_version": RECEIPT_VERSION,
        "package": {"id": desc["id"], "version": desc["version"], "name": desc["name"],
                    "source_kind": desc["source"]["kind"], "license": desc["license"]},
        "artifact": {"path": package_rel, "sha256": artifact_sha, "size": artifact_size},
        "previews": previews,
        "attribution": dict(zip(("path", "sha256", "size"), (attribution_rel, *sha256_file(work / attribution_rel)))),
        "engine": {"repository": lock["engine"]["repository"], "commit": lock["engine"]["commit"],
                   "version": lock["engine"]["version"], "toolchain": lock["engine"]["toolchain"],
                   "target": engine.target, "executable_sha256": engine.identity["sha256"],
                   "executable_size": engine.identity["size"], "identity": engine.identity_kind,
                   "lock_sha256": lock["_sha256"]},
        "schemas": schema_pins(lock, desc),
        "source": dict(git_source(recipe), descriptor_sha256=plan["descriptor_sha256"], inputs_sha256=inputs),
        "provenance": {"rights_ledger_sha256": optional_digest("rights.json"),
                       "assets_lock_sha256": optional_digest("assets.lock.json"),
                       "engine_receipt_sha256": optional_digest("engine-receipt.json"),
                       "resolved_inputs": [{"path": a["path"], "sha256": a["sha256"], "size": a["size"]}
                                           for a in resolution["assets"]]},
        "validation": {"curation": curation, "builds": 2, "deterministic": True,
                       "engine_validate": {key: validation.get(key) for key in ("valid", "network", "entries", "assets")},
                       "independent": independent, "media": media},
    }
    receipt_rel = f"receipts/{stem}.json"
    (work / "receipts").mkdir(parents=True, exist_ok=True)
    (work / receipt_rel).write_text(format_json(receipt), encoding="utf-8", newline="\n")
    return receipt


def build_release(recipes: list[Path], out: Path, engine: Engine, *, cache: Path | None = None,
                  allow_fixture: bool = False) -> list[dict]:
    """All or nothing: every selected recipe is built and verified in a private work directory, and
    the set is published into ``out`` only when every one passed. Any failure leaves ``out`` as it was."""
    out = out.resolve()
    for forbidden in (WALLPAPERS.resolve(), *(recipe.resolve() for recipe in recipes)):
        if out == forbidden or forbidden in out.parents:
            raise BuildRefused([Finding("E-STAGING", str(out.name), "build output must be outside wallpapers/ and recipes")])
    out.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix=".build-", dir=out))
    try:
        receipts = [build_one(recipe, engine, work, cache or (out / ".cache"), allow_fixture) for recipe in recipes]
        stems = [f"{r['package']['id'].rsplit('.', 1)[-1]}-{r['package']['version']}" for r in receipts]
        if len(set(stems)) != len(stems):
            raise BuildRefused([Finding("E-DUPLICATE", "release", "two recipes build the same package version")])
        shutil.rmtree(work / ".scratch", ignore_errors=True)
        for directory in ("packages", "previews", "attribution", "receipts"):
            for item in sorted((work / directory).glob("*")) if (work / directory).is_dir() else []:
                (out / directory).mkdir(exist_ok=True)
                os.replace(item, out / directory / item.name)
        return receipts
    finally:
        shutil.rmtree(work, ignore_errors=True)


def open_engine(binary: Path, lock_path: Path, source_checkout: Path | None = None) -> Engine:
    """The reviewed engine; with ``source_checkout``, an engine built from that clean pinned checkout in
    this job (``source-build`` identity, never publishable)."""
    verify_engine = _load_script("verify-engine.py")
    try:
        lock = verify_engine.load_lock(lock_path)
    except verify_engine.PinError as exc:
        raise BuildRefused([Finding("E-GATE", lock_path.name, str(exc))]) from exc
    findings = gate_findings(lock)
    if findings:
        raise BuildRefused(findings)
    if source_checkout is not None:
        return Engine.source_built(binary, lock, verify_engine.host_target(), source_checkout)
    return Engine(binary, lock, verify_engine.host_target())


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


def source_kind_matrix(lock: dict[str, object]) -> dict[str, object]:
    """The truthful build capability of every manifest source kind under the reviewed lock."""
    media = _load_script("inspect-media.py")
    statuses = {entry.get("command"): entry.get("status") for entry in lock.get("interfaces", []) if isinstance(entry, dict)}
    packer = "open" if not gate_findings(lock) else "closed"
    kinds: dict[str, object] = {}
    for kind, types in SOURCE_KINDS.items():
        needs = KIND_INTERFACES.get(kind)
        if packer != "open":
            kinds[kind] = {"status": "blocked", "media_types": list(types),
                           "reason": "the pinned packer is not conformant in the lock"}
        elif needs and statuses.get(needs) != "conformant":
            kinds[kind] = {"status": "blocked", "media_types": list(types),
                           "reason": f"{needs!r} is {statuses.get(needs)!r}, not conformant, in the lock"}
        else:
            kinds[kind] = {"status": "buildable", "media_types": list(types)}
    for kind, reason in BLOCKED_SOURCE_KINDS.items():
        kinds[kind] = {"status": "blocked", "reason": reason}
    return {"packer_gate": packer, "interfaces": dict(sorted(statuses.items())), "source_kinds": kinds,
            "scene_media_nodes": {**{k: {"status": "buildable", "media_types": list(v)} for k, v in SCENE_MEDIA_NODES.items()},
                                  **{k: {"status": "blocked", "reason": v} for k, v in BLOCKED_SCENE_NODES.items()}},
            "uninspectable_media": dict(sorted(media.UNINSPECTABLE.items()))}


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
    kinds = commands.add_parser("kinds", help="print which source kinds and media types can be built, and why not")
    kinds.add_argument("--lock", type=Path, default=LOCK_PATH)
    build = commands.add_parser("build", help="pack, verify and receipt recipes through the pinned engine")
    build.add_argument("recipes", type=Path, nargs="+")
    build.add_argument("--engine-bin", type=Path, required=True, help="the reviewed engine executable")
    build.add_argument("--out", type=Path, required=True, help="release output directory (outside wallpapers/)")
    build.add_argument("--cache", type=Path, help="content-addressed input cache (default: OUT/.cache)")
    build.add_argument("--fixture", action="store_true", help="allow non-curated test fixtures (never publishable)")
    build.add_argument("--lock", type=Path, default=LOCK_PATH)
    args = parser.parse_args(argv)
    try:
        if args.command == "build":
            engine = open_engine(args.engine_bin, args.lock)
            receipts = build_release(args.recipes, args.out, engine, cache=args.cache, allow_fixture=args.fixture)
            for receipt in receipts:
                print(f"PASS: {receipt['artifact']['path']} sha256={receipt['artifact']['sha256']} "
                      f"size={receipt['artifact']['size']} (two identical packs, engine-valid, independently verified)")
            return 0
        if args.command == "kinds":
            sys.stdout.write(format_json(source_kind_matrix(load_lock(args.lock))))
            return 0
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
