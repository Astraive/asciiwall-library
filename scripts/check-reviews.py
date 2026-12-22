#!/usr/bin/env python3
"""Human curation, accessibility and permission review records (LCOM-002).

Every draft recipe ``wallpapers/<slug>/`` has one review record per package version at
``reviews/<slug>/<version>.json`` (closed shape: ``schemas/review-record.schema.json``; policy:
``docs/review-policy.md``). The record is what a named human reviewer observed, kept apart from
the automated parser, budget and provenance checks: those run in ``check-recipe.py``,
``check-budgets.py`` and ``check-attribution.py`` and never fill a review result.

Checks (stable codes):

* ``RV-SHAPE``     strict bounded JSON, closed keys, known results, file name and package identity
  equal to the recipe's ``manifest-source.json``;
* ``RV-MISSING``   a recipe has no record for its current version;
* ``RV-STALE``     the record is not bound to the exact current ``engine-receipt.json`` bytes (which
  pin every recipe file digest) or its engine commit;
* ``RV-REVIEWER``  a decided record (approved, changes-requested, blocked) needs a named ``@login``
  that is not a bot, a review date and the environment actually used; a pending record has none;
* ``RV-APPROVAL``  approval needs every observation ``pass`` or ``not-applicable`` with notes, rights
  ``accepted``, Apply/Stop ``pass`` on a supported host, and every recipe-specific case passed.
  Featured candidates also need wide and portrait layouts, a low-power run and a variant-diversity
  observation; reactive candidates (optional capabilities) need the permission explanation and
  observer-denied playback. Failed Stop or missing/uncertain rights therefore block approval;
* ``RV-RIGHTS``    escalated rights cannot sit on an approved record and must say why;
* ``RV-EVIDENCE``  ``fail`` and ``unsupported`` results carry notes (never silently a pass);
* ``RV-FEATURED``  a collection member marked ``featured`` needs an approved review of that version.

Reads repository files only; executes nothing.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
import sys
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
REVIEWS = ROOT / "reviews"
WALLPAPERS = ROOT / "wallpapers"
COLLECTIONS = ROOT / "collections"
MAX_BYTES = 128 * 1024
LOGIN = re.compile(r"^@[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})$")
DATE = re.compile(r"^20[0-9]{2}-(?:0[1-9]|1[0-2])-(?:0[1-9]|[12][0-9]|3[01])$")
SHA256 = re.compile(r"^[0-9a-f]{64}$")
COMMIT = re.compile(r"^[0-9a-f]{40}$")
VERSION = re.compile(r"^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$")
NON_DIRECTORY = {"gates", "compatibility", "moderation", "security", "maintenance"}  # maintainer evidence, never a recipe slug
NON_RECIPE_FILES = {"collection-selection.json", "maintainers.json"}

RECORD_KEYS = {
    "review_version", "package", "source", "status", "status_reason", "reviewer", "reviewed_at",
    "environment", "curation", "accessibility", "permissions", "layouts", "playback", "rights",
    "variants", "recipe_cases",
}
PACKAGE_KEYS = {"id", "version"}
SOURCE_KEYS = {"engine_receipt_sha256", "engine_commit"}
ENVIRONMENT_KEYS = {"os", "hardware", "host", "app_build", "limitations"}
OBSERVATION_KEYS = {"result", "notes"}
RESULTS = {"pending", "pass", "fail", "unsupported", "not-applicable"}
STATUSES = {"pending", "approved", "changes-requested", "blocked"}
RIGHTS_DECISIONS = {"pending", "accepted", "escalated"}
SECTIONS: dict[str, tuple[str, ...]] = {
    "curation": ("visual_quality", "legibility", "default_motion", "attribution_plausibility", "original_origin"),
    "accessibility": ("reduced_motion", "low_power", "no_flash"),
    "permissions": ("optional_permission_explanation", "observer_denied", "network_off"),
    "layouts": ("wide", "portrait"),
    "playback": ("apply_stop",),
    "variants": ("diversity",),
}
FEATURED_REQUIRED = (("layouts", "wide"), ("layouts", "portrait"), ("accessibility", "low_power"), ("variants", "diversity"))
REACTIVE_REQUIRED = (("permissions", "optional_permission_explanation"), ("permissions", "observer_denied"))


def _strict(path: Path) -> Any:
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


def _rel(path: Path, root: Path) -> str:
    try:
        return path.relative_to(root).as_posix()
    except ValueError:
        return path.as_posix()


def _text(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip())


def recipe_facts(recipe: Path) -> dict[str, Any] | None:
    """Identity, receipt binding and review class of one draft recipe (None when unreadable)."""
    try:
        manifest = _strict(recipe / "manifest-source.json")
        meta = _strict(recipe / "recipe.json")
        receipt_bytes = (recipe / "engine-receipt.json").read_bytes()
        receipt = json.loads(receipt_bytes.decode("utf-8"))
    except (OSError, UnicodeError, ValueError):
        return None
    if not all(isinstance(doc, dict) for doc in (manifest, meta, receipt)):
        return None
    capabilities = manifest.get("capabilities", {}) if isinstance(manifest.get("capabilities"), dict) else {}
    return {
        "id": manifest.get("id"),
        "version": manifest.get("version"),
        "receipt_sha256": hashlib.sha256(receipt_bytes).hexdigest(),
        "engine_commit": (receipt.get("engine") or {}).get("commit"),
        "featured": meta.get("featured_candidate") is True,
        "reactive": bool(capabilities.get("optional")) or bool(capabilities.get("required")),
    }


def _observation(value: object, where: str, errors: list[str]) -> str | None:
    if not isinstance(value, dict) or set(value) != OBSERVATION_KEYS or value.get("result") not in RESULTS \
            or not isinstance(value.get("notes"), str):
        errors.append(f"RV-SHAPE {where}: observation must be {{result: {sorted(RESULTS)}, notes: string}}")
        return None
    if value["result"] in {"fail", "unsupported"} and not _text(value["notes"]):
        errors.append(f"RV-EVIDENCE {where}: a {value['result']} result must say what was observed")
    return str(value["result"])


def check_record(path: Path, facts: dict[str, Any] | None, root: Path = ROOT) -> tuple[list[str], dict[str, Any] | None]:
    """Validates one record against its recipe; returns errors and the parsed record."""
    where = _rel(path, root)
    try:
        record = _strict(path)
    except (OSError, UnicodeError, ValueError) as exc:
        return [f"RV-SHAPE {where}: invalid strict JSON ({exc})"], None
    if not isinstance(record, dict) or set(record) != RECORD_KEYS or record.get("review_version") != 1:
        return [f"RV-SHAPE {where}: keys must be exactly {sorted(RECORD_KEYS)} with review_version 1"], None
    errors: list[str] = []
    package = record["package"]
    if not isinstance(package, dict) or set(package) != PACKAGE_KEYS or not VERSION.fullmatch(str(package.get("version"))):
        return [f"RV-SHAPE {where}: package must be {{id, version}} with a semantic version"], None
    if path.name != f"{package['version']}.json":
        errors.append(f"RV-SHAPE {where}: file name must be <version>.json ({package['version']}.json)")
    if facts is None:
        return errors + [f"RV-SHAPE {where}: no receipt-verified recipe wallpapers/{path.parent.name}/ to review"], record
    if package["id"] != facts["id"]:
        errors.append(f"RV-SHAPE {where}: package id {package['id']!r} is not the recipe's {facts['id']!r}")
    source = record["source"]
    if not isinstance(source, dict) or set(source) != SOURCE_KEYS:
        errors.append(f"RV-SHAPE {where}: source must be exactly {sorted(SOURCE_KEYS)}")
    elif package["version"] == facts["version"]:
        if source["engine_receipt_sha256"] != facts["receipt_sha256"]:
            errors.append(f"RV-STALE {where}: engine_receipt_sha256 is not the current engine-receipt.json "
                          f"({facts['receipt_sha256']}); review the current bytes")
        if source["engine_commit"] != facts["engine_commit"]:
            errors.append(f"RV-STALE {where}: engine_commit is not the receipt's {facts['engine_commit']}")
    elif not (SHA256.fullmatch(str(source["engine_receipt_sha256"])) and COMMIT.fullmatch(str(source["engine_commit"]))):
        errors.append(f"RV-SHAPE {where}: an earlier version's record keeps its exact receipt digest and commit")

    status = record["status"]
    if status not in STATUSES:
        return errors + [f"RV-SHAPE {where}: status must be one of {sorted(STATUSES)}"], record
    decided = status != "pending"
    reviewer, reviewed_at, environment = record["reviewer"], record["reviewed_at"], record["environment"]
    if decided:
        if not (isinstance(reviewer, str) and LOGIN.fullmatch(reviewer)) or reviewer.lower().endswith("[bot]"):
            errors.append(f"RV-REVIEWER {where}: a {status} record needs a named human reviewer (@login)")
        if not (isinstance(reviewed_at, str) and DATE.fullmatch(reviewed_at)):
            errors.append(f"RV-REVIEWER {where}: a {status} record needs reviewed_at (YYYY-MM-DD)")
        if not isinstance(environment, dict) or set(environment) != ENVIRONMENT_KEYS or \
                not all(_text(environment[key]) for key in ("os", "hardware", "host", "app_build")) or \
                not isinstance(environment["limitations"], str):
            errors.append(f"RV-REVIEWER {where}: environment must record {sorted(ENVIRONMENT_KEYS)} actually used")
    elif reviewer is not None or reviewed_at is not None or environment is not None:
        errors.append(f"RV-REVIEWER {where}: a pending record has no reviewer, date or environment yet")
    if not _text(record["status_reason"]):
        errors.append(f"RV-SHAPE {where}: status_reason must say what the decision rests on or what is awaited")

    results: dict[tuple[str, str], str | None] = {}
    for section, keys in SECTIONS.items():
        block = record[section]
        if not isinstance(block, dict) or set(block) != set(keys):
            errors.append(f"RV-SHAPE {where}: {section} must hold exactly {sorted(keys)}")
            continue
        for key in keys:
            results[(section, key)] = _observation(block[key], f"{where} {section}.{key}", errors)
    cases = record["recipe_cases"]
    case_results: list[str | None] = []
    if not isinstance(cases, list) or not cases:
        errors.append(f"RV-SHAPE {where}: recipe_cases must list at least one recipe-specific case")
    else:
        for index, case in enumerate(cases):
            if not isinstance(case, dict) or set(case) != {"case", "result", "notes"} or not _text(case.get("case")):
                errors.append(f"RV-SHAPE {where}: recipe_cases[{index}] must be {{case, result, notes}}")
                continue
            case_results.append(_observation({"result": case["result"], "notes": case["notes"]},
                                             f"{where} recipe_cases[{index}]", errors))
    rights = record["rights"]
    if not isinstance(rights, dict) or set(rights) != {"decision", "notes"} or rights.get("decision") not in RIGHTS_DECISIONS:
        errors.append(f"RV-SHAPE {where}: rights must be {{decision: {sorted(RIGHTS_DECISIONS)}, notes}}")
        rights = {"decision": None, "notes": ""}
    if rights["decision"] == "escalated":
        if status == "approved":
            errors.append(f"RV-RIGHTS {where}: escalated rights cannot be approved; resolve them first")
        if not _text(rights["notes"]):
            errors.append(f"RV-RIGHTS {where}: escalated rights must say what is uncertain")

    if status == "approved":
        for (section, key), result in results.items():
            if result not in {"pass", "not-applicable"}:
                errors.append(f"RV-APPROVAL {where}: {section}.{key} is {result}; approval needs pass or not-applicable")
            elif not _text(record[section][key]["notes"]):
                errors.append(f"RV-APPROVAL {where}: {section}.{key} needs the reviewer's observation notes")
        required = [("playback", "apply_stop")]
        if facts["featured"]:
            required += FEATURED_REQUIRED
        if facts["reactive"]:
            required += REACTIVE_REQUIRED
        for section, key in required:
            if results.get((section, key)) != "pass":
                errors.append(f"RV-APPROVAL {where}: {section}.{key} must pass for this candidate")
        if any(result != "pass" for result in case_results):
            errors.append(f"RV-APPROVAL {where}: every recipe-specific case must pass")
        if rights["decision"] != "accepted":
            errors.append(f"RV-APPROVAL {where}: rights must be accepted by the reviewer")
    elif status in {"changes-requested", "blocked"} and not any(
            result == "fail" or result == "unsupported" for result in [*results.values(), *case_results]) \
            and rights["decision"] != "escalated":
        errors.append(f"RV-EVIDENCE {where}: a {status} record names the failing, unsupported or escalated item")
    return errors, record


def featured_errors(approved: set[tuple[str, str]], root: Path = ROOT) -> list[str]:
    errors = []
    for path in sorted((root / "collections").glob("*.json")):
        try:
            doc = _strict(path)
        except (OSError, UnicodeError, ValueError):
            continue  # check-collections.py reports malformed descriptors
        for member in doc.get("members", []) if isinstance(doc, dict) else []:
            if isinstance(member, dict) and member.get("featured") is True and \
                    (member.get("id"), member.get("version")) not in approved:
                errors.append(f"RV-FEATURED {_rel(path, root)}: {member.get('id')} {member.get('version')} is featured "
                              "without an approved human review of that version")
    return errors


def review_findings(root: Path = ROOT) -> tuple[int, list[str], list[str]]:
    """Returns (records checked, errors, pending notes) for the whole repository."""
    errors: list[str] = []
    pending: list[str] = []
    approved: set[tuple[str, str]] = set()
    count = 0
    recipes = sorted(p for p in (root / "wallpapers").iterdir() if p.is_dir()) if (root / "wallpapers").is_dir() else []
    facts = {recipe.name: recipe_facts(recipe) for recipe in recipes}
    reviews = root / "reviews"
    if reviews.is_dir():
        for entry in sorted(reviews.iterdir()):
            if entry.name in NON_DIRECTORY or entry.name in NON_RECIPE_FILES:
                continue
            if not entry.is_dir():
                errors.append(f"RV-SHAPE {_rel(entry, root)}: reviews/ holds only reviews/<slug>/<version>.json records")
                continue
            for path in sorted(entry.iterdir()):
                if not path.is_file() or path.suffix != ".json":
                    errors.append(f"RV-SHAPE {_rel(path, root)}: only <version>.json review records belong here")
                    continue
                count += 1
                record_errors, record = check_record(path, facts.get(entry.name), root)
                errors.extend(record_errors)
                if record and not record_errors:
                    if record["status"] == "approved":
                        approved.add((record["package"]["id"], record["package"]["version"]))
                    elif record["status"] == "pending":
                        pending.append(f"{_rel(path, root)}: {record['status_reason']}")
    for slug, fact in facts.items():
        if fact and not (reviews / slug / f"{fact['version']}.json").is_file():
            errors.append(f"RV-MISSING reviews/{slug}/{fact['version']}.json: every recipe version needs a review record "
                          "(status pending until a named reviewer decides)")
    errors.extend(featured_errors(approved, root))
    return count, errors, pending


def pending_record(slug: str, cases: list[str], root: Path = ROOT) -> dict[str, Any]:
    """A pending record bound to the recipe's current receipt: every observation awaits a reviewer."""
    facts = recipe_facts(root / "wallpapers" / slug)
    if facts is None:
        raise ValueError(f"wallpapers/{slug} is not a readable draft recipe with an engine receipt")
    if not cases or not all(_text(case) for case in cases):
        raise ValueError("name at least one recipe-specific case to review (--case)")
    awaiting = {"result": "pending", "notes": ""}
    record: dict[str, Any] = {
        "review_version": 1,
        "package": {"id": facts["id"], "version": facts["version"]},
        "source": {"engine_receipt_sha256": facts["receipt_sha256"], "engine_commit": facts["engine_commit"]},
        "status": "pending",
        "status_reason": "Awaiting a named human reviewer. Automated recipe, rights and budget checks passed; "
                         "they are not curation.",
        "reviewer": None,
        "reviewed_at": None,
        "environment": None,
    }
    for section, keys in SECTIONS.items():
        record[section] = {key: dict(awaiting) for key in keys}
        if section == "permissions" and not facts["reactive"]:
            record[section]["optional_permission_explanation"] = {
                "result": "not-applicable", "notes": "The recipe declares no optional capability."}
            record[section]["observer_denied"] = {
                "result": "not-applicable", "notes": "The recipe consumes no observer feed."}
        if section == "variants" and not facts["featured"]:
            record[section]["diversity"] = {"result": "not-applicable", "notes": "Not a featured candidate."}
    # Keep key order stable and readable: rights, then cases.
    record["rights"] = {"decision": "pending", "notes": ""}
    record["recipe_cases"] = [{"case": case, "result": "pending", "notes": ""} for case in cases]
    return record


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--pending", action="store_true", help="list records still awaiting a reviewer")
    parser.add_argument("--init", metavar="SLUG", help="write a pending record for wallpapers/SLUG's current version")
    parser.add_argument("--case", action="append", default=[], help="recipe-specific case to review (with --init)")
    args = parser.parse_args(argv)
    if args.init:
        try:
            record = pending_record(args.init, args.case)
        except ValueError as exc:
            print(f"FAIL: {exc}", file=sys.stderr)
            return 1
        target = REVIEWS / args.init / f"{record['package']['version']}.json"
        if target.exists():
            print(f"FAIL: {_rel(target, ROOT)} exists; reviews are never overwritten, edit it instead", file=sys.stderr)
            return 1
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8", newline="\n")
        print(f"PASS: wrote pending {_rel(target, ROOT)}")
        return 0
    count, errors, pending = review_findings()
    for error in errors:
        print(f"ERROR {error}", file=sys.stderr)
    if args.pending:
        for note in pending:
            print(f"PENDING {note}")
    if errors:
        print(f"FAIL: {len(errors)} review record error(s).", file=sys.stderr)
        return 1
    print(f"PASS: {count} review record(s); {len(pending)} pending a named human reviewer.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
