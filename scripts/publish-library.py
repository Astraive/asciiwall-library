#!/usr/bin/env python3
"""Reviewed, immutable publication of package and catalog artifact sets (LREL-001).

A *publication* is the flat directory of files one release tag serves. Its names are exactly the
basenames the catalog's URLs use, so the same bytes serve as GitHub Release assets:

    <slug>-<version>.asciiwall             the package, byte-identical to its ArtifactReceipt
    <slug>-<version>.asciiwall.sha256      "<sha256>  <name>" checksum line
    <slug>-<version>-<role>.png            static previews (preview, preview-portrait, fallback)
    <slug>-<version>.attribution.txt       rights and attribution sidecar
    <slug>-<version>.receipt.json          the ArtifactReceipt (provenance)
    catalog.json, catalog-receipt.json     receipt-derived catalog and its provenance record
    changelog.md                           what changed against the previous published catalog
    build-manifest.json                    source revision, engine and toolchain pins, reviews, files
    SHA256SUMS                             every file above
    catalog.sig                            detached exact-byte signature, added by ``sign``

Commands, all fail-closed:

``stage --release DIR --commit SHA --out DIR [--previous-catalog FILE] [--rehearsal]``
    Re-runs the trusted ``release-gate.py verify`` over DIR, the build output with its
    ``catalog/catalog.json`` (every receipt against the reviewed lock, the protected commit, every
    byte re-hashed, the catalog against its receipt), requires an ``approved`` human review record bound
    to each package's exact recipe (``reviews/<slug>/<version>.json``) and a catalog lifetime of at
    most 31 days (the application's limit), then writes the unsigned publication. ``--rehearsal``
    accepts pending reviews and marks the publication ``rehearsal``; a rehearsal publication can be
    activated only in a nonproduction store.

``sign --publication DIR --trust FILE (--test-key KEY_ID | --key-env NAME)``
    Signs the exact ``catalog.json`` bytes and verifies the envelope against the trust file before
    writing ``catalog.sig``. A rehearsal publication is signed only with a ``nonproduction`` test key
    from the trust file. A production publication is signed only inside the protected
    ``library-release`` environment with the seed in environment variable NAME, whose public key
    must be a ``production`` record of the trust file; a test key is refused. The seed is never
    printed or written.

``publish --publication DIR --store SPEC --trust FILE [--fail-after N]``
    Verifies the publication (SHA256SUMS, build manifest, catalog entries against the files, the
    signature) and the store's history, then uploads to the store's staging area, re-reads every
    staged byte from the store, and only then activates the release (catalog last). The store is
    ``dir:PATH`` (a nonproduction artifact store for rehearsals) or ``github:OWNER/REPO`` (draft
    GitHub Release, published on activation; GitHub's server-side asset digests are compared).
    Refused: a tag that is already active with other bytes, a package ``(id, version)`` or asset
    name already published with different bytes, a catalog sequence at or below an active one
    (``rollback``) or reused with other bytes, a tampered file, a missing signature and any failed
    upload. An interrupted publish leaves only unadvertised staging files; a retry re-verifies,
    replaces mismatched staged bytes and never touches an active release. ``--fail-after`` simulates
    an interrupted upload (directory stores only).

``check-trust [--trust FILE]``
    Exits 0 only when the production trust file (``schemas/catalog-signing-keys.json``) pins at least
    one production catalog key. The release preflight runs it, so a release without a decided key
    stops before anything is built.

``rehearse --release DIR --commit SHA --work DIR [--evidence FILE]``
    The trusted release rehearsal with the committed nonproduction test key and a directory store:
    publishes the reviewed fixture set, then proves that a tampered artifact, an unprotected source
    commit, an interrupted upload, a reused conflicting version, a rollback and a test key in
    production are each refused without activating a new catalog or changing any published byte.

Nothing here contacts a network except the ``github:`` store, which talks only to api.github.com and
uploads.github.com with the job's token.
"""
from __future__ import annotations

import argparse
import copy
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import platform
import re
import shutil
import sys
import urllib.error
import urllib.parse
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
MANIFEST_VERSION = 1
EVIDENCE_VERSION = 1
MAX_CATALOG_LIFETIME = 31 * 86400  # ascii_library::trust_root ``lifetime_too_long``
SUMS = "SHA256SUMS"
SIGNATURE = "catalog.sig"
CATALOG = "catalog.json"
CATALOG_RECEIPT = "catalog-receipt.json"
CHANGELOG = "changelog.md"
BUILD_MANIFEST = "build-manifest.json"
REHEARSAL_CATALOG_ID = "org.asciiwall.library.curated"
ASSET_HOSTS = {"release-assets.githubusercontent.com", "objects.githubusercontent.com"}  # approved-origins.json
MAX_DOWNLOAD = 16 << 20  # a catalog is at most 16 MiB
TEST_TRUST = ROOT / "tests" / "catalog-fixtures" / "signature" / "trusted-keys.json"
PRODUCTION_TRUST = ROOT / "schemas" / "catalog-signing-keys.json"
NAME = re.compile(r"^[a-z0-9][a-z0-9.-]*\.(?:asciiwall|sha256|png|txt|json|md)$|^SHA256SUMS$|^catalog\.sig$")
COMMIT = re.compile(r"^[0-9a-f]{40}$")
SHA256 = re.compile(r"^[0-9a-f]{64}$")
REPO = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
FIXED = (CATALOG, CATALOG_RECEIPT, CHANGELOG, BUILD_MANIFEST, SUMS, SIGNATURE)


def load_script(filename: str):
    name = filename.replace("-", "_").removesuffix(".py")
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / filename)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


class PublishError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"[{code}] {message}")
        self.code = code


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def digest(path: Path) -> tuple[str, int]:
    data = path.read_bytes()
    return sha256_bytes(data), len(data)


def canonical(value: object) -> bytes:
    return (json.dumps(value, indent=2, sort_keys=True, ensure_ascii=True) + "\n").encode("ascii")


def strict(raw: bytes, where: str) -> object:
    try:
        return load_script("build-catalog.py").strict_json(raw, where)
    except Exception as exc:  # CatalogError: report with this module's code
        raise PublishError("E-JSON", f"{where}: {exc}") from exc


# --- staging -------------------------------------------------------------------------------------

def review_for(receipt: dict) -> tuple[dict, str]:
    """The human review record of exactly this package version, and its digest."""
    slug = receipt["package"]["id"].rsplit(".", 1)[-1]
    path = ROOT / "reviews" / slug / f"{receipt['package']['version']}.json"
    if not path.is_file():
        raise PublishError("E-REVIEW", f"{slug} {receipt['package']['version']}: no review record at "
                                       f"reviews/{slug}/{receipt['package']['version']}.json")
    raw = path.read_bytes()
    record = strict(raw, path.name)
    if (record.get("package") or {}).get("id") != receipt["package"]["id"]:
        raise PublishError("E-REVIEW", f"{path.name}: the review names another package")
    bound = (record.get("source") or {}).get("engine_receipt_sha256")
    if bound != receipt["provenance"]["engine_receipt_sha256"]:
        raise PublishError("E-REVIEW", f"{slug}: the review was made for other recipe bytes (engine receipt "
                                       f"{bound}, built {receipt['provenance']['engine_receipt_sha256']})")
    return record, sha256_bytes(raw)


def check_lifetime(published_at: str, expires_at: str) -> None:
    parse = load_script("validate-catalog.py").parse_utc
    published, expires = parse(published_at), parse(expires_at)
    if published is None or expires is None or not published < expires <= published + MAX_CATALOG_LIFETIME:
        raise PublishError("E-LIFETIME", "a published catalog must expire after published_at and within 31 days "
                                         "(the application refuses longer lifetimes)")


def changelog(catalog: dict, previous: dict | None, tag: str) -> bytes:
    now = {(e["id"], e["version"]): e for e in catalog["entries"]}
    before = {(e["id"], e["version"]): e for e in (previous or {}).get("entries", [])}
    ids_now, ids_before = {k[0] for k in now}, {k[0] for k in before}
    lines = [f"# {tag}", "", f"Catalog `{catalog['catalog_id']}` sequence {catalog['sequence']}, published "
             f"{catalog['published_at']}, expires {catalog['expires_at']}.", ""]
    if previous is not None:
        lines += [f"Previous catalog: sequence {previous['sequence']}.", ""]
    added = sorted(k for k in now if k not in before and k[0] not in ids_before)
    updated = sorted(k for k in now if k not in before and k[0] in ids_before)
    removed = sorted(k for k in before if k[0] not in ids_now)
    kept = sorted(k for k in now if k in before)
    for title, keys in (("Added", added), ("New versions", updated), ("Removed from the catalog", removed),
                        ("Unchanged", kept)):
        if keys:
            lines += [f"## {title}", ""]
            lines += [f"- `{key[0]}` {key[1]}" + (f" (`{now[key]['package']['sha256'][:12]}`)" if key in now else "")
                      for key in keys]
            lines.append("")
    lines += ["Packages are immutable: a version listed here keeps its bytes forever. Removing an entry from the "
              "catalog never deletes an installed package.", ""]
    return "\n".join(lines).encode("utf-8")


def write_sums(pub: Path) -> None:
    lines = [f"{digest(p)[0]}  {p.name}" for p in sorted(pub.iterdir())
             if p.is_file() and p.name not in {SUMS, SIGNATURE}]
    (pub / SUMS).write_bytes(("\n".join(lines) + "\n").encode("ascii"))


def stage(release: Path, commit: str, out: Path, *, previous_catalog: Path | None = None,
          rehearsal: bool = False) -> dict:
    gate = load_script("release-gate.py")
    build_catalog = load_script("build-catalog.py")
    lock = load_script("verify-engine.py").load_lock()
    try:
        gate.verify(release, commit)
    except gate.GateError as exc:
        raise PublishError("E-VERIFY", str(exc)) from exc
    raw = (release / "catalog" / CATALOG).read_bytes()
    catalog_receipt_raw = (release / "catalog" / CATALOG_RECEIPT).read_bytes()
    catalog = json.loads(raw)
    tag = strict(catalog_receipt_raw, CATALOG_RECEIPT)["catalog"]["release_tag"]
    sequence, published_at, expires_at = catalog["sequence"], catalog["published_at"], catalog["expires_at"]
    check_lifetime(published_at, expires_at)
    if out.exists() and any(out.iterdir()):
        raise PublishError("E-OUTPUT", f"{out} must be a new or empty directory")
    receipts = [(p, strict(p.read_bytes(), p.name)) for p in sorted((release / "receipts").glob("*.json"))]
    reviews = []
    for _, receipt in receipts:
        record, record_sha = review_for(receipt)
        if record.get("status") != "approved" and not rehearsal:
            raise PublishError("E-UNREVIEWED", f"{receipt['package']['id']} {receipt['package']['version']}: review "
                                               f"status is {record.get('status')!r}; only approved packages are published")
        reviews.append({"id": receipt["package"]["id"], "version": receipt["package"]["version"],
                        "status": record.get("status"), "reviewer": record.get("reviewer"),
                        "record_sha256": record_sha})
    previous = json.loads(previous_catalog.read_bytes()) if previous_catalog else None
    out.mkdir(parents=True, exist_ok=True)
    files = []
    for path, receipt in receipts:
        stem = Path(receipt["artifact"]["path"]).stem
        copies = [(receipt["artifact"]["path"], f"{stem}.asciiwall", "package"),
                  *((p["path"], Path(p["path"]).name, p["role"]) for p in receipt["previews"]),
                  (receipt["attribution"]["path"], f"{stem}.attribution.txt", "attribution")]
        for source, name, role in copies:
            shutil.copyfile(release / source, out / name)
            files.append((name, role))
        (out / f"{stem}.asciiwall.sha256").write_bytes(f"{receipt['artifact']['sha256']}  {stem}.asciiwall\n".encode())
        shutil.copyfile(path, out / f"{stem}.receipt.json")
        files += [(f"{stem}.asciiwall.sha256", "checksum"), (f"{stem}.receipt.json", "provenance")]
    (out / CATALOG).write_bytes(raw)
    (out / CATALOG_RECEIPT).write_bytes(catalog_receipt_raw)
    (out / CHANGELOG).write_bytes(changelog(catalog, previous, tag))
    files += [(CATALOG, "catalog"), (CATALOG_RECEIPT, "provenance"), (CHANGELOG, "changelog")]
    manifest = {
        "manifest_version": MANIFEST_VERSION,
        "kind": "rehearsal" if rehearsal else "production",
        "release_tag": tag,
        "catalog": {"catalog_id": catalog["catalog_id"], "sequence": sequence, "sha256": sha256_bytes(raw),
                    "size": len(raw), "published_at": published_at, "expires_at": expires_at},
        "source": {"repository": "Astraive/asciiwall-library", "revision": commit},
        "engine": {"repository": lock["engine"]["repository"], "commit": lock["engine"]["commit"],
                   "version": lock["engine"]["version"], "lock_sha256": lock["_sha256"],
                   "executables": [{"target": e["target"], "sha256": e["sha256"]} for e in lock["executables"]]},
        "toolchain": {"rust": lock["engine"]["toolchain"], "python": platform.python_version(),
                      "scripts_sha256": sha256_bytes(b"".join(digest(p)[0].encode() for p in
                                                              sorted((ROOT / "scripts").glob("*.py"))))},
        "schemas": [{"id": e["id"], "sha256": e["sha256"]} for e in lock["schemas"]],
        "reviews": reviews,
        "files": [{"name": name, "role": role, "sha256": digest(out / name)[0], "size": digest(out / name)[1]}
                  for name, role in sorted(files)],
    }
    (out / BUILD_MANIFEST).write_bytes(canonical(manifest))
    write_sums(out)
    return manifest


# --- signing -------------------------------------------------------------------------------------

def sign(pub: Path, trust: Path, *, test_key: str | None = None, key_env: str | None = None) -> str:
    signature = load_script("catalog-signature.py")
    manifest = strict((pub / BUILD_MANIFEST).read_bytes(), BUILD_MANIFEST)
    raw = (pub / CATALOG).read_bytes()
    if manifest["catalog"]["sha256"] != sha256_bytes(raw):
        raise PublishError("E-TAMPERED", "catalog.json differs from the build manifest")
    try:
        trusted = signature.load_trusted_keys(trust)
    except signature.SignatureError as exc:
        raise PublishError("E-TRUST", str(exc)) from exc
    if (test_key is None) == (key_env is None):
        raise PublishError("E-KEY", "give exactly one of --test-key or --key-env")
    if test_key is not None:
        key = trusted.get(test_key)
        if manifest["kind"] != "rehearsal":
            raise PublishError("E-KEY", "a test key never signs a production publication")
        if key is None or key["status"] != "nonproduction":
            raise PublishError("E-KEY", f"{test_key} is not a nonproduction key of the trust file")
        envelope = signature.sign_catalog(raw, key)
    else:
        if manifest["kind"] != "production":
            raise PublishError("E-KEY", "a rehearsal publication is signed only with a test key")
        seed_hex = os.environ.get(key_env or "", "")
        if not SHA256.fullmatch(seed_hex):
            raise PublishError("E-KEY", f"environment variable {key_env} does not hold a 32-byte hex seed; the "
                                        "catalog key lives only in the protected library-release environment")
        seed = bytes.fromhex(seed_hex)
        public = signature.public_key(seed)
        matches = [kid for kid, key in trusted.items() if key["public"] == public]
        if not matches or trusted[matches[0]]["status"] != "production":
            raise PublishError("E-KEY", "the environment's key is not a production catalog key of the trust file")
        envelope = signature.envelope_bytes(matches[0], signature.sign_bytes(seed, signature.DOMAIN_SEPARATOR + raw))
    key_id = signature.verify(raw, envelope, trusted)
    (pub / SIGNATURE).write_bytes(envelope)
    return key_id


def check_trust(trust: Path) -> list[str]:
    """The production trust file the release job signs against: at least one ``production`` catalog key,
    no seed. Missing today: production keys are a maintainer decision (LREL-003)."""
    signature = load_script("catalog-signature.py")
    if not trust.is_file():
        raise PublishError("E-TRUST", f"{trust.name} does not exist: no production catalog key is pinned, so nothing "
                                      "can be signed for production (key custody is a maintainer decision, "
                                      "docs/key-management-runbook.md)")
    try:
        keys = signature.load_trusted_keys(trust)
    except signature.SignatureError as exc:
        raise PublishError("E-TRUST", str(exc)) from exc
    production = sorted(kid for kid, key in keys.items() if key["status"] == "production")
    if not production or any(key["status"] != "production" for key in keys.values()):
        raise PublishError("E-TRUST", f"{trust.name} must list only production catalog keys, at least one")
    return production


# --- publication verification --------------------------------------------------------------------

def verify_publication(pub: Path, trust: Path, *, production: bool) -> dict:
    """Everything a store needs to know before any byte leaves this machine."""
    signature = load_script("catalog-signature.py")
    validate_catalog = load_script("validate-catalog.py")
    build_catalog = load_script("build-catalog.py")
    names = sorted(p.name for p in pub.iterdir())
    if any(not (pub / n).is_file() or (pub / n).is_symlink() or not NAME.fullmatch(n) for n in names):
        raise PublishError("E-LAYOUT", "a publication holds only regular files with portable lowercase names")
    for required in FIXED:
        if required not in names:
            raise PublishError("E-UNSIGNED" if required == SIGNATURE else "E-LAYOUT", f"{required} is missing")
    listed = {}
    for line in (pub / SUMS).read_text(encoding="ascii").splitlines():
        value, _, name = line.partition("  ")
        listed[name] = value
    if set(listed) != set(names) - {SUMS, SIGNATURE}:
        raise PublishError("E-LAYOUT", "SHA256SUMS does not list exactly the publication's files")
    for name, value in listed.items():
        if digest(pub / name)[0] != value:
            raise PublishError("E-DIGEST", f"{name} does not match SHA256SUMS")
    manifest = strict((pub / BUILD_MANIFEST).read_bytes(), BUILD_MANIFEST)
    if manifest.get("manifest_version") != MANIFEST_VERSION or manifest.get("kind") not in {"production", "rehearsal"}:
        raise PublishError("E-MANIFEST", "unsupported build manifest")
    if production and manifest["kind"] != "production":
        raise PublishError("E-REHEARSAL", "a rehearsal publication cannot be activated in a production store")
    if {f["name"] for f in manifest["files"]} != set(names) - {SUMS, SIGNATURE, BUILD_MANIFEST}:
        raise PublishError("E-MANIFEST", "the build manifest does not list exactly the published files")
    for item in manifest["files"]:
        if digest(pub / item["name"]) != (item["sha256"], item["size"]):
            raise PublishError("E-DIGEST", f"{item['name']} does not match the build manifest")
    if manifest["kind"] == "production" and any(r["status"] != "approved" for r in manifest["reviews"]):
        raise PublishError("E-UNREVIEWED", "a production publication lists an unapproved package")
    raw = (pub / CATALOG).read_bytes()
    result = validate_catalog.validate_bytes(raw, policy="curated")
    if not result.ok:
        raise PublishError("E-CATALOG", f"{result.diagnostics[0].code}: {result.diagnostics[0].message}")
    catalog = result.catalog
    if sha256_bytes(raw) != manifest["catalog"]["sha256"] or catalog["sequence"] != manifest["catalog"]["sequence"]:
        raise PublishError("E-DIGEST", "catalog.json differs from the build manifest")
    check_lifetime(catalog["published_at"], catalog["expires_at"])
    prefix = f"{build_catalog.RELEASE_BASE}{manifest['release_tag']}/"
    for entry in catalog["entries"]:
        for role in ("package", "preview"):
            url = entry[role]["url"]
            if not url.startswith(prefix) or url[len(prefix):] not in names:
                raise PublishError("E-URL", f"{entry['id']} {role} URL {url} is not a file of this publication")
            if digest(pub / url[len(prefix):]) != (entry[role]["sha256"], entry[role]["size"]):
                raise PublishError("E-DIGEST", f"{url[len(prefix):]} does not match its signed catalog entry")
    try:
        trusted = signature.load_trusted_keys(trust)
        key_id = signature.verify(raw, (pub / SIGNATURE).read_bytes(), trusted)
    except signature.SignatureError as exc:
        raise PublishError("E-SIGNATURE", str(exc)) from exc
    status = trusted[key_id]["status"]
    if (status == "production") != (manifest["kind"] == "production"):
        raise PublishError("E-KEY", f"a {manifest['kind']} publication must be signed by a "
                                    f"{'production' if manifest['kind'] == 'production' else 'nonproduction'} key")
    return {"manifest": manifest, "catalog": catalog, "key_id": key_id, "key_status": status,
            "files": {n: digest(pub / n) for n in names}}


# --- stores --------------------------------------------------------------------------------------

class DirectoryStore:
    """A nonproduction artifact store: ``releases/<tag>/`` is write-once and served, ``staging/<tag>/`` is
    never advertised, ``index.json`` is the activation record. Every write is a rename of a fully
    written temporary file, so an interruption leaves only staging bytes."""

    production = False

    def __init__(self, root: Path, fail_after: int | None = None) -> None:
        self.root, self.fail_after, self.uploads = root, fail_after, 0
        root.mkdir(parents=True, exist_ok=True)

    def _atomic(self, path: Path, data: bytes) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        temp = path.with_name(f".{path.name}.partial")
        temp.write_bytes(data)
        os.replace(temp, path)

    def history(self) -> dict:
        index = self.root / "index.json"
        return json.loads(index.read_text(encoding="utf-8")) if index.is_file() else {"store": "nonproduction", "releases": []}

    def published(self, tag: str) -> dict[str, tuple[str, int]] | None:
        folder = self.root / "releases" / tag
        if not folder.is_dir():
            return None
        return {p.name: digest(p) for p in sorted(folder.iterdir()) if p.is_file()}

    def staged(self, tag: str) -> dict[str, tuple[str, int]]:
        folder = self.root / "staging" / tag
        return {p.name: digest(p) for p in sorted(folder.iterdir()) if p.is_file() and not p.name.startswith(".")} \
            if folder.is_dir() else {}

    def upload(self, tag: str, name: str, data: bytes) -> None:
        if self.fail_after is not None and self.uploads >= self.fail_after:
            # An interrupted transfer: a truncated temporary file is left behind and nothing is renamed.
            (self.root / "staging" / tag).mkdir(parents=True, exist_ok=True)
            (self.root / "staging" / tag / f".{name}.partial").write_bytes(data[: len(data) // 2])
            raise PublishError("E-UPLOAD", f"upload of {name} was interrupted")
        self._atomic(self.root / "staging" / tag / name, data)
        self.uploads += 1

    def remove_staged(self, tag: str, name: str) -> None:
        (self.root / "staging" / tag / name).unlink()

    def activate(self, tag: str, record: dict) -> None:
        staging, final = self.root / "staging" / tag, self.root / "releases" / tag
        final.parent.mkdir(parents=True, exist_ok=True)
        for leftover in staging.glob(".*"):
            leftover.unlink()
        os.replace(staging, final)
        history = self.history()
        history["releases"].append(record)
        self._atomic(self.root / "index.json", canonical(history))


class GitHubStore:
    """GitHub Releases: staging is a draft release, activation publishes it. Uploaded assets are checked
    against GitHub's own server-side SHA-256 (``digest``) and size before activation."""

    production = True
    API = "https://api.github.com"
    UPLOADS = "https://uploads.github.com"

    def __init__(self, repository: str, token: str, transport=None) -> None:
        if not REPO.fullmatch(repository):
            raise PublishError("E-STORE", "github store must be github:OWNER/REPO")
        if not token:
            raise PublishError("E-STORE", "GH_TOKEN is required for the github store")
        self.repository, self.token = repository, token
        self.transport = transport or self._urllib
        self.fail_after = None

    def _urllib(self, method: str, url: str, body: bytes | None, content_type: str | None,
                accept: str = "application/vnd.github+json") -> tuple[int, bytes]:
        host = urllib.parse.urlsplit(url).netloc
        if host not in {"api.github.com", "uploads.github.com"}:
            raise PublishError("E-STORE", f"refusing to contact {host}")
        headers = {"Accept": accept, "X-GitHub-Api-Version": "2022-11-28",
                   "Authorization": f"Bearer {self.token}", "User-Agent": "asciiwall-library-publisher"}
        if content_type:
            headers["Content-Type"] = content_type
        request = urllib.request.Request(url, data=body, method=method, headers=headers)
        try:
            with urllib.request.urlopen(request, timeout=120) as response:
                final = urllib.parse.urlsplit(response.geturl()).netloc
                if final not in {"api.github.com", "uploads.github.com", *ASSET_HOSTS}:
                    raise PublishError("E-STORE", f"redirected to unapproved host {final}")
                return response.status, response.read(MAX_DOWNLOAD + 1)
        except urllib.error.HTTPError as exc:
            return exc.code, exc.read(1 << 16)
        except (urllib.error.URLError, TimeoutError) as exc:
            raise PublishError("E-UPLOAD", f"{method} {url} failed ({exc})") from exc

    def _json(self, method: str, path: str, payload: object | None = None, ok=(200, 201)) -> object:
        status, body = self.transport(method, f"{self.API}{path}",
                                      None if payload is None else json.dumps(payload).encode(),
                                      None if payload is None else "application/json",
                                      "application/vnd.github+json")
        if status == 404:
            return None
        if status not in ok:
            raise PublishError("E-STORE", f"{method} {path} answered HTTP {status}")
        return json.loads(body) if body else {}

    def _releases(self) -> list[dict]:
        found, page = [], 1
        while True:
            batch = self._json("GET", f"/repos/{self.repository}/releases?per_page=100&page={page}") or []
            found += batch
            if len(batch) < 100:
                return found
            page += 1

    @staticmethod
    def _assets(release: dict) -> dict[str, tuple[str, int]]:
        assets = {}
        for asset in release.get("assets", []):
            value = asset.get("digest") or ""
            if not value.startswith("sha256:") or not SHA256.fullmatch(value[7:]):
                raise PublishError("E-STORE", f"asset {asset.get('name')} has no server-side sha256 digest; refusing "
                                              "to trust its bytes")
            assets[asset["name"]] = (value[7:], asset["size"])
        return assets

    def _catalog(self, release: dict, expected: str) -> dict:
        """A published catalog's bytes, checked against GitHub's own digest of the asset."""
        asset = next(a for a in release["assets"] if a["name"] == CATALOG)
        status, body = self.transport("GET", f"{self.API}/repos/{self.repository}/releases/assets/{asset['id']}",
                                      None, None, "application/octet-stream")
        if status != 200 or len(body) > MAX_DOWNLOAD or sha256_bytes(body) != expected:
            raise PublishError("E-STORE", f"{release['tag_name']}/catalog.json could not be read back at its digest")
        return json.loads(body)

    def history(self) -> dict:
        releases = []
        for release in self._releases():
            if release.get("draft"):
                continue
            assets = self._assets(release)
            record = {"release_tag": release["tag_name"], "assets": {n: v[0] for n, v in assets.items()}}
            if CATALOG in assets:
                catalog = self._catalog(release, assets[CATALOG][0])
                record.update(catalog_id=catalog.get("catalog_id"), sequence=catalog.get("sequence"),
                              entries=[{"id": e["id"], "version": e["version"], "sha256": e["package"]["sha256"]}
                                       for e in catalog.get("entries", [])])
            releases.append(record)
        return {"store": "github", "releases": releases}

    def _draft(self, tag: str, create: bool) -> dict | None:
        for release in self._releases():
            if release["tag_name"] == tag:
                return release
        if not create:
            return None
        return self._json("POST", f"/repos/{self.repository}/releases",
                          {"tag_name": tag, "name": tag, "draft": True, "target_commitish": os.environ.get("GITHUB_SHA", "main"),
                           "body": "Library release (staging). Becomes visible only after every asset is verified."})

    def published(self, tag: str) -> dict[str, tuple[str, int]] | None:
        release = self._draft(tag, create=False)
        return None if release is None or release.get("draft") else self._assets(release)

    def staged(self, tag: str) -> dict[str, tuple[str, int]]:
        release = self._draft(tag, create=False)
        return {} if release is None else self._assets(release)

    def upload(self, tag: str, name: str, data: bytes) -> None:
        release = self._draft(tag, create=True)
        if not release.get("draft"):
            raise PublishError("E-IMMUTABLE", f"{tag} is already published")
        query = urllib.parse.urlencode({"name": name})
        status, _ = self.transport("POST", f"{self.UPLOADS}/repos/{self.repository}/releases/{release['id']}/assets?{query}",
                                   data, "application/octet-stream", "application/vnd.github+json")
        if status != 201:
            raise PublishError("E-UPLOAD", f"upload of {name} answered HTTP {status}")

    def remove_staged(self, tag: str, name: str) -> None:
        release = self._draft(tag, create=False)
        if release is None or not release.get("draft"):
            raise PublishError("E-IMMUTABLE", f"{tag} is not a draft; nothing may be removed")
        for asset in release.get("assets", []):
            if asset["name"] == name:
                self._json("DELETE", f"/repos/{self.repository}/releases/assets/{asset['id']}", ok=(204,))

    def activate(self, tag: str, record: dict) -> None:
        release = self._draft(tag, create=False)
        self._json("PATCH", f"/repos/{self.repository}/releases/{release['id']}",
                   {"draft": False, "make_latest": "true"})


def open_store(spec: str, fail_after: int | None = None):
    kind, _, target = spec.partition(":")
    if kind == "dir" and target:
        return DirectoryStore(Path(target), fail_after)
    if kind == "github":
        if fail_after is not None:
            raise PublishError("E-STORE", "--fail-after is a rehearsal control for directory stores only")
        return GitHubStore(target, os.environ.get("GH_TOKEN", ""))
    raise PublishError("E-STORE", "store must be dir:PATH or github:OWNER/REPO")


# --- publish -------------------------------------------------------------------------------------

def check_history(history: dict, tag: str, checked: dict) -> None:
    catalog = checked["catalog"]
    files = checked["files"]
    for release in history["releases"]:
        if release["release_tag"] == tag:
            continue
        for name, value in release["assets"].items():
            if name in files and name not in FIXED and files[name][0] != value:
                raise PublishError("E-IMMUTABLE", f"{name} was published in {release['release_tag']} with other bytes; "
                                                  "a fix needs a new package version")
        for entry in release.get("entries", []):
            for mine in catalog["entries"]:
                if (mine["id"], mine["version"]) == (entry["id"], entry["version"]) and mine["package"]["sha256"] != entry["sha256"]:
                    raise PublishError("E-IMMUTABLE", f"{mine['id']} {mine['version']} was published in "
                                                      f"{release['release_tag']} with other bytes ({entry['sha256'][:12]})")
        if release.get("catalog_id") == catalog["catalog_id"]:
            if release.get("sequence") == catalog["sequence"]:
                raise PublishError("E-SEQUENCE-REUSE", f"sequence {catalog['sequence']} is already active "
                                                       f"({release['release_tag']})")
            if release.get("sequence", 0) > catalog["sequence"]:
                raise PublishError("E-ROLLBACK", f"sequence {catalog['sequence']} is below the active sequence "
                                                 f"{release['sequence']}")


def publish(pub: Path, store, trust: Path) -> dict:
    checked = verify_publication(pub, trust, production=store.production)
    manifest, catalog = checked["manifest"], checked["catalog"]
    tag = manifest["release_tag"]
    files = checked["files"]
    existing = store.published(tag)
    if existing is not None:
        if existing != files:
            raise PublishError("E-IMMUTABLE", f"{tag} is already published with other files or bytes")
        return {"release_tag": tag, "status": "already-published", "files": len(files)}
    check_history(store.history(), tag, checked)
    staged = store.staged(tag)
    for name in staged:
        if name not in files or staged[name] != files[name]:
            store.remove_staged(tag, name)  # an earlier interrupted or mismatched upload; never advertised
    staged = store.staged(tag)
    order = sorted(n for n in files if n not in {CATALOG, SIGNATURE}) + [CATALOG, SIGNATURE]
    for name in order:
        if staged.get(name) != files[name]:
            store.upload(tag, name, (pub / name).read_bytes())
    final = store.staged(tag)
    if final != files:
        wrong = sorted(n for n in set(final) | set(files) if final.get(n) != files.get(n))
        raise PublishError("E-STAGED", f"the store does not hold the exact publication: {wrong}")
    record = {"release_tag": tag, "catalog_id": catalog["catalog_id"], "sequence": catalog["sequence"],
              "catalog_sha256": files[CATALOG][0], "signature_key_id": checked["key_id"],
              "source_revision": manifest["source"]["revision"],
              "entries": [{"id": e["id"], "version": e["version"], "sha256": e["package"]["sha256"]}
                          for e in catalog["entries"]],
              "assets": {n: v[0] for n, v in sorted(files.items())}}
    store.activate(tag, record)
    return {"release_tag": tag, "status": "published", "files": len(files), "sequence": catalog["sequence"]}


# --- rehearsal -----------------------------------------------------------------------------------

def snapshot(root: Path) -> dict[str, str]:
    folder = root / "releases"
    return {p.relative_to(folder).as_posix(): digest(p)[0] for p in sorted(folder.rglob("*")) if p.is_file()} \
        if folder.is_dir() else {}


def resign(pub: Path, key_id: str) -> None:
    """Rehearsal-only: after editing a copy, make its manifest, sums and signature consistent again, so
    the only thing wrong with it is the property the case is about."""
    manifest = json.loads((pub / BUILD_MANIFEST).read_bytes())
    raw = (pub / CATALOG).read_bytes()
    catalog = json.loads(raw)
    manifest["catalog"].update(sha256=sha256_bytes(raw), size=len(raw), sequence=catalog["sequence"])
    for item in manifest["files"]:
        item["sha256"], item["size"] = digest(pub / item["name"])
    (pub / BUILD_MANIFEST).write_bytes(canonical(manifest))
    write_sums(pub)
    sign(pub, TEST_TRUST, test_key=key_id)


def retag(pub: Path, tag: str, sequence: int, key_id: str) -> None:
    build_catalog = load_script("build-catalog.py")
    manifest = json.loads((pub / BUILD_MANIFEST).read_bytes())
    old = manifest["release_tag"]
    catalog = json.loads((pub / CATALOG).read_bytes())
    catalog["sequence"] = sequence
    for entry in catalog["entries"]:
        for role in ("package", "preview"):
            entry[role]["url"] = entry[role]["url"].replace(f"/{old}/", f"/{tag}/")
    (pub / CATALOG).write_bytes(build_catalog.canonical_bytes(catalog))
    manifest["release_tag"] = tag
    (pub / BUILD_MANIFEST).write_bytes(canonical(manifest))
    resign(pub, key_id)


def rehearse(release: Path, commit: str, work: Path) -> dict:
    gate = load_script("release-gate.py")
    if work.exists():
        shutil.rmtree(work)
    work.mkdir(parents=True)
    signature = load_script("catalog-signature.py")
    key_id = next(k for k, v in signature.load_trusted_keys(TEST_TRUST).items() if v["status"] == "nonproduction")
    store_root = work / "store"
    tag1, tag2, tag3 = "library-2026.12.15", "library-2026.12.16", "library-2026.12.17"
    cases = []

    def attempt(name: str, expect: str, action) -> None:
        before_snapshot, before_history = snapshot(store_root), json.dumps(DirectoryStore(store_root).history())
        try:
            result = action()
            observed = result.get("status", "ok") if isinstance(result, dict) else "ok"
        except PublishError as exc:
            observed = exc.code
        after = snapshot(store_root)
        preserved = all(after.get(name) == value for name, value in before_snapshot.items())
        history_unchanged = json.dumps(DirectoryStore(store_root).history()) == before_history
        if expect == "published":
            ok = preserved and not history_unchanged
        else:
            ok = after == before_snapshot and history_unchanged
        cases.append({"case": name, "expected": expect, "observed": observed,
                      "earlier_published_bytes_unchanged": preserved, "activation_unchanged": history_unchanged,
                      "result": "pass" if observed == expect and ok else "fail"})

    # The release job's catalog step, on a private copy of the build output.
    build_catalog = load_script("build-catalog.py")
    built = work / "release"
    shutil.copytree(release, built, ignore=shutil.ignore_patterns("catalog", ".cache"))
    raw, receipt = build_catalog.build_catalog(built, tag=tag1, catalog_id=REHEARSAL_CATALOG_ID, sequence=2,
                                               published_at="2026-12-15T00:00:00Z", expires_at="2027-01-14T00:00:00Z")
    (built / "catalog").mkdir()
    (built / "catalog" / CATALOG).write_bytes(raw)
    (built / "catalog" / CATALOG_RECEIPT).write_bytes(build_catalog.format_json(receipt).encode("ascii"))
    pub1 = work / "pub-1"
    stage(built, commit, pub1, rehearsal=True)
    sign(pub1, TEST_TRUST, test_key=key_id)

    # 1. A production publication refuses unreviewed packages (every record is pending today).
    attempt("unreviewed-package-in-production", "E-UNREVIEWED", lambda: stage(built, commit, work / "pub-prod"))
    # 2. A release built from another commit than the protected one.
    attempt("unprotected-source-commit", "E-VERIFY", lambda: stage(built, "0" * 40, work / "pub-x", rehearsal=True))
    refusals = gate.evaluate({"ref": "refs/heads/feature", "sha": commit, "environment": "library-release", "tag": tag1},
                             {"protected": False, "commit": {"sha": commit}}, None, None)
    cases.append({"case": "unprotected-branch-preflight", "expected": "refused", "observed": "refused" if refusals else "ok",
                  "refusals": refusals, "published_bytes_unchanged": True, "activation_unchanged": True,
                  "result": "pass" if len(refusals) >= 3 else "fail"})
    # 3. One changed byte in a signed publication.
    tampered = work / "pub-tampered"
    shutil.copytree(pub1, tampered)
    package = sorted(tampered.glob("*.asciiwall"))[0]
    data = bytearray(package.read_bytes())
    data[len(data) // 2] ^= 0x01
    package.write_bytes(bytes(data))
    attempt("tampered-artifact", "E-DIGEST", lambda: publish(tampered, DirectoryStore(store_root), TEST_TRUST))
    # 4. An unsigned publication.
    unsigned = work / "pub-unsigned"
    shutil.copytree(pub1, unsigned)
    (unsigned / SIGNATURE).unlink()
    attempt("missing-signature", "E-UNSIGNED", lambda: publish(unsigned, DirectoryStore(store_root), TEST_TRUST))
    # 5. An interrupted upload, then a corrupted staged file, then the retry.
    attempt("interrupted-upload", "E-UPLOAD", lambda: publish(pub1, DirectoryStore(store_root, fail_after=3), TEST_TRUST))
    staged = sorted((store_root / "staging" / tag1).iterdir())
    victim = next(p for p in staged if not p.name.startswith("."))
    victim.write_bytes(victim.read_bytes()[:-1])
    partial = {"staged_files": len([p for p in staged if not p.name.startswith(".")]),
               "partial_temporaries": len([p for p in staged if p.name.startswith(".")]),
               "corrupted_for_retry": victim.name, "catalog_advertised": (store_root / "index.json").is_file()}
    attempt("retry-after-interruption", "published", lambda: publish(pub1, DirectoryStore(store_root), TEST_TRUST))
    first_release = snapshot(store_root)
    # 6. Retrying an active release is idempotent.
    attempt("idempotent-retry", "already-published", lambda: publish(pub1, DirectoryStore(store_root), TEST_TRUST))
    # 7. A new tag that reuses a package version with different bytes.
    conflict = work / "pub-conflict"
    shutil.copytree(pub1, conflict)
    retag(conflict, tag2, 3, key_id)
    package = sorted(conflict.glob("*.asciiwall"))[0]
    import zipfile
    with zipfile.ZipFile(package, "a") as archive:
        archive.comment = b"rebuilt with different bytes"
    raw = package.read_bytes()
    catalog = json.loads((conflict / CATALOG).read_bytes())
    for entry in catalog["entries"]:
        if entry["package"]["url"].endswith("/" + package.name):
            entry["package"]["sha256"], entry["package"]["size"] = sha256_bytes(raw), len(raw)
    (conflict / CATALOG).write_bytes(load_script("build-catalog.py").canonical_bytes(catalog))
    (conflict / f"{package.name}.sha256").write_bytes(f"{sha256_bytes(raw)}  {package.name}\n".encode())
    resign(conflict, key_id)
    attempt("reused-conflicting-version", "E-IMMUTABLE", lambda: publish(conflict, DirectoryStore(store_root), TEST_TRUST))
    # 8. A new tag that reuses the active sequence.
    reuse = work / "pub-reuse"
    shutil.copytree(pub1, reuse)
    retag(reuse, tag2, 2, key_id)
    attempt("sequence-reuse", "E-SEQUENCE-REUSE", lambda: publish(reuse, DirectoryStore(store_root), TEST_TRUST))
    # 9. A rehearsal publication in a production store, and a test key for a production publication.
    attempt("rehearsal-in-production-store", "E-REHEARSAL",
            lambda: verify_publication(pub1, TEST_TRUST, production=True))
    production = work / "pub-production-copy"
    shutil.copytree(pub1, production)
    manifest = json.loads((production / BUILD_MANIFEST).read_bytes())
    manifest["kind"] = "production"
    (production / BUILD_MANIFEST).write_bytes(canonical(manifest))
    attempt("test-key-for-production", "E-KEY", lambda: sign(production, TEST_TRUST, test_key=key_id))
    # 10. The next release: new tag, next sequence, unchanged packages; the first release's bytes stay.
    second = work / "pub-2"
    shutil.copytree(pub1, second)
    retag(second, tag2, 5, key_id)
    (second / CHANGELOG).write_bytes(changelog(json.loads((second / CATALOG).read_bytes()),
                                               json.loads((pub1 / CATALOG).read_bytes()), tag2))
    resign(second, key_id)
    attempt("next-sequence-release", "published", lambda: publish(second, DirectoryStore(store_root), TEST_TRUST))
    # 11. A rollback: a newer tag whose sequence is below the active one.
    rollback = work / "pub-rollback"
    shutil.copytree(pub1, rollback)
    retag(rollback, tag3, 3, key_id)
    attempt("rollback", "E-ROLLBACK", lambda: publish(rollback, DirectoryStore(store_root), TEST_TRUST))
    older_after = {k: v for k, v in snapshot(store_root).items() if k.startswith(tag1 + "/")}
    history = DirectoryStore(store_root).history()
    first = verify_publication(pub1, TEST_TRUST, production=False)
    return {
        "evidence_version": EVIDENCE_VERSION,
        "ticket": "LREL-001",
        "kind": "rehearsal",
        "store": "dir: nonproduction artifact store (rehearsal only; nothing is uploaded to GitHub)",
        "key": {"key_id": key_id, "status": "nonproduction", "trust_file": "tests/catalog-fixtures/signature/trusted-keys.json"},
        "library": {"repository": "Astraive/asciiwall-library", "revision": commit},
        "engine": {"commit": first["manifest"]["engine"]["commit"], "lock_sha256": first["manifest"]["engine"]["lock_sha256"]},
        "host": {"os": platform.platform(), "python": platform.python_version()},
        "publication": {"release_tag": tag1, "files": len(first["files"]),
                        "packages": len(first["catalog"]["entries"]),
                        "catalog_sha256": first["files"][CATALOG][0], "signature_sha256": first["files"][SIGNATURE][0],
                        "build_manifest_sha256": first["files"][BUILD_MANIFEST][0],
                        "reviews": sorted({r["status"] for r in first["manifest"]["reviews"]})},
        "interruption": partial,
        "cases": cases,
        "first_release_unchanged": first_release == {k: v for k, v in snapshot(store_root).items()
                                                     if k.startswith(tag1 + "/")} == older_after,
        "activated": [{"release_tag": r["release_tag"], "sequence": r["sequence"], "catalog_sha256": r["catalog_sha256"],
                       "assets": len(r["assets"])} for r in history["releases"]],
        "result": "pass" if all(c["result"] == "pass" for c in cases) else "fail",
    }


def check_rehearsal(record: dict) -> list[str]:
    problems = []
    required = {"tampered-artifact", "unprotected-source-commit", "unprotected-branch-preflight", "interrupted-upload",
                "retry-after-interruption", "reused-conflicting-version", "sequence-reuse", "next-sequence-release",
                "test-key-for-production", "unreviewed-package-in-production", "missing-signature", "rollback",
                "idempotent-retry", "rehearsal-in-production-store"}
    cases = {c.get("case"): c for c in record.get("cases", [])}
    if record.get("ticket") != "LREL-001" or record.get("kind") != "rehearsal":
        problems.append("an LREL-001 rehearsal record is required")
    if record.get("key", {}).get("status") != "nonproduction":
        problems.append("a rehearsal signs only with a nonproduction key")
    if missing := sorted(required - set(cases)):
        problems.append(f"missing rehearsal cases {missing}")
    if record.get("result") == "pass" and any(c.get("result") != "pass" for c in cases.values()):
        problems.append("result pass with a failing case")
    if record.get("result") == "pass" and not record.get("first_release_unchanged"):
        problems.append("the first release's bytes changed")
    if not COMMIT.fullmatch(str(record.get("library", {}).get("revision"))):
        problems.append("library revision must be a 40-hex commit")
    return problems


# --- command line --------------------------------------------------------------------------------

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    commands = parser.add_subparsers(dest="command", required=True)
    st = commands.add_parser("stage")
    st.add_argument("--release", type=Path, required=True)
    st.add_argument("--commit", required=True)
    st.add_argument("--out", type=Path, required=True)
    st.add_argument("--previous-catalog", type=Path)
    st.add_argument("--rehearsal", action="store_true")
    sg = commands.add_parser("sign")
    sg.add_argument("--publication", type=Path, required=True)
    sg.add_argument("--trust", type=Path, required=True)
    sg.add_argument("--test-key")
    sg.add_argument("--key-env")
    pb = commands.add_parser("publish")
    pb.add_argument("--publication", type=Path, required=True)
    pb.add_argument("--store", required=True)
    pb.add_argument("--trust", type=Path, required=True)
    pb.add_argument("--fail-after", type=int)
    rh = commands.add_parser("rehearse")
    rh.add_argument("--release", type=Path, required=True)
    rh.add_argument("--commit", required=True)
    rh.add_argument("--work", type=Path, required=True)
    rh.add_argument("--evidence", type=Path)
    tr = commands.add_parser("check-trust")
    tr.add_argument("--trust", type=Path, default=PRODUCTION_TRUST)
    ck = commands.add_parser("check-rehearsal")
    ck.add_argument("record", type=Path)
    args = parser.parse_args(argv)
    try:
        if args.command == "stage":
            manifest = stage(args.release, args.commit, args.out, previous_catalog=args.previous_catalog,
                             rehearsal=args.rehearsal)
            print(f"PASS: staged {len(manifest['files'])} file(s) for {manifest['release_tag']} ({manifest['kind']}); "
                  "sign it next", file=sys.stderr)
        elif args.command == "sign":
            key_id = sign(args.publication, args.trust, test_key=args.test_key, key_env=args.key_env)
            print(f"PASS: catalog.json signed and verified with {key_id}", file=sys.stderr)
        elif args.command == "publish":
            result = publish(args.publication, open_store(args.store, args.fail_after), args.trust)
            print(f"PASS: {result['release_tag']} {result['status']} ({result['files']} file(s))", file=sys.stderr)
        elif args.command == "rehearse":
            record = rehearse(args.release, args.commit, args.work)
            text = json.dumps(record, indent=2) + "\n"
            if args.evidence:
                args.evidence.write_text(text, encoding="utf-8", newline="\n")
            else:
                sys.stdout.write(text)
            for case in record["cases"]:
                print(f"{case['result'].upper()}: {case['case']}: expected {case['expected']}, observed {case['observed']}",
                      file=sys.stderr)
            return 0 if record["result"] == "pass" else 1
        elif args.command == "check-trust":
            keys = check_trust(args.trust)
            print(f"PASS: production catalog key(s) {', '.join(keys)}", file=sys.stderr)
        else:
            problems = check_rehearsal(json.loads(args.record.read_text(encoding="utf-8")))
            for problem in problems:
                print(f"FAIL: {problem}", file=sys.stderr)
            return 1 if problems else 0
        return 0
    except PublishError as exc:
        print(f"FAIL: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
