#!/usr/bin/env python3
"""Replay the library catalog corpora through the pinned application verifier (CAT-001/002/005).

The library validates catalogs with stdlib Python (``scripts/validate-catalog.py`` and
``scripts/catalog-signature.py``); the application verifies them with ``ascii_library::verify_catalog``
in ``Astraive/asciiwall``. This tool proves the two agree byte for byte:

1. the engine checkout must sit exactly at the reviewed commit in ``schemas/engine-schema-lock.json``
   with no local changes to the crates it compiles (``E-PIN-MISMATCH`` / ``E-PIN-DIRTY`` otherwise);
2. it builds ``tests/app-conformance`` (a small Rust harness) against that checkout's
   ``ascii-library`` crate, offline, with the checkout's ``Cargo.lock`` and toolchain file;
3. it feeds every CAT-005 signature vector and every CAT-001/CAT-002 corpus case to the harness and
   compares the application's result with the expectation recorded in the fixtures (``expect`` for
   signature vectors, ``app`` for the corpora).

It runs only maintainer-side: CI on untrusted pull requests never needs a sibling checkout. Use
``--receipt`` to write a JSON record of the run (engine commit, case counts, digests of every input
file and of the harness output) for gate evidence.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
HARNESS = ROOT / "tests" / "app-conformance"
FIXTURES = ROOT / "tests" / "catalog-fixtures"
LOCK = ROOT / "schemas" / "engine-schema-lock.json"
COMPILED_PATHS = ("crates/ascii-library", "crates/ascii-package", "crates/ascii-core", "crates/ascii-scene",
                  "crates/ascii-program", "Cargo.lock", "rust-toolchain.toml")
PAD_THRESHOLD = 1 << 20


class ConformanceError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code


def _git(checkout: Path, *args: str) -> str:
    env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    done = subprocess.run(["git", "-C", str(checkout), *args], capture_output=True, text=True, env=env, timeout=120)
    if done.returncode != 0:
        raise ConformanceError("E-PIN-GIT", f"git {' '.join(args)} failed: {done.stderr.strip()[:200]}")
    return done.stdout


def check_checkout(checkout: Path, allowed: dict[str, str] | None = None) -> str:
    """The checkout must sit at the reviewed pin, or (``allowed``: commit -> pin name, used by the
    compatibility replay) at any engine pin named in ``schemas/compatibility-matrix.json``."""
    lock = json.loads(LOCK.read_text(encoding="utf-8"))
    pinned = lock["engine"]["commit"]
    head = _git(checkout, "rev-parse", "HEAD").strip()
    if head not in (allowed or {pinned: "reviewed"}):
        raise ConformanceError("E-PIN-MISMATCH", f"engine checkout is at {head[:12]}, the reviewed pin is {pinned[:12]}")
    dirty = _git(checkout, "status", "--porcelain", "--", *COMPILED_PATHS).strip()
    if dirty:
        raise ConformanceError("E-PIN-DIRTY", f"engine checkout has local changes in compiled paths: {dirty[:200]}")
    return head


def _load(name: str):
    sys.path.insert(0, str(ROOT / "tests"))
    try:
        return __import__(name)
    finally:
        sys.path.pop(0)


def _compact(raw: bytes) -> dict[str, Any]:
    if len(raw) > PAD_THRESHOLD and raw.endswith(b" "):
        stripped = raw.rstrip(b" ")
        return {"catalog_hex": stripped.hex(), "pad_to": len(raw)}
    return {"catalog_hex": raw.hex()}


def collect_cases() -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Returns harness input plus the expectation for every case."""
    vectors_module = _load("_signature_vectors")
    cases_module = _load("_catalog_cases")
    validate = _load_script("validate-catalog.py")
    keys_doc = json.loads((FIXTURES / "signature" / "trusted-keys.json").read_text(encoding="utf-8"))
    keys = [{"key_id": k["key_id"], "public_hex": k["public_key"], "seed_hex": k["seed"]} for k in keys_doc["keys"]]
    vectors = json.loads((FIXTURES / "signature" / "vectors.json").read_text(encoding="utf-8"))["vectors"]
    signed_catalog_id = vectors_module.catalog_document()["catalog_id"]
    cases: list[dict[str, Any]] = []
    expected: list[dict[str, Any]] = []
    for vector in vectors:
        case: dict[str, Any] = {"name": f"signature/{vector['name']}", "catalog_hex": vector["catalog_hex"],
                                "envelope_hex": vector["envelope_hex"]}
        if "catalog_pad_to" in vector:
            case["pad_to"] = vector["catalog_pad_to"]
        if "accepted_sequence" in vector:
            case["accepted_catalog_id"], case["accepted_sequence"] = signed_catalog_id, vector["accepted_sequence"]
        if "now" in vector:
            case["now_unix"] = validate.parse_utc(vector["now"])
        cases.append(case)
        want: dict[str, Any] = {"result": vector["expect"]}
        if vector["expect"] != "accept":
            want["location"] = vector["location"]
        if "freshness" in vector:
            want["freshness"], want["remote_install"] = vector["freshness"], vector["remote_install"]
        expected.append(want)
    for corpus in ("schema", "semantic"):
        base, corpus_cases = cases_module.load_corpus(corpus)
        for item in corpus_cases:
            raw = cases_module.materialize(base, item)
            case = {"name": f"{corpus}/{item['name']}", **_compact(raw)}
            if "accepted_sequence" in item:
                try:
                    catalog_id = json.loads(raw.decode("utf-8"))["catalog_id"]
                except (UnicodeError, ValueError, KeyError, TypeError):
                    catalog_id = base["catalog_id"]
                case["accepted_catalog_id"], case["accepted_sequence"] = catalog_id, item["accepted_sequence"]
            cases.append(case)
            expected.append({"result": item["app"]})
    return {"keys": keys, "cases": cases}, expected


def _load_script(filename: str):
    import importlib.util

    name = filename.removesuffix(".py").replace("-", "_")
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / filename)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def engine_version(checkout: Path) -> str:
    """The workspace package version of an engine checkout (``[workspace.package] version``)."""
    in_section = False
    for line in (checkout / "Cargo.toml").read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if stripped.startswith("["):
            in_section = stripped == "[workspace.package]"
        elif in_section and stripped.startswith("version"):
            return stripped.split("=", 1)[1].strip().strip('"')
    raise ConformanceError("E-HARNESS-BUILD", "engine checkout has no [workspace.package] version")


def harness_features(checkout: Path) -> list[str]:
    """Optional engine APIs the harness may use at this commit (absent on older pins)."""
    features = []
    if (checkout / "crates" / "ascii-scene" / "src" / "host_profile.rs").is_file():
        features.append("engine-host-profile")
    if (checkout / "crates" / "ascii-program").is_dir():
        features.append("scene-program")
    return features


def build_harness(checkout: Path, work: Path) -> Path:
    work = work.resolve()
    project = work / "project"
    if project.exists():
        shutil.rmtree(project)
    (project / "src").mkdir(parents=True)
    for source in sorted((HARNESS / "src").glob("*.rs")):
        shutil.copyfile(source, project / "src" / source.name)
    shutil.copyfile(checkout / "Cargo.lock", project / "Cargo.lock")
    if (checkout / "rust-toolchain.toml").is_file():
        shutil.copyfile(checkout / "rust-toolchain.toml", project / "rust-toolchain.toml")
    crates = (checkout / "crates").resolve()
    features = harness_features(checkout)
    (project / "Cargo.toml").write_text(
        "[package]\n"
        'name = "asciiwall-library-app-conformance"\n'
        'version = "0.0.0"\n'
        'edition = "2024"\n'
        "publish = false\n\n"
        "[dependencies]\n"
        f'ascii-library = {{ path = "{(crates / "ascii-library").as_posix()}" }}\n'
        f'ascii-package = {{ path = "{(crates / "ascii-package").as_posix()}" }}\n'
        f'ascii-scene = {{ path = "{(crates / "ascii-scene").as_posix()}", optional = true }}\n'
        'base64 = "=0.22.1"\n'
        'ed25519-dalek = { version = "=2.2.0", default-features = false, features = ["std"] }\n'
        'serde_json = "=1.0.149"\n\n'
        "[features]\n"
        'engine-host-profile = ["dep:ascii-scene"]\n'
        "scene-program = []\n\n"
        "[workspace]\n",
        encoding="utf-8",
    )
    env = dict(os.environ)
    env["CARGO_TARGET_DIR"] = str(work / "target")
    env["ASCIIWALL_ENGINE_VERSION"] = engine_version(checkout)
    env.setdefault("CARGO_BUILD_JOBS", "4")
    command = ["cargo", "build", "--release", "--offline", "--quiet"]
    if features:
        command += ["--features", ",".join(features)]
    done = subprocess.run(command, cwd=project, env=env, capture_output=True, text=True, timeout=3600)
    if done.returncode != 0:
        raise ConformanceError("E-HARNESS-BUILD", done.stderr.strip()[-2000:])
    binary = work / "target" / "release" / ("asciiwall-library-app-conformance" + (".exe" if os.name == "nt" else ""))
    if not binary.is_file():
        raise ConformanceError("E-HARNESS-BUILD", f"harness binary missing at {binary}")
    return binary


def run_harness(binary: Path, work: Path, payload: dict[str, Any], name: str = "cases.json") -> Any:
    """Feeds one JSON payload to the harness and returns its parsed stdout."""
    path = work / name
    path.write_text(json.dumps(payload), encoding="utf-8")
    done = subprocess.run([str(binary), str(path)], capture_output=True, text=True, timeout=600)
    if done.returncode != 0:
        raise ConformanceError("E-HARNESS-RUN", done.stderr.strip()[-2000:])
    return json.loads(done.stdout)


def compare(results: list[dict[str, Any]], cases: list[dict[str, Any]], expected: list[dict[str, Any]]) -> list[str]:
    failures: list[str] = []
    if len(results) != len(cases):
        return [f"harness returned {len(results)} results for {len(cases)} cases"]
    for case, want, got in zip(cases, expected, results):
        for key, value in want.items():
            if got.get(key) != value:
                failures.append(f"{case['name']}: {key} expected {value!r}, application gave {got.get(key)!r}")
    return failures


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def compatibility_run(checkout: Path, work: Path) -> tuple[str, dict[str, Any], list[str]]:
    """LIB-005: the pin's registry must equal the matrix record, and every corpus case for that
    pin must get the library's answer from ``ascii_package::evaluate_compatibility``."""
    compat = _load_script("check-compatibility.py")
    matrix = compat.load_matrix()
    pins = {pin["commit"]: pin["name"] for pin in matrix["pins"]}
    commit = check_checkout(checkout, pins)
    pin = next(p for p in matrix["pins"] if p["commit"] == commit)
    work.mkdir(parents=True, exist_ok=True)
    binary = build_harness(checkout, work)
    failures: list[str] = []
    registry = run_harness(binary, work, {"mode": "registry"}, "registry.json")
    if registry != pin["registry"]:
        for key in sorted(set(registry) | set(pin["registry"])):
            if registry.get(key) != pin["registry"].get(key):
                failures.append(f"registry/{pin['name']}: {key} recorded {pin['registry'].get(key)!r}, engine reports {registry.get(key)!r}")
    payload, expected = compat.harness_payload(matrix, compat.strict_load(compat.CASES_PATH), pin["name"])
    results = run_harness(binary, work, payload, "compatibility.json")
    failures += compare(results, payload["cases"], expected)
    summary = {"pin": pin["name"], "commit": commit, "cases": len(payload["cases"]),
               "results_sha256": hashlib.sha256(json.dumps(results, sort_keys=True).encode()).hexdigest()}
    return commit, summary, failures


def rotation_run(checkout: Path, work: Path, cases_path: Path) -> tuple[str, dict[str, Any], list[str]]:
    """LREL-003: replay a stateful trust-root drill through ``TrustRoot::load_pinned``,
    ``TrustRoot::verify_rotation`` and ``verify_catalog_with_root``; each case's ``app`` (or
    ``expect``) result and expected freshness must match."""
    commit = check_checkout(checkout)
    cases = json.loads(cases_path.read_text(encoding="utf-8"))
    work.mkdir(parents=True, exist_ok=True)
    binary = build_harness(checkout, work)
    results = run_harness(binary, work, {"mode": "rotation", "cases": cases["cases"]}, "rotation.json")
    failures: list[str] = []
    if len(results) != len(cases["cases"]):
        failures.append(f"harness returned {len(results)} result(s) for {len(cases['cases'])} case(s)")
    for case, got in zip(cases["cases"], results):
        want = case.get("app", case["expect"])
        if got.get("result") != want:
            failures.append(f"{case['name']}: expected {want}, application gave {got.get('result')}")
        elif case.get("freshness") and got.get("freshness") != case["freshness"]:
            failures.append(f"{case['name']}: freshness expected {case['freshness']}, application gave {got.get('freshness')}")
    summary = {"cases": len(cases["cases"]), "accepted": sum(1 for r in results if r.get("result") == "accept"),
               "cases_sha256": _sha256(cases_path),
               "results_sha256": hashlib.sha256(json.dumps(results, sort_keys=True).encode()).hexdigest()}
    return commit, summary, failures


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--engine-checkout", type=Path, required=True, help="Astraive/asciiwall checkout at the pinned commit")
    parser.add_argument("--work-dir", type=Path, default=ROOT / "target" / "app-conformance",
                        help="scratch directory for the harness build (default: target/app-conformance)")
    parser.add_argument("--receipt", type=Path, help="write a JSON evidence record of the run")
    parser.add_argument("--compatibility", action="store_true",
                        help="LIB-005: check the pin's registry and replay the compatibility corpus (any matrix pin)")
    parser.add_argument("--rotation", type=Path, metavar="CASES",
                        help="LREL-003: replay a trust-root drill case file through ascii_library::trust_root")
    args = parser.parse_args(argv)
    if args.rotation:
        try:
            commit, summary, failures = rotation_run(args.engine_checkout, args.work_dir, args.rotation)
        except ConformanceError as exc:
            print(f"FAIL {exc}", file=sys.stderr)
            return 1
        for failure in failures:
            print(f"MISMATCH {failure}", file=sys.stderr)
        if args.receipt:
            receipt = {"receipt_version": 1, "kind": "library-app-rotation-conformance",
                       "engine": {"repository": "Astraive/asciiwall", "commit": commit, "crate": "ascii-library",
                                  "entry_points": ["TrustRoot::load_pinned", "TrustRoot::verify_rotation",
                                                   "verify_catalog_with_root"]},
                       "inputs": {path: _sha256(ROOT / path) for path in (
                           "scripts/trust-root.py", "tests/app-conformance/src/rotation.rs")},
                       **summary, "mismatches": failures, "result": "pass" if not failures else "fail"}
            args.receipt.write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8", newline="\n")
        if failures:
            print(f"FAIL: {len(failures)} rotation mismatch(es) at {commit[:12]}.", file=sys.stderr)
            return 1
        print(f"PASS: ascii_library::trust_root at {commit[:12]} agrees with {summary['cases']} drill case(s).")
        return 0
    if args.compatibility:
        try:
            commit, summary, failures = compatibility_run(args.engine_checkout, args.work_dir)
        except ConformanceError as exc:
            print(f"FAIL {exc}", file=sys.stderr)
            return 1
        for failure in failures:
            print(f"MISMATCH {failure}", file=sys.stderr)
        if args.receipt:
            receipt = {"receipt_version": 1, "kind": "library-app-compatibility-conformance",
                       "engine": {"repository": "Astraive/asciiwall", "commit": commit, "crate": "ascii-package",
                                  "entry_point": "ascii_package::evaluate_compatibility"},
                       "inputs": {path: _sha256(ROOT / path) for path in (
                           "schemas/compatibility-matrix.json", "tests/catalog-fixtures/compatibility/cases.json",
                           "tests/app-conformance/src/compat.rs")},
                       **summary, "mismatches": failures, "result": "pass" if not failures else "fail"}
            args.receipt.write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
        if failures:
            print(f"FAIL: {len(failures)} compatibility mismatch(es) at {commit[:12]}.", file=sys.stderr)
            return 1
        print(f"PASS: ascii_package::evaluate_compatibility at {commit[:12]} ({summary['pin']}) agrees with "
              f"{summary['cases']} library case evaluation(s) and the recorded registry.")
        return 0
    try:
        commit = check_checkout(args.engine_checkout)
        harness_input, expected = collect_cases()
        args.work_dir.mkdir(parents=True, exist_ok=True)
        binary = build_harness(args.engine_checkout, args.work_dir)
        cases_path = args.work_dir / "cases.json"
        cases_path.write_text(json.dumps(harness_input), encoding="utf-8")
        done = subprocess.run([str(binary), str(cases_path)], capture_output=True, text=True, timeout=600)
        if done.returncode != 0:
            raise ConformanceError("E-HARNESS-RUN", done.stderr.strip()[-2000:])
        results = json.loads(done.stdout)
    except ConformanceError as exc:
        print(f"FAIL {exc}", file=sys.stderr)
        return 1
    failures = compare(results, harness_input["cases"], expected)
    for failure in failures:
        print(f"MISMATCH {failure}", file=sys.stderr)
    counts: dict[str, int] = {}
    for case in harness_input["cases"]:
        group = case["name"].split("/", 1)[0]
        counts[group] = counts.get(group, 0) + 1
    if args.receipt:
        receipt = {
            "receipt_version": 1,
            "kind": "library-app-catalog-conformance",
            "engine": {"repository": "Astraive/asciiwall", "commit": commit, "crate": "ascii-library",
                       "entry_point": "ascii_library::verify_catalog"},
            "inputs": {
                path: _sha256(ROOT / path)
                for path in (
                    "tests/catalog-fixtures/signature/vectors.json",
                    "tests/catalog-fixtures/signature/trusted-keys.json",
                    "tests/catalog-fixtures/schema/cases.json",
                    "tests/catalog-fixtures/semantic/cases.json",
                    "tests/app-conformance/src/main.rs",
                )
            },
            "cases": counts,
            "mismatches": failures,
            "results_sha256": hashlib.sha256(done.stdout.encode("utf-8")).hexdigest(),
            "result": "pass" if not failures else "fail",
        }
        args.receipt.write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    if failures:
        print(f"FAIL: {len(failures)} mismatch(es) between the library fixtures and ascii-library at {commit[:12]}.",
              file=sys.stderr)
        return 1
    summary = ", ".join(f"{count} {group}" for group, count in sorted(counts.items()))
    print(f"PASS: ascii-library::verify_catalog at {commit[:12]} agrees with every library expectation ({summary}).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
