# Maintainers, Compatibility and Non-Destructive Moderation (`LCOM-003`)

Automated validation and human curation are complementary: neither replaces the other, and curated approval never proves legal ownership or security. This policy makes curation accountable and moderation non-destructive. It is enforced by [`scripts/check-moderation.py`](../scripts/check-moderation.py) (run by `scripts/check-repository.py`) and exercised by `tests/test_moderation.py`.

Normative upstream references: [Moderation and maintenance](https://github.com/Astraive/asciiwall/blob/main/docs/library/contribution-and-review.md#moderation-and-maintenance) and [Immutable release flow](https://github.com/Astraive/asciiwall/blob/main/docs/library/release-pipeline-and-distribution.md#immutable-release-flow).

## 1. Responsible Maintainers and Report Routing

[`reviews/maintainers.json`](../reviews/maintainers.json) names every maintainer (GitHub login, roles, areas) and routes each kind of report to an owner:

| Route | Channel | Visibility |
| --- | --- | --- |
| `security` | GitHub Private Vulnerability Reporting ([SECURITY.md](../SECURITY.md)); compromised hashes start here | Private |
| `rights` | Rights dispute issue form; personal proof is requested privately. Cases follow the [takedown process](takedown-process.md) | Public thread, private proof |
| `compatibility` | Compatibility issue form with exact id, version, SHA-256 and engine build | Public |
| `quality` | Curation issue form for aesthetic, accessibility or motion concerns | Public |
| `moderation` | Moderation issue form; decisions become advisories | Public |

Every curated candidate under `wallpapers/` has exactly one record with its responsible maintainer, review owner, exact package identity, the archive SHA-256 of its reproducible build at the reviewed engine pin, the author credit quoted from `attribution.md`, and the compatibility status computed from the [compatibility matrix](compatibility-matrix.md). The check fails when a recipe has no record, its identity or credit drifts, its maintainer is not listed, or its compatibility status is stale. `check-moderation.py verify-candidates --release <dir>` compares each recorded digest with a fresh reproducible build.

## 2. Three Different Outcomes

A moderation decision is a closed, hash-specific advisory under [`advisories/`](../advisories/README.md). The classification decides the action, so these cases can never be confused:

| Classification | Action | Required fields | Meaning |
| --- | --- | --- | --- |
| `compromised` | `withdraw` | severity `critical` or `high`, `security` route | Dangerous bytes (undeclared entries, exploit triggers, unreviewed builds). The exact hash leaves future catalogs and the advisory is published through the authenticated release channel. |
| `unsupported` | `de-recommend` | engine reason codes (`codec-disabled`, `feature-unknown`, ...) | The version does not activate on the recorded engine pins. It leaves future catalogs and collections; hosts where it works keep it. |
| `quality` | `de-recommend` | no severity, no compatibility codes | An aesthetic, accessibility or motion concern. It leaves future catalogs and collections; no security claim is made. |

Deprecation always means future catalog removal or de-recommendation with an explicit reason. It never means changing bytes behind an existing URL.

## 3. What Moderation Never Does

- **No local deletion:** every advisory records `local_files: "untouched"`. Advisory text that tells users to delete, uninstall, erase or wipe their files is rejected. The app may show the advisory; acting on installed artwork is the user's choice.
- **No instant offline revocation:** every advisory states that an offline client learns of it only at its next authenticated catalog refresh. Signed static catalogs are not TUF and cannot revoke instantly.
- **No silent replacement:** a newer version is a new identity; running assignments stay pinned to the version and hash the user chose.
- **No rewritten history:** earlier catalogs, release assets and provenance records stay byte-for-byte as published.

## 4. Publishing a Decision as a New Catalog Sequence

```sh
python scripts/check-moderation.py next-catalog --previous <catalog.json of sequence N> --advisories advisories \
  --published-at <UTC> --expires-at <UTC> --out <new dir> --ledger <sequence ledger> --record \
  --release <historic release dir> --local-root <app-owned library to prove untouched>
```

The tool drops exactly the advised `(id, version, sha256)` entries, writes catalog sequence `N + 1` in canonical bytes that `validate-catalog.py` accepts, refuses a decision that matches nothing, a publication time before the previous catalog, or a sequence reused for different bytes, and snapshots every guarded tree before and after to prove nothing outside `--out` changed. New release builds apply the same advisories (`build-catalog.py build --advisories advisories`) and record the excluded hashes in `catalog-receipt.json`. The signed catalog still has to be produced and signed by the trusted release job (`LREL-001`).

## 5. Tabletop

`tests/catalog-fixtures/moderation/` holds a five-entry catalog and three advisories that classify three known hashes as unsupported (`codec-disabled`), quality-deprecated and compromised, plus twelve invalid advisories (wrong action for a classification, missing severity, missing reason codes, deletion and uninstall instructions, instant-revocation promises, removed local files, non-hash identities, unknown maintainers and classifications). The executed tabletop is recorded in [`reviews/moderation/tabletop-2026-12-15.json`](../reviews/moderation/tabletop-2026-12-15.json): sequence 1 becomes sequence 2 with two entries kept and three removed, each with its maintainer, reason, action and offline limitation, while the historic release files and a local library snapshot stayed unchanged.
