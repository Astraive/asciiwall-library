# Library Release Process, Static Catalogs, and Key Custody

**Current release status:** **No wallpaper packages (`.asciiwall`), static catalogs (`catalog.json`), detached signatures (`catalog.sig`), or release tags have been published yet.** Signing key custody is **not configured**, and release automation is intentionally withheld until pinned engine dependencies (`LIB-002`, `LIB-003`), catalog tooling (`CAT-001`–`CAT-005`), and key rotation rehearsals (`LREL-003`) are complete.

Normative upstream specifications:
- [Static catalog schema and trust model](https://github.com/Astraive/asciiwall/blob/main/docs/library/catalog-and-index-schema.md)
- [Library build and release pipeline](https://github.com/Astraive/asciiwall/blob/main/docs/library/release-pipeline-and-distribution.md)
- [Package compatibility and migrations](https://github.com/Astraive/asciiwall/blob/main/docs/package/compatibility-and-migrations.md)
- [Supply chain, signatures, and updates](https://github.com/Astraive/asciiwall/blob/main/docs/security/supply-chain-and-updates.md)

## 1. Independent Versioning and Compatibility Matrix (`LIB-005`)

`Astraive/asciiwall-library` versions collections and static catalogs independently from AsciiWall application releases:

- **Application SemVer (`asciiwall`):** `MAJOR.MINOR.PATCH[-prerelease]` (unreleased)
- **`.asciiwall` format & `scene.json` schema:** `1.0` draft (frozen only after cross-platform conformance gate `PKG-012` + `LQA-004` passes across all 5 source kinds)
- **`catalog.json` schema:** `1.0` draft (`catalog_version: "1.0"`, monotonically increasing integer `sequence`, UTC `published_at` / `expires_at`)
- **Package `version`:** per-wallpaper SemVer compared with full prerelease ordering (never overwrite an existing `(id, version)` URL with different bytes)

Syntactic validity does not guarantee activation compatibility: an imported package may be importable yet non-activatable if the user's engine lacks a disabled codec, required capability, or newer format version.

## 2. Backend-Free Static Distribution Model (`LREL-002`)

- **Zero runtime backend:** No hosted API, user account, database server, or search server is required or used. After explicit user consent to refresh a static catalog, search and filtering run locally over downloaded static JSON.
- **Static artifact origins:** Versioned immutable packages, `.sha256` checksums, static previews, attribution sidecars, `catalog.json`, and `catalog.sig` distribute via explicit HTTPS release origins (such as versioned GitHub Release assets) — never via ordinary Git commit history for large media/archives, and never via `file://`, credentialed URLs, or private-network endpoints inside remote catalogs.
- **v1 offline distribution:** Users without network access import several ordinary validated `.asciiwall` files plus checksums and attribution directly through the normal offline importer. The optional offline collection bundle index (`LREL-005`) is specified in [offline-bundle.md](offline-bundle.md); it is not a prerequisite for any release.
- **Consentful download checks (upstream `LIBAPP` contract):** Clients display byte size, origin, author, license, required features, and trust state before download, validate TLS and every redirect strictly, reject captive-portal HTML, verify full-file SHA-256 before extraction, and keep already-installed local packages usable regardless of network availability.

The full contract (host selection, size policy, consent display metadata, download, redirect, resume and retry rules, and the v1 offline kit) is in [static distribution and offline kits](distribution-policy.md).

## 3. Immutable Release Pipeline (`LREL-001`, Planned `L1`–`L3`)

The worker and verification steps are implemented as library tooling. The dispatch-only release workflow behind the protected `library-release` environment is described in [CI and trusted release](ci-and-release.md#4-trusted-release). Reviewed immutable publishing, signing inside the protected environment and the nonproduction rehearsal are in the [release runbook](release-runbook.md) (`LREL-001`). The production catalog key is not yet decided (`LREL-003`), so no production release can run. The local equivalent of the build is:

```sh
python scripts/build-engine.py --engine-checkout <asciiwall at the pinned commit> --check  # reproduce the reviewed packer
python scripts/build-library.py build wallpapers/<slug>... --engine-bin <asciiwall.exe> --out dist
python scripts/build-catalog.py build --release dist --release-tag library-YYYY.MM.DD --catalog-id <id> \
  --sequence <n> --published-at <UTC> --expires-at <UTC> --ledger <sequence ledger> [--record]
python scripts/build-catalog.py verify --catalog dist/catalog.json --release dist --receipt dist/catalog-receipt.json
```

- `build-library.py build` (`LIB-003`) verifies the engine executable digest before starting it. It packs each recipe twice and requires byte-identical archives, runs `package validate`, and inspects every archive independently (inventory, digests, closed manifest, preserved credits, and no creator path, private setting or self-digest). It writes `receipts/<slug>-<version>.json` ArtifactReceipts without timestamps or local paths. The set is all or nothing.
- `build-catalog.py build` (`CAT-003`) accepts only curated, reproducible, engine-validated receipts from the reviewed engine and schema pins and a clean library revision. It re-hashes the final bytes and derives entries from the manifest inside each archive. It writes canonical `catalog.json` bytes that `validate-catalog.py` accepts, plus a `catalog-receipt.json` provenance record. The sequence ledger refuses rollback, and it refuses reuse of a sequence for different bytes.
- `build-catalog.py verify` is the trusted-boundary recheck. It re-hashes every artifact the catalog names instead of trusting a pull-request job's status.


Future trusted releases follow strict privilege separation:

1. **Protected reviewed commit:** Select audited wallpaper recipes and a pinned `schemas/engine-schema-lock.json` engine/schema release.
2. **Isolated worker build:** Unprivileged isolated workers verify `assets.lock.json` digests and `attribution.md` ledgers, pack via pinned `asciiwall package pack`, validate independently via `asciiwall package validate`, bake static previews, and emit `ArtifactReceipt` records derived strictly from final output bytes (`CAT-003`).
3. **Trusted re-verification & signing:** A protected release job (never triggered by untrusted PRs) re-verifies every final package and preview SHA-256/size against receipts, uploads immutable `slug-version.asciiwall`, checksums, previews, provenance, and `catalog.json` (sorted deterministically, `<= 16 MiB`), signs exact catalog bytes, and records a release build manifest (`LQA-L3`).
4. **Immutability invariant:** Never mutate bytes at an existing package ID/version URL. Corrections publish a new package `version` and increment catalog `sequence`. Downloading new metadata never silently mutates active user wallpaper assignments.

## 4. Exact-Byte Detached Signature Profile (`CAT-005`)

- **Algorithm & envelope:** Detached signature (`catalog.sig`) using fixed `ed25519`, a trusted `key_id`, and Base64-encoded 64-byte signature.
- **Signed message:** Exact ASCII domain prefix `asciiwall-catalog-v1` followed by one zero byte (`\0`) and the **exact original UTF-8 bytes** of `catalog.json` — never reserialized JSON (`CAT-005`).
- **Rollback & expiration semantics:** Clients track highest accepted `sequence` per trusted `catalog_id` to detect rollback. Expired catalogs may warn while remaining readable for inspection, blocking new automatic remote installs without explicit recovery; installed local packages keep working offline.
- **Honest trust-model limitation:** This signed static catalog profile is **not** full TUF (`S44`). An offline client cannot prove metadata freshness or immediately discover key compromise/revocation.

## 5. Key Custody, Rotation, and Recovery Readiness (`LREL-003`)

- **Current posture:** Production catalog signing keys are **not configured** and no key material exists in Git, CI secrets, or contributor workflows.
- **Pre-launch custody prerequisites:** Before `L3` / `Library 1.0`, maintainers must define authorized signers, protected tag/environment approvals, encrypted offline backup custody, and rehearsed recovery using **nonproduction test keys only**.
- **Trust-root rotation:** Trusted public keys ship inside authenticated AsciiWall application releases or explicit user trust actions — an unsigned or compromised catalog can **never** vouch for its own replacement `key_id`.
- **Runbook and drill:** [Key management runbook](key-management-runbook.md) defines signers, approvals, Shamir backup custody, rollover and emergency replacement; `scripts/trust-root.py drill` rehearses them with nonproduction keys and `scripts/app-conformance.py --rotation` replays the drill through `ascii_library::trust_root` (recorded in `reviews/security/key-drill-2026-12-15.json`).
- **Release gate:** Library `1.0` (`LQA-L3`) cannot close until all 5 source-kind conformance fixtures (`LQA-004`), compatibility matrix (`LIB-005`), rights/codec reviews (`LLEG-003`), nonproduction key-rotation rehearsal (`LREL-003`), and release candidate BOM (`LREL-004`) hold exercised evidence.
