#!/usr/bin/env python3
"""Compatible-license decision table for library asset submissions (LLEG-001).

``evaluate(submission)`` walks one asset declaration (artwork, media, font, audio, preview,
scene or license text) through the policy in ``docs/license-policy.md`` and returns a
``Decision``: an outcome, the policy class that matched, stable ``L-...`` reason codes, the
evidence the class requires and the obligations that travel with the asset.

Outcomes, from least to most blocking:

* ``accept``  - satisfies the explicit compatible distribution policy; may proceed to human
  curation (automated acceptance is never legal sign-off or proof of ownership);
* ``review``  - only a recorded maintainer policy decision can let it proceed;
* ``clarify`` - uncertain or incomplete; unpublishable until the missing evidence is supplied;
* ``reject``  - unpublishable under the policy.

License identifiers are declarations, not legal determinations, and no repository-level license
ever stands in for an asset's own license. Running this file checks every case under
``tests/license-fixtures/policy/`` against its expected decision. It executes nothing and reads
only those fixtures.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import json
from pathlib import Path
import re
import sys
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "license-fixtures" / "policy"
MAX_FIXTURE_BYTES = 64 * 1024

OUTCOMES = ("accept", "review", "clarify", "reject")
ROLES = {"scene", "preset", "source", "preview", "fallback", "font", "audio", "thumbnail", "license-text", "metadata"}
ORIGINS = {"original", "third-party", "unknown"}
SOURCE_CATEGORIES = {"search-engine", "stock-unattributed", "branded-media"}
SUBMISSION_KEYS = {
    "asset", "role", "origin", "license", "license_source", "source_category", "adaptation",
    "derived_from", "depicts_person", "evidence",
}
EVIDENCE_KEYS = {
    "author_declaration", "origin_url", "rights_holder", "license_file", "attribution_text",
    "modifications", "share_alike_review", "explicit_policy_approval",
    "custom_license_grants_redistribution", "authorization", "subject_consent",
    "private_proof_public",
}
ORIGINAL_LICENSES = {"CC0-1.0", "MIT", "CC-BY-4.0"}
CC_BY = {"CC-BY-4.0", "CC-BY-3.0"}
CC_BY_SA = {"CC-BY-SA-4.0", "CC-BY-SA-3.0"}
NC_ND = re.compile(r"^CC-BY(?:-SA)?-(?:NC|ND|NC-SA|NC-ND)-[0-9.]+$|^CC-BY-NC-ND-[0-9.]+$")
LICENSE_REF = re.compile(r"^LicenseRef-[A-Za-z0-9.-]+$")
UNCERTAIN = {"", "unknown", "noassertion", "none", "see website", "public domain?"}
SILENT_RELICENSE = {"inherit", "repository", "repository-license", "same-as-repository"}
SEARCH_HOSTS = re.compile(
    r"(^|\.)(google\.[a-z.]+|bing\.com|duckduckgo\.com|yandex\.[a-z.]+|baidu\.com|pinterest\.[a-z.]+)$"
)
LICENSE_FILE = re.compile(r"^licenses/[a-z0-9][a-z0-9.-]*\.txt$")

REASONS = {
    "L-ORIGINAL": "original work under a preferred license (CC0-1.0, MIT or CC-BY-4.0)",
    "L-CC0": "third-party CC0-1.0 dedication with a verifiable origin",
    "L-CC-BY": "CC BY: allowed with complete credit, origin, modification notice and full license text",
    "L-CC-BY-SA": "CC BY-SA: adaptations must be distributed under the same license; explicit share-alike review and maintainer approval required",
    "L-LICENSE-REF": "custom LicenseRef license: full text must grant redistribution and a maintainer must approve it",
    "L-NC-ND-EXCLUDED": "NonCommercial or NoDerivatives terms are excluded from the curated collection by default",
    "L-NC-ND-APPROVED": "NonCommercial or NoDerivatives terms intentionally approved by a recorded maintainer decision; never part of the default collection",
    "L-ND-ADAPTATION": "NoDerivatives terms forbid adaptations such as ASCII conversion",
    "L-NOT-IN-POLICY": "license is not in the compatible table; needs an explicit maintainer policy decision",
    "L-FONT-REVIEW": "font licenses need the embedded font redistribution review (LLEG-003)",
    "L-UNCERTAIN": "license or origin is uncertain; clarify before any publication",
    "L-MISSING-EVIDENCE": "required evidence is missing; supply it before publication",
    "L-SEARCH-ENGINE": "a search-engine result is not an origin or a license; always rejected",
    "L-UNATTRIBUTED-STOCK": "unattributed stock media has no verifiable license; always rejected",
    "L-BRANDED-UNAUTHORIZED": "branded film, TV, game or franchise media without actual authorization; always rejected",
    "L-BRANDED-AUTHORIZED": "branded media with a claimed authorization; a maintainer must verify it",
    "L-SILENT-RELICENSE": "the repository or metadata license never relicenses an asset; declare the asset's own license",
    "L-CONVERSION-KEEPS-RIGHTS": "ASCII conversion or adaptation does not extinguish the source's rights; the source is evaluated too",
    "L-SA-LICENSE-MISMATCH": "a share-alike source's adaptation must carry the same share-alike license",
    "L-NO-REDISTRIBUTION": "the license text does not grant redistribution",
    "L-CONSENT-MISSING": "an identifiable person needs recorded subject consent (kept private)",
    "L-PRIVATE-PROOF-EXPOSED": "private permission proof must stay outside public files; remove it before publication",
    "L-MALFORMED": "the submission declaration is malformed",
}

BASE_EVIDENCE = {
    "original": ("author_declaration", "license_file"),
    "cc0": ("origin_url", "license_file"),
    "cc-by": ("origin_url", "rights_holder", "attribution_text", "license_file"),
    "cc-by-sa": ("origin_url", "rights_holder", "attribution_text", "license_file", "share_alike_review"),
    "license-ref": ("origin_url", "rights_holder", "license_file", "custom_license_grants_redistribution"),
    "nc-nd": ("origin_url", "rights_holder", "attribution_text", "license_file"),
    "branded-media": ("origin_url", "rights_holder", "license_file", "authorization"),
    "not-in-policy": ("origin_url", "rights_holder", "license_file"),
}


@dataclass(frozen=True)
class Decision:
    outcome: str
    policy_class: str
    reasons: tuple[str, ...]
    required_evidence: tuple[str, ...] = ()
    missing_evidence: tuple[str, ...] = ()
    obligations: tuple[str, ...] = field(default_factory=tuple)

    def as_dict(self) -> dict[str, object]:
        return {
            "outcome": self.outcome,
            "policy_class": self.policy_class,
            "reasons": list(self.reasons),
            "required_evidence": list(self.required_evidence),
            "missing_evidence": list(self.missing_evidence),
            "obligations": list(self.obligations),
        }


def worse(a: str, b: str) -> str:
    return a if OUTCOMES.index(a) >= OUTCOMES.index(b) else b


def present(evidence: dict[str, object], key: str) -> bool:
    value = evidence.get(key)
    if key == "license_file":
        return isinstance(value, str) and bool(LICENSE_FILE.fullmatch(value))
    if key == "origin_url":
        return isinstance(value, str) and urlsplit(value).scheme == "https" and bool(urlsplit(value).hostname)
    if isinstance(value, bool):
        return value
    return isinstance(value, str) and bool(value.strip())


def malformed(detail: str) -> Decision:
    return Decision("reject", "malformed", ("L-MALFORMED",), obligations=(detail,))


def evaluate(submission: object) -> Decision:
    """Returns the policy decision for one asset declaration. Never raises on bad input."""
    if not isinstance(submission, dict):
        return malformed("submission must be an object")
    unknown = set(submission) - SUBMISSION_KEYS
    if unknown:
        return malformed(f"unknown submission keys {sorted(unknown)}")
    evidence = submission.get("evidence", {})
    if not isinstance(evidence, dict) or set(evidence) - EVIDENCE_KEYS:
        return malformed(f"evidence must be an object with keys from {sorted(EVIDENCE_KEYS)}")
    role = submission.get("role", "source")
    origin = submission.get("origin", "unknown")
    category = submission.get("source_category")
    if role not in ROLES or origin not in ORIGINS or (category is not None and category not in SOURCE_CATEGORIES):
        return malformed("role, origin or source_category is not a known value")

    license_id = submission.get("license")
    license_text = license_id.strip() if isinstance(license_id, str) else ""
    upstream: Decision | None = None
    if submission.get("derived_from") is not None:
        upstream = evaluate(submission["derived_from"])
    decision = classify(submission, evidence, role, origin, category, license_text, upstream)
    if evidence.get("private_proof_public") is True:
        decision = Decision(
            worse(decision.outcome, "reject"), decision.policy_class,
            decision.reasons + ("L-PRIVATE-PROOF-EXPOSED",), decision.required_evidence,
            decision.missing_evidence, decision.obligations,
        )
    if submission.get("depicts_person") is True and not present(evidence, "subject_consent"):
        decision = Decision(
            worse(decision.outcome, "clarify"), decision.policy_class,
            decision.reasons + ("L-CONSENT-MISSING",), decision.required_evidence + ("subject_consent",),
            decision.missing_evidence + ("subject_consent",), decision.obligations,
        )
    if upstream is not None:
        outcome = worse(decision.outcome, upstream.outcome)
        reasons = ("L-CONVERSION-KEEPS-RIGHTS",) + decision.reasons + tuple(
            reason for reason in upstream.reasons if reason not in decision.reasons
        )
        obligations = decision.obligations + tuple(f"source: {item}" for item in upstream.obligations)
        decision = Decision(outcome, decision.policy_class, reasons, decision.required_evidence,
                            decision.missing_evidence, obligations)
    return decision


def classify(
    submission: dict[str, object],
    evidence: dict[str, object],
    role: str,
    origin: str,
    category: object,
    license_text: str,
    upstream: Decision | None,
) -> Decision:
    origin_url = evidence.get("origin_url")
    host = urlsplit(origin_url).hostname or "" if isinstance(origin_url, str) else ""
    if category == "search-engine" or (host and SEARCH_HOSTS.search(host.lower())):
        return Decision("reject", "search-engine", ("L-SEARCH-ENGINE",))
    if category == "stock-unattributed":
        return Decision("reject", "stock-unattributed", ("L-UNATTRIBUTED-STOCK",))
    if category == "branded-media":
        if not present(evidence, "authorization"):
            return Decision("reject", "branded-media", ("L-BRANDED-UNAUTHORIZED",))
        return with_evidence("branded-media", evidence, "review", ("L-BRANDED-AUTHORIZED",),
                             ("maintainer verifies the authorization covers redistribution in packages",))
    if submission.get("license_source") == "repository" or license_text.lower() in SILENT_RELICENSE:
        return Decision("reject", "silent-relicense", ("L-SILENT-RELICENSE",))
    if origin == "unknown" or license_text.lower() in UNCERTAIN:
        return Decision("clarify", "uncertain", ("L-UNCERTAIN",),
                        ("origin_url", "rights_holder", "license_file"))

    adaptation = submission.get("adaptation") is True or upstream is not None
    if upstream is not None and upstream.policy_class == "cc-by-sa":
        source_license = submission["derived_from"].get("license") if isinstance(submission["derived_from"], dict) else None
        if license_text != source_license:
            return Decision("reject", "cc-by-sa", ("L-SA-LICENSE-MISMATCH",))
    if upstream is not None and upstream.policy_class == "nc-nd" and "-ND-" in str(
        submission["derived_from"].get("license", "")
    ):
        return Decision("reject", "nc-nd", ("L-ND-ADAPTATION",))

    if origin == "original" and license_text in ORIGINAL_LICENSES:
        obligations = ("credit the author as declared",) if license_text != "CC0-1.0" else ()
        return with_evidence("original", evidence, "accept", ("L-ORIGINAL",), obligations)
    if license_text == "CC0-1.0":
        return with_evidence("cc0", evidence, "accept", ("L-CC0",), ())
    if license_text in CC_BY:
        extra = ("modifications",) if adaptation else ()
        return with_evidence(
            "cc-by", evidence, "accept", ("L-CC-BY",),
            ("show the attribution text wherever the asset is credited",
             "state modifications" if adaptation else "keep the license notice"),
            extra,
        )
    if license_text in CC_BY_SA:
        approved = present(evidence, "explicit_policy_approval")
        extra = ("modifications",) if adaptation else ()
        return with_evidence(
            "cc-by-sa", evidence, "accept" if approved else "review", ("L-CC-BY-SA",),
            ("distribute adaptations under the same share-alike license", "show the attribution text"),
            extra,
        )
    if NC_ND.fullmatch(license_text):
        if "-ND-" in license_text and adaptation:
            return Decision("reject", "nc-nd", ("L-ND-ADAPTATION",))
        if not present(evidence, "explicit_policy_approval"):
            return Decision("reject", "nc-nd", ("L-NC-ND-EXCLUDED",))
        return with_evidence("nc-nd", evidence, "accept", ("L-NC-ND-APPROVED",),
                             ("never part of the default curated collection", "honour the restriction in every channel"))
    if LICENSE_REF.fullmatch(license_text):
        if evidence.get("custom_license_grants_redistribution") is False:
            return Decision("reject", "license-ref", ("L-NO-REDISTRIBUTION",))
        approved = present(evidence, "explicit_policy_approval")
        return with_evidence("license-ref", evidence, "accept" if approved else "review", ("L-LICENSE-REF",),
                             ("ship the full custom license text with the asset",))
    if role == "font":
        return with_evidence("not-in-policy", evidence, "review", ("L-FONT-REVIEW",),
                             ("respect reserved font names", "ship the full font license"))
    return with_evidence("not-in-policy", evidence, "review", ("L-NOT-IN-POLICY",), ())


def with_evidence(
    policy_class: str,
    evidence: dict[str, object],
    outcome: str,
    reasons: tuple[str, ...],
    obligations: tuple[str, ...],
    extra: tuple[str, ...] = (),
) -> Decision:
    required = BASE_EVIDENCE[policy_class] + extra
    missing = tuple(key for key in required if not present(evidence, key))
    if missing:
        return Decision(worse(outcome, "clarify"), policy_class, reasons + ("L-MISSING-EVIDENCE",),
                        required, missing, obligations)
    return Decision(outcome, policy_class, reasons, required, (), obligations)


def load_fixture(path: Path) -> dict[str, object]:
    raw = path.read_bytes()
    if len(raw) > MAX_FIXTURE_BYTES:
        raise ValueError(f"{path.name}: exceeds {MAX_FIXTURE_BYTES} bytes")
    data = json.loads(raw.decode("utf-8"))
    if not isinstance(data, dict) or set(data) != {"case", "description", "submission", "expected"}:
        raise ValueError(f"{path.name}: fixture keys must be case, description, submission, expected")
    return data


def fixture_errors(directory: Path = FIXTURES) -> tuple[int, list[str]]:
    """Evaluates every policy fixture; returns (cases checked, mismatches)."""
    errors: list[str] = []
    paths = sorted(directory.glob("*.json"))
    if not paths:
        return 0, [f"{directory}: no license policy fixtures found"]
    for path in paths:
        try:
            fixture = load_fixture(path)
        except (OSError, UnicodeError, ValueError) as exc:
            errors.append(str(exc))
            continue
        expected = fixture["expected"]
        decision = evaluate(fixture["submission"])
        if decision.outcome != expected.get("outcome"):
            errors.append(f"{path.name}: outcome {decision.outcome} != expected {expected.get('outcome')} ({decision.reasons})")
        if expected.get("policy_class") not in (None, decision.policy_class):
            errors.append(f"{path.name}: policy class {decision.policy_class} != expected {expected['policy_class']}")
        for reason in expected.get("reasons", []):
            if reason not in decision.reasons:
                errors.append(f"{path.name}: missing reason {reason} in {decision.reasons}")
        for key in expected.get("missing_evidence", []):
            if key not in decision.missing_evidence:
                errors.append(f"{path.name}: expected missing evidence {key} in {decision.missing_evidence}")
    return len(paths), errors


def main(argv: list[str]) -> int:
    if len(argv) == 2:
        try:
            data = json.loads(Path(argv[1]).read_text(encoding="utf-8"))
        except (OSError, UnicodeError, ValueError) as exc:
            print(f"ERROR cannot read submission: {exc}", file=sys.stderr)
            return 2
        decision = evaluate(data.get("submission", data) if isinstance(data, dict) else data)
        print(json.dumps(decision.as_dict(), indent=2))
        return 0 if decision.outcome == "accept" else 1
    count, errors = fixture_errors()
    for error in errors:
        print(f"ERROR {error}", file=sys.stderr)
    if errors:
        print(f"FAIL: {len(errors)} license policy fixture mismatch(es).", file=sys.stderr)
        return 1
    print(f"PASS: {count} license policy fixture(s) match the decision table.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
