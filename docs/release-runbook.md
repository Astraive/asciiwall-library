# Release Runbook: Reviewed Immutable Publishing (`LREL-001`)

This runbook covers how a reviewed set of packages and a signed catalog becomes a published library release, and how that path is rehearsed without production keys. The tool is [`scripts/publish-library.py`](../scripts/publish-library.py). It runs inside the publish job of [`.github/workflows/release.yml`](../.github/workflows/release.yml) and in local rehearsals.

**Status:** the pipeline is implemented and rehearsed with the nonproduction test key and a local directory store. **No production release can run yet**, because of three maintainer decisions (section 5):

- no production catalog key exists;
- `schemas/catalog-signing-keys.json` is absent;
- every review record is still pending.

The workflow refuses in preflight until all three are resolved.

## 1. What a Release Publishes

One release tag (`library-YYYY.MM.DD[-N]`) serves one flat *publication*. Its file names are exactly the basenames in the catalog's URLs (`https://github.com/Astraive/asciiwall-library/releases/download/<tag>/<name>`).

| File | Content |
| --- | --- |
| `<slug>-<version>.asciiwall` | The package, byte-identical to its ArtifactReceipt. |
| `<slug>-<version>.asciiwall.sha256` | A `<sha256>  <name>` checksum line. |
| `<slug>-<version>-preview.png`, `-preview-portrait.png`, `-fallback.png` | Static previews rendered by the engine. |
| `<slug>-<version>.attribution.txt` | The rights and attribution sidecar. |
| `<slug>-<version>.receipt.json` | The ArtifactReceipt, which is the provenance: engine digest, schema pins, library revision, inputs. |
| `catalog.json`, `catalog-receipt.json` | The receipt-derived catalog and its provenance record. |
| `catalog.sig` | The detached `ed25519` signature over the exact catalog bytes ([signing profile](signing-profile.md)). |
| `changelog.md` | Entries added, updated, removed and unchanged relative to the previous catalog. |
| `build-manifest.json` | Kind (`production` or `rehearsal`), release tag, catalog digest and sequence, source revision, engine commit and executable digests, Rust and Python toolchains, schema pins, each package's review status and record digest, and every file's digest. |
| `SHA256SUMS` | Every file above except itself and `catalog.sig`. |

Large packages never enter Git history. They exist only as release assets.

## 2. The Trusted Path

1. **Preflight** (read-only). `release-gate.py preflight` requires all of these:
   - a protected `main` head;
   - the `library-release` environment with required reviewers and a branch policy;
   - a new tag;
   - a catalog lifetime of at most 31 days (the application refuses longer lifetimes with `lifetime_too_long`).

   Then `publish-library.py check-trust` requires `schemas/catalog-signing-keys.json` to pin at least one `production` catalog key.
2. **Build** (read-only). The engine is rebuilt to the reviewed digest. Every curated recipe is packed twice with byte identity, the catalog is built from the receipts, and `release-gate.py verify` runs.
3. **Publish** (environment `library-release`; a required reviewer approves the deployment):
   1. `release-gate.py verify` runs again, without trusting the build job's status.
   2. `publish-library.py stage` re-runs the same verification. It requires an `approved` human review for each package version, bound to the exact recipe that was built (the review's `engine_receipt_sha256` must equal the receipt's). Then it writes the publication.
   3. `publish-library.py sign` signs the exact `catalog.json` bytes. The key is the environment secret `LIBRARY_CATALOG_SIGNING_KEY`, a 32-byte hex seed. Its public key must be a `production` record of the trust file. The signature is verified before it is written, and the seed is never printed. A test key is refused for a production publication.
   4. GitHub OIDC attestations record build provenance for the packages and the catalog.
   5. `publish-library.py publish --store github:<repo>` runs the steps below.

`publish` does the following, in this order:

- Verifies the publication against `SHA256SUMS`, the build manifest, the catalog entries and the signature.
- Reads the store's history. Every published release is listed, and its `catalog.json` is read back at GitHub's server-side digest.
- Refuses:
  - a package `(id, version)` or asset name already published with other bytes (`E-IMMUTABLE`);
  - a catalog sequence already active (`E-SEQUENCE-REUSE`) or below an active one (`E-ROLLBACK`);
  - an existing tag with other bytes.
- Uploads every file to a **draft** release. `catalog.json` and `catalog.sig` go last.
- Compares GitHub's own SHA-256 digest and size of every uploaded asset with the publication. An asset without a server digest is not trusted.
- Only then **publishes** the release. That is the activation: the tag and the catalog URL appear at this moment and not before.

A failed or interrupted upload leaves a draft release that nobody can see. A retry re-verifies everything, deletes mismatched draft assets and uploads the rest. It never edits a published release. A fix is always a new package version and a higher catalog sequence.

## 3. Rehearsal (Nonproduction Key, Local Store)

```sh
python scripts/build-library.py build wallpapers/* --engine-bin <reviewed asciiwall.exe> --out <scratch>/release
python scripts/publish-library.py rehearse --release <scratch>/release --commit "$(git rev-parse HEAD)" \
  --work <scratch>/rehearsal --evidence reviews/gates/L3/release-rehearsal.json
python scripts/publish-library.py check-rehearsal reviews/gates/L3/release-rehearsal.json
```

The rehearsal runs the release job's catalog step on a private copy of the build. It signs with the committed CAT-005 test key (`tests/catalog-fixtures/signature/trusted-keys.json`, status `nonproduction`, public seed). It publishes into a directory store:

- `staging/<tag>/` is never advertised;
- `releases/<tag>/` is write-once;
- `index.json` is the activation record.

It then proves each refusal:

| Case | Expected |
| --- | --- |
| Production staging with pending reviews | `E-UNREVIEWED` |
| Release built from another commit than the protected one | `E-VERIFY` |
| Preflight on an unprotected branch | Refused (`release-gate.evaluate`) |
| One changed byte in a signed publication | `E-DIGEST` |
| Missing `catalog.sig` | `E-UNSIGNED` |
| Upload interrupted after three files (a truncated temporary file is left) | `E-UPLOAD`. Nothing is advertised. |
| Retry after a staged file was also corrupted | Published. The corrupted staged file is replaced. |
| Retry of an active release | `already-published`. No byte changes. |
| New tag that reuses a package version with other bytes (correctly re-signed) | `E-IMMUTABLE` |
| New tag that reuses the active sequence | `E-SEQUENCE-REUSE` |
| Rehearsal publication offered to a production store | `E-REHEARSAL` |
| Test key used for a production publication | `E-KEY` |
| Next release with the next sequence | Published. Every byte of the first release is unchanged. |
| Newer tag whose sequence is below the active one | `E-ROLLBACK` |

The record names the library revision, engine pin, store, key status and every observed code. `check-repository.py` re-checks it. A rehearsal never uploads to GitHub and never signs with a production key.

## 4. Separation of Duties

- Pull-request workflows have no secrets and no environment (`check-repository.py` workflow policy).
- The catalog key exists only as a `library-release` environment secret. Only the publish job reads it, after a required reviewer approves the deployment.
- The signed catalog authenticates the selected bytes. It does not certify artistic, legal or security perfection. Those are the review records and rights ledgers.
- Offline freshness is limited to the catalog lifetime (at most 31 days). Trust-root rotation is in the [key management runbook](key-management-runbook.md).

## 5. Maintainer Decisions Before the First Production Release

1. **Catalog key custody** (`LREL-003`, [key management runbook](key-management-runbook.md#2-roles-signers-and-approvals-before-first-public-release)):
   - generate the production catalog key inside the release environment;
   - store its seed as the `library-release` secret `LIBRARY_CATALOG_SIGNING_KEY`;
   - commit its public key as a `production` record in `schemas/catalog-signing-keys.json` through a reviewed pull request (`{"trust_version": 1, "keys": [{"key_id", "public_key", "purpose": "catalog", "status": "production"}]}`, no seed);
   - ship the same key in an application trust root.
2. **Release environment** ([CI and trusted release](ci-and-release.md#maintainer-setup-one-time-repository-admin)): create `library-release` with required reviewers and a protected-branches policy, and protect `library-*` tags.
3. **Human reviews:** each package selected for the release needs an `approved` record in `reviews/<slug>/<version>.json` from a named reviewer ([review policy](review-policy.md)). Today all 21 records are pending, so production staging refuses every package.
