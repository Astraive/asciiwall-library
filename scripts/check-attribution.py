#!/usr/bin/env python3
"""Per-asset rights ledger validator with privacy-preserving provenance (LLEG-002).

Every wallpaper recipe carries ``rights.json``: one record per asset that can reach a package, a
static preview or a release (scene, presets, sources, derivatives, fonts, previews, fallbacks and
license texts). This checker cross-checks that ledger against the actual bytes, the
``manifest-source.json`` inventory and ``license_files``, the ``assets.lock.json`` fetched inputs and
``attribution.md``, and runs every record through the compatible-license decision table
(``scripts/check-license-policy.py``, LLEG-001).

Each failure has a stable ``RL-...`` code, the asset it concerns and the action that fixes it:

* ``RL-LEDGER``          ledger missing, not strict JSON, or a record outside the closed shape;
* ``RL-MISSING-RECORD``  an inventoried, licensed, fetched or preset asset has no ledger record;
* ``RL-UNDECLARED``      a ledger record or recipe file is not part of the declared inventory;
* ``RL-DIGEST``          a record's ``sha256`` is not the asset's actual bytes (or its lock digest);
* ``RL-LICENSE-MISMATCH`` ledger, manifest or lock disagree about an asset's license;
* ``RL-LICENSE-TEXT``    the license text is missing, not shipped in ``license_files`` or empty;
* ``RL-POLICY``          the license decision table does not accept the record (``L-...`` reasons);
* ``RL-ATTRIBUTION``     required credit or modification notices do not survive into the manifest
  asset ``attribution`` (packed with the package) and ``attribution.md``;
* ``RL-PRIVATE``         personal data or permission proof appears in public metadata, or a private
  evidence reference is not bound to the asset's immutable hash;
* ``RL-CONSENT``         an identifiable person lacks a private subject-consent reference.

Private permission proof never enters the repository: a record may only reference it by
``evidence_sha256`` (the digest of the document maintainers hold in custody), bound to the asset's
``sha256``. ``--sidecar`` exports the public plain-text attribution sidecar that travels next to a
release's static preview PNG; it contains credits and obligations only.

A pass is not legal sign-off or proof of ownership: it means the declarations are complete,
consistent and inside the written policy, ready for human curation. Stdlib only; executes nothing.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
from pathlib import Path
import re
import sys
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
WALLPAPERS = ROOT / "wallpapers"
LEDGER = "rights.json"
MAX_LEDGER_BYTES = 256 * 1024
MAX_RECORDS = 512
METADATA_FILES = {"manifest-source.json", "assets.lock.json", "engine-receipt.json", "attribution.md", LEDGER, "recipe.json",
                  "media-source.json"}
RECORD_KEYS = {
    "path", "sha256", "role", "origin", "author", "license", "evidence", "modifications", "redistribution",
    "attribution_text", "derived_from", "adaptation", "depicts_person", "source_category", "private_evidence",
}
RECORD_REQUIRED = {"path", "sha256", "role", "origin", "author", "license", "evidence", "modifications",
                   "redistribution", "attribution_text"}
PUBLIC_EVIDENCE_KEYS = {
    "author_declaration", "origin_url", "rights_holder", "license_file", "share_alike_review",
    "explicit_policy_approval", "custom_license_grants_redistribution", "authorization", "subject_consent",
}
PRIVATE_KINDS = {"permission", "subject-consent", "authorization", "license-grant"}
PRIVATE_KEYS = {"kind", "asset_sha256", "evidence_sha256", "custody"}
CUSTODY = {"maintainers"}
HEX64 = re.compile(r"^[0-9a-f]{64}$")
PORTABLE = re.compile(r"^[a-z0-9][a-z0-9._-]*(?:/[a-z0-9][a-z0-9._-]*)*$")
EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+")
PHONE = re.compile(r"(?<![\w.])\+?\d[\d ()-]{8,}\d(?![\w.])")
LOCAL_PATH = re.compile(r"(?:^|[\s(\"'`])(?:[A-Za-z]:[\\/]|\\\\[^\\\s]|/(?:home|Users|root|tmp|var|mnt|private)/|~[\\/])")
SECRET_WORDS = re.compile(r"\b(?:passport|driver'?s licen[cs]e|social security|signature scan|signed release form|invoice number)\b", re.I)
ATTRIBUTION_CLASSES = {"cc-by", "cc-by-sa", "nc-nd", "license-ref", "branded-media"}


class Finding:
    __slots__ = ("code", "asset", "message", "action")

    def __init__(self, code: str, asset: str, message: str, action: str) -> None:
        self.code, self.asset, self.message, self.action = code, asset, message, action

    def __repr__(self) -> str:
        return f"{self.code} {self.asset}: {self.message} (action: {self.action})"

    def as_tuple(self) -> tuple[str, str]:
        return self.code, self.asset


def _load_script(filename: str):
    name = filename.removesuffix(".py").replace("-", "_")
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, Path(__file__).resolve().with_name(filename))
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def _strict(raw: bytes) -> Any:
    def unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for key, value in pairs:
            if key in result:
                raise ValueError(f"duplicate key {key!r}")
            result[key] = value
        return result

    def constant(name: str) -> Any:
        raise ValueError(f"{name} is not JSON")

    return json.loads(raw.decode("utf-8"), object_pairs_hook=unique, parse_constant=constant)


def _read_json(path: Path, limit: int) -> Any:
    with path.open("rb") as handle:
        raw = handle.read(limit + 1)
    if len(raw) > limit:
        raise ValueError(f"exceeds {limit} bytes")
    return _strict(raw)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def recipe_files(recipe: Path) -> list[str]:
    return sorted(path.relative_to(recipe).as_posix() for path in recipe.rglob("*") if path.is_file())


def _strings(value: Any, trail: str) -> list[tuple[str, str]]:
    if isinstance(value, str):
        return [(trail, value)]
    if isinstance(value, list):
        return [item for index, element in enumerate(value) for item in _strings(element, f"{trail}[{index}]")]
    if isinstance(value, dict):
        return [item for key, element in value.items() for item in _strings(element, f"{trail}.{key}")]
    return []


def privacy_findings(record: dict[str, Any], asset: str) -> list[Finding]:
    """Public ledger text may carry credits and origins, never personal data or permission proof."""
    findings: list[Finding] = []
    public = {key: value for key, value in record.items() if key != "private_evidence"}
    for trail, text in _strings(public, "$"):
        if trail.endswith(".origin_url"):
            continue
        for pattern, what in ((EMAIL, "an email address"), (PHONE, "a phone number"),
                              (LOCAL_PATH, "a creator-local path"), (SECRET_WORDS, "private permission proof")):
            if pattern.search(text):
                findings.append(Finding("RL-PRIVATE", asset, f"{trail} contains {what}",
                                        "remove it; keep proof in maintainer custody and reference it by evidence_sha256"))
                break
    evidence = record.get("evidence", {})
    if isinstance(evidence, dict) and evidence.get("private_proof_public") is True:
        findings.append(Finding("RL-PRIVATE", asset, "evidence marks private proof as published",
                                "move the proof to maintainer custody"))
    return findings


def _check_record_shape(record: Any, index: int, findings: list[Finding]) -> dict[str, Any] | None:
    where = f"rights.json $.assets[{index}]"
    if not isinstance(record, dict):
        findings.append(Finding("RL-LEDGER", where, "record must be an object", "rewrite the record"))
        return None
    path = record.get("path")
    asset = path if isinstance(path, str) else where
    unknown = sorted(set(record) - RECORD_KEYS)
    missing = sorted(RECORD_REQUIRED - set(record))
    if unknown or missing:
        findings.append(Finding("RL-LEDGER", asset, f"unknown fields {unknown} / missing fields {missing}",
                                "use exactly the closed ledger record fields (docs/licensing-and-review.md)"))
        return None
    if not isinstance(path, str) or not PORTABLE.fullmatch(path) or ".." in path.split("/"):
        findings.append(Finding("RL-LEDGER", where, "path must be a portable lowercase recipe path", "fix the path"))
        return None
    if not isinstance(record["sha256"], str) or not HEX64.fullmatch(record["sha256"]):
        findings.append(Finding("RL-LEDGER", asset, "sha256 must be 64 lowercase hex", "record the asset's SHA-256"))
        return None
    for key in ("author", "license", "modifications", "redistribution", "attribution_text", "role", "origin"):
        if not isinstance(record[key], str) or not record[key].strip() or len(record[key]) > 1000:
            findings.append(Finding("RL-LEDGER", asset, f"{key} must be non-empty text of at most 1000 characters",
                                    f"declare {key}"))
            return None
    evidence = record["evidence"]
    if not isinstance(evidence, dict) or set(evidence) - PUBLIC_EVIDENCE_KEYS - {"private_proof_public"}:
        findings.append(Finding("RL-LEDGER", asset, f"evidence keys must come from {sorted(PUBLIC_EVIDENCE_KEYS)}",
                                "keep only public evidence flags; reference private proof by digest"))
        return None
    if "derived_from" in record and (not isinstance(record["derived_from"], str)):
        findings.append(Finding("RL-LEDGER", asset, "derived_from names one ledger path", "fix derived_from"))
        return None
    for flag in ("adaptation", "depicts_person"):
        if flag in record and not isinstance(record[flag], bool):
            findings.append(Finding("RL-LEDGER", asset, f"{flag} must be true or false", f"fix {flag}"))
            return None
    private = record.get("private_evidence", [])
    if not isinstance(private, list) or len(private) > 16:
        findings.append(Finding("RL-LEDGER", asset, "private_evidence must be a list of at most 16 references",
                                "fix private_evidence"))
        return None
    return record


def _check_private(record: dict[str, Any], asset: str, findings: list[Finding]) -> set[str]:
    kinds: set[str] = set()
    for index, reference in enumerate(record.get("private_evidence", [])):
        where = f"private_evidence[{index}]"
        if not isinstance(reference, dict) or set(reference) != PRIVATE_KEYS:
            findings.append(Finding("RL-PRIVATE", asset, f"{where} must hold exactly {sorted(PRIVATE_KEYS)}",
                                    "reference proof only by kind, digests and custody; never inline it"))
            continue
        if reference["kind"] not in PRIVATE_KINDS or reference["custody"] not in CUSTODY:
            findings.append(Finding("RL-PRIVATE", asset, f"{where} kind or custody is not recognized",
                                    f"kind one of {sorted(PRIVATE_KINDS)}, custody 'maintainers'"))
            continue
        if not isinstance(reference["evidence_sha256"], str) or not HEX64.fullmatch(reference["evidence_sha256"]):
            findings.append(Finding("RL-PRIVATE", asset, f"{where} evidence_sha256 must be 64 lowercase hex",
                                    "record the digest of the document held in custody"))
            continue
        if reference["asset_sha256"] != record["sha256"]:
            findings.append(Finding("RL-PRIVATE", asset, f"{where} is bound to another asset hash",
                                    "re-bind the evidence to this asset's current sha256 after review"))
            continue
        kinds.add(reference["kind"])
    return kinds


def submission_for(record: dict[str, Any], records: dict[str, dict[str, Any]], depth: int = 0) -> dict[str, Any]:
    """Maps a ledger record onto the LLEG-001 decision-table submission shape."""
    evidence = {key: value for key, value in record["evidence"].items()}
    evidence["attribution_text"] = record["attribution_text"]
    if record["modifications"].strip().lower() not in {"none", "none after rendering"}:
        evidence["modifications"] = record["modifications"]
    submission: dict[str, Any] = {
        "asset": record["path"], "role": record["role"], "origin": record["origin"],
        "license": record["license"], "evidence": evidence,
    }
    for key in ("adaptation", "depicts_person", "source_category"):
        if key in record:
            submission[key] = record[key]
    parent = records.get(record.get("derived_from", ""))
    if parent is not None and depth < 8 and parent["origin"] != "original":
        submission["derived_from"] = submission_for(parent, records, depth + 1)
    return submission


def requires_credit(record: dict[str, Any], records: dict[str, dict[str, Any]]) -> bool:
    """True when the accepted license obliges visible credit that must survive packing and export."""
    if record.get("role") == "license-text":
        return False
    decision = _load_script("check-license-policy.py").evaluate(submission_for(record, records))
    return decision.policy_class in ATTRIBUTION_CLASSES or (decision.policy_class == "original"
                                                            and record["license"] != "CC0-1.0")


def _license_text_ok(recipe: Path, name: str) -> bool:
    path = recipe / name
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        return False
    return len(text.strip()) >= 64 and "TODO" not in text and "placeholder" not in text.lower()


def ledger_findings(recipe: Path) -> list[Finding]:
    """Validates ``recipe/rights.json`` against bytes, inventory, lock, license texts and policy."""
    findings: list[Finding] = []
    policy = _load_script("check-license-policy.py")
    try:
        ledger = _read_json(recipe / LEDGER, MAX_LEDGER_BYTES)
    except FileNotFoundError:
        return [Finding("RL-LEDGER", LEDGER, "no rights ledger", "add rights.json with one record per asset")]
    except (OSError, UnicodeError, ValueError) as exc:
        return [Finding("RL-LEDGER", LEDGER, f"not strict bounded JSON ({exc})", "fix the ledger JSON")]
    if not isinstance(ledger, dict) or set(ledger) != {"ledger_version", "assets"} or ledger["ledger_version"] != 1:
        return [Finding("RL-LEDGER", LEDGER, "ledger must be {ledger_version: 1, assets: [...]}", "fix the ledger root")]
    raw_records = ledger["assets"]
    if not isinstance(raw_records, list) or not 1 <= len(raw_records) <= MAX_RECORDS:
        return [Finding("RL-LEDGER", LEDGER, f"assets must hold 1..{MAX_RECORDS} records", "fix the ledger")]

    try:
        manifest = _read_json(recipe / "manifest-source.json", 1 << 20)
        lock = _read_json(recipe / "assets.lock.json", 1 << 20)
    except (OSError, UnicodeError, ValueError) as exc:
        return [Finding("RL-LEDGER", "manifest-source.json", f"cannot read inventory ({exc})", "fix the recipe inputs")]
    manifest_assets = {a.get("path"): a for a in manifest.get("assets", []) if isinstance(a, dict)}
    license_files = [name for name in manifest.get("license_files", []) if isinstance(name, str)]
    fetched = {f.get("path"): f for f in lock.get("fetched", []) if isinstance(f, dict)}
    files = recipe_files(recipe)
    presets = {name for name in files if name.startswith("presets/")}
    scene = manifest.get("source", {}).get("path") if isinstance(manifest.get("source"), dict) else None

    records: dict[str, dict[str, Any]] = {}
    for index, raw in enumerate(raw_records):
        record = _check_record_shape(raw, index, findings)
        if record is None:
            continue
        if record["path"] in records:
            findings.append(Finding("RL-LEDGER", record["path"], "duplicate ledger record", "keep one record per asset"))
            continue
        records[record["path"]] = record

    required = set(manifest_assets) | set(license_files) | set(fetched) | presets | ({scene} if scene else set())
    for path in sorted(required - set(records)):
        findings.append(Finding("RL-MISSING-RECORD", path, "asset has no rights ledger record",
                                "add a record with origin, author, license, evidence, modifications and attribution"))
    for path in sorted(set(files) - required - METADATA_FILES):
        findings.append(Finding("RL-UNDECLARED", path, "recipe file is not in the manifest inventory, license files, "
                                "asset lock or presets", "declare it in manifest-source.json or remove it"))

    for path, record in sorted(records.items()):
        if path not in required:
            findings.append(Finding("RL-UNDECLARED", path, "ledger names an asset outside the declared inventory",
                                    "remove the record or declare the asset"))
            continue
        if path in fetched:
            if record["sha256"] != fetched[path].get("sha256"):
                findings.append(Finding("RL-DIGEST", path, "ledger sha256 differs from the locked digest",
                                        "re-review the asset and update the ledger and lock together"))
        elif (recipe / path).is_file():
            if record["sha256"] != _sha256(recipe / path):
                findings.append(Finding("RL-DIGEST", path, "ledger sha256 is not the asset's actual bytes",
                                        "re-review the changed asset and record its new sha256"))
        else:
            findings.append(Finding("RL-MISSING-RECORD", path, "asset bytes are missing", "add the asset or drop it"))
        findings.extend(privacy_findings(record, path))
        kinds = _check_private(record, path, findings)

        if path in manifest_assets and manifest_assets[path].get("license") != record["license"]:
            findings.append(Finding("RL-LICENSE-MISMATCH", path,
                                    f"manifest declares {manifest_assets[path].get('license')!r}, ledger {record['license']!r}",
                                    "declare one license for the asset in both places"))
        if path in fetched and fetched[path].get("license_ref") != path:
            findings.append(Finding("RL-LICENSE-MISMATCH", path, "lock license_ref does not point at this ledger record",
                                    "set license_ref to the asset path"))

        license_file = record["evidence"].get("license_file")
        if record["role"] == "license-text":
            if record["origin"] != "third-party" or not str(record["evidence"].get("origin_url", "")).startswith("https://") \
                    or not record["evidence"].get("rights_holder") or record["modifications"].strip().lower() != "none":
                findings.append(Finding("RL-LICENSE-TEXT", path, "a license text needs its canonical https origin, "
                                        "rights holder and no modifications", "reproduce the official text verbatim"))
            if path not in license_files:
                findings.append(Finding("RL-LICENSE-TEXT", path, "license text is not listed in license_files",
                                        "list it so it ships inside the package"))
            if not _license_text_ok(recipe, path):
                findings.append(Finding("RL-LICENSE-TEXT", path, "license text is missing, empty or a placeholder",
                                        "commit the full license text"))
            continue

        if not isinstance(license_file, str) or license_file not in records or records[license_file]["role"] != "license-text":
            findings.append(Finding("RL-LICENSE-TEXT", path, "evidence.license_file must name a license-text record",
                                    "ship the full license text and reference it"))
        elif license_file not in license_files and (path in manifest_assets):
            findings.append(Finding("RL-LICENSE-TEXT", path, f"{license_file} is not shipped in license_files",
                                    "add it to manifest-source.json license_files"))
        elif records[license_file]["license"] != record["license"]:
            findings.append(Finding("RL-LICENSE-TEXT", path, f"{license_file} documents {records[license_file]['license']!r}",
                                    "reference the text of the asset's own license"))
        if record["license"].startswith("LicenseRef-") and not (isinstance(license_file, str) and _license_text_ok(recipe, license_file)):
            findings.append(Finding("RL-LICENSE-TEXT", path, "LicenseRef needs its actual license text",
                                    "commit the full custom license text"))

        if record.get("depicts_person") is True and ("subject-consent" not in kinds or record["evidence"].get("subject_consent") is not True):
            findings.append(Finding("RL-CONSENT", path, "an identifiable person needs a private subject-consent reference",
                                    "obtain consent, keep it in custody and reference it by evidence_sha256"))

        decision = policy.evaluate(submission_for(record, records))
        if decision.outcome != "accept":
            detail = ", ".join(decision.reasons)
            missing = f"; missing {', '.join(decision.missing_evidence)}" if decision.missing_evidence else ""
            findings.append(Finding("RL-POLICY", path, f"license policy outcome {decision.outcome} ({detail}{missing})",
                                    "supply the evidence or obtain the recorded maintainer decision the policy names"))
        elif decision.policy_class in ATTRIBUTION_CLASSES or (decision.policy_class == "original" and record["license"] != "CC0-1.0"):
            _check_credit_survives(recipe, record, manifest_assets.get(path), findings)
        if (record.get("adaptation") or "derived_from" in record) and record["modifications"].strip().lower() == "none":
            parent = records.get(record.get("derived_from", ""))
            if parent is not None and parent["origin"] != "original":
                findings.append(Finding("RL-ATTRIBUTION", path, "an adaptation of a third-party asset must state its modifications",
                                        "describe what was changed (for example: converted to ASCII, cropped)"))
        if "derived_from" in record and record["derived_from"] not in records:
            findings.append(Finding("RL-MISSING-RECORD", path, f"derived_from {record['derived_from']!r} has no ledger record",
                                    "add the source asset's record"))
    return findings


def _check_credit_survives(recipe: Path, record: dict[str, Any], manifest_asset: dict[str, Any] | None,
                           findings: list[Finding]) -> None:
    path, credit = record["path"], record["attribution_text"]
    if manifest_asset is not None and credit not in str(manifest_asset.get("attribution", "")):
        findings.append(Finding("RL-ATTRIBUTION", path, "the manifest asset attribution does not carry the required credit",
                                "copy attribution_text into the manifest asset's attribution so it is packed"))
    try:
        text = (recipe / "attribution.md").read_text(encoding="utf-8")
    except OSError:
        text = ""
    if credit not in text:
        findings.append(Finding("RL-ATTRIBUTION", path, "attribution.md does not show the required credit",
                            "add the attribution_text verbatim to attribution.md"))
    modifications = record["modifications"].strip()
    if modifications.lower() not in {"none", "none after rendering"} and modifications not in text:
        findings.append(Finding("RL-ATTRIBUTION", path, "attribution.md does not state the modifications",
                                "add the modification notice verbatim to attribution.md"))


def export_sidecar(recipe: Path) -> bytes:
    """Public plain-text attribution sidecar (credits, licenses, modifications; never private proof)."""
    ledger = _read_json(recipe / LEDGER, MAX_LEDGER_BYTES)
    manifest = _read_json(recipe / "manifest-source.json", 1 << 20)
    lines = [
        f"{manifest.get('name', recipe.name)} {manifest.get('version', '')}".rstrip(),
        f"Package: {manifest.get('id', '')}",
        f"License: {manifest.get('license', '')}",
        "",
        "Per-asset credits (from the library rights ledger):",
    ]
    for record in sorted(ledger["assets"], key=lambda item: item["path"]):
        lines.append("")
        lines.append(f"- {record['path']}")
        lines.append(f"  Credit: {record['attribution_text']}")
        lines.append(f"  Author / rights holder: {record['author']}")
        lines.append(f"  License: {record['license']}"
                     + (f" (full text: {record['evidence']['license_file']})" if record["evidence"].get("license_file") else ""))
        if record["evidence"].get("origin_url"):
            lines.append(f"  Origin: {record['evidence']['origin_url']}")
        lines.append(f"  Modifications: {record['modifications']}")
        lines.append(f"  Redistribution: {record['redistribution']}")
    lines.append("")
    lines.append("Permission evidence, where required, is held privately by the library maintainers and is not published.")
    return ("\n".join(lines) + "\n").encode("utf-8")


def recipes() -> list[Path]:
    if not WALLPAPERS.is_dir():
        return []
    return sorted(path for path in WALLPAPERS.iterdir() if path.is_dir())


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("recipe", nargs="*", type=Path, help="recipe directories (default: every wallpapers/<slug>)")
    parser.add_argument("--sidecar", type=Path, help="write the public attribution sidecar of the single recipe")
    args = parser.parse_args(argv)
    targets = args.recipe or recipes()
    if args.sidecar and len(targets) != 1:
        parser.error("--sidecar needs exactly one recipe")
    failed = 0
    for recipe in targets:
        findings = ledger_findings(recipe)
        for finding in findings:
            print(f"ERROR {recipe.name}: {finding!r}", file=sys.stderr)
        failed += bool(findings)
        if not findings:
            print(f"PASS: {recipe.name}: rights ledger covers the inventory and passes the license policy.")
    if failed:
        print(f"FAIL: {failed} recipe(s) have rights ledger findings.", file=sys.stderr)
        return 1
    if args.sidecar:
        args.sidecar.write_bytes(export_sidecar(targets[0]))
        print(f"PASS: wrote attribution sidecar {args.sidecar}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
