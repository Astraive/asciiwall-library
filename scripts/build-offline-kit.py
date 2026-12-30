#!/usr/bin/env python3
"""v1 offline distribution kit: ordinary validated packages plus checksums and attribution (LREL-002).

A v1 offline kit is a plain directory (or a copy of one on removable media) that needs no server:

    KIT/README.txt
    KIT/SHA256SUMS                         <sha256>  <path> for every other file, sorted
    KIT/packages/<slug>-<version>.asciiwall
    KIT/previews/<slug>-<version>-preview.png
    KIT/attribution/<slug>-<version>.txt

There is no catalog, URL or bundle format inside it: each package is the same immutable archive a
release publishes, installed one by one with the ordinary engine validator. (A later multi-package
bundle is a separate specification.)

``build --release DIR --out KIT``
    Takes the curated ArtifactReceipts of a ``build-library.py build`` release, re-hashes every
    package, preview and attribution file against its receipt (a changed byte fails the kit) and
    copies them with a ``SHA256SUMS`` manifest. Fixtures and unvalidated receipts are refused.

``verify KIT``
    Checks every digest and requires ``SHA256SUMS`` to name exactly the kit's files, with portable
    paths and the extension allowed in each directory. The kit must include one ``README.txt`` and
    at least one ``packages/*.asciiwall``. Runs before anything is imported.

``import KIT --engine-bin EXE --data-root DIR``
    ``verify`` first, then ``asciiwall --offline package import`` for each package through the
    reviewed (digest-checked) engine, bounded in time, output and memory. The engine validates the
    full archive again before installing; nothing is applied as a wallpaper.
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

ROOT = Path(__file__).resolve().parents[1]
SUMS = "SHA256SUMS"
README = "README.txt"
_KIT_STEM = r"[a-z0-9][a-z0-9.-]*"
SUM_LINE = re.compile(
    rf"([0-9a-f]{{64}})  ({re.escape(README)}|packages/{_KIT_STEM}\.asciiwall|"
    rf"previews/{_KIT_STEM}\.png|attribution/{_KIT_STEM}\.txt)"
)
MAX_SUMS_BYTES = 1024 * 1024
README_TEXT = """AsciiWall offline wallpaper kit (v1)

This folder works without any network or server. It holds ordinary .asciiwall packages,
their static previews and attribution notices, and SHA256SUMS listing every file.

1. Verify every file before use:
     python scripts/build-offline-kit.py verify <this folder>
   or compare each file against SHA256SUMS with any SHA-256 tool.
2. Install each package with the ordinary validator (it re-validates the whole archive):
     asciiwall --offline package import packages/<file>.asciiwall
3. Read attribution/<file>.txt for credits and license obligations; keep it with any copy.

Packages are never applied automatically. A failed checksum means the file must not be used.
"""


def load_script(filename: str):
    name = filename.removesuffix(".py").replace("-", "_")
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / filename)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


build_catalog = load_script("build-catalog.py")


class KitError(Exception):
    def __init__(self, code: str, where: str, message: str) -> None:
        self.code = code
        super().__init__(f"[{code}] {where}: {message}")


def build_kit(release: Path, out: Path) -> list[str]:
    lock = load_script("verify-engine.py").load_lock()
    receipts = sorted((release / "receipts").glob("*.json")) if (release / "receipts").is_dir() else []
    if not receipts:
        raise KitError("E-MISSING", "receipts", "no artifact receipts in the release")
    if out.exists() and any(out.iterdir()):
        raise KitError("E-OUTPUT", out.name, "kit directory must be new or empty")
    files: dict[str, tuple[Path, str, int]] = {}
    try:
        for path in receipts:
            where = f"receipts/{path.name}"
            receipt = build_catalog.strict_json(build_catalog.read_bounded(path, build_catalog.MAX_RECEIPT_BYTES, where), where)
            build_catalog.check_receipt_shape(receipt, where, lock)
            preview = [item for item in receipt["previews"] if item["role"] == "preview"]
            if not preview:
                raise KitError("E-NO-PREVIEW", where, "a static preview is required")
            for item in [receipt["artifact"], preview[0], receipt["attribution"]]:
                digest = build_catalog.file_digest(release / item["path"], item["path"])
                if digest != (item["sha256"], item["size"]):
                    raise KitError("E-TAMPERED", item["path"], "bytes changed after the receipt was created")
                if item["path"] in files:
                    raise KitError("E-DUPLICATE", item["path"], "two receipts name the same file")
                files[item["path"]] = (release / item["path"], *digest)
    except build_catalog.CatalogError as exc:
        raise KitError(exc.code, exc.where, str(exc)) from exc
    out.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix=".kit-", dir=out))
    try:
        lines = []
        for rel in sorted(files):
            source, digest, _ = files[rel]
            (work / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, work / rel)
            if build_catalog.file_digest(work / rel, rel)[0] != digest:
                raise KitError("E-TAMPERED", rel, "file changed while copying")
            lines.append(f"{digest}  {rel}")
        (work / README).write_text(README_TEXT, encoding="utf-8", newline="\n")
        lines.append(f"{hashlib.sha256(README_TEXT.encode()).hexdigest()}  {README}")
        (work / SUMS).write_text("\n".join(sorted(lines, key=lambda line: line[66:])) + "\n", encoding="ascii", newline="\n")
        for item in sorted(work.iterdir()):
            os.replace(item, out / item.name)
        return sorted(files)
    finally:
        shutil.rmtree(work, ignore_errors=True)


def verify_kit(kit: Path) -> list[str]:
    sums = kit / SUMS
    raw = build_catalog.read_bounded(sums, MAX_SUMS_BYTES, SUMS) if sums.is_file() else None
    if raw is None:
        raise KitError("E-SUMS", SUMS, "SHA256SUMS is missing")
    try:
        text = raw.decode("ascii")
    except UnicodeError as exc:
        raise KitError("E-SUMS", SUMS, "SHA256SUMS must be ASCII") from exc
    if not text.endswith("\n") or "\r" in text:
        raise KitError("E-SUMS", SUMS, "SHA256SUMS must use LF line endings with a final newline")
    listed: dict[str, str] = {}
    for number, line in enumerate(text.splitlines(), 1):
        match = SUM_LINE.fullmatch(line)
        if not match:
            raise KitError("E-SUMS", f"{SUMS}:{number}",
                           f"expected '<sha256>  <path>' for {README}, packages/*.asciiwall, "
                           "previews/*.png or attribution/*.txt")
        rel = match[2]
        if rel in listed:
            raise KitError("E-SUMS", f"{SUMS}:{number}", f"{rel} is listed twice")
        listed[rel] = match[1]
    present = {p.relative_to(kit).as_posix() for p in kit.rglob("*") if p.is_file() or p.is_symlink()} - {SUMS}
    if present != set(listed):
        raise KitError("E-INVENTORY", kit.name, f"unlisted {sorted(present - set(listed))}, "
                                                 f"missing {sorted(set(listed) - present)}")
    for rel, digest in sorted(listed.items()):
        path = kit / rel
        if path.is_symlink():
            raise KitError("E-INVENTORY", rel, "links are not allowed in a kit")
        if build_catalog.file_digest(path, rel)[0] != digest:
            raise KitError("E-DIGEST", rel, "SHA-256 does not match SHA256SUMS; do not use this file")
    if README not in listed:
        raise KitError("E-INVENTORY", kit.name, f"the kit is missing a checksummed {README}")
    if not any(rel.startswith("packages/") for rel in listed):
        raise KitError("E-INVENTORY", kit.name, "the kit holds no package")
    return sorted(listed)


class OfflineEngine:
    """The reviewed (digest-checked) engine, run offline with bounded time, output and memory.

    Shared by the v1 kit and the optional offline bundle (LREL-005): both hand every package to the
    same ``asciiwall --offline package import`` validator.
    """

    def __init__(self, engine_bin: Path) -> None:
        build_library = load_script("build-library.py")
        verify_engine = load_script("verify-engine.py")
        try:
            self.engine = build_library.Engine(engine_bin, verify_engine.load_lock(), verify_engine.host_target())
        except build_library.BuildRefused as exc:
            raise KitError("E-ENGINE", engine_bin.name, str(exc)) from exc
        self.env = {name: os.environ[name] for name in ("SYSTEMROOT", "WINDIR", "PATH", "TEMP", "TMP") if name in os.environ}

    def run(self, data_root: Path, *args: str, where: str) -> dict:
        bounded = load_script("bounded-run.py")
        try:
            run = bounded.run([str(self.engine.binary), "--json", "--no-color", "--offline", "--data-root", str(data_root), *args],
                              timeout=600, max_output=1 << 20, max_memory=2 << 30, env=self.env)
        except bounded.BoundedError as exc:
            raise KitError("E-IMPORT", where, str(exc)) from exc
        try:
            status = json.loads(run.stdout.decode("utf-8"))
        except (UnicodeError, ValueError):
            status = None
        if run.returncode != 0 or not isinstance(status, dict) or status.get("status") != "ok":
            detail = (run.stdout + run.stderr).decode("utf-8", "replace")[-600:]
            raise KitError("E-IMPORT", where, f"engine {' '.join(args[:2])} failed ({run.returncode}): {detail}")
        return status

    def import_package(self, package: Path, data_root: Path) -> dict:
        """The normal import validator: full archive validation, then an immutable install; never applied."""
        return self.run(data_root, "package", "import", str(package), where=package.name)

    def installed(self, data_root: Path) -> list[dict]:
        """``{id, version, sha256}`` of every package installed under ``data_root``."""
        result = self.run(data_root, "library", "list", where="library list").get("result")
        packages = result.get("packages") if isinstance(result, dict) else None
        if not isinstance(packages, list) or not all(
                isinstance(p, dict) and all(isinstance(p.get(k), str) for k in ("id", "version", "sha256")) for p in packages):
            raise KitError("E-IMPORT", "library list", "the engine did not report installed packages as {id, version, sha256}")
        return [{"id": p["id"], "version": p["version"], "sha256": p["sha256"]} for p in packages]


def import_kit(kit: Path, engine_bin: Path, data_root: Path) -> list[dict]:
    files = verify_kit(kit)
    engine = OfflineEngine(engine_bin)
    results = []
    for rel in files:
        if not rel.startswith("packages/"):
            continue
        package = kit / rel
        status = engine.import_package(package, data_root)
        results.append({"package": package.name, "result": status.get("result")})
    return results


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    commands = parser.add_subparsers(dest="command", required=True)
    build = commands.add_parser("build")
    build.add_argument("--release", type=Path, required=True)
    build.add_argument("--out", type=Path, required=True)
    verify = commands.add_parser("verify")
    verify.add_argument("kit", type=Path)
    importer = commands.add_parser("import")
    importer.add_argument("kit", type=Path)
    importer.add_argument("--engine-bin", type=Path, required=True)
    importer.add_argument("--data-root", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        if args.command == "build":
            files = build_kit(args.release, args.out)
            print(f"PASS: offline kit with {len(files)} file(s) and {SUMS}")
        elif args.command == "verify":
            files = verify_kit(args.kit)
            print(f"PASS: {len(files)} file(s) match {SUMS}")
        else:
            results = import_kit(args.kit, args.engine_bin, args.data_root)
            for item in results:
                print(f"PASS: imported {item['package']}")
        return 0
    except KitError as exc:
        print(f"FAIL: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
