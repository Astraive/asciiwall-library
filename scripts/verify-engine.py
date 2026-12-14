#!/usr/bin/env python3
"""Verifies the reviewed AsciiWall engine pin before any engine byte is used (LIB-002).

``schemas/engine-schema-lock.json`` is the only authority for which engine the library trusts.
It records the exact ``Astraive/asciiwall`` source commit, the engine version, the SHA-256,
size and git blob id of every manifest/scene schema at that commit, the SHA-256 and size of
each reviewed packer executable per target, and the status of each packer interface.

Verification is fail-closed and happens strictly before execution:

1. engine-pin overrides are refused: there is no option or environment variable that can
   substitute a branch, tag, URL, path or commit for the lock (``--engine-ref`` style options
   and ``ASCIIWALL_ENGINE_*`` variables are rejected with a reason, not ignored);
2. the lock itself must be closed-world: a 40-hex commit (never ``main``, a tag, ``latest`` or
   a short SHA), no URL or branch keys, portable schema paths, well-formed digests;
3. schema bytes are read either from git *objects* at the pinned commit in an engine checkout
   (``git --no-replace-objects cat-file``; the working tree, replace refs and ``GIT_*``
   redirection are ignored) or from a directory of fetched bytes, and must match size, SHA-256
   and git blob id exactly;
4. an engine executable is hashed (bounded, streamed) and must match the reviewed digest for
   its target before it is ever started; only then may ``--probe-interfaces`` run its help
   output, bounded by a timeout and an output cap, to confirm it exposes the pinned commands;
5. ``--require-interface`` fails unless that packer interface is ``conformant`` in the lock;
   ``package pack``, ``package validate`` and ``bake`` stay unavailable to library builds until
   the library conformance run (LIB-003) marks them so.

A passing run can write a deterministic verification receipt (no timestamps, no local paths),
so the same pin and bytes always produce byte-identical receipts.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
LOCK_PATH = ROOT / "schemas" / "engine-schema-lock.json"
ENGINE_REPOSITORY = "Astraive/asciiwall"
MAX_LOCK_BYTES = 1024 * 1024
MAX_SCHEMA_BYTES = 4 * 1024 * 1024
MAX_EXECUTABLE_BYTES = 512 * 1024 * 1024
MAX_PROBE_OUTPUT = 4096
GIT_TIMEOUT_SECONDS = 30
PROBE_TIMEOUT_SECONDS = 20
COMMIT = re.compile(r"^[0-9a-f]{40}$")
SHA256 = re.compile(r"^[0-9a-f]{64}$")
SEMVER = re.compile(r"^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$")
SCHEMA_PATH = re.compile(r"^crates/ascii-package/schemas/[a-z0-9][a-z0-9.-]*\.json$")
SCHEMA_ID = re.compile(r"^(manifest|scene)-[0-9]+\.[0-9]+$")
TARGET = re.compile(r"^[a-z0-9_]+-[a-z0-9_]+-[a-z0-9_]+(?:-[a-z0-9_]+)?$")
BINARY = re.compile(r"^[a-z0-9][a-z0-9_-]*(?:\.exe)?$")
TOOLCHAIN = re.compile(r"^[0-9]+\.[0-9]+\.[0-9]+$")
INTERFACES = ("package pack", "package validate", "bake")
INTERFACE_STATUS = {"unavailable", "implemented", "conformant"}
OVERRIDE_OPTIONS = re.compile(
    r"^--?(?:engine-)?(?:ref|branch|tag|url|commit|rev|revision|source|repo|repository|pin|version)(?:=.*)?$"
)
OVERRIDE_ENV = re.compile(r"^(?:ASCIIWALL_ENGINE_|ASCIIWALL_LIBRARY_ENGINE|ASCIIWALL_PACKER)")
GIT_ENV_STRIP = re.compile(r"^GIT_")

LOCK_KEYS = {"lock_version", "engine", "schemas", "executables", "interfaces", "review"}
ENGINE_KEYS = {"repository", "commit", "version", "toolchain", "packer"}
PACKER_KEYS = {"package", "binary"}
SCHEMA_KEYS = {"id", "path", "sha256", "size", "git_blob"}
EXECUTABLE_KEYS = {"target", "binary", "sha256", "size", "build"}
BUILD_KEYS = {"command", "toolchain", "profile"}
INTERFACE_KEYS = {"command", "status", "evidence"}
REVIEW_KEYS = {"change", "reason", "compatibility"}


class PinError(Exception):
    """A fail-closed verification error with a stable code."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"[{code}] {message}")
        self.code = code


def strict_json_bytes(raw: bytes, label: str) -> object:
    def no_duplicates(pairs: list[tuple[str, object]]) -> dict[str, object]:
        result: dict[str, object] = {}
        for key, value in pairs:
            if key in result:
                raise ValueError(f"duplicate JSON key {key!r}")
            result[key] = value
        return result

    try:
        return json.loads(raw.decode("utf-8"), object_pairs_hook=no_duplicates)
    except (UnicodeError, ValueError) as exc:
        raise PinError("E-LOCK-JSON", f"{label}: invalid strict UTF-8 JSON ({exc})") from exc


def closed(value: object, keys: set[str], label: str, optional: set[str] | frozenset[str] = frozenset()) -> dict:
    if not isinstance(value, dict):
        raise PinError("E-LOCK-SHAPE", f"{label} must be an object")
    unknown = set(value) - keys
    missing = keys - optional - set(value)
    if unknown or missing:
        raise PinError(
            "E-LOCK-SHAPE",
            f"{label}: unknown keys {sorted(unknown)}, missing keys {sorted(missing)} "
            "(branch, tag, url and path pins are not part of the lock)",
        )
    return value


def require(condition: bool, code: str, message: str) -> None:
    if not condition:
        raise PinError(code, message)


def positive_int(value: object, maximum: int) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and 0 < value <= maximum


def load_lock(path: Path = LOCK_PATH) -> dict:
    """Parses and structurally validates a lock; raises PinError on any deviation."""
    try:
        size = path.stat().st_size
    except OSError as exc:
        raise PinError("E-LOCK-MISSING", f"{path.name}: cannot read the reviewed lock ({exc})") from exc
    require(size <= MAX_LOCK_BYTES, "E-LOCK-SIZE", f"{path.name}: exceeds {MAX_LOCK_BYTES} bytes")
    raw = path.read_bytes()
    lock = closed(strict_json_bytes(raw, path.name), LOCK_KEYS, "lock")
    require(lock["lock_version"] == 1, "E-LOCK-SHAPE", "lock_version must be 1")

    engine = closed(lock["engine"], ENGINE_KEYS, "engine")
    require(engine["repository"] == ENGINE_REPOSITORY, "E-PIN-SOURCE",
            f"engine.repository must be {ENGINE_REPOSITORY}, not {engine['repository']!r}")
    commit = engine["commit"]
    require(isinstance(commit, str) and bool(COMMIT.fullmatch(commit)), "E-PIN-MUTABLE",
            f"engine.commit {commit!r} is not an immutable 40-hex commit; branches, tags, 'latest' "
            "and short SHAs are never authority")
    require(isinstance(engine["version"], str) and bool(SEMVER.fullmatch(engine["version"])), "E-LOCK-SHAPE",
            "engine.version must be MAJOR.MINOR.PATCH")
    require(isinstance(engine["toolchain"], str) and bool(TOOLCHAIN.fullmatch(engine["toolchain"])),
            "E-LOCK-SHAPE", "engine.toolchain must be an exact Rust toolchain version")
    packer = closed(engine["packer"], PACKER_KEYS, "engine.packer")
    require(isinstance(packer["package"], str) and bool(re.fullmatch(r"[a-z0-9-]+", packer["package"])),
            "E-LOCK-SHAPE", "engine.packer.package must be a cargo package name")
    require(isinstance(packer["binary"], str) and bool(BINARY.fullmatch(packer["binary"])), "E-PIN-PATH",
            "engine.packer.binary must be a bare binary name, never a path")

    schemas = lock["schemas"]
    require(isinstance(schemas, list) and 1 <= len(schemas) <= 32, "E-LOCK-SHAPE", "schemas must hold 1..32 entries")
    ids: set[str] = set()
    for index, entry in enumerate(schemas):
        entry = closed(entry, SCHEMA_KEYS, f"schemas[{index}]")
        require(isinstance(entry["id"], str) and bool(SCHEMA_ID.fullmatch(entry["id"])), "E-LOCK-SHAPE",
                f"schemas[{index}].id must look like manifest-1.0 or scene-1.2")
        require(entry["id"] not in ids, "E-LOCK-SHAPE", f"duplicate schema id {entry['id']}")
        ids.add(entry["id"])
        require(isinstance(entry["path"], str) and bool(SCHEMA_PATH.fullmatch(entry["path"])), "E-PIN-PATH",
                f"schemas[{index}].path must be a repository-relative engine schema path")
        require(Path(entry["path"]).name == f"{entry['id']}.json", "E-LOCK-SHAPE",
                f"schemas[{index}].path must name {entry['id']}.json")
        require(isinstance(entry["sha256"], str) and bool(SHA256.fullmatch(entry["sha256"])), "E-LOCK-SHAPE",
                f"schemas[{index}].sha256 must be 64 lowercase hex")
        require(isinstance(entry["git_blob"], str) and bool(COMMIT.fullmatch(entry["git_blob"])), "E-LOCK-SHAPE",
                f"schemas[{index}].git_blob must be 40 lowercase hex")
        require(positive_int(entry["size"], MAX_SCHEMA_BYTES), "E-LOCK-SHAPE",
                f"schemas[{index}].size must be 1..{MAX_SCHEMA_BYTES}")
    require(any(i.startswith("manifest-") for i in ids) and any(i.startswith("scene-") for i in ids),
            "E-LOCK-SHAPE", "the lock must pin at least one manifest and one scene schema")

    executables = lock["executables"]
    require(isinstance(executables, list) and len(executables) <= 16, "E-LOCK-SHAPE",
            "executables must hold at most 16 entries")
    targets: set[str] = set()
    for index, entry in enumerate(executables):
        entry = closed(entry, EXECUTABLE_KEYS, f"executables[{index}]")
        require(isinstance(entry["target"], str) and bool(TARGET.fullmatch(entry["target"])), "E-LOCK-SHAPE",
                f"executables[{index}].target must be a target triple")
        require(entry["target"] not in targets, "E-LOCK-SHAPE", f"duplicate executable target {entry['target']}")
        targets.add(entry["target"])
        require(isinstance(entry["binary"], str) and bool(BINARY.fullmatch(entry["binary"])), "E-PIN-PATH",
                f"executables[{index}].binary must be a bare binary name, never a path")
        require(isinstance(entry["sha256"], str) and bool(SHA256.fullmatch(entry["sha256"])), "E-LOCK-SHAPE",
                f"executables[{index}].sha256 must be 64 lowercase hex")
        require(positive_int(entry["size"], MAX_EXECUTABLE_BYTES), "E-LOCK-SHAPE",
                f"executables[{index}].size must be 1..{MAX_EXECUTABLE_BYTES}")
        build = closed(entry["build"], BUILD_KEYS, f"executables[{index}].build")
        require(all(isinstance(build[key], str) and build[key] for key in BUILD_KEYS), "E-LOCK-SHAPE",
                f"executables[{index}].build fields must be non-empty strings")
        require(build["toolchain"] == engine["toolchain"], "E-LOCK-SHAPE",
                f"executables[{index}] must be built with the pinned toolchain {engine['toolchain']}")

    interfaces = lock["interfaces"]
    require(isinstance(interfaces, list), "E-LOCK-SHAPE", "interfaces must be a list")
    seen = []
    for index, entry in enumerate(interfaces):
        entry = closed(entry, INTERFACE_KEYS, f"interfaces[{index}]")
        require(entry["command"] in INTERFACES, "E-LOCK-SHAPE", f"interfaces[{index}].command must be one of {INTERFACES}")
        require(entry["status"] in INTERFACE_STATUS, "E-LOCK-SHAPE",
                f"interfaces[{index}].status must be one of {sorted(INTERFACE_STATUS)}")
        require(isinstance(entry["evidence"], str) and bool(entry["evidence"].strip()), "E-LOCK-SHAPE",
                f"interfaces[{index}].evidence must explain the status")
        seen.append(entry["command"])
    require(sorted(seen) == sorted(INTERFACES), "E-LOCK-SHAPE", f"interfaces must list each of {INTERFACES} once")

    review = closed(lock["review"], REVIEW_KEYS, "review")
    require(isinstance(review["change"], str) and review["change"].strip() != "", "E-LOCK-REVIEW",
            "review.change must name the reviewed maintenance change")
    require(isinstance(review["reason"], str) and review["reason"].strip() != "", "E-LOCK-REVIEW",
            "review.reason must explain the pin")
    compatibility = review["compatibility"]
    require(isinstance(compatibility, list) and len(compatibility) >= 1, "E-LOCK-REVIEW",
            "review.compatibility must record at least one compatibility result")
    for index, result in enumerate(compatibility):
        result = closed(result, {"check", "command", "result"}, f"review.compatibility[{index}]")
        require(result["result"] == "pass", "E-LOCK-REVIEW",
                f"review.compatibility[{index}] did not pass; a pin is only upgraded with passing results")
    lock["_sha256"] = hashlib.sha256(raw).hexdigest()
    return lock


def reject_overrides(argv: list[str], environ: dict[str, str]) -> None:
    for argument in argv:
        if OVERRIDE_OPTIONS.match(argument):
            raise PinError("E-PIN-OVERRIDE", f"{argument.split('=', 1)[0]}: engine pins come only from the "
                           "reviewed lock; a contributor-supplied ref, URL, path or commit is never authority")
    for name in sorted(environ):
        if OVERRIDE_ENV.match(name):
            raise PinError("E-PIN-OVERRIDE", f"environment variable {name} attempts to override the reviewed "
                           "engine pin; unset it")


def git_blob_id(data: bytes) -> str:
    return hashlib.sha1(b"blob %d\x00" % len(data) + data).hexdigest()


def check_schema_bytes(entry: dict, data: bytes, source: str) -> dict:
    require(len(data) == entry["size"], "E-SCHEMA-TAMPERED",
            f"{entry['id']} from {source}: {len(data)} bytes, reviewed {entry['size']}")
    digest = hashlib.sha256(data).hexdigest()
    require(digest == entry["sha256"], "E-SCHEMA-TAMPERED", f"{entry['id']} from {source}: SHA-256 {digest} "
            f"differs from the reviewed {entry['sha256']}")
    blob = git_blob_id(data)
    require(blob == entry["git_blob"], "E-SCHEMA-TAMPERED", f"{entry['id']} from {source}: git blob {blob} "
            f"differs from the reviewed {entry['git_blob']}")
    return {"id": entry["id"], "sha256": digest, "git_blob": blob, "size": len(data), "source": source}


def git(checkout: Path, *args: str, limit: int) -> bytes:
    env = {name: value for name, value in os.environ.items() if not GIT_ENV_STRIP.match(name)}
    env["GIT_CONFIG_NOSYSTEM"] = "1"
    env["GIT_TERMINAL_PROMPT"] = "0"
    try:
        result = subprocess.run(
            ["git", "--no-replace-objects", "-c", "core.fsmonitor=false", "-C", str(checkout), *args],
            capture_output=True, timeout=GIT_TIMEOUT_SECONDS, env=env, check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise PinError("E-ENGINE-SOURCE", f"git {' '.join(args[:2])} failed ({exc})") from exc
    if result.returncode != 0:
        raise PinError("E-ENGINE-SOURCE", f"git {' '.join(args)}: {result.stderr.decode(errors='replace').strip()[:300]}")
    require(len(result.stdout) <= limit, "E-ENGINE-SOURCE", f"git {' '.join(args[:2])}: output exceeds {limit} bytes")
    return result.stdout


def verify_schemas_from_checkout(lock: dict, checkout: Path) -> list[dict]:
    commit = lock["engine"]["commit"]
    kind = git(checkout, "cat-file", "-t", commit, limit=64).strip()
    require(kind == b"commit", "E-ENGINE-SOURCE", f"{commit} is not a commit in the engine checkout")
    results = []
    for entry in lock["schemas"]:
        spec = f"{commit}:{entry['path']}"
        size = git(checkout, "cat-file", "-s", spec, limit=64).strip()
        require(size.isdigit() and int(size) == entry["size"], "E-SCHEMA-TAMPERED",
                f"{entry['id']} at {commit[:12]}: {size.decode(errors='replace')} bytes, reviewed {entry['size']}")
        data = git(checkout, "cat-file", "blob", spec, limit=MAX_SCHEMA_BYTES)
        results.append(check_schema_bytes(entry, data, "git-object"))
    return results


def verify_schemas_from_dir(lock: dict, directory: Path) -> list[dict]:
    results = []
    for entry in lock["schemas"]:
        path = directory / Path(entry["path"]).name
        require(path.is_file() and not path.is_symlink(), "E-SCHEMA-MISSING", f"{entry['id']}: fetched schema missing")
        require(path.stat().st_size == entry["size"], "E-SCHEMA-TAMPERED",
                f"{entry['id']}: fetched {path.stat().st_size} bytes, reviewed {entry['size']}")
        results.append(check_schema_bytes(entry, path.read_bytes(), "fetched-bytes"))
    return results


def host_target() -> str:
    machine = platform.machine().lower()
    arch = {"amd64": "x86_64", "x86_64": "x86_64", "arm64": "aarch64", "aarch64": "aarch64"}.get(machine, machine)
    if sys.platform == "win32":
        return f"{arch}-pc-windows-msvc"
    if sys.platform == "darwin":
        return f"{arch}-apple-darwin"
    return f"{arch}-unknown-linux-gnu"


def verify_executable(lock: dict, path: Path, target: str) -> dict:
    entries = [entry for entry in lock["executables"] if entry["target"] == target]
    require(len(entries) == 1, "E-EXECUTABLE-UNPINNED", f"no reviewed executable digest for target {target}")
    entry = entries[0]
    require(path.is_file() and not path.is_symlink(), "E-EXECUTABLE-MISSING", "engine executable is not a regular file")
    size = path.stat().st_size
    require(size == entry["size"], "E-EXECUTABLE-TAMPERED", f"engine executable is {size} bytes, reviewed {entry['size']}")
    digest = hashlib.sha256()
    read = 0
    with path.open("rb") as handle:
        while chunk := handle.read(1024 * 1024):
            read += len(chunk)
            require(read <= MAX_EXECUTABLE_BYTES, "E-EXECUTABLE-TAMPERED", "engine executable grew while hashing")
            digest.update(chunk)
    require(read == entry["size"], "E-EXECUTABLE-TAMPERED", "engine executable changed size while hashing")
    require(digest.hexdigest() == entry["sha256"], "E-EXECUTABLE-TAMPERED",
            f"engine executable SHA-256 {digest.hexdigest()} differs from the reviewed {entry['sha256']}")
    return {"target": target, "binary": entry["binary"], "sha256": entry["sha256"], "size": entry["size"]}


PROBES = (
    (("--help",), ("package", "bake")),
    (("package", "--help"), ("pack", "validate")),
)


def run_probe(path: Path, args: tuple[str, ...]) -> str:
    env = {name: os.environ[name] for name in ("SYSTEMROOT", "WINDIR", "PATH") if name in os.environ}
    try:
        result = subprocess.run([str(path), *args], capture_output=True, timeout=PROBE_TIMEOUT_SECONDS,
                                env=env, stdin=subprocess.DEVNULL, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise PinError("E-EXECUTABLE-PROBE", f"probe {' '.join(args)} failed ({exc})") from exc
    require(result.returncode == 0, "E-EXECUTABLE-PROBE", f"probe {' '.join(args)} exited {result.returncode}")
    return result.stdout[:MAX_PROBE_OUTPUT * 4].decode("utf-8", errors="replace")


def probe_interfaces(lock: dict, path: Path) -> list[str]:
    """Runs the already-verified executable's bounded help output; every pinned command must exist.

    The engine CLI has no ``--version`` flag: its identity is the reviewed digest and commit. The
    probe only confirms that the reviewed bytes expose the interfaces the lock describes.
    """
    found: list[str] = []
    for args, commands in PROBES:
        text = run_probe(path, args)
        listed = {line.split()[0] for line in text.splitlines() if line.startswith("  ") and line.split()}
        for command in commands:
            require(command in listed, "E-EXECUTABLE-PROBE",
                    f"`{' '.join(args)}` does not list the {command!r} command the lock pins")
            found.append(" ".join((*args[:-1], command)))
    implemented = [entry["command"] for entry in lock["interfaces"] if entry["status"] != "unavailable"]
    for command in implemented:
        require(command in found, "E-EXECUTABLE-PROBE", f"{command!r} is pinned as available but not exposed")
    return sorted(found)


def require_interfaces(lock: dict, required: list[str]) -> None:
    status = {entry["command"]: entry for entry in lock["interfaces"]}
    for command in required:
        require(command in status, "E-INTERFACE-UNKNOWN", f"{command!r} is not a pinned packer interface")
        require(status[command]["status"] == "conformant", "E-INTERFACE-UNAVAILABLE",
                f"{command!r} is {status[command]['status']} in the pinned engine "
                f"({status[command]['evidence']}); library builds may not use it until it is conformant")


def build_receipt(lock: dict, schemas: list[dict], executable: dict | None, probe: list[str] | None) -> dict:
    engine = lock["engine"]
    return {
        "receipt_version": 1,
        "kind": "engine-pin-verification",
        "lock_sha256": lock["_sha256"],
        "engine": {"repository": engine["repository"], "commit": engine["commit"], "version": engine["version"],
                   "toolchain": engine["toolchain"]},
        "schemas": sorted(schemas, key=lambda item: item["id"]),
        "executable": None if executable is None else dict(executable, interface_probe=probe),
        "interfaces": {entry["command"]: entry["status"] for entry in lock["interfaces"]},
        "result": "pass",
    }


def verify(
    lock_path: Path,
    *,
    engine_checkout: Path | None = None,
    schema_dir: Path | None = None,
    engine_bin: Path | None = None,
    target: str | None = None,
    probe: bool = False,
    interfaces: list[str] | None = None,
    argv: list[str] | None = None,
    environ: dict[str, str] | None = None,
) -> dict:
    """Runs every requested check in fail-closed order and returns the receipt."""
    reject_overrides(argv or [], dict(os.environ) if environ is None else environ)
    lock = load_lock(lock_path)
    require(engine_checkout is None or schema_dir is None, "E-USAGE", "use either --engine-checkout or --schema-dir")
    schemas: list[dict] = []
    if engine_checkout is not None:
        schemas = verify_schemas_from_checkout(lock, engine_checkout)
    elif schema_dir is not None:
        schemas = verify_schemas_from_dir(lock, schema_dir)
    executable = None
    probed = None
    if engine_bin is not None:
        executable = verify_executable(lock, engine_bin, target or host_target())
        if probe:
            probed = probe_interfaces(lock, engine_bin)
    else:
        require(not probe, "E-USAGE", "--probe-interfaces needs --engine-bin")
    require_interfaces(lock, interfaces or [])
    return build_receipt(lock, schemas, executable, probed)


def receipt_bytes(receipt: dict) -> bytes:
    return (json.dumps(receipt, indent=2, sort_keys=True) + "\n").encode("utf-8")


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n", 1)[0])
    parser.add_argument("--engine-checkout", type=Path, help="Astraive/asciiwall git checkout holding the pinned commit")
    parser.add_argument("--schema-dir", type=Path, help="directory of fetched schema files to verify")
    parser.add_argument("--engine-bin", type=Path, help="engine executable to verify before use")
    parser.add_argument("--target", help="target triple of --engine-bin (default: this host)")
    parser.add_argument("--probe-interfaces", action="store_true",
                        help="after the digest matches, run bounded --help probes for the pinned commands")
    parser.add_argument("--require-interface", action="append", default=[], choices=INTERFACES)
    parser.add_argument("--receipt", type=Path, help="write the deterministic verification receipt here")
    try:
        reject_overrides(argv, dict(os.environ))
    except PinError as exc:
        print(f"ERROR {exc}", file=sys.stderr)
        return 1
    args = parser.parse_args(argv)
    try:
        receipt = verify(
            LOCK_PATH, engine_checkout=args.engine_checkout, schema_dir=args.schema_dir, engine_bin=args.engine_bin,
            target=args.target, probe=args.probe_interfaces, interfaces=args.require_interface, argv=argv,
        )
    except PinError as exc:
        print(f"ERROR {exc}", file=sys.stderr)
        print("FAIL: the reviewed engine pin did not verify; nothing may run.", file=sys.stderr)
        return 1
    data = receipt_bytes(receipt)
    if args.receipt is not None:
        args.receipt.write_bytes(data)
    checked = [f"{len(receipt['schemas'])} schema(s)"] if receipt["schemas"] else ["lock structure only"]
    if receipt["executable"]:
        checked.append(f"executable {receipt['executable']['target']}")
    print(f"PASS: engine pin {receipt['engine']['commit'][:12]} ({receipt['engine']['version']}) verified: "
          f"{', '.join(checked)}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
