#!/usr/bin/env python3
"""Trusted release boundary checks for ``.github/workflows/release.yml`` (LQA-001).

``preflight --environment NAME --release-tag TAG --sequence N --published-at T --expires-at T``
    Runs before any build, read-only. Refuses unless the run is on ``refs/heads/main`` at the
    branch's current head, ``main`` is a protected branch, the deployment environment exists with at
    least one required reviewer and a deployment-branch policy, the tag looks like
    ``library-YYYY.MM.DD[-N]`` and has no release yet, and the catalog inputs are well formed. A
    missing or unprotected environment is refused rather than auto-created by the first deployment,
    so the privileged job can never run without the approval a maintainer configured.

``verify --release DIR --commit SHA``
    The trusted re-check in the privileged job. It never trusts the build job's status. It
    re-validates every ArtifactReceipt against today's reviewed lock (curated recipe, two identical
    packs, engine validation, reviewed engine digest and identity), requires each receipt's library
    revision to be SHA (the protected commit this run checked out), re-hashes every package,
    preview and attribution file, re-verifies ``catalog/catalog.json`` against its receipt and the
    release files, and refuses any file in DIR that no receipt or catalog accounts for. On success it
    prints the publishable file list, one path per line.

GitHub API reads use ``GITHUB_API_URL`` (only ``https://api.github.com``), ``GITHUB_REPOSITORY``,
``GITHUB_REF``, ``GITHUB_SHA`` and the job's read-only ``GH_TOKEN``; responses are size- and
time-bounded. Nothing here writes, publishes or signs.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import sys
import urllib.error
import urllib.parse
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
API_ORIGIN = "https://api.github.com"
REPOSITORY = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
COMMIT = re.compile(r"^[0-9a-f]{40}$")
ENVIRONMENT = re.compile(r"^[a-z0-9][a-z0-9-]{0,62}$")
MAX_RESPONSE_BYTES = 1024 * 1024
TIMEOUT_SECONDS = 20
MAX_PUBLISHED_LIFETIME = 31 * 86400  # ascii_library::trust_root refuses longer catalogs (lifetime_too_long)
RELEASE_DIRS = ("packages", "previews", "attribution", "receipts", "catalog")


def load_script(filename: str):
    name = filename.replace("-", "_").removesuffix(".py")
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / filename)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


class GateError(Exception):
    pass


def api_get(path: str, token: str | None) -> dict | None:
    """GET ``API_ORIGIN + path``; ``None`` on 404. Bounded time and size; no redirects off-origin."""
    origin = os.environ.get("GITHUB_API_URL", API_ORIGIN).rstrip("/")
    if origin != API_ORIGIN:
        raise GateError(f"GITHUB_API_URL must be {API_ORIGIN}")
    request = urllib.request.Request(API_ORIGIN + path, headers={
        "Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "asciiwall-library-release-gate", **({"Authorization": f"Bearer {token}"} if token else {})})
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
            if urllib.parse.urlsplit(response.geturl()).netloc != "api.github.com":
                raise GateError("API response was redirected off api.github.com")
            body = response.read(MAX_RESPONSE_BYTES + 1)
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return None
        raise GateError(f"GET {path} failed with HTTP {exc.code}") from exc
    except (urllib.error.URLError, TimeoutError) as exc:
        raise GateError(f"GET {path} failed ({exc})") from exc
    if len(body) > MAX_RESPONSE_BYTES:
        raise GateError(f"GET {path} returned more than {MAX_RESPONSE_BYTES} bytes")
    document = json.loads(body.decode("utf-8"))
    if not isinstance(document, dict):
        raise GateError(f"GET {path} did not return an object")
    return document


def evaluate(context: dict, branch: dict | None, environment: dict | None, release: dict | None) -> list[str]:
    """Pure policy over the run context and the API documents; returns every refusal."""
    problems: list[str] = []
    if context["ref"] != "refs/heads/main":
        problems.append(f"releases run only from refs/heads/main, not {context['ref']!r}")
    if not COMMIT.match(context["sha"]):
        problems.append("GITHUB_SHA is not a 40-hex commit")
    if branch is None:
        problems.append("branch main was not found")
    else:
        if branch.get("protected") is not True:
            problems.append("branch main is not protected")
        head = (branch.get("commit") or {}).get("sha")
        if head != context["sha"]:
            problems.append(f"main moved to {head} after this run started at {context['sha']}; dispatch again")
    name = context["environment"]
    if environment is None:
        problems.append(f"deployment environment {name!r} does not exist; a maintainer must create it with required "
                        "reviewers before any release (docs/ci-and-release.md)")
    else:
        rules = environment.get("protection_rules") or []
        reviewers = [reviewer for rule in rules if isinstance(rule, dict) and rule.get("type") == "required_reviewers"
                     for reviewer in (rule.get("reviewers") or [])]
        if not reviewers:
            problems.append(f"environment {name!r} has no required reviewers")
        policy = environment.get("deployment_branch_policy")
        if not isinstance(policy, dict) or not (policy.get("protected_branches") or policy.get("custom_branch_policies")):
            problems.append(f"environment {name!r} does not restrict deployments to protected or selected branches")
    if release is not None:
        problems.append(f"a release named {context['tag']!r} already exists; packages and catalogs are immutable")
    return problems


def check_inputs(tag: str, sequence: str, published_at: str, expires_at: str) -> list[str]:
    build_catalog = load_script("build-catalog.py")
    validate_catalog = build_catalog.validate_catalog
    problems = []
    if not build_catalog.RELEASE_TAG.fullmatch(tag):
        problems.append("release tag must look like library-YYYY.MM.DD[-N]")
    if not re.fullmatch(r"[1-9][0-9]{0,8}", sequence):
        problems.append("sequence must be a positive integer")
    published, expires = validate_catalog.parse_utc(published_at), validate_catalog.parse_utc(expires_at)
    if published is None or expires is None:
        problems.append("published_at and expires_at must be real UTC instants")
    elif not published < expires <= published + MAX_PUBLISHED_LIFETIME:
        problems.append("expires_at must follow published_at by at most 31 days (the application's catalog "
                        "lifetime limit)")
    return problems


def preflight(environment: str, tag: str, sequence: str, published_at: str, expires_at: str) -> None:
    repository = os.environ.get("GITHUB_REPOSITORY", "")
    if not REPOSITORY.match(repository):
        raise GateError("GITHUB_REPOSITORY is missing or malformed")
    if not ENVIRONMENT.match(environment):
        raise GateError("environment name is malformed")
    problems = check_inputs(tag, sequence, published_at, expires_at)
    token = os.environ.get("GH_TOKEN") or None
    context = {"ref": os.environ.get("GITHUB_REF", ""), "sha": os.environ.get("GITHUB_SHA", ""),
               "environment": environment, "tag": tag}
    base = f"/repos/{repository}"
    branch = api_get(f"{base}/branches/main", token)
    env_doc = api_get(f"{base}/environments/{environment}", token)
    release = api_get(f"{base}/releases/tags/{urllib.parse.quote(tag, safe='')}", token) if not problems else None
    problems += evaluate(context, branch, env_doc, release)
    if problems:
        raise GateError("; ".join(problems))


def sha256_file(path: Path) -> tuple[str, int]:
    digest, size = hashlib.sha256(), 0
    with path.open("rb") as handle:
        while chunk := handle.read(1 << 20):
            digest.update(chunk)
            size += len(chunk)
    return digest.hexdigest(), size


def verify(release: Path, commit: str) -> list[str]:
    build_catalog = load_script("build-catalog.py")
    lock = load_script("verify-engine.py").load_lock()
    if not COMMIT.match(commit):
        raise GateError("--commit must be a 40-hex commit")
    release = release.resolve()
    accounted: set[str] = set()
    receipts = sorted((release / "receipts").glob("*.json")) if (release / "receipts").is_dir() else []
    if not receipts:
        raise GateError("no artifact receipts: nothing was built, nothing is published")
    try:
        for path in receipts:
            where = f"receipts/{path.name}"
            receipt = build_catalog.strict_json(build_catalog.read_bounded(path, build_catalog.MAX_RECEIPT_BYTES, where), where)
            build_catalog.check_receipt_shape(receipt, where, lock)
            if receipt["source"]["revision"] != commit:
                raise GateError(f"{where}: built from library revision {receipt['source']['revision']}, not the "
                                f"protected commit {commit}")
            accounted.add(where)
            for item in [receipt["artifact"], *receipt["previews"], receipt["attribution"]]:
                if sha256_file(release / item["path"]) != (item["sha256"], item["size"]):
                    raise GateError(f"{item['path']} does not match its receipt")
                accounted.add(item["path"])
        catalog, catalog_receipt = release / "catalog" / "catalog.json", release / "catalog" / "catalog-receipt.json"
        build_catalog.verify_release(catalog, release, catalog_receipt)
        recorded = build_catalog.strict_json(catalog_receipt.read_bytes(), "catalog-receipt.json")
        listed = {ref["path"]: ref["sha256"] for ref in recorded["artifact_receipts"]}
        for path in receipts:
            where = f"receipts/{path.name}"
            if listed.get(where) != hashlib.sha256(path.read_bytes()).hexdigest():
                raise GateError(f"{where} is not the receipt the catalog was built from")
        if set(listed) != {f"receipts/{path.name}" for path in receipts}:
            raise GateError("the catalog receipt and the release disagree on the set of receipts")
        accounted |= {"catalog/catalog.json", "catalog/catalog-receipt.json"}
    except build_catalog.CatalogError as exc:
        raise GateError(str(exc)) from exc
    present = {path.relative_to(release).as_posix() for path in release.rglob("*") if path.is_file() or path.is_symlink()}
    stray = sorted(present - accounted)
    if stray:
        raise GateError(f"files no receipt or catalog accounts for: {stray}")
    if any((release / name).is_symlink() for name in present):
        raise GateError("release files must be regular files")
    return sorted(accounted)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    commands = parser.add_subparsers(dest="command", required=True)
    pre = commands.add_parser("preflight")
    pre.add_argument("--environment", required=True)
    pre.add_argument("--release-tag", required=True)
    pre.add_argument("--sequence", required=True)
    pre.add_argument("--published-at", required=True)
    pre.add_argument("--expires-at", required=True)
    ver = commands.add_parser("verify")
    ver.add_argument("--release", type=Path, required=True)
    ver.add_argument("--commit", required=True)
    args = parser.parse_args(argv)
    try:
        if args.command == "preflight":
            preflight(args.environment, args.release_tag, args.sequence, args.published_at, args.expires_at)
            print("PASS: protected main head, protected environment with required reviewers, new release tag", file=sys.stderr)
        else:
            for path in verify(args.release, args.commit):
                print(path)
            print("PASS: every receipt, artifact and catalog byte re-verified at the trusted boundary", file=sys.stderr)
        return 0
    except GateError as exc:
        print(f"FAIL: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
