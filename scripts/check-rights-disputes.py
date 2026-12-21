#!/usr/bin/env python3
"""Rights disputes and hash-based takedown records (LLEG-004).

A rights dispute is its own track, distinct from a security advisory (``advisories/``) and from a
quality or compatibility deprecation. One case is one closed record,
``docs/moderation-records/rd-YYYY-NNNN.json`` (shape: ``schemas/rights-dispute.schema.json``, process:
``docs/takedown-process.md``):

* it names exact ``(id, version, sha256)`` package hashes (and optionally asset hashes);
* private proof never appears: evidence is only a SHA-256 commitment to bytes in a private vault,
  with a one-line public description, and every public text is scanned for leaked contact details,
  identity-document words, foreign links and unlisted digests;
* the audit trail is a hash chain. Each event commits to the previous one and the chain starts from
  a commitment to the case identity (id, basis and package hashes), so editing history or the
  disputed hashes breaks it. ``--base`` additionally proves a change only appends;
* an ``under-investigation`` or ``upheld`` case removes its hashes from future catalog selections
  (``exclusions()`` feeds ``check-moderation.py next-catalog`` and ``build-catalog.py build``);
  ``reinstated`` cases no longer do. Nothing is deleted: the record says ``local_files: untouched``,
  the notice must state the offline limitation, and destructive or instant-revocation wording is
  refused.

Commands::

    check-rights-disputes.py check [--dir DIR] [--base GIT_REF]   # records, chains, privacy, append-only
    check-rights-disputes.py seal RECORD                          # recompute the audit hashes in place
    check-rights-disputes.py tabletop [--out FILE]                # replay the committed tabletop
"""
from __future__ import annotations

import argparse
import copy
import hashlib
import importlib.util
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
RECORDS = ROOT / "docs" / "moderation-records"
SCHEMA = ROOT / "schemas" / "rights-dispute.schema.json"
FIXTURES = ROOT / "tests" / "catalog-fixtures" / "rights-disputes"
TABLETOP = ROOT / "reviews" / "moderation" / "rights-tabletop-2026-12-15.json"
REPORT_FORM = ROOT / ".github" / "ISSUE_TEMPLATE" / "rights-dispute.yml"
MAX_RECORD_BYTES = 256 * 1024
MAX_RECORDS = 1024
ACTIVE = {"under-investigation", "upheld"}
ZERO = "0" * 64
FILE_NAME = re.compile(r"^rd-\d{4}-\d{4}\.json$")
OFFLINE_WORDS = ("offline", "refresh")
DESTRUCTIVE = re.compile(
    r"\b(delete|deleting|deletes|deleted|erase|erasing|wipe|uninstall|purge|rm\s+-|remove\s+(?:the\s+)?(?:installed|local|your)\s+files?|"
    r"(?:remote(?:ly)?|automatic(?:ally)?)\s+(?:remov\w*|revok\w*)|instant(?:ly)?\s+(?:revok\w*|remov\w*))\b", re.IGNORECASE)
EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+")
URL = re.compile(r"(?:https?|ftp|file)://[^\s)>\]]+|\bwww\.[^\s)>\]]+", re.IGNORECASE)
ALLOWED_LINK = re.compile(r"^https://github\.com/Astraive/asciiwall(?:-library)?(?:/|$)")
PRIVATE_WORDS = re.compile(
    r"\b(passport|driver'?s?\s+licen[cs]e|national\s+id|social\s+security|ssn|tax\s+id|iban|credit\s+card|"
    r"date\s+of\s+birth|home\s+address|phone\s+number|password|private\s+key)\b", re.IGNORECASE)
LONG_NUMBER = re.compile(r"(?<![0-9a-fA-F])\d{9,}(?![0-9a-fA-F])")
HEX64 = re.compile(r"(?<![0-9a-fA-F])[0-9a-fA-F]{64}(?![0-9a-fA-F])")
PHONE = re.compile(r"(?<!\w)\+?\d[\d\s().-]{8,}\d(?!\w)")


class DisputeError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code


def load_script(filename: str):
    name = filename.removesuffix(".py").replace("-", "_")
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / filename)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def strict_load(path: Path) -> object:
    with path.open("rb") as handle:
        raw = handle.read(MAX_RECORD_BYTES + 1)
    if len(raw) > MAX_RECORD_BYTES:
        raise DisputeError("D-TOO-LARGE", f"{path.name} exceeds {MAX_RECORD_BYTES} bytes")
    try:
        return load_script("validate-catalog.py").strict_loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError, RecursionError) as exc:
        raise DisputeError("D-JSON", f"{path.name}: {exc}") from exc


# --------------------------------------------------------------------------------------------
# Hash-chained audit trail.

def canonical(value: object) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def genesis(record: dict) -> str:
    """Commitment to the case identity: the audit chain starts here, so the disputed hashes are bound to it."""
    core = {"id": record["id"], "basis": record["basis"],
            "packages": sorted((p["id"], p["version"], p["sha256"], sorted(p["assets"])) for p in record["packages"])}
    return hashlib.sha256(canonical(core)).hexdigest()


def entry_hash(entry: dict) -> str:
    return hashlib.sha256(canonical({key: value for key, value in entry.items() if key != "hash"})).hexdigest()


def seal(record: dict) -> dict:
    """Recomputes ``prev`` and ``hash`` of every audit entry (used when a maintainer appends an event)."""
    previous = genesis(record)
    for entry in record["audit"]:
        entry["prev"] = previous
        entry["hash"] = previous = entry_hash(entry)
    return record


def chain_errors(record: dict, where: str) -> list[str]:
    errors = []
    previous = genesis(record)
    for index, entry in enumerate(record["audit"]):
        if entry["prev"] != previous:
            errors.append(f"{where}.audit[{index}].prev: chain broken; the entry does not commit to the previous event or case identity")
        if entry["hash"] != entry_hash(entry):
            errors.append(f"{where}.audit[{index}].hash: entry bytes changed after it was sealed")
        previous = entry["hash"]
    return errors


# --------------------------------------------------------------------------------------------
# Validation.

def public_texts(record: dict) -> list[tuple[str, str]]:
    texts = [("summary", record["summary"]), ("notice.title", record["notice"]["title"]),
             ("notice.body", record["notice"]["body"]), ("notice.offline_limitation", record["notice"]["offline_limitation"])]
    texts += [(f"evidence[{i}].public_description", e["public_description"]) for i, e in enumerate(record["evidence"])]
    texts += [(f"audit[{i}].detail", a["detail"]) for i, a in enumerate(record["audit"])]
    if "resolution" in record:
        texts.append(("resolution.rationale", record["resolution"]["rationale"]))
    return texts


def privacy_errors(record: dict, where: str) -> list[str]:
    """Public text must not carry contact details, identity-document words, foreign links or unlisted digests."""
    known = {p["sha256"] for p in record["packages"]} | {a for p in record["packages"] for a in p["assets"]} \
        | {e["sha256"] for e in record["evidence"]}
    errors = []
    for name, value in public_texts(record):
        if EMAIL.search(value):
            errors.append(f"{where}.{name}: public text must not contain an email address")
        for link in URL.findall(value):
            if not ALLOWED_LINK.match(link):
                errors.append(f"{where}.{name}: public text may only link to the Astraive repositories")
        if PRIVATE_WORDS.search(value):
            errors.append(f"{where}.{name}: public text must not describe or quote private proof or personal data")
        if LONG_NUMBER.search(value) or PHONE.search(value):
            errors.append(f"{where}.{name}: public text must not contain account, identity or phone numbers")
        for digest in HEX64.findall(value):
            if digest.lower() not in known:
                errors.append(f"{where}.{name}: digest {digest[:12]}... is not one of the case's package, asset or evidence hashes")
    return errors


def record_errors(record: object, where: str, maintainers: dict[str, set[str]], name: str | None = None) -> list[str]:
    """All rules for one record. ``maintainers`` maps a login to its roles."""
    validate = load_script("validate-catalog.py")
    result = validate.Result()
    validate.evaluate_schema(validate.load_schema(SCHEMA), record, "$", result)
    if not result.ok:
        return [f"{where}: {d.code} at {d.path}: {d.message}" for d in result.diagnostics[:8]]
    errors: list[str] = []
    if name is not None and (not FILE_NAME.fullmatch(name) or name != f"{record['id'].lower()}.json"):
        errors.append(f"{where}: file name must be {record['id'].lower()}.json")
    parse = validate.parse_utc
    stamps = [("opened_at", record["opened_at"])]
    stamps += [(f"evidence[{i}].sealed_at", e["sealed_at"]) for i, e in enumerate(record["evidence"])]
    stamps += [(f"audit[{i}].at", a["at"]) for i, a in enumerate(record["audit"])]
    if "resolution" in record:
        stamps.append(("resolution.decided_at", record["resolution"]["decided_at"]))
    for label, stamp in stamps:
        if parse(stamp) is None:
            errors.append(f"{where}.{label}: not a real UTC instant")
    if errors:
        return errors

    year = record["id"].split("-")[1]
    if record["opened_at"][:4] != year:
        errors.append(f"{where}.id: the year must be the year the case was opened")
    people = set(maintainers)
    for key in ("maintainer",):
        if record[key] not in people:
            errors.append(f"{where}.{key}: must be a listed maintainer")
    seen: set[tuple[str, str]] = set()
    hashes: set[str] = set()
    for index, package in enumerate(record["packages"]):
        identity = (package["id"], package["version"])
        if identity in seen or package["sha256"] in hashes:
            errors.append(f"{where}.packages[{index}]: duplicate package identity or hash")
        seen.add(identity)
        hashes.add(package["sha256"])
        if len(set(package["assets"])) != len(package["assets"]):
            errors.append(f"{where}.packages[{index}].assets: duplicate asset hash")
    evidence_ids = [e["id"] for e in record["evidence"]]
    if len(set(evidence_ids)) != len(evidence_ids):
        errors.append(f"{where}.evidence: duplicate evidence id")
    if len({e["sha256"] for e in record["evidence"]}) != len(record["evidence"]):
        errors.append(f"{where}.evidence: the same private bytes are committed twice")

    audit = record["audit"]
    events = [a["event"] for a in audit]
    for index, entry in enumerate(audit):
        label = f"{where}.audit[{index}]"
        if entry["seq"] != index + 1:
            errors.append(f"{label}.seq: events are numbered 1..n without gaps")
        if entry["actor"] not in people:
            errors.append(f"{label}.actor: must be a listed maintainer")
        if index and parse(entry["at"]) < parse(audit[index - 1]["at"]):
            errors.append(f"{label}.at: events are in time order")
        if parse(entry["at"]) < parse(record["opened_at"]):
            errors.append(f"{label}.at: before the case was opened")
        for ref in entry["evidence"]:
            if ref not in evidence_ids:
                errors.append(f"{label}.evidence: {ref} is not an evidence record of this case")
        if entry["event"] == "evidence-received" and not entry["evidence"]:
            errors.append(f"{label}: an evidence-received event must reference sealed evidence")
    if events[0] != "opened" or events.count("opened") != 1:
        errors.append(f"{where}.audit: the trail starts with exactly one 'opened' event")
    for ev in record["evidence"]:
        received = [a for a in audit if ev["id"] in a["evidence"] and a["event"] == "evidence-received"]
        if len(received) != 1 or parse(received[0]["at"]) < parse(ev["sealed_at"]):
            errors.append(f"{where}.evidence[{ev['id']}]: needs one evidence-received event at or after it was sealed")
    errors += chain_errors(record, where)

    status = record["status"]
    resolution = record.get("resolution")
    cat = record["catalog"]
    decision_events = [e for e in events if e in ("upheld", "reinstated")]
    if status == "under-investigation":
        if resolution is not None or decision_events or "replacement-published" in events or "catalog-restored" in events:
            errors.append(f"{where}.status: an open case has no resolution, decision event, replacement or restoration")
        if "restored_in_sequence" in cat:
            errors.append(f"{where}.catalog.restored_in_sequence: only a reinstated case is restored")
    else:
        if resolution is None or resolution["decision"] != status:
            errors.append(f"{where}.resolution: a {status} case records the matching decision")
        else:
            if resolution["decided_by"] not in people or "rights-reviewer" not in maintainers.get(resolution["decided_by"], set()):
                errors.append(f"{where}.resolution.decided_by: must be a listed maintainer with the rights-reviewer role")
            decided = [a for a in audit if a["event"] == status]
            if not decided or decided[-1]["actor"] != resolution["decided_by"] or decided[-1]["at"] != resolution["decided_at"]:
                errors.append(f"{where}.resolution: must match the final '{status}' audit event (actor and time)")
            elif decided[-1] is not audit[-1] and not all(
                    later["event"] in ("notice-published", "replacement-published", "catalog-excluded", "catalog-restored", "note")
                    for later in audit[audit.index(decided[-1]) + 1:]):
                errors.append(f"{where}.audit: no further decision may follow the {status} event")
            if decision_events.count(status) != 1 or [e for e in decision_events if e != status]:
                errors.append(f"{where}.audit: exactly one decision event ({status}) is allowed")
            replacement = resolution.get("replacement")
            if replacement is not None:
                if status != "upheld":
                    errors.append(f"{where}.resolution.replacement: only an upheld case can name a new version")
                elif "replacement-published" not in events:
                    errors.append(f"{where}.resolution.replacement: needs a replacement-published audit event")
                else:
                    disputed = {p["id"]: [q["version"] for q in record["packages"] if q["id"] == p["id"]] for p in record["packages"]}
                    if replacement["id"] not in disputed or replacement["version"] in disputed[replacement["id"]]:
                        errors.append(f"{where}.resolution.replacement: must be a new version of a disputed package, never the same bytes")
                    elif (replacement["id"], replacement["version"]) in seen:
                        errors.append(f"{where}.resolution.replacement: already a disputed identity")
                    else:
                        newest = max(disputed[replacement["id"]], key=lambda v: validate.semver_precedence(v) or ())
                        if (validate.semver_precedence(replacement["version"]) or ()) <= (validate.semver_precedence(newest) or ()):
                            errors.append(f"{where}.resolution.replacement.version: must be newer than every disputed version")
            elif "replacement-published" in events:
                errors.append(f"{where}.audit: replacement-published needs resolution.replacement")
        if status == "reinstated" and "restored_in_sequence" in cat and "excluded_in_sequence" not in cat:
            errors.append(f"{where}.catalog.restored_in_sequence: a hash never excluded cannot be restored")
        if status == "upheld" and "restored_in_sequence" in cat:
            errors.append(f"{where}.catalog.restored_in_sequence: an upheld case stays excluded")
    if "excluded_in_sequence" in cat and "catalog-excluded" not in events:
        errors.append(f"{where}.catalog.excluded_in_sequence: needs a catalog-excluded audit event")
    if "catalog-excluded" in events and "excluded_in_sequence" not in cat:
        errors.append(f"{where}.catalog: a catalog-excluded event needs excluded_in_sequence")
    if "restored_in_sequence" in cat:
        if cat["restored_in_sequence"] <= cat.get("excluded_in_sequence", cat["restored_in_sequence"]):
            errors.append(f"{where}.catalog.restored_in_sequence: must come after the exclusion sequence")
        if "catalog-restored" not in events:
            errors.append(f"{where}.catalog.restored_in_sequence: needs a catalog-restored audit event")
    if "catalog-restored" in events and "restored_in_sequence" not in cat:
        errors.append(f"{where}.catalog: a catalog-restored event needs restored_in_sequence")
    if "catalog-excluded" in events and "exclusion-drafted" not in events:
        errors.append(f"{where}.audit: a catalog exclusion is drafted and recorded before it is published")

    notice = record["notice"]
    if notice["state"] == "published" and "notice-published" not in events:
        errors.append(f"{where}.notice: a published notice needs a notice-published audit event")
    if "notice-published" in events and notice["state"] != "published":
        errors.append(f"{where}.notice.state: a notice-published event means the notice is published")
    for label, value in (("notice.title", notice["title"]), ("notice.body", notice["body"]),
                         ("notice.offline_limitation", notice["offline_limitation"]),
                         ("resolution.rationale", resolution["rationale"] if resolution else "")):
        if DESTRUCTIVE.search(value):
            errors.append(f"{where}.{label}: never promise deletion, remote removal or instant revocation of local copies")
    if not all(word in notice["offline_limitation"].lower() for word in OFFLINE_WORDS):
        errors.append(f"{where}.notice.offline_limitation: must say that offline clients learn of it only at their next refresh")
    errors += privacy_errors(record, where)
    return errors


def maintainer_roles(path: Path | None = None) -> dict[str, set[str]]:
    doc = strict_load(path or ROOT / "reviews" / "maintainers.json")
    return {person["login"]: set(person["roles"]) for person in doc["maintainers"]}


def load_records(directory: Path, maintainers: dict[str, set[str]]) -> tuple[list[dict], list[str]]:
    records: list[dict] = []
    errors: list[str] = []
    if not directory.is_dir():
        return records, errors
    paths = sorted(directory.glob("*.json"))
    if len(paths) > MAX_RECORDS:
        return records, [f"{directory.name}: more than {MAX_RECORDS} dispute records"]
    ids: set[str] = set()
    for path in paths:
        try:
            doc = strict_load(path)
        except DisputeError as exc:
            errors.append(str(exc))
            continue
        problems = record_errors(doc, f"{directory.name}/{path.name}", maintainers, path.name)
        errors += problems
        if problems:
            continue
        if doc["id"] in ids:
            errors.append(f"{path.name}: duplicate dispute id {doc['id']}")
        ids.add(doc["id"])
        records.append(doc)
    return records, errors


# --------------------------------------------------------------------------------------------
# Append-only history.

def append_only_errors(old: dict, new: dict, where: str) -> list[str]:
    """A published case may only grow: identity, evidence commitments and every sealed audit event stay byte-identical."""
    errors = []
    for key in ("dispute_version", "id", "track", "opened_at", "intake", "basis", "packages"):
        if old[key] != new[key]:
            errors.append(f"{where}.{key}: cannot change after the case is recorded; open a new case instead")
    if new["evidence"][:len(old["evidence"])] != old["evidence"]:
        errors.append(f"{where}.evidence: sealed evidence commitments are immutable; only new evidence may be appended")
    if new["audit"][:len(old["audit"])] != old["audit"]:
        errors.append(f"{where}.audit: sealed events are immutable; only new events may be appended")
    if old.get("resolution") is not None and new.get("resolution") != old["resolution"]:
        errors.append(f"{where}.resolution: a recorded decision is immutable; record a new decision as a new event and case")
    if old["notice"]["state"] == "published" and new["notice"]["state"] != "published":
        errors.append(f"{where}.notice: a published notice cannot be withdrawn silently")
    return errors


def base_records(ref: str, directory: Path) -> dict[str, dict]:
    """Records committed at ``ref`` (a git revision), by file name."""
    rel = directory.resolve().relative_to(ROOT).as_posix()
    listing = subprocess.run(["git", "-C", str(ROOT), "ls-tree", "--name-only", ref, f"{rel}/"], capture_output=True, text=True)
    if listing.returncode != 0:
        raise DisputeError("D-BASE", f"cannot read {ref}: {listing.stderr.strip()[:200]}")
    found = {}
    for line in listing.stdout.splitlines():
        name = line.rsplit("/", 1)[-1]
        if FILE_NAME.fullmatch(name):
            shown = subprocess.run(["git", "-C", str(ROOT), "show", f"{ref}:{line}"], capture_output=True)
            if shown.returncode == 0:
                found[name] = json.loads(shown.stdout.decode("utf-8"))
    return found


def history_errors(previous: dict[str, dict], directory: Path) -> list[str]:
    errors = []
    for name, old in sorted(previous.items()):
        path = directory / name
        if not path.is_file():
            errors.append(f"{name}: a recorded case cannot be deleted; its audit trail is permanent")
            continue
        try:
            new = strict_load(path)
        except DisputeError as exc:
            errors.append(str(exc))
            continue
        if isinstance(new, dict) and all(key in new for key in ("packages", "evidence", "audit", "notice")):
            errors += append_only_errors(old, new, name)
    return errors


# --------------------------------------------------------------------------------------------
# Catalog effect.

def exclusions(records: list[dict]) -> list[dict]:
    """Advisory-shaped exclusions for ``next-catalog`` and ``build-catalog``: active cases withhold their exact hashes."""
    result = []
    for record in records:
        if record["status"] not in ACTIVE:
            continue
        for package in record["packages"]:
            result.append({
                "id": record["id"],
                "package": {"id": package["id"], "version": package["version"], "sha256": package["sha256"]},
                "classification": "rights-dispute",
                "action": "withhold" if record["status"] == "under-investigation" else "withdraw",
                "reason": record["summary"],
                "evidence": [{"id": e["id"], "sha256": e["sha256"]} for e in record["evidence"]],
                "offline_limitation": record["notice"]["offline_limitation"],
                "local_files": "untouched",
            })
    return result


def report_form_errors(path: Path = REPORT_FORM) -> list[str]:
    """The public ``rights`` route is a real issue form that asks for exact hashes, offers exactly the
    schema's bases and makes the reporter confirm that no private proof is posted."""
    where = path.relative_to(ROOT).as_posix() if path.is_relative_to(ROOT) else path.name
    if not path.is_file():
        return [f"{where}: the rights dispute issue form (the documented 'rights' route) is missing"]
    text = path.read_text(encoding="utf-8")
    errors = []
    for needle in ("id: package-id", "id: package-version", "id: package-sha256", "id: basis", "Do not post private proof",
                   "I have not posted private proof", "never changed or removed", "next refresh"):
        if needle not in text:
            errors.append(f"{where}: must contain {needle!r}")
    block = re.search(r"id: basis\n(?:.*\n)*?\s+options:\n((?:\s+- .+\n)+)", text)
    options = re.findall(r"- (\S+)", block[1]) if block else []
    schema = strict_load(SCHEMA)
    expected = schema["properties"]["basis"]["enum"] if isinstance(schema, dict) else []
    if options != expected:
        errors.append(f"{where}: basis options {options} must equal the schema enum {expected}")
    return errors


def check(directory: Path = RECORDS, base: str | None = None) -> tuple[list[str], list[str]]:
    try:
        maintainers = maintainer_roles()
    except (OSError, DisputeError, KeyError) as exc:
        return [f"reviews/maintainers.json: {exc}"], []
    records, errors = load_records(directory, maintainers)
    errors += report_form_errors()
    fixtures: list[dict] = []
    if directory == RECORDS:
        # The tabletop cases are schema- and rule-checked like live records, so the documented
        # examples can never drift from what the checker accepts.
        fixtures, fixture_errors = load_records(FIXTURES / "records", maintainers)
        errors += [f"tabletop fixture: {error}" for error in fixture_errors]
    if base is not None:
        try:
            errors += history_errors(base_records(base, directory), directory)
        except DisputeError as exc:
            errors.append(str(exc))
    active = sum(1 for r in records if r["status"] in ACTIVE)
    return errors, [f"{len(records)} rights dispute record(s) ({active} withholding hashes from future catalogs), "
                    f"{len(fixtures)} tabletop fixture record(s) and the rights issue form"]


# --------------------------------------------------------------------------------------------
# Tabletop.

def tabletop() -> dict:
    """Replays ``tests/catalog-fixtures/rights-disputes`` through next-catalog and records the privacy-safe outcome."""
    moderation = load_script("check-moderation.py")
    maintainers = maintainer_roles()
    records, errors = load_records(FIXTURES / "records", maintainers)
    if errors:
        raise DisputeError("D-TABLETOP", "; ".join(errors[:5]))
    previous = (FIXTURES / "catalog-seq-1.json").read_bytes()
    published_at, expires_at = "2026-12-15T00:00:00Z", "2027-01-14T00:00:00Z"
    raw, receipt = moderation.next_catalog(previous, exclusions(records), published_at=published_at, expires_at=expires_at)
    workdir = Path(tempfile.mkdtemp(prefix="rights-tabletop-"))
    try:
        release, local = workdir / "release", workdir / "local-library"
        release.mkdir()
        local.mkdir()
        (release / "catalog.json").write_bytes(previous)
        (release / "ember-drift-1.0.0.asciiwall").write_bytes(b"historic immutable bytes")
        (local / "ember-drift-1.0.0").mkdir()
        (local / "ember-drift-1.0.0" / "manifest.json").write_text("{}", encoding="utf-8")
        before = {str(p): moderation.snapshot(p) for p in (release, local)}
        out = workdir / "out"
        code = moderation.main(["next-catalog", "--previous", str(release / "catalog.json"), "--advisories", str(workdir / "none"),
                                "--rights-disputes", str(FIXTURES / "records"), "--published-at", published_at,
                                "--expires-at", expires_at, "--out", str(out), "--release", str(release), "--local-root", str(local)])
        after = {str(p): moderation.snapshot(p) for p in (release, local)}
        if code != 0 or before != after or (out / "catalog.json").read_bytes() != raw:
            raise DisputeError("D-TABLETOP", "the next-catalog run changed historic or local files or differed from the dry run")
    finally:
        import shutil
        shutil.rmtree(workdir, ignore_errors=True)
    by_id = {r["id"]: r for r in records}
    return {
        "tabletop_version": 1,
        "scenario": "Report a disputed package hash, withhold it from the next catalog, publish a privacy-safe notice, then uphold or reinstate through review.",
        "previous_catalog": receipt["previous"],
        "next_catalog": receipt["next"],
        "cases": [{
            "id": r["id"], "status": r["status"], "basis": r["basis"],
            "audit_events": [a["event"] for a in r["audit"]], "audit_head": r["audit"][-1]["hash"],
            "evidence": [{"id": e["id"], "sha256": e["sha256"]} for e in r["evidence"]],
            "packages": [{"id": p["id"], "version": p["version"], "sha256": p["sha256"]} for p in r["packages"]],
            "catalog": r["catalog"],
        } for r in records],
        "removed": [{**item, "reason": by_id[item["advisory"]]["summary"],
                     "evidence": [{"id": e["id"], "sha256": e["sha256"]} for e in by_id[item["advisory"]]["evidence"]]}
                    for item in receipt["removed"]],
        "kept": [e["id"] + " " + e["version"] for e in json.loads(raw)["entries"]],
        "historic_and_local_files": "unchanged",
        "local_files": "untouched",
        "public_notices": "omit private proof; each states that offline copies keep working until the client refreshes",
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    commands = parser.add_subparsers(dest="command", required=True)
    checker = commands.add_parser("check", help="validate dispute records, audit chains and privacy")
    checker.add_argument("--dir", type=Path, default=RECORDS)
    checker.add_argument("--base", help="git revision whose committed records must only be appended to")
    sealer = commands.add_parser("seal", help="recompute the audit hash chain of a record after appending events")
    sealer.add_argument("record", type=Path)
    tab = commands.add_parser("tabletop", help="replay the fixture tabletop")
    tab.add_argument("--out", type=Path)
    tab.add_argument("--check", action="store_true", help="compare with the committed tabletop record")
    args = parser.parse_args(argv)
    try:
        if args.command == "check":
            errors, notes = check(args.dir, args.base)
            for error in errors:
                print(f"ERROR {error}", file=sys.stderr)
            if errors:
                print(f"FAIL: {len(errors)} rights dispute record error(s).", file=sys.stderr)
                return 1
            print(f"PASS: {'; '.join(notes)}.")
            return 0
        if args.command == "seal":
            record = strict_load(args.record)
            args.record.write_text(json.dumps(seal(record), indent=2) + "\n", encoding="utf-8", newline="\n")
            print(f"PASS: sealed {len(record['audit'])} audit event(s) of {record['id']}.")
            return 0
        report = tabletop()
        text = json.dumps(report, indent=2) + "\n"
        if args.check:
            if TABLETOP.read_text(encoding="utf-8") != text:
                print("FAIL: reviews/moderation/rights-tabletop-2026-12-15.json is stale; rerun the tabletop.", file=sys.stderr)
                return 1
        elif args.out:
            args.out.write_text(text, encoding="utf-8", newline="\n")
        print(f"PASS: tabletop removed {len(report['removed'])} hash(es), kept {len(report['kept'])}; historic and local files unchanged.")
        return 0
    except (DisputeError, OSError, KeyError, ValueError) as exc:
        print(f"FAIL: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
