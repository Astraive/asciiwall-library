#!/usr/bin/env python3
"""Isolated, unprivileged pinned-engine CI steps (LQA-001).

Used by ``.github/workflows/validate.yml`` (pull requests, no secrets) and by the build job of
``.github/workflows/release.yml`` (protected commits, still no secrets). Every step is fail-closed
and prints ``key=value`` lines for ``$GITHUB_OUTPUT`` on stdout; diagnostics go to stderr.

``pin``
    Validates ``schemas/engine-schema-lock.json`` and prints the engine ``commit`` and
    ``toolchain``. The repository is fixed to ``Astraive/asciiwall``: a contribution that edits the
    lock can move the commit (which review then sees) but never the source repository.

``build --engine-checkout DIR [--target-dir DIR] [--require-reviewed]``
    Builds the packer with ``scripts/build-engine.py`` (bounded, remapped paths, ``/Brepro``) from a
    clean checkout at the pinned commit and prints ``binary=<path>`` and ``identity=``:
    ``reviewed-digest`` when the SHA-256 and size equal the reviewed executable in the lock, otherwise
    ``source-build`` (same source and toolchain, bytes differ through the runner's linker). A
    ``source-build`` engine still runs every pack, validate and inspection step, but its receipts carry
    its real digest and are refused by ``build-catalog.py``. ``--require-reviewed`` (the release
    workflow) fails instead.

``validate --engine-bin EXE --identity ID [--engine-checkout DIR] --out DIR``
    Runs ``build-library.py build`` over every curated recipe in ``wallpapers/`` and the real-engine
    release tests (``tests/test_build_release.py`` with ``LIBRARY_ENGINE_BIN``). Outputs land in
    ``DIR``, which the workflow discards: CI artifacts are never publishable inputs. The trusted
    release workflow rebuilds from its own protected checkout instead of consuming them.
"""
from __future__ import annotations

import argparse
import importlib.util
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
ENGINE_REPOSITORY = "Astraive/asciiwall"
TEST_TIMEOUT_SECONDS = 3600


def load_script(filename: str):
    name = filename.replace("-", "_").removesuffix(".py")
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / filename)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


class CiError(Exception):
    pass


def pin() -> dict[str, str]:
    verify_engine = load_script("verify-engine.py")
    try:
        lock = verify_engine.load_lock()
    except verify_engine.PinError as exc:
        raise CiError(str(exc)) from exc
    engine = lock["engine"]
    if engine["repository"] != ENGINE_REPOSITORY:
        raise CiError(f"the lock names {engine['repository']!r}; CI builds only {ENGINE_REPOSITORY}")
    return {"commit": engine["commit"], "toolchain": engine["toolchain"]}


def build(checkout: Path, target_dir: Path | None, require_reviewed: bool) -> tuple[Path, str]:
    build_engine = load_script("build-engine.py")
    verify_engine = load_script("verify-engine.py")
    target = verify_engine.host_target()
    try:
        binary = build_engine.build(checkout, target, False, target_dir)
    except (build_engine.BuildError, verify_engine.PinError, build_engine.bounded.BoundedError) as exc:
        raise CiError(str(exc)) from exc
    sha, size = build_engine.digest(binary)
    print(f"built {target} {binary.name} sha256={sha} size={size}", file=sys.stderr)
    try:
        verify_engine.verify_executable(verify_engine.load_lock(), binary, target)
    except verify_engine.PinError as exc:
        if require_reviewed:
            raise CiError(f"{exc}. This build is not byte-identical to the reviewed executable, so it is not "
                          "started; see docs/ci-and-release.md (reproducing the engine pin)") from exc
        print(f"NOTICE: {exc}. Continuing with the source-build identity: same pinned commit and toolchain, "
              "receipts are not publishable (docs/ci-and-release.md)", file=sys.stderr)
        return binary, "source-build"
    print(f"PASS: byte-identical to the reviewed {target} executable in the lock", file=sys.stderr)
    return binary, "reviewed-digest"


def curated_recipes() -> list[Path]:
    wallpapers = ROOT / "wallpapers"
    return sorted(path for path in wallpapers.iterdir() if (path / "manifest-source.json").is_file())


def validate(engine_bin: Path, identity: str, checkout: Path | None, out: Path) -> None:
    build_library = load_script("build-library.py")
    recipes = curated_recipes()
    if not recipes:
        raise CiError("no curated recipes under wallpapers/")
    if identity == "source-build" and checkout is None:
        raise CiError("a source-build engine needs --engine-checkout (the clean pinned checkout it was built from)")
    source = checkout if identity == "source-build" else None
    try:
        engine = build_library.open_engine(engine_bin, build_library.LOCK_PATH, source)
        receipts = build_library.build_release(recipes, out, engine)
    except build_library.BuildRefused as exc:
        raise CiError(str(exc)) from exc
    for receipt in receipts:
        print(f"PASS: {receipt['artifact']['path']} sha256={receipt['artifact']['sha256']} "
              f"({receipt['package']['source_kind']}, engine {receipt['engine']['identity']}, two identical packs, "
              "engine-valid, independently inspected)", file=sys.stderr)
    env = dict(os.environ, LIBRARY_ENGINE_BIN=str(engine_bin.resolve()))
    if source is not None:
        env["LIBRARY_ENGINE_SOURCE"] = str(source.resolve())
    try:
        result = subprocess.run([sys.executable, "-m", "unittest", "test_build_release", "-v"], cwd=ROOT / "tests",
                                env=env, timeout=TEST_TIMEOUT_SECONDS, check=False)
    except subprocess.TimeoutExpired as exc:
        raise CiError("real-engine release tests timed out") from exc
    if result.returncode != 0:
        raise CiError(f"real-engine release tests failed ({result.returncode})")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("pin", help="print the reviewed engine commit and toolchain")
    build_cmd = commands.add_parser("build", help="build the engine and require the reviewed digest")
    build_cmd.add_argument("--engine-checkout", type=Path, required=True)
    build_cmd.add_argument("--target-dir", type=Path)
    build_cmd.add_argument("--require-reviewed", action="store_true", help="fail unless byte-identical to the lock")
    validate_cmd = commands.add_parser("validate", help="build every curated recipe through the pinned engine")
    validate_cmd.add_argument("--engine-bin", type=Path, required=True)
    validate_cmd.add_argument("--identity", choices=("reviewed-digest", "source-build"), required=True)
    validate_cmd.add_argument("--engine-checkout", type=Path)
    validate_cmd.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        if args.command == "pin":
            for key, value in pin().items():
                print(f"{key}={value}")
        elif args.command == "build":
            binary, identity = build(args.engine_checkout, args.target_dir, args.require_reviewed)
            print(f"binary={binary}")
            print(f"identity={identity}")
        else:
            validate(args.engine_bin, args.identity, args.engine_checkout, args.out)
        return 0
    except CiError as exc:
        print(f"FAIL: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
