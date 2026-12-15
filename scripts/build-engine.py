#!/usr/bin/env python3
"""Reproducible build of the pinned engine packer, checked against the reviewed lock (LIB-003).

``python scripts/build-engine.py --engine-checkout <Astraive/asciiwall checkout> [--check]``

The checkout must sit exactly at the commit in ``schemas/engine-schema-lock.json`` with a clean
working tree. The packer is built with the lock's toolchain (``rust-toolchain.toml`` at that
commit) and ``cargo rustc --release --locked -p asciiwall-cli --bin asciiwall`` into
``<checkout>/target/library-repro`` (or ``--target-dir``), with machine-specific prefixes remapped so the bytes do not
depend on where the checkout, Cargo home or rustup home live or on the user name:

* ``--remap-path-prefix`` for the checkout (``/asciiwall``), the target directory (``/target``),
  ``CARGO_HOME`` (``/cargo``) and ``RUSTUP_HOME`` (``/rustup``), in both slash spellings;
* on MSVC targets the linker's ``/Brepro`` so the PE timestamp and debug GUID are content hashes.

The resulting digest and size are printed; ``--check`` exits non-zero unless they equal the
lock's reviewed executable for this host target. Builds run with bounded time and output and
never download: ``--locked`` with the checkout's lockfile and an already populated Cargo cache
(add ``--offline`` to refuse the network outright).
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
BUILD_TIMEOUT_SECONDS = 3600
BUILD_OUTPUT_LIMIT = 4 * 1024 * 1024
TARGET_SUBDIR = Path("target") / "library-repro"
CARGO_ARGS = ("rustc", "--release", "--locked", "-p", "asciiwall-cli", "--bin", "asciiwall")


def load_script(filename: str):
    path = ROOT / "scripts" / filename
    spec = importlib.util.spec_from_file_location(filename.replace("-", "_").removesuffix(".py"), path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


verify_engine = load_script("verify-engine.py")
bounded = load_script("bounded-run.py")


class BuildError(Exception):
    def __init__(self, code: str, message: str) -> None:
        self.code = code
        super().__init__(f"[{code}] {message}")


def home_dir(variable: str, default: str) -> Path:
    value = os.environ.get(variable)
    return Path(value) if value else Path.home() / default


def spellings(path: Path) -> list[str]:
    text = str(path.resolve())
    forms = [text, text.replace("\\", "/"), text.replace("/", "\\")]
    return list(dict.fromkeys(forms))


def remap_flags(checkout: Path, target_dir: Path) -> list[str]:
    """Most specific last: rustc applies the last matching ``--remap-path-prefix``."""
    pairs = [
        (home_dir("RUSTUP_HOME", ".rustup"), "/rustup"),
        (home_dir("CARGO_HOME", ".cargo"), "/cargo"),
        (checkout, "/asciiwall"),
        (target_dir, "/target"),
    ]
    flags: list[str] = []
    for path, replacement in pairs:
        for form in spellings(path):
            flags.append(f"--remap-path-prefix={form}={replacement}")
    return flags


def build_command(target: str, offline: bool) -> list[str]:
    command = ["cargo", *CARGO_ARGS]
    if offline:
        command.append("--offline")
    if target.endswith("-msvc"):
        command += ["--", "-C", "link-arg=/Brepro"]
    return command


def describe_build(target: str) -> str:
    """The exact command text recorded in the lock's ``executables[].build.command``."""
    return ("python scripts/build-engine.py --engine-checkout <checkout at the pinned commit> "
            f"(cargo {' '.join(CARGO_ARGS)}" + (" -- -C link-arg=/Brepro" if target.endswith("-msvc") else "")
            + "; RUSTFLAGS remap checkout, target, CARGO_HOME and RUSTUP_HOME prefixes)")


def check_checkout(lock: dict, checkout: Path) -> None:
    head = verify_engine.git(checkout, "rev-parse", "HEAD", limit=256).decode().strip()
    if head != lock["engine"]["commit"]:
        raise BuildError("E-PIN-MISMATCH", f"checkout is at {head}, the lock pins {lock['engine']['commit']}")
    status = verify_engine.git(checkout, "status", "--porcelain", "--untracked-files=no", limit=65536)
    if status.strip():
        raise BuildError("E-CHECKOUT-DIRTY", "the engine checkout has modified tracked files")


def check_candidate(checkout: Path) -> str:
    """A pin-upgrade candidate (LIB-005): any clean commit, never compared with the reviewed lock."""
    head = verify_engine.git(checkout, "rev-parse", "HEAD", limit=256).decode().strip()
    status = verify_engine.git(checkout, "status", "--porcelain", "--untracked-files=no", limit=65536)
    if status.strip():
        raise BuildError("E-CHECKOUT-DIRTY", "the engine checkout has modified tracked files")
    return head


def build(checkout: Path, target: str, offline: bool = False, target_dir: Path | None = None,
          candidate: bool = False) -> Path:
    if candidate:
        check_candidate(checkout)
    else:
        check_checkout(verify_engine.load_lock(), checkout)
    target_dir = (target_dir or checkout / TARGET_SUBDIR).resolve()
    env = {key: value for key, value in os.environ.items() if not key.startswith(("RUSTFLAGS", "CARGO_ENCODED_RUSTFLAGS", "CARGO_BUILD_RUSTFLAGS"))}
    env["CARGO_TARGET_DIR"] = str(target_dir)
    env.setdefault("CARGO_BUILD_JOBS", "4")
    env["RUSTFLAGS"] = " ".join(remap_flags(checkout, target_dir))
    env["MSYS_NO_PATHCONV"] = "1"
    result = bounded.run(build_command(target, offline), cwd=checkout, env=env, timeout=BUILD_TIMEOUT_SECONDS,
                         max_output=BUILD_OUTPUT_LIMIT, max_memory=None)
    if result.returncode != 0:
        tail = result.stderr.decode("utf-8", "replace")[-60000:]
        raise BuildError("E-BUILD", f"cargo exited {result.returncode}:\n{tail}")
    binary = target_dir / "release" / ("asciiwall.exe" if "windows" in target else "asciiwall")
    if not binary.is_file():
        raise BuildError("E-BUILD", f"cargo succeeded but {binary.name} is missing")
    return binary


def digest(path: Path) -> tuple[str, int]:
    hasher = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            hasher.update(chunk)
    return hasher.hexdigest(), path.stat().st_size


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("--engine-checkout", type=Path, required=True)
    parser.add_argument("--target", default=None, help="target triple (default: this host)")
    parser.add_argument("--offline", action="store_true", help="pass --offline to cargo")
    parser.add_argument("--check", action="store_true", help="fail unless the digest equals the lock")
    parser.add_argument("--candidate", action="store_true",
                        help="build an unreviewed pin-upgrade candidate at any clean commit (LIB-005 rehearsal); "
                        "the result is never trusted by build-library.py")
    parser.add_argument("--target-dir", type=Path, help="private cargo target directory (default: "
                        "<checkout>/target/library-repro); its location is remapped and does not affect the bytes")
    args = parser.parse_args(argv)
    target = args.target or verify_engine.host_target()
    try:
        if args.candidate and args.check:
            raise BuildError("E-CANDIDATE", "--candidate builds are unreviewed and cannot be --check'ed against the lock")
        binary = build(args.engine_checkout, target, args.offline, args.target_dir, candidate=args.candidate)
        sha, size = digest(binary)
        print(f"{target} {binary.name} sha256={sha} size={size}")
        print(f"path: {binary}")
        if args.candidate:
            print(f"candidate commit {check_candidate(args.engine_checkout)}: unreviewed, not a pinned engine")
        if args.check:
            entry = verify_engine.verify_executable(verify_engine.load_lock(), binary, target)
            print(f"PASS: matches the reviewed {entry['target']} executable in the lock")
        return 0
    except (BuildError, verify_engine.PinError, bounded.BoundedError) as exc:
        print(f"FAIL: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
