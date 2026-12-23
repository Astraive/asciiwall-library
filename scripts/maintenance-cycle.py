#!/usr/bin/env python3
"""Library maintenance cycles: engine pin refresh, recheck, deterministic rebuild, cycle record (LREL-006).

A maintenance cycle is a bounded, repeatable, offline pass over the whole library that ends in one
reviewable record under ``reviews/maintenance/`` (process: ``docs/maintenance-runbook.md``, policy:
``schemas/maintenance-policy.json``). It never invents a healthy result: every check that could not
run, every changed digest, every unavailable origin and every nondeterministic build becomes a
**blocked entry** with a stable code, the subject, the action that fixes it and the accountable role.

Commands::

    maintenance-cycle.py pin   --engine-checkout DIR --engine-bin EXE [--engine-bin EXE2 ...] [--write]
    maintenance-cycle.py run   --engine-checkout DIR --engine-bin EXE [--engine-bin EXE2 ...]
                               --previous-lock FILE --date YYYY-MM-DD --out RECORD
                               [--asset-cache DIR] [--previous-catalog FILE] [--refresh-receipts]
                               [--recipe SLUG ...]
    maintenance-cycle.py check                       # validate every committed cycle record (CI)

``pin`` compares the reviewed lock with a candidate engine checkout (``Astraive/asciiwall`` at any
clean commit): commits ahead and ancestry, schema bytes added, changed or removed, interface status,
and the executable digest of every independently built ``--engine-bin``, which must all be identical
(a reproducible build) or the pin is refused. ``--write`` rewrites ``schemas/engine-schema-lock.json``
for that commit; the reviewer still records the compatibility results in the lock's review block.

``run`` requires the checkout and every executable to equal the lock, then for every recipe:

1. the full draft-recipe gate (``check-recipe.py``), the rights ledger (``check-attribution.py``), the
   license text digests and approved license hosts, and for generated still sources a regeneration
   from their records (``generate-still-media.py``);
2. locked fetched inputs are looked up in ``--asset-cache`` only: a missing entry is
   ``E-ORIGIN-UNVERIFIED`` and a cached entry whose bytes differ from the lock is
   ``E-ASSET-DIGEST-CHANGED``. Nothing is downloaded, evicted or replaced;
3. the recipe is built twice from locked inputs in separate scratch directories (``build-library.py``
   ``build_one``: pack twice, validate, independent inspection) and its previews are rendered twice by
   the pinned engine. Different bytes are ``E-NONDETERMINISTIC``;
4. each preview's decoded pixels are compared with the committed receipt: unchanged pixels make the
   receipt eligible for refresh, changed pixels are ``needs-visual-decision`` and are never accepted
   here. ``--refresh-receipts`` regenerates a receipt (and re-binds a still-pending review record)
   only for unchanged recipes.

Dated metadata from ``schemas/maintenance-policy.json`` is evaluated as of ``--date``; an expired record
is renewed only when the cycle itself produced the evidence, otherwise it is blocked for a person.
The record names accountable roles and leaves every person as a ``TODO`` for the maintainer.
"""
from __future__ import annotations

import argparse
import copy
import datetime
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
POLICY_PATH = ROOT / "schemas" / "maintenance-policy.json"
LOCK_PATH = ROOT / "schemas" / "engine-schema-lock.json"
RECORDS = ROOT / "reviews" / "maintenance"
WALLPAPERS = ROOT / "wallpapers"
REVIEWS = ROOT / "reviews"
RECORD_NAME = re.compile(r"^cycle-(\d{4}-\d{2}-\d{2})(?:-([2-9]|[1-9]\d+))?\.json$")
RECORD_ID = re.compile(r"^cycle-(\d{4}-\d{2}-\d{2})(?:-([2-9]|[1-9]\d+))?$")


def record_order(name: str) -> tuple[str, int]:
    """Sort key of a record file or id: its date, then its same-day sequence (the first cycle of a day has
    no suffix, a later one ``-2``, ``-3``, ... such as a pin refresh after an earlier cycle that day)."""
    match = RECORD_NAME.fullmatch(name) or RECORD_ID.fullmatch(name.removesuffix(".json"))
    return (match.group(1), int(match.group(2) or 1)) if match else ("", 0)
COMMIT = re.compile(r"^[0-9a-f]{40}$")
SHA256 = re.compile(r"^[0-9a-f]{64}$")
MAX_RECORD_BYTES = 4 * 1024 * 1024
TODO = "TODO: the maintainer names the accountable person; nothing is assumed"
TARGET = "x86_64-pc-windows-msvc"

DISPOSITIONS = ("receipt-unchanged", "receipt-refresh-pending", "receipt-refreshed", "needs-visual-decision", "blocked")
HEALTHY = ("receipt-unchanged", "receipt-refresh-pending", "receipt-refreshed")
BLOCK_CODES = {
    "E-PIN-MISMATCH", "E-PIN-REGRESSION", "E-ENGINE-NOT-REPRODUCIBLE", "E-RECIPE-GATE", "E-RIGHTS",
    "E-LICENSE-TEXT", "E-STILL-SOURCE", "E-ORIGIN-UNVERIFIED", "E-ASSET-DIGEST-CHANGED", "E-ASSET-LOCK",
    "E-NONDETERMINISTIC", "E-BUILD-REFUSED", "E-RENDER", "E-UNSUPPORTED-ENGINE", "E-VISUAL-DECISION",
    "E-METADATA-EXPIRED", "E-REVIEW-REBIND", "E-ROLE-UNASSIGNED", "E-VERSION-BYTES-CHANGED",
}


class CycleError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"{code} {message}")
        self.code = code


def _load(filename: str):
    name = filename.removesuffix(".py").replace("-", "_")
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / filename)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_path(path: Path) -> tuple[str, int]:
    digest, size = hashlib.sha256(), 0
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
            size += len(chunk)
    return digest.hexdigest(), size


def strict_json(raw: bytes, label: str) -> object:
    def pairs(items: list[tuple[str, object]]) -> dict:
        seen: dict[str, object] = {}
        for key, value in items:
            if key in seen:
                raise CycleError("E-JSON", f"{label}: duplicate key {key!r}")
            seen[key] = value
        return seen

    def reject(constant: str) -> object:
        raise CycleError("E-JSON", f"{label}: {constant} is not JSON")

    try:
        return json.loads(raw.decode("utf-8"), object_pairs_hook=pairs, parse_constant=reject)
    except (UnicodeError, ValueError) as exc:
        raise CycleError("E-JSON", f"{label}: {exc}") from None


def read_json(path: Path, limit: int = MAX_RECORD_BYTES) -> object:
    try:
        size = path.stat().st_size
    except OSError as exc:
        raise CycleError("E-JSON", f"{path.name}: {exc}") from None
    if size > limit:
        raise CycleError("E-JSON", f"{path.name}: exceeds {limit} bytes")
    return strict_json(path.read_bytes(), path.name)


def parse_date(text: object, label: str) -> datetime.date:
    if not isinstance(text, str):
        raise CycleError("E-DATE", f"{label}: a date string is required")
    try:
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
            return datetime.date.fromisoformat(text)
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z", text):
            return datetime.datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ").date()
    except ValueError:
        pass
    raise CycleError("E-DATE", f"{label}: {text!r} is not YYYY-MM-DD or a UTC instant")


def write_json(path: Path, value: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8", newline="\n")


# --------------------------------------------------------------------------------------------------
# policy

POLICY_KEYS = {"policy_version", "description", "cycle_cadence_days", "expiry_warning_days", "roles", "metadata"}
ROLE_KEYS = {"id", "responsibility"}
META_KEYS = {"id", "path", "field", "kind", "limit_days", "role", "renewal", "renews_with", "action"}


def load_policy(path: Path = POLICY_PATH) -> dict:
    policy = read_json(path)
    errors = policy_errors(policy)
    if errors:
        raise CycleError("E-POLICY", "; ".join(errors[:6]))
    return policy


def policy_errors(policy: object) -> list[str]:
    if not isinstance(policy, dict) or set(policy) != POLICY_KEYS:
        return [f"policy must be an object with exactly {sorted(POLICY_KEYS)}"]
    errors: list[str] = []
    if policy["policy_version"] != 1:
        errors.append("policy_version must be 1")
    for key in ("cycle_cadence_days", "expiry_warning_days"):
        if not isinstance(policy[key], int) or isinstance(policy[key], bool) or not 1 <= policy[key] <= 400:
            errors.append(f"{key} must be an integer in 1..400")
    roles = policy["roles"]
    ids: list[str] = []
    if not isinstance(roles, list) or not roles:
        errors.append("roles must be a non-empty list")
        roles = []
    for index, role in enumerate(roles):
        if not isinstance(role, dict) or set(role) != ROLE_KEYS:
            errors.append(f"roles[{index}] must have exactly {sorted(ROLE_KEYS)}")
        elif not re.fullmatch(r"[a-z][a-z0-9-]*", str(role["id"])) or not str(role["responsibility"]).strip():
            errors.append(f"roles[{index}] needs a kebab-case id and a responsibility")
        else:
            ids.append(role["id"])
    if len(set(ids)) != len(ids):
        errors.append("role ids must be unique")
    meta = policy["metadata"]
    if not isinstance(meta, list):
        return [*errors, "metadata must be a list"]
    seen: set[str] = set()
    for index, item in enumerate(meta):
        where = f"metadata[{index}]"
        if not isinstance(item, dict) or set(item) != META_KEYS:
            errors.append(f"{where} must have exactly {sorted(META_KEYS)}")
            continue
        if item["id"] in seen:
            errors.append(f"{where}: duplicate id {item['id']!r}")
        seen.add(str(item["id"]))
        path = item["path"]
        if not isinstance(path, str) or path.startswith("/") or ".." in path.split("/") or "\\" in path:
            errors.append(f"{where}.path must be a repository-relative path")
        if item["kind"] not in ("age", "expiry"):
            errors.append(f"{where}.kind must be age or expiry")
        if not isinstance(item["field"], list) or not item["field"] or not all(isinstance(p, str) for p in item["field"]):
            errors.append(f"{where}.field must be a non-empty key path")
        if not isinstance(item["limit_days"], int) or isinstance(item["limit_days"], bool) or item["limit_days"] < 0:
            errors.append(f"{where}.limit_days must be a non-negative integer")
        if item["role"] not in ids:
            errors.append(f"{where}.role must be one of {ids}")
        if item["renewal"] not in ("cycle", "human"):
            errors.append(f"{where}.renewal must be cycle or human")
        if (item["renewal"] == "cycle") != (item["renews_with"] in ("pin", "recipes")):
            errors.append(f"{where}: cycle renewal names renews_with pin or recipes; human renewal names none")
        if not isinstance(item["action"], str) or not item["action"].strip():
            errors.append(f"{where}.action must say what a person does")
    return errors


def accountable(policy: dict) -> list[dict]:
    return [{"role": role["id"], "responsibility": role["responsibility"], "person": None, "todo": TODO}
            for role in policy["roles"]]


# --------------------------------------------------------------------------------------------------
# pin comparison

def git(checkout: Path, *args: str, check: bool = True) -> str:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    done = subprocess.run(["git", "-C", str(checkout), *args], capture_output=True, text=True, env=env, timeout=300)
    if check and done.returncode != 0:
        raise CycleError("E-GIT", f"git {' '.join(args[:4])}: {done.stderr.strip()[:300]}")
    return done.stdout.strip() if done.returncode == 0 else ""


def schema_delta(previous: list[dict], current: list[dict]) -> dict[str, list[str]]:
    before = {item["id"]: item["sha256"] for item in previous}
    after = {item["id"]: item["sha256"] for item in current}
    return {
        "added": sorted(set(after) - set(before)),
        "removed": sorted(set(before) - set(after)),
        "changed": sorted(i for i in set(before) & set(after) if before[i] != after[i]),
        "unchanged": sorted(i for i in set(before) & set(after) if before[i] == after[i]),
    }


def lock_summary(lock: dict) -> dict:
    executable = next((e for e in lock["executables"] if e["target"] == TARGET), lock["executables"][0])
    return {"commit": lock["engine"]["commit"], "version": lock["engine"]["version"],
            "toolchain": lock["engine"]["toolchain"], "target": executable["target"],
            "executable_sha256": executable["sha256"], "executable_size": executable["size"],
            "schemas": [{"id": s["id"], "sha256": s["sha256"]} for s in lock["schemas"]]}


def compare_pins(previous: dict, current: dict, *, checkout: Path | None, builds: list[tuple[str, int]]) -> tuple[dict, list[dict]]:
    """The pin section of a cycle record plus the blocked entries it implies."""
    blocked: list[dict] = []
    delta = schema_delta(previous["schemas"], current["schemas"])
    ahead: int | None = None
    ancestor: bool | None = None
    if previous["engine"]["commit"] == current["engine"]["commit"]:
        ahead, ancestor = 0, True
    elif checkout is not None:
        old, new = previous["engine"]["commit"], current["engine"]["commit"]
        known = subprocess.run(["git", "-C", str(checkout), "cat-file", "-e", f"{old}^{{commit}}"], capture_output=True)
        if known.returncode == 0:
            ahead = int(git(checkout, "rev-list", "--count", f"{old}..{new}"))
            ancestor = subprocess.run(["git", "-C", str(checkout), "merge-base", "--is-ancestor", old, new],
                                      capture_output=True).returncode == 0
    if ancestor is False:
        blocked.append({"code": "E-PIN-REGRESSION", "subject": "engine pin", "role": "pin-steward",
                        "action": "the previous pin is not an ancestor of the new pin; review the history before adopting it"})
    for schema in delta["removed"]:
        blocked.append({"code": "E-PIN-REGRESSION", "subject": f"schema {schema}", "role": "pin-steward",
                        "action": "the new engine no longer ships a schema the library may still declare; keep the previous pin"})
    for schema in delta["changed"]:
        blocked.append({"code": "E-PIN-REGRESSION", "subject": f"schema {schema}", "role": "pin-steward",
                        "action": "a published schema version changed bytes; schema versions are immutable, keep the previous pin"})
    old_interfaces = {i["command"]: i["status"] for i in previous["interfaces"]}
    interface_changes = []
    order = ("not-implemented", "implemented", "conformant")
    for item in current["interfaces"]:
        before = old_interfaces.get(item["command"])
        if before != item["status"]:
            interface_changes.append({"command": item["command"], "before": before, "after": item["status"]})
            if before in order and item["status"] in order and order.index(item["status"]) < order.index(before):
                blocked.append({"code": "E-PIN-REGRESSION", "subject": f"interface {item['command']}", "role": "pin-steward",
                                "action": f"interface status regressed from {before} to {item['status']}"})
    digests = sorted({sha for sha, _ in builds})
    reproducible = len(builds) >= 2 and len(digests) == 1
    if len(builds) < 2:
        blocked.append({"code": "E-ENGINE-NOT-REPRODUCIBLE", "subject": "pinned executable", "role": "pin-steward",
                        "action": "supply at least two independently built executables (separate target directories) so reproducibility is proven"})
    elif not reproducible:
        blocked.append({"code": "E-ENGINE-NOT-REPRODUCIBLE", "subject": "pinned executable", "role": "pin-steward",
                        "action": f"independent builds produced {len(digests)} different digests; do not pin an irreproducible build"})
    exe = lock_summary(current)
    if builds and any(sha != exe["executable_sha256"] for sha, _ in builds):
        blocked.append({"code": "E-PIN-MISMATCH", "subject": "pinned executable", "role": "pin-steward",
                        "action": "a supplied executable does not match the digest in the lock"})
    section = {
        "previous": lock_summary(previous), "current": exe,
        "engine_commits_ahead": ahead, "previous_is_ancestor": ancestor,
        "schemas": delta, "interface_changes": interface_changes,
        "executable_builds": [{"sha256": sha, "size": size} for sha, size in builds],
        "executable_reproducible": reproducible,
    }
    return section, blocked


def pin_lock(checkout: Path, builds: list[tuple[str, int]], reviewed: dict, target: str = TARGET) -> dict:
    """The lock for ``checkout``'s commit: the reviewed lock's shape with the new commit, schema digests
    and reproducible executable digest. Interfaces and the review block are carried over for a person
    to re-review; they are not claimed fresh here."""
    if {sha for sha, _ in builds} != {builds[0][0]} or len(builds) < 2:
        raise CycleError("E-ENGINE-NOT-REPRODUCIBLE", "two or more independently built executables must share one digest")
    if git(checkout, "status", "--porcelain", "--untracked-files=no"):
        raise CycleError("E-PIN-MISMATCH", "the engine checkout has modified tracked files")
    commit = git(checkout, "rev-parse", "HEAD")
    lock = {key: copy.deepcopy(value) for key, value in reviewed.items() if not key.startswith("_")}
    lock["engine"]["commit"] = commit
    version = None
    in_section = False
    for line in (checkout / "Cargo.toml").read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if stripped.startswith("["):
            in_section = stripped == "[workspace.package]"
        elif in_section and stripped.startswith("version"):
            version = stripped.split("=", 1)[1].strip().strip('"')
    if version:
        lock["engine"]["version"] = version
    toolchain = re.search(r'channel\s*=\s*"([^"]+)"', (checkout / "rust-toolchain.toml").read_text(encoding="utf-8"))
    if toolchain:
        lock["engine"]["toolchain"] = toolchain.group(1)
    schemas = []
    for path in sorted((checkout / "crates" / "ascii-package" / "schemas").glob("*.json")):
        if not re.fullmatch(r"(manifest|scene)-\d+\.\d+\.json", path.name):
            continue
        rel = path.relative_to(checkout).as_posix()
        data = path.read_bytes()
        schemas.append({"id": path.stem, "path": rel, "sha256": sha256_bytes(data), "size": len(data),
                        "git_blob": git(checkout, "rev-parse", f"HEAD:{rel}")})
    lock["schemas"] = schemas
    for entry in lock["executables"]:
        entry["build"]["toolchain"] = lock["engine"]["toolchain"]
        if entry["target"] == target:
            entry["sha256"], entry["size"] = builds[0]
    return lock


# --------------------------------------------------------------------------------------------------
# metadata

def get_path(document: object, keys: list[str]) -> object:
    for key in keys:
        if not isinstance(document, dict) or key not in document:
            raise CycleError("E-METADATA-FIELD", f"missing field {'.'.join(keys)}")
        document = document[key]
    return document


def review_metadata(policy: dict, as_of: datetime.date, root: Path = ROOT) -> dict:
    """State of every dated record in the policy: current, due-soon or expired."""
    items = []
    for item in policy["metadata"]:
        path = root / item["path"]
        entry = {"id": item["id"], "path": item["path"], "kind": item["kind"], "role": item["role"],
                 "renewal": item["renewal"], "renews_with": item["renews_with"], "limit_days": item["limit_days"]}
        try:
            when = parse_date(get_path(read_json(path), item["field"]), item["path"])
        except CycleError as exc:
            entry.update({"date": None, "days": None, "state": "unreadable", "detail": str(exc)})
            items.append(entry)
            continue
        entry["date"] = when.isoformat()
        if item["kind"] == "age":
            days = (as_of - when).days
            due = days - item["limit_days"]
            entry["days"] = days
            entry["state"] = "expired" if due > 0 else ("due-soon" if -due <= policy["expiry_warning_days"] else "current")
        else:
            days = (when - as_of).days
            entry["days"] = days
            entry["state"] = "expired" if days < 0 else ("due-soon" if days <= policy["expiry_warning_days"] else "current")
        items.append(entry)
    return {"as_of": as_of.isoformat(), "items": items}


def previous_cycle(as_of: datetime.date, root: Path = ROOT, sequence: int = 1) -> dict | None:
    best: tuple[tuple[str, int], dict] | None = None
    directory = root / "reviews" / "maintenance"
    for path in sorted(directory.glob("cycle-*.json")) if directory.is_dir() else []:
        try:
            record = read_json(path)
            when = parse_date(record["date"], path.name)
        except (CycleError, KeyError, TypeError):
            continue
        order = record_order(path.name)
        if order < (as_of.isoformat(), sequence) and (best is None or order > best[0]):
            best = (order, {"id": record.get("id"), "date": when.isoformat(), "path": path.relative_to(root).as_posix()})
    return best[1] if best else None


def settle_metadata(review: dict, phases: dict[str, bool], policy: dict, as_of: datetime.date, previous: dict | None) -> tuple[dict, list[dict]]:
    """Applies the renewal rules: a record the cycle itself re-evidenced is renewed, anything else that
    expired is a blocked entry for its role. Due-soon records are listed, never silently extended."""
    blocked: list[dict] = []
    renewed: list[str] = []
    for entry in review["items"]:
        if entry["state"] == "unreadable":
            blocked.append({"code": "E-METADATA-EXPIRED", "subject": entry["path"], "role": entry["role"],
                            "action": f"the tracked record is unreadable: {entry['detail']}"})
        elif entry["state"] == "expired":
            if entry["renewal"] == "cycle" and phases.get(entry["renews_with"]):
                entry["state"] = "renewed"
                entry["renewed_by"] = f"cycle {as_of.isoformat()} ({entry['renews_with']} phase passed)"
                renewed.append(entry["id"])
            else:
                action = next(i["action"] for i in policy["metadata"] if i["id"] == entry["id"])
                blocked.append({"code": "E-METADATA-EXPIRED", "subject": entry["path"], "role": entry["role"], "action": action})
    cadence = {"id": "maintenance-cycle", "role": "pin-steward", "limit_days": policy["cycle_cadence_days"]}
    if previous is None:
        cadence.update({"previous": None, "state": "initial", "detail": "no earlier cycle record exists"})
    else:
        age = (as_of - parse_date(previous["date"], "previous cycle")).days
        cadence.update({"previous": previous["id"], "days_since": age,
                        "state": "overdue" if age > policy["cycle_cadence_days"] else "on-time"})
    review["cadence"] = cadence
    review["renewed"] = renewed
    review["due_soon"] = [e["id"] for e in review["items"] if e["state"] == "due-soon"]
    return review, blocked


# --------------------------------------------------------------------------------------------------
# catalog sequence decision

def catalog_decision(previous_catalog: Path | None, as_of: datetime.date, holds: int) -> dict:
    """The next-sequence decision. Published catalogs are immutable release assets: a repair is always a
    new catalog with a strictly higher sequence, never an edit."""
    if previous_catalog is None:
        return {"previous_sequence": None, "next_sequence": 1, "previous_state": "none-published",
                "decision": "hold" if holds else "none-needed",
                "reason": "no signed catalog has been published (the first release needs the maintainer decisions in "
                          "docs/release-runbook.md); sequence 1 is the next sequence at first publication"
                          + ("; open blocked entries must be resolved before it" if holds else "")}
    document = read_json(previous_catalog)
    sequence = document.get("sequence") if isinstance(document, dict) else None
    if not isinstance(sequence, int) or isinstance(sequence, bool) or sequence < 1:
        raise CycleError("E-CATALOG", f"{previous_catalog.name}: no valid sequence")
    expires = parse_date(document.get("expires_at"), "catalog expires_at")
    state = "expired" if expires < as_of else ("due-soon" if (expires - as_of).days <= 30 else "valid")
    needs = holds or state != "valid"
    return {"previous_sequence": sequence, "next_sequence": sequence + 1, "previous_state": state,
            "previous_expires_at": document.get("expires_at"),
            "decision": "publish-next" if needs else "none-needed",
            "reason": "repairs and renewals are published as a new catalog with the next sequence and new immutable "
                      "package versions; the retained sequence stays available for rollback through the trust root"}


# --------------------------------------------------------------------------------------------------
# recipe checks

def block(code: str, subject: str, action: str, role: str) -> dict:
    return {"code": code, "subject": subject, "action": action, "role": role}


def rights_checks(recipe: Path) -> tuple[dict, list[dict]]:
    """Rights ledger, license texts and approved license hosts: all offline and local."""
    attribution = _load("check-attribution.py")
    blocked: list[dict] = []
    findings = [str(item) for item in attribution.ledger_findings(recipe)]
    for finding in findings:
        blocked.append(block("E-RIGHTS", recipe.name, finding, "rights-reviewer"))
    ledger = read_json(recipe / "rights.json") if (recipe / "rights.json").is_file() else {}
    texts, hosts = [], set()
    for record in ledger.get("assets", []) if isinstance(ledger, dict) else []:
        for key in ("license_url", "license_text_url"):
            url = record.get(key) if isinstance(record, dict) else None
            if isinstance(url, str):
                hosts.add(url.split("/")[2] if url.startswith("https://") else "invalid")
    text_files = sorted(p for p in (recipe / "licenses").glob("*.txt")) if (recipe / "licenses").is_dir() else []
    for path in text_files:
        digest, size = sha256_path(path)
        texts.append({"path": path.relative_to(recipe).as_posix(), "sha256": digest, "size": size})
    if not text_files:
        blocked.append(block("E-LICENSE-TEXT", recipe.name, "no committed license text; add the full text under licenses/", "rights-reviewer"))
    approved = {"creativecommons.org"}
    stray = sorted(h for h in hosts if h not in approved)
    for host in stray:
        blocked.append(block("E-LICENSE-TEXT", recipe.name, f"license link host {host!r} is not an approved license host",
                             "rights-reviewer"))
    return {"ledger_findings": len(findings), "license_texts": texts, "license_link_hosts": sorted(hosts),
            "license_link_liveness": "not-checked: the cycle is offline; the committed license text is the evidence"}, blocked


def asset_checks(recipe: Path, cache: Path | None) -> tuple[dict, list[dict], bool]:
    """Locked fetched inputs against a local cache only. Returns (facts, blocked, buildable)."""
    resolver = _load("resolve-assets.py")
    blocked: list[dict] = []
    try:
        records = resolver.parse_lock(recipe, resolver.load_policy())
        resolver.check_rights(recipe, records)
    except resolver.ResolveError as exc:
        blocked.append(block("E-ASSET-LOCK", recipe.name, f"{exc.message} (action: {exc.action})", "rights-reviewer"))
        return {"locked_inputs": None, "checked": []}, blocked, False
    checked = []
    for record in records:
        entry = {"path": record.path, "sha256": record.sha256, "size": record.size, "origin": record.url}
        found = resolver.cache_path(cache, record.sha256) if cache is not None else None
        if found is None or not found.is_file():
            entry["state"] = "origin-unverified"
            blocked.append(block("E-ORIGIN-UNVERIFIED", f"{recipe.name}/{record.path}",
                                 "the cycle is offline and the locked bytes are not in the asset cache; run "
                                 "scripts/resolve-assets.py on a networked maintainer machine, or restore the origin and "
                                 "rerun. Nothing was downloaded or replaced", "rights-reviewer"))
        elif resolver._hash_file(found, record.max_bytes) != (record.sha256, record.size):
            entry["state"] = "digest-changed"
            blocked.append(block("E-ASSET-DIGEST-CHANGED", f"{recipe.name}/{record.path}",
                                 "the cached bytes differ from the locked digest; treat as a changed upstream, do not relock "
                                 "without a new rights review and a new recipe version", "rights-reviewer"))
        else:
            entry["state"] = "verified-from-cache"
        checked.append(entry)
    return {"locked_inputs": len(records), "checked": checked}, blocked, not blocked


class _OfflineTransport:
    def open(self, url: str, timeout: float):  # noqa: ANN201
        resolver = _load("resolve-assets.py")
        raise resolver.ResolveError("E-ORIGIN-UNVERIFIED", url, "offline cycle", "restore the cache")


class _OfflineResolve:
    """Replaces ``build_library.resolve_inputs`` for one build: cache hits only, never the network."""

    def __init__(self, build_library) -> None:  # noqa: ANN001
        self.build_library = build_library
        self.original = build_library.resolve_inputs

    def __enter__(self):  # noqa: ANN204
        resolver = _load("resolve-assets.py")
        build_library = self.build_library

        def offline(recipe: Path, staging: Path, cache: Path):  # noqa: ANN202
            try:
                receipt = resolver.resolve(recipe, staging, cache, resolver.load_policy(), _OfflineTransport())
            except resolver.ResolveError as exc:
                raise build_library.BuildRefused([build_library.Finding(exc.code, exc.asset or recipe.name, str(exc))]) from exc
            return {item["path"]: staging / item["path"] for item in receipt["assets"]}, receipt

        build_library.resolve_inputs = offline
        return self

    def __exit__(self, *exc: object) -> None:
        self.build_library.resolve_inputs = self.original


def package_twice(recipe: Path, engine, cache: Path) -> tuple[dict, list[dict]]:  # noqa: ANN001
    """Two complete builds in separate scratch directories; the receipts must be identical."""
    build_library = _load("build-library.py")
    receipts = []
    blocked: list[dict] = []
    with _OfflineResolve(build_library):
        for run in (1, 2):
            work = Path(tempfile.mkdtemp(prefix=f"asciiwall-cycle-{run}-"))
            try:
                receipts.append(build_library.build_one(recipe, engine, work, cache, False))
            except build_library.BuildRefused as exc:
                code = "E-NONDETERMINISTIC" if any(f.code == "E-NONDETERMINISTIC" for f in exc.findings) else "E-BUILD-REFUSED"
                blocked.append(block(code, recipe.name, f"run {run}: {exc}"[:600], "pin-steward"))
                return {"runs": run, "deterministic": None, "error": str(exc)[:600]}, blocked
            finally:
                shutil.rmtree(work, ignore_errors=True)
    first, second = receipts
    same = json.dumps(first, sort_keys=True) == json.dumps(second, sort_keys=True)
    digests = [r["artifact"]["sha256"] for r in receipts]
    if not same or digests[0] != digests[1]:
        blocked.append(block("E-NONDETERMINISTIC", recipe.name, f"two clean builds differ: {digests[0][:12]} vs {digests[1][:12]}",
                             "pin-steward"))
    return {"runs": 2, "deterministic": same and digests[0] == digests[1], "package_sha256": digests,
            "package_size": first["artifact"]["size"], "package_id": first["package"]["id"],
            "package_version": first["package"]["version"]}, blocked


_HARNESS: dict[Path, Path] = {}


def still_harness_exe(checkout: Path) -> Path:
    """The library still harness built once per cycle against the pinned checkout."""
    if checkout not in _HARNESS:
        _HARNESS[checkout] = _load("still-harness.py").build(checkout, checkout_commit(checkout))
    return _HARNESS[checkout]


def render_previews(recipe: Path, checkout: Path, exe: Path | None) -> list[tuple[dict, bytes, bytes]]:
    """Each preview rendered twice by the pinned engine: (record, first PNG, second PNG)."""
    refresh = _load("refresh-receipt.py")
    checker = _load("check-recipe.py")
    receipt = read_json(recipe / "engine-receipt.json")
    out = []
    if checker.source_kind(recipe) == "image":
        harness = _load("still-harness.py")
        harness_exe = still_harness_exe(checkout)
        meta = read_json(recipe / "recipe.json")
        manifest = read_json(recipe / "manifest-source.json")
        image = recipe / manifest["source"]["path"]
        settings = {preset["id"]: preset["settings"] for preset in meta["presets"]}
        for record in meta["previews"]:
            args = harness.flags(settings[record["preset"]], record["fit"])
            first, _ = harness.render(harness_exe, image, record["layout"], args)
            second, _ = harness.render(harness_exe, image, record["layout"], args)
            out.append((record, first, second))
    else:
        for record in refresh.preview_records(recipe, receipt):
            out.append((record, refresh.render(checkout, recipe, record), refresh.render(checkout, recipe, record)))
    return out


def preview_comparison(recipe: Path, renders: list[tuple[dict, bytes, bytes]]) -> tuple[list[dict], list[dict], bool, bool]:
    """(preview facts, blocked entries, any nondeterministic, any pixels changed)."""
    refresh = _load("refresh-receipt.py")
    receipt = read_json(recipe / "engine-receipt.json")
    recorded = {p["path"]: p for p in receipt["previews"]}
    facts, blocked = [], []
    nondeterministic = changed = False
    for record, first, second in renders:
        _, _, one = refresh.scanline_sha256(first)
        _, _, two = refresh.scanline_sha256(second)
        committed = recorded.get(record["path"], {}).get("scanline_sha256")
        fact = {"path": record["path"], "committed_scanline_sha256": committed, "render_1_scanline_sha256": one,
                "render_2_scanline_sha256": two, "deterministic": first == second and one == two,
                "pixels": "unchanged" if one == committed else "changed"}
        nondeterministic |= not fact["deterministic"]
        changed |= fact["pixels"] == "changed"
        facts.append(fact)
    if nondeterministic:
        blocked.append(block("E-NONDETERMINISTIC", recipe.name, "two renders by the pinned engine differ", "pin-steward"))
    if changed and not nondeterministic:
        paths = ", ".join(f["path"] for f in facts if f["pixels"] == "changed")
        blocked.append(block("E-VISUAL-DECISION", recipe.name,
                             f"the pinned engine renders different pixels for {paths}; a curator compares the new render "
                             "with the committed preview and decides (keep the old version pinned, publish a new recipe "
                             "version with the new render, or reject). The cycle never accepts changed pixels", "curator"))
    return facts, blocked, nondeterministic, changed


def check_engine_support(recipe: Path, lock_commit_registry: dict | None) -> list[dict]:
    """Scene version and required features against the pin's recorded registry (unsupported dependency check)."""
    if lock_commit_registry is None:
        return []
    compat = _load("check-compatibility.py")
    manifest, scene = compat.recipe_manifest(recipe)
    facts = compat.package_facts(manifest, scene, lock_commit_registry, fallback_validated=manifest.get("fallback") is not None)
    problems = []
    if facts.get("scene_valid") is False:
        problems.append(block("E-UNSUPPORTED-ENGINE", recipe.name,
                              "the pinned engine's scene validator rejects this recipe's scene version or nodes; keep the "
                              "previous pin or publish a migrated recipe version", "curator"))
    return problems


def rebind_review(slug: str, root: Path = ROOT) -> dict | None:
    """After a receipt refresh: a still-pending review record follows the receipt. Returns a blocked entry
    when an approved or rejected record would no longer match (a human re-review is required)."""
    reviews = _load("check-reviews.py")
    facts = reviews.recipe_facts(root / "wallpapers" / slug)
    path = root / "reviews" / slug / f"{facts['version']}.json"
    if not path.is_file():
        return None
    record = read_json(path)
    if record.get("source", {}).get("engine_receipt_sha256") == facts["receipt_sha256"]:
        return None
    if record.get("status") != "pending":
        return block("E-REVIEW-REBIND", f"{slug} {facts['version']}",
                     "the receipt changed under an approved or decided review record; the reviewer re-reviews against "
                     "the new receipt", "curator")
    record["source"] = {"engine_receipt_sha256": facts["receipt_sha256"], "engine_commit": facts["engine_commit"]}
    write_json(path, record)
    return None


def package_history(slug: str, rebuild: dict, previous: dict[str, str] | None, published: dict[tuple[str, str], str]) -> tuple[dict, list[dict]]:
    """How the rebuilt package bytes relate to the last candidate digest and to anything already published.
    A published (id, version) must never change bytes: a different digest there is blocked, a new version is the fix."""
    facts: dict = {}
    blocked: list[dict] = []
    digest = (rebuild.get("package_sha256") or [None])[0]
    if digest is None:
        return facts, blocked
    before = (previous or {}).get(slug)
    facts["package_sha256_previous_candidate"] = before
    facts["package_bytes_vs_previous_candidate"] = "unknown" if before is None else ("unchanged" if before == digest else "changed")
    key = (rebuild.get("package_id"), rebuild.get("package_version"))
    shipped = published.get(key)
    facts["published_digest"] = shipped
    if shipped is not None and shipped != digest:
        blocked.append(block("E-VERSION-BYTES-CHANGED", slug,
                             f"{key[0]} {key[1]} is published with digest {shipped[:12]} but now builds to {digest[:12]}; a published "
                             "version never changes: publish the migrated recipe as a new version and a higher catalog sequence",
                             "release-manager"))
    return facts, blocked


def cycle_recipe(recipe: Path, *, checkout: Path, engine, exe: Path, cache: Path | None, registry: dict | None,
                 refresh: bool, scratch: Path, previous_packages: dict[str, str] | None = None,
                 published: dict[tuple[str, str], str] | None = None) -> dict:
    checker = _load("check-recipe.py")
    entry: dict = {"slug": recipe.name, "source_kind": checker.source_kind(recipe), "blocked": []}
    manifest = read_json(recipe / "manifest-source.json")
    entry["version"] = manifest["version"]
    before = read_json(recipe / "engine-receipt.json")
    entry["receipt_commit_before"] = before["engine"]["commit"]
    gate = checker.check_recipe(recipe)
    entry["recipe_gate"] = {"result": "pass" if not gate else "fail", "errors": gate[:5]}
    if gate:
        entry["blocked"].append(block("E-RECIPE-GATE", recipe.name, "; ".join(gate[:3])[:600], "curator"))
    entry["rights"], rights_blocked = rights_checks(recipe)
    entry["blocked"] += rights_blocked
    if entry["source_kind"] == "image":
        media = _load("generate-still-media.py")
        findings = media.check(recipe)
        entry["still_source"] = {"regenerated_from_record": not findings, "findings": findings[:5]}
        entry["blocked"] += [block("E-STILL-SOURCE", recipe.name, finding, "curator") for finding in findings]
    entry["assets"], asset_blocked, buildable = asset_checks(recipe, cache)
    entry["blocked"] += asset_blocked
    entry["engine_support"] = "supported"
    support = check_engine_support(recipe, registry)
    if support:
        entry["engine_support"] = "unsupported"
        entry["blocked"] += support
    if buildable and not gate:
        try:
            entry["rebuild"], rebuild_blocked = package_twice(recipe, engine, scratch / "cache")
            entry["blocked"] += rebuild_blocked
            history, history_blocked = package_history(recipe.name, entry["rebuild"], previous_packages, published or {})
            entry["package_history"] = history
            entry["blocked"] += history_blocked
        except Exception as exc:  # noqa: BLE001 - an unexpected tool failure is a blocked entry, never a pass
            entry["rebuild"] = {"runs": 0, "deterministic": None, "error": str(exc)[:600]}
            entry["blocked"].append(block("E-BUILD-REFUSED", recipe.name, str(exc)[:600], "pin-steward"))
        try:
            renders = render_previews(recipe, checkout, exe)
            entry["previews"], preview_blocked, nondeterministic, changed = preview_comparison(recipe, renders)
            entry["blocked"] += preview_blocked
        except Exception as exc:  # noqa: BLE001
            entry["previews"] = []
            entry["blocked"].append(block("E-RENDER", recipe.name, str(exc)[:600], "pin-steward"))
            nondeterministic, changed = False, False
    else:
        entry["rebuild"] = {"runs": 0, "deterministic": None, "skipped": "an earlier check blocked this recipe"}
        entry["previews"] = []
        nondeterministic = changed = False
    codes = {b["code"] for b in entry["blocked"]}
    if "E-VISUAL-DECISION" in codes and codes <= {"E-VISUAL-DECISION"}:
        entry["disposition"] = "needs-visual-decision"
    elif entry["blocked"]:
        entry["disposition"] = "blocked"
    elif entry["receipt_commit_before"] == checkout_commit(checkout):
        entry["disposition"] = "receipt-unchanged"
    else:
        entry["disposition"] = "receipt-refresh-pending"
    entry["refresh_eligible"] = not entry["blocked"] and entry["receipt_commit_before"] != checkout_commit(checkout)
    if refresh and entry["refresh_eligible"]:
        entry["receipt"] = refresh_receipt(recipe, checkout, exe)
        entry["disposition"] = "receipt-refreshed"
        rebind = rebind_review(recipe.name)
        if rebind:
            entry["blocked"].append(rebind)
            entry["disposition"] = "blocked"
    return entry


def checkout_commit(checkout: Path) -> str:
    return git(checkout, "rev-parse", "HEAD")


def refresh_receipt(recipe: Path, checkout: Path, exe: Path) -> dict:
    """The standard receipt refresh, with pixel changes refused (``update_previews`` stays False)."""
    refresh = _load("refresh-receipt.py")
    checker = _load("check-recipe.py")
    if checker.source_kind(recipe) == "image":
        receipt = refresh.refresh_image(recipe, checkout, exe, False)
    else:
        receipt = refresh.refresh(recipe, checkout, False)
    (recipe / "engine-receipt.json").write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8", newline="\n")
    errors = checker.check_recipe(recipe)
    if errors:
        raise CycleError("E-RECIPE-GATE", f"{recipe.name}: the refreshed receipt fails check-recipe: {errors[0]}")
    return {"commit": receipt["engine"]["commit"], "sha256": sha256_bytes((recipe / "engine-receipt.json").read_bytes()),
            "previews": len(receipt["previews"]), "files": len(receipt["files"])}


# --------------------------------------------------------------------------------------------------
# the cycle

def published_identities(catalog: Path | None) -> dict[tuple[str, str], str]:
    if catalog is None:
        return {}
    document = read_json(catalog)
    entries = document.get("entries") if isinstance(document, dict) else None
    if not isinstance(entries, list):
        raise CycleError("E-CATALOG", f"{catalog.name}: no entries")
    return {(e["id"], e["version"]): e["package"]["sha256"] for e in entries
            if isinstance(e, dict) and isinstance(e.get("package"), dict) and "sha256" in e["package"]}


def run_cycle(*, checkout: Path, builds: list[Path], previous_lock: Path, as_of: datetime.date, cache: Path | None,
              previous_catalog: Path | None, refresh: bool, slugs: list[str] | None, policy: dict,
              previous_packages: dict[str, str] | None = None, sequence: int = 1) -> dict:
    conformance = _load("app-conformance.py")
    build_library = _load("build-library.py")
    verify = _load("verify-engine.py")
    try:
        commit = conformance.check_checkout(checkout)
    except conformance.ConformanceError as exc:
        raise CycleError("E-PIN-MISMATCH", str(exc)) from None
    lock = verify.load_lock()
    previous = verify.load_lock(previous_lock)
    digests = [sha256_path(path) for path in builds]
    pin, blocked = compare_pins(previous, lock, checkout=checkout, builds=digests)
    try:
        engine = build_library.open_engine(builds[0].resolve(), build_library.LOCK_PATH)
    except build_library.BuildRefused as exc:
        raise CycleError("E-PIN-MISMATCH", f"the executable does not match the lock: {exc}") from None
    matrix = _load("check-compatibility.py").load_matrix()
    registry = next((p["registry"] for p in matrix["pins"] if p["commit"] == commit), None)
    recipes = sorted(p for p in WALLPAPERS.iterdir() if p.is_dir() and (not slugs or p.name in slugs))
    published = published_identities(previous_catalog)
    entries = []
    with tempfile.TemporaryDirectory(prefix="asciiwall-cycle-") as tmp:
        scratch = Path(tmp)
        (scratch / "cache").mkdir()
        if cache is not None:
            for source in cache.glob("*"):
                if source.is_dir():
                    shutil.copytree(source, scratch / "cache" / source.name, dirs_exist_ok=True)
        for recipe in recipes:
            print(f"cycle: {recipe.name}", file=sys.stderr)
            entries.append(cycle_recipe(recipe, checkout=checkout, engine=engine, exe=builds[0], cache=cache,
                                        registry=registry, refresh=refresh, scratch=scratch,
                                        previous_packages=previous_packages, published=published))
    for entry in entries:
        blocked += entry["blocked"]
    phases = {"pin": not any(b["subject"] in ("engine pin", "pinned executable") or b["code"] == "E-PIN-REGRESSION" for b in blocked),
              "recipes": all(e["disposition"] in HEALTHY for e in entries)}
    metadata, metadata_blocked = settle_metadata(review_metadata(policy, as_of), phases, policy, as_of,
                                                  previous_cycle(as_of, sequence=sequence))
    blocked += metadata_blocked
    holds = len(blocked)
    catalog = catalog_decision(previous_catalog, as_of, holds)
    people = accountable(policy)
    counts = {name: sum(1 for e in entries if e["disposition"] == name) for name in DISPOSITIONS}
    record = {
        "cycle_version": 1, "kind": "library-maintenance-cycle", "ticket": "LREL-006",
        "id": f"cycle-{as_of.isoformat()}" + (f"-{sequence}" if sequence > 1 else ""), "date": as_of.isoformat(),
        "environment": f"{platform.system()} {platform.release()} {platform.machine()}, Python {platform.python_version()}, "
                       f"engine toolchain {lock['engine']['toolchain']}, offline (no origin was contacted)",
        "status": "blocked" if blocked or any(p["person"] is None for p in people) else "complete",
        "accountable": people,
        "pin": pin,
        "recipes": entries,
        "metadata": metadata,
        "catalog": catalog,
        "blocked": blocked,
        "summary": {"recipes": len(entries), **{name.replace("-", "_"): counts[name] for name in DISPOSITIONS},
                    "blocked_entries": len(blocked), "roles_without_person": sum(1 for p in people if p["person"] is None)},
    }
    problems = record_errors(record, policy, lock=lock)
    if problems:
        raise CycleError("E-RECORD", f"the generated record is invalid: {problems[0]}")
    return record


# --------------------------------------------------------------------------------------------------
# record validation

RECORD_KEYS = {"cycle_version", "kind", "ticket", "id", "date", "environment", "status", "accountable", "pin",
               "recipes", "metadata", "catalog", "blocked", "summary"}
BLOCK_KEYS = {"code", "subject", "action", "role"}


def record_errors(record: object, policy: dict, *, lock: dict | None = None, latest: bool = False) -> list[str]:
    """Honesty rules of a cycle record. ``latest`` also binds the record to the committed lock."""
    if not isinstance(record, dict) or set(record) != RECORD_KEYS:
        return [f"record must be an object with exactly {sorted(RECORD_KEYS)}"]
    errors: list[str] = []
    if record["cycle_version"] != 1 or record["kind"] != "library-maintenance-cycle" or record["ticket"] != "LREL-006":
        errors.append("cycle_version 1, kind library-maintenance-cycle and ticket LREL-006 are required")
    try:
        when = parse_date(record["date"], "date")
        named = RECORD_ID.fullmatch(str(record["id"]))
        if not named or named.group(1) != when.isoformat():
            errors.append("id must be cycle-<date> or cycle-<date>-<n> for the n-th cycle of that day")
    except CycleError as exc:
        errors.append(str(exc))
    role_ids = [r["id"] for r in policy["roles"]]
    people = record["accountable"]
    if not isinstance(people, list) or [p.get("role") for p in people if isinstance(p, dict)] != role_ids:
        errors.append(f"accountable must list exactly the policy roles {role_ids} in order")
    else:
        for person in people:
            if set(person) != {"role", "responsibility", "person", "todo"}:
                errors.append(f"accountable {person.get('role')}: role, responsibility, person and todo only")
            elif person["person"] is None:
                if not str(person["todo"]).startswith("TODO"):
                    errors.append(f"accountable {person['role']}: an unassigned person needs a TODO note")
            elif not (isinstance(person["person"], str) and re.fullmatch(r"@[A-Za-z0-9][A-Za-z0-9-]*", person["person"])):
                errors.append(f"accountable {person['role']}: person must be null or a @login the maintainer set")
    blocked = record["blocked"]
    if not isinstance(blocked, list):
        return [*errors, "blocked must be a list"]
    for index, item in enumerate(blocked):
        if not isinstance(item, dict) or set(item) != BLOCK_KEYS:
            errors.append(f"blocked[{index}] must have exactly {sorted(BLOCK_KEYS)}")
        elif item["code"] not in BLOCK_CODES or item["role"] not in role_ids or not str(item["action"]).strip():
            errors.append(f"blocked[{index}]: known code, known role and a non-empty action are required")
    pin = record["pin"]
    if not isinstance(pin, dict):
        return [*errors, "pin must be an object"]
    for side in ("previous", "current"):
        summary = pin.get(side)
        if not isinstance(summary, dict) or not COMMIT.fullmatch(str(summary.get("commit"))) \
                or not SHA256.fullmatch(str(summary.get("executable_sha256"))):
            errors.append(f"pin.{side} needs a 40-hex commit and an executable digest")
    builds = pin.get("executable_builds", [])
    digests = {b.get("sha256") for b in builds if isinstance(b, dict)}
    if pin.get("executable_reproducible") is True and (len(builds) < 2 or len(digests) != 1):
        errors.append("pin claims a reproducible executable without two identical independent builds")
    if pin.get("executable_reproducible") is False and not any(b.get("code") == "E-ENGINE-NOT-REPRODUCIBLE" for b in blocked if isinstance(b, dict)):
        errors.append("an irreproducible executable must produce an E-ENGINE-NOT-REPRODUCIBLE blocked entry")
    if isinstance(pin.get("current"), dict) and digests and pin["current"].get("executable_sha256") not in digests:
        if not any(b.get("code") == "E-PIN-MISMATCH" for b in blocked if isinstance(b, dict)):
            errors.append("pin builds differ from the pinned executable digest without a blocked entry")
    recipes = record["recipes"]
    if not isinstance(recipes, list) or not recipes:
        return [*errors, "recipes must list every checked recipe"]
    slugs = [r.get("slug") for r in recipes if isinstance(r, dict)]
    if slugs != sorted(set(slugs)):
        errors.append("recipes must be unique and sorted by slug")
    counts = {name: 0 for name in DISPOSITIONS}
    for entry in recipes:
        where = f"recipes[{entry.get('slug') if isinstance(entry, dict) else '?'}]"
        if not isinstance(entry, dict) or entry.get("disposition") not in DISPOSITIONS:
            errors.append(f"{where}: disposition must be one of {list(DISPOSITIONS)}")
            continue
        counts[entry["disposition"]] += 1
        own = entry.get("blocked", [])
        previews = entry.get("previews", [])
        rebuild = entry.get("rebuild", {})
        changed = [p for p in previews if p.get("pixels") == "changed"]
        if entry["disposition"] in HEALTHY:
            if own:
                errors.append(f"{where}: a healthy disposition cannot carry blocked entries")
            if changed:
                errors.append(f"{where}: changed pixels can never be healthy; they need a visual decision")
            if rebuild.get("deterministic") is not True or rebuild.get("runs") != 2:
                errors.append(f"{where}: healthy needs two deterministic builds")
            if not previews or not all(p.get("deterministic") is True and p.get("pixels") == "unchanged" for p in previews):
                errors.append(f"{where}: healthy needs deterministic, unchanged previews")
            if entry.get("recipe_gate", {}).get("result") != "pass":
                errors.append(f"{where}: healthy needs the recipe gate to pass")
            assets = entry.get("assets", {}).get("checked", [])
            if any(a.get("state") != "verified-from-cache" for a in assets):
                errors.append(f"{where}: healthy needs every locked input verified from the cache")
        if changed and entry["disposition"] != "needs-visual-decision" and not (entry["disposition"] == "blocked" and own):
            errors.append(f"{where}: changed pixels need disposition needs-visual-decision")
        if entry["disposition"] == "needs-visual-decision" and not any(b.get("code") == "E-VISUAL-DECISION" for b in own):
            errors.append(f"{where}: needs-visual-decision requires an E-VISUAL-DECISION blocked entry")
        if entry["disposition"] in ("needs-visual-decision", "blocked") and not own:
            errors.append(f"{where}: {entry['disposition']} requires a blocked entry")
        if entry["disposition"] == "receipt-refreshed" and not isinstance(entry.get("receipt"), dict):
            errors.append(f"{where}: receipt-refreshed must name the written receipt")
        flat = [b for b in blocked if isinstance(b, dict) and b.get("subject", "").startswith(str(entry.get("slug")))]
        if len(flat) < len(own):
            errors.append(f"{where}: its blocked entries are missing from the record's blocked list")
    summary = record["summary"]
    expected = {"recipes": len(recipes), "blocked_entries": len(blocked),
                **{name.replace("-", "_"): counts[name] for name in DISPOSITIONS}}
    for key, value in expected.items():
        if not isinstance(summary, dict) or summary.get(key) != value:
            errors.append(f"summary.{key} must be {value}")
    metadata = record["metadata"]
    if not isinstance(metadata, dict) or not isinstance(metadata.get("items"), list):
        errors.append("metadata.items must be a list")
    else:
        for item in metadata["items"]:
            if item.get("state") == "expired" or item.get("state") == "unreadable":
                if not any(b.get("code") == "E-METADATA-EXPIRED" and b.get("subject") == item.get("path") for b in blocked if isinstance(b, dict)):
                    errors.append(f"metadata {item.get('id')}: {item['state']} without a blocked entry")
            if item.get("state") == "renewed" and not item.get("renewed_by"):
                errors.append(f"metadata {item.get('id')}: renewed without the evidence that renewed it")
    catalog = record["catalog"]
    if not isinstance(catalog, dict) or not isinstance(catalog.get("next_sequence"), int) or catalog["next_sequence"] < 1:
        errors.append("catalog.next_sequence must be a positive integer")
    elif catalog.get("previous_sequence") is not None and catalog["next_sequence"] != catalog["previous_sequence"] + 1:
        errors.append("catalog.next_sequence must exceed the previous sequence by one")
    unassigned = any(isinstance(p, dict) and p.get("person") is None for p in people) if isinstance(people, list) else True
    want = "blocked" if (blocked or unassigned) else "complete"
    if record["status"] != want:
        errors.append(f"status must be {want}: blocked entries or unassigned roles keep a cycle blocked")
    if latest and lock is not None and isinstance(pin.get("current"), dict) and pin["current"].get("commit") != lock["engine"]["commit"]:
        errors.append("the latest cycle record is for a different engine pin than schemas/engine-schema-lock.json; run a new cycle")
    return errors


def check(root: Path = ROOT) -> tuple[list[str], list[str]]:
    errors: list[str] = []
    try:
        policy = load_policy(root / "schemas" / "maintenance-policy.json")
    except CycleError as exc:
        return [str(exc)], []
    directory = root / "reviews" / "maintenance"
    paths = sorted(directory.glob("*")) if directory.is_dir() else []
    records = []
    for path in sorted(paths, key=lambda item: record_order(item.name)):
        if not RECORD_NAME.fullmatch(path.name):
            errors.append(f"{path.relative_to(root).as_posix()}: only cycle-YYYY-MM-DD.json records belong here "
                          "(a later cycle of the same day is cycle-YYYY-MM-DD-N.json)")
            continue
        try:
            document = read_json(path)
        except CycleError as exc:
            errors.append(str(exc))
            continue
        records.append((path, document))
    verify = _load("verify-engine.py")
    try:
        lock = verify.load_lock(root / "schemas" / "engine-schema-lock.json")
    except verify.PinError as exc:
        return [f"lock: {exc}"], []
    for index, (path, document) in enumerate(records):
        rel = path.relative_to(root).as_posix()
        if isinstance(document, dict) and document.get("id") != path.stem:
            errors.append(f"{rel}: id must equal the file name")
        errors.extend(f"{rel}: {problem}" for problem in
                      record_errors(document, policy, lock=lock, latest=index == len(records) - 1))
    open_entries = sum(len(d.get("blocked", [])) for _, d in records[-1:] if isinstance(d, dict))
    notes = [f"{len(records)} maintenance cycle record(s); latest has {open_entries} open blocked entr"
             f"{'y' if open_entries == 1 else 'ies'}" if records else "no maintenance cycle recorded yet"]
    return errors, notes


# --------------------------------------------------------------------------------------------------
# cli

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("check", help="validate every committed cycle record and the policy")
    for name in ("pin", "run"):
        sub = commands.add_parser(name)
        sub.add_argument("--engine-checkout", type=Path, required=True)
        sub.add_argument("--engine-bin", type=Path, action="append", required=True,
                         help="independently built asciiwall executable; repeat for each build")
    commands.choices["pin"].add_argument("--write", action="store_true", help="rewrite schemas/engine-schema-lock.json")
    run = commands.choices["run"]
    run.add_argument("--previous-lock", type=Path, required=True)
    run.add_argument("--date", required=True, help="the cycle date, YYYY-MM-DD")
    run.add_argument("--sequence", type=int, default=1,
                     help="n for the n-th cycle of the same date (record cycle-YYYY-MM-DD-n); default 1")
    run.add_argument("--out", type=Path, required=True)
    run.add_argument("--asset-cache", type=Path)
    run.add_argument("--previous-catalog", type=Path)
    run.add_argument("--previous-packages", type=Path,
                     help="JSON object slug -> package SHA-256 of the previous candidate build, to report byte changes")
    run.add_argument("--refresh-receipts", action="store_true")
    run.add_argument("--recipe", action="append", default=None)
    args = parser.parse_args(argv)
    try:
        if args.command == "check":
            errors, notes = check()
            for error in errors:
                print(f"ERROR {error}", file=sys.stderr)
            if errors:
                print(f"FAIL: {len(errors)} maintenance record error(s).", file=sys.stderr)
                return 1
            print("PASS: " + "; ".join(notes) + ".")
            return 0
        verify = _load("verify-engine.py")
        digests = [sha256_path(path) for path in args.engine_bin]
        if args.command == "pin":
            reviewed = verify.load_lock()
            lock = pin_lock(args.engine_checkout, digests, reviewed)
            section, blocked = compare_pins(reviewed, lock, checkout=args.engine_checkout, builds=digests)
            print(json.dumps({"pin": section, "blocked": blocked}, indent=2))
            if blocked:
                return 1
            if args.write:
                write_json(LOCK_PATH, lock)
                print(f"wrote {LOCK_PATH.relative_to(ROOT).as_posix()} for {lock['engine']['commit'][:12]}; record the "
                      "compatibility results in its review block before merging")
            return 0
        as_of = parse_date(args.date, "--date")
        record = run_cycle(checkout=args.engine_checkout.resolve(), builds=[p.resolve() for p in args.engine_bin],
                           previous_lock=args.previous_lock, as_of=as_of,
                           cache=args.asset_cache.resolve() if args.asset_cache else None,
                           previous_catalog=args.previous_catalog, refresh=args.refresh_receipts, slugs=args.recipe,
                           policy=load_policy(),
                           previous_packages=read_json(args.previous_packages) if args.previous_packages else None,
                           sequence=args.sequence)
        write_json(args.out, record)
        summary = record["summary"]
        print(f"cycle {record['id']}: {record['status']}; {summary['recipes']} recipe(s), "
              f"{summary['receipt_unchanged'] + summary['receipt_refresh_pending'] + summary['receipt_refreshed']} with unchanged pixels, "
              f"{summary['needs_visual_decision']} need a visual decision, {summary['blocked']} blocked, "
              f"{summary['blocked_entries']} blocked entr{'y' if summary['blocked_entries'] == 1 else 'ies'}.")
        return 0
    except (CycleError, _load("verify-engine.py").PinError) as exc:
        print(f"FAIL: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
