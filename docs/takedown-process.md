# Rights Disputes and Hash-Based Takedown (`LLEG-004`)

A rights dispute is a claim that a package, or an asset inside it, uses someone's work, font, likeness or credit without the right to do so. This document is the operating procedure. It is enforced by [`scripts/check-rights-disputes.py`](../scripts/check-rights-disputes.py) (run by `scripts/check-repository.py`), shaped by [`schemas/rights-dispute.schema.json`](../schemas/rights-dispute.schema.json) and exercised by `tests/test_rights_disputes.py`.

It gives no legal opinion. A decision here is a library publication decision: whether these exact bytes are offered in future catalogs. License identifiers stay declarations, and the maintainers do not infer rights by executing assets.

Normative upstream references: [Takedowns and provenance disputes](https://github.com/Astraive/asciiwall/blob/main/docs/library/licensing-and-attribution.md#takedowns-and-provenance-disputes) and [Moderation and maintenance](https://github.com/Astraive/asciiwall/blob/main/docs/library/contribution-and-review.md#moderation-and-maintenance).

## 1. Three Separate Tracks

| Track | Use it for | Route | Record |
| --- | --- | --- | --- |
| Rights dispute | Copyright, font license, subject consent, attribution or other rights claims | `rights` route in [`reviews/maintainers.json`](../reviews/maintainers.json): the [rights dispute issue form](../.github/ISSUE_TEMPLATE/rights-dispute.yml), or a private report when proof must stay confidential | `docs/moderation-records/rd-YYYY-NNNN.json` (this document) |
| Security advisory | Dangerous bytes, exploit triggers, compromised archives, supply-chain defects | Private vulnerability reporting ([SECURITY.md](../SECURITY.md)) | `advisories/adv-YYYY-NNNN.json` ([moderation policy](moderation-policy.md)) |
| Quality deprecation | Aesthetic, accessibility, motion or engine-compatibility problems | Curation and compatibility issue forms | `advisories/adv-YYYY-NNNN.json`, classification `quality` or `unsupported` |

A rights claim is never recorded as a security advisory or a quality deprecation, and a dangerous archive is never handled as a rights dispute. If one report is both, open one record on each track: each has its own evidence rules and public wording.

## 2. Reporting and Confidential Evidence

1. Report through the `rights` route. Name the package id, version and package SHA-256 (and any asset SHA-256), the basis of the claim and what is claimed. Do not post personal proof, identity documents, contact details or contracts in a public thread. Ask for the private route instead.
2. A maintainer opens a case record. The record names the exact hashes and the basis. It never contains the claimant's name, contact details or proof.
3. Private evidence goes to a private vault outside this repository. The record keeps only a commitment to it: `evidence[]` holds an id (`EV-001`), a kind, the SHA-256 and size of the sealed bytes, when they were sealed, `storage: "private-vault"` and a one-line public description. The commitment lets a reviewer later prove which exact bytes were considered without publishing them.
4. Every public text field (summary, evidence descriptions, audit details, notice, rationale) is scanned. The checker refuses email addresses, links outside the Astraive repositories, identity-document and personal-data words, long account or phone numbers, and 64-hex digests that are not one of the case's own hashes.

## 3. Case Lifecycle

| Status | Meaning | Catalog effect |
| --- | --- | --- |
| `under-investigation` | The claim is being reviewed | The exact hashes are **withheld** from future catalog selections |
| `upheld` | The claim was upheld by a rights-reviewer | The hashes stay out of future catalogs (**withdraw**). A fixed version may follow as a new version (`resolution.replacement`) |
| `reinstated` | The review found no ground to withhold the hashes | The hashes are eligible again; a catalog sequence that had excluded them records `restored_in_sequence` |

The audit trail is the permanent history. Events: `opened`, `evidence-received`, `exclusion-drafted`, `notice-published`, `catalog-excluded`, `upheld`, `reinstated`, `replacement-published`, `catalog-restored` and `note`. Each event names a listed maintainer, a UTC time and the evidence it relies on. Only a maintainer with the `rights-reviewer` role can record the decision, and `resolution` must equal the final decision event.

A reinstated or fixed package is never silently replaced: bytes under an existing version are immutable, so a fix is a new version with a new hash and its own review. The old hash stays recorded.

### Hash-chained audit trail

Each audit entry carries `prev` and `hash`. `hash` is the SHA-256 of the entry's canonical JSON without `hash`, and the first `prev` is a commitment to the case identity (id, basis and the disputed package and asset hashes). Editing an event, removing one, or moving the disputed hash to another package breaks the chain. After appending events run:

```sh
python scripts/check-rights-disputes.py seal docs/moderation-records/rd-YYYY-NNNN.json
```

The pull request check `python scripts/check-rights-disputes.py check --base origin/main` additionally proves a case only grows: its identity, sealed evidence, earlier events and a recorded decision stay byte-identical, a published notice is not withdrawn and a recorded case is never deleted. Use a new case for anything that would change the past.

## 4. Non-Destructive Catalog Effect

Active cases feed the same machinery as advisories ([moderation policy](moderation-policy.md#4-publishing-a-decision-as-a-new-catalog-sequence)):

```sh
python scripts/check-moderation.py next-catalog --previous <catalog.json of sequence N> --published-at <UTC> --expires-at <UTC> \
  --out <new dir> --ledger <sequence ledger> --record --release <historic release dir> --local-root <app-owned library>
```

`--rights-disputes` defaults to `docs/moderation-records/`. The tool drops exactly the disputed `(id, version, sha256)` entries, writes sequence `N + 1`, lists each removal in `moderation-receipt.json` with its case id, classification `rights-dispute`, action and evidence commitments, and proves that the previous catalog, historic release files and a local library snapshot are byte-for-byte unchanged. `build-catalog.py build` applies the same cases to new release builds. An invalid case record stops the publication. The signed catalog is still produced by the trusted release job ([release process](release-process.md)).

When a case is decided, record the sequence in `catalog.excluded_in_sequence` or `catalog.restored_in_sequence` together with the matching audit event.

## 5. Public Notices

Every case carries a notice drafted before the exclusion and published with it. The notice cites the package id, version and exact SHA-256, says what the library did (withheld from future catalogs) and the outcome, and never includes private proof or the claimant's identity. It always states the offline limitation: copies already saved on a device keep working and are not changed or removed, and an offline client learns of the notice only when it next refreshes the catalog.

The library never:

- deletes, uninstalls or rewrites a user's installed files, and every record says `local_files: "untouched"`;
- promises remote deletion or instant revocation (the checker rejects those words in notices and rationales);
- changes bytes under an existing version URL, edits historic catalogs, or rewrites its own history.

The app may show the notice. Acting on installed artwork is the user's choice.

## 6. Publication Blockers

The following block publication of the affected package rather than being resolved by a dispute afterwards: missing license text or origin, unsupported redistribution, absent subject consent, font naming restrictions, uncertain linked-library obligations and exposed private proof. They are covered by the [licensing and review](licensing-and-review.md) checks before a package enters a catalog.

## 7. Tabletop

[`tests/catalog-fixtures/rights-disputes/`](../tests/catalog-fixtures/rights-disputes/) holds a five-entry catalog, three cases (under investigation, upheld with a replacement version, reinstated) and an invalid corpus of 37 records (private data in public text, deletion and instant-revocation promises, missing offline wording, rewritten history, wrong status transitions, replacement of the same bytes, restoration of a hash never excluded, unlisted actors and impossible dates). The executed tabletop is [`reviews/moderation/rights-tabletop-2026-12-15.json`](../reviews/moderation/rights-tabletop-2026-12-15.json): sequence 1 becomes sequence 2 with two entries removed, each with its reason and evidence commitments, three kept, while historic release files and a local library snapshot stayed unchanged. `python scripts/check-rights-disputes.py tabletop --check` replays it. No real case has been recorded yet; the live directory is [`docs/moderation-records/`](moderation-records/index.md).
