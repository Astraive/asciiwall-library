#!/usr/bin/env python3
"""Validates milestone gate sign-off records under ``reviews/gates/<milestone>/signoff.json``.

A gate record (``LQA-L0`` .. ``LQA-L4``) collects, per blocking ticket, the exercised evidence
(pull requests, exact commands, fixture/artifact SHA-256 digests), the decision owner and the
supported environment. The checker enforces the gate's honesty rules:

* ``approved`` requires a named reviewer, an exact 40-hex candidate revision, every blocker
  ``evidence-complete`` with an owner and at least one evidence item, and every recorded file
  digest matching the committed bytes;
* ``blocked`` requires a reason; blockers that are ``blocked`` or ``unsupported`` need a reason
  too, so missing, failed or unsupported evidence is never silently a pass;
* every recorded evidence file must exist in the repository.

It reads only repository files and executes nothing.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
GATES = ROOT / "reviews" / "gates"
MAX_BYTES = 256 * 1024
LOGIN = re.compile(r"^@[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})$")
COMMIT = re.compile(r"^[0-9a-f]{40}$")
SHA256 = re.compile(r"^[0-9a-f]{64}$")
TICKET = re.compile(r"^[A-Z]+(?:-[A-Z0-9]+)*-[0-9]{3}$")
GATE_ID = re.compile(r"^LQA-L[0-4]$")
RECORD_KEYS = {"gate", "milestone", "status", "status_reason", "candidate_revision", "reviewer", "environment", "blockers"}
BLOCKER_KEYS = {"ticket", "issue", "status", "reason", "owner", "evidence"}
EVIDENCE_KIND = {"pull-request", "command", "file", "issue-comment"}
BLOCKER_STATUS = {"evidence-complete", "blocked", "unsupported"}
GATE_STATUS = {"approved", "blocked"}
# Hard blockers each gate must list (from the LQA-Lx dependency graph).
REQUIRED_BLOCKERS = {
    "LQA-L0": {"LIB-001", "LIB-002", "LLEG-001", "LCOM-001"},
    "LQA-L1": {"CAT-003", "CAT-004", "CAT-005", "AST-037", "LQA-001", "LREL-002"},
}


def strict_json(path: Path) -> object:
    def no_duplicates(pairs: list[tuple[str, object]]) -> dict[str, object]:
        result: dict[str, object] = {}
        for key, value in pairs:
            if key in result:
                raise ValueError(f"duplicate JSON key {key!r}")
            result[key] = value
        return result

    raw = path.read_bytes()
    if len(raw) > MAX_BYTES:
        raise ValueError(f"exceeds {MAX_BYTES} bytes")
    return json.loads(raw.decode("utf-8"), object_pairs_hook=no_duplicates)


def check_evidence(where: str, item: object, approved: bool, root: Path, errors: list[str]) -> None:
    if not isinstance(item, dict) or item.get("kind") not in EVIDENCE_KIND or not isinstance(item.get("ref"), str):
        errors.append(f"{where}: evidence items need kind {sorted(EVIDENCE_KIND)} and a string ref")
        return
    if set(item) - {"kind", "ref", "sha256", "result"}:
        errors.append(f"{where}: unknown evidence keys {sorted(set(item) - {'kind', 'ref', 'sha256', 'result'})}")
    if item.get("result", "pass") not in {"pass", "fail", "unsupported"}:
        errors.append(f"{where}: evidence result must be pass, fail or unsupported")
    if approved and item.get("result", "pass") != "pass":
        errors.append(f"{where}: an approved gate cannot rest on {item['result']} evidence")
    if item["kind"] == "pull-request" and not re.fullmatch(r"Astraive/asciiwall(?:-library)?#[0-9]+", item["ref"]):
        errors.append(f"{where}: pull-request ref must look like Astraive/asciiwall-library#12")
    if item["kind"] == "file":
        relative = item["ref"]
        target = (root / relative).resolve()
        try:
            target.relative_to(root.resolve())
        except ValueError:
            errors.append(f"{where}: file evidence {relative} escapes the repository")
            return
        if not target.is_file():
            errors.append(f"{where}: file evidence {relative} does not exist")
            return
        digest = item.get("sha256")
        if digest is not None and not (isinstance(digest, str) and SHA256.fullmatch(digest)):
            errors.append(f"{where}: sha256 must be 64 lowercase hex")
        elif approved and digest is None:
            errors.append(f"{where}: approved file evidence {relative} must record its sha256")
        elif approved and hashlib.sha256(target.read_bytes()).hexdigest() != digest:
            errors.append(f"{where}: {relative} changed since the gate was approved")


def check_record(path: Path, root: Path = ROOT) -> list[str]:
    where = path.as_posix()
    try:
        where = path.relative_to(root).as_posix()
    except ValueError:
        pass
    try:
        record = strict_json(path)
    except (OSError, UnicodeError, ValueError) as exc:
        return [f"{where}: invalid strict JSON ({exc})"]
    if not isinstance(record, dict) or set(record) != RECORD_KEYS:
        return [f"{where}: record keys must be exactly {sorted(RECORD_KEYS)}"]
    errors: list[str] = []
    gate = record["gate"]
    if not isinstance(gate, str) or not GATE_ID.fullmatch(gate) or path.parent.name != gate.removeprefix("LQA-"):
        errors.append(f"{where}: gate must be LQA-Lx and live under reviews/gates/Lx/")
    status = record["status"]
    if status not in GATE_STATUS:
        return errors + [f"{where}: status must be one of {sorted(GATE_STATUS)}"]
    approved = status == "approved"
    reason = record["status_reason"]
    if not approved and not (isinstance(reason, str) and reason.strip()):
        errors.append(f"{where}: a blocked gate must say why")
    reviewer = record["reviewer"]
    if approved:
        if not (isinstance(reviewer, str) and LOGIN.fullmatch(reviewer)):
            errors.append(f"{where}: an approved gate needs a named reviewer (@login)")
        if not (isinstance(record["candidate_revision"], str) and COMMIT.fullmatch(record["candidate_revision"])):
            errors.append(f"{where}: an approved gate needs the exact 40-hex candidate revision")
    elif reviewer is not None and not (isinstance(reviewer, str) and LOGIN.fullmatch(reviewer)):
        errors.append(f"{where}: reviewer must be null or an @login")
    environment = record["environment"]
    if not isinstance(environment, dict) or not environment:
        errors.append(f"{where}: environment must record the supported environment actually used")
    blockers = record["blockers"]
    if not isinstance(blockers, list) or not blockers:
        return errors + [f"{where}: blockers must be a non-empty list"]
    tickets: set[str] = set()
    for index, blocker in enumerate(blockers):
        label = f"{where}: blockers[{index}]"
        if not isinstance(blocker, dict) or set(blocker) != BLOCKER_KEYS:
            errors.append(f"{label}: keys must be exactly {sorted(BLOCKER_KEYS)}")
            continue
        ticket = blocker["ticket"]
        if not isinstance(ticket, str) or not TICKET.fullmatch(ticket) or ticket in tickets:
            errors.append(f"{label}: ticket must be a unique ticket id")
        tickets.add(str(ticket))
        if not isinstance(blocker["issue"], int) or isinstance(blocker["issue"], bool) or blocker["issue"] <= 0:
            errors.append(f"{label}: issue must be a positive issue number")
        state = blocker["status"]
        if state not in BLOCKER_STATUS:
            errors.append(f"{label}: status must be one of {sorted(BLOCKER_STATUS)}")
        if state != "evidence-complete" and not (isinstance(blocker["reason"], str) and blocker["reason"].strip()):
            errors.append(f"{label}: {state} evidence must record its reason")
        if approved and state != "evidence-complete":
            errors.append(f"{label}: an approved gate cannot include {state} blockers")
        owner = blocker["owner"]
        if owner is not None and not (isinstance(owner, str) and LOGIN.fullmatch(owner)):
            errors.append(f"{label}: owner must be null or an @login")
        if approved and owner is None:
            errors.append(f"{label}: an approved gate needs a named decision owner")
        evidence = blocker["evidence"]
        if not isinstance(evidence, list) or (state == "evidence-complete" and not evidence):
            errors.append(f"{label}: evidence-complete blockers need at least one evidence item")
            continue
        for item_index, item in enumerate(evidence):
            check_evidence(f"{label}.evidence[{item_index}]", item, approved, root, errors)
    missing = REQUIRED_BLOCKERS.get(str(gate), set()) - tickets
    if missing:
        errors.append(f"{where}: gate must list every hard blocker; missing {sorted(missing)}")
    return errors


def signoff_errors(gates: Path = GATES, root: Path = ROOT) -> tuple[list[str], list[str]]:
    records = sorted(gates.glob("L*/signoff.json")) if gates.is_dir() else []
    errors: list[str] = []
    for record in records:
        errors.extend(check_record(record, root))
    return [path.relative_to(root).as_posix() for path in records], errors


def main() -> int:
    records, errors = signoff_errors()
    for error in errors:
        print(f"ERROR {error}", file=sys.stderr)
    if errors:
        print(f"FAIL: {len(errors)} gate sign-off error(s).", file=sys.stderr)
        return 1
    print(f"PASS: {len(records)} gate sign-off record(s) are internally consistent: {', '.join(records) or 'none'}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
