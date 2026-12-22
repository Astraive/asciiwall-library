#!/usr/bin/env python3
"""Read-only standard-library checks for Astraive/asciiwall-library.

Runs standalone on a fresh clone with zero sibling-repository imports and zero
dependency on external ../.issues planning files.
"""
from __future__ import annotations

from collections import Counter
import html
import importlib.util
import json
import os
from pathlib import Path
import re
import sys
from urllib.parse import unquote, urlsplit

ROOT = Path(__file__).resolve().parents[1]
EXCLUDED_DIRS = {".git", "__pycache__", "target"}
FORBIDDEN_FILES = {
    "publication-ledger.json",
    "publication-ledger.lock",
    "backlog-audit.json",
    "backlog-creation-ledger.json",
    "backlog-dependency-graph.md",
    "backlog-inventory.md",
    "backlog-requirement-traceability.md",
    "issue.json",
}
ART_INPUT_DIRS = ("wallpapers", "collections", "catalog", "packages")
# Ownership notes for blocked directories (LIB-001); every other file there still fails closed.
ART_DIR_NOTES = {"collections/README.md", "catalog/README.md"}
ART_EXTENSIONS = {".asciiwall", ".ascii-clip"}
REQUIRED_PIPELINE_PREREQS = (
    ("schemas/engine-schema-lock.json", "LIB-002 / PKG-001 (pinned engine packer & schema digests)"),
    ("scripts/resolve-assets.py", "LIB-004 (digest-pinned asset lock verification)"),
    ("scripts/check-attribution.py", "LLEG-002 (per-asset rights & attribution ledger validator)"),
    ("scripts/build-library.py", "LIB-003 / CLI-001 / PKG-010 (pinned engine package build & validate)"),
    ("scripts/validate-catalog.py", "CAT-002 (bounded static catalog semantic validation)"),
)
LF_REQUIRED_SUFFIXES = {".md", ".txt", ".json", ".yml", ".yaml", ".py", ".ps1", ".sh"}
LF_REQUIRED_NAMES = {".editorconfig", ".gitattributes", ".gitignore", "CODEOWNERS", "pre-commit", "commit-msg"}

LINK = re.compile(r"(?<!!)\[[^\]\n]*(?:\][^\]\n]*)?\]\(\s*(<[^>]+>|[^\s)]+)(?:\s+[\"'][^\n]*?[\"'])?\s*\)")
KEBAB_MD = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*\.md$")
USES_LINE = re.compile(r"^\s*(?:-\s*)?uses\s*:\s*([^\s#]+)")
SHA_PIN = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)*@[0-9a-f]{40}$")
UNSAFE_EXPR = re.compile(
    r"\$\{\{\s*github\.(?:event\.(?:pull_request\.(?:title|body)|issue\.(?:title|body)|comment\.body|commits\[\d+\]\.message)|head_ref)\s*\}\}"
)
EXTERNAL_ISSUES_URL = re.compile(
    r"https?://github\.com/Astraive/asciiwall(?:-library)?/(?:blob|tree)/[^/\s)]+/\.issues(?:/|$)",
    re.IGNORECASE,
)


def unfenced(text: str) -> str:
    lines: list[str] = []
    fence: str | None = None
    for line in text.splitlines():
        match = re.match(r"^ {0,3}(`{3,}|~{3,})(.*)$", line)
        if fence:
            if match and match[1][0] == fence[0] and len(match[1]) >= len(fence) and not match[2].strip():
                fence = None
            lines.append("")
        elif match:
            fence = match[1]
            lines.append("")
        else:
            lines.append(line)
    return "\n".join(lines)


def headings(text: str) -> list[tuple[int, str, int]]:
    lines = unfenced(text).splitlines()
    result: list[tuple[int, str, int]] = []
    for index, line in enumerate(lines):
        match = re.match(r"^ {0,3}(#{1,6})\s+(.+?)\s*#*\s*$", line)
        if match:
            result.append((len(match[1]), match[2], index))
        elif index and re.fullmatch(r" {0,3}(?:=+|-+)\s*", line) and lines[index - 1].strip():
            result.append((1 if "=" in line else 2, lines[index - 1].strip(), index - 1))
    return result


def anchors(text: str) -> set[str]:
    counts: Counter[str] = Counter()
    found: set[str] = set()
    for _, heading, _ in headings(text):
        normalized = html.unescape(re.sub(r"<[^>]+>", "", heading)).lower().replace(" ", "-")
        base = re.sub(r"[^\w\-]", "", normalized)
        suffix = "" if not counts[base] else f"-{counts[base]}"
        found.add(base + suffix)
        counts[base] += 1
    return found


def no_duplicate_keys(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key {key!r}")
        result[key] = value
    return result


def repository_files() -> tuple[list[Path], list[str]]:
    files: list[Path] = []
    errors: list[str] = []
    for directory, dirs, names in os.walk(ROOT, followlinks=False):
        current = Path(directory)
        for name in dirs:
            path = current / name
            relative = path.relative_to(ROOT).as_posix()
            if name == ".issues":
                errors.append(f"{relative}: external backlog directory must stay outside the repository")
            elif path.is_symlink() and name not in EXCLUDED_DIRS:
                errors.append(f"{relative}: symlinked repository directories are not allowed")
        dirs[:] = sorted(name for name in dirs if name not in EXCLUDED_DIRS and name != ".issues" and not (current / name).is_symlink())
        for name in sorted(names):
            path = current / name
            relative = path.relative_to(ROOT).as_posix()
            if name in FORBIDDEN_FILES:
                errors.append(f"{relative}: forbidden external backlog artifact; keep it outside the repository")
            if path.is_symlink():
                errors.append(f"{relative}: symlinked repository files are not checked or allowed")
                continue
            if path.is_file():
                files.append(path)
    return files, errors


def check_text_encoding_and_lf(path: Path, relative: str, errors: list[str]) -> str | None:
    try:
        raw = path.read_bytes()
    except OSError as exc:
        errors.append(f"{relative}: cannot read file ({exc})")
        return None
    if raw.startswith(b"\xef\xbb\xbf"):
        errors.append(f"{relative}: UTF-8 BOM is disallowed; use UTF-8 without BOM")
        return None
    try:
        text = raw.decode("utf-8")
    except UnicodeError as exc:
        errors.append(f"{relative}: invalid UTF-8 ({exc})")
        return None
    if path.suffix.lower() in LF_REQUIRED_SUFFIXES or path.name in LF_REQUIRED_NAMES or ".githooks" in path.relative_to(ROOT).parts:
        if b"\r\n" in raw:
            errors.append(f"{relative}: CRLF line endings found; repository policy requires LF")
    return text


def without_inline_code(text: str) -> str:
    """Mask CommonMark backtick spans without changing link offsets or newlines."""
    runs = list(re.finditer(r"`+", text))
    masked = list(text)
    index = 0
    while index < len(runs):
        opening = runs[index]
        start, width = opening.start(), len(opening[0])
        previous = start - 1
        while previous >= 0 and text[previous] == "\\":
            previous -= 1
        if (start - previous - 1) % 2:
            start += 1
            width -= 1
        if width:
            closing = next(
                (candidate for candidate in range(index + 1, len(runs))
                 if len(runs[candidate][0]) == width),
                None,
            )
            if closing is not None:
                for position in range(start, runs[closing].end()):
                    if masked[position] != "\n":
                        masked[position] = " "
                index = closing + 1
                continue
        index += 1
    return "".join(masked)


def check_markdown(path: Path, relative: str, text: str, errors: list[str]) -> None:
    rel_parts = path.relative_to(ROOT).parts
    if rel_parts[0] == "docs":
        for part in rel_parts[1:-1]:
            if not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", part):
                errors.append(f"{relative}: docs subdirectory {part!r} must be lowercase kebab-case")
        if not KEBAB_MD.fullmatch(path.name):
            errors.append(f"{relative}: docs Markdown filename must be lowercase kebab-case")

    lines = text.splitlines()
    fence: tuple[str, int] | None = None
    for line in lines:
        match = re.match(r"^ {0,3}(`{3,}|~{3,})(.*)$", line)
        if fence is None:
            if match:
                fence = (match[1][0], len(match[1]))
        elif match and match[1][0] == fence[0] and len(match[1]) >= fence[1] and not match[2].strip():
            fence = None
    if fence is not None:
        errors.append(f"{relative}:{len(lines)}: unclosed Markdown code fence")

    body = without_inline_code(unfenced(text))
    if EXTERNAL_ISSUES_URL.search(body):
        errors.append(f"{relative}: links to external .issues as a GitHub URL; .issues stays outside Git")

    source_anchors = anchors(text)
    for link in LINK.finditer(body):
        raw_target = link.group(1).strip().strip("<>")
        parsed = urlsplit(raw_target)
        if parsed.scheme or parsed.netloc or raw_target.startswith("//"):
            continue
        if not parsed.path and not parsed.fragment:
            continue
        target_text = unquote(parsed.path)
        target = (path.parent / target_text).resolve() if target_text else path.resolve()
        try:
            target.relative_to(ROOT)
        except ValueError:
            errors.append(f"{relative}: local link escapes repository: {raw_target}")
            continue
        if not target.exists() or not target.is_file():
            errors.append(f"{relative}: local link target does not exist: {raw_target}")
            continue
        if parsed.fragment:
            if target.suffix.lower() != ".md":
                errors.append(f"{relative}: fragment links are supported only for Markdown targets: {raw_target}")
                continue
            try:
                target_content = target.read_text(encoding="utf-8")
            except (OSError, UnicodeError) as exc:
                errors.append(f"{target.relative_to(ROOT).as_posix()}: cannot read UTF-8 Markdown ({exc})")
                continue
            target_anchors = source_anchors if target == path.resolve() else anchors(target_content)
            if unquote(parsed.fragment) not in target_anchors:
                errors.append(f"{relative}: fragment #{parsed.fragment} not found in {target.relative_to(ROOT).as_posix()}")


RELEASE_ENVIRONMENTS = {"library-release"}
RELEASE_WRITE_SCOPES = {"contents", "id-token", "attestations"}
# Code scanning uploads (CodeQL SARIF) write only analysis results, never code, releases or packages.
ANALYSIS_WRITE_SCOPES = {"security-events"}
WRITE_GRANT = re.compile(r"^\s*([a-z-]+)\s*:\s*write\b")


def yaml_block(lines: list[str], start: int) -> list[tuple[int, str]]:
    """``(index, line)`` of the indented block under the mapping key at ``lines[start]``."""
    indent = len(lines[start]) - len(lines[start].lstrip(" "))
    block = []
    for index in range(start + 1, len(lines)):
        line = lines[index]
        if not line.strip():
            continue
        if len(line) - len(line.lstrip(" ")) <= indent:
            break
        block.append((index, line))
    return block


def workflow_triggers(lines: list[str]) -> set[str]:
    for index, line in enumerate(lines):
        match = re.match(r"^(?:on|\"on\"|'on'|true)\s*:\s*(.*)$", line)
        if not match:
            continue
        inline = match.group(1).strip()
        if inline:
            return {item.strip() for item in inline.strip("[]").split(",") if item.strip()}
        child_indent = None
        triggers = set()
        for _, child in yaml_block(lines, index):
            indent = len(child) - len(child.lstrip(" "))
            child_indent = indent if child_indent is None else child_indent
            if indent == child_indent:
                key = re.match(r"^\s*(?:-\s*)?([A-Za-z_]+)", child)
                if key:
                    triggers.add(key.group(1))
        return triggers
    return set()


def workflow_jobs(lines: list[str]) -> dict[str, list[tuple[int, str]]]:
    for index, line in enumerate(lines):
        if re.match(r"^jobs\s*:\s*$", line):
            jobs: dict[str, list[tuple[int, str]]] = {}
            block = yaml_block(lines, index)
            job_indent = min((len(l) - len(l.lstrip(" ")) for _, l in block), default=0)
            current = None
            for position, child in block:
                if len(child) - len(child.lstrip(" ")) == job_indent:
                    key = re.match(r"^\s*([A-Za-z0-9_-]+)\s*:", child)
                    current = key.group(1) if key else None
                    if current:
                        jobs[current] = []
                elif current:
                    jobs[current].append((position, child))
            return jobs
    return {}


def check_release_privileges(relative: str, lines: list[str], errors: list[str]) -> None:
    """LQA-001: write scopes exist only in a manually dispatched release workflow, only per job, only
    behind a protected deployment environment, and never with artifacts from another run."""
    jobs = workflow_jobs(lines)
    first_job = min((body[0][0] for body in jobs.values() if body), default=len(lines))
    for index, line in enumerate(lines[:first_job]):
        if re.match(r"^permissions\s*:", line):
            for _, child in yaml_block(lines, index):
                grant = WRITE_GRANT.match(child)
                if grant:
                    errors.append(f"{relative}: top-level permissions must be read-only ({grant.group(1)}: write); "
                                  "grant write per job behind a protected environment")
    triggers = workflow_triggers(lines)
    writing_jobs = []
    for name, body in jobs.items():
        body_lines = [line for _, line in body]
        job_indent = min((len(line) - len(line.lstrip(" ")) for line in body_lines), default=0)
        grants: list[str] = []
        environment = None
        for position, (index, line) in enumerate(body):
            indent = len(line) - len(line.lstrip(" "))
            if indent != job_indent:
                continue
            if re.match(r"^\s*permissions\s*:", line):
                grants += [m.group(1) for _, child in yaml_block(lines, index)
                           if (m := WRITE_GRANT.match(child)) and m.group(1) not in ANALYSIS_WRITE_SCOPES]
            env_match = re.match(r"^\s*environment\s*:\s*(\S*)", line)
            if env_match:
                value = env_match.group(1).strip("\"'")
                if not value:
                    named = [re.match(r"^\s*name\s*:\s*(\S+)", child) for _, child in yaml_block(lines, index)]
                    value = next((m.group(1).strip("\"'") for m in named if m), "")
                environment = value
        if not grants:
            continue
        writing_jobs.append(name)
        for scope in grants:
            if scope not in RELEASE_WRITE_SCOPES:
                errors.append(f"{relative}: {scope}: write is not permitted in any workflow (job {name})")
        if environment not in RELEASE_ENVIRONMENTS:
            errors.append(f"{relative}: job {name} grants write permissions without a protected deployment environment "
                          f"({sorted(RELEASE_ENVIRONMENTS)})")
    if writing_jobs and triggers != {"workflow_dispatch"}:
        errors.append(f"{relative}: write permissions are allowed only in a workflow_dispatch release workflow "
                      f"(triggers {sorted(triggers)})")
    if writing_jobs:
        text = "\n".join(lines)
        foreign = [value for value in re.findall(r"(?m)^\s*repository\s*:\s*(\S+)", text)
                   if value.strip("\"'") != "Astraive/asciiwall"]
        if re.search(r"(?m)^\s*(?:run-id|github-token)\s*:", text) or foreign:
            errors.append(f"{relative}: a release workflow must not consume artifacts or sources from other workflow "
                          "runs or repositories")


def check_yaml_and_workflow(relative: str, text: str, errors: list[str]) -> None:
    for line_no, line in enumerate(text.splitlines(), 1):
        if "\t" in line:
            errors.append(f"{relative}:{line_no}: YAML files must use spaces, not tabs")
    if not relative.startswith(".github/workflows/"):
        return

    stripped_lines = [line.split("#", 1)[0] for line in text.splitlines()]
    uncommented = "\n".join(stripped_lines)
    if re.search(r"(?m)^\s*pull_request_target\s*:", uncommented):
        errors.append(f"{relative}: pull_request_target is forbidden for untrusted library PR workflows")
    if not re.search(r"(?m)^\s*permissions\s*:", uncommented):
        errors.append(f"{relative}: workflow must declare least-privilege permissions")
    if re.search(r"(?m)^\s*permissions\s*:\s*write-all\b", uncommented):
        errors.append(f"{relative}: write-all workflow permissions are forbidden")
    check_release_privileges(relative, stripped_lines, errors)
    if not re.search(r"(?m)^\s*timeout-minutes\s*:", uncommented):
        errors.append(f"{relative}: workflow jobs must define timeout-minutes")
    # LQA-001: untrusted contribution code never meets release privileges.
    if re.search(r"(?m)^\s*workflow_run\s*:", uncommented):
        errors.append(f"{relative}: workflow_run is forbidden: a privileged follow-up must not consume untrusted PR artifacts")
    pr_triggered = ("pull_request" in workflow_triggers(stripped_lines)
                    or re.search(r"(?m)^\s*(?:-\s*)?pull_request\b", uncommented) is not None)
    if pr_triggered:
        for match in re.finditer(r"secrets\.([A-Za-z_][A-Za-z0-9_]*)", uncommented):
            if match.group(1) != "GITHUB_TOKEN":
                errors.append(f"{relative}: secrets.{match.group(1)} is not available to pull-request workflows; "
                              "signing material and release tokens live only in the protected release workflow")
        if re.search(r"secrets\s*:\s*inherit", uncommented):
            errors.append(f"{relative}: 'secrets: inherit' is forbidden in pull-request workflows")
        if re.search(r"(?m)^\s*environment\s*:", uncommented):
            errors.append(f"{relative}: deployment environments (and their secrets) are forbidden in pull-request workflows")
    if re.search(r"github\.event\.pull_request\.head\.(?:sha|ref)|github\.head_ref", uncommented) and re.search(
            r"(?m)^\s*ref\s*:\s*\$\{\{[^}]*(?:pull_request\.head|head_ref)", uncommented):
        errors.append(f"{relative}: checking out the PR head by ref is forbidden; use the default pull_request merge ref")
    for index, line in enumerate(stripped_lines):
        checkout = re.match(r"^(\s*)(-\s*)?uses\s*:\s*actions/checkout@", line)
        if not checkout:
            continue
        step_indent = len(checkout.group(1)) + (len(checkout.group(2)) if checkout.group(2) else 0)
        block = []
        for follow in stripped_lines[index + 1:]:
            if not follow.strip():
                continue
            indent = len(follow) - len(follow.lstrip(" "))
            if indent < step_indent or (indent <= step_indent and follow.lstrip().startswith("- ")):
                break
            block.append(follow)
        if not re.search(r"persist-credentials\s*:\s*false\b", "\n".join(block)):
            errors.append(f"{relative}:{index + 1}: actions/checkout must set persist-credentials: false")

    in_run = False
    run_indent = 0
    for line_no, line in enumerate(stripped_lines, 1):
        if in_run:
            if line.strip() and (len(line) - len(line.lstrip(" "))) <= run_indent:
                in_run = False
            elif UNSAFE_EXPR.search(line):
                errors.append(f"{relative}:{line_no}: pass untrusted GitHub event fields via env:, never inline in run:")
                continue
            else:
                continue
        uses_match = USES_LINE.match(line)
        if uses_match:
            action_ref = uses_match.group(1).strip().strip("\"'")
            if not action_ref.startswith("./") and not SHA_PIN.fullmatch(action_ref):
                errors.append(f"{relative}:{line_no}: action {action_ref!r} must be pinned to a 40-hex commit SHA")
        run_match = re.match(r"^(\s*)(?:-\s+)?run\s*:(.*)$", line)
        if run_match:
            inline = run_match.group(2).strip()
            if inline in ("|", "|-", "|+", ">", ">-", ">+"):
                in_run = True
                run_indent = len(run_match.group(1)) + (2 if re.match(r"^\s*-\s+run\b", line) else 0)
            elif UNSAFE_EXPR.search(inline):
                errors.append(f"{relative}:{line_no}: pass untrusted GitHub event fields via env:, never inline in run:")


def load_script(filename: str):
    name = filename.removesuffix(".py").replace("-", "_")
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / filename)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def load_recipe_checker():
    return load_script("check-recipe.py")


def check_foundation_contracts(errors: list[str]) -> list[str]:
    """Runs the L0 contract checks that need no engine checkout; returns summary notes."""
    notes: list[str] = []
    verify_engine = load_script("verify-engine.py")
    try:
        lock = verify_engine.load_lock()
        notes.append(f"engine pin {lock['engine']['commit'][:12]}")
    except verify_engine.PinError as exc:
        errors.append(f"schemas/engine-schema-lock.json: {exc}")
    count, policy_errors = load_script("check-license-policy.py").fixture_errors()
    errors.extend(f"license policy: {error}" for error in policy_errors)
    notes.append(f"{count} license policy case(s)")
    records, gate_errors = load_script("check-gate-signoff.py").signoff_errors()
    errors.extend(f"gate sign-off: {error}" for error in gate_errors)
    notes.append(f"{len(records)} gate record(s)")
    compat_errors, compat_notes = load_script("check-compatibility.py").check()
    errors.extend(f"compatibility matrix: {error}" for error in compat_errors)
    notes.extend(compat_notes)
    trust_root = load_script("trust-root.py")
    rotation = json.loads((ROOT / "tests" / "catalog-fixtures" / "rotation" / "cases.json").read_text(encoding="utf-8"))
    errors.extend(f"rotation drill corpus: {problem}" for problem in trust_root.check_cases(rotation))
    drill = json.loads((ROOT / "reviews" / "security" / "key-drill-2026-12-15.json").read_text(encoding="utf-8"))
    if drill.get("result") != "pass" or drill["drill"]["result"] != "pass" or drill["application_replay"]["result"] != "pass":
        errors.append("reviews/security/key-drill-2026-12-15.json: the recorded key drill must pass")
    notes.append(f"{len(rotation['cases'])} trust-root drill case(s)")
    moderation_errors, moderation_notes = load_script("check-moderation.py").check()
    errors.extend(f"moderation records: {error}" for error in moderation_errors)
    notes.extend(moderation_notes)
    dispute_errors, dispute_notes = load_script("check-rights-disputes.py").check()
    errors.extend(f"rights disputes: {error}" for error in dispute_errors)
    notes.extend(dispute_notes)
    bundle_errors, bundle_notes = load_script("build-offline-bundle.py").check()
    errors.extend(f"offline bundle: {error}" for error in bundle_errors)
    notes.extend(bundle_notes)
    font_errors, font_notes = load_script("check-fonts.py").check()
    errors.extend(f"font review: {error}" for error in font_errors)
    notes.extend(font_notes)
    notes.extend(check_l2_curation(errors))
    notes.extend(check_l3_release_evidence(errors))
    future_errors, future_notes = load_script("check-future-features.py").check()
    errors.extend(f"later-recipe readiness matrix: {error}" for error in future_errors)
    notes.extend(future_notes)
    clock_errors, clock_notes = load_script("check-day-night-clock.py").check()
    errors.extend(f"day-night-field clock contract: {error}" for error in clock_errors)
    notes.extend(clock_notes)
    maintenance_errors, maintenance_notes = load_script("maintenance-cycle.py").check()
    errors.extend(f"maintenance cycles: {error}" for error in maintenance_errors)
    notes.extend(maintenance_notes)
    return notes


def check_l3_release_evidence(errors: list[str]) -> list[str]:
    """L3 evidence records (LQA-004, LREL-001): a committed record must satisfy its honesty rules."""
    notes: list[str] = []
    record = ROOT / "reviews" / "gates" / "L3" / "conformance-windows.json"
    if record.is_file():
        try:
            document = json.loads(record.read_text(encoding="utf-8"))
        except ValueError as exc:
            errors.append(f"{record.relative_to(ROOT).as_posix()}: invalid JSON ({exc})")
            return notes
        problems = load_script("conformance-run.py").check_record(document)
        errors.extend(f"conformance evidence: {problem}" for problem in problems)
        kinds = document.get("source_kinds") or {}
        notes.append(f"LQA-004 conformance {document.get('result')} "
                     f"({sum(1 for k in kinds.values() if k.get('status') == 'pass')}/{len(kinds)} source kinds)")
    rehearsal = ROOT / "reviews" / "gates" / "L3" / "release-rehearsal.json"
    if rehearsal.is_file():
        try:
            document = json.loads(rehearsal.read_text(encoding="utf-8"))
        except ValueError as exc:
            errors.append(f"{rehearsal.relative_to(ROOT).as_posix()}: invalid JSON ({exc})")
            return notes
        problems = load_script("publish-library.py").check_rehearsal(document)
        errors.extend(f"release rehearsal: {problem}" for problem in problems)
        notes.append(f"LREL-001 rehearsal {document.get('result')} ({len(document.get('cases', []))} cases)")
    bom = ROOT / "reviews" / "gates" / "L3" / "release-candidate-1.0.json"
    if bom.is_file():
        try:
            document = json.loads(bom.read_text(encoding="utf-8"))
        except ValueError as exc:
            errors.append(f"{bom.relative_to(ROOT).as_posix()}: invalid JSON ({exc})")
            return notes
        notes_path = ROOT / "docs" / "releases" / "1-0-changelog.md"
        changelog = notes_path.read_text(encoding="utf-8") if notes_path.is_file() else ""
        problems = load_script("release-candidate.py").check(document, changelog, strict=False)
        errors.extend(f"1.0 candidate: {problem}" for problem in problems)
        notes.append(f"LREL-004 1.0 {document.get('status')} ({len(document.get('blockers', []))} open blocker(s))")
    return notes


def check_l2_curation(errors: list[str]) -> list[str]:
    """L2 recipe curation gates: human review records (LCOM-002), identity and clone checks
    (LQA-003) and preview/resource budgets (LQA-002). Returns summary notes."""
    count, review_errors, pending = load_script("check-reviews.py").review_findings()
    errors.extend(f"review records: {error}" for error in review_errors)
    duplicate_errors, flags = load_script("check-duplicates.py").duplicate_findings(ROOT)
    errors.extend(f"duplicates: {error}" for error in duplicate_errors)
    budgeted, budget_errors = load_script("check-budgets.py").budget_findings(ROOT)
    errors.extend(f"budgets: {error}" for error in budget_errors)
    media = load_script("generate-still-media.py")
    stills = media.image_recipes()
    for recipe in stills:
        errors.extend(f"generated still source: {finding}" for finding in media.check(recipe))
    return [f"{budgeted} recipe(s) within budget",
            f"{len(stills)} generated still source(s) reproduced from their records",
            f"{count} review record(s) ({len(pending)} pending a human reviewer)",
            f"{len(flags)} near-duplicate flag(s) for curation"]


def check_art_gate_fail_closed(files: list[Path], errors: list[str]) -> list[str]:
    """Rejects art/package/catalog inputs, except draft recipes verified by check-recipe.py.

    Returns the draft recipe directories admitted. Collection descriptors are admitted only when
    check-collections.py resolves every member to a receipt-verified recipe. Archives, catalogs and
    packages are release outputs built by the trusted workflow and are never committed.
    """
    recipes, recipe_errors = load_recipe_checker().recipe_errors()
    errors.extend(f"draft recipe gate: {error}" for error in recipe_errors)
    admitted = tuple(f"{recipe}/" for recipe in recipes)
    _, collection_errors = load_script("check-collections.py").collection_findings()
    errors.extend(f"collection gate: {finding}" for finding in collection_errors)
    art_inputs: list[str] = []
    for path in files:
        rel = path.relative_to(ROOT)
        if path.suffix.lower() in ART_EXTENSIONS:
            art_inputs.append(rel.as_posix())
        elif rel.as_posix() in ART_DIR_NOTES:
            continue
        elif len(rel.parts) == 2 and rel.parts[0] == "collections" and rel.suffix == ".json":
            continue  # validated (or reported) by the collection gate above
        elif rel.parts[0] in ART_INPUT_DIRS and not rel.as_posix().startswith(admitted):
            if not (rel.parts[0] == "wallpapers" and recipe_errors):
                art_inputs.append(rel.as_posix())
    if not art_inputs:
        return recipes

    missing = [
        f"{rel_path} ({ticket_desc})"
        for rel_path, ticket_desc in REQUIRED_PIPELINE_PREREQS
        if not (ROOT / rel_path).is_file()
    ]

    sample = ", ".join(art_inputs[:5])
    suffix = f" (+{len(art_inputs) - 5} more)" if len(art_inputs) > 5 else ""
    details = "; ".join(missing) if missing else "prerequisite-shaped files exist, but this foundation does not execute approved artifact validators"
    errors.append(
        f"art/package/catalog input(s) present [{sample}{suffix}] cannot be accepted before the L1 pipeline is implemented and invoked (fail-closed): "
        f"{details}. File presence alone is not verification."
    )
    return recipes


def main() -> int:
    files, errors = repository_files()
    markdown_files: list[Path] = []
    json_files: list[Path] = []
    yaml_files: list[Path] = []

    for path in files:
        relative = path.relative_to(ROOT).as_posix()
        suffix = path.suffix.lower()
        is_text = (
            suffix in LF_REQUIRED_SUFFIXES
            or path.name in LF_REQUIRED_NAMES
            or ".githooks" in path.relative_to(ROOT).parts
        )
        if not is_text:
            continue
        text = check_text_encoding_and_lf(path, relative, errors)
        if text is None:
            continue
        if suffix == ".md":
            markdown_files.append(path)
            check_markdown(path, relative, text, errors)
        elif suffix == ".json":
            json_files.append(path)
            try:
                json.loads(text, object_pairs_hook=no_duplicate_keys)
            except (json.JSONDecodeError, ValueError) as exc:
                errors.append(f"{relative}: invalid strict UTF-8 JSON ({exc})")
        elif suffix in {".yml", ".yaml"}:
            yaml_files.append(path)
            check_yaml_and_workflow(relative, text, errors)

    recipes = check_art_gate_fail_closed(files, errors)
    notes = check_foundation_contracts(errors)

    if errors:
        for error in errors:
            print(f"ERROR {error}", file=sys.stderr)
        print(f"FAIL: repository checks found {len(errors)} error(s).", file=sys.stderr)
        return 1

    print(
        f"PASS: checked {len(markdown_files)} Markdown, {len(yaml_files)} YAML, and {len(json_files)} JSON file(s); "
        f"{len(recipes)} receipt-verified draft recipe(s); {', '.join(notes)}; "
        "no external backlog artifacts or unvalidated art inputs."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
