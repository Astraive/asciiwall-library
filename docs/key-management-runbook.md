# Catalog Key Management, Rotation and Emergency Recovery Runbook (`LREL-003`)

This runbook defines who may sign, how keys are held and backed up, how trust moves from one key to another, and what to do when a key or catalog is compromised. It is backed by an executable nonproduction drill ([`scripts/trust-root.py`](../scripts/trust-root.py)), a stateful conformance corpus ([`tests/catalog-fixtures/rotation/cases.json`](../tests/catalog-fixtures/rotation/cases.json)) that the application verifier replays, and a recorded drill ([`reviews/security/key-drill-2026-12-15.json`](../reviews/security/key-drill-2026-12-15.json)).

Normative upstream references: [Immutable release flow](https://github.com/Astraive/asciiwall/blob/main/docs/library/release-pipeline-and-distribution.md#immutable-release-flow) and the application's trust-root contract `ascii_library::trust_root` (SEC-008) at the reviewed pin in `schemas/engine-schema-lock.json`.

**Status:** the procedure and its tooling are rehearsed; **production keys do not exist yet**. Generating them requires the signer and custodian decisions in section 2, which belong to the maintainers. Until then no catalog is signed for production and nothing here is a release.

## 1. The Trust Model

| Document | Signed by | Verified against | Distributed through |
| --- | --- | --- | --- |
| Trust root (`trust_root_version` `1.0`) | A threshold of **offline root keys** over `asciiwall-trust-root-v1\0 ‖ bytes` | Root v1: compiled into a signed application release. Root vN+1: a threshold of root vN's keys **and** a threshold of its own keys | Authenticated application releases, or an explicit user trust action in the app (section 6) |
| Catalog (`catalog.json`) | One **online catalog key** over `asciiwall-catalog-v1\0 ‖ bytes` ([signing profile](signing-profile.md)) | The current root's catalog keys, catalog IDs, allowed origins, accepted sequence | Release assets (static hosting) |

Rules the application enforces and the drill exercises (error codes are the stable `ascii_library::ErrorCode` strings):

- Root keys sign roots only, and catalog keys sign catalogs only (`wrong_key_role`). A key ID and a public key appear once, in one role.
- A catalog cannot introduce a key. Its schema is closed, so an extra `trusted_keys` field is rejected (`unknown_field`, which the application reports as `json_malformed`). A key that is not in the current root is `unknown_key`.
- A successor root must keep the namespace and take exactly the next version (`namespace_mismatch`, `root_version_not_sequential`). It must also be approved by a threshold of the current root's keys and a threshold of its own (`threshold_not_met`). So a root listing a new key and signed only by that key fails (`wrong_key_role`), and so does a root whose new root keys approve themselves (`threshold_not_met`). Keys the successor revokes count toward neither threshold.
- An expired root still approves its successor. A client that was offline past expiry recovers through the next root, but it cannot accept catalogs under the expired root (`root_expired`).
- Catalogs:
  - A sequence below the accepted one is `rollback`, and different bytes at an accepted sequence are `sequence_reuse`.
  - A catalog may be valid for at most 31 days (`lifetime_too_long`).
  - Its catalog ID must be trusted by the root (`unauthorized_catalog`).
  - Downloads must use the root's allowed origins (`unauthorized_origin`) and never name executable code (`executable_url`).
  - An expired catalog stays browsable, but new installs wait for fresh metadata (`metadata_not_fresh`).
- Namespaces are `org.asciiwall.production` or `org.asciiwall.nonproduction.<name>`. The tooling here refuses to produce or sign anything outside a nonproduction namespace.

## 2. Roles, Signers and Approvals (Before First Public Release)

| Role | Holds | Decided by | Current state |
| --- | --- | --- | --- |
| Root custodians | One offline root key each. Production target: 3 root keys, `root_threshold` 2 | Maintainers (`reviews/maintainers.json`) | **Undecided.** Only `@NeerajCodz` is a maintainer, and one person cannot satisfy a 2-of-3 separation. The user must name custodians |
| Catalog signer | The online catalog key, used only by the trusted release job | Maintainers | **Undecided.** No key is generated and no CI secret exists |
| Release approver | Approval on the protected release environment | Maintainers | `main` is protected (required checks "Repository quality" and "Python security analysis", enforced for admins, squash-only). A release environment and tag protection do not exist yet (`LREL-001`) |
| Application release owner | Ships trust roots inside signed app builds | `Astraive/asciiwall` maintainers | Root v1 is not yet compiled into any app |

Approvals required before launch:

1. **Branch:** `main` protected with required checks and admin enforcement (in force today). Code-owner review becomes required once a second maintainer has write access ([CODEOWNERS](../.github/CODEOWNERS)).
2. **Tag:** `library-*` release tags protected so that only the release environment can create them, and never moved or deleted.
3. **Release environment:** `library-release` with required reviewers (at least one maintainer other than the author once possible), deployment limited to protected tags. It holds the online catalog key, which never leaves the environment.
4. **Root changes:** every new trust root is reviewed as a pull request to `Astraive/asciiwall` (the application compiles it in) and signed offline by the threshold of custodians. Its SHA-256 is recorded in the approval.

## 3. Key Generation and Offline Backup Custody

- Generate root keys on an offline machine. Each custodian's seed never touches a networked machine, a repository, CI or chat.
- Back up each root seed with 2-of-3 Shamir shares over GF(2^8) (`trust-root.py split`), one share per custodian, stored separately (for example a sealed envelope and an encrypted removable drive). Every share records the key ID and public key, so a restore proves itself: `trust-root.py restore` recomputes the public key and refuses mismatched or tampered shares (`backup_mismatch`) and too few shares (`backup_insufficient`).
- Online catalog keys are not split. They are replaced by rotation (section 4) when lost.
- Rehearse a restore at least once per root lifetime (400 days maximum) with nonproduction keys, and after any custodian change.

## 4. Normal Rollover

1. Generate the new catalog key inside the release environment.
2. Write root vN+1: same namespace, version N+1, the new key added to `catalog_keys`, the old key still listed until catalogs signed by the new key have shipped. The validity window is at most 400 days, and the new root is published at least one full catalog lifetime (31 days) before the old root expires.
3. A threshold of custodians signs root vN+1 offline. Verify it with `TrustRoot::verify_rotation` (the drill's `rotate`) before shipping it.
4. Ship root vN+1 in an authenticated application release.
5. Sign the next catalog sequence with the new key.
6. In root vN+2, move the old key to `revoked_key_ids`.

## 5. Emergency Replacement

| Situation | Signer | Sequence | Trust-root distribution | Expiry and rollback |
| --- | --- | --- | --- | --- |
| **Catalog key compromised** | A threshold of root custodians signs root vN+1 with the key in `revoked_key_ids` and a fresh catalog key. The fresh key signs the replacement catalog | The next sequence above every published one (the ledger in `build-catalog.py` refuses reuse) | Emergency application release carrying vN+1. Clients still on vN trust the compromised key until they update, so the replacement catalog is published immediately to raise their accepted sequence | Clients on vN+1 reject anything signed by the revoked key (`revoked_key`). Rollback to older sequences is refused by every client that saw the new one |
| **Catalog host or catalog ID poisoned** (attacker controls sequence space) | Root custodians sign vN+1 with a new `catalog_ids` entry, for example `...emergency-1`, and drop the old ID | The new catalog ID starts at sequence 1 | Emergency application release | Old-ID catalogs are `unauthorized_catalog` on vN+1, so an attacker's high sequence numbers on the old ID cannot block recovery |
| **Root key lost or compromised** | The remaining custodians, at least the threshold of the *old* root after excluding the revoked key, sign vN+1 that revokes it and adds a replacement root key | Unchanged | Emergency application release | A root signed with the revoked key cannot help meet a threshold (`threshold_not_met`) |
| **Root expired while clients were offline** | Custodians sign vN+1 as usual | Unchanged | Application release. The expired vN still verifies it | Catalogs under the expired root are refused (`root_expired`) until vN+1 is accepted |

Every emergency also files a hash-specific advisory ([moderation policy](moderation-policy.md)) for any archive signed during the compromise window and records the root digest, sequence and approvers in `reviews/security/`.

## 6. Limits and User Recovery Actions

- **Not TUF:** this is a signed static catalog plus an application-pinned root. There are no separate timestamp or snapshot roles, no delegation and no mirror metadata. Freeze attacks are bounded only by the catalog lifetime (at most 31 days) and the root lifetime (at most 400 days).
- **No instant revocation:** an offline client learns of a revocation only when it receives a new application release or refreshes the catalog. Until then it keeps its last accepted state, so a revoked key keeps verifying for that client.
- **Local artwork is never touched:** trust operations are pure verification. The drill snapshots an app-owned library before and after and records it unchanged. Packages already installed keep working; new installs wait for fresh, trusted metadata.
- **Explicit advanced recovery:** if a client is stuck, for example with a root too old to reach the current one or a corrupted trust state, the only recovery is an explicit user action in the application: install a newer authenticated application release, or import a trust root through the app's trust UI after confirming its digest out of band. Signature checks, TLS and origin policy stay on, and no prompt offers to skip them.

## 7. Running the Drill

```sh
python scripts/trust-root.py drill --work <scratch>/work --local-root <scratch>/local \
  --receipt <scratch>/receipt.json --cases <scratch>/cases.json
python scripts/trust-root.py check-cases <scratch>/cases.json
python scripts/app-conformance.py --engine-checkout <asciiwall at the pinned commit> --rotation <scratch>/cases.json
```

The drill generates fresh random nonproduction keys and runs 34 steps:

1. Back up three root keys as 2-of-3 shares.
2. Pin root v1 (an under-signed copy and a copy pinned under the wrong namespace are refused).
3. Accept catalog sequence 1 signed by key A.
4. Lose root key 1 and restore it from two custodian shares (one share and a tampered share are refused).
5. Roll over to root v2, which adds key B.
6. Refuse self-authorization:
   - a root signed only by the key it introduces
   - a root approved by a catalog key
   - a root signed by a single root key
   - new root keys that approve themselves
   - a version skip
   - a catalog signed by an unlisted key
   - a catalog that carries its own key
   - a root key signing a catalog
7. Revoke key A in root v3 and refuse catalogs it signs.
8. Refuse rollback, sequence reuse and an over-long catalog.
9. Browse an expired catalog without installing from it, then recover with a fresh sequence.
10. Refuse catalogs under the expired root.
11. Perform an emergency rotation to root v4 from the expired v3:
    - revoke key B and root key 1
    - add root key 4 and catalog key D
    - move to a new catalog ID
    - refuse the old ID, key B and an executable download URL
12. Confirm the local library is unchanged.

The receipt holds public keys and digests only, and the run fails if any seed appears in it. Share files are deleted at the end of the run. `tests/catalog-fixtures/rotation/cases.json` is the same drill with fixture keys derived from their key IDs (public, nonproduction) so it can be replayed byte for byte by `tests/test_trust_root.py` and the application harness.
